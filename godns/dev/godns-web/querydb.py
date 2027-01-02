#!/usr/bin/env python3
"""goDNS pro — Compact SQLite WAL Query History & Live SSE Event Bus.

100% Python 3 stdlib. Receives high-throughput non-blocking v1 TSV datagrams
from dnsdist over AF_UNIX SOCK_DGRAM, fans them out in real time via QueryBus
to SSE subscribers (iwtsy.com-style monotonic seq + bounded per-client queue +
atomic missed-event replay), and persists dictionary-normalized rows into a
compact SQLite WAL database with configurable quota (0 = RAM-only, or
64..102400 MB) and an automatic disk-full safety reserve.

Nothing is auto-started on module import; call QueryDB.start() from server.py
main() so unit tests remain fully sandboxed.
"""

from __future__ import annotations

import collections
import contextlib
import functools
import grp
import heapq
import importlib.util
import ipaddress
import json
import os
import queue
import socket
import sqlite3
import stat
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Iterable, Iterator, Mapping, Sequence

# ── Outcome enum (integer stored in SQLite queries.outcome) ──────────────
OUTCOME_UPSTREAM = 0
OUTCOME_CACHE = 1
OUTCOME_BLOCKED_LIST = 2
OUTCOME_BLOCKED_CUSTOM = 3
OUTCOME_ALLOWED_RULE = 4
OUTCOME_PAUSED = 5
OUTCOME_ERROR = 6
OUTCOME_SNI_PROXY = 7

OUTCOME_NAMES: dict[int, str] = {
    OUTCOME_UPSTREAM: "upstream",
    OUTCOME_CACHE: "cache",
    OUTCOME_BLOCKED_LIST: "blocked_list",
    OUTCOME_BLOCKED_CUSTOM: "blocked_custom",
    OUTCOME_ALLOWED_RULE: "allowed_rule",
    OUTCOME_PAUSED: "paused",
    OUTCOME_ERROR: "error",
    OUTCOME_SNI_PROXY: "sni_proxy",
}

OUTCOME_FILTER_ALIASES: dict[str, tuple[int, ...]] = {
    "0": (OUTCOME_UPSTREAM,),
    "upstream": (OUTCOME_UPSTREAM,),
    "1": (OUTCOME_CACHE,),
    "cache": (OUTCOME_CACHE,),
    "cached": (OUTCOME_CACHE,),
    "2": (OUTCOME_BLOCKED_LIST,),
    "blocked_list": (OUTCOME_BLOCKED_LIST,),
    "3": (OUTCOME_BLOCKED_CUSTOM,),
    "blocked_custom": (OUTCOME_BLOCKED_CUSTOM,),
    "blocked": (OUTCOME_BLOCKED_LIST, OUTCOME_BLOCKED_CUSTOM),
    "4": (OUTCOME_ALLOWED_RULE,),
    "allowed": (OUTCOME_ALLOWED_RULE,),
    "allowed_rule": (OUTCOME_ALLOWED_RULE,),
    "5": (OUTCOME_PAUSED,),
    "paused": (OUTCOME_PAUSED,),
    "6": (OUTCOME_ERROR,),
    "error": (OUTCOME_ERROR,),
    "errors": (OUTCOME_ERROR,),
    "7": (OUTCOME_SNI_PROXY,),
    "sni": (OUTCOME_SNI_PROXY,),
    "sni_proxy": (OUTCOME_SNI_PROXY,),
}

QTYPE_MAP: dict[int, str] = {
    1: "A",
    2: "NS",
    5: "CNAME",
    6: "SOA",
    12: "PTR",
    15: "MX",
    16: "TXT",
    28: "AAAA",
    33: "SRV",
    43: "DS",
    46: "RRSIG",
    48: "DNSKEY",
    52: "TLSA",
    64: "SVCB",
    65: "HTTPS",
    255: "ANY",
    257: "CAA",
}
QTYPE_BY_NAME: dict[str, int] = {v: k for k, v in QTYPE_MAP.items()}

RCODE_MAP: dict[int, str] = {
    0: "NOERROR",
    1: "FORMERR",
    2: "SERVFAIL",
    3: "NXDOMAIN",
    4: "NOTIMP",
    5: "REFUSED",
}

WINDOW_SECONDS: dict[str, int] = {
    "5m": 300,
    "15m": 900,
    "1h": 3600,
    "6h": 21600,
    "24h": 86400,
    "1d": 86400,
    "7d": 604800,
    "30d": 2592000,
}

MIN_QUOTA_MB = 64
MAX_QUOTA_MB = 102400
DEFAULT_RING_SIZE = 1000
DEFAULT_SUB_QUEUE_SIZE = 256
DEFAULT_FLUSH_INTERVAL_S = 0.2
DEFAULT_FLUSH_BATCH_SIZE = 500
DEFAULT_PRUNE_CHUNK_ROWS = 2500
MAX_PRUNE_CHUNK_ROWS = 4000
PRUNE_VACUUM_PAGES = 256
COVERING_FASTPATH_MIN_ROWS = 40000
USER_TELEMETRY_CACHE_TTL_S = 1.0
TOP_DOMAINS_CACHE_TTL_S = 1.0
TOP_DOMAINS_CACHE_MAX = 64
MIN_SAFETY_RESERVE_BYTES = 1024 * 1024 * 1024  # 1 GiB
# Characters that can appear inside normalized IPv4/IPv6 addresses (or '?' placeholder).
# Any `q=` filter containing characters outside this set cannot match `q_clients.ip`.
_IP_SEARCH_CHARS = frozenset("0123456789abcdef.:?")
# SQLite >= 3.32 supports 32766 bind variables (older: 999); keep inline IN lists
# safely below the bind limit so selective domain searches avoid LIKE subqueries.
_INLINE_DOMAIN_ID_LIMIT = 800 if sqlite3.sqlite_version_info >= (3, 32, 0) else 400
_EXPORT_DOM_CACHE_MAX = 8192
_EXPORT_CLI_PRELOAD_MAX = 10000
_EXPORT_CLI_CACHE_MAX = 4096


def _match_domain_pattern_py(dom: str, pat: str) -> bool:
    """Match a lowercased domain name against `*.suffix`, `=exact`, or substring pattern."""
    if pat.startswith("*."):
        base = pat[2:].rstrip(".")
        return dom == base or dom.endswith("." + base)
    if pat.startswith("="):
        return dom == pat[1:].rstrip(".")
    return pat in dom


def _resolve_uid_from_map(users_map: dict[str, tuple[str, str]], uid: str) -> tuple[str, str]:
    if not uid or uid == "_admin":
        return "Admin", "admin"
    if uid == "_dot":
        return "DoT", "dot"
    hit = users_map.get(uid)
    if hit is not None:
        return hit
    return uid, ""
EST_DEFAULT_BYTES_PER_ROW = 80.0
_PROTECTED_SOCK_PARENTS = frozenset({
    "/",
    "/run",
    "/var/run",
    "/tmp",
    "/var",
    "/etc",
    "/private/tmp",
    "/private/var",
})


def qtype_name(num: int) -> str:
    return QTYPE_MAP.get(num, f"TYPE{num}")


def rcode_name(num: int) -> str:
    return RCODE_MAP.get(num, f"RCODE{num}")


def parse_qtype_filter(raw: str) -> int | None:
    s = (raw or "").strip().upper()
    if not s:
        return None
    if s in QTYPE_BY_NAME:
        return QTYPE_BY_NAME[s]
    if s.startswith("TYPE") and s[4:].isdigit():
        val = int(s[4:])
        return val if 0 <= val <= 65535 else None
    if s.isdigit():
        val = int(s)
        return val if 0 <= val <= 65535 else None
    return -1  # explicit invalid filter -> match nothing


def parse_outcomes_filter(raw: str) -> tuple[int, ...] | None:
    s = (raw or "").strip().lower()
    if not s or s == "all":
        return None
    out: list[int] = []
    for part in s.split(","):
        tok = part.strip()
        if not tok:
            continue
        mapped = OUTCOME_FILTER_ALIASES.get(tok)
        if mapped is None:
            return ()  # explicit unknown outcome -> match nothing
        for code in mapped:
            if code not in out:
                out.append(code)
    return tuple(out)


def _clean_text(raw: str, max_len: int = 128) -> str:
    if not raw:
        return ""
    s = "".join(ch for ch in raw.strip() if 0x20 <= ord(ch) < 0x7F or ord(ch) > 0x9F)
    return s[:max_len]


def _parse_int(raw: str, default: int = 0, lo: int = 0, hi: int = 2147483647) -> int:
    try:
        v = int(raw.strip())
    except (ValueError, AttributeError):
        return default
    if v < lo:
        return lo
    if v > hi:
        return hi
    return v


def _strip_ip_port(raw: str) -> str:
    s = (raw or "").strip()
    if not s:
        return "?"
    if s.startswith("["):
        end = s.find("]")
        if end > 1:
            s = s[1:end]
    else:
        # IPv4:port has exactly one colon; bare IPv6 has >=2 colons.
        if s.count(":") == 1:
            host, port = s.rsplit(":", 1)
            if port.isdigit():
                s = host
    if "%" in s:
        s = s.split("%", 1)[0]
    try:
        ip_obj = ipaddress.ip_address(s)
        if isinstance(ip_obj, ipaddress.IPv6Address) and ip_obj.ipv4_mapped is not None:
            return str(ip_obj.ipv4_mapped)
        return str(ip_obj)
    except ValueError:
        cleaned = _clean_text(s, 64)
        return cleaned or "?"


def _norm_proto(raw: str) -> str:
    s = (raw or "").strip().lower()
    if s in ("doudp", "dotcp", "do53", "udp", "tcp", "dns", "plain") or s.startswith("do53"):
        return "Do53"
    if s in ("doh", "doh3", "dns over https", "dns over http/3") or s.startswith("doh"):
        return "DoH"
    if s in ("dot", "dns over tls"):
        return "DoT"
    if s in ("doq", "dns over quic") or s.startswith("doq"):
        return "DoQ"
    cleaned = _clean_text(raw or "", 16)
    return cleaned or "DoH"


def _norm_qname(raw: str) -> str:
    s = (raw or "").strip().rstrip(".").lower()
    if not s or len(s) > 253:
        return ""
    for ch in s:
        o = ord(ch)
        if o <= 0x20 or o == 0x7F:
            return ""
    return s


def _like_escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def parse_datagram(raw: bytes | str) -> dict[str, Any] | None:
    """Parse a v1 TSV datagram from dnsdist into a normalized query dict.

    Wire format (14 tab-separated fields):
      v1\\t<kind>\\t<uid>\\t<client_ip>\\t<proto>\\t<qname>\\t<qtype_num>\\t
      <rcode_num>\\t<min_ttl_sec>\\t<lat_us>\\t<backend_name>\\t
      <blocked_flag>\\t<allowed_flag>\\t<frule>
    """
    if isinstance(raw, bytes):
        text = raw.decode("utf-8", "replace")
    elif isinstance(raw, str):
        text = raw
    else:
        return None
    line = text.rstrip("\r\n")
    if not line:
        return None
    parts = line.split("\t")
    if len(parts) < 14 or parts[0] != "v1":
        return None

    kind = parts[1].strip().lower()
    if kind not in ("ups", "cache", "self"):
        kind = "ups"

    uid = _clean_text(parts[2], 64) or "_admin"
    ip = _strip_ip_port(parts[3])
    proto = _norm_proto(parts[4])
    qname = _norm_qname(parts[5])
    if not qname:
        return None

    qtype_num = _parse_int(parts[6], 0, 0, 65535)
    rcode_num = _parse_int(parts[7], 0, 0, 65535)
    ttl = _parse_int(parts[8], -1, -1, 2147483647)
    lat_us = _parse_int(parts[9], 0, 0, 600_000_000)
    backend = _clean_text(parts[10], 128)
    blocked_flag = parts[11].strip().lower() in ("1", "true", "yes")
    allowed_flag = parts[12].strip().lower() in ("1", "true", "yes")
    frule = _clean_text(parts[13], 128)
    frule_lc = frule.lower()

    if blocked_flag:
        if frule_lc.startswith("custom") or frule_lc in ("custom_block", "custom.rules"):
            outcome = OUTCOME_BLOCKED_CUSTOM
            source = frule or "custom"
        else:
            outcome = OUTCOME_BLOCKED_LIST
            source = frule or "filter"
    elif kind == "self" and frule_lc in ("paused", "disabled", "user_paused"):
        outcome = OUTCOME_PAUSED
        source = frule or "paused"
    elif allowed_flag:
        outcome = OUTCOME_ALLOWED_RULE
        if kind == "ups" and backend:
            source = backend
        elif kind == "cache":
            source = "cache"
        else:
            source = frule or "allow"
    elif frule_lc == "sni" and rcode_num not in (1, 2, 4, 5):
        outcome = OUTCOME_SNI_PROXY
        source = "sni_proxy"
    elif kind == "cache":
        outcome = OUTCOME_CACHE
        source = "cache"
    elif rcode_num in (1, 2, 4, 5) or kind == "self":
        outcome = OUTCOME_ERROR
        source = backend or frule or ("self" if kind == "self" else "upstream")
    else:
        outcome = OUTCOME_UPSTREAM
        source = backend or "upstream"

    return {
        "kind": kind,
        "user_id": uid,
        "ip": ip,
        "proto": proto,
        "domain": qname,
        "qtype_num": qtype_num,
        "rcode_num": rcode_num,
        "ttl": ttl,
        "lat_us": lat_us,
        "outcome": outcome,
        "source": source,
    }


class _StreamSlot:
    """Per-SSE-client bounded queue + resync overflow marker."""

    __slots__ = ("queue", "needs_resync", "closed")

    def __init__(self, maxsize: int = DEFAULT_SUB_QUEUE_SIZE) -> None:
        self.queue: queue.Queue[dict[str, Any] | None] = queue.Queue(maxsize=maxsize)
        self.needs_resync = False
        self.closed = False


