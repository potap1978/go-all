#!/usr/bin/env python3
# goDNS — Copyright (c) 2026 potap1978. All rights reserved.
"""goDNS Pro Quick-Setup API & One-Time Link Engine (K-3 architecture).

Provides the isolated `/setup-<32-char-secret>/` surface inside `server.py`:
  - State persistence in `${GODNS_ETC}/setup.json` (`0600`, atomic writes under
    `fcntl.flock` on `setup.lock`). Tokens are stored ONLY as SHA-256 digests.
  - Constant-time path routing (`hmac.compare_digest`) active ONLY while
    `status == "active"`; wrong secret, finished/inactive setup, bound-IP
    mismatch, or preview-bot User-Agent -> identical silent 404.
  - Anti-preview-bot one-time link entry (`GET /setup-<secret>/?t=<token>`):
    never spends or binds a token; serves a HeroUI "Sign in" / "Войти" page with
    strict `CSP: script-src 'self'` and external `linkin.js` that redeems via
    `POST /setup-<secret>/api/setup/link` on a real user click.
  - Complete session isolation: `gd_setup` cookie scoped to `Path=/setup-<secret>/`
    and kept in a dedicated store separate from panel sessions.
  - Password step revokes all unused one-time tokens and drops all `link`
    sessions immediately, issuing a `password` session instead.
  - Complete `/api/setup/*` wizard contract + async job progress tracking +
    DNS A/AAAA & Cloudflare proxy detector + 15-min IP->domain move token +
    atomic finish handoff minting panel `gd_session` on `Path=/<webui_path>/`.
"""

from __future__ import annotations

import base64
import contextlib
import copy
import fcntl
import hashlib
import hmac
import html
import ipaddress
import json
import os
import re
import secrets
import socket
import struct
import sys
import tarfile
import tempfile
import threading
import time
import urllib.parse
from pathlib import Path
from typing import Any

# ── Constants ───────────────────────────────────────────────────────────
SCHEMA = 1
PREFIX = "/setup-"
SECRET_LEN = 32
SECRET_RE = re.compile(r"^[A-Za-z0-9_-]{32}$")
TOKEN_RE = re.compile(r"^[A-Za-z0-9_-]{20,128}$")
WHY_RE = re.compile(r"^[a-z]{1,16}$")
JOB_ID_RE = re.compile(r"^[0-9a-f]{12}$")

SETUP_COOKIE = "gd_setup"
SETUP_TTL = 24 * 3600           # 24 h link & wizard lifetime
MOVE_TTL = 15 * 60              # 15 min IP -> domain handoff token
SESSION_TTL = 12 * 3600         # 12 h setup browser session
SETUP_SESSIONS_MAX = 64
TOKENS_MAX = 20
BACKUP_MAX_BYTES = 20 * 1024 * 1024

LINK_RATE_MAX = 10
LINK_RATE_WINDOW = 15 * 60

_DEPLOY_ANSI_RE = re.compile(r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\)|[@-Z\\-_])")
_DEPLOY_LOG_MAX_LINES = 40
_DEPLOY_LOG_MAX_CHARS = 4000


def _clean_setup_deploy_log(raw_out: str) -> tuple[str, str]:
    """Strip ANSI escape sequences, CR spinner frames, and @STEP: lines from setup_deploy output.

    Returns `(full_cleaned, tail_cleaned)` where `tail_cleaned` holds at most the last 40
    non-empty lines capped at 4000 characters.
    """
    text = _DEPLOY_ANSI_RE.sub("", str(raw_out or "")).replace("\r\n", "\n")
    lines: list[str] = []
    for raw_line in text.split("\n"):
        if "\r" in raw_line:
            segs = [seg for seg in raw_line.split("\r") if seg.strip()]
            line = segs[-1] if segs else ""
        else:
            line = raw_line
        stripped = line.strip()
        if not stripped or stripped.startswith("@STEP:"):
            continue
        lines.append(line.rstrip())
    full_cleaned = "\n".join(lines)
    tail_cleaned = "\n".join(lines[-_DEPLOY_LOG_MAX_LINES:])
    if len(tail_cleaned) > _DEPLOY_LOG_MAX_CHARS:
        tail_cleaned = tail_cleaned[-_DEPLOY_LOG_MAX_CHARS:]
    return full_cleaned, tail_cleaned


def _persist_setup_deploy_log(clean_full: str, rc: int, clean_tail: str) -> None:
    """Best-effort 0600 persist of failed setup_deploy output + concise stderr summary."""
    log_dir = Path(os.getenv("GODNS_LOG_DIR") or "/var/log/godns")
    log_path = log_dir / "setup-deploy.log"
    try:
        if not log_dir.is_symlink() and not log_path.is_symlink():
            log_dir.mkdir(parents=True, exist_ok=True)
            fd, tmp_str = tempfile.mkstemp(dir=str(log_dir), prefix=".setup-deploy.")
            try:
                os.chmod(tmp_str, 0o600)
                with os.fdopen(fd, "w", encoding="utf-8") as fh:
                    if clean_full:
                        fh.write(clean_full + "\n")
                    fh.flush()
                os.chmod(tmp_str, 0o600)
                os.replace(tmp_str, log_path)
            except OSError:
                try:
                    os.unlink(tmp_str)
                except OSError:
                    pass
    except OSError:
        pass
    tail_lines = [ln.strip() for ln in clean_tail.splitlines() if ln.strip()]
    summary = " | ".join(tail_lines[-5:]) if tail_lines else "(empty output)"
    print(f"[setup] setup_deploy failed (rc={rc}): {summary[:500]}", file=sys.stderr, flush=True)

# Known link-preview & crawler bots: receive identical silent 404 on ?t=...
# without touching rate limits, tokens, or IP binding.
BOT_RE = re.compile(
    r"(telegrambot|vkshare|facebookexternalhit|facebot|slackbot|slack-imgproxy|"
    r"discordbot|twitterbot|linkedinbot|skypeuripreview|mail\.ru_bot|googlebot|"
    r"bingbot|yandex[a-z]*bot|redditbot|pinterestbot|applebot|embedly|iframely|"
    r"bot/|crawler|spider|mimecast|proofpoint|barracuda|safelinks)|^whatsapp/",
    re.I,
)

# Cloudflare published proxy ranges (IPv4 & IPv6) for orange-cloud detection.
_CF_V4 = tuple(
    ipaddress.ip_network(cidr)
    for cidr in (
        "173.245.48.0/20",
        "103.21.244.0/22",
        "103.22.200.0/22",
        "103.31.4.0/22",
        "141.101.64.0/18",
        "108.162.192.0/18",
        "190.93.240.0/20",
        "188.114.96.0/20",
        "197.234.240.0/22",
        "198.41.128.0/17",
        "162.158.0.0/15",
        "104.16.0.0/13",
        "104.24.0.0/14",
        "172.64.0.0/13",
        "131.0.72.0/22",
    )
)
_CF_V6 = tuple(
    ipaddress.ip_network(cidr)
    for cidr in (
        "2400:cb00::/32",
        "2606:4700::/32",
        "2803:f800::/32",
        "2405:b500::/32",
        "2405:8100::/32",
        "2a06:98c0::/29",
        "2c0f:f248::/32",
    )
)

DEFAULT_STATE: dict[str, Any] = {
    "schema": SCHEMA,
    "status": "off",
    "started": None,
    "updated": None,
    "finished_at": None,
    "link": {
        "secret": "",
        "expires": 0,
        "bind": False,
        "bound_ip": None,
    },
    "tokens": [],
    "password_set": False,
    "current": "welcome",
    "stages": {},
    "answers": {},
    "steps": {},
    "device_user_id": "",
}

STAGES = ("welcome", "password", "network", "cert", "upstreams", "deploy", "device", "finish")

LINK_CSP = (
    "default-src 'self'; "
    "base-uri 'none'; "
    "object-src 'none'; "
    "frame-ancestors 'none'; "
    "form-action 'self'; "
    "img-src 'self' data:; "
    "style-src 'self' 'unsafe-inline'; "
    "script-src 'self'"
)

SETUP_SPA_CSP = (
    "default-src 'self'; "
    "base-uri 'none'; "
    "object-src 'none'; "
    "frame-ancestors 'none'; "
    "form-action 'self'; "
    "img-src 'self' data:; "
    "font-src 'self'; "
    "connect-src 'self'; "
    "style-src 'self'; "
    "script-src 'self'"
)

SETUP_ALLOWED_STATIC = re.compile(
    r"^/(?:|index\.html|linkin\.js|"
    r"shared/[A-Za-z0-9_-][A-Za-z0-9_./-]{0,120}\.(?:js|css|svg|png|woff2|ico|json)|"
    r"[A-Za-z0-9_-][A-Za-z0-9_.-]{0,80}\.(?:js|css|svg|png|woff2|ico|json|webmanifest|txt))$"
)

DOMAIN_RE = re.compile(
    r"^(?=.{1,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$"
)

SILENT_404_BODY = b"<html><head><title>404 Not Found</title></head><body>404 Not Found</body></html>\n"


def _now() -> float:
    return time.time()


def _token_hash(token: str) -> str:
    return hashlib.sha256(str(token).encode("utf-8", "ignore")).hexdigest()


def _new_secret() -> str:
    return secrets.token_urlsafe(24)[:SECRET_LEN]


def is_bot(user_agent: str) -> bool:
    return bool(BOT_RE.search(user_agent or ""))


def is_cloudflare_ip(addr: str) -> bool:
    try:
        ip = ipaddress.ip_address(str(addr).strip().strip("[]"))
    except ValueError:
        return False
    nets = _CF_V6 if isinstance(ip, ipaddress.IPv6Address) else _CF_V4
    return any(ip in net for net in nets)


def _format_host_for_url(host: str) -> str:
    h = str(host or "").strip().strip("[]")
    if ":" in h:
        return f"[{h}]"
    return h


# ── State file & locking ────────────────────────────────────────────────
def state_path(srv: Any) -> Path:
    explicit = os.getenv("GODNS_SETUP_FILE", "").strip()
    if explicit:
        return Path(explicit)
    return Path(getattr(srv, "GODNS_ETC", Path("/etc/godns"))) / "setup.json"


def lock_path(srv: Any) -> Path:
    p = state_path(srv)
    return p.parent / "setup.lock"


def _ensure_etc_dir_preserving_mode(parent: Path) -> None:
    """Create parent dir as 0700 only when newly created; never clobber existing 0750 (/etc/godns) or /run."""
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


@contextlib.contextmanager
def state_locked(srv: Any):
    lp = lock_path(srv)
    _ensure_etc_dir_preserving_mode(lp.parent)
    flags = os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0)
    fd = os.open(str(lp), flags, 0o600)
    try:
        os.chmod(lp, 0o600)
    except OSError:
        pass
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        try:
            fcntl.flock(fd, fcntl.LOCK_UN)
        finally:
            os.close(fd)


def load_state(srv: Any) -> dict[str, Any]:
    p = state_path(srv)
    raw = ""
    try:
        raw = p.read_text(encoding="utf-8")
    except OSError:
        raw = ""
    try:
        doc = json.loads(raw) if raw else {}
    except ValueError:
        doc = {}
    if not isinstance(doc, dict):
        doc = {}
    out = copy.deepcopy(DEFAULT_STATE)
    for k, v in doc.items():
        if k in out and (out[k] is None or isinstance(v, type(out[k]))):
            out[k] = v
    if not isinstance(out["link"], dict):
        out["link"] = copy.deepcopy(DEFAULT_STATE["link"])
    for k, v in DEFAULT_STATE["link"].items():
        out["link"].setdefault(k, v)
    out["tokens"] = [
        t for t in out["tokens"]
        if isinstance(t, dict) and isinstance(t.get("hash"), str)
    ]
    if out["status"] == "finished":
        out["status"] = "done"
    if out["status"] not in ("off", "active", "done"):
        out["status"] = "off"
    return out


def save_state(srv: Any, doc: dict[str, Any]) -> None:
    p = state_path(srv)
    p.parent.mkdir(parents=True, exist_ok=True)
    doc["updated"] = srv.utc_now()
    srv._atomic_write_private_json(p, doc)


def update_state(srv: Any, fn) -> Any:
    with state_locked(srv):
        doc = load_state(srv)
        res = fn(doc)
        save_state(srv, doc)
        return res


def state_active(doc: dict[str, Any], now: float | None = None) -> bool:
    now = _now() if now is None else now
    return (
        doc.get("status") == "active"
        and bool(SECRET_RE.fullmatch(str(doc.get("link", {}).get("secret") or "")))
        and now < float(doc.get("link", {}).get("expires") or 0)
    )


def state_expired(doc: dict[str, Any], now: float | None = None) -> bool:
    now = _now() if now is None else now
    return (
        doc.get("status") == "active"
        and now >= float(doc.get("link", {}).get("expires") or 0)
    )


def base_of(doc: dict[str, Any]) -> str:
    return PREFIX + str(doc["link"]["secret"])


def secret_masked(doc: dict[str, Any]) -> str:
    s = str(doc.get("link", {}).get("secret") or "")
    return f"{s[:4]}••••{s[-4:]}" if len(s) >= 8 else ""


# ── Link / token operations ─────────────────────────────────────────────
def link_issue(
    doc: dict[str, Any],
    *,
    by: str = "cli",
    bind: bool | None = None,
    new_path: bool = False,
    password_already_set: bool = False,
    now: float | None = None,
) -> str | None:
    now = _now() if now is None else now
    link = doc["link"]
    if new_path or not SECRET_RE.fullmatch(str(link.get("secret") or "")) or doc.get("status") != "active":
        link["secret"] = _new_secret()
        link["bound_ip"] = None
        doc["tokens"] = []
        doc["password_set"] = bool(password_already_set)
    if doc.get("status") != "active":
        doc["status"] = "active"
        doc["started"] = doc.get("started") or time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now))
        doc["finished_at"] = None
    link["expires"] = int(now + SETUP_TTL)
    if bind is not None:
        link["bind"] = bool(bind)
        if not bind:
            link["bound_ip"] = None
    if password_already_set:
        doc["password_set"] = True
    doc["tokens"] = [
        t for t in doc["tokens"] if float(t.get("expires") or 0) > now
    ][-TOKENS_MAX:]
    if doc.get("password_set"):
        return None
    token = secrets.token_urlsafe(32)
    doc["tokens"].append(
        {
            "hash": _token_hash(token),
            "created": int(now),
            "expires": int(link["expires"]),
            "used": None,
            "revoked": False,
            "by": str(by)[:16],
            "via": "link",
        }
    )
    return token


def link_issue_move(doc: dict[str, Any], via: str, now: float | None = None) -> str:
    now = _now() if now is None else now
    doc["tokens"] = [
        t for t in doc["tokens"] if float(t.get("expires") or 0) > now
    ][-TOKENS_MAX:]
    token = secrets.token_urlsafe(32)
    exp = min(int(now + MOVE_TTL), int(float(doc["link"].get("expires") or (now + MOVE_TTL))))
    doc["tokens"].append(
        {
            "hash": _token_hash(token),
            "created": int(now),
            "expires": exp,
            "used": None,
            "revoked": False,
            "by": "move",
            "via": "password" if via == "password" else "link",
        }
    )
    return token


def link_revoke_all(doc: dict[str, Any]) -> int:
    count = 0
    for tok in doc.get("tokens") or []:
        if not tok.get("used") and not tok.get("revoked"):
            tok["revoked"] = True
            count += 1
    return count


def _find_token(
    doc: dict[str, Any], token: str, now: float, info: dict[str, Any] | None = None
) -> tuple[str, dict[str, Any] | None]:
    if not token or not TOKEN_RE.fullmatch(str(token)):
        return "unknown", None
    digest = _token_hash(token)
    for rec in doc.get("tokens") or []:
        if not hmac.compare_digest(str(rec.get("hash") or ""), digest):
            continue
        if info is not None:
            info["by"] = rec.get("by")
        if rec.get("revoked"):
            return "revoked", rec
        if rec.get("used"):
            return "used", rec
        if float(rec.get("expires") or 0) <= now or not state_active(doc, now):
            return "expired", rec
        return "ok", rec
    return "unknown", None


def link_check(
    doc: dict[str, Any], token: str, now: float | None = None, info: dict[str, Any] | None = None
) -> str:
    verdict, _ = _find_token(doc, token, _now() if now is None else now, info)
    return verdict


