"""3.3.7.25 (B1-a, SPEC-stage1-exit-groups §5 variant В, Р-Г9): kaskad-gw-dnsru — the DNS of «Россия напрямую» BY PERSON.

When every foreign exit is down (or off), kaskad-dns (the pool only) answers nothing: before this the Russian sites of
the people «Россия напрямую» did not open by name either. Now their queries — and only theirs, by source address
(gw_rd; gw_rx with 0x201) — go to a fifth dnsmasq whose names of the list «напрямую» resolve directly from the node
(its own resolvers, the reserve, the pool last), every other name exactly as in kaskad-dns. Checked here: the config
(variant Б never: kaskad-dns has no ``server=/…/``), the rules of gw_dns (by person, behind the gate gw_dnsru, after the
route «напрямую»), the gate by whether it runs (full apply and the collector's tick), nothing at all without people of
«Россия напрямую» (byte for byte as 3.3.7.24), the life (apply, stop, remove, the watchdog, a failure that never takes
the DNS away), the flows of a person who left, the twin of IPv6."""

import os
import re
import unittest
from unittest import mock

from kaskad import nft, paths, state
from kaskad.gw import dns, exits, net, ops, v6net
from kaskad.gw import sys as gsys
from kaskad.rules import apply as rapply
from tests.fakes_gw import norm_ru_plain
from tests.fakes_nft import F443
from tests.gw import oldcode
from tests.gw.v6t_case import V6Case
from tests.test_rules_gw import RulesGwCase

REL_24 = "e7209998"                     # 3.3.7.24 as released (rel-24)
OLD_NET = oldcode.load("net", REL_24)
OLD_DNS = oldcode.load("dns", REL_24)
POOL = "127.0.0.1#10853"
POOL2 = "127.0.0.1#10855"
POOLS = [POOL, POOL2]
GROUPS = {"block": ["ads.example", "an.shop.example"], "force": ["video.example", "music.shop.example"],
          "direct": ["shop.example", "bank.example"], "missing": []}


def pid(which_aaaa, n):
    """A running kaskad-gw-dnsru (``which_aaaa``: its twin) as ``dns._runs`` reads it: the pid file, /proc/N/cmdline."""
    _, _, pidf, conf = dns._inst(False, which_aaaa, True)
    os.makedirs(os.path.dirname(paths.P(pidf)), exist_ok=True)
    with open(paths.P(pidf), "w", encoding="ascii") as f:
        f.write("%d\n" % n)
    p = paths.P("/proc/%d/cmdline" % n)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "wb") as f:
        f.write(b"/usr/sbin/dnsmasq\0--conf-file=" + conf.encode() + b"\0")


def servers_of(text, name):
    """The upstreams of ``name`` in the order of the config (``server=/…name…/up``)."""
    out = []
    for ln in text.splitlines():
        if ln.startswith("server=/"):
            body, up = ln[len("server=/"):].rsplit("/", 1)
            if name in body.split("/"):
                out.append(up)
    return out


class ConfigTest(RulesGwCase):
    """The config of kaskad-gw-dnsru: kaskad-dns plus the names of the list «напрямую» to the direct upstream."""

    def setUp(self):
        super().setUp()
        self.write("/run/systemd/resolve/resolv.conf", "nameserver 77.88.8.8\nnameserver 127.0.0.53\n", 0o644)

    def test_wanted_only_with_a_kernel_device_of_russia_directly_and_names(self):
        st = self.scenario(save=False)
        self.assertFalse(dns.ru_wanted(st))                                       # no lists, nobody ru_direct
        st = self.ru_state()
        self.assertTrue(dns.ru_wanted(st))
        with mock.patch.object(rapply, "groups", lambda *a, **kw: dict(GROUPS, direct=[])):
            self.assertFalse(dns.ru_wanted(st))                                   # nothing to send directly
        st["gateway"].pop("rf_consent")                                           # no consent ⚠РФ: no ru_direct at all
        self.assertFalse(dns.ru_wanted(st))

    def test_the_names_of_the_list_directly_the_rest_as_kaskad_dns(self):
        st = self.ru_state()
        with mock.patch.object(rapply, "groups", lambda *a, **kw: dict(GROUPS)):
            text = dns.ru_text_of(st, True)
            main, _ = dns.text_of(st, True)
        lines = text.splitlines()
        self.assertIn("kaskad-gw-dnsru.service", lines[0])
        self.assertIn("5394", lines[1])
        for ln in ("port=5394", "bind-interfaces", "listen-address=10.77.0.1", "no-resolv", "no-hosts", "filter-AAAA",
                   "strict-order", "pid-file=/run/kaskad-gw-dnsru.pid"):
            self.assertIn(ln, lines)
        self.assertEqual([ln for ln in lines if ln.startswith("server=") and not ln.startswith("server=/")],
                         ["server=" + p for p in POOLS])                          # every other name: the pool only
        for name in GROUPS["direct"]:                                             # node's resolver, reserve, pool last
            # REV-25 Z1 (coordinator 15.11): direct FIRST, always — not only while the exits are down (SPEC §5)
            self.assertEqual(servers_of(text, name), ["77.88.8.8", "1.1.1.1", "1.0.0.1"] + POOLS)
        self.assertEqual(servers_of(text, "music.shop.example"), ["#"])           # «всегда через выход» under a direct
        self.assertEqual(servers_of(text, "video.example"), [])                   # one: the default (the pool)
        self.assertEqual(servers_of(text, "ads.example"), [])
        self.assertIn("address=/an.shop.example/", lines)                         # blocked under a direct one: longer
        # the rule lines (block, nftset of gw_force / gw_ru_dns) are those of kaskad-dns, in the same order
        rl = [ln for ln in lines if ln.startswith(("address=", "nftset=", "max-cache-ttl"))]
        self.assertEqual(rl, [ln for ln in main.splitlines() if ln.startswith(("address=", "nftset=", "max-cache-ttl"))])
        self.assertTrue(rl)
        # variant Б never: the shared kaskad-dns has no line by domain at all
        self.assertFalse([ln for ln in main.splitlines() if ln.startswith("server=/")])
        self.assertEqual([ln for ln in main.splitlines() if ln.startswith("server=")], ["server=" + p for p in POOLS])

    def test_without_the_pool_only_the_names_of_the_list_resolve(self):
        st = self.ru_state()
        with mock.patch.object(rapply, "groups", lambda *a, **kw: dict(GROUPS)):
            text = dns.ru_text_of(st, False)
        self.assertFalse([ln for ln in text.splitlines() if ln.startswith("server=") and not ln.startswith("server=/")])
        self.assertEqual(servers_of(text, "shop.example"), ["77.88.8.8", "1.1.1.1", "1.0.0.1"])
        self.assertEqual(servers_of(text, "music.shop.example"), ["#"])           # the default: none — fails closed
        self.assertNotIn(POOL, text)

    def test_a_long_list_in_short_lines(self):
        st = self.ru_state()
        names = ["n%05d.example" % i for i in range(3000)]
        with mock.patch.object(rapply, "groups", lambda *a, **kw: dict(GROUPS, direct=names)):
            text = dns.ru_text_of(st, True)
        lines = [ln for ln in text.splitlines() if ln.startswith("server=/")]
        self.assertLessEqual(max(len(ln) for ln in lines), dns.RU_LINE_MAX)
        got = {}
        for ln in lines:
            body, up = ln[len("server=/"):].rsplit("/", 1)
            for n in body.split("/"):
                got.setdefault(n, []).append(up)
        self.assertEqual(sorted(got), sorted(names))
        self.assertTrue(all(v == ["77.88.8.8", "1.1.1.1", "1.0.0.1"] + POOLS for v in got.values()))

    def test_the_twin_answers_aaaa_and_fills_the_sets_of_ipv6(self):
        st = self.ru_state()
        text = dns.ru_text_of(st, True, aaaa=True)
        self.assertNotIn("filter-AAAA", text)
        self.assertIn("\nport=5395\n", text)
        self.assertIn("kaskad-gw-dnsru6.service", text.splitlines()[0])
        self.assertIn("#ip6#kaskad6#gw_ru_dns6", text)
        self.assertEqual(servers_of(text, "yandex.ru"), ["77.88.8.8", "1.1.1.1", "1.0.0.1"] + POOLS)

    def test_the_seeded_lists(self):
        """The real grouping: a name of «напрямую» under «всегда через выход» is not direct (music.youtube.com under
        youtube.com); a blocked name under a direct one stays blocked (vortex.data.microsoft.com)."""
        st = self.ru_state()
        text = dns.ru_text_of(st, True)
        self.assertTrue(servers_of(text, "yandex.ru"))
        self.assertEqual(servers_of(text, "music.youtube.com"), [])
        self.assertEqual(servers_of(text, "youtube.com"), [])
        self.assertTrue(servers_of(text, "microsoft.com"))
        self.assertIn("address=/vortex.data.microsoft.com/", text.splitlines())


