"""V6T, REV-V2 З-2 (Р-1, И-6): with forwarding of IPv6 on, the node forwards only what is of the devices.

- forwarding was 0 before V6T (the record; before it — /proc, the switch-on applies nft first): the head of gw_fwd6
  ends with the answers to the devices and ``drop`` — no transit between the outer interfaces, the capture of V0 is
  not reached through the node;
- it was 1 before (Docker with IPv6, a VPN of the administrator): the forward stays as it was — no new drop, the transit
  open is not ours;
- a prefix of one's own (P ≠ C of ``v6cap``): gw_tun6 drops what comes to C from outside, as it does for P, before the
  ``return`` of the foreign sources — whatever forwarding was.
"""

import os

from kaskad import nft, paths
from kaskad.gw import net, v6cap, v6sys
from tests.gw.test_v6_nft import Case

ANSWER = "ip6 daddr @gw_nets6 ct state established,related ct mark and 0xffff == 0x201 accept"
OURS = "ip6 saddr @gw_nets6 ct mark and 0xffff == 0x201 accept"
PROC = "/proc/sys/net/ipv6/conf/all/forwarding"


def forwarding(value):
    p = paths.P(PROC)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w") as f:
        f.write(value + "\n")


class TransitTest(Case):
    def fwd(self):
        return self.rules("gw_fwd6")

    def test_off_before_us_only_ours_goes(self):
        forwarding("0")
        st = self.on_and_apply()
        fwd = self.fwd()
        old = net.rules6(st)
        self.assertEqual(fwd[-len(old):], old)                  # the drops of V0 stay the last
        i = fwd.index(OURS)
        self.assertEqual(fwd[i:i + 3], [OURS, ANSWER, "drop"])
        self.assertEqual(net.ip6_problems(st, self.w.runner), [])

    def test_the_record_keeps_it_closed_after_our_1(self):
        """After the switch-on /proc says 1 — ours: the record («0» before us) keeps the transit closed."""
        forwarding("0")
        st = self.on_and_apply()
        os.makedirs(os.path.dirname(v6sys.record_path()), exist_ok=True)
        with open(v6sys.record_path(), "w") as f:
            f.write('{"forwarding": "0", "accept_ra": {}, "networkd": [], "made": [], "prefixes": []}')
        forwarding("1")
        nft.apply(st, self.w.runner)
        self.assertIn("drop", self.fwd())
        self.assertEqual(net.ip6_problems(st, self.w.runner), [])

    def test_on_before_us_stays_as_it_was(self):
        forwarding("1")
        st = self.on_and_apply()
        fwd = self.fwd()
        self.assertNotIn("drop", fwd)
        self.assertNotIn(ANSWER, fwd)
        self.assertEqual([r for r in fwd if r.endswith(" accept")], [OURS])
        self.assertEqual(net.ip6_problems(st, self.w.runner), [])

    def test_a_record_with_1_before_us_stays_open(self):
        forwarding("0")                                         # /proc no longer says what was before us
        os.makedirs(os.path.dirname(v6sys.record_path()), exist_ok=True)
        with open(v6sys.record_path(), "w") as f:
            f.write('{"forwarding": "1", "accept_ra": {}, "networkd": [], "made": [], "prefixes": []}')
        self.on_and_apply()
        self.assertNotIn("drop", self.fwd())

    def test_a_record_without_the_value_is_closed(self):
        forwarding("1")
        os.makedirs(os.path.dirname(v6sys.record_path()), exist_ok=True)
        with open(v6sys.record_path(), "w") as f:
            f.write('{"accept_ra": {}, "networkd": [], "made": [], "prefixes": []}')
        self.on_and_apply()
        self.assertIn("drop", self.fwd())

    def test_the_capture_of_v0_is_not_reached_from_outside(self):
        st = self.on_and_apply(prefix="fd12:3456:789a::/48")
        cap = v6cap.prefix()
        tun = self.rules("gw_tun6")
        rule = 'ip6 daddr %s iifname != "kgw-*" meta ipsec missing drop' % cap
        self.assertIn(rule, tun)
        self.assertLess(tun.index('ip6 daddr @gw_nets6 iifname != "kgw-*" meta ipsec missing drop'), tun.index(rule))
        self.assertLess(tun.index(rule), tun.index("ip6 saddr != @gw_nets6 return"))   # a foreign source returns
        self.assertEqual(net.ip6_problems(st, self.w.runner), [])

    def test_the_same_prefix_needs_no_rule_of_its_own(self):
        self.on_and_apply()
        self.assertFalse([r for r in self.rules("gw_tun6") if v6cap.prefix() in r])