class QueryBus:
    """In-memory ring buffer, rolling 60s counters, and SSE subscriber fan-out."""

    def __init__(self, ring_size: int = DEFAULT_RING_SIZE, sub_queue_size: int = DEFAULT_SUB_QUEUE_SIZE) -> None:
        self._lock = threading.Lock()
        self._seq = 0
        self._ring: collections.deque[dict[str, Any]] = collections.deque(maxlen=max(16, int(ring_size)))
        self._sub_queue_size = max(16, int(sub_queue_size))
        self._subs: set[_StreamSlot] = set()
        # 60 1-second buckets: [epoch_sec, total, blocked, cached]
        self._buckets: list[list[int]] = [[0, 0, 0, 0] for _ in range(60)]

    def seed_seq(self, seq: int) -> None:
        with self._lock:
            if seq > self._seq:
                self._seq = int(seq)

    @property
    def seq(self) -> int:
        with self._lock:
            return self._seq

    def publish(self, event_body: dict[str, Any], ts_ms: int) -> dict[str, Any]:
        """Assign monotonic seq/id, append to ring, update 60s counters, notify subscribers."""
        sec = int(ts_ms // 1000)
        oc = int(event_body.get("outcome_code", OUTCOME_UPSTREAM))
        is_blocked = 1 if oc in (OUTCOME_BLOCKED_LIST, OUTCOME_BLOCKED_CUSTOM) else 0
        is_cached = 1 if oc == OUTCOME_CACHE else 0

        with self._lock:
            self._seq += 1
            seq = self._seq
            ev = dict(event_body)
            ev["id"] = seq
            ev["ts_ms"] = ts_ms
            self._ring.append(ev)

            slot_b = self._buckets[sec % 60]
            if slot_b[0] != sec:
                slot_b[0] = sec
                slot_b[1] = 1
                slot_b[2] = is_blocked
                slot_b[3] = is_cached
            else:
                slot_b[1] += 1
                slot_b[2] += is_blocked
                slot_b[3] += is_cached

            for sub in list(self._subs):
                if sub.closed:
                    continue
                try:
                    sub.queue.put_nowait(ev)
                except queue.Full:
                    sub.needs_resync = True
        return ev

    def subscribe(self, since_seq: int = 0) -> tuple[_StreamSlot, int, bool, list[dict[str, Any]]]:
        """Atomically subscribe and compute missed items or resync flag."""
        sub = _StreamSlot(maxsize=self._sub_queue_size)
        with self._lock:
            cur_seq = self._seq
            self._subs.add(sub)
            resync = False
            missed: list[dict[str, Any]] = []
            if since_seq > 0:
                if since_seq > cur_seq:
                    resync = True
                elif since_seq < cur_seq:
                    if not self._ring:
                        resync = True
                    else:
                        oldest_id = int(self._ring[0]["id"])
                        if since_seq < oldest_id - 1:
                            resync = True
                        else:
                            missed = [ev for ev in self._ring if int(ev["id"]) > since_seq]
        return sub, cur_seq, resync, missed

    def unsubscribe(self, sub: _StreamSlot) -> None:
        with self._lock:
            sub.closed = True
            self._subs.discard(sub)

    def close_all(self) -> None:
        with self._lock:
            subs = list(self._subs)
            self._subs.clear()
            for sub in subs:
                sub.closed = True
                try:
                    sub.queue.put_nowait(None)
                except queue.Full:
                    try:
                        sub.queue.get_nowait()
                    except queue.Empty:
                        pass
                    try:
                        sub.queue.put_nowait(None)
                    except queue.Full:
                        pass

    def clear_ring(self) -> None:
        with self._lock:
            self._ring.clear()
            for b in self._buckets:
                b[0] = b[1] = b[2] = b[3] = 0

    def snapshot(self) -> list[dict[str, Any]]:
        with self._lock:
            return list(self._ring)

    def ring_len(self) -> int:
        with self._lock:
            return len(self._ring)

    def stats(self, now_s: float | None = None) -> dict[str, Any]:
        now_sec = int(now_s if now_s is not None else time.time())
        cutoff = now_sec - 59
        total_1m = 0
        blocked_1m = 0
        cached_1m = 0
        with self._lock:
            seq = self._seq
            for b in self._buckets:
                if b[0] >= cutoff:
                    total_1m += b[1]
                    blocked_1m += b[2]
                    cached_1m += b[3]
        return {
            "seq": seq,
            "qps": round(total_1m / 60.0, 2),
            "total_1m": total_1m,
            "blocked_1m": blocked_1m,
            "cached_1m": cached_1m,
        }


def _default_db_path() -> Path:
    explicit = os.getenv("GODNS_QUERYLOG_DB", "").strip()
    if explicit:
        return Path(explicit)
    stats_dir = os.getenv("GODNS_STATS_DIR", "").strip()
    if not stats_dir:
        stats_file = os.getenv("GODNS_STATS_FILE", "").strip()
        stats_dir = str(Path(stats_file).parent) if stats_file else "/var/lib/godns"
    return Path(stats_dir) / "querylog.db"


def _default_sock_path() -> Path:
    explicit = os.getenv("GODNS_QLOG_SOCK", "").strip()
    return Path(explicit) if explicit else Path("/run/godns/qlog.sock")


def _default_users_path() -> Path:
    explicit = os.getenv("GODNS_USERS_FILE", "").strip()
    if explicit:
        return Path(explicit)
    etc = os.getenv("GODNS_ETC", "/etc/godns").strip() or "/etc/godns"
    return Path(etc) / "users.json"


def _resolve_dnsdist_gid() -> int | None:
    for name in ("_dnsdist", "dnsdist"):
        try:
            return grp.getgrnam(name).gr_gid
        except KeyError:
            continue
    return None


def _disk_stats_for(path: Path) -> tuple[int, int]:
    """Return (free_bytes_for_nonroot, total_bytes) for the filesystem hosting path."""
    probe = path
    while not probe.exists() and probe != probe.parent:
        probe = probe.parent
    try:
        st = os.statvfs(str(probe))
        return int(st.f_bavail * st.f_frsize), int(st.f_blocks * st.f_frsize)
    except OSError:
        return 0, 0


def default_max_mb_for_path(db_path: Path) -> int:
    fs_free, _fs_total = _disk_stats_for(db_path.parent)
    return 1024 if fs_free >= 10 * 1024 * 1024 * 1024 else 256


SNI_AUTH_MAX_PREFIXES = 8192
SNI_AUTH_REFRESH_DEBOUNCE_S = 60.0
SNI_AUTH_DEFAULT_TTL_S = 86400.0

# ── Overview Analytics (v1.3.4): Window Geometry & Root-Domain Categorizer ──
ANALYTICS_WINDOWS: dict[str, tuple[int, int, int]] = {
    # key: (window_s, num_buckets, step_s)
    "1h": (3600, 60, 60),
    "24h": (86400, 48, 1800),
    "7d": (604800, 56, 10800),
    "30d": (2592000, 60, 43200),
}

ANALYTICS_CATEGORIES: tuple[str, ...] = (
    "ai",
    "messaging",
    "media",
    "cloud_os",
    "dev",
    "ads",
    "other",
)

_AI_PRESETS: frozenset[str] = frozenset({"gemini", "openai", "claude", "dev_ai"})
_SNI_PRESET_DEFAULT_ORDER: tuple[str, ...] = (
    "gemini",
    "openai",
    "claude",
    "dev_ai",
    "media_work",
)

_AD_SUBDOMAIN_LABELS: frozenset[str] = frozenset({
    "ad",
    "ads",
    "adserver",
    "adservice",
    "analytics",
    "telemetry",
    "metrics",
    "tracking",
    "tracker",
    "pixel",
    "beacon",
    "doubleclick",
})

# Most-specific suffix wins during O(labels) walk from full hostname down to eTLD+1.
_DOMAIN_CATEGORY_BASE: dict[str, str] = {
    # ── AI & LLMs ────────────────────────────────────────────────────────
    "openai.com": "ai",
    "chatgpt.com": "ai",
    "sora.com": "ai",
    "oaistatic.com": "ai",
    "oaiusercontent.com": "ai",
    "chatgpt.livekit.cloud": "ai",
    "ai.com": "ai",
    "chat.com": "ai",
    "gemini.google.com": "ai",
    "gemini.google": "ai",
    "geminiweb-pa.clients6.google.com": "ai",
    "aistudio.google.com": "ai",
    "ai.google.dev": "ai",
    "makersuite.google.com": "ai",
    "generativelanguage.googleapis.com": "ai",
    "alkalimakersuite-pa.clients6.google.com": "ai",
    "webchannel-alkalimakersuite-pa.clients6.google.com": "ai",
    "notebooklm.google.com": "ai",
    "notebooklm.google": "ai",
    "labs.google": "ai",
    "jules.google.com": "ai",
    "jules.google": "ai",
    "antigravity.google": "ai",
    "antigravity-unleash.goog": "ai",
    "cloudcode-pa.googleapis.com": "ai",
    "daily-cloudcode-pa.googleapis.com": "ai",
    "aisandbox-pa.googleapis.com": "ai",
    "idx.google.com": "ai",
    "studio.firebase.google.com": "ai",
    "gemini.gstatic.com": "ai",
    "speechs3proto2-pa.googleapis.com": "ai",
    "taskassist-pa.googleapis.com": "ai",
    "optimizationguide-pa.googleapis.com": "ai",
    "searchlabspartnerservice-pa.googleapis.com": "ai",
    "scone-pa.googleapis.com": "ai",
    "firebaseinstallations.googleapis.com": "ai",
    "geminiweb-pa.clients.google.com": "ai",
    "alkalimakersuite-pa.clients.google.com": "ai",
    "webchannel-alkalimakersuite-pa.clients.google.com": "ai",
    "alkalicore-pa.clients6.google.com": "ai",
    "alkalicore-pa.clients.google.com": "ai",
    "alkalimakersuiteapplets.pa.clients6.google.com": "ai",
    "alkalimakersuiteapplets.pa.clients.google.com": "ai",
    "appsgenaiserver-pa.googleapis.com": "ai",
    "appsgenaiserver-pa.clients6.google.com": "ai",
    "appsgenaiserver-pa.clients.google.com": "ai",
    "notebook.google.com": "ai",
    "notebook.google": "ai",
    "notebooklm-pa.googleapis.com": "ai",
    "notebooklm.googleapis.com": "ai",
    "labstailwind.pa.googleapis.com": "ai",
    "flow.google.com": "ai",
    "flow.google": "ai",
    "labs.google.com": "ai",
    "opal.google.com": "ai",
    "opal.google": "ai",
    "stitch.google.com": "ai",
    "stitch.googleapis.com": "ai",
    "antigravity.google.com": "ai",
    "antigravity-pa.googleapis.com": "ai",
    "antigravity.googleapis.com": "ai",
    "antigravity.static.usercontent.goog": "ai",
    "cloudaicompanion.googleapis.com": "ai",
    "aicode.googleapis.com": "ai",
    "aicode.clients6.google.com": "ai",
    "aicode.clients.google.com": "ai",
    "aida.googleapis.com": "ai",
    "ai.dev": "ai",
    "ai.studio": "ai",
    "generativeai.google": "ai",
    "gemma.ai": "ai",
    "g.ai": "ai",
    "google.ai": "ai",
    "anthropic.com": "ai",
    "claude.ai": "ai",
    "claude.com": "ai",
    "clau.de": "ai",
    "claudeusercontent.com": "ai",
    "cursor.com": "ai",
    "cursor.sh": "ai",
    "cursorapi.com": "ai",
    "windsurf.com": "ai",
    "codeium.com": "ai",
    "perplexity.ai": "ai",
    "pplx.ai": "ai",
    "openrouter.ai": "ai",
    "githubcopilot.com": "ai",
    "copilot-proxy.githubusercontent.com": "ai",
    "copilot.microsoft.com": "ai",
    "copilot.cloud.microsoft": "ai",
    "x.ai": "ai",
    "grok.com": "ai",
    "midjourney.com": "ai",
    "elevenlabs.io": "ai",
    "v0.dev": "ai",
    "lovable.dev": "ai",
    "replit.com": "ai",
    "huggingface.co": "ai",
    "hf.co": "ai",
    "deepseek.com": "ai",
    "mistral.ai": "ai",
    "cohere.com": "ai",
    "cohere.ai": "ai",
    "poe.com": "ai",
    "character.ai": "ai",
    "civitai.com": "ai",
    "runwayml.com": "ai",
    "suno.com": "ai",
    "suno.ai": "ai",
    "udio.com": "ai",
    "replicate.com": "ai",
    "together.ai": "ai",
    "groq.com": "ai",
    "fireworks.ai": "ai",
    "cerebras.ai": "ai",
    "deepl.com": "ai",
    # ── Messaging & Social ───────────────────────────────────────────────
    "telegram.org": "messaging",
    "t.me": "messaging",
    "telegram.me": "messaging",
    "telesco.pe": "messaging",
    "tdesktop.com": "messaging",
    "telegra.ph": "messaging",
    "cdn-telegram.org": "messaging",
    "fragment.com": "messaging",
    "whatsapp.com": "messaging",
    "whatsapp.net": "messaging",
    "wa.me": "messaging",
    "discord.com": "messaging",
    "discord.gg": "messaging",
    "discordapp.com": "messaging",
    "discordapp.net": "messaging",
    "discord.media": "messaging",
    "discordstatus.com": "messaging",
    "signal.org": "messaging",
    "whispersystems.org": "messaging",
    "vk.com": "messaging",
    "vk.ru": "messaging",
    "vk.me": "messaging",
    "userapi.com": "messaging",
    "vkuservideo.net": "messaging",
    "vkuseraudio.net": "messaging",
    "vk-cdn.net": "messaging",
    "mycdn.me": "messaging",
    "ok.ru": "messaging",
    "instagram.com": "messaging",
    "cdninstagram.com": "messaging",
    "ig.me": "messaging",
    "x.com": "messaging",
    "twitter.com": "messaging",
    "twimg.com": "messaging",
    "t.co": "messaging",
    "tweetdeck.com": "messaging",
    "reddit.com": "messaging",
    "redd.it": "messaging",
    "redditmedia.com": "messaging",
    "redditstatic.com": "messaging",
    "redditinc.com": "messaging",
    "facebook.com": "messaging",
    "fb.com": "messaging",
    "fbcdn.net": "messaging",
    "messenger.com": "messaging",
    "threads.net": "messaging",
    "threads.com": "messaging",
    "meta.com": "messaging",
    "linkedin.com": "messaging",
    "licdn.com": "messaging",
    "slack.com": "messaging",
    "slack-edge.com": "messaging",
    "slack-msgs.com": "messaging",
    "slack-imgs.com": "messaging",
    "zoom.us": "messaging",
    "zoom.com": "messaging",
    "zoomgov.com": "messaging",
    "viber.com": "messaging",
    "snapchat.com": "messaging",
    "sc-cdn.net": "messaging",
    "pinterest.com": "messaging",
    "pinimg.com": "messaging",
    "teams.microsoft.com": "messaging",
    "teams.live.com": "messaging",
    "skype.com": "messaging",
    "matrix.org": "messaging",
    "element.io": "messaging",
    "bsky.app": "messaging",
    "bsky.social": "messaging",
    # ── Media, Streaming & Gaming ────────────────────────────────────────
    "youtube.com": "media",
    "youtu.be": "media",
    "ytimg.com": "media",
    "googlevideo.com": "media",
    "youtube-nocookie.com": "media",
    "yt3.ggpht.com": "media",
    "ggpht.com": "media",
    "netflix.com": "media",
    "nflxvideo.net": "media",
    "nflximg.net": "media",
    "nflxext.com": "media",
    "nflxso.net": "media",
    "spotify.com": "media",
    "scdn.co": "media",
    "spotifycdn.com": "media",
    "spoti.fi": "media",
    "twitch.tv": "media",
    "ttvnw.net": "media",
    "jtvnw.net": "media",
    "ext-twitch.tv": "media",
    "tiktok.com": "media",
    "tiktokcdn.com": "media",
    "tiktokv.com": "media",
    "musical.ly": "media",
    "byteoversea.com": "media",
    "ibytedtos.com": "media",
    "music.apple.com": "media",
    "tv.apple.com": "media",
    "podcasts.apple.com": "media",
    "mzstatic.com": "media",
    "itunes.apple.com": "media",
    "kinopoisk.ru": "media",
    "ivi.ru": "media",
    "okko.tv": "media",
    "wink.ru": "media",
    "rutube.ru": "media",
    "kion.ru": "media",
    "start.ru": "media",
    "music.yandex.ru": "media",
    "music.yandex.net": "media",
    "soundcloud.com": "media",
    "sndcdn.com": "media",
    "tidal.com": "media",
    "vimeo.com": "media",
    "vimeocdn.com": "media",
    "disneyplus.com": "media",
    "bamgrid.com": "media",
    "hbomax.com": "media",
    "max.com": "media",
    "primevideo.com": "media",
    "crunchyroll.com": "media",
    "deezer.com": "media",
    "bandcamp.com": "media",
    "plex.tv": "media",
    "plex.direct": "media",
    "steampowered.com": "media",
    "steamcommunity.com": "media",
    "steamstatic.com": "media",
    "steamcontent.com": "media",
    "steamserver.net": "media",
    "valvesoftware.com": "media",
    "supercell.com": "media",
    "supercellid.com": "media",
    "clashroyaleapp.com": "media",
    "brawlstarsgame.com": "media",
    "clashofclans.com": "media",
    "epicgames.com": "media",
    "unrealengine.com": "media",
    "riotgames.com": "media",
    "leagueoflegends.com": "media",
    "playstation.com": "media",
    "playstation.net": "media",
    "xbox.com": "media",
    "xboxlive.com": "media",
    "nintendo.com": "media",
    "nintendo.net": "media",
    "battle.net": "media",
    "blizzard.com": "media",
    "ea.com": "media",
    "ubisoft.com": "media",
    "roblox.com": "media",
    "rbxcdn.com": "media",
    "minecraft.net": "media",
    "mojang.com": "media",
    # ── Dev, Code & Productivity ─────────────────────────────────────────
    "github.com": "dev",
    "githubusercontent.com": "dev",
    "githubassets.com": "dev",
    "github.io": "dev",
    "ghcr.io": "dev",
    "gitlab.com": "dev",
    "gitlab.io": "dev",
    "bitbucket.org": "dev",
    "codeberg.org": "dev",
    "npmjs.org": "dev",
    "npmjs.com": "dev",
    "yarnpkg.com": "dev",
    "pypi.org": "dev",
    "pythonhosted.org": "dev",
    "python.org": "dev",
    "docker.com": "dev",
    "docker.io": "dev",
    "gcr.io": "dev",
    "quay.io": "dev",
    "brew.sh": "dev",
    "homebrew.bintray.com": "dev",
    "crates.io": "dev",
    "rust-lang.org": "dev",
    "golang.org": "dev",
    "go.dev": "dev",
    "pkg.go.dev": "dev",
    "rubygems.org": "dev",
    "packagist.org": "dev",
    "nuget.org": "dev",
    "maven.org": "dev",
    "debian.org": "dev",
    "ubuntu.com": "dev",
    "canonical.com": "dev",
    "archlinux.org": "dev",
    "fedoraproject.org": "dev",
    "alpinelinux.org": "dev",
    "nixos.org": "dev",
    "freebsd.org": "dev",
    "stackoverflow.com": "dev",
    "stackexchange.com": "dev",
    "sstatic.net": "dev",
    "superuser.com": "dev",
    "serverfault.com": "dev",
    "jetbrains.com": "dev",
    "jetbrains.net": "dev",
    "visualstudio.com": "dev",
    "vscode-cdn.net": "dev",
    "vercel.com": "dev",
    "vercel.app": "dev",
    "netlify.com": "dev",
    "netlify.app": "dev",
    "render.com": "dev",
    "fly.io": "dev",
    "railway.app": "dev",
    "supabase.co": "dev",
    "supabase.com": "dev",
    "heroku.com": "dev",
    "digitalocean.com": "dev",
    "hetzner.com": "dev",
    "hetzner.cloud": "dev",
    "linode.com": "dev",
    "vultr.com": "dev",
    "notion.so": "dev",
    "notion.site": "dev",
    "notion.com": "dev",
    "figma.com": "dev",
    "linear.app": "dev",
    "atlassian.com": "dev",
    "atlassian.net": "dev",
    "jira.com": "dev",
    "trello.com": "dev",
    "confluence.com": "dev",
    "canva.com": "dev",
    "miro.com": "dev",
    "postman.com": "dev",
    "sentry.io": "dev",
    "datadoghq.com": "dev",
    "grafana.com": "dev",
    "hashicorp.com": "dev",
    "terraform.io": "dev",
    "mozilla.org": "dev",
    "mdn.mozilla.net": "dev",
    "w3.org": "dev",
    "ietf.org": "dev",
    "kernel.org": "dev",
    "gnu.org": "dev",
    "apache.org": "dev",
    "nginx.org": "dev",
    "letsencrypt.org": "dev",
    "tailscale.com": "dev",
    "tailscale.io": "dev",
    "wireguard.com": "dev",
    # ── Cloud, OS & Core Infrastructure ──────────────────────────────────
    "apple.com": "cloud_os",
    "icloud.com": "cloud_os",
    "icloud-content.com": "cloud_os",
    "cdn-apple.com": "cloud_os",
    "apple-dns.net": "cloud_os",
    "apple-cloudkit.com": "cloud_os",
    "me.com": "cloud_os",
    "aaplimg.com": "cloud_os",
    "google.com": "cloud_os",
    "google.ru": "cloud_os",
    "googleapis.com": "cloud_os",
    "gstatic.com": "cloud_os",
    "googleusercontent.com": "cloud_os",
    "gvt1.com": "cloud_os",
    "gvt2.com": "cloud_os",
    "gvt3.com": "cloud_os",
    "1e100.net": "cloud_os",
    "android.com": "cloud_os",
    "chrome.com": "cloud_os",
    "chromium.org": "cloud_os",
    "firebaseio.com": "cloud_os",
    "firebaseapp.com": "cloud_os",
    "appspot.com": "cloud_os",
    "gmail.com": "cloud_os",
    "withgoogle.com": "cloud_os",
    "pki.goog": "cloud_os",
    "recaptcha.net": "cloud_os",
    "microsoft.com": "cloud_os",
    "microsoftonline.com": "cloud_os",
    "msftncsi.com": "cloud_os",
    "msftconnecttest.com": "cloud_os",
    "windows.com": "cloud_os",
    "windows.net": "cloud_os",
    "windowsupdate.com": "cloud_os",
    "azure.com": "cloud_os",
    "azureedge.net": "cloud_os",
    "azurewebsites.net": "cloud_os",
    "office.com": "cloud_os",
    "office365.com": "cloud_os",
    "office.net": "cloud_os",
    "live.com": "cloud_os",
    "outlook.com": "cloud_os",
    "onedrive.com": "cloud_os",
    "sharepoint.com": "cloud_os",
    "bing.com": "cloud_os",
    "msn.com": "cloud_os",
    "msecnd.net": "cloud_os",
    "msedge.net": "cloud_os",
    "aka.ms": "cloud_os",
    "sfx.ms": "cloud_os",
    "digicert.com": "cloud_os",
    "sectigo.com": "cloud_os",
    "globalsign.com": "cloud_os",
    "lencr.org": "cloud_os",
    "amazonaws.com": "cloud_os",
    "awsstatic.com": "cloud_os",
    "cloudfront.net": "cloud_os",
    "amazon.com": "cloud_os",
    "cloudflare.com": "cloud_os",
    "cloudflare.net": "cloud_os",
    "cloudflareclient.com": "cloud_os",
    "cloudflare-dns.com": "cloud_os",
    "workers.dev": "cloud_os",
    "pages.dev": "cloud_os",
    "r2.dev": "cloud_os",
    "akamai.net": "cloud_os",
    "akamaized.net": "cloud_os",
    "akamaihd.net": "cloud_os",
    "akamaiedge.net": "cloud_os",
    "edgesuite.net": "cloud_os",
    "edgekey.net": "cloud_os",
    "fastly.net": "cloud_os",
    "fastlylb.net": "cloud_os",
    "jsdelivr.net": "cloud_os",
    "unpkg.com": "cloud_os",
    "bunnycdn.com": "cloud_os",
    "b-cdn.net": "cloud_os",
    "oraclecloud.com": "cloud_os",
    "ovh.net": "cloud_os",
    "gcore.com": "cloud_os",
    "gcdn.co": "cloud_os",
    "yandex.ru": "cloud_os",
    "yandex.net": "cloud_os",
    "yandex.com": "cloud_os",
    "ya.ru": "cloud_os",
    "yastatic.net": "cloud_os",
    "yandexcloud.net": "cloud_os",
    "mail.ru": "cloud_os",
    "imgsmail.ru": "cloud_os",
    "mradx.net": "cloud_os",
    # ── Ads, Trackers & Telemetry ────────────────────────────────────────
    "doubleclick.net": "ads",
    "googlesyndication.com": "ads",
    "googleadservices.com": "ads",
    "google-analytics.com": "ads",
    "googletagmanager.com": "ads",
    "googletagservices.com": "ads",
    "adservice.google.com": "ads",
    "analytics.google.com": "ads",
    "ads.google.com": "ads",
    "admob.com": "ads",
    "app-measurement.com": "ads",
    "crashlytics.com": "ads",
    "firebaselogging.googleapis.com": "ads",
    "fundingchoicesmessages.google.com": "ads",
    "adnxs.com": "ads",
    "adsrvr.org": "ads",
    "adsystem.com": "ads",
    "amazon-adsystem.com": "ads",
    "criteo.com": "ads",
    "criteo.net": "ads",
    "outbrain.com": "ads",
    "taboola.com": "ads",
    "pubmatic.com": "ads",
    "rubiconproject.com": "ads",
    "openx.net": "ads",
    "casalemedia.com": "ads",
    "smartadserver.com": "ads",
    "scorecardresearch.com": "ads",
    "quantserve.com": "ads",
    "hotjar.com": "ads",
    "hotjar.io": "ads",
    "mixpanel.com": "ads",
    "amplitude.com": "ads",
    "segment.io": "ads",
    "segment.com": "ads",
    "appsflyer.com": "ads",
    "appsflyersdk.com": "ads",
    "adjust.com": "ads",
    "branch.io": "ads",
    "kochava.com": "ads",
    "braze.com": "ads",
    "onesignal.com": "ads",
    "bugsnag.com": "ads",
    "newrelic.com": "ads",
    "nr-data.net": "ads",
    "mc.yandex.ru": "ads",
    "an.yandex.ru": "ads",
    "adfox.ru": "ads",
    "yandexadexchange.net": "ads",
    "appmetrica.yandex.net": "ads",
    "startup.mobile.yandex.net": "ads",
    "report.appmetrica.yandex.net": "ads",
    "top-fwz1.mail.ru": "ads",
    "ad.mail.ru": "ads",
    "ads.vk.com": "ads",
    "mytracker.com": "ads",
    "tracker.my.com": "ads",
    "pixel.facebook.com": "ads",
    "analytics.tiktok.com": "ads",
    "ads.tiktok.com": "ads",
    "log-ingestion.tiktokv.com": "ads",
    "mon.byteoversea.com": "ads",
    "ads-twitter.com": "ads",
    "analytics.twitter.com": "ads",
    "telemetry.microsoft.com": "ads",
    "vortex.data.microsoft.com": "ads",
    "watson.telemetry.microsoft.com": "ads",
    "events.data.microsoft.com": "ads",
    "clarity.ms": "ads",
    "clarity.microsoft.com": "ads",
    "metrics.icloud.com": "ads",
    "xp.apple.com": "ads",
    "iad.apple.com": "ads",
    "iadsdk.apple.com": "ads",
    "app-analytics-services.com": "ads",
    "cloudflareinsights.com": "ads",
    "omtrdc.net": "ads",
    "demdex.net": "ads",
    "2mdn.net": "ads",
    "moatads.com": "ads",
    "chartbeat.com": "ads",
    "chartbeat.net": "ads",
    "fullstory.com": "ads",
    "logrocket.io": "ads",
    "flurry.com": "ads",
    "unityads.unity3d.com": "ads",
    "applovin.com": "ads",
    "vungle.com": "ads",
    "ironsrc.com": "ads",
    "inmobi.com": "ads",
    "smaato.net": "ads",
    "bluekai.com": "ads",
    "krxd.net": "ads",
    "rlcdn.com": "ads",
    "tapad.com": "ads",
    "crwdcntrl.net": "ads",
    "mathtag.com": "ads",
    "media.net": "ads",
    "mgid.com": "ads",
    "revcontent.com": "ads",
    "sharethrough.com": "ads",
    "teads.tv": "ads",
    "triplelift.com": "ads",
    "yieldmo.com": "ads",
    "adform.net": "ads",
    "adcolony.com": "ads",
    "chartboost.com": "ads",
    "liftoff.io": "ads",
    "moloco.com": "ads",
    "pangle-global.com": "ads",
}

_SNI_CAT_LOCK = threading.Lock()
_SNI_CAT_INIT = False
_SNI_CAT_MOD: Any = None
_SNI_PRESET_MATCHER: Any = None
_DOMAIN_CATEGORY_MAP: dict[str, str] = dict(_DOMAIN_CATEGORY_BASE)


def _ensure_sni_catalog_loaded() -> None:
    """Lazily load sibling sni_catalog.py once to sync AI presets and domain->preset matching."""
    global _SNI_CAT_INIT, _SNI_CAT_MOD, _SNI_PRESET_MATCHER
    if _SNI_CAT_INIT:
        return
    with _SNI_CAT_LOCK:
        if _SNI_CAT_INIT:
            return
        cat_path = Path(__file__).resolve().parent / "sni_catalog.py"
        if cat_path.is_file():
            try:
                spec = importlib.util.spec_from_file_location("godns_sni_catalog_qdb", str(cat_path))
                if spec is not None and spec.loader is not None:
                    mod = importlib.util.module_from_spec(spec)
                    spec.loader.exec_module(mod)
                    _SNI_CAT_MOD = mod
                    all_presets = tuple(getattr(mod, "PRESET_ORDER", _SNI_PRESET_DEFAULT_ORDER))
                    _SNI_PRESET_MATCHER = mod.DomainMatcher(presets=all_presets)
                    # Seed AI catalog domains so any future catalog additions auto-classify as "ai"
                    # (skip shared non-AI utility hosts unless explicitly routed via sni_preset).
                    skip_auto_ai = {"api.github.com", "o.pki.goog", "intercom.io", "intercomcdn.com", "statsig.com", "statsigapi.net", "featuregates.org", "prodregistryv2.org"}
                    presets_dict = getattr(mod, "PRESETS", {})
                    for pid in _AI_PRESETS:
                        pmeta = presets_dict.get(pid)
                        if not isinstance(pmeta, dict):
                            continue
                        for rule in pmeta.get("domains", ()):
                            if not isinstance(rule, str):
                                continue
                            host = rule[5:] if rule.startswith("full:") else rule
                            host = host.strip().lower().rstrip(".")
                            if host and host not in skip_auto_ai and host not in _DOMAIN_CATEGORY_MAP:
                                _DOMAIN_CATEGORY_MAP[host] = "ai"
            except Exception:
                _SNI_CAT_MOD = None
                _SNI_PRESET_MATCHER = None
        _SNI_CAT_INIT = True


def _match_sni_preset(domain: str) -> str:
    """Return matching sni_catalog preset id for domain, or '' if none."""
    _ensure_sni_catalog_loaded()
    matcher = _SNI_PRESET_MATCHER
    if matcher is None or not domain:
        return ""
    try:
        matched, preset = matcher.match(domain)
        return str(preset or "") if matched else ""
    except Exception:
        return ""


@functools.lru_cache(maxsize=16384)
def categorize_domain(domain: str, outcome: int = OUTCOME_UPSTREAM, sni_preset: str = "") -> str:
    """Classify a DNS domain into one of the 7 overview analytics categories (stdlib-only, O(labels))."""
    if outcome in (OUTCOME_BLOCKED_LIST, OUTCOME_BLOCKED_CUSTOM):
        return "ads"
    preset_lc = (sni_preset or "").strip().lower()
    if preset_lc in _AI_PRESETS:
        return "ai"

    dom = (domain or "").strip().lower().rstrip(".")
    if not dom:
        return "other"

    _ensure_sni_catalog_loaded()
    cmap = _DOMAIN_CATEGORY_MAP
    cur = dom
    while True:
        hit = cmap.get(cur)
        if hit is not None:
            return hit
        dot = cur.find(".")
        if dot < 0:
            break
        cur = cur[dot + 1:]
        if "." not in cur:
            break

    first_label = dom.split(".", 1)[0]
    if first_label in _AD_SUBDOMAIN_LABELS:
        return "ads"
    return "other"


def _lat_to_bin(lat_us: int) -> int:
    """Map latency in microseconds to a compact monotonic histogram bin (0.1ms <100ms, 1ms >=100ms)."""
    if lat_us <= 0:
        return 0
    if lat_us < 100_000:
        return lat_us // 100
    return 1000 + (lat_us - 100_000) // 1000


def _bin_to_ms(b: int) -> float:
    if b <= 0:
        return 0.0
    if b < 1000:
        return b * 0.1
    return 100.0 + (b - 1000) * 1.0


def _compute_p50_ms(lat_bins: dict[int, int], total: int) -> float:
    if total <= 0 or not lat_bins:
        return 0.0
    lo_rank = (total + 1) // 2
    hi_rank = (total + 2) // 2
    lo_ms: float | None = None
    hi_ms: float | None = None
    acc = 0
    for b in sorted(lat_bins.keys()):
        cnt = lat_bins[b]
        if cnt <= 0:
            continue
        acc += cnt
        if lo_ms is None and acc >= lo_rank:
            lo_ms = _bin_to_ms(b)
        if acc >= hi_rank:
            hi_ms = _bin_to_ms(b)
            break
    if lo_ms is None:
        return 0.0
    if hi_ms is None:
        return round(lo_ms, 1)
    return round((lo_ms + hi_ms) / 2.0, 1)


def _default_config_path() -> Path:
    explicit = os.getenv("GODNS_CONFIG", "").strip()
    if explicit:
        return Path(explicit)
    gdir = os.getenv("GODNS_DIR", "/opt/godns").strip() or "/opt/godns"
    return Path(gdir) / "config.json"


def _default_sni_config_path() -> Path:
    explicit = os.getenv("GODNS_SNI_CONFIG", "").strip()
    if explicit:
        return Path(explicit)
    etc = os.getenv("GODNS_ETC", "/etc/godns").strip() or "/etc/godns"
    return Path(etc) / "sni-config.json"


def _parse_blocked_device_nets(entries: Iterable[Any]) -> list[ipaddress.IPv4Network | ipaddress.IPv6Network]:
    """Normalize blocked_devices strings to IPv4 /32 (or CIDR) / IPv6 /64 (or CIDR); reject /0 & invalid."""
    out: list[ipaddress.IPv4Network | ipaddress.IPv6Network] = []
    seen: set[str] = set()
    for raw in entries or ():
        if not isinstance(raw, str):
            continue
        s = raw.strip()
        if not s:
            continue
        try:
            if "/" in s:
                net = ipaddress.ip_network(s, strict=False)
                if net.prefixlen == 0:
                    continue
                if isinstance(net, ipaddress.IPv6Network) and net.network_address.ipv4_mapped is not None:
                    v4 = net.network_address.ipv4_mapped
                    plen = max(1, min(32, net.prefixlen - 96)) if net.prefixlen >= 96 else 32
                    net = ipaddress.IPv4Network((v4, plen), strict=False)
                elif isinstance(net, ipaddress.IPv6Network) and net.prefixlen > 64:
                    net = ipaddress.IPv6Network((net.network_address, 64), strict=False)
            else:
                ip_obj = ipaddress.ip_address(s.strip("[]"))
                if isinstance(ip_obj, ipaddress.IPv6Address) and ip_obj.ipv4_mapped is not None:
                    ip_obj = ip_obj.ipv4_mapped
                if isinstance(ip_obj, ipaddress.IPv4Address):
                    net = ipaddress.IPv4Network((ip_obj, 32), strict=False)
                else:
                    net = ipaddress.IPv6Network((ip_obj, 64), strict=False)
        except ValueError:
            continue
        k = str(net)
        if k not in seen:
            seen.add(k)
            out.append(net)
    return out


def _device_matches_blocked(
    prefix: str,
    raw_ip: str,
    blocked_nets: list[ipaddress.IPv4Network | ipaddress.IPv6Network],
) -> bool:
    if not blocked_nets:
        return False
    probe_ip: ipaddress.IPv4Address | ipaddress.IPv6Address | None = None
    for cand in (raw_ip, prefix.split("/", 1)[0] if prefix else ""):
        s = (cand or "").strip().strip("[]")
        if not s:
            continue
        try:
            ip_obj = ipaddress.ip_address(s)
            if isinstance(ip_obj, ipaddress.IPv6Address) and ip_obj.ipv4_mapped is not None:
                ip_obj = ip_obj.ipv4_mapped
            probe_ip = ip_obj
            break
        except ValueError:
            continue
    if probe_ip is None:
        return False
    return any(probe_ip.version == bnet.version and probe_ip in bnet for bnet in blocked_nets)


def _read_json_nosymlink(path: Path) -> dict[str, Any]:
    try:
        if path.parent.is_symlink():
            return {}
        st = os.lstat(path)
        if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode):
            return {}
        doc = json.loads(path.read_text(encoding="utf-8", errors="replace"))
        return doc if isinstance(doc, dict) else {}
    except Exception:
        return {}


def _stat_file_stamp(path: Path) -> tuple[int, int] | None:
    try:
        if path.parent.is_symlink():
            return None
        st = os.lstat(path)
        if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode):
            return None
        return (st.st_mtime_ns, st.st_size)
    except OSError:
        return None


def _default_sni_auth_path() -> tuple[Path, bool]:
    explicit = os.getenv("GODNS_SNI_AUTH_FILE", "").strip()
    if explicit:
        return Path(explicit), True
    return Path("/run/godns-sni/authorized_clients.json"), False


@contextlib.contextmanager
def _wal_read_snapshot(conn: sqlite3.Connection) -> Iterator[None]:
    """Pin one consistent MVCC WAL read snapshot across multi-query reads (zero writer blocking)."""
    in_tx = False
    try:
        conn.execute("BEGIN")
        in_tx = True
    except sqlite3.Error:
        in_tx = False
    try:
        yield
    finally:
        if in_tx:
            try:
                conn.execute("ROLLBACK")
            except sqlite3.Error:
                pass


def _sni_client_prefix(raw_ip: str) -> str:
    """Normalize client IP to /32 (IPv4) or /64 (IPv6); skip loopback/unspecified/invalid."""
    s = (raw_ip or "").strip().strip("[]")
    if not s:
        return ""
    try:
        ip = ipaddress.ip_address(s)
    except ValueError:
        return ""
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    if ip.is_loopback or ip.is_unspecified or ip.is_multicast:
        return ""
    if isinstance(ip, ipaddress.IPv4Address):
        return f"{ip}/32"
    return str(ipaddress.IPv6Network((ip, 64), strict=False))


def _copy_top_domains_result(res: dict[str, Any]) -> dict[str, Any]:
    return {
        "window": res["window"],
        "domains": [dict(d) for d in res["domains"]],
        "blocked_domains": [dict(d) for d in res["blocked_domains"]],
        "clients": [dict(c) for c in res["clients"]],
        "source": res["source"],
    }


def _copy_user_telemetry_result(res: dict[str, dict[str, Any]]) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for uid, u in res.items():
        out[uid] = {
            "windows": {k: dict(v) for k, v in u["windows"].items()},
            "last_seen_ms": u["last_seen_ms"],
            "last_domain": u["last_domain"],
            "last_ip": u["last_ip"],
            "last_proto": u["last_proto"],
            "last_outcome": u["last_outcome"],
            "last_active_seen_ms": u["last_active_seen_ms"],
            "last_active_domain": u["last_active_domain"],
            "paused_seen_ms": u["paused_seen_ms"],
            "devices": [dict(d) for d in u["devices"]],
        }
    return out


