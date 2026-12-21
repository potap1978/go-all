#!/usr/bin/env python3
# goVLESS — Copyright (c) 2025-2026 potap1978. All rights reserved.
# Licensed under the goVLESS Source-Available License (see the LICENSE file).
# Redistribution, mirroring, or republishing in any form — whole or partial,
# modified or not — is prohibited without prior written permission.
"""xui_cred_sync.py — Automatic 3X-UI CLI/menu credential sync & bcrypt verifier.

Installed to /usr/local/bin/govless-xui-sync (0755, root:root) and hooked into
/usr/bin/x-ui (and /usr/local/x-ui/x-ui.sh) so changing login, password, port,
webBasePath, TLS cert, or resetting settings via `x-ui` immediately syncs
/root/.govless_credentials (0600) without exposing secrets on process argv.

Also provides `--verify-db <x-ui.db>` (candidate password on stdin) for fast
(<10ms on Linux libxcrypt) bcrypt verification in Bash `load_credentials()`.
"""
from __future__ import annotations

import contextlib
import ctypes
import ctypes.util
import datetime
import hmac
import ipaddress
import json
import os
import re
import shutil
import socket
import sqlite3
import stat
import subprocess
import sys
import tempfile
import threading
from urllib.parse import urlsplit


DEFAULT_XUI_DB = "/etc/x-ui/x-ui.db"
DEFAULT_CREDS_FILE = "/root/.govless_credentials"
DEFAULT_GOVLESS_CONFIG = "/opt/govless/config.json"
DEFAULT_XUI_DIR = "/usr/local/x-ui"
DEFAULT_XUI_MENU = "/usr/bin/x-ui"
DEFAULT_SYNC_BIN = "/usr/local/bin/govless-xui-sync"

HOOK_BEGIN = "# GOVLESS_XUI_CRED_SYNC_HOOK_V1 — BEGIN"
HOOK_END = "# GOVLESS_XUI_CRED_SYNC_HOOK_V1 — END"

HOOK_BLOCK = """# GOVLESS_XUI_CRED_SYNC_HOOK_V1 — BEGIN
_govless_xui_sync_bin="${GOVLESS_XUI_SYNC_BIN:-/usr/local/bin/govless-xui-sync}"
_govless_xui_bin() {
    local _bin="${XUI_MAIN_FOLDER:-${xui_folder:-/usr/local/x-ui}}/x-ui"
    [ -x "$_bin" ] || _bin="/usr/local/x-ui/x-ui"
    "$_bin" "$@"
    local _rc=$?
    if [ "$_rc" -eq 0 ] && [ -x "$_govless_xui_sync_bin" ]; then
        case "${1:-}" in
            setting|cert)
                printf '%s\\0' "$@" | "$_govless_xui_sync_bin" --from-xui-null0 >/dev/null 2>&1 || true
                ;;
        esac
    fi
    return "$_rc"
}
_govless_xui_exit_sync() {
    if [ -x "$_govless_xui_sync_bin" ]; then
        "$_govless_xui_sync_bin" --post-menu >/dev/null 2>&1 || true
    fi
}
trap _govless_xui_exit_sync EXIT
if { [ "${EUID:-$(id -u)}" -eq 0 ] || [ "${GOVLESS_XUI_HOOK_TEST:-0}" = "1" ]; } \\
   && { [ "${1:-}" = "setting" ] || [ "${1:-}" = "cert" ]; }; then
    _govless_sub="$1"; shift
    _govless_xui_bin "$_govless_sub" "$@"
    exit $?
fi
# GOVLESS_XUI_CRED_SYNC_HOOK_V1 — END"""

RE_BCRYPT_PREFIX = re.compile(r"^\$2[aby]?\$\d{2}\$")
RE_BCRYPT_FULL = re.compile(r"^\$2[aby]\$[0-9]{2}\$[./A-Za-z0-9]{53}$")

_CRYPT_LOCK = threading.Lock()
_CRYPT_FN = None
_CRYPT_PROBED = False

