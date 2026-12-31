#!/usr/bin/env bash
# goDNS — Copyright (c) 2026 potap1978. All rights reserved.
#
# Sandboxed unit & integration test suite for the goDNS pro Zero-MITM SNI Proxy:
#   1. sni_catalog.py: curated presets, strict validator, exclude-wins matcher & CLI --compile
#   2. sni_proxy.py: ClientHello parser (fragmented, ALPN/ECH, RFC 8446 duplicate rejection),
#      PROXYv2 IPv4/IPv6/mapped encoder, strict SSRF & :443 lock, fail-closed ClientACL,
#      DNS anti-spoofing & cancellation-safe coalescing, own-SNI/direct/SOCKS5 relay & accounting
#   3. querydb.py: OUTCOME_SNI_PROXY=7 mapping & zero-race authorized_clients.json Auto-ACL
#   4. server.py: GET /api/sni/status (zero forks), POST /api/sni/config (auth/CSRF/validation/409/rollback),
#      POST /api/sni/test (local-only, zero SSRF)
#   5. lib/ipmap.py: godns-sni / sni_proxy.py on :443 attributed as `ours` ("goDNS pro (SNI Proxy)")

set -u
REPO="$(cd "$(dirname "$0")" && pwd)"
WORK="$(mktemp -d "${TMPDIR:-/tmp}/godns-test-sni.XXXXXX")"
trap 'rm -rf "$WORK"' EXIT

# Guard #32: sandbox every live state/config path BEFORE sourcing anything
export GODNS_ETC="$WORK/etc"
export GODNS_DIR="$WORK/opt"
export GODNS_CONFIG="$WORK/opt/config.json"
export GODNS_STATS_DIR="$WORK/var"
export GODNS_STATS_FILE="$WORK/var/stats.tsv"
export GODNS_USER_STATS_FILE="$WORK/var/user_stats.tsv"
export GODNS_FILTERS_ETC="$WORK/etc/filters"
export GODNS_FILTERS_VAR="$WORK/var/filters"
export DNSDIST_CONF="$WORK/etc/dnsdist.conf"
export GODNS_SNI_CONF="$WORK/etc/sni-config.json"
export GODNS_SNI_DOMAINS="$WORK/etc/sni-domains.list"
export GODNS_SNI_UFW_MARKER="$WORK/etc/.sni-ufw-udp443"
export GODNS_SNI_RUN_DIR="$WORK/run-sni"
export GODNS_SNI_STATS_FILE="$WORK/run-sni/stats.json"
export GODNS_SNI_PERSIST_STATS_FILE="$WORK/var/sni-stats.json"
export GODNS_SNI_AUTH_FILE="$WORK/run-sni/authorized_clients.json"

mkdir -p "$GODNS_ETC/webui" "$GODNS_DIR" "$GODNS_STATS_DIR" "$GODNS_FILTERS_ETC" "$GODNS_FILTERS_VAR" "$GODNS_SNI_RUN_DIR"

# Guard #7: stub system-mutating commands before any library sourcing
systemctl() { return 0; }
userdel() { return 0; }
useradd() { return 0; }
ufw() { return 0; }

pass=0
fail=0
ok()  { pass=$((pass + 1)); printf '  ✓ %s\n' "$1"; }
bad() { fail=$((fail + 1)); printf '  ✗ %s\n' "$1"; [ -n "${2:-}" ] && printf '    detail: %s\n' "$2"; }

echo "== 1. sni_catalog.py: presets, strict validation, exclusions & CLI --compile =="
if python3 - "$REPO" "$WORK" <<'PY1'
import json, os, subprocess, sys
from pathlib import Path

repo, work = Path(sys.argv[1]), Path(sys.argv[2])
sys.path.insert(0, str(repo / "godns-web"))
import sni_catalog as cat

assert len(cat.PRESET_ORDER) >= 5
for req_pid in ("gemini", "openai", "claude", "dev_ai", "media_work"):
    assert req_pid in cat.PRESET_ORDER, f"missing required preset {req_pid}"
total_rules = 0
for pid in cat.PRESET_ORDER:
    for d in cat.PRESETS[pid]["domains"]:
        assert cat.is_valid_domain_rule(d), f"invalid preset domain {pid}:{d}"
        total_rules += 1
assert total_rules >= 69, f"expected >= 69 preset rules, got {total_rules}"

m_all = cat.DomainMatcher(presets=cat.PRESET_ORDER)
assert m_all.match("gemini.google.com") == (True, "gemini")
assert m_all.match("antigravity.google") == (True, "gemini")
assert m_all.match("api.chatgpt.com") == (True, "openai")
assert m_all.match("claude.ai") == (True, "claude")
assert m_all.match("api.github.com") == (True, "dev_ai")
assert m_all.match("sub.api.github.com") == (False, "")
assert m_all.match("github.com") == (False, "")
assert m_all.match("open.spotify.com") == (True, "media_work")
assert m_all.match("www.google.com") == (False, "")
assert m_all.match("google.com") == (False, "")
assert m_all.match("youtube.com") == (False, "")

# Reject wildcards, paths, ports, spaces, CTLs, IPs, internal pseudo-TLDs
for bad_r in (
    "*.openai.com", "https://openai.com", "openai.com/x", "openai.com:443",
    "bad host.com", "openai.com\n", "1.2.3.4", "::1", "localhost",
    "a.localhost", "printer.local", "metadata.google.internal", "x.onion",
    "box.lan", "nas.home", "ad.corp", "wiki.intranet", "1.in-addr.arpa",
):
    assert not cat.is_valid_domain_rule(bad_r), f"expected invalid: {bad_r}"

# Exclusions always win
m_ex = cat.DomainMatcher(
    presets=["openai", "dev_ai"],
    custom_domains=["myai.example.org", "full:exact.example.net"],
    exclude_domains=["chatgpt.com", "full:api.github.com", "sub.openai.com"],
)
assert m_ex.match("openai.com") == (True, "openai")
assert m_ex.match("sub.openai.com") == (False, "")
assert m_ex.match("ws.chatgpt.com") == (False, "")
assert m_ex.match("api.github.com") == (False, "")
assert m_ex.match("myai.example.org") == (True, "custom")
assert m_ex.match("exact.example.net") == (True, "custom")
assert m_ex.match("sub.exact.example.net") == (False, "")

# CLI --compile + symlink refusal
cfg_p = work / "cat_cfg.json"
out_p = work / "cat_domains.list"
cfg_p.write_text(json.dumps({
    "presets": ["claude", "dev_ai"],
    "custom_domains": ["mytool.example.org"],
    "exclude_domains": ["intercom.io"],
}), encoding="utf-8")
res = subprocess.run(
    [sys.executable, str(repo / "godns-web" / "sni_catalog.py"),
     "--compile", "--config", str(cfg_p), "--out", str(out_p)],
    capture_output=True, text=True, check=True,
)
j = json.loads(res.stdout)
txt = out_p.read_text(encoding="utf-8")
assert j["ok"] is True and j["count"] >= 20
assert "claude.ai\n" in txt and "full:api.github.com\n" in txt and "intercom.io" not in txt

sym_p = work / "cat_sym.list"
sym_p.symlink_to(out_p)
try:
    cat.compile_from_config_file(cfg_p, sym_p)
    raise AssertionError("expected OSError on symlink out_path")
except OSError:
    pass
PY1
then
    ok "sni_catalog: >=5 presets (>=69 rules), strict validator, exclude-wins & CLI --compile passed"
else
    bad "sni_catalog tests failed"
fi

echo "== 2. sni_proxy.py: ClientHello, PROXYv2, SSRF, ACL, DNS anti-spoof, relay & stats =="
if python3 - "$REPO" "$WORK" <<'PY2'
import asyncio, ipaddress, json, os, socket, struct, sys, time
from pathlib import Path

repo, work = Path(sys.argv[1]), Path(sys.argv[2])
sys.path.insert(0, str(repo / "godns-web"))
import sni_proxy as sp

def encode_dns_name(name: str) -> bytes:
    return b"".join(bytes((len(p),)) + p.encode("ascii") for p in name.strip(".").split(".")) + b"\x00"

