# goVLESS — Copyright (c) 2025-2026 potap1978. All rights reserved.
# Licensed under the goVLESS Source-Available License (see the LICENSE file).
# Redistribution, mirroring, or republishing in any form — whole or partial,
# modified or not — is prohibited without prior written permission.

"""
Main Telegram menu.

The top level mirrors the SSH menu mental model:
  Proxy / VPN -> Users / Clients -> Manage -> About

The bot intentionally exposes only high-frequency, RPC-backed actions. Rare or
not-yet-safe operations are shown as SSH-only hints instead of fake buttons.
"""

from __future__ import annotations

import html
import logging
from datetime import datetime, timezone
from typing import Any, List, Optional

from aiogram import F, Router
from aiogram.filters import Command, CommandObject
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
)

from common import admin_only, get_rpc, safe_answer_cb, safe_edit_text
from handlers import webapp as h_webapp
from handlers.confirm import start_confirm
from i18n import (
    apply_chat_commands_for_user,
    get_lang,
    parse_lang_arg,
    pick,
    plural_en,
    plural_ru,
    reset_current_lang,
    set_current_lang,
    set_saved_user_lang,
    stale_menu_text,
)
from rpc import RpcError, RpcTransportError

LOG = logging.getLogger(__name__)

router = Router(name="menu")


def _esc(value: Any) -> str:
    return html.escape("" if value is None else str(value))


def _ok(value: Any) -> str:
    return "✅" if value else "❌"


def _code(value: Any) -> str:
    return f"<code>{_esc(value)}</code>"


def _alert_text(prefix: str, detail: Any) -> str:
    text = f"{prefix}: {detail}"
    return text if len(text) <= 190 else text[:187] + "..."


def _main_menu_kb() -> InlineKeyboardMarkup:
    rows: List[List[InlineKeyboardButton]] = [
        [InlineKeyboardButton(text=pick("🔌 Прокси / VPN", "🔌 Proxy / VPN"), callback_data="m:vpn")],
        [InlineKeyboardButton(text=pick("👥 Пользователи / Клиенты", "👥 Users / Clients"), callback_data="m:cli")],
        [InlineKeyboardButton(text=pick("🛠 Управление", "🛠 Manage"), callback_data="m:manage")],
        [InlineKeyboardButton(text=pick("ℹ️ О системе", "ℹ️ About"), callback_data="m:about")],
        [InlineKeyboardButton(text=pick("🌐 Язык: Русский / EN", "🌐 Language: English / RU"), callback_data="m:lang")],
    ]
    return InlineKeyboardMarkup(inline_keyboard=rows)


def _main_nav_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text=pick("🏠 Главное меню", "🏠 Main menu"), callback_data="m:main")]
        ]
    )


def _section_nav_rows() -> List[List[InlineKeyboardButton]]:
    return [[InlineKeyboardButton(text=pick("🏠 Главное меню", "🏠 Main menu"), callback_data="m:main")]]


def _error_nav_kb(
    retry_cb: str,
    *,
    back_text: Optional[str] = None,
    back_cb: Optional[str] = None,
) -> InlineKeyboardMarkup:
    rows: List[List[InlineKeyboardButton]] = [
        [InlineKeyboardButton(text=pick("🔄 Повторить", "🔄 Retry"), callback_data=retry_cb)]
    ]
    if back_text and back_cb:
        rows.append([InlineKeyboardButton(text=back_text, callback_data=back_cb)])
    rows.extend(_section_nav_rows())
    return InlineKeyboardMarkup(inline_keyboard=rows)


async def _status() -> dict[str, Any]:
    try:
        res = await get_rpc().call("system.status", {})
    except (RpcError, RpcTransportError) as exc:
        LOG.debug("system.status failed: %s", exc)
        return {"error": str(exc)}
    return res if isinstance(res, dict) else {}


async def _tunnel() -> dict[str, Any]:
    try:
        res = await get_rpc().call("tunnel.url_get", {})
    except (RpcError, RpcTransportError) as exc:
        LOG.debug("tunnel.url_get failed: %s", exc)
        return {"url": None, "source": "error"}
    return res if isinstance(res, dict) else {"url": None, "source": "none"}


def _main_text(status: dict[str, Any]) -> str:
    if status.get("error"):
        return pick(
            "<b>goVLESS</b>\n"
            "Служба управления сейчас недоступна.\n\n"
            f"Ошибка: {_code(status['error'])}",
            "<b>goVLESS</b>\n"
            "Control service is not reachable right now.\n\n"
            f"Error: {_code(status['error'])}",
        )

    mode_val = status.get("mode") or "?"
    transport_val = status.get("transport") or "?"
    panel_val = status.get("panel_url") or "?"
    return pick(
        "<b>goVLESS</b>\n"
        f"Режим: {_code(mode_val)} · "
        f"Транспорт: {_code(transport_val)}\n"
        f"3X-UI {_ok(status.get('xui_active'))}  "
        f"Xray {_ok(status.get('xray_active'))}  "
        f"Nginx {_ok(status.get('nginx_active'))}\n"
        f"Панель: {_code(panel_val)}\n\n"
        "Выберите раздел:",
        "<b>goVLESS</b>\n"
        f"Mode: {_code(mode_val)} · "
        f"Transport: {_code(transport_val)}\n"
        f"3X-UI {_ok(status.get('xui_active'))}  "
        f"Xray {_ok(status.get('xray_active'))}  "
        f"Nginx {_ok(status.get('nginx_active'))}\n"
        f"Panel: {_code(panel_val)}\n\n"
        "Choose a section:",
    )


