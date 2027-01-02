"""Scoped Bearer REST API v1 (/api/v1/*) + admin limits, outgoing webhooks, and automation API token endpoints (/api/gw/*).

Security invariants:
  * Raw tokens have prefix ``ksk_v1_<random>`` (240 bits of entropy) and are returned ONCE at creation with
    ``Cache-Control: no-store``.
  * Disk store ``/etc/kaskad/api_tokens.json`` (mode ``0600``) holds ONLY the ``sha256`` hex digest, ``prefix``,
    ``last4``, ``name``, ``scopes``, ``created_at``, ``last_used_at``, and ``expires_at`` — never the raw token.
  * ``authenticate_bearer(req, required_scope=None)`` compares the SHA-256 digest against EVERY stored token in
    constant time using ``hmac.compare_digest`` without early exit, enforces expiration and scopes, and serves as
    the shared authentication hook for ``/api/v1/*`` and Stream 2D's ``/api/v1/mcp``.
"""

import base64
import binascii
import contextlib
import hashlib
import hmac
import json
import os
import re
import threading
import time

from .. import __version__, paths, snapshot, state, sysrun, util
from ..errors import USAGE, KaskadError
from ..gw import limits, metrics, model
from ..i18n import tr
from ..notify import webhooks
from . import api, sse, userpage
from .routes import HttpError, Response, core_error, json_response, route


class ValidationError(KaskadError):
    code = USAGE


class NotFoundError(model.NotFound):
    pass

VERSION = 1
TOKEN_PREFIX = "ksk_v1_"
MAX_TOKENS = 64
NAME_MAX = 80
LAST_USED_FLUSH_S = 60
LOCK_TIMEOUT = 5.0

FAIL_MAX = 30
FAIL_WINDOW_S = 300.0
BAN_S = 300.0
GUARD_TABLE_MAX = 2048

SCOPES = (
    "health:read",
    "metrics:read",
    "users:read",
    "users:write",
    "limits:write",
    "exits:read",
    "exits:write",
    "mcp:read",
    "mcp:operator",
)
ALL_SCOPES = SCOPES
VALID_SCOPES = frozenset(SCOPES)

_SCOPE_IMPLIES = {
    "users:write": ("users:read",),
    "exits:write": ("exits:read",),
    "mcp:operator": ("mcp:read",),
}

_TOK_ID_RE = re.compile(r"^tok-[0-9a-f]{8}$")
_RAW_TOK_RE = re.compile(r"^ksk_v1_[A-Za-z0-9_-]{24,80}$")
_HEX64_RE = re.compile(r"^[0-9a-f]{64}$")
_CTRL_RE = re.compile(r"[\x00-\x1f\x7f]")
_DUMMY_DIGEST = b"0" * 64

_LAST_USED_LOCK = threading.Lock()
_LAST_USED_MEM = {}     # tok_id -> last_used_at (in-memory overlay between disk flushes)
_LAST_USED_DISK = {}    # tok_id -> last flushed timestamp


def tokens_path():
    return paths.P("/etc/kaskad/api_tokens.json")


@contextlib.contextmanager
def _maybe_locked(timeout=LOCK_TIMEOUT):
    if state.held():
        yield
    else:
        with state.locked(timeout=timeout):
            yield


class _BearerGuards(object):
    """Per-IP brute-force rate limiter for failed Bearer token attempts."""

    def __init__(self):
        self._lock = threading.Lock()
        self.reset()

    def reset(self):
        with self._lock:
            self._misses = {}
            self._banned = {}

    def banned(self, ip):
        key = userpage.ip_key(ip or "-")
        now = time.monotonic()
        with self._lock:
            until = self._banned.get(key)
            if until is None:
                return False
            if until <= now:
                del self._banned[key]
                return False
            return True

    def miss(self, ip):
        key = userpage.ip_key(ip or "-")
        now = time.monotonic()
        with self._lock:
            stamps = [t for t in self._misses.get(key, ()) if now - t < FAIL_WINDOW_S]
            stamps.append(now)
            self._misses[key] = stamps
            if len(self._misses) > GUARD_TABLE_MAX:
                self._misses.pop(next(iter(self._misses)))
            if len(stamps) >= FAIL_MAX:
                self._banned[key] = now + BAN_S
                self._misses.pop(key, None)
                if len(self._banned) > GUARD_TABLE_MAX:
                    self._banned.pop(next(iter(self._banned)))
                return True
            return False