def make_hello(sni: str = "", alpn=None, ech: bool = False, split_records: int = 1,
               dup_ext: bool = False, dup_entry: bool = False) -> bytes:
    exts = bytearray()
    if sni:
        hb = sni.encode("ascii")
        entries = b"\x00" + struct.pack(">H", len(hb)) + hb
        if dup_entry:
            entries += b"\x00" + struct.pack(">H", len(hb)) + hb
        sni_body = struct.pack(">H", len(entries)) + entries
        ext_chunk = struct.pack(">HH", 0x0000, len(sni_body)) + sni_body
        exts += ext_chunk
        if dup_ext:
            exts += ext_chunk
    if alpn:
        ab = b"".join(bytes((len(p),)) + p.encode("ascii") for p in alpn)
        alpn_body = struct.pack(">H", len(ab)) + ab
        exts += struct.pack(">HH", 0x0010, len(alpn_body)) + alpn_body
    if ech:
        exts += struct.pack(">HH", 0xFE0D, 4) + b"\x00\x01\x02\x03"
    body = b"\x03\x03" + os.urandom(32) + b"\x00" + struct.pack(">HH", 2, 0x1301) + b"\x01\x00"
    if exts:
        body += struct.pack(">H", len(exts)) + exts
    hs = b"\x01" + len(body).to_bytes(3, "big") + body
    if split_records <= 1:
        return b"\x16\x03\x01" + struct.pack(">H", len(hs)) + hs
    step = max(1, len(hs) // split_records)
    return b"".join(b"\x16\x03\x01" + struct.pack(">H", len(hs[i:i+step])) + hs[i:i+step] for i in range(0, len(hs), step))

# ClientHello fragmented + ALPN/ECH + RFC 8446 duplicate rejection
info = sp.parse_client_hello(make_hello("ChatGPT.COM.", alpn=["h2", "http/1.1"], ech=True, split_records=4))
assert info and info.sni == "chatgpt.com" and info.alpn == ("h2", "http/1.1") and info.ech is True
for bad_h in (b"GET / HTTP/1.1\r\n\r\n", make_hello("openai.com", dup_ext=True), make_hello("openai.com", dup_entry=True)):
    try:
        sp.parse_client_hello(bad_h)
        raise AssertionError("expected InvalidClientHello")
    except sp.InvalidClientHello:
        pass

# PROXYv2 IPv4, ::ffff: unwrap & IPv6
pp4 = sp.build_proxy_v2_header("203.0.113.5", 54321, "83.141.80.142", 443)
assert len(pp4) == 28 and pp4[:14] == sp.PROXY_V2_SIG + b"\x21\x11"
assert sp.build_proxy_v2_header("::ffff:203.0.113.5", 54321, "::ffff:83.141.80.142", 443) == pp4
pp6 = sp.build_proxy_v2_header("2001:db8::1", 40000, "2001:db8::2", 443)
assert len(pp6) == 52 and pp6[:14] == sp.PROXY_V2_SIG + b"\x21\x21"

# SSRF filter
for fip in ("127.0.0.1", "::1", "::ffff:127.0.0.1", "10.0.0.1", "100.64.0.1", "198.18.0.1",
            "192.0.2.1", "fec0::1", "2001:20::1", "2002:7f00:1::1", "64:ff9b::127.0.0.1", "83.141.80.142"):
    assert sp.is_forbidden_ip(fip, ["83.141.80.142"]), f"must block {fip}"
assert not sp.is_forbidden_ip("104.18.32.47", ["83.141.80.142"])

# ClientACL: /0 rejected, NaN expiry rejected, corrupt/symlink fail-closed
acl_f = work / "proxy_acl.json"
acl_f.write_text(json.dumps({
    "clients": {
        "203.0.113.5/32": {"user_id": "u1", "user_name": "Alice", "expires_at": time.time() + 3600},
        "203.0.113.6/32": {"user_id": "u_nan", "user_name": "NaN", "expires_at": float("nan")},
    }
}), encoding="utf-8")
acl = sp.ClientACL(mode="authorized", authorized_path=acl_f, allow_cidrs=["203.0.113.5/0", "8.0.0.0/4"], allow_loopback=False)
assert acl.check("8.8.4.4") == (False, "", "")
assert acl.check("203.0.113.5") == (True, "u1", "Alice")
assert acl.check("203.0.113.6") == (False, "", "")
acl_f.write_text("{TRUNCATED", encoding="utf-8")
assert acl.check("203.0.113.5") == (False, "", "")

# DNS response anti-spoofing (question mismatch rejected, CNAME chain accepted, off-chain dropped)
tx = 0x1234
q_oa = encode_dns_name("openai.com") + struct.pack(">HH", 1, 1)
cn_t = encode_dns_name("edge.openai.net")
rr1 = encode_dns_name("openai.com") + struct.pack(">HHIH", 5, 1, 120, len(cn_t)) + cn_t
rr2 = encode_dns_name("edge.openai.net") + struct.pack(">HHIH", 1, 1, 90, 4) + socket.inet_aton("104.18.32.47")
rr3 = encode_dns_name("attacker.org") + struct.pack(">HHIH", 1, 1, 90, 4) + socket.inet_aton("1.2.3.4")
pkt = struct.pack(">HHHHHH", tx, 0x8180, 1, 3, 0, 0) + q_oa + rr1 + rr2 + rr3
ips_c, ttl_c, tc_c = sp._parse_dns_response(pkt, tx, "openai.com", 1)
assert ips_c == ["104.18.32.47"] and ttl_c == 90.0 and not tc_c
try:
    sp._parse_dns_response(pkt, tx, "other.com", 1)
    raise AssertionError("expected QNAME mismatch ValueError")
except ValueError:
    pass

async def _run_e2e():
    # Cancellation-safe DNS coalescing
    res = sp.UpstreamDNSResolver(query_aaaa=False)
    gate = asyncio.Event()
    async def _slow(h, qt):
        await gate.wait()
        return ["104.18.32.47"], 120.0
    res._query_qtype = _slow
    t1 = asyncio.create_task(res.resolve("openai.com"))
    await asyncio.sleep(0.01)
    t2 = asyncio.create_task(res.resolve("openai.com"))
    await asyncio.sleep(0.01)
    t1.cancel()
    try:
        await t1
    except asyncio.CancelledError:
        pass
    gate.set()
    assert (await asyncio.wait_for(t2, timeout=2.0)) == ["104.18.32.47"]

    # Own-SNI PROXYv2 + direct relay + SOCKS5 relay + accounting
    own_pkts = []
    async def _doh(r, w):
        own_pkts.append(await r.read(4096))
        w.write(b"DOH_OK"); await w.drain()
        w.close(); await w.wait_closed()
    doh_s = await asyncio.start_server(_doh, "127.0.0.1", 0)
    doh_p = doh_s.sockets[0].getsockname()[1]

    async def _tgt(r, w):
        _ = await r.read(4096)
        w.write(b"TGT_OK:" + b"A" * 120); await w.drain()
        w.close(); await w.wait_closed()
    tgt_s = await asyncio.start_server(_tgt, "127.0.0.1", 0)
    tgt_p = tgt_s.sockets[0].getsockname()[1]

    s5_seen = []
    async def _s5(r, w):
        g = await r.readexactly(2)
        await r.readexactly(g[1])
        w.write(b"\x05\x00"); await w.drain()
        assert (await r.readexactly(4)) == b"\x05\x01\x00\x03"
        hl = (await r.readexactly(1))[0]
        h = (await r.readexactly(hl)).decode("ascii")
        pt = struct.unpack(">H", await r.readexactly(2))[0]
        s5_seen.append((h, pt))
        w.write(b"\x05\x00\x00\x01\x00\x00\x00\x00\x00\x00"); await w.drain()
        tr, tw = await asyncio.open_connection("127.0.0.1", tgt_p)
        await sp.splice_bidirectional(r, w, tr, tw, idle_timeout=5.0, half_close_timeout=2.0)
    s5_s = await asyncio.start_server(_s5, "127.0.0.1", 0)
    s5_p = s5_s.sockets[0].getsockname()[1]

    acl_e2e = work / "e2e_acl.json"
    st_e2e = work / "e2e_stats.json"
    ps_e2e = work / "e2e_persist.json"
    acl_e2e.write_text(json.dumps({"clients": {"127.0.0.1/32": {"user_id": "u_vit", "user_name": "Vitaly", "expires_at": time.time() + 3600}}}), encoding="utf-8")

    srv = sp.SNIProxyServer(
        config={
            "listen_ips": ["127.0.0.1"], "listen_port": 0,
            "own_domain": "dns.example.org", "internal_doh_host": "127.0.0.1", "internal_doh_port": doh_p,
            "use_proxy_protocol": True, "proxy_protocol_src_ip": "",
            "presets": ["openai", "claude"], "acl_mode": "authorized", "authorized_clients_path": str(acl_e2e),
            "allow_loopback": False, "exit_mode": "direct", "warp_socks5": f"127.0.0.1:{s5_p}",
            "target_port": tgt_p, "stats_path": str(st_e2e), "persist_stats_path": str(ps_e2e),
        },
        lookup_fn=lambda h: asyncio.sleep(0, result=["127.0.0.1"]),
        allow_unsafe_test_targets=True,
    )
    await srv.start()
    pp = srv.bound_addresses[0][1]
    async def _dial(sni):
        r, w = await asyncio.open_connection("127.0.0.1", pp)
        w.write(make_hello(sni, alpn=["h2"])); await w.drain()
        if w.can_write_eof(): w.write_eof()
        d = await asyncio.wait_for(r.read(4096), timeout=3.0)
        w.close(); await w.wait_closed()
        return d
    try:
        assert (await _dial("dns.example.org")) == b"DOH_OK"
        assert own_pkts[0][:14] == sp.PROXY_V2_SIG + b"\x21\x11"
        assert (await _dial("www.google.com")) == b""
        assert b"TGT_OK:" in (await _dial("chatgpt.com"))
        srv.config["exit_mode"] = "warp"
        assert b"TGT_OK:" in (await _dial("claude.ai"))
        assert s5_seen[-1] == ("claude.ai", tgt_p)
        srv.flush_stats(persist=True)
        snap = json.loads(st_e2e.read_text(encoding="utf-8"))
        assert snap["conns_total"] == 2 and snap["own_conns_total"] == 1 and snap["bytes_down"] >= 240
        assert snap["by_client"][0]["user_id"] == "u_vit"
        assert len(snap["buckets_1m"]) == 60 and len(snap["buckets_30m"]) == 48
    finally:
        await srv.stop()
        for s in (doh_s, tgt_s, s5_s):
            s.close(); await s.wait_closed()

asyncio.run(_run_e2e())
PY2
then
    ok "sni_proxy: ClientHello, PROXYv2, SSRF, ACL, DNS anti-spoof/cancel, own/direct/SOCKS5 relay & stats passed"
else
    bad "sni_proxy tests failed"
fi

echo "== 3. querydb.py: OUTCOME_SNI_PROXY=7 & zero-race authorized_clients.json Auto-ACL =="
if python3 - "$REPO" "$WORK" <<'PY3'
import json, os, sys, time
from pathlib import Path

repo, work = Path(sys.argv[1]), Path(sys.argv[2])
sys.path.insert(0, str(repo / "godns-web"))
import querydb as qdb_mod

# 3a. Outcome constants & filter aliases
assert qdb_mod.OUTCOME_SNI_PROXY == 7
assert qdb_mod.OUTCOME_NAMES[7] == "sni_proxy"
assert qdb_mod.OUTCOME_FILTER_ALIASES["sni"] == (7,)
assert qdb_mod.OUTCOME_FILTER_ALIASES["sni_proxy"] == (7,)
assert qdb_mod.OUTCOME_FILTER_ALIASES["7"] == (7,)

# 3b. Datagram parsing precedence (blocked/paused/allowed/error > sni_proxy)
p_sni = qdb_mod.parse_datagram("v1\tself\tu_11223344\t203.0.113.5:55123\tDoH\tgemini.google.com\t1\t0\t60\t120\t\t0\t0\tsni")
assert p_sni["outcome"] == qdb_mod.OUTCOME_SNI_PROXY and p_sni["source"] == "sni_proxy"
p_blk = qdb_mod.parse_datagram("v1\tself\tu_11223344\t203.0.113.5:55123\tDoH\tads.example.com\t1\t3\t60\t120\t\t1\t0\tsni")
assert p_blk["outcome"] == qdb_mod.OUTCOME_BLOCKED_LIST
p_psd = qdb_mod.parse_datagram("v1\tself\tu_11223344\t203.0.113.5:55123\tDoH\tgemini.google.com\t1\t5\t0\t50\t\t0\t0\tpaused")
assert p_psd["outcome"] == qdb_mod.OUTCOME_PAUSED

# 3c. Zero extra files when SNI dir does not exist & not explicit
missing_auth = work / "nonexistent-sni-dir" / "authorized_clients.json"
q_off = qdb_mod.QueryDB(
    db_path=work / "qoff.db",
    sock_path=work / "qoff.sock",
    users_file=work / "no_users.json",
    max_mb=0,
    sni_auth_file=missing_auth,
    sni_auth_explicit=False,
)
q_off.ingest_datagram("v1\tups\tu_11223344\t203.0.113.5:40000\tDoH\texample.com\t1\t0\t60\t500\tcf\t0\t0\t")
assert not missing_auth.exists() and not missing_auth.parent.exists()

# 3d. Immediate write on first sight of new IPv4 /32 & IPv6 /64, skip paused/_sni/loopback, debounce 60s
users_f = work / "q_users.json"
users_f.write_text(json.dumps({"version": 1, "users": [
    {"id": "u_11223344", "name": "Vitaly iPhone", "slug": "vitaly-iphone", "enabled": True},
]}), encoding="utf-8")
auth_f = work / "sni_auth" / "authorized_clients.json"
q = qdb_mod.QueryDB(
    db_path=work / "qon.db",
    sock_path=work / "qon.sock",
    users_file=users_f,
    max_mb=64,
    sni_auth_file=auth_f,
    sni_auth_explicit=True,
    sni_auth_ttl_s=3600.0,
)
t0 = int(time.time() * 1000)
# Loopback, _sni, and paused MUST NOT be written to authorized_clients.json
q.ingest_datagram("v1\tups\t_admin\t127.0.0.1:4444\tDoH\texample.com\t1\t0\t60\t100\tcf\t0\t0\t", ts_ms=t0)
q.ingest_datagram("v1\tups\t_sni\t203.0.113.99:4444\tDo53\texample.com\t1\t0\t60\t100\tcf\t0\t0\t", ts_ms=t0)
q.ingest_datagram("v1\tself\tu_11223344\t203.0.113.98:4444\tDoH\texample.com\t1\t5\t0\t50\t\t0\t0\tpaused", ts_ms=t0)
assert not auth_f.exists()

# First real query from IPv4 -> IMMEDIATE atomic flush (<1ms) with 0640 mode!
ev1 = q.ingest_datagram("v1\tself\tu_11223344\t203.0.113.5:51234\tDoH\tgemini.google.com\t1\t0\t60\t90\t\t0\t0\tsni", ts_ms=t0)
assert ev1["outcome"] == "sni_proxy" and ev1["outcome_code"] == 7
assert auth_f.is_file() and oct(os.stat(auth_f).st_mode & 0o777) == "0o640"
doc1 = json.loads(auth_f.read_text(encoding="utf-8"))
assert "203.0.113.5/32" in doc1["clients"]
assert doc1["clients"]["203.0.113.5/32"]["user_id"] == "u_11223344"
assert doc1["clients"]["203.0.113.5/32"]["user_name"] == "Vitaly iPhone"
assert "203.0.113.98/32" not in doc1["clients"] and "203.0.113.99/32" not in doc1["clients"]
ino1 = os.stat(auth_f).st_ino

# Second query from SAME IP 5s later -> debounced (file NOT rewritten!)
q.ingest_datagram("v1\tself\tu_11223344\t203.0.113.5:51235\tDoH\tchatgpt.com\t1\t0\t60\t90\t\t0\t0\tsni", ts_ms=t0 + 5000)
assert os.stat(auth_f).st_ino == ino1

# Query from IPv6 host -> IMMEDIATE flush normalizing to /64!
q.ingest_datagram("v1\tups\t_admin\t[2001:db8:cafe:1::beef]:50000\tDoH\tclaude.ai\t1\t0\t60\t90\tcf\t0\t0\t", ts_ms=t0 + 6000)
doc2 = json.loads(auth_f.read_text(encoding="utf-8"))
assert "2001:db8:cafe:1::/64" in doc2["clients"] and doc2["clients"]["2001:db8:cafe:1::/64"]["user_id"] == "_admin"

# Query filter by outcome=sni works in query_logs()
q.flush(checkpoint=True)
res_f = q.query_logs(outcome="sni", limit=10)
assert len(res_f["items"]) == 2 and all(it["outcome"] == "sni_proxy" for it in res_f["items"])
q.stop()
PY3
then
    ok "querydb: OUTCOME_SNI_PROXY=7, zero-extra-files when off, immediate /32 & /64 flush & 60s debounce passed"
else
    bad "querydb SNI Auto-ACL tests failed"
fi

echo "== 4. server.py: GET /api/sni/status, POST /api/sni/config & POST /api/sni/test =="
if GODNS_ETC="$WORK/srv/etc" \
   GODNS_DIR="$WORK/srv/opt" \
   GODNS_CONFIG="$WORK/srv/opt/config.json" \
   GODNS_STATS_DIR="$WORK/srv/var" \
   GODNS_STATS_FILE="$WORK/srv/var/stats.tsv" \
   GODNS_USER_STATS_FILE="$WORK/srv/var/user_stats.tsv" \
   GODNS_USERS_FILE="$WORK/srv/etc/users.json" \
   GODNS_FILTERS_ETC="$WORK/srv/etc/filters" \
   GODNS_FILTERS_VAR="$WORK/srv/var/filters" \
   GODNS_WEB_DIR="$REPO/godns-web" \
   GODNS_WEB_BRIDGE="$REPO/godns-web/bridge.sh" \
   GODNS_WEB_STATIC="$REPO/godns-web/static" \
   GODNS_WEB_TOKEN_FILE="$WORK/srv/etc/webui/token" \
   GODNS_WEB_PROFILE_SECRET_FILE="$WORK/srv/etc/webui/profile.key" \
   GODNS_WEB_PASSWORD_FILE="$WORK/srv/etc/webui/password.json" \
   GODNS_WEB_SESSIONS_FILE="$WORK/srv/run/sessions.json" \
   GODNS_WEB_APPEARANCE_FILE="$WORK/srv/etc/webui/appearance.json" \
   GODNS_WEB_BOT_ENV="$WORK/srv/etc/bot.env" \
   GODNS_SNI_CONF="$WORK/srv/etc/sni-config.json" \
   GODNS_SNI_DOMAINS="$WORK/srv/etc/sni-domains.list" \
   GODNS_SNI_RUN_DIR="$WORK/srv/run-sni" \
   GODNS_SNI_STATS_FILE="$WORK/srv/run-sni/stats.json" \
   GODNS_SNI_PERSIST_STATS_FILE="$WORK/srv/var/sni-stats.json" \
   GODNS_SNI_AUTH_FILE="$WORK/srv/run-sni/authorized_clients.json" \
   GODNS_PUBLIC_IPS="203.0.113.20,2001:db8::20" \
   python3 - "$REPO" "$WORK/srv" <<'PY4'
import http.client, importlib.util, json, os, socket, sys, threading, time
from pathlib import Path

repo, base = Path(sys.argv[1]), Path(sys.argv[2])
for sub in ("etc/webui", "opt", "var", "run", "run-sni"):
    (base / sub).mkdir(parents=True, exist_ok=True)

cfg_p = base / "opt" / "config.json"
cfg_p.write_text(json.dumps({
    "domain": "dns.example.org",
    "doh_port": "443",
    "doh_path": "/RootSecret1234",
    "dot_enabled": "no",
    "bind_ip": "203.0.113.20",
    "bind_ip6": "2001:db8::20",
    "webui_trust_tunnel": "no",
    "sni_proxy_enabled": "no",
}), encoding="utf-8")

# Start a mock WARP SOCKS5 TCP listener on an ephemeral port to verify warp_detected=True
warp_sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
warp_sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
warp_sock.bind(("127.0.0.1", 0))
warp_port = warp_sock.getsockname()[1]
warp_sock.listen(8)
os.environ["GODNS_SNI_WARP_ADDR"] = f"127.0.0.1:{warp_port}"

spec = importlib.util.spec_from_file_location("srv_sni_t", str(repo / "godns-web" / "server.py"))
srv = importlib.util.module_from_spec(spec)
spec.loader.exec_module(srv)

loc_srv = srv.LocalHTTPServer(("127.0.0.1", 0), srv.WebHandler)
loc_port = loc_srv.server_address[1]
t_loc = threading.Thread(target=loc_srv.serve_forever, daemon=True)
t_loc.start()

tok = srv.admin_token()
H_READ = {"X-GoDNS-Token": tok, "Host": f"127.0.0.1:{loc_port}"}
H_WRITE = {"X-GoDNS-Token": tok, "X-GoDNS-Admin": "1", "Content-Type": "application/json", "Host": f"127.0.0.1:{loc_port}"}

def req(path, method="GET", headers=None, body=None):
    c = http.client.HTTPConnection("127.0.0.1", loc_port, timeout=10)
    try:
        raw = json.dumps(body).encode("utf-8") if body is not None else None
        c.request(method, path, body=raw, headers=headers or {})
        r = c.getresponse()
        return r.status, r.read().decode("utf-8", "replace")
    finally:
        c.close()

bridge_calls = []
bridge_rc = [0]
def mock_bridge(action, *args, **kw):
    bridge_calls.append(action)
    if action == "sni-apply":
        if bridge_rc[0] != 0:
            return bridge_rc[0], json.dumps({"ok": False, "error": "simulated sni failure"})
        if srv.cfg("sni_proxy_enabled") == "yes":
            (base / "run-sni" / "stats.json").write_text(json.dumps({
                "active_conns": 2, "conns_total": 14, "conns_denied": 1, "dial_errors": 0,
                "bytes_up": 4096, "bytes_down": 65536,
                "by_preset": {"gemini": {"conns": 9, "bytes_up": 2048, "bytes_down": 32768}},
                "top_hosts": [{"host": "gemini.google.com", "preset": "gemini", "conns": 9, "bytes_up": 2048, "bytes_down": 32768}],
                "by_client": [{"user_id": "u1", "user_name": "Phone", "conns": 9, "bytes_up": 2048, "bytes_down": 32768}],
            }), encoding="utf-8")
        else:
            p = base / "run-sni" / "stats.json"
            if p.exists():
                p.unlink()
        return 0, json.dumps({"ok": True, "status": "running"})
    return 0, ""

srv.bridge = mock_bridge

try:
    # 4a. Unauthenticated GET & POST -> 401; missing CSRF on POST -> 403; [B1] GET on POST-only routes -> 404
    assert req("/api/sni/status")[0] == 401
    assert req("/api/sni/config", method="POST", body={"enabled": True})[0] == 401
    assert req("/api/sni/config", method="POST", headers=H_READ, body={"enabled": True})[0] == 403
    assert req("/api/sni/test", method="POST", headers=H_READ, body={})[0] == 403
    assert req("/api/sni/config", method="GET", headers=H_READ)[0] == 404
    assert req("/api/sni/test", method="GET", headers=H_READ)[0] == 404

    # 4b. GET /api/sni/status zero-fork steady state + WARP detected
    bridge_calls.clear()
    st0, b0 = req("/api/sni/status", headers=H_READ)
    d0 = json.loads(b0)["data"]
    assert st0 == 200 and len(bridge_calls) == 0
    assert d0["ok"] is True and d0["enabled"] is False and d0["running"] is False and d0["status"] == "disabled"
    assert d0["eligible"] is True and d0["spoof_ipv4"] == "203.0.113.20" and d0["spoof_ipv6"] == "2001:db8::20"
    assert d0["warp_detected"] is True and len(d0["presets"]) >= 5 and d0["total_domains"] >= 50

    # 4c. Strict 400 validation (non-bool enabled, unknown preset, bad domain, /0 CIDR, global /4 CIDR, bad socks5_addr)
    for bad_body in (
        {"enabled": "yes"},
        {"presets": ["nonexistent"]},
        {"custom_domains": ["*.evil.com"]},
        {"custom_domains": ["metadata.google.internal"]},
        {"exclude_domains": ["bad domain.com"]},
        {"acl_mode": "everyone"},
        {"auth_ttl_hours": 0},
        {"auth_ttl_hours": 169},
        {"auth_ttl_hours": True},
        {"allow_cidrs": ["203.0.113.5/0"]},
        {"allow_cidrs": ["8.0.0.0/4"]},
        {"exit_mode": "wireguard"},
        {"exit_mode": "socks5", "socks5_addr": ""},
        {"exit_mode": "socks5", "socks5_addr": "127.0.0.1:1080;rm -rf /"},
    ):
        st_b, _ = req("/api/sni/config", method="POST", headers=H_WRITE, body=bad_body)
        assert st_b == 400, f"expected 400 for {bad_body}, got {st_b}"

    # 4d. Ineligible (doh_port=4443) -> 409 port_not_443
    cfg_4443 = json.loads(cfg_p.read_text(encoding="utf-8"))
    cfg_4443["doh_port"] = "4443"
    cfg_p.write_text(json.dumps(cfg_4443), encoding="utf-8")
    st_409, b_409 = req("/api/sni/config", method="POST", headers=H_WRITE, body={"enabled": True})
    assert st_409 == 409 and json.loads(b_409)["data"]["reason"] == "port_not_443"
    cfg_4443["doh_port"] = "443"
    cfg_p.write_text(json.dumps(cfg_4443), encoding="utf-8")

    # 4e. Bridge failure -> clean 500 + rollback of sni_proxy_enabled
    bridge_rc[0] = 1
    st_rb, _ = req("/api/sni/config", method="POST", headers=H_WRITE, body={"enabled": True, "presets": ["gemini"]})
    assert st_rb == 500 and srv.cfg("sni_proxy_enabled") == "no"
    bridge_rc[0] = 0

    # 4f. Valid POST /api/sni/config -> 200, writes 0640 sni-config.json & compiles sni-domains.list, updates status & stats
    st_ok, b_ok = req("/api/sni/config", method="POST", headers=H_WRITE, body={
        "enabled": True,
        "presets": ["gemini", "openai"],
        "custom_domains": ["myai.example.org"],
        "exclude_domains": ["sora.com"],
        "acl_mode": "authorized",
        "auth_ttl_hours": 12,
        "allow_cidrs": ["10.0.0.0/8"],
        "exit_mode": "warp",
    })
    d_ok = json.loads(b_ok)["data"]
    assert st_ok == 200 and d_ok["enabled"] is True and d_ok["running"] is True and d_ok["status"] == "running"
    assert d_ok["auth_ttl_hours"] == 12 and d_ok["exit_mode"] == "warp" and d_ok["allow_cidrs"] == ["10.0.0.0/8"]
    assert d_ok["stats"]["conns_total"] == 14 and d_ok["stats"]["bytes_down"] == 65536
    gem_p = next(p for p in d_ok["presets"] if p["id"] == "gemini")
    assert gem_p["enabled"] is True and gem_p["conns"] == 9 and gem_p["bytes_down"] == 32768
    assert oct(os.stat(base / "etc" / "sni-config.json").st_mode & 0o777) == "0o640"
    assert "myai.example.org\n" in (base / "etc" / "sni-domains.list").read_text(encoding="utf-8")
    assert "sora.com" not in (base / "etc" / "sni-domains.list").read_text(encoding="utf-8")

    # 4g. POST /api/sni/test (default domain + explicit matched + unmatched + invalid 400)
    st_t1, b_t1 = req("/api/sni/test", method="POST", headers=H_WRITE, body={})
    dt1 = json.loads(b_t1)["data"]
    assert st_t1 == 200 and dt1["domain"] == "gemini.google.com" and dt1["matched"] is True and dt1["preset"] == "gemini"
    assert dt1["sni_running"] is True and dt1["spoof_ipv4"] == "203.0.113.20" and dt1["warp_detected"] is True
    st_t2, b_t2 = req("/api/sni/test", method="POST", headers=H_WRITE, body={"domain": "www.google.com"})
    dt2 = json.loads(b_t2)["data"]
    assert st_t2 == 200 and dt2["matched"] is False and dt2["preset"] == ""
    st_tbad, _ = req("/api/sni/test", method="POST", headers=H_WRITE, body={"domain": "metadata.google.internal"})
    assert st_tbad == 400

    # 4h. [N1] Stale stats.json (updated_at older than 180s) marks running=False / status="stopped"
    (base / "run-sni" / "stats.json").write_text(json.dumps({
        "updated_at": int(time.time()) - 300,
        "active_conns": 1, "conns_total": 14,
    }), encoding="utf-8")
    _, b_stale = req("/api/sni/status", headers=H_READ)
    d_stale = json.loads(b_stale)["data"]
    assert d_stale["enabled"] is True and d_stale["running"] is False and d_stale["status"] == "stopped"
    _, b_tstale = req("/api/sni/test", method="POST", headers=H_WRITE, body={})
    assert json.loads(b_tstale)["data"]["sni_running"] is False

    # 4i. [S2] Wildcard bind_ip writes listen_ips=["0.0.0.0", "::"] (preserving zero-drop SIGHUP reload)
    #     and failed update rollback keeps sni_proxy_enabled="no" if re-apply also fails (zero drift!)
    cfg_wc = json.loads(cfg_p.read_text(encoding="utf-8"))
    cfg_wc["bind_ip"] = ""
    cfg_wc["bind_ip6"] = ""
    cfg_p.write_text(json.dumps(cfg_wc), encoding="utf-8")
    st_wc, _ = req("/api/sni/config", method="POST", headers=H_WRITE, body={"enabled": True, "presets": ["gemini"]})
    assert st_wc == 200
    sni_cfg_wc = json.loads((base / "etc" / "sni-config.json").read_text(encoding="utf-8"))
    assert sni_cfg_wc["listen_ips"] == ["0.0.0.0", "::"], sni_cfg_wc["listen_ips"]
    bridge_rc[0] = 1
    st_rb2, _ = req("/api/sni/config", method="POST", headers=H_WRITE, body={"enabled": True, "presets": ["openai"]})
    assert st_rb2 == 500 and srv.cfg("sni_proxy_enabled") == "no"
    bridge_rc[0] = 0

    # 4j. [S1] Private RFC1918 bind_ip overrides stale sni_spoof_ipv4 -> ineligible (no_public_ipv4 / 409),
    #     and switching concrete bind_ip overrides stale sni_spoof_ipv4 immediately
    cfg_priv = json.loads(cfg_p.read_text(encoding="utf-8"))
    cfg_priv["bind_ip"] = "10.0.0.5"
    cfg_priv["sni_spoof_ipv4"] = "203.0.113.20"
    cfg_p.write_text(json.dumps(cfg_priv), encoding="utf-8")
    _, b_priv = req("/api/sni/status", headers=H_READ)
    d_priv = json.loads(b_priv)["data"]
    assert d_priv["eligible"] is False and d_priv["ineligible_reason"] == "no_public_ipv4" and d_priv["spoof_ipv4"] == ""
    st_priv409, b_priv409 = req("/api/sni/config", method="POST", headers=H_WRITE, body={"enabled": True})
    assert st_priv409 == 409 and json.loads(b_priv409)["data"]["reason"] == "no_public_ipv4"

    cfg_priv["bind_ip"] = "198.51.100.42"
    cfg_p.write_text(json.dumps(cfg_priv), encoding="utf-8")
    _, b_sw = req("/api/sni/status", headers=H_READ)
    d_sw = json.loads(b_sw)["data"]
    assert d_sw["eligible"] is True and d_sw["spoof_ipv4"] == "198.51.100.42"
finally:
    os.environ.pop("GODNS_SNI_WARP_ADDR", None)
    warp_sock.close()
    loc_srv.shutdown()
    loc_srv.server_close()
PY4
then
    ok "server.py: /api/sni/{status,config,test} auth, CSRF, strict validation, 409 eligibility, rollback & stats passed"
else
    bad "server.py SNI API tests failed"
fi

echo "== 5. lib/ipmap.py: godns-sni / sni_proxy.py on :443 recognized as ours =="
if GODNS_IPMAP_FIXTURE=1 \
   GODNS_IPMAP_ADDR_OUT='2: eth0    inet 203.0.113.20/24 brd 203.0.113.255 scope global eth0\       valid_lft forever preferred_lft forever
2: eth0    inet 203.0.113.21/24 brd 203.0.113.255 scope global secondary eth0\       valid_lft forever preferred_lft forever' \
   GODNS_IPMAP_ROUTE_OUT='default via 203.0.113.1 dev eth0 src 203.0.113.20' \
   GODNS_IPMAP_SS_OUT='tcp LISTEN 0 512 203.0.113.20:443 0.0.0.0:* users:(("python3",pid=4242,fd=6))
tcp LISTEN 0 512 203.0.113.21:443 0.0.0.0:* users:(("python3",pid=4243,fd=6))' \
   GODNS_IPMAP_PROC_CMDLINE='{"4242":"/usr/bin/python3 /opt/godns/web/sni_proxy.py --config /etc/godns/sni-config.json","4243":"/usr/bin/python3 /opt/other/other_sni_proxy.py"}' \
   GODNS_IPMAP_UNITS_OUT='dnsdist.service loaded active running
godns-web.service loaded active running
godns-sni.service loaded active running' \
   python3 - "$REPO" <<'PY5'
import importlib.util, json, sys
from pathlib import Path

repo = Path(sys.argv[1])
spec = importlib.util.spec_from_file_location("ipmap_sni_t", str(repo / "lib" / "ipmap.py"))
im = importlib.util.module_from_spec(spec)
spec.loader.exec_module(im)

res = im.build_ip_map()
ip_ent = next(x for x in res["ips"] if x["ip"] == "203.0.113.20")
p443 = ip_ent["ports"]["443"]
assert p443["state"] == "ours", p443
assert p443["component_id"] == "godns", p443
assert "SNI Proxy" in p443["owner"], p443
assert ip_ent["verdict_443"] == "ours", ip_ent
assert res["multi_ip_hint"]["primary_443_busy"] is False, res["multi_ip_hint"]
# [N1] Unrelated `other_sni_proxy.py` on :443 MUST NOT be misclassified as ours
ip_other = next(x for x in res["ips"] if x["ip"] == "203.0.113.21")
p443_other = ip_other["ports"]["443"]
assert p443_other["state"] != "ours" and p443_other["component_id"] != "godns", p443_other
PY5
then
    ok "lib/ipmap.py: godns-sni / sni_proxy.py on :443 attributed as ours (goDNS pro (SNI Proxy)) with zero false conflict"
else
    bad "lib/ipmap.py SNI recognition test failed"
fi

echo "== 6. Shell lifecycle regression (#300 [B1]/[S1]/[S2]): bind/port sync, selftest SNI owner & GODNS_SNI_APP_DIR =="
if (
    set -euo pipefail
    S6="$WORK/s6"
    mkdir -p "$S6/etc/webui" "$S6/opt/web" "$S6/opt/sni" "$S6/var/filters" "$S6/run-sni" "$S6/units" "$S6/certs"
    touch "$S6/certs/fullchain.pem" "$S6/certs/privkey.pem"

    export GODNS_DIR="$S6/opt"
    export GODNS_ETC="$S6/etc"
    export GODNS_CONFIG="$S6/opt/config.json"
    export GODNS_STATS_DIR="$S6/var"
    export GODNS_FILTERS_VAR="$S6/var/filters"
    export DNSDIST_CONF="$S6/etc/dnsdist.conf"
    export GODNS_LIB_DIR="$REPO/lib"
    export GODNS_WEBUI_DIR="$S6/opt/web"
    export GODNS_WEBUI_SRC="$REPO/godns-web"
    export GODNS_WEBUI_UNIT_DIR="$S6/units"
    export GODNS_SNI_APP_DIR="$S6/opt/sni"
    export GODNS_SNI_SRC_DIR="$REPO/godns-web"
    export GODNS_SNI_UNIT="godns-sni"
    export GODNS_SNI_UNIT_DIR="$S6/units"
    export GODNS_SNI_CONF="$S6/etc/sni-config.json"
    export GODNS_SNI_DOMAINS="$S6/etc/sni-domains.list"
    export GODNS_SNI_RUN_DIR="$S6/run-sni"
    export GODNS_SNI_STATS_PERSIST="$S6/var/sni-stats.json"
    export GODNS_SNI_SKIP_LO_CHECK=1
    export GODNS_SNI_PID="4242"
    export GODNS_OFFLINE_TESTS=1
    export GODNS_IPMAP_FIXTURE=1
    export GODNS_IPMAP_ADDR_OUT='2: eth0    inet 203.0.113.20/24 brd 203.0.113.255 scope global eth0\       valid_lft forever preferred_lft forever
2: eth0    inet 198.51.100.30/24 brd 198.51.100.255 scope global secondary eth0\       valid_lft forever preferred_lft forever'
    export GODNS_IPMAP_ROUTE_OUT='default via 203.0.113.1 dev eth0 src 203.0.113.20'
    export GODNS_IPMAP_SS_OUT='tcp LISTEN 0 512 203.0.113.20:443 0.0.0.0:* users:(("python3",pid=4242,fd=6))
tcp LISTEN 0 512 127.0.0.1:10443 0.0.0.0:* users:(("dnsdist",pid=1111,fd=8))'

    S6_LOG="$S6/calls.log"
    S6_SNI_ACTIVE="$S6/sni_active"
    : > "$S6_LOG"
    touch "$S6_SNI_ACTIVE"

    systemctl() {
        printf 'systemctl %s\n' "$*" >> "$S6_LOG"
        case "${1:-}" in
            is-active) [ -f "$S6_SNI_ACTIVE" ] && return 0 || return 3 ;;
            restart|start)
                case "$*" in *godns-sni*) touch "$S6_SNI_ACTIVE" ;; esac
                return 0 ;;
            reload) [ -f "$S6_SNI_ACTIVE" ] && return 0 || return 1 ;;
            disable|stop)
                case "$*" in *godns-sni*) rm -f "$S6_SNI_ACTIVE" ;; esac
                return 0 ;;
            show)
                case "$*" in
                    *godns-sni*) printf '4242\n' ;;
                    *dnsdist*)   printf '1111\n' ;;
                    *)           printf '0\n' ;;
                esac
                return 0 ;;
        esac
        return 0
    }
    ss() { printf '%s\n' "$GODNS_IPMAP_SS_OUT"; }
    userdel() { return 0; }
    useradd() { return 0; }
    sleep() { return 0; }

    . "$REPO/lib/common.sh"
    t()  { printf '%s' "${1:-}"; }
    tf() { printf '%s' "${1:-}"; }
    . "$REPO/lib/certs.sh"
    . "$REPO/lib/engine.sh"
    . "$REPO/lib/webui.sh"
    . "$REPO/lib/sni.sh"
    . "$REPO/lib/selftest.sh"
    . "$REPO/lib/backup.sh"

    engine_is_installed() { return 0; }
    engine_service_user() { printf '_dnsdist'; }
    engine_apply() {
        printf 'engine_apply doh=%s bind=%s sni=%s\n' \
            "$(config_get doh_port "")" "$(config_get bind_ip "")" "$(config_get sni_proxy_enabled no)" >> "$S6_LOG"
        return 0
    }
    certs_grant_read_access() { return 0; }
    certs_setup_renewal_reaction() { return 0; }
    godns_fw_apply_ports() { return 0; }
    godns_fw_close() { return 0; }
    webui_installed() { return 1; }

    config_set domain "dns.example.com"
    config_set doh_port "443"
    config_set dot_port "853"
    config_set dot_enabled "no"
    config_set bind_ip "203.0.113.20"
    config_set bind_ip6 "none"
    config_set cert_path "$S6/certs/fullchain.pem"
    config_set key_path "$S6/certs/privkey.pem"
    config_set sni_proxy_enabled "yes"
    config_set applied_fingerprint "fp-initial"

    # [S2] sni_apply stages sni_proxy.py & sni_catalog.py in GODNS_SNI_APP_DIR
    #      and unit ExecStart points there (decoupled from GODNS_WEBUI_DIR).
    sni_apply 2>/dev/null
    [ -f "$GODNS_SNI_APP_DIR/sni_proxy.py" ]
    [ -f "$GODNS_SNI_APP_DIR/sni_catalog.py" ]
    grep -qF "\"${GODNS_SNI_APP_DIR}/sni_proxy.py\"" "$GODNS_SNI_UNIT_DIR/godns-sni.service"
    ! grep -qF "$GODNS_WEBUI_DIR/sni_proxy.py" "$GODNS_SNI_UNIT_DIR/godns-sni.service"

    # [S2] webui_remove wipes GODNS_WEBUI_DIR while GODNS_SNI_APP_DIR survives intact!
    cp -f "$REPO/godns-web/sni_proxy.py" "$GODNS_WEBUI_DIR/sni_proxy.py"
    webui_remove >/dev/null 2>&1
    [ ! -e "$GODNS_WEBUI_DIR" ]
    [ -f "$GODNS_SNI_APP_DIR/sni_proxy.py" ]
    [ -f "$GODNS_SNI_APP_DIR/sni_catalog.py" ]

    # [S1] selftest accepts godns-sni (pid=4242) on :443 for listen, owner & not-loopback.
    ST_DOH_PORT="443"
    ST_DOT_PORT="853"
    ST_DOT_ENABLED="no"
    GODNS_SERVICE="dnsdist"
    st_chk_listen_doh >/dev/null 2>&1
    st_chk_socket_owner >/dev/null 2>&1
    st_chk_not_loopback >/dev/null 2>&1

    # [B1.1] _webui_foreign_port_owner recognizes godns-sni PID 4242 on 203.0.113.20:443 as ours!
    if _webui_foreign_port_owner 443 "203.0.113.20" "dnsdist" >/dev/null 2>&1; then
        echo "FAIL: _webui_foreign_port_owner misclassified godns-sni as foreign" >&2
        exit 1
    fi

    # [B1.2] webui_set_bind switching IP1 -> IP2 while SNI active updates spoof_ipv4,
    #        sni-config.json listen_ips, and restarts godns-sni.service!
    : > "$S6_LOG"
    webui_set_bind "198.51.100.30" "none" >/dev/null 2>&1
    [ "$(config_get bind_ip "")" = "198.51.100.30" ]
    [ "$(config_get sni_proxy_enabled "no")" = "yes" ]
    [ "$(config_get sni_spoof_ipv4 "")" = "198.51.100.30" ]
    grep -q "systemctl restart godns-sni" "$S6_LOG"
    python3 - "$GODNS_SNI_CONF" <<'PY6'