async def render_main_menu(target) -> None:
    """Render the main menu into a Message or edit a CallbackQuery message."""
    status = await _status()
    text = _main_text(status)
    kb = _main_menu_kb()
    if isinstance(target, CallbackQuery) and hasattr(target, "data"):
        msg = getattr(target, "message", None)
        if msg is not None:
            try:
                await safe_edit_text(msg, text, parse_mode="HTML", reply_markup=kb)
                return
            except Exception as exc:  # noqa: BLE001
                LOG.debug("main menu edit failed; sending new message: %s", exc)
                await msg.answer(text, parse_mode="HTML", reply_markup=kb)
                return
    elif isinstance(target, Message) and hasattr(target, "answer"):
        await target.answer(text, parse_mode="HTML", reply_markup=kb)


@router.message(Command("menu"))
@admin_only
async def cmd_menu(message: Message) -> None:
    await render_main_menu(message)


@router.callback_query(F.data.in_({"m:main", "m:back"}))
@admin_only
async def cb_main(call: CallbackQuery) -> None:
    await render_main_menu(call)
    await safe_answer_cb(call)


# ---------------------------------------------------------------------------
# Language switcher (/lang, m:lang, lang:set:<ru|en>)
# ---------------------------------------------------------------------------


def _lang_picker_view() -> tuple[str, InlineKeyboardMarkup]:
    cur = get_lang()
    cur_label = "Русский" if cur == "ru" else "English"
    text = pick(
        f"<b>🌐 Язык интерфейса</b>\nТекущий язык: {_code(cur_label)}\n\nВыберите язык бота:",
        f"<b>🌐 Interface language</b>\nCurrent language: {_code(cur_label)}\n\nChoose the bot language:",
    )
    rows: List[List[InlineKeyboardButton]] = [
        [
            InlineKeyboardButton(
                text=("✅ Русский" if cur == "ru" else "Русский"),
                callback_data="lang:set:ru",
            ),
            InlineKeyboardButton(
                text=("✅ English" if cur == "en" else "English"),
                callback_data="lang:set:en",
            ),
        ],
        [
            InlineKeyboardButton(
                text=pick("🏠 Главное меню", "🏠 Main menu"),
                callback_data="m:main",
            )
        ],
    ]
    return text, InlineKeyboardMarkup(inline_keyboard=rows)


@router.callback_query(F.data == "m:lang")
@admin_only
async def cb_lang(call: CallbackQuery) -> None:
    if call.message is None:
        await safe_answer_cb(call, stale_menu_text(), show_alert=True)
        return
    text, kb = _lang_picker_view()
    await safe_edit_text(call.message, text, parse_mode="HTML", reply_markup=kb)
    await safe_answer_cb(call)


@router.callback_query(F.data.startswith("lang:set:"))
@admin_only
async def cb_lang_set(call: CallbackQuery) -> None:
    target = (call.data or "").split("lang:set:", 1)[-1].strip().lower()
    if target not in ("ru", "en"):
        await safe_answer_cb(
            call,
            pick("Неподдерживаемый язык.", "Unsupported language."),
            show_alert=True,
        )
        return
    user = call.from_user
    uid = user.id if user is not None else None
    if uid is None:
        await safe_answer_cb(call, stale_menu_text(), show_alert=True)
        return
    if not set_saved_user_lang(uid, target):
        await safe_answer_cb(
            call,
            pick(
                "Не удалось сохранить язык (проверьте права /var/lib/govless).",
                "Could not save language preference (check /var/lib/govless permissions).",
            ),
            show_alert=True,
        )
        return
    tok = set_current_lang(target)
    try:
        bot_obj = getattr(call, "bot", None)
        await apply_chat_commands_for_user(bot_obj, uid, target)
        await h_webapp.refresh_admin_menu_button(bot_obj, uid)
        if call.message is not None:
            await render_main_menu(call)
        await safe_answer_cb(
            call,
            "Язык: Русский" if target == "ru" else "Language: English",
        )
    finally:
        reset_current_lang(tok)


@router.message(Command("lang"))
@admin_only
async def cmd_lang(message: Message, command: Optional[CommandObject] = None) -> None:
    raw = ""
    if command is not None and getattr(command, "args", None) is not None:
        raw = str(command.args or "").strip()
    elif isinstance(getattr(message, "text", None), str):
        parts = message.text.strip().split(None, 1)
        if len(parts) > 1:
            raw = parts[1].strip()

    if not raw:
        text, kb = _lang_picker_view()
        await message.answer(text, parse_mode="HTML", reply_markup=kb)
        return

    target = parse_lang_arg(raw)
    if target is None:
        _picker_txt, kb = _lang_picker_view()
        await message.answer(
            pick(
                "Использование: <code>/lang [ru|en]</code>",
                "Usage: <code>/lang [ru|en]</code>",
            ),
            parse_mode="HTML",
            reply_markup=kb,
        )
        return

    user = message.from_user
    uid = user.id if user is not None else None
    if uid is None:
        return
    if not set_saved_user_lang(uid, target):
        await message.answer(
            pick(
                "❌ Не удалось сохранить язык (проверьте права /var/lib/govless).",
                "❌ Could not save language preference (check /var/lib/govless permissions).",
            )
        )
        return
    tok = set_current_lang(target)
    try:
        bot_obj = getattr(message, "bot", None)
        await apply_chat_commands_for_user(bot_obj, uid, target)
        await h_webapp.refresh_admin_menu_button(bot_obj, uid)
        await message.answer(
            "✅ Язык переключён на русский."
            if target == "ru"
            else "✅ Language switched to English.",
            parse_mode="HTML",
        )
        await render_main_menu(message)
    finally:
        reset_current_lang(tok)


# ---------------------------------------------------------------------------
# Overview / status
# ---------------------------------------------------------------------------


