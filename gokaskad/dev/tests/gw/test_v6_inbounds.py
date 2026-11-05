"""V6T, test 8 (k3/handoff/SPEC-V6T-2026-11-02.md §11, §7.2; Р-8, Р-14, И-3, И-5, И-9, Зм-2, Зм-4, REV-V1 З-3): the
inbounds with IPv6 of the devices — the real adapters on the real core, a fake server (tests/gw/tunnel_fakes.Node).

* WireGuard/AmneziaWG: ``ADDR6`` in env, ``/128`` of the peer, ``Address`` of the client; the unit follows the env ON
  DISK; ADDR6 coming, going, failing — no restart; the soft mark ``v6``; MTU < 1280 — no address, no AAAA;
* OpenVPN (С-1): ``server-ipv6`` while given, after ``off`` and with ``off: [openvpn]`` (``sticky``); ``block-ipv6`` in
  the .ovpn while off, excluded, before ``sticky``, without an address — absent only while IPv6 is given; a push line
  changing cuts nobody; given once and no IPv6 on the server now — the cut of the server (``block-ipv6`` and a pushed
  IPv6 of the tunnel, REV-3317-V6T-V3 №2);
* OpenConnect and IKEv2: the prefix of V6T while given, the capture of V0 else; the updown of IKEv2 under /bin/sh;
* ``hooks``: the leases of IPv6 apart (one session per device), a foreign address refused, down A → up B with the same
  IPv6 — B's mark at once, the old owner's «Россия» gone;
* off — what the tree of V2 (ccc34c23, ``git show``) renders, byte for byte (И-5).
"""

import copy
import json
import os
import subprocess
import sys
import time
import unittest
from unittest import mock

from kaskad import nft, paths, state, util
from kaskad.errors import KaskadError
from tests.fakes_gw import register_dummies
from tests.gw.test_v6cap import MID, ipv6_on, no_ipv6, old_module, put
from tests.gw.tunnel_case import PARAMS, device, gw_state, key
from tests.gw.tunnel_fakes import Node
from tests.gw.v6t_case import V6Case
from tests.helpers import RootCase

BASE = "ccc34c23"                       # dev-17v6 after V2: the inbounds of before V3
OWN = "fd12:3456:789a::/48"             # a prefix of one's own (not the one of the capture)
IP = "/usr/sbin/ip"

INBOUNDS = {
    "wg": {"enabled": True, "port": 51820, "subnet": "10.77.1.0/24"},
    "awg1": {"enabled": True, "port": 41001, "subnet": "10.77.2.0/24", "line": "1.5", "params": dict(PARAMS["1.5"])},
    "openvpn": {"enabled": True, "udp_port": 1194, "tcp_port": 1443},
    "ocserv": {"enabled": True, "port": 4443},
}


def devices():
    return [
        device("d-a", "Телефон", "ios", ["wg", "awg1", "openvpn", "ocserv"], login="dev-a",
               ips={"wg": "10.77.1.10", "awg1": "10.77.2.10", "ovpn_u": "10.77.9.10", "ovpn_t": "10.77.10.10",
                    "ocserv": "10.77.11.10"}),
        device("d-b", "Роутер", "mikrotik", ["wg", "openvpn"], kind="router", login="dev-b",
               ips={"wg": "10.77.1.11", "ovpn_u": "10.77.9.11", "ovpn_t": "10.77.10.11"}),
    ]


SEC = {"wg.server.private": key("srv-wg"), "awg1.server.private": key("srv-awg1"),
       "dev.d-a.wg.private": key("a-wg"), "dev.d-a.wg.psk": key("a-psk"),
       "dev.d-b.wg.private": key("b-wg"), "dev.d-b.wg.psk": key("b-psk"),
       "dev.d-a.awg1.private": key("a-awg1"), "dev.d-a.awg1.psk": key("a-psk1"),
       "dev.d-a.password": "PhonePass2345", "dev.d-b.password": "RouterPass6789"}


class InCase(RootCase):
    maxDiff = None

    def setUp(self):
        super().setUp()
        from kaskad.gw import registry, v6net
        registry.load()
        registry.reset()
        self.addCleanup(registry.reset)
        self.registry, self.v6net = registry, v6net
        v6net.forget()
        put("/etc/machine-id", MID + "\n")
        ipv6_on()
        self.node = Node()
        self.runner = self.node.runner
        self.ip6, self.ip6_fail = [], None
        self.runner._handlers.insert(0, ([IP, "-6", "address"], self._ip6))
        self.st = gw_state(INBOUNDS, devices())
        self.sec = dict(SEC)

    def tearDown(self):
        self.assertEqual(self.runner.unmatched, [])
        super().tearDown()

    def _ip6(self, argv, input):
        self.ip6.append(argv[3:])
        if self.ip6_fail and argv[3] == "replace":
            return 2, "", self.ip6_fail
        return 0, "", ""

    def ad(self, kind):
        return self.registry.get(kind)

    def on(self, st=None, **kw):
        st = self.st if st is None else st
        rec = {"on": True, "mid": self.v6net.mid_here()}
        rec.update(kw)
        st["gateway"]["v6"] = rec
        return st

    def off(self, st=None, **kw):
        st = self.st if st is None else st
        st["gateway"]["v6"] = dict({"on": False, "mid": self.v6net.mid_here()}, **kw)
        return st

    def dev(self, dev_id, st=None):
        return [d for d in (st or self.st)["gateway"]["devices"] if d["id"] == dev_id][0]

    def a6(self, ip4, pfx=None):
        return self.v6net.addr6(self.st, ip4, pfx)

    def text(self, files, tail):
        return [t for p, (t, _) in files.items() if p.endswith(tail)][0]

    def installed(self, kind):
        from kaskad.gw.inbounds import tunnel
        ad = self.ad(kind)
        tunnel.install_units(self.runner, ad.unit_texts(self.runner))
        return ad

    def forget_calls(self):
        self.runner.calls[:] = []
        self.node.sysd.calls[:] = []
        self.ip6[:] = []

    def marks(self):
        from kaskad.gw import reissue
        return reissue.load()


def off_states(t):
    """(name, state) of IPv6 of the devices off — each a fresh copy of ``t.st`` (as tests/gw/test_v6_offbytes)."""
    mid = t.v6net.mid_here()
    for name, rec in (("none", None), ("on_false", {"on": False, "mid": mid}),
                      ("on_false_full", {"on": False, "mid": mid, "prefix": OWN, "off": ["wg"], "dns6": True}),
                      ("restored", {"on": True, "mid": "0123456789abcdef"}), ("no_mid", {"on": True}),
                      ("bad", {"on": "yes", "mid": mid})):
        st = copy.deepcopy(t.st)
        if rec is not None:
            st["gateway"]["v6"] = rec
        yield name, st


# ── WireGuard and AmneziaWG ───────────────────────────────────────────────────

