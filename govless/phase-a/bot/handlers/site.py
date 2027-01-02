# goVLESS — Copyright (c) 2025-2026 potap1978. All rights reserved.
# Licensed under the goVLESS Source-Available License (see the LICENSE file).
# Redistribution, mirroring, or republishing in any form — whole or partial,
# modified or not — is prohibited without prior written permission.

"""
Cover site (Pro) template picker — the same 33 000+ verified static sites as
the SSH menu (`govless → 1 → 5`), driven through govlessctl RPC:

  site.template_status / categories / list / get / random / apply / job

Applying runs as a background job in the daemon (a clone can take 30-180 s,
longer than the 30 s RPC timeout), so the bot polls `site.template_job` and
edits one message with progress until the job finishes.

Callback-data scheme (each ≤ 64 bytes):
  m:site                    → status screen (Pro only; Lite gets a hint)
  st:cat                    → category list
  st:l:<cat>:<page>         → templates of a category, page N (8 per page)
  st:v:<key>:<cat>:<page>   → template card; key = sha1(id)[:12], cat "_" = none
  st:a:<key>                → apply the template
  st:rnd                    → random template card
  st:stub                   → ask before installing the built-in stub page
  st:stubgo                 → install the stub page
  st:bk                     → site backups
  st:bk:<key>               → ask before restoring backup (key = sha1(name)[:12])
  st:bkgo:<key>             → restore backup by deterministic key
  st:noop                   → no-op pagination indicator
  st:job                    → refresh the running job

Commands:
  /site                     → status
  /site <word>              → search templates by name / id
  /siteurl <https url>      → deploy a custom template from a public git repo

Stateless: every screen re-fetches from govlessctl; short keys are resolved
by the daemon (site.template_get {key}), nothing is cached in the bot.
"""

from __future__ import annotations

import asyncio
import hashlib
import html
import logging
import time
from typing import Any, Dict, List, Optional

from aiogram import F, Router
from aiogram.filters import Command, CommandObject
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
)

from common import admin_only, clamp_html_escaped, get_rpc, safe_answer_cb, safe_edit_text
from i18n import get_lang, is_ru, pick, plural_en, plural_ru, stale_menu_text
from rpc import RpcError, RpcTransportError

LOG = logging.getLogger(__name__)

router = Router(name="site")

PAGE_SIZE = 8
JOB_POLL_SECONDS = 3
JOB_EDIT_EVERY = 6          # seconds between progress edits (Telegram flood-safe)
JOB_MAX_WAIT = 480          # daemon kills the job at 420 s; give it a little slack


def _esc(value: Any) -> str:
    return html.escape("" if value is None else str(value))


def _code(value: Any) -> str:
    return f"<code>{_esc(value)}</code>"


def _alert(prefix: str, exc: Exception) -> str:
    text = f"{prefix}: {exc}"
    return text if len(text) <= 190 else text[:187] + "..."


def _nav_rows(*, lang: Optional[str] = None) -> List[List[InlineKeyboardButton]]:
    return [
        [InlineKeyboardButton(text=pick("🌐 Сайт-маскировка", "🌐 Cover site", lang=lang), callback_data="m:site")],
        [InlineKeyboardButton(text=pick("🏠 Главное меню", "🏠 Main menu", lang=lang), callback_data="m:main")],
    ]


def _is_safe_http_url(url: Any) -> bool:
    if not isinstance(url, str):
        return False
    s = url.strip()
    if not (s.startswith("https://") or s.startswith("http://")):
        return False
    if any(ch.isspace() for ch in s):
        return False
    host_part = s.split("://", 1)[1].split("/", 1)[0]
    return bool(host_part)


def _tpl_button_text(t: Dict[str, Any], max_len: int = 60) -> str:
    name = str(t.get("name") or t.get("id") or "?")
    src = str(t.get("source") or "").strip()
    suffix = f" [{src}]" if src else ""
    budget = max_len - len(suffix)
    if budget < 8:
        return f"{name}{suffix}"[:max_len]
    if len(name) > budget:
        name = name[: budget - 1] + "…"
    return f"{name}{suffix}"


def _backup_button_text(b: Dict[str, Any], max_len: int = 60) -> str:
    name = str(b.get("name") or "?")
    suffix = f" · {_fmt_size(b.get('size'))}"
    prefix = "↩️ "
    budget = max_len - len(prefix) - len(suffix)
    if budget < 8:
        return f"{prefix}{name}{suffix}"[:max_len]
    if len(name) > budget:
        name = name[: budget - 1] + "…"
    return f"{prefix}{name}{suffix}"


# ---------------------------------------------------------------------------
# RPC helpers
# ---------------------------------------------------------------------------


async def _status() -> Dict[str, Any]:
    res = await get_rpc().call("site.template_status", {})
    return res if isinstance(res, dict) else {}


def _current_line(st: Dict[str, Any]) -> str:
    cur = st.get("current") or {}
    kind = cur.get("kind")
    if not cur:
        return pick("сайта нет (каталог пуст)", "no site (web root is empty)")
    if kind == "stub":
        return pick("стандартная заглушка", "built-in stub page")
    if kind == "custom":
        return pick(
            f"свой из Git: {_esc(cur.get('source_url') or cur.get('id'))}",
            f"custom from Git: {_esc(cur.get('source_url') or cur.get('id'))}",
        )
    if kind == "catalog":
        t = cur.get("template") or {}
        if t:
            return f"{_esc(t.get('name'))} <i>[{_esc(t.get('source'))}]</i>\n{_code(t.get('id'))}"
        return _code(cur.get("id"))
    return pick(
        f"неизвестен ({_esc(cur.get('id'))})",
        f"unknown ({_esc(cur.get('id'))})",
    )