class TableTest(RulesGwCase):
    """The rules of gw_dns and the gate gw_dnsru."""

    def dnat(self, st, p=None):
        return net.dns_dnat_rules(st, net.plan(st) if p is None else p)

    def test_without_people_of_russia_directly_byte_for_byte_3_3_7_24(self):
        if OLD_NET is None:
            self.skipTest("no git history of %s" % REL_24)
        st = self.scenario(forwards=[F443])
        self.assertFalse(dns.ru_wanted(st))
        self.assertNotIn("dnsru", net.plan(st))
        self.assertEqual(norm_ru_plain(net.rules(st)), OLD_NET.rules(st))
        orig = nft.sections
        new_full = nft.render_full(st)
        with mock.patch.object(nft, "sections", lambda: [OLD_NET.SECTION if s is net.SECTION else s for s in orig()]):
            old_full = nft.render_full(st)
        self.assertEqual(norm_ru_plain(new_full), old_full)
        self.assertNotIn("gw_dnsru", new_full)
        nft.apply(st, self.w.runner)
        self.assertEqual(nft.verify(st, nft.read_live(self.w.runner)), [])

    def test_by_person_behind_the_gate_after_the_route_directly(self):
        st = self.ru_state()
        rs = self.dnat(st)
        self.assertEqual(rs[3:5], [
            "ip saddr @gw_rd ip daddr 10.77.0.1 udp dport @gw_dnsru meta mark set 0x0 dnat to 10.77.0.1:5394",
            "ip saddr @gw_rd ip daddr 10.77.0.1 tcp dport @gw_dnsru meta mark set 0x0 dnat to 10.77.0.1:5394"])
        self.assertTrue(all(":5364" in r for r in rs[1:3]))                       # route «напрямую» first, as before
        self.assertTrue(all(":5354" in r for r in rs[5:]))                        # everyone else: kaskad-dns
        self.assertEqual(len(rs), 7)                                              # no Russian group: no gw_rx rule
        pre = dict(net.rules(st))["gw_pre"]
        self.assertIn("ip daddr 10.77.0.1 meta l4proto { tcp, udp } th dport { 5354, 5364, 5394 } drop", pre)

    def test_a_russian_group_at_its_last_step_directly(self):
        st = self.ru_state()
        p = dict(net.plan(st), rx={"10.77.1.11": exits.MARK_DIRECT})
        rs = net.dns_dnat_rules(st, p)
        self.assertEqual(rs[5:8], [
            "ip saddr @gw_nets ip daddr 10.77.0.1 meta l4proto { tcp, udp } th dport @gw_dnsru meta mark set ip saddr "
            "map @gw_rx",
            "ip saddr @gw_nets ip daddr 10.77.0.1 meta mark 0x201 udp dport @gw_dnsru meta mark set 0x0 dnat to "
            "10.77.0.1:5394",
            "ip saddr @gw_nets ip daddr 10.77.0.1 meta mark 0x201 tcp dport @gw_dnsru meta mark set 0x0 dnat to "
            "10.77.0.1:5394"])
        last5364 = max(i for i, r in enumerate(rs) if ":5364" in r)
        self.assertLess(last5364, 5)                                              # the mark of gw_rx meets no 5364 rule

    def test_a_node_with_only_a_russian_group_wants_it_too(self):
        """HUNT-code 15.11, unproven №3: nobody «Россия — напрямую» (ru_via direct), everyone of «Россия напрямую» goes
        through a Russian group standing on its last step «напрямую» — kaskad-gw-dnsru is wanted all the same: a group
        acts only with the profile ru_direct (``exits.ru_target`` → ``device_rd``), the very thing ``kernel_clients``
        counts, so the branch gw_rx/0x201 is in the table."""
        from kaskad.gw import model, policy as P
        st = self.ru_state()
        doc = P.load(st)
        doc["groups"].append(P.default_group("g-abcdef", "ru", "ru_home", name="Дом"))    # no exits: its last step
        model.gw(st)["exit_policy"] = doc
        st["gateway"]["users"][0]["ru_via"] = "g-abcdef"                          # «Мама» (d1, d3): Russia by «Дом»
        state.save(st)
        st = state.load()
        self.assertEqual(rapply.rd(st), [])                                       # nobody «Россия — напрямую»
        self.assertEqual(rapply.rx(st), {"10.77.1.10": exits.MARK_DIRECT, "10.77.1.12": exits.MARK_DIRECT})
        self.assertTrue(dns.ru_wanted(st))
        with mock.patch.object(dns, "live_ru", lambda *a, **kw: True):
            rs = self.dnat(st)
        self.assertIn("ip saddr @gw_nets ip daddr 10.77.0.1 meta mark 0x201 udp dport @gw_dnsru meta mark set 0x0 "
                      "dnat to 10.77.0.1:5394", rs)

    def test_torrent_takes_any_53_and_the_fake_nft_reads_them(self):
        st = self.ru_state()
        with mock.patch.object(rapply, "torrent_on", lambda st: True):
            rs = self.dnat(st, dict(net.plan(st), rx={"10.77.1.11": exits.MARK_DIRECT}))
            self.assertIn("ip saddr @gw_rd udp dport @gw_dnsru meta mark set 0x0 dnat to 10.77.0.1:5394", rs)
        with mock.patch.object(net, "ru_groups", lambda pol: True), \
                mock.patch.object(rapply, "rx", lambda *a, **kw: {"10.77.1.11": exits.MARK_DIRECT}):
            nft.apply(st, self.w.runner)                                          # the fake parses every rule shape
        self.assertIn("gw_rx", nft.read_live(self.w.runner)["set_info"])

    def test_the_gate_follows_whether_it_runs(self):
        st = self.ru_state()
        nft.apply(st, self.w.runner)
        self.assertEqual(self.w.nft.elements(net.DNSRU), [])                      # not started yet: closed
        self.assertEqual(nft.verify(st, nft.read_live(self.w.runner)), [])
        pid(False, 4300)
        self.assertTrue(net.update_map(self.w.runner, st))                        # the collector's tick opens it
        self.assertEqual(self.w.nft.elements(net.DNSRU), ["53"])
        self.assertFalse(net.update_map(self.w.runner, st))                       # in sync: no transaction
        self.assertEqual(nft.verify(st, nft.read_live(self.w.runner)), [])        # its element is no drift
        os.unlink(paths.P(dns.PID_FILE_RU))                                       # stopped, crashed: closed again
        self.assertTrue(net.update_map(self.w.runner, st))
        self.assertEqual(self.w.nft.elements(net.DNSRU), [])
        pid(False, 4300)
        nft.apply(st, self.w.runner)                                              # a full apply writes it too
        self.assertEqual(self.w.nft.elements(net.DNSRU), ["53"])

    def test_the_gate_waits_for_the_twin_while_the_dnat_of_gw_aaaa_runs(self):
        pid(False, 4300)
        self.assertTrue(dns.live_ru())
        self.assertFalse(dns.live_ru(six=True))
        pid(True, 4301)
        self.assertTrue(dns.live_ru(six=True))
        with open(paths.P("/proc/4301/cmdline"), "wb") as f:
            f.write(b"/usr/bin/sleep\0100\0")                                    # the pid of another program
        self.assertFalse(dns.live_ru(six=True))

    def test_nobody_any_more_the_set_and_its_rules_go(self):
        st = self.ru_state()
        nft.apply(st, self.w.runner)
        self.assertIn(net.DNSRU, nft.read_live(self.w.runner)["set_info"])
        st["gateway"]["users"][0]["rules"] = "all_exit"
        state.save(st)
        st = state.load()
        self.assertFalse(dns.ru_wanted(st))
        live = nft.read_live(self.w.runner)
        self.assertIn(tr_left(), nft.verify(st, live))                            # a leftover is a drift
        nft.apply(st, self.w.runner)
        live = nft.read_live(self.w.runner)
        self.assertNotIn(net.DNSRU, live["set_info"])
        self.assertFalse([r for r in net.dns_dnat_rules(st, net.plan(st)) if "5394" in r])
        self.assertEqual(nft.verify(st, live), [])

    def test_teardown_takes_the_gate(self):
        st = self.ru_state()
        nft.apply(st, self.w.runner)
        script = net.teardown_script(nft.read_live(self.w.runner))
        self.assertIn("delete set ip kaskad gw_dnsru", script)

    def test_its_ports_closed_while_its_unit_is_there(self):
        """REV-25 Z2: nobody «Россия напрямую» any more, its unit still there (an apply that stopped before
        ``dns.apply``, the watchdog's minute) — 5394 (and a twin left: 5395) stay closed to the devices; no DNAT, no
        gate. The unit gone — the drop of 3.3.7.24 again."""
        st = self.scenario(save=False)
        self.assertFalse(dns.ru_wanted(st))
        drop = "ip daddr 10.77.0.1 meta l4proto { tcp, udp } th dport { %s } drop"
        self.assertIn(drop % "5354, 5364", dict(net.rules(st))["gw_pre"])
        self.write("/etc/systemd/system/kaskad-gw-dnsru.service", "[Unit]\n", 0o644)
        p = net.plan(st)
        self.assertNotIn("dnsru", p)
        self.assertIn(drop % "5354, 5364, 5394", dict(net.rules(st, p))["gw_pre"])
        self.assertFalse([r for r in net.dns_dnat_rules(st, p) if "5394" in r])
        self.write("/etc/systemd/system/kaskad-gw-dnsru6.service", "[Unit]\n", 0o644)  # its twin left, IPv6 off
        self.assertIn(drop % "5354, 5364, 5394, 5395", dict(net.rules(st))["gw_pre"])
        nft.apply(st, self.w.runner)
        self.assertEqual(nft.verify(st, nft.read_live(self.w.runner)), [])
        os.unlink(self.path("/etc/systemd/system/kaskad-gw-dnsru.service"))
        os.unlink(self.path("/etc/systemd/system/kaskad-gw-dnsru6.service"))
        self.assertIn(drop % "5354, 5364", dict(net.rules(st))["gw_pre"])
        self.assertNotIn("dnsru_ports", net.plan(st))
        self.assertEqual(nft.verify(st, nft.read_live(self.w.runner)), [])       # the wider drop is no drift

    def test_the_collectors_tick_opens_the_gate(self):
        """REV-25 Z4 (2): the collector reads gw_dnsru with the hot sets — its tick after the first apply opens the gate
        once kaskad-gw-dnsru runs (``update_map`` fills only a set it has read)."""
        from kaskad.gw import collect
        st = self.ru_state()
        nft.apply(st, self.w.runner)
        self.assertEqual(self.w.nft.elements(net.DNSRU), [])
        pid(False, 4300)
        collect.tick(self.w.runner)
        self.assertEqual(self.w.nft.elements(net.DNSRU), ["53"])


