"""Pure-stdlib Multi-Model AI Provider Adapters & RU Foreign Exit Proxy Router.

Supported providers (zero external pip dependencies):
- ``openai``     : OpenAI Chat Completions + Tool Calling + Whisper STT
- ``gemini``     : Google Gemini ``generateContent`` + Tool Calling + Native Inline Audio (``.ogg``/``.webm``)
- ``groq``       : Groq OpenAI-compatible Tool Calling + ``whisper-large-v3-turbo`` STT
- ``openrouter`` : OpenRouter / Custom OpenAI-compatible ``base_url`` + API key + model
- ``ollama``     : Local / LAN / Remote Ollama (``/api/chat``, ``/api/tags``), direct by default

Cloud requests require a proxy by default. Explicit direct requests use pinned
DNS, proxied requests use kaskad.net.socks with remote name resolution.
"""

import base64
import http.client
import ipaddress
import json
import os
import re
import socket
import ssl
import time
from urllib.parse import quote, urlsplit

from .. import secrets, state
from ..bot import config as bot_config
from ..i18n import tr, use_lang
from ..net import socks
from . import store

CURATED_MODELS = {
    "openai": ["gpt-4o", "gpt-4o-mini", "gpt-4.1", "gpt-4.1-mini", "o4-mini"],
    "gemini": ["gemini-2.5-flash", "gemini-2.5-pro"],
    "groq": ["llama-3.3-70b-versatile", "llama-3.1-8b-instant", "qwen-qwq-32b", "mixtral-8x7b-32768"],
    "openrouter": [
        "anthropic/claude-3.5-sonnet",
        "openai/gpt-4o",
        "google/gemini-2.5-flash",
        "deepseek/deepseek-chat",
    ],
    "ollama": ["qwen2.5:14b", "llama3.1:8b", "mistral:7b", "gemma2:9b"],
}

OPENAI_CODEX_RESPONSES_URL = "https://chatgpt.com/backend-api/codex/responses"
OPENAI_CODEX_MODELS_URL = "https://chatgpt.com/backend-api/codex/models"
OPENAI_DICTATION_URL = "https://chatgpt.com/backend-api/transcribe"
OPENAI_CODEX_CLIENT_VERSION = "1.0.0"
OPENAI_CODEX_MODELS = [
    store.DEFAULT_OPENAI_CODEX_MODEL,
    "gpt-6.2-astra",
    "gpt-6.1-terra",
    "gpt-6-luna",
]

# K3 task suitability (internal scale, independent of price) & standard API pricing (USD per 1M input / output tokens)
_MODEL_PRICING_RULES = (
    # OpenAI GPT-6 / GPT-5 / Codex / o-series / GPT-4.1 / GPT-4o
    ("gpt-6.3-astra", 5, None, None),
    ("gpt-6.2-astra", 4, 2.50, 15.00),
    ("gpt-6.2-sol", 4, 1.50, 10.00),
    ("gpt-6.1-terra", 3, 1.50, 10.00),
    ("gpt-6.1-sol", 3, 1.50, 10.00),
    ("gpt-6-astra", 4, 2.50, 15.00),
    ("gpt-6-sol", 3, 1.25, 10.00),
    ("gpt-6-luna", 2, 0.30, 1.50),
    ("gpt-6", 3, 1.50, 10.00),
    ("gpt-5.6-sol", 3, 1.25, 10.00),
    ("gpt-5.6-terra", 3, 1.25, 10.00),
    ("gpt-5.6-luna", 2, 0.25, 1.25),
    ("gpt-5.4", 4, 2.50, 10.00),
    ("gpt-5-pro", 5, 15.00, 60.00),
    ("gpt-5-codex-mini", 2, 0.40, 1.60),
    ("gpt-5-mini", 2, 0.25, 2.00),
    ("gpt-5-nano", 1, 0.05, 0.40),
    ("gpt-5-codex", 4, 1.25, 10.00),
    ("gpt-5", 3, 1.25, 10.00),
    ("o3-pro", 5, 20.00, 80.00),
    ("o3-mini", 3, 1.10, 4.40),
    ("o3", 5, 2.00, 8.00),
    ("o4-mini", 3, 1.10, 4.40),
    ("o1-mini", 2, 1.10, 4.40),
    ("o1", 4, 15.00, 60.00),
    ("gpt-4.1-nano", 1, 0.10, 0.40),
    ("gpt-4.1-mini", 2, 0.40, 1.60),
    ("gpt-4.1", 3, 2.00, 8.00),
    ("gpt-4o-mini", 2, 0.15, 0.60),
    ("chatgpt-4o", 3, 2.50, 10.00),
    ("gpt-4o", 3, 2.50, 10.00),
    ("gpt-4-turbo", 3, 10.00, 30.00),
    ("gpt-3.5-turbo", 1, 0.50, 1.50),
    # Google Gemini
    ("gemini-3", 5, 1.25, 10.00),
    ("gemini-2.5-pro", 5, 1.25, 10.00),
    ("gemini-2.5-flash-lite", 2, 0.10, 0.40),
    ("gemini-2.5-flash", 3, 0.30, 2.50),
    ("gemini-2.0-flash-lite", 2, 0.075, 0.30),
    ("gemini-2.0-flash", 3, 0.10, 0.40),
    ("gemini-1.5-pro", 4, 1.25, 5.00),
    ("gemini-1.5-flash", 3, 0.075, 0.30),
    # Anthropic Claude (OpenRouter)
    ("claude-opus-4", 5, 15.00, 75.00),
    ("claude-3.7-sonnet", 4, 3.00, 15.00),
    ("claude-sonnet-4", 4, 3.00, 15.00),
    ("claude-3.5-sonnet", 3, 3.00, 15.00),
    ("claude-3-5-sonnet", 3, 3.00, 15.00),
    ("claude-3.5-haiku", 2, 0.80, 4.00),
    ("claude-3-5-haiku", 2, 0.80, 4.00),
    ("claude-haiku", 2, 0.80, 4.00),
    # DeepSeek / Qwen / Llama / Mistral (Groq & OpenRouter)
    ("deepseek-r1", 5, 0.55, 2.19),
    ("deepseek-reasoner", 5, 0.55, 2.19),
    ("deepseek-chat", 4, 0.27, 1.10),
    ("deepseek-v3", 4, 0.27, 1.10),
    ("qwq-32b", 4, 0.29, 0.39),
    ("qwen-qwq-32b", 4, 0.29, 0.39),
    ("qwen3-235b", 5, 0.60, 2.40),
    ("qwen3-32b", 4, 0.29, 0.59),
    ("qwen-2.5-72b", 4, 0.35, 0.40),
    ("llama-3.3-70b", 4, 0.59, 0.79),
    ("llama-3.1-70b", 4, 0.59, 0.79),
    ("llama-4-maverick", 4, 0.20, 0.60),
    ("llama-4-scout", 3, 0.11, 0.34),
    ("llama-3.1-8b", 3, 0.05, 0.08),
    ("mixtral-8x7b", 3, 0.24, 0.24),
    ("gemma2-9b", 3, 0.20, 0.20),
)


def describe_model(provider, model_id, auth_type="api_key", live_pricing=None):
    """Return an optional editorial K3 task tier and USD price per 1M input/output tokens for UI display."""
    prov = str(provider or "").strip().lower()
    mid = str(model_id or "").strip()
    low = mid.lower()
    if "/" in low:
        short = low.rsplit("/", 1)[-1]
    else:
        short = low

    if prov == "ollama":
        stars = 3
        if any(tag in short for tag in ("70b", "72b", "671b", "235b", "123b", "32b", "34b")):
            stars = 4 if ("32b" in short or "34b" in short) else 5
        elif any(tag in short for tag in ("14b", "16b", "22b", "27b")):
            stars = 4
        elif any(tag in short for tag in ("1b", "1.5b", "2b", "3b")):
            stars = 2
        return {"stars": stars, "in_usd": 0.0, "out_usd": 0.0, "local": True, "sub_included": False}

    stars = None
    base = re.sub(r"-(?:\d{4}-\d{2}-\d{2}|\d{8}|latest)$", "", short.split(":", 1)[0])
    in_usd = None
    out_usd = None
    for needle, r_stars, r_in, r_out in _MODEL_PRICING_RULES:
        if needle == base:
            stars = r_stars
            in_usd = r_in
            out_usd = r_out
            break

    if isinstance(live_pricing, dict):
        try:
            p_in = live_pricing.get("prompt")
            p_out = live_pricing.get("completion")
            if p_in is not None and p_out is not None:
                in_val = round(float(p_in) * 1000000.0, 3)
                out_val = round(float(p_out) * 1000000.0, 3)
                if in_val >= 0 and out_val >= 0:
                    in_usd = in_val
                    out_usd = out_val
        except (TypeError, ValueError):
            pass

    sub_inc = bool(prov == "openai" and auth_type == "oauth_bearer")
    return {
        "stars": stars,
        "in_usd": in_usd,
        "out_usd": out_usd,
        "local": False,
        "sub_included": sub_inc,
    }
_OPENAI_CODEX_MODEL_MAP = {
    "gpt-4o-mini": "gpt-6-luna",
    "gpt-4.1-mini": "gpt-6-luna",
    "o4-mini": "gpt-6-luna",
    "gpt-5-codex-mini": "gpt-6-luna",
    "gpt-4o": store.DEFAULT_OPENAI_CODEX_MODEL,
    "gpt-4.1": store.DEFAULT_OPENAI_CODEX_MODEL,
    "gpt-5.4": store.DEFAULT_OPENAI_CODEX_MODEL,
    "gpt-5": store.DEFAULT_OPENAI_CODEX_MODEL,
    "gpt-5-codex": store.DEFAULT_OPENAI_CODEX_MODEL,
}
_DEFAULT_OPENAI_CODEX_BASES = (
    "",
    "https://api.openai.com/v1",
    "https://chatgpt.com/backend-api/codex",
    "https://chatgpt.com/backend-api/codex/responses",
)

