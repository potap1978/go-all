# goVLESS — Copyright (c) 2025-2026 potap1978. All rights reserved.
# Licensed under the goVLESS Source-Available License (see the LICENSE file).
# Redistribution, mirroring, or republishing in any form — whole or partial,
# modified or not — is prohibited without prior written permission.

"""daemon.py — govlessctl JSON-RPC daemon.

POSTs /rpc → JSON-RPC 2.0 dispatch. Listens on a UNIX socket
`/run/govlessctl.sock` chmod 0660 root:govless-sock (falls back to govless
only if govless-sock does not exist).

Run with: sudo python3 daemon.py  (system unit runs as root per CONTRACT).
"""
from __future__ import annotations

import asyncio
import grp
import json
import logging
import os
import pwd
import signal
import socket
import sqlite3
import sys
from typing import Any

from aiohttp import web

# Local modules
from .auth import (
    AuthError,
    BotEnvCache,
    authenticate_request,
    get_peercred,
    parse_admin_ids,
    verify_webapp_init_data,
)
from .methods import (
    MethodError,
    Methods,
    reset_current_request_disconnect_check,
    set_current_request_disconnect_check,
)
from .state_db import StateDB
from .xui_client import XuiClient, XuiError


SOCKET_PATH = "/run/govlessctl.sock"
SOCKET_GROUP = "govless-sock"
SOCKET_GROUP_FALLBACK = "govless"
SOCKET_MODE = 0o660

_PROXY_HEADER_NAMES = frozenset({"x-govless-relay", "x-real-ip", "x-forwarded-for", "forwarded"})


def _has_proxy_headers(headers: Any) -> bool:
    if not headers:
        return False
    return any(str(k).lower() in _PROXY_HEADER_NAMES for k in headers.keys())


def _get_unix_peer_sock(request: Any) -> socket.socket | None:
    try:
        transport = getattr(request, "transport", None)
        if transport is not None:
            raw_sock = transport.get_extra_info("socket")
            if raw_sock is not None and raw_sock.family == socket.AF_UNIX:
                return raw_sock
    except Exception:
        return None
    return None


def _allowed_local_uids() -> set[int]:
    """Return UIDs authorized for local UNIX socket caller='local' bucket (R6-D-04)."""
    uids: set[int] = {0}
    for name in ("root", "govless"):
        try:
            uids.add(pwd.getpwnam(name).pw_uid)
        except KeyError:
            pass
    return uids


def _make_disconnect_checker(request: Any):
    """Return a callable detecting whether the HTTP peer closed/disconnected (R5-D-05)."""
    initial_transport = getattr(request, "transport", None)
    if initial_transport is None:
        return None

    def _is_disconnected() -> bool:
        cur = getattr(request, "transport", None)
        if cur is None:
            return True
        is_closing = getattr(cur, "is_closing", None)
        if callable(is_closing):
            try:
                if is_closing():
                    return True
            except Exception:
                return True
        proto = getattr(request, "_protocol", None)
        if proto is not None and getattr(proto, "transport", cur) is None:
            return True
        return False

    return _is_disconnected

log = logging.getLogger("govlessctl")


# ── JSON-RPC error helper ────────────────────────────────────────────────
def _err(req_id: Any, code: int, message: str, data: Any = None) -> dict:
    error = {"code": code, "message": message}
    if data is not None:
        error["data"] = data
    return {"jsonrpc": "2.0", "id": req_id, "error": error}


def _ok(req_id: Any, result: Any) -> dict:
    return {"jsonrpc": "2.0", "id": req_id, "result": result}