_BODY_PATTERNS = [
    re.compile(r'"\$\{xui_folder(?::-/usr/local/x-ui)?\}/x-ui"\s+(setting|cert)(?=\s|$)'),
    re.compile(r'\$\{xui_folder(?::-/usr/local/x-ui)?\}/x-ui\s+(setting|cert)(?=\s|$)'),
    re.compile(r'"/usr/local/x-ui/x-ui"\s+(setting|cert)(?=\s|$)'),
    re.compile(r'/usr/local/x-ui/x-ui\s+(setting|cert)(?=\s|$)'),
    re.compile(r'"\$BIN"\s+(setting|cert)(?=\s|$)'),
]


def _get_crypt():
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

    Returns:
      - True if `password` matches `stored` (bcrypt or legacy plaintext),
      - False if `password` does NOT match `stored` (or `password` itself is a hash/empty),
      - None if `stored` is empty/absent or no bcrypt verifier exists on the host.
    """
    if not stored:
        return None
    if not password or RE_BCRYPT_PREFIX.match(password):
        return False
    if not RE_BCRYPT_PREFIX.match(stored):
        return hmac.compare_digest(password.encode("utf-8"), stored.encode("utf-8"))
    if not RE_BCRYPT_FULL.match(stored):
        return False

    pw_b = password.encode("utf-8")
    st_b = stored.encode("ascii")

    crypt_fn = _get_crypt()
    if crypt_fn is not None:
        try:
            with _CRYPT_LOCK:
                raw = crypt_fn(pw_b, st_b)
                out = bytes(raw) if raw else b""
            out_s = out.decode("ascii", "replace")
            if RE_BCRYPT_FULL.match(out_s):
                return hmac.compare_digest(out, st_b)
        except Exception:
            pass

    try:
        import bcrypt as _bc  # type: ignore[import-not-found]
        return bool(_bc.checkpw(pw_b, st_b))
    except Exception:
        pass

    ht = shutil.which("htpasswd") or ("/usr/sbin/htpasswd" if os.path.exists("/usr/sbin/htpasswd") else None)
    if ht:
        # Apache apr-util htpasswd on macOS accepts $2y$ and $2a$ (identical to $2b$ for UTF-8 <=72B).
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
                return True
            if res.returncode in (2, 3, 6):
                return False
        except Exception:
            pass
        finally:
            if tmp_path:
                with contextlib.suppress(OSError):
                    os.unlink(tmp_path)

    return None


def parse_creds_file(path: str) -> dict[str, str]:
    out: dict[str, str] = {}
    if not os.path.isfile(path):
        return out
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            for raw in f:
                line = raw.rstrip("\r\n")
                if not line or line.lstrip().startswith("#") or "=" not in line:
                    continue
                k, _, v = line.partition("=")
                k = k.strip()
                out[k] = v
    except OSError:
        pass
    return out


def read_xui_db_state(db_path: str) -> dict[str, object]:
    """Read live username, password hash, webPort, webBasePath, webCertFile/webKeyFile from x-ui.db."""
    info: dict[str, object] = {
        "exists": False,
        "has_users": False,
        "has_settings": False,
        "is_full_xui_db": False,
        "username": "",
        "password": "",
        "port": "",
        "web_path": "",
        "web_domain": "",
        "cert_present": False,
        "cert_file": "",
        "key_file": "",
    }
    if not os.path.isfile(db_path):
        return info
    try:
        with contextlib.closing(sqlite3.connect(db_path, timeout=5.0)) as con:
            con.execute("PRAGMA busy_timeout = 5000")
            info["exists"] = True
            tables = {
                r[0]
                for r in con.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                ).fetchall()
            }
            if "inbounds" in tables and "users" in tables and "settings" in tables:
                info["is_full_xui_db"] = True
            if "users" in tables:
                info["has_users"] = True
                row = con.execute("SELECT username, password FROM users LIMIT 1").fetchone()
                if row:
                    info["username"] = str(row[0] or "").strip("\r\n")
                    info["password"] = str(row[1] or "").strip("\r\n")
            if "settings" in tables:
                info["has_settings"] = True
                rows = con.execute(
                    "SELECT key, value FROM settings WHERE key IN ('webPort', 'webBasePath', 'webDomain', 'webCertFile', 'webKeyFile')"
                ).fetchall()
                smap = {str(k): ("" if v is None else str(v)) for k, v in rows}
                info["port"] = smap.get("webPort", "").strip()
                info["web_path"] = smap.get("webBasePath", "").strip("\r\n")
                info["web_domain"] = smap.get("webDomain", "").strip()
                if "webCertFile" in smap or "webKeyFile" in smap:
                    info["cert_present"] = True
                    info["cert_file"] = smap.get("webCertFile", "").strip()
                    info["key_file"] = smap.get("webKeyFile", "").strip()
                elif info["is_full_xui_db"]:
                    # Full 3X-UI schema with no webCertFile/webKeyFile row (e.g. post `x-ui setting -reset`): HTTP.
                    info["cert_present"] = True
                    info["cert_file"] = ""
                    info["key_file"] = ""
                if info["is_full_xui_db"]:
                    if not info["port"]:
                        info["port"] = "2053"
                    if not info["web_path"]:
                        info["web_path"] = "/"
    except Exception:
        pass
    return info


def _read_config(cfg_path: str) -> dict[str, object]:
    if not os.path.isfile(cfg_path):
        return {}
    try:
        with open(cfg_path, "r", encoding="utf-8") as f:
            data = json.load(f)
            return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _detect_local_ip() -> str:
    for family, target in ((socket.AF_INET, ("1.1.1.1", 80)), (socket.AF_INET6, ("2606:4700:4700::1111", 80))):
        try:
            with socket.socket(family, socket.SOCK_DGRAM) as s:
                s.connect(target)
                ip = s.getsockname()[0]
                if ip and not ip.startswith("127.") and ip != "::1" and not ip.lower().startswith("fe80:"):
                    return ip
        except OSError:
            continue
    return "127.0.0.1"


def _extract_host_from_url(raw_url: str) -> str:
    if not raw_url:
        return ""
    try:
        sp = urlsplit(raw_url)
        host = sp.hostname or ""
        if not host:
            return ""
        return f"[{host}]" if ":" in host else host
    except Exception:
        return ""


def _parse_xui_cli_args(args: list[str]) -> dict[str, object]:
    """Parse Go flag-style arguments passed to `x-ui setting ...` or `x-ui cert ...`."""
    parsed: dict[str, object] = {
        "subcmd": args[0] if args else "",
        "username": None,
        "password": None,
        "port": None,
        "web_path": None,
        "reset": False,
        "readonly": False,
    }
    if not args:
        return parsed
    sub = args[0]
    rest = args[1:]

    val_flags = {"username", "password", "port", "webBasePath", "listenIP", "webCert", "webCertKey",
                 "tgbottoken", "tgbotchatid", "tgbotRuntime", "tokenName", "tokenScope"}
    ro_flags = {"show", "getCert", "getListen", "getApiToken"}
    mutating_seen = False
    ro_seen = False

    i = 0
    while i < len(rest):
        tok = rest[i]
        if not tok.startswith("-"):
            i += 1
            continue
        stripped = tok.lstrip("-")
        if "=" in stripped:
            fname, _, fval = stripped.partition("=")
            has_inline = True
        else:
            fname, fval, has_inline = stripped, "", False

        if fname in ro_flags:
            ro_seen = True
            if not has_inline and i + 1 < len(rest) and rest[i + 1].lower() in ("true", "false"):
                i += 2
                continue
            i += 1
            continue

        if fname == "reset":
            val_ok = True if not has_inline else (fval.lower() not in ("false", "0", "no"))
            if val_ok:
                parsed["reset"] = True
                mutating_seen = True
            i += 1
            continue

        if fname in ("resetTwoFactor", "enabletgbot"):
            mutating_seen = True
            if not has_inline and i + 1 < len(rest) and rest[i + 1].lower() in ("true", "false"):
                i += 2
                continue
            i += 1
            continue

        if fname in val_flags:
            mutating_seen = True
            if not has_inline:
                if i + 1 < len(rest):
                    fval = rest[i + 1]
                    i += 2
                else:
                    i += 1
                    continue
            else:
                i += 1
            if fname == "username":
                parsed["username"] = fval
            elif fname == "password":
                parsed["password"] = fval
            elif fname == "port":
                parsed["port"] = fval
            elif fname == "webBasePath":
                parsed["web_path"] = fval
            continue

        i += 1

    if sub == "setting" and ro_seen and not mutating_seen:
        parsed["readonly"] = True
    return parsed


def _panel_domain_cert_san(cert_file: str, key_file: str) -> str | None:
    """Return the first valid non-local, non-wildcard, non-IP DNS SAN of a CA-signed panel cert.

    Mirrors lib/xui.sh:_govless_panel_domain_cert_valid() and phase-a/govlessctl/methods.py
    so Lite hosts with a custom CA domain panel certificate keep their DNS SAN host when
    settings.webDomain is empty, while ignoring IP certs (/root/cert/ip/*), self-signed
    panel certs, and wildcard SANs (R6-XE-03 / R6-XE-04).
    """
    if not cert_file or not key_file or cert_file.startswith("/root/cert/ip/"):
        return None
    try:
        if not (os.path.isfile(cert_file) and os.path.getsize(cert_file) > 0):
            return None
        if not (os.path.isfile(key_file) and os.path.getsize(key_file) > 0):
            return None
    except OSError:
        return None
    openssl = shutil.which("openssl")
    if not openssl:
        return None
    try:
        chk = subprocess.run(
            [openssl, "x509", "-in", cert_file, "-noout", "-checkend", "172800"],
            capture_output=True,
            text=True,
            timeout=5,
        )
        if chk.returncode != 0:
            return None
        info = subprocess.run(
            [
                openssl,
                "x509",
                "-in",
                cert_file,
                "-noout",
                "-subject",
                "-issuer",
                "-ext",
                "subjectAltName",
                "-nameopt",
                "RFC2253",
            ],
            capture_output=True,
            text=True,
            timeout=5,
        )
        if info.returncode != 0:
            return None
    except (OSError, subprocess.SubprocessError):
        return None
    subj_norm = ""
    iss_norm = ""
    for line in info.stdout.splitlines():
        if line.startswith("subject="):
            subj_norm = "".join(line[len("subject="):].split())
        elif line.startswith("issuer="):
            iss_norm = "".join(line[len("issuer="):].split())
    if not iss_norm or "CN=goVLESS-panel" in subj_norm or subj_norm == iss_norm:
        return None
    for dns_name in re.findall(r"DNS:([^,\s]+)", info.stdout):
        if "*" in dns_name:
            continue
        low = dns_name.lower()
        if low == "localhost" or low.endswith(".local"):
            continue
        try:
            ipaddress.ip_address(dns_name.strip("[]"))
            continue
        except ValueError:
            pass
        return dns_name
    return None


def sync_credentials_file(
    *,
    cli_args: list[str] | None = None,
    db_path: str | None = None,
    creds_path: str | None = None,
    cfg_path: str | None = None,
) -> int:
    actual_db = db_path or os.environ.get("XUI_DB") or DEFAULT_XUI_DB
    actual_creds = creds_path or os.environ.get("CREDENTIALS_FILE") or DEFAULT_CREDS_FILE
    actual_cfg = cfg_path or os.environ.get("GOVLESS_CONFIG") or DEFAULT_GOVLESS_CONFIG

    parsed = _parse_xui_cli_args(cli_args or [])
    existing = parse_creds_file(actual_creds)
    creds_exists = os.path.isfile(actual_creds)
    cfg_exists = os.path.isfile(actual_cfg)

    arg_user = parsed["username"] if isinstance(parsed["username"], str) else None
    arg_pass = parsed["password"] if isinstance(parsed["password"], str) else None
    arg_port = parsed["port"] if isinstance(parsed["port"], str) else None
    arg_wpath = parsed["web_path"] if isinstance(parsed["web_path"], str) else None
    was_reset = bool(parsed["reset"])
    is_readonly = bool(parsed["readonly"])

    # Do not materialize a spurious credentials file on boxes without goVLESS unless
    # credentials were explicitly set via CLI/menu or config/creds already exist.
    if not creds_exists and not cfg_exists and arg_pass is None and arg_user is None:
        return 0
    if is_readonly and not creds_exists:
        return 0

    db = read_xui_db_state(actual_db)
    db_user = str(db["username"] or "")
    db_pass = str(db["password"] or "")
    db_port = str(db["port"] or "")
    db_path_val = str(db["web_path"] or "")
    cert_present = bool(db["cert_present"])
    cert_file = str(db["cert_file"] or "")
    key_file = str(db["key_file"] or "")

    # 1. Resolve USERNAME
    username = db_user or (arg_user or "") or existing.get("USERNAME", "") or "admin"

    # 2. Resolve PASSWORD (never write a bcrypt hash; verify against x-ui.db)
    existing_pass = existing.get("PASSWORD", "")
    if existing_pass and RE_BCRYPT_PREFIX.match(existing_pass):
        existing_pass = ""

    password = existing_pass
    if arg_pass is not None and not RE_BCRYPT_PREFIX.match(arg_pass):
        chk = verify_xui_password(arg_pass, db_pass) if db_pass else None
        if chk is True or chk is None:
            password = arg_pass
        elif existing_pass and verify_xui_password(existing_pass, db_pass) is True:
            password = existing_pass
    elif db_pass and not RE_BCRYPT_PREFIX.match(db_pass):
        # Legacy plaintext password in x-ui.db
        password = db_pass
    elif db_pass:
        if existing_pass:
            chk_old = verify_xui_password(existing_pass, db_pass)
            if chk_old is False and verify_xui_password("admin", db_pass) is True:
                password = "admin"
        elif verify_xui_password("admin", db_pass) is True:
            password = "admin"

    # 3. Resolve PORT
    if db_port.isdigit() and 1 <= int(db_port) <= 65535:
        port = db_port
    elif was_reset and parsed["subcmd"] == "setting":
        port = "2053"
    elif not db["exists"] and arg_port and arg_port.isdigit() and 1 <= int(arg_port) <= 65535:
        port = arg_port
    else:
        port = existing.get("PORT", "") or "2053"

    # 4. Resolve WEB_PATH
    if db_path_val:
        web_path = db_path_val if db_path_val.startswith("/") else "/" + db_path_val
    elif was_reset and parsed["subcmd"] == "setting":
        web_path = "/"
    elif not db["exists"] and arg_wpath:
        web_path = arg_wpath if arg_wpath.startswith("/") else "/" + arg_wpath
    else:
        web_path = existing.get("WEB_PATH", "") or "/"
    if not web_path.startswith("/"):
        web_path = "/" + web_path

    # 5. Resolve MODE, HOST, and URL scheme
    cfg = _read_config(actual_cfg)
    cfg_mode = str(cfg.get("mode") or "").strip()
    mode = cfg_mode if cfg_mode in ("pro", "lite") else (existing.get("MODE", "") or "lite")

    web_domain = str(db.get("web_domain") or "").strip()
    host = ""
    if web_domain:
        host = web_domain
    elif mode == "pro":
        dom = str(cfg.get("domain") or "").strip()
        if dom and dom != "null":
            host = dom
    elif mode == "lite" and cert_file and key_file:
        cdom = _panel_domain_cert_san(cert_file, key_file)
        if cdom:
            host = cdom
    if not host:
        sip = str(cfg.get("server_ip") or "").strip()
        if sip and sip != "null":
            host = sip
    old_url = existing.get("URL", "")
    if not host and old_url:
        host = _extract_host_from_url(old_url)
    if not host:
        host = _detect_local_ip()
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"

    if cert_present:
        scheme = (
            "https"
            if (cert_file and key_file and os.path.isfile(cert_file) and os.path.isfile(key_file))
            else "http"
        )
    elif was_reset:
        scheme = "http"
    elif old_url.startswith("http://"):
        scheme = "http"
    else:
        scheme = "https"

    wp_norm = web_path.rstrip("/") + "/"
    url = f"{scheme}://{host}:{port}{wp_norm}"

    if (
        is_readonly
        and creds_exists
        and existing.get("USERNAME") == username
        and existing.get("PASSWORD", "") == password
        and existing.get("PORT") == port
        and existing.get("WEB_PATH") == web_path
        and existing.get("URL") == url
        and existing.get("MODE") == mode
    ):
        return 0

    parent = os.path.dirname(os.path.abspath(actual_creds))
    os.makedirs(parent, exist_ok=True)
    ts = datetime.datetime.now(datetime.timezone.utc).astimezone().isoformat(timespec="seconds")
    content = (
        f"# goVLESS credentials — {ts}\n"
        f"USERNAME={username}\n"
        f"PASSWORD={password}\n"
        f"PORT={port}\n"
        f"WEB_PATH={web_path}\n"
        f"URL={url}\n"
        f"MODE={mode}\n"
    )
    tmp_path = f"{actual_creds}.tmp.{os.getpid()}"
    try:
        flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0)
        fd = os.open(tmp_path, flags, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(content)
        os.chmod(tmp_path, 0o600)
        os.replace(tmp_path, actual_creds)
    except Exception:
        with contextlib.suppress(OSError):
            os.unlink(tmp_path)
        return 1
    return 0


def _transform_hook_text(content: str) -> str:
    """Idempotently inject HOOK_BLOCK and rewrite setting/cert binary calls."""
    # Strip any prior hook block cleanly before re-applying.
    text = _strip_hook_only(content)
    lines = text.splitlines(keepends=True)
    if not lines:
        return content

    body = "".join(lines[1:]) if lines[0].startswith("#!") else text
    for pat in _BODY_PATTERNS:
        body = pat.sub(r"_govless_xui_bin \1", body)

    if lines[0].startswith("#!"):
        shebang = lines[0] if lines[0].endswith("\n") else lines[0] + "\n"
        return shebang + HOOK_BLOCK + "\n" + body
    return HOOK_BLOCK + "\n" + body


def _strip_hook_only(content: str) -> str:
    if HOOK_BEGIN not in content:
        return content
    pattern = re.compile(
        re.escape(HOOK_BEGIN) + r".*?" + re.escape(HOOK_END) + r"\n?",
        re.DOTALL,
    )
    return pattern.sub("", content)


def _unhook_text(content: str) -> str:
    if HOOK_BEGIN not in content and "_govless_xui_bin " not in content:
        return content
    text = _strip_hook_only(content)
    text = re.sub(r"\b_govless_xui_bin\s+(setting|cert)(?=\s|$)", r'"${xui_folder:-/usr/local/x-ui}/x-ui" \1', text)
    return text


def _atomic_rewrite_script(path: str, new_content: str) -> bool:
    try:
        st = os.stat(path)
        mode = stat.S_IMODE(st.st_mode) or 0o755
    except OSError:
        return False
    parent = os.path.dirname(os.path.abspath(path))
    tmp_path = os.path.join(parent, f".{os.path.basename(path)}.govless-hook.{os.getpid()}")
    try:
        fd = os.open(tmp_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(new_content)
        os.chmod(tmp_path, mode)
        os.replace(tmp_path, path)
        return True
    except OSError:
        with contextlib.suppress(OSError):
            os.unlink(tmp_path)
        return False


def _default_hook_targets() -> list[str]:
    menu_script = os.environ.get("GOVLESS_XUI_MENU_SCRIPT") or DEFAULT_XUI_MENU
    xui_dir = os.environ.get("XUI_DIR") or os.environ.get("XUI_MAIN_FOLDER") or DEFAULT_XUI_DIR
    targets = [menu_script]
    alt = os.path.join(xui_dir, "x-ui.sh")
    if alt not in targets:
        targets.append(alt)
    return targets


def ensure_hook(paths: list[str] | None = None) -> int:
    targets = paths if paths else _default_hook_targets()
    for path in targets:
        if not path or os.path.islink(path) or not os.path.isfile(path):
            continue
        try:
            with open(path, "r", encoding="utf-8", errors="surrogateescape") as f:
                orig = f.read()
        except OSError:
            continue
        # Only hook shell scripts, never an ELF binary!
        if orig.startswith("\x7fELF") or not orig.startswith("#!"):
            continue
        first_line = orig.splitlines()[0] if orig else ""
        if "sh" not in first_line:
            continue
        updated = _transform_hook_text(orig)
        if updated != orig:
            _atomic_rewrite_script(path, updated)
    return 0


def unhook(paths: list[str] | None = None) -> int:
    targets = paths if paths else _default_hook_targets()
    for path in targets:
        if not path or os.path.islink(path) or not os.path.isfile(path):
            continue
        try:
            with open(path, "r", encoding="utf-8", errors="surrogateescape") as f:
                orig = f.read()
        except OSError:
            continue
        if orig.startswith("\x7fELF"):
            continue
        updated = _unhook_text(orig)
        if updated != orig:
            _atomic_rewrite_script(path, updated)
    return 0


def cmd_verify_db(db_path: str) -> int:
    """Verify stdin candidate password against `db_path` and emit NUL-delimited fields:
    valid ('true'|'false'|'unknown'), db_user, db_port, db_path, cert_state ('https'|'http'|'keep'), legacy_plain_pass.
    """
    raw_pw = sys.stdin.read(4096)
    if raw_pw.endswith("\n"):
        raw_pw = raw_pw[:-1]
    if raw_pw.endswith("\r"):
        raw_pw = raw_pw[:-1]

    db = read_xui_db_state(db_path)
    db_user = str(db["username"] or "")
    db_pass = str(db["password"] or "")
    db_port = str(db["port"] or "")
    db_wpath = str(db["web_path"] or "")
    if db["cert_present"]:
        cf = str(db["cert_file"] or "")
        kf = str(db["key_file"] or "")
        cert_state = "https" if (cf and kf and os.path.isfile(cf) and os.path.isfile(kf)) else "http"
    else:
        cert_state = "keep"

    legacy_plain = ""
    if not db["exists"] or not db["has_users"] or not db_pass:
        valid = "unknown"
    elif not RE_BCRYPT_PREFIX.match(db_pass):
        legacy_plain = db_pass
        valid = "true"
    else:
        chk = verify_xui_password(raw_pw, db_pass)
        if chk is True:
            valid = "true"
        elif chk is False:
            valid = "false"
        else:
            valid = "unknown"

    fields = [valid, db_user, db_port, db_wpath, cert_state, legacy_plain]
    sys.stdout.buffer.write(b"\x00".join(x.encode("utf-8", "replace") for x in fields) + b"\x00")
    return 0


def _reconcile_ufw_ports(db_path: str, cfg_path: str) -> None:
    """If ufw is already active, ensure goVLESS's live public ports are allowed (B-3 / XUI-1).
    NEVER enables ufw if it is inactive or absent."""
    ufw_bin = shutil.which("ufw")
    if not ufw_bin:
        return
    try:
        st = subprocess.run([ufw_bin, "status"], capture_output=True, text=True, timeout=5)
    except Exception:
        return
    if st.returncode != 0:
        return
    status_out = st.stdout or ""
    if not re.search(r"(?m)^Status:\s+active\b", status_out):
        return

    cfg = _read_config(cfg_path)
    ports: list[int] = []
    vless_ports: list[int] = []

    if os.path.isfile(db_path):
        try:
            with contextlib.closing(sqlite3.connect(db_path, timeout=5.0)) as con:
                con.execute("PRAGMA busy_timeout = 5000")
                tables = {
                    r[0]
                    for r in con.execute(
                        "SELECT name FROM sqlite_master WHERE type='table'"
                    ).fetchall()
                }
                if "inbounds" in tables:
                    cols = {r[1] for r in con.execute("PRAGMA table_info(inbounds)").fetchall()}
                    listen_expr = "COALESCE(listen,'')" if "listen" in cols else "''"
                    where_parts = ["1=1"]
                    if "enable" in cols:
                        where_parts.append("enable=1")
                    if "protocol" in cols:
                        where_parts.append("lower(COALESCE(protocol,'vless'))='vless'")
                    for vp, vl in con.execute(
                        f"SELECT DISTINCT port, {listen_expr} FROM inbounds WHERE {' AND '.join(where_parts)}"
                    ).fetchall():
                        vl_s = ("" if vl is None else str(vl)).strip().lower()
                        if vl_s in ("127.0.0.1", "::1", "[::1]", "localhost"):
                            continue
                        try:
                            vp_i = int(vp)
                        except (TypeError, ValueError):
                            continue
                        if 1 <= vp_i <= 65535 and vp_i not in vless_ports:
                            vless_ports.append(vp_i)
                ports.extend(vless_ports if vless_ports else [443])
                if str(cfg.get("mode") or "").strip().lower() == "pro" and 80 not in ports:
                    ports.append(80)
                if "settings" in tables:
                    rows = con.execute(
                        "SELECT key, value FROM settings WHERE key IN "
                        "('webPort','webListen','subEnable','subPort','subListen')"
                    ).fetchall()
                    smap = {str(k): ("" if v is None else str(v).strip()) for k, v in rows}
                    is_full = "inbounds" in tables and "users" in tables
                    web_listen = smap.get("webListen", "").lower()
                    web_port = smap.get("webPort", "") or ("2053" if is_full else "")
                    if web_listen not in ("127.0.0.1", "::1", "[::1]", "localhost") and web_port.isdigit():
                        wp = int(web_port)
                        if 1 <= wp <= 65535 and wp not in ports:
                            ports.append(wp)
                    sub_en = smap.get("subEnable", "true").lower()
                    sub_listen = smap.get("subListen", "").lower()
                    sub_port = smap.get("subPort", "")
                    if (
                        sub_en not in ("false", "0", "no", "off")
                        and sub_listen not in ("127.0.0.1", "::1", "[::1]", "localhost")
                        and sub_port.isdigit()
                    ):
                        sp = int(sub_port)
                        if 1 <= sp <= 65535 and sp not in ports:
                            ports.append(sp)
        except Exception:
            pass
    if not ports:
        ports = [443]
        if str(cfg.get("mode") or "").strip().lower() == "pro":
            ports.append(80)

    for p in ports:
        if re.search(rf"(?m)^{p}/tcp\s+ALLOW\b", status_out):
            continue
        with contextlib.suppress(Exception):
            subprocess.run([ufw_bin, "allow", f"{p}/tcp"], capture_output=True, timeout=5)


def cmd_post_menu() -> int:
    xui_dir = os.environ.get("XUI_DIR") or os.environ.get("XUI_MAIN_FOLDER") or DEFAULT_XUI_DIR
    xui_bin = os.path.join(xui_dir, "x-ui")
    menu_script = os.environ.get("GOVLESS_XUI_MENU_SCRIPT") or DEFAULT_XUI_MENU
    # If 3X-UI was just uninstalled via `x-ui -> 6`, do not recreate or touch anything.
    if not os.path.exists(xui_bin) or not os.path.isfile(menu_script):
        return 0
    ensure_hook()
    actual_creds = os.environ.get("CREDENTIALS_FILE") or DEFAULT_CREDS_FILE
    actual_db = os.environ.get("XUI_DB") or DEFAULT_XUI_DB
    actual_cfg = os.environ.get("GOVLESS_CONFIG") or DEFAULT_GOVLESS_CONFIG
    if os.path.isfile(actual_creds):
        sync_credentials_file(cli_args=["setting", "-show"])
    _reconcile_ufw_ports(actual_db, actual_cfg)
    return 0


def main(argv: list[str]) -> int:
    cmd = argv[1] if len(argv) > 1 else "--sync"
    if cmd == "--ensure-hook":
        return ensure_hook(argv[2:] or None)
    if cmd == "--unhook":
        return unhook(argv[2:] or None)
    if cmd == "--from-xui-null0":
        raw = sys.stdin.buffer.read(65536)
        parts = [p.decode("utf-8", "replace") for p in raw.split(b"\x00")]
        if parts and parts[-1] == "":
            parts.pop()
        return sync_credentials_file(cli_args=parts)
    if cmd == "--post-menu":
        return cmd_post_menu()
    if cmd == "--sync":
        return sync_credentials_file(cli_args=argv[2:] or None)
    if cmd == "--verify-db":
        target_db = argv[2] if len(argv) > 2 else (os.environ.get("XUI_DB") or DEFAULT_XUI_DB)
        return cmd_verify_db(target_db)
    return 64


if __name__ == "__main__":
    sys.exit(main(sys.argv))
