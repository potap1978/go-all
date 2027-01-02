"""V6T, step V5 — test 12 of k3/handoff/SPEC-V6T-2026-11-02.md §11 (§9, §10): the switch of «IPv6 для устройств» as a
whole (``v6net.switch``) on the fake node of V2 (``RouteCase``: ip -6, ip6tables, the sysctl of IPv6) with the real
core of the gateway — the steps in their order, the undo of every step, «Что изменится», the refusals; ``GET``/``PUT
/api/gw/v6`` (``gw/v6_panel.py``); ``kaskadctl gw v6 show|off`` (``gw/cli_v6.py``); MCP; the texts RU/EN.

«As before» (``snap``) — what the node shows of IPv6 of the devices: the sysctl of IPv6, ``ip -6 rule``, the tables 199
and 200 of IPv6, ip6tables, the tables ``ip kaskad`` and ``ip6 kaskad6`` of nft, the files of /etc/kaskad/gw, the
units and the sysctl.d / networkd files of V6T."""

import argparse
import contextlib
import copy
import io
import json
import os
import re
from unittest import mock

from kaskad import nft, paths, state
from kaskad.errors import ConflictError, KaskadError
from kaskad.gw import dns, exits, net, ops, v6net, v6route, xray
from kaskad.gw import sys as gsys
from kaskad.gw.policy_ops import Refused
from kaskad.i18n import use_lang
from tests.gw.test_v6cap import put
from tests.gw.v6route_case import RouteCase

STEP_FNS = (("sys", v6route, "ensure"), ("nft", nft, "apply"), ("inbounds", ops, "_apply_adapters"),
            ("xray", xray, "apply_now"), ("dns", dns, "apply"))


def _no_handles(x):
    """The tables of the fake nft without the handles of the rules (a table applied again numbers them anew)."""
    if isinstance(x, dict):
        return dict((k, _no_handles(v)) for k, v in x.items() if k != "handle")
    if isinstance(x, (list, tuple)):
        return [_no_handles(v) for v in x]
    return x


class Case(RouteCase):
    def setUp(self):
        super().setUp()
        self.networkd()
        self.scenario()
        ops.apply_all(self.w.runner)                                             # the gateway as it runs (gw apply)
        self.st0 = state.load()
        self.before = self.snap()

    def snap(self):
        out = {"sysctl": dict((k, v) for k, v in self.w.sysctl.values.items() if "ipv6" in k),
               "rules6": list(self.ip6.ordered()),
               "routes6": dict((t, list(self.ip6.routes.get(t) or [])) for t in ("199", "200", "main")),
               "ipt6": self.ipt6.rules("filter", "FORWARD") + self.ipt6.rules("filter", "INPUT"),
               "nft": json.dumps(_no_handles([self.w.nft.table("kaskad", "ip"), self.w.nft.table("kaskad6", "ip6")]),
                                 sort_keys=True, default=sorted),
               "units": sorted(u for u in v6net.DNS6_UNITS if os.path.exists(gsys.unit_path(u))),
               "files": {}}
        for d in (paths.gw_dir(), paths.P("/etc/sysctl.d"), paths.P("/etc/systemd/network")):
            for root, _, names in os.walk(d):
                for n in names:
                    p = os.path.join(root, n)
                    if p in (paths.state(), paths.xray_decision()) or n.endswith((".lock", ".tmp")) or "secrets" in n:
                        continue                                    # xray.decision: the number of the render
                    with open(p, "rb") as f:
                        out["files"][os.path.relpath(p, paths.root())] = f.read()
        return out

    def assert_as_before(self, got=None):
        got = self.snap() if got is None else got
        for k in self.before:
            self.assertEqual(got[k], self.before[k], k)

    def switch(self, **kw):
        kw.setdefault("want_ver", v6net.ver(state.load()))
        return v6net.switch(self.w.runner, **kw)

    def spy(self, failing=None, cut=False):
        """The calls of the steps in their order; ``failing`` — that step raises (``cut`` — after it ran)."""
        seen = []
        patches = []
        for name, mod, attr in STEP_FNS:
            real = getattr(mod, attr)

            def fn(*a, _n=name, _real=real, **kw):
                seen.append(_n)
                first = failing == _n and seen.count(_n) == 1        # only the switch-on fails, the undo runs
                if first and not cut:
                    raise KaskadError("сбой шага %s" % _n)
                out = _real(*a, **kw)
                if first:
                    raise KaskadError("сбой шага %s" % _n)
                return out
            patches.append(mock.patch.object(mod, attr, fn))
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        return seen