def _job_line(job: Optional[Dict[str, Any]]) -> str:
    if not job:
        return ""
    state = job.get("state")
    if state == "running":
        el = max(0, int(time.time()) - int(job.get("started_ts") or time.time()))
        return pick(
            f"\n⏳ Применяю {_esc(job.get('name') or job.get('target'))}… {el} сек",
            f"\n⏳ Applying {_esc(job.get('name') or job.get('target'))}… {el}s",
        )
    if state == "done":
        return pick(
            f"\n✅ Последняя смена: {_esc(job.get('name') or job.get('template_id'))}",
            f"\n✅ Last change: {_esc(job.get('name') or job.get('template_id'))}",
        )
    if state == "failed":
        return pick(
            f"\n❌ Последняя смена не удалась ({_esc(job.get('error_code') or 'ошибка')}): "
            f"{_esc(job.get('error') or '')}",
            f"\n❌ Last change failed ({_esc(job.get('error_code') or 'error')}): "
            f"{_esc(job.get('error') or '')}",
        )
    return ""


def _status_text(st: Dict[str, Any]) -> str:
    if not st.get("available"):
        return pick(
            "<b>🌐 Сайт-маскировка</b>\n"
            f"Режим: {_code(st.get('mode', '?'))}\n\n"
            "Сайт-маскировка доступен только в режиме <b>Pro</b> — свой домен + TLS "
            "с настоящим сайтом.\n"
            "Переключить режим можно в SSH: <code>govless → 1 → 4</code>.",
            "<b>🌐 Cover site</b>\n"
            f"Mode: {_code(st.get('mode', '?'))}\n\n"
            "The cover (masquerade) site exists only in <b>Pro</b> mode — your own "
            "domain + TLS with a real website behind it.\n"
            "Switch modes in SSH: <code>govless → 1 → 4</code>.",
        )
    cat = st.get("catalog") or {}
    lines = [
        pick("<b>🌐 Сайт-маскировка</b>", "<b>🌐 Cover site</b>"),
        pick(f"Домен: {_code(st.get('domain'))}", f"Domain: {_code(st.get('domain'))}"),
        pick(f"Сайт: {_esc(st.get('site_url'))}", f"Site: {_esc(st.get('site_url'))}"),
        pick(f"Шаблон: {_current_line(st)}", f"Template: {_current_line(st)}"),
    ]
    if cat.get("ok"):
        total_t = cat.get("total")
        total_c = cat.get("categories")
        lines.append(
            pick(
                f"Каталог: {_esc(total_t)} {plural_ru(total_t, 'проверенный шаблон', 'проверенных шаблона', 'проверенных шаблонов')} · "
                f"{_esc(total_c)} {plural_ru(total_c, 'категория', 'категории', 'категорий')}",
                f"Catalog: {_esc(total_t)} {plural_en(total_t, 'verified template', 'verified templates')} · "
                f"{_esc(total_c)} {plural_en(total_c, 'category', 'categories')}",
            )
        )
    else:
        lines.append(
            pick(
                f"Каталог: ❌ {_esc(cat.get('error') or 'недоступен')}",
                f"Catalog: ❌ {_esc(cat.get('error') or 'not available')}",
            )
        )
    lines.append(_job_line(st.get("job")))
    lines.append(
        pick(
            "\nВыберите категорию, попробуйте случайный шаблон или отправьте <code>/site слово</code> для поиска.",
            "\nPick a category, try a random one, or send <code>/site word</code> to search.",
        )
    )
    return "\n".join(l for l in lines if l is not None)


