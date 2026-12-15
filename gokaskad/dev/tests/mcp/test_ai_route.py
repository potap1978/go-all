"""Offline transport and panel regressions for the AI proxy setting."""
# k3-select: files=lib/kaskad/ai/*,lib/kaskad/panel/ai_api.py
import json
import os
from types import SimpleNamespace
from unittest.mock import patch

from kaskad.ai import dispatcher, oauth, providers as p, store
from kaskad.gw import pins, policy, xray
from kaskad.i18n import tr
from kaskad.panel import ai_api
from kaskad.panel.routes import HttpError, Request
from tests.mcp.test_w2_2e_ai_mcp import _SandboxTestCase, _json_resp


class AiRouteTest(_SandboxTestCase):
    def setUp(self):
        super().setUp()
        os.environ.pop("KASKAD_AI_PROXY", None)
        self.cfg = store.save_config({"provider": "openai", "cloud_use_proxy": True})
        self.fake = _json_resp({"choices": [{"message": {"content": "ok"}}], "text": "offline"})
        self.direct = self.mock(p, "_pinned_direct_request", return_value=self.fake)
        self.socks = self.mock(p.socks, "request", return_value=self.fake)
        self.port = self.mock(p, "_port_open", return_value=False)
        self.bot = self.mock(p.bot_config, "load", return_value=SimpleNamespace(proxy=""))
        self.actual_target = self.mock(xray, "balancer_info", return_value=None)

    def mock(self, target, name, **kw):
        m = patch.object(target, name, **kw)
        self.addCleanup(m.stop)
        return m.start()

    def chat(self, cfg=None):
        return p.chat_completion([{"role": "user", "content": "offline"}], cfg=cfg or self.cfg,
                                 model="gpt-4o-mini", api_key="placeholder")

    def status(self):
        return json.loads(ai_api.ai_status(Request("GET", "/api/gw/ai/status")).body)["route"]

    def test_a4_no_listener_no_direct_call_or_dns_until_enabled(self):
        # Two enabled exits in the fixture do not supply an AI route.
        route = self.status()
        self.assertEqual((route["via"], route["exit_id"], route["exit_label"]), ("unavailable", "", ""))
        with patch.object(p, "_DNS_RESOLVER") as dns, self.assertRaises(p.ProviderError) as err:
            self.chat()
        self.assertEqual(err.exception.status, 503)
        self.assertEqual(err.exception.message, tr("ai.err.proxy_unavailable"))
        dns.assert_not_called()
        self.direct.assert_not_called()
        self.socks.assert_not_called()
        self.port.reset_mock()
        self.cfg = store.save_config({"cloud_use_proxy": False})
        result = self.chat()
        self.assertEqual((result["via"], result["exit_label"], self.status()["via"]), ("direct", "", "direct"))
        self.port.assert_not_called()
        self.direct.assert_called_once()
        self.socks.assert_not_called()

    def test_cloud_and_local_transcription_follow_their_routes(self):
        for fn in (lambda: p.transcribe_gemini_inline(b"audio", api_key="placeholder"),
                   lambda: p.transcribe_whisper_compat(b"audio", provider="groq", api_key="placeholder"),
                   lambda: p.transcribe_whisper_compat(b"audio", provider="openai", api_key="placeholder"),
                   lambda: p.transcribe_whisper_compat(b"audio", provider="custom", base_url="https://voice.invalid"),
                   lambda: p.transcribe_whisper_compat(b"audio", provider="custom", base_url="https://203.0.113.3"),
                   lambda: p.list_models(api_key="placeholder"), lambda: p.test_connection(api_key="placeholder")):
            with self.assertRaises(p.ProviderError) as err:
                fn()
            self.assertEqual(err.exception.status, 503)
        with self.assertRaises(oauth.OAuthError) as err:
            oauth.start_oauth("openai", flow="device")
        self.assertEqual(err.exception.status, 503)
        self.direct.assert_not_called()
        self.socks.assert_not_called()
        local = {"provider": "custom", "base_url": "http://127.0.0.1:11000"}
        self.assertEqual(p.transcribe_whisper_compat(b"audio", **local)["via"], "direct")
        self.direct.assert_called_once()
        self.cfg = store.save_config({"ollama_use_proxy": True})
        with self.assertRaises(p.ProviderError):
            p.transcribe_whisper_compat(b"audio", **local)
        with self.assertRaises(p.ProviderError):
            self.chat(dict(self.cfg, provider="ollama"))
        self.direct.assert_called_once()

    def test_panel_blocks_chat_dictation_and_sign_in_without_billing(self):
        store.set_oauth_bundle("openai", {"access_token": "placeholder"}, activate_provider=True)
        req = Request("POST", "/api/gw/ai/chat", body=b'{"text":"hello", "lang":"en"}')
        result = json.loads(ai_api.ai_chat(req).body)
        self.assertFalse(result["ok"])
        self.assertEqual(result["error"], tr("ai.err.proxy_unavailable", "en"))
        with patch.object(dispatcher, "chat_turn") as dispatch:
            for mode in ("draft", "execute"):
                req = Request("POST", "/api/gw/ai/transcribe", headers={"content-type": "audio/wav"},
                              body=b"RIFF" + bytes(1024), query={mode: "1", "lang": "ru"})
                with self.assertRaises(HttpError) as err:
                    ai_api.ai_transcribe(req)
                self.assertEqual(err.exception.status, 503)
                self.assertEqual(err.exception.text, tr("ai.err.proxy_unavailable", "ru"))
            dispatch.assert_not_called()
        for endpoint in (ai_api.ai_test, ai_api.ai_models):
            with self.assertRaises(HttpError) as err:
                endpoint(Request("POST", "/", headers={"x-kaskad-lang": "en", "accept-language": "ru"}))
            self.assertEqual(err.exception.status, 503)
            self.assertEqual(err.exception.text, tr("ai.err.proxy_unavailable", "en"))
        self.assertEqual(store.budget_status()["used"], 0)
        self.assertIsNone(store.load_config()["last_voice"])
        self.direct.assert_not_called()
        self.socks.assert_not_called()
        store.save_config({"cloud_use_proxy": False})
        req = Request("POST", "/api/gw/ai/transcribe", headers={"content-type": "audio/wav"},
                      body=b"RIFF" + bytes(1024), query={"draft": "1"})
        self.assertEqual(json.loads(ai_api.ai_transcribe(req).body)["text"], "offline")
        self.direct.assert_called_once()
        self.port.return_value = True
        store.save_config({"cloud_use_proxy": True})
        self.assertEqual(json.loads(ai_api.ai_transcribe(req).body)["text"], "offline")
        self.socks.assert_called_once()
        self.assertEqual(self.socks.call_args[1]["proxy"].port, 10808)
        self.direct.assert_called_once()

    def test_listener_and_pool_failover_never_claim_the_first_configured_exit(self):
        self.port.side_effect = lambda host, port: port == 12699
        doc = {"gw_all": "gx-e-1111111111"}
        self.mock(pins, "read", return_value=doc)
        for target in ("gx-e-1111111111", "gx-e-2222222222", "direct", "block", None, "gx-e-1111111111"):
            doc["gw_all"] = target
            self.actual_target.return_value = target
            if target and target.startswith("gx-"):
                res = self.chat()
                self.assertEqual((res["via"], res["exit_label"]), ("proxy", ""))
                self.assertEqual(self.socks.call_args[1]["proxy"].port, 12699)
            else:
                with self.assertRaises(p.ProviderError):
                    self.chat()
            route = self.status()
            self.assertEqual((route["exit_id"], route["exit_label"]), ("", ""))
            self.assertEqual(route["via"], "proxy" if target and target.startswith("gx-") else "unavailable")
        self.assertEqual(self.socks.call_count, 3)
        self.assertEqual(self.actual_target.call_count, 3)
        self.direct.assert_not_called()

    def test_collector_decision_not_yet_applied_by_xray(self):
        self.port.side_effect = lambda host, port: port == 12699
        self.mock(pins, "read", return_value={"gw_all": "gx-e-2222222222"})
        for stale in ("direct", "block", "gx-e-1111111111", None):
            self.actual_target.return_value = stale
            with self.assertRaises(p.ProviderError) as err:
                self.chat()
            self.assertEqual(err.exception.status, 503)
        self.direct.assert_not_called()
        self.socks.assert_not_called()

    def test_pool_with_a_direct_fallback_cannot_be_forced_as_an_ai_proxy(self):
        doc = policy.default_doc()
        doc["groups"][0]["fail"] = "direct"
        self.mock(p.state, "load", return_value={"gateway": {"exit_policy": doc}})
        self.mock(pins, "read", return_value={"gw_all": "gx-e-1111111111"})
        self.port.side_effect = lambda host, port: port == 12699
        for px in ("", "socks5h://localhost:12699", "socks5h://127.0.0.1:12699"):
            with self.assertRaises(p.ProviderError):
                self.chat(dict(self.cfg, proxy_url=px))
        self.direct.assert_not_called()
        self.socks.assert_not_called()

    def test_explicit_proxy_wins_and_never_downgrades_on_error(self):
        self.port.return_value = True
        os.environ["KASKAD_AI_PROXY"] = "socks5h://127.0.0.1:12345"
        custom = dict(self.cfg, proxy_url="socks5h://127.0.0.1:23456")
        self.assertEqual(self.chat(custom)["via"], "custom")
        self.assertEqual(self.socks.call_args[1]["proxy"].port, 23456)
        self.assertEqual(self.chat()["exit_label"], "")
        self.assertEqual(self.socks.call_args[1]["proxy"].port, 12345)
        with self.assertRaises(p.ProviderError) as err:
            self.chat(dict(self.cfg, proxy_url="invalid"))
        self.assertEqual(err.exception.message, tr("ai.err.proxy_invalid"))
        self.port.assert_not_called()
        self.socks.side_effect = OSError("offline")
        with self.assertRaises(p.ProviderError) as err:
            self.chat(custom)
        self.assertEqual(err.exception.status, 503)
        self.assertEqual(self.socks.call_count, 3)
        self.direct.assert_not_called()
        self.assertEqual(self.chat(dict(custom, cloud_use_proxy=False))["via"], "direct")
        self.direct.assert_called_once()

    def test_proxy_loss_during_codex_model_discovery_is_not_success(self):
        store.set_oauth_bundle("openai", {"access_token": "placeholder"}, activate_provider=True)
        self.port.return_value = True
        self.socks.side_effect = OSError("listener stopped")
        with self.assertRaises(p.ProviderError) as err:
            p.list_models()
        self.assertEqual(err.exception.status, 503)
        self.socks.assert_called_once()
        self.direct.assert_not_called()

    def test_route_switch_rejects_unintentional_direct_values(self):
        for field in ("cloud_use_proxy", "ollama_use_proxy"):
            for value in (None, 0, "", "false"):
                with self.assertRaises(HttpError) as err:
                    ai_api.ai_save_config(Request("PUT", "/", body=json.dumps({field: value}).encode()))
                self.assertEqual(err.exception.status, 400)
        self.assertTrue(store.load_config()["cloud_use_proxy"])
        self.assertTrue(store._normalize_config({"cloud_use_proxy": None})["cloud_use_proxy"])
