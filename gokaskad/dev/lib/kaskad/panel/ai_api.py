"""Panel HTTP Endpoints for Streamable MCP (``/api/v1/mcp``) & Built-in AI Operator (``/api/gw/ai/*``).

Routes registered via ``kaskad.panel.routes.route``:
- ``POST /api/v1/mcp``             : Streamable HTTP JSON-RPC 2.0 MCP server (Bearer token + scopes)
- ``GET  /api/v1/mcp``             : Authenticated MCP Streamable HTTP SSE / capability endpoint
- ``GET  /api/gw/ai/status``       : Full sanitized AI + MCP + Voice + Memory + Smart Chips state
- ``PUT  /api/gw/ai/config``       : Save provider, API key (to secrets.json 0600), model, mode, voice_scope
- ``POST /api/gw/ai/models``       : Live model list discovery for selected provider
- ``POST /api/gw/ai/test``         : Test provider key/endpoint connectivity & RU exit proxy latency
- ``POST /api/gw/ai/chat``         : Execute AI Operator turn (text or voice)
- ``POST /api/gw/ai/confirm``      : Approve or cancel single-use HMAC confirmation card
- ``POST /api/gw/ai/rollback``     : Revert last Autopilot action via 1-click snapshot
- ``POST /api/gw/ai/terminal``     : Start or stop a supervised Autopilot task
- ``POST /api/gw/ai/transcribe``   : Transcribe Web MediaRecorder audio (.webm/.ogg)
- ``GET  /api/gw/ai/memory``       : Inspect ai_memory.db stats, pinned facts, and FTS5 search
- ``POST /api/gw/ai/memory/clear`` : Clear conversation memory & summaries
- ``POST /api/gw/ai/reset``        : Reset AI configuration and delete stored AI keys
- ``POST /api/gw/ai/tokens``       : Create / list / revoke scoped MCP Bearer tokens
- ``POST /api/gw/ai/oauth/start``  : Start OAuth 2.0 PKCE / Device Code sign-in flow
- ``GET  /api/gw/ai/oauth/callback``: Public OAuth 2.0 browser redirect callback (one-time cryptographic state)
- ``POST /api/gw/ai/oauth/complete``: Complete OAuth via pasted callback URL / code / Device poll / auth.json bundle
- ``POST /api/gw/ai/oauth/disconnect``: Disconnect OAuth session and remove OAuth tokens from secrets.json
"""

import base64
import binascii
import html
import importlib
import json
import os
import re
import sys
import threading
import time
from urllib.parse import urlsplit

from .. import paths, state, util
from ..ai import autopilot, dispatcher, memory, oauth, operations, providers, ssh_sandbox, store, voice
from ..bot import config as bot_config
from ..i18n import tr, use_lang
from ..mcp import ext as mcp_ext
from ..mcp import keys as mcp_keys
from ..mcp import server as mcp_server
from .routes import HttpError, Response, json_response, route

MAX_TRANSCRIBE_BYTES = 8 * 1024 * 1024
MCP_HTTP_MAX_INFLIGHT = 8
MCP_HTTP_ACQUIRE_TIMEOUT = 5.0
_MCP_HTTP_SEM = threading.BoundedSemaphore(MCP_HTTP_MAX_INFLIGHT)
_BEARER_VERIFIER = None


def set_bearer_verifier(fn):
    """Optional hook for standalone tests or external token store wiring."""
    global _BEARER_VERIFIER
    _BEARER_VERIFIER = fn


def _req_lang(req):
    q_lang = (req.query or {}).get("lang")
    if q_lang and str(q_lang).lower().startswith("en"):
        return "en"
    if q_lang and str(q_lang).lower().startswith("ru"):
        return "ru"
    panel_lang = str((req.headers or {}).get("x-kaskad-lang") or "").lower()
    if panel_lang in ("en", "ru"):
        return panel_lang
    hdr = str((req.headers or {}).get("accept-language") or "").lower()
    if hdr.startswith("en"):
        return "en"
    return "ru"


def _extract_bearer(req):
    auth = str((req.headers or {}).get("authorization") or "").strip()
    if not auth:
        return ""
    parts = auth.split(None, 1)
    if len(parts) != 2 or parts[0].lower() != "bearer":
        return ""
    return parts[1].strip()


def _load_apiv1():
    if "kaskad.panel.apiv1" in sys.modules:
        return sys.modules["kaskad.panel.apiv1"]
    try:
        return importlib.import_module("kaskad.panel.apiv1")
    except ImportError:
        return None


def _verify_bearer_token(req, raw_token):
    """Authenticate Bearer token via pluggable verifier, unified kaskad.panel.apiv1 (ksk_v1_), or legacy ai.store."""
    lang = _req_lang(req)
    if not raw_token:
        return None

    if callable(_BEARER_VERIFIER):
        res = _BEARER_VERIFIER(raw_token)
        if not isinstance(res, dict) or res.get("ok") is False:
            return None
        norm = sorted(mcp_ext.normalize_scopes(res.get("scopes") or []) or ())
        if not norm:
            raise HttpError(403, tr("ai.err.scope_denied", lang, tool="mcp", scope="mcp:read"), code="insufficient_scope")
        return dict(res, ok=True, scopes=norm)

    apiv1 = _load_apiv1()
    if apiv1 is not None:
        v1_prefix = getattr(apiv1, "TOKEN_PREFIX", "ksk_v1_")
        has_guards = hasattr(apiv1, "BEARER_GUARDS")
        # Branch BEFORE calling apiv1.authenticate_bearer so valid legacy ksk_mcp_ tokens
        # never trigger apiv1.BEARER_GUARDS.miss(ip) (preventing 429 IP self-ban after 30 calls).
        if raw_token.startswith(v1_prefix) or (not has_guards and not raw_token.startswith("ksk_mcp_")):
            fn = getattr(apiv1, "authenticate_bearer", None)
            if callable(fn):
                try:
                    info = fn(req, required_scope=("mcp:read", "mcp:operator"))
                except TypeError:
                    info = fn(req)
                if isinstance(info, dict) and info.get("ok", True):
                    raw_scopes = info.get("scopes") or info.get("scope") or []
                    if isinstance(raw_scopes, str):
                        raw_scopes = raw_scopes.split()
                    norm = sorted(mcp_ext.normalize_scopes(raw_scopes) or ())
                    if not norm:
                        raise HttpError(
                            403,
                            tr("ai.err.scope_denied", lang, tool="mcp", scope="mcp:read"),
                            code="insufficient_scope",
                        )
                    return {
                        "ok": True,
                        "id": str(info.get("id") or "apiv1"),
                        "name": str(info.get("name") or "api-v1"),
                        "scopes": norm,
                    }
                return None

    res = store.verify_mcp_token(raw_token)
    if isinstance(res, dict):
        if res.get("insufficient_scope"):
            raise HttpError(403, tr("ai.err.scope_denied", lang, tool="mcp", scope="mcp:read"), code="insufficient_scope")
        return res

    # Record brute-force miss on apiv1 guard ONLY when both stores rejected the token
    if apiv1 is not None and hasattr(apiv1, "BEARER_GUARDS"):
        ip = getattr(req, "client_ip", "") or "-"
        if apiv1.BEARER_GUARDS.banned(ip):
            raise HttpError(429, "Too Many Requests", code="rate_limited")
        apiv1.BEARER_GUARDS.miss(ip)
    return None