# ── HTTP handler ─────────────────────────────────────────────────────────
async def handle_rpc(request: web.Request) -> web.Response:
    methods: Methods = request.app["methods"]
    bot_env: dict[str, str] = request.app["bot_env_cache"].get()
    state: StateDB = request.app["state"]

    # Content-Type guard (Agent-04 P0 / R2-06): reject missing or non-JSON
    # Content-Type to prevent CSRF from HTML forms or Blob/text POSTs without preflight.
    ct = request.headers.get("Content-Type", "").split(";")[0].strip().lower()
    if ct != "application/json":
        return web.json_response(_err(None, -32600, f"unsupported content-type: {ct or '(missing)'}"), status=415)

    # Parse body (U26-SEC-03: decode raw bytes explicitly and catch invalid UTF-8 /
    # unknown Content-Type charset so malformed bodies return clean HTTP 400 -32700).
    charset = getattr(request, "charset", None)
    if not charset:
        for part in request.headers.get("Content-Type", "").split(";")[1:]:
            k, sep, v = part.strip().partition("=")
            if sep and k.strip().lower() == "charset":
                charset = v.strip().strip('"').strip("'") or None
                break
    try:
        raw = await request.read()
        body = json.loads(raw.decode(charset or "utf-8"))
    except (UnicodeDecodeError, LookupError, ValueError, json.JSONDecodeError) as e:
        return web.json_response(_err(None, -32700, f"parse error: {e}"), status=400)

    if not isinstance(body, dict):
        return web.json_response(_err(None, -32600, "invalid request"), status=400)

    req_id = body.get("id")
    method_name = body.get("method")
    params = body.get("params") or {}
    if not isinstance(method_name, str):
        return web.json_response(_err(req_id, -32600, "method must be a string"), status=400)
    if not isinstance(params, dict):
        return web.json_response(_err(req_id, -32602, "params must be an object"), status=400)

    # Get peer socket for SO_PEERCRED (best-effort: aiohttp transport gives us this on UNIX socket).
    peer_sock = _get_unix_peer_sock(request)

    # GC-10: never trust body["caller"] / body["tg_id"] when reverse-proxy
    # headers are present — unconditionally enforce webapp initData auth.
    if _has_proxy_headers(request.headers):
        body = dict(body)
        body["caller"] = "webapp"
        body.pop("tg_id", None)

    # Authenticate
    try:
        admin_ids = set(state.get_admin_ids())
    except sqlite3.Error as e:
        log.warning("state.db busy/error during auth: %s", e)
        return web.json_response(_err(req_id, 503, f"state database temporarily unavailable: {e}"), status=503)
    try:
        ctx = authenticate_request(
            body,
            peer_sock,
            bot_env,
            state_admin_ids=admin_ids,
        )
    except AuthError as e:
        return web.json_response(_err(req_id, e.code, e.message), status=e.code if e.code in (401, 403) else 400)
    except (ValueError, TypeError) as e:
        return web.json_response(_err(req_id, 401, f"authentication payload malformed: {e}"), status=401)

    # Dispatch
    dispatch = methods.dispatch_table()
    handler = dispatch.get(method_name)
    if handler is None:
        return web.json_response(_err(req_id, -32601, f"method not found: {method_name}"), status=404)

    dc_token = set_current_request_disconnect_check(_make_disconnect_checker(request))
    try:
        result = await handler(params, ctx)
    except MethodError as e:
        return web.json_response(_err(req_id, e.code, e.message, e.data), status=e.code if 400 <= e.code < 600 else 400)
    except XuiError as e:
        return web.json_response(_err(req_id, e.code, e.message), status=e.code if 400 <= e.code < 600 else 503)
    except sqlite3.Error as e:
        log.warning("sqlite3 error in %s: %s", method_name, e)
        return web.json_response(_err(req_id, 503, f"database temporarily unavailable: {e}"), status=503)
    except Exception as e:  # noqa: BLE001 — return valid JSON-RPC instead of aiohttp plain-text 500
        log.exception("unhandled error in %s", method_name)
        return web.json_response(_err(req_id, -32603, f"internal error: {e}"), status=500)
    finally:
        reset_current_request_disconnect_check(dc_token)

    return web.json_response(_ok(req_id, result), status=200)


# ── Health endpoint ──────────────────────────────────────────────────────
async def handle_healthz(request: web.Request) -> web.Response:
    return web.Response(text="ok", content_type="text/plain")



# ── Rate limit middleware (Agent-04 T3234 P0 + R2-06 Pro loopback isolation) ──
# Token bucket per remote-addr: 60 req/min unauth, dedicated bucket per verified
# HMAC admin so Pro 127.0.0.1 Xray->nginx fallback scanners cannot lock out admins.
import collections, time as _time
_RL_MAX_BUCKETS = 1024
_RL_BUCKETS: "collections.OrderedDict[str, collections.deque]" = collections.OrderedDict()
_RL_RATE = 60   # unauth tokens/min
_RL_ADMIN_RATE = 300  # HMAC-verified admin tokens/min
_RL_BURST = 20  # max burst

_RL_LOCAL_RATE = 600  # bot + watchers + CLI share one process account; never starve them
_RL_BUCKETS_LOCAL: dict[str, collections.deque] = collections.defaultdict(lambda: collections.deque(maxlen=_RL_LOCAL_RATE))