class WgOnTest(InCase):
    def test_env_peers_and_the_client(self):
        self.on()
        wg = self.ad("wg")
        files = wg.render(self.st, self.sec)
        p = self.v6net.prefix(self.st)
        self.assertEqual(self.text(files, "/wg/env").splitlines()[-1], "ADDR6=%s" % self.v6net.node6("wg", pfx=p))
        self.assertTrue(self.text(files, "/wg/env").endswith(":100::1/64\n"))
        conf = self.text(files, "kgw-wg.conf")
        a, b = self.a6("10.77.1.10"), self.a6("10.77.1.11")
        self.assertTrue(a.endswith(":100::10") and b.endswith(":100::11"))
        self.assertIn("AllowedIPs = 10.77.1.10/32, %s/128\n" % a, conf)
        self.assertIn("AllowedIPs = 10.77.1.11/32, %s/128\n" % b, conf)
        peers = json.loads(self.text(files, "/wg/peers.json"))
        self.assertEqual(sorted(v["ip"] for v in peers.values()), ["10.77.1.10", "10.77.1.11"])   # IPv4 only
        lines = wg.client_conf(wg.client_data(self.st, self.sec, self.dev("d-a"))).splitlines()
        self.assertEqual(lines[1], "Address = 10.77.1.10/32, %s/128" % a)
        self.assertIn("AllowedIPs = 0.0.0.0/0, ::/0", lines)                  # as before
        res = wg.issue(self.st, self.sec, self.dev("d-b"), "mikrotik")       # MikroTik: the script is IPv4 only
        rsc = [it for it in res["items"] if (it.get("filename") or "").endswith(".rsc")][0]
        self.assertNotIn("::", rsc["body"].replace("::/0", ""))

    def test_awg_server_and_client(self):
        self.on()
        awg = self.ad("awg1")
        files = awg.render(self.st, self.sec)
        a = self.a6("10.77.2.10")
        self.assertTrue(a.endswith(":200::10"))
        self.assertIn("AllowedIPs = 10.77.2.10/32, %s/128\n" % a, self.text(files, "kgw-awg1.conf"))
        self.assertIn("AllowedIPs = 10.77.2.10/32, %s/128\n" % a, self.text(files, "kgw-awg1.sync.conf"))
        self.assertIn("ADDR6=%s\n" % self.v6net.node6("awg1", st=self.st), self.text(files, "/awg1/env"))
        res = awg.issue(self.st, self.sec, self.dev("d-a"), "linux")
        confs = [it["body"] for it in res["items"] if it["format"] == "conf"]
        confs += [it["body"][0] for it in res["items"] if it["format"] == "qr" and len(it["body"]) == 1]
        self.assertTrue(confs)
        for conf in confs:                                             # the file and the QR of the file
            self.assertIn("Address = 10.77.2.10/32, %s/128\n" % a, conf)

    def test_the_unit_follows_the_env_on_disk(self):
        for kind, prefix in (("wg", "ExecStart"), ("awg1", "ExecStartPost")):
            ad = self.ad(kind)
            no6 = ad.unit_texts(self.runner)[ad.unit]
            self.assertNotIn("ADDR6", no6)                                     # no env yet
            self.on()
            from kaskad.gw.inbounds import tunnel
            tunnel.write_files(ad.render(self.st, self.sec))
            lines = ad.unit_texts(self.runner)[ad.unit].splitlines()
            want = "%s=-%s -6 address replace ${ADDR6} dev kgw-%s" % (prefix, IP, kind)
            self.assertIn(want, lines)
            self.assertEqual(lines.index(want), lines.index("%s=%s link set dev kgw-%s mtu ${MTU} up" % (prefix, IP, kind)) + 1)
            self.assertEqual([ln for ln in lines if ln != want], no6.splitlines())   # that line alone
            self.off()
            tunnel.write_files(ad.render(self.st, self.sec))
            self.assertEqual(ad.unit_texts(self.runner)[ad.unit], no6)           # off: the unit of before

    def test_the_kernel_unit_of_awg_too(self):
        awg = self.ad("awg1")
        self.on()
        from kaskad.gw.inbounds import tunnel
        tunnel.write_files(awg.render(self.st, self.sec))
        text = awg.unit_texts(self.runner, mode="kernel")[awg.unit]
        self.assertIn("ExecStart=-%s -6 address replace ${ADDR6} dev kgw-awg1\n" % IP, text)

    def test_mtu_below_1280_no_address_no_aaaa(self):
        """Зм-2: the server MTU below 1280 (a reissue «с меньшим MTU» left 1200) — the protocol has no IPv6."""
        self.st["gateway"]["inbounds"]["wg"]["mtu"] = 1200
        self.on()
        self.assertEqual(self.v6net.kind_why(self.st, "wg"), "mtu")
        wg = self.ad("wg")
        files = wg.render(self.st, self.sec)
        self.assertNotIn("ADDR6", self.text(files, "/wg/env"))
        self.assertNotIn("::", self.text(files, "kgw-wg.conf"))
        self.assertNotIn("::", wg.client_conf(wg.client_data(self.st, self.sec, self.dev("d-a"))).split("AllowedIPs")[0])
        p6 = self.v6net.plan6(self.st, {"elems": {"10.77.1.10": 0x201, "10.77.1.11": 0x201}, "vless": []})
        self.assertEqual((p6["elems6"], p6["aaaa"]), ({}, []))
        self.assertNotIn("wg", p6["kinds"])


