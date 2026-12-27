"""Persistent configuration, secret storage, masking, and MCP Bearer token store.

- Non-secret AI settings live in ``/etc/kaskad/ai.json`` (mode ``0600``, atomic write).
- Provider API keys, confirmation HMAC secret, and SHA-256 hashed MCP Bearer tokens
  live strictly in ``/etc/kaskad/secrets.json`` (mode ``0600`` via ``kaskad.secrets``).
- Zero idle footprint: nothing is read or written at import time.
"""

import binascii
import contextlib
import fcntl
import hashlib
import hmac
import ipaddress
import json
import os
import re
import threading
import time
from urllib.parse import urlsplit, urlunsplit

from .. import paths, secrets, util
from ..i18n import tr
from ..mcp import ext as mcp_ext

_AI_RLOCK = threading.RLock()
_AI_LOCK_LOCAL = threading.local()

_FORBIDDEN_METADATA_HOSTS = frozenset((
    "metadata.google.internal",
    "metadata.goog",
    "metadata",
    "instance-data",
    "instance-data.ec2.internal",
))
_FORBIDDEN_METADATA_NETS_V4 = (
    ipaddress.ip_network("0.0.0.0/8"),
    ipaddress.ip_network("100.64.0.0/10"),      # CGNAT + Alibaba Cloud IMDS 100.100.100.200
    ipaddress.ip_network("169.254.0.0/16"),     # Link-local + AWS/GCP/Azure/OpenStack IMDS 169.254.169.254
    ipaddress.ip_network("224.0.0.0/4"),
    ipaddress.ip_network("240.0.0.0/4"),
)
_FORBIDDEN_METADATA_NETS_V6 = (
    ipaddress.ip_network("fe80::/10"),          # IPv6 link-local
    ipaddress.ip_network("fd00:ec2::254/128"),  # AWS IPv6 IMDS
    ipaddress.ip_network("ff00::/8"),           # IPv6 multicast
    ipaddress.ip_network("64:ff9b::/96"),       # NAT64
    ipaddress.ip_network("64:ff9b:1::/48"),
)


def ensure_private_parent(file_path):
    """Ensure parent directory of ``file_path`` exists without EVER chmodding ``/run/kaskad`` to 0700."""
    parent = os.path.normpath(os.path.dirname(os.path.abspath(file_path)))
    rdir = os.path.normpath(os.path.abspath(paths.run_dir()))
    if parent == rdir or rdir.startswith(parent + os.sep):
        util.ensure_run_dir()
        return
    if parent.startswith(rdir + os.sep):
        util.ensure_run_dir()
    util.ensure_dir(parent, 0o700)


def ai_run_dir():
    """Return ``/run/kaskad/ai`` (0700) while preserving ``/run/kaskad`` at ``0711`` for nginx."""
    util.ensure_run_dir()
    sub = os.path.join(paths.run_dir(), "ai")
    util.ensure_dir(sub, 0o700)
    return sub


@contextlib.contextmanager
def ai_lock():
    """Reentrant thread + flock guard for AI state files (never collides with state.locked or self-deadlocks)."""
    with _AI_RLOCK:
        depth = int(getattr(_AI_LOCK_LOCAL, "depth", 0))
        if depth > 0:
            _AI_LOCK_LOCAL.depth = depth + 1
            try:
                yield
            finally:
                _AI_LOCK_LOCAL.depth = depth
            return
        lpath = os.path.join(ai_run_dir(), "ai.lock")
        fd = os.open(lpath, os.O_RDWR | os.O_CREAT, 0o600)
        _AI_LOCK_LOCAL.depth = 1
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            yield
        finally:
            _AI_LOCK_LOCAL.depth = 0
            try:
                fcntl.flock(fd, fcntl.LOCK_UN)
            finally:
                os.close(fd)

PROVIDERS = ("openai", "gemini", "groq", "openrouter", "ollama")
OAUTH_PROVIDERS = ("openrouter", "openai", "gemini")
AUTH_MODES = ("api_key", "oauth")
MODES = ("helper", "operator", "autopilot")
VOICE_SCOPES = ("readonly", "safe", "all_confirm")
STT_PROVIDERS = ("auto", "gemini", "groq", "openai", "custom")

DEFAULT_MODELS = {
    "openai": "gpt-4o",
    "gemini": "gemini-2.5-flash",
    "groq": "llama-3.3-70b-versatile",
    "openrouter": "anthropic/claude-3.5-sonnet",
    "ollama": "qwen2.5:14b",
}

DEFAULT_OPENAI_CODEX_MODEL = "gpt-6.2-sol"
LEGACY_OPENAI_NON_CODEX_MODELS = frozenset((
    "gpt-4o",
    "gpt-4o-mini",
    "gpt-4.1",
    "gpt-4.1-mini",
    "o4-mini",
    "gpt-5.4",
    "gpt-5",
    "gpt-5-codex",
    "gpt-5-codex-mini",
))

DEFAULT_BASE_URLS = {
    "openai": "https://api.openai.com/v1",
    "gemini": "https://generativelanguage.googleapis.com/v1beta",
    "groq": "https://api.groq.com/openai/v1",
    "openrouter": "https://openrouter.ai/api/v1",
    "ollama": "http://127.0.0.1:11434",
}

TOKEN_LIMITS = {"daily_token_limit": (1000, 50_000_000), "monthly_token_limit": (0, 1_550_000_000)}

