"""Pressure tests for rules which collect many conditions into one nft command."""

import os
import shutil
import subprocess
from unittest import mock

from kaskad.gw import exits, mip, model, mtu, net, v6cap, v6net
from tests.helpers import RootCase


def inbound_rules():
    # Use the real adapters, including PPP wildcard patterns. Supply both
    # capture prefixes even when the test host does not have IPv6.
    st = {"gateway": {"inbounds": {kind: {} for kind in model.INBOUND_KINDS},
                      "v6": {"on": True, "prefix": "fd01:2345:6789::/48"}}}
    with mock.patch.object(v6cap, "on", return_value=True), mock.patch.object(v6net, "on", return_value=True):
        subnets = v6net.subnets6(st, v6net.KINDS, v6net.conf(st)["prefix"])
        return net.spoof_rules(st), v6net.spoof6({"subnets": subnets}), net.cap6_rules(st)


class NftLimitTest(RootCase):
    def test_repeated_conditions_are_bounded_by_protocols(self):
        four, six, capture = inbound_rules()
        for group in (four, six, capture):
            self.assertTrue(group)
            for rule in group:
                # Notify the developer long before reaching the 128-expression
                # kernel limit. Keep wildcard matches separate from exact sets.
                self.assertLessEqual(rule.count(" != "), 16, rule)
        self.assertIn("kgw-pptp*", " ".join(four))
        self.assertIn("kgw-ovpn-t", " ".join(six))
        self.assertIn("kgw-wg", " ".join(capture))

    def test_large_rules_in_private_netns(self):
        # Never inspect or change the machine's actual firewall. This optional
        # check complements the portable renderer tests and needs no network.
        if not shutil.which("unshare") or not shutil.which("nft"):
            self.skipTest("needs Linux with nft and unshare")
        ns = ["unshare", "-n"] if os.geteuid() == 0 else ["unshare", "-Urn"]
        if subprocess.run(ns + ["nft", "-c", "list", "tables"], capture_output=True, timeout=10).returncode:
            self.skipTest("no private nft network namespace")
        four, six, capture = inbound_rules()
        ports = [(proto, p, p) for proto in ("tcp", "udp") for p in range(10000, 11000, 2)]
        mp = {"in": {"ports": ports, "addrs": ["192.0.2.%d" % i for i in range(1, 255)]}}
        pre = four + mip.in_rules(mp) + net.spread_rules({"spread": list(range(0x101, 0x200))})
        for count in (0, 1, 58, 59, 60, exits.MAX_AWG_INDEX):
            with self.subTest(count=count):
                legs = {"kawg%d" % i: {"mtu": 1280} for i in range(1, count + 1)}
                fwd = mtu.mss_rules({"gateway": {"mtu": {"legs": legs}}}, {})
                lines = ["add table ip kaskad", "add table ip6 kaskad6"]
                for table, chain, hook, rules in (("ip kaskad", "gw_fwd", "forward", fwd),
                                                  ("ip kaskad", "gw_pre", "prerouting", pre),
                                                  ("ip6 kaskad6", "gw_pre6", "prerouting", six),
                                                  ("ip6 kaskad6", "gw_cap6", "input", capture)):
                    lines.append("add chain %s %s { type filter hook %s priority -4; }" % (table, chain, hook))
                    lines.extend("add rule %s %s %s" % (table, chain, rule) for rule in rules)
                res = subprocess.run(ns + ["nft", "-c", "-f", "-"], input="\n".join(lines) + "\n",
                                     capture_output=True, text=True, timeout=20)
                self.assertEqual(res.returncode, 0, res.stderr[:500])