# Optional test hooks
_HTTP_REQUESTER = None
_DNS_RESOLVER = None


class ProviderError(RuntimeError):
    """Sanitized AI provider error safe to surface in UI/logs (never contains keys)."""

    def __init__(self, message, status=0, provider=""):
        clean = store.scrub_secrets(str(message or "AI provider request failed"))
        super(ProviderError, self).__init__(clean)
        self.message = clean
        self.status = int(status or 0)
        self.provider = str(provider or "")


def set_http_requester(fn):
    """Install or clear a custom HTTP requester for deterministic unit tests."""
    global _HTTP_REQUESTER
    _HTTP_REQUESTER = fn


def set_dns_resolver(fn):
    """Install or clear a custom DNS getaddrinfo resolver for SSRF / DNS-rebinding tests."""
    global _DNS_RESOLVER
    _DNS_RESOLVER = fn


def resolve_pinned_direct_target(hostname, port, allow_local=False, resolver=None):
    """Resolve ``hostname`` once and verify every returned IP against SSRF rules."""
    host_clean = str(hostname or "").rstrip(".").lower()
    try:
        lit = ipaddress.ip_address(host_clean)
        if store.is_forbidden_direct_ip(host_clean, allow_local=allow_local):
            raise ProviderError("SSRF blocked: target IP %s is forbidden" % host_clean, status=400)
        af = socket.AF_INET6 if lit.version == 6 else socket.AF_INET
        return af, str(lit), int(port)
    except ValueError:
        pass

    fn = resolver or _DNS_RESOLVER or socket.getaddrinfo
    try:
        infos = fn(host_clean, int(port), 0, socket.SOCK_STREAM)
    except OSError as exc:
        raise ProviderError("DNS resolution failed for %s: %s" % (host_clean, exc), status=502)
    if not infos:
        raise ProviderError("DNS resolution returned no addresses for %s" % host_clean, status=502)

    valid = []
    for info in infos:
        af = info[0]
        sockaddr = info[4]
        if not sockaddr or af not in (socket.AF_INET, socket.AF_INET6):
            continue
        ip_str = str(sockaddr[0])
        if store.is_forbidden_direct_ip(ip_str, allow_local=allow_local):
            raise ProviderError("SSRF blocked: resolved IP %s is forbidden" % ip_str, status=400)
        valid.append((af, ip_str, int(port)))
    if not valid:
        raise ProviderError("SSRF blocked: no permitted target address", status=400)
    return valid[0]


class _PinnedHTTPConnection(http.client.HTTPConnection):
    """HTTP connection pinned to a pre-validated IP (prevents DNS rebinding TOCTOU)."""

    def __init__(self, host, port, pinned_af, pinned_ip, timeout=45.0, deadline=None):
        super(_PinnedHTTPConnection, self).__init__(host, port=port, timeout=timeout)
        self._pinned_af = pinned_af
        self._pinned_ip = pinned_ip
        self._kaskad_deadline = float(deadline) if deadline is not None else None

    def connect(self):
        io_t = socks._timeout_val(self.timeout, 45.0)
        end = self._kaskad_deadline if self._kaskad_deadline is not None else (time.monotonic() + io_t)
        left = end - time.monotonic()
        if left <= 0:
            raise socket.timeout("timed out")
        raw = socket.socket(self._pinned_af, socket.SOCK_STREAM)
        raw.settimeout(max(0.01, min(io_t, left)))
        try:
            target = (self._pinned_ip, self.port, 0, 0) if self._pinned_af == socket.AF_INET6 else (self._pinned_ip, self.port)
            raw.connect(target)
            self.sock = socks._DeadlineSocket(raw, end, io_timeout=io_t)
        except BaseException:
            try:
                raw.close()
            except OSError:
                pass
            raise


class _PinnedHTTPSConnection(http.client.HTTPSConnection):
    """HTTPS connection pinned to a pre-validated IP with full TLS SNI & X.509 hostname verification."""

    def __init__(self, sni_host, port, pinned_af, pinned_ip, timeout=45.0, deadline=None):
        ctx = ssl.create_default_context()
        if hasattr(ssl, "TLSVersion"):
            ctx.minimum_version = ssl.TLSVersion.TLSv1_2
        super(_PinnedHTTPSConnection, self).__init__(sni_host, port=port, timeout=timeout, context=ctx)
        self._sni_host = sni_host
        self._pinned_af = pinned_af
        self._pinned_ip = pinned_ip
        self._kaskad_deadline = float(deadline) if deadline is not None else None

    def connect(self):
        io_t = socks._timeout_val(self.timeout, 45.0)
        end = self._kaskad_deadline if self._kaskad_deadline is not None else (time.monotonic() + io_t)
        left = end - time.monotonic()
        if left <= 0:
            raise socket.timeout("timed out")
        raw = socket.socket(self._pinned_af, socket.SOCK_STREAM)
        raw.settimeout(max(0.01, min(io_t, left)))
        try:
            target = (self._pinned_ip, self.port, 0, 0) if self._pinned_af == socket.AF_INET6 else (self._pinned_ip, self.port)
            raw.connect(target)
            left = end - time.monotonic()
            if left <= 0:
                raise socket.timeout("timed out")
            raw.settimeout(max(0.01, min(io_t, left)))
            ssl_sock = self._context.wrap_socket(raw, server_hostname=self._sni_host)
            self.sock = socks._DeadlineSocket(ssl_sock, end, io_timeout=io_t)
        except BaseException:
            try:
                raw.close()
            except OSError:
                pass
            raise


def _pinned_direct_request(url, method="GET", body=None, headers=None, timeout=45.0, allow_local=False):
    parts = urlsplit(url)
    scheme = (parts.scheme or "https").lower()
    host = (parts.hostname or "").rstrip(".")
    port = parts.port or (443 if scheme == "https" else 80)
    af, pinned_ip, pinned_port = resolve_pinned_direct_target(host, port, allow_local=allow_local)
    path_q = parts.path or "/"
    if parts.query:
        path_q = "%s?%s" % (path_q, parts.query)
    deadline = time.monotonic() + max(0.1, socks._timeout_val(timeout, 45.0))
    conn = (
        _PinnedHTTPSConnection(host, pinned_port, af, pinned_ip, timeout=timeout, deadline=deadline)
        if scheme == "https"
        else _PinnedHTTPConnection(host, pinned_port, af, pinned_ip, timeout=timeout, deadline=deadline)
    )
    try:
        try:
            req_hdrs = dict(headers or {})
            req_hdrs.setdefault("Connection", "close")
            conn.request(method, path_q, body=body, headers=req_hdrs)
            res = conn.getresponse()
            data = socks.read_bounded(
                res,
                socks.MAX_BODY,
                deadline,
                too_big_err=lambda: OSError("Response body exceeds 16 MiB limit"),
            )
        except http.client.HTTPException as exc:
            raise OSError("HTTP protocol error: %s" % type(exc).__name__)
        return socks.Response(res.status, res.reason, list(res.getheaders()), data)
    finally:
        try:
            conn.close()
        except OSError:
            pass


def _port_open(host, port, timeout=0.25):
    s = None
    try:
        s = socket.create_connection((host, int(port)), timeout=timeout)
        return True
    except OSError:
        return False
    finally:
        if s is not None:
            try:
                s.close()
            except OSError:
                pass


def _iter_state_exits(st):
    if not isinstance(st, dict):
        return []
    gw = st.get("gateway") if isinstance(st.get("gateway"), dict) else {}
    gw_ex = gw.get("exits")
    out = []
    if isinstance(gw_ex, dict):
        for eid, rec in gw_ex.items():
            if isinstance(rec, dict):
                out.append((str(eid), rec))
    raw_ex = st.get("exits")
    if isinstance(raw_ex, list):
        for rec in raw_ex:
            if isinstance(rec, dict):
                out.append((str(rec.get("id") or rec.get("name") or ""), rec))
    elif isinstance(raw_ex, dict):
        for eid, rec in raw_ex.items():
            if isinstance(rec, dict):
                out.append((str(eid), rec))
    return out


def _pool_proxy_allowed(px, verify=False):
    # pool-socks follows gw-all. Its runtime override can be "direct" even though
    # the static balancer has fallbackTag=block. A listener alone proves nothing.
    if px.port != 12699 or px.host.rstrip(".").lower() not in ("127.0.0.1", "localhost", "::1", "::ffff:127.0.0.1"):
        return True
    try:
        from ..gw import exits, pins, policy
        target = pins.read().get("gw_all")
        main = policy.group(policy.load(state.load()), policy.MAIN)
        # Do not race a switch to direct between reading the decision and CONNECT.
        if not main or main.get("fail") != "block" or not isinstance(target, str) or not target.startswith(exits.ABROAD_PREFIX):
            return False
        if not verify:
            return True
        # The collector can write pins before Xray accepts its new override.
        # Check each send (including OAuth retries), never execute an API command on GET /status.
        from .. import sysrun
        from ..gw import xray
        return xray.balancer_info(sysrun.default_runner()) == target
    except Exception:  # noqa: BLE001 — unreadable routing state cannot authorize pool-socks
        return False


def _route_info(via, px=None, error=""):
    # BOT_PROXY and the shared listeners can change their upstream per connection.
    # Neither an open port nor the first enabled exit identifies that upstream.
    return {"proxy": px, "proxy_url": repr(px) if px else "", "via": via,
            "exit_id": "", "exit_label": "", "error": error}


