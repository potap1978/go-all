# goVLESS — Copyright (c) 2025-2026 potap1978. All rights reserved.
# Licensed under the goVLESS Source-Available License (see the LICENSE file).
# Redistribution, mirroring, or republishing in any form — whole or partial,
# modified or not — is prohibited without prior written permission.

"""xui_client.py — async wrapper around the 3X-UI HTTP API.

Reads panel URL + credentials from /root/.govless_credentials (KEY=VALUE shell).
Login obtains a session cookie + CSRF token; subsequent writes go through the
HTTP API (we never UPDATE x-ui.db directly for clients/inbounds).

Retry policy (CONTRACT/014 Rule 6): 3× with 5s backoff for transient 5xx /
ECONNREFUSED that look like a 3X-UI restart.
"""
from __future__ import annotations

import asyncio
import contextlib
import ctypes
import ctypes.util
import hashlib
import hmac
import json
import os
import re
import shutil
import sqlite3
import subprocess
import tempfile
import threading
import time
import urllib.parse
from typing import Any

import aiohttp


XUI_DB_PATH = "/etc/x-ui/x-ui.db"
CREDS_PATH = "/root/.govless_credentials"
GOVLESS_CONFIG_PATH = "/opt/govless/config.json"
RETRY_COUNT = 3
RETRY_BACKOFF = 5.0  # seconds

BCRYPT_RE = re.compile(r"^\$2[aby]?\$\d{2}\$")
BCRYPT_FULL_RE = re.compile(r"^\$2[aby]\$[0-9]{2}\$[./A-Za-z0-9]{53}$")
_CRYPT_LOCK = threading.Lock()
_CRYPT_FN: Any = None
_CRYPT_PROBED = False
_PW_VERIFY_CACHE: dict[tuple[str, str], bool] = {}


def _get_libcrypt() -> Any:
    global _CRYPT_FN, _CRYPT_PROBED
    if _CRYPT_PROBED:
        return _CRYPT_FN
    _CRYPT_PROBED = True
    for name in ("libcrypt.so.1", ctypes.util.find_library("crypt")):
        if not name:
            continue
        try:
            lib = ctypes.CDLL(name)
            fn = lib.crypt
            fn.restype = ctypes.c_char_p
            fn.argtypes = (ctypes.c_char_p, ctypes.c_char_p)
            _CRYPT_FN = fn
            return _CRYPT_FN
        except (OSError, AttributeError):
            continue
    return None


def verify_xui_password(password: str | None, stored: str | None) -> bool | None:
    """Verify candidate plaintext password against `users.password` from x-ui.db.

    Returns True on match, False on mismatch (or if candidate itself is a hash/empty),
    or None if `stored` is empty or no bcrypt verifier backend is available.
    """
    if not stored:
        return None
    if not password or BCRYPT_RE.match(password):
        return False
    if not BCRYPT_RE.match(stored):
        return hmac.compare_digest(password.encode("utf-8"), stored.encode("utf-8"))
    if not BCRYPT_FULL_RE.match(stored):
        return False

    pw_b = password.encode("utf-8")
    pw_digest = hashlib.sha256(pw_b).hexdigest()
    cache_key = (pw_digest, stored)
    cached = _PW_VERIFY_CACHE.get(cache_key)
    if cached is not None:
        return cached

    st_b = stored.encode("ascii")
    result: bool | None = None

    crypt_fn = _get_libcrypt()
    if crypt_fn is not None:
        try:
            with _CRYPT_LOCK:
                raw = crypt_fn(pw_b, st_b)
                out = bytes(raw) if raw else b""
            out_s = out.decode("ascii", "replace")
            if BCRYPT_FULL_RE.match(out_s):
                result = hmac.compare_digest(out, st_b)
        except Exception:  # noqa: BLE001
            pass

    if result is None:
        try:
            import bcrypt as _bc  # type: ignore[import-not-found]
            result = bool(_bc.checkpw(pw_b, st_b))
        except Exception:  # noqa: BLE001
            pass

    if result is None:
        ht = shutil.which("htpasswd") or ("/usr/sbin/htpasswd" if os.path.exists("/usr/sbin/htpasswd") else None)
        if ht:
            norm_hash = ("$2y$" + stored[4:]) if stored.startswith("$2b$") else stored
            tmp_path = ""
            try:
                with tempfile.NamedTemporaryFile("w", encoding="ascii", delete=False) as tf:
                    os.chmod(tf.name, 0o600)
                    tf.write(f"u:{norm_hash}\n")
                    tmp_path = tf.name
                res = subprocess.run(
                    [ht, "-vi", tmp_path, "u"],
                    input=pw_b + b"\n",
                    capture_output=True,
                    timeout=5,
                )
                if res.returncode == 0:
                    result = True
                elif res.returncode in (2, 3, 6):
                    result = False
            except Exception:  # noqa: BLE001
                pass
            finally:
                if tmp_path:
                    with contextlib.suppress(OSError):
                        os.unlink(tmp_path)

    if result is not None:
        if len(_PW_VERIFY_CACHE) >= 32:
            _PW_VERIFY_CACHE.clear()
        _PW_VERIFY_CACHE[cache_key] = result
    return result


def read_xui_panel_user_from_db(db_path: str | None = None) -> tuple[str, str]:
    """Read `(username, password_or_hash)` from `users` table in x-ui.db."""
    actual_db = db_path if db_path is not None else XUI_DB_PATH
    if not actual_db or not os.path.isfile(actual_db):
        return "", ""
    try:
        with contextlib.closing(sqlite3.connect(actual_db, timeout=3)) as conn:
            conn.execute("PRAGMA busy_timeout = 3000")
            row = conn.execute("SELECT username, password FROM users LIMIT 1").fetchone()
            if row:
                return str(row[0] or "").strip("\r\n"), str(row[1] or "").strip("\r\n")
    except Exception:  # noqa: BLE001
        pass
    return "", ""