class SwitchTest(Case):
    def test_dry_says_what_changes_and_does_nothing(self):
        calls = len(self.w.runner.calls)
        r = self.switch(on_=True, dry=True, want_ver=None)
        self.assertEqual((r["dry"], r["ver"], r["confirm"]), (True, v6net.ver(self.st0), []))
        ch = r["changes"]
        self.assertEqual((ch["on"], ch["dns"], ch["xray"], ch["probe"], ch["restart"]),
                         ([False, True], "start", "hot", True, []))
        self.assertEqual(ch["live"], ["awg2", "wg"])
        self.assertEqual(ch["soft"], {"awg2": 1, "wg": 3})                       # nobody has a file with IPv6 yet
        self.assertEqual(ch["closed"].get("exit_unknown"), 1)                    # the exit not probed yet — closed
        self.assertNotIn(v6net.KEY, state.load()["gateway"])
        writes = [c for c, _ in self.w.runner.calls[calls:] if c[:2] in (["sysctl", "-w"], ["nft", "-f"])
                  or c[:3] == ["ip", "-6", "rule"] and c[3:4] == ["add"]]
        self.assertEqual(writes, [])
        self.assert_as_before()

    def test_on_in_the_order_then_off_in_the_reverse_and_as_before(self):
        seen = self.spy()
        r = self.switch(on_=True)
        self.assertEqual(seen, ["sys", "nft", "inbounds", "xray", "dns", "nft"])   # the DNAT after is-active
        self.assertEqual((r["on"], r["changed"]), (True, True))
        st = state.load()
        c = v6net.conf(st)
        self.assertEqual((c["on"], c["dns6"], c["mid"]), (True, True, v6net.mid_here()))
        self.assertTrue(v6net.on(st))
        self.assertEqual(self.w.sysctl.values["net.ipv6.conf.all.forwarding"], "1")
        self.assertTrue(dns.active6(self.w.runner))
        self.assertTrue([r for r in net.dns_dnat_rules(st) if "@gw_aaaa" in r])
        self.assertEqual(r["ver"], v6net.ver(st))
        del seen[:]
        r = self.switch(on_=False)
        self.assertEqual(seen, ["nft", "dns", "xray", "inbounds", "nft", "sys"])  # the DNAT of gw_aaaa first
        self.assertEqual((r["on"], r["warnings"]), (False, []))
        c = v6net.conf(state.load())
        self.assertEqual((c["on"], c["dns6"], c["prefix"]), (False, False, v6net.conf(st)["prefix"]))   # kept
        self.assert_as_before()

    def test_the_dnat_of_gw_aaaa_goes_before_the_dnsmasq_it_leads_to(self):
        self.switch(on_=True)
        order = []
        real_apply, real_remove = nft.apply, dns._remove6

        def nft_apply(st, runner, *a, **kw):
            order.append(("nft", v6net.on(st), v6net.conf(st)["dns6"]))
            return real_apply(st, runner, *a, **kw)

        def remove6(runner):
            order.append(("dns6 away",))
            return real_remove(runner)
        with mock.patch.object(nft, "apply", nft_apply), mock.patch.object(dns, "_remove6", remove6):
            self.switch(on_=False)
        self.assertEqual(order[:2], [("nft", True, False), ("dns6 away",)])

    def test_dns6_not_running_is_a_failed_step(self):
        with mock.patch.object(dns, "active6", lambda runner: False):
            with self.assertRaises(v6net.StepFailed) as cm:
                self.switch(on_=True)
        self.assertEqual(cm.exception.step, "dns")
        self.assertIn("kaskad-gw-dns6", str(cm.exception))
        self.assert_as_before()

    def test_off_never_undone_its_state_first(self):
        self.switch(on_=True)
        with mock.patch.object(xray, "apply_now", side_effect=KaskadError("xray занят")):
            r = self.switch(on_=False)
        self.assertFalse(v6net.on(state.load()))
        self.assertEqual(len(r["warnings"]), 1)
        self.assertIn("«xray»", r["warnings"][0])
        self.assertEqual(self.w.sysctl.values["net.ipv6.conf.all.forwarding"], "0")   # the steps after it ran

    def test_ver_fields_and_a_write_that_changes_nothing(self):
        with self.assertRaises(Refused) as cm:
            self.switch(on_=True, want_ver="000000000000")
        self.assertEqual((cm.exception.key, cm.exception.status), ("object_changed", 409))
        for kw, field in (({"on_": "yes"}, "on"), ({"off": ["wg", "vless"]}, "off"), ({"off": "wg"}, "off"),
                          ({"prefix": 48}, "prefix")):
            with self.subTest(kw=kw):
                with self.assertRaises(Refused) as cm:
                    self.switch(**kw)
                self.assertEqual((cm.exception.key, cm.exception.data["field"]), ("field", field))
        self.switch(on_=True)
        calls = len(self.w.runner.calls)
        r = self.switch(on_=True)
        self.assertEqual((r["changed"], r["text"]), (False, "Ничего не изменилось"))
        self.assertFalse([c for c, _ in self.w.runner.calls[calls:] if c[:2] == ["nft", "-f"]])

    def test_another_protocol_failing_is_a_warning_not_a_failed_step(self):
        real = ops._apply_adapters

        def adapters(st, sec, runner, res):
            real(st, sec, runner, res)
            res["inbounds"]["l2tp"] = "error"
            res["warnings"].append("L2TP/IPsec: accel-ppp не запустился")
        with mock.patch.object(ops, "_apply_adapters", adapters):
            r = self.switch(on_=True)
        self.assertTrue(r["on"])
        self.assertIn("L2TP/IPsec: accel-ppp не запустился", r["warnings"])

    def test_off_of_nothing_writes_nothing(self):
        calls = len(self.w.runner.calls)
        r = self.switch(on_=False)
        self.assertEqual((r["changed"], r["on"]), (False, False))
        self.assertNotIn(v6net.KEY, state.load()["gateway"])
        self.assertEqual(self.w.runner.calls[calls:], [])

    def test_a_write_without_on_never_switches_on(self):
        """REV-3317-V6T-V6 С-1: a record of another server (``restored``) or a broken one (``bad``) and a new prefix (or
        exceptions) without ``on`` — IPv6 stays off and the record is written off; only an explicit ``on`` switches it
        on again (the panel sends ``on`` too: tests/panel/test_panel_v6.py)."""
        self.switch(on_=True)
        st = state.load()
        st["gateway"]["v6"]["mid"] = "0123456789abcdef"                          # a copy restored elsewhere
        state.save(st)
        self.assertEqual(v6net.why_off(state.load()), "restored")
        r = v6net.switch(self.w.runner, prefix="fd12:3456:7800::/48", dry=True)
        self.assertEqual(r["changes"]["on"], [False, False])
        r = self.switch(prefix="fd12:3456:7800::/48", yes=True)
        self.assertEqual((r["on"], v6net.rec(state.load())["on"], v6net.prefix_of(state.load())),
                         (False, False, "fd12:3456:7800::/48"))
        st = state.load()                                                        # a broken record of this server
        st["gateway"]["v6"] = {"on": True, "mid": v6net.mid_here(), "off": "wg", "prefix": "fd12:3456:7800::/48"}
        state.save(st)
        self.assertEqual(v6net.why_off(state.load()), "bad")
        r = self.switch(off=["wg"], yes=True)
        self.assertEqual((r["on"], v6net.rec(state.load())["on"]), (False, False))
        st = state.load()
        st["gateway"]["v6"].update(on=True, mid="0123456789abcdef")
        state.save(st)
        r = self.switch(on_=True, prefix="fd12:3456:7900::/48", yes=True)       # the other side: on again — on
        self.assertEqual((r["on"], v6net.why_off(state.load())), (True, None))

    def test_a_restart_needs_yes(self):
        real = v6net.changes

        def changes(st, new, runner=None, now=None):
            return dict(real(st, new, runner, now), restart=["openvpn"])
        with mock.patch.object(v6net, "changes", changes):
            r = self.switch(on_=True, dry=True, want_ver=None)
            self.assertEqual(r["confirm"], ["перезапустится OpenVPN — его устройства переподключатся"])
            with self.assertRaises(ConflictError) as cm:
                self.switch(on_=True)
            self.assertEqual((cm.exception.data["need"], cm.exception.data["consequences"]),
                             ("confirm", r["confirm"]))
            self.assertNotIn(v6net.KEY, state.load()["gateway"])
            self.assert_as_before()
            r = self.switch(on_=True, yes=True)
        self.assertTrue(r["on"])
        self.assertEqual(r["warnings"], ["перезапустится OpenVPN — его устройства переподключатся"])