def resolve_proxy_info(provider=None, cfg=None):
    """Describe the selected route, including an unavailable required proxy, for status."""
    cfg = cfg or store.load_config()
    prov = str(provider or cfg.get("provider") or "gemini").strip().lower()
    use_proxy = cfg.get("ollama_use_proxy", False) if prov == "ollama" else cfg.get("cloud_use_proxy", True)
    if use_proxy is False:
        return _route_info("direct")

    # An explicit AI proxy is authoritative. Never send its traffic through
    # another listener on a malformed setting or a connection failure.
    for raw in (cfg.get("proxy_url"), os.environ.get("KASKAD_AI_PROXY")):
        if not str(raw or "").strip():
            continue
        try:
            px = socks.parse_proxy(raw)
        except ValueError:
            return _route_info("unavailable", error="ai.err.proxy_invalid")
        if px is None or not _pool_proxy_allowed(px):
            return _route_info("unavailable", error="ai.err.proxy_unavailable")
        return _route_info("custom", px)

    try:
        bot_px = socks.parse_proxy(getattr(bot_config.load(), "proxy", ""))
    except Exception:  # noqa: BLE001 — no usable bot configuration
        bot_px = None
    candidates = [bot_px] if bot_px else []
    for port in (10808, 10809, 12699):
        px = socks.Proxy("socks5h", "127.0.0.1", port)
        if px not in candidates:
            candidates.append(px)
    for px in candidates:
        if _port_open(px.host, px.port) and _pool_proxy_allowed(px):
            return _route_info("proxy", px)
    return _route_info("unavailable", error="ai.err.proxy_unavailable")


def _request_route(provider, cfg):
    """Only an explicitly direct route may pass proxy=None to the HTTP client."""
    route = resolve_proxy_info(provider, cfg)
    if route["proxy"] is None and route["via"] != "direct":
        raise ProviderError(tr(route.get("error") or "ai.err.proxy_unavailable"), status=503, provider=provider)
    return route


def _http_call(url, method="GET", body=None, headers=None, proxy=None, timeout=45.0, provider="", is_stt=False):
    prov_norm = str(provider or "gemini").strip().lower()
    try:
        store.validate_endpoint_url(url, provider=prov_norm, is_stt=is_stt)
    except ValueError as exc:
        raise ProviderError(str(exc), status=400, provider=prov_norm)

    allow_local = (prov_norm == "ollama") or (bool(is_stt) and prov_norm in ("custom", "ollama"))
    hdrs = dict(headers or {})
    hdrs.setdefault("User-Agent", "Kaskad-AI/3.4")

    if proxy is not None and not _pool_proxy_allowed(proxy, verify=True):
        raise ProviderError(tr("ai.err.proxy_unavailable"), status=503, provider=prov_norm)

    if proxy is None and _DNS_RESOLVER is not None:
        parts = urlsplit(url)
        host = (parts.hostname or "").rstrip(".")
        port = parts.port or (443 if (parts.scheme or "").lower() == "https" else 80)
        resolve_pinned_direct_target(host, port, allow_local=allow_local, resolver=_DNS_RESOLVER)

    try:
        if _HTTP_REQUESTER is not None:
            resp = _HTTP_REQUESTER(url, method=method, body=body, headers=hdrs, proxy=proxy, timeout=timeout)
        elif proxy is None:
            resp = _pinned_direct_request(url, method=method, body=body, headers=hdrs, timeout=timeout, allow_local=allow_local)
        else:
            resp = socks.request(url, method=method, body=body, headers=hdrs, proxy=proxy, timeout=timeout)
    except ProviderError:
        raise
    except OSError as exc:
        if proxy is not None:
            raise ProviderError(tr("ai.err.proxy_failed"), status=503, provider=provider)
        raise ProviderError("Network error contacting %s: %s" % (provider or "provider", exc), status=0, provider=provider)
    return resp


def _json_call(url, method="GET", payload=None, headers=None, proxy=None, timeout=45.0, provider=""):
    hdrs = dict(headers or {})
    body = None
    if payload is not None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        hdrs["Content-Type"] = "application/json"
    resp = _http_call(url, method=method, body=body, headers=hdrs, proxy=proxy, timeout=timeout, provider=provider)
    raw_text = resp.body.decode("utf-8", errors="replace") if isinstance(resp.body, (bytes, bytearray)) else str(resp.body or "")
    try:
        data = json.loads(raw_text) if raw_text.strip() else {}
    except ValueError:
        data = None
    if resp.status >= 400:
        err_msg = ""
        if isinstance(data, dict):
            err_obj = data.get("error")
            if isinstance(err_obj, dict):
                err_msg = str(err_obj.get("message") or err_obj.get("status") or "")
            elif isinstance(err_obj, str):
                err_msg = err_obj
        if not err_msg:
            err_msg = raw_text[:240] or resp.reason or ("HTTP %d" % resp.status)
        raise ProviderError("%s HTTP %d: %s" % (provider or "AI", resp.status, err_msg), status=resp.status, provider=provider)
    if data is None:
        raise ProviderError("%s returned invalid JSON" % (provider or "AI"), status=resp.status, provider=provider)
    return data


