"""Outbound HTTPS (HMAC-SHA256 / Standard Webhooks) and ntfy webhooks with strict DNS-pinning SSRF guard
(Wave 2 · Stream 2C: K1).

Security invariants:
  * Metadata stored in ``/etc/kaskad/webhooks.json`` (mode ``0600``); signing / auth secrets stored ONLY in
    ``/etc/kaskad/secrets.json`` (mode ``0600``) as ``webhook.<id>.secret`` — masked in all GET responses and
    never written to logs.
  * HTTPS only; credentials in URL, redirects (3xx), whitespace/control chars, and fragments are rejected.
  * Strict DNS-pinning SSRF guard: resolves target hostname ONCE, rejects the request if ANY resolved IP falls
    in loopback, RFC1918 private, ULA, link-local (``169.254.0.0/16``, ``fe80::/10``), CGNAT (``100.64.0.0/10``),
    multicast, reserved, documentation/benchmarking, IPv4-mapped/compatible IPv6 (``::ffff:0:0/96``, ``::/96``),
    NAT64 (``64:ff9b::/96``, ``64:ff9b:1::/48``), 6to4 (``2002::/16``), Teredo (``2001::/32``), or any non-global
    range, and connects the TCP socket DIRECTLY to the pinned IP while verifying TLS SNI + X.509 certificate for
    the original hostname (zero TOCTOU / DNS rebinding).
"""

import base64
import binascii
import contextlib
import hashlib
import hmac
import http.client
import ipaddress
import json
import os
import re
import socket
import ssl
import time
import urllib.parse

from .. import paths, secrets as ksecrets, snapshot, state, util
from ..errors import USAGE, KaskadError
from ..gw import model
from ..i18n import fmt_bytes, fmt_date, tr


class ValidationError(KaskadError):
    code = USAGE


class NotFoundError(model.NotFound):
    pass

VERSION = 1
MAX_WEBHOOKS = 32
URL_MAX = 512
NAME_MAX = 80
SECRET_MIN = 16
SECRET_MAX = 256
CONNECT_TIMEOUT = 4.5
MAX_RESP_BYTES = 4096
LOCK_TIMEOUT = 5.0

KINDS = ("https", "ntfy")
PRIORITIES = ("low", "default", "high", "urgent")
EVENTS = (
    "quota.warn80",
    "quota.exceeded",
    "access.expired",
    "ip_limit.exceeded",
    "exit.down",
    "exit.up",
    "host.nic_drops",
    "migration.done",
    "tls.renewed",
    "webhook.test",
    "*",
)

_ID_RE = re.compile(r"^wh-[0-9a-f]{8}$")
_CTRL_RE = re.compile(r"[\x00-\x1f\x7f]")

_FORBIDDEN_V4 = (
    ipaddress.IPv4Network("0.0.0.0/8"),
    ipaddress.IPv4Network("10.0.0.0/8"),
    ipaddress.IPv4Network("100.64.0.0/10"),      # RFC 6598 CGNAT / Tailscale / hoster internal
    ipaddress.IPv4Network("127.0.0.0/8"),        # Loopback
    ipaddress.IPv4Network("169.254.0.0/16"),     # Link-local / cloud metadata 169.254.169.254
    ipaddress.IPv4Network("172.16.0.0/12"),      # RFC 1918
    ipaddress.IPv4Network("192.0.0.0/24"),       # IETF protocol assignments
    ipaddress.IPv4Network("192.0.2.0/24"),       # TEST-NET-1
    ipaddress.IPv4Network("192.168.0.0/16"),     # RFC 1918
    ipaddress.IPv4Network("198.18.0.0/15"),      # Benchmarking
    ipaddress.IPv4Network("198.51.100.0/24"),    # TEST-NET-2
    ipaddress.IPv4Network("203.0.113.0/24"),     # TEST-NET-3
    ipaddress.IPv4Network("224.0.0.0/4"),        # Multicast
    ipaddress.IPv4Network("240.0.0.0/4"),        # Reserved + 255.255.255.255 broadcast
)

_FORBIDDEN_V6 = (
    ipaddress.IPv6Network("::/96"),              # Unspecified, ::1, and IPv4-compatible v6
    ipaddress.IPv6Network("::ffff:0:0/96"),      # IPv4-mapped v6 (also checked recursively below)
    ipaddress.IPv6Network("64:ff9b::/96"),       # RFC 6052 Well-Known NAT64
    ipaddress.IPv6Network("64:ff9b:1::/48"),     # RFC 8215 Local-Use NAT64
    ipaddress.IPv6Network("100::/64"),           # Discard-only RFC 6666
    ipaddress.IPv6Network("2001::/32"),          # Teredo
    ipaddress.IPv6Network("2001:2::/48"),        # Benchmarking
    ipaddress.IPv6Network("2001:db8::/32"),      # Documentation
    ipaddress.IPv6Network("2002::/16"),          # 6to4
    ipaddress.IPv6Network("fc00::/7"),           # ULA private
    ipaddress.IPv6Network("fe80::/10"),          # Link-local
    ipaddress.IPv6Network("ff00::/8"),           # Multicast
)

