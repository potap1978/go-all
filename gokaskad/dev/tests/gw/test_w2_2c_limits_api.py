"""Comprehensive tests for Wave 2 · Stream 2C ([q13] + L1/L2/K1/T1):
- Per-user traffic/date/IP limits (/etc/kaskad/limits.json, mode 0600), period math, non-destructive offset_bytes reset,
  80% warning & 100% / expiry / max_ips evaluation & webhook firing;
- 90-day flexible rx/tx series (1d / 7d / 30d / 90d) & CSV export from metrics.db;
- Personal page /p/<token> quota summary (zero admin note leak) & Subscription-Userinfo headers;
- Outbound HTTPS (HMAC-SHA256 / Standard Webhooks) & ntfy webhooks with strict DNS-pinning SSRF guard & redirect block;
- Scoped Bearer /api/v1 tokens (ksk_v1_*, 0600 SHA-256-only store, constant-time compare_digest, mcp:read/operator hook);
- Frontend pages/limits-api.js + KaskadSpark.graph 1:1 layout, CSP, and RU/EN i18n parity."""

import base64
import email.header
import hashlib
import hmac
import json
import os
import re
import shutil
import socket
import subprocess
import unittest
from unittest import mock

from kaskad import paths, secrets as ksecrets, snapshot, state, tz
from kaskad.errors import KaskadError as ValidationError
from kaskad.gw import limits, metrics, model, ops
from kaskad.notify import SSRFError, webhooks, worker
from kaskad.panel import apiv1, routes, userpage
from kaskad.panel.routes import HttpError, Request, error_response
from tests.gwcase import GwCase
from tests.helpers import RootCase
from tests.test_usersub import NAME1, NAME2, UID1, UID2, SubCase

GB = 1024 ** 3
MB = 1024 ** 2
UTC = tz.load("UTC")
# Fixed reference UTC timestamp: 2026-12-10 14:30:00 UTC
NOW = 1796913000

STATIC_DIR = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
    "lib", "kaskad", "panel", "static"
)


def _dispatch(method, path, query=None, headers=None, body=None, session=None, client_ip="198.51.100.10"):
    r, m = routes.find(method, path)
    if r is None or r == "method":
        raise AssertionError("No route for %s %s (got %r)" % (method, path, r))
    raw_body = b""
    hdrs = dict((k.lower(), v) for k, v in (headers or {}).items())
    if body is not None:
        raw_body = body if isinstance(body, bytes) else json.dumps(body).encode("utf-8")
        hdrs.setdefault("content-type", "application/json")
    sess = session if session is not None else ({"user": "admin"} if r.auth == "admin" else None)
    req = Request(method, path, query=query or {}, headers=hdrs, body=raw_body, match=m,
                  session=sess, client_ip=client_ip, scheme="https")
    try:
        return r.handler(req)
    except HttpError as e:
        return error_response(e)


class _FakeHTTPResponse(object):
    def __init__(self, status=200, body=b'{"ok":true}'):
        self.status = status
        self._body = body

    def read(self, amt=None):
        return self._body[:amt] if amt is not None else self._body


class _RecordingPinnedConn(object):
    """Test double for PinnedHTTPSConnection recording exact pinned IP, SNI host, path, headers, and body."""

    calls = []
    next_status = 200

    def __init__(self, sni_host, port, pinned_af, pinned_ip, timeout=4.5):
        self.sni_host = sni_host
        self.port = port
        self.pinned_af = pinned_af
        self.pinned_ip = pinned_ip
        self.timeout = timeout
        self.closed = False

    def request(self, method, path_q, body=b"", headers=None):
        type(self).calls.append({
            "sni_host": self.sni_host,
            "port": self.port,
            "af": self.pinned_af,
            "pinned_ip": self.pinned_ip,
            "method": method,
            "path": path_q,
            "body": bytes(body or b""),
            "headers": dict(headers or {}),
        })

    def getresponse(self):
        return _FakeHTTPResponse(status=type(self).next_status)

    def close(self):
        self.closed = True


def _public_resolver(ip="93.184.216.34", af=socket.AF_INET):
    calls = []

    def resolve(host, port, family=0, socktype=0):
        calls.append((host, port))
        sockaddr = (ip, port, 0, 0) if af == socket.AF_INET6 else (ip, port)
        return [(af, socket.SOCK_STREAM, 6, "", sockaddr)]

    resolve.calls = calls
    return resolve


class _SeededGatewayCase(RootCase):
    def setUp(self):
        super().setUp()
        snapshot.forget()
        apiv1.BEARER_GUARDS.reset()
        st = state.empty()
        st["engine"] = "nft"
        g = model.gw(st)
        g["enabled"] = False
        g["host"] = "vpn.example.com"
        g["users"] = [
            {"id": UID1, "name": NAME1, "enabled": True},
            {"id": UID2, "name": NAME2, "enabled": True},
        ]
        g["devices"] = [
            {"id": "d-00000001", "user": UID1, "name": "Phone", "platform": "ios", "enabled": True, "access": ["wg"]},
            {"id": "d-00000002", "user": UID1, "name": "Router", "platform": "keenetic", "enabled": True, "access": ["awg2"]},
            {"id": "d-00000003", "user": UID2, "name": "Laptop", "platform": "macos", "enabled": True, "access": ["vless"]},
        ]
        state.save(st)

    def tearDown(self):
        worker.stop_worker()
        snapshot.forget()
        super().tearDown()

    def write_windows(self, windows, z=UTC):
        w = metrics.open_writer()
        self.assertIsNotNone(w)
        try:
            for ts, rows in windows:
                self.assertTrue(w.write_dev({"ts": ts, "rounds": 30, "secs": 300, "rows": rows}, z=z))
        finally:
            w.close()


