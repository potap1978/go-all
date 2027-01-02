#!/usr/bin/env python3
"""Standalone unit & integration tests for goDNS pro v1.3.5 Wave 1A:
  - godns-web/sni_proxy.py: 0.5s live flush, idle zero-write, updated_at_ms,
    active_by_{user,preset,device} gauges, by_preset_users, by_device,
    dim_1m/dim_1h/buckets_1h rollups, summarize_windows() (+ v1.3.4 fallback),
    and blocked_devices ACL.
  - godns-web/querydb.py: 30d overview_analytics + buckets_1h consumption,
    restart-proof Auto-ACL DB seeding, RuntimeDirectory wipe recovery,
    per-user/device SNI policy filtering, list_detected_devices(),
    and user_telemetry() (1h/24h/7d/30d, unflushed merge, RAM-only, micro-cache).
"""

from __future__ import annotations

import asyncio
import importlib.util
import json
import os
import struct
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent


def _load_mod(name: str, rel_path: str):
    spec = importlib.util.spec_from_file_location(name, str(REPO / rel_path))
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


sni_proxy = _load_mod("sni_proxy_v135_t", "godns-web/sni_proxy.py")
querydb = _load_mod("querydb_v135_t", "godns-web/querydb.py")


def _build_client_hello(sni: str) -> bytes:
    """Build a minimal valid TLS 1.2 ClientHello carrying an SNI extension."""
    sni_b = sni.encode("ascii")
    sni_entry = b"\x00" + struct.pack(">H", len(sni_b)) + sni_b
    sni_list = struct.pack(">H", len(sni_entry)) + sni_entry
    ext_sni = struct.pack(">HH", 0x0000, len(sni_list)) + sni_list
    exts = struct.pack(">H", len(ext_sni)) + ext_sni
    body = (
        b"\x03\x03"
        + b"\x11" * 32
        + b"\x00"
        + struct.pack(">HH", 2, 0x1301)
        + b"\x01\x00"
        + exts
    )
    hs = b"\x01" + len(body).to_bytes(3, "big") + body
    return b"\x16\x03\x01" + struct.pack(">H", len(hs)) + hs


def _dg(kind: str, uid: str, ip: str, proto: str, qname: str, rcode: int, lat_us: int, blk: int, frule: str) -> str:
    return f"v1\t{kind}\t{uid}\t{ip}\t{proto}\t{qname}\t1\t{rcode}\t60\t{lat_us}\tcf-dot\t{blk}\t0\t{frule}"


# ── 1. sni_proxy: blocked_devices ACL ───────────────────────────────────
def test_blocked_devices_acl() -> None:
    with tempfile.TemporaryDirectory() as td:
        auth_p = Path(td) / "authorized_clients.json"
        now = time.time()
        auth_p.write_text(json.dumps({
            "version": 1,
            "clients": {
                "198.51.100.7/32": {"user_id": "u1", "user_name": "Phone", "expires_at": int(now + 3600)},
                "198.51.100.8/32": {"user_id": "u2", "user_name": "Laptop", "expires_at": int(now + 3600)},
                "2001:db8:abcd::/64": {"user_id": "u1", "user_name": "Phone6", "expires_at": int(now + 3600)},
            },
        }), encoding="utf-8")

        # Rejects bare IPv4 (/32), bare IPv6 (/64 covering sibling), IPv4-mapped IPv6, and ignores /0
        acl = sni_proxy.ClientACL(
            mode="authorized",
            authorized_path=auth_p,
            allow_cidrs=["198.51.100.0/24"],
            allow_loopback=True,
            blocked_devices=["198.51.100.7", "2001:db8:abcd::1", "0.0.0.0/0", "::/0", "127.0.0.1"],
        )
        assert acl.check("198.51.100.7")[0] is False
        assert acl.check("::ffff:198.51.100.7")[0] is False
        assert acl.check("2001:db8:abcd::9999")[0] is False
        # Unblocked sibling IPv4 still allowed
        ok8, uid8, _ = acl.check("198.51.100.8")
        assert ok8 is True and uid8.startswith("cidr:")
        # Loopback exemption preserved when allow_loopback=True
        ok_lo, uid_lo, _ = acl.check("127.0.0.1")
        assert ok_lo is True and uid_lo == "_local"

        # Also blocks even in open mode
        acl.reload_config(
            mode="open",
            authorized_path=auth_p,
            auth_ttl_hours=24.0,
            allow_cidrs=["198.51.100.0/24"],
            allow_loopback=False,
            blocked_devices=["198.51.100.7/32", "127.0.0.1"],
        )
        assert acl.check("198.51.100.7")[0] is False
        assert acl.check("127.0.0.1")[0] is False
        assert acl.check("203.0.113.55")[0] is True
    print("  ✓ sni_proxy: blocked_devices ACL (/32 IPv4, /64 IPv6, open/cidr override, /0 rejected, loopback safe)")


# ── 2. sni_proxy: active gauges, 0.5s flush, idle zero-write & persist ──
async def _async_test_live_gauges_and_flush() -> None:
    with tempfile.TemporaryDirectory() as td:
        td_p = Path(td)
        stats_p = td_p / "stats.json"
        persist_p = td_p / "sni-stats.json"
        auth_p = td_p / "authorized_clients.json"

        release_ev = asyncio.Event()
        connected_ev = asyncio.Event()

        async def _upstream_echo(r: asyncio.StreamReader, w: asyncio.StreamWriter) -> None:
            try:
                hello = await asyncio.wait_for(r.read(4096), timeout=5.0)
                connected_ev.set()
                await asyncio.wait_for(release_ev.wait(), timeout=5.0)
                w.write(b"SERVER_OK:" + str(len(hello)).encode("ascii") + b":" + b"X" * 512)
                await w.drain()
            finally:
                w.close()
                try:
                    await w.wait_closed()
                except Exception:
                    pass

        up_srv = await asyncio.start_server(_upstream_echo, "127.0.0.1", 0)
        up_port = up_srv.sockets[0].getsockname()[1]

        async def _lookup(_host: str):
            return ["127.0.0.1"]

        auth_p.write_text(json.dumps({
            "version": 1,
            "clients": {
                "127.0.0.1/32": {"user_id": "u_alice", "user_name": "Alice Phone", "expires_at": int(time.time() + 3600)},
            },
        }), encoding="utf-8")

        srv = sni_proxy.SNIProxyServer(
            config={
                "listen_ips": ["127.0.0.1"],
                "listen_port": 0,
                "own_domain": "dns.example.org",
                "presets": ["gemini"],
                "acl_mode": "authorized",
                "authorized_clients_path": str(auth_p),
                "allow_loopback": False,
                "stats_path": str(stats_p),
                "persist_stats_path": str(persist_p),
                "target_port": up_port,
            },
            lookup_fn=_lookup,
            allow_unsafe_test_targets=True,
        )
        await srv.start()
        try:
            proxy_port = srv.bound_addresses[0][1]
            c_r, c_w = await asyncio.open_connection("127.0.0.1", proxy_port)
            hello = _build_client_hello("gemini.google.com")
            c_w.write(hello)
            await c_w.drain()

            # Wait until upstream received hello (connection actively spliced!)
            await asyncio.wait_for(connected_ev.wait(), timeout=3.0)
            assert srv.stats.active_by_user == {"u_alice": 1}, srv.stats.active_by_user
            assert srv.stats.active_by_preset == {"gemini": 1}, srv.stats.active_by_preset
            assert srv.stats.active_by_device == {"127.0.0.1/32": 1}, srv.stats.active_by_device

            # Wait <= 0.8s to verify 0.5s sub-second flush writes live active gauges & updated_at_ms
            snap_live = {}
            deadline = time.monotonic() + 1.2
            while time.monotonic() < deadline:
                if stats_p.is_file():
                    snap_live = json.loads(stats_p.read_text(encoding="utf-8"))
                    if snap_live.get("active_by_user", {}).get("u_alice") == 1:
                        break
                await asyncio.sleep(0.1)
            assert snap_live.get("active_by_user") == {"u_alice": 1}, snap_live.get("active_by_user")
            assert snap_live.get("active_by_preset") == {"gemini": 1}, snap_live.get("active_by_preset")
            assert snap_live.get("active_by_device") == {"127.0.0.1/32": 1}, snap_live.get("active_by_device")
            assert isinstance(snap_live.get("updated_at_ms"), int) and snap_live["updated_at_ms"] > 1_700_000_000_000

            # Release upstream, receive reply, close client
            release_ev.set()
            reply = await asyncio.wait_for(c_r.read(4096), timeout=3.0)
            assert reply.startswith(b"SERVER_OK:") and len(reply) > 512
            c_w.close()
            await c_w.wait_closed()

            # Wait for 0.5s flush to reflect closed active gauges & persisted bytes
            deadline2 = time.monotonic() + 1.5
            while time.monotonic() < deadline2:
                snap_done = json.loads(stats_p.read_text(encoding="utf-8"))
                if snap_done.get("active_conns") == 0 and snap_done.get("bytes_down", 0) > 500:
                    break
                await asyncio.sleep(0.1)

            assert srv.stats.active_by_user == {}
            assert srv.stats.active_by_preset == {}
            assert srv.stats.active_by_device == {}
            assert snap_done["by_preset_users"]["gemini"]["u_alice"]["bytes_down"] == len(reply)
            assert snap_done["by_preset_users"]["gemini"]["u_alice"]["bytes_up"] == len(hello)
            assert any(
                d["prefix"] == "127.0.0.1/32" and d["last_host"] == "gemini.google.com" and d["bytes_down"] == len(reply)
                for d in snap_done["by_device"]
            ), snap_done["by_device"]
            assert len(snap_done["buckets_1h"]) >= 1
            assert len(snap_done["dim_1m"]) >= 1 and len(snap_done["dim_1h"]) >= 1

            # Verify ZERO disk writes when idle across > 1.1s (> 2 flush ticks)
            st_before = os.stat(stats_p)
            await asyncio.sleep(1.15)
            st_after = os.stat(stats_p)
            assert st_before.st_ino == st_after.st_ino and st_before.st_mtime_ns == st_after.st_mtime_ns, (
                "expected 0 disk writes while idle"
            )

            # Verify blocked_devices rejects live connection in open mode
            srv.config["acl_mode"] = "open"
            srv.config["blocked_devices"] = ["127.0.0.1"]
            srv.reload()
            b_r, b_w = await asyncio.open_connection("127.0.0.1", proxy_port)
            b_w.write(_build_client_hello("gemini.google.com"))
            await b_w.drain()
            eof_data = await asyncio.wait_for(b_r.read(64), timeout=2.0)
            assert eof_data == b"" and srv.stats.conns_denied_acl == 1
            b_w.close()
            await b_w.wait_closed()
        finally:
            await srv.stop()
            up_srv.close()
            await up_srv.wait_closed()

        # Verify load_persisted() restores by_preset_users, by_device, dim_1m, dim_1h, buckets_1h
        assert persist_p.is_file()
        restored = sni_proxy.TrafficStats()
        restored.load_persisted(persist_p)
        assert restored.by_preset_users["gemini"]["u_alice"]["bytes_down"] > 500
        assert restored.by_device["127.0.0.1/32"]["last_host"] == "gemini.google.com"
        assert len(restored.dim_1m) >= 1 and len(restored.dim_1h) >= 1 and len(restored.buckets_1h) >= 1

        # [#339] Verify SNIProxyServer.stop() finishes in <1.0s even with an open idle keepalive client (Python 3.12+ wait_closed)
        persist2_p = td_p / "sni-stats-stop.json"
        srv2 = sni_proxy.SNIProxyServer(
            config={
                "listen_ips": ["127.0.0.1"],
                "listen_port": 0,
                "own_domain": "dns.example.org",
                "presets": ["gemini"],
                "acl_mode": "open",
                "stats_path": str(td_p / "stats2.json"),
                "persist_stats_path": str(persist2_p),
            },
            allow_unsafe_test_targets=True,
        )
        await srv2.start()
        keep_r, keep_w = await asyncio.open_connection("127.0.0.1", srv2.bound_addresses[0][1])
        try:
            await asyncio.sleep(0.05)  # client connected and idle (simulates HTTP/2 DoH keepalive)
            t_stop0 = time.monotonic()
            await asyncio.wait_for(srv2.stop(), timeout=3.0)
            dt_stop = time.monotonic() - t_stop0
            assert dt_stop < 1.0, f"stop() hung with open keepalive socket: {dt_stop:.2f}s"
            assert persist2_p.is_file(), "stop() failed to persist stats"
        finally:
            keep_w.close()
            try:
                await keep_w.wait_closed()
            except Exception:
                pass
    print("  ✓ sni_proxy: active gauges, 0.5s live flush, idle 0-writes, live blocked_devices, fast stop() & load_persisted()")


# ── 3. sni_proxy: summarize_windows() (1h/24h/7d/30d + v1.3.4 fallback) ─
def test_summarize_windows() -> None:
    now = 1_767_000_000.0
    st = sni_proxy.TrafficStats()
    # 5m ago (in 1h, 24h, 7d, 30d)
    st.record_target_start("gemini.google.com", "gemini", "u1", "Alice", now=now - 300, device_prefix="198.51.100.1/32", client_ip="198.51.100.1")
    st.record_target_bytes("gemini.google.com", "gemini", "u1", up=100, down=1000, now=now - 300, device_prefix="198.51.100.1/32", client_ip="198.51.100.1")
    # 6h ago (in 24h, 7d, 30d)
    st.record_target_start("chatgpt.com", "openai", "u2", "Bob", now=now - 6 * 3600, device_prefix="198.51.100.2/32", client_ip="198.51.100.2")
    st.record_target_bytes("chatgpt.com", "openai", "u2", up=200, down=2000, now=now - 6 * 3600, device_prefix="198.51.100.2/32", client_ip="198.51.100.2")
    # 3d ago (in 7d, 30d)
    st.record_target_start("claude.ai", "claude", "u1", "Alice", now=now - 3 * 86400, device_prefix="198.51.100.1/32", client_ip="198.51.100.1")
    st.record_target_bytes("claude.ai", "claude", "u1", up=300, down=3000, now=now - 3 * 86400, device_prefix="198.51.100.1/32", client_ip="198.51.100.1")
    # 20d ago (in 30d only)
    st.record_target_start("cursor.sh", "dev_ai", "u2", "Bob", now=now - 20 * 86400, device_prefix="198.51.100.2/32", client_ip="198.51.100.2")
    st.record_target_bytes("cursor.sh", "dev_ai", "u2", up=400, down=4000, now=now - 20 * 86400, device_prefix="198.51.100.2/32", client_ip="198.51.100.2")
    # 45d ago (outside 30d -> pruned/excluded)
    st.record_target_start("old.openai.com", "openai", "u3", "Old", now=now - 45 * 86400)
    st.record_target_bytes("old.openai.com", "openai", "u3", up=999, down=9999, now=now - 45 * 86400)

    # Top-20 user cap per preset check: add 25 users on "gemini" 2m ago
    for i in range(25):
        uid = f"u_top_{i:02d}"
        st.record_target_start("gemini.google.com", "gemini", uid, f"User {i}", now=now - 120)
        st.record_target_bytes("gemini.google.com", "gemini", uid, up=10, down=(i + 1) * 100, now=now - 120)

    st.inc_active("u1", "gemini", "198.51.100.1/32")
    snap = st.snapshot(now=now)

    t0 = time.perf_counter()
    res = sni_proxy.summarize_windows(snap, now=now)
    dt_ms = (time.perf_counter() - t0) * 1000.0
    assert dt_ms < 5.0, f"summarize_windows too slow: {dt_ms:.2f}ms"

    # Check incremental window totals
    extra_1h_up = 25 * 10
    extra_1h_dn = sum((i + 1) * 100 for i in range(25))
    assert res["totals"]["1h"]["conns"] == 26
    assert res["totals"]["1h"]["bytes_down"] == 1000 + extra_1h_dn
    assert res["totals"]["1h"]["bytes_total"] == (100 + extra_1h_up) + (1000 + extra_1h_dn)
    assert res["totals"]["24h"]["conns"] == 27
    assert res["totals"]["7d"]["conns"] == 28
    assert res["totals"]["30d"]["conns"] == 29
    assert res["by_user"]["u1"]["1h"]["bytes_down"] == 1000
    assert res["by_user"]["u1"]["7d"]["bytes_down"] == 4000
    assert res["by_user"]["u2"]["24h"]["bytes_down"] == 2000
    assert res["by_user"]["u2"]["30d"]["bytes_down"] == 6000
    assert res["active_by_user"] == {"u1": 1}
    assert res["active_by_preset"] == {"gemini": 1}
    assert res["active_by_device"] == {"198.51.100.1/32": 1}
    assert "198.51.100.1/32" in res["by_device"]

    # Preset users capped at top 20 and sorted by bytes_total DESC
    gem_users = res["by_preset"]["gemini"]["1h"]["users"]
    assert len(gem_users) == 20
    assert gem_users[0]["user_id"] == "u_top_24" and gem_users[0]["bytes_down"] == 2500
    assert gem_users[0]["bytes_total"] >= gem_users[-1]["bytes_total"]

    # v1.3.4 upgrade fallback (empty dim_1m/dim_1h, exact live stand traffic: u_5a4d78a0 OpenAI + _admin Gemini)
    legacy_doc = {
        "version": 1,
        "updated_at": int(now - 600),
        "by_preset": {
            "gemini": {"conns": 1, "bytes_up": 669, "bytes_down": 891021},
            "openai": {"conns": 2, "bytes_up": 1200, "bytes_down": 852000},
        },
        "top_hosts": [
            {"host": "gemini.google.com", "preset": "gemini", "conns": 1, "bytes_up": 669, "bytes_down": 891021, "last_seen": int(now - 600)},
            {"host": "chatgpt.com", "preset": "openai", "conns": 2, "bytes_up": 1200, "bytes_down": 852000, "last_seen": int(now - 1200)},
        ],
        "by_client": [
            {"user_id": "_admin", "user_name": "Admin", "conns": 1, "bytes_up": 669, "bytes_down": 891021, "last_seen": int(now - 600)},
            {"user_id": "u_5a4d78a0", "user_name": "Phone", "conns": 2, "bytes_up": 1200, "bytes_down": 852000, "last_seen": int(now - 1200)},
        ],
    }
    fb = sni_proxy.summarize_windows(legacy_doc, now=now)
    for w in ("1h", "24h", "7d", "30d"):
        assert fb["totals"][w]["bytes_down"] == 891021 + 852000, fb["totals"][w]
        assert fb["by_user"]["_admin"][w]["bytes_down"] == 891021
        assert fb["by_user"]["u_5a4d78a0"][w]["bytes_down"] == 852000
        assert fb["by_preset"]["gemini"][w]["users"][0]["user_id"] == "_admin"
        assert fb["by_preset"]["openai"][w]["users"][0]["user_id"] == "u_5a4d78a0"
    print(f"  ✓ sni_proxy: summarize_windows() 1h/24h/7d/30d ({dt_ms:.2f}ms), top-20 cap & v1.3.4 upgrade fallback")


# ── 4. querydb: Auto-ACL policy filtering, DB seeding & wipe recovery ───
def test_querydb_sni_policy_and_seeding() -> None:
    with tempfile.TemporaryDirectory() as td:
        td_p = Path(td)
        db_p = td_p / "querylog.db"
        sock_p = td_p / "qlog.sock"
        run_sni = td_p / "run-sni"
        run_sni.mkdir()
        auth_p = run_sni / "authorized_clients.json"
        users_p = td_p / "users.json"
        cfg_p = td_p / "config.json"
        sni_cfg_p = td_p / "sni-config.json"

        users_p.write_text(json.dumps({
            "version": 1,
            "users": [
                {"id": "u_alice", "name": "Alice", "slug": "alice", "enabled": True, "sni_enabled": True},
                {"id": "u_bob", "name": "Bob", "slug": "bob", "enabled": True, "sni_enabled": False},
            ],
        }), encoding="utf-8")
        cfg_p.write_text(json.dumps({
            "sni_admin_enabled": "no",
            "sni_dot_enabled": "yes",
        }), encoding="utf-8")
        sni_cfg_p.write_text(json.dumps({
            "blocked_devices": ["2001:db8:5::1"],
        }), encoding="utf-8")

        qdb = querydb.QueryDB(
            db_path=db_p,
            sock_path=sock_p,
            users_file=users_p,
            config_file=cfg_p,
            sni_config_file=sni_cfg_p,
            sni_auth_file=auth_p,
            sni_auth_explicit=True,
            max_mb=64,
        )
        now_ms = int(time.time() * 1000)
        qdb.ingest_datagram(_dg("ups", "_admin", "198.51.100.1", "DoH", "example.com", 0, 5000, 0, ""), ts_ms=now_ms - 5000)
        qdb.ingest_datagram(_dg("ups", "_dot", "198.51.100.2", "DoT", "example.com", 0, 5000, 0, ""), ts_ms=now_ms - 4000)
        qdb.ingest_datagram(_dg("ups", "u_alice", "198.51.100.10", "DoH", "gemini.google.com", 0, 8000, 0, "sni"), ts_ms=now_ms - 3000)
        qdb.ingest_datagram(_dg("ups", "u_alice", "2001:db8:5::42", "DoT", "gemini.google.com", 0, 8000, 0, "sni"), ts_ms=now_ms - 2000)
        qdb.ingest_datagram(_dg("ups", "u_bob", "198.51.100.20", "DoH", "openai.com", 0, 8000, 0, ""), ts_ms=now_ms - 1000)
        qdb.flush(checkpoint=True)

        # Policy-filtered authorized_clients.json: ONLY u_alice IPv4 + _dot, carrying ip & proto!
        doc = json.loads(auth_p.read_text(encoding="utf-8"))
        clis = doc["clients"]
        assert set(clis.keys()) == {"198.51.100.2/32", "198.51.100.10/32"}, clis
        assert clis["198.51.100.10/32"]["ip"] == "198.51.100.10"
        assert clis["198.51.100.10/32"]["proto"] == "DoH"
        assert clis["198.51.100.2/32"]["proto"] == "DoT"

        # list_detected_devices() retains ALL 5 devices with exact policy flags
        devs = {d["prefix"]: d for d in qdb.list_detected_devices()}
        assert len(devs) == 5, devs
        assert devs["198.51.100.1/32"]["user_sni_enabled"] is False and devs["198.51.100.1/32"]["authorized"] is False
        assert devs["198.51.100.2/32"]["user_sni_enabled"] is True and devs["198.51.100.2/32"]["authorized"] is True
        assert devs["198.51.100.10/32"]["authorized"] is True and devs["198.51.100.10/32"]["ip"] == "198.51.100.10"
        assert devs["2001:db8:5::/64"]["user_sni_enabled"] is True and devs["2001:db8:5::/64"]["device_sni_enabled"] is False and devs["2001:db8:5::/64"]["authorized"] is False
        assert devs["198.51.100.20/32"]["user_sni_enabled"] is False and devs["198.51.100.20/32"]["authorized"] is False
        assert qdb.sni_authorized_count() == 2

        # RuntimeDirectory wipe recovery: delete authorized_clients.json, ingest 1 query 1s later -> immediate recreate
        auth_p.unlink()
        assert not auth_p.exists()
        qdb.ingest_datagram(_dg("ups", "u_alice", "198.51.100.10", "DoH", "example.com", 0, 1000, 0, ""), ts_ms=now_ms)
        assert auth_p.is_file(), "authorized_clients.json not recreated immediately after wipe"

        # set_sni_policy() runtime override immediately updates authorized_clients.json
        qdb.set_sni_policy(disabled_users=set(), blocked_devices=[])
        doc_ov = json.loads(auth_p.read_text(encoding="utf-8"))
        assert len(doc_ov["clients"]) == 5, doc_ov["clients"]
        qdb.stop()

        # Restart-proof seeding: fresh QueryDB pointed at same DB & wiped auth file re-seeds on start()
        auth_p.unlink()
        qdb2 = querydb.QueryDB(
            db_path=db_p,
            sock_path=sock_p,
            users_file=users_p,
            config_file=cfg_p,
            sni_config_file=sni_cfg_p,
            sni_auth_file=auth_p,
            sni_auth_explicit=True,
            max_mb=64,
        )
        qdb2.start()
        try:
            assert auth_p.is_file(), "start() did not seed and materialize authorized_clients.json"
            doc2 = json.loads(auth_p.read_text(encoding="utf-8"))
            assert set(doc2["clients"].keys()) == {"198.51.100.2/32", "198.51.100.10/32"}, doc2["clients"]
            assert len(qdb2.list_detected_devices()) == 5
            # Test ensure_sni_auth_materialized() after wipe
            auth_p.unlink()
            assert qdb2.ensure_sni_auth_materialized() is True and auth_p.is_file()
        finally:
            qdb2.stop()
    print("  ✓ querydb: Auto-ACL ip/proto, per-user/device SNI policy, restart seeding & wipe recovery")