DEFAULT_CONFIG = {
    "provider": "gemini",
    "model": "gemini-2.5-flash",
    "models_by_provider": {},
    "base_url": "",
    "base_urls_by_provider": {},
    "auth_modes_by_provider": {},
    "oauth_client_ids": {},
    "proxy_url": "",
    "ollama_use_proxy": False,
    "cloud_use_proxy": True,
    "stt_provider": "auto",
    "stt_model": "",
    "stt_url": "",
    "mode": "operator",
    "mode_epoch": "",
    "voice_scope": "safe",
    "memory_enabled": True,
    "daily_token_limit": 2_000_000,
    "monthly_token_limit": 0,
    "tokens_month": "",
    "tokens_this_month": 0,
    "tokens_day": "",
    "tokens_today": 0,
    "last_step": None,
    "last_voice": None,
    "updated_at": 0,
}

_TOKEN_PATTERNS = re.compile(
    r"(?:ksk_(?:mcp|v1)_[A-Za-z0-9_-]{12,}"
    r"|sk-(?:proj-|or-v1-)?[A-Za-z0-9_-]{16,}"
    r"|gsk_[A-Za-z0-9_-]{16,}"
    r"|AIza[0-9A-Za-z_-]{20,}"
    r"|ya29\.[A-Za-z0-9_.-]{16,}"
    r"|1//[A-Za-z0-9_-]{20,}"
    r"|rt_[A-Za-z0-9_.-]{16,}"
    r"|eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}"
    r"|\b\d{7,12}:[A-Za-z0-9_-]{30,}\b)"
)


def ai_config_path():
    return os.environ.get("KASKAD_AI_CONFIG") or paths.P("/etc/kaskad/ai.json")


def ai_memory_db_path():
    return os.environ.get("KASKAD_AI_MEMORY_DB") or paths.P("/var/lib/kaskad/ai_memory.db")


def _legacy_memory_prefs_path():
    return os.path.join(os.path.dirname(ai_memory_db_path()), "ai_memory_prefs.json")


def _legacy_memory_enabled():
    """Older panels stored an opt-out beside the database. Carry it into ai.json on the next save."""
    try:
        with open(_legacy_memory_prefs_path(), "r", encoding="utf-8") as fh:
            doc = json.load(fh)
    except FileNotFoundError:
        return True
    except (OSError, ValueError):
        return False
    return isinstance(doc, dict) and doc.get("memory_enabled") is True


def ai_confirms_path():
    return os.environ.get("KASKAD_AI_CONFIRMS") or os.path.join(paths.run_dir(), "ai", "ai_confirms.json")


def ai_rollbacks_path():
    return os.environ.get("KASKAD_AI_ROLLBACKS") or paths.P("/var/lib/kaskad/ai_rollbacks.json")


def utc_day(ts=None):
    return time.strftime("%Y-%m-%d", time.gmtime(time.time() if ts is None else ts))


def mask_secret(value):
    """Mask an API key for UI display (e.g. ``AIza••••••••••a9f2``)."""
    if not isinstance(value, str) or not value.strip():
        return ""
    raw = value.strip()
    if len(raw) <= 8:
        return "\u2022" * 8
    return "%s%s%s" % (raw[:4], "\u2022" * 10, raw[-4:])


def _known_secret_values():
    vals = []
    try:
        sec = secrets.load()
    except Exception:  # noqa: BLE001
        sec = {}
    if isinstance(sec, dict):
        for k, v in sec.items():
            if isinstance(v, str) and len(v) >= 8 and (
                k.startswith("ai.") or k.startswith("bot.") or "token" in k or "key" in k or "secret" in k
            ):
                vals.append(v)
    return vals


def scrub_secrets(obj, extra_secrets=None):
    """Recursively scrub API keys, bot tokens, and MCP tokens from strings/dicts/lists."""
    known = list(_known_secret_values())
    if extra_secrets:
        for item in extra_secrets:
            if isinstance(item, str) and len(item) >= 8:
                known.append(item)

    def _clean_str(text):
        out = text
        for val in known:
            if val in out:
                out = out.replace(val, "[REDACTED]")
        out = _TOKEN_PATTERNS.sub("[REDACTED]", out)
        return out

    def _walk(val, depth=0):
        if depth > 12:
            return val
        if isinstance(val, str):
            return _clean_str(val)
        if isinstance(val, list):
            return [_walk(x, depth + 1) for x in val]
        if isinstance(val, tuple):
            return tuple(_walk(x, depth + 1) for x in val)
        if isinstance(val, dict):
            cleaned = {}
            for k, v in val.items():
                ks = str(k)
                if ks.lower() in ("api_key", "apikey", "authorization", "x-goog-api-key", "secret_raw"):
                    cleaned[k] = "[REDACTED]"
                else:
                    cleaned[k] = _walk(v, depth + 1)
            return cleaned
        return val

    return _walk(obj)


