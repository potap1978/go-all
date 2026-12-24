"""V6T, test 10 (SPEC-V6T §11, §6, Р-6, Зм-8): the two dnsmasq without filter-AAAA. Off — not a file, not a command
of them, the IPv4 DNS byte for byte; on — kaskad-gw-dns6 (5374, the pool only) and kaskad-gw-dnsdirect6 (5384, as
dnsdirect) run all the time, without filter-AAAA, the nftset lines with ``6#ip6#kaskad6#…`` only in them; the DNAT of
gw_aaaa goes ahead of the old one and only once both run (``dns6``); off after on and ``remove`` take them away,
``stop`` stops them, the watchdog sees one down; a failure of theirs leaves the IPv4 DNS as it is."""

import os
from unittest import mock

from kaskad import util
from kaskad.errors import KaskadError
from kaskad.gw import dns, net, v6net
from kaskad.gw import sys as gsys
from kaskad.rules import apply as rules_apply
from tests.gw.v6t_case import V6Case

GROUPS = {"block": ["ads.example"], "force": ["video.example"], "direct": ["shop.example"], "missing": []}
V4_CONFS = ("/etc/kaskad/gw/dnsmasq.conf", "/etc/kaskad/gw/dnsmasq-direct.conf")
V6_CONFS = ("/etc/kaskad/gw/dnsmasq6.conf", "/etc/kaskad/gw/dnsmasq-direct6.conf")


class Case(V6Case):
    def setUp(self):
        super().setUp()
        self._lists = [mock.patch.object(rules_apply, "groups", lambda *a, **kw: dict(GROUPS)),
                       mock.patch.object(rules_apply, "kernel_clients", lambda *a, **kw: True),
                       mock.patch.object(rules_apply, "ready", lambda *a, **kw: True),
                       # 3.3.7.25: the pair of V6T alone here — kaskad-gw-dnsru and its twin: tests/gw/test_dns_ru.py
                       mock.patch.object(dns, "ru_wanted", lambda *a, **kw: False)]
        for p in self._lists:
            p.start()

    def tearDown(self):
        for p in self._lists:
            p.stop()
        super().tearDown()

    def apply(self, st):
        return dns.apply(st, self.w.runner, via_pool=True, direct=True)

    def text(self, rel):
        return self.read(rel) if os.path.exists(self.path(rel)) else None

    def units6(self):
        return [u for u in (dns.UNIT6, dns.UNIT_DIRECT6) if os.path.exists(gsys.unit_path(u))]

    def cmds6(self):
        return [c for c, _ in self.w.runner.calls if any("dns6" in str(x) or "direct6" in str(x) for x in c)]


class NamesTest(Case):
    def test_the_names_of_v6net(self):
        self.assertEqual((dns.UNIT6, dns.UNIT_DIRECT6), v6net.DNS6_UNITS)
        self.assertEqual((dns.PORT6, dns.PORT_DIRECT6), (v6net.DNS6_PORT, v6net.DNS6_PORT_DIRECT))


class OffTest(Case):
    def test_off_nothing_of_them(self):
        ref = None
        for rec in (None, {"on": False}, {"on": True, "mid": "0" * 16}):
            st = self.scenario(save=False)
            if rec is not None:
                st["gateway"]["v6"] = rec
            del self.w.runner.calls[:]
            res = self.apply(st)
            self.assertNotIn("aaaa", res)
            self.assertEqual(self.units6(), [])
            self.assertEqual([self.text(p) for p in V6_CONFS], [None, None])
            self.assertEqual(self.cmds6(), [])
            got = [self.text(p) for p in V4_CONFS]
            ref = got if ref is None else ref
            self.assertEqual(got, ref)

    def test_the_lines_of_the_old_two_stay(self):
        st = self.scenario(save=False)
        plain = rules_apply.dnsmasq_lines(st)
        self.assertEqual(rules_apply.dnsmasq_lines(st, aaaa=False), plain)
        self.assertFalse([ln for ln in plain if "6#" in ln])
        self.assertIn("nftset=/video.example/4#ip#kaskad#gw_force", plain)


