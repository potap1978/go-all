"""Offline unit tests for Fix 2: censored / WhiteVPN-filtered foreign exit detection."""

import copy
import json
import os
import re
import shutil
import socket
import struct
import subprocess
import threading
import unittest
from types import SimpleNamespace
from unittest import mock

from kaskad import errors, i18n, paths, state
from kaskad.gw import assign, cli as gw_cli, cli_policy, collect, exits, filtercheck, health, live, ops, policy as P, policy_ops
from kaskad.gw.probe import fetch, run as prun
from kaskad.rules import apply as rapply
from tests.fakes_gw import write_pool, write_ru_pool
from tests.gwcase import GwCase
from tests.test_334_xray import parser as egress_parser

RU_WARN = "Возможно, стоит WhiteVPN и мешает работе"
RU_WHY = "возможно, стоит WhiteVPN и мешает работе"
RU_BADGE = "Возможен WhiteVPN"
EN_BADGE = "Possible WhiteVPN"
EX_A = "e-aaaaaaaaaa"
EX_B = "e-bbbbbbbbbb"
NOW = 1_800_000_000.0


def _dns_reply(tid, rcode=0, ip=None):
    ancount = 1 if (rcode == 0 and ip) else 0
    hdr = tid + struct.pack("!HHHHH", 0x8180 | rcode, 1, ancount, 0, 0)
    qname = b"\x09instagram\x03com\x00" + struct.pack("!HH", 1, 1)
    ans = b""
    if ancount:
        ans = b"\xc0\x0c" + struct.pack("!HHIH", 1, 1, 60, 4) + socket.inet_aton(ip)
    return hdr + qname + ans


class FilterTargetsAndDnsTest(unittest.TestCase):
    def test_probe_targets_json_has_filter_domains_and_no_doh_dot(self):
        path = os.path.join(os.path.dirname(exits.__file__), "probe_targets.json")
        with open(path, encoding="utf-8") as f:
            doc = json.load(f)
        self.assertGreaterEqual(len(doc["abroad"]["filter_domains"]), 2)
        self.assertEqual(doc["ru"]["filter_domains"], [])
        doh_ips = set(rapply.DOH4) | set(rapply.DOH6)
        for ip, port in filtercheck._dns_targets():
            self.assertEqual(port, 53)
            self.assertFalse(port in (rapply.DOH_PORT, rapply.DOT_PORT))
            self.assertNotIn((ip, port), {(d, 443) for d in doh_ips})

    def test_dns_targets_reject_doh_dot_and_private_ips(self):
        got = filtercheck._dns_targets([("1.1.1.1", 443), ("8.8.8.8", 853), ("127.0.0.1", 53),
                                        ("10.0.0.1", 53), ("1.1.1.1", 53)])
        self.assertEqual(got, [("1.1.1.1", 53)])

    def test_parse_dns_response_codes_and_safety(self):
        tid = b"\x12\x34"
        self.assertEqual(filtercheck.parse_dns_response(_dns_reply(tid, rcode=5), tid), ("dns_refused", None))
        self.assertEqual(filtercheck.parse_dns_response(_dns_reply(tid, rcode=3), tid), ("dns_nxdomain", None))
        self.assertEqual(filtercheck.parse_dns_response(_dns_reply(tid, rcode=0, ip="157.240.1.174"), tid),
                         ("ok", "157.240.1.174"))
        # H10: standard sinkholes (0.0.0.0, 127.0.0.1) map to dns_sinkhole; RFC1918/CGNAT stay inconclusive.
        self.assertEqual(filtercheck.parse_dns_response(_dns_reply(tid, rcode=0, ip="127.0.0.1"), tid),
                         ("dns_sinkhole", None))
        self.assertEqual(filtercheck.parse_dns_response(_dns_reply(tid, rcode=0, ip="0.0.0.0"), tid),
                         ("dns_sinkhole", None))
        for non_sink in ("10.0.0.1", "172.16.0.1", "192.168.1.1", "100.64.0.1"):
            self.assertEqual(filtercheck.parse_dns_response(_dns_reply(tid, rcode=0, ip=non_sink), tid),
                             ("inconclusive", None), non_sink)
        self.assertEqual(filtercheck.parse_dns_response(_dns_reply(tid, rcode=5), b"\x00\x00"),
                         ("inconclusive", None))
        # QR=0 query packet with rcode=5 must be rejected as inconclusive (Finding 7).
        qr0 = tid + struct.pack("!HHHHH", 0x0105, 1, 0, 0, 0) + b"\x01x\x03com\x00\x00\x01\x00\x01"
        self.assertEqual(filtercheck.parse_dns_response(qr0, tid), ("inconclusive", None))
        # WORST_S covers full sequential worst case (Finding 7).
        self.assertGreaterEqual(
            filtercheck.WORST_S,
            filtercheck.CONTROL_TIMEOUT + 2 * (2 * filtercheck.DNS_TIMEOUT + filtercheck.CONNECT_TIMEOUT),
        )

    def test_loopback_dns_control_socks_and_bad_url(self):
        # 1. _dns_query_tcp over local loopback socket
        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        srv.bind(("127.0.0.1", 0))
        srv.listen(1)
        port = srv.getsockname()[1]

        def serve_dns():
            conn, _ = srv.accept()
            with conn:
                ln = struct.unpack("!H", conn.recv(2))[0]
                req = conn.recv(ln)
                resp = _dns_reply(req[:2], rcode=5)
                conn.sendall(struct.pack("!H", len(resp)) + resp)
            srv.close()

        t = threading.Thread(target=serve_dns, daemon=True)
        t.start()

        class _LoopVia:
            kind = "awg"
            def connect(self, _ip, _p, timeout):
                s = socket.create_connection(("127.0.0.1", port), timeout=timeout)
                return s

        self.assertEqual(filtercheck._dns_query_tcp(_LoopVia(), "1.1.1.1", 53, "instagram.com", 2.0),
                         ("dns_refused", None))
        t.join(2.0)

        # 2. _control_http_204 handles malformed URL port and CRLF without raising
        srv_h = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        srv_h.bind(("127.0.0.1", 0))
        srv_h.listen(1)
        hport = srv_h.getsockname()[1]
        seen = []

        def serve_http():
            conn, _ = srv_h.accept()
            with conn:
                seen.append(conn.recv(512))
                conn.sendall(b"HTTP/1.1 204 No Content\r\n\r\n")
            srv_h.close()

        t2 = threading.Thread(target=serve_http, daemon=True)
        t2.start()

        class _LoopHttpVia:
            kind = "awg"
            def connect(self, _ip, _p, timeout):
                return socket.create_connection(("127.0.0.1", hport), timeout=timeout)

        with mock.patch.object(filtercheck, "_dns_query_tcp", return_value=("ok", "104.16.123.96")):
            code = filtercheck._control_http_204(_LoopHttpVia(), "http://cp.cloudflare.com:99999/bad\r\nInject: 1",
                                                 [("1.1.1.1", 53)], timeout=2.0)
        t2.join(2.0)
        self.assertEqual(code, 204)
        self.assertNotIn(b"Inject:", seen[0])

        # 3. _socks_connect_domain + rep=2 mapped to connect_drop
        srv_s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        srv_s.bind(("127.0.0.1", 0))
        srv_s.listen(1)
        sport = srv_s.getsockname()[1]

        def serve_socks():
            conn, _ = srv_s.accept()
            with conn:
                conn.recv(3)
                conn.sendall(b"\x05\x00")
                conn.recv(128)
                conn.sendall(b"\x05\x02\x00\x01\x00\x00\x00\x00\x00\x00")  # rep=2: not allowed by ruleset
            srv_s.close()

        t3 = threading.Thread(target=serve_socks, daemon=True)
        t3.start()
        self.assertEqual(filtercheck._tls_connect_check(fetch.Via("xray", port=sport), "instagram.com", None, 2.0),
                         "connect_drop")
        t3.join(2.0)

    def test_xray_control_http_204_resolves_via_tcp_dns_first_and_falls_back_to_socks(self):
        # H13: xray control check resolves via exit TCP :53 and dials IPv4 (avoiding IPOnDemand/gw-dns-int).
        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        srv.bind(("127.0.0.1", 0))
        srv.listen(1)
        hport = srv.getsockname()[1]

        def serve():
            conn, _ = srv.accept()
            with conn:
                conn.recv(512)
                conn.sendall(b"HTTP/1.1 204 No Content\r\n\r\n")
            srv.close()

        t = threading.Thread(target=serve, daemon=True)
        t.start()

        dialed = []

        class _XrayVia:
            kind = "xray"
            port = 12701

            def connect(self, ip, p, timeout):
                dialed.append((ip, p))
                return socket.create_connection(("127.0.0.1", hport), timeout=timeout)

        with mock.patch.object(filtercheck, "_dns_query_tcp", return_value=("ok", "104.16.123.96")), \
             mock.patch.object(filtercheck, "_socks_connect_domain", side_effect=AssertionError("must not use ATYP=domain")):
            code = filtercheck._control_http_204(_XrayVia(), "http://cp.cloudflare.com/generate_204",
                                                 [("1.1.1.1", 53)], timeout=2.0)
        t.join(2.0)
        self.assertEqual(code, 204)
        self.assertEqual(dialed, [("104.16.123.96", 80)])

        # Fallback to _socks_connect_domain on xray when TCP :53 fails to resolve.
        srv2 = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        srv2.bind(("127.0.0.1", 0))
        srv2.listen(1)
        hport2 = srv2.getsockname()[1]

        def serve2():
            conn, _ = srv2.accept()
            with conn:
                conn.recv(512)
                conn.sendall(b"HTTP/1.1 204 No Content\r\n\r\n")
            srv2.close()

        t2 = threading.Thread(target=serve2, daemon=True)
        t2.start()
        fb_calls = []

        def fake_socks(port, host, dport, timeout):
            fb_calls.append((port, host, dport))
            return socket.create_connection(("127.0.0.1", hport2), timeout=timeout)

        with mock.patch.object(filtercheck, "_dns_query_tcp", return_value=("inconclusive", None)), \
             mock.patch.object(filtercheck, "_socks_connect_domain", side_effect=fake_socks):
            code2 = filtercheck._control_http_204(_XrayVia(), "http://cp.cloudflare.com/generate_204",
                                                  [("1.1.1.1", 53)], timeout=2.0)
        t2.join(2.0)
        self.assertEqual(code2, 204)
        self.assertEqual(fb_calls, [(12701, "cp.cloudflare.com", 80)])


