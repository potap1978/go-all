"""V6T, test 6 (SPEC-V6T §11, §4 «UFW и Docker»): the twins of ``kaskad:compat`` / ``kaskad:compat-in`` in ip6tables —
put at position 1 only while IPv6 of the devices is on, taken away by the switch-off and the removal, nothing without
ip6tables; the rules of iptables (IPv4) are as before."""

from kaskad import compat
from kaskad.errors import KaskadError
from kaskad.gw import net, v6route
from kaskad.i18n import tr
from tests.fakes_nft import FakeIptables, World
from tests.gw.v6route_case import RouteCase
from tests.helpers import RootCase

FWD6 = ["FORWARD", "-m", "connmark", "--mark", "0x4b000000/0xff000000", "-m", "comment", "--comment",
        "kaskad:compat", "-j", "ACCEPT"]
IN6 = ["INPUT", "-m", "connmark", "--mark", "0x4b000000/0xff000000", "-m", "comment", "--comment",
       "kaskad:compat-in", "-j", "ACCEPT"]


class TwinsTest(RootCase):
    def setUp(self):
        super().setUp()
        self.w = World()
        self.ipt6 = FakeIptables()
        self.w.runner.on(["ip6tables"], self.ipt6)
        self.w.runner.binaries.add("ip6tables")

    def tearDown(self):
        self.assertEqual(self.w.runner.unmatched, [])
        super().tearDown()

    def test_put_on_top_once_and_removed(self):
        self.ipt6.policy[("filter", "FORWARD")] = "DROP"
        self.ipt6.add("filter", "FORWARD", "-j ufw6-before-forward")
        self.ipt6.add("filter", "INPUT", "-j ufw6-before-input")
        self.assertFalse(compat.present6(self.w.runner))
        self.assertTrue(compat.ensure6(self.w.runner))
        self.assertTrue(compat.ensure_in6(self.w.runner))
        self.assertEqual(self.ipt6.rules("filter", "FORWARD")[0], FWD6[1:])
        self.assertEqual(self.ipt6.rules("filter", "INPUT")[0], IN6[1:])
        self.assertFalse(compat.ensure6(self.w.runner))
        self.assertFalse(compat.ensure_in6(self.w.runner))
        self.assertTrue(compat.present6(self.w.runner) and compat.present_in6(self.w.runner))
        self.assertEqual(self.w.ipt.rules("filter", "FORWARD"), [])           # iptables of IPv4 is not touched
        self.assertEqual(compat.remove6(self.w.runner), 1)
        self.assertEqual(compat.remove_in6(self.w.runner), 1)
        self.assertEqual(self.ipt6.rules("filter", "FORWARD"), [["-j", "ufw6-before-forward"]])
        self.assertEqual(self.ipt6.rules("filter", "INPUT"), [["-j", "ufw6-before-input"]])
        self.assertFalse(compat.present6(self.w.runner))
        for c, _ in self.w.runner.calls:
            self.assertEqual(c[:3], ["ip6tables", "-w", "5"])

    def test_the_rules_of_ipv4_are_as_before(self):
        self.assertEqual(compat.rule_args(), FWD6)                      # the twins carry the same text
        self.assertEqual(compat.rule_args_in(), IN6)
        compat.ensure(self.w.runner)
        compat.ensure_in(self.w.runner)
        self.assertEqual([c[0] for c, _ in self.w.runner.calls], ["iptables"] * 4)
        self.assertEqual(self.ipt6.rules("filter", "FORWARD"), [])

    def test_no_ip6tables_nothing(self):
        self.w.runner.binaries.discard("ip6tables")
        self.assertFalse(compat.available6(self.w.runner))
        self.assertFalse(compat.ensure6(self.w.runner))
        self.assertFalse(compat.ensure_in6(self.w.runner))
        self.assertFalse(compat.present6(self.w.runner))
        self.assertEqual(compat.remove6(self.w.runner) + compat.remove_in6(self.w.runner), 0)
        self.assertEqual(self.w.runner.calls, [])

    def test_a_refusal_names_ip6tables(self):
        self.ipt6.fail_insert = "ip6tables: No chain/target/match by that name.\n"
        with self.assertRaises(KaskadError) as cm:
            compat.ensure6(self.w.runner)
        self.assertIn("ip6tables", str(cm.exception))
        self.assertIn("kaskad:compat", str(cm.exception))
        self.assertTrue(tr("compat.refused6", "en", comment="c", detail="d").startswith("ip6tables"))


class GatewayTest(RouteCase):
    def test_only_while_on(self):
        st = self.on_state()
        net.ensure_routing(self.w.runner, st)
        self.assertEqual(self.ipt6.rules("filter", "FORWARD")[0], FWD6[1:])
        self.assertEqual(self.ipt6.rules("filter", "INPUT")[0], IN6[1:])
        self.ipt6.chains = FakeIptables().chains                     # ``ip6tables -F``, ``ufw reload``
        probs = v6route.problems(self.w.runner, st)
        self.assertEqual(len([t for a, t in probs if a == "compat"]), 2, probs)
        v6route.check(st, self.w.runner, repair=True)
        self.assertTrue(compat.present6(self.w.runner) and compat.present_in6(self.w.runner))
        net.remove_routing(self.w.runner)
        net.release_networkd(self.w.runner)
        self.assertEqual(self.ipt6.rules("filter", "FORWARD"), [])
        self.assertEqual(self.ipt6.rules("filter", "INPUT"), [])

    def test_off_no_ip6tables_call(self):
        st = self.scenario(save=False)
        net.ensure_routing(self.w.runner, st)
        net.remove_routing(self.w.runner)
        net.release_networkd(self.w.runner)
        self.assertEqual(self.ipt6.calls, [])
