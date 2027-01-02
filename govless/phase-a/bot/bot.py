# goVLESS — Copyright (c) 2025-2026 potap1978. All rights reserved.
# Licensed under the goVLESS Source-Available License (see the LICENSE file).
# Redistribution, mirroring, or republishing in any form — whole or partial,
# modified or not — is prohibited without prior written permission.

"""
goVLESS Telegram bot — aiogram v3, polling mode (v1).

Env (loaded from /etc/govless/bot.env via systemd EnvironmentFile):
  BOT_TOKEN           — required, refuse to start if empty
  ADMIN_IDS           — comma/space separated tg user ids
  ADMIN_CLAIM_TOKEN   — first-admin claim secret (forwarded to govlessctl)
  WEBAPP_AUTH_TTL     — seconds, default 86400

Module import has NO side effects beyond logging config; only `main()`
validates BOT_TOKEN, so `import bot` works for tests without a token.
"""

from __future__ import annotations

import asyncio
import logging
import os
import sys
from typing import Any, Awaitable, Callable, Dict

# stdlib + third-party imports must succeed even when offline; aiogram is
# mandatory but only at runtime — guarded so unit tests can mock it.
try:
    from aiogram import Bot, Dispatcher, BaseMiddleware
    from aiogram.client.default import DefaultBotProperties
    from aiogram.enums import ParseMode
    from aiogram.types import BotCommand, TelegramObject, Update
except Exception:  # noqa: BLE001
    Bot = None  # type: ignore[assignment]
    Dispatcher = None  # type: ignore[assignment]
    BaseMiddleware = object  # type: ignore[assignment]
    DefaultBotProperties = None  # type: ignore[assignment]
    ParseMode = None  # type: ignore[assignment]
    BotCommand = None  # type: ignore[assignment]
    TelegramObject = object  # type: ignore[assignment]
    Update = object  # type: ignore[assignment]

from common import (
    CONFIG,
    RATE_LIMITER,
    close_rpc,
    format_retry_after,
    get_rpc,
    safe_answer_cb,
)
from handlers import admin as h_admin
from handlers import clients as h_clients
from handlers import confirm as h_confirm
from handlers import menu as h_menu
from handlers import site as h_site
from handlers import start as h_start
from handlers import webapp as h_webapp
from i18n import (
    pick,
    reset_current_lang,
    resolve_event_lang,
    resolve_lang,
    set_current_lang,
    stale_menu_text,
)

LOG = logging.getLogger("govless.bot")


# ---------------------------------------------------------------------------
# Language + Rate-limit middleware
# ---------------------------------------------------------------------------