class FilterClassifyAndCheckTest(unittest.TestCase):
    def test_classify_matrix(self):
        r = filtercheck.classify(204, {"instagram.com": "dns_refused", "x.com": "dns_nxdomain"})
        self.assertIs(r["filtered"], True)
        r = filtercheck.classify(204, {"instagram.com": "connect_drop", "x.com": "connect_drop"})
        self.assertIs(r["filtered"], True)
        r = filtercheck.classify(204, {"instagram.com": "dns_refused", "x.com": "ok"})
        self.assertIs(r["filtered"], False)
        r = filtercheck.classify(503, {"instagram.com": "dns_refused", "x.com": "dns_nxdomain"})
        self.assertIsNone(r["filtered"])
        r = filtercheck.classify(None, {"instagram.com": "dns_refused", "x.com": "dns_nxdomain"})
        self.assertIsNone(r["filtered"])
        r = filtercheck.classify(204, {"instagram.com": "dns_refused", "x.com": "inconclusive"})
        self.assertIsNone(r["filtered"])

    def test_check_exit_whitevpn_signature(self):
        via = fetch.Via("awg", mark=257)
        res = filtercheck.check_exit(
            via,
            domains=("instagram.com", "x.com"),
            dns_targets=[("1.1.1.1", 53)],
            control_fn=lambda v, u: 204,
            dns_fn=lambda v, d: ("dns_refused" if d == "instagram.com" else "dns_nxdomain", None),
        )
        self.assertIs(res["filtered"], True)
        self.assertEqual(res["domains"], {"instagram.com": "dns_refused", "x.com": "dns_nxdomain"})

    def test_check_exit_awg_dns_sinkhole_flagged_and_rfc1918_inconclusive(self):
        # H10: 0.0.0.0 / 127.0.0.1 DNS sinkholes flag filtered=True on AWG exits; RFC1918/CGNAT stay inconclusive.
        via = fetch.Via("awg", mark=257)
        res = filtercheck.check_exit(
            via,
            domains=("instagram.com", "x.com"),
            dns_targets=[("1.1.1.1", 53)],
            control_fn=lambda v, u: 204,
            dns_fn=lambda v, d: ("dns_sinkhole", None),
            tls_fn=lambda v, d, ip: (_ for _ in ()).throw(AssertionError("sinkhole must not dial TLS")),
        )
        self.assertIs(res["filtered"], True)
        self.assertEqual(res["domains"], {"instagram.com": "dns_sinkhole", "x.com": "dns_sinkhole"})

        # Mixed: sinkhole on one domain + refused on the other -> filtered=True
        res_mix = filtercheck.check_exit(
            via,
            domains=("instagram.com", "x.com"),
            dns_targets=[("1.1.1.1", 53)],
            control_fn=lambda v, u: 204,
            dns_fn=lambda v, d: ("dns_sinkhole" if d == "instagram.com" else "dns_refused", None),
        )
        self.assertIs(res_mix["filtered"], True)

        # RFC1918 / CGNAT returned by parse_dns_response -> inconclusive -> filtered=None
        res_priv = filtercheck.check_exit(
            via,
            domains=("instagram.com", "x.com"),
            dns_targets=[("1.1.1.1", 53)],
            control_fn=lambda v, u: 204,
            dns_fn=lambda v, d: filtercheck.parse_dns_response(_dns_reply(b"\x12\x34", rcode=0, ip="100.64.0.1"), b"\x12\x34"),
        )
        self.assertIsNone(res_priv["filtered"])
        self.assertEqual(res_priv["status"], "inconclusive")

    def test_check_exit_connect_drop_after_dns_ok(self):
        via = fetch.Via("awg", mark=257)
        res = filtercheck.check_exit(
            via,
            domains=("instagram.com", "x.com"),
            dns_targets=[("1.1.1.1", 53)],
            control_fn=lambda v, u: 204,
            dns_fn=lambda v, d: ("ok", "157.240.1.174" if d == "instagram.com" else "104.244.42.1"),
            tls_fn=lambda v, d, ip: "connect_drop",
        )
        self.assertIs(res["filtered"], True)

    def test_check_exit_single_domain_failure_not_filtered(self):
        via = fetch.Via("awg", mark=257)
        res = filtercheck.check_exit(
            via,
            domains=("instagram.com", "x.com"),
            dns_targets=[("1.1.1.1", 53)],
            control_fn=lambda v, u: 204,
            dns_fn=lambda v, d: ("ok", "157.240.1.174"),
            tls_fn=lambda v, d, ip: "connect_drop" if d == "instagram.com" else "ok",
        )
        self.assertIs(res["filtered"], False)

    def test_check_exit_dns_inconclusive_xray_falls_back_to_socks_tls(self):
        calls = []
        via_x = fetch.Via("xray", port=12701)
        res = filtercheck.check_exit(
            via_x,
            domains=("instagram.com", "x.com"),
            dns_targets=[("1.1.1.1", 53)],
            control_fn=lambda v, u: 204,
            dns_fn=lambda v, d: ("inconclusive", None),
            tls_fn=lambda v, d, ip: (calls.append((d, ip)), "connect_drop")[1],
        )
        self.assertIs(res["filtered"], True)
        self.assertEqual(calls, [("instagram.com", None), ("x.com", None)])

        via_a = fetch.Via("awg", mark=257)
        res_a = filtercheck.check_exit(
            via_a,
            domains=("instagram.com", "x.com"),
            dns_targets=[("1.1.1.1", 53)],
            control_fn=lambda v, u: 204,
            dns_fn=lambda v, d: ("inconclusive", None),
        )
        self.assertIsNone(res_a["filtered"])