def _status_kb(st: Dict[str, Any]) -> InlineKeyboardMarkup:
    rows: List[List[InlineKeyboardButton]] = []
    if st.get("available"):
        job = st.get("job") or {}
        if job.get("state") == "running":
            rows.append([InlineKeyboardButton(text=pick("⏳ Обновить статус задачи", "⏳ Refresh job status"), callback_data="st:job")])
        rows.append([
            InlineKeyboardButton(text=pick("📂 Категории", "📂 Categories"), callback_data="st:cat"),
            InlineKeyboardButton(text=pick("🎲 Случайный", "🎲 Random"), callback_data="st:rnd"),
        ])
        rows.append([InlineKeyboardButton(text=pick("⏭ Стандартная заглушка", "⏭ Built-in stub page"), callback_data="st:stub")])
        if st.get("backups"):
            rows.append([InlineKeyboardButton(text=pick("↩️ Предыдущие сайты (бэкапы)", "↩️ Previous sites (backups)"), callback_data="st:bk")])
        rows.append([InlineKeyboardButton(text=pick("🔄 Обновить", "🔄 Refresh"), callback_data="m:site")])
    rows.append([InlineKeyboardButton(text=pick("🏠 Главное меню", "🏠 Main menu"), callback_data="m:main")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


async def _render_status(call: CallbackQuery) -> None:
    if call.message is None:
        await safe_answer_cb(call, stale_menu_text(), show_alert=True)
        return
    try:
        st = await _status()
    except (RpcError, RpcTransportError) as exc:
        await safe_edit_text(
            call.message,
            pick(
                f"<b>🌐 Сайт-маскировка</b>\nНе удалось получить статус: {_code(exc)}",
                f"<b>🌐 Cover site</b>\nCould not fetch status: {_code(exc)}",
            ),
            parse_mode="HTML",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=_nav_rows()),
        )
        await safe_answer_cb(call)
        return
    await safe_edit_text(
        call.message,
        _status_text(st),
        parse_mode="HTML",
        reply_markup=_status_kb(st),
        disable_web_page_preview=True,
    )
    await safe_answer_cb(call)


BUSY_TEXT = "Busy: a template change is already running — wait for it to finish, then try again."


def _busy_text(*, lang: Optional[str] = None) -> str:
    return pick(
        "Занято: смена шаблона уже выполняется — дождитесь завершения и попробуйте снова.",
        BUSY_TEXT,
        lang=lang,
    )


def _pro_only_text(*, lang: Optional[str] = None) -> str:
    return pick(
        "Сайт-маскировка доступен только в режиме Pro (свой домен + TLS). Переключить режим можно в SSH: govless → 1 → 4.",
        "Cover site is available in Pro mode only (own domain + TLS). Switch modes in SSH: govless → 1 → 4.",
        lang=lang,
    )


def _rpc_error_text(prefix: str, exc: RpcError, *, lang: Optional[str] = None) -> str:
    if exc.code == 409:
        is_busy = (
            (isinstance(exc.data, dict) and bool(exc.data.get("job")))
            or "already running" in str(exc.message).lower()
        )
        if is_busy:
            return _busy_text(lang=lang)
        is_pro_only = (
            (isinstance(exc.data, dict) and exc.data.get("reason") == "pro_only")
            or "pro mode" in str(exc.message).lower()
        )
        if is_pro_only:
            return _pro_only_text(lang=lang)
    return _alert(prefix, exc)


# ---------------------------------------------------------------------------
# Status
# ---------------------------------------------------------------------------


@router.callback_query(F.data.in_({"m:site", "st:job"}))
@admin_only
async def cb_site(call: CallbackQuery) -> None:
    await _render_status(call)


@router.message(Command("site"))
@admin_only
async def cmd_site(message: Message, command: CommandObject) -> None:
    word = (command.args or "").strip()
    if not word:
        try:
            st = await _status()
        except (RpcError, RpcTransportError) as exc:
            await message.answer(
                pick(
                    f"Не удалось получить статус: {_code(exc)}",
                    f"Could not fetch status: {_code(exc)}",
                ),
                parse_mode="HTML",
                reply_markup=InlineKeyboardMarkup(inline_keyboard=_nav_rows()),
            )
            return
        await message.answer(_status_text(st), parse_mode="HTML", reply_markup=_status_kb(st),
                             disable_web_page_preview=True)
        return
    await _send_search(message, word)


async def _send_search(message: Message, word: str) -> None:
    shown_word = word if len(word) <= 64 else word[:64] + "…"
    shown_code = f"<code>{clamp_html_escaped(shown_word, 256)}</code>"
    try:
        res = await get_rpc().call("site.template_list", {"q": word[:64], "page": 0, "per": PAGE_SIZE})
    except (RpcError, RpcTransportError) as exc:
        await message.answer(
            _esc(_alert(pick("Ошибка поиска", "Search failed"), exc)),
            parse_mode="HTML",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=_nav_rows()),
        )
        return
    items = res.get("items") or []
    if not items:
        await message.answer(
            pick(
                f"По запросу {shown_code} ничего не найдено. Попробуйте другое слово или откройте категории.",
                f"Nothing found for {shown_code}. Try another word or browse categories.",
            ),
            parse_mode="HTML",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text=pick("📂 Категории", "📂 Categories"), callback_data="st:cat")],
                *_nav_rows(),
            ]),
        )
        return
    rows = [
        [InlineKeyboardButton(
            text=_tpl_button_text(t),
            callback_data=f"st:v:{t.get('key')}:_:0",
        )]
        for t in items
    ]
    rows.append([InlineKeyboardButton(text=pick("📂 Категории", "📂 Categories"), callback_data="st:cat")])
    rows.extend(_nav_rows())
    more = (
        ""
        if res.get("total", 0) <= PAGE_SIZE
        else pick(
            f" (первые {PAGE_SIZE} из {res.get('total')} — уточните запрос)",
            f" (first {PAGE_SIZE} of {res.get('total')} — refine the word)",
        )
    )
    await message.answer(
        pick("<b>Поиск:</b> ", "<b>Search:</b> ") + f"{shown_code}{_esc(more)}",
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=rows),
    )


# ---------------------------------------------------------------------------
# Categories / list
# ---------------------------------------------------------------------------


@router.callback_query(F.data == "st:cat")
@admin_only
async def cb_categories(call: CallbackQuery) -> None:
    if call.message is None:
        await safe_answer_cb(call, stale_menu_text(), show_alert=True)
        return
    try:
        cats = await get_rpc().call("site.template_categories", {})
    except (RpcError, RpcTransportError) as exc:
        await safe_edit_text(
            call.message,
            pick(
                f"Не удалось получить категории: {_code(exc)}",
                f"Could not fetch categories: {_code(exc)}",
            ),
            parse_mode="HTML",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=_nav_rows()),
        )
        await safe_answer_cb(call)
        return
    ru = is_ru()
    rows: List[List[InlineKeyboardButton]] = []
    row: List[InlineKeyboardButton] = []
    for c in cats or []:
        cname = (c.get("name") or c.get("name_en")) if ru else (c.get("name_en") or c.get("name"))
        row.append(InlineKeyboardButton(
            text=f"{cname} ({c.get('count')})"[:40],
            callback_data=f"st:l:{c.get('id')}:0",
        ))
        if len(row) == 2:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    rows.extend(_nav_rows())
    await safe_edit_text(
        call.message,
        pick(
            "<b>📂 Категории шаблонов</b>\nВыберите категорию — список разбит по 8 на страницу.\n"
            "Поиск по названию: <code>/site слово</code>",
            "<b>📂 Template categories</b>\nPick one — the list is paged, 8 per page.\n"
            "Search by name: <code>/site word</code>",
        ),
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=rows),
    )
    await safe_answer_cb(call)