class OnTest(Case):
    def test_both_run_without_filter_aaaa(self):
        off = self.scenario(save=False)
        self.apply(off)
        v4_off = [self.text(p) for p in V4_CONFS]
        st = self.v6_on(save=False)
        res = self.apply(st)
        self.assertEqual(res["aaaa"], {"changed": True, "ports": [5374, 5384]})
        self.assertEqual([self.text(p) for p in V4_CONFS], v4_off)                    # the old two as they were
        for p in V4_CONFS:
            self.assertIn("\nfilter-AAAA\n", self.text(p))
        pool6, direct6 = [self.text(p) for p in V6_CONFS]
        for text, port in ((pool6, 5374), (direct6, 5384)):
            self.assertNotIn("filter-AAAA", text)
            self.assertIn("\nport=%d\n" % port, text)
            self.assertIn("\nlisten-address=10.77.0.1\n", text)
            self.assertIn("\nbind-interfaces\n", text)
        self.assertEqual([ln for ln in pool6.splitlines() if ln.startswith("server=")],
                         ["server=127.0.0.1#10853", "server=127.0.0.1#10855"])
        self.assertIn("\nstrict-order\n", direct6)
        self.assertEqual([ln for ln in direct6.splitlines() if ln.startswith("server=")][:2],
                         ["server=127.0.0.1#10853", "server=127.0.0.1#10855"])
        self.assertTrue(dns.active6(self.w.runner))
        for u, conf, pid in ((dns.UNIT6, V6_CONFS[0], dns.PID_FILE6), (dns.UNIT_DIRECT6, V6_CONFS[1], dns.PID_FILE_DIRECT6)):
            unit = self.read("/etc/systemd/system/" + u)
            self.assertIn("PIDFile=%s\n" % pid, unit)
            self.assertIn("--conf-file=%s\n" % self.path(conf), unit)
            self.assertIn("Type=forking\n", unit)
        self.assertEqual(self.apply(st)["aaaa"]["changed"], False)                     # the same again: no restart

    def test_nftset_of_ipv6_only_in_them(self):
        self.apply(self.v6_on(save=False))
        for p in V4_CONFS:
            self.assertNotIn("6#ip6#kaskad6#", self.text(p))
        for p in V6_CONFS:
            t = self.text(p)
            self.assertIn("nftset=/video.example/4#ip#kaskad#gw_force,6#ip6#kaskad6#gw_force6\n", t)
            self.assertIn("nftset=/shop.example/4#ip#kaskad#gw_ru_dns,6#ip6#kaskad6#gw_ru_dns6\n", t)
            self.assertIn("address=/ads.example/\n", t)

    def test_the_dnat_ahead_and_only_once_both_run(self):
        st = self.v6_on(save=False)
        self.assertEqual(v6net.dns_rules(st), [])                                     # dns6 not yet: no DNAT to them
        self.assertFalse(dns.active6(self.w.runner))
        self.apply(st)
        self.assertTrue(dns.active6(self.w.runner))
        st = self.v6_on(save=False, dns6=True)                                         # V5 writes it after active6
        rules = net.dns_dnat_rules(st)
        six = [i for i, r in enumerate(rules) if "@gw_aaaa" in r]
        old = [i for i, r in enumerate(rules) if "@gw_aaaa" not in r and "dnat to" in r]
        self.assertEqual(len(six), 4)
        self.assertTrue(max(six) < min(old), rules)
        self.assertTrue(all(":5384" in rules[i] for i in six[:2]) and all(":5374" in rules[i] for i in six[2:]))


class LifeTest(Case):
    def setUp(self):
        super().setUp()
        self.st = self.v6_on(save=False)
        self.apply(self.st)
        self.assertEqual(self.units6(), [dns.UNIT6, dns.UNIT_DIRECT6])

    def test_off_after_on_takes_them_away(self):
        st = self.scenario(save=False)
        res = self.apply(st)
        self.assertTrue(res["changed"])
        self.assertEqual(self.units6(), [])
        self.assertEqual([self.text(p) for p in V6_CONFS], [None, None])
        self.assertFalse(gsys.unit_active(self.w.runner, dns.UNIT6))

    def test_remove_takes_all_four(self):
        dns.remove(self.w.runner)
        for u in (dns.UNIT, dns.UNIT_DIRECT, dns.UNIT6, dns.UNIT_DIRECT6):
            self.assertFalse(os.path.exists(gsys.unit_path(u)), u)
        for p in V4_CONFS + V6_CONFS:
            self.assertIsNone(self.text(p), p)

    def test_stop_stops_them(self):
        dns.stop(self.w.runner)
        for u in (dns.UNIT6, dns.UNIT_DIRECT6):
            self.assertEqual((self.w.sysd.units[u]["active"], self.w.sysd.units[u]["enabled"]), (False, False))

    def test_the_watchdog_sees_one_down_and_restarts_it(self):
        self.w.sysd.units[dns.UNIT_DIRECT6]["active"] = False
        probs = dns.check(self.st, self.w.runner)
        self.assertTrue([p for p in probs if dns.UNIT_DIRECT6 in p["detail"] and not p["repaired"]], probs)
        self.assertFalse(dns.active6(self.w.runner))
        probs = dns.check(self.st, self.w.runner, repair=True)
        self.assertTrue([p for p in probs if dns.UNIT_DIRECT6 in p["detail"] and p["repaired"]], probs)
        self.assertTrue(dns.active6(self.w.runner))

    def test_the_watchdog_never_restarts_them_while_off(self):
        st = self.scenario(save=False)
        self.w.sysd.units[dns.UNIT6]["active"] = False
        self.assertEqual([p for p in dns.check(st, self.w.runner) if "dns6" in p["detail"]], [])
        dns.check(st, self.w.runner, repair=True)                                      # leftovers of a switch-off go
        self.assertEqual(self.units6(), [])
        self.assertFalse(gsys.unit_active(self.w.runner, dns.UNIT6))

    def test_a_failure_of_theirs_leaves_the_ipv4_dns(self):
        real = dns._start

        def start(runner, dnsmasq, restart, direct=False, aaaa=False):
            if aaaa:
                raise KaskadError("port 5374 busy")
            return real(runner, dnsmasq, restart, direct=direct)
        with mock.patch.object(dns, "_start", start), mock.patch.object(util, "log_action") as log:
            res = dns.apply(self.st, self.w.runner, via_pool=True, direct=True)
        self.assertEqual(res["aaaa"]["error"], "port 5374 busy")
        self.assertEqual(res["port"], dns.PORT)
        self.assertEqual(res["direct"]["port"], dns.PORT_DIRECT)
        self.assertTrue(log.called)


