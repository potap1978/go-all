"""V6T, test 3 (SPEC-V6T §11, §4): the nft of IPv6 of the devices — the order of the rules that makes the invariants,
SNAT only with an out, the sets of IPv6 and gw_aaaa in the transaction of gw_route, the watchdog and its repair,
switching off, the collector when nft refuses the IPv6 part (gw/v6net.py, the call lines of gw/net.py)."""

import copy
from unittest import mock

from kaskad import nft, state
from kaskad.gw import net, v6net
from tests.fakes_gw import register_dummies
from tests.gw.v6t_case import OUT6, OUT6_TMP, V6Case

T6 = ("kaskad6", "ip6")


class Case(V6Case):
    def on_and_apply(self, **kw):
        st = self.v6_on(**kw)
        self.probes(self.fresh(self.vid))
        nft.apply(st, self.w.runner)
        return st

    def rules(self, chain):
        return self.w.nft.rules(chain, *T6)

    def elems6(self, name):
        """The elements of a set of ip6 kaskad6 (marks as numbers)."""
        s = self.w.nft.table(*T6)["sets"][name]
        num = lambda v: int(v, 16) if isinstance(v, str) and v.startswith("0x") else v   # noqa: E731
        if s["kind"] == "map":
            return dict((k, num(v)) for k, v in s["elems"].items())
        return [num(k) for k in s["elems"]]

    def save(self, st):
        state.save(st)
        return state.load()

    def record(self):
        calls = []
        orig = self.w.runner.run

        def run(argv, **kw):
            calls.append((list(argv), kw.get("input")))
            return orig(argv, **kw)
        return calls, mock.patch.object(self.w.runner, "run", run)

    def a6(self, st, ip4):
        return v6net.addr6(st, ip4)


class OrderTest(Case):
    def test_gw_tun6(self):
        st = self.on_and_apply()
        tun = self.rules("gw_tun6")
        live = tun.index("ip6 saddr != @gw_live6 drop")
        tps = [i for i, r in enumerate(tun) if "tproxy to [::1]:" in r]
        self.assertEqual(len(tps), 2)                    # established (UDP) and new, of the one VLESS exit
        rets = [i for i, r in enumerate(tun) if r.endswith(" return")]
        self.assertEqual([tun[i] for i in rets if i < live], ['iifname "lo" return', "ip6 saddr != @gw_nets6 return"])
        self.assertLess(live, min(tps))
        self.assertLess(live, tun.index("ct state established,related meta mark set ct mark and 0xffff return"))
        for r in ("fib daddr type local drop", "ip6 daddr @gw_nets6 drop", "ip6 daddr @gw_priv6 drop"):
            self.assertLess(live, tun.index(r))
            self.assertLess(tun.index(r), min(tps))
        mapped = tun.index("meta mark set ip6 saddr map @gw_route6")
        self.assertEqual(tun[mapped - 1], "meta mark set 0x2ff")                      # unknown — block
        closed = tun.index("meta mark != @gw_open6 meta mark != 0x2ff meta mark set 0x2fc")
        self.assertLess(mapped, closed)
        self.assertTrue(all(i < closed for i, r in enumerate(tun) if "@gw_rd6" in r or "map @gw_rx6" in r))
        self.assertEqual(tun[closed + 1], "ct mark set meta mark or 0x4b000000")
        self.assertLess(closed, max(tps))
        self.assertEqual(tun[-1], "meta mark and 0xff00 == 0x300 drop")
        self.assertEqual(max(tps), len(tun) - 2)
        self.assertTrue(all(tun[i].endswith(" accept") for i in tps))  # ``tproxy`` is no verdict: else the drop above

    def test_gw_fwd6_and_hooks(self):
        st = self.on_and_apply()
        fwd = self.rules("gw_fwd6")
        old = net.rules6(st)
        self.assertEqual(fwd[-len(old):], old)                    # the drops of V0 stay the last
        self.assertEqual(old, ['iifname "kgw-wg" drop', 'iifname "kgw-awg2" drop'])
        self.assertEqual(fwd[0], "ip6 saddr @gw_nets6 meta mark 0x2fc reject with icmpv6 type admin-prohibited")
        acc = [i for i, r in enumerate(fwd) if r.endswith(" accept") and "saddr" in r]   # (the answers: test_v6_transit)
        self.assertEqual(len(acc), 1)
        self.assertEqual(fwd[acc[0]], "ip6 saddr @gw_nets6 ct mark and 0xffff == 0x201 accept")
        self.assertTrue(all(i < acc[0] for i, r in enumerate(fwd) if " drop" in r and "@gw_nets6" in r))
        self.assertTrue(any("tcp option maxseg size set rt mtu" in r for r in fwd[:acc[0]]))
        self.assertTrue(any('iifname "kgw-wg"' in r and "maxseg size set" in r for r in fwd[:acc[0]]))
        text = nft.render_full(st)
        self.assertIn("\tchain gw_tun6 {\n\t\ttype filter hook prerouting priority -151; policy accept;\n", text)
        self.assertIn("\tchain gw_post6 {\n\t\ttype nat hook postrouting priority 100; policy accept;\n", text)
        t = self.w.nft.table(*T6)
        self.assertEqual(t["chains"]["gw_tun6"]["hook"]["prio"], -151)

    def test_mss6_is_mtu_minus_60(self):
        from kaskad.gw import mtu as gwmtu
        st = self.v6_on()
        with mock.patch.object(gwmtu, "server_for", lambda s, kind: 1420 if kind == "wg" else 1380):
            got = gwmtu.mss6_rules(st, {"wg": ["kgw-wg"], "awg2": ["kgw-awg2"]})
        self.assertEqual(got, ['iifname "kgw-wg" tcp flags syn tcp option maxseg size > 1360 tcp option maxseg size '
                               'set 1360', 'oifname "kgw-wg" tcp flags syn tcp option maxseg size > 1360 tcp option '
                               'maxseg size set 1360', 'iifname "kgw-awg2" tcp flags syn tcp option maxseg size > 1320 '
                               'tcp option maxseg size set 1320', 'oifname "kgw-awg2" tcp flags syn tcp option maxseg '
                               'size > 1320 tcp option maxseg size set 1320'])
        self.assertEqual(gwmtu.mss6_rules(st, {}), [])


