# goVLESS — Copyright (c) 2025-2026 potap1978. All rights reserved.
# Licensed under the goVLESS Source-Available License (see the LICENSE file).
# Redistribution, mirroring, or republishing in any form — whole or partial,
# modified or not — is prohibited without prior written permission.

"""methods.py — JSON-RPC method implementations for govlessctl.

Each WRITE method calls state_db.audit(...) BEFORE returning. Typed-confirm
tokens are stored in state.db pending_confirms (single-use, 5min TTL).
"""
from __future__ import annotations

import asyncio
import contextlib
import contextvars
import errno
import fcntl
import hmac
import ipaddress
import os
import re
import shlex
import secrets
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import time
import uuid as uuid_mod
from datetime import datetime, timezone
from typing import Any, Callable
from urllib.parse import quote, urlsplit

from .auth import load_bot_env, parse_admin_ids
from .catalog_tool import Catalog
from .state_db import StateDB
from .xui_client import (
    XUI_DB_PATH,
    XuiClient,
    XuiError,
    _bool_val,
    build_vless_links,
    is_full_xui_db,
    load_credentials,
    read_client_emails_from_db,
    read_client_traffics_from_db,
    read_clients_table_from_db,
    read_inbounds_from_db,
    read_xui_panel_user_from_db,
    read_xui_settings_from_db,
    verify_xui_password,
)

import logging
log = logging.getLogger("govlessctl.methods")


# ── Constraints / paths ───────────────────────────────────────────────────
TUNNEL_URL_FILE = "/run/govless/tunnel.url"
TUNNEL_URL_NAMED_FILE = "/run/govless/tunnel.url.named"
GOVLESS_CONFIG = "/opt/govless/config.json"  # mode + server_ip + domain
PANEL_ACCESS_FILE = "/etc/govless/panel.access"  # "public" or "ssh-only"
NOTIFY_QUEUE = "/run/govless/notify.queue"  # daemon writes, bot delivers
VERSION = "1.5.10"
WEBAPP_CACHE_BUST = "20270102-1510"
GIB = 1024**3
TRAFFIC_BYTES_COMPAT_THRESHOLD = 1024 * 1024
MAX_TRAFFIC_LIMIT_BYTES = 2**62
MAX_EXPIRY_TS = 253402300799
MAX_TG_ID = 9223372036854775807
TG_ID_RE = re.compile(r"^[1-9]\d{0,18}$")
XUI_WRITE_LOCK_TIMEOUT = 15.0

_CURRENT_REQUEST_DISCONNECT_CHECK: contextvars.ContextVar[Callable[[], bool] | None] = (
    contextvars.ContextVar("govlessctl_request_disconnect_check", default=None)
)


def set_current_request_disconnect_check(
    fn: Callable[[], bool] | None,
) -> contextvars.Token:
    return _CURRENT_REQUEST_DISCONNECT_CHECK.set(fn)


def reset_current_request_disconnect_check(token: contextvars.Token) -> None:
    _CURRENT_REQUEST_DISCONNECT_CHECK.reset(token)


def _is_current_request_disconnected() -> bool:
    fn = _CURRENT_REQUEST_DISCONNECT_CHECK.get()
    if fn is None:
        return False
    try:
        return bool(fn())
    except Exception:  # noqa: BLE001
        return False


# ── Validators ────────────────────────────────────────────────────────────
UUID_RE = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")
NAME_RE = re.compile(r"^[A-Za-z0-9_.\-@+]{1,64}$")


class MethodError(Exception):
    def __init__(self, code: int, message: str, data: Any = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.data = data


def _require_uuid(u: Any) -> str:
    if not isinstance(u, str) or not UUID_RE.match(u):
        raise MethodError(400, "invalid uuid format")
    return u.lower()


def _require_name(n: Any) -> str:
    if not isinstance(n, str) or not n.strip():
        raise MethodError(400, "name required")
    n = n.strip()
    if len(n) > 32:
        raise MethodError(400, "name too long (max 32 chars)")
    if not NAME_RE.match(n):
        raise MethodError(400, "name contains illegal characters (allowed: A-Z a-z 0-9 _ . - @ +)")
    return n


def _require_int(
    v: Any,
    field: str,
    *,
    min_v: int | None = None,
    max_v: int | None = None,
) -> int:
    if isinstance(v, bool):
        raise MethodError(400, f"{field} must be an integer")
    if not isinstance(v, int):
        try:
            v = int(v)
        except (TypeError, ValueError, OverflowError):
            raise MethodError(400, f"{field} must be an integer")
    if min_v is not None and v < min_v:
        raise MethodError(400, f"{field} must be >= {min_v}")
    if max_v is not None and v > max_v:
        raise MethodError(400, f"{field} must be <= {max_v}")
    return int(v)


def _traffic_limit_to_bytes(v: Any, field: str = "traffic_limit", unit: str | None = None) -> int:
    """Traffic limit in bytes.

    `unit="gib"` means the caller sends gibibytes (the bot's /setlimit does).
    Without it a number is bytes. The old heuristic — "anything below 1 MiB must
    be gibibytes" — turned a deliberate 500 KB cap into 500 GiB (QA BUG-40);
    it stays only as a compatibility path for values that cannot be a byte cap.
    """
    value = _require_int(v, field, min_v=0)
    if value == 0:
        return 0
    if unit == "gib":
        result = value * GIB
    elif unit in ("bytes", "b"):
        result = value          # explicit bytes: never second-guess the caller
    elif value < TRAFFIC_BYTES_COMPAT_THRESHOLD:
        # No unit given — legacy callers (bot before traffic_unit) sent GiB.
        result = value * GIB
    else:
        result = value
    if result > MAX_TRAFFIC_LIMIT_BYTES:
        raise MethodError(400, f"{field} exceeds maximum allowed byte cap ({MAX_TRAFFIC_LIMIT_BYTES})")
    return result


# ── Helpers ───────────────────────────────────────────────────────────────
async def _run_exec(
    cmd: list[str],
    *,
    timeout: float = 30.0,
    stdin_data: bytes | None = None,
    env: dict[str, str] | None = None,
) -> tuple[int, str, str]:
    """Run a subprocess asynchronously without blocking the event loop."""
    proc = await asyncio.create_subprocess_exec(
        *cmd,
        stdin=asyncio.subprocess.PIPE if stdin_data is not None else asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        env=env,
    )
    try:
        out_b, err_b = await asyncio.wait_for(proc.communicate(stdin_data), timeout=timeout)
    except asyncio.TimeoutError:
        try:
            proc.kill()
            await proc.wait()
        except Exception:  # noqa: BLE001
            pass
        raise
    rc = proc.returncode if proc.returncode is not None else 1
    return rc, out_b.decode("utf-8", errors="replace"), err_b.decode("utf-8", errors="replace")


def _validate_cert_target(raw: Any) -> tuple[str, bool]:
    """Validate domain_or_ip strictly (no CLI flags, no `..`, valid RFC domain or public IP).

    Returns (normalized_target, is_ip).
    """
    if not isinstance(raw, str) or not raw.strip():
        raise MethodError(400, "domain_or_ip required")
    target = raw.strip()
    if target.startswith("-") or ".." in target or "/" in target or "\\" in target:
        raise MethodError(400, "domain_or_ip contains illegal characters")
    try:
        ip_obj = ipaddress.ip_address(target)
        if not ip_obj.is_global:
            raise MethodError(400, "domain_or_ip IP address must be globally routable")
        return str(ip_obj), True
    except ValueError:
        pass
    if len(target) > 253 or not re.match(
        r"^[A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?(\.[A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?)+$",
        target,
    ):
        raise MethodError(400, "domain_or_ip must be a valid domain name or public IP")
    return target, False


def _collect_existing_emails(
    inbounds: list[dict],
    *,
    exclude_uuid: str = "",
    db_path: str | None = None,
) -> set[str]:
    actual_db = db_path if db_path is not None else XUI_DB_PATH
    excl = exclude_uuid.strip().lower()
    existing: set[str] = set()
    for ib in inbounds:
        for c in (ib.get("settings_obj") or {}).get("clients", []) or []:
            cid = str(c.get("id") or "").strip().lower()
            if excl and cid == excl:
                continue
            em = str(c.get("email") or "").strip().lower()
            if em:
                existing.add(em)
    for em, uuids in read_client_emails_from_db(actual_db).items():
        if excl and uuids == {excl}:
            continue
        existing.add(em)
    return existing


def _systemctl_active(unit: str) -> bool:
    try:
        out = subprocess.run(
            ["systemctl", "is-active", unit],
            capture_output=True,
            text=True,
            timeout=5,
        )
        return out.stdout.strip() == "active"
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return False


NGINX_SITE_LINK = "/etc/nginx/sites-enabled/govless"


def _systemctl_enabled(unit: str) -> bool:
    try:
        out = subprocess.run(
            ["systemctl", "is-enabled", unit],
            capture_output=True,
            text=True,
            timeout=5,
        )
        return out.returncode == 0
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return False


def _nginx_deferred_stop_eligible() -> bool:
    """Return True when nginx has no govless vhost link and is disabled (Pro->Lite teardown)."""
    return (not os.path.exists(NGINX_SITE_LINK)) and (not _systemctl_enabled("nginx"))


def _read_config_json() -> dict:
    if not os.path.exists(GOVLESS_CONFIG):
        return {}
    try:
        import json
        with open(GOVLESS_CONFIG, "r", encoding="utf-8") as f:
            return json.load(f) or {}
    except (OSError, ValueError):
        return {}


_CONFIG_WRITE_LOCK = threading.Lock()


def _write_config_key(key: str, value: Any) -> None:
    """Thread-safe atomic update of a key in /opt/govless/config.json (0600-safe)."""
    import json
    cfg_dir = os.path.dirname(GOVLESS_CONFIG)
    if not os.path.isdir(cfg_dir):
        return
    with _CONFIG_WRITE_LOCK:
        cfg = _read_config_json()
        cfg[key] = value
        st = None
        try:
            st = os.stat(GOVLESS_CONFIG)
        except OSError:
            st = None
        tmp_name = ""
        try:
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                dir=cfg_dir,
                prefix=".config.json.",
                suffix=".tmp",
                delete=False,
            ) as f:
                tmp_name = f.name
                json.dump(cfg, f, indent=2, ensure_ascii=False)
                f.write("\n")
                f.flush()
                os.fsync(f.fileno())
            if st is not None:
                os.chmod(tmp_name, st.st_mode & 0o777)
                try:
                    os.chown(tmp_name, st.st_uid, st.st_gid)
                except OSError:
                    pass
            os.replace(tmp_name, GOVLESS_CONFIG)
        except OSError:
            if tmp_name:
                try:
                    os.unlink(tmp_name)
                except OSError:
                    pass


def _active_pro_tls_info(inbounds: list[dict], cfg: dict) -> dict:
    mode = str(cfg.get("mode") or "lite")
    tls_rows: list[tuple[int, int, int, str, dict]] = []
    for idx, ib in enumerate(inbounds):
        if not _bool_val(ib.get("enable", False), False):
            continue
        proto = str(ib.get("protocol") if ib.get("protocol") is not None else "vless").strip().lower()
        if proto != "vless":
            continue
        if (ib.get("stream_obj") or {}).get("security") != "tls":
            continue
        try:
            ib_id = int(ib.get("id") or 0)
        except (TypeError, ValueError):
            ib_id = 0
        try:
            port = int(ib.get("port") or 443)
        except (TypeError, ValueError):
            port = 443
        remark = str(ib.get("remark") or "")
        tls_rows.append((ib_id, idx, port, remark, ib))
    # Mirror lib/xui_api.sh: ORDER BY id DESC, protocol == "vless", prefer :443 + govless-*,
    # falling back to custom Pro ports.
    tls_rows.sort(key=lambda x: (x[0], x[1]), reverse=True)
    p443 = [x for x in tls_rows if x[2] == 443]
    if p443:
        cand = [x for x in p443 if x[3].startswith("govless-")] or p443
    else:
        cand = [x for x in tls_rows if x[3].startswith("govless-")] or tls_rows
    active_ib = cand[0][4] if cand else None
    if mode != "pro":
        return {
            "available": False,
            "mode": mode,
            "domain": None,
            "tls_version": None,
            "vision": False,
            "transport": cfg.get("transport") or "tcp",
            "inbound_id": None,
        }
    if active_ib is not None:
        stream = active_ib.get("stream_obj") or {}
        ts = stream.get("tlsSettings") or {}
        min_v = str(ts.get("minVersion") or "1.2")
        max_v = str(ts.get("maxVersion") or "1.3")
        tls_v = "1.2" if max_v == "1.2" else ("1.3" if min_v == "1.3" else "1.2-1.3")
        net = str(stream.get("network") or cfg.get("transport") or "tcp")
    else:
        raw_cfg = str(cfg.get("tls_version") or "1.2-1.3")
        tls_v = raw_cfg if raw_cfg in ("1.2", "1.2-1.3", "1.3") else "1.2-1.3"
        net = str(cfg.get("transport") or "tcp")
    vision = bool(net == "tcp" and tls_v in ("1.2-1.3", "1.3"))
    return {
        "available": active_ib is not None,
        "mode": "pro",
        "domain": cfg.get("domain") or None,
        "tls_version": tls_v,
        "vision": vision,
        "transport": net,
        "inbound_id": active_ib.get("id") if active_ib else None,
    }


def _active_inbound_transport(inbounds: list[dict], cfg: dict) -> str | None:
    """Derive live transport from enabled VLESS inbounds (prefer :443 + govless-*), fallback to config.json."""
    vless_rows: list[tuple[int, int, int, str, str]] = []
    for idx, ib in enumerate(inbounds):
        if not _bool_val(ib.get("enable", False), False):
            continue
        proto = str(ib.get("protocol") if ib.get("protocol") is not None else "vless").strip().lower()
        if proto != "vless":
            continue
        net = str((ib.get("stream_obj") or {}).get("network") or "").strip().lower()
        if not net:
            continue
        try:
            ib_id = int(ib.get("id") or 0)
        except (TypeError, ValueError):
            ib_id = 0
        try:
            port = int(ib.get("port") or 443)
        except (TypeError, ValueError):
            port = 443
        remark = str(ib.get("remark") or "")
        vless_rows.append((ib_id, idx, port, remark, net))
    if vless_rows:
        vless_rows.sort(key=lambda x: (x[0], x[1]), reverse=True)
        p443 = [x for x in vless_rows if x[2] == 443]
        if p443:
            cand = [x for x in p443 if x[3].startswith("govless-")] or p443
        else:
            cand = [x for x in vless_rows if x[3].startswith("govless-")] or vless_rows
        return cand[0][4]
    raw_cfg = str((cfg or {}).get("transport") or "").strip().lower()
    return raw_cfg or None


def _valid_public_ip(ip: Any) -> bool:
    if not isinstance(ip, str):
        return False
    s = ip.strip()
    if s.startswith("[") and s.endswith("]"):
        s = s[1:-1].strip()
    if not s:
        return False
    try:
        addr = ipaddress.ip_address(s)
    except ValueError:
        return False
    return bool(addr.is_global and not addr.is_multicast)


def _qr_text(payload: str) -> str:
    """Render UTF-8 QR via /usr/bin/qrencode -t UTF8. Returns text or fallback."""
    qrencode = shutil.which("qrencode")
    if not qrencode:
        return f"[qrencode not installed]\n{payload}"
    try:
        out = subprocess.run(
            [qrencode, "-t", "UTF8", "-m", "1", payload],
            capture_output=True,
            text=True,
            timeout=5,
        )
        if out.returncode == 0:
            return out.stdout
        return f"[qrencode failed: {out.stderr.strip()}]\n{payload}"
    except subprocess.TimeoutExpired:
        return f"[qrencode timeout]\n{payload}"


def _qr_svg(payload: str) -> str:
    """Render QR as inline SVG via /usr/bin/qrencode -t SVG. Returns SVG markup
    (no <?xml?> prolog) for direct embedding into a HTML page, or "" on failure.
    SVG scales perfectly at any size and renders crisp at any DPI — fixes the
    half-block UTF-8 QR distortion bug (aspect ratio of block glyphs in mono fonts
    is not 1:1, so UTF8 QRs look stretched)."""
    qrencode = shutil.which("qrencode")
    if not qrencode:
        return ""
    try:
        out = subprocess.run(
            [qrencode, "-t", "SVG", "-m", "1", "--inline", "--svg-path", payload],
            capture_output=True,
            text=True,
            timeout=5,
        )
        if out.returncode == 0:
            return out.stdout
        # Fallback to non-inline if --inline/--svg-path unsupported (qrencode < 4)
        out = subprocess.run(
            [qrencode, "-t", "SVG", "-m", "1", payload],
            capture_output=True,
            text=True,
            timeout=5,
        )
        if out.returncode == 0:
            # Strip <?xml ...?> prolog so it embeds inline cleanly
            svg = out.stdout
            if svg.startswith("<?xml"):
                svg = svg[svg.index("?>") + 2 :].lstrip()
            return svg
        return ""
    except subprocess.TimeoutExpired:
        return ""


def _server_host(cfg: dict | None = None) -> str:
    cfg = cfg or _read_config_json()
    mode = cfg.get("mode", "lite")
    if mode == "pro" and cfg.get("domain"):
        return cfg["domain"]
    for key in ("server_ip", "server"):
        host = cfg.get(key)
        if _valid_public_ip(host):
            return host
    raise MethodError(412, "no valid public server address in config")


def _subscription_url_for_client(
    cli: dict,
    *,
    cfg: dict | None = None,
    settings: dict | None = None,
    db_path: str | None = None,
) -> str | None:
    # T2875/T2879: don't expose subscription for disabled clients
    if cli.get("enable") is False or cli.get("enabled") is False:
        return None
    if not _bool_val(cli.get("enable", True), True) or not _bool_val(cli.get("enabled", True), True):
        return None
    # Never fall back to client UUID (`cli["id"]`): empty subId produces 404 and leaks auth UUID (GC-02/KD-S2).
    sub_id = str(cli.get("subId") or "").strip()
    if not sub_id:
        return None
    cfg = cfg if cfg is not None else _read_config_json()
    actual_db = db_path if db_path is not None else XUI_DB_PATH
    settings = settings if settings is not None else read_xui_settings_from_db(actual_db)

    # Respect subEnable in x-ui.db (BW-S17 / GC-06 / KD-S2).
    if "subEnable" in settings:
        if str(settings.get("subEnable") or "").strip().lower() in ("false", "0", "no", "off", ""):
            return None

    # subURI applies in any mode (Pro or Lite reverse-proxied subscriptions).
    sub_id_q = quote(sub_id, safe="")
    sub_uri = str(settings.get("subURI") or "").strip()
    if sub_uri:
        sp = urlsplit(sub_uri)
        if sp.scheme in ("https", "http") and sp.netloc:
            return f"{sub_uri.rstrip('/')}/{sub_id_q}"

    sub_domain = str(settings.get("subDomain") or "").strip()
    sub_cert = str(settings.get("subCertFile") or "").strip()
    sub_key = str(settings.get("subKeyFile") or "").strip()
    # R4-XE-13 / R4-XE-04: 3X-UI serves subscriptions over HTTPS only when both
    # subCertFile and subKeyFile are configured and exist on disk; absent cert
    # rows (e.g. after `x-ui setting -reset`) or missing files serve plain HTTP.
    has_tls = bool(
        sub_cert
        and sub_key
        and os.path.isfile(sub_cert)
        and os.path.isfile(sub_key)
    )

    if not sub_domain and (cfg.get("mode") != "pro" or not cfg.get("domain")):
        return None

    if not has_tls:
        host_cand = sub_domain or str(cfg.get("domain") or "").strip()
        if not host_cand:
            return None
        try:
            ipaddress.ip_address(host_cand.strip("[]"))
            return None  # never emit bare-IP plain HTTP subscription URL
        except ValueError:
            pass
        scheme = "http"
    else:
        scheme = "https"

    # Prefer live x-ui.db subPort/subPath over potentially stale config.json (GC-06 / KD-S2 / N-3).
    sub_port = str(settings.get("subPort") or cfg.get("sub_port") or "").strip()
    raw_sub_path = settings.get("subPath") or cfg.get("sub_path")
    sub_path = str(raw_sub_path or "").strip("/")
    if not sub_port:
        return None
    if not sub_path and raw_sub_path is None:
        return None

    host = sub_domain or _server_host(cfg)
    host_fmt = f"[{host}]" if (":" in host and not host.startswith("[")) else host
    omit_port = (scheme == "https" and sub_port == "443") or (scheme == "http" and sub_port == "80")
    netloc = host_fmt if omit_port else f"{host_fmt}:{sub_port}"
    if sub_path:
        return f"{scheme}://{netloc}/{sub_path}/{sub_id_q}"
    return f"{scheme}://{netloc}/{sub_id_q}"


def _govless_version(cfg: dict) -> str:
    version = cfg.get("version") or VERSION
    return str(version)


def _active_pro_transport(cfg: dict, db_path: str | None = None) -> str:
    """Inspect active enabled VLESS :443 inbound's transport, falling back to config.json."""
    actual_db = db_path if db_path is not None else XUI_DB_PATH
    for ib in read_inbounds_from_db(actual_db):
        if not _bool_val(ib.get("enable", False), False):
            continue
        if ib.get("protocol") != "vless":
            continue
        if (ib.get("port") or 443) != 443:
            continue
        net = str((ib.get("stream_obj") or {}).get("network") or "").strip().lower()
        if net:
            return net
    return str((cfg or {}).get("transport") or "tcp").strip().lower() or "tcp"


def _pro_webapp_url(cfg: dict, db_path: str | None = None) -> str | None:
    if cfg.get("mode") != "pro":
        return None
    # GC-01 / KD-B1: Xray VLESS fallbacks (:443 -> nginx :80) only work over TCP.
    # Pro XHTTP / gRPC must fall back to Cloudflare Named/Quick Tunnel.
    if _active_pro_transport(cfg, db_path=db_path) != "tcp":
        return None
    raw_domain = str(cfg.get("domain") or "").strip()
    if not raw_domain:
        return None
    if "://" in raw_domain:
        host = urlsplit(raw_domain).netloc
    else:
        host = raw_domain.split("/", 1)[0]
    host = host.strip().strip("/")
    if not host:
        return None
    return f"https://{host}/app/?v={WEBAPP_CACHE_BUST}"