BEARER_GUARDS = _BearerGuards()


def _new_tok_id():
    return "tok-%s" % binascii.hexlify(os.urandom(4)).decode("ascii")


def _new_raw_token():
    rand = base64.urlsafe_b64encode(os.urandom(30)).decode("ascii").rstrip("=")
    return TOKEN_PREFIX + rand


def _normalize_scopes(raw_scopes):
    if not isinstance(raw_scopes, (list, tuple, set)):
        return []
    out = []
    for s in raw_scopes:
        v = str(s or "").strip()
        if v in SCOPES and v not in out:
            out.append(v)
    return out


def expand_scopes(scopes):
    """Return effective scope set including implied read scopes (e.g. ``mcp:operator`` -> ``mcp:read``)."""
    eff = set()
    for s in scopes or ():
        if s in SCOPES:
            eff.add(s)
            for imp in _SCOPE_IMPLIES.get(s, ()):
                eff.add(imp)
    return eff


def has_scope(token_scopes, required_scope):
    """Check whether ``token_scopes`` satisfies ``required_scope`` (None, str, or iterable of alternative scopes)."""
    if required_scope is None:
        return True
    eff = expand_scopes(token_scopes)
    if isinstance(required_scope, str):
        return required_scope in eff
    return any(s in eff for s in required_scope)


def _normalize_token_rec(raw):
    if not isinstance(raw, dict):
        return None
    tid = raw.get("id")
    digest = raw.get("sha256")
    if not isinstance(tid, str) or not _TOK_ID_RE.match(tid):
        return None
    if not isinstance(digest, str) or not _HEX64_RE.match(digest):
        return None
    name = _CTRL_RE.sub("", str(raw.get("name") or "")).strip()[:NAME_MAX]
    if not name:
        return None
    scopes = _normalize_scopes(raw.get("scopes"))
    if not scopes:
        return None
    last4 = re.sub(r"[^A-Za-z0-9_-]", "", str(raw.get("last4") or ""))[-4:] or "0000"
    ca = raw.get("created_at")
    ca = int(ca) if isinstance(ca, int) and not isinstance(ca, bool) and ca > 0 else 0
    lua = raw.get("last_used_at")
    lua = int(lua) if isinstance(lua, int) and not isinstance(lua, bool) and lua > 0 else None
    exp = raw.get("expires_at")
    exp = int(exp) if isinstance(exp, int) and not isinstance(exp, bool) and exp > 0 else None
    return {
        "id": tid,
        "name": name,
        "sha256": digest,
        "prefix": TOKEN_PREFIX,
        "last4": last4,
        "scopes": scopes,
        "created_at": ca,
        "last_used_at": lua,
        "expires_at": exp,
    }


def _load_direct():
    raw = util.read_text(tokens_path())
    if not raw:
        return {"version": VERSION, "tokens": []}
    try:
        doc = json.loads(raw)
    except ValueError:
        return {"version": VERSION, "tokens": []}
    if not isinstance(doc, dict) or not isinstance(doc.get("tokens"), list):
        return {"version": VERSION, "tokens": []}
    items = []
    seen = set()
    for it in doc["tokens"]:
        norm = _normalize_token_rec(it)
        if norm and norm["id"] not in seen:
            seen.add(norm["id"])
            items.append(norm)
    return {"version": VERSION, "tokens": items}