class HealthPolicyAndUiTest(unittest.TestCase):
    def _eval(self, preset, filt_a, filt_b):
        grp = P.default_group(P.MAIN, "abroad", preset=preset, exits=[EX_A, EX_B])
        pol = {"groups": [grp]}
        base_obs = {
            "enabled": True, "kind": "xray",
            "probes": [{"ok": True, "rtt": 40.0, "at": 100.0}],
        }
        obs = {
            EX_A: dict(base_obs, filtered=filt_a),
            EX_B: dict(base_obs, filtered=filt_b),
        }
        hs, _ev = health.evaluate({}, obs, pol, {"now": NOW, "mono": 100.0}, NOW)
        return hs, pol

    def test_compat_warns_without_demoting(self):
        filt_on = {"on": True, "at": NOW, "control_status": 204, "domains": {"instagram.com": "dns_refused", "x.com": "dns_nxdomain"}}
        hs, _pol = self._eval("compat", filt_on, {"on": False, "at": NOW, "control_status": 204, "domains": {"instagram.com": "ok", "x.com": "ok"}})
        self.assertIn("filtered", hs[EX_A]["reasons"])
        self.assertEqual(hs[EX_A]["state"], "ok")
        self.assertNotIn("filtered", hs[EX_B]["reasons"])

    def test_strict_prefers_unfiltered_and_never_blackholes(self):
        filt_on = {"on": True, "at": NOW, "control_status": 204, "domains": {"instagram.com": "dns_refused", "x.com": "connect_drop"}}
        filt_off = {"on": False, "at": NOW, "control_status": 204, "domains": {"instagram.com": "ok", "x.com": "ok"}}
        hs, pol = self._eval("strict", filt_on, filt_off)
        self.assertEqual(hs[EX_A]["state"], "degraded")
        self.assertIn("filtered", hs[EX_A]["reasons"])
        self.assertEqual(hs[EX_B]["state"], "ok")
        self.assertEqual(assign.pick_new("dev-1", P.MAIN, hs, pol), EX_B)

        # When every abroad exit is filtered, traffic still uses degraded exits (no blackhole).
        hs_all, pol_all = self._eval("strict", filt_on, filt_on)
        self.assertEqual(hs_all[EX_A]["state"], "degraded")
        self.assertEqual(hs_all[EX_B]["state"], "degraded")
        self.assertIn(assign.pick_new("dev-1", P.MAIN, hs_all, pol_all), (EX_A, EX_B))

    def test_ru_role_ignores_filtered(self):
        grp = P.default_group("g-ru", "ru", preset="ru_home", exits=[EX_A])
        pol = {"groups": [grp]}
        obs = {EX_A: {"enabled": True, "kind": "awg", "probes": [{"ok": True, "rtt": 20.0, "at": 100.0}],
                      "filtered": {"on": True, "at": NOW, "control_status": 204, "domains": {"instagram.com": "dns_refused", "x.com": "dns_nxdomain"}}}}
        hs, _ = health.evaluate({}, obs, pol, {"now": NOW, "mono": 100.0}, NOW)
        self.assertNotIn("filtered", hs[EX_A]["reasons"])
        self.assertEqual(hs[EX_A]["state"], "ok")

    def test_degraded_event_and_cli_policy_and_move_to_ru(self):
        # Finding 1: strict transition ok -> degraded due to filtered emits why="filtered" and clean RU/EN text.
        grp = P.default_group(P.MAIN, "abroad", preset="strict", exits=[EX_A])
        pol = {"groups": [grp]}
        ok_obs = {EX_A: {"enabled": True, "kind": "xray", "probes": [{"ok": True, "rtt": 40.0, "at": 100.0}]}}
        hs1, _ = health.evaluate({}, ok_obs, pol, {"now": NOW, "mono": 100.0}, NOW)
        filt_obs = {EX_A: {"enabled": True, "kind": "xray", "probes": [{"ok": True, "rtt": 40.0, "at": 110.0}],
                           "filtered": {"on": True, "at": NOW, "control_status": True,
                                        "domains": {"instagram.com": "dns_refused", "x.com": "dns_nxdomain"}}}}
        hs2, evs = health.evaluate(hs1, filt_obs, pol, {"now": NOW + 10, "mono": 110.0}, NOW + 10)
        self.assertIsNone(hs2[EX_A]["filtered"]["control_status"])  # Finding 9: bool rejected
        deg = [ev for ev in evs if ev.get("kind") == "exit_degraded"]
        self.assertEqual(len(deg), 1)
        self.assertEqual(deg[0]["why"], "filtered")
        ev_live = {"kind": "exit_degraded", "key": "gw_live.event.exit_degraded",
                   "args": dict(deg[0], name="DE-1")}
        ru_txt = live.event_text(ev_live, "ru")
        en_txt = live.event_text(ev_live, "en")
        self.assertIn("WhiteVPN", ru_txt)
        self.assertIn("WhiteVPN", en_txt)
        self.assertNotIn("замер  вышел", ru_txt)
        self.assertNotIn("reading of  crossed", en_txt)

        # Finding 5: cli_policy._reason_words renders filtered reason.
        self.assertTrue(cli_policy._reason_words({"reasons": [{"code": "filtered", "args": {}}]}, {}))

        # Finding 3: moving a filtered exit to an ru group clears h["filtered"].
        ru_grp = P.default_group("g-ru", "ru", preset="ru_home", exits=[EX_A])
        hs_ru, _ = health.evaluate(hs2, {EX_A: {"enabled": True, "kind": "awg",
                                                "probes": [{"ok": True, "rtt": 20.0, "at": 120.0}]}},
                                   {"groups": [ru_grp]}, {"now": NOW + 20, "mono": 120.0}, NOW + 20)
        self.assertIsNone(hs_ru[EX_A]["filtered"])
        self.assertNotIn("filtered", hs_ru[EX_A]["reasons"])

    def test_exact_ru_and_en_warning_strings(self):
        self.assertEqual(i18n.tr("gw_exits.warn.filtered", "ru"), RU_WARN)
        self.assertEqual(i18n.tr("gw_exits.warn.filtered", "en"), "WhiteVPN may be installed and blocking sites")
        static_dir = os.path.join(os.path.dirname(exits.__file__), "..", "panel", "static")
        with open(os.path.join(static_dir, "pages", "exits-groups-i18n-ru.js"), encoding="utf-8") as f:
            eg_ru = f.read()
        with open(os.path.join(static_dir, "pages", "exits-groups-i18n-en.js"), encoding="utf-8") as f:
            eg_en = f.read()
        with open(os.path.join(static_dir, "i18n-ru.js"), encoding="utf-8") as f:
            app_ru = f.read()
        with open(os.path.join(static_dir, "i18n-en.js"), encoding="utf-8") as f:
            app_en = f.read()
        self.assertIn('"ep.filtered": "%s"' % RU_BADGE, eg_ru)
        self.assertIn('"ep.why.filtered": "%s"' % RU_WHY, eg_ru)
        self.assertIn('"ep.filtered": "%s"' % EN_BADGE, eg_en)
        self.assertIn('"ex.filtered": "%s"' % RU_BADGE, app_ru)
        self.assertIn('"ex.filteredTip": "%s"' % RU_WARN, app_ru)
        self.assertIn('"ex.filtered": "%s"' % EN_BADGE, app_en)


