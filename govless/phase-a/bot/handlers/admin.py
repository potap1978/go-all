# goVLESS — Copyright (c) 2025-2026 potap1978. All rights reserved.
# Licensed under the goVLESS Source-Available License (see the LICENSE file).
# Redistribution, mirroring, or republishing in any form — whole or partial,
# modified or not — is prohibited without prior written permission.

"""
Admin-related commands: /admin <token>, /invite <tg_id>, /audit [N].
"""

from __future__ import annotations

import html
import logging
import re
import time
from datetime import datetime, timezone
from typing import Any

from aiogram import Bot, Router
from aiogram.filters import Command, CommandObject
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, Message

from common import CONFIG, admin_only, clamp_html_escaped, get_rpc, is_admin
from handlers import webapp as h_webapp
from i18n import (
    pick,
    plural_en,
    plural_ru,
    reset_current_lang,
    resolve_event_lang,
    set_current_lang,
)
from rpc import RpcError, RpcTransportError

LOG = logging.getLogger(__name__)

router = Router(name="admin")

MAX_TG_ID = 9223372036854775807
TG_ID_RE = re.compile(r"^[1-9]\d{0,18}$")


def _fmt_audit_ts(ts: Any) -> str:
    if isinstance(ts, (int, float)):
        try:
            return datetime.fromtimestamp(ts, tz=timezone.utc).strftime(
                "%Y-%m-%d %H:%M:%S UTC"
            )
        except (ValueError, OverflowError, OSError):
            return str(ts)
    return "?" if ts is None else str(ts)


def _main_nav_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text=pick("🏠 Главное меню", "🏠 Main menu"),
                    callback_data="m:main",
                )
            ]
        ]
    )


@router.message(Command("admin"))
async def cmd_admin_claim(message: Message, command: CommandObject, bot: Bot) -> None:
    user = message.from_user
    if user is None:
        return
    lang_tok = set_current_lang(resolve_event_lang(message))
    try:
        token = (command.args or "").strip()
        if not token:
            await message.answer(
                pick(
                    "Использование: <code>/admin &lt;токен&gt;</code>",
                    "Usage: <code>/admin &lt;token&gt;</code>",
                ),
                parse_mode="HTML",
            )
            return
        try:
            await get_rpc().call(
                "admin.claim",
                {"token": token, "tg_id": user.id},
            )
        except RpcError as exc:
            if exc.code == 409:
                await message.answer(
                    pick("Администратор уже привязан.", "Admin is already claimed.")
                )
            elif exc.code in (401, 403):
                await message.answer(
                    pick("Неверный токен привязки.", "Invalid claim token.")
                )
            else:
                await message.answer(
                    pick(
                        f"Ошибка привязки: {clamp_html_escaped(exc.message, 500)}",
                        f"Claim failed: {clamp_html_escaped(exc.message, 500)}",
                    ),
                    parse_mode="HTML",
                )
            return
        except RpcTransportError as exc:
            await message.answer(
                pick(
                    f"govlessctl недоступен: {clamp_html_escaped(exc, 500)}",
                    f"govlessctl unreachable: {clamp_html_escaped(exc, 500)}",
                ),
                parse_mode="HTML",
            )
            return

        CONFIG.admin_ids.add(user.id)
        await h_webapp.apply_menu_buttons_once(bot)
        await message.answer(
            pick(
                "✅ Вы назначены главным администратором. Откройте меню или отправьте /start.",
                "✅ You are now the primary admin. Open the menu or send /start.",
            ),
            reply_markup=_main_nav_kb(),
        )
    finally:
        reset_current_lang(lang_tok)