class WgApplyTest(InCase):
    def started(self, kind="wg"):
        ad = self.installed(kind)
        self.assertEqual(ad.apply(self.st, self.sec, self.runner)["action"], "started")
        self.node.sysd.u(ad.unit)["active"] = True
        self.forget_calls()
        return ad

    def test_switch_on_and_off_without_a_restart(self):
        wg = self.started()
        self.on()
        res = wg.apply(self.st, self.sec, self.runner)
        self.assertEqual(res["action"], "synced")
        self.assertNotIn("restart", self.node.sysd.verbs(wg.unit))
        node = self.v6net.node6("wg", st=self.st)
        self.assertEqual(self.ip6, [["replace", node, "dev", "kgw-wg"]])
        self.assertIn("${ADDR6}", self.read_unit(wg))                           # for the next start
        self.assertFalse(os.path.exists(os.path.join(paths.gw_dir(), "restarts.json")))
        self.forget_calls()
        self.assertEqual(wg.apply(self.st, self.sec, self.runner)["action"], "unchanged")   # nothing flaps
        self.assertEqual(self.ip6, [])
        self.off()
        res = wg.apply(self.st, self.sec, self.runner)
        self.assertEqual(res["action"], "synced")
        self.assertNotIn("restart", self.node.sysd.verbs(wg.unit))
        self.assertEqual(self.ip6, [["del", node, "dev", "kgw-wg"]])
        self.assertNotIn("ADDR6", self.read_unit(wg))

    def read_unit(self, ad):
        from kaskad.gw.inbounds import tunnel
        return util.read_text(tunnel.unit_file(ad.unit))

    def test_a_new_prefix_moves_the_address_live(self):
        wg = self.started()
        self.on()
        wg.apply(self.st, self.sec, self.runner)
        old = self.v6net.node6("wg", st=self.st)
        self.forget_calls()
        self.on(prefix=OWN)
        self.assertEqual(wg.apply(self.st, self.sec, self.runner)["action"], "synced")
        self.assertEqual(self.ip6, [["replace", "fd12:3456:789a:100::1/64", "dev", "kgw-wg"], ["del", old, "dev", "kgw-wg"]])
        self.assertNotIn("restart", self.node.sysd.verbs(wg.unit))

    def test_the_mtu_and_addr6_at_once_mtu_first(self):
        wg = self.started()
        self.st["gateway"]["inbounds"]["wg"]["mtu"] = 1200       # 1200: no IPv6; then back to 1280 with IPv6
        self.on()
        wg.apply(self.st, self.sec, self.runner)
        self.assertEqual(self.ip6, [])
        self.forget_calls()
        self.st["gateway"]["inbounds"]["wg"]["mtu"] = 1280
        self.assertEqual(wg.apply(self.st, self.sec, self.runner)["action"], "synced")
        mtu = [i for i, (a, _) in enumerate(self.runner.calls) if a[1:3] == ["link", "set"]]
        six = [i for i, (a, _) in enumerate(self.runner.calls) if a[1:3] == ["-6", "address"]]
        self.assertTrue(mtu and six and mtu[0] < six[0])
        self.assertNotIn("restart", self.node.sysd.verbs(wg.unit))

    def test_a_failed_address_is_no_restart(self):
        wg = self.started()
        self.on()
        self.ip6_fail = "RTNETLINK answers: Permission denied"
        res = wg.apply(self.st, self.sec, self.runner)
        self.assertEqual(res["action"], "synced")
        self.assertNotIn("restart", self.node.sysd.verbs(wg.unit))
        with open(paths.log(), encoding="utf-8") as f:
            self.assertIn("IPv6 устройств этого входа закрыт, IPv4 работает", f.read())

    def test_an_address_change_of_ipv4_still_restarts(self):
        wg = self.started()
        self.on()
        wg.apply(self.st, self.sec, self.runner)
        self.forget_calls()
        self.st["gateway"]["inbounds"]["wg"]["subnet"] = "10.77.1.0/25"
        wg.apply(self.st, self.sec, self.runner)
        self.assertIn("restart", self.node.sysd.verbs(wg.unit))

    def test_the_soft_mark_v6_once_ipv6_comes(self):
        wg = self.installed("wg")
        self.on()
        wg.apply(self.st, self.sec, self.runner)               # the first apply of a new inbound: nothing was issued
        self.assertEqual(self.marks(), {})
        self.off()
        wg.apply(self.st, self.sec, self.runner)
        self.assertEqual(self.marks(), {})                     # IPv6 going — no mark
        self.on()
        wg.apply(self.st, self.sec, self.runner)
        got = self.marks()["wg"]
        self.assertEqual(sorted(got), ["d-a", "d-b"])
        self.assertEqual((got["d-a"]["what"], got["d-a"]["hard"]), (["v6"], False))
        from kaskad.gw import mtu as gwmtu
        self.assertEqual(gwmtu.waiting(self.st), {})           # soft: not «не подключится»

    def given(self, kind, dev_id):
        """«Выдали» as the issue with ``mark`` does (ops.mark_given: the marks off, issued.json written). The state
        on disk: reissue.json keeps only the marks of the devices it has."""
        from kaskad.gw import ops
        state.save(self.st)
        ops.mark_given(kind, dev_id, el={}, st=self.st)

    def test_the_soft_mark_v6_only_without_ipv6_in_the_file(self):
        """REV-3317-V6T-V3 №3: on → issued (IPv6 in the file) → off → on: no mark for the file with IPv6 of this
        prefix; off takes «v6» away (the other reasons stay); another prefix — the file's IPv6 is old: marked."""
        from kaskad.gw import issued, reissue
        wg = self.installed("wg")
        self.on()
        wg.apply(self.st, self.sec, self.runner)
        self.off()
        wg.apply(self.st, self.sec, self.runner)
        self.on()
        wg.apply(self.st, self.sec, self.runner)                # the files of before have no IPv6: both marked
        self.assertEqual(sorted(self.marks()["wg"]), ["d-a", "d-b"])
        conf = wg.issue(self.st, self.sec, self.dev("d-a"), "linux")["items"][0]["body"]
        self.assertIn("/32, %s/128" % self.a6("10.77.1.10", self.v6net.prefix(self.st)), conf)
        self.given("wg", "d-a")
        self.assertEqual(issued.load()["d-a"]["wg"]["v6"], self.v6net.prefix(self.st))
        self.assertEqual(sorted(self.marks()["wg"]), ["d-b"])           # the issue took d-a's mark only
        reissue.mark("wg", ["d-b"], ["mtu"], False, st=self.st)
        self.off()
        wg.apply(self.st, self.sec, self.runner)                # IPv6 gone: «v6» off, «mtu» of d-b stays
        self.assertEqual(list(self.marks()["wg"]), ["d-b"])
        self.assertEqual(self.marks()["wg"]["d-b"]["what"], ["mtu"])
        self.assertEqual(sorted(self.marks()["wg"]["d-b"]["at"]), ["mtu"])
        self.on()
        wg.apply(self.st, self.sec, self.runner)                # on again: d-a's file has this IPv6 — no mark
        self.assertEqual(sorted(self.marks()["wg"]), ["d-b"])
        self.assertEqual(self.marks()["wg"]["d-b"]["what"], ["mtu", "v6"])
        self.on(prefix=OWN)
        wg.apply(self.st, self.sec, self.runner)                # another prefix: d-a's IPv6 is the old one
        self.assertEqual(self.marks()["wg"]["d-a"]["what"], ["v6"])

    def test_the_records_of_v5_on_off_on_never_double_a_mark(self):
        """REV-3317-V6T-V3 №3 through V5: the records ``v6net.switch`` writes (``_record``: ``dns6`` false, the prefix
        and ``mid`` kept) — on, off, on, off, on: «v6» only for the files without IPv6, once each; off takes it away."""
        wg = self.installed("wg")

        class Quiet(object):                                        # ``_record`` checks the prefix against the node
            def run(self, argv, **kw):
                return type("R", (), {"ok": True, "out": "", "err": "", "rc": 0})()

        def put(on_):
            self.st["gateway"]["v6"] = self.v6net._record(self.st, Quiet(), on_, None, None)
            wg.apply(self.st, self.sec, self.runner)
        put(False)                                                  # the inbound runs, IPv6 off
        put(True)
        pfx = self.v6net.prefix(self.st)
        self.assertEqual(sorted(self.marks()["wg"]), ["d-a", "d-b"])
        for _ in range(2):
            put(False)
            self.assertEqual(self.marks().get("wg") or {}, {})
            self.assertEqual(self.v6net.prefix(self.st), pfx)
            put(True)
            self.assertEqual(dict((d, m["what"]) for d, m in self.marks()["wg"].items()),
                             {"d-a": ["v6"], "d-b": ["v6"]})

    def test_awg_switch_on_without_a_restart(self):
        awg = self.started("awg1")
        self.on()
        self.assertEqual(awg.apply(self.st, self.sec, self.runner)["action"], "synced")
        self.assertNotIn("restart", self.node.sysd.verbs(awg.unit))
        self.assertEqual(self.ip6, [["replace", self.v6net.node6("awg1", st=self.st), "dev", "kgw-awg1"]])