_FORBIDDEN_HOST_SUFFIXES = (
    ".localhost",
    ".local",
    ".internal",
    ".home.arpa",
    ".localdomain",
)
_FORBIDDEN_HOSTS = frozenset((
    "localhost",
    "localhost.localdomain",
    "ip6-localhost",
    "ip6-loopback",
    "metadata",
    "metadata.google.internal",
))


class SSRFError(ValidationError):
    """Raised when a webhook URL or its resolved IP violates the SSRF policy."""


def webhooks_path():
    return paths.P("/etc/kaskad/webhooks.json")


def secret_key(wid):
    return "webhook.%s.secret" % wid


@contextlib.contextmanager
def _maybe_locked(timeout=LOCK_TIMEOUT):
    if state.held():
        yield
    else:
        with state.locked(timeout=timeout):
            yield


def _new_id(prefix="wh"):
    return "%s-%s" % (prefix, binascii.hexlify(os.urandom(4)).decode("ascii"))


def _new_event_id():
    return "evt_" + base64.urlsafe_b64encode(os.urandom(18)).decode("ascii").rstrip("=")


def new_signing_secret():
    return "whsec_" + base64.urlsafe_b64encode(os.urandom(32)).decode("ascii").rstrip("=")


def mask_secret(sec):
    if not isinstance(sec, str) or not sec:
        return ""
    tail = sec[-4:] if len(sec) >= 4 else sec
    pref = "whsec_" if sec.startswith("whsec_") else ""
    return "%s••••%s" % (pref, tail)


def is_forbidden_ip(ip_val):
    """Return ``True`` if ``ip_val`` is non-public, loopback, private, link-local, CGNAT, multicast,
    NAT64, 6to4, Teredo, IPv4-mapped/compatible, scoped, or malformed."""
    if ip_val is None:
        return True
    s = str(ip_val).strip()
    if not s or "%" in s:  # refuse IPv6 scope IDs without touching Python 3.9+ .scope_id
        return True
    if s.startswith("[") and s.endswith("]"):
        s = s[1:-1]
    try:
        addr = ipaddress.ip_address(s)
    except ValueError:
        return True

    if addr.version == 6:
        if addr.ipv4_mapped is not None:
            return is_forbidden_ip(addr.ipv4_mapped)
        if addr.sixtofour is not None:
            return True
        if addr.teredo is not None:
            return True
        # IPv4-compatible ::w.x.y.z or low 32-bit addresses
        if int(addr) < (1 << 32):
            return True
        for net6 in _FORBIDDEN_V6:
            if addr in net6:
                return True
    else:
        for net4 in _FORBIDDEN_V4:
            if addr in net4:
                return True

    if (addr.is_loopback or addr.is_private or addr.is_link_local or addr.is_multicast
            or addr.is_reserved or addr.is_unspecified or not addr.is_global):
        return True
    return False