def tr_left():
    from kaskad.i18n import tr
    return tr("gw_net.verify.dnsru_left")


def tr_of(key, **kw):
    from kaskad.i18n import tr
    return tr(key, **kw)


class LifeTest(RulesGwCase):
    """apply / stop / remove / the watchdog; a failure never takes the DNS of its people away."""

    def setUp(self):
        super().setUp()
        self.st = self.ru_state()

    def apply(self, st=None):
        return dns.apply(st or self.st, self.w.runner, via_pool=True, direct=False)

    def test_apply_writes_and_starts_it_only_while_wanted(self):
        res = self.apply()
        self.assertEqual(res["ru"]["port"], 5394)
        self.assertTrue(gsys.unit_active(self.w.runner, dns.UNIT_RU))
        self.assertIn("--conf-file=%s\n" % dns.conf_path_ru(), self.read("/etc/systemd/system/kaskad-gw-dnsru.service"))
        self.assertIn("server=/", self.read("/etc/kaskad/gw/dnsmasq-ru.conf"))
        self.assertFalse(self.apply()["ru"]["changed"])                           # idempotent: no restart
        st = self.scenario(save=False)                                            # nobody «Россия напрямую»
        res = dns.apply(st, self.w.runner, via_pool=True, direct=False)
        self.assertTrue(res["changed"])
        self.assertNotIn("ru", res)
        self.assertFalse(os.path.exists(self.path("/etc/systemd/system/kaskad-gw-dnsru.service")))
        self.assertFalse(os.path.exists(self.path("/etc/kaskad/gw/dnsmasq-ru.conf")))

    def test_the_main_configs_are_those_of_3_3_7_24(self):
        if OLD_DNS is None:
            self.skipTest("no git history of %s" % REL_24)
        norm_dns = lambda s: (s.replace("cache-size=4096\ndns-forward-max=1024\n", "cache-size=1000\n")
                              .replace("server=%s\n" % POOL2, ""))
        new_txt, new_rl = dns.text_of(self.st, True, True)
        self.assertEqual((norm_dns(new_txt), new_rl), OLD_DNS.text_of(self.st, True, True))
        self.assertEqual(norm_dns(dns.direct_text_of(self.st, True)), OLD_DNS.direct_text_of(self.st, True))
        self.assertEqual(dns.unit_text("/usr/sbin/dnsmasq"), OLD_DNS.unit_text("/usr/sbin/dnsmasq"))
        self.assertEqual(dns.unit_text("/usr/sbin/dnsmasq", True), OLD_DNS.unit_text("/usr/sbin/dnsmasq", True))

    def test_stop_and_remove(self):
        self.apply()
        dns.stop(self.w.runner)
        u = self.w.sysd.units[dns.UNIT_RU]
        self.assertEqual((u["active"], u["enabled"]), (False, False))
        dns.remove(self.w.runner)
        self.assertFalse(os.path.exists(self.path("/etc/systemd/system/kaskad-gw-dnsru.service")))
        self.assertFalse(os.path.exists(self.path("/etc/kaskad/gw/dnsmasq-ru.conf")))

    def test_a_failure_is_said_never_raised(self):
        real = dns._start

        def start(runner, dnsmasq, restart, direct=False, aaaa=False, ru=False):
            if ru:
                raise dns.KaskadError("port 5394 busy")
            return real(runner, dnsmasq, restart, direct, aaaa, ru)
        with mock.patch.object(dns, "_start", start):
            res = self.apply()
        self.assertEqual(res["ru"]["error"], "port 5394 busy")
        self.assertEqual(dns.ru_error(res), "port 5394 busy")
        self.assertTrue(gsys.unit_active(self.w.runner, dns.UNIT))                # kaskad-dns runs as before
        self.assertFalse(dns.live_ru())                                           # the gate stays closed

    def test_the_watchdog_restarts_it_and_takes_a_leftover(self):
        self.apply()
        self.w.sysd.units[dns.UNIT_RU]["active"] = False
        ops.check(self.st, self.w.runner, repair=True)
        self.assertTrue(gsys.unit_active(self.w.runner, dns.UNIT_RU))
        st = self.scenario(save=False)                                            # not wanted any more, still there
        dns.check(st, self.w.runner, repair=True)
        self.assertFalse(os.path.exists(self.path("/etc/systemd/system/kaskad-gw-dnsru.service")))

    def test_the_watchdog_writes_it_again_while_wanted(self):
        """REV-25 P1: wanted and its unit gone (lost; an apply that failed before writing it) — the watchdog says it in
        the words of «Россия напрямую» and writes it again with what kaskad-dns has (the pool, filter-AAAA)."""
        self.apply()
        unit = self.path("/etc/systemd/system/kaskad-gw-dnsru.service")
        conf = self.read("/etc/kaskad/gw/dnsmasq-ru.conf")
        os.unlink(unit)
        os.unlink(self.path("/etc/kaskad/gw/dnsmasq-ru.conf"))
        probs = dns.check(self.st, self.w.runner, repair=False)
        self.assertEqual([p["detail"] for p in probs], [tr_of("gw_dns.gone_ru", units=dns.UNIT_RU)])
        self.assertFalse(os.path.exists(unit))                                    # told only, without repair
        probs = dns.check(self.st, self.w.runner, repair=True)
        self.assertTrue(probs[0]["repaired"])
        self.assertTrue(os.path.exists(unit))
        self.assertTrue(gsys.unit_active(self.w.runner, dns.UNIT_RU))
        self.assertEqual(self.read("/etc/kaskad/gw/dnsmasq-ru.conf"), conf)         # the same config as the apply's
        self.assertEqual(dns.check(self.st, self.w.runner, repair=True), [])

    def test_its_repair_line_is_not_silenced_by_another_one(self):
        """T-25 P1-1 (stand: the unit deleted, written again, no line in kaskad.log): the watchdog says a repair once
        per key and hour (netcheck ``_Stamps``) — another DNS repair in that hour (here: of 3.1.0, key ``gw_dns``) no
        longer takes the line of kaskad-gw-dnsru written again."""
        from kaskad import netcheck
        self.apply()
        stamps = netcheck._Stamps()
        t0 = 1790000000.0
        stamps.log(dns.LOG_STALE, "GW repair: another DNS repair", t0)
        kinds = []

        def log(kind, text):
            kinds.append(kind)
            stamps.log(kind, text, t0 + 1200)                                    # 20 min later, as on the stand
        os.unlink(self.path("/etc/systemd/system/kaskad-gw-dnsru.service"))
        self.assertTrue(dns.check(self.st, self.w.runner, repair=True, log=log)[0]["repaired"])
        self.assertEqual(kinds, [dns.LOG_RU])
        self.assertIn("GW repair: " + tr_of("gw_dns.gone_ru", units=dns.UNIT_RU), self.read("/var/log/kaskad.log"))

    def test_after_an_update_it_is_the_updates_work_not_a_repair(self):
        """T-25 U-1 (stand: «GW repair: нет службы DNS для «Россия напрямую»…» right after a normal update): the watchdog
        may run between the new code and the update's ``gw apply``; then its unit is written as the planned work of the
        update — the line «NET после обновления…» says it, no repair line of its own. Later, the same version: a real
        repair, said (its key unused by the update)."""
        import json
        import kaskad
        from kaskad import netcheck, util
        nft.apply(self.st, self.w.runner)
        self.apply()
        unit = self.path("/etc/systemd/system/kaskad-gw-dnsru.service")
        gone = "GW repair: " + tr_of("gw_dns.gone_ru", units=dns.UNIT_RU)
        t = [1790000000.0]
        with mock.patch.object(netcheck, "_now", lambda: t[0]):
            os.unlink(unit)                                                      # the new version wants it, no apply yet
            util.atomic_write(nft.applied_file(), json.dumps({"version": "3.2.0"}), 0o600)      # the old code's table
            self.w.nft.drop_rule("gw_dns", 0)
            netcheck.check(self.w.runner, repair=True)
            log = self.read("/var/log/kaskad.log")
            self.assertIn("NET после обновления (3.2.0 → %s)" % kaskad.__version__, log)
            self.assertTrue(os.path.exists(unit))                                # written all the same
            self.assertNotIn(gone, log)
            t[0] += 1200
            os.unlink(unit)                                                      # lost later: a repair, said
            netcheck.check(self.w.runner, repair=True)
            self.assertTrue(os.path.exists(unit))
            self.assertIn(gone, self.read("/var/log/kaskad.log"))

    def test_gw_apply_says_its_failure(self):
        """REV-25 Z4 (7): ``gw apply`` warns when kaskad-gw-dnsru did not start (never raised)."""
        from kaskad import secrets
        real = dns._start

        def start(runner, dnsmasq, restart, direct=False, aaaa=False, ru=False):
            if ru:
                raise dns.KaskadError("port 5394 busy")
            return real(runner, dnsmasq, restart, direct, aaaa, ru)
        with mock.patch.object(dns, "_start", start):
            res = ops._apply(state.load(), secrets.load(), self.w.runner, probe=False)
        self.assertIn("port 5394 busy", res.get("warnings") or [])

    def test_probe_names_a_foreign_listener_on_its_port(self):
        """REV-25 Z4 (8): ``gw probe`` says it when 5394 is taken while kaskad-gw-dnsru is there."""
        self.write("/etc/systemd/system/kaskad-gw-dnsru.service", "[Unit]\n", 0o644)
        self.w.ss = ('udp   UNCONN 0      0            0.0.0.0:5394       0.0.0.0:*    users:(("adguardhome",pid=900,fd=12))\n')
        out = dns.probe(self.w.runner, self.st)
        self.assertEqual([l["port"] for l in out["busy_ru"]], [5394])
        self.assertIn("5394", out["warning"])
        self.w.ss = ""
        self.assertNotIn("busy_ru", dns.probe(self.w.runner, self.st))