class WgOffBytesTest(InCase):
    """И-5: off — the files and the unit of the tree of V2, byte for byte."""

    def old(self):
        wg = old_module("wg", BASE)
        if wg is None:
            self.skipTest("no git history: %s" % BASE)
        with mock.patch.dict(sys.modules, {"kaskad.gw.inbounds.wg": wg}):
            awg = old_module("awg", BASE)
        self.addCleanup(self.registry.reset)
        return {"wg": wg.WgInbound(), "awg1": awg.Awg1Inbound()}

    def test_render_units_and_issue(self):
        old = self.old()
        from kaskad.gw.inbounds import tunnel
        for name, st in off_states(self):
            for kind in ("wg", "awg1"):
                new = self.ad(kind)
                self.assertEqual(new.render(st, self.sec), old[kind].render(st, self.sec), (name, kind))
                tunnel.write_files(new.render(st, self.sec))
                self.assertEqual(new.unit_texts(self.runner), old[kind].unit_texts(self.runner), (name, kind))
                for p in ("ios", "linux", "mikrotik"):
                    self.assertEqual(new.issue(st, self.sec, self.dev("d-a", st), p),
                                     old[kind].issue(st, self.sec, self.dev("d-a", st), p), (name, kind, p))
        self.on()
        self.st["gateway"]["inbounds"]["wg"]["mtu"] = 1200            # on, but MTU < 1280: wg as before
        self.assertEqual(self.ad("wg").render(self.st, self.sec), old["wg"].render(self.st, self.sec))
        no_ipv6("all")                                                 # on, but the server without IPv6
        self.assertEqual(self.ad("awg1").render(self.st, self.sec), old["awg1"].render(self.st, self.sec))

    def test_apply_calls_the_same(self):
        old = self.old()
        for name, st in off_states(self):
            got = {}
            for who, ad in (("old", old["wg"]), ("new", self.ad("wg"))):
                RootCase.tearDown(self)
                RootCase.setUp(self)
                put("/etc/machine-id", MID + "\n")
                ipv6_on()
                self.node = Node()
                self.runner = self.node.runner
                from kaskad.gw.inbounds import tunnel
                tunnel.install_units(self.runner, ad.unit_texts(self.runner))
                ad.apply(st, self.sec, self.runner)
                self.node.sysd.u(ad.unit)["active"] = True
                ad.apply(st, self.sec, self.runner)
                got[who] = [a for a, _ in self.runner.calls]
            self.assertEqual(got["new"], got["old"], name)


# ── OpenVPN ───────────────────────────────────────────────────────────────────

class OvpnCase(InCase):
    def ready(self, st=None):
        ov = self.ad("openvpn")
        ov.prepare(self.st if st is None else st, self.sec, self.runner)
        return ov

    def conf(self, inst="udp", st=None):
        ov = self.ad("openvpn")
        return [ln for ln in ov.render(st or self.st, self.sec)[ov.conf_path(inst)][0].splitlines()]

    def ccd(self, inst, dev_id, st=None):
        ov = self.ad("openvpn")
        return ov.render(st or self.st, self.sec)[os.path.join(ov.ccd_dir(inst), dev_id)][0]

    def ovpn(self, dev_id="d-a", st=None):
        st = st or self.st
        return self.ad("openvpn").issue(st, self.sec, self.dev(dev_id, st), "linux")["items"][0]["body"].splitlines()


class OvpnTest(OvpnCase):
    def test_given_server_ccd_and_the_ovpn(self):
        self.ready()
        self.on()
        self.assertIn("block-ipv6", self.ovpn())                      # before prepare: sticky not written yet
        self.ready()
        self.assertEqual(self.st["gateway"]["v6"]["sticky"], ["openvpn"])
        p = self.v6net.prefix(self.st)
        for inst, pool, nn in (("udp", "ovpn_u", "900"), ("tcp", "ovpn_t", "a00")):
            lines = self.conf(inst)
            want = "server-ipv6 %s" % self.v6net.sub6(pool, pfx=p)
            self.assertTrue(want.endswith(":%s::/64" % nn))
            self.assertEqual(lines.index(want), [i for i, ln in enumerate(lines) if ln.startswith("server ")][0] + 1)
            self.assertIn('push "redirect-gateway def1 ipv6"', lines)
        a, node = self.a6("10.77.9.10"), self.v6net.node6("ovpn_u", st=self.st).split("/")[0]
        self.assertEqual(self.ccd("udp", "d-a"), "ifconfig-push 10.77.9.10 255.255.255.0\n"
                                                 "ifconfig-ipv6-push %s/64 %s\n" % (a, node))
        self.assertTrue(node.endswith(":900::1") and a.endswith(":900::10"))
        self.assertIn(self.a6("10.77.10.10") + "/64", self.ccd("tcp", "d-a"))
        lines = self.ovpn()
        self.assertNotIn("block-ipv6", lines)                         # И-9: given now
        self.assertNotIn("ignore-unknown-option block-ipv6", lines)
        self.assertEqual(lines[-1 - lines[::-1].index("verb 3")], "verb 3")

    def test_sticky_server_ipv6_after_off_and_excluded(self):
        self.on()
        self.ready()
        for how in ("off", "excluded", "bad"):
            if how == "off":
                self.off(sticky=["openvpn"])
            elif how == "excluded":
                self.on(sticky=["openvpn"], off=["openvpn"])
            else:
                self.st["gateway"]["v6"] = {"on": "yes", "sticky": ["openvpn"]}
            self.assertTrue(any(ln.startswith("server-ipv6 ") for ln in self.conf("udp")), how)
            self.assertTrue(any(ln.startswith("server-ipv6 ") for ln in self.conf("tcp")), how)
            self.assertNotIn("ipv6", self.ccd("udp", "d-a"), how)       # no push: the pool's own address dies at the node
            self.assertIn("block-ipv6", self.ovpn(), how)               # С-1
        no_ipv6("kernel")
        self.assertFalse(any(ln.startswith("server-ipv6") for ln in self.conf("udp")))   # no IPv6 at all: it must start
        self.assertIn("block-ipv6", self.ovpn())

    def test_no_ipv6_on_the_server_it_cuts_itself(self):
        """REV-3317-V6T-V3 №2 (Р-14, С-1): IPv6 was given, then the server has none (ipv6.disable=1, disable_ipv6=1 on
        all/default) — no server-ipv6 (OpenVPN would not start), yet a .ovpn issued without block-ipv6 must not send
        IPv6 past the tunnel: the server pushes an IPv6 of the tunnel and answers IPv6 «no route» itself."""
        self.on()
        self.ready()
        self.assertNotIn("block-ipv6", self.ovpn())                  # this file lives on the device without it
        p = self.v6net.prefix(self.st)
        for how in ("kernel", "noproc", "all", "default"):
            no_ipv6(how)
            for rec in ("on", "off", "excluded"):
                if rec == "off":
                    self.off(sticky=["openvpn"])
                elif rec == "excluded":
                    self.on(sticky=["openvpn"], off=["openvpn"])
                else:
                    self.on(sticky=["openvpn"])
                for inst, nn in (("udp", "900"), ("tcp", "a00")):
                    lines, at = self.conf(inst), (how, rec, inst)
                    self.assertFalse(any(ln.startswith("server-ipv6") for ln in lines), at)
                    i = lines.index("block-ipv6")
                    self.assertEqual(lines[i - 1], "ignore-unknown-option block-ipv6", at)
                    want = 'push "ifconfig-ipv6 %s:%s::2/64 %s:%s::1"' % (p.split("::")[0], nn, p.split("::")[0], nn)
                    self.assertEqual(lines[i + 1], want, at)
                    self.assertIn('push "redirect-gateway def1 ipv6"', lines, at)
                    self.assertNotIn("ipv6", self.ccd(inst, "d-a"), at)      # no address of the device: nothing routed
                self.assertIn("block-ipv6", self.ovpn(), (how, rec))          # a new file: as before
        ipv6_on()
        self.on(sticky=["openvpn"])
        lines = self.conf("udp")
        self.assertIn("server-ipv6 %s" % self.v6net.sub6("ovpn_u", pfx=p), lines)   # IPv6 back: server-ipv6, no cut
        self.assertFalse([ln for ln in lines if "block-ipv6" in ln or "ifconfig-ipv6" in ln])
        no_ipv6("kernel")
        self.st["gateway"]["v6"] = {"on": True, "mid": self.v6net.mid_here()}       # never given (no sticky): no cut
        self.assertFalse([ln for ln in self.conf("udp") if "ipv6" in ln and "redirect" not in ln])

    def test_block_ipv6_without_an_address_in_an_instance(self):
        self.on()
        self.ready()
        self.dev("d-a")["ips"].pop("ovpn_t")
        self.assertIn("block-ipv6", self.ovpn())

    def test_never_given_no_line(self):
        self.ready()
        for name, st in off_states(self):
            self.assertFalse(any("ipv6" in ln and "redirect" not in ln for ln in self.conf("udp", st)), name)
            self.assertIn("block-ipv6", self.ovpn(st=st), name)