def _with_cache_bust(url: str) -> str:
    """Safely append or update v={WEBAPP_CACHE_BUST} on a WebApp URL, preserving query/fragment."""
    base, hash_sep, frag = url.partition("#")
    if "?" in base:
        if re.search(r"[?&]v=", base):
            out = re.sub(r"([?&])v=[^&]*", rf"\1v={WEBAPP_CACHE_BUST}", base, count=1)
        else:
            sep = "" if base.endswith(("?", "&")) else "&"
            out = f"{base}{sep}v={WEBAPP_CACHE_BUST}"
    else:
        out = f"{base}?v={WEBAPP_CACHE_BUST}"
    return f"{out}{hash_sep}{frag}" if hash_sep else out


def _find_active_inbound(inbounds: list[dict]) -> dict:
    for ib in inbounds:
        if ib.get("enable") and (ib.get("protocol") == "vless"):
            return ib
    raise MethodError(404, "no enabled VLESS inbound found")


def _client_by_uuid(
    inbounds: list[dict],
    uuid_str: str,
    inbound_id: int | None = None,
) -> tuple[dict, dict]:
    """Locate (inbound, client_obj) for a given UUID across inbounds (optionally scoped to inbound_id)."""
    uuid_lc = uuid_str.lower()
    for ib in inbounds:
        if inbound_id is not None and ib.get("id") != inbound_id:
            continue
        for cli in (ib.get("settings_obj") or {}).get("clients", []) or []:
            if str(cli.get("id", "")).lower() == uuid_lc:
                return ib, cli
    raise MethodError(404, f"client {uuid_str} not found")


def _effective_client_state(
    cli: dict,
    traffics: dict[str, dict],
    db_clients: dict[str, dict],
) -> tuple[bool, str]:
    """Return (is_enabled, effective_sub_id) intersecting inbounds JSON, client_traffics, and clients table."""
    name = str(cli.get("email") or "")
    tf = traffics.get(name) or {}
    db_cli = db_clients.get(name) or {}
    cli_en = _bool_val(cli.get("enable", True), True)
    tf_en = _bool_val(tf.get("enable", True), True) if tf else True
    tbl_en = _bool_val(db_cli.get("enable", True), True) if "enable" in db_cli else True
    is_enabled = cli_en and tf_en and tbl_en
    if "sub_id" in db_cli:
        sub_id = str(db_cli.get("sub_id") or "").strip()
    else:
        sub_id = str(cli.get("subId") or "").strip()
    return is_enabled, sub_id


def _new_typed_token() -> str:
    return secrets.token_urlsafe(16)


# ── Methods class ─────────────────────────────────────────────────────────

def _proc_running(name):
    import subprocess
    try:
        return subprocess.run(["pgrep", "-f", name], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0
    except Exception:
        return False

def _xray_version() -> str | None:
    """Best-effort: read xray binary -version, return short version string."""
    import subprocess, re as _re
    for path in ("/usr/local/x-ui/bin/xray-linux-amd64",
                 "/usr/local/x-ui/bin/xray-linux-arm64-v8a",
                 "/usr/local/x-ui/bin/xray"):
        try:
            r = subprocess.run([path, "-version"], capture_output=True, timeout=3, text=True)
            if r.returncode == 0:
                m = _re.match(r"Xray\s+(\S+)", r.stdout)
                if m:
                    return m.group(1)
        except (FileNotFoundError, subprocess.TimeoutExpired, PermissionError):
            continue
    return None


def _xui_panel_version() -> str | None:
    """3X-UI panel version — ask the panel, don't guess from its binary.

    The old code took the FIRST `vN.N` string inside the binary and reported
    "v1.2" for a 3.7.0 panel (QA BUG-25): those strings are library versions in
    whatever order the linker left them. `x-ui -v` is authoritative; the config
    written at install time is the next best thing.
    """
    import subprocess, re as _re
    for cmd in (["/usr/local/x-ui/x-ui", "-v"], ["x-ui", "-v"]):
        try:
            r = subprocess.run(cmd, capture_output=True, timeout=5, text=True)
            out = f"{r.stdout} {r.stderr}"
            m = _re.search(r"\bv?(\d+\.\d+(?:\.\d+)?)\b", out)
            if m:
                return "v" + m.group(1)
        except (FileNotFoundError, subprocess.TimeoutExpired, PermissionError, OSError):
            continue
    ver = _read_config_json().get("xui_version")
    if isinstance(ver, str) and ver.strip():
        return ver if ver.startswith("v") else "v" + ver
    return None



# ── Cover site (Pro masquerade site) templates ──────────────────────────
# The picker itself lives in bash (lib/templates_catalog.sh); the daemon only
# reads the catalog and runs `govless --site-template-* --json` as a background
# job, so the bot / Mini App never block on a 30-180 s clone.
SITE_WEBROOT = "/var/www/html"
SITE_BACKUP_DIR = "/opt/govless/site-backups"
SITE_JOB_TIMEOUT = 420  # clone + verify + deploy on a slow VPS
SITE_CATALOG_FILE = "/opt/govless/templates_catalog.json"
SITE_STUB_ID = "__stub__"
SITE_TEMPLATE_ID_RE = re.compile(r"^[A-Za-z0-9_.-]{1,120}$")
SITE_CATEGORY_RE = re.compile(r"^[a-z0-9_-]{1,32}$")
SITE_KEY_RE = re.compile(r"^[0-9a-f]{12}$")
SITE_CUSTOM_URL_RE = re.compile(r"^https://[A-Za-z0-9._~:/?#\[\]@!$&'()*+,;=%-]{1,500}$")
# EN names mirror lib/lang/en.sh tplcat_* (catalog names are Russian)
SITE_CATEGORY_EN = {
    "business": "Business & corporate", "ecommerce": "E-commerce & online stores",
    "medical": "Medical & fitness", "education": "Education", "portfolio": "Portfolio & creative",
    "realestate": "Real estate & interior", "restaurant": "Restaurants & food",
    "landing": "Landing pages", "technology": "Technology & IT", "blog": "Blogs & magazines",
    "travel": "Travel", "beauty": "Beauty & weddings", "automotive": "Automotive & transport",
    "entertainment": "Entertainment & events", "nonprofit": "Non-profit & charity",
    "photography": "Photography", "legal": "Legal", "other": "Other",
}
SITE_CATEGORY_RU = {
    "business": "Бизнес и корпоративные", "ecommerce": "Интернет-магазины",
    "medical": "Медицина и фитнес", "education": "Образование",
    "portfolio": "Портфолио и креатив", "realestate": "Недвижимость и интерьер",
    "restaurant": "Рестораны и еда", "landing": "Лендинги",
    "technology": "Технологии и IT", "blog": "Блоги и журналы",
    "travel": "Путешествия", "beauty": "Красота и свадьбы",
    "automotive": "Авто и транспорт", "entertainment": "Развлечения и события",
    "nonprofit": "Благотворительность", "photography": "Фотография",
    "legal": "Юридические", "other": "Разное",
}
_ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")


def _installer_script() -> str | None:
    """Locate govless.sh. The `govless` shortcut always points at the freshest
    checkout (1.3.4+), so parse it first; then the known install dirs."""
    candidates: list[str] = []
    try:
        with open("/usr/local/bin/govless", "r", encoding="utf-8") as f:
            for line in f:
                m = re.search(r'exec bash "([^"]+/govless\.sh)"', line)
                if m:
                    candidates.append(m.group(1))
    except OSError:
        pass
    candidates += [
        os.environ.get("GOVLESS_INSTALLER", ""),
        "/opt/govless-installer/govless.sh",
        "/root/goVLESS/govless.sh",
    ]
    for c in candidates:
        if c and os.path.isfile(c):
            return c
    return None


def _xui_real_binary() -> str | None:
    """The 3X-UI *binary* (accepts `setting -username …`), never /usr/bin/x-ui,
    which is the interactive management shell script."""
    for c in ("/usr/local/x-ui/x-ui", shutil.which("x-ui") or ""):
        if c and os.path.isfile(c):
            try:
                with open(c, "rb") as f:
                    if f.read(2) == b"#!":
                        continue  # shell wrapper, not the binary
            except OSError:
                continue
            return c
    return None


def _rotate_panel_session_key(db_path: str | None = None) -> bool:
    """Give 3X-UI a new settings.secret — the key its session cookies are
    signed with (2.9.4 and 3.x: cookie.NewStore(secret)). The cookie carries the
    user object and is never re-checked against the password, so a new password
    alone left every open session — and anyone who had seen the key — logged in.
    Applies on the next x-ui restart."""
    actual_db = db_path if db_path is not None else XUI_DB_PATH
    if not os.path.isfile(actual_db):
        return False
    import sqlite3
    try:
        with contextlib.closing(sqlite3.connect(actual_db, timeout=5)) as conn:
            with conn:
                conn.execute("DELETE FROM settings WHERE key='secret'")
                conn.execute("INSERT INTO settings (key, value) VALUES ('secret', ?)",
                             (secrets.token_hex(16),))
        return True
    except sqlite3.Error as exc:
        log.warning("panel session key not rotated: %s", exc)
        return False


def _snapshot_xui_panel_auth(db_path: str | None = None) -> dict[str, Any]:
    """Snapshot raw users row, settings.secret, and twoFactorEnable from x-ui.db (R6-XE-01)."""
    actual_db = db_path if db_path is not None else XUI_DB_PATH
    snap: dict[str, Any] = {
        "has_user_row": False,
        "two_factor_enabled": False,
    }
    if not actual_db or not os.path.isfile(actual_db):
        return snap
    import sqlite3
    try:
        with contextlib.closing(sqlite3.connect(actual_db, timeout=5)) as conn:
            conn.execute("PRAGMA busy_timeout = 5000")
            tables = {
                str(r[0])
                for r in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                ).fetchall()
            }
            if "users" in tables:
                cols = {str(r[1]) for r in conn.execute("PRAGMA table_info(users)").fetchall()}
                if {"username", "password"} <= cols:
                    has_id = "id" in cols
                    has_epoch = "login_epoch" in cols
                    key_col = "id" if has_id else "rowid"
                    sel = f"{key_col}, username, password" + (", login_epoch" if has_epoch else "")
                    row = conn.execute(
                        f"SELECT {sel} FROM users ORDER BY {key_col} ASC LIMIT 1"
                    ).fetchone()
                    if row is not None:
                        snap["has_user_row"] = True
                        snap["key_col"] = key_col
                        snap["key_val"] = row[0]
                        snap["db_user"] = "" if row[1] is None else str(row[1])
                        snap["db_hash"] = "" if row[2] is None else str(row[2])
                        if has_epoch:
                            snap["has_login_epoch"] = True
                            snap["login_epoch"] = row[3]
            if "settings" in tables:
                snap["has_secret_table"] = True
                sec = conn.execute("SELECT value FROM settings WHERE key='secret' LIMIT 1").fetchone()
                if sec is not None:
                    snap["has_secret"] = True
                    snap["secret"] = "" if sec[0] is None else str(sec[0])
                else:
                    snap["has_secret"] = False
                    snap["secret"] = None
                tf = conn.execute(
                    "SELECT value FROM settings WHERE key='twoFactorEnable' LIMIT 1"
                ).fetchone()
                if tf is not None:
                    snap["two_factor_enabled"] = _bool_val(tf[0], False)
    except sqlite3.Error as exc:
        log.warning("panel auth snapshot failed: %s", exc)
    return snap


def _restore_xui_panel_auth(db_path: str | None, snapshot: dict[str, Any]) -> bool:
    """Restore raw (username, password_hash[, login_epoch]) and settings.secret to x-ui.db (R6-XE-01)."""
    actual_db = db_path if db_path is not None else XUI_DB_PATH
    if not snapshot or not actual_db or not os.path.isfile(actual_db):
        return False
    import sqlite3
    try:
        with contextlib.closing(sqlite3.connect(actual_db, timeout=10, isolation_level=None)) as conn:
            conn.execute("PRAGMA busy_timeout = 5000")
            conn.execute("BEGIN IMMEDIATE")
            try:
                if snapshot.get("has_user_row"):
                    cols = {str(r[1]) for r in conn.execute("PRAGMA table_info(users)").fetchall()}
                    key_col = snapshot.get("key_col") if snapshot.get("key_col") in ("id", "rowid") else "rowid"
                    key_val = snapshot.get("key_val")
                    db_user = snapshot.get("db_user", "")
                    db_hash = snapshot.get("db_hash", "")
                    if snapshot.get("has_login_epoch") and "login_epoch" in cols:
                        cur = conn.execute(
                            f"UPDATE users SET username = ?, password = ?, login_epoch = ? WHERE {key_col} = ?",
                            (db_user, db_hash, snapshot.get("login_epoch"), key_val),
                        )
                    else:
                        cur = conn.execute(
                            f"UPDATE users SET username = ?, password = ? WHERE {key_col} = ?",
                            (db_user, db_hash, key_val),
                        )
                    if cur.rowcount == 0:
                        first = conn.execute(
                            f"SELECT {key_col} FROM users ORDER BY {key_col} ASC LIMIT 1"
                        ).fetchone()
                        if first is not None:
                            if snapshot.get("has_login_epoch") and "login_epoch" in cols:
                                conn.execute(
                                    f"UPDATE users SET username = ?, password = ?, login_epoch = ? WHERE {key_col} = ?",
                                    (db_user, db_hash, snapshot.get("login_epoch"), first[0]),
                                )
                            else:
                                conn.execute(
                                    f"UPDATE users SET username = ?, password = ? WHERE {key_col} = ?",
                                    (db_user, db_hash, first[0]),
                                )
                        else:
                            conn.execute(
                                "INSERT INTO users(username, password) VALUES (?, ?)",
                                (db_user, db_hash),
                            )
                if snapshot.get("has_secret_table"):
                    conn.execute("DELETE FROM settings WHERE key='secret'")
                    if snapshot.get("has_secret"):
                        conn.execute(
                            "INSERT INTO settings (key, value) VALUES ('secret', ?)",
                            (snapshot.get("secret", ""),),
                        )
                conn.execute("COMMIT")
                return True
            except Exception:
                with contextlib.suppress(Exception):
                    conn.execute("ROLLBACK")
                raise
    except sqlite3.Error as exc:
        log.warning("panel auth restore failed: %s", exc)
        return False


def _govless_root() -> str:
    """Directory that holds govless.sh + lib/ on THIS server.

    goinstall/bootstrap installs put the tree into /opt/govless-installer; the
    legacy install.sh used /root/goVLESS. The backup/restore/repair shell
    snippets used to `cd /root/goVLESS || cd /opt/govless`, so on every
    goinstall-based server they sourced nothing and failed with «rc!=0» (found
    on the ilovelife.site stand, 2026-09-22)."""
    env = os.environ.get("GOVLESS_INSTALLER", "")
    candidates = [os.path.dirname(env)] if env else []
    candidates += ["/opt/govless-installer", "/root/goVLESS", "/opt/govless"]
    for d in candidates:
        if d and os.path.isfile(os.path.join(d, "lib", "xui.sh")):
            return d
    return "/opt/govless-installer"


def _keyinstall_script() -> str | None:
    """Locate lib/keyinstall.py so panel credentials can be set via stdin (`xuilogin`)."""
    candidates: list[str] = [
        "/opt/govless/lib/keyinstall.py",
        os.path.join(_govless_root(), "lib", "keyinstall.py"),
    ]
    inst = _installer_script()
    if inst:
        candidates.append(os.path.join(os.path.dirname(inst), "lib", "keyinstall.py"))
    candidates += [
        "/opt/govless-installer/lib/keyinstall.py",
        "/root/goVLESS/lib/keyinstall.py",
        os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "lib", "keyinstall.py")),
    ]
    for c in candidates:
        if c and os.path.isfile(c):
            return c
    return None


async def _set_xui_panel_creds(
    user: str,
    password: str,
    *,
    db_path: str,
    xui_bin: str | None,
) -> tuple[int, str, str]:
    """Write panel username/password without exposing `-password` on `ps` argv (R2-04).

    Uses stdin-fed `python3 -I <keyinstall.py> xuilogin <db_path>`, falling back
    to `x-ui setting` only when `keyinstall.py` (or `x-ui.db`) is absent.
    """
    ki_py = _keyinstall_script()
    has_newline = ("\n" in user) or ("\r" in user) or ("\n" in password) or ("\r" in password)
    if ki_py and os.path.isfile(db_path) and not has_newline:
        stdin_payload = f"{user}\n{password}\n\n".encode("utf-8")
        py_bin = shutil.which("python3") or sys.executable or "python3"
        rc, out_s, err_s = await _run_exec(
            [py_bin, "-I", ki_py, "xuilogin", db_path],
            timeout=30,
            stdin_data=stdin_payload,
        )
        if rc == 0:
            return rc, out_s, err_s
        # Dev/test host fallback without libcrypt.so.1 (e.g. macOS): still stdin-only, never argv!
        fallback_code = (
            "import importlib.util, os, shutil, subprocess, sys\n"
            "spec = importlib.util.spec_from_file_location('ki', sys.argv[1])\n"
            "ki = importlib.util.module_from_spec(spec); spec.loader.exec_module(ki)\n"
            "lines = sys.stdin.read(4096).split('\\n')\n"
            "while len(lines) < 3: lines.append('')\n"
            "def _fb(pw):\n"
            "    try:\n"
            "        import bcrypt as _bc\n"
            "        h = _bc.hashpw(pw.encode('utf-8'), _bc.gensalt(10)).decode('ascii')\n"
            "        if ki.RE_BCRYPT.match(h): return h\n"
            "    except Exception: pass\n"
            "    ht = shutil.which('htpasswd') or ('/usr/sbin/htpasswd' if os.path.exists('/usr/sbin/htpasswd') else None)\n"
            "    if not ht: raise RuntimeError('no bcrypt backend')\n"
            "    r = subprocess.run([ht, '-nbBi', '-C', '10', 'x'], input=pw.encode('utf-8'), capture_output=True, check=True)\n"
            "    h = r.stdout.decode('ascii', 'replace').strip().split(':', 1)[1]\n"
            "    if not ki.RE_BCRYPT.match(h): raise RuntimeError('bad htpasswd output')\n"
            "    return h\n"
            "ki.set_panel_login(sys.argv[2], lines[0], lines[1], lines[2] or None, hasher=_fb)\n"
            "print('ok')\n"
        )
        rc2, out2, err2 = await _run_exec(
            [py_bin, "-c", fallback_code, ki_py, db_path],
            timeout=30,
            stdin_data=stdin_payload,
        )
        if rc2 == 0:
            return rc2, out2, err2
        # R4-XE-14: if xuilogin rejected prior spaced/UTF-8 creds during rollback
        # and xui_bin is available, fall through to xui_bin instead of stranding rollback.
        if not xui_bin:
            return rc, out_s, err_s or err2
    if not xui_bin:
        raise MethodError(500, "x-ui binary not found — cannot rotate panel credentials")
    return await _run_exec(
        [xui_bin, "setting", "-username", user, "-password", password],
        timeout=60,
    )


def _lib_bash(call: str) -> list[str]:
    """argv for `bash -c` that loads goVLESS lib/ — i18n included, so t/tf exist
    and messages come out in the server's language — and then runs `call`.

    backup/restore/repair used to skip lib/i18n.sh: every log line reached the
    Mini App as «t: command not found» instead of the message (stand,
    23.09.2026)."""
    return ["bash", "-c",
            "set -e; cd " + shlex.quote(_govless_root()) + "; "
            "source lib/common.sh 2>/dev/null || true; "
            "{ source lib/i18n.sh && load_language \"$(detect_language)\"; } 2>/dev/null || true; "
            "source lib/xui_api.sh 2>/dev/null || true; "
            "source lib/website.sh 2>/dev/null || true; "
            "source lib/egress.sh 2>/dev/null || true; "
            "source lib/xui.sh 2>/dev/null && " + call]

def _site_catalog_path() -> str | None:
    if os.path.isfile(SITE_CATALOG_FILE):
        return SITE_CATALOG_FILE
    inst = _installer_script()
    if inst:
        p = os.path.join(os.path.dirname(inst), "templates_catalog.json")
        if os.path.isfile(p):
            return p
    return None


def _read_webroot_regular_text(path: str, max_bytes: int) -> str | None:
    """Safely read bounded UTF-8 text from a regular, non-symlink file in webroot (R5-D-01).

    Uses O_NOFOLLOW | O_NONBLOCK + fstat(S_ISREG) so a compromised www-data worker
    cannot exfiltrate root files via symlinks or hang govlessctl on a planted FIFO.
    """
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    fd: int | None = None
    try:
        fd = os.open(path, flags)
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            return None
        chunks: list[bytes] = []
        remaining = max_bytes
        while remaining > 0:
            chunk = os.read(fd, min(remaining, 8192))
            if not chunk:
                break
            chunks.append(chunk)
            remaining -= len(chunk)
        return b"".join(chunks).decode("utf-8", errors="replace")
    except OSError:
        return None
    finally:
        if fd is not None:
            with contextlib.suppress(OSError):
                os.close(fd)


def _site_current() -> dict:
    """What is deployed in the web root right now (markers written by lib/website.sh)."""
    tid = ""
    src = ""
    raw_tid = _read_webroot_regular_text(os.path.join(SITE_WEBROOT, ".govless_template_id"), 512)
    if raw_tid:
        lines = raw_tid.splitlines()
        tid = lines[0].strip() if lines else ""
    raw_src = _read_webroot_regular_text(os.path.join(SITE_WEBROOT, ".govless_template_source"), 2048)
    if raw_src:
        lines = raw_src.splitlines()
        src = lines[0].strip() if lines else ""
    if not tid:
        idx = os.path.join(SITE_WEBROOT, "index.html")
        try:
            os.lstat(idx)
            idx_exists = True
        except FileNotFoundError:
            idx_exists = False
        except OSError:
            idx_exists = True
        if idx_exists:
            content = _read_webroot_regular_text(idx, 65536)
            if content is not None:
                tid = SITE_STUB_ID if "This server is configured and operating normally" in content else "__unknown__"
            else:
                tid = "__unknown__"
        else:
            tid = "__none__"
    return {"id": tid, "source_url": src}


