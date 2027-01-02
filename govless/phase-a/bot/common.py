# goVLESS — Copyright (c) 2025-2026 potap1978. All rights reserved.
# Licensed under the goVLESS Source-Available License (see the LICENSE file).
# Redistribution, mirroring, or republishing in any form — whole or partial,
# modified or not — is prohibited without prior written permission.

"""
Shared bot state: config, RPC client singleton, admin allowlist, rate limiter,
pending-confirm registry, and the @admin_only decorator.

Imported by handlers/* and bot.py. No aiogram-side-effects at import time
(safe to `import bot` without BOT_TOKEN set).
"""

from __future__ import annotations

import asyncio
import functools
import html
import logging
import os
import time
import weakref
from collections import OrderedDict, deque
from typing import Any, Awaitable, Callable, Deque, Dict, Optional, Set, Tuple

from i18n import pick, reset_current_lang, resolve_event_lang, set_current_lang
from rpc import GovlessRpcClient, reset_current_tg_id, set_current_tg_id

LOG = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------


class Config:
    """Loaded from environment (systemd EnvironmentFile=/etc/govless/bot.env)."""

    def __init__(self) -> None:
        self.bot_token: str = os.environ.get("BOT_TOKEN", "").strip()
        self.bot_proxy: str = os.environ.get("BOT_PROXY", "").strip()
        self.admin_claim_token: str = os.environ.get("ADMIN_CLAIM_TOKEN", "").strip()
        try:
            self.webapp_auth_ttl: int = int(os.environ.get("WEBAPP_AUTH_TTL", "86400") or 86400)
        except ValueError:
            self.webapp_auth_ttl = 86400
        raw_admins = os.environ.get("ADMIN_IDS", "").strip()
        self.admin_ids: Set[int] = set()
        if raw_admins:
            for tok in raw_admins.replace(",", " ").replace(";", " ").split():
                tok = tok.strip().strip('"').strip("'")
                if not tok:
                    continue
                try:
                    self.admin_ids.add(int(tok))
                except ValueError:
                    LOG.warning("ignoring non-int ADMIN_IDS entry: %r", tok)

        self.env_admin_ids: Set[int] = set(self.admin_ids)
        self.pending_ttl: float = 300.0

    def reload_admins(self, new_ids: Set[int]) -> None:
        self.admin_ids = set(self.env_admin_ids) | set(new_ids)


CONFIG = Config()


# ---------------------------------------------------------------------------
# RPC client singleton
# ---------------------------------------------------------------------------


_RPC: Optional[GovlessRpcClient] = None


def get_rpc() -> GovlessRpcClient:
    global _RPC
    if _RPC is None:
        _RPC = GovlessRpcClient()
    return _RPC


async def close_rpc() -> None:
    global _RPC
    if _RPC is not None:
        await _RPC.close()
        _RPC = None


# ---------------------------------------------------------------------------
# Admin check
# ---------------------------------------------------------------------------


ADMIN_REFRESH_TTL_SECONDS = 5.0
_LAST_ADMIN_REFRESH: float = 0.0
_ADMIN_REFRESH_LOCK: Optional[asyncio.Lock] = None
_ADMIN_REFRESH_LOOP: Optional[asyncio.AbstractEventLoop] = None


async def refresh_admins(*, force: bool = False) -> Set[int]:
    """Refresh CONFIG.admin_ids from govlessctl `admin.list` (cached with short TTL)."""
    global _LAST_ADMIN_REFRESH, _ADMIN_REFRESH_LOCK, _ADMIN_REFRESH_LOOP
    now = time.monotonic()
    if not force and _LAST_ADMIN_REFRESH and (now - _LAST_ADMIN_REFRESH) < ADMIN_REFRESH_TTL_SECONDS:
        return CONFIG.admin_ids
    cur_loop = asyncio.get_running_loop()
    if _ADMIN_REFRESH_LOCK is None or _ADMIN_REFRESH_LOOP is not cur_loop:
        _ADMIN_REFRESH_LOCK = asyncio.Lock()
        _ADMIN_REFRESH_LOOP = cur_loop
    async with _ADMIN_REFRESH_LOCK:
        now = time.monotonic()
        if not force and _LAST_ADMIN_REFRESH and (now - _LAST_ADMIN_REFRESH) < ADMIN_REFRESH_TTL_SECONDS:
            return CONFIG.admin_ids
        if force and _LAST_ADMIN_REFRESH and (now - _LAST_ADMIN_REFRESH) < 1.0:
            return CONFIG.admin_ids
        try:
            admins = await get_rpc().call("admin.list", {})
        except Exception as exc:  # noqa: BLE001
            LOG.debug("admin.list refresh failed: %s", exc)
            return CONFIG.admin_ids
        loaded: Set[int] = set(CONFIG.admin_ids)
        if isinstance(admins, list):
            loaded = set(CONFIG.env_admin_ids)
            for admin_id in admins:
                try:
                    loaded.add(int(admin_id))
                except (TypeError, ValueError):
                    LOG.warning("ignoring non-int persisted admin id: %r", admin_id)
            CONFIG.reload_admins(loaded)
        _LAST_ADMIN_REFRESH = time.monotonic()
        return CONFIG.admin_ids