def _save_direct(store):
    path = tokens_path()
    util.ensure_dir(os.path.dirname(path), 0o700)
    clean = []
    for it in store.get("tokens") or []:
        norm = _normalize_token_rec(it)
        if norm:
            clean.append(norm)
    util.atomic_write(path, util.json_text({"version": VERSION, "tokens": clean}), 0o600)
    snapshot.bump()


def _load_cached():
    doc = snapshot.read_json(tokens_path())
    if not isinstance(doc, dict) or not isinstance(doc.get("tokens"), list):
        return []
    out = []
    for it in doc["tokens"]:
        norm = _normalize_token_rec(it)
        if norm:
            out.append(norm)
    return out


def _public_token_view(rec, now=None):
    now = int(time.time() if now is None else now)
    tid = rec["id"]
    with _LAST_USED_LOCK:
        mem_lu = _LAST_USED_MEM.get(tid)
    lua = max(rec["last_used_at"] or 0, mem_lu or 0) or None
    exp = rec["expires_at"]
    return {
        "id": tid,
        "name": rec["name"],
        "prefix": TOKEN_PREFIX,
        "last4": rec["last4"],
        "masked": "%s••••%s" % (TOKEN_PREFIX, rec["last4"]),
        "scopes": list(rec["scopes"]),
        "created_at": rec["created_at"],
        "last_used_at": lua,
        "expires_at": exp,
        "expired": bool(exp and now >= exp),
    }


def list_tokens(now=None):
    """Return safe metadata list of all API tokens (never raw tokens or SHA-256 digests)."""
    now = int(time.time() if now is None else now)
    return [_public_token_view(rec, now=now) for rec in _load_cached()]


def create_token(payload, now=None):
    """Create a scoped Bearer API token (``ksk_v1_<random>``), persist ONLY its SHA-256 digest in mode ``0600``,
    and return ``{"token": raw_token_once, "item": public_view}``."""
    if not isinstance(payload, dict):
        payload = {}
    now = int(time.time() if now is None else now)
    name = _CTRL_RE.sub("", str(payload.get("name") or "")).strip()
    if not 1 <= len(name) <= NAME_MAX:
        raise ValidationError(tr("apiv1.err.bad_name"))
    scopes = _normalize_scopes(payload.get("scopes"))
    if not scopes:
        raise ValidationError(tr("apiv1.err.bad_scopes"))

    exp = None
    if isinstance(payload.get("expires_at"), (bool, float)):
        raise ValidationError(tr("apiv1.err.bad_expires"))
    if payload.get("expires_at") not in (None, "", 0, "0"):
        try:
            exp = limits.parse_expires_at(payload["expires_at"])
            if exp is None:
                raise ValidationError(tr("apiv1.err.bad_expires"))
        except (ValidationError, limits.ValidationError):
            raise ValidationError(tr("apiv1.err.bad_expires"))
    elif "expires_days" in payload:
        raw_days = payload["expires_days"]
        if not isinstance(raw_days, (str, int)) or not re.fullmatch(r"[0-9]{1,4}", str(raw_days)):
            raise ValidationError(tr("apiv1.err.bad_expires"))
        days = int(raw_days)
        if days > 3650:
            raise ValidationError(tr("apiv1.err.bad_expires"))
        if days:
            exp = now + days * 86400

    raw_token = _new_raw_token()
    digest = hashlib.sha256(raw_token.encode("ascii")).hexdigest()
    last4 = raw_token[-4:]

    with _maybe_locked():
        store = _load_direct()
        if len(store["tokens"]) >= MAX_TOKENS:
            raise ValidationError(tr("apiv1.err.token_max", max=MAX_TOKENS))
        existing_ids = set(x["id"] for x in store["tokens"])
        tid = _new_tok_id()
        while tid in existing_ids:
            tid = _new_tok_id()
        rec = _normalize_token_rec({
            "id": tid,
            "name": name,
            "sha256": digest,
            "prefix": TOKEN_PREFIX,
            "last4": last4,
            "scopes": scopes,
            "created_at": now,
            "last_used_at": None,
            "expires_at": exp,
        })
        store["tokens"].append(rec)
        _save_direct(store)

    util.log_tr("apiv1.log.token_created", name=name, id=tid, scopes=", ".join(scopes))
    return {"token": raw_token, "item": _public_token_view(rec, now=now)}