class LanguageMiddleware(BaseMiddleware):  # type: ignore[misc]
    """Populate i18n.CURRENT_LANG from saved prefs / Telegram locale / server .language."""

    async def __call__(
        self,
        handler: Callable[[TelegramObject, Dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: Dict[str, Any],
    ) -> Any:
        tok = set_current_lang(resolve_event_lang(event))
        try:
            return await handler(event, data)
        finally:
            reset_current_lang(tok)


class RateLimitMiddleware(BaseMiddleware):  # type: ignore[misc]
    """Apply per-user rate limits to messages and callback queries."""

    async def __call__(
        self,
        handler: Callable[[TelegramObject, Dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: Dict[str, Any],
    ) -> Any:
        user = getattr(event, "from_user", None)
        uid = getattr(user, "id", None) if user else None
        if uid is None:
            return await handler(event, data)

        is_callback = hasattr(event, "data")
        allowed, retry_after = RATE_LIMITER.check(
            uid, scope="callback" if is_callback else "message"
        )
        if allowed:
            return await handler(event, data)

        lang = resolve_event_lang(event)
        lang_tok = set_current_lang(lang)
        try:
            wait = format_retry_after(retry_after or 0)
            if is_callback:
                await safe_answer_cb(
                    event,
                    pick(
                        f"Слишком много нажатий. Повторите через {wait}.",
                        f"Too many taps. Try again in {wait}.",
                        lang=lang,
                    ),
                    show_alert=True,
                )
            elif hasattr(event, "answer"):
                await event.answer(  # type: ignore[attr-defined]
                    pick(
                        f"⏱ Слишком много запросов. Повторите через {wait}.",
                        f"⏱ Rate limit hit. Try again in {wait}.",
                        lang=lang,
                    )
                )
        except Exception as exc:  # noqa: BLE001
            LOG.debug("rate-limit reply failed: %s", exc)
        finally:
            reset_current_lang(lang_tok)
        return None


# ---------------------------------------------------------------------------
# Wiring
# ---------------------------------------------------------------------------


def build_dispatcher() -> "Dispatcher":
    """Construct the Dispatcher with all routers + middleware."""
    if Dispatcher is None:
        raise RuntimeError("aiogram not installed")
    dp = Dispatcher()
    dp.message.middleware(LanguageMiddleware())
    dp.callback_query.middleware(LanguageMiddleware())
    dp.message.middleware(RateLimitMiddleware())
    dp.callback_query.middleware(RateLimitMiddleware())

    # Order matters: confirm must be registered AFTER specific command/callback
    # handlers, because its catch-all message filter would otherwise eat them.
    dp.include_router(h_start.router)
    dp.include_router(h_admin.router)
    dp.include_router(h_menu.router)
    dp.include_router(h_clients.router)
    dp.include_router(h_site.router)
    dp.include_router(h_confirm.router)

    def _is_stale_menu_error(exc: Any) -> bool:
        if exc is None:
            return False
        msg = str(exc).lower()
        return (
            "message is too old" in msg
            or "message can't be edited" in msg
            or "message cannot be edited" in msg
            or "message to edit not found" in msg
            or "query is too old" in msg
            or (isinstance(exc, AttributeError) and "nonetype" in msg)
        )

    # Any handler error (esp. a stale >48h callback where call.message is None
    # -> AttributeError) must give the user feedback, not a silent spinner.
    async def _on_handler_error(event: Any) -> bool:
        exc = getattr(event, "exception", None)
        if exc is not None and "message is not modified" in str(exc).lower():
            LOG.debug("ignoring unmodified message edit error in dispatcher: %r", exc)
            return True
        upd = getattr(event, "update", None)
        cq = getattr(upd, "callback_query", None) if upd is not None else None
        if cq is not None:
            lang = resolve_event_lang(cq)
            err_text = (
                stale_menu_text(lang)
                if _is_stale_menu_error(exc)
                else pick(
                    "Не удалось выполнить действие. Попробуйте ещё раз или отправьте /start.",
                    "Something went wrong. Please try again or send /start.",
                    lang=lang,
                )
            )
            try:
                await safe_answer_cb(
                    cq,
                    err_text,
                    show_alert=True,
                )
            except Exception:
                pass
        else:
            msg_obj = getattr(upd, "message", None) if upd is not None else None
            if msg_obj is not None and callable(getattr(msg_obj, "answer", None)):
                lang = resolve_event_lang(msg_obj)
                try:
                    await msg_obj.answer(
                        pick(
                            "❌ Произошла внутренняя ошибка. Попробуйте ещё раз или отправьте /start.",
                            "❌ An internal error occurred. Please try again or send /start.",
                            lang=lang,
                        )
                    )
                except Exception:
                    pass
        LOG.warning("bot handler error: %r", exc)
        return True
    dp.errors.register(_on_handler_error)

    return dp


def _build_commands(lang: str) -> list:
    if BotCommand is None:
        return []
    ru = lang == "ru"
    return [
        BotCommand(command="start", description="Главное меню / статус" if ru else "Main menu / status"),
        BotCommand(command="menu", description="Открыть меню" if ru else "Open inline menu"),
        BotCommand(command="lang", description="Сменить язык (RU / EN)" if ru else "Switch language (RU / EN)"),
        BotCommand(command="admin", description="Привязать первого админа" if ru else "Claim first admin"),
        BotCommand(command="invite", description="Добавить админа по Telegram ID" if ru else "Invite an admin by tg_id"),
        BotCommand(command="audit", description="Журнал действий" if ru else "Show last audit entries"),
        BotCommand(command="addclient", description="Добавить клиента" if ru else "Add a client"),
        BotCommand(command="setlimit", description="Лимит трафика клиента" if ru else "Set client traffic limit"),
        BotCommand(command="setexpiry", description="Срок действия клиента" if ru else "Set client expiry"),
        BotCommand(command="tls", description="Режим TLS (Pro: 1.2-1.3 / 1.2 / 1.3)" if ru else "TLS mode (Pro: 1.2-1.3 / 1.2 / 1.3)"),
        BotCommand(command="site", description="Сайт-маскировка (Pro): статус / поиск" if ru else "Cover site template (Pro): status / search"),
        BotCommand(command="siteurl", description="Свой шаблон сайта из Git URL" if ru else "Deploy a custom site template from a git URL"),
        BotCommand(command="help", description="Справка" if ru else "Help"),
    ]


async def _set_default_commands(bot: "Bot") -> None:
    """Register global slash-command descriptions consistent with resolve_lang().

    * BOT_LANG=ru|en forces one language for every user, so every locale
      (default, en, ru/uk/be/kk) gets that language's descriptions.
    * Otherwise the default follows the server seed (.language) and RU/CIS
      Telegram clients get RU. On an RU server an EN Telegram client still
      sees RU menus, so no EN-specific list is registered (and a stale one
      from an earlier start is deleted).
    Per-user /lang choices are applied per chat via apply_chat_commands_for_user.
    """
    env_lang = os.environ.get("BOT_LANG", "").strip().lower()
    forced = env_lang if env_lang in ("ru", "en") else None
    default_lang = forced or ("ru" if resolve_lang() == "ru" else "en")
    try:
        await bot.set_my_commands(_build_commands(default_lang))
    except Exception as exc:  # noqa: BLE001
        LOG.warning("set_my_commands(default=%s) failed: %s", default_lang, exc)
    if default_lang == "ru" and forced is None:
        deleter = getattr(bot, "delete_my_commands", None)
        if callable(deleter):
            try:
                await deleter(language_code="en")
            except Exception as exc:  # noqa: BLE001
                LOG.warning("delete_my_commands(en) failed: %s", exc)
    else:
        try:
            await bot.set_my_commands(_build_commands(default_lang), language_code="en")
        except Exception as exc:  # noqa: BLE001
            LOG.warning("set_my_commands(en) failed: %s", exc)
    cis_cmds = _build_commands(forced or "ru")
    for lc in ("ru", "uk", "be", "kk"):
        try:
            await bot.set_my_commands(cis_cmds, language_code=lc)
        except Exception as exc:  # noqa: BLE001
            LOG.warning("set_my_commands(%s) failed: %s", lc, exc)


async def _load_persisted_admins() -> None:
    try:
        admins = await get_rpc().call("admin.list", {})
    except Exception as exc:  # noqa: BLE001
        LOG.warning("admin.list preload failed: %s", exc)
        return
    loaded: set[int] = set(CONFIG.admin_ids)
    if isinstance(admins, list):
        for admin_id in admins:
            try:
                loaded.add(int(admin_id))
            except (TypeError, ValueError):
                LOG.warning("ignoring non-int persisted admin id: %r", admin_id)
    CONFIG.reload_admins(loaded)


# ---------------------------------------------------------------------------
# Entrypoint
# ---------------------------------------------------------------------------


async def _async_main() -> int:
    if not CONFIG.bot_token:
        sys.stderr.write(
            "BOT_TOKEN not set in /etc/govless/bot.env — create a bot via "
            "@BotFather and paste the token, then "
            "`systemctl restart govless-bot`.\n"
        )
        return 2

    if Bot is None or Dispatcher is None:
        sys.stderr.write(
            f"aiogram is not installed in {sys.executable} (broken or mismatched venv after OS Python upgrade). "
            "Run `govless` in SSH to rebuild /opt/govless/venv automatically.\n"
        )
        return 3

    default_props = (
        DefaultBotProperties(parse_mode=ParseMode.HTML)
        if DefaultBotProperties is not None
        else None
    )
    _egress_proxy = getattr(CONFIG, "bot_proxy", "")
    _session = None
    if _egress_proxy:
        try:
            from aiogram.client.session.aiohttp import AiohttpSession
            _session = AiohttpSession(proxy=_egress_proxy)
            LOG.info("bot egress via proxy %s", _egress_proxy)
        except Exception as _e:
            LOG.warning("egress proxy init failed (%s); using direct connection", _e)
    bot = Bot(token=CONFIG.bot_token, session=_session, default=default_props)
    dp = build_dispatcher()

    await _load_persisted_admins()
    await _set_default_commands(bot)
    await h_webapp.apply_menu_buttons_once(bot)

    watcher_task = asyncio.create_task(h_webapp.tunnel_watcher(bot))
    notify_task = asyncio.create_task(h_webapp.notify_watcher(bot))

    LOG.info("goVLESS bot starting polling. admins=%s", sorted(CONFIG.admin_ids))
    try:
        await dp.start_polling(bot)
    finally:
        for _t in (watcher_task, notify_task):
            _t.cancel()
            try:
                await _t
            except (asyncio.CancelledError, Exception):  # noqa: BLE001
                pass
        try:
            await bot.session.close()
        except Exception:  # noqa: BLE001
            pass
        await close_rpc()

    return 0


def main() -> int:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    try:
        return asyncio.run(_async_main())
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