class UndoTest(Case):
    """A step that fails — refused at once or cut after it ran: the steps done (it too) undone, the state of before on
    the disk, the node as before, the answer — the step and «IPv6 выключен»."""


def _undo(name, cut):
    def test(self):
        with mock.patch.object(v6net, "_after_on") as after:
            seen = self.spy(failing=name, cut=cut)
            with self.assertRaises(v6net.StepFailed) as cm:
                self.switch(on_=True)
        e = cm.exception
        self.assertEqual((e.step, e.undo, e.data["step"], e.status, e.key), (name, [], name, 409, "v6_step"))
        self.assertIn("IPv6 выключен", str(e))
        self.assertEqual(state.load(), self.st0)
        self.assertFalse(after.called)
        i = [n for n, _, _ in STEP_FNS].index(name)
        self.assertEqual(seen[:i + 1], [n for n, _, _ in STEP_FNS[:i + 1]])
        self.assertEqual(seen[i + 1:], [n for n in ("dns", "xray", "inbounds", "nft", "sys")
                                        if n in [m for m, _, _ in STEP_FNS[:i + 1]]])     # the undo, reversed
        self.assert_as_before()
    return test


for _name, _, _ in STEP_FNS:
    for _cut in (False, True):
        setattr(UndoTest, "test_%s_%s" % (_name, "cut_after_it_ran" if _cut else "refused"), _undo(_name, _cut))