@router.callback_query(F.data.in_({"m:over", "m:over:vpn", "m:over:about"}))
@admin_only
async def cb_overview(call: CallbackQuery) -> None:
    if call.message is None:
        await safe_answer_cb(call, stale_menu_text(), show_alert=True)
        return
    cb_data = call.data or "m:over"
    parts = cb_data.split(":")
    origin = parts[2] if len(parts) > 2 else ""
    back_text: Optional[str] = None
    back_cb: Optional[str] = None
    if origin == "vpn":
        back_text = pick("⬅️ Прокси / VPN", "⬅️ Proxy / VPN")
        back_cb = "m:vpn"
    elif origin == "about":
        back_text = pick("⬅️ О системе", "⬅️ About")
        back_cb = "m:about"

    status = await _status()
    if status.get("error"):
        await safe_edit_text(
            call.message,
            pick(
                f"Не удалось получить статус: {_code(status['error'])}",
                f"Could not fetch status: {_code(status['error'])}",
            ),
            parse_mode="HTML",
            reply_markup=_error_nav_kb(cb_data, back_text=back_text, back_cb=back_cb),
        )
        await safe_answer_cb(call)
        return

    tls_line = (
        pick(
            f"Режим TLS:  {_code(status.get('tls_version'))}\n",
            f"TLS mode:  {_code(status.get('tls_version'))}\n",
        )
        if status.get("mode") == "pro" and status.get("tls_version")
        else ""
    )
    mode_val = status.get("mode") or "?"
    transport_val = status.get("transport") or "?"
    version_val = status.get("version") or "?"
    panel_val = status.get("panel_url") or "?"
    text = pick(
        "<b>Статус системы</b>\n"
        f"3X-UI: {_ok(status.get('xui_active'))}\n"
        f"Xray:  {_ok(status.get('xray_active'))}\n"
        f"Nginx: {_ok(status.get('nginx_active'))}\n"
        f"Режим:     {_code(mode_val)}\n"
        f"Транспорт: {_code(transport_val)}\n"
        f"{tls_line}"
        f"Версия:    {_code(version_val)}\n"
        f"Панель:    {_code(panel_val)}",
        "<b>System status</b>\n"
        f"3X-UI: {_ok(status.get('xui_active'))}\n"
        f"Xray:  {_ok(status.get('xray_active'))}\n"
        f"Nginx: {_ok(status.get('nginx_active'))}\n"
        f"Mode:      {_code(mode_val)}\n"
        f"Transport: {_code(transport_val)}\n"
        f"{tls_line}"
        f"Version:   {_code(version_val)}\n"
        f"Panel:     {_code(panel_val)}",
    )
    nav_rows: List[List[InlineKeyboardButton]] = [
        [InlineKeyboardButton(text=pick("🔄 Обновить", "🔄 Refresh"), callback_data=cb_data)]
    ]
    if back_text and back_cb:
        nav_rows.append([InlineKeyboardButton(text=back_text, callback_data=back_cb)])
    nav_rows.extend(_section_nav_rows())
    await safe_edit_text(
        call.message,
        text,
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=nav_rows),
    )
    await safe_answer_cb(call)


# ---------------------------------------------------------------------------
# Proxy / VPN
# ---------------------------------------------------------------------------


@router.callback_query(F.data == "m:vpn")
@admin_only
async def cb_vpn(call: CallbackQuery) -> None:
    if call.message is None:
        await safe_answer_cb(call, stale_menu_text(), show_alert=True)
        return
    status = await _status()
    try:
        inbounds = await get_rpc().call("inbound.list", {})
    except (RpcError, RpcTransportError) as exc:
        await safe_edit_text(
            call.message,
            pick(
                f"<b>Прокси / VPN</b>\nНе удалось получить список инбаундов: {_code(exc)}",
                f"<b>Proxy / VPN</b>\nCould not fetch inbounds: {_code(exc)}",
            ),
            parse_mode="HTML",
            reply_markup=_error_nav_kb("m:vpn"),
        )
        await safe_answer_cb(call)
        return

    lines = [pick("<b>Прокси / VPN</b>", "<b>Proxy / VPN</b>")]
    if not status.get("error"):
        mode_val = status.get("mode") or "?"
        transport_val = status.get("transport") or "?"
        tls_bit = (
            f" · TLS: {_code(status.get('tls_version'))}"
            if status.get("mode") == "pro" and status.get("tls_version")
            else ""
        )
        lines.append(
            pick(
                f"Режим: {_code(mode_val)} · "
                f"Транспорт: {_code(transport_val)}{tls_bit}",
                f"Mode: {_code(mode_val)} · "
                f"Transport: {_code(transport_val)}{tls_bit}",
            )
        )
        lines.append(
            f"3X-UI {_ok(status.get('xui_active'))}  "
            f"Xray {_ok(status.get('xray_active'))}"
        )

    if inbounds:
        lines.append(pick("\n<b>Инбаунды</b>", "\n<b>Inbounds</b>"))
        for ib in inbounds:
            on = "✅" if ib.get("enable") else "⏸"
            cnt = ib.get("client_count") or 0
            cli_word = pick(
                plural_ru(cnt, "клиент", "клиента", "клиентов"),
                plural_en(cnt, "client", "clients"),
            )
            ib_id = ib.get("id")
            ib_port = ib.get("port")
            lines.append(
                f"{on} #{_esc('?' if ib_id is None else ib_id)} :{_esc('?' if ib_port is None else ib_port)} "
                f"{_esc(ib.get('protocol') or '?')}/{_esc(ib.get('network') or '?')} "
                f"{_esc(ib.get('security') or '?')} · "
                f"{_esc(cnt)} {cli_word}"
            )
    else:
        lines.append(pick("\nИнбаунды не настроены.", "\nNo inbounds configured."))

    rows = [
        [InlineKeyboardButton(text=pick("👥 Пользователи, ссылки и QR", "👥 Users, links and QR"), callback_data="m:cli")],
        [InlineKeyboardButton(text=pick("📊 Полный статус", "📊 Full status"), callback_data="m:over:vpn")],
        [InlineKeyboardButton(text=pick("🔒 Режим TLS (Pro)", "🔒 TLS mode (Pro)"), callback_data="m:tls")],
        [InlineKeyboardButton(text=pick("🌐 Сайт-маскировка / шаблон", "🌐 Cover site / template"), callback_data="m:site")],
        [InlineKeyboardButton(text=pick("🔁 Смена режима Lite ↔ Pro (SSH)", "🔁 Mode switch Lite ↔ Pro (SSH)"), callback_data="m:ssh:mode")],
    ]
    rows.extend(_section_nav_rows())
    await safe_edit_text(
        call.message,
        "\n".join(lines),
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=rows),
    )
    await safe_answer_cb(call)


