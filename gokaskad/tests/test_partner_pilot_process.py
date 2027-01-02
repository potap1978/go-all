"""End-to-end local operator, SQLite, stdin worker protocol, real Chrome, fake WHMCS and installer."""
import inspect
import json
import os
from pathlib import Path
import time
import threading
import unittest
from unittest.mock import patch

from kaskad.exit_providers import browser, control, node_install, pilot, sessions, viewport
from tests import test_partner_whmcs_order as fixture
from tests.helpers import RootCase


@unittest.skipUnless(os.geteuid() and browser._binary(), "requires non-root headless Chrome")
class TestPilotProcess(RootCase):
    def setUp(self):
        super().setUp()
        self.existing_threads = set(threading.enumerate())
        self.secret_refs = []
        self.key = None
        self.assertFalse(os.path.isfile(control._path()))

    def tearDown(self):
        try:
            for thread in set(threading.enumerate()) - self.existing_threads:
                if thread.name == "k3-exit-pilot":
                    thread.join(6)
                    self.assertFalse(thread.is_alive())
        finally:
            super().tearDown()

    def source(self, provider, scenario):
        # Keep the normal isolated loader, driver and worker. Use only an in-memory
        # partner transport, a disposable browser profile and the synthetic host name.
        source = pilot._source(provider)
        marker = b'if __name__ == "__main__":\n    main()'
        self.assertEqual(source.count(marker), 1)
        env = "from email.message import Message\nfrom urllib.parse import parse_qsl\nw=driver\n"
        for key in ("ADMIN", "CLOUD", "CONFIG", "CART", "CHECKOUT", "SERVICE", "DETAIL", "TOKEN", "LABEL"):
            env += "%s=%r\n" % (key, getattr(fixture, key))
        env += inspect.getsource(fixture._Transport)
        env += """
NAME=sys.argv[3]
transport=_Transport(sys.argv[1], %r)
b._connect=lambda timeout, provider: transport
driver.pwd.getpwuid=lambda uid: types.SimpleNamespace(pw_dir=%r)
driver._pause=lambda delay: sys.exit(1)
real_approve=approve
def approve(quote):
    transport.approved=real_approve(quote)
    return transport.approved
""" % (scenario, self.root)
        return source.replace(marker, env.encode() + marker)

    def installer(self, host, secret, observe, *, host_key, trust):
        self.secret_refs.append(secret)
        self.assertEqual(host, "1.1.1.1")
        self.assertEqual(host_key, "")
        self.assertIsInstance(secret, bytearray)
        self.assertTrue(len(secret) >= 8)
        self.assertTrue(trust(host, "SHA256:" + "A" * 43))
        for step in ("install", "bind", "check"):
            observe(step)
        return {"ok": True, "code": "linked", "node_id": "n-1245abcd", "exits_count": 1,
                "goinstall_ok": True, "shield_ok": True, "traffic_ok": True}

    def wait_state(self, wanted):
        until = time.monotonic() + 25
        while time.monotonic() < until:
            job = pilot.handle({"op": "status", "job_id": self.key})["job"]
            if job["state"] == wanted:
                return job
            self.assertNotIn(job["state"], ("review", "failed", "cancelled", "done"),
                             (wanted, job["step"], job["code"]))
            time.sleep(.04)
        self.fail((wanted, job["state"], job["step"], job["code"]))

    def view(self, active=True):
        data = viewport.view({"kind": "pilot", "job_id": self.key})
        self.assertTrue(data["ok"])
        self.assertEqual(data["active"], active)
        return data["frames"]

    def drive(self, provider, scenario=""):
        sessions.record(dict(action="session_check", state="done", code="ok", provider=provider, account_id="local",
                             result={"authenticated": True, "ok": True}))
        with browser._locked(self.root, provider, "local") as path:
            gate = browser._Gate(path, "session_check", provider)
            gate.cookies.set_cookie(browser._transfer_cookie(["mock", "fixture", None], provider))
            gate._save()
            gate.mark_verified("local")
        request = {"op": "start", "provider": provider, "account_id": "local"}
        with patch.object(pilot, "_source", return_value=self.source(provider, scenario)), \
                patch.object(pilot, "_suggest", return_value=None), \
                patch.object(node_install, "install", side_effect=self.installer) as install:
            started = pilot.handle(request)
            self.assertTrue(started["ok"])
            self.key = started["job"]["job_id"]
            choice = self.wait_state("choose")
            frames = self.view()
            self.assertEqual(len(frames), 1)
            self.assertTrue(browser._picture(frames[0]["image"]))
            self.assertEqual(choice["plans"][0]["id"], "470")
            self.assertTrue(pilot.handle({"op": "select", "plan_id": "470", "job_id": self.key})["ok"])
            job = self.wait_state("awaiting")
            self.assertEqual(job["quote"]["name"], job["name"])
            self.assertEqual(job["quote"]["os"], "Ubuntu 24.04")
            self.assertEqual(job["quote"]["price"], "349.00" if provider == "adminvps" else "18.99")
            self.assertGreater(self.view()[0]["seq"], frames[0]["seq"])
            approve = dict(op="approve", job_id=self.key, approval_id=job["approval_id"], accept_terms=True)
            self.assertFalse(pilot.handle(dict(approve, ip_consent=1))["ok"])
            self.assertFalse(pilot.handle(dict(approve, accept_terms=False))["ok"])
            self.assertTrue(pilot.handle(approve)["ok"])
            self.assertFalse(pilot.handle(approve)["ok"])
            if scenario == "timeout":
                job = self.wait_state("review")
                self.assertEqual(job["code"], "order_uncertain")
                self.assertEqual(pilot.handle(request)["job"]["job_id"], self.key)
                self.assertFalse(self.view(False))
                install.assert_not_called()
                return
            trust = self.wait_state("trust")
            self.assertEqual(trust["order_id"], "111")
            self.assertFalse(self.view())
            self.assertFalse(pilot.handle(dict(op="trust", job_id=self.key, approval_id=approve["approval_id"]))["ok"])
            self.assertTrue(pilot.handle(dict(op="trust", job_id=self.key, approval_id=trust["approval_id"]))["ok"])
            job = self.wait_state("done")
            self.assertFalse(self.view(False))
            self.assertEqual(job["code"], "linked")
            self.assertEqual(job["node_id"], "n-1245abcd")
            self.assertNotIn("password", json.dumps(job))
            self.assertNotIn(b"synthetic-only", Path(control._path()).read_bytes())
            self.assertTrue(all(not any(ref) for ref in self.secret_refs))
            install.assert_called_once()

    def test_restart_after_paid_access_goes_directly_to_trust(self):
        self.restart_paid(False)

    def test_restart_after_missing_receipt_reconciles_without_new_order(self):
        self.restart_paid(True)

    def restart_paid(self, lost):
        provider = "adminvps"
        sessions.record(dict(action="session_check", state="done", code="ok", provider=provider, account_id="local",
                             result={"authenticated": True, "ok": True}))
        with browser._locked(self.root, provider, "local") as path:
            gate = browser._Gate(path, "session_check", provider)
            gate.cookies.set_cookie(browser._transfer_cookie(["mock", "fixture", None], provider))
            gate._save()
            gate.mark_verified("local")
        self.key = "cd" * 8
        quote = dict(label=fixture.LABEL, name=fixture.NAME, price="349.00", currency="RUB", term="month", os="Ubuntu 24.04")
        job = dict(job_id=self.key, provider=provider, account_id="local", name=fixture.NAME, state="running",
                   step="provision", _epoch="before-restart", created_at=int(time.time()), expires_at=int(time.time())+60,
                   paid_risk=True, _approved=True, _claimed=True, order_id="111", quote=quote, events=[dict(step="access")])
        if lost:
            job.pop("order_id")
            quote.update(ram_mb="2000")
            job.update(state="review", code="order_uncertain", step="order",
                       events=[dict(step=step) for step in ("cart", "order", "cart", "order")])
        with control._db() as db:
            pilot._load(db)
            pilot._save(db, job)
        with patch.object(pilot, "_source", return_value=self.source(provider, "native_recover")), \
                patch.object(node_install, "install", side_effect=self.installer) as install:
            pilot.recover_pending()
            pilot.recover_pending()
            trust = self.wait_state("trust")
            self.assertEqual(trust["order_id"], "invoice-777" if lost else "111")
            self.assertTrue(pilot.handle(dict(op="trust", job_id=self.key, approval_id=trust["approval_id"]))["ok"])
            self.assertEqual(self.wait_state("done")["code"], "linked")
            self.assertNotIn(b"synthetic-only", Path(control._path()).read_bytes())
            install.assert_called_once()

    def test_unfunded_cart_reopens_only_with_matching_product_and_hostname(self):
        for provider in ("adminvps", "cloudvps"):
            sessions.record(dict(action="session_check", state="done", code="ok", provider=provider, account_id="local",
                                 result={"authenticated": True, "ok": True}))
            with browser._locked(self.root, provider, "local") as path:
                gate = browser._Gate(path, "session_check", provider)
                gate.cookies.set_cookie(browser._transfer_cookie(["mock", "fixture", None], provider))
                gate._save()
                gate.mark_verified("local")
            funded = self.source(provider, "native_resume" if provider == "adminvps" else "cloud_resume")
            with patch.object(pilot, "_source", side_effect=[self.source(provider, "zero"), funded]), \
                    patch.object(pilot, "_suggest"), patch.object(node_install, "install") as install:
                request = {"op": "start", "provider": provider, "account_id": "local"}
                self.key = pilot.handle(request)["job"]["job_id"]
                self.wait_state("choose")
                self.assertTrue(pilot.handle(dict(op="select", job_id=self.key, plan_id="470"))["ok"])
                paused = self.wait_state("funding")
                self.assertFalse(paused["paid_risk"])
                self.assertNotIn("approval_id", paused)
                self.assertTrue(pilot.handle(dict(op="retry_funding", job_id=self.key))["ok"])
                job = self.wait_state("awaiting")
                self.assertEqual(job["name"], paused["name"])
                self.assertIn("approval_id", job)
                self.assertTrue(pilot.handle(dict(op="cancel", job_id=self.key))["ok"])
                install.assert_not_called()

    def test_browser_approval_and_trust(self):
        self.drive("adminvps")
        self.drive("cloudvps")

    def test_lost_payment_response_blocks_duplicate_job(self):
        self.drive("adminvps", "timeout")