def _nth(mod, attr, fail, cut=False, events=None, tag=None):
    """``mod.attr`` that raises on the calls of ``fail`` (numbers from 1; ``cut`` — after the real call ran);
    ``events`` gets (``tag``, on, dns6) of the state of every call (``tag`` given)."""
    real, n = getattr(mod, attr), [0]

    def fn(st, *a, **kw):
        n[0] += 1
        if events is not None and tag:
            events.append((tag, v6net.on(st), v6net.conf(st)["dns6"]))
        if n[0] in fail and not cut:
            raise KaskadError("сбой %s №%d" % (attr, n[0]))
        out = real(st, *a, **kw)
        if n[0] in fail:
            raise KaskadError("сбой %s №%d" % (attr, n[0]))
        return out
    return mock.patch.object(mod, attr, fn)


class UndoMoreTest(Case):
    """REV-3317-V6T-V5 З-2: the undo itself — a failure of it, the order of the DNAT of gw_aaaa, «off» on the disk first;
    З-1: a change refused while IPv6 is on says so (IPv6 works as before, with the prefix of before); П-3, П-5."""

    def on_first(self):
        self.switch(on_=True)
        st = state.load()
        return st, v6net.prefix_of(st), self.snap()

    def test_an_undo_that_fails_goes_on_and_says_not_everything(self):
        with mock.patch.object(v6net, "_after_on"), _nth(xray, "apply_now", {1}), _nth(ops, "_apply_adapters", {2}):
            with self.assertRaises(v6net.StepFailed) as cm:
                self.switch(on_=True)
        e = cm.exception
        self.assertEqual((e.step, e.undo, e.data["on"]), ("xray", ["протоколы: сбой _apply_adapters №2"], False))
        self.assertNotIn("Всё возвращено", str(e))
        self.assertIn("IPv6 выключен", str(e))
        self.assertIn("Вернуть удалось не всё: протоколы: сбой _apply_adapters №2", str(e))
        self.assertEqual(state.load(), self.st0)
        got = self.snap()                                    # the steps after the failed one (nft, sys) still ran
        for k in ("sysctl", "rules6", "routes6", "ipt6", "units"):
            self.assertEqual(got[k], self.before[k], k)

    def test_the_undo_of_a_cut_dns_takes_the_dnat_of_gw_aaaa_away_before_the_dnsmasq(self):
        events = []
        real_remove = dns._remove6

        def remove6(runner):
            events.append(("dns6 away",))
            return real_remove(runner)
        with mock.patch.object(v6net, "_after_on"), mock.patch.object(dns, "_remove6", remove6), \
                _nth(nft, "apply", {2}, cut=True, events=events, tag="nft"):
            with self.assertRaises(v6net.StepFailed) as cm:
                self.switch(on_=True)
        self.assertEqual(cm.exception.step, "dns")
        self.assertEqual(events[:2], [("nft", True, False), ("nft", True, True)])     # the step, cut after dns6
        self.assertEqual(events[2:4], [("nft", True, False), ("dns6 away",)])          # the undo: the DNAT first
        self.assert_as_before()

    def test_off_is_on_the_disk_before_the_first_step(self):
        self.switch(on_=True)
        seen = []
        real = dns.apply

        def apply(st, runner, *a, **kw):
            seen.append(v6net.on(state.load()))
            return real(st, runner, *a, **kw)
        with mock.patch.object(dns, "apply", apply):
            self.switch(on_=False)
        self.assertEqual(seen[:1], [False])                  # killed half way, the watchdog never brings IPv6 back

    def test_a_new_prefix_refused_while_on_says_ipv6_works_as_before(self):
        st, old, snap = self.on_first()
        with _nth(dns, "apply", {1}):
            with self.assertRaises(v6net.StepFailed) as cm:
                self.switch(prefix="new")
        e = cm.exception
        self.assertEqual((e.step, e.undo, e.data["on"], e.was), ("dns", [], True, old))
        self.assertNotIn("выключен", str(e))
        self.assertNotIn("не включён", str(e))
        self.assertIn("IPv6 работает как раньше · %s" % old, str(e))
        self.assertEqual(state.load(), st)
        self.assertTrue(v6net.on(state.load()))
        got = self.snap()
        for k in ("sysctl", "rules6", "routes6", "ipt6", "units"):
            self.assertEqual(got[k], snap[k], k)

    def test_a_new_prefix_refused_and_an_undo_not_done_never_says_everything_is_back(self):
        st, old, _ = self.on_first()
        with _nth(xray, "apply_now", {1}), _nth(ops, "_apply_adapters", {2}):
            with self.assertRaises(v6net.StepFailed) as cm:
                self.switch(prefix="new")
        e = cm.exception
        self.assertEqual((e.step, e.data["on"]), ("xray", True))
        self.assertNotIn("Всё возвращено", str(e))
        self.assertNotIn("выключен", str(e))
        self.assertIn("IPv6 остаётся включён · %s" % old, str(e))
        self.assertIn("Вернуть удалось не всё", str(e))
        with use_lang("en"):
            self.assertIn("IPv6 stays on · %s" % old, str(v6net.StepFailed("xray", "x", ["y"], was=old)))
            self.assertIn("IPv6 works as before · %s" % old, str(v6net.StepFailed("dns", "x", [], was=old)))

    def test_the_journal_and_the_answer_hide_a_secret_of_a_step_that_is_not_kaskad(self):
        tok = "ghp_" + "A1b2C3d4E5" * 4
        with mock.patch.object(v6net, "_after_on"), mock.patch.object(xray, "apply_now", side_effect=RuntimeError(tok)):
            with self.assertRaises(v6net.StepFailed) as cm:
                self.switch(on_=True)
        with open(paths.log(), encoding="utf-8") as f:
            journal = f.read()
        self.assertIn("GW v6: xray:", journal)
        self.assertNotIn(tok, journal)
        self.assertNotIn(tok, str(cm.exception))                # the answer of the panel and of the CLI
        self.assertNotIn(tok, json.dumps(cm.exception.data))

    def test_on_with_dns6_off_is_not_the_same_and_switching_on_again_mends_it(self):
        self.switch(on_=True)
        st = state.load()
        v6net.rec(st)["dns6"] = False                        # the record half written, or edited by hand
        state.save(st)
        r = self.switch(on_=True)
        self.assertTrue(r["changed"])
        self.assertTrue(v6net.conf(state.load())["dns6"])


