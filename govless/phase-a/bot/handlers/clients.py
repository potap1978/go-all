# goVLESS — Copyright (c) 2025-2026 potap1978. All rights reserved.
# Licensed under the goVLESS Source-Available License (see the LICENSE file).
# Redistribution, mirroring, or republishing in any form — whole or partial,
# modified or not — is prohibited without prior written permission.

"""
Clients section: list view, card view, CRUD callbacks.

Callback-data scheme (compact, each ≤ 64 bytes):
  m:cli                   → list (page 0)
  cl:l:<page>             → list page N
  cl:noop                 → no-op pagination indicator
  cl:c:<uuid>[:<page>]    → open client card (remembering list page)
  cl:en:<uuid>[:<page>]   → enable client
  cl:dis:<uuid>[:<page>]  → disable client (server may demand confirm)
  cl:sub:<uuid>[:<page>]  → show sub URL (Pro only)
  cl:qr:<uuid>[:<page>]   → show subscription QR (Pro only)
  cl:link:<uuid>[:<page>] → send VLESS link as copyable text
  cl:qrv:<uuid>[:<page>]  → show direct VLESS QR
  cl:add                  → show add-client command help
  cl:edit:<uuid>[:<page>] → show edit commands for a client
  cl:rst:<uuid>[:<page>]  → reset traffic (destructive — typed confirm)
  cl:del:<uuid>[:<page>]  → delete client (destructive — typed confirm)
  cl:rot:<uuid>[:<page>]  → rotate subscription (destructive — typed confirm)

We resolve UUIDs against a freshly fetched client.list every time (stateless).
"""

from __future__ import annotations

import asyncio
import html
import logging
import shutil
import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

from aiogram import F, Router
from aiogram.filters import Command, CommandObject
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
)
try:
    from aiogram.types import BufferedInputFile
except Exception:  # noqa: BLE001 — lightweight test stubs omit BufferedInputFile
    BufferedInputFile = None  # type: ignore[assignment]

from common import admin_only, clamp_html_escaped, get_rpc, safe_answer_cb, safe_edit_text
from i18n import pick, plural_en, plural_ru, stale_menu_text
from rpc import RpcError, RpcTransportError

from handlers.confirm import ACTIONS, start_confirm

LOG = logging.getLogger(__name__)

router = Router(name="clients")

PAGE_SIZE = 8
MAX_EXPIRY_DAYS = 36500
MAX_TRAFFIC_GIB = 2**32


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _short(uuid: str) -> str:
    return uuid.replace("-", "")[:8]


def _uuid_key(uuid: str) -> str:
    return uuid.replace("-", "").lower()


def _esc(value: Any) -> str:
    return html.escape("" if value is None else str(value))


def _code(value: Any) -> str:
    return f"<code>{_esc(value)}</code>"


def _alert_text(prefix: str, exc: Exception) -> str:
    text = f"{prefix}: {exc}"
    return text if len(text) <= 190 else text[:187] + "..."


async def _fetch_clients() -> List[Dict[str, Any]]:
    res = await get_rpc().call("client.list", {})
    return res if isinstance(res, list) else []


async def _resolve(identifier: str) -> Optional[Dict[str, Any]]:
    ident = identifier.replace("-", "").lower()
    for c in await _fetch_clients():
        if _uuid_key(c.get("uuid", "")) == ident:
            return c
    return None


async def _resolve_identifier(identifier: str) -> Optional[Dict[str, Any]]:
    ident = identifier.strip()
    if not ident:
        return None
    clients_list = await _fetch_clients()
    # 1. Exact client name match FIRST so short names like "cafe" or "a1" are
    # never hijacked by an earlier client's UUID prefix (CTL-10).
    for c in clients_list:
        if str(c.get("name", "")) == ident:
            return c
    ci_matches = [c for c in clients_list if str(c.get("name", "")).lower() == ident.lower()]
    if len(ci_matches) == 1:
        return ci_matches[0]

    # 2. Exact full UUID match.
    norm = ident.replace("-", "").lower()
    for c in clients_list:
        if _uuid_key(c.get("uuid", "")) == norm:
            return c

    # 3. Unique UUID prefix match (min 4 hex chars).
    if len(norm) >= 4 and all(ch in "0123456789abcdef" for ch in norm):
        pref_matches = [c for c in clients_list if _uuid_key(c.get("uuid", "")).startswith(norm)]
        if len(pref_matches) == 1:
            return pref_matches[0]
    return None


async def _resolve_for_message(message: Message, identifier: str, usage: str) -> Optional[Dict[str, Any]]:
    try:
        client = await _resolve_identifier(identifier)
    except RpcError as exc:
        await message.answer(
            pick(
                f"Не удалось получить список клиентов: {clamp_html_escaped(exc.message, 500)}\n\n{usage}",
                f"Could not fetch clients: {clamp_html_escaped(exc.message, 500)}\n\n{usage}",
            ),
            parse_mode="HTML",
            reply_markup=_back_to_list_kb(),
        )
        return None
    except RpcTransportError as exc:
        await message.answer(
            pick(
                f"govlessctl недоступен: <code>{clamp_html_escaped(exc, 500)}</code>",
                f"govlessctl unreachable: <code>{clamp_html_escaped(exc, 500)}</code>",
            ),
            parse_mode="HTML",
            reply_markup=_back_to_list_kb(),
        )
        return None
    if client is None:
        shown_ident = identifier if len(identifier) <= 64 else identifier[:64] + "…"
        await message.answer(
            pick(
                f"Клиент не найден: <code>{clamp_html_escaped(shown_ident, 256)}</code>\n\n{usage}",
                f"Client not found: <code>{clamp_html_escaped(shown_ident, 256)}</code>\n\n{usage}",
            ),
            parse_mode="HTML",
            reply_markup=_back_to_list_kb(),
        )
    return client


async def _resolve_for_callback(call: CallbackQuery, identifier: str, *, prefix: str = "Client") -> Optional[Dict[str, Any]]:
    try:
        client = await _resolve(identifier)
    except (RpcError, RpcTransportError) as exc:
        await safe_answer_cb(
            call,
            _alert_text(
                pick(f"{prefix}: ошибка поиска", f"{prefix} lookup failed"),
                exc,
            ),
            show_alert=True,
        )
        return None
    if client is None:
        await safe_answer_cb(
            call,
            pick("Клиент не найден.", "Client not found."),
            show_alert=True,
        )
    return client


def _back_to_list_kb(page: int = 0) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text=pick("« Клиенты", "« Clients"), callback_data=f"cl:l:{page}"),
                InlineKeyboardButton(text=pick("🏠 Главное меню", "🏠 Main menu"), callback_data="m:back"),
            ]
        ]
    )