class FlowsTest(RulesGwCase):
    """A person who leaves «Россия напрямую»: their flows to kaskad-gw-dnsru go (the DNAT is per flow)."""

    def setUp(self):
        super().setUp()
        self.st = self.ru_state()
        nft.apply(self.st, self.w.runner)
        self.write("/etc/systemd/system/kaskad-gw-dnsru.service", "[Unit]\n", 0o644)

    def test_only_the_flows_of_who_left(self):
        rd = self.w.nft.elements(net.RD)
        self.assertEqual(rd, ["10.77.1.10", "10.77.1.12"])
        ct = self.w.conntrack
        ct.port_flows = {("10.77.1.10", "udp", "5394"): 2, ("10.77.1.11", "udp", "5394"): 1,
                         ("10.77.1.11", "tcp", "5394"): 1}
        n = net.flush_direct_dns(self.w.runner, self.st, net.map_elems(nft.read_live(self.w.runner)))
        self.assertEqual(n, 2)
        self.assertEqual(sorted(ct.port_flows), [("10.77.1.10", "udp", "5394")])

    def test_a_change_of_gw_rd_alone_sweeps_them(self):
        self.w.conntrack.port_flows = {("10.77.1.10", "udp", "5394"): 1}
        self.st["gateway"]["users"][0]["rules"] = "all_exit"
        self.st["gateway"]["devices"][1]["rules"] = "ru_direct"                   # still wanted: someone else
        state.save(self.st)
        st = state.load()
        self.assertTrue(net.update_map(self.w.runner, st))
        self.assertEqual(self.w.conntrack.port_flows, {})

    def test_the_table_unreadable_all_go(self):
        self.w.conntrack.port_flows = {("10.77.1.10", "udp", "5394"): 1}
        with mock.patch.object(net, "ru_live", lambda runner: None):
            net.flush_direct_dns(self.w.runner, self.st, {})
        self.assertEqual(self.w.conntrack.port_flows, {})

    def test_the_flows_to_the_twin_of_who_left(self):
        """REV-25 Z4 (6): IPv6 of the devices on — the flows to kaskad-gw-dnsru6 (5395) of a source no more «Россия
        напрямую» go too (``flush_dns6`` gets the split); those of who stays are kept."""
        self.w.conntrack.port_flows = {("10.77.1.10", "udp", "5395"): 1, ("10.77.1.11", "udp", "5395"): 1}
        with mock.patch.object(v6net, "on", lambda st: True), \
                mock.patch.object(v6net, "conf", lambda st: {"dns6": False}):
            net.flush_direct_dns(self.w.runner, self.st, net.map_elems(nft.read_live(self.w.runner)))
        self.assertEqual(sorted(self.w.conntrack.port_flows), [("10.77.1.10", "udp", "5395")])

    def test_no_unit_no_conntrack_for_it(self):
        os.unlink(self.path("/etc/systemd/system/kaskad-gw-dnsru.service"))
        del self.w.conntrack.calls[:]
        net.flush_direct_dns(self.w.runner, self.st, {})
        self.assertFalse([c for c in self.w.conntrack.calls if "5394" in c])

    def test_the_gate_closing_takes_every_flow_to_the_dead_port(self):
        """T-25 10-1: kaskad-gw-dnsru dead, the collector empties gw_dnsru — the flows to 5394 and 5395 go at once (a
        client asking from one source port stayed on the dead port until the restart); those to kaskad-dns stay."""
        pid(False, 4300)
        self.assertTrue(net.update_map(self.w.runner, self.st))                   # opened
        ct = self.w.conntrack
        ct.port_flows = {("10.77.1.10", "udp", "5394"): 2, ("10.77.1.12", "tcp", "5394"): 1,
                         ("10.77.1.12", "udp", "5395"): 1, ("10.77.1.11", "udp", "5354"): 1}
        del ct.calls[:]
        os.unlink(paths.P(dns.PID_FILE_RU))                                       # crashed: closed by the next tick
        self.assertTrue(net.update_map(self.w.runner, self.st))
        self.assertEqual(self.w.nft.elements(net.DNSRU), [])
        self.assertEqual(ct.port_flows, {("10.77.1.11", "udp", "5354"): 1})
        self.assertIn(["-D", "-p", "udp", "--reply-port-src", "5394", "--orig-port-dst", "53"], ct.calls)
        self.assertIn(["-D", "-p", "udp", "--reply-port-src", "5395", "--orig-port-dst", "53"], ct.calls)
        del ct.calls[:]
        self.assertFalse(net.update_map(self.w.runner, self.st))                  # closed already: no conntrack run
        self.assertEqual(ct.calls, [])

    def test_the_gate_opening_moves_the_people_of_russia_directly(self):
        """T-25 10-1, the other way: the gate open again — the flows to kaskad-dns of who is «Россия напрямую» go (the
        next query takes 5394), those of everyone else stay."""
        ct = self.w.conntrack
        ct.port_flows = {("10.77.1.10", "udp", "5354"): 1, ("10.77.1.11", "udp", "5354"): 1,
                         ("10.77.1.12", "tcp", "5354"): 1}
        pid(False, 4300)
        self.assertTrue(net.update_map(self.w.runner, self.st))
        self.assertEqual(self.w.nft.elements(net.DNSRU), ["53"])
        self.assertEqual(ct.port_flows, {("10.77.1.11", "udp", "5354"): 1})

    def test_the_gate_closing_keeps_a_client_connection_to_port_5394(self):
        """REV-25-dns-2 №1: the gate closing deletes the DNATed queries (orig dport 53) only — a client's own
        connection to a remote host on port 5394/5395 keeps its entry (its NAT mapping)."""
        pid(False, 4300)
        self.assertTrue(net.update_map(self.w.runner, self.st))                   # opened
        ct = self.w.conntrack
        ct.port_flows = {("10.77.1.10", "udp", "5394"): 1, ("10.77.1.12", "tcp", "5395"): 1}
        ct.remote_flows = {("10.77.1.11", "udp", "5394"): 1, ("10.77.1.10", "tcp", "5395"): 1}
        os.unlink(paths.P(dns.PID_FILE_RU))
        self.assertTrue(net.update_map(self.w.runner, self.st))                   # closed
        self.assertEqual(ct.port_flows, {})
        self.assertEqual(ct.remote_flows, {("10.77.1.11", "udp", "5394"): 1, ("10.77.1.10", "tcp", "5395"): 1})

    def test_the_gate_opening_keeps_a_client_connection_to_port_5354(self):
        """REV-25-dns-2 №1, the opened side: a «Россия напрямую» client's own connection to a remote host on 5354 stays;
        its DNATed query flow to kaskad-dns goes."""
        ct = self.w.conntrack
        ct.port_flows = {("10.77.1.10", "udp", "5354"): 1}
        ct.remote_flows = {("10.77.1.10", "udp", "5354"): 1}
        pid(False, 4300)
        self.assertTrue(net.update_map(self.w.runner, self.st))
        self.assertEqual(ct.port_flows, {})
        self.assertEqual(ct.remote_flows, {("10.77.1.10", "udp", "5354"): 1})

    def test_a_person_made_russia_directly_while_the_gate_is_open(self):
        """REV-25-dns-2 №2: the gate already open, a person switched to «Россия напрямую» (gw_rd changes, the gate
        does not) — their query flows to kaskad-dns go; those of who left stay on kaskad-dns."""
        pid(False, 4300)
        self.assertTrue(net.update_map(self.w.runner, self.st))                   # opened
        ct = self.w.conntrack
        ct.port_flows = {("10.77.1.11", "udp", "5354"): 1, ("10.77.1.10", "udp", "5354"): 1}
        self.st["gateway"]["users"][0]["rules"] = "all_exit"
        self.st["gateway"]["devices"][1]["rules"] = "ru_direct"
        state.save(self.st)
        self.assertTrue(net.update_map(self.w.runner, state.load()))
        rd = self.w.nft.elements(net.RD)
        self.assertIn("10.77.1.11", rd)
        self.assertNotIn("10.77.1.10", rd)
        self.assertEqual(ct.port_flows, {("10.77.1.10", "udp", "5354"): 1})

    def test_the_gate_closed_nothing_moves_to_it(self):
        """REV-25-dns-2 №2: the gate closed — a «Россия напрямую» person asks kaskad-dns by design; a change of the map
        leaves their flows there (the gate is read only when such a flow is there)."""
        ct = self.w.conntrack
        ct.port_flows = {("10.77.1.10", "udp", "5354"): 1}
        self.assertEqual(net.flush_direct_dns(self.w.runner, self.st, {}), 0)
        self.assertEqual(ct.port_flows, {("10.77.1.10", "udp", "5354"): 1})

    def test_a_full_apply_that_opens_the_gate_moves_them(self):
        """REV-25-dns-2 №2: ``gw apply`` opens the gate through the full table (not the collector's turn) — the query
        flows to kaskad-dns of the «Россия напрямую» people go there too (``flush_direct_dns``)."""
        from kaskad import secrets
        ct = self.w.conntrack
        ct.port_flows = {("10.77.1.10", "udp", "5354"): 1, ("10.77.1.11", "udp", "5354"): 1}
        pid(False, 4300)
        with mock.patch.object(net, "flush_dnsru_gate", lambda *a: self.fail("not the collector's turn")):
            ops._apply(state.load(), secrets.load(), self.w.runner, probe=False)
        self.assertEqual(self.w.nft.elements(net.DNSRU), ["53"])
        self.assertEqual(ct.port_flows, {("10.77.1.11", "udp", "5354"): 1})


