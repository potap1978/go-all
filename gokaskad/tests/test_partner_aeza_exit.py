"""Only synthetic orders, network, payments, installer and bot delivery."""
import json
import time
import threading
from unittest.mock import patch

from kaskad.exit_providers import aeza, aeza_exit, aeza_trial, control, pilot, sessions
from tests.helpers import RootCase


class TestHourly(RootCase):
    def setUp(self):
        super().setUp()
        self.existing_threads = set(threading.enumerate())
        self.product = dict(id=42, type={"slug": "vps"}, name="FI", isPublic=True, isAvailable=True,
                            parameters={"ram": 2}, tags=[], prices={"base": {"hour": 4, "month": 500}})
        self.quote = dict(availability=dict(status="ok", resourcesAvailable=True, ipv4Available=True),
                          prolongPrice=4, totalPrice=4, items=[dict(slug="service_price", price=4)])
        self.name = "k3-" + "a"*16
        self.row = dict(id=777, ownerId=99, product=dict(id=42, typeSlug="vps"), ip="1.1.1.1",
                        paymentTerm="hour", autoProlong=True, status="active", price=4,
                        parameters=dict(os="ubuntu_2404", username="root"),
                        secureParameters=dict(password="synthetic-only"))
        self.balance = 1000
        self.monthly = 500
        self.os = [{"slug": "ubuntu_2404"}]
        sessions.record(dict(action="session_check", state="done", code="ok", provider="aeza",
                             account_id="local", result={"authenticated": True, "ok": True}))
        self.mock(aeza, "_get", side_effect=self.read)
        self.mock(aeza, "_read", return_value=b"fake-key")
        self.mock(pilot, "_suggest")
        self.original_post = aeza._post_order
        self.post = self.mock(aeza, "_post_order", side_effect=self.order)
        self.install = self.mock(pilot.node_install, "install", side_effect=self.link)
        self.ip = self.mock(pilot.iwtsy, "check", side_effect=[dict(verdict="ok", regions=2),
                                                             dict(verdict="ok", regions=3)])

    def tearDown(self):
        try:
            for thread in set(threading.enumerate()) - self.existing_threads:
                if thread.name == "k3-exit-pilot":
                    thread.join(6)
                    self.assertFalse(thread.is_alive())
        finally:
            super().tearDown()

    def mock(self, obj, name, **kwargs):
        p = patch.object(obj, name, **kwargs)
        result = p.start()
        self.addCleanup(p.stop)
        return result

    def read(self, path, key):
        if path == aeza._PRODUCTS:
            return dict(total=1, items=[self.product])
        if path == aeza._OS:
            return self.os
        if path == aeza._ROUTES["session_check"]:
            return dict(id=99, status="active", balance=self.balance, currency="RUB")
        if path == "/api/v2/services/orders/price?productId=42&paymentTerm=hour&termCount=1":
            return self.quote
        if path == "/api/v2/services/777":
            return dict(self.row, name=self.name)
        if path == "/api/v2/services/777/prices":
            return {"prices": {"month": self.monthly}}
        self.fail("unexpected route")

    def order(self, key, product_id, count, name, term, *, exit_node):
        self.name = name
        self.assertEqual((product_id, count, term, exit_node), (42, 1, "hour", True))
        return dict(transactions=[dict(serviceId=777, id=55, status="performed", type="buy",
                                       amount=-4, bonusAmount=0)])

    def link(self, host, secret, observe, *, host_key, trust):
        self.assertEqual(secret, b"synthetic-only")
        self.assertTrue(trust(host, "SHA256:" + "B"*43))
        for s in ("ssh", "install", "bind", "check"):
            observe(s)
        return dict(ok=True, code="linked", node_id="n-1245abcd", exits_count=1,
                    goinstall_ok=True, shield_ok=True, traffic_ok=True)

    def wait(self, state):
        until = time.monotonic() + 5
        while time.monotonic() < until:
            job = pilot.status()
            if job["state"] == state:
                return job
            if job["state"] not in pilot._ACTIVE:
                break
            time.sleep(.02)
        self.fail((state, job["state"], job["step"], job["code"]))

    def choose(self):
        self.assertTrue(pilot.handle(dict(op="start_hourly", account_id="local"))["ok"])
        job = self.wait("choose")
        self.assertEqual([p["id"] for p in job["plans"]], ["42:hour"])
        self.assertTrue(pilot.handle(dict(op="select", job_id=job["job_id"], plan_id="42:hour"))["ok"])
        job = self.wait("awaiting")
        self.assertEqual(job["quote"]["estimate"], "288.00")
        return dict(op="approve_hourly", job_id=job["job_id"], approval_id=job["approval_id"],
                    accept_terms=True, ip_consent=True, auto_renew=True)

    def test_approved_once_ip_gate_before_ssh_then_record_trial(self):
        data = self.choose()
        for field in ("accept_terms", "ip_consent", "auto_renew"):
            self.assertFalse(pilot.handle(dict(data, **{field: False}))["ok"])
        self.assertFalse(pilot.handle(dict(op="approve", job_id=data["job_id"], approval_id=data["approval_id"],
                                           accept_terms=True, ip_consent=True))["ok"])
        self.post.assert_not_called()
        self.assertTrue(pilot.handle(data)["ok"])
        self.assertFalse(pilot.handle(data)["ok"])
        self.wait("ip_wait")
        self.install.assert_not_called()
        self.assertTrue(pilot.handle(dict(op="retry_ip", job_id=data["job_id"]))["ok"])
        job = self.wait("trust")
        self.assertTrue(pilot.handle(dict(op="trust", job_id=data["job_id"], approval_id=job["approval_id"]))["ok"])
        self.assertEqual(self.wait("done")["code"], "linked")
        self.assertEqual(self.ip.call_count, 2)
        self.post.assert_called_once()
        self.install.assert_called_once()
        self.assertFalse(any(self.install.call_args.args[1]))
        self.assertEqual(aeza_trial.public()[0]["state"], "testing")
        with control._db() as db:
            exported = "\n".join(db.iterdump())
        for private in ("fake-key", "synthetic-only", "secureParameters"):
            self.assertNotIn(private, exported)

    def test_price_change_rejects_before_post(self):
        data = self.choose()
        self.quote["prolongPrice"] = 9
        self.assertTrue(pilot.handle(data)["ok"])
        job = self.wait("failed")
        self.assertEqual(job["code"], "price_changed")
        self.assertFalse(job["paid_risk"])
        self.post.assert_not_called()

    def low_funds(self):
        self.balance = 0
        self.assertTrue(pilot.handle(dict(op="start_hourly", account_id="local"))["ok"])
        job = self.wait("choose")
        self.assertTrue(pilot.handle(dict(op="select", job_id=job["job_id"], plan_id="42:hour"))["ok"])
        paused = self.wait("funding")
        self.assertFalse(paused["paid_risk"])
        self.assertEqual(paused["quote"]["price"], "4.00")
        self.assertNotIn("approval_id", paused)
        self.post.assert_not_called()
        return dict(op="retry_funding", job_id=job["job_id"])

    def test_recheck_preserves_order_and_needs_fresh_approval(self):
        retry = self.low_funds()
        self.assertFalse(pilot.handle(dict(retry, amount=4))["ok"])
        until = pilot.status()["expires_at"]
        self.assertTrue(pilot.handle(retry)["ok"])
        self.assertEqual(self.wait("funding")["expires_at"], until)
        self.balance = 50
        with patch.object(pilot, "_EPOCH", "after-restart"):
            self.assertTrue(pilot.handle(retry)["ok"])
            self.assertFalse(pilot.handle(retry)["ok"])
            job = self.wait("awaiting")
            self.assertEqual(job["job_id"], retry["job_id"])
            self.assertFalse(job["paid_risk"])
            self.assertTrue(pilot.handle(dict(retry, op="cancel"))["ok"])
        self.post.assert_not_called()
        self.install.assert_not_called()

    def test_balance_changed_after_confirmation_revokes_approval(self):
        approval = self.choose()
        self.balance = 0
        self.assertTrue(pilot.handle(approval)["ok"])
        job = self.wait("funding")
        self.balance = 50
        self.assertTrue(pilot.handle(dict(op="retry_funding", job_id=job["job_id"]))["ok"])
        self.assertNotEqual(self.wait("awaiting")["approval_id"], approval["approval_id"])
        self.assertFalse(pilot.handle(approval)["ok"])
        self.assertTrue(pilot.handle(dict(op="cancel", job_id=job["job_id"]))["ok"])
        self.post.assert_not_called()

    def test_funding_pause_expires(self):
        retry = self.low_funds()
        expiry = pilot.status()["expires_at"]
        with patch.object(pilot.time, "time", return_value=expiry+1):
            self.assertEqual(pilot.status()["code"], "expired")
        self.assertFalse(pilot.handle(retry)["ok"])
        self.post.assert_not_called()

    def test_new_price_while_funding_cannot_be_approved(self):
        retry = self.low_funds()
        self.product["prices"]["base"]["hour"] = 9
        self.balance = 50
        self.assertTrue(pilot.handle(retry)["ok"])
        self.assertEqual(self.wait("failed")["code"], "price_changed")
        self.post.assert_not_called()

    def test_missing_image(self):
        self.os.clear()
        self.assertTrue(pilot.handle(dict(op="start_hourly", account_id="local"))["ok"])
        self.assertEqual(self.wait("failed")["code"], "no_compatible_plan")
        self.post.assert_not_called()

    def test_wrong_owner_no_access_no_retry(self):
        data = self.choose()
        self.row["ownerId"] = 88
        self.assertTrue(pilot.handle(data)["ok"])
        self.assertEqual(self.wait("review")["code"], "order_uncertain")
        self.post.assert_called_once()
        self.ip.assert_not_called()
        self.install.assert_not_called()

    def test_order_payload_limited_to_approved_exit(self):
        connect = self.mock(aeza, "_connect")
        self.mock(aeza, "_response", return_value={})
        with patch.object(aeza, "_post_order", self.original_post):
            for count, term in ((1, "month"), (2, "hour")):
                with self.assertRaises(aeza._Stop):
                    aeza._post_order(b"fake-key", 42, count, self.name, term, exit_node=True)
            connect.assert_not_called()
            aeza._post_order(b"fake-key", 42, 1, self.name, "hour", exit_node=True)
            request = connect.return_value.request
            request.assert_called_once()
            order, = json.loads(request.call_args.kwargs["body"])["orders"]
            self.assertEqual(order["parameters"], {"os": "ubuntu_2404"})
            self.assertIs(order["autoProlong"], True)
            self.assertFalse(aeza._order_body(42, 1, self.name, "hour")["orders"][0]["autoProlong"])

    def trial(self):
        return dict(account="local", node="n-1245abcd", name=self.name, host=self.row["ip"], service=777,
                    product=42, since=0, stable=0, count=0, last=0, state="testing")

    def test_three_days_from_last_failure_or_gap_and_exact_savings(self):
        row = self.trial()
        for i in range(0, aeza_trial.DURATION, 60):
            aeza_trial._advance(row, True, 5000+i)
        self.assertEqual(row["state"], "testing")
        aeza_trial._advance(row, False, row["last"]+60)
        self.assertEqual(row["stable"], 0)
        for step in (60, 60, 181):
            aeza_trial._advance(row, True, row["last"]+step)
        self.assertEqual(row["stable"], 0)
        for i in range(4320):
            aeza_trial._advance(row, True, row["last"]+60)
        self.assertEqual((row["state"], row["monthly"], row["thirty_days"]), ("offer", "500.00", "2880.00"))
        self.monthly = 2880
        self.assertEqual(aeza_exit.renewal_costs(row)["state"], "no_saving")
        self.row["paymentTerm"] = "month"
        self.assertEqual(aeza_exit.renewal_costs(row)["state"], "ended")
        self.post.assert_not_called()

    def test_probe_through_specific_leg(self):
        row = self.trial()
        self.mock(aeza_trial.store, "load", return_value={"nodes": [
            dict(id=row["node"], state="ready", bound=True, addr4=row["host"],
                 exits=[dict(id="leg1", family=4, kind="awg")])]})
        snap = {"exits": {"leg1": dict(state="ok")}}
        exits = aeza_trial.exits
        self.mock(exits, "load_snapshot", return_value=snap)
        self.mock(exits, "pool", return_value=[dict(id="other", kind="awg", mark=257),
                                              dict(id="leg1", kind="awg", mark=258)])
        self.mock(exits, "primary_probe_url", return_value="https://example.org")
        probe = self.mock(exits, "http_probe", return_value={258: 9})
        self.assertTrue(aeza_trial._probe(row))
        probe.assert_called_once_with([258], url="https://example.org", timeout=5)
        probe.return_value = {257: 12, 258: None}
        self.assertFalse(aeza_trial._probe(row))
        snap["exits"]["leg1"]["tries"] = [(35, False)]
        self.assertFalse(aeza_trial._probe(row))
        self.assertEqual(probe.call_count, 2)

    def test_offer_sent_once_survives_worker_restart(self):
        with control._db() as db:
            aeza_trial.register(db, dict(node_id="n-1245abcd", name=self.name, account_id="local",
                                         order_id="777", _choice="42:hour", host=self.row["ip"], quote=dict(label="FI")))
            row = dict(self.trial(), label="FI", since=1000, last=1000+72*3600-60)
            db.execute("UPDATE hourly_exits SET doc=?", (json.dumps(row),))
        with patch("kaskad.bot.handlers_ai.send_hourly_offer") as send, \
                patch.object(aeza_trial, "_probe", return_value=True), \
                patch.object(aeza_trial.time, "time", return_value=1000+72*3600) as clock:
            aeza_trial.maintain()
            clock.return_value += 60
            aeza_trial.maintain()
            send.assert_called_once()
            self.assertEqual(aeza_trial.public()[0]["state"], "offer")
            clock.return_value += 181
            self.assertEqual(aeza_trial.public()[0]["state"], "gap")
            self.assertNotIn("monthly", aeza_trial.public()[0])