class QueryDB:
    """Compact SQLite WAL query log collector, storage manager, and query engine."""

    def __init__(
        self,
        *,
        db_path: str | Path | None = None,
        sock_path: str | Path | None = None,
        users_file: str | Path | None = None,
        config_file: str | Path | None = None,
        sni_config_file: str | Path | None = None,
        max_mb: int | None = None,
        live_enabled: bool = True,
        safety_reserve_bytes: int | None = None,
        max_bytes_override: int | None = None,
        flush_interval_s: float = DEFAULT_FLUSH_INTERVAL_S,
        flush_batch_size: int = DEFAULT_FLUSH_BATCH_SIZE,
        prune_chunk_rows: int = DEFAULT_PRUNE_CHUNK_ROWS,
        ring_size: int = DEFAULT_RING_SIZE,
        sni_auth_file: str | Path | None = None,
        sni_auth_explicit: bool | None = None,
        sni_auth_ttl_s: float = SNI_AUTH_DEFAULT_TTL_S,
        qlog_tsv_path: str | Path | None = None,
        qlog_tsv_poll_s: float = 0.25,
    ) -> None:
        self.db_path = Path(db_path) if db_path is not None else _default_db_path()
        self.sock_path = Path(sock_path) if sock_path is not None else _default_sock_path()
        self.users_file = Path(users_file) if users_file is not None else _default_users_path()
        self.config_file = Path(config_file) if config_file is not None else _default_config_path()
        self.sni_config_file = Path(sni_config_file) if sni_config_file is not None else _default_sni_config_path()

        # Pure-Lua non-FFI fallback TSV path(s) (Ubuntu 26.04 standard Lua 5.4 dnsdist)
        if qlog_tsv_path is not None and str(qlog_tsv_path).strip():
            self.qlog_tsv_path = Path(qlog_tsv_path)
            self._qlog_tsv_paths: tuple[Path, ...] = (self.qlog_tsv_path,)
        else:
            env_tsv = os.getenv("GODNS_QLOG_TSV", "").strip()
            if env_tsv:
                self.qlog_tsv_path = Path(env_tsv)
                self._qlog_tsv_paths = (self.qlog_tsv_path,)
            else:
                self.qlog_tsv_path = self.sock_path.parent / "godns-qlog.tsv"
                if self.sock_path == Path("/run/godns/qlog.sock"):
                    self._qlog_tsv_paths = (self.qlog_tsv_path, Path("/run/godns-qlog.tsv"))
                else:
                    self._qlog_tsv_paths = (self.qlog_tsv_path,)
        self._qlog_tsv_poll_s = max(0.05, float(qlog_tsv_poll_s))
        self._tsv_lock = threading.Lock()

        if sni_auth_file is not None:
            self._sni_auth_file: Path | None = Path(sni_auth_file) if str(sni_auth_file).strip() else None
            self._sni_auth_explicit: bool = True if sni_auth_explicit is None else bool(sni_auth_explicit)
        else:
            def_p, def_exp = _default_sni_auth_path()
            self._sni_auth_file = def_p
            self._sni_auth_explicit = def_exp if sni_auth_explicit is None else bool(sni_auth_explicit)
        self._sni_auth_ttl_s: float = max(60.0, float(sni_auth_ttl_s))
        self._auth_lock = threading.Lock()
        self._auth_clients: collections.OrderedDict[str, dict[str, Any]] = collections.OrderedDict()
        self._pruned_devices: dict[str, float] = {}
        self._auth_seeded_from_db = False

        # mtime-cached SNI policy state (users.json, config.json, sni-config.json) + optional overrides
        self._policy_lock = threading.Lock()
        self._policy_stamp: tuple[Any, Any, Any] | None = None
        self._policy_disabled_users: set[str] = set()
        self._policy_users_file_present: bool = False
        self._policy_active_personal_uids: set[str] = set()
        self._policy_blocked_nets: list[ipaddress.IPv4Network | ipaddress.IPv6Network] = []
        self._policy_own_ips: set[str] = set()
        self._own_ips_extra: set[str] = set()
        self._policy_override_disabled: set[str] | None = None
        self._policy_override_blocked: list[ipaddress.IPv4Network | ipaddress.IPv6Network] | None = None
        self._last_flushed_policy_sig: Any = None

        # Write-generation-keyed short-TTL (1.0s) caches for user_telemetry() & top_domains()
        self._write_gen = 0
        self._telem_lock = threading.Lock()
        self._telem_cache: tuple[float, int, int, int, dict[str, dict[str, Any]]] | None = None
        self._top_cache_lock = threading.Lock()
        self._top_cache: collections.OrderedDict[
            tuple[Any, ...], tuple[float, int, int, int, dict[str, Any]]
        ] = collections.OrderedDict()

        self.bus = QueryBus(ring_size=ring_size)
        self._live_enabled = bool(live_enabled)
        self._max_mb = int(max_mb) if max_mb is not None else default_max_mb_for_path(self.db_path)
        self._safety_reserve_override = safety_reserve_bytes
        self._max_bytes_override = max_bytes_override
        self._flush_interval_s = max(0.02, float(flush_interval_s))
        self._flush_batch_size = max(1, int(flush_batch_size))
        self._prune_chunk_rows = max(100, int(prune_chunk_rows))

        # Pending batch buffer + unflushed events for instant read-your-writes
        self._pending_lock = threading.Lock()
        self._pending_cond = threading.Condition(self._pending_lock)
        self._pending_rows: list[tuple[Any, ...]] = []
        self._unflushed_events: collections.deque[dict[str, Any]] = collections.deque(maxlen=4096)
        self._flush_req_id = 0
        self._flush_req_ckpt = False
        self._flush_done_id = 0
        self._prune_requested = False

        # Writer DB state (accessed strictly under _writer_lock)
        self._writer_lock = threading.Lock()
        self._wconn: sqlite3.Connection | None = None
        self._dom_cache: collections.OrderedDict[str, int] = collections.OrderedDict()
        self._cli_cache: collections.OrderedDict[tuple[str, str, str], int] = collections.OrderedDict()
        self._src_cache: collections.OrderedDict[str, int] = collections.OrderedDict()
        self._rows_count = 0
        self._unique_domains = 0
        self._committed_since_prune = 0
        self._max_flushed_id = 0
        self._last_prune_max_tx_ms = 0.0

        # Thread-local read-only SQLite connections (generation-tracked for safe cross-thread close)
        self._rlocal = threading.local()
        self._rconns_lock = threading.Lock()
        self._rconns: set[sqlite3.Connection] = set()
        self._rgen = 0

        # Users cache (keyed by mtime_ns, size)
        self._users_lock = threading.Lock()
        self._users_checked_at = 0.0
        self._users_stamp: tuple[int, int] | None = None
        self._users_by_id: dict[str, tuple[str, str]] = {}
        self._users_by_alias: dict[str, str] = {}

        # statvfs short cache (2s) to eliminate APFS/ext4 syscall overhead & jitter
        self._fs_lock = threading.Lock()
        self._fs_cache: tuple[float, int, int] = (0.0, 0, 0)

        # Lifecycle state
        self._state_lock = threading.Lock()
        self._running = False
        self._stop_event = threading.Event()
        self._sock: socket.socket | None = None
        self._collector_thread: threading.Thread | None = None
        self._writer_thread: threading.Thread | None = None
        self._clear_gen = 0

        # Seed seq / row counts if DB already exists on disk (never creates socket)
        if self._max_mb > 0 or self.db_path.is_file():
            self._init_db_if_needed()

    @property
    def clear_generation(self) -> int:
        return self._clear_gen

    @property
    def write_generation(self) -> int:
        return self._write_gen

    def _bump_write_gen(self) -> None:
        self._write_gen += 1
        with self._telem_lock:
            self._telem_cache = None
        with self._top_cache_lock:
            self._top_cache.clear()

    # ── Users.json mtime-cached lookup ───────────────────────────────────
    def invalidate_users_cache(self) -> None:
        with self._users_lock:
            self._users_checked_at = 0.0
            self._users_stamp = None
        self._bump_write_gen()

    def _refresh_users_locked(self, now: float) -> None:
        self._users_checked_at = now
        try:
            st = self.users_file.stat()
            stamp: tuple[int, int] | None = (st.st_mtime_ns, st.st_size)
        except OSError:
            stamp = None
        if stamp == self._users_stamp:
            return
        by_id: dict[str, tuple[str, str]] = {}
        by_alias: dict[str, str] = {
            "admin": "_admin",
            "_admin": "_admin",
            "dot": "_dot",
            "_dot": "_dot",
        }
        if stamp is not None:
            try:
                doc = json.loads(self.users_file.read_text(encoding="utf-8", errors="replace"))
                users = doc.get("users") if isinstance(doc, dict) else []
                if isinstance(users, list):
                    for u in users:
                        if not isinstance(u, dict):
                            continue
                        uid = str(u.get("id") or "").strip()
                        if not uid:
                            continue
                        name = str(u.get("name") or uid).strip()
                        slug = str(u.get("slug") or "").strip()
                        by_id[uid] = (name, slug)
                        by_alias[uid.lower()] = uid
                        if slug:
                            by_alias[slug.lower()] = uid
                        if name:
                            by_alias[name.lower()] = uid
            except Exception:
                pass
        prev_stamp = self._users_stamp
        self._users_by_id = by_id
        self._users_by_alias = by_alias
        self._users_stamp = stamp
        if prev_stamp is not None and stamp != prev_stamp:
            self._bump_write_gen()

    def _resolve_user(self, uid: str) -> tuple[str, str]:
        if not uid or uid == "_admin":
            return "Admin", "admin"
        if uid == "_dot":
            return "DoT", "dot"
        now = time.monotonic()
        with self._users_lock:
            if (now - self._users_checked_at) >= 1.0:
                self._refresh_users_locked(now)
            hit = self._users_by_id.get(uid)
        if hit is not None:
            return hit
        return uid, ""

    def _snapshot_users(self) -> dict[str, tuple[str, str]]:
        """Return a shallow snapshot of user_id -> (name, slug) under a single lock acquisition."""
        now = time.monotonic()
        with self._users_lock:
            if (now - self._users_checked_at) >= 1.0:
                self._refresh_users_locked(now)
            return dict(self._users_by_id)

    def _normalize_user_filter(self, raw_user: str) -> str:
        s = (raw_user or "").strip()
        if not s:
            return ""
        sl = s.lower()
        if sl in ("_admin_all", "admin_all"):
            return "_admin_all"
        now = time.monotonic()
        with self._users_lock:
            if (now - self._users_checked_at) >= 1.0:
                self._refresh_users_locked(now)
            mapped = self._users_by_alias.get(sl)
        if mapped:
            return mapped
        if sl == "admin":
            return "_admin"
        if sl == "dot":
            return "_dot"
        return s

    # ── SQLite Initialization & Permissions ──────────────────────────────
    def _assert_no_db_symlink(self) -> None:
        for suffix in ("", "-wal", "-shm"):
            p = Path(str(self.db_path) + suffix)
            try:
                if stat.S_ISLNK(os.lstat(p).st_mode):
                    raise OSError(f"refusing symlinked querydb file: {p}")
            except FileNotFoundError:
                pass

    def _chmod_db_files(self) -> None:
        for suffix in ("", "-wal", "-shm"):
            p = Path(str(self.db_path) + suffix)
            try:
                st = os.lstat(p)
            except FileNotFoundError:
                continue
            if stat.S_ISLNK(st.st_mode):
                continue
            try:
                os.chmod(p, 0o600)
            except OSError:
                pass

    def _open_writer_conn_locked(self) -> sqlite3.Connection:
        if self._wconn is not None:
            return self._wconn
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._assert_no_db_symlink()
        existed = self.db_path.exists()
        conn = sqlite3.connect(str(self.db_path), timeout=5.0, isolation_level=None, check_same_thread=False)
        if not existed:
            conn.execute("PRAGMA page_size=4096")
            conn.execute("PRAGMA auto_vacuum=INCREMENTAL")
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        conn.execute("PRAGMA temp_store=MEMORY")
        conn.execute("PRAGMA cache_size=-32768")
        conn.execute("PRAGMA mmap_size=268435456")
        conn.execute("PRAGMA busy_timeout=5000")
        conn.execute("PRAGMA wal_autocheckpoint=400")
        conn.execute("PRAGMA journal_size_limit=524288")

        conn.execute(
            "CREATE TABLE IF NOT EXISTS q_domains ("
            "  id INTEGER PRIMARY KEY,"
            "  name TEXT NOT NULL UNIQUE"
            ")"
        )
        conn.execute(
            "CREATE TABLE IF NOT EXISTS q_clients ("
            "  id INTEGER PRIMARY KEY,"
            "  user_id TEXT NOT NULL,"
            "  ip TEXT NOT NULL,"
            "  proto TEXT NOT NULL,"
            "  UNIQUE(user_id, ip, proto)"
            ")"
        )
        conn.execute(
            "CREATE TABLE IF NOT EXISTS q_sources ("
            "  id INTEGER PRIMARY KEY,"
            "  name TEXT NOT NULL UNIQUE"
            ")"
        )
        conn.execute(
            "CREATE TABLE IF NOT EXISTS queries ("
            "  id INTEGER PRIMARY KEY,"
            "  ts_ms INTEGER NOT NULL,"
            "  client_id INTEGER NOT NULL,"
            "  domain_id INTEGER NOT NULL,"
            "  qtype INTEGER NOT NULL,"
            "  rcode INTEGER NOT NULL,"
            "  outcome INTEGER NOT NULL,"
            "  source_id INTEGER NOT NULL,"
            "  ttl INTEGER NOT NULL,"
            "  lat_us INTEGER NOT NULL"
            ")"
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_q_ts ON queries(ts_ms)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_q_client ON queries(client_id)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_q_domain ON queries(domain_id)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_q_outcome ON queries(outcome)")

        row_max = conn.execute("SELECT COALESCE(MAX(id), 0), COUNT(*) FROM queries").fetchone()
        max_id = int(row_max[0] or 0) if row_max else 0
        cnt = int(row_max[1] or 0) if row_max else 0
        dom_cnt_row = conn.execute("SELECT COUNT(*) FROM q_domains").fetchone()
        dom_cnt = int(dom_cnt_row[0] or 0) if dom_cnt_row else 0

        self._rows_count = cnt
        self._unique_domains = dom_cnt
        self._max_flushed_id = max_id
        self.bus.seed_seq(max_id)
        self._wconn = conn
        self._chmod_db_files()
        return conn

    def _init_db_if_needed(self) -> None:
        with self._writer_lock:
            self._open_writer_conn_locked()

    def _get_reader_conn(self) -> sqlite3.Connection | None:
        if not self._persistence_enabled():
            return None
        self._assert_no_db_symlink()
        if not self.db_path.is_file():
            self._init_db_if_needed()
        for _ in range(2):
            with self._rconns_lock:
                cur_gen = self._rgen
            entry = getattr(self._rlocal, "conn_entry", None)
            if entry is not None and entry[0] == cur_gen:
                return entry[1]
            self._rlocal.conn_entry = None
            try:
                conn = sqlite3.connect(
                    str(self.db_path),
                    timeout=3.0,
                    isolation_level=None,
                    check_same_thread=False,
                )
                conn.execute("PRAGMA query_only=ON")
                conn.execute("PRAGMA busy_timeout=5000")
                conn.execute("PRAGMA temp_store=MEMORY")
                conn.execute("PRAGMA cache_size=-16384")
                conn.execute("PRAGMA mmap_size=268435456")
            except sqlite3.Error:
                return None
            with self._rconns_lock:
                if self._rgen != cur_gen:
                    try:
                        conn.close()
                    except Exception:
                        pass
                    continue
                self._rconns.add(conn)
            self._rlocal.conn_entry = (cur_gen, conn)
            return conn
        return None

    def _close_all_readers(self) -> None:
        with self._rconns_lock:
            self._rgen += 1
            conns = list(self._rconns)
            self._rconns.clear()
        for c in conns:
            try:
                c.close()
            except Exception:
                pass
        self._rlocal.conn_entry = None

    # ── Disk stats & quota calculation ───────────────────────────────────
    def _disk_stats(self, force: bool = False) -> tuple[int, int]:
        now = time.monotonic()
        with self._fs_lock:
            if not force and self._fs_cache[0] > 0.0 and (now - self._fs_cache[0]) < 2.0:
                return self._fs_cache[1], self._fs_cache[2]
        free_b, total_b = _disk_stats_for(self.db_path.parent)
        with self._fs_lock:
            self._fs_cache = (now, free_b, total_b)
        return free_b, total_b

    def _db_file_sizes(self) -> tuple[int, int]:
        try:
            db_b = self.db_path.stat().st_size
        except OSError:
            db_b = 0
        wal_p = Path(str(self.db_path) + "-wal")
        try:
            wal_b = wal_p.stat().st_size
        except OSError:
            wal_b = 0
        return int(db_b), int(wal_b)

    def _quota_info(self, force_fs: bool = False) -> tuple[int, int, int, int, int, int]:
        """Return (db_bytes, wal_bytes, fs_free, fs_total, safety_reserve, effective_cap)."""
        db_b, wal_b = self._db_file_sizes()
        fs_free, fs_total = self._disk_stats(force=force_fs)
        if self._safety_reserve_override is not None:
            safety = max(0, int(self._safety_reserve_override))
        else:
            safety = max(MIN_SAFETY_RESERVE_BYTES, int(fs_total * 0.05))
        if self._max_bytes_override is not None:
            cfg_cap = max(0, int(self._max_bytes_override))
        else:
            cfg_cap = max(0, int(self._max_mb) * 1024 * 1024)
        if cfg_cap == 0:
            eff_cap = 0
        else:
            headroom = (db_b + wal_b) + fs_free - safety
            eff_cap = max(0, min(cfg_cap, headroom))
        return db_b, wal_b, fs_free, fs_total, safety, eff_cap

    def _persistence_enabled(self) -> bool:
        if self._max_bytes_override is not None:
            return self._max_bytes_override > 0
        return self._max_mb > 0

    # ── Lifecycle: start() / stop() ──────────────────────────────────────
    def start(self) -> None:
        """Start the AF_UNIX SOCK_DGRAM collector and single SQLite writer thread."""
        with self._state_lock:
            if self._running:
                return
            self._stop_event.clear()
            if self._persistence_enabled():
                self._init_db_if_needed()

            # Prepare socket parent directory (never mutate shared system dirs like /run or /tmp)
            sdir = self.sock_path.parent
            existed = sdir.exists()
            sdir.mkdir(parents=True, exist_ok=True)
            sdir_str = str(sdir)
            try:
                sdir_real = str(sdir.resolve())
            except OSError:
                sdir_real = sdir_str
            is_protected = (sdir_str in _PROTECTED_SOCK_PARENTS) or (sdir_real in _PROTECTED_SOCK_PARENTS)
            own_sdir = (not is_protected) and (not existed or sdir.name == "godns")
            if own_sdir:
                try:
                    os.chmod(sdir, 0o750)
                except OSError:
                    pass

            # Remove stale socket/file/symlink safely
            try:
                st = os.lstat(self.sock_path)
                if stat.S_ISSOCK(st.st_mode) or stat.S_ISREG(st.st_mode) or stat.S_ISLNK(st.st_mode):
                    os.unlink(self.sock_path)
            except FileNotFoundError:
                pass

            sock = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
            for buf_sz in (4 * 1024 * 1024, 1 * 1024 * 1024, 262144, 65536):
                try:
                    sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, buf_sz)
                    break
                except OSError:
                    continue
            sock.bind(str(self.sock_path))
            os.chmod(self.sock_path, 0o660)
            if hasattr(os, "geteuid") and os.geteuid() == 0:
                gid = _resolve_dnsdist_gid()
                if gid is not None:
                    try:
                        if own_sdir:
                            os.chown(sdir, 0, gid)
                        os.chown(self.sock_path, 0, gid)
                    except OSError:
                        pass
            # [B2] Pre-create pure-Lua fallback TSV file as 0660 root:_dnsdist when root
            # so unprivileged _dnsdist can append inside 0750 /run/godns on Ubuntu 26.04.
            self._ensure_qlog_tsv_file(self.qlog_tsv_path, create_if_missing=True)
            sock.settimeout(0.25)
            self._sock = sock
            self._running = True

            self._writer_thread = threading.Thread(
                target=self._writer_loop, name="godns-querydb-writer", daemon=True
            )
            self._collector_thread = threading.Thread(
                target=self._collector_loop, name="godns-querydb-sock", daemon=True
            )
            self._writer_thread.start()
            self._collector_thread.start()
        # Seed Auto-ACL from persisted query history so restarts preserve authorized devices
        try:
            self.seed_sni_auth_from_db()
        except Exception:
            pass

    def stop(self) -> None:
        """Cleanly flush pending writes, close SSE subscribers, socket, and DB connections."""
        with self._state_lock:
            if not self._running:
                self.bus.close_all()
                self._close_all_readers()
                with self._writer_lock:
                    if self._wconn is not None:
                        try:
                            self._wconn.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchall()
                        except Exception:
                            pass
                        try:
                            self._wconn.close()
                        except Exception:
                            pass
                        self._wconn = None
                return
            self._running = False
            self._stop_event.set()
            sock = self._sock
            self._sock = None
            ct = self._collector_thread
            wt = self._writer_thread
            self._collector_thread = None
            self._writer_thread = None

        self.bus.close_all()
        if sock is not None:
            try:
                sock.close()
            except OSError:
                pass
        if ct is not None and ct.is_alive():
            ct.join(timeout=2.0)

        with self._pending_cond:
            self._flush_req_id += 1
            self._flush_req_ckpt = True
            self._pending_cond.notify_all()
        if wt is not None and wt.is_alive():
            wt.join(timeout=5.0)

        self._close_all_readers()
        with self._writer_lock:
            if self._wconn is not None:
                try:
                    self._wconn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
                except Exception:
                    pass
                try:
                    self._wconn.close()
                except Exception:
                    pass
                self._wconn = None
        try:
            st = os.lstat(self.sock_path)
            if stat.S_ISSOCK(st.st_mode):
                os.unlink(self.sock_path)
        except OSError:
            pass

    def _consume_drain_file(self, drain_p: Path) -> int:
        try:
            st = os.lstat(drain_p)
        except OSError:
            return 0
        if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode):
            return 0
        count = 0
        try:
            with open(drain_p, "rb") as fh:
                for raw_line in fh:
                    chunk = raw_line.strip(b"\r\n")
                    if not chunk:
                        continue
                    if len(chunk) > 4096:
                        chunk = chunk[:4096]
                    if self.ingest_datagram(chunk) is not None:
                        count += 1
        except OSError:
            return count
        finally:
            try:
                os.unlink(drain_p)
            except OSError:
                pass
        return count

    def _ensure_qlog_tsv_file(self, tsv_p: Path, *, create_if_missing: bool = False) -> None:
        """Ensure pure-Lua fallback TSV file exists with 0660 root:_dnsdist when running as root (O_NOFOLLOW)."""
        if not (hasattr(os, "geteuid") and os.geteuid() == 0):
            return
        gid = _resolve_dnsdist_gid()
        if gid is None:
            return
        if not tsv_p.parent.is_dir():
            return
        try:
            st = os.lstat(tsv_p)
            if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode):
                return
            if st.st_gid == gid and (st.st_mode & 0o777) == 0o660:
                return
            flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
            fd = os.open(str(tsv_p), flags)
            try:
                os.fchmod(fd, 0o660)
                os.fchown(fd, 0, gid)
            finally:
                os.close(fd)
        except FileNotFoundError:
            if not create_if_missing:
                return
            flags = os.O_WRONLY | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0)
            try:
                fd = os.open(str(tsv_p), flags, 0o660)
                try:
                    os.fchmod(fd, 0o660)
                    os.fchown(fd, 0, gid)
                finally:
                    os.close(fd)
            except OSError:
                pass
        except OSError:
            pass

    def drain_qlog_tsv(self, path: str | Path | None = None) -> int:
        """Atomically drain pure-Lua fallback TSV file(s) via rename-to-.drain + read + unlink.

        When running with LuaJIT FFI UNIX datagrams, the file does not exist and this
        method reduces to a single fast `lstat()` (`ENOENT`).
        """
        targets = (Path(path),) if path is not None else self._qlog_tsv_paths
        ingested = 0
        with self._tsv_lock:
            for tsv_p in targets:
                drain_p = Path(f"{tsv_p}.drain")
                # 1) Finish any leftover .drain file first (crash recovery)
                ingested += self._consume_drain_file(drain_p)
                # 2) Cheap lstat on live TSV file (zero work when absent or empty)
                try:
                    st = os.lstat(tsv_p)
                except OSError:
                    continue
                if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode):
                    continue
                if st.st_size <= 0:
                    # [B2] Repair empty 0-byte file owned by root:root / wrong mode to 0660 root:_dnsdist
                    self._ensure_qlog_tsv_file(tsv_p, create_if_missing=False)
                    continue
                # Check if running as root on a non-group-writable parent dir (e.g. /run 0755 or /run/godns 0750)
                # where _dnsdist needs an empty pre-owned 0660 file to keep appending after rotation.
                recreate_gid: int | None = None
                if hasattr(os, "geteuid") and os.geteuid() == 0:
                    dns_gid = _resolve_dnsdist_gid()
                    if dns_gid is not None and (st.st_gid == dns_gid or tsv_p == self.qlog_tsv_path):
                        try:
                            pst = os.lstat(tsv_p.parent)
                            if (pst.st_mode & 0o020) == 0:
                                recreate_gid = dns_gid
                        except OSError:
                            pass
                # 3) Atomic rename so concurrent Lua appends seamlessly write to a fresh inode
                try:
                    os.replace(tsv_p, drain_p)
                except OSError:
                    continue
                if recreate_gid is not None:
                    next_p = Path(f"{tsv_p}.next.{os.getpid()}")
                    try:
                        flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0)
                        fd = os.open(next_p, flags, 0o660)
                        try:
                            os.fchmod(fd, 0o660)
                            os.fchown(fd, 0, recreate_gid)
                        finally:
                            os.close(fd)
                        os.replace(next_p, tsv_p)
                    except OSError:
                        try:
                            os.unlink(next_p)
                        except OSError:
                            pass
                ingested += self._consume_drain_file(drain_p)
        return ingested

    def _collector_loop(self) -> None:
        tsv_interval = self._qlog_tsv_poll_s
        self.drain_qlog_tsv()
        last_tsv_check = time.monotonic()
        while not self._stop_event.is_set():
            sock = self._sock
            if sock is None:
                break
            try:
                raw = sock.recv(4096)
            except socket.timeout:
                now_m = time.monotonic()
                if (now_m - last_tsv_check) >= tsv_interval:
                    self.drain_qlog_tsv()
                    last_tsv_check = now_m
                continue
            except OSError:
                if self._stop_event.is_set():
                    break
                time.sleep(0.05)
                continue
            if raw:
                # Support single or newline-delimited datagrams defensively
                if b"\n" in raw:
                    for chunk in raw.splitlines():
                        if chunk:
                            self.ingest_datagram(chunk)
                else:
                    self.ingest_datagram(raw)
            now_m = time.monotonic()
            if (now_m - last_tsv_check) >= tsv_interval:
                self.drain_qlog_tsv()
                last_tsv_check = now_m

    # ── Zero-race SNI Auto-ACL table & Per-User/Device SNI Policy ────────
    def set_sni_auth_ttl(self, ttl_s: float) -> None:
        with self._auth_lock:
            self._sni_auth_ttl_s = max(60.0, float(ttl_s))

    def invalidate_sni_policy_cache(self) -> None:
        with self._policy_lock:
            self._policy_stamp = None

    def set_sni_policy(
        self,
        *,
        disabled_users: Iterable[str] | None = None,
        blocked_devices: Iterable[str] | None = None,
    ) -> None:
        """Override SNI policy in memory (used by tests or live panel updates) and re-flush ACL immediately."""
        with self._policy_lock:
            if disabled_users is not None:
                self._policy_override_disabled = {str(u).strip() for u in disabled_users if str(u).strip()}
            if blocked_devices is not None:
                self._policy_override_blocked = _parse_blocked_device_nets(blocked_devices)
        with self._auth_lock:
            if self._auth_clients:
                self._flush_sni_auth_locked(time.time())

    @staticmethod
    def _is_falsy_flag(val: Any) -> bool:
        return val is False or str(val).strip().lower() in ("no", "false", "0")

    @staticmethod
    def _uid_is_sni_disabled(
        uid: str,
        disabled_users: set[str],
        active_personal_uids: set[str] | None,
    ) -> bool:
        if not uid or uid in disabled_users:
            return True
        if active_personal_uids is not None:
            if uid not in ("_admin", "_dot", "_sni", "_local") and not uid.startswith("cidr:"):
                if uid not in active_personal_uids:
                    return True
        return False

    @staticmethod
    def _parse_single_ip(raw: Any) -> str:
        s = str(raw or "").strip().strip("[]").split("/", 1)[0]
        if not s or s.lower() in ("all", "none", "off", "*", "0.0.0.0", "::"):
            return ""
        try:
            ip_obj = ipaddress.ip_address(s)
        except ValueError:
            return ""
        if isinstance(ip_obj, ipaddress.IPv6Address) and ip_obj.ipv4_mapped is not None:
            ip_obj = ip_obj.ipv4_mapped
        if ip_obj.is_unspecified or ip_obj.is_multicast:
            return ""
        return str(ip_obj)

    def set_own_server_ips(self, ips: Sequence[str] | set[str]) -> None:
        """Register additional local server host IPs excluded from client devices & authorized_clients.json."""
        norm: set[str] = set()
        for raw in ips or ():
            ip_s = self._parse_single_ip(raw)
            if ip_s:
                norm.add(ip_s)
        with self._policy_lock:
            self._own_ips_extra = norm

    def _effective_own_ips(self) -> set[str]:
        with self._policy_lock:
            return set(self._policy_own_ips) | set(self._own_ips_extra)

    @classmethod
    def _is_own_server_ip(cls, raw_ip: str, own_ips: set[str]) -> bool:
        s = str(raw_ip or "").strip().strip("[]").split("/", 1)[0]
        if not s:
            return False
        try:
            ip_obj = ipaddress.ip_address(s)
        except ValueError:
            return False
        if isinstance(ip_obj, ipaddress.IPv6Address) and ip_obj.ipv4_mapped is not None:
            ip_obj = ip_obj.ipv4_mapped
        # Always exclude loopback (127.0.0.0/8 incl. 127.83.78.0/24, ::1) and unspecified
        if ip_obj.is_loopback or ip_obj.is_unspecified or ip_obj.is_multicast:
            return True
        return str(ip_obj) in own_ips

    def _load_sni_policy(
        self,
    ) -> tuple[set[str], set[str] | None, list[ipaddress.IPv4Network | ipaddress.IPv6Network], Any]:
        """Return (disabled_users, active_personal_uids_or_None, blocked_device_nets, policy_signature)."""
        st_u = _stat_file_stamp(self.users_file)
        st_c = _stat_file_stamp(self.config_file)
        st_s = _stat_file_stamp(self.sni_config_file)
        cur_stamp = (st_u, st_c, st_s)
        with self._policy_lock:
            if cur_stamp != self._policy_stamp:
                disabled: set[str] = set()
                active_personal: set[str] = set()
                own_ips: set[str] = set()
                users_present = st_u is not None
                if users_present:
                    udoc = _read_json_nosymlink(self.users_file)
                    users = udoc.get("users") if isinstance(udoc, dict) else []
                    if isinstance(users, list):
                        for u in users:
                            if not isinstance(u, dict):
                                continue
                            uid = str(u.get("id") or "").strip()
                            if not uid:
                                continue
                            is_paused = self._is_falsy_flag(u.get("enabled", True))
                            is_sni_off = self._is_falsy_flag(u.get("sni_enabled", True))
                            if is_paused or is_sni_off:
                                disabled.add(uid)
                            if not is_paused:
                                active_personal.add(uid)
                if st_c is not None:
                    cdoc = _read_json_nosymlink(self.config_file)
                    if self._is_falsy_flag(cdoc.get("sni_admin_enabled", "yes")):
                        disabled.add("_admin")
                    if self._is_falsy_flag(cdoc.get("sni_dot_enabled", "yes")):
                        disabled.add("_dot")
                    if "dot_enabled" in cdoc and self._is_falsy_flag(cdoc.get("dot_enabled")):
                        disabled.add("_dot")
                    for ipk in ("bind_ip", "bind_ip6", "sni_spoof_ipv4", "sni_spoof_ipv6"):
                        ip_v = self._parse_single_ip(cdoc.get(ipk))
                        if ip_v:
                            own_ips.add(ip_v)
                blocked: list[ipaddress.IPv4Network | ipaddress.IPv6Network] = []
                if st_s is not None:
                    sdoc = _read_json_nosymlink(self.sni_config_file)
                    raw_blk = sdoc.get("blocked_devices")
                    if isinstance(raw_blk, list):
                        blocked = _parse_blocked_device_nets(raw_blk)
                self._policy_disabled_users = disabled
                self._policy_users_file_present = users_present
                self._policy_active_personal_uids = active_personal
                self._policy_blocked_nets = blocked
                self._policy_own_ips = own_ips
                self._policy_stamp = cur_stamp

            if self._policy_override_disabled is not None:
                eff_disabled = set(self._policy_override_disabled)
                eff_active_personal: set[str] | None = None
            else:
                eff_disabled = set(self._policy_disabled_users)
                eff_active_personal = (
                    set(self._policy_active_personal_uids) if self._policy_users_file_present else None
                )
            eff_blocked = (
                list(self._policy_override_blocked)
                if self._policy_override_blocked is not None
                else list(self._policy_blocked_nets)
            )
            eff_own = set(self._policy_own_ips) | set(self._own_ips_extra)
        sig = (
            tuple(sorted(eff_disabled)),
            tuple(sorted(eff_active_personal)) if eff_active_personal is not None else None,
            tuple(str(n) for n in eff_blocked),
            tuple(sorted(eff_own)),
        )
        return eff_disabled, eff_active_personal, eff_blocked, sig

    def sni_authorized_count(self, now_s: float | None = None) -> int:
        ts = now_s if now_s is not None else time.time()
        disabled_users, active_personal, blocked_nets, _sig = self._load_sni_policy()
        own_ips = self._effective_own_ips()
        with self._auth_lock:
            cnt = 0
            for pref, v in self._auth_clients.items():
                if float(v.get("expires_at", 0.0)) < ts:
                    continue
                ip_s = str(v.get("ip") or pref.split("/", 1)[0])
                if self._is_own_server_ip(ip_s, own_ips):
                    continue
                if self._uid_is_sni_disabled(str(v.get("user_id") or ""), disabled_users, active_personal):
                    continue
                if _device_matches_blocked(pref, ip_s, blocked_nets):
                    continue
                cnt += 1
            return cnt

    def _flush_sni_auth_locked(self, now_s: float) -> bool:
        """Atomically write policy-filtered authorized_clients.json (0640, symlink-safe, zero files when dir absent)."""
        auth_p = self._sni_auth_file
        if auth_p is None:
            return False
        if auth_p.is_symlink() or auth_p.parent.is_symlink():
            return False
        if not auth_p.parent.exists():
            if not self._sni_auth_explicit:
                return False
            try:
                auth_p.parent.mkdir(parents=True, exist_ok=True)
                os.chmod(auth_p.parent, 0o750)
            except OSError:
                return False

        # Prune expired entries before writing
        for old_k in [k for k, v in self._auth_clients.items() if float(v.get("expires_at", 0.0)) < now_s]:
            self._auth_clients.pop(old_k, None)

        disabled_users, active_personal, blocked_nets, policy_sig = self._load_sni_policy()
        own_ips = self._effective_own_ips()
        clients_out: dict[str, dict[str, Any]] = {}
        for pref, rec in self._auth_clients.items():
            rec["last_flushed"] = now_s
            uid = str(rec.get("user_id") or "")
            ip_s = str(rec.get("ip") or pref.split("/", 1)[0])
            if self._is_own_server_ip(ip_s, own_ips):
                continue
            if self._uid_is_sni_disabled(uid, disabled_users, active_personal) or _device_matches_blocked(pref, ip_s, blocked_nets):
                continue
            proto_out = str(rec.get("proto") or "")
            if uid == "_dot" and proto_out in ("", "SNI"):
                proto_out = "DoT"
            elif not proto_out:
                proto_out = "DoH"
            clients_out[pref] = {
                "user_id": uid,
                "user_name": str(rec.get("user_name") or uid),
                "ip": ip_s,
                "proto": proto_out,
                "last_seen": int(rec["last_seen"]),
                "expires_at": int(rec["expires_at"]),
            }

        payload = {
            "version": 1,
            "updated_at": int(now_s),
            "auth_ttl_s": int(self._sni_auth_ttl_s),
            "clients": clients_out,
        }
        try:
            fd, tmp_str = tempfile.mkstemp(dir=str(auth_p.parent), prefix="." + auth_p.name + ".")
            try:
                os.chmod(tmp_str, 0o640)
                with os.fdopen(fd, "w", encoding="utf-8") as fh:
                    json.dump(payload, fh, ensure_ascii=False, separators=(",", ":"))
                    fh.write("\n")
                    fh.flush()
                os.chmod(tmp_str, 0o640)
                os.replace(tmp_str, auth_p)
                self._last_flushed_policy_sig = policy_sig
                return True
            except Exception:
                try:
                    os.unlink(tmp_str)
                except OSError:
                    pass
                return False
        except OSError:
            return False

    def flush_sni_auth(self) -> bool:
        with self._auth_lock:
            return self._flush_sni_auth_locked(time.time())

    def seed_sni_auth_from_db(self, now_s: float | None = None) -> int:
        """Seed _auth_clients from persisted query history over the last auth TTL and flush authorized_clients.json."""
        ts = float(now_s) if now_s is not None else time.time()
        cutoff_s = ts - self._sni_auth_ttl_s
        cutoff_ms = int(cutoff_s * 1000)
        _dis_seed, active_personal_seed, _blk_seed, _sig_seed = self._load_sni_policy()

        # Collect latest (uid, ip, proto, last_seen_s) per normalized prefix
        found: dict[str, dict[str, Any]] = {}

        def _consider(uid: str, raw_ip: str, proto: str, last_s: float) -> None:
            if not uid or uid == "_sni" or last_s < cutoff_s:
                return
            # Never re-seed deleted personal users that no longer exist in users.json
            if (
                active_personal_seed is not None
                and uid not in ("_admin", "_dot", "_sni", "_local")
                and not uid.startswith("cidr:")
                and uid not in active_personal_seed
                and uid not in _dis_seed
            ):
                return
            pref = _sni_client_prefix(raw_ip)
            if not pref:
                return
            prev = found.get(pref)
            if prev is not None and float(prev["last_seen"]) >= last_s:
                return
            uname, _uslug = self._resolve_user(uid)
            found[pref] = {
                "user_id": uid,
                "user_name": uname,
                "ip": _strip_ip_port(raw_ip),
                "proto": _norm_proto(proto),
                "last_seen": last_s,
                "expires_at": last_s + self._sni_auth_ttl_s,
                "last_flushed": 0.0,
            }

        if self._persistence_enabled():
            conn = self._get_reader_conn()
            if conn is not None:
                try:
                    min_id = self._resolve_min_id(conn, cutoff_ms)
                    if min_id != -1:
                        rows = conn.execute(
                            "SELECT c.user_id, c.ip, c.proto, MAX(t.last_ts) "
                            "FROM ("
                            "  SELECT client_id, MAX(ts_ms) AS last_ts "
                            "  FROM queries "
                            "  WHERE id >= ? AND ts_ms >= ? AND outcome != ? "
                            "  GROUP BY +client_id"
                            ") t "
                            "JOIN q_clients c ON c.id = t.client_id "
                            "WHERE c.user_id != '_sni' "
                            "GROUP BY c.user_id, c.ip, c.proto",
                            (min_id, cutoff_ms, OUTCOME_PAUSED),
                        ).fetchall()
                        for uid_r, ip_r, proto_r, lts_r in rows:
                            _consider(str(uid_r or ""), str(ip_r or ""), str(proto_r or "DoH"), float(lts_r or 0) / 1000.0)
                except sqlite3.Error:
                    pass

        for ev in self.bus.snapshot():
            if int(ev.get("outcome_code", OUTCOME_UPSTREAM)) == OUTCOME_PAUSED:
                continue
            _consider(
                str(ev.get("user_id") or ""),
                str(ev.get("ip") or ""),
                str(ev.get("proto") or "DoH"),
                float(ev.get("ts_ms") or 0) / 1000.0,
            )

        seeded = 0
        with self._auth_lock:
            self._auth_seeded_from_db = True
            for pref, rec in sorted(found.items(), key=lambda kv: float(kv[1]["last_seen"])):
                pruned_ts = self._pruned_devices.get(pref)
                if pruned_ts is not None and float(rec["last_seen"]) <= pruned_ts:
                    continue
                cur = self._auth_clients.get(pref)
                if cur is None or float(rec["last_seen"]) > float(cur.get("last_seen", 0.0)):
                    if cur is None:
                        while len(self._auth_clients) >= SNI_AUTH_MAX_PREFIXES:
                            self._auth_clients.popitem(last=False)
                    self._auth_clients[pref] = rec
                    self._auth_clients.move_to_end(pref)
                    seeded += 1
            if self._auth_clients or (self._sni_auth_file is not None and self._sni_auth_file.parent.exists()):
                self._flush_sni_auth_locked(ts)
        return seeded

    def ensure_sni_auth_materialized(self, now_s: float | None = None) -> bool:
        """Ensure authorized_clients.json exists and reflects current policy (re-seeding if empty)."""
        ts = float(now_s) if now_s is not None else time.time()
        need_seed = False
        with self._auth_lock:
            if not self._auth_clients and not self._auth_seeded_from_db:
                need_seed = True
        if need_seed:
            self.seed_sni_auth_from_db(now_s=ts)
        _dis, _act, _blk, cur_sig = self._load_sni_policy()
        with self._auth_lock:
            auth_p = self._sni_auth_file
            if auth_p is None:
                return False
            if (not auth_p.exists()) or (cur_sig != self._last_flushed_policy_sig):
                return self._flush_sni_auth_locked(ts)
            return True

    def list_detected_devices(self, now_s: float | None = None) -> list[dict[str, Any]]:
        """Return all non-expired detected DNS client devices annotated with user & device SNI policy flags."""
        ts = float(now_s) if now_s is not None else time.time()
        need_seed = False
        with self._auth_lock:
            if not self._auth_clients and not self._auth_seeded_from_db:
                need_seed = True
        if need_seed:
            self.seed_sni_auth_from_db(now_s=ts)
        disabled_users, active_personal, blocked_nets, _sig = self._load_sni_policy()
        own_ips = self._effective_own_ips()
        out: list[dict[str, Any]] = []
        with self._auth_lock:
            items = list(self._auth_clients.items())
        for pref, rec in items:
            exp = float(rec.get("expires_at", 0.0))
            if exp < ts:
                continue
            uid = str(rec.get("user_id") or "")
            ip_s = str(rec.get("ip") or pref.split("/", 1)[0])
            if self._is_own_server_ip(ip_s, own_ips):
                continue
            uname, _uslug = self._resolve_user(uid)
            if not uname or uname == uid:
                uname = str(rec.get("user_name") or uid)
            user_ok = not self._uid_is_sni_disabled(uid, disabled_users, active_personal)
            dev_ok = not _device_matches_blocked(pref, ip_s, blocked_nets)
            proto_out = str(rec.get("proto") or "")
            if uid == "_dot" and proto_out in ("", "SNI"):
                proto_out = "DoT"
            elif not proto_out:
                proto_out = "DoH"
            out.append({
                "prefix": pref,
                "ip": ip_s,
                "proto": proto_out,
                "user_id": uid,
                "user_name": uname,
                "last_seen": int(rec.get("last_seen") or 0),
                "expires_at": int(exp),
                "user_sni_enabled": user_ok,
                "device_sni_enabled": dev_ok,
                "authorized": bool(user_ok and dev_ok),
            })
        out.sort(key=lambda x: (-x["last_seen"], x["prefix"]))
        return out

    def pruned_devices_map(self) -> dict[str, float]:
        """Return copy of pruned device prefix -> prune timestamp map (used to suppress stale history)."""
        with self._auth_lock:
            return dict(self._pruned_devices)

    def prune_inactive_devices(
        self,
        *,
        user_id: str = "",
        active_prefixes: set[str] | Sequence[str] = (),
        traffic_by_prefix: Mapping[str, Mapping[str, Any]] | None = None,
        blocked_prefixes: set[str] | Sequence[str] = (),
        extra_devices: Sequence[Mapping[str, Any]] = (),
        stale_after_s: float = 3600.0,
        now_s: float | None = None,
    ) -> int:
        """Prune non-blocked inactive devices (0 active conns & 0 SNI bytes or stale > 1h) and flush authorized_clients.json."""
        ts = float(now_s) if now_s is not None else time.time()
        need_seed = False
        with self._auth_lock:
            if not self._auth_clients and not self._auth_seeded_from_db:
                need_seed = True
        if need_seed:
            self.seed_sni_auth_from_db(now_s=ts)

        _dis, _act, blocked_nets, _sig = self._load_sni_policy()
        act_set = {str(p).strip() for p in (active_prefixes or ()) if str(p).strip()}
        blk_set = {str(p).strip() for p in (blocked_prefixes or ()) if str(p).strip()}
        tmap = traffic_by_prefix if isinstance(traffic_by_prefix, Mapping) else {}
        uid_filter = (user_id or "").strip()

        def _matches_uid(rec_uid: str) -> bool:
            if not uid_filter:
                return True
            if uid_filter == "_admin_all":
                return rec_uid in ("_admin", "_dot")
            return rec_uid == uid_filter

        def _record_pruned_locked(pref: str, mark_ts: float) -> None:
            prev_ts = self._pruned_devices.get(pref, 0.0)
            self._pruned_devices[pref] = max(prev_ts, mark_ts)
            if len(self._pruned_devices) > SNI_AUTH_MAX_PREFIXES:
                oldest_k = min(self._pruned_devices, key=self._pruned_devices.__getitem__)
                self._pruned_devices.pop(oldest_k, None)

        pruned = 0
        pruned_changed = False
        with self._auth_lock:
            for pref, rec in list(self._auth_clients.items()):
                rec_uid = str(rec.get("user_id") or "")
                if not _matches_uid(rec_uid):
                    continue
                ip_s = str(rec.get("ip") or pref.split("/", 1)[0])
                if pref in blk_set or _device_matches_blocked(pref, ip_s, blocked_nets):
                    continue
                if pref in act_set:
                    continue
                trec = tmap.get(pref)
                sni_bytes = 0
                t_ls = 0.0
                if isinstance(trec, Mapping):
                    sni_bytes = int(trec.get("bytes_down") or 0) + int(trec.get("bytes_up") or 0)
                    t_ls = float(trec.get("last_seen") or 0.0)
                last_seen = max(float(rec.get("last_seen") or 0.0), t_ls)
                if sni_bytes == 0 or (ts - last_seen) > float(stale_after_s):
                    self._auth_clients.pop(pref, None)
                    _record_pruned_locked(pref, max(ts, last_seen))
                    pruned += 1
                    pruned_changed = True

            # Also record inactive/stale devices lingering only in 30d telemetry or SNI by_device history
            for ext in extra_devices or ():
                if not isinstance(ext, Mapping):
                    continue
                pref = str(ext.get("prefix") or "").strip()
                if not pref or pref in self._auth_clients:
                    continue
                rec_uid = str(ext.get("user_id") or "")
                if not _matches_uid(rec_uid):
                    continue
                ip_s = str(ext.get("ip") or pref.split("/", 1)[0])
                if pref in blk_set or _device_matches_blocked(pref, ip_s, blocked_nets):
                    continue
                if pref in act_set:
                    continue
                trec = tmap.get(pref)
                sni_bytes = int(ext.get("sni_bytes") or 0)
                t_ls = 0.0
                if isinstance(trec, Mapping):
                    sni_bytes = max(sni_bytes, int(trec.get("bytes_down") or 0) + int(trec.get("bytes_up") or 0))
                    t_ls = float(trec.get("last_seen") or 0.0)
                last_seen = max(float(ext.get("last_seen") or 0.0), t_ls)
                if sni_bytes == 0 or (ts - last_seen) > float(stale_after_s):
                    prev_p = self._pruned_devices.get(pref, 0.0)
                    if prev_p < max(ts, last_seen) or pref not in self._pruned_devices:
                        _record_pruned_locked(pref, max(ts, last_seen))
                        pruned_changed = True
                        if prev_p == 0.0:
                            pruned += 1

            if pruned > 0 or (self._sni_auth_file is not None and self._sni_auth_file.exists()):
                self._flush_sni_auth_locked(ts)
        if pruned_changed:
            self._bump_write_gen()
        return pruned

    def _record_sni_auth_client(
        self,
        uid: str,
        uname: str,
        raw_ip: str,
        outcome: int,
        now_ms: int,
        proto: str = "DoH",
    ) -> None:
        if not uid or uid == "_sni" or outcome == OUTCOME_PAUSED:
            return
        pref = _sni_client_prefix(raw_ip)
        if not pref:
            return
        norm_ip = _strip_ip_port(raw_ip)
        norm_proto = _norm_proto(proto)
        now_s = now_ms / 1000.0
        _dis, _act, _blk, cur_sig = self._load_sni_policy()
        unpruned = False
        with self._auth_lock:
            pruned_ts = self._pruned_devices.get(pref)
            if pruned_ts is not None and now_s > pruned_ts:
                self._pruned_devices.pop(pref, None)
                unpruned = True
            exp_s = now_s + self._sni_auth_ttl_s
            prev = self._auth_clients.get(pref)
            is_new = prev is None
            user_changed = (
                prev is not None
                and (
                    prev.get("user_id") != uid
                    or prev.get("user_name") != uname
                    or prev.get("ip") != norm_ip
                    or prev.get("proto") != norm_proto
                )
            )
            need_debounce_flush = (
                prev is not None
                and (
                    (now_s - float(prev.get("last_flushed", 0.0))) >= SNI_AUTH_REFRESH_DEBOUNCE_S
                    or (exp_s - float(prev.get("expires_at", 0.0))) >= SNI_AUTH_REFRESH_DEBOUNCE_S
                )
            )
            auth_p = self._sni_auth_file
            file_missing = auth_p is not None and (not auth_p.exists())
            policy_changed = (self._last_flushed_policy_sig is not None) and (cur_sig != self._last_flushed_policy_sig)
            if prev is None:
                while len(self._auth_clients) >= SNI_AUTH_MAX_PREFIXES:
                    self._auth_clients.popitem(last=False)
                self._auth_clients[pref] = {
                    "user_id": uid,
                    "user_name": uname,
                    "ip": norm_ip,
                    "proto": norm_proto,
                    "last_seen": now_s,
                    "expires_at": exp_s,
                    "last_flushed": 0.0,
                }
            else:
                prev["user_id"] = uid
                prev["user_name"] = uname
                prev["ip"] = norm_ip
                prev["proto"] = norm_proto
                prev["last_seen"] = now_s
                prev["expires_at"] = exp_s
                self._auth_clients.move_to_end(pref)
            if is_new or user_changed or need_debounce_flush or file_missing or policy_changed:
                self._flush_sni_auth_locked(now_s)
        if unpruned:
            self._bump_write_gen()

    # ── Ingestion ────────────────────────────────────────────────────────
    def ingest_datagram(self, raw: bytes | str, ts_ms: int | None = None) -> dict[str, Any] | None:
        """Parse one v1 TSV datagram, update zero-race SNI Auto-ACL, push to QueryBus & SQLite."""
        parsed = parse_datagram(raw)
        if parsed is None:
            return None
        now_ms = int(ts_ms) if ts_ms is not None else int(time.time() * 1000)
        uname, uslug = self._resolve_user(parsed["user_id"])
        oc = parsed["outcome"]
        # Update SNI Auto-ACL immediately even when live log feed is paused
        self._record_sni_auth_client(parsed["user_id"], uname, parsed["ip"], oc, now_ms, proto=parsed["proto"])
        if not self._live_enabled:
            return None
        ev_body = {
            "user_id": parsed["user_id"],
            "user_name": uname,
            "user_slug": uslug,
            "ip": parsed["ip"],
            "proto": parsed["proto"],
            "domain": parsed["domain"],
            "qtype": qtype_name(parsed["qtype_num"]),
            "qtype_num": parsed["qtype_num"],
            "rcode": rcode_name(parsed["rcode_num"]),
            "rcode_num": parsed["rcode_num"],
            "outcome": OUTCOME_NAMES.get(oc, "upstream"),
            "outcome_code": oc,
            "source": parsed["source"],
            "ttl": parsed["ttl"],
            "lat_us": parsed["lat_us"],
            "lat_ms": round(parsed["lat_us"] / 1000.0, 2),
        }
        ev = self.bus.publish(ev_body, now_ms)

        if self._persistence_enabled():
            row = (
                int(ev["id"]),
                now_ms,
                parsed["user_id"],
                parsed["ip"],
                parsed["proto"],
                parsed["domain"],
                parsed["qtype_num"],
                parsed["rcode_num"],
                oc,
                parsed["source"],
                parsed["ttl"],
                parsed["lat_us"],
            )
            with self._pending_cond:
                self._pending_rows.append(row)
                self._unflushed_events.append(ev)
                if len(self._pending_rows) >= self._flush_batch_size:
                    self._pending_cond.notify()
        return ev

    # ── Writer Thread, Dictionary Resolution & Incremental Ring Pruning ──
    def _dict_domain_id(self, conn: sqlite3.Connection, name: str) -> int:
        hit = self._dom_cache.get(name)
        if hit is not None:
            self._dom_cache.move_to_end(name)
            return hit
        cur = conn.execute("INSERT OR IGNORE INTO q_domains(name) VALUES (?)", (name,))
        if cur.rowcount == 1:
            did = int(cur.lastrowid)
            self._unique_domains += 1
        else:
            row = conn.execute("SELECT id FROM q_domains WHERE name = ?", (name,)).fetchone()
            did = int(row[0])
        self._dom_cache[name] = did
        if len(self._dom_cache) > 65536:
            self._dom_cache.popitem(last=False)
        return did

    def _dict_client_id(self, conn: sqlite3.Connection, uid: str, ip: str, proto: str) -> int:
        key = (uid, ip, proto)
        hit = self._cli_cache.get(key)
        if hit is not None:
            self._cli_cache.move_to_end(key)
            return hit
        cur = conn.execute(
            "INSERT OR IGNORE INTO q_clients(user_id, ip, proto) VALUES (?, ?, ?)",
            key,
        )
        if cur.rowcount == 1:
            cid = int(cur.lastrowid)
        else:
            row = conn.execute(
                "SELECT id FROM q_clients WHERE user_id = ? AND ip = ? AND proto = ?",
                key,
            ).fetchone()
            cid = int(row[0])
        self._cli_cache[key] = cid
        if len(self._cli_cache) > 8192:
            self._cli_cache.popitem(last=False)
        return cid

    def _dict_source_id(self, conn: sqlite3.Connection, name: str) -> int:
        hit = self._src_cache.get(name)
        if hit is not None:
            self._src_cache.move_to_end(name)
            return hit
        cur = conn.execute("INSERT OR IGNORE INTO q_sources(name) VALUES (?)", (name,))
        if cur.rowcount == 1:
            sid = int(cur.lastrowid)
        else:
            row = conn.execute("SELECT id FROM q_sources WHERE name = ?", (name,)).fetchone()
            sid = int(row[0])
        self._src_cache[name] = sid
        if len(self._src_cache) > 2048:
            self._src_cache.popitem(last=False)
        return sid

    def _commit_batch_locked(self, batch: list[tuple[Any, ...]]) -> None:
        if not batch:
            return
        conn = self._open_writer_conn_locked()
        conn.execute("BEGIN IMMEDIATE")
        try:
            resolved = []
            max_id = self._max_flushed_id
            for (qid, ts_ms, uid, ip, proto, domain, qtype_n, rcode_n, oc, source, ttl, lat_us) in batch:
                cid = self._dict_client_id(conn, uid, ip, proto)
                did = self._dict_domain_id(conn, domain)
                sid = self._dict_source_id(conn, source)
                resolved.append((qid, ts_ms, cid, did, qtype_n, rcode_n, oc, sid, ttl, lat_us))
                if qid > max_id:
                    max_id = qid
            conn.executemany(
                "INSERT OR REPLACE INTO queries"
                "(id, ts_ms, client_id, domain_id, qtype, rcode, outcome, source_id, ttl, lat_us)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                resolved,
            )
            conn.execute("COMMIT")
            self._rows_count += len(resolved)
            self._committed_since_prune += len(resolved)
            self._max_flushed_id = max_id
        except Exception:
            try:
                conn.execute("ROLLBACK")
            except Exception:
                pass
            raise

        # Trim committed events from _unflushed_events
        with self._pending_lock:
            while self._unflushed_events and int(self._unflushed_events[0]["id"]) <= self._max_flushed_id:
                self._unflushed_events.popleft()
        self._bump_write_gen()

    def _prune_if_needed_locked(self, force: bool = False) -> bool:
        """Bounded micro-batch incremental ring pruning so no write lock exceeds ~25 ms."""
        if self._wconn is None:
            return False
        if not force and self._committed_since_prune < 1000:
            return False
        self._committed_since_prune = 0

        db_b, wal_b, _free, _total, _safety, eff_cap = self._quota_info(force_fs=True)
        if not self._persistence_enabled():
            return False

        total_b = db_b + wal_b
        threshold = int(eff_cap * 0.95) if eff_cap > 0 else 0
        if eff_cap > 0 and total_b < threshold:
            return False
        if eff_cap == 0 and self._rows_count <= 0:
            return False

        conn = self._wconn
        pruned_any = False
        target_bytes = int(eff_cap * 0.85) if eff_cap > 0 else 0
        max_tx_ms = 0.0
        chunk_cap = min(max(100, int(self._prune_chunk_rows)), MAX_PRUNE_CHUNK_ROWS)
        max_batches = 64 if force else 4

        # Refresh exact row count before pruning loop
        cnt_row = conn.execute("SELECT COUNT(*) FROM queries").fetchone()
        self._rows_count = int(cnt_row[0] or 0) if cnt_row else 0
        still_over = False

        for batch_idx in range(max_batches):
            if self._rows_count <= 0:
                break
            if pruned_any and eff_cap > 0:
                pc = int((conn.execute("PRAGMA page_count").fetchone() or (0,))[0] or 0)
                fl = int((conn.execute("PRAGMA freelist_count").fetchone() or (0,))[0] or 0)
                active_db_b = max(0, pc - fl) * 4096
                if active_db_b <= target_bytes:
                    break
            elif not pruned_any and eff_cap > 0:
                db_b, wal_b = self._db_file_sizes()
                if (db_b + wal_b) < threshold:
                    break

            if self._rows_count >= 500:
                chunk = min(chunk_cap, max(500, self._rows_count // 10))
            else:
                chunk = max(1, self._rows_count // 2)

            if eff_cap == 0:
                chunk = min(self._rows_count, chunk_cap)

            # Bounded PK-range delete (avoids temp B-tree IN list and caps lock hold time)
            t_tx0 = time.perf_counter()
            conn.execute("BEGIN IMMEDIATE")
            try:
                cut_row = conn.execute(
                    "SELECT MAX(id) FROM (SELECT id FROM queries ORDER BY id ASC LIMIT ?)",
                    (chunk,),
                ).fetchone()
                cut_id = int(cut_row[0] or 0) if cut_row and cut_row[0] is not None else 0
                if cut_id <= 0:
                    conn.execute("ROLLBACK")
                    break
                cur = conn.execute("DELETE FROM queries WHERE id <= ?", (cut_id,))
                deleted = max(0, int(cur.rowcount or 0))
                conn.execute("COMMIT")
            except Exception:
                try:
                    conn.execute("ROLLBACK")
                except Exception:
                    pass
                break
            tx_ms = (time.perf_counter() - t_tx0) * 1000.0
            if tx_ms > max_tx_ms:
                max_tx_ms = tx_ms

            if deleted <= 0:
                break
            self._rows_count = max(0, self._rows_count - deleted)
            pruned_any = True

            # Reclaim freed pages in tiny 256-page micro-batches without stalling readers/writers
            try:
                t_v0 = time.perf_counter()
                conn.execute(f"PRAGMA incremental_vacuum({PRUNE_VACUUM_PAGES})").fetchall()
                v_ms = (time.perf_counter() - t_v0) * 1000.0
                if v_ms > max_tx_ms:
                    max_tx_ms = v_ms
                conn.execute("PRAGMA wal_checkpoint(PASSIVE)").fetchall()
            except sqlite3.Error:
                pass

            if not force and batch_idx + 1 < max_batches:
                time.sleep(0.001)
        else:
            still_over = True

        if pruned_any:
            # Prune orphaned q_domains when empty or heavily bloated by random NXDOMAINs
            if self._rows_count == 0 or self._unique_domains > max(65536, self._rows_count * 2):
                try:
                    t_d0 = time.perf_counter()
                    conn.execute("BEGIN IMMEDIATE")
                    conn.execute(
                        "DELETE FROM q_domains WHERE NOT EXISTS "
                        "(SELECT 1 FROM queries WHERE domain_id = q_domains.id)"
                    )
                    conn.execute("COMMIT")
                    d_ms = (time.perf_counter() - t_d0) * 1000.0
                    if d_ms > max_tx_ms:
                        max_tx_ms = d_ms
                    self._dom_cache.clear()
                    dom_cnt_row = conn.execute("SELECT COUNT(*) FROM q_domains").fetchone()
                    self._unique_domains = int(dom_cnt_row[0] or 0) if dom_cnt_row else 0
                except sqlite3.Error:
                    try:
                        conn.execute("ROLLBACK")
                    except Exception:
                        pass
            try:
                vac_rounds = 32 if force else 2
                for _ in range(vac_rounds):
                    rem_fl = int((conn.execute("PRAGMA freelist_count").fetchone() or (0,))[0] or 0)
                    if rem_fl <= 0:
                        break
                    t_v0 = time.perf_counter()
                    conn.execute(f"PRAGMA incremental_vacuum({PRUNE_VACUUM_PAGES})").fetchall()
                    v_ms = (time.perf_counter() - t_v0) * 1000.0
                    if v_ms > max_tx_ms:
                        max_tx_ms = v_ms
                if force:
                    conn.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchall()
                else:
                    conn.execute("PRAGMA wal_checkpoint(PASSIVE)").fetchall()
                rem_fl = int((conn.execute("PRAGMA freelist_count").fetchone() or (0,))[0] or 0)
                if rem_fl > 0 or still_over:
                    with self._pending_lock:
                        self._prune_requested = True
            except sqlite3.Error:
                pass
            self._last_prune_max_tx_ms = round(max_tx_ms, 2)
            self._chmod_db_files()
            self._bump_write_gen()
        return pruned_any

    def _writer_loop(self) -> None:
        while True:
            batch: list[tuple[Any, ...]] = []
            req_id = 0
            want_ckpt = False
            want_prune = False
            stopping = False

            with self._pending_cond:
                if (
                    not self._pending_rows
                    and self._flush_req_id <= self._flush_done_id
                    and not self._prune_requested
                    and not self._stop_event.is_set()
                ):
                    self._pending_cond.wait(timeout=self._flush_interval_s)

                if self._pending_rows:
                    take = min(len(self._pending_rows), max(self._flush_batch_size, 2000))
                    batch = self._pending_rows[:take]
                    del self._pending_rows[:take]
                req_id = self._flush_req_id
                want_ckpt = self._flush_req_ckpt
                want_prune = self._prune_requested
                if not self._pending_rows:
                    self._prune_requested = False
                    self._flush_req_ckpt = False
                stopping = self._stop_event.is_set() and not self._pending_rows

            if batch:
                try:
                    with self._writer_lock:
                        self._commit_batch_locked(batch)
                        self._prune_if_needed_locked(force=False)
                        _, wal_b = self._db_file_sizes()
                        if wal_b > 512 * 1024 and self._wconn is not None:
                            try:
                                self._wconn.execute("PRAGMA wal_checkpoint(PASSIVE)").fetchall()
                            except sqlite3.Error:
                                pass
                except Exception:
                    pass

            if want_prune or (req_id > self._flush_done_id):
                with self._pending_lock:
                    more_pending = bool(self._pending_rows)
                if not more_pending:
                    try:
                        with self._writer_lock:
                            if self._wconn is not None:
                                self._prune_if_needed_locked(force=True)
                                if want_ckpt:
                                    self._wconn.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchall()
                                    self._chmod_db_files()
                    except Exception:
                        pass
                    with self._pending_cond:
                        if req_id > self._flush_done_id:
                            self._flush_done_id = req_id
                        self._pending_cond.notify_all()

            if stopping:
                break

    def flush(self, timeout: float = 10.0, checkpoint: bool = True) -> None:
        """Flush all pending buffered rows to SQLite (and optionally checkpoint WAL)."""
        if not self._persistence_enabled():
            return
        with self._state_lock:
            wt = self._writer_thread
            running = self._running and wt is not None and wt.is_alive()

        if running:
            deadline = time.monotonic() + max(0.5, float(timeout))
            with self._pending_cond:
                self._flush_req_id += 1
                if checkpoint:
                    self._flush_req_ckpt = True
                target = self._flush_req_id
                self._pending_cond.notify_all()
                while self._flush_done_id < target:
                    rem = deadline - time.monotonic()
                    if rem <= 0:
                        break
                    self._pending_cond.wait(timeout=rem)
            self._bump_write_gen()
            return

        # Writer thread not running (direct unit test ingestion): flush synchronously
        while True:
            with self._pending_lock:
                if not self._pending_rows:
                    break
                batch = self._pending_rows[:2000]
                del self._pending_rows[:2000]
            with self._writer_lock:
                self._commit_batch_locked(batch)
        with self._writer_lock:
            if self._wconn is not None:
                self._prune_if_needed_locked(force=True)
                if checkpoint:
                    try:
                        self._wconn.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchall()
                    except sqlite3.Error:
                        pass
                self._chmod_db_files()
        self._bump_write_gen()

    # ── Runtime Configuration & Clear ────────────────────────────────────
    def _drop_disk_db(self) -> None:
        """Close all SQLite connections and unlink DB/-wal/-shm when switching to RAM-only."""
        with self._pending_lock:
            self._pending_rows.clear()
            self._unflushed_events.clear()
            self._prune_requested = False
        with self._writer_lock:
            self._close_all_readers()
            if self._wconn is not None:
                try:
                    self._wconn.close()
                except Exception:
                    pass
                self._wconn = None
            self._dom_cache.clear()
            self._cli_cache.clear()
            self._src_cache.clear()
            self._rows_count = 0
            self._unique_domains = 0
            self._committed_since_prune = 0
            self._max_flushed_id = 0
            for suffix in ("", "-wal", "-shm"):
                p = Path(str(self.db_path) + suffix)
                try:
                    st = os.lstat(p)
                    if stat.S_ISREG(st.st_mode):
                        os.unlink(p)
                except FileNotFoundError:
                    pass
                except OSError:
                    pass
        self._disk_stats(force=True)
        self._bump_write_gen()

    def set_config(
        self,
        *,
        max_mb: int | None = None,
        live_enabled: bool | None = None,
        max_bytes_override: int | None = None,
    ) -> None:
        lowered = False
        if max_mb is not None:
            new_mb = int(max_mb)
            if new_mb < self._max_mb:
                lowered = True
            self._max_mb = new_mb
            self._max_bytes_override = None
        if max_bytes_override is not None:
            self._max_bytes_override = max(0, int(max_bytes_override))
            lowered = True
        if live_enabled is not None:
            self._live_enabled = bool(live_enabled)

        if not self._persistence_enabled():
            # RAM-only mode: close and unlink on-disk SQLite files while preserving live RAM ring
            self._clear_gen += 1
            self._drop_disk_db()
            return

        self._init_db_if_needed()
        self._bump_write_gen()
        if lowered:
            with self._pending_cond:
                self._prune_requested = True
                self._pending_cond.notify_all()
            with self._state_lock:
                running = self._running
            if not running:
                with self._writer_lock:
                    self._prune_if_needed_locked(force=True)

    def clear(self) -> None:
        """Truncate all query history & dictionaries cleanly and reclaim disk space."""
        self._clear_gen += 1
        self._bump_write_gen()
        with self._auth_lock:
            self._pruned_devices.clear()
        with self._pending_lock:
            self._pending_rows.clear()
            self._unflushed_events.clear()
        self.bus.clear_ring()

        with self._writer_lock:
            self._close_all_readers()
            if self._wconn is not None or self.db_path.is_file():
                conn = self._open_writer_conn_locked()
                conn.execute("BEGIN IMMEDIATE")
                try:
                    conn.execute("DELETE FROM queries")
                    conn.execute("DELETE FROM q_domains")
                    conn.execute("DELETE FROM q_clients")
                    conn.execute("DELETE FROM q_sources")
                    conn.execute("COMMIT")
                except Exception:
                    try:
                        conn.execute("ROLLBACK")
                    except Exception:
                        pass
                    raise
                self._dom_cache.clear()
                self._cli_cache.clear()
                self._src_cache.clear()
                self._rows_count = 0
                self._unique_domains = 0
                self._committed_since_prune = 0
                self._close_all_readers()
                try:
                    conn.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchall()
                    conn.execute("VACUUM")
                    conn.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchall()
                except sqlite3.Error:
                    pass
                self._chmod_db_files()
        self._disk_stats(force=True)
        self._bump_write_gen()

    # ── Parameterized Read & Analytics Queries ───────────────────────────
    def _matches_event_py(
        self,
        ev: dict[str, Any],
        *,
        user_norm: str,
        ip_norm: str,
        q_norm: str,
        domain_norm: str = "",
        outcomes: tuple[int, ...] | None,
        qtype_num: int | None,
        since_ms: int,
        before_id: int,
    ) -> bool:
        if before_id > 0 and int(ev["id"]) >= before_id:
            return False
        if since_ms > 0 and int(ev["ts_ms"]) < since_ms:
            return False
        if user_norm:
            ev_uid = ev.get("user_id")
            if user_norm == "_admin_all":
                if ev_uid not in ("_admin", "_dot"):
                    return False
            elif ev_uid != user_norm:
                return False
        if ip_norm:
            ev_ip = str(ev.get("ip") or "")
            if ip_norm != ev_ip and ip_norm not in ev_ip:
                return False
        if outcomes is not None and int(ev.get("outcome_code", -1)) not in outcomes:
            return False
        if qtype_num is not None and int(ev.get("qtype_num", -1)) != qtype_num:
            return False
        if domain_norm:
            dom = str(ev.get("domain") or "").lower()
            if not _match_domain_pattern_py(dom, domain_norm):
                return False
        if q_norm:
            dom = str(ev.get("domain") or "").lower()
            if q_norm.startswith("*.") or q_norm.startswith("="):
                if not _match_domain_pattern_py(dom, q_norm):
                    return False
            else:
                ev_ip = str(ev.get("ip") or "").lower()
                if q_norm not in dom and q_norm not in ev_ip:
                    return False
        return True

    def _resolve_min_id(self, conn: sqlite3.Connection, since_ms: int) -> int:
        """Resolve since_ms to exact PK lower bound via COVERING INDEX idx_q_ts (NTP-step-safe, -1 if none)."""
        if since_ms <= 0:
            return 0
        # O(log N) shortcut: if the oldest row already has ts_ms >= since_ms, its PK is guaranteed to be MIN(id)
        r0 = conn.execute("SELECT id, ts_ms FROM queries ORDER BY id ASC LIMIT 1").fetchone()
        if not r0:
            return -1
        if int(r0[1] or 0) >= since_ms:
            return int(r0[0])
        row = conn.execute(
            "SELECT MIN(id) FROM queries INDEXED BY idx_q_ts WHERE ts_ms >= ?",
            (since_ms,),
        ).fetchone()
        return int(row[0]) if (row and row[0] is not None) else -1

    def _resolve_domain_filter(
        self,
        conn: sqlite3.Connection,
        pat: str,
        *,
        allow_ip: bool,
    ) -> dict[str, Any]:
        """Resolve a domain/search pattern against q_domains (and q_clients when IP-compatible).

        Caps initial fetch at `_INLINE_DOMAIN_ID_LIMIT + 1` rows so broad wildcards
        never allocate huge Python lists; when truncated, resolves a compact `<= 400`
        complement (`NOT (...) LIMIT 401`) or `all_domains` inside the WAL snapshot.
        """
        c_match: list[int] = []
        if pat.startswith("*."):
            base = pat[2:].rstrip(".")
            d_cond = "name = ? OR name LIKE ? ESCAPE '\\'"
            d_params: list[Any] = [base, f"%.{_like_escape(base)}"]
        elif pat.startswith("="):
            base = pat[1:].rstrip(".")
            d_cond = "name = ?"
            d_params = [base]
        else:
            esc = _like_escape(pat)
            d_cond = "name LIKE ? ESCAPE '\\'"
            d_params = [f"%{esc}%"]
            if allow_ip and _IP_SEARCH_CHARS.issuperset(pat):
                c_match = [
                    r[0]
                    for r in conn.execute(
                        "SELECT id FROM q_clients WHERE ip LIKE ? ESCAPE '\\'",
                        (f"%{esc}%",),
                    ).fetchall()
                ]

        d_sql = f"SELECT id FROM q_domains WHERE {d_cond}"
        d_ids = [
            r[0]
            for r in conn.execute(
                f"{d_sql} LIMIT ?",
                (*d_params, _INLINE_DOMAIN_ID_LIMIT + 1),
            ).fetchall()
        ]
        truncated = len(d_ids) > _INLINE_DOMAIN_ID_LIMIT
        neg_dids: list[int] | None = None
        all_domains = False
        if truncated:
            neg_rows = conn.execute(
                f"SELECT id FROM q_domains WHERE NOT ({d_cond}) LIMIT 401",
                d_params,
            ).fetchall()
            if not neg_rows:
                all_domains = True
            elif len(neg_rows) <= 400:
                neg_dids = [r[0] for r in neg_rows]

        return {
            "d_ids": d_ids,
            "truncated": truncated,
            "neg_dids": neg_dids,
            "all_domains": all_domains,
            "d_sql": d_sql,
            "d_params": d_params,
            "c_ids": c_match,
        }

    def _resolve_search_filters(
        self,
        conn: sqlite3.Connection,
        *,
        cids: list[int] | None,
        domain_norm: str,
        q_norm: str,
    ) -> dict[str, Any] | None:
        """Resolve and combine `cids`, `domain=`, and `q=` filters inside a WAL snapshot.

        Returns None when provably empty (0 DB matches), else predicate components.
        """
        q_dids: list[int] | None = None
        q_neg_dids: list[int] | None = None
        q_d_sql = ""
        q_d_params: list[Any] = []
        q_cids: list[int] | None = None
        dom_dids: list[int] | None = None
        dom_neg_dids: list[int] | None = None
        dom_sql = ""
        dom_params: list[Any] = []

        d1 = self._resolve_domain_filter(conn, domain_norm, allow_ip=False) if domain_norm else None
        if d1 is not None and not d1["d_ids"]:
            return None

        q1 = self._resolve_domain_filter(conn, q_norm, allow_ip=True) if q_norm else None
        if q1 is not None and not q1["d_ids"] and not q1["c_ids"]:
            return None

        if d1 is not None and q1 is None:
            if not d1["all_domains"]:
                if d1["neg_dids"]:
                    q_neg_dids = d1["neg_dids"]
                else:
                    q_dids = d1["d_ids"]
                    q_d_sql = d1["d_sql"]
                    q_d_params = d1["d_params"]
        elif d1 is None and q1 is not None:
            if not q1["all_domains"]:
                if q1["neg_dids"]:
                    q_neg_dids = q1["neg_dids"]
                elif q1["d_ids"]:
                    q_dids = q1["d_ids"]
                    q_d_sql = q1["d_sql"]
                    q_d_params = q1["d_params"]
                if q1["c_ids"]:
                    q_cids = q1["c_ids"]
        elif d1 is not None and q1 is not None:
            # Both domain= and q= specified: must satisfy D1 AND (D2 OR C2)
            if not q1["c_ids"]:
                if d1["all_domains"] and q1["all_domains"]:
                    pass
                elif d1["all_domains"]:
                    if q1["neg_dids"]:
                        q_neg_dids = q1["neg_dids"]
                    else:
                        q_dids = q1["d_ids"]
                        q_d_sql = q1["d_sql"]
                        q_d_params = q1["d_params"]
                elif q1["all_domains"]:
                    if d1["neg_dids"]:
                        q_neg_dids = d1["neg_dids"]
                    else:
                        q_dids = d1["d_ids"]
                        q_d_sql = d1["d_sql"]
                        q_d_params = d1["d_params"]
                elif not d1["truncated"] and not q1["truncated"]:
                    inter = sorted(set(d1["d_ids"]).intersection(q1["d_ids"]))
                    if not inter:
                        return None
                    q_dids = inter
                elif not q1["truncated"] and d1["neg_dids"]:
                    neg_s = set(d1["neg_dids"])
                    inter = [x for x in q1["d_ids"] if x not in neg_s]
                    if not inter:
                        return None
                    q_dids = inter
                elif not d1["truncated"] and q1["neg_dids"]:
                    neg_s = set(q1["neg_dids"])
                    inter = [x for x in d1["d_ids"] if x not in neg_s]
                    if not inter:
                        return None
                    q_dids = inter
                else:
                    if d1["neg_dids"]:
                        dom_neg_dids = d1["neg_dids"]
                    else:
                        dom_dids = d1["d_ids"]
                        dom_sql = d1["d_sql"]
                        dom_params = d1["d_params"]
                    if q1["neg_dids"]:
                        q_neg_dids = q1["neg_dids"]
                    else:
                        q_dids = q1["d_ids"]
                        q_d_sql = q1["d_sql"]
                        q_d_params = q1["d_params"]
            else:
                if q1["all_domains"]:
                    if not d1["all_domains"]:
                        if d1["neg_dids"]:
                            q_neg_dids = d1["neg_dids"]
                        else:
                            q_dids = d1["d_ids"]
                            q_d_sql = d1["d_sql"]
                            q_d_params = d1["d_params"]
                elif not q1["d_ids"]:
                    if cids is not None:
                        c_inter = sorted(set(cids).intersection(q1["c_ids"]))
                        if not c_inter:
                            return None
                        cids = c_inter
                    else:
                        cids = q1["c_ids"]
                    if not d1["all_domains"]:
                        if d1["neg_dids"]:
                            q_neg_dids = d1["neg_dids"]
                        else:
                            q_dids = d1["d_ids"]
                            q_d_sql = d1["d_sql"]
                            q_d_params = d1["d_params"]
                else:
                    if not d1["all_domains"]:
                        if d1["neg_dids"]:
                            dom_neg_dids = d1["neg_dids"]
                        else:
                            dom_dids = d1["d_ids"]
                            dom_sql = d1["d_sql"]
                            dom_params = d1["d_params"]
                    if q1["neg_dids"]:
                        q_neg_dids = q1["neg_dids"]
                    else:
                        q_dids = q1["d_ids"]
                        q_d_sql = q1["d_sql"]
                        q_d_params = q1["d_params"]
                    q_cids = q1["c_ids"]

        # Fold pure client-only q_cids into cids when there is no q-domain OR branch
        if q_cids and not q_dids and not q_neg_dids:
            if cids is not None:
                c_inter = sorted(set(cids).intersection(q_cids))
                if not c_inter:
                    return None
                cids = c_inter
                q_cids = None

        return {
            "cids": cids,
            "q_dids": q_dids,
            "q_neg_dids": q_neg_dids,
            "q_d_sql": q_d_sql,
            "q_d_params": q_d_params,
            "q_cids": q_cids,
            "dom_dids": dom_dids,
            "dom_neg_dids": dom_neg_dids,
            "dom_sql": dom_sql,
            "dom_params": dom_params,
        }

    def _build_query_ids_sql(
        self,
        *,
        min_id: int,
        before_id: int,
        cids: list[int] | None,
        q_dids: list[int] | None,
        q_d_sql: str,
        q_d_params: list[Any],
        q_cids: list[int] | None,
        outcomes: tuple[int, ...] | None,
        qtype_num: int | None,
        fetch_limit: int,
        since_ms: int = 0,
        until_ms: int = 0,
        q_neg_dids: list[int] | None = None,
        dom_dids: list[int] | None = None,
        dom_neg_dids: list[int] | None = None,
        dom_sql: str = "",
        dom_params: list[Any] | None = None,
        select_full: bool = False,
    ) -> tuple[str, list[Any], list[str], list[Any]]:
        """Build 100% parameterized top-N SQL avoiding temp B-tree sorts on IN filters.

        When `select_full=True` and the plan streams strictly in `q.id DESC` order without
        requiring a temp B-tree sort (or uses a <=3-branch UNION ALL), returns all 10
        `queries` columns directly in a single pass; otherwise returns `q.id` (covering).
        Returns (sql, params, count_where_parts, count_params).
        """
        _FULL_COLS = (
            "q.id, q.ts_ms, q.client_id, q.domain_id, q.qtype, q.rcode, "
            "q.outcome, q.source_id, q.ttl, q.lat_us"
        )
        _BARE_COLS = "id, ts_ms, client_id, domain_id, qtype, rcode, outcome, source_id, ttl, lat_us"
        dom_params_eff = dom_params if dom_params is not None else []

        base_where: list[str] = []
        base_params: list[Any] = []
        if min_id > 0:
            base_where.append("q.id >= ?")
            base_params.append(min_id)
        if since_ms > 0:
            base_where.append("q.ts_ms >= ?")
            base_params.append(since_ms)
        if until_ms > 0:
            base_where.append("q.ts_ms <= ?")
            base_params.append(until_ms)

        # Build canonical count_where (without before_id) alongside structured predicates
        count_where = list(base_where)
        count_params = list(base_params)

        def _append_cids(parts: list[str], prms: list[Any], vals: list[int]) -> None:
            if len(vals) == 1:
                parts.append("q.client_id = ?")
                prms.append(vals[0])
            else:
                ph = ",".join("?" for _ in vals)
                parts.append(f"q.client_id IN ({ph})")
                prms.extend(vals)

        def _append_outcomes(parts: list[str], prms: list[Any], vals: tuple[int, ...]) -> None:
            if len(vals) == 1:
                parts.append("q.outcome = ?")
                prms.append(vals[0])
            else:
                ph = ",".join("?" for _ in vals)
                parts.append(f"q.outcome IN ({ph})")
                prms.extend(vals)

        def _append_dom_pred(
            parts: list[str],
            prms: list[Any],
            dids: list[int] | None,
            neg_dids: list[int] | None,
            d_sql_s: str,
            d_prms: list[Any],
        ) -> None:
            if neg_dids:
                if len(neg_dids) == 1:
                    parts.append("q.domain_id != ?")
                    prms.append(neg_dids[0])
                else:
                    ph = ",".join("?" for _ in neg_dids)
                    parts.append(f"q.domain_id NOT IN ({ph})")
                    prms.extend(neg_dids)
            elif dids:
                if len(dids) == 1:
                    parts.append("q.domain_id = ?")
                    prms.append(dids[0])
                elif len(dids) <= _INLINE_DOMAIN_ID_LIMIT:
                    ph = ",".join("?" for _ in dids)
                    parts.append(f"q.domain_id IN ({ph})")
                    prms.extend(dids)
                else:
                    parts.append(f"q.domain_id IN ({d_sql_s})")
                    prms.extend(d_prms)

        def _append_q_pred(parts: list[str], prms: list[Any]) -> None:
            or_clauses: list[str] = []
            _append_dom_pred(or_clauses, prms, q_dids, q_neg_dids, q_d_sql, q_d_params)
            if q_cids:
                if len(q_cids) == 1:
                    or_clauses.append("q.client_id = ?")
                    prms.append(q_cids[0])
                else:
                    ph = ",".join("?" for _ in q_cids)
                    or_clauses.append(f"q.client_id IN ({ph})")
                    prms.extend(q_cids)
            if len(or_clauses) == 1:
                parts.append(or_clauses[0])
            elif len(or_clauses) > 1:
                parts.append("(" + " OR ".join(or_clauses) + ")")

        if cids:
            _append_cids(count_where, count_params, cids)
        if dom_dids or dom_neg_dids:
            _append_dom_pred(count_where, count_params, dom_dids, dom_neg_dids, dom_sql, dom_params_eff)
        if q_dids or q_neg_dids or q_cids:
            _append_q_pred(count_where, count_params)
        if outcomes is not None:
            _append_outcomes(count_where, count_params, outcomes)
        if qtype_num is not None:
            count_where.append("q.qtype = ?")
            count_params.append(qtype_num)

        # Check if a single small multi-value indexed column can use UNION ALL per-value top-N
        has_q_or = bool((q_dids or q_neg_dids) and q_cids)
        has_dom_multi = bool(dom_dids and len(dom_dids) > 1)
        union_col = ""
        union_vals: list[int] = []
        extra_where = list(base_where)
        extra_params = list(base_params)
        if before_id > 0:
            extra_where.append("q.id < ?")
            extra_params.append(before_id)
        if dom_dids or dom_neg_dids:
            _append_dom_pred(extra_where, extra_params, dom_dids, dom_neg_dids, dom_sql, dom_params_eff)
        if qtype_num is not None:
            extra_where.append("q.qtype = ?")
            extra_params.append(qtype_num)

        if not has_q_or and not has_dom_multi:
            if (
                outcomes is not None
                and 2 <= len(outcomes) <= 16
                and (not cids or len(cids) == 1)
                and (not q_dids or len(q_dids) == 1)
                and (not q_cids or len(q_cids) == 1)
            ):
                union_col = "outcome"
                union_vals = list(outcomes)
                if cids:
                    _append_cids(extra_where, extra_params, cids)
                if q_dids or q_neg_dids or q_cids:
                    _append_q_pred(extra_where, extra_params)
            elif (
                cids
                and 2 <= len(cids) <= 16
                and (outcomes is None or len(outcomes) == 1)
                and (not q_dids or len(q_dids) == 1)
                and not q_cids
            ):
                union_col = "client_id"
                union_vals = list(cids)
                if q_dids or q_neg_dids:
                    _append_q_pred(extra_where, extra_params)
                if outcomes is not None:
                    _append_outcomes(extra_where, extra_params, outcomes)
            elif (
                q_dids
                and 2 <= len(q_dids) <= 16
                and not q_neg_dids
                and not q_cids
                and (outcomes is None or len(outcomes) == 1)
                and (not cids or len(cids) == 1)
            ):
                union_col = "domain_id"
                union_vals = list(q_dids)
                if cids:
                    _append_cids(extra_where, extra_params, cids)
                if outcomes is not None:
                    _append_outcomes(extra_where, extra_params, outcomes)
            elif (
                q_cids
                and 2 <= len(q_cids) <= 16
                and not q_dids
                and not q_neg_dids
                and (outcomes is None or len(outcomes) == 1)
                and (not cids or len(cids) == 1)
            ):
                union_col = "client_id"
                union_vals = list(q_cids)
                if cids:
                    _append_cids(extra_where, extra_params, cids)
                if outcomes is not None:
                    _append_outcomes(extra_where, extra_params, outcomes)

        if union_col and union_vals:
            branches: list[str] = []
            u_params: list[Any] = []
            extra_sql = (" AND " + " AND ".join(extra_where)) if extra_where else ""
            stream_union_full = select_full and len(union_vals) <= 3
            for val in union_vals:
                if stream_union_full:
                    branches.append(
                        f"SELECT {_BARE_COLS} FROM ("
                        f"SELECT {_FULL_COLS} FROM queries q WHERE q.{union_col} = ?{extra_sql} "
                        f"ORDER BY q.id DESC LIMIT ?"
                        f")"
                    )
                else:
                    branches.append(
                        f"SELECT id FROM ("
                        f"SELECT q.id AS id FROM queries q WHERE q.{union_col} = ?{extra_sql} "
                        f"ORDER BY q.id DESC LIMIT ?"
                        f")"
                    )
                u_params.append(val)
                u_params.extend(extra_params)
                u_params.append(fetch_limit)
            outer_cols = _BARE_COLS if stream_union_full else "id"
            ids_sql = (
                f"SELECT {outer_cols} FROM ("
                + " UNION ALL ".join(branches)
                + ") ORDER BY id DESC LIMIT ?"
            )
            u_params.append(fetch_limit)
            return ids_sql, u_params, count_where, count_params

        full_where = list(count_where)
        full_params = list(count_params)
        if before_id > 0:
            full_where.append("q.id < ?")
            full_params.append(before_id)
        where_sql = ("WHERE " + " AND ".join(full_where)) if full_where else ""
        can_stream_full = (
            select_full
            and not has_q_or
            and (not cids or len(cids) == 1)
            and (not q_dids or len(q_dids) == 1)
            and (not q_cids or len(q_cids) == 1)
            and (not dom_dids or len(dom_dids) == 1)
            and (outcomes is None or len(outcomes) == 1)
        )
        sel_cols = _FULL_COLS if can_stream_full else "q.id"
        ids_sql = f"SELECT {sel_cols} FROM queries q {where_sql} ORDER BY q.id DESC LIMIT ?"
        full_params.append(fetch_limit)
        return ids_sql, full_params, count_where, count_params

    def _build_top_domains_sql(
        self,
        *,
        min_id: int,
        cids: list[int] | None,
        outcomes: tuple[int, ...] | None,
        limit: int,
    ) -> tuple[str, list[Any]]:
        """Build tail PK-range top_domains SQL using GROUP BY +q.domain_id (never full idx_q_domain scan)."""
        where_parts: list[str] = []
        params: list[Any] = []
        if min_id > 0:
            where_parts.append("q.id >= ?")
            params.append(min_id)
        if cids:
            if len(cids) == 1:
                where_parts.append("q.client_id = ?")
                params.append(cids[0])
            else:
                ph = ",".join("?" for _ in cids)
                where_parts.append(f"q.client_id IN ({ph})")
                params.extend(cids)
        if outcomes is not None:
            if len(outcomes) == 1:
                where_parts.append("q.outcome = ?")
                params.append(outcomes[0])
            else:
                ph = ",".join("?" for _ in outcomes)
                where_parts.append(f"q.outcome IN ({ph})")
                params.extend(outcomes)
        w_sql = ("WHERE " + " AND ".join(where_parts)) if where_parts else ""
        sql = (
            "SELECT d.name, t.hits, t.blocked_hits, t.cached_hits, "
            "       t.last_ts_ms, t.avg_lat_ms, t.users_count "
            "FROM ("
            "  SELECT q.domain_id AS domain_id, "
            "         COUNT(*) AS hits, "
            "         COUNT(*) FILTER (WHERE q.outcome IN (2, 3)) AS blocked_hits, "
            "         COUNT(*) FILTER (WHERE q.outcome = 1) AS cached_hits, "
            "         MAX(q.ts_ms) AS last_ts_ms, "
            "         AVG(q.lat_us) / 1000.0 AS avg_lat_ms, "
            "         COUNT(DISTINCT c.user_id) AS users_count "
            "  FROM queries q "
            "  JOIN q_clients c ON c.id = q.client_id "
            f"  {w_sql} "
            "  GROUP BY +q.domain_id "
            "  ORDER BY hits DESC, last_ts_ms DESC "
            "  LIMIT ?"
            ") t "
            "JOIN q_domains d ON d.id = t.domain_id "
            "ORDER BY t.hits DESC, t.last_ts_ms DESC"
        )
        return sql, params + [limit]

    def query_logs(
        self,
        *,
        user: str = "",
        ip: str = "",
        q: str = "",
        domain: str = "",
        outcome: str = "",
        qtype: str = "",
        window: str = "live",
        before_id: int = 0,
        limit: int = 150,
    ) -> dict[str, Any]:
        """Fast, 100% parameterized query log search merging unflushed RAM + SQLite."""
        lim = max(1, min(500, int(limit or 150)))
        bid = max(0, int(before_id or 0))
        win = (window or "live").strip().lower()
        since_ms = 0
        if win in WINDOW_SECONDS:
            since_ms = int(time.time() * 1000) - WINDOW_SECONDS[win] * 1000

        user_norm = self._normalize_user_filter(user)
        ip_norm = _strip_ip_port(ip) if (ip or "").strip() else ""
        if ip_norm == "?":
            ip_norm = (ip or "").strip()
        q_norm = (q or "").strip().lower()
        domain_norm = (domain or "").strip().lower()
        outcomes = parse_outcomes_filter(outcome)
        qtype_num = parse_qtype_filter(qtype)
        cur_seq = self.bus.seq

        # Fast short-circuit on explicitly impossible filters
        if (outcomes is not None and len(outcomes) == 0) or qtype_num == -1:
            return {
                "items": [],
                "next_before_id": 0,
                "has_more": False,
                "seq": cur_seq,
                "source": "ram" if not self._persistence_enabled() else "sqlite",
                "total_matched": 0,
            }

        # RAM-only mode (max_mb == 0)
        if not self._persistence_enabled():
            snap = self.bus.snapshot()
            matched_all: list[dict[str, Any]] = []
            for ev in reversed(snap):
                if self._matches_event_py(
                    ev,
                    user_norm=user_norm,
                    ip_norm=ip_norm,
                    q_norm=q_norm,
                    domain_norm=domain_norm,
                    outcomes=outcomes,
                    qtype_num=qtype_num,
                    since_ms=since_ms,
                    before_id=bid,
                ):
                    matched_all.append(ev)
            has_more = len(matched_all) > lim
            items = matched_all[:lim]
            next_bid = int(items[-1]["id"]) if (has_more and items) else 0
            return {
                "items": items,
                "next_before_id": next_bid,
                "has_more": has_more,
                "seq": cur_seq,
                "source": "ram",
                "total_matched": len(matched_all),
            }

        # Collect unflushed RAM events first (newest first)
        with self._pending_lock:
            unflushed = list(self._unflushed_events)
        ram_items: list[dict[str, Any]] = []
        for ev in reversed(unflushed):
            if self._matches_event_py(
                ev,
                user_norm=user_norm,
                ip_norm=ip_norm,
                q_norm=q_norm,
                domain_norm=domain_norm,
                outcomes=outcomes,
                qtype_num=qtype_num,
                since_ms=since_ms,
                before_id=bid,
            ):
                ram_items.append(ev)

        conn = self._get_reader_conn()
        if conn is None:
            has_more = len(ram_items) > lim
            items = ram_items[:lim]
            return {
                "items": items,
                "next_before_id": int(items[-1]["id"]) if (has_more and items) else 0,
                "has_more": has_more,
                "seq": cur_seq,
                "source": "ram",
                "total_matched": len(ram_items),
            }

        users_map = self._snapshot_users()
        has_filters = bool(since_ms > 0 or user_norm or ip_norm or q_norm or domain_norm or outcomes is not None or qtype_num is not None)
        raw_rows: list[Any] = []
        cli_map: dict[int, tuple[str, str, str, str, str]] = {}
        dom_map: dict[int, str] = {}
        src_map: dict[int, str] = {}
        db_total_matched = 0
        short_circuit = False

        with _wal_read_snapshot(conn):
            min_id = 0
            if since_ms > 0:
                min_id = self._resolve_min_id(conn, since_ms)
                if min_id == -1:
                    short_circuit = True

            cids: list[int] | None = None
            if not short_circuit and (user_norm or ip_norm):
                c_where: list[str] = []
                c_params: list[Any] = []
                if user_norm:
                    if user_norm == "_admin_all":
                        c_where.append("user_id IN (?, ?)")
                        c_params.extend(("_admin", "_dot"))
                    else:
                        c_where.append("user_id = ?")
                        c_params.append(user_norm)
                if ip_norm:
                    try:
                        ipaddress.ip_address(ip_norm)
                        c_where.append("ip = ?")
                        c_params.append(ip_norm)
                    except ValueError:
                        c_where.append("ip LIKE ? ESCAPE '\\'")
                        c_params.append(f"%{_like_escape(ip_norm)}%")
                cids = [
                    int(r[0])
                    for r in conn.execute(
                        "SELECT id FROM q_clients WHERE " + " AND ".join(c_where),
                        c_params,
                    ).fetchall()
                ]
                if not cids:
                    short_circuit = True

            resolved: dict[str, Any] | None = None
            if not short_circuit:
                resolved = self._resolve_search_filters(
                    conn, cids=cids, domain_norm=domain_norm, q_norm=q_norm
                )
                if resolved is None:
                    short_circuit = True

            if not short_circuit and resolved is not None:
                cids = resolved["cids"]
                q_dids = resolved["q_dids"]
                q_neg_dids = resolved["q_neg_dids"]
                q_d_sql = resolved["q_d_sql"]
                q_d_params = resolved["q_d_params"]
                q_cids = resolved["q_cids"]
                dom_dids = resolved["dom_dids"]
                dom_neg_dids = resolved["dom_neg_dids"]
                dom_sql = resolved["dom_sql"]
                dom_params = resolved["dom_params"]

                ids_sql, ids_params, count_where, count_params = self._build_query_ids_sql(
                    min_id=min_id,
                    before_id=bid,
                    cids=cids,
                    q_dids=q_dids,
                    q_neg_dids=q_neg_dids,
                    q_d_sql=q_d_sql,
                    q_d_params=q_d_params,
                    q_cids=q_cids,
                    dom_dids=dom_dids,
                    dom_neg_dids=dom_neg_dids,
                    dom_sql=dom_sql,
                    dom_params=dom_params,
                    outcomes=outcomes,
                    qtype_num=qtype_num,
                    fetch_limit=lim + 1,
                    select_full=True,
                )
                fetched = conn.execute(ids_sql, ids_params).fetchall()
                if fetched and len(fetched[0]) == 1:
                    matched_ids = [int(r[0]) for r in fetched]
                    ph = ",".join("?" for _ in matched_ids)
                    raw_rows = conn.execute(
                        "SELECT id, ts_ms, client_id, domain_id, qtype, rcode, outcome, source_id, ttl, lat_us "
                        f"FROM queries WHERE id IN ({ph}) ORDER BY id DESC",
                        matched_ids,
                    ).fetchall()
                else:
                    raw_rows = fetched

                # Hydrate only distinct dictionary IDs referenced by this page (zero per-row JOINs)
                if raw_rows:
                    need_cids = list({int(r[2]) for r in raw_rows})
                    if len(need_cids) == 1:
                        c_rows = conn.execute(
                            "SELECT id, user_id, ip, proto FROM q_clients WHERE id = ?",
                            (need_cids[0],),
                        ).fetchall()
                    else:
                        ph_c = ",".join("?" for _ in need_cids)
                        c_rows = conn.execute(
                            f"SELECT id, user_id, ip, proto FROM q_clients WHERE id IN ({ph_c})",
                            need_cids,
                        ).fetchall()
                    for cid_r, uid_r, ip_r, proto_r in c_rows:
                        uid_s = str(uid_r)
                        uname, uslug = _resolve_uid_from_map(users_map, uid_s)
                        cli_map[int(cid_r)] = (uid_s, uname, uslug, str(ip_r), str(proto_r))

                    need_dids = list({int(r[3]) for r in raw_rows})
                    if len(need_dids) == 1:
                        d_rows = conn.execute(
                            "SELECT id, name FROM q_domains WHERE id = ?",
                            (need_dids[0],),
                        ).fetchall()
                    else:
                        ph_d = ",".join("?" for _ in need_dids)
                        d_rows = conn.execute(
                            f"SELECT id, name FROM q_domains WHERE id IN ({ph_d})",
                            need_dids,
                        ).fetchall()
                    for did_r, dname_r in d_rows:
                        dom_map[int(did_r)] = str(dname_r)

                    need_sids = list({int(r[7]) for r in raw_rows})
                    if len(need_sids) == 1:
                        s_rows = conn.execute(
                            "SELECT id, name FROM q_sources WHERE id = ?",
                            (need_sids[0],),
                        ).fetchall()
                    else:
                        ph_s = ",".join("?" for _ in need_sids)
                        s_rows = conn.execute(
                            f"SELECT id, name FROM q_sources WHERE id IN ({ph_s})",
                            need_sids,
                        ).fetchall()
                    for sid_r, sname_r in s_rows:
                        src_map[int(sid_r)] = str(sname_r)

                # Compute DB match count inside the same WAL snapshot
                if not has_filters:
                    db_total_matched = self._rows_count
                elif bid == 0 and len(raw_rows) <= lim:
                    # Fetched fewer than lim + 1 rows with no before_id -> len(raw_rows) is exact
                    db_total_matched = len(raw_rows)
                elif (
                    q_neg_dids
                    and not dom_dids
                    and not dom_neg_dids
                    and not cids
                    and not q_cids
                    and outcomes is None
                    and qtype_num is None
                    and min_id == 0
                ):
                    ph_neg = ",".join("?" for _ in q_neg_dids)
                    neg_cnt = int(
                        conn.execute(
                            f"SELECT COUNT(*) FROM queries WHERE domain_id IN ({ph_neg})",
                            q_neg_dids,
                        ).fetchone()[0]
                        or 0
                    )
                    db_tot = int(conn.execute("SELECT COUNT(*) FROM queries").fetchone()[0] or 0)
                    db_total_matched = min(100001, max(0, db_tot - neg_cnt))
                elif not count_where:
                    db_tot = int(conn.execute("SELECT COUNT(*) FROM queries").fetchone()[0] or 0)
                    db_total_matched = min(100001, db_tot)
                else:
                    cw_sql = "WHERE " + " AND ".join(count_where)
                    c_row = conn.execute(
                        f"SELECT COUNT(*) FROM (SELECT 1 FROM queries q {cw_sql} LIMIT 100001)",
                        count_params,
                    ).fetchone()
                    db_total_matched = int(c_row[0] or 0)

        if short_circuit:
            has_more = len(ram_items) > lim
            items = ram_items[:lim]
            return {
                "items": items,
                "next_before_id": int(items[-1]["id"]) if (has_more and items) else 0,
                "has_more": has_more,
                "seq": cur_seq,
                "source": "sqlite",
                "total_matched": len(ram_items),
            }

        _qtype_get = QTYPE_MAP.get
        _rcode_get = RCODE_MAP.get
        _outcome_get = OUTCOME_NAMES.get
        _cli_get = cli_map.get
        _dom_get = dom_map.get
        _src_get = src_map.get
        _round = round
        db_items: list[dict[str, Any]] = []
        _db_append = db_items.append
        for qid, ts_ms, cid, did, qt, rc, oc, sid, ttl, lat_us in raw_rows:
            c_info = _cli_get(cid)
            d_name = _dom_get(did)
            s_name = _src_get(sid)
            if c_info is None or d_name is None or s_name is None:
                continue
            _db_append({
                "id": qid,
                "ts_ms": ts_ms,
                "user_id": c_info[0],
                "user_name": c_info[1],
                "user_slug": c_info[2],
                "ip": c_info[3],
                "proto": c_info[4],
                "domain": d_name,
                "qtype": _qtype_get(qt) or f"TYPE{qt}",
                "qtype_num": qt,
                "rcode": _rcode_get(rc) or f"RCODE{rc}",
                "rcode_num": rc,
                "outcome": _outcome_get(oc, "upstream"),
                "outcome_code": oc,
                "source": s_name,
                "ttl": ttl,
                "lat_us": lat_us,
                "lat_ms": _round(lat_us / 1000.0, 2),
            })

        # Merge unflushed RAM items + SQLite items deduplicated by id (desc)
        if not ram_items:
            merged = db_items
        else:
            seen: set[int] = set()
            merged = []
            for ev in ram_items:
                eid = int(ev["id"])
                if eid not in seen:
                    seen.add(eid)
                    merged.append(ev)
            for ev in db_items:
                eid = int(ev["id"])
                if eid not in seen:
                    seen.add(eid)
                    merged.append(ev)
            merged.sort(key=lambda x: int(x["id"]), reverse=True)

        has_more = len(merged) > lim
        items = merged[:lim]
        next_bid = int(items[-1]["id"]) if (has_more and items) else 0

        unflushed_extra = sum(1 for ev in ram_items if int(ev["id"]) > self._max_flushed_id)
        total_matched = db_total_matched + unflushed_extra

        return {
            "items": items,
            "next_before_id": next_bid,
            "has_more": has_more,
            "seq": cur_seq,
            "source": "sqlite",
            "total_matched": total_matched,
        }

    def iter_export_rows(
        self,
        *,
        client: str = "",
        user: str = "",
        ip: str = "",
        q: str = "",
        domain: str = "",
        outcome: str = "",
        qtype: str = "",
        window: str = "",
        since_ms: int = 0,
        until_ms: int = 0,
        limit: int = 50000,
        batch_size: int = 1000,
    ) -> Iterator[dict[str, Any]]:
        """Stream up to 50,000 filtered query rows in O(1)-RAM keyset batches without holding a long read lock."""
        lim = max(1, min(50000, int(limit or 50000)))
        bsize = max(1, min(2000, int(batch_size or 1000)))
        eff_since_ms = max(0, int(since_ms or 0))
        eff_until_ms = max(0, int(until_ms or 0))
        win = (window or "").strip().lower()
        if eff_since_ms <= 0 and win in WINDOW_SECONDS:
            eff_since_ms = int(time.time() * 1000) - WINDOW_SECONDS[win] * 1000
        if eff_since_ms > 0 and eff_until_ms > 0 and eff_since_ms > eff_until_ms:
            return

        raw_user = (user or "").strip()
        raw_ip = (ip or "").strip()
        raw_client = (client or "").strip()
        if raw_client and not raw_user and not raw_ip:
            cand_ip = _strip_ip_port(raw_client)
            try:
                ipaddress.ip_address(cand_ip)
                raw_ip = cand_ip
            except ValueError:
                raw_user = raw_client

        user_norm = self._normalize_user_filter(raw_user)
        ip_norm = _strip_ip_port(raw_ip) if raw_ip else ""
        if ip_norm == "?":
            ip_norm = raw_ip
        q_norm = (q or "").strip().lower()
        domain_norm = (domain or "").strip().lower()
        outcomes = parse_outcomes_filter(outcome)
        qtype_num = parse_qtype_filter(qtype)

        if (outcomes is not None and len(outcomes) == 0) or qtype_num == -1:
            return

        def _match_until(ev: dict[str, Any]) -> bool:
            if eff_until_ms > 0 and int(ev.get("ts_ms") or 0) > eff_until_ms:
                return False
            return True

        # RAM-only mode (max_mb == 0)
        if not self._persistence_enabled():
            yielded = 0
            for ev in reversed(self.bus.snapshot()):
                if yielded >= lim:
                    break
                if _match_until(ev) and self._matches_event_py(
                    ev,
                    user_norm=user_norm,
                    ip_norm=ip_norm,
                    q_norm=q_norm,
                    domain_norm=domain_norm,
                    outcomes=outcomes,
                    qtype_num=qtype_num,
                    since_ms=eff_since_ms,
                    before_id=0,
                ):
                    yield ev
                    yielded += 1
            return

        # Yield newest matching unflushed RAM events first, deduplicated against SQLite batches
        with self._pending_lock:
            unflushed = list(self._unflushed_events)
        seen_unflushed: set[int] = set()
        remaining = lim
        for ev in reversed(unflushed):
            if remaining <= 0:
                return
            if _match_until(ev) and self._matches_event_py(
                ev,
                user_norm=user_norm,
                ip_norm=ip_norm,
                q_norm=q_norm,
                domain_norm=domain_norm,
                outcomes=outcomes,
                qtype_num=qtype_num,
                since_ms=eff_since_ms,
                before_id=0,
            ):
                eid = int(ev["id"])
                if eid not in seen_unflushed:
                    seen_unflushed.add(eid)
                    remaining -= 1
                    yield ev

        if remaining <= 0:
            return

        conn = self._get_reader_conn()
        if conn is None:
            return

        users_map = self._snapshot_users()
        min_id = 0
        before_id = 0
        cids: list[int] | None = None
        resolved: dict[str, Any] | None = None
        src_map: dict[int, str] = {}
        cli_map: dict[int, tuple[str, str, str, str, str]] | None = None

        # Resolve bounds, dictionary filters, and compact lookup maps inside one brief WAL snapshot
        with _wal_read_snapshot(conn):
            if eff_since_ms > 0:
                min_id = self._resolve_min_id(conn, eff_since_ms)
                if min_id == -1:
                    return

            if eff_until_ms > 0:
                hi_row = conn.execute(
                    "SELECT MAX(id) FROM queries INDEXED BY idx_q_ts WHERE ts_ms <= ?",
                    (eff_until_ms,),
                ).fetchone()
            else:
                hi_row = conn.execute("SELECT MAX(id) FROM queries").fetchone()
            if not hi_row or hi_row[0] is None:
                return
            before_id = int(hi_row[0]) + 1

            if user_norm or ip_norm:
                c_where: list[str] = []
                c_params: list[Any] = []
                if user_norm:
                    if user_norm == "_admin_all":
                        c_where.append("user_id IN (?, ?)")
                        c_params.extend(("_admin", "_dot"))
                    else:
                        c_where.append("user_id = ?")
                        c_params.append(user_norm)
                if ip_norm:
                    try:
                        ipaddress.ip_address(ip_norm)
                        c_where.append("ip = ?")
                        c_params.append(ip_norm)
                    except ValueError:
                        c_where.append("ip LIKE ? ESCAPE '\\'")
                        c_params.append(f"%{_like_escape(ip_norm)}%")
                cids = [
                    int(r[0])
                    for r in conn.execute(
                        "SELECT id FROM q_clients WHERE " + " AND ".join(c_where),
                        c_params,
                    ).fetchall()
                ]
                if not cids:
                    return

            resolved = self._resolve_search_filters(
                conn, cids=cids, domain_norm=domain_norm, q_norm=q_norm
            )
            if resolved is None:
                return

            src_map = {int(r[0]): str(r[1]) for r in conn.execute("SELECT id, name FROM q_sources")}
            cli_cnt = int(conn.execute("SELECT COUNT(*) FROM q_clients").fetchone()[0] or 0)
            if cli_cnt <= _EXPORT_CLI_PRELOAD_MAX:
                cli_map = {}
                for cid_r, uid_r, ip_r, proto_r in conn.execute(
                    "SELECT id, user_id, ip, proto FROM q_clients"
                ):
                    uid_s = str(uid_r)
                    uname, uslug = _resolve_uid_from_map(users_map, uid_s)
                    cli_map[int(cid_r)] = (uid_s, uname, uslug, str(ip_r), str(proto_r))

        cids = resolved["cids"]
        q_dids = resolved["q_dids"]
        q_neg_dids = resolved["q_neg_dids"]
        q_d_sql = resolved["q_d_sql"]
        q_d_params = resolved["q_d_params"]
        q_cids = resolved["q_cids"]
        dom_dids = resolved["dom_dids"]
        dom_neg_dids = resolved["dom_neg_dids"]
        dom_sql = resolved["dom_sql"]
        dom_params = resolved["dom_params"]

        # Bounded O(1)-RAM per-stream caches (cleared automatically if cardinality exceeds cap)
        dom_cache: dict[int, str] = {}
        cli_cache: dict[int, tuple[str, str, str, str, str]] = {}
        _qtype_get = QTYPE_MAP.get
        _rcode_get = RCODE_MAP.get
        _outcome_get = OUTCOME_NAMES.get

        while remaining > 0:
            chunk_lim = min(bsize, remaining + len(seen_unflushed)) if seen_unflushed else min(bsize, remaining)
            chunk_lim = max(1, min(bsize, chunk_lim))
            ids_sql, ids_params, _, _ = self._build_query_ids_sql(
                min_id=min_id,
                before_id=before_id,
                cids=cids,
                q_dids=q_dids,
                q_neg_dids=q_neg_dids,
                q_d_sql=q_d_sql,
                q_d_params=q_d_params,
                q_cids=q_cids,
                dom_dids=dom_dids,
                dom_neg_dids=dom_neg_dids,
                dom_sql=dom_sql,
                dom_params=dom_params,
                outcomes=outcomes,
                qtype_num=qtype_num,
                fetch_limit=chunk_lim,
                since_ms=eff_since_ms,
                until_ms=eff_until_ms,
                select_full=True,
            )
            fetched = conn.execute(ids_sql, ids_params).fetchall()
            if not fetched:
                break

            if len(fetched[0]) == 1:
                matched_ids = [int(r[0]) for r in fetched]
                raw_rows: list[Any] = []
                for off in range(0, len(matched_ids), _INLINE_DOMAIN_ID_LIMIT):
                    sub_ids = matched_ids[off : off + _INLINE_DOMAIN_ID_LIMIT]
                    ph = ",".join("?" for _ in sub_ids)
                    raw_rows.extend(
                        conn.execute(
                            "SELECT id, ts_ms, client_id, domain_id, qtype, rcode, outcome, source_id, ttl, lat_us "
                            f"FROM queries WHERE id IN ({ph}) ORDER BY id DESC",
                            sub_ids,
                        ).fetchall()
                    )
                last_id = matched_ids[-1]
                fetched_cnt = len(matched_ids)
            else:
                raw_rows = fetched
                last_id = int(raw_rows[-1][0])
                fetched_cnt = len(raw_rows)

            # Hydrate uncached domain_ids in bounded O(1) RAM
            missing_dids = {r[3] for r in raw_rows if r[3] not in dom_cache}
            if missing_dids:
                if len(dom_cache) + len(missing_dids) > _EXPORT_DOM_CACHE_MAX:
                    dom_cache.clear()
                    missing_dids = {r[3] for r in raw_rows}
                miss_d = list(missing_dids)
                for off in range(0, len(miss_d), _INLINE_DOMAIN_ID_LIMIT):
                    sub_d = miss_d[off : off + _INLINE_DOMAIN_ID_LIMIT]
                    ph_d = ",".join("?" for _ in sub_d)
                    for did_r, dname_r in conn.execute(
                        f"SELECT id, name FROM q_domains WHERE id IN ({ph_d})", sub_d
                    ):
                        dom_cache[did_r] = dname_r

            cli_lookup = cli_map if cli_map is not None else cli_cache
            if cli_map is None:
                missing_cids = {r[2] for r in raw_rows if r[2] not in cli_cache}
                if missing_cids:
                    if len(cli_cache) + len(missing_cids) > _EXPORT_CLI_CACHE_MAX:
                        cli_cache.clear()
                        missing_cids = {r[2] for r in raw_rows}
                    miss_c = list(missing_cids)
                    for off in range(0, len(miss_c), _INLINE_DOMAIN_ID_LIMIT):
                        sub_c = miss_c[off : off + _INLINE_DOMAIN_ID_LIMIT]
                        ph_c = ",".join("?" for _ in sub_c)
                        for cid_r, uid_r, ip_r, proto_r in conn.execute(
                            f"SELECT id, user_id, ip, proto FROM q_clients WHERE id IN ({ph_c})", sub_c
                        ):
                            uname, uslug = _resolve_uid_from_map(users_map, uid_r)
                            cli_cache[cid_r] = (uid_r, uname, uslug, ip_r, proto_r)

            _cli_get = cli_lookup.get
            _dom_get = dom_cache.get
            _src_get = src_map.get
            _round = round
            batch_rows: list[dict[str, Any]] = []
            _batch_append = batch_rows.append
            for qid, ts_ms, cid, did, qt, rc, oc, sid, ttl, lat_us in raw_rows:
                if seen_unflushed and qid in seen_unflushed:
                    continue
                c_info = _cli_get(cid)
                dom_name = _dom_get(did)
                src_name = _src_get(sid)
                if c_info is None or dom_name is None or src_name is None:
                    continue
                _batch_append({
                    "id": qid,
                    "ts_ms": ts_ms,
                    "user_id": c_info[0],
                    "user_name": c_info[1],
                    "user_slug": c_info[2],
                    "ip": c_info[3],
                    "proto": c_info[4],
                    "domain": dom_name,
                    "qtype": _qtype_get(qt) or f"TYPE{qt}",
                    "qtype_num": qt,
                    "rcode": _rcode_get(rc) or f"RCODE{rc}",
                    "rcode_num": rc,
                    "outcome": _outcome_get(oc, "upstream"),
                    "outcome_code": oc,
                    "source": src_name,
                    "ttl": ttl,
                    "lat_us": lat_us,
                    "lat_ms": _round(lat_us / 1000.0, 2),
                })

            # Cursor is completely drained above before yielding -> zero long read lock held
            before_id = last_id
            for item in batch_rows:
                if remaining <= 0:
                    return
                remaining -= 1
                yield item

            if fetched_cnt < chunk_lim or before_id <= 1:
                break

    def top_domains(
        self,
        *,
        user: str = "",
        window: str = "24h",
        outcome: str = "",
        limit: int = 50,
    ) -> dict[str, Any]:
        """Aggregate top visited domains, top blocked domains, and top clients."""
        lim = max(1, min(200, int(limit or 50)))
        win = (window or "24h").strip().lower()
        since_ms = 0
        if win in WINDOW_SECONDS:
            since_ms = int(time.time() * 1000) - WINDOW_SECONDS[win] * 1000
        elif win not in ("all", "live"):
            win = "24h"
            since_ms = int(time.time() * 1000) - 86400 * 1000

        user_norm = self._normalize_user_filter(user)
        outcomes = parse_outcomes_filter(outcome)

        if outcomes is not None and len(outcomes) == 0:
            return {"window": win, "domains": [], "blocked_domains": [], "clients": [], "source": "sqlite"}

        cur_seq = self.bus.seq
        cur_wgen = self._write_gen
        cur_cgen = self._clear_gen
        cache_key = (win, user_norm, outcomes, lim)
        mono_now = time.monotonic()
        with self._top_cache_lock:
            hit = self._top_cache.get(cache_key)
            if (
                hit is not None
                and hit[1] == cur_seq
                and hit[2] == cur_wgen
                and hit[3] == cur_cgen
                and (mono_now - hit[0]) < TOP_DOMAINS_CACHE_TTL_S
            ):
                self._top_cache.move_to_end(cache_key)
                return _copy_top_domains_result(hit[4])

        def _store_top_cache(res: dict[str, Any]) -> dict[str, Any]:
            with self._top_cache_lock:
                if self.bus.seq == cur_seq and self._write_gen == cur_wgen and self._clear_gen == cur_cgen:
                    self._top_cache[cache_key] = (time.monotonic(), cur_seq, cur_wgen, cur_cgen, res)
                    self._top_cache.move_to_end(cache_key)
                    while len(self._top_cache) > TOP_DOMAINS_CACHE_MAX:
                        self._top_cache.popitem(last=False)
            return _copy_top_domains_result(res)

        if not self._persistence_enabled() or (self._rows_count == 0 and self.bus.ring_len() > 0):
            return _store_top_cache(self._top_domains_ram(win, since_ms, user_norm, outcomes, lim))

        conn = self._get_reader_conn()
        if conn is None:
            return _store_top_cache(self._top_domains_ram(win, since_ms, user_norm, outcomes, lim))

        min_id = self._resolve_min_id(conn, since_ms)
        if min_id == -1:
            return _store_top_cache({"window": win, "domains": [], "blocked_domains": [], "clients": [], "source": "sqlite"})

        cids: list[int] | None = None
        if user_norm:
            if user_norm == "_admin_all":
                cids = [
                    int(r[0])
                    for r in conn.execute(
                        "SELECT id FROM q_clients WHERE user_id IN (?, ?)",
                        ("_admin", "_dot"),
                    ).fetchall()
                ]
            else:
                cids = [
                    int(r[0])
                    for r in conn.execute("SELECT id FROM q_clients WHERE user_id = ?", (user_norm,)).fetchall()
                ]
            if not cids:
                return _store_top_cache({"window": win, "domains": [], "blocked_domains": [], "clients": [], "source": "sqlite"})

        dom_sql, dom_params = self._build_top_domains_sql(
            min_id=min_id, cids=cids, outcomes=outcomes, limit=lim
        )
        dom_rows = conn.execute(dom_sql, dom_params).fetchall()
        domains = [
            {
                "domain": str(r[0]),
                "hits": int(r[1]),
                "blocked_hits": int(r[2] or 0),
                "cached_hits": int(r[3] or 0),
                "last_ts_ms": int(r[4] or 0),
                "avg_lat_ms": round(float(r[5] or 0.0), 2),
                "users_count": int(r[6] or 0),
            }
            for r in dom_rows
        ]

        if outcomes == (OUTCOME_BLOCKED_LIST, OUTCOME_BLOCKED_CUSTOM):
            blocked_domains = [
                {
                    "domain": d["domain"],
                    "hits": d["hits"],
                    "blocked_hits": d["blocked_hits"],
                    "cached_hits": 0,
                    "last_ts_ms": d["last_ts_ms"],
                    "avg_lat_ms": d["avg_lat_ms"],
                    "users_count": d["users_count"],
                }
                for d in domains
            ]
        else:
            blk_sql, blk_params = self._build_top_domains_sql(
                min_id=min_id,
                cids=cids,
                outcomes=(OUTCOME_BLOCKED_LIST, OUTCOME_BLOCKED_CUSTOM),
                limit=lim,
            )
            blk_rows = conn.execute(blk_sql, blk_params).fetchall()
            blocked_domains = [
                {
                    "domain": str(r[0]),
                    "hits": int(r[1]),
                    "blocked_hits": int(r[2] or 0),
                    "cached_hits": 0,
                    "last_ts_ms": int(r[4] or 0),
                    "avg_lat_ms": round(float(r[5] or 0.0), 2),
                    "users_count": int(r[6] or 0),
                }
                for r in blk_rows
            ]

        cli_where: list[str] = []
        cli_params: list[Any] = []
        if min_id > 0:
            cli_where.append("q.id >= ?")
            cli_params.append(min_id)
        if cids:
            if len(cids) == 1:
                cli_where.append("q.client_id = ?")
                cli_params.append(cids[0])
            else:
                ph = ",".join("?" for _ in cids)
                cli_where.append(f"q.client_id IN ({ph})")
                cli_params.extend(cids)
        cw_sql = ("WHERE " + " AND ".join(cli_where)) if cli_where else ""
        # Group by client_id first so q_clients join runs once per unique client (~50 rows)
        # instead of once per query row (50k-300k rows), then roll up by user_id.
        cli_rows = conn.execute(
            "SELECT c.user_id, SUM(t.hits) AS hits, "
            "       SUM(t.blocked_hits) AS blocked_hits, "
            "       SUM(t.cached_hits) AS cached_hits, "
            "       MAX(t.last_ts_ms) AS last_ts_ms "
            "FROM ("
            "  SELECT q.client_id AS client_id, COUNT(*) AS hits, "
            "         COUNT(*) FILTER (WHERE q.outcome IN (2, 3)) AS blocked_hits, "
            "         COUNT(*) FILTER (WHERE q.outcome = 1) AS cached_hits, "
            "         MAX(q.ts_ms) AS last_ts_ms "
            "  FROM queries q "
            f"  {cw_sql} "
            "  GROUP BY +q.client_id"
            ") t "
            "JOIN q_clients c ON c.id = t.client_id "
            "GROUP BY c.user_id "
            "ORDER BY hits DESC "
            "LIMIT ?",
            cli_params + [lim],
        ).fetchall()

        clients = []
        for r in cli_rows:
            uid = str(r[0])
            uname, uslug = self._resolve_user(uid)
            clients.append({
                "user_id": uid,
                "user_name": uname,
                "user_slug": uslug,
                "hits": int(r[1]),
                "blocked_hits": int(r[2] or 0),
                "cached_hits": int(r[3] or 0),
                "last_ts_ms": int(r[4] or 0),
            })

        return _store_top_cache({
            "window": win,
            "domains": domains,
            "blocked_domains": blocked_domains,
            "clients": clients,
            "source": "sqlite",
        })

    def _top_domains_ram(
        self,
        win: str,
        since_ms: int,
        user_norm: str,
        outcomes: tuple[int, ...] | None,
        lim: int,
    ) -> dict[str, Any]:
        snap = self.bus.snapshot()
        dom_agg: dict[str, dict[str, Any]] = {}
        blk_agg: dict[str, dict[str, Any]] = {}
        cli_agg: dict[str, dict[str, Any]] = {}

        for ev in snap:
            ts = int(ev.get("ts_ms") or 0)
            if since_ms > 0 and ts < since_ms:
                continue
            uid = str(ev.get("user_id") or "_admin")
            if user_norm:
                if user_norm == "_admin_all":
                    if uid not in ("_admin", "_dot"):
                        continue
                elif uid != user_norm:
                    continue
            oc = int(ev.get("outcome_code", OUTCOME_UPSTREAM))
            is_blk = oc in (OUTCOME_BLOCKED_LIST, OUTCOME_BLOCKED_CUSTOM)
            is_cache = oc == OUTCOME_CACHE
            dom = str(ev.get("domain") or "")
            lat_us = int(ev.get("lat_us") or 0)

            c_rec = cli_agg.setdefault(
                uid,
                {"hits": 0, "blocked_hits": 0, "cached_hits": 0, "last_ts_ms": 0},
            )
            c_rec["hits"] += 1
            if is_blk:
                c_rec["blocked_hits"] += 1
            if is_cache:
                c_rec["cached_hits"] += 1
            if ts > c_rec["last_ts_ms"]:
                c_rec["last_ts_ms"] = ts

            if outcomes is None or oc in outcomes:
                d_rec = dom_agg.setdefault(
                    dom,
                    {"hits": 0, "blocked_hits": 0, "cached_hits": 0, "last_ts_ms": 0, "lat_sum": 0, "users": set()},
                )
                d_rec["hits"] += 1
                if is_blk:
                    d_rec["blocked_hits"] += 1
                if is_cache:
                    d_rec["cached_hits"] += 1
                if ts > d_rec["last_ts_ms"]:
                    d_rec["last_ts_ms"] = ts
                d_rec["lat_sum"] += lat_us
                d_rec["users"].add(uid)

            if is_blk:
                b_rec = blk_agg.setdefault(
                    dom,
                    {"hits": 0, "blocked_hits": 0, "cached_hits": 0, "last_ts_ms": 0, "lat_sum": 0, "users": set()},
                )
                b_rec["hits"] += 1
                b_rec["blocked_hits"] += 1
                if ts > b_rec["last_ts_ms"]:
                    b_rec["last_ts_ms"] = ts
                b_rec["lat_sum"] += lat_us
                b_rec["users"].add(uid)

        def _fmt_doms(agg: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
            ranked = sorted(agg.items(), key=lambda kv: (-kv[1]["hits"], -kv[1]["last_ts_ms"]))[:lim]
            return [
                {
                    "domain": name,
                    "hits": d["hits"],
                    "blocked_hits": d["blocked_hits"],
                    "cached_hits": d["cached_hits"],
                    "last_ts_ms": d["last_ts_ms"],
                    "avg_lat_ms": round((d["lat_sum"] / max(1, d["hits"])) / 1000.0, 2),
                    "users_count": len(d["users"]),
                }
                for name, d in ranked
            ]

        clients = []
        for uid, c in sorted(cli_agg.items(), key=lambda kv: -kv[1]["hits"])[:lim]:
            uname, uslug = self._resolve_user(uid)
            clients.append({
                "user_id": uid,
                "user_name": uname,
                "user_slug": uslug,
                "hits": c["hits"],
                "blocked_hits": c["blocked_hits"],
                "cached_hits": c["cached_hits"],
                "last_ts_ms": c["last_ts_ms"],
            })

        return {
            "window": win,
            "domains": _fmt_doms(dom_agg),
            "blocked_domains": _fmt_doms(blk_agg),
            "clients": clients,
            "source": "ram",
        }

    def storage_status(self) -> dict[str, Any]:
        """Return storage metrics, disk headroom, capacity estimates, and rolling 60s stats."""
        db_b, wal_b, fs_free, fs_total, safety, eff_cap = self._quota_info(force_fs=False)
        total_b = db_b + wal_b
        bstats = self.bus.stats()
        ram_rows = self.bus.ring_len()

        oldest_ts_ms = 0
        newest_ts_ms = 0
        rows_count = self._rows_count
        unique_domains = self._unique_domains

        if self._persistence_enabled() and self.db_path.is_file():
            conn = self._get_reader_conn()
            if conn is not None:
                try:
                    r_old = conn.execute("SELECT ts_ms FROM queries ORDER BY id ASC LIMIT 1").fetchone()
                    r_new = conn.execute("SELECT ts_ms FROM queries ORDER BY id DESC LIMIT 1").fetchone()
                    if r_old:
                        oldest_ts_ms = int(r_old[0] or 0)
                    if r_new:
                        newest_ts_ms = int(r_new[0] or 0)
                except sqlite3.Error:
                    pass
        else:
            snap = self.bus.snapshot()
            rows_count = len(snap)
            if snap:
                oldest_ts_ms = int(snap[0].get("ts_ms") or 0)
                newest_ts_ms = int(snap[-1].get("ts_ms") or 0)
                unique_domains = len({str(ev.get("domain") or "") for ev in snap})

        bytes_per_row = round(total_b / rows_count, 2) if (self._persistence_enabled() and rows_count > 0) else 0.0
        est_bpr = bytes_per_row if bytes_per_row >= 32.0 else EST_DEFAULT_BYTES_PER_ROW
        est_capacity = int(eff_cap / est_bpr) if eff_cap > 0 else 0

        return {
            "max_mb": self._max_mb,
            "live_enabled": self._live_enabled,
            "db_bytes": db_b,
            "wal_bytes": wal_b,
            "total_bytes": total_b,
            "rows_count": rows_count,
            "ram_rows": ram_rows,
            "unique_domains": unique_domains,
            "oldest_ts_ms": oldest_ts_ms,
            "newest_ts_ms": newest_ts_ms,
            "disk_free_bytes": fs_free,
            "disk_total_bytes": fs_total,
            "safety_reserve_bytes": safety,
            "effective_max_bytes": eff_cap,
            "bytes_per_row": bytes_per_row,
            "est_capacity_rows": est_capacity,
            "seq": bstats["seq"],
            "qps": bstats["qps"],
            "total_1m": bstats["total_1m"],
            "blocked_1m": bstats["blocked_1m"],
            "cached_1m": bstats["cached_1m"],
            "sock_path": str(self.sock_path),
            "db_path": str(self.db_path),
            "running": self._running,
        }

    def recent_legacy_rows(self, limit: int = 80) -> list[dict[str, Any]]:
        """Backwards-compatible recent_queries list for legacy logs.js alongside rich fields."""
        lim = max(1, min(200, int(limit or 80)))
        snap = self.bus.snapshot()
        if snap:
            items = list(reversed(snap))[:lim]
        elif self._persistence_enabled() and self._rows_count > 0:
            items = self.query_logs(limit=lim)["items"]
        else:
            return []

        now_ms = int(time.time() * 1000)
        out: list[dict[str, Any]] = []
        for ev in items:
            age_s = max(0.0, (now_ms - int(ev.get("ts_ms") or now_ms)) / 1000.0)
            out.append({
                # Legacy logs.js fields
                "age": f"{age_s:.1f}s",
                "client": str(ev.get("ip") or ""),
                "name": str(ev.get("domain") or ""),
                "type": str(ev.get("qtype") or ""),
                "rcode": str(ev.get("rcode") or ""),
                "server": str(ev.get("source") or ""),
                "lat_ms": ev.get("lat_ms", 0.0),
                # Rich v1.4.0 fields
                "id": int(ev.get("id") or 0),
                "ts_ms": int(ev.get("ts_ms") or 0),
                "user_id": str(ev.get("user_id") or "_admin"),
                "user_name": str(ev.get("user_name") or "Admin"),
                "proto": str(ev.get("proto") or "DoH"),
                "outcome": str(ev.get("outcome") or "upstream"),
                "source": str(ev.get("source") or ""),
                "ttl": int(ev.get("ttl") or 0),
            })
        return out

    # ── Overview Analytics Engine (v1.3.4) ───────────────────────────────
    def _resolve_analytics_user_name(
        self,
        uid: str,
        user_map: dict[str, Any] | None,
        sni_client_map: dict[str, dict[str, Any]],
    ) -> str:
        if user_map and uid in user_map:
            ent = user_map[uid]
            if isinstance(ent, dict):
                nm = str(ent.get("name") or "").strip()
                if nm:
                    return nm
            elif isinstance(ent, str) and ent.strip():
                return ent.strip()
        uname, _uslug = self._resolve_user(uid)
        if uname and uname != uid:
            return uname
        sc = sni_client_map.get(uid)
        if sc and sc.get("user_name"):
            return str(sc["user_name"])
        return uname or uid

    def overview_analytics(
        self,
        window: str = "24h",
        sni_stats: dict[str, Any] | None = None,
        user_map: dict[str, Any] | None = None,
        *,
        user: str = "",
        now_s: float | None = None,
    ) -> dict[str, Any]:
        """Compute Overview traffic, destination, category, client & SNI analytics (global or per-user)."""
        win = (window or "24h").strip().lower()
        if win not in ANALYTICS_WINDOWS:
            raise ValueError(f"invalid analytics window: {window!r}")
        window_s, num_buckets, step_s = ANALYTICS_WINDOWS[win]

        raw_user = (user or "").strip()
        target_uids: set[str] | None = None
        user_echo = ""
        if raw_user:
            if raw_user.lower() == "_admin_all":
                target_uids = {"_admin", "_dot"}
                user_echo = "_admin_all"
            else:
                u_norm = self._normalize_user_filter(raw_user)
                target_uids = {u_norm}
                user_echo = u_norm

        now_ts = float(now_s) if now_s is not None else time.time()
        end_s = int(now_ts)
        now_ms = int(now_ts * 1000)
        start_ms = now_ms - window_s * 1000
        step_ms = step_s * 1000
        end_excl_ms = start_ms + num_buckets * step_ms
        qpm_span_s = min(window_s, 300)
        qpm_start_ms = now_ms - qpm_span_s * 1000

        bkt_total = [0] * num_buckets
        bkt_cached = [0] * num_buckets
        bkt_sni = [0] * num_buckets
        bkt_blocked = [0] * num_buckets

        outcome_counts: dict[int, int] = {}
        lat_sum_us = 0
        lat_bins: dict[int, int] = {}
        p50_override_ms: float | None = None
        # dom_agg[domain] = [tot, blk, sni, psd]
        dom_agg: dict[str, list[int]] = {}
        # cli_agg[user_id] = [tot, blk, sni, last_ts_ms]
        cli_agg: dict[str, list[int]] = {}
        cnt_qpm = 0

        def _ingest_py_events(events: list[dict[str, Any]], min_ev_id: int = 0) -> None:
            nonlocal lat_sum_us, cnt_qpm
            for ev in events:
                if min_ev_id > 0 and int(ev.get("id") or 0) <= min_ev_id:
                    continue
                ts = int(ev.get("ts_ms") or 0)
                if ts < start_ms:
                    continue
                uid = str(ev.get("user_id") or "_admin")
                if target_uids is not None and uid not in target_uids:
                    continue
                idx = (ts - start_ms) // step_ms
                if idx < 0:
                    continue
                if idx >= num_buckets:
                    idx = num_buckets - 1
                oc = int(ev.get("outcome_code", OUTCOME_UPSTREAM))
                outcome_counts[oc] = outcome_counts.get(oc, 0) + 1
                if oc == OUTCOME_PAUSED:
                    continue

                lat_us = max(0, int(ev.get("lat_us") or 0))
                dom = str(ev.get("domain") or "").strip().lower().rstrip(".")

                bkt_total[idx] += 1
                if oc == OUTCOME_CACHE:
                    bkt_cached[idx] += 1
                elif oc == OUTCOME_SNI_PROXY:
                    bkt_sni[idx] += 1
                elif oc in (OUTCOME_BLOCKED_LIST, OUTCOME_BLOCKED_CUSTOM):
                    bkt_blocked[idx] += 1

                lat_sum_us += lat_us
                lb = _lat_to_bin(lat_us)
                lat_bins[lb] = lat_bins.get(lb, 0) + 1

                if ts >= qpm_start_ms:
                    cnt_qpm += 1

                is_blk = 1 if oc in (OUTCOME_BLOCKED_LIST, OUTCOME_BLOCKED_CUSTOM) else 0
                is_sni = 1 if oc == OUTCOME_SNI_PROXY else 0

                if dom:
                    drec = dom_agg.get(dom)
                    if drec is None:
                        dom_agg[dom] = [1, is_blk, is_sni, 0]
                    else:
                        drec[0] += 1
                        drec[1] += is_blk
                        drec[2] += is_sni

                crec = cli_agg.get(uid)
                if crec is None:
                    cli_agg[uid] = [1, is_blk, is_sni, ts]
                else:
                    crec[0] += 1
                    crec[1] += is_blk
                    crec[2] += is_sni
                    if ts > crec[3]:
                        crec[3] = ts

        if not self._persistence_enabled():
            _ingest_py_events(self.bus.snapshot(), min_ev_id=0)
        else:
            with self._pending_lock:
                unflushed = list(self._unflushed_events)
            conn = self._get_reader_conn()
            if conn is None:
                _ingest_py_events(self.bus.snapshot(), min_ev_id=0)
            else:
                sql_max_id = 0
                cid_sql = ""
                cid_params: list[int] = []
                skip_sql = False
                # [N2] Pin one consistent MVCC WAL read snapshot across all multi-query reads
                # so a mid-flight writer commit can never double-count with unflushed events.
                with _wal_read_snapshot(conn):
                    try:
                        row_hi = conn.execute("SELECT id FROM queries ORDER BY id DESC LIMIT 1").fetchone()
                        if row_hi:
                            sql_max_id = int(row_hi[0] or 0)
                        if target_uids is not None and sql_max_id > 0:
                            u_list = sorted(target_uids)
                            ph_u = ",".join("?" for _ in u_list)
                            cids = [
                                int(r[0])
                                for r in conn.execute(
                                    f"SELECT id FROM q_clients WHERE user_id IN ({ph_u})",
                                    u_list,
                                ).fetchall()
                            ]
                            if not cids:
                                skip_sql = True
                            elif len(cids) == 1:
                                cid_sql = " AND client_id = ?"
                                cid_params = [cids[0]]
                            else:
                                ph_c = ",".join("?" for _ in cids)
                                cid_sql = f" AND client_id IN ({ph_c})"
                                cid_params = cids
                        min_id = -1 if (skip_sql or sql_max_id <= 0) else self._resolve_min_id(conn, start_ms)
                    except sqlite3.Error:
                        min_id = -1

                    if min_id != -1:
                        est_rows = sql_max_id - min_id + 1
                        used_fastpath = False
                        # Large global windows (e.g. 7d/30d on 300k+ rows): covering-index fast path
                        # eliminates 4 full-table TEMP B-TREE GROUP BY sorts (215 ms -> ~55 ms cold).
                        if target_uids is None and est_rows >= COVERING_FASTPATH_MIN_ROWS:
                            edges: list[int] = [min_id]
                            for b_i in range(1, num_buckets):
                                e_row = conn.execute(
                                    "SELECT id FROM queries INDEXED BY idx_q_ts "
                                    "WHERE ts_ms >= ? ORDER BY ts_ms ASC LIMIT 1",
                                    (start_ms + b_i * step_ms,),
                                ).fetchone()
                                edges.append(int(e_row[0]) if e_row else sql_max_id + 1)
                            edges.append(sql_max_id + 1)
                            is_mono = all(edges[i] <= edges[i + 1] for i in range(num_buckets))
                            if is_mono:
                                out_of_order = conn.execute(
                                    "SELECT 1 FROM queries INDEXED BY idx_q_ts "
                                    "WHERE ts_ms < ? AND id >= ? LIMIT 1",
                                    (start_ms, min_id),
                                ).fetchone()
                                is_mono = out_of_order is None

                            if is_mono:
                                used_fastpath = True
                                r_lo = conn.execute("SELECT id FROM queries ORDER BY id ASC LIMIT 1").fetchone()
                                full_tbl = bool(r_lo and int(r_lo[0] or 0) == min_id)
                                # 1) Buckets + outcome totals strictly via covering idx_q_outcome (~4 ms)
                                for oc in (
                                    OUTCOME_UPSTREAM,
                                    OUTCOME_CACHE,
                                    OUTCOME_BLOCKED_LIST,
                                    OUTCOME_BLOCKED_CUSTOM,
                                    OUTCOME_ALLOWED_RULE,
                                    OUTCOME_PAUSED,
                                    OUTCOME_ERROR,
                                    OUTCOME_SNI_PROXY,
                                ):
                                    if not conn.execute(
                                        "SELECT 1 FROM queries INDEXED BY idx_q_outcome "
                                        "WHERE outcome = ? AND id >= ? LIMIT 1",
                                        (oc, min_id),
                                    ).fetchone():
                                        continue
                                    tot_oc = 0
                                    for b_i in range(num_buckets):
                                        lo, hi = edges[b_i], edges[b_i + 1]
                                        if lo >= hi:
                                            continue
                                        c_val = int(
                                            conn.execute(
                                                "SELECT COUNT(*) FROM queries INDEXED BY idx_q_outcome "
                                                "WHERE outcome = ? AND id >= ? AND id < ?",
                                                (oc, lo, hi),
                                            ).fetchone()[0]
                                            or 0
                                        )
                                        if c_val:
                                            tot_oc += c_val
                                            if oc != OUTCOME_PAUSED:
                                                bkt_total[b_i] += c_val
                                                if oc == OUTCOME_CACHE:
                                                    bkt_cached[b_i] += c_val
                                                elif oc == OUTCOME_SNI_PROXY:
                                                    bkt_sni[b_i] += c_val
                                                elif oc in (OUTCOME_BLOCKED_LIST, OUTCOME_BLOCKED_CUSTOM):
                                                    bkt_blocked[b_i] += c_val
                                    if tot_oc:
                                        outcome_counts[oc] = outcome_counts.get(oc, 0) + tot_oc

                                # 2) Covering idx_q_domain & idx_q_client totals (zero temp B-tree sort, ~15 ms)
                                if full_tbl:
                                    dom_tot_rows = conn.execute(
                                        "SELECT domain_id, COUNT(*) FROM queries INDEXED BY idx_q_domain "
                                        "GROUP BY domain_id"
                                    ).fetchall()
                                    cli_tot_rows = conn.execute(
                                        "SELECT client_id, COUNT(*), MAX(id) FROM queries INDEXED BY idx_q_client "
                                        "GROUP BY client_id"
                                    ).fetchall()
                                else:
                                    dom_tot_rows = conn.execute(
                                        "SELECT domain_id, COUNT(*) FROM queries INDEXED BY idx_q_domain "
                                        "WHERE id >= ? GROUP BY domain_id",
                                        (min_id,),
                                    ).fetchall()
                                    cli_tot_rows = conn.execute(
                                        "SELECT client_id, COUNT(*), MAX(id) FROM queries INDEXED BY idx_q_client "
                                        "WHERE id >= ? GROUP BY client_id",
                                        (min_id,),
                                    ).fetchall()

                                # 3) Per-outcome 2-tuple idx_q_outcome scans ONLY for non-default outcomes (blk/sni/paused)
                                dom_blk: dict[int, int] = collections.defaultdict(int)
                                dom_sni: dict[int, int] = collections.defaultdict(int)
                                dom_psd: dict[int, int] = collections.defaultdict(int)
                                cli_blk: dict[int, int] = collections.defaultdict(int)
                                cli_sni: dict[int, int] = collections.defaultdict(int)
                                cli_psd: dict[int, int] = collections.defaultdict(int)
                                psd_lat_us = 0
                                for oc_s, d_map, c_map in (
                                    (OUTCOME_BLOCKED_LIST, dom_blk, cli_blk),
                                    (OUTCOME_BLOCKED_CUSTOM, dom_blk, cli_blk),
                                    (OUTCOME_SNI_PROXY, dom_sni, cli_sni),
                                    (OUTCOME_PAUSED, dom_psd, cli_psd),
                                ):
                                    if oc_s not in outcome_counts:
                                        continue
                                    for did_r, cid_r in conn.execute(
                                        "SELECT domain_id, client_id FROM queries INDEXED BY idx_q_outcome "
                                        "WHERE outcome = ? AND id >= ?",
                                        (oc_s, min_id),
                                    ).fetchall():
                                        d_map[did_r] += 1
                                        c_map[cid_r] += 1
                                if OUTCOME_PAUSED in outcome_counts:
                                    psd_lat_us = int(
                                        (
                                            conn.execute(
                                                "SELECT COALESCE(SUM(lat_us), 0) "
                                                "FROM queries INDEXED BY idx_q_outcome "
                                                "WHERE outcome = 5 AND id >= ?",
                                                (min_id,),
                                            ).fetchone()
                                            or (0,)
                                        )[0]
                                        or 0
                                    )

                                # Rank top-5000 served domains and batch-hydrate names by PK
                                dom_ranked: list[tuple[int, int, int, int]] = []
                                for did_r, tot_d in dom_tot_rows:
                                    srv_d = int(tot_d) - dom_psd.get(did_r, 0)
                                    if srv_d > 0:
                                        dom_ranked.append(
                                            (srv_d, dom_sni.get(did_r, 0), dom_blk.get(did_r, 0), int(did_r))
                                        )
                                top_doms = (
                                    heapq.nlargest(5000, dom_ranked)
                                    if len(dom_ranked) > 5000
                                    else dom_ranked
                                )
                                top_dids = [x[3] for x in top_doms]
                                did_names: dict[int, str] = {}
                                for off in range(0, len(top_dids), 900):
                                    ch_d = top_dids[off : off + 900]
                                    ph_d = ",".join("?" for _ in ch_d)
                                    for did_k, dname_k in conn.execute(
                                        f"SELECT id, name FROM q_domains WHERE id IN ({ph_d})", ch_d
                                    ).fetchall():
                                        did_names[int(did_k)] = str(dname_k or "")
                                for srv_d, sni_d, blk_d, did_k in top_doms:
                                    dom = did_names.get(did_k, "").strip().lower().rstrip(".")
                                    if dom:
                                        dom_agg[dom] = [srv_d, blk_d, sni_d, 0]

                                # Hydrate client_id -> user_id + latest served ts_ms
                                if cli_tot_rows:
                                    cid_list = [int(r[0]) for r in cli_tot_rows]
                                    cid_to_uid: dict[int, str] = {}
                                    for off in range(0, len(cid_list), 900):
                                        ch_c = cid_list[off : off + 900]
                                        ph_c = ",".join("?" for _ in ch_c)
                                        for ck, uk in conn.execute(
                                            f"SELECT id, user_id FROM q_clients WHERE id IN ({ph_c})", ch_c
                                        ).fetchall():
                                            cid_to_uid[int(ck)] = str(uk or "_admin")

                                    max_id_by_cid = {int(r[0]): int(r[2] or 0) for r in cli_tot_rows}
                                    mid_list = sorted({mid for mid in max_id_by_cid.values() if mid > 0})
                                    ts_by_qid: dict[int, tuple[int, int]] = {}
                                    for off in range(0, len(mid_list), 900):
                                        ch_q = mid_list[off : off + 900]
                                        ph_q = ",".join("?" for _ in ch_q)
                                        for qk, tsk, ock in conn.execute(
                                            f"SELECT id, ts_ms, outcome FROM queries WHERE id IN ({ph_q})", ch_q
                                        ).fetchall():
                                            ts_by_qid[int(qk)] = (int(tsk or 0), int(ock or 0))

                                    for cid_r, tot_c, max_qid in cli_tot_rows:
                                        cid_i = int(cid_r)
                                        srv_c = int(tot_c) - cli_psd.get(cid_i, 0)
                                        if srv_c <= 0:
                                            continue
                                        uid = cid_to_uid.get(cid_i, "_admin")
                                        last_ts_c, last_oc_c = ts_by_qid.get(int(max_qid or 0), (0, 0))
                                        if last_oc_c == OUTCOME_PAUSED:
                                            r_act = conn.execute(
                                                "SELECT ts_ms FROM queries INDEXED BY idx_q_client "
                                                "WHERE client_id = ? AND id >= ? AND outcome != 5 "
                                                "ORDER BY id DESC LIMIT 1",
                                                (cid_i, min_id),
                                            ).fetchone()
                                            last_ts_c = int(r_act[0] or 0) if r_act else 0
                                        crec = cli_agg.get(uid)
                                        if crec is None:
                                            cli_agg[uid] = [srv_c, cli_blk.get(cid_i, 0), cli_sni.get(cid_i, 0), last_ts_c]
                                        else:
                                            crec[0] += srv_c
                                            crec[1] += cli_blk.get(cid_i, 0)
                                            crec[2] += cli_sni.get(cid_i, 0)
                                            if last_ts_c > crec[3]:
                                                crec[3] = last_ts_c

                                # 4) Single-pass SUM(lat_us) (0 GROUP BY, ~6.5 ms) + 4096-pt systematic PK stride p50 (~2 ms)
                                lsum_all = int(
                                    (
                                        conn.execute(
                                            "SELECT COALESCE(SUM(lat_us), 0) FROM queries WHERE id >= ?",
                                            (min_id,),
                                        ).fetchone()
                                        or (0,)
                                    )[0]
                                    or 0
                                )
                                lat_sum_us += max(0, lsum_all - psd_lat_us)

                                stride = max(1, est_rows // 4096)
                                sample_ids = list(range(min_id, sql_max_id + 1, stride))
                                sample_lats: list[int] = []
                                for off in range(0, len(sample_ids), 900):
                                    ch_s = sample_ids[off : off + 900]
                                    ph_sl = ",".join("?" for _ in ch_s)
                                    sample_lats.extend(
                                        int(r[0] or 0)
                                        for r in conn.execute(
                                            f"SELECT lat_us FROM queries WHERE id IN ({ph_sl}) AND outcome != 5",
                                            ch_s,
                                        ).fetchall()
                                    )
                                if len(sample_lats) >= 512:
                                    sample_lats.sort()
                                    p50_override_ms = round(sample_lats[len(sample_lats) // 2] / 1000.0, 1)
                                else:
                                    rows_lat = conn.execute(
                                        "SELECT CASE "
                                        "         WHEN lat_us <= 0 THEN 0 "
                                        "         WHEN lat_us < 100000 THEN lat_us / 100 "
                                        "         ELSE 1000 + (lat_us - 100000) / 1000 "
                                        "       END AS b, COUNT(*) "
                                        "FROM queries "
                                        "WHERE id >= ? AND ts_ms >= ? AND outcome != 5 "
                                        "GROUP BY b",
                                        [min_id, start_ms],
                                    ).fetchall()
                                    for b_raw, c_raw in rows_lat:
                                        b_int = int(b_raw or 0)
                                        lat_bins[b_int] = lat_bins.get(b_int, 0) + int(c_raw or 0)

                                # 5) Live 5-minute served query count for qpm_now
                                min_id_5m = self._resolve_min_id(conn, qpm_start_ms)
                                if min_id_5m != -1:
                                    r5 = conn.execute(
                                        "SELECT COUNT(*) FROM queries WHERE id >= ? AND ts_ms >= ? AND outcome != 5",
                                        [min_id_5m, qpm_start_ms],
                                    ).fetchone()
                                    cnt_qpm += int(r5[0] or 0) if r5 else 0

                        if not used_fastpath:
                            # 1) Time-series buckets + outcome totals + latency sum (single PK tail scan)
                            rows_bkt = conn.execute(
                                "SELECT CASE WHEN ts_ms >= ? THEN ? ELSE (ts_ms - ?) / ? END AS bkt, "
                                "       outcome, COUNT(*), COALESCE(SUM(lat_us), 0) "
                                "FROM queries "
                                f"WHERE id >= ? AND ts_ms >= ?{cid_sql} "
                                "GROUP BY bkt, outcome",
                                [end_excl_ms, num_buckets - 1, start_ms, step_ms, min_id, start_ms] + cid_params,
                            ).fetchall()
                            for bkt_raw, oc_raw, c_raw, lsum_raw in rows_bkt:
                                idx = int(bkt_raw or 0)
                                if idx < 0:
                                    idx = 0
                                elif idx >= num_buckets:
                                    idx = num_buckets - 1
                                oc = int(oc_raw or 0)
                                c = int(c_raw or 0)
                                outcome_counts[oc] = outcome_counts.get(oc, 0) + c
                                if oc == OUTCOME_PAUSED:
                                    continue
                                bkt_total[idx] += c
                                if oc == OUTCOME_CACHE:
                                    bkt_cached[idx] += c
                                elif oc == OUTCOME_SNI_PROXY:
                                    bkt_sni[idx] += c
                                elif oc in (OUTCOME_BLOCKED_LIST, OUTCOME_BLOCKED_CUSTOM):
                                    bkt_blocked[idx] += c
                                lat_sum_us += int(lsum_raw or 0)

                            # 2) Per-domain totals + blocked/SNI split excluding OUTCOME_PAUSED (PK tail scan + bounded top-5000 post-agg PK join)
                            rows_dom = conn.execute(
                                "SELECT d.name, t.tot, t.blk, t.sni "
                                "FROM ("
                                "  SELECT domain_id, "
                                "         COUNT(*) AS tot, "
                                "         SUM(CASE WHEN outcome IN (2, 3) THEN 1 ELSE 0 END) AS blk, "
                                "         SUM(CASE WHEN outcome = 7 THEN 1 ELSE 0 END) AS sni "
                                "  FROM queries "
                                f"  WHERE id >= ? AND ts_ms >= ? AND outcome != 5{cid_sql} "
                                "  GROUP BY +domain_id "
                                "  ORDER BY tot DESC, sni DESC, blk DESC "
                                "  LIMIT 5000"
                                ") t "
                                "JOIN q_domains d ON d.id = t.domain_id",
                                [min_id, start_ms] + cid_params,
                            ).fetchall()
                            for dname, tot_d, blk_d, sni_d in rows_dom:
                                dom = str(dname or "").strip().lower().rstrip(".")
                                if not dom:
                                    continue
                                dom_agg[dom] = [
                                    int(tot_d or 0),
                                    int(blk_d or 0),
                                    int(sni_d or 0),
                                    0,
                                ]

                            # 3) Per-client totals excluding OUTCOME_PAUSED (PK tail scan + small q_clients join)
                            rows_cli = conn.execute(
                                "SELECT c.user_id, SUM(t.tot), SUM(t.blk), SUM(t.sni), MAX(t.last_ts) "
                                "FROM ("
                                "  SELECT client_id, "
                                "         COUNT(*) AS tot, "
                                "         SUM(CASE WHEN outcome IN (2, 3) THEN 1 ELSE 0 END) AS blk, "
                                "         SUM(CASE WHEN outcome = 7 THEN 1 ELSE 0 END) AS sni, "
                                "         MAX(ts_ms) AS last_ts "
                                "  FROM queries "
                                f"  WHERE id >= ? AND ts_ms >= ? AND outcome != 5{cid_sql} "
                                "  GROUP BY +client_id"
                                ") t "
                                "JOIN q_clients c ON c.id = t.client_id "
                                "GROUP BY c.user_id",
                                [min_id, start_ms] + cid_params,
                            ).fetchall()
                            for uid_r, tot_c, blk_c, sni_c, last_c in rows_cli:
                                uid = str(uid_r or "_admin")
                                cli_agg[uid] = [
                                    int(tot_c or 0),
                                    int(blk_c or 0),
                                    int(sni_c or 0),
                                    int(last_c or 0),
                                ]

                            # 4) Compact latency histogram excluding OUTCOME_PAUSED for exact-to-0.1ms p50_latency_ms
                            rows_lat = conn.execute(
                                "SELECT CASE "
                                "         WHEN lat_us <= 0 THEN 0 "
                                "         WHEN lat_us < 100000 THEN lat_us / 100 "
                                "         ELSE 1000 + (lat_us - 100000) / 1000 "
                                "       END AS b, COUNT(*) "
                                "FROM queries "
                                f"WHERE id >= ? AND ts_ms >= ? AND outcome != 5{cid_sql} "
                                "GROUP BY b",
                                [min_id, start_ms] + cid_params,
                            ).fetchall()
                            for b_raw, c_raw in rows_lat:
                                b_int = int(b_raw or 0)
                                lat_bins[b_int] = lat_bins.get(b_int, 0) + int(c_raw or 0)

                            # 5) Live 5-minute served query count (excluding OUTCOME_PAUSED) for qpm_now
                            min_id_5m = self._resolve_min_id(conn, qpm_start_ms)
                            if min_id_5m != -1:
                                r5 = conn.execute(
                                    f"SELECT COUNT(*) FROM queries WHERE id >= ? AND ts_ms >= ? AND outcome != 5{cid_sql}",
                                    [min_id_5m, qpm_start_ms] + cid_params,
                                ).fetchone()
                                cnt_qpm += int(r5[0] or 0) if r5 else 0

                # Merge any newly ingested rows not yet flushed to SQLite (instant read-your-writes)
                if unflushed:
                    _ingest_py_events(unflushed, min_ev_id=sql_max_id)

        # ── Summary counters & percentages (excluding OUTCOME_PAUSED from served totals) ─
        paused = outcome_counts.get(OUTCOME_PAUSED, 0)
        total = sum(cnt for oc, cnt in outcome_counts.items() if oc != OUTCOME_PAUSED)
        upstream = outcome_counts.get(OUTCOME_UPSTREAM, 0) + outcome_counts.get(OUTCOME_ALLOWED_RULE, 0)
        cached = outcome_counts.get(OUTCOME_CACHE, 0)
        sni_proxy = outcome_counts.get(OUTCOME_SNI_PROXY, 0)
        blocked = outcome_counts.get(OUTCOME_BLOCKED_LIST, 0) + outcome_counts.get(OUTCOME_BLOCKED_CUSTOM, 0)
        errors = outcome_counts.get(OUTCOME_ERROR, 0)

        cache_hit_pct = round(cached * 100.0 / total, 1) if total > 0 else 0.0
        blocked_pct = round(blocked * 100.0 / total, 1) if total > 0 else 0.0
        sni_pct = round(sni_proxy * 100.0 / total, 1) if total > 0 else 0.0
        avg_latency_ms = round((lat_sum_us / total) / 1000.0, 1) if total > 0 else 0.0
        p50_latency_ms = p50_override_ms if (p50_override_ms is not None and total > 0) else _compute_p50_ms(lat_bins, total)
        qpm_now = round(cnt_qpm / (qpm_span_s / 60.0), 1) if cnt_qpm > 0 else 0.0

        # ── Normalize SNI proxy stats snapshot for joins ─────────────────
        sni_doc = sni_stats if isinstance(sni_stats, dict) else {}
        sni_host_map: dict[str, dict[str, Any]] = {}
        raw_top_hosts = sni_doc.get("top_hosts")
        if isinstance(raw_top_hosts, list):
            for h in raw_top_hosts:
                if not isinstance(h, dict):
                    continue
                hname = str(h.get("host") or h.get("domain") or "").strip().lower().rstrip(".")
                if not hname:
                    continue
                cur_h = sni_host_map.get(hname)
                if cur_h is None:
                    sni_host_map[hname] = {
                        "preset": str(h.get("preset") or "").strip(),
                        "conns": int(h.get("conns") or 0),
                        "bytes_down": int(h.get("bytes_down") or 0),
                        "bytes_up": int(h.get("bytes_up") or 0),
                    }
                else:
                    if not cur_h["preset"] and h.get("preset"):
                        cur_h["preset"] = str(h.get("preset") or "").strip()
                    cur_h["conns"] += int(h.get("conns") or 0)
                    cur_h["bytes_down"] += int(h.get("bytes_down") or 0)
                    cur_h["bytes_up"] += int(h.get("bytes_up") or 0)

        sni_client_map: dict[str, dict[str, Any]] = {}
        raw_by_client = sni_doc.get("by_client")
        if isinstance(raw_by_client, list):
            for cl in raw_by_client:
                if not isinstance(cl, dict):
                    continue
                cuid = str(cl.get("user_id") or "").strip()
                if not cuid:
                    continue
                cur_c = sni_client_map.get(cuid)
                if cur_c is None:
                    sni_client_map[cuid] = {
                        "user_name": str(cl.get("user_name") or "").strip(),
                        "conns": int(cl.get("conns") or 0),
                        "bytes_down": int(cl.get("bytes_down") or 0),
                        "bytes_up": int(cl.get("bytes_up") or 0),
                    }
                else:
                    cur_c["conns"] += int(cl.get("conns") or 0)
                    cur_c["bytes_down"] += int(cl.get("bytes_down") or 0)
                    cur_c["bytes_up"] += int(cl.get("bytes_up") or 0)

        # ── Destinations (top_allowed, top_sni, top_blocked) & Categories ─
        cat_counts: dict[str, int] = {}
        allowed_rows: list[tuple[int, str, int, int]] = []
        sni_rows_cand: dict[str, tuple[int, dict[str, Any], str]] = {}
        blocked_rows: list[tuple[int, str]] = []

        sum_dom_tot = 0
        sum_dom_blk = 0
        for dom, rec in dom_agg.items():
            tot_d, blk_d, sni_d, psd_d = rec
            served_d = tot_d - psd_d
            sum_dom_tot += served_d
            sum_dom_blk += blk_d
            if blk_d > 0:
                cat_counts["ads"] = cat_counts.get("ads", 0) + blk_d
                blocked_rows.append((blk_d, dom))
            preset_for_sni = ""
            if sni_d > 0:
                sh_hit = sni_host_map.get(dom)
                preset_for_sni = (sh_hit["preset"] if sh_hit and sh_hit["preset"] else _match_sni_preset(dom))
                sni_cat = categorize_domain(dom, OUTCOME_SNI_PROXY, preset_for_sni)
                cat_counts[sni_cat] = cat_counts.get(sni_cat, 0) + sni_d
                sni_rows_cand[dom] = (sni_d, sh_hit or {}, preset_for_sni)
            rem_d = served_d - blk_d - sni_d
            if rem_d > 0:
                rem_cat = categorize_domain(dom, OUTCOME_UPSTREAM, "")
                cat_counts[rem_cat] = cat_counts.get(rem_cat, 0) + rem_d
            allowed_d = served_d - blk_d
            if allowed_d > 0:
                allowed_rows.append((allowed_d, dom, sni_d, served_d))

        # Account for long-tail domains beyond top-5000 cap so category sums remain 100% exact
        tail_tot = max(0, total - sum_dom_tot)
        if tail_tot > 0:
            tail_blk = min(tail_tot, max(0, blocked - sum_dom_blk))
            if tail_blk > 0:
                cat_counts["ads"] = cat_counts.get("ads", 0) + tail_blk
            tail_other = tail_tot - tail_blk
            if tail_other > 0:
                cat_counts["other"] = cat_counts.get("other", 0) + tail_other

        # Compute user-scoped SNI preset & time-series rollups BEFORE building top_allowed/top_sni
        start_s = end_s - window_s
        sni_bkt_conns = [0] * num_buckets
        sni_bkt_up = [0] * num_buckets
        sni_bkt_dn = [0] * num_buckets
        user_preset_win: dict[str, list[int]] = {}
        has_user_dim = False
        has_sni_bkts = False

        if target_uids is not None:
            raw_dim: Any = None
            if win == "1h":
                raw_dim = sni_doc.get("dim_1m") if "dim_1m" in sni_doc else sni_doc.get("dim_1h")
            else:
                raw_dim = sni_doc.get("dim_1h")
            if isinstance(raw_dim, dict):
                has_user_dim = True
                has_sni_bkts = True
                for slot_k, smap in raw_dim.items():
                    try:
                        slot_s = int(slot_k)
                    except (TypeError, ValueError):
                        continue
                    if slot_s < start_s or slot_s > end_s + step_s or not isinstance(smap, dict):
                        continue
                    idx = (slot_s - start_s) // step_s
                    if idx < 0:
                        continue
                    if idx >= num_buckets:
                        idx = num_buckets - 1
                    for dk, vals in smap.items():
                        if not isinstance(dk, str) or "\t" not in dk or not isinstance(vals, (list, tuple)) or len(vals) < 3:
                            continue
                        uid_k, pid_k = dk.split("\t", 1)
                        if uid_k not in target_uids:
                            continue
                        bc, bu, bd = int(vals[0] or 0), int(vals[1] or 0), int(vals[2] or 0)
                        if bc > 0 or bu > 0 or bd > 0:
                            sni_bkt_conns[idx] += bc
                            sni_bkt_up[idx] += bu
                            sni_bkt_dn[idx] += bd
                            up_acc = user_preset_win.get(pid_k)
                            if up_acc is None:
                                user_preset_win[pid_k] = [bc, bu, bd]
                            else:
                                up_acc[0] += bc
                                up_acc[1] += bu
                                up_acc[2] += bd
            else:
                # Fallback when dim_1m/dim_1h absent: scope per-preset totals to target_uids via by_preset_users
                raw_bpu = sni_doc.get("by_preset_users")
                if isinstance(raw_bpu, dict):
                    for pid_k, umap in raw_bpu.items():
                        if not isinstance(pid_k, str) or not isinstance(umap, dict):
                            continue
                        for uid_k in target_uids:
                            urec = umap.get(uid_k)
                            if isinstance(urec, dict):
                                bc, bu, bd = int(urec.get("conns") or 0), int(urec.get("bytes_up") or 0), int(urec.get("bytes_down") or 0)
                                if bc > 0 or bu > 0 or bd > 0:
                                    up_acc = user_preset_win.get(pid_k)
                                    if up_acc is None:
                                        user_preset_win[pid_k] = [bc, bu, bd]
                                    else:
                                        up_acc[0] += bc
                                        up_acc[1] += bu
                                        up_acc[2] += bd

        # Include active SNI-proxied hosts from stats.json on global view only (never leak other users' hosts)
        if target_uids is None:
            for hname, sh_rec in sni_host_map.items():
                if hname not in sni_rows_cand and (sh_rec["conns"] > 0 or sh_rec["bytes_down"] > 0 or sh_rec["bytes_up"] > 0):
                    preset_h = sh_rec["preset"] or _match_sni_preset(hname)
                    sni_rows_cand[hname] = (0, sh_rec, preset_h)

        def _scoped_host_metrics(sh_raw: dict[str, Any] | None, preset_id: str) -> tuple[int, int, int]:
            if not sh_raw:
                return 0, 0, 0
            bd = int(sh_raw.get("bytes_down", 0))
            bu = int(sh_raw.get("bytes_up", 0))
            cn = int(sh_raw.get("conns", 0))
            if target_uids is None:
                return bd, bu, cn
            up_acc = user_preset_win.get(preset_id)
            if up_acc is None:
                return (0, 0, 0) if has_user_dim else (0, 0, 0)
            return min(bd, up_acc[2]), min(bu, up_acc[1]), min(cn, up_acc[0])

        allowed_rows.sort(key=lambda x: (-x[0], x[1]))
        top_allowed: list[dict[str, Any]] = []
        for cnt_a, dom, sni_d, _tot_d in allowed_rows[:12]:
            sh = sni_host_map.get(dom)
            is_sni = bool(sni_d > 0 or (target_uids is None and sh is not None))
            preset_id = ""
            if is_sni:
                preset_id = (sh["preset"] if sh and sh["preset"] else _match_sni_preset(dom))
            h_dn, h_up, _h_cn = _scoped_host_metrics(sh, preset_id) if is_sni else (0, 0, 0)
            top_allowed.append({
                "domain": dom,
                "count": cnt_a,
                "pct": round(cnt_a * 100.0 / total, 1) if total > 0 else 0.0,
                "is_sni": is_sni,
                "preset": preset_id,
                "category": categorize_domain(dom, OUTCOME_SNI_PROXY if is_sni else OUTCOME_UPSTREAM, preset_id),
                "bytes_down": h_dn,
                "bytes_up": h_up,
            })

        sni_sorted = sorted(
            sni_rows_cand.items(),
            key=lambda kv: (
                -kv[1][0],
                -(sum(_scoped_host_metrics(kv[1][1], kv[1][2])[:2])),
                -_scoped_host_metrics(kv[1][1], kv[1][2])[2],
                kv[0],
            ),
        )
        top_sni: list[dict[str, Any]] = []
        for dom, (sni_cnt, sh, preset_id) in sni_sorted[:12]:
            h_dn, h_up, h_cn = _scoped_host_metrics(sh, preset_id)
            top_sni.append({
                "domain": dom,
                "count": sni_cnt,
                "pct": round(sni_cnt * 100.0 / sni_proxy, 1) if (sni_proxy > 0 and sni_cnt > 0) else 0.0,
                "preset": preset_id,
                "bytes_down": h_dn,
                "bytes_up": h_up,
                "conns": h_cn,
            })

        blocked_rows.sort(key=lambda x: (-x[0], x[1]))
        top_blocked: list[dict[str, Any]] = [
            {
                "domain": dom,
                "count": cnt_b,
                "pct": round(cnt_b * 100.0 / blocked, 1) if blocked > 0 else 0.0,
                "category": "ads",
            }
            for cnt_b, dom in blocked_rows[:12]
        ]

        categories: list[dict[str, Any]] = [
            {
                "id": cid,
                "count": cval,
                "pct": round(cval * 100.0 / total, 1) if total > 0 else 0.0,
            }
            for cid, cval in sorted(cat_counts.items(), key=lambda kv: (-kv[1], kv[0]))
            if cval > 0
        ]

        # ── Per-Client Breakdown (omit orphaned deleted personal users on global overview) ─
        known_personal_uids: set[str] | None = None
        if target_uids is None and _stat_file_stamp(self.users_file) is not None:
            now_m = time.monotonic()
            with self._users_lock:
                self._refresh_users_locked(now_m)
                known_personal_uids = set(self._users_by_id.keys())

        visible_cli_items = [
            (uid, crec)
            for uid, crec in cli_agg.items()
            if not (
                known_personal_uids is not None
                and uid not in ("_admin", "_dot", "_sni", "_local")
                and uid not in known_personal_uids
            )
        ]
        clients_out: list[dict[str, Any]] = []
        for uid, crec in sorted(
            visible_cli_items,
            key=lambda kv: (-kv[1][0], -int(sni_client_map.get(kv[0], {}).get("bytes_down", 0)), kv[0]),
        )[:20]:
            sc = sni_client_map.get(uid)
            clients_out.append({
                "user_id": uid,
                "user_name": self._resolve_analytics_user_name(uid, user_map, sni_client_map),
                "count": crec[0],
                "blocked": crec[1],
                "sni_queries": crec[2],
                "pct": round(crec[0] * 100.0 / total, 1) if total > 0 else 0.0,
                "last_ts": int(crec[3] // 1000),
                "bytes_down": int(sc["bytes_down"]) if sc else 0,
                "bytes_up": int(sc["bytes_up"]) if sc else 0,
            })

        # ── SNI Overview Summary & Per-Preset Traffic ────────────────────
        _ensure_sni_catalog_loaded()
        preset_order = tuple(getattr(_SNI_CAT_MOD, "PRESET_ORDER", _SNI_PRESET_DEFAULT_ORDER))
        default_presets = tuple(getattr(_SNI_CAT_MOD, "DEFAULT_PRESETS", ("gemini", "openai", "claude", "dev_ai")))

        raw_active = sni_doc.get("active_presets")
        if isinstance(raw_active, (list, tuple, set)):
            active_presets_set = {str(p) for p in raw_active if isinstance(p, str)}
        else:
            active_presets_set = set(default_presets)

        raw_by_preset = sni_doc.get("by_preset")
        by_preset_dict: dict[str, dict[str, Any]] = {}
        if isinstance(raw_by_preset, dict):
            for k, v in raw_by_preset.items():
                if isinstance(k, str) and isinstance(v, dict):
                    by_preset_dict[k] = v
        elif isinstance(raw_by_preset, list):
            for item in raw_by_preset:
                if isinstance(item, dict) and isinstance(item.get("id"), str):
                    by_preset_dict[item["id"]] = item

        sni_enabled = bool(sni_doc.get("enabled", False))
        sni_running = bool(sni_doc.get("running", False))
        sni_eligible = bool(sni_doc.get("eligible", False))
        by_preset_out: list[dict[str, Any]] = []
        for pid in preset_order:
            if target_uids is not None:
                up_acc = user_preset_win.get(pid)
                by_preset_out.append({
                    "id": pid,
                    "enabled": pid in active_presets_set,
                    "conns": int(up_acc[0]) if up_acc else 0,
                    "bytes_down": int(up_acc[2]) if up_acc else 0,
                    "bytes_up": int(up_acc[1]) if up_acc else 0,
                })
            else:
                pst = by_preset_dict.get(pid) or {}
                by_preset_out.append({
                    "id": pid,
                    "enabled": pid in active_presets_set,
                    "conns": int(pst.get("conns") or 0),
                    "bytes_down": int(pst.get("bytes_down") or 0),
                    "bytes_up": int(pst.get("bytes_up") or 0),
                })

        # Map global SNI proxy bucketed traffic into the active window grid (uses buckets_1h for 7d/30d)
        if target_uids is None:
            raw_sni_bkts: Any = None
            if win in ("7d", "30d"):
                raw_sni_bkts = sni_doc.get("buckets_1h") if "buckets_1h" in sni_doc else sni_doc.get("buckets_30m")
            elif win == "24h":
                raw_sni_bkts = sni_doc.get("buckets_30m") if "buckets_30m" in sni_doc else sni_doc.get("buckets_1h")
            else:
                raw_sni_bkts = sni_doc.get("buckets_1m") if "buckets_1m" in sni_doc else sni_doc.get("buckets_1h")
            # [N1] Presence of a bucket list is authoritative so quiet windows report 0 instead of cumulative all-time totals
            has_sni_bkts = isinstance(raw_sni_bkts, list) and (
                len(raw_sni_bkts) > 0
                or ("buckets_1h" in sni_doc and isinstance(sni_doc.get("buckets_1h"), list))
            )
            if isinstance(raw_sni_bkts, list):
                for b in raw_sni_bkts:
                    if not isinstance(b, dict):
                        continue
                    bts = int(b.get("ts") or 0)
                    if bts < start_s or bts > end_s + step_s:
                        continue
                    idx = (bts - start_s) // step_s
                    if idx < 0:
                        continue
                    if idx >= num_buckets:
                        idx = num_buckets - 1
                    bc = int(b.get("conns") or 0)
                    bu = int(b.get("bytes_up") or 0)
                    bd = int(b.get("bytes_down") or 0)
                    if bc > 0 or bu > 0 or bd > 0:
                        sni_bkt_conns[idx] += bc
                        sni_bkt_up[idx] += bu
                        sni_bkt_dn[idx] += bd

        sni_series_bytes = [sni_bkt_up[i] + sni_bkt_dn[i] for i in range(num_buckets)]
        if target_uids is not None:
            usr_cli_conns = sum(int(sni_client_map.get(u, {}).get("conns", 0)) for u in target_uids)
            usr_cli_up = sum(int(sni_client_map.get(u, {}).get("bytes_up", 0)) for u in target_uids)
            usr_cli_dn = sum(int(sni_client_map.get(u, {}).get("bytes_down", 0)) for u in target_uids)
            win_sni_conns = sum(sni_bkt_conns) if has_sni_bkts else usr_cli_conns
            win_sni_up = sum(sni_bkt_up) if has_sni_bkts else usr_cli_up
            win_sni_dn = sum(sni_bkt_dn) if has_sni_bkts else usr_cli_dn
            raw_act_u = sni_doc.get("active_by_user") if isinstance(sni_doc.get("active_by_user"), dict) else {}
            sni_active_conns_out = sum(int(raw_act_u.get(u) or 0) for u in target_uids) if sni_running else 0
            sni_tot_conns_out = usr_cli_conns or win_sni_conns
            sni_tot_dn_out = usr_cli_dn or win_sni_dn
            sni_tot_up_out = usr_cli_up or win_sni_up
        else:
            win_sni_conns = sum(sni_bkt_conns) if has_sni_bkts else int(sni_doc.get("conns_total") or 0)
            win_sni_up = sum(sni_bkt_up) if has_sni_bkts else int(sni_doc.get("bytes_up") or 0)
            win_sni_dn = sum(sni_bkt_dn) if has_sni_bkts else int(sni_doc.get("bytes_down") or 0)
            sni_active_conns_out = int(sni_doc.get("active_conns") or 0) if sni_running else 0
            sni_tot_conns_out = int(sni_doc.get("conns_total") or 0)
            sni_tot_dn_out = int(sni_doc.get("bytes_down") or 0)
            sni_tot_up_out = int(sni_doc.get("bytes_up") or 0)

        return {
            "window": win,
            "window_s": window_s,
            "user": user_echo,
            "series": {
                "step": step_s,
                "end": end_s,
                "total": bkt_total,
                "cached": bkt_cached,
                "sni": bkt_sni,
                "blocked": bkt_blocked,
                "sni_bytes": sni_series_bytes,
                "sni_conns": sni_bkt_conns,
                "peak": max(bkt_total) if bkt_total else 0,
            },
            "summary": {
                "total": total,
                "upstream": upstream,
                "cached": cached,
                "sni_proxy": sni_proxy,
                "blocked": blocked,
                "paused": paused,
                "errors": errors,
                "cache_hit_pct": cache_hit_pct,
                "blocked_pct": blocked_pct,
                "sni_pct": sni_pct,
                "avg_latency_ms": avg_latency_ms,
                "p50_latency_ms": p50_latency_ms,
                "qpm_now": qpm_now,
                "active_clients": len(visible_cli_items),
            },
            "destinations": {
                "top_allowed": top_allowed,
                "top_sni": top_sni,
                "top_blocked": top_blocked,
                "categories": categories,
            },
            "clients": clients_out,
            "sni": {
                "enabled": sni_enabled,
                "running": sni_running,
                "eligible": sni_eligible,
                "active_conns": sni_active_conns_out,
                "conns_total": sni_tot_conns_out,
                "bytes_down": sni_tot_dn_out,
                "bytes_up": sni_tot_up_out,
                "window_conns": win_sni_conns,
                "window_bytes_down": win_sni_dn,
                "window_bytes_up": win_sni_up,
                "by_preset": by_preset_out,
            },
        }

    # ── Per-User & Per-Device Telemetry (1h/24h/7d/30d, 0.5s micro-cache) ─
    def user_telemetry(self, now_ms: int | None = None) -> dict[str, dict[str, Any]]:
        """Return per-user 1h/24h/7d/30d DNS query telemetry (excluding OUTCOME_PAUSED from active counts) & devices."""
        use_cache = now_ms is None
        cur_seq = self.bus.seq
        cur_wgen = self._write_gen
        cur_cgen = self._clear_gen
        if use_cache:
            mono_now = time.monotonic()
            with self._telem_lock:
                hit = self._telem_cache
                if (
                    hit is not None
                    and hit[1] == cur_seq
                    and hit[2] == cur_wgen
                    and hit[3] == cur_cgen
                    and (mono_now - hit[0]) < USER_TELEMETRY_CACHE_TTL_S
                ):
                    return _copy_user_telemetry_result(hit[4])

        ref_ms = int(now_ms) if now_ms is not None else int(time.time() * 1000)
        c1h = ref_ms - 3600_000
        c24h = ref_ms - 86400_000
        c7d = ref_ms - 604800_000
        c30d = ref_ms - 2592000_000

        user_acc: dict[str, dict[str, Any]] = {}

        def _ensure_u(uid: str) -> dict[str, Any]:
            rec = user_acc.get(uid)
            if rec is None:
                rec = {
                    "windows": {
                        "1h": {"queries": 0, "blocked": 0, "sni_queries": 0, "paused": 0},
                        "24h": {"queries": 0, "blocked": 0, "sni_queries": 0, "paused": 0},
                        "7d": {"queries": 0, "blocked": 0, "sni_queries": 0, "paused": 0},
                        "30d": {"queries": 0, "blocked": 0, "sni_queries": 0, "paused": 0},
                    },
                    "last_seen_ms": 0,
                    "last_id": 0,
                    "last_domain": "",
                    "last_ip": "",
                    "last_proto": "",
                    "last_outcome": "",
                    "last_active_seen_ms": 0,
                    "last_active_id": 0,
                    "last_active_domain": "",
                    "paused_seen_ms": 0,
                    "devices": {},
                }
                user_acc[uid] = rec
            return rec

        def _merge_device(
            u_rec: dict[str, Any],
            ip_s: str,
            proto_s: str,
            q24: int,
            last_ts: int,
            last_id: int,
            last_dom: str,
        ) -> None:
            pref = _sni_client_prefix(ip_s)
            dev_key = pref if pref else f"ip:{ip_s}:{proto_s}"
            d_map = u_rec["devices"]
            d_rec = d_map.get(dev_key)
            if d_rec is None:
                d_map[dev_key] = {
                    "ip": ip_s,
                    "prefix": pref,
                    "proto": proto_s,
                    "queries_24h": q24,
                    "last_seen_ms": last_ts,
                    "last_id": last_id,
                    "last_domain": last_dom,
                }
            else:
                d_rec["queries_24h"] += q24
                if (last_ts, last_id) >= (d_rec["last_seen_ms"], d_rec["last_id"]):
                    d_rec["ip"] = ip_s
                    d_rec["proto"] = proto_s
                    d_rec["last_seen_ms"] = last_ts
                    d_rec["last_id"] = last_id
                    if last_dom:
                        d_rec["last_domain"] = last_dom

        def _ingest_events(events: list[dict[str, Any]], min_ev_id: int = 0) -> None:
            for ev in events:
                eid = int(ev.get("id") or 0)
                if min_ev_id > 0 and eid <= min_ev_id:
                    continue
                ts = int(ev.get("ts_ms") or 0)
                if ts < c30d:
                    continue
                uid = str(ev.get("user_id") or "_admin")
                ip_s = str(ev.get("ip") or "")
                proto_s = str(ev.get("proto") or "DoH")
                dom = str(ev.get("domain") or "")
                oc = int(ev.get("outcome_code", OUTCOME_UPSTREAM))
                oc_name = str(ev.get("outcome") or OUTCOME_NAMES.get(oc, "upstream"))
                is_paused = 1 if oc == OUTCOME_PAUSED else 0
                is_active = 0 if is_paused else 1
                is_blk = 1 if oc in (OUTCOME_BLOCKED_LIST, OUTCOME_BLOCKED_CUSTOM) else 0
                is_sni = 1 if oc == OUTCOME_SNI_PROXY else 0

                u_rec = _ensure_u(uid)
                wins = u_rec["windows"]
                wins["30d"]["queries"] += is_active
                wins["30d"]["blocked"] += is_blk
                wins["30d"]["sni_queries"] += is_sni
                wins["30d"]["paused"] += is_paused
                if ts >= c7d:
                    wins["7d"]["queries"] += is_active
                    wins["7d"]["blocked"] += is_blk
                    wins["7d"]["sni_queries"] += is_sni
                    wins["7d"]["paused"] += is_paused
                q24 = 0
                if ts >= c24h:
                    q24 = is_active
                    wins["24h"]["queries"] += is_active
                    wins["24h"]["blocked"] += is_blk
                    wins["24h"]["sni_queries"] += is_sni
                    wins["24h"]["paused"] += is_paused
                if ts >= c1h:
                    wins["1h"]["queries"] += is_active
                    wins["1h"]["blocked"] += is_blk
                    wins["1h"]["sni_queries"] += is_sni
                    wins["1h"]["paused"] += is_paused

                if (ts, eid) >= (u_rec["last_seen_ms"], u_rec["last_id"]):
                    u_rec["last_seen_ms"] = ts
                    u_rec["last_id"] = eid
                    u_rec["last_domain"] = dom
                    u_rec["last_ip"] = ip_s
                    u_rec["last_proto"] = proto_s
                    u_rec["last_outcome"] = oc_name
                if is_paused:
                    if ts > u_rec["paused_seen_ms"]:
                        u_rec["paused_seen_ms"] = ts
                else:
                    if (ts, eid) >= (u_rec["last_active_seen_ms"], u_rec["last_active_id"]):
                        u_rec["last_active_seen_ms"] = ts
                        u_rec["last_active_id"] = eid
                        u_rec["last_active_domain"] = dom

                _merge_device(u_rec, ip_s, proto_s, q24, ts, eid, dom)

        if not self._persistence_enabled():
            _ingest_events(self.bus.snapshot(), min_ev_id=0)
        else:
            with self._pending_lock:
                unflushed = list(self._unflushed_events)
            conn = self._get_reader_conn()
            if conn is None:
                _ingest_events(self.bus.snapshot(), min_ev_id=0)
            else:
                sql_max_id = 0
                rows: list[tuple[Any, ...]] = []
                latest_by_id: dict[int, tuple[str, str, int]] = {}
                # [N2] Pin one consistent MVCC WAL read snapshot across all multi-query reads
                with _wal_read_snapshot(conn):
                    try:
                        row_hi = conn.execute("SELECT id FROM queries ORDER BY id DESC LIMIT 1").fetchone()
                        if row_hi:
                            sql_max_id = int(row_hi[0] or 0)
                        min_id = self._resolve_min_id(conn, c30d) if sql_max_id > 0 else -1
                    except sqlite3.Error:
                        min_id = -1

                    if min_id != -1:
                        rows: list[tuple[Any, ...]] = []
                        telem_fast = False
                        if (sql_max_id - min_id + 1) >= COVERING_FASTPATH_MIN_ROWS:
                            # Covering-index fast path for 300k+ row DBs (~35 ms cold vs ~108 ms full scan)
                            def _seek_id(cutoff_ms: int) -> int:
                                r_s = conn.execute(
                                    "SELECT id FROM queries INDEXED BY idx_q_ts "
                                    "WHERE ts_ms >= ? ORDER BY ts_ms ASC LIMIT 1",
                                    (cutoff_ms,),
                                ).fetchone()
                                return int(r_s[0]) if r_s else sql_max_id + 1

                            id_7d = _seek_id(c7d)
                            id_24h = _seek_id(c24h)
                            id_1h = _seek_id(c1h)
                            if min_id <= id_7d <= id_24h <= id_1h:
                                ooo = conn.execute(
                                    "SELECT 1 FROM queries INDEXED BY idx_q_ts "
                                    "WHERE ts_ms < ? AND id >= ? LIMIT 1",
                                    (c30d, min_id),
                                ).fetchone()
                                if ooo is None:
                                    telem_fast = True
                                    # Single-pass conditional aggregation over covering idx_q_client
                                    # (replaces 4 separate per-window GROUP BY scans with 1 pass).
                                    tot_by_cid: dict[int, tuple[int, int, int, int, int]] = {}
                                    for cid_r, c30_r, mid_r, c7_r, c24_r, c1_r in conn.execute(
                                        "SELECT client_id, COUNT(*), MAX(id), "
                                        "       COUNT(*) FILTER (WHERE id >= ?), "
                                        "       COUNT(*) FILTER (WHERE id >= ?), "
                                        "       COUNT(*) FILTER (WHERE id >= ?) "
                                        "FROM queries INDEXED BY idx_q_client "
                                        "WHERE id >= ? GROUP BY client_id",
                                        (id_7d, id_24h, id_1h, min_id),
                                    ).fetchall():
                                        tot_by_cid[int(cid_r)] = (
                                            int(c30_r or 0),
                                            int(mid_r or 0),
                                            int(c7_r or 0),
                                            int(c24_r or 0),
                                            int(c1_r or 0),
                                        )

                                    # Single-pass SQL-side conditional aggregation over idx_q_outcome
                                    # for blocked/sni/paused splits across all 4 windows.
                                    # spec_c[cid] = [b1,s1,p1, b24,s24,p24, b7,s7,p7, b30,s30,p30, last_psd_ts]
                                    spec_c: dict[int, list[int]] = {}
                                    for cid_r, oc_r, n30, n7, n24, n1, psd_ts in conn.execute(
                                        "SELECT client_id, outcome, "
                                        "       COUNT(*), "
                                        "       COUNT(*) FILTER (WHERE ts_ms >= ?), "
                                        "       COUNT(*) FILTER (WHERE ts_ms >= ?), "
                                        "       COUNT(*) FILTER (WHERE ts_ms >= ?), "
                                        "       MAX(ts_ms) FILTER (WHERE outcome = 5) "
                                        "FROM queries INDEXED BY idx_q_outcome "
                                        "WHERE outcome IN (2, 3, 5, 7) AND id >= ? "
                                        "GROUP BY client_id, outcome",
                                        (c7d, c24h, c1h, min_id),
                                    ).fetchall():
                                        cid_i = int(cid_r)
                                        sr = spec_c.get(cid_i)
                                        if sr is None:
                                            sr = [0] * 13
                                            spec_c[cid_i] = sr
                                        off_oc = 0 if oc_r in (2, 3) else (1 if oc_r == 7 else 2)
                                        sr[9 + off_oc] += int(n30 or 0)
                                        sr[6 + off_oc] += int(n7 or 0)
                                        sr[3 + off_oc] += int(n24 or 0)
                                        sr[off_oc] += int(n1 or 0)
                                        if oc_r == OUTCOME_PAUSED and psd_ts and int(psd_ts) > sr[12]:
                                            sr[12] = int(psd_ts)

                                    # Hydrate q_clients metadata and latest/last-active query IDs in 1 batch
                                    all_cids = list(tot_by_cid.keys())
                                    cli_meta: dict[int, tuple[str, str, str]] = {}
                                    for off in range(0, len(all_cids), 900):
                                        ch_c = all_cids[off : off + 900]
                                        ph_c = ",".join("?" for _ in ch_c)
                                        for ck, uk, ipk, prk in conn.execute(
                                            f"SELECT id, user_id, ip, proto FROM q_clients WHERE id IN ({ph_c})",
                                            ch_c,
                                        ).fetchall():
                                            cli_meta[int(ck)] = (str(uk or "_admin"), str(ipk or ""), str(prk or "DoH"))

                                    mid_set = sorted({v[1] for v in tot_by_cid.values() if v[1] > 0})
                                    q_peek: dict[int, tuple[int, int]] = {}
                                    for off in range(0, len(mid_set), 500):
                                        ch_q = mid_set[off : off + 500]
                                        ph_q = ",".join("?" for _ in ch_q)
                                        for qk, dname_r, ock, tsk in conn.execute(
                                            "SELECT q.id, d.name, q.outcome, q.ts_ms "
                                            "FROM queries q JOIN q_domains d ON d.id = q.domain_id "
                                            f"WHERE q.id IN ({ph_q})",
                                            ch_q,
                                        ).fetchall():
                                            qk_i = int(qk)
                                            ock_i = int(ock or 0)
                                            tsk_i = int(tsk or 0)
                                            q_peek[qk_i] = (tsk_i, ock_i)
                                            latest_by_id[qk_i] = (
                                                str(dname_r or ""),
                                                OUTCOME_NAMES.get(ock_i, "upstream"),
                                                tsk_i,
                                            )

                                    for cid_i, (cnt30, mid_i, cnt7, cnt24, cnt1) in tot_by_cid.items():
                                        uid_s, ip_s, proto_s = cli_meta.get(cid_i, ("_admin", "", "DoH"))
                                        sr = spec_c.get(cid_i) or [0] * 13
                                        b1, s1, p1 = sr[0], sr[1], sr[2]
                                        b24, s24, p24 = sr[3], sr[4], sr[5]
                                        b7, s7, p7 = sr[6], sr[7], sr[8]
                                        b30, s30, p30 = sr[9], sr[10], sr[11]
                                        psd_lts = sr[12]
                                        q1 = max(0, cnt1 - p1)
                                        q24 = max(0, cnt24 - p24)
                                        q7 = max(0, cnt7 - p7)
                                        q30 = max(0, cnt30 - p30)
                                        lts, loc_code = q_peek.get(mid_i, (0, 0))
                                        if loc_code != OUTCOME_PAUSED:
                                            act_mid, act_lts = mid_i, lts
                                        elif q30 > 0:
                                            r_act = conn.execute(
                                                "SELECT id, ts_ms FROM queries INDEXED BY idx_q_client "
                                                "WHERE client_id = ? AND id >= ? AND outcome != 5 "
                                                "ORDER BY id DESC LIMIT 1",
                                                (cid_i, min_id),
                                            ).fetchone()
                                            act_mid = int(r_act[0] or 0) if r_act else 0
                                            act_lts = int(r_act[1] or 0) if r_act else 0
                                        else:
                                            act_mid, act_lts = 0, 0
                                        rows.append((
                                            uid_s, ip_s, proto_s,
                                            q1, b1, s1, p1,
                                            q24, b24, s24, p24,
                                            q7, b7, s7, p7,
                                            q30, b30, s30, p30,
                                            mid_i, lts,
                                            act_mid, act_lts, psd_lts,
                                        ))

                        if not telem_fast:
                            rows = conn.execute(
                                "SELECT c.user_id, c.ip, c.proto, "
                                "       t.q1h, t.b1h, t.s1h, t.p1h, "
                                "       t.q24h, t.b24h, t.s24h, t.p24h, "
                                "       t.q7d, t.b7d, t.s7d, t.p7d, "
                                "       t.q30d, t.b30d, t.s30d, t.p30d, "
                                "       t.max_id, t.last_ts_ms, "
                                "       t.max_act_id, t.last_act_ts_ms, t.last_psd_ts_ms "
                                "FROM ("
                                "  SELECT client_id, "
                                "         SUM(CASE WHEN ts_ms >= ? AND outcome != 5 THEN 1 ELSE 0 END) AS q1h, "
                                "         SUM(CASE WHEN ts_ms >= ? AND outcome IN (2, 3) THEN 1 ELSE 0 END) AS b1h, "
                                "         SUM(CASE WHEN ts_ms >= ? AND outcome = 7 THEN 1 ELSE 0 END) AS s1h, "
                                "         SUM(CASE WHEN ts_ms >= ? AND outcome = 5 THEN 1 ELSE 0 END) AS p1h, "
                                "         SUM(CASE WHEN ts_ms >= ? AND outcome != 5 THEN 1 ELSE 0 END) AS q24h, "
                                "         SUM(CASE WHEN ts_ms >= ? AND outcome IN (2, 3) THEN 1 ELSE 0 END) AS b24h, "
                                "         SUM(CASE WHEN ts_ms >= ? AND outcome = 7 THEN 1 ELSE 0 END) AS s24h, "
                                "         SUM(CASE WHEN ts_ms >= ? AND outcome = 5 THEN 1 ELSE 0 END) AS p24h, "
                                "         SUM(CASE WHEN ts_ms >= ? AND outcome != 5 THEN 1 ELSE 0 END) AS q7d, "
                                "         SUM(CASE WHEN ts_ms >= ? AND outcome IN (2, 3) THEN 1 ELSE 0 END) AS b7d, "
                                "         SUM(CASE WHEN ts_ms >= ? AND outcome = 7 THEN 1 ELSE 0 END) AS s7d, "
                                "         SUM(CASE WHEN ts_ms >= ? AND outcome = 5 THEN 1 ELSE 0 END) AS p7d, "
                                "         SUM(CASE WHEN outcome != 5 THEN 1 ELSE 0 END) AS q30d, "
                                "         SUM(CASE WHEN outcome IN (2, 3) THEN 1 ELSE 0 END) AS b30d, "
                                "         SUM(CASE WHEN outcome = 7 THEN 1 ELSE 0 END) AS s30d, "
                                "         SUM(CASE WHEN outcome = 5 THEN 1 ELSE 0 END) AS p30d, "
                                "         MAX(id) AS max_id, "
                                "         MAX(ts_ms) AS last_ts_ms, "
                                "         MAX(CASE WHEN outcome != 5 THEN id ELSE 0 END) AS max_act_id, "
                                "         MAX(CASE WHEN outcome != 5 THEN ts_ms ELSE 0 END) AS last_act_ts_ms, "
                                "         MAX(CASE WHEN outcome = 5 THEN ts_ms ELSE 0 END) AS last_psd_ts_ms "
                                "  FROM queries "
                                "  WHERE id >= ? AND ts_ms >= ? "
                                "  GROUP BY +client_id"
                                ") t "
                                "JOIN q_clients c ON c.id = t.client_id",
                                (c1h, c1h, c1h, c1h, c24h, c24h, c24h, c24h, c7d, c7d, c7d, c7d, min_id, c30d),
                            ).fetchall()

                        # Batch PK lookup for any latest/last-active IDs not yet hydrated
                        lookup_ids_set: set[int] = set()
                        for r in rows:
                            if r[19] and int(r[19]) not in latest_by_id:
                                lookup_ids_set.add(int(r[19]))
                            if r[21] and int(r[21]) not in latest_by_id:
                                lookup_ids_set.add(int(r[21]))
                        max_ids = sorted(lookup_ids_set)
                        for off in range(0, len(max_ids), 500):
                            chunk = max_ids[off : off + 500]
                            ph = ",".join("?" for _ in chunk)
                            for qid_r, dname_r, oc_r, ts_r in conn.execute(
                                "SELECT q.id, d.name, q.outcome, q.ts_ms "
                                "FROM queries q JOIN q_domains d ON d.id = q.domain_id "
                                f"WHERE q.id IN ({ph})",
                                chunk,
                            ).fetchall():
                                latest_by_id[int(qid_r)] = (
                                    str(dname_r or ""),
                                    OUTCOME_NAMES.get(int(oc_r or 0), "upstream"),
                                    int(ts_r or 0),
                                )

                if rows:
                    for r in rows:
                        uid = str(r[0] or "_admin")
                        ip_s = str(r[1] or "")
                        proto_s = str(r[2] or "DoH")
                        q1, b1, s1, p1 = int(r[3] or 0), int(r[4] or 0), int(r[5] or 0), int(r[6] or 0)
                        q24, b24, s24, p24 = int(r[7] or 0), int(r[8] or 0), int(r[9] or 0), int(r[10] or 0)
                        q7, b7, s7, p7 = int(r[11] or 0), int(r[12] or 0), int(r[13] or 0), int(r[14] or 0)
                        q30, b30, s30, p30 = int(r[15] or 0), int(r[16] or 0), int(r[17] or 0), int(r[18] or 0)
                        mid = int(r[19] or 0)
                        lts = int(r[20] or 0)
                        act_mid = int(r[21] or 0)
                        act_lts = int(r[22] or 0)
                        psd_lts = int(r[23] or 0)
                        ldom, loc, _ = latest_by_id.get(mid, ("", "upstream", lts))
                        act_dom = latest_by_id.get(act_mid, ("", "", 0))[0] if act_mid > 0 else ""

                        u_rec = _ensure_u(uid)
                        wins = u_rec["windows"]
                        wins["1h"]["queries"] += q1
                        wins["1h"]["blocked"] += b1
                        wins["1h"]["sni_queries"] += s1
                        wins["1h"]["paused"] += p1
                        wins["24h"]["queries"] += q24
                        wins["24h"]["blocked"] += b24
                        wins["24h"]["sni_queries"] += s24
                        wins["24h"]["paused"] += p24
                        wins["7d"]["queries"] += q7
                        wins["7d"]["blocked"] += b7
                        wins["7d"]["sni_queries"] += s7
                        wins["7d"]["paused"] += p7
                        wins["30d"]["queries"] += q30
                        wins["30d"]["blocked"] += b30
                        wins["30d"]["sni_queries"] += s30
                        wins["30d"]["paused"] += p30

                        if (lts, mid) >= (u_rec["last_seen_ms"], u_rec["last_id"]):
                            u_rec["last_seen_ms"] = lts
                            u_rec["last_id"] = mid
                            u_rec["last_domain"] = ldom
                            u_rec["last_ip"] = ip_s
                            u_rec["last_proto"] = proto_s
                            u_rec["last_outcome"] = loc
                        if act_mid > 0 and (act_lts, act_mid) >= (u_rec["last_active_seen_ms"], u_rec["last_active_id"]):
                            u_rec["last_active_seen_ms"] = act_lts
                            u_rec["last_active_id"] = act_mid
                            u_rec["last_active_domain"] = act_dom
                        if psd_lts > u_rec["paused_seen_ms"]:
                            u_rec["paused_seen_ms"] = psd_lts

                        _merge_device(u_rec, ip_s, proto_s, q24, lts, mid, ldom)

                if unflushed:
                    _ingest_events(unflushed, min_ev_id=sql_max_id)

        result: dict[str, dict[str, Any]] = {}
        for uid, u_rec in user_acc.items():
            devs_sorted = sorted(
                u_rec["devices"].values(),
                key=lambda d: (-int(d["last_seen_ms"]), -int(d["queries_24h"]), d["ip"]),
            )[:32]
            result[uid] = {
                "windows": u_rec["windows"],
                "last_seen_ms": int(u_rec["last_seen_ms"]),
                "last_domain": str(u_rec["last_domain"]),
                "last_ip": str(u_rec["last_ip"]),
                "last_proto": str(u_rec["last_proto"]),
                "last_outcome": str(u_rec["last_outcome"]),
                "last_active_seen_ms": int(u_rec["last_active_seen_ms"]),
                "last_active_domain": str(u_rec["last_active_domain"]),
                "paused_seen_ms": int(u_rec["paused_seen_ms"]),
                "devices": [
                    {
                        "ip": str(d["ip"]),
                        "prefix": str(d["prefix"]),
                        "proto": str(d["proto"]),
                        "queries_24h": int(d["queries_24h"]),
                        "last_seen_ms": int(d["last_seen_ms"]),
                        "last_domain": str(d["last_domain"]),
                    }
                    for d in devs_sorted
                ],
            }

        if use_cache:
            with self._telem_lock:
                if self.bus.seq == cur_seq and self._write_gen == cur_wgen and self._clear_gen == cur_cgen:
                    self._telem_cache = (time.monotonic(), cur_seq, cur_wgen, cur_cgen, result)
            return _copy_user_telemetry_result(result)
        return result
