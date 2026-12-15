"""Private exit approvals through Telegram. No real messages, providers or worker."""
import re
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from kaskad.bot import exit_tasks as tg, handlers_ai as ai
from kaskad.exit_providers import exit_tasks as backend

KEY = "1234567890abcdef"
OTHER = "f" * 16
NAME = "k3-123456789abc.example.com"
FP = "SHA256:" + "X" * 43
SECRET = "test-private-field"
BUTTON = r"prov:exit:[0-9a-f]{16}:[0-9a-f]{24}"


def _job(state="awaiting", **extra):
    quote = dict(label="VPS Helsinki & FI", name=NAME, term="month", os="Ubuntu 24.04", currency="RUB",
                 ram_mb="2000", price="139.60", renewal="349.00", promo="applied")
    job = dict(job_id=KEY, state=state, count=2, position=1, product="govless", provider="adminvps",
               account_id="private", api_exit=False, step="order", name=NAME, quote=quote, paid_risk=False,
               expires_at=int(time.time())+600, approval_id="c"*64, _secret=SECRET, details=SECRET, _epoch=SECRET)
    job.update(extra)
    return job


def _buttons(markup):
    return [b["callback_data"] for row in markup["inline_keyboard"] for b in row]


class TestTelegramExit(unittest.TestCase):
    def setUp(self):
        self.cfg = SimpleNamespace(bound=True, token="mock", chat_id=-10, admins=(20, 21, -30))
        self.ctx = SimpleNamespace(app=SimpleNamespace(cfg=self.cfg, lang=lambda: "ru"), chat_id=20, user_id=20,
                                   message_id=100, send=Mock(), reply=Mock(), clear_state=Mock())
        self.job = _job()
        self.get = Mock(side_effect=lambda key=None: self.job)
        self.submit = Mock(return_value=True)
        for obj, attr, replacement in ((backend, "get", self.get), (backend, "submit", self.submit),
                                        (backend.pilot, "handle", Mock(side_effect=AssertionError("cross-process write"))),
                                        (backend.pilot, "status", Mock(side_effect=AssertionError("cross-process status")))):
            p = patch.object(obj, attr, replacement)
            p.start()
            self.addCleanup(p.stop)
        tg._REVIEWS.clear()
        self.addCleanup(tg._REVIEWS.clear)

    def call(self, data="prov:exit:" + KEY):
        self.ctx.reply.reset_mock()
        ai.cb_providers(self.ctx, data)
        self.ctx.reply.assert_called_once()
        args, kwargs = self.ctx.reply.call_args
        markup = kwargs["markup"]
        self.assertFalse(kwargs["preview"])
        self.assertNotIn(SECRET, str((args, markup)))
        self.assertNotIn("c"*64, str((args, markup)))
        self.assertNotIn("ai.tg.", str((args, markup)))
        links = _buttons(markup)
        self.assertTrue(all(len(v.encode()) <= 64 for v in links))
        return args[0], [v for v in links if re.fullmatch(BUTTON, v)]

    def test_ai_result_and_current_task_only_for_private_admin(self):
        with patch.object(ai.store, "load_config", return_value={}), patch.object(
                tg.control, "overview", return_value={"jobs": []}):
            for chat_id, user_id, key, show in ((20, 20, KEY, True), (20, 20, "bogus", False),
                                                (20, 20, 12, False), (-10, 20, KEY, False),
                                                (20, 21, KEY, False), (78, 78, KEY, False)):
                self.ctx.chat_id, self.ctx.user_id = chat_id, user_id
                ai._send_ai_result(self.ctx, {"ok": True, "reply": "Task", "exit_task": key}, "ru")
                markup = self.ctx.send.call_args.kwargs["markup"]
                self.assertEqual(_buttons(markup) if markup else [], ["prov:exit:" + KEY] if show else [])
            self.ctx.chat_id = self.ctx.user_id = 20
            ai.cmd_providers(self.ctx)
            self.assertIn("prov:exit", _buttons(self.ctx.reply.call_args.kwargs["markup"]))
            self.call("prov:exit")
            self.get.assert_called_once_with(None)
            self.submit.assert_not_called()

    def test_notification_is_status_only_and_never_to_group(self):
        api = Mock()
        for state in ("awaiting", "trust", "login", "funding", "ip_wait", "review", "recoverable", "failed", "done"):
            api.reset_mock()
            job = _job(state, host="1.1.1.1", host_key=FP)
            self.assertTrue(tg.send_notice(job, api, self.cfg, "en"))
            self.assertEqual({c.args[0] for c in api.send_message.call_args_list}, {20, 21})
            for c in api.send_message.call_args_list:
                self.assertEqual(_buttons(c.kwargs["markup"]), ["prov:exit:" + KEY])
                for withheld in (SECRET, "private", job["approval_id"], job["host"], FP, NAME, "139.60"):
                    self.assertNotIn(withheld, str(c))
        api.reset_mock()
        for bad in (_job("running"), _job(job_id="old"), _job(provider="other"), _job(account_id="review_guest")):
            self.assertFalse(tg.send_notice(bad, api, self.cfg, "en"))
        api.send_message.assert_not_called()

    def test_review_before_approval_and_consume_all_buttons_once(self):
        text, buttons = self.call()
        for item in ("1 из 2", "goVLESS Lite", "goInstaller", "Helsinki &amp; FI", "139.60 RUB", "349.00 RUB",
                     "OFF60", "IP:22", "iwtsy.com", "VK", NAME, "с баланса"):
            self.assertIn(item, text)
        self.submit.assert_not_called()
        self.assertEqual(len(buttons), 2)
        expected = backend.stamp(self.job)
        self.call(buttons[0])
        self.call(buttons[0])
        self.call(buttons[1])
        self.submit.assert_called_once_with(KEY, "approve", expected)

    def test_only_the_reviewing_admin_and_message_can_confirm(self):
        _, (approve, cancel) = self.call()
        for chat, uid, mid in ((-10, 20, 100), (20, 21, 100), (20, 20, None), (20, 20, True), (20, 20, 0),
                               (78, 78, 100), (21, 21, 100), (20, 20, 101)):
            self.ctx.chat_id, self.ctx.user_id, self.ctx.message_id = chat, uid, mid
            self.ctx.reply.reset_mock()
            ai.cb_providers(self.ctx, approve)
            self.submit.assert_not_called()
            if (chat, uid, mid) not in ((21, 21, 100), (20, 20, 101)):
                self.ctx.reply.assert_not_called()
        self.ctx.chat_id, self.ctx.user_id, self.ctx.message_id = 20, 20, 100
        self.call(cancel)
        self.submit.assert_called_once_with(KEY, "cancel", backend.stamp(self.job))

    def test_expiry_revision_and_cross_task_fail_closed(self):
        for changed in (dict(state="trust"), dict(approval_id="b"*64), dict(job_id=OTHER),
                        dict(quote=dict(self.job["quote"], price="999.00")), dict(_bot_command={"op": "approve"})):
            self.job = _job()
            _, buttons = self.call()
            self.job.update(changed)
            self.call(buttons[0].replace(KEY, self.job["job_id"]))
            self.submit.assert_not_called()
        self.job = _job()
        _, buttons = self.call()
        with patch.object(tg.time, "monotonic", return_value=time.monotonic()+121):
            self.call(buttons[0])
        _, latest = self.call()
        with patch.object(tg.control, "overview", return_value={"jobs": []}):
            ai.cb_providers(self.ctx, "prov:list:0")
        self.call(latest[0])
        self.submit.assert_not_called()

    def test_aeza_hourly_consent_is_not_a_monthly_order(self):
        self.ctx.app.lang = lambda: "en"
        quote = dict(label="Helsinki", name="k3-" + KEY, term="hour", os="Ubuntu 24.04", price="0.50",
                     renewal="0.75", estimate="53.75", currency="EUR")
        self.job = _job(api_exit=True, provider="aeza", product="goamnezia", quote=quote, name=quote["name"])
        text, buttons = self.call()
        for item in ("Auto-renewal", "0.50 EUR", "0.75 EUR", "72-hour", "53.75 EUR", "goAmnezia Pro Lite",
                     "IP:22", "iwtsy.com", "24 hours", "Each additional server"):
            self.assertIn(item, text)
        self.call(buttons[0])
        self.submit.assert_called_once_with(KEY, "approve_hourly", backend.stamp(self.job))
        quote["estimate"] = "1.00"
        self.assertFalse(self.call()[1])

    def test_trust_after_fingerprint_review_only(self):
        self.job = _job("trust", paid_risk=True, host="1.1.1.1", host_key=FP)
        text, buttons = self.call()
        self.assertIn(FP, text)
        self.assertIn("1.1.1.1:22", text)
        self.job["host_key"] = FP.replace("X", "Y")
        self.call(buttons[0])
        self.submit.assert_not_called()
        _, buttons = self.call()
        self.call(buttons[0])
        self.submit.assert_called_once_with(KEY, "trust", backend.stamp(self.job))
        for invalid in (dict(host_key=SECRET), dict(host="127.0.0.1"), dict(approval_id=None)):
            self.job.update(invalid)
            self.assertFalse(self.call()[1])

    def test_non_purchase_commands_and_terminal_states(self):
        for state, op in (("funding", "retry_funding"), ("ip_wait", "retry_ip"), ("recoverable", "recover")):
            self.job = _job(state, paid_risk=state != "funding")
            if state == "funding":
                self.job["quote"] = dict(label="VPS FI", price="12.99", currency="BYN", term="month")
            self.submit.reset_mock()
            _, buttons = self.call()
            self.call(buttons[0])
            self.submit.assert_called_once_with(KEY, op, backend.stamp(self.job))
        for state in ("failed", "review", "done", "cancelled"):
            self.job = _job(state, traffic_ok=True, goinstall_ok=True, shield_ok=True, next_id=OTHER)
            text, buttons = self.call()
            self.assertFalse(buttons)
            if state == "done":
                self.assertEqual(text.count("подтверждено"), 3)
                self.assertIn("prov:exit:" + OTHER, _buttons(self.ctx.reply.call_args.kwargs["markup"]))

    def test_reject_unconfirmed_terms_and_malformed_routes(self):
        for job in (_job(expires_at=1), _job(approval_id="x"), _job(quote={}), _job(position=3),
                    _job(quote=dict(self.job["quote"], renewal="340.00")), _job(product="other")):
            self.job = job
            self.assertFalse(self.call()[1])
        self.get.reset_mock()
        for invalid in ("approve", "prov:exit:" + KEY + ":approve", "prov:exit:approve:" + KEY, "prov:exit:123"):
            ai.cb_providers(self.ctx, invalid)
        self.submit.assert_not_called()
        self.get.assert_not_called()

    def test_review_pro_and_bind_domain_to_one_approval(self):
        domain = "k3-test.example.com"
        for provider, clue in (("adminvps", "браузер"), ("cloudvps", "вручную"), ("aeza", "API")):
            with self.subTest(provider=provider):
                self.submit.reset_mock()
                self.job = _job(provider=provider, count=1, domain=domain)
                operation = "approve"
                if provider == "aeza":
                    operation = "approve_hourly"
                    self.job.update(api_exit=True, mode="pro", name="k3-" + KEY,
                                    quote=dict(label="Helsinki", name="k3-" + KEY, os="Ubuntu 24.04", term="hour",
                                               price="0.50", renewal="0.75", estimate="53.75", currency="EUR"))
                text, buttons = self.call()
                for expected in (domain, "goVLESS Pro", "A-запись", "свободного", "нового VPS", clue):
                    self.assertIn(expected, text)
                self.assertNotIn(" Lite", text)
                self.assertNotIn(domain, str(self.ctx.reply.call_args.kwargs["markup"]))
                self.assertEqual(len(buttons), 2)
                old = backend.stamp(self.job)
                self.job["domain"] = "changed.example.com"
                self.assertNotEqual(backend.stamp(self.job), old)
                self.call(buttons[0])
                self.submit.assert_not_called()
                _, buttons = self.call()
                self.call(buttons[0])
                stamp = backend.stamp(self.job)
                self.submit.assert_called_once_with(KEY, operation, stamp)
                request = dict(op=operation, until=time.time()+60, stamp=stamp)
                with patch.object(backend.pilot, "handle") as handle:
                    backend._dispatch(self.job, request)
                    data = handle.call_args.args[0]
                    self.assertIs(data["dns_consent"], True)
                    self.assertIs(data["accept_terms"], True)
                    self.assertIs(data["ip_consent"], True)
                    self.assertEqual(data.get("auto_renew", False), provider == "aeza")
                    self.job["domain"] = domain
                    backend._dispatch(self.job, request)
                    handle.assert_called_once()

    def test_missing_pro_terms_cannot_turn_into_lite_or_get_dns_consent(self):
        for extra in (dict(mode="pro"), dict(mode="lite", domain="k3-test.example.com"), dict(domain="example.com"),
                      dict(domain="<b>bad</b>"), dict(domain="k3-test.example.com", count=2)):
            self.job = _job(**dict({"count": 1}, **extra))
            self.assertFalse(self.call()[1])
            with patch.object(backend.pilot, "handle") as handle:
                backend._dispatch(self.job, dict(op="approve", until=time.time()+60, stamp=backend.stamp(self.job)))
                handle.assert_not_called()
        self.job = _job(mode="lite")
        self.assertNotIn("DNS", self.call()[0])
        with patch.object(backend.pilot, "handle") as handle:
            backend._dispatch(self.job, dict(op="approve", until=time.time()+60, stamp=backend.stamp(self.job)))
            self.assertNotIn("dns_consent", handle.call_args.args[0])

    def test_dns_recovery_exposes_record_only_in_private_task_without_new_order(self):
        self.ctx.app.lang = lambda: "en"
        for code in ("dns_pending", "dns_conflict", "dns_unavailable"):
            self.submit.reset_mock()
            self.job = _job("recoverable", provider="adminvps", host="1.1.1.1", code=code, step="dns",
                            product="goamnezia", count=1, paid_risk=True, order_id="123",
                            domain="k3-test.example.com", mode="pro")
            text, buttons = self.call()
            self.assertIn("goAmnezia Pro", text)
            self.assertIn(self.job["host"], text)
            self.assertIn(self.job["domain"], text)
            self.assertIn("DNS", text)
            self.assertEqual(len(buttons), 1)
            self.call(buttons[0])
            self.submit.assert_called_once_with(KEY, "recover", backend.stamp(self.job))
            api = Mock()
            self.assertTrue(tg.send_notice(self.job, api, self.cfg, "en"))
            self.assertNotIn(self.job["host"], str(api.send_message.call_args_list))
            self.assertNotIn(self.job["domain"], str(api.send_message.call_args_list))
            self.job["host"] = "127.0.0.1"
            self.assertFalse(self.call()[1])