class OutTest(Case):
    def test_snat_only_with_an_out(self):
        st = self.on_and_apply()
        self.assertEqual(self.rules("gw_post6"), ["ip6 saddr @gw_nets6 ip6 daddr != @gw_nets6 ct mark and 0xffff == "
                                                  "0x201 snat to %s" % OUT6])
        self.assertIn(0x201, self.elems6("gw_open6"))
        self.addresses(src=None)
        nft.apply(st, self.w.runner)
        self.assertEqual(self.rules("gw_post6"), [])
        self.assertNotIn(0x201, self.elems6("gw_open6"))
        self.assertEqual(self.elems6("gw_open6"), [0x301])
        self.assertEqual(net.ip6_problems(st, self.w.runner), [])

    def test_out6_choice(self):
        row = lambda ip, dyn=False, dep=False, ok=True: {"ip": ip, "deprecated": dep, "dynamic": dyn,  # noqa: E731
                                                         "route_ok6": ok}
        m = {"route6": {"src": OUT6}, "addresses6": [row(OUT6), row(OUT6_TMP, dyn=True)]}
        self.assertEqual(v6net.out6(m), OUT6)
        m["addresses6"][0]["deprecated"] = True
        self.assertEqual(v6net.out6(m), OUT6_TMP)                               # the same /64, the one left
        m["addresses6"].append(row("2a01:4f8:c0c:1234::ffff"))
        self.assertEqual(v6net.out6(m), "2a01:4f8:c0c:1234::ffff")             # static first
        m["addresses6"] = [row(OUT6, ok=False), row("2a01:4f8:c0c:9999::1")]
        self.assertIsNone(v6net.out6(m))                                         # another /64 — not that route
        self.assertIsNone(v6net.out6({"route6": None, "addresses6": [row(OUT6)]}))
        self.assertIsNone(v6net.out6({"route6": {"src": "fd00::1"}, "addresses6": [row("fd00::1")]}))
        self.assertIsNone(v6net.out6("junk"))

    def test_exit_without_ipv6_is_closed(self):
        """An exit whose probe says no IPv6, an old or a «future» probe, no probe — not in gw_open6: its devices get
        0x2fc (reject), never 0x201."""
        st = self.v6_on()
        for recs in ({}, self.fresh(self.vid, v6=False), self.fresh(self.vid, age=7300), self.fresh(self.vid, age=-400),
                     {self.vid: {"v6": True, "at": "yesterday"}}):
            self.probes(recs)
            nft.apply(st, self.w.runner)
            self.assertEqual(self.elems6("gw_open6"), [0x201], recs)
            self.assertEqual(self.elems6("gw_route6")[self.a6(st, "10.77.1.12")], 0x301)   # its mark stays IPv4's
            self.assertEqual(self.w.nft.elements("gw_aaaa"), [], recs)
        self.probes(self.fresh(self.vid, age=7100))
        nft.apply(st, self.w.runner)
        self.assertEqual(self.elems6("gw_open6"), [0x201, 0x301])
        self.assertEqual(self.w.nft.elements("gw_aaaa"), ["10.77.1.12"])