def validate_webhook_url(url):
    """Validate syntax & scheme of a webhook URL and return ``(clean_url, hostname, port, path_query)``."""
    if not isinstance(url, str):
        raise ValidationError(tr("limits.err.webhook_url"))
    s = url.strip()
    if not s or len(s) > URL_MAX or _CTRL_RE.search(s) or any(ch.isspace() for ch in s):
        raise ValidationError(tr("limits.err.webhook_url"))
    try:
        parsed = urllib.parse.urlsplit(s)
    except ValueError:
        raise ValidationError(tr("limits.err.webhook_url"))
    if parsed.scheme.lower() != "https":
        raise SSRFError(tr("limits.err.webhook_ssrf"))
    if parsed.username is not None or parsed.password is not None or parsed.fragment:
        raise ValidationError(tr("limits.err.webhook_url"))
    host = parsed.hostname
    if not host:
        raise ValidationError(tr("limits.err.webhook_url"))
    if "%" in host:
        raise SSRFError(tr("limits.err.webhook_ssrf"))
    host_clean = host.rstrip(".").lower()
    if not host_clean:
        raise ValidationError(tr("limits.err.webhook_url"))
    if host_clean in _FORBIDDEN_HOSTS or any(host_clean.endswith(suf) for suf in _FORBIDDEN_HOST_SUFFIXES):
        raise SSRFError(tr("limits.err.webhook_ssrf"))
    try:
        port = parsed.port if parsed.port is not None else 443
    except ValueError:
        raise ValidationError(tr("limits.err.webhook_url"))
    if not 1 <= port <= 65535:
        raise ValidationError(tr("limits.err.webhook_url"))
    # If host is already an IP literal, reject forbidden IPs immediately before DNS
    try:
        ipaddress.ip_address(host_clean)
        is_literal = True
    except ValueError:
        is_literal = False
    if is_literal and is_forbidden_ip(host_clean):
        raise SSRFError(tr("limits.err.webhook_ssrf"))
    # Also reject numeric integer / hex / octal IPv4 literals like 2130706433 or 0x7f000001
    if re.match(r"^(?:0x[0-9a-f]+|\d+)$", host_clean) or all(
        re.match(r"^(?:0x[0-9a-f]+|0[0-7]+|\d+)$", p) for p in host_clean.split(".")
    ):
        if not is_literal:
            raise SSRFError(tr("limits.err.webhook_ssrf"))
    path_q = parsed.path or "/"
    if parsed.query:
        path_q = "%s?%s" % (path_q, parsed.query)
    netloc = "[%s]" % host_clean if ":" in host_clean else host_clean
    if port != 443:
        netloc = "%s:%d" % (netloc, port)
    clean_url = urllib.parse.urlunsplit(("https", netloc, parsed.path or "/", parsed.query, ""))
    return clean_url, host_clean, port, path_q


def resolve_pinned_target(hostname, port=443, resolver=None):
    """Resolve ``hostname`` once and return ``(family, pinned_ip, port)``.
    Raises ``SSRFError`` if resolution fails or if ANY returned IP is forbidden."""
    fn = resolver or socket.getaddrinfo
    try:
        infos = fn(hostname, port, 0, socket.SOCK_STREAM)
    except OSError:
        raise SSRFError(tr("limits.err.webhook_ssrf"))
    if not infos:
        raise SSRFError(tr("limits.err.webhook_ssrf"))
    valid = []
    for info in infos:
        af = info[0]
        sockaddr = info[4]
        if not sockaddr or af not in (socket.AF_INET, socket.AF_INET6):
            continue
        ip_str = str(sockaddr[0])
        if is_forbidden_ip(ip_str):
            raise SSRFError(tr("limits.err.webhook_ssrf"))
        valid.append((af, ip_str, int(port)))
    if not valid:
        raise SSRFError(tr("limits.err.webhook_ssrf"))
    return valid[0]


class PinnedHTTPSConnection(http.client.HTTPSConnection):
    """HTTPS connection that connects TCP directly to a pre-validated pinned IP while performing full
    TLS SNI and X.509 hostname verification against ``sni_host``. Never follows HTTP redirects."""

    def __init__(self, sni_host, port, pinned_af, pinned_ip, timeout=CONNECT_TIMEOUT, ssl_context=None):
        if ssl_context is None:
            ssl_context = ssl.create_default_context()
            if hasattr(ssl, "TLSVersion"):
                ssl_context.minimum_version = ssl.TLSVersion.TLSv1_2
        super().__init__(sni_host, port=port, timeout=timeout, context=ssl_context)
        self._sni_host = sni_host
        self._pinned_af = pinned_af
        self._pinned_ip = pinned_ip

    def connect(self):
        raw = socket.socket(self._pinned_af, socket.SOCK_STREAM)
        raw.settimeout(self.timeout)
        try:
            target = (self._pinned_ip, self.port, 0, 0) if self._pinned_af == socket.AF_INET6 else (
                self._pinned_ip, self.port
            )
            raw.connect(target)
            self.sock = self._context.wrap_socket(raw, server_hostname=self._sni_host)
            self.sock.settimeout(self.timeout)
        except BaseException:
            try:
                raw.close()
            except OSError:
                pass
            raise


def _secret_bytes(secret):
    s = str(secret or "")
    if s.startswith("whsec_"):
        raw_b64 = s[6:]
        pad = "=" * ((4 - len(raw_b64) % 4) % 4)
        try:
            return base64.urlsafe_b64decode(raw_b64 + pad), s.encode("utf-8")
        except (ValueError, binascii.Error):
            pass
    b = s.encode("utf-8")
    return b, b


