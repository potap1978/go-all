#!/usr/bin/env python3
"""goDNS Pro — Compact SQLite WAL Query History & Live SSE Event Bus.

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
import grp
import ipaddress
import json
import os
import queue
import socket
import sqlite3
import stat
import threading
import time
from pathlib import Path
from typing import Any

# ── Outcome enum (integer stored in SQLite queries.outcome) ──────────────
OUTCOME_UPSTREAM = 0
OUTCOME_CACHE = 1
OUTCOME_BLOCKED_LIST = 2
OUTCOME_BLOCKED_CUSTOM = 3
OUTCOME_ALLOWED_RULE = 4
OUTCOME_PAUSED = 5
OUTCOME_ERROR = 6

OUTCOME_NAMES: dict[int, str] = {
    OUTCOME_UPSTREAM: "upstream",
    OUTCOME_CACHE: "cache",
    OUTCOME_BLOCKED_LIST: "blocked_list",
    OUTCOME_BLOCKED_CUSTOM: "blocked_custom",
    OUTCOME_ALLOWED_RULE: "allowed_rule",
    OUTCOME_PAUSED: "paused",
    OUTCOME_ERROR: "error",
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
DEFAULT_PRUNE_CHUNK_ROWS = 50000
MIN_SAFETY_RESERVE_BYTES = 1024 * 1024 * 1024  # 1 GiB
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


class QueryDB:
    """Compact SQLite WAL query log collector, storage manager, and query engine."""

    def __init__(
        self,
        *,
        db_path: str | Path | None = None,
        sock_path: str | Path | None = None,
        users_file: str | Path | None = None,
        max_mb: int | None = None,
        live_enabled: bool = True,
        safety_reserve_bytes: int | None = None,
        max_bytes_override: int | None = None,
        flush_interval_s: float = DEFAULT_FLUSH_INTERVAL_S,
        flush_batch_size: int = DEFAULT_FLUSH_BATCH_SIZE,
        prune_chunk_rows: int = DEFAULT_PRUNE_CHUNK_ROWS,
        ring_size: int = DEFAULT_RING_SIZE,
    ) -> None:
        self.db_path = Path(db_path) if db_path is not None else _default_db_path()
        self.sock_path = Path(sock_path) if sock_path is not None else _default_sock_path()
        self.users_file = Path(users_file) if users_file is not None else _default_users_path()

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

        # Seed seq / row counts if DB already exists on disk (never creates socket)
        if self._max_mb > 0 or self.db_path.is_file():
            self._init_db_if_needed()

    # ── Users.json mtime-cached lookup ───────────────────────────────────
    def invalidate_users_cache(self) -> None:
        with self._users_lock:
            self._users_checked_at = 0.0
            self._users_stamp = None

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
        self._users_by_id = by_id
        self._users_by_alias = by_alias
        self._users_stamp = stamp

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

    def _normalize_user_filter(self, raw_user: str) -> str:
        s = (raw_user or "").strip()
        if not s:
            return ""
        now = time.monotonic()
        with self._users_lock:
            if (now - self._users_checked_at) >= 1.0:
                self._refresh_users_locked(now)
            mapped = self._users_by_alias.get(s.lower())
        if mapped:
            return mapped
        sl = s.lower()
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
        conn.execute("PRAGMA cache_size=-16384")
        conn.execute("PRAGMA mmap_size=134217728")
        conn.execute("PRAGMA busy_timeout=3000")
        conn.execute("PRAGMA wal_autocheckpoint=200")
        conn.execute("PRAGMA journal_size_limit=262144")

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
                conn.execute("PRAGMA busy_timeout=3000")
                conn.execute("PRAGMA temp_store=MEMORY")
                conn.execute("PRAGMA cache_size=-8192")
                conn.execute("PRAGMA mmap_size=134217728")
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

    def _collector_loop(self) -> None:
        while not self._stop_event.is_set():
            sock = self._sock
            if sock is None:
                break
            try:
                raw = sock.recv(4096)
            except socket.timeout:
                continue
            except OSError:
                if self._stop_event.is_set():
                    break
                time.sleep(0.05)
                continue
            if not raw:
                continue
            # Support single or newline-delimited datagrams defensively
            if b"\n" in raw:
                for chunk in raw.splitlines():
                    if chunk:
                        self.ingest_datagram(chunk)
            else:
                self.ingest_datagram(raw)

    # ── Ingestion ────────────────────────────────────────────────────────
    def ingest_datagram(self, raw: bytes | str, ts_ms: int | None = None) -> dict[str, Any] | None:
        """Parse one v1 TSV datagram, push to live QueryBus, and enqueue for SQLite."""
        if not self._live_enabled:
            return None
        parsed = parse_datagram(raw)
        if parsed is None:
            return None
        now_ms = int(ts_ms) if ts_ms is not None else int(time.time() * 1000)
        uname, uslug = self._resolve_user(parsed["user_id"])
        oc = parsed["outcome"]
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

    def _prune_if_needed_locked(self, force: bool = False) -> bool:
        """Non-blocking incremental ring pruning when total DB+WAL >= 95% of effective cap."""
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

        # Refresh exact row count before pruning loop
        cnt_row = conn.execute("SELECT COUNT(*) FROM queries").fetchone()
        self._rows_count = int(cnt_row[0] or 0) if cnt_row else 0

        for _ in range(12):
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
                chunk = min(self._prune_chunk_rows, max(500, self._rows_count // 10))
            else:
                chunk = max(1, self._rows_count // 2)

            if eff_cap == 0:
                chunk = min(self._rows_count, self._prune_chunk_rows)

            conn.execute("BEGIN IMMEDIATE")
            try:
                cur = conn.execute(
                    "DELETE FROM queries WHERE id IN (SELECT id FROM queries ORDER BY id ASC LIMIT ?)",
                    (chunk,),
                )
                deleted = max(0, int(cur.rowcount or 0))
                conn.execute("COMMIT")
            except Exception:
                try:
                    conn.execute("ROLLBACK")
                except Exception:
                    pass
                break

            if deleted <= 0:
                break
            self._rows_count = max(0, self._rows_count - deleted)
            pruned_any = True

            # Reclaim freed pages incrementally without blocking readers
            try:
                conn.execute("PRAGMA incremental_vacuum(8192)").fetchall()
                conn.execute("PRAGMA wal_checkpoint(PASSIVE)").fetchall()
            except sqlite3.Error:
                pass

        if pruned_any:
            # Prune orphaned q_domains when empty or heavily bloated by random NXDOMAINs
            if self._rows_count == 0 or self._unique_domains > max(65536, self._rows_count * 2):
                try:
                    conn.execute("BEGIN IMMEDIATE")
                    conn.execute(
                        "DELETE FROM q_domains WHERE NOT EXISTS "
                        "(SELECT 1 FROM queries WHERE domain_id = q_domains.id)"
                    )
                    conn.execute("COMMIT")
                    self._dom_cache.clear()
                    dom_cnt_row = conn.execute("SELECT COUNT(*) FROM q_domains").fetchone()
                    self._unique_domains = int(dom_cnt_row[0] or 0) if dom_cnt_row else 0
                except sqlite3.Error:
                    try:
                        conn.execute("ROLLBACK")
                    except Exception:
                        pass
            try:
                conn.execute("PRAGMA incremental_vacuum(8192)").fetchall()
                conn.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchall()
                rem_fl = int((conn.execute("PRAGMA freelist_count").fetchone() or (0,))[0] or 0)
                if rem_fl > 0:
                    with self._pending_lock:
                        self._prune_requested = True
            except sqlite3.Error:
                pass
            self._chmod_db_files()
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
            self._drop_disk_db()
            return

        self._init_db_if_needed()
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

    # ── Parameterized Read & Analytics Queries ───────────────────────────
    def _matches_event_py(
        self,
        ev: dict[str, Any],
        *,
        user_norm: str,
        ip_norm: str,
        q_norm: str,
        outcomes: tuple[int, ...] | None,
        qtype_num: int | None,
        since_ms: int,
        before_id: int,
    ) -> bool:
        if before_id > 0 and int(ev["id"]) >= before_id:
            return False
        if since_ms > 0 and int(ev["ts_ms"]) < since_ms:
            return False
        if user_norm and ev.get("user_id") != user_norm:
            return False
        if ip_norm:
            ev_ip = str(ev.get("ip") or "")
            if ip_norm != ev_ip and ip_norm not in ev_ip:
                return False
        if outcomes is not None and int(ev.get("outcome_code", -1)) not in outcomes:
            return False
        if qtype_num is not None and int(ev.get("qtype_num", -1)) != qtype_num:
            return False
        if q_norm:
            dom = str(ev.get("domain") or "").lower()
            ev_ip = str(ev.get("ip") or "").lower()
            if q_norm.startswith("*."):
                base = q_norm[2:].rstrip(".")
                if not (dom == base or dom.endswith("." + base)):
                    return False
            elif q_norm.startswith("="):
                if dom != q_norm[1:].rstrip("."):
                    return False
            else:
                if q_norm not in dom and q_norm not in ev_ip:
                    return False
        return True

    def _resolve_min_id(self, conn: sqlite3.Connection, since_ms: int) -> int:
        """Resolve since_ms to monotonic PK lower bound via O(log N) idx_q_ts lookup (-1 if none)."""
        if since_ms <= 0:
            return 0
        row = conn.execute(
            "SELECT id FROM queries WHERE ts_ms >= ? ORDER BY ts_ms ASC LIMIT 1",
            (since_ms,),
        ).fetchone()
        return int(row[0]) if row else -1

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
    ) -> tuple[str, list[Any], list[str], list[Any]]:
        """Build 100% parameterized top-N IDs SQL avoiding temp B-tree sorts on IN filters.

        Returns (ids_sql, ids_params, count_where_parts, count_params).
        """
        base_where: list[str] = []
        base_params: list[Any] = []
        if min_id > 0:
            base_where.append("q.id >= ?")
            base_params.append(min_id)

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

        def _append_q_pred(parts: list[str], prms: list[Any]) -> None:
            or_clauses: list[str] = []
            if q_dids:
                if len(q_dids) == 1:
                    or_clauses.append("q.domain_id = ?")
                    prms.append(q_dids[0])
                elif len(q_dids) <= 400:
                    ph = ",".join("?" for _ in q_dids)
                    or_clauses.append(f"q.domain_id IN ({ph})")
                    prms.extend(q_dids)
                else:
                    or_clauses.append(f"q.domain_id IN ({q_d_sql})")
                    prms.extend(q_d_params)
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
        if q_dids or q_cids:
            _append_q_pred(count_where, count_params)
        if outcomes is not None:
            _append_outcomes(count_where, count_params, outcomes)
        if qtype_num is not None:
            count_where.append("q.qtype = ?")
            count_params.append(qtype_num)

        # Check if a single small multi-value indexed column can use UNION ALL per-value top-N
        has_q_or = bool(q_dids and q_cids)
        union_col = ""
        union_vals: list[int] = []
        extra_where = list(base_where)
        extra_params = list(base_params)
        if before_id > 0:
            extra_where.append("q.id < ?")
            extra_params.append(before_id)
        if qtype_num is not None:
            extra_where.append("q.qtype = ?")
            extra_params.append(qtype_num)

        if not has_q_or:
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
                if q_dids or q_cids:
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
                if q_dids:
                    _append_q_pred(extra_where, extra_params)
                if outcomes is not None:
                    _append_outcomes(extra_where, extra_params, outcomes)
            elif (
                q_dids
                and 2 <= len(q_dids) <= 16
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
            for val in union_vals:
                branches.append(
                    f"SELECT id FROM ("
                    f"SELECT q.id AS id FROM queries q WHERE q.{union_col} = ?{extra_sql} "
                    f"ORDER BY q.id DESC LIMIT ?"
                    f")"
                )
                u_params.append(val)
                u_params.extend(extra_params)
                u_params.append(fetch_limit)
            ids_sql = "SELECT id FROM (" + " UNION ALL ".join(branches) + ") ORDER BY id DESC LIMIT ?"
            u_params.append(fetch_limit)
            return ids_sql, u_params, count_where, count_params

        full_where = list(count_where)
        full_params = list(count_params)
        if before_id > 0:
            full_where.append("q.id < ?")
            full_params.append(before_id)
        where_sql = ("WHERE " + " AND ".join(full_where)) if full_where else ""
        ids_sql = f"SELECT q.id FROM queries q {where_sql} ORDER BY q.id DESC LIMIT ?"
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
            "         SUM(CASE WHEN q.outcome IN (2, 3) THEN 1 ELSE 0 END) AS blocked_hits, "
            "         SUM(CASE WHEN q.outcome = 1 THEN 1 ELSE 0 END) AS cached_hits, "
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

        has_filters = False
        min_id = 0
        if since_ms > 0:
            has_filters = True
            min_id = self._resolve_min_id(conn, since_ms)
            if min_id == -1:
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

        # Resolve client_id filter (user / ip) against small q_clients table
        cids: list[int] | None = None
        if user_norm or ip_norm:
            has_filters = True
            c_where: list[str] = []
            c_params: list[Any] = []
            if user_norm:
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

        # Resolve search string q (domain substring / exact / *.suffix OR client IP)
        q_dids: list[int] | None = None
        q_cids: list[int] | None = None
        d_sql = ""
        d_params: list[Any] = []
        if q_norm:
            has_filters = True
            if q_norm.startswith("*."):
                base = q_norm[2:].rstrip(".")
                d_sql = "SELECT id FROM q_domains WHERE name = ? OR name LIKE ? ESCAPE '\\'"
                d_params = [base, f"%.{_like_escape(base)}"]
                c_match: list[int] = []
            elif q_norm.startswith("="):
                base = q_norm[1:].rstrip(".")
                d_sql = "SELECT id FROM q_domains WHERE name = ?"
                d_params = [base]
                c_match = []
            else:
                esc = _like_escape(q_norm)
                d_sql = "SELECT id FROM q_domains WHERE name LIKE ? ESCAPE '\\'"
                d_params = [f"%{esc}%"]
                c_match = [
                    int(r[0])
                    for r in conn.execute(
                        "SELECT id FROM q_clients WHERE ip LIKE ? ESCAPE '\\'",
                        (f"%{esc}%",),
                    ).fetchall()
                ]
            d_ids = [int(r[0]) for r in conn.execute(d_sql, d_params).fetchall()]
            if not d_ids and not c_match:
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
            q_dids = d_ids or None
            q_cids = c_match or None

        if outcomes is not None or qtype_num is not None:
            has_filters = True

        # Select winning <= lim + 1 IDs FIRST (zero temp B-tree sort on IN lists), then hydrate
        ids_sql, ids_params, count_where, count_params = self._build_query_ids_sql(
            min_id=min_id,
            before_id=bid,
            cids=cids,
            q_dids=q_dids,
            q_d_sql=d_sql,
            q_d_params=d_params,
            q_cids=q_cids,
            outcomes=outcomes,
            qtype_num=qtype_num,
            fetch_limit=lim + 1,
        )
        matched_ids = [int(r[0]) for r in conn.execute(ids_sql, ids_params).fetchall()]

        db_items: list[dict[str, Any]] = []
        if matched_ids:
            ph = ",".join("?" for _ in matched_ids)
            rows = conn.execute(
                "SELECT q.id, q.ts_ms, c.user_id, c.ip, c.proto, d.name, "
                "       q.qtype, q.rcode, q.outcome, s.name, q.ttl, q.lat_us "
                "FROM queries q "
                "JOIN q_clients c ON c.id = q.client_id "
                "JOIN q_domains d ON d.id = q.domain_id "
                "JOIN q_sources s ON s.id = q.source_id "
                f"WHERE q.id IN ({ph}) "
                "ORDER BY q.id DESC",
                matched_ids,
            ).fetchall()
            for r in rows:
                qid = int(r[0])
                uid = str(r[2])
                uname, uslug = self._resolve_user(uid)
                qt = int(r[6])
                rc = int(r[7])
                oc = int(r[8])
                lat_us = int(r[11])
                db_items.append({
                    "id": qid,
                    "ts_ms": int(r[1]),
                    "user_id": uid,
                    "user_name": uname,
                    "user_slug": uslug,
                    "ip": str(r[3]),
                    "proto": str(r[4]),
                    "domain": str(r[5]),
                    "qtype": qtype_name(qt),
                    "qtype_num": qt,
                    "rcode": rcode_name(rc),
                    "rcode_num": rc,
                    "outcome": OUTCOME_NAMES.get(oc, "upstream"),
                    "outcome_code": oc,
                    "source": str(r[9]),
                    "ttl": int(r[10]),
                    "lat_us": lat_us,
                    "lat_ms": round(lat_us / 1000.0, 2),
                })

        # Merge unflushed RAM items + SQLite items deduplicated by id (desc)
        seen: set[int] = set()
        merged: list[dict[str, Any]] = []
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

        # Compute total_matched quickly (O(1) when unfiltered, bounded scan otherwise)
        unflushed_extra = sum(1 for ev in ram_items if int(ev["id"]) > self._max_flushed_id)
        if not has_filters:
            total_matched = self._rows_count + unflushed_extra
        else:
            cw_sql = ("WHERE " + " AND ".join(count_where)) if count_where else ""
            c_row = conn.execute(
                f"SELECT COUNT(*) FROM (SELECT 1 FROM queries q {cw_sql} LIMIT 100001)",
                count_params,
            ).fetchone()
            total_matched = int(c_row[0] or 0) + unflushed_extra

        return {
            "items": items,
            "next_before_id": next_bid,
            "has_more": has_more,
            "seq": cur_seq,
            "source": "sqlite",
            "total_matched": total_matched,
        }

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

        if not self._persistence_enabled() or (self._rows_count == 0 and self.bus.ring_len() > 0):
            return self._top_domains_ram(win, since_ms, user_norm, outcomes, lim)

        conn = self._get_reader_conn()
        if conn is None:
            return self._top_domains_ram(win, since_ms, user_norm, outcomes, lim)

        min_id = self._resolve_min_id(conn, since_ms)
        if min_id == -1:
            return {"window": win, "domains": [], "blocked_domains": [], "clients": [], "source": "sqlite"}

        cids: list[int] | None = None
        if user_norm:
            cids = [
                int(r[0])
                for r in conn.execute("SELECT id FROM q_clients WHERE user_id = ?", (user_norm,)).fetchall()
            ]
            if not cids:
                return {"window": win, "domains": [], "blocked_domains": [], "clients": [], "source": "sqlite"}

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
        cli_rows = conn.execute(
            "SELECT c.user_id, COUNT(*) AS hits, "
            "       SUM(CASE WHEN q.outcome IN (2, 3) THEN 1 ELSE 0 END) AS blocked_hits, "
            "       SUM(CASE WHEN q.outcome = 1 THEN 1 ELSE 0 END) AS cached_hits, "
            "       MAX(q.ts_ms) AS last_ts_ms "
            "FROM queries q "
            "JOIN q_clients c ON c.id = q.client_id "
            f"{cw_sql} "
            "GROUP BY +c.user_id "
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

        return {
            "window": win,
            "domains": domains,
            "blocked_domains": blocked_domains,
            "clients": clients,
            "source": "sqlite",
        }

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
            if user_norm and uid != user_norm:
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