import json, sys
d = json.load(open(sys.argv[1]))
assert d["listen_ips"] == ["198.51.100.30"], d
assert "198.51.100.30" in d["own_ips"], d
PY6

    # [B1.3] webui_set_ports moving doh_port 443 -> 8443 while SNI active auto-disables
    #        SNI proxy, stops godns-sni, and applies dnsdist directly on :8443!
    : > "$S6_LOG"
    webui_set_ports "8443" "853" >/dev/null 2>&1
    [ "$(config_get doh_port "")" = "8443" ]
    [ "$(config_get sni_proxy_enabled "no")" = "no" ]
    [ ! -f "$S6_SNI_ACTIVE" ]
    grep -q "systemctl disable --now godns-sni" "$S6_LOG"
    grep -q "engine_apply doh=8443 bind=198.51.100.30 sni=no" "$S6_LOG"

    # [B1.4] godns_backup_restore restoring sni_proxy_enabled=no while godns-sni is active
    #        stops godns-sni BEFORE calling engine_apply!
    config_set doh_port "443"
    config_set sni_proxy_enabled "no"
    ARC=$(godns_backup_create "pre-sni-restore" 2>/dev/null)
    touch "$S6_SNI_ACTIVE"
    config_set sni_proxy_enabled "yes"
    : > "$S6_LOG"
    godns_backup_restore "$ARC" --no-ask --no-safety >/dev/null 2>&1
    l_stop=$(grep -n "systemctl disable --now godns-sni" "$S6_LOG" | head -1 | cut -d: -f1)
    l_eng=$(grep -n "engine_apply doh=443" "$S6_LOG" | head -1 | cut -d: -f1)
    [ -n "$l_stop" ] && [ -n "$l_eng" ] && [ "$l_stop" -lt "$l_eng" ]

    # [S2] sni_remove cleans up GODNS_SNI_APP_DIR cleanly
    sni_remove 2>/dev/null
    [ ! -e "$GODNS_SNI_APP_DIR" ]

    # [LIVE #307] dnsdist_render_config emits proxyProtocolOutsideTLS=true on internal DoH
    # listener when sni_proxy_enabled=yes, and omits it completely when sni_proxy_enabled=no.
    export GODNS_UPSTREAMS="cloudflare|dot|1.1.1.1|853|one.one.one.one|"
    export DNSDIST_ETC="$S6/etc/dnsdist"
    mkdir -p "$DNSDIST_ETC"
    . "$REPO/lib/engines/dnsdist.sh"
    config_set doh_path "/secretpath1234"
    config_set cert_file "$S6/certs/fullchain.pem"
    config_set key_file "$S6/certs/privkey.pem"
    config_set console_key "ZmFrZWtleWZha2VrZXlmYWtla2V5ZmFrZWtleTEyMzQ="
    config_set doh_port "443"
    config_set bind_ip "203.0.113.20"
    config_set sni_internal_doh_port "10443"
    config_set sni_spoof_ipv4 "203.0.113.20"
    config_set sni_spoof_ipv6 ""
    DNSDIST_HAS_PROXY_PROTO="yes"

    config_set sni_proxy_enabled "yes"
    dnsdist_render_config "$S6/render_sni_on.conf" >/dev/null 2>&1
    grep -qF "setProxyProtocolACL({'127.83.78.73/32'})" "$S6/render_sni_on.conf"
    grep -qE "addDOHLocal\('127\.0\.0\.1:10443'.*proxyProtocolOutsideTLS=true" "$S6/render_sni_on.conf"

    config_set sni_proxy_enabled "no"
    dnsdist_render_config "$S6/render_sni_off.conf" >/dev/null 2>&1
    ! grep -q "proxyProtocolOutsideTLS" "$S6/render_sni_off.conf"
    ! grep -q "setProxyProtocolACL" "$S6/render_sni_off.conf"

    # [v1.3.5 Wave 1B] sni_apply preserves blocked_devices in sni-config.json, and
    # dnsdist_render_config gates per-user sni_enabled=false, _admin/_dot off & blocked_devices.
    export GODNS_USERS_FILE="$S6/etc/users.json"
    . "$REPO/lib/users.sh"
    _u_sni_off=$(users_add "Kids iPad" "global" "")
    users_set_sni "$_u_sni_off" "no"
    cat > "$GODNS_SNI_CONF" <<'JSON'
{"presets":["openai"],"blocked_devices":["203.0.113.77","2001:db8:1234::9","0.0.0.0/0"]}
JSON
    config_set sni_proxy_enabled "yes"
    config_set sni_admin_enabled "no"
    config_set sni_dot_enabled "no"
    sni_apply 2>/dev/null
    python3 - "$GODNS_SNI_CONF" <<'PY7'