class AliveTest(Case):
    """REV-3317-V6T-V4 З-4: the DNAT of gw_aaaa leads only to dnsmasq that run NOW — gw_aaaa is empty while one of
    them does not (stopped, failed, removed by a short «off», refused), the IPv4 DNS of every device stays; the
    watchdog writes a unit that went back and starts it."""

    def pids(self, *which):
        """The pid files of the dnsmasq of AAAA (``which``: False — kaskad-gw-dns6, True — the direct one) and their
        processes in /proc with our config on the command line."""
        from kaskad import paths
        for i, direct in enumerate(which):
            _, _, pid, conf = dns._inst(direct, True)
            n = 4100 + i
            self.write(pid, "%d\n" % n)
            p = paths.P("/proc/%d/cmdline" % n)
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, "wb") as f:
                f.write(b"/usr/sbin/dnsmasq\0--conf-file=" + conf.encode() + b"\0")

    def test_live6_by_the_pid_files_and_proc(self):
        self.assertFalse(dns.live6())
        self.pids(False)
        self.assertFalse(dns.live6())                                             # one of two
        self.pids(False, True)
        self.assertTrue(dns.live6())
        from kaskad import paths
        with open(paths.P("/proc/4101/cmdline"), "wb") as f:
            f.write(b"/usr/bin/sleep\0" + b"100\0")                               # the pid of another program
        self.assertFalse(dns.live6())
        self.write(dns.PID_FILE_DIRECT6, "garbage\n")
        self.assertFalse(dns.live6())

    def test_gw_aaaa_empty_while_one_does_not_run(self):
        from kaskad import nft
        st = self.v6_on(dns6=True)
        self.probes(self.fresh(self.vid))
        self.pids(False, True)
        nft.apply(st, self.w.runner)
        self.assertEqual(self.w.nft.elements("gw_aaaa"), ["10.77.1.12"])
        dnat = net.dns_dnat_rules(st)
        os.unlink(self.path(dns.PID_FILE6))                                       # kaskad-gw-dns6 stopped
        v6net.forget()
        self.assertTrue(net.update_map(self.w.runner, st))
        self.assertEqual(self.w.nft.elements("gw_aaaa"), [])                      # nobody is sent to it
        self.assertEqual(net.dns_dnat_rules(st), dnat)                            # the IPv4 DNS as it was
        self.pids(False, True)
        v6net.forget()
        net.update_map(self.w.runner, st)
        self.assertEqual(self.w.nft.elements("gw_aaaa"), ["10.77.1.12"])

    def test_the_watchdog_writes_a_unit_gone_again(self):
        st = self.v6_on(save=False, dns6=True)
        self.apply(st)
        gsys.remove_unit(self.w.runner, dns.UNIT6)                              # a short «off» took it away
        probs = [p for p in dns.check(st, self.w.runner) if "dns6" in p["detail"]]
        self.assertEqual([(p["repaired"], "kaskad-gw-dns6.service" in p["detail"]) for p in probs], [(False, True)])
        self.assertNotIn(dns.UNIT6, self.units6())
        probs = [p for p in dns.check(st, self.w.runner, repair=True) if "dns6" in p["detail"]]
        self.assertEqual([p["repaired"] for p in probs], [True])
        self.assertEqual(self.units6(), [dns.UNIT6, dns.UNIT_DIRECT6])
        self.assertTrue(dns.active6(self.w.runner))
        self.assertIn("server=127.0.0.1#10853\n", self.text(V6_CONFS[0]))        # the upstream of kaskad-dns