def link_redeem(
    doc: dict[str, Any],
    token: str,
    client_ip: str,
    now: float | None = None,
    info: dict[str, Any] | None = None,
) -> str:
    now = _now() if now is None else now
    verdict, rec = _find_token(doc, token, now, info)
    if verdict != "ok" or rec is None:
        return verdict
    rec["used"] = int(now)
    if info is not None:
        info["via"] = "password" if (rec.get("by") == "move" and rec.get("via") == "password") else "link"
    if doc["link"].get("bind") and not doc["link"].get("bound_ip"):
        doc["link"]["bound_ip"] = str(client_ip or "")
    return "ok"


def link_match(doc: dict[str, Any], path: str) -> tuple[str, str | None] | None:
    if not path.startswith(PREFIX) or doc.get("status") != "active":
        return None
    secret = str(doc.get("link", {}).get("secret") or "")
    if not SECRET_RE.fullmatch(secret):
        return None
    head = path[len(PREFIX) : len(PREFIX) + SECRET_LEN]
    if len(head) != SECRET_LEN or not hmac.compare_digest(
        head.encode("ascii", "ignore"), secret.encode("ascii")
    ):
        return None
    tail = path[len(PREFIX) + SECRET_LEN :]
    if tail == "":
        return base_of(doc), None
    if not tail.startswith("/"):
        return None
    return base_of(doc), tail


def link_allowed_ip(doc: dict[str, Any], client_ip: str) -> bool:
    link = doc.get("link") or {}
    if not link.get("bind"):
        return True
    bound = link.get("bound_ip")
    if not bound:
        return True
    return str(bound) == str(client_ip or "")


class SetupView:
    __slots__ = ("base", "path", "redirect", "expired", "doc")

    def __init__(self, base: str, path: str, redirect: bool, expired: bool, doc: dict[str, Any]):
        self.base = base
        self.path = path
        self.redirect = redirect
        self.expired = expired
        self.doc = doc


def resolve(srv: Any, path: str, client_ip: str) -> SetupView | None:
    doc = load_state(srv)
    hit = link_match(doc, path)
    if hit is None or not link_allowed_ip(doc, client_ip):
        return None
    base, rest = hit
    return SetupView(base, rest or "/", rest is None, state_expired(doc), doc)


# ── Isolated setup session store & rate limiter ─────────────────────────
class _SetupSessions:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._items: dict[str, dict[str, Any]] = {}

    def create(self, via: str, client_ip: str, now: float | None = None) -> str:
        now = _now() if now is None else now
        tok = secrets.token_urlsafe(32)
        with self._lock:
            self._prune_locked(now)
            while len(self._items) >= SETUP_SESSIONS_MAX:
                oldest = min(self._items, key=lambda k: float(self._items[k].get("created") or 0))
                self._items.pop(oldest, None)
            self._items[tok] = {
                "via": "password" if via == "password" else "link",
                "ip": str(client_ip or ""),
                "created": now,
                "expires": now + SESSION_TTL,
            }
        return tok

    def get(self, token: str, now: float | None = None) -> dict[str, Any] | None:
        if not token or not TOKEN_RE.fullmatch(token):
            return None
        now = _now() if now is None else now
        with self._lock:
            rec = self._items.get(token)
            if not rec or float(rec.get("expires") or 0) <= now:
                self._items.pop(token, None)
                return None
            return dict(rec, token=token)

    def drop(self, token: str) -> None:
        if not token:
            return
        with self._lock:
            self._items.pop(token, None)

    def drop_via(self, via: str) -> int:
        with self._lock:
            dead = [k for k, v in self._items.items() if v.get("via") == via]
            for k in dead:
                self._items.pop(k, None)
            return len(dead)

    def clear(self) -> None:
        with self._lock:
            self._items.clear()

    def _prune_locked(self, now: float) -> None:
        expired = [k for k, v in self._items.items() if float(v.get("expires") or 0) <= now]
        for k in expired:
            self._items.pop(k, None)


class _RateLimiter:
    def __init__(self, limit: int, window: float) -> None:
        self._lock = threading.Lock()
        self._limit = limit
        self._window = window
        self._hits: dict[str, list[float]] = {}

    def begin(self, key: str, now: float | None = None) -> bool:
        now = _now() if now is None else now
        cutoff = now - self._window
        with self._lock:
            arr = [x for x in self._hits.get(key, []) if x > cutoff]
            if len(arr) >= self._limit:
                self._hits[key] = arr
                return False
            arr.append(now)
            self._hits[key] = arr
            if len(self._hits) > 512:
                for old_k in [k for k, v in self._hits.items() if not v or v[-1] <= cutoff]:
                    self._hits.pop(old_k, None)
            return True

    def refund(self, key: str) -> None:
        with self._lock:
            arr = self._hits.get(key)
            if arr:
                arr.pop()

    def clear(self, key: str) -> None:
        with self._lock:
            self._hits.pop(key, None)


SETUP_SESSIONS = _SetupSessions()
LINK_RATE = _RateLimiter(LINK_RATE_MAX, LINK_RATE_WINDOW)


def cookie_token(headers: Any) -> str:
    raw = (headers.get("Cookie") if headers else "") or ""
    for part in raw.split(";"):
        name, sep, val = part.strip().partition("=")
        if sep and name.strip() == SETUP_COOKIE:
            v = val.strip().strip('"')
            if TOKEN_RE.fullmatch(v):
                return v
    return ""


def has_session(headers: Any) -> bool:
    tok = cookie_token(headers)
    return bool(tok) and SETUP_SESSIONS.get(tok) is not None


def _setup_cookie_header(token: str, base: str, is_local: bool, clear: bool = False) -> str:
    secure = "" if is_local else "Secure; "
    path = f"{base.rstrip('/')}/"
    if clear:
        return f"{SETUP_COOKIE}=; Path={path}; Max-Age=0; HttpOnly; {secure}SameSite=Lax"
    return f"{SETUP_COOKIE}={token}; Path={path}; Max-Age={SESSION_TTL}; HttpOnly; {secure}SameSite=Lax"


def _panel_finish_cookie(srv: Any, token: str, webui_path: str, is_local: bool) -> str:
    secure = "" if is_local else "Secure; "
    clean = webui_path.strip("/")
    path = f"/{clean}/" if clean else "/"
    return (
        f"{srv.SESSION_COOKIE}={token}; Path={path}; Max-Age={srv.SESSION_TTL}; "
        f"HttpOnly; {secure}SameSite=Strict"
    )


def _sanitize_setup_error(exc: BaseException, lang: str = "en") -> str:
    """Return a concise, user-safe setup error message without Python tracebacks or host paths."""
    raw = str(exc or "").strip()
    is_ru = (lang == "ru")
    if (
        not raw
        or "Traceback (" in raw
        or 'File "' in raw
        or "\n  File " in raw
        or isinstance(exc, OSError)
    ):
        return (
            "Внутренняя ошибка мастера настройки. Подробности записаны в журнал службы."
            if is_ru
            else "Setup step failed unexpectedly. Check service logs for details."
        )
    first_line = raw.splitlines()[0].strip()
    first_line = re.sub(r"/(?:etc|opt|var|run|root|tmp|home|usr)/[^\s'\"]+", "<path>", first_line)
    return first_line[:240]


_SETUP_CERTS_SCAN_LOCK = threading.Lock()
_SETUP_CERTS_SCAN_TTL = 15.0
_SETUP_CERTS_SCAN_CACHE: dict[str, Any] = {"at": 0.0, "sig": None, "data": None}


def invalidate_setup_scan_cache() -> None:
    with _SETUP_CERTS_SCAN_LOCK:
        _SETUP_CERTS_SCAN_CACHE.update({"at": 0.0, "sig": None, "data": None})


def _setup_scan_certs_cached(srv: Any) -> dict[str, Any]:
    """Short-TTL (15s) cached certificate scan shared by /api/setup/certs and check_domain_dns."""
    stat_fn = getattr(srv, "_stat_sig_ino", getattr(srv, "_stat_sig", None))
    def _s(p: Path) -> Any:
        return stat_fn(p) if callable(stat_fn) else None

    mut_gen = srv.api_mutation_gen() if hasattr(srv, "api_mutation_gen") else 0
    sig = (
        mut_gen,
        _s(srv.GODNS_CONFIG),
        _s(srv.LE_ROOT / "live"),
        _s(srv._tls_ip_dir()),
        _s(srv._tls_self_dir()),
        id(srv.bridge_data),
    )
    now_m = time.monotonic()
    with _SETUP_CERTS_SCAN_LOCK:
        if (
            _SETUP_CERTS_SCAN_CACHE.get("sig") == sig
            and isinstance(_SETUP_CERTS_SCAN_CACHE.get("data"), dict)
            and (now_m - float(_SETUP_CERTS_SCAN_CACHE.get("at") or 0.0)) < _SETUP_CERTS_SCAN_TTL
        ):
            return copy.deepcopy(_SETUP_CERTS_SCAN_CACHE["data"])

    scan: dict[str, Any] = {
        "certs": [],
        "suggested_domain": "",
        "ip_cert": {},
        "has_ip_cert": False,
        "has_self_cert": False,
    }
    rc_c, out_c = srv.bridge_data("setup_scan_certs", timeout=20)
    if rc_c == 0 and out_c.strip():
        try:
            loaded = json.loads(out_c)
            if isinstance(loaded, dict):
                scan.update(loaded)
        except ValueError:
            pass
    if rc_c == 0:
        with _SETUP_CERTS_SCAN_LOCK:
            _SETUP_CERTS_SCAN_CACHE.update({"at": time.monotonic(), "sig": sig, "data": copy.deepcopy(scan)})
    return scan


# ── Async setup job store ───────────────────────────────────────────────
class _SetupJobs:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._current: dict[str, Any] | None = None

    def status(self, job_id: str | None = None) -> dict[str, Any] | None:
        with self._lock:
            if self._current is None:
                return None
            if job_id and self._current.get("id") != job_id:
                return None
            return copy.deepcopy(self._current)

    def busy(self) -> dict[str, Any] | None:
        with self._lock:
            if self._current and self._current.get("state") in ("starting", "running"):
                return copy.deepcopy(self._current)
            return None

    def start(self, step: str, worker, initial_items: list[dict[str, Any]] | None = None, *, lang: str = "en") -> dict[str, Any]:
        with self._lock:
            if self._current and self._current.get("state") in ("starting", "running"):
                return {}
            jid = secrets.token_hex(6)
            now = _now()
            items = []
            for it in (initial_items or []):
                items.append(
                    {
                        "item": str(it.get("item") or ""),
                        "title": str(it.get("title") or it.get("item") or ""),
                        "state": str(it.get("state") or "idle"),
                        "detail": str(it.get("detail") or ""),
                        "since": now,
                    }
                )
            self._current = {
                "id": jid,
                "step": step,
                "state": "running",
                "started": now,
                "updated": now,
                "items": items,
                "result": None,
            }
            snap = copy.deepcopy(self._current)

        def _set_item(key: str, state: str, detail: str = "", title: str | None = None) -> None:
            now_t = _now()
            with self._lock:
                if not self._current or self._current.get("id") != jid:
                    return
                row = next((r for r in self._current["items"] if r["item"] == key), None)
                if row is None:
                    row = {"item": key, "title": title or key, "state": state, "detail": detail, "since": now_t}
                    self._current["items"].append(row)
                else:
                    if title:
                        row["title"] = title
                    if row["state"] != state:
                        row["since"] = now_t
                    row["state"] = state
                    row["detail"] = detail
                self._current["updated"] = now_t

        def _runner() -> None:
            try:
                ok_flag, result = worker(_set_item)
                final_state = "done" if ok_flag else "failed"
            except Exception as exc:
                final_state = "failed"
                result = {"ok": False, "error": _sanitize_setup_error(exc, lang=lang)}
            with self._lock:
                if self._current and self._current.get("id") == jid:
                    self._current["state"] = final_state
                    self._current["result"] = result
                    self._current["updated"] = _now()

        threading.Thread(target=_runner, daemon=True, name=f"godns-setup-{step}").start()
        return snap


SETUP_JOBS = _SetupJobs()

# Ephemeral in-memory staging for sensitive setup inputs (e.g. WARP+ key):
# NEVER persisted to setup.json or config.json; popped and cleared on deploy.
_SETUP_SECRETS_LOCK = threading.Lock()
_SETUP_RUNTIME_SECRETS: dict[str, str] = {}


def _stage_warp_plus_key(key: str) -> None:
    k = (key or "").strip()
    with _SETUP_SECRETS_LOCK:
        if k:
            _SETUP_RUNTIME_SECRETS["warp_plus_key"] = k
        else:
            _SETUP_RUNTIME_SECRETS.pop("warp_plus_key", None)


def _pop_staged_warp_plus_key() -> str:
    with _SETUP_SECRETS_LOCK:
        return _SETUP_RUNTIME_SECRETS.pop("warp_plus_key", "")


def _has_staged_warp_plus_key() -> bool:
    with _SETUP_SECRETS_LOCK:
        return bool(_SETUP_RUNTIME_SECRETS.get("warp_plus_key"))


# ── Anti-preview-bot HeroUI landing page ────────────────────────────────
_LINK_PAGE_HTML = """<!doctype html>
<html lang="{lang}" data-theme="dark">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
  <meta name="color-scheme" content="dark light">
  <meta name="referrer" content="no-referrer">
  <meta name="robots" content="noindex, nofollow">
  <link rel="icon" href="data:,">
  <title>{title}</title>
  <style>
    :root {{
      --bg: oklch(0.145 0.008 260);
      --surface: oklch(0.195 0.01 260);
      --fg: oklch(0.97 0.004 260);
      --muted: oklch(0.72 0.012 260);
      --line: oklch(0.30 0.012 260);
      --accent: oklch(0.64 0.145 232);
      --accent-fg: oklch(0.14 0.01 232);
      --danger: oklch(0.70 0.18 25);
    }}
    @media (prefers-color-scheme: light) {{
      :root {{
        --bg: oklch(0.97 0.004 260);
        --surface: oklch(1 0 0);
        --fg: oklch(0.20 0.01 260);
        --muted: oklch(0.47 0.012 260);
        --line: oklch(0.88 0.008 260);
        --accent: oklch(0.51 0.145 232);
        --accent-fg: oklch(0.99 0 0);
        --danger: oklch(0.55 0.20 25);
      }}
    }}
    * {{ box-sizing: border-box; }}
    html, body {{ margin: 0; min-height: 100%; background: var(--bg); color: var(--fg);
      font: 400 15px/1.5 -apple-system, BlinkMacSystemFont, "Segoe UI", Inter, sans-serif; }}
    .gd-lk {{ min-height: 100svh; display: grid; place-items: center; padding: 24px; }}
    .gd-lk__card {{ width: 100%; max-width: 410px; background: var(--surface);
      border: 1px solid var(--line); border-radius: 20px; padding: 28px 24px;
      box-shadow: 0 20px 50px oklch(0 0 0 / 0.25); }}
    .gd-lk__brand {{ display: inline-flex; align-items: center; gap: 10px;
      font-weight: 700; font-size: 15px; color: var(--fg); margin-bottom: 16px; }}
    .gd-lk__mark {{ width: 32px; height: 32px; border-radius: 10px; display: grid;
      place-items: center; background: var(--accent); color: var(--accent-fg); }}
    h1 {{ margin: 0 0 8px; font-size: 21px; line-height: 1.25; letter-spacing: -0.02em; }}
    p {{ margin: 0 0 20px; color: var(--muted); font-size: 14px; }}
    .gd-lk__btn {{ width: 100%; min-height: 46px; border: 0; border-radius: 12px;
      background: var(--accent); color: var(--accent-fg); font: 600 15px/1.2 inherit;
      cursor: pointer; transition: opacity .15s ease; }}
    .gd-lk__btn:disabled {{ opacity: .55; cursor: default; }}
    .gd-lk__err {{ margin: 14px 0 0; color: var(--danger); font-size: 13px; }}
  </style>
  <script defer src="linkin.js"></script>
</head>
<body>
  <main class="gd-lk">
    <form class="gd-lk__card" id="gd-link" method="post" action="api/setup/link" data-api="api/setup/link" data-go="./"{auto}>
      <div class="gd-lk__brand">
        <span class="gd-lk__mark" aria-hidden="true">
          <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round">
            <circle cx="12" cy="12" r="9"/><path d="M3.6 9h16.8M3.6 15h16.8M12 3a14 14 0 0 1 0 18M12 3a14 14 0 0 0 0 18"/>
          </svg>
        </span>
        <span>goDNS pro</span>
      </div>
      <h1>{title}</h1>
      <p>{desc}</p>
      <input type="hidden" name="t" value="{token}">
      <button type="submit" disabled class="gd-lk__btn">{cta}</button>
      <p class="gd-lk__err" id="gd-link-err" role="alert" hidden>{failed}</p>
      <noscript><p class="gd-lk__err">{noscript}</p></noscript>
    </form>
  </main>
</body>
</html>
"""


