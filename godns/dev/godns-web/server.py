#!/usr/bin/env python3
"""goDNS — веб-панель управления (godns-web).

Один процесс, два слушателя:
  • публичный — 0.0.0.0:<webui_port>, TLS тем же сертификатом Let's Encrypt,
    что у dnsdist (только чтение, копий приватного ключа НЕ делается);
    панель живёт под секретным путём, всё остальное — 404 без подсказок;
  • локальный — 127.0.0.1:<webui_local_port>, без TLS: аварийный вход по
    SSH-туннелю. Токен принимается ТОЛЬКО здесь.

nginx не используется вовсе: conf.d — общий с соседями каталог, а на
чистом goDNS-сервере nginx и не установлен. Свой порт, свой сокет.

Действия выполняются через bridge.sh — те же функции lib/*.sh, что зовёт
SSH-меню; сюда возвращается их захваченный вывод. Никаких секретов в argv:
/proc/<pid>/cmdline читает любой локальный пользователь.
"""

from __future__ import annotations

import base64
import concurrent.futures
import contextlib
import copy
import csv
import errno
import fcntl
import gzip
import hashlib
import html
import hmac
import importlib.util
import inspect
import io
import ipaddress
import json
import math
import mimetypes
import os
import plistlib
import queue
import re
import secrets
import select
import shutil
import signal
import socket
import ssl
import stat
import struct
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import traceback
import urllib.error
import urllib.parse
import urllib.request
import uuid
import zlib
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Mapping

# ── Paths (all overridable via env vars for sandboxed testing) ──────────
GODNS_ETC = Path(os.getenv("GODNS_ETC", "/etc/godns"))
GODNS_DIR = Path(os.getenv("GODNS_DIR", "/opt/godns"))
GODNS_CONFIG = Path(os.getenv("GODNS_CONFIG", str(GODNS_DIR / "config.json")))
WEB_DIR = Path(os.getenv("GODNS_WEB_DIR", str(GODNS_DIR / "web")))
STATIC_DIR = Path(os.getenv("GODNS_WEB_STATIC", str(WEB_DIR / "static")))
BRIDGE = Path(os.getenv("GODNS_WEB_BRIDGE", str(WEB_DIR / "bridge.sh")))
PROGRAM_DIR = Path(os.getenv("GODNS_PROGRAM_DIR", "/opt/godns-installer"))
STATS_FILE = Path(os.getenv("GODNS_STATS_FILE", "/var/lib/godns/stats.tsv"))
STATS_DIR = Path(os.getenv("GODNS_STATS_DIR", str(STATS_FILE.parent)))
USER_STATS_FILE = Path(os.getenv("GODNS_USER_STATS_FILE", str(STATS_DIR / "user_stats.tsv")))
USERS_FILE = Path(os.getenv("GODNS_USERS_FILE", str(GODNS_ETC / "users.json")))
FILTERS_ETC = Path(os.getenv("GODNS_FILTERS_ETC", str(GODNS_ETC / "filters")))
FILTERS_VAR = Path(os.getenv("GODNS_FILTERS_VAR", str(STATS_DIR / "filters")))
TOKEN_FILE = Path(os.getenv("GODNS_WEB_TOKEN_FILE", str(GODNS_ETC / "webui" / "token")))
PROFILE_SECRET_FILE = Path(os.getenv("GODNS_WEB_PROFILE_SECRET_FILE", str(TOKEN_FILE.parent / "profile.key")))
PASSWORD_FILE = Path(os.getenv("GODNS_WEB_PASSWORD_FILE", str(GODNS_ETC / "webui" / "password.json")))
APPEARANCE_FILE = Path(os.getenv("GODNS_WEB_APPEARANCE_FILE", str(GODNS_ETC / "webui" / "appearance.json")))
BOT_ENV = Path(os.getenv("GODNS_WEB_BOT_ENV", str(GODNS_ETC / "bot.env")))
LE_ROOT = Path(os.getenv("LE_ROOT", "/etc/letsencrypt"))
BACKUP_DIR = Path(os.getenv("GODNS_BACKUP_DIR", "/root/godns-backups"))
SSHD_CONFIG = Path(os.getenv("GODNS_SSHD_CONFIG", "/etc/ssh/sshd_config"))
TLS_IP_DIR = Path(os.getenv("GODNS_TLS_IP_DIR", str(GODNS_ETC / "tls" / "ip")))
TLS_SELF_DIR = Path(os.getenv("GODNS_TLS_SELF_DIR", str(GODNS_ETC / "tls" / "self")))
SETUP_STATE_FILE = Path(os.getenv("GODNS_SETUP_FILE", str(GODNS_ETC / "setup.json")))
GITHUB_ENV_FILE = Path(os.getenv("GODNS_GITHUB_ENV", str(GODNS_ETC / "github.env")))
INSTALL_SOURCE_FILE = Path(os.getenv("GODNS_INSTALL_SOURCE", str(GODNS_DIR / ".install-source")))
UPDATE_STATUS_FILE = Path(os.getenv("GODNS_UPDATE_STATUS_FILE", "/run/godns-self-update.json"))
WEB_SESSIONS_FILE = Path(os.getenv("GODNS_WEB_SESSIONS_FILE") or "/run/godns-web-sessions.json")
SNI_CONFIG_FILE = Path(os.getenv("GODNS_SNI_CONF", str(GODNS_ETC / "sni-config.json")))
SNI_DOMAINS_FILE = Path(os.getenv("GODNS_SNI_DOMAINS", str(GODNS_ETC / "sni-domains.list")))
SNI_RUN_DIR = Path(os.getenv("GODNS_SNI_RUN_DIR", "/run/godns-sni"))
SNI_STATS_FILE = Path(os.getenv("GODNS_SNI_STATS_FILE", str(SNI_RUN_DIR / "stats.json")))
SNI_PERSIST_STATS_FILE = Path(os.getenv("GODNS_SNI_PERSIST_STATS_FILE", str(STATS_DIR / "sni-stats.json")))
SNI_AUTH_FILE = Path(os.getenv("GODNS_SNI_AUTH_FILE", str(SNI_RUN_DIR / "authorized_clients.json")))
SNI_LISTS_DIR = Path(os.getenv("GODNS_SNI_LISTS_DIR", str(STATS_DIR / "sni-lists")))
MEASURE_CACHE_FILE = Path(os.getenv("GODNS_MEASURE_CACHE_FILE", str(STATS_DIR / "upstreams-measure.json")))
GODNS_BIN = os.getenv("GODNS_BIN", "/usr/local/bin/godns")

_SETUP_API_MOD: Any = None
_QUERYDB_MOD: Any = None
_SNI_CATALOG_MOD: Any = None
_SNI_PROXY_MOD: Any = None
_SNI_STATS_CACHE_LOCK = threading.Lock()
_SNI_STATS_CACHE: dict[str, Any] = {"sig": None, "has_rt": False, "doc": {}}
_SNI_WIN_CACHE: dict[str, Any] = {"key": None, "data": None}
_WARP_PROBE_LOCK = threading.Lock()
_WARP_PROBE_CACHE: dict[str, tuple[float, bool]] = {}
_QUERY_DB_LOCK = threading.Lock()
_QUERY_DB_INST: Any = None
_SSE_SEM = threading.BoundedSemaphore(16)
SSE_MAX_CLIENTS = 16
SSE_PING_INTERVAL = 15.0
SSE_POLL_INTERVAL = 0.15
SSE_COALESCE_QUIET_S = 0.008
SSE_COALESCE_BURST_S = 0.080
SSE_BATCH_MAX = 50
SSE_PULSE_MIN_INTERVAL = 0.8
SSE_PULSE_ACTIVE_INTERVAL = 5.0


class _SelfModuleProxy:
    """Live view of server.py globals that works even when imported outside sys.modules."""

    def __getattr__(self, name: str) -> Any:
        g = globals()
        if name in g:
            return g[name]
        raise AttributeError(name)


_SELF_MOD = _SelfModuleProxy()


def _setup_api() -> Any:
    global _SETUP_API_MOD
    if _SETUP_API_MOD is not None:
        return _SETUP_API_MOD
    mod_path = Path(__file__).resolve().parent / "setup_api.py"
    spec = importlib.util.spec_from_file_location("godns_setup_api", str(mod_path))
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot load setup_api from {mod_path}")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    try:
        spec.loader.exec_module(mod)
    except Exception:
        sys.modules.pop(spec.name, None)
        raise
    _SETUP_API_MOD = mod
    return mod


def _querydb_mod() -> Any:
    global _QUERYDB_MOD
    if _QUERYDB_MOD is not None:
        return _QUERYDB_MOD
    mod_path = Path(__file__).resolve().parent / "querydb.py"
    spec = importlib.util.spec_from_file_location("godns_querydb", str(mod_path))
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot load querydb from {mod_path}")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    try:
        spec.loader.exec_module(mod)
    except Exception:
        sys.modules.pop(spec.name, None)
        raise
    _QUERYDB_MOD = mod
    return mod


def _sni_catalog_mod() -> Any:
    global _SNI_CATALOG_MOD
    if _SNI_CATALOG_MOD is not None:
        return _SNI_CATALOG_MOD
    mod_path = Path(__file__).resolve().parent / "sni_catalog.py"
    spec = importlib.util.spec_from_file_location("godns_sni_catalog", str(mod_path))
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot load sni_catalog from {mod_path}")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    try:
        spec.loader.exec_module(mod)
    except Exception:
        sys.modules.pop(spec.name, None)
        raise
    _SNI_CATALOG_MOD = mod
    return mod


def _sni_proxy_mod() -> Any:
    global _SNI_PROXY_MOD
    if _SNI_PROXY_MOD is not None:
        return _SNI_PROXY_MOD
    mod_path = Path(__file__).resolve().parent / "sni_proxy.py"
    spec = importlib.util.spec_from_file_location("godns_sni_proxy", str(mod_path))
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot load sni_proxy from {mod_path}")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    try:
        spec.loader.exec_module(mod)
    except Exception:
        sys.modules.pop(spec.name, None)
        raise
    _SNI_PROXY_MOD = mod
    return mod


def _file_stat_sig(path: Path) -> tuple[str, int, int, int]:
    try:
        if path.is_symlink() or path.parent.is_symlink():
            return ("symlink", 0, 0, 0)
        st = os.lstat(path)
        if stat.S_ISLNK(st.st_mode):
            return ("symlink", 0, 0, 0)
        return (str(path), int(st.st_ino), int(st.st_mtime_ns), int(st.st_size))
    except OSError:
        return ("", 0, 0, 0)


def _sni_stats_doc_cached() -> tuple[dict[str, Any], bool, tuple[Any, ...]]:
    """Read SNI runtime stats (fallback persistent stats) with symlink-safe mtime caching."""
    rt_sig = _file_stat_sig(SNI_STATS_FILE)
    if rt_sig[0] and rt_sig[0] != "symlink" and SNI_STATS_FILE.is_file():
        chosen = SNI_STATS_FILE
        has_rt = True
        sig: tuple[Any, ...] = ("rt", rt_sig[0], rt_sig[1], rt_sig[2], rt_sig[3])
    else:
        ps_sig = _file_stat_sig(SNI_PERSIST_STATS_FILE)
        if ps_sig[0] and ps_sig[0] != "symlink" and SNI_PERSIST_STATS_FILE.is_file():
            chosen = SNI_PERSIST_STATS_FILE
            has_rt = False
            sig = ("ps", ps_sig[0], ps_sig[1], ps_sig[2], ps_sig[3])
        else:
            with _SNI_STATS_CACHE_LOCK:
                _SNI_STATS_CACHE.update({"sig": ("none", "", 0, 0, 0), "has_rt": False, "doc": {}})
            return {}, False, ("none", "", 0, 0, 0)

    with _SNI_STATS_CACHE_LOCK:
        if _SNI_STATS_CACHE["sig"] == sig:
            return _SNI_STATS_CACHE["doc"], bool(_SNI_STATS_CACHE["has_rt"]), sig

    doc = _sni_read_json_nosymlink(chosen)
    with _SNI_STATS_CACHE_LOCK:
        _SNI_STATS_CACHE.update({"sig": sig, "has_rt": has_rt, "doc": doc})
    return doc, has_rt, sig


def _sni_windows_summary_cached(
    stats_doc: dict[str, Any],
    stats_sig: tuple[Any, ...],
    now: float | None = None,
) -> dict[str, Any]:
    """Compute 1h/24h/7d/30d SNI window summary (<1ms) with 1s micro-cache keyed by stats mtime."""
    sp = _sni_proxy_mod()
    if now is None:
        key = (stats_sig, int(time.time()))
        with _SNI_STATS_CACHE_LOCK:
            if _SNI_WIN_CACHE["key"] == key and _SNI_WIN_CACHE["data"] is not None:
                return _SNI_WIN_CACHE["data"]
        data = sp.summarize_windows(stats_doc)
        with _SNI_STATS_CACHE_LOCK:
            _SNI_WIN_CACHE.update({"key": key, "data": data})
        return data
    return sp.summarize_windows(stats_doc, now=now)


_JSON_FILE_CACHE_LOCK = threading.Lock()
_JSON_FILE_CACHE_MAX = 32
_JSON_FILE_CACHE_MAX_BYTES = 16 * 1024 * 1024
_JSON_FILE_CACHE: dict[str, tuple[tuple[str, int, int, int, bytes], Any]] = {}


_API_GET_CACHE_LOCK = threading.Lock()
_API_GET_MUTATION_GEN = 0
_API_GET_CACHE: dict[str, tuple[float, tuple[Any, ...], bytes, bytes | None]] = {}
API_GET_CACHE_TTL = 2.0
API_GET_CACHE_MAX = 64
_READ_ONLY_POST_PATHS = frozenset({
    "/api/filters/test",
    "/api/upstreams/custom/probe",
    "/api/sni/test",
    "/api/cert/dns-check",
    "/api/auth/request",
    "/api/auth/verify",
    "/api/auth/password",
    "/api/auth/miniapp",
    "/api/auth/logout",
})


def api_mutation_gen() -> int:
    with _API_GET_CACHE_LOCK:
        return _API_GET_MUTATION_GEN


def bump_api_mutation_gen() -> int:
    """Bump global mutation generation and drop all cached read-only GET API responses."""
    global _API_GET_MUTATION_GEN
    with _API_GET_CACHE_LOCK:
        _API_GET_MUTATION_GEN += 1
        _API_GET_CACHE.clear()
        return _API_GET_MUTATION_GEN


def invalidate_api_get_cache() -> None:
    bump_api_mutation_gen()


def invalidate_json_file_cache() -> None:
    with _JSON_FILE_CACHE_LOCK:
        _JSON_FILE_CACHE.clear()
    bump_api_mutation_gen()


def _json_file_cached_nosymlink(path: Path) -> Any:
    """Thread-safe, symlink-guarded JSON reader with collision-proof blake2b cache and deep-copied returns."""
    try:
        if path.parent.is_symlink():
            return None
        st = os.lstat(path)
        if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode):
            return None
        if st.st_size > _JSON_FILE_CACHE_MAX_BYTES:
            return None
        open_flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
        fd = os.open(str(path), open_flags)
        try:
            fh = os.fdopen(fd, "rb")
        except Exception:
            os.close(fd)
            return None
        with fh:
            raw = fh.read(_JSON_FILE_CACHE_MAX_BYTES + 1)
        if len(raw) > _JSON_FILE_CACHE_MAX_BYTES:
            return None
        path_s = str(path)
        sig = (
            path_s,
            int(st.st_ino),
            int(st.st_mtime_ns),
            len(raw),
            hashlib.blake2b(raw, digest_size=8).digest(),
        )
        with _JSON_FILE_CACHE_LOCK:
            entry = _JSON_FILE_CACHE.get(path_s)
            if entry is not None and entry[0] == sig:
                return copy.deepcopy(entry[1])
        parsed = json.loads(raw.decode("utf-8"))
        with _JSON_FILE_CACHE_LOCK:
            if len(_JSON_FILE_CACHE) >= _JSON_FILE_CACHE_MAX and path_s not in _JSON_FILE_CACHE:
                _JSON_FILE_CACHE.pop(next(iter(_JSON_FILE_CACHE)), None)
            _JSON_FILE_CACHE[path_s] = (sig, parsed)
        return copy.deepcopy(parsed)
    except Exception:
        return None


def _sni_read_json_nosymlink(path: Path) -> dict[str, Any]:
    loaded = _json_file_cached_nosymlink(path)
    return loaded if isinstance(loaded, dict) else {}


def _sni_configured_auth_ttl_s() -> float:
    doc = _sni_read_json_nosymlink(SNI_CONFIG_FILE)
    raw = doc.get("auth_ttl_hours", 24)
    if isinstance(raw, bool):
        return 24.0 * 3600.0
    try:
        hrs = float(raw)
        if 1.0 <= hrs <= 168.0:
            return hrs * 3600.0
    except (TypeError, ValueError):
        pass
    return 24.0 * 3600.0


def _configured_querylog_max_mb() -> int | None:
    raw = cfg("querylog_max_mb", "").strip()
    if not raw:
        return None
    try:
        val = int(raw)
    except ValueError:
        return None
    if val == 0 or (64 <= val <= 102400):
        return val
    return None


def _configured_querylog_live() -> bool:
    return cfg("querylog_live", "yes").strip().lower() not in ("no", "off", "false", "0")


def query_db() -> Any:
    """Return the lazy QueryDB singleton (collector is started ONLY from main())."""
    global _QUERY_DB_INST
    with _QUERY_DB_LOCK:
        if _QUERY_DB_INST is not None:
            return _QUERY_DB_INST
        qmod = _querydb_mod()
        db_p = os.getenv("GODNS_QUERYLOG_DB", "").strip() or str(STATS_DIR / "querylog.db")
        sock_p = os.getenv("GODNS_QLOG_SOCK", "").strip() or cfg("qlog_sock", "").strip() or "/run/godns/qlog.sock"
        _QUERY_DB_INST = qmod.QueryDB(
            db_path=db_p,
            sock_path=sock_p,
            users_file=str(USERS_FILE),
            config_file=str(GODNS_CONFIG),
            sni_config_file=str(SNI_CONFIG_FILE),
            max_mb=_configured_querylog_max_mb(),
            live_enabled=_configured_querylog_live(),
            sni_auth_file=str(SNI_AUTH_FILE),
            sni_auth_explicit=bool(os.getenv("GODNS_SNI_AUTH_FILE", "").strip()),
            sni_auth_ttl_s=_sni_configured_auth_ttl_s(),
        )
        try:
            _QUERY_DB_INST.set_own_server_ips(_server_own_ips_set())
        except Exception:
            pass
        return _QUERY_DB_INST


def stop_query_db() -> None:
    """Stop and release the QueryDB singleton cleanly."""
    global _QUERY_DB_INST
    with _QUERY_DB_LOCK:
        inst = _QUERY_DB_INST
        _QUERY_DB_INST = None
    if inst is not None:
        try:
            inst.stop()
        except Exception:
            pass


def _invalidate_querydb_users(flush_sni: bool = False) -> None:
    if _QUERY_DB_INST is not None:
        try:
            _QUERY_DB_INST.invalidate_users_cache()
        except Exception:
            pass
        try:
            _QUERY_DB_INST.invalidate_sni_policy_cache()
        except Exception:
            pass
        if flush_sni:
            try:
                _QUERY_DB_INST.ensure_sni_auth_materialized()
                _QUERY_DB_INST.flush_sni_auth()
            except Exception:
                pass


def reset_query_db(**kwargs: Any) -> Any:
    """Stop existing QueryDB and create a fresh instance (for sandboxed tests)."""
    global _QUERY_DB_INST
    stop_query_db()
    with _QUERY_DB_LOCK:
        qmod = _querydb_mod()
        db_p = kwargs.pop("db_path", None) or os.getenv("GODNS_QUERYLOG_DB", "").strip() or str(STATS_DIR / "querylog.db")
        sock_p = kwargs.pop("sock_path", None) or os.getenv("GODNS_QLOG_SOCK", "").strip() or cfg("qlog_sock", "").strip() or "/run/godns/qlog.sock"
        users_p = kwargs.pop("users_file", None) or str(USERS_FILE)
        cfg_p = kwargs.pop("config_file", None) or str(GODNS_CONFIG)
        sni_cfg_p = kwargs.pop("sni_config_file", None) or str(SNI_CONFIG_FILE)
        max_mb = kwargs.pop("max_mb", _configured_querylog_max_mb())
        live_en = kwargs.pop("live_enabled", _configured_querylog_live())
        sni_auth_p = kwargs.pop("sni_auth_file", str(SNI_AUTH_FILE))
        sni_auth_exp = kwargs.pop("sni_auth_explicit", bool(os.getenv("GODNS_SNI_AUTH_FILE", "").strip()))
        sni_auth_ttl = kwargs.pop("sni_auth_ttl_s", _sni_configured_auth_ttl_s())
        _QUERY_DB_INST = qmod.QueryDB(
            db_path=db_p,
            sock_path=sock_p,
            users_file=users_p,
            config_file=cfg_p,
            sni_config_file=sni_cfg_p,
            max_mb=max_mb,
            live_enabled=live_en,
            sni_auth_file=sni_auth_p,
            sni_auth_explicit=sni_auth_exp,
            sni_auth_ttl_s=sni_auth_ttl,
            **kwargs,
        )
        try:
            _QUERY_DB_INST.set_own_server_ips(_server_own_ips_set())
        except Exception:
            pass
        return _QUERY_DB_INST

# Показывается, только если в config.json нет godns_version. Отставал на
# 27 выпусков (0.5.3) и молча врал бы на экране «О программе». Держится
# равным GODNS_VERSION структурным стражем — иначе снова отстанет.
VERSION_FALLBACK = "1.3.15"  # живое значение читается из config.json

TOKEN_HEADER = "X-GoDNS-Token"
TOKEN_PARAM = "token"
# hex / urlsafe-base64 / uuid — всё, что не искалечится в ?token=…
TOKEN_RE = re.compile(r"^[A-Za-z0-9_.~=-]{16,256}$")

MINIAPP_INITDATA_HEADER = "X-Telegram-Init-Data"
MINIAPP_MAX_AGE_SECONDS = 24 * 3600

ACCESS_LOG = os.getenv("GODNS_WEB_ACCESS_LOG", "0") == "1"


class BadRequest(ValueError):
    """Плохой запрос от клиента: отвечаем 400, а не падаем в 500."""


class PayloadTooLarge(BadRequest):
    """Payload exceeds endpoint size limit: respond with 413."""


BACKUP_ARCHIVE_NAME_RE = re.compile(r"^[A-Za-z0-9._-]+\.tar\.gz(\.enc)?$")
BACKUP_UPLOAD_MAX_BYTES = 20 * 1024 * 1024
BACKUP_UPLOAD_MAX_JSON = 28 * 1024 * 1024
BACKUP_DOWNLOAD_CHUNK_BYTES = 64 * 1024
_CSV_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")
_LOG_EXPORT_CSV_HEADER = (
    "id",
    "ts_ms",
    "ts_iso",
    "user_id",
    "user_name",
    "ip",
    "proto",
    "domain",
    "qtype",
    "rcode",
    "outcome",
    "source",
    "ttl",
    "lat_ms",
)


def _valid_backup_archive_name(name: str) -> bool:
    return bool(
        name
        and BACKUP_ARCHIVE_NAME_RE.fullmatch(name)
        and ".." not in name
        and "/" not in name
        and "\\" not in name
        and "\x00" not in name
        and not name.startswith(".")
    )


def _validate_backup_tarball(raw: bytes) -> None:
    if len(raw) < 4 or raw[:2] != b"\x1f\x8b":
        raise BadRequest("uploaded file is not a valid .tar.gz archive")
    try:
        with tarfile.open(fileobj=io.BytesIO(raw), mode="r:gz") as tf:
            members = tf.getmembers()
            if not members or len(members) > 500:
                raise BadRequest("archive member count out of bounds")
            total_unpacked = 0
            for m in members:
                if m.isdev() or m.isfifo():
                    raise BadRequest("archive contains forbidden special file")
                if m.issym() or m.islnk():
                    raise BadRequest("archive contains forbidden symlink/hardlink")
                mname = m.name.replace("\\", "/")
                if mname.startswith("/") or ".." in mname.split("/"):
                    raise BadRequest("archive contains unsafe path traversal")
                total_unpacked += max(0, int(m.size or 0))
                if total_unpacked > 100 * 1024 * 1024:
                    raise BadRequest("archive exceeds unpacked size limit")
    except BadRequest:
        raise
    except (tarfile.TarError, EOFError, OSError, zlib.error) as exc:
        raise BadRequest(f"corrupted .tar.gz archive: {exc}")


def _decrypt_backup_enc(raw: bytes, password: str) -> bytes:
    if len(raw) < 16 or raw[:8] != b"Salted__":
        raise BadRequest("uploaded file is not a valid encrypted backup archive")
    if not password:
        raise BadRequest("password is required for encrypted .tar.gz.enc backup")
    work_dir = Path(tempfile.mkdtemp(prefix=".godns-bk-dec."))
    try:
        os.chmod(work_dir, 0o700)
        enc_p = work_dir / "in.enc"
        pass_p = work_dir / ".pass"
        out_p = work_dir / "out.tar.gz"
        fd_e = os.open(str(enc_p), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd_e, "wb") as fh:
            fh.write(raw)
        fd_p = os.open(str(pass_p), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd_p, "w", encoding="utf-8") as fh:
            fh.write(password)
        try:
            proc = subprocess.run(
                [
                    "openssl",
                    "enc",
                    "-aes-256-cbc",
                    "-d",
                    "-pbkdf2",
                    "-in",
                    str(enc_p),
                    "-out",
                    str(out_p),
                    "-pass",
                    f"file:{pass_p}",
                ],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=60,
                check=False,
            )
        except FileNotFoundError:
            raise BadRequest("openssl is required to decrypt .tar.gz.enc archives")
        except subprocess.TimeoutExpired:
            raise BadRequest("backup decryption timed out")
        if proc.returncode != 0 or not out_p.is_file():
            raise BadRequest("failed to decrypt backup archive (bad password or corrupted file)")
        if out_p.stat().st_size > BACKUP_UPLOAD_MAX_BYTES:
            raise PayloadTooLarge("backup exceeds 20 MB limit")
        return out_p.read_bytes()
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)


def _csv_safe_cell(val: Any) -> str:
    if val is None:
        return ""
    if isinstance(val, (int, float)) and not isinstance(val, bool):
        return str(val)
    s = str(val)
    if s and s[0] in _CSV_FORMULA_PREFIXES:
        return "'" + s
    return s


def _ts_ms_iso(ts_ms: int) -> str:
    try:
        dt = datetime.fromtimestamp(max(0, int(ts_ms)) / 1000.0, tz=timezone.utc)
        return dt.strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"
    except (OSError, OverflowError, ValueError):
        return ""


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


# ═══════════════════════════════════════════════════════════════════════
# config.json — читаем сами (python3 есть везде, jq в системе нет).
# Кэш по mtime: панель опрашивается каждые 10 секунд.
# ═══════════════════════════════════════════════════════════════════════
_CFG_LOCK = threading.Lock()
_CFG_STAMP: tuple[int, int] | None = None
_CFG: dict[str, Any] = {}


def load_config() -> dict[str, Any]:
    global _CFG_STAMP, _CFG
    try:
        st = GODNS_CONFIG.stat()
        stamp = (st.st_mtime_ns, st.st_size)
    except OSError:
        stamp = None
    with _CFG_LOCK:
        if stamp is not None and stamp == _CFG_STAMP:
            return _CFG
        data: dict[str, Any] = {}
        try:
            with GODNS_CONFIG.open("r", encoding="utf-8") as fh:
                raw = json.load(fh)
            if isinstance(raw, dict):
                data = raw
        except Exception:
            data = {}
        _CFG = data
        _CFG_STAMP = stamp
        return _CFG


def invalidate_config_cache() -> None:
    global _CFG_STAMP
    with _CFG_LOCK:
        _CFG_STAMP = None
    bump_api_mutation_gen()


def _config_mtime_ns() -> tuple[int, int] | None:
    try:
        st = GODNS_CONFIG.stat()
        return (st.st_mtime_ns, st.st_size)
    except OSError:
        return None


def _config_set_many(updates: dict[str, Any]) -> None:
    """Atomically update keys in GODNS_CONFIG under the same .lock file as lib/common.sh."""
    GODNS_CONFIG.parent.mkdir(parents=True, exist_ok=True)
    lock_fd = os.open(str(GODNS_CONFIG) + ".lock", os.O_CREAT | os.O_WRONLY, 0o600)
    try:
        fcntl.flock(lock_fd, fcntl.LOCK_EX)
        data: dict[str, Any] = {}
        try:
            with GODNS_CONFIG.open("r", encoding="utf-8") as fh:
                loaded = json.load(fh)
            if isinstance(loaded, dict):
                data = loaded
        except Exception:
            data = {}
        data.update(updates)
        fd, tmp = tempfile.mkstemp(dir=str(GODNS_CONFIG.parent), prefix=".cfg.")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(data, fh, ensure_ascii=False, indent=2)
                fh.flush()
                os.fsync(fh.fileno())
            os.chmod(tmp, 0o600)
            os.replace(tmp, GODNS_CONFIG)
        except Exception:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise
    finally:
        os.close(lock_fd)
    invalidate_config_cache()


save_config_updates = _config_set_many


def cfg(key: str, default: str = "") -> str:
    v = load_config().get(key, default)
    if v is None:
        return default
    if isinstance(v, bool):
        return "yes" if v else "no"
    return str(v)


def _norm_bind_ip(raw: str) -> str:
    v = (raw or "").strip().strip("[]")
    if not v or v.lower() in {"all", "*", "0.0.0.0", "::"}:
        return ""
    if v.lower() in {"none", "off"}:
        return "none"
    try:
        return str(ipaddress.ip_address(v))
    except ValueError:
        return ""


def _norm_bind_ip4(raw: str) -> str:
    v = (raw or "").strip().strip("[]")
    if not v or v.lower() in {"all", "*", "0.0.0.0"}:
        return ""
    if v.lower() in {"none", "off"}:
        return "none"
    try:
        return str(ipaddress.IPv4Address(v))
    except ValueError:
        try:
            ipaddress.IPv6Address(v)
            return "none"
        except ValueError:
            return ""


def _norm_bind_ip6(raw: str, fallback_bind_ip: str = "") -> str:
    v = (raw or "").strip().strip("[]")
    if v.lower() in {"none", "off"}:
        return "none"
    if v.lower() in {"all", "*", "::"}:
        return "all"
    if not v:
        fb = (fallback_bind_ip or "").strip().strip("[]")
        if fb:
            try:
                return str(ipaddress.IPv6Address(fb))
            except ValueError:
                pass
        return ""
    try:
        return str(ipaddress.IPv6Address(v))
    except ValueError:
        return ""


def effective_webui_bind_ip() -> str:
    raw_wb = cfg("webui_bind_ip", "").strip().strip("[]")
    if raw_wb.lower() in {"all", "*", "0.0.0.0", "::"}:
        return ""
    if raw_wb.lower() in {"none", "off"}:
        return "none"
    wb = _norm_bind_ip(raw_wb)
    if wb:
        return wb
    raw_b = cfg("bind_ip", "")
    b4 = _norm_bind_ip4(raw_b)
    if b4 == "none":
        b6 = _norm_bind_ip6(cfg("bind_ip6", ""), raw_b)
        if b6 and b6 not in {"none", "all"}:
            return b6
        return "none"
    return b4


def public_panel_enabled() -> bool:
    return cfg("webui_public_enabled", "yes") != "no"


def trust_tunnel_enabled() -> bool:
    return cfg("webui_trust_tunnel", "no") == "yes"


# ═══════════════════════════════════════════════════════════════════════
# Запуск внешних команд: убиваем всю группу процессов, не только bash —
# иначе внуки (dig, curl, python3) переживают таймаут и держат ресурсы.
# ═══════════════════════════════════════════════════════════════════════
def _kill_process_tree(proc: subprocess.Popen) -> None:
    try:
        os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass


def run(cmd: list[str], timeout: int = 30, env: dict[str, str] | None = None) -> tuple[int, str, str]:
    try:
        proc = subprocess.Popen(
            cmd, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            start_new_session=True, env=env,
        )
    except Exception as exc:  # pragma: no cover — зависит от системы
        return 125, "", str(exc)
    try:
        stdout, stderr = proc.communicate(timeout=timeout)
        return proc.returncode or 0, stdout or "", stderr or ""
    except subprocess.TimeoutExpired:
        _kill_process_tree(proc)
        try:
            stdout, stderr = proc.communicate(timeout=5)
        except Exception:
            stdout, stderr = "", ""
        return 124, stdout or "", ((stderr or "") + "\n" + wt("web_cmd_timeout", timeout)).strip()
    except Exception as exc:  # pragma: no cover
        _kill_process_tree(proc)
        return 125, "", str(exc)


# ── ANSI и спиннеры: вывод bash-функций идёт в браузер чистым текстом ────
_ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")


def strip_ansi(text: str) -> str:
    out_lines = []
    for line in (text or "").split("\n"):
        # run_with_progress рисует спиннер через \r — оставляем последний кадр
        if "\r" in line:
            line = line.split("\r")[-1]
        out_lines.append(_ANSI_RE.sub("", line))
    return "\n".join(out_lines).rstrip() + ("\n" if text else "")


# ═══════════════════════════════════════════════════════════════════════
# Мост в bash: те же функции lib/*.sh, что зовёт SSH-меню.
# stdout и stderr склеиваются по порядку появления невозможно — поэтому
# служебные log_* (stderr) показываем ПОСЛЕ полезного stdout.
# ═══════════════════════════════════════════════════════════════════════
def bridge_env() -> dict[str, str]:
    env = dict(os.environ)
    env["GODNS_PROGRAM_DIR"] = str(PROGRAM_DIR)
    env["GODNS_CONFIG"] = str(GODNS_CONFIG)
    env["GODNS_DIR"] = str(GODNS_DIR)
    env["GODNS_ETC"] = str(GODNS_ETC)
    env["GODNS_STATS_FILE"] = str(STATS_FILE)
    env["GODNS_STATS_DIR"] = str(STATS_DIR)
    env["GODNS_USER_STATS_FILE"] = str(USER_STATS_FILE)
    env["GODNS_USERS_FILE"] = str(USERS_FILE)
    env["GODNS_FILTERS_ETC"] = str(FILTERS_ETC)
    env["GODNS_FILTERS_VAR"] = str(FILTERS_VAR)
    env["GODNS_WEB_TOKEN_FILE"] = str(TOKEN_FILE)
    env["GODNS_WEB_PASSWORD_FILE"] = str(PASSWORD_FILE)
    env["GODNS_WEB_BOT_ENV"] = str(BOT_ENV)
    env["GODNS_SSHD_CONFIG"] = str(SSHD_CONFIG)
    env["LE_ROOT"] = str(LE_ROOT)
    env["GODNS_BACKUP_DIR"] = str(BACKUP_DIR)
    env["GODNS_LANG"] = panel_lang()
    return env


_SETKEY_RE = re.compile(r"setKey\((['\"]).*?\1\)")


def _scrub_console_key(text: str) -> str:
    """Ключ консоли dnsdist не должен доезжать до браузера НИ ОДНИМ путём.

    Маскировка была только в /api/service/config, а инвариант «ключ в
    браузер не отдаём даже админу» нарушался обходной дорогой: провал
    применения эхом печатает строки конфига (dnsdist_dump_lines), и
    setKey('…') уезжал в toast как есть. Демон бота чистит ЛЮБОЙ вывод —
    панель теперь тоже, на единственной горловине bridge()."""
    text = _SETKEY_RE.sub("setKey('***')", text)
    key = cfg("console_key", "")
    if key:
        text = text.replace(key, "***")
    return text


def bridge(action: str, *args: str, timeout: int = 60,
           env: dict[str, str] | None = None) -> tuple[int, str]:
    """(код, текст-для-оператора). Секретов в argv не бывает по построению:
    единственные аргументы — идентификаторы (порт, id провайдера, имя файла).

    env — пары поверх bridge_env(): так ездит путь DoH своего апстрима
    (GODNS_CUSTOM_PATH). /proc/<pid>/environ читает только владелец
    процесса, cmdline — любой локальный пользователь; у чужого резолвера
    путь может быть чужим секретом."""
    full = bridge_env()
    if env:
        full.update({k: str(v) for k, v in env.items()})
    code, out, err = run(["bash", str(BRIDGE), action, *args], timeout=timeout, env=full)
    text = strip_ansi(out)
    tail = strip_ansi(err)
    if tail.strip():
        text = (text.rstrip() + "\n" + tail).lstrip("\n")
    return code, _scrub_console_key(text)


def bridge_data(action: str, *args: str, timeout: int = 30,
                env: dict[str, str] | None = None) -> tuple[int, str]:
    """Machine-readable stdout (TSV/JSON); stderr is discarded."""
    full = bridge_env()
    if env:
        full.update({k: str(v) for k, v in env.items()})
    code, out, _err = run(["bash", str(BRIDGE), action, *args], timeout=timeout, env=full)
    return code, out


# ═══════════════════════════════════════════════════════════════════════
# Telegram Mini App: проверка подписи initData.
#
# Панель достижима из интернета, и одного неугадываемого пути мало.
# Пускаем только запросы с валидной подписью Telegram: HMAC по схеме
# WebAppData, свежий auth_date и user.id из списка админов бота.
# ═══════════════════════════════════════════════════════════════════════
def _bot_env_lines() -> list[str]:
    try:
        return BOT_ENV.read_text(encoding="utf-8", errors="ignore").splitlines()
    except Exception:
        return []


def _bot_token_from_env() -> str:
    # bot.env пишет коллега-бот; принимаем оба употребимых имени ключа.
    for line in _bot_env_lines():
        line = line.strip()
        for key in ("BOT_TOKEN=", "TOKEN="):
            if line.startswith(key):
                return line.split("=", 1)[1].strip().strip('"').strip("'")
    return ""


# Порядок и правило «первый непустой ключ побеждает» повторяют
# botd.ADMIN_ID_KEYS дословно. Раньше панель складывала id из ВСЕХ
# ключей, а демон брал только первый, — и на «грязном» bot.env,
# доставшемся от соседней сборки, человек оказывался админом панели
# (root!), но не бота. Привилегированная сторона тут демон, значит
# семантика его, а не панели.
ADMIN_ID_KEYS = ("ADMIN_IDS", "ALLOWED_IDS", "ADMIN_ID", "CHAT_ID")


_LIB_CONST_LOCK = threading.Lock()
_LIB_CONST_CACHE: dict[str, tuple[tuple[str, tuple[int, int, int] | None], int]] = {}


def _backup_keep() -> int:
    """Сколько копий оставляет уборка. Источник истины — lib/backup.sh."""
    p = PROGRAM_DIR / "lib" / "backup.sh"
    sig = (str(p), _stat_sig_ino(p))
    with _LIB_CONST_LOCK:
        hit = _LIB_CONST_CACHE.get("backup_keep")
        if hit is not None and hit[0] == sig:
            return hit[1]
    try:
        raw = p.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return 10
    m = re.search(r'GODNS_BACKUP_KEEP="\$\{GODNS_BACKUP_KEEP:-(\d+)\}"', raw)
    val = int(m.group(1)) if m else 10
    with _LIB_CONST_LOCK:
        _LIB_CONST_CACHE["backup_keep"] = (sig, val)
    return val


def _custom_max() -> int:
    """Предел своих апстримов. Источник истины — lib/providers.sh
    (PROV_CUSTOM_MAX): панель лишь прячет форму заранее, а проверяет
    prov_custom_add."""
    p = PROGRAM_DIR / "lib" / "providers.sh"
    sig = (str(p), _stat_sig_ino(p))
    with _LIB_CONST_LOCK:
        hit = _LIB_CONST_CACHE.get("custom_max")
        if hit is not None and hit[0] == sig:
            return hit[1]
    try:
        raw = p.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return 8
    m = re.search(r"^PROV_CUSTOM_MAX=(\d+)", raw, re.M)
    val = int(m.group(1)) if m else 8
    with _LIB_CONST_LOCK:
        _LIB_CONST_CACHE["custom_max"] = (sig, val)
    return val


def _bot_admin_ids() -> set[str]:
    env: dict[str, str] = {}
    for line in _bot_env_lines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        env.setdefault(k.strip(), v.strip().strip('"').strip("'"))
    for key in ADMIN_ID_KEYS:
        raw = env.get(key, "")
        if not raw:
            continue
        ids = {p for p in re.split(r"[,\s]+", raw) if p.isdigit()}
        if ids:
            return ids
    return set()


def verify_telegram_init_data(init_data: str, now: float | None = None) -> str | None:
    """Вернуть telegram user_id, если подпись верна и пользователь — админ."""
    token = _bot_token_from_env()
    if not token or not init_data:
        return None
    try:
        pairs = urllib.parse.parse_qsl(init_data, keep_blank_values=True)
    except Exception:
        return None
    data = dict(pairs)
    received = data.pop("hash", "")
    if not received:
        return None
    check_string = "\n".join(f"{k}={v}" for k, v in sorted(data.items()))
    secret = hmac.new(b"WebAppData", token.encode(), hashlib.sha256).digest()
    calc = hmac.new(secret, check_string.encode(), hashlib.sha256).hexdigest()
    # По БАЙТАМ: received приходит из init_data, который целиком задаёт
    # клиент. hash=%D0%9F… давал TypeError вместо честного None, а тот
    # всплывал общим 500 с полной трассировкой в журнал — на каждый
    # запрос. Функция проверки подписи обязана возвращать None, а не
    # спотыкаться о враждебный ввод.
    if not hmac.compare_digest(calc.encode("utf-8", "ignore"),
                               received.encode("utf-8", "ignore")):
        return None
    # Протухшая подпись = перехваченная ссылка. Telegram кладёт auth_date всегда.
    try:
        if (now if now is not None else time.time()) - int(data.get("auth_date", "0")) > MINIAPP_MAX_AGE_SECONDS:
            return None
    except Exception:
        return None
    try:
        uid = str(json.loads(data.get("user", "{}")).get("id", ""))
    except Exception:
        return None
    if not uid:
        return None
    admins = _bot_admin_ids()
    # Пока админов нет (бот не настроен) — не пускаем никого: иначе первый
    # встречный получил бы панель.
    if not admins or uid not in admins:
        return None
    return uid


# ═══════════════════════════════════════════════════════════════════════
# Двухфакторный вход в панель через Telegram-бота.
#
# Схема перенесена из goTelegram (admin-web/server.py) целиком:
#   • из мини-аппа Telegram — пускает подпись initData, код не нужен:
#     Telegram уже доказал, кто пришёл;
#   • из браузера по секретному пути — страница входа, код приходит в личку
#     админам ботом, живёт 5 минут, одноразовый; после ввода — сессионная
#     cookie на 12 часов;
#   • по SSH-туннелю на localhost — токен, аварийный путь на случай, если
#     бот лежит.
#
# Всё состояние в памяти процесса: рестарт панели разлогинивает всех, и это
# осознанно — меньше поверхности, чем хранить сессии на диске.
# ═══════════════════════════════════════════════════════════════════════
TFA_CODE_TTL = 300          # код живёт 5 минут
TFA_MAX_ATTEMPTS = 5        # столько попыток на один код
TFA_REQUEST_COOLDOWN = 30   # не чаще одного кода в 30 секунд
TFA_REQUESTS_PER_HOUR = 5   # и не больше пяти в час с одного адреса
# ГЛОБАЛЬНЫЙ потолок, поверх поадресного. Лимит по client_ip снимался
# сменой адреса: у атакующего с IPv6-подсетью их сколько угодно, и каждый
# «новый» адрес проходил и кулдаун, и часовую квоту — админа заваливало
# кодами в Telegram. Код 2FA один на всю панель, поэтому и потолок общий.
TFA_GLOBAL_PER_HOUR = 30
# Сколько адресов помним. Раньше словарь рос без предела: запись
# вычищалась только при ПОВТОРНОМ заходе того же адреса, а одноразовые
# оставались навсегда.
TFA_IPS_MAX = 512
SESSION_TTL = 12 * 3600
SESSION_BROWSER_SERVER_TTL = 24 * 3600
SESSION_TTL_MIN = 3600
SESSION_TTL_MAX = 90 * 86400
SESSION_TTL_CHOICES: dict[str, int | None] = {
    "session": None,
    "12h": 12 * 3600,
    "24h": 24 * 3600,
    "7d": 7 * 86400,
    "30d": 30 * 86400,
    "90d": 90 * 86400,
}
SESSION_COOKIE = "gd_session"


def parse_login_ttl(raw: Any) -> tuple[str, int | None]:
    """Parse requested login session TTL into (label, max_age_or_None).

    - None / "" -> ("12h", SESSION_TTL) for API backwards compatibility.
    - "session" / "0" / 0 (non-bool) -> ("session", None) browser-session cookie.
    - Named key in SESSION_TTL_CHOICES -> (key, seconds_or_None).
    - Positive integer seconds (non-bool) -> clamped to 3600..90d.
    - Invalid input -> safe fallback ("12h", SESSION_TTL).
    """
    if raw is None or isinstance(raw, bool):
        return ("12h", SESSION_TTL)
    if isinstance(raw, int):
        if raw == 0:
            return ("session", None)
        if raw > 0:
            clamped = max(SESSION_TTL_MIN, min(SESSION_TTL_MAX, raw))
            return (f"{clamped}s", clamped)
        return ("12h", SESSION_TTL)
    if isinstance(raw, str):
        s = raw.strip().lower()
        if not s:
            return ("12h", SESSION_TTL)
        if s == "session" or s == "0":
            return ("session", None)
        if s in SESSION_TTL_CHOICES:
            return (s, SESSION_TTL_CHOICES[s])
        if s.isascii() and s.isdigit():
            stripped = s.lstrip("0")
            if not stripped:
                return ("session", None)
            val = SESSION_TTL_MAX if len(stripped) > 10 else int(stripped)
            clamped = max(SESSION_TTL_MIN, min(SESSION_TTL_MAX, val))
            return (f"{clamped}s", clamped)
    return ("12h", SESSION_TTL)
# Билет ?s= оседает в истории браузера, поэтому он одноразовый,
# короткоживущий и никогда не совпадает с самой сессией.
TICKET_TTL = 60

_TFA_LOCK = threading.Lock()
_TFA_STATE: dict[str, Any] = {"hash": "", "expires": 0.0, "attempts": 0, "sent_at": 0.0}
_TFA_REQUESTS: dict[str, list[float]] = {}
# ThreadingHTTPServer правит сессии из разных потоков — без лока параллельный
# вход ронял бы уборку истёкших на «dictionary changed size during iteration».
_SESSION_LOCK = threading.Lock()
# Сессия помнит НЕ только срок. Раньше здесь лежало «токен → срок», и
# guard_request на живой сессии больше ни с чем не сверялся: админа
# убирали из bot.env, чтобы отобрать доступ, а его открытая вкладка
# панели — от root — работала ещё двенадцать часов. Отозвать можно было
# только перезапуском службы. Теперь с сессией хранится ПОКОЛЕНИЕ
# доступа (состав админов + отпечаток аварийного токена) и, если он
# известен, telegram-id хозяина: смена любого из них гасит вкладку на
# следующем же запросе.
_SESSIONS: dict[str, dict] = {}
_TICKETS: dict[str, float] = {}
_GEN_LOCK = threading.Lock()
_GEN_CACHE: dict[str, Any] = {"value": "", "at": 0.0, "pwd_stamp": None}
_GEN_TTL = 5.0


def _password_file_stamp() -> tuple[int, int] | None:
    try:
        st = PASSWORD_FILE.stat()
        return (st.st_mtime_ns, st.st_size)
    except OSError:
        return None


def _invalidate_auth_gen() -> None:
    with _GEN_LOCK:
        _GEN_CACHE["value"] = ""
        _GEN_CACHE["at"] = 0.0
        _GEN_CACHE["pwd_stamp"] = None
    bump_api_mutation_gen()


def auth_generation(now: float | None = None) -> str:
    """Fingerprint of currently authorized credentials (bot admins + emergency token + password hash).

    Cached briefly for static asset requests, while checking PASSWORD_FILE stat
    stamp on every call so external CLI password resets invalidate active
    browser sessions immediately without waiting for _GEN_TTL.
    """
    now = now if now is not None else time.time()
    pstamp = _password_file_stamp()
    with _GEN_LOCK:
        if (
            _GEN_CACHE["value"]
            and (now - _GEN_CACHE["at"]) < _GEN_TTL
            and _GEN_CACHE.get("pwd_stamp") == pstamp
        ):
            return str(_GEN_CACHE["value"])
    ids = ",".join(sorted(_bot_admin_ids()))
    try:
        tok = TOKEN_FILE.read_bytes()
    except OSError:
        tok = b""
    try:
        pwd = PASSWORD_FILE.read_bytes()
    except OSError:
        pwd = b""
    blob = b"gdgen:" + ids.encode() + b"\x00" + tok
    if pwd:
        blob += b"\x00" + pwd
    gen = hashlib.sha256(blob).hexdigest()[:32]
    with _GEN_LOCK:
        _GEN_CACHE["value"] = gen
        _GEN_CACHE["at"] = now
        _GEN_CACHE["pwd_stamp"] = pstamp
    return gen


def _tfa_hash(code: str) -> str:
    return hashlib.sha256(("gd2fa:" + code).encode()).hexdigest()


def _session_key(token: str) -> str:
    return hashlib.sha256(("gdsess:" + token).encode("utf-8")).hexdigest()


def _sessions_save_locked(now: float | None = None) -> None:
    now = now if now is not None else time.time()
    for sk in [k for k, rec in _SESSIONS.items() if rec.get("exp", 0.0) <= now]:
        _SESSIONS.pop(sk, None)
    while len(_SESSIONS) > 256:
        oldest = min(_SESSIONS, key=lambda k: _SESSIONS[k].get("exp", 0.0))
        _SESSIONS.pop(oldest, None)
    target = Path(os.getenv("GODNS_WEB_SESSIONS_FILE") or str(WEB_SESSIONS_FILE))
    try:
        if not target.parent.is_dir():
            return
        fd, tmp_str = tempfile.mkstemp(dir=str(target.parent), prefix="." + target.name + ".")
        try:
            os.chmod(tmp_str, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump({"v": 1, "sessions": _SESSIONS}, fh, ensure_ascii=False)
                fh.write("\n")
                fh.flush()
            os.chmod(tmp_str, 0o600)
            os.replace(tmp_str, target)
        except OSError:
            try:
                os.unlink(tmp_str)
            except OSError:
                pass
    except OSError:
        # Unwritable /run in non-root sandbox tests without override -> keep RAM-only safely.
        pass


def _sessions_load(now: float | None = None) -> None:
    now = now if now is not None else time.time()
    target = Path(os.getenv("GODNS_WEB_SESSIONS_FILE") or str(WEB_SESSIONS_FILE))
    try:
        if not target.is_file():
            return
        raw = json.loads(target.read_text(encoding="utf-8", errors="replace"))
    except (OSError, ValueError):
        return
    if not isinstance(raw, dict) or not isinstance(raw.get("sessions"), dict):
        return
    cur_gen = auth_generation(now)
    loaded: dict[str, dict] = {}
    for sk, rec in raw["sessions"].items():
        if not isinstance(sk, str) or len(sk) != 64 or not isinstance(rec, dict):
            continue
        try:
            exp = float(rec.get("exp", 0.0))
        except (TypeError, ValueError):
            continue
        if exp <= now or rec.get("gen") != cur_gen:
            continue
        loaded[sk] = {"exp": exp, "gen": str(rec.get("gen") or ""), "tg": str(rec.get("tg") or "")}
    with _SESSION_LOCK:
        _SESSIONS.clear()
        _SESSIONS.update(loaded)


def _sessions_gc(now: float | None = None) -> None:
    now = now if now is not None else time.time()
    changed = False
    with _SESSION_LOCK:
        for sk in [k for k, rec in _SESSIONS.items() if rec.get("exp", 0.0) <= now]:
            _SESSIONS.pop(sk, None)
            changed = True
        if changed:
            _sessions_save_locked(now)


def session_valid(token: str, now: float | None = None) -> bool:
    if not token:
        return False
    _sessions_gc(now)
    now = now if now is not None else time.time()
    sk = _session_key(token)
    with _SESSION_LOCK:
        rec = _SESSIONS.get(sk)
    if not rec or rec.get("exp", 0.0) <= now:
        return False
    if rec.get("gen") != auth_generation(now):
        # Состав админов или аварийный токен изменились — вкладка гаснет.
        with _SESSION_LOCK:
            _SESSIONS.pop(sk, None)
            _sessions_save_locked(now)
        return False
    tg = rec.get("tg") or ""
    if tg and tg not in _bot_admin_ids():
        with _SESSION_LOCK:
            _SESSIONS.pop(sk, None)
            _sessions_save_locked(now)
        return False
    return True


def session_create(
    now: float | None = None,
    tg_id: str = "",
    ttl_sec: int | None = SESSION_TTL,
    browser_session: bool = False,
) -> str:
    tok = secrets.token_urlsafe(32)
    now = now if now is not None else time.time()
    if browser_session or ttl_sec is None:
        eff_ttl = SESSION_BROWSER_SERVER_TTL
    else:
        eff_ttl = max(SESSION_TTL_MIN, min(SESSION_TTL_MAX, int(ttl_sec)))
    sk = _session_key(tok)
    with _SESSION_LOCK:
        _SESSIONS[sk] = {
            "exp": now + eff_ttl,
            "gen": auth_generation(now),
            "tg": str(tg_id or ""),
        }
        _sessions_save_locked(now)
    return tok


def session_revoke(token: str) -> None:
    if not token:
        return
    sk = _session_key(token)
    with _SESSION_LOCK:
        if _SESSIONS.pop(sk, None) is not None:
            _sessions_save_locked()


_sessions_load()


def ticket_create(now: float | None = None) -> str:
    """Одноразовый короткий пропуск со страницы входа на панель."""
    tok = secrets.token_urlsafe(32)
    now = now if now is not None else time.time()
    with _SESSION_LOCK:
        for old in [t for t, exp in _TICKETS.items() if exp <= now]:
            _TICKETS.pop(old, None)
        _TICKETS[tok] = now + TICKET_TTL
    return tok


def ticket_redeem(token: str, now: float | None = None) -> bool:
    # pop, а не get: билет виден в адресной строке, поэтому годен строго раз.
    if not token:
        return False
    now = now if now is not None else time.time()
    with _SESSION_LOCK:
        exp = _TICKETS.pop(token, None)
    return bool(exp and exp > now)


def _telegram_send(chat_id: str, text: str) -> bool:
    """Код шлёт САМ веб-сервер через Telegram API — не процесс бота.
    Токен уходит в URL запроса к api.telegram.org (стандарт Bot API),
    в argv никаких процессов не попадает."""
    token = _bot_token_from_env()
    if not token:
        return False
    try:
        req = urllib.request.Request(
            f"https://api.telegram.org/bot{token}/sendMessage",
            data=json.dumps({"chat_id": chat_id, "text": text}).encode(),
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=15) as resp:
            return resp.status == 200
    except Exception as exc:
        sys.stderr.write(wt("web_2fa_send_failed", exc) + "\n")
        return False


def tfa_request(client_ip: str, now: float | None = None) -> tuple[bool, str]:
    """Сгенерировать код и отправить его админам в Telegram."""
    admins = _bot_admin_ids()
    if not admins:
        return False, wt("web_2fa_no_bot")
    now = now if now is not None else time.time()
    with _TFA_LOCK:
        # Общая уборка на каждом заходе, а не только для своего адреса:
        # иначе одноразовые адреса копятся вечно.
        for ip in [k for k, v in _TFA_REQUESTS.items()
                   if not v or now - v[-1] >= 3600]:
            _TFA_REQUESTS.pop(ip, None)
        hist = [t for t in _TFA_REQUESTS.get(client_ip, []) if now - t < 3600]
        if hist and now - hist[-1] < TFA_REQUEST_COOLDOWN:
            return False, wt("web_2fa_cooldown",
                             int(TFA_REQUEST_COOLDOWN - (now - hist[-1])))
        if len(hist) >= TFA_REQUESTS_PER_HOUR:
            return False, wt("web_2fa_hourly")
        # Потолок поверх поадресного: смена адреса его не обходит.
        total = sum(len(v) for v in _TFA_REQUESTS.values())
        if total >= TFA_GLOBAL_PER_HOUR:
            return False, wt("web_2fa_hourly")
        # И жёсткий предел на размер словаря — на случай шквала с тысяч
        # адресов быстрее, чем истекает час.
        if client_ip not in _TFA_REQUESTS and len(_TFA_REQUESTS) >= TFA_IPS_MAX:
            return False, wt("web_2fa_hourly")
        code = f"{secrets.randbelow(1000000):06d}"
        _TFA_STATE.update({"hash": _tfa_hash(code), "expires": now + TFA_CODE_TTL,
                           "attempts": 0, "sent_at": now})
        hist.append(now)
        _TFA_REQUESTS[client_ip] = hist
    _ip_line = (wt("web_2fa_msg_ttl") if client_ip in {"127.0.0.1", "::1", "?", ""}
                else wt("web_2fa_msg_ttl_ip", client_ip))
    text = (wt("web_2fa_msg_head", code) + "\n"
            + _ip_line + "\n"
            + wt("web_2fa_msg_tail"))
    # Шлём ВСЕМ админам и считаем успехом, если дошло хоть кому-то: код,
    # ушедший только первому, оставлял бы второго админа без права входа.
    #
    # Параллельно и с ОБЩИМ потолком. Последовательная рассылка держала
    # HTTP-поток до 15 с НА КАЖДОГО админа — а маршрут открыт до
    # аутентификации, и вместе с отсутствием потолка потоков у
    # ThreadingHTTPServer это множитель для забивания сервера. Теперь
    # запрос держится не дольше ~12 с при любом числе админов.
    sent = False
    pool = concurrent.futures.ThreadPoolExecutor(
        max_workers=min(8, len(admins)))
    futs = [pool.submit(_telegram_send, a, text) for a in sorted(admins)]
    try:
        for f in concurrent.futures.as_completed(futs, timeout=12):
            try:
                if f.result():
                    sent = True
            except Exception:
                pass
    except concurrent.futures.TimeoutError:
        pass
    # Не ждём отставших: их потоки сами умрут по таймауту urlopen.
    pool.shutdown(wait=False, cancel_futures=True)
    if not sent:
        with _TFA_LOCK:
            _TFA_STATE.update({"hash": "", "expires": 0.0})
            # Код никому не ушёл — возвращаем квоту: лежащий бот не должен
            # запирать вход на час без единого отправленного кода.
            hist = _TFA_REQUESTS.get(client_ip)
            if hist and now in hist:
                hist.remove(now)
        return False, wt("web_2fa_not_sent")
    return True, wt("web_2fa_sent")


def tfa_verify(code: str, now: float | None = None) -> tuple[bool, str]:
    code = (code or "").strip()
    now = now if now is not None else time.time()
    with _TFA_LOCK:
        st = _TFA_STATE
        if not st["hash"] or st["expires"] <= now:
            return False, wt("web_2fa_expired")
        if st["attempts"] >= TFA_MAX_ATTEMPTS:
            st["hash"] = ""
            return False, wt("web_2fa_too_many")
        st["attempts"] += 1
        if not hmac.compare_digest(_tfa_hash(code).encode("ascii", "ignore"),
                                   str(st["hash"]).encode("ascii", "ignore")):
            left = TFA_MAX_ATTEMPTS - st["attempts"]
            return False, wt("web_2fa_wrong", max(0, left))
        # одноразовый: гасим сразу после успеха
        st["hash"] = ""
        st["expires"] = 0.0
    return True, "ok"


# ═══════════════════════════════════════════════════════════════════════
# Password authentication (scrypt with pbkdf2_hmac fallback) + rate limit
# ═══════════════════════════════════════════════════════════════════════
PASSWORD_LOGIN_DEFAULT = "admin"
PASSWORD_LOGIN_RE = re.compile(r"^[A-Za-z0-9_.-]{3,32}$")
PASSWORD_MIN_LEN = 12
PASSWORD_MAX_LEN = 128
SCRYPT_N, SCRYPT_R, SCRYPT_P = 1 << 14, 8, 1
PASSWORD_DKLEN = 32
SCRYPT_N_RANGE = (1 << 12, 1 << 17)
SCRYPT_MAXMEM = 64 * 1024 * 1024
PBKDF2_ROUNDS = 200_000

PWD_MAX_ATTEMPTS = 5
PWD_WINDOW = 900.0
PWD_IPS_MAX = 512

_PWD_LOCK = threading.Lock()
_PWD_ATTEMPTS: dict[str, list[float]] = {}


def _password_algo() -> str:
    return "scrypt" if hasattr(hashlib, "scrypt") else "pbkdf2"


def _password_derive(password: str, rec: dict[str, Any]) -> str:
    salt = bytes.fromhex(str(rec.get("salt") or ""))
    raw = password.encode("utf-8", "surrogatepass")
    if rec.get("algo") == "scrypt" and hasattr(hashlib, "scrypt"):
        return hashlib.scrypt(
            raw,
            salt=salt,
            n=int(rec.get("n") or SCRYPT_N),
            r=int(rec.get("r") or SCRYPT_R),
            p=int(rec.get("p") or SCRYPT_P),
            dklen=PASSWORD_DKLEN,
            maxmem=SCRYPT_MAXMEM,
        ).hex()
    return hashlib.pbkdf2_hmac(
        "sha256",
        raw,
        salt,
        int(rec.get("rounds") or PBKDF2_ROUNDS),
        dklen=PASSWORD_DKLEN,
    ).hex()


_PWD_DUMMY: dict[str, Any] = {
    "login": "",
    "algo": _password_algo(),
    "salt": secrets.token_bytes(16).hex(),
    "hash": secrets.token_bytes(PASSWORD_DKLEN).hex(),
    **(
        {"n": SCRYPT_N, "r": SCRYPT_R, "p": SCRYPT_P}
        if _password_algo() == "scrypt"
        else {"rounds": PBKDF2_ROUNDS}
    ),
}


def password_record() -> dict[str, Any]:
    """Read and validate password.json record; return {} if unset or malformed."""
    try:
        with PASSWORD_FILE.open("r", encoding="utf-8") as fh:
            rec = json.load(fh)
    except Exception:
        return {}
    if not isinstance(rec, dict):
        return {}
    login = str(rec.get("login") or "")
    algo = str(rec.get("algo") or "")
    salt = str(rec.get("salt") or "")
    digest = str(rec.get("hash") or "")
    if not PASSWORD_LOGIN_RE.fullmatch(login) or algo not in {"scrypt", "pbkdf2"}:
        return {}
    if not re.fullmatch(r"(?:[0-9a-f]{2}){8,64}", salt) or not re.fullmatch(r"(?:[0-9a-f]{2}){16,64}", digest):
        return {}
    out: dict[str, Any] = {
        "login": login,
        "algo": algo,
        "salt": salt,
        "hash": digest,
        "updated": str(rec.get("updated") or ""),
    }
    if algo == "scrypt":
        try:
            n = int(rec.get("n") or SCRYPT_N)
            r = int(rec.get("r") or SCRYPT_R)
            p = int(rec.get("p") or SCRYPT_P)
        except (TypeError, ValueError):
            return {}
        if not (SCRYPT_N_RANGE[0] <= n <= SCRYPT_N_RANGE[1] and 1 <= r <= 32 and 1 <= p <= 16):
            return {}
        out.update({"n": n, "r": r, "p": p})
    else:
        try:
            rounds = int(rec.get("rounds") or PBKDF2_ROUNDS)
        except (TypeError, ValueError):
            return {}
        if not (10_000 <= rounds <= 5_000_000):
            return {}
        out["rounds"] = rounds
    return out


def password_configured() -> bool:
    return bool(password_record())


def password_login() -> str:
    rec = password_record()
    if rec:
        return str(rec["login"])
    cfg_login = cfg("webui_login", PASSWORD_LOGIN_DEFAULT).strip()
    return cfg_login if PASSWORD_LOGIN_RE.fullmatch(cfg_login) else PASSWORD_LOGIN_DEFAULT


def _ensure_private_parent(parent: Path) -> None:
    """Create parent dir as 0700 only when new; never clobber existing 0750 (/etc/godns) or /run."""
    existed = parent.exists()
    parent.mkdir(parents=True, exist_ok=True)
    if existed:
        try:
            st = os.stat(parent)
            if (st.st_mode & 0o077) != 0 or (parent / "tls" / "ip").exists():
                return
        except OSError:
            return
    try:
        os.chmod(parent, 0o700)
    except OSError:
        pass


def _atomic_write_private_json(target: Path, payload: dict[str, Any]) -> None:
    """Write JSON atomically via 0600 temp file + fsync(file & parent dir) + os.replace."""
    _ensure_private_parent(target.parent)
    fd, tmp_str = tempfile.mkstemp(dir=str(target.parent), prefix="." + target.name + ".")
    try:
        os.chmod(tmp_str, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, ensure_ascii=False, indent=2)
            fh.write("\n")
            fh.flush()
            os.fsync(fh.fileno())
        os.chmod(tmp_str, 0o600)
        os.replace(tmp_str, target)
        try:
            dir_fd = os.open(str(target.parent), os.O_RDONLY)
            try:
                os.fsync(dir_fd)
            finally:
                os.close(dir_fd)
        except OSError:
            pass
    except Exception:
        try:
            os.unlink(tmp_str)
        except OSError:
            pass
        raise


def password_set(login: str, password: str) -> dict[str, Any]:
    """Validate and persist scrypt password hash (0600). Plaintext is never stored."""
    clean_login = (login or "").strip() or PASSWORD_LOGIN_DEFAULT
    if not PASSWORD_LOGIN_RE.fullmatch(clean_login):
        raise BadRequest(wt_fb("web_pwd_bad_login"))
    pwd = "" if password is None else str(password)
    if "\x00" in pwd or not (PASSWORD_MIN_LEN <= len(pwd) <= PASSWORD_MAX_LEN):
        raise BadRequest(wt_fb("web_pwd_len", PASSWORD_MIN_LEN, PASSWORD_MAX_LEN))
    try:
        pwd.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise BadRequest(wt_fb("web_pwd_bad_chars")) from exc
    algo = _password_algo()
    rec: dict[str, Any] = {
        "login": clean_login,
        "algo": algo,
        "salt": secrets.token_bytes(16).hex(),
        "updated": utc_now(),
    }
    if algo == "scrypt":
        rec.update({"n": SCRYPT_N, "r": SCRYPT_R, "p": SCRYPT_P})
    else:
        rec["rounds"] = PBKDF2_ROUNDS
    rec["hash"] = _password_derive(pwd, rec)
    _atomic_write_private_json(PASSWORD_FILE, rec)
    _invalidate_auth_gen()
    return {"login": clean_login, "algo": algo, "updated": rec["updated"]}


def password_set_login(login: str) -> dict[str, Any]:
    """Update admin login in password.json while keeping the existing password hash."""
    clean_login = (login or "").strip()
    if not PASSWORD_LOGIN_RE.fullmatch(clean_login):
        raise BadRequest(wt_fb("web_pwd_bad_login"))
    rec = password_record()
    if not rec:
        return {"login": clean_login, "updated": ""}
    rec["login"] = clean_login
    rec["updated"] = utc_now()
    _atomic_write_private_json(PASSWORD_FILE, rec)
    _invalidate_auth_gen()
    return {"login": clean_login, "updated": rec["updated"]}


def password_verify(login: str, password: str) -> bool:
    """Verify login + password in constant-ish time (always running scrypt)."""
    rec = password_record()
    given = str(login or "").strip().encode("utf-8", "ignore")
    known = str(rec.get("login") or "").encode("utf-8", "ignore")
    matched = bool(rec) and hmac.compare_digest(given, known)
    target = rec if matched else _PWD_DUMMY
    try:
        calc = _password_derive(str(password or ""), target)
    except (ValueError, MemoryError):
        return False
    ok = hmac.compare_digest(
        calc.encode("ascii", "ignore"),
        str(target.get("hash") or "").encode("ascii", "ignore"),
    )
    return bool(ok and matched)


def _pwd_bucket(client_ip: str) -> str:
    raw = (client_ip or "").strip().strip("[]").split("%", 1)[0]
    try:
        ip_obj = ipaddress.ip_address(raw)
        if isinstance(ip_obj, ipaddress.IPv6Address):
            if ip_obj.ipv4_mapped is not None:
                return str(ip_obj.ipv4_mapped)
            net = ipaddress.IPv6Network((ip_obj, 64), strict=False)
            return f"{net.network_address}/64"
        return str(ip_obj)
    except ValueError:
        return raw or "?"


def password_attempt_begin(client_ip: str, now: float | None = None) -> tuple[bool, int]:
    """Reserve a password attempt slot BEFORE running scrypt (5 per 15 min per IP)."""
    now = now if now is not None else time.time()
    bucket = _pwd_bucket(client_ip)
    with _PWD_LOCK:
        for b in [
            k for k, v in _PWD_ATTEMPTS.items()
            if not v or (now - v[-1]) >= PWD_WINDOW
        ]:
            _PWD_ATTEMPTS.pop(b, None)
        hist = [t for t in _PWD_ATTEMPTS.get(bucket, []) if (now - t) < PWD_WINDOW]
        if len(hist) >= PWD_MAX_ATTEMPTS:
            _PWD_ATTEMPTS[bucket] = hist
            wait = max(1, int(PWD_WINDOW - (now - hist[-PWD_MAX_ATTEMPTS])))
            return False, wait
        if bucket not in _PWD_ATTEMPTS and len(_PWD_ATTEMPTS) >= PWD_IPS_MAX:
            return False, int(PWD_WINDOW)
        hist.append(now)
        _PWD_ATTEMPTS[bucket] = hist
        return True, 0


def password_attempts_clear(client_ip: str) -> None:
    bucket = _pwd_bucket(client_ip)
    with _PWD_LOCK:
        _PWD_ATTEMPTS.pop(bucket, None)


# ═══════════════════════════════════════════════════════════════════════
# Server-persisted UI Appearance (${GODNS_ETC}/webui/appearance.json, 0600)
# ═══════════════════════════════════════════════════════════════════════
APPEARANCE_ENUMS: dict[str, tuple[str, ...]] = {
    "theme": ("system", "light", "dark", "telegram"),
    "accent": ("dns", "ga", "blue", "sky", "lavender", "mint", "coral", "graphite", "custom"),
    "tint": ("neutral", "warm", "cool"),
    "density": ("min", "balanced", "detailed"),
    "btn": ("pill", "round"),
    "cards": ("shadow", "border", "flat"),
    "fs": ("s", "m", "l"),
    "nav": ("full", "icons", "top"),
}
APPEARANCE_INTS: dict[str, tuple[int, int]] = {
    "hue": (0, 359),
    "radius": (0, 16),
}
APPEARANCE_BOOLS: tuple[str, ...] = ("vibrant", "motion")
APPEARANCE_DEFAULTS: dict[str, Any] = {
    "theme": "system",
    "accent": "dns",
    "hue": 205,
    "tint": "neutral",
    "density": "detailed",
    "btn": "pill",
    "cards": "shadow",
    "fs": "m",
    "radius": 10,
    "vibrant": False,
    "motion": True,
    "nav": "full",
}


def appearance_clean(raw: Any, base: dict[str, Any] | None = None) -> dict[str, Any] | None:
    if not isinstance(raw, dict) or len(raw) > 32:
        return None
    out = dict(base if base is not None else APPEARANCE_DEFAULTS)
    for key, value in raw.items():
        if key in APPEARANCE_ENUMS:
            if not isinstance(value, str) or value not in APPEARANCE_ENUMS[key]:
                return None
        elif key in APPEARANCE_INTS:
            lo, hi = APPEARANCE_INTS[key]
            if isinstance(value, bool) or not isinstance(value, int) or not (lo <= value <= hi):
                return None
        elif key in APPEARANCE_BOOLS:
            if not isinstance(value, bool):
                return None
        else:
            return None
        out[key] = value
    return out


def appearance_get() -> dict[str, Any]:
    try:
        raw = json.loads(APPEARANCE_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return dict(APPEARANCE_DEFAULTS)
    if isinstance(raw, dict) and isinstance(raw.get("appearance"), dict):
        cleaned = appearance_clean(raw["appearance"])
    else:
        cleaned = appearance_clean(raw)
    return cleaned if cleaned is not None else dict(APPEARANCE_DEFAULTS)


def appearance_write(patch: Any) -> dict[str, Any]:
    target = patch.get("appearance") if (isinstance(patch, dict) and "appearance" in patch and len(patch) == 1) else patch
    cleaned = appearance_clean(target, base=appearance_get())
    if cleaned is None:
        raise BadRequest(wt_fb("web_appearance_bad"))
    _atomic_write_private_json(
        APPEARANCE_FILE,
        {"schema": 1, "appearance": cleaned, "updated": utc_now()},
    )
    invalidate_html_cache()
    return cleaned


# ═══════════════════════════════════════════════════════════════════════
# Токен аварийного входа (SSH-туннель). Файл 0600, каталог 0700.
# ═══════════════════════════════════════════════════════════════════════
_TOKEN_LOCK = threading.Lock()
_ADMIN_TOKEN: str | None = None


def _read_token_file() -> str:
    try:
        raw = TOKEN_FILE.read_text(encoding="utf-8").strip()
    except OSError:
        return ""
    return raw if TOKEN_RE.match(raw) else ""


def _create_token_file() -> str:
    token = secrets.token_urlsafe(32)
    try:
        TOKEN_FILE.parent.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(TOKEN_FILE.parent, 0o700)
        except OSError:
            pass
        fd = os.open(str(TOKEN_FILE), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(token + "\n")
        os.chmod(TOKEN_FILE, 0o600)
    except OSError as exc:  # pragma: no cover — зависит от ФС
        print(wt("web_token_save_failed", TOKEN_FILE, exc), flush=True)
    return token


def admin_token() -> str:
    global _ADMIN_TOKEN
    with _TOKEN_LOCK:
        if _ADMIN_TOKEN:
            return _ADMIN_TOKEN
        _ADMIN_TOKEN = _read_token_file() or _create_token_file()
        return _ADMIN_TOKEN


# ═══════════════════════════════════════════════════════════════════════
# Защита от DNS-rebinding: страница на чужом origin может резолвить своё
# имя в наш адрес и ходить в панель через туннель оператора или напрямую.
# Пускаем только настоящие loopback-имена и наш собственный домен.
# ═══════════════════════════════════════════════════════════════════════
LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "[::1]", "::1"}


def host_name_only(raw: str) -> str:
    value = raw.strip().lower()
    if value.startswith("["):
        end = value.find("]")
        return value[:end + 1] if end > 0 else value
    if value.count(":") == 1:
        return value.split(":", 1)[0]
    return value


def _is_ip_literal(value: str) -> bool:
    s = (value or "").strip().strip("[]")
    if not s:
        return False
    try:
        ipaddress.ip_address(s)
        return True
    except ValueError:
        return False


_HOST_IPS_LOCK = threading.Lock()
_HOST_IPS_CACHE: tuple[float, dict[str, list[str]]] = (0.0, {"v4": [], "v6": []})
HOST_IPS_TTL = 30.0


def invalidate_host_ips_cache() -> None:
    global _HOST_IPS_CACHE
    with _HOST_IPS_LOCK:
        _HOST_IPS_CACHE = (0.0, {"v4": [], "v6": []})


def discover_host_ips() -> dict[str, list[str]]:
    """Return local/public global IPv4 & IPv6 addresses without external network I/O (cached 30s)."""
    global _HOST_IPS_CACHE
    env_override = os.getenv("GODNS_PUBLIC_IPS", "").strip()
    if env_override:
        v4_o: list[str] = []
        v6_o: list[str] = []
        for tok in re.split(r"[\s,]+", env_override):
            tok = tok.strip().strip("[]")
            if not tok:
                continue
            try:
                ip_obj = ipaddress.ip_address(tok)
                if isinstance(ip_obj, ipaddress.IPv6Address):
                    if str(ip_obj) not in v6_o:
                        v6_o.append(str(ip_obj))
                elif str(ip_obj) not in v4_o:
                    v4_o.append(str(ip_obj))
            except ValueError:
                continue
        return {"v4": v4_o, "v6": v6_o}

    now = time.monotonic()
    with _HOST_IPS_LOCK:
        if _HOST_IPS_CACHE[0] > 0 and (now - _HOST_IPS_CACHE[0]) < HOST_IPS_TTL:
            return {"v4": list(_HOST_IPS_CACHE[1]["v4"]), "v6": list(_HOST_IPS_CACHE[1]["v6"])}

    v4: list[str] = []
    v6: list[str] = []

    def _add(raw_ip: str) -> None:
        s = (raw_ip or "").strip().strip("[]").split("/", 1)[0]
        if not s or s.lower() in {"all", "none", "off", "*", "0.0.0.0", "::"}:
            return
        try:
            ip_obj = ipaddress.ip_address(s)
        except ValueError:
            return
        if ip_obj.is_loopback or ip_obj.is_link_local or ip_obj.is_unspecified:
            return
        norm = str(ip_obj)
        if isinstance(ip_obj, ipaddress.IPv6Address):
            if norm not in v6:
                v6.append(norm)
        elif norm not in v4:
            v4.append(norm)

    for key in ("cert_host", "bind_ip", "bind_ip6", "webui_bind_ip"):
        _add(cfg(key, ""))

    if shutil.which("ip"):
        rc, out, _ = run(["ip", "-o", "addr", "show", "scope", "global"], timeout=3)
        if rc == 0 and out:
            for line in out.splitlines():
                m = re.search(r"\binet6?\s+([0-9A-Fa-f:.]+)(?:/\d+)?", line)
                if m:
                    _add(m.group(1))

    res = {"v4": v4, "v6": v6}
    with _HOST_IPS_LOCK:
        _HOST_IPS_CACHE = (now, {"v4": list(v4), "v6": list(v6)})
    return res


def allowed_hosts() -> set[str]:
    hosts = set(LOOPBACK_HOSTS)
    dom = cfg("domain").strip().lower().rstrip(".")
    if dom:
        hosts.add(dom)
    ch = cfg("cert_host").strip().lower().strip("[]")
    if ch:
        hosts.add(ch)
        if ":" in ch:
            hosts.add(f"[{ch}]")
    for raw_bind in (
        effective_webui_bind_ip(),
        _norm_bind_ip4(cfg("bind_ip", "")),
        _norm_bind_ip6(cfg("bind_ip6", ""), cfg("bind_ip", "")),
    ):
        if raw_bind and raw_bind not in {"none", "all"}:
            try:
                ip_obj = ipaddress.ip_address(raw_bind)
                if not ip_obj.is_unspecified:
                    low = str(ip_obj).lower()
                    hosts.add(low)
                    if isinstance(ip_obj, ipaddress.IPv6Address):
                        hosts.add(f"[{low}]")
            except ValueError:
                pass
    hips = discover_host_ips()
    for ip4 in hips["v4"]:
        hosts.add(ip4.lower())
    for ip6 in hips["v6"]:
        low = ip6.lower()
        hosts.add(low)
        hosts.add(f"[{low}]")
    try:
        sa = _setup_api()
        doc = sa.load_state(_SELF_MOD)
        if doc.get("status") == "active":
            chk = str((doc.get("answers") or {}).get("domain_checked") or "").strip().lower().rstrip(".")
            if chk:
                hosts.add(chk)
    except Exception:
        pass
    return hosts


# ═══════════════════════════════════════════════════════════════════════
# Login page (HeroUI v3 OKLCH design system matching styles.css, saved
# appearance theme/accent/tint/radius, Light/Dark & RU/EN live toggles,
# #tgWebAppData auto-login, adaptive Password / Telegram tabs)
# ═══════════════════════════════════════════════════════════════════════
_LOGIN_ACCENTS: dict[str, dict[str, tuple[str, str]]] = {
    "light": {
        "dns": ("oklch(0.48 0.145 232)", "oklch(0.9911 0 0)"),
        "ga": ("oklch(0.47 0.13 222)", "oklch(0.9911 0 0)"),
        "blue": ("oklch(0.49 0.195 253.83)", "oklch(0.9911 0 0)"),
        "sky": ("oklch(0.47 0.13 228)", "oklch(0.9911 0 0)"),
        "lavender": ("oklch(0.49 0.19 293)", "oklch(0.9911 0 0)"),
        "mint": ("oklch(0.46 0.125 163)", "oklch(0.9911 0 0)"),
        "coral": ("oklch(0.50 0.185 33)", "oklch(0.9911 0 0)"),
        "graphite": ("oklch(0.24 0.006 286)", "oklch(0.9911 0 0)"),
    },
    "dark": {
        "dns": ("oklch(0.64 0.145 232)", "oklch(0.14 0.01 232)"),
        "ga": ("oklch(0.64 0.13 222)", "oklch(0.14 0.01 222)"),
        "blue": ("oklch(0.68 0.175 253.83)", "oklch(0.14 0.01 253.83)"),
        "sky": ("oklch(0.72 0.13 228)", "oklch(0.2103 0.0059 285.89)"),
        "lavender": ("oklch(0.66 0.18 293)", "oklch(0.14 0.01 293)"),
        "mint": ("oklch(0.74 0.15 163)", "oklch(0.2103 0.0059 285.89)"),
        "coral": ("oklch(0.68 0.18 33)", "oklch(0.14 0.01 33)"),
        "graphite": ("oklch(0.95 0 0)", "oklch(0.2103 0.0059 285.89)"),
    },
}

_LOGIN_TABS_HTML = r"""<div class="tabs" role="tablist">
    <button type="button" class="tab is-active" id="tab-pwd" role="tab" aria-selected="true" data-i18n="tab_pwd">{{web_login_tab_pwd}}</button>
    <button type="button" class="tab" id="tab-tfa" role="tab" aria-selected="false" data-i18n="tab_tfa">{{web_login_tab_tfa}}</button>
  </div>"""

_LOGIN_TTL_HTML = r"""<div class="ttl-wrap">
      <div class="ttl-lbl" data-i18n="ttl_lbl">{{web_login_ttl_lbl}}</div>
      <div class="ttl-seg" role="radiogroup" data-i18n-aria="ttl_lbl" aria-label="{{web_login_ttl_lbl}}">
        <button type="button" class="ttl-pill" data-ttl="session" aria-pressed="false" data-i18n="ttl_session" data-i18n-title="ttl_session_tip" title="{{web_login_ttl_session_tip}}">{{web_login_ttl_session}}</button>
        <button type="button" class="ttl-pill" data-ttl="12h" aria-pressed="false" data-i18n="ttl_12h">{{web_login_ttl_12h}}</button>
        <button type="button" class="ttl-pill" data-ttl="7d" aria-pressed="false" data-i18n="ttl_7d">{{web_login_ttl_7d}}</button>
        <button type="button" class="ttl-pill is-active" data-ttl="30d" aria-pressed="true" data-i18n="ttl_30d">{{web_login_ttl_30d}}</button>
        <button type="button" class="ttl-pill" data-ttl="90d" aria-pressed="false" data-i18n="ttl_90d">{{web_login_ttl_90d}}</button>
      </div>
    </div>"""

_LOGIN_PWD_PANE_HTML = r"""<div class="pane" id="pane-pwd"__LG_PWD_HIDDEN__>
    <label class="field">
      <span data-i18n="lbl_login">{{web_login_lbl_login}}</span>
      <input id="login" type="text" autocomplete="username" autocapitalize="none" spellcheck="false" data-i18n-ph="ph_login" placeholder="{{web_login_ph_login}}">
    </label>
    <label class="field">
      <span data-i18n="lbl_pass">{{web_login_lbl_pass}}</span>
      <input id="pass" type="password" autocomplete="current-password" data-i18n-ph="ph_pass" placeholder="{{web_login_ph_pass}}">
    </label>
    __LG_TTL__
    <button id="pgo" class="btn-primary" type="button" data-i18n="go">{{web_login_go}}</button>
  </div>""".replace("__LG_TTL__", _LOGIN_TTL_HTML)

_LOGIN_TFA_PANE_HTML = r"""<div class="pane" id="pane-tfa"__LG_TFA_HIDDEN__>
    <button id="req" class="btn-secondary" type="button" data-i18n="send">{{web_login_send}}</button>
    <div style="height:10px"></div>
    <input id="code" class="otp-input" inputmode="numeric" autocomplete="one-time-code" maxlength="6" placeholder="000000">
    __LG_TTL__
    <button id="go" class="btn-primary" type="button" data-i18n="go">{{web_login_go}}</button>
  </div>""".replace("__LG_TTL__", _LOGIN_TTL_HTML)

LOGIN_PAGE_HTML = r"""<!doctype html>
<html lang="{{__lang__}}" data-theme="__LG_THEME__" data-tint="__LG_TINT__" data-btn="__LG_BTN__" data-cards="__LG_CARDS__" style="--radius:__LG_RADIUS__px;--accent:__LG_ACCENT_L__;--accent-dark:__LG_ACCENT_D__;--accent-fg:__LG_ACCENT_FG_L__;--accent-fg-dark:__LG_ACCENT_FG_D__"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<meta name="color-scheme" content="light dark">
<title>{{web_login_title}}</title>
<meta name="robots" content="noindex, nofollow">
<link rel="icon" type="image/svg+xml" href="./favicon.svg">
<style>
 :root{
   --font:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,'Helvetica Neue',Arial,sans-serif;
   --mono:ui-monospace,SFMono-Regular,Menlo,Consolas,'Liberation Mono',monospace;
   --snow:oklch(.9911 0 0);--eclipse:oklch(.2103 .0059 285.89);
   --r-field:calc(var(--radius,10px) * 1.4);--r-card:calc(var(--radius,10px) * 2.4);
   --r-btn:9999px;
   --bg:oklch(.9702 0 0);--card:oklch(100% 0 0);--surface:oklch(.9524 .0013 286.37);
   --default:oklch(94% .001 286.375);--line:oklch(90% .004 286.32);--line-hi:oklch(84% .006 286.32);
   --fg:var(--eclipse);--hi:var(--eclipse);--dim:oklch(.44 .014 285.94);
   --act:var(--accent);--act-fg:var(--accent-fg);
   --ok:oklch(.52 .16 150.81);--bad:oklch(.54 .21 25.74);
   --shadow:0 2px 6px rgba(0,0,0,.04),0 16px 40px -12px rgba(15,23,42,.12);
   --field-shadow:0 1px 2px rgba(0,0,0,.05),0 0 0 1px var(--line) inset;
 }
 :root[data-btn="round"]{--r-btn:var(--r-field)}
 :root[data-tint="warm"]{--bg:oklch(.966 .008 80);--surface:oklch(.948 .009 80);--default:oklch(.935 .009 80);--line:oklch(.9 .012 80)}
 :root[data-tint="cool"]{--bg:oklch(.966 .007 255);--surface:oklch(.948 .008 255);--default:oklch(.935 .008 255);--line:oklch(.9 .011 255)}
 :root[data-theme="dark"]{
   color-scheme:dark;
   --bg:oklch(12% .005 285.823);--card:oklch(.2103 .0059 285.89);--surface:oklch(.257 .0037 286.14);
   --default:oklch(27.4% .006 286.033);--line:oklch(28% .006 286.033);--line-hi:oklch(35% .008 286.033);
   --fg:var(--snow);--hi:var(--snow);--dim:oklch(75% .015 286.067);
   --act:var(--accent-dark);--act-fg:var(--accent-fg-dark);
   --ok:oklch(.76 .16 150.81);--bad:oklch(.72 .18 24.63);
   --shadow:0 0 0 1px rgba(255,255,255,.08) inset,0 24px 56px -12px rgba(0,0,0,.6);
   --field-shadow:0 0 0 1px oklch(32% .006 286) inset;
 }
 :root[data-theme="dark"][data-tint="warm"]{--bg:oklch(.135 .006 70);--card:oklch(.212 .008 70);--surface:oklch(.255 .008 70);--default:oklch(.272 .008 70);--line:oklch(.29 .009 70)}
 :root[data-theme="dark"][data-tint="cool"]{--bg:oklch(.13 .012 255);--card:oklch(.205 .015 255);--surface:oklch(.25 .015 255);--default:oklch(.268 .015 255);--line:oklch(.29 .016 255)}
 :root[data-cards="border"] .card{box-shadow:none;border-color:var(--line)}
 :root[data-cards="flat"] .card{box-shadow:none;border-color:transparent;background:var(--surface)}
 *,*::before,*::after{box-sizing:border-box}
 body{background:var(--bg);color:var(--fg);font:400 14px/1.5 var(--font);-webkit-font-smoothing:antialiased;
      display:flex;min-height:100vh;min-height:100dvh;align-items:center;justify-content:center;margin:0;padding:16px}
 .card{background:var(--card);border:1px solid var(--line);border-radius:var(--r-card);
       box-shadow:var(--shadow);padding:26px;max-width:416px;width:100%}
 .top{display:flex;align-items:center;justify-content:space-between;gap:10px;margin-bottom:12px}
 .brand{display:flex;align-items:center;gap:10px;min-width:0;flex:1 1 auto}
 .brand-badge{width:34px;height:34px;flex:none;border-radius:10px;
              background:linear-gradient(135deg,var(--act),color-mix(in oklab,var(--act) 72%,#000 28%));
              color:var(--act-fg);display:inline-grid;place-items:center;font:800 11px/1 var(--font);letter-spacing:-.02em}
 .brand-txt{display:flex;flex-direction:column;gap:1px;min-width:0}
 h1{font:600 16px/1.2 var(--font);margin:0;color:var(--hi);letter-spacing:-.015em;white-space:nowrap}
 .brand-sub{font:500 12px/1.25 var(--font);color:var(--dim);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
 .ctrls{display:inline-flex;align-items:center;gap:6px;flex:none}
 .icbtn{width:34px;height:34px;border:0;border-radius:var(--r-btn);background:var(--default);color:var(--fg);
        display:inline-grid;place-items:center;cursor:pointer;padding:0;transition:background .15s}
 .icbtn:hover{background:color-mix(in oklab,var(--default) 88%,var(--fg) 12%)}
 .langseg{display:inline-flex;padding:3px;border-radius:var(--r-btn);background:var(--default)}
 .langseg>button{min-width:30px;height:28px;padding:0 7px;border:0;border-radius:var(--r-btn);background:transparent;
                 color:var(--dim);font:600 11.5px/1 var(--font);cursor:pointer;transition:background .15s,color .15s}
 .langseg>button[aria-pressed="true"]{background:var(--card);color:var(--hi);box-shadow:0 1px 2px rgba(0,0,0,.1)}
 .sub{color:var(--dim);font-size:13px;line-height:1.45;margin:0 0 18px}
 .tabs{display:grid;grid-template-columns:1fr 1fr;gap:4px;background:var(--default);
       border-radius:var(--r-btn);padding:4px;margin-bottom:16px}
 .tab{border:0;background:transparent;color:var(--dim);font:500 13px/1.2 var(--font);
      height:34px;padding:0 10px;border-radius:var(--r-btn);cursor:pointer;transition:background .15s,color .15s}
 .tab.is-active{background:var(--card);color:var(--hi);box-shadow:0 1px 3px rgba(0,0,0,.1)}
 .field{display:block;margin-bottom:12px}
 .field span{display:block;font:500 13px/1.3 var(--font);color:var(--dim);margin-bottom:6px}
 input{width:100%;height:42px;background:var(--card);border:0;box-shadow:var(--field-shadow);
       color:var(--hi);border-radius:var(--r-field);padding:0 13px;font:400 14px/1.2 var(--font);outline:none;transition:box-shadow .15s}
 input:focus,input:focus-visible{box-shadow:0 0 0 2px var(--act)}
 input::placeholder{color:var(--dim);opacity:.78}
 .otp-input{font:700 20px/1 var(--mono);font-variant-numeric:tabular-nums;letter-spacing:6px;text-indent:6px;text-align:center;height:46px}
 .ttl-wrap{margin:10px 0 6px}
 .ttl-lbl{font:500 12.5px/1.3 var(--font);color:var(--dim);margin-bottom:6px}
 .ttl-seg{display:grid;grid-template-columns:minmax(0,1.35fr) repeat(4,minmax(0,1fr));align-items:center;gap:3px;
          background:var(--default);border-radius:var(--r-btn);padding:3px}
 .ttl-pill{border:0;background:transparent;color:var(--dim);font:500 12px/1 var(--font);
           display:inline-flex;align-items:center;justify-content:center;
           height:30px;padding:0 4px;min-width:0;border-radius:var(--r-btn);cursor:pointer;
           white-space:nowrap;overflow:hidden;text-overflow:ellipsis;
           font-variant-numeric:tabular-nums;transition:background .15s,color .15s,box-shadow .15s}
 .ttl-pill:hover{color:var(--hi)}
 .ttl-pill.is-active,.ttl-pill[aria-pressed="true"]{background:var(--card);color:var(--hi);
           font-weight:600;box-shadow:0 1px 3px rgba(0,0,0,.12)}
 button.btn-primary,button.btn-secondary{width:100%;height:42px;margin-top:8px;border-radius:var(--r-btn);padding:0 16px;
       font:500 14px/1.2 var(--font);cursor:pointer;transition:background .15s,transform .12s,opacity .15s}
 button.btn-primary:active,button.btn-secondary:active{transform:scale(.98)}
 button[disabled]{opacity:.55;cursor:not-allowed;transform:none}
 .btn-primary{background:var(--act);color:var(--act-fg);border:0}
 .btn-primary:hover:not([disabled]){background:color-mix(in oklab,var(--act) 90%,var(--act-fg) 10%)}
 .btn-secondary{background:var(--default);color:var(--hi);border:0}
 .btn-secondary:hover:not([disabled]){background:color-mix(in oklab,var(--default) 90%,var(--fg) 10%)}
 :focus-visible{outline:2px solid var(--act);outline-offset:2px}
 .ttl-pill:focus-visible,.tab:focus-visible,.langseg>button:focus-visible,.icbtn:focus-visible{position:relative;z-index:1}
 .msg{margin-top:14px;font-size:13px;min-height:19px;line-height:1.45;font-variant-numeric:tabular-nums}
 .err{color:var(--bad)} .ok{color:var(--ok)}
 @media (max-width:699.98px){
   input{font-size:16px;height:44px}
   .ttl-pill{height:34px;font-size:11.5px}
   button.btn-primary,button.btn-secondary{height:44px}
 }
 @media (max-width:420px){
   body{padding:12px}
   .card{padding:20px 18px}
   .top{gap:8px}
   .ttl-seg{gap:2px}
   .ttl-pill{font-size:11.5px;padding:0 3px}
 }
</style>
<script>
(function(){
  var r=document.documentElement;
  try{
    var ls=JSON.parse(localStorage.getItem('godns-appearance-v1')||'null');
    var th=(ls&&ls.theme)||r.getAttribute('data-theme')||'system';
    if(th==='system'||th==='telegram') th=matchMedia('(prefers-color-scheme:dark)').matches?'dark':'light';
    r.setAttribute('data-theme',th==='dark'?'dark':'light');
    if(ls&&ls.tint) r.setAttribute('data-tint',ls.tint);
    if(ls&&ls.btn) r.setAttribute('data-btn',ls.btn);
    if(ls&&ls.cards) r.setAttribute('data-cards',ls.cards);
    if(ls){
      var rad=parseInt(ls.radius,10);
      if(!isNaN(rad)&&rad>=0&&rad<=16) r.style.setProperty('--radius',rad+'px');
      var h=parseInt(ls.hue,10);
      h=Math.max(0,Math.min(359,isNaN(h)?205:h));
      var W='oklch(0.9911 0 0)',E='oklch(0.2103 0.0059 285.89)',D='oklch(0.14 0.01 286)';
      var AL={dns:['oklch(0.48 0.145 232)',W],ga:['oklch(0.47 0.13 222)',W],blue:['oklch(0.49 0.195 253.83)',W],sky:['oklch(0.47 0.13 228)',W],lavender:['oklch(0.49 0.19 293)',W],mint:['oklch(0.46 0.125 163)',W],coral:['oklch(0.50 0.185 33)',W],graphite:['oklch(0.24 0.006 286)',W],custom:['oklch(0.48 0.155 '+h+')',W]};
      var AD={dns:['oklch(0.64 0.145 232)',D],ga:['oklch(0.64 0.13 222)',D],blue:['oklch(0.68 0.175 253.83)',D],sky:['oklch(0.72 0.13 228)',E],lavender:['oklch(0.66 0.18 293)',D],mint:['oklch(0.74 0.15 163)',E],coral:['oklch(0.68 0.18 33)',D],graphite:['oklch(0.95 0 0)',E],custom:['oklch(0.66 0.16 '+h+')',D]};
      if(ls.accent&&AL[ls.accent]){
        r.style.setProperty('--accent',AL[ls.accent][0]);
        r.style.setProperty('--accent-fg',AL[ls.accent][1]);
        r.style.setProperty('--accent-dark',AD[ls.accent][0]);
        r.style.setProperty('--accent-fg-dark',AD[ls.accent][1]);
      }
    }
  }catch(e){
    if(r.getAttribute('data-theme')==='system')
      r.setAttribute('data-theme',matchMedia('(prefers-color-scheme:dark)').matches?'dark':'light');
  }
}());
</script>
</head><body>
<div class="card">
  <div class="top">
    <div class="brand">
      <span class="brand-badge" aria-hidden="true">DNS</span>
      <div class="brand-txt">
        <h1>goDNS pro</h1>
        <span class="brand-sub" data-i18n="panel">{{ui_title_panel}}</span>
      </div>
    </div>
    <div class="ctrls">
      <button type="button" class="icbtn" id="thBtn" data-i18n-aria="theme" aria-label="{{ui_lk_theme}}" title="{{ui_lk_theme}}">
        <svg id="thSvg" width="16" height="16" viewBox="0 0 16 16" fill="currentColor" aria-hidden="true"></svg>
      </button>
      <div class="langseg" role="group" aria-label="Language">
        <button type="button" id="lgRu" aria-pressed="false">RU</button>
        <button type="button" id="lgEn" aria-pressed="false">EN</button>
      </div>
    </div>
  </div>
  <p class="sub" id="sub" data-i18n="sub">__LG_SUB__</p>
  __LG_TABS__
  __LG_PANES__
  <div class="msg" id="msg" role="status" aria-live="polite"></div>
</div>
<script>
const LGD=__LG_DICT__;
let lgLang=(function(){
  try{const s=localStorage.getItem('godns-lang');if(s==='ru'||s==='en')return s;}catch(e){}
  return document.documentElement.lang==='en'?'en':'ru';
}());
const tLg=(k)=>((LGD[lgLang]&&LGD[lgLang][k])||(LGD.ru&&LGD.ru[k])||'');
function paintLang(code,persist){
  lgLang=code==='en'?'en':'ru';
  document.documentElement.lang=lgLang;
  if(persist){try{localStorage.setItem('godns-lang',lgLang);}catch(e){}}
  document.title=tLg('title')||document.title;
  document.querySelectorAll('[data-i18n]').forEach(el=>{const v=tLg(el.dataset.i18n);if(v)el.textContent=v;});
  document.querySelectorAll('[data-i18n-ph]').forEach(el=>{const v=tLg(el.dataset.i18nPh);if(v)el.placeholder=v;});
  document.querySelectorAll('[data-i18n-aria]').forEach(el=>{const v=tLg(el.dataset.i18nAria);if(v){el.setAttribute('aria-label',v);if(!el.dataset.i18nTitle)el.title=v;}});
  document.querySelectorAll('[data-i18n-title]').forEach(el=>{const v=tLg(el.dataset.i18nTitle);if(v)el.title=v;});
  const ruB=document.getElementById('lgRu'),enB=document.getElementById('lgEn');
  if(ruB)ruB.setAttribute('aria-pressed',String(lgLang==='ru'));
  if(enB)enB.setAttribute('aria-pressed',String(lgLang==='en'));
}
const SUN='<path fill-rule="evenodd" d="M8 3a.75.75 0 0 1-.75-.75V.75a.75.75 0 0 1 1.5 0v1.5A.75.75 0 0 1 8 3m0 7.5a2.5 2.5 0 1 0 0-5a2.5 2.5 0 0 0 0 5M8 12a4 4 0 1 0 0-8a4 4 0 0 0 0 8m-.75 3.25a.75.75 0 0 0 1.5 0v-1.5a.75.75 0 0 0-1.5 0zM13 8a.75.75 0 0 1 .75-.75h1.5a.75.75 0 0 1 0 1.5h-1.5A.75.75 0 0 1 13 8M.75 7.25a.75.75 0 0 0 0 1.5h1.5a.75.75 0 0 0 0-1.5zm10.786-2.786a.75.75 0 0 1 0-1.06l1.06-1.06a.75.75 0 0 1 1.06 1.06l-1.06 1.06a.75.75 0 0 1-1.06 0m-9.193 8.132a.75.75 0 0 0 1.06 1.06l1.062-1.06a.75.75 0 0 0-1.061-1.06zm9.193-1.06a.75.75 0 0 1 1.06 0l1.06 1.06a.75.75 0 0 1-1.06 1.06l-1.06-1.06a.75.75 0 0 1 0-1.06M3.404 2.343a.75.75 0 0 0-1.06 1.06l1.06 1.061a.75.75 0 1 0 1.06-1.06z" clip-rule="evenodd"/>';
const MOON='<path fill-rule="evenodd" d="M8 13.5a5.5 5.5 0 0 0 2.263-10.514a5.5 5.5 0 0 1-7.278 7.278A5.5 5.5 0 0 0 8 13.5M1.045 8.795a7.001 7.001 0 1 0 7.75-7.75l-.028-.003A7 7 0 0 0 8 1c-.527 0-.59.842-.185 1.18a4 4 0 0 1 .342.322A4 4 0 1 1 2.18 7.814C1.842 7.41 1 7.474 1 8a7 7 0 0 0 .045.794" clip-rule="evenodd"/>';
function paintTheme(){
  const dk=document.documentElement.getAttribute('data-theme')==='dark';
  const s=document.getElementById('thSvg');if(s)s.innerHTML=dk?SUN:MOON;
}
paintTheme();
paintLang(lgLang,false);
const thBtn=document.getElementById('thBtn');
if(thBtn)thBtn.onclick=()=>{
  const next=document.documentElement.getAttribute('data-theme')==='dark'?'light':'dark';
  document.documentElement.setAttribute('data-theme',next);
  try{
    const cur=JSON.parse(localStorage.getItem('godns-appearance-v1')||'{}')||{};
    cur.theme=next;
    localStorage.setItem('godns-appearance-v1',JSON.stringify(cur));
  }catch(e){}
  paintTheme();
};
const lgRu=document.getElementById('lgRu'),lgEn=document.getElementById('lgEn');
if(lgRu)lgRu.onclick=()=>paintLang('ru',true);
if(lgEn)lgEn.onclick=()=>paintLang('en',true);
const msg=document.getElementById('msg');
function show(t,cls){msg.textContent=t||'';msg.className='msg '+(cls||'');}
const TTL_ALLOWED=['session','12h','7d','30d','90d'];
let curTtl=(function(){
  try{const s=localStorage.getItem('godns-login-ttl');if(s&&TTL_ALLOWED.includes(s))return s;}catch(e){}
  return '30d';
}());
function paintTtl(val,persist){
  curTtl=TTL_ALLOWED.includes(val)?val:'30d';
  if(persist){try{localStorage.setItem('godns-login-ttl',curTtl);}catch(e){}}
  document.querySelectorAll('.ttl-pill[data-ttl]').forEach(btn=>{
    const on=btn.dataset.ttl===curTtl;
    btn.classList.toggle('is-active',on);
    btn.setAttribute('aria-pressed',String(on));
  });
}
paintTtl(curTtl,false);
document.querySelectorAll('.ttl-pill[data-ttl]').forEach(btn=>{
  btn.onclick=()=>paintTtl(btn.dataset.ttl,true);
});
const BASE=(!location.pathname.endsWith('/')&&!/\.[a-z0-9]+$/i.test(location.pathname))?location.pathname:location.pathname.replace(/\/[^/]*$/,'').replace(/\/$/,'');
async function post(url,body){
  const r=await fetch(BASE+url,{method:'POST',headers:{'Content-Type':'application/json',
    'X-GoDNS-Admin':'1'},body:JSON.stringify(body||{})});
  return r.json().catch(()=>({ok:false,error:tLg('badjson')}));
}
function extractTgInitData(){
  try{
    let foundInit='';
    const sources=[location.hash.replace(/^#/,''),location.search.replace(/^\?/,'')];
    for(const src of sources){
      if(!src)continue;
      for(const part of src.split('&')){
        const eq=part.indexOf('=');
        if(eq<=0)continue;
        const k=part.slice(0,eq),val=decodeURIComponent(part.slice(eq+1));
        if(k==='tgWebAppData'&&val&&!foundInit){
          foundInit=val;
          try{sessionStorage.setItem('godns-tg-init',val);}catch(e){}
        }else if(k==='tgWebAppThemeParams'&&val){
          try{sessionStorage.setItem('godns-tg-theme-params',val);}catch(e){}
        }
      }
    }
    if(foundInit)return foundInit;
    const wa=window.Telegram&&window.Telegram.WebApp;
    if(wa&&wa.initData){
      try{wa.ready();}catch(e){}
      try{
        sessionStorage.setItem('godns-tg-init',wa.initData);
        if(wa.themeParams&&Object.keys(wa.themeParams).length){
          sessionStorage.setItem('godns-tg-theme-params',JSON.stringify(wa.themeParams));
        }
      }catch(e){}
      return wa.initData;
    }
    return sessionStorage.getItem('godns-tg-init')||'';
  }catch(e){return '';}
}
(async()=>{
  try{
    const initData=extractTgInitData();
    if(!initData)return;
    show(tLg('via_tg'));
    const r=await post('/api/auth/miniapp',{init_data:initData});
    if(r.ok){
      show(tLg('ok'),'ok');
      location.replace(BASE+'/'+(r.ticket?('?s='+encodeURIComponent(r.ticket)):''));
      return;
    }
    show(r.error||tLg('sig_fail'),'err');
  }catch(e){}
})();
const tabPwd=document.getElementById('tab-pwd'),tabTfa=document.getElementById('tab-tfa');
const panePwd=document.getElementById('pane-pwd'),paneTfa=document.getElementById('pane-tfa');
function selectTab(which){
  if(!tabPwd||!tabTfa||!panePwd||!paneTfa)return;
  show('');
  const isPwd=which==='pwd';
  tabPwd.classList.toggle('is-active',isPwd);tabPwd.setAttribute('aria-selected',String(isPwd));
  tabTfa.classList.toggle('is-active',!isPwd);tabTfa.setAttribute('aria-selected',String(!isPwd));
  panePwd.hidden=!isPwd;paneTfa.hidden=isPwd;
}
if(tabPwd&&tabTfa){tabPwd.onclick=()=>selectTab('pwd');tabTfa.onclick=()=>selectTab('tfa');}
const pgo=document.getElementById('pgo');
if(pgo){
  const loginEl=document.getElementById('login'),passEl=document.getElementById('pass');
  pgo.onclick=async()=>{
    if(pgo.disabled)return;
    const login=(loginEl.value||'').trim(),password=passEl.value||'';
    if(!login||!password){show(tLg('err_fill_pwd'),'err');return;}
    pgo.disabled=true;
    show(tLg('checking'));
    try{
      const r=await post('/api/auth/password',{login,password,ttl:curTtl});
      passEl.value='';
      if(r.ok){show(tLg('ok'),'ok');location.reload();return;}
      show(r.error||tLg('failed'),'err');
    }finally{pgo.disabled=false;}
  };
  [loginEl,passEl].forEach(el=>el&&el.addEventListener('keydown',e=>{if(e.key==='Enter')pgo.click();}));
}
const reqBtn=document.getElementById('req'),goBtn=document.getElementById('go'),codeEl=document.getElementById('code');
if(reqBtn){
  reqBtn.onclick=async()=>{
    if(reqBtn.disabled)return;
    reqBtn.disabled=true;
    show(tLg('sending'));
    try{
      const r=await post('/api/auth/request');
      show(r.ok?tLg('sent'):(r.error||tLg('failed')), r.ok?'ok':'err');
    }finally{reqBtn.disabled=false;}
  };
}
if(goBtn&&codeEl){
  goBtn.onclick=async()=>{
    if(goBtn.disabled)return;
    const code=codeEl.value.trim();
    if(!/^[0-9]{6}$/.test(code)){show(tLg('six'),'err');return;}
    goBtn.disabled=true;
    show(tLg('checking'));
    try{
      const r=await post('/api/auth/verify',{code,ttl:curTtl});
      if(r.ok){show(tLg('ok'),'ok');location.reload();return;}
      show(r.error||tLg('wrong'),'err');
    }finally{goBtn.disabled=false;}
  };
  codeEl.addEventListener('keydown',e=>{if(e.key==='Enter')goBtn.click();});
}
</script></body></html>"""


def _load_lang_file(code: str) -> dict[str, str]:
    try:
        raw = json.loads((LANG_DIR / f"{code}.json").read_text(encoding="utf-8"))
        return raw if isinstance(raw, dict) else {}
    except (OSError, ValueError):
        return {}


def render_login_page(code: str, data: dict[str, str]) -> bytes:
    pwd_on = password_configured()
    bot_on = bool(_bot_token_from_env() and _bot_admin_ids())
    ap = appearance_get()
    theme = ap.get("theme", "system")
    if theme not in ("light", "dark", "system"):
        theme = "system"
    tint = ap.get("tint", "neutral")
    btn_style = ap.get("btn", "pill")
    cards_style = ap.get("cards", "shadow")
    radius = int(ap.get("radius", 10))
    acc_name = str(ap.get("accent", "dns"))
    hue = int(ap.get("hue", 205))
    if acc_name == "custom":
        acc_l = (f"oklch(0.48 0.155 {hue})", "oklch(0.9911 0 0)")
        acc_d = (f"oklch(0.66 0.16 {hue})", "oklch(0.14 0.01 286)")
    else:
        acc_l = _LOGIN_ACCENTS["light"].get(acc_name, _LOGIN_ACCENTS["light"]["dns"])
        acc_d = _LOGIN_ACCENTS["dark"].get(acc_name, _LOGIN_ACCENTS["dark"]["dns"])

    if pwd_on and bot_on:
        tabs_html = _LOGIN_TABS_HTML
        panes_html = (
            _LOGIN_PWD_PANE_HTML.replace("__LG_PWD_HIDDEN__", "")
            + "\n  "
            + _LOGIN_TFA_PANE_HTML.replace("__LG_TFA_HIDDEN__", " hidden")
        )
        sub_key = "web_login_sub_both"
    elif bot_on:
        tabs_html = ""
        panes_html = _LOGIN_TFA_PANE_HTML.replace("__LG_TFA_HIDDEN__", "")
        sub_key = "web_login_hint"
    else:
        tabs_html = ""
        panes_html = _LOGIN_PWD_PANE_HTML.replace("__LG_PWD_HIDDEN__", "")
        sub_key = "web_login_sub_pwd" if pwd_on else "web_login_sub_unset"

    ru_d = data if code == "ru" else _load_lang_file("ru")
    en_d = data if code == "en" else _load_lang_file("en")

    def _pick_lg(d_map: dict[str, str], lang_c: str) -> dict[str, str]:
        def _g(k: str) -> str:
            v = d_map.get(k)
            if v is not None:
                return v
            fb = _WEB_FALLBACK.get(k)
            if fb:
                return fb[1] if lang_c == "en" else fb[0]
            return k

        out = {
            "title": _g("web_login_title"),
            "panel": _g("ui_title_panel"),
            "theme": _g("ui_lk_theme"),
            "sub": _g(sub_key),
            "go": _g("web_login_go"),
            "badjson": _g("web_login_badjson"),
            "via_tg": _g("web_login_via_tg"),
            "ok": _g("web_login_ok"),
            "sig_fail": _g("web_login_sig_fail"),
            "checking": _g("web_login_checking"),
            "failed": _g("web_login_failed"),
            "ttl_lbl": _g("web_login_ttl_lbl"),
            "ttl_session": _g("web_login_ttl_session"),
            "ttl_session_tip": _g("web_login_ttl_session_tip"),
            "ttl_12h": _g("web_login_ttl_12h"),
            "ttl_7d": _g("web_login_ttl_7d"),
            "ttl_30d": _g("web_login_ttl_30d"),
            "ttl_90d": _g("web_login_ttl_90d"),
        }
        if pwd_on or not bot_on:
            out.update({
                "tab_pwd": _g("web_login_tab_pwd"),
                "lbl_login": _g("web_login_lbl_login"),
                "lbl_pass": _g("web_login_lbl_pass"),
                "ph_login": _g("web_login_ph_login"),
                "ph_pass": _g("web_login_ph_pass"),
                "err_fill_pwd": _g("web_login_err_fill_pwd"),
            })
        if bot_on:
            out.update({
                "tab_tfa": _g("web_login_tab_tfa"),
                "send": _g("web_login_send"),
                "sending": _g("web_login_sending"),
                "sent": _g("web_2fa_sent"),
                "six": _g("web_login_six"),
                "wrong": _g("web_login_wrong"),
            })
        return out

    lg_dict = {"ru": _pick_lg(ru_d, "ru"), "en": _pick_lg(en_d, "en")}

    page = (
        LOGIN_PAGE_HTML.replace("__LG_THEME__", html.escape(theme, quote=True))
        .replace("__LG_TINT__", html.escape(tint, quote=True))
        .replace("__LG_BTN__", html.escape(btn_style, quote=True))
        .replace("__LG_CARDS__", html.escape(cards_style, quote=True))
        .replace("__LG_RADIUS__", str(radius))
        .replace("__LG_ACCENT_L__", acc_l[0])
        .replace("__LG_ACCENT_D__", acc_d[0])
        .replace("__LG_ACCENT_FG_L__", acc_l[1])
        .replace("__LG_ACCENT_FG_D__", acc_d[1])
        .replace("__LG_SUB__", "{{" + sub_key + "}}")
        .replace("__LG_TABS__", tabs_html)
        .replace("__LG_PANES__", panes_html)
        .replace("__LG_DICT__", _safe_json_for_script(lg_dict))
    )
    _css_v, _app_v, fav_ver, _imp, _lvers = _static_manifest()
    if fav_ver:
        page = page.replace('href="./favicon.svg"', f'href="./favicon.svg?v={fav_ver}"', 1)
    return apply_lang(page, code, data).encode("utf-8")


# ═══════════════════════════════════════════════════════════════════════
# Данные разделов (чтение — прямо здесь, действия — через bridge).
# ═══════════════════════════════════════════════════════════════════════
WINDOW_KEYS = ("1m", "15m", "1h", "1d", "7d")
POLICY_KEYS = ("roundrobin", "fastest")


def window_label(name: str) -> str:
    # Ключи перечислены явно, а не собраны из кусков: собранный ключ не
    # виден ни grep'ом, ни проверкой строк, и пропажу перевода замечает
    # уже пользователь.
    return {
        "1m": lambda: wt("web_win_1m"),
        "15m": lambda: wt("web_win_15m"),
        "1h": lambda: wt("web_win_1h"),
        "1d": lambda: wt("web_win_1d"),
        "7d": lambda: wt("web_win_7d"),
    }.get(name, lambda: name)()


def policy_label(name: str) -> str:
    return wt("web_pol_rr") if name == "roundrobin" else (
        wt("web_pol_fastest") if name == "fastest" else name)


def _stat_sig(path: Path) -> tuple[int, int] | None:
    try:
        st = path.stat()
        return (st.st_mtime_ns, st.st_size)
    except OSError:
        return None


def _stat_sig_ino(path: Path) -> tuple[int, int, int] | None:
    try:
        st = path.stat()
        return (st.st_ino, st.st_mtime_ns, st.st_size)
    except OSError:
        return None


# Shared leaf worker pool for background SWR refreshes and cold-cache fan-out.
# Never submit parent functions that themselves submit to _BG_POOL (deadlock-free by design).
_BG_POOL = concurrent.futures.ThreadPoolExecutor(max_workers=6, thread_name_prefix="godns-bg")
_LAST_PANEL_REQ_AT = 0.0
_LAST_PANEL_LANG = ""
_BG_REFRESHER_LOCK = threading.Lock()
_BG_REFRESHER_STARTED = False
BG_ACTIVE_WINDOW = 60.0
BG_REFRESH_INTERVAL = 4.0


def _mark_panel_activity(lang: str = "") -> None:
    global _LAST_PANEL_REQ_AT, _LAST_PANEL_LANG
    _LAST_PANEL_REQ_AT = time.monotonic()
    if lang in ("ru", "en"):
        _LAST_PANEL_LANG = lang


_STATS_LOCK = threading.Lock()
_STATS_BY_LANG: dict[str, dict[str, Any]] = {}
STATS_CACHE_TTL = 5.0


def invalidate_stats_cache() -> None:
    with _STATS_LOCK:
        _STATS_BY_LANG.clear()
    bump_api_mutation_gen()


def stats_payload() -> dict[str, Any] | None:
    """python3 lib/stats.py report — тот же расчёт, что у SSH-панели.
    Cached per-language strictly by (mtime_ns, size) of STATS_FILE so unchanged stats never re-fork."""
    stats_py = PROGRAM_DIR / "lib" / "stats.py"
    if not stats_py.is_file() or not STATS_FILE.is_file():
        return None
    now_override = os.getenv("GODNS_STATS_NOW", "")
    lang = panel_lang()
    try:
        st = STATS_FILE.stat()
        cache_key = (str(STATS_FILE), st.st_mtime_ns, st.st_size, now_override)
    except OSError:
        return None
    now = time.time()
    with _STATS_LOCK:
        slot = _STATS_BY_LANG.get(lang)
        if slot and slot["key"] == cache_key and slot["data"] is not None:
            res = dict(slot["data"])
            if not now_override and res.get("last_ago") is not None:
                res["last_ago"] = int(res["last_ago"]) + int(max(0.0, now - slot["at"]))
            return res
    code, out, _err = run([sys.executable or "python3", str(stats_py), "report", str(STATS_FILE)], timeout=15)
    if code != 0 or not out.strip():
        return None
    windows = []
    series: dict[str, Any] = {}
    spark_1h = spark_24h = None
    peak_1h = peak_24h = None
    last_ago: int | None = None
    for line in out.splitlines():
        f = line.split("\t")
        if not f:
            continue
        if f[0] == "w" and len(f) >= 8:
            name = f[1]
            windows.append({
                "name": name,
                "label": window_label(name),
                "count": None if f[2] == "-" else int(f[2]),
                "human": f[3],
                "mark": f[4],
                "rate": None if f[5] == "-" else f[5],
                "cache": None if f[6] == "-" else int(f[6]),
                "fails": None if f[7] == "-" else int(f[7]),
            })
        elif f[0] == "spark" and len(f) >= 3:
            spark_1h = f[1]
            peak_1h = None if f[2] == "-" else int(f[2])
        elif f[0] == "spark24" and len(f) >= 3:
            spark_24h = f[1]
            peak_24h = None if f[2] == "-" else int(f[2])
        elif f[0] == "series" and len(f) >= 6:
            # Числа ряда для графика. Терминалу они не нужны — он рисует
            # блочную строку, — но панели нужен именно ряд, иначе график
            # пришлось бы восстанавливать из символов, что невозможно:
            # блок несёт восемь уровней, а не значение.
            name, step, end, body, peak = f[1], f[2], f[3], f[4], f[5]
            if step != "-" and body != "-":
                series[name] = {
                    "step": int(step),
                    "end": int(end),
                    "values": [None if v == "-" else int(v) for v in body.split(",")],
                    "peak": None if peak == "-" else int(peak),
                }
        elif f[0] == "last" and len(f) >= 2 and f[1] != "-":
            last_ago = int(f[1])
    result = {
        "windows": windows,
        "spark_1h": spark_1h, "peak_1h": peak_1h,
        "spark_24h": spark_24h, "peak_24h": peak_24h,
        "series": series,
        "last_ago": last_ago,
    }
    with _STATS_LOCK:
        _STATS_BY_LANG[lang] = {"key": cache_key, "at": time.time(), "data": result}
    return dict(result)


def _systemctl_show(unit: str, props: list[str]) -> dict[str, str]:
    code, out, _err = run(["systemctl", "show", unit, "-p", ",".join(props)], timeout=10)
    res: dict[str, str] = {}
    if code == 0:
        for line in out.splitlines():
            k, _, v = line.partition("=")
            if k:
                res[k] = v
    return res


_SVC_LOCK = threading.Lock()
_SVC_CACHE: dict[str, Any] = {"at": 0.0, "state": "", "refreshing": False}
_UNITS_CACHE: dict[str, Any] = {"at": 0.0, "units": None, "refreshing": False}
SVC_FRESH_TTL = 5.0
SVC_STALE_TTL = 30.0
_UNIT_ACTIVE_CACHE: dict[str, tuple[float, bool]] = {}
UNIT_ACTIVE_TTL = 30.0
_DNSDIST_VER_CACHE: dict[str, Any] = {"at": 0.0, "ver": ""}

SERVICE_HEALTH_UNITS: tuple[tuple[str, str], ...] = (
    ("dnsdist", "dnsdist.service"),
    ("godns-web", "godns-web.service"),
    ("godns-sni", "godns-sni.service"),
    ("godns-bot", "godns-bot.service"),
    ("godns-ipcert.timer", "godns-ipcert.timer"),
    ("godns-filters-update.timer", "godns-filters-update.timer"),
    ("warp-svc", "warp-svc.service"),
)


def invalidate_service_cache() -> None:
    with _SVC_LOCK:
        _SVC_CACHE.update({"at": 0.0, "state": "", "refreshing": False})
        _UNITS_CACHE.update({"at": 0.0, "units": None, "refreshing": False})
        _UNIT_ACTIVE_CACHE.clear()
    bump_api_mutation_gen()


def _unit_active_cached(unit: str, ttl: float = UNIT_ACTIVE_TTL) -> bool:
    now = time.time()
    with _SVC_LOCK:
        hit = _UNIT_ACTIVE_CACHE.get(unit)
        if hit is not None and (now - hit[0]) < ttl:
            return hit[1]
    show = _systemctl_show(unit, ["ActiveState"])
    active = show.get("ActiveState") == "active"
    with _SVC_LOCK:
        _UNIT_ACTIVE_CACHE[unit] = (time.time(), active)
    return active


def _service_state_fetch() -> str:
    try:
        show = _systemctl_show("dnsdist", ["ActiveState", "UnitFileState"])
        if show.get("ActiveState") == "active":
            state = "running"
        elif show.get("UnitFileState") in ("", "not-found", None):
            code, _o, _e = run(["bash", "-lc", "command -v dnsdist"], timeout=5)
            state = "stopped" if code == 0 else "not_installed"
        else:
            state = "stopped"
        with _SVC_LOCK:
            _SVC_CACHE.update({"at": time.time(), "state": state, "refreshing": False})
        return state
    except Exception:
        with _SVC_LOCK:
            _SVC_CACHE["refreshing"] = False
            return str(_SVC_CACHE.get("state") or "stopped")


def service_state() -> str:
    now = time.time()
    with _SVC_LOCK:
        st = str(_SVC_CACHE.get("state") or "")
        age = now - float(_SVC_CACHE.get("at") or 0.0)
        if st and age < SVC_FRESH_TTL:
            return st
        if st and age < SVC_STALE_TTL:
            if not _SVC_CACHE.get("refreshing"):
                _SVC_CACHE["refreshing"] = True
                _BG_POOL.submit(_service_state_fetch)
            return st
    return _service_state_fetch()


def _service_units_fallback() -> list[dict[str, Any]]:
    """Graceful offline/non-systemd fallback for unified multi-service health strip."""
    dns_st = service_state()
    sni_en = cfg("sni_proxy_enabled", "no") == "yes"
    sni_running = False
    if sni_en:
        try:
            sni_doc, has_rt, _sig = _sni_stats_doc_cached()
            sni_running = bool(has_rt and _sni_stats_is_fresh(sni_doc))
        except Exception:
            sni_running = False
    out: list[dict[str, Any]] = []
    for uid, unit in SERVICE_HEALTH_UNITS:
        if uid == "dnsdist":
            if dns_st == "running":
                installed, active, state = True, True, "active"
            elif dns_st == "stopped":
                installed, active, state = True, False, "inactive"
            else:
                installed, active, state = False, False, "not_installed"
        elif uid == "godns-web":
            installed, active, state = True, True, "active"
        elif uid == "godns-sni":
            if sni_running:
                installed, active, state = True, True, "active"
            elif sni_en or SNI_CONFIG_FILE.is_file():
                installed, active, state = True, False, "inactive"
            else:
                installed, active, state = False, False, "not_installed"
        else:
            installed = False
            for base in ("/etc/systemd/system", "/lib/systemd/system", "/usr/lib/systemd/system"):
                if Path(base, unit).exists():
                    installed = True
                    break
            active = False
            state = "inactive" if installed else "not_installed"
        out.append({
            "id": uid,
            "unit": unit,
            "installed": bool(installed),
            "active": bool(active),
            "state": state,
        })
    return out


def _service_units_fetch() -> list[dict[str, Any]]:
    try:
        if not shutil.which("systemctl"):
            units = _service_units_fallback()
        else:
            unit_names = [u for _uid, u in SERVICE_HEALTH_UNITS]
            code, out, _err = run(
                ["systemctl", "show", *unit_names, "-p", "Id,LoadState,ActiveState,UnitFileState"],
                timeout=5,
            )
            if code != 0 or not (out or "").strip():
                units = _service_units_fallback()
            else:
                by_id: dict[str, dict[str, str]] = {}
                cur: dict[str, str] = {}
                for raw_line in out.splitlines():
                    line = raw_line.strip()
                    if not line:
                        if cur.get("Id"):
                            by_id[cur["Id"]] = cur
                        cur = {}
                        continue
                    k, sep, v = line.partition("=")
                    if sep and k:
                        cur[k] = v
                if cur.get("Id"):
                    by_id[cur["Id"]] = cur
                units = []
                for uid, unit in SERVICE_HEALTH_UNITS:
                    props = by_id.get(unit) or by_id.get(uid) or {}
                    load_st = str(props.get("LoadState") or "").strip().lower()
                    act_st = str(props.get("ActiveState") or "").strip().lower()
                    file_st = str(props.get("UnitFileState") or "").strip().lower()
                    installed = (load_st not in ("", "not-found")) or (file_st not in ("", "not-found"))
                    active = act_st == "active"
                    if not installed:
                        state = "not_installed"
                    elif active:
                        state = "active"
                    elif act_st in ("activating", "reloading"):
                        state = "starting"
                    elif act_st == "failed":
                        state = "failed"
                    else:
                        state = "inactive"
                    units.append({
                        "id": uid,
                        "unit": unit,
                        "installed": bool(installed),
                        "active": bool(active),
                        "state": state,
                    })
        with _SVC_LOCK:
            _UNITS_CACHE.update({"at": time.time(), "units": units, "refreshing": False})
        return [dict(u) for u in units]
    except Exception:
        with _SVC_LOCK:
            _UNITS_CACHE["refreshing"] = False
            cached = _UNITS_CACHE.get("units")
            if isinstance(cached, list):
                return [dict(u) for u in cached]
        return _service_units_fallback()


def _annotate_service_units(units: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Annotate `warp-svc` with `standby: True` when active while SNI Proxy is not routing via WARP."""
    sni_en = cfg("sni_proxy_enabled", "no") == "yes"
    sni_cfg = _sni_read_json_nosymlink(SNI_CONFIG_FILE)
    sni_exit = str(sni_cfg.get("exit_mode") or "direct").strip().lower()
    raw_wp = sni_cfg.get("warp_presets")
    has_wp = isinstance(raw_wp, list) and any(isinstance(x, str) and x.strip() for x in raw_wp)
    raw_wd = sni_cfg.get("warp_domains")
    has_wd = isinstance(raw_wd, list) and any(isinstance(x, str) and x.strip() for x in raw_wd)
    out: list[dict[str, Any]] = []
    for raw_u in units or ():
        u = dict(raw_u) if isinstance(raw_u, dict) else {}
        if u.get("id") == "warp-svc":
            is_active = bool(u.get("active") or str(u.get("state") or "").strip().lower() == "active")
            u["standby"] = bool(is_active and not (sni_en and (sni_exit == "warp" or has_wp or has_wd)))
        out.append(u)
    return out


def service_units() -> list[dict[str, Any]]:
    now = time.time()
    with _SVC_LOCK:
        cached = _UNITS_CACHE.get("units")
        age = now - float(_UNITS_CACHE.get("at") or 0.0)
        if isinstance(cached, list) and age < SVC_FRESH_TTL:
            return [dict(u) for u in cached]
        if isinstance(cached, list) and age < SVC_STALE_TTL:
            if not _UNITS_CACHE.get("refreshing"):
                _UNITS_CACHE["refreshing"] = True
                _BG_POOL.submit(_service_units_fetch)
            return [dict(u) for u in cached]
    return _service_units_fetch()


def dnsdist_version_cached() -> str:
    now = time.time()
    with _SVC_LOCK:
        if _DNSDIST_VER_CACHE["ver"] and (now - _DNSDIST_VER_CACHE["at"]) < 300.0:
            return str(_DNSDIST_VER_CACHE["ver"])
    code, out, _err = run(["dnsdist", "--version"], timeout=10)
    ver = (out or "").splitlines()[0].strip() if code == 0 and out else ""
    with _SVC_LOCK:
        _DNSDIST_VER_CACHE.update({"at": now, "ver": ver})
    return ver


def _tls_ip_dir() -> Path:
    explicit = os.getenv("GODNS_TLS_IP_DIR", "").strip()
    if explicit:
        return Path(explicit)
    return GODNS_ETC / "tls" / "ip"


def _tls_self_dir() -> Path:
    explicit = os.getenv("GODNS_TLS_SELF_DIR", "").strip()
    if explicit:
        return Path(explicit)
    return GODNS_ETC / "tls" / "self"


def domain_cert_paths() -> tuple[str, str]:
    """Return configured domain (fullchain, privkey) or ("", "") when in IP-cert mode or absent."""
    if cfg("cert_mode", "").strip().lower() == "ip":
        return "", ""
    dom = cfg("domain").strip()
    cert = cfg("cert_path") or cfg("cert_fullchain")
    key = cfg("key_path") or cfg("cert_key")
    if not (cert and Path(cert).is_file()) and dom:
        cand = LE_ROOT / "live" / dom / "fullchain.pem"
        if cand.is_file():
            cert = str(cand)
    if not (key and Path(key).is_file()) and dom:
        cand = LE_ROOT / "live" / dom / "privkey.pem"
        if cand.is_file():
            key = str(cand)
    if not (cert and key and Path(cert).is_file() and Path(key).is_file()):
        return "", ""
    try:
        rc = Path(cert).resolve()
        for ip_root in (_tls_ip_dir(), _tls_self_dir()):
            try:
                if rc.is_relative_to(ip_root.resolve()):
                    return "", ""
            except OSError:
                pass
    except OSError:
        pass
    return cert, key


def ip_cert_paths() -> tuple[str, str, str]:
    """Return (fullchain, privkey, kind) for IP TLS: valid non-staging LE IP cert (>1h left) or self-signed fallback."""
    ip_dir = _tls_ip_dir()
    ip_crt = ip_dir / "current" / "fullchain.pem"
    ip_key = ip_dir / "current" / "privkey.pem"
    if ip_crt.is_file() and ip_key.is_file():
        staging = False
        meta_p = ip_dir / "meta.json"
        if meta_p.is_file():
            try:
                meta = json.loads(meta_p.read_text(encoding="utf-8"))
                if isinstance(meta, dict) and meta.get("staging") is True:
                    staging = True
            except Exception:
                pass
        if not staging:
            info = _cert_info_cached(str(ip_crt))
            exp_ep = info.get("expires_epoch")
            if exp_ep is not None and (float(exp_ep) - time.time()) > 3600.0:
                return str(ip_crt), str(ip_key), "ip"

    self_dir = _tls_self_dir()
    s_crt = self_dir / "fullchain.pem"
    s_key = self_dir / "privkey.pem"
    if s_crt.is_file() and s_key.is_file():
        return str(s_crt), str(s_key), "self"
    return "", "", ""


def cert_paths() -> tuple[str, str]:
    """(fullchain, privkey) — same resolution logic as dnsdist_cert_file/key_file (domain or IP mode)."""
    if cfg("cert_mode", "").strip().lower() == "ip":
        c, k, _ = ip_cert_paths()
        if c and k:
            return c, k
        cert = cfg("cert_path") or cfg("cert_fullchain")
        key = cfg("key_path") or cfg("cert_key")
        if cert and key and Path(cert).is_file() and Path(key).is_file():
            return cert, key
        return "", ""
    return domain_cert_paths()


_CERT_INFO_LOCK = threading.Lock()
_CERT_INFO_CACHE: dict[str, dict[str, Any]] = {}
CERT_INFO_TTL = 60.0


def invalidate_cert_info_cache() -> None:
    with _CERT_INFO_LOCK:
        _CERT_INFO_CACHE.clear()
    bump_api_mutation_gen()


def _cert_info_cached(cert: str) -> dict[str, Any]:
    """Read enddate, issuer, subject, fingerprint, and SAN in ONE openssl call, cached by (realpath, mtime_ns, size)."""
    empty: dict[str, Any] = {
        "days": None,
        "expires_epoch": None,
        "san": "",
        "issuer": "",
        "subject": "",
        "self_signed": False,
        "sha256": "",
    }
    if not cert:
        return empty
    try:
        real_p = os.path.realpath(cert)
        st = os.stat(real_p)
    except OSError:
        return empty
    stamp = (real_p, st.st_mtime_ns, st.st_size)
    now = time.time()
    with _CERT_INFO_LOCK:
        rec = _CERT_INFO_CACHE.get(cert)
        if rec and rec["stamp"] == stamp:
            out_info = dict(rec["info"])
            exp_ep = out_info.get("expires_epoch")
            if exp_ep is not None:
                out_info["days"] = int((float(exp_ep) - now) // 86400)
            return out_info
    code, out, _err = run(
        [
            "openssl", "x509", "-in", real_p, "-noout",
            "-enddate", "-issuer", "-subject", "-fingerprint", "-sha256",
            "-ext", "subjectAltName",
        ],
        timeout=10,
    )
    info = dict(empty)
    if code == 0:
        m_end = re.search(r"notAfter=(.+)", out)
        if m_end:
            try:
                exp = datetime.strptime(m_end.group(1).strip(), "%b %d %H:%M:%S %Y %Z").replace(tzinfo=timezone.utc)
                info["expires_epoch"] = exp.timestamp()
                info["days"] = int((exp - datetime.now(timezone.utc)).total_seconds() // 86400)
            except ValueError:
                pass
        m_iss = re.search(r"^issuer=(.+)$", out, re.M)
        if m_iss:
            info["issuer"] = m_iss.group(1).strip()
        m_sub = re.search(r"^subject=(.+)$", out, re.M)
        if m_sub:
            info["subject"] = m_sub.group(1).strip()
        if info["issuer"] and info["subject"]:
            norm_iss = re.sub(r"\s+", " ", info["issuer"]).strip().lower()
            norm_sub = re.sub(r"\s+", " ", info["subject"]).strip().lower()
            info["self_signed"] = norm_iss == norm_sub
        m_fp = re.search(r"Fingerprint=([0-9A-Fa-f:]+)", out)
        if m_fp:
            info["sha256"] = m_fp.group(1).strip().upper()
        sans = re.findall(r"(?:DNS|IP Address):([^,\s]+)", out)
        info["san"] = ", ".join(sans)
    with _CERT_INFO_LOCK:
        if len(_CERT_INFO_CACHE) > 32:
            _CERT_INFO_CACHE.clear()
        _CERT_INFO_CACHE[cert] = {"stamp": stamp, "at": now, "info": info}
    return dict(info)


def cert_is_self_signed(cert: str) -> bool:
    if not cert:
        return True
    try:
        if Path(cert).resolve().is_relative_to(_tls_self_dir().resolve()):
            return True
    except OSError:
        pass
    return bool(_cert_info_cached(cert).get("self_signed"))


def cert_sha256_fingerprint(cert: str) -> str:
    return str(_cert_info_cached(cert).get("sha256") or "")


def cert_days_left(cert: str) -> int | None:
    return _cert_info_cached(cert)["days"]


def cert_meta(cert: str) -> dict[str, Any]:
    info = _cert_info_cached(cert)
    return {"san": info["san"], "issuer": info["issuer"]}


def _human_cert_source(raw: str) -> str:
    """Normalize legacy raw certs_src_*|... keys to readable labels."""
    s = (raw or "").strip()
    if not s or not s.startswith("certs_src_"):
        return s
    head, _, tail = s.partition("|")
    labels = {
        "certs_src_le": "Let's Encrypt",
        "certs_src_govless": "goVLESS",
        "certs_src_gotelegram": "goTelegram",
        "certs_src_xui": "3X-UI",
        "certs_src_acme": "acme.sh",
        "certs_src_custom": "Custom",
    }
    base = labels.get(head, head.replace("certs_src_", ""))
    return f"{base} ({tail})" if tail else base


def renew_hook_state() -> str:
    if (LE_ROOT / "renewal-hooks" / "deploy" / "50-godns.sh").is_file():
        return "certbot"
    if _unit_active_cached("godns-cert-reload.path"):
        return "acme_path_unit"
    return "none"


_DRIFT_LOCK = threading.Lock()
_DRIFT: tuple[Any, bool] | None = None  # (штамп config/users/filters, ответ)


def invalidate_drift_cache() -> None:
    global _DRIFT
    with _DRIFT_LOCK:
        _DRIFT = None
    bump_api_mutation_gen()


def _drift_stamp() -> tuple[Any, ...]:
    return (
        _stat_sig(GODNS_CONFIG),
        _stat_sig(USERS_FILE),
        _stat_sig(FILTERS_ETC / "sources.json"),
        _stat_sig(FILTERS_VAR / "meta.json"),
        _stat_sig(FILTERS_ETC / "custom.rules"),
    )


def drift() -> bool:
    """Есть ли непринятые изменения. Считает bash (godns_config_fingerprint) —
    в питоне дублировать формулу нельзя: разъедутся молча. Кэш по mtime
    config.json + users.json + filters: bridge_data('drifted') не запускается,
    пока файлы на диске не менялись."""
    global _DRIFT
    stamp = _drift_stamp()
    with _DRIFT_LOCK:
        if _DRIFT is not None and _DRIFT[0] == stamp:
            return _DRIFT[1]
    code, _out = bridge_data("drifted", timeout=20)
    val = code == 0
    with _DRIFT_LOCK:
        _DRIFT = (stamp, val)
    return val


def doh_url() -> str:
    dom = cfg("domain").strip() or cfg("cert_host").strip()
    port, path = cfg("doh_port").strip(), cfg("doh_path").lstrip("/")
    if not dom or not port:
        return ""
    host_fmt = f"[{dom.strip('[]')}]" if ":" in dom else dom
    if port == "443":
        return f"https://{host_fmt}/{path}"
    return f"https://{host_fmt}:{port}/{path}"


def panel_public_url() -> str:
    dom = cfg("domain").strip() or cfg("cert_host").strip()
    port = cfg("webui_port").strip()
    secret = cfg("webui_path").strip("/")
    if not dom or not port or not secret:
        return ""
    host_fmt = f"[{dom.strip('[]')}]" if ":" in dom else dom
    return f"https://{host_fmt}:{port}/{secret}/"


def upstream_names() -> list[dict[str, str]]:
    ids = [i for i in cfg("upstream_ids").split(",") if i.strip()]
    if not ids:
        return []
    catalog = {c["id"]: c for c in upstream_catalog()}
    out = []
    for i in ids:
        c = catalog.get(i.strip())
        out.append({"id": i.strip(), "name": (c or {}).get("name", i.strip()),
                    "filter": (c or {}).get("filter", "")})
    return out


_CATALOG_LOCK = threading.Lock()
_CATALOG: list[dict[str, Any]] = []
_CATALOG_AT = 0.0
_CATALOG_BY_LANG: dict[str, tuple[float, list[dict[str, Any]]]] = {}
_CATALOG_REFRESHING: set[str] = set()


def _catalog_fetch(lang: str) -> list[dict[str, Any]]:
    global _CATALOG, _CATALOG_AT
    prev_lang = getattr(_REQ_LOCAL, "lang", "")
    _set_request_lang(lang)
    try:
        code, out = bridge_data("catalog", timeout=30)
        items: list[dict[str, Any]] = []
        if code == 0:
            for line in out.splitlines():
                f = line.split("\t")
                if len(f) >= 5:
                    items.append({
                        "id": f[0], "name": f[1], "filter": f[2],
                        "filter_label": f[3], "region": f[4],
                        "custom": len(f) > 5 and f[5] == "yes",
                        "proto": (f[6] if len(f) > 6 and f[6] else "dot"),
                        "addr": f[7] if len(f) > 7 else "",
                        "sni": f[8] if len(f) > 8 else "",
                    })
        with _CATALOG_LOCK:
            _CATALOG_REFRESHING.discard(lang)
            if items:
                now_done = time.time()
                _CATALOG = items
                _CATALOG_AT = now_done
                _CATALOG_BY_LANG[lang] = (now_done, items)
                return items
            hit = _CATALOG_BY_LANG.get(lang)
            return hit[1] if hit else _CATALOG
    except Exception:
        with _CATALOG_LOCK:
            _CATALOG_REFRESHING.discard(lang)
            hit = _CATALOG_BY_LANG.get(lang)
            return hit[1] if hit else _CATALOG
    finally:
        if prev_lang:
            _set_request_lang(prev_lang)
        else:
            _clear_request_lang()


def upstream_catalog() -> list[dict[str, Any]]:
    """Каталог провайдеров из lib/providers.sh (bridge). Кэш на 10 минут по языку
    с фоновым stale-while-revalidate; _catalog_invalidate() сбрасывает сразу."""
    lang = panel_lang()
    now = time.time()
    with _CATALOG_LOCK:
        if _CATALOG_AT > 0.0:
            hit = _CATALOG_BY_LANG.get(lang)
            if hit and hit[1]:
                if (now - hit[0]) < 600:
                    return hit[1]
                if lang not in _CATALOG_REFRESHING:
                    _CATALOG_REFRESHING.add(lang)
                    _BG_POOL.submit(_catalog_fetch, lang)
                return hit[1]
            if not _CATALOG_BY_LANG and _CATALOG and (now - _CATALOG_AT) < 600:
                return _CATALOG
    return _catalog_fetch(lang)


def _catalog_invalidate() -> None:
    """Сбросить кэш каталога. Без этого новая своя запись не появлялась бы
    в таблице десять минут, а POST /api/upstreams отвергал бы её как
    web_ups_unknown — «добавил, а включить нельзя»."""
    global _CATALOG_AT
    with _CATALOG_LOCK:
        _CATALOG_AT = 0.0
        _CATALOG_BY_LANG.clear()
        _CATALOG_REFRESHING.clear()
    bump_api_mutation_gen()



# Лок обязателен: обработчики ThreadingHTTPServer параллельны, и кэш без
# лока давал «стадо» при протухании (несколько bridge-подпроцессов разом).
_EXPIRY_LOCK = threading.Lock()
_EXPIRY_CACHE: dict[str, Any] = {"at": 0.0, "key": None, "value": None, "refreshing": False}
EXPIRY_TTL = 6 * 3600


def _expiry_cache_key() -> tuple[str, str, int]:
    dom = cfg("domain").strip()
    cert, _key = cert_paths()
    mtime_ns = 0
    if cert:
        try:
            mtime_ns = os.stat(cert).st_mtime_ns
        except OSError:
            mtime_ns = 0
    return (dom, cert or "", mtime_ns)


def invalidate_expiry_cache() -> None:
    with _EXPIRY_LOCK:
        _EXPIRY_CACHE["at"] = 0.0
        _EXPIRY_CACHE["key"] = None
        _EXPIRY_CACHE["value"] = None
        _EXPIRY_CACHE["refreshing"] = False
    invalidate_cert_info_cache()


_WARMUP_LOCK = threading.Lock()
_WARMUP_ACTIVE = False
_WARMUP_PENDING = False
_WARMUP_ENABLED = False


def warm_runtime_caches() -> None:
    """Pre-warm expensive overview & snippet caches on a dedicated daemon thread."""
    lang = server_default_lang()
    _set_request_lang(lang)
    try:
        try:
            overview_payload()
        except Exception:
            pass
        try:
            _base_snippets_cached()
        except Exception:
            pass
    finally:
        _clear_request_lang()


def start_bg_refresher() -> None:
    """Start demand-driven SWR background refresher (only from main(); 0% idle CPU)."""
    global _BG_REFRESHER_STARTED
    if not _WARMUP_ENABLED or not BRIDGE.is_file():
        return
    with _BG_REFRESHER_LOCK:
        if _BG_REFRESHER_STARTED:
            return
        _BG_REFRESHER_STARTED = True

    def _refresher_loop() -> None:
        while True:
            time.sleep(BG_REFRESH_INTERVAL)
            if not _WARMUP_ENABLED:
                continue
            last_at = _LAST_PANEL_REQ_AT
            if last_at <= 0.0 or (time.monotonic() - last_at) > BG_ACTIVE_WINDOW:
                continue
            try:
                now = time.time()
                # Refresh service_state if approaching stale
                with _SVC_LOCK:
                    svc_due = bool(_SVC_CACHE.get("state")) and (now - float(_SVC_CACHE.get("at") or 0.0)) >= (SVC_FRESH_TTL - 0.5)
                    svc_busy = bool(_SVC_CACHE.get("refreshing"))
                    if svc_due and not svc_busy:
                        _SVC_CACHE["refreshing"] = True
                        _BG_POOL.submit(_service_state_fetch)
                # Refresh ip_map if approaching stale
                cur_env = _ipmap_env_sig()
                with _IPMAP_LOCK:
                    ip_due = (_IPMAP_CACHE.get("data") is not None) and (now - float(_IPMAP_CACHE.get("at") or 0.0)) >= 9.0
                    ip_busy = bool(_IPMAP_CACHE.get("refreshing"))
                    if ip_due and not ip_busy:
                        _IPMAP_CACHE["refreshing"] = True
                        _BG_POOL.submit(_ip_map_fetch, cur_env)
                # Re-parse stats/user_stats/drift only when underlying files actually changed
                active_lang = _LAST_PANEL_LANG if _LAST_PANEL_LANG in ("ru", "en") else server_default_lang()
                _set_request_lang(active_lang)
                try:
                    stats_payload()
                    user_stats_map()
                    drift()
                finally:
                    _clear_request_lang()
            except Exception:
                pass

    threading.Thread(target=_refresher_loop, name="godns-bg-refresher", daemon=True).start()


def _schedule_cache_warmup(delay: float = 0.05) -> None:
    global _WARMUP_ACTIVE, _WARMUP_PENDING
    if not _WARMUP_ENABLED or not BRIDGE.is_file():
        return
    with _WARMUP_LOCK:
        if _WARMUP_ACTIVE:
            _WARMUP_PENDING = True
            return
        _WARMUP_ACTIVE = True
        _WARMUP_PENDING = False

    def _run_warmup() -> None:
        global _WARMUP_ACTIVE, _WARMUP_PENDING
        try:
            if delay > 0:
                time.sleep(delay)
            while True:
                try:
                    warm_runtime_caches()
                except Exception:
                    pass
                with _WARMUP_LOCK:
                    if _WARMUP_PENDING:
                        _WARMUP_PENDING = False
                        continue
                    _WARMUP_ACTIVE = False
                    break
        except Exception:
            with _WARMUP_LOCK:
                _WARMUP_ACTIVE = False
                _WARMUP_PENDING = False

    threading.Thread(target=_run_warmup, daemon=True).start()


_LOGS_STATUS_LOCK = threading.Lock()
_LOGS_STATUS_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}
_LOGS_STATUS_REFRESHING: set[str] = set()
_LOGS_STATUS_GEN = 0
LOGS_STATUS_TTL = 30.0
LOGS_STATUS_STALE_TTL = 120.0

_ANALYTICS_CACHE_LOCK = threading.Lock()
_ANALYTICS_COMPUTE_LOCK = threading.Lock()
_ANALYTICS_CACHE: dict[str, tuple[float, int, dict[str, Any]]] = {}
ANALYTICS_CACHE_TTL = 2.0


def invalidate_overview_analytics_cache() -> None:
    with _ANALYTICS_CACHE_LOCK:
        _ANALYTICS_CACHE.clear()


def invalidate_logs_status_cache() -> None:
    global _LOGS_STATUS_GEN
    with _LOGS_STATUS_LOCK:
        _LOGS_STATUS_GEN += 1
        _LOGS_STATUS_CACHE.clear()
        _LOGS_STATUS_REFRESHING.clear()
    invalidate_overview_analytics_cache()
    bump_api_mutation_gen()


def _default_query_log_state() -> str:
    raw = cfg("query_log", "").strip().lower()
    if raw in ("yes", "on", "1", "true"):
        return "on"
    if raw in ("no", "off", "0", "false"):
        return "off"
    return "unknown"


def _logs_status_fetch(lang: str, gen: int) -> dict[str, Any]:
    prev_lang = getattr(_REQ_LOCAL, "lang", "")
    _set_request_lang(lang)
    try:
        code, out = bridge_data("logs_status", timeout=25)
        payload: dict[str, Any] = {"query_log": _default_query_log_state(), "budget_report": ""}
        if code == 0 and out.strip():
            try:
                loaded = json.loads(_scrub_console_key(out))
                if isinstance(loaded, dict):
                    payload["query_log"] = str(loaded.get("query_log") or payload["query_log"])
                    payload["budget_report"] = str(loaded.get("budget_report") or "")
            except Exception:
                pass
        with _LOGS_STATUS_LOCK:
            _LOGS_STATUS_REFRESHING.discard(lang)
            if gen == _LOGS_STATUS_GEN:
                _LOGS_STATUS_CACHE[lang] = (time.time(), dict(payload))
        return payload
    except Exception:
        with _LOGS_STATUS_LOCK:
            _LOGS_STATUS_REFRESHING.discard(lang)
            hit = _LOGS_STATUS_CACHE.get(lang)
            return dict(hit[1]) if hit else {"query_log": _default_query_log_state(), "budget_report": ""}
    finally:
        if prev_lang:
            _set_request_lang(prev_lang)
        else:
            _clear_request_lang()


def logs_status_payload() -> dict[str, Any]:
    """Return query_log + budget_report (30s SWR) plus sub-ms live recent_queries & storage from QueryDB."""
    lang = panel_lang()
    now = time.time()
    meta: dict[str, Any] | None = None
    with _LOGS_STATUS_LOCK:
        hit = _LOGS_STATUS_CACHE.get(lang)
        if hit is not None:
            age = now - hit[0]
            meta = dict(hit[1])
            if age >= LOGS_STATUS_TTL and lang not in _LOGS_STATUS_REFRESHING and BRIDGE.is_file():
                _LOGS_STATUS_REFRESHING.add(lang)
                _BG_POOL.submit(_logs_status_fetch, lang, _LOGS_STATUS_GEN)
        else:
            meta = {"query_log": _default_query_log_state(), "budget_report": ""}
            _LOGS_STATUS_CACHE[lang] = (now, dict(meta))
            if _WARMUP_ENABLED and lang not in _LOGS_STATUS_REFRESHING and BRIDGE.is_file():
                _LOGS_STATUS_REFRESHING.add(lang)
                _BG_POOL.submit(_logs_status_fetch, lang, _LOGS_STATUS_GEN)

    qdb = query_db()
    return {
        "query_log": meta["query_log"],
        "budget_report": meta["budget_report"],
        "recent_queries": qdb.recent_legacy_rows(limit=80),
        "storage": qdb.storage_status(),
    }


def invalidate_all_runtime_caches(*, include_expiry: bool = False) -> None:
    """Clear volatile runtime caches after config/state mutations."""
    invalidate_config_cache()
    invalidate_drift_cache()
    invalidate_ipmap_cache()
    invalidate_host_ips_cache()
    invalidate_service_cache()
    invalidate_warp_status_cache()
    invalidate_stats_cache()
    invalidate_user_stats_cache()
    invalidate_snippets_cache()
    invalidate_logs_status_cache()
    invalidate_overview_analytics_cache()
    invalidate_json_file_cache()
    invalidate_sni_compiled_count_cache()
    invalidate_pulse_cache()
    with _SNI_STATS_CACHE_LOCK:
        _SNI_STATS_CACHE.update({"sig": None, "has_rt": False, "doc": {}})
        _SNI_WIN_CACHE.update({"key": None, "data": None})
    invalidate_html_cache()
    if _QUERY_DB_INST is not None:
        try:
            _QUERY_DB_INST.invalidate_users_cache()
        except Exception:
            pass
        try:
            _QUERY_DB_INST.invalidate_sni_policy_cache()
        except Exception:
            pass
    if include_expiry:
        invalidate_expiry_cache()
        invalidate_cert_info_cache()
    _schedule_cache_warmup(delay=0.1)


def _expiry_fetch(cache_key: tuple[str, str, int]) -> dict[str, str]:
    now = time.time()
    out = {"registered": "", "reg_status": "pending", "cert": ""}
    try:
        code, text = bridge_data("expiry", timeout=15)
        if code != 0:
            with _EXPIRY_LOCK:
                _EXPIRY_CACHE.update({
                    "at": now - EXPIRY_TTL + 300,
                    "key": cache_key,
                    "value": dict(out),
                    "refreshing": False,
                })
            return out
        for line in text.splitlines():
            if "\t" not in line:
                continue
            key, _, value = line.partition("\t")
            value = value.strip()
            if key == "cert":
                out["cert"] = value
            elif key == "registered":
                parts = value.split()
                out["reg_status"] = parts[0] if parts else "pending"
                out["registered"] = parts[1] if len(parts) > 1 else ""
        ttl_at = now if out["reg_status"] != "pending" else now - EXPIRY_TTL + 60
        with _EXPIRY_LOCK:
            _EXPIRY_CACHE.update({"at": ttl_at, "key": cache_key, "value": dict(out), "refreshing": False})
        return out
    except Exception:
        with _EXPIRY_LOCK:
            _EXPIRY_CACHE["refreshing"] = False
            cached = _EXPIRY_CACHE.get("value")
            return dict(cached) if cached is not None else out


def expiry_dates() -> dict[str, str]:
    """Два РАЗНЫХ срока: до какого числа оплачен домен и годен сертификат.

    Раньше панель показывала одно «89 дн.» — число без даты, да ещё рядом
    с именем домена, отчего читалось как срок ДОМЕНА. Сроки не связаны и
    чинятся по-разному: сертификат — перевыпуском за минуту, регистрация —
    у регистратора и деньгами.

    Сети не касаемся: мост читает кэш WHOIS, а протухший обновляет в фоне.
    """
    now = time.time()
    cache_key = _expiry_cache_key()
    with _EXPIRY_LOCK:
        cached = _EXPIRY_CACHE.get("value")
        if cached is not None and _EXPIRY_CACHE.get("key") == cache_key:
            if (now - float(_EXPIRY_CACHE["at"])) < EXPIRY_TTL:
                return dict(cached)
            if not _EXPIRY_CACHE.get("refreshing"):
                _EXPIRY_CACHE["refreshing"] = True
                _BG_POOL.submit(_expiry_fetch, cache_key)
            return dict(cached)
    return _expiry_fetch(cache_key)


def parse_flag(value: Any) -> bool | None:
    """Строгий разбор булева из тела запроса; None — не разобрали.

    ГРАБЛИ: было `bool(body.get("enabled"))`, а в Python непустая строка
    истинна — то есть `{"enabled": "no"}` означало ДА. Клиент, пишущий
    скрипт против этого API, выключал бы DoT и молча его ВКЛЮЧАЛ, получая
    в ответ бодрое 200. Фронт шлёт настоящий булев и не страдал, но API
    обязан быть однозначным для всех, а не только для своей же страницы.
    Непонятное значение — отказ, а не догадка.
    """
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)) and value in (0, 1):
        return bool(value)
    if isinstance(value, str):
        v = value.strip().lower()
        if v in ("yes", "true", "on", "1"):
            return True
        if v in ("no", "false", "off", "0"):
            return False
    return None


# ── Свой апстрим: синтаксический фильтр на границе процесса ─────────────
# Те же регэкспы, что в godns-bot/botd.py (их тождество держит test_bot.sh).
# Граница отсекает мусор и разделители записи; окончательно судит lib:
# valid_ip, valid_domain, valid_port, _prov_valid_sni, _prov_valid_path.
CU_PROTO = ("dot", "doh", "plain")
CU_HOST_RE = re.compile(r"^[A-Za-z0-9:][A-Za-z0-9.:-]{0,252}$")   # имя или IP-литерал
CU_PORT_RE = re.compile(r"^[1-9][0-9]{0,4}$")                      # плюс int(port) <= 65535
CU_PATH_RE = re.compile(r"^/[A-Za-z0-9._~%/-]{0,127}$")            # = _prov_valid_path
CU_NAME_RE = re.compile(r"^[^\x00-\x1f\x7f|;]{1,40}$")             # | и ; — разделители записи
CU_ID_RE = re.compile(r"^custom-[a-z0-9]([a-z0-9-]{0,38}[a-z0-9])?$")

# Проба — синхронный POST, и одна за раз: ей нужен структурированный ответ
# (ip / private / needs_ack), а задание отдаёт только текст. Занято → 409.
_PROBE_LOCK = threading.Lock()

_KV_LINE_RE = re.compile(r"^([a-z_]+)\t(.*)$")


def _cu_fields(body: dict[str, Any]) -> tuple[str, str, str, str]:
    """proto, host, port, path из тела запроса; негодное — BadRequest (400).

    Порт и путь пустыми быть могут (умолчание подставит lib), хост — нет.
    Значение читаем через `is None`, а не `or ""`: JSON-число 0 в порту —
    это негодный порт, а не «по умолчанию».
    """
    def field(name: str) -> str:
        v = body.get(name)
        return "" if v is None else str(v).strip()

    proto = field("proto").lower()
    if proto not in CU_PROTO:
        raise BadRequest(wt("web_cu_bad_proto"))
    host = field("host")
    if not CU_HOST_RE.match(host):
        raise BadRequest(wt("web_cu_bad_host"))
    port = field("port")
    if port and (not CU_PORT_RE.match(port) or int(port) > 65535):
        raise BadRequest(wt("web_cu_bad_port"))
    path = field("path")
    if path and not CU_PATH_RE.match(path):
        raise BadRequest(wt("web_cu_bad_path"))
    if proto != "doh":
        path = ""
    return proto, host, port, path


def _kv_lines(text: str) -> tuple[dict[str, str], str]:
    """Машинные строки «ключ<TAB>значение» — в словарь, остальное — текст
    для оператора. Один вызов bridge() отдаёт и то и другое: bridge_data()
    выбросил бы stderr, а причина отказа (log_error) живёт именно там."""
    kv: dict[str, str] = {}
    rest: list[str] = []
    for line in (text or "").splitlines():
        m = _KV_LINE_RE.match(line)
        if m:
            kv[m.group(1)] = m.group(2).strip()
        else:
            rest.append(line)
    out = "\n".join(rest).strip("\n")
    return kv, (out + "\n") if out else ""


# ── Язык панели ─────────────────────────────────────────────────────────
# Панель обязана говорить на том языке, который выбрали при установке.
# Маркер /opt/godns/.language читается напрямую (сервер работает от root, а
# сам файл 0644 — его же читает и бот). Словарь собирается из
# .i18n-keys/webui-ui*.tsv в static/lang/{ru,en}.json генератором проекта.
#
# Словарь ВПЕЧАТЫВАЕТСЯ в index.html, а не загружается отдельным запросом:
# иначе между отрисовкой и ответом человек видит непереведённый интерфейс,
# а на секретном пути остаётся лишняя строка в журнале доступа.
LANG_MARKER = Path(os.getenv("GODNS_LANG_MARKER", str(GODNS_DIR / ".language")))
LANG_DIR = STATIC_DIR / "lang"
_REQ_LOCAL = threading.local()
_LANG_LOCK = threading.Lock()
_LANG_CACHE: dict[str, tuple[float, dict[str, str]]] = {}
LANG_TTL = 30.0


def _set_request_lang(raw: str | None) -> None:
    code = (raw or "").strip().lower()[:2]
    _REQ_LOCAL.lang = code if code in ("ru", "en") else ""


def _clear_request_lang() -> None:
    _REQ_LOCAL.lang = ""


def server_default_lang() -> str:
    """Server-configured language (ru | en) ignoring per-request header overrides."""
    try:
        code = LANG_MARKER.read_text(encoding="utf-8").strip().lower()[:2]
    except OSError:
        code = ""
    if code not in ("ru", "en"):
        code = cfg("language", "ru")
    return code if code in ("ru", "en") else "ru"


def panel_lang() -> str:
    """Код языка панели: ru | en (с учётом X-GoDNS-Lang текущего запроса)."""
    override = getattr(_REQ_LOCAL, "lang", "")
    if override in ("ru", "en"):
        return override
    return server_default_lang()


def panel_dict() -> tuple[str, dict[str, str]]:
    """(код языка, словарь). Кэш по (коду языка, stat_sig файла): параллельные RU и EN
    вкладки не перезаписывают друг друга, а обновление файла словаря подхватывается мгновенно."""
    code = panel_lang()
    lang_file = LANG_DIR / f"{code}.json"
    sig = _stat_sig(lang_file)
    with _LANG_LOCK:
        hit = _LANG_CACHE.get(code)
        if hit and hit[0] == sig and hit[1]:
            return code, hit[1]
    data: dict[str, str] = {}
    try:
        data = json.loads(lang_file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    with _LANG_LOCK:
        _LANG_CACHE[code] = (sig, data)
    return code, data


# Built-in bilingual fallback strings for v1.1.0 server messages so wt()
# never returns raw keys even before static/lang/*.json merges new keys.
_WEB_FALLBACK: dict[str, tuple[str, str]] = {
    "web_pwd_bad_login": (
        "Логин: 3–32 символа (латиница, цифры, точка, дефис, подчёркивание).",
        "Login must be 3–32 characters (A-Z, a-z, 0-9, ., _, -).",
    ),
    "web_pwd_len": (
        "Пароль должен быть от {0} до {1} символов.",
        "Password must be between {0} and {1} characters.",
    ),
    "web_pwd_bad_chars": (
        "Пароль содержит недопустимые символы.",
        "Password contains invalid characters.",
    ),
    "web_pwd_wrong": (
        "Неверный логин или пароль.",
        "Invalid login or password.",
    ),
    "web_pwd_not_set": (
        "Пароль ещё не задан. Сбросьте его в SSH-меню или войдите по SSH-туннелю.",
        "Password is not set yet. Reset it in the SSH menu or sign in via SSH tunnel.",
    ),
    "web_pwd_locked": (
        "Слишком много попыток входа. Повторите через {0} мин.",
        "Too many sign-in attempts. Try again in {0} min.",
    ),
    "web_pwd_current_wrong": (
        "Текущий пароль указан неверно.",
        "Current password is incorrect.",
    ),
    "web_appearance_bad": (
        "Некорректные параметры оформления панели.",
        "Invalid appearance settings.",
    ),
    "web_user_bad_id": (
        "Некорректный идентификатор пользователя.",
        "Invalid user identifier.",
    ),
    "web_user_not_found": (
        "Пользователь не найден.",
        "User not found.",
    ),
    "web_user_bad_name": (
        "Имя пользователя: от 1 до 64 символов.",
        "User name must be 1 to 64 characters.",
    ),
    "web_user_bad_filter": (
        "Режим фильтрации: global, on или off.",
        "Filter mode must be global, on, or off.",
    ),
    "web_user_bad_note": (
        "Заметка не должна превышать 160 символов.",
        "Note must not exceed 160 characters.",
    ),
    "web_user_bad_token": (
        "Свой токен: 8–48 символов (A-Z, a-z, 0-9, _ и -).",
        "Custom token must be 8–48 characters (A-Z, a-z, 0-9, _, -).",
    ),
    "web_filters_bad_action": (
        "Действие блокировки: nxdomain, zero или refused.",
        "Filter action must be nxdomain, zero, or refused.",
    ),
    "web_filters_bad_schedule": (
        "Расписание обновления: off, 6h, 12h или 24h.",
        "Filter schedule must be off, 6h, 12h, or 24h.",
    ),
    "web_filters_bad_id": (
        "Некорректный идентификатор списка фильтрации.",
        "Invalid filter list identifier.",
    ),
    "web_filters_bad_name": (
        "Укажите название списка (до 80 символов).",
        "Enter a filter list name (up to 80 characters).",
    ),
    "web_filters_bad_url": (
        "Разрешены только корректные ссылки https://…",
        "Only valid https:// filter list URLs are allowed.",
    ),
    "web_filters_preset_keep": (
        "Встроенный список нельзя удалить — его можно выключить.",
        "Built-in filter presets cannot be removed; disable it instead.",
    ),
    "web_filters_bad_rules": (
        "Поле rules должно быть текстом (не более 5 МБ).",
        "Custom rules must be plain text (up to 5 MiB).",
    ),
    "web_filters_sync_busy": (
        "Обновление списков фильтрации уже выполняется.",
        "Filter list synchronization is already running.",
    ),
    "web_filters_bad_domain": (
        "Укажите корректное доменное имя для проверки.",
        "Enter a valid domain name to test.",
    ),
    "web_bind_bad_ip": (
        "Некорректный IP-адрес привязки: {0}",
        "Invalid bind IP address: {0}",
    ),
    "web_bind_not_host_ip": (
        "Адрес {0} не назначен этому серверу.",
        "IP address {0} is not assigned to this server.",
    ),
    "web_bind_ports_equal": (
        "Порты DoH и DoT не могут совпадать.",
        "DoH and DoT ports must be different.",
    ),
    "web_bind_both_none": (
        "Нельзя одновременно отключить IPv4 и IPv6 — выберите хотя бы один адрес привязки.",
        "Cannot disable both IPv4 and IPv6 listeners — enable at least one bind address.",
    ),
    "web_cert_bad_domain": (
        "Укажите корректное доменное имя.",
        "Enter a valid domain name.",
    ),
    "web_cert_bad_email": (
        "Укажите корректный адрес электронной почты или оставьте поле пустым.",
        "Enter a valid email address or leave it empty.",
    ),
    "web_cert_issue_busy": (
        "Выпуск сертификата или фоновая проверка уже выполняется.",
        "Certificate issuance or another background job is already running.",
    ),
    "web_ratelimit_range": (
        "Лимит запросов (QPS): целое число от 0 до 100000.",
        "Rate limit (QPS) must be an integer between 0 and 100000.",
    ),
    "web_ios_dot_fallback": (
        "DoH работает не на 443: профиль Apple переключён на DoT (:853).",
        "DoH is not on port 443: Apple profile falls back to DoT (:853).",
    ),
    "web_ios_need_443": (
        "Профиль iOS/macOS для DoH требует порт 443 (или включённый DoT :853).",
        "Apple DoH profile requires port 443 (or enabled DoT :853).",
    ),
    "web_public_disabled": (
        "Публичный слушатель панели отключён в настройках (работает только 127.0.0.1).",
        "Public TLS panel listener is disabled in config (127.0.0.1 only).",
    ),
    "web_login_sub_both": (
        "Войдите по паролю администратора или одноразовому коду из Telegram-бота.",
        "Sign in with your administrator password or a one-time Telegram bot code.",
    ),
    "web_login_sub_pwd": (
        "Введите логин и пароль администратора веб-панели.",
        "Enter the web panel administrator login and password.",
    ),
    "web_login_sub_unset": (
        "Пароль ещё не задан. Сбросьте его в SSH-меню (Веб-панель → Сбросить пароль) или войдите через SSH-туннель с токеном.",
        "No password is set yet. Issue one in the SSH menu (Web panel → Reset password) or sign in via SSH tunnel token.",
    ),
    "web_login_tab_pwd": ("Пароль", "Password"),
    "web_login_tab_tfa": ("Код в Telegram", "Telegram code"),
    "web_login_lbl_login": ("Логин", "Login"),
    "web_login_lbl_pass": ("Пароль", "Password"),
    "web_login_ph_login": ("admin", "admin"),
    "web_login_ph_pass": ("Введите пароль", "Enter password"),
    "web_login_err_fill_pwd": ("Введите логин и пароль.", "Enter login and password."),
    "web_login_ttl_lbl": ("Срок входа (cookie)", "Keep signed in (cookie)"),
    "web_login_ttl_session": ("Сессия", "Session"),
    "web_login_ttl_session_tip": ("До закрытия браузера", "Until browser closes"),
    "web_login_ttl_12h": ("12 ч", "12h"),
    "web_login_ttl_7d": ("7 дн.", "7d"),
    "web_login_ttl_30d": ("30 дн.", "30d"),
    "web_login_ttl_90d": ("90 дн.", "90d"),
    "web_gh_bad_token": ("Некорректный формат токена GitHub.", "Invalid GitHub token format."),
    "web_gh_bad_branch": ("Ветка обновлений должна быть main или dev.", "Update branch must be main or dev."),
}


def wt(key: str, *args: Any) -> str:
    """Lookup localized server message from static/lang/*.json or built-in fallback."""
    _code, data = panel_dict()
    out = data.get(key)
    if out is None and key in _WEB_FALLBACK:
        ru_txt, en_txt = _WEB_FALLBACK[key]
        out = en_txt if _code == "en" else ru_txt
    if out is None:
        return " ".join([key] + [str(a) for a in args])
    for i, a in enumerate(args):
        out = out.replace("{%d}" % i, str(a))
    return out


def wt_fb(key: str, *args: Any) -> str:
    return wt(key, *args)


# ── v1.1.0 Data Helpers: IP Map, User Stats, Panel Access, Users, Filters ─
USER_ID_RE = re.compile(r"^u_[0-9a-f]{8}$")
USER_TOKEN_RE = re.compile(r"^[A-Za-z0-9_-]{8,48}$")
FILTER_MODES = ("global", "on", "off")
FILTER_ACTIONS = ("nxdomain", "zero", "refused")
FILTER_SCHEDULES = ("off", "6h", "12h", "24h")
FILTER_SOURCE_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,62}$")
FILTER_PRESET_IDS = {"adguard-dns", "oisd-small", "oisd-big", "stevenblack", "hagezi-pro"}
FILTER_TEST_DOMAIN_RE = re.compile(
    r"^[A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?(\.[A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?)+$"
)

_ZERO_USER_STATS: dict[str, Any] = {
    "queries_1h": 0,
    "queries_24h": 0,
    "queries_7d": 0,
    "queries_total": 0,
    "blocked_1h": 0,
    "blocked_24h": 0,
    "blocked_7d": 0,
    "blocked_total": 0,
    "last_seen": 0,
    "series_24h": [],
    "spark_24h": "",
}

_IPMAP_LOCK = threading.Lock()
_IPMAP_CACHE: dict[str, Any] = {"at": 0.0, "data": None, "refreshing": False, "env_sig": None}
IPMAP_STALE_TTL = 60.0


def _ipmap_env_sig() -> tuple[str, str, str]:
    return (
        os.getenv("GODNS_IPMAP_SS_OUT", ""),
        os.getenv("GODNS_IPMAP_ADDR_OUT", ""),
        os.getenv("GODNS_IPMAP_FIXTURE", ""),
    )


def invalidate_ipmap_cache() -> None:
    with _IPMAP_LOCK:
        _IPMAP_CACHE.update({"at": 0.0, "data": None, "refreshing": False, "env_sig": None})
    bump_api_mutation_gen()


def _ip_map_fetch(env_sig: tuple[str, str, str]) -> dict[str, Any]:
    fallback = {
        "components": [],
        "ips": [],
        "all_interfaces": {"verdict_443": "free", "ports": {}, "recommended_doh_port": 443},
    }
    try:
        ipmap_py = PROGRAM_DIR / "lib" / "ipmap.py"
        if not ipmap_py.is_file():
            with _IPMAP_LOCK:
                _IPMAP_CACHE["refreshing"] = False
            return fallback
        env = bridge_env()
        env["GODNS_WEB_PID"] = str(os.getpid())
        code, out, _err = run([sys.executable or "python3", str(ipmap_py), "json"], timeout=10, env=env)
        if code != 0 or not out.strip():
            with _IPMAP_LOCK:
                _IPMAP_CACHE["refreshing"] = False
                cached = _IPMAP_CACHE.get("data")
                return dict(cached) if (cached is not None and _IPMAP_CACHE.get("env_sig") == env_sig) else fallback
        parsed = json.loads(out)
        if not isinstance(parsed, dict):
            with _IPMAP_LOCK:
                _IPMAP_CACHE["refreshing"] = False
            return fallback
        with _IPMAP_LOCK:
            _IPMAP_CACHE.update({
                "data": parsed,
                "at": time.time(),
                "refreshing": False,
                "env_sig": env_sig,
            })
        return dict(parsed)
    except Exception:
        with _IPMAP_LOCK:
            _IPMAP_CACHE["refreshing"] = False
            cached = _IPMAP_CACHE.get("data")
            return dict(cached) if (cached is not None and _IPMAP_CACHE.get("env_sig") == env_sig) else fallback


def ip_map_cached(ttl: float = 10.0, force: bool = False) -> dict[str, Any]:
    now = time.time()
    env_sig = _ipmap_env_sig()
    if not force:
        with _IPMAP_LOCK:
            data = _IPMAP_CACHE.get("data")
            if data is not None and _IPMAP_CACHE.get("env_sig") == env_sig:
                age = now - float(_IPMAP_CACHE.get("at") or 0.0)
                if age < ttl:
                    return dict(data)
                if age < max(ttl, IPMAP_STALE_TTL):
                    if not _IPMAP_CACHE.get("refreshing"):
                        _IPMAP_CACHE["refreshing"] = True
                        _BG_POOL.submit(_ip_map_fetch, env_sig)
                    return dict(data)
    return _ip_map_fetch(env_sig)


def _norm_user_stats(raw: Any) -> dict[str, Any]:
    out = dict(_ZERO_USER_STATS)
    if isinstance(raw, dict):
        for k in _ZERO_USER_STATS:
            if k in raw:
                out[k] = raw[k]
    return out


_USTATS_LOCK = threading.Lock()
_USTATS_CACHE: dict[str, Any] = {"key": None, "at": 0.0, "data": None}
USTATS_CACHE_TTL = 5.0


def invalidate_user_stats_cache() -> None:
    with _USTATS_LOCK:
        _USTATS_CACHE.update({"key": None, "at": 0.0, "data": None})
    bump_api_mutation_gen()


def user_stats_map() -> dict[str, dict[str, Any]]:
    stats_py = PROGRAM_DIR / "lib" / "stats.py"
    if not stats_py.is_file() or not USER_STATS_FILE.is_file():
        return {}
    now_override = os.getenv("GODNS_STATS_NOW", "").strip()
    try:
        st = USER_STATS_FILE.stat()
        cache_key = (str(USER_STATS_FILE), st.st_mtime_ns, st.st_size, now_override)
    except OSError:
        return {}
    with _USTATS_LOCK:
        if _USTATS_CACHE["key"] == cache_key and _USTATS_CACHE["data"] is not None:
            return dict(_USTATS_CACHE["data"])
    cmd = [sys.executable or "python3", str(stats_py), "user-report", str(USER_STATS_FILE), "--json"]
    if now_override.isdigit():
        cmd.extend(["--now", now_override])
    code, out, _err = run(cmd, timeout=10)
    if code != 0 or not out.strip():
        return {}
    try:
        parsed = json.loads(out)
        if not isinstance(parsed, dict):
            return {}
    except Exception:
        return {}
    with _USTATS_LOCK:
        _USTATS_CACHE.update({"key": cache_key, "at": time.time(), "data": parsed})
    return dict(parsed)


def _clean_user_obj(raw: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": str(raw.get("id") or ""),
        "name": str(raw.get("name") or ""),
        "slug": str(raw.get("slug") or ""),
        "path": str(raw.get("path") or ""),
        "doh_url": str(raw.get("doh_url") or ""),
        "dot_host": str(raw.get("dot_host") or ""),
        "enabled": bool(raw.get("enabled", True)),
        "sni_enabled": bool(raw.get("sni_enabled", True)),
        "filter_mode": str(raw.get("filter_mode") or "global"),
        "note": str(raw.get("note") or ""),
        "created_at": str(raw.get("created_at") or ""),
        "stats": _norm_user_stats(raw.get("stats")),
    }


def _users_summary_fast() -> dict[str, int]:
    try:
        raw = json.loads(USERS_FILE.read_text(encoding="utf-8"))
        users = raw.get("users") if isinstance(raw, dict) else []
        if not isinstance(users, list):
            users = []
    except Exception:
        users = []
    total = len(users)
    active = sum(1 for u in users if isinstance(u, dict) and bool(u.get("enabled", True)))
    return {"total": total, "active": active}


def _filters_summary_fast() -> dict[str, Any]:
    enabled = cfg("filters_enabled", "no") == "yes"
    action = cfg("filters_action", "nxdomain") or "nxdomain"
    total_rules = 0
    try:
        meta = json.loads((FILTERS_VAR / "meta.json").read_text(encoding="utf-8"))
        if isinstance(meta, dict):
            total_rules = int(meta.get("total_effective") or 0)
    except Exception:
        total_rules = 0
    sources_enabled = 0
    try:
        sdoc = json.loads((FILTERS_ETC / "sources.json").read_text(encoding="utf-8"))
        if isinstance(sdoc, dict) and isinstance(sdoc.get("sources"), list):
            sources_enabled = sum(
                1 for s in sdoc["sources"] if isinstance(s, dict) and bool(s.get("enabled", False))
            )
    except Exception:
        sources_enabled = 0
    ust = _norm_user_stats(user_stats_map().get("_global"))
    return {
        "enabled": enabled,
        "action": action,
        "total_rules": total_rules,
        "sources_enabled": sources_enabled,
        "blocked_24h": int(ust.get("blocked_24h") or 0),
        "blocked_total": int(ust.get("blocked_total") or 0),
    }


def _ssh_port() -> str:
    env_p = os.getenv("GODNS_SSH_PORT", "").strip()
    if env_p.isdigit() and 1 <= int(env_p) <= 65535:
        return env_p
    try:
        for raw_line in SSHD_CONFIG.read_text(encoding="utf-8", errors="ignore").splitlines():
            line = raw_line.split("#", 1)[0].strip()
            if not line:
                continue
            parts = line.split()
            if len(parts) >= 2 and parts[0].lower() == "port" and parts[1].isdigit():
                p = int(parts[1])
                if 1 <= p <= 65535:
                    return str(p)
    except OSError:
        pass
    return "22"


_IPV4_DOC_NETS = (
    ipaddress.IPv4Network("192.0.2.0/24"),
    ipaddress.IPv4Network("198.51.100.0/24"),
    ipaddress.IPv4Network("203.0.113.0/24"),
)
_IPV6_DOC_NET = ipaddress.IPv6Network("2001:db8::/32")


def _is_public_ssh_ip(raw_ip: str) -> str:
    try:
        ip_obj = ipaddress.ip_address((raw_ip or "").strip().strip("[]"))
    except ValueError:
        return ""
    if isinstance(ip_obj, ipaddress.IPv4Address):
        if any(ip_obj in net for net in _IPV4_DOC_NETS) or (ip_obj.is_global and not ip_obj.is_private):
            return str(ip_obj)
        return ""
    if isinstance(ip_obj, ipaddress.IPv6Address):
        if ip_obj in _IPV6_DOC_NET or (ip_obj.is_global and not ip_obj.is_private):
            return str(ip_obj)
    return ""


def _server_ssh_target(ip_map: dict[str, Any] | None = None) -> str:
    wb = effective_webui_bind_ip()
    pub_wb = _is_public_ssh_ip(wb) if wb else ""
    if pub_wb:
        return pub_wb
    imap = ip_map if ip_map is not None else ip_map_cached(ttl=30.0)
    ips = [x for x in (imap.get("ips") or []) if isinstance(x, dict) and x.get("ip")]
    for fam in (4, 6):
        for item in ips:
            if item.get("family") == fam and item.get("is_public", True) and item.get("is_primary"):
                cand = _is_public_ssh_ip(str(item["ip"]))
                if cand:
                    return cand
        for item in ips:
            if item.get("family") == fam and item.get("is_public", True):
                cand = _is_public_ssh_ip(str(item["ip"]))
                if cand:
                    return cand
    dom = cfg("domain").strip()
    if dom:
        return dom
    if wb:
        try:
            return str(ipaddress.ip_address(wb))
        except ValueError:
            pass
    for item in ips:
        if item.get("family") == 4:
            return str(item["ip"])
    return "SERVER_IP"


def panel_access_payload(include_qr: bool = True) -> dict[str, Any]:
    dom = cfg("domain").strip()
    cert, key = cert_paths()
    has_cert = bool(dom and cert and key and Path(cert).is_file() and Path(key).is_file())
    pub_en = public_panel_enabled()
    pub_url = panel_public_url() if pub_en else ""
    local_port = str(cfg("webui_local_port", "8642") or "8642")
    ssh_port = _ssh_port()
    srv_host = _server_ssh_target()
    if ssh_port != "22":
        ssh_cmd = f"ssh -p {ssh_port} -L {local_port}:127.0.0.1:{local_port} root@{srv_host}"
    else:
        ssh_cmd = f"ssh -L {local_port}:127.0.0.1:{local_port} root@{srv_host}"
    rec = password_record()
    admins = _bot_admin_ids()
    bot_ok = bool(_bot_token_from_env() and admins)
    return {
        "public_enabled": pub_en,
        "has_cert": has_cert,
        "domain": dom,
        "cert_until": expiry_dates()["cert"] if (dom and has_cert) else "",
        "cert_days": cert_days_left(cert) if (dom and has_cert) else None,
        "public_url": pub_url,
        "public_qr_svg": (_qr_svg(pub_url) if (include_qr and pub_url and has_cert) else ""),
        "webui_port": str(cfg("webui_port", "")),
        "webui_bind_ip": effective_webui_bind_ip(),
        "local_port": local_port,
        "local_url": f"http://127.0.0.1:{local_port}/",
        "ssh_tunnel_cmd": ssh_cmd,
        "token_file": str(TOKEN_FILE),
        "trust_tunnel": trust_tunnel_enabled(),
        "password": {
            "set": bool(rec),
            "login": password_login(),
            "updated": str(rec.get("updated") or ""),
        },
        "bot": {
            "configured": bot_ok,
            "admins_count": len(admins) if bot_ok else 0,
        },
        "miniapp": {
            "available": bool(bot_ok and pub_en and has_cert and pub_url),
        },
    }


def compute_multi_ip_hint(imap: dict[str, Any] | None) -> dict[str, Any]:
    """Return normalized multi_ip_hint (honors ipmap.py's object or derives defensively from ips)."""
    data = imap if isinstance(imap, dict) else {}
    existing = data.get("multi_ip_hint")
    if isinstance(existing, dict) and "recommended_dedicated_ip" in existing:
        return {
            "has_multiple_public_v4": bool(existing.get("has_multiple_public_v4")),
            "free_dedicated_ips": [str(x) for x in (existing.get("free_dedicated_ips") or []) if x],
            "primary_443_busy": bool(existing.get("primary_443_busy")),
            "primary_443_owner": str(existing.get("primary_443_owner") or ""),
            "recommended_dedicated_ip": str(existing.get("recommended_dedicated_ip") or ""),
        }
    ips = [x for x in (data.get("ips") or []) if isinstance(x, dict)]
    pub_v4 = [
        x for x in ips
        if (x.get("family") == 4 or (not x.get("family") and ":" not in str(x.get("ip") or "")))
        and x.get("is_public") is not False
        and str(x.get("ip") or "").strip()
    ]

    def _busy443(p: Any) -> bool:
        return isinstance(p, dict) and str(p.get("state") or "free") not in ("", "free", "self", "ours")

    free_ips = [str(x["ip"]) for x in pub_v4 if not _busy443((x.get("ports") or {}).get("443"))]
    primary = next((x for x in pub_v4 if x.get("is_primary")), pub_v4[0] if pub_v4 else None)
    prim_p443 = (primary.get("ports") or {}).get("443") if primary else {}
    all_if = data.get("all_interfaces") if isinstance(data.get("all_interfaces"), dict) else {}
    all_p443 = ((all_if.get("ports_v4") or all_if.get("ports") or {}).get("443")) or {}
    prim_busy = _busy443(prim_p443) or _busy443(all_p443)
    prim_owner = str(
        (prim_p443.get("owner") or prim_p443.get("process") or "") if isinstance(prim_p443, dict) and _busy443(prim_p443) else ""
    ) or str(
        (all_p443.get("owner") or all_p443.get("process") or "") if isinstance(all_p443, dict) and _busy443(all_p443) else ""
    )
    secondary_free = [str(x["ip"]) for x in pub_v4 if x is not primary and str(x["ip"]) in free_ips]
    rec_ip = secondary_free[0] if (len(pub_v4) > 1 and secondary_free) else ""
    return {
        "has_multiple_public_v4": len(pub_v4) > 1,
        "free_dedicated_ips": free_ips,
        "primary_443_busy": prim_busy,
        "primary_443_owner": prim_owner,
        "recommended_dedicated_ip": rec_ip,
    }


def _ip_cert_info() -> dict[str, Any]:
    ip_c, _ip_k, ip_kind = ip_cert_paths()
    info: dict[str, Any] = {"kind": "", "hours_left": None, "expires_at": "", "fingerprint": ""}
    if ip_c:
        ci = _cert_info_cached(ip_c)
        is_self = (ip_kind == "self") or bool(ci.get("self_signed"))
        info["kind"] = "self" if is_self else ("le" if ip_kind == "ip" else ip_kind)
        exp_ep = ci.get("expires_epoch")
        if exp_ep is not None:
            info["hours_left"] = max(0, int((float(exp_ep) - time.time()) // 3600))
            info["expires_at"] = datetime.fromtimestamp(float(exp_ep), tz=timezone.utc).strftime("%Y-%m-%d")
        if is_self:
            info["fingerprint"] = str(ci.get("sha256") or "")
    return info


def _overview_caches_warm(dom: str) -> bool:
    now = time.time()
    env_sig = _ipmap_env_sig()
    with _IPMAP_LOCK:
        if _IPMAP_CACHE.get("data") is None or _IPMAP_CACHE.get("env_sig") != env_sig:
            return False
        if (now - float(_IPMAP_CACHE.get("at") or 0.0)) >= IPMAP_STALE_TTL:
            return False
    with _SVC_LOCK:
        if not _SVC_CACHE.get("state") or (now - float(_SVC_CACHE.get("at") or 0.0)) >= SVC_STALE_TTL:
            return False
    d_stamp = _drift_stamp()
    with _DRIFT_LOCK:
        if _DRIFT is None or _DRIFT[0] != d_stamp:
            return False
    if dom:
        ekey = _expiry_cache_key()
        with _EXPIRY_LOCK:
            if _EXPIRY_CACHE.get("value") is None or _EXPIRY_CACHE.get("key") != ekey:
                return False
    if STATS_FILE.is_file():
        st_sig = _stat_sig(STATS_FILE)
        if st_sig is None:
            return False
        skey = (str(STATS_FILE), st_sig[0], st_sig[1], os.getenv("GODNS_STATS_NOW", ""))
        lang = panel_lang()
        with _STATS_LOCK:
            slot = _STATS_BY_LANG.get(lang)
            if not slot or slot.get("key") != skey or slot.get("data") is None:
                return False
    return True


def overview_payload() -> dict[str, Any]:
    dom = cfg("domain")
    cert, _key = cert_paths()
    policy = cfg("policy")
    doh_p = cfg("doh_port")
    dot_p = cfg("dot_port", "853")
    dot_on = cfg("dot_enabled", "no") == "yes"
    req_lang = panel_lang()

    if _overview_caches_warm(dom):
        # Zero-subprocess, zero-thread-switch hot path (<0.5ms)
        _exp = expiry_dates() if dom else {"registered": "", "reg_status": "pending", "cert": ""}
        imap = ip_map_cached(ttl=10.0)
        svc = service_state()
        c_days = cert_days_left(cert) if dom else None
        ups = upstream_names()
        drifted = drift()
        st_data = stats_payload()
        u_sum = _users_summary_fast()
        f_sum = _filters_summary_fast()
    else:
        def _with_lang(fn, *args, **kwargs):
            _set_request_lang(req_lang)
            try:
                return fn(*args, **kwargs)
            finally:
                _clear_request_lang()

        f_exp = _BG_POOL.submit(_with_lang, expiry_dates) if dom else None
        f_imap = _BG_POOL.submit(_with_lang, ip_map_cached, 10.0)
        f_svc = _BG_POOL.submit(_with_lang, service_state)
        f_days = _BG_POOL.submit(_with_lang, cert_days_left, cert) if dom else None
        f_ups = _BG_POOL.submit(_with_lang, upstream_names)
        f_drift = _BG_POOL.submit(_with_lang, drift)
        f_stats = _BG_POOL.submit(_with_lang, stats_payload)
        f_usum = _BG_POOL.submit(_with_lang, _users_summary_fast)
        f_fsum = _BG_POOL.submit(_with_lang, _filters_summary_fast)

        _exp = f_exp.result() if f_exp else {"registered": "", "reg_status": "pending", "cert": ""}
        imap = f_imap.result()
        svc = f_svc.result()
        c_days = f_days.result() if f_days else None
        ups = f_ups.result()
        drifted = f_drift.result()
        st_data = f_stats.result()
        u_sum = f_usum.result()
        f_sum = f_fsum.result()

    neighbours = [
        {
            "id": str(c.get("id") or ""),
            "name": str(c.get("name") or ""),
            "active": bool(c.get("active")),
            "domain": str(c.get("domain") or ""),
            "summary": str(c.get("summary") or ""),
        }
        for c in (imap.get("components") or [])
        if isinstance(c, dict) and c.get("active") and c.get("id") != "godns" and not c.get("loopback_only")
    ]
    bot_ok = bool(_bot_token_from_env() and _bot_admin_ids())
    cmode = cfg("cert_mode", "domain" if dom else "").strip().lower()
    chost = cfg("cert_host", "").strip()
    ip_cert_info = _ip_cert_info()
    return {
        "service": svc,
        "engine": "dnsdist",
        "version": cfg("godns_version", VERSION_FALLBACK),
        "domain": dom,
        "cert_mode": cmode,
        "cert_host": chost,
        "ip_cert": ip_cert_info,
        "cert_days": c_days,
        "cert_until": _exp["cert"],
        "domain_paid_until": _exp["registered"],
        "domain_paid_status": _exp["reg_status"],
        "doh_port": doh_p,
        "doh_url": doh_url(),
        "dot_enabled": dot_on,
        "dot_port": dot_p,
        "dot_addr": (f"{dom}:{dot_p}" if (dot_on and dom) else ""),
        "bind_ip": _norm_bind_ip4(cfg("bind_ip", "")),
        "bind_ip6": _norm_bind_ip6(cfg("bind_ip6", ""), cfg("bind_ip", "")),
        "policy": policy,
        "policy_label": policy_label(policy),
        "upstreams": ups,
        "drift": drifted,
        "stats": st_data,
        "users_summary": u_sum,
        "filters_summary": f_sum,
        "sni_summary": _sni_summary_fast(),
        "neighbours": neighbours,
        "multi_ip_hint": compute_multi_ip_hint(imap),
        "panel_access": {
            "public_url": panel_public_url() if public_panel_enabled() else "",
            "password_set": password_configured(),
            "bot_configured": bot_ok,
            "local_port": str(cfg("webui_local_port", "8642") or "8642"),
        },
    }


def _cert_has_wildcard(cert: str, domain: str) -> bool:
    if not cert or not domain:
        return False
    meta = cert_meta(cert)
    sans = [s.strip().lower() for s in (meta.get("san") or "").split(",") if s.strip()]
    return f"*.{domain.lower()}" in sans


def _cert_san_set(cert: str) -> set[str]:
    if not cert:
        return set()
    meta = cert_meta(cert)
    return {s.strip().lower() for s in (meta.get("san") or "").split(",") if s.strip()}


def _build_user_doh_url(domain: str, doh_port: str, rel_path: str) -> str:
    dom = (domain or "").strip()
    port = (doh_port or "443").strip() or "443"
    p = (rel_path or "").lstrip("/")
    if not dom or not p:
        return ""
    host_fmt = f"[{dom.strip('[]')}]" if ":" in dom else dom
    if port == "443":
        return f"https://{host_fmt}/{p}"
    return f"https://{host_fmt}:{port}/{p}"


def _enrich_user_direct(raw_u: dict[str, Any], dom: str, doh_p: str,
                        sans: set[str], smap: dict[str, Any],
                        doh_host: str = "") -> dict[str, Any]:
    uid = str(raw_u.get("id") or "")
    slug = str(raw_u.get("slug") or "")
    upath = str(raw_u.get("path") or "")
    dom_lc = dom.lower()
    cand_dot = f"{slug}.{dom}" if (dom and slug) else ""
    covered = bool(
        cand_dot
        and (f"*.{dom_lc}" in sans or cand_dot.lower() in sans)
    )
    eff_doh_host = doh_host or dom
    return {
        "id": uid,
        "name": str(raw_u.get("name") or ""),
        "slug": slug,
        "path": upath,
        "doh_url": _build_user_doh_url(eff_doh_host, doh_p, upath),
        "dot_host": cand_dot if covered else "",
        "enabled": bool(raw_u.get("enabled", True)),
        "sni_enabled": bool(raw_u.get("sni_enabled", True)),
        "filter_mode": str(raw_u.get("filter_mode") or "global"),
        "note": str(raw_u.get("note") or ""),
        "created_at": str(raw_u.get("created_at") or ""),
        "stats": _norm_user_stats(smap.get(uid)),
    }


def _read_users_store_direct() -> list[dict[str, Any]] | None:
    """Fast direct read of USERS_FILE via symlink-safe JSON cache; returns None if missing/malformed."""
    doc = _json_file_cached_nosymlink(USERS_FILE)
    if not isinstance(doc, dict) or not isinstance(doc.get("users"), list):
        return None
    return [u for u in doc["users"] if isinstance(u, dict)]


def _empty_sni_win_stat() -> dict[str, int]:
    return {"conns": 0, "bytes_up": 0, "bytes_down": 0, "bytes_total": 0}


def _empty_sni_win_map() -> dict[str, dict[str, int]]:
    return {w: _empty_sni_win_stat() for w in ("1h", "24h", "7d", "30d")}


def _safe_qdb_telemetry() -> dict[str, dict[str, Any]]:
    try:
        qdb = query_db()
        res = qdb.user_telemetry()
        return res if isinstance(res, dict) else {}
    except Exception:
        return {}


_SNI_SERIES_LENS: dict[str, int] = {"1h": 30, "24h": 24, "7d": 28, "30d": 30}


def _norm_user_series(raw: Any) -> dict[str, list[int]]:
    out: dict[str, list[int]] = {}
    src = raw if isinstance(raw, dict) else {}
    for wk, n in _SNI_SERIES_LENS.items():
        arr = src.get(wk)
        if isinstance(arr, list) and len(arr) == n:
            out[wk] = [max(0, int(v or 0)) for v in arr]
        else:
            out[wk] = [0] * n
    return out


def _server_own_ips_set() -> set[str]:
    """Return normalized set of this server's own IP addresses (loopback + configured + local host interfaces)."""
    own: set[str] = {"127.0.0.1", "::1"}

    def _add(raw: Any) -> None:
        s = str(raw or "").strip().strip("[]").split("/", 1)[0]
        if not s or s.lower() in {"all", "none", "off", "*", "0.0.0.0", "::"}:
            return
        try:
            ip_obj = ipaddress.ip_address(s)
        except ValueError:
            return
        if isinstance(ip_obj, ipaddress.IPv6Address) and ip_obj.ipv4_mapped is not None:
            ip_obj = ip_obj.ipv4_mapped
        if ip_obj.is_unspecified or ip_obj.is_multicast:
            return
        own.add(str(ip_obj))

    for k in ("bind_ip", "bind_ip6", "sni_spoof_ipv4", "sni_spoof_ipv6"):
        _add(cfg(k, ""))

    with _IPMAP_LOCK:
        im = _IPMAP_CACHE.get("data")
    if isinstance(im, dict):
        for item in im.get("ips") or ():
            if isinstance(item, dict):
                _add(item.get("ip"))
        for k in ("ip", "ipv4", "ipv6"):
            _add(im.get(k))

    try:
        hips = discover_host_ips()
        for x in hips.get("v4") or ():
            _add(x)
        for x in hips.get("v6") or ():
            _add(x)
    except Exception:
        pass

    if not os.getenv("GODNS_PUBLIC_IPS", "").strip():
        try:
            sp = _sni_proxy_mod()
            for x in sp._discover_local_ips():
                _add(x)
        except Exception:
            pass

    return own


def _is_server_own_ip(raw_ip: Any, own_ips: set[str]) -> bool:
    s = str(raw_ip or "").strip().strip("[]").split("/", 1)[0]
    if not s:
        return False
    try:
        ip_obj = ipaddress.ip_address(s)
    except ValueError:
        return False
    if isinstance(ip_obj, ipaddress.IPv6Address) and ip_obj.ipv4_mapped is not None:
        ip_obj = ip_obj.ipv4_mapped
    # Always exclude loopback (127.0.0.0/8 incl. 127.83.78.0/24, ::1), unspecified, multicast
    if ip_obj.is_loopback or ip_obj.is_unspecified or ip_obj.is_multicast:
        return True
    return str(ip_obj) in own_ips


def _norm_dev_proto(uid: str, proto_s: str, existing: str = "") -> str:
    p = (proto_s or "").strip()
    ex = (existing or "").strip()
    if uid == "_dot" and p in ("", "SNI"):
        p = "DoT"
    # Never let empty or "SNI" overwrite an established DNS protocol ("DoT" / "DoH")
    if ex in ("DoT", "DoH") and p in ("", "SNI"):
        return ex
    if p:
        return p
    if ex:
        return ex
    return "DoT" if uid == "_dot" else "DoH"


def _safe_qdb_pruned_devices() -> dict[str, float]:
    try:
        qdb = query_db()
        res = qdb.pruned_devices_map()
        return res if isinstance(res, dict) else {}
    except Exception:
        return {}


def _sni_live_auth_prefixes(now_s: float | None = None) -> set[str]:
    """Return set of non-expired device prefixes currently present in authorized_clients.json."""
    ts = float(now_s) if now_s is not None else time.time()
    out: set[str] = set()
    auth_doc = _sni_read_json_nosymlink(SNI_AUTH_FILE)
    raw_clients = auth_doc.get("clients")
    if isinstance(raw_clients, dict):
        for pref_k, rec in raw_clients.items():
            if not isinstance(pref_k, str) or not isinstance(rec, dict):
                continue
            exp_v = rec.get("expires_at")
            if exp_v is not None and not isinstance(exp_v, bool):
                try:
                    if float(exp_v) < ts:
                        continue
                except (TypeError, ValueError):
                    pass
            p = pref_k.strip()
            if p:
                out.add(p)
    return out


def _safe_qdb_detected_devices(own_ips: set[str] | None = None) -> list[dict[str, Any]]:
    try:
        qdb = query_db()
        try:
            qdb.set_own_server_ips(own_ips if own_ips is not None else _server_own_ips_set())
        except Exception:
            pass
        res = qdb.list_detected_devices()
        return res if isinstance(res, list) else []
    except Exception:
        return []


def _build_user_live_stats(
    uid: str,
    legacy_raw: Any,
    telem_map: dict[str, dict[str, Any]],
    sni_win: dict[str, Any],
    sni_running: bool,
    by_client_map: dict[str, dict[str, Any]],
    *,
    series_uid: str | None = None,
) -> dict[str, Any]:
    out = _norm_user_stats(legacy_raw)
    telem = telem_map.get(uid) if isinstance(telem_map.get(uid), dict) else {}
    tw = telem.get("windows") if isinstance(telem.get("windows"), dict) else {}

    def _tw(win_key: str) -> dict[str, int]:
        rec = tw.get(win_key) if isinstance(tw.get(win_key), dict) else {}
        return {
            "queries": int(rec.get("queries") or 0),
            "blocked": int(rec.get("blocked") or 0),
            "sni_queries": int(rec.get("sni_queries") or 0),
            "paused": int(rec.get("paused") or 0),
        }

    w1 = _tw("1h")
    w24 = _tw("24h")
    w7 = _tw("7d")
    w30 = _tw("30d")

    q1 = max(int(out.get("queries_1h") or 0), w1["queries"])
    q24 = max(int(out.get("queries_24h") or 0), w24["queries"], q1)
    q7 = max(int(out.get("queries_7d") or 0), w7["queries"], q24)
    q30 = max(w30["queries"], q7)
    qtot = max(int(out.get("queries_total") or 0), q30)

    b1 = max(int(out.get("blocked_1h") or 0), w1["blocked"])
    b24 = max(int(out.get("blocked_24h") or 0), w24["blocked"], b1)
    b7 = max(int(out.get("blocked_7d") or 0), w7["blocked"], b24)
    b30 = max(w30["blocked"], b7)
    btot = max(int(out.get("blocked_total") or 0), b30)

    last_seen_ms = int(telem.get("last_seen_ms") or 0)
    legacy_ls = int(out.get("last_seen") or 0)
    merged_ls = max(legacy_ls, int(last_seen_ms // 1000)) if last_seen_ms > 0 else legacy_ls
    if last_seen_ms == 0 and merged_ls > 0:
        last_seen_ms = merged_ls * 1000
    last_outcome = str(telem.get("last_outcome") or "")
    last_domain = str(telem.get("last_domain") or "")
    if "last_active_seen_ms" in telem:
        last_active_seen_ms = int(telem.get("last_active_seen_ms") or 0)
        last_active_domain = str(telem.get("last_active_domain") or "")
    else:
        last_active_seen_ms = 0 if last_outcome == "paused" else last_seen_ms
        last_active_domain = "" if last_outcome == "paused" else last_domain

    u_sni_raw = (sni_win.get("by_user") or {}).get(uid)
    u_sni_wins: dict[str, dict[str, int]] = {}
    for wk in ("1h", "24h", "7d", "30d"):
        sr = u_sni_raw.get(wk) if isinstance(u_sni_raw, dict) and isinstance(u_sni_raw.get(wk), dict) else {}
        up_w = int(sr.get("bytes_up") or 0)
        dn_w = int(sr.get("bytes_down") or 0)
        u_sni_wins[wk] = {
            "conns": int(sr.get("conns") or 0),
            "bytes_up": up_w,
            "bytes_down": dn_w,
            "bytes_total": int(sr.get("bytes_total") or (up_w + dn_w)),
        }

    act_map = sni_win.get("active_by_user") if sni_running and isinstance(sni_win.get("active_by_user"), dict) else {}
    active_conns = int(act_map.get(uid) or 0)

    bc = by_client_map.get(uid) if isinstance(by_client_map.get(uid), dict) else {}
    sni_conns_tot = max(int(bc.get("conns") or 0), u_sni_wins["30d"]["conns"])
    sni_dn_tot = max(int(bc.get("bytes_down") or 0), u_sni_wins["30d"]["bytes_down"])
    sni_up_tot = max(int(bc.get("bytes_up") or 0), u_sni_wins["30d"]["bytes_up"])

    merged_q = {"1h": q1, "24h": q24, "7d": q7, "30d": q30}
    merged_b = {"1h": b1, "24h": b24, "7d": b7, "30d": b30}
    merged_sq = {"1h": w1["sni_queries"], "24h": w24["sni_queries"], "7d": w7["sni_queries"], "30d": w30["sni_queries"]}
    merged_paused = {"1h": w1["paused"], "24h": w24["paused"], "7d": w7["paused"], "30d": w30["paused"]}
    windows_out: dict[str, dict[str, int]] = {}
    for wk in ("1h", "24h", "7d", "30d"):
        sw = u_sni_wins[wk]
        windows_out[wk] = {
            "queries": merged_q[wk],
            "blocked": merged_b[wk],
            "sni_queries": merged_sq[wk],
            "paused": merged_paused[wk],
            "sni_bytes_down": sw["bytes_down"],
            "sni_bytes_up": sw["bytes_up"],
            "sni_conns": sw["conns"],
        }

    user_series_map = sni_win.get("user_series") if isinstance(sni_win.get("user_series"), dict) else {}
    sni_series_out = _norm_user_series(user_series_map.get(series_uid or uid))

    out.update({
        "queries_1h": q1,
        "queries_24h": q24,
        "queries_7d": q7,
        "queries_30d": q30,
        "queries_total": qtot,
        "blocked_1h": b1,
        "blocked_24h": b24,
        "blocked_7d": b7,
        "blocked_30d": b30,
        "blocked_total": btot,
        "last_seen": merged_ls,
        "last_seen_ms": last_seen_ms,
        "last_domain": last_domain,
        "last_ip": str(telem.get("last_ip") or ""),
        "last_proto": str(telem.get("last_proto") or ""),
        "last_outcome": last_outcome,
        "last_active_seen_ms": last_active_seen_ms,
        "last_active_domain": last_active_domain,
        "paused_seen_ms": int(telem.get("paused_seen_ms") or 0),
        "active_conns": active_conns,
        "sni_series": sni_series_out,
        "sni": {
            "active_conns": active_conns,
            "conns_total": sni_conns_tot,
            "bytes_down": sni_dn_tot,
            "bytes_up": sni_up_tot,
            "windows": u_sni_wins,
        },
        "windows": windows_out,
    })
    return out


def _build_user_devices_view(
    uid: str,
    user_enabled: bool,
    user_sni_enabled: bool,
    telem_map: dict[str, dict[str, Any]],
    detected_by_prefix: dict[str, dict[str, Any]],
    sni_win: dict[str, Any],
    sni_running: bool,
    blocked_nets: list[ipaddress.IPv4Network | ipaddress.IPv6Network],
    own_ips: set[str] | None = None,
    *,
    pruned_map: dict[str, float] | None = None,
    live_auth_prefixes: set[str] | None = None,
    acl_mode: str = "authorized",
) -> list[dict[str, Any]]:
    eff_own = own_ips if own_ips is not None else _server_own_ips_set()
    eff_pruned = pruned_map if pruned_map is not None else _safe_qdb_pruned_devices()
    eff_auth = live_auth_prefixes if live_auth_prefixes is not None else _sni_live_auth_prefixes()
    acl_open = str(acl_mode or "authorized").strip().lower() in ("all", "open")
    by_dev = sni_win.get("by_device") if isinstance(sni_win.get("by_device"), dict) else {}
    act_dev = sni_win.get("active_by_device") if sni_running and isinstance(sni_win.get("active_by_device"), dict) else {}
    acc: dict[str, dict[str, Any]] = {}

    def _is_live_auth(pref: str) -> bool:
        if acl_open:
            return True
        if not pref:
            return False
        if pref in eff_auth:
            return True
        dd = detected_by_prefix.get(pref)
        return bool(isinstance(dd, dict) and dd.get("authorized"))

    def _ensure_dev(pref: str, ip_s: str, proto_s: str) -> dict[str, Any] | None:
        eff_ip = ip_s or (pref.split("/", 1)[0] if pref else "")
        if _is_server_own_ip(eff_ip, eff_own):
            return None
        key = pref or f"ip:{eff_ip}"
        rec = acc.get(key)
        if rec is None:
            dev_ok = not _sni_prefix_matches_blocked(pref, eff_ip, blocked_nets) if (pref or eff_ip) else True
            eff_u_sni = bool(user_enabled and user_sni_enabled)
            rec = {
                "prefix": pref,
                "ip": eff_ip,
                "proto": _norm_dev_proto(uid, proto_s),
                "last_seen": 0,
                "last_seen_ms": 0,
                "last_domain": "",
                "queries_24h": 0,
                "user_sni_enabled": bool(user_sni_enabled),
                "device_sni_enabled": bool(dev_ok),
                "authorized": bool(eff_u_sni and dev_ok and _is_live_auth(pref)),
                "sni_bytes_down": 0,
                "sni_bytes_up": 0,
                "sni_conns": 0,
                "active_conns": int(act_dev.get(pref) or 0) if pref else 0,
                "last_host": "",
            }
            acc[key] = rec
        else:
            rec["proto"] = _norm_dev_proto(uid, proto_s, rec["proto"])
        return rec

    telem_u = telem_map.get(uid) if isinstance(telem_map.get(uid), dict) else {}
    for td in (telem_u.get("devices") if isinstance(telem_u.get("devices"), list) else []):
        if not isinstance(td, dict):
            continue
        pref = str(td.get("prefix") or "").strip()
        ip_s = str(td.get("ip") or "").strip()
        if not pref and not ip_s:
            continue
        rec = _ensure_dev(pref, ip_s, str(td.get("proto") or ""))
        if rec is None:
            continue
        lts_ms = int(td.get("last_seen_ms") or 0)
        if lts_ms >= rec["last_seen_ms"]:
            rec["last_seen_ms"] = lts_ms
            rec["last_seen"] = max(rec["last_seen"], int(lts_ms // 1000))
            if td.get("last_domain"):
                rec["last_domain"] = str(td["last_domain"])
            if ip_s:
                rec["ip"] = ip_s
            if td.get("proto"):
                rec["proto"] = _norm_dev_proto(uid, str(td["proto"]), rec["proto"])
        rec["queries_24h"] = max(rec["queries_24h"], int(td.get("queries_24h") or 0))

    for pref, dd in detected_by_prefix.items():
        if str(dd.get("user_id") or "") != uid:
            continue
        ip_s = str(dd.get("ip") or pref.split("/", 1)[0])
        rec = _ensure_dev(pref, ip_s, str(dd.get("proto") or ""))
        if rec is None:
            continue
        ls_s = int(dd.get("last_seen") or 0)
        if ls_s > rec["last_seen"]:
            rec["last_seen"] = ls_s
        if ls_s * 1000 > rec["last_seen_ms"]:
            rec["last_seen_ms"] = ls_s * 1000
        dev_ok = bool(dd.get("device_sni_enabled", True)) and (not _sni_prefix_matches_blocked(pref, ip_s, blocked_nets))
        rec["device_sni_enabled"] = dev_ok
        rec["user_sni_enabled"] = bool(user_sni_enabled)
        rec["authorized"] = bool(user_enabled and user_sni_enabled and dev_ok)

    for pref, sd in by_dev.items():
        if not isinstance(sd, dict) or str(sd.get("user_id") or "") != uid:
            continue
        ip_s = str(sd.get("ip") or pref.split("/", 1)[0])
        rec = _ensure_dev(pref, ip_s, "SNI")
        if rec is None:
            continue
        rec["sni_bytes_down"] = int(sd.get("bytes_down") or 0)
        rec["sni_bytes_up"] = int(sd.get("bytes_up") or 0)
        rec["sni_conns"] = int(sd.get("conns") or 0)
        rec["active_conns"] = int(act_dev.get(pref) or 0)
        if sd.get("last_host"):
            rec["last_host"] = str(sd["last_host"])
        ls_s = int(sd.get("last_seen") or 0)
        if ls_s > rec["last_seen"]:
            rec["last_seen"] = ls_s
        if ls_s * 1000 > rec["last_seen_ms"]:
            rec["last_seen_ms"] = ls_s * 1000

    # Also fill SNI counters for devices already matched via DNS/detected & suppress pruned historical entries
    visible_devs: list[dict[str, Any]] = []
    for rec in acc.values():
        pref = rec["prefix"]
        if pref and pref in by_dev and isinstance(by_dev[pref], dict):
            sd = by_dev[pref]
            rec["sni_bytes_down"] = max(rec["sni_bytes_down"], int(sd.get("bytes_down") or 0))
            rec["sni_bytes_up"] = max(rec["sni_bytes_up"], int(sd.get("bytes_up") or 0))
            rec["sni_conns"] = max(rec["sni_conns"], int(sd.get("conns") or 0))
            if not rec["last_host"] and sd.get("last_host"):
                rec["last_host"] = str(sd["last_host"])
            rec["active_conns"] = max(rec["active_conns"], int(act_dev.get(pref) or 0))
        if pref and pref not in detected_by_prefix and int(rec["active_conns"]) == 0 and bool(rec["device_sni_enabled"]):
            pruned_ts = float(eff_pruned.get(pref) or 0.0)
            if pruned_ts > 0.0 and float(rec["last_seen"] or 0) <= pruned_ts:
                continue
        rec["authorized"] = bool(user_enabled and user_sni_enabled and rec["device_sni_enabled"] and _is_live_auth(pref))
        visible_devs.append(rec)

    devs = sorted(
        visible_devs,
        key=lambda d: (-int(d["active_conns"]), -int(d["last_seen_ms"]), -int(d["sni_bytes_down"]), d["prefix"]),
    )
    return devs[:32]


def users_payload(*, _ctx_out: dict[str, Any] | None = None) -> dict[str, Any]:
    dom = cfg("domain").strip()
    doh_host = dom or (cfg("cert_host").strip() if cfg("cert_mode", "").strip().lower() == "ip" else "")
    doh_p = cfg("doh_port", "443") or "443"
    dot_on = cfg("dot_enabled", "no") == "yes"
    dot_p = cfg("dot_port", "853") or "853"
    cert, _key = cert_paths()
    smap = user_stats_map()
    sans = _cert_san_set(cert) if dom else set()
    srv_ip4, srv_ip6 = _connect_server_ips()

    sni_en_global = cfg("sni_proxy_enabled", "no") == "yes"
    stats_doc, has_rt_stats, stats_sig = _sni_stats_doc_cached()
    sni_running = bool(sni_en_global and has_rt_stats and _sni_stats_is_fresh(stats_doc))
    sni_win = _sni_windows_summary_cached(stats_doc, stats_sig)
    sni_cfg = _sni_read_json_nosymlink(SNI_CONFIG_FILE)
    _blk_strs, blocked_nets = _sni_parse_blocked_devices(sni_cfg.get("blocked_devices"))

    by_client_map: dict[str, dict[str, Any]] = {}
    raw_bc = stats_doc.get("by_client")
    if isinstance(raw_bc, list):
        for cl in raw_bc:
            if isinstance(cl, dict):
                cuid = str(cl.get("user_id") or "").strip()
                if cuid:
                    by_client_map[cuid] = cl

    own_ips = _server_own_ips_set()
    telem_map = _safe_qdb_telemetry()
    detected_list = _safe_qdb_detected_devices(own_ips=own_ips)
    detected_by_prefix: dict[str, dict[str, Any]] = {
        str(d.get("prefix") or ""): d for d in detected_list if isinstance(d, dict) and d.get("prefix")
    }

    direct = _read_users_store_direct()
    if direct is not None:
        users_out = [_enrich_user_direct(u, dom, doh_p, sans, smap, doh_host=doh_host) for u in direct]
    else:
        code, out = bridge_data("users_list", timeout=30)
        raw_users: list[dict[str, Any]] = []
        if code == 0 and out.strip():
            try:
                loaded = json.loads(out)
                if isinstance(loaded, list):
                    raw_users = [u for u in loaded if isinstance(u, dict)]
            except Exception:
                raw_users = []
        users_out = [_clean_user_obj(u) for u in raw_users]

    pruned_map = _safe_qdb_pruned_devices()
    live_auth_prefs = _sni_live_auth_prefixes()
    acl_mode_cur = str(sni_cfg.get("acl_mode") or "authorized").strip().lower()
    if _ctx_out is not None:
        umap: dict[str, str] = {"_admin": "Admin", "_dot": "DoT"}
        for u in users_out:
            uid_k = str(u.get("id") or "").strip()
            if uid_k:
                umap[uid_k] = str(u.get("name") or uid_k).strip() or uid_k
        _ctx_out.update({
            "sni_cfg": sni_cfg,
            "stats_doc": stats_doc,
            "has_rt_stats": has_rt_stats,
            "sni_running": sni_running,
            "sni_win": sni_win,
            "user_name_map": umap,
        })
    for u in users_out:
        uid = str(u.get("id") or "")
        u_en = bool(u.get("enabled", True))
        u_sni_en = bool(u.get("sni_enabled", True))
        u["sni_enabled"] = u_sni_en
        u["stats"] = _build_user_live_stats(uid, smap.get(uid) or u.get("stats"), telem_map, sni_win, sni_running, by_client_map)
        u["devices"] = _build_user_devices_view(
            uid, u_en, u_sni_en, telem_map, detected_by_prefix, sni_win, sni_running, blocked_nets,
            own_ips=own_ips, pruned_map=pruned_map, live_auth_prefixes=live_auth_prefs, acl_mode=acl_mode_cur,
        )

    admin_sni_en = cfg("sni_admin_enabled", "yes") != "no"
    admin_stats = _build_user_live_stats(
        "_admin", smap.get("_admin"), telem_map, sni_win, sni_running, by_client_map, series_uid="_admin_all"
    )
    admin_devices = _build_user_devices_view(
        "_admin", True, admin_sni_en, telem_map, detected_by_prefix, sni_win, sni_running, blocked_nets,
        own_ips=own_ips, pruned_map=pruned_map, live_auth_prefixes=live_auth_prefs, acl_mode=acl_mode_cur,
    )

    dot_sni_en = cfg("sni_dot_enabled", "yes") != "no"
    dot_stats = _build_user_live_stats("_dot", smap.get("_dot"), telem_map, sni_win, sni_running, by_client_map)
    dot_devices = _build_user_devices_view(
        "_dot", True, dot_sni_en, telem_map, detected_by_prefix, sni_win, sni_running, blocked_nets,
        own_ips=own_ips, pruned_map=pruned_map, live_auth_prefixes=live_auth_prefs, acl_mode=acl_mode_cur,
    )

    return {
        "domain": dom,
        "doh_port": doh_p,
        "dot_enabled": dot_on,
        "dot_port": dot_p,
        "server_ip": srv_ip4,
        "server_ip6": srv_ip6,
        "wildcard_dot": bool(dom and dot_on and (f"*.{dom.lower()}" in sans)),
        "sni_proxy_enabled": sni_en_global,
        "sni_running": sni_running,
        "admin": {
            "doh_url": doh_url(),
            "doh_path": cfg("doh_path").lstrip("/"),
            "dot_addr": f"{dom}:{dot_p}" if (dot_on and dom) else "",
            "sni_enabled": admin_sni_en,
            "stats": admin_stats,
            "devices": admin_devices,
        },
        "dot_shared": {
            "id": "_dot",
            "name": "DoT",
            "sni_enabled": dot_sni_en,
            "stats": dot_stats,
            "devices": dot_devices,
        },
        "shared_dot_stats": dot_stats,
        "users": users_out,
    }


def users_cockpit_payload(user: str = "_admin_all", window: str = "24h", limit: int = 80) -> dict[str, Any]:
    """Single-round-trip user cockpit payload combining users_payload, analytics, and recent queries."""
    uid_f = (user or "_admin_all").strip() or "_admin_all"
    win = (window or "24h").strip().lower() or "24h"
    if win not in ("1h", "24h", "7d", "30d"):
        raise ValueError(f"invalid window: {window!r}")
    if not _valid_analytics_user_filter(uid_f):
        raise ValueError(f"invalid user filter: {user!r}")
    lim = max(1, min(500, int(limit)))

    shared_ctx: dict[str, Any] = {}
    u_data = users_payload(_ctx_out=shared_ctx)
    pre_sni = _sni_analytics_snapshot(
        sni_cfg=shared_ctx.get("sni_cfg"),
        stats_doc=shared_ctx.get("stats_doc"),
        has_runtime_stats=shared_ctx.get("has_rt_stats"),
        sni_win=shared_ctx.get("sni_win"),
    ) if shared_ctx else None
    a_data = overview_analytics_payload(
        window=win,
        user=uid_f,
        preloaded_sni_stats=pre_sni,
        preloaded_user_map=shared_ctx.get("user_name_map"),
    )
    qdb = query_db()
    q_items = (qdb.query_logs(user=uid_f, window="live", limit=lim) or {}).get("items") or []
    return {
        "users": u_data,
        "analytics": a_data,
        "queries": q_items,
    }


def _fetch_single_user(uid: str) -> dict[str, Any] | None:
    if not USER_ID_RE.fullmatch(uid):
        return None
    direct = _read_users_store_direct()
    if direct is not None:
        dom = cfg("domain").strip()
        doh_host = dom or (cfg("cert_host").strip() if cfg("cert_mode", "").strip().lower() == "ip" else "")
        doh_p = cfg("doh_port", "443") or "443"
        cert, _key = cert_paths()
        sans = _cert_san_set(cert) if dom else set()
        smap = user_stats_map()
        for u in direct:
            if str(u.get("id") or "") == uid:
                return _enrich_user_direct(u, dom, doh_p, sans, smap, doh_host=doh_host)
        return None
    code, out = bridge_data("user_get", uid, timeout=20)
    if code != 0 or not out.strip():
        return None
    try:
        obj = json.loads(out)
        return _clean_user_obj(obj) if isinstance(obj, dict) else None
    except Exception:
        return None


_SNIPPETS_LOCK = threading.Lock()
_SNIPPETS_CACHE: dict[tuple[Any, ...], dict[str, str]] = {}


def invalidate_snippets_cache() -> None:
    with _SNIPPETS_LOCK:
        _SNIPPETS_CACHE.clear()


def _base_snippets_cached() -> dict[str, str]:
    """Fetch base client setup snippets once per (domain, ports, path, lang) in parallel."""
    lang = panel_lang()
    key = (
        cfg("domain").strip(),
        cfg("doh_port", "443"),
        cfg("doh_path", ""),
        cfg("dot_enabled", "no"),
        cfg("dot_port", "853"),
        lang,
    )
    with _SNIPPETS_LOCK:
        cached = _SNIPPETS_CACHE.get(key)
        if cached is not None:
            return dict(cached)
    out: dict[str, str] = {}
    futs = {
        kind: _BG_POOL.submit(bridge, "snip_" + kind, timeout=30, env={"GODNS_LANG": lang})
        for kind in ("browsers", "os", "routers")
    }
    for kind, fut in futs.items():
        try:
            _rc, txt = fut.result()
            out[kind] = txt
        except Exception:
            out[kind] = ""
    with _SNIPPETS_LOCK:
        if len(_SNIPPETS_CACHE) > 8:
            _SNIPPETS_CACHE.clear()
        _SNIPPETS_CACHE[key] = out
    return dict(out)


def _snippet_for_user(kind: str, uid: str) -> str:
    base = _base_snippets_cached().get(kind, "")
    if not uid or uid == "_admin":
        return base
    user_obj = _fetch_single_user(uid)
    if not user_obj:
        return base
    dom = cfg("domain").strip()
    dot_p = cfg("dot_port", "853") or "853"
    dot_on = cfg("dot_enabled", "no") == "yes"
    root_url = doh_url()
    u_doh_url = user_obj.get("doh_url") or ""
    u_dot_host = (user_obj.get("dot_host") or "") if dot_on else ""
    txt = base
    if root_url and u_doh_url:
        txt = txt.replace(root_url, u_doh_url)
    if dom and u_dot_host:
        txt = txt.replace(f"{dom}:{dot_p}", f"{u_dot_host}:{dot_p}")
    return txt


def _build_mobileconfig_bytes(uid: str, user_label: str, eff_path: str, dot_host: str) -> bytes | None:
    """Pure-Python Apple .mobileconfig builder matching lib/selftest.sh:st_apple_profile_write."""
    real_dom = cfg("domain").strip()
    ip_host = (
        cfg("cert_host", "").strip().strip("[]")
        if (not real_dom and cfg("cert_mode", "").strip().lower() == "ip")
        else ""
    )
    eff_host = real_dom or ip_host
    if not eff_host:
        return None
    doh_p = cfg("doh_port", "443") or "443"
    dot_on = cfg("dot_enabled", "no") == "yes"
    dot_p = cfg("dot_port", "853") or "853"
    is_custom = uid != "_admin"
    clean_path = (eff_path if is_custom else cfg("doh_path")).lstrip("/")

    if doh_p == "443":
        if not clean_path:
            return None
        proto = "HTTPS"
        host_fmt = f"[{eff_host}]" if ":" in eff_host else eff_host
        url = f"https://{host_fmt}/{clean_path}"
    elif real_dom and dot_on and dot_p == "853" and (not is_custom or bool(dot_host)):
        proto = "TLS"
        url = ""
    else:
        return None

    addrs: list[str] = []
    for raw_ip in (_norm_bind_ip4(cfg("bind_ip", "")), _norm_bind_ip6(cfg("bind_ip6", ""), cfg("bind_ip", ""))):
        if raw_ip and raw_ip not in {"none", "all"}:
            try:
                norm_c = str(ipaddress.ip_address(raw_ip))
                if norm_c not in addrs:
                    addrs.append(norm_c)
            except ValueError:
                pass

    if is_custom and clean_path:
        seed = f"godns.{eff_host}/{clean_path}"
        slug = re.sub(r"[^a-z0-9-]+", "-", (user_label or "").lower()).strip("-")
        if not slug:
            slug = "u-" + hashlib.sha256(clean_path.encode("utf-8")).hexdigest()[:8]
        id_suffix = f"{eff_host}.{slug}"
    else:
        seed = f"godns.{eff_host}"
        id_suffix = eff_host

    ns = uuid.uuid5(uuid.NAMESPACE_DNS, seed)
    if proto == "HTTPS":
        dns_dict: dict[str, Any] = {"DNSProtocol": "HTTPS", "ServerURL": url}
        if addrs:
            dns_dict["ServerAddresses"] = addrs
        kind = "DoH"
    else:
        dns_dict = {"DNSProtocol": "TLS", "ServerName": (dot_host if is_custom else real_dom)}
        if addrs:
            dns_dict["ServerAddresses"] = addrs
        kind = "DoT"

    lbl = (user_label or "").strip() if is_custom else ""
    if lbl:
        payload_disp = f"goDNS pro {kind} — {lbl} ({eff_host})"
        profile_disp = f"goDNS pro — {lbl} ({eff_host})"
    else:
        payload_disp = f"goDNS pro {kind} ({eff_host})"
        profile_disp = f"goDNS pro ({eff_host})"

    payload = {
        "DNSSettings": dns_dict,
        "PayloadDescription": f"Encrypted DNS ({kind}) via {eff_host}",
        "PayloadDisplayName": payload_disp,
        "PayloadIdentifier": "org.godns.dnssettings." + id_suffix,
        "PayloadType": "com.apple.dnsSettings.managed",
        "PayloadUUID": str(uuid.uuid5(ns, "payload")).upper(),
        "PayloadVersion": 1,
    }
    profile = {
        "PayloadContent": [payload],
        "PayloadDescription": "goDNS pro encrypted DNS resolver",
        "PayloadDisplayName": profile_disp,
        "PayloadIdentifier": "org.godns.profile." + id_suffix,
        "PayloadRemovalDisallowed": False,
        "PayloadScope": "System",
        "PayloadType": "Configuration",
        "PayloadUUID": str(uuid.uuid5(ns, "profile")).upper(),
        "PayloadVersion": 1,
    }
    return plistlib.dumps(profile)


def _format_hostport(host: str, port: str = "") -> str:
    clean = (host or "").strip().strip("[]")
    if not clean:
        return ""
    host_part = f"[{clean}]" if ":" in clean else clean
    p = str(port or "").strip()
    if p and p != "443":
        return f"{host_part}:{p}"
    return host_part


PROFILE_DL_RE = re.compile(r"^/profile/([0-9a-f]{32})/apple\.mobileconfig$")
PROFILE_RL_MAX = 20
PROFILE_RL_WINDOW = 60.0
PROFILE_RL_IPS_MAX = 1024
_PROFILE_RL_LOCK = threading.Lock()
_PROFILE_RL_HITS: dict[str, list[float]] = {}

_PROFILE_SECRET_LOCK = threading.Lock()
_PROFILE_SECRET_CACHE: tuple[str, int, bytes] | None = None


def _profile_rl_allow(client_ip: str, now: float | None = None) -> bool:
    """Per-IP sliding-window rate limiter (20 req/min) for unauthenticated profile downloads."""
    ip = (client_ip or "?").strip() or "?"
    ts = now if now is not None else time.monotonic()
    with _PROFILE_RL_LOCK:
        for k in [k for k, v in _PROFILE_RL_HITS.items() if not v or ts - v[-1] >= PROFILE_RL_WINDOW]:
            _PROFILE_RL_HITS.pop(k, None)
        if ip not in _PROFILE_RL_HITS and len(_PROFILE_RL_HITS) >= PROFILE_RL_IPS_MAX:
            return False
        hist = [t for t in _PROFILE_RL_HITS.get(ip, []) if ts - t < PROFILE_RL_WINDOW]
        if len(hist) >= PROFILE_RL_MAX:
            _PROFILE_RL_HITS[ip] = hist
            return False
        hist.append(ts)
        _PROFILE_RL_HITS[ip] = hist
        return True


def _profile_hmac_secret() -> bytes:
    """Return persistent 32-byte server-local HMAC secret for camera-ready profile routes (0600)."""
    global _PROFILE_SECRET_CACHE
    path_str = str(PROFILE_SECRET_FILE)
    with _PROFILE_SECRET_LOCK:
        mtime_ns = -1
        try:
            st = os.stat(PROFILE_SECRET_FILE)
            mtime_ns = st.st_mtime_ns
        except OSError:
            mtime_ns = -1
        if (
            _PROFILE_SECRET_CACHE is not None
            and _PROFILE_SECRET_CACHE[0] == path_str
            and _PROFILE_SECRET_CACHE[1] == mtime_ns
            and mtime_ns >= 0
        ):
            return _PROFILE_SECRET_CACHE[2]
        raw = b""
        if mtime_ns >= 0:
            try:
                txt = PROFILE_SECRET_FILE.read_text(encoding="utf-8").strip()
                if len(txt) >= 32:
                    raw = bytes.fromhex(txt) if re.fullmatch(r"[0-9a-fA-F]{64,128}", txt) else txt.encode("utf-8")
            except Exception:
                raw = b""
        if len(raw) < 16:
            secret_bytes = secrets.token_bytes(32)
            hex_val = secret_bytes.hex()
            try:
                _ensure_private_parent(PROFILE_SECRET_FILE.parent)
                fd, tmp_str = tempfile.mkstemp(dir=str(PROFILE_SECRET_FILE.parent), prefix=".profile.key.")
                try:
                    os.chmod(tmp_str, 0o600)
                    with os.fdopen(fd, "w", encoding="utf-8") as fh:
                        fh.write(hex_val + "\n")
                        fh.flush()
                        os.fsync(fh.fileno())
                    os.chmod(tmp_str, 0o600)
                    os.replace(tmp_str, PROFILE_SECRET_FILE)
                except Exception:
                    try:
                        os.unlink(tmp_str)
                    except OSError:
                        pass
                    raise
                raw = secret_bytes
                try:
                    mtime_ns = os.stat(PROFILE_SECRET_FILE).st_mtime_ns
                except OSError:
                    mtime_ns = -1
            except OSError:
                rec = password_record()
                if rec.get("hash") and rec.get("salt"):
                    raw = hashlib.sha256(f"{rec['salt']}:{rec['hash']}".encode("utf-8")).digest()
                else:
                    tok = admin_token()
                    raw = hashlib.sha256(tok.encode("utf-8")).digest() if tok else secrets.token_bytes(32)
                mtime_ns = -1
        _PROFILE_SECRET_CACHE = (path_str, mtime_ns, raw)
        return raw


def _extract_user_secret(uid: str, user_obj: dict[str, Any] | None = None, fallback_path: str = "") -> str:
    """Return the user's rotating secret (doh_path for _admin, token/path leaf for users)."""
    if uid == "_admin":
        dp = cfg("doh_path").strip().lstrip("/")
        if dp:
            return dp
        dom = cfg("domain").strip()
        return f"dot:{dom}" if (dom and cfg("dot_enabled", "no") == "yes" and (cfg("dot_port", "853") or "853") == "853") else ""
    if isinstance(user_obj, dict):
        tok = str(user_obj.get("token") or "").strip()
        if tok:
            return tok
        up = str(user_obj.get("path") or "").strip().lstrip("/")
        if up:
            return up[4:] if up.startswith("dns/") else up
    fp = (fallback_path or "").strip().lstrip("/")
    if fp:
        return fp[4:] if fp.startswith("dns/") else fp
    return ""


def _profile_dl_token(uid: str, user_secret: str) -> str:
    """Derive 32-hex HMAC-SHA256 download token bound to (user_id, user_secret)."""
    if not uid or not user_secret:
        return ""
    msg = f"apple-profile:{uid}:{user_secret}".encode("utf-8")
    return hmac.new(_profile_hmac_secret(), msg, hashlib.sha256).hexdigest()[:32]


def _safe_profile_slug(uid: str, u_slug: str, u_name: str) -> str:
    if uid == "_admin":
        return "admin"
    raw = (u_slug or u_name or uid or "profile").strip().lower()
    slug = re.sub(r"[^a-z0-9-]+", "-", raw).strip("-")[:48]
    return slug or "profile"


def _connect_server_ips() -> tuple[str, str]:
    """Return concrete (server_ip, server_ip6) strictly from server config and host interfaces."""
    raw_b = cfg("bind_ip", "")
    b4 = _norm_bind_ip4(raw_b)
    b6 = _norm_bind_ip6(cfg("bind_ip6", ""), raw_b)
    ch = cfg("cert_host", "").strip().strip("[]")
    hips = discover_host_ips()

    ip4 = ""
    if b4 and b4 != "none":
        ip4 = b4
    elif b4 != "none":
        if ch:
            try:
                ip4 = str(ipaddress.IPv4Address(ch))
            except ValueError:
                ip4 = ""
        if not ip4 and hips["v4"]:
            ip4 = hips["v4"][0]

    ip6 = ""
    if b6 and b6 not in {"none", "all"}:
        ip6 = b6
    elif b6 == "all" or (b6 == "" and b4 == ""):
        if ch:
            try:
                ip6 = str(ipaddress.IPv6Address(ch))
            except ValueError:
                ip6 = ""
        if not ip6 and hips["v6"]:
            ip6 = hips["v6"][0]
    return ip4, ip6


def _public_profile_host() -> str:
    """Resolve the public HTTPS host strictly from server config (never HTTP Host header)."""
    cert_mode = cfg("cert_mode", "").strip().lower()
    dom = cfg("domain").strip()
    if dom and cert_mode != "ip":
        return dom
    for cand in (
        cfg("cert_host", "").strip().strip("[]"),
        effective_webui_bind_ip(),
        _norm_bind_ip4(cfg("bind_ip", "")),
        _norm_bind_ip6(cfg("bind_ip6", ""), cfg("bind_ip", "")),
    ):
        if cand and cand not in {"none", "all"}:
            try:
                ip_obj = ipaddress.ip_address(cand)
                if not (ip_obj.is_loopback or ip_obj.is_unspecified):
                    return str(ip_obj)
            except ValueError:
                if "." in cand:
                    return cand
    hips = discover_host_ips()
    if hips["v4"]:
        return hips["v4"][0]
    if hips["v6"]:
        return hips["v6"][0]
    return dom


def _public_profile_download_url(dl_token: str) -> str:
    """Build camera-ready HTTPS URL https://<host>:<webui_port>/<webui_path>/profile/<dl_token>/apple.mobileconfig."""
    if not dl_token or not public_panel_enabled():
        return ""
    host = _public_profile_host()
    if not host:
        return ""
    cert, key = cert_paths()
    if not (cert and key and os.path.isfile(cert) and os.path.isfile(key)):
        return ""
    port = str(os.getenv("GODNS_WEB_PORT", "") or cfg("webui_port", "") or "").strip()
    if not port.isdigit() or int(port) <= 0:
        return ""
    secret = cfg("webui_path").strip("/")
    if not secret:
        return ""
    return f"https://{_format_hostport(host, port)}/{secret}/profile/{dl_token}/apple.mobileconfig"


def _resolve_public_profile(dl_token: str) -> tuple[str, str, str, str, str] | None:
    """Constant-time resolve dl_token across _admin and enabled users ONLY (zero bridge forks)."""
    if not dl_token or not re.fullmatch(r"[0-9a-f]{32}", dl_token):
        return None
    dom = cfg("domain").strip()
    dot_on = cfg("dot_enabled", "no") == "yes"
    matched_uid = ""
    matched_raw: dict[str, Any] | None = None

    admin_sec = _extract_user_secret("_admin", None)
    admin_tok = _profile_dl_token("_admin", admin_sec)
    if admin_tok and hmac.compare_digest(dl_token, admin_tok):
        matched_uid = "_admin"

    direct = _read_users_store_direct()
    if direct:
        for raw_u in direct:
            if not bool(raw_u.get("enabled", True)):
                continue
            uid = str(raw_u.get("id") or "")
            if not USER_ID_RE.fullmatch(uid):
                continue
            usec = _extract_user_secret(uid, raw_u)
            utok = _profile_dl_token(uid, usec)
            if utok and hmac.compare_digest(dl_token, utok):
                matched_uid = uid
                matched_raw = raw_u

    if not matched_uid:
        return None
    if matched_uid == "_admin":
        return ("_admin", "Admin", "admin", cfg("doh_path").lstrip("/"), dom if (dot_on and dom) else "")

    assert matched_raw is not None
    u_name = str(matched_raw.get("name") or "")
    u_slug = str(matched_raw.get("slug") or "")
    u_path = str(matched_raw.get("path") or "").lstrip("/")
    if not u_path:
        usec = _extract_user_secret(matched_uid, matched_raw)
        if usec:
            u_path = f"dns/{usec}"
    u_dot_host = ""
    if dot_on and dom and u_slug:
        cert, _key = cert_paths()
        sans = _cert_san_set(cert)
        dom_lc = dom.lower()
        cand_dot = f"{u_slug}.{dom}"
        if f"*.{dom_lc}" in sans or cand_dot.lower() in sans:
            u_dot_host = cand_dot
    return (matched_uid, u_name, u_slug, u_path, u_dot_host)


def _public_profile_qr_url(dom: str, tok: str) -> str:
    clean_dom = (dom or "").strip()
    if not clean_dom or not public_panel_enabled():
        return ""
    cert, key = cert_paths()
    if not (cert and key and os.path.isfile(cert) and os.path.isfile(key)):
        return ""
    port = str(os.getenv("GODNS_WEB_PORT", "") or cfg("webui_port", "") or "").strip()
    if not port.isdigit() or int(port) <= 0:
        return ""
    secret = cfg("webui_path").strip("/")
    prefix = ("/" + secret) if secret else ""
    return f"https://{_format_hostport(clean_dom, port)}{prefix}/api/phone/profile?t={tok}"


def _panel_profile_url(headers: Any, dom: str, tok: str) -> str:
    _ = (headers, dom)
    return f"./api/phone/profile?t={tok}"


def user_connect_payload(uid: str, headers: Any) -> dict[str, Any]:
    dom = cfg("domain").strip()
    cert_mode = cfg("cert_mode", "").strip().lower()
    ios_host = dom or (cfg("cert_host").strip().strip("[]") if cert_mode == "ip" else "")
    doh_p = cfg("doh_port", "443") or "443"
    dot_on = cfg("dot_enabled", "no") == "yes"
    dot_p = cfg("dot_port", "853") or "853"
    root_url = doh_url()
    srv_ip4, srv_ip6 = _connect_server_ips()

    if uid == "_admin":
        u_name = "Admin"
        u_doh_url = root_url
        u_path = cfg("doh_path").lstrip("/")
        u_dot_host = dom if (dot_on and dom) else ""
        u_enabled = True
        u_secret = _extract_user_secret("_admin", None, fallback_path=u_path)
    else:
        if not USER_ID_RE.fullmatch(uid):
            raise BadRequest(wt_fb("web_user_bad_id"))
        user_obj = _fetch_single_user(uid)
        if not user_obj:
            raise KeyError(uid)
        u_name = user_obj["name"]
        u_doh_url = user_obj["doh_url"]
        u_path = str(user_obj.get("path") or "").lstrip("/")
        if not u_path and u_doh_url:
            u_path = urllib.parse.urlsplit(u_doh_url).path.lstrip("/")
        u_dot_host = user_obj["dot_host"] if dot_on else ""
        u_enabled = bool(user_obj.get("enabled", True))
        u_secret = _extract_user_secret(uid, user_obj, fallback_path=u_path)

    doh_qr_svg = _qr_svg(u_doh_url) if u_doh_url else ""
    dot_qr_svg = _qr_svg(u_dot_host) if (dot_on and u_dot_host) else ""

    if dot_on and dot_p == "853" and u_dot_host:
        android = {
            "state": "ok",
            "host": u_dot_host,
            "doh_app_url": u_doh_url,
            "svg": dot_qr_svg,
        }
    elif dot_on and dot_p == "853" and dom:
        android = {
            "state": "shared",
            "host": dom,
            "doh_app_url": u_doh_url,
            "svg": _qr_svg(dom),
        }
    elif dot_on and dot_p != "853":
        android = {
            "state": "badport",
            "port": dot_p,
            "host": "",
            "doh_app_url": u_doh_url,
            "svg": doh_qr_svg,
        }
    else:
        android = {
            "state": "nodot",
            "host": "",
            "doh_app_url": u_doh_url,
            "svg": doh_qr_svg,
        }

    dl_url = ""
    profile_public_url = ""
    profile_qr_svg = ""
    ios: dict[str, Any] = {
        "available": False,
        "mode": "",
        "url": "",
        "svg": "",
        "warning": "",
    }
    can_ios_doh = bool(ios_host and doh_p == "443")
    can_ios_dot = bool(dom and dot_on and dot_p == "853" and (uid == "_admin" or bool(u_dot_host)))
    if can_ios_doh or can_ios_dot:
        ios_mode = "doh" if can_ios_doh else "dot"
        ios_warn = "" if ios_mode == "doh" else wt_fb("web_ios_dot_fallback")
        mc_bytes = _build_mobileconfig_bytes(uid, u_name, u_path, u_dot_host)
        if mc_bytes:
            ptok = _profile_token_new(mc_bytes)
            dl_url = _panel_profile_url(headers, ios_host, ptok)
            if u_enabled and u_secret:
                dl_tok = _profile_dl_token(uid, u_secret)
                profile_public_url = _public_profile_download_url(dl_tok)
                profile_qr_svg = _qr_svg(profile_public_url) if profile_public_url else ""
            ios = {
                "available": True,
                "mode": ios_mode,
                "url": dl_url,
                "download_url": dl_url,
                "qr_url": profile_public_url,
                "svg": profile_qr_svg,
                "qr_hint": "" if profile_public_url else wt("ui_usr_ios_qr_disabled_hint"),
                "warning": ios_warn,
            }
    else:
        ios["warning"] = wt_fb("web_ios_need_443") if ios_host else wt("web_no_domain")

    base_snips = _base_snippets_cached()
    snippets: dict[str, str] = {}
    for kind in ("browsers", "os", "routers"):
        txt = base_snips.get(kind, "")
        if uid != "_admin":
            if root_url and u_doh_url:
                txt = txt.replace(root_url, u_doh_url)
            if dom and u_dot_host:
                txt = txt.replace(f"{dom}:{dot_p}", f"{u_dot_host}:{dot_p}")
        snippets[kind] = txt

    return {
        "id": uid,
        "name": u_name,
        "enabled": u_enabled,
        "doh_url": u_doh_url,
        "doh_qr_svg": doh_qr_svg,
        "dot_host": u_dot_host,
        "dot_qr_svg": dot_qr_svg,
        "dot_enabled": dot_on,
        "dot_port": dot_p,
        "doh_port": doh_p,
        "profile_url": dl_url,
        "profile_public_url": profile_public_url,
        "profile_qr_svg": profile_qr_svg,
        "server_ip": srv_ip4,
        "server_ip6": srv_ip6,
        "android": android,
        "ios": ios,
        "snippets": snippets,
    }


# ═══════════════════════════════════════════════════════════════════════
# SNI Proxy API helpers (zero-fork status, strict validation, atomic apply)
# ═══════════════════════════════════════════════════════════════════════
SNI_MAX_CUSTOM_RULES = 500
SNI_MAX_CIDRS = 128
SNI_MAX_BLOCKED_DEVICES = 512
_SNI_BAD_SOCKS_CHARS = set(";&|$`'\"<>\\() \t\r\n")
_SNI_HOST_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9._-]{0,251}[A-Za-z0-9])?$")


def _sni_normalize_device_prefix(raw: Any) -> str | None:
    """Validate & normalize IP/CIDR for blocked_devices: IPv4->/32, IPv6->/64, unwrap ::ffff:, reject /0/loopback/unspecified/multicast."""
    if not isinstance(raw, str):
        return None
    s = raw.strip().strip("[]")
    if not s or len(s) > 64 or any(ord(ch) < 0x20 or ch.isspace() for ch in s):
        return None
    try:
        if "/" in s:
            raw_net = ipaddress.ip_network(s, strict=False)
            if raw_net.prefixlen == 0:
                return None
            if isinstance(raw_net, ipaddress.IPv6Network) and raw_net.network_address.ipv4_mapped is not None:
                if raw_net.prefixlen <= 96:
                    return None
                v4 = raw_net.network_address.ipv4_mapped
                plen = min(32, raw_net.prefixlen - 96)
                net: ipaddress.IPv4Network | ipaddress.IPv6Network = ipaddress.IPv4Network((v4, plen), strict=False)
            elif isinstance(raw_net, ipaddress.IPv6Network):
                plen6 = 64 if raw_net.prefixlen > 64 else raw_net.prefixlen
                net = ipaddress.IPv6Network((raw_net.network_address, plen6), strict=False)
            else:
                net = raw_net
        else:
            ip_obj = ipaddress.ip_address(s)
            if isinstance(ip_obj, ipaddress.IPv6Address) and ip_obj.ipv4_mapped is not None:
                ip_obj = ip_obj.ipv4_mapped
            if isinstance(ip_obj, ipaddress.IPv4Address):
                net = ipaddress.IPv4Network((ip_obj, 32), strict=False)
            else:
                net = ipaddress.IPv6Network((ip_obj, 64), strict=False)
    except ValueError:
        return None
    if net.prefixlen == 0 or net.is_loopback or net.is_unspecified or net.is_multicast:
        return None
    if net.network_address.is_loopback or net.network_address.is_unspecified or net.network_address.is_multicast:
        return None
    return str(net)


def _sni_parse_blocked_devices(raw: Any) -> tuple[list[str], list[ipaddress.IPv4Network | ipaddress.IPv6Network]]:
    strs: list[str] = []
    nets: list[ipaddress.IPv4Network | ipaddress.IPv6Network] = []
    if not isinstance(raw, list):
        return strs, nets
    seen: set[str] = set()
    for item in raw:
        norm = _sni_normalize_device_prefix(item)
        if norm and norm not in seen:
            seen.add(norm)
            strs.append(norm)
            nets.append(ipaddress.ip_network(norm, strict=False))
    return strs, nets


def _sni_prefix_matches_blocked(
    prefix_str: str,
    ip_str: str,
    blocked_nets: list[ipaddress.IPv4Network | ipaddress.IPv6Network],
) -> bool:
    if not blocked_nets:
        return False
    cand = (prefix_str or ip_str or "").strip().strip("[]")
    if not cand:
        return False
    try:
        if "/" in cand:
            cnet = ipaddress.ip_network(cand, strict=False)
            for bnet in blocked_nets:
                if cnet.version == bnet.version and (cnet.subnet_of(bnet) or bnet.subnet_of(cnet)):
                    return True
            return False
        cip = ipaddress.ip_address(cand)
        if isinstance(cip, ipaddress.IPv6Address) and cip.ipv4_mapped is not None:
            cip = cip.ipv4_mapped
        for bnet in blocked_nets:
            if cip.version == bnet.version and cip in bnet:
                return True
    except ValueError:
        return False
    return False


def _sni_assert_no_symlink(path: Path) -> None:
    if path.is_symlink() or path.parent.is_symlink():
        raise OSError(f"refusing symlink path: {path}")


def _sni_atomic_write_json(path: Path, payload: dict[str, Any], mode: int = 0o640) -> None:
    _sni_assert_no_symlink(path)
    if not path.parent.exists():
        _ensure_private_parent(path.parent)
    fd, tmp_str = tempfile.mkstemp(dir=str(path.parent), prefix="." + path.name + ".")
    try:
        os.chmod(tmp_str, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, ensure_ascii=False, indent=2)
            fh.write("\n")
            fh.flush()
            os.fsync(fh.fileno())
        os.chmod(tmp_str, mode)
        os.replace(tmp_str, path)
    except Exception:
        try:
            os.unlink(tmp_str)
        except OSError:
            pass
        raise


def _sni_parse_socks5_addr(raw: str) -> tuple[str, int] | None:
    s = (raw or "").strip()
    if not s or any(ord(c) < 32 or ord(c) >= 127 or c in _SNI_BAD_SOCKS_CHARS for c in s):
        return None
    host = ""
    pstr = ""
    if s.startswith("["):
        end = s.find("]")
        if end < 0 or end + 2 > len(s) or s[end + 1] != ":":
            return None
        host = s[1:end]
        pstr = s[end + 2:]
        try:
            ipaddress.IPv6Address(host)
        except ValueError:
            return None
    else:
        if s.count(":") != 1:
            return None
        host, pstr = s.rsplit(":", 1)
        if not host:
            return None
        try:
            ipaddress.IPv4Address(host)
        except ValueError:
            if ".." in host or not _SNI_HOST_RE.fullmatch(host):
                return None
    if not pstr.isdigit():
        return None
    port = int(pstr)
    if not (1 <= port <= 65535):
        return None
    return host, port


WARP_PLUS_KEY_RE = re.compile(
    r"^(?:[A-Za-z0-9]{4}-[A-Za-z0-9]{4}-[A-Za-z0-9]{4}-[A-Za-z0-9]{4}|[A-Za-z0-9]{8}-[A-Za-z0-9]{8}-[A-Za-z0-9]{8})$"
)
_WARP_STATUS_LOCK = threading.Lock()
_WARP_STATUS_CACHE: dict[str, Any] = {"at": 0.0, "data": None}
WARP_STATUS_TTL = 10.0


def warp_is_valid_plus_key(raw: str) -> bool:
    s = (raw or "").strip()
    return bool(s and WARP_PLUS_KEY_RE.fullmatch(s))


def warp_mask_key(raw: str) -> str:
    s = (raw or "").strip()
    if len(s) < 4:
        return ""
    return f"***-***-***-{s[-4:]}"


def invalidate_warp_status_cache() -> None:
    with _WARP_STATUS_LOCK:
        _WARP_STATUS_CACHE.update({"at": 0.0, "data": None})
    with _WARP_PROBE_LOCK:
        _WARP_PROBE_CACHE.clear()
    with _GEMINI_GEO_CACHE_LOCK:
        _GEMINI_GEO_CACHE.update({"at": 0.0, "direct": None, "warp": None, "checked_at": 0})
    bump_api_mutation_gen()


def _warp_manager_socks_port() -> int | None:
    conf_p = Path(os.getenv("GODNS_WARP_MANAGER_CONF", "/etc/warp-manager/config"))
    if conf_p.is_symlink() or not conf_p.is_file():
        return None
    try:
        raw = conf_p.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return None
    for line in raw.splitlines():
        s = line.strip()
        if not s or s.startswith("#") or "=" not in s:
            continue
        k, v = s.split("=", 1)
        if k.strip() == "SOCKS_PORT":
            v_clean = v.split("#", 1)[0].strip().strip('"').strip("'")
            if v_clean.isdigit():
                p = int(v_clean)
                if 1 <= p <= 65535:
                    return p
    return None


def _warp_configured_addr(sni_cfg: dict[str, Any] | None = None) -> str:
    if sni_cfg is None:
        sni_cfg = _sni_read_json_nosymlink(SNI_CONFIG_FILE)
    for cand in (
        str(sni_cfg.get("warp_socks5") or "").strip(),
        os.getenv("GODNS_SNI_WARP_ADDR", "").strip(),
    ):
        if cand and _sni_parse_socks5_addr(cand) is not None:
            return cand
    mgr_port = _warp_manager_socks_port()
    if mgr_port is not None:
        return f"127.0.0.1:{mgr_port}"
    return "127.0.0.1:40000"


def _warp_configured_port(sni_cfg: dict[str, Any] | None = None) -> int:
    addr = _warp_configured_addr(sni_cfg)
    parsed = _sni_parse_socks5_addr(addr)
    return parsed[1] if parsed else 40000


@contextlib.contextmanager
def _temp_secret_file(secret: str, prefix: str = ".godns-sec."):
    """Write a single secret into a 0600 file inside a 0700 temp dir; always unlink in finally."""
    work_dir = Path(tempfile.mkdtemp(prefix=prefix))
    sec_path = work_dir / "secret"
    try:
        os.chmod(work_dir, 0o700)
        fd = os.open(str(sec_path), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(secret)
            fh.flush()
            os.fsync(fh.fileno())
        os.chmod(sec_path, 0o600)
        yield str(sec_path)
    finally:
        try:
            sec_path.unlink()
        except OSError:
            pass
        shutil.rmtree(work_dir, ignore_errors=True)


def _parse_bridge_json(out: str) -> dict[str, Any]:
    for line in reversed((out or "").splitlines()):
        s = line.strip()
        if s.startswith("{") and s.endswith("}"):
            try:
                loaded = json.loads(s)
                if isinstance(loaded, dict):
                    return loaded
            except ValueError:
                continue
    return {}


def _normalize_warp_status(raw: dict[str, Any], *, ok_default: bool = True, fallback_mask: str = "") -> dict[str, Any]:
    gh_tok, gh_src = github_read_token()
    reason = str(raw.get("last_reason") or raw.get("reason") or ("ok" if ok_default else "")).strip()
    raw_port = raw.get("socks_port")
    try:
        socks_port = int(raw_port) if (raw_port is not None and not isinstance(raw_port, bool)) else _warp_configured_port()
    except (TypeError, ValueError):
        socks_port = _warp_configured_port()
    rtt_raw = raw.get("rtt_ms")
    rtt_ms: int | float | None = None
    if isinstance(rtt_raw, (int, float)) and not isinstance(rtt_raw, bool):
        rtt_ms = rtt_raw
    elif isinstance(rtt_raw, str) and rtt_raw.strip().isdigit():
        rtt_ms = int(rtt_raw.strip())
    masked = str(raw.get("masked_key") or "").strip() or fallback_mask
    return {
        "ok": bool(raw.get("ok", ok_default)),
        "installed": bool(raw.get("installed", False)),
        "gowarp_cli": bool(raw.get("gowarp_cli", False)),
        "gowarp_managed": bool(raw.get("gowarp_managed", False)),
        "gh_token_available": bool(raw.get("gh_token_available", bool(gh_tok))),
        "gh_token_source": str(raw.get("gh_token_source") or gh_src),
        "service_active": bool(raw.get("service_active", False)),
        "connected": bool(raw.get("connected", False)),
        "tier": str(raw.get("tier") or "off"),
        "socks_port": socks_port,
        "egress_ip": str(raw.get("egress_ip") or ""),
        "rtt_ms": rtt_ms,
        "masked_key": masked,
        "last_reason": reason,
    }


def warp_status_payload(*, probe: bool = False) -> dict[str, Any]:
    now = time.monotonic()
    if not probe:
        with _WARP_STATUS_LOCK:
            cached = _WARP_STATUS_CACHE.get("data")
            if isinstance(cached, dict) and (now - float(_WARP_STATUS_CACHE.get("at") or 0.0)) < WARP_STATUS_TTL:
                return dict(cached)
    args = ("--probe",) if probe else ()
    rc, out = bridge("warp-status", *args, timeout=30)
    parsed = _parse_bridge_json(out)
    res = _normalize_warp_status(parsed, ok_default=(rc == 0))
    if not parsed and rc != 0 and not res["last_reason"]:
        res["last_reason"] = "warp-status-failed"
    with _WARP_STATUS_LOCK:
        _WARP_STATUS_CACHE.update({"at": time.monotonic(), "data": dict(res)})
    return res


WARP_PROBE_TTL = 2.5


def _warp_socks5_detected(addr: str = "") -> bool:
    raw = (addr or _warp_configured_addr()).strip()
    parsed = _sni_parse_socks5_addr(raw)
    if not parsed:
        return False
    host, port = parsed
    cache_key = f"[{host}]:{port}" if ":" in host else f"{host}:{port}"
    now = time.monotonic()
    with _WARP_PROBE_LOCK:
        cached = _WARP_PROBE_CACHE.get(cache_key)
        if cached is not None and (now - cached[0]) < WARP_PROBE_TTL:
            return cached[1]
    ok = False
    sock = None
    try:
        fam = socket.AF_INET6 if ":" in host else socket.AF_INET
        sock = socket.socket(fam, socket.SOCK_STREAM)
        sock.settimeout(0.15)
        sock.connect((host, port))
        ok = True
    except OSError:
        ok = False
    finally:
        if sock is not None:
            try:
                sock.close()
            except OSError:
                pass
    with _WARP_PROBE_LOCK:
        if len(_WARP_PROBE_CACHE) > 16:
            _WARP_PROBE_CACHE.clear()
        _WARP_PROBE_CACHE[cache_key] = (now, ok)
    return ok


_SNI_NON_PUBLIC_V4 = (
    ipaddress.IPv4Network("0.0.0.0/8"),
    ipaddress.IPv4Network("10.0.0.0/8"),
    ipaddress.IPv4Network("100.64.0.0/10"),
    ipaddress.IPv4Network("127.0.0.0/8"),
    ipaddress.IPv4Network("169.254.0.0/16"),
    ipaddress.IPv4Network("172.16.0.0/12"),
    ipaddress.IPv4Network("192.168.0.0/16"),
    ipaddress.IPv4Network("198.18.0.0/15"),
    ipaddress.IPv4Network("224.0.0.0/4"),
    ipaddress.IPv4Network("240.0.0.0/4"),
)
_SNI_NON_PUBLIC_V6 = (
    ipaddress.IPv6Network("::/128"),
    ipaddress.IPv6Network("::1/128"),
    ipaddress.IPv6Network("::ffff:0:0/96"),
    ipaddress.IPv6Network("fc00::/7"),
    ipaddress.IPv6Network("fe80::/10"),
    ipaddress.IPv6Network("fec0::/10"),
    ipaddress.IPv6Network("ff00::/8"),
)


def _sni_valid_public_v4(raw: str) -> str:
    s = (raw or "").strip().strip("[]")
    if not s:
        return ""
    try:
        ip4 = ipaddress.IPv4Address(s)
    except ValueError:
        return ""
    if any(ip4 in net for net in _SNI_NON_PUBLIC_V4):
        return ""
    return str(ip4)


def _sni_valid_public_v6(raw: str) -> str:
    s = (raw or "").strip().strip("[]")
    if not s:
        return ""
    try:
        ip6 = ipaddress.IPv6Address(s)
    except ValueError:
        return ""
    if any(ip6 in net for net in _SNI_NON_PUBLIC_V6):
        return ""
    return str(ip6)


def _sni_stats_is_fresh(stats_doc: dict[str, Any]) -> bool:
    raw_upd = stats_doc.get("updated_at")
    if raw_upd is None:
        return True
    if isinstance(raw_upd, bool):
        return False
    try:
        upd = float(raw_upd)
    except (TypeError, ValueError):
        return False
    if upd != upd or upd in (float("inf"), float("-inf")):
        return False
    if upd <= 0:
        return True
    return (time.time() - upd) <= 180.0


def _sni_compute_listen_ips(spoof_v4: str, spoof_v6: str) -> list[str]:
    """Compute listen_ips identically to lib/sni.sh so wildcard binds keep zero-drop SIGHUP reloads."""
    raw_b = cfg("bind_ip", "")
    b4 = _norm_bind_ip4(raw_b)
    b6 = _norm_bind_ip6(cfg("bind_ip6", ""), raw_b)
    out: list[str] = []
    if b4 == "":
        out.append("0.0.0.0")
    elif b4 != "none":
        out.append(b4)
    if b6 == "all":
        out.append("::")
    elif b6 and b6 != "none":
        out.append(b6)
    elif b6 == "" and b4 == "" and spoof_v6:
        out.append("::")
    if not out:
        out = [ip for ip in (spoof_v4, spoof_v6) if ip] or ["0.0.0.0"]
    return out


def _sni_eligibility() -> tuple[bool, str, str, str, str]:
    """Return `(eligible, reason, doh_port, spoof_ipv4, spoof_ipv6)` preferring live bind_ip over cache."""
    doh_port = (cfg("doh_port", "443") or "443").strip()
    raw_b = cfg("bind_ip", "")
    b4 = _norm_bind_ip4(raw_b)
    b6 = _norm_bind_ip6(cfg("bind_ip6", ""), raw_b)
    need_srv_ips = (b4 == "") or (b6 == "all") or (b6 == "" and b4 == "")
    srv_ip4, srv_ip6 = _connect_server_ips() if need_srv_ips else ("", "")

    if b4 == "none":
        spoof_v4 = ""
    elif b4:
        spoof_v4 = _sni_valid_public_v4(b4)
    else:
        spoof_v4 = _sni_valid_public_v4(srv_ip4) or _sni_valid_public_v4(cfg("sni_spoof_ipv4", ""))

    if b6 == "none":
        spoof_v6 = ""
    elif b6 and b6 != "all":
        spoof_v6 = _sni_valid_public_v6(b6)
    elif b6 == "all" or (b6 == "" and b4 == ""):
        spoof_v6 = _sni_valid_public_v6(srv_ip6) or _sni_valid_public_v6(cfg("sni_spoof_ipv6", ""))
    else:
        spoof_v6 = ""

    if doh_port != "443":
        return False, "port_not_443", doh_port, spoof_v4, spoof_v6
    if not spoof_v4:
        return False, "no_public_ipv4", doh_port, spoof_v4, spoof_v6
    return True, "", doh_port, spoof_v4, spoof_v6


def _sni_analytics_snapshot(
    *,
    sni_cfg: dict[str, Any] | None = None,
    stats_doc: dict[str, Any] | None = None,
    has_runtime_stats: bool | None = None,
    sni_win: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Read SNI status & stats safely (symlink-checked, mtime-cached, zero forks, zero sockets) for overview & analytics."""
    cat = _sni_catalog_mod()
    enabled = cfg("sni_proxy_enabled", "no") == "yes"
    eligible, _reason, _doh_p, _v4, _v6 = _sni_eligibility()
    if sni_cfg is None:
        sni_cfg = _sni_read_json_nosymlink(SNI_CONFIG_FILE)

    raw_presets = sni_cfg.get("presets")
    if isinstance(raw_presets, list):
        active_presets = [p for p in raw_presets if isinstance(p, str) and p in cat.PRESETS]
    else:
        active_presets = list(cat.DEFAULT_PRESETS)

    raw_exit = str(sni_cfg.get("exit_mode") or "direct").strip().lower()
    exit_mode = raw_exit if raw_exit in ("direct", "warp", "socks5") else "direct"
    custom_blocks = cat.normalize_custom_blocks(sni_cfg.get("custom_blocks"))
    allowed_wp = set(cat.PRESETS) | {b["id"] for b in custom_blocks}
    raw_wp = sni_cfg.get("warp_presets")
    warp_presets = [p for p in raw_wp if isinstance(p, str) and p in allowed_wp] if isinstance(raw_wp, list) else []

    if stats_doc is None or has_runtime_stats is None or sni_win is None:
        stats_doc, has_runtime_stats, stats_sig = _sni_stats_doc_cached()
        sni_win = _sni_windows_summary_cached(stats_doc, stats_sig)
    running = bool(enabled and has_runtime_stats and _sni_stats_is_fresh(stats_doc))
    return {
        "enabled": enabled,
        "running": running,
        "eligible": eligible,
        "exit_mode": exit_mode,
        "warp_presets_count": len(warp_presets),
        "active_presets": active_presets,
        "active_conns": int(stats_doc.get("active_conns") or 0) if running else 0,
        "conns_total": int(stats_doc.get("conns_total") or 0),
        "bytes_down": int(stats_doc.get("bytes_down") or 0),
        "bytes_up": int(stats_doc.get("bytes_up") or 0),
        "by_preset": stats_doc.get("by_preset") if isinstance(stats_doc.get("by_preset"), dict) else {},
        "by_user": sni_win.get("by_user") if isinstance(sni_win.get("by_user"), dict) else {},
        "active_by_user": sni_win.get("active_by_user") if (running and isinstance(sni_win.get("active_by_user"), dict)) else {},
        "top_hosts": stats_doc.get("top_hosts") if isinstance(stats_doc.get("top_hosts"), list) else [],
        "by_client": stats_doc.get("by_client") if isinstance(stats_doc.get("by_client"), list) else [],
        "buckets_1m": stats_doc.get("buckets_1m") if isinstance(stats_doc.get("buckets_1m"), list) else [],
        "buckets_30m": stats_doc.get("buckets_30m") if isinstance(stats_doc.get("buckets_30m"), list) else [],
        "buckets_1h": stats_doc.get("buckets_1h") if isinstance(stats_doc.get("buckets_1h"), list) else [],
        "dim_1m": stats_doc.get("dim_1m") if isinstance(stats_doc.get("dim_1m"), dict) else {},
        "dim_1h": stats_doc.get("dim_1h") if isinstance(stats_doc.get("dim_1h"), dict) else {},
    }


def _sni_summary_fast() -> dict[str, Any]:
    """Lightweight SNI summary embedded in GET /api/overview (zero subprocesses, zero sockets)."""
    snap = _sni_analytics_snapshot()
    return {
        "enabled": snap["enabled"],
        "running": snap["running"],
        "eligible": snap["eligible"],
        "exit_mode": snap["exit_mode"],
        "warp_presets_count": snap["warp_presets_count"],
        "bytes_down": snap["bytes_down"],
        "bytes_up": snap["bytes_up"],
        "active_conns": snap["active_conns"],
        "presets_enabled": len(snap["active_presets"]),
    }


def _users_name_map_fast() -> dict[str, str]:
    out: dict[str, str] = {"_admin": "Admin", "_dot": "DoT"}
    raw = _sni_read_json_nosymlink(USERS_FILE)
    users = raw.get("users") if isinstance(raw, dict) else []
    if isinstance(users, list):
        for u in users:
            if not isinstance(u, dict):
                continue
            uid = str(u.get("id") or "").strip()
            if uid:
                out[uid] = str(u.get("name") or uid).strip() or uid
    return out


def _valid_analytics_user_filter(raw: str) -> bool:
    return raw in ("", "_admin", "_dot", "_admin_all") or bool(USER_ID_RE.fullmatch(raw))


def overview_analytics_payload(
    window: str = "24h",
    user: str = "",
    *,
    preloaded_sni_stats: dict[str, Any] | None = None,
    preloaded_user_map: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Cached (2.0s TTL per (window, user), invalidated on QueryDB.clear()) overview analytics payload."""
    win = (window or "24h").strip().lower()
    if win not in ("1h", "24h", "7d", "30d"):
        raise ValueError(f"invalid window: {window!r}")
    uid_f = (user or "").strip()
    if not _valid_analytics_user_filter(uid_f):
        raise ValueError(f"invalid user filter: {user!r}")
    cache_key: Any = (win, uid_f)
    qdb = query_db()
    cgen = qdb.clear_generation
    now = time.monotonic()
    with _ANALYTICS_CACHE_LOCK:
        hit = _ANALYTICS_CACHE.get(cache_key)
        if hit is not None and hit[1] == cgen and (now - hit[0]) < ANALYTICS_CACHE_TTL:
            return hit[2]
    with _ANALYTICS_COMPUTE_LOCK:
        cgen = qdb.clear_generation
        now = time.monotonic()
        with _ANALYTICS_CACHE_LOCK:
            hit = _ANALYTICS_CACHE.get(cache_key)
            if hit is not None and hit[1] == cgen and (now - hit[0]) < ANALYTICS_CACHE_TTL:
                return hit[2]
        oa_kwargs: dict[str, Any] = {
            "window": win,
            "sni_stats": preloaded_sni_stats if preloaded_sni_stats is not None else _sni_analytics_snapshot(),
            "user_map": preloaded_user_map if preloaded_user_map is not None else _users_name_map_fast(),
        }
        try:
            if "user" in inspect.signature(qdb.overview_analytics).parameters:
                oa_kwargs["user"] = uid_f
        except (TypeError, ValueError):
            if uid_f:
                oa_kwargs["user"] = uid_f
        data = qdb.overview_analytics(**oa_kwargs)
        with _ANALYTICS_CACHE_LOCK:
            # Store only if clear_generation didn't advance during computation
            if qdb.clear_generation == cgen:
                if len(_ANALYTICS_CACHE) >= 64:
                    _ANALYTICS_CACHE.clear()
                _ANALYTICS_CACHE[cache_key] = (time.monotonic(), cgen, data)
        return data


def _sni_authorized_clients_count(auth_doc: dict[str, Any] | None = None) -> int:
    now_s = time.time()
    doc = auth_doc if isinstance(auth_doc, dict) else _sni_read_json_nosymlink(SNI_AUTH_FILE)
    raw_clients = doc.get("clients")
    if isinstance(raw_clients, dict):
        cnt = 0
        for rec in raw_clients.values():
            if not isinstance(rec, dict):
                continue
            exp = rec.get("expires_at")
            if exp is None:
                cnt += 1
            else:
                try:
                    if not isinstance(exp, bool) and float(exp) >= now_s:
                        cnt += 1
                except (TypeError, ValueError):
                    pass
        return cnt
    if _QUERY_DB_INST is not None:
        try:
            return int(_QUERY_DB_INST.sni_authorized_count(now_s))
        except Exception:
            pass
    return 0


def _sni_build_access_and_devices(
    sni_win: dict[str, Any],
    sni_running: bool,
    blocked_strs: list[str],
    blocked_nets: list[ipaddress.IPv4Network | ipaddress.IPv6Network],
    detected_list: list[dict[str, Any]],
    *,
    own_ips: set[str] | None = None,
    auth_doc: dict[str, Any] | None = None,
    sni_cfg: dict[str, Any] | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, str]]:
    """Build synchronized users_access, authorized_devices, and user_name_map."""
    now_s = time.time()
    raw_users = _read_users_store_direct() or []
    dot_on = cfg("dot_enabled", "no") == "yes"
    admin_sni_en = cfg("sni_admin_enabled", "yes") != "no"
    dot_sni_en = cfg("sni_dot_enabled", "yes") != "no"

    user_name_map: dict[str, str] = {"_admin": "Admin", "_dot": "DoT"}
    user_enabled_map: dict[str, bool] = {"_admin": True, "_dot": True}
    user_sni_map: dict[str, bool] = {"_admin": admin_sni_en, "_dot": dot_sni_en}
    for u in raw_users:
        uid = str(u.get("id") or "").strip()
        if not uid:
            continue
        user_name_map[uid] = str(u.get("name") or uid).strip() or uid
        user_enabled_map[uid] = bool(u.get("enabled", True))
        user_sni_map[uid] = bool(u.get("sni_enabled", True))

    by_dev = sni_win.get("by_device") if isinstance(sni_win.get("by_device"), dict) else {}
    act_dev = sni_win.get("active_by_device") if sni_running and isinstance(sni_win.get("active_by_device"), dict) else {}
    act_user = sni_win.get("active_by_user") if sni_running and isinstance(sni_win.get("active_by_user"), dict) else {}
    by_user_win = sni_win.get("by_user") if isinstance(sni_win.get("by_user"), dict) else {}

    if own_ips is None:
        own_ips = _server_own_ips_set()
    dev_map: dict[str, dict[str, Any]] = {}

    def _upsert_dev(
        pref: str,
        *,
        ip_s: str = "",
        proto_s: str = "",
        uid: str = "",
        uname: str = "",
        last_seen: int = 0,
        expires_at: int = 0,
        last_host: str = "",
        bytes_down: int = 0,
        bytes_up: int = 0,
        conns: int = 0,
    ) -> None:
        if not pref:
            return
        eff_ip = ip_s or pref.split("/", 1)[0]
        if _is_server_own_ip(eff_ip, own_ips):
            return
        cur = dev_map.get(pref)
        if cur is None:
            cur = {
                "prefix": pref,
                "ip": eff_ip,
                "proto": _norm_dev_proto(uid, proto_s),
                "user_id": uid,
                "user_name": uname or user_name_map.get(uid, uid),
                "last_seen": int(last_seen),
                "expires_at": int(expires_at),
                "last_host": last_host,
                "bytes_down": int(bytes_down),
                "bytes_up": int(bytes_up),
                "conns": int(conns),
                "active_conns": int(act_dev.get(pref) or 0),
            }
            dev_map[pref] = cur
            return
        if ip_s and (not cur["ip"] or last_seen >= cur["last_seen"]):
            cur["ip"] = ip_s
        if uid and (not cur["user_id"] or cur["user_id"] == "unknown" or last_seen >= cur["last_seen"]):
            cur["user_id"] = uid
            cur["user_name"] = user_name_map.get(uid) or uname or uid
        eff_uid = cur["user_id"] or uid
        # Never let empty or "SNI" overwrite an existing "DoT" / "DoH" DNS protocol;
        # and default "_dot" devices to "DoT" (never "DoH").
        if proto_s in ("DoT", "DoH"):
            if cur["proto"] not in ("DoT", "DoH") or last_seen >= cur["last_seen"]:
                cur["proto"] = proto_s
        else:
            cur["proto"] = _norm_dev_proto(eff_uid, proto_s, cur["proto"])
        if cur["user_id"] == "_dot" and cur["proto"] in ("", "SNI"):
            cur["proto"] = "DoT"
        if last_seen > cur["last_seen"]:
            cur["last_seen"] = int(last_seen)
        if expires_at > cur["expires_at"]:
            cur["expires_at"] = int(expires_at)
        if last_host and (not cur["last_host"] or last_seen >= cur["last_seen"]):
            cur["last_host"] = last_host
        cur["bytes_down"] = max(cur["bytes_down"], int(bytes_down))
        cur["bytes_up"] = max(cur["bytes_up"], int(bytes_up))
        cur["conns"] = max(cur["conns"], int(conns))
        cur["active_conns"] = max(cur["active_conns"], int(act_dev.get(pref) or 0))

    # 1) Live detected devices from QueryDB
    detected_prefixes: set[str] = set()
    detected_auth_prefixes: set[str] = set()
    for dd in detected_list:
        if not isinstance(dd, dict):
            continue
        pref = str(dd.get("prefix") or "").strip()
        if not pref:
            continue
        detected_prefixes.add(pref)
        if dd.get("authorized"):
            detected_auth_prefixes.add(pref)
        uid = str(dd.get("user_id") or "")
        _upsert_dev(
            pref,
            ip_s=str(dd.get("ip") or pref.split("/", 1)[0]),
            proto_s=str(dd.get("proto") or "DoH"),
            uid=uid,
            uname=user_name_map.get(uid) or str(dd.get("user_name") or uid),
            last_seen=int(dd.get("last_seen") or 0),
            expires_at=int(dd.get("expires_at") or 0),
        )

    # 2) authorized_clients.json non-expired entries
    if auth_doc is None:
        auth_doc = _sni_read_json_nosymlink(SNI_AUTH_FILE)
    raw_auth_clients = auth_doc.get("clients")
    live_auth_prefixes: set[str] = set()
    if isinstance(raw_auth_clients, dict):
        for pref_k, rec in raw_auth_clients.items():
            if not isinstance(pref_k, str) or not isinstance(rec, dict):
                continue
            exp_v = rec.get("expires_at")
            exp_i = 0
            if exp_v is not None and not isinstance(exp_v, bool):
                try:
                    exp_f = float(exp_v)
                    if exp_f < now_s:
                        continue
                    exp_i = int(exp_f)
                except (TypeError, ValueError):
                    pass
            pref_clean = pref_k.strip()
            if pref_clean:
                live_auth_prefixes.add(pref_clean)
            uid = str(rec.get("user_id") or "")
            _upsert_dev(
                pref_clean,
                ip_s=str(rec.get("ip") or pref_k.split("/", 1)[0]),
                proto_s=str(rec.get("proto") or "DoH"),
                uid=uid,
                uname=user_name_map.get(uid) or str(rec.get("user_name") or uid),
                last_seen=int(rec.get("last_seen") or 0),
                expires_at=exp_i,
            )

    # 3) SNI proxy per-device traffic telemetry
    for pref_k, sd in by_dev.items():
        if not isinstance(sd, dict):
            continue
        uid = str(sd.get("user_id") or "")
        _upsert_dev(
            str(sd.get("prefix") or pref_k).strip(),
            ip_s=str(sd.get("ip") or pref_k.split("/", 1)[0]),
            proto_s="SNI",
            uid=uid,
            uname=user_name_map.get(uid) or str(sd.get("user_name") or uid),
            last_seen=int(sd.get("last_seen") or 0),
            last_host=str(sd.get("last_host") or ""),
            bytes_down=int(sd.get("bytes_down") or 0),
            bytes_up=int(sd.get("bytes_up") or 0),
            conns=int(sd.get("conns") or 0),
        )

    # 4) Explicitly blocked devices (stay visible even after auth TTL expiry so operator can unblock)
    for bpref in blocked_strs:
        _upsert_dev(bpref, ip_s=bpref.split("/", 1)[0], proto_s="")

    pruned_map = _safe_qdb_pruned_devices()
    sni_cfg_acl = sni_cfg if isinstance(sni_cfg, dict) else _sni_read_json_nosymlink(SNI_CONFIG_FILE)
    acl_open = str(sni_cfg_acl.get("acl_mode") or "authorized").strip().lower() in ("all", "open")

    authorized_devices: list[dict[str, Any]] = []
    dev_count_by_user: dict[str, int] = {}
    for pref, rec in dev_map.items():
        uid = rec["user_id"]
        u_en = user_enabled_map.get(uid, True) if uid else True
        u_sni = user_sni_map.get(uid, True) if uid else True
        d_sni = not _sni_prefix_matches_blocked(pref, rec["ip"], blocked_nets)
        if pref not in detected_prefixes and pref not in live_auth_prefixes and int(rec["active_conns"]) == 0 and d_sni:
            pruned_ts = float(pruned_map.get(pref) or 0.0)
            if pruned_ts > 0.0 and float(rec["last_seen"] or 0) <= pruned_ts:
                continue
        in_live_auth = acl_open or (pref in live_auth_prefixes) or (pref in detected_auth_prefixes)
        eff_ok = bool(u_en and u_sni and d_sni and in_live_auth)
        rec["user_name"] = user_name_map.get(uid, rec["user_name"] or uid) if uid else ""
        rec["user_sni_enabled"] = bool(u_sni)
        rec["device_sni_enabled"] = bool(d_sni)
        rec["effective_allowed"] = eff_ok
        authorized_devices.append(rec)
        if uid:
            dev_count_by_user[uid] = dev_count_by_user.get(uid, 0) + 1

    authorized_devices.sort(
        key=lambda d: (-int(d["active_conns"]), -int(d["last_seen"]), -int(d["bytes_down"]), d["prefix"])
    )

    def _u_wins(uid: str) -> dict[str, dict[str, int]]:
        raw_w = by_user_win.get(uid)
        out_w = _empty_sni_win_map()
        if isinstance(raw_w, dict):
            for wk in ("1h", "24h", "7d", "30d"):
                sr = raw_w.get(wk)
                if isinstance(sr, dict):
                    up_v = int(sr.get("bytes_up") or 0)
                    dn_v = int(sr.get("bytes_down") or 0)
                    out_w[wk] = {
                        "conns": int(sr.get("conns") or 0),
                        "bytes_up": up_v,
                        "bytes_down": dn_v,
                        "bytes_total": int(sr.get("bytes_total") or (up_v + dn_v)),
                    }
        return out_w

    users_access: list[dict[str, Any]] = [
        {
            "id": "_admin",
            "name": "Admin",
            "kind": "admin",
            "enabled": True,
            "sni_enabled": admin_sni_en,
            "devices_count": dev_count_by_user.get("_admin", 0),
            "active_conns": int(act_user.get("_admin") or 0),
            "windows": _u_wins("_admin"),
        }
    ]
    for u in raw_users:
        uid = str(u.get("id") or "").strip()
        if not uid:
            continue
        users_access.append({
            "id": uid,
            "name": user_name_map.get(uid, uid),
            "kind": "user",
            "enabled": bool(u.get("enabled", True)),
            "sni_enabled": bool(u.get("sni_enabled", True)),
            "devices_count": dev_count_by_user.get(uid, 0),
            "active_conns": int(act_user.get(uid) or 0),
            "windows": _u_wins(uid),
        })
    if dot_on:
        users_access.append({
            "id": "_dot",
            "name": "DoT",
            "kind": "dot",
            "enabled": True,
            "sni_enabled": dot_sni_en,
            "devices_count": dev_count_by_user.get("_dot", 0),
            "active_conns": int(act_user.get("_dot") or 0),
            "windows": _u_wins("_dot"),
        })

    return users_access, authorized_devices, user_name_map


def _sni_enrich_preset_windows(
    pid: str,
    sni_win: dict[str, Any],
    sni_running: bool,
    user_name_map: dict[str, str],
    max_users: int = 20,
) -> tuple[int, dict[str, dict[str, Any]], list[dict[str, Any]]]:
    act_preset = sni_win.get("active_by_preset") if sni_running and isinstance(sni_win.get("active_by_preset"), dict) else {}
    act_user = sni_win.get("active_by_user") if sni_running and isinstance(sni_win.get("active_by_user"), dict) else {}
    raw_bp = (sni_win.get("by_preset") or {}).get(pid)
    p_wins: dict[str, dict[str, Any]] = {}
    for wk in ("1h", "24h", "7d", "30d"):
        wrec = raw_bp.get(wk) if isinstance(raw_bp, dict) and isinstance(raw_bp.get(wk), dict) else {}
        up_v = int(wrec.get("bytes_up") or 0)
        dn_v = int(wrec.get("bytes_down") or 0)
        u_list: list[dict[str, Any]] = []
        raw_ul = wrec.get("users")
        if isinstance(raw_ul, list):
            for ur in raw_ul[:max_users]:
                if not isinstance(ur, dict):
                    continue
                uid = str(ur.get("user_id") or "").strip()
                if not uid:
                    continue
                u_up = int(ur.get("bytes_up") or 0)
                u_dn = int(ur.get("bytes_down") or 0)
                u_list.append({
                    "user_id": uid,
                    "user_name": user_name_map.get(uid) or str(ur.get("user_name") or uid),
                    "conns": int(ur.get("conns") or 0),
                    "bytes_up": u_up,
                    "bytes_down": u_dn,
                    "bytes_total": int(ur.get("bytes_total") or (u_up + u_dn)),
                    "active": bool(int(act_user.get(uid) or 0) > 0),
                })
        p_wins[wk] = {
            "conns": int(wrec.get("conns") or 0),
            "bytes_up": up_v,
            "bytes_down": dn_v,
            "bytes_total": int(wrec.get("bytes_total") or (up_v + dn_v)),
            "users": u_list,
        }
    top_users = list(p_wins["30d"]["users"])
    return int(act_preset.get(pid) or 0), p_wins, top_users


SNI_MAX_EXTERNAL_LISTS = 16


def _sni_lists_cache_dir(sni_cfg: Mapping[str, Any] | None = None) -> Path:
    env_dir = os.getenv("GODNS_SNI_LISTS_DIR", "").strip()
    if env_dir:
        return Path(env_dir)
    if isinstance(sni_cfg, Mapping):
        raw_d = str(sni_cfg.get("external_lists_cache_dir") or "").strip()
        if raw_d:
            return Path(raw_d)
    return SNI_LISTS_DIR


def _sni_external_lists_view(sni_cfg: Mapping[str, Any], cat: Any) -> list[dict[str, Any]]:
    """Return configured external HTTPS lists enriched with cached meta (rules_count, synced_at, last_error)."""
    raw_lists = sni_cfg.get("external_lists")
    if not isinstance(raw_lists, list):
        return []
    catalog_map = {str(x["id"]): x for x in getattr(cat, "EXTERNAL_LIST_CATALOG", ()) if isinstance(x, dict) and x.get("id")}
    cdir = _sni_lists_cache_dir(sni_cfg)
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in raw_lists:
        if isinstance(item, str):
            raw_id = item.strip().lower()
            cmeta = catalog_map.get(raw_id) or {}
            url = str(cmeta.get("url") or "")
            name = str(cmeta.get("name") or raw_id)
            enabled = True
            item_err = ""
        elif isinstance(item, dict):
            raw_id = str(item.get("id") or "").strip().lower()
            cmeta = catalog_map.get(raw_id) or {}
            url = str(item.get("url") or cmeta.get("url") or "").strip()
            name = str(item.get("name") or cmeta.get("name") or raw_id).strip()
            enabled = bool(item.get("enabled", True))
            item_err = str(item.get("last_error") or "").strip()
        else:
            continue
        safe_id = cat._sanitize_external_list_id(raw_id)
        if not safe_id or safe_id in seen:
            continue
        seen.add(safe_id)
        meta_doc = _sni_read_json_nosymlink(cdir / f"{safe_id}.meta.json")
        rules_count = int(meta_doc.get("rule_count") or 0)
        if rules_count == 0:
            lp = cdir / f"{safe_id}.list"
            if not lp.is_symlink() and not cdir.is_symlink() and lp.is_file():
                try:
                    rules_count = sum(1 for ln in lp.read_text(encoding="utf-8", errors="replace").splitlines() if ln.strip() and not ln.strip().startswith("#"))
                except OSError:
                    rules_count = 0
        synced_at = int(meta_doc.get("updated_at") or 0)
        last_error = str(meta_doc.get("error") or item_err or "").strip()
        out.append({
            "id": safe_id,
            "name": name or safe_id,
            "url": url,
            "enabled": enabled,
            "rules_count": rules_count,
            "synced_at": synced_at,
            "last_error": last_error,
        })
    return out


def _sni_validate_external_lists(raw_lists: Any, cat: Any) -> tuple[list[dict[str, Any]] | None, str]:
    if not isinstance(raw_lists, list):
        return None, "external_lists must be a list"
    if len(raw_lists) > SNI_MAX_EXTERNAL_LISTS:
        return None, f"external_lists exceeds maximum of {SNI_MAX_EXTERNAL_LISTS} entries"
    catalog_map = {str(x["id"]): x for x in getattr(cat, "EXTERNAL_LIST_CATALOG", ()) if isinstance(x, dict) and x.get("id")}
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in raw_lists:
        if isinstance(item, str):
            raw_id = item.strip().lower()
            cmeta = catalog_map.get(raw_id)
            if not cmeta:
                return None, f"unknown external list id: {item!r}"
            safe_id = cat._sanitize_external_list_id(raw_id)
            url = str(cmeta["url"])
            name = str(cmeta["name"])
            enabled = True
        elif isinstance(item, dict):
            raw_en = item.get("enabled", True)
            if not isinstance(raw_en, bool):
                return None, "external_lists[].enabled must be a boolean"
            enabled = raw_en
            raw_id = str(item.get("id") or "").strip().lower()
            cmeta = catalog_map.get(raw_id) if raw_id else None
            url = str(item.get("url") or (cmeta["url"] if cmeta else "") or "").strip()
            ok_u, u_err = cat.validate_external_list_url(url)
            if not ok_u:
                return None, f"invalid external list URL ({u_err}): {url!r}"
            if raw_id:
                safe_id = cat._sanitize_external_list_id(raw_id)
                if not safe_id:
                    return None, f"invalid external list id: {raw_id!r}"
            else:
                safe_id = "ext_" + hashlib.sha256(url.encode("utf-8")).hexdigest()[:10]
            raw_name = str(item.get("name") or (cmeta["name"] if cmeta else "") or (urllib.parse.urlsplit(url).hostname or safe_id)).strip()
            if len(raw_name) > 80 or any(ord(c) < 0x20 or ord(c) == 0x7F for c in raw_name):
                return None, f"invalid external list name for {safe_id}"
            name = raw_name
        else:
            return None, "external_lists entries must be objects"
        if safe_id in seen:
            continue
        seen.add(safe_id)
        out.append({"id": safe_id, "name": name, "url": url, "enabled": enabled})
    return out, ""


def _sni_validate_custom_blocks(raw_blocks: Any, cat: Any) -> tuple[list[dict[str, Any]] | None, str]:
    """Strictly validate user-defined SNI service blocks (`custom_blocks`) for POST /api/sni/config."""
    if not isinstance(raw_blocks, list):
        return None, "custom_blocks must be a list"
    if len(raw_blocks) > cat.MAX_CUSTOM_BLOCKS:
        return None, f"custom_blocks exceeds maximum of {cat.MAX_CUSTOM_BLOCKS} blocks"
    out: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for item in raw_blocks:
        if not isinstance(item, dict):
            return None, "custom_blocks entries must be objects"
        raw_id = item.get("id")
        if not isinstance(raw_id, str):
            return None, "custom block id must be a string"
        bid = raw_id.strip().lower()
        if not cat.CUSTOM_BLOCK_ID_RE.fullmatch(bid) or bid in cat.PRESETS:
            return None, f"invalid custom block id: {raw_id!r}"
        if bid in seen_ids:
            return None, f"duplicate custom block id: {bid!r}"
        raw_name = item.get("name")
        if not isinstance(raw_name, str) or any(ord(ch) < 32 or ord(ch) == 127 for ch in raw_name):
            return None, "custom block name must be printable text"
        name = raw_name.strip()
        if not (1 <= len(name) <= 48):
            return None, "custom block name must be 1..48 characters"
        raw_icon = item.get("icon", "globe")
        if raw_icon is None or raw_icon == "":
            icon = "globe"
        elif isinstance(raw_icon, str) and raw_icon.strip().lower() in cat.CUSTOM_BLOCK_ICONS:
            icon = raw_icon.strip().lower()
        else:
            return None, f"invalid custom block icon: {raw_icon!r}"
        raw_en = item.get("enabled", True)
        if not isinstance(raw_en, bool):
            return None, "custom block enabled must be a boolean"
        raw_doms = item.get("domains")
        if not isinstance(raw_doms, list) or not raw_doms:
            return None, f"custom block {bid!r} must include at least 1 domain rule"
        if len(raw_doms) > cat.MAX_CUSTOM_BLOCK_DOMAINS:
            return None, f"custom block {bid!r} exceeds maximum of {cat.MAX_CUSTOM_BLOCK_DOMAINS} domains"
        doms: list[str] = []
        seen_d: set[str] = set()
        for d in raw_doms:
            if not isinstance(d, str):
                return None, f"custom block {bid!r} domains must be strings"
            norm = cat.normalize_domain_rule(d)
            if not norm:
                return None, f"invalid domain rule in custom block {bid!r}: {d!r}"
            if norm not in seen_d:
                seen_d.add(norm)
                doms.append(norm)
        if not doms:
            return None, f"custom block {bid!r} must include at least 1 domain rule"
        seen_ids.add(bid)
        out.append({
            "id": bid,
            "name": name,
            "icon": icon,
            "enabled": raw_en,
            "domains": doms,
        })
    return out, ""


_SNI_COMPILED_COUNT_LOCK = threading.Lock()
_SNI_COMPILED_COUNT_CACHE: dict[str, Any] = {"key": None, "count": 0}


def invalidate_sni_compiled_count_cache() -> None:
    with _SNI_COMPILED_COUNT_LOCK:
        _SNI_COMPILED_COUNT_CACHE.update({"key": None, "count": 0})
    bump_api_mutation_gen()


def _sni_ext_lists_dir_sig(lists_cache_dir: Path, external_lists_view: list[dict[str, Any]]) -> tuple[Any, ...]:
    dir_sig = _file_stat_sig(lists_cache_dir)
    list_sigs = tuple(
        (str(xl.get("id") or ""), _file_stat_sig(lists_cache_dir / f"{xl['id']}.list"))
        for xl in external_lists_view
        if xl.get("enabled", True) and xl.get("id")
    )
    return (dir_sig, list_sigs)


def _sni_compiled_domain_count_cached(
    cat: Any,
    active_presets: list[str],
    custom_blocks: list[dict[str, Any]],
    custom_domains: list[str],
    exclude_domains: list[str],
    default_excludes_enabled: bool,
    external_lists_view: list[dict[str, Any]],
    lists_cache_dir: Path,
) -> int:
    sni_cfg_sig = (
        tuple(active_presets),
        tuple((cb["id"], bool(cb["enabled"]), tuple(cb["domains"])) for cb in custom_blocks),
        tuple(custom_domains),
        tuple(exclude_domains),
        bool(default_excludes_enabled),
        tuple((str(xl.get("id") or ""), bool(xl.get("enabled", True))) for xl in external_lists_view),
    )
    ext_dir_sig = _sni_ext_lists_dir_sig(lists_cache_dir, external_lists_view)
    cache_key = (sni_cfg_sig, ext_dir_sig)
    with _SNI_COMPILED_COUNT_LOCK:
        if _SNI_COMPILED_COUNT_CACHE["key"] == cache_key:
            return int(_SNI_COMPILED_COUNT_CACHE["count"])
    count = len(cat.compile_from_config_dict({
        "presets": active_presets,
        "custom_blocks": custom_blocks,
        "custom_domains": custom_domains,
        "exclude_domains": exclude_domains,
        "default_excludes_enabled": default_excludes_enabled,
        "external_lists": external_lists_view,
        "external_lists_cache_dir": str(lists_cache_dir),
    }))
    with _SNI_COMPILED_COUNT_LOCK:
        _SNI_COMPILED_COUNT_CACHE.update({"key": cache_key, "count": count})
    return count


def sni_status_payload() -> dict[str, Any]:
    """Zero-fork steady-state SNI Proxy status, preset catalog, config & live traffic stats."""
    cat = _sni_catalog_mod()
    enabled = cfg("sni_proxy_enabled", "no") == "yes"
    eligible, ineligible_reason, doh_port, spoof_v4, spoof_v6 = _sni_eligibility()
    sni_cfg = _sni_read_json_nosymlink(SNI_CONFIG_FILE)

    # Ensure authorized_clients.json is materialized from QueryDB cleanly (safe if unstarted)
    own_ips = _server_own_ips_set()
    try:
        qdb = query_db()
        qdb.set_own_server_ips(own_ips)
        qdb.ensure_sni_auth_materialized()
    except Exception:
        pass

    raw_presets = sni_cfg.get("presets")
    if isinstance(raw_presets, list):
        active_presets = [p for p in raw_presets if isinstance(p, str) and p in cat.PRESETS]
    else:
        active_presets = list(cat.DEFAULT_PRESETS)

    custom_blocks = cat.normalize_custom_blocks(sni_cfg.get("custom_blocks"))
    custom_block_ids = {b["id"] for b in custom_blocks}
    allowed_preset_ids = set(cat.PRESETS) | custom_block_ids
    custom_domains = [
        d for d in (sni_cfg.get("custom_domains") if isinstance(sni_cfg.get("custom_domains"), list) else [])
        if isinstance(d, str) and cat.normalize_domain_rule(d)
    ]
    exclude_domains = [
        d for d in (sni_cfg.get("exclude_domains") if isinstance(sni_cfg.get("exclude_domains"), list) else [])
        if isinstance(d, str) and cat.normalize_domain_rule(d)
    ]
    default_excludes_enabled = bool(sni_cfg.get("default_excludes_enabled", True))
    warp_presets = [
        p for p in (sni_cfg.get("warp_presets") if isinstance(sni_cfg.get("warp_presets"), list) else [])
        if isinstance(p, str) and p in allowed_preset_ids
    ]
    warp_domains = [
        d for d in (sni_cfg.get("warp_domains") if isinstance(sni_cfg.get("warp_domains"), list) else [])
        if isinstance(d, str) and cat.normalize_domain_rule(d)
    ]
    lists_cache_dir = _sni_lists_cache_dir(sni_cfg)
    external_lists_view = _sni_external_lists_view(sni_cfg, cat)

    total_domains = _sni_compiled_domain_count_cached(
        cat,
        active_presets,
        custom_blocks,
        custom_domains,
        exclude_domains,
        default_excludes_enabled,
        external_lists_view,
        lists_cache_dir,
    )

    raw_acl = str(sni_cfg.get("acl_mode") or "authorized").strip().lower()
    acl_mode = "all" if raw_acl in ("all", "open") else "authorized"

    raw_ttl = sni_cfg.get("auth_ttl_hours", 24)
    try:
        auth_ttl_hours = int(raw_ttl) if (not isinstance(raw_ttl, bool) and 1 <= int(raw_ttl) <= 168) else 24
    except (TypeError, ValueError):
        auth_ttl_hours = 24

    allow_cidrs = [
        str(x).strip() for x in (sni_cfg.get("allow_cidrs") if isinstance(sni_cfg.get("allow_cidrs"), list) else [])
        if isinstance(x, str) and x.strip()
    ]
    blocked_devices, blocked_nets = _sni_parse_blocked_devices(sni_cfg.get("blocked_devices"))

    raw_exit = str(sni_cfg.get("exit_mode") or "direct").strip().lower()
    exit_mode = raw_exit if raw_exit in ("direct", "warp", "socks5") else "direct"
    warp_addr = _warp_configured_addr(sni_cfg)
    warp_port = _warp_configured_port(sni_cfg)
    socks5_addr = str(sni_cfg.get("socks5_addr") or "").strip() or warp_addr
    socks5_user = str(sni_cfg.get("socks5_user") or "").strip()
    socks5_auth_set = bool(str(sni_cfg.get("socks5_pass") or ""))

    # Read live runtime stats (fallback to persistent stats), symlink-safe, mtime-cached, zero forks
    stats_doc, has_runtime_stats, stats_sig = _sni_stats_doc_cached()
    running = bool(enabled and has_runtime_stats and _sni_stats_is_fresh(stats_doc))
    status_str = "running" if running else ("stopped" if enabled else "disabled")
    sni_win = _sni_windows_summary_cached(stats_doc, stats_sig)

    detected_list = _safe_qdb_detected_devices(own_ips=own_ips)
    auth_doc = _sni_read_json_nosymlink(SNI_AUTH_FILE)
    users_access, authorized_devices, user_name_map = _sni_build_access_and_devices(
        sni_win, running, blocked_devices, blocked_nets, detected_list,
        own_ips=own_ips, auth_doc=auth_doc, sni_cfg=sni_cfg,
    )

    active_domains_by_preset: dict[str, dict[str, dict[str, Any]]] = {}
    raw_top_hosts = stats_doc.get("top_hosts")
    if isinstance(raw_top_hosts, list):
        for h in raw_top_hosts:
            if not isinstance(h, dict):
                continue
            host_s = str(h.get("host") or "").strip().lower().rstrip(".")
            h_pid = str(h.get("preset") or "").strip()
            if host_s and h_pid in allowed_preset_ids:
                active_domains_by_preset.setdefault(h_pid, {})[host_s] = {
                    "conns": int(h.get("conns") or 0),
                    "bytes_down": int(h.get("bytes_down") or 0),
                    "bytes_up": int(h.get("bytes_up") or 0),
                    "last_seen": int(h.get("last_seen") or 0),
                }

    by_preset_raw = stats_doc.get("by_preset") if isinstance(stats_doc.get("by_preset"), dict) else {}
    presets_out: list[dict[str, Any]] = []
    active_set = set(active_presets)
    for meta in cat.list_presets():
        pid = meta["id"]
        pst = by_preset_raw.get(pid) if isinstance(by_preset_raw.get(pid), dict) else {}
        doms = list(meta["domains"])
        p_act, p_wins, p_users = _sni_enrich_preset_windows(pid, sni_win, running, user_name_map, max_users=20)
        presets_out.append({
            "id": pid,
            "name": meta["name"],
            "category": meta["category"],
            "default_enabled": bool(meta.get("default_enabled", False)),
            "enabled": pid in active_set,
            "domain_count": len(doms),
            "domains": doms,
            "domains_sample": doms[:6],
            "active_domains": active_domains_by_preset.get(pid, {}),
            "bytes_down": int(pst.get("bytes_down") or 0),
            "bytes_up": int(pst.get("bytes_up") or 0),
            "conns": int(pst.get("conns") or 0),
            "active_conns": p_act,
            "windows": p_wins,
            "users": p_users,
        })

    custom_blocks_out: list[dict[str, Any]] = []
    for cb in custom_blocks:
        cb_id = cb["id"]
        pst = by_preset_raw.get(cb_id) if isinstance(by_preset_raw.get(cb_id), dict) else {}
        doms = list(cb["domains"])
        p_act, p_wins, p_users = _sni_enrich_preset_windows(cb_id, sni_win, running, user_name_map, max_users=20)
        custom_blocks_out.append({
            "id": cb_id,
            "name": cb["name"],
            "icon": cb["icon"],
            "custom": True,
            "enabled": bool(cb["enabled"]),
            "domain_count": len(doms),
            "domains": doms,
            "domains_sample": doms[:6],
            "active_domains": active_domains_by_preset.get(cb_id, {}),
            "bytes_down": int(pst.get("bytes_down") or 0),
            "bytes_up": int(pst.get("bytes_up") or 0),
            "conns": int(pst.get("conns") or 0),
            "active_conns": p_act,
            "windows": p_wins,
            "users": p_users,
        })

    stats_out = {
        "active_conns": int(stats_doc.get("active_conns") or 0) if running else 0,
        "own_conns_total": int(stats_doc.get("own_conns_total") or 0),
        "conns_total": int(stats_doc.get("conns_total") or 0),
        "conns_denied": int(stats_doc.get("conns_denied") or 0),
        "conns_denied_acl": int(stats_doc.get("conns_denied_acl") or 0),
        "conns_denied_sni": int(stats_doc.get("conns_denied_sni") or 0),
        "conns_denied_rate": int(stats_doc.get("conns_denied_rate") or 0),
        "conns_denied_ssrf": int(stats_doc.get("conns_denied_ssrf") or 0),
        "dial_errors": int(stats_doc.get("dial_errors") or 0),
        "bytes_up": int(stats_doc.get("bytes_up") or 0),
        "bytes_down": int(stats_doc.get("bytes_down") or 0),
        "windows": sni_win.get("totals") or _empty_sni_win_map(),
        "by_preset": by_preset_raw,
        "top_hosts": stats_doc.get("top_hosts") if isinstance(stats_doc.get("top_hosts"), list) else [],
        "by_client": stats_doc.get("by_client") if isinstance(stats_doc.get("by_client"), list) else [],
        "buckets_1m": stats_doc.get("buckets_1m") if isinstance(stats_doc.get("buckets_1m"), list) else [],
        "buckets_30m": stats_doc.get("buckets_30m") if isinstance(stats_doc.get("buckets_30m"), list) else [],
        "buckets_1h": stats_doc.get("buckets_1h") if isinstance(stats_doc.get("buckets_1h"), list) else [],
    }

    return {
        "ok": True,
        "enabled": enabled,
        "running": running,
        "status": status_str,
        "eligible": eligible,
        "ineligible_reason": ineligible_reason,
        "bind_ip": cfg("bind_ip", ""),
        "spoof_ipv4": spoof_v4,
        "spoof_ipv6": spoof_v6,
        "doh_port": doh_port,
        "acl_mode": acl_mode,
        "auth_ttl_hours": auth_ttl_hours,
        "allow_cidrs": allow_cidrs,
        "blocked_devices": blocked_devices,
        "authorized_clients_count": _sni_authorized_clients_count(auth_doc=auth_doc),
        "users_access": users_access,
        "authorized_devices": authorized_devices,
        "exit_mode": exit_mode,
        "warp_presets": warp_presets,
        "warp_domains": warp_domains,
        "default_excludes_enabled": default_excludes_enabled,
        "default_excludes": list(cat.DEFAULT_EXCLUDE_DOMAINS),
        "external_lists": external_lists_view,
        "external_catalog": [dict(x) for x in getattr(cat, "EXTERNAL_LIST_CATALOG", ())],
        "socks5_addr": socks5_addr,
        "socks5_user": socks5_user,
        "socks5_auth_set": socks5_auth_set,
        "warp_port": warp_port,
        "warp_detected": _warp_socks5_detected(warp_addr),
        "presets": presets_out,
        "custom_blocks": custom_blocks_out,
        "custom_domains": custom_domains,
        "exclude_domains": exclude_domains,
        "total_domains": total_domains,
        "stats": stats_out,
    }


def _sni_apply_config_update(body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
    """Validate and atomically apply POST /api/sni/config with full rollback on bridge failure."""
    cat = _sni_catalog_mod()
    cur_cfg = _sni_read_json_nosymlink(SNI_CONFIG_FILE)
    prev_enabled_str = cfg("sni_proxy_enabled", "no")
    prev_spoof4 = cfg("sni_spoof_ipv4", "")
    prev_spoof6 = cfg("sni_spoof_ipv6", "")

    # 1. enabled (strict bool)
    if "enabled" in body:
        if not isinstance(body["enabled"], bool):
            return 400, {"ok": False, "error": "enabled must be a boolean"}
        new_enabled = body["enabled"]
    else:
        new_enabled = (prev_enabled_str == "yes")

    # 2. presets (subset of sni_catalog.PRESETS)
    if "presets" in body:
        raw_p = body["presets"]
        if not isinstance(raw_p, list):
            return 400, {"ok": False, "error": "presets must be a list"}
        new_presets: list[str] = []
        for item in raw_p:
            if not isinstance(item, str) or item not in cat.PRESETS:
                return 400, {"ok": False, "error": f"unknown preset: {item!r}"}
            if item not in new_presets:
                new_presets.append(item)
    else:
        cur_p = cur_cfg.get("presets")
        new_presets = [p for p in cur_p if isinstance(p, str) and p in cat.PRESETS] if isinstance(cur_p, list) else list(cat.DEFAULT_PRESETS)

    # 3. custom_domains & exclude_domains
    def _parse_rules(field: str, fallback: Any) -> tuple[list[str] | None, str]:
        if field not in body:
            if isinstance(fallback, list):
                return [x for x in fallback if isinstance(x, str) and cat.normalize_domain_rule(x)], ""
            return [], ""
        raw_list = body[field]
        if not isinstance(raw_list, list):
            return None, f"{field} must be a list"
        if len(raw_list) > SNI_MAX_CUSTOM_RULES:
            return None, f"{field} exceeds maximum of {SNI_MAX_CUSTOM_RULES} rules"
        out: list[str] = []
        seen: set[str] = set()
        for item in raw_list:
            if not isinstance(item, str):
                return None, f"{field} entries must be strings"
            norm = cat.normalize_domain_rule(item)
            if not norm:
                return None, f"invalid domain rule in {field}: {item!r}"
            if norm not in seen:
                seen.add(norm)
                out.append(norm)
        return out, ""

    new_custom, err_c = _parse_rules("custom_domains", cur_cfg.get("custom_domains"))
    if new_custom is None:
        return 400, {"ok": False, "error": err_c}
    new_exclude, err_e = _parse_rules("exclude_domains", cur_cfg.get("exclude_domains"))
    if new_exclude is None:
        return 400, {"ok": False, "error": err_e}

    # 3a. v1.3.9 user-defined custom SNI blocks (`custom_blocks`)
    prev_custom_blocks = cat.normalize_custom_blocks(cur_cfg.get("custom_blocks"))
    prev_cb_ids = {b["id"] for b in prev_custom_blocks}
    if "custom_blocks" in body:
        new_custom_blocks, err_cb = _sni_validate_custom_blocks(body["custom_blocks"], cat)
        if new_custom_blocks is None:
            return 400, {"ok": False, "error": err_cb}
    else:
        new_custom_blocks = prev_custom_blocks
    allowed_wp_ids = set(cat.PRESETS) | {b["id"] for b in new_custom_blocks}

    # 3b. v1.3.7/v1.3.9 selective WARP presets/domains (built-in presets + valid custom_blocks),
    # default excludes toggle & external HTTPS lists
    if "warp_presets" in body:
        raw_wp = body["warp_presets"]
        if not isinstance(raw_wp, list):
            return 400, {"ok": False, "error": "warp_presets must be a list"}
        new_warp_presets: list[str] = []
        for item in raw_wp:
            if not isinstance(item, str):
                return 400, {"ok": False, "error": f"unknown warp preset: {item!r}"}
            if item not in allowed_wp_ids:
                if item in prev_cb_ids:
                    # Auto-drop custom block IDs deleted in this update
                    continue
                return 400, {"ok": False, "error": f"unknown warp preset: {item!r}"}
            if item not in new_warp_presets:
                new_warp_presets.append(item)
    else:
        cur_wp = cur_cfg.get("warp_presets")
        new_warp_presets = [p for p in cur_wp if isinstance(p, str) and p in allowed_wp_ids] if isinstance(cur_wp, list) else []

    new_warp_domains, err_wd = _parse_rules("warp_domains", cur_cfg.get("warp_domains"))
    if new_warp_domains is None:
        return 400, {"ok": False, "error": err_wd}

    if "default_excludes_enabled" in body:
        if not isinstance(body["default_excludes_enabled"], bool):
            return 400, {"ok": False, "error": "default_excludes_enabled must be a boolean"}
        new_default_excludes = body["default_excludes_enabled"]
    else:
        new_default_excludes = bool(cur_cfg.get("default_excludes_enabled", True))

    if "external_lists" in body:
        new_ext_lists, err_xl = _sni_validate_external_lists(body["external_lists"], cat)
        if new_ext_lists is None:
            return 400, {"ok": False, "error": err_xl}
    else:
        cur_xl = cur_cfg.get("external_lists")
        if isinstance(cur_xl, list):
            validated_cur, _err_cur = _sni_validate_external_lists(cur_xl, cat)
            new_ext_lists = validated_cur if validated_cur is not None else []
        else:
            new_ext_lists = []
    lists_cache_dir = _sni_lists_cache_dir(cur_cfg)

    # 4. acl_mode ("authorized" | "all")
    if "acl_mode" in body:
        raw_acl = body["acl_mode"]
        if not isinstance(raw_acl, str) or raw_acl not in ("authorized", "all"):
            return 400, {"ok": False, "error": "acl_mode must be 'authorized' or 'all'"}
        acl_mode_api = raw_acl
    else:
        cur_acl = str(cur_cfg.get("acl_mode") or "authorized").strip().lower()
        acl_mode_api = "all" if cur_acl in ("all", "open") else "authorized"
    acl_mode_daemon = "open" if acl_mode_api == "all" else "authorized"

    # 5. auth_ttl_hours (1..168)
    if "auth_ttl_hours" in body:
        raw_ttl = body["auth_ttl_hours"]
        if isinstance(raw_ttl, bool) or not isinstance(raw_ttl, int) or not (1 <= raw_ttl <= 168):
            return 400, {"ok": False, "error": "auth_ttl_hours must be an integer in 1..168"}
        new_ttl = raw_ttl
    else:
        cur_ttl = cur_cfg.get("auth_ttl_hours", 24)
        new_ttl = int(cur_ttl) if (not isinstance(cur_ttl, bool) and isinstance(cur_ttl, (int, float)) and 1 <= int(cur_ttl) <= 168) else 24

    # 6. allow_cidrs (reject /0 and broad global < /8 IPv4 or < /32 IPv6)
    if "allow_cidrs" in body:
        raw_cidrs = body["allow_cidrs"]
        if not isinstance(raw_cidrs, list):
            return 400, {"ok": False, "error": "allow_cidrs must be a list"}
        if len(raw_cidrs) > SNI_MAX_CIDRS:
            return 400, {"ok": False, "error": f"allow_cidrs exceeds maximum of {SNI_MAX_CIDRS} entries"}
        new_cidrs: list[str] = []
        seen_c: set[str] = set()
        for item in raw_cidrs:
            if not isinstance(item, str) or not item.strip():
                return 400, {"ok": False, "error": f"invalid CIDR: {item!r}"}
            try:
                net = ipaddress.ip_network(item.strip(), strict=False)
            except ValueError:
                return 400, {"ok": False, "error": f"invalid CIDR: {item!r}"}
            if net.prefixlen == 0:
                return 400, {"ok": False, "error": f"/0 CIDR is not allowed: {item!r}"}
            is_priv = net.is_private or net.is_loopback
            min_plen = 8 if net.version == 4 else 32
            if not is_priv and net.prefixlen < min_plen:
                return 400, {"ok": False, "error": f"global CIDR {net} too broad (minimum /{min_plen})"}
            norm_s = str(net)
            if norm_s not in seen_c:
                seen_c.add(norm_s)
                new_cidrs.append(norm_s)
    else:
        cur_cidrs = cur_cfg.get("allow_cidrs")
        new_cidrs = [str(x).strip() for x in cur_cidrs if isinstance(x, str) and x.strip()] if isinstance(cur_cidrs, list) else []

    # 7. exit_mode ("direct" | "warp" | "socks5") & socks5_addr
    if "exit_mode" in body:
        raw_ex = body["exit_mode"]
        if not isinstance(raw_ex, str) or raw_ex not in ("direct", "warp", "socks5"):
            return 400, {"ok": False, "error": "exit_mode must be 'direct', 'warp', or 'socks5'"}
        new_exit = raw_ex
    else:
        cur_ex = str(cur_cfg.get("exit_mode") or "direct").strip().lower()
        new_exit = cur_ex if cur_ex in ("direct", "warp", "socks5") else "direct"

    warp_addr = _warp_configured_addr(cur_cfg)
    if "socks5_addr" in body:
        raw_s5 = body["socks5_addr"]
        if not isinstance(raw_s5, str):
            return 400, {"ok": False, "error": "socks5_addr must be a string"}
        s5_clean = raw_s5.strip()
        if s5_clean:
            if _sni_parse_socks5_addr(s5_clean) is None:
                return 400, {"ok": False, "error": f"invalid socks5_addr (expected host:port): {s5_clean!r}"}
        elif new_exit == "socks5":
            return 400, {"ok": False, "error": "socks5_addr is required when exit_mode='socks5'"}
        new_s5 = s5_clean
    else:
        new_s5 = str(cur_cfg.get("socks5_addr") or "").strip()
        if new_exit == "socks5" and _sni_parse_socks5_addr(new_s5) is None:
            return 400, {"ok": False, "error": "socks5_addr is required when exit_mode='socks5'"}

    # 7b. Optional SOCKS5 credentials (preserve socks5_pass when omitted; never expose in responses)
    if "socks5_user" in body:
        raw_su = body["socks5_user"]
        if raw_su is None:
            new_s5_user = ""
        elif not isinstance(raw_su, str):
            return 400, {"ok": False, "error": "socks5_user must be a string"}
        else:
            su_val = raw_su.strip()
            if len(su_val) > 128 or any(ord(c) < 0x20 or ord(c) == 0x7F for c in su_val):
                return 400, {"ok": False, "error": "invalid socks5_user"}
            new_s5_user = su_val
    else:
        new_s5_user = str(cur_cfg.get("socks5_user") or "").strip()

    if "socks5_clear_pass" in body and not isinstance(body["socks5_clear_pass"], bool):
        return 400, {"ok": False, "error": "socks5_clear_pass must be a boolean"}
    clear_s5_pass = bool(body.get("socks5_clear_pass", False))
    if clear_s5_pass:
        new_s5_pass = ""
    elif "socks5_pass" in body and body["socks5_pass"] is not None:
        raw_sp = body["socks5_pass"]
        if not isinstance(raw_sp, str):
            return 400, {"ok": False, "error": "socks5_pass must be a string"}
        if raw_sp == "":
            new_s5_pass = ""
        else:
            if len(raw_sp) > 256 or any(ord(c) < 0x20 or ord(c) == 0x7F for c in raw_sp):
                return 400, {"ok": False, "error": "invalid socks5_pass"}
            new_s5_pass = raw_sp
    else:
        new_s5_pass = str(cur_cfg.get("socks5_pass") or "")

    # 8. Eligibility gate when enabling
    eligible, ineligible_reason, doh_port, spoof_v4, spoof_v6 = _sni_eligibility()
    if new_enabled and not eligible:
        return 409, {
            "ok": False,
            "error": ineligible_reason,
            "data": {"reason": ineligible_reason, "doh_port": doh_port, "spoof_ipv4": spoof_v4},
        }

    # Best-effort non-fatal fetch for any newly enabled external list lacking a cache file
    for xl in new_ext_lists:
        if not xl.get("enabled", True):
            continue
        lp = lists_cache_dir / f"{xl['id']}.list"
        if lp.is_file() or lp.is_symlink():
            continue
        try:
            cat.fetch_external_list(xl["id"], xl["url"], cache_dir=lists_cache_dir, timeout=6.0)
        except Exception as exc:
            try:
                _sni_atomic_write_json(
                    lists_cache_dir / f"{xl['id']}.meta.json",
                    {
                        "id": xl["id"],
                        "url": xl["url"],
                        "rule_count": 0,
                        "updated_at": int(time.time()),
                        "ok": False,
                        "error": str(exc)[:240],
                    },
                    mode=0o644,
                )
            except OSError:
                pass

    # Build updated sni-config.json preserving existing runtime/credentials & blocked_devices fields
    preserved_blocked, _ = _sni_parse_blocked_devices(cur_cfg.get("blocked_devices"))
    next_cfg = dict(cur_cfg)
    listen_ips = _sni_compute_listen_ips(spoof_v4, spoof_v6)
    next_cfg.update({
        "listen_ips": listen_ips,
        "listen_port": 443,
        "own_domain": cfg("domain", "").strip(),
        "own_ips": [ip for ip in (spoof_v4, spoof_v6) if ip],
        "internal_doh_host": str(cur_cfg.get("internal_doh_host") or "127.0.0.1"),
        "internal_doh_port": int(cur_cfg.get("internal_doh_port") or cfg("sni_internal_doh_port", "10443") or 10443),
        "presets": new_presets,
        "custom_blocks": new_custom_blocks,
        "custom_domains": new_custom,
        "exclude_domains": new_exclude,
        "default_excludes_enabled": new_default_excludes,
        "external_lists": new_ext_lists,
        "external_lists_cache_dir": str(lists_cache_dir),
        "isolate_domains": cur_cfg.get("isolate_domains") if isinstance(cur_cfg.get("isolate_domains"), list) else list(cat.DEFAULT_ISOLATE_DOMAINS),
        "domains_file": str(SNI_DOMAINS_FILE),
        "acl_mode": acl_mode_daemon,
        "authorized_clients_path": str(SNI_AUTH_FILE),
        "auth_ttl_hours": new_ttl,
        "cgnat_v4_prefixlen": cur_cfg.get("cgnat_v4_prefixlen", 24),
        "allow_cidrs": new_cidrs,
        "blocked_devices": preserved_blocked,
        "exit_mode": new_exit,
        "warp_presets": new_warp_presets,
        "warp_domains": new_warp_domains,
        "warp_socks5": warp_addr,
        "socks5_addr": new_s5 if new_exit == "socks5" else (new_s5 or warp_addr),
        "socks5_user": new_s5_user,
        "socks5_pass": new_s5_pass,
        "stats_path": str(SNI_STATS_FILE),
        "persist_stats_path": str(SNI_PERSIST_STATS_FILE),
    })

    # Snapshot previous SNI files for clean rollback
    had_prev_sni_cfg = SNI_CONFIG_FILE.is_file() and not SNI_CONFIG_FILE.is_symlink()
    prev_sni_cfg_bytes = SNI_CONFIG_FILE.read_bytes() if had_prev_sni_cfg else b""
    had_prev_domains = SNI_DOMAINS_FILE.is_file() and not SNI_DOMAINS_FILE.is_symlink()
    prev_domains_bytes = SNI_DOMAINS_FILE.read_bytes() if had_prev_domains else b""

    try:
        _sni_atomic_write_json(SNI_CONFIG_FILE, next_cfg, mode=0o640)
        cat.compile_from_config_file(SNI_CONFIG_FILE, SNI_DOMAINS_FILE)
        invalidate_sni_compiled_count_cache()
        _config_set_many({
            "sni_proxy_enabled": "yes" if new_enabled else "no",
            "sni_spoof_ipv4": spoof_v4,
            "sni_spoof_ipv6": spoof_v6,
        })
    except OSError as exc:
        return 500, {"ok": False, "error": f"failed writing SNI configuration: {exc}"}

    if _QUERY_DB_INST is not None:
        try:
            _QUERY_DB_INST.set_sni_auth_ttl(float(new_ttl) * 3600.0)
        except Exception:
            pass

    code, out = bridge("sni-apply", timeout=90)
    if code != 0:
        # Roll back sni-config.json & sni-domains.list safely (symlink-checked);
        # avoid leaving sni_proxy_enabled='yes' drifted when live _sni_rollback disabled SNI.
        try:
            if had_prev_sni_cfg:
                _sni_assert_no_symlink(SNI_CONFIG_FILE)
                fd_r, tmp_r = tempfile.mkstemp(dir=str(SNI_CONFIG_FILE.parent), prefix=".sni-rb.")
                try:
                    os.chmod(tmp_r, 0o600)
                    with os.fdopen(fd_r, "wb") as fh:
                        fh.write(prev_sni_cfg_bytes)
                        fh.flush()
                    os.chmod(tmp_r, 0o640)
                    os.replace(tmp_r, SNI_CONFIG_FILE)
                except Exception:
                    try:
                        os.unlink(tmp_r)
                    except OSError:
                        pass
            elif SNI_CONFIG_FILE.is_file() and not SNI_CONFIG_FILE.is_symlink():
                SNI_CONFIG_FILE.unlink()
            if had_prev_domains:
                _sni_assert_no_symlink(SNI_DOMAINS_FILE)
                fd_d, tmp_d = tempfile.mkstemp(dir=str(SNI_DOMAINS_FILE.parent), prefix=".sni-drb.")
                try:
                    os.chmod(tmp_d, 0o644)
                    with os.fdopen(fd_d, "wb") as fh:
                        fh.write(prev_domains_bytes)
                        fh.flush()
                    os.replace(tmp_d, SNI_DOMAINS_FILE)
                except Exception:
                    try:
                        os.unlink(tmp_d)
                    except OSError:
                        pass
            elif SNI_DOMAINS_FILE.is_file() and not SNI_DOMAINS_FILE.is_symlink():
                SNI_DOMAINS_FILE.unlink()

            if prev_enabled_str == "yes":
                _config_set_many({
                    "sni_proxy_enabled": "yes",
                    "sni_spoof_ipv4": prev_spoof4,
                    "sni_spoof_ipv6": prev_spoof6,
                })
                rb_code, _rb_out = bridge("sni-apply", timeout=90)
                if rb_code != 0:
                    _config_set_many({
                        "sni_proxy_enabled": "no",
                        "sni_spoof_ipv4": prev_spoof4,
                        "sni_spoof_ipv6": prev_spoof6,
                    })
            else:
                _config_set_many({
                    "sni_proxy_enabled": prev_enabled_str,
                    "sni_spoof_ipv4": prev_spoof4,
                    "sni_spoof_ipv6": prev_spoof6,
                })
        except OSError:
            pass
        invalidate_sni_compiled_count_cache()
        invalidate_json_file_cache()
        err_msg = out.strip() or f"sni-apply exited with code {code}"
        try:
            parsed_out = json.loads(out)
            if isinstance(parsed_out, dict) and parsed_out.get("error"):
                err_msg = str(parsed_out["error"])
        except Exception:
            pass
        return 500, {"ok": False, "error": err_msg, "data": {"output": out}}

    invalidate_all_runtime_caches()
    return 200, {"ok": True, "data": sni_status_payload()}


def _sni_toggle_device_block(body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
    """Validate and atomically toggle a device prefix in sni-config.json blocked_devices."""
    norm_prefix = _sni_normalize_device_prefix(body.get("prefix"))
    if norm_prefix is None:
        return 400, {"ok": False, "error": "invalid or disallowed device prefix"}
    raw_en = body.get("enabled")
    if not isinstance(raw_en, bool):
        return 400, {"ok": False, "error": "enabled must be a boolean"}

    try:
        _sni_assert_no_symlink(SNI_CONFIG_FILE)
    except OSError as exc:
        return 500, {"ok": False, "error": str(exc)}

    cur_cfg = _sni_read_json_nosymlink(SNI_CONFIG_FILE)
    cur_blocked, _ = _sni_parse_blocked_devices(cur_cfg.get("blocked_devices"))
    if raw_en:
        next_blocked = [p for p in cur_blocked if p != norm_prefix]
    else:
        if norm_prefix in cur_blocked:
            next_blocked = list(cur_blocked)
        else:
            if len(cur_blocked) >= SNI_MAX_BLOCKED_DEVICES:
                return 400, {"ok": False, "error": f"blocked_devices exceeds maximum of {SNI_MAX_BLOCKED_DEVICES} entries"}
            next_blocked = cur_blocked + [norm_prefix]

    next_cfg = dict(cur_cfg)
    next_cfg["blocked_devices"] = next_blocked

    had_prev = SNI_CONFIG_FILE.is_file() and not SNI_CONFIG_FILE.is_symlink()
    prev_bytes = SNI_CONFIG_FILE.read_bytes() if had_prev else b""
    try:
        _sni_atomic_write_json(SNI_CONFIG_FILE, next_cfg, mode=0o640)
    except OSError as exc:
        return 500, {"ok": False, "error": f"failed writing SNI configuration: {exc}"}

    try:
        qdb = query_db()
        qdb.invalidate_sni_policy_cache()
        qdb.ensure_sni_auth_materialized()
        qdb.flush_sni_auth()
    except Exception:
        pass

    if cfg("sni_proxy_enabled", "no") == "yes":
        rc_sni, out_sni = bridge("sni-apply", timeout=90)
        if rc_sni != 0:
            try:
                if had_prev:
                    _sni_assert_no_symlink(SNI_CONFIG_FILE)
                    fd_r, tmp_r = tempfile.mkstemp(dir=str(SNI_CONFIG_FILE.parent), prefix=".sni-drb.")
                    try:
                        os.chmod(tmp_r, 0o600)
                        with os.fdopen(fd_r, "wb") as fh:
                            fh.write(prev_bytes)
                            fh.flush()
                            os.fsync(fh.fileno())
                        os.chmod(tmp_r, 0o640)
                        os.replace(tmp_r, SNI_CONFIG_FILE)
                    except Exception:
                        try:
                            os.unlink(tmp_r)
                        except OSError:
                            pass
                elif SNI_CONFIG_FILE.is_file() and not SNI_CONFIG_FILE.is_symlink():
                    SNI_CONFIG_FILE.unlink()
            except OSError:
                pass
            try:
                qdb = query_db()
                qdb.invalidate_sni_policy_cache()
                qdb.flush_sni_auth()
            except Exception:
                pass
            err_msg = out_sni.strip() or f"sni-apply exited with code {rc_sni}"
            try:
                parsed_out = json.loads(out_sni)
                if isinstance(parsed_out, dict) and parsed_out.get("error"):
                    err_msg = str(parsed_out["error"])
            except Exception:
                pass
            return 502, {"ok": False, "error": err_msg, "data": {"output": out_sni}}

    invalidate_all_runtime_caches()
    return 200, {"ok": True, "data": sni_status_payload()}


def _sni_sync_external_lists(body: dict[str, Any] | None = None) -> tuple[int, dict[str, Any]]:
    """Fetch all enabled external HTTPS lists (optionally persisting draft external_lists first), recompile & reload."""
    cat = _sni_catalog_mod()
    cur_cfg = _sni_read_json_nosymlink(SNI_CONFIG_FILE)
    lists_cache_dir = _sni_lists_cache_dir(cur_cfg)

    if isinstance(body, dict) and "external_lists" in body:
        new_ext_lists, err_xl = _sni_validate_external_lists(body["external_lists"], cat)
        if new_ext_lists is None:
            return 400, {"ok": False, "error": err_xl}
        next_cfg = dict(cur_cfg)
        next_cfg["external_lists"] = new_ext_lists
        next_cfg["external_lists_cache_dir"] = str(lists_cache_dir)
        try:
            _sni_atomic_write_json(SNI_CONFIG_FILE, next_cfg, mode=0o640)
        except OSError as exc:
            return 500, {"ok": False, "error": f"failed writing SNI configuration: {exc}"}
        cur_cfg = next_cfg

    raw_xl = cur_cfg.get("external_lists")
    ext_lists = _sni_external_lists_view(cur_cfg, cat) if isinstance(raw_xl, list) else []

    sync_results: list[dict[str, Any]] = []
    for xl in ext_lists:
        if not xl.get("enabled", True):
            continue
        lid = xl["id"]
        url = xl["url"]
        try:
            meta = cat.fetch_external_list(lid, url, cache_dir=lists_cache_dir, timeout=15.0)
            sync_results.append({
                "id": lid,
                "ok": True,
                "rules_count": int(meta.get("rule_count") or 0),
                "error": "",
            })
        except Exception as exc:
            err_s = str(exc)[:240]
            prev_meta = _sni_read_json_nosymlink(lists_cache_dir / f"{lid}.meta.json")
            try:
                _sni_atomic_write_json(
                    lists_cache_dir / f"{lid}.meta.json",
                    {
                        "id": lid,
                        "url": url,
                        "rule_count": int(prev_meta.get("rule_count") or xl.get("rules_count") or 0),
                        "updated_at": int(prev_meta.get("updated_at") or 0),
                        "ok": False,
                        "error": err_s,
                    },
                    mode=0o644,
                )
            except OSError:
                pass
            sync_results.append({"id": lid, "ok": False, "rules_count": int(prev_meta.get("rule_count") or 0), "error": err_s})

    try:
        cat.compile_from_config_file(SNI_CONFIG_FILE, SNI_DOMAINS_FILE)
        invalidate_sni_compiled_count_cache()
    except OSError as exc:
        return 500, {"ok": False, "error": f"failed compiling SNI domain list: {exc}"}

    if cfg("sni_proxy_enabled", "no") == "yes":
        rc_sni, out_sni = bridge("sni-apply", timeout=90)
        if rc_sni != 0:
            err_msg = out_sni.strip() or f"sni-apply exited with code {rc_sni}"
            try:
                parsed_out = json.loads(out_sni)
                if isinstance(parsed_out, dict) and parsed_out.get("error"):
                    err_msg = str(parsed_out["error"])
            except Exception:
                pass
            invalidate_all_runtime_caches()
            return 502, {"ok": False, "error": err_msg, "data": {"output": out_sni, "sync_results": sync_results}}

    invalidate_all_runtime_caches()
    status_data = sni_status_payload()
    status_data["sync_results"] = sync_results
    return 200, {"ok": True, "data": status_data}


def _sni_prune_devices_payload(body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
    """Prune non-blocked inactive devices (0 active conns & 0 SNI bytes or stale >1h) from QueryDB & authorized_clients.json."""
    raw_mode = str(body.get("mode") or "inactive").strip().lower()
    if raw_mode != "inactive":
        return 400, {"ok": False, "error": "mode must be 'inactive'"}
    raw_uid = body.get("user_id")
    uid_f = ""
    if raw_uid is not None:
        if not isinstance(raw_uid, str):
            return 400, {"ok": False, "error": "user_id must be a string"}
        uid_f = raw_uid.strip()
        if uid_f and not _valid_analytics_user_filter(uid_f):
            return 400, {"ok": False, "error": wt_fb("web_user_bad_id")}

    sni_en = cfg("sni_proxy_enabled", "no") == "yes"
    stats_doc, has_rt, stats_sig = _sni_stats_doc_cached()
    sni_run = bool(sni_en and has_rt and _sni_stats_is_fresh(stats_doc))
    sni_win = _sni_windows_summary_cached(stats_doc, stats_sig)
    sni_cfg = _sni_read_json_nosymlink(SNI_CONFIG_FILE)
    blocked_strs, _blocked_nets = _sni_parse_blocked_devices(sni_cfg.get("blocked_devices"))

    act_dev = sni_win.get("active_by_device") if sni_run and isinstance(sni_win.get("active_by_device"), dict) else {}
    active_prefixes = {p for p, c in act_dev.items() if int(c or 0) > 0}
    by_dev = sni_win.get("by_device") if isinstance(sni_win.get("by_device"), dict) else {}

    # Collect stale historical devices from 30d telemetry & SNI stats so pruned devices don't resurrect visually
    extra_devices: list[dict[str, Any]] = []
    telem_map = _safe_qdb_telemetry()
    for t_uid, tu in telem_map.items():
        if not isinstance(tu, dict):
            continue
        for td in (tu.get("devices") if isinstance(tu.get("devices"), list) else []):
            if not isinstance(td, dict):
                continue
            pref = str(td.get("prefix") or "").strip()
            if pref:
                extra_devices.append({
                    "prefix": pref,
                    "ip": str(td.get("ip") or pref.split("/", 1)[0]),
                    "user_id": str(t_uid),
                    "last_seen": float(int(td.get("last_seen_ms") or 0) // 1000),
                })
    for pref_k, sd in by_dev.items():
        if not isinstance(sd, dict):
            continue
        pref = str(sd.get("prefix") or pref_k).strip()
        if pref:
            extra_devices.append({
                "prefix": pref,
                "ip": str(sd.get("ip") or pref.split("/", 1)[0]),
                "user_id": str(sd.get("user_id") or ""),
                "last_seen": float(sd.get("last_seen") or 0),
                "sni_bytes": int(sd.get("bytes_down") or 0) + int(sd.get("bytes_up") or 0),
            })

    qdb = query_db()
    try:
        qdb.set_own_server_ips(_server_own_ips_set())
    except Exception:
        pass
    pruned = int(
        qdb.prune_inactive_devices(
            user_id=uid_f,
            active_prefixes=active_prefixes,
            traffic_by_prefix=by_dev,
            blocked_prefixes=blocked_strs,
            extra_devices=extra_devices,
            stale_after_s=3600.0,
        )
    )
    invalidate_all_runtime_caches()
    return 200, {
        "ok": True,
        "data": {
            "pruned": pruned,
            "sni": sni_status_payload(),
            "users_data": users_payload(),
        },
    }


def _users_toggle_sni(body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
    """Validate and toggle per-user SNI Proxy access for _admin (optionally synced with _dot), _dot, or u_*."""
    uid = str(body.get("id") or "").strip()
    if uid not in ("_admin", "_dot") and not USER_ID_RE.fullmatch(uid):
        return 400, {"ok": False, "error": wt_fb("web_user_bad_id")}
    raw_flag = body.get("sni_enabled")
    if not isinstance(raw_flag, bool):
        return 400, {"ok": False, "error": "sni_enabled must be a boolean"}
    raw_sync_dot = body.get("sync_dot", True)
    if not isinstance(raw_sync_dot, bool):
        return 400, {"ok": False, "error": "sync_dot must be a boolean"}

    flag_str = "yes" if raw_flag else "no"
    prev_cfg_map: dict[str, str] = {}
    prev_user_flag = True
    sync_dot_applied = False

    if uid == "_admin":
        prev_cfg_map["sni_admin_enabled"] = cfg("sni_admin_enabled", "yes")
        cfg_updates = {"sni_admin_enabled": flag_str}
        if raw_sync_dot:
            prev_cfg_map["sni_dot_enabled"] = cfg("sni_dot_enabled", "yes")
            cfg_updates["sni_dot_enabled"] = flag_str
            sync_dot_applied = True
        _config_set_many(cfg_updates)
    elif uid == "_dot":
        prev_cfg_map["sni_dot_enabled"] = cfg("sni_dot_enabled", "yes")
        _config_set_many({"sni_dot_enabled": flag_str})
    else:
        existing_u = _fetch_single_user(uid)
        if existing_u is None:
            return 404, {"ok": False, "error": "user not found"}
        prev_user_flag = bool(existing_u.get("sni_enabled", True))
        rc_u, out_u = bridge("users_set_sni", uid, flag_str, timeout=30)
        if rc_u != 0:
            return 502, {"ok": False, "error": out_u.strip() or wt("web_action_rc", rc_u), "data": {"output": out_u}}

    invalidate_config_cache()
    invalidate_drift_cache()
    try:
        qdb = query_db()
        qdb.invalidate_users_cache()
        qdb.invalidate_sni_policy_cache()
        qdb.ensure_sni_auth_materialized()
        qdb.flush_sni_auth()
    except Exception:
        pass

    if cfg("sni_proxy_enabled", "no") == "yes":
        rc_app, out_app = bridge("apply", timeout=90)
        if rc_app != 0:
            try:
                if prev_cfg_map:
                    _config_set_many(prev_cfg_map)
                else:
                    bridge("users_set_sni", uid, "yes" if prev_user_flag else "no", timeout=30)
            except Exception:
                pass
            invalidate_config_cache()
            invalidate_drift_cache()
            try:
                qdb = query_db()
                qdb.invalidate_users_cache()
                qdb.invalidate_sni_policy_cache()
                qdb.flush_sni_auth()
            except Exception:
                pass
            return 502, {
                "ok": False,
                "error": out_app.strip() or wt("web_action_rc", rc_app),
                "data": {"output": out_app},
            }

    invalidate_all_runtime_caches()
    return 200, {
        "ok": True,
        "data": {
            "id": uid,
            "sni_enabled": raw_flag,
            "sync_dot": sync_dot_applied,
            "users_data": users_payload(),
            "sni": sni_status_payload(),
        },
    }


_PULSE_CACHE_LOCK = threading.Lock()
_PULSE_CACHE_TTL = 0.8
_PULSE_CACHE: dict[str, Any] = {"at": 0.0, "key": None, "payload": None, "frame": None, "active": False}


def invalidate_pulse_cache() -> None:
    with _PULSE_CACHE_LOCK:
        _PULSE_CACHE.update({"at": 0.0, "key": None, "payload": None, "frame": None, "active": False})


def _sni_files_sig() -> tuple[Any, ...]:
    return (
        _file_stat_sig(SNI_AUTH_FILE),
        _file_stat_sig(SNI_CONFIG_FILE),
        _file_stat_sig(USERS_FILE),
        _file_stat_sig(GODNS_CONFIG),
    )


def _pulse_change_sig(qdb: Any) -> tuple[Any, ...]:
    """Ultra-cheap (<0.05ms) state fingerprint driving SSE event: pulse emissions."""
    return (
        int(qdb.bus.seq),
        int(qdb.clear_generation),
        _file_stat_sig(SNI_STATS_FILE),
        _file_stat_sig(SNI_PERSIST_STATS_FILE),
        *_sni_files_sig(),
    )


def _build_live_pulse_payload(qdb: Any) -> dict[str, Any]:
    """Compact (<4 KB) real-time pulse payload for /api/logs/stream (zero subprocess forks, 0.8s shared cache)."""
    stats_doc, has_rt, stats_sig = _sni_stats_doc_cached()
    cache_key = (
        id(qdb),
        int(qdb.bus.seq),
        int(getattr(qdb, "clear_generation", 0)),
        stats_sig,
        _sni_files_sig(),
    )
    now_m = time.monotonic()
    with _PULSE_CACHE_LOCK:
        if (
            _PULSE_CACHE["key"] == cache_key
            and _PULSE_CACHE["payload"] is not None
            and (now_m - float(_PULSE_CACHE["at"])) < _PULSE_CACHE_TTL
        ):
            return copy.deepcopy(_PULSE_CACHE["payload"])

    cat = _sni_catalog_mod()
    ts_ms = int(time.time() * 1000)
    bus_stats = qdb.bus.stats()

    sni_en = cfg("sni_proxy_enabled", "no") == "yes"
    sni_run = bool(sni_en and has_rt and _sni_stats_is_fresh(stats_doc))
    sni_win = _sni_windows_summary_cached(stats_doc, stats_sig)
    sni_cfg = _sni_read_json_nosymlink(SNI_CONFIG_FILE)
    blocked_strs, blocked_nets = _sni_parse_blocked_devices(sni_cfg.get("blocked_devices"))

    raw_presets = sni_cfg.get("presets")
    active_presets = (
        {p for p in raw_presets if isinstance(p, str) and p in cat.PRESETS}
        if isinstance(raw_presets, list)
        else set(cat.DEFAULT_PRESETS)
    )

    try:
        telem_map = qdb.user_telemetry()
        if not isinstance(telem_map, dict):
            telem_map = {}
    except Exception:
        telem_map = {}
    try:
        detected_list = qdb.list_detected_devices()
        if not isinstance(detected_list, list):
            detected_list = []
    except Exception:
        detected_list = []

    auth_doc = _sni_read_json_nosymlink(SNI_AUTH_FILE)
    users_access, authorized_devices, user_name_map = _sni_build_access_and_devices(
        sni_win, sni_run, blocked_strs, blocked_nets, detected_list,
        auth_doc=auth_doc, sni_cfg=sni_cfg,
    )

    # Read cached legacy stats without forking stats.py
    with _USTATS_LOCK:
        legacy_smap = dict(_USTATS_CACHE["data"]) if isinstance(_USTATS_CACHE.get("data"), dict) else {}

    by_client_map: dict[str, dict[str, Any]] = {}
    raw_bc = stats_doc.get("by_client")
    if isinstance(raw_bc, list):
        for cl in raw_bc:
            if isinstance(cl, dict):
                cuid = str(cl.get("user_id") or "").strip()
                if cuid:
                    by_client_map[cuid] = cl

    users_live: dict[str, dict[str, Any]] = {}
    for ua in users_access:
        uid = ua["id"]
        st = _build_user_live_stats(
            uid,
            legacy_smap.get(uid),
            telem_map,
            sni_win,
            sni_run,
            by_client_map,
            series_uid=("_admin_all" if uid == "_admin" else uid),
        )
        users_live[uid] = {
            "last_seen_ms": int(st["last_seen_ms"]),
            "last_domain": st["last_domain"],
            "last_ip": st["last_ip"],
            "last_proto": st["last_proto"],
            "last_active_seen_ms": int(st["last_active_seen_ms"]),
            "last_active_domain": st["last_active_domain"],
            "paused_seen_ms": int(st["paused_seen_ms"]),
            "active_conns": int(st["active_conns"]),
            "sni_enabled": bool(ua["sni_enabled"]),
            "devices_count": int(ua["devices_count"]),
            "windows": st["windows"],
            "sni_series": st["sni_series"],
        }

    by_preset_raw = stats_doc.get("by_preset") if isinstance(stats_doc.get("by_preset"), dict) else {}
    presets_live: dict[str, dict[str, Any]] = {}
    for meta in cat.list_presets():
        pid = meta["id"]
        pst = by_preset_raw.get(pid) if isinstance(by_preset_raw.get(pid), dict) else {}
        p_act, p_wins, p_users = _sni_enrich_preset_windows(pid, sni_win, sni_run, user_name_map, max_users=5)
        p_conns = int(pst.get("conns") or 0)
        if pid in active_presets or p_act > 0 or p_conns > 0 or p_wins["30d"]["conns"] > 0:
            compact_wins = {
                wk: {
                    "conns": p_wins[wk]["conns"],
                    "bytes_up": p_wins[wk]["bytes_up"],
                    "bytes_down": p_wins[wk]["bytes_down"],
                    "bytes_total": p_wins[wk]["bytes_total"],
                    "users": p_wins[wk]["users"][:4],
                }
                for wk in ("1h", "24h", "7d", "30d")
            }
            presets_live[pid] = {
                "active_conns": p_act,
                "bytes_down": int(pst.get("bytes_down") or 0),
                "bytes_up": int(pst.get("bytes_up") or 0),
                "conns": p_conns,
                "windows": compact_wins,
                "users": p_users,
            }

    for cb in cat.normalize_custom_blocks(sni_cfg.get("custom_blocks")):
        pid = cb["id"]
        pst = by_preset_raw.get(pid) if isinstance(by_preset_raw.get(pid), dict) else {}
        p_act, p_wins, p_users = _sni_enrich_preset_windows(pid, sni_win, sni_run, user_name_map, max_users=5)
        p_conns = int(pst.get("conns") or 0)
        if cb["enabled"] or p_act > 0 or p_conns > 0 or p_wins["30d"]["conns"] > 0:
            compact_wins = {
                wk: {
                    "conns": p_wins[wk]["conns"],
                    "bytes_up": p_wins[wk]["bytes_up"],
                    "bytes_down": p_wins[wk]["bytes_down"],
                    "bytes_total": p_wins[wk]["bytes_total"],
                    "users": p_wins[wk]["users"][:4],
                }
                for wk in ("1h", "24h", "7d", "30d")
            }
            presets_live[pid] = {
                "active_conns": p_act,
                "bytes_down": int(pst.get("bytes_down") or 0),
                "bytes_up": int(pst.get("bytes_up") or 0),
                "conns": p_conns,
                "windows": compact_wins,
                "users": p_users,
            }

    payload: dict[str, Any] = {
        "ts_ms": ts_ms,
        "stats": bus_stats,
        "users_live": users_live,
        "sni_live": {
            "enabled": sni_en,
            "running": sni_run,
            "active_conns": int(stats_doc.get("active_conns") or 0) if sni_run else 0,
            "authorized_clients_count": _sni_authorized_clients_count(auth_doc=auth_doc),
            "conns_total": int(stats_doc.get("conns_total") or 0),
            "conns_denied_acl": int(stats_doc.get("conns_denied_acl") or 0),
            "conns_denied_sni": int(stats_doc.get("conns_denied_sni") or 0),
            "dial_errors": int(stats_doc.get("dial_errors") or 0),
            "bytes_down": int(stats_doc.get("bytes_down") or 0),
            "bytes_up": int(stats_doc.get("bytes_up") or 0),
            "windows": sni_win.get("totals") or _empty_sni_win_map(),
            "presets": presets_live,
            "devices": authorized_devices[:16],
        },
    }

    # Keep pulse compact (~2-4 KB typical, hard-bounded <= 8 KB on large deployments)
    # with a single json.dumps() pass in the common <= 3950 B path, reusing the
    # encoded bytes directly as the pre-built SSE frame (zero duplicate serialization).
    last_json = b""

    def _pbytes() -> int:
        nonlocal last_json
        last_json = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        return len(last_json)

    p_len = _pbytes()
    if p_len > 3950:
        for pdata in payload["sni_live"]["presets"].values():
            pdata["users"] = pdata["users"][:3]
            for wk in ("1h", "24h", "7d", "30d"):
                pdata["windows"][wk]["users"] = pdata["windows"][wk]["users"][:2]
        payload["users_live"] = {
            uid: urec
            for uid, urec in users_live.items()
            if uid == "_admin"
            or urec["active_conns"] > 0
            or urec["last_seen_ms"] > 0
            or urec["devices_count"] > 0
            or urec["windows"]["30d"]["queries"] > 0
            or urec["windows"]["30d"]["sni_conns"] > 0
        }
        payload["sni_live"]["presets"] = {
            pid: pdata
            for pid, pdata in payload["sni_live"]["presets"].items()
            if pdata["active_conns"] > 0 or pdata["conns"] > 0 or pdata["windows"]["30d"]["conns"] > 0
        }
        p_len = _pbytes()
        if p_len > 8192:
            payload["sni_live"]["devices"] = authorized_devices[:8]
            p_len = _pbytes()
            if p_len > 8192:
                for urec in payload["users_live"].values():
                    if isinstance(urec, dict) and urec.get("active_conns", 0) == 0 and urec.get("windows", {}).get("30d", {}).get("sni_conns", 0) == 0:
                        urec.pop("sni_series", None)
                _pbytes()
    frame_bytes = b"event: pulse\ndata: " + last_json + b"\n\n"
    is_active = bool((payload.get("sni_live") or {}).get("active_conns", 0) > 0)
    with _PULSE_CACHE_LOCK:
        # Re-read _sni_files_sig() after build so first-call lazy materialization of
        # authorized_clients.json doesn't cause an immediate false miss on the next caller,
        # while keeping initial qdb seq/clear_generation so mid-build ingests still bust cache.
        post_key = (cache_key[0], cache_key[1], cache_key[2], cache_key[3], _sni_files_sig())
        _PULSE_CACHE.update({
            "at": time.monotonic(),
            "key": post_key,
            "payload": payload,
            "frame": frame_bytes,
            "active": is_active,
        })
    return copy.deepcopy(payload)


def _build_live_pulse_frame(qdb: Any) -> tuple[bytes, bool]:
    """Return pre-encoded SSE pulse frame bytes + active_conns flag (zero deepcopy / zero re-serialize on hit)."""
    _stats_doc, _has_rt, stats_sig = _sni_stats_doc_cached()
    cache_key = (
        id(qdb),
        int(qdb.bus.seq),
        int(getattr(qdb, "clear_generation", 0)),
        stats_sig,
        _sni_files_sig(),
    )
    now_m = time.monotonic()
    with _PULSE_CACHE_LOCK:
        if (
            _PULSE_CACHE["key"] == cache_key
            and isinstance(_PULSE_CACHE.get("frame"), bytes)
            and (now_m - float(_PULSE_CACHE["at"])) < _PULSE_CACHE_TTL
        ):
            return _PULSE_CACHE["frame"], bool(_PULSE_CACHE.get("active", False))
    payload = _build_live_pulse_payload(qdb)
    with _PULSE_CACHE_LOCK:
        if isinstance(_PULSE_CACHE.get("frame"), bytes):
            return _PULSE_CACHE["frame"], bool(_PULSE_CACHE.get("active", False))
    raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return b"event: pulse\ndata: " + raw + b"\n\n", bool((payload.get("sni_live") or {}).get("active_conns", 0) > 0)


def _sni_test_payload(body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
    """Run safe local-only SNI routing/matcher/listener readiness check (zero external SSRF)."""
    cat = _sni_catalog_mod()
    t0 = time.monotonic()
    sni_cfg = _sni_read_json_nosymlink(SNI_CONFIG_FILE)
    enabled = cfg("sni_proxy_enabled", "no") == "yes"
    _el, _rsn, _dp, spoof_v4, spoof_v6 = _sni_eligibility()

    raw_presets = sni_cfg.get("presets")
    active_presets = [p for p in raw_presets if isinstance(p, str) and p in cat.PRESETS] if isinstance(raw_presets, list) else list(cat.DEFAULT_PRESETS)
    custom_blocks = cat.normalize_custom_blocks(sni_cfg.get("custom_blocks"))
    custom_domains = [d for d in (sni_cfg.get("custom_domains") if isinstance(sni_cfg.get("custom_domains"), list) else []) if isinstance(d, str)]
    exclude_domains = [d for d in (sni_cfg.get("exclude_domains") if isinstance(sni_cfg.get("exclude_domains"), list) else []) if isinstance(d, str)]
    default_excludes_enabled = bool(sni_cfg.get("default_excludes_enabled", True))
    ext_lists = sni_cfg.get("external_lists") if isinstance(sni_cfg.get("external_lists"), list) else []
    lists_cache_dir = _sni_lists_cache_dir(sni_cfg)
    matcher_cfg = {
        "presets": active_presets,
        "custom_blocks": custom_blocks,
        "custom_domains": custom_domains,
        "exclude_domains": exclude_domains,
        "default_excludes_enabled": default_excludes_enabled,
        "external_lists": ext_lists,
        "external_lists_cache_dir": str(lists_cache_dir),
    }
    matcher = cat.DomainMatcher.from_config(matcher_cfg)

    req_dom = body.get("domain")
    if req_dom is not None and str(req_dom).strip():
        if not isinstance(req_dom, str):
            return 400, {"ok": False, "error": "domain must be a string"}
        norm = cat.normalize_domain_rule(req_dom)
        if not norm or norm.startswith("full:"):
            return 400, {"ok": False, "error": f"invalid test domain: {req_dom!r}"}
        domain = norm
    else:
        if "gemini" in active_presets and matcher.match("gemini.google.com")[0]:
            domain = "gemini.google.com"
        else:
            compiled = cat.compile_from_config_dict(matcher_cfg)
            if compiled:
                _, domain = cat.split_rule(compiled[0])
            else:
                domain = "gemini.google.com"

    matched, preset_id = matcher.match(domain)

    # Check local SNI runtime file and (if running) local listener reachability without touching external IPs
    has_runtime_stats = SNI_STATS_FILE.is_file() and not SNI_STATS_FILE.is_symlink() and not SNI_STATS_FILE.parent.is_symlink()
    rt_stats_doc = _sni_read_json_nosymlink(SNI_STATS_FILE) if has_runtime_stats else {}
    sni_running = bool(enabled and has_runtime_stats and _sni_stats_is_fresh(rt_stats_doc))
    in_domains_list = False
    if SNI_DOMAINS_FILE.is_file() and not SNI_DOMAINS_FILE.is_symlink() and not SNI_DOMAINS_FILE.parent.is_symlink():
        try:
            list_matcher = cat.DomainMatcher.from_domain_list_file(
                SNI_DOMAINS_FILE,
                exclude_domains=exclude_domains,
                presets=active_presets,
                custom_blocks=custom_blocks,
                default_excludes_enabled=default_excludes_enabled,
            )
            in_domains_list = list_matcher.match(domain)[0]
        except Exception:
            in_domains_list = False

    probe_target: tuple[str, int] | None = None
    probe_addr = os.getenv("GODNS_SNI_TEST_LISTEN_ADDR", "").strip()
    if probe_addr:
        probe_target = _sni_parse_socks5_addr(probe_addr)
    elif sni_running and spoof_v4:
        try:
            ip4_o = ipaddress.IPv4Address(spoof_v4)
            if not any(ip4_o in net for net in _IPV4_DOC_NETS):
                probe_target = (spoof_v4, 443)
        except ValueError:
            probe_target = None

    if probe_target is not None:
        psock = None
        try:
            ph, pp = probe_target
            psock = socket.socket(socket.AF_INET6 if ":" in ph else socket.AF_INET, socket.SOCK_STREAM)
            psock.settimeout(0.25)
            psock.connect((ph, pp))
            sni_running = True
        except OSError:
            sni_running = False
        finally:
            if psock is not None:
                try:
                    psock.close()
                except OSError:
                    pass

    exit_mode = str(sni_cfg.get("exit_mode") or "direct").strip().lower()
    if exit_mode not in ("direct", "warp", "socks5"):
        exit_mode = "direct"
    allowed_wp_ids = set(cat.PRESETS) | {b["id"] for b in custom_blocks}
    warp_presets_set = {
        p for p in (sni_cfg.get("warp_presets") if isinstance(sni_cfg.get("warp_presets"), list) else [])
        if isinstance(p, str) and p in allowed_wp_ids
    }
    warp_domains_list = [
        d for d in (sni_cfg.get("warp_domains") if isinstance(sni_cfg.get("warp_domains"), list) else [])
        if isinstance(d, str) and cat.normalize_domain_rule(d)
    ]
    exit_used = exit_mode
    if exit_mode == "direct" and matched:
        warp_dom_matcher = cat.DomainMatcher(custom_domains=warp_domains_list, default_excludes_enabled=False)
        if (preset_id and preset_id in warp_presets_set) or (warp_dom_matcher.rule_count > 0 and warp_dom_matcher.match(domain)[0]):
            exit_used = "warp"
    warp_addr = _warp_configured_addr(sni_cfg)
    warp_detected = _warp_socks5_detected(warp_addr)
    latency_ms = round((time.monotonic() - t0) * 1000.0, 2)

    return 200, {
        "ok": True,
        "data": {
            "ok": True,
            "domain": domain,
            "preset": preset_id,
            "matched": matched,
            "in_domains_list": in_domains_list,
            "sni_running": sni_running,
            "spoof_ipv4": spoof_v4,
            "spoof_ipv6": spoof_v6,
            "exit_mode": exit_mode,
            "exit_used": exit_used,
            "warp_detected": warp_detected,
            "latency_ms": latency_ms,
        },
    }


_GEMINI_GEO_HOST = "gemini.google.com"
_GEMINI_GEO_PORT = 443
_GEMINI_GEO_PATH = "/app"
_GEMINI_GEO_CACHE_TTL_S = 60.0
_GEMINI_GEO_CACHE_LOCK = threading.Lock()
_GEMINI_GEO_CACHE: dict[str, Any] = {"at": 0.0, "direct": None, "warp": None, "checked_at": 0}
_GEMINI_GEO_LOC_TOKENS = (
    "unsupported_country",
    "p=gemini_",
    "/faq",
    "country_not_supported",
    "unsupported_region",
)
_GEMINI_GEO_BODY_TOKENS = (
    "isn't currently supported in your country",
    "isn&#39;t currently supported in your country",
    "not supported in your country",
    "unsupported_country",
    "не поддерживается в вашей стране",
)


def _classify_gemini_http_probe(status: int, location: str, body_text: str) -> tuple[bool, bool]:
    """Classify a gemini.google.com /app HTTP response -> (ok, region_restricted)."""
    loc_l = (location or "").lower()
    body_l = (body_text or "").lower()
    region_restricted = bool(
        (status in (301, 302, 303, 307, 308) and any(tok in loc_l for tok in _GEMINI_GEO_LOC_TOKENS))
        or any(tok in body_l for tok in _GEMINI_GEO_BODY_TOKENS)
    )
    ok = bool((200 <= status < 400) and not region_restricted)
    return ok, region_restricted


def _read_gemini_http_response(tls_sock: ssl.SSLSocket, max_bytes: int = 32768) -> tuple[int, str, str]:
    """Send hardcoded GET /app HTTP/1.1 to gemini.google.com and parse status, Location, and body."""
    req_bytes = (
        f"GET {_GEMINI_GEO_PATH} HTTP/1.1\r\n"
        f"Host: {_GEMINI_GEO_HOST}\r\n"
        "User-Agent: Mozilla/5.0\r\n"
        "Accept-Language: en-US,en;q=0.9\r\n"
        "Connection: close\r\n\r\n"
    ).encode("ascii")
    tls_sock.sendall(req_bytes)
    chunks: list[bytes] = []
    total = 0
    while total < max_bytes:
        try:
            chunk = tls_sock.recv(min(8192, max_bytes - total))
        except socket.timeout:
            break
        if not chunk:
            break
        chunks.append(chunk)
        total += len(chunk)
        # Early stop once headers arrive for 3xx redirects without needing full body
        if total >= 256 and b"\r\n\r\n" in b"".join(chunks[:2]):
            head_preview = b"".join(chunks).split(b"\r\n\r\n", 1)[0]
            first_ln = head_preview.split(b"\r\n", 1)[0].decode("latin-1", "replace")
            parts = first_ln.split()
            if len(parts) >= 2 and parts[1].isdigit() and 300 <= int(parts[1]) < 400:
                break
    raw = b"".join(chunks)
    if not raw:
        return 0, "", ""
    sep = b"\r\n\r\n" if b"\r\n\r\n" in raw else (b"\n\n" if b"\n\n" in raw else None)
    if sep is not None:
        head_b, body_b = raw.split(sep, 1)
    else:
        head_b, body_b = raw, b""
    head_lines = head_b.decode("latin-1", "replace").splitlines()
    status = 0
    if head_lines:
        parts = head_lines[0].split()
        if len(parts) >= 2 and parts[1].isdigit():
            status = int(parts[1])
    location = ""
    for ln in head_lines[1:]:
        if ":" not in ln:
            continue
        k, v = ln.split(":", 1)
        if k.strip().lower() == "location":
            location = v.strip()[:512]
            break
    body_text = body_b.decode("utf-8", "replace")
    return status, location, body_text


def _recv_exact_bytes(sock: socket.socket, n: int) -> bytes:
    buf = bytearray()
    while len(buf) < n:
        part = sock.recv(n - len(buf))
        if not part:
            raise OSError("unexpected EOF from SOCKS5 proxy")
        buf.extend(part)
    return bytes(buf)


def _probe_gemini_direct(cat: Any, spoof_v4: str) -> dict[str, Any]:
    """Zero-SSRF direct HTTPS probe strictly targeting hardcoded gemini.google.com:443/app."""
    t0 = time.monotonic()
    raw_sock: socket.socket | None = None
    tls_sock: ssl.SSLSocket | None = None
    try:
        try:
            infos = socket.getaddrinfo(_GEMINI_GEO_HOST, _GEMINI_GEO_PORT, socket.AF_INET, socket.SOCK_STREAM)
        except OSError:
            infos = []
        if not infos:
            infos = socket.getaddrinfo(_GEMINI_GEO_HOST, _GEMINI_GEO_PORT, socket.AF_UNSPEC, socket.SOCK_STREAM)
        chosen: tuple[int, tuple[Any, ...], str] | None = None
        for fam, _stype, _proto, _canon, sockaddr in infos:
            ip_s = str(sockaddr[0])
            if cat._is_public_global_ip(ip_s):
                chosen = (fam, sockaddr, ip_s)
                break
        if chosen is None:
            return {
                "reachable": False,
                "ok": False,
                "region_restricted": False,
                "status": 0,
                "location": "",
                "latency_ms": round((time.monotonic() - t0) * 1000.0, 1),
                "error": "non-global-resolved-ip",
            }
        fam, sockaddr, _ip_s = chosen
        own_ips = _server_own_ips_set()
        use_src = bool(spoof_v4 and fam == socket.AF_INET and spoof_v4 in own_ips)
        raw_sock = socket.socket(fam, socket.SOCK_STREAM)
        raw_sock.settimeout(4.0)
        if use_src:
            try:
                raw_sock.bind((spoof_v4, 0))
            except OSError:
                try:
                    raw_sock.close()
                except OSError:
                    pass
                raw_sock = socket.socket(fam, socket.SOCK_STREAM)
                raw_sock.settimeout(4.0)
        raw_sock.connect(sockaddr)
        tls_ctx = ssl.create_default_context()
        tls_sock = tls_ctx.wrap_socket(raw_sock, server_hostname=_GEMINI_GEO_HOST)
        tls_sock.settimeout(4.0)
        status, location, body_text = _read_gemini_http_response(tls_sock, max_bytes=32768)
        ok, region_restricted = _classify_gemini_http_probe(status, location, body_text)
        return {
            "reachable": bool(status > 0),
            "ok": ok,
            "region_restricted": region_restricted,
            "status": status,
            "location": location,
            "latency_ms": round((time.monotonic() - t0) * 1000.0, 1),
            "error": "" if status > 0 else "empty-http-response",
        }
    except (OSError, ssl.SSLError, ValueError) as exc:
        return {
            "reachable": False,
            "ok": False,
            "region_restricted": False,
            "status": 0,
            "location": "",
            "latency_ms": round((time.monotonic() - t0) * 1000.0, 1),
            "error": str(exc)[:180],
        }
    finally:
        for sk in (tls_sock, raw_sock):
            if sk is not None:
                try:
                    sk.close()
                except OSError:
                    pass


def _probe_gemini_via_warp(warp_addr: str) -> dict[str, Any]:
    """Zero-SSRF HTTPS probe strictly targeting gemini.google.com:443/app through local WARP SOCKS5."""
    t0 = time.monotonic()
    parsed = _sni_parse_socks5_addr(warp_addr) or ("127.0.0.1", 40000)
    wh, wp = parsed
    raw_sock: socket.socket | None = None
    tls_sock: ssl.SSLSocket | None = None
    try:
        fam = socket.AF_INET6 if ":" in wh else socket.AF_INET
        raw_sock = socket.socket(fam, socket.SOCK_STREAM)
        raw_sock.settimeout(4.5)
        raw_sock.connect((wh, wp))
        raw_sock.sendall(b"\x05\x01\x00")
        greeting = _recv_exact_bytes(raw_sock, 2)
        if greeting[0] != 5 or greeting[1] != 0:
            raise OSError(f"SOCKS5 auth rejected ({greeting!r})")
        host_b = _GEMINI_GEO_HOST.encode("ascii")
        req = b"\x05\x01\x00\x03" + bytes([len(host_b)]) + host_b + struct.pack("!H", _GEMINI_GEO_PORT)
        raw_sock.sendall(req)
        rep = _recv_exact_bytes(raw_sock, 4)
        if rep[0] != 5 or rep[1] != 0:
            raise OSError(f"SOCKS5 connect failed (rep={rep[1]})")
        atyp = rep[3]
        if atyp == 1:
            _recv_exact_bytes(raw_sock, 6)
        elif atyp == 4:
            _recv_exact_bytes(raw_sock, 18)
        elif atyp == 3:
            dlen = _recv_exact_bytes(raw_sock, 1)[0]
            _recv_exact_bytes(raw_sock, dlen + 2)
        else:
            raise OSError(f"SOCKS5 unknown atyp={atyp}")
        tls_ctx = ssl.create_default_context()
        tls_sock = tls_ctx.wrap_socket(raw_sock, server_hostname=_GEMINI_GEO_HOST)
        tls_sock.settimeout(4.5)
        status, location, body_text = _read_gemini_http_response(tls_sock, max_bytes=32768)
        ok, region_restricted = _classify_gemini_http_probe(status, location, body_text)
        return {
            "reachable": bool(status > 0),
            "ok": ok,
            "region_restricted": region_restricted,
            "status": status,
            "location": location,
            "latency_ms": round((time.monotonic() - t0) * 1000.0, 1),
            "error": "" if status > 0 else "empty-http-response",
        }
    except (OSError, ssl.SSLError, ValueError) as exc:
        return {
            "reachable": False,
            "ok": False,
            "region_restricted": False,
            "status": 0,
            "location": "",
            "latency_ms": round((time.monotonic() - t0) * 1000.0, 1),
            "error": str(exc)[:180],
        }
    finally:
        for sk in (tls_sock, raw_sock):
            if sk is not None:
                try:
                    sk.close()
                except OSError:
                    pass


def _normalize_gemini_geo_mock_entry(raw: Any) -> dict[str, Any] | None:
    if raw is None or not isinstance(raw, dict):
        return None
    status = int(raw.get("status") or 0)
    location = str(raw.get("location") or "")[:512]
    body_text = str(raw.get("body") or raw.get("body_text") or "")
    cls_ok, cls_rr = _classify_gemini_http_probe(status, location, body_text)
    if "region_restricted" in raw:
        region_restricted = bool(raw.get("region_restricted"))
    else:
        region_restricted = cls_rr
    if "ok" in raw:
        ok = bool(raw.get("ok"))
    else:
        ok = bool((200 <= status < 400) and not region_restricted)
    reachable = bool(raw.get("reachable", status > 0 or ok or region_restricted))
    return {
        "reachable": reachable,
        "ok": ok,
        "region_restricted": region_restricted,
        "status": status,
        "location": location,
        "latency_ms": float(raw.get("latency_ms") or 0.0),
        "error": str(raw.get("error") or ""),
    }


def _sni_gemini_geo_payload(body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
    """Zero-SSRF Gemini Geo-IP Readiness check strictly targeting gemini.google.com:443/app."""
    cat = _sni_catalog_mod()
    sni_cfg = _sni_read_json_nosymlink(SNI_CONFIG_FILE)
    _el, _rsn, _dp, spoof_v4, _spoof_v6 = _sni_eligibility()
    custom_blocks = cat.normalize_custom_blocks(sni_cfg.get("custom_blocks"))
    exit_mode = str(sni_cfg.get("exit_mode") or "direct").strip().lower()
    if exit_mode not in ("direct", "warp", "socks5"):
        exit_mode = "direct"
    allowed_wp_ids = set(cat.PRESETS) | {b["id"] for b in custom_blocks}
    warp_presets = [
        p for p in (sni_cfg.get("warp_presets") if isinstance(sni_cfg.get("warp_presets"), list) else [])
        if isinstance(p, str) and p in allowed_wp_ids
    ]
    gemini_on_warp = bool(exit_mode == "warp" or (exit_mode == "direct" and "gemini" in warp_presets))
    eff_exit = "warp" if gemini_on_warp else exit_mode
    warp_addr = _warp_configured_addr(sni_cfg)
    force = bool(isinstance(body, dict) and body.get("force") is True)

    mock_raw = os.getenv("GODNS_GEMINI_GEO_MOCK", "").strip()
    if mock_raw:
        try:
            mock_doc = json.loads(mock_raw)
        except Exception:
            mock_doc = {}
        if not isinstance(mock_doc, dict):
            mock_doc = {}
        direct_res = _normalize_gemini_geo_mock_entry(mock_doc.get("direct")) or {
            "reachable": False, "ok": False, "region_restricted": False,
            "status": 0, "location": "", "latency_ms": 0.0, "error": "mock-missing-direct",
        }
        warp_res = _normalize_gemini_geo_mock_entry(mock_doc.get("warp")) if "warp" in mock_doc else None
        warp_avail = bool(mock_doc.get("warp_available", warp_res is not None or _warp_socks5_detected(warp_addr)))
        return 200, {
            "ok": True,
            "data": {
                "effective_exit": eff_exit,
                "gemini_on_warp": gemini_on_warp,
                "warp_available": warp_avail,
                "direct": direct_res,
                "warp": warp_res,
                "checked_at": int(time.time()),
            },
        }

    warp_avail = _warp_socks5_detected(warp_addr)
    now_m = time.monotonic()
    if not force:
        with _GEMINI_GEO_CACHE_LOCK:
            if (
                _GEMINI_GEO_CACHE.get("direct") is not None
                and (now_m - float(_GEMINI_GEO_CACHE.get("at") or 0.0)) < _GEMINI_GEO_CACHE_TTL_S
            ):
                cached_direct = dict(_GEMINI_GEO_CACHE["direct"])
                cached_warp = dict(_GEMINI_GEO_CACHE["warp"]) if isinstance(_GEMINI_GEO_CACHE.get("warp"), dict) else None
                cached_at = int(_GEMINI_GEO_CACHE.get("checked_at") or int(time.time()))
                return 200, {
                    "ok": True,
                    "data": {
                        "effective_exit": eff_exit,
                        "gemini_on_warp": gemini_on_warp,
                        "warp_available": warp_avail,
                        "direct": cached_direct,
                        "warp": cached_warp,
                        "checked_at": cached_at,
                    },
                }

    direct_res = _probe_gemini_direct(cat, spoof_v4)
    warp_res = _probe_gemini_via_warp(warp_addr) if warp_avail else None
    checked_at = int(time.time())
    with _GEMINI_GEO_CACHE_LOCK:
        _GEMINI_GEO_CACHE["at"] = time.monotonic()
        _GEMINI_GEO_CACHE["direct"] = dict(direct_res)
        _GEMINI_GEO_CACHE["warp"] = dict(warp_res) if isinstance(warp_res, dict) else None
        _GEMINI_GEO_CACHE["checked_at"] = checked_at

    return 200, {
        "ok": True,
        "data": {
            "effective_exit": eff_exit,
            "gemini_on_warp": gemini_on_warp,
            "warp_available": warp_avail,
            "direct": direct_res,
            "warp": warp_res,
            "checked_at": checked_at,
        },
    }


def _filters_status_direct() -> tuple[dict[str, Any], str] | None:
    """Fast direct Python read of sources.json, meta.json, and custom.rules (zero bridge forks)."""
    sources_path = FILTERS_ETC / "sources.json"
    if not sources_path.is_file():
        return None
    try:
        sdoc = json.loads(sources_path.read_text(encoding="utf-8"))
        if not isinstance(sdoc, dict) or not isinstance(sdoc.get("sources"), list):
            return None
    except Exception:
        return None
    lists_dir = FILTERS_ETC / "lists"
    sources_out = []
    for src in sdoc["sources"]:
        if not isinstance(src, dict):
            continue
        item = dict(src)
        sid = str(item.get("id") or "")
        item["cached"] = bool(sid and (lists_dir / f"{sid}.raw").is_file())
        sources_out.append(item)

    custom_path = FILTERS_ETC / "custom.rules"
    custom_rules = ""
    custom_lines = 0
    if custom_path.is_file():
        try:
            custom_rules = custom_path.read_text(encoding="utf-8", errors="replace")[:5 * 1024 * 1024]
            for ln in custom_rules.splitlines():
                st = ln.strip()
                if st and not st.startswith(("#", "!")):
                    custom_lines += 1
        except OSError:
            custom_rules = ""

    compiled: dict[str, Any] = {
        "sha256": cfg("filters_sha256", ""),
        "updated_at": "",
        "allow_suffix": 0,
        "allow_exact": 0,
        "block_suffix": 0,
        "block_exact": 0,
        "total_allow": 0,
        "total_block": 0,
        "total_effective": 0,
    }
    meta_path = FILTERS_VAR / "meta.json"
    if meta_path.is_file():
        try:
            m = json.loads(meta_path.read_text(encoding="utf-8", errors="replace"))
            if isinstance(m, dict):
                for k in tuple(compiled.keys()):
                    if k in m:
                        compiled[k] = m[k]
        except Exception:
            pass

    t_unit = Path("/etc/systemd/system/godns-filters-update.timer")
    t_inst = t_unit.is_file()
    t_act = _unit_active_cached("godns-filters-update.timer") if t_inst else False

    doc = {
        "enabled": cfg("filters_enabled", "no") == "yes",
        "action": cfg("filters_action", "nxdomain") or "nxdomain",
        "schedule": cfg("filters_schedule", "off") or "off",
        "timer_installed": t_inst,
        "timer_active": t_act,
        "sources": sources_out,
        "custom": {"lines_count": custom_lines, "rules_count": custom_lines},
        "compiled": compiled,
    }
    return doc, custom_rules


def filters_payload() -> dict[str, Any]:
    direct = _filters_status_direct()
    if direct is not None:
        doc, custom_rules = direct
    else:
        code, out = bridge_data("filters_status", timeout=30)
        doc = {}
        if code == 0 and out.strip():
            try:
                parsed = json.loads(out)
                if isinstance(parsed, dict):
                    doc = parsed
            except Exception:
                doc = {}
        custom_path = FILTERS_ETC / "custom.rules"
        if custom_path.is_file():
            try:
                custom_rules = custom_path.read_text(encoding="utf-8", errors="replace")[:5 * 1024 * 1024]
            except OSError:
                custom_rules = ""
        else:
            _c_rc, custom_rules = bridge_data("filters_custom_get", timeout=15)
    compiled = doc.get("compiled") if isinstance(doc.get("compiled"), dict) else {}
    gstats = _norm_user_stats(user_stats_map().get("_global"))
    return {
        "enabled": bool(doc.get("enabled", cfg("filters_enabled", "no") == "yes")),
        "action": str(doc.get("action") or cfg("filters_action", "nxdomain") or "nxdomain"),
        "schedule": str(doc.get("schedule") or cfg("filters_schedule", "off") or "off"),
        "timer_installed": bool(doc.get("timer_installed", False)),
        "timer_active": bool(doc.get("timer_active", False)),
        "sources": doc.get("sources") if isinstance(doc.get("sources"), list) else [],
        "meta": {
            "total_effective": int(compiled.get("total_effective") or 0),
            "block_suffix": int(compiled.get("block_suffix") or 0),
            "block_exact": int(compiled.get("block_exact") or 0),
            "allow_suffix": int(compiled.get("allow_suffix") or 0),
            "allow_exact": int(compiled.get("allow_exact") or 0),
            "total_block": int(compiled.get("total_block") or 0),
            "total_allow": int(compiled.get("total_allow") or 0),
            "updated_at": str(compiled.get("updated_at") or ""),
        },
        "compiled": compiled,
        "custom": doc.get("custom") if isinstance(doc.get("custom"), dict) else {"lines_count": 0, "rules_count": 0},
        "custom_rules": custom_rules or "",
        "stats": {
            "blocked_1h": int(gstats.get("blocked_1h") or 0),
            "blocked_24h": int(gstats.get("blocked_24h") or 0),
            "blocked_7d": int(gstats.get("blocked_7d") or 0),
            "blocked_total": int(gstats.get("blocked_total") or 0),
        },
    }


def network_payload() -> dict[str, Any]:
    dom = cfg("domain").strip()
    cert, _key = cert_paths()
    meta = cert_meta(cert)
    sans = [s.strip() for s in (meta.get("san") or "").split(",") if s.strip()]
    is_wc = bool(dom and any(s.lower() == f"*.{dom.lower()}" for s in sans))
    rl_raw = cfg("ratelimit_qps", "200").strip()
    rl_qps = int(rl_raw) if rl_raw.isdigit() else 200
    raw_wb_cfg = cfg("webui_bind_ip", "").strip().strip("[]")
    wb_mode = "all" if raw_wb_cfg.lower() in {"all", "*", "0.0.0.0", "::"} else _norm_bind_ip(raw_wb_cfg)
    raw_b = cfg("bind_ip", "")
    cmode = cfg("cert_mode", "domain" if dom else "").strip().lower()
    chost = cfg("cert_host", "").strip()
    imap = ip_map_cached(ttl=10.0)
    return {
        "bind_ip": _norm_bind_ip4(raw_b),
        "bind_ip6": _norm_bind_ip6(cfg("bind_ip6", ""), raw_b),
        "webui_bind_ip": wb_mode,
        "webui_port": str(cfg("webui_port", "") or ""),
        "public_enabled": public_panel_enabled(),
        "effective_webui_bind_ip": effective_webui_bind_ip(),
        "doh_port": cfg("doh_port", "443"),
        "dot_port": cfg("dot_port", "853"),
        "dot_enabled": cfg("dot_enabled", "no") == "yes",
        "doh_path": cfg("doh_path"),
        "doh_url": doh_url(),
        "ratelimit_qps": rl_qps,
        "cert_mode": cmode,
        "cert_host": chost,
        "ip_cert": _ip_cert_info(),
        "multi_ip_hint": compute_multi_ip_hint(imap),
        "ip_map": imap,
        "cert": {
            "domain": dom,
            "cert_path": cert,
            "days": cert_days_left(cert) if dom else None,
            "until": expiry_dates()["cert"] if dom else "",
            "san": sans,
            "issuer": meta.get("issuer", ""),
            "renew_hook": renew_hook_state(),
            "is_wildcard": is_wc,
        },
    }


def _validate_https_filter_url(raw: str) -> str:
    url = (raw or "").strip()
    if not url or len(url) > 1024 or any(ord(c) <= 0x20 or ord(c) == 0x7F for c in url):
        raise BadRequest(wt_fb("web_filters_bad_url"))
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme.lower() != "https" or not parsed.hostname or parsed.username or parsed.password:
        raise BadRequest(wt_fb("web_filters_bad_url"))
    return url


def _network_atomic_save(body: dict[str, Any]) -> tuple[int, dict[str, Any], bool]:
    """Validate and atomically apply a partial or full network patch via one single bridge('apply')."""
    cur_bip_raw = cfg("bind_ip", "")
    cur_bip = _norm_bind_ip4(cur_bip_raw)
    cur_bip6 = _norm_bind_ip6(cfg("bind_ip6", ""), cur_bip_raw)
    cur_wb = cfg("webui_bind_ip", "").strip().strip("[]")
    cur_doh = cfg("doh_port", "443").strip() or "443"
    cur_dot = cfg("dot_port", "853").strip() or "853"
    cur_dot_en = cfg("dot_enabled", "no") == "yes"

    next_bip = cur_bip
    next_bip6 = cur_bip6
    next_wb = cur_wb
    next_doh = cur_doh
    next_dot = cur_dot
    next_dot_en = cur_dot_en

    updates: dict[str, str] = {}
    ips_to_validate: list[str] = []
    legacy_v6_from_bip = ""

    if "bind_ip" in body and body["bind_ip"] is not None:
        raw_bip = str(body["bind_ip"]).strip().strip("[]")
        if raw_bip.lower() in {"", "all", "*", "0.0.0.0"}:
            next_bip = ""
        elif raw_bip.lower() in {"none", "off"}:
            next_bip = "none"
        else:
            try:
                next_bip = str(ipaddress.IPv4Address(raw_bip))
                ips_to_validate.append(next_bip)
            except ValueError:
                try:
                    v6_leg = str(ipaddress.IPv6Address(raw_bip))
                    if "bind_ip6" not in body or body["bind_ip6"] is None or str(body["bind_ip6"]).strip() == "":
                        next_bip = "none"
                        legacy_v6_from_bip = v6_leg
                    else:
                        return 400, {"ok": False, "error": wt_fb("web_bind_bad_ip", raw_bip)}, False
                except ValueError:
                    return 400, {"ok": False, "error": wt_fb("web_bind_bad_ip", raw_bip)}, False
        updates["bind_ip"] = next_bip

    if legacy_v6_from_bip:
        next_bip6 = legacy_v6_from_bip
        ips_to_validate.append(next_bip6)
        updates["bind_ip6"] = next_bip6
    elif "bind_ip6" in body and body["bind_ip6"] is not None:
        raw_bip6 = str(body["bind_ip6"]).strip().strip("[]")
        if raw_bip6 == "":
            next_bip6 = ""
        elif raw_bip6.lower() in {"none", "off"}:
            next_bip6 = "none"
        elif raw_bip6.lower() in {"all", "*", "::"}:
            next_bip6 = "all"
        else:
            try:
                next_bip6 = str(ipaddress.IPv6Address(raw_bip6))
                ips_to_validate.append(next_bip6)
            except ValueError:
                return 400, {"ok": False, "error": wt_fb("web_bind_bad_ip", raw_bip6)}, False
        updates["bind_ip6"] = next_bip6

    if next_bip == "none" and next_bip6 in {"", "none"}:
        return 400, {"ok": False, "error": wt("web_bind_both_none")}, False

    if "webui_bind_ip" in body and body["webui_bind_ip"] is not None:
        raw_wb = str(body["webui_bind_ip"]).strip().strip("[]")
        if raw_wb == "":
            next_wb = ""
        elif raw_wb.lower() in {"all", "*", "0.0.0.0", "::"}:
            next_wb = "all"
        else:
            try:
                next_wb = str(ipaddress.ip_address(raw_wb))
                ips_to_validate.append(next_wb)
            except ValueError:
                return 400, {"ok": False, "error": wt_fb("web_bind_bad_ip", raw_wb)}, False
        updates["webui_bind_ip"] = next_wb

    if "doh_port" in body and body["doh_port"] is not None:
        raw_doh_val = body["doh_port"]
        if isinstance(raw_doh_val, bool):
            return 400, {"ok": False, "error": wt("web_port_range", "DoH")}, False
        doh_s = str(raw_doh_val).strip()
        if not doh_s.isdigit() or not (1 <= int(doh_s) <= 65535):
            return 400, {"ok": False, "error": wt("web_port_range", "DoH")}, False
        next_doh = doh_s
        updates["doh_port"] = next_doh

    if "dot_port" in body and body["dot_port"] is not None:
        raw_dot_val = body["dot_port"]
        if isinstance(raw_dot_val, bool):
            return 400, {"ok": False, "error": wt("web_port_range", "DoT")}, False
        dot_s = str(raw_dot_val).strip()
        if not dot_s.isdigit() or not (1 <= int(dot_s) <= 65535):
            return 400, {"ok": False, "error": wt("web_port_range", "DoT")}, False
        next_dot = dot_s
        updates["dot_port"] = next_dot

    if "dot_enabled" in body and body["dot_enabled"] is not None:
        parsed_dot = parse_flag(body["dot_enabled"])
        if parsed_dot is None:
            return 400, {"ok": False, "error": wt("web_flag_bad")}, False
        if cur_dot_en and not parsed_dot and not confirm_ok("dot_off", body.get("confirm_dot_off")):
            return 400, {"ok": False, "error": wt("web_need_confirm", confirm_word("dot_off"))}, False
        next_dot_en = parsed_dot
        updates["dot_enabled"] = "yes" if next_dot_en else "no"

    if next_dot_en and next_doh == next_dot:
        return 400, {"ok": False, "error": wt_fb("web_bind_ports_equal")}, False

    if "ratelimit_qps" in body and body["ratelimit_qps"] is not None:
        raw_qps = body["ratelimit_qps"]
        if isinstance(raw_qps, bool):
            return 400, {"ok": False, "error": wt_fb("web_ratelimit_range")}, False
        try:
            qps = int(str(raw_qps).strip()) if isinstance(raw_qps, str) else int(raw_qps)
        except (TypeError, ValueError):
            return 400, {"ok": False, "error": wt_fb("web_ratelimit_range")}, False
        if not (0 <= qps <= 100000):
            return 400, {"ok": False, "error": wt_fb("web_ratelimit_range")}, False
        updates["ratelimit_qps"] = str(qps)

    if ips_to_validate:
        _validate_host_bind_ips(ips_to_validate)

    if not updates:
        return 200, {"ok": True, "data": {**network_payload(), "output": ""}}, False

    cur_cfg_doc = load_config()
    prev_snapshot = {k: cur_cfg_doc.get(k, "") for k in updates}
    _config_set_many(updates)

    code, text = bridge("apply", timeout=120)
    if code != 0:
        try:
            _config_set_many(prev_snapshot)
        except Exception:
            pass
        invalidate_all_runtime_caches()
        return 502, {
            "ok": False,
            "error": text.strip() or wt("web_action_rc", code),
            "data": {"output": text},
        }, False

    invalidate_all_runtime_caches()
    wb_changed = ("webui_bind_ip" in updates and updates["webui_bind_ip"] != cur_wb)
    return 200, {"ok": True, "data": {**network_payload(), "output": text}}, wb_changed


def _validate_host_bind_ips(ips_to_check: list[str]) -> None:
    concrete = [ip for ip in ips_to_check if ip]
    if not concrete:
        return
    imap = ip_map_cached(force=True)
    host_entries = imap.get("ips") or []
    if not host_entries and "GODNS_IPMAP_ADDR_OUT" not in os.environ:
        return
    known: set[Any] = set()
    for item in host_entries:
        if isinstance(item, dict) and item.get("ip"):
            try:
                known.add(ipaddress.ip_address(str(item["ip"])))
            except ValueError:
                continue
    for cand in concrete:
        if ipaddress.ip_address(cand) not in known:
            raise BadRequest(wt_fb("web_bind_not_host_ip", cand))


# ── Замер задержек: результат последнего прогона держим в памяти и кэшируем на диск ──
_MEASURE_LOCK = threading.Lock()
_MEASURE: dict[str, Any] = {}
_MEASURE_AT: int = 0
_MEASURE_LOADED: bool = False
_LIVE_UPSTREAMS_ROWS: list[dict[str, Any]] = []


def _measure_cache_path() -> Path:
    env_p = os.getenv("GODNS_MEASURE_CACHE_FILE", "").strip()
    return Path(env_p) if env_p else MEASURE_CACHE_FILE


def _measure_load_cached_locked() -> None:
    global _MEASURE_AT, _MEASURE_LOADED
    if _MEASURE_LOADED:
        return
    _MEASURE_LOADED = True
    doc = _sni_read_json_nosymlink(_measure_cache_path())
    raw_res = doc.get("results") if isinstance(doc.get("results"), dict) else (doc.get("measure") if isinstance(doc.get("measure"), dict) else None)
    if isinstance(raw_res, dict) and raw_res:
        _MEASURE.clear()
        _MEASURE.update(raw_res)
        try:
            _MEASURE_AT = int(doc.get("measured_at") or 0)
        except (TypeError, ValueError):
            _MEASURE_AT = 0


def _measure_save_disk(results: dict[str, Any], measured_at: int) -> None:
    try:
        _sni_atomic_write_json(
            _measure_cache_path(),
            {"version": 1, "measured_at": int(measured_at), "results": results},
            mode=0o640,
        )
    except OSError:
        pass


def _parse_upstream_report_rows(raw_text: str) -> list[dict[str, Any]]:
    """Parse `dnsdist_upstream_report` or raw `showServers()` text into structured rows."""
    clean = strip_ansi(raw_text or "")
    rows: list[dict[str, Any]] = []
    raw_idx: dict[str, int] | None = None

    def _parse_lat(tok: str) -> float | None:
        s = (tok or "").strip()
        if not s or s in ("-", "N/A", "n/a", "—"):
            return None
        try:
            v = float(s)
            return round(v, 2) if math.isfinite(v) and v >= 0.0 else None
        except ValueError:
            return None

    for raw_line in clean.splitlines():
        line = raw_line.strip()
        if not line or set(line) <= set("-─═= "):
            continue
        parts = line.split()
        if not parts:
            continue
        # Detect raw `showServers()` header
        if parts[0] == "#" and ("Name" in parts or "Address" in parts):
            raw_idx = {
                "name": parts.index("Name") if "Name" in parts else 1,
                "addr": parts.index("Address") if "Address" in parts else 2,
                "state": parts.index("State") if "State" in parts else 3,
                "queries": parts.index("Queries") if "Queries" in parts else 8,
                "lat": parts.index("Lat") if "Lat" in parts else 11,
                "tcp": parts.index("TCP") if "TCP" in parts else 12,
            }
            continue
        if parts[0].lower() == "all":
            continue
        # Raw `showServers()` data row: starts with integer server index
        if raw_idx is not None and parts[0].isdigit() and len(parts) > raw_idx["queries"]:
            st_s = parts[raw_idx["state"]].upper()
            try:
                q_n = int(parts[raw_idx["queries"]])
            except ValueError:
                continue
            lat_v = _parse_lat(parts[raw_idx["lat"]]) if len(parts) > raw_idx["lat"] else None
            if lat_v is None and len(parts) > raw_idx["tcp"]:
                lat_v = _parse_lat(parts[raw_idx["tcp"]])
            rows.append({
                "name": parts[raw_idx["name"]],
                "address": parts[raw_idx["addr"]],
                "state": st_s,
                "queries": q_n,
                "latency_ms": lat_v,
            })
            continue
        # Formatted narrow `dnsdist_upstream_report()` row: `<name> <addr> <up|down> <queries> [<lat>]`
        if len(parts) >= 4 and parts[2].lower() in ("up", "down", "UP", "DOWN") and parts[3].isdigit():
            lat_v = _parse_lat(parts[4]) if len(parts) >= 5 else None
            rows.append({
                "name": parts[0],
                "address": parts[1],
                "state": parts[2].upper(),
                "queries": int(parts[3]),
                "latency_ms": lat_v,
            })
    return rows


def parse_bench_json(raw: str) -> dict[str, Any]:
    res: dict[str, Any] = {}
    try:
        data = json.loads(raw)
    except Exception:
        return res
    for pid, r in (data.get("results") or {}).items():
        if not isinstance(r, dict):
            continue
        res[pid] = {
            "warm": int(round(r["warm_ms"])) if isinstance(r.get("warm_ms"), (int, float)) else None,
            "cold": int(round(r["cold_ms"])) if isinstance(r.get("cold_ms"), (int, float)) else None,
            "probes": r.get("probes", 0),
            "probes_ok": r.get("probes_ok", 0),
            "degraded": bool(r.get("degraded")),
            "error": str(r.get("error_class") or "") or None,
        }
    return res


# ═══════════════════════════════════════════════════════════════════════
# Задания: долгие действия (замер, полная проверка) идут в фоне,
# фронт опрашивает /api/jobs/<id>. Вывод копится в файле спула.
# ═══════════════════════════════════════════════════════════════════════
_JOBS_LOCK = threading.Lock()
_JOBS: dict[str, dict[str, Any]] = {}


def job_get(jid: str) -> dict[str, Any] | None:
    with _JOBS_LOCK:
        j = _JOBS.get(jid)
        return dict(j) if j else None


def job_try_start(kind: str, worker) -> str | None:
    """Одна критическая секция: занято → None, свободно → зарезервировать
    и запустить. Проверка и вставка под ОДНИМ захватом лока."""
    return _job_start_locked(kind, worker)


def _job_start_locked(kind: str, worker) -> str | None:
    jid = secrets.token_urlsafe(8)
    with _JOBS_LOCK:
        if any(j["kind"] == kind and j["state"] == "running"
               for j in _JOBS.values()):
            return None
        cutoff = time.time() - 3600
        for old in [k for k, v in _JOBS.items()
                    if v.get("done_at", time.time()) < cutoff]:
            _JOBS.pop(old, None)
        _JOBS[jid] = {"kind": kind, "state": "running",
                      "output": "", "started": time.time()}

    req_lang = panel_lang()

    def _run() -> None:
        _set_request_lang(req_lang)
        try:
            state, output = worker()
        except Exception as exc:
            state, output = "failed", wt("web_job_internal", exc)
        finally:
            _clear_request_lang()
        with _JOBS_LOCK:
            j = _JOBS.get(jid)
            if j is not None:
                j["state"] = state
                j["output"] = output
                j["done_at"] = time.time()

    threading.Thread(target=_run, daemon=True).start()
    return jid


# ── QR и раздача iOS-профиля через сам порт панели ──────────────────────
# Панель уже слушает открытый HTTPS-порт с валидным сертификатом — значит
# профиль iPhone можно отдать через неё, без эфемерного порта и без правки
# файрвола (на nftables мы чужой ruleset не трогаем, и там отдельный порт
# пришлось бы открывать руками). Телефон сканирует QR → Safari скачивает
# профиль по одноразовому токену.
_PROFILE_LOCK = threading.Lock()
_PROFILE_TOKENS: dict[str, dict[str, Any]] = {}
PROFILE_TTL = 600.0
# Потолок: каждый токен держит целый .mobileconfig в памяти, а истёкшие
# убирались только при СОЗДАНИИ следующего — всплеск и тишина оставляли
# мегабайты висеть до TTL.
PROFILE_TOKENS_MAX = 64


_QR_ENSURE_LOCK = threading.Lock()
_QR_ENSURE_LAST_TRY = 0.0
_QR_CACHE_LOCK = threading.Lock()
_QR_CACHE: dict[str, str] = {}
QR_CACHE_MAX = 64


def _run_qrencode_svg(text: str) -> str:
    proc = subprocess.Popen(
        ["qrencode", "-t", "SVG", "-m", "2", "-o", "-"],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL, text=True, start_new_session=True)
    try:
        out, _ = proc.communicate(text, timeout=10)
    except subprocess.TimeoutExpired:
        _kill_process_tree(proc)
        try:
            proc.communicate(timeout=5)
        except Exception:
            pass
        return ""
    return out if proc.returncode == 0 and "<svg" in out else ""


def _qr_svg(text: str) -> str:
    """SVG-код QR через qrencode (LRU-кэш 64 шт). Текст — ЧЕРЕЗ stdin, не argv."""
    global _QR_ENSURE_LAST_TRY
    if not text:
        return ""
    cache_key = hashlib.sha256(text.encode("utf-8", "ignore")).hexdigest()
    with _QR_CACHE_LOCK:
        hit = _QR_CACHE.get(cache_key)
        if hit is not None:
            return hit
    svg = ""
    try:
        svg = _run_qrencode_svg(text)
    except FileNotFoundError:
        if hasattr(os, "geteuid") and os.geteuid() == 0:
            now = time.time()
            with _QR_ENSURE_LOCK:
                if (now - _QR_ENSURE_LAST_TRY) > 120.0:
                    _QR_ENSURE_LAST_TRY = now
                    try:
                        bridge("qr_ensure", timeout=90)
                    except Exception:
                        pass
            try:
                svg = _run_qrencode_svg(text)
            except Exception:
                svg = ""
    except Exception:
        svg = ""
    if svg:
        with _QR_CACHE_LOCK:
            if len(_QR_CACHE) >= QR_CACHE_MAX:
                _QR_CACHE.pop(next(iter(_QR_CACHE)), None)
            _QR_CACHE[cache_key] = svg
    return svg


def _profile_token_new(data: bytes, now: float | None = None, uses: int = 1) -> str:
    now = now if now is not None else time.time()
    tok = secrets.token_urlsafe(24)
    max_uses = max(1, int(uses))
    with _PROFILE_LOCK:
        for k in [k for k, v in _PROFILE_TOKENS.items() if v["exp"] <= now]:
            _PROFILE_TOKENS.pop(k, None)
        # Переполнение — выбрасываем самый старый: свежий QR нужнее.
        while len(_PROFILE_TOKENS) >= PROFILE_TOKENS_MAX:
            oldest = min(_PROFILE_TOKENS, key=lambda k: _PROFILE_TOKENS[k]["exp"])
            _PROFILE_TOKENS.pop(oldest, None)
        _PROFILE_TOKENS[tok] = {"data": data, "exp": now + PROFILE_TTL, "uses": max_uses}
    return tok


def _profile_token_take(tok: str, now: float | None = None) -> bytes | None:
    now = now if now is not None else time.time()
    with _PROFILE_LOCK:
        rec = _PROFILE_TOKENS.get(tok)
        if not rec or rec["exp"] <= now:
            _PROFILE_TOKENS.pop(tok, None)
            return None
        rem = int(rec.get("uses", 1)) - 1
        data = rec["data"]
        if rem <= 0:
            _PROFILE_TOKENS.pop(tok, None)
        else:
            rec["uses"] = rem
        return data


# ═══════════════════════════════════════════════════════════════════════
# HTTP-обработчик
# ═══════════════════════════════════════════════════════════════════════
# Мини-апп открывается ВО ФРЕЙМЕ клиента Telegram и требует его SDK —
# разрешаем ровно два источника Telegram и ничего сверх того.
TELEGRAM_FRAME_ANCESTORS = "https://web.telegram.org https://*.telegram.org"
CONTENT_SECURITY_POLICY = (
    "default-src 'self'; "
    "base-uri 'none'; "
    "object-src 'none'; "
    f"frame-ancestors {TELEGRAM_FRAME_ANCESTORS}; "
    "form-action 'self'; "
    "img-src 'self' data:; "
    "font-src 'self'; "
    "connect-src 'self'; "
    "style-src 'self' 'unsafe-inline'; "
    "script-src 'self' 'unsafe-inline'"
)

SECURITY_HEADERS = (
    ("X-Content-Type-Options", "nosniff"),
    # X-Frame-Options не умеет списки источников и перебивает frame-ancestors —
    # с ним мини-апп во фрейме Telegram не открылся бы. Кликджекинг закрывает CSP.
    ("Referrer-Policy", "no-referrer"),
    ("Cross-Origin-Opener-Policy", "same-origin"),
    ("Content-Security-Policy", CONTENT_SECURITY_POLICY),
)

# /api/phone/profile открыт для СЕССИИ (телефон её не имеет), но заперт
# одноразовым токеном из QR — как билет ?s=, только отдаёт файл.
OPEN_AUTH_PATHS = {
    "/api/auth/methods",
    "/api/auth/password",
    "/api/auth/logout",
    "/api/auth/request",
    "/api/auth/verify",
    "/api/auth/miniapp",
    "/api/phone/profile",
}
# Ассеты без секретов отдаются до проверки сессии: их тянет и страница
# входа (favicon), и мини-апп до получения cookie. А вот корень и
# index.html — под охраной: неавторизованному показывается форма входа.
GUARDED_STATIC = {"/", "/index.html"}


# ── Слова подтверждения ─────────────────────────────────────────────────
# ГРАБЛИ: слова были ТОЛЬКО русские, а страница выбирала язык оператора.
# Англоязычный оператор физически не мог подтвердить опасное действие: он
# видел «type DISABLE», а сервер ждал «ВЫКЛЮЧИТЬ». Панель становилась для
# него тупиком ровно там, где нужнее всего быть понятой.
#
# Принимаем ОБА языка независимо от выбранного: слово — это защита от
# случайного нажатия, а не проверка знания языка. Сравнение точное, с
# учётом регистра — иначе смысл «набери именно это» теряется.
CONFIRM_WORDS = {
    "dot_off": ("ВЫКЛЮЧИТЬ", "DISABLE"),
    # Слово то же, что в боте (TYPED_WORDS["rotate_path"]) и в SSH-меню:
    # три интерфейса просили три разных слова за одно и то же действие,
    # и мышечная память не переносилась между ними.
    "rotate":  ("СМЕНИТЬ", "ROTATE"),
    "external": ("СОГЛАСЕН", "I AGREE"),
    "restore": ("ВОССТАНОВИТЬ", "RESTORE"),
    "prune":   ("ПРИБРАТЬ", "PRUNE"),
    # Удаление своего апстрима: если он в рабочем наборе — служба
    # перечитает конфигурацию без него.
    "custom_remove": ("УБРАТЬ", "REMOVE"),
}


def confirm_ok(kind: str, value: Any) -> bool:
    return str(value or "").strip() in CONFIRM_WORDS[kind]


def confirm_word(kind: str) -> str:
    """Слово для сообщения об отказе — на языке панели."""
    ru, en = CONFIRM_WORDS[kind]
    return en if panel_lang() == "en" else ru


def apply_lang(text: str, code: str, data: dict) -> str:
    """Подставить строки языка в шаблон `{{ключ}}`.

    Один и тот же приём для index.html и для страницы входа: обе рисуются
    ДО того, как на странице появится словарь, поэтому переводит их сервер.
    `{{__lang__}}` — код языка для атрибута html lang.
    """
    text = text.replace("{{__lang__}}", code)

    def _sub(m: re.Match[str]) -> str:
        k = m.group(1)
        val = data.get(k)
        if val is None and k in _WEB_FALLBACK:
            fb = _WEB_FALLBACK[k]
            val = fb[1] if code == "en" else fb[0]
        return html.escape(val if val is not None else k, quote=True)

    return re.sub(r"\{\{([a-z0-9_]+)\}\}", _sub, text)


def _safe_json_for_script(obj: Any) -> str:
    return (
        json.dumps(obj, ensure_ascii=False)
        .replace("<", "\\u003c")
        .replace("\u2028", "\\u2028")
        .replace("\u2029", "\\u2029")
    )


def _static_manifest() -> tuple[str, str, str, dict[str, str], dict[str, str]]:
    """Return (styles_css_ver, app_js_ver, favicon_ver, js_import_map, lang_vers) for immutable ?v= URLs.

    Keyed by per-file (ino, mtime_ns, size) across styles.css, favicon.svg, lang/*.json, and
    all *.js under STATIC_DIR, pages/, and sections/ so in-place edits bust cache immediately
    while steady-state requests hit memory in microseconds and lang/*.json stay pre-gzipped.
    """
    try:
        base = STATIC_DIR.resolve()
    except OSError:
        return "", "", "", {}, {}
    if not base.is_dir():
        return "", "", "", {}, {}

    sig_items: list[tuple[str, int, int, int]] = []
    js_files: list[tuple[str, Path]] = []
    lang_files: list[tuple[str, Path]] = []
    css_p = base / "styles.css"
    fav_p = base / "favicon.svg"
    for rel_name, path_obj in (("styles.css", css_p), ("favicon.svg", fav_p)):
        s = _stat_sig_ino(path_obj)
        if s is not None:
            sig_items.append((rel_name, s[0], s[1], s[2]))

    lang_dir = base / "lang"
    if lang_dir.is_dir():
        try:
            for de in sorted(os.scandir(lang_dir), key=lambda d: d.name):
                if not de.name.endswith(".json"):
                    continue
                try:
                    if not de.is_file():
                        continue
                    st = de.stat()
                except OSError:
                    continue
                rel_posix = f"lang/{de.name}"
                sig_items.append((rel_posix, st.st_ino, st.st_mtime_ns, st.st_size))
                lang_files.append((de.name[:-5], Path(de.path)))
        except OSError:
            pass

    for sub_rel, sub_dir in (("", base), ("pages/", base / "pages"), ("sections/", base / "sections")):
        if not sub_dir.is_dir():
            continue
        try:
            entries = sorted(os.scandir(sub_dir), key=lambda de: de.name)
        except OSError:
            continue
        for de in entries:
            if not de.name.endswith(".js"):
                continue
            try:
                if not de.is_file():
                    continue
                st = de.stat()
            except OSError:
                continue
            rel_posix = f"{sub_rel}{de.name}"
            sig_items.append((rel_posix, st.st_ino, st.st_mtime_ns, st.st_size))
            js_files.append((f"./{rel_posix}", Path(de.path)))

    file_sig = (str(base), tuple(sig_items))
    with _STATIC_CACHE_LOCK:
        if _MANIFEST_CACHE.get("sig") == file_sig:
            c_css, c_app, c_fav, c_imp, c_lv = _MANIFEST_CACHE["val"]
            return c_css, c_app, c_fav, dict(c_imp), dict(c_lv)

    css_ver = ""
    fav_ver = ""
    app_ver = ""
    imports: dict[str, str] = {}
    lang_vers: dict[str, str] = {}
    if css_p.is_file():
        e = _static_entry(css_p)
        if e:
            css_ver = e["ver"]
    if fav_p.is_file():
        e = _static_entry(fav_p)
        if e:
            fav_ver = e["ver"]
    for code_k, lp in lang_files:
        e = _static_entry(lp)
        if e:
            lang_vers[code_k] = e["ver"]
    for rel_spec, js_p in js_files:
        e = _static_entry(js_p)
        if not e:
            continue
        imports[rel_spec] = f"{rel_spec}?v={e['ver']}"
        if rel_spec == "./app.js":
            app_ver = e["ver"]
    with _STATIC_CACHE_LOCK:
        _MANIFEST_CACHE.update({"sig": file_sig, "val": (css_ver, app_ver, fav_ver, dict(imports), dict(lang_vers))})
    return css_ver, app_ver, fav_ver, imports, lang_vers


_PRELOAD_SHELL_MODS = (
    "./app.js",
    "./ui.js",
    "./api.js",
    "./i18n.js",
    "./appearance.js",
    "./live.js",
    "./tg-webapp.js",
)


def inject_lang(body: bytes) -> bytes:
    """Inject versioned importmap, shell modulepreload hints, language dict, lang versions, and appearance before first render."""
    code, data = panel_dict()
    ap = appearance_get()
    css_ver, app_ver, fav_ver, imports, lang_vers = _static_manifest()
    imap_tag = ""
    preload_tags = ""
    if imports:
        imap_tag = '<script type="importmap">%s</script>\n' % _safe_json_for_script({"imports": imports})
        links = [
            f'<link rel="modulepreload" href="{html.escape(imports[m], quote=True)}">'
            for m in _PRELOAD_SHELL_MODS
            if m in imports
        ]
        if links:
            preload_tags = "\n".join(links) + "\n"
    blob = (
        "<script>window.__GODNS_LANG__=%s;window.__GODNS_I18N__=%s;window.__GODNS_APPEARANCE__=%s;window.__GODNS_LANG_VER__=%s;</script>"
        % (
            _safe_json_for_script(code),
            _safe_json_for_script(data),
            _safe_json_for_script(ap),
            _safe_json_for_script(lang_vers),
        )
    )
    inject_block = imap_tag + preload_tags + blob
    text = body.decode("utf-8", "replace")
    text = text.replace('<html lang="ru">', '<html lang="%s">' % code, 1)
    text = apply_lang(text, code, data)
    if css_ver:
        text = text.replace('href="./styles.css"', f'href="./styles.css?v={css_ver}"', 1)
    if fav_ver:
        text = text.replace('href="./favicon.svg"', f'href="./favicon.svg?v={fav_ver}"', 1)
    if app_ver:
        text = text.replace('src="./app.js"', f'src="./app.js?v={app_ver}"', 1)
    head_end = text.find("</head>")
    first_script = text.find("<script")
    if first_script != -1 and (head_end == -1 or first_script < head_end):
        text = text[:first_script] + inject_block + "\n" + text[first_script:]
    elif head_end != -1:
        text = text[:head_end] + inject_block + "\n" + text[head_end:]
    elif first_script != -1:
        text = text[:first_script] + inject_block + "\n" + text[first_script:]
    return text.encode("utf-8")


_STATIC_CACHE_LOCK = threading.Lock()
_STATIC_CACHE: dict[tuple[str, int, int, int], dict[str, Any]] = {}
_INDEX_CACHE: dict[tuple[Any, ...], tuple[bytes, bytes | None]] = {}
_LOGIN_CACHE: dict[tuple[Any, ...], tuple[bytes, bytes | None]] = {}
_MANIFEST_CACHE: dict[str, Any] = {"sig": None, "val": ("", "", "", {}, {})}
STATIC_CACHE_MAX = 128
MAX_KEEPALIVE_REQUESTS = 100
REQUEST_TIMEOUT = 30.0
KEEPALIVE_IDLE_TIMEOUT = 4.0
_GZIP_MIMES = (
    "text/",
    "application/json",
    "image/svg+xml",
)


def invalidate_html_cache() -> None:
    with _STATIC_CACHE_LOCK:
        _INDEX_CACHE.clear()
        _LOGIN_CACHE.clear()
        _MANIFEST_CACHE.update({"sig": None, "val": ("", "", "", {}, {})})
    with _LANG_LOCK:
        _LANG_CACHE.clear()


def _static_mime(target: Path) -> str:
    suf = target.suffix.lower()
    if suf == ".js":
        return "text/javascript; charset=utf-8"
    if suf == ".css":
        return "text/css; charset=utf-8"
    if suf == ".svg":
        return "image/svg+xml"
    if suf == ".json":
        return "application/json; charset=utf-8"
    if suf == ".html":
        return "text/html; charset=utf-8"
    return mimetypes.guess_type(str(target))[0] or "application/octet-stream"


def _static_entry(target: Path) -> dict[str, Any] | None:
    try:
        st = target.stat()
    except OSError:
        return None
    try:
        rel_key = target.relative_to(STATIC_DIR.resolve()).as_posix()
    except Exception:
        rel_key = str(target)
    key = (rel_key, st.st_ino, st.st_mtime_ns, st.st_size)
    with _STATIC_CACHE_LOCK:
        hit = _STATIC_CACHE.get(key)
        if hit is not None:
            return hit
    try:
        raw = target.read_bytes()
    except OSError:
        return None
    mime = _static_mime(target)
    digest = hashlib.sha256(raw).hexdigest()
    etag = f'"{digest[:16]}"'
    compressible = any(mime.startswith(p) for p in _GZIP_MIMES)
    gz = gzip.compress(raw, compresslevel=6) if (compressible and len(raw) >= 256) else None
    entry = {"raw": raw, "gz": gz, "mime": mime, "etag": etag, "ver": digest[:12]}
    with _STATIC_CACHE_LOCK:
        if len(_STATIC_CACHE) >= STATIC_CACHE_MAX:
            _STATIC_CACHE.clear()
        _STATIC_CACHE[key] = entry
    return entry


def _rendered_index_cached(target: Path) -> tuple[bytes, bytes | None] | None:
    st_sig = _stat_sig_ino(target)
    if st_sig is None:
        return None
    lang_code = panel_lang()
    lang_sig = _stat_sig_ino(LANG_DIR / f"{lang_code}.json")
    ap_sig = _stat_sig_ino(APPEARANCE_FILE)
    css_ver, app_ver, fav_ver, imports, lang_vers = _static_manifest()
    man_sig = (css_ver, app_ver, fav_ver, len(imports), tuple(sorted(imports.items())), tuple(sorted(lang_vers.items())))
    cache_key = (str(target), st_sig, lang_code, lang_sig, ap_sig, man_sig)
    with _STATIC_CACHE_LOCK:
        hit = _INDEX_CACHE.get(cache_key)
        if hit is not None:
            return hit
    try:
        raw = inject_lang(target.read_bytes())
    except OSError:
        return None
    gz = gzip.compress(raw, compresslevel=5) if len(raw) >= 256 else None
    val = (raw, gz)
    with _STATIC_CACHE_LOCK:
        if len(_INDEX_CACHE) >= 16:
            _INDEX_CACHE.clear()
        _INDEX_CACHE[cache_key] = val
    return val


def _rendered_login_cached() -> tuple[bytes, bytes | None]:
    lang_code = panel_lang()
    lang_sig = _stat_sig_ino(LANG_DIR / f"{lang_code}.json")
    ap_sig = _stat_sig_ino(APPEARANCE_FILE)
    pwd_on = password_configured()
    bot_on = bool(_bot_token_from_env() and _bot_admin_ids())
    _css_v, _app_v, fav_ver, _imp, _lvers = _static_manifest()
    cache_key = (lang_code, lang_sig, ap_sig, pwd_on, bot_on, fav_ver)
    with _STATIC_CACHE_LOCK:
        hit = _LOGIN_CACHE.get(cache_key)
        if hit is not None:
            return hit
    _code, _dict = panel_dict()
    raw = render_login_page(_code, _dict)
    gz = gzip.compress(raw, compresslevel=5) if len(raw) >= 256 else None
    val = (raw, gz)
    with _STATIC_CACHE_LOCK:
        if len(_LOGIN_CACHE) >= 16:
            _LOGIN_CACHE.clear()
        _LOGIN_CACHE[cache_key] = val
    return val


def _api_cert_file_sig() -> tuple[str, tuple[int, int, int] | None]:
    c_map = load_config()
    cert = str(c_map.get("cert_path") or c_map.get("cert_fullchain") or "").strip()
    if not cert:
        dom = str(c_map.get("domain") or "").strip()
        if dom:
            cert = str(LE_ROOT / "live" / dom / "fullchain.pem")
    return (cert, _stat_sig_ino(Path(cert)) if cert else None)


def _api_catalog_lang_stamp(lang: str) -> float:
    with _CATALOG_LOCK:
        if _CATALOG_AT == 0.0:
            return 0.0
        hit = _CATALOG_BY_LANG.get(lang)
        if hit:
            return float(hit[0])
        return float(_CATALOG_AT)


def _qdb_state_sig() -> tuple[int, int, int, int]:
    qdb = query_db()
    return (
        id(qdb),
        int(qdb.bus.seq),
        int(getattr(qdb, "clear_generation", 0)),
        int(getattr(qdb, "_write_gen", 0)),
    )


def _sni_lists_files_sig(lists_dir: Path) -> tuple[Any, ...]:
    dir_sig = _stat_sig_ino(lists_dir)
    if dir_sig is None:
        return (None, ())
    items: list[tuple[str, int, int, int]] = []
    try:
        for de in sorted(os.scandir(lists_dir), key=lambda d: d.name):
            if not de.name.endswith(".list"):
                continue
            try:
                st = de.stat()
                items.append((de.name, st.st_ino, st.st_mtime_ns, st.st_size))
            except OSError:
                continue
    except OSError:
        pass
    return (dir_sig, tuple(items))


def _api_get_cache_sig(route: str, *, local_listener: bool = False) -> tuple[Any, ...]:
    """Build mtime/inode + mutation-generation signature for short-TTL GET response caching."""
    lang = panel_lang()
    gen = api_mutation_gen()
    cfg_sig = _stat_sig_ino(GODNS_CONFIG)

    if route == "overview":
        return (
            lang,
            gen,
            cfg_sig,
            _stat_sig_ino(USERS_FILE),
            _stat_sig_ino(FILTERS_ETC / "sources.json"),
            _stat_sig_ino(FILTERS_ETC / "custom.rules"),
            _stat_sig_ino(FILTERS_VAR / "meta.json"),
            _stat_sig_ino(SNI_CONFIG_FILE),
            _stat_sig_ino(SNI_DOMAINS_FILE),
            _stat_sig_ino(SNI_STATS_FILE),
            _stat_sig_ino(SNI_PERSIST_STATS_FILE),
            _stat_sig_ino(STATS_FILE),
            _stat_sig_ino(USER_STATS_FILE),
            _stat_sig_ino(BOT_ENV),
            _stat_sig_ino(PASSWORD_FILE),
            _api_cert_file_sig(),
            _stat_sig_ino(TLS_IP_DIR / "current" / "fullchain.pem"),
            _stat_sig_ino(TLS_SELF_DIR / "fullchain.pem"),
            os.getenv("GODNS_STATS_NOW", ""),
            _api_catalog_lang_stamp(lang),
        )
    if route == "network":
        return (
            lang,
            gen,
            cfg_sig,
            _stat_sig_ino(SNI_CONFIG_FILE),
            _api_cert_file_sig(),
            _stat_sig_ino(TLS_IP_DIR / "current" / "fullchain.pem"),
            _stat_sig_ino(TLS_SELF_DIR / "fullchain.pem"),
            _stat_sig_ino(LE_ROOT / "renewal-hooks" / "deploy" / "50-godns.sh"),
        )
    if route == "upstreams":
        with _MEASURE_LOCK:
            m_at = int(_MEASURE_AT)
            m_len = len(_MEASURE)
            m_snap = tuple((k, v.get("warm") if isinstance(v, dict) else None) for k, v in sorted(_MEASURE.items())) if m_len <= 64 else m_len
            lr_len = len(_LIVE_UPSTREAMS_ROWS)
        return (
            lang,
            gen,
            cfg_sig,
            _stat_sig_ino(MEASURE_CACHE_FILE),
            _stat_sig_ino(PROGRAM_DIR / "lib" / "providers.sh"),
            _api_catalog_lang_stamp(lang),
            m_at,
            m_snap,
            lr_len,
            id(bridge_data),
        )
    if route == "filters":
        return (
            lang,
            gen,
            cfg_sig,
            _stat_sig_ino(FILTERS_ETC / "sources.json"),
            _stat_sig_ino(FILTERS_ETC / "custom.rules"),
            _stat_sig_ino(FILTERS_VAR / "meta.json"),
            _stat_sig_ino(FILTERS_ETC / "lists"),
            _stat_sig_ino(USER_STATS_FILE),
            id(bridge_data),
        )
    if route == "panel_access":
        return (
            lang,
            gen,
            cfg_sig,
            _stat_sig_ino(BOT_ENV),
            _stat_sig_ino(PASSWORD_FILE),
            _stat_sig_ino(TOKEN_FILE),
            _stat_sig_ino(SSHD_CONFIG),
            _api_cert_file_sig(),
        )
    if route == "service":
        return (
            lang,
            gen,
            cfg_sig,
            _stat_sig_ino(USERS_FILE),
            _stat_sig_ino(FILTERS_ETC / "sources.json"),
            _stat_sig_ino(FILTERS_ETC / "custom.rules"),
            _stat_sig_ino(FILTERS_VAR / "meta.json"),
            _stat_sig_ino(SNI_CONFIG_FILE),
            _stat_sig_ino(SNI_STATS_FILE),
            _stat_sig_ino(SNI_PERSIST_STATS_FILE),
        )
    if route == "backups":
        return (
            lang,
            gen,
            cfg_sig,
            _stat_sig_ino(BACKUP_DIR),
            _stat_sig_ino(PROGRAM_DIR / "lib" / "backup.sh"),
            id(bridge_data),
        )
    if route == "github":
        return (
            lang,
            gen,
            _stat_sig_ino(_github_env_path()),
            _stat_sig_ino(_install_source_path()),
        )
    if route == "update_status":
        return (
            lang,
            gen,
            cfg_sig,
            _stat_sig_ino(UPDATE_STATUS_FILE),
            _stat_sig_ino(_github_env_path()),
            _stat_sig_ino(_install_source_path()),
        )
    if route == "auth_methods":
        return (
            lang,
            gen,
            bool(local_listener),
            cfg_sig,
            _stat_sig_ino(BOT_ENV),
            _stat_sig_ino(PASSWORD_FILE),
            _api_cert_file_sig(),
        )
    if route in ("users", "users_cockpit"):
        return (
            lang,
            gen,
            _qdb_state_sig(),
            cfg_sig,
            _stat_sig_ino(USERS_FILE),
            _stat_sig_ino(USER_STATS_FILE),
            _stat_sig_ino(SNI_CONFIG_FILE),
            _stat_sig_ino(SNI_STATS_FILE),
            _stat_sig_ino(SNI_PERSIST_STATS_FILE),
            _stat_sig_ino(SNI_AUTH_FILE),
            _api_cert_file_sig(),
            id(bridge_data),
        )
    if route == "sni_status":
        return (
            lang,
            gen,
            _qdb_state_sig(),
            cfg_sig,
            _stat_sig_ino(USERS_FILE),
            _stat_sig_ino(SNI_CONFIG_FILE),
            _stat_sig_ino(SNI_DOMAINS_FILE),
            _stat_sig_ino(SNI_STATS_FILE),
            _stat_sig_ino(SNI_PERSIST_STATS_FILE),
            _stat_sig_ino(SNI_AUTH_FILE),
            _sni_lists_files_sig(SNI_LISTS_DIR),
            id(bridge_data),
        )
    if route == "logs_queries":
        return (
            gen,
            _qdb_state_sig(),
            cfg_sig,
            _stat_sig_ino(USERS_FILE),
        )
    return (lang, gen, cfg_sig)


def _api_get_cached_bytes(
    route: str,
    builder: Any,
    *,
    ttl: float = API_GET_CACHE_TTL,
    local_listener: bool = False,
    should_cache: Any = None,
    subkey: str = "",
) -> tuple[bytes, bytes | None]:
    """Thread-safe, short-TTL (1-2s) pre-serialized + pre-gzipped GET API response cache.

    Guards against read/write races by capturing mutation generation before computing
    and refusing to populate cache if any mutation bumped the generation in flight.
    """
    lang = panel_lang()
    if route == "auth_methods":
        cache_key = f"{route}:{lang}:{int(local_listener)}"
    elif subkey:
        cache_key = f"{route}:{lang}:{subkey}"
    else:
        cache_key = f"{route}:{lang}"
    gen_before = api_mutation_gen()
    sig = _api_get_cache_sig(route, local_listener=local_listener)
    now_m = time.monotonic()
    with _API_GET_CACHE_LOCK:
        hit = _API_GET_CACHE.get(cache_key)
        if hit is not None and hit[1] == sig and (now_m - hit[0]) < ttl:
            return hit[2], hit[3]

    data = builder()
    raw = json.dumps({"ok": True, "data": data}, ensure_ascii=False).encode("utf-8")
    gz = gzip.compress(raw, compresslevel=5) if len(raw) >= 1024 else None

    if should_cache is None or bool(should_cache(data)):
        sig_after = _api_get_cache_sig(route, local_listener=local_listener)
        now_store = time.monotonic()
        with _API_GET_CACHE_LOCK:
            if _API_GET_MUTATION_GEN == gen_before:
                if len(_API_GET_CACHE) >= API_GET_CACHE_MAX and cache_key not in _API_GET_CACHE:
                    _API_GET_CACHE.clear()
                _API_GET_CACHE[cache_key] = (now_store, sig_after, raw, gz)
    return raw, gz


def _etag_matches(header_val: str, etag: str) -> bool:
    raw = (header_val or "").strip()
    if not raw:
        return False
    if raw == "*":
        return True
    for part in raw.split(","):
        tok = part.strip()
        if tok.startswith("W/"):
            tok = tok[2:].strip()
        if tok == etag:
            return True
    return False


class WebHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    timeout = REQUEST_TIMEOUT
    server_version = "goDNSWeb"
    # Версию python в заголовке Server не печатаем: она называет
    # злоумышленнику ровно тот набор известных уязвимостей, который стоит
    # пробовать, и ничего не даёт добросовестному клиенту.
    sys_version = ""

    # ── обвязка ─────────────────────────────────────────────────────────
    def log_message(self, fmt: str, *args: Any) -> None:
        if ACCESS_LOG:
            print("%s - %s" % (self.address_string(), fmt % args), flush=True)

    def log_error(self, fmt: str, *args: Any) -> None:
        # Idle HTTP/1.1 keep-alive expiry between reused requests is normal; close quietly.
        if getattr(self, "_req_count", 0) > 1 and "Request timed out" in str(fmt):
            return
        super().log_error(fmt, *args)

    def parse_request(self) -> bool:
        # Request line arrived on a kept-alive socket: restore active request timeout.
        try:
            conn = getattr(self, "connection", None)
            if conn is not None:
                conn.settimeout(REQUEST_TIMEOUT)
        except OSError:
            pass
        return super().parse_request()

    def handle_one_request(self) -> None:
        self._security_headers_sent = False
        self._head_only = False
        self._conn_close_sent = False
        self._api_path = ""
        self._mut_bumped = False
        # Соединение keep-alive обслуживает НЕСКОЛЬКО запросов одним
        # обработчиком — флаг выдачи cookie обязан сбрасываться на каждом.
        self._grant_session = False
        self._req_count = getattr(self, "_req_count", 0) + 1
        try:
            conn = getattr(self, "connection", None)
            if conn is not None:
                conn.settimeout(KEEPALIVE_IDLE_TIMEOUT if self._req_count > 1 else REQUEST_TIMEOUT)
        except OSError:
            pass
        try:
            super().handle_one_request()
        except (TimeoutError, socket.timeout, ConnectionResetError, ConnectionAbortedError, BrokenPipeError, ssl.SSLError, OSError):
            self.close_connection = True
            return
        if self._req_count >= MAX_KEEPALIVE_REQUESTS:
            self.close_connection = True

    def send_error(self, code: int, message: str | None = None, explain: str | None = None) -> None:
        self.close_connection = True
        super().send_error(code, message, explain)

    def _should_send_hsts(self) -> bool:
        """HSTS Iron Rule (S2): emit ONLY on HTTPS with verified non-self-signed domain cert matching Host."""
        if self.is_local_listener():
            return False
        raw_host = (self.headers.get("Host") or "").strip()
        if not raw_host:
            return False
        req_host = host_name_only(raw_host).rstrip(".")
        if not req_host or req_host == "localhost" or _is_ip_literal(req_host):
            return False
        conn = getattr(self, "connection", None)
        if not isinstance(conn, ssl.SSLSocket):
            return False
        hsts_host = str(getattr(conn.context, "_godns_hsts_host", "") or "").strip().lower().rstrip(".")
        return bool(hsts_host) and req_host == hsts_host

    def end_headers(self) -> None:
        if not getattr(self, "_security_headers_sent", False):
            self._security_headers_sent = True
            for name, value in SECURITY_HEADERS:
                self.send_header(name, value)
            if self._should_send_hsts():
                self.send_header("Strict-Transport-Security", "max-age=31536000")
            if getattr(self, "_req_count", 0) >= MAX_KEEPALIVE_REQUESTS and not getattr(self, "_conn_close_sent", False):
                self.close_connection = True
                self._conn_close_sent = True
                self.send_header("Connection", "close")
        super().end_headers()

    def _accepts_gzip(self) -> bool:
        ae = (self.headers.get("Accept-Encoding") or "").lower()
        return "gzip" in ae

    def _write_body(self, body: bytes) -> None:
        if getattr(self, "_head_only", False) or not body:
            return
        self.wfile.write(body)

    def _maybe_bump_post_mutation(self) -> None:
        if (
            self.command == "POST"
            and getattr(self, "_api_path", "")
            and self._api_path not in _READ_ONLY_POST_PATHS
            and not getattr(self, "_mut_bumped", False)
        ):
            self._mut_bumped = True
            bump_api_mutation_gen()

    def send_json(self, payload: Any, status: int = 200, extra_headers: list[tuple[str, str]] | None = None) -> None:
        self._maybe_bump_post_mutation()
        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        use_gz = self._accepts_gzip() and len(raw) >= 1024
        body = gzip.compress(raw, compresslevel=5) if use_gz else raw
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Vary", "Accept-Encoding")
        if status >= 400:
            self.close_connection = True
            self._conn_close_sent = True
            self.send_header("Connection", "close")
        if use_gz:
            self.send_header("Content-Encoding", "gzip")
        for k, v in (extra_headers or []):
            self.send_header(k, v)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self._write_body(body)

    def send_error_json(self, status: int, message: str) -> None:
        self.send_json({"ok": False, "error": message}, status)

    def send_ok(self, data: Any = None) -> None:
        self.send_json({"ok": True, "data": data})

    def send_ok_cached(
        self,
        route: str,
        builder: Any,
        *,
        ttl: float = API_GET_CACHE_TTL,
        should_cache: Any = None,
        subkey: str = "",
    ) -> None:
        raw, gz = _api_get_cached_bytes(
            route,
            builder,
            ttl=ttl,
            local_listener=self.is_local_listener(),
            should_cache=should_cache,
            subkey=subkey,
        )
        use_gz = self._accepts_gzip() and gz is not None
        body = gz if use_gz else raw
        self.send_response(200)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Vary", "Accept-Encoding")
        if use_gz:
            self.send_header("Content-Encoding", "gzip")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self._write_body(body)

    def read_json_body(self, max_bytes: int = 1024 * 1024) -> dict[str, Any]:
        # Кривое тело — обычный ввод из интернета, а не сбой сервера: 400.
        length_raw = self.headers.get("Content-Length", "0") or "0"
        try:
            length = int(length_raw)
        except (TypeError, ValueError):
            raise BadRequest("bad Content-Length")
        if length < 0:
            raise BadRequest("bad Content-Length")
        if length > max_bytes:
            raise PayloadTooLarge("request body too large")
        if length <= 0:
            return {}
        try:
            raw = self.rfile.read(length)
        except OSError:
            raise BadRequest("body read failed")
        try:
            data = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise BadRequest("malformed JSON body")
        except RecursionError:
            # Тело вида [[[[…]]]] в пределах мегабайта кладёт разборщик в
            # RecursionError. Ловим здесь: иначе он всплывал до общего
            # обработчика и превращался в 500 «сбой сервера», хотя это
            # обычный кривой ввод. Открытые эндпоинты входа читают тело ДО
            # проверки, значит вход в это доступен и без сессии.
            raise BadRequest("JSON body nested too deeply")
        # Валидный JSON, но не объект (null/список) ронял бы .get() в 500.
        if not isinstance(data, dict):
            raise BadRequest("JSON body must be an object")
        return data

    # ── кто пришёл ──────────────────────────────────────────────────────
    def is_local_listener(self) -> bool:
        return bool(getattr(self.server, "godns_local", False))

    def peer_is_loopback(self) -> bool:
        try:
            ip = self.client_address[0]
        except Exception:
            return False
        return ip in ("127.0.0.1", "::1", "::ffff:127.0.0.1")

    def client_ip(self) -> str:
        return (self.client_address[0] if self.client_address else "?")

    def host_allowed(self) -> bool:
        raw = (self.headers.get("Host") or "").strip()
        if not raw:
            # Host шлют все браузеры; голым HTTP/1.0-инструментам не мешаем.
            return True
        return host_name_only(raw) in allowed_hosts()

    def request_sessions(self) -> list[str]:
        raw_headers = self.headers.get_all("Cookie") if hasattr(self.headers, "get_all") else None
        if not raw_headers:
            one = self.headers.get("Cookie") or ""
            raw_headers = [one] if one else []
        out: list[str] = []
        for raw in raw_headers:
            for part in raw.split(";"):
                name, eq, value = part.strip().partition("=")
                if eq and name == SESSION_COOKIE:
                    val = value.strip()
                    if val and val not in out:
                        out.append(val)
        return out

    def request_session(self) -> str:
        vals = self.request_sessions()
        for v in vals:
            if session_valid(v):
                return v
        return vals[0] if vals else ""

    def request_token(self, parsed: urllib.parse.ParseResult) -> str:
        header = (self.headers.get(TOKEN_HEADER) or "").strip()
        if header:
            return header
        try:
            values = urllib.parse.parse_qs(parsed.query).get(TOKEN_PARAM) or []
        except Exception:
            return ""
        return values[0].strip() if values else ""

    def token_ok(self, parsed: urllib.parse.ParseResult) -> bool:
        # Токен — аварийный путь ЧЕРЕЗ SSH-туннель: принимается только от
        # настоящего loopback-пира. Из интернета токен не работает вовсе —
        # там либо код из Telegram, либо подпись мини-аппа.
        if not self.peer_is_loopback():
            return False
        expected = admin_token()
        provided = self.request_token(parsed)
        if not expected or not provided:
            return False
        return hmac.compare_digest(expected.encode("utf-8", "ignore"),
                                   provided.encode("utf-8", "ignore"))

    def miniapp_ok(self) -> bool:
        raw = (self.headers.get(MINIAPP_INITDATA_HEADER) or "").strip()
        if not raw:
            return False
        return verify_telegram_init_data(raw) is not None

    def tunnel_trusted_ok(self) -> bool:
        """Grant tokenless access ONLY on LocalHTTPServer from loopback without proxy headers."""
        if not trust_tunnel_enabled():
            return False
        if not self.is_local_listener() or not self.peer_is_loopback():
            return False
        for hdr in ("X-Forwarded-For", "X-Forwarded-Host", "X-Real-IP", "X-Forwarded-Proto"):
            if (self.headers.get(hdr) or "").strip():
                return False
        return True

    def origin_allowed(self, path: str) -> bool:
        """Enforce same-origin Origin / Referer on POST routes (allowing Telegram only on /api/auth/miniapp)."""
        if self.command not in {"POST", "PUT", "PATCH", "DELETE"}:
            return True
        host_raw = (self.headers.get("Host") or "").strip()
        expected = host_name_only(host_raw) if host_raw else ""
        origin_raw = (self.headers.get("Origin") or "").strip()
        referer_raw = (self.headers.get("Referer") or "").strip()
        if not origin_raw and not referer_raw:
            return True

        def _host_ok(url_val: str) -> bool:
            if not url_val or url_val.lower() == "null":
                return False
            try:
                p = urllib.parse.urlsplit(url_val)
            except Exception:
                return False
            if p.scheme.lower() not in {"http", "https"} or not p.hostname:
                return False
            h = p.hostname.lower()
            if path == "/api/auth/miniapp" and (h == "web.telegram.org" or h.endswith(".telegram.org")):
                return True
            if expected and h == expected.strip("[]"):
                return True
            return h in {x.strip("[]") for x in allowed_hosts()}

        if origin_raw:
            return _host_ok(origin_raw)
        return _host_ok(referer_raw)

    def require_write_guard(self) -> bool:
        if self.command in {"POST", "PUT", "PATCH", "DELETE"} and self.headers.get("X-GoDNS-Admin") != "1":
            self.send_error_json(403, "missing write guard")
            return False
        return True

    def session_cookie(
        self,
        token: str,
        samesite: str = "Strict",
        max_age: int | None = SESSION_TTL,
        browser_session: bool = False,
    ) -> str:
        # Secure-флаг на петлевом слушателе опускается: он ходит по
        # http://127.0.0.1 через SSH-туннель, и Safari молча выбросил бы
        # Secure-cookie — оператор входил бы по токену на каждый клик.
        secure = "" if self.is_local_listener() else "Secure; "
        # SameSite=None без Secure браузеры отвергают по спецификации.
        if samesite == "None":
            secure = "Secure; "
        if browser_session or max_age is None:
            age_part = ""
        else:
            age_part = f"Max-Age={int(max_age)}; "
        return (f"{SESSION_COOKIE}={token}; Path=/; {age_part}"
                f"HttpOnly; {secure}SameSite={samesite}")

    def stale_path_clear_cookies(self) -> list[tuple[str, str]]:
        """Expire legacy path-scoped gd_session cookies (e.g. from Quick-Setup handoff)
        so browsers never keep sending a dead /<secret>/ cookie ahead of the live Path=/ cookie.
        """
        secret = cfg("webui_path").strip("/")
        if not secret or any(ch in secret for ch in ";\r\n "):
            return []
        secure = "" if self.is_local_listener() else "Secure; "
        return [
            ("Set-Cookie", f"{SESSION_COOKIE}=; Path=/{secret}/; Max-Age=0; HttpOnly; {secure}SameSite=Lax"),
            ("Set-Cookie", f"{SESSION_COOKIE}=; Path=/{secret}; Max-Age=0; HttpOnly; {secure}SameSite=Lax"),
        ]

    # ── секретный путь ──────────────────────────────────────────────────
    def strip_secret_prefix(self, path: str) -> str | None:
        """None — запрос не под секретным путём и не имеет права жить."""
        secret = cfg("webui_path").strip("/")
        prefix = "/" + secret if secret else ""
        if prefix and (path == prefix or path.startswith(prefix + "/")):
            rest = path[len(prefix):]
            return rest or "/"
        if self.is_local_listener():
            # localhost: префикс не обязателен — это аварийный вход
            return path
        # публичный слушатель без префикса: молчаливый 404, как у dnsdist
        return None

    # ── страж ───────────────────────────────────────────────────────────
    def guard_request(self, parsed: urllib.parse.ParseResult, path: str) -> bool:
        if not self.host_allowed():
            self.send_error_json(403, "host not allowed")
            return False
        if not self.origin_allowed(path):
            self.send_error_json(403, "origin not allowed")
            return False
        is_read = self.command in {"GET", "HEAD"}
        # Маршруты входа обязаны быть открыты, иначе войти нельзя в принципе.
        if path in OPEN_AUTH_PATHS:
            return True
        # Camera-ready Apple .mobileconfig route: exact regex whitelist; malformed /profile/* gets 404.
        if is_read and PROFILE_DL_RE.fullmatch(path):
            return True
        if is_read and path.startswith("/profile/"):
            self.send_error_json(404, "not found")
            return False
        # Статика без секретов (css/js/svg) — до проверки: её тянет страница
        # входа и мини-апп до получения cookie. Индекс — под охраной.
        if is_read and not path.startswith("/api/") and path not in GUARDED_STATIC:
            return True
        # Билет из адреса гасим ДО проверки cookie: он одноразовый и уже
        # засветился в истории браузера. Вместе со страницей уходит
        # сессионная cookie — иначе первая же перезагрузка выкидывала бы
        # на форму входа: билет-то погашен.
        if self.command == "GET" and not path.startswith("/api/"):
            q = urllib.parse.parse_qs(parsed.query or "")
            hticket = (q.get("h") or [""])[0].strip()
            if hticket and path in {"/", "/index.html"} and ticket_redeem(hticket):
                # Cross-host Quick-Setup -> Panel handoff: mint session cookie on target
                # host (SameSite=Lax so Chromium sends it across the 303 top-level GET
                # redirect chain initiated from the IP origin) and 303-redirect to clean URL.
                wpath = cfg("webui_path", "").strip("/")
                clean_loc = f"/{wpath}/" if (not self.is_local_listener() and wpath) else "/"
                ck_path = clean_loc
                secure = "" if self.is_local_listener() else "Secure; "
                sess_tok = session_create()
                ck = (f"{SESSION_COOKIE}={sess_tok}; Path={ck_path}; Max-Age={SESSION_TTL}; "
                      f"HttpOnly; {secure}SameSite=Lax")
                self.send_response(303)
                self.send_header("Location", clean_loc)
                self.send_header("Set-Cookie", ck)
                self.send_header("Cache-Control", "no-store")
                self.send_header("Referrer-Policy", "no-referrer")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return False
            ticket = (q.get("s") or [""])[0].strip()
            if ticket and ticket_redeem(ticket):
                self._grant_session = True
                return True
        if session_valid(self.request_session()):
            return True
        if self.miniapp_ok():
            return True
        if self.token_ok(parsed):
            if self.command == "GET" and not path.startswith("/api/"):
                self._grant_session = True
            return True
        if self.tunnel_trusted_ok():
            return True
        if is_read and not path.startswith("/api/"):
            self.send_login_page()
            return False
        self.send_error_json(401, "unauthorized")
        return False

    def send_login_page(self) -> None:
        raw, gz = _rendered_login_cached()
        use_gz = self._accepts_gzip() and gz is not None
        body = gz if use_gz else raw
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Vary", "Accept-Encoding")
        if use_gz:
            self.send_header("Content-Encoding", "gzip")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self._write_body(body)

    # ── статика ─────────────────────────────────────────────────────────
    def send_static(self, path: str, query: str = "") -> None:
        rel = path.lstrip("/") or "index.html"
        if rel.startswith("api/") or ".." in rel.split("/"):
            self.send_error_json(404, "not found")
            return
        try:
            base = STATIC_DIR.resolve()
            target = (base / rel).resolve()
        except (OSError, RuntimeError):
            self.send_error_json(404, "not found")
            return
        if target != base and not target.is_relative_to(base):
            self.send_error_json(404, "not found")
            return
        if target.is_dir():
            target = target / "index.html"
        if not target.is_file():
            self.send_error_json(404, "not found")
            return

        if target.name == "index.html":
            rendered = _rendered_index_cached(target)
            if rendered is None:
                self.send_error_json(404, "not found")
                return
            raw, gz = rendered
            use_gz = self._accepts_gzip() and gz is not None
            body = gz if use_gz else raw
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Vary", "Accept-Encoding")
            if use_gz:
                self.send_header("Content-Encoding", "gzip")
            if getattr(self, "_grant_session", False):
                self._grant_session = False
                self.send_header("Set-Cookie", self.session_cookie(session_create()))
                for k, v in self.stale_path_clear_cookies():
                    self.send_header(k, v)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self._write_body(body)
            return

        entry = _static_entry(target)
        if entry is None:
            self.send_error_json(404, "not found")
            return
        mime = entry["mime"]
        etag = entry["etag"]
        q_ver = ""
        if query:
            try:
                q_ver = (urllib.parse.parse_qs(query).get("v") or [""])[0].strip()
            except Exception:
                q_ver = ""
        is_immutable = bool(q_ver and q_ver == entry.get("ver"))
        cache_ctrl = "private, max-age=86400, immutable" if is_immutable else "private, no-cache"
        if _etag_matches(self.headers.get("If-None-Match") or "", etag):
            self.send_response(304)
            self.send_header("ETag", etag)
            self.send_header("Cache-Control", cache_ctrl)
            self.send_header("Vary", "Accept-Encoding")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return

        use_gz = self._accepts_gzip() and entry["gz"] is not None
        body = entry["gz"] if use_gz else entry["raw"]
        self.send_response(200)
        self.send_header("Content-Type", mime)
        self.send_header("ETag", etag)
        self.send_header("Cache-Control", cache_ctrl)
        self.send_header("Vary", "Accept-Encoding")
        if use_gz:
            self.send_header("Content-Encoding", "gzip")
        if getattr(self, "_grant_session", False):
            self._grant_session = False
            self.send_header("Set-Cookie", self.session_cookie(session_create()))
            for k, v in self.stale_path_clear_cookies():
                self.send_header(k, v)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self._write_body(body)

    def route_public_profile(self, path: str) -> None:
        """Serve camera-ready Apple .mobileconfig via HMAC-SHA256 dl_token (no cookies/sessions)."""
        if not _profile_rl_allow(self.client_ip()):
            self.send_json({"ok": False, "error": "rate limit exceeded"},
                           status=429, extra_headers=[("Retry-After", str(int(PROFILE_RL_WINDOW)))])
            return
        m = PROFILE_DL_RE.fullmatch(path)
        if not m:
            self.send_error_json(404, "not found")
            return
        resolved = _resolve_public_profile(m.group(1))
        if not resolved:
            self.send_error_json(404, "not found")
            return
        uid, u_name, u_slug, u_path, u_dot_host = resolved
        data = _build_mobileconfig_bytes(uid, u_name, u_path, u_dot_host)
        if not data:
            self.send_error_json(404, "not found")
            return
        safe_slug = _safe_profile_slug(uid, u_slug, u_name)
        self.send_response(200)
        self.send_header("Content-Type", "application/x-apple-aspen-config")
        self.send_header("Content-Disposition", f'attachment; filename="godns-{safe_slug}.mobileconfig"')
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        try:
            self._write_body(data)
        except Exception:
            pass

    # ── API: чтение ─────────────────────────────────────────────────────
    def route_get_api(self, parsed: urllib.parse.ParseResult, path: str) -> None:
        if path == "/api/phone/profile":
            # Открытый маршрут, запертый одноразовым токеном из QR. Отдаёт
            # НЕ JSON, а сам профиль — его скачивает Safari на iPhone.
            q = urllib.parse.parse_qs(parsed.query)
            tok = (q.get("t") or [""])[0]
            data = _profile_token_take(tok) if tok else None
            if not data:
                self.send_error_json(404, "not found")
                return
            self.send_response(200)
            self.send_header("Content-Type", "application/x-apple-aspen-config")
            self.send_header("Content-Disposition",
                             'attachment; filename="godns-doh.mobileconfig"')
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            try:
                self._write_body(data)
            except Exception:
                pass
            return
        if path == "/api/auth/methods":
            def _build_auth_methods() -> dict[str, Any]:
                rec = password_record()
                bot_ok = bool(_bot_token_from_env() and _bot_admin_ids())
                cert, key = cert_paths()
                has_cert = bool(cfg("domain") and cert and key and Path(cert).is_file() and Path(key).is_file())
                return {
                    "password_enabled": bool(rec),
                    "login": password_login(),
                    "bot_enabled": bot_ok,
                    "miniapp_enabled": bool(bot_ok and public_panel_enabled() and has_cert and panel_public_url()),
                    "local_listener": self.is_local_listener(),
                    "trust_tunnel": trust_tunnel_enabled(),
                }
            self.send_ok_cached("auth_methods", _build_auth_methods)
            return
        if path == "/api/appearance":
            self.send_ok(appearance_get())
            return
        if path == "/api/panel/access":
            self.send_ok_cached("panel_access", lambda: panel_access_payload(include_qr=True))
            return
        if path == "/api/users":
            self.send_ok_cached("users", users_payload, ttl=1.5)
            return
        if path == "/api/users/cockpit":
            q = urllib.parse.parse_qs(parsed.query)
            raw_u = (q.get("user") or ["_admin_all"])[0].strip() or "_admin_all"
            raw_w = (q.get("window") or ["24h"])[0].strip().lower() or "24h"
            raw_lim = (q.get("limit") or ["80"])[0].strip() or "80"
            try:
                lim_i = int(raw_lim)
            except ValueError:
                self.send_error_json(400, "invalid limit")
                return
            if not (1 <= lim_i <= 500):
                self.send_error_json(400, "limit must be in 1..500")
                return
            if raw_w not in ("1h", "24h", "7d", "30d"):
                self.send_error_json(400, f"invalid window: {raw_w!r}")
                return
            if not _valid_analytics_user_filter(raw_u):
                self.send_error_json(400, f"invalid user filter: {raw_u!r}")
                return
            try:
                self.send_ok_cached(
                    "users_cockpit",
                    lambda: users_cockpit_payload(user=raw_u, window=raw_w, limit=lim_i),
                    ttl=1.5,
                    subkey=f"{raw_u}|{raw_w}|{lim_i}",
                )
            except ValueError as exc:
                self.send_error_json(400, str(exc))
            return
        if path == "/api/users/connect":
            q = urllib.parse.parse_qs(parsed.query)
            uid = (q.get("id") or ["_admin"])[0].strip() or "_admin"
            try:
                self.send_ok(user_connect_payload(uid, self.headers))
            except KeyError:
                self.send_error_json(404, wt_fb("web_user_not_found"))
            return
        if path == "/api/filters":
            self.send_ok_cached("filters", filters_payload)
            return
        if path == "/api/network":
            self.send_ok_cached("network", network_payload)
            return
        if path == "/api/sni/status":
            self.send_ok_cached("sni_status", sni_status_payload, ttl=1.5)
            return
        if path == "/api/warp/status":
            q = urllib.parse.parse_qs(parsed.query)
            probe_flag = ((q.get("probe") or ["0"])[0] or "").strip().lower() in ("1", "true", "yes")
            self.send_ok(warp_status_payload(probe=probe_flag))
            return
        if path == "/api/cert/list":
            code, out = bridge_data("cert_list", timeout=25)
            payload_cl: dict[str, Any] = {
                "items": [],
                "current_domain": cfg("domain").strip(),
                "current_cert_path": cert_paths()[0],
                "suggested_domain": "",
            }
            if code == 0 and out.strip():
                try:
                    loaded_cl = json.loads(out)
                    if isinstance(loaded_cl, dict):
                        items_cl = loaded_cl.get("items")
                        if isinstance(items_cl, list):
                            for it in items_cl:
                                if isinstance(it, dict) and it.get("source"):
                                    it["source"] = _human_cert_source(str(it["source"]))
                            payload_cl["items"] = items_cl
                        else:
                            payload_cl["items"] = []
                        payload_cl["current_domain"] = str(loaded_cl.get("current_domain") or payload_cl["current_domain"])
                        payload_cl["current_cert_path"] = str(loaded_cl.get("current_cert_path") or payload_cl["current_cert_path"])
                        payload_cl["suggested_domain"] = str(loaded_cl.get("suggested_domain") or "")
                except Exception:
                    pass
            self.send_ok(payload_cl)
            return
        if path == "/api/logs/status":
            self.send_ok(logs_status_payload())
            return
        if path == "/api/logs/stream":
            self._handle_logs_stream(parsed)
            return
        if path == "/api/logs/queries":
            q = urllib.parse.parse_qs(parsed.query)
            raw_bid = (q.get("before_id") or ["0"])[0].strip()
            raw_lim = (q.get("limit") or ["150"])[0].strip()
            try:
                before_id = int(raw_bid) if raw_bid else 0
                limit = int(raw_lim) if raw_lim else 150
            except ValueError:
                self.send_error_json(400, "invalid pagination parameters")
                return
            if before_id < 0 or not (1 <= limit <= 500):
                self.send_error_json(400, "before_id must be >= 0 and limit in 1..500")
                return
            u_f = (q.get("user") or [""])[0]
            ip_f = (q.get("ip") or [""])[0]
            q_f = (q.get("q") or [""])[0]
            dom_f = (q.get("domain") or [""])[0]
            out_f = (q.get("outcome") or [""])[0]
            qt_f = (q.get("qtype") or [""])[0]
            win_f = (q.get("window") or ["live"])[0]
            self.send_ok_cached(
                "logs_queries",
                lambda: query_db().query_logs(
                    user=u_f,
                    ip=ip_f,
                    q=q_f,
                    domain=dom_f,
                    outcome=out_f,
                    qtype=qt_f,
                    window=win_f,
                    before_id=before_id,
                    limit=limit,
                ),
                ttl=1.0,
                subkey=f"{u_f}\0{ip_f}\0{q_f}\0{dom_f}\0{out_f}\0{qt_f}\0{win_f}\0{before_id}\0{limit}",
            )
            return
        if path == "/api/logs/export":
            self._handle_logs_export(parsed)
            return
        if path == "/api/logs/top":
            q = urllib.parse.parse_qs(parsed.query)
            raw_lim = (q.get("limit") or ["50"])[0].strip()
            try:
                limit = int(raw_lim) if raw_lim else 50
            except ValueError:
                self.send_error_json(400, "invalid limit")
                return
            if not (1 <= limit <= 200):
                self.send_error_json(400, "limit must be in 1..200")
                return
            self.send_ok(
                query_db().top_domains(
                    user=(q.get("user") or [""])[0],
                    window=(q.get("window") or ["24h"])[0],
                    outcome=(q.get("outcome") or [""])[0],
                    limit=limit,
                )
            )
            return
        if path == "/api/logs/storage":
            self.send_ok(query_db().storage_status())
            return
        if path == "/api/overview/analytics":
            q = urllib.parse.parse_qs(parsed.query)
            raw_win = (q.get("window") or ["24h"])[0].strip().lower()
            if not raw_win:
                raw_win = "24h"
            if raw_win not in ("1h", "24h", "7d", "30d"):
                self.send_error_json(400, "invalid window; expected 1h, 24h, 7d, or 30d")
                return
            raw_user = (q.get("user") or [""])[0].strip()
            if not _valid_analytics_user_filter(raw_user):
                self.send_error_json(400, "invalid user filter")
                return
            self.send_ok(overview_analytics_payload(window=raw_win, user=raw_user))
            return
        if path == "/api/overview":
            self.send_ok_cached("overview", overview_payload)
        elif path == "/api/cert":
            cert, _key = cert_paths()
            dom = cfg("domain")
            meta = cert_meta(cert)
            self.send_ok({
                "domain": dom,
                "cert_path": cert,
                "days": cert_days_left(cert) if dom else None,
                # Дата, а не только «сколько осталось»: раздел о сертификате
                # обязан называть день, до которого он годен, — иначе
                # оператору нечем свериться с письмом от Let's Encrypt.
                "until": expiry_dates()["cert"] if dom else "",
                "san": meta["san"],
                "issuer": meta["issuer"],
                "renew_hook": renew_hook_state(),
            })
        elif path == "/api/upstreams":
            def _build_upstreams() -> dict[str, Any]:
                with _MEASURE_LOCK:
                    _measure_load_cached_locked()
                    measure = dict(_MEASURE)
                    measured_at = int(_MEASURE_AT)
                    live_rows = [dict(r) for r in _LIVE_UPSTREAMS_ROWS]
                return {
                    "catalog": upstream_catalog(),
                    "current": [i for i in cfg("upstream_ids").split(",") if i.strip()],
                    "policy": cfg("policy", "roundrobin"),
                    "measure": measure,
                    "measured_at": measured_at,
                    "live_rows": live_rows,
                    "custom_max": _custom_max(),
                }
            self.send_ok_cached("upstreams", _build_upstreams)
        elif path == "/api/ports":
            self.send_ok({
                "doh_port": cfg("doh_port"),
                "dot_port": cfg("dot_port", "853"),
                "dot_enabled": cfg("dot_enabled", "no") == "yes",
                "doh_path": cfg("doh_path"),
            })
        elif path == "/api/check":
            self.send_ok({"domain": cfg("domain")})
        elif path == "/api/service":
            def _build_service() -> dict[str, Any]:
                state = service_state()
                show = _systemctl_show("dnsdist", ["MainPID", "ActiveEnterTimestamp"])
                listen = []
                dom = cfg("domain")
                if cfg("doh_port"):
                    listen.append(f"DoH :{cfg('doh_port')}")
                if cfg("dot_enabled", "no") == "yes":
                    listen.append(f"DoT :{cfg('dot_port', '853')}")
                ver = dnsdist_version_cached()
                return {
                    "service": state,
                    "engine": "dnsdist",
                    "engine_version": ver,
                    "main_pid": show.get("MainPID", "") if state == "running" else "",
                    "since": show.get("ActiveEnterTimestamp", "") if state == "running" else "",
                    "listen": listen,
                    "drift": drift(),
                    "domain": dom,
                    "units": _annotate_service_units(service_units()),
                }
            self.send_ok_cached("service", _build_service)
        elif path == "/api/service/config":
            code, text = bridge("show_config", timeout=30)
            # Ключ консоли — секрет: в браузер не отдаём даже админу.
            text = re.sub(r'setKey\("[^"]*"\)', 'setKey("***")', text)
            text = re.sub(r"setKey\('[^']*'\)", "setKey('***')", text)
            self.send_ok({"text": text, "rc": code})
        elif path == "/api/service/logs":
            q = urllib.parse.parse_qs(parsed.query)
            lines = q.get("lines", ["60"])[0]
            if not lines.isdigit() or not (1 <= int(lines) <= 1000):
                lines = "60"
            code, text = bridge("logs", lines, timeout=30)
            self.send_ok({"text": text, "rc": code})
        elif path == "/api/backups/download":
            self._handle_backup_download(parsed)
        elif path == "/api/backups":
            def _build_backups() -> dict[str, Any]:
                code, out = bridge_data("backup_list", timeout=30)
                items = []
                if code == 0:
                    for line in out.splitlines():
                        f = line.split("\t")
                        if len(f) >= 6:
                            items.append({"name": f[0], "version": f[1], "created": f[2],
                                          "domain": f[3], "size": f[4], "encrypted": f[5] == "yes"})
                return {
                    "items": items,
                    "dir": str(BACKUP_DIR),
                    "schedule": cfg("backup_schedule", "off"),
                    # Число берём у самой уборки, а не выдумываем: подпись у
                    # кнопки называет его пользователю, а прибиралось до 10 —
                    # панель говорила «останутся 5» и не сверялась ни с чем.
                    "keep": _backup_keep(),
                }
            self.send_ok_cached("backups", _build_backups)
        elif path == "/api/connect":
            dom = cfg("domain")
            dot_on = cfg("dot_enabled", "no") == "yes"
            self.send_ok({
                "domain": dom,
                "doh_url": doh_url(),
                "dot_enabled": dot_on,
                "dot_addr": (f"{dom}:{cfg('dot_port', '853')}" if (dot_on and dom) else ""),
            })
        elif path == "/api/connect/snippets":
            q = urllib.parse.parse_qs(parsed.query)
            which = q.get("which", ["routers"])[0]
            uid = (q.get("id") or ["_admin"])[0].strip() or "_admin"
            if which not in {"routers", "os", "browsers"}:
                self.send_error_json(400, "unknown snippet set")
                return
            text = _snippet_for_user(which, uid)
            self.send_ok({"text": text, "rc": 0})
        elif path == "/api/connect/qr":
            dom = cfg("domain")
            if not dom:
                self.send_error_json(400, wt("web_no_domain"))
                return
            out: dict[str, Any] = {"domain": dom}
            # Android: системный «Частный DNS» — это DoT, жёстко порт 853.
            dot_on = cfg("dot_enabled", "no") == "yes"
            dot_port = cfg("dot_port", "853")
            if dot_on and dot_port == "853":
                out["android"] = {"state": "ok", "host": dom, "svg": _qr_svg(dom)}
            elif dot_on:
                out["android"] = {"state": "badport", "port": dot_port}
            else:
                out["android"] = {"state": "nodot"}
            # iPhone: профиль отдаём через сам порт панели по одноразовому
            # токену. Профиль генерит тот же код, что в SSH и боте.
            code, ppath = bridge("phone_profile", timeout=30)
            ppath = (ppath or "").strip().splitlines()[-1] if ppath.strip() else ""
            if code == 0 and ppath and os.path.isfile(ppath):
                try:
                    data = open(ppath, "rb").read()
                except OSError:
                    data = b""
                if data:
                    tok = _profile_token_new(data)
                    dl_url = _panel_profile_url(self.headers, dom, tok)
                    admin_tok = _profile_dl_token("_admin", _extract_user_secret("_admin", None))
                    qr_url = _public_profile_download_url(admin_tok)
                    out["ios"] = {
                        "url": dl_url,
                        "download_url": dl_url,
                        "qr_url": qr_url,
                        "svg": _qr_svg(qr_url) if qr_url else "",
                        "qr_hint": "" if qr_url else wt("ui_usr_ios_qr_disabled_hint"),
                    }
            if "ios" not in out:
                out["ios"] = {"error": wt("web_qr_profile_fail")}
            self.send_ok(out)
        elif path == "/api/github":
            q = urllib.parse.parse_qs(parsed.query)
            verify = (q.get("verify") or ["0"])[0].strip() in ("1", "true", "yes")
            if verify:
                self.send_ok(github_status_payload(verify=True))
            else:
                self.send_ok_cached("github", lambda: github_status_payload(verify=False))
        elif path == "/api/update/status":
            self.send_ok_cached(
                "update_status",
                update_status_payload,
                should_cache=lambda d: not (isinstance(d, dict) and bool(d.get("running"))),
            )
        elif path.startswith("/api/jobs/"):
            jid = path[len("/api/jobs/"):]
            j = job_get(jid)
            if not j:
                self.send_error_json(404, "job not found")
                return
            self.send_ok({"state": j["state"], "output": j.get("output", ""), "kind": j["kind"]})
        else:
            self.send_error_json(404, "not found")

    # ── API: действия ───────────────────────────────────────────────────
    def route_post_api(self, parsed: urllib.parse.ParseResult, path: str) -> None:
        # Вход — до общего стража записи не добрался бы никто: эти маршруты
        # уже пропущены guard_request, но X-GoDNS-Admin им тоже нужен?
        # Нет: страницу входа рисуем мы сами, и она шлёт заголовок. Однако
        # требовать его здесь нельзя — заголовок и так стоит, а ломать вход
        # из-за отсутствия свистка глупо. Поэтому auth-маршруты идут первыми.
        if path == "/api/auth/password":
            body = self.read_json_body()
            login = str(body.get("login") or "").strip()
            pwd = str(body.get("password") or "")
            cip = self.client_ip()
            allowed, wait_sec = password_attempt_begin(cip)
            if not allowed:
                mins = max(1, (wait_sec + 59) // 60)
                self.send_json(
                    {"ok": False, "error": wt_fb("web_pwd_locked", mins), "retry_after": wait_sec},
                    status=429,
                )
                return
            ok = password_verify(login, pwd)
            if not ok:
                err_msg = wt_fb("web_pwd_wrong") if password_configured() else wt_fb("web_pwd_not_set")
                self.send_json({"ok": False, "error": err_msg}, status=401)
                return
            password_attempts_clear(cip)
            ttl_key, max_age = parse_login_ttl(body.get("ttl"))
            is_browser_session = max_age is None
            token = session_create(ttl_sec=max_age, browser_session=is_browser_session)
            self.send_json(
                {"ok": True, "ttl": ttl_key, "max_age": max_age},
                extra_headers=[
                    ("Set-Cookie", self.session_cookie(token, max_age=max_age, browser_session=is_browser_session)),
                    *self.stale_path_clear_cookies(),
                ],
            )
            return
        if path == "/api/auth/logout":
            for tok in self.request_sessions():
                session_revoke(tok)
            secure = "" if self.is_local_listener() else "Secure; "
            clear_cookie = f"{SESSION_COOKIE}=; Path=/; Max-Age=0; HttpOnly; {secure}SameSite=Strict"
            self.send_json(
                {"ok": True},
                extra_headers=[("Set-Cookie", clear_cookie), *self.stale_path_clear_cookies()],
            )
            return
        if path == "/api/auth/request":
            ok, message = tfa_request(self.client_ip())
            self.send_json({"ok": ok, "error": None if ok else message,
                            "message": message if ok else None},
                           status=200 if ok else 429)
            return
        if path == "/api/auth/miniapp":
            body = self.read_json_body()
            raw = str(body.get("init_data") or "").strip()
            uid = verify_telegram_init_data(raw) if raw else None
            if not uid:
                self.send_error_json(401, wt("web_sig_bad"))
                return
            # Мини-апп — единственный вход, который ЗНАЕТ хозяина: подпись
            # initData назвала его telegram-id. Записываем в сессию, чтобы
            # исключение этого человека из админов гасило именно её.
            token = session_create(tg_id=uid)
            # SameSite=None + Secure: внутри фрейма Telegram cookie считается
            # сторонней, Strict там не отдаётся. Если браузер режет сторонние
            # cookie вовсе — страница получает ещё и одноразовый билет, а
            # каждый API-запрос из мини-аппа несёт подпись initData заголовком.
            self.send_json(
                {"ok": True, "ticket": ticket_create()},
                extra_headers=[
                    ("Set-Cookie", self.session_cookie(token, samesite="None")),
                    *self.stale_path_clear_cookies(),
                ],
            )
            return
        if path == "/api/auth/verify":
            body = self.read_json_body()
            ok, message = tfa_verify(str(body.get("code", "")))
            if not ok:
                self.send_json({"ok": False, "error": message}, status=401)
                return
            ttl_key, max_age = parse_login_ttl(body.get("ttl"))
            is_browser_session = max_age is None
            token = session_create(ttl_sec=max_age, browser_session=is_browser_session)
            self.send_json(
                {"ok": True, "ttl": ttl_key, "max_age": max_age},
                extra_headers=[
                    ("Set-Cookie", self.session_cookie(token, max_age=max_age, browser_session=is_browser_session)),
                    *self.stale_path_clear_cookies(),
                ],
            )
            return

        if not self.require_write_guard():
            return
        if path == "/api/backups/upload":
            self._handle_backup_upload()
            return
        try:
            body = self.read_json_body()
        except BadRequest as exc:
            self.send_error_json(400, str(exc))
            return

        if path == "/api/cert/rehook":
            code, text = bridge("cert_rehook", timeout=60)
            invalidate_service_cache()
            self._action_result(code, text)
        elif path == "/api/cert/reload":
            code, text = bridge("reload_certs", timeout=60)
            invalidate_all_runtime_caches(include_expiry=True)
            if code == 0:
                schedule_public_listener_sync()
            self._action_result(code, text)
        elif path == "/api/cert/select":
            target = str(body.get("cert_path") or body.get("domain") or "").strip()
            if not target or len(target) > 512 or any(ord(c) < 0x20 or ord(c) == 0x7F for c in target):
                self.send_error_json(400, wt("web_cert_bad_domain"))
                return
            code, text = bridge("cert_select", target, timeout=180)
            invalidate_all_runtime_caches(include_expiry=True)
            if code == 0:
                schedule_public_listener_sync()
            self._action_result(code, text)
        elif path == "/api/cert/issue":
            raw_dom = str(body.get("domain") or "").strip().lower().rstrip(".")
            if (
                not raw_dom
                or len(raw_dom) > 253
                or raw_dom.startswith("*.")
                or not FILTER_TEST_DOMAIN_RE.fullmatch(raw_dom)
            ):
                self.send_error_json(400, wt("web_cert_bad_domain"))
                return
            raw_email = str(body.get("email") or "").strip()
            if raw_email and (
                len(raw_email) > 128
                or not re.fullmatch(r"^[^@\s]+@[^@\s]+\.[A-Za-z]{2,}$", raw_email)
            ):
                self.send_error_json(400, wt("web_cert_bad_email"))
                return

            def issue_worker(dom_val: str = raw_dom, email_val: str = raw_email) -> tuple[str, str]:
                code, text = bridge(
                    "cert_issue",
                    dom_val,
                    timeout=360,
                    env={"GODNS_CERT_EMAIL": email_val},
                )
                invalidate_all_runtime_caches(include_expiry=True)
                if code == 0:
                    schedule_public_listener_sync()
                return ("done" if code == 0 else "failed"), text

            jid = job_try_start("cert_issue", issue_worker)
            if jid is None:
                self.send_error_json(409, wt("web_cert_issue_busy"))
                return
            self.send_ok({"job": jid})
        elif path == "/api/cert/dns-check":
            raw_dom = str(body.get("domain") or "").strip().lower().rstrip(".")
            raw_bip = str(body.get("bind_ip") or "").strip().strip("[]")
            try:
                res_dns = _setup_api().check_domain_dns(_SELF_MOD, raw_dom, bind_ip=raw_bip)
            except BadRequest as exc:
                self.send_error_json(400, str(exc))
                return
            self.send_ok(res_dns)
        elif path == "/api/cert/ip":
            raw_ip = str(body.get("ip") or "").strip().strip("[]")
            if raw_ip:
                try:
                    raw_ip = str(ipaddress.ip_address(raw_ip))
                except ValueError:
                    self.send_error_json(400, "invalid IP address")
                    return
            else:
                cbip = cfg("bind_ip", "").strip().strip("[]")
                cbip6 = cfg("bind_ip6", "").strip().strip("[]")
                if cbip and cbip.lower() not in {"all", "*", "0.0.0.0", "none", "off"}:
                    raw_ip = cbip
                elif cbip.lower() in {"none", "off"} and cbip6 and cbip6.lower() not in {"all", "*", "::", "none", "off"}:
                    raw_ip = cbip6
                else:
                    hips = discover_host_ips()
                    raw_ip = (hips.get("v4") or hips.get("v6") or [""])[0]
            staging_ip = bool(body.get("staging", False))
            ss_fb_ip = bool(body.get("self_signed_fallback", True))

            def ip_cert_worker(target_ip: str = raw_ip, stg: bool = staging_ip, fb: bool = ss_fb_ip) -> tuple[str, str]:
                rc_ip, out_ip = bridge_data(
                    "setup_issue_ip",
                    target_ip,
                    "yes" if stg else "no",
                    "yes" if fb else "no",
                    timeout=180,
                )
                parsed_out: dict[str, Any] = {}
                if out_ip and out_ip.strip():
                    for line in reversed(out_ip.strip().splitlines()):
                        s_l = line.strip()
                        if s_l.startswith("{") and s_l.endswith("}"):
                            try:
                                cand = json.loads(s_l)
                                if isinstance(cand, dict):
                                    parsed_out = cand
                                    break
                            except ValueError:
                                pass
                if rc_ip == 0 and parsed_out.get("ok"):
                    cert_doc = parsed_out.get("cert") if isinstance(parsed_out.get("cert"), dict) else {}
                    cert_p = str(cert_doc.get("fullchain") or parsed_out.get("fullchain") or (_tls_ip_dir() / "current" / "fullchain.pem"))
                    key_p = str(cert_doc.get("privkey") or parsed_out.get("privkey") or (_tls_ip_dir() / "current" / "privkey.pem"))
                    chosen_ip = str(cert_doc.get("ip") or parsed_out.get("ip") or target_ip)
                    prev_cfg = {
                        k: cfg(k, "")
                        for k in ("cert_mode", "cert_host", "domain", "cert_path", "key_path", "cert_source")
                    }
                    save_config_updates({
                        "cert_mode": "ip",
                        "cert_host": chosen_ip,
                        "domain": "",
                        "cert_path": cert_p,
                        "key_path": key_p,
                        "cert_source": "Let's Encrypt IP (shortlived)",
                    })
                    rc_rs, out_rs = bridge("apply", timeout=180)
                    if rc_rs != 0:
                        save_config_updates(prev_cfg)
                    invalidate_all_runtime_caches(include_expiry=True)
                    schedule_public_listener_sync()
                    refresh_public_tls()
                    msg_ok = str(parsed_out.get("text") or f"IP certificate active for {chosen_ip}")
                    if rc_rs != 0 and out_rs:
                        msg_ok = f"{msg_ok}\n{out_rs}"
                    return ("done" if rc_rs == 0 else "failed"), msg_ok
                invalidate_all_runtime_caches(include_expiry=True)
                refresh_public_tls()
                return "failed", str(parsed_out.get("text") or parsed_out.get("reason") or out_ip or "ip_cert_failed")

            jid = job_try_start("cert_ip", ip_cert_worker)
            if jid is None:
                self.send_error_json(409, wt("web_cert_issue_busy"))
                return
            self.send_ok({"job": jid})
        elif path == "/api/upstreams":
            ids = body.get("ids")
            policy = str(body.get("policy") or "roundrobin")
            if not isinstance(ids, list) or not ids:
                self.send_error_json(400, wt("web_ups_none"))
                return
            if policy not in POLICY_KEYS:
                self.send_error_json(400, wt("web_pol_unknown"))
                return
            catalog = {c["id"]: c for c in upstream_catalog()}
            clean = []
            for i in ids:
                i = str(i).strip()
                if i not in catalog:
                    self.send_error_json(400, wt("web_ups_unknown", i))
                    return
                # ГРАБЛИ: провайдер, которому нужен ID профиля (NextDNS),
                # проходил проверку, а движок его молча отбрасывал —
                clean.append(i)
            code, text = bridge("set_upstreams", ",".join(clean), policy, timeout=240)
            invalidate_all_runtime_caches()
            self._action_result(code, text)
        elif path == "/api/upstreams/measure":

            def worker() -> tuple[str, str]:
                global _MEASURE_AT, _MEASURE_LOADED
                code, out = bridge_data("bench", timeout=420)
                if code != 0 or not out.strip():
                    return "failed", wt("web_bench_failed")
                parsed_res = parse_bench_json(out)
                if not parsed_res:
                    return "failed", wt("web_bench_empty")
                ts_now = int(time.time())
                with _MEASURE_LOCK:
                    _MEASURE.clear()
                    _MEASURE.update(parsed_res)
                    _MEASURE_AT = ts_now
                    _MEASURE_LOADED = True
                _measure_save_disk(parsed_res, ts_now)
                bump_api_mutation_gen()
                okc = sum(1 for r in parsed_res.values() if r.get("warm") is not None)
                return "done", wt("web_bench_summary", len(parsed_res), okc)

            jid = job_try_start("bench", worker)
            if jid is None:
                self.send_error_json(409, wt("web_bench_busy"))
                return
            self.send_ok({"job": jid})
        elif path == "/api/upstreams/report":
            code, text = bridge("upstream_report", timeout=60)
            if code == 0:
                clean_out = strip_ansi(text)
                rows = _parse_upstream_report_rows(clean_out)
                if rows:
                    with _MEASURE_LOCK:
                        _LIVE_UPSTREAMS_ROWS[:] = [dict(r) for r in rows]
                self.send_ok({"output": clean_out, "rows": rows, "rc": 0})
            else:
                self._action_result(code, text)
        elif path == "/api/upstreams/custom/probe":
            # Живая проба кандидата ДО записи — тот же шаг, что в SSH.
            # ok:false (rc 3) — результат, а не HTTP-ошибка; needs_ack (rc 4) —
            # открытый DNS к публичному адресу без подтверждения: пробы не
            # было, ни один пакет не ушёл. Путь DoH — окружением, не argv.
            proto, host, port, cu_path = _cu_fields(body)
            ack = parse_flag(body.get("ack_plain", False))
            if ack is None:
                self.send_error_json(400, wt("web_flag_bad_field", "ack_plain"))
                return
            if not _PROBE_LOCK.acquire(blocking=False):
                self.send_error_json(409, wt("web_cu_probe_busy"))
                return
            try:
                code, text = bridge("custom_probe", proto, host, port, "yes" if ack else "no",
                                    timeout=60, env={"GODNS_CUSTOM_PATH": cu_path})
            finally:
                _PROBE_LOCK.release()
            kv, out = _kv_lines(text)
            if code not in (0, 3, 4):
                self._action_result(code, out)
                return
            private = kv.get("private")
            self.send_ok({
                "ok": code == 0,
                "needs_ack": code == 4,
                "ip": kv.get("ip", ""),
                "sni": kv.get("sni", ""),
                "port": kv.get("port", port),
                "private": None if private not in ("yes", "no") else private == "yes",
                "latency": kv.get("latency", ""),
                "output": out,
            })
        elif path == "/api/upstreams/custom":
            proto, host, port, cu_path = _cu_fields(body)
            name_raw = body.get("name")
            name = "" if name_raw is None else str(name_raw).strip()
            if name and not CU_NAME_RE.match(name):
                self.send_error_json(400, wt("web_cu_bad_name"))
                return
            enable = parse_flag(body.get("enable", False))
            ack = parse_flag(body.get("ack_plain", False))
            if enable is None or ack is None:
                self.send_error_json(400, wt("web_flag_bad_field", "enable / ack_plain"))
                return
            try:
                code, text = bridge("custom_add", proto, host, port, name,
                                    "yes" if enable else "no", "yes" if ack else "no",
                                    timeout=240, env={"GODNS_CUSTOM_PATH": cu_path})
            finally:
                # После ЛЮБОГО исхода: даже отказ мог случиться после записи.
                _catalog_invalidate()
                invalidate_all_runtime_caches()
            kv, out = _kv_lines(text)
            if code != 0:
                self._action_result(code, out)
                return
            self.send_ok({"id": kv.get("id", ""), "output": out})
        elif path == "/api/upstreams/custom/remove":
            # POST, не DELETE: сервер маршрутизирует только GET/POST.
            # Слово проверяется ПЕРВЫМ — как у /api/backups/restore.
            if not confirm_ok("custom_remove", body.get("confirm")):
                self.send_error_json(400, wt("web_need_confirm", confirm_word("custom_remove")))
                return
            cid_raw = body.get("id")
            cid = "" if cid_raw is None else str(cid_raw).strip()
            if not CU_ID_RE.match(cid):
                self.send_error_json(400, wt("web_cu_bad_id"))
                return
            try:
                code, text = bridge("custom_remove", cid, timeout=240)
            finally:
                _catalog_invalidate()
                invalidate_all_runtime_caches()
            if code == 0:
                # Замер удалённой записи забываем; при отказе (единственный
                # в наборе) запись остаётся, и её задержка — тоже.
                with _MEASURE_LOCK:
                    _MEASURE.pop(cid, None)
            self._action_result(code, text)
        elif path == "/api/ports":
            doh = str(body.get("doh_port") or "").strip()
            dot = str(body.get("dot_port") or "").strip()
            for name, val in (("DoH", doh), ("DoT", dot)):
                if not val.isdigit() or not (1 <= int(val) <= 65535):
                    self.send_error_json(400, wt("web_port_range", name))
                    return
            code, text = bridge("set_ports", doh, dot, timeout=240)
            invalidate_all_runtime_caches()
            self._action_result(code, text)
        elif path == "/api/ports/dot":
            enabled = parse_flag(body.get("enabled"))
            if enabled is None:
                self.send_error_json(400, wt("web_flag_bad"))
                return
            if not enabled and not confirm_ok("dot_off", body.get("confirm")):
                self.send_error_json(400, wt("web_need_confirm", confirm_word("dot_off")))
                return
            code, text = bridge("set_dot", "yes" if enabled else "no", timeout=240)
            invalidate_all_runtime_caches()
            self._action_result(code, text)
        elif path == "/api/path/rotate":
            if not confirm_ok("rotate", body.get("confirm")):
                self.send_error_json(400, wt("web_need_confirm", confirm_word("rotate")))
                return
            code, text = bridge("rotate_path", timeout=240)
            invalidate_all_runtime_caches()
            self._action_result(code, text)
        elif path in {"/api/check/quick", "/api/check/full", "/api/check/leak", "/api/check/external"}:
            kind = path.rsplit("/", 1)[1]
            if kind == "external" and not confirm_ok("external", body.get("confirm")):
                self.send_error_json(400, wt("web_need_agree", confirm_word("external")))
                return
            action = {"quick": "check_quick", "full": "check_full",
                      "leak": "check_leak", "external": "check_external"}[kind]
            timeout = 420 if kind in {"full", "leak"} else 180

            def worker(action: str = action, timeout: int = timeout) -> tuple[str, str]:
                code, text = bridge(action, timeout=timeout)
                return ("done" if code == 0 else "failed"), text

            jid = job_try_start("check", worker)
            if jid is None:
                self.send_error_json(409, wt("web_check_busy"))
                return
            self.send_ok({"job": jid})
        elif path == "/api/service/restart":
            code, text = bridge("service_restart", timeout=240)
            invalidate_all_runtime_caches()
            self._action_result(code, text)
        elif path == "/api/backups/create":
            label = str(body.get("label") or "").strip()
            # Хотя бы одна буква или цифра: «..» проходило прежнюю проверку
            # и давало копию с бессмысленным именем. Обхода пути тут нет
            # (слэш запрещён, а восстановление режет `..` отдельно) — это
            # про читаемость имён, по которым потом выбирают, что
            # разворачивать.
            if label and not re.match(r"^(?=.*[A-Za-z0-9])[A-Za-z0-9._-]{1,40}$", label):
                self.send_error_json(400, wt("web_label_bad"))
                return
            code, text = bridge("backup_create", *( [label] if label else [] ), timeout=180)
            self._action_result(code, text)
        elif path == "/api/backups/restore":
            name = str(body.get("name") or "").strip()
            if not confirm_ok("restore", body.get("confirm")):
                self.send_error_json(400, wt("web_need_confirm", confirm_word("restore")))
                return
            if not re.match(r"^[A-Za-z0-9._-]+\.tar\.gz(\.enc)?$", name):
                self.send_error_json(400, wt("web_backup_name_bad"))
                return
            code, text = bridge("backup_restore", name, timeout=300)
            invalidate_all_runtime_caches(include_expiry=True)
            if code == 0:
                schedule_public_listener_sync()
            self._action_result(code, text)
        elif path == "/api/backups/prune":
            if not confirm_ok("prune", body.get("confirm")):
                self.send_error_json(400, wt("web_need_confirm", confirm_word("prune")))
                return
            code, text = bridge("backup_prune", timeout=120)
            self._action_result(code, text)
        elif path == "/api/backups/schedule":
            freq = str(body.get("freq") or "")
            if freq not in {"daily", "weekly", "monthly", "off"}:
                self.send_error_json(400, "freq: daily|weekly|monthly|off")
                return
            code, text = bridge("backup_schedule_set", freq, timeout=60)
            invalidate_config_cache()
            self._action_result(code, text)
        elif path == "/api/appearance":
            saved = appearance_write(body)
            self.send_ok(saved)
        elif path == "/api/panel/password":
            rec = password_record()
            raw_login = body.get("login")
            login = (
                password_login()
                if raw_login is None or str(raw_login).strip() == ""
                else str(raw_login).strip()
            )
            if not PASSWORD_LOGIN_RE.fullmatch(login):
                self.send_error_json(400, wt_fb("web_pwd_bad_login"))
                return
            new_pwd_raw = body.get("new_password")
            if not isinstance(new_pwd_raw, str):
                self.send_error_json(400, wt_fb("web_pwd_len", PASSWORD_MIN_LEN, PASSWORD_MAX_LEN))
                return
            if bool(rec) and not self.is_local_listener():
                cur_pwd = str(body.get("current_password") or "")
                if not cur_pwd or not password_verify(rec["login"], cur_pwd):
                    self.send_error_json(403, wt_fb("web_pwd_current_wrong"))
                    return
            saved = password_set(login, new_pwd_raw)
            try:
                _config_set_many({"webui_login": saved["login"], "webui_password_pending": "no"})
            except OSError:
                pass
            new_session = session_create()
            self.send_json(
                {"ok": True, "data": {"login": saved["login"], "updated": saved["updated"]}},
                extra_headers=[
                    ("Set-Cookie", self.session_cookie(new_session)),
                    *self.stale_path_clear_cookies(),
                ],
            )
        elif path == "/api/panel/access":
            pub_val = parse_flag(body["public_enabled"]) if "public_enabled" in body else public_panel_enabled()
            trust_val = parse_flag(body["trust_tunnel"]) if "trust_tunnel" in body else trust_tunnel_enabled()
            if pub_val is None or trust_val is None:
                self.send_error_json(400, wt("web_flag_bad"))
                return
            code, text = bridge(
                "panel_set_access",
                "yes" if pub_val else "no",
                "yes" if trust_val else "no",
                timeout=60,
            )
            invalidate_config_cache()
            if code != 0:
                self._action_result(code, text)
                return
            self.send_ok({
                "public_enabled": public_panel_enabled(),
                "trust_tunnel": trust_tunnel_enabled(),
                "output": text,
            })
            schedule_public_listener_sync()
        elif path == "/api/panel/rotate-path":
            if not confirm_ok("rotate", body.get("confirm")):
                self.send_error_json(400, wt("web_need_confirm", confirm_word("rotate")))
                return
            code, text = bridge("panel_rotate_path", timeout=60)
            invalidate_config_cache()
            if code != 0:
                self._action_result(code, text)
                return
            self.send_ok({
                "webui_path": cfg("webui_path").strip("/"),
                "public_url": panel_public_url(),
                "output": text,
            })
        elif path == "/api/users":
            name = re.sub(r"[\x00-\x1f\x7f]", "", str(body.get("name") or "")).strip()
            if not name or len(name) > 64:
                self.send_error_json(400, wt_fb("web_user_bad_name"))
                return
            fmode = str(body.get("filter_mode") or "global").strip()
            if fmode not in FILTER_MODES:
                self.send_error_json(400, wt_fb("web_user_bad_filter"))
                return
            note = re.sub(r"[\x00-\x1f\x7f]", "", str(body.get("note") or "")).strip()
            if len(note) > 160:
                self.send_error_json(400, wt_fb("web_user_bad_note"))
                return
            tok = str(body.get("token") or "").strip()
            if tok and not USER_TOKEN_RE.fullmatch(tok):
                self.send_error_json(400, wt_fb("web_user_bad_token"))
                return
            add_env: dict[str, str] = {"GODNS_USER_TOKEN": tok}
            if "sni_enabled" in body and body["sni_enabled"] is not None:
                if not isinstance(body["sni_enabled"], bool):
                    self.send_error_json(400, "sni_enabled must be a boolean")
                    return
                add_env["GODNS_USER_SNI_ENABLED"] = "yes" if body["sni_enabled"] else "no"
            code, text = bridge(
                "user_add",
                name,
                fmode,
                note,
                timeout=120,
                env=add_env,
            )
            invalidate_config_cache()
            invalidate_drift_cache()
            invalidate_snippets_cache()
            _invalidate_querydb_users(flush_sni=True)
            kv, out = _kv_lines(text)
            if code != 0:
                self._action_result(code, out or text)
                return
            uid = kv.get("id", "")
            user_obj = _fetch_single_user(uid) if uid else None
            self.send_ok({"user": user_obj, "output": out})
        elif path == "/api/users/update":
            uid = str(body.get("id") or "").strip()
            if not USER_ID_RE.fullmatch(uid):
                self.send_error_json(400, wt_fb("web_user_bad_id"))
                return
            name = re.sub(r"[\x00-\x1f\x7f]", "", str(body.get("name") or "")).strip()
            if not name or len(name) > 64:
                self.send_error_json(400, wt_fb("web_user_bad_name"))
                return
            fmode = str(body.get("filter_mode") or "global").strip()
            if fmode not in FILTER_MODES:
                self.send_error_json(400, wt_fb("web_user_bad_filter"))
                return
            note = re.sub(r"[\x00-\x1f\x7f]", "", str(body.get("note") or "")).strip()
            if len(note) > 160:
                self.send_error_json(400, wt_fb("web_user_bad_note"))
                return
            upd_env: dict[str, str] | None = None
            if "sni_enabled" in body and body["sni_enabled"] is not None:
                if not isinstance(body["sni_enabled"], bool):
                    self.send_error_json(400, "sni_enabled must be a boolean")
                    return
                upd_env = {"GODNS_USER_SNI_ENABLED": "yes" if body["sni_enabled"] else "no"}
            code, text = bridge("user_update", uid, name, fmode, note, timeout=120, env=upd_env)
            invalidate_config_cache()
            invalidate_drift_cache()
            invalidate_snippets_cache()
            _invalidate_querydb_users(flush_sni=True)
            if code != 0:
                self._action_result(code, text)
                return
            self.send_ok({"user": _fetch_single_user(uid), "output": text})
        elif path == "/api/users/sni":
            st_usni, res_usni = _users_toggle_sni(body)
            self.send_json(res_usni, status=st_usni)
        elif path == "/api/users/toggle":
            uid = str(body.get("id") or "").strip()
            if not USER_ID_RE.fullmatch(uid):
                self.send_error_json(400, wt_fb("web_user_bad_id"))
                return
            enabled = parse_flag(body.get("enabled"))
            if enabled is None:
                self.send_error_json(400, wt("web_flag_bad"))
                return
            code, text = bridge("user_toggle", uid, "yes" if enabled else "no", timeout=120)
            invalidate_config_cache()
            invalidate_drift_cache()
            invalidate_snippets_cache()
            _invalidate_querydb_users(flush_sni=True)
            if code != 0:
                self._action_result(code, text)
                return
            self.send_ok({"user": _fetch_single_user(uid), "output": text})
        elif path == "/api/users/rotate":
            if not confirm_ok("rotate", body.get("confirm")):
                self.send_error_json(400, wt("web_need_confirm", confirm_word("rotate")))
                return
            uid = str(body.get("id") or "").strip()
            if not USER_ID_RE.fullmatch(uid):
                self.send_error_json(400, wt_fb("web_user_bad_id"))
                return
            tok = str(body.get("token") or "").strip()
            if tok and not USER_TOKEN_RE.fullmatch(tok):
                self.send_error_json(400, wt_fb("web_user_bad_token"))
                return
            code, text = bridge("user_rotate", uid, timeout=120, env={"GODNS_USER_TOKEN": tok})
            invalidate_config_cache()
            invalidate_drift_cache()
            invalidate_snippets_cache()
            _invalidate_querydb_users(flush_sni=True)
            if code != 0:
                self._action_result(code, text)
                return
            self.send_ok({"user": _fetch_single_user(uid), "output": text})
        elif path == "/api/users/remove":
            uid = str(body.get("id") or "").strip()
            if not USER_ID_RE.fullmatch(uid):
                self.send_error_json(400, wt_fb("web_user_bad_id"))
                return
            existing = _fetch_single_user(uid)
            expected_name = existing["name"] if existing else ""
            conf_raw = str(body.get("confirm") or "").strip()
            if not (confirm_ok("custom_remove", conf_raw) or (expected_name and conf_raw == expected_name)):
                self.send_error_json(400, wt("web_need_confirm", expected_name or confirm_word("custom_remove")))
                return
            code, text = bridge("user_remove", uid, timeout=120)
            invalidate_config_cache()
            invalidate_drift_cache()
            invalidate_snippets_cache()
            _invalidate_querydb_users(flush_sni=True)
            self._action_result(code, text)
        elif path == "/api/filters/settings":
            en_arg = ""
            if "enabled" in body and body["enabled"] is not None:
                en_val = parse_flag(body["enabled"])
                if en_val is None:
                    self.send_error_json(400, wt("web_flag_bad"))
                    return
                en_arg = "yes" if en_val else "no"
            act_arg = ""
            if "action" in body and body["action"] is not None:
                act_arg = str(body["action"]).strip().lower()
                if act_arg not in FILTER_ACTIONS:
                    self.send_error_json(400, wt_fb("web_filters_bad_action"))
                    return
            sched_arg = ""
            if "schedule" in body and body["schedule"] is not None:
                sched_arg = str(body["schedule"]).strip().lower()
                if sched_arg not in FILTER_SCHEDULES:
                    self.send_error_json(400, wt_fb("web_filters_bad_schedule"))
                    return
            if not en_arg and not act_arg and not sched_arg:
                self.send_error_json(400, wt("web_flag_bad"))
                return
            code, text = bridge("filters_settings", en_arg, act_arg, sched_arg, timeout=120)
            invalidate_all_runtime_caches()
            self._action_result(code, text)
        elif path == "/api/filters/source/toggle":
            sid = str(body.get("id") or "").strip()
            if not FILTER_SOURCE_ID_RE.fullmatch(sid):
                self.send_error_json(400, wt_fb("web_filters_bad_id"))
                return
            enabled = parse_flag(body.get("enabled"))
            if enabled is None:
                self.send_error_json(400, wt("web_flag_bad"))
                return
            needs_download = bool(enabled and not (FILTERS_ETC / "lists" / f"{sid}.raw").is_file())
            if needs_download:
                def toggle_worker(target_sid: str = sid) -> tuple[str, str]:
                    rc, txt = bridge("filters_source_toggle", target_sid, "yes", timeout=300)
                    invalidate_all_runtime_caches()
                    return ("done" if rc == 0 else "failed"), txt

                jid = job_try_start("filters_sync", toggle_worker)
                if jid is None:
                    self.send_error_json(409, wt_fb("web_filters_sync_busy"))
                    return
                self.send_ok({"job": jid})
                return
            code, text = bridge("filters_source_toggle", sid, "yes" if enabled else "no", timeout=120)
            invalidate_all_runtime_caches()
            self._action_result(code, text)
        elif path == "/api/filters/source/add":
            name = re.sub(r"[\x00-\x1f\x7f]", "", str(body.get("name") or "")).strip()
            if not name or len(name) > 80:
                self.send_error_json(400, wt_fb("web_filters_bad_name"))
                return
            url = _validate_https_filter_url(str(body.get("url") or ""))
            enable = parse_flag(body.get("enable", True))
            if enable is None:
                self.send_error_json(400, wt("web_flag_bad_field", "enable"))
                return
            if enable:
                def add_worker(nm: str = name, raw_u: str = url) -> tuple[str, str]:
                    rc, txt = bridge(
                        "filters_source_add",
                        nm,
                        "yes",
                        timeout=300,
                        env={"GODNS_FILTER_URL": raw_u},
                    )
                    invalidate_all_runtime_caches()
                    _kv, out_t = _kv_lines(txt)
                    return ("done" if rc == 0 else "failed"), (out_t or txt)

                jid = job_try_start("filters_sync", add_worker)
                if jid is None:
                    self.send_error_json(409, wt_fb("web_filters_sync_busy"))
                    return
                self.send_ok({"job": jid})
                return
            code, text = bridge(
                "filters_source_add",
                name,
                "no",
                timeout=120,
                env={"GODNS_FILTER_URL": url},
            )
            invalidate_all_runtime_caches()
            kv, out = _kv_lines(text)
            if code != 0:
                self._action_result(code, out or text)
                return
            self.send_ok({"id": kv.get("id", ""), "output": out})
        elif path == "/api/filters/source/remove":
            if not confirm_ok("custom_remove", body.get("confirm")):
                self.send_error_json(400, wt("web_need_confirm", confirm_word("custom_remove")))
                return
            sid = str(body.get("id") or "").strip()
            if not FILTER_SOURCE_ID_RE.fullmatch(sid):
                self.send_error_json(400, wt_fb("web_filters_bad_id"))
                return
            if sid in FILTER_PRESET_IDS:
                self.send_error_json(400, wt_fb("web_filters_preset_keep"))
                return
            code, text = bridge("filters_source_remove", sid, timeout=120)
            invalidate_all_runtime_caches()
            self._action_result(code, text)
        elif path == "/api/filters/custom":
            rules_raw = body.get("rules")
            if not isinstance(rules_raw, str) or "\x00" in rules_raw or len(rules_raw.encode("utf-8", "replace")) > 5 * 1024 * 1024:
                self.send_error_json(400, wt_fb("web_filters_bad_rules"))
                return
            fd, tmp_rules = tempfile.mkstemp(prefix=".godns-rules.")
            try:
                os.chmod(tmp_rules, 0o600)
                with os.fdopen(fd, "w", encoding="utf-8") as fh:
                    fh.write(rules_raw)
                code, text = bridge(
                    "filters_custom_set",
                    timeout=120,
                    env={"GODNS_FILTER_RULES_FILE": tmp_rules},
                )
            finally:
                try:
                    os.unlink(tmp_rules)
                except OSError:
                    pass
            invalidate_all_runtime_caches()
            self._action_result(code, text)
        elif path == "/api/filters/sync":
            sid = str(body.get("id") or "").strip()
            if sid and not FILTER_SOURCE_ID_RE.fullmatch(sid):
                self.send_error_json(400, wt_fb("web_filters_bad_id"))
                return

            def sync_worker(target_sid: str = sid) -> tuple[str, str]:
                args = (target_sid,) if target_sid else ()
                rc, txt = bridge("filters_sync", *args, timeout=300)
                invalidate_all_runtime_caches()
                return ("done" if rc == 0 else "failed"), txt

            jid = job_try_start("filters_sync", sync_worker)
            if jid is None:
                self.send_error_json(409, wt_fb("web_filters_sync_busy"))
                return
            self.send_ok({"job": jid})
        elif path == "/api/filters/test":
            raw_dom = str(body.get("domain") or "").strip()
            m_hosts = re.match(r"^(?:0\.0\.0\.0|127\.0\.0\.1|::1|::0|::)\s+(\S+)", raw_dom)
            if m_hosts:
                raw_dom = m_hosts.group(1)
            raw_dom = re.sub(r"^@@", "", raw_dom)
            raw_dom = re.sub(r"^\|\|?", "", raw_dom)
            raw_dom = re.sub(r"^[a-zA-Z][a-zA-Z0-9+.-]*://", "", raw_dom)
            raw_dom = re.split(r"[/^$?#]", raw_dom, maxsplit=1)[0]
            if "@" in raw_dom:
                raw_dom = raw_dom.rsplit("@", 1)[-1]
            if raw_dom.count(":") == 1:
                raw_dom = raw_dom.split(":", 1)[0]
            raw_dom = re.sub(r"^\*\.", "", raw_dom).rstrip(".").lower()
            if not raw_dom or len(raw_dom) > 253 or not FILTER_TEST_DOMAIN_RE.fullmatch(raw_dom):
                self.send_error_json(400, wt_fb("web_filters_bad_domain"))
                return
            code, out = bridge_data("filters_test", raw_dom, timeout=20)
            if code != 0 or not out.strip():
                self.send_error_json(400, wt_fb("web_filters_bad_domain"))
                return
            try:
                res = json.loads(out)
            except Exception:
                self.send_error_json(502, wt("web_action_rc", code))
                return
            self.send_ok(res)
        elif path == "/api/network/save":
            st_ns, res_ns, wb_changed = _network_atomic_save(body)
            self.send_json(res_ns, status=st_ns)
            if st_ns == 200 and wb_changed:
                schedule_public_listener_sync()
        elif path == "/api/network/bind":
            raw_bip = str(body.get("bind_ip") or "").strip().strip("[]")
            raw_bip6 = str(body.get("bind_ip6") or "").strip().strip("[]")
            raw_wbip = str(body.get("webui_bind_ip") or "").strip().strip("[]")
            raw_doh = str(body.get("doh_port") if body.get("doh_port") is not None else cfg("doh_port", "443")).strip()

            if raw_bip.lower() in {"", "all", "*", "0.0.0.0"}:
                bip = ""
            elif raw_bip.lower() in {"none", "off"}:
                bip = "none"
            else:
                try:
                    bip = str(ipaddress.IPv4Address(raw_bip))
                except ValueError:
                    try:
                        v6_legacy = str(ipaddress.IPv6Address(raw_bip))
                        if not raw_bip6:
                            bip = "none"
                            raw_bip6 = v6_legacy
                        else:
                            self.send_error_json(400, wt_fb("web_bind_bad_ip", raw_bip))
                            return
                    except ValueError:
                        self.send_error_json(400, wt_fb("web_bind_bad_ip", raw_bip))
                        return

            if raw_bip6 == "":
                bip6 = ""
            elif raw_bip6.lower() in {"none", "off"}:
                bip6 = "none"
            elif raw_bip6.lower() in {"all", "*", "::"}:
                bip6 = "all"
            else:
                try:
                    bip6 = str(ipaddress.IPv6Address(raw_bip6))
                except ValueError:
                    self.send_error_json(400, wt_fb("web_bind_bad_ip", raw_bip6))
                    return

            if bip == "none" and bip6 in {"", "none"}:
                self.send_error_json(400, wt("web_bind_both_none"))
                return

            wbip_check = ""
            if raw_wbip == "":
                wbip = ""
            elif raw_wbip.lower() in {"all", "*", "0.0.0.0", "::"}:
                wbip = "all"
            else:
                try:
                    wbip = str(ipaddress.ip_address(raw_wbip))
                    wbip_check = wbip
                except ValueError:
                    self.send_error_json(400, wt_fb("web_bind_bad_ip", raw_wbip))
                    return

            if not raw_doh.isdigit() or not (1 <= int(raw_doh) <= 65535):
                self.send_error_json(400, wt("web_port_range", "DoH"))
                return
            if raw_doh == cfg("dot_port", "853").strip():
                self.send_error_json(400, wt_fb("web_bind_ports_equal"))
                return

            _validate_host_bind_ips(
                [ip for ip in (bip, bip6, wbip_check) if ip and ip not in {"none", "all"}]
            )
            code, text = bridge("set_bind", bip if bip else "all", bip6, wbip, raw_doh, timeout=240)
            invalidate_all_runtime_caches()
            self._action_result(code, text)
            if code == 0:
                schedule_public_listener_sync()
        elif path == "/api/network/ratelimit":
            raw_qps = body.get("qps")
            if isinstance(raw_qps, bool):
                self.send_error_json(400, wt_fb("web_ratelimit_range"))
                return
            try:
                qps = int(str(raw_qps).strip()) if isinstance(raw_qps, str) else int(raw_qps)
            except (TypeError, ValueError):
                self.send_error_json(400, wt_fb("web_ratelimit_range"))
                return
            if not (0 <= qps <= 100000):
                self.send_error_json(400, wt_fb("web_ratelimit_range"))
                return
            code, text = bridge("set_ratelimit", str(qps), timeout=120)
            invalidate_all_runtime_caches()
            self._action_result(code, text)
        elif path == "/api/logs/querylog":
            enabled = parse_flag(body.get("enabled"))
            if enabled is None:
                self.send_error_json(400, wt("web_flag_bad"))
                return
            code, text = bridge("set_querylog", "yes" if enabled else "no", timeout=60)
            invalidate_logs_status_cache()
            self._action_result(code, text)
        elif path == "/api/logs/sweep":
            code, text = bridge("logs_sweep", timeout=120)
            invalidate_logs_status_cache()
            self._action_result(code, text)
        elif path == "/api/logs/storage":
            has_mb = "max_mb" in body and body["max_mb"] is not None
            has_live = "live_enabled" in body and body["live_enabled"] is not None
            if not has_mb and not has_live:
                self.send_error_json(400, "max_mb or live_enabled is required")
                return
            updates: dict[str, Any] = {}
            new_mb: int | None = None
            new_live: bool | None = None
            if has_mb:
                raw_mb = body["max_mb"]
                if isinstance(raw_mb, bool):
                    self.send_error_json(400, "max_mb must be 0 or 64..102400")
                    return
                try:
                    new_mb = int(str(raw_mb).strip()) if isinstance(raw_mb, str) else int(raw_mb)
                except (TypeError, ValueError):
                    self.send_error_json(400, "max_mb must be 0 or 64..102400")
                    return
                if not (new_mb == 0 or (64 <= new_mb <= 102400)):
                    self.send_error_json(400, "max_mb must be 0 or 64..102400")
                    return
                updates["querylog_max_mb"] = str(new_mb)
            if has_live:
                parsed_live = parse_flag(body["live_enabled"])
                if parsed_live is None:
                    self.send_error_json(400, wt("web_flag_bad"))
                    return
                new_live = parsed_live
                updates["querylog_live"] = "yes" if parsed_live else "no"
            _config_set_many(updates)
            qdb = query_db()
            qdb.set_config(max_mb=new_mb, live_enabled=new_live)
            invalidate_logs_status_cache()
            self.send_ok(qdb.storage_status())
        elif path == "/api/logs/clear":
            qdb = query_db()
            qdb.clear()
            invalidate_logs_status_cache()
            self.send_ok(qdb.storage_status())
        elif path == "/api/sni/config":
            st_sni, res_sni = _sni_apply_config_update(body)
            self.send_json(res_sni, status=st_sni)
        elif path == "/api/sni/lists/sync":
            st_xl, res_xl = _sni_sync_external_lists(body)
            self.send_json(res_xl, status=st_xl)
        elif path == "/api/sni/devices/toggle":
            st_sd, res_sd = _sni_toggle_device_block(body)
            self.send_json(res_sd, status=st_sd)
        elif path == "/api/sni/devices/prune":
            st_pr, res_pr = _sni_prune_devices_payload(body)
            self.send_json(res_pr, status=st_pr)
        elif path == "/api/sni/test":
            st_t, res_t = _sni_test_payload(body)
            self.send_json(res_t, status=st_t)
        elif path == "/api/sni/gemini-geo":
            st_g, res_g = _sni_gemini_geo_payload(body)
            self.send_json(res_g, status=st_g)
        elif path == "/api/warp/setup":
            raw_pk = body.get("plus_key")
            plus_key = ""
            if raw_pk is not None:
                if not isinstance(raw_pk, str):
                    self.send_json({"ok": False, "error": "plus_key must be a string", "last_reason": "bad-format"}, status=400)
                    return
                plus_key = raw_pk.strip()
                if plus_key and not warp_is_valid_plus_key(plus_key):
                    self.send_json({"ok": False, "error": "invalid WARP+ license key format", "last_reason": "bad-format"}, status=400)
                    return
            raw_gh = body.get("gh_token")
            gh_tok = ""
            if raw_gh is not None:
                if not isinstance(raw_gh, str):
                    self.send_error_json(400, wt_fb("web_gh_bad_token"))
                    return
                gh_tok = raw_gh.strip()
                if gh_tok and (len(gh_tok) < 10 or len(gh_tok) > 256 or any(c.isspace() or ord(c) < 0x20 for c in gh_tok)):
                    self.send_error_json(400, wt_fb("web_gh_bad_token"))
                    return
            raw_act = body.get("activate_sni", False)
            if not isinstance(raw_act, bool):
                self.send_error_json(400, "activate_sni must be a boolean")
                return
            act_flag = "yes" if raw_act else "no"

            def _warp_setup_worker(pk_val: str = plus_key, gh_val: str = gh_tok, act_val: str = act_flag) -> tuple[str, str]:
                if gh_val:
                    with _temp_secret_file(gh_val, prefix=".godns-gh.") as gh_path:
                        rc_gh, _out_gh = bridge("gh_token_save", timeout=30, env={"GODNS_GH_TOKEN_FILE": gh_path})
                        if rc_gh != 0:
                            try:
                                github_save_token(gh_val)
                            except OSError:
                                pass
                if pk_val:
                    with _temp_secret_file(pk_val, prefix=".godns-wk.") as key_path:
                        rc_w, out_w = bridge("warp-setup", act_val, timeout=240, env={"GODNS_WARP_KEY_FILE": key_path})
                else:
                    rc_w, out_w = bridge("warp-setup", act_val, timeout=240)
                invalidate_all_runtime_caches()
                safe_out = out_w or ""
                if pk_val:
                    safe_out = safe_out.replace(pk_val, warp_mask_key(pk_val))
                if gh_val:
                    safe_out = safe_out.replace(gh_val, github_mask_token(gh_val))
                return ("done" if rc_w == 0 else "failed"), safe_out

            jid = job_try_start("warp_setup", _warp_setup_worker)
            if jid is None:
                self.send_error_json(409, "WARP setup is already running")
                return
            self.send_ok({"job": jid})
        elif path == "/api/warp/key":
            raw_pk = body.get("plus_key")
            if not isinstance(raw_pk, str) or not warp_is_valid_plus_key(raw_pk):
                self.send_json(
                    {
                        "ok": False,
                        "error": "invalid WARP+ license key format",
                        "last_reason": "bad-format",
                        "data": {"tier": "off", "last_reason": "bad-format", "masked_key": "", "egress_ip": ""},
                    },
                    status=400,
                )
                return
            plus_key = raw_pk.strip()
            masked_k = warp_mask_key(plus_key)
            with _temp_secret_file(plus_key, prefix=".godns-wk.") as key_path:
                rc_k, out_k = bridge("warp-apply-key", timeout=90, env={"GODNS_WARP_KEY_FILE": key_path})
            invalidate_warp_status_cache()
            parsed_k = _parse_bridge_json(out_k)
            res_k = _normalize_warp_status(parsed_k, ok_default=(rc_k == 0), fallback_mask=masked_k)
            if rc_k == 0 and res_k["ok"]:
                self.send_ok(res_k)
            else:
                rsn = res_k["last_reason"] or "warp-key-failed"
                st_code = 400 if rsn == "bad-format" else (422 if rsn in ("device-limit-1056", "key-free", "rejected", "unverifiable") else 502)
                self.send_json({"ok": False, "error": rsn, "last_reason": rsn, "data": res_k}, status=st_code)
        elif path == "/api/warp/toggle":
            raw_act = str(body.get("action") or "").strip().lower()
            if raw_act not in ("connect", "disconnect"):
                self.send_error_json(400, "action must be 'connect' or 'disconnect'")
                return
            rc_t, out_t = bridge("warp-connect" if raw_act == "connect" else "warp-disconnect", timeout=60)
            invalidate_warp_status_cache()
            invalidate_service_cache()
            parsed_t = _parse_bridge_json(out_t)
            res_t = _normalize_warp_status(parsed_t, ok_default=(rc_t == 0))
            if rc_t == 0 and res_t["ok"]:
                self.send_ok(res_t)
            else:
                rsn = res_t["last_reason"] or "warp-toggle-failed"
                self.send_json({"ok": False, "error": rsn, "last_reason": rsn, "data": res_t}, status=502)
        elif path == "/api/github":
            clear_flag = bool(body.get("clear", False))
            raw_tok = body.get("token")
            raw_branch = body.get("branch")
            verify_flag = body.get("verify", True)
            if clear_flag:
                github_clear_token()
            elif raw_tok is not None:
                tok_s = str(raw_tok).strip()
                if not tok_s:
                    github_clear_token()
                else:
                    if len(tok_s) < 10 or len(tok_s) > 256 or any(c.isspace() or ord(c) < 0x20 for c in tok_s):
                        self.send_error_json(400, wt_fb("web_gh_bad_token"))
                        return
                    github_save_token(tok_s)
            if raw_branch is not None:
                br = str(raw_branch).strip().lower()
                if br not in {"main", "dev"}:
                    self.send_error_json(400, wt_fb("web_gh_bad_branch"))
                    return
                repo, _cur_br = github_install_source()
                github_save_install_source(repo, br)
            self.send_ok(github_status_payload(verify=bool(verify_flag)))
        elif path == "/api/update/check":
            br_raw = body.get("branch")
            br: str | None = None
            if br_raw is not None and str(br_raw).strip():
                br = str(br_raw).strip().lower()
                if br not in {"main", "dev"}:
                    self.send_error_json(400, wt_fb("web_gh_bad_branch"))
                    return
            res = update_check_now(branch=br)
            self.send_ok(res)
        elif path == "/api/update/run":
            br_raw = body.get("branch")
            br_run: str | None = None
            if br_raw is not None and str(br_raw).strip():
                br_run = str(br_raw).strip().lower()
                if br_run not in {"main", "dev"}:
                    self.send_error_json(400, wt_fb("web_gh_bad_branch"))
                    return
            try:
                res_run = update_run_detached(branch=br_run)
            except RuntimeError as exc:
                self.send_error_json(409, str(exc))
                return
            except OSError as exc:
                self.send_error_json(500, str(exc))
                return
            self.send_ok(res_run)
        else:
            self.send_error_json(404, "not found")

    def _sse_peer_closed(self) -> bool:
        """Non-blocking peer disconnect probe using poll() (no FD_SETSIZE=1024 limit)."""
        conn = getattr(self, "connection", None)
        if conn is None:
            return True
        try:
            if hasattr(select, "poll"):
                p = select.poll()
                p.register(conn.fileno(), select.POLLIN | select.POLLHUP | select.POLLERR | select.POLLNVAL)
                events = p.poll(0)
                if not events:
                    return False
                if events[0][1] & (select.POLLHUP | select.POLLERR | select.POLLNVAL):
                    return True
            else:
                rlist, _, _ = select.select([conn], [], [], 0.0)
                if not rlist:
                    return False
            if isinstance(conn, ssl.SSLSocket):
                prev_t = conn.gettimeout()
                try:
                    conn.settimeout(0.0)
                    return conn.recv(1) == b""
                except (ssl.SSLWantReadError, BlockingIOError):
                    return False
                except (ssl.SSLError, OSError):
                    return True
                finally:
                    try:
                        conn.settimeout(prev_t)
                    except OSError:
                        pass
            return conn.recv(1, socket.MSG_PEEK) == b""
        except (OSError, ValueError):
            return True

    def _sse_write(self, chunk: bytes) -> bool:
        try:
            self.wfile.write(chunk)
            self.wfile.flush()
            return True
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, TimeoutError, socket.timeout, ssl.SSLError, OSError):
            return False

    def _sse_frame(self, event: str, payload: dict[str, Any], event_id: int | None = None) -> bytes:
        lines = [f"event: {event}"]
        if event_id is not None:
            lines.append(f"id: {int(event_id)}")
        lines.append("data: " + json.dumps(payload, ensure_ascii=False, separators=(",", ":")))
        return ("\n".join(lines) + "\n\n").encode("utf-8")

    def _handle_logs_stream(self, parsed: urllib.parse.ParseResult) -> None:
        """iwtsy.com-style SSE live DNS query feed (capped at 16 concurrent clients)."""
        if getattr(self, "_head_only", False):
            self.close_connection = True
            self._conn_close_sent = True
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-cache, no-store")
            self.send_header("X-Accel-Buffering", "no")
            self.send_header("Connection", "close")
            self.end_headers()
            return

        if not _SSE_SEM.acquire(blocking=False):
            self.send_error_json(503, "too many live stream clients")
            return

        qdb = query_db()
        slot = None
        try:
            q = urllib.parse.parse_qs(parsed.query)
            raw_since = (q.get("since_seq") or [""])[0].strip()
            if not raw_since:
                raw_since = (self.headers.get("Last-Event-ID") or "").strip()
            since_seq = 0
            if raw_since:
                try:
                    since_seq = max(0, int(raw_since))
                except ValueError:
                    since_seq = 0

            slot, cur_seq, resync, missed = qdb.bus.subscribe(since_seq)

            self.close_connection = True
            self._conn_close_sent = True
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-cache, no-store")
            self.send_header("X-Accel-Buffering", "no")
            self.send_header("Connection", "close")
            self.end_headers()

            try:
                conn = getattr(self, "connection", None)
                if conn is not None:
                    conn.settimeout(10.0)
            except OSError:
                pass

            hello_data = {
                "seq": cur_seq,
                "resync": bool(resync),
                "stats": qdb.bus.stats(),
                "live_enabled": bool(getattr(qdb, "_live_enabled", True)),
            }
            if not self._sse_write(self._sse_frame("hello", hello_data, cur_seq)):
                return

            last_pulse_sig = _pulse_change_sig(qdb)
            init_frame, last_pulse_active = _build_live_pulse_frame(qdb)
            if not self._sse_write(init_frame):
                return
            now_init = time.monotonic()
            last_pulse_at = now_init
            last_pulse_check = now_init

            if missed:
                for off in range(0, len(missed), SSE_BATCH_MAX):
                    chunk = missed[off : off + SSE_BATCH_MAX]
                    max_id = int(chunk[-1]["id"])
                    frame = self._sse_frame(
                        "queries",
                        {"seq": max_id, "items": chunk, "stats": qdb.bus.stats()},
                        max_id,
                    )
                    if not self._sse_write(frame):
                        return

            last_tx = time.monotonic()

            def _maybe_emit_pulse(now_m: float) -> bool:
                nonlocal last_pulse_sig, last_pulse_at, last_pulse_check, last_pulse_active, last_tx
                if (now_m - last_pulse_check) < SSE_PULSE_MIN_INTERVAL:
                    return True
                last_pulse_check = now_m
                cur_sig = _pulse_change_sig(qdb)
                periodic_active = last_pulse_active and (now_m - last_pulse_at) >= SSE_PULSE_ACTIVE_INTERVAL
                if cur_sig == last_pulse_sig and not periodic_active:
                    return True
                pulse_frame, pulse_active = _build_live_pulse_frame(qdb)
                if not self._sse_write(pulse_frame):
                    return False
                last_pulse_sig = cur_sig
                last_pulse_at = now_m
                last_tx = now_m
                last_pulse_active = pulse_active
                return True

            while not slot.closed:
                try:
                    first = slot.queue.get(timeout=SSE_POLL_INTERVAL)
                except queue.Empty:
                    if slot.closed or self._sse_peer_closed():
                        break
                    now_m = time.monotonic()
                    if not _maybe_emit_pulse(now_m):
                        break
                    if (now_m - last_tx) >= SSE_PING_INTERVAL:
                        if not self._sse_write(b": ping\n\n"):
                            break
                        last_tx = now_m
                    continue

                if first is None:
                    break

                batch = [first]
                got_eof = False
                t_first = time.monotonic()

                # Immediate drain of already-queued burst items
                while len(batch) < SSE_BATCH_MAX:
                    try:
                        nxt = slot.queue.get_nowait()
                    except queue.Empty:
                        break
                    if nxt is None:
                        got_eof = True
                        break
                    batch.append(nxt)

                # Adaptive micro-batching: <10 ms flush when quiet, up to 80 ms / 50 items under burst
                if not got_eof and len(batch) < SSE_BATCH_MAX:
                    if len(batch) == 1:
                        try:
                            second = slot.queue.get(timeout=SSE_COALESCE_QUIET_S)
                            if second is None:
                                got_eof = True
                            else:
                                batch.append(second)
                        except queue.Empty:
                            pass
                    if not got_eof and len(batch) >= 2:
                        deadline = t_first + SSE_COALESCE_BURST_S
                        while len(batch) < SSE_BATCH_MAX:
                            rem = deadline - time.monotonic()
                            if rem <= 0:
                                break
                            try:
                                nxt = slot.queue.get(timeout=rem)
                            except queue.Empty:
                                break
                            if nxt is None:
                                got_eof = True
                                break
                            batch.append(nxt)

                if slot.needs_resync:
                    slot.needs_resync = False
                    rseq = qdb.bus.seq
                    if not self._sse_write(
                        self._sse_frame("resync", {"seq": rseq, "resync": True, "stats": qdb.bus.stats()}, rseq)
                    ):
                        break

                max_id = int(batch[-1]["id"])
                frame = self._sse_frame(
                    "queries",
                    {"seq": max_id, "items": batch, "stats": qdb.bus.stats()},
                    max_id,
                )
                if not self._sse_write(frame):
                    break
                last_tx = time.monotonic()
                if not _maybe_emit_pulse(last_tx):
                    break
                if got_eof:
                    break
        finally:
            if slot is not None:
                qdb.bus.unsubscribe(slot)
            _SSE_SEM.release()

    def _handle_backup_download(self, parsed: urllib.parse.ParseResult) -> None:
        q = urllib.parse.parse_qs(parsed.query)
        name = (q.get("name") or [""])[0].strip()
        if not _valid_backup_archive_name(name):
            self.send_error_json(400, wt("web_backup_name_bad"))
            return
        if BACKUP_DIR.is_symlink():
            self.send_error_json(400, wt("web_backup_name_bad"))
            return
        cand = BACKUP_DIR / name
        if cand.is_symlink():
            self.send_error_json(400, wt("web_backup_name_bad"))
            return
        try:
            bdir_resolved = BACKUP_DIR.resolve(strict=False)
            resolved = cand.resolve(strict=True)
        except FileNotFoundError:
            self.send_error_json(404, "backup file not found")
            return
        except OSError:
            self.send_error_json(404, "backup file not found")
            return
        if resolved.parent != bdir_resolved or not resolved.is_file():
            self.send_error_json(404, "backup file not found")
            return

        open_flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
        try:
            fd = os.open(str(cand), open_flags)
        except OSError as exc:
            if exc.errno == errno.ELOOP:
                self.send_error_json(400, wt("web_backup_name_bad"))
                return
            self.send_error_json(404, "backup file not found")
            return

        try:
            st = os.fstat(fd)
            if not stat.S_ISREG(st.st_mode):
                os.close(fd)
                self.send_error_json(404, "backup file not found")
                return
            ctype = "application/octet-stream" if name.endswith(".enc") else "application/gzip"
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Disposition", f'attachment; filename="{name}"')
            self.send_header("Content-Length", str(st.st_size))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            if getattr(self, "_head_only", False):
                os.close(fd)
                return
            with os.fdopen(fd, "rb") as fh:
                fd = -1
                while True:
                    chunk = fh.read(BACKUP_DOWNLOAD_CHUNK_BYTES)
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, OSError):
            self.close_connection = True
        finally:
            if fd >= 0:
                try:
                    os.close(fd)
                except OSError:
                    pass

    def _handle_backup_upload(self) -> None:
        try:
            body = self.read_json_body(max_bytes=BACKUP_UPLOAD_MAX_JSON)
        except PayloadTooLarge:
            self.send_error_json(413, "backup exceeds 20 MB limit")
            return
        except BadRequest as exc:
            self.send_error_json(400, str(exc))
            return

        filename = str(body.get("filename") or "").strip()
        if not _valid_backup_archive_name(filename):
            self.send_error_json(400, wt("web_backup_name_bad"))
            return

        raw_b64 = body.get("content_b64")
        if not isinstance(raw_b64, str) or not raw_b64.strip():
            self.send_error_json(400, "content_b64 is required")
            return
        b64_compact = re.sub(r"\s+", "", raw_b64)
        if len(b64_compact) > (BACKUP_UPLOAD_MAX_BYTES * 4 // 3) + 16:
            self.send_error_json(413, "backup exceeds 20 MB limit")
            return
        try:
            raw = base64.b64decode(b64_compact, validate=True)
        except Exception:
            self.send_error_json(400, "invalid base64 archive")
            return
        if not raw:
            self.send_error_json(400, "empty backup archive")
            return
        if len(raw) > BACKUP_UPLOAD_MAX_BYTES:
            self.send_error_json(413, "backup exceeds 20 MB limit")
            return

        raw_pw = body.get("password")
        if raw_pw is None:
            password = ""
        elif isinstance(raw_pw, str) and "\x00" not in raw_pw and len(raw_pw) <= 512:
            password = raw_pw
        else:
            self.send_error_json(400, "invalid backup password")
            return

        try:
            if filename.endswith(".enc"):
                plain_tar = _decrypt_backup_enc(raw, password)
            else:
                plain_tar = raw
            _validate_backup_tarball(plain_tar)
        except PayloadTooLarge as exc:
            self.send_error_json(413, str(exc))
            return
        except BadRequest as exc:
            self.send_error_json(400, str(exc))
            return

        if BACKUP_DIR.is_symlink():
            self.send_error_json(400, wt("web_backup_name_bad"))
            return
        BACKUP_DIR.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(BACKUP_DIR, 0o700)
        except OSError:
            pass

        tmp_name = f"upload-{int(time.time())}-{secrets.token_hex(6)}.tar.gz"
        stage_path = BACKUP_DIR / f".{tmp_name}.part"
        target_arc = BACKUP_DIR / tmp_name
        try:
            fd = os.open(str(stage_path), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "wb") as fh:
                fh.write(plain_tar)
                fh.flush()
                os.fsync(fh.fileno())
            os.chmod(stage_path, 0o600)
            os.replace(stage_path, target_arc)

            rc, out = bridge("backup_restore", tmp_name, timeout=300)
        except OSError as exc:
            self.send_error_json(500, f"failed staging backup archive: {exc}")
            return
        finally:
            for p in (stage_path, target_arc):
                try:
                    p.unlink()
                except OSError:
                    pass

        invalidate_all_runtime_caches(include_expiry=True)
        if rc == 0:
            refresh_public_tls()
            schedule_public_listener_sync()
            self.send_ok({"restored": filename, "output": out})
            return
        self._action_result(rc, out)

    def _handle_logs_export(self, parsed: urllib.parse.ParseResult) -> None:
        q = urllib.parse.parse_qs(parsed.query)
        fmt = ((q.get("format") or ["csv"])[0] or "csv").strip().lower()
        if fmt not in ("csv", "json"):
            self.send_error_json(400, "format must be csv or json")
            return

        raw_lim = (q.get("limit") or ["10000"])[0].strip()
        try:
            parsed_lim = int(raw_lim) if raw_lim else 10000
        except ValueError:
            self.send_error_json(400, "invalid limit")
            return
        limit = max(1, min(50000, parsed_lim))

        raw_since = (q.get("since_ms") or [""])[0].strip()
        raw_until = (q.get("until_ms") or [""])[0].strip()
        try:
            since_ms = int(raw_since) if raw_since else 0
            until_ms = int(raw_until) if raw_until else 0
        except ValueError:
            self.send_error_json(400, "invalid since_ms or until_ms")
            return
        if since_ms < 0 or until_ms < 0 or (since_ms > 0 and until_ms > 0 and since_ms > until_ms):
            self.send_error_json(400, "invalid time range")
            return

        raw_user = (q.get("user") or [""])[0]
        raw_client = (q.get("client") or [""])[0]
        user_f = raw_user or raw_client
        ip_f = (q.get("ip") or [""])[0]
        q_f = (q.get("q") or [""])[0]
        dom_f = (q.get("domain") or [""])[0]
        outcome_f = (q.get("outcome") or [""])[0]
        qtype_f = (q.get("qtype") or [""])[0]
        raw_win = (q.get("window") or [""])[0].strip().lower()
        eff_win = raw_win if raw_win else ("all" if (since_ms > 0 or until_ms > 0) else "live")

        utc_stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        ext = "csv" if fmt == "csv" else "json"
        ctype = "text/csv; charset=utf-8" if fmt == "csv" else "application/json; charset=utf-8"

        self.close_connection = True
        self._conn_close_sent = True
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Disposition", f'attachment; filename="godns-queries-{utc_stamp}.{ext}"')
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "close")
        self.end_headers()
        if getattr(self, "_head_only", False):
            return

        qdb = query_db()
        emitted = 0

        def _iter_rows():
            if hasattr(qdb, "iter_export_rows"):
                yield from qdb.iter_export_rows(
                    client=raw_client,
                    user=raw_user,
                    ip=ip_f,
                    q=q_f,
                    domain=dom_f,
                    outcome=outcome_f,
                    qtype=qtype_f,
                    window=raw_win,
                    since_ms=since_ms,
                    until_ms=until_ms,
                    limit=limit,
                    batch_size=1000,
                )
                return
            before_id = 0
            yielded = 0
            for _ in range(250):
                rem = limit - yielded
                if rem <= 0:
                    break
                fetch_lim = 500 if (since_ms > 0 or until_ms > 0) else min(500, rem)
                res = qdb.query_logs(
                    user=user_f,
                    ip=ip_f,
                    q=q_f,
                    domain=dom_f,
                    outcome=outcome_f,
                    qtype=qtype_f,
                    window=eff_win,
                    before_id=before_id,
                    limit=fetch_lim,
                )
                items = res.get("items") or []
                if not items:
                    break
                for ev in items:
                    if yielded >= limit:
                        return
                    ts_val = int(ev.get("ts_ms") or 0)
                    if until_ms > 0 and ts_val > until_ms:
                        continue
                    if since_ms > 0 and ts_val < since_ms:
                        continue
                    yielded += 1
                    yield ev
                if yielded >= limit or not res.get("has_more"):
                    break
                next_bid = int(res.get("next_before_id") or 0)
                if next_bid <= 0 or (before_id > 0 and next_bid >= before_id):
                    break
                before_id = next_bid

        try:
            if fmt == "csv":
                hdr_buf = io.StringIO()
                csv.writer(hdr_buf, lineterminator="\r\n").writerow(_LOG_EXPORT_CSV_HEADER)
                self.wfile.write(hdr_buf.getvalue().encode("utf-8"))
                buf = io.StringIO()
                writer = csv.writer(buf, lineterminator="\r\n")
                chunk_n = 0
                for ev in _iter_rows():
                    ts_val = int(ev.get("ts_ms") or 0)
                    writer.writerow((
                        int(ev.get("id") or 0),
                        ts_val,
                        _csv_safe_cell(_ts_ms_iso(ts_val)),
                        _csv_safe_cell(ev.get("user_id") or ""),
                        _csv_safe_cell(ev.get("user_name") or ""),
                        _csv_safe_cell(ev.get("ip") or ""),
                        _csv_safe_cell(ev.get("proto") or ""),
                        _csv_safe_cell(ev.get("domain") or ""),
                        _csv_safe_cell(ev.get("qtype") or ""),
                        _csv_safe_cell(ev.get("rcode") or ""),
                        _csv_safe_cell(ev.get("outcome") or ""),
                        _csv_safe_cell(ev.get("source") or ""),
                        int(ev.get("ttl") or 0),
                        float(ev.get("lat_ms") or 0.0),
                    ))
                    emitted += 1
                    chunk_n += 1
                    if chunk_n >= 256:
                        self.wfile.write(buf.getvalue().encode("utf-8"))
                        self.wfile.flush()
                        buf = io.StringIO()
                        writer = csv.writer(buf, lineterminator="\r\n")
                        chunk_n = 0
                if chunk_n > 0:
                    self.wfile.write(buf.getvalue().encode("utf-8"))
            else:
                self.wfile.write(b"[")
                parts: list[str] = []
                for ev in _iter_rows():
                    ts_val = int(ev.get("ts_ms") or 0)
                    row_obj = {
                        "id": int(ev.get("id") or 0),
                        "ts_ms": ts_val,
                        "ts_iso": _ts_ms_iso(ts_val),
                        "user_id": str(ev.get("user_id") or ""),
                        "user_name": str(ev.get("user_name") or ""),
                        "user_slug": str(ev.get("user_slug") or ""),
                        "ip": str(ev.get("ip") or ""),
                        "proto": str(ev.get("proto") or ""),
                        "domain": str(ev.get("domain") or ""),
                        "qtype": str(ev.get("qtype") or ""),
                        "rcode": str(ev.get("rcode") or ""),
                        "outcome": str(ev.get("outcome") or ""),
                        "source": str(ev.get("source") or ""),
                        "ttl": int(ev.get("ttl") or 0),
                        "lat_ms": float(ev.get("lat_ms") or 0.0),
                    }
                    prefix = "\n" if emitted == 0 else ",\n"
                    parts.append(prefix + json.dumps(row_obj, ensure_ascii=False))
                    emitted += 1
                    if len(parts) >= 256:
                        self.wfile.write("".join(parts).encode("utf-8"))
                        self.wfile.flush()
                        parts = []
                if parts:
                    self.wfile.write("".join(parts).encode("utf-8"))
                self.wfile.write(b"\n]\n" if emitted > 0 else b"]\n")
            self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, OSError):
            self.close_connection = True

    def _action_result(self, code: int, text: str) -> None:
        if code == 0:
            self.send_ok({"output": text})
        else:
            # Текст вывода полезнее голого «exit N»: там log_error с причиной.
            self.send_json({"ok": False, "error": wt("web_action_rc", code),
                            "data": {"output": text}}, status=502)

    # ── диспетчер ───────────────────────────────────────────────────────
    def _safe(self, fn, *args) -> None:
        try:
            fn(*args)
        except BadRequest as exc:
            self.send_error_json(400, str(exc))
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception:
            print(wt("web_unhandled", self.command, self.path) + "\n"
                  + traceback.format_exc(), flush=True)
            try:
                self.send_error_json(500, "internal error")
            except Exception:
                pass

    def _dispatch(self) -> None:
        _set_request_lang(self.headers.get("X-GoDNS-Lang"))
        _mark_panel_activity(panel_lang())
        try:
            if not self.is_local_listener() and not public_panel_enabled():
                self.send_error_json(404, "not found")
                return
            parsed = urllib.parse.urlparse(self.path)
            # Isolated K-3 Quick-Setup surface: matched BEFORE strip_secret_prefix
            # and never falls through to panel /api/* or panel static routes.
            if parsed.path.startswith("/setup-"):
                self._safe(_setup_api().dispatch, _SELF_MOD, self, parsed)
                return
            # Public panel canonical trailing slash: opening /<secret> without "/"
            # breaks relative assets/API resolution. Redirect to /<secret>/ (keeping
            # query params intact for ?s= / ?h= tickets) after Host allowlist check.
            if self.command in {"GET", "HEAD"} and not self.is_local_listener():
                secret = cfg("webui_path").strip("/")
                if secret and parsed.path == "/" + secret:
                    if not self.host_allowed():
                        self.send_error_json(403, "host not allowed")
                        return
                    safe_q = (parsed.query or "").replace("\r", "").replace("\n", "")
                    loc = f"/{secret}/" + (f"?{safe_q}" if safe_q else "")
                    self.send_response(302)
                    self.send_header("Location", loc)
                    self.send_header("Cache-Control", "no-store")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
            path = self.strip_secret_prefix(parsed.path)
            if path is None:
                # молчаливый 404: публичный слушатель не выдаёт, что тут панель
                self.send_error_json(404, "not found")
                return
            try:
                if not self.guard_request(parsed, path):
                    return
            except BadRequest as exc:
                self.send_error_json(400, str(exc))
                return
            except (BrokenPipeError, ConnectionResetError):
                return
            except Exception:
                print(wt("web_guard_failed", self.command, parsed.path) + "\n" + traceback.format_exc(), flush=True)
                try:
                    self.send_error_json(500, "internal error")
                except Exception:
                    pass
                return
            if path.startswith("/api/"):
                self._api_path = path
                if self.command in {"GET", "HEAD"}:
                    self._safe(self.route_get_api, parsed, path)
                elif self.command == "POST":
                    try:
                        self._safe(self.route_post_api, parsed, path)
                    finally:
                        self._maybe_bump_post_mutation()
                else:
                    self.send_error_json(405, "method not allowed")
            elif path.startswith("/profile/"):
                if self.command in {"GET", "HEAD"}:
                    self._safe(self.route_public_profile, path)
                else:
                    self.send_error_json(405, "method not allowed")
            elif self.command in {"GET", "HEAD"}:
                self._safe(self.send_static, path, parsed.query)
            else:
                self.send_error_json(405, "method not allowed")
        finally:
            _clear_request_lang()

    def do_GET(self) -> None:  # noqa: N802
        self._dispatch()

    def do_HEAD(self) -> None:  # noqa: N802
        self._head_only = True
        self._dispatch()

    def do_POST(self) -> None:  # noqa: N802
        self._dispatch()


# ═══════════════════════════════════════════════════════════════════════
# Слушатели.
#   • request_queue_size = 128 + TCP_NODELAY (never default backlog 5)
#   • BoundedSemaphore(128) caps concurrent worker threads against floods
#   • PublicTLSServer accepts raw sockets immediately and runs TLS
#     do_handshake() INSIDE the worker thread (10s timeout), so a slow
#     TCP client or scanner can NEVER block the main accept() loop.
# ═══════════════════════════════════════════════════════════════════════
class _BoundedThreadedServer(ThreadingHTTPServer):
    request_queue_size = 128
    daemon_threads = True
    allow_reuse_address = True
    max_workers = 128

    def __init__(self, addr, handler):
        self._conn_sem = threading.BoundedSemaphore(self.max_workers)
        super().__init__(addr, handler)

    def get_request(self):
        sock, addr = super().get_request()
        try:
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        except OSError:
            pass
        return sock, addr

    def process_request(self, request, client_address) -> None:
        if not self._conn_sem.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except Exception:
            self._conn_sem.release()
            self.shutdown_request(request)
            raise

    def _prepare_request(self, request) -> bool:
        return True

    def process_request_thread(self, request, client_address) -> None:
        try:
            if not self._prepare_request(request):
                self.shutdown_request(request)
                return
            super().process_request_thread(request, client_address)
        finally:
            self._conn_sem.release()


class LocalHTTPServer(_BoundedThreadedServer):
    godns_local = True


# ═══════════════════════════════════════════════════════════════════════
# GitHub Key Store & Detached Self-Update APIs
# ═══════════════════════════════════════════════════════════════════════
_UPDATE_LOCK = threading.RLock()
_UPDATE_CHECK_CACHE: dict[str, Any] | None = None
_DEFAULT_GH_REPO = os.getenv("GODNS_GITHUB_REPO", "potap1978/go-all")


def _github_env_path() -> Path:
    explicit = os.getenv("GODNS_GITHUB_ENV", "").strip()
    if explicit:
        return Path(explicit)
    if GITHUB_ENV_FILE != Path("/etc/godns/github.env"):
        return GITHUB_ENV_FILE
    return GODNS_ETC / "github.env"


def _install_source_path() -> Path:
    explicit = os.getenv("GODNS_INSTALL_SOURCE", "").strip()
    if explicit:
        return Path(explicit)
    if INSTALL_SOURCE_FILE != Path("/opt/godns/.install-source"):
        return INSTALL_SOURCE_FILE
    return GODNS_DIR / ".install-source"


def _update_status_path() -> Path:
    explicit = os.getenv("GODNS_UPDATE_STATUS_FILE", "").strip()
    if explicit:
        return Path(explicit)
    return UPDATE_STATUS_FILE


def _parse_token_from_env_file(path: Path, *, allow_raw: bool = False) -> str:
    try:
        raw = path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return ""
    for line in raw.splitlines():
        s = line.strip()
        if not s or s.startswith("#"):
            continue
        if "=" in s:
            k, v = s.split("=", 1)
            if k.strip() in ("GH_TOKEN", "GOINST_TOKEN", "GITHUB_PAT", "GOTELEGRAM_PAT", "GITHUB_TOKEN", "TOKEN"):
                return v.strip().strip('"').strip("'")
        elif allow_raw or path.name in (".gh_token", "token"):
            return s.strip('"').strip("'")
    return ""


def github_read_token() -> tuple[str, str]:
    """Return (token, source) following env -> github.env -> goInstaller fallbacks."""
    for env_name in ("GH_TOKEN", "GOINST_TOKEN", "GITHUB_PAT", "GOTELEGRAM_PAT"):
        env_tok = os.getenv(env_name, "").strip()
        if env_tok:
            return env_tok, "env"
    gh_p = _github_env_path()
    tok = _parse_token_from_env_file(gh_p)
    if tok:
        return tok, "github.env"
    goinst_override = os.getenv("GODNS_GOINSTALLER_TOKEN_FILE", "").strip()
    if goinst_override:
        tok_o = _parse_token_from_env_file(Path(goinst_override), allow_raw=True)
        if tok_o:
            return tok_o, "goinstaller"
    elif not os.getenv("GODNS_GITHUB_ENV", "").strip() and GODNS_ETC == Path("/etc/godns"):
        for cand in (
            Path("/opt/go-installer/token"),
            Path("/etc/goinstaller/github.env"),
            Path("/opt/goinstaller/.gh_token"),
        ):
            tok_c = _parse_token_from_env_file(cand, allow_raw=(cand.name in ("token", ".gh_token")))
            if tok_c:
                return tok_c, "goinstaller"
    return "", "none"


def github_mask_token(tok: str) -> str:
    s = (tok or "").strip()
    if not s:
        return ""
    if len(s) >= 10:
        return f"{s[:4]}••••{s[-4:]}"
    return "••••"


def github_save_token(token: str) -> None:
    target = _github_env_path()
    _ensure_private_parent(target.parent)
    fd, tmp = tempfile.mkstemp(dir=str(target.parent), prefix=".gh-env.")
    try:
        os.chmod(tmp, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(f"GH_TOKEN={token.strip()}\n")
            fh.flush()
            os.fsync(fh.fileno())
        os.chmod(tmp, 0o600)
        os.replace(tmp, target)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    bump_api_mutation_gen()


def github_clear_token() -> None:
    target = _github_env_path()
    try:
        target.unlink()
    except FileNotFoundError:
        pass
    bump_api_mutation_gen()


def github_install_source() -> tuple[str, str]:
    repo = _DEFAULT_GH_REPO
    branch = "main"
    p = _install_source_path()
    try:
        raw = p.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return repo, branch
    for line in raw.splitlines():
        s = line.strip()
        if not s or s.startswith("#") or "=" not in s:
            continue
        k, v = s.split("=", 1)
        k = k.strip().lower()
        v = v.strip().strip('"').strip("'")
        if k == "repo" and re.fullmatch(r"^[A-Za-z0-9._-]+/[A-Za-z0-9._-]+$", v):
            repo = v
        elif k == "branch" and v in ("main", "dev"):
            branch = v
    return repo, branch


def github_save_install_source(repo: str, branch: str) -> None:
    if branch not in ("main", "dev"):
        raise BadRequest("branch must be main or dev")
    if not re.fullmatch(r"^[A-Za-z0-9._-]+/[A-Za-z0-9._-]+$", repo or ""):
        repo = _DEFAULT_GH_REPO
    target = _install_source_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(target.parent), prefix=".inst-src.")
    try:
        os.chmod(tmp, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(f"repo={repo}\nbranch={branch}\n")
            fh.flush()
            os.fsync(fh.fileno())
        os.chmod(tmp, 0o600)
        os.replace(tmp, target)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    bump_api_mutation_gen()


def _github_api_base() -> str:
    override = os.getenv("GODNS_GITHUB_API_BASE", "").strip().rstrip("/")
    if override:
        p = urllib.parse.urlsplit(override)
        if p.scheme == "https" or (p.scheme == "http" and (p.hostname or "") in ("127.0.0.1", "::1", "localhost")):
            return override
    return "https://api.github.com"


def _github_raw_base() -> str:
    override = os.getenv("GODNS_GITHUB_RAW_BASE", "").strip().rstrip("/")
    if override:
        p = urllib.parse.urlsplit(override)
        if p.scheme == "https" or (p.scheme == "http" and (p.hostname or "") in ("127.0.0.1", "::1", "localhost")):
            return override
    api_over = os.getenv("GODNS_GITHUB_API_BASE", "").strip().rstrip("/")
    if api_over:
        return api_over + "/raw"
    return "https://raw.githubusercontent.com"


def _github_http_get(url: str, token: str, *, accept: str = "application/vnd.github+json", timeout: float = 8.0) -> tuple[int, bytes, dict[str, str]]:
    headers = {
        "Accept": accept,
        "User-Agent": f"goDNS-Pro/{cfg('godns_version', VERSION_FALLBACK)}",
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(url, headers=headers, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, resp.read(2 * 1024 * 1024), {k.lower(): v for k, v in resp.headers.items()}
    except urllib.error.HTTPError as exc:
        try:
            body = exc.read(64 * 1024)
        except Exception:
            body = b""
        hdrs = {k.lower(): v for k, v in (exc.headers.items() if exc.headers else [])}
        return exc.code, body, hdrs
    except Exception:
        return 0, b"", {}


def github_api_check(branch: str | None = None) -> dict[str, Any]:
    repo, default_br = github_install_source()
    br = branch if branch in ("main", "dev") else default_br
    tok, _src = github_read_token()
    url = f"{_github_api_base()}/repos/{repo}/commits/{urllib.parse.quote(br, safe='')}"
    status, body, hdrs = _github_http_get(url, tok, timeout=8.0)
    if status == 200:
        try:
            doc = json.loads(body.decode("utf-8", errors="replace"))
        except ValueError:
            doc = {}
        sha = str(doc.get("sha") or "")
        commit_info = doc.get("commit") if isinstance(doc.get("commit"), dict) else {}
        committer = commit_info.get("committer") if isinstance(commit_info.get("committer"), dict) else {}
        return {
            "ok": True,
            "reason": "",
            "repo": repo,
            "branch": br,
            "sha": sha,
            "short_sha": sha[:7] if sha else "",
            "date": str(committer.get("date") or ""),
        }
    if status == 0:
        return {"ok": False, "reason": "network", "repo": repo, "branch": br}
    if status == 429 or (status == 403 and hdrs.get("x-ratelimit-remaining") == "0"):
        return {"ok": False, "reason": "rate_limit", "repo": repo, "branch": br}
    if status == 404:
        msg_lc = ""
        if body:
            try:
                err_doc = json.loads(body.decode("utf-8", errors="replace"))
                if isinstance(err_doc, dict):
                    msg_lc = str(err_doc.get("message") or "").lower()
            except ValueError:
                msg_lc = body.decode("utf-8", errors="replace").lower()
        if "no commit found for the ref" in msg_lc or "branch not found" in msg_lc:
            return {"ok": False, "reason": "branch_not_found", "repo": repo, "branch": br}
        if not tok:
            return {"ok": False, "reason": "token_needed", "repo": repo, "branch": br}
        return {"ok": False, "reason": "token_invalid", "repo": repo, "branch": br}
    if status in (401, 403):
        return {"ok": False, "reason": "token_invalid" if tok else "token_needed", "repo": repo, "branch": br}
    return {"ok": False, "reason": "network", "repo": repo, "branch": br}


def github_status_payload(*, verify: bool = False) -> dict[str, Any]:
    tok, src = github_read_token()
    repo, branch = github_install_source()
    out: dict[str, Any] = {
        "configured": bool(tok),
        "masked": github_mask_token(tok),
        "source": src,
        "repo": repo,
        "branch": branch,
    }
    if verify:
        out["check"] = github_api_check(branch=branch)
    return out


def _ver_tuple(v: str) -> tuple[int, ...]:
    nums = [int(p) for p in re.findall(r"\d+", str(v or ""))[:4]]
    return tuple(nums) if nums else (0,)


def _parse_readme_changelog(readme: str, current_ver: str) -> list[dict[str, Any]]:
    cur_t = _ver_tuple(current_ver)
    sections: list[dict[str, Any]] = []
    cur_sec: dict[str, Any] | None = None
    for raw_line in (readme or "").splitlines():
        m_hdr = re.match(r"^#{2,4}\s+.*?(?:Что нового|What's new|Новое в goDNS pro).*?\(?(\d+\.\d+(?:\.\d+)?)\)?", raw_line.strip(), re.I)
        if m_hdr:
            ver = m_hdr.group(1)
            if _ver_tuple(ver) > cur_t:
                cur_sec = {"version": ver, "items": []}
                sections.append(cur_sec)
            else:
                cur_sec = None
            continue
        if cur_sec is not None:
            if raw_line.startswith("#"):
                cur_sec = None
                continue
            s = raw_line.strip()
            if s.startswith(("- ", "* ", "• ")):
                cur_sec["items"].append(s[2:].strip())
    return [sec for sec in sections if sec["items"]]


def update_check_now(branch: str | None = None) -> dict[str, Any]:
    global _UPDATE_CHECK_CACHE
    repo, default_br = github_install_source()
    br = branch if branch in ("main", "dev") else default_br
    cur_ver = cfg("godns_version", VERSION_FALLBACK) or VERSION_FALLBACK
    tok, _src = github_read_token()

    chk = github_api_check(branch=br)
    if not chk.get("ok"):
        res = {
            "ok": False,
            "current_version": cur_ver,
            "remote_version": "",
            "update_available": False,
            "repo": repo,
            "branch": br,
            "sha": "",
            "short_sha": "",
            "changelog": [],
            "reason": chk.get("reason") or "network",
            "checked_at": utc_now(),
        }
        with _UPDATE_LOCK:
            _UPDATE_CHECK_CACHE = dict(res)
        return res

    sha = str(chk.get("sha") or "")
    raw_base = _github_raw_base()
    common_url = f"{raw_base}/{repo}/{sha}/lib/common.sh"
    st_c, body_c, _ = _github_http_get(common_url, tok, accept="text/plain", timeout=8.0)
    remote_ver = ""
    if st_c == 200 and body_c:
        m_ver = re.search(r'^\s*GODNS_VERSION="([^"]+)"', body_c.decode("utf-8", errors="replace"), re.M)
        if m_ver:
            remote_ver = m_ver.group(1).strip()

    readme_url = f"{raw_base}/{repo}/{sha}/README.md"
    st_r, body_r, _ = _github_http_get(readme_url, tok, accept="text/plain", timeout=8.0)
    changelog = _parse_readme_changelog(body_r.decode("utf-8", errors="replace"), cur_ver) if (st_r == 200 and body_r) else []

    update_avail = bool(remote_ver and _ver_tuple(remote_ver) > _ver_tuple(cur_ver))
    res = {
        "ok": True,
        "current_version": cur_ver,
        "remote_version": remote_ver or cur_ver,
        "update_available": update_avail,
        "repo": repo,
        "branch": br,
        "sha": sha,
        "short_sha": sha[:7] if sha else "",
        "date": chk.get("date") or "",
        "changelog": changelog,
        "reason": "",
        "checked_at": utc_now(),
    }
    with _UPDATE_LOCK:
        _UPDATE_CHECK_CACHE = dict(res)
    return res


def _pid_is_alive(pid: Any) -> bool:
    try:
        p = int(pid)
        if p <= 0:
            return False
        os.kill(p, 0)
        return True
    except PermissionError:
        return True
    except (OSError, ValueError, TypeError):
        return False


_UPDATE_TERMINAL_STATES = frozenset({"done", "latest", "rolled_back", "error", "failed", "finished"})


def update_status_payload() -> dict[str, Any]:
    tok, _ = github_read_token()
    repo, branch = github_install_source()
    cur_ver = cfg("godns_version", VERSION_FALLBACK) or VERSION_FALLBACK
    st_file = _update_status_path()
    doc: dict[str, Any] = {}
    if st_file.is_file():
        try:
            loaded = json.loads(st_file.read_text(encoding="utf-8", errors="replace"))
            if isinstance(loaded, dict):
                doc = loaded
        except Exception:
            doc = {}
    state = str(doc.get("state") or "idle")
    from_ver = str(doc.get("from_version") or doc.get("from") or cur_ver)
    to_ver = str(doc.get("to_version") or doc.get("to") or "")
    sha = str(doc.get("sha") or "")
    short_sha = str(doc.get("short_sha") or (sha[:7] if sha else ""))
    reason = str(doc.get("reason") or "")
    raw_pct = doc.get("percent")
    if isinstance(raw_pct, (int, float)) and not isinstance(raw_pct, bool):
        percent = max(0, min(100, int(raw_pct)))
    elif state in ("done", "latest", "finished"):
        percent = 100
    else:
        percent = 0
    running = state in ("starting", "running") and state not in _UPDATE_TERMINAL_STATES
    pid = doc.get("pid")
    if running and pid and not _pid_is_alive(pid):
        # Child exited without writing final status: avoid stuck UI spinner.
        started_ep = float(doc.get("started_epoch") or 0)
        if not started_ep or (time.time() - started_ep) > 5.0:
            state = "done" if (to_ver and to_ver == cur_ver) else "stale"
            if state == "done":
                percent = 100
            running = False
    with _UPDATE_LOCK:
        last_chk = dict(_UPDATE_CHECK_CACHE) if _UPDATE_CHECK_CACHE else None
    return {
        "version": cur_ver,
        "repo": repo,
        "branch": branch,
        "github_configured": bool(tok),
        "running": running,
        "state": state,
        "step": str(doc.get("step") or ""),
        "percent": percent,
        "from_version": from_ver,
        "to_version": to_ver,
        "reason": reason,
        "sha": sha,
        "short_sha": short_sha,
        "message": str(doc.get("message") or ""),
        "unit": str(doc.get("unit") or ""),
        "pid": pid,
        "launcher": str(doc.get("launcher") or ""),
        "target_branch": str(doc.get("branch") or branch),
        "started_at": str(doc.get("started_at") or ""),
        "updated_at": str(doc.get("updated_at") or ""),
        "finished_at": str(doc.get("finished_at") or ""),
        "last_check": last_chk,
    }


def update_run_detached(branch: str | None = None) -> dict[str, Any]:
    """Launch `/usr/local/bin/godns --self-update --yes` detached so godns-web restart NEVER kills it."""
    _repo, default_br = github_install_source()
    br = branch if branch in ("main", "dev") else default_br
    cur_ver = cfg("godns_version", VERSION_FALLBACK) or VERSION_FALLBACK
    st_file = _update_status_path()

    with _UPDATE_LOCK:
        cur = update_status_payload()
        if cur.get("running"):
            raise RuntimeError("self-update is already running")

        ts = int(time.time())
        unit_name = f"godns-self-update-{ts}"
        custom_bin = os.getenv("GODNS_BIN", "").strip() or GODNS_BIN
        cmd = [custom_bin, "--self-update", "--yes", "--branch", br]
        env = dict(os.environ)
        env["GODNS_MARKS"] = "1"
        env["GODNS_UPDATE_STATUS_FILE"] = str(st_file)
        env["GODNS_ETC"] = str(GODNS_ETC)
        env["GODNS_DIR"] = str(GODNS_DIR)
        env["GODNS_CONFIG"] = str(GODNS_CONFIG)

        status_doc: dict[str, Any] = {
            "state": "starting",
            "step": "launch",
            "percent": 5,
            "message": f"Starting detached update ({br})",
            "branch": br,
            "from": cur_ver,
            "from_version": cur_ver,
            "to": "",
            "to_version": "",
            "reason": "",
            "sha": "",
            "short_sha": "",
            "unit": unit_name,
            "pid": None,
            "launcher": "",
            "started_at": utc_now(),
            "started_epoch": time.time(),
            "updated_at": utc_now(),
        }
        st_file.parent.mkdir(parents=True, exist_ok=True)
        _atomic_write_private_json(st_file, status_doc)

        use_systemd_run = bool(
            (os.environ.get("INVOCATION_ID") or os.environ.get("GODNS_USE_SYSTEMD_RUN") == "1")
            and shutil.which("systemd-run")
        )
        launcher = "setsid"
        pid: int | None = None
        if use_systemd_run:
            launcher = "systemd-run"
            sd_cmd = [
                "systemd-run",
                f"--unit={unit_name}",
                "--collect",
                "--quiet",
                f"--setenv=GODNS_MARKS=1",
                f"--setenv=GODNS_UPDATE_STATUS_FILE={st_file}",
                f"--setenv=GODNS_ETC={GODNS_ETC}",
                f"--setenv=GODNS_DIR={GODNS_DIR}",
                f"--setenv=GODNS_CONFIG={GODNS_CONFIG}",
            ] + cmd
            rc, _out, err = run(sd_cmd, timeout=20, env=env)
            if rc != 0:
                status_doc.update(state="failed", message=(err or f"systemd-run rc={rc}")[:240], updated_at=utc_now())
                _atomic_write_private_json(st_file, status_doc)
                raise OSError(status_doc["message"])
        else:
            proc = subprocess.Popen(
                cmd,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
                close_fds=True,
                env=env,
            )
            pid = proc.pid

        status_doc.update(launcher=launcher, pid=pid, updated_at=utc_now())
        _atomic_write_private_json(st_file, status_doc)
        snap = update_status_payload()

    snap.update(
        started=True,
        detached=True,
        running=True,
        launcher=launcher,
        unit=unit_name,
        pid=pid,
        branch=br,
        status_file=str(st_file),
    )
    return snap


TLS_CHECK_EVERY = 5.0


def _build_tls_context(cert: str, key: str, *, kind: str, hsts_host: str = "") -> ssl.SSLContext:
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    if hasattr(ssl, "OP_NO_COMPRESSION"):
        ctx.options |= ssl.OP_NO_COMPRESSION
    ctx.load_cert_chain(cert, key)
    ctx._godns_tls_kind = kind  # type: ignore[attr-defined]
    ctx._godns_hsts_host = hsts_host  # type: ignore[attr-defined]
    return ctx


def _make_sni_callback(domain_ctx: ssl.SSLContext | None, ip_ctx: ssl.SSLContext | None):
    """Select domain_ctx for domain SNI; ip_ctx for None (standard https://<IP>/) or IP literal."""
    def _pick(sock: ssl.SSLSocket, server_name: str | None, _base_ctx: ssl.SSLContext) -> None:
        try:
            if not server_name or _is_ip_literal(server_name):
                if ip_ctx is not None:
                    sock.context = ip_ctx
                elif domain_ctx is not None:
                    sock.context = domain_ctx
            else:
                if domain_ctx is not None:
                    sock.context = domain_ctx
                elif ip_ctx is not None:
                    sock.context = ip_ctx
        except Exception:
            pass
        return None
    return _pick


def _file_sig(path: str) -> tuple[str, int] | None:
    if not path:
        return None
    try:
        real_p = os.path.realpath(path)
        return (real_p, os.stat(real_p).st_mtime_ns)
    except OSError:
        return None


class PublicTLSServer(_BoundedThreadedServer):
    godns_local = False

    def __init__(self, addr, handler):
        host = str(addr[0] or "")
        if ":" in host:
            self.address_family = socket.AF_INET6
        super().__init__(addr, handler)
        self._tls_lock = threading.Lock()
        self._tls_ctx: ssl.SSLContext | None = None
        self._tls_domain_ctx: ssl.SSLContext | None = None
        self._tls_ip_ctx: ssl.SSLContext | None = None
        self._tls_stamp: Any = None
        self._tls_checked: float = 0.0

    def server_bind(self) -> None:
        if self.address_family == socket.AF_INET6:
            try:
                self.socket.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 1)
            except OSError:
                pass
        super().server_bind()

    def refresh_tls(self) -> ssl.SSLContext | None:
        with self._tls_lock:
            self._tls_checked = 0.0
            self._tls_stamp = None
        return self._current_context()

    def _current_context(self) -> ssl.SSLContext | None:
        now = time.monotonic()
        with self._tls_lock:
            if self._tls_ctx is not None and (now - self._tls_checked) < TLS_CHECK_EVERY:
                return self._tls_ctx
            self._tls_checked = now

            dom_cert, dom_key = domain_cert_paths()
            ip_cert, ip_key, ip_kind = ip_cert_paths()
            dom_name = cfg("domain", "").strip().lower().rstrip(".")
            stamp = (
                _file_sig(dom_cert),
                _file_sig(dom_key),
                _file_sig(ip_cert),
                _file_sig(ip_key),
                ip_kind,
                dom_name,
                int(time.time() // 3600),
            )
            if self._tls_ctx is not None and self._tls_stamp == stamp:
                return self._tls_ctx

            domain_ctx: ssl.SSLContext | None = None
            ip_ctx: ssl.SSLContext | None = None

            if dom_cert and dom_key:
                hsts_h = ""
                if dom_name and not _is_ip_literal(dom_name) and not cert_is_self_signed(dom_cert):
                    hsts_h = dom_name
                try:
                    domain_ctx = _build_tls_context(dom_cert, dom_key, kind="domain", hsts_host=hsts_h)
                except (OSError, ssl.SSLError) as exc:
                    print(wt("web_cert_load_failed", exc), flush=True)
                    self._tls_checked = 0.0
                    domain_ctx = self._tls_domain_ctx

            if ip_cert and ip_key:
                try:
                    ip_ctx = _build_tls_context(ip_cert, ip_key, kind=ip_kind, hsts_host="")
                except (OSError, ssl.SSLError) as exc:
                    print(wt("web_cert_load_failed", exc), flush=True)
                    self._tls_checked = 0.0
                    ip_ctx = self._tls_ip_ctx

            base_ctx = domain_ctx or ip_ctx
            if base_ctx is None:
                return self._tls_ctx

            base_ctx.sni_callback = _make_sni_callback(domain_ctx, ip_ctx)

            self._tls_domain_ctx = domain_ctx
            self._tls_ip_ctx = ip_ctx
            self._tls_ctx = base_ctx
            self._tls_stamp = stamp
            return base_ctx

    def get_request(self):
        sock, addr = self.socket.accept()
        try:
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        except OSError:
            pass
        ctx = self._current_context()
        if ctx is None:
            sock.close()
            raise OSError("no certificate for TLS listener")
        try:
            # Non-blocking on accept() loop: handshake runs inside process_request_thread.
            tls = ctx.wrap_socket(sock, server_side=True, do_handshake_on_connect=False)
        except (ssl.SSLError, OSError):
            try:
                sock.close()
            except OSError:
                pass
            raise OSError("TLS wrap failed")
        return tls, addr

    def _prepare_request(self, request) -> bool:
        try:
            request.settimeout(10.0)
            request.do_handshake()
            request.settimeout(REQUEST_TIMEOUT)
            return True
        except (ssl.SSLError, OSError, TimeoutError):
            # Scanner or raw HTTP on TLS port: drop silently without blocking accept().
            return False


_PUBLIC_SRV_LOCK = threading.Lock()
_PUBLIC_SRV: PublicTLSServer | None = None
_PUBLIC_SRV_SPEC: tuple[str, int] | None = None
_PUBLIC_SRV6: PublicTLSServer | None = None
_PUBLIC_SRV6_SPEC: tuple[str, int] | None = None
_PUBLIC_MANAGED = False


def refresh_public_tls() -> None:
    """Immediately reload domain & IP TLS contexts on all running public listeners."""
    invalidate_cert_info_cache()
    with _PUBLIC_SRV_LOCK:
        for srv_obj in (_PUBLIC_SRV, _PUBLIC_SRV6):
            if srv_obj is not None:
                try:
                    srv_obj.refresh_tls()
                except Exception:
                    pass
    if _PUBLIC_MANAGED:
        schedule_public_listener_sync(delay=0.05)


def _host_has_global_ipv6() -> bool:
    try:
        for line in Path("/proc/net/if_inet6").read_text(encoding="utf-8", errors="ignore").splitlines():
            parts = line.split()
            if len(parts) >= 6 and parts[3] == "00" and parts[5] != "lo":
                return True
    except OSError:
        pass
    return False


def _has_any_public_tls_cert() -> bool:
    dom_c, dom_k = domain_cert_paths()
    if dom_c and dom_k:
        return True
    ip_c, ip_k, _ = ip_cert_paths()
    return bool(ip_c and ip_k)


def _setup_session_active() -> bool:
    """Return True when a Quick-Setup session in setup.json is active and unexpired."""
    try:
        sa = _setup_api()
        return bool(sa.state_active(sa.load_state(_SELF_MOD)))
    except Exception:
        return False


def _setup_mtime_ns() -> tuple[int, int] | None:
    try:
        st = _setup_api().state_path(_SELF_MOD).stat()
        return (st.st_mtime_ns, st.st_size)
    except OSError:
        return None


def _desired_public_specs() -> tuple[tuple[str, int] | None, tuple[str, int] | None]:
    raw_port = os.getenv("GODNS_WEB_PORT", "") or cfg("webui_port", "0") or "0"
    public_port = int(raw_port) if str(raw_port).strip().isdigit() else 0
    if public_port <= 0 or not public_panel_enabled():
        return None, None
    if not _has_any_public_tls_cert():
        return None, None
    bind_override = os.getenv("GODNS_WEB_BIND_HOST", "").strip().strip("[]")
    if bind_override:
        if ":" in bind_override:
            return None, (bind_override, public_port)
        return (bind_override, public_port), None

    raw_wb = cfg("webui_bind_ip", "").strip().strip("[]")
    if raw_wb.lower() in {"none", "off"}:
        return None, None

    # Keep :9445 reachable on 0.0.0.0 (and :: if IPv6 is present) while Quick-Setup is active
    # so deferred webui_bind_ip / secondary bind_ip selection never drops an active wizard tab.
    if _setup_session_active():
        v6_spec = ("::", public_port) if _host_has_global_ipv6() else None
        return ("0.0.0.0", public_port), v6_spec
    if raw_wb.lower() in {"all", "*", "0.0.0.0", "::"}:
        v6_spec = ("::", public_port) if _host_has_global_ipv6() else None
        return ("0.0.0.0", public_port), v6_spec
    if raw_wb:
        try:
            ip_obj = ipaddress.ip_address(raw_wb)
            if isinstance(ip_obj, ipaddress.IPv6Address):
                return None, (str(ip_obj), public_port)
            raw_b = cfg("bind_ip", "")
            b4 = _norm_bind_ip4(raw_b)
            b6 = _norm_bind_ip6(cfg("bind_ip6", ""), raw_b)
            v6_paired = (b6, public_port) if (str(ip_obj) == b4 and b6 and b6 not in {"none", "all"}) else None
            return (str(ip_obj), public_port), v6_paired
        except ValueError:
            pass

    raw_b = cfg("bind_ip", "")
    b4 = _norm_bind_ip4(raw_b)
    b6 = _norm_bind_ip6(cfg("bind_ip6", ""), raw_b)
    spec4 = None if b4 == "none" else (b4 or "0.0.0.0", public_port)
    if b6 == "none":
        spec6 = None
    elif b6 == "all":
        spec6 = ("::", public_port) if _host_has_global_ipv6() else None
    elif b6:
        spec6 = (b6, public_port)
    else:
        spec6 = ("::", public_port) if (b4 == "" and _host_has_global_ipv6()) else None
    return spec4, spec6


def _desired_public_spec() -> tuple[str, int] | None:
    spec4, _spec6 = _desired_public_specs()
    return spec4


def _desired_public_spec6() -> tuple[str, int] | None:
    _spec4, spec6 = _desired_public_specs()
    return spec6


def _close_public_srv(srv: PublicTLSServer | None) -> None:
    if srv is None:
        return
    try:
        srv.shutdown()
    except Exception:
        pass
    try:
        srv.server_close()
    except Exception:
        pass


def sync_public_listener(*, enable_manager: bool = False, initial: bool = False) -> PublicTLSServer | None:
    """Start, stop, or rebind IPv4/IPv6 PublicTLSServer dynamically to match live config.json."""
    global _PUBLIC_SRV, _PUBLIC_SRV_SPEC, _PUBLIC_SRV6, _PUBLIC_SRV6_SPEC, _PUBLIC_MANAGED
    with _PUBLIC_SRV_LOCK:
        if enable_manager:
            _PUBLIC_MANAGED = True
        invalidate_config_cache()
        want4, want6 = _desired_public_specs()

        if want4 != _PUBLIC_SRV_SPEC:
            if _PUBLIC_SRV is not None:
                old4 = _PUBLIC_SRV
                _PUBLIC_SRV = None
                _PUBLIC_SRV_SPEC = None
                _close_public_srv(old4)
            if want4 is not None:
                try:
                    srv4 = PublicTLSServer(want4, WebHandler)
                    threading.Thread(target=srv4.serve_forever, daemon=True).start()
                    _PUBLIC_SRV = srv4
                    _PUBLIC_SRV_SPEC = want4
                    dom = cfg("domain") or wt("web_server_placeholder")
                    secret = cfg("webui_path").strip("/")
                    print(wt("web_public_entry", dom, want4[1], secret), flush=True)
                except OSError as exc:
                    print(f"[web] failed to bind public TLS IPv4 listener on {want4[0]}:{want4[1]}: {exc}", flush=True)

        if want6 != _PUBLIC_SRV6_SPEC:
            if _PUBLIC_SRV6 is not None:
                old6 = _PUBLIC_SRV6
                _PUBLIC_SRV6 = None
                _PUBLIC_SRV6_SPEC = None
                _close_public_srv(old6)
            if want6 is not None:
                try:
                    srv6 = PublicTLSServer(want6, WebHandler)
                    threading.Thread(target=srv6.serve_forever, daemon=True).start()
                    _PUBLIC_SRV6 = srv6
                    _PUBLIC_SRV6_SPEC = want6
                    if _PUBLIC_SRV is None:
                        dom = cfg("domain") or wt("web_server_placeholder")
                        secret = cfg("webui_path").strip("/")
                        print(wt("web_public_entry", dom, want6[1], secret), flush=True)
                except OSError as exc:
                    print(f"[web] failed to bind public TLS IPv6 listener on [{want6[0]}]:{want6[1]}: {exc}", flush=True)

        if initial and want4 is None and want6 is None:
            raw_port = os.getenv("GODNS_WEB_PORT", "") or cfg("webui_port", "0") or "0"
            if str(raw_port).strip().isdigit() and int(raw_port) > 0:
                if not public_panel_enabled():
                    print(wt_fb("web_public_disabled"), flush=True)
                else:
                    print(wt("web_no_cert_listener"), flush=True)

        return _PUBLIC_SRV or _PUBLIC_SRV6


def stop_public_listener() -> None:
    global _PUBLIC_SRV, _PUBLIC_SRV_SPEC, _PUBLIC_SRV6, _PUBLIC_SRV6_SPEC, _PUBLIC_MANAGED
    with _PUBLIC_SRV_LOCK:
        _PUBLIC_MANAGED = False
        old4 = _PUBLIC_SRV
        old6 = _PUBLIC_SRV6
        _PUBLIC_SRV = None
        _PUBLIC_SRV_SPEC = None
        _PUBLIC_SRV6 = None
        _PUBLIC_SRV6_SPEC = None
        _close_public_srv(old4)
        _close_public_srv(old6)


def schedule_public_listener_sync(delay: float = 0.15) -> None:
    if not _PUBLIC_MANAGED:
        return
    timer = threading.Timer(delay, sync_public_listener)
    timer.daemon = True
    timer.start()


def cli_password(argv: list[str]) -> int:
    """CLI password helper used by lib/webui.sh so shell & server share identical scrypt KDF.

    Supported modes:
      • `--password-status`
      • `--set-password [--login=<admin>]` (password strictly from stdin, NEVER argv!)
      • `--set-login=<login>`
    """
    if argv == ["--password-status"]:
        rec = password_record()
        print(
            json.dumps(
                {
                    "set": bool(rec),
                    "login": password_login(),
                    "file": str(PASSWORD_FILE),
                    "updated": str(rec.get("updated") or ""),
                },
                ensure_ascii=False,
            )
        )
        return 0

    if len(argv) == 1 and argv[0].startswith("--set-login="):
        new_login = argv[0].split("=", 1)[1].strip()
        try:
            res = password_set_login(new_login)
        except BadRequest as exc:
            sys.stderr.write(f"{exc}\n")
            return 2
        print(json.dumps({"ok": True, "login": res["login"], "updated": res["updated"]}, ensure_ascii=False))
        return 0

    if any(a == "--set-password" or a.startswith("--set-password=") for a in argv):
        login = PASSWORD_LOGIN_DEFAULT
        for arg in argv:
            if arg == "--set-password":
                continue
            if arg.startswith("--login="):
                login = arg.split("=", 1)[1].strip()
                continue
            sys.stderr.write("error: password must be supplied via stdin, never argv\n")
            return 2
        if sys.stdin.isatty():
            sys.stderr.write("error: --set-password expects password on stdin\n")
            return 2
        pwd_line = sys.stdin.readline().rstrip("\n").rstrip("\r")
        try:
            rec = password_set(login, pwd_line)
        except (BadRequest, OSError) as exc:
            sys.stderr.write(f"{exc}\n")
            return 2
        print(
            json.dumps(
                {"ok": True, "login": rec["login"], "algo": rec["algo"], "file": str(PASSWORD_FILE)},
                ensure_ascii=False,
            )
        )
        return 0

    sys.stderr.write("usage: server.py [--password-status | --set-password [--login=NAME] | --set-login=NAME]\n")
    return 2


def main() -> None:
    argv = sys.argv[1:]
    if argv:
        if "--setup-issue" in argv:
            raise SystemExit(_setup_api().cli_setup_issue(_SELF_MOD, argv))
        raise SystemExit(cli_password(argv))

    if not STATIC_DIR.is_dir():
        raise SystemExit(wt("web_no_static", STATIC_DIR))
    try:
        sys.stdout.reconfigure(line_buffering=True)
    except Exception:
        pass

    token = admin_token()
    local_port = int(os.getenv("GODNS_WEB_LOCAL_PORT", "") or cfg("webui_local_port", "0") or 0)
    public_port = int(os.getenv("GODNS_WEB_PORT", "") or cfg("webui_port", "0") or 0)

    if not local_port and not public_port:
        raise SystemExit(wt("web_no_ports"))

    local_srv: LocalHTTPServer | None = None
    if local_port:
        local_srv = LocalHTTPServer(("127.0.0.1", local_port), WebHandler)
        threading.Thread(target=local_srv.serve_forever, daemon=True).start()
        print(wt("web_local_entry", local_port, TOKEN_FILE), flush=True)
        print(wt("web_ssh_tunnel", local_port), flush=True)

    pub_srv = sync_public_listener(enable_manager=True, initial=True)
    active_count = (1 if local_srv is not None else 0) + (1 if pub_srv is not None else 0)
    if active_count == 0 and not local_port:
        raise SystemExit(wt("web_no_ports"))

    # токен в журнал не пишем — только путь к файлу; сам токен печатает
    # lib/webui.sh в защищённой сессии оператора
    _ = token

    global _WARMUP_ENABLED
    _WARMUP_ENABLED = True
    try:
        query_db().start()
    except Exception as exc:
        print(f"[web] querydb collector start failed: {exc}", flush=True)
    _schedule_cache_warmup(delay=0.05)
    start_bg_refresher()

    print(wt("web_started", cfg("godns_version", VERSION_FALLBACK), active_count),
          flush=True)
    last_cfg_stamp = _config_mtime_ns()
    last_setup_stamp = _setup_mtime_ns()
    try:
        while True:
            time.sleep(2.0)
            cur_stamp = _config_mtime_ns()
            cur_setup_stamp = _setup_mtime_ns()
            if cur_stamp != last_cfg_stamp or cur_setup_stamp != last_setup_stamp:
                cfg_changed = cur_stamp != last_cfg_stamp
                last_cfg_stamp = cur_stamp
                last_setup_stamp = cur_setup_stamp
                if cfg_changed:
                    invalidate_all_runtime_caches(include_expiry=True)
                    if _QUERY_DB_INST is not None:
                        try:
                            _QUERY_DB_INST.set_config(
                                max_mb=_configured_querylog_max_mb(),
                                live_enabled=_configured_querylog_live(),
                            )
                        except Exception:
                            pass
                sync_public_listener()
    except KeyboardInterrupt:
        pass
    finally:
        stop_query_db()


if __name__ == "__main__":
    main()
