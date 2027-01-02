"""V6T, test 2 (SPEC-V6T §11, И-5, Зм-3): while IPv6 of the devices is off — no ``gateway.v6``, ``on = false``, the
record of another server, a broken record, a server without IPv6 — every point V6T touches gives what the tree of
5ea00283 (dev-17: V0 and ``gw_cap6``) gives, byte for byte: the boot file, the script of apply, the rules of gw_pre and
gw_dns, the collector's transaction, the conntrack calls. The one change V1 makes with the capture on: gw_cap6 without
its DNS line (BACKLOG «V0 — придирки»: the DNS of the gateway is IPv4 only, 10.77.0.1)."""

import copy
import unittest
from unittest import mock

from kaskad import nft, state
from kaskad.gw import net
from tests.fakes_gw import norm_ru_plain, register_dummies
from tests.fakes_nft import F443
from tests.gw import oldcode
from tests.gw.test_v6cap import no_ipv6
from tests.gw.v6t_case import V6Case, write_json

BASE = "5ea00283"
OLD = oldcode.load("net", BASE)
OLD_DNS = "meta l4proto { tcp, udp } th dport 53 return"


def unit_direct():
    """The unit of kaskad-gw-dnsdirect on disk: ``flush_direct_dns`` asks conntrack only then."""
    import os
    from kaskad.gw import dns as dnsd, sys as gsys
    p = gsys.unit_path(dnsd.UNIT_DIRECT)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w", encoding="utf-8") as f:
        f.write("[Unit]\n")


@unittest.skipIf(OLD is None, "no git history of %s" % BASE)
class OffBytesTest(V6Case):
    def with_capture(self, st):
        """OpenConnect and IKEv2 on: gw_cap6 of V0 is there."""
        register_dummies(("ikev2", {"ifaces": [], "dynamic": True}), ("ocserv", {"ifaces": ["kgw-oc*"]}))
        for k in ("ikev2", "ocserv"):
            st["gateway"]["inbounds"][k] = {"enabled": True}
        return st

    def states(self, capture=False):
        """(name, state) of IPv6 off, each saved (the conntrack twins read the saved one)."""
        from kaskad.gw import v6net
        mid = v6net.mid_here()
        for name, rec in (("none", None), ("on_false", {"on": False, "mid": mid}),
                          ("on_false_full", {"on": False, "mid": mid, "prefix": "fd12:3456:789a::/48",
                                             "off": ["wg"], "sticky": [], "dns6": True}),
                          ("restored", {"on": True, "mid": "0123456789abcdef", "dns6": True}),
                          ("no_mid", {"on": True}), ("bad", {"on": "yes", "mid": mid}),
                          ("bad_off", {"on": True, "mid": mid, "off": "wg"}), ("sys_off", {"on": True, "mid": mid})):
            st = self.scenario(save=False, forwards=[F443])
            if capture:
                self.with_capture(st)
            if rec is not None:
                st["gateway"]["v6"] = rec
            state.save(st)
            yield name, state.load()

    def old_sections(self):
        orig = nft.sections
        return mock.patch.object(nft, "sections", lambda: [OLD.SECTION if s is net.SECTION else s for s in orig()])

    def ext_off(self, name):
        """«sys_off»: disable_ipv6=1 on the interface of the default route (eth1 of ``ipv6_on``)."""
        self.addresses()
        if name == "sys_off":
            write_json("/var/lib/kaskad/gw/addresses.json", {"v": 1, "at": 0, "addrs": [], "addresses6": [],
                                                             "route6": {"dev": "eth1", "via": "fe80::1", "src": ""},
                                                             "route": {"dev": "eth0"}})

    def record(self):
        calls = []
        orig = self.w.runner.run

        def run(argv, **kw):
            calls.append((list(argv), kw.get("input")))
            return orig(argv, **kw)
        return calls, mock.patch.object(self.w.runner, "run", run)

    def check_state(self, name, st, capture):
        from kaskad.gw import v6net
        self.ext_off(name)
        self.assertFalse(v6net.on(st), name)
        with mock.patch.object(net, "RU_FORM", "concat"):
            new_full = nft.render_full(st)
            with self.old_sections():
                old_full = nft.render_full(st)
            if capture:
                self.assertEqual(new_full.count(OLD_DNS), 0, name)
                self.assertEqual(old_full.count(OLD_DNS), 1, name)
                old_full = old_full.replace("\t\t%s\n" % OLD_DNS, "")
            self.assertEqual(norm_ru_plain(new_full), old_full, name)
            nft.apply(st, self.w.runner)
            live = nft.read_live(self.w.runner)
            new_up = nft.render_update(st, copy.deepcopy(live), {"runner": self.w.runner})
            with self.old_sections():
                old_up = nft.render_update(st, copy.deepcopy(live), {"runner": self.w.runner})
            if capture:
                old_up = old_up.replace("add rule ip6 kaskad6 gw_cap6 %s\n" % OLD_DNS, "")
            self.assertEqual(norm_ru_plain(new_up), old_up, name)
            self.assertNotIn("gw_aaaa", new_up + new_full)
            self.assertNotIn("gw_tun6", new_up + new_full)
            # the rules of ip kaskad, gw_dns, the capture, the script of the map
            self.assertEqual(net.rules(st), OLD.rules(st), name)
        self.assertEqual(net.dns_dnat_rules(st), OLD.dns_dnat_rules(st), name)
        self.assertEqual(net.cap6_from(st), OLD.cap6_from(st), name)
        self.assertEqual(net.cap6_rules(st), [r for r in OLD.cap6_rules(st) if r != OLD_DNS], name)
        p = net.plan(st, self.w.runner)
        self.assertEqual(net.map_script(st, p["elems"], net.rd_addresses(st, p), p.get("ruonly")),
                         OLD.map_script(st, p["elems"], OLD.rd_addresses(st, p), p.get("ruonly")), name)
        self.assertNotIn(v6net.KEY, p)
        self.assertEqual(net.ip6_problems(st, self.w.runner), [], name)

    def test_boot_file_apply_rules(self):
        for capture in (False, True):
            for name, st in self.states(capture):
                self.check_state(name, st, capture)

    def test_the_collector_and_conntrack(self):
        """update_map of a change (a device to «block») from one snapshot of the live table: the same runs of nft and
        conntrack; the twins of conntrack (flush_marks, flush_devices, flush_conntrack) — the same calls."""
        unit_direct()
        for name, st in self.states():
            self.ext_off(name)
            nft.apply(st, self.w.runner)
            st["gateway"]["devices"][1]["route"] = {"via": "block"}
            state.save(st)
            st = state.load()
            self.w.conntrack.dns_flows = {("10.77.1.10", "udp"): 1}
            live = nft.read_live(self.w.runner)
            runs = []
            cut = []
            for mod in (net, OLD):
                calls, patch = self.record()
                # LV8 (14.11): the cut of a way taken is new on purpose — compared without it, its own calls below
                lv8 = mock.patch.object(net, "cut_lost", side_effect=lambda r, s, lost: cut.append(lost) or 0)
                with patch, lv8:
                    changed = mod.update_map(self.w.runner, st, live=copy.deepcopy(live))
                    mod.flush_marks(self.w.runner, [0x102, 0x301])
                    mod.flush_devices(self.w.runner, ["10.77.1.10", "10.77.1.11"], 0x102)
                    mod.flush_conntrack(self.w.runner, st)
                    mod.flush_direct_dns(self.w.runner, st, {"10.77.1.10": 0x102})
                runs.append((changed, calls))
                self.w.conntrack.dns_flows = {("10.77.1.10", "udp"): 1}
            self.assertTrue(runs[0][0], name)
            self.assertEqual(runs[0], runs[1], name)
            self.assertFalse([c for c, _ in runs[0][1] if "ipv6" in c], name)
            self.assertEqual(cut, [{"10.77.1.11": frozenset(), "10.77.3.10": frozenset()}], name)   # d2 to «block»
            calls, patch = self.record()
            with patch:
                net.cut_lost(self.w.runner, st, cut[0])
            self.assertTrue(calls, name)
            self.assertFalse([c for c, _ in calls if "ipv6" in c], name)              # IPv6 off: no twin