import json, sys
d = json.load(open(sys.argv[1]))
assert d["blocked_devices"] == ["203.0.113.77", "2001:db8:1234::9", "0.0.0.0/0"], d
PY7
    dnsdist_render_config "$S6/render_v135.conf" >/dev/null 2>&1
    grep -qF "setProxyProtocolACL({'127.83.78.73/32'})" "$S6/render_v135.conf"
    grep -qE "addDOHLocal\('127\.0\.0\.1:10443'.*proxyProtocolOutsideTLS=true" "$S6/render_v135.conf"
    grep -qF "godns-u-snioff-_admin" "$S6/render_v135.conf"
    grep -qF "godns-u-snioff-_dot" "$S6/render_v135.conf"
    grep -qF "godns-u-snioff-${_u_sni_off}" "$S6/render_v135.conf"
    grep -qF "NotRule(TagRule('godns_sni_off', '1'))" "$S6/render_v135.conf"
    grep -qF "godns_sni_bypass:addMask('203.0.113.77/32')" "$S6/render_v135.conf"
    grep -qF "godns_sni_bypass:addMask('2001:db8:1234::/64')" "$S6/render_v135.conf"
    ! grep -qF "godns_sni_bypass:addMask('0.0.0.0/0')" "$S6/render_v135.conf"
)
then
    ok "Shell lifecycle (#300 [B1]/[S1]/[S2]): webui_set_bind IP sync, doh_port 443->8443 auto-disable, backup_restore stop-before-apply, selftest SNI owner & GODNS_SNI_APP_DIR survival passed"