class XuiError(Exception):
    def __init__(self, code: int, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


def _extract_csrf_token(html: str) -> str | None:
    match = re.search(r'csrf-token"\s+content="([^"]+)"', html or "")
    return match.group(1) if match else None


def _quote_path(value: str) -> str:
    return urllib.parse.quote(str(value), safe="")


def _int_or_zero(value: Any) -> int:
    if value in ("", None):
        return 0
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def _bool_val(value: Any, default: bool = True) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value != 0
    if isinstance(value, str):
        v = value.strip().lower()
        if v in ("0", "false", "no", "off", ""):
            return False
        if v in ("1", "true", "yes", "on"):
            return True
    return bool(value)


def _normalize_client_payload(client_obj: dict) -> dict:
    """Normalize loose DB JSON into the stricter 3X-UI v3 Client JSON model."""
    normalized = dict(client_obj)
    for key in ("limitIp", "totalGB", "expiryTime", "tgId", "reset"):
        if key in normalized:
            normalized[key] = _int_or_zero(normalized.get(key))
    if "enable" in normalized:
        normalized["enable"] = _bool_val(normalized.get("enable"), True)
    return normalized


def load_credentials(path: str | None = None) -> dict[str, str]:
    """Load panel creds from the shell-style goVLESS credentials file."""
    actual_path = path if path is not None else CREDS_PATH
    creds: dict[str, str] = {}
    if not os.path.exists(actual_path):
        return creds
    with open(actual_path, "r", encoding="utf-8", errors="replace") as f:
        for raw in f:
            line = raw.rstrip("\r\n")
            if not line or line.lstrip().startswith("#") or "=" not in line:
                continue
            k, _, v = line.partition("=")
            k = k.strip()
            creds[k] = v
    return creds


def _panel_host_from_web_listen(web_listen: str | None) -> str:
    """Map 3X-UI settings.webListen to a dialable host literal (IPv6 bracketed)."""
    listen = (web_listen or "").strip()
    if listen.startswith("[") and listen.endswith("]"):
        listen = listen[1:-1].strip()
    if not listen or listen in ("0.0.0.0", "::", "::0", "*"):
        return "127.0.0.1"
    if ":" in listen:
        return f"[{listen}]"
    return listen


def is_full_xui_db(db_path: str | None = None) -> bool:
    """Return True when sqlite DB has the full 3X-UI schema (users + inbounds + settings)."""
    actual_db = db_path if db_path is not None else XUI_DB_PATH
    if not actual_db or not os.path.isfile(actual_db):
        return False
    try:
        conn = sqlite3.connect(f"file:{actual_db}?mode=ro", uri=True, timeout=5.0)
        try:
            tables = {
                str(r[0])
                for r in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                ).fetchall()
            }
        finally:
            conn.close()
    except sqlite3.Error:
        return False
    return {"users", "inbounds", "settings"} <= tables


def _local_panel_url_from_db(db_path: str | None = None) -> str | None:
    """Build a local 3X-UI URL from sqlite settings, honoring webListen."""
    actual_db = db_path if db_path is not None else XUI_DB_PATH
    settings = read_xui_settings_from_db(actual_db)
    full_db = is_full_xui_db(actual_db)
    port = (settings.get("webPort") or "").strip()
    if not port:
        if not full_db:
            return None
        # R6-XE-02: full 3X-UI schema after `x-ui setting -reset` deletes webPort/
        # webBasePath/webCertFile/webKeyFile and listens on compiled defaults
        # (http://127.0.0.1:2053/).
        port = "2053"
    base_path = (settings.get("webBasePath") or "/").strip() or "/"
    if not base_path.startswith("/"):
        base_path = "/" + base_path
    cert_file = (settings.get("webCertFile") or "").strip()
    key_file = (settings.get("webKeyFile") or "").strip()
    # R4-XE-04: 3X-UI falls back to plain HTTP when webCertFile/webKeyFile are
    # configured in sqlite but missing on disk.
    has_tls_pair = bool(
        cert_file
        and key_file
        and os.path.isfile(cert_file)
        and os.path.isfile(key_file)
    )
    scheme = "https" if has_tls_pair else "http"
    host = _panel_host_from_web_listen(settings.get("webListen"))
    return f"{scheme}://{host}:{port}{base_path.rstrip('/')}".rstrip("/")


def _panel_web_domain_from_db(db_path: str | None = None) -> str:
    """Return configured 3X-UI settings.webDomain (stripped), or empty string."""
    actual_db = db_path if db_path is not None else XUI_DB_PATH
    settings = read_xui_settings_from_db(actual_db)
    return (settings.get("webDomain") or "").strip()


def _is_loopback_url(url: str) -> bool:
    try:
        from urllib.parse import urlsplit
        host = (urlsplit(url).hostname or "").lower()
    except Exception:  # noqa: BLE001
        return False
    return host in ("127.0.0.1", "localhost", "::1")


def _creds_file_sig(path: str | None = None) -> tuple[int, int, int] | None:
    actual_path = path if path is not None else CREDS_PATH
    try:
        st = os.stat(actual_path)
    except OSError:
        return None
    return (st.st_mtime_ns, st.st_size, st.st_ino)