class UserLimitsAnd90DayStatsTest(_SeededGatewayCase):
    def test_collector_real_peers_only_nat_and_multiple_connections(self):
        from kaskad.gw import collect, hooks, registry
        from kaskad.gw.inbounds import tunnel

        st = state.load()
        runner = mock.Mock()
        dev = "d-00000003"
        wg = registry.get("wg")
        stats = {"vless": {"sessions": [{"device": dev, "ip": None, "rx": 10, "tx": 20}]},
                 "wg": {"sessions": [{"device": "d-00000001", "ip": "10.77.1.10"},
                                     {"device": "d-00000002", "ip": "10.77.1.11"}]}}
        def run(argv, **kw):
            if argv[-1] == "endpoints":
                return mock.Mock(ok=True, out="peer1 198.51.100.1:5000\npeer2 198.51.100.1:6000\n")
            self.assertEqual(argv[1:3], ["api", "statsonlineiplist"])
            self.assertEqual(argv[-2:], ["-email", "test-login"])
            return mock.Mock(ok=True, out=json.dumps({"name": "user>>>test-login>>>online", "ips": {
                "198.51.100.1": "10", "[::ffff:198.51.100.1]": "11", "[2001:db8::1]": "12",
                "not-an-IP": "10", "127.0.0.1": "11"}}))
        runner.run.side_effect = run
        def read(path, default):
            if path == wg.peers_path():
                return {"peer1": {"device": "d-00000001"}, "peer2": {"device": "d-00000002"}}
            return {"users": {"test-login": dev}}

        with mock.patch.object(model, "enabled_kinds", return_value=["wg", "vless"]), \
                mock.patch.object(hooks, "sessions", return_value=[]), \
                mock.patch.object(wg, "tool", return_value="wg"), \
                mock.patch.object(tunnel, "read_json", side_effect=read):
            self.assertEqual(limits.active_ips_by_user(st, collect.sessions(st, runner, stats)), {})
            runner.run.assert_not_called()
            limits.set_user_limits(UID1, {"max_ips": 1}, now=NOW, z=UTC)
            self.assertFalse(limits.needs_xray_online(st))
            limits.set_user_limits(UID2, {"max_ips": 1}, now=NOW, z=UTC)
            self.assertTrue(limits.needs_xray_online(st))
            ss = collect.sessions(st, runner, stats)
            self.assertEqual(len(ss), 3)
            self.assertEqual(sum(s["rx"] for s in ss), 10)
            self.assertEqual(limits.active_ips_by_user(st, ss), {
                UID1: ["198.51.100.1"], UID2: ["198.51.100.1", "2001:db8::1"]})
            res = limits.evaluate_all(st=st, sessions=ss, now=NOW, z=UTC, notify_fn=lambda *a: None)
            self.assertEqual(res["paused"], [UID2])
            runner.run.side_effect = OSError("no status")
            self.assertEqual(limits.active_ips_by_user(st, collect.sessions(st, runner, stats)), {})

    def test_real_remote_addresses_of_tunnel_adapters(self):
        from kaskad.gw.inbounds import accel, ipsec, ocserv, openvpn, tunnel
        dev = "d-00000001"
        fake_runner = mock.Mock()
        rows = "ifname|username|ip|type|calling-sid\nkgw-pptp0|phone|10.77.5.1|pptp|198.51.100.13\n"
        vpn = ("HEADER,CLIENT_LIST,Common Name,Real Address,Virtual Address\n"
               "CLIENT_LIST,d-00000001,198.51.100.11:1500,10.77.9.1\n"
               "CLIENT_LIST,d-00000003,198.51.100.10:1600,10.77.9.2\n")
        sa = {"name": ipsec.CONN_IKEV2, "state": "ESTABLISHED", "remote-id": "phone",
              "remote-vips": ["10.77.8.1"], "remote-host": "198.51.100.12"}
        limits.set_user_limits(UID1, {"max_ips": 1}, now=NOW, z=UTC)
        with mock.patch.object(tunnel, "read_json", return_value={"phone": dev}), \
                mock.patch.object(ipsec, "list_sas", return_value=[sa]), \
                mock.patch.object(accel, "cli", return_value=mock.Mock(ok=True, out=rows)) as cli:
            sessions = openvpn.parse_status(vpn) + ipsec.ikev2_sessions(fake_runner) + accel.sessions(fake_runner)
            self.assertIn("calling-sid", cli.call_args[0][-1])
        self.assertEqual(limits.active_ips_by_user(state.load(), sessions), {
            UID1: ["198.51.100.11", "198.51.100.12", "198.51.100.13"]})
        self.assertNotIn("remote", sessions[1])
        oc = ocserv.parse_users('[{"Username":"phone","IPv4":"10.77.11.1","Remote IP":"198.51.100.14"}]')
        self.assertEqual(limits.session_ips(oc[0]), ["198.51.100.14"])

    def test_endpoint_normalization_and_unknown_addresses_are_not_sessions(self):
        st = state.load()
        rows = [{"device": "d-00000001", "remote": "[2001:db8::1]:5020"},
                {"device": "d-00000002", "endpoint": "2001:0db8::1"},
                {"device": "d-00000003", "ip": "10.77.4.5", "client_ip": "(none)"}]
        self.assertEqual(limits.active_ips_by_user(st, rows), {UID1: ["2001:db8::1"]})
        with mock.patch.object(limits, "_read_sessions", return_value=None), \
                mock.patch.object(snapshot, "read_json", return_value={"devices": {
                    "d-00000001": {"online": True, "addr": "10.77.1.5"}, "d-00000002": {"online": True}}}):
            self.assertEqual(limits.active_ips_by_user(st), {})

    def test_store_permissions_sanitization_and_period_math(self):
        doc = limits.set_user_limits(UID1, {
            "quota_bytes": "100 GB / month",
            "period": "month",
            "reset_day": 1,
            "expires_at": "2027-06-01",
            "max_ips": "3 IP",
            "note": "  Plan 100 GB\r\n\x00internal comment  " + ("x" * 300),
        }, now=NOW, z=UTC)
        self.assertEqual(os.stat(limits.limits_path()).st_mode & 0o777, 0o600)
        self.assertEqual(doc["quota_bytes"], 100 * GB)
        self.assertEqual(doc["period"], "month")
        self.assertEqual(doc["reset_day"], 1)
        self.assertEqual(doc["max_ips"], 3)
        self.assertEqual(doc["expires_date"], "2027-06-01")
        self.assertLessEqual(len(doc["note"]), 240)
        self.assertNotIn("\x00", doc["note"])
        self.assertNotIn("\n", doc["note"])

        # Monthly reset bounds before and after reset_day=15
        p0, p1 = limits.period_bounds("month", 15, now=NOW, z=UTC)  # Dec 10 < 15 -> Nov 15 .. Dec 15
        self.assertEqual((tz.day(p0, UTC), tz.day(p1, UTC)), ("2026-11-15", "2026-12-15"))
        p2, p3 = limits.period_bounds("month", 5, now=NOW, z=UTC)   # Dec 10 >= 5 -> Dec 5 .. Jan 5, 2027
        self.assertEqual((tz.day(p2, UTC), tz.day(p3, UTC)), ("2026-12-05", "2027-01-05"))
        # Weekly reset bounds (Monday=1): 2026-12-10 is Thursday -> Monday 2026-12-07 .. 2026-12-14
        w0, w1 = limits.period_bounds("week", 1, now=NOW, z=UTC)
        self.assertEqual((tz.day(w0, UTC), tz.day(w1, UTC)), ("2026-12-07", "2026-12-14"))

        for bad in ({"period": "year"}, {"reset_day": 29}, {"quota_bytes": -5}, {"max_ips": 999}, {"expires_at": "bad"}):
            with self.assertRaises(ValidationError):
                limits.set_user_limits(UID1, bad, now=NOW, z=UTC)

    def test_90d_series_offset_reset_preserves_history_and_csv_export(self):
        # Seed 45 days of historical traffic + today's windows for UID1's two devices
        wins = []
        for day_back in range(44, -1, -1):
            ts = (NOW // 86400 - day_back) * 86400 + 3600
            wins.append((ts, {
                "d-00000001": [120, 60, 2 * GB, 512 * MB],
                "d-00000002": [300, 100, 1 * GB, 512 * MB],
            }))
        self.write_windows(wins, z=UTC)

        # 90d series has 90 daily buckets, pre == 45 (history started 45 days ago), 45 populated days * 4 GB = 180 GB
        s90 = limits.user_stats(UID1, rng="90d", now=NOW, z=UTC)
        self.assertTrue(s90["charts"])
        self.assertEqual(s90["n"], 90)
        self.assertEqual(s90["pre"], 45)
        self.assertEqual(s90["vals"][:45], [None] * 45)
        self.assertTrue(all(v == 4 * GB for v in s90["vals"][45:]))
        self.assertEqual(s90["total_bytes"], 45 * 4 * GB)

        # 30d, 7d, and 1d series all resolve cleanly
        s30 = limits.user_stats(UID1, rng="30d", now=NOW, z=UTC)
        self.assertEqual((s30["n"], s30["total_bytes"]), (30, 30 * 4 * GB))
        s7 = limits.user_stats(UID1, rng="7d", now=NOW, z=UTC)
        self.assertEqual(s7["n"], 84)
        self.assertGreater(s7["total_bytes"], 0)
        s1 = limits.user_stats(UID1, rng="1d", now=NOW, z=UTC)
        self.assertEqual(s1["n"], 48)

        # Dec 1..10 is 10 days * 4 GB = 40 GB in current month period
        limits.set_user_limits(UID1, {"quota_bytes": 100 * GB, "period": "month", "reset_day": 1}, now=NOW, z=UTC)
        st_before = limits.user_status(UID1, now=NOW, z=UTC)
        self.assertEqual(st_before["used_bytes"], 10 * 4 * GB)
        self.assertEqual(st_before["remaining_bytes"], 60 * GB)
        self.assertEqual(st_before["pct"], 40.0)

        # Non-destructive counter reset: used_bytes drops to 0 while 90d metrics.db history stays 180 GB!
        after_reset = limits.reset_quota(UID1, now=NOW, z=UTC)
        self.assertEqual(after_reset["used_bytes"], 0)
        self.assertEqual(after_reset["used_rx"], 0)
        self.assertEqual(after_reset["used_tx"], 0)
        self.assertEqual(after_reset["remaining_bytes"], 100 * GB)
        s90_after = limits.user_stats(UID1, rng="90d", now=NOW, z=UTC)
        self.assertEqual(s90_after["total_bytes"], 45 * 4 * GB)

        # CSV export
        csv_text = limits.stats_csv(UID1, rng="30d", now=NOW, z=UTC)
        lines = csv_text.strip().splitlines()
        self.assertEqual(lines[0], "user_id,range,timestamp,iso_utc,local_day,rx_bytes,tx_bytes,total_bytes")
        self.assertEqual(len(lines), 31)
        self.assertEqual(limits._safe_csv_cell("=CMD|' /C calc'!A0"), "'=CMD|' /C calc'!A0")

    def test_evaluate_all_warn80_exceeded100_expiry_and_max_ips(self):
        p_start, _ = limits.period_bounds("month", 1, now=NOW, z=UTC)
        self.write_windows([(p_start + 3600, {"d-00000001": [300, 120, 70 * GB, 12 * GB]})], z=UTC)  # 82 GB

        limits.set_user_limits(UID1, {"quota_bytes": 100 * GB, "period": "month", "reset_day": 1}, now=NOW, z=UTC)
        captured = []
        res1 = limits.evaluate_all(now=NOW, z=UTC, notify_fn=lambda ev, d: captured.append((ev, d)))
        self.assertEqual([e for e, _ in captured], ["quota.warn80"])
        self.assertEqual(res1["paused"], [])
        self.assertTrue(model.get_user(state.load(), UID1)["enabled"])

        # Second evaluation in same period must NOT duplicate 80% warning
        captured.clear()
        limits.evaluate_all(now=NOW + 60, z=UTC, notify_fn=lambda ev, d: captured.append((ev, d)))
        self.assertEqual(captured, [])

        # Push UID1 over 100% (add 25 GB -> 107 GB) -> auto-paused + quota.exceeded fired once
        self.write_windows([(p_start + 7200, {"d-00000001": [300, 120, 20 * GB, 5 * GB]})], z=UTC)
        res2 = limits.evaluate_all(now=NOW + 120, z=UTC, notify_fn=lambda ev, d: captured.append((ev, d)))
        self.assertEqual([e for e, _ in captured], ["quota.exceeded"])
        self.assertIn(UID1, res2["paused"])
        self.assertFalse(model.get_user(state.load(), UID1)["enabled"])

        # Reset counter with resume=True brings UID1 back online with 0 used bytes
        resumed = limits.reset_quota(UID1, now=NOW + 180, z=UTC, resume=True)
        self.assertTrue(resumed["resumed"])
        self.assertTrue(model.get_user(state.load(), UID1)["enabled"])
        self.assertEqual(resumed["used_bytes"], 0)

        # Expiration check + extend_expiry helper
        limits.set_user_limits(UID2, {"expires_at": NOW - 10}, now=NOW, z=UTC)
        captured.clear()
        res3 = limits.evaluate_all(now=NOW, z=UTC, notify_fn=lambda ev, d: captured.append((ev, d)))
        self.assertEqual([e for e, _ in captured], ["access.expired"])
        self.assertIn(UID2, res3["paused"])
        self.assertFalse(model.get_user(state.load(), UID2)["enabled"])

        ext = limits.extend_expiry(UID2, days=30, now=NOW, z=UTC, resume=True)
        self.assertTrue(ext["resumed"])
        self.assertGreater(ext["expires_at"], NOW + 29 * 86400)
        self.assertTrue(model.get_user(state.load(), UID2)["enabled"])

        # Concurrent active client IPs check (max_ips = 2, 3 distinct remote IPs connected)
        limits.set_user_limits(UID2, {"max_ips": 2, "ip_action": "pause"}, now=NOW, z=UTC)
        captured.clear()
        live_sessions = [
            {"kind": "vless", "device": "d-00000003", "remote": "198.51.100.11:50100", "ip": "10.77.0.2"},
            {"kind": "vless", "device": "d-00000003", "remote": "198.51.100.12:50101", "ip": "10.77.0.2"},
            {"kind": "vless", "device": "d-00000003", "remote": "198.51.100.13:50102", "ip": "10.77.0.2"},
        ]
        res4 = limits.evaluate_all(sessions=live_sessions, now=NOW + 300, z=UTC,
                                   notify_fn=lambda ev, d: captured.append((ev, d)))
        self.assertEqual([e for e, _ in captured], ["ip_limit.exceeded"])
        self.assertEqual(captured[0][1]["active_ips"], 3)
        self.assertIn(UID2, res4["paused"])

        # Warn-only IP action does not pause user, deduplicates during breach, and rearms after recovery
        st = state.load()
        model.get_user(st, UID2)["enabled"] = True
        state.save(st)
        limits.set_user_limits(UID2, {"expires_at": None, "max_ips": 1, "ip_action": "warn"}, now=NOW + 310, z=UTC)
        captured.clear()
        res5 = limits.evaluate_all(sessions=live_sessions[:2], now=NOW + 320, z=UTC,
                                   notify_fn=lambda ev, d: captured.append((ev, d)))
        self.assertEqual([e for e, _ in captured], ["ip_limit.exceeded"])
        self.assertEqual(res5["paused"], [])
        self.assertTrue(model.get_user(state.load(), UID2)["enabled"])
        # Still 2 IPs -> no duplicate event
        captured.clear()
        limits.evaluate_all(sessions=live_sessions[:2], now=NOW + 330, z=UTC,
                            notify_fn=lambda ev, d: captured.append((ev, d)))
        self.assertEqual(captured, [])
        # Drop to 1 IP -> clears episode; rise back to 2 IPs -> fires again
        limits.evaluate_all(sessions=live_sessions[:1], now=NOW + 340, z=UTC,
                            notify_fn=lambda ev, d: captured.append((ev, d)))
        limits.evaluate_all(sessions=live_sessions[:2], now=NOW + 350, z=UTC,
                            notify_fn=lambda ev, d: captured.append((ev, d)))
        self.assertEqual([e for e, _ in captured], ["ip_limit.exceeded"])


class PersonalPageAndSubscriptionQuotaTest(SubCase):
    def test_personal_page_shows_quota_without_leaking_admin_note_and_sets_subscription_userinfo(self):
        now = int(limits.time.time())
        p_start, _ = limits.period_bounds("month", 1, now=now)
        w = metrics.open_writer()
        try:
            w.write_dev({"ts": p_start + 600, "rounds": 30, "secs": 300,
                         "rows": {"d-00000001": [300, 100, 20 * GB, 5 * GB]}})
        finally:
            w.close()

        exp_epoch = now + 90 * 86400
        secret_admin_note = "INTERNAL_ADMIN_COMMENT_VIP_9911"
        limits.set_user_limits(UID1, {
            "quota_bytes": 100 * GB,
            "period": "month",
            "reset_day": 1,
            "expires_at": exp_epoch,
            "note": secret_admin_note,
        }, now=now)

        # 1. /p/<token> shell + POST /p/<token>/keys
        tok = self.token(UID1)
        shell_resp = self.shell(tok)
        self.assertEqual(shell_resp.status, 200)
        html_text = shell_resp.body.decode("utf-8")
        self.assertNotIn(secret_admin_note, html_text)
        m = re.search(r'name="kaskad-nonce" content="([^"]+)"', html_text)
        self.assertIsNotNone(m)

        keys_resp = self.call("POST", "/p/%s/keys" % tok, body={"nonce": m.group(1)},
                              headers={"content-type": "application/json", "x-kaskad-lang": "en"})
        self.assertEqual(keys_resp.status, 200)
        raw_keys_text = keys_resp.body.decode("utf-8")
        self.assertNotIn(secret_admin_note, raw_keys_text)
        keys_doc = json.loads(raw_keys_text)
        self.assertIn("quota", keys_doc)
        q = keys_doc["quota"]
        self.assertEqual(q["quota_bytes"], 100 * GB)
        self.assertEqual(q["used_bytes"], 25 * GB)
        self.assertEqual(q["remaining_bytes"], 75 * GB)
        self.assertEqual(q["pct"], 25.0)
        self.assertEqual(q["expires_at"], exp_epoch)
        self.assertEqual(q["remaining_text"], "75.0 GB")

        # 2. User & per-device Subscription-Userinfo headers (server rx = client upload, tx = client download)
        sub_tok = self.sub_token(UID1)
        r_sub = self.sub(sub_tok)
        self.assertEqual(r_sub.status, 200)
        expected_hdr = "upload=%d; download=%d; total=%d; expire=%d" % (20 * GB, 5 * GB, 100 * GB, exp_epoch)
        self.assertEqual(r_sub.headers["subscription-userinfo"], expected_hdr)

        dev_url = userpage.dev_sub_enable("d-00000001")
        dev_tok = dev_url.split("/p/d/")[1].split("/")[0]
        r_dev = self.call("GET", "/p/d/%s/sub" % dev_tok, headers={"user-agent": "Happ/3.3.1"})
        self.assertEqual(r_dev.status, 200)
        self.assertEqual(r_dev.headers["subscription-userinfo"], expected_hdr)

        # 3. Reset counter updates Subscription-Userinfo upload/download to 0 immediately
        limits.reset_quota(UID1, now=now + 10)
        r_after = self.sub(sub_tok)
        self.assertEqual(r_after.headers["subscription-userinfo"],
                         "upload=0; download=0; total=%d; expire=%d" % (100 * GB, exp_epoch))


class OutboundWebhooksSSRFAndSigningTest(_SeededGatewayCase):
    def setUp(self):
        super().setUp()
        _RecordingPinnedConn.calls = []
        _RecordingPinnedConn.next_status = 200

    def test_ssrf_guard_blocks_every_private_metadata_cgnat_nat64_and_mapped_range(self):
        forbidden_ips = [
            "127.0.0.1", "127.0.0.53", "0.0.0.0", "255.255.255.255",
            "10.0.0.1", "172.16.0.1", "172.31.255.254", "192.168.1.1",
            "169.254.169.254", "169.254.0.1",           # Link-local / cloud metadata
            "100.64.0.1", "100.100.100.200", "100.127.255.254",  # CGNAT RFC 6598
            "224.0.0.1", "240.0.0.1",                   # Multicast & reserved
            "::1", "::", "::127.0.0.1",                 # IPv6 loopback / unspecified / v4-compatible
            "fe80::1", "fe80::1%eth0",                  # IPv6 link-local & scoped
            "fc00::1", "fd12:3456:789a::1",             # IPv6 ULA
            "ff02::1",                                  # IPv6 multicast
            "::ffff:127.0.0.1", "::ffff:169.254.169.254", "::ffff:10.0.0.1", "::ffff:100.64.0.1",  # IPv4-mapped
            "64:ff9b::127.0.0.1", "64:ff9b::169.254.169.254", "64:ff9b::100.64.0.1", "64:ff9b:1::1",  # NAT64
            "2002:7f00:0001::1",                        # 6to4 embedding 127.0.0.1
            "2001:0000:4136:e378:8000:63bf:3fff:fdd2",  # Teredo
        ]
        for ip in forbidden_ips:
            with self.subTest(ip=ip):
                self.assertTrue(webhooks.is_forbidden_ip(ip), ip)

        for pub_ip in ("93.184.216.34", "1.1.1.1", "2606:2800:220:1:248:1893:25c8:1946"):
            self.assertFalse(webhooks.is_forbidden_ip(pub_ip), pub_ip)

        bad_urls = [
            "http://ops.example.com/hook",              # Plain HTTP forbidden
            "file:///etc/passwd",
            "https://user:pass@ops.example.com/hook",   # Credentials forbidden
            "https://localhost/hook",
            "https://internal.local/hook",
            "https://metadata.google.internal/computeMetadata/v1/",
            "https://127.0.0.1/hook",
            "https://169.254.169.254/latest/meta-data/",
            "https://100.64.0.10/hook",
            "https://[64:ff9b::169.254.169.254]/hook",
            "https://[::ffff:127.0.0.1]/hook",
            "https://2130706433/hook",                  # Integer IPv4 literal for 127.0.0.1
            "https://0x7f000001/hook",                  # Hex IPv4 literal
        ]
        for u in bad_urls:
            with self.subTest(url=u):
                with self.assertRaises(ValidationError):
                    webhooks.validate_webhook_url(u)

        # Multi-record DNS answer mixing a public IP and a private IP MUST be rejected (anti-rebinding)
        def mixed_resolver(host, port, family=0, socktype=0):
            return [
                (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", port)),
                (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", port)),
            ]

        with self.assertRaises(SSRFError):
            webhooks.resolve_pinned_target("ops.example.com", 443, resolver=mixed_resolver)

    def test_hmac_signing_secret_masking_dns_pinning_redirect_block_and_ntfy(self):
        res_create = _dispatch("POST", "/api/gw/webhooks", body={
            "kind": "https",
            "url": "https://ops.example.com/hooks/k3",
            "events": ["quota.warn80", "quota.exceeded"],
        })
        self.assertEqual(res_create.status, 201)
        self.assertEqual(res_create.headers["Cache-Control"], "no-store")
        created = json.loads(res_create.body.decode("utf-8"))
        secret_once = created["secret_once"]
        wid = created["webhook"]["id"]
        self.assertTrue(secret_once.startswith("whsec_"))
        self.assertEqual(os.stat(webhooks.webhooks_path()).st_mode & 0o777, 0o600)
        self.assertEqual(os.stat(paths.secrets_file()).st_mode & 0o777, 0o600)

        # Secret must NEVER appear in webhooks.json or in GET /api/gw/webhooks
        with open(webhooks.webhooks_path(), encoding="utf-8") as f:
            self.assertNotIn(secret_once, f.read())
        list_resp = _dispatch("GET", "/api/gw/webhooks")
        self.assertEqual(list_resp.headers["Cache-Control"], "no-store")
        list_txt = list_resp.body.decode("utf-8")
        self.assertNotIn(secret_once, list_txt)
        listed = json.loads(list_txt)["items"]
        self.assertEqual(listed[0]["secret_masked"], "whsec_••••" + secret_once[-4:])

        # Deliver via DNS-pinned connection: DNS resolved ONCE, connected directly to pinned IP with SNI host
        resolver = _public_resolver("93.184.216.34")
        test_res = webhooks.test_webhook(wid, resolver=resolver, conn_factory=_RecordingPinnedConn)
        self.assertTrue(test_res["ok"])
        self.assertEqual(len(resolver.calls), 1)
        self.assertEqual(len(_RecordingPinnedConn.calls), 1)
        call = _RecordingPinnedConn.calls[0]
        self.assertEqual((call["sni_host"], call["pinned_ip"], call["port"], call["path"]),
                         ("ops.example.com", "93.184.216.34", 443, "/hooks/k3"))
        hdrs = call["headers"]
        self.assertIn("X-Kaskad-Signature", hdrs)
        self.assertIn("X-Kaskad-Timestamp", hdrs)
        self.assertIn("webhook-signature", hdrs)
        self.assertTrue(webhooks.verify_signature(
            secret_once, call["body"], hdrs["X-Kaskad-Timestamp"], hdrs["X-Kaskad-Signature"],
            now=int(hdrs["X-Kaskad-Timestamp"])
        ))
        self.assertTrue(webhooks.verify_signature(
            secret_once, call["body"], hdrs["webhook-timestamp"], hdrs["webhook-signature"],
            event_id=hdrs["webhook-id"], now=int(hdrs["webhook-timestamp"])
        ))
        self.assertFalse(webhooks.verify_signature(
            secret_once, call["body"] + b"tampered", hdrs["X-Kaskad-Timestamp"], hdrs["X-Kaskad-Signature"],
            now=int(hdrs["X-Kaskad-Timestamp"])
        ))

        # 302 redirect is strictly refused, never followed
        _RecordingPinnedConn.next_status = 302
        redir_res = webhooks.test_webhook(wid, resolver=resolver, conn_factory=_RecordingPinnedConn)
        self.assertEqual((redir_res["ok"], redir_res["error"]), (False, "redirect_refused"))
        _RecordingPinnedConn.next_status = 200

        # ntfy webhook with non-ASCII Russian title encodes RFC 2047 ASCII-safe Title header & Priority
        ntfy_created = webhooks.create_webhook({
            "kind": "ntfy",
            "url": "https://ntfy.sh/kaskad-alerts-9f2a",
            "priority": "urgent",
            "events": ["quota.exceeded"],
        })["webhook"]
        _RecordingPinnedConn.calls.clear()
        webhooks.emit("quota.exceeded", {"user_id": UID1, "user_name": NAME1, "quota_bytes": 100 * GB},
                      resolver=resolver, conn_factory=_RecordingPinnedConn)
        self.assertTrue(worker.flush(timeout=3.0))
        ntfy_calls = [c for c in _RecordingPinnedConn.calls if c["sni_host"] == "ntfy.sh"]
        self.assertEqual(len(ntfy_calls), 1)
        self.assertEqual(ntfy_calls[0]["headers"]["Priority"], "urgent")
        decoded_parts = email.header.decode_header(ntfy_calls[0]["headers"]["Title"])
        decoded_title = "".join(
            p.decode(enc or "utf-8") if isinstance(p, bytes) else p for p, enc in decoded_parts
        )
        self.assertIn("goKaskad K-3", decoded_title)

        # Delete cleans up secrets.json
        self.assertEqual(_dispatch("DELETE", "/api/gw/webhooks/%s" % wid).status, 200)
        self.assertIsNone(ksecrets.get(webhooks.secret_key(wid)))
        self.assertEqual(_dispatch("DELETE", "/api/gw/webhooks/%s" % ntfy_created["id"]).status, 200)

    def test_pinned_https_connection_connects_directly_to_pinned_ip_with_original_sni(self):
        fake_raw = mock.MagicMock()
        fake_tls = mock.MagicMock()
        fake_ctx = mock.MagicMock()
        fake_ctx.wrap_socket.return_value = fake_tls
        with mock.patch("kaskad.notify.webhooks.socket.socket", return_value=fake_raw) as sock_ctor:
            conn = webhooks.PinnedHTTPSConnection(
                "ops.example.com", 8443, socket.AF_INET, "93.184.216.34", timeout=3.5, ssl_context=fake_ctx
            )
            conn.connect()
            sock_ctor.assert_called_once_with(socket.AF_INET, socket.SOCK_STREAM)
            fake_raw.connect.assert_called_once_with(("93.184.216.34", 8443))
            fake_ctx.wrap_socket.assert_called_once_with(fake_raw, server_hostname="ops.example.com")
            self.assertIs(conn.sock, fake_tls)


class ScopedBearerApiV1Test(_SeededGatewayCase):
    def test_token_sha256_only_storage_constant_time_scopes_mcp_hook_and_rest_v1(self):
        # Issue read-only metrics/health token and write-capable billing/MCP tokens
        r1 = _dispatch("POST", "/api/gw/tokens", body={
            "name": "Grafana Monitor",
            "scopes": ["health:read", "metrics:read"],
        })
        self.assertEqual(r1.status, 201)
        self.assertEqual(r1.headers["Cache-Control"], "no-store")
        d1 = json.loads(r1.body.decode("utf-8"))
        tok_ro = d1["token"]
        id_ro = d1["item"]["id"]
        self.assertTrue(tok_ro.startswith("ksk_v1_"))

        r2 = _dispatch("POST", "/api/gw/tokens", body={
            "name": "Billing + MCP Operator",
            "scopes": ["users:read", "limits:write", "mcp:operator"],
        })
        d2 = json.loads(r2.body.decode("utf-8"))
        tok_rw = d2["token"]

        # Verify 0600 permissions & ZERO raw token persistence on disk or in GET /api/gw/tokens
        self.assertEqual(os.stat(apiv1.tokens_path()).st_mode & 0o777, 0o600)
        with open(apiv1.tokens_path(), encoding="utf-8") as f:
            disk_raw = f.read()
        self.assertNotIn(tok_ro, disk_raw)
        self.assertNotIn(tok_rw, disk_raw)
        self.assertIn(hashlib.sha256(tok_ro.encode("ascii")).hexdigest(), disk_raw)

        listed_resp = _dispatch("GET", "/api/gw/tokens")
        listed_raw = listed_resp.body.decode("utf-8")
        self.assertNotIn(tok_ro, listed_raw)
        self.assertNotIn(hashlib.sha256(tok_ro.encode("ascii")).hexdigest(), listed_raw)
        self.assertIn("ksk_v1_••••" + tok_ro[-4:], listed_raw)

        # Verify constant-time hmac.compare_digest runs across ALL stored tokens without early exit
        real_compare = hmac.compare_digest
        compare_count = [0]

        def counting_compare(a, b):
            compare_count[0] += 1
            return real_compare(a, b)

        with mock.patch("kaskad.panel.apiv1.hmac.compare_digest", side_effect=counting_compare):
            # Even when the FIRST token matches, compare_digest must still check both stored tokens (count == 2)
            h_res = _dispatch("GET", "/api/v1/health", headers={"Authorization": "Bearer " + tok_ro})
            self.assertEqual(h_res.status, 200)
            self.assertEqual(compare_count[0], 2)

        # Missing / malformed token -> 401
        self.assertEqual(_dispatch("GET", "/api/v1/health").status, 401)
        self.assertEqual(_dispatch("GET", "/api/v1/health", headers={"Authorization": "Bearer wrong"}).status, 401)

        # Scope enforcement: tok_ro can read health & metrics, but gets 403 on users & limits:write
        self.assertEqual(_dispatch("GET", "/api/v1/metrics", headers={"Authorization": "Bearer " + tok_ro}).status, 200)
        self.assertEqual(_dispatch("GET", "/api/v1/users", headers={"Authorization": "Bearer " + tok_ro}).status, 403)
        self.assertEqual(_dispatch("PUT", "/api/v1/users/%s/limits" % UID1,
                                   headers={"Authorization": "Bearer " + tok_ro},
                                   body={"quota_bytes": 50 * GB}).status, 403)

        # tok_rw has users:read + limits:write + mcp:operator (which implies mcp:read for Stream 2D!)
        self.assertEqual(_dispatch("GET", "/api/v1/users", headers={"Authorization": "Bearer " + tok_rw}).status, 200)
        put_res = _dispatch("PUT", "/api/v1/users/%s/limits" % UID1,
                            headers={"Authorization": "Bearer " + tok_rw},
                            body={"quota_bytes": 80 * GB, "max_ips": 4})
        self.assertEqual(put_res.status, 200)
        self.assertEqual(json.loads(put_res.body.decode("utf-8"))["quota_bytes"], 80 * GB)
        rst_res = _dispatch("POST", "/api/v1/users/%s/reset-quota" % UID1,
                            headers={"Authorization": "Bearer " + tok_rw})
        self.assertEqual(rst_res.status, 200)

        # Stream 2D public hook authenticate_bearer(req, required_scope="mcp:read" | "mcp:operator")
        mcp_req = Request("POST", "/api/v1/mcp", headers={"authorization": "Bearer " + tok_rw}, client_ip="198.51.100.55")
        auth_meta = apiv1.authenticate_bearer(mcp_req, required_scope="mcp:read")
        self.assertEqual(auth_meta["name"], "Billing + MCP Operator")
        apiv1.authenticate_bearer(mcp_req, required_scope="mcp:operator")

        r_mcp_ro = apiv1.create_token({"name": "MCP Reader", "scopes": ["mcp:read"]})
        mcp_ro_req = Request("POST", "/api/v1/mcp", headers={"authorization": "Bearer " + r_mcp_ro["token"]})
        apiv1.authenticate_bearer(mcp_ro_req, required_scope="mcp:read")
        with self.assertRaises(HttpError) as ctx:
            apiv1.authenticate_bearer(mcp_ro_req, required_scope="mcp:operator")
        self.assertEqual(ctx.exception.status, 403)

        # Expired token -> 401
        r_exp = apiv1.create_token({"name": "Short-lived", "scopes": ["health:read"], "expires_at": NOW + 10}, now=NOW)
        exp_req = Request("GET", "/api/v1/health", headers={"authorization": "Bearer " + r_exp["token"]})
        apiv1.authenticate_bearer(exp_req, required_scope="health:read", now=NOW + 5)
        with self.assertRaises(HttpError) as ctx_exp:
            apiv1.authenticate_bearer(exp_req, required_scope="health:read", now=NOW + 15)
        self.assertEqual(ctx_exp.exception.status, 401)

        # Revoked token dies immediately
        self.assertEqual(_dispatch("DELETE", "/api/gw/tokens/%s" % id_ro).status, 200)
        self.assertEqual(_dispatch("GET", "/api/v1/health", headers={"Authorization": "Bearer " + tok_ro}).status, 401)

        # Brute-force rate limiting per client IP (30 bad attempts -> 429 rate_limited)
        apiv1.BEARER_GUARDS.reset()
        attacker_ip = "203.0.113.99"
        for _ in range(apiv1.FAIL_MAX):
            self.assertEqual(
                _dispatch("GET", "/api/v1/health", headers={"Authorization": "Bearer ksk_v1_" + ("a" * 40)},
                          client_ip=attacker_ip).status,
                401,
            )
        self.assertEqual(
            _dispatch("GET", "/api/v1/health", headers={"Authorization": "Bearer " + tok_rw},
                      client_ip=attacker_ip).status,
            429,
        )
        # Other client IPs remain unaffected
        self.assertEqual(
            _dispatch("GET", "/api/v1/health", headers={"Authorization": "Bearer " + tok_rw},
                      client_ip="203.0.113.100").status,
            403,  # tok_rw has no health:read, proving auth succeeded and was not 429-blocked
        )

    def test_b6_mcp_scope_isolation_and_non_penalizing_extract_raw_bearer(self):
        self.assertIn("mcp:read", apiv1.VALID_SCOPES)
        self.assertIn("mcp:operator", apiv1.VALID_SCOPES)
        self.assertEqual(set(apiv1.ALL_SCOPES), set(apiv1.SCOPES))

        # Uptime-Kuma health-only token MUST get strict 403 insufficient_scope on MCP checks (never escalate to mcp:read)
        probe_tok = apiv1.create_token({"name": "Uptime Kuma", "scopes": ["health:read"]})["token"]
        probe_req = Request("POST", "/api/v1/mcp", headers={"Authorization": "Bearer " + probe_tok},
                            client_ip="198.51.100.77")
        for req_scope in ("mcp:read", "mcp:operator", ("mcp:read", "mcp:operator"), {"mcp:read", "mcp:operator"}):
            with self.assertRaises(HttpError) as ctx:
                apiv1.authenticate_bearer(probe_req, required_scope=req_scope)
            self.assertEqual(ctx.exception.status, 403)
            self.assertEqual(ctx.exception.code, "insufficient_scope")

        # Valid token hitting 403 must never ban its own IP even after 50 checks
        for _ in range(50):
            with self.assertRaises(HttpError) as ctx2:
                apiv1.authenticate_bearer(probe_req, required_scope=("mcp:read", "mcp:operator"))
            self.assertEqual(ctx2.exception.status, 403)
        self.assertFalse(apiv1.BEARER_GUARDS.banned("198.51.100.77"))

        # extract_raw_bearer inspects non-ksk_v1_ prefixes 50+ times with ZERO BEARER_GUARDS misses / self-ban
        legacy_ip = "198.51.100.88"
        legacy_req = Request("POST", "/api/v1/mcp",
                             headers={"Authorization": "Bearer ksk_mcp_legacy_token_123456"},
                             client_ip=legacy_ip)
        for _ in range(50):
            self.assertEqual(apiv1.extract_raw_bearer(legacy_req), "ksk_mcp_legacy_token_123456")
            self.assertEqual(apiv1.extract_raw_bearer(legacy_req.headers), "ksk_mcp_legacy_token_123456")
        self.assertEqual(apiv1.extract_raw_bearer({}), "")
        self.assertFalse(apiv1.BEARER_GUARDS.banned(legacy_ip))


class DataplaneLimitsEnforcementTest(GwCase):
    """B4 regression: quota/expiry/max_ips pause and reset/extend/quota-raise/period-rollover resume
    invoke gw.ops.user_enable on the live gateway dataplane (@gw_live nftables set) and mark routes @answer_first."""

    def test_b4_live_dataplane_pause_reset_raise_extend_and_monthly_rollover_resume(self):
        snapshot.forget()
        apiv1.BEARER_GUARDS.reset()
        st = self.scenario()
        ops._apply(st, ksecrets.load(), self.w.runner, probe=False)

        u1, u2 = "u-00000001", "u-00000002"
        u1_ip1, u1_ip2 = "10.77.1.10", "10.77.1.12"
        u2_ip = "10.77.3.10"
        self.assertIn(u1_ip1, self.w.nft.elements("gw_live"))
        self.assertIn(u1_ip2, self.w.nft.elements("gw_live"))
        self.assertIn(u2_ip, self.w.nft.elements("gw_live"))

        # Verify all gateway-mutating routes in apiv1 are decorated with @api.answer_first
        for method, path in (
            ("PUT", "/api/gw/limits/" + u1),
            ("PUT", "/api/gw/users/" + u1 + "/limits"),
            ("POST", "/api/gw/limits/" + u1 + "/reset"),
            ("POST", "/api/gw/users/" + u1 + "/limits/reset"),
            ("POST", "/api/gw/limits/" + u1 + "/extend"),
            ("POST", "/api/gw/users/" + u1 + "/limits/extend"),
            ("POST", "/api/gw/limits/evaluate"),
            ("PUT", "/api/v1/users/" + u1 + "/limits"),
            ("POST", "/api/v1/users/" + u1 + "/reset-quota"),
            ("POST", "/api/v1/users/" + u1 + "/extend"),
        ):
            rt, _m = routes.find(method, path)
            self.assertIsNotNone(rt, (method, path))
            self.assertIs(getattr(rt.handler, "answer_first", False), True, (method, path))

        def seed_win(ts, dev_id, rx_b, tx_b):
            w = metrics.open_writer()
            self.assertIsNotNone(w)
            try:
                self.assertTrue(w.write_dev({
                    "ts": (ts // 300) * 300,
                    "rounds": 30,
                    "secs": 300,
                    "rows": {dev_id: [120, 60, rx_b, tx_b]},
                }, z=UTC))
            finally:
                w.close()

        # 1. Seed 12 GB traffic in December 2026 against 10 GB monthly quota -> evaluate_all cuts @gw_live
        t_dec = 1796913000  # 2026-12-10 14:30:00 UTC
        seed_win(t_dec, "d-00000001", 10 * GB, 2 * GB)

        r_put = _dispatch("PUT", "/api/gw/limits/" + u1, body={"quota_bytes": 10 * GB, "period": "month", "reset_day": 1})
        self.assertEqual(r_put.status, 200)

        ev1 = limits.evaluate_all(runner=self.w.runner, now=t_dec, z=UTC, notify_fn=lambda *a: None)
        self.assertIn(u1, ev1["paused"])
        self.assertNotIn(u1_ip1, self.w.nft.elements("gw_live"))
        self.assertNotIn(u1_ip2, self.w.nft.elements("gw_live"))
        self.assertIn(u2_ip, self.w.nft.elements("gw_live"))

        # Second tick in the same period must NOT falsely resume u1 while still over quota
        ev_same = limits.evaluate_all(runner=self.w.runner, now=t_dec + 120, z=UTC, notify_fn=lambda *a: None)
        self.assertEqual(ev_same["resumed"], [])
        self.assertNotIn(u1_ip1, self.w.nft.elements("gw_live"))

        # 2. Admin reset via POST /api/gw/limits/<uid>/reset restores u1 in state.json AND @gw_live
        with mock.patch("kaskad.gw.limits.time.time", return_value=t_dec + 180):
            r_rst = _dispatch("POST", "/api/gw/limits/" + u1 + "/reset", body={"resume": True})
        self.assertEqual(r_rst.status, 200)
        self.assertTrue(json.loads(r_rst.body.decode("utf-8"))["resumed"])
        self.assertIn(u1_ip1, self.w.nft.elements("gw_live"))
        self.assertIn(u1_ip2, self.w.nft.elements("gw_live"))

        # 3. Spend another 12 GB -> auto-pause again -> raise quota_bytes via PUT /api/v1/users/<uid>/limits -> live resume!
        seed_win(t_dec + 600, "d-00000001", 10 * GB, 2 * GB)
        limits.evaluate_all(runner=self.w.runner, now=t_dec + 660, z=UTC, notify_fn=lambda *a: None)
        self.assertNotIn(u1_ip1, self.w.nft.elements("gw_live"))

        tok = apiv1.create_token({"name": "Billing", "scopes": ["limits:write"]})["token"]
        with mock.patch("kaskad.gw.limits.time.time", return_value=t_dec + 700):
            r_raise = _dispatch("PUT", "/api/v1/users/" + u1 + "/limits",
                                headers={"Authorization": "Bearer " + tok},
                                body={"quota_bytes": 25 * GB})
        self.assertEqual(r_raise.status, 200)
        self.assertTrue(json.loads(r_raise.body.decode("utf-8"))["resumed"])
        self.assertIn(u1_ip1, self.w.nft.elements("gw_live"))
        self.assertIn(u1_ip2, self.w.nft.elements("gw_live"))

        # 4. Cross 25 GB quota -> paused -> advance clock to Jan 2, 2027 (monthly rollover) -> auto-resumes in @gw_live!
        seed_win(t_dec + 1200, "d-00000003", 14 * GB, 2 * GB)
        limits.evaluate_all(runner=self.w.runner, now=t_dec + 1260, z=UTC, notify_fn=lambda *a: None)
        self.assertNotIn(u1_ip1, self.w.nft.elements("gw_live"))

        t_jan = 1798891200  # 2027-01-02 12:00:00 UTC (new monthly period after reset_day=1)
        ev_roll = limits.evaluate_all(runner=self.w.runner, now=t_jan, z=UTC, notify_fn=lambda *a: None)
        self.assertIn(u1, ev_roll["resumed"])
        self.assertIsNone(ev_roll["users"][u1]["paused_by"])
        self.assertIn(u1_ip1, self.w.nft.elements("gw_live"))
        self.assertIn(u1_ip2, self.w.nft.elements("gw_live"))

        # 5. Expiry pause on u2 -> POST /api/gw/limits/<u2>/extend restores u2 in @gw_live
        limits.set_user_limits(u2, {"expires_at": t_jan - 60}, now=t_jan - 120, z=UTC, runner=self.w.runner)
        limits.evaluate_all(runner=self.w.runner, now=t_jan, z=UTC, notify_fn=lambda *a: None)
        self.assertNotIn(u2_ip, self.w.nft.elements("gw_live"))

        with mock.patch("kaskad.gw.limits.time.time", return_value=t_jan + 10):
            r_ext = _dispatch("POST", "/api/gw/limits/" + u2 + "/extend", body={"days": 30, "resume": True})
        self.assertEqual(r_ext.status, 200)
        self.assertTrue(json.loads(r_ext.body.decode("utf-8"))["resumed"])
        self.assertIn(u2_ip, self.w.nft.elements("gw_live"))

        # 6. max_ips pause -> stays paused while 2 IPs persist -> concurrent IPs drop to 1 -> auto-resumes in @gw_live
        limits.set_user_limits(u1, {"max_ips": 1, "ip_action": "pause"}, now=t_jan + 20, z=UTC, runner=self.w.runner)
        two_ips = [{"device": "d-00000001", "remote": "198.51.100.1"},
                   {"device": "d-00000003", "remote": "198.51.100.2"}]
        ev_ip_pause = limits.evaluate_all(sessions=two_ips, runner=self.w.runner, now=t_jan + 30, z=UTC,
                                          notify_fn=lambda *a: None)
        self.assertIn(u1, ev_ip_pause["paused"])
        self.assertNotIn(u1_ip1, self.w.nft.elements("gw_live"))

        ev_ip_still = limits.evaluate_all(sessions=two_ips, runner=self.w.runner, now=t_jan + 60, z=UTC,
                                          notify_fn=lambda *a: None)
        self.assertEqual(ev_ip_still["resumed"], [])
        self.assertNotIn(u1_ip1, self.w.nft.elements("gw_live"))

        one_ip = [{"device": "d-00000001", "remote": "198.51.100.1"}]
        ev_ip_ok = limits.evaluate_all(sessions=one_ip, runner=self.w.runner, now=t_jan + 90, z=UTC,
                                       notify_fn=lambda *a: None)
        self.assertIn(u1, ev_ip_ok["resumed"])
        self.assertIn(u1_ip1, self.w.nft.elements("gw_live"))


@unittest.skipUnless(shutil.which("node"), "node is not installed")
class FrontendKaskadSparkAndCspTest(unittest.TestCase):
    def test_static_csp_no_innerhtml_no_inline_style_and_i18n_parity(self):
        js_path = os.path.join(STATIC_DIR, "pages", "limits-api.js")
        ru_path = os.path.join(STATIC_DIR, "pages", "limits-api-i18n-ru.js")
        en_path = os.path.join(STATIC_DIR, "pages", "limits-api-i18n-en.js")
        css_path = os.path.join(STATIC_DIR, "limits-api.css")

        for p in (js_path, ru_path, en_path, css_path):
            self.assertTrue(os.path.isfile(p), p)

        with open(js_path, encoding="utf-8") as f:
            js_src = f.read()
        for forbidden in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval(", "new Function", ".style."):
            self.assertNotIn(forbidden, js_src)

        with open(en_path, encoding="utf-8") as f:
            en_src = f.read()
        self.assertIn('window.KASKAD_I18N_ADD_EN["limits-api"]', en_src)
        self.assertNotIn('window.KASKAD_I18N_ADD["limits-api"]', en_src)

        with open(css_path, encoding="utf-8") as f:
            css_src = f.read()
        self.assertIsNone(re.search(r"@import|url\(\s*['\"]?https?:", css_src))
        for cls in (".w2-inline-chart", ".w2-inline-foot", ".w2-area-wrap", ".w2-btn-168", ".w2-btn-132",
                    ".w2-grid2-eq", ".w2-lim-root .w2-head-52", ".w2-col-list", ".w2-inline-grid",
                    ".w2-lim-root .w2-card__foot", ".w2-lim-root .w2-card-compact", ".w2-lim-root .w2-nowrap-head"):
            self.assertIn(cls, css_src)
        # P3: shared utility names must not appear unscoped at root level
        for unscoped in (r"(?m)^\.w2-mono-pill\b", r"(?m)^\.w2-card-compact\b", r"(?m)^\.w2-nowrap-head\b"):
            self.assertIsNone(re.search(unscoped, css_src), unscoped)

        for p in (js_path, ru_path, en_path):
            res = subprocess.run(["node", "--check", p], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                 universal_newlines=True)
            self.assertEqual(res.returncode, 0, res.stderr)

        # Verify RU/EN dictionary key & placeholder parity and zero Cyrillic in EN/JS/CSS
        from tests.test_i18n_web import CYR, dictionary, holes
        ru_dict = dictionary("pages/limits-api-i18n-ru.js")
        en_dict = dictionary("pages/limits-api-i18n-en.js")
        self.assertGreater(len(ru_dict), 50)
        self.assertEqual(sorted(ru_dict.keys()), sorted(en_dict.keys()))
        for k in ru_dict:
            self.assertEqual(holes(ru_dict[k]), holes(en_dict[k]), k)
            self.assertIsNone(CYR.search(en_dict[k]), k)
        self.assertIsNone(CYR.search(js_src))
        self.assertIsNone(CYR.search(css_src))

    def test_kaskad_spark_graph_and_limits_ui_render_across_1440_820_390_in_node(self):
        script = r"""
const fs = require("fs");
const path = require("path");
const vm = require("vm");

const staticDir = process.argv[1];

class FakeClassList {
  constructor(el) { this.el = el; }
  _set() { return new Set((this.el.className || "").split(/\s+/).filter(Boolean)); }
  add(...names) { const s = this._set(); names.forEach((n) => n && s.add(n)); this.el.className = [...s].join(" "); }
  remove(...names) { const s = this._set(); names.forEach((n) => s.delete(n)); this.el.className = [...s].join(" "); }
  toggle(name, force) {
    const s = this._set();
    const on = force === undefined ? !s.has(name) : !!force;
    if (on) s.add(name); else s.delete(name);
    this.el.className = [...s].join(" ");
    return on;
  }
  contains(name) { return this._set().has(name); }
}

class FakeNode {
  constructor(tag, ns) {
    this.tagName = String(tag).toUpperCase();
    this.ns = ns || null;
    this.className = "";
    this.children = [];
    this.parentNode = null;
    this.attrs = Object.create(null);
    this.listeners = Object.create(null);
    this.style = { setProperty(k, v) { this[k] = v; } };
    this._text = "";
    this.hidden = false;
    this.value = "";
    this.checked = false;
    this.disabled = false;
    this.classList = new FakeClassList(this);
  }
  get isConnected() { return true; }
  get firstChild() { return this.children[0] || null; }
  get lastChild() { return this.children[this.children.length - 1] || null; }
  get offsetWidth() { return Math.max(18, (this.textContent || "").length * 7); }
  get textContent() {
    if (this.children.length === 0) return this._text;
    return this._text + this.children.map((c) => c.textContent || "").join("");
  }
  set textContent(v) {
    this.children = [];
    this._text = v === null || v === undefined ? "" : String(v);
  }
  setAttribute(k, v) {
    if (k === "style") throw new Error("CSP violation: inline style attribute prohibited");
    this.attrs[k] = String(v);
    if (k === "class") this.className = String(v);
  }
  getAttribute(k) { return k === "class" ? this.className : (k in this.attrs ? this.attrs[k] : null); }
  removeAttribute(k) { delete this.attrs[k]; }
  appendChild(child) {
    if (!child) return child;
    if (child.parentNode) {
      const idx = child.parentNode.children.indexOf(child);
      if (idx >= 0) child.parentNode.children.splice(idx, 1);
    }
    child.parentNode = this;
    this.children.push(child);
    return child;
  }
  insertBefore(child, ref) {
    if (!ref) return this.appendChild(child);
    if (child.parentNode) child.remove();
    child.parentNode = this;
    const i = this.children.indexOf(ref);
    if (i < 0) this.children.push(child); else this.children.splice(i, 0, child);
    return child;
  }
  replaceChildren(...nodes) {
    this.children.forEach((c) => { c.parentNode = null; });
    this.children = [];
    this._text = "";
    nodes.forEach((n) => {
      if (n !== null && n !== undefined) {
        this.appendChild(typeof n === "string" ? doc.createTextNode(n) : n);
      }
    });
  }
  remove() {
    if (this.parentNode) {
      const i = this.parentNode.children.indexOf(this);
      if (i >= 0) this.parentNode.children.splice(i, 1);
      this.parentNode = null;
    }
  }
  addEventListener(ev, fn) { (this.listeners[ev] = this.listeners[ev] || []).push(fn); }
  removeEventListener(ev, fn) {
    if (!this.listeners[ev]) return;
    this.listeners[ev] = this.listeners[ev].filter((x) => x !== fn);
  }
  getBoundingClientRect() {
    const sm = win.innerWidth <= 600;
    if ((this.className || "").includes("gx-gr__plot")) {
      return { left: 0, top: 0, width: Math.max(260, win.innerWidth - 120), height: sm ? 120 : 170 };
    }
    return { left: 0, top: 0, width: win.innerWidth, height: 40 };
  }
  getClientRects() { return [this.getBoundingClientRect()]; }
  querySelectorAll(sel) {
    const out = [];
    const match = (node) => {
      if (!node || !node.tagName) return false;
      if (sel.startsWith(".")) return node.classList.contains(sel.slice(1));
      return node.tagName.toLowerCase() === sel.toLowerCase();
    };
    const walk = (n) => {
      (n.children || []).forEach((c) => {
        if (match(c)) out.push(c);
        walk(c);
      });
    };
    walk(this);
    return out;
  }
}

const docEl = new FakeNode("html");
docEl.setAttribute("lang", "ru");
const bodyEl = new FakeNode("body");
const doc = {
  documentElement: docEl,
  body: bodyEl,
  fonts: { ready: Promise.resolve() },
  createElement: (t) => new FakeNode(t),
  createElementNS: (ns, t) => new FakeNode(t, ns),
  createTextNode: (txt) => { const n = new FakeNode("#text"); n._text = String(txt); return n; },
};

const win = {
  innerWidth: 1440,
  document: doc,
  getComputedStyle: () => ({ fontSize: "16px" }),
  requestAnimationFrame: (fn) => fn(),
  addEventListener: () => {},
  removeEventListener: () => {},
  Intl: Intl,
};
win.window = win;
win.globalThis = win;

const ctx = vm.createContext(win);
for (const rel of ["spark.js", "pages/limits-api-i18n-ru.js", "pages/limits-api.js"]) {
  vm.runInContext(fs.readFileSync(path.join(staticDir, rel), "utf8"), ctx, { filename: rel });
}

const vals90 = [];
for (let i = 0; i < 90; i++) {
  vals90.push(i < 5 ? null : (i === 40 ? null : Math.round((1.8 + (i % 5) * 0.4) * 1073741824)));
}
const now = 1796913000;
const series90 = {
  charts: true,
  range: "90d",
  step: 86400,
  t0: now - 90 * 86400,
  t1: now,
  n: 90,
  pre: 5,
  since: now - 85 * 86400,
  now: now,
  vals: vals90,
  points: vals90.map((v, i) => ({ ts: now - (90 - i) * 86400, total: v })),
  total_rx: 150 * 1073741824,
  total_tx: 30 * 1073741824,
  total_bytes: 180 * 1073741824,
  peak_bytes: 4 * 1073741824,
  avg_day_bytes: 2 * 1073741824,
};

const sampleOpts = {
  skipNetwork: true,
  users: [{
    user: { id: "u-1a2b3c4d", name: "Alice", enabled: true, devices: 2 },
    quota_bytes: 100 * 1073741824,
    used_bytes: 74 * 1073741824,
    remaining_bytes: 26 * 1073741824,
    pct: 74.0,
    period: "month",
    reset_day: 1,
    expires_at: 1811808000,
    expires_date: "2027-06-01",
    days_left: 175,
    max_ips: 3,
    active_ips: 2,
    note: "Family plan",
    page: { enabled: true, path: "/p/m8Kp1234567890123456789012345678901234569xQ" },
  }],
  devices: [
    { id: "d-1", user: "u-1a2b3c4d", name: "iPhone", platform: "ios", online: true, access: ["wg"] },
    { id: "d-2", user: "u-1a2b3c4d", name: "Keenetic", platform: "keenetic", online: true, access: ["awg2"] },
  ],
  webhooks: [{
    id: "wh-11223344",
    kind: "https",
    url: "https://ops.example.com/hooks/k3",
    display_url: "ops.example.com/hooks/k3",
    events: ["quota.warn80", "quota.exceeded"],
    enabled: true,
    last_status: 200,
  }],
  tokens: [{
    id: "tok-aabbccdd",
    name: "Billing Bot",
    masked: "ksk_v1_••••8d1c",
    scopes: ["users:write", "limits:write"],
    last_used_at: now - 240,
    expired: false,
  }],
  seriesByKey: { "u-1a2b3c4d:90d": series90 },
};

const results = {};
for (const width of [1440, 820, 390]) {
  win.innerWidth = width;
  const host = new FakeNode("div");
  const integrations = new FakeNode("div");
  const inst = win.KaskadLimitsApi.mount(integrations, sampleOpts);
  const drawer = win.KaskadLimitsApi.renderUserInlineDrawer(host, sampleOpts.users[0],
    {range:"90d", seriesByRange:{"90d":series90}, skipNetwork:true});
  const lines = host.querySelectorAll(".gx-gr__line");
  const nds = host.querySelectorAll(".gx-gr__nd");
  const dots = host.querySelectorAll(".gx-grid__dot--on");
  const grids = host.querySelectorAll(".gx-grid");
  const btns168 = host.querySelectorAll(".w2-btn-168");
  const btns132 = integrations.querySelectorAll(".w2-btn-132").concat(integrations.querySelectorAll(".w2-btn-152"));
  results[width] = {
    lineD: lines.length ? lines[0].getAttribute("d") : "",
    hasNd: nds.length > 0 && (nds[0].getAttribute("d") || "").startsWith("M"),
    hasDot: dots.length === 1,
    isSm: grids.length === 1 && grids[0].classList.contains("gx-grid--sm"),
    footer: host.querySelectorAll(".w2-inline-acts")[0].querySelectorAll("button").length,
    btns168: btns168.length,
    btns132: btns132.length,
  };
  inst.destroy();
}
console.log(JSON.stringify(results));
"""
        proc = subprocess.run(["node", "-e", script, STATIC_DIR], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              universal_newlines=True)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        out = json.loads(proc.stdout.strip())
        for w in ("1440", "820", "390"):
            self.assertTrue(out[w]["lineD"].startswith("M"), (w, out[w]))
            self.assertIn("C", out[w]["lineD"])  # Fritsch-Carlson monotone cubic curve
            self.assertTrue(out[w]["hasNd"], w)  # Dashed gap rendered for null point
            self.assertTrue(out[w]["hasDot"], w)
            self.assertEqual(out[w]["footer"], 3, w)  # CSV, Reset, Save
            self.assertEqual(out[w]["btns168"], 1, w)
            self.assertEqual(out[w]["btns132"], 4, w)  # +Webhook, Test, +Token, Revoke
        self.assertFalse(out["1440"]["isSm"])
        self.assertFalse(out["820"]["isSm"])
        self.assertTrue(out["390"]["isSm"])

    def test_userpage_js_renders_svg_quota_bar_and_expiry_under_strict_csp_in_node(self):
        script = r"""
const fs = require("fs");
const path = require("path");
const vm = require("vm");
const staticDir = process.argv[1];

class NodeEl {
  constructor(tag) {
    this.tag = String(tag).toLowerCase();
    this.className = "";
    this.attrs = {};
    this.children = [];
    this.hidden = false;
    this.disabled = false;
    this._text = "";
    this.parentNode = null;
    this.classList = { toggle: () => {} };
  }
  get firstChild() { return this.children[0] || null; }
  get textContent() { return this._text + this.children.map((c) => c.textContent || "").join(""); }
  set textContent(v) { this.children = []; this._text = String(v == null ? "" : v); }
  setAttribute(k, v) {
    if (k === "style" || /^on/i.test(k)) throw new Error("CSP attribute blocked: " + k);
    this.attrs[k] = String(v);
    if (k === "class") this.className = String(v);
  }
  getAttribute(k) { return k === "class" ? this.className : (this.attrs[k] || ""); }
  removeAttribute(k) { delete this.attrs[k]; }
  appendChild(c) { if (c) { c.parentNode = this; this.children.push(c); } return c; }
  removeChild(c) { this.children = this.children.filter((x) => x !== c); }
  querySelectorAll() { return []; }
  addEventListener(ev, fn) { this["_on_" + ev] = fn; }
  focus() {}
}

const byId = {
  "up-gate": new NodeEl("section"),
  "up-reveal": new NodeEl("button"),
  "up-status": new NodeEl("p"),
  "up-out": new NodeEl("div"),
  "up-ava": new NodeEl("span"),
  "up-name": Object.assign(new NodeEl("b"), { _text: "Alice" }),
  "up-lang": new NodeEl("nav"),
};

const docEl = new NodeEl("html");
docEl.setAttribute("lang", "en");
const doc = {
  title: "",
  documentElement: docEl,
  getElementById: (id) => byId[id] || null,
  querySelector: (sel) => {
    if (sel === 'meta[name="kaskad-nonce"]') return { getAttribute: () => "N".repeat(32) };
    if (sel === 'meta[name="kaskad-os"]') return { getAttribute: () => "ios" };
    if (sel === 'meta[name="kaskad-state"]') return { getAttribute: () => "ok" };
    if (sel === ".up-header") return new NodeEl("header");
    return null;
  },
  querySelectorAll: () => [],
  createElement: (t) => new NodeEl(t),
  createElementNS: (_ns, t) => new NodeEl(t),
  createTextNode: (txt) => Object.assign(new NodeEl("#text"), { _text: String(txt) }),
};

const payload = {
  ok: true,
  nonce: "M".repeat(32),
  user: { id: "u-1a2b3c4d", name: "Alice" },
  gateway: { enabled: true, host: "vpn.example.com" },
  quota: {
    quota_bytes: 107374182400,
    used_bytes: 85899345920,
    remaining_bytes: 21474836480,
    pct: 80.0,
    period: "month",
    expires_date: "Jun 1, 2027",
    remaining_text: "20.0 GB",
    quota_text: "100.0 GB",
  },
  devices: [],
};

const win = {
  document: doc,
  navigator: { maxTouchPoints: 0 },
  location: { protocol: "https:", origin: "https://vpn.example.com", pathname: "/p/" + "T".repeat(43) },
  DOMParser: function () {},
  setTimeout: setTimeout,
  fetch: () => Promise.resolve({ status: 200, text: () => Promise.resolve(JSON.stringify(payload)) }),
};
win.window = win;

const ctx = vm.createContext(win);
vm.runInContext(fs.readFileSync(path.join(staticDir, "user-i18n-en.js"), "utf8"), ctx);
vm.runInContext(fs.readFileSync(path.join(staticDir, "user.js"), "utf8"), ctx);

byId["up-reveal"]._on_click({ isTrusted: true });
setTimeout(() => {
  const outHtml = JSON.stringify(byId["up-out"].textContent);
  const findClass = (root, cls) => {
    const found = [];
    const walk = (n) => {
      if ((n.className || "").split(/\s+/).includes(cls)) found.push(n);
      (n.children || []).forEach(walk);
    };
    walk(root);
    return found;
  };
  const fills = findClass(byId["up-out"], "up-quota__fill");
  console.log(JSON.stringify({
    text: outHtml,
    fillWidth: fills.length ? fills[0].getAttribute("width") : null,
    warnBars: findClass(byId["up-out"], "is-warn").length,
  }));
}, 20);
"""
        proc = subprocess.run(["node", "-e", script, STATIC_DIR], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              universal_newlines=True)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        res = json.loads(proc.stdout.strip())
        self.assertIn("20.0 GB of 100.0 GB", res["text"])
        self.assertIn("Access until Jun 1, 2027", res["text"])
        self.assertEqual(res["fillWidth"], "800")
        self.assertGreaterEqual(res["warnBars"], 1)


    def test_b6_s5_z3_secret_prefix_routing_en_dict_mcp_checkboxes_and_zero_inline_style(self):
        script = r"""
const fs = require("fs");
const path = require("path");
const vm = require("vm");
const staticDir = process.argv[1];

class FakeClassList {
  constructor(el) { this.el = el; }
  _set() { return new Set((this.el.className || "").split(/\s+/).filter(Boolean)); }
  add(...names) { const s = this._set(); names.forEach((n) => n && s.add(n)); this.el.className = [...s].join(" "); }
  remove(...names) { const s = this._set(); names.forEach((n) => s.delete(n)); this.el.className = [...s].join(" "); }
  toggle(name, force) {
    const s = this._set();
    const on = force === undefined ? !s.has(name) : !!force;
    if (on) s.add(name); else s.delete(name);
    this.el.className = [...s].join(" ");
    return on;
  }
  contains(name) { return this._set().has(name); }
}

class FakeNode {
  constructor(tag, ns) {
    this.tagName = String(tag).toUpperCase();
    this.ns = ns || null;
    this.className = "";
    this.children = [];
    this.parentNode = null;
    this.attrs = Object.create(null);
    this.listeners = Object.create(null);
    this._styleMutated = false;
    const self = this;
    this.style = new Proxy({}, {
      set(_obj, prop, val) {
        self._styleMutated = true;
        self.attrs.style = String(prop) + ":" + String(val);
        return true;
      }
    });
    this._text = "";
    this.hidden = false;
    this.value = "";
    this.checked = false;
    this.disabled = false;
    this.classList = new FakeClassList(this);
  }
  get textContent() {
    if (!this.children.length) return this._text;
    return this._text + this.children.map((c) => c.textContent || "").join("");
  }
  set textContent(v) {
    this.children = [];
    this._text = v == null ? "" : String(v);
  }
  setAttribute(k, v) {
    this.attrs[k] = String(v);
    if (k === "class") this.className = String(v);
  }
  getAttribute(k) { return k === "class" ? this.className : (k in this.attrs ? this.attrs[k] : null); }
  appendChild(c) {
    if (!c) return c;
    c.parentNode = this;
    this.children.push(c);
    return c;
  }
  replaceChildren(...nodes) {
    this.children = [];
    this._text = "";
    nodes.forEach((n) => {
      if (n != null) this.appendChild(typeof n === "string" ? doc.createTextNode(n) : n);
    });
  }
  remove() {
    if (this.parentNode) {
      this.parentNode.children = this.parentNode.children.filter((x) => x !== this);
      this.parentNode = null;
    }
  }
  addEventListener(ev, fn) { (this.listeners[ev] = this.listeners[ev] || []).push(fn); }
  removeEventListener() {}
  dispatch(ev) { (this.listeners[ev] || []).forEach((fn) => fn({ target: this })); }
  click() { this.dispatch("click"); }
  querySelectorAll(sel) {
    const out = [];
    const match = (n) => {
      if (!n || !n.tagName || n.tagName === "#TEXT") return false;
      if (sel === "[style]") return n._styleMutated || Object.prototype.hasOwnProperty.call(n.attrs, "style");
      if (sel.startsWith(".")) return n.classList.contains(sel.slice(1));
      return n.tagName.toLowerCase() === sel.toLowerCase();
    };
    const walk = (n) => {
      (n.children || []).forEach((c) => {
        if (match(c)) out.push(c);
        walk(c);
      });
    };
    walk(this);
    return out;
  }
}

const docEl = new FakeNode("html");
docEl.setAttribute("lang", "en");
const clickedLinks = [];
const bodyEl = new FakeNode("body");
const origAppend = bodyEl.appendChild.bind(bodyEl);
bodyEl.appendChild = (node) => {
  if (node && node.tagName === "A") clickedLinks.push(node.getAttribute("href"));
  return origAppend(node);
};

const doc = {
  documentElement: docEl,
  body: bodyEl,
  createElement: (t) => new FakeNode(t),
  createElementNS: (ns, t) => new FakeNode(t, ns),
  createTextNode: (txt) => Object.assign(new FakeNode("#text"), { _text: String(txt) }),
};

const reqCalls = [];
const win = {
  innerWidth: 1440,
  location: { pathname: "/app-9f8e7d6c/index.html", origin: "https://vpn.example.com" },
  document: doc,
  KaskadPanel: {
    req: (method, p, body) => {
      reqCalls.push({ method, path: p, body });
      return Promise.resolve({
        ok: true,
        users: [{
          user: { id: "u-1a2b3c4d", name: "Alice", enabled: true, devices: 1 },
          quota_bytes: 100 * 1073741824,
          used_bytes: 74 * 1073741824,
          remaining_bytes: 26 * 1073741824,
          pct: 74.0,
          period: "month",
          reset_day: 1,
        }],
        webhooks: [],
        tokens: [],
      });
    },
  },
  addEventListener: () => {},
  removeEventListener: () => {},
  Intl: Intl,
};
win.window = win;
win.globalThis = win;

const ctx = vm.createContext(win);
for (const rel of ["pages/limits-api-i18n-ru.js", "pages/limits-api-i18n-en.js", "pages/limits-api.js"]) {
  vm.runInContext(fs.readFileSync(path.join(staticDir, rel), "utf8"), ctx, { filename: rel });
}

const host = new FakeNode("div");
const inst = win.KaskadLimitsApi.mount(host, {});
const drawer = new FakeNode("div");
win.KaskadLimitsApi.renderUserInlineDrawer(drawer,
  {id:"u-1a2b3c4d", name:"Alice", quota_bytes:100*1073741824, used_bytes:74*1073741824},
  {range:"90d"});

setTimeout(() => {
  const fills = drawer.querySelectorAll(".w2-meter-fill");
  const initialWidths = fills.map((r) => r.getAttribute("width"));

  // Trigger live input change on quota input (74 GB used / 200 GB new quota => 37.0%)
  const inputs = drawer.querySelectorAll("input");
  inputs[0].value = "200";
  inputs[0].dispatch("input");
  const updatedWidths = fills.map((r) => r.getAttribute("width"));

  drawer.querySelectorAll(".w2-inline-acts")[0].querySelectorAll("button")[0].click();
  host.querySelectorAll(".w2-btn-152")[1].click();
  const modalText = host.textContent;

  const styledNodes = host.querySelectorAll("[style]").length + drawer.querySelectorAll("[style]").length;
  const resolvedCsv = win.KaskadLimitsApi.pure.resolveApiUrl("/api/gw/users/u-1a2b3c4d/stats.csv?range=90d");

  console.log(JSON.stringify({
    ruStillIntact: win.KASKAD_I18N_ADD["limits-api"]["lim.btnSave"],
    enSeparateGlobal: win.KASKAD_I18N_ADD_EN["limits-api"]["lim.btnSave"],
    renderedEnText: drawer.textContent.includes("Save limits") && host.textContent.includes("REST API for custom scripts"),
    chartFailed: drawer.textContent.includes("Could not load traffic") && !drawer.querySelectorAll(".w2-area-line").length,
    reqCalls: reqCalls.map((c) => c.method + " " + c.path),
    clickedLinks,
    resolvedCsv,
    initialWidths,
    updatedWidths,
    hasMcpRead: modalText.includes("mcp:read"),
    hasMcpOperator: modalText.includes("mcp:operator"),
    styledNodes,
  }));
  inst.destroy();
}, 20);
"""
        proc = subprocess.run(["node", "-e", script, STATIC_DIR], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              universal_newlines=True)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        res = json.loads(proc.stdout.strip())
        self.assertEqual(res["ruStillIntact"], "Сохранить лимиты")
        self.assertEqual(res["enSeparateGlobal"], "Save limits")
        self.assertTrue(res["renderedEnText"], res)
        self.assertTrue(res["chartFailed"], res)
        self.assertIn("GET /api/gw/limits", res["reqCalls"])
        self.assertEqual(res["resolvedCsv"], "/app-9f8e7d6c/api/gw/users/u-1a2b3c4d/stats.csv?range=90d")
        self.assertEqual(res["clickedLinks"], ["/app-9f8e7d6c/api/gw/users/u-1a2b3c4d/stats.csv?range=90d"])
        self.assertEqual(res["initialWidths"], ["74.0"])
        self.assertEqual(res["updatedWidths"], ["37.0"])
        self.assertTrue(res["hasMcpRead"])
        self.assertTrue(res["hasMcpOperator"])
        self.assertEqual(res["styledNodes"], 0)


if __name__ == "__main__":
    unittest.main()
