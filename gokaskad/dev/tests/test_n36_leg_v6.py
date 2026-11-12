"""Н-36 (stand T-exit-node-key 6.Б2, серьёзно): a user bound to an AmneziaWG exit opened a site with only AAAA from the
IPv6 of the Kaskad node itself. The outbound of xray of the exit is freedom «UseIPv4» with the mark of the leg, the
leg carries IPv4 only (И2 of SPEC-V6T is not done), and ``ip -6 rule`` had nothing for the mark: the IPv6 socket went
by main — straight out, past the exit. Now the mark of every leg is closed for IPv6 (``fwmark <mark> unreachable``,
pref 4004 + N — below the block of IPv6 of the gateway), set where the leg routing is set (``egress_awg_route_leg``),
taken off with the leg and with Kaskad, put on the working legs by --k3-post-update without touching them; a leg whose
IPv6 has its own lookup rule is left alone."""

import os
import shutil
import subprocess
import tempfile
import unittest

from tests.test_3351_cmdinj import function

# ``ip`` of the tests: IPv4 rules from $RULES; IPv6 rules kept in a file (``pref<TAB>text``) the way the kernel shows
# them; $NO_V6 — a kernel without IPv6 (``ip -6`` refuses); every call written to $CALLS.
FAKE_IP = r"""
ip() {
    echo "IP:$*" >> "$CALLS"
    if [ "$1" = -6 ] && [ -n "${NO_V6:-}" ]; then echo "RTNETLINK answers: Address family not supported" >&2; return 2; fi
    case "$*" in
        "-4 route show table "*) printf '%s' "$ROUTES" ;;
        "-4 rule show") printf '%s' "$RULES" ;;
        "rule del "*) [ -e "$CALLS.del.$*" ] && return 2; : > "$CALLS.del.$*" ;;      # IPv4: once, then «no such»
        "-6 rule show") [ -f "$R6" ] && awk -F'\t' '{ printf "%s:\tfrom all %s\n", $1, $2 }' "$R6" ;;
        "-6 rule add pref "*" fwmark "*" unreachable")
            printf '%s\tfwmark 0x%x unreachable\n' "$5" "$7" >> "$R6" ;;
        "-6 rule del fwmark "*" unreachable"|"-6 rule del pref "*" fwmark "*" unreachable")
            local h n
            if [ "$4" = pref ]; then h="$7"; else h=$(printf '0x%x' "$5"); fi
            n=$(grep -c "	fwmark $h unreachable$" "$R6" 2>/dev/null)
            [ "${n:-0}" -gt 0 ] || return 2
            awk -v h="$h" 'done || $0 !~ ("\tfwmark " h " unreachable$") { print; next } { done = 1 }' "$R6" > "$R6.x"
            mv "$R6.x" "$R6" ;;
    esac
    return 0
}
k3_networkd_keep_foreign() { :; }
tf() { local k=$1; shift; printf '%s' "$k:$*"; }
egress_leg_unit() { echo "kaskad-leg@$1.service"; }
systemctl() { echo "SYSTEMCTL:$*" >> "$CALLS"; }
pkill() { return 1; }
"""
FUNCS = ("egress_awg_v6_close", "egress_awg_v6_open", "egress_legs_v6_close", "egress_leg_table_foreign",
         "egress_leg_table_refuse", "egress_awg_route_leg", "egress_leg_table_clear", "egress_awg_leg_remove",
         "k3_leg_routes_remove")
GW_V6_BLOCK = "4001\tto fd6b:6173:6b61::/48 lookup main\n4003\tfwmark 0x300/0xff00 lookup 200\n"


