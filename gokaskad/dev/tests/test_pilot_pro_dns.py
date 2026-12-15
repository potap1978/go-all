"""Pro: the price, exact subdomain and new IP are bound to a single order."""
import time
import unittest
from unittest.mock import Mock, patch
from urllib.parse import urlencode

from kaskad.exit_providers import (aeza_options, browser, control, exit_plan, pilot, pilot_dns,
                                   pilot_dns_browser as web)
from tests import test_partner_aeza_exit as hourly

DOMAIN = "k3-test.example.org"
HOST = "1.1.1.1"
JOB = dict(mode="pro", domain=DOMAIN, _dns_consent=DOMAIN, provider="adminvps", account_id="local", host=HOST)


class DNS(unittest.TestCase):
    def test_validated_before_checkout(self):
        self.assertEqual(exit_plan.options(dict(domain=DOMAIN))["mode"], "pro")
        for fields in (dict(domain=DOMAIN, mode="lite"), dict(mode="pro"), dict(domain=DOMAIN, count=2),
                       dict(domain="example.org"), dict(domain="sub.x.local"), dict(domain="*.example.org"),
                       dict(domain="a.example.org/"), dict(mode=None), dict(domain=None)):
            with self.subTest(fields=fields), self.assertRaises(browser._Stop):
                exit_plan.options(fields)
        self.assertNotIn("domain", exit_plan.public(JOB))
        self.assertEqual(exit_plan.public(JOB)["mode"], "pro")

    def test_existing_alias_foreign_ipv6_unknown_or_occupied_never_written(self):
        for results in ([("ok", [HOST]), ("ok", []), ("ok", ["alias.example.org"])],
                        [("ok", [HOST]), ("ok", ["::1"])], [("fail", []), ("ok", [])],
                        [("ok", ["8.8.8.8"]), ("ok", [])], [("ok", []), ("ok", [])]):
            with patch.object(pilot_dns.dns, "query", side_effect=results), patch.object(pilot_dns, "_admin") as admin:
                with self.assertRaises(browser._Stop):
                    pilot_dns.ensure(JOB, self.fail)
                admin.assert_not_called()

    def test_admin_whmcs_whitelists_one_new_record(self):
        def reader():
            p = object.__new__(web._DNS)
            p.zone_id, p.label, p.host, p.selected = "8", "k3-test", HOST, "9"
            return p

        def post(p, **more):
            form = {"mg-action": "addRecordSave", "zone_id": "8", "type": "A", "ip": "9", "name": "k3-test",
                    "ttl": "300", "field[address]": HOST}
            form.update(more)
            return p.allow(dict(url=web._AJAX, method="POST", postData=urlencode(form) +
                                "&ip_from_block=&ip_from_block="), "XHR")
        p = reader()
        self.assertFalse(post(p))
        p.permit = True
        for bad in [{"zone_id": "9"}, {"mg-action": "deleteRecord"}, {"name": "@"}, {"type": "NS"},
                    {"name": "www"}, {"ip": "1"}, {"field[address]": "8.8.8.8"}, {"other": "x"}]:
            self.assertFalse(post(p, **bad))
        self.assertTrue(post(p))
        self.assertFalse(post(p))
        self.assertEqual(web._fields("mg-action=addRecordSave&name=k3-test&name=www"), {})
        self.assertFalse(p.allow(dict(url="https://my.adminvps.ru/cart.php", method="GET"), "Document"))

    def test_aeza_never_changes_existing_record(self):
        job = dict(JOB, provider="aeza", api_exit=True)
        with patch.object(aeza_options.core, "_account", return_value=(None, Mock(), {})), \
                patch.object(aeza_options, "_records", return_value=(5, [{"name": "k3-test", "type": "TXT"}])), \
                patch.object(aeza_options, "_send") as submit:
            with self.assertRaisesRegex(browser._Stop, "dns_conflict"):
                pilot_dns._aeza(job, self.fail)
            submit.assert_not_called()

    def test_aeza_creation_only_with_exact_ip_and_verification(self):
        claim = Mock()
        record = dict(id=123, type="A", name="k3-test", content=HOST, ttl=3600, isEnabled=True)
        with patch.object(aeza_options.core, "_account", return_value=(None, Mock(), {})), \
                patch.object(aeza_options.core, "_enabled"), \
                patch.object(aeza_options, "_records", side_effect=[(5, []), (5, [record])]), \
                patch.object(aeza_options, "_send", return_value=record) as submit:
            pilot_dns._aeza(dict(JOB, provider="aeza", api_exit=True), claim)
            claim.assert_called_once()
            submit.assert_called_once_with(None, "POST", "/api/v2/domains/5/records",
                                           {k: v for k, v in record.items() if k != "id"}, 201)

    def test_bound_name_and_no_repeat_on_recovery(self):
        with patch.object(pilot_dns.dns, "query", return_value=("nxdomain", [])), \
                patch.object(pilot_dns, "_admin") as admin:
            for fields in [dict(_dns_claimed=True), dict(_dns_consent="other.example.org"), dict(provider="cloudvps")]:
                with self.assertRaises(browser._Stop):
                    pilot_dns.ensure(dict(JOB, **fields), self.fail)
            admin.assert_not_called()