def _mcp_http_error_response(err):
    rpc_code = mcp_ext.SCOPE_DENIED_CODE if err.status == 403 else -32000
    body = {
        "ok": False,
        "code": err.code or ("insufficient_scope" if err.status == 403 else "unauthorized"),
        "error": err.text,
        "jsonrpc": "2.0",
        "id": None,
    }
    body["error_detail"] = {"code": rpc_code, "message": err.text}
    headers = {}
    if err.status == 401:
        headers["WWW-Authenticate"] = 'Bearer realm="kaskad-mcp"'
    return json_response(body, status=err.status, headers=headers)


def _unified_list_mcp_tokens():
    out = []
    apiv1 = _load_apiv1()
    if apiv1 is not None and callable(getattr(apiv1, "list_tokens", None)):
        for rec in apiv1.list_tokens():
            if not isinstance(rec, dict):
                continue
            r_scopes = rec.get("scopes") or []
            if {"mcp:read", "mcp:operator"}.intersection(r_scopes):
                out.append({
                    "id": str(rec.get("id") or ""),
                    "name": str(rec.get("name") or "mcp-client"),
                    "masked": str(rec.get("masked") or ""),
                    "expired": bool(rec.get("expired")),
                    "expires_at": rec.get("expires_at"),
                    "scopes": list(r_scopes),
                    "created_at": int(rec.get("created_at") or 0),
                    "last_used_at": int(rec.get("last_used_at") or 0),
                })
    out.extend(store.list_mcp_tokens())
    return out


def _unified_create_mcp_token(name, scopes):
    norm = sorted(mcp_ext.normalize_scopes(scopes) or ())
    if not norm:
        raise HttpError(400, tr("ai.err.bad_field", field="scopes"))
    apiv1 = _load_apiv1()
    if apiv1 is not None and callable(getattr(apiv1, "create_token", None)):
        v1_scopes = ["mcp:read"]
        for s in norm:
            if s not in v1_scopes and s in getattr(apiv1, "SCOPES", ()):
                v1_scopes.append(s)
        try:
            created = apiv1.create_token({"name": name or "mcp-http", "scopes": v1_scopes})
        except Exception as exc:  # noqa: BLE001
            raise HttpError(400, util.redact(str(exc)))
        item = dict(created.get("item") or {})
        item["token"] = created["token"]
        return item
    return store.create_mcp_token(name=name, scopes=norm)


def _unified_revoke_mcp_token(tid):
    apiv1 = _load_apiv1()
    if tid.startswith("tok-") and apiv1 is not None and callable(getattr(apiv1, "revoke_token", None)):
        if not any(item.get("id") == tid for item in _unified_list_mcp_tokens()):
            return False
        try:
            return bool(apiv1.revoke_token(tid))
        except Exception:  # noqa: BLE001
            return False
    return store.revoke_mcp_token(tid)


def _unauthorized_mcp(lang="ru"):
    body = {
        "jsonrpc": "2.0",
        "id": None,
        "error": {
            "code": -32000,
            "message": tr("ai.err.token_invalid", lang),
        },
    }
    return json_response(
        body,
        status=401,
        headers={"WWW-Authenticate": 'Bearer realm="kaskad-mcp"'},
    )


# ---------------------------------------------------------------------------
# Streamable HTTP MCP Endpoint: POST & GET /api/v1/mcp
# ---------------------------------------------------------------------------

@route("POST", r"/api/v1/mcp", auth="public", csrf=False)
def mcp_http_post(req):
    """Streamable HTTP JSON-RPC 2.0 MCP endpoint with Bearer token scope enforcement."""
    lang = _req_lang(req)
    tok = _extract_bearer(req)
    try:
        auth_info = _verify_bearer_token(req, tok)
    except HttpError as err:
        return _mcp_http_error_response(err)
    if not auth_info:
        return _unauthorized_mcp(lang)

    if not req.body:
        return json_response(
            {"jsonrpc": "2.0", "id": None, "error": {"code": mcp_server.PARSE_ERROR, "message": "Empty request body"}},
            status=400,
        )

    try:
        raw_str = req.body.decode("utf-8")
    except UnicodeDecodeError:
        return json_response(
            {"jsonrpc": "2.0", "id": None, "error": {"code": mcp_server.PARSE_ERROR, "message": "Invalid UTF-8"}},
            status=400,
        )

    if not _MCP_HTTP_SEM.acquire(timeout=MCP_HTTP_ACQUIRE_TIMEOUT):
        rpc_id = None
        try:
            parsed = util.json_in(raw_str)
            if isinstance(parsed, dict) and "id" in parsed:
                rpc_id = parsed.get("id")
        except (ValueError, RecursionError):
            rpc_id = None
        return json_response(
            {
                "jsonrpc": "2.0",
                "id": rpc_id,
                "error": {
                    "code": -32005,
                    "message": tr("ai.err.mcp_busy", lang),
                },
            },
            status=429,
            headers={"Retry-After": "2"},
        )
    try:
        scopes = auth_info.get("scopes") or ["mcp:read"]
        srv, _catalog = dispatcher.get_mcp_runtime(lang=lang, scopes=scopes)
        responses = srv.handle_line(raw_str)
    finally:
        _MCP_HTTP_SEM.release()

    sess_id = str((req.headers or {}).get("mcp-session-id") or "").strip()
    if not re.match(r"\A[A-Za-z0-9_-]{4,64}\Z", sess_id):
        sess_id = "ksk-" + binascii.hexlify(os.urandom(8)).decode("ascii")
    resp_headers = {"Mcp-Session-Id": sess_id}

    if not responses:
        resp_headers["Cache-Control"] = "no-store"
        return Response(202, b"", resp_headers)

    payload = responses[0] if len(responses) == 1 else responses
    payload = store.scrub_secrets(payload)

    accept = str((req.headers or {}).get("accept") or "").lower()
    if "text/event-stream" in accept and "application/json" not in accept:
        sse_data = "event: message\ndata: %s\n\n" % json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
        resp_headers["Content-Type"] = "text/event-stream; charset=utf-8"
        resp_headers["Cache-Control"] = "no-store"
        return Response(200, sse_data.encode("utf-8"), resp_headers)

    return json_response(payload, status=200, headers=resp_headers)