def is_admin(user_id: Optional[int]) -> bool:
    return user_id is not None and user_id in CONFIG.admin_ids


def admin_only(handler: Callable[..., Awaitable[Any]]) -> Callable[..., Awaitable[Any]]:
    """
    Decorator that rejects non-admin users for callback_query / message handlers.

    Works with either aiogram CallbackQuery or Message as the first arg.
    """

    @functools.wraps(handler)
    async def wrapper(event, *args, **kwargs):
        lang_tok = set_current_lang(resolve_event_lang(event))
        try:
            user = getattr(event, "from_user", None)
            uid = getattr(user, "id", None) if user else None
            if not is_admin(uid) and uid is not None:
                await refresh_admins(force=True)
            if not is_admin(uid):
                # Best-effort polite rejection; works for both types.
                no_auth = pick("Нет доступа.", "Not authorized.")
                try:
                    if hasattr(event, "answer") and hasattr(event, "data"):
                        # CallbackQuery
                        await safe_answer_cb(event, no_auth, show_alert=True)
                    elif hasattr(event, "answer"):
                        # Message
                        await event.answer(no_auth)
                except Exception as exc:  # noqa: BLE001
                    LOG.debug("admin_only reject failed: %s", exc)
                return None
            token = set_current_tg_id(uid)
            try:
                return await handler(event, *args, **kwargs)
            finally:
                reset_current_tg_id(token)
        finally:
            reset_current_lang(lang_tok)

    return wrapper


# ---------------------------------------------------------------------------
# Rate limit: in-process per user_id. Message commands stay conservative;
# inline callback navigation gets a larger bucket so normal menu use does not
# lock an admin out during a quick walkthrough.
# ---------------------------------------------------------------------------


class RateLimiter:
    MESSAGE_PER_MINUTE = 10
    MESSAGE_PER_HOUR = 100
    MESSAGE_COOLDOWN_SECONDS = 5 * 60

    CALLBACK_PER_MINUTE = 30
    CALLBACK_PER_HOUR = 300
    CALLBACK_COOLDOWN_SECONDS = 45

    MAX_KEYS = 4096

    # Backward-compatible aliases for callers/tests that use the old names.
    PER_MINUTE = MESSAGE_PER_MINUTE
    PER_HOUR = MESSAGE_PER_HOUR
    COOLDOWN_SECONDS = MESSAGE_COOLDOWN_SECONDS

    def __init__(self) -> None:
        self._events: "OrderedDict[Tuple[int, str], Deque[float]]" = OrderedDict()
        self._cooldown_until: "OrderedDict[Tuple[int, str], float]" = OrderedDict()

    def check(
        self, user_id: int, *, scope: str = "message"
    ) -> Tuple[bool, Optional[int]]:
        """
        Returns (allowed, retry_after_seconds).
        Records the event on allowed=True.
        """
        bucket = "callback" if scope == "callback" else "message"
        per_minute = (
            self.CALLBACK_PER_MINUTE
            if bucket == "callback"
            else self.MESSAGE_PER_MINUTE
        )
        per_hour = (
            self.CALLBACK_PER_HOUR
            if bucket == "callback"
            else self.MESSAGE_PER_HOUR
        )
        cooldown = (
            self.CALLBACK_COOLDOWN_SECONDS
            if bucket == "callback"
            else self.MESSAGE_COOLDOWN_SECONDS
        )
        key = (user_id, bucket)
        now = time.monotonic()
        cd = self._cooldown_until.get(key, 0.0)
        if cd > now:
            self._cooldown_until.move_to_end(key)
            return False, max(1, int(cd - now))
        if key in self._cooldown_until:
            self._cooldown_until.pop(key, None)

        dq = self._events.get(key)
        if dq is None:
            dq = deque()
            self._events[key] = dq
        else:
            self._events.move_to_end(key)
        # Drop events older than 1 hour.
        while dq and now - dq[0] > 3600:
            dq.popleft()
        last_min = sum(1 for ts in dq if now - ts <= 60)
        if last_min >= per_minute or len(dq) >= per_hour:
            self._cooldown_until[key] = now + cooldown
            self._cooldown_until.move_to_end(key)
            while len(self._cooldown_until) > self.MAX_KEYS:
                self._cooldown_until.popitem(last=False)
            return False, cooldown
        dq.append(now)
        while len(self._events) > self.MAX_KEYS:
            evicted_key, _ = self._events.popitem(last=False)
            if self._cooldown_until.get(evicted_key, 0.0) <= now:
                self._cooldown_until.pop(evicted_key, None)
        return True, None