# ---------------------------------------------------------------------------
# TLS mode (Pro: 1.2-1.3 default / 1.2 anti-drop / 1.3)
# ---------------------------------------------------------------------------


def _tls_human_label(tls_ver: Any, vision: Any = None, *, is_tcp: bool = True) -> str:
    v = str(tls_ver or "1.2-1.3")
    if v == "1.2":
        if is_tcp:
            return pick("только TLS 1.2 (без Vision)", "TLS 1.2 only (no Vision)")
        return pick("только TLS 1.2", "TLS 1.2 only")
    if v == "1.3":
        if is_tcp and vision is not False:
            return pick("только TLS 1.3 + Vision", "TLS 1.3 only + Vision")
        return pick("только TLS 1.3", "TLS 1.3 only")
    return "TLS 1.2–1.3 + Vision" if (is_tcp and vision is not False) else "TLS 1.2–1.3"


def _tls_view(info: dict, *, notice: str = "") -> tuple[str, InlineKeyboardMarkup]:
    nav = [
        [InlineKeyboardButton(text=pick("⬅️ Прокси / VPN", "⬅️ Proxy / VPN"), callback_data="m:vpn")],
        [InlineKeyboardButton(text=pick("🏠 Главное меню", "🏠 Main menu"), callback_data="m:main")],
    ]
    if info.get("mode") != "pro":
        text = pick(
            "<b>🔒 Режим TLS (Pro)</b>\n"
            f"Текущий режим: {_code(info.get('mode') or 'lite')}\n\n"
            "Переключение версии TLS доступно в режиме <b>Pro</b> (свой домен + TLS-сертификат).\n"
            "В режиме <b>Lite</b> протокол Reality требует TLS 1.3.",
            "<b>🔒 TLS mode (Pro)</b>\n"
            f"Current mode: {_code(info.get('mode') or 'lite')}\n\n"
            "TLS version switching is available in <b>Pro</b> mode (own domain + TLS certificate).\n"
            "In <b>Lite</b> mode, Reality requires TLS 1.3 by protocol design.",
        )
        return text, InlineKeyboardMarkup(inline_keyboard=nav)
    if not info.get("available"):
        text = pick(
            "<b>🔒 Режим TLS (Pro)</b>\n"
            "Активный Pro TLS-инбаунд на порту 443 не найден.",
            "<b>🔒 TLS mode (Pro)</b>\n"
            "No active Pro TLS inbound found on port 443.",
        )
        return text, InlineKeyboardMarkup(inline_keyboard=nav)

    cur = str(info.get("tls_version") or "1.2-1.3")
    transport = str(info.get("transport") or "tcp")
    is_tcp = transport == "tcp"
    vision = bool(info.get("vision")) if is_tcp else False
    head_notice = f"{notice}\n\n" if notice else ""
    if is_tcp:
        text = pick(
            "<b>🔒 Режим TLS (Pro)</b>\n"
            f"{head_notice}"
            f"Домен: {_code(info.get('domain') or '—')} · Транспорт: {_code(transport)}\n"
            f"Активен: {_code(_tls_human_label(cur, vision, is_tcp=True))}\n\n"
            "• <b>TLS 1.2–1.3 + Vision</b> (по умолчанию) — максимальная маскировка и скорость\n"
            "• <b>Только TLS 1.2</b> — если провайдер режет TLS 1.3 (убирает Vision на TCP и возвращает при переключении обратно)\n"
            "• <b>Только TLS 1.3 + Vision</b> — строгий TLS 1.3\n\n"
            "<i>Пользователи с подпиской получат новые настройки в одно нажатие («Обновить подписку»). "
            "Прямые ссылки vless:// можно скопировать заново в разделе «Пользователи», если изменился Vision.</i>",
            "<b>🔒 TLS mode (Pro)</b>\n"
            f"{head_notice}"
            f"Domain: {_code(info.get('domain') or '—')} · Transport: {_code(transport)}\n"
            f"Active: {_code(_tls_human_label(cur, vision, is_tcp=True))}\n\n"
            "• <b>TLS 1.2–1.3 + Vision</b> (default) — maximum stealth &amp; speed\n"
            "• <b>TLS 1.2 only</b> — use if your ISP drops TLS 1.3 (removes Vision on TCP and restores it when switched back)\n"
            "• <b>TLS 1.3 only + Vision</b> — strict TLS 1.3\n\n"
            "<i>Subscription users get the new settings with one tap (“Update subscription”). "
            "Direct vless:// links can be re-copied in Users if Vision changed.</i>",
        )
    else:
        text = pick(
            "<b>🔒 Режим TLS (Pro)</b>\n"
            f"{head_notice}"
            f"Домен: {_code(info.get('domain') or '—')} · Транспорт: {_code(transport)}\n"
            f"Активен: {_code(_tls_human_label(cur, vision, is_tcp=False))}\n\n"
            "• <b>TLS 1.2–1.3</b> (по умолчанию) — максимальная маскировка и скорость\n"
            "• <b>Только TLS 1.2</b> — если провайдер режет TLS 1.3\n"
            "• <b>Только TLS 1.3</b> — строгий TLS 1.3\n\n"
            "<i>Пользователи с подпиской получат новые настройки в одно нажатие («Обновить подписку»).</i>",
            "<b>🔒 TLS mode (Pro)</b>\n"
            f"{head_notice}"
            f"Domain: {_code(info.get('domain') or '—')} · Transport: {_code(transport)}\n"
            f"Active: {_code(_tls_human_label(cur, vision, is_tcp=False))}\n\n"
            "• <b>TLS 1.2–1.3</b> (default) — maximum stealth &amp; speed\n"
            "• <b>TLS 1.2 only</b> — use if your ISP drops TLS 1.3\n"
            "• <b>TLS 1.3 only</b> — strict TLS 1.3\n\n"
            "<i>Subscription users get the new settings with one tap (“Update subscription”).</i>",
        )
    mark = lambda m: "✅ " if cur == m else ""
    btn_1213 = (
        pick("TLS 1.2–1.3 + Vision (по умолчанию)", "TLS 1.2–1.3 + Vision (default)")
        if is_tcp
        else pick("TLS 1.2–1.3 (по умолчанию)", "TLS 1.2–1.3 (default)")
    )
    btn_13 = (
        pick("Только TLS 1.3 + Vision", "TLS 1.3 only + Vision")
        if is_tcp
        else pick("Только TLS 1.3", "TLS 1.3 only")
    )
    rows = [
        [InlineKeyboardButton(
            text=f"{mark('1.2-1.3')}{btn_1213}",
            callback_data="tls:set:1.2-1.3",
        )],
        [InlineKeyboardButton(
            text=f"{mark('1.2')}" + pick("Только TLS 1.2 (если режут TLS 1.3)", "TLS 1.2 only (ISP drops)"),
            callback_data="tls:set:1.2",
        )],
        [InlineKeyboardButton(
            text=f"{mark('1.3')}{btn_13}",
            callback_data="tls:set:1.3",
        )],
    ]
    rows.extend(nav)
    return text, InlineKeyboardMarkup(inline_keyboard=rows)