class TransactionTest(Case):
    def test_with_gw_route(self):
        st = self.on_and_apply()
        st["gateway"]["devices"][0]["route"] = {"via": "block"}
        st = self.save(st)
        calls, patch = self.record()
        with patch:
            self.assertTrue(net.update_map(self.w.runner, st))
            self.assertFalse(net.update_map(self.w.runner, st))
        scripts = [inp for argv, inp in calls if argv[:2] == [nft.NFT, "-f"]]
        self.assertEqual(len(scripts), 1)
        s = scripts[0]
        for ln in ("flush map ip kaskad gw_route", "flush map ip6 kaskad6 gw_route6", "flush set ip6 kaskad6 gw_live6",
                   "flush set ip6 kaskad6 gw_open6", "flush set ip kaskad gw_aaaa"):
            self.assertIn(ln + "\n", s)
        self.assertEqual(self.elems6("gw_route6")[self.a6(st, "10.77.1.10")], 0x2ff)
        self.assertNotIn(self.a6(st, "10.77.1.10"), self.elems6("gw_live6"))
        self.assertFalse([a for a, _ in calls if a[:3] == ["ip", "-6", "rule"]])      # П-2: the rules are V2's
        self.assertEqual(net.ip6_problems(st, self.w.runner), [])

    def test_apply_script_and_explicit_elems(self):
        st = self.v6_on()
        self.probes(self.fresh(self.vid))
        script = nft.render_update(st, nft.read_live(self.w.runner), {"runner": self.w.runner})
        for ln in ("add map ip6 kaskad6 gw_route6", "add set ip kaskad gw_aaaa", "add chain ip6 kaskad6 gw_tun6",
                   "flush map ip kaskad gw_route"):
            self.assertIn(ln, script)
        nft.apply(st, self.w.runner)
        elems = dict(net.plan(st, self.w.runner)["elems"])
        elems["10.77.1.11"] = 0x2ff
        self.assertTrue(net.update_map(self.w.runner, st, elems=elems))
        self.assertEqual(self.elems6("gw_route6")[self.a6(st, "10.77.1.11")], 0x2ff)
        self.assertEqual(self.w.nft.elements("gw_route")["10.77.1.11"], 0x2ff)

    def test_ipv6_refused_ipv4_goes_on(self):
        st = self.on_and_apply()
        self.assertEqual(self.w.nft.elements("gw_aaaa"), ["10.77.1.12"])
        st["gateway"]["devices"][0]["route"] = {"via": "block"}
        st = self.save(st)
        self.w.nft.fail_apply = lambda text: "Error: no" if "gw_route6" in text else None
        self.assertTrue(net.update_map(self.w.runner, st))
        self.assertEqual(self.w.nft.elements("gw_route")["10.77.1.10"], 0x2ff)
        self.assertEqual(self.elems6("gw_live6"), [])                         # IPv6 of everyone closed
        self.assertEqual(self.w.nft.elements("gw_aaaa"), [])
        st["gateway"]["devices"][1]["route"] = {"via": "block"}
        st = self.save(st)
        self.w.nft.fail_apply = lambda text: "Error: no" if "ip6 kaskad6" in text else None
        self.assertTrue(net.update_map(self.w.runner, st))
        self.assertEqual(self.w.nft.elements("gw_route")["10.77.1.11"], 0x2ff)
        self.w.nft.fail_apply = None
        self.assertTrue(net.update_map(self.w.runner, st))                    # written again once it goes in
        self.assertEqual(self.w.nft.elements("gw_route")["10.77.3.10"], 0x2ff)     # the AmneziaWG of the same device
        self.assertEqual(self.elems6("gw_live6"), [self.a6(st, "10.77.1.12")])
        self.assertEqual(self.w.nft.elements("gw_aaaa"), ["10.77.1.12"])
        self.assertEqual(net.ip6_problems(st, self.w.runner), [])