class RefuseTest(Case):
    def refused(self, key, **kw):
        with self.assertRaises(Refused) as cm:
            self.switch(on_=True, **kw)
        self.assertEqual(cm.exception.key, key)
        self.assertNotIn(v6net.KEY, state.load()["gateway"])
        self.assert_as_before()
        return cm.exception

    def test_the_gateway_off(self):
        st = state.load()
        st["gateway"]["enabled"] = False
        state.save(st)
        self.st0 = state.load()
        self.assertIn("шлюз выключен", str(self.refused("gw_off")))

    def test_the_system(self):
        put("/proc/sys/net/ipv6/conf/lo/disable_ipv6", "1\n")                    # REV-3317-V6T-V4 З-5
        e = self.refused("lo_off")
        self.assertIn("lo", str(e))
        put("/proc/sys/net/ipv6/conf/lo/disable_ipv6", "0\n")
        put("/proc/sys/net/ipv6/conf/all/disable_ipv6", "1\n")
        self.refused("sys_off")
        put("/proc/sys/net/ipv6/conf/all/disable_ipv6", "0\n")
        os.unlink(paths.P("/etc/machine-id"))
        self.refused("no_mid")

    def test_a_port_of_a_twin_held_on_the_loopback(self):
        """REV-3317-V6T-V4 З-1: another program on [::1]:<the TPROXY port of an exit> — xray would not start with the
        twins (IPv4 of everyone with it): a refusal saying who, nothing changed; IPv6 off — no conflict."""
        port = exits.VLESS_PORT_BASE + 1
        self.w.ss = 'tcp   LISTEN 0      4096      [::1]:%d      [::]:*    users:(("nginx",pid=77,fd=6))\n' % port
        self.assertEqual(xray.port_conflicts(self.w.runner, self.st0), [])
        e = self.refused("port")
        self.assertIn("[::1]" if "[::1]" in str(e) else "::1:%d" % port, str(e))
        self.assertIn("nginx (pid 77)", str(e))
        self.w.ss = 'tcp   LISTEN 0      4096      [::1]:12345      [::]:*    users:(("redsocks",pid=7,fd=6))\n'
        self.assertEqual(xray.port_conflicts(self.w.runner, v6net._with(self.st0, {"on": True, "mid":
                                                                                    v6net.mid_here()})), [])

    def test_the_tables_and_nft(self):
        self.ip6.routes["199"] = ["unreachable 2001:db8::/32 dev lo metric 1024"]
        self.before = self.snap()
        self.assertIn("199", str(self.refused("busy")))
        self.ip6.routes["199"] = []
        self.before = self.snap()
        with mock.patch.object(v6net, "probe6", lambda runner: (False, "Error: syntax error, unexpected tproxy")):
            self.assertIn("tproxy", str(self.refused("nft")))

    def test_the_prefix(self):
        r = self.switch(on_=True, prefix="new", dry=True, want_ver=None)
        new = r["changes"]["prefix"][1]
        self.assertNotEqual(new, r["changes"]["prefix"][0])
        self.assertEqual(v6net.parse_prefix(new), new)
        self.assertTrue(new.startswith("fd"))
        for bad in ("fd00::/64", "2001:db8::/48", "fd00:1::1/48", "nonsense"):
            with self.subTest(bad):
                self.assertEqual(self.refused("prefix_bad", prefix=bad).status, 400)
        self.ip6.addrs["eth0"].append("fd12:3456:789a:1::5/64 scope global \\       valid_lft forever preferred_lft "
                                      "forever")
        e = self.refused("prefix_taken", prefix="fd12:3456:789a::/48")
        self.assertIn("eth0", str(e))
        own = "fd12:3456:7800::/48"
        r = self.switch(on_=True, prefix=own)
        self.assertEqual((r["prefix"], v6net.prefix(state.load())), (own, own))