@router.callback_query(F.data == "st:noop")
@admin_only
async def cb_noop(call: CallbackQuery) -> None:
    await safe_answer_cb(call)


@router.callback_query(F.data.startswith("st:l:"))
@admin_only
async def cb_list(call: CallbackQuery) -> None:
    if call.message is None:
        await safe_answer_cb(call, stale_menu_text(), show_alert=True)
        return
    parts = (call.data or "").split(":")
    cat = parts[2] if len(parts) > 2 else ""
    try:
        page = int(parts[3]) if len(parts) > 3 else 0
    except ValueError:
        page = 0
    try:
        res = await get_rpc().call("site.template_list", {"category": cat, "page": page, "per": PAGE_SIZE})
    except (RpcError, RpcTransportError) as exc:
        await safe_edit_text(
            call.message,
            pick(
                f"Не удалось получить шаблоны: {_code(exc)}",
                f"Could not fetch templates: {_code(exc)}",
            ),
            parse_mode="HTML",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text=pick("📂 Категории", "📂 Categories"), callback_data="st:cat")], *_nav_rows(),
            ]),
        )
        await safe_answer_cb(call)
        return
    items = res.get("items") or []
    page = int(res.get("page") or 0)
    pages = int(res.get("pages") or 1)
    rows = [
        [InlineKeyboardButton(
            text=_tpl_button_text(t),
            callback_data=f"st:v:{t.get('key')}:{cat}:{page}",
        )]
        for t in items
    ]
    nav: List[InlineKeyboardButton] = []
    if page > 0:
        nav.append(InlineKeyboardButton(text=pick("« Назад", "« Prev"), callback_data=f"st:l:{cat}:{page - 1}"))
    nav.append(InlineKeyboardButton(text=f"{page + 1}/{pages}", callback_data="st:noop"))
    if page < pages - 1:
        nav.append(InlineKeyboardButton(text=pick("Дальше »", "Next »"), callback_data=f"st:l:{cat}:{page + 1}"))
    rows.append(nav)
    rows.append([InlineKeyboardButton(text=pick("📂 Категории", "📂 Categories"), callback_data="st:cat")])
    rows.extend(_nav_rows())
    name = ""
    if items:
        if is_ru():
            name = (
                items[0].get("category_ru")
                or items[0].get("category")
                or items[0].get("category_en")
                or cat
            )
        else:
            name = items[0].get("category_en") or cat
    total_found = res.get("total")
    await safe_edit_text(
        call.message,
        pick(
            f"<b>📂 {_esc(name or cat)}</b> · {_esc(total_found)} {plural_ru(total_found, 'шаблон', 'шаблона', 'шаблонов')} · стр. {page + 1}/{pages}\n"
            "Нажмите на шаблон, чтобы увидеть описание, ссылку на превью и лицензию.",
            f"<b>📂 {_esc(name or cat)}</b> · {_esc(total_found)} {plural_en(total_found, 'template', 'templates')} · page {page + 1}/{pages}\n"
            "Tap a template to see its description, preview link and license.",
        ),
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=rows),
    )
    await safe_answer_cb(call)


# ---------------------------------------------------------------------------
# Template card + apply
# ---------------------------------------------------------------------------


def _card_text(t: Dict[str, Any]) -> str:
    cat_label = (
        (t.get("category_ru") or t.get("category") or t.get("category_en"))
        if is_ru()
        else (t.get("category_en") or t.get("category"))
    )
    lines = [
        f"<b>{_esc(t.get('name'))}</b>",
        pick(
            f"Источник: {_esc(t.get('source'))} · Категория: {_esc(cat_label)}",
            f"Source: {_esc(t.get('source'))} · Category: {_esc(cat_label)}",
        ),
    ]
    if t.get("license"):
        lines.append(
            pick(f"Лицензия: {_esc(t.get('license'))}", f"License: {_esc(t.get('license'))}")
        )
    if t.get("stars"):
        lines.append(
            pick(f"Звёзды: {_esc(t.get('stars'))}", f"Stars: {_esc(t.get('stars'))}")
        )
    if t.get("description"):
        lines.append(f"\n{clamp_html_escaped(t.get('description'), 600)}")
    if t.get("preview_url"):
        lines.append(
            pick(
                f"\n👁 Превью: {_esc(t.get('preview_url'))}",
                f"\n👁 Preview: {_esc(t.get('preview_url'))}",
            )
        )
    if t.get("repo_url"):
        lines.append(
            pick(
                f"📦 Репозиторий: {_esc(t.get('repo_url'))}",
                f"📦 Repo: {_esc(t.get('repo_url'))}",
            )
        )
    lines.append(f"\nid: {_code(t.get('id'))}")
    lines.append(
        pick(
            "\nПрименение скачает сайт и заменит текущий (прежний сайт сохранится в бэкап).",
            "\nApplying downloads the site and replaces the current one (the old site is backed up).",
        )
    )
    return "\n".join(lines)


