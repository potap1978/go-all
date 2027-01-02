"""OAuth 2.0 Sign-In & Automatic Token Refresh for AI Providers (100% Python stdlib).

Supported OAuth providers (``store.OAUTH_PROVIDERS``):
1. ``openrouter`` — Native zero-config OAuth 2.0 PKCE (``S256``):
   - Authorize: ``https://openrouter.ai/auth?callback_url=...&code_challenge=...&code_challenge_method=S256``
   - Exchange: ``POST https://openrouter.ai/api/v1/auth/keys``
2. ``openai`` — ChatGPT / Codex OAuth 2.0 PKCE (``auth.openai.com``) + callback paste / ``auth.json`` bundle:
   - Authorize: ``https://auth.openai.com/oauth/authorize`` (default public client ``app_EMoamEEZ73f0CkXaXp7hrann``)
   - Exchange & Auto-Refresh: ``POST https://auth.openai.com/oauth/token``
3. ``gemini`` — Google OAuth 2.0 Device Code & PKCE with Auto-Refresh:
   - Device Code: ``POST https://oauth2.googleapis.com/device/code``
   - PKCE Authorize: ``https://accounts.google.com/o/oauth2/v2/auth``
   - Exchange & Auto-Refresh: ``POST https://oauth2.googleapis.com/token``
   - Requests to ``generativelanguage.googleapis.com`` authenticate with ``Authorization: Bearer <access_token>``.

Providers without public third-party OAuth (``groq``, ``ollama``) use API key / local connection only.
All OAuth secrets live strictly in ``/etc/kaskad/secrets.json`` (``0600``); pending PKCE/device sessions live in
``/run/kaskad/ai/oauth_pending.json`` (``0600`` inside ``0700``, preserving ``/run/kaskad`` ``0711``).
"""

import base64
import hashlib
import hmac
import json
import os
import re
import time
from urllib.parse import parse_qs, urlencode, urlsplit

from .. import util
from ..i18n import tr
from . import providers, store

OAUTH_PROVIDERS = store.OAUTH_PROVIDERS
PENDING_TTL_SEC = 900  # 15 minutes
MAX_PENDING_SESSIONS = 16
REFRESH_SKEW_SEC = 60

OPENROUTER_AUTH_URL = "https://openrouter.ai/auth"
OPENROUTER_KEYS_URL = "https://openrouter.ai/api/v1/auth/keys"

OPENAI_DEFAULT_CLIENT_ID = "app_EMoamEEZ73f0CkXaXp7hrann"
OPENAI_DEFAULT_REDIRECT_URI = "http://localhost:1455/auth/callback"
OPENAI_AUTHORIZE_URL = "https://auth.openai.com/oauth/authorize"
OPENAI_TOKEN_URL = "https://auth.openai.com/oauth/token"
OPENAI_SCOPE = "openid profile email offline_access"
# Device-code sign-in of the Codex client (openai/codex codex-rs/login/src/device_code_auth.rs): no localhost redirect.
OPENAI_ISSUER = "https://auth.openai.com"
OPENAI_DEVICE_USERCODE_URL = OPENAI_ISSUER + "/api/accounts/deviceauth/usercode"
OPENAI_DEVICE_TOKEN_URL = OPENAI_ISSUER + "/api/accounts/deviceauth/token"
OPENAI_DEVICE_VERIFY_URL = OPENAI_ISSUER + "/codex/device"
OPENAI_DEVICE_REDIRECT_URI = OPENAI_ISSUER + "/deviceauth/callback"
OPENAI_DEVICE_TTL_SEC = 900  # codex-rs: "expires in 15 minutes"
_DEVICE_ID_RE = re.compile(r"^[A-Za-z0-9_.:-]{4,256}$")
_USER_CODE_RE = re.compile(r"^[A-Za-z0-9-]{4,32}$")

GEMINI_AUTHORIZE_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GEMINI_DEVICE_CODE_URL = "https://oauth2.googleapis.com/device/code"
GEMINI_TOKEN_URL = "https://oauth2.googleapis.com/token"
GEMINI_SCOPE = "https://www.googleapis.com/auth/generative-language openid email"
GEMINI_LOOPBACK_REDIRECT = "http://127.0.0.1:1455/oauth2callback"

_STATE_RE = re.compile(r"^[A-Za-z0-9_-]{16,128}$")
_CODE_RE = re.compile(r"^[A-Za-z0-9_./:-]{4,2048}$")
_VERIFIER_RE = re.compile(r"^[A-Za-z0-9._~-]{8,256}$")


def _extract_oauth_error_detail(status_code, data, raw_text):
    """Extract safe error detail without leaking secrets from malformed HTTP 2xx payloads."""
    if int(status_code or 0) < 400:
        return "malformed response"
    if isinstance(data, dict):
        desc = data.get("error_description")
        if isinstance(desc, str) and desc.strip():
            return desc.strip()[:160]
        err = data.get("error")
        if isinstance(err, dict):
            msg = err.get("message") or err.get("code") or ""
            if isinstance(msg, str) and msg.strip():
                return msg.strip()[:160]
        elif isinstance(err, str) and err.strip():
            return err.strip()[:160]
    if raw_text:
        return str(raw_text)[:160]
    return "HTTP %d" % int(status_code or 0)