class OvpnApplyTest(OvpnCase):
    def test_the_push_alone_cuts_nobody_and_marks(self):
        ov = self.installed("openvpn")
        ov.apply(self.st, self.sec, self.runner)
        for inst in ("udp", "tcp"):
            self.node.sysd.u(ov.unit(inst))["active"] = True
        kicked = []
        ov.kick = lambda inst, cns: kicked.append((inst, list(cns))) or []
        self.on()
        res = ov.apply(self.st, self.sec, self.runner)               # the first time: server-ipv6 — one restart
        self.assertEqual(res["action"], {"udp": "restarted", "tcp": "restarted"})
        self.assertEqual(sorted(self.marks()["openvpn"]), ["d-a", "d-b"])
        self.assertEqual(self.marks()["openvpn"]["d-a"]["what"], ["v6"])
        self.off(sticky=["openvpn"])
        self.forget_calls()
        res = ov.apply(self.st, self.sec, self.runner)               # off: server-ipv6 stays — no restart, no cut
        self.assertEqual(res["action"], {"udp": "unchanged", "tcp": "unchanged"})
        self.assertEqual([k for k in kicked if k[1]], [])
        self.assertNotIn("restart", self.node.sysd.verbs(ov.unit("udp")))
        self.on(sticky=["openvpn"])
        res = ov.apply(self.st, self.sec, self.runner)               # on again: the push only
        self.assertEqual(res["action"], {"udp": "unchanged", "tcp": "unchanged"})
        self.assertEqual([k for k in kicked if k[1]], [])
        self.dev("d-a")["ips"]["ovpn_u"] = "10.77.9.20"               # IPv4 moved — cut as before
        res = ov.apply(self.st, self.sec, self.runner)
        self.assertEqual(res["action"]["udp"], "cut d-a")


    def test_the_soft_mark_only_for_a_file_with_block_ipv6(self):
        """REV-3317-V6T-V3 №3: the .ovpn issued while IPv6 was given (no block-ipv6) gets no mark when the push comes
        back; the push gone — «v6» off the marks."""
        from kaskad.gw import issued, ops
        ov = self.installed("openvpn")
        ov.apply(self.st, self.sec, self.runner)
        ov.kick = lambda inst, cns: []
        self.on()
        ov.apply(self.st, self.sec, self.runner)
        self.assertEqual(sorted(self.marks()["openvpn"]), ["d-a", "d-b"])
        self.assertNotIn("block-ipv6", self.ovpn())
        state.save(self.st)                                          # reissue.json keeps the devices of the state
        ops.mark_given("openvpn", "d-a", el={}, st=self.st)
        self.assertEqual(issued.load()["d-a"]["openvpn"]["v6"], self.v6net.prefix(self.st))
        self.assertEqual(sorted(self.marks()["openvpn"]), ["d-b"])
        self.off(sticky=["openvpn"])
        ov.apply(self.st, self.sec, self.runner)                     # the push gone: d-b's «v6» too
        self.assertEqual(self.marks(), {})
        self.on(sticky=["openvpn"])
        ov.apply(self.st, self.sec, self.runner)
        self.assertEqual(sorted(self.marks()["openvpn"]), ["d-b"])    # d-a's file lets IPv6 in already


class OvpnOffBytesTest(OvpnCase):
    def test_render_issue_as_the_tree_of_v2(self):
        old = old_module("openvpn", BASE)
        if old is None:
            self.skipTest("no git history: %s" % BASE)
        self.addCleanup(self.registry.reset)
        old = old.OpenVpnInbound()
        self.ready()
        for name, st in off_states(self):
            self.assertEqual(self.ad("openvpn").render(st, self.sec), old.render(st, self.sec), name)
            for p in ("linux", "windows", "ios"):
                self.assertEqual(self.ad("openvpn").issue(st, self.sec, self.dev("d-a", st), p),
                                 old.issue(st, self.sec, self.dev("d-a", st), p), (name, p))
            self.assertEqual(self.ad("openvpn").unit_texts(self.runner), old.unit_texts(self.runner))


# ── OpenConnect ───────────────────────────────────────────────────────────────

class OcTest(InCase):
    def users(self, st=None):
        oc = self.ad("ocserv")
        oc.prepare(st or self.st, self.sec, self.runner)
        files = oc.render(st or self.st, self.sec)
        return oc, files

    def test_given_prefix_of_v6t_and_explicit_ipv6(self):
        self.on(prefix=OWN)
        oc, files = self.users()
        conf = files[oc.path("ocserv.conf")][0].splitlines()
        self.assertIn("ipv6-network = fd12:3456:789a:b00::/64", conf)
        self.assertIn("ipv6-subnet-prefix = 128", conf)
        user = files[os.path.join(oc.users_dir(), "dev-a")][0]
        self.assertEqual(user, "# device d-a\nexplicit-ipv4 = 10.77.11.10\nexplicit-ipv6 = fd12:3456:789a:b00::10\n")
        self.assertEqual(self.v6net.addr6(self.st, "10.77.11.10"), "fd12:3456:789a:b00::10")   # the one gw_route6 has

    def test_not_given_the_capture_of_v0(self):
        from kaskad.gw import v6cap
        for how in ("off", "excluded"):
            if how == "off":
                self.off(prefix=OWN)
            else:
                self.on(prefix=OWN, off=["ocserv"])
            oc, files = self.users()
            self.assertIn("ipv6-network = %s" % v6cap.oc_network(), files[oc.path("ocserv.conf")][0], how)
            self.assertNotIn("explicit-ipv6", files[os.path.join(oc.users_dir(), "dev-a")][0], how)

    def test_off_as_the_tree_of_v2(self):
        old = old_module("ocserv", BASE)
        if old is None:
            self.skipTest("no git history: %s" % BASE)
        self.addCleanup(self.registry.reset)
        old = old.OcservInbound()
        self.users()
        for name, st in off_states(self):
            self.assertEqual(self.ad("ocserv").render(st, self.sec), old.render(st, self.sec), name)

    def test_explicit_ipv6_alone_cuts_nobody(self):
        oc = self.installed("ocserv")
        oc.apply(self.st, self.sec, self.runner)
        self.node.sysd.u(oc.unit_texts(self.runner) and "kaskad-gw-ocserv.service")["active"] = True
        self.on(prefix=OWN)
        res = oc.apply(self.st, self.sec, self.runner)               # ipv6-network moved: a reload, no cut
        self.assertEqual(res["action"], "reloaded")
        self.assertEqual(self.node.disconnects, [])
        self.on()                                                    # the default prefix: the network back
        oc.apply(self.st, self.sec, self.runner)
        self.assertEqual(self.node.disconnects, [])
        self.dev("d-a")["ips"]["ocserv"] = "10.77.11.20"               # IPv4 moved — cut as before
        self.assertIn("cut dev-a", oc.apply(self.st, self.sec, self.runner)["action"])