def _card_kb(t: Dict[str, Any], cat: str, page: int) -> InlineKeyboardMarkup:
    rows = [[InlineKeyboardButton(text=pick("✅ Применить этот шаблон", "✅ Apply this template"), callback_data=f"st:a:{t.get('key')}")]]
    preview_url = t.get("preview_url")
    if _is_safe_http_url(preview_url):
        rows.append([InlineKeyboardButton(text=pick("👁 Открыть превью", "👁 Open preview"), url=str(preview_url).strip())])
    if cat and cat != "_":
        rows.append([InlineKeyboardButton(text=pick("« Назад к списку", "« Back to list"), callback_data=f"st:l:{cat}:{page}")])
    rows.append([InlineKeyboardButton(text=pick("🎲 Ещё случайный", "🎲 Another random"), callback_data="st:rnd")])
    rows.append([InlineKeyboardButton(text=pick("📂 Категории", "📂 Categories"), callback_data="st:cat")])
    rows.extend(_nav_rows())
    return InlineKeyboardMarkup(inline_keyboard=rows)


@router.callback_query(F.data.startswith("st:v:"))
@admin_only
async def cb_view(call: CallbackQuery) -> None:
    if call.message is None:
        await safe_answer_cb(call, stale_menu_text(), show_alert=True)
        return
    parts = (call.data or "").split(":")
    key = parts[2] if len(parts) > 2 else ""
    cat = parts[3] if len(parts) > 3 else "_"
    try:
        page = int(parts[4]) if len(parts) > 4 else 0
    except ValueError:
        page = 0
    try:
        res = await get_rpc().call("site.template_get", {"key": key})
    except (RpcError, RpcTransportError) as exc:
        await safe_edit_text(
            call.message,
            pick(
                f"Шаблон недоступен: {_code(exc)}",
                f"Template not available: {_code(exc)}",
            ),
            parse_mode="HTML",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text=pick("📂 Категории", "📂 Categories"), callback_data="st:cat")], *_nav_rows(),
            ]),
        )
        await safe_answer_cb(call)
        return
    t = res.get("template") or {}
    await safe_edit_text(
        call.message,
        _card_text(t),
        parse_mode="HTML",
        reply_markup=_card_kb(t, cat, page),
        disable_web_page_preview=True,
    )
    await safe_answer_cb(call)


@router.callback_query(F.data == "st:rnd")
@admin_only
async def cb_random(call: CallbackQuery) -> None:
    if call.message is None:
        await safe_answer_cb(call, stale_menu_text(), show_alert=True)
        return
    try:
        res = await get_rpc().call("site.template_random", {})
    except (RpcError, RpcTransportError) as exc:
        await safe_answer_cb(
            call,
            _alert(pick("Ошибка случайного выбора", "Random failed"), exc),
            show_alert=True,
        )
        return
    t = res.get("template") or {}
    await safe_edit_text(
        call.message,
        pick("🎲 <b>Случайный выбор</b>\n\n", "🎲 <b>Random pick</b>\n\n") + _card_text(t),
        parse_mode="HTML",
        reply_markup=_card_kb(t, "_", 0),
        disable_web_page_preview=True,
    )
    await safe_answer_cb(call)