def _estimate_tokens(messages, reply_text=""):
    chars = len(str(reply_text or ""))
    for m in messages or []:
        if isinstance(m, dict):
            chars += len(str(m.get("content") or ""))
            if m.get("tool_calls"):
                chars += len(json.dumps(m.get("tool_calls"), ensure_ascii=False))
    return max(1, int(chars // 4))


def _parse_tool_args(raw_args):
    if isinstance(raw_args, dict):
        return raw_args
    if isinstance(raw_args, str):
        s = raw_args.strip()
        if not s:
            return {}
        try:
            parsed = json.loads(s)
            return parsed if isinstance(parsed, dict) else {}
        except ValueError:
            return {}
    return {}


def _openai_tools(mcp_tools):
    out = []
    for t in mcp_tools or []:
        if not isinstance(t, dict) or not t.get("name"):
            continue
        schema = t.get("inputSchema")
        if not isinstance(schema, dict):
            schema = {"type": "object", "properties": {}}
        out.append({
            "type": "function",
            "function": {
                "name": str(t["name"]),
                "description": str(t.get("description") or "")[:900],
                "parameters": schema,
            },
        })
    return out


def _clean_gemini_schema(schema):
    """Strip JSON Schema keys rejected by Gemini ``functionDeclarations``."""
    if not isinstance(schema, dict):
        return {"type": "OBJECT", "properties": {}}
    allowed_types = {
        "object": "OBJECT",
        "string": "STRING",
        "integer": "INTEGER",
        "number": "NUMBER",
        "boolean": "BOOLEAN",
        "array": "ARRAY",
    }
    raw_t = str(schema.get("type") or "object").lower()
    out = {"type": allowed_types.get(raw_t, "STRING")}
    if "description" in schema and schema["description"]:
        out["description"] = str(schema["description"])[:600]
    if "enum" in schema and isinstance(schema["enum"], list) and out["type"] == "STRING":
        out["enum"] = [str(x) for x in schema["enum"]]
    if out["type"] == "OBJECT":
        props = {}
        raw_props = schema.get("properties")
        if isinstance(raw_props, dict):
            for k, v in raw_props.items():
                props[str(k)] = _clean_gemini_schema(v)
        out["properties"] = props
        req = schema.get("required")
        if isinstance(req, list):
            valid_req = [str(x) for x in req if str(x) in props]
            if valid_req:
                out["required"] = valid_req
    elif out["type"] == "ARRAY":
        out["items"] = _clean_gemini_schema(schema.get("items") or {"type": "string"})
    return out


# ---------------------------------------------------------------------------
# Provider Chat Adapters
# ---------------------------------------------------------------------------

def _use_openai_codex_oauth(prov, auth, base_url):
    """Return True when OpenAI ChatGPT subscription OAuth should use Codex Responses SSE API."""
    if prov != "openai" or not isinstance(auth, dict) or auth.get("auth_type") != "oauth_bearer":
        return False
    return True


def _request_base(prov, auth, base_url, cfg):
    """Never select a compatible API host for a subscription, including imported JWTs."""
    explicit = str(base_url or "").strip().rstrip("/")
    if _use_openai_codex_oauth(prov, auth, explicit):
        if explicit not in _DEFAULT_OPENAI_CODEX_BASES:
            raise ProviderError(tr("ai.err.oauth_origin"), status=400, provider=prov)
        return "https://chatgpt.com/backend-api/codex"
    if prov == "openai" and (cfg.get("auth_modes_by_provider") or {}).get(prov) == "oauth":
        # An explicitly supplied API key is independent of a saved subscription.
        return explicit or (cfg.get("base_urls_by_provider") or {}).get(prov) or store.DEFAULT_BASE_URLS[prov]
    return explicit or store.effective_base_url(prov, cfg)


def _default_model_for_provider(prov, auth, cfg, base_url=""):
    if prov == cfg.get("provider") and str(cfg.get("model") or "").strip():
        cand = str(cfg["model"]).strip()
    else:
        cand = str((cfg.get("models_by_provider") or {}).get(prov) or "").strip()
    if not cand:
        cand = OPENAI_CODEX_MODELS[0] if _use_openai_codex_oauth(prov, auth, base_url) else store.DEFAULT_MODELS[prov]
    return cand


def _codex_schema(schema):
    """Keep the MCP validator intact. Codex rejects lookaround even on optional fields."""
    if isinstance(schema, list):
        return [_codex_schema(item) for item in schema]
    if not isinstance(schema, dict):
        return schema
    return {
        k: _codex_schema(v) for k, v in schema.items()
        if not (k == "pattern" and isinstance(v, str) and re.search(r"\(\?<?[!=]", v))
    }


def _codex_responses_tools(tools):
    """Convert MCP or OpenAI-wrapped tool schemas into flat Responses API function tools."""
    out = []
    for t in tools or []:
        if not isinstance(t, dict):
            continue
        if isinstance(t.get("function"), dict):
            fn = t["function"]
            name = str(fn.get("name") or "").strip()
            desc = str(fn.get("description") or "")[:900]
            params = fn.get("parameters")
        else:
            name = str(t.get("name") or "").strip()
            desc = str(t.get("description") or "")[:900]
            params = t.get("parameters") if isinstance(t.get("parameters"), dict) else t.get("inputSchema")
        if not name:
            continue
        if not isinstance(params, dict):
            params = {"type": "object", "properties": {}}
        else:
            params = dict(params)
            params.setdefault("type", "object")
            params.setdefault("properties", {})
        out.append({
            "type": "function",
            "name": name,
            "description": desc,
            "parameters": _codex_schema(params),
        })
    return out


def _extract_response_item_text(item):
    if not isinstance(item, dict) or item.get("type") != "message":
        return ""
    parts = []
    for part in item.get("content") or []:
        if not isinstance(part, dict):
            continue
        ptype = part.get("type")
        if ptype in ("output_text", "text", None) and part.get("text"):
            parts.append(str(part["text"]))
    return "".join(parts)


def _parse_openai_codex_responses(raw_text, messages):
    """Parse SSE ``text/event-stream`` or plain JSON from ``chatgpt.com/backend-api/codex/responses``."""
    stripped = str(raw_text or "").strip()
    events = []
    if stripped.startswith("{"):
        try:
            single = json.loads(stripped)
            if isinstance(single, dict):
                if single.get("error") and not single.get("output") and not single.get("response"):
                    err_obj = single.get("error")
                    msg = err_obj.get("message") if isinstance(err_obj, dict) else str(err_obj)
                    raise ProviderError("openai Codex error: %s" % msg, status=502, provider="openai")
                if "type" in single:
                    events.append(single)
                else:
                    events.append({"type": "response.completed", "response": single})
        except ValueError:
            pass

    if not events:
        data_buf = []
        for raw_line in str(raw_text or "").splitlines():
            line = raw_line.rstrip("\r")
            if not line.strip():
                if data_buf:
                    joined_data = "\n".join(data_buf).strip()
                    data_buf = []
                    if joined_data and joined_data != "[DONE]":
                        try:
                            ev = json.loads(joined_data)
                            if isinstance(ev, dict):
                                events.append(ev)
                        except ValueError:
                            pass
                continue
            if line.startswith("data:"):
                val = line[5:].strip()
                if val == "[DONE]":
                    if data_buf:
                        joined_data = "\n".join(data_buf).strip()
                        data_buf = []
                        if joined_data and joined_data != "[DONE]":
                            try:
                                ev = json.loads(joined_data)
                                if isinstance(ev, dict):
                                    events.append(ev)
                            except ValueError:
                                pass
                    continue
                try:
                    ev = json.loads(val)
                    if isinstance(ev, dict):
                        events.append(ev)
                        continue
                except ValueError:
                    pass
                data_buf.append(val)
        if data_buf:
            joined_data = "\n".join(data_buf).strip()
            if joined_data and joined_data != "[DONE]":
                try:
                    ev = json.loads(joined_data)
                    if isinstance(ev, dict):
                        events.append(ev)
                except ValueError:
                    pass

    delta_texts = []
    done_item_texts = []
    text_done_parts = []
    completed_texts = []
    fc_order = []
    fc_map = {}
    arg_deltas = {}
    prompt_tok = 0
    comp_tok = 0
    total_tok = 0

    def _record_fc(item, fallback_idx):
        if not isinstance(item, dict) or item.get("type") != "function_call":
            return
        name = str(item.get("name") or "").strip()
        if not name:
            return
        call_id = str(item.get("call_id") or item.get("id") or ("call_%d" % fallback_idx))
        item_id = str(item.get("id") or call_id)
        raw_args = item.get("arguments")
        if (raw_args is None or raw_args == "") and item_id in arg_deltas:
            raw_args = arg_deltas[item_id]
        if call_id not in fc_map:
            fc_order.append(call_id)
        fc_map[call_id] = {
            "id": call_id,
            "name": name,
            "arguments": _parse_tool_args(raw_args),
        }

    for ev in events:
        etype = str(ev.get("type") or "")
        if etype in ("error", "response.failed"):
            resp_sub = ev.get("response") if isinstance(ev.get("response"), dict) else {}
            err_obj = ev.get("error") or resp_sub.get("error") or {}
            msg = (
                err_obj.get("message")
                if isinstance(err_obj, dict)
                else str(err_obj or ev.get("message") or "OpenAI Responses stream failed")
            )
            raise ProviderError("openai Codex error: %s" % msg, status=502, provider="openai")
        if etype == "response.output_text.delta":
            delta = ev.get("delta")
            if delta:
                delta_texts.append(str(delta))
        elif etype == "response.output_text.done":
            if ev.get("text"):
                text_done_parts.append(str(ev["text"]))
        elif etype == "response.function_call_arguments.delta":
            iid = str(ev.get("item_id") or "")
            if iid and ev.get("delta"):
                arg_deltas[iid] = arg_deltas.get(iid, "") + str(ev["delta"])
        elif etype == "response.function_call_arguments.done":
            iid = str(ev.get("item_id") or "")
            if iid and ev.get("arguments") is not None:
                arg_deltas[iid] = str(ev["arguments"])
        elif etype in ("response.output_item.added", "response.output_item.done"):
            item = ev.get("item")
            if isinstance(item, dict):
                if etype == "response.output_item.done":
                    t_item = _extract_response_item_text(item)
                    if t_item:
                        done_item_texts.append(t_item)
                _record_fc(item, len(fc_order) + 1)
        elif etype in ("response.completed", "response.done", "response.incomplete"):
            resp_obj = ev.get("response") if isinstance(ev.get("response"), dict) else ev
            if resp_obj.get("status") == "failed":
                err_obj = resp_obj.get("error") or {}
                msg = err_obj.get("message") if isinstance(err_obj, dict) else str(err_obj or "Response failed")
                raise ProviderError("openai Codex error: %s" % msg, status=502, provider="openai")
            for idx, item in enumerate(resp_obj.get("output") or []):
                if isinstance(item, dict):
                    t_item = _extract_response_item_text(item)
                    if t_item:
                        completed_texts.append(t_item)
                    _record_fc(item, idx + 1)
            u_obj = resp_obj.get("usage") if isinstance(resp_obj.get("usage"), dict) else {}
            if u_obj:
                prompt_tok = int(u_obj.get("input_tokens") or u_obj.get("prompt_tokens") or prompt_tok)
                comp_tok = int(u_obj.get("output_tokens") or u_obj.get("completion_tokens") or comp_tok)
                total_tok = int(u_obj.get("total_tokens") or (prompt_tok + comp_tok) or total_tok)

    text = "".join(delta_texts).strip()
    if not text and done_item_texts:
        text = "\n".join(done_item_texts).strip()
    if not text and text_done_parts:
        text = "\n".join(text_done_parts).strip()
    if not text and completed_texts:
        text = "\n".join(completed_texts).strip()

    if total_tok <= 0:
        total_tok = _estimate_tokens(messages, text)
    return {
        "text": text,
        "tool_calls": [fc_map[k] for k in fc_order],
        "tokens": total_tok,
        "usage": {
            "prompt_tokens": prompt_tok,
            "completion_tokens": comp_tok,
            "total_tokens": total_tok,
        },
    }


_CODEX_MODEL_SLUG_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}$")
_MAX_CODEX_MODELS = 200


def _codex_oauth_headers(access_token, account_id="", accept="application/json"):
    headers = {
        "Authorization": "Bearer %s" % access_token,
        "Accept": accept,
        "originator": "codex_cli_rs",
        "User-Agent": "codex_cli_rs/%s" % OPENAI_CODEX_CLIENT_VERSION,
        "OpenAI-Beta": "responses=experimental",
    }
    clean_acct = str(account_id or "").strip()
    if clean_acct:
        headers["ChatGPT-Account-Id"] = clean_acct
    return headers


def _fetch_openai_codex_models(access_token, account_id="", proxy=None, timeout=12.0):
    """Query ``chatgpt.com/backend-api/codex/models`` for models available on this ChatGPT account.

    Returns ``(models_list, is_live)``. Raises ``ProviderError(status=401)`` so callers can trigger
    automatic OAuth refresh; falls back to ``OPENAI_CODEX_MODELS`` on non-401 transient/schema errors.
    """
    if not access_token:
        raise ProviderError("OAuth token is required to fetch OpenAI Codex models", status=401, provider="openai")
    url = "%s?client_version=%s" % (OPENAI_CODEX_MODELS_URL, quote(OPENAI_CODEX_CLIENT_VERSION, safe=".-_"))
    headers = _codex_oauth_headers(access_token, account_id=account_id, accept="application/json")
    try:
        resp = _http_call(url, method="GET", headers=headers, proxy=proxy, timeout=timeout, provider="openai")
    except ProviderError as exc:
        if exc.status == 401 or (proxy is not None and exc.status == 503):
            raise
        return list(OPENAI_CODEX_MODELS), False
    if resp.status == 401:
        raise ProviderError("openai HTTP 401: OAuth token unauthorized", status=401, provider="openai")
    if resp.status >= 400:
        return list(OPENAI_CODEX_MODELS), False
    raw_text = resp.body.decode("utf-8", errors="replace") if isinstance(resp.body, (bytes, bytearray)) else str(resp.body or "")
    try:
        doc = json.loads(raw_text) if raw_text.strip() else {}
    except ValueError:
        return list(OPENAI_CODEX_MODELS), False
    items = doc.get("models") if isinstance(doc, dict) else (doc if isinstance(doc, list) else [])
    if not isinstance(items, list):
        return list(OPENAI_CODEX_MODELS), False
    visible = []
    fallback = []
    for idx, it in enumerate(items):
        if not isinstance(it, dict):
            continue
        raw_slug = it.get("slug") if isinstance(it.get("slug"), str) else it.get("id")
        if not isinstance(raw_slug, str):
            continue
        slug = raw_slug.strip()
        if not slug or slug == "codex-auto-review" or not _CODEX_MODEL_SLUG_RE.match(slug):
            continue
        if it.get("supported_in_api") is False:
            continue
        raw_prio = it.get("priority")
        try:
            prio = int(raw_prio) if raw_prio is not None and not isinstance(raw_prio, bool) else 999
        except (TypeError, ValueError):
            prio = 999
        vis = str(it.get("visibility") or "").strip().lower()
        if vis == "list":
            visible.append((prio, idx, slug))
        elif vis != "hide":
            fallback.append((prio, idx, slug))
    chosen_rows = visible or fallback
    chosen_rows.sort(key=lambda r: (r[0], r[1]))
    out = []
    seen = set()
    for _prio, _idx, slug in chosen_rows:
        if slug not in seen:
            seen.add(slug)
            out.append(slug)
            if len(out) >= _MAX_CODEX_MODELS:
                break
    if not out:
        return list(OPENAI_CODEX_MODELS), False
    return out, True


def _is_codex_unsupported_model_error(exc):
    if not isinstance(exc, ProviderError) or exc.status != 400:
        return False
    low = str(exc.message or "").lower()
    return "model" in low and any(
        tok in low for tok in ("not supported", "unsupported", "does not exist", "not found", "not available", "invalid")
    )


def _maybe_heal_openai_codex_model(cfg, requested_model, used_model, api_key):
    """Persist auto-healed Codex model to ``ai.json`` safely under ``ai_lock()`` without clobbering concurrent changes."""
    if api_key is not None or not isinstance(cfg, dict) or not used_model:
        return
    if not isinstance(used_model, str) or not _CODEX_MODEL_SLUG_RE.match(used_model):
        return
    if cfg.get("provider") != "openai":
        return
    saved_before = str(cfg.get("model") or "").strip()
    req = str(requested_model or "").strip()
    if used_model == saved_before or (req and req != saved_before):
        return
    try:
        with store.ai_lock():
            if not os.path.isfile(store.ai_config_path()):
                return
            cur = store.load_config()
            if cur.get("provider") != "openai":
                return
            if str(cur.get("model") or "").strip() != saved_before:
                return
            store.save_config({"provider": "openai", "model": used_model})
    except Exception:  # noqa: BLE001
        pass


def _chat_openai_codex_oauth(access_token, account_id, model, messages, tools, proxy, timeout):
    """Execute one LLM turn against ``chatgpt.com/backend-api/codex/responses`` using ChatGPT OAuth."""
    if not access_token:
        raise ProviderError("OAuth token is not configured for openai", status=401, provider="openai")
    mapped_model = str(model or "").strip() or OPENAI_CODEX_MODELS[0]

    sys_parts = []
    input_items = []
    for m in messages or []:
        if not isinstance(m, dict):
            continue
        role = str(m.get("role") or "user").strip().lower()
        if role == "system":
            c_sys = str(m.get("content") or "").strip()
            if c_sys:
                sys_parts.append(c_sys)
            continue
        if role == "assistant":
            c_ast = str(m.get("content") or "").strip()
            if c_ast:
                input_items.append({
                    "type": "message",
                    "role": "assistant",
                    "content": [{"type": "output_text", "text": c_ast}],
                })
            for idx, tc in enumerate(m.get("tool_calls") or []):
                if not isinstance(tc, dict):
                    continue
                fn_sub = tc.get("function") if isinstance(tc.get("function"), dict) else {}
                tc_name = str(tc.get("name") or fn_sub.get("name") or "").strip()
                if not tc_name:
                    continue
                call_id = str(tc.get("id") or tc.get("call_id") or ("call_%d" % (idx + 1)))
                raw_args = tc.get("arguments") if "arguments" in tc else fn_sub.get("arguments")
                if isinstance(raw_args, str):
                    args_str = raw_args.strip() or "{}"
                else:
                    args_str = json.dumps(raw_args if isinstance(raw_args, dict) else {}, ensure_ascii=False)
                input_items.append({
                    "type": "function_call",
                    "call_id": call_id,
                    "name": tc_name,
                    "arguments": args_str,
                })
        elif role == "tool":
            call_id = str(m.get("tool_call_id") or m.get("call_id") or "call_1")
            raw_out = m.get("content")
            if isinstance(raw_out, (dict, list)):
                out_str = json.dumps(raw_out, ensure_ascii=False)
            elif raw_out is None:
                out_str = "{}"
            else:
                out_str = str(raw_out)
            input_items.append({
                "type": "function_call_output",
                "call_id": call_id,
                "output": out_str,
            })
        else:
            input_items.append({
                "type": "message",
                "role": "user",
                "content": [{"type": "input_text", "text": str(m.get("content") or "")}],
            })

    if not input_items:
        input_items.append({
            "type": "message",
            "role": "user",
            "content": [{"type": "input_text", "text": "Hello"}],
        })
    instructions = "\n\n".join(sys_parts).strip() or "You are Kaskad AI Operator."
    resp_tools = _codex_responses_tools(tools)
    payload = {
        "model": mapped_model,
        "instructions": instructions,
        "input": input_items,
        "store": False,
        "stream": True,
    }
    if resp_tools:
        payload["tools"] = resp_tools
        payload["tool_choice"] = "auto"
    headers = _codex_oauth_headers(access_token, account_id=account_id, accept="text/event-stream")
    headers["Content-Type"] = "application/json"
    headers["Connection"] = "close"

    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    resp = _http_call(
        OPENAI_CODEX_RESPONSES_URL,
        method="POST",
        body=body,
        headers=headers,
        proxy=proxy,
        timeout=timeout,
        provider="openai",
    )
    raw_text = resp.body.decode("utf-8", errors="replace") if isinstance(resp.body, (bytes, bytearray)) else str(resp.body or "")
    if resp.status >= 400:
        err_msg = ""
        try:
            err_doc = json.loads(raw_text) if raw_text.strip().startswith("{") else None
        except ValueError:
            err_doc = None
        if isinstance(err_doc, dict):
            err_obj = err_doc.get("error")
            if isinstance(err_obj, dict):
                err_msg = str(err_obj.get("message") or err_obj.get("code") or "")
            elif isinstance(err_obj, str):
                err_msg = err_obj
            if not err_msg and err_doc.get("detail"):
                det = err_doc["detail"]
                err_msg = str(det.get("message") if isinstance(det, dict) else det)
        if not err_msg:
            err_msg = raw_text[:240] or resp.reason or ("HTTP %d" % resp.status)
        raise ProviderError("openai HTTP %d: %s" % (resp.status, err_msg), status=resp.status, provider="openai")

    return _parse_openai_codex_responses(raw_text, messages)


def _chat_openai_compat(prov, base_url, api_key, model, messages, tools, proxy, timeout):
    if not api_key:
        raise ProviderError("API key is not configured for %s" % prov, status=401, provider=prov)
    url = base_url.rstrip("/") + "/chat/completions"
    headers = {"Authorization": "Bearer %s" % api_key}
    if prov == "openrouter":
        headers["HTTP-Referer"] = "https://kaskad.local"
        headers["X-Title"] = "Kaskad AI Operator"

    wire_msgs = []
    for m in messages or []:
        role = m.get("role")
        if role == "assistant" and m.get("tool_calls"):
            tcs = []
            for idx, tc in enumerate(m["tool_calls"]):
                tcs.append({
                    "id": str(tc.get("id") or ("call_%d" % (idx + 1))),
                    "type": "function",
                    "function": {
                        "name": str(tc.get("name") or ""),
                        "arguments": json.dumps(tc.get("arguments") or {}, ensure_ascii=False),
                    },
                })
            wire_msgs.append({
                "role": "assistant",
                "content": m.get("content") or None,
                "tool_calls": tcs,
            })
        elif role == "tool":
            wire_msgs.append({
                "role": "tool",
                "tool_call_id": str(m.get("tool_call_id") or "call_1"),
                "content": str(m.get("content") or "{}"),
            })
        else:
            wire_msgs.append({
                "role": str(role or "user"),
                "content": str(m.get("content") or ""),
            })

    payload = {
        "model": model,
        "messages": wire_msgs,
        "temperature": 0.2,
    }
    oa_tools = _openai_tools(tools)
    if oa_tools:
        payload["tools"] = oa_tools
        payload["tool_choice"] = "auto"

    data = _json_call(url, method="POST", payload=payload, headers=headers, proxy=proxy, timeout=timeout, provider=prov)
    choices = data.get("choices") or []
    msg = (choices[0].get("message") if choices and isinstance(choices[0], dict) else None) or {}
    text = str(msg.get("content") or "").strip()
    tool_calls = []
    for idx, raw_tc in enumerate(msg.get("tool_calls") or []):
        if not isinstance(raw_tc, dict):
            continue
        fn = raw_tc.get("function") or {}
        name = str(fn.get("name") or "").strip()
        if not name:
            continue
        tool_calls.append({
            "id": str(raw_tc.get("id") or ("call_%d" % (idx + 1))),
            "name": name,
            "arguments": _parse_tool_args(fn.get("arguments")),
        })

    usage_raw = data.get("usage") if isinstance(data.get("usage"), dict) else {}
    total = int(usage_raw.get("total_tokens") or 0)
    prompt_tok = int(usage_raw.get("prompt_tokens") or usage_raw.get("input_tokens") or 0)
    comp_tok = int(usage_raw.get("completion_tokens") or usage_raw.get("output_tokens") or 0)
    if total <= 0:
        total = (prompt_tok + comp_tok) or _estimate_tokens(messages, text)
    return {
        "text": text,
        "tool_calls": tool_calls,
        "usage": {"prompt_tokens": prompt_tok, "completion_tokens": comp_tok, "total_tokens": total},
    }


def _gemini_auth_headers(api_key, auth_type="api_key"):
    """Build Gemini HTTP auth header: ``Authorization: Bearer`` for OAuth tokens, ``x-goog-api-key`` for static keys."""
    if auth_type == "oauth_bearer" or str(api_key or "").startswith("ya29."):
        return {"Authorization": "Bearer %s" % api_key}
    return {"x-goog-api-key": api_key}


def _resolve_auth(prov, api_key=None, cfg=None):
    from . import oauth as ai_oauth

    return ai_oauth.resolve_provider_auth(prov, explicit_api_key=api_key, cfg=cfg)


def _chat_gemini(base_url, api_key, model, messages, tools, proxy, timeout, auth_type="api_key"):
    if not api_key:
        raise ProviderError("API key is not configured for gemini", status=401, provider="gemini")
    clean_model = model[7:] if model.startswith("models/") else model
    url = "%s/models/%s:generateContent" % (base_url.rstrip("/"), quote(clean_model, safe=".-_"))
    headers = _gemini_auth_headers(api_key, auth_type=auth_type)

    sys_parts = []
    contents = []
    for m in messages or []:
        role = m.get("role")
        if role == "system":
            if m.get("content"):
                sys_parts.append({"text": str(m["content"])})
            continue
        if role == "assistant":
            parts = []
            if m.get("content"):
                parts.append({"text": str(m["content"])})
            for tc in m.get("tool_calls") or []:
                part = {
                    "functionCall": {
                        "name": str(tc.get("name") or ""),
                        "args": tc.get("arguments") if isinstance(tc.get("arguments"), dict) else {},
                    }
                }
                if tc.get("thought_signature"):
                    part["thoughtSignature"] = str(tc["thought_signature"])
                parts.append(part)
            if parts:
                contents.append({"role": "model", "parts": parts})
        elif role == "tool":
            raw_c = str(m.get("content") or "{}")
            try:
                parsed_c = json.loads(raw_c)
                if not isinstance(parsed_c, dict):
                    parsed_c = {"result": parsed_c}
            except ValueError:
                parsed_c = {"result": raw_c}
            fpart = {
                "functionResponse": {
                    "name": str(m.get("name") or "tool"),
                    "response": parsed_c,
                }
            }
            if contents and contents[-1].get("role") == "user" and any(
                "functionResponse" in p for p in contents[-1].get("parts", [])
            ):
                contents[-1]["parts"].append(fpart)
            else:
                contents.append({"role": "user", "parts": [fpart]})
        else:
            text_val = str(m.get("content") or "")
            if text_val:
                contents.append({"role": "user", "parts": [{"text": text_val}]})

    if not contents:
        contents.append({"role": "user", "parts": [{"text": "Hello"}]})

    payload = {
        "contents": contents,
        "generationConfig": {"temperature": 0.2},
    }
    if sys_parts:
        payload["systemInstruction"] = {"parts": sys_parts}

    f_decls = []
    for t in tools or []:
        if not isinstance(t, dict) or not t.get("name"):
            continue
        f_decls.append({
            "name": str(t["name"]),
            "description": str(t.get("description") or "")[:800],
            "parameters": _clean_gemini_schema(t.get("inputSchema") or {}),
        })
    if f_decls:
        payload["tools"] = [{"functionDeclarations": f_decls}]

    data = _json_call(url, method="POST", payload=payload, headers=headers, proxy=proxy, timeout=timeout, provider="gemini")
    cands = data.get("candidates") or []
    content = (cands[0].get("content") if cands and isinstance(cands[0], dict) else None) or {}
    parts = content.get("parts") or []
    texts = []
    tool_calls = []
    for idx, p in enumerate(parts):
        if not isinstance(p, dict):
            continue
        if "text" in p and p["text"] and not p.get("thought"):
            texts.append(str(p["text"]))
        if "functionCall" in p and isinstance(p["functionCall"], dict):
            fc = p["functionCall"]
            name = str(fc.get("name") or "").strip()
            if name:
                tc_item = {
                    "id": "gem_call_%d" % (idx + 1),
                    "name": name,
                    "arguments": fc.get("args") if isinstance(fc.get("args"), dict) else {},
                }
                if p.get("thoughtSignature"):
                    tc_item["thought_signature"] = str(p["thoughtSignature"])
                tool_calls.append(tc_item)

    um = data.get("usageMetadata") if isinstance(data.get("usageMetadata"), dict) else {}
    prompt_tok = int(um.get("promptTokenCount") or 0)
    comp_tok = int(um.get("candidatesTokenCount") or 0)
    total = int(um.get("totalTokenCount") or (prompt_tok + comp_tok))
    joined = "\n".join(texts).strip()
    if total <= 0:
        total = _estimate_tokens(messages, joined)
    return {
        "text": joined,
        "tool_calls": tool_calls,
        "usage": {"prompt_tokens": prompt_tok, "completion_tokens": comp_tok, "total_tokens": total},
    }


def _chat_ollama(base_url, api_key, model, messages, tools, proxy, timeout):
    url = base_url.rstrip("/") + "/api/chat"
    headers = {}
    if api_key:
        headers["Authorization"] = "Bearer %s" % api_key

    wire_msgs = []
    for m in messages or []:
        role = m.get("role")
        if role == "assistant" and m.get("tool_calls"):
            tcs = []
            for tc in m["tool_calls"]:
                tcs.append({
                    "function": {
                        "name": str(tc.get("name") or ""),
                        "arguments": tc.get("arguments") if isinstance(tc.get("arguments"), dict) else {},
                    }
                })
            wire_msgs.append({"role": "assistant", "content": str(m.get("content") or ""), "tool_calls": tcs})
        elif role == "tool":
            wire_msgs.append({"role": "tool", "content": str(m.get("content") or "{}")})
        else:
            wire_msgs.append({"role": str(role or "user"), "content": str(m.get("content") or "")})

    payload = {
        "model": model,
        "messages": wire_msgs,
        "stream": False,
        "options": {"temperature": 0.2},
    }
    oa_tools = _openai_tools(tools)
    if oa_tools:
        payload["tools"] = oa_tools

    data = _json_call(url, method="POST", payload=payload, headers=headers, proxy=proxy, timeout=timeout, provider="ollama")
    msg = data.get("message") if isinstance(data.get("message"), dict) else {}
    text = str(msg.get("content") or "").strip()
    tool_calls = []
    for idx, raw_tc in enumerate(msg.get("tool_calls") or []):
        if not isinstance(raw_tc, dict):
            continue
        fn = raw_tc.get("function") or {}
        name = str(fn.get("name") or "").strip()
        if name:
            tool_calls.append({
                "id": "oll_call_%d" % (idx + 1),
                "name": name,
                "arguments": _parse_tool_args(fn.get("arguments")),
            })
    prompt_tok = int(data.get("prompt_eval_count") or 0)
    comp_tok = int(data.get("eval_count") or 0)
    total = prompt_tok + comp_tok
    if total <= 0:
        total = _estimate_tokens(messages, text)
    return {
        "text": text,
        "tool_calls": tool_calls,
        "usage": {"prompt_tokens": prompt_tok, "completion_tokens": comp_tok, "total_tokens": total},
    }


class BudgetExhausted(ProviderError):
    def __init__(self, status, lang=None):
        self.period = status["exhausted_period"]
        super().__init__(store.budget_error(status, lang), status=429)


def metered_chat_completion(messages, lang=None, **kwargs):
    """Charge each completed round before another channel or tool round can start."""
    try:
        slot = store.billing_slot()
        with use_lang(lang), slot as status:
            if status["exhausted"]:
                raise BudgetExhausted(status, lang)
            turn = chat_completion(messages, **kwargs)
            usage = turn.get("usage") or {}
            total = int(usage.get("total_tokens") or 0)
            if total <= 0:
                total = int(usage.get("input_tokens") or usage.get("prompt_tokens") or 0) + int(
                    usage.get("output_tokens") or usage.get("completion_tokens") or 0)
            if total <= 0:
                total = _estimate_tokens(messages, turn.get("text"))
            store.add_tokens(total)
            turn["usage"] = dict(usage, total_tokens=total)
            return turn
    except store.BillingBusyError:
        raise ProviderError(tr("ai.err.busy", lang), status=503)


def chat_completion(
    messages, tools=None, provider=None, model=None, api_key=None, base_url=None, cfg=None, timeout=45.0, _skip_codex_map=False
):
    """Execute one non-streaming LLM turn (with optional tool definitions)."""
    cfg = cfg or store.load_config()
    prov = str(provider or cfg.get("provider") or "gemini").strip().lower()
    if prov not in store.PROVIDERS:
        raise ProviderError("Unsupported provider: %s" % prov, provider=prov)
    auth = _resolve_auth(prov, api_key=api_key, cfg=cfg)
    burl = _request_base(prov, auth, base_url, cfg)
    mdl = str(model or "").strip() or _default_model_for_provider(prov, auth, cfg, burl)
    pinfo = _request_route(prov, cfg)
    px = pinfo["proxy"]

    is_codex = _use_openai_codex_oauth(prov, auth, burl)
    effective_mdl = mdl if (_skip_codex_map or not is_codex) else _OPENAI_CODEX_MODEL_MAP.get(mdl, mdl)

    def _dispatch_turn(cur_auth, turn_mdl):
        cur_key = cur_auth["token"]
        if _use_openai_codex_oauth(prov, cur_auth, burl):
            return _chat_openai_codex_oauth(
                cur_key,
                cur_auth.get("account_id", ""),
                turn_mdl,
                messages,
                tools,
                px,
                timeout,
            )
        if prov == "gemini":
            return _chat_gemini(burl, cur_key, turn_mdl, messages, tools, px, timeout, auth_type=cur_auth["auth_type"])
        if prov == "ollama":
            return _chat_ollama(burl, cur_key, turn_mdl, messages, tools, px, timeout)
        return _chat_openai_compat(prov, burl, cur_key, turn_mdl, messages, tools, px, timeout)

    def _dispatch_with_codex_fallback(cur_auth):
        nonlocal effective_mdl
        try:
            return _dispatch_turn(cur_auth, effective_mdl)
        except ProviderError as c_exc:
            if not (_use_openai_codex_oauth(prov, cur_auth, burl) and _is_codex_unsupported_model_error(c_exc)):
                raise
            live_models, _is_live = _fetch_openai_codex_models(
                cur_auth["token"],
                account_id=cur_auth.get("account_id", ""),
                proxy=px,
                timeout=min(12.0, float(timeout or 15.0)),
            )
            alt = next((m for m in live_models if m and m != effective_mdl), "")
            if not alt:
                raise
            effective_mdl = alt
            return _dispatch_turn(cur_auth, effective_mdl)

    try:
        res = _dispatch_with_codex_fallback(auth)
    except ProviderError as exc:
        if (
            exc.status == 401
            and api_key is None
            and auth.get("auth_type") == "oauth_bearer"
            and (store.get_oauth_bundle(prov) or {}).get("refresh_token")
        ):
            from . import oauth as ai_oauth

            try:
                ai_oauth.refresh_oauth_token(prov, cfg=cfg, force=True)
            except ai_oauth.OAuthError as r_exc:
                raise ProviderError(r_exc.message, status=r_exc.status, provider=prov)
            auth = _resolve_auth(prov, api_key=None, cfg=cfg)
            res = _dispatch_with_codex_fallback(auth)
        else:
            raise

    if _use_openai_codex_oauth(prov, auth, burl):
        _maybe_heal_openai_codex_model(cfg, model, effective_mdl, api_key)

    res["provider"] = prov
    res["model"] = effective_mdl
    res["via"] = pinfo["via"]
    res["exit_label"] = pinfo["exit_label"]
    res["proxy_url"] = pinfo["proxy_url"]
    return res


# ---------------------------------------------------------------------------
# Model Discovery & Connection Health Check
# ---------------------------------------------------------------------------

def list_models(provider=None, api_key=None, base_url=None, cfg=None, timeout=12.0):
    """Query live provider models with curated fallback order."""
    cfg = cfg or store.load_config()
    prov = str(provider or cfg.get("provider") or "gemini").strip().lower()
    if prov not in store.PROVIDERS:
        raise ProviderError("Unsupported provider: %s" % prov, provider=prov)
    auth = _resolve_auth(prov, api_key=api_key, cfg=cfg)
    key = auth["token"]
    burl = _request_base(prov, auth, base_url, cfg)
    pinfo = _request_route(prov, cfg)
    px = pinfo["proxy"]

    if _use_openai_codex_oauth(prov, auth, burl):
        if not key:
            raise ProviderError("OAuth token is required to fetch OpenAI Codex models", status=401, provider="openai")
        try:
            c_models, is_live = _fetch_openai_codex_models(
                key, account_id=auth.get("account_id", ""), proxy=px, timeout=timeout
            )
        except ProviderError as exc:
            if (
                exc.status == 401
                and api_key is None
                and (store.get_oauth_bundle("openai") or {}).get("refresh_token")
            ):
                from . import oauth as ai_oauth

                try:
                    ai_oauth.refresh_oauth_token("openai", cfg=cfg, force=True)
                except ai_oauth.OAuthError as r_exc:
                    raise ProviderError(r_exc.message, status=r_exc.status, provider="openai")
                auth = _resolve_auth("openai", api_key=None, cfg=cfg)
                c_models, is_live = _fetch_openai_codex_models(
                    auth["token"], account_id=auth.get("account_id", ""), proxy=px, timeout=timeout
                )
            else:
                raise
        return {
            "provider": "openai",
            "models": c_models,
            "model_meta": dict((m, describe_model("openai", m, auth_type="oauth_bearer")) for m in c_models),
            "live_count": len(c_models) if is_live else 0,
            "via": pinfo["via"],
            "exit_label": pinfo["exit_label"],
        }

    models = []
    live_pricing_map = {}
    if prov == "ollama":
        headers = {"Authorization": "Bearer %s" % key} if key else {}
        data = _json_call(burl + "/api/tags", method="GET", headers=headers, proxy=px, timeout=timeout, provider="ollama")
        for item in data.get("models") or []:
            if isinstance(item, dict) and item.get("name"):
                models.append(str(item["name"]))
    elif prov == "gemini":
        if not key:
            raise ProviderError("API key is required to fetch Gemini models", status=401, provider="gemini")
        data = _json_call(
            burl + "/models",
            method="GET",
            headers=_gemini_auth_headers(key, auth_type=auth["auth_type"]),
            proxy=px,
            timeout=timeout,
            provider="gemini",
        )
        for item in data.get("models") or []:
            if not isinstance(item, dict):
                continue
            methods = item.get("supportedGenerationMethods") or []
            if methods and "generateContent" not in methods:
                continue
            raw_name = str(item.get("name") or "")
            if raw_name.startswith("models/"):
                raw_name = raw_name[7:]
            if raw_name and "embedding" not in raw_name and "aqa" not in raw_name:
                models.append(raw_name)
    else:
        if not key:
            raise ProviderError("API key is required to fetch %s models" % prov, status=401, provider=prov)
        data = _json_call(
            burl + "/models",
            method="GET",
            headers={"Authorization": "Bearer %s" % key},
            proxy=px,
            timeout=timeout,
            provider=prov,
        )
        for item in data.get("data") or []:
            if isinstance(item, dict) and item.get("id"):
                mid = str(item["id"])
                low = mid.lower()
                if any(skip in low for skip in ("embed", "tts", "dall-e", "moderation", "whisper", "audio")):
                    continue
                models.append(mid)
                if isinstance(item.get("pricing"), dict):
                    live_pricing_map[mid] = item["pricing"]

    curated = list(CURATED_MODELS.get(prov) or [])
    ordered = []
    seen = set()
    if prov == "ollama":
        for m in models:
            if m and m not in seen:
                seen.add(m)
                ordered.append(m)
    else:
        for m in curated + sorted(models):
            if m and m not in seen and (not models or m in models):
                seen.add(m)
                ordered.append(m)
    final_models = ordered or (models if prov == "ollama" else curated)
    meta_map = dict(
        (m, describe_model(prov, m, auth_type=auth.get("auth_type", "api_key"), live_pricing=live_pricing_map.get(m)))
        for m in final_models
    )
    return {
        "provider": prov,
        "models": final_models,
        "model_meta": meta_map,
        "live_count": len(models),
        "via": pinfo["via"],
        "exit_label": pinfo["exit_label"],
    }


def test_connection(provider=None, model=None, api_key=None, base_url=None, cfg=None, timeout=15.0):
    """Verify API key / endpoint connectivity and report latency + route."""
    cfg = cfg or store.load_config()
    prov = str(provider or cfg.get("provider") or "gemini").strip().lower()
    if prov not in store.PROVIDERS:
        raise ProviderError("Unsupported provider: %s" % prov, provider=prov)
    auth = _resolve_auth(prov, api_key=api_key, cfg=cfg)
    burl = _request_base(prov, auth, base_url, cfg)
    t0 = time.time()
    if prov == "openai":
        codex = _use_openai_codex_oauth(prov, auth, burl)
        budget = store.budget_status()
        if budget["exhausted"]:
            raise BudgetExhausted(budget)
        m_info = list_models(provider="openai", api_key=api_key, base_url=base_url, cfg=cfg, timeout=min(12.0, float(timeout or 15.0)))
        c_models = list(m_info.get("models") or (OPENAI_CODEX_MODELS if codex else []))
        chosen_raw = str(model or "").strip() or _default_model_for_provider(prov, auth, cfg, burl)
        is_live_models = m_info.get("live_count", 0) > 0 and bool(c_models)
        if not codex:
            chosen = chosen_raw
        elif is_live_models:
            mapped_cand = _OPENAI_CODEX_MODEL_MAP.get(chosen_raw, chosen_raw)
            if chosen_raw in c_models:
                chosen = chosen_raw
            elif mapped_cand in c_models:
                chosen = mapped_cand
            else:
                chosen = c_models[0]
        else:
            chosen = _OPENAI_CODEX_MODEL_MAP.get(chosen_raw, chosen_raw)
        # An empty tool list masked invalid MCP schemas on an otherwise working account.
        # Submit the same definitions as a read-only turn. No tool is executed here.
        from . import dispatcher
        _, catalog = dispatcher.get_mcp_runtime()
        probe_tools = dispatcher._select_tools_for_turn(catalog, "Reply OK", mode="helper", voice_only_read=True)
        ping_res = metered_chat_completion(
            [{"role": "user", "content": "Reply OK"}],
            tools=probe_tools,
            provider="openai",
            model=chosen,
            api_key=api_key,
            base_url=base_url,
            cfg=cfg,
            timeout=timeout,
            _skip_codex_map=is_live_models,
        )
        if not isinstance(ping_res.get("text"), str) or not ping_res["text"].strip():
            raise ProviderError("OpenAI returned no text", status=502, provider="openai")
        final_model = str(ping_res.get("model") or chosen)
        if codex:
            _maybe_heal_openai_codex_model(cfg, model, final_model, api_key)
        latency_ms = max(1, int(round((time.time() - t0) * 1000.0)))
        return {
            "ok": True,
            "provider": "openai",
            "model": final_model,
            "models": c_models,
            "model_meta": m_info.get("model_meta") or {},
            "latency_ms": latency_ms,
            "via": ping_res["via"],
            "exit_label": ping_res["exit_label"],
        }
    info = list_models(provider=provider, api_key=api_key, base_url=base_url, cfg=cfg, timeout=timeout)
    latency_ms = max(1, int(round((time.time() - t0) * 1000.0)))
    chosen = str(model or (info["models"][0] if info["models"] else "")).strip()
    return {
        "ok": True,
        "provider": info["provider"],
        "model": chosen,
        "models": info["models"],
        "latency_ms": latency_ms,
        "via": info["via"],
        "exit_label": info["exit_label"],
    }


# ---------------------------------------------------------------------------
# Audio Speech-to-Text Providers (Gemini Native Inline Audio & Whisper)
# ---------------------------------------------------------------------------

def _stt_json(resp, provider):
    """Accept only a successful JSON object. Never pass an upstream error body to the agent."""
    if resp.status == 429:
        raise ProviderError(tr("ai.err.stt_busy"), status=429, provider=provider)
    if resp.status == 200:
        try:
            data = json.loads(resp.body)
        except (TypeError, ValueError, RecursionError):
            data = None
        if isinstance(data, dict) and not data.get("error"):
            return data
    raise ProviderError(tr("ai.err.stt_failed"), status=502, provider=provider)


def _stt_text(value, provider):
    if not isinstance(value, str):
        raise ProviderError(tr("ai.err.stt_failed"), status=502, provider=provider)
    if not value.strip():
        raise ProviderError(tr("ai.err.stt_silent"), status=422, provider=provider)
    return value.strip()


def transcribe_gemini_inline(audio_bytes, mime_type="audio/ogg", api_key=None, model=None, base_url=None, cfg=None, timeout=45.0):
    """Transcribe ``.ogg`` / ``.webm`` audio directly via Gemini native multimodal ``inlineData``."""
    cfg = cfg or store.load_config()
    auth = _resolve_auth("gemini", api_key=api_key, cfg=cfg)
    key = auth["token"]
    if not key:
        raise ProviderError("Gemini API key is not configured for audio transcription", status=401, provider="gemini")
    mdl = str(model or cfg.get("stt_model") or "").strip()
    if not mdl:
        mdl = cfg.get("model") if cfg.get("provider") == "gemini" else store.DEFAULT_MODELS["gemini"]
    clean_model = mdl[7:] if mdl.startswith("models/") else mdl
    burl = str(base_url or "").strip().rstrip("/") or store.effective_base_url("gemini", cfg)
    url = "%s/models/%s:generateContent" % (burl, quote(clean_model, safe=".-_"))
    pinfo = _request_route("gemini", cfg)

    b64_audio = base64.b64encode(audio_bytes).decode("ascii")
    payload = {
        "contents": [
            {
                "role": "user",
                "parts": [
                    {
                        "text": (
                            "Transcribe this spoken voice command verbatim in its original language "
                            "(Russian or English). Output ONLY the transcribed words without quotes, "
                            "markdown, timestamps, or commentary."
                        )
                    },
                    {
                        "inlineData": {
                            "mimeType": str(mime_type or "audio/ogg").split(";")[0].strip(),
                            "data": b64_audio,
                        }
                    },
                ],
            }
        ],
        "generationConfig": {"temperature": 0.0},
    }
    headers = _gemini_auth_headers(key, auth_type=auth["auth_type"])
    headers["Content-Type"] = "application/json"
    resp = _http_call(url, method="POST", body=json.dumps(payload).encode("utf-8"), headers=headers,
                      proxy=pinfo["proxy"], timeout=timeout, provider="gemini", is_stt=True)
    data = _stt_json(resp, "gemini")
    cands = data.get("candidates")
    first = cands[0] if isinstance(cands, list) and cands else None
    content = first.get("content") if isinstance(first, dict) else None
    parts = content.get("parts") if isinstance(content, dict) else None
    if not isinstance(parts, list) or any(not isinstance(p, dict) or not isinstance(p.get("text"), str) for p in parts):
        raise ProviderError(tr("ai.err.stt_failed"), status=502, provider="gemini")
    transcript = _stt_text(" ".join(p["text"] for p in parts if not p.get("thought")), "gemini")
    um = data.get("usageMetadata") if isinstance(data.get("usageMetadata"), dict) else {}
    tokens = um.get("totalTokenCount")
    if type(tokens) is not int or tokens <= 0:
        tokens = max(10, len(transcript) // 3)
    return {
        "text": transcript,
        "provider": "gemini",
        "model": clean_model,
        "tokens": tokens,
        "via": pinfo["via"],
    }


_AUDIO_FORMATS = {
    "audio/webm": ("audio/webm", "webm"),
    "audio/mp4": ("audio/mp4", "m4a"), "audio/x-m4a": ("audio/mp4", "m4a"),
    "audio/wav": ("audio/wav", "wav"), "audio/x-wav": ("audio/wav", "wav"),
    "audio/mpeg": ("audio/mpeg", "mp3"), "audio/mp3": ("audio/mpeg", "mp3"),
    "audio/ogg": ("audio/ogg", "ogg"), "application/ogg": ("audio/ogg", "ogg"),
}


def _transcribe_chatgpt(audio_bytes, mime, ext, auth, cfg, timeout, refresh):
    """ChatGPT dictation accepts a single file. Keep the account token on the fixed ChatGPT origin."""
    from . import oauth

    body, ct = socks.multipart([], [("file", "audio." + ext, audio_bytes, mime)])
    pinfo = _request_route("openai", cfg)

    def request(credential):
        headers = _codex_oauth_headers(credential["token"], credential.get("account_id"))
        headers.pop("OpenAI-Beta", None)
        headers["Content-Type"] = ct
        return _http_call(OPENAI_DICTATION_URL, method="POST", body=body, headers=headers,
                          proxy=pinfo["proxy"], timeout=timeout, provider="openai", is_stt=True)

    resp = request(auth)
    if (resp.status == 401 and refresh and (store.get_oauth_bundle("openai") or {}).get("refresh_token")
            and "missing scopes" not in str(resp.body).lower()):
        try:
            oauth.refresh_oauth_token("openai", cfg=cfg, force=True)
            fresh = _resolve_auth("openai", cfg=cfg)
        except (oauth.OAuthError, ProviderError):
            raise ProviderError(tr("ai.err.stt_sign_in"), status=502, provider="openai")
        if not _use_openai_codex_oauth("openai", fresh, "") or not fresh.get("token"):
            raise ProviderError(tr("ai.err.stt_sign_in"), status=502, provider="openai")
        resp = request(fresh)
    if resp.status in (401, 403):
        raise ProviderError(tr("ai.err.stt_sign_in"), status=502, provider="openai")
    text = _stt_text(_stt_json(resp, "openai").get("text"), "openai")
    return {"text": text, "provider": "openai", "model": "chatgpt-dictation",
            "tokens": max(5, len(text) // 4), "via": pinfo["via"]}


def _custom_stt_route(url):
    """Only a local endpoint shares Ollama's local policy. Never resolve cloud names here."""
    try:
        host = (urlsplit(url).hostname or "").lower().rstrip(".")
        if host == "localhost":
            return "ollama"
        addr = ipaddress.ip_address(host)
        if addr.version == 6 and addr.ipv4_mapped:
            addr = addr.ipv4_mapped
        lan = ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16") if addr.version == 4 else ("fc00::/7",)
        if addr.is_loopback or any(addr in ipaddress.ip_network(net) for net in lan):
            return "ollama"
    except ValueError:
        pass
    return "custom"


def transcribe_whisper_compat(
    audio_bytes,
    mime_type="audio/ogg",
    provider="groq",
    api_key=None,
    model=None,
    base_url=None,
    cfg=None,
    timeout=45.0,
):
    """Transcribe ``.ogg`` / ``.webm`` audio via OpenAI / Groq / Custom Whisper multipart API."""
    cfg = cfg or store.load_config()
    prov = str(provider or "groq").strip().lower()
    mime = str(mime_type or "audio/ogg").split(";")[0].strip().lower()
    if mime not in _AUDIO_FORMATS:
        raise ProviderError(tr("ai.err.stt_format"), status=415, provider=prov)
    clean_mime, ext = _AUDIO_FORMATS[mime]
    if prov == "custom":
        key = secrets.get("ai.key.stt", "") if api_key is None else str(api_key or "").strip()
        burl = str(base_url or cfg.get("stt_url") or "").strip().rstrip("/")
        if not burl:
            raise ProviderError("Custom STT URL is not configured", provider="custom")
    else:
        auth = _resolve_auth(prov, api_key=api_key, cfg=cfg)
        burl = _request_base(prov, auth, base_url, cfg)
        key = auth["token"]
        if _use_openai_codex_oauth(prov, auth, burl):
            return _transcribe_chatgpt(audio_bytes, clean_mime, ext, auth, cfg, timeout, api_key is None)

    if not key and prov != "custom":
        raise ProviderError("API key is not configured for %s STT" % prov, status=401, provider=prov)

    default_stt = "whisper-large-v3-turbo" if prov == "groq" else "whisper-1"
    stt_mdl = str(model or cfg.get("stt_model") or default_stt).strip()
    fname = "voice.%s" % ext

    body, ctype = socks.multipart(
        [("model", stt_mdl), ("response_format", "json")],
        [("file", fname, audio_bytes, clean_mime)],
    )
    url = burl if burl.endswith("/transcriptions") else (burl + "/audio/transcriptions")
    headers = {"Content-Type": ctype}
    if key:
        headers["Authorization"] = "Bearer %s" % key
    pinfo = _request_route(_custom_stt_route(url) if prov == "custom" else prov, cfg)

    resp = _http_call(url, method="POST", body=body, headers=headers, proxy=pinfo["proxy"], timeout=timeout, provider=prov, is_stt=True)
    if prov == "openai" and resp.status in (401, 403):
        raise ProviderError(tr("ai.err.stt_api_access"), status=502, provider=prov)
    transcript = _stt_text(_stt_json(resp, prov).get("text"), prov)
    return {
        "text": transcript,
        "provider": prov,
        "model": stt_mdl,
        "tokens": max(5, len(transcript) // 4),
        "via": pinfo["via"],
    }
