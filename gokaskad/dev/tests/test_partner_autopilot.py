"""Contracts across the provider worker, the dashboard and the model."""
import json
import os
import tempfile
import unittest
from unittest.mock import patch

from kaskad.ai import dispatcher
from kaskad.exit_providers import control, activity, sessions, aeza, promo, browser, pilot


class PartnerAutopilotTest(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        for ctx in (patch.dict(os.environ, KASKAD_ROOT=work.name),
                    patch.object(browser, "profiles", return_value=[]),
                    patch.object(aeza, "profiles", return_value=[])):
            ctx.start()
            self.addCleanup(ctx.stop)

    def test_result_journal_is_read_only_and_separate_from_review(self):
        self.assertEqual(pilot.handle({"op":"results"})["results"], [])
        self.assertFalse(pilot.handle({"op":"results","job_id":"a"*16})["ok"])
        self.assertFalse(pilot.handle({"op":"results"}, automatic=True)["ok"])
        with control._db() as db:
            pilot._latest(db)
            for i,state in enumerate(["failed","done","cancelled","review","recoverable","running","awaiting"]):
                pilot._save(db,dict(job_id=str(i)*16, provider="adminvps", state=state, mode="lite",
                                    updated_at=100+i, product="goamnezia", _secret="hidden", host="192.0.2.1",
                                    account_id="private", events=["history"]), touch=False)
        recent = pilot.handle({"op":"results"})["results"]
        self.assertEqual([r["state"] for r in recent], ["cancelled","done","failed"])
        self.assertFalse(recent[1]["verified"])
        self.assertEqual(set(recent[0]), {"job_id","provider","state","product","mode","updated_at"})
        self.assertEqual(pilot.status("0"*16)["updated_at"], 100)
        with control._db() as db:
            self.assertTrue(pilot._pending(pilot._latest(db,"3"*16)))
            self.assertEqual(pilot._latest(db)["state"],"awaiting")

    def test_catalog_and_denials(self):
        partners = control.panel_status()["partners"]
        self.assertEqual([(p["id"], p["families"], len(p["promos"])) for p in partners],
                         [("adminvps", [4], 4), ("cloudvps", [4], 1), ("aeza", [4, 6], 0)])
        for p in partners:
            self.assertTrue(p["url"].startswith("https://vk.cc/"))
            job = control.ai_request("order", p["id"], target="plan")["job"]
            self.assertEqual((job["state"], job["code"]), ("blocked", "adapter_required"))
            self.assertFalse(control.decide(job["job_id"], True)["ok"])
        self.assertFalse(control.ai_request("session_check", "external")["ok"])
        self.assertFalse(control.ai_request("promo", target="OFF60")["ok"])
        for attrs in ({"source": "panel"}, {"visual": True}, {"url": "https://example.com"}):
            self.assertEqual(dispatcher._provider_risk(dict(action="session_check", **attrs)), "blocked")

    def test_coupon_only_from_panel_matched_to_provider(self):
        for name, code in (("cloudvps", "antenka12"), ("aeza", "OFF60"), ("adminvps", "x")):
            self.assertFalse(control.ai_request("promo", name, source="panel", target=code)["ok"])
        j = control.ai_request("promo", "cloudvps", source="panel", target="OFF60")["job"]
        with patch.object(promo, "run", return_value={"ok": False, "code": "unconfirmed"}) as apply:
            self.assertTrue(control.tick())
            self.assertEqual(apply.call_count, 1)
            self.assertEqual(control.live(j["job_id"])["job"]["state"], "failed")
            self.assertFalse(control.tick())

    def test_read_only_api_does_not_start_chromium_or_publish_keys(self):
        with patch.object(browser, "run", side_effect=AssertionError), patch.object(aeza, "run") as call:
            call.return_value = {"ok": True, "code": "ok", "authenticated": True, "balance": "123.45",
                                 "currency": "RUB", "credential": "hidden"}
            j = control.ai_request("balance", "aeza", visual=True, source="panel")["job"]
            self.assertFalse(j["visual"])
            self.assertTrue(control.tick())
            doc = control.live(j["job_id"])
            self.assertNotIn("hidden", json.dumps(doc))
            self.assertEqual(doc["job"]["result"]["balance"], "123.45")
            self.assertEqual(sessions.list_status()[0]["status"], "active")
            self.assertEqual(control.ai_request("invoices", "aeza")["job"]["state"], "blocked")
            self.assertFalse(control.tick())

    def test_watch_lease_and_keepalive_deduplication(self):
        with patch.object(control.time, "monotonic", return_value=1600) as clock, \
                patch.object(browser, "status", return_value={"capabilities": {"cloudvps": {"visual": True}}}), \
                patch.object(browser, "run", return_value={"ok": True, "code": "ok", "authenticated": True}):
            control.watch()
            self.assertTrue(control.ai_request("session_check", "cloudvps")["job"]["visual"])
            self.assertTrue(control.tick())
            for _ in range(3):
                self.assertFalse(control.ai_request("session_check", "cloudvps", source="keepalive")["job"]["visual"])
                self.assertTrue(control.tick())
            self.assertEqual(len(control.overview()["jobs"]), 2)
            clock.return_value += 19
            self.assertFalse(control.ai_request("session_check", "cloudvps")["job"]["visual"])

    def test_panel_claims_queued_check_and_disabled_profile_cancels_background(self):
        with patch.object(browser, "run", return_value={"ok": True, "code": "ok", "authenticated": True}) as run:
            control.ai_request("session_check", "cloudvps", source="keepalive")
            j = control.ai_request("session_check", "cloudvps", source="panel", visual=True)["job"]
            self.assertTrue(j["visual"])
            self.assertEqual(j["source"], "panel")
            self.assertTrue(control.tick())
            self.assertFalse(control.tick())
            self.assertTrue(run.call_args.kwargs["visual"])
            queued = control.ai_request("session_check", "cloudvps", source="keepalive")["job"]
            self.assertTrue(sessions.set_enabled("cloudvps", "default", False)["ok"])
            self.assertTrue(control.tick())
            self.assertEqual(control.live(queued["job_id"])["job"]["state"], "cancelled")
            self.assertEqual(run.call_count, 1)

    def test_live_events_no_geometry_history_credentials_or_page_content(self):
        def work(*args, observe, visual):
            for _ in range(45):
                observe(dict(step="frame", boxes=[[2, 2, 13, 5]], roles=["field"], focus=[5, 5],
                             view="dashboard", engine="chromium", password="PRIVATE"))
            observe(dict(step="frame", focus=["PRIVATE", 2]))
            observe(dict(step="PRIVATE"))
            return {"ok": True, "code": "ok", "authenticated": True}

        key = control.ai_request("session_check", source="panel", visual=True)["job"]["job_id"]
        with patch.object(browser, "run", side_effect=work):
            self.assertTrue(control.tick())
        doc = control.live(key)
        self.assertNotIn("PRIVATE", json.dumps(doc))
        self.assertEqual(len(doc["events"]), 24)
        self.assertEqual(doc["frames"], [])
        self.assertNotIn("boxes", json.dumps(doc))
        self.assertNotIn("boxes", json.dumps(control.overview()))
        self.assertFalse(control.live("invalid")["ok"])
        with patch.object(activity.time, "monotonic", return_value=10**12):
            self.assertFalse(control.live(key)["frames"])