async def _apply_and_wait(call: CallbackQuery, params: Dict[str, Any], label: str) -> None:
    """Start the daemon job, then poll it and edit the message until it finishes."""
    if call.message is None:
        await safe_answer_cb(call, stale_menu_text(), show_alert=True)
        return
    lang = get_lang()
    params = dict(params, lang=lang)
    try:
        res = await get_rpc().call("site.template_apply", params)
    except RpcError as exc:
        await safe_answer_cb(
            call,
            _rpc_error_text(pick("Не удалось применить", "Apply failed", lang=lang), exc, lang=lang),
            show_alert=True,
        )
        return
    except RpcTransportError as exc:
        await safe_answer_cb(
            call,
            _alert(pick("govlessctl недоступен", "govlessctl unreachable", lang=lang), exc),
            show_alert=True,
        )
        return
    await safe_answer_cb(call, pick("Запущено…", "Started…", lang=lang))
    job = (res or {}).get("job") or {}
    job_id = job.get("id")
    started = time.time()
    last_edit = 0.0
    msg = call.message

    async def _edit(text: str, kb: Optional[InlineKeyboardMarkup] = None) -> None:
        try:
            await msg.edit_text(text, parse_mode="HTML", reply_markup=kb, disable_web_page_preview=True)  # type: ignore[union-attr]
        except Exception as exc:  # noqa: BLE001 — "message is not modified" etc.
            LOG.debug("site progress edit failed: %s", exc)

    await _edit(
        pick(
            f"⏳ <b>Применяю {_esc(label)}</b>\nСкачиваю и проверяю сайт… это займёт 10–90 сек.",
            f"⏳ <b>Applying {_esc(label)}</b>\nDownloading and verifying the site… this takes 10–90 s.",
            lang=lang,
        )
    )
    poll_failed = False
    empty_ok_streak = 0
    j: Dict[str, Any] = {}
    while True:
        await asyncio.sleep(JOB_POLL_SECONDS)
        try:
            job_resp = await get_rpc().call("site.template_job", {})
            j = (job_resp or {}).get("job") or {}
            poll_failed = False
        except (RpcError, RpcTransportError) as exc:
            LOG.debug("site.template_job poll failed: %s", exc)
            poll_failed = True
            j = {}
        elapsed = max(0, int(time.time() - started))
        if not poll_failed and not j:
            empty_ok_streak += 1
            if empty_ok_streak >= 2 or elapsed >= JOB_MAX_WAIT:
                await _edit(
                    pick(
                        "⚠️ Задача смены шаблона не найдена (возможно, служба govlessctl перезапустилась). "
                        "Проверьте экран статуса.",
                        "⚠️ Template job is no longer tracked (govlessctl may have restarted). "
                        "Check the status screen.",
                        lang=lang,
                    ),
                    InlineKeyboardMarkup(inline_keyboard=_nav_rows(lang=lang)),
                )
                return
            continue
        empty_ok_streak = 0
        if not poll_failed and j.get("id") and j.get("id") != job_id:
            await _edit(
                pick(
                    "⚠️ Другая задача смены шаблона заменила эту. Проверьте экран статуса.",
                    "⚠️ Another template job replaced this one. Check the status screen.",
                    lang=lang,
                ),
                InlineKeyboardMarkup(inline_keyboard=_nav_rows(lang=lang)),
            )
            return
        state = j.get("state")
        if poll_failed or state == "running":
            if elapsed >= JOB_MAX_WAIT:
                if poll_failed:
                    await _edit(
                        pick(
                            "⚠️ Не удалось связаться с govlessctl для проверки статуса — проверьте экран статуса позже.",
                            "⚠️ Could not reach govlessctl for job status — check the status screen later.",
                            lang=lang,
                        ),
                        InlineKeyboardMarkup(inline_keyboard=_nav_rows(lang=lang)),
                    )
                else:
                    await _edit(
                        pick(
                            "⚠️ Всё ещё выполняется спустя 8 минут — проверьте статус позже.",
                            "⚠️ Still running after 8 minutes — check the status screen later.",
                            lang=lang,
                        ),
                        InlineKeyboardMarkup(inline_keyboard=_nav_rows(lang=lang)),
                    )
                return
            if time.time() - last_edit >= JOB_EDIT_EVERY:
                last_edit = time.time()
                await _edit(
                    pick(
                        f"⏳ <b>Применяю {_esc(label)}</b>\nСкачиваю и проверяю сайт… {elapsed} сек",
                        f"⏳ <b>Applying {_esc(label)}</b>\nDownloading and verifying the site… {elapsed}s",
                        lang=lang,
                    )
                )
            continue
        break

    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=pick("🎲 Ещё случайный", "🎲 Another random", lang=lang), callback_data="st:rnd"),
         InlineKeyboardButton(text=pick("📂 Категории", "📂 Categories", lang=lang), callback_data="st:cat")],
        *_nav_rows(lang=lang),
    ])
    if j.get("ok"):
        text = pick(
            f"✅ <b>Шаблон установлен:</b> {_esc(j.get('name') or j.get('template_id'))}\n"
            f"Проверка HTTP: {_code(j.get('http_code') or '?')}\n",
            f"✅ <b>Template deployed:</b> {_esc(j.get('name') or j.get('template_id'))}\n"
            f"HTTP check: {_code(j.get('http_code') or '?')}\n",
            lang=lang,
        )
        if j.get("backup"):
            text += pick(
                f"Прежний сайт сохранён: {_code(j.get('backup'))}\n",
                f"Previous site saved: {_code(j.get('backup'))}\n",
                lang=lang,
            )
        text += pick(
            "\nОткройте ваш домен в браузере (сброс кэша: Ctrl+F5 / Cmd+Shift+R).",
            "\nOpen your domain in a browser (hard-refresh: Ctrl+F5 / Cmd+Shift+R).",
            lang=lang,
        )
    else:
        text = pick(
            f"❌ <b>Не удалось сменить шаблон</b> ({_esc(j.get('error_code') or 'ошибка')})\n"
            f"{_esc(j.get('error') or 'неизвестная ошибка')}\n\n"
            "Прежний сайт не тронут. Выберите другой шаблон.",
            f"❌ <b>Template change failed</b> ({_esc(j.get('error_code') or 'error')})\n"
            f"{_esc(j.get('error') or 'unknown error')}\n\n"
            "The previous site is untouched. Pick another template.",
            lang=lang,
        )
    await _edit(text, kb)


@router.callback_query(F.data.startswith("st:a:"))
@admin_only
async def cb_apply(call: CallbackQuery) -> None:
    if call.message is None:
        await safe_answer_cb(call, stale_menu_text(), show_alert=True)
        return
    key = (call.data or "").split(":", 2)[-1]
    name = key
    try:
        res = await get_rpc().call("site.template_get", {"key": key})
        name = (res.get("template") or {}).get("name") or key
    except (RpcError, RpcTransportError) as exc:
        await safe_answer_cb(
            call,
            _alert(pick("Шаблон недоступен", "Template not available"), exc),
            show_alert=True,
        )
        return
    await _apply_and_wait(call, {"key": key}, name)


# ---------------------------------------------------------------------------
# Stub page
# ---------------------------------------------------------------------------


@router.callback_query(F.data == "st:stub")
@admin_only
async def cb_stub_ask(call: CallbackQuery) -> None:
    if call.message is None:
        await safe_answer_cb(call, stale_menu_text(), show_alert=True)
        return
    await safe_edit_text(
        call.message,
        pick(
            "⏭ <b>Стандартная заглушка</b>\nЗаменить текущий сайт простой страницей "
            "«Сервер работает»? Текущий сайт предварительно сохранится в бэкап.",
            "⏭ <b>Built-in stub page</b>\nReplace the current site with the plain "
            "“Server is running” page? The current site is backed up first.",
        ),
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text=pick("✅ Да, поставить заглушку", "✅ Yes, install the stub"), callback_data="st:stubgo")],
            *_nav_rows(),
        ]),
    )
    await safe_answer_cb(call)