class ProOrder(unittest.TestCase):
    def setUp(self):
        self.h = hourly.TestHourly()
        self.h.setUp()
        self.addCleanup(self.h.doCleanups)
        self.addCleanup(self.h.tearDown)
        self.addCleanup(self.stop)
        self.h.ip.side_effect = lambda *a, **kw: dict(verdict="ok", regions=4)
        self.h.install.side_effect = self.link
        self.live = False
        self.h.mock(pilot_dns.dns, "query", side_effect=self.query)

    def stop(self):
        j = pilot.status()
        if j and j["state"] in pilot._ACTIVE:
            pilot.handle(dict(op="cancel", job_id=j["job_id"]))

    def query(self, domain, typ):
        self.assertEqual(domain, DOMAIN)
        return ("ok", [HOST] if typ == 1 else []) if self.live else ("nxdomain", [])

    def link(self, host, secret, observe, *, host_key, trust, product, domain):
        self.assertEqual((product, domain, host, self.live), ("govless", DOMAIN, HOST, True))
        return self.h.link(host, secret, observe, host_key=host_key, trust=trust)

    def start(self):
        return pilot.handle(dict(op="start_hourly", account_id="local", mode="pro", domain=DOMAIN, product="govless",
                                 auto_pick=True))

    def test_dns_conflict_before_order(self):
        self.live = True
        self.assertTrue(self.start()["ok"])
        self.assertEqual(self.h.wait("failed")["code"], "dns_conflict")
        self.h.post.assert_not_called()

    def test_recover_does_not_rebuy_or_create_a_twice(self):
        def writer(j, claim):
            self.assertEqual(j["step"], "dns")
            claim()
            raise browser._Stop("dns_pending")
        write = self.h.mock(pilot_dns, "_aeza", side_effect=writer)
        self.assertTrue(self.start()["ok"])
        job = self.h.wait("awaiting")
        approve = dict(op="approve_hourly", job_id=job["job_id"], approval_id=job["approval_id"],
                       accept_terms=True, ip_consent=True, auto_renew=True)
        self.assertFalse(pilot.handle(approve)["ok"])
        self.h.post.assert_not_called()
        self.assertTrue(pilot.handle(dict(approve, dns_consent=True))["ok"])
        j = self.h.wait("recoverable")
        self.assertEqual(j["code"], "dns_pending")
        self.assertEqual(j["host"], HOST)
        self.h.install.assert_not_called()
        for _ in range(100):
            if j["job_id"] not in pilot._WORKERS:
                break
            time.sleep(.01)
        self.live = True
        self.assertTrue(pilot.handle(dict(op="recover", job_id=j["job_id"]))["ok"])
        j = self.h.wait("trust")
        self.assertTrue(pilot.handle(dict(op="trust", job_id=j["job_id"], approval_id=j["approval_id"]))["ok"])
        self.assertEqual(self.h.wait("done")["code"], "linked")
        write.assert_called_once()
        self.h.post.assert_called_once()
        self.h.install.assert_called_once()
        self.assertFalse(any(self.h.install.call_args.args[1]))