# ── IKEv2 ─────────────────────────────────────────────────────────────────────

class IkeTest(InCase):
    def setUp(self):
        super().setUp()
        self.st["gateway"]["inbounds"]["ikev2"] = {"enabled": True}
        self.dev("d-a")["access"].append("ikev2")
        self.st["gateway"]["host"] = "203.0.113.10"
        from kaskad.gw.inbounds import ipsec
        self.ips = ipsec

    def test_pool_and_updown_while_given(self):
        self.on(prefix=OWN)
        self.assertEqual(self.ips.pool6(self.st), "fd12:3456:789a:800::1:0/112")
        self.assertEqual(self.ips.pool6(self.st), self.v6net.ikev2_pool6(self.st))
        text = self.ips.updown_text(self.st)
        lines = text.splitlines()
        body = lines[lines.index('case "$PLUTO_VERB" in') + 1:lines.index("esac")]
        self.assertTrue(body[0].startswith("    up-client-v6|up-host-v6) [ -n \"$ip6\" ] && timeout 10 "))
        self.assertIn('gw hook ikev2 up "$id" "$ip6"', body[0])
        self.assertTrue(body[1].startswith("    down-client-v6|down-host-v6) [ -n \"$ip6\" ] && "))
        self.assertTrue(body[1].endswith("& ;;"))
        self.assertTrue(body[2].startswith("    up-*) ") and body[3].startswith("    down-*) "))   # Зм-12
        self.assertIn('ip6="$PLUTO_PEER_SOURCEIP6_1"', lines)

    def test_not_given_the_text_and_pool_of_v0(self):
        from kaskad.gw import v6cap
        old = old_module("ipsec", BASE)
        for how in ("none", "off", "excluded"):
            if how == "off":
                self.off(prefix=OWN)
            elif how == "excluded":
                self.on(prefix=OWN, off=["ikev2"])
            self.assertEqual(self.ips.pool6(self.st), v6cap.ikev2_pool(), how)
            if old is not None:
                self.assertEqual(self.ips.updown_text(self.st), old.updown_text(), how)
        self.assertEqual(self.ips.updown_text(), self.ips.updown_text(self.st))

    @unittest.skipUnless(os.path.exists("/bin/sh"), "no /bin/sh")
    def test_run_the_script(self):
        """The real script under /bin/sh with a kaskadctl that writes down its arguments: the IPv6 pair hands the
        device's IPv6 to the hook, an empty one — nothing."""
        self.on()
        log = os.path.join(self.root, "kaskadctl.log")
        put("/opt/kaskad/bin/kaskadctl", '#!/bin/sh\necho "$*" >> %s\n' % log)
        os.chmod(paths.kaskadctl(), 0o755)
        script = os.path.join(self.root, "updown.sh")
        with open(script, "w") as f:
            f.write(self.ips.updown_text(self.st))
        tmo = os.path.join(self.root, "bin")                          # «timeout» of coreutils may be missing (macOS)
        os.makedirs(tmo)
        put(tmo[len(self.root):] + "/timeout", '#!/bin/sh\nshift\nexec "$@"\n')
        os.chmod(os.path.join(tmo, "timeout"), 0o755)
        ip6 = "fd6b:6173:6b61:800::1:1"

        def run(verb, six=ip6):
            env = {"PLUTO_CONNECTION": "kaskad-ikev2", "PLUTO_VERB": verb, "PLUTO_PEER_ID": "dev-a",
                   "PLUTO_PEER_SOURCEIP4_1": "10.77.8.10", "PLUTO_PEER_SOURCEIP6_1": six, "PLUTO_PEER_SOURCEIP": "10.77.8.10",
                   "PATH": tmo + ":/usr/bin:/bin"}
            text = open(script).read().replace("PATH=/usr/local/sbin", "PATH=%s:/usr/local/sbin" % tmo)
            res = subprocess.run(["/bin/sh", "-c", text], env=env, timeout=30, stdout=subprocess.DEVNULL,
                                 stderr=subprocess.DEVNULL)
            self.assertEqual(res.returncode, 0, verb)

        def lines(want, wait=10.0):
            end = time.time() + wait
            while True:
                got = open(log).read().splitlines() if os.path.exists(log) else []
                if want in got or time.time() > end:
                    return got
                time.sleep(0.05)
        run("up-client-v6")
        self.assertEqual(lines("gw hook ikev2 up dev-a " + ip6), ["gw hook ikev2 up dev-a " + ip6])
        run("up-client-v6", six="")
        run("down-client-v6")
        got = lines("gw hook ikev2 down dev-a " + ip6)
        self.assertEqual(got, ["gw hook ikev2 up dev-a " + ip6, "gw hook ikev2 down dev-a " + ip6])

    def test_apply_not_given_forgets_the_leases_of_ipv6(self):
        from kaskad.gw import hooks
        hooks.forget6("ikev2")                                        # no file: nothing made, no lock, no directory
        self.assertFalse(os.path.exists(paths.gw_run_dir()))
        lease = json.dumps({"ikev2": {"fd6b:6173:6b61:800::1:1": {"device": "d-a", "n": 1}}})
        from kaskad.gw.inbounds import tunnel
        tunnel.install_units(self.runner, self.ips.unit_texts(self.runner))
        self.on()
        for given in (True, False):
            os.makedirs(paths.gw_run_dir(), 0o700, exist_ok=True)
            util.atomic_write(hooks.leases6_path(), lease, 0o600)
            if not given:
                self.off()
            self.ips.apply(self.st, self.sec, self.runner)
            self.assertEqual(hooks.load_leases6() != {}, given, given)


# ── the hooks of IKEv2 (V6T) on the real nft of V1 ────────────────────────────

class HookCase(V6Case):
    """The scenario of tests.gwcase (wg, awg2; the VLESS exit 0x301, the leg 0x102) + IKEv2: «Роутер на даче» (its
    user goes to the leg, 0x102) and «Ноутбук» (the VLESS exit, 0x301) get IKEv2."""

    A, B = "router-0002", "noutbuk-0003"

    def setUp(self):
        super().setUp()
        from kaskad.gw import hooks, v6net
        self.hooks, self.v6net = hooks, v6net
        st = self.scenario(save=False)
        register_dummies(("ikev2", {"ifaces": [], "dynamic": True}))
        st["gateway"]["inbounds"]["ikev2"] = {"enabled": True}
        for d in st["gateway"]["devices"]:
            if d["login"] in (self.A, self.B):
                d["access"].append("ikev2")
        self.st = self.v6_on(st)
        self.probes(self.fresh(self.vid))
        nft.apply(self.st, self.w.runner)
        pool = self.v6net.ikev2_pool6(self.st)
        self.X = pool.replace("1:0/112", "1:5")                       # an address of the pool of V6T

    def elems6(self, name):
        s = self.w.nft.table("kaskad6", "ip6")["sets"][name]
        num = lambda v: int(v, 16) if isinstance(v, str) and v.startswith("0x") else v   # noqa: E731
        return dict((k, num(v)) for k, v in s["elems"].items()) if s["kind"] == "map" else [num(k) for k in s["elems"]]

    def hook(self, action, login, ip):
        return self.hooks.hook("ikev2", action, login, ip, self.w.runner)