@route("GET", r"/api/v1/mcp", auth="public", csrf=False, head=False)
def mcp_http_get(req):
    """Capability & SSE handshake endpoint for Streamable HTTP MCP clients."""
    lang = _req_lang(req)
    tok = _extract_bearer(req)
    try:
        auth_info = _verify_bearer_token(req, tok)
    except HttpError as err:
        return _mcp_http_error_response(err)
    if not auth_info:
        return _unauthorized_mcp(lang)

    scopes = auth_info.get("scopes") or ["mcp:read"]
    _srv, catalog = dispatcher.get_mcp_runtime(lang=lang, scopes=scopes)
    accept = str((req.headers or {}).get("accept") or "").lower()
    info = {
        "ok": True,
        "transport": "streamable-http",
        "protocolVersion": mcp_server.PROTOCOL_VERSION,
        "serverInfo": {"name": "kaskad-mcp", "version": mcp_server.__version__},
        "scopes": scopes,
        "tools_count": len(catalog.tools_list(scopes=scopes)),
    }
    if "text/event-stream" in accept:
        sse_body = "event: endpoint\ndata: %s\n\n" % json.dumps(info, ensure_ascii=False)
        return Response(
            200,
            sse_body.encode("utf-8"),
            {
                "Content-Type": "text/event-stream; charset=utf-8",
                "Cache-Control": "no-store",
            },
        )
    return json_response(info, status=200)


# ---------------------------------------------------------------------------
# Smart Anomaly / Recent Context Chips & Audit Helpers
# ---------------------------------------------------------------------------

def _count_mcp_audit_7d():
    log_path = os.environ.get("KASKAD_MCP_AUDIT") or os.environ.get("KASKAD_MCP_AUDIT_LOG") or paths.P("/var/log/kaskad-mcp.log")
    if not os.path.isfile(log_path):
        return 0
    cutoff = time.time() - 7 * 86400
    count = 0
    try:
        with open(log_path, "r", encoding="utf-8", errors="replace") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    rec = json.loads(line)
                    ts_val = rec.get("ts")
                    if isinstance(ts_val, (int, float)):
                        if ts_val >= cutoff:
                            count += 1
                    else:
                        count += 1
                except ValueError:
                    count += 1
    except OSError:
        return 0
    return count


def _count_ssh_mcp_keys():
    try:
        items = mcp_keys.list_keys()
        return len(items) if isinstance(items, list) else 0
    except Exception:  # noqa: BLE001
        return 0


_ISO_CC_RE = re.compile(r"^[A-Za-z]{2}$")
_DICT_CC_IN_STR_RE = re.compile(
    r"['\"](?:CODE|CC|ACTUAL|EXPECTED|COUNTRY|ISO)['\"]\s*:\s*['\"]([A-Za-z]{2})['\"]",
    re.IGNORECASE,
)
_OPENAI_APP_CID_RE = re.compile(r"^app_[A-Za-z0-9]{12,128}$")


def _extract_iso_cc(val):
    if isinstance(val, dict):
        lower_map = {str(k or "").strip().lower(): v for k, v in val.items()}
        for key in ("actual", "code", "cc", "expected", "country", "iso"):
            cand = str(lower_map.get(key) or "").strip()
            if _ISO_CC_RE.match(cand):
                return cand.upper()
        return ""
    if isinstance(val, str):
        s = val.strip()
        if _ISO_CC_RE.match(s):
            return s.upper()
        if "{" in s and "}" in s:
            m = _DICT_CC_IN_STR_RE.search(s)
            if m:
                return m.group(1).upper()
    return ""


def _sanitize_label_str(raw_val):
    if raw_val is None:
        return ""
    if isinstance(raw_val, dict):
        cc = _extract_iso_cc(raw_val)
        lower_map = {str(k or "").strip().lower(): v for k, v in raw_val.items()}
        nm = lower_map.get("name") or lower_map.get("label") or ""
        nm_s = str(nm).strip() if not isinstance(nm, (dict, list)) else ""
        return ("%s %s" % (cc, nm_s)).strip() if cc else nm_s
    s = str(raw_val).strip()
    if not s:
        return ""
    extracted_cc = ""
    if "{" in s and "}" in s:
        m = _DICT_CC_IN_STR_RE.search(s)
        if m:
            extracted_cc = m.group(1).upper()
        prev = None
        while prev != s and "{" in s and "}" in s:
            prev = s
            s = re.sub(r"\{[^{}]*\}", " ", s)
    s = s.replace("[object Object]", " ")
    s = re.sub(r"\s+", " ", s).strip(" ·-,\t\r\n")
    if extracted_cc:
        if not s:
            return extracted_cc
        if not s.upper().startswith(extracted_cc + " ") and s.upper() != extracted_cc:
            return "%s %s" % (extracted_cc, s)
    return s


def _clean_exit_label(raw_label, exit_id=""):
    eid = str(exit_id or "").strip()
    if eid:
        try:
            st = state.load()
        except Exception:  # noqa: BLE001
            st = {}
        for cand_id, ex in providers._iter_state_exits(st):
            if str(cand_id) == eid and isinstance(ex, dict):
                cc = _extract_iso_cc(ex.get("country")) or _extract_iso_cc(ex.get("cc"))
                raw_name = ex.get("name")
                clean_name = _sanitize_label_str(raw_name) if not isinstance(raw_name, dict) else ""
                if not clean_name:
                    clean_name = eid
                if cc and not clean_name.upper().startswith(cc + " ") and clean_name.upper() != cc:
                    return ("%s %s" % (cc, clean_name)).strip()
                return clean_name
    return _sanitize_label_str(raw_label)