def is_forbidden_direct_ip(ip_val, allow_local=False):
    """Return True if ``ip_val`` is cloud metadata, link-local, CGNAT, multicast, or (unless ``allow_local``) private/loopback."""
    if ip_val is None:
        return True
    s = str(ip_val).strip()
    if not s or "%" in s:
        return True
    if s.startswith("[") and s.endswith("]"):
        s = s[1:-1]
    try:
        addr = ipaddress.ip_address(s)
    except ValueError:
        return True

    if addr.version == 6:
        if addr.ipv4_mapped is not None:
            return is_forbidden_direct_ip(addr.ipv4_mapped, allow_local=allow_local)
        if addr.sixtofour is not None or addr.teredo is not None:
            return True
        if int(addr) > 1 and int(addr) < (1 << 32):
            return True
        for net6 in _FORBIDDEN_METADATA_NETS_V6:
            if addr in net6:
                return True
    else:
        for net4 in _FORBIDDEN_METADATA_NETS_V4:
            if addr in net4:
                return True

    if addr.is_link_local or addr.is_multicast or addr.is_unspecified:
        return True
    if not allow_local:
        if addr.is_loopback or addr.is_private or addr.is_reserved or not addr.is_global:
            return True
    return False


def validate_endpoint_url(raw_url, provider="gemini", is_stt=False):
    """Validate ``base_url`` / ``stt_url`` scheme, credentials, host, and literal SSRF targets.

    - Cloud providers (``openai``, ``gemini``, ``groq``, ``openrouter``) require ``https://``
      and public hosts (preventing cleartext API-key exfiltration and local/metadata SSRF).
    - ``ollama`` and ``custom`` STT allow ``http://`` and ``127.0.0.1`` / ``::1`` / RFC1918 LAN,
      while STILL blocking link-local & cloud instance metadata (``169.254.0.0/16``, ``100.64.0.0/10``,
      ``fd00:ec2::254``, ``fe80::/10``, ``metadata.google.internal``).
    """
    s = str(raw_url or "").strip()
    if not s:
        return ""
    if len(s) > 1024 or any(ord(ch) < 33 or ord(ch) == 127 for ch in s):
        raise ValueError("Invalid endpoint URL")
    prov = str(provider or "gemini").strip().lower()
    allow_local = (prov == "ollama") or (bool(is_stt) and prov in ("custom", "ollama"))
    allowed_schemes = ("http", "https") if allow_local else ("https",)

    try:
        parts = urlsplit(s)
    except ValueError:
        raise ValueError("Invalid endpoint URL")
    scheme = (parts.scheme or "").lower()
    if scheme not in allowed_schemes:
        raise ValueError("Scheme %s:// is not allowed for %s" % (scheme or "none", prov))
    if parts.username is not None or parts.password is not None or parts.fragment:
        raise ValueError("Credentials and fragments are forbidden in endpoint URL")
    host = parts.hostname
    if not host or "%" in host:
        raise ValueError("Missing or scoped hostname in endpoint URL")
    host_clean = host.rstrip(".").lower()
    if not host_clean:
        raise ValueError("Empty hostname in endpoint URL")
    if host_clean in _FORBIDDEN_METADATA_HOSTS or host_clean.endswith(".metadata.google.internal"):
        raise ValueError("SSRF blocked: cloud metadata host is forbidden")
    try:
        port = parts.port
    except ValueError:
        raise ValueError("Invalid port in endpoint URL")
    if port is not None and not (1 <= int(port) <= 65535):
        raise ValueError("Port out of range in endpoint URL")

    try:
        ipaddress.ip_address(host_clean)
        is_literal = True
    except ValueError:
        is_literal = False

    if is_literal:
        if is_forbidden_direct_ip(host_clean, allow_local=allow_local):
            raise ValueError("SSRF blocked: target IP %s is forbidden" % host_clean)
    else:
        # Reject integer / hex / octal IPv4 obfuscation such as 2130706433 or 0x7f000001
        if re.match(r"^(?:0x[0-9a-f]+|\d+)$", host_clean) or all(
            re.match(r"^(?:0x[0-9a-f]+|0[0-7]+|\d+)$", p) for p in host_clean.split(".")
        ):
            raise ValueError("SSRF blocked: numeric IP obfuscation is forbidden")
        if not allow_local and (host_clean == "localhost" or host_clean.endswith(".localhost")):
            raise ValueError("SSRF blocked: localhost is forbidden for cloud provider %s" % prov)

    netloc = "[%s]" % host_clean if ":" in host_clean else host_clean
    if port is not None:
        netloc = "%s:%d" % (netloc, int(port))
    clean_path = (parts.path or "").rstrip("/")
    return urlunsplit((scheme, netloc, clean_path, parts.query, ""))


def _safe_url_or_empty(raw_url, provider, is_stt=False):
    s = str(raw_url or "").strip()
    if not s:
        return ""
    try:
        return validate_endpoint_url(s, provider=provider, is_stt=is_stt)
    except ValueError:
        return ""


def _counter(value):
    try:
        return max(0, int(value or 0))
    except (TypeError, ValueError, OverflowError):
        return 0


