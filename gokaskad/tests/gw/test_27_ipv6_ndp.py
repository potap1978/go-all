"""Tests for conditional IPv6 WAN unicast-NDP probe, keepalive workaround, diagnostics, and VLESS domainStrategy."""

import copy
import ipaddress
import json
import os
import random
import shutil
import socket
import stat
import struct
import subprocess
import threading
import unittest
from unittest import mock

from kaskad import cli as kcli, errors, netcheck, paths, secrets, state, sysrun, util
from kaskad.gw import addresses, cli as gwcli, collect, exits, live, model, ndp, ops, xcount, xray
from kaskad.gw import sys as gsys
from kaskad.i18n import tr, use_lang
from tests.fakes_gw import VLESS_A, VLESS_B, awg_line, write_pool
from tests.gw.s1_xray import S1Case, decision
from tests.gwcase import GwCase
from tests.helpers import RootCase
from tests.panel.panelcase import PanelCase
from tests import realbin

OUT6 = "2001:db8:1::10"
LL6 = "fe80::5054:ff:fe12:3456"
GW6 = "fe80::1"
GW6_GLOBAL = "2001:db8:1::1"
MAC_STR = "52:54:00:12:34:56"
MAC_BYTES = bytes.fromhex("525400123456")
GW_MAC = bytes.fromhex("001122334455")


def _ip6_hex32(addr):
    return ipaddress.IPv6Address(addr).packed.hex()


def _write_proc_wan(iface="eth0", ifindex=2, gw=GW6, global_ip=OUT6, ll_ip=LL6, mac=MAC_STR,
                    global_flags="00", ll_flags="20", extra_routes="", extra_inet6=""):
    route_line = "%s 00 %s 00 %s 00000400 00000000 00000000 00000003 %s\n" % (
        "0" * 32, "0" * 32, _ip6_hex32(gw), iface
    )
    rt_path = paths.P("/proc/net/ipv6_route")
    os.makedirs(os.path.dirname(rt_path), exist_ok=True)
    with open(rt_path, "wb") as f:
        f.write((extra_routes + route_line).encode("utf-8"))

    i6_lines = []
    if global_ip:
        i6_lines.append("%s %02x 40 00 %s %s" % (_ip6_hex32(global_ip), ifindex, global_flags, iface))
    if ll_ip:
        i6_lines.append("%s %02x 40 20 %s %s" % (_ip6_hex32(ll_ip), ifindex, ll_flags, iface))
    i6_path = paths.P("/proc/net/if_inet6")
    with open(i6_path, "wb") as f:
        f.write(("\n".join(i6_lines) + ("\n" if i6_lines else "") + extra_inet6).encode("utf-8"))

    sys_dir = paths.P("/sys/class/net/%s" % iface)
    os.makedirs(sys_dir, exist_ok=True)
    with open(os.path.join(sys_dir, "address"), "wb") as f:
        f.write((mac + "\n").encode("utf-8"))
    with open(os.path.join(sys_dir, "ifindex"), "wb") as f:
        f.write(("%d\n" % ifindex).encode("utf-8"))


def _pub6(addr):
    try:
        ip = ipaddress.IPv6Address(str(addr))
        if ip in ipaddress.IPv6Network("2001:db8::/32"):
            return True
        return bool(ip.is_global)
    except ValueError:
        return False


class _FakeRawSocket:
    """In-memory raw ICMPv6 socket recording binds, setsockopts, sent packets, and queued NA replies."""

    def __init__(self, mode, behavior, log_list):
        self.mode = mode
        self.behavior = behavior
        self.log_list = log_list
        self.opts = []
        self.bound = None
        self.blocking = True
        self.sent = []
        self.rx_queue = []
        self.closed = False

    def setblocking(self, flag):
        self.blocking = bool(flag)

    def setsockopt(self, level, optname, value):
        self.opts.append((level, optname, value))

    def bind(self, addr):
        self.bound = addr

    def sendto(self, data, addr):
        self.sent.append((bytes(data), addr))
        self.log_list.append((self.bound, bytes(data), addr))
        if self.mode == "probe_a" and self.behavior in ("ok", "recover"):
            na = ndp.build_na(GW6, LL6, GW6, GW_MAC, solicited=True, override=True, router=True)
            self.rx_queue.append((na, (GW6, 0, 0, 2)))
        elif self.mode == "probe_b" and self.behavior == "broken":
            na = ndp.build_na(GW6, OUT6, GW6, GW_MAC, solicited=True, override=True, router=True)
            self.rx_queue.append((na, (GW6, 0, 0, 2)))

    def recvfrom(self, _bufsize):
        if not self.rx_queue:
            raise BlockingIOError("empty")
        return self.rx_queue.pop(0)

    def close(self):
        self.closed = True


def _sock_harness(behavior_fn):
    sockets = []
    sent_all = []

    def factory(family, stype, proto):
        assert family == socket.AF_INET6
        assert stype == socket.SOCK_RAW
        assert proto == ndp.IPPROTO_ICMPV6
        b = behavior_fn()
        sock = _FakeRawSocket("unset", b, sent_all)

        orig_bind = sock.bind

        def tagged_bind(addr):
            orig_bind(addr)
            if str(addr[0]).startswith("fe80:"):
                sock.mode = "probe_a"
            else:
                sock.mode = "probe_b"

        sock.bind = tagged_bind
        sockets.append(sock)
        return sock

    def fake_select(rlist, _w, _x, _timeout):
        ready = [s for s in rlist if getattr(s, "rx_queue", None)]
        return ready, [], []

    return factory, fake_select, sockets, sent_all