def revoke_token(tid):
    """Immediately revoke and delete API token ``tid``."""
    with _maybe_locked():
        store = _load_direct()
        victim = next((x for x in store["tokens"] if x["id"] == tid), None)
        if victim is None:
            raise NotFoundError(tr("apiv1.err.token_not_found", id=str(tid)))
        store["tokens"] = [x for x in store["tokens"] if x["id"] != tid]
        _save_direct(store)
    with _LAST_USED_LOCK:
        _LAST_USED_MEM.pop(tid, None)
        _LAST_USED_DISK.pop(tid, None)
    util.log_tr("apiv1.log.token_revoked", name=victim["name"], id=tid)
    return True


def _touch_last_used(rec, now):
    tid = rec["id"]
    should_flush = False
    with _LAST_USED_LOCK:
        _LAST_USED_MEM[tid] = now
        prev = _LAST_USED_DISK.get(tid, rec.get("last_used_at") or 0)
        if prev == 0 or now - prev >= LAST_USED_FLUSH_S:
            _LAST_USED_DISK[tid] = now
            should_flush = True
    if should_flush and not state.held():
        try:
            with _maybe_locked(timeout=1.0):
                store = _load_direct()
                target = next((x for x in store["tokens"] if x["id"] == tid), None)
                if target is not None:
                    target["last_used_at"] = now
                    _save_direct(store)
        except Exception:  # noqa: BLE001 — debounced telemetry never fails an API call
            pass


def extract_raw_bearer(req):
    """Extract raw token string from ``Authorization: Bearer <token>`` without prefix filtering
    and without recording a ``BEARER_GUARDS`` miss. Accepts either a ``Request`` or a headers ``dict``.
    Returns ``""`` when no valid Bearer header is present."""
    headers = req if isinstance(req, dict) else (getattr(req, "headers", None) or {})
    if not isinstance(headers, dict):
        return ""
    raw = headers.get("authorization")
    if raw is None:
        for k, v in headers.items():
            if isinstance(k, str) and k.lower() == "authorization":
                raw = v
                break
    if not isinstance(raw, str):
        return ""
    parts = raw.strip().split(None, 1)
    if len(parts) != 2 or parts[0].lower() != "bearer":
        return ""
    tok = parts[1].strip()
    if not tok or _CTRL_RE.search(tok) or any(ch.isspace() for ch in tok):
        return ""
    return tok


def _extract_bearer(headers):
    tok = extract_raw_bearer(headers)
    if not tok or not _RAW_TOK_RE.match(tok):
        return None
    return tok


def authenticate_bearer(req, required_scope=None, now=None):
    """Authenticate ``Authorization: Bearer ksk_v1_...`` in constant time and verify ``required_scope``.
    Public entry point shared by ``/api/v1/*`` and ``/api/v1/mcp``.
    Returns the public token metadata dict on success; raises ``HttpError(401|403|429)`` on failure."""
    now = int(time.time() if now is None else now)
    ip = getattr(req, "client_ip", "") or "-"
    if BEARER_GUARDS.banned(ip):
        raise HttpError(429, tr("apiv1.err.rate_limited"), code="rate_limited", data={"retry_after": 60})

    raw_tok = _extract_bearer(getattr(req, "headers", None) or {})
    if raw_tok is None:
        BEARER_GUARDS.miss(ip)
        raise HttpError(401, tr("apiv1.err.unauthorized"), code="unauthorized")

    cand_digest = hashlib.sha256(raw_tok.encode("ascii")).hexdigest().encode("ascii")
    tokens = _load_cached()

    matched = None
    if not tokens:
        hmac.compare_digest(_DUMMY_DIGEST, cand_digest)
    else:
        for rec in tokens:
            if hmac.compare_digest(rec["sha256"].encode("ascii"), cand_digest):
                matched = rec

    if matched is None or (matched["expires_at"] is not None and now >= matched["expires_at"]):
        BEARER_GUARDS.miss(ip)
        raise HttpError(401, tr("apiv1.err.unauthorized"), code="unauthorized")

    if not has_scope(matched["scopes"], required_scope):
        if isinstance(required_scope, str):
            want = required_scope
        elif isinstance(required_scope, set):
            want = " | ".join(sorted(str(s) for s in required_scope))
        else:
            want = " | ".join(str(s) for s in (required_scope or ()))
        raise HttpError(403, tr("apiv1.err.insufficient_scope", scope=want), code="insufficient_scope")

    _touch_last_used(matched, now)
    return _public_token_view(matched, now=now)