@router.callback_query(F.data == "st:stubgo")
@admin_only
async def cb_stub_go(call: CallbackQuery) -> None:
    await _apply_and_wait(
        call,
        {"stub": True},
        pick("стандартную заглушку", "built-in stub page"),
    )


# ---------------------------------------------------------------------------
# Backups (previous sites)
# ---------------------------------------------------------------------------


def _backup_key(name: Any) -> str:
    return hashlib.sha1(str(name or "").encode("utf-8")).hexdigest()[:12]


async def _backups() -> List[Dict[str, Any]]:
    st = await _status()
    return list(st.get("backups") or [])


def _fmt_size(n: Any) -> str:
    try:
        v = float(n)
    except (TypeError, ValueError):
        return "?"
    for unit in ("B", "KB", "MB", "GB"):
        if v < 1024 or unit == "GB":
            return f"{v:.0f} {unit}" if unit == "B" else f"{v:.1f} {unit}"
        v /= 1024
    return f"{v:.1f} GB"


@router.callback_query(F.data == "st:bk")
@admin_only
async def cb_backups(call: CallbackQuery) -> None:
    if call.message is None:
        await safe_answer_cb(call, stale_menu_text(), show_alert=True)
        return
    try:
        backups = await _backups()
    except (RpcError, RpcTransportError) as exc:
        await safe_answer_cb(
            call,
            _alert(pick("Бэкапы", "Backups"), exc),
            show_alert=True,
        )
        return
    if not backups:
        await safe_edit_text(
            call.message,
            pick(
                "Бэкапов сайта пока нет — они создаются при каждой смене шаблона.",
                "No site backups yet — one is created on every template change.",
            ),
            reply_markup=InlineKeyboardMarkup(inline_keyboard=_nav_rows()),
        )
        await safe_answer_cb(call)
        return
    rows = [
        [InlineKeyboardButton(
            text=_backup_button_text(b),
            callback_data=f"st:bk:{_backup_key(b.get('name'))}",
        )]
        for b in backups[:10]
    ]
    rows.extend(_nav_rows())
    await safe_edit_text(
        call.message,
        pick(
            "<b>↩️ Предыдущие сайты</b>\nСначала новые. Восстановление заменит текущий сайт (он тоже сохранится в бэкап).",
            "<b>↩️ Previous sites</b>\nNewest first. Restoring replaces the current site (which is backed up too).",
        ),
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=rows),
    )
    await safe_answer_cb(call)


@router.callback_query(F.data.regexp(r"^st:bk:[0-9a-f]{12}$"))
@admin_only
async def cb_backup_ask(call: CallbackQuery) -> None:
    if call.message is None:
        await safe_answer_cb(call, stale_menu_text(), show_alert=True)
        return
    key = (call.data or "").rsplit(":", 1)[-1]
    try:
        backups = await _backups()
    except (RpcError, RpcTransportError) as exc:
        await safe_answer_cb(
            call,
            _alert(pick("Бэкапы", "Backups"), exc),
            show_alert=True,
        )
        return
    b = next((x for x in backups if _backup_key(x.get("name")) == key), None)
    if b is None:
        await safe_answer_cb(
            call,
            pick("Список бэкапов изменился — откройте его заново.", "Backup list changed — open it again."),
            show_alert=True,
        )
        return
    await safe_edit_text(
        call.message,
        pick(
            f"Восстановить сайт из {_code(b.get('name'))} ({_esc(_fmt_size(b.get('size')))})?",
            f"Bring the site back from {_code(b.get('name'))} ({_esc(_fmt_size(b.get('size')))})?",
        ),
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text=pick("✅ Да, восстановить", "✅ Yes, restore"), callback_data=f"st:bkgo:{key}")],
            [InlineKeyboardButton(text=pick("« Бэкапы", "« Backups"), callback_data="st:bk")],
            *_nav_rows(),
        ]),
    )
    await safe_answer_cb(call)


@router.callback_query(F.data.regexp(r"^st:bkgo:[0-9a-f]{12}$"))
@admin_only
async def cb_backup_go(call: CallbackQuery) -> None:
    if call.message is None:
        await safe_answer_cb(call, stale_menu_text(), show_alert=True)
        return
    key = (call.data or "").rsplit(":", 1)[-1]
    try:
        backups = await _backups()
    except (RpcError, RpcTransportError) as exc:
        await safe_answer_cb(
            call,
            _alert(pick("Бэкапы", "Backups"), exc),
            show_alert=True,
        )
        return
    b = next((x for x in backups if _backup_key(x.get("name")) == key), None)
    if b is None:
        await safe_answer_cb(
            call,
            pick("Список бэкапов изменился — откройте его заново.", "Backup list changed — open it again."),
            show_alert=True,
        )
        return
    await _apply_and_wait(call, {"restore": b.get("path")}, str(b.get("name")))


# ---------------------------------------------------------------------------
# Custom git URL
# ---------------------------------------------------------------------------