def _normalize_config(raw):
    cfg = dict(DEFAULT_CONFIG)
    if isinstance(raw, dict):
        for k in DEFAULT_CONFIG:
            if k in raw:
                cfg[k] = raw[k]
    prov = str(cfg.get("provider") or "gemini").strip().lower()
    if prov not in PROVIDERS:
        prov = "gemini"
    cfg["provider"] = prov

    mbp = cfg.get("models_by_provider")
    cfg["models_by_provider"] = dict(mbp) if isinstance(mbp, dict) else {}
    ubp = cfg.get("base_urls_by_provider")
    cfg["base_urls_by_provider"] = dict(ubp) if isinstance(ubp, dict) else {}

    model = str(cfg.get("model") or "").strip()
    if not model:
        model = str(cfg["models_by_provider"].get(prov) or DEFAULT_MODELS[prov])
    cfg["model"] = model
    cfg["models_by_provider"][prov] = model

    clean_ubp = {}
    for k_p, v_u in cfg["base_urls_by_provider"].items():
        kp = str(k_p).strip().lower()
        if kp in PROVIDERS and v_u:
            su = _safe_url_or_empty(v_u, kp, is_stt=False)
            if su:
                clean_ubp[kp] = su
    cfg["base_urls_by_provider"] = clean_ubp

    base_url = _safe_url_or_empty(cfg.get("base_url"), prov, is_stt=False)
    if not base_url and prov in cfg["base_urls_by_provider"]:
        base_url = cfg["base_urls_by_provider"].get(prov) or ""
    cfg["base_url"] = base_url
    if base_url:
        cfg["base_urls_by_provider"][prov] = base_url

    mode = str(cfg.get("mode") or "operator").strip().lower()
    if mode not in MODES:
        mode = "operator"
    cfg["mode"] = mode

    vscode = str(cfg.get("voice_scope") or "safe").strip().lower()
    if vscode not in VOICE_SCOPES:
        vscode = "safe"
    cfg["voice_scope"] = vscode
    cfg["memory_enabled"] = cfg["memory_enabled"] is True
    if not cfg["memory_enabled"]:
        cfg["last_voice"] = None

    stt_prov = str(cfg.get("stt_provider") or "auto").strip().lower()
    if stt_prov not in STT_PROVIDERS:
        stt_prov = "auto"
    cfg["stt_provider"] = stt_prov

    for field, (low, high) in TOKEN_LIMITS.items():
        try:
            value = int(cfg[field])
        except (TypeError, ValueError, OverflowError):
            value = DEFAULT_CONFIG[field]
        if field == "daily_token_limit" and (not value or (
                value == 150000 and isinstance(raw, dict) and "monthly_token_limit" not in raw)):
            # Legacy files stored the old default without any indication of user intent.
            # Every new save includes monthly_token_limit, so explicitly choosing 150000 sticks.
            value = DEFAULT_CONFIG[field]
        cfg[field] = max(low, min(high, value))

    today = utc_day()
    month = today[:7]
    old_day = str(cfg.get("tokens_day") or "")
    day_used = _counter(cfg["tokens_today"])
    month_used = _counter(cfg["tokens_this_month"]) if cfg["tokens_month"] == month else 0
    # Carry over the last known day even on upgrade after midnight within the same month.
    if old_day[:7] == month:
        month_used = max(month_used, day_used)
    cfg.update(tokens_day=today, tokens_today=day_used if old_day == today else 0,
               tokens_month=month, tokens_this_month=month_used)

    cfg["ollama_use_proxy"] = bool(cfg.get("ollama_use_proxy", False))
    cfg["cloud_use_proxy"] = cfg.get("cloud_use_proxy") is not False
    cfg["proxy_url"] = str(cfg.get("proxy_url") or "").strip()
    cfg["stt_model"] = str(cfg.get("stt_model") or "").strip()
    stt_eff_prov = stt_prov if stt_prov != "auto" else "custom"
    cfg["stt_url"] = _safe_url_or_empty(cfg.get("stt_url"), stt_eff_prov, is_stt=True)

    raw_am = cfg.get("auth_modes_by_provider")
    norm_am = {}
    if isinstance(raw_am, dict):
        for kp, vm in raw_am.items():
            kp_s = str(kp or "").strip().lower()
            vm_s = str(vm or "").strip().lower()
            if kp_s in OAUTH_PROVIDERS and vm_s in AUTH_MODES:
                norm_am[kp_s] = vm_s
    cfg["auth_modes_by_provider"] = norm_am
    # The compatible endpoint belongs exclusively to the API key. Keep it in
    # the provider map while ChatGPT is selected, never in the active endpoint.
    if prov == "openai":
        auth = norm_am.get(prov, "api_key")
        cfg["models_by_provider"]["openai_" + auth] = model
        if auth == "oauth":
            cfg["base_url"] = ""

    raw_cids = cfg.get("oauth_client_ids")
    norm_cids = {}
    if isinstance(raw_cids, dict):
        for kp, cid in raw_cids.items():
            kp_s = str(kp or "").strip().lower()
            cid_s = re.sub(r"[\x00-\x1f\x7f]", "", str(cid or "")).strip()[:256]
            if kp_s in OAUTH_PROVIDERS and cid_s:
                norm_cids[kp_s] = cid_s
    cfg["oauth_client_ids"] = norm_cids
    return cfg


def load_config():
    """Load ``/etc/kaskad/ai.json`` safely without writing when absent (zero idle footprint)."""
    path = ai_config_path()
    try:
        with open(path, "r", encoding="utf-8") as fh:
            raw = json.load(fh)
    except FileNotFoundError:
        raw = {}
    except (OSError, ValueError):
        raw = {"memory_enabled": False}
    if not isinstance(raw, dict):
        raw = {"memory_enabled": False}
    if "memory_enabled" not in raw:
        raw["memory_enabled"] = _legacy_memory_enabled()
    return _normalize_config(raw)