ROUTING_BASE = "5ccb0da0"                       # V1 accepted: «выключено — как сейчас» for the routing of V2
OLD_ROUTING = oldcode.load("net", ROUTING_BASE)


@unittest.skipIf(OLD_ROUTING is None, "no git history of %s" % ROUTING_BASE)
class OffRoutingTest(V6Case):
    """V2 (§10.1): while IPv6 of the devices is off and nothing of it was ever on here (no v6-sys.json), ensure_routing,
    remove_routing and release_networkd run the commands of 5ccb0da0 one for one — no ``ip -6 rule``, no sysctl of
    IPv6, no ip6tables; the minute watchdog adds none either."""

    states, ext_off, record, with_capture = (OffBytesTest.states, OffBytesTest.ext_off, OffBytesTest.record,
                                             OffBytesTest.with_capture)

    def snapshot(self):
        ip = self.w.ip
        return copy.deepcopy((ip.rules, ip.routes, ip.links, self.w.sysctl.values))

    def restore_snapshot(self, snap):
        ip = self.w.ip
        ip.rules, ip.routes, ip.links, self.w.sysctl.values = copy.deepcopy(snap)
        ip.sysctl_values = self.w.sysctl.values

    def runs(self, st):
        out = []
        snap = self.snapshot()
        for mod in (net, OLD_ROUTING):
            self.restore_snapshot(snap)
            calls, patch = self.record()
            with patch:
                done = mod.ensure_routing(self.w.runner, st)
                again = mod.ensure_routing(self.w.runner, st)
                gone = mod.remove_routing(self.w.runner)
                freed = mod.release_networkd(self.w.runner)
            out.append(((done, again, gone, freed), calls))
        return out

    def test_routing_the_same_commands(self):
        from kaskad.gw import v6sys
        for name, st in self.states():
            self.ext_off(name)
            self.assertFalse(v6sys.recorded(), name)
            new, old = self.runs(st)
            self.assertEqual(new, old, name)
            self.assertFalse([c for c, _ in new[1] if "-6" in c or "ip6tables" in c[0]
                              or (c[:1] == ["sysctl"] and "ipv6" in " ".join(c))], name)

    def test_the_watchdog_adds_no_command(self):
        from kaskad import netcheck
        from kaskad.gw import v6route
        for name, st in self.states():
            self.ext_off(name)
            nft.apply(st, self.w.runner)
            net.ensure_routing(self.w.runner, st)
            calls, patch = self.record()
            with patch:
                self.assertEqual(v6route.check(st, self.w.runner, repair=True), [], name)
                netcheck.check(self.w.runner, repair=True)
            self.assertFalse([c for c, _ in calls if "-6" in c or "ip6tables" in c[0]
                              or (c[:1] == ["sysctl"] and "ipv6" in " ".join(c))], name)
