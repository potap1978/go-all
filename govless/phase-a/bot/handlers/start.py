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
from aiogram.types import Message

from common import CONFIG, get_rpc, is_admin, refresh_admins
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

    if is_admin(uid):
        await h_webapp.apply_menu_buttons_once(bot, target_admins={uid})
        await render_main_menu(message)
        return

    # Not an admin. Check if any admin exists.
    admins: list = []
    try:
        admins = await get_rpc().call("admin.list", {})
        if not isinstance(admins, list):
            admins = []
    except (RpcError, RpcTransportError) as exc:
        LOG.warning("admin.list failed: %s", exc)

    if str(uid) in {str(admin_id) for admin_id in admins}:
        CONFIG.admin_ids.add(uid)
        await h_webapp.apply_menu_buttons_once(bot, target_admins={uid})
        await render_main_menu(message)
        return

    if not admins and not CONFIG.admin_ids:
        await message.answer(
            "This bot is not linked to an admin yet.\n"
            "Run the one-time command from the installer:\n"
            "<code>/admin &lt;ADMIN_CLAIM_TOKEN&gt;</code>\n\n"
            f"Your Telegram ID: <code>{uid}</code>",
            parse_mode="HTML",
        )
    else:
        await message.answer(
            "You are not authorized to use this bot.\n"
            "Ask an existing admin to run <code>/invite</code> with your "
            f"Telegram ID: <code>{uid}</code>",
            parse_mode="HTML",
        )


@router.message(Command("help"))
async def cmd_help(message: Message) -> None:
    user = message.from_user
    uid = user.id if user is not None else None
    if not is_admin(uid) and uid is not None:
        await refresh_admins(force=True)
    if not is_admin(uid):
        await message.answer(
            "<b>goVLESS bot</b>\n"
            "/start — check access status and your Telegram ID\n"
            "/help — this message\n",
            parse_mode="HTML",
        )
        return
    text = (
        "<b>goVLESS bot commands</b>\n"
        "/start — main menu (admins) or status (others)\n"
        "/admin &lt;token&gt; — claim the first admin slot\n"
        "/invite &lt;tg_id&gt; — add another admin (admins only)\n"
        "/audit [N] — last N audit entries (default 20)\n"
        "/addclient name [traffic_gb] [days] — add a VPN client\n"
        "/setlimit client traffic_gb — set traffic limit\n"
        "/setexpiry client days — set expiry from today\n"
        "/tls — TLS mode (Pro: 1.2–1.3 / 1.2 / 1.3)\n"
        "/site [word] — cover site template (Pro): status or search\n"
        "/siteurl &lt;https url&gt; — deploy a custom site template from a git repo\n"
        "/help — this message\n"
    )
    await message.answer(text, parse_mode="HTML")