def save_config(patch):
    """Merge ``patch`` into ``/etc/kaskad/ai.json`` atomically with mode ``0600``."""
    with ai_lock():
        cur = load_config()
        old_mode = cur["mode"]
        if isinstance(patch, dict):
            target_prov = str(patch.get("provider") or cur["provider"]).strip().lower()
            old_auth = cur["auth_modes_by_provider"].get("openai", "api_key")
            if "base_url" in patch and not str(patch.get("base_url") or "").strip():
                cur["base_urls_by_provider"].pop(target_prov, None)
            if "base_url" in patch and str(patch.get("base_url") or "").strip():
                patch = dict(patch)
                patch["base_url"] = validate_endpoint_url(patch["base_url"], provider=target_prov, is_stt=False)
            if "stt_url" in patch and str(patch.get("stt_url") or "").strip():
                stt_p = str(patch.get("stt_provider") or cur.get("stt_provider") or "custom").strip().lower()
                patch = dict(patch)
                patch["stt_url"] = validate_endpoint_url(
                    patch["stt_url"],
                    provider=("custom" if stt_p == "auto" else stt_p),
                    is_stt=True,
                )
            new_prov = patch.get("provider")
            if new_prov is not None:
                p = str(new_prov).strip().lower()
                if p in PROVIDERS and p != cur["provider"]:
                    cur["provider"] = p
                    if "model" not in patch or not str(patch.get("model") or "").strip():
                        cur["model"] = cur["models_by_provider"].get(p) or DEFAULT_MODELS[p]
                    if "base_url" not in patch:
                        cur["base_url"] = cur["base_urls_by_provider"].get(p) or ""
            for key in (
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
                "memory_enabled",
                "daily_token_limit",
                "monthly_token_limit",
                "last_step",
                "last_voice",
            ):
                if key in patch:
                    cur[key] = patch[key]
            if isinstance(patch.get("auth_modes_by_provider"), dict):
                merged_am = dict(cur.get("auth_modes_by_provider") or {})
                merged_am.update(patch["auth_modes_by_provider"])
                cur["auth_modes_by_provider"] = merged_am
            if "auth_mode" in patch and target_prov in OAUTH_PROVIDERS:
                am_val = str(patch.get("auth_mode") or "").strip().lower()
                if am_val in AUTH_MODES:
                    merged_am = dict(cur.get("auth_modes_by_provider") or {})
                    merged_am[target_prov] = am_val
                    cur["auth_modes_by_provider"] = merged_am
            new_auth = cur["auth_modes_by_provider"].get("openai", "api_key")
            if old_auth != new_auth and new_auth in AUTH_MODES:
                models = cur["models_by_provider"]
                default = DEFAULT_OPENAI_CODEX_MODEL if new_auth == "oauth" else DEFAULT_MODELS["openai"]
                models["openai"] = models.get("openai_" + new_auth) or default
                if cur["provider"] == "openai" and not patch.get("model"):
                    cur["model"] = models["openai"]
            if isinstance(patch.get("oauth_client_ids"), dict):
                merged_cid = dict(cur.get("oauth_client_ids") or {})
                merged_cid.update(patch["oauth_client_ids"])
                cur["oauth_client_ids"] = merged_cid
            if "oauth_client_id" in patch and target_prov in OAUTH_PROVIDERS:
                merged_cid = dict(cur.get("oauth_client_ids") or {})
                cid_clean = re.sub(r"[\x00-\x1f\x7f]", "", str(patch.get("oauth_client_id") or "")).strip()[:256]
                if cid_clean:
                    merged_cid[target_prov] = cid_clean
                else:
                    merged_cid.pop(target_prov, None)
                cur["oauth_client_ids"] = merged_cid
        cur = _normalize_config(cur)
        if cur["mode"] != old_mode:
            cur["mode_epoch"] = binascii.hexlify(os.urandom(8)).decode("ascii")
        cur["updated_at"] = int(time.time())
        path = ai_config_path()
        ensure_private_parent(path)
        util.atomic_write(path, util.json_text(cur), 0o600)
        return cur


def get_api_key(provider=None):
    """Read provider API key from ``/etc/kaskad/secrets.json``."""
    prov = str(provider or load_config().get("provider") or "gemini").strip().lower()
    val = secrets.get("ai.key.%s" % prov, "")
    return str(val or "").strip()


def set_api_key(provider, api_key):
    """Store or clear provider API key strictly in ``/etc/kaskad/secrets.json`` (mode ``0600``)."""
    prov = str(provider or "gemini").strip().lower()
    if prov not in PROVIDERS and prov != "stt":
        raise ValueError("Unknown AI provider: %s" % prov)
    clean = str(api_key or "").strip()
    with ai_lock():
        kname = "ai.key.%s" % prov
        if clean:
            secrets.set(kname, clean)
            if prov in OAUTH_PROVIDERS and os.path.isfile(ai_config_path()):
                save_config({"provider": prov, "auth_mode": "api_key"})
        else:
            secrets.delete(kname)
    return mask_secret(clean)