def _build_smart_chips(lang="ru"):
    """Build 3 live context-aware anomaly/recent prompt chips for the AI Dock."""
    is_en = lang == "en"
    chips = []
    try:
        st = state.load()
    except Exception:  # noqa: BLE001
        st = {}

    from ..gw import exits, latency, live
    now = time.time()
    snap = exits.load_snapshot()
    recs = (snap.get("exits") or {}) if latency.fresh(snap.get("at"), now, live.STALE) else {}
    prefs = dict(providers._iter_state_exits(st))
    for eid, rec in recs.items():
        ex = prefs.get(eid) or {}
        if not isinstance(rec, dict) or ex.get("enabled") is False:
            continue
        name = str(ex.get("name") or eid)
        ping = latency.metrics(rec, now, {"id": eid, "kind": ex.get("kind"), "proto": ex.get("proto")})["rtt"]
        high = ping is not None and ping >= 140
        loss = latency.loss(rec)
        if high or (loss is not None and loss >= 5) or rec.get("state") == "degraded" or "dead" in (rec.get("reasons") or ()):
            label = tr("ai.chip.tcp", lang, name=name, ms=round(ping)) if high else tr("ai.chip.path", lang, name=name)
            chips.append({"kind": "warn", "label": label, "prompt": tr("ai.chip.check_exit", lang, name=name)})
            break

    defaults = (
        [
            {
                "kind": "normal",
                "label": tr("ai.chip.exits", lang),
                "prompt": tr("ai.chip.check_exits", lang),
            },
            {
                "kind": "normal",
                "label": "Create user + key",
                "prompt": "Show active users and help me create a new user with a device key.",
            },
            {
                "kind": "normal",
                "label": "Check routing & rules",
                "prompt": "Check current routing rules, DoH status, and active exit groups.",
            },
        ]
        if is_en
        else [
            {
                "kind": "normal",
                "label": tr("ai.chip.exits", lang),
                "prompt": tr("ai.chip.check_exits", lang),
            },
            {
                "kind": "normal",
                "label": "\u0421\u043e\u0437\u0434\u0430\u0442\u044c \u043f\u043e\u043b\u044c\u0437\u043e\u0432\u0430\u0442\u0435\u043b\u044f",  # i18n: skip
                "prompt": "\u041f\u043e\u043a\u0430\u0436\u0438 \u0441\u043f\u0438\u0441\u043e\u043a \u043f\u043e\u043b\u044c\u0437\u043e\u0432\u0430\u0442\u0435\u043b\u0435\u0439 \u0438 \u043f\u043e\u043c\u043e\u0433\u0438 \u0441\u043e\u0437\u0434\u0430\u0442\u044c \u043d\u043e\u0432\u043e\u0433\u043e \u0441 \u043a\u043b\u044e\u0447\u043e\u043c.",  # i18n: skip
            },
            {
                "kind": "normal",
                "label": "\u041f\u0440\u043e\u0432\u0435\u0440\u0438\u0442\u044c \u043c\u0430\u0440\u0448\u0440\u0443\u0442\u044b",  # i18n: skip
                "prompt": "\u041f\u0440\u043e\u0432\u0435\u0440\u044c \u0442\u0435\u043a\u0443\u0449\u0438\u0435 \u043f\u0440\u0430\u0432\u0438\u043b\u0430 \u043c\u0430\u0440\u0448\u0440\u0443\u0442\u0438\u0437\u0430\u0446\u0438\u0438, DoH \u0438 \u0430\u043a\u0442\u0438\u0432\u043d\u044b\u0435 \u0433\u0440\u0443\u043f\u043f\u044b \u0432\u044b\u0445\u043e\u0434\u043e\u0432.",  # i18n: skip
            },
        ]
    )
    for d in defaults:
        if len(chips) >= 3:
            break
        chips.append(d)
    return chips[:3]


# ---------------------------------------------------------------------------
# Admin Panel AI & MCP Settings / Chat / Voice Endpoints (/api/gw/ai/*)
# ---------------------------------------------------------------------------