@router.message(Command("tls"))
@admin_only
async def cmd_tls(message: Message) -> None:
    try:
        info = await get_rpc().call("tls.get", {})
    except (RpcError, RpcTransportError) as exc:
        await message.answer(
            pick(
                f"<b>🔒 Режим TLS (Pro)</b>\nНе удалось получить статус TLS: {_code(exc)}",
                f"<b>🔒 TLS mode (Pro)</b>\nCould not fetch TLS status: {_code(exc)}",
            ),
            parse_mode="HTML",
            reply_markup=_error_nav_kb("m:tls", back_text=pick("⬅️ Прокси / VPN", "⬅️ Proxy / VPN"), back_cb="m:vpn"),
        )
        return
    text, kb = _tls_view(info if isinstance(info, dict) else {})
    await message.answer(text, parse_mode="HTML", reply_markup=kb)


@router.callback_query(F.data == "m:tls")
@admin_only
async def cb_tls(call: CallbackQuery) -> None:
    if call.message is None:
        await safe_answer_cb(call, stale_menu_text(), show_alert=True)
        return
    try:
        info = await get_rpc().call("tls.get", {})
    except (RpcError, RpcTransportError) as exc:
        await safe_edit_text(
            call.message,
            pick(
                f"<b>🔒 Режим TLS (Pro)</b>\nНе удалось получить статус TLS: {_code(exc)}",
                f"<b>🔒 TLS mode (Pro)</b>\nCould not fetch TLS status: {_code(exc)}",
            ),
            parse_mode="HTML",
            reply_markup=_error_nav_kb("m:tls", back_text=pick("⬅️ Прокси / VPN", "⬅️ Proxy / VPN"), back_cb="m:vpn"),
        )
        await safe_answer_cb(call)
        return
    text, kb = _tls_view(info if isinstance(info, dict) else {})
    await safe_edit_text(call.message, text, parse_mode="HTML", reply_markup=kb)
    await safe_answer_cb(call)


@router.callback_query(F.data.startswith("tls:set:"))
@admin_only
async def cb_tls_set(call: CallbackQuery) -> None:
    if call.message is None:
        await safe_answer_cb(call, stale_menu_text(), show_alert=True)
        return
    target = (call.data or "").split("tls:set:", 1)[-1].strip()
    try:
        info = await get_rpc().call("tls.set", {"tls_version": target})
    except RpcError as exc:
        await safe_answer_cb(
            call,
            _alert_text(pick("Ошибка смены TLS", "TLS update failed"), exc.message),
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
    info_dict = info if isinstance(info, dict) else {}
    is_tcp = (info_dict.get("transport") or "tcp") == "tcp"
    label = _tls_human_label(target, info_dict.get("vision"), is_tcp=is_tcp)
    notice = pick(
        f"✅ Переключено на {_code(label)}",
        f"✅ Switched to {_code(label)}",
    )
    text, kb = _tls_view(info_dict, notice=notice)
    await safe_edit_text(call.message, text, parse_mode="HTML", reply_markup=kb)
    await safe_answer_cb(call, pick(f"Режим TLS: {target}", f"TLS mode: {target}"))


# ---------------------------------------------------------------------------
# Manage
# ---------------------------------------------------------------------------


@router.callback_query(F.data == "m:manage")
@admin_only
async def cb_manage(call: CallbackQuery) -> None:
    if call.message is None:
        await safe_answer_cb(call, stale_menu_text(), show_alert=True)
        return
    rows = [
        [InlineKeyboardButton(text=pick("🔐 Доступ к панели", "🔐 Panel access"), callback_data="m:panel")],
        [InlineKeyboardButton(text=pick("🤖 Админы бота", "🤖 Bot admins"), callback_data="m:adm")],
        [InlineKeyboardButton(text=pick("📜 Журнал действий", "📜 Audit log"), callback_data="sys:audit")],
        [InlineKeyboardButton(text=pick("🌐 Сайт-маскировка / шаблон", "🌐 Cover site / template"), callback_data="m:site")],
        [InlineKeyboardButton(text=pick("🌐 Язык / Language", "🌐 Language / Язык"), callback_data="m:lang")],
        [InlineKeyboardButton(text=pick("🧰 Восстановление (SSH)", "🧰 Repair (SSH)"), callback_data="m:ssh:repair")],
        [InlineKeyboardButton(text=pick("💾 Резервная копия (SSH)", "💾 Backup (SSH)"), callback_data="m:ssh:backup")],
        [InlineKeyboardButton(text=pick("⬆️ Обновление goVLESS + 3X-UI (goinstall)", "⬆️ Update goVLESS + 3X-UI (goinstall)"), callback_data="m:ssh:update")],
        [InlineKeyboardButton(text=pick("🗑 Удаление (SSH)", "🗑 Remove (SSH)"), callback_data="m:ssh:remove")],
    ]
    rows.extend(_section_nav_rows())
    await safe_edit_text(
        call.message,
        pick(
            "<b>Управление</b>\n"
            "Повседневные действия доступны здесь. Критические и ремонтные операции "
            "остаются в SSH, пока для них не сделан безопасный RPC-сценарий.",
            "<b>Manage</b>\n"
            "Daily actions are available here. Destructive or repair operations "
            "stay in SSH until their RPC path is fully safe.",
        ),
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=rows),
    )
    await safe_answer_cb(call)