class HookTest(HookCase):
    def test_up_puts_the_mark_of_its_ipv4_down_takes_it_out(self):
        res = self.hook("up", self.A, self.X)
        self.assertTrue(res["ok"] and res["v6"] and res["element"])
        self.assertEqual(res["mark"], 0x102)
        self.assertEqual(self.elems6("gw_route6")[self.X], 0x102)
        self.assertIn(self.X, self.elems6("gw_live6"))
        self.hook("up", self.A, "10.77.8.10")                          # its IPv4: the same mark (И-3)
        self.assertIn(self.w.nft.elements("gw_route")["10.77.8.10"], (0x102, "0x102"))
        res = self.hook("down", self.A, self.X)
        self.assertNotIn(self.X, self.elems6("gw_live6"))
        self.assertNotIn(self.X, self.elems6("gw_route6"))
        self.assertTrue(res["closed"])

    def test_down_a_up_b_the_same_ipv6_b_at_once(self):
        """REV-V1 З-3: the address handed on — B's mark at once, A's «Россия» (gw_rd6, gw_rx6) gone with it."""
        self.hook("up", self.A, "10.77.8.10")
        self.hook("up", self.A, self.X)
        self.w.nft.run_script("add element ip6 kaskad6 gw_rd6 { %s }\nadd element ip6 kaskad6 gw_rx6 { %s : 0x201 }\n"
                              % (self.X, self.X), True)                # A had «Россия напрямую»
        self.hook("down", self.A, self.X)
        self.hook("up", self.B, "10.77.8.11")
        res = self.hook("up", self.B, self.X)
        self.assertEqual(res["mark"], 0x301)
        self.assertEqual(self.elems6("gw_route6")[self.X], 0x301)
        self.assertIn(self.X, self.elems6("gw_live6"))
        self.assertNotIn(self.X, self.elems6("gw_rd6"))
        self.assertNotIn(self.X, self.elems6("gw_rx6"))

    def test_up_b_over_a_stale_entry_of_a(self):
        """A's «down» never came: B's «up» replaces A's mark and its «Россия» in one go."""
        self.hook("up", self.A, self.X)
        self.w.nft.run_script("add element ip6 kaskad6 gw_rd6 { %s }\nadd element ip6 kaskad6 gw_rx6 { %s : 0x102 }\n"
                              % (self.X, self.X), True)
        self.hook("up", self.B, self.X)
        self.assertEqual(self.elems6("gw_route6")[self.X], 0x301)
        self.assertNotIn(self.X, self.elems6("gw_rd6") + list(self.elems6("gw_rx6")))
        self.assertEqual(self.hooks.load_leases6()["ikev2"][self.X]["device"], "d-00000003")

    def test_a_blocked_device_gets_no_ipv6(self):
        self.hook("up", self.A, self.X)
        st = state.load()
        [d for d in st["gateway"]["devices"] if d["login"] == self.B][0]["enabled"] = False
        state.save(st)
        res = self.hook("up", self.B, self.X)
        self.assertNotIn(self.X, self.elems6("gw_live6"))
        self.assertFalse(res["element"])

    def test_a_block_closes(self):
        """The decision for the device is a block (its exit down, «если недоступен — блок»; a pool without exits): its
        IPv4 gets the mark of a block in gw_route, its IPv6 is out of gw_live6 — closed, never «somewhere»."""
        from kaskad.gw import exits
        self.hook("up", self.A, self.X)
        self.assertIn(self.X, self.elems6("gw_live6"))
        with mock.patch.object(exits, "target", lambda *a, **kw: {"mark": exits.MARK_BLOCK}):
            res = self.hook("up", self.A, self.X)
        self.assertEqual(res["mark"], exits.MARK_BLOCK)
        self.assertFalse(res["element"])
        self.assertTrue(res["closed"])
        self.assertNotIn(self.X, self.elems6("gw_live6"))

    def test_unknown_login_closes_the_address(self):
        self.hook("up", self.A, self.X)
        res = self.hook("up", "nobody-9999", self.X)
        self.assertFalse(res["ok"])
        self.assertNotIn(self.X, self.elems6("gw_live6"))

    def test_a_foreign_address_is_refused(self):
        for bad in ("fd00::5", "2001:db8::5", self.v6net.ikev2_pool6(self.st).replace("1:0/112", "2:5"),
                    self.X + "%x } ; flush ruleset"):                 # a scope id: it would reach the script of nft
            with self.assertRaises(KaskadError):
                self.hook("up", self.A, bad)
        with self.assertRaises(KaskadError):
            self.hooks.hook("ocserv", "up", self.A, self.X, self.w.runner)  # IPv6 only for IKEv2
        self.assertEqual(self.hooks.load_leases6(), {})

    def test_python_38_no_scope_id(self):
        """REV-3317-V6T-V3 №1: Python 3.8 (Ubuntu 20.04) has no scope id of IPv6Address — the hook read it and failed
        on every address (AttributeError, silent in updown). Here 3.8 is imitated: the property taken off the class."""
        import ipaddress
        prop = ipaddress.IPv6Address.__dict__.get("scope_id")
        if prop is not None:
            delattr(ipaddress.IPv6Address, "scope_id")
            self.addCleanup(setattr, ipaddress.IPv6Address, "scope_id", prop)
        res = self.hook("up", self.A, self.X)
        self.assertTrue(res["ok"] and res["v6"])
        self.assertIn(self.X, self.elems6("gw_live6"))
        with self.assertRaises(KaskadError) as cm:
            self.hook("up", self.A, "fd00::1%x")
        self.assertEqual(cm.exception.code, 2)                          # bad_ip (USAGE), not AttributeError
        with self.assertRaises(KaskadError):
            self.hook("up", self.A, self.X + "%kgw")


    def test_reassigned_online_lease_counts(self):
        self.hook("up", self.A, self.X)
        self.hook("up", self.A, self.X)                               # the new SA before the old one's down
        res = self.hook("down", self.A, self.X)
        self.assertEqual(res["still"], 1)
        self.assertIn(self.X, self.elems6("gw_live6"))
        self.hook("down", self.A, self.X)
        self.assertNotIn(self.X, self.elems6("gw_live6"))

    def test_leases6_for_and_one_session(self):
        self.hook("up", self.A, "10.77.8.10")
        self.hook("up", self.A, self.X)
        got = self.hooks.leases6_for(self.st)
        self.assertEqual([(ip, d["id"]) for ip, d in got], [(self.X, "d-00000002")])
        self.assertEqual([s["ip"] for s in self.hooks.sessions()], ["10.77.8.10"])     # Зм-4: one session
        doc = self.hooks.load_leases6()
        doc["ikev2"]["fd00::7"] = {"device": "d-00000002"}                            # outside the pool
        doc["ikev2"][self.X.replace(":5", ":6")] = {"device": "d-00000001"}            # no IKEv2 in its access
        util.atomic_write(self.hooks.leases6_path(), json.dumps(doc), 0o600)
        self.assertEqual([ip for ip, _ in self.hooks.leases6_for(self.st)], [self.X])
        self.assertEqual(self.hooks.leases6_for(self.v6_on(copy.deepcopy(self.st), save=False, off=["ikev2"])), [])
        p6 = self.v6net.plan6(self.st, {"elems": dict(net.plan(self.st, self.w.runner)["elems"]),
                                        "vless": [(0x301, 12401)]})
        self.assertEqual(p6["elems6"][self.X], 0x102)                                  # the collector: the same mark
        self.assertEqual(p6["m46"]["10.77.8.10"], [self.X])

    def test_off_records_nothing_down_drops(self):
        self.hook("up", self.A, self.X)
        st = state.load()
        st["gateway"]["v6"]["on"] = False
        state.save(st)
        res = self.hook("up", self.B, self.X.replace(":5", ":9"))
        self.assertTrue(res["off"])
        self.assertNotIn(self.X.replace(":5", ":9"), self.hooks.load_leases6().get("ikev2", {}))
        self.hook("down", self.A, self.X)
        self.assertEqual(self.hooks.load_leases6(), {})

    def test_forget_takes_the_leases_of_ipv6_too(self):
        self.hook("up", self.A, self.X)
        self.hooks.forget("ikev2")
        self.assertEqual(self.hooks.load_leases6(), {})