class DiscoveryAndPacketTest(RootCase):
    def setUp(self):
        super().setUp()
        self._pub_patch = mock.patch.object(addresses, "is_public6", _pub6)
        self._pub_patch.start()
        self.addCleanup(self._pub_patch.stop)

    def test_discover_wan6_valid_and_vlan_dot_iface(self):
        _write_proc_wan(iface="eth0.10", ifindex=5, gw=GW6_GLOBAL)
        wan, reason = ndp.discover_wan6()
        self.assertIsNone(reason)
        self.assertEqual(wan["iface"], "eth0.10")
        self.assertEqual(wan["ifindex"], 5)
        self.assertEqual(wan["gw"], GW6_GLOBAL)
        self.assertEqual(wan["global"], OUT6)
        self.assertEqual(wan["ll"], LL6)
        self.assertEqual(wan["mac"], MAC_BYTES)
        self.assertEqual(ndp._sys_key("eth0.10", "ucast_solicit"), "net.ipv6.neigh.eth0/10.ucast_solicit")

    def test_skip_tentative_dadfailed_optimistic_and_own_ifaces(self):
        # Tentative global (0x40), DADFAILED (0x08), OPTIMISTIC (0x04) must all be skipped.
        for bad_flag in ("40", "08", "04", "44"):
            _write_proc_wan(global_flags=bad_flag, ll_flags="20")
            wan, reason = ndp.discover_wan6()
            self.assertIsNone(wan)
            self.assertEqual(reason, "no_global_v6")

            _write_proc_wan(global_flags="00", ll_flags=bad_flag)
            wan, reason = ndp.discover_wan6()
            self.assertIsNone(wan)
            self.assertEqual(reason, "no_link_local")

        # Skip container/gateway interfaces (kgw0, kawg0, docker0, lo) even with lower metric.
        own_route = "%s 00 %s 00 %s 00000001 00000000 00000000 00000003 kawg0\n" % (
            "0" * 32, "0" * 32, _ip6_hex32("fe80::99")
        )
        _write_proc_wan(iface="eth0", extra_routes=own_route)
        _write_proc_wan_own_extra = "%s 07 40 00 00 kawg0\n%s 07 40 20 00 kawg0\n" % (
            _ip6_hex32("2001:db8:9::9"), _ip6_hex32("fe80::9")
        )
        with open(paths.P("/proc/net/if_inet6"), "ab") as f:
            f.write(_write_proc_wan_own_extra.encode("utf-8"))
        sys_k = paths.P("/sys/class/net/kawg0")
        os.makedirs(sys_k, exist_ok=True)
        with open(os.path.join(sys_k, "address"), "w", encoding="utf-8") as f:
            f.write(MAC_STR + "\n")
        with open(os.path.join(sys_k, "ifindex"), "w", encoding="utf-8") as f:
            f.write("7\n")

        wan, reason = ndp.discover_wan6()
        self.assertIsNone(reason)
        self.assertEqual(wan["iface"], "eth0")

    def test_malformed_and_non_utf8_proc_lines_resilience(self):
        rt_path = paths.P("/proc/net/ipv6_route")
        i6_path = paths.P("/proc/net/if_inet6")
        sys_dir = paths.P("/sys/class/net/eth0")
        os.makedirs(os.path.dirname(rt_path), exist_ok=True)
        os.makedirs(sys_dir, exist_ok=True)

        bad_bytes = b"\xff\xfe\x80 garbage line\nzzzz 00 0000 00 gggg 10 0 0 3 eth0\n"
        good_route = ("%s 00 %s 00 %s 00000400 0 0 3 eth0\n" % ("0" * 32, "0" * 32, _ip6_hex32(GW6))).encode("ascii")
        with open(rt_path, "wb") as f:
            f.write(bad_bytes + good_route)

        good_i6 = ("%s 02 40 00 00 eth0\n%s 02 40 20 00 eth0\n" % (_ip6_hex32(OUT6), _ip6_hex32(LL6))).encode("ascii")
        with open(i6_path, "wb") as f:
            f.write(b"\x80\xff bad_inet6_line\nnot_hex 02 40 00 00 eth0\n" + good_i6)

        with open(os.path.join(sys_dir, "address"), "wb") as f:
            f.write((MAC_STR + "\n").encode("ascii"))
        with open(os.path.join(sys_dir, "ifindex"), "wb") as f:
            f.write(b"2\n")

        wan, reason = ndp.discover_wan6()
        self.assertIsNone(reason)
        self.assertEqual(wan["iface"], "eth0")

        # Non-UTF8 invalid MAC yields clean absent without exception.
        with open(os.path.join(sys_dir, "address"), "wb") as f:
            f.write(b"\xff\xfe:zz:00\n")
        wan, reason = ndp.discover_wan6()
        self.assertIsNone(wan)
        self.assertEqual(reason, "no_mac")

    def test_rfc4861_packet_layouts_and_socket_options(self):
        self.assertEqual(ndp.solicited_node_multicast("fe80::1"), "ff02::1:ff00:1")
        self.assertEqual(ndp.solicited_node_multicast("2001:db8::abcd:1234"), "ff02::1:ffcd:1234")

        mcast = ndp.solicited_node_multicast(GW6)
        ns = ndp.build_ns(OUT6, mcast, GW6, MAC_BYTES)
        self.assertEqual(len(ns), 32)
        ptype, code, _cs, resv = struct.unpack("!BBHI", ns[:8])
        self.assertEqual((ptype, code, resv), (135, 0, 0))
        self.assertEqual(ipaddress.IPv6Address(ns[8:24]), ipaddress.IPv6Address(GW6))
        self.assertEqual((ns[24], ns[25], ns[26:32]), (1, 1, MAC_BYTES))
        # Pseudo-header checksum verification: full 16-bit fold must yield 0xFFFF -> icmpv6_checksum on zero-diff is 0.
        src_b = ipaddress.IPv6Address(OUT6).packed
        dst_b = ipaddress.IPv6Address(mcast).packed
        pseudo = src_b + dst_b + struct.pack("!I3xB", len(ns), ndp.IPPROTO_ICMPV6)
        data = pseudo + ns
        s = sum((data[i] << 8) | data[i + 1] for i in range(0, len(data), 2))
        while s >> 16:
            s = (s & 0xffff) + (s >> 16)
        self.assertEqual(s, 0xffff)

        na = ndp.build_na(OUT6, GW6, OUT6, MAC_BYTES, solicited=True, override=True, router=False)
        self.assertEqual(len(na), 32)
        ptype, code, _cs, flags = struct.unpack("!BBHI", na[:8])
        self.assertEqual((ptype, code, flags), (136, 0, 0x60000000))
        self.assertEqual(ipaddress.IPv6Address(na[8:24]), ipaddress.IPv6Address(OUT6))
        self.assertEqual((na[24], na[25], na[26:32]), (2, 1, MAC_BYTES))
        parsed = ndp.parse_na(na)
        self.assertEqual((parsed["solicited"], parsed["override"], parsed["router"]), (True, True, False))
        self.assertEqual(parsed["target"], OUT6)
        self.assertEqual(parsed["tllao"], MAC_BYTES)
        self.assertIsNone(ndp.parse_na(ns))       # type 135 != 136
        self.assertIsNone(ndp.parse_na(b"\x88\x00" + b"\x00" * 10))
        # Malformed option length == 0 or truncated option -> None (RFC 4861 §7.1.2)
        self.assertIsNone(ndp.parse_na(na[:24] + b"\x02\x00" + b"\x00" * 6))
        self.assertIsNone(ndp.parse_na(na[:28]))

        self.assertEqual(ndp.icmp6_filter_bytes(allow_na=False), b"\xff" * 32)
        words = struct.unpack("8I", ndp.icmp6_filter_bytes(allow_na=True))
        self.assertEqual(words[136 >> 5] & (1 << (136 & 31)), 0)

        factory, _sel, socks, _sent = _sock_harness(lambda: "ok")
        sk = ndp._open_socket("eth0", 2, OUT6, allow_na=True, sock_factory=factory)
        self.assertIs(sk.blocking, False)
        self.assertIn((socket.SOL_SOCKET, ndp.SO_BINDTODEVICE, b"eth0\x00"), sk.opts)
        self.assertIn((socket.IPPROTO_IPV6, ndp.IPV6_UNICAST_HOPS, 255), sk.opts)
        self.assertIn((socket.IPPROTO_IPV6, ndp.IPV6_MULTICAST_HOPS, 255), sk.opts)
        self.assertIn((socket.IPPROTO_IPV6, ndp.IPV6_MULTICAST_IF, struct.pack("I", 2)), sk.opts)
        self.assertIn((ndp.IPPROTO_ICMPV6, ndp.ICMP6_FILTER, ndp.icmp6_filter_bytes(allow_na=True)), sk.opts)
        self.assertIn((socket.IPPROTO_IPV6, ndp.IPV6_RECVHOPLIMIT, 1), sk.opts)
        sk.close()

    def test_permanent_global_priority_and_na_filtering(self):
        perm = "2001:db8:1::20"
        temp = "2001:db8:1::99"
        dep = "2001:db8:1::88"
        lines = "\n".join([
            "%s 02 40 00 01 eth0" % _ip6_hex32(temp),
            "%s 02 40 00 20 eth0" % _ip6_hex32(dep),
            "%s 02 40 00 00 eth0" % _ip6_hex32(perm),
            "%s 02 40 20 00 eth0" % _ip6_hex32(LL6),
        ])
        got = ndp.parse_if_inet6(lines)
        self.assertEqual(got["eth0"]["global"], [perm, temp, dep])
        # Fallback if only temporary/deprecated exist
        got2 = ndp.parse_if_inet6("\n".join(lines.splitlines()[:2] + lines.splitlines()[3:]))
        self.assertEqual(got2["eth0"]["global"], [temp, dep])

        # _send_and_wait_na discards wrong target, own-IP sender, and bad hop limit (recvmsg ancillary), accepting hlim=255
        class _AncSock:
            def __init__(self, msgs):
                self.msgs = list(msgs)
            def sendto(self, *_a):
                pass
            def recvmsg(self, *_a):
                if not self.msgs:
                    raise BlockingIOError("empty")
                return self.msgs.pop(0)

        wrong_tgt = ndp.build_na(GW6, LL6, "2001:db8::99", GW_MAC)
        good_na = ndp.build_na(GW6, LL6, GW6, GW_MAC)
        bad_hlim = [(socket.IPPROTO_IPV6, ndp.IPV6_HOPLIMIT, struct.pack("i", 64))]
        ok_hlim = [(socket.IPPROTO_IPV6, ndp.IPV6_HOPLIMIT, struct.pack("i", 255))]
        sel = lambda r, _w, _x, _t: ([r[0]], [], []) if r[0].msgs else ([], [], [])

        s_bad = _AncSock([
            (wrong_tgt, ok_hlim, 0, (GW6, 0, 0, 2)),
            (good_na, ok_hlim, 0, (LL6 + "%eth0", 0, 0, 2)),
            (good_na, bad_hlim, 0, (GW6, 0, 0, 2)),
        ])
        self.assertFalse(ndp._send_and_wait_na(s_bad, b"x", (GW6, 0, 0, 2), GW6, {LL6, OUT6}, 1, 0.01, select_fn=sel))

        s_ok = _AncSock([(good_na, ok_hlim, 0, (GW6, 0, 0, 2))])
        self.assertTrue(ndp._send_and_wait_na(s_ok, b"x", (GW6, 0, 0, 2), GW6, {LL6, OUT6}, 1, 0.01, select_fn=sel))

    def test_probe_a_sendto_egress_errors_fall_through_to_probe_b_and_main_probe_json(self):
        _write_proc_wan()
        send_errs = [PermissionError(1, "Operation not permitted"), OSError(105, "No buffer space available"),
                     OSError(101, "Network is unreachable")]

        class _DropASock(_FakeRawSocket):
            def sendto(self, data, addr):
                if self.mode == "probe_a":
                    self.log_list.append((self.bound, bytes(data), addr))
                    err = send_errs.pop(0) if send_errs else OSError(105, "ENOBUFS")
                    raise err
                super().sendto(data, addr)

        sockets = []
        sent_all = []

        def factory(family, stype, proto):
            sock = _DropASock("unset", "broken", sent_all)
            orig_bind = sock.bind

            def tagged_bind(addr):
                orig_bind(addr)
                sock.mode = "probe_a" if str(addr[0]).startswith("fe80:") else "probe_b"

            sock.bind = tagged_bind
            sockets.append(sock)
            return sock

        fake_select = lambda rlist, _w, _x, _t: ([s for s in rlist if getattr(s, "rx_queue", None)], [], [])
        with mock.patch.object(ndp, "PROBE_A_TIMEOUT", 0.005), mock.patch.object(ndp, "PROBE_B_TIMEOUT", 0.005):
            res = ndp.probe(sock_factory=factory, select_fn=fake_select)
        self.assertEqual(res["outcome"], "broken")
        self.assertFalse(res["probe_a_ok"])
        self.assertTrue(res["probe_b_ok"])
        self.assertIsInstance(res["wan"]["mac"], bytes)

        # ndp.main(["probe"]) serializes bytes mac cleanly to valid JSON stdout without mutating wan["mac"]
        buf = []
        with mock.patch.object(ndp, "probe", return_value=res), mock.patch("sys.stdout.write", side_effect=buf.append):
            rc = ndp.main(["probe"])
        self.assertEqual(rc, 0)
        parsed = json.loads("".join(buf))
        self.assertEqual(parsed["outcome"], "broken")
        self.assertEqual(parsed["wan"]["mac"], MAC_STR)
        self.assertIsInstance(res["wan"]["mac"], bytes)