def render_link_page(token: str, *, auto: bool = False, lang: str = "ru") -> bytes:
    is_en = str(lang).lower().startswith("en")
    title = "goDNS pro Quick Setup" if is_en else "Быстрая настройка goDNS pro"
    desc = (
        "One-time setup link verified. Click below to start the setup wizard."
        if is_en
        else "Одноразовая ссылка подтверждена. Нажмите кнопку ниже, чтобы открыть мастер настройки."
    )
    cta = "Sign in" if is_en else "Войти"
    failed = (
        "Could not open the setup link. Request a fresh link in SSH: godns --setup-link"
        if is_en
        else "Не удалось открыть ссылку. Запросите новую в SSH: godns --setup-link"
    )
    noscript = (
        "JavaScript is required to open the one-time setup link."
        if is_en
        else "Для входа по одноразовой ссылке нужен JavaScript."
    )
    html_out = _LINK_PAGE_HTML.format(
        lang="en" if is_en else "ru",
        title=html.escape(title),
        desc=html.escape(desc),
        token=html.escape(token, quote=True),
        cta=html.escape(cta),
        failed=html.escape(failed),
        noscript=html.escape(noscript),
        auto=' data-auto=""' if auto else "",
    )
    return html_out.encode("utf-8")


# ── DNS & Cloudflare proxy check ────────────────────────────────────────
def _effective_target_ip(srv: Any, explicit_ip: str = "") -> str:
    cand = str(explicit_ip or "").strip().strip("[]")
    if cand and cand.lower() not in {"all", "*", "0.0.0.0", "::", "none", "off"}:
        try:
            return str(ipaddress.ip_address(cand))
        except ValueError:
            pass
    cbip = srv.cfg("bind_ip", "").strip().strip("[]")
    if cbip and cbip.lower() not in {"all", "*", "0.0.0.0", "none", "off"}:
        try:
            return str(ipaddress.ip_address(cbip))
        except ValueError:
            pass
    cbip6 = srv.cfg("bind_ip6", "").strip().strip("[]")
    if cbip.lower() in {"none", "off"} and cbip6 and cbip6.lower() not in {"all", "*", "::", "none", "off"}:
        try:
            return str(ipaddress.ip_address(cbip6))
        except ValueError:
            pass
    hips = srv.discover_host_ips()
    return (hips.get("v4") or hips.get("v6") or [""])[0]


def _setup_ip_map(srv: Any) -> dict[str, Any]:
    fix_raw = os.getenv("GODNS_SETUP_IPMAP_FIXTURE", "").strip()
    if fix_raw:
        try:
            loaded = json.loads(fix_raw)
            if isinstance(loaded, dict):
                loaded["multi_ip_hint"] = srv.compute_multi_ip_hint(loaded)
                return loaded
        except ValueError:
            pass
    imap = dict(srv.ip_map_cached(15.0) or {})
    imap["multi_ip_hint"] = srv.compute_multi_ip_hint(imap)
    return imap


def _cert_product_badge(item: dict[str, Any]) -> str:
    blob = f"{item.get('source', '')} {item.get('cert_path', '')}".lower()
    if "kaskad" in blob:
        return "goKaskad pro"
    if "amnezia" in blob:
        return "goAmnezia pro"
    if "gotelegram" in blob or "telegram" in blob:
        return "goTelegram pro"
    if "govless" in blob or "3x-ui" in blob or "x-ui" in blob:
        return "goVLESS pro"
    if "letsencrypt" in blob or "certbot" in blob or "acme" in blob:
        return "Let's Encrypt"
    return str(item.get("source") or "TLS")


def _check_network_port_conflict(
    imap: dict[str, Any],
    bip: str,
    bip6: str,
    doh_port: str,
    dot_enabled: bool,
    dot_port: str,
) -> dict[str, Any] | None:
    ips = [x for x in (imap.get("ips") or []) if isinstance(x, dict)]
    all_if = imap.get("all_interfaces") if isinstance(imap.get("all_interfaces"), dict) else {}

    def _busy_info(ports_dict: Any, port_str: str) -> dict[str, Any] | None:
        if not isinstance(ports_dict, dict):
            return None
        rec = ports_dict.get(str(port_str))
        if not isinstance(rec, dict):
            return None
        st = str(rec.get("state") or "free")
        if st in ("", "free", "self", "ours"):
            return None
        is_wild = (
            st == "wildcard_busy"
            or rec.get("scope") == "wildcard"
            or rec.get("bind_addr") in ("0.0.0.0", "::")
        )
        return {
            "owner": str(rec.get("owner") or rec.get("process") or "another service"),
            "wildcard": is_wild,
        }

    ports_to_check = [(doh_port, "doh")]
    if dot_enabled:
        ports_to_check.append((dot_port, "dot"))

    # IPv4 check
    if bip != "none":
        if bip == "":
            p4 = all_if.get("ports_v4") or all_if.get("ports") or {}
            rec_doh = str(all_if.get("recommended_doh_port_v4") or all_if.get("recommended_doh_port") or "4443")
        else:
            ent = next((x for x in ips if str(x.get("ip") or "") == bip), None)
            p4 = (ent.get("ports") or {}) if ent else {}
            rec_doh = str((ent.get("recommended_doh_port") if ent else None) or all_if.get("recommended_doh_port") or "4443")
        for pnum, kind in ports_to_check:
            hit = _busy_info(p4, pnum)
            if not hit and bip:
                # Check wildcard 0.0.0.0 listener if concrete IP ports map didn't duplicate it
                all_p4 = all_if.get("ports_v4") or all_if.get("ports") or {}
                w_hit = _busy_info(all_p4, pnum)
                if w_hit and w_hit.get("wildcard"):
                    hit = w_hit
            if hit:
                sug = rec_doh if kind == "doh" else ("8853" if pnum == "853" else "853")
                return {
                    "port": str(pnum),
                    "kind": kind,
                    "owner": hit["owner"],
                    "wildcard": hit["wildcard"],
                    "bind_ip": bip or "0.0.0.0",
                    "suggested_port": str(sug),
                }

    # IPv6 check (when IPv6 listener is active)
    v6_active = (bip6 not in ("", "none")) or (bip == "" and bip6 == "")
    if v6_active:
        if bip6 in ("", "all"):
            p6 = all_if.get("ports_v6") or {}
            rec_doh6 = str(all_if.get("recommended_doh_port") or "4443")
        else:
            ent6 = next((x for x in ips if str(x.get("ip") or "") == bip6), None)
            p6 = (ent6.get("ports") or {}) if ent6 else {}
            rec_doh6 = str((ent6.get("recommended_doh_port") if ent6 else None) or "4443")
        for pnum, kind in ports_to_check:
            hit6 = _busy_info(p6, pnum)
            if hit6:
                sug = rec_doh6 if kind == "doh" else ("8853" if pnum == "853" else "853")
                return {
                    "port": str(pnum),
                    "kind": kind,
                    "owner": hit6["owner"],
                    "wildcard": hit6["wildcard"],
                    "bind_ip": bip6 or "::",
                    "suggested_port": str(sug),
                }

    # Neighbour panel ports (e.g. Kaskad K-3 panel_port even while stopped)
    nbrs = imap.get("neighbours") if isinstance(imap.get("neighbours"), dict) else {}
    rec_fb = str(all_if.get("recommended_doh_port_v4") or all_if.get("recommended_doh_port") or "4443")
    for nb_id, nb in nbrs.items():
        if not isinstance(nb, dict):
            continue
        pport = str(nb.get("panel_port") or "").strip()
        if not pport:
            continue
        for pnum, kind in ports_to_check:
            if str(pnum) == pport:
                sug = rec_fb if (kind == "doh" and rec_fb != pport) else ("8443" if kind == "doh" else "8853")
                return {
                    "port": str(pnum),
                    "kind": kind,
                    "owner": str(nb.get("name") or nb_id or "neighbour panel"),
                    "wildcard": True,
                    "bind_ip": bip or "0.0.0.0",
                    "suggested_port": str(sug),
                }
    return None


def check_domain_dns(srv: Any, domain: str, *, bind_ip: str = "") -> dict[str, Any]:
    dom = str(domain or "").strip().lower().rstrip(".")
    if not dom or not DOMAIN_RE.fullmatch(dom):
        raise srv.BadRequest("invalid domain name")

    a_recs: list[str] = []
    aaaa_recs: list[str] = []
    # Optional test override for deterministic offline tests
    test_map_raw = os.getenv("GODNS_SETUP_DNS_FIXTURE", "").strip()
    cert_scan_fut = None
    bg_pool = getattr(srv, "_BG_POOL", None)
    if bg_pool is not None:
        try:
            cert_scan_fut = bg_pool.submit(_setup_scan_certs_cached, srv)
        except Exception:
            cert_scan_fut = None

    if test_map_raw:
        try:
            fix = json.loads(test_map_raw)
            rec = fix.get(dom) or {}
            a_recs = [str(x) for x in (rec.get("a") or []) if x]
            aaaa_recs = [str(x) for x in (rec.get("aaaa") or []) if x]
        except Exception:
            pass
    else:
        seen_a: set[str] = set()
        seen_aaaa: set[str] = set()

        def _dig_one(qtype: str) -> tuple[int, str]:
            rc, out, _ = srv.run(["dig", "+short", "+time=3", "+tries=1", qtype, dom], timeout=5)
            return rc, out

        dig_results: dict[str, tuple[int, str]] = {}
        if bg_pool is not None:
            try:
                f_a = bg_pool.submit(_dig_one, "A")
                f_aaaa = bg_pool.submit(_dig_one, "AAAA")
                dig_results["A"] = f_a.result()
                dig_results["AAAA"] = f_aaaa.result()
            except Exception:
                dig_results.clear()
        if not dig_results:
            dig_results["A"] = _dig_one("A")
            dig_results["AAAA"] = _dig_one("AAAA")

        for qtype, target_list, target_set in (("A", a_recs, seen_a), ("AAAA", aaaa_recs, seen_aaaa)):
            rc, out = dig_results.get(qtype, (1, ""))
            if rc == 0 and out:
                for line in out.splitlines():
                    cand = line.strip()
                    try:
                        ip_obj = ipaddress.ip_address(cand)
                    except ValueError:
                        continue
                    want_v6 = qtype == "AAAA"
                    if isinstance(ip_obj, ipaddress.IPv6Address) != want_v6:
                        continue
                    s_ip = str(ip_obj)
                    if s_ip not in target_set:
                        target_set.add(s_ip)
                        target_list.append(s_ip)
        if not a_recs and not aaaa_recs:
            try:
                infos = socket.getaddrinfo(dom, None, proto=socket.IPPROTO_TCP)
                for fam, _st, _pr, _cn, sa in infos:
                    s_ip = str(ipaddress.ip_address(sa[0]))
                    if fam == socket.AF_INET and s_ip not in seen_a:
                        seen_a.add(s_ip)
                        a_recs.append(s_ip)
                    elif fam == socket.AF_INET6 and s_ip not in seen_aaaa:
                        seen_aaaa.add(s_ip)
                        aaaa_recs.append(s_ip)
            except OSError:
                pass

    host_ips = srv.discover_host_ips()
    srv_v4 = set(host_ips.get("v4") or [])
    srv_v6 = set(host_ips.get("v6") or [])

    raw_exp = str(bind_ip or srv.cfg("bind_ip", "")).strip().strip("[]")
    exp_v4 = ""
    exp_v6 = ""
    if raw_exp and raw_exp.lower() not in {"all", "*", "0.0.0.0", "::", "none", "off"}:
        try:
            ip_o = ipaddress.ip_address(raw_exp)
            if isinstance(ip_o, ipaddress.IPv4Address):
                exp_v4 = str(ip_o)
            else:
                exp_v6 = str(ip_o)
        except ValueError:
            pass
    if not exp_v6:
        raw_b6 = srv.cfg("bind_ip6", "").strip().strip("[]")
        if raw_b6 and raw_b6.lower() not in {"all", "*", "::", "none", "off"}:
            try:
                ip_o6 = ipaddress.ip_address(raw_b6)
                if isinstance(ip_o6, ipaddress.IPv6Address):
                    exp_v6 = str(ip_o6)
            except ValueError:
                pass
    expected_ip = exp_v4 or exp_v6
    resolved_ips = list(a_recs) + list(aaaa_recs)

    cf_proxied = any(is_cloudflare_ip(ip) for ip in resolved_ips)
    points_v4_any = bool(a_recs) and any(ip in srv_v4 for ip in a_recs)
    points_v6_any = bool(aaaa_recs) and any(ip in srv_v6 for ip in aaaa_recs)
    aaaa_bad = bool(aaaa_recs) and not all(ip in srv_v6 for ip in aaaa_recs)

    wrong_bind = False
    if expected_ip:
        points_v4 = bool(exp_v4) and (exp_v4 in a_recs) and all(ip == exp_v4 for ip in a_recs)
        points_v6 = bool(exp_v6) and (exp_v6 in aaaa_recs) and all(ip == exp_v6 for ip in aaaa_recs)
        if exp_v4 and exp_v6:
            points_here = (points_v4 or points_v6) and (not a_recs or points_v4) and (not aaaa_recs or points_v6) and not cf_proxied
        elif exp_v4:
            points_here = points_v4 and not cf_proxied and not aaaa_bad
        else:
            points_here = points_v6 and not cf_proxied and not a_recs
        if not cf_proxied and resolved_ips and not points_here:
            other_srv_v4 = bool(exp_v4) and any(ip in srv_v4 and ip != exp_v4 for ip in a_recs)
            other_srv_v6 = bool(exp_v6) and any(ip in srv_v6 and ip != exp_v6 for ip in aaaa_recs)
            if ((points_v4_any or points_v6_any) and expected_ip not in resolved_ips) or other_srv_v4 or other_srv_v6:
                wrong_bind = True
    else:
        points_v4 = points_v4_any
        points_v6 = points_v6_any
        points_here = (points_v4 or points_v6) and not cf_proxied and not aaaa_bad

    existing_cert = None
    try:
        scan = cert_scan_fut.result() if cert_scan_fut is not None else _setup_scan_certs_cached(srv)
    except Exception:
        scan = _setup_scan_certs_cached(srv)
    for item in (scan.get("certs") or []):
        if isinstance(item, dict) and str(item.get("domain") or "").lower() == dom:
            existing_cert = item
            break

    if cf_proxied:
        status = "cloudflare"
    elif not a_recs and not aaaa_recs:
        status = "nxdomain"
    elif points_here:
        status = "ok"
    elif wrong_bind:
        status = "wrong_bind_ip"
    else:
        status = "mismatch"

    return {
        "domain": dom,
        "a": a_recs,
        "aaaa": aaaa_recs,
        "resolved_ips": resolved_ips,
        "expected_ip": expected_ip,
        "server_v4": sorted(srv_v4),
        "server_v6": sorted(srv_v6),
        "points_v4": points_v4,
        "points_v6": points_v6,
        "points_here": points_here,
        "wrong_bind_ip": wrong_bind,
        "cloudflare_proxied": cf_proxied,
        "existing_cert": existing_cert,
        "status": status,
    }


# ── Live DoH wire-format self-probe ─────────────────────────────────────
def _dns_query_wire(name: str = "example.com") -> bytes:
    hdr = struct.pack(">HHHHHH", 0x1234, 0x0100, 1, 0, 0, 0)
    labels = b"".join(bytes([len(p)]) + p.encode("ascii") for p in name.split(".") if p)
    return hdr + labels + b"\x00" + struct.pack(">HH", 1, 1)


def probe_doh_live(srv: Any, uid: str = "_admin") -> dict[str, Any]:
    rc, out = srv.bridge_data("setup_probe_doh", uid or "_admin", timeout=20)
    if out and out.strip():
        for line in reversed(out.strip().splitlines()):
            s = line.strip()
            if s.startswith("{") and s.endswith("}"):
                try:
                    data = json.loads(s)
                    if isinstance(data, dict):
                        return data
                except ValueError:
                    pass
    return {
        "probe_ok": rc == 0,
        "status_code": 200 if rc == 0 else 0,
        "rcode": 0 if rc == 0 else -1,
        "latency_ms": None,
        "doh_url": srv.doh_url(),
        "detail": (out or "").strip()[:300],
    }