else
    bad "Shell lifecycle (#300 [B1]/[S1]/[S2]) regression tests failed"
fi

echo "== 7. SSH Wizard & CLI SNI Proxy controls (v1.3.5 Wave 1C) =="
if (
    set -euo pipefail
    S7="$WORK/s7"
    mkdir -p "$S7/etc" "$S7/opt/sni" "$S7/var" "$S7/run-sni" "$S7/units"

    export GODNS_DIR="$S7/opt"
    export GODNS_ETC="$S7/etc"
    export GODNS_CONFIG="$S7/opt/config.json"
    export GODNS_USERS_FILE="$S7/etc/users.json"
    export GODNS_STATS_DIR="$S7/var"
    export GODNS_FILTERS_VAR="$S7/var/filters"
    export DNSDIST_CONF="$S7/etc/dnsdist.conf"
    export GODNS_LIB_DIR="$REPO/lib"
    export GODNS_SNI_APP_DIR="$S7/opt/sni"
    export GODNS_SNI_SRC_DIR="$REPO/godns-web"
    export GODNS_SNI_UNIT="godns-sni"
    export GODNS_SNI_UNIT_DIR="$S7/units"
    export GODNS_SNI_CONF="$S7/etc/sni-config.json"
    export GODNS_SNI_DOMAINS="$S7/etc/sni-domains.list"
    export GODNS_SNI_RUN_DIR="$S7/run-sni"
    export GODNS_SNI_STATS_PERSIST="$S7/var/sni-stats.json"
    export GODNS_SNI_SKIP_LO_CHECK=1
    export GODNS_OFFLINE_TESTS=1

    S7_LOG="$S7/calls.log"
    S7_ACTIVE="$S7/sni_active"
    : > "$S7_LOG"

    systemctl() {
        printf 'systemctl %s\n' "$*" >> "$S7_LOG"
        case "${1:-}" in
            is-active) [ -f "$S7_ACTIVE" ] && return 0 || return 3 ;;
            restart|start)
                case "$*" in *godns-sni*) touch "$S7_ACTIVE" ;; esac
                return 0 ;;
            reload) [ -f "$S7_ACTIVE" ] && return 0 || return 1 ;;
            disable|stop)
                case "$*" in *godns-sni*) rm -f "$S7_ACTIVE" ;; esac
                return 0 ;;
        esac
        return 0
    }
    userdel() { return 0; }
    useradd() { return 0; }
    sleep() { return 0; }

    . "$REPO/lib/common.sh"
    t()  { printf '%s' "${1:-}"; }
    tf() {
        local k="${1:-}"
        shift || true
        printf '%s:%s' "$k" "$*"
    }
    . "$REPO/lib/users.sh"
    . "$REPO/lib/sni.sh"

    for fn in _dash_pad _dash_row _plan_upstream_row show_plan wizard_sni \
              _cli_users_fmode_label cli_users_list cli_users_sni_toggle \
              _cli_sni_preset_label _cli_sni_pick_presets \
              cli_sni_toggle cli_sni_presets cli_sni_status; do
        eval "$(sed -n "/^${fn}()/,/^}/p" "$REPO/godns.sh")"
    done

    engine_is_installed() { return 0; }
    engine_apply() {
        printf 'engine_apply sni=%s\n' "$(config_get sni_proxy_enabled no)" >> "$S7_LOG"
        return 0
    }
    godns_user_stats_tsv() { return 0; }
    prov_name() { printf '%s' "$1"; }
    prov_filter_text() { printf 'no-filter'; }

    config_set domain "dns.example.org"
    config_set doh_port "443"
    config_set dot_port "853"
    config_set dot_enabled "yes"
    config_set doh_path "SecretPath123456"
    config_set bind_ip "203.0.113.55"
    config_set bind_ip6 "none"
    config_set policy "fastest"
    config_set upstream_ids "cloudflare"
    config_set sni_proxy_enabled "no"
    config_set applied_fingerprint "fp-live-1"

    # 7a. sni_presets_get default + sni_presets_set validation + blocked_devices preservation + 0640 mode
    [ "$(sni_presets_get)" = "gemini,openai,claude,dev_ai" ]
    cat > "$GODNS_SNI_CONF" <<'JSON'
{"presets":["gemini"],"custom_domains":["ai.example.org"],"blocked_devices":["203.0.113.99"]}
JSON
    sni_presets_set "media_work,gemini" 2>/dev/null
    [ "$(sni_presets_get)" = "gemini,media_work" ]
    ! sni_presets_set "gemini,bogus_preset" 2>/dev/null
    python3 - "$GODNS_SNI_CONF" <<'PY7A'
import json, os, sys
p = sys.argv[1]
d = json.load(open(p))
assert d["presets"] == ["gemini", "media_work"], d
assert d["custom_domains"] == ["ai.example.org"], d
assert d["blocked_devices"] == ["203.0.113.99"], d
assert oct(os.stat(p).st_mode & 0o777) == "0o640"
PY7A

    # 7b. wizard_sni: ineligible (doh_port != 443) skips silently
    config_set doh_port "8443"
    w_skip=$(wizard_sni </dev/null 2>&1)
    [ -z "$w_skip" ]
    [ "$(config_get sni_proxy_enabled no)" = "no" ]

    # 7c. wizard_sni: eligible + confirm yes + recommended bundle
    config_set doh_port "443"
    printf 'y\ny\n' | wizard_sni >/dev/null 2>&1
    [ "$(config_get sni_proxy_enabled no)" = "yes" ]
    [ "$(sni_presets_get)" = "gemini,openai,claude,dev_ai" ]

    # 7d. show_plan displays SNI Proxy ON with preset count (4) and OFF when disabled
    plan_on=$(show_plan 2>&1 | sed 's/\x1b\[[0-9;]*m//g')
    printf '%s' "$plan_on" | grep -q "plan_sni_on:4"
    config_set sni_proxy_enabled "no"
    plan_off=$(show_plan 2>&1 | sed 's/\x1b\[[0-9;]*m//g')
    printf '%s' "$plan_off" | grep -q "plan_sni_off"

    # 7e. cli_sni_toggle: ineligible port_not_443 fails clearly without flipping config
    config_set doh_port "8443"
    if cli_sni_toggle </dev/null >/dev/null 2>&1; then
        echo "FAIL: cli_sni_toggle should reject doh_port=8443" >&2
        exit 1
    fi
    [ "$(config_get sni_proxy_enabled no)" = "no" ]

    # 7f. cli_sni_toggle: eligible enable -> running, then disable -> stops before engine_apply
    config_set doh_port "443"
    : > "$S7_LOG"
    printf 'y\n' | cli_sni_toggle >/dev/null 2>&1
    [ "$(config_get sni_proxy_enabled no)" = "yes" ]
    [ "$(sni_status)" = "running" ]
    [ -f "$S7_ACTIVE" ]

    : > "$S7_LOG"
    printf 'y\n' | cli_sni_toggle >/dev/null 2>&1
    [ "$(config_get sni_proxy_enabled no)" = "no" ]
    [ "$(sni_status)" = "disabled" ]
    l_stop=$(grep -n "systemctl disable --now godns-sni" "$S7_LOG" | head -1 | cut -d: -f1)
    l_eng=$(grep -n "engine_apply sni=no" "$S7_LOG" | head -1 | cut -d: -f1)
    [ -n "$l_stop" ] && [ -n "$l_eng" ] && [ "$l_stop" -lt "$l_eng" ]

    # 7g. cli_sni_presets: toggle #4 (dev_ai off) and #5 (media_work on), save, hot-reload when enabled
    sni_enable 2>/dev/null
    : > "$S7_LOG"
    printf '4 5\n\n' | cli_sni_presets >/dev/null 2>&1
    [ "$(sni_presets_get)" = "gemini,openai,claude,media_work" ]
    grep -q "systemctl reload godns-sni" "$S7_LOG"
    python3 - "$GODNS_SNI_CONF" <<'PY7G'
import json, sys
d = json.load(open(sys.argv[1]))
assert d["blocked_devices"] == ["203.0.113.99"], d
assert d["custom_domains"] == ["ai.example.org"], d
PY7G

    # 7h. cli_sni_status renders state, spoof IP, traffic, preset stats & authorized devices
    cat > "$GODNS_SNI_RUN_DIR/stats.json" <<'JSON'
{"active_conns":3,"conns_total":42,"conns_denied":2,"bytes_down":1048576,"bytes_up":65536,"by_preset":{"gemini":{"conns":20,"bytes_down":524288,"bytes_up":16384}}}
JSON
    python3 - "$GODNS_SNI_RUN_DIR/authorized_clients.json" <<'PY7H'
import json, sys, time
json.dump({
    "version": 1,
    "updated_at": int(time.time()),
    "auth_ttl_s": 86400,
    "clients": {
        "198.51.100.7/32": {"ip": "198.51.100.7", "user_id": "u_phone", "user_name": "Alice Phone", "proto": "DoH", "expires_at": int(time.time()) + 3600}
    }
}, open(sys.argv[1], "w"))
PY7H
    st_out=$(cli_sni_status 2>&1 | sed 's/\x1b\[[0-9;]*m//g')
    printf '%s' "$st_out" | grep -q "203.0.113.55"
    printf '%s' "$st_out" | grep -q "1.0 MB"
    printf '%s' "$st_out" | grep -q "gemini"
    printf '%s' "$st_out" | grep -q "198.51.100.7"
    printf '%s' "$st_out" | grep -q "Alice Phone"

    # 7i. cli_users_sni_toggle (_admin, _dot, personal user) + cli_users_list SNI badge
    _u1=$(users_add "Alice Phone" "global" "")
    config_set applied_fingerprint "fp-before-sni"
    printf '1\n' | cli_users_sni_toggle >/dev/null 2>&1
    [ "$(config_get sni_admin_enabled yes)" = "no" ]
    [ "$(config_get applied_fingerprint "")" = "sni-pending" ]
    printf '2\n' | cli_users_sni_toggle >/dev/null 2>&1
    [ "$(config_get sni_dot_enabled yes)" = "no" ]
    printf '3\n' | cli_users_sni_toggle >/dev/null 2>&1
    [ "$(users_sni_disabled_ids)" = "$_u1" ]
    ulist_out=$(printf '\n' | cli_users_list 2>&1 | sed 's/\x1b\[[0-9;]*m//g')
    printf '%s' "$ulist_out" | grep -q "users_c_sni_badge_off"
)
then
    ok "SSH Wizard & CLI SNI Proxy controls (v1.3.5 Wave 1C): presets, enable/disable, wizard_sni, show_plan, cli_sni_{toggle,presets,status} & cli_users_sni_toggle passed"
else
    bad "SSH Wizard & CLI SNI Proxy controls (v1.3.5 Wave 1C) tests failed"
fi