def _get_rl_bucket(key: str, maxlen: int = _RL_RATE) -> collections.deque:
    bucket = _RL_BUCKETS.get(key)
    if bucket is not None:
        _RL_BUCKETS.move_to_end(key)
        return bucket
    while len(_RL_BUCKETS) >= _RL_MAX_BUCKETS:
        _RL_BUCKETS.popitem(last=False)
    bucket = collections.deque(maxlen=maxlen)
    _RL_BUCKETS[key] = bucket
    return bucket


def _identify_authenticated_webapp_admin(
    doc: dict,
    app: Any,
    *,
    has_proxy_hdr: bool = False,
) -> str | None:
    if not isinstance(doc, dict):
        return None
    if not has_proxy_hdr and doc.get("caller") != "webapp":
        return None
    init_data = doc.get("initData")
    if not isinstance(init_data, str) or not init_data or app is None:
        return None
    try:
        cache = app.get("bot_env_cache") if hasattr(app, "get") else app["bot_env_cache"]
        bot_env = cache.get() if cache is not None else {}
    except Exception:
        bot_env = {}
    bot_token = bot_env.get("BOT_TOKEN", "")
    if not bot_token:
        return None
    try:
        ttl = int(bot_env.get("WEBAPP_AUTH_TTL", "86400") or 86400)
    except ValueError:
        ttl = 86400
    if ttl <= 0:
        ttl = 86400
    try:
        payload = verify_webapp_init_data(init_data, bot_token, max_age=ttl)
    except (AuthError, ValueError, TypeError):
        return None
    user = payload.get("user")
    if not isinstance(user, dict) or user.get("id") is None:
        return None
    tg_id = str(user.get("id"))
    if not tg_id:
        return None
    if tg_id in parse_admin_ids(bot_env):
        return tg_id
    try:
        state = app.get("state") if hasattr(app, "get") else app["state"]
        if state is not None and tg_id in set(state.get_admin_ids()):
            return tg_id
    except Exception:
        pass
    return None


@web.middleware
async def rate_limit_mw(request: web.Request, handler):
    # U26-SEC-04: exempt plain-text health probes from the unauthenticated /api/rpc
    # bucket so Pro 127.0.0.1 scanner floods never break GET /api/healthz with 429.
    req_path = getattr(request, "path", "") or ""
    if request.method in ("GET", "HEAD") and req_path in ("/healthz", "/api/healthz"):
        return await handler(request)
    # Every client of the UNIX socket (nginx, the Lite relay, the bot, the CLI)
    # has the same empty peername, so one shared bucket meant 70 POSTs to
    # /api/rpc from the internet took the bot and the Mini App down for a
    # minute (QA S-02). Key internet traffic by the client IP that nginx / the
    # relay forward, separate HMAC-verified admins into `webapp:admin:<tg_id>`
    # (R2-06: Pro Xray fallback stamps 127.0.0.1 for all external visitors),
    # and keep local callers (bot, CLI) on a separate bucket.
    has_proxy_hdr = _has_proxy_headers(request.headers)
    doc: dict[str, Any] = {}
    if request.method == "POST":
        try:
            raw = await request.read()          # cached; the handler re-reads it
            parsed = json.loads(raw.decode("utf-8")) if raw else {}
            if isinstance(parsed, dict):
                doc = parsed
        except (ValueError, UnicodeDecodeError, LookupError):
            doc = {}
    caller = str(doc.get("caller", "")) if not has_proxy_hdr else ""
    now = _time.monotonic()
    if has_proxy_hdr or caller == "webapp":
        admin_tg = _identify_authenticated_webapp_admin(
            doc, getattr(request, "app", None), has_proxy_hdr=has_proxy_hdr
        )
        if admin_tg:
            bucket = _get_rl_bucket(f"webapp:admin:{admin_tg}", maxlen=_RL_ADMIN_RATE)
            limit = _RL_ADMIN_RATE
        else:
            ip = (request.headers.get("X-Real-IP")
                  or request.headers.get("X-Forwarded-For", "").split(",")[0].strip()
                  or "unknown")
            bucket = _get_rl_bucket(f"webapp:unauth:{ip}", maxlen=_RL_RATE)
            limit = _RL_RATE
    else:
        # R6-D-04: inspect SO_PEERCRED so only authorized local peers (root / govless)
        # share _RL_BUCKETS_LOCAL["local"]; isolate other peers (e.g. www-data / nginx)
        # without proxy headers into a separate webapp unauth bucket.
        peer_sock = _get_unix_peer_sock(request)
        peer_uid: int | None = None
        peer_checked = False
        if peer_sock is not None:
            peer_checked = True
            try:
                _pid, peer_uid, _gid = get_peercred(peer_sock)
            except OSError:
                peer_uid = None
        if not peer_checked or (peer_uid is not None and peer_uid in _allowed_local_uids()):
            bucket = _RL_BUCKETS_LOCAL["local"]
            limit = _RL_LOCAL_RATE
        else:
            peer_key = str(peer_uid) if peer_uid is not None else "unknown"
            bucket = _get_rl_bucket(f"webapp:unauth:peer:{peer_key}", maxlen=_RL_RATE)
            limit = _RL_RATE
    # Drop entries older than 60s
    while bucket and now - bucket[0] > 60:
        bucket.popleft()
    if len(bucket) >= limit:
        return web.json_response(
            _err(None, 429, f"rate limit exceeded — {limit} req/min"),
            status=429, headers={"Retry-After": "30"})
    bucket.append(now)
    return await handler(request)