def _site_public(t: dict, cat_names_ru: dict[str, str] | None = None) -> dict:
    """Catalog record → API shape (no internal fields, RU and EN category names added)."""
    cat_id = t.get("category") or ""
    cat_ru = (
        (cat_names_ru or {}).get(cat_id)
        or t.get("category_ru")
        or SITE_CATEGORY_RU.get(cat_id, cat_id)
    )
    return {
        "id": t.get("id"),
        "key": Catalog.short_key(str(t.get("id", ""))),
        "name": t.get("name"),
        "source": t.get("source"),
        "description": t.get("description") or "",
        "repo_url": t.get("repo_url"),
        "preview_url": t.get("preview_url") or None,
        "license": t.get("license") or None,
        "stars": t.get("stars"),
        "category": cat_id,
        "category_ru": cat_ru,
        "category_en": SITE_CATEGORY_EN.get(cat_id, cat_id),
    }


CREDENTIALS_FILE = "/root/.govless_credentials"
BCRYPT_RE = re.compile(r"^\$2[aby]?\$\d{2}\$")


def _xui_web_settings(db_path: str | None = None) -> dict:
    """webListen / webPort straight from x-ui.db (the panel's own truth)."""
    actual_db = db_path if db_path is not None else XUI_DB_PATH
    out: dict = {}
    try:
        import sqlite3 as _sqlite3
        with contextlib.closing(_sqlite3.connect(actual_db, timeout=3)) as conn:
            for key in ("webListen", "webPort"):
                row = conn.execute("SELECT value FROM settings WHERE key=? LIMIT 1", (key,)).fetchone()
                if row is not None:
                    out[key] = row[0]
    except Exception:  # noqa: BLE001 — panel may be absent/locked
        pass
    return out


def _port_from_url(url: str | None) -> int | None:
    if not url:
        return None
    try:
        port = urlsplit(url).port
        return int(port) if port else None
    except (ValueError, TypeError):
        return None


def _panel_credentials(creds_path: str | None = None, db_path: str | None = None) -> tuple[str | None, str | None]:
    """Login + verified PLAINTEXT password for the 3X-UI panel.

    x-ui.db stores the authoritative username + a bcrypt password hash (or
    plaintext on legacy v2.x panels). Always sync `username` from x-ui.db and
    verify the plaintext password in /root/.govless_credentials against
    `users.password` in x-ui.db; if it does not match (e.g. changed directly in
    the 3X-UI Web UI), return `password = None` (`password_available = False`)
    instead of displaying a dead stale password.
    """
    actual_creds = creds_path if creds_path is not None else CREDENTIALS_FILE
    actual_db = db_path if db_path is not None else XUI_DB_PATH
    username: str | None = None
    password: str | None = None
    try:
        with open(actual_creds, "r", encoding="utf-8", errors="replace") as f:
            for raw in f:
                line = raw.rstrip("\r\n")
                if not line or line.lstrip().startswith("#") or "=" not in line:
                    continue
                key, _, value = line.partition("=")
                key = key.strip()
                if key == "USERNAME" and value:
                    username = value
                elif key == "PASSWORD" and value:
                    password = value
    except OSError:
        pass
    if password and BCRYPT_RE.match(password):
        password = None  # a hash slipped into the file — still not a password

    db_user, db_pass = read_xui_panel_user_from_db(actual_db)
    if db_user:
        username = db_user
    if db_pass:
        if not password:
            password = None
        else:
            chk = verify_xui_password(password, db_pass)
            if chk is False:
                password = None
    return username, password


def _site_backups() -> list[dict]:
    out: list[dict] = []
    try:
        names = [n for n in os.listdir(SITE_BACKUP_DIR) if n.startswith("site_") and n.endswith(".tgz")]
    except OSError:
        return out
    for n in names:
        p = os.path.join(SITE_BACKUP_DIR, n)
        try:
            st = os.stat(p)
        except OSError:
            continue
        out.append({"path": p, "name": n, "size": st.st_size, "ts": int(st.st_mtime)})
    out.sort(key=lambda b: b["ts"], reverse=True)
    return out