RATE_LIMITER = RateLimiter()


def format_retry_after(seconds: int) -> str:
    if seconds <= 0:
        return pick("пару секунд", "a moment")
    if seconds < 60:
        return pick(f"{seconds} сек", f"{seconds}s")
    minutes = (seconds + 59) // 60
    return pick(f"~{minutes} мин", f"~{minutes} min")


def clamp_html_escaped(
    raw: Any,
    max_escaped_len: int = 4000,
    *,
    ellipsis: str = "…",
) -> str:
    """HTML-escape `raw` FIRST and clamp to <= max_escaped_len without splitting entities (R4-BW-10)."""
    escaped = html.escape("" if raw is None else str(raw))
    if len(escaped) <= max_escaped_len:
        return escaped
    limit = max(1, max_escaped_len - len(ellipsis))
    cut = escaped[:limit]
    amp = cut.rfind("&")
    if amp != -1 and ";" not in cut[amp:]:
        cut = cut[:amp]
    return cut + ellipsis


def _fmt_result_value(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    return "" if value is None else str(value)


def format_rpc_result_for_chat(result: Any) -> str:
    """Return optional HTML details for a successful typed-confirm result."""
    if not result:
        return ""
    if isinstance(result, dict):
        public = {
            str(k): v
            for k, v in result.items()
            if k not in {"confirm_token", "token"}
        }
        if not public or public == {"ok": True}:
            return ""
        if "new_sub_url" in public:
            sub_val = public.get("new_sub_url")
            if sub_val:
                return (
                    pick("\nНовая ссылка подписки:\n", "\nNew subscription URL:\n")
                    + f"<code>{html.escape(_fmt_result_value(sub_val))}</code>"
                )
            public = {k: v for k, v in public.items() if k != "new_sub_url"}
            if not public or public == {"ok": True}:
                return ""
        lines = [pick("\nРезультат:", "\nResult:")]
        for key, value in public.items():
            if key == "ok" and value is True:
                continue
            if value is None:
                continue
            lines.append(
                f"{html.escape(key)}: "
                f"<code>{html.escape(_fmt_result_value(value))}</code>"
            )
        return "\n".join(lines) if len(lines) > 1 else ""
    return (
        pick("\nРезультат:\n", "\nResult:\n")
        + f"<code>{html.escape(_fmt_result_value(result))}</code>"
    )


# ---------------------------------------------------------------------------
# Telegram API safety helpers (duplicate callback answers / unmodified edits)
# ---------------------------------------------------------------------------

_ANSWERED_CB_IDS: "OrderedDict[str, None]" = OrderedDict()
_ANSWERED_CB_MAX = 4096
_ANSWERED_CB_OBJS: "weakref.WeakSet[Any]" = weakref.WeakSet()


def _is_cb_answered(call: Any) -> bool:
    if getattr(call, "_gv_answered", False):
        return True
    cb_id = getattr(call, "id", None)
    if cb_id is not None and str(cb_id):
        return str(cb_id) in _ANSWERED_CB_IDS
    try:
        return call in _ANSWERED_CB_OBJS
    except TypeError:
        return False


def _mark_cb_answered(call: Any) -> None:
    try:
        setattr(call, "_gv_answered", True)
    except Exception:  # noqa: BLE001 — aiogram v3 CallbackQuery may be frozen
        pass
    cb_id = getattr(call, "id", None)
    if cb_id is not None and str(cb_id):
        key = str(cb_id)
        _ANSWERED_CB_IDS[key] = None
        _ANSWERED_CB_IDS.move_to_end(key)
        while len(_ANSWERED_CB_IDS) > _ANSWERED_CB_MAX:
            _ANSWERED_CB_IDS.popitem(last=False)
        return
    try:
        _ANSWERED_CB_OBJS.add(call)
    except TypeError:
        pass


async def safe_answer_cb(
    call: Any,
    text: Optional[str] = None,
    *,
    show_alert: bool = False,
    **kwargs: Any,
) -> bool:
    """Answer a CallbackQuery at most once; ignore expired/duplicate errors."""
    if call is None or _is_cb_answered(call):
        return False
    _mark_cb_answered(call)
    try:
        if text is None and not show_alert and not kwargs:
            await call.answer()
        elif text is None:
            await call.answer(show_alert=show_alert, **kwargs)
        else:
            await call.answer(text, show_alert=show_alert, **kwargs)
        return True
    except Exception as exc:  # noqa: BLE001
        msg = str(exc).lower()
        if (
            "query is too old" in msg
            or "query id is invalid" in msg
            or "already" in msg
        ):
            LOG.debug("ignoring expired/already-answered callback query: %s", exc)
            return False
        raise


async def safe_edit_text(message: Any, text: str, **kwargs: Any) -> bool:
    """Edit a message while treating 'message is not modified' as a clean no-op.

    Falls back to sending a new message when the existing message has no text
    (e.g. a QR photo message) or cannot be edited in place.
    """
    if message is None:
        return False
    try:
        await message.edit_text(text, **kwargs)
        return True
    except Exception as exc:  # noqa: BLE001
        msg = str(exc).lower()
        if "message is not modified" in msg:
            LOG.debug("ignoring unmodified message edit")
            return False
        if (
            "no text in the message" in msg
            or "message can't be edited" in msg
            or "message cannot be edited" in msg
        ) and callable(getattr(message, "answer", None)):
            LOG.debug("message cannot be edited in place (%s); sending new message", exc)
            await message.answer(text, **kwargs)
            return True
        raise


# ---------------------------------------------------------------------------
# Pending typed-confirm registry (default 300s TTL, matching daemon ttl=300).
# ---------------------------------------------------------------------------


class PendingConfirm:
    """
    user_id -> (action_name, expected_string, expiry_ts, params_for_rpc)

    Pruned by per-entry asyncio task scheduled on register.
    """

    TTL_SECONDS = 300

    def __init__(self) -> None:
        self._store: Dict[int, Tuple[str, str, float, Dict[str, Any]]] = {}
        self._tasks: Dict[int, asyncio.Task] = {}

    def register(
        self,
        user_id: int,
        action: str,
        expected: str,
        params: Dict[str, Any],
        *,
        ttl: Optional[float] = None,
    ) -> float:
        ttl_sec = float(ttl) if (ttl is not None and float(ttl) > 0) else float(
            getattr(CONFIG, "pending_ttl", self.TTL_SECONDS) or self.TTL_SECONDS
        )
        expiry = time.time() + ttl_sec
        self._store[user_id] = (action, expected, expiry, params)
        # Cancel any prior expiry task; schedule a fresh one.
        old = self._tasks.pop(user_id, None)
        if old and not old.done():
            old.cancel()
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            loop = None
        if loop is not None:
            self._tasks[user_id] = loop.create_task(self._expire(user_id, ttl_sec))
        return expiry

    async def _expire(self, user_id: int, delay: Optional[float] = None) -> None:
        try:
            await asyncio.sleep(self.TTL_SECONDS if delay is None else delay)
        except asyncio.CancelledError:
            return
        cur = self._store.get(user_id)
        if cur and cur[2] <= time.time() + 0.1:
            self._store.pop(user_id, None)
            self._tasks.pop(user_id, None)

    def get(self, user_id: int) -> Optional[Tuple[str, str, float, Dict[str, Any]]]:
        cur = self._store.get(user_id)
        if not cur:
            return None
        if cur[2] < time.time():
            self._store.pop(user_id, None)
            return None
        return cur

    def clear(self, user_id: int) -> None:
        self._store.pop(user_id, None)
        t = self._tasks.pop(user_id, None)
        if t and not t.done():
            t.cancel()


PENDING = PendingConfirm()