def _v1_json(obj, status=200):
    return json_response(obj, status=status, headers={
        "Cache-Control": "no-store",
        "X-Content-Type-Options": "nosniff",
    })


def _handle_core_err(e):
    if isinstance(e, model.NotFound):
        raise HttpError(404, util.redact(str(e)), code="not_found")
    if getattr(e, "code", None) == USAGE:
        raise HttpError(400, util.redact(str(e)), code="bad_request")
    raise core_error(e)


# ── Public Scoped Bearer REST Endpoints (/api/v1/*) ──────────────────────────

@route("GET", r"/api/v1/health", auth="public")
def v1_health(req):
    authenticate_bearer(req, required_scope="health:read")
    st = snapshot.read_json(paths.state()) or {}
    live_doc = snapshot.read_json(paths.live_json()) or {}
    gw_live = live_doc.get("gateway") if isinstance(live_doc.get("gateway"), dict) else {}
    exits_live = live_doc.get("exits") if isinstance(live_doc.get("exits"), dict) else {}
    host_live = live_doc.get("host") if isinstance(live_doc.get("host"), dict) else {}
    alive_exits = sum(1 for x in exits_live.values() if isinstance(x, dict) and x.get("alive"))
    return _v1_json({
        "ok": True,
        "version": __version__,
        "gateway": {
            "enabled": model.enabled(st),
            "problems": len(gw_live.get("problems") or []),
            "services": gw_live.get("services") or {},
        },
        "exits": {
            "total": len(exits_live),
            "alive": alive_exits,
        },
        "host": {
            "cpu": host_live.get("cpu"),
            "mem_total": host_live.get("mem_total"),
            "mem_used": host_live.get("mem_used"),
            "uptime": host_live.get("uptime"),
        },
        "ts": int(time.time()),
    })


@route("GET", r"/api/v1/metrics", auth="public")
def v1_metrics(req):
    authenticate_bearer(req, required_scope="metrics:read")
    rng = req.query.get("range") or "1d"
    if rng not in ("1d", "7d", "30d", "90d"):
        raise HttpError(400, tr("limits.err.bad_range"), code="bad_range")
    st = snapshot.read_json(paths.state()) or {}
    all_devs = [d["id"] for d in model.devices(st) if d.get("id")]
    traffic = metrics.user_series(all_devs, rng=rng)
    host_hist = metrics.host_history("90d" if rng == "30d" else rng)
    return _v1_json({
        "ok": True,
        "range": rng,
        "traffic": {
            "charts": traffic["charts"],
            "step": traffic["step"],
            "t0": traffic["t0"],
            "t1": traffic["t1"],
            "n": traffic["n"],
            "total_rx": traffic["total_rx"],
            "total_tx": traffic["total_tx"],
            "total_bytes": traffic["total_bytes"],
            "avg_day_bytes": traffic["avg_day_bytes"],
            "peak_bytes": traffic["peak_bytes"],
        },
        "host_points": len(host_hist.get("points") or []),
        "users_total": len(model.users(st)),
        "devices_total": len(all_devs),
    })


