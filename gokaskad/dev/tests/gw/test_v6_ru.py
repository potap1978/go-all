"""V6T, test 14 (SPEC-V6T §11, Р-5, С-3, §6): «Россия напрямую» by IPv6. The lists are checked — ``::/0``,
``2000::/3``, ``fd00::/8``, gw_priv6 and the prefix of V6T dropped and counted; gw_ru6 is loaded only while IPv6 of the
devices is on and a device of a protocol with IPv6 applies «Россия напрямую», else emptied; off — nothing read or run;
which lists it holds is told by its own element, so a re-created table or new lists load again, the same — nothing
runs; a refusal changes nothing and is told once (the nftset lines of IPv6 — test_v6_dns); gw_rx6
follows gw_rx (the mark of the IPv4 of the same device)."""

import ipaddress
from unittest import mock

from kaskad import nft, state, sysrun
from kaskad.gw import net, ruguard, v6net
from kaskad.i18n import use_lang
from kaskad.rules import apply as rapply, cli as rcli, lists, ops, store
from tests.gw.v6t_case import V6Case
from tests.rules_helpers import consented, geoip_dat

NETS6 = ["::/0", "2000::/3", "fd00::/8", "2a00:1450::/32", "2001:db8::/32", "2002::/16", "2a02:6b8::/29"]


def pairs(nets):
    return [(int(n.network_address), n.prefixlen) for n in (ipaddress.IPv6Network(x) for x in nets)]


class CheckTest(V6Case):
    def test_the_list_of_the_spec(self):
        got = lists.check6(pairs(["::/0", "2000::/3", "fd00::/8", "2a00:1450::/32"]))
        self.assertEqual(got, {"nets": ["2a00:1450::/32"], "kept": 1, "dropped": 3})

    def test_private_and_own_and_broken(self):
        got = lists.check6(pairs(NETS6) + [("x", 1), (1, 200)], own=["2a02:6b8::/48"], private=v6net.PRIVATE6)
        self.assertEqual(got["nets"], ["2a00:1450::/32"])            # 2001:db8 private, 2002::/16 short, own met
        self.assertEqual(got["dropped"], len(NETS6) + 2 - 1)

    def test_long_but_not_global(self):
        got = lists.check6(pairs(["fd12:3456::/32", "4000::/32", "::ffff:0:0/96", "100::/64", "2a00:1450::/32"]))
        self.assertEqual(got, {"nets": ["2a00:1450::/32"], "kept": 1, "dropped": 4})

    def test_collapsed_and_sorted(self):
        got = lists.check6(pairs(["2a00:1450::/33", "2a00:1450:8000::/33", "2a00:1450:4000::/36"]))
        self.assertEqual(got, {"nets": ["2a00:1450::/32"], "kept": 3, "dropped": 0})


class Case(V6Case):
    def setUp(self):
        super().setUp()
        files = {store.RANGES: b"2.26.8.0/24\n",
                 store.GEOIP: geoip_dat([("DIRECT", ["2.26.8.0/24"] + NETS6), ("PRIVATE", ["10.0.0.0/8"])])}
        meta = {"created": "2026-11-03T08:00:00Z", "kernel": {"from": "geoip", "ranges": 1, "cidrs": 1, "v6": 7,
                                                              "wide": 0},
                "geoip": {"source": "github", "tag": "202611030800", "codes": ["DIRECT", "PRIVATE"]}}
        store.commit(files, meta)

    def st(self, ru=True, **kw):
        st = self.v6_on(save=False, **kw)
        consented(st)
        if ru:
            for d in st["gateway"]["devices"]:
                if d["id"] == "d-00000001":
                    d["rules"] = "ru_direct"
        state.save(st)
        return state.load()

    def ru6(self):
        t = self.w.nft.table("kaskad6", "ip6")
        return list(t["sets"]["gw_ru6"]["elems"]) if t and "gw_ru6" in t["sets"] else None

    def scripts(self):
        return [c for c, _ in self.w.runner.calls if c[:1] == ["nft"] and c[1:3] == ["-f", "-"]]