@route("GET", r"/api/gw/ai/status")
def ai_status(req):
    lang = _req_lang(req)
    cfg = store.load_config()
    prov = cfg["provider"]
    masked_keys = {}
    has_key = {}
    oauth_map = {}
    for p in store.PROVIDERS:
        k = store.get_api_key(p)
        has_key[p] = bool(k)
        masked_keys[p] = store.mask_secret(k)
        oauth_map[p] = store.oauth_public_status(p, cfg)

    pinfo = providers.resolve_proxy_info(prov, cfg)
    clean_route_label = _clean_exit_label(pinfo.get("exit_label"), pinfo.get("exit_id"))
    mem_enabled = cfg["memory_enabled"]
    mem_stats = dict(memory.stats() or {})
    mem_stats["enabled"] = mem_enabled
    mem_q = str((req.query or {}).get("mem_q") or "").strip()
    mem_results = memory.search_memory(mem_q, limit=8) if mem_q else []
    _srv, catalog = dispatcher.get_mcp_runtime(lang=lang)

    bot_configured = False
    bot_admins = []
    bot_has_proxy = False
    try:
        bcfg = bot_config.load()
        bot_configured = bool(getattr(bcfg, "token", ""))
        raw_admins = list(getattr(bcfg, "admins", ()) or ())
        chat_id = getattr(bcfg, "chat_id", None)
        if chat_id and chat_id not in raw_admins:
            raw_admins.insert(0, chat_id)
        bot_admins = [int(x) for x in raw_admins if x]
        bot_has_proxy = bool(getattr(bcfg, "proxy", ""))
    except Exception:  # noqa: BLE001
        pass

    curated_map = dict(providers.CURATED_MODELS)
    if (oauth_map.get("openai") or {}).get("auth_mode") == "oauth":
        curated_map["openai"] = list(providers.OPENAI_CODEX_MODELS)

    model_meta = {}
    for p_id, m_list in curated_map.items():
        a_type = "oauth_bearer" if (oauth_map.get(p_id) or {}).get("auth_mode") == "oauth" else "api_key"
        p_meta = {}
        for m_name in m_list:
            p_meta[m_name] = providers.describe_model(p_id, m_name, auth_type=a_type)
        if cfg.get("provider") == p_id and cfg.get("model") and cfg["model"] not in p_meta:
            p_meta[cfg["model"]] = providers.describe_model(p_id, cfg["model"], auth_type=a_type)
        model_meta[p_id] = p_meta

    return json_response({
        "ok": True,
        "configured": store.is_ai_configured(cfg),
        "config": {
            "provider": cfg["provider"],
            "model": cfg["model"],
            "base_url": cfg["base_url"],
            "effective_base_url": store.effective_base_url(prov, cfg),
            "proxy_url": cfg["proxy_url"],
            "ollama_use_proxy": cfg["ollama_use_proxy"],
            "cloud_use_proxy": cfg["cloud_use_proxy"],
            "stt_provider": cfg["stt_provider"],
            "stt_model": cfg["stt_model"],
            "stt_url": cfg["stt_url"],
            "mode": cfg["mode"],
            "voice_scope": cfg["voice_scope"],
            "daily_token_limit": cfg["daily_token_limit"],
            "monthly_token_limit": cfg["monthly_token_limit"],
            "memory_enabled": mem_enabled,
        },
        "has_key": has_key,
        "masked_key": masked_keys.get(prov, ""),
        "masked_keys": masked_keys,
        "oauth": oauth_map,
        "oauth_providers": list(store.OAUTH_PROVIDERS),
        "curated_models": curated_map,
        "model_meta": model_meta,
        "default_base_urls": dict(store.DEFAULT_BASE_URLS),
        "route": {
            "via": pinfo["via"],
            "exit_id": pinfo["exit_id"],
            "exit_label": clean_route_label,
            "proxy_url": pinfo["proxy_url"],
        },
        "budget": store.budget_status(cfg),
        "memory": mem_stats,
        "memory_facts": memory.list_facts(),
        "memory_results": mem_results,
        "history": memory.recent_messages(limit=memory.HOT_WINDOW),
        "last_step": cfg.get("last_step"),
        "last_voice": cfg.get("last_voice"),
        "rollback": autopilot.latest_rollback(),
        "voice": voice.stt_capabilities(cfg),
        "mcp": {
            "tools_count": len(catalog.tools),
            "ssh_keys_count": _count_ssh_mcp_keys(),
            "tokens": _unified_list_mcp_tokens(),
            "audit_7d": _count_mcp_audit_7d(),
            "endpoint_path": (str(getattr(req, "base", "") or "").rstrip("/") + "/api/v1/mcp"),
        },
        "bot": {
            "configured": bot_configured,
            "admins": bot_admins,
            "admins_count": len(bot_admins),
            "has_proxy": bot_has_proxy,
        },
        "smart_chips": _build_smart_chips(lang),
    })


def _is_masked_placeholder(val):
    return isinstance(val, str) and ("\u2022\u2022" in val or "****" in val)


def _validate_provider_url_or_400(raw_val, provider, is_stt=False):
    raw_u = str(raw_val or "").strip()
    if not raw_u:
        return ""
    try:
        return store.validate_endpoint_url(raw_u, provider=provider, is_stt=is_stt)
    except ValueError:
        raise HttpError(400, tr("ai.err.bad_url"))


@route("PUT", r"/api/gw/ai/config")
def ai_save_config(req):
    b = req.json()
    for field in ("cloud_use_proxy", "ollama_use_proxy"):
        if field in b and not isinstance(b[field], bool):
            raise HttpError(400, tr("ai.err.bad_field", field=field))
    for field, (low, high) in store.TOKEN_LIMITS.items():
        if field in b:
            value = str(b[field]).strip()
            if not re.fullmatch(r"[0-9]{1,10}", value) or not low <= int(value) <= high:
                raise HttpError(400, tr("ai.err.invalid_token_limit"))
            b[field] = int(value)
    prov = str(b.get("provider") or store.load_config()["provider"]).strip().lower()
    if prov not in store.PROVIDERS:
        raise HttpError(400, tr("ai.err.bad_field", field="provider"))

    if "base_url" in b and b["base_url"]:
        _validate_provider_url_or_400(b["base_url"], provider=prov, is_stt=False)
    if "stt_url" in b and b["stt_url"]:
        stt_p = str(b.get("stt_provider") or store.load_config().get("stt_provider") or "custom").strip().lower()
        _validate_provider_url_or_400(b["stt_url"], provider=("custom" if stt_p == "auto" else stt_p), is_stt=True)

    if "api_key" in b and b["api_key"] is not None:
        raw_key = str(b["api_key"]).strip()
        if not _is_masked_placeholder(raw_key):
            store.set_api_key(prov, raw_key)

    if "stt_api_key" in b and b["stt_api_key"] is not None:
        raw_skey = str(b["stt_api_key"]).strip()
        if not _is_masked_placeholder(raw_skey):
            store.set_api_key("stt", raw_skey)

    if "oauth_client_secret" in b and b["oauth_client_secret"] is not None and prov in store.OAUTH_PROVIDERS:
        raw_osec = str(b["oauth_client_secret"]).strip()
        if not _is_masked_placeholder(raw_osec):
            store.set_oauth_client_secret(prov, raw_osec)

    patch = {"provider": prov}
    for field in (
        "model",
        "base_url",
        "proxy_url",
        "ollama_use_proxy",
        "cloud_use_proxy",
        "stt_provider",
        "stt_model",
        "stt_url",
        "mode",
        "voice_scope",
        "daily_token_limit",
        "monthly_token_limit",
        "auth_mode",
        "oauth_client_id",
    ):
        if field in b:
            patch[field] = b[field]

    if prov == "openai" and "oauth_client_id" in patch:
        raw_cid = str(patch.get("oauth_client_id") or "").strip()
        if raw_cid and not _OPENAI_APP_CID_RE.match(raw_cid):
            patch["oauth_client_id"] = ""

    if "memory_enabled" in b and b["memory_enabled"] is not None:
        if not isinstance(b["memory_enabled"], bool):
            raise HttpError(400, tr("ai.err.bad_field", field="memory_enabled"))
        patch["memory_enabled"] = b["memory_enabled"]

    updated = store.save_config(patch)
    return json_response({
        "ok": True,
        "configured": store.is_ai_configured(updated),
        "config": updated,
        "budget": store.budget_status(updated),
        "masked_key": store.mask_secret(store.get_api_key(updated["provider"])),
        "oauth": store.oauth_public_status(updated["provider"], updated),
    })