def sign_payload(secret, event_id, timestamp, body_bytes):
    """Compute both ``X-Kaskad-Signature`` (``sha256=<hex>`` over ``<ts>.<body>``) and Standard Webhooks
    ``webhook-signature`` (``v1,<base64>`` over ``<id>.<ts>.<body>``)."""
    std_key, hmac_key = _secret_bytes(secret)
    ts_str = str(int(timestamp))
    if isinstance(body_bytes, str):
        body_bytes = body_bytes.encode("utf-8")
    kaskad_msg = (ts_str + ".").encode("ascii") + body_bytes
    kaskad_hex = hmac.new(hmac_key, kaskad_msg, hashlib.sha256).hexdigest()
    std_msg = ("%s.%s." % (event_id, ts_str)).encode("ascii") + body_bytes
    std_b64 = base64.b64encode(hmac.new(std_key, std_msg, hashlib.sha256).digest()).decode("ascii")
    return {
        "X-Kaskad-Delivery": str(event_id),
        "X-Kaskad-Timestamp": ts_str,
        "X-Kaskad-Signature": "sha256=" + kaskad_hex,
        "webhook-id": str(event_id),
        "webhook-timestamp": ts_str,
        "webhook-signature": "v1," + std_b64,
    }


def verify_signature(secret, body_bytes, timestamp, signature_header, event_id=None, max_skew=300, now=None):
    """Constant-time verification of ``X-Kaskad-Signature`` (``sha256=...``) or Standard Webhooks ``v1,...``."""
    if not secret or not signature_header:
        return False
    try:
        ts = int(timestamp)
    except (TypeError, ValueError):
        return False
    now = int(time.time() if now is None else now)
    if max_skew is not None and abs(now - ts) > int(max_skew):
        return False
    if isinstance(body_bytes, str):
        body_bytes = body_bytes.encode("utf-8")
    expected = sign_payload(secret, event_id or "", ts, body_bytes)
    sig = str(signature_header).strip()
    if sig.startswith("sha256="):
        return hmac.compare_digest(expected["X-Kaskad-Signature"].encode("ascii"), sig.encode("ascii"))
    if sig.startswith("v1,") and event_id:
        return hmac.compare_digest(expected["webhook-signature"].encode("ascii"), sig.encode("ascii"))
    return False


def _rfc2047_header(text):
    """Encode non-ASCII HTTP header value (e.g. ntfy ``Title``) via RFC 2047 UTF-8 Base64 so Python
    ``http.client`` never fails Latin-1 encoding and ``ntfy`` renders UTF-8 titles natively."""
    clean = "".join(ch for ch in str(text or "") if ord(ch) >= 32 and ord(ch) != 127).strip()
    try:
        clean.encode("ascii")
        return clean
    except UnicodeEncodeError:
        return "=?utf-8?b?%s?=" % base64.b64encode(clean.encode("utf-8")).decode("ascii")


def _ntfy_message(event_type, data):
    d = data if isinstance(data, dict) else {}
    name = str(d.get("user_name") or d.get("name") or "—")
    uid = str(d.get("user_id") or d.get("id") or "—")
    if event_type == "quota.warn80":
        title = tr("limits.ntfy.title.quota_warn80")
        body = tr("limits.ntfy.body.quota_warn80", name=name, id=uid,
                  used=fmt_bytes(int(d.get("used_bytes") or 0)),
                  quota=fmt_bytes(int(d.get("quota_bytes") or 0)),
                  pct=d.get("pct") or 80)
        tag = "warning"
    elif event_type == "quota.exceeded":
        title = tr("limits.ntfy.title.quota_exceeded")
        body = tr("limits.ntfy.body.quota_exceeded", name=name, id=uid,
                  quota=fmt_bytes(int(d.get("quota_bytes") or 0)))
        tag = "rotating_light"
    elif event_type == "access.expired":
        exp_ts = d.get("expires_at")
        title = tr("limits.ntfy.title.access_expired")
        body = tr("limits.ntfy.body.access_expired", name=name, id=uid,
                  date=fmt_date(exp_ts) if exp_ts else (d.get("expires_date") or "—"))
        tag = "hourglass_flowing_sand"
    elif event_type == "ip_limit.exceeded":
        title = tr("limits.ntfy.title.ip_limit_exceeded")
        body = tr("limits.ntfy.body.ip_limit_exceeded", name=name, id=uid,
                  active=int(d.get("active_ips") or 0), max=int(d.get("max_ips") or 0))
        tag = "no_entry"
    elif event_type == "webhook.test":
        title = tr("limits.ntfy.title.test")
        body = tr("limits.ntfy.body.test")
        tag = "white_check_mark"
    else:
        title = tr("limits.ntfy.title.generic", event=event_type)
        summary = json.dumps(d, ensure_ascii=False, sort_keys=True)[:200]
        body = tr("limits.ntfy.body.generic", event=event_type, summary=summary)
        tag = "bell"
    return title, body, tag


# ── Store CRUD ───────────────────────────────────────────────────────────────