class XuiClient:
    """Minimal async client. Single instance reused across requests."""

    def __init__(self, creds: dict[str, str] | None = None):
        self._creds_from_disk = creds is None
        self._creds_sig = _creds_file_sig() if self._creds_from_disk else None
        self.creds: dict[str, str] = {}
        self.url = "http://127.0.0.1:2053"
        self._web_domain = ""
        self.username = ""
        self.password = ""
        self._apply_creds(creds or load_credentials())
        self._session: aiohttp.ClientSession | None = None
        self._csrf: str | None = None
        self._cookie_jar: aiohttp.CookieJar | None = None
        self._auth_lock = asyncio.Lock()
        self._auth_lock_loop: Any = None
        self._login_lock = self._auth_lock
        self._login_lock_loop: Any = None
        self._session_gen: int = 0
        self._logged_in_at: float = 0.0

    def _get_auth_lock(self) -> asyncio.Lock:
        loop = asyncio.get_running_loop()
        if getattr(self, "_auth_lock_loop", None) is not loop:
            self._auth_lock = asyncio.Lock()
            self._auth_lock_loop = loop
            self._login_lock = self._auth_lock
            self._login_lock_loop = loop
        return self._auth_lock

    def _get_login_lock(self) -> asyncio.Lock:
        return self._get_auth_lock()

    async def _invalidate_session(
        self,
        expected_gen: int,
        *,
        reset_session: bool = False,
        new_url: str | None = None,
        new_web_domain: str | None = None,
    ) -> bool:
        """Clear session state ONLY if no concurrent re-login advanced _session_gen (U26-RACE-03)."""
        async with self._get_auth_lock():
            cur_gen = getattr(self, "_session_gen", 0)
            if cur_gen != expected_gen:
                return False
            if new_url is not None:
                self.url = new_url
            if new_web_domain is not None:
                self._web_domain = new_web_domain
            self._logged_in_at = 0.0
            self._csrf = None
            jar = getattr(self, "_cookie_jar", None)
            if jar is not None:
                jar.clear()
            if reset_session:
                self._session = None
            self._session_gen = cur_gen + 1
            return True

    def _host_headers(self) -> dict[str, str]:
        wd = (getattr(self, "_web_domain", "") or "").strip()
        return {"Host": wd} if wd else {}

    def _apply_creds(self, creds: dict[str, str]) -> None:
        self.creds = dict(creds)
        # Accept several key names for forward compat.
        # Prefer the local URL built from x-ui.db whenever x-ui.db exists: the
        # URL= in the creds file is the PUBLIC one (or a stale loopback URL),
        # which breaks when webListen/webPort/webBasePath/webDomain change in
        # 3X-UI Web UI (QA S-06 / GC-03). Keep explicit loopback creds_url only
        # when x-ui.db does not exist (e.g. mock HTTP unit tests).
        creds_url = (
            self.creds.get("PANEL_URL")
            or self.creds.get("XUI_URL")
            or self.creds.get("URL")
            or ""
        )
        custom_db = getattr(self, "_db_path", None)
        actual_db = custom_db or XUI_DB_PATH
        use_db = bool(os.path.isfile(actual_db)) and (
            getattr(self, "_creds_from_disk", False)
            or custom_db is not None
            or not _is_loopback_url(creds_url)
        )
        if use_db:
            db_loopback = _local_panel_url_from_db(actual_db)
            self.url = (db_loopback or creds_url or "http://127.0.0.1:2053").rstrip("/")
            self._web_domain = _panel_web_domain_from_db(actual_db)
        elif _is_loopback_url(creds_url):
            self.url = creds_url.rstrip("/")          # explicitly local mock — keep as given
            self._web_domain = ""
        else:
            self.url = (creds_url or "http://127.0.0.1:2053").rstrip("/")
            self._web_domain = ""
        self.username = (
            self.creds.get("PANEL_USER")
            or self.creds.get("PANEL_USERNAME")
            or self.creds.get("XUI_USER")
            or self.creds.get("USERNAME")
            or self.creds.get("USER")
            or ""
        )
        self.password = (
            self.creds.get("PANEL_PASS")
            or self.creds.get("PANEL_PASSWORD")
            or self.creds.get("XUI_PASS")
            or self.creds.get("PASSWORD")
            or self.creds.get("PASS")
            or ""
        )
        if getattr(self, "_creds_from_disk", False):
            db_user, db_pass = read_xui_panel_user_from_db(actual_db)
            if db_user:
                self.username = db_user
            if db_pass and not BCRYPT_RE.match(db_pass):
                self.password = db_pass

    async def _ensure_session(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            self._cookie_jar = aiohttp.CookieJar(unsafe=True)
            timeout = aiohttp.ClientTimeout(total=30)
            # Loopback + the domain's certificate (or a self-signed one) never
            # verifies; the bash side already uses `curl -k https://127.0.0.1`.
            self._session = aiohttp.ClientSession(
                cookie_jar=self._cookie_jar, timeout=timeout,
                connector=aiohttp.TCPConnector(ssl=False),
            )
        return self._session

    async def close(self) -> None:
        async with self._get_auth_lock():
            sess = self._session
            self._session = None
            self._csrf = None
            self._logged_in_at = 0.0
            self._session_gen = getattr(self, "_session_gen", 0) + 1
            if sess is not None and not getattr(sess, "closed", False):
                await sess.close()

    async def _login(self) -> int:
        async with self._get_auth_lock():
            if self._creds_from_disk:
                actual_creds = getattr(self, "_creds_path", None) or CREDS_PATH
                actual_db = getattr(self, "_db_path", None) or XUI_DB_PATH
                sig = _creds_file_sig(actual_creds)
                if sig != self._creds_sig:
                    self._creds_sig = sig
                    fresh = load_credentials(actual_creds)
                    if fresh:
                        self._apply_creds(fresh)
                    self._csrf = None
                    self._logged_in_at = 0.0
                    if self._cookie_jar is not None:
                        self._cookie_jar.clear()
                if os.path.isfile(actual_db):
                    db_url = _local_panel_url_from_db(actual_db)
                    if db_url and db_url.rstrip("/") != self.url:
                        self.url = db_url.rstrip("/")
                        self._csrf = None
                        self._logged_in_at = 0.0
                        if self._cookie_jar is not None:
                            self._cookie_jar.clear()
                    db_domain = _panel_web_domain_from_db(actual_db)
                    if db_domain != getattr(self, "_web_domain", ""):
                        self._web_domain = db_domain
                        self._csrf = None
                        self._logged_in_at = 0.0
                        if self._cookie_jar is not None:
                            self._cookie_jar.clear()
                db_user, db_pass = read_xui_panel_user_from_db(actual_db)
                if db_user and db_user != self.username:
                    self.username = db_user
                    self._csrf = None
                    self._logged_in_at = 0.0
                    if self._cookie_jar is not None:
                        self._cookie_jar.clear()
                if db_pass and not BCRYPT_RE.match(db_pass) and db_pass != self.password:
                    self.password = db_pass
                    self._csrf = None
                    self._logged_in_at = 0.0
                    if self._cookie_jar is not None:
                        self._cookie_jar.clear()

            # If we logged in <2 min ago and session is still open (and neither
            # credentials on disk nor live x-ui.db user/url changed), reuse cookie.
            if (
                self._logged_in_at
                and (time.time() - self._logged_in_at) < 120
                and self._session is not None
                and not getattr(self._session, "closed", False)
            ):
                return getattr(self, "_session_gen", 0)
            session = await self._ensure_session()
            if self._cookie_jar is not None:
                self._cookie_jar.clear()
            data = {"username": self.username, "password": self.password}
            host_hdrs = self._host_headers()
            headers: dict[str, str] = dict(host_hdrs)

            async def _fetch_csrf() -> str | None:
                # 3X-UI v3.0+ exposes GET /csrf-token which calls EnsureCSRFToken(c)
                # + s.Save(), returning {"success": true, "obj": "<token>"} and
                # persisting the CSRF token inside the 3x-ui session cookie.
                get_kw = {"headers": host_hdrs} if host_hdrs else {}
                try:
                    async with session.get(f"{self.url}/csrf-token", **get_kw) as cresp:
                        ctext = await cresp.text()
                        if cresp.status >= 500:
                            raise XuiError(503, f"panel HTTP {cresp.status}: {ctext[:200]}")
                        if cresp.status == 200 and ctext:
                            cpayload = json.loads(ctext)
                            if isinstance(cpayload, dict) and cpayload.get("success"):
                                obj = cpayload.get("obj")
                                if isinstance(obj, str) and obj:
                                    return obj
                except XuiError:
                    raise
                except RuntimeError as rerr:
                    if "closed" in str(rerr).lower():
                        raise
                except Exception:
                    pass
                # Fallback for older builds (<meta name="csrf-token">) and v2.x.
                async with session.get(f"{self.url}/", **get_kw) as resp:
                    html = await resp.text()
                    if resp.status >= 500:
                        raise XuiError(503, f"panel HTTP {resp.status}: {html[:200]}")
                    return _extract_csrf_token(html)

            self._csrf = await _fetch_csrf()
            if self._csrf:
                headers["X-CSRF-Token"] = self._csrf

            async with session.post(f"{self.url}/login", data=data, headers=headers) as resp:
                text = await resp.text()
                if resp.status != 200:
                    raise XuiError(503, f"login HTTP {resp.status}: {text[:200]}")
                try:
                    payload = json.loads(text)
                except ValueError:
                    raise XuiError(503, f"login non-JSON response: {text[:200]}")
                if not payload.get("success"):
                    raise XuiError(401, f"login failed: {payload.get('msg', 'no msg')}")
            # Since 3X-UI v3.12.0, SetLoginUser() calls s.Clear() on POST /login,
            # wiping the pre-login CSRF token from the session cookie. Mint and
            # fetch a fresh post-login session CSRF token so POSTs do not 403.
            self._csrf = None
            if self._cookie_jar is not None:
                for cookie in self._cookie_jar:
                    if cookie.key.lower() in ("csrf_token", "csrf", "x-csrf-token"):
                        self._csrf = cookie.value
                        break
            if self._csrf is None:
                self._csrf = await _fetch_csrf()
            self._logged_in_at = time.time()
            self._session_gen = getattr(self, "_session_gen", 0) + 1
            return self._session_gen

    async def probe_reachable(self) -> None:
        """Verify 3X-UI panel HTTP endpoint responds (used when 2FA gates /login)."""
        async with self._get_auth_lock():
            if self._creds_from_disk:
                actual_db = getattr(self, "_db_path", None) or XUI_DB_PATH
                if os.path.isfile(actual_db):
                    db_url = _local_panel_url_from_db(actual_db)
                    if db_url and db_url.rstrip("/") != self.url:
                        self.url = db_url.rstrip("/")
                    db_domain = _panel_web_domain_from_db(actual_db)
                    if db_domain != getattr(self, "_web_domain", ""):
                        self._web_domain = db_domain
            session = await self._ensure_session()
            host_hdrs = self._host_headers()
            get_kw = {"headers": host_hdrs} if host_hdrs else {}
            async with session.get(f"{self.url}/", **get_kw) as resp:
                text = await resp.text()
                if resp.status >= 400:
                    raise XuiError(503, f"panel HTTP {resp.status}: {text[:200]}")

    async def _request(
        self,
        method: str,
        path: str,
        *,
        json_body: Any = None,
        data: Any = None,
        retries: int = RETRY_COUNT,
    ) -> Any:
        """Issue HTTP request with auto-login + retry on 5xx/connection errors."""
        actual_db = getattr(self, "_db_path", None) or XUI_DB_PATH
        if getattr(self, "_creds_from_disk", False) and not os.path.isfile(actual_db):
            raise XuiError(503, "3X-UI panel is not installed (x-ui.db missing)")
        allow_db_resync = bool(
            getattr(self, "_creds_from_disk", False)
            or getattr(self, "_db_path", None) is not None
        ) and os.path.isfile(actual_db)

        last_err: Exception | None = None
        conn_err_cls = getattr(aiohttp, "ClientConnectionError", OSError)
        client_err_cls = getattr(aiohttp, "ClientError", conn_err_cls)
        basepath_resynced = False
        attempt = 0
        while attempt < retries:
            req_gen = getattr(self, "_session_gen", 0)
            try:
                await self._login()  # idempotent if recent
                async with self._get_auth_lock():
                    session = await self._ensure_session()
                    req_gen = getattr(self, "_session_gen", 0)
                    headers = {"X-Requested-With": "XMLHttpRequest"}
                    headers.update(self._host_headers())
                    if self._csrf:
                        headers["X-CSRF-Token"] = self._csrf
                    url = f"{self.url}{path}"
                async with session.request(
                    method,
                    url,
                    json=json_body,
                    data=data,
                    headers=headers,
                    allow_redirects=False,
                ) as resp:
                    text = await resp.text()
                    if resp.status >= 500:
                        raise XuiError(503, f"3X-UI {resp.status}: {text[:200]}")
                    if resp.status in (401, 403) or (300 <= resp.status < 400):
                        # Cookie/CSRF expired or panel redirected to /login — invalidate ONLY
                        # if no concurrent coroutine already established a newer session generation.
                        await self._invalidate_session(req_gen)
                        raise XuiError(401, f"3X-UI auth: {resp.status} {text[:200]}")
                    if resp.status == 404 and not basepath_resynced and allow_db_resync:
                        db_url = _local_panel_url_from_db(actual_db)
                        if db_url and db_url.rstrip("/") != self.url:
                            await self._invalidate_session(
                                req_gen,
                                new_url=db_url.rstrip("/"),
                                new_web_domain=_panel_web_domain_from_db(actual_db),
                            )
                            basepath_resynced = True
                            continue
                    if resp.status >= 400:
                        raise XuiError(resp.status, f"3X-UI HTTP {resp.status}: {text[:200]}")
                    if not text:
                        return None
                    try:
                        payload = json.loads(text)
                    except ValueError:
                        return {"raw": text}
                    if isinstance(payload, dict) and payload.get("success") is False:
                        msg = payload.get("msg") or "no msg"
                        raise XuiError(400, f"3X-UI API failed: {msg}")
                    return payload
            except (client_err_cls, conn_err_cls, asyncio.TimeoutError, XuiError, RuntimeError) as e:
                if isinstance(e, RuntimeError):
                    if "closed" not in str(e).lower():
                        raise
                    # Session/connector was closed concurrently (e.g. panel_creds_rotate / backup_restore).
                    # Reset session handle and recreate on next attempt instead of raising HTTP 500.
                    await self._invalidate_session(req_gen, reset_session=True)
                    last_err = e
                    if attempt < retries - 1:
                        attempt += 1
                        await asyncio.sleep(0.05)
                        continue
                    raise XuiError(503, f"3X-UI session closed during maintenance: {e}")
                last_err = e
                if isinstance(e, (client_err_cls, conn_err_cls, asyncio.TimeoutError)):
                    await self._invalidate_session(req_gen)
                # Retry transient / 5xx and expired-cookie/CSRF auth failure (fast on first retry).
                if isinstance(e, XuiError) and e.code in (401, 403):
                    if "3X-UI auth:" in e.message and attempt < retries - 1:
                        delay = 0.05 if attempt == 0 else RETRY_BACKOFF
                        attempt += 1
                        await asyncio.sleep(delay)
                        continue
                    raise
                if isinstance(e, XuiError) and e.code not in (503, 502, 504):
                    raise
                if attempt < retries - 1:
                    attempt += 1
                    await asyncio.sleep(RETRY_BACKOFF)
                    continue
                if isinstance(e, XuiError):
                    raise
                raise XuiError(503, f"3X-UI unavailable: {e}")
        if last_err:
            raise XuiError(503, f"3X-UI unavailable after retries: {last_err}")
        raise XuiError(503, "3X-UI unavailable")

    # ── 3X-UI endpoints ────────────────────────────────────────────────
    async def list_inbounds(self) -> list[dict]:
        resp = await self._request("GET", "/panel/api/inbounds/list")
        if isinstance(resp, dict) and "obj" in resp:
            return resp.get("obj") or []
        if isinstance(resp, list):
            return resp
        return []

    async def get_inbound(self, inbound_id: int) -> dict | None:
        resp = await self._request("GET", f"/panel/api/inbounds/get/{int(inbound_id)}")
        if isinstance(resp, dict):
            return resp.get("obj") or resp
        return None

    async def add_client(self, inbound_id: int, client_obj: dict) -> dict:
        """Add a client to an existing inbound.

        3X-UI v3 uses /panel/api/clients/add. Older v2 panels use the
        inbound-scoped addClient endpoint, so keep a 404 fallback.
        """
        client_obj = _normalize_client_payload(client_obj)
        try:
            return await self._request(
                "POST",
                "/panel/api/clients/add",
                json_body={"client": client_obj, "inboundIds": [int(inbound_id)]},
            )
        except XuiError as exc:
            if exc.code != 404:
                raise

        body = {
            "id": str(int(inbound_id)),
            "settings": json.dumps({"clients": [client_obj]}),
        }
        return await self._request("POST", "/panel/api/inbounds/addClient", data=body)

    async def update_client(
        self,
        inbound_id: int,
        uuid: str,
        client_obj: dict,
        *,
        old_email: str | None = None,
        patch_obj: dict | None = None,
    ) -> dict:
        full_obj = _normalize_client_payload(client_obj)
        v3_body = _normalize_client_payload(patch_obj) if patch_obj is not None else full_obj
        # 3X-UI v3 POST /panel/api/clients/update/:email looks up :email as the
        # EXISTING email before renaming; pass old_email when renaming a client.
        # Sending a partial `patch_obj` preserves omitted fields (`flow_override`,
        # `tgId`, `group`) in 3X-UI v3.12+, while `full_obj` is kept for v2 fallback.
        target_email = str(old_email or full_obj.get("email") or "")
        if target_email:
            try:
                return await self._request(
                    "POST",
                    f"/panel/api/clients/update/{_quote_path(target_email)}",
                    json_body=v3_body,
                )
            except XuiError as exc:
                if exc.code != 404:
                    raise

        body = {
            "id": str(int(inbound_id)),
            "settings": json.dumps({"clients": [full_obj]}),
        }
        return await self._request(
            "POST", f"/panel/api/inbounds/updateClient/{uuid}", data=body
        )

    async def delete_client(
        self, inbound_id: int, uuid: str, email: str | None = None
    ) -> dict:
        if email:
            try:
                return await self._request(
                    "POST", f"/panel/api/clients/del/{_quote_path(email)}"
                )
            except XuiError as exc:
                if exc.code != 404:
                    raise
        return await self._request(
            "POST", f"/panel/api/inbounds/{int(inbound_id)}/delClient/{uuid}"
        )

    async def reset_client_traffic(self, inbound_id: int, email: str) -> dict:
        # 3X-UI uses email/name to identify when resetting traffic on a client row.
        try:
            return await self._request(
                "POST", f"/panel/api/clients/resetTraffic/{_quote_path(email)}"
            )
        except XuiError as exc:
            if exc.code != 404:
                raise
        return await self._request(
            "POST",
            f"/panel/api/inbounds/{int(inbound_id)}/resetClientTraffic/{urllib.parse.quote(email)}",
        )

    async def toggle_inbound(self, inbound_id: int, enable: bool) -> dict:
        """Enable/disable an inbound WITHOUT clobbering it.

        3X-UI v3.12.0+ exposes POST /panel/api/inbounds/setEnable/<id>, while
        POST /panel/api/inbounds/update/<id> ignores `enable: false` on v3.12+.
        Call /setEnable/<id> first, and fall back to full-object /update/<id>
        only on 404 (legacy 2.x panels).
        """
        cur = await self.get_inbound(int(inbound_id))
        if not isinstance(cur, dict) or not cur.get("port") or not cur.get("settings"):
            raise XuiError(404, f"inbound {inbound_id} not found or empty; refusing to toggle")
        target_en = bool(enable)
        try:
            resp = await self._request(
                "POST",
                f"/panel/api/inbounds/setEnable/{int(inbound_id)}",
                json_body={"enable": target_en},
            )
            after = await self.get_inbound(int(inbound_id))
            if isinstance(after, dict) and "enable" in after and _bool_val(after.get("enable"), True) != target_en:
                raise XuiError(500, f"3X-UI did not apply enable={target_en} on inbound {inbound_id}")
            return resp
        except XuiError as exc:
            if exc.code != 404:
                raise

        body = dict(cur)
        body["enable"] = target_en
        for k in ("settings", "streamSettings", "sniffing", "allocate"):
            if isinstance(body.get(k), (dict, list)):
                body[k] = json.dumps(body[k])
        return await self._request(
            "POST", f"/panel/api/inbounds/update/{int(inbound_id)}", json_body=body
        )

    async def restart_xray(self) -> dict:
        """Relaunch the Xray child process without restarting x-ui.service."""
        try:
            return await self._request(
                "POST", "/panel/api/server/restartXrayService", json_body={}
            )
        except XuiError as exc:
            if exc.code != 404:
                raise
            return await self._request("POST", "/panel/xray/restart", json_body={})

    _GOVLESS_TLS12_CIPHERS = (
        "TLS_ECDHE_ECDSA_WITH_AES_128_GCM_SHA256:"
        "TLS_ECDHE_RSA_WITH_AES_128_GCM_SHA256:"
        "TLS_ECDHE_ECDSA_WITH_AES_256_GCM_SHA384:"
        "TLS_ECDHE_RSA_WITH_AES_256_GCM_SHA384:"
        "TLS_ECDHE_ECDSA_WITH_CHACHA20_POLY1305_SHA256:"
        "TLS_ECDHE_RSA_WITH_CHACHA20_POLY1305_SHA256"
    )

    async def update_inbound_tls_version(
        self,
        inbound_id: int,
        min_ver: str,
        max_ver: str,
        *,
        restart_xray: bool = True,
    ) -> dict:
        """Switch TLS min/max version on a Pro VLESS TLS inbound and sync TCP Vision flow.

        3X-UI v3.12+ stores client `flow` in a separate `clients` table and
        rebuilds `inbounds.settings` from it on inbound update, so we update
        every client via `update_client` first, then update `streamSettings` +
        `settings` on the inbound, and finally relaunch Xray so `bin/config.json`
        and the subscription server immediately serve the updated settings.
        """
        cur = await self.get_inbound(int(inbound_id))
        if (
            not isinstance(cur, dict)
            or not cur.get("port")
            or not cur.get("settings")
            or not cur.get("streamSettings")
        ):
            raise XuiError(404, f"inbound {inbound_id} not found or empty; refusing to update TLS")

        ss_raw = cur["streamSettings"]
        st_raw = cur["settings"]
        ss = json.loads(ss_raw) if isinstance(ss_raw, str) else dict(ss_raw)
        st = json.loads(st_raw) if isinstance(st_raw, str) else dict(st_raw)
        if ss.get("security") != "tls":
            raise XuiError(409, f"inbound {inbound_id} is not a TLS inbound")

        network = str(ss.get("network") or "tcp")
        target_flow = "xtls-rprx-vision" if (network == "tcp" and max_ver == "1.3") else ""

        ts = dict(ss.get("tlsSettings") or {})
        ts["minVersion"] = str(min_ver)
        ts["maxVersion"] = str(max_ver)
        # Preserve custom non-goVLESS cipherSuites configured in 3X-UI Web UI (GC-07).
        cur_ciphers = str(ts.get("cipherSuites") or "").strip()
        if str(max_ver) == "1.2":
            if not cur_ciphers:
                ts["cipherSuites"] = self._GOVLESS_TLS12_CIPHERS
        else:
            if cur_ciphers == self._GOVLESS_TLS12_CIPHERS:
                ts["cipherSuites"] = ""
        ss["tlsSettings"] = ts

        clients = list(st.get("clients") or [])
        db_flows: dict[str, str] = {}
        override_flows: dict[str, str] = {}
        actual_db = getattr(self, "_db_path", None) or XUI_DB_PATH
        if os.path.exists(actual_db):
            try:
                conn = sqlite3.connect(f"file:{actual_db}?mode=ro", uri=True, timeout=3.0)
                try:
                    tables = {
                        r[0]
                        for r in conn.execute(
                            "SELECT name FROM sqlite_master WHERE type='table'"
                        ).fetchall()
                    }
                    if "clients" in tables:
                        for em, fl in conn.execute("SELECT email, flow FROM clients").fetchall():
                            if em:
                                db_flows[str(em)] = str(fl or "")
                    if "client_inbounds" in tables:
                        ci_cols = {
                            str(r[1])
                            for r in conn.execute("PRAGMA table_info(client_inbounds)").fetchall()
                        }
                        if (
                            "clients" in tables
                            and {"client_id", "inbound_id", "flow_override"} <= ci_cols
                        ):
                            for em, fo in conn.execute(
                                "SELECT c.email, ci.flow_override "
                                "FROM client_inbounds ci "
                                "JOIN clients c ON c.id = ci.client_id "
                                "WHERE ci.inbound_id = ?",
                                (int(inbound_id),),
                            ).fetchall():
                                if em:
                                    override_flows[str(em)] = str(fo or "")
                        elif {"email", "inbound_id", "flow_override"} <= ci_cols:
                            for em, fo in conn.execute(
                                "SELECT email, flow_override FROM client_inbounds WHERE inbound_id = ?",
                                (int(inbound_id),),
                            ).fetchall():
                                if em:
                                    override_flows[str(em)] = str(fo or "")
                finally:
                    conn.close()
            except sqlite3.Error:
                pass

        use_patch = type(self).update_client is XuiClient.update_client
        updated_originals: list[tuple[int, str, dict]] = []
        try:
            for cli in clients:
                em = str(cli.get("email") or "")
                inb_fl = str(cli.get("flow") or "")
                db_fl = db_flows.get(em, inb_fl)
                ov_drifted = (em in override_flows) and (override_flows[em] != target_flow)
                if inb_fl != target_flow or db_fl != target_flow or ov_drifted:
                    orig_cli = dict(cli)
                    if em in override_flows and override_flows[em]:
                        orig_cli["flow"] = override_flows[em]
                    else:
                        orig_cli["flow"] = db_fl if em in db_flows else inb_fl
                    updated_cli = dict(cli)
                    updated_cli["flow"] = target_flow
                    uid = str(updated_cli.get("id") or "")
                    if uid:
                        if use_patch:
                            await self.update_client(
                                int(inbound_id), uid, updated_cli, patch_obj={"flow": target_flow}
                            )
                        else:
                            await self.update_client(int(inbound_id), uid, updated_cli)
                        updated_originals.append((int(inbound_id), uid, orig_cli))
                cli["flow"] = target_flow
            st["clients"] = clients

            body = dict(cur)
            body["streamSettings"] = json.dumps(ss)
            body["settings"] = json.dumps(st)
            for k in ("sniffing", "allocate"):
                if isinstance(body.get(k), (dict, list)):
                    body[k] = json.dumps(body[k])
            await self._request(
                "POST", f"/panel/api/inbounds/update/{int(inbound_id)}", json_body=body
            )
        except Exception:
            for rb_ib, rb_uid, rb_cli in reversed(updated_originals):
                try:
                    if use_patch:
                        await self.update_client(
                            rb_ib, rb_uid, rb_cli, patch_obj={"flow": str(rb_cli.get("flow") or "")}
                        )
                    else:
                        await self.update_client(rb_ib, rb_uid, rb_cli)
                except Exception:  # noqa: BLE001 — best-effort rollback
                    pass
            raise
        restarted = False
        if restart_xray:
            try:
                await self.restart_xray()
                restarted = True
            except XuiError:
                restarted = False
        return {
            "inbound_id": int(inbound_id),
            "network": network,
            "min_version": str(min_ver),
            "max_version": str(max_ver),
            "flow": target_flow,
            "xray_restarted": restarted,
        }

    async def get_onlines(self) -> list[str]:
        try:
            resp = await self._request("POST", "/panel/api/clients/onlines")
        except XuiError as exc:
            if exc.code != 404:
                raise
            resp = await self._request("POST", "/panel/api/inbounds/onlines")
        if isinstance(resp, dict) and "obj" in resp:
            return resp.get("obj") or []
        if isinstance(resp, list):
            return resp
        return []


# ── Direct sqlite read helpers (read-only — writes go through HTTP API) ──
def read_inbounds_from_db(db_path: str | None = None) -> list[dict]:
    """Read all inbound rows from /etc/x-ui/x-ui.db (READ ONLY).

    Returns list of dicts with parsed settings/stream_settings.
    """
    db_path = db_path if db_path is not None else XUI_DB_PATH
    if not os.path.exists(db_path):
        return []
    try:
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=5.0)
        conn.row_factory = sqlite3.Row
        try:
            cols = {
                str(r[1])
                for r in conn.execute("PRAGMA table_info(inbounds)").fetchall()
            }
            sel = [
                "id",
                "port",
                "protocol",
                "remark",
                "enable",
                "settings",
                "stream_settings",
                "sniffing",
                "listen",
            ]
            for opt in ("share_addr_strategy", "share_addr"):
                if opt in cols:
                    sel.append(opt)
            rows = conn.execute(
                f"SELECT {', '.join(sel)} FROM inbounds ORDER BY id"
            ).fetchall()
        finally:
            conn.close()
    except sqlite3.Error:
        return []
    out: list[dict] = []
    for r in rows:
        d = dict(r)
        try:
            d["settings_obj"] = json.loads(d.get("settings") or "{}")
        except ValueError:
            d["settings_obj"] = {}
        try:
            d["stream_obj"] = json.loads(d.get("stream_settings") or "{}")
        except ValueError:
            d["stream_obj"] = {}
        out.append(d)
    return out