class ConditionalWorkaroundTest(GwCase):
    def setUp(self):
        super().setUp()
        self._pub_patch = mock.patch.object(addresses, "is_public6", _pub6)
        self._pub_patch.start()
        self.addCleanup(self._pub_patch.stop)
        self.w.sysctl.values["net.ipv6.neigh.eth0.ucast_solicit"] = "3"
        self.w.sysctl.values["net.ipv6.neigh.eth0.mcast_solicit"] = "1"
        _write_proc_wan()

    def test_matrix_all_four_outcomes_and_periodic_recheck(self):
        state_box = {"mode": "ok"}
        factory, fake_select, _socks, sent_all = _sock_harness(lambda: state_box["mode"])
        probe_fn = lambda: ndp.probe(sock_factory=factory, select_fn=fake_select)

        with mock.patch.object(ndp, "PROBE_A_TIMEOUT", 0.01), mock.patch.object(ndp, "PROBE_B_TIMEOUT", 0.01):
            # 1. Healthy host (Probe A succeeds) -> workaround stays OFF completely
            r1 = ndp.reconcile(self.w.runner, probe_fn=probe_fn)
            self.assertEqual(r1["probe"]["outcome"], "ok")
            self.assertEqual(r1["status"]["state"], "ok")
            self.assertFalse(r1["status"]["active"])
            self.assertEqual(len(sent_all), 1)       # only Probe A sent; Probe B not needed
            self.assertEqual(self.w.sysctl.values["net.ipv6.neigh.eth0.ucast_solicit"], "3")
            self.assertFalse(os.path.exists(ndp.record_path()))
            self.assertFalse(os.path.exists(ndp.sysctl_conf_path()))
            self.assertFalse(os.path.exists(gsys.unit_path(ndp.UNIT)))
            self.assertFalse(gsys.unit_active(self.w.runner, ndp.UNIT))

            # 2. Broken hypervisor filter (Probe A 0 replies across 3 attempts, Probe B receives NA) -> auto ON
            sent_all[:] = []
            state_box["mode"] = "broken"
            r2 = ndp.reconcile(self.w.runner, probe_fn=probe_fn)
            self.assertEqual(r2["probe"]["outcome"], "broken")
            self.assertEqual(r2["changed"], "enabled")
            self.assertTrue(r2["status"]["active"])
            self.assertEqual(r2["status"]["state"], "workaround")
            # 3 Probe A unicast attempts from LL6 + 1 Probe B multicast from OUT6
            self.assertEqual(len(sent_all), 4)
            self.assertEqual([s[0][0] for s in sent_all[:3]], [LL6, LL6, LL6])
            self.assertEqual(sent_all[3][0][0], OUT6)
            self.assertEqual(sent_all[3][2][0], ndp.solicited_node_multicast(GW6))
            # Sysctl values saved (not clobbered!) and applied; unit created with python3 -I + CAP_NET_RAW
            self.assertEqual(self.w.sysctl.values["net.ipv6.neigh.eth0.ucast_solicit"], "0")
            self.assertEqual(self.w.sysctl.values["net.ipv6.neigh.eth0.mcast_solicit"], "3")
            rec = ndp.recorded()
            self.assertEqual(stat.S_IMODE(os.stat(ndp.record_path()).st_mode), 0o600)
            self.assertEqual(rec["ifaces"]["eth0"]["orig_ucast_solicit"], "3")
            self.assertEqual(rec["ifaces"]["eth0"]["orig_mcast_solicit"], "1")
            with open(gsys.unit_path(ndp.UNIT), encoding="utf-8") as uf:
                unit_txt = uf.read()
            self.assertIn("/usr/bin/python3 -I", unit_txt)
            self.assertIn("CAP_NET_RAW", unit_txt)
            self.assertIn("StartLimitIntervalSec=0", unit_txt)
            self.assertIn("After=kaskad-net.service", unit_txt)
            self.assertTrue(gsys.unit_active(self.w.runner, ndp.UNIT))
            self.assertTrue(gsys.unit_enabled(self.w.runner, ndp.UNIT))

            # Calling ensure_active again while ucast_solicit is already "0" MUST NOT clobber original "3".
            ndp.ensure_active(self.w.runner, ndp.discover_wan6()[0])
            self.assertEqual(ndp.recorded()["ifaces"]["eth0"]["orig_ucast_solicit"], "3")

            # 3. Periodic re-check sees unicast now works -> auto OFF and sysctl restored
            state_box["mode"] = "recover"
            r3 = ndp.reconcile(self.w.runner, probe_fn=probe_fn)
            self.assertEqual(r3["probe"]["outcome"], "ok")
            self.assertEqual(r3["changed"], "disabled")
            self.assertFalse(r3["status"]["active"])
            self.assertEqual(self.w.sysctl.values["net.ipv6.neigh.eth0.ucast_solicit"], "3")
            self.assertEqual(self.w.sysctl.values["net.ipv6.neigh.eth0.mcast_solicit"], "1")
            self.assertFalse(os.path.exists(ndp.record_path()))
            self.assertFalse(os.path.exists(ndp.sysctl_conf_path()))
            self.assertFalse(gsys.unit_active(self.w.runner, ndp.UNIT))

            # 4. Both Probe A and Probe B fail -> upstream IPv6 down -> stays OFF (and turns OFF if was ON)
            state_box["mode"] = "broken"
            ndp.reconcile(self.w.runner, probe_fn=probe_fn)
            self.assertTrue(gsys.unit_active(self.w.runner, ndp.UNIT))
            state_box["mode"] = "down"
            r4 = ndp.reconcile(self.w.runner, probe_fn=probe_fn)
            self.assertEqual(r4["probe"]["outcome"], "upstream_down")
            self.assertEqual(r4["changed"], "disabled")
            self.assertFalse(gsys.unit_active(self.w.runner, ndp.UNIT))
            self.assertEqual(self.w.sysctl.values["net.ipv6.neigh.eth0.ucast_solicit"], "3")

    def test_collector_periodic_recheck_schedule_and_auto_toggle(self):
        st = self.scenario(save=True)
        collect.MEM.ndp_at = None
        mono = [1000.0]
        state_box = {"mode": "broken"}
        factory, fake_select, _socks, _sent = _sock_harness(lambda: state_box["mode"])

        orig_probe = ndp.probe
        with mock.patch.object(collect, "_mono", lambda: mono[0]), \
                mock.patch.object(ndp, "probe", lambda **kw: orig_probe(sock_factory=factory, select_fn=fake_select)), \
                mock.patch.object(ndp, "PROBE_A_TIMEOUT", 0.005), \
                mock.patch.object(ndp, "PROBE_B_TIMEOUT", 0.005):
            # Initial round probes & activates workaround
            collect.tick(self.w.runner)
            self.assertTrue(gsys.unit_active(self.w.runner, ndp.UNIT))
            self.assertEqual(self.w.sysctl.values["net.ipv6.neigh.eth0.ucast_solicit"], "0")

            # Inside 12 min interval: even if host is healthy now, collector does NOT re-probe every 10s
            state_box["mode"] = "ok"
            mono[0] += 100.0
            collect.tick(self.w.runner)
            self.assertTrue(gsys.unit_active(self.w.runner, ndp.UNIT))

            # After >= 720s: periodic re-check sees healthy unicast -> automatically turns OFF & restores sysctl
            mono[0] += collect.NDP_CHECK_EVERY
            collect.tick(self.w.runner)
            self.assertFalse(gsys.unit_active(self.w.runner, ndp.UNIT))
            self.assertEqual(self.w.sysctl.values["net.ipv6.neigh.eth0.ucast_solicit"], "3")

            # After another >= 720s: unicast breaks (e.g. secondary IPv4 attached) -> automatically enables again!
            state_box["mode"] = "broken"
            mono[0] += collect.NDP_CHECK_EVERY + 10.0
            collect.tick(self.w.runner)
            self.assertTrue(gsys.unit_active(self.w.runner, ndp.UNIT))
            self.assertEqual(self.w.sysctl.values["net.ipv6.neigh.eth0.ucast_solicit"], "0")

    def test_keepalive_daemon_transient_miss_grace_and_sustained_exit(self):
        factory, _sel, socks, sent_all = _sock_harness(lambda: "broken")
        wan_ok, _ = ndp.discover_wan6()
        mono_t = [100.0]

        def fake_wait_gen(stop_ev, sleeps):
            orig = stop_ev.wait

            def _wait(t):
                sleeps.append(t)
                mono_t[0] += float(t)
                return orig(0)

            return _wait

        # (a) Transient miss inside grace period (3s out of 18s): stays alive, reopens socket on recovery, resumes NS+NA
        seq_a = [(wan_ok, None), (None, "no_global_v6"), (None, "no_global_v6"), (wan_ok, None)]
        idx_a = [0]
        sleeps_a = []
        stop_a = threading.Event()
        stop_a.wait = fake_wait_gen(stop_a, sleeps_a)

        def wan_transient():
            i = idx_a[0]
            idx_a[0] += 1
            return seq_a[i] if i < len(seq_a) else (None, "no_global_v6")

        with mock.patch.object(ndp, "_mono", lambda: mono_t[0]):
            rc = ndp.run_daemon(
                stop_event=stop_a,
                max_cycles=2,
                sock_factory=factory,
                rng=random.Random(1),
                wan_fn=wan_transient,
                miss_grace_s=18.0,
                miss_step_s=1.0,
            )
        self.assertEqual(rc, 0)
        self.assertEqual(len(sent_all), 4)
        self.assertEqual(sent_all[0][1][0], 135)
        self.assertEqual(sent_all[0][2][0], ndp.solicited_node_multicast(GW6))
        self.assertEqual(sent_all[1][1][0], 136)
        self.assertEqual(struct.unpack("!I", sent_all[1][1][4:8])[0], 0x60000000)
        self.assertEqual(sent_all[1][2][0], GW6)
        self.assertEqual(sleeps_a[0], 0.005)
        self.assertTrue(2.5 <= sleeps_a[1] <= 3.8)
        self.assertIn(1.0, sleeps_a)
        self.assertTrue(all(s.closed for s in socks))

        # (b) Sustained miss past grace period exits cleanly with rc=0
        sent_all[:] = []
        sleeps_b = []
        stop_b = threading.Event()
        stop_b.wait = fake_wait_gen(stop_b, sleeps_b)
        mono_t[0] = 200.0
        with mock.patch.object(ndp, "_mono", lambda: mono_t[0]):
            rc_b = ndp.run_daemon(
                stop_event=stop_b,
                sock_factory=factory,
                rng=random.Random(1),
                wan_fn=lambda: (None, "no_global_v6"),
                miss_grace_s=5.0,
                miss_step_s=1.0,
            )
        self.assertEqual(rc_b, 0)
        self.assertEqual(sent_all, [])
        self.assertGreaterEqual(sum(sleeps_b), 5.0)

        # (c) Persistent OSError from sendto while WAN stays present backs off by step_s and terminates cleanly
        err_socks = []

        class _EnobufsSock(_FakeRawSocket):
            def sendto(self, data, addr):
                raise OSError(105, "No buffer space available")

        def err_factory(_family, _stype, _proto):
            s = _EnobufsSock("keepalive", lambda: "broken", [])
            err_socks.append(s)
            return s

        sleeps_c = []
        stop_c = threading.Event()
        stop_c.wait = fake_wait_gen(stop_c, sleeps_c)
        rc_c = ndp.run_daemon(
            stop_event=stop_c,
            max_cycles=2,
            sock_factory=err_factory,
            rng=random.Random(1),
            wan_fn=lambda: (wan_ok, None),
            miss_grace_s=18.0,
            miss_step_s=0.01,
        )
        self.assertEqual(rc_c, 0)
        self.assertEqual(len(err_socks), 2)
        self.assertTrue(all(s.closed for s in err_socks))
        self.assertEqual(sleeps_c, [0.01])

    def test_journal_single_log_and_eperm_and_upstream_down(self):
        state_box = {"mode": "broken"}
        factory, fake_select, _socks, _sent = _sock_harness(lambda: state_box["mode"])
        orig_probe = ndp.probe
        logged = []
        with use_lang("en"), \
                mock.patch.object(util, "log_action", side_effect=logged.append), \
                mock.patch.object(ndp, "PROBE_A_TIMEOUT", 0.005), \
                mock.patch.object(ndp, "PROBE_B_TIMEOUT", 0.005):
            r_on = ndp.reconcile(
                self.w.runner,
                probe_fn=lambda: orig_probe(sock_factory=factory, select_fn=fake_select),
                log=util.log_action,
            )
            self.assertEqual(r_on["changed"], "enabled")
            # Logged exactly once (no duplicate) in server journal language (RU), not caller use_lang("en")
            self.assertEqual(len(logged), 1)
            self.assertIn("включена", logged[0])

            # upstream_down disables cleanly and emits dedicated upstream_down log (NOT "outer IPv6 gone")
            logged[:] = []
            state_box["mode"] = "down"
            r_down = ndp.reconcile(
                self.w.runner,
                probe_fn=lambda: orig_probe(sock_factory=factory, select_fn=fake_select),
                log=util.log_action,
            )
            self.assertEqual(r_down["changed"], "disabled")
            self.assertEqual(len(logged), 1)
            self.assertIn("шлюз IPv6 не отвечает", logged[0])

            # eperm error preserves active workaround if recorded, and detects dead service
            ndp.ensure_active(self.w.runner, ndp.discover_wan6()[0])
            r_perm = ndp.reconcile(self.w.runner, probe_fn=lambda: {"outcome": "error", "reason": "eperm", "wan": None})
            self.assertIsNone(r_perm["changed"])
            self.assertTrue(r_perm["status"]["active"])
            self.w.sysd.units[ndp.UNIT]["active"] = False
            probs, st_doc = ndp.check_with_status(
                state.load(), self.w.runner, repair=False,
                probe_fn=lambda: {"outcome": "error", "reason": "eperm", "wan": None},
            )
            self.assertEqual([p["kind"] for p in probs], ["gw_ndp"])
            self.assertFalse(st_doc["active"])

    def test_netcheck_reuses_fresh_cache_without_locking_probe(self):
        st = self.scenario(save=True)
        now_t = [1790000100.0]
        probe_calls = []
        factory, fake_select, _socks, _sent = _sock_harness(lambda: "broken")
        orig_probe = ndp.probe

        def counted_probe():
            probe_calls.append(1)
            return orig_probe(sock_factory=factory, select_fn=fake_select)

        with mock.patch.object(ndp, "_now", lambda: now_t[0]), \
                mock.patch.object(ndp, "probe", counted_probe), \
                mock.patch.object(ndp, "PROBE_A_TIMEOUT", 0.005), \
                mock.patch.object(ndp, "PROBE_B_TIMEOUT", 0.005):
            # Initial apply populates fresh runtime file and starts workaround
            ops.apply_all(self.w.runner)
            st = state.load()
            self.assertEqual(len(probe_calls), 1)
            probe_calls[:] = []

            # Consecutive netcheck/ops repair checks within RECHECK_EVERY reuse cache in ~0ms (0 raw probes!)
            now_t[0] += 60.0
            self.assertEqual([p for p in ops.check(st, self.w.runner, repair=True) if "ndp" in str(p.get("kind", ""))], [])
            now_t[0] += 60.0
            nc = netcheck.check(self.w.runner, repair=True)
            self.assertEqual([p for p in nc["problems"] if "ndp" in str(p.get("kind", ""))], [])
            self.assertEqual(probe_calls, [])

            # If unit dies inside cache window -> invariant mismatch triggers repair probe
            self.w.sysd.units[ndp.UNIT]["active"] = False
            probs = [p for p in ops.check(st, self.w.runner, repair=True) if "ndp" in str(p.get("kind", ""))]
            self.assertEqual(len(probe_calls), 1)
            self.assertEqual([p["kind"] for p in probs], ["gw_ndp"])
            self.assertTrue(probs[0]["repaired"])
            self.assertTrue(gsys.unit_active(self.w.runner, ndp.UNIT))

            # Explicit gw check (--repair or plain) ALWAYS runs live probe, and --repair probes BEFORE state.locked()
            probe_calls[:] = []
            lock_during_probe = []
            with mock.patch.object(gwcli, "_r", lambda: self.w.runner), \
                    mock.patch("sys.stdout.write"):
                held = [False]
                orig_locked = state.locked
                from contextlib import contextmanager

                @contextmanager
                def spy_locked(*a, **kw):
                    with orig_locked(*a, **kw):
                        held[0] = True
                        try:
                            yield
                        finally:
                            held[0] = False

                with mock.patch.object(state, "locked", spy_locked), \
                        mock.patch.object(ndp, "probe", lambda: (lock_during_probe.append(held[0]), counted_probe())[1]):
                    self.assertEqual(kcli.main(["gw", "check", "--repair"]), 0)
            self.assertEqual(len(probe_calls), 1)
            self.assertEqual(lock_during_probe, [False])

            # After RECHECK_EVERY expires, cached netcheck check probes again
            probe_calls[:] = []
            now_t[0] += ndp.RECHECK_EVERY + 1.0
            ops.check(st, self.w.runner, repair=True)
            self.assertEqual(len(probe_calls), 1)

    def test_teardown_disable_purge_and_bash_fallback_restore(self):
        st = self.scenario(save=True)
        factory, fake_select, _socks, _sent = _sock_harness(lambda: "broken")

        orig_probe = ndp.probe
        # 1. Disable restores sysctl and stops/removes unit
        with mock.patch.object(ndp, "probe", lambda **kw: orig_probe(sock_factory=factory, select_fn=fake_select)), \
                mock.patch.object(ndp, "PROBE_A_TIMEOUT", 0.005), \
                mock.patch.object(ndp, "PROBE_B_TIMEOUT", 0.005):
            ops.apply_all(self.w.runner)
            self.assertTrue(gsys.unit_active(self.w.runner, ndp.UNIT))
            self.assertEqual(self.w.sysctl.values["net.ipv6.neigh.eth0.ucast_solicit"], "0")
            ops.disable(self.w.runner)
            self.assertFalse(gsys.unit_active(self.w.runner, ndp.UNIT))
            self.assertFalse(os.path.exists(ndp.record_path()))
            self.assertFalse(os.path.exists(ndp.sysctl_conf_path()))
            self.assertEqual(self.w.sysctl.values["net.ipv6.neigh.eth0.ucast_solicit"], "3")
            self.assertEqual(self.w.sysctl.values["net.ipv6.neigh.eth0.mcast_solicit"], "1")

            # 2. Teardown restores without deleting state
            ops.enable(self.w.runner)
            self.assertTrue(gsys.unit_active(self.w.runner, ndp.UNIT))
            ops.teardown(self.w.runner)
            self.assertFalse(gsys.unit_active(self.w.runner, ndp.UNIT))
            self.assertEqual(self.w.sysctl.values["net.ipv6.neigh.eth0.ucast_solicit"], "3")

            # 3. Admin manual override guard: if admin changed ucast_solicit to "5", ensure_off leaves "5"
            ops.enable(self.w.runner)
            self.w.sysctl.values["net.ipv6.neigh.eth0.ucast_solicit"] = "5"
            ops.purge(self.w.runner, users=False)
            self.assertEqual(self.w.sysctl.values["net.ipv6.neigh.eth0.ucast_solicit"], "5")
            self.assertFalse(os.path.exists(gsys.unit_path(ndp.UNIT)))

            # 4. ops.purge fallback restores ucast_solicit and removes 90-kaskad-gw-ndp.conf even if disable+teardown fail
            self.w.sysctl.values["net.ipv6.neigh.eth0.ucast_solicit"] = "3"
            ops.enable(self.w.runner)
            self.assertEqual(self.w.sysctl.values["net.ipv6.neigh.eth0.ucast_solicit"], "0")
            self.assertTrue(os.path.exists(ndp.sysctl_conf_path()))
            with mock.patch.object(ops, "_stop_adapters", side_effect=errors.KaskadError("adapter boom")):
                res_p = ops.purge(self.w.runner, users=False)
            self.assertTrue(res_p["ok"])
            self.assertFalse(os.path.exists(ndp.sysctl_conf_path()))
            self.assertFalse(gsys.unit_active(self.w.runner, ndp.UNIT))
            self.assertEqual(self.w.sysctl.values["net.ipv6.neigh.eth0.ucast_solicit"], "3")

        # 4. Bash k3_gw_fallback_ndp in install.sh restores dotted interface sysctl and deletes 90-kaskad-gw-ndp.conf
        if shutil.which("jq"):
            install_sh = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(__file__))), "install.sh")
            with open(install_sh, encoding="utf-8") as sf:
                script = sf.read()
            start = script.index("k3_gw_fallback_ndp() {")
            end = script.index("\n# ══", start)
            fn_src = script[start:end]
            rec = {"v": 1, "ifaces": {"eth0.10": {
                "orig_ucast_solicit": "3", "ours_ucast_solicit": "0",
                "orig_mcast_solicit": "1", "ours_mcast_solicit": "3",
            }}}
            os.makedirs(paths.gw_dir(), exist_ok=True)
            with open(ndp.record_path(), "w", encoding="utf-8") as f:
                json.dump(rec, f)
            os.makedirs(os.path.dirname(ndp.sysctl_conf_path()), exist_ok=True)
            with open(ndp.sysctl_conf_path(), "w", encoding="utf-8") as f:
                f.write("net.ipv6.neigh.eth0/10.ucast_solicit = 0\n")

            fake_bin = os.path.join(self.root, "bin")
            os.makedirs(fake_bin, exist_ok=True)
            sys_log = os.path.join(self.root, "sysctl.calls")
            fake_sysctl = os.path.join(fake_bin, "sysctl")
            with open(fake_sysctl, "w", encoding="utf-8") as f:
                f.write(
                    "#!/usr/bin/env bash\n"
                    "if [ \"$1\" = -n ]; then\n"
                    "  case \"$2\" in\n"
                    "    *ucast_solicit) echo 0 ;;\n"
                    "    *mcast_solicit) echo 3 ;;\n"
                    "  esac\n"
                    "elif [ \"$1\" = -w ]; then\n"
                    "  echo \"$2\" >> '%s'\n"
                    "fi\n" % sys_log
                )
            os.chmod(fake_sysctl, 0o755)
            env = dict(os.environ, PATH=fake_bin + ":" + os.environ["PATH"],
                       KASKAD_ROOT=self.root, KASKAD_DIR=paths.etc())
            r = subprocess.run(["bash", "-c", fn_src + "\nk3_gw_fallback_ndp\n"], env=env, check=False)
            self.assertEqual(r.returncode, 0)
            self.assertFalse(os.path.exists(ndp.sysctl_conf_path()))
            with open(sys_log, encoding="utf-8") as clf:
                calls_txt = clf.read().splitlines()
            self.assertIn("net.ipv6.neigh.eth0/10.ucast_solicit=3", calls_txt)
            self.assertIn("net.ipv6.neigh.eth0/10.mcast_solicit=1", calls_txt)

        # 5. ensure_active failure on sysctl -w leaves NO broken 90-kaskad-gw-ndp.conf or stale ndp.json behind
        _unlink_ok = lambda p: os.unlink(p) if os.path.exists(p) else None
        _unlink_ok(ndp.record_path())
        _unlink_ok(ndp.sysctl_conf_path())
        wan_now, _ = ndp.discover_wan6()
        with mock.patch.object(ndp, "_sysctl_set", side_effect=errors.KaskadError("sysctl failed")):
            with self.assertRaises(errors.KaskadError):
                ndp.ensure_active(self.w.runner, wan_now)
        self.assertFalse(os.path.exists(ndp.sysctl_conf_path()))
        self.assertFalse(os.path.exists(ndp.record_path()))
        self.assertFalse(os.path.exists(gsys.unit_path(ndp.UNIT)))

        # 6. ensure_active failure on a new interface (eth1) when prev_rec held eth0 restores eth0 and unlinks ndp.json
        self.w.sysctl.values["net.ipv6.neigh.eth0.ucast_solicit"] = "0"
        self.w.sysctl.values["net.ipv6.neigh.eth1.ucast_solicit"] = "3"
        self.w.sysctl.values["net.ipv6.neigh.eth1.mcast_solicit"] = "3"
        util.atomic_write(ndp.record_path(), util.json_text({
            "v": 1,
            "ifaces": {
                "eth0": {
                    "orig_ucast_solicit": "3",
                    "ours_ucast_solicit": "0",
                    "orig_mcast_solicit": None,
                    "ours_mcast_solicit": None,
                },
            },
        }), 0o600)
        _write_proc_wan(iface="eth1", ifindex=3)
        wan_eth1, _ = ndp.discover_wan6()
        orig_set = ndp._sysctl_set

        def fail_eth1(runner, key, val):
            if "eth1" in key:
                raise errors.KaskadError("sysctl failed on eth1")
            return orig_set(runner, key, val)

        with mock.patch.object(ndp, "_sysctl_set", side_effect=fail_eth1):
            with self.assertRaises(errors.KaskadError):
                ndp.ensure_active(self.w.runner, wan_eth1)
        self.assertEqual(self.w.sysctl.values["net.ipv6.neigh.eth0.ucast_solicit"], "3")
        self.assertFalse(os.path.exists(ndp.record_path()))
        self.assertFalse(os.path.exists(ndp.sysctl_conf_path()))