class WatchdogTest(Case):
    def test_problems_and_repair(self):
        st = self.on_and_apply()
        r = self.w.runner
        self.assertEqual(net.ip6_problems(st, r), [])
        self.assertEqual(net.verify(st, nft.read_live(r)), [])
        for broken in ("flush chain ip6 kaskad6 gw_tun6\ndelete chain ip6 kaskad6 gw_tun6\n",
                       "flush chain ip6 kaskad6 gw_post6\n",
                       "flush map ip6 kaskad6 gw_route6\n", "flush set ip6 kaskad6 gw_live6\n",
                       "flush set ip6 kaskad6 gw_open6\n",
                       "flush chain ip6 kaskad6 gw_tun6\ndelete chain ip6 kaskad6 gw_tun6\n"
                       "delete set ip6 kaskad6 gw_rd6\n",
                       'flush chain ip6 kaskad6 gw_fwd6\nadd rule ip6 kaskad6 gw_fwd6 iifname "kgw-wg" drop\n'
                       'add rule ip6 kaskad6 gw_fwd6 iifname "kgw-awg2" drop\n',
                       "add rule ip6 kaskad6 gw_out6 drop\n"):
            self.assertEqual(self.w.nft.run_script(broken, True)[0], 0, broken)
            self.assertTrue(net.ip6_problems(st, r), broken)
            net.apply_ip6(r, st)
            self.assertEqual(net.ip6_problems(st, r), [], broken)
        self.w.nft.run_script("flush set ip kaskad gw_aaaa\n", True)
        self.assertTrue(net.verify(st, nft.read_live(r)))

    def test_switched_off_leftovers(self):
        st = self.on_and_apply()
        st["gateway"]["v6"]["on"] = False
        st = self.save(st)
        self.assertTrue(net.ip6_problems(st, self.w.runner))                 # gw_tun6/gw_post6 still there
        net.apply_ip6(self.w.runner, st)
        self.assertEqual(net.ip6_problems(st, self.w.runner), [])
        self.assertEqual(sorted(self.w.nft.table(*T6)["chains"]), ["gw_fwd6", "gw_out6"])


class SwitchOffTest(Case):
    def snapshot(self):
        t6 = self.w.nft.table(*T6)
        t = self.w.nft.table()
        return (dict((c, [r["text"] for r in v["rules"]]) for c, v in t6["chains"].items()), sorted(t6["sets"]),
                dict((c, [r["text"] for r in v["rules"]]) for c, v in t["chains"].items()), sorted(t["sets"]))

    def test_off_after_on_is_as_never_on(self):
        st = self.on_and_apply()
        for how in ("on_false", "drop_record"):
            st = self.on_and_apply()
            if how == "on_false":
                st["gateway"]["v6"]["on"] = False
            else:
                del st["gateway"]["v6"]
            st = self.save(st)
            r = self.w.runner
            script = nft.render_update(st, nft.read_live(r), {"runner": r})
            self.assertEqual(nft.check(script, r), (True, ""), how)     # the script itself, not the recreation
            self.assertIn("delete chain ip6 kaskad6 gw_tun6\n", script)
            self.assertIn("delete set ip kaskad gw_aaaa\n", script)
            nft.apply(st, self.w.runner)
            after = self.snapshot()
            self.assertNotIn("gw_aaaa", after[3])
            self.assertEqual(after[1], [])
            self.assertEqual(sorted(after[0]), ["gw_fwd6", "gw_out6"])
            fresh = copy.deepcopy(st)
            fresh["gateway"].pop("v6", None)
            fresh = self.save(fresh)
            nft.apply(fresh, self.w.runner)
            self.assertEqual(self.snapshot(), after, how)
            self.assertEqual(nft.render_full(st), nft.render_full(fresh))
            self.assertEqual(net.ip6_problems(st, self.w.runner), [])

    def test_probe(self):
        ok, err = v6net.probe6(self.w.runner)
        self.assertTrue(ok, err)
        text = v6net.probe_text()
        for piece in ("tproxy to [::1]:", "snat to 2001:db8::1", "reject with icmpv6 type admin-prohibited",
                      "socket transparent 1", "chain gw_tun6", "map gw_route6", "map gw_rx6"):
            self.assertIn(piece, text)
        self.assertEqual(self.w.nft.table("kaskad6_gwprobe", "ip6"), None)        # ``nft -c`` only


