"""Only actual audio downloads may proceed to speech recognition and an AI action."""
from types import SimpleNamespace
from unittest.mock import Mock, patch

from kaskad.ai import voice
from kaskad.bot import handlers_ai, telegram
from kaskad.net import socks
from tests.helpers import RootCase


AUDIO = b"OggS" + bytes(64)
PAGE = b"<html>Temporary storage outage</html>".ljust(len(AUDIO), b" ")


def response(status, body, mime="application/octet-stream"):
    headers = [("Content-Type", mime)] if mime else []
    return socks.Response(status, "", headers, body)


class VoiceDownloadTest(RootCase):
    def setUp(self):
        super().setUp()
        self.api = telegram.Api("synthetic", proxy="test-proxy")
        self.meta = {"file_path": "voice/sample.oga", "file_size": len(AUDIO)}
        self.api.call = Mock(return_value=self.meta)
        guard = patch.object(socks, "request")
        self.fetch = guard.start()
        self.addCleanup(guard.stop)

    def test_binary_download_accepts_telegram_audio_containers_and_bounds_read(self):
        del self.meta["file_size"]
        for header in (b"OggS", b"ID3", b"\xff\xfb", b"\x1a\x45\xdf\xa3", b"RIFF1234WAVE", b"1234ftyp"):
            body = header + bytes(64)
            self.fetch.return_value = response(200, body)
            self.assertEqual(body, handlers_ai.download_telegram_file(self.api, "sample"))
            options = self.fetch.call_args[1]
            self.assertEqual(voice.MAX_AUDIO_BYTES, options["limit"])
            self.assertEqual(self.api.proxy, options["proxy"])

    def test_bad_responses_do_not_reach_transcriber_or_dispatcher(self):
        cfg = SimpleNamespace(chat_id=42, bound=True, admins=[])
        ctx = SimpleNamespace(app=SimpleNamespace(cfg=cfg, lang=lambda: "en"),
                              chat_id=42, user_id=42, api=self.api, send=Mock())
        for reply in (response(302, AUDIO), response(403, AUDIO), response(206, AUDIO),
                      response(200, AUDIO, "TEXT/HTML; charset=utf-8"), response(200, PAGE),
                      response(200, PAGE, None), response(200, PAGE, "audio/ogg"),
                      response(200, AUDIO[:-1]), response(200, b"")):
            self.fetch.reset_mock()
            self.fetch.return_value = reply
            with patch.object(voice, "resolve_stt_backend", return_value="custom"), \
                    patch.object(voice, "transcribe_audio") as stt, \
                    patch.object(handlers_ai.dispatcher, "chat_turn") as turn:
                result = handlers_ai.handle_voice(ctx, {"file_id": "sample"})
            self.assertFalse(result["ok"])
            self.assertNotIn("outage", result["error"])
            self.assertEqual(1, self.fetch.call_count)
            stt.assert_not_called()
            turn.assert_not_called()

    def test_reject_invalid_metadata_before_fetch(self):
        for value, status in ((-1, 502), (True, 502), ("bad", 502), (voice.MAX_AUDIO_BYTES + 1, 413)):
            self.meta["file_size"] = value
            with self.assertRaises(voice.VoiceError) as caught:
                handlers_ai.download_telegram_file(self.api, "sample")
            self.assertEqual(status, caught.exception.status)
        self.fetch.assert_not_called()

    def test_limit_applied_even_when_size_is_unknown(self):
        del self.meta["file_size"]
        self.fetch.return_value = response(200, AUDIO)
        with self.assertRaises(voice.VoiceError) as caught:
            handlers_ai.download_telegram_file(self.api, "sample", max_bytes=40)
        self.assertEqual(413, caught.exception.status)
        self.assertEqual(40, self.fetch.call_args[1]["limit"])