echo "== 8. #355 [S1] sni_apply preflight rollback & wizard_deploy direct-:443 fallback =="
if (
    set -euo pipefail
    S8="$WORK/s8"
    mkdir -p "$S8/etc/dnsdist" "$S8/opt/sni" "$S8/var/filters" "$S8/run-sni" "$S8/units" "$S8/certs"
    touch "$S8/certs/fullchain.pem" "$S8/certs/privkey.pem"

    export GODNS_DIR="$S8/opt"
    export GODNS_ETC="$S8/etc"
    export GODNS_CONFIG="$S8/opt/config.json"
    export GODNS_USERS_FILE="$S8/etc/users.json"
    export GODNS_STATS_DIR="$S8/var"
    export GODNS_FILTERS_VAR="$S8/var/filters"
    export DNSDIST_ETC="$S8/etc/dnsdist"
    export DNSDIST_CONF="$S8/etc/dnsdist/dnsdist.conf"
    export GODNS_LIB_DIR="$REPO/lib"
    export GODNS_SNI_APP_DIR="$S8/opt/sni"
    export GODNS_SNI_SRC_DIR="$REPO/godns-web"
    export GODNS_SNI_UNIT="godns-sni"
    export GODNS_SNI_UNIT_DIR="$S8/units"
    export GODNS_SNI_CONF="$S8/etc/sni-config.json"
    export GODNS_SNI_DOMAINS="$S8/etc/sni-domains.list"
    export GODNS_SNI_RUN_DIR="$S8/run-sni"
    export GODNS_SNI_STATS_PERSIST="$S8/var/sni-stats.json"
    export GODNS_SNI_SKIP_LO_CHECK=1
    export GODNS_OFFLINE_TESTS=1
    export GODNS_UPSTREAMS="cloudflare|dot|1.1.1.1|853|one.one.one.one|"

    S8_LOG="$S8/calls.log"
    S8_ACTIVE="$S8/sni_active"
    : > "$S8_LOG"

    systemctl() {
        printf 'systemctl %s\n' "$*" >> "$S8_LOG"
        case "${1:-}" in
            is-active) [ -f "$S8_ACTIVE" ] && return 0 || return 3 ;;
            restart|start)
                case "$*" in *godns-sni*) touch "$S8_ACTIVE" ;; esac
                return 0 ;;
            reload) [ -f "$S8_ACTIVE" ] && return 0 || return 1 ;;
            disable|stop)
                case "$*" in *godns-sni*) rm -f "$S8_ACTIVE" ;; esac
                return 0 ;;
        esac
        return 0
    }
    userdel() { return 0; }
    useradd() { return 0; }
    sleep() { return 0; }

    . "$REPO/lib/common.sh"
    t()  { printf '%s' "${1:-}"; }
    tf() { printf '%s:%s' "${1:-}" "${2:-}"; }
    . "$REPO/lib/users.sh"
    . "$REPO/lib/engines/dnsdist.sh"
    . "$REPO/lib/sni.sh"

    eval "$(sed -n '/^wizard_deploy()/,/^}/p' "$REPO/godns.sh")"

    DNSDIST_HAS_PROXY_PROTO="yes"
    engine_apply() {
        printf 'engine_apply sni=%s\n' "$(config_get sni_proxy_enabled no)" >> "$S8_LOG"
        dnsdist_render_config "$DNSDIST_CONF" >/dev/null 2>&1
    }
    wait_for_cloud_init() { return 0; }
    ensure_packages() { return 0; }
    engine_install() { return 0; }
    engine_service_user() { printf '_dnsdist'; }
    certs_grant_read_access() { return 0; }
    users_ensure_init() { return 0; }
    filters_ensure_init() { return 0; }
    godns_logs_apply_all() { return 0; }
    godns_stats_install() { return 0; }
    certs_setup_renewal_reaction() { return 0; }
    firewall_open_ports() { return 0; }
    engine_is_running() { return 0; }
    engine_status() { return 0; }

    config_set domain "dns.example.org"
    config_set doh_port "443"
    config_set dot_port "853"
    config_set dot_enabled "no"
    config_set doh_path "/SecretPath123456"
    config_set bind_ip "203.0.113.55"
    config_set bind_ip6 "none"
    config_set cert_path "$S8/certs/fullchain.pem"
    config_set key_path "$S8/certs/privkey.pem"
    config_set cert_file "$S8/certs/fullchain.pem"
    config_set key_file "$S8/certs/privkey.pem"
    config_set console_key "ZmFrZWtleWZha2VrZXlmYWtla2V5ZmFrZWtleTEyMzQ="
    config_set sni_internal_doh_port "10443"
    config_set sni_spoof_ipv4 "203.0.113.55"
    config_set sni_spoof_ipv6 ""
    printf 'gemini.google.com\n' > "$GODNS_SNI_DOMAINS"

    # 8a. Inactive godns-sni + preflight failure (_sni_check_loopback_bind fails)
    #     while dnsdist.conf was previously in SNI loopback mode -> rolls back to
    #     sni_proxy_enabled="no" and re-renders dnsdist.conf on external 203.0.113.55:443!
    rm -f "$S8_ACTIVE"
    config_set sni_proxy_enabled "yes"
    dnsdist_render_config "$DNSDIST_CONF" >/dev/null 2>&1
    grep -qF "127.0.0.1:10443" "$DNSDIST_CONF"
    _sni_check_loopback_bind() { return 1; }
    if sni_apply 2>/dev/null; then
        echo "FAIL: sni_apply must fail when loopback preflight fails" >&2
        exit 1
    fi
    [ "$(config_get sni_proxy_enabled yes)" = "no" ]
    grep -qF "addDOHLocal('203.0.113.55:443'" "$DNSDIST_CONF"
    ! grep -qF "127.0.0.1:10443" "$DNSDIST_CONF"
    ! grep -qF "setProxyProtocolACL" "$DNSDIST_CONF"

    # 8b. Active godns-sni + reload preflight failure -> MUST NOT stop healthy
    #     running godns-sni or flip sni_proxy_enabled="no"!
    touch "$S8_ACTIVE"
    config_set sni_proxy_enabled "yes"
    : > "$S8_LOG"
    if sni_apply 2>/dev/null; then
        echo "FAIL: sni_apply must fail on preflight even when active" >&2
        exit 1
    fi
    [ "$(config_get sni_proxy_enabled no)" = "yes" ]
    [ -f "$S8_ACTIVE" ]
    ! grep -qE "systemctl (disable|stop) .*godns-sni" "$S8_LOG"

    # 8c. wizard_deploy on fresh/re-run (godns-sni inactive, pre-existing sni-domains.list)
    #     when sni_apply fails preflight -> wizard_deploy succeeds, logs sni_deploy_warn,
    #     leaves sni_proxy_enabled="no" and dnsdist.conf on external 203.0.113.55:443!
    rm -f "$S8_ACTIVE"
    config_set sni_proxy_enabled "yes"
    : > "$S8_LOG"
    wd_out=$(wizard_deploy 2>&1)
    printf '%s' "$wd_out" | grep -q "sni_deploy_warn"
    [ "$(config_get sni_proxy_enabled yes)" = "no" ]
    grep -qF "addDOHLocal('203.0.113.55:443'" "$DNSDIST_CONF"
    ! grep -qF "127.0.0.1:10443" "$DNSDIST_CONF"
    ! grep -qF "proxyProtocolOutsideTLS" "$DNSDIST_CONF"

    # 8d. wizard_deploy explicit fallback even if sni_apply returns 1 without self-rollback
    rm -f "$S8_ACTIVE"
    config_set sni_proxy_enabled "yes"
    sni_apply() { return 1; }
    wd_out2=$(wizard_deploy 2>&1)
    printf '%s' "$wd_out2" | grep -q "sni_deploy_warn"
    [ "$(config_get sni_proxy_enabled yes)" = "no" ]
    grep -qF "addDOHLocal('203.0.113.55:443'" "$DNSDIST_CONF"
    ! grep -qF "127.0.0.1:10443" "$DNSDIST_CONF"
)
then
    ok "#355 [S1]: sni_apply inactive preflight rollback, active-proxy preservation & wizard_deploy direct-:443 fallback passed"
else
    bad "#355 [S1]: sni_apply preflight rollback / wizard_deploy fallback test failed"
fi

echo "== 9. v1.3.6 Wave 3A: Cloudflare WARP egress, goWARP coexistence, 26.04 probe, SSH-safety & sni hardening =="
if (
    set -euo pipefail
    S9="$WORK/s9"
    mkdir -p "$S9/etc" "$S9/opt/sni" "$S9/var" "$S9/run-sni" "$S9/units" \
             "$S9/warp-manager" "$S9/bin" "$S9/rsyslog.d" "$S9/cf-logs"

    export GODNS_DIR="$S9/opt"
    export GODNS_ETC="$S9/etc"
    export GODNS_CONFIG="$S9/opt/config.json"
    export GODNS_STATS_DIR="$S9/var"
    export GODNS_LIB_DIR="$REPO/lib"
    export GODNS_SNI_APP_DIR="$S9/opt/sni"
    export GODNS_SNI_SRC_DIR="$REPO/godns-web"
    export GODNS_SNI_UNIT="godns-sni"
    export GODNS_SNI_UNIT_DIR="$S9/units"
    export GODNS_SNI_CONF="$S9/etc/sni-config.json"
    export GODNS_SNI_DOMAINS="$S9/etc/sni-domains.list"
    export GODNS_SNI_RUN_DIR="$S9/run-sni"
    export GODNS_SNI_STATS_PERSIST="$S9/var/sni-stats.json"
    export GODNS_SNI_SKIP_LO_CHECK=1
    export GODNS_OFFLINE_TESTS=1

    export GODNS_WARP_LOCK="$S9/warp.lock"
    export GODNS_WARP_MANAGER_DIR="$S9/warp-manager"
    export GODNS_WARP_MANAGER_CONF="$S9/warp-manager/config"
    export GODNS_GOWARP_BIN="$S9/bin/gowarp"
    export GODNS_WARP_RSYSLOG_CONF="$S9/rsyslog.d/99-godns-warp-silence.conf"
    export GODNS_WARP_LOG_DIR="$S9/cf-logs"
    export GODNS_WARP_SYSLOG_FILES="$S9/syslog"
    export GODNS_WARP_CONNECT_WAIT=2
    export GODNS_WARP_SKIP_JOURNAL_VACUUM=1

    S9_LOG="$S9/calls.log"
    S9_SYNC_CALLS="$S9/sync.log"
    : > "$S9_LOG"
    : > "$S9_SYNC_CALLS"

    # Mock binaries in PATH
    cat > "$S9/bin/warp-cli" <<'SH'
#!/bin/sh
printf 'warp-cli %s\n' "$*" >> "${S9_WCLI_LOG:-/dev/null}"
shift_arg="$1"
[ "$shift_arg" = "--accept-tos" ] && shift
case "${1:-}" in
    status)
        printf 'Status update: %s\n' "${S9_WCLI_STATUS:-Connected}"
        exit 0
        ;;
    mode|set-mode)
        if [ "${S9_WCLI_MODE_FAIL:-0}" = "1" ]; then
            exit 1
        fi
        exit 0
        ;;
    proxy|set-proxy-port)
        exit 0
        ;;
    settings)
        printf 'Mode: %s\n' "${S9_WCLI_SETTINGS_MODE:-WarpWithDnsOverHttpsProxy}"
        exit 0
        ;;
    connect|disconnect)
        exit 0
        ;;
    registration)
        case "${2:-}" in
            show)
                printf 'Account type: %s\n' "${S9_WCLI_ACCT:-Limited}"
                exit 0
                ;;
            new)
                exit 0
                ;;
            license)
                if [ "${S9_WCLI_LIC_1056:-0}" = "1" ]; then
                    printf 'Error: API error 1056: device limit reached\n' >&2
                    exit 1
                fi
                if [ "${S9_WCLI_LIC_FAIL:-0}" = "1" ]; then
                    printf 'Error: invalid key\n' >&2
                    exit 1
                fi
                exit 0
                ;;
        esac
        ;;
esac
exit 0
SH
    chmod +x "$S9/bin/warp-cli"

    cat > "$S9/bin/curl" <<'SH'
#!/bin/sh
printf 'curl %s\n' "$*" >> "${S9_CURL_LOG:-/dev/null}"
case "$*" in
    *"/dists/resolute/Release"*)
        exit 22
        ;;
    *"/dists/noble/Release"*)
        exit 0
        ;;
    *"/cdn-cgi/trace"*)
        case "$*" in
            *"127.0.0.1:${S9_EXPECT_PORT:-40123}"*)
                printf 'fl=1f1\nh=www.cloudflare.com\nip=%s\nwarp=%s\n__GODNS_RTT__=0.042\n' \
                    "${S9_TRACE_IP:-104.28.1.9}" "${S9_TRACE_WARP:-plus}"
                exit 0
                ;;
            *)
                exit 7
                ;;
        esac
        ;;
esac
exit 0
SH
    chmod +x "$S9/bin/curl"

    export PATH="$S9/bin:$PATH"
    export S9_WCLI_LOG="$S9_LOG"
    export S9_CURL_LOG="$S9_LOG"

    systemctl() {
        printf 'systemctl %s\n' "$*" >> "$S9_LOG"
        case "${1:-}" in
            is-active) return 0 ;;
        esac
        return 0
    }
    userdel() { return 0; }
    useradd() { return 0; }
    sleep() { return 0; }

    . "$REPO/lib/common.sh"
    t()  { printf '%s' "${1:-}"; }
    tf() { local k="${1:-}"; shift || true; printf '%s:%s' "$k" "$*"; }
    . "$REPO/lib/sni.sh"
    . "$REPO/lib/warp.sh"
    . "$REPO/lib/webui.sh"

    for fn in wizard_sni cli_sni_warp cli_snip_local_vpn; do
        eval "$(sed -n "/^${fn}()/,/^}/p" "$REPO/godns.sh")"
    done

    config_set domain "dns.example.org"
    config_set doh_port "443"
    config_set bind_ip "203.0.113.55"
    config_set bind_ip6 "none"
    config_set sni_proxy_enabled "yes"
    config_set plain_listen "127.0.0.1:53"

    # 9a. sni_write_unit systemd hardening & _sni_sync_config custom goWARP SOCKS_PORT + auth preservation
    printf '#!/bin/sh\nexit 0\n' > "$GODNS_GOWARP_BIN"
    chmod +x "$GODNS_GOWARP_BIN"
    cat > "$GODNS_WARP_MANAGER_CONF" <<'CONF'