def get_oauth_bundle(provider=None):
    """Read OAuth token bundle for ``provider`` from ``/etc/kaskad/secrets.json`` (never returned raw to UI)."""
    prov = str(provider or load_config().get("provider") or "gemini").strip().lower()
    if prov not in OAUTH_PROVIDERS:
        return None
    raw = secrets.get("ai.oauth.%s" % prov, "")
    if not raw or not isinstance(raw, str):
        return None
    try:
        doc = json.loads(raw)
    except ValueError:
        return None
    if not isinstance(doc, dict):
        return None
    access_tok = str(doc.get("access_token") or "").strip()
    refresh_tok = str(doc.get("refresh_token") or "").strip()
    if not access_tok and not refresh_tok:
        return None
    try:
        exp = max(0, int(doc.get("expires_at") or 0))
    except (TypeError, ValueError):
        exp = 0
    try:
        conn_at = max(0, int(doc.get("connected_at") or 0))
    except (TypeError, ValueError):
        conn_at = 0
    return {
        "access_token": access_tok,
        "refresh_token": refresh_tok,
        "expires_at": exp,
        "token_type": str(doc.get("token_type") or "Bearer").strip(),
        "client_id": str(doc.get("client_id") or "").strip()[:256],
        "account_id": str(doc.get("account_id") or "").strip()[:128],
        "account_hint": str(doc.get("account_hint") or "").strip()[:120],
        "connected_at": conn_at,
    }


def set_oauth_bundle(provider, bundle, activate_provider=False):
    """Persist OAuth token bundle strictly in ``/etc/kaskad/secrets.json`` (mode ``0600``) and activate ``oauth`` mode."""
    prov = str(provider or "").strip().lower()
    if prov not in OAUTH_PROVIDERS:
        raise ValueError("Provider does not support OAuth: %s" % prov)
    if not isinstance(bundle, dict):
        raise ValueError("OAuth bundle must be a dict")
    access_tok = str(bundle.get("access_token") or "").strip()
    refresh_tok = str(bundle.get("refresh_token") or "").strip()
    if not access_tok and not refresh_tok:
        raise ValueError("OAuth bundle requires access_token or refresh_token")
    try:
        exp = max(0, int(bundle.get("expires_at") or 0))
    except (TypeError, ValueError):
        exp = 0
    now = int(time.time())
    clean_doc = {
        "access_token": access_tok,
        "refresh_token": refresh_tok,
        "expires_at": exp,
        "token_type": str(bundle.get("token_type") or "Bearer").strip(),
        "client_id": re.sub(r"[\x00-\x1f\x7f]", "", str(bundle.get("client_id") or "")).strip()[:256],
        "account_id": re.sub(r"[\x00-\x1f\x7f]", "", str(bundle.get("account_id") or "")).strip()[:128],
        "account_hint": scrub_secrets(re.sub(r"[\x00-\x1f\x7f]", "", str(bundle.get("account_hint") or "")).strip())[:120],
        "connected_at": int(bundle.get("connected_at") or now),
    }
    with ai_lock():
        cur = load_config()
        secrets.set("ai.oauth.%s" % prov, util.json_text(clean_doc))
        patch = {"auth_modes_by_provider": {prov: "oauth"}}
        if clean_doc["client_id"]:
            patch["oauth_client_ids"] = {prov: clean_doc["client_id"]}
        if activate_provider:
            patch["provider"] = prov
            model_slot = "openai_oauth" if prov == "openai" else prov
            saved_m = str((cur.get("models_by_provider") or {}).get(model_slot) or "").strip()
            if prov == "openai" and (not saved_m or saved_m in LEGACY_OPENAI_NON_CODEX_MODELS):
                patch["model"] = DEFAULT_OPENAI_CODEX_MODEL
            elif not saved_m:
                patch["model"] = DEFAULT_MODELS[prov]
        save_config(patch)
    return oauth_public_status(prov)


def clear_oauth_bundle(provider):
    """Remove ``ai.oauth.<provider>`` from ``secrets.json`` and fall back to ``api_key`` auth mode."""
    prov = str(provider or "").strip().lower()
    if prov not in OAUTH_PROVIDERS:
        raise ValueError("Provider does not support OAuth: %s" % prov)
    with ai_lock():
        secrets.delete("ai.oauth.%s" % prov)
        if os.path.isfile(ai_config_path()):
            save_config({"auth_modes_by_provider": {prov: "api_key"}})
    return oauth_public_status(prov)


def get_oauth_client_secret(provider):
    """Read optional OAuth client_secret (e.g. Gemini Desktop client) from ``secrets.json``."""
    prov = str(provider or "").strip().lower()
    if prov not in OAUTH_PROVIDERS:
        return ""
    return str(secrets.get("ai.oauth_secret.%s" % prov, "") or "").strip()


def set_oauth_client_secret(provider, client_secret):
    """Store or clear optional OAuth client_secret strictly in ``/etc/kaskad/secrets.json`` (mode ``0600``)."""
    prov = str(provider or "").strip().lower()
    if prov not in OAUTH_PROVIDERS:
        raise ValueError("Provider does not support OAuth: %s" % prov)
    clean = str(client_secret or "").strip()
    with ai_lock():
        kname = "ai.oauth_secret.%s" % prov
        if clean:
            secrets.set(kname, clean)
        else:
            secrets.delete(kname)


