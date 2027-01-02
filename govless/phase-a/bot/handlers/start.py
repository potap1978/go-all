# goVLESS — Copyright (c) 2025-2026 potap1978. All rights reserved.
# Licensed under the goVLESS Source-Available License (see the LICENSE file).
# Redistribution, mirroring, or republishing in any form — whole or partial,
# modified or not — is prohibited without prior written permission.

"""
/start command and /help command.

If user is admin: render main menu.
If user is not admin and no admin claimed yet: instructions to use /admin <token>.
Otherwise: tell the user to ask an admin to /invite them.
"""

from __future__ import annotations

import logging

from aiogram import Bot, Router
from aiogram.filters import Command, CommandStart
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, Message

from common import CONFIG, get_rpc, is_admin, refresh_admins
from i18n import (
    apply_chat_commands_for_user,
    pick,
    reset_current_lang,
    resolve_event_lang,
    set_current_lang,
)
from rpc import RpcError, RpcTransportError

from handlers import webapp as h_webapp
from handlers.menu import render_main_menu

LOG = logging.getLogger(__name__)

router = Router(name="start")


@router.message(CommandStart())
async def cmd_start(message: Message, bot: Bot) -> None:
    user = message.from_user
    if user is None:
        return
    uid = user.id
    lang = resolve_event_lang(message)
    lang_tok = set_current_lang(lang)
    try:
        if is_admin(uid):
            await h_webapp.apply_menu_buttons_once(bot, target_admins={uid})
            await apply_chat_commands_for_user(bot, uid, lang)
            await render_main_menu(message)
            return

        # Not an admin. Check if any admin exists.
        admins: list = []
        rpc_failed = False
        try:
            admins = await get_rpc().call("admin.list", {})
            if not isinstance(admins, list):
                admins = []
        except (RpcError, RpcTransportError) as exc:
            rpc_failed = True
            LOG.warning("admin.list failed: %s", exc)

        if str(uid) in {str(admin_id) for admin_id in admins}:
            CONFIG.admin_ids.add(uid)
            await h_webapp.apply_menu_buttons_once(bot, target_admins={uid})
            await apply_chat_commands_for_user(bot, uid, lang)
            await render_main_menu(message)
            return

        if rpc_failed and not CONFIG.admin_ids:
            await message.answer(
                pick(
                    "⚠️ Служба управления временно недоступна, не удалось проверить статус доступа.\n"
                    "Повторите <code>/start</code> через несколько секунд.",
                    "⚠️ The control service is temporarily unavailable; access status could not be checked.\n"
                    "Please try <code>/start</code> again in a few seconds.",
                ),
                parse_mode="HTML",
            )
            return

        if not admins and not CONFIG.admin_ids:
            await message.answer(
                pick(
                    "Бот ещё не привязан к администратору.\n"
                    "Отправьте одноразовую команду из установщика:\n"
                    "<code>/admin &lt;ADMIN_CLAIM_TOKEN&gt;</code>\n\n"
                    f"Ваш Telegram ID: <code>{uid}</code>",
                    "This bot is not linked to an admin yet.\n"
                    "Run the one-time command from the installer:\n"
                    "<code>/admin &lt;ADMIN_CLAIM_TOKEN&gt;</code>\n\n"
                    f"Your Telegram ID: <code>{uid}</code>",
                ),
                parse_mode="HTML",
            )
        else:
            await message.answer(
                pick(
                    "У вас нет доступа к этому боту.\n"
                    "Попросите администратора выполнить:\n"
                    f"<code>/invite {uid}</code>\n\n"
                    f"Ваш Telegram ID: <code>{uid}</code>",
                    "You are not authorized to use this bot.\n"
                    "Ask an existing admin to run:\n"
                    f"<code>/invite {uid}</code>\n\n"
                    f"Your Telegram ID: <code>{uid}</code>",
                ),
                parse_mode="HTML",
            )
    finally:
        reset_current_lang(lang_tok)


@router.message(Command("help"))
async def cmd_help(message: Message) -> None:
    user = message.from_user
    uid = user.id if user is not None else None
    lang_tok = set_current_lang(resolve_event_lang(message))
    try:
        if not is_admin(uid) and uid is not None:
            await refresh_admins(force=True)
        if not is_admin(uid):
            await message.answer(
                pick(
                    "<b>Бот goVLESS</b>\n"
                    "/start — проверить статус доступа и свой Telegram ID\n"
                    "/help — эта справка\n",
                    "<b>goVLESS bot</b>\n"
                    "/start — check access status and your Telegram ID\n"
                    "/help — this message\n",
                ),
                parse_mode="HTML",
            )
            return
        text = pick(
            "<b>Команды бота goVLESS</b>\n"
            "/start — главное меню (админы) или статус (остальные)\n"
            "/menu — открыть меню\n"
            "/lang [ru|en] — переключить язык бота\n"
            "/admin &lt;токен&gt; — привязать первого администратора\n"
            "/invite &lt;tg_id&gt; — добавить ещё одного админа (только админы)\n"
            "/audit [N] — последние N записей журнала (по умолчанию 20)\n"
            "/addclient имя [лимит_ГБ] [дни] — добавить VPN-клиента\n"
            "/setlimit клиент лимит_ГБ — задать лимит трафика\n"
            "/setexpiry клиент дни — задать срок действия от сегодня\n"
            "/tls — режим TLS (Pro: 1.2–1.3 / 1.2 / 1.3)\n"
            "/site [слово] — сайт-маскировка (Pro): статус или поиск\n"
            "/siteurl &lt;https url&gt; — поставить свой шаблон сайта из git-репозитория\n"
            "/help — эта справка\n",
            "<b>goVLESS bot commands</b>\n"
            "/start — main menu (admins) or status (others)\n"
            "/menu — open inline menu\n"
            "/lang [ru|en] — switch bot language\n"
            "/admin &lt;token&gt; — claim the first admin slot\n"
            "/invite &lt;tg_id&gt; — add another admin (admins only)\n"
            "/audit [N] — last N audit entries (default 20)\n"
            "/addclient name [traffic_gb] [days] — add a VPN client\n"
            "/setlimit client traffic_gb — set traffic limit\n"
            "/setexpiry client days — set expiry from today\n"
            "/tls — TLS mode (Pro: 1.2–1.3 / 1.2 / 1.3)\n"
            "/site [word] — cover site template (Pro): status or search\n"
            "/siteurl &lt;https url&gt; — deploy a custom site template from a git repo\n"
            "/help — this message\n",
        )
        help_kb = InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    InlineKeyboardButton(
                        text=pick("🏠 Главное меню", "🏠 Main menu"),
                        callback_data="m:main",
                    )
                ]
            ]
        )
        await message.answer(text, parse_mode="HTML", reply_markup=help_kb)
    finally:
        reset_current_lang(lang_tok)