# ── App factory ──────────────────────────────────────────────────────────
def make_app() -> web.Application:
    app = web.Application(middlewares=[rate_limit_mw])
    app.router.add_post("/rpc", handle_rpc)
    app.router.add_get("/healthz", handle_healthz)
    app["state"] = StateDB()
    app["xui"] = XuiClient()
    app["bot_env_cache"] = BotEnvCache()
    app["methods"] = Methods(
        state=app["state"],
        xui=app["xui"],
        bot_env_loader=app["bot_env_cache"].get,
    )

    async def _on_shutdown(app: web.Application) -> None:
        try:
            await app["methods"].flush_pending_deferred_restarts()
        except Exception:
            pass
        try:
            await app["xui"].close()
        except Exception:
            pass
        try:
            app["state"].close()
        except Exception:
            pass

    app.on_shutdown.append(_on_shutdown)
    return app


# ── Socket bootstrap ─────────────────────────────────────────────────────
def setup_unix_socket(path: str = SOCKET_PATH, group: str = SOCKET_GROUP, mode: int = SOCKET_MODE) -> socket.socket:
    """Create a UNIX SOCK_STREAM socket, chown root:govless-sock (fallback govless), chmod 0660."""
    if os.path.exists(path):
        os.unlink(path)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    sock.bind(path)
    sock.listen(128)
    gid: int | None = None
    chosen_group = group
    try:
        gid = grp.getgrnam(group).gr_gid
    except KeyError:
        if group == SOCKET_GROUP and SOCKET_GROUP_FALLBACK != group:
            try:
                gid = grp.getgrnam(SOCKET_GROUP_FALLBACK).gr_gid
                chosen_group = SOCKET_GROUP_FALLBACK
                log.warning(
                    "group %s not present; falling back to %s for %s",
                    group,
                    chosen_group,
                    path,
                )
            except KeyError:
                gid = None
    if gid is not None:
        try:
            os.chown(path, 0, gid)
        except PermissionError:
            log.warning("could not chown %s to root:%s", path, chosen_group)
    else:
        # Group may not exist on dev box; leave default ownership but warn.
        log.warning("group %s not present; socket left with default group", group)
    try:
        os.chmod(path, mode)
    except PermissionError:
        log.warning("could not chmod %s to %o", path, mode)
    return sock


async def _main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    app = make_app()
    runner = web.AppRunner(app, handle_signals=True)
    await runner.setup()

    sock = setup_unix_socket()
    site = web.SockSite(runner, sock)
    await site.start()
    log.info("govlessctl listening on %s", SOCKET_PATH)
    # Notification event (off by default): admins who switch it on get a line in
    # the chat when the control plane restarts — e.g. after an update.
    try:
        await app["methods"]._notify(
            "daemon_restart",
            "♻️ govlessctl перезапущен (обновление или рестарт службы).",
            message_ru="♻️ govlessctl перезапущен (обновление или рестарт службы).",
            message_en="♻️ govlessctl restarted (update or service restart).",
        )
    except Exception:  # noqa: BLE001
        pass

    # Run until terminated.
    stop = asyncio.Event()

    def _signal() -> None:
        stop.set()

    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, _signal)
        except NotImplementedError:
            pass

    await stop.wait()
    log.info("shutting down")
    await runner.cleanup()
    try:
        os.unlink(SOCKET_PATH)
    except OSError:
        pass


def main() -> int:
    try:
        asyncio.run(_main())
    except KeyboardInterrupt:
        return 130
    return 0


if __name__ == "__main__":
    sys.exit(main())
