"""Hotfix 3.3.7.17: the address for clients found by itself that is an A record of the site's domain with a valid
certificate — the keys and links carry the domain, not the bare IP. 3.3.7.18 (R-3318a): that name is
``model.client_host``; ``model.public_host`` stays the IP of the node (tests/test_3318a_host.py)."""
import unittest
from unittest import mock

from kaskad import util
from kaskad.gw import model
from kaskad.site import model as smodel


IP = "192.0.2.10"


def st(host="192.0.2.10", auto=True, a=("192.0.2.10",), domain="vpn.example.com"):
    return {"gateway": {"host": host, "host_auto": auto},
            "site": {"domain": domain, "mode": "domain", "dns": {"a": list(a), "own": list(a), "state": "ok" if IP in a else "elsewhere",
                                                         "aaaa": [], "aaaa_foreign": False, "cloudflare": False,
                                                         "checked_at": util.now_iso()}}}     # 3.3.7.18: a fresh check


class HostDomainTest(unittest.TestCase):
    def test_domain_when_cert_and_a_record(self):
        with mock.patch.object(smodel, "active", return_value={"names": ["vpn.example.com"]}):
            self.assertEqual(model.client_host(st()), "vpn.example.com")

    def test_ip_without_valid_cert(self):
        with mock.patch.object(smodel, "active", return_value=None):
            self.assertEqual(model.client_host(st()), "192.0.2.10")

    def test_ip_when_set_by_hand(self):
        with mock.patch.object(smodel, "active", return_value={"names": ["vpn.example.com"]}):
            self.assertEqual(model.client_host(st(auto=False)), "192.0.2.10")

    def test_ip_when_domain_elsewhere(self):
        with mock.patch.object(smodel, "active", return_value={"names": ["vpn.example.com"]}):
            self.assertEqual(model.client_host(st(a=("198.51.100.7",))), "192.0.2.10")

    def test_no_site(self):
        self.assertEqual(model.client_host({"gateway": {"host": "192.0.2.10"}}), "192.0.2.10")


if __name__ == "__main__":
    unittest.main()