@router.callback_query(F.data.startswith("m:ssh:"))
@admin_only
async def cb_ssh_only(call: CallbackQuery) -> None:
    if call.message is None:
        await safe_answer_cb(call, stale_menu_text(), show_alert=True)
        return
    action = (call.data or "").split(":", 2)[-1]
    labels_ru = {
        "mode": "Смена режима Lite ↔ Pro",
        "repair": "Восстановление",
        "backup": "Резервная копия",
        "update": "Обновление goVLESS + 3X-UI",
        "remove": "Удаление",
    }
    labels_en = {
        "mode": "Mode switch Lite ↔ Pro",
        "repair": "Repair",
        "backup": "Backup",
        "update": "Update goVLESS + 3X-UI",
        "remove": "Remove",
    }
    label_ru = labels_ru.get(action, action)
    label_en = labels_en.get(action, action)
    # The SSH menu has no «update» item at all: goVLESS (and the 3X-UI it
    # manages) is updated by goInstaller. Pointing people to a non-existent
    # menu entry sent them hunting through every submenu (QA U-07).
    if action == "update":
        body = pick(
            "<b>Обновление goVLESS + 3X-UI</b>\n"
            "Выполните на сервере по SSH:\n"
            "<code>goinstall</code> → goVLESS pro → та же ветка (main), или\n"
            "<code>goinstall --install govless pro main</code> "
            "(<code>lite</code> для Lite).\n\n"
            "Клиенты, сертификат и сайт сохраняются; 3X-UI обновляется "
            "вместе с goVLESS.",
            "<b>Update goVLESS + 3X-UI</b>\n"
            "Run on the server over SSH:\n"
            "<code>goinstall</code> → goVLESS pro → the same branch (main), or\n"
            "<code>goinstall --install govless pro main</code> "
            "(<code>lite</code> for Lite).\n\n"
            "Clients, the certificate and the site are kept; 3X-UI is updated "
            "together with goVLESS.",
        )
    else:
        body = pick(
            f"<b>{_esc(label_ru)}</b>\n"
            "Эта операция сейчас доступна в SSH-меню (<code>govless</code>).\n\n"
            "В Telegram она появится после добавления безопасного RPC-сценария "
            "с отчётом о статусе и подтверждением.",
            f"<b>{_esc(label_en)}</b>\n"
            "This operation is available in the SSH menu (<code>govless</code>) now.\n\n"
            "Telegram will expose it after the backend has a safe RPC flow, "
            "status reporting, and typed confirmation where needed.",
        )
    back_btn = (
        InlineKeyboardButton(
            text=pick("⬅️ Прокси / VPN", "⬅️ Proxy / VPN"),
            callback_data="m:vpn",
        )
        if action == "mode"
        else InlineKeyboardButton(
            text=pick("🛠 Назад в Управление", "🛠 Back to Manage"),
            callback_data="m:manage",
        )
    )
    await safe_edit_text(
        call.message,
        body,
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup(
            inline_keyboard=[
                [back_btn],
                [InlineKeyboardButton(text=pick("🏠 Главное меню", "🏠 Main menu"), callback_data="m:main")],
            ]
        ),
    )
    await safe_answer_cb(call)


# ---------------------------------------------------------------------------
# Panel access
# ---------------------------------------------------------------------------


def _panel_view(info: dict[str, Any]) -> tuple[str, InlineKeyboardMarkup]:
    listen = str(info.get("listen") or "")
    is_ssh_only = listen == "127.0.0.1" or info.get("mode") == "ssh-only"
    listen_val = listen or "?"
    raw_port = info.get("port")
    port_val = "?" if raw_port is None or raw_port == "" else str(raw_port)
    url_val = info.get("url") or "?"
    status_badge = (
        pick("🔒 Только SSH (localhost)", "🔒 SSH-only (localhost)")
        if is_ssh_only
        else pick("🌐 Публичный доступ", "🌐 Public")
    )
    ssh_hint = (
        pick(
            f"\nSSH-туннель: <code>ssh -L {_esc(port_val)}:127.0.0.1:{_esc(port_val)} root@&lt;сервер&gt;</code>",
            f"\nSSH tunnel: <code>ssh -L {_esc(port_val)}:127.0.0.1:{_esc(port_val)} root@&lt;server&gt;</code>",
        )
        if is_ssh_only and port_val != "?"
        else ""
    )
    rows = [
        [
            InlineKeyboardButton(
                text=(
                    pick("🌐 Публичный доступ", "🌐 Public access")
                    if is_ssh_only
                    else pick("🔒 Только SSH", "🔒 SSH-only")
                ),
                callback_data="m:panel:public" if is_ssh_only else "m:panel:ssh",
            )
        ],
        [InlineKeyboardButton(text=pick("👥 Пользователи / Клиенты", "👥 Users / Clients"), callback_data="m:cli")],
        [InlineKeyboardButton(text=pick("🛠 Назад в Управление", "🛠 Back to Manage"), callback_data="m:manage")],
        [InlineKeyboardButton(text=pick("🏠 Главное меню", "🏠 Main menu"), callback_data="m:main")],
    ]
    text = pick(
        "<b>Доступ к панели</b>\n"
        f"Статус: {status_badge}\n"
        f"Адрес: {_code(listen_val)}\n"
        f"Порт:  {_code(port_val)}\n"
        f"URL:   {_code(url_val)}{ssh_hint}\n\n"
        "Режим «Только SSH» привязывает панель 3X-UI к localhost и перезапускает x-ui.",
        "<b>Panel access</b>\n"
        f"Status: {status_badge}\n"
        f"Listen: {_code(listen_val)}\n"
        f"Port:   {_code(port_val)}\n"
        f"URL:    {_code(url_val)}{ssh_hint}\n\n"
        "SSH-only binds the 3X-UI panel to localhost and restarts x-ui.",
    )
    return text, InlineKeyboardMarkup(inline_keyboard=rows)


