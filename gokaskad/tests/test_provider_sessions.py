"""Session monitoring uses only fake queue jobs, fake metadata and a simulated Telegram API."""

import json
import os
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import Mock, patch

from kaskad.bot import config as bot_config
from kaskad.bot import handlers_ai
from kaskad.exit_providers import browser, control, sessions


def profile(provider="adminvps", account_id="default"):
    return {"provider": provider, "account_id": account_id}


def job(code="ok", provider="adminvps", account_id="default", action="session_check"):
    ok = code == "ok"
    return dict(profile(provider, account_id), action=action, state="done" if ok else "failed", code=code,
                result={"ok": ok, "authenticated": ok, "code": code, "private": "never-persist"})


class ProviderSessionsTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.clock = Mock(return_value=1800000000)
        self.profiles = Mock(return_value=[])
        self.enqueue = Mock(return_value={"ok": True, "job": {"state": "queued"}})
        self.send = Mock(return_value=True)
        for ctx in (patch.dict(os.environ, KASKAD_ROOT=tmp.name),
                    patch.object(sessions.time, "time", self.clock),
                    patch.object(browser, "profiles", self.profiles, create=True),
                    patch.object(browser, "run", side_effect=AssertionError("unexpected browser call")),
                    patch.object(control, "ai_request", self.enqueue),
                    patch.object(handlers_ai, "send_provider_session_notice", self.send)):
            ctx.start()
            self.addCleanup(ctx.stop)

    def test_no_db_before_login_or_task(self):
        self.profiles.return_value = [profile("other"), profile("aeza", "../bad"), None]
        self.assertFalse(sessions.maintain())
        self.assertEqual(sessions.list_status(), [])
        self.assertFalse(sessions.set_enabled("adminvps", "default", True)["ok"])
        sessions.record(job("login_required"))
        sessions.record(job("ok", action="order"))
        self.assertFalse(os.path.exists(control._path()))
        self.enqueue.assert_not_called()
        self.send.assert_not_called()

    def test_discover_one_per_pass_and_jitter_after_manual_read(self):
        self.profiles.return_value = [profile("aeza", "team"), profile("cloudvps", "test"), profile("other")]
        self.assertTrue(sessions.maintain())
        self.enqueue.assert_called_once_with("session_check", "aeza", "team", source="keepalive")
        self.assertEqual([p["status"] for p in sessions.list_status()], ["checking", "unknown"])
        self.assertTrue(sessions.maintain())
        self.assertFalse(sessions.maintain())
        self.assertEqual(self.enqueue.call_count, 2)
        sessions.record(job("ok", provider="aeza", account_id="team", action="invoices"))
        status = sessions.list_status()[0]
        self.assertEqual(set(status), {"provider", "account_id", "status", "last_ok", "checked_at", "next_check", "enabled"})
        self.assertEqual(status["last_ok"], self.clock())
        self.assertTrue(status["enabled"])
        self.assertEqual(status["status"], "active")
        self.assertTrue(900 <= status["next_check"] - self.clock() <= 1500)
        self.assertNotIn("never-persist", json.dumps(sessions.list_status()))
        self.assertEqual(os.stat(control._path()).st_mode & 0o777, 0o600)

    def test_existing_profile_can_be_activated_by_manual_read_and_disabled(self):
        sessions.record(job(action="services"))
        self.assertFalse(sessions.maintain())
        self.assertFalse(sessions.set_enabled("adminvps", "default", "false")["ok"])
        self.assertFalse(sessions.set_enabled("other", "default", True)["ok"])
        self.assertTrue(sessions.set_enabled("adminvps", "default", False)["ok"])
        sessions.record(job(action="balance"))
        self.clock.return_value += 3600
        self.assertFalse(sessions.maintain())
        self.assertFalse(sessions.list_status()[0]["enabled"])
        self.assertEqual(sessions.list_status()[0]["next_check"], 0)
        self.assertTrue(sessions.set_enabled("adminvps", "default", True)["ok"])
        with ThreadPoolExecutor(3) as pool:
            self.assertEqual(sum(pool.map(lambda _: sessions.maintain(), range(3))), 1)
        self.enqueue.assert_called_once()

    def test_loss_notifies_once_even_across_workers_until_authenticated_again(self):
        sessions.record(job())
        with ThreadPoolExecutor(4) as pool:
            list(pool.map(sessions.record, [job("login_required")] * 4))
        self.send.assert_called_once_with("adminvps", "default", "expired")
        self.assertEqual(sessions.list_status()[0]["status"], "expired")
        self.clock.return_value += 86400
        sessions.record(job("captcha_required"))
        self.assertEqual(sessions.list_status()[0]["status"], "captcha")
        self.assertFalse(sessions.maintain())
        self.assertEqual(self.send.call_count, 1)
        sessions.record(job("unavailable"))
        sessions.record(job("login_required"))
        self.assertEqual(self.send.call_count, 1)
        sessions.record(job())
        self.assertEqual(sessions.list_status()[0]["status"], "active")
        sessions.record(job("captcha_required"))
        self.assertEqual(self.send.call_count, 2)
        self.send.assert_called_with("adminvps", "default", "captcha")

    def test_failed_notice_retries_without_opening_browser_and_recovery_cancels(self):
        self.send.side_effect = [False, True, False]
        sessions.record(job())
        sessions.record(job("login_required"))
        self.clock.return_value += 299
        self.assertFalse(sessions.maintain())
        self.assertEqual(self.send.call_count, 1)
        self.clock.return_value += 1
        self.assertFalse(sessions.maintain())
        self.assertEqual(self.send.call_count, 2)
        sessions.record(job())
        sessions.record(job("captcha_required"))
        sessions.record(job())
        self.clock.return_value += 301
        self.assertFalse(sessions.maintain())
        self.assertEqual(self.send.call_count, 3)
        self.enqueue.assert_not_called()

    def test_backoff_is_bounded_and_cleared_on_recovery(self):
        sessions.record(job())
        previous = 0
        for _ in range(7):
            sessions.record(job("unavailable"))
            status = sessions.list_status()[0]
            self.assertEqual(status["status"], "error")
            delay = status["next_check"] - self.clock()
            self.assertTrue(max(1800, previous) <= delay <= 21600)
            previous = delay
            self.clock.return_value = status["next_check"] - 1
            self.assertFalse(sessions.maintain())
            self.clock.return_value += 1
            self.assertTrue(sessions.maintain())
        self.send.assert_not_called()
        sessions.record(job())
        status = sessions.list_status()[0]
        self.assertLessEqual(status["next_check"] - self.clock(), 1500)
        self.clock.return_value = status["next_check"]
        self.enqueue.return_value = {"ok": False, "code": "busy"}
        self.assertFalse(sessions.maintain())
        self.assertGreaterEqual(sessions.list_status()[0]["next_check"] - self.clock(), 1800)

    def test_bounded_inventory_and_separate_accounts(self):
        self.profiles.return_value = [profile("cloudvps", "team%d" % i) for i in range(1000)]
        sessions.maintain()
        self.assertEqual(len(sessions.list_status()), 64)
        self.assertEqual(self.enqueue.call_count, 1)
        sessions.record(job("login_required", "cloudvps", "team1"))
        sessions.record(job("login_required", "cloudvps", "team2"))
        self.assertEqual(self.send.call_count, 2)


