"""API delivery retry is reserved for an explicit, bounded Telegram throttle."""
import json
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from kaskad.bot import telegram


def reply(code, delay=None):
    doc = {"ok": code == 200, "result": "sent", "error_code": code, "parameters": {"retry_after": delay}}
    return SimpleNamespace(status=code, body=json.dumps(doc).encode("utf-8"))


class SendRetryTest(unittest.TestCase):
    def setUp(self):
        self.pause = Mock()
        self.api = telegram.Api("synthetic", sleep=self.pause)

    def test_denial_and_other_errors_ignore_retry_hint(self):
        for code, delay in [(403, 3), (401, 3), (503, 3), (429, None), (429, -1), (429, telegram.RETRY_MAX + 1)]:
            with self.subTest(code=code, delay=delay), patch.object(telegram.socks, "request",
                                                                   return_value=reply(code, delay)) as send:
                with self.assertRaises(telegram.ApiError) as caught:
                    self.api.send_message(42, "test")
                self.assertEqual(code, caught.exception.code)
                self.assertEqual(1, send.call_count)
                self.pause.assert_not_called()

    def test_rate_limit_repeats_once_even_on_second_429(self):
        with patch.object(telegram.socks, "request", side_effect=[reply(429, 2), reply(429, 5)]) as send:
            with self.assertRaises(telegram.ApiError) as caught:
                self.api.send_message(42, "test")
        self.assertEqual(5, caught.exception.retry_after)
        self.assertEqual(2, send.call_count)
        self.pause.assert_called_once_with(2)