NEW6 = "2a01:4f8:c0c:1234::7"
ROW_NEW = {"ip": NEW6, "iface": "eth0", "prefix": 64, "deprecated": False, "dynamic": False, "valid_lft": None,
           "route_ok6": True}
SNAT = "ip6 saddr @gw_nets6 ip6 daddr != @gw_nets6 ct mark and 0xffff == 0x201 snat to %s"


class SnatTest(Case):
    """REV-3317-V6T-V1 С-2: SNAT follows ``out6`` with the collector, in the transaction of gw_open6; the watchdog
    compares its address, not the number of rules (stand/logs/rev-3317-v6t-v1/repro_out6.py)."""

    def nft_scripts(self, calls):
        return [inp for argv, inp in calls if argv[:2] == [nft.NFT, "-f"]]

    def test_a_to_b(self):
        st = self.on_and_apply()
        self.assertEqual(self.rules("gw_post6"), [SNAT % OUT6])
        net.update_map(self.w.runner, st)                         # the collector's tick: what it wrote is A
        self.addresses(src=NEW6, rows=[ROW_NEW])                 # A gone, B is the source of the route now
        calls, patch = self.record()
        with patch:
            self.assertTrue(net.update_map(self.w.runner, st))
        self.assertEqual(self.rules("gw_post6"), [SNAT % NEW6])
        self.assertEqual(net.ip6_problems(st, self.w.runner), [])
        self.assertIn(["-D", "-f", "ipv6", "--mark", "0x4b000201/0xff00ffff"], self.w.conntrack.calls)   # bound to A
        self.assertEqual(len(self.nft_scripts(calls)), 1)

    def test_none_to_a_and_back_in_one_transaction(self):
        self.addresses(src=None)
        st = self.on_and_apply()
        self.assertEqual((self.rules("gw_post6"), self.elems6("gw_open6")), ([], [0x301]))
        self.addresses()
        calls, patch = self.record()
        with patch:
            self.assertTrue(net.update_map(self.w.runner, st))
        scripts = self.nft_scripts(calls)
        self.assertEqual(len(scripts), 1)                        # 0x201 and its SNAT: one transaction, no window
        self.assertIn("add element ip6 kaskad6 gw_open6 { 0x201, 0x301 }\n", scripts[0])
        self.assertIn("add rule ip6 kaskad6 gw_post6 %s\n" % (SNAT % OUT6), scripts[0])
        self.assertEqual((self.rules("gw_post6"), self.elems6("gw_open6")), ([SNAT % OUT6], [0x201, 0x301]))
        self.addresses(src=None)
        self.assertTrue(net.update_map(self.w.runner, st))
        self.assertEqual((self.rules("gw_post6"), self.elems6("gw_open6")), ([], [0x301]))
        self.assertEqual(net.ip6_problems(st, self.w.runner), [])

    def test_the_watchdog_reads_the_address(self):
        st = self.on_and_apply()
        self.w.nft.run_script("flush chain ip6 kaskad6 gw_post6\nadd rule ip6 kaskad6 gw_post6 %s\n" % (SNAT % NEW6),
                              True)
        probs = net.ip6_problems(st, self.w.runner)
        self.assertTrue(any(NEW6 in x and OUT6 in x for x in probs), probs)
        net.apply_ip6(self.w.runner, st)
        self.assertEqual(self.rules("gw_post6"), [SNAT % OUT6])
        self.assertEqual(net.ip6_problems(st, self.w.runner), [])
        self.addresses(src=None)                                  # no out: a SNAT left is a problem too
        p = net.plan(st, self.w.runner)
        self.assertTrue(v6net.problems6(st, net.read_ip6(self.w.runner), p))

    def test_a_refusal_is_told_once(self):
        """REV П-2: nft refusing the IPv6 part tick after tick — one line in the journal until it changes."""
        st = self.on_and_apply()
        self.w.nft.fail_apply = lambda text: "Error: no" if "gw_route6" in text else None
        with mock.patch.object(v6net.util, "log_action") as log:
            for _ in range(3):
                net.update_map(self.w.runner, st)
            self.assertEqual(len([c for c in log.call_args_list if "IPv6" in str(c)]), 1)
            self.w.nft.fail_apply = lambda text: "Error: other" if "gw_route6" in text else None
            net.update_map(self.w.runner, st)
            self.assertEqual(len([c for c in log.call_args_list if "IPv6" in str(c)]), 2)


