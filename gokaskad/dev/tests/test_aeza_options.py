"""Synthetic Aeza IP and DNS offers. No profile file, live DNS, provider or bot is used."""
import json
import os
import tempfile
import unittest
from unittest.mock import patch

from kaskad.exit_providers import aeza, aeza_adapter, aeza_options as options, browser, control
from tests.test_partner_aeza import _Reply
from tests.test_partner_adapters_aeza import _ACCOUNT, _PRODUCT, _CATALOG, _PRICE, _SERVICE, _IP_PRICE


def listing(*rows):
    return {"items": list(rows), "total": len(rows)}


_ZONE = dict(id=9, name="example.org", status="active", verificationToken="PRIVATE")
_DNS = dict(id=87, name="node", type="A", content="203.0.113.10", ttl=600, isEnabled=True, note="PRIVATE")
_TXT = dict(id=90, name="node", type="TXT", content="PRIVATE", ttl=3600, isEnabled=True)
_ZONE_LIST = listing(_ZONE)
_VPS = dict(_SERVICE, paymentTerm="month", autoProlong=False, productId=42)
_IP1 = dict(key="1", value="192.0.2.1", domain="old.example.org", gateway="PRIVATE")
_IP2 = dict(key="2", value="192.0.2.2", domain="node.example.org", gateway="PRIVATE")
_TX = dict(id=23, serviceId=72, type="buy", status="performed", amount=-2, bonusAmount=0, invoice=None)
_IP_ARGS = dict(action="add_ipv4", target="72", domain="node.example.org")
_A_ARGS = dict(action="dns_a", target="example.org", domain="node.example.org", ipv4="1.1.1.1")
_IP_READS = (_ACCOUNT, _VPS, listing(_IP1), _IP_PRICE)
_A_READS = (_ACCOUNT, _ZONE_LIST, listing(_TXT, _DNS))


class OptionsTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.start(patch.dict(os.environ, KASKAD_ROOT=tmp.name))
        self.read = self.start(patch.object(aeza, "_read", return_value=b"TEST-ONLY"))
        self.conn = self.start(patch.object(browser, "_connect")).return_value
        self.start(patch.object(control, "_notify"))
        self.start(patch("socket.getaddrinfo", side_effect=AssertionError("No external DNS")))

    def start(self, p):
        self.addCleanup(p.stop)
        return p.start()

    def feed(self, *bodies):
        self.conn.getresponse.side_effect = [b if isinstance(b, (_Reply, Exception)) else _Reply(b) for b in bodies]

    def writes(self):
        return [call for call in self.conn.request.call_args_list if call.args[0] != "GET"]

    def draft(self, args):
        return dict(args, account_id="default", provider="aeza", count=1, job_id="a" * 16)

    def approve(self, args, *bodies):
        self.feed(*bodies)
        self.key = control.ai_request(provider="aeza", **args)["job"]["job_id"]
        self.assertTrue(control.tick())
        job = control.live(self.key)["job"]
        self.assertEqual(job["state"], "awaiting")
        self.assertNotIn("PRIVATE", json.dumps(job))
        self.assertTrue(job["can_approve"])
        self.assertFalse(self.writes())
        self.assertTrue(control.decide(self.key, True, approval_id=job["approval_id"])["ok"])
        self.assertFalse(control.decide(self.key, True, approval_id=job["approval_id"])["ok"])
        return job

    def finish(self, state, code):
        self.assertTrue(control.tick())
        job = control.live(self.key)["job"]
        self.assertEqual((job["state"], job["code"]), (state, code))
        self.assertFalse(control.tick())
        self.assertNotIn("PRIVATE", json.dumps(job))

    def test_hourly_unavailable_or_mismatched_term_never_falls_back_to_month(self):
        self.feed(_ACCOUNT, listing(dict(_PRODUCT, tags=["PROMO"])))
        out = aeza_adapter.preview("default", "order", product_id=42, term="hour")
        self.assertEqual(out, {"ok": False, "code": "not_available"})
        self.assertEqual(self.conn.request.call_count, 2)
        for change in ({"paymentTerm": "month"}, {"termCount": 24}, {"term": "day"}):
            self.feed(_ACCOUNT, _CATALOG, dict(_PRICE, **change))
            result = aeza_adapter.preview("default", "order", product_id=42, term="hour")
            self.assertEqual(result["code"], "not_available")
        self.assertFalse(self.writes())

    def test_limits_are_provider_counters_not_an_implicit_local_cap(self):
        hour = dict(groupIds=[12, 13], paymentTerms=["hour"], available=7, used=3, grades=[{"private": "PRIVATE"}])
        self.feed(_ACCOUNT, listing(hour, dict(hour, paymentTerms=["month"])))
        self.assertEqual(options.hour_limits("default"), dict(
            ok=True, code="ok", items=[dict(group_ids=[12, 13], available=7, used=3)]))
        self.feed(_ACCOUNT, listing(dict(_PRODUCT, groupId=12)), _PRICE)
        result = aeza_adapter.preview("default", "order", product_id=42, term="hour", count=15)
        self.assertEqual(result["price"], "185.25")

    def test_hourly_one_period_pays_once_without_renewal(self):
        args = dict(action="order", target="vps-42", term="hour", count=1)
        self.approve(args, _ACCOUNT, _CATALOG, _PRICE)
        server = dict(_VPS, paymentTerm="hour", name="k3-" + self.key)
        self.feed(_ACCOUNT, _CATALOG, _PRICE, dict(transactions=[dict(_TX, amount=-12.35)]), server)
        self.finish("done", "ordered")
        self.assertEqual(len(self.writes()), 1)
        row = json.loads(self.writes()[0].kwargs["body"])["orders"][0]
        self.assertEqual((row["term"], row["termCount"], row["autoProlong"]), ("hour", 1, False))

    def test_options_only_public_names_ids_and_a_records(self):
        self.feed(_ACCOUNT, listing(_VPS))
        self.assertEqual(options.ipv4_choices("default")["items"], [{"id": "72", "name": "Paris-1"}])
        self.feed(_ACCOUNT, listing(_ZONE, dict(_ZONE, id=2, name="pending.example.org", status="pending_verification")))
        self.assertEqual(options.domain_choices("default")["items"], [{"id": "example.org", "name": "example.org"}])
        self.feed(*_A_READS)
        result = options.records("default", "example.org")
        self.assertEqual(result["items"], [{"id": "87", "name": "node.example.org → 203.0.113.10 (TTL 600)"}])
        self.assertNotIn("PRIVATE", json.dumps(result))
        self.assertFalse(self.writes())

    def test_service_choices_include_active_vps_on_later_pages(self):
        first = dict(total=51, items=[dict(_VPS, id=i, status="suspended") for i in range(1, 51)])
        self.feed(_ACCOUNT, first, dict(total=51, items=[_VPS]))
        result = options.ipv4_choices("default")
        self.assertEqual(result["items"], [{"id": "72", "name": "Paris-1"}])
        self.assertFalse(result["truncated"])
        self.assertEqual(self.conn.request.call_args.args[1], "/api/v2/services?limit=50&offset=50")

    def test_domain_availability_no_registration_or_guessed_currency(self):
        row = dict(id=55, title="example.org", individualPrice=10, isEquals=True, available=True, premium=False)
        for changes, expected in (({}, (True, None, None)), (dict(premium=True, premiumPrice=1199), (True, "1199.00", "RUB")),
                                  (dict(available=None), (None, None, None))):
            self.feed(_ACCOUNT, dict(count=1, items=[dict(row, **changes)]))
            result = options.domain_check("default", "EXAMPLE.ORG")
            self.assertEqual((result["available"], result["price"], result["currency"]), expected)
            request = self.writes()[-1]
            self.assertEqual(request.args, ("POST", "/api/v2/domains/check"))
            self.assertEqual(json.loads(request.kwargs["body"]), {"name": "example.org"})
        self.feed(_ACCOUNT, dict(count=1, items=[dict(row, title="example.net")]))
        self.assertFalse(options.domain_check("default", "example.org")["ok"])

    def test_no_direct_execution_and_invalid_targets(self):
        for action in (options.domain_check, options.records):
            for value in ("node.K.com", "not_a_domain", "https://example.org", "1.1.1.1"):
                self.assertEqual(action("default", value), {"ok": False, "code": "invalid"})
        for args in (_IP_ARGS, _A_ARGS):
            self.assertEqual(options.execute(self.draft(args), "f" * 64), "unverified")
        for value in ("127.0.0.1", "10.0.0.1", "169.254.1.1", "192.168.0.1", "203.0.113.1",
                      "100.64.0.1", "224.0.0.1", "240.0.0.1", "255.255.255.255"):
            with self.assertRaises(aeza._Stop):
                options._validate(self.draft(dict(_A_ARGS, ipv4=value)))
        for args in (dict(_IP_ARGS, target="72/extra"), dict(_IP_ARGS, domain="https://example.org/"),
                     dict(_A_ARGS, domain="notexample.org"), dict(_A_ARGS, domain="*.example.org"),
                     dict(_A_ARGS, ipv4="::1"), dict(_A_ARGS, target="localhost")):
            with self.assertRaises(aeza._Stop):
                options._validate(self.draft(args))
        self.read.assert_not_called()
        self.conn.request.assert_not_called()

    def test_additional_ip_signs_both_prices_and_reconciles_purchase(self):
        offer = self.approve(_IP_ARGS, *_IP_READS)
        self.assertEqual(offer["price"], "2.00")
        self.assertIn("1.00 EUR/month", offer["label"])
        self.assertIn("node.example.org", offer["label"])
        self.feed(*_IP_READS, dict(transactions=[_TX]), listing(_IP1, _IP2))
        self.finish("done", "ipv4_added")
        self.assertEqual(len(self.writes()), 1)
        request = self.writes()[0]
        self.assertEqual(request.args, ("POST", "/api/v2/services/72/networks/ipv4"))
        self.assertEqual(json.loads(request.kwargs["body"]), dict(method="balance", domain="node.example.org"))

    def test_renewal_price_changed_no_charge(self):
        self.approve(_IP_ARGS, *_IP_READS)
        self.feed(*_IP_READS[:-1], dict(_IP_PRICE, price=1.1))
        self.finish("expired", "quote_changed")
        self.assertFalse(self.writes())

    def test_paid_but_no_new_address_means_manual_review(self):
        self.approve(_IP_ARGS, *_IP_READS)
        self.feed(*_IP_READS, dict(transactions=[_TX]), listing(_IP1))
        self.finish("review", "unverified")
        self.assertEqual(len(self.writes()), 1)

    def test_incorrect_payment_or_insufficient_balance_never_means_added(self):
        self.approve(_IP_ARGS, *_IP_READS)
        self.feed(dict(_ACCOUNT, balance=1), *_IP_READS[1:])
        self.finish("blocked", "payment_required")
        self.assertFalse(self.writes())
        self.approve(_IP_ARGS, *_IP_READS)
        self.feed(*_IP_READS, dict(transactions=[dict(_TX, serviceId=999)]))
        self.finish("review", "unverified")
        self.assertEqual(len(self.writes()), 1)

    def test_wrong_owner_cannot_be_quoted(self):
        self.feed(_ACCOUNT, dict(_VPS, ownerId=777))
        with self.assertRaisesRegex(aeza._Stop, "blocked"):
            options.quote(self.draft(_IP_ARGS))
        self.assertFalse(self.writes())

    def test_dns_single_record_changes_only_address(self):
        offer = self.approve(_A_ARGS, *_A_READS)
        self.assertEqual(offer["price"], "0.00")
        self.assertIn("203.0.113.10 → 1.1.1.1", offer["label"])
        expected = dict(_DNS, content=_A_ARGS["ipv4"])
        self.feed(*_A_READS, expected, _ZONE_LIST, listing(_TXT, expected))
        self.finish("done", "dns_updated")
        self.assertEqual(len(self.writes()), 1)
        request = self.writes()[0]
        self.assertEqual(request.args, ("PATCH", "/api/v2/domains/9/records/87"))
        self.assertEqual(json.loads(request.kwargs["body"]), {"content": "1.1.1.1"})

    def test_dns_apex_creation_with_explicit_ttl_and_get_after_write(self):
        initial = (_ACCOUNT, _ZONE_LIST, listing(_TXT))
        args = dict(_A_ARGS, domain="example.org")
        self.approve(args, *initial)
        expected = dict(_DNS, name="@", content=args["ipv4"], ttl=3600)
        self.feed(*initial, _Reply(expected, 201), _ZONE_LIST, listing(_TXT, expected))
        self.finish("done", "dns_updated")
        request = self.writes()[0]
        self.assertEqual(request.args, ("POST", "/api/v2/domains/9/records"))
        self.assertEqual(json.loads(request.kwargs["body"]), dict(
            type="A", name="@", ttl=3600, isEnabled=True, content=args["ipv4"]))

    def test_dns_conflicts_noops_and_disabled_records_never_offered(self):
        for rows in ((_DNS, dict(_DNS, id=100)), (dict(_DNS, type="CNAME"),), (dict(_DNS, type="ALIAS"),),
                     (dict(_DNS, isEnabled=False),), (dict(_DNS, content=_A_ARGS["ipv4"]),)):
            self.feed(_ACCOUNT, _ZONE_LIST, listing(*rows))
            with self.assertRaisesRegex(aeza._Stop, "not_available"):
                options.quote(self.draft(_A_ARGS))
        self.assertFalse(self.writes())

    def test_dns_second_page_conflict_detected(self):
        first = dict(total=51, items=[_DNS] + [dict(_TXT, id=i) for i in range(1, 50)])
        second = dict(total=51, items=[dict(_DNS, id=101)])
        self.feed(_ACCOUNT, _ZONE_LIST, first, second)
        with self.assertRaisesRegex(aeza._Stop, "not_available"):
            options.quote(self.draft(_A_ARGS))
        self.assertEqual(self.conn.request.call_args.args[1], "/api/v2/domains/9/records?limit=50&offset=50")
        self.assertFalse(self.writes())

    def test_dns_changed_since_review_blocks_write(self):
        self.approve(_A_ARGS, *_A_READS)
        self.feed(_ACCOUNT, _ZONE_LIST, listing(dict(_DNS, content="203.0.113.99")))
        self.finish("expired", "quote_changed")
        self.assertFalse(self.writes())

    def test_dns_readback_must_match_success_response(self):
        self.approve(_A_ARGS, *_A_READS)
        self.feed(*_A_READS, dict(_DNS, content=_A_ARGS["ipv4"]), _ZONE_LIST, listing(_DNS))
        self.finish("review", "unverified")
        self.assertEqual(len(self.writes()), 1)

    def test_replacing_key_before_ip_purchase_never_sends_post(self):
        self.approve(_IP_ARGS, *_IP_READS)
        self.read.side_effect = [b"FIRST-KEY", b"SECOND-KEY"]
        self.feed(*_IP_READS)
        self.finish("expired", "quote_changed")
        self.assertFalse(self.writes())

    def test_dns_ambiguous_reply_no_retry(self):
        self.approve(_A_ARGS, *_A_READS)
        self.feed(*_A_READS, TimeoutError("PRIVATE"))
        self.finish("review", "unverified")
        self.assertEqual(len(self.writes()), 1)