class ChangesTest(Case):
    def test_soft_marks_only_without_ipv6_of_the_prefix_in_the_file(self):
        from kaskad.gw import issued
        st = state.load()
        new = v6net._with(st, {"on": True, "mid": v6net.mid_here()})
        pfx = v6net.prefix(new)
        dev = sorted(d["id"] for d in __import__("kaskad.gw.model", fromlist=["x"]).devices_for(new, "wg"))[0]
        with mock.patch.object(issued, "load", lambda: {dev: {"wg": {"v6": pfx}}}):
            self.assertEqual(v6net.changes(st, new, self.w.runner)["soft"], {"awg2": 1, "wg": 2})
            other = v6net._with(st, {"on": True, "mid": v6net.mid_here(), "prefix": "fd12:3456:7800::/48"})
            self.assertEqual(v6net.changes(st, other, self.w.runner)["soft"], {"awg2": 1, "wg": 3})
        self.assertEqual(v6net.changes(new, new, self.w.runner)["soft"], {})       # nothing moves — no mark
        off = v6net._with(st, {"on": False})
        ch = v6net.changes(new, off, self.w.runner)
        self.assertEqual((ch["dns"], ch["xray"], ch["soft"], ch["live"]), ("stop", "hot", {}, ["awg2", "wg"]))