# safe comment $(exit 99)
MODE="3xui"
SOCKS_PORT="40123"
CONF
    sni_write_unit 2>/dev/null
    grep -qF "LimitNOFILE=65535" "$GODNS_SNI_UNIT_DIR/godns-sni.service"
    grep -qF "MemoryMax=512M" "$GODNS_SNI_UNIT_DIR/godns-sni.service"
    grep -qF "TasksMax=4096" "$GODNS_SNI_UNIT_DIR/godns-sni.service"
    grep -qF "RestartSec=1s" "$GODNS_SNI_UNIT_DIR/godns-sni.service"

    cat > "$GODNS_SNI_CONF" <<'JSON'
{"presets":["gemini"],"socks5_user":"alice","socks5_pass":"s3cr3t"}
JSON
    _sni_sync_config "10443" "203.0.113.55" ""
    python3 - "$GODNS_SNI_CONF" <<'PY9A'
import json, sys
d = json.load(open(sys.argv[1]))
assert d["warp_socks5"] == "127.0.0.1:40123", d
assert d["socks5_user"] == "alice", d
assert d["socks5_pass"] == "s3cr3t", d
PY9A
    sni_presets_set "gemini,claude" 2>/dev/null
    python3 - "$GODNS_SNI_CONF" <<'PY9A2'
import json, sys
d = json.load(open(sys.argv[1]))
assert d["presets"] == ["gemini", "claude"], d
assert d["warp_socks5"] == "127.0.0.1:40123", d
assert d["socks5_user"] == "alice", d
assert d["socks5_pass"] == "s3cr3t", d
PY9A2

    # 9b. Key validation & masking
    warp_is_valid_plus_key "ABCD-EFGH-IJKL-9876"
    warp_is_valid_plus_key "12345678-ABCDEFGH-87654321"
    ! warp_is_valid_plus_key "bad-key"
    ! warp_is_valid_plus_key "ABCD-EFGH-IJKL-9876;rm"
    [ "$(warp_mask_key "ABCD-EFGH-IJKL-9876")" = "***-***-***-9876" ]

    # 9c. Ubuntu 26.04 (resolute) APT codename probe falls back to noble
    codename=$(OS_CODENAME="resolute" _warp_probe_apt_codename)
    [ "$codename" = "noble" ]

    # 9d. SSH-safety hard guard: aborts closed and NEVER calls connect when proxy mode fails
    : > "$S9_LOG"
    if S9_WCLI_MODE_FAIL=1 warp_connect 40123 >/dev/null 2>&1; then
        echo "FAIL: warp_connect must abort when proxy mode fails" >&2
        exit 1
    fi
    [ "$GODNS_WARP_LAST_REASON" = "proxy-mode-failed" ]
    ! grep -qE 'warp-cli .* connect($| )' "$S9_LOG"

    : > "$S9_LOG"
    if S9_WCLI_SETTINGS_MODE="Warp" warp_connect 40123 >/dev/null 2>&1; then
        echo "FAIL: warp_connect must abort when settings mode is not proxy" >&2
        exit 1
    fi
    [ "$GODNS_WARP_LAST_REASON" = "proxy-mode-failed" ]
    ! grep -qE 'warp-cli .* connect($| )' "$S9_LOG"

    # 9e. goWARP pro coexistence: reuses port 40123, never re-registers, activates SNI egress
    sni_sync_after_reconfigure() { printf 'synced\n' >> "$S9_SYNC_CALLS"; return 0; }
    : > "$S9_LOG"
    : > "$S9_SYNC_CALLS"
    st_j=$(S9_EXPECT_PORT=40123 S9_TRACE_WARP=plus S9_TRACE_IP=104.28.1.9 warp_status_json --probe)
    python3 - "$st_j" <<'PY9E1'
import json, sys
d = json.loads(sys.argv[1])
assert d["ok"] is True and d["installed"] is True
assert d["gowarp_managed"] is True and d["gowarp_cli"] is True
assert d["connected"] is True and d["tier"] == "plus"
assert d["socks_port"] == 40123 and d["egress_ip"] == "104.28.1.9"
assert d["rtt_ms"] == 42, d
PY9E1

    setup_j=$(S9_EXPECT_PORT=40123 S9_TRACE_WARP=plus S9_TRACE_IP=104.28.1.9 warp_oneclick_setup "" "yes")
    python3 - "$setup_j" "$GODNS_SNI_CONF" <<'PY9E2'
import json, os, sys
d = json.loads(sys.argv[1])
assert d["ok"] is True and d["tier"] == "plus" and d["socks_port"] == 40123
assert d["sni_activated"] is True and d["gowarp_cli"] is True, d
cfg = json.load(open(sys.argv[2]))
assert cfg["exit_mode"] == "warp" and cfg["warp_socks5"] == "127.0.0.1:40123", cfg
assert oct(os.stat(sys.argv[2]).st_mode & 0o777) == "0o640"
PY9E2
    ! grep -qE 'registration new| register($| )' "$S9_LOG"
    grep -qF "synced" "$S9_SYNC_CALLS"

    # 9f. Key apply via GODNS_WARP_KEY_FILE: rsyslog silencer, in-place 0640 syslog scrub (inode preserved, zero journalctl vacuum), 1056, Free, Plus, zero leaks
    KF="$S9/secret.key"
    printf 'ABCD-EFGH-IJKL-9876\n' > "$KF"
    chmod 0600 "$KF"
    printf 'secret warp-svc registration license ABCD-EFGH-IJKL-9876\n' > "$S9/cf-logs/cfwarp_service_log.txt"
    printf 'kernel: ok\nDec 29 warp-svc[123]: license ABCD-EFGH-IJKL-9876\n' > "$S9/syslog"
    printf 'sshd: clean syslog untouched\n' > "$S9/syslog-clean"
    chmod 0640 "$S9/syslog" "$S9/syslog-clean"
    export GODNS_WARP_SYSLOG_FILES="$S9/syslog $S9/syslog-clean"
    S9_JCTL_LOG="$S9/jctl.log"
    : > "$S9_JCTL_LOG"
    journalctl() { printf 'journalctl %s\n' "$*" >> "$S9_JCTL_LOG"; return 0; }
    _ino_before=$(python3 -c 'import os,sys; print(os.stat(sys.argv[1]).st_ino)' "$S9/syslog")
    _ino_clean_before=$(python3 -c 'import os,sys; print(os.stat(sys.argv[1]).st_ino)' "$S9/syslog-clean")

    rc1056=0
    out1056=$(GODNS_WARP_KEY_FILE="$KF" S9_WCLI_LIC_1056=1 warp_apply_key "" 2>&1) || rc1056=$?
    [ "$rc1056" -eq 2 ]
    [ "$GODNS_WARP_LAST_REASON" = "device-limit-1056" ]
    [ -f "$GODNS_WARP_RSYSLOG_CONF" ]
    grep -qF ':programname, isequal, "warp-svc" stop' "$GODNS_WARP_RSYSLOG_CONF"
    [ ! -s "$S9/cf-logs/cfwarp_service_log.txt" ]
    grep -qF "kernel: ok" "$S9/syslog"
    ! grep -qF "ABCD-EFGH-IJKL-9876" "$S9/syslog"
    ! printf '%s' "$out1056" | grep -qF "ABCD-EFGH-IJKL-9876"
    # Wave 9 [S1]: in-place syslog scrub preserves exact inode + 0640 mode, skips clean syslog, never calls journalctl --vacuum-time!
    python3 - "$S9/syslog" "$S9/syslog-clean" "$_ino_before" "$_ino_clean_before" <<'PY9S1'
import os, sys
st1 = os.stat(sys.argv[1])
st2 = os.stat(sys.argv[2])
assert str(st1.st_ino) == sys.argv[3], (st1.st_ino, sys.argv[3])
assert oct(st1.st_mode & 0o777) == "0o640", oct(st1.st_mode & 0o777)
assert str(st2.st_ino) == sys.argv[4], (st2.st_ino, sys.argv[4])
assert oct(st2.st_mode & 0o777) == "0o640", oct(st2.st_mode & 0o777)
PY9S1
    [ ! -s "$S9_JCTL_LOG" ]

    rcfree=0
    GODNS_WARP_KEY_FILE="$KF" S9_EXPECT_PORT=40123 S9_TRACE_WARP=on warp_apply_key "" >/dev/null 2>&1 || rcfree=$?
    [ "$rcfree" -eq 2 ]
    [ "$GODNS_WARP_LAST_REASON" = "key-free" ]

    outplus=$(GODNS_WARP_KEY_FILE="$KF" S9_EXPECT_PORT=40123 S9_TRACE_WARP=plus warp_apply_key "" 2>&1)
    [ "$GODNS_WARP_LAST_REASON" = "ok" ]
    [ "$(config_get warp_masked_key "")" = "***-***-***-9876" ]
    ! grep -qF "ABCD-EFGH-IJKL-9876" "$GODNS_CONFIG"
    ! printf '%s' "$outplus" | grep -qF "ABCD-EFGH-IJKL-9876"

    # 9g. lib/webui.sh webui_warp_* bridge wrappers, cli_snip_local_vpn & wizard_sni WARP opt-in
    wj_st=$(S9_EXPECT_PORT=40123 S9_TRACE_WARP=plus webui_warp_status --probe)
    python3 - "$wj_st" <<'PY9G1'
import json, sys
d = json.loads(sys.argv[1])
assert d["ok"] is True and d["tier"] == "plus" and d["socks_port"] == 40123, d
PY9G1
    if GODNS_WARP_KEY_FILE="" webui_warp_apply_key >/dev/null 2>&1; then
        echo "FAIL: webui_warp_apply_key must reject missing GODNS_WARP_KEY_FILE" >&2
        exit 1
    fi
    wj_k=$(GODNS_WARP_KEY_FILE="$KF" S9_EXPECT_PORT=40123 S9_TRACE_WARP=plus webui_warp_apply_key)
    python3 - "$wj_k" <<'PY9G2'
import json, sys
d = json.loads(sys.argv[1])
assert d["ok"] is True and d["reason"] == "ok" and d["tier"] == "plus", d
PY9G2

    vpn_out=$(cli_snip_local_vpn 2>&1 | sed 's/\x1b\[[0-9;]*m//g')
    printf '%s' "$vpn_out" | grep -qF '127.0.0.1'
    printf '%s' "$vpn_out" | grep -qF 'cn_vpn_undo_note'

    config_set sni_warp_wizard_want "no"
    printf 'y\ny\ny\n' | wizard_sni >/dev/null 2>&1
    [ "$(config_get sni_warp_wizard_want no)" = "yes" ]

    # 9h. v1.3.7 Wave 2B + v1.3.9 Wave A: sni_apply creates 0750 GODNS_SNI_LISTS_DIR and preserves v1.3.7/v1.3.9 keys (incl. custom_blocks)
    export GODNS_SNI_LISTS_DIR="$S9/var/sni-lists"
    cat > "$GODNS_SNI_CONF" <<'JSON'
{
  "presets": ["gemini", "openai"],
  "custom_blocks": [{"id": "cb_work", "name": "Work", "icon": "code", "enabled": true, "domains": ["example.org"]}],
  "warp_presets": ["gemini"],
  "warp_domains": ["example.ai"],
  "default_excludes_enabled": false,
  "external_lists": [{"id": "itdog_geoblock", "enabled": true}],
  "cgnat_v4_prefixlen": 24
}
JSON
    engine_apply() { return 0; }
    sni_apply 2>/dev/null
    [ -d "$GODNS_SNI_LISTS_DIR" ]
    python3 - "$GODNS_SNI_CONF" "$GODNS_SNI_LISTS_DIR" <<'PY9H'
import json, os, sys
d = json.load(open(sys.argv[1]))
assert d["custom_blocks"] == [{"id": "cb_work", "name": "Work", "icon": "code", "enabled": True, "domains": ["example.org"]}], d
assert d["warp_presets"] == ["gemini"], d
assert d["warp_domains"] == ["example.ai"], d
assert d["default_excludes_enabled"] is False, d
assert d["external_lists"] == [{"id": "itdog_geoblock", "enabled": True}], d
assert d["external_lists_cache_dir"] == sys.argv[2], d
assert d["cgnat_v4_prefixlen"] == 24, d
assert oct(os.stat(sys.argv[2]).st_mode & 0o777) == "0o750"
PY9H
    sni_presets_set "gemini,dev_vendors,games,streaming" 2>/dev/null
    [ "$(sni_presets_get)" = "gemini,dev_vendors,games,streaming" ]
    python3 - "$GODNS_SNI_CONF" <<'PY9H2'
import json, sys
d = json.load(open(sys.argv[1]))
assert d["custom_blocks"] == [{"id": "cb_work", "name": "Work", "icon": "code", "enabled": True, "domains": ["example.org"]}], d
assert d["warp_presets"] == ["gemini"], d
assert d["default_excludes_enabled"] is False, d
assert d["cgnat_v4_prefixlen"] == 24, d
PY9H2
)
then
    ok "v1.3.6 Wave 3A: WARP egress, goWARP coexistence, 26.04 probe, SSH-safety guard, log scrub & webui_warp_* wrappers passed"
else
    bad "v1.3.6 Wave 3A: WARP egress / sni hardening tests failed"
fi