@router.message(Command("siteurl"))
@admin_only
async def cmd_siteurl(message: Message, command: CommandObject) -> None:
    url = (command.args or "").strip()
    if not url:
        await message.answer(
            pick(
                "Использование: <code>/siteurl https://github.com/user/repo</code>\n"
                "Любой публичный https git-репозиторий с готовым статическим сайтом (index.html в корне, "
                "dist/, public/ или build/). Макс. 100 МБ. Ветка по желанию: <code>…/repo@branch</code>.",
                "Usage: <code>/siteurl https://github.com/user/repo</code>\n"
                "Any public https git repository with a ready static site (index.html in the root, "
                "dist/, public/ or build/). Max 100 MB. Optional branch: <code>…/repo@branch</code>.",
            ),
            parse_mode="HTML",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=_nav_rows()),
        )
        return
    if not url.startswith("https://") or any(ch in url for ch in " \t\r\n;`$()<>|\\&'\""):
        await message.answer(
            pick(
                "Принимается только чистый https:// URL git-репозитория.",
                "Only a plain https:// git URL is accepted.",
            ),
            reply_markup=InlineKeyboardMarkup(inline_keyboard=_nav_rows()),
        )
        return
    lang = get_lang()
    try:
        res = await get_rpc().call("site.template_apply", {"custom_url": url, "lang": lang})
    except RpcError as exc:
        await message.answer(
            _esc(_rpc_error_text(pick("Не удалось применить", "Apply failed", lang=lang), exc, lang=lang)),
            parse_mode="HTML",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=_nav_rows(lang=lang)),
        )
        return
    except RpcTransportError as exc:
        await message.answer(
            _esc(_alert(pick("govlessctl недоступен", "govlessctl unreachable", lang=lang), exc)),
            parse_mode="HTML",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=_nav_rows(lang=lang)),
        )
        return
    job = (res or {}).get("job") or {}
    sent = await message.answer(
        pick(
            f"⏳ <b>Ставлю свой шаблон</b>\n{clamp_html_escaped(url, 1000)}\nКлонирую и проверяю… это займёт 10–90 сек.",
            f"⏳ <b>Applying custom template</b>\n{clamp_html_escaped(url, 1000)}\nCloning and verifying… this takes 10–90 s.",
            lang=lang,
        ),
        parse_mode="HTML",
        disable_web_page_preview=True,
    )
    started = time.time()
    poll_failed = False
    empty_ok_streak = 0
    empty_aborted = False
    j: Dict[str, Any] = {}
    while True:
        await asyncio.sleep(JOB_POLL_SECONDS)
        try:
            job_resp = await get_rpc().call("site.template_job", {})
            j = (job_resp or {}).get("job") or {}
            poll_failed = False
        except (RpcError, RpcTransportError):
            poll_failed = True
            j = {}
        elapsed = max(0, int(time.time() - started))
        if not poll_failed and not j:
            empty_ok_streak += 1
            if empty_ok_streak >= 2 or elapsed >= JOB_MAX_WAIT:
                empty_aborted = True
                break
            continue
        empty_ok_streak = 0
        if not poll_failed and j.get("id") and j.get("id") != job.get("id"):
            break
        if (poll_failed or j.get("state") == "running") and elapsed < JOB_MAX_WAIT:
            continue
        break
    if empty_aborted:
        text = pick(
            "⚠️ Задача смены шаблона не найдена (возможно, служба govlessctl перезапустилась). Проверьте /site.",
            "⚠️ Template job is no longer tracked (govlessctl may have restarted). Check /site.",
            lang=lang,
        )
    elif poll_failed:
        text = pick(
            "⚠️ Не удалось связаться с govlessctl для проверки статуса — проверьте /site позже.",
            "⚠️ Could not reach govlessctl for job status — check /site later.",
            lang=lang,
        )
    elif j.get("id") and j.get("id") != job.get("id"):
        text = pick(
            "⚠️ Другая задача смены шаблона заменила эту. Проверьте /site.",
            "⚠️ Another template job replaced this one. Check /site.",
            lang=lang,
        )
    elif j.get("ok"):
        text = (
            pick(
                f"✅ <b>Свой шаблон установлен</b>\nПроверка HTTP: {_code(j.get('http_code') or '?')}\n",
                f"✅ <b>Custom template deployed</b>\nHTTP check: {_code(j.get('http_code') or '?')}\n",
                lang=lang,
            )
            + (
                pick(
                    f"Прежний сайт сохранён: {_code(j.get('backup'))}\n",
                    f"Previous site saved: {_code(j.get('backup'))}\n",
                    lang=lang,
                )
                if j.get("backup")
                else ""
            )
            + pick(
                "\nОткройте ваш домен в браузере (сброс кэша: Ctrl+F5 / Cmd+Shift+R).",
                "\nOpen your domain in a browser (hard-refresh: Ctrl+F5 / Cmd+Shift+R).",
                lang=lang,
            )
        )
    elif j.get("state") == "running":
        text = pick(
            "⚠️ Всё ещё выполняется спустя 8 минут — проверьте /site позже.",
            "⚠️ Still running after 8 minutes — check /site later.",
            lang=lang,
        )
    else:
        text = pick(
            f"❌ <b>Не удалось поставить свой шаблон</b> ({_esc(j.get('error_code') or 'ошибка')})\n"
            f"{_esc(j.get('error') or 'неизвестная ошибка')}\n\nПрежний сайт не тронут.",
            f"❌ <b>Custom template failed</b> ({_esc(j.get('error_code') or 'error')})\n"
            f"{_esc(j.get('error') or 'unknown error')}\n\nThe previous site is untouched.",
            lang=lang,
        )
    try:
        await sent.edit_text(text, parse_mode="HTML", disable_web_page_preview=True,
                             reply_markup=InlineKeyboardMarkup(inline_keyboard=_nav_rows(lang=lang)))
    except Exception as exc:  # noqa: BLE001
        LOG.debug("siteurl final edit failed: %s", exc)
