"""Run the actual queue with synthetic Aeza HTTP replies, no external calls or profile keys."""
from decimal import Decimal
import json
import os
import tempfile
import time
import unittest
from unittest.mock import patch

from kaskad.exit_providers import aeza, aeza_adapter as adapter, browser, control, sessions
from tests.test_partner_aeza import _Reply
from tests.test_partner_adapters_aeza import _ACCOUNT, _CATALOG, _PRICE, _PRODUCT, _SERVICE


class OrderTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.start(patch.dict(os.environ, KASKAD_ROOT=temp.name))
        self.read = self.start(patch.object(aeza, "_read", return_value=b"TEST-ONLY"))
        self.conn = self.start(patch.object(browser, "_connect")).return_value
        self.start(patch.object(control, "_notify"))
        self.start(patch("socket.getaddrinfo", side_effect=AssertionError("No DNS in order tests")))
        self.account = dict(_ACCOUNT, currency="KZT")
        self.draft = dict(provider="aeza", account_id="default", action="order", target="vps-42",
                          count=1, job_id="f" * 16)

    def start(self, p):
        self.addCleanup(p.stop)
        return p.start()

    def feed(self, *bodies):
        self.conn.getresponse.side_effect = [
            b if isinstance(b, (_Reply, Exception)) else _Reply(b) for b in bodies]

    def posts(self):
        return [call for call in self.conn.request.call_args_list if call.args[0] == "POST"]

    def live(self):
        return control.live(self.jid)["job"]

    def submit(self, count=1, term="month"):
        args = dict(action="order", provider="aeza", target="vps-42", term=term, count=count)
        self.jid = control.ai_request(**args)["job"]["job_id"]
        self.assertEqual(control.ai_request(**args)["job"]["job_id"], self.jid)
        self.name = "k3-" + self.jid
        self.term = term

    def approve(self, count=1, term="month"):
        self.feed(self.account, _CATALOG, _PRICE)
        self.submit(count, term)
        self.assertTrue(control.tick())
        job = self.live()
        self.assertEqual((job["state"], job["label"], job["currency"]), ("awaiting", "Paris-1", "KZT"))
        self.assertTrue(job["can_approve"])
        self.assertNotIn("binding", job)
        self.assertFalse(self.posts())
        self.assertTrue(control.decide(self.jid, True, approval_id=job["approval_id"])["ok"])

    def tx(self, i=0, **changes):
        base = dict(id=i + 1, type="order", status="performed", amount=-12.35, bonusAmount=0,
                    invoice=None, invoiceId=None, serviceId=72 + i, payload={"secret": "PRIVATE"})
        return dict(base, **changes)

    def service(self, i=0, **changes):
        row = dict(_SERVICE, id=72 + i, productId=42, paymentTerm=self.term, name=self.name,
                   autoProlong=False, status="activation_wait")
        return dict(row, **changes)

    def test_one_post_after_approval_exact_request_and_performed_receipt(self):
        self.approve(count=2, term="week")
        self.assertEqual(self.live()["price"], "24.70")
        self.read.return_value = b"FINAL-KEY"
        self.feed(self.account, _CATALOG, _PRICE, dict(transactions=[self.tx(), self.tx(1)]),
                  self.service(name=self.name + "-1"), self.service(1, name=self.name + "-2", status="active"))
        self.assertTrue(control.tick())
        self.assertFalse(control.tick())
        self.assertEqual(len(self.posts()), 1)
        post = self.posts()[0]
        self.assertEqual(post.args, ("POST", "/api/v2/services/orders"))
        self.assertEqual(json.loads(post.kwargs["body"]), {
            "method": "balance", "orders": [dict(productId=42, count=2, name=self.name,
                                                  term="week", termCount=1, autoProlong=False, parameters={})]})
        calls = self.conn.request.call_args_list
        self.assertEqual(len(calls), 9)
        for call in calls[3:]:
            self.assertEqual(call.kwargs["headers"]["x-api-key"], b"FINAL-KEY")
        job = self.live()
        self.assertEqual((job["state"], job["code"]), ("done", "ordered"))
        self.assertNotIn("PRIVATE", json.dumps(job))
        self.assertNotIn("FINAL-KEY", json.dumps(job))
        self.assertNotIn("_attempted", job)
        with control._db() as db:
            saved = control._get(db, self.jid)
            self.assertTrue(saved["_attempted"])
        self.assertEqual(adapter.execute(job, saved["_fingerprint"]), "unverified")
        self.assertEqual(len(self.posts()), 1)

    def test_direct_execution_never_works_without_committed_human_approval(self):
        self.feed(self.account, _CATALOG, _PRICE)
        quote = adapter.quote(self.draft)
        self.assertEqual(quote["price"], "12.35")
        fake = dict(self.draft, price=quote["price"], label=quote["label"], currency=quote["currency"],
                    actor="panel", state="running", approve=True)
        self.assertEqual(adapter.execute(fake, control._digest(quote)), "unverified")
        self.assertEqual(self.read.call_count, 1)
        self.submit()
        self.feed(self.account, _CATALOG, _PRICE)
        control.tick()
        job = self.live()
        with control._db() as db:
            saved = control._get(db, self.jid)
        self.assertEqual(adapter.execute(job, saved["_fingerprint"]), "unverified")
        self.assertEqual(control.decide(self.jid, True, approval_id="0" * 64)["ok"], False)
        self.assertFalse(self.posts())

    def test_claim_precedes_post_and_blocks_reentrant_replay(self):
        self.approve(term="hour")
        self.feed(self.account, _CATALOG, _PRICE, TimeoutError("PRIVATE"))
        original = aeza._post_order
        inspected = []

        def post(*args):
            with control._db() as db:
                saved = control._get(db, self.jid)
            inspected.append(saved.get("_attempted"))
            inspected.append(adapter.execute(control._public(saved), saved["_fingerprint"]))
            return original(*args)

        with patch.object(aeza, "_post_order", side_effect=post):
            self.assertTrue(control.tick())
        self.assertEqual(inspected, [True, "unverified"])
        self.assertEqual(self.live()["state"], "review")
        self.assertFalse(control.tick())
        self.assertEqual(len(self.posts()), 1)
        self.assertEqual(control.ai_request("order", provider="aeza", target="vps-42")["job"]["job_id"], self.jid)

    def test_quote_supports_count_over_ten_without_rounding_or_extra_periods(self):
        self.feed(self.account, _CATALOG, dict(_PRICE, totalPrice=.015))
        out = adapter.quote(dict(self.draft, count=11, term="hour"))
        self.assertEqual(out["price"], "0.165")
        self.assertEqual(set(out), {"price", "currency", "binding", "label"})
        self.assertTrue(self.conn.request.call_args.args[1].endswith("&paymentTerm=hour&termCount=1"))
        self.assertNotIn("PRIVATE", json.dumps(out))
        self.assertFalse(self.posts())

    def test_rejects_other_actions_custom_names_terms_and_invalid_counts(self):
        for field, bad in (("target", ["vps-0", "vps-42x", "vps-042"]), ("provider", ["cloudvps"]),
                           ("account_id", ["review_guest", "../default"]), ("action", ["delete", "change_ip"]),
                           ("job_id", ["custom", None]), ("term", ["month&foo=x"]),
                           ("term_count", [True, 2]), ("count", [0, -1, True, 1.0, 2**53])):
            for val in bad:
                with self.assertRaises(aeza._Stop):
                    adapter.quote(dict(self.draft, **{field: val}))
        self.read.assert_not_called()
        self.conn.request.assert_not_called()

    def test_missing_permissions_never_create_an_approval(self):
        self.submit()
        self.feed(_Reply({"message": "PRIVATE"}, 403))
        self.assertTrue(control.tick())
        public = self.live()
        self.assertEqual((public["state"], public["code"]), ("blocked", "login_required"))
        self.assertNotIn("PRIVATE", json.dumps(public))
        self.assertFalse(self.posts())

    def test_changed_quote_never_charges(self):
        for account, product, price in (
                (dict(self.account, id=20), _PRODUCT, _PRICE), (dict(self.account, currency="EUR"), _PRODUCT, _PRICE),
                (self.account, dict(_PRODUCT, name="Paris-2"), _PRICE),
                (self.account, dict(_PRODUCT, parameters={"cpu": 3}), _PRICE),
                (self.account, _PRODUCT, dict(_PRICE, totalPrice=12.36)),
                (self.account, dict(_PRODUCT, isAvailable=False), _PRICE)):
            self.approve()
            self.feed(account, dict(total=1, items=[product]), price)
            self.assertTrue(control.tick())
            self.assertEqual(self.live()["code"], "quote_changed")
            self.assertFalse(self.posts())

    def test_insufficient_cash_is_not_inferred_from_http_errors(self):
        self.approve()
        self.feed(dict(self.account, balance=12.34), _CATALOG, _PRICE)
        self.assertTrue(control.tick())
        self.assertEqual(self.live()["code"], "payment_required")
        self.assertFalse(self.posts())
        self.approve()
        self.feed(self.account, _CATALOG, _PRICE, _Reply({"error": "PRIVATE"}, 402))
        self.assertTrue(control.tick())
        self.assertEqual(self.live()["state"], "review")
        self.assertEqual(len(self.posts()), 1)

    def test_disable_during_final_price_check_prevents_post(self):
        self.approve()
        with control._db() as db:
            sessions._schema(db)
            sessions._discover(db, [("aeza", "default")], int(time.time()))

        def replies():
            yield _Reply(self.account)
            yield _Reply(_CATALOG)
            sessions.set_enabled("aeza", "default", False)
            yield _Reply(_PRICE)

        self.conn.getresponse.side_effect = replies()
        self.assertTrue(control.tick())
        self.assertFalse(self.posts())
        self.assertNotEqual(self.live()["state"], "done")

    def test_unverified_receipts_never_count_as_paid(self):
        for reply in ({}, {"invoice": {"status": "created"}},
                      {"transactions": [self.tx(status="created")]}, {"transactions": [self.tx(amount=11)]},
                      {"transactions": [self.tx(type="refund")]}, {"transactions": [self.tx(bonusAmount=1)]},
                      {"transactions": [self.tx(currency="USD")]},
                      {"transactions": [self.tx(invoice={"status": "failed"})]}):
            with self.assertRaises(aeza._Stop):
                decoded = json.loads(json.dumps(reply), parse_float=Decimal)
                adapter._verify_purchase(decoded, None, self.account, (42, 1, "k3-test", "month"), Decimal("12.35"))

    def test_profile_key_rotated_during_final_price_check(self):
        self.approve()
        self.feed(self.account, _CATALOG, _PRICE)
        self.read.side_effect = [b"FIRST-KEY", b"OTHER-KEY"]
        self.assertTrue(control.tick())
        self.assertEqual(self.live()["code"], "quote_changed")
        self.assertFalse(self.posts())

    def test_redirect_after_post_does_not_repeat_charge(self):
        self.approve()
        self.feed(self.account, _CATALOG, _PRICE, _Reply({}, 307))
        self.assertTrue(control.tick())
        self.assertEqual(self.live()["state"], "review")
        self.assertFalse(control.tick())
        self.assertEqual(len(self.posts()), 1)

    def test_mismatched_service_after_post_needs_manual_review(self):
        self.approve()
        self.feed(self.account, _CATALOG, _PRICE, dict(transactions=[self.tx()]), self.service(ownerId=37))
        self.assertTrue(control.tick())
        self.assertEqual((self.live()["state"], self.live()["code"]), ("review", "unverified"))
        self.assertFalse(control.tick())
        self.assertEqual(len(self.posts()), 1)