def _ai_service_error(req, exc, fallback=502):
    # Only a panel authentication failure may trigger the UI's global 401 login prompt.
    if exc.status == 401:
        return HttpError(502, tr("ai.err.provider_auth", _req_lang(req)), code="ai_auth_required")
    return HttpError(exc.status if 400 <= exc.status < 600 else fallback, exc.message)


@route("POST", r"/api/gw/ai/models")
def ai_models(req):
    b = req.json()
    cfg = store.load_config()
    prov = str(b.get("provider") or cfg["provider"]).strip().lower()
    raw_key = b.get("api_key")
    api_key = None if (raw_key is None or _is_masked_placeholder(raw_key) or not str(raw_key).strip()) else str(raw_key).strip()
    base_url = str(b.get("base_url") or "").strip() or None
    if base_url:
        base_url = _validate_provider_url_or_400(base_url, provider=prov, is_stt=False)
    try:
        with use_lang(_req_lang(req)):
            res = providers.list_models(provider=prov, api_key=api_key, base_url=base_url, cfg=cfg)
    except providers.ProviderError as exc:
        raise _ai_service_error(req, exc) from None
    return json_response({"ok": True, **res})


@route("POST", r"/api/gw/ai/test")
def ai_test(req):
    b = req.json()
    cfg = store.load_config()
    prov = str(b.get("provider") or cfg["provider"]).strip().lower()
    raw_model = str(b.get("model") or "").strip()
    if raw_model:
        model = raw_model
    elif prov == cfg.get("provider"):
        model = str(cfg.get("model") or "").strip()
    else:
        model = str((cfg.get("models_by_provider") or {}).get(prov) or "").strip()
    raw_key = b.get("api_key")
    api_key = None if (raw_key is None or _is_masked_placeholder(raw_key) or not str(raw_key).strip()) else str(raw_key).strip()
    base_url = str(b.get("base_url") or "").strip() or None
    if base_url:
        base_url = _validate_provider_url_or_400(base_url, provider=prov, is_stt=False)
    try:
        with use_lang(_req_lang(req)):
            res = providers.test_connection(provider=prov, model=model, api_key=api_key, base_url=base_url, cfg=cfg)
    except providers.ProviderError as exc:
        raise _ai_service_error(req, exc) from None
    if isinstance(res, dict) and "exit_label" in res:
        res = dict(res, exit_label=_clean_exit_label(res.get("exit_label"), res.get("exit_id") or ""))
    return json_response(res)


@route("POST", r"/api/gw/ai/chat")
def ai_chat(req):
    b = req.json()
    lang = str(b.get("lang") or _req_lang(req))
    text = str(b.get("text") or "").strip()
    source = "voice" if str(b.get("source") or "").lower() == "voice" else "text"
    ctx_hint = str(b.get("context") or "").strip() or None
    with operations.watch_request(b.get("watch")):
        res = dispatcher.chat_turn(text, source=source, channel="web", lang=lang, context_hint=ctx_hint)
    if source == "voice" and b.get("voice_draft") is True and res.get("ok"):
        cfg = store.load_config()
        if cfg.get("memory_enabled", True):
            store.save_config({"last_voice": {"ts": int(time.time()), "channel": "web",
                                              "provider": voice.resolve_stt_backend(cfg) or "browser",
                                              "text": store.scrub_secrets(text)[:240]}})
    status = 200 if res.get("ok") else (400 if res.get("unconfigured") else 502)
    if res.get("budget_exhausted"):
        status = 429
    return json_response(res, status=status)


@route("POST", r"/api/gw/ai/confirm")
def ai_confirm(req):
    b = req.json()
    lang = str(b.get("lang") or _req_lang(req))
    cid = str(b.get("cid") or "").strip()
    approve = b.get("approve", False)
    if not isinstance(approve, bool):
        raise HttpError(400, tr("ai.err.bad_field", lang, field="approve"))
    with operations.watch_request(b.get("watch")):
        res = dispatcher.resolve_confirmation(cid, approve=approve, actor="web", lang=lang, phrase=b.get("phrase"),
                                              remember=b.get("remember", False))
    return json_response(res, status=200 if res.get("ok") else 400)


@route("GET", r"/api/gw/ai/activity")
def ai_activity(req):
    if "watch" in (req.query or {}):
        return json_response(operations.watch_view(req.query["watch"], _req_lang(req)))
    doc = operations.public(_req_lang(req), console=True)
    if (req.query or {}).get("targets") == "1":
        doc["ssh_targets"] = ssh_sandbox.terminal_targets()
    if (req.query or {}).get("live") == "1":
        from . import auth
        from ..ai import live_terminal, terminal_pty
        cookie = (req.session or {}).get("token")
        if cookie and (req.scheme == "https" or req.listener == "local") and auth.SESSIONS.alive(cookie):
            doc["terminal_enabled"] = store.load_config().get("mode") == "autopilot"
            doc["live_task"] = live_terminal.view(cookie)
            for row in doc.get("ssh_targets", []):
                row["has_identity"] = bool(terminal_pty.identity(row["id"]))
        return json_response(doc, headers={"Cache-Control":"no-store, private"})
    return json_response(doc)


@route("POST", r"/api/gw/ai/terminal")
def ai_terminal(req):
    """One owner-approved objective. Never receive commands, paths, IPs or model tools here."""
    from . import auth
    from ..ai import live_terminal
    cookie = (req.session or {}).get("token")
    if ((req.scheme != "https" and req.listener != "local") or not cookie or not auth.SESSIONS.alive(cookie)):
        raise HttpError(403, tr("panel.server.badHost"))
    if len(req.body) > 24576 or req.headers.get("content-type","").split(";")[0].strip().lower() != "application/json":
        raise HttpError(400, tr("panel.routes.notJson"))
    b = req.json()
    private = {"Cache-Control": "no-store, private"}
    if set(b) == {"action", "id"} and b["action"] == "stop" and isinstance(b["id"], str):
        return json_response({"ok":live_terminal.stop(cookie,b["id"])},headers=private)
    if (set(b) != {"action","target","objective","password","ssh_user","ssh_password"}
            or not all(isinstance(x,str) for x in b.values()) or b["action"] != "start"
            or not 0 < len(b["password"]) <= auth.PASSWORD_MAX):
        raise HttpError(400, tr("ai.err.bad_field",field="terminal"))
    if store.load_config().get("mode") != "autopilot":
        raise HttpError(403,tr("ai.ssh.disabled"))
    try:
        verified, _ = auth.login(req.client_ip,auth.record().get("login"),b["password"])
    except auth.LoginRefused as exc:
        raise HttpError(exc.status,str(exc)) from None
    if not verified:
        raise HttpError(403,tr("panel.api.badLogin"))
    try:
        task = live_terminal.start(cookie,lambda:auth.SESSIONS.alive(cookie),b["target"],b["ssh_user"],
                                   b["ssh_password"],b["objective"],_req_lang(req))
    except live_terminal.TerminalError as exc:
        return json_response({"ok":False,"reason":str(exc)},headers=private)
    return json_response({"ok":True,"live_task":task},headers=private)