class LoadTest(Case):
    def test_off_nothing_read_nor_run(self):
        for st in (self.scenario(), self.v6_on(on=False)):
            consented(st)
            del self.w.runner.calls[:]
            out = rapply.ensure_kernel(self.w.runner, st)
            self.assertNotIn("v6", out)
            self.assertIsNone(rapply.ensure_ru6(self.w.runner, st))
            self.assertFalse([c for c, _ in self.w.runner.calls if "gw_ru6" in c or "kaskad6" in c])

    def test_loaded_checked_then_kept(self):
        st = self.st()
        nft.apply(st, self.w.runner)
        out = rapply.ensure_kernel(self.w.runner, st)
        self.assertEqual(out["v6"]["action"], "loaded")
        self.assertEqual((out["v6"]["kept"], out["v6"]["dropped"]), (2, 5))
        els = self.ru6()
        self.assertIn("2a00:1450::/32", els)
        self.assertIn("2a02:6b8::/29", els)
        mine = [e for e in els if ipaddress.IPv6Address(e.split("/")[0]) in rapply._MAPPED]
        self.assertEqual(len(mine), 1)
        self.assertFalse([e for e in els if e.startswith(("::/0", "2000::", "fd00", "2001:db8", "2002:"))])
        self.assertEqual(rapply.read_ru6(self.w.runner), (rapply.ru6_wanted(st), 2))
        n = len(self.scripts())
        self.assertEqual(rapply.ensure_ru6(self.w.runner, st)["action"], "ok")
        self.assertEqual(len(self.scripts()), n)                                     # the same lists: nothing runs

    def test_a_recreated_table_loads_again(self):
        st = self.st()
        nft.apply(st, self.w.runner)
        rapply.ensure_ru6(self.w.runner, st)
        net.apply_ip6(self.w.runner, st)                                              # the repair draws it anew
        self.assertEqual(self.ru6(), [])
        self.assertEqual(rapply.ensure_ru6(self.w.runner, st)["action"], "loaded")
        self.assertIn("2a00:1450::/32", self.ru6())

    def test_another_prefix_loads_again(self):
        st = self.st()
        nft.apply(st, self.w.runner)
        rapply.ensure_ru6(self.w.runner, st)
        st2 = self.st(prefix="fd00:1:2::/48")
        self.assertNotEqual(rapply.ru6_wanted(st2), rapply.ru6_wanted(st))
        self.assertEqual(rapply.ensure_ru6(self.w.runner, st2)["action"], "loaded")

    def test_nobody_wants_it_emptied(self):
        st = self.st()
        nft.apply(st, self.w.runner)
        rapply.ensure_ru6(self.w.runner, st)
        st = self.st(ru=False)
        self.assertFalse(rapply.ru6_needed(st))
        self.assertEqual(rapply.ensure_ru6(self.w.runner, st)["action"], "loaded")
        self.assertEqual(self.ru6(), [])
        n = len(self.scripts())
        self.assertEqual(rapply.ensure_ru6(self.w.runner, st)["action"], "ok")
        self.assertEqual(len(self.scripts()), n)

    def test_stray_elements_without_its_mark_go(self):
        st = self.st(ru=False)
        nft.apply(st, self.w.runner)
        self.w.runner.run(["nft", "-f", "-"], input="add element ip6 kaskad6 gw_ru6 { 2a00:1450::/32 }\n")
        self.assertEqual(rapply.read_ru6(self.w.runner), (0, 1))
        self.assertEqual(rapply.ensure_ru6(self.w.runner, st)["action"], "loaded")
        self.assertEqual(self.ru6(), [])

    def test_migration_from_concat_gw_ru6_of_33726(self):
        """An upgraded V6T node holding old ``type ipv6_addr . inet_proto; flags interval;`` gw_ru6 is flagged by
        problems6 and cleanly migrated by nft.apply without EBUSY/EEXIST, then reloaded by ensure_ru6."""
        st = self.st()
        nft.apply(st, self.w.runner)
        self.w.nft.run_script("flush chain ip6 kaskad6 gw_tun6\n"
                              "delete set ip6 kaskad6 gw_ru6\n"
                              "add set ip6 kaskad6 gw_ru6 { type ipv6_addr . inet_proto; flags interval; }\n"
                              "add element ip6 kaskad6 gw_ru6 { 2a00:1450::/32 . 0-255 }\n"
                              "add rule ip6 kaskad6 gw_tun6 ip6 saddr @gw_rd6 ip6 daddr . meta l4proto @gw_ru6 "
                              "ip6 daddr != @gw_force6 meta mark set 0x201\n", True)
        self.assertTrue(any("gw_ru6" in p for p in net.ip6_problems(st, self.w.runner)))
        nft.apply(st, self.w.runner)
        self.assertEqual(self.w.nft.table("kaskad6", "ip6")["sets"]["gw_ru6"]["type"], "ipv6_addr")
        self.assertEqual(self.ru6(), [])
        self.assertEqual(net.ip6_problems(st, self.w.runner), [])
        self.assertEqual(rapply.ensure_ru6(self.w.runner, st)["action"], "loaded")
        self.assertIn("2a00:1450::/32", self.ru6())

    def test_migration_from_concat_gw_ru6_without_gw_aaaa(self):
        """Even if ip kaskad lacked gw_aaaa (e.g. table recreated) while V6T is on, nft.apply still migrates concat gw_ru6."""
        st = self.st()
        nft.apply(st, self.w.runner)
        self.w.nft.run_script("flush chain ip6 kaskad6 gw_tun6\n"
                              "delete set ip6 kaskad6 gw_ru6\n"
                              "add set ip6 kaskad6 gw_ru6 { type ipv6_addr . inet_proto; flags interval; }\n"
                              "add element ip6 kaskad6 gw_ru6 { 2a00:1450::/32 . 0-255 }\n"
                              "add rule ip6 kaskad6 gw_tun6 ip6 saddr @gw_rd6 ip6 daddr . meta l4proto @gw_ru6 "
                              "ip6 daddr != @gw_force6 meta mark set 0x201\n", True)
        self.w.nft.run_script("delete table ip kaskad\n", True)
        nft.apply(st, self.w.runner)
        self.assertEqual(self.w.nft.table("kaskad6", "ip6")["sets"]["gw_ru6"]["type"], "ipv6_addr")
        self.assertEqual(net.ip6_problems(st, self.w.runner), [])

    def test_only_a_protocol_with_ipv6(self):
        st = self.st(off=["wg"])
        self.assertFalse(rapply.ru6_needed(st))                                       # its only ru_direct device: wg
        self.assertEqual(rapply.ru6_wanted(st), 0)

    def test_no_table_nothing(self):
        st = self.st()
        self.assertEqual(rapply.ensure_ru6(self.w.runner, st)["action"], "no_table")
        self.assertFalse(self.scripts())

    def test_a_refusal_changes_nothing_and_is_told_once(self):
        st = self.st()
        nft.apply(st, self.w.runner)
        self.w.nft.fail_apply = lambda text: "Error: no memory\n" if "gw_ru6" in text else None
        logged = []
        for _ in range(3):
            r = rapply.ensure_ru6(self.w.runner, st, log=logged.append)
            self.assertEqual(r["action"], "failed")
        self.assertEqual(len(logged), 1)
        self.assertEqual(self.ru6(), [])
        self.w.nft.fail_apply = None
        self.assertEqual(rapply.ensure_ru6(self.w.runner, st, log=logged.append)["action"], "loaded")
        self.assertEqual(len(logged), 2)                                              # loaded — once more

    def test_a_set_that_cannot_be_read(self):
        st = self.st()
        nft.apply(st, self.w.runner)
        real = self.w.runner.run

        def run(argv, *a, **kw):
            if argv[:3] == ["nft", "-j", "list"] and "gw_ru6" in argv:
                return sysrun.Result(argv, 1, "", "Error: Operation not permitted\n")
            return real(argv, *a, **kw)
        with mock.patch.object(self.w.runner, "run", run):
            r = rapply.ensure_ru6(self.w.runner, st)
        self.assertEqual(r["action"], "failed")
        self.assertIn("gw_ru6", r["error"])
        self.assertIn("Operation not permitted", r["error"])
        self.assertEqual(self.ru6(), [])                                              # nothing loaded blind
        with mock.patch.object(self.w.runner, "run", lambda argv, *a, **kw: sysrun.Result(argv, 0, "{not json", "")
                               if argv[:3] == ["nft", "-j", "list"] else real(argv, *a, **kw)):
            self.assertEqual(rapply.ensure_ru6(self.w.runner, st)["action"], "failed")

    def test_a_text_source_keeps_no_ipv6(self):
        store.commit({store.RANGES: b"2.26.8.0/24\n"}, {"created": "2026-11-03T09:00:00Z",
                                                         "kernel": {"from": "text", "ranges": 1, "cidrs": 1, "v6": 3,
                                                                    "wide": 0}})
        self.assertEqual(rapply.ru6_wanted(self.st()), 0)