class LegV6(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.funcs = "".join(function(n) for n in FUNCS)

    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="k3-n36-")
        self.addCleanup(shutil.rmtree, self.d, True)
        self.r6 = os.path.join(self.d, "rules6")

    def v6(self, text):
        with open(self.r6, "w") as f:
            f.write(text)

    def rules6(self):
        try:
            with open(self.r6) as f:
                return [tuple(x.split("\t")) for x in f.read().splitlines() if x]
        except OSError:
            return []

    def run_bash(self, call, rules="", routes="", no_v6=False):
        calls = os.path.join(self.d, "calls")
        if os.path.exists(calls):
            os.unlink(calls)
        src = self.funcs + FAKE_IP + call + '\necho "RC:$?"\n'
        env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "LC_ALL": "C.UTF-8", "CALLS": calls, "R6": self.r6,
               "RULES": rules, "ROUTES": routes, "AWG_DIR": self.d, "K3_UNIT_DIR": self.d}
        if no_v6:
            env["NO_V6"] = "1"
        r = subprocess.run(["bash", "-c", "set -o pipefail\n" + src], capture_output=True, text=True, timeout=60,
                           env=env)
        got = []
        if os.path.exists(calls):
            with open(calls, encoding="utf-8") as f:
                got = f.read().splitlines()
        for n in os.listdir(self.d):
            if n.startswith("calls.del."):
                os.unlink(os.path.join(self.d, n))
        return r.stdout, r.stderr, got

    def test_a_leg_closes_its_mark_for_ipv6(self):
        out, err, calls = self.run_bash("egress_awg_route_leg 257 257 kawg1")
        self.assertIn("RC:0", out)
        self.assertEqual(err, "")
        self.assertEqual(self.rules6(), [("4005", "fwmark 0x101 unreachable")])
        self.assertIn("IP:rule add fwmark 257 table 257", calls)                 # IPv4 of the leg as before
        self.assertIn("IP:route replace default dev kawg1 table 257", calls)
        # once: a second call (the heal) changes nothing
        out, err, calls = self.run_bash("egress_awg_route_leg 257 257 kawg1",
                                        rules="4005:\tfrom all fwmark 0x101 lookup 257\n")
        self.assertFalse([c for c in calls if c.startswith("IP:-6 rule add")], calls)
        self.assertEqual(len(self.rules6()), 1)
        # a Russian leg kawg201 (mark 457): pref 4205 — below the block of the gateway (4000…4004) too
        self.run_bash("egress_awg_route_leg 457 457 kawg201")
        self.assertIn(("4205", "fwmark 0x1c9 unreachable"), self.rules6())

    def test_below_the_block_of_ipv6_of_the_gateway(self):
        """With IPv6 of the devices on, the rule is never inside the block (4000…4004): the watchdog of the block
        (gw/v6route, net.block_start) does not move it, a pref-less rule of the kernel would land inside it."""
        self.v6(GW_V6_BLOCK)
        self.run_bash("egress_awg_route_leg 257 257 kawg1")
        prefs = [int(p) for p, t in self.rules6() if "0x101" in t]
        self.assertEqual(prefs, [4005])
        self.assertTrue(all(p > 4004 for p in prefs))

    def test_closed_even_when_the_table_is_foreign(self):
        """Л2: a foreign table — IPv4 of the mark closed by its own rule, IPv6 closed all the same."""
        out, err, calls = self.run_bash("egress_awg_route_leg 257 257", routes="default via 85.143.0.1 dev eth0 \n",
                                        rules="0:\tfrom all lookup local\n")
        self.assertIn("RC:1", out)
        self.assertIn("IP:rule add fwmark 257 unreachable", calls)
        self.assertEqual(self.rules6(), [("4005", "fwmark 0x101 unreachable")])

    def test_a_leg_with_its_own_ipv6_rule_is_left_alone(self):
        self.v6("4100\tfwmark 0x101 lookup 257\n")
        out, err, calls = self.run_bash("egress_awg_route_leg 257 257 kawg1")
        self.assertIn("RC:0", out)
        self.assertEqual(self.rules6(), [("4100", "fwmark 0x101 lookup 257")])
        self.assertFalse([c for c in calls if c.startswith(("IP:-6 rule add", "IP:-6 rule del"))], calls)

    def test_a_kernel_without_ipv6(self):
        out, err, calls = self.run_bash("egress_awg_route_leg 257 257 kawg1", no_v6=True)
        self.assertIn("RC:0", out)
        self.assertEqual(err, "")
        self.assertFalse([c for c in calls if c.startswith("IP:-6 rule add")], calls)

    def test_taken_off_with_the_leg_kept_while_the_mark_stays(self):
        self.v6("4005\tfwmark 0x101 unreachable\n4006\tfwmark 0x102 unreachable\n4100\tfwmark 0x300 unreachable\n")
        self.run_bash("egress_awg_leg_remove kawg1 keep")                      # the mark still used: stays closed
        self.assertIn(("4005", "fwmark 0x101 unreachable"), self.rules6())
        out, err, calls = self.run_bash("egress_awg_leg_remove kawg1")
        self.assertIn("IP:-6 rule del fwmark 257 unreachable", calls)
        self.assertEqual(self.rules6(), [("4006", "fwmark 0x102 unreachable"), ("4100", "fwmark 0x300 unreachable")])

    def test_taken_off_with_kaskad(self):
        self.v6("4005\tfwmark 0x101 unreachable\n4010\tfwmark 0x101 lookup 257\n4100\tfwmark 0x300 unreachable\n"
                "4200\tfrom 2001:db8::1 lookup 300\n")
        out, err, calls = self.run_bash("k3_leg_routes_remove", rules="0:\tfrom all lookup local\n")
        self.assertIn("IP:-6 rule del pref 4005 fwmark 0x101 unreachable", calls)
        self.assertEqual(self.rules6(), [("4010", "fwmark 0x101 lookup 257"), ("4100", "fwmark 0x300 unreachable"),
                                         ("4200", "from 2001:db8::1 lookup 300")])

    def test_post_update_closes_the_working_legs_without_touching_them(self):
        """An update from 3.3.7.18: the legs up, IPv4 rules in place — every leg mark closed for IPv6, nothing else
        runs (no link, route, unit or xray command): the traffic of the clients does not drop."""
        rules = ("0:\tfrom all lookup local\n4005:\tfrom all fwmark 0x101 lookup 257\n"
                 "32765:\tfrom all fwmark 0x102 unreachable\n4007:\tfrom all fwmark 0x103 lookup 999\n"
                 "4003:\tfrom all fwmark 0x300/0xff00 lookup 200\n4009:\tfrom all fwmark 0x1c9 lookup 457\n"
                 "32766:\tfrom all lookup main\n")
        out, err, calls = self.run_bash("egress_legs_v6_close", rules=rules)
        self.assertIn("RC:0", out)
        self.assertEqual(sorted(self.rules6()), [("4005", "fwmark 0x101 unreachable"),
                                                 ("4006", "fwmark 0x102 unreachable"),
                                                 ("4205", "fwmark 0x1c9 unreachable")])
        self.assertEqual([c for c in calls if not c.startswith(("IP:-4 rule show", "IP:-6 rule show"))],
                         ["IP:-6 rule add pref 4005 fwmark 257 unreachable",
                          "IP:-6 rule add pref 4006 fwmark 258 unreachable",
                          "IP:-6 rule add pref 4205 fwmark 457 unreachable"])
        out, err, calls = self.run_bash("egress_legs_v6_close", rules=rules)          # again: nothing
        self.assertFalse([c for c in calls if c.startswith("IP:-6 rule add")], calls)

    def test_the_post_update_runs_it(self):
        body = function("k3_post_update")
        self.assertIn("\n    egress_legs_v6_close\n", body)
        self.assertIn('egress_awg_v6_close "$mark"', function("egress_awg_route_leg").splitlines()[2])


if __name__ == "__main__":
    unittest.main()