def _empty_store():
    return {"version": VERSION, "items": []}


def _normalize_events(ev_list):
    if not isinstance(ev_list, (list, tuple, set)):
        return []
    out = []
    for e in ev_list:
        s = str(e or "").strip()
        if s in EVENTS and s != "webhook.test" and s not in out:
            out.append(s)
    return out


def _binding(item):
    # Legacy webhooks have a fixed key. A fresh binding prevents pairing a new
    # key with the old address even after a crash between the two file writes.
    return secret_key(item["id"]) + ("." + item["binding"] if item.get("binding") else "")


def _normalize_item(raw):
    if not isinstance(raw, dict):
        return None
    wid = raw.get("id")
    if not isinstance(wid, str) or not _ID_RE.match(wid):
        return None
    kind = raw.get("kind") if raw.get("kind") in KINDS else "https"
    try:
        clean_url, host, _port, path_q = validate_webhook_url(raw.get("url") or "")
    except ValidationError:
        return None
    evs = _normalize_events(raw.get("events")) or ["quota.warn80", "quota.exceeded", "access.expired", "ip_limit.exceeded"]
    prio = raw.get("priority") if raw.get("priority") in PRIORITIES else "high"
    name = _CTRL_RE.sub("", str(raw.get("name") or "")).strip()[:NAME_MAX]
    ls = raw.get("last_status")
    ls = int(ls) if isinstance(ls, int) and not isinstance(ls, bool) and 100 <= ls <= 599 else None
    le = _CTRL_RE.sub("", str(raw.get("last_error") or "")).strip()[:120] or None
    lsa = raw.get("last_sent_at")
    lsa = int(lsa) if isinstance(lsa, int) and not isinstance(lsa, bool) and lsa > 0 else None
    ca = raw.get("created_at")
    ca = int(ca) if isinstance(ca, int) and not isinstance(ca, bool) and ca > 0 else 0
    return {
        "id": wid,
        "binding": raw["binding"] if re.fullmatch("[0-9a-f]{32}", str(raw.get("binding") or "")) else "",
        "revision": raw["revision"] if re.fullmatch("[0-9a-f]{32}", str(raw.get("revision") or "")) else "",
        "kind": kind,
        "url": clean_url,
        "display_url": "%s%s" % (host, path_q if path_q != "/" else ""),
        "name": name,
        "events": evs,
        "priority": prio,
        "enabled": raw.get("enabled", True) is not False,
        "created_at": ca,
        "last_status": ls,
        "last_error": le,
        "last_sent_at": lsa,
    }


def _load_direct():
    raw = util.read_text(webhooks_path())
    if not raw:
        return _empty_store()
    try:
        doc = json.loads(raw)
    except ValueError:
        return _empty_store()
    if not isinstance(doc, dict) or not isinstance(doc.get("items"), list):
        return _empty_store()
    items = []
    seen = set()
    for it in doc["items"]:
        norm = _normalize_item(it)
        if norm and norm["id"] not in seen:
            seen.add(norm["id"])
            items.append(norm)
    return {"version": VERSION, "items": items}


def _save_direct(store):
    path = webhooks_path()
    util.ensure_dir(os.path.dirname(path), 0o700)
    clean_items = []
    for it in store.get("items") or []:
        norm = _normalize_item(it)
        if norm:
            # drop derived display_url from disk JSON if desired, or keep clean fields
            disk_rec = dict(norm)
            disk_rec.pop("display_url", None)
            clean_items.append(disk_rec)
    util.atomic_write(path, util.json_text({"version": VERSION, "items": clean_items}), 0o600)
    snapshot.bump()


def _public_view(item, sec_store):
    sec = sec_store.get(_binding(item))
    out = dict(item)
    out.pop("binding", None)
    out.pop("revision", None)
    out["has_secret"] = bool(sec)
    out["secret_masked"] = mask_secret(sec)
    return out


def list_webhooks():
    """Return all configured webhooks with masked secrets (never raw secrets!)."""
    doc = snapshot.read_json(webhooks_path())
    items = []
    if isinstance(doc, dict) and isinstance(doc.get("items"), list):
        for it in doc["items"]:
            norm = _normalize_item(it)
            if norm:
                items.append(norm)
    sec_doc = snapshot.read_json(paths.secrets_file())
    sec_vals = sec_doc.get("values") if isinstance(sec_doc, dict) and isinstance(sec_doc.get("values"), dict) else {}
    return [_public_view(it, sec_vals) for it in items]


def get_webhook(wid):
    for it in list_webhooks():
        if it["id"] == wid:
            return it
    raise NotFoundError(tr("limits.err.webhook_not_found", id=str(wid)))


