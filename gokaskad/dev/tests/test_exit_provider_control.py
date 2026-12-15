"""Local-only lifecycle of a provider job and editorial model tiers."""
import concurrent.futures
import json
import os
import tempfile
import threading
import time
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from kaskad.ai import providers
from kaskad.bot import handlers_ai
from kaskad.exit_providers import control as q, sessions


class ProviderQueueTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.adapter = Mock()
        self.adapter.quote.return_value = dict(price="20.00", currency="RUB", binding="plan1")
        self.adapter.execute.return_value = "verified"
        for ctx in (patch.dict(os.environ, KASKAD_ROOT=temp.name),
                    patch.dict(q.ADAPTERS, adminvps=self.adapter),
                    patch.object(q, "_notify"), patch.object(q.browser, "run", side_effect=AssertionError)):
            ctx.start()
            self.addCleanup(ctx.stop)
        self.clock = patch.object(q.time, "time", return_value=1797000100).start()
        self.addCleanup(patch.stopall)

    def job(self):
        return q.ai_request("status", job_id=self.key)["job"]

    def draft(self):
        args = dict(action="order", count=2, target="basic")
        self.key = q.ai_request(**args)["job"]["job_id"]
        self.assertEqual(q.ai_request(**args)["job"]["job_id"], self.key)
        q.tick()
        self.assertEqual(self.job()["state"], "awaiting")
        self.approval_id = q.live(self.key)["job"]["approval_id"]
        self.adapter.execute.assert_not_called()

    def approve(self):
        return q.decide(self.key, True, approval_id=self.approval_id)

    def suspend(self):
        with q._db() as db:
            sessions._schema(db)
            sessions._discover(db, [("adminvps", "default")], 0)
        self.assertTrue(sessions.set_enabled("adminvps", "default", False)["ok"])

    def test_unverified_quotes_never_offer_approval(self):
        valid = self.adapter.quote.return_value
        for fields in ({"price": 1.25}, {"price": "0"}, {"price": "-2.00"}, {"price": True},
                       {"currency": "Z!Z"}, {"currency": None}, {"currency": "usd"},
                       {"binding": ""}, {"binding": " "}, {"binding": "x\n"}, {"binding": {}},
                       {"ok": False}, {"error": "unavailable"}, {"code": "estimate"}, {"count": 3}):
            with self.subTest(fields=fields):
                self.adapter.quote.return_value = dict(valid, **fields)
                jid = q.ai_request("order", target="basic")["job"]["job_id"]
                self.assertTrue(q.tick())
                job = q.live(jid)["job"]
                self.assertEqual((job["state"], job["code"]), ("blocked", "quote_required"))
                self.assertNotIn("approval_id", job)
                self.assertFalse(q.decide(jid, True, approval_id="1" * 64)["ok"])
        self.adapter.execute.assert_not_called()

    def test_admin_reference_only_and_never_reused(self):
        self.draft()
        self.assertNotIn("approval_id", self.job())
        self.assertNotIn("approval_id", q.ai_request("status")["jobs"][0])
        self.assertNotIn("approval_id", q.ai_request("order", count=2, target="basic")["job"])
        admin = q.ai_request("status", job_id=self.key, source="panel")["job"]
        self.assertIs(admin["can_approve"], True)
        self.assertEqual(admin["approval_id"], self.approval_id)
        for invalid in (None, True, [], "would execute", "f" * 64):
            self.assertFalse(q.decide(self.key, True, approval_id=invalid)["ok"])
        old = self.approval_id
        self.assertTrue(q.decide(self.key, False)["ok"])
        self.draft()
        self.assertNotEqual(self.approval_id, old)
        self.assertFalse(q.decide(self.key, True, approval_id=old)["ok"])
        self.assertTrue(self.approve()["ok"])
        self.assertFalse(self.approve()["ok"])
        self.assertTrue(q.tick())
        self.assertFalse(self.approve()["ok"])
        self.adapter.execute.assert_called_once()

    def test_missing_adapter_or_corrupt_fields_still_allow_cancellation(self):
        for key, value in (("account_id", "other"), ("target", "substitute"), ("count", 1),
                           ("price", "1.00"), ("currency", "USD"), ("provider", "aeza"),
                           ("expires_at", int(self.clock.return_value) + 9999),
                           ("_approval_id", None), ("_fingerprint", None), ("_fingerprint", "f" * 64)):
            self.draft()
            with q._db() as db:
                job = q._get(db, self.key)
                job[key] = value
                q._save(db, job, job["expires_at"])
            info = q.live(self.key)["job"]
            self.assertIs(info["can_approve"], False, key)
            self.assertNotIn("approval_id", info)
            self.assertFalse(self.approve()["ok"])
            self.assertTrue(q.decide(self.key, False)["ok"])
        self.draft()
        with patch.dict(q.ADAPTERS, clear=True):
            self.assertFalse(q.live(self.key)["job"]["can_approve"])
            self.assertFalse(self.approve()["ok"])
            self.assertTrue(q.decide(self.key, False)["ok"])
        self.adapter.execute.assert_not_called()

    def test_authorized_fields_must_still_match_before_execute(self):
        for key, value in (("price", "4.00"), ("target", "changed"), ("_approved_id", None)):
            self.draft()
            self.assertTrue(self.approve()["ok"])
            with q._db() as db:
                job = q._get(db, self.key)
                job[key] = value
                q._save(db, job, job["expires_at"])
            self.assertTrue(q.tick())
            self.assertEqual(self.job()["code"], "quote_changed")
        self.adapter.execute.assert_not_called()

    def test_pausing_stops_new_pending_and_approved_writes_but_not_cancellation(self):
        self.draft()
        self.suspend()
        self.assertFalse(q.live(self.key)["job"]["can_approve"])
        self.assertFalse(self.approve()["ok"])
        self.assertTrue(q.decide(self.key, False)["ok"])
        for action in ("order", "delete", "change_ip"):
            target = "basic" if action == "order" else "n-a0123456"
            self.assertEqual(q.ai_request(action, target=target), {"ok": False, "code": "disabled"})
        self.assertTrue(sessions.set_enabled("adminvps", "default", True)["ok"])
        self.draft()
        self.assertTrue(self.approve()["ok"])
        self.suspend()
        self.assertTrue(q.tick())
        self.assertEqual(self.job()["code"], "disabled")
        self.assertTrue(q.ai_request("balance", source="panel")["ok"])
        self.adapter.execute.assert_not_called()

    def test_pause_during_price_refresh_stops_execution(self):
        self.draft()
        self.assertTrue(self.approve()["ok"])
        quote = self.adapter.quote.return_value

        def refresh(_job):
            self.suspend()
            return quote

        self.adapter.quote.side_effect = refresh
        self.assertTrue(q.tick())
        self.assertEqual(self.job()["code"], "quote_changed")
        self.adapter.execute.assert_not_called()

    def test_single_human_approval_across_workers_then_provisioning(self):
        self.draft()
        self.adapter.execute.return_value = "provisioning"
        self.adapter.poll.return_value = "verified"
        self.assertNotIn("binding", json.dumps(q.overview()))
        self.assertFalse(q.decide(self.key, "true")["ok"])
        with concurrent.futures.ThreadPoolExecutor(4) as pool:
            decisions = list(pool.map(lambda actor: q.decide(self.key, True, actor, approval_id=self.approval_id),
                                      ["panel", "telegram"]))
            self.assertEqual(sum(int(d["ok"]) for d in decisions), 1)
            list(pool.map(lambda _: q.tick(), range(4)))
        self.assertEqual(self.job()["state"], "provisioning")
        self.adapter.execute.assert_called_once()
        self.assertEqual(self.adapter.execute.call_args[0][0]["count"], 2)
        self.assertFalse(q.tick())
        self.clock.return_value += 600
        self.assertTrue(q.tick())
        self.assertEqual(self.job()["state"], "done")
        self.adapter.execute.assert_called_once()
        self.assertFalse(self.approve()["ok"])

    def test_changed_price_or_binding_voids_authority(self):
        for update in ({"price": "21.00"}, {"binding": "another-plan"}, {"currency": "USD"}):
            self.draft()
            self.assertTrue(self.approve()["ok"])
            self.adapter.quote.return_value.update(update)
            q.tick()
            self.assertEqual(self.job()["code"], "quote_changed")
        self.adapter.execute.assert_not_called()

    def test_expiry_and_cancel(self):
        self.draft()
        self.clock.return_value += 601
        self.assertFalse(self.approve()["ok"])
        self.assertEqual(self.job()["state"], "expired")
        self.draft()
        self.assertTrue(q.decide(self.key, False)["ok"])
        self.assertFalse(self.approve()["ok"])
        self.assertFalse(q.tick())

    def test_lost_receipt_no_replay_or_driver_error_disclosure(self):
        self.draft()
        self.assertTrue(self.approve()["ok"])
        self.adapter.execute.side_effect = TimeoutError("PRIVATE")
        q.tick()
        self.assertEqual(self.job()["state"], "review")
        self.assertNotIn("PRIVATE", json.dumps(q.overview()))
        self.assertEqual(q.ai_request("order", target="basic", count=2)["job"]["job_id"], self.key)
        self.assertFalse(q.tick())
        self.adapter.execute.assert_called_once()

    def test_without_adapter_no_money_or_browser_mutation(self):
        with patch.dict(q.ADAPTERS, clear=True):
            for action in ("order", "delete", "change_ip"):
                target = "basic" if action == "order" else "n-a0123456"
                job = q.ai_request(action, target=target)["job"]
                self.assertEqual(job["code"], "adapter_required")
                self.assertFalse(q.decide(job["job_id"], True)["ok"])
            self.assertFalse(q.tick())
            q.browser.run.assert_not_called()

    def test_background_read_api_first_sanitized_after_panel_closed(self):
        self.adapter.read.return_value = dict(ok=True, code="ok", authenticated=True,
                                              services_count=2, password="PRIVATE")
        response = q.ai_request("services")
        t = threading.Thread(target=q.tick)
        t.start()
        job = q.wait_read(response, 2)["job"]
        t.join()
        self.assertEqual(job["result"]["services_count"], 2)
        self.assertNotIn("PRIVATE", json.dumps(job))
        q.browser.run.assert_not_called()

    def test_browser_fallback_and_sqlite_restart(self):
        with patch.dict(q.ADAPTERS, clear=True):
            self.key = q.ai_request("session_check")["job"]["job_id"]
            q.browser.run.side_effect = None
            q.browser.run.return_value = {"ok": False, "code": "login_required"}
            q.tick()
            self.assertEqual(self.job()["code"], "login_required")
            self.assertEqual(os.stat(q._path()).st_mode & 0o777, 0o600)

    def test_no_push_to_groups_or_approval_in_push(self):
        cfg = SimpleNamespace(token="test", bound=True, chat_id=-42, admins=[-42, 101])
        api = Mock()
        self.assertTrue(handlers_ai.send_provider_notice(
            dict(action="order", state="blocked", code="payment_required", job_id="a" * 16, provider="adminvps"),
            cfg=cfg, api=api, lang="ru"))
        api.send_message.assert_called_once()
        self.assertEqual(api.send_message.call_args.args[0], 101)
        self.assertIn("prov:show:", str(api.send_message.call_args))
        self.assertNotIn("prov:yes:", str(api.send_message.call_args))

    def test_ratings_are_independent_of_price_and_require_exact_identifiers(self):
        ids = ["gpt-6-luna", "gpt-6.1-terra", "gpt-6.2-sol", "gpt-6.2-astra", "gpt-6.3-astra"]
        price = dict(prompt="0.001", completion="0.002")
        self.assertEqual([providers.describe_model("openai", m, live_pricing=price)["stars"] for m in ids],
                         [2, 3, 4, 4, 5])
        self.assertIsNone(providers.describe_model("openai", "gpt-6.3-unknown", live_pricing=price)["stars"])
        self.assertEqual(providers.describe_model("openai", "gpt-5-mini-2026-12-01")["stars"], 2)