@route("GET", r"/api/v1/users", auth="public")
def v1_users(req):
    authenticate_bearer(req, required_scope="users:read")
    items = limits.all_statuses()
    return _v1_json({"ok": True, "users": items})


@route("GET", r"/api/v1/users/(?P<uid>u-[0-9a-f]{8})/limits", auth="public")
def v1_user_limits_get(req):
    authenticate_bearer(req, required_scope=("users:read", "limits:write"))
    uid = req.match.group("uid")
    try:
        doc = limits.user_status(uid)
    except KaskadError as e:
        _handle_core_err(e)
    return _v1_json(dict(doc, ok=True))


def _changed():
    snapshot.bump()
    sse.HUB.poke()


def _v1_runner():
    return api.RUNNER or sysrun.default_runner()


@route("PUT", r"/api/v1/users/(?P<uid>u-[0-9a-f]{8})/limits", auth="public")
@api.answer_first
def v1_user_limits_put(req):
    authenticate_bearer(req, required_scope="limits:write")
    uid = req.match.group("uid")
    body = req.json()
    try:
        doc = limits.set_user_limits(uid, body, runner=_v1_runner())
    except KaskadError as e:
        _handle_core_err(e)
    finally:
        _changed()
    return _v1_json(dict(doc, ok=True))


@route("POST", r"/api/v1/users/(?P<uid>u-[0-9a-f]{8})/reset-quota", auth="public")
@route("POST", r"/api/v1/users/(?P<uid>u-[0-9a-f]{8})/reset", auth="public")
@api.answer_first
def v1_user_reset_quota(req):
    authenticate_bearer(req, required_scope="limits:write")
    uid = req.match.group("uid")
    body = req.json() if req.body else {}
    try:
        doc = limits.reset_quota(uid, resume=bool(body.get("resume")), runner=_v1_runner())
    except KaskadError as e:
        _handle_core_err(e)
    finally:
        _changed()
    return _v1_json(dict(doc, ok=True))


@route("POST", r"/api/v1/users/(?P<uid>u-[0-9a-f]{8})/extend", auth="public")
@api.answer_first
def v1_user_extend(req):
    authenticate_bearer(req, required_scope="limits:write")
    uid = req.match.group("uid")
    body = req.json() if req.body else {}
    days = body.get("days", 30)
    try:
        doc = limits.extend_expiry(uid, days=days, resume=bool(body.get("resume", True)), runner=_v1_runner())
    except KaskadError as e:
        _handle_core_err(e)
    finally:
        _changed()
    return _v1_json(dict(doc, ok=True))


# ── Admin Session Endpoints (/api/gw/limits*, /api/gw/webhooks*, /api/gw/tokens*) ──

@route("GET", r"/api/gw/limits")
def admin_limits_overview(req):
    st = snapshot.read_json(paths.state()) or {}
    users = limits.all_statuses(st=st)
    pages = dict((r["user"], r) for r in userpage.pages())
    for item in users:
        uid = item["user"]["id"]
        pg = pages.get(uid)
        item["page"] = {"enabled": bool(pg), "path": pg["path"] if pg else None, "url": pg["url"] if pg else None}
    return _v1_json({
        "ok": True,
        "users": users,
        "webhooks": webhooks.list_webhooks(),
        "tokens": list_tokens(),
        "scopes": list(SCOPES),
        "webhook_events": [e for e in webhooks.EVENTS if e != "webhook.test"],
    })


@route("POST", r"/api/gw/limits/evaluate")
@api.answer_first
def admin_limits_evaluate(req):
    try:
        res = limits.evaluate_all(runner=api.runner())
    finally:
        _changed()
    return _v1_json(res)


@route("GET", r"/api/gw/users/(?P<uid>u-[0-9a-f]{8})/limits")
@route("GET", r"/api/gw/limits/(?P<uid>u-[0-9a-f]{8})")
def admin_user_limits_get(req):
    uid = req.match.group("uid")
    try:
        doc = limits.user_status(uid)
    except KaskadError as e:
        _handle_core_err(e)
    return _v1_json(dict(doc, ok=True))


