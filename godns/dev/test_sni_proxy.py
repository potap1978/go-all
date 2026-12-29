#!/usr/bin/env python3
"""Standalone unit & integration tests for goDNS Pro v1.3.5 Wave 1A:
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
import time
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
        t_ram2 = qdb.user_telemetry()
        assert t_ram1 is t_ram2, "expected 0.5s micro-cache hit on identical (bus.seq, clear_gen)"
        assert t_ram1["u_ram"]["windows"]["1h"] == {"queries": 1, "blocked": 0, "sni_queries": 1, "paused": 0}
        assert t_ram1["u_ram"]["last_domain"] == "claude.ai"
        # New query immediately busts micro-cache (bus.seq incremented)
        qdb.ingest_datagram(_dg("self", "u_ram", "198.51.100.77", "DoH", "doubleclick.net", 3, 500, 1, "oisd"), ts_ms=live_now + 100)
        t_ram3 = qdb.user_telemetry()
        assert t_ram3 is not t_ram1 and t_ram3["u_ram"]["windows"]["1h"] == {"queries": 2, "blocked": 1, "sni_queries": 1, "paused": 0}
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
    print("  ✓ test_sni_proxy.py: all 8 sections passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