def create_webhook(payload, resolver=None, check_dns=False):
    """Create an HTTPS or ntfy webhook under the state lock.
    Returns ``{"webhook": public_view, "secret_once": raw_secret_or_None}``."""
    if not isinstance(payload, dict):
        payload = {}
    kind = str(payload.get("kind") or "https").strip().lower()
    if kind not in KINDS:
        raise ValidationError(tr("limits.err.webhook_kind"))
    clean_url, host, port, _pq = validate_webhook_url(payload.get("url") or "")
    if check_dns or resolver is not None:
        resolve_pinned_target(host, port, resolver=resolver)
    evs = _normalize_events(payload.get("events"))
    if not evs:
        evs = ["quota.warn80", "quota.exceeded", "access.expired", "ip_limit.exceeded"]
    prio = str(payload.get("priority") or "high").strip().lower()
    if prio not in PRIORITIES:
        raise ValidationError(tr("limits.err.webhook_priority"))
    name = _CTRL_RE.sub("", str(payload.get("name") or "")).strip()[:NAME_MAX]
    enabled = payload.get("enabled", True) is not False

    raw_sec = payload.get("secret")
    secret_once = None
    if raw_sec is not None and str(raw_sec).strip() != "":
        sec_str = str(raw_sec).strip()
        if _CTRL_RE.search(sec_str) or not SECRET_MIN <= len(sec_str) <= SECRET_MAX:
            raise ValidationError(tr("limits.err.webhook_secret"))
    elif kind == "https":
        sec_str = new_signing_secret()
        secret_once = sec_str
    else:
        sec_str = None

    now = int(time.time())
    with _maybe_locked():
        store = _load_direct()
        if len(store["items"]) >= MAX_WEBHOOKS:
            raise ValidationError(tr("limits.err.webhook_max", max=MAX_WEBHOOKS))
        existing_ids = set(x["id"] for x in store["items"])
        wid = _new_id("wh")
        while wid in existing_ids:
            wid = _new_id("wh")
        item = _normalize_item({
            "id": wid,
            "kind": kind,
            "url": clean_url,
            "name": name,
            "events": evs,
            "priority": prio,
            "enabled": enabled,
            "created_at": now,
            "last_status": None,
            "last_error": None,
            "last_sent_at": None,
        })
        store["items"].append(item)
        sec_store = ksecrets.load()
        if sec_str:
            sec_store.set(secret_key(wid), sec_str)
            sec_store.save()
        _save_direct(store)
        view = _public_view(item, sec_store)
    return {"webhook": view, "secret_once": secret_once}


def update_webhook(wid, payload, resolver=None, check_dns=False):
    """Update an existing webhook under the state lock."""
    if not isinstance(payload, dict):
        payload = {}
    with _maybe_locked():
        store = _load_direct()
        target = next((x for x in store["items"] if x["id"] == wid), None)
        if target is None:
            raise NotFoundError(tr("limits.err.webhook_not_found", id=str(wid)))
        old_key = _binding(target)
        recipient = (target["kind"], target["url"])
        if "kind" in payload and payload["kind"] is not None:
            k = str(payload["kind"]).strip().lower()
            if k not in KINDS:
                raise ValidationError(tr("limits.err.webhook_kind"))
            target["kind"] = k
        if "url" in payload and payload["url"] is not None:
            clean_url, host, port, pq = validate_webhook_url(payload["url"])
            if check_dns or resolver is not None:
                resolve_pinned_target(host, port, resolver=resolver)
            target["url"] = clean_url
            target["display_url"] = "%s%s" % (host, pq if pq != "/" else "")
        if "events" in payload and payload["events"] is not None:
            evs = _normalize_events(payload["events"])
            if not evs:
                raise ValidationError(tr("limits.err.webhook_events"))
            target["events"] = evs
        if "priority" in payload and payload["priority"] is not None:
            p = str(payload["priority"]).strip().lower()
            if p not in PRIORITIES:
                raise ValidationError(tr("limits.err.webhook_priority"))
            target["priority"] = p
        if "name" in payload and payload["name"] is not None:
            target["name"] = _CTRL_RE.sub("", str(payload["name"])).strip()[:NAME_MAX]
        if "enabled" in payload and payload["enabled"] is not None:
            target["enabled"] = bool(payload["enabled"])
        changed = recipient != (target["kind"], target["url"])
        sec_store = ksecrets.load()
        new_key = None
        raw_sec = str(payload.get("secret") or "").strip()
        if changed or raw_sec or ("secret" in payload and target["kind"] == "ntfy"):
            if raw_sec and (_CTRL_RE.search(raw_sec) or not SECRET_MIN <= len(raw_sec) <= SECRET_MAX):
                raise ValidationError(tr("limits.err.webhook_secret"))
            if not raw_sec and target["kind"] == "https":
                raise ValidationError(tr("limits.err.webhook_secret"))
            target["binding"] = os.urandom(16).hex()
            new_key = _binding(target)
            if raw_sec:
                sec_store.set(new_key, raw_sec)
                sec_store.save()
            target.update(last_status=None, last_error=None, last_sent_at=None)
        target["revision"] = os.urandom(16).hex()
        _save_direct(store)
        if new_key and sec_store.delete(old_key):
            sec_store.save()
        return _public_view(target, sec_store)