@route("POST", r"/api/gw/ai/activity")
def ai_control(req):
    b = req.json()
    if (not isinstance(b, dict) or set(b) != {"action", "id"} or b["action"] not in ("stop", "revoke")
            or not isinstance(b["id"], str) or not re.fullmatch("[a-f0-9]{20,24}", b["id"])):
        raise HttpError(400, tr("ai.err.bad_field", _req_lang(req), field="action"))
    ok = (operations.stop if b["action"] == "stop" else operations.revoke)(b["id"])
    return json_response({"ok": ok}, status=200 if ok else 409)


@route("POST", r"/api/gw/ai/rollback")
def ai_rollback(req):
    b = req.json()
    lang = str(b.get("lang") or _req_lang(req))
    rid = str(b.get("rollback_id") or "").strip() or None
    res = autopilot.rollback_action(rollback_id=rid, actor="web", lang=lang)
    return json_response(res, status=200 if res.get("ok") else 400)


def _read_stream_or_body(req, max_bytes=MAX_TRANSCRIBE_BYTES):
    if req.rfile is not None:
        chunks = []
        total = 0
        buf = bytearray(65536)
        mv = memoryview(buf)
        while True:
            n = req.rfile.readinto1(mv, timeout=30.0)
            if not n:
                break
            total += n
            if total > max_bytes:
                raise HttpError(413, tr("ai.err.audio_too_large", max_mb=8))
            chunks.append(bytes(mv[:n]))
        return b"".join(chunks)
    return bytes(req.body or b"")