class OAuthError(RuntimeError):
    """Sanitized OAuth error with HTTP status and optional ``pending`` marker for Device Code polling."""

    def __init__(self, message, status=400, provider="", pending=False):
        clean = store.scrub_secrets(str(message or "OAuth authentication failed"))
        super(OAuthError, self).__init__(clean)
        self.message = clean
        self.status = int(status or 400)
        self.provider = str(provider or "")
        self.pending = bool(pending)


def pending_sessions_path():
    return os.path.join(store.ai_run_dir(), "oauth_pending.json")


def generate_pkce_pair():
    """Return ``(code_verifier, code_challenge_s256)`` per RFC 7636."""
    verifier = base64.urlsafe_b64encode(os.urandom(48)).decode("ascii").rstrip("=")
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    challenge = base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")
    return verifier, challenge


def generate_state_token():
    """Return a 32-char URL-safe cryptographic ``state`` nonce."""
    return base64.urlsafe_b64encode(os.urandom(24)).decode("ascii").rstrip("=")


def _load_pending_unlocked(now=None):
    now = int(time.time() if now is None else now)
    path = pending_sessions_path()
    try:
        with open(path, "r", encoding="utf-8") as fh:
            raw = json.load(fh)
    except (OSError, ValueError):
        return []
    items = raw.get("sessions") if isinstance(raw, dict) else None
    if not isinstance(items, list):
        return []
    fresh = []
    for item in items:
        if not isinstance(item, dict):
            continue
        exp = int(item.get("expires_at") or 0)
        st_tok = str(item.get("state") or "")
        if exp > now and _STATE_RE.match(st_tok):
            fresh.append(item)
    return fresh[-MAX_PENDING_SESSIONS:]


def _save_pending_unlocked(items):
    path = pending_sessions_path()
    store.ensure_private_parent(path)
    util.atomic_write(path, util.json_text({"sessions": list(items[-MAX_PENDING_SESSIONS:])}), 0o600)


def _store_pending_session(rec):
    with store.ai_lock():
        now = int(time.time())
        items = _load_pending_unlocked(now=now)
        items.append(rec)
        _save_pending_unlocked(items)


def _find_pending_session(state_token, provider=None, consume=False):
    """Constant-time lookup of a pending OAuth session by ``state_token``."""
    cand = str(state_token or "").strip()
    if not _STATE_RE.match(cand):
        return None
    cand_b = cand.encode("ascii")
    with store.ai_lock():
        now = int(time.time())
        items = _load_pending_unlocked(now=now)
        matched_idx = -1
        for idx, item in enumerate(items):
            stored_b = str(item.get("state") or "").encode("ascii")
            if len(stored_b) == len(cand_b) and hmac.compare_digest(stored_b, cand_b):
                matched_idx = idx
        if matched_idx < 0:
            _save_pending_unlocked(items)
            return None
        found = dict(items[matched_idx])
        if provider and found.get("provider") != provider:
            return None
        if consume:
            del items[matched_idx]
        _save_pending_unlocked(items)
        return found


def _latest_pending_for_provider(provider):
    """Fallback only when admin manually pastes a bare authorization code alongside an active UI session."""
    with store.ai_lock():
        now = int(time.time())
        items = _load_pending_unlocked(now=now)
        for item in reversed(items):
            if item.get("provider") == provider:
                return dict(item)
    return None


def _consume_pending_exact(state_token):
    _find_pending_session(state_token, consume=True)


def _decode_jwt_claims(jwt_str):
    if not isinstance(jwt_str, str) or jwt_str.count(".") != 2:
        return {}
    parts = jwt_str.split(".")
    b64 = parts[1]
    pad = "=" * ((4 - (len(b64) % 4)) % 4)
    try:
        raw = base64.urlsafe_b64decode((b64 + pad).encode("ascii"))
        claims = json.loads(raw.decode("utf-8", errors="replace"))
    except Exception:  # noqa: BLE001
        return {}
    return claims if isinstance(claims, dict) else {}


def _extract_jwt_account_hint(jwt_str):
    """Extract safe ``email`` or short subject hint from an OIDC ``id_token`` / JWT without logging raw tokens."""
    claims = _decode_jwt_claims(jwt_str)
    if not claims:
        return ""
    for field in ("email", "preferred_username", "name"):
        val = str(claims.get(field) or "").strip()
        if val and "@" in val:
            return val[:80]
    auth_claim = claims.get("https://api.openai.com/auth")
    if isinstance(auth_claim, dict):
        plan = str(auth_claim.get("chatgpt_plan_type") or "").strip()
        if plan:
            return "ChatGPT (%s)" % plan[:32]
    return ""


def _clean_account_id(val):
    return re.sub(r"[\x00-\x1f\x7f]", "", str(val or "")).strip()[:128]


def _extract_openai_account_id(id_token_str="", access_token_str="", fallback_account_id=""):
    """Extract ``chatgpt_account_id`` from OpenAI OAuth JWT claims or imported ``auth.json``."""
    for tok in (access_token_str, id_token_str):
        claims = _decode_jwt_claims(tok)
        if not claims:
            continue
        auth_claim = claims.get("https://api.openai.com/auth")
        if isinstance(auth_claim, dict):
            acct = _clean_account_id(auth_claim.get("chatgpt_account_id"))
            if acct:
                return acct
            orgs = auth_claim.get("organizations")
            if isinstance(orgs, list):
                for org in orgs:
                    if isinstance(org, dict) and org.get("is_default") and org.get("id"):
                        cid = _clean_account_id(org["id"])
                        if cid:
                            return cid
                for org in orgs:
                    if isinstance(org, dict) and org.get("id"):
                        cid = _clean_account_id(org["id"])
                        if cid:
                            return cid
        top_acct = _clean_account_id(claims.get("chatgpt_account_id"))
        if top_acct:
            return top_acct
    return _clean_account_id(fallback_account_id)