class ViewTest(Case):
    def test_off_and_on(self):
        v = v6net.view(state.load(), self.w.runner)
        self.assertEqual((v["on"], v["want"], v["avail"], v["devices"], v["closed"], v["ovpn6"]),
                         (False, False, {"ok": True}, {"open": 0, "closed": 0}, {}, []))
        self.assertEqual(v["direct"], {"ok": True, "addr6": "2a01:4f8:c0c:1234::2"})
        self.assertEqual([e["v6"] for e in v["exits"]], [None])
        self.assertNotIn("why", v)
        self.switch(on_=True)
        self.probes(self.fresh(self.vid))
        v = v6net.view(state.load(), self.w.runner)
        self.assertEqual((v["on"], v["exits"][0]["v6"]), (True, True))
        self.assertEqual(v["devices"]["open"] + v["devices"]["closed"], 3)
        self.assertEqual(sorted(v["kinds"]), ["awg2", "wg"])
        self.assertEqual(v["kinds"]["wg"]["net6"], [str(v6net.sub6("wg", pfx=v["prefix"]))])
        st = state.load()
        st["gateway"]["v6"]["mid"] = "0123456789abcdef"                          # a copy restored elsewhere
        v = v6net.view(st, self.w.runner)
        self.assertEqual((v["on"], v["want"], v["why"]), (False, True, "restored"))

    def test_kinds_carry_the_ipv4_networks_of_the_same_pools(self):
        """V6: «Сеть IPv4» над «Сеть IPv6 · следует за IPv4» в настройках протокола — из ответа, панель сама не выводит."""
        from kaskad.gw import addr
        v = v6net.view(state.load(), self.w.runner)
        st = state.load()
        self.assertEqual(v["kinds"]["wg"]["net4"], [addr.subnet("wg", st)])
        self.assertEqual(v["kinds"]["awg2"]["net4"], [addr.subnet("awg2", st)])
        self.assertEqual(v["kinds"]["wg"]["net4"], ["10.77.1.0/24"])


class PanelTest(Case):
    def call(self, method, body=None, query=None):
        from kaskad.panel import api, routes
        from kaskad.gw import v6_panel

        class Req:
            listener, local_ip, after = "local", None, []

            def json(self):
                return copy.deepcopy(body)
        Req.query = dict(query or {})
        fn = v6_panel.gw_v6_get if method == "GET" else v6_panel.gw_v6_put
        with mock.patch.object(api, "runner", lambda: self.w.runner), mock.patch.object(api, "_changed", lambda: None):
            try:
                return 200, json.loads(fn(Req()).body)
            except routes.HttpError as e:
                return e.status, {"code": getattr(e, "code", None), "data": getattr(e, "data", None),
                                  "text": str(e)}

    def test_the_routes_are_admin_with_csrf(self):
        from kaskad.panel import routes
        import kaskad.gw.v6_panel  # noqa: F401
        got = dict((r.method, (r.auth, r.csrf)) for r in routes.ROUTES if r.pattern == r"/api/gw/v6")
        self.assertEqual(got, {"GET": ("admin", False), "PUT": ("admin", True)})
        from kaskad.panel import MODULES
        self.assertIn("kaskad.gw.v6_panel", MODULES)

    def test_get_put_dry_ver_confirm_fields(self):
        code, v = self.call("GET")
        self.assertEqual((code, v["ok"], v["on"]), (200, True, False))
        code, r = self.call("PUT", {"on": True}, {"dry": "1"})
        self.assertEqual((code, r["dry"], r["changes"]["on"]), (200, True, [False, True]))
        self.assertEqual(self.call("PUT", {"on": True})[0], 400)                      # no ver
        self.assertEqual(self.call("PUT", {"on": True, "ver": "000000000000"})[0], 409)
        code, r = self.call("PUT", {"on": True, "ver": v["ver"], "colour": "red"})
        self.assertEqual((code, r["data"]["field"]), (400, "colour"))
        code, r = self.call("PUT", {"on": True, "ver": v["ver"], "prefix": "fd00::/64"})
        self.assertEqual((code, r["code"]), (400, "prefix_bad"))
        code, r = self.call("PUT", {"on": True, "ver": v["ver"]})
        self.assertEqual((code, r["on"], r["xray_after"]), (200, True, False))
        code, v = self.call("GET")
        self.assertEqual((v["on"], v["ver"]), (True, r["ver"]))
        with mock.patch.object(dns, "active6", lambda runner: False):
            self.call("PUT", {"on": False, "ver": v["ver"]})
            code, r = self.call("PUT", {"on": True, "ver": self.call("GET")[1]["ver"]})
        self.assertEqual((code, r["code"], r["data"]["step"]), (409, "v6_step", "dns"))