class DiagnosticsAndPanelTest(PanelCase):
    def setUp(self):
        super().setUp()
        self._pub_patch = mock.patch.object(addresses, "is_public6", _pub6)
        self._pub_patch.start()
        self.addCleanup(self._pub_patch.stop)
        self.gateway()
        self.w.sysctl.values["net.ipv6.neigh.eth0.ucast_solicit"] = "3"

    def test_cli_check_status_and_panel_ru_en(self):
        state_box = {"mode": "ok"}
        factory, fake_select, _socks, _sent = _sock_harness(lambda: state_box["mode"])
        _write_proc_wan()

        orig_probe = ndp.probe
        with mock.patch.object(ndp, "probe", lambda **kw: orig_probe(sock_factory=factory, select_fn=fake_select)), \
                mock.patch.object(ndp, "PROBE_A_TIMEOUT", 0.005), \
                mock.patch.object(ndp, "PROBE_B_TIMEOUT", 0.005):
            # 1. Healthy host -> gw check exit 0, OK in JSON & text, clean overview (no warnings)
            with mock.patch.object(gwcli, "_r", lambda: self.w.runner):
                out_buf = []
                with mock.patch("sys.stdout.write", side_effect=out_buf.append):
                    rc = kcli.main(["gw", "check", "--json"])
                self.assertEqual(rc, 0)
                j = json.loads("".join(out_buf))
                self.assertTrue(j["ok"])
                self.assertEqual(j["problems"], [])
                self.assertEqual(j["ndp"]["state"], "ok")
                self.assertIn("OK", j["ndp"]["detail"])

            self.collect()
            ov_ok = self.ok("GET", "/api/overview")
            self.assertEqual(ov_ok["gateway"]["ndp"]["state"], "ok")
            self.assertEqual(ov_ok["warnings"], [])
            gw_ok = self.ok("GET", "/api/gw")
            self.assertEqual(gw_ok["ndp"]["state"], "ok")

            # 2. Broken unicast NDP, service not started yet -> check fails until repaired; check --repair fixes it!
            state_box["mode"] = "broken"
            with mock.patch.object(gwcli, "_r", lambda: self.w.runner):
                with mock.patch("sys.stdout.write"):
                    rc_bad = kcli.main(["gw", "check"])
                self.assertEqual(rc_bad, 1)
                with mock.patch("sys.stdout.write"):
                    rc_fix = kcli.main(["gw", "check", "--repair"])
                self.assertEqual(rc_fix, 0)
                # Subsequent plain gw check sees protected state -> returns 0 (does not fail netcheck!)
                out_buf = []
                with mock.patch("sys.stdout.write", side_effect=out_buf.append):
                    rc_prot = kcli.main(["gw", "check", "--json"])
                self.assertEqual(rc_prot, 0)
                j2 = json.loads("".join(out_buf))
                self.assertTrue(j2["ok"])
                self.assertEqual(j2["problems"], [])
                self.assertEqual((j2["ndp"]["state"], j2["ndp"]["active"]), ("workaround", True))

                # netcheck reports zero gw_ndp problems on active-protected host
                nc_res = netcheck.check(self.w.runner, repair=False)
                self.assertEqual([p for p in nc_res["problems"] if "ndp" in str(p.get("kind", ""))], [])
                self.assertEqual(ops.check(state.load(), self.w.runner, repair=False), [])

                # gw status prints active workaround line in RU and EN cleanly
                with use_lang("en"):
                    st_buf = []
                    with mock.patch("sys.stdout.write", side_effect=st_buf.append):
                        self.assertEqual(kcli.main(["gw", "status"]), 0)
                    st_text = "".join(st_buf)
                    self.assertIn("keepalive", st_text.lower())

            # render_status / overview_warning explicit lang works in both RU and EN
            self.assertIn("встроенная", ndp.overview_warning(j2["ndp"], lang="ru").lower())
            self.assertIn("keepalive", ndp.overview_warning(j2["ndp"], lang="en").lower())
            self.assertIn("защищены", ndp.render_status(j2["ndp"], lang="ru").lower())
            self.assertIn("protected", ndp.render_status(j2["ndp"], lang="en").lower())

            # live.json + /api/overview + /api/gw report broken-unicast-NDP + active workaround in RU & EN
            self.collect()
            lv, _ = live.read()
            self.assertEqual((lv["gateway"]["ndp"]["state"], lv["gateway"]["ndp"]["active"]), ("workaround", True))
            lv_en = live.localize(lv, "en")
            self.assertIn("keepalive", lv_en["gateway"]["ndp"]["detail"].lower())

            ov_prot = self.ok("GET", "/api/overview")
            self.assertEqual(ov_prot["gateway"]["ndp"]["state"], "workaround")
            self.assertTrue(any("keepalive" in w.lower() for w in ov_prot["warnings"]))
            gw_prot = self.ok("GET", "/api/gw")
            self.assertEqual((gw_prot["ndp"]["state"], gw_prot["ndp"]["active"]), ("workaround", True))

            # 3. Outer IPv6 absent -> check exit 0, absent state in JSON & status, clean gw check text, no warnings
            os.unlink(paths.P("/proc/net/ipv6_route"))
            with mock.patch.object(gwcli, "_r", lambda: self.w.runner):
                with mock.patch("sys.stdout.write"):
                    self.assertEqual(kcli.main(["gw", "check", "--repair"]), 0)
                out_buf = []
                with mock.patch("sys.stdout.write", side_effect=out_buf.append):
                    self.assertEqual(kcli.main(["gw", "check", "--json"]), 0)
                j3 = json.loads("".join(out_buf))
                self.assertEqual(j3["ndp"]["state"], "absent")
                self.assertFalse(j3["ndp"]["active"])
                txt_buf = []
                with use_lang("en"), mock.patch("sys.stdout.write", side_effect=txt_buf.append):
                    self.assertEqual(kcli.main(["gw", "check"]), 0)
                self.assertEqual("".join(txt_buf), "The gateway is fine.\n")
                st_buf = []
                with use_lang("en"), mock.patch("sys.stdout.write", side_effect=st_buf.append):
                    self.assertEqual(kcli.main(["gw", "status"]), 0)
                self.assertIn("no outer IPv6", "".join(st_buf))

    def test_cli_enable_apply_and_user_route_json_serialize_wan_mac(self):
        state_box = {"mode": "broken"}
        factory, fake_select, _socks, _sent = _sock_harness(lambda: state_box["mode"])
        _write_proc_wan()
        orig_probe = ndp.probe

        def run_json_cli(argv):
            buf = []
            err_buf = []
            with mock.patch("sys.stdout.write", side_effect=buf.append), \
                    mock.patch("sys.stderr.write", side_effect=err_buf.append):
                rc = kcli.main(argv)
            self.assertEqual(rc, 0, "cmd=%r out=%r err=%r" % (argv, "".join(buf), "".join(err_buf)))
            return json.loads("".join(buf))

        with mock.patch.object(ndp, "probe", lambda **kw: orig_probe(sock_factory=factory, select_fn=fake_select)), \
                mock.patch.object(ndp, "PROBE_A_TIMEOUT", 0.005), \
                mock.patch.object(ndp, "PROBE_B_TIMEOUT", 0.005), \
                mock.patch.object(gwcli, "_r", lambda: self.w.runner):
            # 1. outcome == "broken" (gw apply --json + gw disable/enable --json)
            j_apply = run_json_cli(["gw", "apply", "--json"])
            self.assertTrue(j_apply["ok"])
            self.assertEqual(j_apply["ndp"]["probe"]["wan"]["mac"], MAC_STR)

            j_dis = run_json_cli(["gw", "disable", "--json"])
            self.assertTrue(j_dis["ok"])
            j_en = run_json_cli(["gw", "enable", "--json"])
            self.assertTrue(j_en["ok"])
            self.assertEqual(j_en["ndp"]["probe"]["wan"]["mac"], MAC_STR)

            # 2. outcome == "ok" via _change-backed CLI mutation (gw user add + gw user route ... block --json)
            state_box["mode"] = "ok"
            j_uadd = run_json_cli(["gw", "user", "add", "NdpJsonUser", "--json"])
            self.assertTrue(j_uadd["ok"])
            uid = j_uadd["user"]["id"]
            j_uroute = run_json_cli(["gw", "user", "route", uid, "block", "--json"])
            self.assertTrue(j_uroute["ok"])
            self.assertEqual(j_uroute["apply"]["ndp"]["probe"]["wan"]["mac"], MAC_STR)

        # 3. outcome == "error" with populated wan["mac"] bytes also JSON-serializes via _probe_json_doc
        wan_err, _ = ndp.discover_wan6()
        with mock.patch.object(ndp, "probe", lambda: {"outcome": "error", "reason": "socket_error", "wan": wan_err}), \
                mock.patch.object(gwcli, "_r", lambda: self.w.runner):
            j_err = run_json_cli(["gw", "apply", "--json"])
            self.assertTrue(j_err["ok"])
            self.assertEqual(j_err["ndp"]["probe"]["wan"]["mac"], MAC_STR)

    def test_status_doc_runner_none_prefers_live_doc_active_over_stale_runtime(self):
        """REV-27-release #3: when runner is None (panel API), 10 s-fresh live_doc active wins over 12 min rt active."""
        os.makedirs(paths.gw_run_dir(), exist_ok=True)
        util.atomic_write(ndp.runtime_path(), util.json_text({
            "state": "workaround",
            "active": True,
            "broken": True,
            "iface": "eth0",
            "gw": GW6,
            "global": OUT6,
            "reason": "unicast_filtered",
            "checked_at": "2026-12-04T00:00:00Z",
            "checked_epoch": 1700000000.0,
        }), 0o644)
        live_doc = {"gateway": {"ndp": {"state": "workaround", "active": False, "broken": True,
                                        "iface": "eth0", "gw": GW6}}}
        doc = ndp.status_doc(None, live_doc=live_doc)
        self.assertEqual(doc["state"], "workaround")
        self.assertFalse(doc["active"])
        self.assertIsNone(ndp.overview_warning(doc))
        with use_lang("en"):
            self.assertEqual(ndp.status_doc(None, live_doc=live_doc)["detail"],
                             tr("gw_ndp.status.workaround_down", iface="eth0", gw=GW6))