class PyCompatScopeTest(unittest.TestCase):
    """REV-3317-V6T-V3 №1: tools/k3_py_compat.py catches the scope id of IPv6Address (3.9+); getattr passes."""

    def test_the_rule(self):
        import importlib.util
        import tempfile
        root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        spec = importlib.util.spec_from_file_location("k3_py_compat_v6t", os.path.join(root, "tools", "k3_py_compat.py"))
        tool = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(tool)
        attr = "." + "scope" + "_id"                                    # not written whole: the rule reads tests too
        with tempfile.TemporaryDirectory() as d:
            bad, good = os.path.join(d, "bad.py"), os.path.join(d, "good.py")
            with open(bad, "w", encoding="utf-8") as f:
                f.write("def f(a):\n    return a%s is None\n" % attr)
            with open(good, "w", encoding="utf-8") as f:
                f.write("def f(a):\n    return getattr(a, 'scope_id', None)  # a%s is 3.9+\n" % attr)
            problems = []
            tool.check_file(bad, problems)
            tool.check_file(good, problems)
        self.assertEqual(len(problems), 1, problems)
        self.assertIn("bad.py:2: IPv6Address%s (3.9)" % attr, problems[0])


from kaskad.gw import net  # noqa: E402  (after the cases: the real core module)


# ── issued.json «v6» and the reason in the panel (REV-3317-V6T-V3 №3) ─────────────

class IssuedV6Test(InCase):
    def test_the_field_only_with_ipv6_in_the_file(self):
        from kaskad.gw import issued
        state.save(self.st)
        self.assertNotIn("v6", issued.record(self.st, "d-a", "wg", {}))            # off: no field (as before V3)
        self.on()
        self.assertEqual(issued.record(self.st, "d-a", "wg", {})["v6"], self.v6net.prefix(self.st))
        self.assertNotIn("v6", issued.record(self.st, "d-a", "ocserv", {}))        # no IPv6 in its file
        self.assertNotIn("v6", issued.record(self.st, "d-a", "openvpn", {}))       # sticky not written: block-ipv6
        self.st["gateway"]["inbounds"]["wg"]["mtu"] = 1200                         # Зм-2: no IPv6 below 1280
        self.assertNotIn("v6", issued.record(self.st, "d-a", "wg", {}))
        doc = {"d-a": {"wg": {"ip": None, "at": 5, "v6": "fd12:3456:789a::/48"},
                       "awg1": {"ip": None, "at": 5, "v6": "2001:db8::/48"},        # rubbish v6: as no field
                       "openvpn": {"ip": None, "at": 5, "v6": "fd12:3456:789a::1/48"}}}
        util.atomic_write(issued.path(), json.dumps(doc), 0o600)
        got = issued.load()["d-a"]
        self.assertEqual((got["wg"]["v6"], "v6" in got["awg1"], "v6" in got["openvpn"]),
                         ("fd12:3456:789a::/48", False, False))
        self.assertEqual(issued.without6("wg", ["d-a", "d-b"]), ["d-b"])
        self.assertEqual(issued.without6("wg", ["d-a", "d-b"], pfx=OWN), ["d-b"])
        self.assertEqual(issued.without6("wg", ["d-a"], pfx="fd00:1:2::/48"), ["d-a"])
        self.assertEqual(issued.without6("awg1", ["d-a"]), ["d-a"])


@unittest.skipUnless(__import__("shutil").which("node"), "no node: the panel part is not run")
class PanelWhyV6Test(unittest.TestCase):
    def test_the_reason_is_not_empty(self):
        from tests.test_3316_pull_ab import run, scope
        js = 'console.log(JSON.stringify([psWhy([["v6"]]), psWhy([["mtu", "v6"]]), psWhy([["v6"], ["host"]])]));'
        self.assertEqual(run(scope("ru", (), ("psWhy",)), js),
                         ["для IPv6", "сменился MTU, для IPv6", "для IPv6, адрес в настройках сменился"])
        self.assertEqual(run(scope("en", (), ("psWhy",)), js)[0], "for IPv6")


# ── the junction С-V3: «v6» in gw/reissue.py ──────────────────────────────────

class ReissueV6Test(RootCase):
    def setUp(self):
        super().setUp()
        state.save(gw_state(INBOUNDS, devices()))           # the marks live while the access does

    def test_soft_and_kept(self):
        from kaskad.gw import reissue
        self.assertIn("v6", reissue.WHATS)
        self.assertNotIn("v6", reissue.HARD_WHAT)
        reissue.mark("wg", ["d-a"], ["v6"], False)
        reissue.mark("wg", ["d-a"], ["mtu"], False)
        self.assertEqual(reissue.load()["wg"]["d-a"]["what"], ["mtu", "v6"])
        with open(reissue.path(), encoding="utf-8") as f:
            self.assertNotIn("wg", [k for k in json.load(f) if k != "why"])    # soft: not in the old lists

    def test_drop_what_takes_v6_only(self):
        """REV-3317-V6T-V3 №3: IPv6 gone — «v6» off the marks; the other reasons, ``hard``, ``by`` stay, ``was`` too
        (without «v6»); ``ids`` — only theirs; nothing to take — no file."""
        from kaskad.gw import reissue
        self.assertEqual(reissue.drop_what("wg", "v6"), [])
        self.assertFalse(os.path.exists(reissue.path()))
        reissue.mark("wg", ["d-a", "d-b"], ["v6"], False)
        reissue.mark("wg", ["d-a"], ["port"], True, by="a-1")             # F3: «was» — the mark «v6» of before
        reissue.mark("openvpn", ["d-a"], ["v6"], False)
        self.assertEqual(reissue.drop_what("wg", "v6", ids=["d-b"]), ["d-b"])
        self.assertEqual(sorted(reissue.load()["wg"]), ["d-a"])
        self.assertEqual(reissue.drop_what("wg", "v6"), ["d-a"])
        m = reissue.load()["wg"]["d-a"]
        self.assertEqual((m["what"], m["hard"], m["by"], sorted(m["at"]), "was" in m), (["port"], True, "a-1", ["port"], False))
        self.assertEqual(reissue.load()["openvpn"]["d-a"]["what"], ["v6"])  # another kind: untouched
        self.assertEqual(reissue.drop_by("wg", "a-1"), ["d-a"])             # «Вернуть прежние»: nothing was left
        self.assertNotIn("wg", reissue.load())

    def test_the_tree_of_v2_reads_it_harmlessly(self):
        from tests.gw import oldcode
        old = oldcode.load("reissue", BASE)
        if old is None:
            self.skipTest("no git history: %s" % BASE)
        from kaskad.gw import reissue
        reissue.mark("wg", ["d-a"], ["v6"], False)
        reissue.mark("openvpn", ["d-b"], ["v6", "port"], True)
        got = old.load()
        self.assertNotIn("wg", got)                                    # only «v6»: dropped
        self.assertEqual(got["openvpn"]["d-b"]["what"], ["port"])


if __name__ == "__main__":
    unittest.main()