class Cap6Test(Case):
    """REV-3317-V6T-V1 С-1: what V6T adds to gw_cap6 (the point of V0): the interfaces of the protocols with IPv6 and
    its prefix, the transparent sockets of TPROXY6 — and OpenVPN while its server-ipv6 stays (``sticky``, Р-14)."""

    def with_openvpn(self, st):
        register_dummies(("openvpn", {"ifaces": ["kgw-ovpn-u", "kgw-ovpn-t"]}))
        st["gateway"]["inbounds"]["openvpn"] = {"enabled": True}
        return st

    def test_on(self):
        st = self.on_and_apply()
        pfx = v6net.prefix(st)
        cap = self.rules("gw_cap6")
        self.assertEqual(cap, net.cap6_rules(st))
        self.assertEqual(cap[:2], ['iifname "lo" return',
                                   'iifname != "kgw-awg2" iifname != "kgw-wg" ip6 saddr != %s return' % pfx])
        icmp = [i for i, r in enumerate(cap) if r.startswith("icmpv6 type {")]
        self.assertEqual(len(icmp), 1)
        self.assertEqual(cap[icmp[0] + 1], v6net.CAP6_TPROXY)
        self.assertEqual(cap[-1], "drop")
        self.assertEqual(cap.index(v6net.CAP6_TPROXY), len(cap) - 2)

    def test_openvpn_sticky_while_off(self):
        """OpenVPN switched on once (``sticky``), then V6T off: its devices keep their address — still captured; no
        delivery to TPROXY6 (no V6T)."""
        st = self.v6_on(st=self.with_openvpn(self.scenario(save=False)), save=True, on=False, sticky=["openvpn"])
        self.assertFalse(v6net.on(st))
        pfx = v6net.prefix(st)
        cap = net.cap6_rules(st)
        self.assertEqual(cap[1], 'iifname != "kgw-ovpn-t" iifname != "kgw-ovpn-u" ip6 saddr != %s return' % pfx)
        self.assertNotIn(v6net.CAP6_TPROXY, cap)
        nft.apply(st, self.w.runner)
        self.assertEqual(self.rules("gw_cap6"), cap)
        # excluded instead of off: the same
        st = self.v6_on(st=self.with_openvpn(self.scenario(save=False)), off=["openvpn"], sticky=["openvpn"])
        self.assertTrue(v6net.on(st))
        self.assertIn('iifname != "kgw-ovpn-t"', net.cap6_rules(st)[1])

    def test_no_sticky_no_v0_kinds_no_chain(self):
        from tests.gw.test_v6_offbytes import OLD
        for sticky in (None, []):
            st = self.with_openvpn(self.scenario(save=False))
            st["gateway"]["v6"] = {"on": False, "mid": v6net.mid_here()}
            if sticky is not None:
                st["gateway"]["v6"]["sticky"] = sticky
            st = self.save(st)
            self.assertEqual(net.cap6_rules(st), [])
            if OLD is not None:
                self.assertEqual(net.cap6_rules(st), OLD.cap6_rules(st))
            nft.apply(st, self.w.runner)
            self.assertNotIn("gw_cap6", self.w.nft.table(*T6)["chains"])