async def _refresh_panel_message(message: Any) -> None:
    if message is None:
        return
    try:
        info = await get_rpc().call("panel.access_get", {})
    except (RpcError, RpcTransportError) as exc:
        LOG.debug("panel message refresh failed: %s", exc)
        return
    if not isinstance(info, dict):
        return
    text, kb = _panel_view(info)
    await safe_edit_text(message, text, parse_mode="HTML", reply_markup=kb)


@router.callback_query(F.data == "m:panel")
@admin_only
async def cb_panel(call: CallbackQuery) -> None:
    await _render_panel(call)


async def _render_panel(
    call: CallbackQuery, *, answer_text: Optional[str] = None
) -> None:
    if call.message is None:
        await safe_answer_cb(
            call,
            answer_text or stale_menu_text(),
            show_alert=(answer_text is None),
        )
        return
    try:
        info = await get_rpc().call("panel.access_get", {})
    except (RpcError, RpcTransportError) as exc:
        await safe_edit_text(
            call.message,
            pick(
                f"Не удалось получить настройки доступа к панели: {_code(exc)}",
                f"Could not fetch panel access: {_code(exc)}",
            ),
            parse_mode="HTML",
            reply_markup=_error_nav_kb(
                "m:panel",
                back_text=pick("🛠 Назад в Управление", "🛠 Back to Manage"),
                back_cb="m:manage",
            ),
        )
        await safe_answer_cb(call, answer_text)
        return
    text, kb = _panel_view(info if isinstance(info, dict) else {})
    await safe_edit_text(call.message, text, parse_mode="HTML", reply_markup=kb)
    await safe_answer_cb(call, answer_text)


@router.callback_query(F.data == "m:panel:public")
@admin_only
async def cb_panel_public(call: CallbackQuery) -> None:
    try:
        await get_rpc().call("panel.access_set", {"mode": "public"})
    except (RpcError, RpcTransportError) as exc:
        await safe_answer_cb(
            call,
            _alert_text(pick("Ошибка доступа к панели", "Panel access failed"), exc),
            show_alert=True,
        )
        return
    await _render_panel(
        call,
        answer_text=pick("Доступ к панели: публичный.", "Panel access is public."),
    )