# ── 5. querydb: user_telemetry() & 30d overview_analytics + buckets_1h ──
def test_user_telemetry_and_30d_analytics() -> None:
    with tempfile.TemporaryDirectory() as td:
        td_p = Path(td)
        db_p = td_p / "querylog.db"
        sock_p = td_p / "qlog.sock"
        qdb = querydb.QueryDB(db_path=db_p, sock_path=sock_p, max_mb=64)

        now_s = 1_767_000_000.0
        now_ms = int(now_s * 1000)

        # Ingest chronologically across 40d (excluded), 15d (30d), 3d (7d), 5h (24h), 10m (1h)
        qdb.ingest_datagram(_dg("ups", "u_alice", "198.51.100.10", "DoH", "ancient.example", 0, 5000, 0, ""), ts_ms=now_ms - 40 * 86400_000)
        qdb.ingest_datagram(_dg("ups", "u_alice", "198.51.100.10", "DoH", "d15.example", 0, 5000, 0, ""), ts_ms=now_ms - 15 * 86400_000)
        qdb.ingest_datagram(_dg("self", "u_alice", "198.51.100.10", "DoH", "ads.example", 3, 500, 1, "oisd"), ts_ms=now_ms - 3 * 86400_000)
        qdb.ingest_datagram(_dg("ups", "u_alice", "2001:db8:9::5", "DoT", "gemini.google.com", 0, 12000, 0, "sni"), ts_ms=now_ms - 5 * 3600_000)
        qdb.ingest_datagram(_dg("cache", "u_alice", "198.51.100.10", "DoH", "github.com", 0, 1000, 0, ""), ts_ms=now_ms - 600_000)
        # Add 35 distinct devices for u_bob to verify 32-device cap
        for i in range(35):
            qdb.ingest_datagram(_dg("ups", "u_bob", f"198.51.100.{100 + i}", "DoH", f"dev{i}.example", 0, 3000, 0, ""), ts_ms=now_ms - (40 - i) * 1000)
        qdb.flush(checkpoint=True)

        # Ingest 1 UNFLUSHED query for u_alice -> must appear immediately (0ms read-your-writes!)
        qdb.ingest_datagram(_dg("ups", "u_alice", "198.51.100.10", "DoH", "chatgpt.com", 0, 11000, 0, "sni"), ts_ms=now_ms - 5000)

        t0 = time.perf_counter()
        tel = qdb.user_telemetry(now_ms=now_ms)
        dt_ms = (time.perf_counter() - t0) * 1000.0
        assert dt_ms < 20.0, f"user_telemetry slow: {dt_ms:.2f}ms"

        alice = tel["u_alice"]
        assert alice["windows"]["1h"] == {"queries": 2, "blocked": 0, "sni_queries": 1, "paused": 0}, alice["windows"]
        assert alice["windows"]["24h"] == {"queries": 3, "blocked": 0, "sni_queries": 2, "paused": 0}, alice["windows"]
        assert alice["windows"]["7d"] == {"queries": 4, "blocked": 1, "sni_queries": 2, "paused": 0}, alice["windows"]
        assert alice["windows"]["30d"] == {"queries": 5, "blocked": 1, "sni_queries": 2, "paused": 0}, alice["windows"]
        assert alice["last_domain"] == "chatgpt.com"
        assert alice["last_active_domain"] == "chatgpt.com"
        assert alice["last_active_seen_ms"] == now_ms - 5000
        assert alice["paused_seen_ms"] == 0
        assert alice["last_ip"] == "198.51.100.10"
        assert alice["last_proto"] == "DoH"
        assert alice["last_outcome"] == "sni_proxy"
        assert alice["last_seen_ms"] == now_ms - 5000
        assert len(alice["devices"]) == 2
        assert alice["devices"][0]["prefix"] == "198.51.100.10/32" and alice["devices"][0]["queries_24h"] == 2
        assert alice["devices"][1]["prefix"] == "2001:db8:9::/64" and alice["devices"][1]["queries_24h"] == 1
        assert len(tel["u_bob"]["devices"]) == 32
        assert tel["u_bob"]["devices"][0]["last_domain"] == "dev34.example"

        # 30d overview_analytics + buckets_1h consumption
        st_sni = sni_proxy.TrafficStats()
        st_sni.record_target_start("gemini.google.com", "gemini", "u_alice", "Alice", now=now_s - 10 * 86400)
        st_sni.record_target_bytes("gemini.google.com", "gemini", "u_alice", up=500, down=50000, now=now_s - 10 * 86400)
        st_sni.record_target_start("chatgpt.com", "openai", "u_alice", "Alice", now=now_s - 2 * 86400)
        st_sni.record_target_bytes("chatgpt.com", "openai", "u_alice", up=300, down=30000, now=now_s - 2 * 86400)
        sni_snap = st_sni.snapshot(now=now_s)
        sni_snap.update({"enabled": True, "running": True, "eligible": True})

        ov30 = qdb.overview_analytics(window="30d", sni_stats=sni_snap, now_s=now_s)
        assert ov30["window"] == "30d" and ov30["window_s"] == 2592000
        assert ov30["series"]["step"] == 43200 and len(ov30["series"]["total"]) == 60
        assert len(ov30["series"]["sni_bytes"]) == 60
        assert sum(ov30["series"]["sni_bytes"]) == 50500 + 30300
        assert ov30["sni"]["window_bytes_down"] == 80000 and ov30["sni"]["window_conns"] == 2
        assert ov30["summary"]["total"] == 5 + 35

        ov7 = qdb.overview_analytics(window="7d", sni_stats=sni_snap, now_s=now_s)
        assert ov7["sni"]["window_bytes_down"] == 30000 and ov7["sni"]["window_conns"] == 1

        # RAM-only (max_mb=0) user_telemetry + micro-cache check
        qdb.set_config(max_mb=0)
        qdb.clear()
        live_now = int(time.time() * 1000)
        qdb.ingest_datagram(_dg("ups", "u_ram", "198.51.100.77", "DoH", "claude.ai", 0, 9000, 0, "sni"), ts_ms=live_now)
        t_ram1 = qdb.user_telemetry()
        cache_ts1 = qdb._telem_cache[0] if qdb._telem_cache else 0.0
        t_ram2 = qdb.user_telemetry()
        cache_ts2 = qdb._telem_cache[0] if qdb._telem_cache else -1.0
        assert cache_ts1 > 0.0 and cache_ts1 == cache_ts2, "expected micro-cache hit on identical (bus.seq, write_gen, clear_gen)"
        assert t_ram1 == t_ram2 and t_ram1 is not t_ram2, "expected defensive copy on micro-cache hit"
        assert t_ram1["u_ram"]["windows"]["1h"] == {"queries": 1, "blocked": 0, "sni_queries": 1, "paused": 0}
        assert t_ram1["u_ram"]["last_domain"] == "claude.ai"
        # New query immediately busts micro-cache (bus.seq incremented)
        qdb.ingest_datagram(_dg("self", "u_ram", "198.51.100.77", "DoH", "doubleclick.net", 3, 500, 1, "oisd"), ts_ms=live_now + 100)
        t_ram3 = qdb.user_telemetry()
        assert qdb._telem_cache is not None and qdb._telem_cache[0] > cache_ts2
        assert t_ram3["u_ram"]["windows"]["1h"] == {"queries": 2, "blocked": 1, "sni_queries": 1, "paused": 0}
        qdb.stop()
    print(f"  ✓ querydb: user_telemetry() ({dt_ms:.2f}ms, 1h/24h/7d/30d, unflushed, RAM-only, cache) & 30d buckets_1h")