class GwCheckAndPreviewTest(GwCase):
    def setUp(self):
        super().setUp()
        self.link = ("vless://11111111-2222-3333-4444-555555555555@203.0.113.10:443"
                     "?type=tcp&security=reality&pbk=8FXcm8haAt5zxGJFC6-71alFTj_LhAL5hbOx7QBE6lc"
                     "&sid=0123abcd&sni=www.microsoft.com&fp=safari#fin")
        write_pool([self.link])
        self.eid = exits.pool_id(self.link)
        st = state.load()
        st["engine"] = "nft"
        st["gateway"]["enabled"] = True
        state.save(st)
        self.snap = {
            "at": NOW, "pool": [self.eid],
            "exits": {
                self.eid: {
                    "alive": True, "state": "ok", "reasons": ["filtered"],
                    "filtered": {"on": True, "at": NOW, "control_status": 204,
                                 "domains": {"instagram.com": "dns_refused", "x.com": "dns_nxdomain"}},
                }
            },
        }
        os.makedirs(os.path.dirname(exits.snapshot_path()), exist_ok=True)
        with open(exits.snapshot_path(), "w", encoding="utf-8") as f:
            json.dump(self.snap, f)

    def test_public_and_state_text_surface_warning(self):
        e = {"id": self.eid, "index": 1, "kind": "xray", "proto": "vless", "role": "abroad", "where": "203.0.113.10:443"}
        row = exits.public(e, state.load(), self.snap)
        self.assertTrue(row["filtered"])
        self.assertEqual(row["filter_domains"], ["instagram.com", "x.com"])
        self.assertEqual(row["filter_warning"], RU_WARN)
        row["usable"] = True
        self.assertIn(RU_WARN, exits.state_text(row))
        # Finding 5: dead exit must not surface "Exit responds, but filters..."
        dead_snap = {"at": NOW, "pool": [self.eid],
                     "exits": {self.eid: {"alive": False, "state": "off", "reasons": ["dead", "filtered"],
                                          "filtered": self.snap["exits"][self.eid]["filtered"]}}}
        dead_row = exits.public(e, state.load(), dead_snap)
        self.assertNotIn("filtered", dead_row)
        self.assertNotIn("filter_warning", dead_row)

        # H11 + review: policy_ops.exit_fields suppresses stale filtered AND strips "filtered" from reasons
        # on dead, disabled, gw_off, no_data, and standby exits (cli_policy._reason_words stays clean).
        st_live = state.load()
        dead_fields = policy_ops.exit_fields(st_live, [copy.deepcopy(dead_row)], snap=dead_snap, now=NOW)
        self.assertFalse(dead_fields[0]["filtered"])
        self.assertEqual(dead_fields[0]["filter_domains"], [])
        self.assertNotIn("filter_warning", dead_fields[0])
        self.assertNotIn("filtered", [x["code"] for x in dead_fields[0]["reasons"]])
        self.assertNotIn(i18n.tr("gw_cli.reason.filtered"), cli_policy._reason_words(dead_fields[0], {}))

        st_dis = copy.deepcopy(st_live)
        st_dis["gateway"].setdefault("exits", {})[self.eid] = {"enabled": False}
        dis_row = exits.public(e, st_dis, self.snap)
        dis_fields = policy_ops.exit_fields(st_dis, [copy.deepcopy(dis_row)], snap=self.snap, now=NOW)
        self.assertFalse(dis_fields[0]["filtered"])
        self.assertEqual(dis_fields[0]["filter_domains"], [])
        self.assertNotIn("filtered", [x["code"] for x in dis_fields[0]["reasons"]])
        self.assertEqual(cli_policy._reason_words(dis_fields[0], {}), [])

        st_off = copy.deepcopy(st_live)
        st_off["gateway"]["enabled"] = False
        off_row = exits.public(e, st_off, self.snap)
        off_fields = policy_ops.exit_fields(st_off, [copy.deepcopy(off_row)], snap=self.snap, now=NOW)
        self.assertFalse(off_fields[0]["filtered"])
        self.assertEqual(off_fields[0]["filter_domains"], [])
        self.assertNotIn("filtered", [x["code"] for x in off_fields[0]["reasons"]])
        self.assertEqual(cli_policy._reason_words(off_fields[0], {}), [])

        nodata_row = exits.no_data(copy.deepcopy(row))
        self.assertNotIn("filtered", nodata_row)
        self.assertNotIn("filter_warning", nodata_row)
        nodata_fields = policy_ops.exit_fields(st_live, [copy.deepcopy(nodata_row)], snap=self.snap, now=NOW)
        self.assertFalse(nodata_fields[0]["filtered"])
        self.assertNotIn("filtered", [x["code"] for x in nodata_fields[0]["reasons"]])
        self.assertEqual(cli_policy._reason_words(nodata_fields[0], {}), [])

        standby_snap = {"at": NOW, "pool": [self.eid],
                        "exits": {self.eid: {"alive": True, "state": "standby",
                                             "reasons": ["manual_standby", "filtered"],
                                             "filtered": self.snap["exits"][self.eid]["filtered"]}}}
        standby_row = exits.public(e, st_live, standby_snap)
        standby_fields = policy_ops.exit_fields(st_live, [copy.deepcopy(standby_row)], snap=standby_snap, now=NOW)
        self.assertFalse(standby_fields[0]["filtered"])
        self.assertNotIn("filtered", [x["code"] for x in standby_fields[0]["reasons"]])
        self.assertNotIn(i18n.tr("gw_cli.reason.filtered"), cli_policy._reason_words(standby_fields[0], {}))

        # Alive enabled ok/degraded exit keeps filtered=True and {"code": "filtered", "args": {}}.
        alive_fields = policy_ops.exit_fields(st_live, [copy.deepcopy(row)], snap=self.snap, now=NOW)
        self.assertTrue(alive_fields[0]["filtered"])
        self.assertEqual(alive_fields[0]["filter_domains"], ["instagram.com", "x.com"])
        self.assertIn({"code": "filtered", "args": {}}, alive_fields[0]["reasons"])
        self.assertIn(i18n.tr("gw_cli.reason.filtered"), cli_policy._reason_words(alive_fields[0], {}))

        deg_snap = {"at": NOW, "pool": [self.eid],
                    "exits": {self.eid: {"alive": True, "state": "degraded", "reasons": ["filtered"],
                                         "filtered": self.snap["exits"][self.eid]["filtered"]}}}
        deg_row = exits.public(e, st_live, deg_snap)
        deg_fields = policy_ops.exit_fields(st_live, [copy.deepcopy(deg_row)], snap=deg_snap, now=NOW)
        self.assertTrue(deg_fields[0]["filtered"])
        self.assertIn({"code": "filtered", "args": {}}, deg_fields[0]["reasons"])

    def test_dead_exit_does_not_surface_filtered_in_preview_or_check(self):
        # H11: dead in-pool exit must not surface stale filtered warning in exit_preview or ops.check.
        dead_snap = {
            "at": NOW, "pool": [self.eid],
            "exits": {
                self.eid: {
                    "alive": False, "state": "off", "reasons": ["dead", "filtered"],
                    "filtered": self.snap["exits"][self.eid]["filtered"],
                }
            },
        }
        with open(exits.snapshot_path(), "w", encoding="utf-8") as f:
            json.dump(dead_snap, f)

        p = egress_parser()
        with mock.patch.object(exits, "load_parser", lambda runner=None: p):
            res = ops.exit_preview(self.w.runner, self.link)
        self.assertTrue(res["items"][0]["in_pool"])
        self.assertNotIn("filtered", res["items"][0])
        self.assertNotIn("filter_warning", res["items"][0])

        with mock.patch.object(ops.net, "routing_problems", lambda *a, **k: []), \
             mock.patch.object(ops.net, "routing_conflicts", lambda *a, **k: []), \
             mock.patch.object(ops.net, "rp_problems", lambda *a, **k: []), \
             mock.patch.object(ops.net, "ip6_problems", lambda *a, **k: []), \
             mock.patch.object(ops.compat, "available", lambda *a, **k: False), \
             mock.patch.object(ops, "booting", lambda *a, **k: False), \
             mock.patch.object(ops.exits, "pool", lambda *a, **k: [{"id": self.eid, "index": 1, "kind": "xray", "role": "abroad"}]), \
             mock.patch.object(ops.xray, "ru_open", lambda *a, **k: False), \
             mock.patch.object(ops.xray, "needed", lambda *a, **k: False), \
             mock.patch.object(ops.gsys, "unit_active", lambda *a, **k: True), \
             mock.patch.object(ops.gsys, "unit_enabled", lambda *a, **k: True), \
             mock.patch.object(ops.dns, "check", lambda *a, **k: []), \
             mock.patch.object(ops.gsys, "stale_check", lambda *a, **k: []), \
             mock.patch.object(ops.ndp, "check", lambda *a, **k: []):
            probs = ops.check(state.load(), self.w.runner, repair=False)
            self.assertEqual([x for x in probs if x["kind"] == "gw_exit_filtered"], [])
            probs_probe = ops.check(state.load(), self.w.runner, repair=False, filter_probe=filtercheck.probe_pool)
            self.assertEqual([x for x in probs_probe if x["kind"] == "gw_exit_filtered"], [])

    def test_exit_preview_skips_stale_filtered_for_ru_exit(self):
        p = egress_parser()
        write_ru_pool([self.link])
        with mock.patch.object(exits, "load_parser", lambda runner=None: p):
            res = ops.exit_preview(self.w.runner, self.link)
        self.assertNotIn("filter_warning", res["items"][0])

    def test_probe_pool_skips_disabled_and_inconclusive_keeps_snapshot_and_cli_conflict(self):
        seen_ids = []
        filtercheck.probe_pool(
            [{"id": "e-dis", "index": 1, "kind": "xray", "role": "abroad", "enabled": False},
             {"id": "e-ok", "index": 2, "kind": "xray", "role": "abroad", "enabled": True}],
            check_fn=lambda via: seen_ids.append(via.port) or {"filtered": False},
        )
        self.assertEqual(seen_ids, [12702])
        with self.assertRaises(errors.KaskadError):
            gw_cli.cmd_check(SimpleNamespace(repair=True, probe_filter=True, json=False, quiet=False))

    def test_exit_preview_surfaces_snapshot_warning_for_in_pool_exit(self):
        p = egress_parser()
        with mock.patch.object(exits, "load_parser", lambda runner=None: p):
            res = ops.exit_preview(self.w.runner, self.link)
        self.assertEqual(len(res["items"]), 1)
        self.assertTrue(res["items"][0]["in_pool"])
        self.assertTrue(res["items"][0]["filtered"])
        self.assertEqual(res["items"][0]["filter_warning"], RU_WARN)

    def test_collect_results_ingests_filter_kind(self):
        prun_doc = {
            "seq": 5,
            "results": [
                {"seq": 4, "exit": self.eid, "kind": "filter", "filtered": True, "control_status": 204,
                 "domains": {"instagram.com": "dns_refused", "x.com": "dns_nxdomain"}, "at": int(NOW)},
                {"seq": 5, "exit": EX_B, "kind": "filter", "filtered": None, "control_status": None,
                 "domains": {}, "at": int(NOW)},
            ],
        }
        old_seq = collect.MEM.probe_seq
        collect.MEM.probe_seq = 0
        try:
            with mock.patch("kaskad.gw.probe.run.read_results", return_value=prun_doc):
                got, _rows, _gpass = collect._results()
        finally:
            collect.MEM.probe_seq = old_seq
        self.assertEqual(got[self.eid]["filtered"]["on"], True)
        self.assertEqual(got[self.eid]["filtered"]["domains"],
                         {"instagram.com": "dns_refused", "x.com": "dns_nxdomain"})
        self.assertNotIn("filtered", got.get(EX_B) or {})

    def test_ops_check_surfaces_gw_exit_filtered_only_when_not_repair(self):
        with mock.patch.object(ops.net, "routing_problems", lambda *a, **k: []), \
             mock.patch.object(ops.net, "routing_conflicts", lambda *a, **k: []), \
             mock.patch.object(ops.net, "rp_problems", lambda *a, **k: []), \
             mock.patch.object(ops.net, "ip6_problems", lambda *a, **k: []), \
             mock.patch.object(ops.compat, "available", lambda *a, **k: False), \
             mock.patch.object(ops, "booting", lambda *a, **k: False), \
             mock.patch.object(ops.exits, "pool", lambda *a, **k: [{"id": self.eid, "index": 1, "kind": "xray", "role": "abroad"}]), \
             mock.patch.object(ops.xray, "ru_open", lambda *a, **k: False), \
             mock.patch.object(ops.xray, "needed", lambda *a, **k: False), \
             mock.patch.object(ops.gsys, "unit_active", lambda *a, **k: True), \
             mock.patch.object(ops.gsys, "unit_enabled", lambda *a, **k: True), \
             mock.patch.object(ops.dns, "check", lambda *a, **k: []), \
             mock.patch.object(ops.gsys, "stale_check", lambda *a, **k: []), \
             mock.patch.object(ops.ndp, "check", lambda *a, **k: []):
            probs = ops.check(state.load(), self.w.runner, repair=False)
            filt = [x for x in probs if x["kind"] == "gw_exit_filtered"]
            self.assertEqual(len(filt), 1)
            self.assertIn(RU_WARN, filt[0]["detail"])

            probs_rep = ops.check(state.load(), self.w.runner, repair=True)
            self.assertEqual([x for x in probs_rep if x["kind"] == "gw_exit_filtered"], [])

            probs_live = ops.check(
                state.load(), self.w.runner, repair=False,
                filter_probe=lambda pool, snap: {self.eid: {"filtered": False}},
            )
            self.assertEqual([x for x in probs_live if x["kind"] == "gw_exit_filtered"], [])

            # Finding 4: inconclusive live result preserves confirmed snapshot warning.
            probs_inc = ops.check(
                state.load(), self.w.runner, repair=False,
                filter_probe=lambda pool, snap: {self.eid: {"filtered": None}},
            )
            self.assertEqual(len([x for x in probs_inc if x["kind"] == "gw_exit_filtered"]), 1)