def read_client_traffics_from_db(db_path: str | None = None) -> dict[str, dict]:
    """Return dict keyed by client email of {up, down, total, enable, expiry_time}."""
    db_path = db_path if db_path is not None else XUI_DB_PATH
    if not os.path.exists(db_path):
        return {}
    try:
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=5.0)
        conn.row_factory = sqlite3.Row
        try:
            # Schema name varies across 3X-UI versions: client_traffics is canonical.
            rows = conn.execute(
                "SELECT email, up, down, total, enable, expiry_time FROM client_traffics"
            ).fetchall()
        finally:
            conn.close()
    except sqlite3.Error:
        return {}
    return {r["email"]: dict(r) for r in rows}


def read_client_emails_from_db(db_path: str | None = None) -> dict[str, set[str]]:
    """Return lowercase email -> set of lowercase client UUIDs from 3X-UI v3 `clients` table."""
    db_path = db_path if db_path is not None else XUI_DB_PATH
    if not os.path.exists(db_path):
        return {}
    out: dict[str, set[str]] = {}
    try:
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=5.0)
        try:
            tables = {
                r[0]
                for r in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                ).fetchall()
            }
            if "clients" in tables:
                cols = {
                    str(r[1])
                    for r in conn.execute("PRAGMA table_info(clients)").fetchall()
                }
                id_col = "uuid" if "uuid" in cols else "id"
                for em, cid in conn.execute(f"SELECT email, {id_col} FROM clients").fetchall():
                    if em:
                        key = str(em).strip().lower()
                        if key:
                            val = str(cid or "").strip().lower()
                            if val:
                                out.setdefault(key, set()).add(val)
        finally:
            conn.close()
    except sqlite3.Error:
        return {}
    return out