@route("PUT", r"/api/gw/users/(?P<uid>u-[0-9a-f]{8})/limits")
@route("PUT", r"/api/gw/limits/(?P<uid>u-[0-9a-f]{8})")
@api.answer_first
def admin_user_limits_put(req):
    uid = req.match.group("uid")
    body = req.json()
    try:
        doc = limits.set_user_limits(uid, body, runner=api.runner())
    except KaskadError as e:
        _handle_core_err(e)
    finally:
        _changed()
    return _v1_json(dict(doc, ok=True))


@route("GET", r"/api/gw/ugroups/(?P<gid>ug-[a-z0-9-]{1,24})/limits")
def admin_ugroup_limits_get(req):
    gid = req.match.group("gid")
    st = snapshot.read_json(paths.state()) or {}
    try:
        own = limits.get_group_limits(gid)
        summary = limits.group_traffic_summary(st, gid)
    except KaskadError as e:
        _handle_core_err(e)
    return _v1_json(dict(summary, own=own, ok=True))


@route("PUT", r"/api/gw/ugroups/(?P<gid>ug-[a-z0-9-]{1,24})/limits")
@api.answer_first
def admin_ugroup_limits_put(req):
    gid = req.match.group("gid")
    body = req.json()
    try:
        own = limits.set_group_limits(gid, body)
        st = snapshot.read_json(paths.state()) or {}
        summary = limits.group_traffic_summary(st, own["id"])
    except KaskadError as e:
        _handle_core_err(e)
    finally:
        _changed()
    return _v1_json(dict(summary, own=own, ok=True))


@route("GET", r"/api/gw/templates/(?P<tid>t-[a-z0-9-]{1,24})/limits")
def admin_template_limits_get(req):
    tid = req.match.group("tid")
    try:
        doc = limits.get_template_limits(tid)
    except KaskadError as e:
        _handle_core_err(e)
    return _v1_json(dict(doc, ok=True))


@route("PUT", r"/api/gw/templates/(?P<tid>t-[a-z0-9-]{1,24})/limits")
@api.answer_first
def admin_template_limits_put(req):
    tid = req.match.group("tid")
    body = req.json()
    try:
        doc = limits.set_template_limits(tid, body)
    except KaskadError as e:
        _handle_core_err(e)
    finally:
        _changed()
    return _v1_json(dict(doc, ok=True))


@route("GET", r"/api/gw/devices/(?P<did>d-[0-9a-f]{6,12})/limits")
def admin_device_limits_get(req):
    did = req.match.group("did")
    try:
        doc = limits.get_device_limits(did)
    except KaskadError as e:
        _handle_core_err(e)
    return _v1_json(dict(doc, ok=True))


@route("PUT", r"/api/gw/devices/(?P<did>d-[0-9a-f]{6,12})/limits")
@api.answer_first
def admin_device_limits_put(req):
    did = req.match.group("did")
    body = req.json()
    try:
        doc = limits.set_device_limits(did, body, runner=api.runner())
    except KaskadError as e:
        _handle_core_err(e)
    finally:
        _changed()
    return _v1_json(dict(doc, ok=True))


@route("POST", r"/api/gw/users/(?P<uid>u-[0-9a-f]{8})/limits/reset")
@route("POST", r"/api/gw/limits/(?P<uid>u-[0-9a-f]{8})/reset")
@api.answer_first
def admin_user_limits_reset(req):
    uid = req.match.group("uid")
    body = req.json() if req.body else {}
    try:
        doc = limits.reset_quota(uid, resume=bool(body.get("resume", True)), runner=api.runner())
    except KaskadError as e:
        _handle_core_err(e)
    finally:
        _changed()
    return _v1_json(dict(doc, ok=True))