echo "== 10. v1.3.10 Wave 1B: sni_refresh_compiled_domains, multi-IP UFW QUIC reject & wizard_sni default ON =="
if (
    set -euo pipefail
    S10="$WORK/s10"
    mkdir -p "$S10/etc" "$S10/opt/sni" "$S10/src" "$S10/var" "$S10/run-sni" "$S10/units"
    export GODNS_ETC="$S10/etc"
    export GODNS_DIR="$S10/opt"
    export GODNS_CONFIG="$S10/opt/config.json"
    export GODNS_STATS_DIR="$S10/var"
    export GODNS_SNI_CONF="$S10/etc/sni-config.json"
    export GODNS_SNI_DOMAINS="$S10/etc/sni-domains.list"
    export GODNS_SNI_UFW_MARKER="$S10/etc/.sni-ufw-udp443"
    export GODNS_SNI_RUN_DIR="$S10/run-sni"
    export GODNS_SNI_APP_DIR="$S10/opt/sni"
    export GODNS_SNI_SRC_DIR="$S10/src"
    export GODNS_SNI_UNIT_DIR="$S10/units"
    export GODNS_SNI_SKIP_LO_CHECK=1

    . "$REPO/lib/common.sh"
    t()  { printf '%s' "${1:-}"; }
    tf() { local k="${1:-}"; shift || true; printf '%s:%s' "$k" "$*"; }
    . "$REPO/lib/sni.sh"
    . "$REPO/lib/update.sh"

    eval "$(sed -n '/^wizard_sni()/,/^}/p' "$REPO/godns.sh")"

    # 10a. sni_refresh_compiled_domains + _upd_sync_and_restart_sni recompile & reload engine on same-version update
    cat > "$S10/src/sni_proxy.py" <<'PYP'
# stub proxy v1
PYP
    cat > "$S10/src/sni_catalog.py" <<'PYC'
import sys
out = sys.argv[sys.argv.index("--out") + 1]
with open(out, "w", encoding="utf-8") as fh:
    fh.write("# v1\ngemini.google.com\n")
PYC
    cp "$S10/src/sni_proxy.py" "$S10/opt/sni/sni_proxy.py"
    cp "$S10/src/sni_catalog.py" "$S10/opt/sni/sni_catalog.py"
    printf '{"presets":["gemini"]}\n' > "$GODNS_SNI_CONF"
    printf '# v1\ngemini.google.com\n' > "$GODNS_SNI_DOMAINS"
    config_set domain "dns.example.org"
    config_set doh_port "443"
    config_set bind_ip "203.0.113.55"
    config_set bind_ip6 "none"
    config_set sni_proxy_enabled "yes"

    # Unchanged catalog -> returns "unchanged"
    [ "$(sni_refresh_compiled_domains)" = "unchanged" ]

    # Updated catalog in $GODNS_SNI_SRC_DIR -> _upd_sync_and_restart_sni recompiles & calls _sni_apply_engine + restarts unit
    cat > "$S10/src/sni_catalog.py" <<'PYC2'
import sys
out = sys.argv[sys.argv.index("--out") + 1]
with open(out, "w", encoding="utf-8") as fh:
    fh.write("# v2\ngemini.google.com\noptimizationguide-pa.googleapis.com\n")
PYC2
    _s10_apply_log="$S10/apply.log"
    _s10_sc_log="$S10/sc.log"
    : > "$_s10_apply_log"; : > "$_s10_sc_log"
    _sni_apply_engine() { printf 'apply\n' >> "$_s10_apply_log"; return 0; }
    systemctl() {
        printf 'sc:%s\n' "$*" >> "$_s10_sc_log"
        return 0
    }
    sni_status() { printf 'running\n'; return 0; }
    _upd_sync_and_restart_sni "no"
    grep -qx 'optimizationguide-pa.googleapis.com' "$GODNS_SNI_DOMAINS"
    grep -qx 'apply' "$_s10_apply_log"
    grep -q '^sc:restart godns-sni$' "$_s10_sc_log"
    # Second run with same catalog -> unchanged & zero extra engine apply
    : > "$_s10_apply_log"
    [ "$(sni_refresh_compiled_domains)" = "unchanged" ]
    [ ! -s "$_s10_apply_log" ]

    # 10b. Multi-IP-safe _sni_ufw_sync_quic_reject / _sni_ufw_remove_quic_reject
    _ufw_log="$S10/ufw.log"
    _ufw_active="yes"
    ufw() {
        if [ "${1:-}" = "status" ]; then
            if [ "$_ufw_active" = "yes" ]; then
                printf 'Status: active\n'
            else
                printf 'Status: inactive\n'
            fi
            return 0
        fi
        printf 'ufw %s\n' "$*" >> "$_ufw_log"
        return 0
    }

    # Inactive ufw -> 0 modifying calls, no marker created
    : > "$_ufw_log"
    _ufw_active="no"
    _sni_ufw_sync_quic_reject
    [ ! -s "$_ufw_log" ]
    [ ! -f "$GODNS_SNI_UFW_MARKER" ]

    # Concrete IPv4 bind_ip=203.0.113.55 -> scoped rule ONLY, never bare 443/udp!
    _ufw_active="yes"
    config_set bind_ip "203.0.113.55"
    config_set bind_ip6 "none"
    _sni_ufw_sync_quic_reject
    grep -qx 'ufw reject proto udp from any to 203.0.113.55 port 443' "$_ufw_log"
    ! grep -qx 'ufw reject 443/udp' "$_ufw_log"
    [ -f "$GODNS_SNI_UFW_MARKER" ]
    grep -qx 'v4:203.0.113.55' "$GODNS_SNI_UFW_MARKER"
    [ "$(python3 -c 'import os,sys; print(oct(os.stat(sys.argv[1]).st_mode & 0o777))' "$GODNS_SNI_UFW_MARKER")" = "0o600" ]

    # Switching to wildcard bind_ip="" deletes old IPv4 rule and adds 443/udp
    : > "$_ufw_log"
    config_set bind_ip ""
    config_set bind_ip6 "none"
    _sni_ufw_sync_quic_reject
    grep -qx 'ufw delete reject proto udp from any to 203.0.113.55 port 443' "$_ufw_log"
    grep -qx 'ufw reject 443/udp' "$_ufw_log"
    grep -qx 'any' "$GODNS_SNI_UFW_MARKER"

    # Concrete dual-stack (v4 + v6) deletes old any and adds both scoped rules
    : > "$_ufw_log"
    config_set bind_ip "203.0.113.55"
    config_set bind_ip6 "2001:db8::55"
    godns_effective_bind_ip6() { printf '2001:db8::55'; }
    _sni_ufw_sync_quic_reject
    grep -qx 'ufw delete reject 443/udp' "$_ufw_log"
    grep -qx 'ufw reject proto udp from any to 203.0.113.55 port 443' "$_ufw_log"
    grep -qx 'ufw reject proto udp from any to 2001:db8::55 port 443' "$_ufw_log"

    # Disable / rollback deletes exact rules and removes marker
    : > "$_ufw_log"
    _sni_rollback "test rollback" >/dev/null 2>&1 || true
    grep -qx 'ufw delete reject proto udp from any to 203.0.113.55 port 443' "$_ufw_log"
    grep -qx 'ufw delete reject proto udp from any to 2001:db8::55 port 443' "$_ufw_log"
    [ ! -f "$GODNS_SNI_UFW_MARKER" ]

    # 10c. wizard_sni fresh-config default cur_def="y" vs explicit sni_proxy_enabled="no" default "n"
    rm -f "$GODNS_CONFIG"
    config_set domain "dns.example.org"
    config_set doh_port "443"
    config_set bind_ip "203.0.113.55"
    config_set bind_ip6 "none"
    sni_check_eligible() { return 0; }
    # Empty Enter on fresh install (sni_proxy_enabled unset) -> defaults Y -> enables SNI
    printf '\n\n' | wizard_sni >/dev/null 2>&1
    [ "$(config_get sni_proxy_enabled no)" = "yes" ]

    # Explicitly saved sni_proxy_enabled="no" + empty Enter -> stays "no"
    config_set sni_proxy_enabled "no"
    printf '\n' | wizard_sni >/dev/null 2>&1
    [ "$(config_get sni_proxy_enabled yes)" = "no" ]
)
then
    ok "v1.3.10 Wave 1B: sni_refresh_compiled_domains, multi-IP UFW QUIC reject & wizard_sni default ON passed"
else
    bad "v1.3.10 Wave 1B: sni_refresh_compiled_domains / UFW QUIC reject / wizard_sni tests failed"
fi

echo "== 11. v1.3.12 B3-01 & B3-06: no /usr/local/bin/gowarp download, goinstall hint & cli_sni_warp EOF cancel =="
if (
    set -euo pipefail
    S11="$WORK/s11"
    mkdir -p "$S11/etc" "$S11/opt" "$S11/var" "$S11/bin" "$S11/warp-manager" \
             "$S11/rsyslog.d" "$S11/cf-logs" "$S11/apt"

    export GODNS_DIR="$S11/opt"
    export GODNS_ETC="$S11/etc"
    export GODNS_CONFIG="$S11/opt/config.json"
    export GODNS_STATS_DIR="$S11/var"
    export GODNS_LIB_DIR="$REPO/lib"
    export GODNS_SNI_CONF="$S11/etc/sni-config.json"
    export GODNS_WARP_LOCK="$S11/warp.lock"
    export GODNS_WARP_MANAGER_DIR="$S11/warp-manager"
    export GODNS_WARP_MANAGER_CONF="$S11/warp-manager/config"
    export GODNS_GOWARP_BIN="$S11/bin/gowarp"
    export GODNS_WARP_RSYSLOG_CONF="$S11/rsyslog.d/99-godns-warp-silence.conf"
    export GODNS_WARP_LOG_DIR="$S11/cf-logs"
    export GODNS_WARP_CONNECT_WAIT=2
    export GH_TOKEN="ghp_fake_example_token_1234567890"

    S11_CURL_LOG="$S11/curl.log"
    : > "$S11_CURL_LOG"
    export S11_CURL_LOG

    cat > "$S11/bin/warp-cli" <<'SH'
#!/bin/sh
[ "${1:-}" = "--accept-tos" ] && shift
case "${1:-}" in
    status) printf 'Status update: Connected\n'; exit 0 ;;
    mode|set-mode|proxy|set-proxy-port|connect|disconnect) exit 0 ;;
    settings) printf 'Mode: WarpWithDnsOverHttpsProxy\n'; exit 0 ;;
    registration)
        case "${2:-}" in
            show) printf 'Account type: Free\n'; exit 0 ;;
            new) exit 0 ;;
        esac
        ;;
esac
exit 0
SH
    chmod +x "$S11/bin/warp-cli"

    cat > "$S11/bin/curl" <<'SH'
#!/bin/sh
printf 'curl %s\n' "$*" >> "${S11_CURL_LOG:-/dev/null}"
case "$*" in
    *"/cdn-cgi/trace"*)
        printf 'fl=1f1\nh=www.cloudflare.com\nip=104.28.1.9\nwarp=on\n__GODNS_RTT__=0.025\n'
        exit 0
        ;;
esac
exit 0
SH
    chmod +x "$S11/bin/curl"
    export PATH="$S11/bin:$PATH"

    systemctl() { return 0; }
    userdel() { return 0; }
    useradd() { return 0; }
    sleep() { return 0; }

    . "$REPO/lib/common.sh"
    t()  { printf '%s' "${1:-}"; }
    tf() { local k="${1:-}"; shift || true; printf '%s:%s' "$k" "$*"; }
    . "$REPO/lib/warp.sh"
    eval "$(sed -n '/^cli_sni_warp()/,/^}/p' "$REPO/godns.sh")"

    # 11a. Static & runtime B3-01 checks: _warp_maybe_install_gowarp_cli removed, no go_warp_pro download
    ! declare -F _warp_maybe_install_gowarp_cli >/dev/null 2>&1
    ! grep -q 'raw\.githubusercontent\.com/potap1978/go-all/main/gowarp/warp.sh' "$REPO/lib/warp.sh"

    sni_sync_after_reconfigure() { return 0; }
    S11_STDERR="$S11/setup.err"
    setup_out=$(warp_oneclick_setup "" "yes" 2>"$S11_STDERR")
    python3 - "$setup_out" <<'PY11'
import json, sys
d = json.loads(sys.argv[1])
assert d["ok"] is True, d
assert d["tier"] == "free", d
assert d["gowarp_cli"] is False, d
assert d["sni_activated"] is True, d
PY11
    [ ! -e "$GODNS_GOWARP_BIN" ]
    [ ! -e "$GODNS_WARP_MANAGER_CONF" ]
    ! grep -q 'go_warp_pro' "$S11_CURL_LOG"
    grep -q 'goinstall' "$S11_STDERR"

    # 11b. B3-06: cli_sni_warp action 1 + EOF on WARP+ key prompt cancels (non-zero, no setup invoked)
    S11_CALLED="$S11/setup_called"
    : > "$S11_CALLED"
    warp_oneclick_setup() {
        printf 'called\n' >> "$S11_CALLED"
        printf '{"ok":true,"tier":"free","socks_port":40000,"egress_ip":"104.28.1.9","reason":"ok"}\n'
        return 0
    }
    rc_eof=0
    printf '1\n' | cli_sni_warp >/dev/null 2>&1 || rc_eof=$?
    [ "$rc_eof" -ne 0 ]
    [ ! -s "$S11_CALLED" ]

    # Action 1 + empty Enter proceeds with Free tier setup
    rc_enter=0
    printf '1\n\n' | cli_sni_warp >/dev/null 2>&1 || rc_enter=$?
    [ "$rc_enter" -eq 0 ]
    [ -s "$S11_CALLED" ]
)
then
    ok "v1.3.12 B3-01 & B3-06: no /usr/local/bin/gowarp download, goinstall hint & cli_sni_warp EOF cancel passed"
else
    bad "v1.3.12 B3-01 & B3-06 checks failed"
fi

echo ""
if [ "$fail" -eq 0 ]; then
    echo "  ✓ test_sni.sh: all ${pass} sections passed"
    exit 0
fi
echo "  ✗ test_sni.sh: ${fail} section(s) failed (${pass} passed)"
exit 1
