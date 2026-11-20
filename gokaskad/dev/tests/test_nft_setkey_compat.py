"""Kernel compatibility (2026-11-20): a nft set key cannot use ``meta l4proto`` on every kernel.
Ubuntu 24.04 / 6.8.0-151 refuses it both in a named concatenation set (``ip daddr . meta l4proto @gw_ru``)
and in an inline one with a port range (``meta l4proto . th dport { udp . 20000-20099 }``). The payload
expression of the family (``ip protocol`` / ``ip6 nexthdr``) is accepted and means the same here. The
gateway probe must be checkable on such a kernel before the gateway can be switched on.
"""
# k3-select: files=!* — only the generated text of the rules, no sandbox state

import unittest
from unittest import mock

from kaskad import nft
from kaskad.gw import edgenet, mip, net


def _probe_text():
    seen = {}

    def fake_check(script, runner):
        seen["script"] = script
        return True, ""

    with mock.patch.object(nft, "check", fake_check):
        ok, err = net.probe(lambda *a, **k: None)
    assert ok, err
    return seen["script"]


class SetKeyCompat(unittest.TestCase):
    def test_gateway_probe_uses_payload_expressions_in_set_keys(self):
        text = _probe_text()
        self.assertNotIn("meta l4proto . th dport", text)
        self.assertNotIn(". meta l4proto @", text)
        self.assertIn("ip protocol . th dport { tcp . 443, udp . 20000-20099, udp . 51820 }", text)
        self.assertIn("ip daddr . ip protocol @gw_ru", text)

    def test_mip_rule_of_the_chosen_addresses(self):
        rule = mip.in_rule({"in": {"addrs": ["192.0.2.1"], "ports": [("udp", 20000, 20099)]}})
        self.assertIn("ip protocol . th dport", rule)
        self.assertNotIn("meta l4proto", rule)
        self.assertIn("fib daddr type local ip protocol . th dport", mip.MARKERS)
        # the old boot file is still recognized on an upgrade
        self.assertIn("fib daddr type local meta l4proto . th dport", mip.MARKERS)

    def test_edge_rules_of_both_families(self):
        for fam, expr in ((4, "ip protocol"), (6, "ip6 nexthdr")):
            body = [t.split(' comment "')[0] for t, _ in edgenet.rules(fam)][0]
            self.assertIn(" . %s . th dport @" % expr, body)
            self.assertNotIn("meta l4proto", body)
        concat = [t.split(' comment "')[0] for t, _ in edgenet.rules(4, ru=True, form="concat")][1]
        self.assertIn("ip saddr . ip protocol @gw_ru", concat)
        self.assertNotIn("meta l4proto", concat)


if __name__ == "__main__":
    unittest.main()