@route("POST", r"/api/gw/users/(?P<uid>u-[0-9a-f]{8})/limits/extend")
@route("POST", r"/api/gw/limits/(?P<uid>u-[0-9a-f]{8})/extend")
@api.answer_first
def admin_user_limits_extend(req):
    uid = req.match.group("uid")
    body = req.json() if req.body else {}
    days = body.get("days", 30)
    try:
        doc = limits.extend_expiry(uid, days=days, resume=bool(body.get("resume", True)), runner=api.runner())
    except KaskadError as e:
        _handle_core_err(e)
    finally:
        _changed()
    return _v1_json(dict(doc, ok=True))


@route("GET", r"/api/gw/users/(?P<uid>u-[0-9a-f]{8})/stats")
@route("GET", r"/api/gw/users/(?P<uid>u-[0-9a-f]{8})/stats\.csv")
def admin_user_stats(req):
    uid = req.match.group("uid")
    rng = req.query.get("range") or "90d"
    fmt = (req.query.get("format") or "").strip().lower()
    if req.path.endswith(".csv"):
        fmt = "csv"
    try:
        if fmt == "csv":
            csv_text = limits.stats_csv(uid, rng=rng)
            fname = "kaskad-%s-%s.csv" % (uid, rng)
            return Response(200, csv_text.encode("utf-8"), {
                "Content-Type": "text/csv; charset=utf-8",
                "Cache-Control": "no-store",
                "X-Content-Type-Options": "nosniff",
                "Content-Disposition": 'attachment; filename="%s"' % fname,
            })
        doc = limits.user_stats(uid, rng=rng)
    except KaskadError as e:
        _handle_core_err(e)
    return _v1_json(dict(doc, ok=True))


@route("GET", r"/api/gw/webhooks")
def admin_webhooks_list(req):
    return _v1_json({"ok": True, "items": webhooks.list_webhooks(),
                     "events": [e for e in webhooks.EVENTS if e != "webhook.test"]})


@route("POST", r"/api/gw/webhooks")
def admin_webhooks_create(req):
    body = req.json()
    try:
        created = webhooks.create_webhook(body)
    except KaskadError as e:
        _handle_core_err(e)
    return _v1_json({"ok": True, "webhook": created["webhook"], "secret_once": created["secret_once"]}, status=201)


@route("PUT", r"/api/gw/webhooks/(?P<wid>wh-[0-9a-f]{8})")
def admin_webhooks_update(req):
    wid = req.match.group("wid")
    body = req.json()
    try:
        updated = webhooks.update_webhook(wid, body)
    except KaskadError as e:
        _handle_core_err(e)
    return _v1_json({"ok": True, "webhook": updated})


@route("DELETE", r"/api/gw/webhooks/(?P<wid>wh-[0-9a-f]{8})")
def admin_webhooks_delete(req):
    wid = req.match.group("wid")
    try:
        webhooks.delete_webhook(wid)
    except KaskadError as e:
        _handle_core_err(e)
    return _v1_json({"ok": True, "deleted": wid})


@route("POST", r"/api/gw/webhooks/(?P<wid>wh-[0-9a-f]{8})/test")
def admin_webhooks_test(req):
    wid = req.match.group("wid")
    try:
        res = webhooks.test_webhook(wid)
    except KaskadError as e:
        _handle_core_err(e)
    return _v1_json(res)


@route("GET", r"/api/gw/tokens")
def admin_tokens_list(req):
    return _v1_json({"ok": True, "items": list_tokens(), "scopes": list(SCOPES)})


@route("POST", r"/api/gw/tokens")
def admin_tokens_create(req):
    body = req.json()
    try:
        created = create_token(body)
    except KaskadError as e:
        _handle_core_err(e)
    return _v1_json({"ok": True, "token": created["token"], "item": created["item"]}, status=201)


@route("DELETE", r"/api/gw/tokens/(?P<tid>tok-[0-9a-f]{8})")
def admin_tokens_revoke(req):
    tid = req.match.group("tid")
    try:
        revoke_token(tid)
    except KaskadError as e:
        _handle_core_err(e)
    return _v1_json({"ok": True, "revoked": tid})