def _is_openai_chatgpt_jwt(prov, token_str):
    if prov != "openai" or not isinstance(token_str, str) or not token_str.startswith("eyJ"):
        return False, ""
    claims = _decode_jwt_claims(token_str)
    if not claims:
        return False, ""
    if isinstance(claims.get("https://api.openai.com/auth"), dict) or claims.get("chatgpt_account_id"):
        return True, _extract_openai_account_id("", token_str)
    return False, ""


def _oauth_request_json(url, provider, json_payload=None, form_payload=None, cfg=None, timeout=20.0):
    """Execute an HTTPS OAuth token / device-code request routed via Kaskad's RU exit proxy when enabled."""
    cfg = cfg or store.load_config()
    headers = {"Accept": "application/json"}
    body = None
    if json_payload is not None:
        body = json.dumps(json_payload, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
    elif form_payload is not None:
        body = urlencode(form_payload).encode("utf-8")
        headers["Content-Type"] = "application/x-www-form-urlencoded"
    try:
        pinfo = providers._request_route(provider, cfg)
        resp = providers._http_call(
            url,
            method="POST",
            body=body,
            headers=headers,
            proxy=pinfo["proxy"],
            timeout=timeout,
            provider=provider,
            is_stt=False,
        )
    except providers.ProviderError as exc:
        raise OAuthError(exc.message, status=exc.status or 502, provider=provider)

    raw_text = resp.body.decode("utf-8", errors="replace") if isinstance(resp.body, (bytes, bytearray)) else str(resp.body or "")
    try:
        data = json.loads(raw_text) if raw_text.strip() else {}
    except ValueError:
        data = {}
    if not isinstance(data, dict):
        data = {}
    return int(resp.status), data, raw_text


def _append_query(base_url, extra_params):
    parts = urlsplit(base_url)
    existing = parse_qs(parts.query, keep_blank_values=True)
    flat = []
    for k, vals in existing.items():
        if k not in extra_params:
            for v in vals:
                flat.append((k, v))
    for k, v in extra_params.items():
        flat.append((k, v))
    q = urlencode(flat)
    return "%s://%s%s%s" % (parts.scheme, parts.netloc, parts.path, ("?" + q) if q else "")


# ---------------------------------------------------------------------------
# 1. Start OAuth Flow (PKCE / Device Code)
# ---------------------------------------------------------------------------

def _start_openai_device(cid, state_tok, now, cfg):
    """OpenAI device code: POST {client_id} -> {device_auth_id, user_code, interval}; the user enters the code at
    auth.openai.com/codex/device, the panel polls ``complete_oauth`` (no localhost redirect, no paste)."""
    status_code, data, raw_text = _oauth_request_json(
        OPENAI_DEVICE_USERCODE_URL, provider="openai", json_payload={"client_id": cid}, cfg=cfg)
    if status_code == 404:
        raise OAuthError(tr("ai.oauth.openai_device_off"), status=400, provider="openai")
    dev_id = str(data.get("device_auth_id") or "").strip()
    user_code = str(data.get("user_code") or data.get("usercode") or "").strip()
    if status_code >= 400 or not _DEVICE_ID_RE.match(dev_id) or not _USER_CODE_RE.match(user_code):
        detail = _extract_oauth_error_detail(status_code, data, raw_text)
        if status_code >= 400 and "not enabled" in detail.lower():
            raise OAuthError(tr("ai.oauth.openai_device_off"), status=400, provider="openai")
        raise OAuthError(tr("ai.oauth.err_exchange", provider="openai", detail=detail), status=400, provider="openai")
    try:
        interval = int(str(data.get("interval") or "5").strip())
    except ValueError:
        interval = 5
    interval = max(2, min(30, interval))
    _store_pending_session({
        "state": state_tok,
        "provider": "openai",
        "flow": "device",
        "client_id": cid,
        "device_auth_id": dev_id,
        "user_code": user_code,
        "created_at": now,
        "expires_at": now + OPENAI_DEVICE_TTL_SEC,
    })
    return {
        "ok": True,
        "provider": "openai",
        "flow": "device",
        "auth_url": OPENAI_DEVICE_VERIFY_URL,
        "verification_url": OPENAI_DEVICE_VERIFY_URL,
        "user_code": user_code,
        "state": state_tok,
        "interval": interval,
        "manual_paste": False,
        "expires_in": OPENAI_DEVICE_TTL_SEC,
    }


def start_oauth(provider, flow=None, callback_url="", client_id="", client_secret=None, cfg=None):
    """Initiate an OAuth 2.0 flow for ``openrouter``, ``openai``, or ``gemini``."""
    cfg = cfg or store.load_config()
    prov = str(provider or "").strip().lower()
    if prov not in OAUTH_PROVIDERS:
        raise OAuthError(tr("ai.oauth.unsupported", provider=prov), status=400, provider=prov)

    clean_cid = re.sub(r"[\x00-\x1f\x7f]", "", str(client_id or "")).strip()[:256]
    if prov == "openrouter":
        clean_cid = ""
    elif prov == "openai":
        if clean_cid and not clean_cid.startswith("app_"):
            clean_cid = ""
        if clean_cid:
            cfg = store.save_config({"provider": prov, "oauth_client_id": clean_cid})
        else:
            saved_oa_cid = str((cfg.get("oauth_client_ids") or {}).get("openai") or "").strip()
            if saved_oa_cid and not saved_oa_cid.startswith("app_"):
                cfg = store.save_config({"provider": "openai", "oauth_client_id": ""})
                saved_oa_cid = ""
            clean_cid = saved_oa_cid
    else:
        if clean_cid:
            cfg = store.save_config({"provider": prov, "oauth_client_id": clean_cid})
        else:
            clean_cid = str((cfg.get("oauth_client_ids") or {}).get(prov) or "").strip()

    if client_secret is not None:
        raw_sec = str(client_secret).strip()
        if raw_sec and "\u2022\u2022" not in raw_sec and "****" not in raw_sec:
            store.set_oauth_client_secret(prov, raw_sec)

    now = int(time.time())
    state_tok = generate_state_token()

    if prov == "openrouter":
        verifier, challenge = generate_pkce_pair()
        cb_base = str(callback_url or "").strip() or "http://127.0.0.1:1980/api/gw/ai/oauth/callback"
        cb_with_state = _append_query(cb_base, {"provider": "openrouter", "state": state_tok})
        auth_url = "%s?%s" % (
            OPENROUTER_AUTH_URL,
            urlencode({
                "callback_url": cb_with_state,
                "code_challenge": challenge,
                "code_challenge_method": "S256",
            }),
        )
        _store_pending_session({
            "state": state_tok,
            "provider": "openrouter",
            "flow": "pkce",
            "code_verifier": verifier,
            "redirect_uri": cb_with_state,
            "created_at": now,
            "expires_at": now + PENDING_TTL_SEC,
        })
        return {
            "ok": True,
            "provider": "openrouter",
            "flow": "pkce",
            "auth_url": auth_url,
            "state": state_tok,
            "manual_paste": True,
            "expires_in": PENDING_TTL_SEC,
        }

    if prov == "openai":
        eff_cid = clean_cid or OPENAI_DEFAULT_CLIENT_ID
        if str(flow or "").strip().lower() == "device":
            return _start_openai_device(eff_cid, state_tok, now, cfg)
        verifier, challenge = generate_pkce_pair()
        redirect_uri = OPENAI_DEFAULT_REDIRECT_URI
        if clean_cid and clean_cid != OPENAI_DEFAULT_CLIENT_ID and callback_url:
            redirect_uri = str(callback_url).strip()
        auth_url = "%s?%s" % (
            OPENAI_AUTHORIZE_URL,
            urlencode({
                "response_type": "code",
                "client_id": eff_cid,
                "redirect_uri": redirect_uri,
                "scope": OPENAI_SCOPE,
                "code_challenge": challenge,
                "code_challenge_method": "S256",
                "state": state_tok,
                "id_token_add_organizations": "true",
                "codex_cli_simplified_flow": "true",
            }),
        )
        _store_pending_session({
            "state": state_tok,
            "provider": "openai",
            "flow": "pkce",
            "client_id": eff_cid,
            "code_verifier": verifier,
            "redirect_uri": redirect_uri,
            "created_at": now,
            "expires_at": now + PENDING_TTL_SEC,
        })
        return {
            "ok": True,
            "provider": "openai",
            "flow": "pkce",
            "auth_url": auth_url,
            "state": state_tok,
            "redirect_uri": redirect_uri,
            "manual_paste": True,
            "expires_in": PENDING_TTL_SEC,
        }

    # Gemini: Device Code (default) or PKCE
    if not clean_cid:
        raise OAuthError(tr("ai.oauth.err_client_id"), status=400, provider="gemini")

    chosen_flow = str(flow or "device").strip().lower()
    if chosen_flow not in ("device", "pkce"):
        chosen_flow = "device"

    if chosen_flow == "device":
        status_code, data, raw_text = _oauth_request_json(
            GEMINI_DEVICE_CODE_URL,
            provider="gemini",
            form_payload={"client_id": clean_cid, "scope": GEMINI_SCOPE},
            cfg=cfg,
        )
        if status_code >= 400 or not data.get("device_code"):
            detail = str(data.get("error_description") or data.get("error") or raw_text[:160] or ("HTTP %d" % status_code))
            raise OAuthError(tr("ai.oauth.err_exchange", provider="gemini", detail=detail), status=400, provider="gemini")
        ver_url = str(data.get("verification_url") or data.get("verification_uri") or "").strip()
        user_code = str(data.get("user_code") or "").strip()
        ttl = max(60, min(1800, int(data.get("expires_in") or PENDING_TTL_SEC)))
        interval = max(2, min(30, int(data.get("interval") or 5)))
        _store_pending_session({
            "state": state_tok,
            "provider": "gemini",
            "flow": "device",
            "client_id": clean_cid,
            "device_code": str(data["device_code"]).strip(),
            "created_at": now,
            "expires_at": now + ttl,
        })
        return {
            "ok": True,
            "provider": "gemini",
            "flow": "device",
            "auth_url": ver_url,
            "verification_url": ver_url,
            "user_code": user_code,
            "state": state_tok,
            "interval": interval,
            "manual_paste": False,
            "expires_in": ttl,
        }

    verifier, challenge = generate_pkce_pair()
    redirect_uri = str(callback_url or "").strip() or GEMINI_LOOPBACK_REDIRECT
    auth_url = "%s?%s" % (
        GEMINI_AUTHORIZE_URL,
        urlencode({
            "client_id": clean_cid,
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "scope": GEMINI_SCOPE,
            "access_type": "offline",
            "prompt": "consent",
            "state": state_tok,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
        }),
    )
    _store_pending_session({
        "state": state_tok,
        "provider": "gemini",
        "flow": "pkce",
        "client_id": clean_cid,
        "code_verifier": verifier,
        "redirect_uri": redirect_uri,
        "created_at": now,
        "expires_at": now + PENDING_TTL_SEC,
    })
    return {
        "ok": True,
        "provider": "gemini",
        "flow": "pkce",
        "auth_url": auth_url,
        "state": state_tok,
        "redirect_uri": redirect_uri,
        "manual_paste": True,
        "expires_in": PENDING_TTL_SEC,
    }


# ---------------------------------------------------------------------------
# 2. Complete OAuth Flow (Callback Redirect / Pasted URL / Device Poll / Bundle)
# ---------------------------------------------------------------------------

def _parse_code_and_state(raw_input, explicit_state=""):
    """Extract ``(code, state)`` from either a full callback URL, query string, or raw authorization code."""
    text = str(raw_input or "").strip()
    st_out = str(explicit_state or "").strip()
    if not text:
        return "", st_out

    if "://" in text or text.startswith("?") or ("code=" in text and ("&" in text or "?" in text)):
        q_str = urlsplit(text).query if "://" in text else text.lstrip("?")
        qs = parse_qs(q_str)
        if qs.get("error"):
            err_d = str((qs.get("error_description") or qs.get("error") or [""])[0])
            raise OAuthError(err_d or "OAuth authorization denied", status=400)
        code_val = str((qs.get("code") or [""])[0]).strip()
        url_state = str((qs.get("state") or [""])[0]).strip()
        if url_state:
            if st_out and not hmac.compare_digest(st_out.encode("utf-8"), url_state.encode("utf-8")):
                raise OAuthError(tr("ai.oauth.err_state"), status=400)
            st_out = url_state
        return code_val, st_out

    return text, st_out


def _try_import_token_bundle(prov, raw_text, cfg=None):
    """Support importing a Codex / OAuth JSON token bundle (``{"access_token": ..., "refresh_token": ...}``)."""
    txt = str(raw_text or "").strip()
    if not (txt.startswith("{") and txt.endswith("}")):
        return None
    try:
        obj = json.loads(txt)
    except ValueError:
        return None
    if not isinstance(obj, dict):
        return None
    inner = obj.get("tokens") if isinstance(obj.get("tokens"), dict) else obj
    acc = str(inner.get("access_token") or "").strip()
    ref = str(inner.get("refresh_token") or "").strip()
    if not acc and not ref:
        return None
    cid = str(inner.get("client_id") or obj.get("client_id") or (OPENAI_DEFAULT_CLIENT_ID if prov == "openai" else "")).strip()
    now = int(time.time())
    exp = 0
    if inner.get("expires_at"):
        try:
            exp = int(inner["expires_at"])
        except (TypeError, ValueError):
            exp = 0
    elif inner.get("expires_in"):
        try:
            exp = now + max(1, int(inner["expires_in"]))
        except (TypeError, ValueError):
            exp = 0
    if exp <= 0 and acc:
        jwt_exp = _decode_jwt_claims(acc).get("exp")
        if isinstance(jwt_exp, (int, float)) and not isinstance(jwt_exp, bool) and int(jwt_exp) > 0:
            exp = int(jwt_exp)
    id_tok_raw = str(inner.get("id_token") or obj.get("id_token") or "")
    hint = (
        _extract_jwt_account_hint(id_tok_raw)
        or _extract_jwt_account_hint(acc)
        or ("%s OAuth" % prov.capitalize())
    )
    acct_id = ""
    if prov == "openai":
        acct_id = _extract_openai_account_id(
            id_tok_raw,
            acc,
            fallback_account_id=str(inner.get("account_id") or obj.get("account_id") or ""),
        )
    pub = store.set_oauth_bundle(
        prov,
        {
            "access_token": acc,
            "refresh_token": ref,
            "expires_at": exp,
            "client_id": cid,
            "account_id": acct_id,
            "account_hint": hint,
            "connected_at": now,
        },
        activate_provider=True,
    )
    if (not acc or (exp and exp - REFRESH_SKEW_SEC <= now)) and ref:
        refresh_oauth_token(prov, cfg=cfg)
        pub = store.oauth_public_status(prov)
    return {"ok": True, "provider": prov, "oauth": pub}


def _openai_exchange_and_save(sess, code_val, verifier, redirect_uri, cfg, now):
    """Exchange an OpenAI authorization code (PKCE paste or device code) and save the bundle (secrets.json 0600)."""
    cid = str(sess.get("client_id") or OPENAI_DEFAULT_CLIENT_ID)
    status_code, data, raw_text = _oauth_request_json(
        OPENAI_TOKEN_URL,
        provider="openai",
        form_payload={
            "grant_type": "authorization_code",
            "client_id": cid,
            "code": code_val,
            "redirect_uri": redirect_uri,
            "code_verifier": verifier,
        },
        cfg=cfg,
    )
    acc = str(data.get("access_token") or "").strip()
    if status_code >= 400 or not acc:
        detail = str(data.get("error_description") or data.get("error") or raw_text[:160] or ("HTTP %d" % status_code))
        raise OAuthError(tr("ai.oauth.err_exchange", provider="openai", detail=detail), status=400, provider="openai")
    _consume_pending_exact(sess["state"])
    try:
        exp_in = max(60, int(data.get("expires_in") or 3600))
    except (TypeError, ValueError):
        exp_in = 3600
    id_tok_raw = str(data.get("id_token") or "")
    hint = (
        _extract_jwt_account_hint(id_tok_raw)
        or _extract_jwt_account_hint(acc)
        or "OpenAI OAuth"
    )
    acct_id = _extract_openai_account_id(
        id_tok_raw,
        acc,
        fallback_account_id=str(data.get("account_id") or ""),
    )
    pub = store.set_oauth_bundle(
        "openai",
        {
            "access_token": acc,
            "refresh_token": str(data.get("refresh_token") or "").strip(),
            "expires_at": now + exp_in,
            "token_type": str(data.get("token_type") or "Bearer"),
            "client_id": cid,
            "account_id": acct_id,
            "account_hint": hint,
            "connected_at": now,
        },
        activate_provider=True,
    )
    return {"ok": True, "provider": "openai", "oauth": pub}


def complete_oauth(provider=None, state="", code_or_url="", require_state=False, allow_bundle_import=False, cfg=None):
    """Complete a pending OAuth flow and save tokens strictly in ``/etc/kaskad/secrets.json`` (``0600``)."""
    cfg = cfg or store.load_config()
    prov = str(provider or "").strip().lower()
    if prov and prov not in OAUTH_PROVIDERS:
        raise OAuthError(tr("ai.oauth.unsupported", provider=prov), status=400, provider=prov)

    # 1. Direct JSON token bundle import (e.g. OpenAI Codex auth.json) — strictly admin-only (`B-REL-1`) and never
    #    inside a sign-in of the wizard: a paste tied to a pending PKCE session (``state``) takes only the callback
    #    address or the code — a JSON there is refused below (``_CODE_RE``), the session stays.
    if (
        allow_bundle_import
        and not require_state
        and not str(state or "").strip()
        and prov in ("openai", "gemini")
        and str(code_or_url or "").strip().startswith("{")
    ):
        imported = _try_import_token_bundle(prov, code_or_url, cfg=cfg)
        if imported is not None:
            return imported

    code_val, eff_state = _parse_code_and_state(code_or_url, explicit_state=state)
    sess = None
    if eff_state:
        sess = _find_pending_session(eff_state, provider=(prov or None), consume=False)
        if sess is None:
            raise OAuthError(tr("ai.oauth.err_state"), status=400, provider=prov)
    elif not require_state and prov:
        sess = _latest_pending_for_provider(prov)

    if sess is None:
        raise OAuthError(tr("ai.oauth.err_state"), status=400, provider=prov)

    prov = str(sess.get("provider") or prov)
    flow = str(sess.get("flow") or "pkce")
    now = int(time.time())

    # 2. Gemini Device Code flow poll
    if prov == "gemini" and flow == "device":
        cid = str(sess.get("client_id") or "").strip()
        form = {
            "client_id": cid,
            "device_code": str(sess.get("device_code") or ""),
            "grant_type": "urn:ietf:params:oauth:grant-type:device_code",
        }
        csec = store.get_oauth_client_secret("gemini")
        if csec:
            form["client_secret"] = csec
        status_code, data, raw_text = _oauth_request_json(
            GEMINI_TOKEN_URL,
            provider="gemini",
            form_payload=form,
            cfg=cfg,
        )
        err_code = str(data.get("error") or "").strip()
        if err_code in ("authorization_pending", "slow_down"):
            raise OAuthError(tr("ai.oauth.device_pending"), status=202, provider="gemini", pending=True)
        if status_code >= 400 or not data.get("access_token"):
            detail = str(data.get("error_description") or err_code or raw_text[:160] or ("HTTP %d" % status_code))
            raise OAuthError(tr("ai.oauth.err_exchange", provider="gemini", detail=detail), status=400, provider="gemini")

        _consume_pending_exact(sess["state"])
        exp_in = max(60, int(data.get("expires_in") or 3600))
        hint = _extract_jwt_account_hint(str(data.get("id_token") or "")) or "Google OAuth"
        pub = store.set_oauth_bundle(
            "gemini",
            {
                "access_token": str(data["access_token"]).strip(),
                "refresh_token": str(data.get("refresh_token") or "").strip(),
                "expires_at": now + exp_in,
                "token_type": str(data.get("token_type") or "Bearer"),
                "client_id": cid,
                "account_hint": hint,
                "connected_at": now,
            },
            activate_provider=True,
        )
        return {"ok": True, "provider": "gemini", "oauth": pub}

    # 2b. OpenAI Device Code poll: 403/404 = not approved yet; 200 = {authorization_code, code_verifier}
    if prov == "openai" and flow == "device":
        status_code, data, raw_text = _oauth_request_json(
            OPENAI_DEVICE_TOKEN_URL,
            provider="openai",
            json_payload={"device_auth_id": str(sess.get("device_auth_id") or ""), "user_code": str(sess.get("user_code") or "")},
            cfg=cfg,
        )
        if status_code in (403, 404, 429):
            raise OAuthError(tr("ai.oauth.openai_device_pending"), status=202, provider="openai", pending=True)
        if status_code >= 500:
            detail = _extract_oauth_error_detail(status_code, data, raw_text)
            raise OAuthError(
                tr("ai.oauth.err_exchange", provider="openai", detail=detail),
                status=(status_code if status_code < 600 else 502),
                provider="openai",
            )
        auth_code = str(data.get("authorization_code") or "").strip()
        dev_verifier = str(data.get("code_verifier") or "").strip()
        if status_code >= 400 or not _CODE_RE.match(auth_code) or not _VERIFIER_RE.match(dev_verifier):
            detail = _extract_oauth_error_detail(status_code, data, raw_text)
            if status_code >= 400 and "expire" in detail.lower():
                _consume_pending_exact(sess["state"])
                raise OAuthError(tr("ai.oauth.openai_device_expired"), status=400, provider="openai")
            raise OAuthError(tr("ai.oauth.err_exchange", provider="openai", detail=detail), status=400, provider="openai")
        return _openai_exchange_and_save(sess, auth_code, dev_verifier, OPENAI_DEVICE_REDIRECT_URI, cfg, now)

    # 3. PKCE Authorization Code exchange (OpenRouter / OpenAI / Gemini)
    if not code_val or not _CODE_RE.match(code_val):
        raise OAuthError(tr("ai.oauth.err_code"), status=400, provider=prov)

    verifier = str(sess.get("code_verifier") or "")
    if prov == "openrouter":
        status_code, data, raw_text = _oauth_request_json(
            OPENROUTER_KEYS_URL,
            provider="openrouter",
            json_payload={
                "code": code_val,
                "code_verifier": verifier,
                "code_challenge_method": "S256",
            },
            cfg=cfg,
        )
        api_key = str(data.get("key") or "").strip()
        if status_code >= 400 or not api_key:
            detail = str(
                (data.get("error") or {}).get("message")
                if isinstance(data.get("error"), dict)
                else (data.get("error") or raw_text[:160] or ("HTTP %d" % status_code))
            )
            raise OAuthError(tr("ai.oauth.err_exchange", provider="openrouter", detail=detail), status=400, provider="openrouter")
        _consume_pending_exact(sess["state"])
        pub = store.set_oauth_bundle(
            "openrouter",
            {
                "access_token": api_key,
                "refresh_token": "",
                "expires_at": 0,
                "token_type": "Bearer",
                "client_id": "",
                "account_hint": "OpenRouter OAuth",
                "connected_at": now,
            },
            activate_provider=True,
        )
        return {"ok": True, "provider": "openrouter", "oauth": pub}

    if prov == "openai":
        return _openai_exchange_and_save(
            sess, code_val, verifier, str(sess.get("redirect_uri") or OPENAI_DEFAULT_REDIRECT_URI), cfg, now)

    # Gemini PKCE
    cid = str(sess.get("client_id") or "").strip()
    redirect_uri = str(sess.get("redirect_uri") or GEMINI_LOOPBACK_REDIRECT)
    form = {
        "grant_type": "authorization_code",
        "client_id": cid,
        "code": code_val,
        "redirect_uri": redirect_uri,
        "code_verifier": verifier,
    }
    csec = store.get_oauth_client_secret("gemini")
    if csec:
        form["client_secret"] = csec
    status_code, data, raw_text = _oauth_request_json(
        GEMINI_TOKEN_URL,
        provider="gemini",
        form_payload=form,
        cfg=cfg,
    )
    acc = str(data.get("access_token") or "").strip()
    if status_code >= 400 or not acc:
        detail = str(data.get("error_description") or data.get("error") or raw_text[:160] or ("HTTP %d" % status_code))
        raise OAuthError(tr("ai.oauth.err_exchange", provider="gemini", detail=detail), status=400, provider="gemini")
    _consume_pending_exact(sess["state"])
    try:
        exp_in = max(60, int(data.get("expires_in") or 3600))
    except (TypeError, ValueError):
        exp_in = 3600
    hint = _extract_jwt_account_hint(str(data.get("id_token") or "")) or "Google OAuth"
    pub = store.set_oauth_bundle(
        "gemini",
        {
            "access_token": acc,
            "refresh_token": str(data.get("refresh_token") or "").strip(),
            "expires_at": now + exp_in,
            "token_type": str(data.get("token_type") or "Bearer"),
            "client_id": cid,
            "account_hint": hint,
            "connected_at": now,
        },
        activate_provider=True,
    )
    return {"ok": True, "provider": "gemini", "oauth": pub}


# ---------------------------------------------------------------------------
# 3. Automatic Refresh & Unified Credential Resolution
# ---------------------------------------------------------------------------

def refresh_oauth_token(provider, cfg=None, force=False):
    """Refresh an expired or expiring OAuth ``access_token`` under ``store.ai_lock()``."""
    cfg = cfg or store.load_config()
    prov = str(provider or "").strip().lower()
    if prov not in ("openai", "gemini"):
        bundle = store.get_oauth_bundle(prov)
        if bundle and bundle.get("access_token"):
            return bundle["access_token"]
        raise OAuthError(tr("ai.oauth.err_refresh", provider=prov), status=401, provider=prov)

    with store.ai_lock():
        bundle = store.get_oauth_bundle(prov)
        if not bundle:
            raise OAuthError(tr("ai.oauth.err_refresh", provider=prov), status=401, provider=prov)
        now = int(time.time())
        exp = int(bundle.get("expires_at") or 0)
        if not force and bundle.get("access_token") and exp > now + REFRESH_SKEW_SEC:
            return bundle["access_token"]

        ref_tok = str(bundle.get("refresh_token") or "").strip()
        if not ref_tok:
            raise OAuthError(tr("ai.oauth.err_refresh", provider=prov), status=401, provider=prov)

        if prov == "openai":
            cid = str(bundle.get("client_id") or (cfg.get("oauth_client_ids") or {}).get("openai") or OPENAI_DEFAULT_CLIENT_ID)
            status_code, data, raw_text = _oauth_request_json(
                OPENAI_TOKEN_URL,
                provider="openai",
                form_payload={
                    "grant_type": "refresh_token",
                    "client_id": cid,
                    "refresh_token": ref_tok,
                },
                cfg=cfg,
            )
            token_url_prov = "openai"
        else:
            cid = str(bundle.get("client_id") or (cfg.get("oauth_client_ids") or {}).get("gemini") or "").strip()
            form = {
                "grant_type": "refresh_token",
                "client_id": cid,
                "refresh_token": ref_tok,
            }
            csec = store.get_oauth_client_secret("gemini")
            if csec:
                form["client_secret"] = csec
            status_code, data, raw_text = _oauth_request_json(
                GEMINI_TOKEN_URL,
                provider="gemini",
                form_payload=form,
                cfg=cfg,
            )
            token_url_prov = "gemini"

        new_acc = str(data.get("access_token") or "").strip()
        if status_code >= 400 or not new_acc:
            detail = str(data.get("error_description") or data.get("error") or raw_text[:120] or ("HTTP %d" % status_code))
            raise OAuthError(tr("ai.oauth.err_exchange", provider=token_url_prov, detail=detail), status=401, provider=token_url_prov)

        new_ref = str(data.get("refresh_token") or "").strip() or ref_tok
        exp_in = max(60, int(data.get("expires_in") or 3600))
        id_tok_raw = str(data.get("id_token") or "")
        new_hint = (
            _extract_jwt_account_hint(id_tok_raw)
            or _extract_jwt_account_hint(new_acc)
            or bundle.get("account_hint")
            or ("%s OAuth" % prov.capitalize())
        )
        acct_id = str(bundle.get("account_id") or "").strip()
        if prov == "openai":
            acct_id = _extract_openai_account_id(
                id_tok_raw,
                new_acc,
                fallback_account_id=str(data.get("account_id") or acct_id),
            )
        store.set_oauth_bundle(
            prov,
            {
                "access_token": new_acc,
                "refresh_token": new_ref,
                "expires_at": now + exp_in,
                "token_type": str(data.get("token_type") or bundle.get("token_type") or "Bearer"),
                "client_id": cid,
                "account_id": acct_id,
                "account_hint": new_hint,
                "connected_at": bundle.get("connected_at") or now,
            },
        )
        return new_acc


def get_valid_access_token(provider, cfg=None):
    """Return a valid OAuth ``access_token`` for ``provider``, auto-refreshing if near/past expiry."""
    cfg = cfg or store.load_config()
    prov = str(provider or "").strip().lower()
    bundle = store.get_oauth_bundle(prov)
    if not bundle:
        return ""
    now = int(time.time())
    exp = int(bundle.get("expires_at") or 0)
    acc = str(bundle.get("access_token") or "").strip()
    if (not acc or (exp > 0 and exp - REFRESH_SKEW_SEC <= now)) and bundle.get("refresh_token"):
        return refresh_oauth_token(prov, cfg=cfg)
    return acc


def resolve_provider_auth(provider, explicit_api_key=None, cfg=None):
    """Resolve active credential for ``provider`` -> ``{'token': str, 'auth_type': 'api_key'|'oauth_bearer'|'none'}``."""
    cfg = cfg or store.load_config()
    prov = str(provider or cfg.get("provider") or "gemini").strip().lower()
    if explicit_api_key is not None:
        clean_exp = str(explicit_api_key or "").strip()
        if clean_exp:
            is_cgpt, cgpt_acct = _is_openai_chatgpt_jwt(prov, clean_exp)
            if is_cgpt:
                return {"token": clean_exp, "auth_type": "oauth_bearer", "account_id": cgpt_acct}
            return {"token": clean_exp, "auth_type": "api_key"}

    amode = store.effective_auth_mode(prov, cfg)
    if amode == "oauth":
        try:
            tok = get_valid_access_token(prov, cfg=cfg)
        except OAuthError as exc:
            raise providers.ProviderError(exc.message, status=exc.status, provider=prov)
        if tok:
            bundle = store.get_oauth_bundle(prov) or {}
            acct_id = _clean_account_id(bundle.get("account_id"))
            if not acct_id and prov == "openai":
                acct_id = _extract_openai_account_id("", tok)
            return {"token": tok, "auth_type": "oauth_bearer", "account_id": acct_id}

    static_key = store.get_api_key(prov)
    if static_key:
        is_cgpt, cgpt_acct = _is_openai_chatgpt_jwt(prov, static_key)
        if is_cgpt:
            return {"token": static_key, "auth_type": "oauth_bearer", "account_id": cgpt_acct}
        return {"token": static_key, "auth_type": "api_key"}
    return {"token": "", "auth_type": "none"}


def disconnect_oauth(provider):
    """Disconnect OAuth for ``provider`` and revert to ``api_key`` mode."""
    prov = str(provider or "").strip().lower()
    if prov not in OAUTH_PROVIDERS:
        raise OAuthError(tr("ai.oauth.unsupported", provider=prov), status=400, provider=prov)
    return store.clear_oauth_bundle(prov)
