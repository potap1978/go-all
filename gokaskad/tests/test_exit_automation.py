"""Exit goals are durable, money and SSH consent are single-use. No live services."""
import json
import time
import unittest
from unittest.mock import patch

from kaskad.ai import dispatcher
from kaskad.exit_providers import aeza_trial, billing, browser, control, exit_plan, exit_tasks, pilot, sessions
from tests import test_partner_aeza_exit as hourly


class TestBackgroundGoal(unittest.TestCase):
    def setUp(self):
        self.env = hourly.TestHourly()
        self.env.setUp()
        self.addCleanup(self.env.doCleanups)
        self.addCleanup(self.env.tearDown)
        self.addCleanup(self.stop)
        self.wait = self.env.wait

    def stop(self):
        job = exit_tasks.get()
        if job and job["state"] in pilot._ACTIVE:
            pilot.handle(dict(op="cancel", job_id=job["job_id"]))

    def goal(self, **extra):
        data = dict(action="create_exit", provider="aeza", account_id="local", country="Finland",
                    max_price="4", currency="RUB")
        data.update(extra)
        response = dispatcher._invoke_provider(data, "ru")
        self.assertTrue(response["ok"], response)
        self.assertEqual(response["data"]["job"]["state"], "ready")
        self.key = response["data"]["job"]["job_id"]
        exit_tasks.tick()

    def submit(self, op):
        stamp = exit_tasks.stamp(exit_tasks.get())
        self.assertTrue(exit_tasks.submit(self.key, op, stamp))
        self.assertFalse(exit_tasks.submit(self.key, op, stamp))
        result = exit_tasks.tick()
        self.assertTrue(result["ok"], result)
        self.assertFalse(exit_tasks.submit(self.key, op, stamp))

    def pay(self):
        quoted = self.wait("awaiting")
        self.env.post.assert_not_called()
        status = dispatcher._invoke_provider(dict(action="exit_status", job_id=self.key), "ru")
        self.assertTrue(status["ok"])
        self.assertNotIn(quoted["approval_id"], json.dumps(status))
        self.assertNotIn("quote", status["data"]["job"])
        self.assertFalse(exit_tasks.submit(self.key, "approve", exit_tasks.stamp(exit_tasks.get())))
        self.submit("approve_hourly")
        self.wait("ip_wait")
        self.env.install.assert_not_called()
        with control._db() as db:
            j = pilot._latest(db)
            j["next_check"] = int(time.time())-1
            pilot._save(db, j)
        exit_tasks.tick()
        return self.wait("trust")

    def test_mixed_batch_waits_for_each_approval_and_next_account(self):
        self.goal(count=2, second_product="govless")
        self.pay()
        self.submit("trust")
        until = time.monotonic()+3
        while exit_tasks.get()["job_id"] == self.key and time.monotonic() < until:
            time.sleep(.01)
        first, nxt = pilot.status(self.key), pilot.status()
        self.assertEqual(first["state"], "done")
        self.assertTrue(first["traffic_ok"] and first["goinstall_ok"] and first["shield_ok"])
        self.assertEqual(first["next_id"], nxt["job_id"])
        self.assertEqual(nxt["batch_id"], first["job_id"])
        self.assertEqual((nxt["position"], nxt["product"], nxt["account_id"]), (2, "govless", "local"))
        self.assertNotIn("approval_id", nxt)
        exit_tasks.tick()
        self.wait("awaiting")
        self.env.post.assert_called_once()

    def test_goals_resume_from_login_in_panel_process_only(self):
        with patch.object(pilot, "_signed", return_value=False):
            self.goal()
            self.assertEqual(self.wait("login")["code"], "login_required")
        exit_tasks.tick()
        self.wait("awaiting")
        self.assertFalse(pilot.prepare(dict(provider="aeza"))["ok"])
        with patch.object(pilot, "_EPOCH", "bot"):
            self.assertEqual(exit_tasks.get()["state"], "awaiting")
            self.assertEqual(dispatcher._invoke_provider({"action": "exit_status"}, "en")["data"]["job"]["state"], "awaiting")
        self.submit("cancel")
        self.env.post.assert_not_called()

    def test_paused_profile_and_expired_manual_catalog_cannot_start_an_order(self):
        data = dict(op="start_hourly", account_id="local", auto_pick=False)
        self.assertTrue(sessions.set_enabled("aeza", "local", False)["ok"])
        with patch.object(pilot, "_launch") as launch:
            self.assertEqual(pilot.handle(data), {"ok": False, "code": "profile_paused"})
            launch.assert_not_called()
        sessions.set_enabled("aeza", "local", True)
        with patch.object(pilot, "_drive", side_effect=browser._Stop("login_required")):
            result = pilot.handle(data)
            self.assertTrue(result["ok"], result)
            self.key = result["job"]["job_id"]
            self.wait("login")
            self.wait_worker()
        self.assertEqual(pilot.handle(dict(op="resume", job_id=self.key))["code"], "login_required")
        self.env.post.assert_not_called()

    def test_stale_catalog_session_resumes_only_with_new_login(self):
        with patch.object(pilot, "_drive", side_effect=browser._Stop("login_required")) as drive:
            self.goal()
            self.wait("login")
            self.wait_worker()
            exit_tasks.tick()
            drive.assert_called_once()
        self.assertFalse(pilot.handle(dict(op="resume", job_id=self.key))["ok"])
        sessions.record(dict(action="session_check", state="done", code="ok", provider="aeza",
                             account_id="local", result={"authenticated": True, "ok": True}))
        exit_tasks.tick()
        self.assertEqual(self.wait("awaiting")["job_id"], self.key)
        self.env.post.assert_not_called()

    def test_notice_only_on_new_job_and_retry_failed_delivery(self):
        self.goal()
        self.wait("awaiting")
        with patch("kaskad.bot.exit_tasks.send_notice", side_effect=[False, True]) as send:
            with control._db() as db:
                j = pilot._latest(db)
                j.pop("_notify")
                pilot._save(db, j)
            exit_tasks.notify()
            send.assert_not_called()
            with control._db() as db:
                j = pilot._latest(db)
                j["_notify"] = True
                pilot._save(db, j)
            exit_tasks.notify()
            exit_tasks.notify()
            send.assert_called_once()
            with control._db() as db:
                j = pilot._latest(db)
                j["_notice_due"] = 0
                pilot._save(db, j)
            exit_tasks.notify()
            exit_tasks.notify()
            self.assertEqual(send.call_count, 2)

    def test_balance_observed_never_auto_pays(self):
        self.env.balance = 0
        self.goal()
        self.wait("funding")
        self.env.balance = 100
        with patch.object(billing, "status", return_value=dict(ok=True, balance="100.00", currency="RUB")):
            exit_tasks.tick()
        self.wait("awaiting")
        self.env.post.assert_not_called()

    def test_unknown_or_unprotected_result_is_not_a_success_probe_only_retry(self):
        def bad(*args, **kwargs):
            return dict(self.env.link(*args, **kwargs), shield_ok=False)
        self.env.install.side_effect = bad
        self.goal()
        self.pay()
        self.submit("trust")
        job = self.wait("recoverable")
        self.assertEqual(job["code"], "protection_failed")
        self.assertFalse(job["shield_ok"])
        self.assertFalse(aeza_trial.public())
        self.wait_worker()
        check = dict(code="linked", ok=True, node_id=job["node_id"], exits_count=1,
                     traffic_ok=True, shield_ok=True, goinstall_ok=True)
        with patch.object(pilot.node_install, "recheck", return_value=check) as probe:
            self.submit("recover")
            self.wait("done")
            probe.assert_called_once_with(job["node_id"], job["host"])
        self.env.post.assert_called_once()
        self.env.install.assert_called_once()
        self.assertEqual(len(aeza_trial.public()), 1)

    def wait_worker(self):
        until = time.monotonic()+4
        while self.key in pilot._WORKERS and time.monotonic() < until:
            time.sleep(.03)

    def test_trust_expired_only_exact_service_can_resume(self):
        self.goal()
        old = self.pay()
        with control._db() as db:
            j = pilot._latest(db)
            j["expires_at"] = int(time.time())-1
            pilot._save(db, j)
        self.assertEqual(self.wait("recoverable")["code"], "expired")
        self.wait_worker()
        self.assertFalse(pilot.prepare(dict(provider="aeza"))["ok"])
        self.env.row["ip"] = "8.8.8.8"
        self.submit("recover")
        self.assertEqual(self.wait("recoverable")["host"], old["host"])
        self.wait_worker()
        self.env.row["ip"] = old["host"]
        self.env.ip.side_effect = [dict(verdict="ok", regions=4)]
        self.submit("recover")
        fresh = self.wait("trust")
        self.assertNotEqual(old["approval_id"], fresh["approval_id"])
        self.assertFalse(pilot.handle(dict(op="trust", job_id=self.key, approval_id=old["approval_id"]))["ok"])
        self.submit("trust")
        self.assertEqual(self.wait("done")["order_id"], old["order_id"])
        self.env.post.assert_called_once()
        with control._db() as db:
            self.assertNotIn("synthetic-only", "\n".join(db.iterdump()))

    def test_price_ceiling_and_unsupported_constraints(self):
        for args in (dict(auto_pick=False), dict(approval_id="1"*64), dict(shield=False), dict(count=True),
                     dict(max_price=1), dict(max_price="20"), dict(country="../"), dict(product="unsupported")):
            self.assertEqual(dispatcher._provider_risk(dict(action="create_exit", provider="aeza", **args)), "blocked")
        self.assertFalse(exit_plan.permitted(dict(currency="RUB", max_price="11"),
                                            dict(label="FI", price="4", renewal="15", currency="RUB")))
        self.goal(max_price="3")
        self.assertEqual(self.wait("failed")["code"], "no_match")
        self.env.post.assert_not_called()

    def test_telegram_request_bound_to_quote_version(self):
        self.goal()
        self.wait("awaiting")
        stamp = exit_tasks.stamp(exit_tasks.get())
        self.assertTrue(exit_tasks.submit(self.key, "approve_hourly", stamp))
        with control._db() as db:
            j = pilot._latest(db)
            j["quote"]["renewal"] = "8.00"
            pilot._save(db, j)
        exit_tasks.tick()
        self.assertEqual(self.wait("awaiting")["quote"]["renewal"], "8.00")
        self.env.post.assert_not_called()
        self.assertFalse(exit_tasks.submit(self.key, "approve_hourly", stamp))
