"""V6T, test 5 (SPEC-V6T §11, §4 «Маршрутизация» и «Система», Р-12, С-6, Зм-7, И-6): ip -6 rule and the tables 199/200
of IPv6, the pinning over foreign rules (wg-quick), the kill switch before forwarding, accept_ra = 2 before forwarding
(the kernel purges the routes of RA otherwise — the fake does it too), the drop-in of systemd-networkd without
applying it, ``restore`` back to the values before, the minute watchdog."""

import json
import os
from unittest import mock

from kaskad import netcheck, paths, util
from kaskad.gw import net, v6net, v6route, v6sys
from tests.fakes_nft import FakeIptables
from tests.gw.v6route_case import ADDR_DHCP, ADDR_STATIC, RA_ROUTE, STATIC_ROUTE, RouteCase

FWD = "net.ipv6.conf.all.forwarding"
RA = "net.ipv6.conf.eth0.accept_ra"


def text(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def record():
    return json.loads(text(v6sys.record_path()))


def lines(path):
    """The lines of a system file without its comments."""
    return [ln for ln in text(path).splitlines() if not ln.startswith("#")]


class RulesTest(RouteCase):
    def block(self, pfx, start=4000):
        return [(start + 1, "from all to %s lookup main" % pfx), (start + 3, "from all fwmark 0x300/0xff00 lookup 200"),
                (start + 4, "from %s fwmark 0/0xffff lookup 199" % pfx)]

    def test_the_rules_the_tables_and_the_order(self):
        st = self.on_state()
        pfx = self.prefix(st)
        net.ensure_routing(self.w.runner, st)
        self.assertEqual(self.ours6(), self.block(pfx))
        self.assertFalse([t for _, t in self.ip6.rules if "0x200" in t or "0x10000" in t])     # no 4002 (П-2), no 4000
        self.assertEqual(self.ip6.routes["199"], ["unreachable default dev lo metric 1024 pref medium"])
        self.assertEqual(self.ip6.routes["200"], ["local default dev lo metric 1024 pref medium"])
        calls = [c for c, _ in self.w.runner.calls]
        first_rule = calls.index(["ip", "-6", "rule", "add", "pref", "4001", "to", pfx, "lookup", "main"])
        kill_route = calls.index(["ip", "-6", "route", "add", "unreachable", "default", "table", "199"])
        kill_rule = [i for i, c in enumerate(calls) if c[:6] == ["ip", "-6", "rule", "add", "pref", "4004"]][0]
        ra = calls.index(["sysctl", "-w", RA + "=2"])
        fwd = calls.index(["sysctl", "-w", FWD + "=1"])
        self.assertLess(kill_route, first_rule)                 # the kill switch: its route, then the rules ...
        self.assertLess(kill_rule, ra)                          # ... before anything can be forwarded
        self.assertLess(ra, fwd)                                # Р-12: accept_ra = 2 first
        self.assertIn(RA_ROUTE, self.ip6.routes["main"])        # so the purge of forwarding spared the RA route
        self.assertEqual(self.w.sysctl.values[FWD], "1")
        self.assertEqual(v6route.problems(self.w.runner, st), [])
        n = len(self.w.runner.calls)
        self.assertEqual(net.ensure_routing(self.w.runner, st), [])           # idempotent: nothing written again
        again = [c for c, _ in self.w.runner.calls[n:]]
        self.assertFalse([c for c in again if c[:2] == ["sysctl", "-w"] or c[2:4] in (["rule", "add"], ["route", "add"])])

    def test_the_kernel_decides_through_kgw0(self):
        st = self.on_state()
        pfx = self.prefix(st)
        net.ensure_routing(self.w.runner, st)
        src = pfx.replace("::/48", ":ffff::2")
        d = lambda mark: v6route.decision(self.w.runner, v6route.PROBE_DST6, src, "kgw0", mark)   # noqa: E731
        self.assertEqual((d(0x301)["type"], d(0x301)["table"]), ("local", "200"))     # TPROXY6 is delivered here
        self.assertEqual(d(0)["type"], "unreachable")                                 # unmarked: the kill switch
        self.assertEqual((d(0x201)["type"], d(0x201)["table"]), ("unicast", "main"))  # «напрямую»: by main
        self.assertEqual((d(0x2fc)["type"], d(0x2fc)["table"]), ("unicast", "main"))  # closed: no rule, gw_fwd6 rejects

    def wg_quick(self, pref=None):
        """``wg-quick up`` of a full tunnel with IPv6: its two rules (without a pref — the kernel puts each right above
        our first one) and its table."""
        self.w.ip.add_link("wg0", "none", ["10.66.0.2/32"])
        self.ip6.routes["51820"] = ["default dev wg0 metric 1024 pref medium"]
        p = self.ip6.default_pref() if pref is None else pref
        self.ip6.rules.append((p, "not from all fwmark 0xca6c lookup 51820"))
        p = self.ip6.default_pref() if pref is None else pref
        self.ip6.rules.append((p, "from all lookup main suppress_prefixlength 0"))

    def test_the_capture_of_v0_keeps_a_kill_switch(self):
        """A prefix of one's own: the capture of V0 (OpenConnect/IKEv2 excluded) keeps the prefix of v6cap — its
        unmarked packet finds «unreachable» as well once forwarding is on (no nft: the kernel no longer drops it)."""
        from kaskad.gw import v6cap
        st = self.on_state(prefix="fd12:3456:789a::/48")
        net.ensure_routing(self.w.runner, st)
        cap = v6cap.prefix()
        self.assertIn((4002, "from %s fwmark 0/0xffff lookup 199" % cap), self.ours6())
        self.assertEqual(self.w.sysctl.values[FWD], "1")
        d = v6route.decision(self.w.runner, v6route.PROBE_DST6, cap.replace("::/48", ":b00::5"), "kgw0")
        self.assertEqual(d["type"], "unreachable")
        self.assertEqual(v6route.problems(self.w.runner, st), [])
        net.remove_routing(self.w.runner)                       # all four go, 4002 included (REV-V2, мутация MB)
        net.release_networkd(self.w.runner)
        self.assertEqual(self.ours6(), [])
        net.ensure_routing(self.w.runner, st)
        self.ip6.rules = [r for r in self.ip6.rules if r[0] != 4002]
        self.assertTrue([t for a, t in v6route.problems(self.w.runner, st) if a == "route" and cap in t])

    def test_wg_quick_after_the_gateway(self):
        st = self.on_state()
        pfx = self.prefix(st)
        net.ensure_routing(self.w.runner, st)
        self.wg_quick()
        self.assertEqual([p for p, t in self.ip6.ordered() if "51820" in t or "suppress" in t], [3999, 4000])
        probs = v6route.problems(self.w.runner, st)
        self.assertTrue([t for a, t in probs if a == "route" and "4000" in t], probs)
        net.ensure_routing(self.w.runner, st)
        self.assertEqual(self.ours6(), [(3995, "from all to %s lookup main" % pfx),
                                        (3997, "from all fwmark 0x300/0xff00 lookup 200"),
                                        (3998, "from %s fwmark 0/0xffff lookup 199" % pfx),
                                        (3999, "from all lookup main suppress_prefixlength 0"),
                                        (4000, "not from all fwmark 0xca6c lookup 51820")])
        self.assertEqual(v6route.problems(self.w.runner, st), [])
        src = pfx.replace("::/48", ":ffff::2")
        self.assertEqual(v6route.decision(self.w.runner, v6route.PROBE_DST6, src, "kgw0")["type"], "unreachable")

    def test_a_foreign_rule_above_the_block_decides(self):
        """A foreign rule with a pref of its own above the block (outside its prefs): only the kernel's decision shows
        it takes our classes — the block goes above it, the log says which rule was in the way."""
        st = self.on_state()
        pfx = self.prefix(st)
        net.ensure_routing(self.w.runner, st)
        self.wg_quick(pref=3000)
        probs = v6route.problems(self.w.runner, st)
        hij = [t for a, t in probs if a == "route" and "51820" in t]
        self.assertTrue(hij, probs)
        said = []
        with mock.patch.object(util, "log_action", said.append):
            net.ensure_routing(self.w.runner, st)
        self.assertEqual([p for p, _ in self.ours6()][:3], [2996, 2998, 2999])
        self.assertTrue([ln for ln in said if "IPv6" in ln and "2995" in ln], said)
        self.assertEqual(v6route.problems(self.w.runner, st), [])
        src = pfx.replace("::/48", ":ffff::2")
        self.assertEqual(v6route.decision(self.w.runner, v6route.PROBE_DST6, src, "kgw0")["type"], "unreachable")

    def test_another_prefix_goes_a_foreign_one_stays(self):
        st = self.on_state()
        old = self.prefix(st)
        net.ensure_routing(self.w.runner, st)
        self.ip6.rules.append((5000, "from all to fd99:1:2::/48 lookup main"))        # someone's own, never ours
        st = self.on_state(prefix="fd12:3456:789a::/48")
        net.ensure_routing(self.w.runner, st)
        cap = (4002, "from %s fwmark 0/0xffff lookup 199" % old)          # the capture of V0 keeps the old prefix
        self.assertEqual([r for r in self.ours6() if r[0] < 5000], sorted(self.block("fd12:3456:789a::/48") + [cap]))
        self.assertIn((5000, "from all to fd99:1:2::/48 lookup main"), self.ip6.rules)
        self.assertFalse([t for p, t in self.ip6.rules if old in t and p != 4002])
        self.assertEqual(record()["prefixes"], [old, "fd12:3456:789a::/48"])

    def test_removal_takes_ours_only(self):
        st = self.on_state()
        net.ensure_routing(self.w.runner, st)
        self.ip6.rules.append((5000, "from all to fd99:1:2::/48 lookup main"))
        net.remove_routing(self.w.runner)
        net.release_networkd(self.w.runner)
        self.assertEqual(self.ours6(), [(5000, "from all to fd99:1:2::/48 lookup main")])
        self.assertEqual(self.ip6.routes["199"], [])
        self.assertEqual(self.ip6.routes["200"], [])
        self.assertEqual(self.w.sysctl.values[FWD], "0")
        self.assertFalse(v6sys.recorded())

    def test_a_table_of_someone_else_no_kill_switch_no_forwarding(self):
        self.ip6.routes["199"] = ["default via fe80::9 dev eth0 metric 1024 pref medium"]
        st = self.on_state()
        said = []
        with mock.patch.object(util, "log_action", said.append):
            net.ensure_routing(self.w.runner, st)            # IPv4 goes on: no exception
        self.assertEqual(self.w.sysctl.values[FWD], "0")
        self.assertNotIn(["sysctl", "-w", FWD + "=1"], [c for c, _ in self.w.runner.calls])
        self.assertEqual(self.ip6.routes["199"], ["default via fe80::9 dev eth0 metric 1024 pref medium"])
        self.assertTrue([ln for ln in said if "199" in ln], said)
        probs = v6route.problems(self.w.runner, st)
        self.assertTrue([t for a, t in probs if a == "conflict" and "199" in t], probs)
        self.assertTrue([t for a, t in probs if a == "sys"], probs)                    # forwarding stays off
        self.assertFalse([t for a, t in probs if a == "route"], probs)    # its class is not asked: no false «hijack»
        self.assertEqual(len([t for a, t in probs if a == "conflict"]), 1, probs)
        self.assertTrue(v6route.preflight(self.w.runner))
        with self.assertRaises(Exception):
            v6route.ensure(self.w.runner, st, raising=True)

    def test_a_rule_refused_ipv4_goes_on_once_in_the_log(self):
        self.ip6.refuse.add(("rule", "add"))
        st = self.on_state()
        said = []
        with mock.patch.object(util, "log_action", said.append):
            done = net.ensure_routing(self.w.runner, st)
            net.ensure_routing(self.w.runner, st)
        self.assertTrue([d for d in done if d.startswith("ip rule 4004")])           # IPv4 is whole
        self.assertEqual(self.w.sysctl.values[FWD], "0")
        self.assertEqual(len([ln for ln in said if "IPv6" in ln]), 1, said)
        self.assertTrue(v6sys.recorded())                     # written before the first change: remove finds it all

    def test_ip6tables_refusing_is_told_once_forwarding_goes_on(self):
        self.ipt6.fail_insert = "ip6tables: Resource temporarily unavailable.\n"
        st = self.on_state()
        said = []
        with mock.patch.object(util, "log_action", said.append):
            net.ensure_routing(self.w.runner, st)
            net.ensure_routing(self.w.runner, st)
        self.assertEqual(len([ln for ln in said if "ip6tables" in ln]), 1, said)
        self.assertEqual(self.w.sysctl.values[FWD], "1")               # no leak without the twin: only UFW cuts
        with self.assertRaises(Exception):
            v6route.ensure(self.w.runner, st, raising=True)

    def test_the_record_is_written_before_any_change(self):
        st = self.on_state()
        seen = []
        orig = self.ip6.__call__

        def ip6(argv, inp):
            if argv[2:4] in (["rule", "add"], ["route", "add"]):
                seen.append(v6sys.recorded())
            return orig(argv, inp)
        self.w.runner._handlers[0] = (["ip", "-6"], ip6)
        net.ensure_routing(self.w.runner, st)
        self.assertTrue(seen and all(seen), seen)


class SysTest(RouteCase):
    """Р-12 / С-6: where accept_ra = 2 goes, the drop-in of networkd, restore."""

    def test_proto_ra(self):
        st = self.on_state()
        net.ensure_routing(self.w.runner, st)
        self.assertEqual(self.w.sysctl.values[RA], "2")
        self.assertEqual(lines(paths.P(v6sys.SYSCTL_FILE)), [RA + " = 2", FWD + " = 1"])   # accept_ra first at boot too
        self.assertEqual(oct(os.stat(paths.P(v6sys.SYSCTL_FILE)).st_mode & 0o777), "0o644")
        self.assertEqual(oct(os.stat(v6sys.record_path()).st_mode & 0o777), "0o600")
        self.assertEqual(record(),
                         {"forwarding": "0", "accept_ra": {"eth0": "1"}, "networkd": [], "made": [],
                          "prefixes": [self.prefix(st)]})

    def test_static_route_with_a_dynamic_address(self):
        """С-6: ``default via fe80::1 proto static`` + an address ``dynamic valid_lft 86000`` -> 2."""
        self.ip6.routes["main"] = [STATIC_ROUTE]
        st = self.on_state()
        net.ensure_routing(self.w.runner, st)
        self.assertEqual(self.w.sysctl.values[RA], "2")

    def test_a_finite_lifetime_alone(self):
        self.ip6.routes["main"] = [STATIC_ROUTE]
        self.ip6.addrs = {"eth0": [ADDR_DHCP]}
        st = self.on_state()
        net.ensure_routing(self.w.runner, st)
        self.assertEqual(self.w.sysctl.values[RA], "2")

    def test_a_dynamic_address_of_an_infinite_prefix(self):
        """SLAAC from an RA whose prefix lives «forever»: ``dynamic … valid_lft forever`` — RA still keeps it."""
        self.ip6.routes["main"] = [STATIC_ROUTE]
        self.ip6.addrs = {"eth0": [ADDR_STATIC.replace("scope global", "scope global dynamic mngtmpaddr")]}
        st = self.on_state()
        net.ensure_routing(self.w.runner, st)
        self.assertEqual(self.w.sysctl.values[RA], "2")

    def test_a_route_of_ra_with_a_static_address(self):
        self.ip6.addrs = {"eth0": [ADDR_STATIC]}
        st = self.on_state()
        net.ensure_routing(self.w.runner, st)
        self.assertEqual(self.w.sysctl.values[RA], "2")
        self.assertIn(RA_ROUTE, self.ip6.routes["main"])

    def test_static_only_is_not_touched(self):
        self.ip6.routes["main"] = [STATIC_ROUTE]
        self.ip6.addrs = {"eth0": [ADDR_STATIC]}
        self.networkd()
        st = self.on_state()
        net.ensure_routing(self.w.runner, st)
        self.assertEqual(self.w.sysctl.values[RA], "1")
        self.assertNotIn(["sysctl", "-w", RA + "=2"], [c for c, _ in self.w.runner.calls])
        self.assertEqual(self.w.sysctl.values[FWD], "1")
        self.assertFalse(os.path.exists(paths.P(v6sys.dropin_path("10-netplan-eth0.network"))))
        self.assertEqual(lines(paths.P(v6sys.SYSCTL_FILE)), [FWD + " = 1"])

    def test_networkd_gets_its_drop_in_without_applying_it(self):
        """networkd takes RA itself (the kernel's accept_ra = 0): the kernel value stays, the drop-in is written; not
        one restart, reload or reconfigure (Зм-7)."""
        self.w.sysctl.values[RA] = "0"
        self.networkd()
        st = self.on_state()
        net.ensure_routing(self.w.runner, st)
        self.assertEqual(self.w.sysctl.values[RA], "0")
        p = paths.P(v6sys.dropin_path("10-netplan-eth0.network"))
        self.assertEqual(text(p), v6sys.DROPIN_TEXT)
        self.assertIn("IPv6AcceptRA=yes", v6sys.DROPIN_TEXT)
        self.assertEqual(oct(os.stat(p).st_mode & 0o777), "0o644")
        self.assertEqual(oct(os.stat(os.path.dirname(p)).st_mode & 0o777), "0o755")
        for c, _ in self.w.runner.calls:
            line = " ".join(c)
            self.assertNotIn("networkctl", line)
            self.assertFalse("systemd-networkd" in line and ("restart" in line or "reload" in line), line)
        rec = record()
        self.assertEqual(rec["networkd"], ["10-netplan-eth0.network"])
        self.assertEqual(rec["accept_ra"], {})
        net.remove_routing(self.w.runner)
        net.release_networkd(self.w.runner)
        self.assertFalse(os.path.exists(p))
        self.assertFalse(os.path.exists(os.path.dirname(p)))          # the directory this module made
        for c, _ in self.w.runner.calls:
            self.assertNotIn("networkctl", " ".join(c))

    def test_an_unmanaged_link_gets_no_drop_in(self):
        self.networkd(state="unmanaged")
        st = self.on_state()
        net.ensure_routing(self.w.runner, st)
        self.assertEqual(record()["networkd"], [])

    def test_restore_gives_back_what_was_there(self):
        st = self.on_state()
        net.ensure_routing(self.w.runner, st)
        self.assertEqual((self.w.sysctl.values[FWD], self.w.sysctl.values[RA]), ("1", "2"))
        n = len(self.w.runner.calls)
        net.remove_routing(self.w.runner)
        net.release_networkd(self.w.runner)
        calls = [c for c, _ in self.w.runner.calls[n:]]
        self.assertEqual((self.w.sysctl.values[FWD], self.w.sysctl.values[RA]), ("0", "1"))
        self.assertLess(calls.index(["sysctl", "-w", FWD + "=0"]),
                        [i for i, c in enumerate(calls) if c[2:4] == ["rule", "del"]][0])   # forwarding off first
        self.assertFalse(os.path.exists(paths.P(v6sys.SYSCTL_FILE)))
        self.assertFalse(v6sys.recorded())
        n = len(self.w.runner.calls)
        net.remove_routing(self.w.runner)                        # again: no record — not one command of IPv6
        net.release_networkd(self.w.runner)
        self.assertFalse([c for c, _ in self.w.runner.calls[n:] if "-6" in c or "ipv6" in " ".join(c)])

    def test_forwarding_on_before_us_is_never_written(self):
        """Docker or a VPN had forwarding = 1: neither on nor off it is written (a write of 1 purges RA routes)."""
        self.w.sysctl.values[FWD] = "1"
        st = self.on_state()
        net.ensure_routing(self.w.runner, st)
        net.remove_routing(self.w.runner)
        net.release_networkd(self.w.runner)
        self.assertFalse([w for w in self.sysctl_writes() if w.startswith(FWD)])
        self.assertEqual(self.w.sysctl.values[FWD], "1")
        self.assertEqual(self.w.sysctl.values[RA], "1")

    def test_a_value_changed_meanwhile_stays(self):
        st = self.on_state()
        net.ensure_routing(self.w.runner, st)
        self.w.sysctl.values[RA] = "0"                       # the admin (or networkd) took RA meanwhile
        net.remove_routing(self.w.runner)
        net.release_networkd(self.w.runner)
        self.assertEqual(self.w.sysctl.values[RA], "0")

    def test_a_file_that_does_not_go_keeps_the_record(self):
        st = self.on_state()
        net.ensure_routing(self.w.runner, st)
        os.unlink(paths.P(v6sys.SYSCTL_FILE))
        os.makedirs(paths.P(v6sys.SYSCTL_FILE))               # unlink refuses a directory
        said = []
        with mock.patch.object(util, "log_action", said.append):
            net.remove_routing(self.w.runner)
            net.release_networkd(self.w.runner)
        self.assertTrue(v6sys.recorded())
        self.assertTrue([ln for ln in said if v6sys.SYSCTL_FILE in ln], said)

    def test_an_older_record_is_not_overwritten(self):
        st = self.on_state()
        net.ensure_routing(self.w.runner, st)
        self.w.sysctl.values[RA] = "1"                       # ifupdown re-upped eth0 with its accept_ra 1
        v6route.ensure(self.w.runner, st, raising=True)
        rec = record()
        self.assertEqual((rec["forwarding"], rec["accept_ra"]), ("0", {"eth0": "1"}))   # still the values before us
        self.assertEqual(self.w.sysctl.values[RA], "2")

    def test_an_interface_name_sysctl_cannot_carry(self):
        self.ip6.addrs = {"eth0": [], "en:weird": [ADDR_DHCP]}
        self.ip6.routes["main"] = [STATIC_ROUTE]
        st = self.on_state()
        with self.assertRaises(Exception):
            v6route.ensure(self.w.runner, st, raising=True)
        self.assertFalse(v6sys.recorded())
        self.assertFalse([c for c, _ in self.w.runner.calls if c[2:4] in (["rule", "add"], ["route", "add"])
                          and "-6" in c])
        self.assertTrue(v6route.preflight(self.w.runner))

    def test_a_vlan_name(self):
        self.ip6.addrs = {"eth0.100": [ADDR_DHCP]}
        self.ip6.routes["main"] = [STATIC_ROUTE]
        self.w.sysctl.values["net.ipv6.conf.eth0/100.accept_ra"] = "1"
        st = self.on_state()
        net.ensure_routing(self.w.runner, st)
        self.assertEqual(self.w.sysctl.values["net.ipv6.conf.eth0/100.accept_ra"], "2")

    def test_forwarding_unread_before_us_is_no_switch_on(self):
        """REV-V2 З-3: the first read of forwarding failed — no record without it (the next read would take our 1
        for the value before us), forwarding stays 0; the next round reads it and goes on; the switch-off — 0 again."""
        failed = []

        def once(argv, inp):
            failed.append(argv)
            return 1, "", "sysctl: permission denied\n"
        self.w.runner._handlers.insert(0, (["sysctl", "-n", FWD], once))
        st = self.on_state()
        with self.assertRaises(Exception):
            v6route.ensure(self.w.runner, st, raising=True)
        net.ensure_routing(self.w.runner, st)                   # IPv4 is not held by it
        self.assertEqual(len(failed), 2)
        self.assertEqual(self.ours6(), [])
        self.assertFalse(v6sys.recorded())
        self.assertEqual(self.w.sysctl.values[FWD], "0")
        self.w.runner._handlers.pop(0)
        net.ensure_routing(self.w.runner, st)
        self.assertEqual((record()["forwarding"], self.w.sysctl.values[FWD]), ("0", "1"))
        st["gateway"]["v6"]["on"] = False
        net.ensure_routing(self.w.runner, st)
        self.assertEqual((self.w.sysctl.values[FWD], self.w.sysctl.values[RA]), ("0", "1"))

    def test_a_damaged_record_keeps_only_canonical_ula48(self):
        """Prefixes of the record by hand: host bits, another length, not ULA — not ours, nothing is deleted by them."""
        os.makedirs(os.path.dirname(v6sys.record_path()), exist_ok=True)
        with open(v6sys.record_path(), "w", encoding="utf-8") as f:
            json.dump({"accept_ra": {}, "networkd": {}, "made": [], "prefixes": [
                "fd12:3456:789a::1/48", "fd00:1::/40", "2001:db8:1::/48", "fd12:3456:789a::/48", 7]}, f)
        self.assertEqual(v6sys.load()["prefixes"], ["fd12:3456:789a::/48"])


class WatchdogTest(RouteCase):
    """И-6: the minute watchdog (``net check --repair``, one line in netcheck.py) puts back what is lost."""

    def enabled(self):
        st = self.on_state()
        from kaskad import nft, state
        state.save(st)
        nft.apply(st, self.w.runner)
        net.ensure_routing(self.w.runner, st)
        return state.load()

    def kinds(self, res):
        return sorted(p["kind"] for p in res["problems"] if p["kind"].startswith("gw_ip6_"))

    def test_rules_flushed_come_back_within_a_minute(self):
        st = self.enabled()
        self.ip6.rules = [r for r in self.ip6.rules if r[0] in (0, 32766)]     # ``ip -6 rule flush`` and the like
        self.assertEqual(self.kinds(netcheck.check(self.w.runner)), ["gw_ip6_route"])
        res = netcheck.check(self.w.runner, repair=True)
        self.assertEqual([p["repaired"] for p in res["problems"] if p["kind"] == "gw_ip6_route"], [True])
        self.assertEqual(len(self.ours6()), 3)
        self.assertEqual(v6route.problems(self.w.runner, st), [])

    def test_forwarding_and_accept_ra_put_back(self):
        self.enabled()
        self.w.sysctl.values[FWD] = "0"
        self.w.sysctl.values[RA] = "1"
        res = netcheck.check(self.w.runner, repair=True)
        self.assertIn("gw_ip6_sys", self.kinds(res))
        self.assertEqual((self.w.sysctl.values[FWD], self.w.sysctl.values[RA]), ("1", "2"))
        self.assertIn(RA_ROUTE, self.ip6.routes["main"])

    def test_accept_ra_alone_is_seen_and_put_back(self):
        """Р-12 the way it bites: ifupdown re-upped eth0 with accept_ra 1, forwarding stayed 1 (REV-V2 З-1)."""
        self.enabled()
        self.w.sysctl.values[RA] = "1"
        res = netcheck.check(self.w.runner, repair=True)
        self.assertEqual([(p["kind"], p["repaired"]) for p in res["problems"] if p["kind"].startswith("gw_ip6_")],
                         [("gw_ip6_sys", True)])
        self.assertEqual((self.w.sysctl.values[FWD], self.w.sysctl.values[RA]), ("1", "2"))

    def test_accept_ra_back_though_ip6tables_refuses(self):
        """REV-V2 С-1: the twins refused in the same minute — RA is put back all the same (it waits for nothing)."""
        self.enabled()
        self.ipt6.chains = FakeIptables().chains                # ``ip6tables -F``: the twins are gone
        self.ipt6.fail_insert = "ip6tables: can't initialize ip6tables table `filter'\n"
        self.w.sysctl.values[RA] = "1"
        res = netcheck.check(self.w.runner, repair=True)
        self.assertEqual(self.w.sysctl.values[RA], "2")
        self.assertIn(("gw_ip6_compat", False), [(p["kind"], p["repaired"]) for p in res["problems"]])
        self.assertEqual(len(self.ours6()), 3)

    def test_forwarding_back_though_ip6tables_refuses(self):
        """The twins are not what holds the system: without them UFW cuts IPv6 of the devices (no leak), so forwarding
        lost meanwhile comes back with RA first; the refusal is told after it."""
        self.enabled()
        self.ipt6.chains = FakeIptables().chains
        self.ipt6.fail_insert = "ip6tables: can't initialize ip6tables table `filter'\n"
        self.w.sysctl.values[FWD] = "0"
        self.w.sysctl.values[RA] = "1"
        res = netcheck.check(self.w.runner, repair=True)
        self.assertEqual((self.w.sysctl.values[FWD], self.w.sysctl.values[RA]), ("1", "2"))
        self.assertIn(RA_ROUTE, self.ip6.routes["main"])
        self.assertIn(("gw_ip6_compat", False), [(p["kind"], p["repaired"]) for p in res["problems"]])

    def test_accept_ra_back_though_a_new_name_is_refused(self):
        """A new interface with RA and a name sysctl cannot carry: the record refuses it, RA of the recorded ones is
        put back all the same."""
        self.enabled()
        self.ip6.addrs["en:weird"] = [ADDR_DHCP]
        self.w.sysctl.values[RA] = "1"
        netcheck.check(self.w.runner, repair=True)
        self.assertEqual(self.w.sysctl.values[RA], "2")
        self.assertNotIn("en:weird", record()["accept_ra"])

    def test_accept_ra_back_though_ip_rule_refuses(self):
        self.enabled()
        self.ip6.rules = [r for r in self.ip6.rules if r[0] in (0, 32766)]
        self.ip6.refuse.add(("rule", "add"))
        self.w.sysctl.values[RA] = "1"
        res = netcheck.check(self.w.runner, repair=True)
        self.assertEqual(self.w.sysctl.values[RA], "2")
        self.assertIn(("gw_ip6_route", False), [(p["kind"], p["repaired"]) for p in res["problems"]])
        from kaskad import state
        self.w.sysctl.values[RA] = "1"
        net.ensure_routing(self.w.runner, state.load())         # the collector's path: the same
        self.assertEqual(self.w.sysctl.values[RA], "2")

    def test_switched_off_leftovers_go(self):
        st = self.enabled()
        from kaskad import state
        st["gateway"]["v6"]["on"] = False
        state.save(st)
        res = netcheck.check(self.w.runner, repair=True)
        self.assertEqual([(p["kind"], p["repaired"]) for p in res["problems"] if p["kind"].startswith("gw_ip6_")],
                         [("gw_ip6_left", True)])
        self.assertEqual(self.ours6(), [])
        self.assertEqual(self.w.sysctl.values[FWD], "0")
        self.assertFalse(v6sys.recorded())
        n = len(self.w.runner.calls)
        res = netcheck.check(self.w.runner, repair=True)
        self.assertFalse([p for p in res["problems"] if p["kind"].startswith("gw_ip6_")])
        self.assertFalse([c for c, _ in self.w.runner.calls[n:] if "-6" in c or "ip6tables" in c[0]])

    def test_leftovers_that_will_not_go_are_told_once(self):
        """``sysctl -w`` refused: the record stays, the watchdog tries every minute and says it once (REV-V2)."""
        st = self.enabled()
        from kaskad import state
        st["gateway"]["v6"]["on"] = False
        state.save(st)
        self.w.runner._handlers.insert(0, (["sysctl", "-w"], lambda argv, inp: (1, "", "permission denied\n")))
        said = []
        with mock.patch.object(util, "log_action", said.append):
            for _ in range(2):
                res = netcheck.check(self.w.runner, repair=True)
                self.assertEqual([(p["kind"], p["repaired"]) for p in res["problems"] if p["kind"] == "gw_ip6_left"],
                                 [("gw_ip6_left", False)])
        self.assertTrue(v6sys.recorded())
        self.assertEqual(len([t for t in said if "permission denied" in t]), 1, said)

    def test_a_conflict_is_told_not_fought(self):
        self.enabled()
        self.ip6.routes["200"].append("default via fe80::9 dev eth0 metric 10 pref medium")
        res = netcheck.check(self.w.runner, repair=True)
        conf = [p for p in res["problems"] if p["kind"] == "gw_ip6_conflict"]
        self.assertEqual(len(conf), 1)
        self.assertFalse(conf[0]["repaired"])
        self.assertIn("default via fe80::9 dev eth0 metric 10 pref medium", self.ip6.routes["200"])

    def test_texts_in_both_languages(self):
        from kaskad.i18n import tr
        for lang in ("ru", "en"):
            for key in ("gw_v6route.missing", "gw_v6route.left", "gw_v6sys.accept_ra", "gw_v6route.no_kill",
                        "gw_v6sys.ifname", "gw_v6route.busy"):
                t = tr(key, lang, rule="r", iface="eth0", table=199, routes="x", ifaces="a", got="0")
                self.assertNotEqual(t, key)
                if lang == "en":
                    self.assertFalse([ch for ch in t if "а" <= ch.lower() <= "я"], t)


class PlanTest(RouteCase):
    def test_no_command_while_off_and_no_record(self):
        st = self.scenario(save=False)
        self.assertFalse(v6net.on(st))
        self.assertEqual(v6route.ensure(self.w.runner, st), [])
        self.assertEqual(v6route.remove(self.w.runner), [])
        self.assertEqual(v6sys.restore(self.w.runner), [])
        self.assertEqual(v6route.check(st, self.w.runner, repair=True), [])
        self.assertEqual(self.w.runner.calls, [])


class CatalogTest(RouteCase):
    def test_every_text_of_the_two_modules(self):
        """The keys v6route.py and v6sys.py use — in their catalogs, RU and EN, nothing else; no Russian in EN."""
        import re
        base = os.path.join(os.path.dirname(v6net.__file__), "..", "i18n", "catalog")
        for mod, area in ((v6route, "gw_v6route"), (v6sys, "gw_v6sys")):
            cat = {}
            for lang in ("ru", "en"):
                cat[lang] = json.loads(text(os.path.join(base, lang, area + ".json")))
            used = set(re.findall(r'"(%s\.[a-z_.0-9]+)"' % area, text(mod.__file__)))
            self.assertEqual(sorted(cat["ru"]), sorted(used), area)
            self.assertEqual(sorted(cat["en"]), sorted(used), area)
            for k in used:
                self.assertTrue(cat["ru"][k].strip() and cat["en"][k].strip(), k)
                self.assertFalse(re.search("[а-яё]", cat["en"][k], re.I), k)
                self.assertEqual(re.findall(r"\{(\w+)\}", cat["ru"][k]), re.findall(r"\{(\w+)\}", cat["en"][k]), k)