def read_clients_table_from_db(db_path: str | None = None) -> dict[str, dict]:
    """Return dict keyed by client email from 3X-UI v3 `clients` table (READ ONLY).

    Includes available columns among: email, uuid, enable, sub_id.
    Returns {} when the `clients` table does not exist (legacy v2.x).
    """
    db_path = db_path if db_path is not None else XUI_DB_PATH
    if not os.path.exists(db_path):
        return {}
    out: dict[str, dict] = {}
    try:
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=5.0)
        try:
            tables = {
                r[0]
                for r in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                ).fetchall()
            }
            if "clients" not in tables:
                return {}
            cols = {
                str(r[1])
                for r in conn.execute("PRAGMA table_info(clients)").fetchall()
            }
            if "email" not in cols:
                return {}
            sel = ["email"]
            has_uuid = "uuid" in cols
            has_enable = "enable" in cols
            has_sub_id = "sub_id" in cols
            if has_uuid:
                sel.append("uuid")
            if has_enable:
                sel.append("enable")
            if has_sub_id:
                sel.append("sub_id")
            for row in conn.execute(f"SELECT {', '.join(sel)} FROM clients").fetchall():
                rec = dict(zip(sel, row))
                em = str(rec.get("email") or "")
                if not em:
                    continue
                entry: dict[str, Any] = {"email": em}
                if has_uuid:
                    entry["uuid"] = str(rec.get("uuid") or "")
                if has_enable and rec.get("enable") is not None:
                    entry["enable"] = _bool_val(rec.get("enable"), True)
                if has_sub_id and rec.get("sub_id") is not None:
                    entry["sub_id"] = str(rec.get("sub_id") or "")
                out[em] = entry
        finally:
            conn.close()
    except sqlite3.Error:
        return {}
    return out