class PrivateChatTest(unittest.TestCase):
    def test_real_config_string_ids_no_duplicates_or_groups_and_no_approval_button(self):
        cfg = bot_config.Config(dict(BOT_TOKEN="fake", BOT_CHAT_ID="-99", BOT_ADMINS="101 202 101 -50"))
        for lang in ("ru", "en"):
            for status in ("expired", "captcha"):
                api = Mock()
                self.assertTrue(handlers_ai.send_provider_session_notice(
                    "aeza", "account_one", status, api=api, cfg=cfg, lang=lang))
                self.assertEqual(sorted(c.args[0] for c in api.send_message.call_args_list), [101, 202])
                for call in api.send_message.call_args_list:
                    self.assertIn("account_one", call.args[1])
                    self.assertIn("aeza", call.args[1])
                    self.assertNotIn("ai.tg.", call.args[1])
                    self.assertIsNone(call.kwargs["markup"])
        api = Mock()
        self.assertFalse(handlers_ai.send_provider_session_notice("other", "test", "expired", api=api, cfg=cfg))
        api.send_message.assert_not_called()
        handlers_ai.send_provider_notice(dict(profile("cloudvps"), action="delete", job_id="a" * 16,
                                              code="confirmation", state="awaiting"), api=api, cfg=cfg, lang="en")
        self.assertEqual(sorted(c.args[0] for c in api.send_message.call_args_list), [101, 202])


class ProviderWorkerIntegrationTest(unittest.TestCase):
    def test_maintenance_queue_source_loss_and_manual_recovery(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, KASKAD_ROOT=tmp), \
                patch.object(browser, "profiles", return_value=[profile("cloudvps", "billing")]), \
                patch.object(browser, "status", return_value={"available": True}), \
                patch.object(browser, "run") as worker, patch.dict(control.ADAPTERS, {}, clear=True), \
                patch.object(handlers_ai, "send_provider_session_notice") as push, \
                patch.object(time, "time", return_value=1800000000) as clock:
            worker.return_value = {"ok": True, "authenticated": True, "code": "ok"}
            self.assertTrue(sessions.maintain())
            self.assertTrue(control.tick())
            self.assertFalse(worker.call_args.kwargs["visual"])
            self.assertTrue(callable(worker.call_args.kwargs["observe"]))
            self.assertEqual(worker.call_args.args, ("cloudvps", "billing", "session_check"))
            self.assertEqual(sessions.list_status()[0]["status"], "active")
            with control._db() as db:
                first = json.loads(db.execute("SELECT doc FROM jobs").fetchone()[0])
                self.assertEqual(first["source"], "keepalive")
            self.assertFalse(sessions.maintain())
            clock.return_value = sessions.list_status()[0]["next_check"]
            worker.return_value = {"ok": False, "code": "login_required"}
            self.assertTrue(sessions.maintain())
            self.assertTrue(control.tick())
            push.assert_called_once_with("cloudvps", "billing", "expired")
            self.assertEqual(control.panel_status()["sessions"][0]["status"], "expired")
            self.assertFalse(sessions.maintain())
            worker.return_value = {"ok": True, "authenticated": True, "code": "ok"}
            control.ai_request("services", "cloudvps", "billing", source="panel", visual=True)
            self.assertTrue(control.tick())
            self.assertTrue(worker.call_args.kwargs["visual"])
            self.assertEqual(sessions.list_status()[0]["status"], "active")
            clock.return_value = sessions.list_status()[0]["next_check"]
            worker.return_value = {"ok": False, "code": "captcha_required"}
            self.assertTrue(sessions.maintain())
            self.assertTrue(control.tick())
            self.assertEqual(push.call_count, 2)
            push.assert_called_with("cloudvps", "billing", "captcha")