def effective_auth_mode(provider=None, cfg=None):
    """Return ``'oauth'``, ``'api_key'``, or ``'none'`` for ``provider``."""
    cfg = cfg or load_config()
    prov = str(provider or cfg.get("provider") or "gemini").strip().lower()
    has_key = bool(get_api_key(prov))
    bundle = get_oauth_bundle(prov) if prov in OAUTH_PROVIDERS else None
    has_oauth = bool(bundle)
    pref = (cfg.get("auth_modes_by_provider") or {}).get(prov)
    if has_oauth and (pref == "oauth" or not has_key):
        return "oauth"
    if has_key:
        return "api_key"
    return "none"


def has_provider_credentials(provider=None, cfg=None):
    """Return True if ``provider`` has either an active OAuth session or a static API key."""
    cfg = cfg or load_config()
    prov = str(provider or cfg.get("provider") or "gemini").strip().lower()
    if prov == "ollama":
        return bool(cfg.get("base_url") or os.path.isfile(ai_config_path()))
    return effective_auth_mode(prov, cfg) in ("oauth", "api_key")


def oauth_public_status(provider, cfg=None):
    """Return non-secret OAuth status summary safe for ``/api/gw/ai/status``."""
    cfg = cfg or load_config()
    prov = str(provider or "").strip().lower()
    supported = prov in OAUTH_PROVIDERS
    bundle = get_oauth_bundle(prov) if supported else None
    amode = effective_auth_mode(prov, cfg)
    return {
        "supported": supported,
        "connected": bool(bundle),
        "auth_mode": amode,
        "expires_at": int(bundle.get("expires_at") or 0) if bundle else 0,
        "has_refresh": bool(bundle and bundle.get("refresh_token")),
        "account_hint": str(bundle.get("account_hint") or "") if bundle else "",
        "client_id": str((cfg.get("oauth_client_ids") or {}).get(prov) or "") if supported else "",
        "has_client_secret": bool(get_oauth_client_secret(prov)) if supported else False,
    }


def is_ai_configured(cfg=None):
    """Return True if the selected AI provider is ready to accept turns (API key or OAuth)."""
    cfg = cfg or load_config()
    prov = cfg.get("provider") or "gemini"
    return has_provider_credentials(prov, cfg)


def effective_base_url(provider=None, cfg=None):
    cfg = cfg or load_config()
    prov = str(provider or cfg.get("provider") or "gemini").strip().lower()
    if prov == "openai" and (cfg.get("auth_modes_by_provider") or {}).get(prov) == "oauth":
        return "https://chatgpt.com/backend-api/codex"
    custom = str(cfg.get("base_url") or "").strip()
    if custom and prov == cfg.get("provider"):
        return custom.rstrip("/")
    by_prov = (cfg.get("base_urls_by_provider") or {}).get(prov)
    if by_prov:
        return str(by_prov).strip().rstrip("/")
    return DEFAULT_BASE_URLS.get(prov, DEFAULT_BASE_URLS["openai"]).rstrip("/")


def add_tokens(count, step_summary=None):
    """Increment both UTC token counters atomically and optionally record ``last_step``."""
    try:
        delta = max(0, int(count or 0))
    except (TypeError, ValueError):
        delta = 0
    with ai_lock():
        cur = load_config()
        cur["tokens_today"] += delta
        cur["tokens_this_month"] += delta
        if step_summary is not None:
            cur["last_step"] = step_summary
        cur["updated_at"] = int(time.time())
        path = ai_config_path()
        ensure_private_parent(path)
        util.atomic_write(path, util.json_text(cur), 0o600)
        return cur


def _period_budget(used, limit):
    return {
        "used": used, "limit": limit,
        "remaining": max(0, limit - used) if limit else None,
        "percent": round(min(used, limit) * 100.0 / limit, 1) if limit else 0.0,
        "exhausted": bool(limit and used >= limit),
    }


def budget_status(cfg=None):
    cfg = cfg or load_config()
    daily = _period_budget(cfg["tokens_today"], cfg["daily_token_limit"])
    monthly = _period_budget(cfg["tokens_this_month"], cfg["monthly_token_limit"])
    monthly.update(month=cfg["tokens_month"], enabled=bool(monthly["limit"]))
    period = "day" if daily["exhausted"] else "month" if monthly["exhausted"] else None
    daily.update(day=cfg["tokens_day"], month=monthly, exhausted=bool(period), exhausted_period=period)
    return daily


def budget_error(status, lang=None):
    if status["exhausted_period"] == "month":
        month = status["month"]
        return tr("ai.err.monthly_limit_reached", lang, used=month["used"], limit=month["limit"])
    return tr("ai.err.daily_limit_reached", lang, used=status["used"], limit=status["limit"])


BILLING_LOCK_TIMEOUT = 15.0


class BillingBusyError(TimeoutError):
    """Raised when the AI billing slot lock stays contended past its timeout."""


@contextlib.contextmanager
def billing_slot(timeout=BILLING_LOCK_TIMEOUT):
    """Serialize provider calls across panel, Telegram and collector, without locking settings during HTTP."""
    fd = os.open(os.path.join(ai_run_dir(), "billing.lock"), os.O_RDWR | os.O_CREAT, 0o600)
    try:
        deadline = time.monotonic() + max(0.05, float(timeout))
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise BillingBusyError("AI billing slot busy")
                time.sleep(0.05)
        yield budget_status()
    finally:
        os.close(fd)