def _client_nav_kb(uuid: str, page: int = 0) -> InlineKeyboardMarkup:
    key = _uuid_key(uuid)
    rows: List[List[InlineKeyboardButton]] = []
    if key:
        rows.append(
            [
                InlineKeyboardButton(
                    text=pick("👤 Открыть карточку", "👤 Open card"),
                    callback_data=f"cl:c:{key}:{page}",
                ),
                InlineKeyboardButton(
                    text=pick("« Клиенты", "« Clients"),
                    callback_data=f"cl:l:{page}",
                ),
            ]
        )
        rows.append(
            [
                InlineKeyboardButton(
                    text=pick("🏠 Главное меню", "🏠 Main menu"),
                    callback_data="m:back",
                )
            ]
        )
    else:
        rows.append(
            [
                InlineKeyboardButton(text=pick("« Клиенты", "« Clients"), callback_data=f"cl:l:{page}"),
                InlineKeyboardButton(text=pick("🏠 Главное меню", "🏠 Main menu"), callback_data="m:back"),
            ]
        )
    return InlineKeyboardMarkup(inline_keyboard=rows)


def _client_row_text(c: Dict[str, Any]) -> str:
    if not c.get("enabled"):
        state = "⏸"
    elif c.get("online"):
        state = "🟢"
    else:
        state = "✅"
    name = str(c.get("name") or "?")
    shown_name = name if len(name) <= 24 else name[:23] + "…"
    used = _fmt_bytes(c.get("traffic_used"))
    limit_raw = c.get("traffic_limit")
    limit = "∞" if not limit_raw else _fmt_bytes(limit_raw)
    return f"{state} {shown_name} · {used} / {limit}"


