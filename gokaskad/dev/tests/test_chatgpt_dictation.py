"""K3 voice. Auth isolation, ChatGPT dictation, draft handling and voice-only permissions."""
import json
from unittest.mock import patch

from kaskad.ai import dispatcher, oauth, providers, store, voice
from kaskad.panel import ai_api
from kaskad.panel.routes import HttpError, Request
from tests.mcp.test_w2_2e_ai_mcp import _SandboxTestCase, _json_resp

_AUDIO = b"RIFF" + bytes(1024)


class ChatGPTDictationTest(_SandboxTestCase):
    def setUp(self):
        super().setUp()
        store.save_config({"provider": "openai", "stt_provider": "auto"})
        self.connect()
        self.calls = []
        self.responses = []

        def responder(url, **kw):
            self.calls.append((url, kw["headers"], kw["body"]))
            return self.responses.pop(0) if self.responses else _json_resp({"text": "test phrase"})
        providers.set_http_requester(responder)

    def connect(self, token="voice-session"):
        store.set_oauth_bundle("openai", {"access_token": token, "account_id": "my-account",
                                        "refresh_token": "test-refresh"}, activate_provider=True)

    def request(self, **query):
        return ai_api.ai_transcribe(Request("POST", "/api/gw/ai/transcribe", headers={"content-type": "audio/wav"},
                                            query=query, body=_AUDIO))

    def test_voice_uses_account_instead_of_openai_audio_scope(self):
        self.assertTrue(voice.stt_capabilities()["chatgpt_dictation"])
        for mime, ext in [("audio/webm;codecs=opus", "webm"), ("audio/mp4", "m4a"),
                          ("audio/ogg", "ogg"), ("audio/wav", "wav"), ("audio/mpeg", "mp3")]:
            self.assertEqual(voice.transcribe_audio(_AUDIO, mime, draft=True)["text"], "test phrase")
            url, h, body = self.calls[-1]
            self.assertEqual(url, "https://chatgpt.com/backend-api/transcribe")
            self.assertEqual(h["ChatGPT-Account-Id"], "my-account")
            self.assertEqual(h["Authorization"], "Bearer voice-session")
            self.assertIn(('name="file"; filename="audio.%s"' % ext).encode(), body)
            self.assertNotIn(b'name="model"', body)
            self.assertIn(_AUDIO, body)
        self.assertIsNone(store.load_config()["last_voice"])

    def test_preserve_key_auth_when_selected(self):
        store.clear_oauth_bundle("openai")
        store.set_api_key("openai", "sk-test-static")
        self.assertFalse(voice.stt_capabilities()["chatgpt_dictation"])
        voice.transcribe_audio(_AUDIO, "audio/wav")
        url, hdrs, body = self.calls[0]
        self.assertTrue(url.endswith("/v1/audio/transcriptions"))
        self.assertEqual(hdrs["Authorization"], "Bearer sk-test-static")
        self.assertIn(b'name="model"', body)
        self.assertIn(b'voice.wav', body)
        self.assertEqual(store.load_config()["last_voice"]["text"], "test phrase")

    def test_no_fallback_to_stale_keys_or_other_providers(self):
        store.set_api_key("groq", "unrelated")
        store.set_api_key("openai", "sk-test-other")
        self.connect()
        self.request(draft="1")
        self.assertEqual(self.calls[0][0], providers.OPENAI_DICTATION_URL)
        self.assertEqual(self.calls[0][1]["Authorization"], "Bearer voice-session")
        self.assertEqual(len(self.calls), 1)

    def test_refresh_once_on_expiry_and_retry_only_on_chatgpt(self):
        self.responses = [_json_resp({"error": "expired"}, 401)]
        with patch.object(oauth, "refresh_oauth_token", side_effect=lambda *a, **kw: self.connect("new-session")) as refresh:
            self.request(draft="1")
            refresh.assert_called_once()
        self.assertEqual(len(self.calls), 2)
        self.assertEqual(self.calls[-1][1]["Authorization"], "Bearer new-session")
        self.assertEqual(self.calls[-1][0], providers.OPENAI_DICTATION_URL)

    def test_refusal_is_localized_and_does_not_logout_panel_or_retry_scope(self):
        with patch.object(oauth, "refresh_oauth_token") as refresh:
            for lang, hint in (("ru", "диктовку"), ("en", "dictation")):
                self.responses = [_json_resp({"error": "Missing scopes: api.model.audio.request"}, 401)]
                with self.assertRaises(HttpError) as err:
                    self.request(draft="1", lang=lang)
                self.assertEqual(err.exception.status, 502)
                self.assertIn(hint, err.exception.text)
                self.assertNotIn("api.model", err.exception.text)
            refresh.assert_not_called()
        self.assertIsNone(store.load_config()["last_voice"])

    def test_no_sending_bearer_to_custom_host(self):
        with self.assertRaises(providers.ProviderError):
            providers.transcribe_whisper_compat(_AUDIO, provider="openai", base_url="https://example.org/v1")
        self.assertEqual(self.calls, [])

    def test_invalid_or_empty_text_never_becomes_a_prompt(self):
        for status, body in ((422, {"text": " "}), (502, {"text": {"bad": True}}), (502, {})):
            self.responses = [_json_resp(body)]
            with self.assertRaises(HttpError) as err:
                self.request(draft="1")
            self.assertEqual(err.exception.status, status)

    def test_explicit_backend_requires_its_own_configuration(self):
        for provider in ("custom", "groq", "gemini"):
            store.save_config({"stt_provider": provider})
            with self.assertRaises(HttpError) as err:
                self.request(execute="1")
            self.assertEqual(err.exception.status, 400)
        self.assertEqual(self.calls, [])
        store.save_config({"stt_provider": "custom", "stt_url": "https://example.org/v1"})
        self.request(draft="1")
        url, headers, _ = self.calls[0]
        self.assertTrue(url.startswith("https://example.org/"))
        self.assertNotIn("Authorization", headers)

    def test_error_never_executes_or_charges_on_any_voice_backend(self):
        from kaskad.net import socks
        before = store.budget_status()["used"]
        with patch.object(dispatcher, "chat_turn") as dispatch:
            for provider in ("openai", "groq", "gemini", "custom"):
                if provider != "custom":
                    store.set_api_key(provider, "test-only")
                store.save_config({"stt_provider": provider, "stt_url": "https://example.org/v1"})
                for response, status in (
                    (socks.Response(200, "", {}, b"<html>failure</html>"), 502),
                    (_json_resp({"text": "failure"}, 503), 502),
                    (_json_resp({"error": "failure", "text": "retry"}), 502),
                    (_json_resp({"text": True, "candidates": [None]}), 502),
                    (_json_resp({"text": " ", "candidates": [{"content": {"parts": []}}]}), 422),
                    (_json_resp({"error": "failure"}, 429), 429),
                ):
                    with self.subTest(provider=provider, status=status):
                        self.responses = [response]
                        with self.assertRaises(HttpError) as err:
                            self.request(execute="1")
                        self.assertEqual(err.exception.status, status)
                        self.assertNotIn("failure", err.exception.text)
                        self.assertFalse(self.responses)
            dispatch.assert_not_called()
        self.assertEqual(store.budget_status()["used"], before)
        self.assertIsNone(store.load_config()["last_voice"])

    def test_gemini_only_uses_transcript_parts(self):
        store.set_api_key("gemini", "test-only")
        store.save_config({"stt_provider": "gemini"})
        parts = [{"thought": True, "text": "internal"}, {"text": "check"}, {"text": "status"}]
        self.responses = [_json_resp({"candidates": [{"content": {"parts": parts}}]})]
        self.assertEqual(voice.transcribe_audio(_AUDIO, "audio/wav", draft=True)["text"], "check status")

    def test_draft_not_saved_or_executed_but_charged_and_edited_voice_stays_voice(self):
        store.save_config({"voice_scope": "readonly", "last_voice": {"text": "old"}})
        with patch.object(dispatcher, "chat_turn", return_value={"ok": True, "reply": "ok"}) as call:
            with self.assertRaises(HttpError):
                self.request(draft="1", execute="1")
            self.assertEqual(self.calls, [])
            self.assertEqual(self.request(draft="1").status, 200)
            self.assertGreater(store.budget_status()["used"], 0)
            self.assertEqual(store.load_config()["last_voice"]["text"], "old")
            call.assert_not_called()
            data = {"source": "voice", "text": "edited message", "voice_draft": True}
            ai_api.ai_chat(Request("POST", "/api/gw/ai/chat", body=json.dumps(data).encode()))
            self.assertEqual(call.call_args[1]["source"], "voice")
            self.assertEqual(store.load_config()["last_voice"]["text"], "edited message")
            store.save_config({"memory_enabled": False})
            ai_api.ai_chat(Request("POST", "/api/gw/ai/chat", body=json.dumps(data).encode()))
            self.assertIsNone(store.load_config()["last_voice"])