def get_confirm_secret():
    """Return or lazily generate the 256-bit HMAC secret for confirmation cards."""
    cur = secrets.get("ai.confirm.secret", "")
    if isinstance(cur, str) and len(cur) >= 32:
        return cur
    with ai_lock():
        sec = secrets.load()
        cur = sec.get("ai.confirm.secret")
        if not isinstance(cur, str) or len(cur) < 32:
            cur = binascii.hexlify(os.urandom(32)).decode("ascii")
            sec.set("ai.confirm.secret", cur)
            sec.save()
        return cur


def reset_ai_settings():
    """Clear all saved AI keys & OAuth tokens, reset ``ai.json`` to unconfigured defaults."""
    from . import operations
    with ai_lock():
        if os.path.isfile(operations.path()):
            with operations.edit() as doc:
                doc["grants"] = []
                for run in doc["runs"]:
                    run["stop"] = True
        sec = secrets.load()
        sec.delete_prefix("ai.key.")
        sec.delete_prefix("ai.oauth.")
        sec.delete_prefix("ai.oauth_secret.")
        sec.delete("ai.confirm.secret")
        sec.save()
        path = ai_config_path()
        if not load_config()["memory_enabled"]:
            # Never expose a retained database, even briefly between unlink and rewrite.
            ensure_private_parent(path)
            util.atomic_write(path, util.json_text({"memory_enabled": False}), 0o600)
        elif os.path.exists(path):
            os.unlink(path)
        for rpath in (ai_confirms_path(), _legacy_memory_prefs_path(), os.path.join(ai_run_dir(), "oauth_pending.json")):
            try:
                if os.path.exists(rpath):
                    os.unlink(rpath)
            except OSError:
                pass
    return load_config()


# ---------------------------------------------------------------------------
# MCP Streamable HTTP Bearer Tokens (T1 fallback / dedicated MCP token store)
# ---------------------------------------------------------------------------

def _hash_token(raw_token):
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def create_mcp_token(name="mcp-client", scopes=None):
    """Create a scoped Bearer token ``ksk_mcp_<hex>``, storing only its SHA-256 hash."""
    clean_name = re.sub(r"[^A-Za-z0-9._ -]+", "", str(name or "mcp-client")).strip()[:48] or "mcp-client"
    norm_scopes = sorted(mcp_ext.normalize_scopes(scopes if scopes is not None else ["mcp:read"]) or ())
    if not norm_scopes:
        raise ValueError("At least one valid MCP scope is required")
    raw_secret = "ksk_mcp_" + binascii.hexlify(os.urandom(24)).decode("ascii")
    tok_id = "mcp_" + binascii.hexlify(os.urandom(6)).decode("ascii")
    rec = {
        "id": tok_id,
        "name": clean_name,
        "hash": _hash_token(raw_secret),
        "masked": mask_secret(raw_secret),
        "scopes": norm_scopes,
        "created_at": int(time.time()),
        "last_used_at": 0,
    }
    with ai_lock():
        sec = secrets.load()
        items = list(sec.get("mcp.tokens") or [])
        items.append(rec)
        sec.set("mcp.tokens", items[-32:])
        sec.save()
    out = dict(rec)
    out.pop("hash", None)
    out["token"] = raw_secret
    return out


def list_mcp_tokens():
    """Return non-secret metadata for all configured MCP Bearer tokens."""
    sec = secrets.load()
    items = sec.get("mcp.tokens") or []
    out = []
    for rec in items:
        if not isinstance(rec, dict):
            continue
        item = {
            "id": str(rec.get("id") or ""),
            "name": str(rec.get("name") or "mcp-client"),
            "masked": str(rec.get("masked") or "ksk_mcp_\u2022\u2022\u2022\u2022"),
            "scopes": sorted(mcp_ext.normalize_scopes(rec.get("scopes") or ["mcp:read"])),
            "created_at": int(rec.get("created_at") or 0),
            "last_used_at": int(rec.get("last_used_at") or 0),
        }
        out.append(item)
    return out


def revoke_mcp_token(token_id):
    """Revoke an MCP Bearer token by ID."""
    tid = str(token_id or "").strip()
    if not tid:
        return False
    with ai_lock():
        sec = secrets.load()
        items = list(sec.get("mcp.tokens") or [])
        kept = [r for r in items if isinstance(r, dict) and r.get("id") != tid]
        if len(kept) == len(items):
            return False
        sec.set("mcp.tokens", kept)
        sec.save()
        return True


def verify_mcp_token(raw_token):
    """Constant-time verification of a ``ksk_mcp_...`` Bearer token."""
    if not isinstance(raw_token, str):
        return None
    tok = raw_token.strip()
    if len(tok) < 16 or len(tok) > 256:
        return None
    digest = _hash_token(tok)
    sec = secrets.load()
    items = sec.get("mcp.tokens") or []
    matched = None
    for rec in items:
        if not isinstance(rec, dict):
            continue
        stored = str(rec.get("hash") or "")
        if len(stored) == 64 and hmac.compare_digest(stored, digest):
            matched = rec
    if matched is None:
        return None
    raw_scopes = matched.get("scopes")
    scopes = sorted(mcp_ext.normalize_scopes(raw_scopes if raw_scopes is not None else ["mcp:read"]) or ())
    if not scopes:
        return {"ok": False, "insufficient_scope": True, "id": str(matched.get("id") or "")}
    return {
        "ok": True,
        "id": str(matched.get("id") or ""),
        "name": str(matched.get("name") or "mcp-client"),
        "scopes": scopes,
    }