def delete_webhook(wid):
    """Delete webhook ``wid`` and remove its secret from ``secrets.json``."""
    with _maybe_locked():
        store = _load_direct()
        kept = [x for x in store["items"] if x["id"] != wid]
        if len(kept) == len(store["items"]):
            raise NotFoundError(tr("limits.err.webhook_not_found", id=str(wid)))
        store["items"] = kept
        sec_store = ksecrets.load()
        if sec_store.delete_prefix(secret_key(wid)):
            sec_store.save()
        _save_direct(store)
    return True


def _record_delivery_result(wid, status_code, error_reason, sent_at, revision):
    try:
        with _maybe_locked(timeout=1.5):
            store = _load_direct()
            target = next((x for x in store["items"] if x["id"] == wid), None)
            if target is None or target.get("revision") != revision:
                return
            target["last_status"] = status_code
            target["last_error"] = error_reason
            target["last_sent_at"] = int(sent_at)
            _save_direct(store)
    except Exception:  # noqa: BLE001 — status telemetry never breaks caller
        pass


# ── Outbound Delivery (DNS-Pinned HTTPS, No Redirects) ───────────────────────

def deliver_one(webhook_rec, event_type, data, secret=None, resolver=None, conn_factory=None,
                timeout=CONNECT_TIMEOUT, now=None, record_status=True, event_id=None):
    """Deliver ``(event_type, data)`` to a single webhook record synchronously.
    Enforces HTTPS + DNS-pinning SSRF guard + no redirects + bounded timeout & response size."""
    now = int(time.time() if now is None else now)
    wid = webhook_rec.get("id") or "wh-00000000"
    kind = webhook_rec.get("kind") or "https"
    event_id = event_id or _new_event_id()
    revision = webhook_rec.get("revision")
    if secret is None:
        # Read both files under the same lock. Never hold the lock over DNS or HTTP.
        with _maybe_locked():
            current = next((x for x in _load_direct()["items"] if x["id"] == wid), None)
            if (not current or current.get("revision") != revision or current["url"] != webhook_rec.get("url")
                    or current["kind"] != kind or (event_type != "webhook.test" and
                    (not current["enabled"] or not {event_type, "*"}.intersection(current.get("events", ()))))):
                return {"ok": False, "status": None, "error": "superseded", "event_id": event_id}
            secret = ksecrets.load().get(_binding(current))
            if kind == "https" and not secret:
                return {"ok": False, "status": None, "error": "missing_secret", "event_id": event_id}

    try:
        clean_url, host, port, path_q = validate_webhook_url(webhook_rec.get("url") or "")
        af, pinned_ip, pinned_port = resolve_pinned_target(host, port, resolver=resolver)
    except SSRFError:
        if record_status:
            _record_delivery_result(wid, None, "ssrf_blocked", now, revision)
        util.log_tr("limits.log.webhook_failed", id=wid, event=event_type, reason="ssrf_blocked")
        return {"ok": False, "status": None, "error": "ssrf_blocked", "event_id": event_id}
    except ValidationError:
        if record_status:
            _record_delivery_result(wid, None, "invalid_url", now, revision)
        return {"ok": False, "status": None, "error": "invalid_url", "event_id": event_id}

    host_hdr = ("[%s]" % host if ":" in host else host) + ("" if port == 443 else ":%d" % port)
    headers = {
        "Host": host_hdr,
        "User-Agent": "goKaskad-K3-Webhook/3.4",
        "Accept": "application/json, text/plain, */*",
        "Connection": "close",
        "X-Kaskad-Event": str(event_type),
        "X-Kaskad-Delivery": event_id,
    }

    if kind == "ntfy":
        title, text_body, tag = _ntfy_message(event_type, data)
        body_bytes = text_body.encode("utf-8")
        headers["Content-Type"] = "text/plain; charset=utf-8"
        headers["Title"] = _rfc2047_header(title)
        headers["Priority"] = str(webhook_rec.get("priority") or "high")
        headers["Tags"] = tag
        if secret:
            clean_tok = "".join(ch for ch in str(secret) if 32 < ord(ch) < 127)
            if clean_tok:
                headers["Authorization"] = "Bearer " + clean_tok
    else:
        envelope = {
            "id": event_id,
            "event": str(event_type),
            "timestamp": now,
            "source": "gokaskad-k3",
            "data": data if isinstance(data, dict) else {},
        }
        body_bytes = json.dumps(envelope, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
        headers["Content-Type"] = "application/json; charset=utf-8"
        if secret:
            headers.update(sign_payload(secret, event_id, now, body_bytes))

    headers["Content-Length"] = str(len(body_bytes))

    factory = conn_factory or PinnedHTTPSConnection
    conn = None
    try:
        conn = factory(host, pinned_port, af, pinned_ip, timeout=timeout)
        conn.request("POST", path_q, body=body_bytes, headers=headers)
        resp = conn.getresponse()
        status_code = int(resp.status)
        _ = resp.read(MAX_RESP_BYTES)
    except ssl.SSLError:
        if record_status:
            _record_delivery_result(wid, None, "tls_error", now, revision)
        util.log_tr("limits.log.webhook_failed", id=wid, event=event_type, reason="tls_error")
        return {"ok": False, "status": None, "error": "tls_error", "event_id": event_id}
    except socket.timeout:
        if record_status:
            _record_delivery_result(wid, None, "timeout", now, revision)
        util.log_tr("limits.log.webhook_failed", id=wid, event=event_type, reason="timeout")
        return {"ok": False, "status": None, "error": "timeout", "event_id": event_id}
    except Exception as e:  # noqa: BLE001
        reason = type(e).__name__.lower()[:40]
        if record_status:
            _record_delivery_result(wid, None, reason, now, revision)
        util.log_tr("limits.log.webhook_failed", id=wid, event=event_type, reason=reason)
        return {"ok": False, "status": None, "error": reason, "event_id": event_id}
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:  # noqa: BLE001
                pass

    if 300 <= status_code < 400:
        if record_status:
            _record_delivery_result(wid, status_code, "redirect_refused", now, revision)
        util.log_tr("limits.log.webhook_failed", id=wid, event=event_type, reason="redirect_refused")
        return {"ok": False, "status": status_code, "error": "redirect_refused", "event_id": event_id}

    ok = 200 <= status_code < 300
    err = None if ok else ("http_%d" % status_code)
    if record_status:
        _record_delivery_result(wid, status_code, err, now, revision)
    if not ok:
        util.log_tr("limits.log.webhook_failed", id=wid, event=event_type, reason=err)
    return {"ok": ok, "status": status_code, "error": err, "event_id": event_id, "pinned_ip": pinned_ip}


def test_webhook(wid, resolver=None, conn_factory=None, timeout=4.0):
    """Send a ``webhook.test`` ping to webhook ``wid`` synchronously with bounded timeout."""
    store = _load_direct()
    target = next((x for x in store["items"] if x["id"] == wid), None)
    if target is None:
        raise NotFoundError(tr("limits.err.webhook_not_found", id=str(wid)))
    payload = {"webhook_id": wid, "kind": target["kind"], "message": "goKaskad K-3 test delivery"}
    res = deliver_one(target, "webhook.test", payload, resolver=resolver, conn_factory=conn_factory,
                      timeout=timeout, record_status=True)
    res["webhook"] = get_webhook(wid)
    return res


def matching_webhooks(event_type):
    """Return enabled webhook records subscribed to ``event_type`` (or ``"*"``)."""
    store = _load_direct()
    out = []
    for it in store["items"]:
        if not it.get("enabled", True):
            continue
        evs = it.get("events") or []
        if event_type in evs or "*" in evs:
            out.append(it)
    return out


def emit_lifecycle(event_type, data, wait=False):
    """Delivery failures must not invalidate a completed migration or certificate handoff."""
    try:
        queued = emit(event_type, data)
        if wait and queued:
            # The renewal timer and certbot's hook run in short-lived processes.
            from . import worker
            worker.flush(timeout=5.0)
    except Exception as exc:
        util.log_action("webhook %s: %s" % (event_type, type(exc).__name__))


def emit(event_type, data, sync=False, resolver=None, conn_factory=None):
    """Emit ``(event_type, data)`` to all matching enabled webhooks (non-blocking background queue by default)."""
    targets = matching_webhooks(event_type)
    if not targets:
        return []
    if sync:
        return [deliver_one(t, event_type, data, resolver=resolver, conn_factory=conn_factory) for t in targets]
    from . import worker
    if not worker.enqueue_all(targets, event_type, data, resolver=resolver, conn_factory=conn_factory):
        return []
    return [t["id"] for t in targets]