class ProbeRunDoFilterTest(unittest.TestCase):
    def test_do_filter_respects_role_cap_and_interval(self):
        class _FakeExit:
            def __init__(self, eid, role="abroad", enabled=True, removed=False, dead=False):
                self.id = eid
                self.row = {"id": eid, "role": role}
                self.enabled = enabled
                self.removed = removed
                self.dead = dead
                self.via = fetch.Via("xray", port=12701)

        class _FakeRun:
            def __init__(self, exits_list, now):
                self.exits = exits_list
                self.now = now
                self.deadline = 999999.0
                self.recs = {}
                self.added = []

            def rec(self, eid):
                return self.recs.setdefault(eid, {})

            def set(self, eid, **kw):
                self.recs.setdefault(eid, {}).update(kw)

            def fits(self, _s):
                return True

            def add(self, eid, kind, **kw):
                self.added.append((eid, kind, kw))

        run_obj = _FakeRun([
            _FakeExit("e-ru", role="ru"),
            _FakeExit("e-dead", dead=True),
            _FakeExit("e-1"),
            _FakeExit("e-2"),
            _FakeExit("e-3"),
        ], now=1000.0)
        with mock.patch.object(prun.filtercheck, "check_exit",
                               return_value={"filtered": True, "status": "filtered", "control_status": 204,
                                             "domains": {"instagram.com": "dns_refused", "x.com": "dns_nxdomain"}}), \
             mock.patch.object(prun, "_rand", lambda a, b: 1.0):
            prun.do_filter(run_obj)
            self.assertEqual([x[0] for x in run_obj.added], ["e-1", "e-2"])  # capped at FILTER_PER_RUN=2; skips ru & dead
            run_obj.added.clear()
            prun.do_filter(run_obj)
            self.assertEqual([x[0] for x in run_obj.added], ["e-3"])  # e-1/e-2 deferred for FILTER_EVERY_S

    def test_do_filter_reprobes_on_return_from_dead_and_preserves_trigger_when_budget_full(self):
        # H12: alive -> dead -> recovered triggers immediate re-probe even while filter_due is in the future,
        # and keeps filter_dead set if budget is exhausted on the recovery tick.
        class _FakeExit:
            def __init__(self, eid, dead=False, returned=False):
                self.id = eid
                self.row = {"id": eid, "role": "abroad"}
                self.enabled = True
                self.removed = False
                self.dead = dead
                self.returned = returned
                self.via = fetch.Via("xray", port=12701)

        class _FakeRun:
            def __init__(self, exits_list, now, recs=None, fit=True):
                self.exits = exits_list
                self.now = now
                self.deadline = 999999.0
                self.recs = recs if recs is not None else {}
                self.added = []
                self._fit = fit

            def rec(self, eid):
                return self.recs.setdefault(eid, {})

            def set(self, eid, **kw):
                self.recs.setdefault(eid, {}).update(kw)

            def fits(self, _s):
                return self._fit

            def add(self, eid, kind, **kw):
                self.added.append((eid, kind, kw))

        recs = {}
        ok_res = {"filtered": False, "status": "ok", "control_status": 204,
                  "domains": {"instagram.com": "ok", "x.com": "ok"}}
        with mock.patch.object(prun.filtercheck, "check_exit", return_value=ok_res), \
             mock.patch.object(prun, "_rand", lambda a, b: 1.0):
            # Tick 1 (alive): probes e-1 and schedules filter_due 30 min ahead.
            r1 = _FakeRun([_FakeExit("e-1", dead=False)], now=1000.0, recs=recs)
            prun.do_filter(r1)
            self.assertEqual([x[0] for x in r1.added], ["e-1"])
            self.assertGreater(recs["e-1"]["filter_due"], 2000.0)

            # Tick 2 (dead): skips probing but records filter_dead=True.
            r2 = _FakeRun([_FakeExit("e-1", dead=True)], now=1060.0, recs=recs)
            prun.do_filter(r2)
            self.assertEqual(r2.added, [])
            self.assertIs(recs["e-1"].get("filter_dead"), True)

            # Tick 3 (recovered, budget full): cannot probe yet, MUST keep filter_dead=True.
            r3 = _FakeRun([_FakeExit("e-1", dead=False)], now=1120.0, recs=recs, fit=False)
            prun.do_filter(r3)
            self.assertEqual(r3.added, [])
            self.assertIs(recs["e-1"].get("filter_dead"), True)

            # Tick 4 (recovered, budget available): re-probes immediately despite filter_due > now, clears filter_dead.
            r4 = _FakeRun([_FakeExit("e-1", dead=False)], now=1180.0, recs=recs, fit=True)
            prun.do_filter(r4)
            self.assertEqual([x[0] for x in r4.added], ["e-1"])
            self.assertIsNone(recs["e-1"].get("filter_dead"))