def read_xui_settings_from_db(db_path: str | None = None) -> dict[str, str]:
    """Return 3X-UI settings key/value pairs from sqlite."""
    db_path = db_path if db_path is not None else XUI_DB_PATH
    if not os.path.exists(db_path):
        return {}
    try:
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=5.0)
        try:
            rows = conn.execute("SELECT key, value FROM settings").fetchall()
        finally:
            conn.close()
    except sqlite3.Error:
        return {}
    return {str(k): "" if v is None else str(v) for k, v in rows}


def _default_fingerprint_from_config(cfg_path: str | None = None) -> str:
    actual_cfg = cfg_path if cfg_path is not None else GOVLESS_CONFIG_PATH
    try:
        if os.path.exists(actual_cfg):
            with open(actual_cfg, "r", encoding="utf-8") as f:
                cfg = json.load(f) or {}
            fp = str(cfg.get("fingerprint") or "").strip()
            if fp:
                return fp
    except (OSError, ValueError):
        pass
    return "safari"


# ── VLESS link reconstruction (port of regenerate_links_from_db) ─────────
def build_vless_links(
    server: str,
    inbounds: list[dict],
    *,
    only_enabled: bool = True,
    default_fp: str | None = None,
    cfg_path: str | None = None,
) -> list[dict]:
    """Port of lib/xui_api.sh:regenerate_links_from_db.

    Builds VLESS URIs per (client × transport × security). Returns list of
    {name, uuid, inbound_id, port, link, network, security}.
    """
    out: list[dict] = []
    quote = lambda x: urllib.parse.quote(str(x), safe="")
    fallback_fp = (default_fp or "").strip() or _default_fingerprint_from_config(cfg_path)
    raw_srv = str(server or "").strip()
    bare_srv = raw_srv[1:-1] if (raw_srv.startswith("[") and raw_srv.endswith("]")) else raw_srv
    host_uri = f"[{bare_srv}]" if ":" in bare_srv else bare_srv

    for ib in inbounds:
        if only_enabled and not _bool_val(ib.get("enable", True), True):
            continue
        protocol = ib.get("protocol", "vless")
        if protocol != "vless":
            continue
        port = ib.get("port") or 443
        settings = ib.get("settings_obj") or {}
        stream = ib.get("stream_obj") or {}
        clients = settings.get("clients") or []
        if not clients:
            continue

        network = stream.get("network", "tcp")
        security = stream.get("security", "tls")

        ib_bare_srv = bare_srv
        ib_host_uri = host_uri
        share_addr = str(ib.get("share_addr") or "").strip()
        share_strat = str(ib.get("share_addr_strategy") or "").strip().lower()
        if share_addr and share_strat in ("", "custom"):
            sa = (
                share_addr[1:-1]
                if (share_addr.startswith("[") and share_addr.endswith("]"))
                else share_addr
            )
            if sa:
                ib_bare_srv = sa
                ib_host_uri = f"[{sa}]" if ":" in sa else sa

        if security == "reality":
            rs = stream.get("realitySettings", {}) or {}
            pbk = (rs.get("settings") or {}).get("publicKey") or rs.get("publicKey", "")
            sni_list = rs.get("serverNames") or [""]
            sni = (rs.get("settings") or {}).get("serverName") or (sni_list[0] if sni_list else "")
            sid_list = rs.get("shortIds") or [""]
            sid = sid_list[0] if sid_list else ""
            fp = str((rs.get("settings") or {}).get("fingerprint") or "").strip() or fallback_fp
            spx = (rs.get("settings") or {}).get("spiderX") or rs.get("spiderX") or "/"
            common = (
                f"security=reality&pbk={quote(pbk)}&fp={quote(fp)}"
                f"&sni={quote(sni)}&sid={quote(sid)}&spx={quote(spx)}"
            )
        elif security == "tls":
            ts = stream.get("tlsSettings", {}) or {}
            sni = ts.get("serverName") or ib_bare_srv
            fp = str((ts.get("settings") or {}).get("fingerprint") or "").strip() or fallback_fp
            common = f"security=tls&sni={quote(sni)}&fp={quote(fp)}"
            alpn_list = ts.get("alpn") or []
            if alpn_list:
                common += f"&alpn={quote(','.join(alpn_list))}"
        else:
            common = f"security={quote(security)}"

        for cli in clients:
            if only_enabled and not _bool_val(cli.get("enable", True), True):
                continue
            uuid = cli.get("id")
            if not uuid:
                continue
            name = cli.get("email") or f"user-{uuid[:8]}"
            enc_name = quote(name)
            params = f"encryption=none&type={quote(network)}&{common}"
            flow = cli.get("flow") or ""

            if network == "tcp":
                if flow:
                    params += f"&flow={quote(flow)}"
            elif network == "xhttp":
                xs = stream.get("xhttpSettings", {}) or {}
                path_q = quote(xs.get("path", "/") or "/")
                mode_ = quote(xs.get("mode", "auto") or "auto")
                host_x = xs.get("host", "") or ""
                params += f"&path={path_q}&mode={mode_}"
                if host_x:
                    params += f"&host={quote(host_x)}"
            elif network == "grpc":
                gs = stream.get("grpcSettings", {}) or {}
                sn = gs.get("serviceName", "") or ""
                mode_ = "multi" if gs.get("multiMode") else "gun"
                authority = gs.get("authority", "") or ""
                params += f"&serviceName={quote(sn)}&mode={mode_}"
                if authority:
                    params += f"&authority={quote(authority)}"
            elif network == "ws":
                ws = stream.get("wsSettings", {}) or {}
                path_q = quote(ws.get("path", "/") or "/")
                host_h = ws.get("host") or (ws.get("headers", {}) or {}).get("Host", "") or ""
                params += f"&path={path_q}"
                if host_h:
                    params += f"&host={quote(host_h)}"

            link = f"vless://{uuid}@{ib_host_uri}:{port}?{params}#{enc_name}"
            out.append(
                {
                    "name": name,
                    "uuid": uuid,
                    "inbound_id": ib.get("id"),
                    "port": port,
                    "link": link,
                    "network": network,
                    "security": security,
                    "flow": cli.get("flow") or "",
                }
            )
    return out