class XrayVlessDomainStrategyTest(S1Case):
    def test_v6_literal_and_aaaa_only_vless_outbounds_and_t25_sealed(self):
        v6_lit = "vless://11111111-1111-1111-1111-111111111111@[2001:db8::50]:443?security=tls&type=tcp&flow=xtls-rprx-vision#v6lit"
        v6_dom = "vless://11111111-1111-1111-1111-111111111111@v6only.example.org:443?security=tls&type=tcp&flow=xtls-rprx-vision#v6dom"
        dual_dom = VLESS_A.replace("198.51.100.20", "dual.example.org")
        st = self.scenario(save=True)
        write_pool([VLESS_A, v6_lit, v6_dom, dual_dom, awg_line(5, name="Amsterdam")])
        pool = exits.pool(self.w.runner)
        states = dict((e["id"], "ok") for e in pool)
        dec = decision(states=states, pins={"d-00000001": pool[0]["id"]}, gw_all=pool[0]["tag"])

        def fake_addrinfo(host, *_a, **_kw):
            h = str(host).lower()
            if h == "v6only.example.org":
                return [(socket.AF_INET6, socket.SOCK_STREAM, 6, "", ("2001:db8::99", 0, 0, 0))]
            if h == "dual.example.org":
                return [
                    (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("198.51.100.44", 0)),
                    (socket.AF_INET6, socket.SOCK_STREAM, 6, "", ("2001:db8::44", 0, 0, 0)),
                ]
            raise socket.gaierror("offline")

        with mock.patch("socket.getaddrinfo", side_effect=fake_addrinfo):
            lit_e = next(e for e in pool if "2001:db8::50" in str(e.get("where")))
            v6d_e = next(e for e in pool if "v6only.example.org" in str(e.get("where")))
            du_e = next(e for e in pool if "dual.example.org" in str(e.get("where")))
            v4_e = next(e for e in pool if e["kind"] == "xray" and e not in (lit_e, v6d_e, du_e))

            self.assertEqual(xcount.family_of(lit_e), 6)
            self.assertEqual(xcount.family_of(v6d_e), 6)
            self.assertEqual(xcount.family_of(du_e), 4)
            self.assertEqual(xcount.family_of(v4_e), 4)

            cfg = xray.render(st, secrets.load(), pool, decision=dec)
            obs = dict((ob["tag"], ob) for ob in cfg["outbounds"])
            self.assertEqual(obs[lit_e["tag"]]["streamSettings"]["sockopt"]["domainStrategy"], "ForceIPv6")
            self.assertEqual(obs[v6d_e["tag"]]["streamSettings"]["sockopt"]["domainStrategy"], "ForceIPv6")
            self.assertEqual(obs[du_e["tag"]]["streamSettings"]["sockopt"]["domainStrategy"], "ForceIPv4")
            self.assertEqual(obs[v4_e["tag"]]["streamSettings"]["sockopt"]["domainStrategy"], "ForceIPv4")
            # AmneziaWG legs keep ForceIPv4 (T-25) and zero freedom leaks
            awg_e = next(e for e in pool if e["kind"] == "awg")
            self.assertEqual(obs[awg_e["tag"]]["settings"]["domainStrategy"], "ForceIPv4")
            self.assertEqual(xray.freedom_leaks(cfg), [])

            # DNS allows AAAA lookup specifically for v6only.example.org while keeping ForceIPv4 for others
            self.assertEqual(cfg["dns"]["queryStrategy"], "UseIP")
            srvs = cfg["dns"]["servers"]
            self.assertEqual(srvs[0], {"address": "localhost", "domains": ["full:v6only.example.org"],
                                       "skipFallback": True, "queryStrategy": "UseIPv6"})
            self.assertEqual(srvs[1]["queryStrategy"], "UseIPv4")
            self.assertIn("full:dual.example.org", srvs[1]["domains"])
            self.assertNotIn("full:v6only.example.org", srvs[1]["domains"])
            self.assertEqual(srvs[-1], {"address": "1.0.0.1", "queryStrategy": "UseIPv4"})

            chk = realbin.xray_check(cfg)
            if chk is not None:
                self.assertTrue(chk[0], chk[1])

    def test_server_family_idna_neg_cache_and_mip_v4_src(self):
        # Invalid/overlong IDNA label must return None cleanly with no exception or stderr traceback
        bad_host = ("a" * 70) + ".example.org"
        self.assertIsNone(exits.server_family(bad_host))

        # Negative cache avoids stalling again on repeated gaierror
        calls = []

        def fake_gai(h, *_a, **_kw):
            calls.append(h)
            if h == "v6only.example.org":
                return [(socket.AF_INET6, socket.SOCK_STREAM, 6, "", ("2001:db8::99", 0, 0, 0))]
            raise socket.gaierror("offline")

        with mock.patch("socket.getaddrinfo", side_effect=fake_gai):
            self.assertIsNone(exits.server_family("offline-neg.example.org"))
            self.assertIsNone(exits.server_family("offline-neg.example.org"))
            self.assertEqual(calls.count("offline-neg.example.org"), 1)

            v6_dom = "vless://11111111-1111-1111-1111-111111111111@v6only.example.org:443?security=tls&type=tcp#v6d"
            write_pool([VLESS_A, v6_dom])
            pool = exits.pool(self.w.runner)
            v6d_e = next(e for e in pool if "v6only.example.org" in str(e.get("where")))
            self.assertEqual(xray._aaaa_only_names(pool), ["v6only.example.org"])
            # When mp maps the exit to an IPv4 sendThrough address, neither dns_config nor _outbound_for forces IPv6
            self.assertEqual(xray._aaaa_only_names(pool, mp={"xsrc": {v6d_e["id"]: "198.51.100.5"}}), [])
            st_r = self.scenario(save=True)
            with mock.patch.object(xray, "_mip", lambda *_a: {"xsrc": {v6d_e["id"]: "198.51.100.5"}}):
                cfg_r = xray.render(st_r, secrets.load(), pool, decision=decision(
                    states={pool[0]["id"]: "ok", v6d_e["id"]: "ok"}, pins={}, gw_all=pool[0]["tag"],
                ))
            ob_r = next(o for o in cfg_r["outbounds"] if o["tag"] == v6d_e["tag"])
            self.assertEqual(ob_r["streamSettings"]["sockopt"]["domainStrategy"], "ForceIPv4")
            self.assertEqual(cfg_r["dns"]["queryStrategy"], "UseIPv4")


if __name__ == "__main__":
    unittest.main()