class TestPilotState(RootCase):
    def setUp(self):
        super().setUp()
        self.key = "ab" * 8
        self.request = dict(kind="pilot", job_id=self.key)
        self.plans = [dict(id=str(i), label="VPS " + str(i), price=str(i+1), currency="RUB", term="month")
                      for i in range(2)]
        self.job = dict(job_id=self.key, state="choose", step="catalog", _epoch=pilot._EPOCH, paid_risk=False,
                        name="private-address", account_id="private-account", plans=self.plans, expires_at=time.time()+15)
        self.store()
        self.addCleanup(viewport.clear, "pilot", self.key)

    def store(self):
        with control._db() as db:
            pilot._load(db)
            pilot._save(db, self.job)

    def test_viewer_preserves_pro_product_and_dns_step(self):
        self.job.update(mode="pro", product="govless", domain="node.example.org", step="dns",
                        events=[dict(step="dns", ts=int(time.time()))])
        self.store()
        view = viewport.view(self.request)
        self.assertEqual((view["mode"], view["product"], view["domain"]), ("pro", "govless", "node.example.org"))
        self.assertEqual(view["trail"][-1]["step"], "dns")
        self.assertNotIn("private-account", str(view))

    def test_current_frame_only_and_no_frames_after_closing(self):
        import base64
        for i in range(2):
            frame = dict(image=base64.b64encode(bytes.fromhex("ffd8ff") + bytes([i])*16 + bytes.fromhex("ffd9")).decode(),
                         focus=[i, 2])
            viewport.publish("pilot", self.key, frame)
        live = viewport.view(self.request)
        self.assertEqual(len(live["frames"]), 1)
        self.assertEqual(live["frames"][0]["focus"], [1, 2])
        self.assertFalse(viewport.view(dict(self.request, after=live["frames"][0]["seq"]))["frames"])
        self.assertFalse(viewport.view(dict(self.request, after=-1))["ok"])
        self.assertNotIn(frame["image"].encode(), Path(control._path()).read_bytes())
        self.assertTrue(pilot.handle(dict(op="cancel", job_id=self.key))["ok"])
        self.assertFalse(viewport.view(self.request)["frames"])
        self.assertNotIn(("pilot", self.key), viewport._latest)

    def test_worker_cannot_offer_undersized_or_unknown_adminvps(self):
        self.job.update(provider="adminvps", state="running")
        self.store()
        for amount in [None, "1000", "1", "unknown", "1999"]:
            plan = self.plans[0] if amount is None else dict(self.plans[0], ram_mb=amount)
            with self.assertRaises(browser._Stop):
                pilot._interact(self.key, dict(kind="choose", plans=[plan]), self.fail)
        self.assertEqual(pilot.status(self.key)["state"], "running")

    def test_never_resume_checkout_or_consumed_receipt(self):
        quote = dict(label=fixture.LABEL, name=fixture.NAME, price="349.00", currency="RUB", term="month", os="Ubuntu 24.04")
        active = dict(self.job, provider="adminvps", name=fixture.NAME, state="running", step="provision",
                      _epoch="prior", created_at=int(time.time()), paid_risk=True, _approved=True, _claimed=True,
                      order_id="111", quote=quote, events=[dict(step="access")])
        with patch.object(pilot, "_launch") as launch, patch.object(pilot, "_enabled", return_value=True):
            for invalid in (dict(step="order"), dict(order_id=""), dict(_claimed=False), dict(_received=True),
                            dict(events=[]), dict(reviewed=True), dict(_resumed=True), dict(created_at=1),
                            dict(quote=dict(quote, name="other.example.org")), dict(provider="cloudvps")):
                self.job = dict(active, **invalid)
                self.store()
                pilot.recover_pending()
                launch.assert_not_called()

    def test_interrupted_checkout_cannot_restart(self):
        self.job.update(state="running", _epoch="prior", step="order", paid_risk=True, _approved=True)
        self.store()
        for _ in range(2):
            job = pilot.status(self.key)
            self.assertEqual((job["state"], job["code"]), ("review", "order_uncertain"))
            self.assertNotIn("_approved", job)
        self.assertFalse(pilot.handle(dict(op="cancel", job_id=self.key))["ok"])

    def test_public_comment_limited_to_verified_facts(self):
        from kaskad.ai import providers, store
        reply = {"text": '{"index":0,"reasons":["cheapest","unknown","memory","hourly","cheapest"]}',
                 "reasoning": "private-test", "analysis": "private-test"}
        with patch.object(store, "load_config", return_value={}), patch.object(store, "is_ai_configured", return_value=True), \
                patch.object(providers, "metered_chat_completion", return_value=reply):
            pilot._suggest(self.key, self.plans)
        view = viewport.view(self.request)
        self.assertEqual(view["comment"], {"plan": "VPS 0", "reasons": ["cheapest"]})
        self.assertNotIn("private-", str(view))
        self.assertNotIn("private-test", str(pilot.status()))
        self.assertEqual(pilot._recommendation('{"index":true,"reasons":[]}', dict(enumerate(self.plans))), (None, []))
        self.assertTrue(pilot.handle(dict(op="select", job_id=self.key, plan_id="1"))["ok"])
        self.assertNotIn("comment", viewport.view(self.request))

    def test_model_receives_only_catalog_and_can_only_recommend(self):
        from kaskad.ai import providers, store
        with patch.object(store, "load_config", return_value={}), patch.object(store, "is_ai_configured", return_value=True), \
                patch.object(providers, "metered_chat_completion") as model:
            model.return_value = {"text": "approve 1"}
            pilot._suggest(self.key, self.plans)
            self.assertNotIn("suggested", pilot.status(self.key))
            self.assertNotIn("private-", str(model.call_args))
            self.assertEqual(model.call_args.kwargs["tools"], [])
            model.return_value = {"text": "1"}
            pilot._suggest(self.key, self.plans)
            job = pilot.status(self.key)
            self.assertEqual(job["suggested"], "1")
            self.assertEqual(job["state"], "choose")
            self.assertFalse(job["paid_risk"])

    def test_resume_only_from_unpaid_cart_for_this_profile(self):
        j = dict(self.job, provider="adminvps", state="failed", step="order", updated_at=100)
        self.assertEqual(pilot._draft(j, "adminvps", "private-account", 200), ("private-address", 100))
        self.assertIsNone(pilot._draft(j, "adminvps", "other", 200))
        self.assertIsNone(pilot._draft(j, "adminvps", "private-account", 3701))
        for changes in (dict(paid_risk=True), dict(order_id="111"), dict(state="review"), dict(_claimed=True),
                        dict(_approved=True), dict(step="catalog")):
            self.assertIsNone(pilot._draft(dict(j, **changes), "adminvps", "private-account", 200))

    def test_unresolved_submit_cannot_be_reused_or_automatically_confirmed(self):
        job = dict(self.job, provider="adminvps", state="review", step="order", paid_risk=True, _claimed=True,
                   _approved=True, quote={"name": self.job["name"]}, created_at=100)
        self.assertIsNone(pilot._draft(job, "adminvps", "private-account", 200))
        job["reviewed"] = True
        self.assertEqual(pilot._draft(job, "adminvps", "private-account", 200), ("private-address", 100))
        self.assertIsNone(pilot._draft(dict(job, order_id="111"), "adminvps", "private-account", 200))
        self.assertIsNone(pilot._draft(job, "adminvps", "other", 200))