def _clamp_page(total: int, page: int) -> int:
    max_page = max(0, (max(0, total) - 1) // PAGE_SIZE)
    return max(0, min(page, max_page))


def _list_kb(clients: List[Dict[str, Any]], page: int) -> InlineKeyboardMarkup:
    total = len(clients)
    page = _clamp_page(total, page)
    pages = max(1, (total + PAGE_SIZE - 1) // PAGE_SIZE)
    rows: List[List[InlineKeyboardButton]] = [
        [
            InlineKeyboardButton(text=pick("➕ Добавить клиента", "➕ Add client"), callback_data="cl:add"),
            InlineKeyboardButton(text=pick("🔄 Обновить", "🔄 Refresh"), callback_data=f"cl:l:{page}"),
        ]
    ]
    start = page * PAGE_SIZE
    end = start + PAGE_SIZE
    chunk = clients[start:end]
    for c in chunk:
        key = _uuid_key(c.get("uuid", ""))
        rows.append(
            [
                InlineKeyboardButton(
                    text=_client_row_text(c),
                    callback_data=f"cl:c:{key}:{page}",
                )
            ]
        )
    if pages > 1:
        nav: List[InlineKeyboardButton] = []
        if page > 0:
            nav.append(
                InlineKeyboardButton(text=pick("« Назад", "« Prev"), callback_data=f"cl:l:{page - 1}")
            )
        nav.append(
            InlineKeyboardButton(text=f"{page + 1}/{pages}", callback_data="cl:noop")
        )
        if end < total:
            nav.append(
                InlineKeyboardButton(text=pick("Дальше »", "Next »"), callback_data=f"cl:l:{page + 1}")
            )
        rows.append(nav)
    rows.append([InlineKeyboardButton(text=pick("🏠 Главное меню", "🏠 Main menu"), callback_data="m:back")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def _card_kb(client: Dict[str, Any], page: int = 0) -> InlineKeyboardMarkup:
    key = _uuid_key(client.get("uuid", ""))
    is_enabled = bool(client.get("enabled"))
    sub_url = client.get("sub_url")
    rows: List[List[InlineKeyboardButton]] = []
    if sub_url:
        rows.append(
            [
                InlineKeyboardButton(
                    text=pick("🔗 Ссылка подписки", "🔗 Subscription URL"),
                    callback_data=f"cl:sub:{key}:{page}",
                ),
                InlineKeyboardButton(
                    text=pick("🔳 QR подписки", "🔳 Subscription QR"),
                    callback_data=f"cl:qr:{key}:{page}",
                ),
            ]
        )
        rows.append(
            [
                InlineKeyboardButton(
                    text=pick("♻️ Ротировать подписку", "♻️ Rotate sub"),
                    callback_data=f"cl:rot:{key}:{page}",
                )
            ]
        )
    if client.get("link"):
        rows.append(
            [
                InlineKeyboardButton(
                    text=pick("🔗 Отправить VLESS-ключ", "🔗 Send VLESS link"),
                    callback_data=f"cl:link:{key}:{page}",
                ),
                InlineKeyboardButton(
                    text="🔳 VLESS QR",
                    callback_data=f"cl:qrv:{key}:{page}",
                ),
            ]
        )
    toggle_text = (
        pick("⏸ Отключить", "⏸ Disable")
        if is_enabled
        else pick("▶️ Включить", "▶️ Enable")
    )
    toggle_cb = f"cl:dis:{key}:{page}" if is_enabled else f"cl:en:{key}:{page}"
    rows.append(
        [
            InlineKeyboardButton(text=toggle_text, callback_data=toggle_cb),
            InlineKeyboardButton(
                text=pick("✏️ Лимит / срок", "✏️ Limit / expiry"),
                callback_data=f"cl:edit:{key}:{page}",
            ),
        ]
    )
    rows.append(
        [
            InlineKeyboardButton(
                text=pick("🧹 Сбросить трафик", "🧹 Reset traffic"),
                callback_data=f"cl:rst:{key}:{page}",
            ),
            InlineKeyboardButton(
                text=pick("🗑 Удалить", "🗑 Delete"),
                callback_data=f"cl:del:{key}:{page}",
            ),
        ]
    )
    rows.append(
        [
            InlineKeyboardButton(text=pick("« Клиенты", "« Clients"), callback_data=f"cl:l:{page}"),
            InlineKeyboardButton(text=pick("🏠 Главное меню", "🏠 Main menu"), callback_data="m:back"),
        ]
    )
    return InlineKeyboardMarkup(inline_keyboard=rows)


def _fmt_bytes(n: Optional[int]) -> str:
    if n is None:
        return "?"
    try:
        n = int(n)
    except (TypeError, ValueError):
        return str(n)
    if n <= 0:
        return "0 B"
    units = ["B", "KiB", "MiB", "GiB", "TiB"]
    i = 0
    f = float(n)
    while f >= 1024 and i < len(units) - 1:
        f /= 1024
        i += 1
    return f"{f:.2f} {units[i]}"


def _fmt_expiry(ts: Any) -> str:
    try:
        value = int(ts or 0)
    except (TypeError, ValueError, OverflowError):
        return str(ts)
    if value == 0:
        return "—"
    if value < 0:
        days = abs(value) // 86400
        if days >= 1:
            return pick(
                f"{days} дн. после первого подключения",
                f"{days}d after first use",
            )
        hours = max(1, abs(value) // 3600)
        return pick(
            f"{hours} ч после первого подключения",
            f"{hours}h after first use",
        )
    try:
        return datetime.fromtimestamp(value, timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    except (ValueError, OverflowError, OSError):
        return "—"


def _card_text(c: Dict[str, Any]) -> str:
    on = (
        pick("включён", "enabled")
        if c.get("enabled")
        else pick("отключён", "disabled")
    )
    live = (
        pick("онлайн", "online")
        if c.get("online")
        else pick("офлайн", "offline")
    )
    used = _fmt_bytes(c.get("traffic_used"))
    limit_raw = c.get("traffic_limit")
    limit = "∞" if not limit_raw else _fmt_bytes(limit_raw)
    expiry = _fmt_expiry(c.get("expiry_ts"))
    flow = c.get("flow") or "—"
    sub_line = (
        pick(
            f"Подписка: {_code('доступна')}\n",
            f"Subscription: {_code('available')}\n",
        )
        if c.get("sub_url")
        else ""
    )
    return pick(
        f"<b>{_esc(c.get('name', '?'))}</b>\n"
        f"Статус: {_code(on)} · {_code(live)}\n"
        f"Трафик: {_code(used)} / {_code(limit)}\n"
        f"Срок: {_code(expiry)}\n"
        f"{sub_line}"
        f"Flow: {_code(flow)}\n"
        f"UUID: {_code(c.get('uuid', '?'))}",
        f"<b>{_esc(c.get('name', '?'))}</b>\n"
        f"State: {_code(on)} · {_code(live)}\n"
        f"Traffic: {_code(used)} / {_code(limit)}\n"
        f"Expiry: {_code(expiry)}\n"
        f"{sub_line}"
        f"Flow: {_code(flow)}\n"
        f"UUID: {_code(c.get('uuid', '?'))}",
    )


def _add_help_text() -> str:
    return pick(
        "<b>Добавить клиента</b>\n"
        "Отправьте команду в формате:\n"
        "<code>/addclient имя [лимит_ГБ] [дни]</code>\n\n"
        "Примеры:\n"
        "<code>/addclient alice</code>\n"
        "<code>/addclient alice 50</code>\n"
        "<code>/addclient alice 50 30</code>\n\n"
        "В имени допустимы буквы, цифры, точка, дефис, подчёркивание, @, +.",
        "<b>Add client</b>\n"
        "Send a command in this format:\n"
        "<code>/addclient name [traffic_gb] [days]</code>\n\n"
        "Examples:\n"
        "<code>/addclient alice</code>\n"
        "<code>/addclient alice 50</code>\n"
        "<code>/addclient alice 50 30</code>\n\n"
        "Name may contain letters, numbers, dot, dash, underscore, @, +.",
    )


def _edit_help_text(client: Dict[str, Any]) -> str:
    short = _short(client.get("uuid", ""))
    name = client.get("name", "?")
    return pick(
        f"<b>Изменить {_esc(name)}</b>\n"
        "Отправьте одну из команд:\n"
        f"<code>/setlimit {short} 50</code>\n"
        f"<code>/setexpiry {short} 30</code>\n\n"
        "Укажите <code>0</code> для безлимитного трафика или без ограничения срока.",
        f"<b>Edit {_esc(name)}</b>\n"
        "Send one of these commands:\n"
        f"<code>/setlimit {short} 50</code>\n"
        f"<code>/setexpiry {short} 30</code>\n\n"
        "Use <code>0</code> for unlimited traffic or no expiry.",
    )


def _command_usage(command: str) -> str:
    if command == "addclient":
        return _add_help_text()
    if command == "setlimit":
        return pick(
            "<b>Задать лимит трафика</b>\n"
            "Формат:\n"
            "<code>/setlimit имя_или_короткий_uuid лимит_ГБ</code>\n\n"
            "Пример:\n<code>/setlimit alice 50</code>",
            "<b>Set traffic limit</b>\n"
            "Format:\n"
            "<code>/setlimit client_name_or_short_uuid traffic_gb</code>\n\n"
            "Example:\n<code>/setlimit alice 50</code>",
        )
    if command == "setexpiry":
        return pick(
            "<b>Задать срок действия</b>\n"
            "Формат:\n"
            "<code>/setexpiry имя_или_короткий_uuid дней_от_сегодня</code>\n\n"
            "Пример:\n<code>/setexpiry alice 30</code>\n"
            "Укажите <code>0</code>, чтобы убрать ограничение срока.",
            "<b>Set expiry</b>\n"
            "Format:\n"
            "<code>/setexpiry client_name_or_short_uuid days_from_now</code>\n\n"
            "Example:\n<code>/setexpiry alice 30</code>\n"
            "Use <code>0</code> for no expiry.",
        )
    return pick("Неизвестная команда.", "Unknown command.")


def _parse_nonnegative_int(raw: str, field: str, *, max_v: Optional[int] = None) -> int:
    try:
        value = int(raw)
    except (TypeError, ValueError, OverflowError):
        raise ValueError(
            pick(
                f"Параметр «{field}» должен быть целым числом",
                f"{field} must be a whole number (integer)",
            )
        )
    if value < 0:
        raise ValueError(
            pick(f"Параметр «{field}» должен быть 0 или больше", f"{field} must be 0 or greater")
        )
    if max_v is not None and value > max_v:
        raise ValueError(
            pick(f"Параметр «{field}» должен быть не больше {max_v}", f"{field} must be {max_v} or less")
        )
    return value


async def _send_client_created(
    message: Message,
    result: Dict[str, Any],
    name: str,
    traffic_gb: Optional[int] = None,
    days: Optional[int] = None,
) -> None:
    """Confirmation after /addclient.

    Echo the limits the admin just typed and hand out the subscription URL
    first: in Pro the subscription is the recommended way to distribute access
    (fingerprint/domain changes propagate), the bare vless:// link is the
    fallback. Earlier the reply showed only the UUID and the raw link, so an
    admin could not tell whether «5 30» had been applied without opening the
    client card (QA 2026-09-22)."""
    uuid = result.get("uuid", "")
    link = result.get("link", "")
    body = pick(
        f"✅ Клиент {_code(name)} создан.\nUUID: {_code(uuid)}",
        f"✅ Client {_code(name)} created.\nUUID: {_code(uuid)}",
    )
    limits = []
    if traffic_gb is not None:
        limits.append(
            pick(f"трафик {traffic_gb} ГБ", f"traffic {traffic_gb} GB")
            if traffic_gb
            else pick("трафик безлимит", "traffic unlimited")
        )
    if days is not None:
        limits.append(
            pick(
                f"срок {days} {plural_ru(days, 'день', 'дня', 'дней')}",
                f"expires in {days} {plural_en(days, 'day', 'days')}",
            )
            if days
            else pick("без срока", "no expiry")
        )
    if limits:
        body += pick("\nЛимиты: ", "\nLimits: ") + ", ".join(limits)
    sub_url = result.get("sub_url") or ""
    if not sub_url and uuid:
        try:
            sub = await get_rpc().call("client.sub_url", {"uuid": uuid})
            if isinstance(sub, dict):
                sub_url = sub.get("sub_url") or ""
        except (RpcError, RpcTransportError):
            sub_url = ""
    if sub_url:
        body += pick(
            f"\n\n📡 Подписка (рекомендуется):\n{_code(sub_url)}",
            f"\n\n📡 Subscription (recommended):\n{_code(sub_url)}",
        )
    if link:
        body += pick(
            f"\n\n🔗 VLESS-ключ:\n{_code(link)}",
            f"\n\n🔗 VLESS link:\n{_code(link)}",
        )
    key = _uuid_key(uuid)
    if key:
        qr_cb = f"cl:qr:{key}:0" if sub_url else f"cl:qrv:{key}:0"
        created_kb = InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    InlineKeyboardButton(
                        text=pick("👤 Открыть карточку", "👤 Open card"),
                        callback_data=f"cl:c:{key}:0",
                    ),
                    InlineKeyboardButton(text="🔳 QR", callback_data=qr_cb),
                ],
                [
                    InlineKeyboardButton(
                        text=pick("« Клиенты", "« Clients"),
                        callback_data="cl:l:0",
                    ),
                    InlineKeyboardButton(
                        text=pick("🏠 Главное меню", "🏠 Main menu"),
                        callback_data="m:back",
                    ),
                ],
            ]
        )
    else:
        created_kb = _back_to_list_kb()
    await message.answer(body, parse_mode="HTML", reply_markup=created_kb)


# ---------------------------------------------------------------------------
# List
# ---------------------------------------------------------------------------


@router.callback_query(F.data == "m:cli")
@admin_only
async def cb_clients_root(call: CallbackQuery) -> None:
    await _render_list(call, page=0)


@router.message(Command("addclient"))
@admin_only
async def cmd_add_client(message: Message, command: CommandObject) -> None:
    args = (command.args or "").split()
    if not args or len(args) > 3:
        await message.answer(_command_usage("addclient"), parse_mode="HTML", reply_markup=_back_to_list_kb())
        return
    name = args[0]
    payload: Dict[str, Any] = {"name": name}
    traffic_gb: Optional[int] = None
    days: Optional[int] = None
    try:
        if len(args) >= 2:
            traffic_gb = _parse_nonnegative_int(args[1], pick("лимит_ГБ", "traffic_gb"), max_v=MAX_TRAFFIC_GIB)
            payload["traffic_limit"] = traffic_gb
            payload["traffic_unit"] = "gib"
        if len(args) >= 3:
            days = _parse_nonnegative_int(args[2], pick("дни", "days"), max_v=MAX_EXPIRY_DAYS)
            payload["expiry_ts"] = 0 if days == 0 else int(time.time()) + days * 86400
        result = await get_rpc().call("client.add", payload)
    except ValueError as exc:
        await message.answer(
            f"{_esc(exc)}\n\n{_command_usage('addclient')}",
            parse_mode="HTML",
            reply_markup=_back_to_list_kb(),
        )
        return
    except RpcError as exc:
        await message.answer(
            pick(
                f"Не удалось добавить клиента: {clamp_html_escaped(exc.message, 500)}\n\n{_command_usage('addclient')}",
                f"Add client failed: {clamp_html_escaped(exc.message, 500)}\n\n{_command_usage('addclient')}",
            ),
            parse_mode="HTML",
            reply_markup=_back_to_list_kb(),
        )
        return
    except RpcTransportError as exc:
        await message.answer(
            pick(
                f"govlessctl недоступен: <code>{clamp_html_escaped(exc, 500)}</code>",
                f"govlessctl unreachable: <code>{clamp_html_escaped(exc, 500)}</code>",
            ),
            parse_mode="HTML",
            reply_markup=_back_to_list_kb(),
        )
        return
    await _send_client_created(message, result if isinstance(result, dict) else {}, name, traffic_gb, days)


@router.message(Command("setlimit"))
@admin_only
async def cmd_set_limit(message: Message, command: CommandObject) -> None:
    args = (command.args or "").split()
    if len(args) != 2:
        await message.answer(_command_usage("setlimit"), parse_mode="HTML", reply_markup=_back_to_list_kb())
        return
    client = await _resolve_for_message(message, args[0], _command_usage("setlimit"))
    if client is None:
        return
    try:
        limit = _parse_nonnegative_int(args[1], pick("лимит_ГБ", "traffic_gb"), max_v=MAX_TRAFFIC_GIB)
        limit_fields = {"traffic_limit": limit, "traffic_unit": "gib"}
        result = await get_rpc().call(
            "client.update",
            {"uuid": client["uuid"], "fields": limit_fields},
        )
        if isinstance(result, dict) and result.get("needs_confirm"):
            await start_confirm(
                message,
                action_key="update_traffic",
                context={
                    "uuid": client["uuid"],
                    "name": client.get("name", "?"),
                    "fields": limit_fields,
                    "confirm_token": result.get("confirm_token"),
                    "ttl": result.get("ttl"),
                },
            )
            return
    except ValueError as exc:
        await message.answer(
            f"{_esc(exc)}\n\n{_command_usage('setlimit')}",
            parse_mode="HTML",
            reply_markup=_client_nav_kb(client["uuid"]),
        )
        return
    except RpcError as exc:
        if exc.code == 412 and isinstance(exc.data, dict) and exc.data.get("needs_confirm"):
            await start_confirm(
                message,
                action_key="update_traffic",
                context={
                    "uuid": client["uuid"],
                    "name": client.get("name", "?"),
                    "fields": {"traffic_limit": limit, "traffic_unit": "gib"},
                    "confirm_token": exc.data.get("confirm_token"),
                    "ttl": exc.data.get("ttl"),
                },
            )
            return
        await message.answer(
            pick(
                f"Не удалось задать лимит: {clamp_html_escaped(exc.message, 500)}",
                f"Set limit failed: {clamp_html_escaped(exc.message, 500)}",
            ),
            parse_mode="HTML",
            reply_markup=_client_nav_kb(client["uuid"]),
        )
        return
    except RpcTransportError as exc:
        await message.answer(
            pick(
                f"govlessctl недоступен: <code>{clamp_html_escaped(exc, 500)}</code>",
                f"govlessctl unreachable: <code>{clamp_html_escaped(exc, 500)}</code>",
            ),
            parse_mode="HTML",
            reply_markup=_client_nav_kb(client["uuid"]),
        )
        return
    limit_label = (
        pick(f"{limit} ГБ", f"{limit} GB")
        if limit
        else pick("безлимит", "unlimited")
    )
    await message.answer(
        pick(
            f"✅ Лимит трафика для {_code(client.get('name', '?'))} обновлён: {_code(limit_label)}.",
            f"✅ Traffic limit for {_code(client.get('name', '?'))} updated: {_code(limit_label)}.",
        ),
        parse_mode="HTML",
        reply_markup=_client_nav_kb(client["uuid"]),
    )


@router.message(Command("setexpiry"))
@admin_only
async def cmd_set_expiry(message: Message, command: CommandObject) -> None:
    args = (command.args or "").split()
    if len(args) != 2:
        await message.answer(_command_usage("setexpiry"), parse_mode="HTML", reply_markup=_back_to_list_kb())
        return
    client = await _resolve_for_message(message, args[0], _command_usage("setexpiry"))
    if client is None:
        return
    try:
        days = _parse_nonnegative_int(args[1], pick("дни", "days"), max_v=MAX_EXPIRY_DAYS)
        expiry_ts = 0 if days == 0 else int(time.time()) + days * 86400
        result = await get_rpc().call(
            "client.update",
            {"uuid": client["uuid"], "fields": {"expiry_ts": expiry_ts}},
        )
        if isinstance(result, dict) and result.get("needs_confirm"):
            await start_confirm(
                message,
                action_key="update_expiry",
                context={
                    "uuid": client["uuid"],
                    "name": client.get("name", "?"),
                    "fields": {"expiry_ts": expiry_ts},
                    "confirm_token": result.get("confirm_token"),
                    "ttl": result.get("ttl"),
                },
            )
            return
    except ValueError as exc:
        await message.answer(
            f"{_esc(exc)}\n\n{_command_usage('setexpiry')}",
            parse_mode="HTML",
            reply_markup=_client_nav_kb(client["uuid"]),
        )
        return
    except RpcError as exc:
        if exc.code == 412 and isinstance(exc.data, dict) and exc.data.get("needs_confirm"):
            await start_confirm(
                message,
                action_key="update_expiry",
                context={
                    "uuid": client["uuid"],
                    "name": client.get("name", "?"),
                    "fields": {"expiry_ts": expiry_ts},
                    "confirm_token": exc.data.get("confirm_token"),
                    "ttl": exc.data.get("ttl"),
                },
            )
            return
        await message.answer(
            pick(
                f"Не удалось задать срок действия: {clamp_html_escaped(exc.message, 500)}",
                f"Set expiry failed: {clamp_html_escaped(exc.message, 500)}",
            ),
            parse_mode="HTML",
            reply_markup=_client_nav_kb(client["uuid"]),
        )
        return
    except RpcTransportError as exc:
        await message.answer(
            pick(
                f"govlessctl недоступен: <code>{clamp_html_escaped(exc, 500)}</code>",
                f"govlessctl unreachable: <code>{clamp_html_escaped(exc, 500)}</code>",
            ),
            parse_mode="HTML",
            reply_markup=_client_nav_kb(client["uuid"]),
        )
        return
    if days == 0:
        exp_label = pick("без ограничения срока", "no expiry")
    else:
        exp_label = pick(
            f"{days} {plural_ru(days, 'день', 'дня', 'дней')} (до {_fmt_expiry(expiry_ts)})",
            f"{days} {plural_en(days, 'day', 'days')} (until {_fmt_expiry(expiry_ts)})",
        )
    await message.answer(
        pick(
            f"✅ Срок действия для {_code(client.get('name', '?'))} обновлён: {_code(exp_label)}.",
            f"✅ Expiry for {_code(client.get('name', '?'))} updated: {_code(exp_label)}.",
        ),
        parse_mode="HTML",
        reply_markup=_client_nav_kb(client["uuid"]),
    )


@router.callback_query(F.data == "cl:noop")
@admin_only
async def cb_clients_noop(call: CallbackQuery) -> None:
    await safe_answer_cb(call)


@router.callback_query(F.data.startswith("cl:l:"))
@admin_only
async def cb_clients_page(call: CallbackQuery) -> None:
    try:
        page = int(call.data.split(":")[2])  # type: ignore[union-attr]
    except (ValueError, IndexError):
        page = 0
    await _render_list(call, page=page)


async def _render_list(call: CallbackQuery, *, page: int) -> None:
    if call.message is None:
        await safe_answer_cb(call, stale_menu_text(), show_alert=True)
        return
    try:
        clients = await _fetch_clients()
    except (RpcError, RpcTransportError) as exc:
        await safe_edit_text(
            call.message,
            pick(
                f"Не удалось получить список клиентов: {_code(exc)}",
                f"Could not fetch clients: {_code(exc)}",
            ),
            parse_mode="HTML",
            reply_markup=InlineKeyboardMarkup(
                inline_keyboard=[
                    [InlineKeyboardButton(text=pick("🔄 Повторить", "🔄 Retry"), callback_data=f"cl:l:{max(0, page)}")],
                    [InlineKeyboardButton(text=pick("🏠 Главное меню", "🏠 Main menu"), callback_data="m:back")],
                ]
            ),
        )
        await safe_answer_cb(call)
        return
    if not clients:
        await safe_edit_text(
            call.message,
            pick("<b>Клиенты</b>\nКлиентов пока нет.", "<b>Clients</b>\nNo clients yet."),
            parse_mode="HTML",
            reply_markup=InlineKeyboardMarkup(
                inline_keyboard=[
                    [
                        InlineKeyboardButton(text=pick("➕ Добавить клиента", "➕ Add client"), callback_data="cl:add"),
                        InlineKeyboardButton(text=pick("🔄 Обновить", "🔄 Refresh"), callback_data="cl:l:0"),
                    ],
                    [InlineKeyboardButton(text=pick("🏠 Главное меню", "🏠 Main menu"), callback_data="m:back")],
                ]
            ),
        )
        await safe_answer_cb(call)
        return
    total = len(clients)
    page = _clamp_page(total, page)
    pages = max(1, (total + PAGE_SIZE - 1) // PAGE_SIZE)
    online_count = sum(1 for c in clients if c.get("enabled") and c.get("online"))
    meta_ru = f"{total}"
    meta_en = f"{total}"
    if online_count:
        meta_ru += f" · 🟢 {online_count} онлайн"
        meta_en += f" · 🟢 {online_count} online"
    if pages > 1:
        meta_ru += f" · стр. {page + 1}/{pages}"
        meta_en += f" · page {page + 1}/{pages}"
    has_subscription = any(c.get("sub_url") for c in clients)
    hint = (
        pick(
            "Нажмите на клиента, чтобы открыть подписки, VLESS-ключи, QR, трафик и статус.",
            "Tap a client to open subscriptions, VLESS links, QR, traffic and status.",
        )
        if has_subscription
        else pick(
            "Нажмите на клиента, чтобы открыть VLESS-ключи, QR, трафик и статус.",
            "Tap a client to open VLESS links, QR, traffic and status.",
        )
    )
    text = (
        pick(f"<b>Пользователи / Клиенты</b> ({meta_ru})\n", f"<b>Users / Clients</b> ({meta_en})\n")
        + f"{hint}"
    )
    await safe_edit_text(
        call.message,
        text,
        parse_mode="HTML",
        reply_markup=_list_kb(clients, page),
    )
    await safe_answer_cb(call)


# ---------------------------------------------------------------------------
# Card
# ---------------------------------------------------------------------------


def _parse_key_and_page(data: Optional[str]) -> Tuple[Optional[str], int]:
    if not data:
        return None, 0
    parts = data.split(":")
    if len(parts) < 3 or not parts[2]:
        return None, 0
    page = 0
    if len(parts) > 3:
        try:
            page = max(0, int(parts[3]))
        except ValueError:
            page = 0
    return parts[2], page


async def _refresh_card_message(message: Any, short: str, page: int = 0) -> None:
    if message is None:
        return
    try:
        client = await _resolve(short)
    except (RpcError, RpcTransportError) as exc:
        LOG.debug("client card refresh failed: %s", exc)
        return
    if client is None:
        return
    await safe_edit_text(
        message,
        _card_text(client),
        parse_mode="HTML",
        reply_markup=_card_kb(client, page=page),
    )


async def _mark_deleted_card_message(message: Any, name: str, page: int = 0) -> None:
    if message is None:
        return
    await safe_edit_text(
        message,
        pick(
            f"🗑 Клиент <b>{_esc(name)}</b> удалён.",
            f"🗑 Client <b>{_esc(name)}</b> deleted.",
        ),
        parse_mode="HTML",
        reply_markup=_back_to_list_kb(page),
    )


async def _open_card(
    call: CallbackQuery,
    short: str,
    *,
    page: int = 0,
    success_toast: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    try:
        client = await _resolve(short)
    except (RpcError, RpcTransportError) as exc:
        if success_toast is not None:
            await safe_answer_cb(call, success_toast)
        else:
            await safe_answer_cb(
                call,
                _alert_text(pick("Ошибка поиска клиента", "Client lookup failed"), exc),
                show_alert=True,
            )
        return None
    if client is None:
        if success_toast is not None:
            await safe_answer_cb(call, success_toast)
        else:
            await safe_answer_cb(
                call,
                pick("Клиент не найден (обновите список).", "Client not found (refresh)."),
                show_alert=True,
            )
        return None
    if call.message is not None:
        await safe_edit_text(
            call.message,
            _card_text(client),
            parse_mode="HTML",
            reply_markup=_card_kb(client, page=page),
        )
    await safe_answer_cb(call, success_toast)
    return client


@router.callback_query(F.data.startswith("cl:c:"))
@admin_only
async def cb_card(call: CallbackQuery) -> None:
    if call.message is None:
        await safe_answer_cb(call, stale_menu_text(), show_alert=True)
        return
    short, page = _parse_key_and_page(call.data)
    if short is None:
        await safe_answer_cb(call, pick("Некорректная кнопка", "bad callback"), show_alert=True)
        return
    await _open_card(call, short, page=page)


@router.callback_query(F.data == "cl:add")
@admin_only
async def cb_add_help(call: CallbackQuery) -> None:
    if call.message is None:
        await safe_answer_cb(call, stale_menu_text(), show_alert=True)
        return
    await safe_edit_text(
        call.message,
        _add_help_text(),
        parse_mode="HTML",
        reply_markup=_back_to_list_kb(),
    )
    await safe_answer_cb(call)


@router.callback_query(F.data.startswith("cl:edit:"))
@admin_only
async def cb_edit_help(call: CallbackQuery) -> None:
    if call.message is None:
        await safe_answer_cb(call, stale_menu_text(), show_alert=True)
        return
    ident, page = _parse_key_and_page(call.data)
    if ident is None:
        await safe_answer_cb(call, pick("Некорректная кнопка", "bad callback"), show_alert=True)
        return
    client = await _resolve_for_callback(call, ident, prefix=pick("Клиент", "Client"))
    if client is None:
        return
    key = _uuid_key(client.get("uuid", ""))
    edit_kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text=pick("« К клиенту", "« Back to client"),
                    callback_data=f"cl:c:{key}:{page}",
                )
            ],
            [
                InlineKeyboardButton(text=pick("« Клиенты", "« Clients"), callback_data=f"cl:l:{page}"),
                InlineKeyboardButton(text=pick("🏠 Главное меню", "🏠 Main menu"), callback_data="m:back"),
            ],
        ]
    )
    await safe_edit_text(
        call.message,
        _edit_help_text(client),
        parse_mode="HTML",
        reply_markup=edit_kb,
    )
    await safe_answer_cb(call)


# ---------------------------------------------------------------------------
# Non-destructive actions
# ---------------------------------------------------------------------------


def _parse_short(data: Optional[str]) -> Optional[str]:
    short, _page = _parse_key_and_page(data)
    return short


@router.callback_query(F.data.startswith("cl:en:"))
@admin_only
async def cb_enable(call: CallbackQuery) -> None:
    if call.message is None:
        await safe_answer_cb(call, stale_menu_text(), show_alert=True)
        return
    short, page = _parse_key_and_page(call.data)
    if short is None:
        await safe_answer_cb(call, pick("Некорректная кнопка", "bad callback"), show_alert=True)
        return
    client = await _resolve_for_callback(call, short, prefix=pick("Клиент", "Client"))
    if client is None:
        return
    try:
        await get_rpc().call("client.enable", {"uuid": client["uuid"]})
    except (RpcError, RpcTransportError) as exc:
        await safe_answer_cb(
            call,
            _alert_text(pick("Не удалось включить", "Enable failed"), exc),
            show_alert=True,
        )
        return
    await _open_card(call, short, page=page, success_toast=pick("Включено.", "Enabled."))


@router.callback_query(F.data.startswith("cl:dis:"))
@admin_only
async def cb_disable(call: CallbackQuery) -> None:
    if call.message is None:
        await safe_answer_cb(call, stale_menu_text(), show_alert=True)
        return
    short, page = _parse_key_and_page(call.data)
    if short is None:
        await safe_answer_cb(call, pick("Некорректная кнопка", "bad callback"), show_alert=True)
        return
    client = await _resolve_for_callback(call, short, prefix=pick("Клиент", "Client"))
    if client is None:
        return
    card_msg = call.message
    uuid = client["uuid"]
    name = client.get("name", "?")
    try:
        result = await get_rpc().call("client.disable", {"uuid": uuid})
        if isinstance(result, dict) and result.get("needs_confirm"):
            await start_confirm(
                call,
                action_key="disable_last_admin",
                context={
                    "uuid": uuid,
                    "name": name,
                    "page": page,
                    "confirm_token": result.get("confirm_token"),
                    "ttl": result.get("ttl"),
                    "on_success": lambda: _refresh_card_message(card_msg, short, page),
                },
            )
            return
    except RpcError as exc:
        # Server may require typed confirm if last admin's client.
        if exc.code == 412 and isinstance(exc.data, dict) and exc.data.get("confirm") == "DISABLE LAST":
            await start_confirm(
                call,
                action_key="disable_last_admin",
                context={
                    "uuid": uuid,
                    "name": name,
                    "page": page,
                    "confirm_token": exc.data.get("confirm_token"),
                    "ttl": exc.data.get("ttl"),
                    "on_success": lambda: _refresh_card_message(card_msg, short, page),
                },
            )
            return
        await safe_answer_cb(
            call,
            _alert_text(pick("Не удалось отключить", "Disable failed"), exc),
            show_alert=True,
        )
        return
    except RpcTransportError as exc:
        await safe_answer_cb(
            call,
            _alert_text(pick("govlessctl недоступен", "govlessctl unreachable"), exc),
            show_alert=True,
        )
        return
    await _open_card(call, short, page=page, success_toast=pick("Отключено.", "Disabled."))


@router.callback_query(F.data.startswith("cl:qr:"))
@admin_only
async def cb_qr(call: CallbackQuery) -> None:
    await _send_qr(call, prefer_subscription=True)


@router.callback_query(F.data.startswith("cl:qrv:"))
@admin_only
async def cb_qr_vless(call: CallbackQuery) -> None:
    await _send_qr(call, prefer_subscription=False)


async def _render_qr_png(payload: str) -> Optional[bytes]:
    if not payload:
        return None
    qrencode_bin = shutil.which("qrencode")
    if not qrencode_bin:
        return None
    try:
        proc = await asyncio.create_subprocess_exec(
            qrencode_bin,
            "-t",
            "PNG",
            "-s",
            "6",
            "-m",
            "2",
            "-o",
            "-",
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, _stderr = await asyncio.wait_for(
            proc.communicate(payload.encode("utf-8")),
            timeout=5.0,
        )
        if proc.returncode == 0 and stdout.startswith(b"\x89PNG\r\n\x1a\n"):
            return stdout
    except Exception as exc:  # noqa: BLE001
        LOG.debug("qrencode PNG generation failed: %s", exc)
    return None


async def _send_qr(call: CallbackQuery, *, prefer_subscription: bool) -> None:
    if call.message is None:
        await safe_answer_cb(call, stale_menu_text(), show_alert=True)
        return
    short, page = _parse_key_and_page(call.data)
    if short is None:
        await safe_answer_cb(call, pick("Некорректная кнопка", "bad callback"), show_alert=True)
        return
    client = await _resolve_for_callback(call, short, prefix="QR")
    if client is None:
        return
    try:
        res = await get_rpc().call(
            "client.qr",
            {"uuid": client["uuid"], "prefer_subscription": prefer_subscription},
        )
    except (RpcError, RpcTransportError) as exc:
        await safe_answer_cb(
            call,
            _alert_text(pick("Ошибка QR", "QR failed"), exc),
            show_alert=True,
        )
        return
    qr = (res or {}).get("qr_text", "")
    link = (res or {}).get("link", client.get("link", ""))
    kind = (res or {}).get("kind", "vless")
    if not qr and not link:
        await safe_answer_cb(
            call,
            pick(
                "QR и ссылка для этого клиента сейчас недоступны.",
                "QR and link are not available for this client right now.",
            ),
            show_alert=True,
        )
        return
    await safe_answer_cb(call)
    client_name = _esc(client.get("name", "?"))
    title_kind = (
        pick("QR подписки", "Subscription QR")
        if kind == "subscription"
        else "VLESS QR"
    )
    title = f"{title_kind} — {client_name}"
    nav_kb = _client_nav_kb(client["uuid"], page)
    if (
        link
        and BufferedInputFile is not None
        and callable(getattr(call.message, "answer_photo", None))
    ):
        png = await _render_qr_png(link)
        if png:
            caption = f"<b>{title}</b>\n{_code(link)}"
            split_link = len(caption) > 1000
            try:
                await call.message.answer_photo(
                    BufferedInputFile(png, filename="qr.png"),
                    caption=f"<b>{title}</b>" if split_link else caption,
                    parse_mode="HTML",
                    reply_markup=None if split_link else nav_kb,
                )
                if split_link:
                    await call.message.answer(
                        f"<b>{title}</b>\n{_code(link)}",
                        parse_mode="HTML",
                        reply_markup=nav_kb,
                    )
                return
            except Exception as exc:  # noqa: BLE001
                LOG.debug("answer_photo QR failed, falling back to text QR: %s", exc)

    header = f"<b>{title}</b>"
    code_link = _code(link) if link else ""
    if qr:
        qr_block = f"<pre>{_esc(qr)}</pre>"
        full_body = f"{header}\n{qr_block}" + (f"\n{code_link}" if code_link else "")
        if len(full_body) <= 4096:
            await call.message.answer(full_body, parse_mode="HTML", reply_markup=nav_kb)
        else:
            qr_only = f"{header}\n{qr_block}"
            if len(qr_only) <= 4096:
                await call.message.answer(qr_only, parse_mode="HTML")
                if code_link:
                    await call.message.answer(
                        f"{header}\n{code_link}",
                        parse_mode="HTML",
                        reply_markup=nav_kb,
                    )
            else:
                fallback = (
                    f"{header}\n{code_link}"
                    if code_link
                    else f"{header}\n"
                    + pick(
                        "QR слишком велик для текстового сообщения.",
                        "QR is too large for a text message.",
                    )
                )
                await call.message.answer(fallback, parse_mode="HTML", reply_markup=nav_kb)
    else:
        body = f"{header}\n{code_link}" if code_link else header
        await call.message.answer(body, parse_mode="HTML", reply_markup=nav_kb)


@router.callback_query(F.data.startswith("cl:link:"))
@admin_only
async def cb_link(call: CallbackQuery) -> None:
    if call.message is None:
        await safe_answer_cb(call, stale_menu_text(), show_alert=True)
        return
    ident, page = _parse_key_and_page(call.data)
    if ident is None:
        await safe_answer_cb(call, pick("Некорректная кнопка", "bad callback"), show_alert=True)
        return
    client = await _resolve_for_callback(call, ident, prefix=pick("Ссылка", "Link"))
    if client is None:
        return
    link = client.get("link") or ""
    if not link:
        try:
            res = await get_rpc().call(
                "client.qr",
                {"uuid": client["uuid"], "prefer_subscription": False},
            )
            link = (res or {}).get("link", "")
        except (RpcError, RpcTransportError) as exc:
            await safe_answer_cb(
                call,
                _alert_text(pick("Не удалось получить ссылку", "Link failed"), exc),
                show_alert=True,
            )
            return
    if not link:
        await safe_answer_cb(
            call,
            pick(
                "VLESS-ключ для этого клиента сейчас недоступен.",
                "VLESS link is not available for this client right now.",
            ),
            show_alert=True,
        )
        return
    await safe_answer_cb(call, pick("Ссылка отправлена.", "Link sent."))
    await call.message.answer(
        f"🔗 <b>{_esc(client.get('name', '?'))}</b>\n{_code(link)}",
        parse_mode="HTML",
        reply_markup=_client_nav_kb(client["uuid"], page),
    )


@router.callback_query(F.data.startswith("cl:sub:"))
@admin_only
async def cb_sub_url(call: CallbackQuery) -> None:
    if call.message is None:
        await safe_answer_cb(call, stale_menu_text(), show_alert=True)
        return
    short, page = _parse_key_and_page(call.data)
    if short is None:
        await safe_answer_cb(call, pick("Некорректная кнопка", "bad callback"), show_alert=True)
        return
    client = await _resolve_for_callback(call, short, prefix=pick("Подписка", "Subscription"))
    if client is None:
        return
    try:
        res = await get_rpc().call("client.sub_url", {"uuid": client["uuid"]})
    except (RpcError, RpcTransportError) as exc:
        await safe_answer_cb(
            call,
            _alert_text(pick("Ошибка подписки", "Subscription failed"), exc),
            show_alert=True,
        )
        return
    sub = (res or {}).get("sub_url")
    await safe_answer_cb(call)
    nav_kb = _client_nav_kb(client["uuid"], page)
    client_name = _esc(client.get("name", "?"))
    if sub:
        await call.message.answer(
            pick(
                f"📡 Ссылка подписки — <b>{client_name}</b>:\n{_code(sub)}",
                f"📡 Subscription URL — <b>{client_name}</b>:\n{_code(sub)}",
            ),
            parse_mode="HTML",
            reply_markup=nav_kb,
        )
    else:
        await call.message.answer(
            pick(
                "Ссылка подписки для этого клиента или сервера пока недоступна.",
                "Subscription URL is not available for this client or server yet.",
            ),
            reply_markup=nav_kb,
        )


# ---------------------------------------------------------------------------
# Destructive actions: dispatch to typed-confirm
# ---------------------------------------------------------------------------


async def _kick_confirm(
    call: CallbackQuery, action_key: str, *, prefix: str
) -> None:
    if call.message is None:
        await safe_answer_cb(call, stale_menu_text(), show_alert=True)
        return
    short, page = _parse_key_and_page(call.data)
    if short is None:
        await safe_answer_cb(call, pick("Некорректная кнопка", "bad callback"), show_alert=True)
        return
    client = await _resolve_for_callback(call, short, prefix=pick("Клиент", "Client"))
    if client is None:
        return
    LOG.debug("kick_confirm prefix=%s action=%s short=%s", prefix, action_key, short)
    spec = ACTIONS[action_key]
    card_msg = call.message
    name = client.get("name", "?")
    context: Dict[str, Any] = {
        "uuid": client["uuid"],
        "name": name,
        "page": page,
        "on_success": (
            (lambda: _mark_deleted_card_message(card_msg, name, page))
            if action_key == "delete_client"
            else (lambda: _refresh_card_message(card_msg, short, page))
        ),
    }
    try:
        await get_rpc().call(spec.rpc_method, {"uuid": client["uuid"]})
    except RpcError as exc:
        if exc.code == 412 and isinstance(exc.data, dict) and exc.data.get("needs_confirm"):
            context["confirm_token"] = exc.data.get("confirm_token")
            context["ttl"] = exc.data.get("ttl")
        else:
            await safe_answer_cb(
                call,
                _alert_text(pick("Ошибка подтверждения", "Confirm failed"), exc),
                show_alert=True,
            )
            return
    except RpcTransportError as exc:
        await safe_answer_cb(
            call,
            _alert_text(pick("govlessctl недоступен", "govlessctl unreachable"), exc),
            show_alert=True,
        )
        return
    await start_confirm(
        call,
        action_key=action_key,
        context=context,
    )


@router.callback_query(F.data.startswith("cl:rst:"))
@admin_only
async def cb_reset(call: CallbackQuery) -> None:
    await _kick_confirm(call, "reset_traffic", prefix="cl:rst")


@router.callback_query(F.data.startswith("cl:del:"))
@admin_only
async def cb_delete(call: CallbackQuery) -> None:
    await _kick_confirm(call, "delete_client", prefix="cl:del")


@router.callback_query(F.data.startswith("cl:rot:"))
@admin_only
async def cb_rotate(call: CallbackQuery) -> None:
    await _kick_confirm(call, "rotate_sub", prefix="cl:rot")


# Public helpers re-exported for use in other handlers if needed.
__all__ = ["router", "_short", "_fetch_clients"]


# Pacify lints
_ = Tuple