class PanelExitsGroupsJsFilteredTest(unittest.TestCase):
    @unittest.skipUnless(shutil.which("node"), "node is required to verify exits-groups.js functions")
    def test_out_reason_back_and_reason_text_order_for_filtered(self):
        js_path = os.path.abspath(os.path.join(
            os.path.dirname(exits.__file__), "..", "panel", "static", "pages", "exits-groups.js",
        ))
        with open(js_path, encoding="utf-8") as f:
            src = f.read()

        def slice_block(start_marker, end_marker):
            i = src.index(start_marker)
            j = src.index(end_marker, i)
            return src[i:j]

        back_and_out = slice_block("  const backHeld = ", "  // «Что изменится» у «Вернуть»")
        why_and_reason = slice_block("  const WHY_ALIAS = ", "  // метки карточки из полей")
        harness = "\n".join([
            "const K = { fmtTs: () => '12:00', tn: (k, n) => k + ':' + n };",
            "const t = (k, a) => (a && Object.keys(a).length) ? k + JSON.stringify(a) : k;",
            "const tk = (p, k) => p + k;",
            "const has = () => true;",
            "const groupOf = () => ({ rules: [{ id: 'r1', when: { conds: [], match: 'all', hold: 60 } }] });",
            "const ruleText = (rl) => 'rule:' + rl.id;",
            "const condText = () => 'c';",
            "const holdText = () => '1m';",
            why_and_reason,
            back_and_out,
            "const res = {",
            "  filteredBack: outReason('taken', 'e1', { pstate: 'degraded', state: 'alive', reasons: [{ code: 'filtered', args: {} }], rulesOn: [], manual: null, manualWhy: null }, 'g1').back,",
            "  unstableBack: outReason('taken', 'e1', { pstate: 'standby', state: 'alive', reasons: [{ code: 'unstable', args: {} }], rulesOn: [], manual: null, manualWhy: null }, 'g1').back,",
            "  quotaStandbyBack: outReason('taken', 'e1', { pstate: 'standby', state: 'alive', reasons: [{ code: 'quota', args: {} }], quota: { action: 'standby' }, rulesOn: [] }, 'g1').back,",
            "  quotaRemoveBack: outReason('taken', 'e1', { pstate: 'off', state: 'alive', reasons: [{ code: 'quota', args: {} }], quota: { action: 'remove' }, rulesOn: [] }, 'g1').back,",
            "  ruleBack: outReason('taken', 'e1', { pstate: 'degraded', state: 'alive', reasons: [{ code: 'rule', args: { rule: 'r1' } }], rulesOn: [{ id: 'r1' }] }, 'g1').back,",
            "  deadBack: outReason('taken', 'e1', { pstate: 'off', state: 'dead', reasons: [{ code: 'dead', args: {} }], rulesOn: [], fails: 3 }, 'g1').back,",
            "  txtSubConfirm: reasonText({ group: 'g1', manualWhy: 'sub_confirm', reasons: [{ code: 'filtered', args: {} }, { code: 'manual_standby', args: {} }] }),",
            "  txtUnstable: reasonText({ group: 'g1', reasons: [{ code: 'filtered', args: {} }, { code: 'unstable', args: {} }] }),",
            "  txtRule: reasonText({ group: 'g1', reasons: [{ code: 'filtered', args: {} }, { code: 'rule', args: { rule: 'r1' } }] }),",
            "  txtFilteredOnly: reasonText({ group: 'g1', reasons: [{ code: 'filtered', args: {} }] }),",
            "};",
            "console.log(JSON.stringify(res));",
        ])
        proc = subprocess.run(["node", "-e", harness], capture_output=True, text=True, timeout=15)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        got = json.loads(proc.stdout.strip().splitlines()[-1])
        self.assertIs(got["filteredBack"], False)
        self.assertIs(got["unstableBack"], True)
        self.assertIs(got["quotaStandbyBack"], True)
        self.assertIs(got["quotaRemoveBack"], True)
        self.assertIs(got["ruleBack"], True)
        self.assertIs(got["deadBack"], True)
        self.assertEqual(got["txtSubConfirm"], "ep.why.sub_confirm")
        self.assertEqual(got["txtUnstable"], "ep.why.unstable")
        self.assertIn("ep.why.rule", got["txtRule"])
        self.assertEqual(got["txtFilteredOnly"], "ep.why.filtered")

    def test_compact_yellow_whitevpn_badge_wiring_in_groups_and_all_exits(self):
        static_dir = os.path.abspath(os.path.join(os.path.dirname(exits.__file__), "..", "panel", "static"))
        with open(os.path.join(static_dir, "pages", "exits-groups.js"), encoding="utf-8") as f:
            eg_src = f.read()
        with open(os.path.join(static_dir, "app.js"), encoding="utf-8") as f:
            app_src = f.read()
        # 1. exits-groups.js renders compact yellow fltChip inline in .kk-eg-exit__n > .gx-desc (also for compat rows)
        self.assertIn('U.chip(t("ep.filtered"), "warning", { nodot: true, tip: t("ep.why.filtered") })', eg_src)
        self.assertIn('fltChip.classList.add("kk-exip")', eg_src)
        # 2. exits-groups.js top blk() signature includes r.filtered so active compat rows re-render live
        self.assertRegex(eg_src, r"r\.enabled,\s*r\.filtered\]")
        # 3. app.js uses core i18n key ex.filtered (never lazy ep.filtered) on #exits?tab=all desktop/card/mobile,
        #    guards exFilteredChip in exitsMlist for standalone jsparts extraction, and requires alive state.
        self.assertIn('U.chip(t("ex.filtered"), "warning", { nodot: true, tip: t("ex.filteredTip") })', app_src)
        self.assertIn("exFilteredChip(r)", app_src)
        self.assertIn('typeof exFilteredChip === "function" ? exFilteredChip(r) : null', app_src)
        self.assertIn('if (!r || !r.filtered || exitOff(r) || r.state !== "alive") return null;', app_src)
        self.assertIn('filtered: st === "alive" && !exitOff(r) && lvFlt === true', app_src)
        self.assertIn("lv.filtered.on === true || lv.filtered.filtered === true", app_src)
        self.assertIn('!ru && !!(r && r.filtered && r.role !== "ru" && r.enabled !== false && r.state === "alive")', eg_src)
        self.assertIn('if (r.filtered && r.role !== "ru" && r.enabled !== false && r.state === "alive")', eg_src)
        self.assertNotIn("ep.filtered", app_src)

    @unittest.skipUnless(shutil.which("node"), "node is required to verify exits-groups.js marks()")
    def test_marks_filtered_defensive_guards(self):
        js_path = os.path.abspath(os.path.join(
            os.path.dirname(exits.__file__), "..", "panel", "static", "pages", "exits-groups.js",
        ))
        with open(js_path, encoding="utf-8") as f:
            src = f.read()
        i = src.index("  function marks(r) {")
        j = src.index("  function quotaBlock(r) {", i)
        harness = "\n".join([
            "const U = { chip: (label, tone) => ({ label, tone }) };",
            "const t = (k) => k;",
            "const hhmm = () => '12:00';",
            "const exitMuteOf = () => false;",
            src[i:j],
            "console.log(JSON.stringify({",
            "  aliveAbroad: marks({ id: 'e1', filtered: true, role: 'abroad', enabled: true, state: 'alive' }),",
            "  ruRole: marks({ id: 'e2', filtered: true, role: 'ru', enabled: true, state: 'alive' }),",
            "  disabled: marks({ id: 'e3', filtered: true, role: 'abroad', enabled: false, state: 'alive' }),",
            "  dead: marks({ id: 'e4', filtered: true, role: 'abroad', enabled: true, state: 'dead' }),",
            "}));",
        ])
        proc = subprocess.run(["node", "-e", harness], capture_output=True, text=True, timeout=15, check=True)
        got = json.loads(proc.stdout.strip().splitlines()[-1])
        self.assertEqual(len(got["aliveAbroad"]), 1)
        self.assertEqual(got["aliveAbroad"][0]["label"], "ep.filtered")
        self.assertEqual(got["ruRole"], [])
        self.assertEqual(got["disabled"], [])
        self.assertEqual(got["dead"], [])


if __name__ == "__main__":
    unittest.main()