@router.callback_query(F.data == "m:panel:ssh")
@admin_only
async def cb_panel_ssh(call: CallbackQuery) -> None:
    if call.message is None:
        await safe_answer_cb(call, stale_menu_text(), show_alert=True)
        return
    panel_msg = call.message
    try:
        result = await get_rpc().call("panel.access_set", {"mode": "ssh-only"})
    except RpcError as exc:
        if exc.code == 412 and isinstance(exc.data, dict) and exc.data.get("needs_confirm"):
            await start_confirm(
                call,
                action_key="panel_lockout",
                context={
                    "confirm_token": exc.data.get("confirm_token"),
                    "ttl": exc.data.get("ttl"),
                    "on_success": lambda: _refresh_panel_message(panel_msg),
                },
            )
            return
        await safe_answer_cb(
            call,
            _alert_text(pick("Ошибка доступа к панели", "Panel access failed"), exc.message),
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
    if isinstance(result, dict) and result.get("needs_confirm"):
        await start_confirm(
            call,
            action_key="panel_lockout",
            context={
                "confirm_token": result.get("confirm_token"),
                "ttl": result.get("ttl"),
                "on_success": lambda: _refresh_panel_message(panel_msg),
            },
        )
        return
    await _render_panel(
        call,
        answer_text=pick("Доступ к панели: только SSH.", "Panel access is SSH-only."),
    )


# ---------------------------------------------------------------------------
# Bot admins
# ---------------------------------------------------------------------------


@router.callback_query(F.data == "m:adm")
@admin_only
async def cb_admins(call: CallbackQuery) -> None:
    if call.message is None:
        await safe_answer_cb(call, stale_menu_text(), show_alert=True)
        return
    try:
        admins = await get_rpc().call("admin.list", {})
    except (RpcError, RpcTransportError) as exc:
        await safe_edit_text(
            call.message,
            pick(
                f"Не удалось получить список админов: {_code(exc)}",
                f"Could not fetch admins: {_code(exc)}",
            ),
            parse_mode="HTML",
            reply_markup=_error_nav_kb(
                "m:adm",
                back_text=pick("🛠 Назад в Управление", "🛠 Back to Manage"),
                back_cb="m:manage",
            ),
        )
        await safe_answer_cb(call)
        return
    cur_uid = str(call.from_user.id) if call.from_user is not None else ""
    you_tag = pick(" (вы)", " (you)")
    if not admins:
        body = pick(
            "<b>Админы бота</b>\nАдминистраторы пока не привязаны.",
            "<b>Bot admins</b>\nNo admins claimed yet.",
        )
    else:
        body = pick("<b>Админы бота</b>\n", "<b>Bot admins</b>\n") + "\n".join(
            f"• {_code(tg)}{you_tag if str(tg) == cur_uid else ''}" for tg in admins
        )
    body += pick(
        "\n\nДобавить админа:\n<code>/invite &lt;telegram_id&gt;</code>",
        "\n\nAdd admin:\n<code>/invite &lt;telegram_id&gt;</code>",
    )
    await safe_edit_text(
        call.message,
        body,
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup(
            inline_keyboard=[
                [InlineKeyboardButton(text=pick("🛠 Назад в Управление", "🛠 Back to Manage"), callback_data="m:manage")],
                [InlineKeyboardButton(text=pick("🏠 Главное меню", "🏠 Main menu"), callback_data="m:main")],
            ]
        ),
    )
    await safe_answer_cb(call)


# ---------------------------------------------------------------------------
# About / System
# ---------------------------------------------------------------------------


@router.callback_query(F.data.in_({"m:about", "m:sys"}))
@admin_only
async def cb_about(call: CallbackQuery) -> None:
    if call.message is None:
        await safe_answer_cb(call, stale_menu_text(), show_alert=True)
        return
    status = await _status()
    tunnel = await _tunnel()
    tunnel_url = tunnel.get("url")
    not_active = pick("не активно", "not active")
    version_val = status.get("version") or "?"
    mode_val = status.get("mode") or "?"
    transport_val = status.get("transport") or "?"
    text = pick(
        "<b>О goVLESS</b>\n"
        f"Версия: {_code(version_val)}\n"
        f"Режим: {_code(mode_val)}\n"
        f"Транспорт: {_code(transport_val)}\n"
        f"Веб-меню: {_code(tunnel_url or not_active)}\n\n"
        "Telegram-бот повторяет структуру SSH-меню и даёт доступ к частым действиям "
        "с клиентами 3X-UI: ссылки, QR, подписки, трафик, включение и отключение.",
        "<b>About goVLESS</b>\n"
        f"Version: {_code(version_val)}\n"
        f"Mode: {_code(mode_val)}\n"
        f"Transport: {_code(transport_val)}\n"
        f"Web menu: {_code(tunnel_url or not_active)}\n\n"
        "The Telegram bot mirrors the main SSH menu and exposes the common "
        "3X-UI client actions: links, QR, subscriptions, traffic, enable/disable.",
    )
    rows = [
        [InlineKeyboardButton(text=pick("📊 Полный статус", "📊 Full status"), callback_data="m:over:about")],
        [InlineKeyboardButton(text=pick("📜 Журнал действий", "📜 Audit log"), callback_data="sys:audit:about")],
        [InlineKeyboardButton(text=pick("🌐 Язык / Language", "🌐 Language / Язык"), callback_data="m:lang")],
    ]
    rows.extend(_section_nav_rows())
    await safe_edit_text(
        call.message,
        text,
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=rows),
    )
    await safe_answer_cb(call)


def _fmt_audit_ts(ts: Any) -> str:
    if isinstance(ts, (int, float)):
        try:
            return datetime.fromtimestamp(ts, tz=timezone.utc).strftime(
                "%Y-%m-%d %H:%M:%S UTC"
            )
        except (ValueError, OverflowError, OSError):
            return str(ts)
    return "?" if ts is None else str(ts)


@router.callback_query(F.data.in_({"sys:audit", "sys:audit:manage", "sys:audit:about"}))
@admin_only
async def cb_sys_audit(call: CallbackQuery) -> None:
    if call.message is None:
        await safe_answer_cb(call, stale_menu_text(), show_alert=True)
        return
    cb_data = call.data or "sys:audit"
    parts = cb_data.split(":")
    origin = parts[2] if len(parts) > 2 else "manage"
    if origin == "about":
        back_text = pick("⬅️ О системе", "⬅️ About")
        back_cb = "m:about"
    else:
        back_text = pick("🛠 Назад в Управление", "🛠 Back to Manage")
        back_cb = "m:manage"
    try:
        rows = await get_rpc().call("audit.tail", {"limit": 20})
    except (RpcError, RpcTransportError) as exc:
        await safe_edit_text(
            call.message,
            pick(
                f"Не удалось загрузить журнал: {_code(exc)}",
                f"Audit fetch failed: {_code(exc)}",
            ),
            parse_mode="HTML",
            reply_markup=_error_nav_kb(cb_data, back_text=back_text, back_cb=back_cb),
        )
        await safe_answer_cb(call)
        return
    if not rows:
        body = pick("Записей в журнале пока нет.", "No audit entries yet.")
    else:
        audit_lines = [pick("<b>Последние записи журнала</b>", "<b>Last audit entries</b>")]
        for r in rows:
            raw_t = str(r.get("target") or "")
            if len(raw_t) > 200:
                raw_t = raw_t[:197] + "..."
            when = _fmt_audit_ts(r.get("ts"))
            cand = (
                f"{_code(when)} tg={_esc(str(r.get('admin_tg', '?'))[:64])} "
                f"{_esc(str(r.get('action', '?'))[:120])} {_esc(raw_t)}"
            )
            if sum(len(x) + 1 for x in audit_lines) + len(cand) > 3900:
                break
            audit_lines.append(cand)
        body = "\n".join(audit_lines)
    await safe_edit_text(
        call.message,
        body,
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup(
            inline_keyboard=[
                [InlineKeyboardButton(text=pick("🔄 Обновить", "🔄 Refresh"), callback_data=cb_data)],
                [InlineKeyboardButton(text=back_text, callback_data=back_cb)],
                [InlineKeyboardButton(text=pick("🏠 Главное меню", "🏠 Main menu"), callback_data="m:main")],
            ]
        ),
    )
    await safe_answer_cb(call)