@route("POST", r"/api/gw/ai/transcribe", body="stream", body_max=MAX_TRANSCRIBE_BYTES)
def ai_transcribe(req):
    lang = _req_lang(req)
    raw = _read_stream_or_body(req, MAX_TRANSCRIBE_BYTES)
    if not raw:
        raise HttpError(400, tr("ai.err.audio_empty", lang))

    ctype = str((req.headers or {}).get("content-type") or "audio/webm").lower()
    audio_bytes = raw
    mime_type = ctype.split(";")[0].strip() or "audio/webm"
    auto_exec = str((req.query or {}).get("execute") or "") == "1"
    ctx_hint = None

    if "application/json" in ctype:
        try:
            obj = util.json_in(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            raise HttpError(400, tr("panel.routes.notJson"))
        if not isinstance(obj, dict):
            raise HttpError(400, tr("panel.routes.notJsonObject"))
        b64 = str(obj.get("audio_b64") or "").strip()
        if not b64:
            raise HttpError(400, tr("ai.err.audio_empty", lang))
        try:
            audio_bytes = base64.b64decode(b64, validate=True)
        except (ValueError, TypeError):
            raise HttpError(400, tr("ai.err.bad_field", field="audio_b64"))
        mime_type = str(obj.get("mime_type") or "audio/webm").strip()
        auto_exec = auto_exec or bool(obj.get("execute"))
        ctx_hint = str(obj.get("context") or "").strip() or None

    draft = (req.query or {}).get("draft") == "1"
    if draft and auto_exec:
        raise HttpError(400, tr("ai.err.bad_field", lang, field="execute"))
    try:
        with use_lang(lang):
            vres = voice.transcribe_audio(audio_bytes, mime_type=mime_type, channel="web", draft=draft)
    except voice.VoiceError as exc:
        raise _ai_service_error(req, exc) from None

    if auto_exec and vres.get("text"):
        chat_res = dispatcher.chat_turn(
            vres["text"], source="voice", channel="web", lang=lang, context_hint=ctx_hint
        )
        return json_response({"ok": True, "transcript": vres["text"], "voice": vres, "chat": chat_res})

    return json_response(vres)


@route("GET", r"/api/gw/ai/memory")
def ai_memory_get(req):
    q = str((req.query or {}).get("q") or "").strip()
    mem_stats = dict(memory.stats() or {})
    mem_stats["enabled"] = store.load_config()["memory_enabled"]
    out = {
        "ok": True,
        "stats": mem_stats,
        "facts": memory.list_facts(),
        "recent": memory.recent_messages(limit=memory.HOT_WINDOW),
    }
    if q:
        out["results"] = memory.search_memory(q, limit=8)
    return json_response(out)


@route("POST", r"/api/gw/ai/memory/clear")
def ai_memory_clear(req):
    b = req.json()
    keep_facts = bool(b.get("keep_facts", False))
    res = memory.clear_memory(keep_facts=keep_facts)
    return json_response(res)


@route("POST", r"/api/gw/ai/reset")
def ai_reset(req):
    b = req.json()
    cfg = store.reset_ai_settings()
    if b.get("clear_memory"):
        memory.clear_memory(keep_facts=False)
    return json_response({"ok": True, "config": cfg})


@route("POST", r"/api/gw/ai/tokens")
def ai_mcp_tokens(req):
    b = req.json()
    act = str(b.get("action") or "list").strip().lower()
    if act == "create":
        name = str(b.get("name") or "mcp-client").strip()
        scopes = b.get("scopes") or ["mcp:read"]
        if not isinstance(scopes, list):
            raise HttpError(400, tr("ai.err.bad_field", field="scopes"))
        created = _unified_create_mcp_token(name=name, scopes=scopes)
        return json_response({"ok": True, "created": created, "tokens": _unified_list_mcp_tokens()})
    if act == "revoke":
        tid = str(b.get("id") or "").strip()
        removed = _unified_revoke_mcp_token(tid)
        if not removed:
            raise HttpError(404, tr("ai.err.bad_field", field="id"))
        return json_response({"ok": True, "removed": removed, "tokens": _unified_list_mcp_tokens()})
    return json_response({"ok": True, "tokens": _unified_list_mcp_tokens()})


# ---------------------------------------------------------------------------
# OAuth 2.0 Sign-In Endpoints (OpenRouter PKCE, OpenAI PKCE, Gemini Device/PKCE)
# ---------------------------------------------------------------------------

_SAFE_HOST_RE = re.compile(r"^[A-Za-z0-9._:\[\]-]{1,253}$")


def _build_oauth_callback_url(req):
    scheme = str(getattr(req, "scheme", "") or "http").strip().lower()
    if scheme not in ("http", "https"):
        scheme = "http"
    raw_host = str((req.headers or {}).get("host") or "127.0.0.1:1980").strip()
    if not _SAFE_HOST_RE.match(raw_host):
        raw_host = "127.0.0.1:1980"
    base = str(getattr(req, "base", "") or "").rstrip("/")
    return "%s://%s%s/api/gw/ai/oauth/callback" % (scheme, raw_host, base)


def _oauth_callback_html_response(req, ok_flag, title_txt, body_txt):
    base = str(getattr(req, "base", "") or "").rstrip("/")
    panel_href = (base + "/#settings") if base else "/#settings"
    css_href = (base + "/ai-operator.css") if base else "/ai-operator.css"
    esc_title = html.escape(str(title_txt or ""), quote=True)
    esc_body = html.escape(str(store.scrub_secrets(str(body_txt or ""))), quote=True)
    esc_href = html.escape(panel_href, quote=True)
    esc_css = html.escape(css_href, quote=True)
    badge_cls = "w2-badge-104 w2-badge-104--ok" if ok_flag else "w2-badge-104"
    meta_refresh = ('<meta http-equiv="refresh" content="2;url=%s">' % esc_href) if ok_flag else ""
    doc = (
        "<!doctype html><html lang=\"ru\"><head><meta charset=\"utf-8\">"
        "<meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">"
        "%s<title>%s</title><link rel=\"stylesheet\" href=\"%s\"></head>"
        "<body class=\"w2-oauth-cb-page\"><main class=\"w2-card w2-oauth-cb-card\">"
        "<div class=\"w2-card__head\"><h1 class=\"w2-card__title\">%s</h1>"
        "<span class=\"%s\">OAuth</span></div>"
        "<p class=\"w2-hint\">%s</p>"
        "<div class=\"w2-card__foot\"><a class=\"w2-btn w2-btn--primary\" href=\"%s\">Kaskad</a></div>"
        "</main></body></html>"
    ) % (meta_refresh, esc_title, esc_css, esc_title, badge_cls, esc_body, esc_href)
    return Response(
        200 if ok_flag else 400,
        doc.encode("utf-8"),
        {
            "Content-Type": "text/html; charset=utf-8",
            "Cache-Control": "no-store",
        },
    )


@route("POST", r"/api/gw/ai/oauth/start")
def ai_oauth_start(req):
    b = req.json()
    cfg = store.load_config()
    prov = str(b.get("provider") or cfg.get("provider") or "").strip().lower()
    flow = str(b.get("flow") or "").strip().lower() or None
    client_id = str(b.get("client_id") or "").strip()
    if prov == "openai":
        if client_id and not _OPENAI_APP_CID_RE.match(client_id):
            client_id = ""
        saved_oa = str((cfg.get("oauth_client_ids") or {}).get("openai") or "").strip()
        if saved_oa and not _OPENAI_APP_CID_RE.match(saved_oa):
            cfg = store.save_config({"provider": "openai", "oauth_client_id": ""})
    raw_csec = b.get("client_secret")
    client_secret = None if (raw_csec is None or _is_masked_placeholder(raw_csec)) else str(raw_csec).strip()
    cb_url = _build_oauth_callback_url(req)
    try:
        res = oauth.start_oauth(
            provider=prov,
            flow=flow,
            callback_url=cb_url,
            client_id=client_id,
            client_secret=client_secret,
            cfg=cfg,
        )
    except oauth.OAuthError as exc:
        raise _ai_service_error(req, exc, fallback=400) from None
    return json_response(res)


@route("GET", r"/api/gw/ai/oauth/callback", auth="public", csrf=False)
def ai_oauth_callback(req):
    lang = _req_lang(req)
    q = req.query or {}
    if q.get("error"):
        err_desc = str(q.get("error_description") or q.get("error") or "")[:160]
        return _oauth_callback_html_response(
            req,
            False,
            tr("ai.oauth.cb_fail_title", lang),
            err_desc or tr("ai.oauth.err_state", lang),
        )
    state_tok = str(q.get("state") or "").strip()
    code_val = str(q.get("code") or "").strip()
    prov = str(q.get("provider") or "").strip().lower()
    try:
        res = oauth.complete_oauth(
            provider=prov,
            state=state_tok,
            code_or_url=code_val,
            require_state=True,
            allow_bundle_import=False,
        )
    except oauth.OAuthError as exc:
        return _oauth_callback_html_response(
            req,
            False,
            tr("ai.oauth.cb_fail_title", lang),
            exc.message,
        )
    return _oauth_callback_html_response(
        req,
        True,
        tr("ai.oauth.cb_ok_title", lang),
        tr("ai.oauth.cb_ok_body", lang, provider=res.get("provider") or prov),
    )


@route("POST", r"/api/gw/ai/oauth/complete")
def ai_oauth_complete(req):
    b = req.json()
    cfg = store.load_config()
    prov = str(b.get("provider") or cfg.get("provider") or "").strip().lower()
    state_tok = str(b.get("state") or "").strip()
    code_or_url = str(b.get("code_or_url") or b.get("code") or "").strip()
    try:
        res = oauth.complete_oauth(
            provider=prov,
            state=state_tok,
            code_or_url=code_or_url,
            require_state=False,
            allow_bundle_import=True,
            cfg=cfg,
        )
    except oauth.OAuthError as exc:
        if exc.pending:
            return json_response({"ok": False, "pending": True, "provider": prov, "error": exc.message}, status=202)
        raise _ai_service_error(req, exc, fallback=400) from None
    return json_response(res)


@route("POST", r"/api/gw/ai/oauth/disconnect")
def ai_oauth_disconnect(req):
    b = req.json()
    prov = str(b.get("provider") or store.load_config().get("provider") or "").strip().lower()
    try:
        pub = oauth.disconnect_oauth(prov)
    except oauth.OAuthError as exc:
        raise _ai_service_error(req, exc, fallback=400) from None
    return json_response({"ok": True, "provider": prov, "oauth": pub})