class TwinTest(V6Case):
    """IPv6 of the devices on: kaskad-gw-dnsru6 for gw_aaaa, in their block before its catch-all; off — it goes."""

    def setUp(self):
        super().setUp()
        self._p = [mock.patch.object(rapply, "groups", lambda *a, **kw: dict(GROUPS)),
                   mock.patch.object(rapply, "kernel_clients", lambda *a, **kw: True),
                   mock.patch.object(rapply, "ready", lambda *a, **kw: True)]
        for p in self._p:
            p.start()

    def tearDown(self):
        for p in self._p:
            p.stop()
        super().tearDown()

    def test_the_twin_lives_with_ipv6_and_its_rules_sit_in_the_aaaa_block(self):
        st = self.v6_on(save=False)
        res = dns.apply(st, self.w.runner, via_pool=True, direct=True)
        self.assertEqual(res["aaaa"]["ports"], [5374, 5384, 5395])
        self.assertTrue(gsys.unit_active(self.w.runner, dns.UNIT_RU6))
        self.assertNotIn("filter-AAAA", self.read("/etc/kaskad/gw/dnsmasq-ru6.conf"))
        self.assertTrue(dns.active6(self.w.runner))                               # V5 is never held up by the twin
        st = self.v6_on(save=False, dns6=True)
        p = dict(net.plan(st), rx={"10.77.1.11": exits.MARK_DIRECT})
        rs = net.dns_dnat_rules(st, p)
        six = [i for i, r in enumerate(rs) if "@gw_aaaa" in r]
        ru6 = [i for i, r in enumerate(rs) if ":5395" in r]
        catch = [i for i, r in enumerate(rs) if "@gw_aaaa" in r and ":5374" in r]
        self.assertEqual(len(ru6), 4)
        self.assertTrue(set(ru6) <= set(six) and max(ru6) < min(catch))
        self.assertTrue(all(re.search(r"dport @gw_dnsru ", rs[i]) for i in ru6))
        self.assertIn(5395, v6net.dns_ports(st, p))
        st = self.scenario(save=False)                                            # IPv6 off
        dns.apply(st, self.w.runner, via_pool=True, direct=True)
        self.assertFalse(os.path.exists(self.path("/etc/systemd/system/kaskad-gw-dnsru6.service")))
        self.assertFalse(os.path.exists(self.path("/etc/kaskad/gw/dnsmasq-ru6.conf")))
        self.assertTrue(gsys.unit_active(self.w.runner, dns.UNIT_RU))             # the one of IPv4 stays

    def test_the_ports_of_v6net_are_those_of_dns(self):
        self.assertEqual(dns.PORT_RU6, v6net.DNS6_PORT_RU)

    def test_the_plan_waits_for_the_twin(self):
        """REV-25 Z4 (1): with the DNAT of gw_aaaa (IPv6 on, dns6) ``net.plan`` asks for the twin too — kaskad-gw-dnsru
        alone running never opens the gate (gw_aaaa devices would be sent to a dead 5395)."""
        st = self.v6_on(save=False, dns6=True)
        pid(False, 4300)
        p = net.plan(st)
        self.assertIs(p["dnsru"], False)
        self.assertEqual(net.dnsru_elems(p), [])
        pid(True, 4301)
        self.assertEqual(net.dnsru_elems(net.plan(st)), ["53"])
        st = self.v6_on(save=False)                                               # IPv6 on, no DNAT of gw_aaaa yet
        os.unlink(paths.P(dns.PID_FILE_RU6))
        self.assertEqual(net.dnsru_elems(net.plan(st)), ["53"])

    def test_the_watchdog_brings_the_twin_back(self):
        """REV-25 Z4 (3, 4) and P2: the twin's unit gone — said in the words of «Россия напрямую» and written again;
        down — restarted."""
        st = self.v6_on()
        dns.apply(st, self.w.runner, via_pool=True, direct=True)
        unit = self.path("/etc/systemd/system/kaskad-gw-dnsru6.service")
        os.unlink(unit)
        probs = dns.check(st, self.w.runner, repair=True)
        self.assertEqual([p["detail"] for p in probs], [tr_of("gw_dns.gone_ru", units=dns.UNIT_RU6)])
        self.assertNotIn("AAAA", probs[0]["detail"])
        self.assertTrue(probs[0]["repaired"])
        self.assertTrue(os.path.exists(unit))
        self.assertTrue(gsys.unit_active(self.w.runner, dns.UNIT_RU6))
        os.unlink(self.path("/etc/systemd/system/kaskad-gw-dns6.service"))        # with a V6T one: both said
        detail = dns.check(st, self.w.runner, repair=False)[0]["detail"]
        self.assertIn(tr_of("gw_dns.gone6", units=dns.UNIT6), detail)
        self.assertNotIn(dns.UNIT_RU6, detail)
        dns.check(st, self.w.runner, repair=True)
        self.w.sysd.units[dns.UNIT_RU6]["active"] = False
        dns.check(st, self.w.runner, repair=True)
        self.assertTrue(gsys.unit_active(self.w.runner, dns.UNIT_RU6))

    def test_the_twins_repairs_have_their_own_log_keys(self):
        """T-25 P1-1: the twin of «Россия напрямую» alone — its own key; with a twin of V6T — the key of V6T."""
        st = self.v6_on()
        dns.apply(st, self.w.runner, via_pool=True, direct=True)
        kinds = []
        os.unlink(self.path("/etc/systemd/system/kaskad-gw-dnsru6.service"))
        dns.check(st, self.w.runner, repair=True, log=lambda kind, text: kinds.append(kind))
        os.unlink(self.path("/etc/systemd/system/kaskad-gw-dns6.service"))
        os.unlink(self.path("/etc/systemd/system/kaskad-gw-dnsru6.service"))
        dns.check(st, self.w.runner, repair=True, log=lambda kind, text: kinds.append(kind))
        self.assertEqual(kinds, [dns.LOG_RU6, dns.LOG_6])
        self.assertEqual(len({dns.LOG_STALE, dns.LOG_RU, dns.LOG_6, dns.LOG_RU6}), 4)

    def test_stop_takes_the_twin_too(self):
        """REV-25 Z4 (5): ``gw stop`` stops the twin too."""
        st = self.v6_on()
        dns.apply(st, self.w.runner, via_pool=True, direct=True)
        self.assertTrue(gsys.unit_active(self.w.runner, dns.UNIT_RU6))
        dns.stop(self.w.runner)
        self.assertFalse(gsys.unit_active(self.w.runner, dns.UNIT_RU6))

    def test_its_twin_port_closed_while_its_unit_is_there(self):
        """REV-25 Z2: nobody «Россия напрямую», the twin's unit still there — 5395 stays closed with the V6T ones."""
        with mock.patch.object(rapply, "kernel_clients", lambda *a, **kw: False):
            st = self.v6_on(save=False, dns6=True)
            self.assertFalse(dns.ru_wanted(st))
            self.assertEqual(v6net.dns_ports(st, net.plan(st)), [5374, 5384])
            self.write("/etc/systemd/system/kaskad-gw-dnsru6.service", "[Unit]\n", 0o644)
            self.assertEqual(v6net.dns_ports(st, net.plan(st)), [5374, 5384, 5395])
            self.assertIn("ip daddr 10.77.0.1 meta l4proto { tcp, udp } th dport { 5354, 5364, 5374, 5384, 5395 } drop",
                          dict(net.rules(st))["gw_pre"])