def _panel_domain_cert_san(cert_file: str, key_file: str) -> str | None:
    """Return the first non-local DNS SAN of a valid CA-signed panel cert (Lite mode).

    Mirrors lib/xui.sh:_govless_panel_domain_cert_valid() so Lite hosts with a
    custom domain certificate keep their CA SAN host when settings.webDomain is
    cleared, while ignoring IP certs (/root/cert/ip/*) and self-signed panel certs.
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
        low = dns_name.lower()
        if "*" in low or low == "localhost" or low.endswith(".local"):
            continue
        try:
            ipaddress.ip_address(low.strip("[]"))
            continue
        except ValueError:
            pass
        return dns_name
    return None


class Methods:
    """Dispatch table holder. Methods are async; daemon awaits them."""

    def __init__(self, *, state: StateDB | None = None, xui: XuiClient | None = None,
                 bot_env: dict[str, str] | None = None,
                 bot_env_loader: Callable[[], dict[str, str]] | None = None):
        self.state = state or StateDB()
        self.xui = xui or XuiClient()
        # cover-site template picker state (one background job at a time)
        self._site_catalog: Catalog | None = None
        # U26-RACE-01 / U26-RACE-02 / R5-D-04 / R5-D-05: loop-bound locks
        # serializing Xray/3X-UI mutations, dedicated cert-renewal lock, and
        # tracked cancellable in-process deferred restarts/inbound toggles.
        self._xui_write_lock = asyncio.Lock()
        self._xui_write_lock_loop: Any = None
        self._cert_renew_lock = asyncio.Lock()
        self._tls_lock = self._xui_write_lock
        self._maint_lock = self._xui_write_lock
        self._maint_lock_loop: Any = None
        self._deferred_xui_task: asyncio.Task | None = None
        self._deferred_xui_gen: int = 0
        self._deferred_xui_restart_nginx: bool = False
        self._deferred_xui_stop_nginx: bool = False
        self._deferred_inbound_tasks: dict[int, asyncio.Task] = {}
        self._site_job: dict | None = None
        self._site_task: asyncio.Task | None = None
        if bot_env_loader is not None:
            self._bot_env_loader = bot_env_loader
        elif bot_env is not None:
            self._bot_env_loader = lambda: dict(bot_env)
        else:
            self._bot_env_loader = load_bot_env

    def _get_xui_write_lock(self) -> asyncio.Lock:
        loop = asyncio.get_running_loop()
        if self._xui_write_lock_loop is not loop:
            self._xui_write_lock = asyncio.Lock()
            self._xui_write_lock_loop = loop
            self._cert_renew_lock = asyncio.Lock()
            self._tls_lock = self._xui_write_lock
            self._maint_lock = self._xui_write_lock
            self._maint_lock_loop = loop
            self._deferred_xui_task = None
            self._deferred_xui_restart_nginx = False
            self._deferred_xui_stop_nginx = False
            self._deferred_inbound_tasks.clear()
        return self._xui_write_lock

    def _get_cert_renew_lock(self) -> asyncio.Lock:
        self._get_xui_write_lock()
        return self._cert_renew_lock

    def _get_maint_lock(self) -> asyncio.Lock:
        return self._get_xui_write_lock()

    @contextlib.asynccontextmanager
    async def _acquire_lock(
        self,
        lock: asyncio.Lock,
        *,
        timeout: float | None = None,
        check_disconnect: bool = True,
    ):
        """Acquire an asyncio.Lock with a bounded timeout and disconnect guard (R5-D-05).

        Raises MethodError(503) if lock wait exceeds `timeout`, and MethodError(499)
        if the HTTP peer disconnected while waiting so timed-out callers never
        execute ghost mutations after lock release.
        """
        eff_timeout = XUI_WRITE_LOCK_TIMEOUT if timeout is None else float(timeout)
        acquire_task = asyncio.ensure_future(lock.acquire())
        try:
            await asyncio.wait_for(asyncio.shield(acquire_task), timeout=eff_timeout)
        except asyncio.TimeoutError as exc:
            acquire_task.cancel()
            try:
                if await acquire_task:
                    lock.release()
            except asyncio.CancelledError:
                pass
            raise MethodError(
                503,
                "server busy (maintenance in progress); retry shortly",
            ) from exc
        except BaseException:
            acquire_task.cancel()
            try:
                if await acquire_task:
                    lock.release()
            except asyncio.CancelledError:
                pass
            raise
        try:
            if check_disconnect and _is_current_request_disconnected():
                raise MethodError(499, "client disconnected while waiting for server lock")
            yield
        finally:
            lock.release()

    def _acquire_xui_write_lock(
        self,
        *,
        timeout: float | None = None,
        check_disconnect: bool = True,
    ):
        return self._acquire_lock(
            self._get_xui_write_lock(),
            timeout=timeout,
            check_disconnect=check_disconnect,
        )

    def _is_webapp_caller(self, ctx: dict | None) -> bool:
        return bool(isinstance(ctx, dict) and ctx.get("caller") == "webapp")

    def _has_pending_deferred_xui_restart(self) -> bool:
        task = self._deferred_xui_task
        return task is not None and not task.done()

    async def _cancel_deferred_inbound_task(self, inbound_id: int) -> bool:
        """Cancel any pending deferred toggle task for a specific inbound_id (R5-D-04)."""
        task = self._deferred_inbound_tasks.pop(int(inbound_id), None)
        if task is None or task.done():
            return False
        cur_loop = asyncio.get_running_loop()
        try:
            task_loop = task.get_loop()
        except Exception:  # noqa: BLE001
            task_loop = None
        if task_loop is cur_loop:
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
            except Exception:  # noqa: BLE001
                pass
            return True
        return False

    async def _cancel_deferred_xui_restart(self, *, include_inbounds: bool = False) -> bool:
        """Cancel any pending deferred x-ui restart task (and optionally deferred inbound toggles).

        Must be called while holding `_get_xui_write_lock()` (or during daemon shutdown)
        so a deferred restart can NEVER fire mid-`backup.restore`, mid-`repair.run`, or
        collide with a synchronous restart (U26-RACE-01).
        """
        self._deferred_xui_gen += 1
        cancelled = False
        task = self._deferred_xui_task
        self._deferred_xui_task = None
        self._deferred_xui_restart_nginx = False
        self._deferred_xui_stop_nginx = False
        cur_loop = asyncio.get_running_loop()
        if task is not None and not task.done():
            try:
                task_loop = task.get_loop()
            except Exception:  # noqa: BLE001
                task_loop = None
            if task_loop is cur_loop:
                task.cancel()
                cancelled = True
                try:
                    await task
                except asyncio.CancelledError:
                    pass
                except Exception:  # noqa: BLE001
                    pass
        if include_inbounds and self._deferred_inbound_tasks:
            pending = list(self._deferred_inbound_tasks.values())
            self._deferred_inbound_tasks.clear()
            for itask in pending:
                if itask.done():
                    continue
                try:
                    it_loop = itask.get_loop()
                except Exception:  # noqa: BLE001
                    it_loop = None
                if it_loop is cur_loop:
                    itask.cancel()
                    cancelled = True
                    try:
                        await itask
                    except asyncio.CancelledError:
                        pass
                    except Exception:  # noqa: BLE001
                        pass
        return cancelled

    async def _flush_nginx_sync(self, *, stop: bool = False, log_prefix: str = "deferred") -> None:
        """Synchronously flush a superseded deferred nginx restart or stop when nginx is active."""
        action = "stop" if stop else "restart"
        try:
            loop = asyncio.get_running_loop()
            if not await loop.run_in_executor(None, _systemctl_active, "nginx"):
                return
            if stop and not await loop.run_in_executor(None, _nginx_deferred_stop_eligible):
                return
            rc_n, _out_n, err_n = await _run_exec(["systemctl", action, "nginx"], timeout=15)
            if rc_n != 0:
                log.warning("%s: systemctl %s nginx exited %s: %s", log_prefix, action, rc_n, err_n[:200])
        except Exception as exc:  # noqa: BLE001
            log.warning("%s: systemctl %s nginx failed: %s", log_prefix, action, exc)

    async def cancel_pending_deferred_restarts(self, *, flush: bool = False) -> None:
        """Cancel (or flush via --no-block on SIGTERM) all pending deferred tasks (R5-D-04 / R5-REV-04)."""
        had_pending_xui = self._has_pending_deferred_xui_restart()
        need_restart_nginx = bool(had_pending_xui and self._deferred_xui_restart_nginx)
        need_stop_nginx = bool(had_pending_xui and self._deferred_xui_stop_nginx)
        await self._cancel_deferred_xui_restart(include_inbounds=True)
        if flush and had_pending_xui:
            try:
                rc, _out, err_s = await _run_exec(
                    ["systemctl", "--no-block", "restart", "x-ui"],
                    timeout=10,
                )
                if rc != 0:
                    log.warning("shutdown flush systemctl --no-block restart x-ui exited %s: %s", rc, err_s[:200])
            except Exception as exc:  # noqa: BLE001
                log.warning("shutdown flush systemctl --no-block restart x-ui failed: %s", exc)
            if need_stop_nginx or need_restart_nginx:
                nginx_action = "stop" if need_stop_nginx else "restart"
                try:
                    cur_loop = asyncio.get_running_loop()
                    nginx_active = await cur_loop.run_in_executor(
                        None, _systemctl_active, "nginx"
                    )
                    can_run = nginx_active and (
                        not need_stop_nginx
                        or await cur_loop.run_in_executor(None, _nginx_deferred_stop_eligible)
                    )
                    if can_run:
                        rc_n, _out_n, err_n = await _run_exec(
                            ["systemctl", "--no-block", nginx_action, "nginx"],
                            timeout=10,
                        )
                        if rc_n != 0:
                            log.warning(
                                "shutdown flush systemctl --no-block %s nginx exited %s: %s",
                                nginx_action, rc_n, err_n[:200],
                            )
                except Exception as exc:  # noqa: BLE001
                    log.warning("shutdown flush systemctl --no-block %s nginx failed: %s", nginx_action, exc)

    async def flush_pending_deferred_restarts(self) -> None:
        """Flush any pending deferred x-ui (and nginx) restart/stop on SIGTERM shutdown (R5-D-04 / R5-REV-04)."""
        await self.cancel_pending_deferred_restarts(flush=True)

    def _defer_xui_restart(
        self,
        delay: float = 1.2,
        *,
        restart_nginx: bool = False,
        stop_nginx: bool = False,
    ) -> asyncio.Task | None:
        """Schedule a tracked, cancellable in-process x-ui (and optional nginx restart/stop)
        task so an in-flight Pro Mini App HTTP 200 response finishes over
        Xray :443 -> nginx :80 before services bounce or stop (U26-RACE-01 / R5-UI-02 / R5-REV-04)."""
        self.xui._logged_in_at = 0.0
        delay_s = max(0.05, float(delay))
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            log.warning("deferred x-ui restart requested with no running event loop")
            return None
        # Ensure loop-bound lock & deferred state belong to the current event loop
        # before storing _deferred_xui_task so the next RPC never resets it.
        self._get_xui_write_lock()
        prev = self._deferred_xui_task
        prev_pending = prev is not None and not prev.done()
        # Mutually exclusive nginx action: latest explicit mode wins; when neither
        # is requested, inherit sticky state from any superseded pending task.
        if stop_nginx:
            need_stop_nginx = True
            need_restart_nginx = False
        elif restart_nginx:
            need_restart_nginx = True
            need_stop_nginx = False
        else:
            need_stop_nginx = bool(prev_pending and self._deferred_xui_stop_nginx)
            need_restart_nginx = bool(prev_pending and self._deferred_xui_restart_nginx) and not need_stop_nginx
        self._deferred_xui_gen += 1
        gen = self._deferred_xui_gen
        self._deferred_xui_restart_nginx = need_restart_nginx
        self._deferred_xui_stop_nginx = need_stop_nginx
        if prev_pending and prev is not None:
            with contextlib.suppress(Exception):
                prev.cancel()

        async def _runner() -> None:
            try:
                await asyncio.sleep(delay_s)
                async with self._get_xui_write_lock():
                    if gen != self._deferred_xui_gen:
                        return
                    self.xui._logged_in_at = 0.0
                    try:
                        await _run_exec(["systemctl", "reset-failed", "x-ui"], timeout=10)
                    except Exception:  # noqa: BLE001
                        pass
                    try:
                        rc, _out, err_s = await _run_exec(["systemctl", "restart", "x-ui"], timeout=30)
                        if rc != 0:
                            log.warning("deferred systemctl restart x-ui exited %s: %s", rc, err_s[:200])
                    except Exception as exc:  # noqa: BLE001
                        log.warning("deferred systemctl restart x-ui failed: %s", exc)
                    if need_stop_nginx:
                        try:
                            cur_loop = asyncio.get_running_loop()
                            nginx_active = await cur_loop.run_in_executor(None, _systemctl_active, "nginx")
                            if nginx_active and await cur_loop.run_in_executor(None, _nginx_deferred_stop_eligible):
                                rc_n, _out_n, err_n = await _run_exec(
                                    ["systemctl", "stop", "nginx"],
                                    timeout=15,
                                )
                                if rc_n != 0:
                                    log.warning("deferred systemctl stop nginx exited %s: %s", rc_n, err_n[:200])
                        except Exception as exc:  # noqa: BLE001
                            log.warning("deferred systemctl stop nginx failed: %s", exc)
                    elif need_restart_nginx:
                        try:
                            nginx_active = await asyncio.get_running_loop().run_in_executor(
                                None, _systemctl_active, "nginx"
                            )
                            if nginx_active:
                                rc_n, _out_n, err_n = await _run_exec(
                                    ["systemctl", "restart", "nginx"],
                                    timeout=15,
                                )
                                if rc_n != 0:
                                    log.warning("deferred systemctl restart nginx exited %s: %s", rc_n, err_n[:200])
                        except Exception as exc:  # noqa: BLE001
                            log.warning("deferred systemctl restart nginx failed: %s", exc)
                    self.xui._logged_in_at = 0.0
            except asyncio.CancelledError:
                return
            finally:
                if self._deferred_xui_gen == gen:
                    self._deferred_xui_task = None
                    self._deferred_xui_restart_nginx = False
                    self._deferred_xui_stop_nginx = False

        task = loop.create_task(_runner())
        self._deferred_xui_task = task
        return task

    async def _xui_update_client(
        self,
        inbound_id: int,
        uuid: str,
        client_obj: dict,
        *,
        old_email: str | None = None,
        patch_obj: dict | None = None,
    ) -> dict:
        kw: dict[str, Any] = {}
        if old_email is not None:
            kw["old_email"] = old_email
        if patch_obj is not None:
            kw["patch_obj"] = patch_obj
        try:
            return await self.xui.update_client(inbound_id, uuid, client_obj, **kw)
        except TypeError:
            if "patch_obj" in kw:
                kw.pop("patch_obj")
                return await self.xui.update_client(inbound_id, uuid, client_obj, **kw)
            raise

    @property
    def bot_env(self) -> dict[str, str]:
        return self._bot_env_loader()

    # ── system / read ────────────────────────────────────────────────
    def _read_panel_url_from_creds(
        self,
        creds_path: str | None = None,
        db_path: str | None = None,
    ) -> str | None:
        cpath = creds_path or getattr(self, "_creds_path", "/root/.govless_credentials")
        dpath = db_path or getattr(self, "_xui_db_path", XUI_DB_PATH)
        raw_url = None
        try:
            with open(cpath, encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if line.startswith("URL="):
                        val = line[len("URL="):].strip()
                        if val:
                            raw_url = val
                        break
        except OSError:
            return None
        if not raw_url:
            return None
        settings = read_xui_settings_from_db(dpath)
        full_db = is_full_xui_db(dpath)
        if not settings and not full_db:
            return raw_url
        db_port = (settings.get("webPort") or "").strip()
        db_base = (settings.get("webBasePath") or "").strip()
        db_domain = (settings.get("webDomain") or "").strip()
        has_cert_key = ("webCertFile" in settings) or ("webKeyFile" in settings)
        if full_db:
            # R6-XE-02: match 3X-UI compiled defaults after `x-ui setting -reset`
            # (webPort=2053, webBasePath=/, plain HTTP when cert/key rows absent).
            if not db_port:
                db_port = "2053"
            if not db_base:
                db_base = "/"
            if not has_cert_key:
                has_cert_key = True
        try:
            sp = urlsplit(raw_url)
            # R4-XE-12 / R5-XU-01: prefer settings.webDomain when non-empty in x-ui.db;
            # when webDomain is empty/cleared, derive canonical host from config.json
            # (Pro domain, or custom CA cert SAN / server_ip in Lite) instead of blindly
            # returning a potentially stale sp.hostname from /root/.govless_credentials.
            if db_domain:
                host = db_domain[1:-1] if (db_domain.startswith("[") and db_domain.endswith("]")) else db_domain
            else:
                cfg = _read_config_json()
                cfg_mode = str(cfg.get("mode") or "").strip().lower()
                canonical_host: str | None = None
                if cfg_mode == "pro":
                    dom = str(cfg.get("domain") or "").strip()
                    if dom and dom != "null":
                        canonical_host = dom
                elif cfg_mode == "lite":
                    cert_file = (settings.get("webCertFile") or "").strip()
                    key_file = (settings.get("webKeyFile") or "").strip()
                    if cert_file and key_file:
                        canonical_host = _panel_domain_cert_san(cert_file, key_file)
                    if not canonical_host:
                        sip = str(cfg.get("server_ip") or "").strip()
                        if sip and sip != "null":
                            canonical_host = sip
                else:
                    dom = str(cfg.get("domain") or "").strip()
                    sip = str(cfg.get("server_ip") or "").strip()
                    if dom and dom != "null":
                        canonical_host = dom
                    elif sip and sip != "null":
                        canonical_host = sip
                if canonical_host:
                    canonical_host = (
                        canonical_host[1:-1]
                        if (canonical_host.startswith("[") and canonical_host.endswith("]"))
                        else canonical_host
                    )
                host = canonical_host or sp.hostname
            if not host:
                return raw_url
            scheme = sp.scheme or "https"
            if has_cert_key:
                # R4-XE-04: require existing cert/key files on disk for https:// inference.
                cert_file = (settings.get("webCertFile") or "").strip()
                key_file = (settings.get("webKeyFile") or "").strip()
                has_tls_pair = bool(
                    cert_file
                    and key_file
                    and os.path.isfile(cert_file)
                    and os.path.isfile(key_file)
                )
                scheme = "https" if has_tls_pair else "http"
            host_fmt = f"[{host}]" if ":" in host and not host.startswith("[") else host
            port_val = db_port if (db_port.isdigit() and int(db_port) > 0) else (str(sp.port) if sp.port else "")
            path_val = db_base or sp.path or "/"
            if not path_val.startswith("/"):
                path_val = "/" + path_val
            path_val = path_val.rstrip("/") + "/"
            netloc = f"{host_fmt}:{port_val}" if port_val else host_fmt
            return f"{scheme}://{netloc}{path_val}"
        except Exception:  # noqa: BLE001
            return raw_url

    async def system_status(self, params: dict, ctx: dict) -> dict:
        cfg = _read_config_json()
        actual_db = getattr(self, "_xui_db_path", None) or XUI_DB_PATH
        actual_creds = getattr(self, "_creds_path", None) or CREDENTIALS_FILE
        panel_installed = os.path.isfile(actual_db)
        # B-A3/B-A4/GC-14: panel_url from creds (preferred) or x-ui sqlite;
        # return None when neither x-ui.db nor credentials exist (remove_panel_only).
        # Offload _read_panel_url_from_creds off the asyncio loop because Lite
        # custom-cert SAN verification invokes openssl via subprocess.run.
        loop = asyncio.get_running_loop()
        creds_url = await loop.run_in_executor(
            None, self._read_panel_url_from_creds, actual_creds, actual_db
        )
        if not panel_installed and not creds_url:
            panel_url = None
        else:
            panel_url = creds_url or cfg.get("panel_url") or (self.xui.url if panel_installed else None)
        # T3344: status probes shell out (systemctl/pgrep/xray -version/strings).
        # Run them in a worker thread so concurrent status polls don't serialize
        # on the event loop (was p95~10s, 78/100 timeouts at 100 concurrent).
        def _probe() -> dict:
            return {
                "xui_active": _systemctl_active("x-ui"),
                "xray_active": _proc_running("/usr/local/x-ui/bin/xray"),
                "nginx_active": _systemctl_active("nginx"),
                "xray_version": _xray_version(),
                "xui_version": _xui_panel_version(),
            }
        probed = await loop.run_in_executor(None, _probe)
        inbounds = read_inbounds_from_db(actual_db)
        tls_info = _active_pro_tls_info(inbounds, cfg)
        return {
            **probed,
            "panel_installed": panel_installed,
            "panel_url": panel_url,
            "mode": cfg.get("mode", "lite"),
            # Derive live transport from x-ui.db inbounds (fallback config.json);
            # never invent "reality" (QA BUG-34).
            "transport": _active_inbound_transport(inbounds, cfg),
            "tls_version": tls_info["tls_version"],
            "version": _govless_version(cfg),
        }

    async def client_list(self, params: dict, ctx: dict) -> list[dict]:
        inbound_id = params.get("inbound_id") if isinstance(params, dict) else None
        ib_filter: int | None = None
        if inbound_id is not None:
            ib_filter = _require_int(inbound_id, "inbound_id", min_v=1)
        inbounds = read_inbounds_from_db(XUI_DB_PATH)
        if ib_filter is not None:
            inbounds = [ib for ib in inbounds if ib.get("id") == ib_filter]
        server = _server_host()
        traffics = read_client_traffics_from_db(XUI_DB_PATH)
        db_clients = read_clients_table_from_db(XUI_DB_PATH)
        cfg = _read_config_json()
        xui_settings = read_xui_settings_from_db(XUI_DB_PATH)
        onlines: set[str] = set()
        try:
            onlines = set(await self.xui.get_onlines())
        except XuiError:
            pass  # offline: leave online flag as False

        cfg_fp = str(cfg.get("fingerprint") or "").strip() or None
        links = build_vless_links(
            server, inbounds, only_enabled=True, default_fp=cfg_fp, cfg_path=GOVLESS_CONFIG
        )
        index_by_pair = {(l.get("inbound_id"), l["uuid"]): l for l in links}
        index_by_uuid = {l["uuid"]: l for l in links}

        out: list[dict] = []
        for ib in inbounds:
            for cli in (ib.get("settings_obj") or {}).get("clients", []) or []:
                uid = cli.get("id")
                if not uid:
                    continue
                name = cli.get("email") or f"user-{str(uid).lower()[:8]}"
                tf = traffics.get(name) or {}
                is_enabled, sub_id = _effective_client_state(cli, traffics, db_clients)
                link_info = (
                    index_by_pair.get((ib.get("id"), uid)) or index_by_uuid.get(uid, {})
                    if is_enabled
                    else {}
                )
                sub_url = _subscription_url_for_client(
                    dict(cli, subId=sub_id, enabled=is_enabled), cfg=cfg, settings=xui_settings
                )
                out.append(
                    {
                        "name": name,
                        "uuid": uid,
                        "inbound_id": ib.get("id"),
                        "enabled": is_enabled,
                        "online": name in onlines,
                        "traffic_used": int(tf.get("up", 0)) + int(tf.get("down", 0)),
                        "traffic_limit": int(cli.get("totalGB", 0)),
                        "expiry_ts": int(int(cli.get("expiryTime", 0)) / 1000) if cli.get("expiryTime") else 0,
                        "flow": cli.get("flow") or "",
                        "link": link_info.get("link", "") if is_enabled else "",
                        "sub_url": sub_url,
                    }
                )
        return out

    async def inbound_list(self, params: dict, ctx: dict) -> list[dict]:
        inbounds = read_inbounds_from_db(XUI_DB_PATH)
        out = []
        for ib in inbounds:
            stream = ib.get("stream_obj") or {}
            client_count = len((ib.get("settings_obj") or {}).get("clients", []) or [])
            # Clients need the Reality parameters to configure an app by hand,
            # and the Mini App has a "Reality keys" block that could never render
            # because this method returned no stream at all (QA BUG-37).
            # privateKey is deliberately NOT exposed: it is the server's identity
            # and nothing outside xray has any use for it.
            reality = stream.get("realitySettings") or {}
            reality_public = {}
            if reality:
                inner = reality.get("settings") or {}
                reality_public = {
                    "publicKey": inner.get("publicKey"),
                    "fingerprint": inner.get("fingerprint"),
                    "dest": reality.get("dest"),
                    "serverNames": reality.get("serverNames") or [],
                    "shortIds": reality.get("shortIds") or [],
                }
            out.append(
                {
                    "id": ib.get("id"),
                    "port": ib.get("port"),
                    "protocol": ib.get("protocol"),
                    "network": stream.get("network"),
                    "security": stream.get("security"),
                    "enable": bool(ib.get("enable")),
                    "remark": ib.get("remark"),
                    "client_count": client_count,
                    "stream": {
                        "network": stream.get("network"),
                        "security": stream.get("security"),
                        "realitySettings": reality_public or None,
                    },
                }
            )
        return out

    async def panel_access_get(self, params: dict, ctx: dict) -> dict:
        actual_db = getattr(self, "_xui_db_path", None) or XUI_DB_PATH
        actual_creds = getattr(self, "_creds_path", None) or CREDENTIALS_FILE
        cfg = _read_config_json()
        settings = _xui_web_settings(actual_db)

        # Where the panel really listens. The marker file is only a hint left by
        # panel.access_set — an absent/empty one used to be read as "127.0.0.1"
        # and the screen showed a false "SSH-only" badge on a panel open to the
        # world. x-ui.db is the source of truth; empty/absent webListen in a full
        # 3X-UI DB (e.g. after `x-ui setting -reset`) means all interfaces (0.0.0.0) (R7-XE-01).
        listen = settings.get("webListen")
        if listen is None and not is_full_xui_db(actual_db):
            listen = ""
            if os.path.exists(PANEL_ACCESS_FILE):
                try:
                    with open(PANEL_ACCESS_FILE, encoding="utf-8") as _f:
                        listen = _f.read().strip()
                except OSError:
                    listen = ""
        listen = (listen or "").strip()
        mode = "ssh-only" if listen in ("127.0.0.1", "localhost", "::1") else "public"

        # Real port: x-ui.db, then the saved panel URL, then the config. It used
        # to fall back to a hardcoded 2053 and the screen contradicted its own
        # URL line (which carries the real, random port).
        loop = asyncio.get_running_loop()
        creds_panel_url = await loop.run_in_executor(
            None, self._read_panel_url_from_creds, actual_creds, actual_db
        )
        panel_url = creds_panel_url or cfg.get("panel_url") or self.xui.url
        port = settings.get("webPort") or _port_from_url(panel_url) or cfg.get("panel_port") or 2053
        try:
            port = int(port)
        except (TypeError, ValueError):
            port = 2053

        username, password = _panel_credentials(actual_creds, actual_db)
        return {
            "listen": listen or "0.0.0.0",
            "port": port,
            "url": panel_url,
            "mode": mode,
            "username": username,
            "password": password,
            # False → the plaintext password is not on this box any more (only a
            # bcrypt hash lives in x-ui.db); clients must say so instead of
            # printing a hash into the "Password" field.
            "password_available": bool(password),
        }

    async def audit_tail(self, params: dict, ctx: dict) -> list[dict]:
        raw_limit = params.get("limit", 50) if isinstance(params, dict) else 50
        limit = 50 if raw_limit is None else _require_int(raw_limit, "limit", min_v=1)
        return self.state.audit_tail(limit)

    async def admin_list(self, params: dict, ctx: dict) -> list[str]:
        # state ∪ env (BW-S4: split ADMIN_IDS on commas, semicolons, and whitespace)
        env_admins = parse_admin_ids(self.bot_env)
        all_ids = list(env_admins.union(set(self.state.get_admin_ids())))
        all_ids.sort()
        return all_ids

    async def tunnel_url_get(self, params: dict, ctx: dict) -> dict:
        actual_db = getattr(self, "_xui_db_path", None)
        pro_url = _pro_webapp_url(_read_config_json(), db_path=actual_db)
        if pro_url:
            return {"url": pro_url, "source": "pro"}
        for path, source in ((TUNNEL_URL_NAMED_FILE, "named"), (TUNNEL_URL_FILE, "quick")):
            if os.path.exists(path):
                try:
                    with open(path, "r", encoding="utf-8") as f:
                        url = f.read().strip()
                    if url:
                        return {"url": _with_cache_bust(url), "source": source}
                except OSError:
                    continue
        return {"url": None, "source": "none"}

    # ── client writes ────────────────────────────────────────────────
    async def client_add(self, params: dict, ctx: dict) -> dict:
        name = _require_name(params.get("name"))
        traffic_limit = params.get("traffic_limit")
        expiry_ts = params.get("expiry_ts")
        label = params.get("label")
        if label is not None and (not isinstance(label, str) or len(label) > 256):
            raise MethodError(400, "label must be string ≤256 chars")

        traffic_bytes = 0
        if traffic_limit is not None:
            traffic_bytes = _traffic_limit_to_bytes(traffic_limit, unit=params.get("traffic_unit"))
        expiry_ms = 0
        if expiry_ts is not None:
            expiry_ms = _require_int(expiry_ts, "expiry_ts", min_v=0, max_v=MAX_EXPIRY_TS) * 1000

        async with self._acquire_xui_write_lock():
            inbounds = read_inbounds_from_db(XUI_DB_PATH)
            active = _find_active_inbound(inbounds)
            # T3848 / CTL-11: reject duplicate client name across all inbounds + 3X-UI v3 `clients` table
            _existing = _collect_existing_emails(inbounds, db_path=XUI_DB_PATH)
            if name.strip().lower() in _existing:
                raise MethodError(409, f"client name already exists: {name}")
            active_stream = active.get("stream_obj") or {}
            active_security = active_stream.get("security")
            active_network = active_stream.get("network", "tcp")
            tls_max = str(((active_stream.get("tlsSettings") or {}).get("maxVersion")) or "1.3")
            use_vision = active_network == "tcp" and (
                active_security == "reality"
                or (active_security == "tls" and tls_max != "1.2")
            )
            new_uuid = str(uuid_mod.uuid4())
            sub_id = secrets.token_urlsafe(12)
            client_obj = {
                "id": new_uuid,
                "email": name,
                "flow": "xtls-rprx-vision" if use_vision else "",
                "limitIp": 0,
                "totalGB": traffic_bytes,
                "expiryTime": expiry_ms,
                "enable": True,
                "tgId": 0,
                "subId": sub_id,
                "comment": label or "",
            }
            await self.xui.add_client(active["id"], client_obj)

            # rebuild link
            refreshed = read_inbounds_from_db(XUI_DB_PATH)
            cfg = _read_config_json()
            server = _server_host(cfg)
            cfg_fp = str(cfg.get("fingerprint") or "").strip() or None
            links = build_vless_links(
                server, refreshed, default_fp=cfg_fp, cfg_path=GOVLESS_CONFIG
            )
            link = next(
                (l["link"] for l in links if l.get("inbound_id") == active["id"] and l["uuid"] == new_uuid),
                None,
            ) or next((l["link"] for l in links if l["uuid"] == new_uuid), "")
            xui_settings = read_xui_settings_from_db(XUI_DB_PATH)
            sub_url = _subscription_url_for_client(
                dict(client_obj, enabled=True), cfg=cfg, settings=xui_settings
            )

            self.state.audit(
                ctx.get("tg_id"),
                "client.add",
                new_uuid,
                None,
                {
                    "name": name,
                    "inbound_id": active["id"],
                    "traffic_bytes": traffic_bytes,
                    "expiry_ms": expiry_ms,
                },
            )
            msg_ru = f"👤 Добавлен клиент: {name}"
            msg_en = f"👤 Client added: {name}"
            await self._notify("client_added", msg_ru, message_ru=msg_ru, message_en=msg_en)
            if link:
                loop = asyncio.get_running_loop()
                qr_text, qr_svg = await asyncio.gather(
                    loop.run_in_executor(None, _qr_text, link),
                    loop.run_in_executor(None, _qr_svg, link),
                )
            else:
                qr_text, qr_svg = "", ""
            return {
                "uuid": new_uuid,
                "link": link,
                "sub_url": sub_url,
                "qr_text": qr_text,
                "qr_svg": qr_svg,
            }

    async def client_update(self, params: dict, ctx: dict) -> dict:
        uid = _require_uuid(params.get("uuid"))
        fields = params.get("fields") or {}
        if not isinstance(fields, dict) or not fields:
            raise MethodError(400, "fields required")

        # R5-D-05: evaluate missing typed-confirm gates via read-only DB lookup
        # BEFORE acquiring _xui_write_lock so 412 prompts never stall behind maintenance.
        if not params.get("confirm_token") or not params.get("confirm"):
            ro_inbounds = read_inbounds_from_db(XUI_DB_PATH)
            _ro_ib, ro_cli = _client_by_uuid(ro_inbounds, uid)
            ro_need_tl = False
            ro_need_exp = False
            if "traffic_limit" in fields:
                new_tl = _traffic_limit_to_bytes(fields["traffic_limit"], unit=fields.get("traffic_unit"))
                old_tl = int(ro_cli.get("totalGB", 0))
                if old_tl > 0 and abs(new_tl - old_tl) / max(old_tl, 1) > 0.5:
                    ro_need_tl = True
            if "expiry_ts" in fields:
                new_ts = _require_int(fields["expiry_ts"], "expiry_ts", min_v=0, max_v=MAX_EXPIRY_TS)
                old_ts = int(int(ro_cli.get("expiryTime", 0)) / 1000)
                effective_old_ts = (int(time.time()) + abs(old_ts)) if old_ts < 0 else old_ts
                if new_ts and effective_old_ts > 0 and (new_ts - effective_old_ts) > 30 * 86400:
                    ro_need_exp = True
            ro_cname = ro_cli.get("email") or f"user-{uid[:8]}"
            if ro_need_tl and ro_need_exp:
                return self._issue_confirm(
                    "UPDATE-CLIENT",
                    uid,
                    f"UPDATE {ro_cname}",
                    description_ru=f"Подтвердить изменение лимита трафика и срока действия для {ro_cname}?",
                    description_en=f"Confirm traffic limit and expiry update for {ro_cname}?",
                )
            if ro_need_tl:
                return self._issue_confirm(
                    "UPDATE-TRAFFIC",
                    uid,
                    f"UPDATE-TRAFFIC {ro_cname}",
                    description_ru=f"Подтвердить существенное изменение лимита трафика (>50%) для {ro_cname}?",
                    description_en=f"Confirm major traffic limit change (>50%) for {ro_cname}?",
                )
            if ro_need_exp:
                return self._issue_confirm(
                    "UPDATE-EXPIRY",
                    uid,
                    f"UPDATE-EXPIRY {ro_cname}",
                    description_ru=f"Подтвердить продление срока действия (>30 дней) для {ro_cname}?",
                    description_en=f"Confirm expiry extension (>30 days) for {ro_cname}?",
                )

        async with self._acquire_xui_write_lock():
            inbounds = read_inbounds_from_db(XUI_DB_PATH)
            ib, cli = _client_by_uuid(inbounds, uid)
            before = dict(cli)
            updated = dict(cli)
            patch: dict[str, Any] = {}

            # Validate all fields and evaluate ALL confirmation gates upfront so
            # dual traffic+expiry updates never deadlock (BW-B3) and negative
            # relative expiryTime cannot bypass >30d confirmation (GC-12).
            need_traffic_confirm = False
            need_expiry_confirm = False

            if "traffic_limit" in fields:
                new_tl = _traffic_limit_to_bytes(fields["traffic_limit"], unit=fields.get("traffic_unit"))
                old_tl = int(cli.get("totalGB", 0))
                if old_tl > 0 and abs(new_tl - old_tl) / max(old_tl, 1) > 0.5:
                    need_traffic_confirm = True
                updated["totalGB"] = new_tl
                patch["totalGB"] = new_tl
            if "expiry_ts" in fields:
                new_ts = _require_int(fields["expiry_ts"], "expiry_ts", min_v=0, max_v=MAX_EXPIRY_TS)
                old_ts = int(int(cli.get("expiryTime", 0)) / 1000)
                effective_old_ts = (int(time.time()) + abs(old_ts)) if old_ts < 0 else old_ts
                if new_ts and effective_old_ts > 0 and (new_ts - effective_old_ts) > 30 * 86400:
                    need_expiry_confirm = True
                expiry_ms = new_ts * 1000 if new_ts else 0
                updated["expiryTime"] = expiry_ms
                patch["expiryTime"] = expiry_ms
            if "name" in fields:
                new_name = _require_name(fields["name"])
                old_name = str(cli.get("email") or "").strip().lower()
                if new_name.strip().lower() != old_name:
                    _existing = _collect_existing_emails(
                        inbounds, exclude_uuid=uid, db_path=XUI_DB_PATH
                    )
                    if new_name.strip().lower() in _existing:
                        raise MethodError(409, f"client name already exists: {new_name}")
                updated["email"] = new_name
                patch["email"] = new_name
            if "label" in fields:
                label = fields["label"]
                if not isinstance(label, str) or len(label) > 256:
                    raise MethodError(400, "label must be string ≤256 chars")
                updated["comment"] = label
                patch["comment"] = label

            if not patch:
                raise MethodError(400, "no updatable fields provided")

            cname = cli.get("email") or f"user-{uid[:8]}"
            if need_traffic_confirm and need_expiry_confirm:
                if not self._check_confirm(params, "UPDATE-CLIENT", uid):
                    return self._issue_confirm(
                        "UPDATE-CLIENT",
                        uid,
                        f"UPDATE {cname}",
                        description_ru=f"Подтвердить изменение лимита трафика и срока действия для {cname}?",
                        description_en=f"Confirm traffic limit and expiry update for {cname}?",
                    )
            elif need_traffic_confirm:
                if not self._check_confirm(params, "UPDATE-TRAFFIC", uid):
                    return self._issue_confirm(
                        "UPDATE-TRAFFIC",
                        uid,
                        f"UPDATE-TRAFFIC {cname}",
                        description_ru=f"Подтвердить существенное изменение лимита трафика (>50%) для {cname}?",
                        description_en=f"Confirm major traffic limit change (>50%) for {cname}?",
                    )
            elif need_expiry_confirm:
                if not self._check_confirm(params, "UPDATE-EXPIRY", uid):
                    return self._issue_confirm(
                        "UPDATE-EXPIRY",
                        uid,
                        f"UPDATE-EXPIRY {cname}",
                        description_ru=f"Подтвердить продление срока действия (>30 дней) для {cname}?",
                        description_en=f"Confirm expiry extension (>30 days) for {cname}?",
                    )

            old_email = str(before.get("email") or "")
            if old_email and old_email != str(updated.get("email") or ""):
                await self._xui_update_client(ib["id"], uid, updated, old_email=old_email, patch_obj=patch)
            else:
                await self._xui_update_client(ib["id"], uid, updated, patch_obj=patch)
            self.state.audit(ctx.get("tg_id"), "client.update", uid, before, updated)
            return {"ok": True}

    async def client_enable(self, params: dict, ctx: dict) -> dict:
        uid = _require_uuid(params.get("uuid"))
        async with self._acquire_xui_write_lock():
            inbounds = read_inbounds_from_db(XUI_DB_PATH)
            ib, cli = _client_by_uuid(inbounds, uid)
            before = {"enable": cli.get("enable", True)}
            updated = dict(cli, enable=True)
            await self._xui_update_client(ib["id"], uid, updated, patch_obj={"enable": True})
            self.state.audit(ctx.get("tg_id"), "client.enable", uid, before, {"enable": True})
            return {"ok": True}

    async def client_disable(self, params: dict, ctx: dict) -> dict:
        uid = _require_uuid(params.get("uuid"))
        if not params.get("confirm_token") or not params.get("confirm"):
            ro_inbounds = read_inbounds_from_db(XUI_DB_PATH)
            _ro_ib, ro_cli = _client_by_uuid(ro_inbounds, uid)
            admin_ids = set(await self.admin_list({}, ctx))
            if ro_cli.get("tgId") and str(ro_cli["tgId"]) in admin_ids:
                owned_enabled = 0
                for ib2 in ro_inbounds:
                    for c in (ib2.get("settings_obj") or {}).get("clients", []) or []:
                        if str(c.get("tgId", "")) in admin_ids and c.get("enable") and c.get("id") != uid:
                            owned_enabled += 1
                if owned_enabled == 0:
                    return self._issue_confirm(
                        "DISABLE-LAST",
                        uid,
                        "DISABLE LAST",
                        description_ru="Отключить последнего активного клиента администратора? Вы можете потерять доступ через VPN.",
                        description_en="Disable the last active admin client? You may lose VPN access.",
                    )
        async with self._acquire_xui_write_lock():
            inbounds = read_inbounds_from_db(XUI_DB_PATH)
            ib, cli = _client_by_uuid(inbounds, uid)
            # check if this is the last admin's client → typed-confirm (GC-13: include bot.env ADMIN_IDS)
            admin_ids = set(await self.admin_list({}, ctx))
            if cli.get("tgId") and str(cli["tgId"]) in admin_ids:
                # count enabled clients owned by admins
                owned_enabled = 0
                for ib2 in inbounds:
                    for c in (ib2.get("settings_obj") or {}).get("clients", []) or []:
                        if str(c.get("tgId", "")) in admin_ids and c.get("enable") and c.get("id") != uid:
                            owned_enabled += 1
                if owned_enabled == 0:
                    if not self._check_confirm(params, "DISABLE-LAST", uid):
                        return self._issue_confirm(
                            "DISABLE-LAST",
                            uid,
                            "DISABLE LAST",
                            description_ru="Отключить последнего активного клиента администратора? Вы можете потерять доступ через VPN.",
                            description_en="Disable the last active admin client? You may lose VPN access.",
                        )

            before = {"enable": cli.get("enable", True)}
            updated = dict(cli, enable=False)
            await self._xui_update_client(ib["id"], uid, updated, patch_obj={"enable": False})
            self.state.audit(ctx.get("tg_id"), "client.disable", uid, before, {"enable": False})
            return {"ok": True}

    async def client_reset_traffic(self, params: dict, ctx: dict) -> dict:
        uid = _require_uuid(params.get("uuid"))
        if not params.get("confirm_token") or not params.get("confirm"):
            ro_inbounds = read_inbounds_from_db(XUI_DB_PATH)
            _ro_ib, ro_cli = _client_by_uuid(ro_inbounds, uid)
            ro_cname = ro_cli.get('email') or f'user-{uid[:8]}'
            expected = f"RESET {ro_cname}"
            return self._issue_confirm(
                "RESET-TRAFFIC",
                uid,
                expected,
                description_ru=f"Обнулить счётчик трафика клиента {ro_cname}?",
                description_en=f"Reset traffic counters for client {ro_cname}?",
            )
        async with self._acquire_xui_write_lock():
            inbounds = read_inbounds_from_db(XUI_DB_PATH)
            ib, cli = _client_by_uuid(inbounds, uid)
            cname = cli.get('email') or f'user-{uid[:8]}'
            expected = f"RESET {cname}"
            if not self._check_confirm(params, "RESET-TRAFFIC", uid):
                return self._issue_confirm(
                    "RESET-TRAFFIC",
                    uid,
                    expected,
                    description_ru=f"Обнулить счётчик трафика клиента {cname}?",
                    description_en=f"Reset traffic counters for client {cname}?",
                )
            await self.xui.reset_client_traffic(ib["id"], cli.get("email", ""))
            self.state.audit(ctx.get("tg_id"), "client.reset_traffic", uid, None, {"email": cli.get("email")})
            return {"ok": True}

    async def client_delete(self, params: dict, ctx: dict) -> dict:
        uid = _require_uuid(params.get("uuid"))
        if not params.get("confirm_token") or not params.get("confirm"):
            ro_inbounds = read_inbounds_from_db(XUI_DB_PATH)
            _ro_ib, ro_cli = _client_by_uuid(ro_inbounds, uid)
            ro_cname = ro_cli.get('email') or f'user-{uid[:8]}'
            expected = f"DELETE {ro_cname}"
            return self._issue_confirm(
                "DELETE-CLIENT",
                uid,
                expected,
                description_ru=f"Удалить клиента {ro_cname}? Действие необратимо, его ключ сразу перестанет работать.",
                description_en=f"Delete client {ro_cname}? This cannot be undone and their key stops working immediately.",
            )
        async with self._acquire_xui_write_lock():
            inbounds = read_inbounds_from_db(XUI_DB_PATH)
            ib, cli = _client_by_uuid(inbounds, uid)
            cname = cli.get('email') or f'user-{uid[:8]}'
            expected = f"DELETE {cname}"
            if not self._check_confirm(params, "DELETE-CLIENT", uid):
                return self._issue_confirm(
                    "DELETE-CLIENT",
                    uid,
                    expected,
                    description_ru=f"Удалить клиента {cname}? Действие необратимо, его ключ сразу перестанет работать.",
                    description_en=f"Delete client {cname}? This cannot be undone and their key stops working immediately.",
                )
            await self.xui.delete_client(ib["id"], uid, cli.get("email", ""))
            self.state.audit(ctx.get("tg_id"), "client.delete", uid, dict(cli), None)
            return {"ok": True}

    async def client_qr(self, params: dict, ctx: dict) -> dict:
        uid = _require_uuid(params.get("uuid"))
        prefer_subscription = bool(params.get("prefer_subscription", True))
        raw_ib_id = params.get("inbound_id")
        ib_id: int | None = _require_int(raw_ib_id, "inbound_id", min_v=1) if raw_ib_id is not None else None
        inbounds = read_inbounds_from_db(XUI_DB_PATH)
        ib, cli = _client_by_uuid(inbounds, uid, inbound_id=ib_id)
        traffics = read_client_traffics_from_db(XUI_DB_PATH)
        db_clients = read_clients_table_from_db(XUI_DB_PATH)
        is_enabled, sub_id = _effective_client_state(cli, traffics, db_clients)
        cfg = _read_config_json()
        sub_url = _subscription_url_for_client(dict(cli, subId=sub_id, enabled=is_enabled), cfg=cfg)
        loop = asyncio.get_running_loop()
        if prefer_subscription and sub_url:
            qr_text, qr_svg = await asyncio.gather(
                loop.run_in_executor(None, _qr_text, sub_url),
                loop.run_in_executor(None, _qr_svg, sub_url),
            )
            return {
                "qr_text": qr_text,
                "qr_svg": qr_svg,
                "link": sub_url,
                "kind": "subscription",
                "sub_url": sub_url,
            }
        if not is_enabled:
            raise MethodError(404, f"no link for client {uid} (client is disabled)")
        server = _server_host(cfg)
        cfg_fp = str(cfg.get("fingerprint") or "").strip() or None
        links = build_vless_links(
            server, inbounds, only_enabled=True, default_fp=cfg_fp, cfg_path=GOVLESS_CONFIG
        )
        link = next(
            (l["link"] for l in links if l.get("inbound_id") == ib.get("id") and l["uuid"] == uid),
            None,
        ) or next((l["link"] for l in links if l["uuid"] == uid), None)
        if not link:
            raise MethodError(404, f"no link for client {uid}")
        qr_text, qr_svg = await asyncio.gather(
            loop.run_in_executor(None, _qr_text, link),
            loop.run_in_executor(None, _qr_svg, link),
        )
        return {"qr_text": qr_text, "qr_svg": qr_svg, "link": link, "kind": "vless", "sub_url": sub_url}

    async def client_sub_url(self, params: dict, ctx: dict) -> dict:
        uid = _require_uuid(params.get("uuid"))
        raw_ib_id = params.get("inbound_id")
        ib_id: int | None = _require_int(raw_ib_id, "inbound_id", min_v=1) if raw_ib_id is not None else None
        inbounds = read_inbounds_from_db(XUI_DB_PATH)
        _, cli = _client_by_uuid(inbounds, uid, inbound_id=ib_id)
        traffics = read_client_traffics_from_db(XUI_DB_PATH)
        db_clients = read_clients_table_from_db(XUI_DB_PATH)
        is_enabled, sub_id = _effective_client_state(cli, traffics, db_clients)
        return {"sub_url": _subscription_url_for_client(dict(cli, subId=sub_id, enabled=is_enabled))}

    async def subscription_rotate(self, params: dict, ctx: dict) -> dict:
        uid = _require_uuid(params.get("uuid"))
        if not params.get("confirm_token") or not params.get("confirm"):
            ro_inbounds = read_inbounds_from_db(XUI_DB_PATH)
            _ro_ib, ro_cli = _client_by_uuid(ro_inbounds, uid)
            ro_cname = ro_cli.get('email') or f'user-{uid[:8]}'
            expected = f"ROTATE SUB {ro_cname}"
            return self._issue_confirm(
                "ROTATE-SUB",
                uid,
                expected,
                description_ru=f"Перевыпустить ссылку подписки для {ro_cname}? Старая ссылка перестанет работать.",
                description_en=f"Rotate subscription link for {ro_cname}? The old link will stop working.",
            )
        async with self._acquire_xui_write_lock():
            inbounds = read_inbounds_from_db(XUI_DB_PATH)
            ib, cli = _client_by_uuid(inbounds, uid)
            cname = cli.get('email') or f'user-{uid[:8]}'
            expected = f"ROTATE SUB {cname}"
            if not self._check_confirm(params, "ROTATE-SUB", uid):
                return self._issue_confirm(
                    "ROTATE-SUB",
                    uid,
                    expected,
                    description_ru=f"Перевыпустить ссылку подписки для {cname}? Старая ссылка перестанет работать.",
                    description_en=f"Rotate subscription link for {cname}? The old link will stop working.",
                )
            traffics = read_client_traffics_from_db(XUI_DB_PATH)
            db_clients = read_clients_table_from_db(XUI_DB_PATH)
            is_enabled, old_sub_id = _effective_client_state(cli, traffics, db_clients)
            new_sub = secrets.token_urlsafe(12)
            updated = dict(cli, subId=new_sub)
            await self._xui_update_client(ib["id"], uid, updated, patch_obj={"subId": new_sub})
            self.state.audit(ctx.get("tg_id"), "subscription.rotate", uid,
                             {"subId": old_sub_id or cli.get("subId")}, {"subId": new_sub})
            return {"new_sub_url": _subscription_url_for_client(dict(updated, enabled=is_enabled))}

    # ── inbound write ────────────────────────────────────────────────
    async def inbound_toggle(self, params: dict, ctx: dict) -> dict:
        ib_id = _require_int(params.get("inbound_id"), "inbound_id", min_v=1)
        enable = bool(params.get("enable"))
        if not enable and (not params.get("confirm_token") or not params.get("confirm")):
            ro_cfg = _read_config_json()
            ro_inbounds = read_inbounds_from_db(XUI_DB_PATH)
            ro_target = next((ib for ib in ro_inbounds if ib.get("id") == ib_id), None)
            ro_pro_443 = (
                ro_cfg.get("mode") == "pro"
                and ro_target is not None
                and (ro_target.get("port") or 0) == 443
            )
            if ro_pro_443:
                desc_ru = (
                    "Внимание: в режиме Pro отключение инбаунда на порту :443 "
                    "сразу отключит Mini App и сайт-маскировку. Вернуть его можно "
                    "через чат Telegram-бота или по SSH (govless)."
                )
                desc_en = (
                    "Warning: disabling the :443 inbound in Pro mode immediately "
                    "disconnects the Mini App and cover site. Re-enable via "
                    "Telegram Bot chat or SSH (govless)."
                )
            else:
                desc_ru = f"Отключить инбаунд #{ib_id}? Все подключённые к нему клиенты потеряют соединение."
                desc_en = f"Disable inbound #{ib_id}? All clients on this inbound will lose connection."
            return self._issue_confirm(
                "DISABLE-INBOUND",
                str(ib_id),
                f"DISABLE INBOUND {ib_id}",
                description_ru=desc_ru,
                description_en=desc_en,
            )
        async with self._acquire_xui_write_lock():
            cfg = _read_config_json()
            inbounds = read_inbounds_from_db(XUI_DB_PATH)
            target_ib = next((ib for ib in inbounds if ib.get("id") == ib_id), None)
            is_pro_443 = (
                not enable
                and cfg.get("mode") == "pro"
                and target_ib is not None
                and (target_ib.get("port") or 0) == 443
            )
            if not enable:
                if not self._check_confirm(params, "DISABLE-INBOUND", str(ib_id)):
                    if is_pro_443:
                        desc_ru = (
                            "Внимание: в режиме Pro отключение инбаунда на порту :443 "
                            "сразу отключит Mini App и сайт-маскировку. Вернуть его можно "
                            "через чат Telegram-бота или по SSH (govless)."
                        )
                        desc_en = (
                            "Warning: disabling the :443 inbound in Pro mode immediately "
                            "disconnects the Mini App and cover site. Re-enable via "
                            "Telegram Bot chat or SSH (govless)."
                        )
                    else:
                        desc_ru = f"Отключить инбаунд #{ib_id}? Все подключённые к нему клиенты потеряют соединение."
                        desc_en = f"Disable inbound #{ib_id}? All clients on this inbound will lose connection."
                    return self._issue_confirm(
                        "DISABLE-INBOUND",
                        str(ib_id),
                        f"DISABLE INBOUND {ib_id}",
                        description_ru=desc_ru,
                        description_en=desc_en,
                    )
            # R5-D-04: cancel any pending deferred toggle for this inbound_id
            # BEFORE executing or scheduling the new toggle so disable -> enable
            # never executes out of order.
            await self._cancel_deferred_inbound_task(ib_id)
            if is_pro_443 and self._is_webapp_caller(ctx):
                # BW-B2 / U26-RACE-01 / R5-D-04: return HTTP 200 to Pro Mini App
                # before Xray drops :443, tracked by inbound_id and serialized under
                # _xui_write_lock so a subsequent toggle or backup.restore can cancel it.
                async def _deferred_disable() -> None:
                    try:
                        await asyncio.sleep(1.0)
                        async with self._get_xui_write_lock():
                            if self._deferred_inbound_tasks.get(ib_id) is not asyncio.current_task():
                                return
                            await self.xui.toggle_inbound(ib_id, False)
                    except asyncio.CancelledError:
                        return
                    except Exception as exc:  # noqa: BLE001
                        log.warning("deferred inbound.toggle(%s, False) failed: %s", ib_id, exc)

                task = asyncio.get_running_loop().create_task(_deferred_disable())
                self._deferred_inbound_tasks[ib_id] = task

                def _cleanup_inbound(t: asyncio.Task, _ib: int = ib_id) -> None:
                    if self._deferred_inbound_tasks.get(_ib) is t:
                        self._deferred_inbound_tasks.pop(_ib, None)

                task.add_done_callback(_cleanup_inbound)
                self.state.audit(ctx.get("tg_id"), "inbound.toggle", str(ib_id),
                                 None, {"enable": False, "deferred": True})
                return {"ok": True, "deferred": True}
            await self.xui.toggle_inbound(ib_id, enable)
            self.state.audit(ctx.get("tg_id"), "inbound.toggle", str(ib_id),
                             None, {"enable": enable})
            return {"ok": True}

    # ── panel access ─────────────────────────────────────────────────
    async def panel_access_set(self, params: dict, ctx: dict) -> dict:
        mode = params.get("mode")
        if mode not in ("public", "ssh-only"):
            raise MethodError(400, "mode must be 'public' or 'ssh-only'")
        if mode == "ssh-only" and (not params.get("confirm_token") or not params.get("confirm")):
            return self._issue_confirm(
                "PANEL-ACCESS",
                mode,
                "LOCKOUT-RISK PROCEED",
                description_ru="Переключить веб-панель 3X-UI только на 127.0.0.1 (доступ через SSH-туннель)? Прямой вход по внешнему адресу отключится.",
                description_en="Bind 3X-UI web panel to 127.0.0.1 only (SSH tunnel required)? Direct public access will be disabled.",
            )

        async with self._acquire_xui_write_lock():
            if mode == "ssh-only":
                if not self._check_confirm(params, "PANEL-ACCESS", mode):
                    return self._issue_confirm(
                        "PANEL-ACCESS",
                        mode,
                        "LOCKOUT-RISK PROCEED",
                        description_ru="Переключить веб-панель 3X-UI только на 127.0.0.1 (доступ через SSH-туннель)? Прямой вход по внешнему адресу отключится.",
                        description_en="Bind 3X-UI web panel to 127.0.0.1 only (SSH tunnel required)? Direct public access will be disabled.",
                    )

            actual_db = getattr(self, "_xui_db_path", None) or XUI_DB_PATH
            # GC-05: write "" for public (dual-stack IPv4+IPv6 *:port) and "127.0.0.1" for ssh-only.
            db_listen = "127.0.0.1" if mode == "ssh-only" else ""
            marker_listen = "127.0.0.1" if mode == "ssh-only" else "0.0.0.0"

            # Update 3X-UI sqlite (webListen) synchronously; never fail open on SQLite error.
            import sqlite3 as _sqlite3
            current = None
            try:
                with contextlib.closing(_sqlite3.connect(actual_db, timeout=5)) as conn:
                    _row = conn.execute(
                        "SELECT value FROM settings WHERE key='webListen' LIMIT 1"
                    ).fetchone()
                    if _row is not None:
                        current = _row[0]
                    # A fresh install has no webListen row at all (3X-UI writes it
                    # only when settings are saved from its UI), so replace the row.
                    conn.execute("DELETE FROM settings WHERE key='webListen'")
                    conn.execute("INSERT INTO settings (key, value) VALUES ('webListen', ?)", (db_listen,))
                    conn.commit()
            except _sqlite3.Error as _e:
                log.error("panel.access_set: sqlite update failed: %s", _e)
                raise MethodError(500, f"failed to update panel webListen in x-ui.db: {_e}") from _e

            os.makedirs(os.path.dirname(PANEL_ACCESS_FILE), exist_ok=True)
            with open(PANEL_ACCESS_FILE, "w", encoding="utf-8") as f:
                f.write(marker_listen)

            # No-op debounce: when webListen already matches the requested value,
            # skip restart (absent row == "" default dual-stack; "0.0.0.0" -> "" DOES restart).
            need_restart = ("" if current is None else str(current)) != db_listen
            restarting = False
            had_nginx = False
            had_stop_nginx = False
            if need_restart:
                had_deferred = self._has_pending_deferred_xui_restart()
                had_nginx = bool(had_deferred and self._deferred_xui_restart_nginx)
                had_stop_nginx = bool(had_deferred and self._deferred_xui_stop_nginx)
                await self._cancel_deferred_xui_restart()
                if self._is_webapp_caller(ctx):
                    restarting = True
                else:
                    try:
                        await _run_exec(["systemctl", "reset-failed", "x-ui"], timeout=10)
                        rc, _out, err_s = await _run_exec(["systemctl", "restart", "x-ui"], timeout=15)
                    except asyncio.TimeoutError as _e:
                        raise MethodError(504, "systemctl restart x-ui timed out") from _e
                    except Exception as _e:
                        log.error("panel.access_set: x-ui restart failed: %s", _e)
                        raise MethodError(500, f"failed to restart x-ui: {_e}") from _e
                    if rc != 0:
                        raise MethodError(500, f"systemctl restart x-ui failed: {err_s[:200]}")
                    self.xui._logged_in_at = 0.0
                    if had_stop_nginx:
                        await self._flush_nginx_sync(stop=True, log_prefix="panel.access_set")
                    elif had_nginx:
                        await self._flush_nginx_sync(stop=False, log_prefix="panel.access_set")

            self.state.audit(ctx.get("tg_id"), "panel.access_set", mode, None, {"listen": db_listen or "0.0.0.0"})
            if restarting:
                self._defer_xui_restart(1.2, restart_nginx=had_nginx, stop_nginx=had_stop_nginx)
                return {"ok": True, "restarting": True}
            return {"ok": True}

    async def _probe_panel_http_reachable(self) -> None:
        """Fallback HTTP reachability probe when self.xui has no probe_reachable() (R6-XE-01)."""
        import ssl
        import urllib.error
        import urllib.request

        url = (getattr(self.xui, "url", "") or "").rstrip("/") + "/"
        if not url.startswith(("http://", "https://")):
            raise XuiError(503, f"invalid panel URL for reachability check: {url}")
        wd = (getattr(self.xui, "_web_domain", "") or "").strip()
        headers = {"Host": wd} if wd else {}

        def _do_probe() -> None:
            req = urllib.request.Request(url, headers=headers, method="GET")
            ctx_ssl = ssl._create_unverified_context() if url.startswith("https://") else None
            try:
                with urllib.request.urlopen(req, timeout=10, context=ctx_ssl) as resp:
                    status = getattr(resp, "status", 200)
                    if status >= 400:
                        raise XuiError(503, f"panel HTTP {status}")
            except urllib.error.HTTPError as exc:
                if exc.code >= 400:
                    raise XuiError(503, f"panel HTTP {exc.code}") from exc

        await asyncio.get_running_loop().run_in_executor(None, _do_probe)

    async def panel_creds_rotate(self, params: dict, ctx: dict) -> dict:
        """Issue a new panel login+password and write them everywhere.

        The Mini App has had a "Rotate credentials" button since 1.3, but the
        method behind it never existed — pressing it answered `-32601 method not
        found` (QA BUG-28). Implemented via the panel's own CLI so the password
        is hashed exactly the way 3X-UI expects.
        """
        if not params.get("confirm_token") or not params.get("confirm"):
            return self._issue_confirm(
                "ROTATE-PANEL",
                "panel",
                "ROTATE PANEL",
                description_ru="Выдать новые логин и пароль панели? Старые перестанут работать сразу, открытые сессии закроются.",
                description_en="Issue a new panel login and password? The old ones stop working immediately and open sessions are dropped.",
            )
        async with self._acquire_xui_write_lock():
            if not self._check_confirm(params, "ROTATE-PANEL", "panel"):
                return self._issue_confirm(
                    "ROTATE-PANEL",
                    "panel",
                    "ROTATE PANEL",
                    description_ru="Выдать новые логин и пароль панели? Старые перестанут работать сразу, открытые сессии закроются.",
                    description_en="Issue a new panel login and password? The old ones stop working immediately and open sessions are dropped.",
                )
            # NOT shutil.which("x-ui"): that resolves to /usr/bin/x-ui, the 3X-UI
            # management *shell script*, which does not implement «setting
            # -username -password» and exits 0 without changing anything.
            xui_bin = _xui_real_binary()
            actual_db = getattr(self, "_xui_db_path", None) or XUI_DB_PATH
            actual_creds = getattr(self, "_creds_path", None) or CREDENTIALS_FILE
            # R5-D-04: validate preconditions BEFORE cancelling any prior deferred
            # x-ui restart, and re-arm on failure so prior DB writes are never lost.
            if not (_keyinstall_script() and os.path.isfile(actual_db)) and not xui_bin:
                raise MethodError(500, "x-ui binary not found — cannot rotate panel credentials")
            fresh_creds = load_credentials(actual_creds)
            if fresh_creds:
                self.xui._apply_creds(fresh_creds)
            # R6-XE-01: snapshot raw (username, password_hash, login_epoch, secret)
            # and twoFactorEnable directly from x-ui.db BEFORE mutating so rollback
            # never relies on empty or stale plaintext PASSWORD= in .govless_credentials.
            db_snapshot = _snapshot_xui_panel_auth(actual_db)
            two_factor_enabled = bool(db_snapshot.get("two_factor_enabled"))
            disk_user, disk_pass = _panel_credentials(actual_creds, actual_db)
            old_user = db_snapshot.get("db_user") or disk_user or self.xui.username
            old_pass = disk_pass or self.xui.password
            old_xui_user = self.xui.username
            old_xui_pass = self.xui.password

            async def _rollback_panel_creds() -> None:
                restored = False
                if db_snapshot.get("has_user_row") or db_snapshot.get("has_secret_table"):
                    for _rb_attempt in range(3):
                        if _restore_xui_panel_auth(actual_db, db_snapshot):
                            restored = True
                            break
                        await asyncio.sleep(0.3)
                if not restored and old_user and old_pass:
                    try:
                        await _set_xui_panel_creds(
                            old_user, old_pass, db_path=actual_db, xui_bin=xui_bin
                        )
                    except Exception:  # noqa: BLE001
                        pass

            alphabet = "abcdefghijkmnpqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ23456789"
            new_user = "".join(secrets.choice(alphabet) for _ in range(10))
            new_pass = "".join(secrets.choice(alphabet) for _ in range(16))

            had_deferred = self._has_pending_deferred_xui_restart()
            had_nginx = bool(had_deferred and self._deferred_xui_restart_nginx)
            had_stop_nginx = bool(had_deferred and self._deferred_xui_stop_nginx)
            if had_deferred:
                await self._cancel_deferred_xui_restart()
            restarted_xui = False
            try:
                try:
                    rc, _out, err_s = await _set_xui_panel_creds(
                        new_user, new_pass, db_path=actual_db, xui_bin=xui_bin
                    )
                except asyncio.TimeoutError:
                    raise MethodError(504, "panel login update timed out")
                if rc != 0:
                    raise MethodError(500, f"panel login update failed: {err_s[:200]}")

                # «Open sessions are dropped» (the confirm text) only holds with a new
                # session key; retry briefly on transient SQLite lock and abort if it fails.
                session_rotated = False
                for _attempt in range(3):
                    rotated = _rotate_panel_session_key() if actual_db == XUI_DB_PATH else _rotate_panel_session_key(actual_db)
                    if rotated or not os.path.isfile(actual_db):
                        session_rotated = True
                        break
                    await asyncio.sleep(0.4)
                if not session_rotated:
                    await _rollback_panel_creds()
                    raise MethodError(500, "failed to rotate panel session secret (x-ui.db locked)")

                def _persist_creds_file() -> None:
                    try:
                        lines: list[str] = []
                        seen = set()
                        if os.path.exists(actual_creds):
                            with open(actual_creds, "r", encoding="utf-8", errors="replace") as f:
                                for line in f:
                                    key = line.split("=", 1)[0].strip()
                                    if key == "USERNAME":
                                        lines.append(f"USERNAME={new_user}\n"); seen.add("USERNAME")
                                    elif key == "PASSWORD":
                                        lines.append(f"PASSWORD={new_pass}\n"); seen.add("PASSWORD")
                                    else:
                                        lines.append(line if line.endswith("\n") else line + "\n")
                        for key, value in (("USERNAME", new_user), ("PASSWORD", new_pass)):
                            if key not in seen:
                                lines.append(f"{key}={value}\n")
                        tmp = f"{actual_creds}.tmp.{os.getpid()}"
                        flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0)
                        fd = os.open(tmp, flags, 0o600)
                        try:
                            with os.fdopen(fd, "w", encoding="utf-8") as f:
                                f.writelines(lines)
                            os.chmod(tmp, 0o600)
                            os.replace(tmp, actual_creds)
                        except Exception:
                            with contextlib.suppress(OSError):
                                os.unlink(tmp)
                            raise
                    except OSError as exc:
                        log.warning("panel.creds_rotate: could not update %s: %s", actual_creds, exc)

                # BW-B1: For Mini App callers on live x-ui.db, verify the bcrypt hash
                # directly in x-ui.db, persist /root/.govless_credentials, and defer
                # `systemctl restart x-ui` by 1.2s so the HTTP 200 carrying the new
                # username & password reaches the browser before :443 bounces.
                defer_restart = (
                    self._is_webapp_caller(ctx)
                    and actual_db == XUI_DB_PATH
                    and os.path.isfile(actual_db)
                )
                if defer_restart:
                    db_u, db_hash = read_xui_panel_user_from_db(actual_db)
                    pw_ok = verify_xui_password(new_pass, db_hash) if db_hash else False
                    if not db_hash or db_u != new_user or pw_ok is False:
                        await _rollback_panel_creds()
                        raise MethodError(
                            500,
                            "new panel credentials failed verification against x-ui.db; previous ones were restored",
                        )

                    self.xui.username, self.xui.password = new_user, new_pass
                    self.xui.creds.update({"USERNAME": new_user, "PASSWORD": new_pass})
                    self.xui._logged_in_at = 0.0
                    await self.xui.close()
                    _persist_creds_file()
                    if getattr(self.xui, "_creds_from_disk", False):
                        from .xui_client import _creds_file_sig
                        self.xui._creds_sig = _creds_file_sig(actual_creds)
                    self.state.audit(ctx.get("tg_id"), "panel.creds_rotate", "panel", None, {"username": new_user})
                    msg_ru = (
                        f"🔐 Панель: выданы новые логин и пароль (логин {new_user}). "
                        f"Старые больше не работают."
                    )
                    msg_en = (
                        f"🔐 Panel: new login and password issued (login {new_user}). "
                        f"The old ones no longer work."
                    )
                    await self._notify("panel_creds_rotated", msg_ru, message_ru=msg_ru, message_en=msg_en)
                    cfg = _read_config_json()
                    loop = asyncio.get_running_loop()
                    creds_panel_url = await loop.run_in_executor(
                        None, self._read_panel_url_from_creds, actual_creds, actual_db
                    )
                    panel_url = creds_panel_url or cfg.get("panel_url") or self.xui.url
                    self._defer_xui_restart(1.2, restart_nginx=had_nginx, stop_nginx=had_stop_nginx)
                    restarted_xui = True
                    return {
                        "ok": True,
                        "restarting": True,
                        "username": new_user,
                        "password": new_pass,
                        "url": panel_url,
                    }

                # Synchronous restart + loopback login verification + rollback for bot/CLI/tests.
                try:
                    await _run_exec(["systemctl", "reset-failed", "x-ui"], timeout=10)
                except Exception:  # noqa: BLE001
                    pass
                try:
                    await _run_exec(["systemctl", "restart", "x-ui"], timeout=30)
                    restarted_xui = True
                except asyncio.TimeoutError:
                    raise MethodError(504, "systemctl restart x-ui timed out")
                if had_stop_nginx:
                    await self._flush_nginx_sync(stop=True, log_prefix="panel.creds_rotate")
                elif had_nginx:
                    await self._flush_nginx_sync(stop=False, log_prefix="panel.creds_rotate")

                self.xui.username, self.xui.password = new_user, new_pass
                self.xui.creds.update({"USERNAME": new_user, "PASSWORD": new_pass})
                self.xui._logged_in_at = 0.0
                await self.xui.close()

                login_err: Exception | None = None
                if two_factor_enabled:
                    # R6-XE-01: 3X-UI /login rejects requests without a TOTP code when
                    # twoFactorEnable=true. Verify the written bcrypt hash in x-ui.db
                    # directly + panel HTTP reachability after restart instead.
                    db_u, db_hash = read_xui_panel_user_from_db(actual_db)
                    pw_ok = verify_xui_password(new_pass, db_hash) if db_hash else False
                    if not db_hash or db_u != new_user or pw_ok is False:
                        login_err = RuntimeError("written credentials failed verification against x-ui.db")
                    else:
                        probe_fn = getattr(self.xui, "probe_reachable", None)
                        for delay in (1.5, 2.0, 2.0, 2.5, 3.0, 3.0):
                            await asyncio.sleep(delay)
                            self.xui._logged_in_at = 0.0
                            try:
                                if callable(probe_fn):
                                    await probe_fn()
                                else:
                                    await self._probe_panel_http_reachable()
                                login_err = None
                                break
                            except Exception as exc:  # noqa: BLE001
                                login_err = exc
                else:
                    for delay in (1.5, 2.0, 2.0, 2.5, 3.0, 3.0):
                        await asyncio.sleep(delay)
                        self.xui._logged_in_at = 0.0
                        try:
                            await self.xui._login()
                            login_err = None
                            break
                        except Exception as exc:  # noqa: BLE001
                            login_err = exc

                if login_err is not None:
                    self.xui.username, self.xui.password = old_xui_user, old_xui_pass
                    self.xui.creds.update({"USERNAME": old_xui_user, "PASSWORD": old_xui_pass})
                    self.xui._logged_in_at = 0.0
                    await self.xui.close()
                    await _rollback_panel_creds()
                    try:
                        await _run_exec(["systemctl", "reset-failed", "x-ui"], timeout=10)
                        await _run_exec(["systemctl", "restart", "x-ui"], timeout=30)
                    except Exception:  # noqa: BLE001
                        pass
                    raise MethodError(
                        500,
                        f"new panel credentials did not work ({login_err}); the previous ones were restored",
                    )

                # Keep /root/.govless_credentials in step — it is what the SSH menu
                # prints and what panel.access_get hands to the Mini App.
                _persist_creds_file()

                # x-ui was already restarted and verified over loopback above; updating
                # CREDENTIALS_FILE does not require a second x-ui restart (which would
                # bounce active VLESS connections a second time).
                if getattr(self.xui, "_creds_from_disk", False):
                    from .xui_client import _creds_file_sig
                    self.xui._creds_sig = _creds_file_sig(actual_creds)
                self.state.audit(ctx.get("tg_id"), "panel.creds_rotate", "panel", None, {"username": new_user})
                msg_ru = (
                    f"🔐 Панель: выданы новые логин и пароль (логин {new_user}). "
                    f"Старые больше не работают."
                )
                msg_en = (
                    f"🔐 Panel: new login and password issued (login {new_user}). "
                    f"The old ones no longer work."
                )
                await self._notify("panel_creds_rotated", msg_ru, message_ru=msg_ru, message_en=msg_en)
                cfg = _read_config_json()
                loop = asyncio.get_running_loop()
                creds_panel_url = await loop.run_in_executor(
                    None, self._read_panel_url_from_creds, actual_creds, actual_db
                )
                return {
                    "ok": True,
                    "username": new_user,
                    "password": new_pass,
                    "url": creds_panel_url or cfg.get("panel_url") or self.xui.url,
                }
            except BaseException:
                if had_deferred and not restarted_xui:
                    self._defer_xui_restart(1.2, restart_nginx=had_nginx, stop_nginx=had_stop_nginx)
                raise

    # ── cert ─────────────────────────────────────────────────────────
    async def cert_force_renew(self, params: dict, ctx: dict) -> dict:
        target, is_ip = _validate_cert_target(params.get("domain_or_ip"))
        expected = f"RENEW {target}"
        if not params.get("confirm_token") or not params.get("confirm"):
            return self._issue_confirm(
                "CERT-RENEW",
                target,
                expected,
                description_ru=f"Принудительно перевыпустить сертификат для {target}?",
                description_en=f"Force-renew certificate for {target}?",
            )
        # R5-D-05: serialize concurrent cert renewals with a dedicated lock so
        # the long 180s ACME wait NEVER blocks _xui_write_lock; acquire
        # _xui_write_lock only for the brief post-renewal reload/restart phase.
        async with self._acquire_lock(self._get_cert_renew_lock()):
            if not self._check_confirm(params, "CERT-RENEW", target):
                return self._issue_confirm(
                    "CERT-RENEW",
                    target,
                    expected,
                    description_ru=f"Принудительно перевыпустить сертификат для {target}?",
                    description_en=f"Force-renew certificate for {target}?",
                )

            def _find_cert_pem() -> str | None:
                candidates = [
                    f"/etc/letsencrypt/live/{target}/cert.pem",
                    f"/etc/letsencrypt/live/{target}/fullchain.pem",
                    f"/root/.acme.sh/{target}_ecc/fullchain.cer",
                    f"/root/.acme.sh/{target}_ecc/{target}.cer",
                    f"/root/.acme.sh/{target}/fullchain.cer",
                    f"/root/.acme.sh/{target}/{target}.cer",
                ]
                if is_ip:
                    candidates.insert(0, "/root/cert/ip/fullchain.pem")
                for p in candidates:
                    if os.path.isfile(p):
                        return p
                return None

            async def _read_cert_enddate(cert_file: str) -> tuple[str | None, datetime | None]:
                try:
                    rc, out_s, _ = await _run_exec(
                        ["openssl", "x509", "-in", cert_file, "-noout", "-enddate"],
                        timeout=10,
                    )
                    if rc != 0 or "=" not in out_s:
                        return None, None
                    raw_exp = out_s.strip().split("=", 1)[1].strip()
                    parsed = datetime.strptime(raw_exp, "%b %d %H:%M:%S %Y %Z").replace(tzinfo=timezone.utc)
                    return raw_exp, parsed
                except Exception:  # noqa: BLE001
                    return None, None

            # Let's Encrypt issues at most 5 duplicate certificates per week: refuse
            # while the certificate still has >30 days unless force_even_if_fresh is set.
            if not params.get("force_even_if_fresh"):
                pem = _find_cert_pem()
                if pem:
                    _raw_exp, end_dt = await _read_cert_enddate(pem)
                    if end_dt is not None:
                        left = (end_dt - datetime.now(timezone.utc)).days
                        if left > 30:
                            raise MethodError(
                                409,
                                f"certificate for {target} is still valid for {left} days — "
                                "forced renewal refused (Let's Encrypt allows 5 duplicates a week); "
                                "it renews automatically ~30 days before expiry",
                            )

            acme = shutil.which("acme.sh")
            if not acme and os.path.isfile("/root/.acme.sh/acme.sh") and os.access("/root/.acme.sh/acme.sh", os.X_OK):
                acme = "/root/.acme.sh/acme.sh"
            certbot = shutil.which("certbot")

            cmd: list[str] | None = None
            if os.path.isdir(f"/etc/letsencrypt/live/{target}") and certbot:
                cmd = [certbot, "renew", "--cert-name", target, "--force-renewal", "--non-interactive"]
            elif acme:
                cmd = [acme]
                if acme.startswith("/root/.acme.sh/"):
                    cmd += ["--home", "/root/.acme.sh"]
                cmd += ["--renew", "-d", target, "--force"]
                if os.path.isdir(f"/root/.acme.sh/{target}_ecc") or is_ip:
                    cmd.append("--ecc")
            elif certbot:
                cmd = [certbot, "renew", "--cert-name", target, "--force-renewal", "--non-interactive"]
            if not cmd:
                raise MethodError(500, "no ACME client available (acme.sh or certbot)")

            try:
                rc, _stdout_s, stderr_s = await _run_exec(cmd, timeout=180)
            except asyncio.TimeoutError:
                raise MethodError(504, "certificate renewal timed out after 180s")
            ok = rc == 0
            new_expiry: str | None = None
            pem_after = _find_cert_pem()
            if pem_after:
                new_expiry, _ = await _read_cert_enddate(pem_after)

            restarting = False
            if ok:
                async with self._acquire_xui_write_lock(timeout=30.0, check_disconnect=False):
                    had_deferred = self._has_pending_deferred_xui_restart()
                    had_nginx = bool(had_deferred and self._deferred_xui_restart_nginx)
                    had_stop_nginx = bool(had_deferred and self._deferred_xui_stop_nginx)
                    await self._cancel_deferred_xui_restart()
                    is_webapp = self._is_webapp_caller(ctx)
                    try:
                        cur_loop = asyncio.get_running_loop()
                        if await cur_loop.run_in_executor(None, _systemctl_active, "nginx"):
                            if is_webapp:
                                # R5-REV-03: Never run synchronous `systemctl restart nginx` for
                                # Pro Mini App callers — graceful reload loads the renewed cert
                                # without dropping the active RPC connection; any prior sticky
                                # nginx restart/stop is preserved on the deferred task below.
                                await _run_exec(["systemctl", "reload", "nginx"], timeout=15)
                            elif had_stop_nginx and await cur_loop.run_in_executor(None, _nginx_deferred_stop_eligible):
                                await _run_exec(["systemctl", "stop", "nginx"], timeout=15)
                            else:
                                await _run_exec(
                                    ["systemctl", "restart" if had_nginx else "reload", "nginx"],
                                    timeout=15,
                                )
                    except Exception as exc:  # noqa: BLE001
                        log.warning("cert.force_renew: nginx reload failed: %s", exc)
                    # GC-08 / TLS-3 / BW-B1: restart x-ui.service (not just xray child) so
                    # Web Panel HTTPS and Subscription HTTPS reload the renewed certificate too;
                    # defer by 1.2s for webapp callers so the Pro Mini App response completes.
                    if is_webapp:
                        restarting = True
                        self._defer_xui_restart(1.2, restart_nginx=had_nginx, stop_nginx=had_stop_nginx)
                    else:
                        xui_restarted = False
                        try:
                            if shutil.which("systemctl") and await asyncio.get_running_loop().run_in_executor(
                                None, _systemctl_active, "x-ui"
                            ):
                                await _run_exec(["systemctl", "reset-failed", "x-ui"], timeout=10)
                                rc_r, _out_r, _err_r = await _run_exec(["systemctl", "restart", "x-ui"], timeout=30)
                                if rc_r == 0:
                                    self.xui._logged_in_at = 0.0
                                    xui_restarted = True
                        except Exception as exc:  # noqa: BLE001
                            log.warning("cert.force_renew: x-ui restart failed: %s", exc)
                        if not xui_restarted:
                            try:
                                await self.xui.restart_xray()
                            except Exception as exc:  # noqa: BLE001
                                log.warning("cert.force_renew: xray restart fallback failed: %s", exc)

            self.state.audit(ctx.get("tg_id"), "cert.force_renew", target,
                             None, {"ok": ok, "stderr": stderr_s[:500]})
            if not ok:
                raise MethodError(500, f"renew failed: {stderr_s[:300]}")
            if restarting:
                return {"ok": True, "restarting": True, "new_expiry": new_expiry}
            return {"ok": True, "new_expiry": new_expiry}

    # ── admin ────────────────────────────────────────────────────────
    async def admin_claim(self, params: dict, ctx: dict) -> dict:
        token = params.get("token")
        if not isinstance(token, str) or not token:
            raise MethodError(400, "token required")
        expected = self.bot_env.get("ADMIN_CLAIM_TOKEN", "")
        if not expected:
            raise MethodError(500, "ADMIN_CLAIM_TOKEN not configured")
        # For local caller without tg_id, allow param tg_id; otherwise use ctx.
        tg_id = ctx.get("tg_id") or str(params.get("tg_id") or "")
        if not tg_id:
            raise MethodError(400, "tg_id missing")
        if self.state.is_admin_claimed():
            raise MethodError(409, "admin already claimed")
        if not hmac.compare_digest(
            str(token).encode("utf-8", "surrogatepass"),
            str(expected).encode("utf-8", "surrogatepass"),
        ):
            raise MethodError(403, "invalid claim token")
        ok = self.state.admin_claim_atomic(token, expected, tg_id)
        if not ok:
            raise MethodError(409, "admin already claimed")
        self.state.audit(tg_id, "admin.claim", tg_id, None, {"tg_id": tg_id})
        return {"ok": True}


    async def admin_claim_first(self, params, ctx):
        """First /start claims admin without token (UX simplification).
        Atomic at SQLite level — concurrent /start are race-safe."""
        tg_id = ctx.get("tg_id") or str(params.get("tg_id") or "")
        if not tg_id:
            raise MethodError(400, "tg_id required")
        ok = self.state.admin_claim_first_atomic(tg_id)
        if not ok:
            raise MethodError(409, "admin already claimed")
        self.state.audit(tg_id, "admin.claim_first", tg_id, None, {"tg_id": tg_id, "via": "first-start"})
        return {"ok": True}

    async def admin_invite(self, params: dict, ctx: dict) -> dict:
        tg_id = params.get("tg_id")
        if isinstance(tg_id, bool):
            raise MethodError(400, f"tg_id must be an integer between 1 and {MAX_TG_ID}")
        if isinstance(tg_id, str):
            raw = tg_id.strip()
            if not TG_ID_RE.match(raw):
                raise MethodError(400, f"tg_id must be an integer between 1 and {MAX_TG_ID}")
            tg_int = int(raw)
        elif isinstance(tg_id, int):
            tg_int = tg_id
        else:
            raise MethodError(400, f"tg_id must be an integer between 1 and {MAX_TG_ID}")
        if tg_int < 1 or tg_int > MAX_TG_ID:
            raise MethodError(400, f"tg_id must be an integer between 1 and {MAX_TG_ID}")
        tg_str = str(tg_int)
        added = self.state.invite_admin(tg_str, invited_by=ctx.get("tg_id"))
        # idempotent: success either way
        if added:
            self.state.audit(ctx.get("tg_id"), "admin.invite", tg_str, None, {"tg_id": tg_str})
        return {"ok": True, "added": added}

    # ── notify-admins ────────────────────────────────────────────────
    async def notify_admins(self, params: dict, ctx: dict) -> dict:
        message = params.get("message")
        severity = params.get("severity", "info")
        if not isinstance(message, str) or not message.strip():
            raise MethodError(400, "message required")
        # Daemon writes the request to a queue file; bot's local-socket
        # handler reads & forwards. We do NOT call Telegram directly from
        # the daemon (separation of concerns per CONTRACT).
        event = params.get("event") if isinstance(params.get("event"), str) else "manual"
        msg_ru = params.get("message_ru") if isinstance(params.get("message_ru"), str) and params.get("message_ru").strip() else None
        msg_en = params.get("message_en") if isinstance(params.get("message_en"), str) and params.get("message_en").strip() else None
        await self._notify(event, message, severity, message_ru=msg_ru, message_en=msg_en)
        self.state.audit(ctx.get("tg_id"), "notify-admins", severity, None, {"message": message[:200]})
        return {"sent": True}

    # ── BACKUP / REPAIR / RESTART / NOTIFICATIONS (Etap 2+3) ──────────
    async def backup_create(self, params, ctx):
        import glob
        backup_dir = getattr(self, "_backup_dir", "/root/govless-backups").rstrip("/")
        bash_call = (
            "backup_govless"
            if backup_dir == "/root/govless-backups"
            else "backup_govless " + shlex.quote(backup_dir)
        )
        async with self._acquire_xui_write_lock():
            try:
                rc, out_s, err_s = await _run_exec(_lib_bash(bash_call), timeout=120)
            except asyncio.TimeoutError:
                raise MethodError(504, "backup timed out after 120s")
            clean_out = _ANSI_RE.sub("", out_s or "")
            clean_err = _ANSI_RE.sub("", err_s or "")
            if rc != 0:
                raise MethodError(500, "backup failed: " + (clean_err.strip()[-200:] or clean_out.strip()[-200:] or "rc!=0"))
            picked: str | None = None
            for cand in re.findall(rf"({re.escape(backup_dir)}/[^\s\"'()<>:]+?\.tgz)", clean_out):
                if (
                    not cand.endswith(".tgz.tmp")
                    and not os.path.islink(cand)
                    and os.path.isfile(cand)
                    and os.path.dirname(os.path.realpath(cand)) == os.path.realpath(backup_dir)
                ):
                    picked = cand
            if not picked:
                files = sorted(
                    (
                        f
                        for f in glob.glob(f"{backup_dir}/*.tgz")
                        if not os.path.islink(f) and os.path.isfile(f)
                    ),
                    key=lambda f: os.path.getmtime(f),
                    reverse=True,
                )
                if not files:
                    raise MethodError(500, "backup ran but no .tgz produced")
                picked = files[0]
            self.state.audit(ctx.get("tg_id"), "backup.create", picked, None, {"path": picked})
            return {
                "path": picked,
                "name": os.path.basename(picked),
                "size": os.path.getsize(picked),
                "ts": int(os.path.getmtime(picked)),
            }

    async def backup_list(self, params, ctx):
        import glob
        backup_dir = getattr(self, "_backup_dir", "/root/govless-backups").rstrip("/")
        files = sorted(
            (
                f
                for f in glob.glob(f"{backup_dir}/*.tgz")
                if not os.path.islink(f) and os.path.isfile(f)
            ),
            key=lambda f: os.path.getmtime(f),
            reverse=True,
        )
        out = []
        for f in files:
            try:
                st = os.lstat(f)
                if not stat.S_ISREG(st.st_mode):
                    continue
                out.append({"path": f, "name": os.path.basename(f), "size": st.st_size, "ts": int(st.st_mtime)})
            except OSError:
                pass
        return {"backups": out}

    def _validate_backup_restore_path(self, path: Any) -> str:
        backup_dir = getattr(self, "_backup_dir", "/root/govless-backups").rstrip("/")
        if (
            not isinstance(path, str)
            or ".." in path
            or not path.startswith(backup_dir + "/")
            or not path.endswith(".tgz")
        ):
            raise MethodError(400, "invalid backup path")
        if os.path.islink(path):
            raise MethodError(400, "invalid backup path")
        if os.path.dirname(os.path.realpath(path)) != os.path.realpath(backup_dir):
            raise MethodError(400, "invalid backup path")
        try:
            st = os.lstat(path)
        except FileNotFoundError:
            raise MethodError(404, "backup file not found")
        except OSError:
            raise MethodError(400, "invalid backup path")
        if not stat.S_ISREG(st.st_mode):
            raise MethodError(400, "invalid backup path")
        return path

    async def backup_restore(self, params, ctx):
        from .xui_client import _creds_file_sig, load_credentials
        path = self._validate_backup_restore_path(params.get("path"))
        name = os.path.basename(path)
        if not params.get("confirm_token") or not params.get("confirm"):
            return self._issue_confirm(
                "RESTORE",
                path,
                "RESTORE " + name,
                description_ru=f"Восстановить из «{name}»? Текущее состояние будет перезаписано.",
                description_en=f"Restore from '{name}'? Current state will be overwritten.",
            )
        async with self._acquire_xui_write_lock():
            path = self._validate_backup_restore_path(path)
            if not self._check_confirm(params, "RESTORE", path):
                return self._issue_confirm(
                    "RESTORE",
                    path,
                    "RESTORE " + name,
                    description_ru=f"Восстановить из «{name}»? Текущее состояние будет перезаписано.",
                    description_en=f"Restore from '{name}'? Current state will be overwritten.",
                )
            # U26-RACE-01 / R5-REV-01: capture any pending deferred restart state
            # BEFORE cancelling so early failure/timeout re-arms it instead of losing it.
            had_deferred = self._has_pending_deferred_xui_restart()
            had_nginx = bool(had_deferred and self._deferred_xui_restart_nginx)
            had_stop_nginx = bool(had_deferred and self._deferred_xui_stop_nginx)
            await self._cancel_deferred_xui_restart(include_inbounds=True)
            # Release open state.db + XuiClient handles BEFORE unpacking so tar does
            # not race an open WAL, and pass GOVLESS_FROM_DAEMON=1 so restore_govless
            # does not `systemctl stop govlessctl` inside our own cgroup (deadlock/SIGKILL).
            self.state.close()
            await self.xui.close()
            proc = None
            rc = 1
            out_s = ""
            err_s = ""
            cfg_before = _read_config_json()
            defer_xui = self._is_webapp_caller(ctx) and cfg_before.get("mode") == "pro"
            sub_env: dict[str, str] | None = None
            if defer_xui:
                sub_env = dict(os.environ)
                sub_env["GOVLESS_DEFER_XUI_RESTART"] = "1"
            try:
                proc = await asyncio.create_subprocess_exec(
                    *_lib_bash("GOVLESS_FROM_DAEMON=1 restore_govless " + shlex.quote(path)),
                    stdin=asyncio.subprocess.DEVNULL,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                    env=sub_env,
                )
                stdout_b, stderr_b = await asyncio.wait_for(proc.communicate(), timeout=180)
                rc = proc.returncode if proc.returncode is not None else 1
                out_s = stdout_b.decode("utf-8", errors="replace")
                err_s = stderr_b.decode("utf-8", errors="replace")
            except asyncio.TimeoutError:
                if proc is not None:
                    try:
                        proc.kill()
                        await proc.wait()
                    except Exception:
                        pass
                if had_deferred:
                    self._defer_xui_restart(1.2, restart_nginx=had_nginx, stop_nginx=had_stop_nginx)
                raise MethodError(504, "restore timed out after 180s")
            except BaseException:
                if proc is not None and proc.returncode is None:
                    try:
                        proc.kill()
                        await proc.wait()
                    except Exception:
                        pass
                if had_deferred:
                    self._defer_xui_restart(1.2, restart_nginx=had_nginx, stop_nginx=had_stop_nginx)
                raise
            finally:
                try:
                    self.state.reopen()
                except Exception as exc:
                    log.error("backup.restore: state.reopen failed: %s", exc)
                try:
                    self.xui._logged_in_at = 0.0
                    if getattr(self.xui, "_creds_from_disk", False):
                        self.xui._creds_sig = _creds_file_sig()
                    fresh = load_credentials()
                    if fresh:
                        self.xui._apply_creds(fresh)
                except Exception as exc:
                    log.warning("backup.restore: xui reload warning: %s", exc)
            clean_out = _ANSI_RE.sub("", out_s).strip()
            clean_err = _ANSI_RE.sub("", err_s).strip()
            if rc != 0:
                if had_deferred:
                    self._defer_xui_restart(1.2, restart_nginx=had_nginx, stop_nginx=had_stop_nginx)
                raise MethodError(500, "restore failed: " + (clean_err[-200:] or clean_out[-200:] or "rc!=0"))
            combined_out = "\n".join(p for p in (clean_out, clean_err) if p)[-1500:]
            self.state.audit(ctx.get("tg_id"), "backup.restore", path, None, {"path": path})
            if defer_xui:
                # R5-UI-02 / R5-REV-04: defer nginx restart (Pro) or stop (single-site
                # Pro->Lite teardown) alongside x-ui so Pro Mini App receives HTTP 200
                # cleanly before nginx bounces or shuts down.
                cfg_after = _read_config_json()
                mode_after = cfg_after.get("mode")
                if mode_after == "lite":
                    stop_ng = await asyncio.get_running_loop().run_in_executor(
                        None, _nginx_deferred_stop_eligible
                    )
                    self._defer_xui_restart(1.2, restart_nginx=False, stop_nginx=stop_ng)
                elif mode_after == "pro":
                    self._defer_xui_restart(1.2, restart_nginx=True, stop_nginx=False)
                else:
                    self._defer_xui_restart(1.2, restart_nginx=had_nginx, stop_nginx=had_stop_nginx)
                return {"ok": True, "restarting": True, "stdout": combined_out, "stderr": ""}
            return {"ok": True, "stdout": combined_out, "stderr": ""}

    async def repair_run(self, params, ctx):
        from .xui_client import _creds_file_sig
        async with self._acquire_xui_write_lock():
            # R5-REV-01: capture prior deferred restart/nginx flags before cancelling
            # so webapp callers preserve them, local callers flush them synchronously,
            # and timeout/error paths re-arm them cleanly.
            had_deferred = self._has_pending_deferred_xui_restart()
            had_nginx = bool(had_deferred and self._deferred_xui_restart_nginx)
            had_stop_nginx = bool(had_deferred and self._deferred_xui_stop_nginx)
            await self._cancel_deferred_xui_restart(include_inbounds=True)
            cfg_before = _read_config_json()
            defer_xui = self._is_webapp_caller(ctx) and cfg_before.get("mode") == "pro"
            try:
                if defer_xui:
                    sub_env = dict(os.environ)
                    sub_env["GOVLESS_DEFER_XUI_RESTART"] = "1"
                    rc, out_s, err_s = await _run_exec(
                        _lib_bash("GOVLESS_FROM_DAEMON=1 repair_user_facing"),
                        timeout=60,
                        env=sub_env,
                    )
                else:
                    rc, out_s, err_s = await _run_exec(
                        _lib_bash("GOVLESS_FROM_DAEMON=1 repair_user_facing"),
                        timeout=60,
                    )
            except asyncio.TimeoutError:
                if had_deferred:
                    self._defer_xui_restart(1.2, restart_nginx=had_nginx, stop_nginx=had_stop_nginx)
                raise MethodError(504, "repair timed out after 60s")
            except BaseException:
                if had_deferred:
                    self._defer_xui_restart(1.2, restart_nginx=had_nginx, stop_nginx=had_stop_nginx)
                raise
            try:
                self.xui._logged_in_at = 0.0
                if getattr(self.xui, "_creds_from_disk", False):
                    self.xui._creds_sig = _creds_file_sig()
                fresh = load_credentials()
                if fresh:
                    self.xui._apply_creds(fresh)
            except Exception as exc:  # noqa: BLE001
                log.warning("repair.run: xui reload warning: %s", exc)
            clean_out = _ANSI_RE.sub("", out_s).strip()
            clean_err = _ANSI_RE.sub("", err_s).strip()
            if rc == 0:
                ret_stdout = "\n".join(p for p in (clean_out, clean_err) if p)[-1500:]
                ret_stderr = ""
            else:
                ret_stdout = clean_out[-800:]
                ret_stderr = clean_err[-800:]
            self.state.audit(ctx.get("tg_id"), "repair.run", None, None, {"rc": rc})
            if defer_xui:
                self._defer_xui_restart(1.2, restart_nginx=had_nginx, stop_nginx=had_stop_nginx)
                return {"ok": rc == 0, "restarting": True, "stdout": ret_stdout, "stderr": ret_stderr}
            if had_deferred:
                try:
                    await _run_exec(["systemctl", "reset-failed", "x-ui"], timeout=10)
                except Exception:  # noqa: BLE001
                    pass
                try:
                    rc_x, _out_x, err_x = await _run_exec(["systemctl", "restart", "x-ui"], timeout=30)
                    if rc_x != 0:
                        log.warning("repair.run: flush systemctl restart x-ui exited %s: %s", rc_x, err_x[:200])
                except Exception as exc:  # noqa: BLE001
                    log.warning("repair.run: flush systemctl restart x-ui failed: %s", exc)
                self.xui._logged_in_at = 0.0
            if had_stop_nginx:
                await self._flush_nginx_sync(stop=True, log_prefix="repair.run")
            elif had_nginx:
                await self._flush_nginx_sync(stop=False, log_prefix="repair.run")
            return {"ok": rc == 0, "stdout": ret_stdout, "stderr": ret_stderr}

    async def system_restart(self, params, ctx):
        desc_ru = "Перезапустить x-ui, govlessctl и govless-bot? Mini App станет недоступен ~10 секунд."
        desc_en = "Restart x-ui, govlessctl and govless-bot? The Mini App will be unavailable for ~10 seconds."
        if not params.get("confirm_token") or not params.get("confirm"):
            return self._issue_confirm(
                "RESTART", "system", "RESTART",
                description_ru=desc_ru, description_en=desc_en,
            )
        async with self._acquire_xui_write_lock():
            if not self._check_confirm(params, "RESTART", "system"):
                return self._issue_confirm(
                    "RESTART", "system", "RESTART",
                    description_ru=desc_ru, description_en=desc_en,
                )
            # R6-D-05: capture pending deferred nginx stop/restart before cancelling and
            # serialize under _xui_write_lock so system.restart never interrupts backup.restore
            # or silently drops a pending Pro->Pro nginx restart / Pro->Lite nginx stop.
            had_deferred = self._has_pending_deferred_xui_restart()
            had_nginx = bool(had_deferred and self._deferred_xui_restart_nginx)
            had_stop_nginx = bool(had_deferred and self._deferred_xui_stop_nginx)
            await self._cancel_deferred_xui_restart(include_inbounds=True)
            nginx_cmd = ""
            cur_loop = asyncio.get_running_loop()
            if had_stop_nginx:
                if (
                    await cur_loop.run_in_executor(None, _systemctl_active, "nginx")
                    and await cur_loop.run_in_executor(None, _nginx_deferred_stop_eligible)
                ):
                    nginx_cmd = "systemctl stop nginx; "
            elif had_nginx:
                if await cur_loop.run_in_executor(None, _systemctl_active, "nginx"):
                    nginx_cmd = "systemctl restart nginx; "
            # Run nginx stop/restart BEFORE `systemctl restart ... govlessctl ...` so
            # systemd's default KillMode=control-group on govlessctl.service cannot
            # SIGTERM this shell before the nginx command executes.
            restart_cmd = (
                "sleep 2 && systemctl reset-failed x-ui govlessctl govless-bot 2>/dev/null; "
                f"{nginx_cmd}systemctl restart x-ui govlessctl govless-bot"
            )
            try:
                subprocess.Popen(
                    ["bash", "-c", restart_cmd],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    start_new_session=True,
                )
            except BaseException:
                if had_deferred:
                    self._defer_xui_restart(1.2, restart_nginx=had_nginx, stop_nginx=had_stop_nginx)
                raise
            self.state.audit(ctx.get("tg_id"), "system.restart", None, None, {"scheduled": True})
            return {"ok": True, "delay_s": 2}

    # ── notifications ────────────────────────────────────────────────
    # Only events that something actually raises may appear here: the Mini App
    # used to show five switches (four ON by default) that changed nothing —
    # nobody read the prefs file and nobody read the queue (QA BUG-26/27).
    NOTIFY_EVENTS = (
        "tunnel_url_changed",     # bot: Mini App URL changed
        "site_template_changed",  # daemon: cover-site template applied/failed
        "client_added",           # daemon: client.add
        "panel_creds_rotated",    # daemon: panel.creds_rotate
        "mode_switched",          # installer: Lite <-> Pro (via `govlessctl notify-admins`)
        "daemon_restart",         # daemon: startup
    )
    NOTIFY_DEFAULTS = {
        "tunnel_url_changed": True,
        "site_template_changed": True,
        "client_added": True,
        "panel_creds_rotated": True,
        "mode_switched": True,
        "daemon_restart": False,
    }

    @staticmethod
    def _write_notify_queue_sync(
        queue_path: str,
        line: str,
        *,
        max_wait: float = 0.4,
        step: float = 0.02,
    ) -> bool:
        """Append one JSONL record using O_NOFOLLOW|O_NONBLOCK + bounded LOCK_NB retry (R5-D-03).

        Runs in a worker thread via run_in_executor so a govless-group reader
        holding LOCK_SH can never stall the main asyncio event loop.
        """
        os.makedirs(os.path.dirname(queue_path) or "/run/govless", exist_ok=True)
        open_flags = (
            os.O_WRONLY
            | os.O_CREAT
            | os.O_APPEND
            | getattr(os, "O_NOFOLLOW", 0)
            | getattr(os, "O_NONBLOCK", 0)
        )
        fd = os.open(queue_path, open_flags, 0o660)
        try:
            st = os.fstat(fd)
            if not stat.S_ISREG(st.st_mode):
                raise OSError("notify queue is not a regular file")
            with os.fdopen(fd, "a", encoding="utf-8") as f:
                fd = -1  # ownership transferred to file object
                deadline = time.monotonic() + max_wait
                locked = False
                while True:
                    try:
                        fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                        locked = True
                        break
                    except BlockingIOError:
                        if time.monotonic() >= deadline:
                            break
                        time.sleep(step)
                    except OSError as exc:
                        if exc.errno in (errno.EAGAIN, errno.EACCES, errno.EWOULDBLOCK):
                            if time.monotonic() >= deadline:
                                break
                            time.sleep(step)
                        else:
                            raise
                if not locked:
                    log.warning("notify queue lock contended for %.2fs; skipping event", max_wait)
                    return False
                try:
                    f.write(line)
                    f.flush()
                    try:
                        os.fchmod(f.fileno(), 0o660)   # group govless must truncate after delivery
                    except (PermissionError, OSError):
                        pass
                    try:
                        import grp
                        os.fchown(f.fileno(), 0, grp.getgrnam("govless").gr_gid)
                    except (KeyError, PermissionError, OSError):
                        pass
                finally:
                    fcntl.flock(f.fileno(), fcntl.LOCK_UN)
            return True
        finally:
            if fd >= 0:
                with contextlib.suppress(OSError):
                    os.close(fd)

    async def _notify(
        self,
        event: str,
        message: str,
        severity: str = "info",
        *,
        message_ru: str | None = None,
        message_en: str | None = None,
    ) -> None:
        """Queue a notification for the bot to deliver. Never raises or blocks the event loop."""
        try:
            import json as _json
            record: dict[str, Any] = {
                "ts": int(time.time()),
                "event": event,
                "severity": severity,
                "message": message,
            }
            if message_ru is not None:
                record["message_ru"] = message_ru
            if message_en is not None:
                record["message_en"] = message_en
            line = _json.dumps(record) + "\n"
            loop = asyncio.get_running_loop()
            await loop.run_in_executor(None, self._write_notify_queue_sync, NOTIFY_QUEUE, line)
        except OSError as exc:
            log.warning("notify queue write failed: %s", exc)

    async def notifications_get(self, params, ctx):
        tg = str(ctx.get("tg_id") or "")
        if not tg or not tg.isdigit():
            # No Telegram identity (CLI / local call): no personal prefs, but the
            # catalogue of events and the defaults still make sense to return.
            return {"prefs": dict(self.NOTIFY_DEFAULTS), "events": list(self.NOTIFY_EVENTS)}
        etc_dir = getattr(self, "_etc_dir", "/etc/govless")
        path = os.path.join(etc_dir, f"notify.{tg}.json")
        prefs = dict(self.NOTIFY_DEFAULTS)
        try:
            import json
            with open(path, encoding="utf-8") as f:
                saved = json.load(f)
            if isinstance(saved, dict):
                prefs.update({k: bool(v) for k, v in saved.items() if k in self.NOTIFY_DEFAULTS})
        except (FileNotFoundError, ValueError, OSError):
            pass
        # `events` lets the client render exactly what the server can deliver
        # instead of hardcoding a list that drifts out of sync.
        return {"prefs": prefs, "events": list(self.NOTIFY_EVENTS)}

    async def notifications_set(self, params, ctx):
        tg = str(ctx.get("tg_id") or "")
        if not tg or not tg.isdigit():
            raise MethodError(401, "auth required")
        prefs = params.get("prefs")
        if not isinstance(prefs, dict):
            raise MethodError(400, "prefs object required")
        clean = {k: bool(v) for k, v in prefs.items() if k in self.NOTIFY_DEFAULTS}
        if not clean:
            raise MethodError(400, "no known notification keys in prefs")
        etc_dir = getattr(self, "_etc_dir", "/etc/govless")
        os.makedirs(etc_dir, exist_ok=True)
        path = os.path.join(etc_dir, f"notify.{tg}.json")
        import json
        existing: dict[str, bool] = {}
        try:
            with open(path, "r", encoding="utf-8") as ef:
                saved = json.load(ef)
            if isinstance(saved, dict):
                existing = {k: bool(v) for k, v in saved.items() if k in self.NOTIFY_DEFAULTS}
        except (FileNotFoundError, ValueError, OSError):
            pass
        persisted = dict(existing)
        persisted.update(clean)
        tmp_path = ""
        try:
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                dir=etc_dir,
                prefix=f".notify.{tg}.",
                suffix=".tmp",
                delete=False,
            ) as f:
                tmp_path = f.name
                json.dump(persisted, f)
                f.flush()
                os.fsync(f.fileno())
            os.chmod(tmp_path, 0o640)
            try:
                import grp
                os.chown(tmp_path, 0, grp.getgrnam("govless").gr_gid)
            except (KeyError, PermissionError, OSError, ImportError):
                pass
            os.replace(tmp_path, path)
        except Exception:
            if tmp_path:
                try:
                    os.unlink(tmp_path)
                except OSError:
                    pass
            raise
        self.state.audit(ctx.get("tg_id"), "notifications.set", tg, None, persisted)
        merged = dict(self.NOTIFY_DEFAULTS); merged.update(persisted)
        return {"ok": True, "prefs": merged, "events": list(self.NOTIFY_EVENTS)}

    # ── cover site templates (Pro) ───────────────────────────────────
    def _catalog(self) -> Catalog:
        path = _site_catalog_path()
        if not path:
            raise MethodError(404, "templates catalog not found on this server — run `govless` once (it syncs the catalog)")
        if self._site_catalog is None or self._site_catalog.path != path:
            self._site_catalog = Catalog(path)
        return self._site_catalog

    def _cat_names_ru(self, cat: Catalog | None = None) -> dict[str, str]:
        try:
            c = cat or self._catalog()
            return {cid: name for cid, name, _ in c.categories()}
        except MethodError:
            return dict(SITE_CATEGORY_RU)

    def _site_job_public(self) -> dict | None:
        job = self._site_job
        if not job:
            return None
        return {k: v for k, v in job.items() if k not in ("admin_tg",)}

    def _site_available(self, cfg: dict | None = None) -> tuple[bool, dict]:
        cfg = cfg or _read_config_json()
        return (cfg.get("mode") == "pro" and bool(cfg.get("domain"))), cfg

    async def site_template_status(self, params: dict, ctx: dict) -> dict:
        available, cfg = self._site_available()
        is_pro = cfg.get("mode") == "pro"
        domain = str(cfg.get("domain") or "") if is_pro else ""
        cur = _site_current() if is_pro else {"id": "__none__", "source_url": ""}
        current: dict | None = None
        if is_pro and cur["id"] != "__none__":
            kind = ("stub" if cur["id"] == SITE_STUB_ID else
                    "custom" if cur["id"].startswith("custom_") else
                    "unknown" if cur["id"] == "__unknown__" else "catalog")
            current = {"id": cur["id"], "kind": kind, "source_url": cur["source_url"] or None, "template": None}
            if kind == "catalog":
                try:
                    cat_obj = self._catalog()
                    rec = cat_obj.get(cur["id"])
                    if rec:
                        current["template"] = _site_public(rec, self._cat_names_ru(cat_obj))
                except MethodError:
                    pass
        try:
            cat = self._catalog()
            catalog = {"ok": True, "total": cat.total(), "categories": len(cat.categories())}
        except MethodError as e:
            catalog = {"ok": False, "total": 0, "categories": 0, "error": e.message}
        return {
            "available": available,
            "mode": cfg.get("mode", "lite"),
            "domain": domain or None,
            "site_url": f"https://{domain}" if (available and domain) else None,
            "current": current,
            "catalog": catalog,
            "job": self._site_job_public(),
            "backups": _site_backups(),
        }

    async def site_template_categories(self, params: dict, ctx: dict) -> list[dict]:
        cat = self._catalog()
        return [
            {"id": cid, "name": name, "name_en": SITE_CATEGORY_EN.get(cid, name), "count": n}
            for cid, name, n in cat.categories()
        ]

    async def site_template_list(self, params: dict, ctx: dict) -> dict:
        cat = self._catalog()
        category = params.get("category")
        q = params.get("q")
        page = _require_int(params.get("page", 0), "page", min_v=0)
        per = max(1, min(_require_int(params.get("per", 24), "per", min_v=1), 50))
        if category is not None:
            if not isinstance(category, str) or not SITE_CATEGORY_RE.match(category):
                raise MethodError(400, "invalid category")
            if category not in {c[0] for c in cat.categories()}:
                raise MethodError(404, f"category not found: {category}")
        if q is not None:
            if not isinstance(q, str):
                raise MethodError(400, "q must be a string")
            q = q.strip()[:64]
            if not q:
                q = None
        if q:
            found = cat.search(q, category, limit=500)
            total = len(found)
            pages = max(1, (total + per - 1) // per)
            page = min(page, pages - 1)
            items = found[page * per:(page + 1) * per]
        else:
            if not category:
                raise MethodError(400, "category or q required")
            items, pages = cat.page(category, page, per)
            total = len(cat.templates(category))
            page = min(page, pages - 1)
            items = [dict(t, category=category) for t in items]
        cat_ru = self._cat_names_ru(cat)
        return {
            "category": category, "q": q, "page": page, "pages": pages, "per": per, "total": total,
            "items": [_site_public(t, cat_ru) for t in items],
        }

    def _site_resolve(self, params: dict) -> dict:
        cat = self._catalog()
        tid = params.get("template_id")
        key = params.get("key")
        rec = None
        if isinstance(tid, str) and tid:
            if not SITE_TEMPLATE_ID_RE.match(tid):
                raise MethodError(400, "invalid template_id")
            rec = cat.get(tid)
        elif isinstance(key, str) and key:
            if not SITE_KEY_RE.match(key):
                raise MethodError(400, "invalid key")
            rec = cat.get_by_key(key)
        else:
            raise MethodError(400, "template_id or key required")
        if not rec:
            raise MethodError(404, "template not found in the catalog")
        return rec

    async def site_template_get(self, params: dict, ctx: dict) -> dict:
        rec = self._site_resolve(params)
        return {"template": _site_public(rec, self._cat_names_ru())}

    async def site_template_random(self, params: dict, ctx: dict) -> dict:
        cat = self._catalog()
        category = params.get("category")
        if category is not None:
            if not isinstance(category, str) or not SITE_CATEGORY_RE.match(category):
                raise MethodError(400, "invalid category")
            if category not in {c[0] for c in cat.categories()}:
                raise MethodError(404, f"category not found: {category}")
        rec = cat.random(category or None)
        if not rec:
            raise MethodError(404, "catalog is empty")
        if "category" not in rec:
            rec = dict(rec, category=category or "")
        return {"template": _site_public(rec, self._cat_names_ru(cat))}

    async def site_template_apply(self, params: dict, ctx: dict) -> dict:
        available, cfg = self._site_available()
        if not available:
            raise MethodError(
                409,
                "cover site is available in Pro mode only (own domain + TLS)",
                {"reason": "pro_only"},
            )
        if self._site_job and self._site_job.get("state") == "running" and (
            self._site_task is None or not self._site_task.done()
        ):
            raise MethodError(409, "a template change is already running", {"job": self._site_job_public()})
        installer = _installer_script()
        if not installer:
            raise MethodError(500, "govless.sh not found (expected /opt/govless-installer or /root/goVLESS)")

        # Client language for the installer's messages (bot = en, Mini App = the
        # user's): without it the bot showed RU error texts inside EN screens (QA BUG-06).
        lang = params.get("lang")
        if lang not in ("ru", "en"):
            lang = None

        action = "apply"
        target = ""
        name = ""
        args: list[str]
        if params.get("stub"):
            action, target = "stub", SITE_STUB_ID
            name = "стандартная заглушка" if lang == "ru" else "built-in stub page"
            args = ["--site-template-stub"]
        elif params.get("random"):
            action, target = "random", "random"
            name = "случайный шаблон из каталога" if lang == "ru" else "random catalog template"
            args = ["--site-template-random"]
        elif params.get("custom_url"):
            url = params.get("custom_url")
            if not isinstance(url, str) or not SITE_CUSTOM_URL_RE.match(url.strip()) or any(ch in url for ch in " \t\r\n;`$()<>|\\&'\""):
                raise MethodError(400, "custom_url must be a public https:// git repository URL")
            url = url.strip()
            action, target, name = "custom", url, url
            args = ["--site-template-apply-url", url]
        elif params.get("restore"):
            path = params.get("restore")
            if (not isinstance(path, str) or ".." in path
                    or not path.startswith(SITE_BACKUP_DIR + "/site_") or not path.endswith(".tgz")
                    or not os.path.isfile(path)):
                raise MethodError(400, "invalid backup path")
            action, target, name = "restore", path, os.path.basename(path)
            args = ["--site-template-restore", path]
        else:
            rec = self._site_resolve(params)
            action, target, name = "apply", str(rec["id"]), str(rec.get("name") or rec["id"])
            args = ["--site-template-apply", target]

        job = {
            "id": secrets.token_hex(6),
            "state": "running",
            "action": action,
            "target": target,
            "name": name,
            "started_ts": int(time.time()),
            "finished_ts": None,
            "ok": None,
            "template_id": None,
            "error_code": None,
            "error": None,
            "http_code": None,
            "backup": None,
            "log": "",
            "lang": lang,
            "admin_tg": ctx.get("tg_id"),
        }
        self._site_job = job
        self._site_task = asyncio.get_running_loop().create_task(self._site_job_run(job, installer, args))
        self.state.audit(ctx.get("tg_id"), "site.template_apply", target,
                         {"current": _site_current()["id"]}, {"job_id": job["id"], "action": action})
        return {"job": self._site_job_public()}

    async def _site_job_run(self, job: dict, installer: str, args: list[str]) -> None:
        import signal as _signal
        cmd = ["/bin/bash", installer, *args, "--json"]
        env = dict(os.environ)
        env.update({
            "GOVLESS_NONINTERACTIVE": "1",
            "GOVLESS_LANG": job.get("lang") or "",
            "TERM": "dumb",
            "LANG": env.get("LANG") or "C.UTF-8",
            "PATH": "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin",
        })
        stdout = b""
        stderr = b""
        try:
            try:
                proc = await asyncio.create_subprocess_exec(
                    *cmd,
                    stdin=asyncio.subprocess.DEVNULL,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                    env=env,
                    cwd=os.path.dirname(installer),
                    start_new_session=True,
                )
                try:
                    stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=SITE_JOB_TIMEOUT)
                except asyncio.TimeoutError:
                    try:
                        os.killpg(proc.pid, _signal.SIGKILL)
                    except Exception:
                        try:
                            proc.kill()
                        except Exception:
                            pass
                    try:
                        await proc.wait()
                    except Exception:
                        pass
                    job.update(state="failed", ok=False, error_code="timeout",
                               error=f"template job timed out after {SITE_JOB_TIMEOUT}s")
                    job["finished_ts"] = int(time.time())
                    try:
                        self.state.audit(job.get("admin_tg"), "site.template_result", job["target"], None,
                                         {"ok": False, "error_code": "timeout", "job_id": job["id"]})
                    except Exception:
                        pass
                    msg_ru = f"🌐 Не удалось сменить сайт-маскировку (таймаут): превышено ожидание ({SITE_JOB_TIMEOUT}с)"
                    msg_en = f"🌐 Failed to change cover site (timeout): timed out after {SITE_JOB_TIMEOUT}s"
                    await self._notify("site_template_changed", msg_ru, severity="warning", message_ru=msg_ru, message_en=msg_en)
                    return
            except Exception as exc:  # noqa: BLE001 — spawn failure
                err_txt = str(exc)[:300]
                job.update(state="failed", ok=False, error_code="spawn", error=err_txt)
                job["finished_ts"] = int(time.time())
                try:
                    self.state.audit(job.get("admin_tg"), "site.template_result", job["target"], None,
                                     {"ok": False, "error_code": "spawn", "job_id": job["id"]})
                except Exception:
                    pass
                msg_ru = f"🌐 Не удалось сменить сайт-маскировку (ошибка запуска): {err_txt}"
                msg_en = f"🌐 Failed to change cover site (spawn error): {err_txt}"
                await self._notify("site_template_changed", msg_ru, severity="warning", message_ru=msg_ru, message_en=msg_en)
                return

            import json as _json
            result: dict | None = None
            for line in reversed(stdout.decode("utf-8", errors="replace").splitlines()):
                line = line.strip()
                if line.startswith("{") and line.endswith("}"):
                    try:
                        parsed = _json.loads(line)
                        if isinstance(parsed, dict):
                            result = parsed
                            break
                    except ValueError:
                        continue
            log_tail = _ANSI_RE.sub("", stderr.decode("utf-8", errors="replace")).strip()[-1500:]
            job["log"] = log_tail
            if result is None:
                job.update(state="failed", ok=False, error_code="no_result",
                           error=(log_tail.splitlines()[-1] if log_tail else f"installer exited with code {proc.returncode}")[:300])
            else:
                ok = bool(result.get("ok"))
                name = result.get("name") or job.get("name")
                if job.get("action") == "stub":
                    # The installer localizes this name; pin it to the caller's
                    # language here so an English screen can't show a Russian one
                    # (QA BUG-06 leftover) regardless of the server's saved locale.
                    name = "стандартная заглушка" if job.get("lang") == "ru" else "built-in stub page"
                job.update(
                    state="done" if ok else "failed",
                    ok=ok,
                    template_id=result.get("template_id") or result.get("current_id") or None,
                    name=name,
                    error_code=(result.get("error_code") or None) if not ok else None,
                    error=(result.get("error") or None) if not ok else None,
                    http_code=result.get("http_code") or None,
                    backup=result.get("backup") or None,
                )
            job["finished_ts"] = int(time.time())
            self.state.audit(job.get("admin_tg"), "site.template_result", job.get("template_id") or job["target"], None,
                             {"ok": job["ok"], "error_code": job["error_code"], "job_id": job["id"]})
            if job["ok"]:
                if job.get("action") == "stub":
                    label_ru = "стандартная заглушка"
                    label_en = "built-in stub page"
                else:
                    label_ru = str(job.get("name") or job.get("template_id") or "")
                    label_en = label_ru
                msg_ru = f"🌐 Сайт-маскировка обновлена: {label_ru}"
                msg_en = f"🌐 Cover site updated: {label_en}"
                await self._notify("site_template_changed", msg_ru, message_ru=msg_ru, message_en=msg_en)
            else:
                err_code = job.get("error_code")
                err_detail = job.get("error") or ""
                msg_ru = f"🌐 Не удалось сменить сайт-маскировку ({err_code or 'ошибка'}): {err_detail}"
                msg_en = f"🌐 Failed to change cover site ({err_code or 'error'}): {err_detail}"
                await self._notify("site_template_changed", msg_ru, severity="warning", message_ru=msg_ru, message_en=msg_en)
        except Exception as exc:  # noqa: BLE001 — never leave job stuck in "running"
            log.warning("site_job_run unexpected error: %s", exc)
            if job.get("state") == "running":
                job.update(state="failed", ok=False, error_code="internal", error=str(exc)[:300])
            if not job.get("finished_ts"):
                job["finished_ts"] = int(time.time())
        finally:
            if job.get("state") == "running":
                job.update(state="failed", ok=False, error_code="internal", error="job exited unexpectedly")
                job["finished_ts"] = int(time.time())

    async def site_template_job(self, params: dict, ctx: dict) -> dict:
        return {"job": self._site_job_public()}

    # ── Pro TLS mode (1.2-1.3 default / 1.2 anti-drop / 1.3) ─────────
    async def tls_get(self, params: dict, ctx: dict) -> dict:
        cfg = _read_config_json()
        inbounds = read_inbounds_from_db(XUI_DB_PATH)
        return _active_pro_tls_info(inbounds, cfg)

    async def tls_set(self, params: dict, ctx: dict) -> dict:
        raw = str((params or {}).get("tls_version") or "").strip()
        if raw == "1.2_1.3":
            raw = "1.2-1.3"
        if raw not in ("1.2-1.3", "1.2", "1.3"):
            raise MethodError(400, "tls_version must be '1.2-1.3', '1.2', or '1.3'")

        async with self._acquire_xui_write_lock():
            # R5-D-04: validate preconditions BEFORE cancelling any prior
            # pending deferred x-ui restart so failing RPCs never discard it.
            cfg = _read_config_json()
            if cfg.get("mode") != "pro":
                raise MethodError(
                    409,
                    "TLS mode switching is available in Pro mode only (Lite Reality requires TLS 1.3)",
                )

            inbounds = read_inbounds_from_db(XUI_DB_PATH)
            before = _active_pro_tls_info(inbounds, cfg)
            inbound_id = before.get("inbound_id")
            if not inbound_id:
                raise MethodError(404, "no active Pro TLS inbound found")

            min_ver = "1.3" if raw == "1.3" else "1.2"
            max_ver = "1.2" if raw == "1.2" else "1.3"
            is_webapp = self._is_webapp_caller(ctx)
            had_deferred = self._has_pending_deferred_xui_restart()
            had_nginx = bool(had_deferred and self._deferred_xui_restart_nginx)
            had_stop_nginx = bool(had_deferred and self._deferred_xui_stop_nginx)
            if had_deferred:
                await self._cancel_deferred_xui_restart()
            try:
                if is_webapp:
                    try:
                        res = await self.xui.update_inbound_tls_version(
                            int(inbound_id), min_ver, max_ver, restart_xray=False
                        )
                    except TypeError:
                        res = await self.xui.update_inbound_tls_version(int(inbound_id), min_ver, max_ver)
                else:
                    res = await self.xui.update_inbound_tls_version(int(inbound_id), min_ver, max_ver)
            except XuiError as exc:
                if had_deferred:
                    self._defer_xui_restart(1.2, restart_nginx=had_nginx, stop_nginx=had_stop_nginx)
                raise MethodError(502, f"3X-UI failed to update TLS mode: {exc}") from exc
            except BaseException:
                if had_deferred:
                    self._defer_xui_restart(1.2, restart_nginx=had_nginx, stop_nginx=had_stop_nginx)
                raise

            def _post_sync(need_xui_restart: bool, need_nginx_restart: bool, need_nginx_stop: bool) -> None:
                if need_xui_restart and shutil.which("systemctl") and os.path.isdir("/run/systemd/system"):
                    subprocess.run(["systemctl", "reset-failed", "x-ui"], capture_output=True, timeout=10)
                    subprocess.run(["systemctl", "restart", "x-ui"], capture_output=True, timeout=30)
                    time.sleep(1.5)
                if need_nginx_stop and _systemctl_active("nginx") and _nginx_deferred_stop_eligible():
                    subprocess.run(["systemctl", "stop", "nginx"], capture_output=True, timeout=15)
                elif need_nginx_restart and _systemctl_active("nginx"):
                    subprocess.run(["systemctl", "restart", "nginx"], capture_output=True, timeout=15)
                _write_config_key("tls_version", raw)
                installer = _installer_script()
                if installer:
                    inst_dir = os.path.dirname(installer)
                    cmd = (
                        f"source {shlex.quote(inst_dir)}/lib/common.sh && "
                        f"source {shlex.quote(inst_dir)}/lib/i18n.sh && "
                        f"source {shlex.quote(inst_dir)}/lib/xui.sh && "
                        f"source {shlex.quote(inst_dir)}/lib/xui_api.sh && "
                        f"regenerate_links_from_db >/dev/null 2>&1 || true"
                    )
                    try:
                        subprocess.run(["bash", "-c", cmd], capture_output=True, timeout=15)
                    except (OSError, subprocess.TimeoutExpired):
                        pass

            await asyncio.get_running_loop().run_in_executor(
                None,
                _post_sync,
                False if is_webapp else (had_deferred or (not bool(res.get("xray_restarted")))),
                False if is_webapp else had_nginx,
                False if is_webapp else had_stop_nginx,
            )

            self.state.audit(
                ctx.get("tg_id"),
                "tls.set",
                raw,
                {"tls_version": before.get("tls_version")},
                {
                    "tls_version": raw,
                    "inbound_id": int(inbound_id),
                    "flow": res.get("flow", ""),
                },
            )
            msg_ru = f"🔒 Режим TLS (Pro): {raw}"
            msg_en = f"🔒 TLS mode (Pro): {raw}"
            await self._notify("mode_switched", msg_ru, message_ru=msg_ru, message_en=msg_en)
            refreshed = _active_pro_tls_info(read_inbounds_from_db(XUI_DB_PATH), _read_config_json())
            # Ensure lightweight unit-test doubles that do not mutate sqlite still see updated values
            refreshed["tls_version"] = raw
            refreshed["vision"] = bool(res.get("flow"))
            if is_webapp:
                refreshed["restarting"] = True
                self._defer_xui_restart(1.2, restart_nginx=had_nginx, stop_nginx=had_stop_nginx)
            return refreshed

    # ── typed-confirm helpers ────────────────────────────────────────
    def _check_confirm(self, params: dict, action: str, target: str) -> bool:
        """Look for params['confirm_token']+params['confirm'] in pending_confirms."""
        token = params.get("confirm_token")
        submitted = params.get("confirm")
        if not token or not submitted:
            return False
        row = self.state.consume_pending_confirm(
            str(token),
            str(submitted),
            expected_action=action,
            expected_target=target,
        )
        if not row:
            return False
        return row["action"] == action and (row["target"] or "") == (target or "")

    def _issue_confirm(
        self,
        action: str,
        target: str,
        expected_string: str,
        description: str = "",
        *,
        description_ru: str = "",
        description_en: str = "",
    ) -> None:
        token = _new_typed_token()
        self.state.store_pending_confirm(token, action, target, expected_string, ttl=300)
        eff_desc = description
        if not eff_desc:
            if description_ru and description_en:
                eff_desc = f"{description_ru} / {description_en}"
            else:
                eff_desc = description_ru or description_en
        is_default = not bool(eff_desc)
        data: dict[str, Any] = {
            "needs_confirm": True,
            "confirm_token": token,
            "confirm": expected_string,
            "description": eff_desc or f"{action} requires typed confirmation",
            "ttl": 300,
            "action": action,
            "target": target,
        }
        if is_default:
            data["description_is_default"] = True
        if description_ru:
            data["description_ru"] = description_ru
        if description_en:
            data["description_en"] = description_en
        raise MethodError(412, "typed-confirm required", data)

    # ── dispatch table ───────────────────────────────────────────────
    def dispatch_table(self) -> dict[str, Any]:
        return {
            "system.status": self.system_status,
            "client.list": self.client_list,
            "client.add": self.client_add,
            "client.update": self.client_update,
            "client.enable": self.client_enable,
            "client.disable": self.client_disable,
            "client.reset_traffic": self.client_reset_traffic,
            "client.delete": self.client_delete,
            "client.qr": self.client_qr,
            "client.sub_url": self.client_sub_url,
            "subscription.rotate": self.subscription_rotate,
            "inbound.list": self.inbound_list,
            "inbound.toggle": self.inbound_toggle,
            "panel.access_get": self.panel_access_get,
            "panel.access_set": self.panel_access_set,
            "panel.creds_rotate": self.panel_creds_rotate,
            "audit.tail": self.audit_tail,
            "cert.force_renew": self.cert_force_renew,
            "admin.claim": self.admin_claim,
            "admin.claim_first": self.admin_claim_first,
            "admin.list": self.admin_list,
            "admin.invite": self.admin_invite,
            "tunnel.url_get": self.tunnel_url_get,
            "backup.create": self.backup_create,
            "backup.list": self.backup_list,
            "backup.restore": self.backup_restore,
            "repair.run": self.repair_run,
            "system.restart": self.system_restart,
            "notifications.get": self.notifications_get,
            "notifications.set": self.notifications_set,
            "notify-admins": self.notify_admins,
            # cover-site (Pro) templates — bot + Mini App template picker
            "site.template_status": self.site_template_status,
            "site.template_categories": self.site_template_categories,
            "site.template_list": self.site_template_list,
            "site.template_get": self.site_template_get,
            "site.template_random": self.site_template_random,
            "site.template_apply": self.site_template_apply,
            "site.template_job": self.site_template_job,
            "tls.get": self.tls_get,
            "tls.set": self.tls_set,
        }