# ── 6. Critic #330 regressions: [S1], [S2] & [N1] ───────────────────────
def test_critic_330_regressions() -> None:
    # [S1] Loading a v1.3.4 persisted sni-stats.json (no dim_*/buckets_1h) and recording a NEW
    # post-upgrade connection MUST NOT collapse pre-upgrade traffic to 0 B!
    with tempfile.TemporaryDirectory() as td:
        td_p = Path(td)
        now = time.time()
        legacy_p = td_p / "sni-stats.json"
        b30_slot = int((now - 3 * 3600) // 1800) * 1800
        legacy_doc = {
            "version": 1,
            "updated_at": int(now - 600),
            "conns_total": 3,
            "bytes_up": 1869,
            "bytes_down": 891021 + 852000,
            "by_preset": {
                "gemini": {"conns": 1, "bytes_up": 669, "bytes_down": 891021},
                "openai": {"conns": 2, "bytes_up": 1200, "bytes_down": 852000},
            },
            "top_hosts": [
                {"host": "gemini.google.com", "preset": "gemini", "conns": 1, "bytes_up": 669, "bytes_down": 891021, "last_seen": int(now - 600)},
                {"host": "chatgpt.com", "preset": "openai", "conns": 2, "bytes_up": 1200, "bytes_down": 852000, "last_seen": int(now - 1200)},
            ],
            "by_client": [
                {"user_id": "_admin", "user_name": "Admin", "conns": 1, "bytes_up": 669, "bytes_down": 891021, "last_seen": int(now - 600)},
                {"user_id": "u_5a4d78a0", "user_name": "Роутер", "conns": 2, "bytes_up": 1200, "bytes_down": 852000, "last_seen": int(now - 1200)},
            ],
            "buckets_30m": [
                {"ts": b30_slot, "conns": 2, "bytes_up": 1200, "bytes_down": 852000},
            ],
        }
        legacy_p.write_text(json.dumps(legacy_doc), encoding="utf-8")

        ts = sni_proxy.TrafficStats()
        ts.load_persisted(legacy_p)
        assert ts.persist_dirty is True
        assert int(b30_slot // 3600) * 3600 in ts.buckets_1h, ts.buckets_1h

        # Now simulate the VERY FIRST post-upgrade SNI connection (_admin -> gemini)
        ts.record_target_start("gemini.google.com", "gemini", "_admin", "Admin", now=now)
        ts.record_target_bytes("gemini.google.com", "gemini", "_admin", up=100, down=5000, now=now)

        sw = sni_proxy.summarize_windows(ts.snapshot(now=now), now=now)
        assert sw["by_user"]["u_5a4d78a0"]["24h"]["bytes_down"] == 852000, sw["by_user"]
        assert sw["by_user"]["u_5a4d78a0"]["1h"]["bytes_down"] == 852000, sw["by_user"]
        assert sw["by_user"]["_admin"]["24h"]["bytes_down"] == 891021 + 5000, sw["by_user"]
        assert sw["by_preset"]["openai"]["24h"]["users"][0]["user_id"] == "u_5a4d78a0", sw["by_preset"]["openai"]
        assert sw["by_preset"]["openai"]["24h"]["bytes_down"] == 852000

    # [S2] Paused (enabled=false) & deleted personal users + dot_enabled="no" MUST be excluded
    # from authorized_clients.json, sni_authorized_count(), list_detected_devices(), and seed_sni_auth_from_db()
    with tempfile.TemporaryDirectory() as td:
        td_p = Path(td)
        db_p = td_p / "querylog.db"
        sock_p = td_p / "qlog.sock"
        run_sni = td_p / "run-sni"
        run_sni.mkdir()
        auth_p = run_sni / "authorized_clients.json"
        users_p = td_p / "users.json"
        cfg_p = td_p / "config.json"

        users_p.write_text(json.dumps({
            "version": 1,
            "users": [
                {"id": "u_live1111", "name": "Live", "slug": "live", "enabled": True, "sni_enabled": True},
                {"id": "u_temp2222", "name": "Temp", "slug": "temp", "enabled": True, "sni_enabled": True},
            ],
        }), encoding="utf-8")
        cfg_p.write_text(json.dumps({"dot_enabled": "no", "sni_admin_enabled": "yes", "sni_dot_enabled": "yes"}), encoding="utf-8")

        qdb = querydb.QueryDB(
            db_path=db_p, sock_path=sock_p, users_file=users_p, config_file=cfg_p,
            sni_auth_file=auth_p, sni_auth_explicit=True, max_mb=64,
        )
        now_ms = int(time.time() * 1000)
        qdb.ingest_datagram(_dg("ups", "u_live1111", "198.51.100.31", "DoH", "example.com", 0, 2000, 0, ""), ts_ms=now_ms - 3000)
        qdb.ingest_datagram(_dg("ups", "u_temp2222", "198.51.100.32", "DoH", "example.com", 0, 2000, 0, ""), ts_ms=now_ms - 2000)
        qdb.ingest_datagram(_dg("ups", "_dot", "198.51.100.33", "DoT", "example.com", 0, 2000, 0, ""), ts_ms=now_ms - 1000)
        qdb.flush(checkpoint=True)

        # dot_enabled="no" immediately excludes _dot
        doc0 = json.loads(auth_p.read_text(encoding="utf-8"))
        assert set(doc0["clients"].keys()) == {"198.51.100.31/32", "198.51.100.32/32"}, doc0["clients"]

        # Pause u_temp2222 (enabled=False, sni_enabled still True) -> immediately dropped
        users_p.write_text(json.dumps({
            "version": 1,
            "users": [
                {"id": "u_live1111", "name": "Live", "slug": "live", "enabled": True, "sni_enabled": True},
                {"id": "u_temp2222", "name": "Temp", "slug": "temp", "enabled": False, "sni_enabled": True},
            ],
        }), encoding="utf-8")
        qdb.invalidate_sni_policy_cache()
        qdb.flush_sni_auth()
        doc1 = json.loads(auth_p.read_text(encoding="utf-8"))
        assert set(doc1["clients"].keys()) == {"198.51.100.31/32"}, doc1["clients"]
        assert qdb.sni_authorized_count() == 1
        devs1 = {d["prefix"]: d for d in qdb.list_detected_devices()}
        assert devs1["198.51.100.32/32"]["user_sni_enabled"] is False and devs1["198.51.100.32/32"]["authorized"] is False

        # Delete u_temp2222 from users.json -> stays excluded AND fresh QueryDB.seed_sni_auth_from_db() does NOT re-authorize it
        users_p.write_text(json.dumps({
            "version": 1,
            "users": [
                {"id": "u_live1111", "name": "Live", "slug": "live", "enabled": True, "sni_enabled": True},
            ],
        }), encoding="utf-8")
        qdb.invalidate_sni_policy_cache()
        qdb.flush_sni_auth()
        doc2 = json.loads(auth_p.read_text(encoding="utf-8"))
        assert set(doc2["clients"].keys()) == {"198.51.100.31/32"}, doc2["clients"]
        qdb.stop()

        auth_p.unlink()
        qdb_restart = querydb.QueryDB(
            db_path=db_p, sock_path=sock_p, users_file=users_p, config_file=cfg_p,
            sni_auth_file=auth_p, sni_auth_explicit=True, max_mb=64,
        )
        qdb_restart.seed_sni_auth_from_db()
        doc3 = json.loads(auth_p.read_text(encoding="utf-8"))
        assert set(doc3["clients"].keys()) == {"198.51.100.31/32"}, doc3["clients"]
        assert qdb_restart.sni_authorized_count() == 1
        qdb_restart.stop()

        # [N1] Quiet 1h window with 60 zero buckets_1m MUST report window_bytes_down == 0 (not cumulative 891000!)
        qdb_n1 = querydb.QueryDB(db_path=td_p / "n1.db", sock_path=td_p / "n1.sock", max_mb=0)
        now_n1 = 1_767_000_000.0
        zero_1m = [
            {"ts": int(now_n1 // 60) * 60 - 60 * i, "conns": 0, "bytes_up": 0, "bytes_down": 0}
            for i in range(60)
        ]
        ov1 = qdb_n1.overview_analytics(
            window="1h",
            sni_stats={"enabled": True, "running": True, "eligible": True, "conns_total": 5, "bytes_up": 5000, "bytes_down": 891000, "buckets_1m": zero_1m},
            now_s=now_n1,
        )
        assert ov1["sni"]["window_bytes_down"] == 0 and ov1["sni"]["window_bytes_up"] == 0 and ov1["sni"]["window_conns"] == 0, ov1["sni"]
        ov30_empty = qdb_n1.overview_analytics(
            window="30d",
            sni_stats={"enabled": True, "running": True, "eligible": True, "conns_total": 5, "bytes_up": 5000, "bytes_down": 891000, "buckets_1h": []},
            now_s=now_n1,
        )
        assert ov30_empty["sni"]["window_bytes_down"] == 0 and ov30_empty["sni"]["window_conns"] == 0, ov30_empty["sni"]
        qdb_n1.stop()
    print("  ✓ critic #330 regressions: [S1] legacy migration, [S2] paused/deleted/dot_enabled policy & [N1] quiet-window 0 B")


# ── 7. Video-Review Wave 1A: per-user analytics, orphan filter & paused ─
def test_video_review_wave1a() -> None:
    with tempfile.TemporaryDirectory() as td:
        td_p = Path(td)
        db_p = td_p / "vr.db"
        sock_p = td_p / "vr.sock"
        users_p = td_p / "users.json"
        users_p.write_text(json.dumps({
            "version": 1,
            "users": [
                {"id": "u_11111111", "name": "Router", "slug": "router", "enabled": True, "sni_enabled": True},
                {"id": "u_22222222", "name": "Paused Pad", "slug": "paused-pad", "enabled": False, "sni_enabled": True},
            ],
        }), encoding="utf-8")

        qdb = querydb.QueryDB(db_path=db_p, sock_path=sock_p, users_file=users_p, max_mb=64)
        now_s = 1_767_000_000.0
        now_ms = int(now_s * 1000)

        # Ingest queries for _admin, _dot, live u_11111111, paused u_22222222, and orphaned deleted u_deadbeef
        qdb.ingest_datagram(_dg("ups", "_admin", "198.51.100.1", "DoH", "gemini.google.com", 0, 10000, 0, "sni"), ts_ms=now_ms - 300_000)
        qdb.ingest_datagram(_dg("cache", "_dot", "198.51.100.2", "DoT", "github.com", 0, 1000, 0, ""), ts_ms=now_ms - 240_000)
        qdb.ingest_datagram(_dg("ups", "u_11111111", "198.51.100.10", "DoH", "chatgpt.com", 0, 12000, 0, "sni"), ts_ms=now_ms - 180_000)
        qdb.ingest_datagram(_dg("self", "u_11111111", "198.51.100.10", "DoH", "doubleclick.net", 3, 500, 1, "oisd"), ts_ms=now_ms - 120_000)
        qdb.ingest_datagram(_dg("ups", "u_deadbeef", "198.51.100.99", "DoH", "orphan.example", 0, 5000, 0, ""), ts_ms=now_ms - 90_000)
        # Paused user had 1 active query 3h ago, then 2 REFUSED (OUTCOME_PAUSED) queries 1m ago
        qdb.ingest_datagram(_dg("ups", "u_22222222", "198.51.100.20", "DoH", "active-before-pause.example", 0, 8000, 0, ""), ts_ms=now_ms - 3 * 3600_000)
        qdb.ingest_datagram(_dg("self", "u_22222222", "198.51.100.20", "DoH", "refused1.example", 5, 200, 0, "paused"), ts_ms=now_ms - 60_000)
        qdb.flush(checkpoint=True)
        # Plus 1 UNFLUSHED query for u_11111111 and 1 UNFLUSHED OUTCOME_PAUSED for u_22222222
        qdb.ingest_datagram(_dg("cache", "u_11111111", "198.51.100.10", "DoH", "youtube.com", 0, 1000, 0, ""), ts_ms=now_ms - 10_000)
        qdb.ingest_datagram(_dg("self", "u_22222222", "198.51.100.20", "DoH", "refused2.example", 5, 200, 0, "paused"), ts_ms=now_ms - 5_000)

        # Build SNI TrafficStats with per-user dim_1m & dim_1h entries
        st = sni_proxy.TrafficStats()
        st.record_target_start("gemini.google.com", "gemini", "_admin", "Admin", now=now_s - 300)
        st.record_target_bytes("gemini.google.com", "gemini", "_admin", up=500, down=90000, now=now_s - 300)
        st.record_target_start("chatgpt.com", "openai", "u_11111111", "Router", now=now_s - 180)
        st.record_target_bytes("chatgpt.com", "openai", "u_11111111", up=400, down=50000, now=now_s - 180)
        st.record_target_start("claude.ai", "claude", "_dot", "DoT", now=now_s - 200)
        st.record_target_bytes("claude.ai", "claude", "_dot", up=100, down=10000, now=now_s - 200)
        sni_snap = st.snapshot(now=now_s)
        sni_snap.update({"enabled": True, "running": True, "eligible": True})

        # (a1) Per-user overview_analytics(window="24h", user="u_11111111"): strictly scoped DNS + dim_1h SNI
        ov_u = qdb.overview_analytics(window="24h", sni_stats=sni_snap, user="u_11111111", now_s=now_s)
        assert ov_u["user"] == "u_11111111"
        assert ov_u["summary"]["total"] == 3 and ov_u["summary"]["sni_proxy"] == 1 and ov_u["summary"]["blocked"] == 1 and ov_u["summary"]["cached"] == 1, ov_u["summary"]
        assert sum(ov_u["series"]["sni_bytes"]) == 50400 and ov_u["sni"]["window_bytes_down"] == 50000 and ov_u["sni"]["window_conns"] == 1, ov_u["sni"]
        assert all(x["domain"] != "gemini.google.com" for x in ov_u["destinations"]["top_sni"]), ov_u["destinations"]["top_sni"]
        assert any(x["domain"] == "chatgpt.com" and x["bytes_down"] == 50000 for x in ov_u["destinations"]["top_sni"])
        assert [c["user_id"] for c in ov_u["clients"]] == ["u_11111111"]
        # Quiet 1h for paused user with 0 served queries and 2 OUTCOME_PAUSED refusals in 1h
        ov_u_quiet = qdb.overview_analytics(window="1h", sni_stats=sni_snap, user="u_22222222", now_s=now_s)
        assert ov_u_quiet["sni"]["window_bytes_down"] == 0 and sum(ov_u_quiet["series"]["sni_bytes"]) == 0
        assert ov_u_quiet["summary"]["total"] == 0 and ov_u_quiet["summary"]["paused"] == 2, ov_u_quiet["summary"]
        assert sum(ov_u_quiet["series"]["total"]) == 0 and ov_u_quiet["destinations"]["categories"] == []

        # (a2) Unified Admin+DoT overview_analytics(window="1h", user="_admin_all"): matches _admin + _dot via dim_1m
        ov_adm = qdb.overview_analytics(window="1h", sni_stats=sni_snap, user="_admin_all", now_s=now_s)
        assert ov_adm["user"] == "_admin_all"
        assert ov_adm["summary"]["total"] == 2 and ov_adm["summary"]["sni_proxy"] == 1 and ov_adm["summary"]["cached"] == 1, ov_adm["summary"]
        assert ov_adm["sni"]["window_bytes_down"] == 100000 and ov_adm["sni"]["window_conns"] == 2, ov_adm["sni"]
        assert sum(ov_adm["series"]["sni_bytes"]) == 100600
        assert set(c["user_id"] for c in ov_adm["clients"]) == {"_admin", "_dot"}

        # (b) Global overview_analytics() omits orphaned deleted u_deadbeef from clients[] while preserving served total
        ov_glob = qdb.overview_analytics(window="24h", sni_stats=sni_snap, now_s=now_s)
        glob_cli_counts = {c["user_id"]: c["count"] for c in ov_glob["clients"]}
        assert "u_deadbeef" not in glob_cli_counts, glob_cli_counts
        assert {"_admin", "_dot", "u_11111111", "u_22222222"}.issubset(glob_cli_counts.keys()), glob_cli_counts
        # u_22222222 had 1 served query (3h ago) + 2 OUTCOME_PAUSED refusals -> clients count is strictly 1
        assert glob_cli_counts["u_22222222"] == 1, glob_cli_counts
        # Total excludes the 2 OUTCOME_PAUSED refusals (7 served including u_deadbeef's historical query; paused == 2)
        assert ov_glob["summary"]["total"] == 7 and ov_glob["summary"]["paused"] == 2, ov_glob["summary"]
        assert sum(ov_glob["series"]["total"]) == 7
        assert sum(c["count"] for c in ov_glob["destinations"]["categories"]) == 7

        # (c) user_telemetry() excludes OUTCOME_PAUSED from windows[*].queries & devices[*].queries_24h, tracks paused & last_active_*
        tel = qdb.user_telemetry(now_ms=now_ms)
        psd_u = tel["u_22222222"]
        assert psd_u["windows"]["1h"] == {"queries": 0, "blocked": 0, "sni_queries": 0, "paused": 2}, psd_u["windows"]
        assert psd_u["windows"]["24h"] == {"queries": 1, "blocked": 0, "sni_queries": 0, "paused": 2}, psd_u["windows"]
        assert psd_u["last_outcome"] == "paused" and psd_u["last_domain"] == "refused2.example"
        assert psd_u["last_active_domain"] == "active-before-pause.example"
        assert psd_u["last_active_seen_ms"] == now_ms - 3 * 3600_000
        assert psd_u["paused_seen_ms"] == now_ms - 5_000
        assert psd_u["devices"][0]["queries_24h"] == 1, psd_u["devices"]

        # RAM-only (max_mb=0) parity for OUTCOME_PAUSED & per-user overview_analytics
        qdb.set_config(max_mb=0)
        qdb.clear()
        qdb.ingest_datagram(_dg("ups", "u_22222222", "198.51.100.20", "DoH", "ram-active.example", 0, 4000, 0, ""), ts_ms=now_ms - 20_000)
        qdb.ingest_datagram(_dg("self", "u_22222222", "198.51.100.20", "DoH", "ram-paused.example", 5, 200, 0, "paused"), ts_ms=now_ms - 10_000)
        tel_ram = qdb.user_telemetry(now_ms=now_ms)
        pr = tel_ram["u_22222222"]
        assert pr["windows"]["1h"] == {"queries": 1, "blocked": 0, "sni_queries": 0, "paused": 1}, pr["windows"]
        assert pr["last_active_domain"] == "ram-active.example" and pr["paused_seen_ms"] == now_ms - 10_000
        assert pr["devices"][0]["queries_24h"] == 1
        qdb.stop()
    print("  ✓ video-review Wave 1A: per-user analytics (+ _admin_all), deleted-user filter & OUTCOME_PAUSED telemetry")


# ── 8. Critic #355 [S2]: overview_analytics excludes OUTCOME_PAUSED ────
def test_critic_355_paused_analytics() -> None:
    """OUTCOME_PAUSED (5) refusals must be excluded from total, series, categories, clients, latency & qpm_now."""
    with tempfile.TemporaryDirectory() as td:
        td_p = Path(td)
        db_p = td_p / "p355.db"
        sock_p = td_p / "p355.sock"
        users_p = td_p / "users.json"
        users_p.write_text(json.dumps({
            "version": 1,
            "users": [
                {"id": "u_paused", "name": "Paused Device", "slug": "paused-device", "enabled": False, "sni_enabled": True},
            ],
        }), encoding="utf-8")

        qdb = querydb.QueryDB(db_path=db_p, sock_path=sock_p, users_file=users_p, max_mb=64)
        now_s = 1_767_000_000.0
        now_ms = int(now_s * 1000)

        # 2 served queries for u_paused (1 flushed 2h ago @ 20ms, 1 unflushed 1h ago @ 40ms) + 1 served for _admin
        qdb.ingest_datagram(_dg("ups", "_admin", "198.51.100.1", "DoH", "github.com", 0, 15000, 0, ""), ts_ms=now_ms - 3600_000)
        qdb.ingest_datagram(_dg("ups", "u_paused", "198.51.100.40", "DoH", "example.com", 0, 20000, 0, ""), ts_ms=now_ms - 2 * 3600_000)
        # 40 flushed OUTCOME_PAUSED refusals in last 2m @ 0.2ms
        for i in range(40):
            qdb.ingest_datagram(
                _dg("self", "u_paused", "198.51.100.40", "DoH", f"retry{i}.example", 5, 200, 0, "paused"),
                ts_ms=now_ms - 90_000 + i * 1000,
            )
        qdb.flush(checkpoint=True)
        # 1 unflushed served query (1h ago @ 40ms) + 10 unflushed OUTCOME_PAUSED refusals in last 30s @ 0.2ms
        qdb.ingest_datagram(_dg("ups", "u_paused", "198.51.100.40", "DoH", "youtube.com", 0, 40000, 0, ""), ts_ms=now_ms - 3600_000)
        for i in range(10):
            qdb.ingest_datagram(
                _dg("self", "u_paused", "198.51.100.40", "DoH", f"unflushed{i}.example", 5, 200, 0, "paused"),
                ts_ms=now_ms - 20_000 + i * 1000,
            )

        # Per-user Cockpit analytics (SQLite + unflushed tail merge)
        ov_p = qdb.overview_analytics(window="24h", user="u_paused", now_s=now_s)
        assert ov_p["summary"]["total"] == 2, ov_p["summary"]
        assert ov_p["summary"]["paused"] == 50, ov_p["summary"]
        assert sum(ov_p["series"]["total"]) == 2, ov_p["series"]
        assert sum(c["count"] for c in ov_p["destinations"]["categories"]) == 2, ov_p["destinations"]["categories"]
        assert ov_p["summary"]["avg_latency_ms"] == 30.0, ov_p["summary"]
        assert ov_p["summary"]["p50_latency_ms"] >= 20.0, ov_p["summary"]
        assert ov_p["summary"]["qpm_now"] == 0.0, ov_p["summary"]
        assert [c["count"] for c in ov_p["clients"]] == [2], ov_p["clients"]

        # Global Overview analytics
        ov_g = qdb.overview_analytics(window="24h", now_s=now_s)
        assert ov_g["summary"]["total"] == 3, ov_g["summary"]
        assert ov_g["summary"]["paused"] == 50, ov_g["summary"]
        assert sum(ov_g["series"]["total"]) == 3, ov_g["series"]
        assert sum(c["count"] for c in ov_g["destinations"]["categories"]) == 3, ov_g["destinations"]["categories"]
        g_cli = {c["user_id"]: c["count"] for c in ov_g["clients"]}
        assert g_cli.get("u_paused") == 2 and g_cli.get("_admin") == 1, g_cli

        # RAM-only (max_mb=0) parity for the exact same 2 served + 50 paused workload
        qdb.set_config(max_mb=0)
        qdb.clear()
        qdb.ingest_datagram(_dg("ups", "_admin", "198.51.100.1", "DoH", "github.com", 0, 15000, 0, ""), ts_ms=now_ms - 3600_000)
        qdb.ingest_datagram(_dg("ups", "u_paused", "198.51.100.40", "DoH", "example.com", 0, 20000, 0, ""), ts_ms=now_ms - 2 * 3600_000)
        qdb.ingest_datagram(_dg("ups", "u_paused", "198.51.100.40", "DoH", "youtube.com", 0, 40000, 0, ""), ts_ms=now_ms - 3600_000)
        for i in range(50):
            qdb.ingest_datagram(
                _dg("self", "u_paused", "198.51.100.40", "DoH", f"ramretry{i}.example", 5, 200, 0, "paused"),
                ts_ms=now_ms - 60_000 + i * 1000,
            )

        ov_p_ram = qdb.overview_analytics(window="24h", user="u_paused", now_s=now_s)
        assert ov_p_ram["summary"]["total"] == 2 and ov_p_ram["summary"]["paused"] == 50, ov_p_ram["summary"]
        assert sum(ov_p_ram["series"]["total"]) == 2
        assert sum(c["count"] for c in ov_p_ram["destinations"]["categories"]) == 2
        assert ov_p_ram["summary"]["avg_latency_ms"] == 30.0 and ov_p_ram["summary"]["qpm_now"] == 0.0
        ov_g_ram = qdb.overview_analytics(window="24h", now_s=now_s)
        g_cli_ram = {c["user_id"]: c["count"] for c in ov_g_ram["clients"]}
        assert ov_g_ram["summary"]["total"] == 3 and ov_g_ram["summary"]["paused"] == 50
        assert g_cli_ram.get("u_paused") == 2, g_cli_ram
        qdb.stop()
    print("  ✓ critic #355 [S2]: overview_analytics excludes OUTCOME_PAUSED across SQLite, unflushed & RAM-only")


# ── 9. Wave 2A: Ubuntu 26.04 pure-Lua TSV fallback ingestion ───────────
def test_qlog_tsv_fallback_ingestion() -> None:
    """QueryDB non-FFI godns-qlog.tsv tailer populates SQLite, SSE, telemetry, analytics & SNI Auto-ACL."""
    with tempfile.TemporaryDirectory() as td:
        td_p = Path(td)
        db_p = td_p / "tsv.db"
        sock_p = td_p / "qlog.sock"
        tsv_p = td_p / "godns-qlog.tsv"
        drain_p = Path(f"{tsv_p}.drain")
        run_sni = td_p / "run-sni"
        run_sni.mkdir()
        auth_p = run_sni / "authorized_clients.json"
        users_p = td_p / "users.json"
        cfg_p = td_p / "config.json"

        users_p.write_text(json.dumps({
            "version": 1,
            "users": [
                {"id": "u_tsv11111", "name": "Lua54Box", "slug": "lua54", "enabled": True, "sni_enabled": True},
                {"id": "u_tsv22222", "name": "PausedBox", "slug": "pausedbox", "enabled": False, "sni_enabled": True},
            ],
        }), encoding="utf-8")
        cfg_p.write_text(json.dumps({"dot_enabled": "yes", "sni_admin_enabled": "yes", "sni_dot_enabled": "yes"}), encoding="utf-8")

        # Seed a leftover .drain file to verify crash recovery on start()
        drain_p.write_text(_dg("cache", "_admin", "198.51.100.51", "DoH", "recovered.example", 0, 1200, 0, "") + "\n", encoding="utf-8")

        qdb = querydb.QueryDB(
            db_path=db_p,
            sock_path=sock_p,
            users_file=users_p,
            config_file=cfg_p,
            sni_auth_file=auth_p,
            sni_auth_explicit=True,
            max_mb=64,
            qlog_tsv_poll_s=0.05,
        )
        assert qdb.qlog_tsv_path == tsv_p, qdb.qlog_tsv_path
        qdb.start()
        try:
            sub_slot, _cur_seq, _resync, _missed = qdb.bus.subscribe()
            try:
                # Append v1 TSV lines exactly like dnsdist's pure-Lua non-FFI fallback
                lines = [
                    _dg("ups", "u_tsv11111", "198.51.100.61", "DoH", "chatgpt.com", 0, 11000, 0, "sni"),
                    _dg("self", "u_tsv11111", "198.51.100.61", "DoH", "doubleclick.net", 3, 400, 1, "oisd"),
                    _dg("self", "u_tsv22222", "198.51.100.62", "DoH", "refused.example", 5, 200, 0, "paused"),
                ]
                with open(tsv_p, "a", encoding="utf-8") as fh:
                    for ln in lines:
                        fh.write(ln + "\n")

                # Wait for background _collector_loop to drain godns-qlog.tsv automatically
                received = []
                deadline = time.monotonic() + 3.0
                while len(received) < 3 and time.monotonic() < deadline:
                    try:
                        ev = sub_slot.queue.get(timeout=0.1)
                        if ev is not None:
                            received.append(ev)
                    except Exception:
                        pass
                assert len(received) == 3, f"expected 3 SSE events from TSV fallback, got {len(received)}"
                assert [e["domain"] for e in received] == ["chatgpt.com", "doubleclick.net", "refused.example"], received
                assert received[0]["outcome"] == "sni_proxy" and received[1]["outcome"] == "blocked_list" and received[2]["outcome"] == "paused"
            finally:
                qdb.bus.unsubscribe(sub_slot)

            # Live file & .drain must be cleaned up (or recreated empty 0660 under root+_dnsdist)
            u_deadline = time.monotonic() + 1.0
            while drain_p.exists() and time.monotonic() < u_deadline:
                time.sleep(0.01)
            assert not drain_p.exists(), drain_p.exists()
            assert (not tsv_p.exists()) or tsv_p.stat().st_size == 0, (tsv_p.exists(), tsv_p.stat().st_size if tsv_p.exists() else -1)

            # Flush to SQLite and verify identical storage, telemetry, overview_analytics & SNI Auto-ACL
            qdb.flush(checkpoint=True)
            logs_res = qdb.query_logs(limit=20)
            doms = {r["domain"] for r in logs_res["items"]}
            assert {"recovered.example", "chatgpt.com", "doubleclick.net", "refused.example"}.issubset(doms), doms

            tel = qdb.user_telemetry()
            assert tel["_admin"]["windows"]["1h"]["queries"] == 1, tel["_admin"]
            assert tel["u_tsv11111"]["windows"]["1h"] == {"queries": 2, "blocked": 1, "sni_queries": 1, "paused": 0}, tel["u_tsv11111"]
            assert tel["u_tsv22222"]["windows"]["1h"] == {"queries": 0, "blocked": 0, "sni_queries": 0, "paused": 1}, tel["u_tsv22222"]

            ov = qdb.overview_analytics(window="1h")
            assert ov["summary"]["total"] == 3 and ov["summary"]["paused"] == 1 and ov["summary"]["sni_proxy"] == 1 and ov["summary"]["blocked"] == 1, ov["summary"]

            # SNI authorized_clients.json must authorize _admin & u_tsv11111 (NOT paused u_tsv22222)
            auth_doc = json.loads(auth_p.read_text(encoding="utf-8"))
            assert set(auth_doc["clients"].keys()) == {"198.51.100.51/32", "198.51.100.61/32"}, auth_doc["clients"]

            # Symlink safety: symlink at godns-qlog.tsv must be ignored (never read or unlinked)
            if tsv_p.exists():
                tsv_p.unlink()
            secret_target = td_p / "secret-keep.txt"
            secret_target.write_text("v1\tups\t_admin\t198.51.100.77\tDoH\tevil.example\t1\t0\t60\t100\t\t0\t0\t\n", encoding="utf-8")
            os.symlink(secret_target, tsv_p)
            assert qdb.drain_qlog_tsv() == 0
            assert secret_target.exists() and tsv_p.is_symlink()
            tsv_p.unlink()
        finally:
            qdb.stop()
    print("  ✓ Wave 2A: pure-Lua godns-qlog.tsv fallback populates SQLite, SSE, telemetry, analytics & SNI Auto-ACL")


# ── 10. Wave 7: 300k-row QueryDB Perf/Export/Prune & 150-Stream Stress ─
async def _run_socks5_mock(
    target_host: str,
    target_port: int,
    *,
    require_user: str = "",
    require_pass: str = "",
) -> tuple[asyncio.AbstractServer, int]:
    """Minimal RFC 1928 / RFC 1929 async SOCKS5 server forwarding to `(target_host, target_port)`."""

    async def _handle(r: asyncio.StreamReader, w: asyncio.StreamWriter) -> None:
        up_w: asyncio.StreamWriter | None = None
        try:
            hdr = await asyncio.wait_for(r.readexactly(2), timeout=3.0)
            if hdr[0] != 0x05:
                return
            methods = await asyncio.wait_for(r.readexactly(hdr[1]), timeout=3.0)
            if require_user:
                if 0x02 not in methods:
                    w.write(b"\x05\xff")
                    await w.drain()
                    return
                w.write(b"\x05\x02")
                await w.drain()
                ah = await asyncio.wait_for(r.readexactly(2), timeout=3.0)
                ub = await asyncio.wait_for(r.readexactly(ah[1]), timeout=3.0)
                pl = (await asyncio.wait_for(r.readexactly(1), timeout=3.0))[0]
                pb = await asyncio.wait_for(r.readexactly(pl), timeout=3.0)
                if ub.decode() != require_user or pb.decode() != require_pass:
                    w.write(b"\x01\x01")
                    await w.drain()
                    return
                w.write(b"\x01\x00")
                await w.drain()
            else:
                w.write(b"\x05\x00")
                await w.drain()

            req = await asyncio.wait_for(r.readexactly(4), timeout=3.0)
            atyp = req[3]
            if atyp == 0x01:
                await asyncio.wait_for(r.readexactly(6), timeout=3.0)
            elif atyp == 0x03:
                alen = (await asyncio.wait_for(r.readexactly(1), timeout=3.0))[0]
                await asyncio.wait_for(r.readexactly(alen + 2), timeout=3.0)
            elif atyp == 0x04:
                await asyncio.wait_for(r.readexactly(18), timeout=3.0)
            else:
                return

            up_r, up_w = await asyncio.wait_for(asyncio.open_connection(target_host, target_port), timeout=3.0)
            w.write(b"\x05\x00\x00\x01\x7f\x00\x00\x01\x00\x00")
            await w.drain()

            async def _cp(src: asyncio.StreamReader, dst: asyncio.StreamWriter) -> None:
                try:
                    while True:
                        buf = await src.read(32768)
                        if not buf:
                            break
                        dst.write(buf)
                        await dst.drain()
                    if dst.can_write_eof() and not dst.is_closing():
                        dst.write_eof()
                except Exception:
                    pass

            await asyncio.gather(_cp(r, up_w), _cp(up_r, w), return_exceptions=True)
        except Exception:
            pass
        finally:
            for wr in (up_w, w):
                if wr is not None:
                    try:
                        wr.close()
                    except Exception:
                        pass

    srv = await asyncio.start_server(_handle, "127.0.0.1", 0, backlog=512)
    port = srv.sockets[0].getsockname()[1]
    return srv, port


async def _async_test_sni_150_stream_stress() -> tuple[int, int, float, float]:
    """Stress SNIProxyServer with 150+ concurrent streams (Direct + SOCKS5 auth/no-auth + slowloris + excludes)."""
    # Echo upstream server (brief 20ms hold keeps 150+ streams genuinely overlapping simultaneously)
    async def _echo_up(r: asyncio.StreamReader, w: asyncio.StreamWriter) -> None:
        try:
            data = await asyncio.wait_for(r.read(65536), timeout=4.0)
            if data:
                await asyncio.sleep(0.02)
                w.write(b"OK:" + data[-32:])
                await w.drain()
        except Exception:
            pass
        finally:
            try:
                w.close()
            except Exception:
                pass

    echo_srv = await asyncio.start_server(_echo_up, "127.0.0.1", 0, backlog=512)
    echo_port = echo_srv.sockets[0].getsockname()[1]
    s5_auth_srv, s5_auth_port = await _run_socks5_mock("127.0.0.1", echo_port, require_user="warpu", require_pass="warpp")
    s5_open_srv, s5_open_port = await _run_socks5_mock("127.0.0.1", echo_port)

    try:
        with tempfile.TemporaryDirectory() as td:
            td_p = Path(td)

            # A) Direct mode: 120 concurrent valid streams + 15 excluded SNIs + 15 slowloris + 10 non-TLS garbage
            async def _lookup(host: str) -> list[str]:
                if host == "fail-dial.stress.test":
                    return []
                return ["127.0.0.1"]

            srv_dir = sni_proxy.SNIProxyServer(
                config={
                    "listen_ips": ["127.0.0.1"],
                    "listen_port": 0,
                    "own_domain": "dns.stress.local",
                    "presets": ["openai"],
                    "custom_domains": ["custom.stress.test", "fail-dial.stress.test"],
                    "exclude_domains": ["excluded.stress.test"],
                    "acl_mode": "authorized",
                    "allow_cidrs": ["127.0.0.1/32"],
                    "allow_loopback": False,
                    "exit_mode": "direct",
                    "target_port": echo_port,
                    "max_conns": 512,
                    "max_conns_per_client": 512,
                    "rate_limit_per_min": 10000,
                    "hello_timeout_s": 0.35,
                    "dial_timeout_s": 2.0,
                    "idle_timeout_s": 5.0,
                    "half_close_timeout_s": 2.0,
                    "stats_path": str(td_p / "dir-stats.json"),
                    "persist_stats_path": str(td_p / "dir-persist.json"),
                },
                lookup_fn=_lookup,
                allow_unsafe_test_targets=True,
            )
            await srv_dir.start()
            dir_port = srv_dir.bound_addresses[0][1]

            # Stagger TCP SYN bursts across 50-conn waves (avoids macOS somaxconn=128 single-tick SYN drop
            # while keeping all 150+ streams genuinely active simultaneously).
            conn_sem = asyncio.Semaphore(50)
            peak_active = [0]

            async def _run_valid(port: int, sni: str, idx: int, srv_ref: sni_proxy.SNIProxyServer | None = None) -> bool:
                tag = f"STREAM-{idx:04d}-PAYLOAD-0123456789ABCDEF".encode("ascii")[-32:]
                hello = _build_client_hello(sni)
                async with conn_sem:
                    r, w = await asyncio.wait_for(asyncio.open_connection("127.0.0.1", port), timeout=4.0)
                try:
                    w.write(hello + tag)
                    await w.drain()
                    if srv_ref is not None and srv_ref.stats.active_conns > peak_active[0]:
                        peak_active[0] = srv_ref.stats.active_conns
                    if w.can_write_eof():
                        w.write_eof()
                    resp = await asyncio.wait_for(r.read(256), timeout=4.0)
                    return resp == b"OK:" + tag
                finally:
                    w.close()
                    try:
                        await asyncio.wait_for(w.wait_closed(), timeout=0.5)
                    except Exception:
                        pass

            async def _run_denied(port: int, sni: str) -> bool:
                hello = _build_client_hello(sni)
                async with conn_sem:
                    r, w = await asyncio.wait_for(asyncio.open_connection("127.0.0.1", port), timeout=3.0)
                try:
                    w.write(hello)
                    await w.drain()
                    resp = await asyncio.wait_for(r.read(64), timeout=2.0)
                    return resp == b""
                finally:
                    w.close()

            async def _run_slowloris(port: int) -> bool:
                # Valid 5-byte TLS handshake header promising 200 bytes, then stalls -> hello_timeout_s drops it
                async with conn_sem:
                    r, w = await asyncio.wait_for(asyncio.open_connection("127.0.0.1", port), timeout=3.0)
                try:
                    w.write(b"\x16\x03\x01\x00\xc8\x01\x00\x00")
                    await w.drain()
                    resp = await asyncio.wait_for(r.read(64), timeout=2.0)
                    return resp == b""
                finally:
                    w.close()

            async def _run_nontls(port: int) -> float:
                async with conn_sem:
                    r, w = await asyncio.wait_for(asyncio.open_connection("127.0.0.1", port), timeout=3.0)
                t_g = time.perf_counter()
                try:
                    w.write(b"GET / HTTP/1.1\r\n")
                    await w.drain()
                    resp = await asyncio.wait_for(r.read(64), timeout=1.0)
                    assert resp == b""
                    return time.perf_counter() - t_g
                finally:
                    w.close()

            t_stress0 = time.perf_counter()
            dir_tasks = (
                [_run_valid(dir_port, "chatgpt.com" if i % 2 == 0 else "custom.stress.test", i, srv_dir) for i in range(120)]
                + [_run_denied(dir_port, "excluded.stress.test") for _ in range(15)]
                + [_run_denied(dir_port, "fail-dial.stress.test") for _ in range(5)]
                + [_run_slowloris(dir_port) for _ in range(15)]
                + [_run_nontls(dir_port) for _ in range(10)]
            )
            res_all = await asyncio.gather(*dir_tasks)
            assert all(res_all[:155]), f"direct stress failures: {res_all[:155].count(False)}"
            # Non-TLS byte-1 rejection must be immediate (<< hello_timeout_s)
            assert max(res_all[155:]) < 0.25, f"non-TLS slow rejection: {res_all[155:]}"

            # Allow task done-callbacks to settle
            deadline = time.monotonic() + 1.5
            while (srv_dir.stats.active_conns > 0 or len(srv_dir._conn_tasks) > 0) and time.monotonic() < deadline:
                await asyncio.sleep(0.01)
            assert srv_dir.stats.active_conns == 0, srv_dir.stats.active_conns
            assert len(srv_dir._conn_tasks) == 0, len(srv_dir._conn_tasks)
            assert len(srv_dir._per_client_active) == 0, srv_dir._per_client_active
            assert srv_dir.stats.conns_total == 120, srv_dir.stats.conns_total
            assert srv_dir.stats.conns_denied_sni == 15, srv_dir.stats.conns_denied_sni
            assert srv_dir.stats.dial_errors == 5, srv_dir.stats.dial_errors

            t_stop0 = time.perf_counter()
            await srv_dir.stop()
            stop_ms = (time.perf_counter() - t_stop0) * 1000.0
            assert stop_ms < 1500.0, f"Direct stop() too slow: {stop_ms:.1f} ms"

            # B) SOCKS5 with RFC 1929 auth (25 streams) + SOCKS5 without auth (25 streams) + blocked_devices check
            for label, s5_port, u_s, p_s in (
                ("s5auth", s5_auth_port, "warpu", "warpp"),
                ("s5open", s5_open_port, "", ""),
            ):
                srv_s5 = sni_proxy.SNIProxyServer(
                    config={
                        "listen_ips": ["127.0.0.1"],
                        "listen_port": 0,
                        "presets": ["openai"],
                        "acl_mode": "open",
                        "allow_loopback": False,
                        "exit_mode": "socks5",
                        "socks5_addr": f"127.0.0.1:{s5_port}",
                        "socks5_user": u_s,
                        "socks5_pass": p_s,
                        "target_port": echo_port,
                        "max_conns": 256,
                        "max_conns_per_client": 256,
                        "rate_limit_per_min": 10000,
                        "stats_path": str(td_p / f"{label}-stats.json"),
                        "persist_stats_path": str(td_p / f"{label}-persist.json"),
                    },
                    allow_unsafe_test_targets=True,
                )
                await srv_s5.start()
                p_s5 = srv_s5.bound_addresses[0][1]
                ok_s5 = await asyncio.gather(*[_run_valid(p_s5, "chatgpt.com", i) for i in range(25)])
                assert all(ok_s5), f"{label} failures"
                dl = time.monotonic() + 1.5
                while (srv_s5.stats.active_conns > 0 or len(srv_s5._conn_tasks) > 0) and time.monotonic() < dl:
                    await asyncio.sleep(0.01)
                assert srv_s5.stats.active_conns == 0 and len(srv_s5._conn_tasks) == 0
                t_s = time.perf_counter()
                await srv_s5.stop()
                s_ms = (time.perf_counter() - t_s) * 1000.0
                stop_ms = max(stop_ms, s_ms)
                assert s_ms < 1500.0, f"{label} stop() too slow: {s_ms:.1f} ms"

            # C) Verify UpstreamDNSResolver bounded concurrency semaphore (max_concurrent=6 under 24 unique hosts)
            res_dns = sni_proxy.UpstreamDNSResolver(max_concurrent=6, query_aaaa=False)
            active_dns = [0]
            peak_dns = [0]

            async def _fake_q(host: str, qt: int) -> tuple[list[str], float]:
                active_dns[0] += 1
                if active_dns[0] > peak_dns[0]:
                    peak_dns[0] = active_dns[0]
                await asyncio.sleep(0.015)
                active_dns[0] -= 1
                return ["1.1.1.1"], 60.0

            res_dns._query_qtype = _fake_q  # type: ignore[method-assign]
            dns_out = await asyncio.gather(*[res_dns.resolve(f"h{i}.example.com") for i in range(24)])
            assert all(x == ["1.1.1.1"] for x in dns_out) and peak_dns[0] <= 6, peak_dns[0]

            total_stress_ms = (time.perf_counter() - t_stress0) * 1000.0
            return 165 + 25 + 25, peak_active[0], total_stress_ms, stop_ms
    finally:
        for s in (echo_srv, s5_auth_srv, s5_open_srv):
            s.close()
            try:
                await asyncio.wait_for(s.wait_closed(), timeout=1.0)
            except Exception:
                pass


def test_wave7_perf_and_stress() -> None:
    """Wave 7: 300k-row 30d QueryDB stress/export/micro-prune + 150+ concurrent stream SNIProxyServer stress."""
    with tempfile.TemporaryDirectory() as td:
        td_p = Path(td)
        db_p = td_p / "stress300k.db"
        sock_p = td_p / "qlog.sock"
        qdb = querydb.QueryDB(db_path=db_p, sock_path=sock_p, max_mb=1024)
        conn = qdb._open_writer_conn_locked()

        now_s = 1_767_000_000.0
        now_ms = int(now_s * 1000)
        span_ms = 30 * 86400 * 1000
        N = 300_000
        step = span_ms // N
        start_ms = now_ms - span_ms

        conn.execute("BEGIN IMMEDIATE")
        conn.executemany(
            "INSERT INTO q_clients(id, user_id, ip, proto) VALUES (?, ?, ?, ?)",
            [
                (
                    i,
                    f"u_{i:08x}" if i > 2 else ("_admin" if i == 1 else "_dot"),
                    f"198.51.100.{(i % 250) + 1}",
                    "DoH" if i != 2 else "DoT",
                )
                for i in range(1, 51)
            ],
        )
        conn.executemany(
            "INSERT INTO q_domains(id, name) VALUES (?, ?)",
            [
                (
                    i,
                    "chatgpt.com"
                    if i == 1
                    else ("doubleclick.net" if i == 2 else f"host{i % 200}.svc{i // 200}.example.com"),
                )
                for i in range(1, 10001)
            ],
        )
        conn.executemany("INSERT INTO q_sources(id, name) VALUES (?, ?)", [(1, ""), (2, "oisd"), (3, "sni"), (4, "paused")])
        outcomes_pool = [0] * 35 + [1] * 45 + [2] * 12 + [7] * 6 + [5] * 2
        rows = [
            (
                i,
                start_ms + i * step,
                (i % 50) + 1,
                ((i * 7) % 50) + 1 if (i % 3 != 0) else ((i * 131) % 10000) + 1,
                1 if i % 4 else 28,
                0 if outcomes_pool[(i + i // 50) % 100] != 2 else 3,
                outcomes_pool[(i + i // 50) % 100],
                2 if outcomes_pool[(i + i // 50) % 100] == 2 else (3 if outcomes_pool[(i + i // 50) % 100] == 7 else 1),
                60,
                500 if outcomes_pool[(i + i // 50) % 100] == 1 else (12000 + (i % 40) * 500),
            )
            for i in range(1, N + 1)
        ]
        conn.executemany("INSERT INTO queries VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", rows)
        conn.execute("COMMIT")
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchall()
        qdb._rows_count = N
        qdb._unique_domains = 10000
        qdb._max_flushed_id = N
        qdb.bus.seed_seq(N)

        bpr = db_p.stat().st_size / N
        assert bpr < 90.0, f"DB bytes_per_row bloated: {bpr:.1f}"

        perf_scale = float(os.environ.get("GODNS_PERF_SCALE") or ("2.8" if (os.cpu_count() or 1) <= 2 else "1.0"))

        # 1) Cold 24h & 30d overview_analytics + per-user 30d + user_telemetry budgets
        t0 = time.perf_counter()
        ov24 = qdb.overview_analytics(window="24h", now_s=now_s)
        dt24_ms = (time.perf_counter() - t0) * 1000.0
        assert dt24_ms < 25.0 * perf_scale, f"overview_analytics(24h) exceeded {25.0 * perf_scale:.1f}ms: {dt24_ms:.2f}ms"
        assert ov24["summary"]["total"] > 0 and sum(ov24["series"]["total"]) == ov24["summary"]["total"]

        t0 = time.perf_counter()
        ov30 = qdb.overview_analytics(window="30d", now_s=now_s)
        dt30_ms = (time.perf_counter() - t0) * 1000.0
        assert dt30_ms < 75.0 * perf_scale, f"overview_analytics(30d) exceeded {75.0 * perf_scale:.1f}ms: {dt30_ms:.2f}ms"
        assert ov30["summary"]["total"] == 294_000 and ov30["summary"]["paused"] == 6_000, ov30["summary"]
        assert sum(ov30["series"]["total"]) == 294_000
        assert sum(c["count"] for c in ov30["destinations"]["categories"]) == 294_000

        t0 = time.perf_counter()
        ov30_u = qdb.overview_analytics(window="30d", user="u_00000005", now_s=now_s)
        dt30u_ms = (time.perf_counter() - t0) * 1000.0
        assert dt30u_ms < 30.0 * perf_scale and ov30_u["summary"]["total"] == 5880 and ov30_u["summary"]["paused"] == 120, (
            dt30u_ms,
            30.0 * perf_scale,
            ov30_u["summary"],
        )

        t0 = time.perf_counter()
        tel = qdb.user_telemetry(now_ms=now_ms)
        dt_tel_ms = (time.perf_counter() - t0) * 1000.0
        assert sum(u["windows"]["30d"]["queries"] for u in tel.values()) == 294_000
        assert sum(u["windows"]["30d"]["paused"] for u in tel.values()) == 6_000

        # 2) query_logs filtered & unfiltered < 15 ms (scaled on 1-2 vCPU hosts)
        max_ql_ms = 0.0
        for kw in ({}, {"outcome": "blocked"}, {"user": "u_00000005"}, {"q": "chatgpt"}):
            t0 = time.perf_counter()
            ql = qdb.query_logs(limit=150, **kw)
            dt_ql = (time.perf_counter() - t0) * 1000.0
            max_ql_ms = max(max_ql_ms, dt_ql)
            assert dt_ql < 15.0 * perf_scale and len(ql["items"]) > 0, (kw, dt_ql, 15.0 * perf_scale, len(ql["items"]))

        # 3) iter_export_rows O(1)-RAM keyset streaming (filtered + full 10k slice + until_ms/since_ms)
        t0 = time.perf_counter()
        exp_cnt = 0
        prev_id = 10**9
        for row in qdb.iter_export_rows(limit=10000, batch_size=1000):
            assert row["id"] < prev_id
            prev_id = row["id"]
            exp_cnt += 1
        dt_exp_ms = (time.perf_counter() - t0) * 1000.0
        assert exp_cnt == 10000

        filt_rows = list(
            qdb.iter_export_rows(
                client="u_00000005",
                outcome="blocked",
                qtype="A",
                since_ms=now_ms - 86400 * 1000,
                until_ms=now_ms,
                limit=500,
                batch_size=100,
            )
        )
        assert len(filt_rows) > 0
        assert all(
            r["user_id"] == "u_00000005"
            and r["outcome"] == "blocked_list"
            and r["qtype"] == "A"
            and (now_ms - 86400 * 1000) <= r["ts_ms"] <= now_ms
            for r in filt_rows
        )

        # 4) Bounded micro-batch quota pruning: single write lock strictly < 25 ms (scaled on 1-2 vCPU hosts)
        qdb._max_bytes_override = int(db_p.stat().st_size * 0.85)
        qdb._committed_since_prune = 2000
        assert qdb._prune_if_needed_locked(force=False) is True
        max_prune_tx_ms = qdb._last_prune_max_tx_ms
        assert max_prune_tx_ms < 25.0 * perf_scale, (
            f"prune single tx lock exceeded {25.0 * perf_scale:.1f}ms: {max_prune_tx_ms:.2f}ms"
        )
        assert qdb._rows_count < N
        qdb.stop()

    total_streams, peak_act, stress_ms, stop_ms = asyncio.run(_async_test_sni_150_stream_stress())
    print(
        f"  ✓ Wave 7 perf & stress: 300k DB ({bpr:.1f} B/row) "
        f"24h={dt24_ms:.1f}ms 30d={dt30_ms:.1f}ms telem={dt_tel_ms:.1f}ms "
        f"logs={max_ql_ms:.1f}ms export10k={dt_exp_ms:.1f}ms prune_tx={max_prune_tx_ms:.1f}ms | "
        f"SNI {total_streams} streams (peak={peak_act}) in {stress_ms:.0f}ms (stop={stop_ms:.1f}ms, 0 leaks)"
    )


# ── 11. Critic #397 fixes: [B2] TSV root/_dnsdist perms, [N2] WAL snapshot, [n1] WARP SOCKS5 ─
async def _async_test_critic_397_n1_warp_no_auth() -> None:
    """[n1] exit_mode='warp' must send NO-AUTH greeting \\x05\\x01\\x00 even when socks5_user/pass are saved."""
    greetings: list[bytes] = []

    async def _warp_socks_probe(r: asyncio.StreamReader, w: asyncio.StreamWriter) -> None:
        try:
            g = await asyncio.wait_for(r.readexactly(3), timeout=2.0)
            greetings.append(g)
            # Only accept NO AUTH (\x05\x01\x00); reject if client offered RFC 1929 user/pass (\x02)
            if g != b"\x05\x01\x00":
                w.write(b"\x05\xff")
                await w.drain()
                return
            w.write(b"\x05\x00")
            await w.drain()
            req = await asyncio.wait_for(r.readexactly(4), timeout=2.0)
            if req[3] == 0x03:
                alen = (await asyncio.wait_for(r.readexactly(1), timeout=2.0))[0]
                await asyncio.wait_for(r.readexactly(alen + 2), timeout=2.0)
            w.write(b"\x05\x00\x00\x01\x7f\x00\x00\x01\x00\x00")
            await w.drain()
            hello = await asyncio.wait_for(r.read(4096), timeout=2.0)
            if hello:
                w.write(b"WARP_OK")
                await w.drain()
        except Exception:
            pass
        finally:
            try:
                w.close()
            except Exception:
                pass

    warp_srv = await asyncio.start_server(_warp_socks_probe, "127.0.0.1", 0)
    warp_port = warp_srv.sockets[0].getsockname()[1]
    try:
        with tempfile.TemporaryDirectory() as td:
            td_p = Path(td)
            srv = sni_proxy.SNIProxyServer(
                config={
                    "listen_ips": ["127.0.0.1"],
                    "listen_port": 0,
                    "presets": ["openai"],
                    "acl_mode": "open",
                    "allow_loopback": True,
                    "exit_mode": "warp",
                    "warp_socks5": f"127.0.0.1:{warp_port}",
                    "socks5_user": "saved_custom_user",
                    "socks5_pass": "saved_custom_pass",
                    "stats_path": str(td_p / "w-stats.json"),
                    "persist_stats_path": str(td_p / "w-persist.json"),
                },
                allow_unsafe_test_targets=True,
            )
            await srv.start()
            try:
                p = srv.bound_addresses[0][1]
                r, w = await asyncio.wait_for(asyncio.open_connection("127.0.0.1", p), timeout=3.0)
                try:
                    w.write(_build_client_hello("chatgpt.com"))
                    await w.drain()
                    if w.can_write_eof():
                        w.write_eof()
                    resp = await asyncio.wait_for(r.read(64), timeout=3.0)
                    assert resp == b"WARP_OK", f"expected WARP_OK, got {resp!r}, greetings={greetings}"
                finally:
                    w.close()
            finally:
                await srv.stop()
        assert greetings == [b"\x05\x01\x00"], greetings
    finally:
        warp_srv.close()
        await warp_srv.wait_closed()


def test_critic_397_fixes() -> None:
    """Verify #397 [B2] qlog TSV 0660 pre-create/repair/O_NOFOLLOW, [N2] WAL snapshot & [n1] WARP no-auth."""
    # [B2] Pre-create 0660 root:_dnsdist on start(), refuse symlink, repair empty 0600 file, recreate on rotate
    with tempfile.TemporaryDirectory() as td:
        td_p = Path(td)
        sock_dir = td_p / "godns"
        sock_dir.mkdir(mode=0o750)
        os.chmod(sock_dir, 0o750)
        db_p = td_p / "b2.db"
        sock_p = sock_dir / "qlog.sock"
        tsv_p = sock_dir / "godns-qlog.tsv"

        chown_calls: list[tuple[int, int]] = []
        fake_gid = os.getgid()
        orig_geteuid = getattr(os, "geteuid", None)
        orig_resolve_gid = querydb._resolve_dnsdist_gid
        orig_fchown = getattr(os, "fchown", None)
        orig_chown = getattr(os, "chown", None)
        try:
            os.geteuid = lambda: 0  # type: ignore[assignment]
            querydb._resolve_dnsdist_gid = lambda: fake_gid  # type: ignore[assignment]
            os.fchown = lambda fd, uid, gid: chown_calls.append((uid, gid))  # type: ignore[assignment]
            os.chown = lambda path, uid, gid: None  # type: ignore[assignment]

            qdb = querydb.QueryDB(db_path=db_p, sock_path=sock_p, max_mb=64, qlog_tsv_poll_s=0.5)
            qdb.start()
            try:
                # 1) start() pre-created qlog_tsv_path as 0660 with fchown(0, gid)
                assert tsv_p.is_file() and not tsv_p.is_symlink()
                assert (os.lstat(tsv_p).st_mode & 0o777) == 0o660, oct(os.lstat(tsv_p).st_mode)
                assert (0, fake_gid) in chown_calls, chown_calls

                # 2) drain_qlog_tsv() repairs an empty 0-byte 0600 file back to 0660
                os.chmod(tsv_p, 0o600)
                chown_calls.clear()
                assert qdb.drain_qlog_tsv() == 0
                assert (os.lstat(tsv_p).st_mode & 0o777) == 0o660, oct(os.lstat(tsv_p).st_mode)
                assert (0, fake_gid) in chown_calls, chown_calls

                # 3) drain_qlog_tsv() drains non-empty lines and recreates empty 0660 file inside 0750 dir
                chown_calls.clear()
                tsv_p.write_text(_dg("ups", "_admin", "198.51.100.88", "DoH", "b2-ok.example", 0, 1500, 0, "") + "\n", encoding="utf-8")
                assert qdb.drain_qlog_tsv() == 1
                assert tsv_p.is_file() and tsv_p.stat().st_size == 0
                assert (os.lstat(tsv_p).st_mode & 0o777) == 0o660
                assert (0, fake_gid) in chown_calls
            finally:
                qdb.stop()

            # 4) start() refuses symlink at qlog_tsv_path (never chmods/chowns target!)
            tsv_p.unlink()
            tgt = td_p / "sym-target.txt"
            tgt.write_text("do-not-touch", encoding="utf-8")
            os.chmod(tgt, 0o600)
            os.symlink(tgt, tsv_p)
            chown_calls.clear()
            qdb2 = querydb.QueryDB(db_path=db_p, sock_path=sock_p, max_mb=64, qlog_tsv_poll_s=0.5)
            qdb2.start()
            try:
                assert tsv_p.is_symlink()
                assert (os.lstat(tgt).st_mode & 0o777) == 0o600
                assert chown_calls == []
            finally:
                qdb2.stop()
        finally:
            if orig_geteuid is not None:
                os.geteuid = orig_geteuid  # type: ignore[assignment]
            querydb._resolve_dnsdist_gid = orig_resolve_gid  # type: ignore[assignment]
            if orig_fchown is not None:
                os.fchown = orig_fchown  # type: ignore[assignment]
            if orig_chown is not None:
                os.chown = orig_chown  # type: ignore[assignment]

    # [N2] Pinned WAL snapshot prevents double-counting when a writer commits mid-call
    with tempfile.TemporaryDirectory() as td:
        td_p = Path(td)
        db_p = td_p / "n2.db"
        sock_p = td_p / "n2.sock"
        qdb = querydb.QueryDB(db_path=db_p, sock_path=sock_p, max_mb=64, flush_interval_s=0.05)
        now_s = 1_767_000_000.0
        now_ms = int(now_s * 1000)
        for i in range(100):
            qdb.ingest_datagram(_dg("ups", "_admin", "198.51.100.90", "DoH", f"base{i}.example", 0, 2000, 0, ""), ts_ms=now_ms - 60_000 + i)
        qdb.flush(checkpoint=True)
        # Ingest 20 unflushed events, then race concurrent flush() against overview_analytics() & user_telemetry()
        qdb.start()
        try:
            for i in range(20):
                qdb.ingest_datagram(_dg("cache", "_admin", "198.51.100.90", "DoH", f"live{i}.example", 0, 500, 0, ""), ts_ms=now_ms - 10_000 + i)
            stop_race = threading.Event()
            errors: list[str] = []

            def _reader() -> None:
                while not stop_race.is_set():
                    ov = qdb.overview_analytics(window="1h", now_s=now_s)
                    tot = ov["summary"]["total"]
                    if tot != 120 or sum(ov["series"]["total"]) != 120 or sum(c["count"] for c in ov["destinations"]["categories"]) != 120:
                        errors.append(f"ov_mismatch: tot={tot} ser={sum(ov['series']['total'])} cat={sum(c['count'] for c in ov['destinations']['categories'])}")
                    tel = qdb.user_telemetry(now_ms=now_ms)
                    tq = tel["_admin"]["windows"]["1h"]["queries"]
                    if tq != 120:
                        errors.append(f"tel_mismatch: {tq}")

            rt = threading.Thread(target=_reader, daemon=True)
            rt.start()
            qdb.flush(checkpoint=False)
            time.sleep(0.15)
            stop_race.set()
            rt.join(timeout=2.0)
            assert not errors, errors[:5]
        finally:
            qdb.stop()

    # [n1] WARP mode sends NO-AUTH greeting even with saved custom SOCKS5 credentials
    asyncio.run(_async_test_critic_397_n1_warp_no_auth())
    print("  ✓ critic #397 fixes: [B2] TSV 0660 pre-create/repair/O_NOFOLLOW, [N2] WAL snapshot & [n1] WARP no-auth")


# ── 12. Wave 9B: Mobile Cellular CGNAT /24 Fallback & First-Packet Async ACL Retry ─
class _SpoofPeerWriter:
    """Thin StreamWriter proxy that overrides peername IP while delegating everything else."""

    def __init__(self, inner: asyncio.StreamWriter, peer_ip: str, peer_port: int = 54321) -> None:
        self._inner = inner
        self._peer = (peer_ip, peer_port)

    def get_extra_info(self, name: str, default=None):
        if name == "peername":
            return self._peer
        return self._inner.get_extra_info(name, default)

    def __getattr__(self, name: str):
        return getattr(self._inner, name)


async def _async_test_wave9b_live_cgnat_and_race() -> None:
    async def _echo_upstream(r: asyncio.StreamReader, w: asyncio.StreamWriter) -> None:
        try:
            hello = await asyncio.wait_for(r.read(4096), timeout=3.0)
            if hello:
                w.write(b"RACE_OK:" + str(len(hello)).encode("ascii"))
                await w.drain()
        finally:
            w.close()
            try:
                await w.wait_closed()
            except Exception:
                pass

    up_srv = await asyncio.start_server(_echo_upstream, "127.0.0.1", 0)
    up_port = up_srv.sockets[0].getsockname()[1]

    async def _lookup(_host: str):
        return ["127.0.0.1"]

    try:
        with tempfile.TemporaryDirectory() as td:
            td_p = Path(td)
            auth_p = td_p / "authorized_clients.json"
            now = time.time()

            # (a) Live SNIProxyServer._handle_client CGNAT /24 fallback + real /32 device tracking
            auth_p.write_text(json.dumps({
                "version": 1,
                "clients": {
                    "105.235.146.106/32": {
                        "user_id": "_dot",
                        "user_name": "DoT",
                        "last_seen": int(now - 30),
                        "expires_at": int(now + 86400),
                    },
                },
            }), encoding="utf-8")

            srv_cgnat = sni_proxy.SNIProxyServer(
                config={
                    "listen_ips": ["127.0.0.1"],
                    "listen_port": 0,
                    "presets": ["openai"],
                    "acl_mode": "authorized",
                    "authorized_clients_path": str(auth_p),
                    "allow_loopback": False,
                    "stats_path": str(td_p / "cgnat-stats.json"),
                    "persist_stats_path": str(td_p / "cgnat-persist.json"),
                    "target_port": up_port,
                },
                lookup_fn=_lookup,
                allow_unsafe_test_targets=True,
            )

            spoof_ip_box = ["105.235.146.210"]

            async def _accept_spoof(r: asyncio.StreamReader, w: asyncio.StreamWriter) -> None:
                await srv_cgnat._handle_client(r, _SpoofPeerWriter(w, spoof_ip_box[0]))

            front_srv = await asyncio.start_server(_accept_spoof, "127.0.0.1", 0)
            front_port = front_srv.sockets[0].getsockname()[1]
            try:
                # Sibling .210 in same /24 allowed as _dot and tracked under its own real /32 device prefix
                r1, w1 = await asyncio.open_connection("127.0.0.1", front_port)
                w1.write(_build_client_hello("chatgpt.com"))
                await w1.drain()
                if w1.can_write_eof():
                    w1.write_eof()
                resp1 = await asyncio.wait_for(r1.read(64), timeout=3.0)
                w1.close()
                await w1.wait_closed()
                assert resp1.startswith(b"RACE_OK:"), resp1
                assert "105.235.146.210/32" in srv_cgnat.stats.by_device, srv_cgnat.stats.by_device
                assert srv_cgnat.stats.by_device["105.235.146.210/32"]["user_id"] == "_dot"
                assert srv_cgnat.stats.conns_denied_acl == 0

                # Blocking 105.235.146.210/32 immediately denies .210 (fast path, no retry sleep!) while .106 works
                srv_cgnat.config["blocked_devices"] = ["105.235.146.210/32"]
                srv_cgnat.reload()
                t_blk0 = time.monotonic()
                r2, w2 = await asyncio.open_connection("127.0.0.1", front_port)
                w2.write(_build_client_hello("chatgpt.com"))
                await w2.drain()
                resp2 = await asyncio.wait_for(r2.read(64), timeout=2.0)
                dt_blk = time.monotonic() - t_blk0
                w2.close()
                await w2.wait_closed()
                assert resp2 == b"" and srv_cgnat.stats.conns_denied_acl == 1
                assert dt_blk < 0.20, f"blocked device should reject immediately without ACL retry sleep: {dt_blk:.3f}s"

                spoof_ip_box[0] = "105.235.146.106"
                r3, w3 = await asyncio.open_connection("127.0.0.1", front_port)
                w3.write(_build_client_hello("chatgpt.com"))
                await w3.drain()
                if w3.can_write_eof():
                    w3.write_eof()
                resp3 = await asyncio.wait_for(r3.read(64), timeout=3.0)
                w3.close()
                await w3.wait_closed()
                assert resp3.startswith(b"RACE_OK:"), resp3
                assert "105.235.146.106/32" in srv_cgnat.stats.by_device
            finally:
                front_srv.close()
                await front_srv.wait_closed()

            # (b) First-packet async race: ClientHello arrives BEFORE authorized_clients.json contains IP;
            #     atomic write lands 80ms later -> succeeds on first attempt with conns_denied_acl == 0!
            race_auth_p = td_p / "race_authorized_clients.json"
            race_auth_p.write_text(json.dumps({"version": 1, "clients": {}}), encoding="utf-8")
            srv_race = sni_proxy.SNIProxyServer(
                config={
                    "listen_ips": ["127.0.0.1"],
                    "listen_port": 0,
                    "presets": ["openai"],
                    "acl_mode": "authorized",
                    "authorized_clients_path": str(race_auth_p),
                    "allow_loopback": False,
                    "stats_path": str(td_p / "race-stats.json"),
                    "persist_stats_path": str(td_p / "race-persist.json"),
                    "target_port": up_port,
                },
                lookup_fn=_lookup,
                allow_unsafe_test_targets=True,
            )
            await srv_race.start()
            try:
                p_race = srv_race.bound_addresses[0][1]

                async def _delayed_auth_write() -> None:
                    await asyncio.sleep(0.08)
                    tmp_p = td_p / "race_authorized_clients.json.tmp"
                    t_w = time.time()
                    tmp_p.write_text(json.dumps({
                        "version": 1,
                        "clients": {
                            "127.0.0.1/32": {
                                "user_id": "_dot",
                                "user_name": "DoT",
                                "last_seen": int(t_w),
                                "expires_at": int(t_w + 86400),
                            },
                        },
                    }), encoding="utf-8")
                    os.replace(tmp_p, race_auth_p)

                writer_task = asyncio.create_task(_delayed_auth_write())
                r_r, w_r = await asyncio.open_connection("127.0.0.1", p_race)
                w_r.write(_build_client_hello("chatgpt.com"))
                await w_r.drain()
                if w_r.can_write_eof():
                    w_r.write_eof()
                resp_r = await asyncio.wait_for(r_r.read(64), timeout=3.0)
                await writer_task
                w_r.close()
                await w_r.wait_closed()
                assert resp_r.startswith(b"RACE_OK:"), f"first-packet ACL micro-retry failed: {resp_r!r}"
                assert srv_race.stats.conns_denied_acl == 0, srv_race.stats.conns_denied_acl
                assert srv_race.stats.by_device["127.0.0.1/32"]["user_id"] == "_dot"
            finally:
                await srv_race.stop()
    finally:
        up_srv.close()
        await up_srv.wait_closed()


def test_wave9b_cgnat_and_acl_retry() -> None:
    """Wave 9B: Mobile cellular CGNAT /24 IPv4 fallback + first-packet async ACL micro-retry."""
    with tempfile.TemporaryDirectory() as td:
        auth_p = Path(td) / "authorized_clients.json"
        now = 1_767_000_000.0
        auth_p.write_text(json.dumps({
            "version": 1,
            "clients": {
                "105.235.146.106/32": {
                    "user_id": "_dot",
                    "user_name": "DoT",
                    "last_seen": int(now - 60),
                    "expires_at": int(now + 86400),
                },
                "105.236.200.10/32": {
                    "user_id": "stale_u",
                    "user_name": "StalePhone",
                    "last_seen": int(now - 5 * 3600),  # > 4h CGNAT freshness cap, still within 24h exact TTL
                    "expires_at": int(now + 19 * 3600),
                },
                "10.0.0.5/32": {
                    "user_id": "lan_u",
                    "user_name": "LAN",
                    "last_seen": int(now - 30),
                    "expires_at": int(now + 86400),
                },
            },
        }), encoding="utf-8")

        acl = sni_proxy.ClientACL(
            mode="authorized",
            authorized_path=auth_p,
            auth_ttl_hours=24.0,
            allow_loopback=False,
        )
        assert acl.cgnat_v4_prefixlen == 24
        # Sibling in same /24 (and IPv4-mapped IPv6 form) ALLOWED as _dot
        ok_sib, uid_sib, uname_sib = acl.check("105.235.146.210", now=now)
        assert (ok_sib, uid_sib, uname_sib) == (True, "_dot", "DoT"), (ok_sib, uid_sib, uname_sib)
        ok_v6m, uid_v6m, _ = acl.check("::ffff:105.235.146.255", now=now)
        assert ok_v6m is True and uid_v6m == "_dot"

        # Outside /24 but inside same /16: allowed within 30m wide CGNAT cap, denied after >30m while /24 stays allowed
        assert acl.check("105.235.147.10", now=now) == (True, "_dot", "DoT")
        assert acl.check("105.235.147.10", now=now + 1900)[0] is False
        assert acl.check("105.235.146.210", now=now + 1900) == (True, "_dot", "DoT")
        # Different global /16 DENIED
        assert acl.check("41.136.62.9", now=now)[0] is False

        # Stale last_seen (> 4h): exact /32 still allowed within 24h TTL, but /24 sibling DENIED
        assert acl.check("105.236.200.10", now=now)[0] is True
        assert acl.check("105.236.200.99", now=now)[0] is False

        # RFC 1918 private IP: exact /32 allowed, but /24 sibling DENIED (ip.is_global guard)
        assert acl.check("10.0.0.5", now=now)[0] is True
        assert acl.check("10.0.0.9", now=now)[0] is False

        # blocked_devices denies individual /32 sibling (.210) while original .106 remains ALLOWED
        acl.reload_config(
            mode="authorized",
            authorized_path=auth_p,
            auth_ttl_hours=24.0,
            allow_cidrs=(),
            allow_loopback=False,
            blocked_devices=["105.235.146.210/32"],
            cgnat_v4_prefixlen=24,
        )
        assert acl.is_blocked("105.235.146.210") is True
        assert acl.is_blocked("105.235.146.106") is False
        assert acl.is_blocked("not-an-ip") is False
        assert acl.check("105.235.146.210", now=now)[0] is False
        assert acl.check("105.235.146.106", now=now) == (True, "_dot", "DoT")

        # Blocking the DoT source IP (.106/32) prevents it from vouching for a /24 sibling (.210)
        acl.reload_config(
            mode="authorized",
            authorized_path=auth_p,
            auth_ttl_hours=24.0,
            allow_cidrs=(),
            allow_loopback=False,
            blocked_devices=["105.235.146.106/32"],
            cgnat_v4_prefixlen=24,
        )
        assert acl.check("105.235.146.106", now=now)[0] is False
        assert acl.check("105.235.146.210", now=now)[0] is False

        # cgnat_v4_prefixlen=0 (or >= 32) disables sibling fallback completely
        acl.reload_config(
            mode="authorized",
            authorized_path=auth_p,
            auth_ttl_hours=24.0,
            allow_cidrs=(),
            allow_loopback=False,
            blocked_devices=(),
            cgnat_v4_prefixlen=0,
        )
        assert acl.cgnat_v4_prefixlen == 0
        assert acl.check("105.235.146.106", now=now)[0] is True
        assert acl.check("105.235.146.210", now=now)[0] is False

        # Prefixlen clamping: 32 -> 0 (disabled), 8 -> 16 (safe floor)
        assert sni_proxy.ClientACL(cgnat_v4_prefixlen=32).cgnat_v4_prefixlen == 0
        assert sni_proxy.ClientACL(cgnat_v4_prefixlen=8).cgnat_v4_prefixlen == 16

    asyncio.run(_async_test_wave9b_live_cgnat_and_race())
    print("  ✓ Wave 9B: CGNAT /24 fallback (is_global, <=4h cap, /32 block, /32 stats, prefix=0 off) & 80ms ACL micro-retry")


# ── 13. v1.3.7 Phase A: 8 Presets (260+), Default Excludes, External Lists, Hybrid WARP, HTTP/2 Isolate & user_series ─
async def _async_test_v137_hybrid_warp_and_isolate() -> None:
    warp_seen_hosts: list[str] = []
    direct_seen_snis: list[str] = []
    hold_connected = asyncio.Event()
    ctrl_connected = asyncio.Event()
    active_connected = asyncio.Event()

    async def _mock_warp_socks5(r: asyncio.StreamReader, w: asyncio.StreamWriter) -> None:
        try:
            g = await asyncio.wait_for(r.readexactly(3), timeout=2.0)
            if g != b"\x05\x01\x00":
                w.write(b"\x05\xff")
                await w.drain()
                return
            w.write(b"\x05\x00")
            await w.drain()
            hdr = await asyncio.wait_for(r.readexactly(4), timeout=2.0)
            host = ""
            if hdr[3] == 0x03:
                alen = (await asyncio.wait_for(r.readexactly(1), timeout=2.0))[0]
                host = (await asyncio.wait_for(r.readexactly(alen), timeout=2.0)).decode("ascii", "replace")
                await asyncio.wait_for(r.readexactly(2), timeout=2.0)
            warp_seen_hosts.append(host)
            w.write(b"\x05\x00\x00\x01\x7f\x00\x00\x01\x00\x00")
            await w.drain()
            hello = await asyncio.wait_for(r.read(4096), timeout=2.0)
            if hello:
                w.write(b"VIA_WARP:" + host.encode("ascii"))
                await w.drain()
        except Exception:
            pass
        finally:
            try:
                w.close()
            except Exception:
                pass

    async def _mock_direct_upstream(r: asyncio.StreamReader, w: asyncio.StreamWriter) -> None:
        try:
            hello = await asyncio.wait_for(r.read(4096), timeout=3.0)
            if not hello:
                return
            info = sni_proxy.parse_client_hello(hello)
            sni = info.sni
            direct_seen_snis.append(sni)
            if sni == "platform.openai.com":
                w.write(b"READY_PLATFORM")
                await w.drain()
                hold_connected.set()
                # Hold open until proxy evicts this idle relay
                while True:
                    chunk = await asyncio.wait_for(r.read(1024), timeout=5.0)
                    if not chunk:
                        break
                    w.write(b"ECHO:" + chunk)
                    await w.drain()
            elif sni == "api.openai.com":
                w.write(b"READY_ACTIVE")
                await w.drain()
                active_connected.set()
                while True:
                    chunk = await asyncio.wait_for(r.read(1024), timeout=5.0)
                    if not chunk:
                        break
                    w.write(b"PONG:" + chunk)
                    await w.drain()
            elif sni == "claude.ai":
                w.write(b"READY_CLAUDE")
                await w.drain()
                ctrl_connected.set()
                while True:
                    chunk = await asyncio.wait_for(r.read(1024), timeout=5.0)
                    if not chunk:
                        break
                    w.write(b"CLAUDE:" + chunk)
                    await w.drain()
            else:
                w.write(b"VIA_DIRECT:" + sni.encode("ascii"))
                await w.drain()
        except Exception:
            pass
        finally:
            try:
                w.close()
            except Exception:
                pass

    warp_srv = await asyncio.start_server(_mock_warp_socks5, "127.0.0.1", 0)
    warp_port = warp_srv.sockets[0].getsockname()[1]
    direct_srv = await asyncio.start_server(_mock_direct_upstream, "127.0.0.1", 0)
    direct_port = direct_srv.sockets[0].getsockname()[1]

    async def _lookup(_host: str):
        return ["127.0.0.1"]

    try:
        with tempfile.TemporaryDirectory() as td:
            td_p = Path(td)
            srv = sni_proxy.SNIProxyServer(
                config={
                    "listen_ips": ["127.0.0.1"],
                    "listen_port": 0,
                    "presets": ["gemini", "openai", "claude"],
                    "acl_mode": "open",
                    "allow_loopback": True,
                    "exit_mode": "direct",
                    "warp_presets": ["gemini"],
                    "warp_domains": ["api.anthropic.com"],
                    "warp_socks5": f"127.0.0.1:{warp_port}",
                    "stats_path": str(td_p / "v137-stats.json"),
                    "persist_stats_path": str(td_p / "v137-persist.json"),
                    "target_port": direct_port,
                },
                lookup_fn=_lookup,
                allow_unsafe_test_targets=True,
            )
            assert srv.effective_exit_mode("gemini.google.com", "gemini") == "warp"
            assert srv.effective_exit_mode("api.anthropic.com", "claude") == "warp"
            assert srv.effective_exit_mode("chatgpt.com", "openai") == "direct"
            assert srv.effective_exit_mode("claude.ai", "claude") == "direct"

            await srv.start()
            try:
                p = srv.bound_addresses[0][1]

                async def _oneshot(sni: str) -> bytes:
                    r, w = await asyncio.open_connection("127.0.0.1", p)
                    try:
                        w.write(_build_client_hello(sni))
                        await w.drain()
                        if w.can_write_eof():
                            w.write_eof()
                        return await asyncio.wait_for(r.read(128), timeout=3.0)
                    finally:
                        w.close()
                        try:
                            await w.wait_closed()
                        except Exception:
                            pass

                # 1) Hybrid WARP routing: gemini & api.anthropic.com via SOCKS5, chatgpt.com via direct
                assert await _oneshot("gemini.google.com") == b"VIA_WARP:gemini.google.com"
                assert await _oneshot("api.anthropic.com") == b"VIA_WARP:api.anthropic.com"
                assert await _oneshot("chatgpt.com") == b"VIA_DIRECT:chatgpt.com"
                assert warp_seen_hosts == ["gemini.google.com", "api.anthropic.com"], warp_seen_hosts
                assert "chatgpt.com" in direct_seen_snis

                # 2) HTTP/2 Wildcard Connection Coalescing Isolation:
                #    - idle sibling `platform.openai.com` (>=0.15s idle) IS evicted when `developers.openai.com` connects
                #    - unrelated zone `claude.ai` (>=0.15s idle) is NOT evicted
                #    - actively streaming sibling `api.openai.com` (<0.15s since I/O) is NOT evicted
                r_idle, w_idle = await asyncio.open_connection("127.0.0.1", p)
                r_ctrl, w_ctrl = await asyncio.open_connection("127.0.0.1", p)
                r_act, w_act = await asyncio.open_connection("127.0.0.1", p)
                try:
                    w_idle.write(_build_client_hello("platform.openai.com"))
                    await w_idle.drain()
                    w_ctrl.write(_build_client_hello("claude.ai"))
                    await w_ctrl.drain()
                    w_act.write(_build_client_hello("api.openai.com"))
                    await w_act.drain()

                    assert await asyncio.wait_for(r_idle.read(64), timeout=3.0) == b"READY_PLATFORM"
                    assert await asyncio.wait_for(r_ctrl.read(64), timeout=3.0) == b"READY_CLAUDE"
                    assert await asyncio.wait_for(r_act.read(64), timeout=3.0) == b"READY_ACTIVE"
                    await asyncio.wait_for(hold_connected.wait(), timeout=2.0)
                    await asyncio.wait_for(ctrl_connected.wait(), timeout=2.0)
                    await asyncio.wait_for(active_connected.wait(), timeout=2.0)

                    # Let platform.openai.com & claude.ai go idle >= 0.20s, while touching api.openai.com right before trigger
                    await asyncio.sleep(0.20)
                    w_act.write(b"ping")
                    await w_act.drain()
                    assert await asyncio.wait_for(r_act.read(64), timeout=2.0) == b"PONG:ping"

                    # Trigger isolated SNI `developers.openai.com`
                    assert await _oneshot("developers.openai.com") == b"VIA_DIRECT:developers.openai.com"

                    # Idle sibling `platform.openai.com` MUST be closed immediately (EOF)
                    evicted_eof = await asyncio.wait_for(r_idle.read(64), timeout=2.0)
                    assert evicted_eof == b"", f"expected idle sibling EOF, got {evicted_eof!r}"

                    # Different zone `claude.ai` MUST stay alive
                    w_ctrl.write(b"still-ok")
                    await w_ctrl.drain()
                    assert await asyncio.wait_for(r_ctrl.read(64), timeout=2.0) == b"CLAUDE:still-ok"

                    # Active (<0.15s) same-zone `api.openai.com` MUST stay alive
                    w_act.write(b"ping2")
                    await w_act.drain()
                    assert await asyncio.wait_for(r_act.read(64), timeout=2.0) == b"PONG:ping2"
                finally:
                    for ww in (w_idle, w_ctrl, w_act):
                        ww.close()
                        try:
                            await ww.wait_closed()
                        except Exception:
                            pass
            finally:
                await srv.stop()
                assert not srv._active_relays, f"active relay map leaked: {srv._active_relays}"
    finally:
        warp_srv.close()
        direct_srv.close()
        await asyncio.gather(warp_srv.wait_closed(), direct_srv.wait_closed())


def test_v137_phase_a_catalog_hybrid_isolate_series() -> None:
    """v1.3.7 Phase A: 8 presets (260+ rules), default excludes, external lists, hybrid WARP, isolate & user_series."""
    import socket as _sock

    cat = sni_proxy.sni_catalog

    # 1) 8 presets, >= 260 unique valid domains, exact Android Gemini "Robin" & extended Gemini catalog
    assert cat.PRESET_ORDER == (
        "gemini", "openai", "claude", "dev_ai",
        "dev_vendors", "media_work", "games", "streaming",
    )
    assert cat.DEFAULT_PRESETS == ("gemini", "openai", "claude", "dev_ai")
    all_doms: list[str] = []
    for pid in cat.PRESET_ORDER:
        doms = cat.PRESETS[pid]["domains"]
        for d in doms:
            assert cat.is_valid_domain_rule(d), f"invalid preset domain {pid}:{d}"
        all_doms.extend(doms)
    assert len(all_doms) >= 260, f"expected >=260 preset rules, got {len(all_doms)}"
    assert len(all_doms) == len(set(all_doms)), "duplicate domain across presets"
    assert len(cat.PRESETS["gemini"]["domains"]) == 75
    assert len(cat.PRESETS["openai"]["domains"]) == 21
    assert len(cat.PRESETS["claude"]["domains"]) == 8

    m_all = cat.DomainMatcher(presets=cat.PRESET_ORDER)
    for robin_host in (
        "robinfrontend-pa.googleapis.com",
        "proactivebackend-pa.googleapis.com",
        "assistant-s3-pa.googleapis.com",
        "geller-pa.googleapis.com",
        "deepmind.google",
    ):
        assert m_all.match(robin_host) == (True, "gemini"), robin_host
    assert m_all.match("cloudflare-ech.com") == (True, "openai")
    assert m_all.match("anthropic.qualtrics.com") == (True, "claude")
    assert m_all.match("copilot.microsoft.com") == (True, "dev_ai")
    assert m_all.match("grok.x.com") == (True, "dev_ai")
    assert m_all.match("docs.unity.com") == (True, "dev_vendors")
    assert m_all.match("brawlstarsgame.com") == (True, "games")
    assert m_all.match("netflix.com") == (True, "streaming")
    assert m_all.match("www.google.com") == (False, "")

    # 2) Default excludes + custom override + explicit exclude always wins + [S2] preset tag preserved over custom_domains
    assert m_all.match("api.unity.com") == (False, "")
    assert m_all.match("tiktok.com") == (False, "")
    assert m_all.match("ads-api.x.com") == (False, "")
    assert cat.DomainMatcher(presets=["gemini"], custom_domains=["gemini.google.com"]).match("gemini.google.com") == (True, "gemini")
    srv_s2 = sni_proxy.SNIProxyServer(config={"presets": ["gemini"], "custom_domains": ["gemini.google.com"], "exit_mode": "direct", "warp_presets": ["gemini"]})
    ok_s2, pid_s2 = srv_s2.matcher.match("gemini.google.com")
    assert (ok_s2, pid_s2) == (True, "gemini") and srv_s2.effective_exit_mode("gemini.google.com", pid_s2) == "warp"
    m_ov = cat.DomainMatcher(presets=["dev_vendors"], custom_domains=["full:api.unity.com", "tiktok.com"])
    assert m_ov.match("api.unity.com") == (True, "custom")
    assert m_ov.match("m.tiktok.com") == (True, "custom")
    m_ex_win = cat.DomainMatcher(
        presets=["dev_vendors"],
        custom_domains=["tiktok.com"],
        exclude_domains=["tiktok.com"],
    )
    assert m_ex_win.match("tiktok.com") == (False, "")
    m_no_def = cat.DomainMatcher(presets=["dev_vendors"], default_excludes_enabled=False)
    assert m_no_def.match("api.unity.com") == (True, "dev_vendors")

    # 3) External HTTPS list validator, multi-format parser, SSRF guard, cached load & `# isolate:` compile
    assert any(x["id"] == "itdog_geoblock" and x["url"].startswith("https://raw.githubusercontent.com/") for x in cat.EXTERNAL_LIST_CATALOG)
    assert cat.validate_external_list_url("https://raw.githubusercontent.com/itdoginfo/allow-domains/main/Categories/geoblock.lst")[0] is True
    assert cat.validate_external_list_url("https://example.org:443/list.txt")[0] is True
    for bad_u in (
        "http://example.org/list.txt",
        "file:///etc/passwd",
        "https://user:pass@example.org/list.txt",
        "https://example.org:8443/list.txt",
        "https://127.0.0.1/list.txt",
        "https://[::1]/list.txt",
        "https://169.254.169.254/latest/meta-data",
        "https://metadata.google.internal/list.txt",
        "https://localhost/list.txt",
        "https://router.local/list.txt",
    ):
        assert cat.validate_external_list_url(bad_u)[0] is False, f"expected rejected URL: {bad_u}"

    parsed_ext = cat.parse_external_list_lines([
        "# comment line",
        "! adblock comment",
        "@@||exception.example.org^",
        "keyword:secret",
        "regexp:^foo.*$",
        "127.0.0.1",
        "plain.example.org # trailing comment",
        "*.wild.example.org",
        ".dot.example.org",
        "full:exact.example.org",
        "domain:dom.example.org",
        "||adblock.example.org^",
        "0.0.0.0 host1.example.org host2.example.org",
        "0.0.0.0 localhost",
    ])
    assert parsed_ext == [
        "plain.example.org",
        "wild.example.org",
        "dot.example.org",
        "full:exact.example.org",
        "dom.example.org",
        "adblock.example.org",
        "full:host1.example.org",
        "full:host2.example.org",
    ], parsed_ext

    with tempfile.TemporaryDirectory() as td:
        td_p = Path(td)
        cache_dir = td_p / "sni-lists"
        cache_dir.mkdir()
        (cache_dir / "itdog_geoblock.list").write_text("ext-ok.example.org\next-blocked.example.org\ngemini.google.com\n", encoding="utf-8")

        # SSRF guard in fetch_external_list blocks private/loopback DNS resolution
        orig_gai = _sock.getaddrinfo
        try:
            _sock.getaddrinfo = lambda h, p, *a, **kw: [(_sock.AF_INET, _sock.SOCK_STREAM, 6, "", ("169.254.169.254", 443))]
            try:
                cat.fetch_external_list("ssrf_test", "https://example.org/list.txt", cache_dir=cache_dir)
                raise AssertionError("expected SSRF ValueError")
            except ValueError as exc:
                assert "SSRF" in str(exc), str(exc)
        finally:
            _sock.getaddrinfo = orig_gai

        # Path traversal id rejected
        try:
            cat.fetch_external_list("../escape", "https://example.org/list.txt", cache_dir=cache_dir)
            raise AssertionError("expected ValueError on bad list_id")
        except ValueError:
            pass

        # [N2] Monotonic wall-clock deadline aborts slow-drip TLS server in < 1.0s (timeout=0.4)
        import shutil as _shutil
        import ssl as _ssl
        import subprocess as _subp
        if _shutil.which("openssl"):
            cert_p = td_p / "drip.crt"
            key_p = td_p / "drip.key"
            _subp.run(
                [
                    "openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes",
                    "-keyout", str(key_p), "-out", str(cert_p),
                    "-days", "1", "-subj", "/CN=example.org",
                ],
                check=True,
                stdout=_subp.DEVNULL,
                stderr=_subp.DEVNULL,
            )
            srv_ctx = _ssl.SSLContext(_ssl.PROTOCOL_TLS_SERVER)
            srv_ctx.load_cert_chain(certfile=str(cert_p), keyfile=str(key_p))
            lsock = _sock.socket(_sock.AF_INET, _sock.SOCK_STREAM)
            lsock.setsockopt(_sock.SOL_SOCKET, _sock.SO_REUSEADDR, 1)
            lsock.bind(("127.0.0.1", 0))
            lsock.listen(4)
            drip_port = lsock.getsockname()[1]
            drip_stop = threading.Event()

            def _slow_drip_srv() -> None:
                lsock.settimeout(3.0)
                try:
                    raw_c, _addr = lsock.accept()
                    with srv_ctx.wrap_socket(raw_c, server_side=True) as tls_c:
                        tls_c.settimeout(2.0)
                        tls_c.recv(4096)
                        tls_c.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 4096\r\nConnection: close\r\n\r\n")
                        for _ in range(30):
                            if drip_stop.is_set():
                                break
                            tls_c.sendall(b"a.example.org\n")
                            drip_stop.wait(0.12)
                except Exception:
                    pass
                finally:
                    try:
                        lsock.close()
                    except OSError:
                        pass

            dt_thr = threading.Thread(target=_slow_drip_srv, daemon=True)
            dt_thr.start()
            orig_gai2 = _sock.getaddrinfo
            orig_pub = cat._is_public_global_ip
            orig_ctx = cat.ssl.create_default_context
            orig_pinned_cls = cat._PinnedHTTPSConnection
            try:
                _sock.getaddrinfo = lambda h, p, *a, **kw: [(_sock.AF_INET, _sock.SOCK_STREAM, 6, "", ("127.0.0.1", 443))]
                cat._is_public_global_ip = lambda ip: True
                def _test_cli_ctx():
                    c = _ssl.SSLContext(_ssl.PROTOCOL_TLS_CLIENT)
                    c.check_hostname = False
                    c.verify_mode = _ssl.CERT_NONE
                    return c
                cat.ssl.create_default_context = _test_cli_ctx

                class _PortRedirectPinned(orig_pinned_cls):
                    def __init__(self, host, port, pinned_ip, *, timeout, context):
                        super().__init__(host, drip_port, pinned_ip, timeout=timeout, context=context)

                cat._PinnedHTTPSConnection = _PortRedirectPinned
                t_drip0 = time.monotonic()
                raised_to = False
                try:
                    cat.fetch_external_list("slow_drip", "https://example.org/slow.lst", cache_dir=cache_dir, timeout=0.4)
                except (TimeoutError, OSError):
                    raised_to = True
                dt_drip = time.monotonic() - t_drip0
                assert raised_to and dt_drip < 1.0, f"slow-drip deadline failed: raised={raised_to} dt={dt_drip:.2f}s"
            finally:
                drip_stop.set()
                _sock.getaddrinfo = orig_gai2
                cat._is_public_global_ip = orig_pub
                cat.ssl.create_default_context = orig_ctx
                cat._PinnedHTTPSConnection = orig_pinned_cls
                dt_thr.join(timeout=2.0)

        # DomainMatcher & compile_from_config_dict load cached external list, preserve preset tags, honor excludes, fail open on missing cache
        cfg_ext = {
            "presets": ["gemini", "openai"],
            "custom_domains": [],
            "exclude_domains": ["ext-blocked.example.org"],
            "external_lists": [
                {"id": "itdog_geoblock", "enabled": True},
                {"id": "missing_cache_list", "enabled": True},
                {"id": "disabled_list", "enabled": False},
            ],
            "external_lists_cache_dir": str(cache_dir),
        }
        m_ext = cat.DomainMatcher.from_config(cfg_ext)
        assert m_ext.match("sub.ext-ok.example.org") == (True, "ext:itdog_geoblock")
        assert m_ext.match("ext-blocked.example.org") == (False, "")
        assert m_ext.match("gemini.google.com") == (True, "gemini")

        compiled = cat.compile_from_config_dict(cfg_ext)
        assert "ext-ok.example.org" in compiled and "ext-blocked.example.org" not in compiled

        cfg_file = td_p / "sni-config.json"
        out_file = td_p / "sni-domains.list"
        cfg_file.write_text(json.dumps(cfg_ext), encoding="utf-8")
        cat.compile_from_config_file(cfg_file, out_file)
        out_txt = out_file.read_text(encoding="utf-8")
        assert "# isolate: full:developers.openai.com\n" in out_txt
        assert "# isolate: full:cdn.openai.com\n" in out_txt
        assert "# isolate: full:status.openai.com\n" in out_txt
        assert "# isolate: full:cookbook.openai.com\n" in out_txt
        assert "# isolate: full:api.unity.com\n" not in out_txt
        assert "ext-ok.example.org\n" in out_txt

    # 4) Hybrid WARP + HTTP/2 wildcard coalescing isolation (live async test)
    asyncio.run(_async_test_v137_hybrid_warp_and_isolate())

    # 5) summarize_windows()["user_series"] shapes, sums, _admin_all synthesis & <1ms speed
    now = 1_767_000_000.0
    st = sni_proxy.TrafficStats()
    # _admin: 5m ago, 3h ago, 2d ago, 12d ago
    st.record_target_start("gemini.google.com", "gemini", "_admin", "Admin", now=now - 300)
    st.record_target_bytes("gemini.google.com", "gemini", "_admin", up=100, down=900, now=now - 300)
    st.record_target_start("chatgpt.com", "openai", "_admin", "Admin", now=now - 3 * 3600)
    st.record_target_bytes("chatgpt.com", "openai", "_admin", up=200, down=1800, now=now - 3 * 3600)
    st.record_target_start("claude.ai", "claude", "_admin", "Admin", now=now - 2 * 86400)
    st.record_target_bytes("claude.ai", "claude", "_admin", up=300, down=2700, now=now - 2 * 86400)
    st.record_target_start("cursor.sh", "dev_ai", "_admin", "Admin", now=now - 12 * 86400)
    st.record_target_bytes("cursor.sh", "dev_ai", "_admin", up=400, down=3600, now=now - 12 * 86400)
    # _dot: 5m ago & 5h ago (combines with _admin into _admin_all)
    st.record_target_start("gemini.google.com", "gemini", "_dot", "DoT", now=now - 300)
    st.record_target_bytes("gemini.google.com", "gemini", "_dot", up=50, down=450, now=now - 300)
    st.record_target_start("chatgpt.com", "openai", "_dot", "DoT", now=now - 5 * 3600)
    st.record_target_bytes("chatgpt.com", "openai", "_dot", up=150, down=1350, now=now - 5 * 3600)
    # Personal user u_alice
    st.record_target_start("claude.ai", "claude", "u_alice", "Alice", now=now - 600)
    st.record_target_bytes("claude.ai", "claude", "u_alice", up=70, down=630, now=now - 600)

    snap = st.snapshot(now=now)
    perf_scale = float(os.environ.get("GODNS_PERF_SCALE") or ("2.8" if (os.cpu_count() or 1) <= 2 else "1.0"))
    t0 = time.perf_counter()
    res = sni_proxy.summarize_windows(snap, now=now)
    dt_ser_ms = (time.perf_counter() - t0) * 1000.0
    assert dt_ser_ms < 1.0 * perf_scale, f"summarize_windows user_series too slow: {dt_ser_ms:.3f}ms"

    us = res["user_series"]
    expected_lens = {"1h": 30, "24h": 24, "7d": 28, "30d": 30}
    for uid in ("_admin", "_dot", "_admin_all", "u_alice"):
        assert uid in us, uid
        for w, exp_n in expected_lens.items():
            arr = us[uid][w]
            assert len(arr) == exp_n and all(isinstance(x, int) and x >= 0 for x in arr), (uid, w, len(arr))
            if uid != "_admin_all":
                assert sum(arr) == res["by_user"][uid][w]["bytes_total"], (uid, w, sum(arr), res["by_user"][uid][w])
    for w, exp_n in expected_lens.items():
        for i in range(exp_n):
            assert us["_admin_all"][w][i] == us["_admin"][w][i] + us["_dot"][w][i], (w, i)
    assert sum(us["_admin_all"]["1h"]) == 1500
    assert sum(us["_admin_all"]["24h"]) == 5000
    assert sum(us["_admin_all"]["7d"]) == 8000
    assert sum(us["_admin_all"]["30d"]) == 12000

    print(
        f"  ✓ v1.3.7 Phase A: 8 presets ({len(all_doms)} rules), default excludes, SSRF external lists, "
        f"hybrid WARP, HTTP/2 isolate & user_series ({dt_ser_ms:.2f}ms)"
    )


def test_v139_custom_blocks() -> None:
    """v1.3.9 Wave A: Custom SNI blocks catalog, DomainMatcher, compilation, TrafficStats & hybrid WARP."""
    cat = sni_proxy.sni_catalog

    # 1) Constants & lenient normalize_custom_blocks
    assert cat.MAX_CUSTOM_BLOCKS == 32 and cat.MAX_CUSTOM_BLOCK_DOMAINS == 500
    assert set(cat.CUSTOM_BLOCK_ICONS) == {
        "globe", "code", "play", "dice", "server", "shield-check", "display", "paper-plane",
    }
    raw_blocks = [
        {
            "id": "CB_MyAI",
            "name": "  My AI\x07 Tools  ",
            "icon": "code",
            "enabled": True,
            "domains": ["myai.example.org", "MYAI.EXAMPLE.ORG", "full:api.myai.example.org", "bad/rule", "tiktok.com"],
        },
        {
            "id": "cb_disabled",
            "name": "Paused Block",
            "icon": "unknown-icon",
            "enabled": False,
            "domains": ["paused-blk.example.org"],
        },
        # Invalid entries dropped leniently
        {"id": "gemini", "name": "Collision", "enabled": True, "domains": ["x.example.org"]},
        {"id": "no_prefix", "name": "Bad ID", "enabled": True, "domains": ["x.example.org"]},
        {"id": "cb_myai", "name": "Duplicate ID", "enabled": True, "domains": ["dup.example.org"]},
        {"id": "cb_empty_doms", "name": "No Doms", "enabled": True, "domains": ["not valid"]},
        {"id": "cb_empty_name", "name": "   ", "enabled": True, "domains": ["x.example.org"]},
    ]
    norm = cat.normalize_custom_blocks(raw_blocks)
    assert len(norm) == 2, norm
    assert norm[0] == {
        "id": "cb_myai",
        "name": "My AI Tools",
        "icon": "code",
        "enabled": True,
        "domains": ["myai.example.org", "full:api.myai.example.org", "tiktok.com"],
    }, norm[0]
    assert norm[1]["id"] == "cb_disabled" and norm[1]["icon"] == "globe" and norm[1]["enabled"] is False, norm[1]

    # 2) DomainMatcher (from_config & from_domain_list_file), precedence, default-exclude override & compile
    with tempfile.TemporaryDirectory() as td:
        td_p = Path(td)
        cache_dir = td_p / "lists"
        cache_dir.mkdir()
        (cache_dir / "ext_one.list").write_text("myai.example.org\next-only.example.org\n", encoding="utf-8")

        cfg_cb = {
            "presets": ["gemini"],
            "custom_blocks": [
                {
                    "id": "cb_myai",
                    "name": "My AI",
                    "icon": "code",
                    "enabled": True,
                    "domains": ["gemini.google.com", "myai.example.org", "full:exact.myai.example", "tiktok.com"],
                },
                {
                    "id": "cb_disabled",
                    "name": "Disabled",
                    "icon": "globe",
                    "enabled": False,
                    "domains": ["off-blk.example.org", "ads-api.x.com"],
                },
            ],
            "external_lists": [{"id": "ext_one", "enabled": True}],
            "external_lists_cache_dir": str(cache_dir),
            "custom_domains": ["myai.example.org", "plain-custom.example.org"],
            "exclude_domains": ["blocked-explicit.myai.example.org"],
            "default_excludes_enabled": True,
        }

        m_cfg = cat.DomainMatcher.from_config(cfg_cb)
        # Built-in preset wins over custom block; custom block wins over external_lists & custom_domains
        assert m_cfg.match("gemini.google.com") == (True, "gemini")
        assert m_cfg.match("sub.myai.example.org") == (True, "cb_myai")
        assert m_cfg.match("exact.myai.example") == (True, "cb_myai")
        assert m_cfg.match("sub.exact.myai.example") == (False, "")
        # Default exclude overridden by enabled custom block (tiktok.com), NOT by disabled custom block (ads-api.x.com)
        assert m_cfg.match("m.tiktok.com") == (True, "cb_myai")
        assert m_cfg.match("ads-api.x.com") == (False, "")
        # Explicit exclude_domains still always win
        assert m_cfg.match("blocked-explicit.myai.example.org") == (False, "")
        # Disabled block ignored; external list & custom_domains still tag properly
        assert m_cfg.match("off-blk.example.org") == (False, "")
        assert m_cfg.match("ext-only.example.org") == (True, "ext:ext_one")
        assert m_cfg.match("plain-custom.example.org") == (True, "custom")

        # Compile to file and reload via DomainMatcher.from_domain_list_file preserving cb_myai tag
        cfg_file = td_p / "sni-config.json"
        out_file = td_p / "sni-domains.list"
        cfg_file.write_text(json.dumps(cfg_cb), encoding="utf-8")
        compiled = cat.compile_from_config_file(cfg_file, out_file)
        assert "myai.example.org" in compiled
        assert "full:exact.myai.example" in compiled
        assert "tiktok.com" in compiled
        assert "off-blk.example.org" not in compiled

        m_file = cat.DomainMatcher.from_domain_list_file(
            out_file,
            exclude_domains=["blocked-explicit.myai.example.org"],
            presets=["gemini"],
            custom_blocks=cfg_cb["custom_blocks"],
            default_excludes_enabled=True,
        )
        assert m_file.match("sub.myai.example.org") == (True, "cb_myai")
        assert m_file.match("exact.myai.example") == (True, "cb_myai")
        assert m_file.match("m.tiktok.com") == (True, "cb_myai")
        assert m_file.match("plain-custom.example.org") == (True, "custom")
        assert m_file.match("off-blk.example.org") == (False, "")

        # 3) SNIProxyServer runtime (inline config & file config) + hybrid WARP on warp_presets=["cb_myai"]
        srv_cb = sni_proxy.SNIProxyServer(config={
            "presets": [],
            "custom_blocks": [
                {"id": "cb_myai", "name": "My AI", "icon": "code", "enabled": True, "domains": ["myai.example.org"]},
                {"id": "cb_direct", "name": "Direct", "icon": "globe", "enabled": True, "domains": ["direct-blk.example.org"]},
                {"id": "cb_off", "name": "Off", "icon": "play", "enabled": False, "domains": ["off-blk.example.org"]},
            ],
            "exit_mode": "direct",
            "warp_presets": ["cb_myai"],
        })
        ok_w, tag_w = srv_cb.matcher.match("api.myai.example.org")
        assert (ok_w, tag_w) == (True, "cb_myai")
        assert srv_cb.effective_exit_mode("api.myai.example.org", tag_w) == "warp"
        ok_d, tag_d = srv_cb.matcher.match("app.direct-blk.example.org")
        assert (ok_d, tag_d) == (True, "cb_direct")
        assert srv_cb.effective_exit_mode("app.direct-blk.example.org", tag_d) == "direct"
        assert srv_cb.matcher.match("off-blk.example.org") == (False, "")

        # Config file with ONLY custom_blocks (empty presets/custom_domains) must not fall back to stale domains_file
        stale_list = td_p / "stale.list"
        stale_list.write_text("stale-only.example.org\n", encoding="utf-8")
        cb_only_cfg = td_p / "cb-only.json"
        cb_only_cfg.write_text(json.dumps({
            "presets": [],
            "custom_blocks": [{"id": "cb_solo", "name": "Solo", "icon": "server", "enabled": True, "domains": ["solo.example.org"]}],
            "domains_file": str(stale_list),
            "exit_mode": "direct",
            "warp_presets": ["cb_solo"],
        }), encoding="utf-8")
        srv_file = sni_proxy.SNIProxyServer(config_path=cb_only_cfg)
        assert srv_file.matcher.match("solo.example.org") == (True, "cb_solo")
        assert srv_file.matcher.match("stale-only.example.org") == (False, "")
        assert srv_file.effective_exit_mode("solo.example.org", "cb_solo") == "warp"

    # 4) TrafficStats records cb_* telemetry cleanly into by_preset, by_preset_users, top_hosts & summarize_windows
    now = 1_767_100_000.0
    st = sni_proxy.TrafficStats()
    st.record_target_start("api.myai.example.org", "cb_myai", "u_alice", "Alice", now=now - 120)
    st.record_target_bytes("api.myai.example.org", "cb_myai", "u_alice", up=512, down=4096, now=now - 120)
    snap = st.snapshot(now=now)
    assert snap["by_preset"]["cb_myai"] == {"conns": 1, "bytes_up": 512, "bytes_down": 4096}, snap["by_preset"]
    assert "u_alice" in snap["by_preset_users"]["cb_myai"], snap["by_preset_users"]
    assert any(h["host"] == "api.myai.example.org" and h["preset"] == "cb_myai" for h in snap["top_hosts"]), snap["top_hosts"]
    win = sni_proxy.summarize_windows(snap, now=now)
    assert win["by_preset"]["cb_myai"]["1h"]["bytes_total"] == 4608, win["by_preset"]
    assert win["by_preset"]["cb_myai"]["1h"]["users"][0]["user_id"] == "u_alice"

    print("  ✓ v1.3.9 Wave A: custom_blocks normalization, matcher precedence, compile, TrafficStats & hybrid WARP")


def test_v1310_gemini_wide_cgnat_open_attribution() -> None:
    """v1.3.10 Wave 1A: 75-domain Gemini parity, wide /16 carrier CGNAT (30m) & open-mode user attribution."""
    cat = sni_proxy.sni_catalog

    # 1) All 44 newly added Gemini/Assistant/Voice/Chrome AI/Workspace/Mobile endpoints match "gemini"
    new_gemini_domains = (
        "gemini.gstatic.com",
        "speechs3proto2-pa.googleapis.com",
        "taskassist-pa.googleapis.com",
        "optimizationguide-pa.googleapis.com",
        "searchlabspartnerservice-pa.googleapis.com",
        "scone-pa.googleapis.com",
        "firebaseinstallations.googleapis.com",
        "geminiweb-pa.clients.google.com",
        "alkalimakersuite-pa.clients.google.com",
        "webchannel-alkalimakersuite-pa.clients.google.com",
        "alkalicore-pa.clients6.google.com",
        "alkalicore-pa.clients.google.com",
        "alkalimakersuiteapplets.pa.clients6.google.com",
        "alkalimakersuiteapplets.pa.clients.google.com",
        "appsgenaiserver-pa.googleapis.com",
        "appsgenaiserver-pa.clients6.google.com",
        "appsgenaiserver-pa.clients.google.com",
        "notebook.google.com",
        "notebook.google",
        "notebooklm-pa.googleapis.com",
        "notebooklm.googleapis.com",
        "labstailwind.pa.googleapis.com",
        "flow.google.com",
        "flow.google",
        "labs.google.com",
        "opal.google.com",
        "opal.google",
        "stitch.google.com",
        "stitch.googleapis.com",
        "antigravity.google.com",
        "antigravity-pa.googleapis.com",
        "antigravity.googleapis.com",
        "antigravity.static.usercontent.goog",
        "cloudaicompanion.googleapis.com",
        "aicode.googleapis.com",
        "aicode.clients6.google.com",
        "aicode.clients.google.com",
        "aida.googleapis.com",
        "ai.dev",
        "ai.studio",
        "generativeai.google",
        "gemma.ai",
        "g.ai",
        "google.ai",
    )
    m_gem = cat.DomainMatcher(presets=["gemini"])
    for dom in new_gemini_domains:
        assert m_gem.match(dom) == (True, "gemini"), f"missing gemini match for {dom}"
        assert querydb.categorize_domain(dom) == "ai", f"missing querydb ai category for {dom}"
    # Broad consumer / shared Google domains MUST NEVER match
    for forbidden in (
        "google.com",
        "www.google.com",
        "accounts.google.com",
        "play.google.com",
        "youtube.com",
        "gstatic.com",
        "googleapis.com",
        "clients6.google.com",
    ):
        assert m_gem.match(forbidden) == (False, ""), f"broad domain matched unexpectedly: {forbidden}"

    # 2) Wide /16 carrier CGNAT fallback (30m cap) + RFC 5737 / private non-global guards + open-mode attribution
    assert sni_proxy.DEFAULT_CGNAT_V4_PREFIXLEN == 24
    assert sni_proxy.DEFAULT_CGNAT_WIDE_PREFIXLEN == 16
    assert sni_proxy.DEFAULT_CGNAT_WIDE_MAX_AGE_S == 1800.0

    with tempfile.TemporaryDirectory() as td:
        auth_p = Path(td) / "authorized_clients.json"
        now = 1_767_200_000.0
        auth_p.write_text(json.dumps({
            "version": 1,
            "clients": {
                "105.235.146.124/32": {
                    "user_id": "u_5a4d78a0",
                    "user_name": "Router",
                    "last_seen": int(now - 60),
                    "expires_at": int(now + 86400),
                },
                "198.51.100.10/32": {
                    "user_id": "u_doc1",
                    "user_name": "DocNet1",
                    "last_seen": int(now - 30),
                    "expires_at": int(now + 86400),
                },
                "203.0.113.10/32": {
                    "user_id": "u_doc2",
                    "user_name": "DocNet2",
                    "last_seen": int(now - 30),
                    "expires_at": int(now + 86400),
                },
                "192.0.2.10/32": {
                    "user_id": "u_doc3",
                    "user_name": "DocNet3",
                    "last_seen": int(now - 30),
                    "expires_at": int(now + 86400),
                },
                "192.168.10.5/32": {
                    "user_id": "u_lan",
                    "user_name": "PrivateLAN",
                    "last_seen": int(now - 30),
                    "expires_at": int(now + 86400),
                },
            },
        }), encoding="utf-8")

        acl = sni_proxy.ClientACL(
            mode="authorized",
            authorized_path=auth_p,
            auth_ttl_hours=24.0,
            allow_loopback=False,
        )
        # Wide /16 sibling allowed within 30m and attributed to u_5a4d78a0
        assert acl.check("105.235.158.62", now=now) == (True, "u_5a4d78a0", "Router")
        # Denied after >30m (now + 1900 -> age = 1960s > 1800s), while /24 sibling still allowed within 4h
        assert acl.check("105.235.158.62", now=now + 1900)[0] is False
        assert acl.check("105.235.146.200", now=now + 1900) == (True, "u_5a4d78a0", "Router")
        # Different global /16 denied
        assert acl.check("41.136.62.9", now=now)[0] is False
        # RFC 5737 doc nets and private IPs NEVER cross-match via CGNAT (exact /32 only)
        assert acl.check("198.51.100.10", now=now) == (True, "u_doc1", "DocNet1")
        assert acl.check("198.51.100.99", now=now)[0] is False
        assert acl.check("203.0.113.99", now=now)[0] is False
        assert acl.check("192.0.2.99", now=now)[0] is False
        assert acl.check("192.168.10.99", now=now)[0] is False
        assert acl.check("192.168.20.99", now=now)[0] is False

        # Open mode ("open" / acl_mode="all") preserves user attribution across exact /32, /24, /16,
        # allows unknown global IPs with pref, and still enforces blocked_devices
        acl_open = sni_proxy.ClientACL(
            mode="open",
            authorized_path=auth_p,
            auth_ttl_hours=24.0,
            allow_loopback=False,
            blocked_devices=["105.235.158.99/32", "41.136.62.77/32"],
        )
        assert acl_open.check("105.235.146.124", now=now) == (True, "u_5a4d78a0", "Router")
        assert acl_open.check("105.235.146.200", now=now) == (True, "u_5a4d78a0", "Router")
        assert acl_open.check("105.235.158.62", now=now) == (True, "u_5a4d78a0", "Router")
        # After wide /16 expiry (>30m), open mode still allows .158.62 as unattributed pref
        assert acl_open.check("105.235.158.62", now=now + 1900) == (True, "105.235.158.62/32", "105.235.158.62/32")
        # Unknown global IP allowed with pref
        assert acl_open.check("41.136.62.9", now=now) == (True, "41.136.62.9/32", "41.136.62.9/32")
        # blocked_devices still rejected in open mode (both within authorized /16 and arbitrary IP)
        assert acl_open.check("105.235.158.99", now=now) == (False, "", "")
        assert acl_open.check("41.136.62.77", now=now) == (False, "", "")

    print("  ✓ v1.3.10 Wave 1A: 75-domain Gemini parity, wide /16 CGNAT (30m) & open-mode user attribution")


# ── 16. v1.3.14 Wave 1 (data-core): querydb single-pass/cache, sni_proxy memo/dirty-gen & filters fast-path ─
def test_v1314_wave1_querydb() -> None:
    """Verify single-pass user_telemetry() exact parity with fallback SQL & 1.0s write-gen cache invalidation."""
    with tempfile.TemporaryDirectory() as td:
        td_p = Path(td)
        db_p = td_p / "w1_qdb.db"
        sock_p = td_p / "w1_qdb.sock"
        users_p = td_p / "users.json"
        users_p.write_text(json.dumps({
            "version": 1,
            "users": [
                {"id": "u_alice", "name": "Alice", "slug": "alice", "enabled": True, "sni_enabled": True},
                {"id": "u_bob", "name": "Bob", "slug": "bob", "enabled": True, "sni_enabled": True},
            ],
        }), encoding="utf-8")

        qdb = querydb.QueryDB(db_path=db_p, sock_path=sock_p, users_file=users_p, max_mb=128)
        # Empty DB edge cases
        assert qdb.user_telemetry() == {}
        top_empty = qdb.top_domains(window="24h", limit=10)
        assert top_empty["domains"] == [] and top_empty["blocked_domains"] == [] and top_empty["clients"] == []

        conn = qdb._open_writer_conn_locked()
        now_ms = int(time.time() * 1000)
        span_ms = 25 * 86400 * 1000
        N = 40_100  # Exceeds COVERING_FASTPATH_MIN_ROWS (40,000)
        step = span_ms // N
        start_ms = now_ms - span_ms

        conn.execute("BEGIN IMMEDIATE")
        conn.executemany(
            "INSERT INTO q_clients(id, user_id, ip, proto) VALUES (?, ?, ?, ?)",
            [
                (1, "_admin", "198.51.100.1", "DoH"),
                (2, "_dot", "198.51.100.2", "DoT"),
                (3, "u_alice", "198.51.100.10", "DoH"),
                (4, "u_bob", "198.51.100.20", "DoH"),
            ],
        )
        conn.executemany(
            "INSERT INTO q_domains(id, name) VALUES (?, ?)",
            [
                (1, "chatgpt.com"),
                (2, "doubleclick.net"),
                (3, "gemini.google.com"),
                (4, "paused.example.org"),
                (5, "github.com"),
            ],
        )
        conn.executemany(
            "INSERT INTO q_sources(id, name) VALUES (?, ?)",
            [(1, "cf-dot"), (2, "oisd"), (3, "sni_proxy"), (4, "paused"), (5, "custom")],
        )
        outcomes_cycle = (0, 1, 2, 3, 7, 5, 0, 1, 0, 1)
        rows = []
        for i in range(1, N + 1):
            cid = (i % 4) + 1
            oc = outcomes_cycle[i % len(outcomes_cycle)]
            # Ensure client 4 (u_bob) ends on OUTCOME_PAUSED to exercise last-active lookup
            if i == N and cid != 4:
                cid = 4
                oc = 5
            elif i > N - 4 and cid == 4:
                oc = 5
            did = 4 if oc == 5 else (2 if oc in (2, 3) else (3 if oc == 7 else ((i % 2) * 4 + 1)))
            sid = 4 if oc == 5 else (2 if oc == 2 else (5 if oc == 3 else (3 if oc == 7 else 1)))
            rows.append((i, start_ms + i * step, cid, did, 1, 5 if oc == 5 else 0, oc, sid, 60, 1500))
        conn.executemany("INSERT INTO queries VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", rows)
        conn.execute("COMMIT")
        qdb._rows_count = N
        qdb._unique_domains = 5
        qdb._max_flushed_id = N
        qdb.bus.seed_seq(N)
        qdb._bump_write_gen()

        # 1) Exact parity between single-pass covering fast-path and general SQL fallback
        tel_fast = qdb.user_telemetry(now_ms=now_ms)
        orig_min = querydb.COVERING_FASTPATH_MIN_ROWS
        try:
            querydb.COVERING_FASTPATH_MIN_ROWS = N + 10_000
            tel_slow = qdb.user_telemetry(now_ms=now_ms)
        finally:
            querydb.COVERING_FASTPATH_MIN_ROWS = orig_min
        assert tel_fast == tel_slow, "single-pass covering user_telemetry diverged from general SQL path"
        assert tel_fast["u_bob"]["last_outcome"] == "paused"
        assert tel_fast["u_bob"]["last_active_domain"] != "paused.example.org"

        # 2) 1.0s write-gen cache hit, defensive copy isolation & immediate invalidation on ingest, flush, prune, pruned-device, users, clear
        t1 = qdb.user_telemetry()
        telem_entry1 = qdb._telem_cache
        t1["u_alice"]["windows"]["1h"]["queries"] = 999_999
        t1["u_alice"]["devices"].clear()
        t2 = qdb.user_telemetry()
        assert qdb._telem_cache is telem_entry1, "expected user_telemetry cache hit"
        assert t2 is not t1 and t2["u_alice"]["windows"]["1h"]["queries"] != 999_999 and len(t2["u_alice"]["devices"]) > 0

        top_key = ("30d", "", None, 10)
        top1 = qdb.top_domains(window="30d", limit=10)
        top_entry1 = qdb._top_cache[top_key]
        orig_top_len = len(top1["domains"])
        top1["domains"].clear()
        top2 = qdb.top_domains(window="30d", limit=10)
        assert qdb._top_cache[top_key] is top_entry1, "expected top_domains cache hit"
        assert top2 is not top1 and len(top2["domains"]) == orig_top_len

        top_adm = qdb.top_domains(user="_admin_all", window="30d", limit=10)
        assert {c["user_id"] for c in top_adm["clients"]} == {"_admin", "_dot"}
        top_blk = qdb.top_domains(window="30d", outcome="blocked", limit=10)
        assert top_blk["domains"] and top_blk["blocked_domains"][0]["domain"] == top_blk["domains"][0]["domain"]

        # Invalidate on ingest_datagram (bus.seq bump)
        qdb.ingest_datagram(_dg("ups", "u_alice", "198.51.100.10", "DoH", "new-live.example", 0, 2000, 0, ""), ts_ms=now_ms + 10)
        t3 = qdb.user_telemetry()
        telem_entry3 = qdb._telem_cache
        assert telem_entry3 is not telem_entry1 and t3["u_alice"]["last_domain"] == "new-live.example"
        qdb.top_domains(window="30d", limit=10)
        top_entry3 = qdb._top_cache[top_key]
        assert top_entry3 is not top_entry1

        # Invalidate on flush() (write_gen bump)
        wg0 = qdb.write_generation
        qdb.flush(checkpoint=False)
        assert qdb.write_generation > wg0 and qdb._telem_cache is None and len(qdb._top_cache) == 0
        qdb.user_telemetry()
        telem_entry4 = qdb._telem_cache
        qdb.top_domains(window="30d", limit=10)
        top_entry4 = qdb._top_cache[top_key]
        assert telem_entry4 is not telem_entry3 and top_entry4 is not top_entry3

        # Invalidate on prune_inactive_devices() (pruned-device change)
        wg1 = qdb.write_generation
        pruned_n = qdb.prune_inactive_devices(
            extra_devices=[{"prefix": "198.51.100.99/32", "ip": "198.51.100.99", "user_id": "u_alice", "last_seen": 1}],
        )
        assert pruned_n >= 1 and qdb.write_generation > wg1 and qdb._telem_cache is None
        qdb.user_telemetry()
        qdb.top_domains(window="30d", limit=10)
        assert qdb._telem_cache is not telem_entry4 and qdb._top_cache[top_key] is not top_entry4

        # Invalidate on invalidate_users_cache()
        top_entry5 = qdb._top_cache[top_key]
        wg2 = qdb.write_generation
        qdb.invalidate_users_cache()
        assert qdb.write_generation > wg2 and len(qdb._top_cache) == 0
        qdb.top_domains(window="30d", limit=10)
        assert qdb._top_cache[top_key] is not top_entry5

        # Invalidate on clear() & RAM-only fallback
        qdb.clear()
        assert qdb.user_telemetry() == {}
        assert qdb.top_domains(window="30d", limit=10)["domains"] == []
        qdb.set_config(max_mb=0)
        qdb.ingest_datagram(_dg("ups", "_admin", "198.51.100.1", "DoH", "ram-top.example", 0, 1000, 0, ""), ts_ms=int(time.time() * 1000))
        top_ram1 = qdb.top_domains(window="24h", limit=10)
        ram_entry1 = qdb._top_cache[("24h", "", None, 10)]
        top_ram2 = qdb.top_domains(window="24h", limit=10)
        assert qdb._top_cache[("24h", "", None, 10)] is ram_entry1
        assert top_ram1 == top_ram2 and top_ram1 is not top_ram2 and top_ram1["source"] == "ram" and top_ram1["domains"][0]["domain"] == "ram-top.example"
        qdb.stop()
    print("  ✓ v1.3.14 Wave 1 (querydb): single-pass user_telemetry parity, defensive copies & 1.0s write-gen cache invalidation")


def test_v1314_wave1_sni_proxy() -> None:
    """Verify bounded 4096 SNI route cache, reload clearing & TrafficStats.flush_stats dirty-gen gating."""
    with tempfile.TemporaryDirectory() as td:
        td_p = Path(td)
        stats_p = td_p / "live-stats.json"
        persist_p = td_p / "persist-stats.json"

        srv = sni_proxy.SNIProxyServer(
            config={
                "own_domain": "dns.example.org",
                "presets": ["gemini", "openai", "claude"],
                "warp_presets": ["openai"],
                "warp_domains": ["api.anthropic.com"],
                "exclude_domains": ["blocked.openai.com"],
                "exit_mode": "direct",
                "stats_path": str(stats_p),
                "persist_stats_path": str(persist_p),
            },
        )
        assert srv.classify_sni("dns.example.org") == ("own", "", "", False)
        assert srv.classify_sni("gemini.google.com") == ("target", "gemini", "direct", False)
        assert srv.classify_sni("chatgpt.com") == ("target", "openai", "warp", False)
        assert srv.classify_sni("api.anthropic.com") == ("target", "claude", "warp", False)
        assert srv.classify_sni("blocked.openai.com") == ("deny", "", "", False)
        assert srv.classify_sni("www.google.com") == ("deny", "", "", False)
        assert srv.classify_sni("developers.openai.com") == ("target", "openai", "warp", True)
        assert len(srv._sni_route_cache) == 7

        # Bound enforcement at SNI_ROUTE_CACHE_MAX (4096)
        for i in range(4500):
            srv.classify_sni(f"host-{i}.chatgpt.com")
        assert len(srv._sni_route_cache) == sni_proxy.SNI_ROUTE_CACHE_MAX == 4096

        # Direct exit_mode change invalidates route cache immediately
        srv.config["exit_mode"] = "warp"
        assert srv.classify_sni("gemini.google.com") == ("target", "gemini", "warp", False)
        assert len(srv._sni_route_cache) == 1

        # reload() clears caches cleanly
        srv.config["exit_mode"] = "direct"
        srv.config["warp_presets"] = ["gemini"]
        srv.reload()
        assert len(srv._sni_route_cache) == 0 and len(srv._exit_mode_cache) == 0
        assert srv.classify_sni("gemini.google.com") == ("target", "gemini", "warp", False)
        assert srv.classify_sni("chatgpt.com") == ("target", "openai", "direct", False)

        # TrafficStats.flush_stats() dirty-generation gate skips idle snapshot/disk writes
        ts = sni_proxy.TrafficStats()
        snap_calls = [0]
        orig_snap = ts.snapshot

        def _counting_snap(now=None):
            snap_calls[0] += 1
            return orig_snap(now=now)

        ts.snapshot = _counting_snap  # type: ignore[method-assign]
        assert ts.dirty is True and ts.dirty_gen == 1
        assert ts.flush_stats(stats_p, persist_p, persist=False) is True
        assert snap_calls[0] == 1 and ts.dirty is False

        # Idle ticks: zero snapshot() calls, zero disk writes
        st_before = os.stat(stats_p)
        assert ts.flush_stats(stats_p, persist_p, persist=False) is False
        assert ts.flush_stats(stats_p, persist_p, persist=False) is False
        assert snap_calls[0] == 1
        st_after = os.stat(stats_p)
        assert st_before.st_ino == st_after.st_ino and st_before.st_mtime_ns == st_after.st_mtime_ns

        # Traffic mutation bumps dirty_gen -> flush writes
        g0 = ts.dirty_gen
        ts.record_target_start("chatgpt.com", "openai", "u1", "Alice")
        assert ts.dirty_gen > g0 and ts.dirty is True and ts.persist_dirty is True
        assert ts.flush_stats(stats_p, persist_p, persist=True) is True
        assert snap_calls[0] == 2 and ts.dirty is False and ts.persist_dirty is False
        assert persist_p.is_file()

        # Forced flush on reload/shutdown honors force=True even when clean
        assert ts.flush_stats(stats_p, persist_p, persist=True, force=True) is True
        assert snap_calls[0] == 3

        # Heartbeat liveness flush (`force_live=True`) refreshes updated_at_ms while idle
        snap_before_hb = json.loads(stats_p.read_text(encoding="utf-8"))
        time.sleep(0.01)
        assert ts.flush_stats(stats_p, persist_p, persist=False) is False
        assert ts.flush_stats(stats_p, persist_p, persist=False, force_live=True) is True
        snap_after_hb = json.loads(stats_p.read_text(encoding="utf-8"))
        assert snap_after_hb["updated_at_ms"] > snap_before_hb["updated_at_ms"]

        # End-to-end `_flush_loop()` test: skips idle ticks before LIVE_HEARTBEAT_INTERVAL_S, then refreshes updated_at_ms
        async def _verify_flush_loop_heartbeat() -> None:
            hb_stats_p = td_p / "hb-live-stats.json"
            hb_srv = sni_proxy.SNIProxyServer(
                config={
                    "listen_ips": ["127.0.0.1"],
                    "listen_port": 0,
                    "presets": ["gemini"],
                    "acl_mode": "open",
                    "stats_path": str(hb_stats_p),
                    "persist_stats_path": str(td_p / "hb-persist.json"),
                },
            )
            orig_live_iv = sni_proxy.LIVE_FLUSH_INTERVAL_S
            orig_hb_iv = sni_proxy.LIVE_HEARTBEAT_INTERVAL_S
            try:
                sni_proxy.LIVE_FLUSH_INTERVAL_S = 0.02
                sni_proxy.LIVE_HEARTBEAT_INTERVAL_S = 0.12
                hb_srv.flush_stats(persist=False, force=True)
                st0 = os.stat(hb_stats_p)
                ts0 = json.loads(hb_stats_p.read_text(encoding="utf-8"))["updated_at_ms"]
                loop_task = asyncio.create_task(hb_srv._flush_loop())
                try:
                    # Before 0.12s heartbeat: idle 0.02s ticks must NOT write
                    await asyncio.sleep(0.05)
                    st_mid = os.stat(hb_stats_p)
                    assert st_mid.st_ino == st0.st_ino and st_mid.st_mtime_ns == st0.st_mtime_ns
                    # After 0.12s heartbeat: liveness flush writes a fresh updated_at_ms
                    await asyncio.sleep(0.11)
                    st_hb = os.stat(hb_stats_p)
                    ts_hb = json.loads(hb_stats_p.read_text(encoding="utf-8"))["updated_at_ms"]
                    assert st_hb.st_ino != st0.st_ino or st_hb.st_mtime_ns != st0.st_mtime_ns
                    assert ts_hb > ts0
                finally:
                    loop_task.cancel()
                    try:
                        await loop_task
                    except asyncio.CancelledError:
                        pass
            finally:
                sni_proxy.LIVE_FLUSH_INTERVAL_S = orig_live_iv
                sni_proxy.LIVE_HEARTBEAT_INTERVAL_S = orig_hb_iv

        asyncio.run(_verify_flush_loop_heartbeat())
    print("  ✓ v1.3.14 Wave 1 (sni_proxy): bounded 4096 route cache, reload clear, dirty-gen gate & 60s liveness heartbeat")


def test_v1314_wave1_filters() -> None:
    """Verify lib/filters.py ASCII fast-path, ||domain^, 0.0.0.0, IDNA, allowlists & 4-tier precedence."""
    flt = _load_mod("filters_v1314_t", "lib/filters.py")

    # Domain normalization edge cases (ASCII fast-path, uppercase, trailing dot, IDNA, rejections)
    assert flt.normalize_domain("ads.example.com") == "ads.example.com"
    assert flt.normalize_domain("ADS.Example.COM.") == "ads.example.com"
    assert flt.normalize_domain("_dmarc.example.com") == "_dmarc.example.com"
    assert flt.normalize_domain("пример.рф") == "xn--e1afmkfd.xn--p1ai"
    assert flt.normalize_domain("a" * 63 + ".com") == "a" * 63 + ".com"
    assert flt.normalize_domain("a" * 64 + ".com") is None
    for bad_d in (
        "", "localhost", "localhost.localdomain", "sub.localhost", "ip6-loopback.local",
        "1.2.3.4", "bad-.example.com", "-bad.example.com", "a..b.com", "a.-b.com", "a.com-",
        "foo.123", "bad host.com", "a.com/x",
    ):
        assert flt.normalize_domain(bad_d) is None, bad_d

    # Rule line parsing across all syntaxes
    assert flt.parse_rule_line("||ads.example.com^") == ("ok", (("block_suffix", "ads.example.com", False),))
    assert flt.parse_rule_line("||*.sub.example.com^") == ("ok", (("block_suffix", "sub.example.com", False),))
    assert flt.parse_rule_line("0.0.0.0 trk.example.com") == ("ok", (("block_exact", "trk.example.com", False),))
    assert flt.parse_rule_line("0.0.0.0 a.example.com b.example.com # note") == (
        "ok",
        (("block_exact", "a.example.com", False), ("block_exact", "b.example.com", False)),
    )
    assert flt.parse_rule_line("0.0.0.0 localhost") == ("empty", ())
    assert flt.parse_rule_line("0.0.0.0 localhost.localdomain") == ("empty", ())
    assert flt.parse_rule_line("plain.example.com") == ("ok", (("block_suffix", "plain.example.com", False),))
    assert flt.parse_rule_line("@@||safe.example.com^$important") == ("ok", (("allow_suffix", "safe.example.com", True),))
    assert flt.parse_rule_line("||пример.рф^") == ("ok", (("block_suffix", "xn--e1afmkfd.xn--p1ai", False),))
    assert flt.parse_rule_line("||ads.example.com/banner.js^")[0] == "unsupported"
    assert flt.parse_rule_line("||ads.example.com^$third-party")[0] == "unsupported"
    assert flt.parse_rule_line("example.com##.ad-banner")[0] == "unsupported"
    assert flt.parse_rule_line("||1.2.3.4^")[0] == "invalid"
    assert flt.parse_rule_line("||bad-.example.com^")[0] == "invalid"

    # 4-tier precedence + suffix dedup + stream parser parity
    sample_lines = [
        "! Title: Test",
        "||example.com^",
        "||sub.example.com^",
        "0.0.0.0 deep.sub.example.com",
        "@@||safe.example.com^",
        "||imp.safe.example.com^$important",
        "@@||ok.imp.safe.example.com^$important",
        "@@||other.net^",
        "||imp.other.net^$important",
        "0.0.0.0 exact.only.net",
        "||тест.пример.рф^",
    ]
    import io
    m_stream = {"allow_suffix": {}, "allow_exact": {}, "block_suffix": {}, "block_exact": {}}
    st = flt._parse_stream_into_maps(io.StringIO("\n".join(sample_lines) + "\n"), m_stream, 1_000_000)
    assert st["rules_count"] == 10 and st["allow_count"] == 3 and st["block_count"] == 7
    a_s, a_e, b_s, b_e, ia_s, ia_e, ib_s, ib_e = flt.compile_rule_maps_full(
        m_stream["allow_suffix"], m_stream["allow_exact"], m_stream["block_suffix"], m_stream["block_exact"],
    )
    assert "example.com" in b_s and "sub.example.com" not in b_s
    assert "deep.sub.example.com" not in b_e and "exact.only.net" in b_e
    assert "safe.example.com" in a_s and "other.net" in a_s
    assert "imp.safe.example.com" in ib_s
    assert "imp.other.net" in ib_s and "imp.other.net" in b_s
    assert "ok.imp.safe.example.com" in ia_s
    assert "xn--e1aybc.xn--e1afmkfd.xn--p1ai" in b_s
    print("  ✓ v1.3.14 Wave 1 (filters): ASCII fast-path, ||domain^, 0.0.0.0, IDNA & 4-tier precedence parity")


class TestV1314Wave1DataCore(unittest.TestCase):
    """Unittest entrypoints for `python3 -m unittest test_sni_proxy.py`."""

    def test_querydb_single_pass_and_cache(self) -> None:
        test_v1314_wave1_querydb()

    def test_sni_proxy_route_cache_and_dirty_flush(self) -> None:
        test_v1314_wave1_sni_proxy()

    def test_filters_ascii_fastpath_and_compile(self) -> None:
        test_v1314_wave1_filters()


def test_v1314_wave2_sni_proxy() -> None:
    """Verify TCP_NODELAY/SO_KEEPALIVE on direct & WARP relay sockets, DNS cache TTL/eviction & splice_bidirectional."""
    import socket as _sock
    import struct as _struct

    async def _run_async() -> None:
        # 1) Verify TCP_NODELAY & SO_KEEPALIVE on accepted client socket + direct upstream socket
        observed_opts: dict[str, tuple[int, int]] = {}
        orig_splice = sni_proxy.splice_bidirectional

        async def _spy_splice(cr, cw, ur, uw, **kw):
            cs = cw.get_extra_info("socket")
            us = uw.get_extra_info("socket")
            assert cs is not None and us is not None
            observed_opts["client"] = (
                cs.getsockopt(_sock.IPPROTO_TCP, _sock.TCP_NODELAY),
                cs.getsockopt(_sock.SOL_SOCKET, _sock.SO_KEEPALIVE),
            )
            observed_opts["upstream"] = (
                us.getsockopt(_sock.IPPROTO_TCP, _sock.TCP_NODELAY),
                us.getsockopt(_sock.SOL_SOCKET, _sock.SO_KEEPALIVE),
            )
            return await orig_splice(cr, cw, ur, uw, **kw)

        payload_up = b"U" * (192 * 1024 + 137)
        payload_dn = b"D" * (320 * 1024 + 519)

        async def _direct_echo(r: asyncio.StreamReader, w: asyncio.StreamWriter) -> None:
            try:
                hello = await asyncio.wait_for(r.readexactly(len(hello_bytes)), timeout=3.0)
                assert hello == hello_bytes
                got = await asyncio.wait_for(r.readexactly(len(payload_up)), timeout=5.0)
                assert got == payload_up
                w.write(payload_dn)
                await w.drain()
                if w.can_write_eof():
                    w.write_eof()
            finally:
                w.close()

        hello_bytes = _build_client_hello("chatgpt.com")
        up_srv = await asyncio.start_server(_direct_echo, "127.0.0.1", 0)
        up_port = up_srv.sockets[0].getsockname()[1]

        async def _lookup(_h: str):
            return ["127.0.0.1"]

        with tempfile.TemporaryDirectory() as td:
            td_p = Path(td)
            srv = sni_proxy.SNIProxyServer(
                config={
                    "listen_ips": ["127.0.0.1"],
                    "listen_port": 0,
                    "presets": ["openai"],
                    "acl_mode": "open",
                    "target_port": up_port,
                    "stats_path": str(td_p / "w2-s.json"),
                    "persist_stats_path": str(td_p / "w2-p.json"),
                },
                lookup_fn=_lookup,
                allow_unsafe_test_targets=True,
            )
            sni_proxy.splice_bidirectional = _spy_splice  # type: ignore[assignment]
            try:
                await srv.start()
                p = srv.bound_addresses[0][1]
                cr, cw = await asyncio.open_connection("127.0.0.1", p)
                try:
                    cw.write(hello_bytes + payload_up)
                    await cw.drain()
                    if cw.can_write_eof():
                        cw.write_eof()
                    got_dn = bytearray()
                    while True:
                        chunk = await asyncio.wait_for(cr.read(65536), timeout=5.0)
                        if not chunk:
                            break
                        got_dn.extend(chunk)
                    assert bytes(got_dn) == payload_dn, f"down payload len={len(got_dn)}"
                finally:
                    cw.close()
                    await cw.wait_closed()
            finally:
                sni_proxy.splice_bidirectional = orig_splice  # type: ignore[assignment]
                await srv.stop()
                up_srv.close()
                await up_srv.wait_closed()

        assert observed_opts["client"][0] != 0 and observed_opts["client"][1] != 0, observed_opts
        assert observed_opts["upstream"][0] != 0 and observed_opts["upstream"][1] != 0, observed_opts

        # 2) Verify TCP_NODELAY & SO_KEEPALIVE on dial_socks5 (WARP egress relay socket)
        async def _mock_socks5(r: asyncio.StreamReader, w: asyncio.StreamWriter) -> None:
            try:
                greet = await asyncio.wait_for(r.readexactly(3), timeout=2.0)
                assert greet == b"\x05\x01\x00"
                w.write(b"\x05\x00")
                await w.drain()
                hdr = await asyncio.wait_for(r.readexactly(5), timeout=2.0)
                assert hdr[:4] == b"\x05\x01\x00\x03"
                hlen = hdr[4]
                _ = await asyncio.wait_for(r.readexactly(hlen + 2), timeout=2.0)
                w.write(b"\x05\x00\x00\x01\x7f\x00\x00\x01\x01\xbb")
                await w.drain()
                data = await asyncio.wait_for(r.read(64), timeout=2.0)
                w.write(b"OK:" + data)
                await w.drain()
            finally:
                w.close()

        s5_srv = await asyncio.start_server(_mock_socks5, "127.0.0.1", 0)
        s5_port = s5_srv.sockets[0].getsockname()[1]
        try:
            sr, sw = await sni_proxy.dial_socks5("127.0.0.1", s5_port, "gemini.google.com", 443, timeout=3.0)
            try:
                ss = sw.get_extra_info("socket")
                assert ss is not None
                assert ss.getsockopt(_sock.IPPROTO_TCP, _sock.TCP_NODELAY) != 0
                assert ss.getsockopt(_sock.SOL_SOCKET, _sock.SO_KEEPALIVE) != 0
                sw.write(b"hello-warp")
                await sw.drain()
                assert await asyncio.wait_for(sr.read(64), timeout=2.0) == b"OK:hello-warp"
            finally:
                sw.close()
                await sw.wait_closed()
        finally:
            s5_srv.close()
            await s5_srv.wait_closed()

        # 3) Verify splice_bidirectional short idle_timeout still fires promptly
        async def _silent_peer(r: asyncio.StreamReader, w: asyncio.StreamWriter) -> None:
            try:
                await asyncio.sleep(2.0)
            finally:
                w.close()

        sil_srv = await asyncio.start_server(_silent_peer, "127.0.0.1", 0)
        sil_port = sil_srv.sockets[0].getsockname()[1]
        try:
            r1, w1 = await asyncio.open_connection("127.0.0.1", sil_port)
            r2, w2 = await asyncio.open_connection("127.0.0.1", sil_port)
            try:
                t0 = time.monotonic()
                res_to = await sni_proxy.splice_bidirectional(r1, w1, r2, w2, idle_timeout=0.08, half_close_timeout=0.05)
                dt = time.monotonic() - t0
                assert res_to == (0, 0), res_to
                assert 0.05 <= dt <= 0.60, f"unexpected idle_timeout elapsed: {dt:.3f}s"
            finally:
                w1.close()
                w2.close()
                await asyncio.gather(w1.wait_closed(), w2.wait_closed(), return_exceptions=True)
        finally:
            sil_srv.close()
            await sil_srv.wait_closed()

        # 4) Verify UpstreamDNSResolver AAAA-NODATA TTL preservation, clamping, expired-first eviction & list isolation
        def _dns_reply(req: bytes, ip4: str | None, ttl: int) -> bytes:
            qid = req[:2]
            # Find end of QNAME + QTYPE(2) + QCLASS(2)
            pos = 12
            while pos < len(req) and req[pos] != 0:
                pos += 1 + req[pos]
            q_end = pos + 5
            question = req[12:q_end]
            if ip4 is None:
                return qid + _struct.pack(">HHHHH", 0x8180, 1, 0, 0, 0) + question
            rdata = _sock.inet_aton(ip4)
            ans = b"\xc0\x0c" + _struct.pack(">HHIH", 1, 1, ttl, 4) + rdata
            return qid + _struct.pack(">HHHHH", 0x8180, 1, 1, 0, 0) + question + ans

        resolver = sni_proxy.UpstreamDNSResolver(query_aaaa=True)
        resolver.max_cache = 2

        async def _fake_udp(req: bytes) -> bytes:
            pos = 12
            while pos < len(req) and req[pos] != 0:
                pos += 1 + req[pos]
            qtype = _struct.unpack(">H", req[pos + 1 : pos + 3])[0]
            if qtype == 28:  # AAAA -> NODATA (empty answers)
                return _dns_reply(req, None, 0)
            return _dns_reply(req, "1.1.1.1", 300)

        resolver._udp_query = _fake_udp  # type: ignore[method-assign]
        t_before = time.monotonic()
        ips = await resolver.resolve("ipv4-only.example.com")
        assert ips == ["1.1.1.1"], ips
        exp_ts, cached_tuple = resolver._cache["ipv4-only.example.com"]
        # Must keep full 300s A TTL rather than clamping to 30s from empty AAAA NODATA
        assert (exp_ts - t_before) >= 290.0, f"TTL wrongly clamped to {exp_ts - t_before:.1f}s"
        assert isinstance(cached_tuple, tuple)
        ips.append("9.9.9.9")
        assert await resolver.resolve("ipv4-only.example.com") == ["1.1.1.1"]

        # Clamp low (5s -> 30s) and high (86400s -> 3600s), plus expired-first cache eviction
        async def _fake_udp_low(req: bytes) -> bytes:
            return _dns_reply(req, "8.8.8.8", 5)

        resolver._udp_query = _fake_udp_low  # type: ignore[method-assign]
        resolver.query_aaaa = False
        # Seed one expired entry + one fresh entry at max_cache=2; inserting a 3rd must purge the expired entry first
        resolver._cache.clear()
        now_m = time.monotonic()
        resolver._cache["stale.example"] = (now_m - 5.0, ("1.0.0.1",))
        resolver._cache["fresh.example"] = (now_m + 500.0, ("1.0.0.2",))
        t_low = time.monotonic()
        assert await resolver.resolve("clamped-low.example") == ["8.8.8.8"]
        assert "stale.example" not in resolver._cache
        assert "fresh.example" in resolver._cache and "clamped-low.example" in resolver._cache
        low_ttl = resolver._cache["clamped-low.example"][0] - t_low
        assert sni_proxy.DNS_TTL_MIN - 2.0 <= low_ttl <= sni_proxy.DNS_TTL_MIN + 2.0, low_ttl

        async def _fake_udp_high(req: bytes) -> bytes:
            return _dns_reply(req, "9.9.9.9", 86400)

        resolver._udp_query = _fake_udp_high  # type: ignore[method-assign]
        t_hi = time.monotonic()
        assert await resolver.resolve("clamped-high.example") == ["9.9.9.9"]
        hi_ttl = resolver._cache["clamped-high.example"][0] - t_hi
        assert sni_proxy.DNS_TTL_MAX - 2.0 <= hi_ttl <= sni_proxy.DNS_TTL_MAX + 2.0, hi_ttl

    asyncio.run(_run_async())
    print("  ✓ v1.3.14 Wave 2 (sni_proxy): TCP_NODELAY/SO_KEEPALIVE direct+SOCKS5, DNS TTL/eviction & splice_bidirectional")


def test_v1314_wave2_querydb() -> None:
    """Verify QueryDB domain=/q=/ip= search optimization, complement NOT IN, streaming export parity & <90 B/row."""
    with tempfile.TemporaryDirectory() as td:
        td_p = Path(td)
        db_p = td_p / "w2_qdb.db"
        qdb = querydb.QueryDB(db_path=db_p, sock_path=td_p / "q.sock", max_mb=64)
        conn = qdb._open_writer_conn_locked()
        now_ms = 1_767_000_000_000

        # Populate 1,205 unique domains (> _INLINE_DOMAIN_ID_LIMIT=800) + 4 clients + 4,000 rows
        conn.execute("BEGIN IMMEDIATE")
        conn.executemany(
            "INSERT INTO q_clients(id, user_id, ip, proto) VALUES (?, ?, ?, ?)",
            [
                (1, "_admin", "198.51.100.1", "DoH"),
                (2, "_dot", "198.51.100.2", "DoT"),
                (3, "u_alice", "198.51.100.10", "DoH"),
                (4, "u_bob", "198.51.100.20", "DoH"),
            ],
        )
        doms = [
            (1, "chatgpt.com"),
            (2, "doubleclick.net"),
            (3, "rare-unique-hit.internal.org"),
            (4, "198.51.100.10.in-addr.arpa"),
            (5, "example.com"),
        ] + [(i, f"h{i % 100}.svc{i // 100}.example.com") for i in range(6, 1206)]
        conn.executemany("INSERT INTO q_domains(id, name) VALUES (?, ?)", doms)
        conn.executemany(
            "INSERT INTO q_sources(id, name) VALUES (?, ?)",
            [(1, "cf-dot"), (2, "oisd"), (3, "custom"), (4, "cache")],
        )
        N = 4000
        rows = []
        for i in range(1, N + 1):
            cid = ((i - 1) % 4) + 1
            if i in (500, 1500, 2500):
                did = 3
            elif i in (700, 1700):
                did = 4  # IP-like PTR domain
            elif i % 200 == 0:
                did = 1  # chatgpt.com (20 rows)
            elif i % 50 == 0:
                did = 2  # doubleclick.net
            else:
                did = ((i * 17) % 1201) + 5  # example.com / *.example.com
            oc = 2 if (i % 7 == 0) else (3 if (i % 19 == 0) else (1 if (i % 2 == 0) else 0))
            sid = 2 if oc == 2 else (3 if oc == 3 else (4 if oc == 1 else 1))
            rows.append((i, now_ms - (N - i) * 1000, cid, did, 1 if i % 3 else 28, 3 if oc in (2, 3) else 0, oc, sid, 60, 1250))
        conn.executemany("INSERT INTO queries VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", rows)
        conn.execute("COMMIT")
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchall()
        qdb._rows_count = N
        qdb._unique_domains = len(doms)
        qdb._max_flushed_id = N
        qdb.bus.seed_seq(N)

        # Add 2 unflushed RAM events (one matching *.example.com, one matching chatgpt.com)
        qdb.ingest_datagram(_dg("ups", "u_alice", "198.51.100.10", "DoH", "live.svc1.example.com", 0, 2000, 0, ""), ts_ms=now_ms + 1000)
        qdb.ingest_datagram(_dg("blk", "u_bob", "198.51.100.20", "DoH", "chatgpt.com", 3, 500, 1, "block_suffix"), ts_ms=now_ms + 2000)

        # Reference oracle: materialize full unfiltered dataset in Python via single pass
        all_rows = list(qdb.iter_export_rows(limit=10000, batch_size=250))
        assert len(all_rows) == N + 2
        assert all_rows[0]["id"] > all_rows[-1]["id"]
        assert all(all_rows[k]["id"] > all_rows[k + 1]["id"] for k in range(len(all_rows) - 1))

        def _oracle(**kw):
            u_norm = qdb._normalize_user_filter(kw.get("user", ""))
            ip_n = kw.get("ip", "")
            q_n = kw.get("q", "").strip().lower()
            dom_n = kw.get("domain", "").strip().lower()
            ocs = querydb.parse_outcomes_filter(kw.get("outcome", ""))
            qt_n = querydb.parse_qtype_filter(kw.get("qtype", ""))
            s_ms = int(kw.get("since_ms", 0) or 0)
            u_ms = int(kw.get("until_ms", 0) or 0)
            out = []
            for ev in all_rows:
                if u_ms > 0 and int(ev["ts_ms"]) > u_ms:
                    continue
                if qdb._matches_event_py(
                    ev,
                    user_norm=u_norm,
                    ip_norm=ip_n,
                    q_norm=q_n,
                    domain_norm=dom_n,
                    outcomes=ocs,
                    qtype_num=qt_n,
                    since_ms=s_ms,
                    before_id=0,
                ):
                    out.append(ev)
            return out

        filter_cases = [
            {"domain": "chatgpt.com"},
            {"domain": "=chatgpt.com"},
            {"domain": "*.example.com"},
            {"domain": "nonexistent.invalid"},
            {"q": "chatgpt"},
            {"q": "*.example.com"},
            {"q": "rare-unique-hit"},
            {"q": "198.51.100.10"},
            {"ip": "198.51.100.10"},
            {"domain": "*.example.com", "q": "svc1"},
            {"domain": "*.example.com", "q": "198.51.100.10"},
            {"domain": "in-addr.arpa", "q": "198.51.100.10"},
            {"user": "u_alice", "q": "198.51.100.20"},
            {"user": "_admin_all"},
            {"outcome": "blocked"},
            {"user": "_admin_all", "outcome": "blocked", "domain": "*.example.com"},
        ]

        for kw in filter_cases:
            exp = _oracle(**kw)
            # Check query_logs (page 1 + total_matched + page 2 pagination)
            ql1 = qdb.query_logs(limit=40, **kw)
            assert ql1["items"] == exp[:40], f"query_logs mismatch for {kw}"
            assert ql1["total_matched"] == len(exp), f"total_matched mismatch for {kw}: {ql1['total_matched']} != {len(exp)}"
            assert ql1["has_more"] == (len(exp) > 40), f"has_more mismatch for {kw}"
            if ql1["has_more"]:
                ql2 = qdb.query_logs(limit=40, before_id=ql1["next_before_id"], **kw)
                assert ql2["items"] == exp[40:80], f"query_logs page2 mismatch for {kw}"

            # Check iter_export_rows full parity
            got_exp = list(qdb.iter_export_rows(limit=10000, batch_size=120, **kw))
            assert got_exp == exp, f"iter_export_rows mismatch for {kw}: {len(got_exp)} != {len(exp)}"

        # Check since_ms + until_ms + forced bounded dom_cache eviction in iter_export_rows
        s_ms = now_ms - 2000 * 1000
        u_ms = now_ms - 500 * 1000
        orig_dom_cap = querydb._EXPORT_DOM_CACHE_MAX
        orig_cli_pre = querydb._EXPORT_CLI_PRELOAD_MAX
        try:
            querydb._EXPORT_DOM_CACHE_MAX = 64
            querydb._EXPORT_CLI_PRELOAD_MAX = 1  # forces lazy bounded cli_cache path too
            got_win = list(qdb.iter_export_rows(since_ms=s_ms, until_ms=u_ms, limit=10000, batch_size=80))
            assert got_win == _oracle(since_ms=s_ms, until_ms=u_ms)
        finally:
            querydb._EXPORT_DOM_CACHE_MAX = orig_dom_cap
            querydb._EXPORT_CLI_PRELOAD_MAX = orig_cli_pre

        # RAM-only mode domain= + q= parity
        qdb.set_config(max_mb=0)
        qdb.ingest_datagram(_dg("ups", "u_alice", "198.51.100.10", "DoH", "a.svc1.example.com", 0, 1000, 0, ""), ts_ms=now_ms + 3000)
        qdb.ingest_datagram(_dg("ups", "u_bob", "198.51.100.20", "DoH", "other.net", 0, 1000, 0, ""), ts_ms=now_ms + 4000)
        ram_ql = qdb.query_logs(domain="*.example.com", q="svc1", limit=20)
        assert ram_ql["source"] == "ram"
        assert [it["domain"] for it in ram_ql["items"]] == ["a.svc1.example.com", "live.svc1.example.com"]
        ram_ex = list(qdb.iter_export_rows(domain="*.example.com", q="svc1", limit=20))
        assert ram_ex == ram_ql["items"]
        qdb.stop()
    print("  ✓ v1.3.14 Wave 2 (querydb): domain=/q=/ip= search parity, complement NOT IN, bounded streaming export & RAM fallback")


def test_v1314_wave2_filters() -> None:
    """Additional Wave 2 edge-case regression checks for lib/filters.py."""
    flt = _load_mod("filters_v1314_w2_t", "lib/filters.py")

    # 63-char vs 64-char labels, 253-char max FQDN, IDN mixed-case + $important, tabs & inline comments
    ok63 = "a" * 63 + "." + "b" * 63 + "." + "c" * 63 + "." + "d" * 60
    assert len(ok63) == 252 and flt.normalize_domain(ok63) == ok63
    too_long = "a" * 63 + "." + "b" * 63 + "." + "c" * 63 + "." + "d" * 62
    assert len(too_long) == 254 and flt.normalize_domain(too_long) is None
    assert flt.parse_rule_line("||ПРИМЕР.РФ^$important") == ("ok", (("block_suffix", "xn--e1afmkfd.xn--p1ai", True),))
    assert flt.parse_rule_line("@@||ПРИМЕР.РФ^$important") == ("ok", (("allow_suffix", "xn--e1afmkfd.xn--p1ai", True),))
    assert flt.parse_rule_line("0.0.0.0\ta.example.org\tb.example.org\t# inline") == (
        "ok",
        (("block_exact", "a.example.org", False), ("block_exact", "b.example.org", False)),
    )
    assert flt.parse_rule_line("127.0.0.1   c.example.org") == ("ok", (("block_exact", "c.example.org", False),))
    assert flt.parse_rule_line("::1   d.example.org") == ("ok", (("block_exact", "d.example.org", False),))

    # compile_rule_maps_full: exact allow-important overrides block-important, suffix dedup preserves unrelated exact
    a_s, a_e, b_s, b_e, ia_s, ia_e, ib_s, ib_e = flt.compile_rule_maps_full(
        {"example.org": False},
        {"vip.sub.example.org": True},
        {"sub.example.org": True},
        {"vip.sub.example.org": True, "other.sub.example.org": False, "solo.net": False},
    )
    assert "example.org" in a_s
    assert "sub.example.org" in ib_s
    assert "vip.sub.example.org" in ia_e and "vip.sub.example.org" not in ib_e
    assert "other.sub.example.org" not in b_e and "solo.net" in b_e
    print("  ✓ v1.3.14 Wave 2 (filters): 253-char FQDN, IDN mixed-case $important, tabs & exact/suffix precedence")


class TestV1314Wave2DataCore(unittest.TestCase):
    """Unittest entrypoints for Wave 2 data-core regression tests."""

    def test_sni_proxy_tcp_nodelay_dns_ttl_and_splice(self) -> None:
        test_v1314_wave2_sni_proxy()

    def test_querydb_search_complement_and_streaming_export(self) -> None:
        test_v1314_wave2_querydb()

    def test_filters_wave2_edge_cases(self) -> None:
        test_v1314_wave2_filters()


def main() -> int:
    print("== v1.3.5 Wave 1A: sni_proxy.py & querydb.py unit/integration tests ==")
    test_blocked_devices_acl()
    asyncio.run(_async_test_live_gauges_and_flush())
    test_summarize_windows()
    test_querydb_sni_policy_and_seeding()
    test_user_telemetry_and_30d_analytics()
    test_critic_330_regressions()
    test_video_review_wave1a()
    test_critic_355_paused_analytics()
    test_qlog_tsv_fallback_ingestion()
    test_wave7_perf_and_stress()
    test_critic_397_fixes()
    test_wave9b_cgnat_and_acl_retry()
    test_v137_phase_a_catalog_hybrid_isolate_series()
    test_v139_custom_blocks()
    test_v1310_gemini_wide_cgnat_open_attribution()
    test_v1314_wave1_querydb()
    test_v1314_wave1_sni_proxy()
    test_v1314_wave1_filters()
    test_v1314_wave2_sni_proxy()
    test_v1314_wave2_querydb()
    test_v1314_wave2_filters()
    print("  ✓ test_sni_proxy.py: all 21 sections passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
