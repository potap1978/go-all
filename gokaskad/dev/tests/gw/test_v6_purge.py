"""V6T, test 15 (SPEC-V6T §11, §10.3, С-5): the removal of the gateway while IPv6 of the devices is on — ``gw purge``,
``gw disable``, ``net teardown`` — with a fake node: forwarding and accept_ra back to the values before, the sysctl file
and the drop-in of networkd gone, ``ip -6 rule del``, ``ip6tables -D``, the services of IPv6 DNS stopped — all of it
BEFORE /etc/kaskad/gw goes (its v6-sys.json holds the values). After it — sysctl, ip -6 rule, /etc/sysctl.d and the
drop-ins as before the switch-on. ops.py is not changed: ``_core_down``/``disable`` call ``net.remove_routing`` and
``net.release_networkd``."""

import os
import shutil
from unittest import mock

from kaskad import nft, paths, state
from kaskad.gw import net, ops, v6net, v6sys
from kaskad.gw import sys as gsys
from tests.gw.v6route_case import RA_ROUTE, RouteCase

FWD = "net.ipv6.conf.all.forwarding"
RA = "net.ipv6.conf.eth0.accept_ra"
KERNEL6 = [(0, "from all lookup local"), (32766, "from all lookup main")]


class PurgeTest(RouteCase):
    def switched_on(self):
        """The gateway on with IPv6 of the devices (eth0 by SLAAC, managed by networkd), the two services of IPv6 DNS
        there (V4 makes them; here — their unit files and the units running)."""
        self.networkd()
        st = self.on_state()
        state.save(st)
        st = state.load()
        nft.apply(st, self.w.runner)
        net.ensure_routing(self.w.runner, st)
        for u in v6net.DNS6_UNITS:
            gsys.write_unit(u, "[Unit]\nDescription=%s\n" % u)
            self.w.sysd.units[u] = {"enabled": True, "active": True}
        self.assertEqual((self.w.sysctl.values[FWD], self.w.sysctl.values[RA]), ("1", "2"))
        self.assertTrue(os.path.exists(paths.P(v6sys.dropin_path("10-netplan-eth0.network"))))
        self.assertTrue(self.ipt6.rules("filter", "FORWARD"))
        self.files = [paths.P(v6sys.SYSCTL_FILE), paths.P(v6sys.dropin_path("10-netplan-eth0.network")),
                      v6sys.record_path()]
        return st

    def watch_rmtree(self):
        """At the moment /etc/kaskad/gw goes: what of V6T is still there and how many commands ran."""
        seen = {}
        real = shutil.rmtree

        def rmtree(d, *a, **kw):
            if d == paths.gw_dir() and "left" not in seen:
                seen["left"] = [f for f in self.files if os.path.lexists(f)]
                seen["calls"] = len(self.w.runner.calls)
            return real(d, *a, **kw)
        return seen, mock.patch.object(ops.shutil, "rmtree", rmtree)

    def assert_as_before(self, since):
        calls = [c for c, _ in self.w.runner.calls[since:]]
        self.assertIn(["sysctl", "-w", FWD + "=0"], calls)
        self.assertIn(["sysctl", "-w", RA + "=1"], calls)
        self.assertEqual(len([c for c in calls if c[:4] == ["ip", "-6", "rule", "del"]]), 3)
        self.assertIn(["ip6tables", "-w", "5", "-D", "FORWARD", "-m", "connmark", "--mark", "0x4b000000/0xff000000",
                       "-m", "comment", "--comment", "kaskad:compat", "-j", "ACCEPT"], calls)
        self.assertIn(["ip6tables", "-w", "5", "-D", "INPUT", "-m", "connmark", "--mark", "0x4b000000/0xff000000",
                       "-m", "comment", "--comment", "kaskad:compat-in", "-j", "ACCEPT"], calls)
        for u in v6net.DNS6_UNITS:
            self.assertIn(["systemctl", "disable", "--now", u], calls)
        fwd0 = calls.index(["sysctl", "-w", FWD + "=0"])
        self.assertLess(fwd0, [i for i, c in enumerate(calls) if c[:4] == ["ip", "-6", "rule", "del"]][0])
        # after: as before the switch-on
        self.assertEqual((self.w.sysctl.values[FWD], self.w.sysctl.values[RA]), ("0", "1"))
        self.assertEqual(self.ip6.ordered(), KERNEL6)
        self.assertEqual((self.ip6.routes.get("199"), self.ip6.routes.get("200")), ([], []))
        self.assertIn(RA_ROUTE, self.ip6.routes["main"])
        self.assertEqual(self.ipt6.rules("filter", "FORWARD") + self.ipt6.rules("filter", "INPUT"), [])
        self.assertFalse([f for f in self.files if os.path.lexists(f)])
        self.assertFalse(os.path.exists(paths.P(os.path.dirname(v6sys.dropin_path("10-netplan-eth0.network")))))
        self.assertFalse([n for n in os.listdir(paths.P("/etc/sysctl.d")) if "v6" in n])
        for u in v6net.DNS6_UNITS:
            self.assertFalse(self.w.sysd.units[u]["active"])

    def test_purge(self):
        self.switched_on()
        n = len(self.w.runner.calls)
        seen, patch = self.watch_rmtree()
        with patch:
            res = ops.purge(self.w.runner)
        self.assertTrue(res["ok"], res)
        self.assertEqual(seen["left"], [])                       # everything of V6T went before /etc/kaskad/gw
        self.assert_as_before(n)
        before_rmtree = [c for c, _ in self.w.runner.calls[n:seen["calls"]]]
        self.assertIn(["sysctl", "-w", FWD + "=0"], before_rmtree)
        self.assertTrue([c for c in before_rmtree if c[:4] == ["ip", "-6", "rule", "del"]])

    def test_disable(self):
        self.switched_on()
        n = len(self.w.runner.calls)
        ops.disable(self.w.runner)
        self.assert_as_before(n)

    def test_teardown(self):
        self.switched_on()
        n = len(self.w.runner.calls)
        ops.teardown(self.w.runner)
        self.assert_as_before(n)

    def test_purge_of_a_gateway_already_off_with_leftovers(self):
        """``gw disable`` cut short (the record and the rules left), then purge: the leftovers go as well."""
        st = self.switched_on()
        st["gateway"]["enabled"] = False
        state.save(st)
        n = len(self.w.runner.calls)
        seen, patch = self.watch_rmtree()
        with patch:
            ops.purge(self.w.runner)
        self.assertEqual(seen["left"], [])
        self.assert_as_before(n)