# ── Public view of setup state ──────────────────────────────────────────
def public_state_view(srv: Any, doc: dict[str, Any]) -> dict[str, Any]:
    now = _now()
    ips = srv.discover_host_ips()
    dom_cert, _ = srv.domain_cert_paths()
    ip_cert, _ip_k, ip_kind = srv.ip_cert_paths()
    cert_mode = srv.cfg("cert_mode", "domain" if srv.cfg("domain") else "")
    ip_hours = None
    if ip_cert:
        ci = srv._cert_info_cached(ip_cert)
        exp_ep = ci.get("expires_epoch")
        if exp_ep is not None:
            ip_hours = max(0, int((float(exp_ep) - now) // 3600))
    pending_wb = str(
        (doc.get("answers") or {}).get("setup_pending_webui_bind_ip")
        if isinstance(doc.get("answers"), dict) and "setup_pending_webui_bind_ip" in (doc.get("answers") or {})
        else srv.cfg("setup_pending_webui_bind_ip", "")
    ).strip()
    active_now = state_active(doc, now)
    prot_ans = (doc.get("answers") or {}).get("protection") if isinstance(doc.get("answers"), dict) else {}
    sni_eligible = False
    sni_ineligible_reason = ""
    sni_spoof_ipv4 = ""
    sni_presets_catalog: list[dict[str, Any]] = []
    sni_presets_cur: list[str] = []
    sni_cfg: dict[str, Any] = {}
    try:
        sni_eligible, sni_ineligible_reason, _sni_dp, sni_spoof_ipv4, _sni_v6 = srv._sni_eligibility()
        cat = srv._sni_catalog_mod()
        sni_presets_catalog = [
            {"id": m["id"], "name": m["name"], "domain_count": len(m["domains"])}
            for m in cat.list_presets()
        ]
        sni_cfg = srv._sni_read_json_nosymlink(srv.SNI_CONFIG_FILE)
        raw_p = (
            prot_ans.get("sni_presets")
            if (active_now and isinstance(prot_ans, dict) and isinstance(prot_ans.get("sni_presets"), list))
            else sni_cfg.get("presets")
        )
        if not isinstance(raw_p, list) and isinstance(prot_ans, dict):
            raw_p = prot_ans.get("sni_presets")
        if isinstance(raw_p, list):
            sni_presets_cur = [p for p in raw_p if isinstance(p, str) and p in cat.PRESETS]
        else:
            sni_presets_cur = list(cat.DEFAULT_PRESETS)
    except Exception:
        sni_eligible = False
        sni_ineligible_reason = "sni_unavailable"
    if active_now and isinstance(prot_ans, dict) and isinstance(prot_ans.get("sni_enabled"), bool):
        sni_enabled = bool(prot_ans["sni_enabled"])
    else:
        sni_enabled = srv.cfg("sni_proxy_enabled", "no") == "yes"
    if active_now and isinstance(prot_ans, dict) and prot_ans.get("sni_exit_mode") in ("direct", "warp"):
        sni_exit_mode = str(prot_ans["sni_exit_mode"])
    else:
        raw_cfg_exit = str(sni_cfg.get("exit_mode") or "direct").strip().lower()
        sni_exit_mode = "warp" if raw_cfg_exit == "warp" else "direct"
    try:
        warp_addr = srv._warp_configured_addr(sni_cfg)
        warp_port = int(srv._warp_configured_port(sni_cfg))
        warp_detected = bool(srv._warp_socks5_detected(warp_addr))
    except Exception:
        warp_port = 40000
        warp_detected = False
    try:
        gh_token_available = bool(srv.github_read_token()[0])
    except Exception:
        gh_token_available = False
    return {
        "status": doc["status"],
        "active": active_now,
        "expires": int(doc["link"].get("expires") or 0),
        "expires_in": max(0, int(float(doc["link"].get("expires") or 0) - now)),
        "bind": bool(doc["link"].get("bind")),
        "password_set": bool(doc.get("password_set")),
        "current": doc.get("current") or "welcome",
        "stages": dict(doc.get("stages") or {}),
        "answers": dict(doc.get("answers") or {}),
        "steps": dict(doc.get("steps") or {}),
        "device_user_id": str(doc.get("device_user_id") or ""),
        "started": doc.get("started"),
        "updated": doc.get("updated"),
        "job": SETUP_JOBS.status(),
        "lang": srv.panel_lang(),
        "sni_eligible": bool(sni_eligible),
        "sni_ineligible_reason": str(sni_ineligible_reason or ""),
        "sni_spoof_ipv4": str(sni_spoof_ipv4 or ""),
        "sni_enabled": bool(sni_enabled),
        "sni_exit_mode": sni_exit_mode,
        "sni_presets": sni_presets_cur,
        "sni_presets_catalog": sni_presets_catalog,
        "warp_detected": warp_detected,
        "warp_port": warp_port,
        "gh_token_available": gh_token_available,
        "server": {
            "version": srv.cfg("godns_version", srv.VERSION_FALLBACK),
            "domain": srv.cfg("domain", ""),
            "cert_mode": cert_mode,
            "cert_host": srv.cfg("cert_host", ""),
            "has_domain_cert": bool(dom_cert),
            "ip_cert_kind": ip_kind,
            "ip_cert_hours": ip_hours,
            "has_ip_cert": bool(ip_cert),
            "fingerprint": srv.cert_sha256_fingerprint(ip_cert) if ip_kind == "self" else "",
            "doh_port": srv.cfg("doh_port", "443"),
            "dot_port": srv.cfg("dot_port", "853"),
            "dot_enabled": srv.cfg("dot_enabled", "yes") == "yes",
            "doh_url": srv.doh_url(),
            "webui_port": srv.cfg("webui_port", ""),
            "webui_local_port": srv.cfg("webui_local_port", ""),
            "bind_ip": srv.cfg("bind_ip", ""),
            "bind_ip6": srv.cfg("bind_ip6", ""),
            "webui_bind_ip": pending_wb or srv.cfg("webui_bind_ip", ""),
            "setup_pending_webui_bind_ip": pending_wb,
            "target_ip": _effective_target_ip(srv),
            "upstream_ids": [i for i in srv.cfg("upstream_ids", "").split(",") if i.strip()],
            "policy": srv.cfg("policy", "fastest"),
            "filters_enabled": srv.cfg("filters_enabled", "no") == "yes",
            "filters_schedule": srv.cfg("filters_schedule", "off"),
            "ratelimit_qps": srv.cfg("ratelimit_qps", "200"),
            "ips": ips,
            "service": srv.service_state(),
        },
    }


# ── Safe tar.gz validation for 20 MB backup restore ─────────────────────
def _validate_backup_tarball(raw: bytes) -> None:
    if len(raw) < 4 or raw[:2] != b"\x1f\x8b":
        raise ValueError("uploaded file is not a valid .tar.gz archive")
    fd, tmp_p = tempfile.mkstemp(prefix=".godns-bk-check.", suffix=".tar.gz")
    try:
        os.chmod(tmp_p, 0o600)
        with os.fdopen(fd, "wb") as fh:
            fh.write(raw)
        with tarfile.open(tmp_p, "r:gz") as tf:
            members = tf.getmembers()
            if not members or len(members) > 500:
                raise ValueError("archive member count out of bounds")
            total_unpacked = 0
            for m in members:
                if m.isdev() or m.isfifo():
                    raise ValueError("archive contains forbidden special file")
                if m.issym() or m.islnk():
                    raise ValueError("archive contains forbidden symlink/hardlink")
                name = m.name.replace("\\", "/")
                if name.startswith("/") or ".." in name.split("/"):
                    raise ValueError("archive contains unsafe path traversal")
                total_unpacked += max(0, int(m.size or 0))
                if total_unpacked > 100 * 1024 * 1024:
                    raise ValueError("archive exceeds unpacked size limit")
    except (tarfile.TarError, OSError) as exc:
        raise ValueError(f"corrupted .tar.gz archive: {exc}")
    finally:
        try:
            os.unlink(tmp_p)
        except OSError:
            pass


# ── HTTP dispatch inside server.py WebHandler ───────────────────────────
def _send_silent_404(handler: Any) -> None:
    handler.close_connection = True
    handler._conn_close_sent = True
    handler.send_response(404)
    handler.send_header("Content-Type", "text/html; charset=utf-8")
    handler.send_header("Cache-Control", "no-store")
    handler.send_header("Connection", "close")
    handler.send_header("Content-Length", str(len(SILENT_404_BODY)))
    handler.end_headers()
    handler._write_body(SILENT_404_BODY)


def _send_setup_redirect(handler: Any, location: str, status: int = 303) -> None:
    handler.send_response(status)
    handler.send_header("Location", location)
    handler.send_header("Cache-Control", "no-store")
    handler.send_header("Referrer-Policy", "no-referrer")
    handler.send_header("Content-Length", "0")
    handler.end_headers()


def _send_link_html(handler: Any, body: bytes, status: int = 200) -> None:
    # Override default CSP for the link-redeem page with strict script-src 'self'.
    handler._security_headers_sent = True
    handler.send_response(status)
    handler.send_header("Content-Type", "text/html; charset=utf-8")
    handler.send_header("Cache-Control", "no-store")
    handler.send_header("Pragma", "no-cache")
    handler.send_header("Referrer-Policy", "no-referrer")
    handler.send_header("X-Robots-Tag", "noindex, nofollow")
    handler.send_header("X-Content-Type-Options", "nosniff")
    handler.send_header("Cross-Origin-Opener-Policy", "same-origin")
    handler.send_header("Content-Security-Policy", LINK_CSP)
    if handler._should_send_hsts():
        handler.send_header("Strict-Transport-Security", "max-age=31536000")
    handler.send_header("Content-Length", str(len(body)))
    handler.end_headers()
    handler._write_body(body)


_SETUP_VER_LOCK = threading.Lock()
_SETUP_VER_CACHE: tuple[Any, str] = (None, "1")


def _setup_assets_ver(srv: Any) -> str:
    global _SETUP_VER_CACHE
    setup_dir = srv.STATIC_DIR / "setup"
    sig = []
    for name in ("qs.css", "setup.js", "linkin.js"):
        p = setup_dir / name
        try:
            st = p.stat()
            sig.append((name, st.st_mtime_ns, st.st_size))
        except OSError:
            sig.append((name, 0, 0))
    sig_t = tuple(sig)
    with _SETUP_VER_LOCK:
        if _SETUP_VER_CACHE[0] == sig_t:
            return _SETUP_VER_CACHE[1]
    h = hashlib.sha256()
    for name, _, _ in sig_t:
        try:
            h.update((setup_dir / name).read_bytes())
        except OSError:
            pass
    ver = h.hexdigest()[:10]
    with _SETUP_VER_LOCK:
        _SETUP_VER_CACHE = (sig_t, ver)
    return ver


def _serve_setup_static(srv: Any, handler: Any, rel_path: str, query: str) -> None:
    if not SETUP_ALLOWED_STATIC.fullmatch(rel_path):
        _send_silent_404(handler)
        return
    clean = rel_path.lstrip("/") or "index.html"
    if clean.startswith("shared/"):
        sub = clean[len("shared/") :]
        handler.send_static("/" + sub, query)
        return
    setup_dir = (srv.STATIC_DIR / "setup").resolve()
    try:
        target = (setup_dir / clean).resolve()
    except (OSError, RuntimeError):
        _send_silent_404(handler)
        return
    if target != setup_dir and not target.is_relative_to(setup_dir):
        _send_silent_404(handler)
        return
    if not target.is_file():
        # Allow fallback to shared root static assets like styles.css / favicon.svg
        if "/" not in clean and (srv.STATIC_DIR / clean).is_file():
            handler.send_static("/" + clean, query)
            return
        _send_silent_404(handler)
        return
    setup_ver = _setup_assets_ver(srv)
    if clean == "index.html":
        try:
            txt = target.read_text(encoding="utf-8")
        except OSError:
            _send_silent_404(handler)
            return
        txt = txt.replace("__GODNS_V__", setup_ver).replace("__GODNS_LANG__", srv.panel_lang())
        raw = txt.encode("utf-8")
        use_gz = handler._accepts_gzip() and len(raw) >= 1024
        body = srv.gzip.compress(raw, compresslevel=5) if use_gz else raw
        handler._security_headers_sent = True
        handler.send_response(200)
        handler.send_header("Content-Type", "text/html; charset=utf-8")
        handler.send_header("Cache-Control", "no-store")
        handler.send_header("Referrer-Policy", "no-referrer")
        handler.send_header("X-Robots-Tag", "noindex, nofollow")
        handler.send_header("X-Content-Type-Options", "nosniff")
        handler.send_header("Cross-Origin-Opener-Policy", "same-origin")
        handler.send_header("Content-Security-Policy", SETUP_SPA_CSP)
        if handler._should_send_hsts():
            handler.send_header("Strict-Transport-Security", "max-age=31536000")
        handler.send_header("Vary", "Accept-Encoding")
        if use_gz:
            handler.send_header("Content-Encoding", "gzip")
        handler.send_header("Content-Length", str(len(body)))
        handler.end_headers()
        handler._write_body(body)
        return
    # Serve qs.css / setup.js / linkin.js with immutable caching when ?v= matches setup_ver
    entry = srv._static_entry(target)
    if entry is None:
        _send_silent_404(handler)
        return
    mime = "text/javascript; charset=utf-8" if target.suffix == ".js" else (
        "text/css; charset=utf-8" if target.suffix == ".css" else (
            "image/svg+xml" if target.suffix == ".svg" else "application/octet-stream"
        )
    )
    q_ver = ""
    if query:
        try:
            q_ver = (urllib.parse.parse_qs(query).get("v") or [""])[0].strip()
        except Exception:
            q_ver = ""
    is_imm = bool(q_ver and q_ver in (setup_ver, entry.get("ver")))
    cache_ctrl = "private, max-age=86400, immutable" if is_imm else "private, no-cache"
    etag = entry["etag"]
    if srv._etag_matches(handler.headers.get("If-None-Match") or "", etag):
        handler.send_response(304)
        handler.send_header("ETag", etag)
        handler.send_header("Cache-Control", cache_ctrl)
        handler.send_header("Vary", "Accept-Encoding")
        handler.send_header("Content-Length", "0")
        handler.end_headers()
        return
    use_gz = handler._accepts_gzip() and entry["gz"] is not None
    body = entry["gz"] if use_gz else entry["raw"]
    handler.send_response(200)
    handler.send_header("Content-Type", mime)
    handler.send_header("ETag", etag)
    handler.send_header("Cache-Control", cache_ctrl)
    handler.send_header("Vary", "Accept-Encoding")
    if use_gz:
        handler.send_header("Content-Encoding", "gzip")
    handler.send_header("Content-Length", str(len(body)))
    handler.end_headers()
    handler._write_body(body)


def _require_setup_session(
    srv: Any, handler: Any, view: SetupView, *, require_password: bool = False
) -> dict[str, Any] | None:
    if view.expired:
        handler.send_json(
            {"ok": False, "error": "setup link expired", "reason": "expired"},
            status=410,
        )
        return None
    tok = cookie_token(handler.headers)
    sess = SETUP_SESSIONS.get(tok) if tok else None
    if sess is None:
        reason = "password" if view.doc.get("password_set") else "link"
        handler.send_json(
            {"ok": False, "error": "setup authentication required", "auth": "required", "reason": reason},
            status=401,
        )
        return None
    if require_password and not load_state(srv).get("password_set"):
        handler.send_json(
            {"ok": False, "error": "admin password must be configured first", "reason": "password_first"},
            status=409,
        )
        return None
    return sess


def _require_setup_csrf(handler: Any) -> bool:
    if handler.command not in {"POST", "PUT", "PATCH", "DELETE"}:
        return True
    if handler.headers.get("X-GoDNS-Admin") != "1":
        handler.send_error_json(403, "missing write guard")
        return False
    sfs = (handler.headers.get("Sec-Fetch-Site") or "").strip().lower()
    if sfs and sfs not in {"same-origin", "none"}:
        handler.send_error_json(403, "cross-site request blocked")
        return False
    return True


def _read_json_limit(handler: Any, srv: Any, max_bytes: int = 1024 * 1024) -> dict[str, Any]:
    length_raw = handler.headers.get("Content-Length", "0") or "0"
    try:
        length = int(length_raw)
    except (TypeError, ValueError):
        raise srv.BadRequest("bad Content-Length")
    if length > max_bytes:
        raise srv.BadRequest("request body too large")
    if length <= 0:
        return {}
    try:
        raw = handler.rfile.read(length)
    except OSError:
        raise srv.BadRequest("body read failed")
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError, RecursionError):
        raise srv.BadRequest("malformed JSON body")
    if not isinstance(data, dict):
        raise srv.BadRequest("JSON body must be an object")
    return data


def _read_raw_limit(handler: Any, srv: Any, max_bytes: int) -> bytes:
    length_raw = handler.headers.get("Content-Length", "0") or "0"
    try:
        length = int(length_raw)
    except (TypeError, ValueError):
        raise srv.BadRequest("bad Content-Length")
    if length <= 0:
        raise srv.BadRequest("empty body")
    if length > max_bytes:
        raise srv.BadRequest("request body exceeds 20 MB limit")
    try:
        return handler.rfile.read(length)
    except OSError:
        raise srv.BadRequest("body read failed")


def _setup_public_origin(srv: Any, handler: Any, fallback_host: str) -> str:
    raw_host = (handler.headers.get("Host") or "").strip() if handler and getattr(handler, "headers", None) else ""
    scheme = "http" if (handler and handler.is_local_listener()) else "https"
    if raw_host and "\r" not in raw_host and "\n" not in raw_host and "/" not in raw_host:
        return f"{scheme}://{raw_host}"
    host = (fallback_host or "").strip()
    if not host:
        return ""
    port = str(srv.cfg("webui_port", "") or "").strip()
    h_fmt = _format_host_for_url(host)
    if port and port != "443":
        return f"https://{h_fmt}:{port}"
    return f"https://{h_fmt}"


def _build_device_payload(srv: Any, handler: Any, uid: str, can_undo: bool, base_path: str = "") -> dict[str, Any]:
    dom = srv.cfg("domain", "").strip()
    cert_mode = srv.cfg("cert_mode", "domain" if dom else "")
    dot_on = srv.cfg("dot_enabled", "no") == "yes"
    dot_port = srv.cfg("dot_port", "853")
    d_url = srv.doh_url()
    user_info: dict[str, Any] = {"id": uid or "_admin", "name": "Admin", "filter_mode": "global"}

    if uid and uid != "_admin":
        uobj = srv._fetch_single_user(uid) if hasattr(srv, "_fetch_single_user") else None
        if not isinstance(uobj, dict):
            code_u, out_u = srv.bridge_data("user_get", uid, timeout=20)
            if code_u == 0 and out_u.strip():
                try:
                    loaded_u = json.loads(out_u)
                    if isinstance(loaded_u, dict):
                        uobj = loaded_u
                except ValueError:
                    uobj = None
        if isinstance(uobj, dict):
            user_info = uobj
            if uobj.get("doh_url"):
                d_url = str(uobj["doh_url"])

    dot_host = str(user_info.get("dot_host") or dom or "")
    if cert_mode == "ip":
        android: dict[str, Any] = {"state": "ip_mode", "host": ""}
    elif dot_on and dot_port == "853" and dot_host:
        android = {"state": "ok", "host": dot_host, "svg": srv._qr_svg(dot_host)}
    elif dot_on:
        android = {"state": "badport", "port": dot_port}
    else:
        android = {"state": "nodot"}

    ios: dict[str, Any] = {}
    profile_host = dom or srv.cfg("cert_host", "").strip()
    if profile_host:
        tmp_prof = ""
        try:
            data_p = b""
            if hasattr(srv, "_build_mobileconfig_bytes"):
                eff_path = str(user_info.get("path") or user_info.get("doh_path") or "").lstrip("/")
                if not eff_path:
                    eff_path = srv.cfg("doh_path", "").lstrip("/")
                built_mc = srv._build_mobileconfig_bytes(
                    uid or "_admin",
                    str(user_info.get("name") or "Admin"),
                    eff_path,
                    dot_host if dot_on else "",
                )
                if isinstance(built_mc, bytes) and built_mc:
                    data_p = built_mc
            if not data_p:
                fd, tmp_prof = tempfile.mkstemp(prefix=".godns-prof.", suffix=".mobileconfig")
                os.close(fd)
                os.chmod(tmp_prof, 0o600)
                if uid and uid != "_admin":
                    rc_p, _ = srv.bridge("user_profile", tmp_prof, uid, timeout=30)
                    data_p = Path(tmp_prof).read_bytes() if (rc_p == 0 and os.path.isfile(tmp_prof)) else b""
                else:
                    rc_p, out_p = srv.bridge("phone_profile", timeout=30)
                    pp = (out_p or "").strip().splitlines()[-1] if (out_p or "").strip() else ""
                    data_p = Path(pp).read_bytes() if (rc_p == 0 and pp and os.path.isfile(pp)) else b""
            if data_p:
                tok_dl = srv._profile_token_new(data_p, uses=3)
                tok_qr = srv._profile_token_new(data_p, uses=3)
                origin = _setup_public_origin(srv, handler, profile_host)
                bpath = (base_path or "").rstrip("/")
                if origin and bpath:
                    dl_url = f"{origin}{bpath}/api/setup/profile?t={tok_dl}"
                    qr_url = f"{origin}{bpath}/api/setup/profile?t={tok_qr}"
                else:
                    dl_url = f"./api/setup/profile?t={tok_dl}"
                    qr_url = dl_url
                ios = {"url": qr_url, "download_url": dl_url, "svg": srv._qr_svg(qr_url) if qr_url else ""}
        except OSError:
            pass
        finally:
            if tmp_prof:
                try:
                    os.unlink(tmp_prof)
                except OSError:
                    pass

    snippets = {}
    for kind in ("routers", "os", "browsers"):
        try:
            snippets[kind] = srv._snippet_for_user(kind, uid or "_admin")
        except Exception:
            snippets[kind] = ""

    return {
        "user": user_info,
        "doh_url": d_url,
        "qr_doh_svg": srv._qr_svg(d_url) if d_url else "",
        "dot_enabled": dot_on,
        "dot_host": dot_host,
        "cert_mode": cert_mode,
        "android": android,
        "ios": ios,
        "snippets": snippets,
        "can_undo": can_undo,
    }


def dispatch(srv: Any, handler: Any, parsed: urllib.parse.ParseResult) -> None:
    """Entry point called by WebHandler._dispatch() for ANY path starting with `/setup-`."""
    if not handler.host_allowed():
        handler.send_error_json(403, "host not allowed")
        return
    if not handler.origin_allowed(parsed.path):
        handler.send_error_json(403, "origin not allowed")
        return

    view = resolve(srv, parsed.path, handler.client_ip())
    if view is None:
        _send_silent_404(handler)
        return

    if view.redirect:
        loc = view.base + "/" + (f"?{parsed.query}" if parsed.query else "")
        _send_setup_redirect(handler, loc, status=303)
        return

    subpath = view.path
    # Strictly isolate: panel /api/* MUST NEVER be reachable under /setup-<secret>/
    if subpath.startswith("/api/"):
        is_profile_alias = (subpath == "/api/phone/profile" and handler.command in {"GET", "HEAD"})
        if not subpath.startswith("/api/setup/") and not is_profile_alias:
            _send_silent_404(handler)
            return
        if handler.command in {"GET", "HEAD"}:
            _handle_get_api(srv, handler, view, parsed, subpath)
        elif handler.command == "POST":
            _handle_post_api(srv, handler, view, parsed, subpath)
        else:
            handler.send_error_json(405, "method not allowed")
        return

    if handler.command not in {"GET", "HEAD"}:
        handler.send_error_json(405, "method not allowed")
        return

    # Anti-preview-bot GET /setup-<secret>/?t=<token>
    if subpath in ("/", "/index.html"):
        qs = urllib.parse.parse_qs(parsed.query or "")
        tok = (qs.get("t") or [""])[0].strip()
        if tok:
            if is_bot(handler.headers.get("User-Agent") or ""):
                _send_silent_404(handler)
                return
            cip = handler.client_ip()
            if not LINK_RATE.begin(cip):
                _send_setup_redirect(handler, f"{view.base}/?link=limit")
                return
            if view.expired:
                _send_setup_redirect(handler, f"{view.base}/?link=expired")
                return
            info: dict[str, Any] = {}
            verdict = link_check(view.doc, tok, info=info)
            if verdict != "ok" and info.get("by") == "move":
                verdict = "revoked"
            if verdict != "ok":
                _send_setup_redirect(handler, f"{view.base}/?link={verdict}")
                return
            LINK_RATE.refund(cip)
            body = render_link_page(tok, auto=(info.get("by") == "move"), lang=srv.panel_lang())
            _send_link_html(handler, body, status=200)
            return

    _serve_setup_static(srv, handler, subpath, parsed.query)


def _handle_get_api(
    srv: Any,
    handler: Any,
    view: SetupView,
    parsed: urllib.parse.ParseResult,
    path: str,
) -> None:
    if path in ("/api/setup/profile", "/api/phone/profile"):
        # Token-authorized Apple .mobileconfig download (no desktop session cookie required
        # so an iPhone camera scanning the QR over HTTPS downloads the profile directly).
        q = urllib.parse.parse_qs(parsed.query or "")
        tok = (q.get("t") or [""])[0].strip()
        data = srv._profile_token_take(tok) if tok else None
        if not data:
            handler.send_error_json(404, "not found")
            return
        handler._security_headers_sent = True
        handler.send_response(200)
        handler.send_header("Content-Type", "application/x-apple-aspen-config")
        handler.send_header("Content-Disposition", 'attachment; filename="godns-doh.mobileconfig"')
        handler.send_header("Cache-Control", "no-store")
        handler.send_header("Referrer-Policy", "no-referrer")
        handler.send_header("X-Content-Type-Options", "nosniff")
        handler.send_header("Content-Length", str(len(data)))
        handler.end_headers()
        try:
            handler._write_body(data)
        except Exception:
            pass
        return

    if path == "/api/setup/session":
        tok = cookie_token(handler.headers)
        sess = SETUP_SESSIONS.get(tok) if tok else None
        doc = view.doc
        reason = None
        if view.expired:
            reason = "expired"
        elif sess is None:
            reason = "password" if doc.get("password_set") else "link"
        handler.send_json(
            {
                "ok": True,
                "auth": sess is not None and not view.expired,
                "via": (sess or {}).get("via"),
                "reason": reason,
                "password_set": bool(doc.get("password_set")),
                "login": srv.password_login() if sess else None,
                "expires_in": max(0, int(float(doc["link"].get("expires") or 0) - _now())),
                "lang": srv.panel_lang(),
                "version": srv.cfg("godns_version", srv.VERSION_FALLBACK),
            }
        )
        return

    if path == "/api/setup/state":
        if _require_setup_session(srv, handler, view) is None:
            return
        doc = load_state(srv)
        out = public_state_view(srv, doc)
        out["ok"] = True
        handler.send_json(out)
        return

    if path == "/api/setup/job":
        if _require_setup_session(srv, handler, view) is None:
            return
        qs = urllib.parse.parse_qs(parsed.query or "")
        jid = (qs.get("id") or [""])[0].strip() or None
        handler.send_json({"ok": True, "job": SETUP_JOBS.status(jid)})
        return

    if path == "/api/setup/scan":
        if _require_setup_session(srv, handler, view, require_password=True) is None:
            return
        imap = _setup_ip_map(srv)
        handler.send_json({"ok": True, "ip_map": imap, "multi_ip_hint": imap.get("multi_ip_hint") or {}})
        return

    if path == "/api/setup/certs":
        if _require_setup_session(srv, handler, view, require_password=True) is None:
            return
        scan = _setup_scan_certs_cached(srv)
        enriched_certs = []
        for item in (scan.get("certs") or []):
            if isinstance(item, dict):
                c_copy = dict(item)
                c_copy["product"] = _cert_product_badge(c_copy)
                c_copy["read_only"] = True
                enriched_certs.append(c_copy)
        scan["certs"] = enriched_certs
        ip_c, _k, ip_kind = srv.ip_cert_paths()
        scan["ip_cert_kind"] = ip_kind
        scan["fingerprint"] = srv.cert_sha256_fingerprint(ip_c) if ip_kind == "self" else ""
        scan["bind_ip"] = srv.cfg("bind_ip", "")
        scan["target_ip"] = _effective_target_ip(srv)
        scan["ok"] = True
        handler.send_json(scan)
        return

    if path == "/api/setup/upstreams":
        if _require_setup_session(srv, handler, view, require_password=True) is None:
            return
        with srv._MEASURE_LOCK:
            measure = dict(srv._MEASURE)
        handler.send_json(
            {
                "ok": True,
                "catalog": srv.upstream_catalog(),
                "current": [i for i in srv.cfg("upstream_ids", "").split(",") if i.strip()],
                "policy": srv.cfg("policy", "fastest") or "fastest",
                "measure": measure,
            }
        )
        return

    if path == "/api/setup/handshake":
        if _require_setup_session(srv, handler, view, require_password=True) is None:
            return
        doc = load_state(srv)
        uid = str(doc.get("device_user_id") or "_admin")
        q_total = 0
        q_user = 0
        try:
            st = srv.stats_payload() if hasattr(srv, "stats_payload") else None
            if isinstance(st, dict):
                for w in (st.get("windows") or []):
                    if isinstance(w, dict) and w.get("name") == "1h" and w.get("count") is not None:
                        q_total = int(w["count"])
                        break
            if q_total <= 0 and hasattr(srv, "query_db"):
                bstats = srv.query_db().bus.stats()
                if isinstance(bstats, dict):
                    q_total = max(q_total, int(bstats.get("total") or 0))
        except Exception:
            pass
        try:
            if uid and uid != "_admin" and srv.USER_STATS_FILE.is_file():
                for line in srv.USER_STATS_FILE.read_text(encoding="utf-8", errors="ignore").splitlines():
                    parts = line.split("\t")
                    if len(parts) >= 3 and parts[1] == uid and parts[2].isdigit():
                        q_user += int(parts[2])
        except OSError:
            pass
        last_probe = (doc.get("steps") or {}).get("handshake_probe")
        connected = q_user > 0 or q_total > 0 or bool(last_probe and last_probe.get("probe_ok"))
        handler.send_json(
            {
                "ok": True,
                "service": srv.service_state(),
                "connected": connected,
                "queries_total": q_total,
                "user_queries": q_user,
                "last_probe": last_probe,
                "doh_url": srv.doh_url(),
            }
        )
        return

    _send_silent_404(handler)


def _handle_post_api(
    srv: Any,
    handler: Any,
    view: SetupView,
    parsed: urllib.parse.ParseResult,
    path: str,
) -> None:
    _ = parsed
    # 1) POST /api/setup/link — one-time link redemption (anti-preview-bot)
    if path == "/api/setup/link":
        if is_bot(handler.headers.get("User-Agent") or ""):
            _send_silent_404(handler)
            return
        ctype = (handler.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
        if ctype in ("application/x-www-form-urlencoded", "multipart/form-data"):
            handler.send_error_json(403, "JavaScript required")
            return
        if not _require_setup_csrf(handler):
            return
        if ctype != "application/json":
            _send_silent_404(handler)
            return
        try:
            body = _read_json_limit(handler, srv, 16 * 1024)
        except srv.BadRequest:
            _send_silent_404(handler)
            return
        tok = body.get("t")
        if not isinstance(tok, str) or not TOKEN_RE.fullmatch(tok):
            _send_silent_404(handler)
            return
        cip = handler.client_ip()
        if not LINK_RATE.begin(cip):
            handler.send_json({"ok": False, "link": "limit"}, status=429)
            return
        if view.expired:
            handler.send_json({"ok": False, "link": "expired"}, status=410)
            return
        info: dict[str, Any] = {}
        verdict = update_state(srv, lambda d: link_redeem(d, tok, cip, info=info))
        if verdict != "ok" and info.get("by") == "move":
            verdict = "revoked"
        if verdict != "ok":
            why = verdict if WHY_RE.fullmatch(str(verdict)) else "expired"
            handler.send_json({"ok": False, "link": why}, status=410)
            return
        LINK_RATE.clear(cip)
        old_tok = cookie_token(handler.headers)
        if old_tok:
            SETUP_SESSIONS.drop(old_tok)
        new_sess = SETUP_SESSIONS.create(info.get("via") or "link", cip)
        cookie = _setup_cookie_header(new_sess, view.base, handler.is_local_listener())
        handler.send_json({"ok": True, "via": info.get("via") or "link"}, extra_headers=[("Set-Cookie", cookie)])
        return

    # 2) POST /api/setup/login — password login after password stage is complete
    if path == "/api/setup/login":
        if not _require_setup_csrf(handler):
            return
        if view.expired:
            handler.send_json({"ok": False, "error": "setup link expired", "reason": "expired"}, status=410)
            return
        if not view.doc.get("password_set"):
            handler.send_json({"ok": False, "error": "password not set yet", "reason": "link"}, status=409)
            return
        body = _read_json_limit(handler, srv, 16 * 1024)
        login = str(body.get("login") or "").strip()
        pwd = str(body.get("password") or "")
        if len(pwd) > 256 or len(login) > 64:
            handler.send_error_json(400, "invalid credentials format")
            return
        cip = handler.client_ip()
        allowed, wait_sec = srv.password_attempt_begin(cip)
        if not allowed:
            handler.send_json(
                {"ok": False, "error": "too many login attempts", "retry_after": wait_sec, "auth": "limit"},
                status=429,
            )
            return
        if not srv.password_verify(login, pwd):
            handler.send_json({"ok": False, "error": "wrong login or password", "auth": "failed"}, status=401)
            return
        srv.password_attempts_clear(cip)
        old_tok = cookie_token(handler.headers)
        if old_tok:
            SETUP_SESSIONS.drop(old_tok)
        new_sess = SETUP_SESSIONS.create("password", cip)
        cookie = _setup_cookie_header(new_sess, view.base, handler.is_local_listener())
        handler.send_json({"ok": True, "via": "password"}, extra_headers=[("Set-Cookie", cookie)])
        return

    # 3) POST /api/setup/logout
    if path == "/api/setup/logout":
        if not _require_setup_csrf(handler):
            return
        old_tok = cookie_token(handler.headers)
        if old_tok:
            SETUP_SESSIONS.drop(old_tok)
        cookie = _setup_cookie_header("", view.base, handler.is_local_listener(), clear=True)
        handler.send_json({"ok": True}, extra_headers=[("Set-Cookie", cookie)])
        return

    # 3b) POST /api/setup/lang
    if path == "/api/setup/lang":
        if not _require_setup_csrf(handler):
            return
        if _require_setup_session(srv, handler, view) is None:
            return
        body_l = _read_json_limit(handler, srv, 4 * 1024)
        lang_v = str(body_l.get("lang") or "").strip().lower()
        if lang_v not in ("ru", "en"):
            handler.send_error_json(400, "lang must be ru or en")
            return
        srv.save_config_updates({"language": lang_v})
        handler.send_json({"ok": True, "lang": lang_v})
        return

    # 3c) POST /api/setup/stage (navigate stage rail cleanly)
    if path == "/api/setup/stage":
        if not _require_setup_csrf(handler):
            return
        if _require_setup_session(srv, handler, view) is None:
            return
        body_st = _read_json_limit(handler, srv, 4 * 1024)
        target_st = str(body_st.get("stage") or "").strip().lower()
        if target_st not in STAGES:
            handler.send_error_json(400, "unknown stage")
            return
        if target_st not in ("welcome", "password") and not load_state(srv).get("password_set"):
            handler.send_json({"ok": False, "error": "admin password must be configured first", "reason": "password_first"}, status=409)
            return
        update_state(srv, lambda d: d.__setitem__("current", target_st))
        handler.send_json({"ok": True, "current": target_st})
        return

    # All remaining setup POST routes require CSRF + active setup session
    if not _require_setup_csrf(handler):
        return

    # 4) POST /api/setup/step/backup-restore — check auth BEFORE reading up to 20 MB!
    if path == "/api/setup/step/backup-restore":
        if _require_setup_session(srv, handler, view) is None:
            return
        ctype = (handler.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
        target_arc: Path | None = None
        cleanup_arc = False
        try:
            if ctype == "application/json":
                body = _read_json_limit(handler, srv, 28 * 1024 * 1024)
                if body.get("name"):
                    name = str(body.get("name") or "").strip()
                    if "/" in name or ".." in name or not name.endswith(".tar.gz"):
                        handler.send_error_json(400, "invalid backup filename")
                        return
                    cand = srv.BACKUP_DIR / name
                    if not cand.is_file():
                        handler.send_error_json(404, "backup file not found")
                        return
                    target_arc = cand
                elif body.get("content_b64"):
                    try:
                        raw = base64.b64decode(str(body.get("content_b64")), validate=True)
                    except Exception:
                        handler.send_error_json(400, "invalid base64 archive")
                        return
                    if len(raw) > BACKUP_MAX_BYTES:
                        handler.send_error_json(413, "backup exceeds 20 MB limit")
                        return
                    _validate_backup_tarball(raw)
                    srv.BACKUP_DIR.mkdir(parents=True, exist_ok=True)
                    tmp_name = f"setup-upload-{int(_now())}-{secrets.token_hex(4)}.tar.gz"
                    target_arc = srv.BACKUP_DIR / tmp_name
                    fd = os.open(str(target_arc), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                    with os.fdopen(fd, "wb") as fh:
                        fh.write(raw)
                    cleanup_arc = True
                else:
                    handler.send_error_json(400, "provide backup name or content_b64")
                    return
            else:
                raw = _read_raw_limit(handler, srv, BACKUP_MAX_BYTES)
                _validate_backup_tarball(raw)
                srv.BACKUP_DIR.mkdir(parents=True, exist_ok=True)
                tmp_name = f"setup-upload-{int(_now())}-{secrets.token_hex(4)}.tar.gz"
                target_arc = srv.BACKUP_DIR / tmp_name
                fd = os.open(str(target_arc), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                with os.fdopen(fd, "wb") as fh:
                    fh.write(raw)
                cleanup_arc = True
        except ValueError as exc:
            handler.send_error_json(400, _sanitize_setup_error(exc, lang=srv.panel_lang()))
            return
        except srv.BadRequest as exc:
            status = 413 if "20 MB" in str(exc) or "too large" in str(exc) else 400
            handler.send_error_json(status, _sanitize_setup_error(exc, lang=srv.panel_lang()))
            return

        arc_name = target_arc.name
        rc, out = srv.bridge("backup_restore", arc_name, timeout=240)
        if cleanup_arc:
            try:
                target_arc.unlink()
            except OSError:
                pass
        invalidate_setup_scan_cache()
        srv.invalidate_all_runtime_caches(include_expiry=True)
        if rc != 0:
            handler.send_json({"ok": False, "error": "backup restore failed", "output": out}, status=502)
            return
        has_pw = srv.password_configured()
        update_state(
            srv,
            lambda d: (
                d.__setitem__("password_set", bool(d.get("password_set") or has_pw)),
                d["steps"].__setitem__("backup_restore", {"state": "done", "at": srv.utc_now(), "file": arc_name}),
            ),
        )
        srv.refresh_public_tls()
        handler.send_json({"ok": True, "restored": arc_name, "output": out, "password_set": has_pw})
        return

    # 5) POST /api/setup/step/password — sets panel password & revokes ALL unused tokens + link sessions
    if path == "/api/setup/step/password":
        sess = _require_setup_session(srv, handler, view)
        if sess is None:
            return
        body = _read_json_limit(handler, srv, 16 * 1024)
        login = str(body.get("login") or srv.password_login() or "admin").strip()
        pwd = str(body.get("password") or "")
        confirm = body.get("confirm")
        if confirm is not None and str(confirm) != pwd:
            handler.send_error_json(400, "passwords do not match")
            return
        try:
            rec = srv.password_set(login, pwd)
        except srv.BadRequest as exc:
            handler.send_error_json(400, str(exc))
            return
        srv.save_config_updates({"webui_login": rec["login"], "webui_password_pending": "no"})

        revoked_count = update_state(
            srv,
            lambda d: _mark_password_done(d, rec["login"], srv.utc_now()),
        )
        SETUP_SESSIONS.drop_via("link")
        if sess.get("token"):
            SETUP_SESSIONS.drop(sess["token"])
        new_sess = SETUP_SESSIONS.create("password", handler.client_ip())
        cookie = _setup_cookie_header(new_sess, view.base, handler.is_local_listener())
        handler.send_json(
            {
                "ok": True,
                "login": rec["login"],
                "via": "password",
                "revoked_tokens": revoked_count,
            },
            extra_headers=[("Set-Cookie", cookie)],
        )
        return

    # All subsequent setup steps require password_set == True
    sess = _require_setup_session(srv, handler, view, require_password=True)
    if sess is None:
        return
    body = _read_json_limit(handler, srv, 128 * 1024)

    # 6) POST /api/setup/step/network
    if path == "/api/setup/step/network":
        raw_bip = str(body.get("bind_ip") if body.get("bind_ip") is not None else srv.cfg("bind_ip", "")).strip().strip("[]")
        raw_bip6 = str(body.get("bind_ip6") if body.get("bind_ip6") is not None else srv.cfg("bind_ip6", "")).strip().strip("[]")
        if body.get("webui_bind_ip") is not None:
            raw_wbip = str(body.get("webui_bind_ip") or "").strip().strip("[]")
        else:
            raw_wbip = str(srv.cfg("setup_pending_webui_bind_ip", "") or srv.cfg("webui_bind_ip", "")).strip().strip("[]")
        raw_doh = str(body.get("doh_port") if body.get("doh_port") is not None else (srv.cfg("doh_port") or "443")).strip()
        raw_dot = str(body.get("dot_port") if body.get("dot_port") is not None else (srv.cfg("dot_port") or "853")).strip()
        dot_en_raw = body.get("dot_enabled", srv.cfg("dot_enabled", "yes") == "yes")
        dot_en = srv.parse_flag(dot_en_raw)
        if dot_en is None:
            handler.send_error_json(400, "invalid dot_enabled flag")
            return
        if not raw_doh.isdigit() or not (1 <= int(raw_doh) <= 65535):
            handler.send_error_json(400, "DoH port must be 1..65535")
            return
        if not raw_dot.isdigit() or not (1 <= int(raw_dot) <= 65535):
            handler.send_error_json(400, "DoT port must be 1..65535")
            return
        if dot_en and raw_doh == raw_dot:
            handler.send_error_json(400, "DoH and DoT ports must differ")
            return

        bip = "" if raw_bip.lower() in {"", "all", "*", "0.0.0.0"} else ("none" if raw_bip.lower() in {"none", "off"} else raw_bip)
        bip6 = "" if raw_bip6 == "" else ("none" if raw_bip6.lower() in {"none", "off"} else ("all" if raw_bip6.lower() in {"all", "*", "::"} else raw_bip6))
        wbip = "" if raw_wbip == "" else ("all" if raw_wbip.lower() in {"all", "*", "0.0.0.0", "::"} else raw_wbip)
        for label, val in (("bind_ip", bip), ("bind_ip6", bip6), ("webui_bind_ip", wbip)):
            if val and val not in {"none", "all"}:
                try:
                    ipaddress.ip_address(val)
                except ValueError:
                    handler.send_error_json(400, f"invalid {label}: {val}")
                    return
        if bip == "none" and bip6 in {"", "none"}:
            handler.send_error_json(400, "cannot disable both IPv4 and IPv6")
            return

        imap_chk = _setup_ip_map(srv)
        conflict = _check_network_port_conflict(imap_chk, bip, bip6, raw_doh, bool(dot_en), raw_dot)
        if conflict:
            handler.send_json(
                {
                    "ok": False,
                    "reason": "port_conflict",
                    "port": conflict["port"],
                    "kind": conflict["kind"],
                    "owner": conflict["owner"],
                    "wildcard": conflict["wildcard"],
                    "bind_ip": conflict["bind_ip"],
                    "suggested_port": conflict["suggested_port"],
                    "error": (
                        f"Port {conflict['port']} on {conflict['bind_ip']} is busy ({conflict['owner']}). "
                        f"Suggested free port: {conflict['suggested_port']}."
                    ),
                },
                status=409,
            )
            return

        doh_path = str(body.get("doh_path") or srv.cfg("doh_path") or "").strip().lstrip("/")
        if not doh_path:
            doh_path = secrets.token_urlsafe(12).replace("-", "").replace("_", "")[:16]
        if not re.fullmatch(r"^[A-Za-z0-9._/-]{4,96}$", doh_path) or ".." in doh_path:
            handler.send_error_json(400, "invalid doh_path")
            return

        # Defer narrowing live webui_bind_ip until Stage 6 (step/finish) so the
        # active browser tab on IP1:9445 never gets ERR_CONNECTION_REFUSED mid-wizard.
        updates = {
            "bind_ip": bip,
            "bind_ip6": bip6,
            "webui_bind_ip": "all",
            "setup_pending_webui_bind_ip": wbip,
            "doh_port": raw_doh,
            "dot_port": raw_dot,
            "dot_enabled": "yes" if dot_en else "no",
            "doh_path": doh_path,
        }
        srv.save_config_updates(updates)
        net_view = {
            "bind_ip": bip,
            "bind_ip6": bip6,
            "webui_bind_ip": wbip,
            "setup_pending_webui_bind_ip": wbip,
            "doh_port": raw_doh,
            "dot_port": raw_dot,
            "dot_enabled": "yes" if dot_en else "no",
        }
        update_state(
            srv,
            lambda d: _mark_stage_done(
                d,
                "network",
                "cert",
                {"network": net_view, "setup_pending_webui_bind_ip": wbip},
            ),
        )
        handler.send_json({"ok": True, "network": net_view})
        return

    # 7) POST /api/setup/dns-check
    if path == "/api/setup/dns-check":
        dom = str(body.get("domain") or "").strip().lower().rstrip(".")
        req_bip = str(body.get("bind_ip") or "").strip().strip("[]")
        res = check_domain_dns(srv, dom, bind_ip=req_bip)
        if res.get("points_here") or res.get("existing_cert"):
            update_state(
                srv,
                lambda d: d["answers"].__setitem__("domain_checked", res["domain"]),
            )
        handler.send_json(dict(res, ok=True))
        return

    # 8) POST /api/setup/step/cert (existing | issue_domain async | ip_cert async)
    if path == "/api/setup/step/cert":
        mode = str(body.get("mode") or "").strip().lower()
        if mode not in {"existing", "issue_domain", "ip_cert"}:
            handler.send_error_json(400, "mode must be existing, issue_domain, or ip_cert")
            return

        if mode == "existing":
            target = str(body.get("cert_path") or body.get("domain") or "").strip()
            if not target or len(target) > 512 or any(ord(c) < 0x20 for c in target):
                handler.send_error_json(400, "invalid certificate target")
                return
            rc, out = srv.bridge("cert_select", target, timeout=120, env={"GODNS_SETUP_DEFER_APPLY": "1"})
            invalidate_setup_scan_cache()
            srv.invalidate_all_runtime_caches(include_expiry=True)
            if rc != 0:
                handler.send_json({"ok": False, "error": "certificate selection failed", "output": out}, status=502)
                return
            srv.save_config_updates({"cert_mode": "domain", "cert_host": ""})
            srv.refresh_public_tls()
            dom = srv.cfg("domain", "")
            update_state(
                srv,
                lambda d: _mark_stage_done(d, "cert", "upstreams", {"cert_mode": "domain", "domain": dom}),
            )
            handler.send_json({"ok": True, "mode": "existing", "domain": dom, "output": out})
            return

        if mode == "issue_domain":
            dom = str(body.get("domain") or "").strip().lower().rstrip(".")
            if not dom or not DOMAIN_RE.fullmatch(dom):
                handler.send_error_json(400, "invalid domain name")
                return
            email = str(body.get("email") or "").strip()
            if email and (len(email) > 128 or not re.fullmatch(r"^[^@\s]+@[^@\s]+\.[A-Za-z]{2,}$", email)):
                handler.send_error_json(400, "invalid email address")
                return

            def _issue_dom_worker(progress):
                progress("issue", "wait", f"Issuing Let's Encrypt certificate for {dom}", "TLS Certificate")
                rc, out = srv.bridge(
                    "setup_issue_domain",
                    dom,
                    timeout=360,
                    env={"GODNS_CERT_EMAIL": email, "GODNS_SETUP_DEFER_APPLY": "1"},
                )
                invalidate_setup_scan_cache()
                srv.invalidate_all_runtime_caches(include_expiry=True)
                if rc == 0:
                    srv.save_config_updates({"cert_mode": "domain", "cert_host": ""})
                    srv.refresh_public_tls()
                    update_state(
                        srv,
                        lambda d: _mark_stage_done(d, "cert", "upstreams", {"cert_mode": "domain", "domain": dom}),
                    )
                    progress("issue", "ok", f"Certificate active for {dom}")
                    return True, {"ok": True, "mode": "issue_domain", "domain": dom, "output": out}
                progress("issue", "err", (out or "certificate issue failed").strip().splitlines()[-1][:200])
                return False, {"ok": False, "mode": "issue_domain", "domain": dom, "output": out}

            job = SETUP_JOBS.start("cert_issue_domain", _issue_dom_worker, lang=srv.panel_lang())
            if not job:
                handler.send_error_json(409, "another setup job is already running")
                return
            handler.send_json({"ok": True, "job": job})
            return

        # mode == "ip_cert"
        raw_ip_req = str(body.get("ip") or "").strip().strip("[]")
        if raw_ip_req:
            try:
                ip_val = str(ipaddress.ip_address(raw_ip_req))
            except ValueError:
                handler.send_error_json(400, "invalid IP address")
                return
        else:
            ip_val = _effective_target_ip(srv)
        staging = bool(body.get("staging", False))
        ss_fb = bool(body.get("self_signed_fallback", True))

        def _issue_ip_worker(progress):
            progress("ipcert", "wait", f"Requesting Let's Encrypt shortlived IP cert for {ip_val or 'server IP'}", "IP TLS Certificate")
            rc, out = srv.bridge_data(
                "setup_issue_ip",
                ip_val,
                "yes" if staging else "no",
                "yes" if ss_fb else "no",
                timeout=180,
            )
            parsed_out: dict[str, Any] = {}
            if out and out.strip():
                for line in reversed(out.strip().splitlines()):
                    s = line.strip()
                    if s.startswith("{") and s.endswith("}"):
                        try:
                            cand = json.loads(s)
                            if isinstance(cand, dict):
                                parsed_out = cand
                                break
                        except ValueError:
                            pass
                if not parsed_out:
                    parsed_out = {"raw": out.strip()[:400]}
            if rc == 0 and parsed_out.get("ok"):
                cert_doc = parsed_out.get("cert") if isinstance(parsed_out.get("cert"), dict) else {}
                cert_p = str(cert_doc.get("fullchain") or parsed_out.get("fullchain") or (srv._tls_ip_dir() / "current" / "fullchain.pem"))
                key_p = str(cert_doc.get("privkey") or parsed_out.get("privkey") or (srv._tls_ip_dir() / "current" / "privkey.pem"))
                chosen_ip = str(cert_doc.get("ip") or parsed_out.get("ip") or ip_val)
                srv.save_config_updates(
                    {
                        "cert_mode": "ip",
                        "cert_host": chosen_ip,
                        "domain": "",
                        "cert_path": cert_p,
                        "key_path": key_p,
                        "cert_source": "Let's Encrypt IP (shortlived)",
                    }
                )
                invalidate_setup_scan_cache()
                srv.invalidate_all_runtime_caches(include_expiry=True)
                srv.refresh_public_tls()
                update_state(
                    srv,
                    lambda d: _mark_stage_done(d, "cert", "upstreams", {"cert_mode": "ip", "cert_host": chosen_ip}),
                )
                progress("ipcert", "ok", f"IP certificate ready for {chosen_ip}")
                return True, {
                    "ok": True,
                    "mode": "ip_cert",
                    "cert_host": chosen_ip,
                    "cert": cert_doc,
                    "via": parsed_out.get("via"),
                    "text": str(parsed_out.get("text") or ""),
                }
            reason = str(parsed_out.get("reason") or "ip_cert_failed")
            ss_doc = parsed_out.get("self_signed") if isinstance(parsed_out.get("self_signed"), dict) else {}
            fallback = str(parsed_out.get("fallback") or "")
            fp = str(ss_doc.get("sha256") or "")
            if fallback == "self_signed":
                invalidate_setup_scan_cache()
                srv.invalidate_all_runtime_caches(include_expiry=True)
                srv.refresh_public_tls()
            err_text = str(parsed_out.get("text") or parsed_out.get("raw") or reason)
            progress("ipcert", "err", err_text[:200])
            return False, {
                "ok": False,
                "mode": "ip_cert",
                "reason": reason,
                "retry_after": parsed_out.get("retry_after"),
                "fallback": fallback,
                "self_signed": ss_doc,
                "fingerprint": fp,
                "error": err_text,
            }

        job = SETUP_JOBS.start("cert_ip", _issue_ip_worker, lang=srv.panel_lang())
        if not job:
            handler.send_error_json(409, "another setup job is already running")
            return
        handler.send_json({"ok": True, "job": job})
        return

    # 9) POST /api/setup/bench (async lib/bench.py via bridge)
    if path == "/api/setup/bench":
        def _bench_worker(progress):
            progress("bench", "wait", "Measuring DoT/DoH upstream latencies", "Upstream Benchmark")
            rc, out = srv.bridge_data("bench", timeout=420)
            if rc != 0 or not out.strip():
                progress("bench", "err", "Benchmark failed")
                return False, {"ok": False, "error": "benchmark failed"}
            parsed_res = srv.parse_bench_json(out)
            if not parsed_res:
                progress("bench", "err", "Empty benchmark output")
                return False, {"ok": False, "error": "empty benchmark result"}
            with srv._MEASURE_LOCK:
                srv._MEASURE.clear()
                srv._MEASURE.update(parsed_res)
            ranked = sorted(
                (
                    {"id": k, "warm_ms": v.get("warm"), "cold_ms": v.get("cold"), "error": v.get("error")}
                    for k, v in parsed_res.items()
                ),
                key=lambda x: (x["warm_ms"] is None, x["warm_ms"] if x["warm_ms"] is not None else 999999.0),
            )
            recommended = [r["id"] for r in ranked if r["warm_ms"] is not None][:3]
            progress("bench", "ok", f"Measured {len(ranked)} resolvers; top: {', '.join(recommended) or 'none'}")
            return True, {"ok": True, "results": parsed_res, "ranked": ranked, "recommended": recommended}

        job = SETUP_JOBS.start("bench", _bench_worker, lang=srv.panel_lang())
        if not job:
            handler.send_error_json(409, "another setup job is already running")
            return
        handler.send_json({"ok": True, "job": job})
        return

    # 10) POST /api/setup/step/upstreams
    if path == "/api/setup/step/upstreams":
        ids = body.get("ids")
        policy = str(body.get("policy") or "fastest").strip()
        if not isinstance(ids, list) or not ids:
            handler.send_error_json(400, "select at least one upstream")
            return
        if policy not in srv.POLICY_KEYS:
            handler.send_error_json(400, "unknown balancing policy")
            return
        catalog = {c["id"]: c for c in srv.upstream_catalog()}
        clean = []
        for item in ids:
            cid = str(item).strip()
            if cid not in catalog:
                handler.send_error_json(400, f"unknown upstream: {cid}")
                return
            if cid not in clean:
                clean.append(cid)
        rc, out = srv.bridge("set_upstreams", ",".join(clean), policy, timeout=240, env={"GODNS_SETUP_DEFER_APPLY": "1"})
        srv.invalidate_all_runtime_caches()
        if rc != 0:
            handler.send_json({"ok": False, "error": "failed to save upstreams", "output": out}, status=502)
            return
        update_state(
            srv,
            lambda d: _mark_stage_done(d, "upstreams", "deploy", {"upstreams": clean, "policy": policy}),
        )
        handler.send_json({"ok": True, "ids": clean, "policy": policy, "output": out})
        return

    # 10b) POST /api/setup/custom-upstream
    if path == "/api/setup/custom-upstream":
        try:
            proto, host, port, cu_path = srv._cu_fields(body)
        except srv.BadRequest as exc:
            handler.send_error_json(400, str(exc))
            return
        name = str(body.get("name") or "").strip()
        if name and not srv.CU_NAME_RE.match(name):
            handler.send_error_json(400, "invalid upstream name")
            return
        rc, out = srv.bridge(
            "custom_add", proto, host, port, name, "yes", "no",
            timeout=120, env={"GODNS_CUSTOM_PATH": cu_path},
        )
        srv._catalog_invalidate()
        kv, clean_out = srv._kv_lines(out)
        if rc != 0:
            handler.send_json({"ok": False, "error": clean_out or "failed to add custom upstream"}, status=502)
            return
        handler.send_json({"ok": True, "id": kv.get("id", ""), "catalog": srv.upstream_catalog(), "output": clean_out})
        return

    # 10c) POST /api/setup/step/protection (ad filtering preset + schedule + QPS guard + optional SNI Proxy)
    if path == "/api/setup/step/protection":
        preset = str(body.get("preset") or "basic").strip().lower()
        if preset not in {"off", "basic", "strict"}:
            handler.send_error_json(400, "preset must be off, basic, or strict")
            return
        sched = str(body.get("schedule") or ("12h" if preset != "off" else "off")).strip().lower()
        if sched not in {"off", "6h", "12h", "24h"}:
            handler.send_error_json(400, "invalid schedule")
            return
        raw_qps = body.get("qps", 200)
        if isinstance(raw_qps, bool):
            handler.send_error_json(400, "invalid qps")
            return
        try:
            qps = int(str(raw_qps).strip())
        except (TypeError, ValueError):
            handler.send_error_json(400, "invalid qps")
            return
        if not (0 <= qps <= 100000):
            handler.send_error_json(400, "qps must be 0..100000")
            return

        cat = srv._sni_catalog_mod()
        prev_prot = (load_state(srv).get("answers") or {}).get("protection")
        sni_in_body = "sni_enabled" in body and body["sni_enabled"] is not None
        if sni_in_body:
            if not isinstance(body["sni_enabled"], bool):
                handler.send_error_json(400, "sni_enabled must be a boolean")
                return
            want_sni = bool(body["sni_enabled"])
        elif isinstance(prev_prot, dict) and isinstance(prev_prot.get("sni_enabled"), bool):
            want_sni = bool(prev_prot["sni_enabled"])
        else:
            want_sni = srv.cfg("sni_proxy_enabled", "no") == "yes"

        if "sni_presets" in body and body["sni_presets"] is not None:
            raw_sp = body["sni_presets"]
            if not isinstance(raw_sp, list):
                handler.send_error_json(400, "sni_presets must be a list")
                return
            want_sni_presets: list[str] = []
            for item in raw_sp:
                if not isinstance(item, str) or item not in cat.PRESETS:
                    handler.send_error_json(400, f"unknown sni preset: {item!r}")
                    return
                if item not in want_sni_presets:
                    want_sni_presets.append(item)
        else:
            cur_sni_cfg = srv._sni_read_json_nosymlink(srv.SNI_CONFIG_FILE)
            cur_sp = cur_sni_cfg.get("presets")
            want_sni_presets = (
                [p for p in cur_sp if isinstance(p, str) and p in cat.PRESETS]
                if isinstance(cur_sp, list)
                else list(cat.DEFAULT_PRESETS)
            )

        sni_el, sni_reason, _sni_dp, spoof_v4, spoof_v6 = srv._sni_eligibility()
        if want_sni and not sni_el:
            handler.send_json({"ok": False, "error": sni_reason or "sni_not_eligible"}, status=409)
            return

        if "sni_exit_mode" in body and body["sni_exit_mode"] is not None:
            raw_exit = body["sni_exit_mode"]
            if not isinstance(raw_exit, str) or raw_exit.strip().lower() not in ("direct", "warp"):
                handler.send_error_json(400, "sni_exit_mode must be 'direct' or 'warp'")
                return
            want_sni_exit = raw_exit.strip().lower()
        elif isinstance(prev_prot, dict) and prev_prot.get("sni_exit_mode") in ("direct", "warp"):
            want_sni_exit = str(prev_prot["sni_exit_mode"])
        else:
            want_sni_exit = "direct"
        if not want_sni:
            want_sni_exit = "direct"

        if "warp_plus_key" in body and body["warp_plus_key"] is not None:
            raw_wk = body["warp_plus_key"]
            if not isinstance(raw_wk, str):
                handler.send_error_json(400, "warp_plus_key must be a string")
                return
            wk_clean = raw_wk.strip()
            if wk_clean and not srv.warp_is_valid_plus_key(wk_clean):
                handler.send_error_json(400, "invalid WARP+ license key format")
                return
            _stage_warp_plus_key(wk_clean if (want_sni and want_sni_exit == "warp") else "")
        elif not want_sni or want_sni_exit != "warp":
            _stage_warp_plus_key("")

        flt_on = preset != "off"
        cfg_upd: dict[str, Any] = {
            "filters_enabled": "yes" if flt_on else "no",
            "filters_action": "nxdomain",
            "filters_schedule": sched if flt_on else "off",
            "ratelimit_qps": str(qps),
        }
        if want_sni:
            # Stage selected presets into sni-config.json without flipping
            # config.json's sni_proxy_enabled="yes" (or compiling sni-domains.list)
            # before setup_deploy finishes: engine_apply inside webui_setup_deploy
            # must bind dnsdist directly on external :443 so selftest_quick passes
            # before sni-apply activates godns-sni.
            cur_cfg = srv._sni_read_json_nosymlink(srv.SNI_CONFIG_FILE)
            preserved_blocked, _ = srv._sni_parse_blocked_devices(cur_cfg.get("blocked_devices"))
            warp_addr_cur = srv._warp_configured_addr(cur_cfg)
            next_sni_cfg = dict(cur_cfg)
            next_sni_cfg.update({
                "listen_ips": srv._sni_compute_listen_ips(spoof_v4, spoof_v6),
                "listen_port": 443,
                "own_domain": srv.cfg("domain", "").strip(),
                "own_ips": [ip for ip in (spoof_v4, spoof_v6) if ip],
                "internal_doh_host": str(cur_cfg.get("internal_doh_host") or "127.0.0.1"),
                "internal_doh_port": int(cur_cfg.get("internal_doh_port") or srv.cfg("sni_internal_doh_port", "10443") or 10443),
                "presets": want_sni_presets,
                "custom_domains": cur_cfg.get("custom_domains") if isinstance(cur_cfg.get("custom_domains"), list) else [],
                "exclude_domains": cur_cfg.get("exclude_domains") if isinstance(cur_cfg.get("exclude_domains"), list) else [],
                "domains_file": str(srv.SNI_DOMAINS_FILE),
                "acl_mode": str(cur_cfg.get("acl_mode") or "authorized"),
                "authorized_clients_path": str(srv.SNI_AUTH_FILE),
                "auth_ttl_hours": int(cur_cfg.get("auth_ttl_hours") or 24),
                "allow_cidrs": cur_cfg.get("allow_cidrs") if isinstance(cur_cfg.get("allow_cidrs"), list) else [],
                "blocked_devices": preserved_blocked,
                "exit_mode": str(cur_cfg.get("exit_mode") or "direct"),
                "warp_socks5": warp_addr_cur,
                "socks5_addr": str(cur_cfg.get("socks5_addr") or warp_addr_cur),
                "stats_path": str(srv.SNI_STATS_FILE),
                "persist_stats_path": str(srv.SNI_PERSIST_STATS_FILE),
            })
            try:
                srv._sni_atomic_write_json(srv.SNI_CONFIG_FILE, next_sni_cfg, mode=0o640)
            except OSError as exc:
                handler.send_error_json(500, _sanitize_setup_error(exc, lang=srv.panel_lang()))
                return
        elif sni_in_body:
            cfg_upd["sni_proxy_enabled"] = "no"

        srv.save_config_updates(cfg_upd)
        preset_map = {
            "off": [],
            "basic": ["adguard-dns", "oisd-small"],
            "strict": ["adguard-dns", "oisd-big", "hagezi-pro"],
        }
        want_ids = sorted(set(preset_map[preset]))
        update_state(
            srv,
            lambda d: d["answers"].__setitem__(
                "protection",
                {
                    "preset": preset,
                    "schedule": sched,
                    "qps": qps,
                    "sources": want_ids,
                    "sni_enabled": want_sni,
                    "sni_exit_mode": want_sni_exit,
                    "sni_presets": want_sni_presets,
                    "sni_spoof_ipv4": spoof_v4 if want_sni else "",
                    "sni_spoof_ipv6": spoof_v6 if want_sni else "",
                    "warp_key_staged": _has_staged_warp_plus_key(),
                },
            ),
        )
        handler.send_json({
            "ok": True,
            "preset": preset,
            "schedule": sched,
            "qps": qps,
            "sources": want_ids,
            "sni_enabled": want_sni,
            "sni_exit_mode": want_sni_exit,
            "sni_presets": want_sni_presets,
            "warp_key_staged": _has_staged_warp_plus_key(),
        })
        return

    # 11) POST /api/setup/step/deploy (async bridge.sh setup_deploy + filter sync + optional WARP + SNI Proxy)
    if path == "/api/setup/step/deploy":
        prot_ans = (load_state(srv).get("answers") or {}).get("protection") or {}
        want_sources = set(prot_ans.get("sources") or [])
        flt_enabled = srv.cfg("filters_enabled", "no") == "yes"
        flt_sched = srv.cfg("filters_schedule", "12h" if flt_enabled else "off")
        if isinstance(prot_ans, dict) and isinstance(prot_ans.get("sni_enabled"), bool):
            want_sni_deploy = bool(prot_ans["sni_enabled"])
        else:
            want_sni_deploy = srv.cfg("sni_proxy_enabled", "no") == "yes"
        want_sni_exit = (
            str(prot_ans.get("sni_exit_mode") or "direct").strip().lower()
            if isinstance(prot_ans, dict)
            else "direct"
        )
        if want_sni_exit not in ("direct", "warp"):
            want_sni_exit = "direct"

        def _deploy_worker(progress):
            staged_warp_key = _pop_staged_warp_plus_key()
            try:
                progress("deploy", "wait", "Deploying dnsdist and applying configuration", "Deploy DNS Engine")
                rc, out = srv.bridge("setup_deploy", timeout=420)
                for line in (out or "").splitlines():
                    if line.startswith("@STEP:"):
                        parts = line.split(":", 3)
                        if len(parts) >= 3:
                            progress(parts[1], parts[2], parts[3] if len(parts) > 3 else "")
                if rc == 0 and flt_enabled and want_sources:
                    progress("filters", "wait", "Syncing ad & malware filter lists", "Ad & Malware Filters")
                    for sid in ("adguard-dns", "oisd-small", "oisd-big", "stevenblack", "hagezi-pro"):
                        srv.bridge("filters_source_toggle", sid, "yes" if sid in want_sources else "no", timeout=120)
                    srv.bridge("filters_settings", "yes", "nxdomain", flt_sched or "12h", timeout=120)
                    progress("filters", "ok", "Filter lists synced")
                if rc == 0 and want_sni_deploy:
                    sni_el, _sni_reason, _sni_dp, spoof_v4, spoof_v6 = srv._sni_eligibility()
                    if not sni_el:
                        progress("sni", "wait", "Activating SNI Proxy (:443)", "SNI Proxy (:443)")
                        if srv.cfg("sni_proxy_enabled", "no") == "yes":
                            srv.save_config_updates({"sni_proxy_enabled": "no"})
                            srv.bridge("apply", timeout=90)
                        progress("sni", "warn", "DNS active; SNI Proxy can be enabled in panel")
                    else:
                        if want_sni_exit == "warp":
                            w_port = srv._warp_configured_port()
                            progress("warp", "wait", f"Connecting Cloudflare WARP (:{w_port})", "Cloudflare WARP")
                            if staged_warp_key:
                                with srv._temp_secret_file(staged_warp_key, prefix=".godns-swk.") as key_path:
                                    rc_w, out_w = srv.bridge(
                                        "warp-setup",
                                        "yes",
                                        timeout=240,
                                        env={"GODNS_WARP_KEY_FILE": key_path},
                                    )
                            else:
                                rc_w, out_w = srv.bridge("warp-setup", "yes", timeout=240)
                            parsed_w = srv._parse_bridge_json(out_w)
                            warp_ok = (rc_w == 0) and (parsed_w.get("ok") is not False)
                            cur_sni_cfg = srv._sni_read_json_nosymlink(srv.SNI_CONFIG_FILE)
                            next_sni_cfg = dict(cur_sni_cfg)
                            if warp_ok:
                                try:
                                    eff_port = int(parsed_w.get("socks_port") or w_port)
                                except (TypeError, ValueError):
                                    eff_port = w_port
                                next_sni_cfg["exit_mode"] = "warp"
                                next_sni_cfg["warp_socks5"] = f"127.0.0.1:{eff_port}"
                                try:
                                    srv._sni_atomic_write_json(srv.SNI_CONFIG_FILE, next_sni_cfg, mode=0o640)
                                except OSError:
                                    pass
                                progress("warp", "ok", f"Cloudflare WARP active (:{eff_port})")
                            else:
                                next_sni_cfg["exit_mode"] = "direct"
                                try:
                                    srv._sni_atomic_write_json(srv.SNI_CONFIG_FILE, next_sni_cfg, mode=0o640)
                                except OSError:
                                    pass
                                progress("warp", "warn", "WARP unavailable; SNI Proxy using direct egress")

                        progress("sni", "wait", "Activating SNI Proxy (:443)", "SNI Proxy (:443)")
                        srv.save_config_updates({
                            "sni_proxy_enabled": "yes",
                            "sni_spoof_ipv4": spoof_v4,
                            "sni_spoof_ipv6": spoof_v6,
                        })
                        rc_sni, out_sni = srv.bridge("sni-apply", timeout=90)
                        if rc_sni == 0:
                            progress("sni", "ok", "SNI Proxy active on :443")
                        else:
                            srv.save_config_updates({"sni_proxy_enabled": "no"})
                            srv.bridge("apply", timeout=90)
                            progress("sni", "warn", "DNS active; SNI Proxy can be enabled in panel")
                elif rc == 0:
                    if srv.cfg("sni_proxy_enabled", "no") != "no":
                        srv.save_config_updates({"sni_proxy_enabled": "no"})
                srv.invalidate_all_runtime_caches(include_expiry=True)
                srv.refresh_public_tls()
                if rc == 0:
                    progress("deploy", "ok", "dnsdist deployed and running")
                    update_state(
                        srv,
                        lambda d: _mark_stage_done(d, "deploy", "device", {"deployed": True}),
                    )
                    return True, {"ok": True, "doh_url": srv.doh_url(), "output": out}
                progress("deploy", "err", "Deploy failed")
                clean_full, clean_tail = _clean_setup_deploy_log(out or "")
                _persist_setup_deploy_log(clean_full, rc, clean_tail)
                return False, {
                    "ok": False,
                    "output": out,
                    "log": clean_tail,
                    "log_path": "/var/log/godns/setup-deploy.log",
                }
            finally:
                staged_warp_key = ""

        job = SETUP_JOBS.start("deploy", _deploy_worker, lang=srv.panel_lang())
        if not job:
            handler.send_error_json(409, "another setup job is already running")
            return
        handler.send_json({"ok": True, "job": job})
        return

    # 12) POST /api/setup/step/device (create/select first user, QR/URL/.mobileconfig/snippets + undo)
    if path == "/api/setup/step/device":
        action = str(body.get("action") or "select").strip().lower()
        doc = load_state(srv)
        created_uid = str(doc.get("device_user_id") or "")

        if action == "undo":
            if not created_uid:
                handler.send_error_json(409, "no setup-created device user to undo")
                return
            rc, out = srv.bridge("user_remove", created_uid, timeout=120)
            srv.invalidate_all_runtime_caches()
            if rc != 0:
                handler.send_json({"ok": False, "error": "failed to remove user", "output": out}, status=502)
                return
            update_state(srv, lambda d: d.__setitem__("device_user_id", ""))
            payload = _build_device_payload(srv, handler, "_admin", can_undo=False, base_path=view.base)
            handler.send_json(dict(payload, ok=True, undone=created_uid))
            return

        if action == "create":
            name = str(body.get("name") or "").strip()
            if not name or len(name) > 48 or any(ord(c) < 0x20 for c in name):
                handler.send_error_json(400, "invalid device/user name")
                return
            fmode = str(body.get("filter_mode") or "global").strip().lower()
            if fmode not in {"global", "on", "off"}:
                handler.send_error_json(400, "invalid filter_mode")
                return
            rc, out = srv.bridge("user_add", name, fmode, "", timeout=120)
            srv.invalidate_all_runtime_caches()
            if rc != 0:
                handler.send_json({"ok": False, "error": "failed to create user", "output": out}, status=502)
                return
            kv, _ = srv._kv_lines(out)
            uid = kv.get("id", "").strip() or "_admin"
            if uid != "_admin":
                update_state(
                    srv,
                    lambda d: (
                        d.__setitem__("device_user_id", uid),
                        _mark_stage_done(d, "device", "finish", {"device_user_id": uid}),
                    ),
                )
            payload = _build_device_payload(srv, handler, uid, can_undo=(uid != "_admin"), base_path=view.base)
            handler.send_json(dict(payload, ok=True, created=uid))
            return

        # select existing user (default "_admin")
        uid = str(body.get("user_id") or created_uid or "_admin").strip()
        if uid != "_admin" and not re.fullmatch(r"^[a-z0-9_-]{1,32}$", uid):
            handler.send_error_json(400, "invalid user_id")
            return
        update_state(
            srv,
            lambda d: _mark_stage_done(d, "device", "finish", {"device_user_id": uid}),
        )
        payload = _build_device_payload(srv, handler, uid, can_undo=bool(created_uid), base_path=view.base)
        handler.send_json(dict(payload, ok=True))
        return

    # 13) POST /api/setup/handshake/probe
    if path == "/api/setup/handshake/probe":
        uid = str(body.get("user_id") or load_state(srv).get("device_user_id") or "_admin").strip()
        if uid != "_admin" and not re.fullmatch(r"^[a-z0-9_-]{1,32}$", uid):
            handler.send_error_json(400, "invalid user_id")
            return
        res = probe_doh_live(srv, uid)
        update_state(
            srv,
            lambda d: d["steps"].__setitem__("handshake_probe", dict(res, at=srv.utc_now())),
        )
        handler.send_json(dict(res, ok=True))
        return

    # 14) POST /api/setup/move-token (15-min IP->domain handoff)
    if path == "/api/setup/move-token":
        dom = srv.cfg("domain", "").strip().lower().rstrip(".")
        want = str(body.get("host") or dom or "").strip().lower().rstrip(".")
        if not want or not DOMAIN_RE.fullmatch(want):
            handler.send_error_json(400, "valid domain host required for move-token")
            return
        doc_now = load_state(srv)
        checked = str((doc_now.get("answers") or {}).get("domain_checked") or "").lower().rstrip(".")
        if want != dom and want != checked:
            handler.send_json(
                {"ok": False, "error": "domain not verified via dns-check", "reason": "not_checked"},
                status=409,
            )
            return
        srv.refresh_public_tls()
        port = str(srv.cfg("webui_port") or "").strip()
        if not port.isdigit():
            handler.send_json({"ok": False, "error": "public webui_port not configured", "reason": "not_public"}, status=409)
            return

        out_move: dict[str, Any] = {}

        def _mint_move(d: dict[str, Any]) -> None:
            mtok = link_issue_move(d, sess.get("via") or "password")
            h_fmt = _format_host_for_url(want)
            origin = f"https://{h_fmt}" if port == "443" else f"https://{h_fmt}:{port}"
            base = base_of(d)
            out_move["url"] = f"{origin}{base}/?t={mtok}"
            out_move["clean_url"] = f"{origin}{base}/"
            out_move["expires_in"] = max(0, min(MOVE_TTL, int(float(d["link"].get("expires") or 0) - _now())))

        update_state(srv, _mint_move)
        handler.send_json(dict(out_move, ok=True, host=want))
        return

    # 15) POST /api/setup/step/finish — burns setup tokens/sessions, mints panel gd_session on Path=/<webui_path>/
    if path == "/api/setup/step/finish":
        webui_path = srv.cfg("webui_path", "").strip("/")
        if not webui_path:
            webui_path = secrets.token_urlsafe(12).replace("-", "").replace("_", "")[:16]
            srv.save_config_updates({"webui_path": webui_path})

        doc_fin = load_state(srv)
        ans_fin = doc_fin.get("answers") if isinstance(doc_fin.get("answers"), dict) else {}
        has_pending_wbip = ("setup_pending_webui_bind_ip" in ans_fin) or bool(srv.cfg("setup_pending_webui_bind_ip", ""))
        pending_wbip = str(
            ans_fin.get("setup_pending_webui_bind_ip")
            if "setup_pending_webui_bind_ip" in ans_fin
            else srv.cfg("setup_pending_webui_bind_ip", "")
        ).strip().strip("[]")
        if has_pending_wbip:
            srv.save_config_updates({
                "webui_bind_ip": pending_wbip,
                "setup_pending_webui_bind_ip": "",
            })
            if hasattr(srv, "invalidate_all_runtime_caches"):
                srv.invalidate_all_runtime_caches()

        def _finish_mut(d: dict[str, Any]) -> None:
            d["status"] = "done"
            d["finished_at"] = srv.utc_now()
            d["stages"]["finish"] = "done"
            link_revoke_all(d)

        update_state(srv, _finish_mut)
        SETUP_SESSIONS.clear()

        panel_tok = srv.session_create()
        clear_setup = _setup_cookie_header("", view.base, handler.is_local_listener(), clear=True)
        panel_cookie = _panel_finish_cookie(srv, panel_tok, webui_path, handler.is_local_listener())

        pub_url = srv.panel_public_url()
        panel_url = f"/{webui_path}/" if handler.is_local_listener() or not pub_url else pub_url
        clean_panel_url = panel_url
        cross_host = False
        if not handler.is_local_listener() and pub_url:
            target_host = (urllib.parse.urlparse(pub_url).hostname or "").strip("[]").lower()
            req_host = srv.host_name_only(handler.headers.get("Host") or "").strip("[]").lower()
            if target_host and req_host and target_host != req_host:
                htok = srv.ticket_create()
                sep = "&" if "?" in pub_url else "?"
                panel_url = f"{pub_url}{sep}h={htok}"
                cross_host = True
        handler.send_json(
            {"ok": True, "status": "done", "panel_url": panel_url, "clean_panel_url": clean_panel_url, "cross_host": cross_host},
            extra_headers=[
                ("Set-Cookie", clear_setup),
                ("Set-Cookie", panel_cookie),
            ],
        )
        if has_pending_wbip and hasattr(srv, "schedule_public_listener_sync"):
            srv.schedule_public_listener_sync(delay=1.5)
        return

    _send_silent_404(handler)


def _mark_password_done(doc: dict[str, Any], login: str, now_iso: str) -> int:
    doc["password_set"] = True
    doc["stages"]["password"] = "done"
    if doc.get("current") in ("welcome", "password"):
        doc["current"] = "network"
    doc["steps"]["password"] = {"state": "done", "at": now_iso, "login": login}
    return link_revoke_all(doc)


def _mark_stage_done(doc: dict[str, Any], stage: str, next_stage: str, answers: dict[str, Any]) -> None:
    doc["stages"][stage] = "done"
    doc["current"] = next_stage
    doc["answers"].update(answers)


# ── CLI: server.py --setup-issue ────────────────────────────────────────
def cli_setup_issue(srv: Any, argv: list[str]) -> int:
    """`server.py --setup-issue [--new] [--bind] [--url-host=HOST] [--port=PORT]` -> JSON on stdout."""
    new_path = False
    bind_flag: bool | None = None
    url_host = ""
    port_override = ""

    for arg in argv:
        if arg == "--setup-issue":
            continue
        if arg == "--new":
            new_path = True
        elif arg == "--bind":
            bind_flag = True
        elif arg == "--no-bind":
            bind_flag = False
        elif arg.startswith("--url-host="):
            url_host = arg.split("=", 1)[1].strip().strip("[]")
        elif arg.startswith("--port="):
            port_override = arg.split("=", 1)[1].strip()
        else:
            print(f"unknown option: {arg}", file=sys.stderr)
            return 2

    if port_override and (not port_override.isdigit() or not (1 <= int(port_override) <= 65535)):
        print("invalid --port", file=sys.stderr)
        return 2

    pw_exists = srv.password_configured()
    issued: dict[str, Any] = {}

    def _mut(doc: dict[str, Any]) -> None:
        tok = link_issue(
            doc,
            by="cli",
            bind=bind_flag,
            new_path=new_path,
            password_already_set=pw_exists,
        )
        issued["token"] = tok
        issued["base"] = base_of(doc)
        issued["secret_masked"] = secret_masked(doc)
        issued["expires"] = int(doc["link"]["expires"])
        issued["bind"] = bool(doc["link"]["bind"])
        issued["password_set"] = bool(doc["password_set"])

    update_state(srv, _mut)

    dom_cert, _ = srv.domain_cert_paths()
    ip_cert, _k, ip_kind = srv.ip_cert_paths()
    dom = srv.cfg("domain", "").strip()
    if url_host:
        host = url_host
    elif dom and dom_cert:
        host = dom
    elif srv.cfg("cert_host", "").strip():
        host = srv.cfg("cert_host", "").strip()
    else:
        hips = srv.discover_host_ips()
        host = (hips.get("v4") or hips.get("v6") or ["127.0.0.1"])[0]

    port_str = port_override or srv.cfg("webui_port", "").strip() or "9445"
    port_int = int(port_str) if port_str.isdigit() else 9445
    h_fmt = _format_host_for_url(host)
    origin = f"https://{h_fmt}" if port_int == 443 else f"https://{h_fmt}:{port_int}"
    base_url = f"{origin}{issued['base']}/"
    tok = issued["token"]
    full_url = f"{base_url}?t={tok}" if tok else base_url

    cert_kind = "domain" if (dom and dom_cert and host == dom) else (ip_kind or "none")
    fp = srv.cert_sha256_fingerprint(ip_cert) if cert_kind == "self" else ""

    print(
        json.dumps(
            {
                "ok": True,
                "url": full_url,
                "base_url": base_url,
                "path": issued["base"] + "/",
                "secret_masked": issued["secret_masked"],
                "host": host,
                "port": port_int,
                "expires": issued["expires"],
                "expires_in": max(0, int(issued["expires"] - _now())),
                "bind": issued["bind"],
                "has_token": bool(tok),
                "token": tok,
                "password_set": issued["password_set"],
                "cert_kind": cert_kind,
                "fingerprint": fp,
            },
            ensure_ascii=False,
        )
    )
    return 0