class CliTest(Case):
    def cli(self, *argv):
        from kaskad import cli
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()) as err:
            code = cli.main(list(argv))
        return code, out.getvalue(), err.getvalue()

    def test_show_and_off(self):
        code, out, _ = self.cli("gw", "v6", "show")
        self.assertEqual(code, 0)
        self.assertIn("IPv6 для устройств: выключено", out)
        self.assertIn("Включают IPv6 устройств в панели", out)
        self.switch(on_=True)
        code, out, _ = self.cli("gw", "v6", "show", "--json")
        self.assertEqual((code, json.loads(out)["on"]), (0, True))
        code, out, _ = self.cli("gw", "v6", "show")
        self.assertRegex(out, r"IPv6 для устройств: включено · fd[0-9a-f:]+::/48")
        self.assertRegex(out, r"С IPv6: \d+ устройств?[оа]?; без IPv6: \d+ устройств?[оа]?")
        code, out, err = self.cli("gw", "v6", "off")
        self.assertEqual(code, 3)
        self.assertIn("--yes", err)
        self.assertTrue(v6net.on(state.load()))
        code, out, _ = self.cli("gw", "v6", "off", "--yes")
        self.assertEqual((code, out.strip()), (0, "IPv6 устройств выключен"))
        self.assertFalse(v6net.on(state.load()))
        self.assert_as_before()
        with self.assertRaises((SystemExit, argparse.ArgumentError)):           # switching on — only the panel
            self.cli("gw", "v6", "on")

    def test_mcp(self):
        with open(os.path.join(os.path.dirname(v6net.__file__), "..", "mcp", "actions.json"), encoding="utf-8") as f:
            acts = json.load(f)["actions"]
        self.assertEqual((acts["gateway_v6_show"]["cmd"], acts["gateway_v6_show"]["readonly"]), (["gw", "v6", "show"],
                                                                                                True))
        off = acts["gateway_v6_off"]
        self.assertEqual((off["cmd"], off["args"], off["destructive"], off["confirm"]),
                         (["gw", "v6", "off"], ["--yes"], True, "@tool"))


class TextsTest(Case):
    KEYS = [k for k in json.load(open(os.path.join(os.path.dirname(v6net.__file__), "..", "i18n", "catalog", "ru",
                                                   "gw_v6.json"), encoding="utf-8"))]

    def test_ru_en_without_gaps_and_the_numbers(self):
        from kaskad.i18n import catalog, trn
        ru, en = catalog("ru"), catalog("en")
        self.assertEqual([k for k in self.KEYS if k not in en], [])
        for k in self.KEYS:
            self.assertEqual(set(re.findall(r"\{(\w+)\}", ru[k])), set(re.findall(r"\{(\w+)\}", en[k])), k)
        self.assertEqual([trn("gw_v6.n.devices", n, "ru") for n in (1, 2, 5, 21)],
                         ["1 устройство", "2 устройства", "5 устройств", "21 устройство"])
        self.assertEqual([trn("gw_v6.n.devices", n, "en") for n in (1, 2, 5, 21)],
                         ["1 device", "2 devices", "5 devices", "21 devices"])
        for step, _, _ in STEP_FNS:
            self.assertIn("gw_v6.step." + step, self.KEYS)
        for code in v6net.REASONS:
            self.assertIn(v6net.REASONS[code], self.KEYS, code)

    def test_the_readme_says_how_to_roll_back_with_the_names_of_the_code(self):
        """REV-3317-V6T-V5 З-4 (SPEC-V6T §10.2, Зм-6): «Как откатить» в README — сначала ``gw v6 off --yes``, руками —
        sysctl из v6-sys.json (не слепой 0), файлы, правила и двойники ip6tables; имена — те, что пишет код."""
        from kaskad import compat
        from kaskad.gw import v6sys
        with open(os.path.join(os.path.dirname(v6net.__file__), "..", "..", "..", "README.md"), encoding="utf-8") as f:
            text = f.read()
        part = text[text.index("### Как откатить"):]
        part = part[:part.index("\n### ", 1)]
        part = part[part.index("**IPv6 для устройств"):]
        need = ["kaskadctl gw v6 off --yes", "kaskadctl gw v6 show", "/etc/kaskad/gw/" + v6sys.RECORD, v6sys.SYSCTL_FILE,
                "%s/*.network.d/%s" % (v6sys.NETWORK_DIR, v6sys.DROPIN), v6sys.FORWARDING, "accept_ra",
                "Не ставьте вслепую `forwarding=0`", "--comment " + compat.COMMENT + " ", compat.COMMENT_IN,
                "--mark 0x%08x/0x%08x" % (state.MARK, state.MARK_MASK), "fwmark 0x%x/0xff00 lookup %d" % (
                    exits.VLESS_MARK_BASE, net.ROUTE_TABLE), "lookup %d" % net.KILL_TABLE,
                "local ::/0 dev lo table %d" % net.ROUTE_TABLE, "unreachable default table %d" % net.KILL_TABLE, ".ovpn"]
        need += [u[:-len(".service")] for u in v6net.DNS6_UNITS] + list(v6net.DNS6_UNITS)
        self.assertEqual([n for n in need if n not in part], [])
        self.assertLess(part.index("gw v6 off --yes"), part.index("sysctl -w"))