class Rx6Test(Case):
    def test_rx6_follows_rx(self):
        st = self.st()
        p = {"elems": {"10.77.1.10": 0x301, "10.77.1.11": 0x301, "10.77.3.10": 0x301}, "rd": [], "ruonly": [],
             "vless": [], "rx": {"10.77.1.10": 0x1c9, "10.77.1.11": 0x102, "10.77.3.10": 0x201}}
        with mock.patch.object(ruguard, "rd", lambda st, ips: list(ips)):
            rx4 = net.rx_elements(st, p)
            p6 = v6net.plan6(st, p)
        pfx = v6net.prefix(st)
        self.assertEqual(rx4, [("10.77.1.10", 0x1c9), ("10.77.3.10", 0x201)])         # 0x102 is no mark of gw_rx
        self.assertEqual(p6["rx6"], dict((v6net.addr6(st, ip, pfx), m) for ip, m in rx4))


class NetsTextTest(V6Case):
    def test_ipv6_n_dropped_m(self):                         # П-4 (SPEC-V6T §6): «IPv6: N, отброшено: M»
        got = {"data": geoip_dat([("DIRECT", ["2.26.8.0/24"] + NETS6)]), "source": "github", "sha256": "ab" * 32}
        _, kernel, _ = ops._geoip_part(got)
        self.assertEqual((kernel["v6"], kernel["v6_dropped"]), (7, 5))     # ::/0 2000::/3 fd00::/8 2001:db8 2002::/16
        from tests.test_i18n_e2_rules import _doc
        doc = _doc()
        doc["lists"]["kernel"] = kernel
        with use_lang("ru"):
            self.assertIn("сети России: 1 (диапазонов 1), IPv6: 7, отброшено: 5", rcli.status_lines(doc))
        with use_lang("en"):
            self.assertIn("Russian networks: 1 (1 ranges), IPv6: 7, dropped: 5", rcli.status_lines(doc))
        old = _doc()
        old["lists"]["kernel"] = {"cidrs": 1, "ranges": 1, "v6": 7}                         # lists of an older version
        with use_lang("ru"):
            self.assertIn("сети России: 1 (диапазонов 1), IPv6: 7, отброшено: —", rcli.status_lines(old))