@router.message(Command("invite"))
@admin_only
async def cmd_invite(message: Message, command: CommandObject, bot: Bot) -> None:
    arg = (command.args or "").strip()
    if not arg:
        await message.answer(
            pick(
                "Использование: <code>/invite &lt;tg_id&gt;</code>",
                "Usage: <code>/invite &lt;tg_id&gt;</code>",
            ),
            parse_mode="HTML",
        )
        return
    tok = arg.split()[0]
    if not TG_ID_RE.match(tok):
        await message.answer(
            pick(
                f"tg_id должен быть положительным целым числом от 1 до {MAX_TG_ID}.",
                f"tg_id must be a positive integer between 1 and {MAX_TG_ID}.",
            )
        )
        return
    new_id = int(tok)
    if new_id < 1 or new_id > MAX_TG_ID:
        await message.answer(
            pick(
                f"tg_id должен быть положительным целым числом от 1 до {MAX_TG_ID}.",
                f"tg_id must be a positive integer between 1 and {MAX_TG_ID}.",
            )
        )
        return
    try:
        res = await get_rpc().call("admin.invite", {"tg_id": new_id})
    except RpcError as exc:
        await message.answer(
            pick(
                f"Ошибка приглашения: {clamp_html_escaped(exc.message, 500)}",
                f"Invite failed: {clamp_html_escaped(exc.message, 500)}",
            ),
            parse_mode="HTML",
        )
        return
    except RpcTransportError as exc:
        await message.answer(
            pick(
                f"govlessctl недоступен: {clamp_html_escaped(exc, 500)}",
                f"govlessctl unreachable: {clamp_html_escaped(exc, 500)}",
            ),
            parse_mode="HTML",
        )
        return

    CONFIG.admin_ids.add(new_id)
    await h_webapp.apply_menu_buttons_once(bot)
    invite_kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text=pick("🤖 Админы бота", "🤖 Bot admins"),
                    callback_data="m:adm",
                ),
                InlineKeyboardButton(
                    text=pick("🏠 Главное меню", "🏠 Main menu"),
                    callback_data="m:main",
                ),
            ]
        ]
    )
    if isinstance(res, dict) and res.get("added") is False:
        await message.answer(
            pick(
                f"ℹ️ Пользователь <code>{new_id}</code> уже является администратором.",
                f"ℹ️ User <code>{new_id}</code> is already an admin.",
            ),
            parse_mode="HTML",
            reply_markup=invite_kb,
        )
    else:
        await message.answer(
            pick(
                f"✅ Администратор <code>{new_id}</code> добавлен.",
                f"✅ Admin <code>{new_id}</code> added.",
            ),
            parse_mode="HTML",
            reply_markup=invite_kb,
        )


@router.message(Command("audit"))
@admin_only
async def cmd_audit(message: Message, command: CommandObject) -> None:
    raw = (command.args or "").strip()
    limit = 20
    if raw:
        try:
            limit = max(1, min(200, int(raw.split()[0])))
        except ValueError:
            await message.answer(
                pick(
                    "Использование: <code>/audit [N]</code>",
                    "Usage: <code>/audit [N]</code>",
                ),
                parse_mode="HTML",
            )
            return
    try:
        rows = await get_rpc().call("audit.tail", {"limit": limit})
    except RpcError as exc:
        await message.answer(
            pick(
                f"Ошибка журнала: {clamp_html_escaped(exc.message, 500)}",
                f"Audit failed: {clamp_html_escaped(exc.message, 500)}",
            ),
            parse_mode="HTML",
        )
        return
    except RpcTransportError as exc:
        await message.answer(
            pick(
                f"govlessctl недоступен: {clamp_html_escaped(exc, 500)}",
                f"govlessctl unreachable: {clamp_html_escaped(exc, 500)}",
            ),
            parse_mode="HTML",
        )
        return

    audit_kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text=pick("📜 Открыть в меню", "📜 Open in menu"),
                    callback_data="sys:audit",
                ),
                InlineKeyboardButton(
                    text=pick("🏠 Главное меню", "🏠 Main menu"),
                    callback_data="m:main",
                ),
            ]
        ]
    )
    if not rows:
        await message.answer(
            pick("Записей в журнале пока нет.", "No audit entries."),
            reply_markup=audit_kb,
        )
        return

    n_rows = len(rows)
    lines = [
        pick(
            f"<b>Журнал действий ({n_rows} {plural_ru(n_rows, 'запись', 'записи', 'записей')})</b>",
            f"<b>Last {n_rows} audit {plural_en(n_rows, 'entry', 'entries')}</b>",
        )
    ]
    for row in rows:
        when = _fmt_audit_ts(row.get("ts"))
        admin_tg = html.escape(str(row.get("admin_tg", "?"))[:64])
        action = html.escape(str(row.get("action", "?"))[:120])
        raw_target = str(row.get("target") or "")
        if len(raw_target) > 300:
            raw_target = raw_target[:297] + "..."
        target = html.escape(raw_target)
        lines.append(f"<code>{when}</code> tg={admin_tg} {action} {target}")
    # Telegram limit 4096 chars; chunk by whole lines so HTML tags/entities never tear.
    chunks: list[str] = []
    cur_lines: list[str] = []
    cur_len = 0
    for line in lines:
        add_len = len(line) + (1 if cur_lines else 0)
        if cur_lines and cur_len + add_len > 3900:
            chunks.append("\n".join(cur_lines))
            cur_lines = [line]
            cur_len = len(line)
        else:
            cur_lines.append(line)
            cur_len += add_len
    if cur_lines:
        chunks.append("\n".join(cur_lines))
    last_idx = len(chunks) - 1
    for idx, chunk in enumerate(chunks):
        if idx == last_idx:
            await message.answer(chunk, parse_mode="HTML", reply_markup=audit_kb)
        else:
            await message.answer(chunk, parse_mode="HTML")


_ = time  # silence unused-import if optimizer ever drops it