class V6BytesTest(V6Case):
    """REV-25 Z4: IPv6 of the devices on (with the DNAT of gw_aaaa), nobody «Россия напрямую» — gw_dns, the ports and
    the whole table are those of 3.3.7.24, with ITS net and v6net both (old net alone would call today's v6net)."""

    def test_byte_for_byte_3_3_7_24_with_ipv6_on(self):
        old_v6 = oldcode.load("v6net", REL_24)
        if OLD_NET is None or old_v6 is None:
            self.skipTest("no git history of %s" % REL_24)
        st = self.v6_on(dns6=True)
        self.assertFalse(dns.ru_wanted(st))
        p = net.plan(st)
        self.assertEqual(v6net.dns_rules(st, p), old_v6.dns_rules(st))
        self.assertTrue(v6net.dns_rules(st, p))
        self.assertEqual(v6net.dns_ports(st, p), old_v6.dns_ports(st))
        orig = nft.sections
        new_full = nft.render_full(st)
        with mock.patch.object(OLD_NET, "v6net", old_v6), \
                mock.patch.object(nft, "sections", lambda: [OLD_NET.SECTION if s is net.SECTION else s for s in orig()]):
            old_full = nft.render_full(st)
        self.assertEqual(norm_ru_plain(new_full), old_full)
        self.assertIn("@gw_aaaa", new_full)


if __name__ == "__main__":
    unittest.main()
