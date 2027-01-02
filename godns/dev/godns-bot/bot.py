#!/usr/bin/env python3
# goDNS — Copyright (c) 2026 potap1978. All rights reserved.
"""goDNS bot — Telegram-интерфейс управления goDNS.

Непривилегированный клиент: работает от пользователя godns-bot, root не
держит, к системе не прикасается. Всё привилегированное уходит демону
godns-botd через JSON-RPC поверх UNIX-сокета /run/godns-botd.sock —
демон сам проверяет и вызывающего (SO_PEERCRED), и админство (bot.env).

Меню зеркалит SSH-меню goDNS: состояние · статистика · сертификат ·
апстримы · порты и путь · проверка · служба · копии · как подключаться.
Кнопки есть только у действий, которые реально исполнимы без терминала;
редкие и интерактивные (выбор сертификата, набор апстримов, смена портов,
восстановление копии) — честная подсказка «из SSH-меню», а не кнопка,
которая упадёт. Единственный экран со свободным текстом — «свой апстрим»
(адрес, порт, имя): черновик на пользователя с TTL, по образцу
типизированных подтверждений (см. поток cu:*).

Разрушительное — смена секретного пути и удаление goDNS — только через
типизированное подтверждение (точное слово, TTL 2 минуты), как в
SSH-меню и по playbook goVLESS.

Привязка админа: одноразовый код из SSH-меню (`/start КОД`). Окна
«первый написавший — админ» нет вообще: код живёт в bot.env, гаснет
после первого успеха и не возрождается рестартом бота (грабли goTelegram
с окном от старта процесса тут невозможны по построению).

Библиотека — python-telegram-bot v21+ (как у goTelegram: локальный
проверенный образец). Импорт файла не имеет побочных эффектов; токен
нужен только main().
"""

import asyncio
import html
import json
import logging
import os
import re
import secrets
import sys
import time
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from telegram import (
    BotCommand,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    MenuButtonCommands,
    MenuButtonWebApp,
    Update,
    WebAppInfo,
)
from telegram.error import BadRequest
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

_BOT_DIR = Path(__file__).resolve().parent
if str(_BOT_DIR) not in sys.path:
    sys.path.insert(0, str(_BOT_DIR))

from i18n import (  # noqa: E402
    LANG_NAMES,
    SUPPORTED_LANGS,
    get_language_name,
    get_user_lang,
    set_user_lang,
    t as _t,
    tf as _tf,
)

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger("godns-bot")
# httpx на INFO печатает полный URL Bot API — с ТОКЕНОМ внутри. Журнал
# юнита читается из веб-части, токен туда попадать не должен (грабли
# goTelegram, перенесены дословно).
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)

# ── Конфигурация из окружения (systemd EnvironmentFile=/etc/godns/bot.env) ──
SOCK_PATH = os.environ.get("GODNS_BOTD_SOCK", "/run/godns-botd.sock")

ADMIN_IDS: set = set()
for _part in os.environ.get("ADMIN_IDS", "").split(","):
    _part = _part.strip()
    if _part.isdigit():
        ADMIN_IDS.add(int(_part))

# Файл читаем сами, а не полагаемся на окружение юнита: состав админов
# меняется без перезапуска бота (см. _admins_now).
BOT_ENV = os.environ.get("GODNS_BOT_ENV", "/etc/godns/bot.env")
_ADMIN_CACHE: dict = {"ids": None, "at": 0.0}

# ── RPC-клиент ──────────────────────────────────────────────────────────


class RpcTransportError(Exception):
    """Демон недоступен: сокета нет, соединение оборвано."""


class RpcError(Exception):
    """Демон ответил ошибкой протокола/метода."""

    def __init__(self, code: int, message: str):
        super().__init__(message)
        self.code = code


_RPC_ID = 0


async def rpc(method: str, params: dict, timeout: float = 30.0) -> dict:
    """Один вызов = одно соединение: сокет локальный, connect дешёвый,
    а вечное соединение пришлось бы чинить после каждого рестарта демона."""
    global _RPC_ID
    _RPC_ID += 1
    req = {"jsonrpc": "2.0", "id": _RPC_ID, "method": method,
           "params": params}
    try:
        reader, writer = await asyncio.open_unix_connection(
            SOCK_PATH, limit=256_000)
    except (OSError, ValueError) as exc:
        raise RpcTransportError(str(exc)) from exc
    try:
        writer.write(json.dumps(req).encode() + b"\n")
        await writer.drain()
        line = await asyncio.wait_for(reader.readline(), timeout)
    except asyncio.TimeoutError as exc:
        raise RpcTransportError("rpc timeout") from exc
    except (OSError, ConnectionResetError) as exc:
        raise RpcTransportError(str(exc)) from exc
    finally:
        try:
            writer.close()
        except Exception:
            pass
    if not line:
        raise RpcTransportError("empty reply")
    try:
        resp = json.loads(line)
    except json.JSONDecodeError as exc:
        raise RpcTransportError("bad reply") from exc
    if "error" in resp:
        err = resp["error"] or {}
        raise RpcError(int(err.get("code") or 0),
                       str(err.get("message") or "error"))
    return resp.get("result") or {}


# ── Short-TTL single-flight read cache for read-only status/list RPC calls ──
# Prevents duplicate actions.sh forks when admins tap menus rapidly or two
# admins open the same screen concurrently. Invalidated immediately before and
# after any mutating RPC call so post-change views are always fresh.
RPC_READ_CACHE_TTL = 1.5

_CACHEABLE_READ_ACTIONS = frozenset({
    "panel",
    "status",
    "sni_status",
    "sni_preset_domains",
    "users_list",
    "users_card",
    "filters_status",
    "filters_list",
    "filters_custom_list",
    "webui_status",
    "qlog_state",
    "custom_list",
    "backup_list",
    "backup_schedule_status",
    "cert_info",
    "ports_info",
    "ip_map_info",
    "svc_status",
    "svc_showconf",
    "stats",
    "snippets",
    "upstream_report",
    "logs_report",
})

_UNCACHED_READ_ACTIONS = frozenset({
    "svc_logs",
    "test_quick",
    "test_full",
    "test_external",
    "test_leak",
    "measure",
    "custom_probe",
    "filters_test",
    "update_check",
    "phone_qr",
    "users_qr",
    "users_profile",
})

_RPC_READ_CACHE: Dict[Tuple[str, Tuple[str, ...]], Tuple[float, dict]] = {}
_RPC_INFLIGHT: Dict[Tuple[str, Tuple[str, ...]], "asyncio.Future"] = {}
_RPC_CACHE_EPOCH: int = 0


def invalidate_rpc_read_cache() -> None:
    """Drop all cached read RPC responses and detach in-flight coalescers."""
    global _RPC_CACHE_EPOCH
    _RPC_CACHE_EPOCH += 1
    _RPC_READ_CACHE.clear()
    _RPC_INFLIGHT.clear()


async def rpc_action(name: str, args: Optional[List[str]], tg_id: int,
                     timeout: float,
                     env: Optional[Dict[str, str]] = None,
                     *, bypass_cache: bool = False) -> dict:
    """`env` — окружение действия по allowlist демона (ACTION_ENV в
    botd.py); кладётся в params только когда задан. Сейчас единственный
    ключ — GODNS_CUSTOM_PATH: путь DoH своего апстрима не ездит в args,
    потому что argv виден любому локальному пользователю."""
    norm_args = list(args or [])
    params = {"name": name, "args": norm_args, "tg_id": tg_id}
    if env is not None:
        params["env"] = env

    is_readonly = (
        name in _CACHEABLE_READ_ACTIONS
        or name in _UNCACHED_READ_ACTIONS
    )
    if not is_readonly:
        invalidate_rpc_read_cache()
        try:
            return await rpc("action", params, timeout=timeout)
        finally:
            invalidate_rpc_read_cache()

    if bypass_cache or env is not None or name not in _CACHEABLE_READ_ACTIONS:
        return await rpc("action", params, timeout=timeout)

    key = (name, tuple(norm_args))
    now = time.monotonic()
    cached = _RPC_READ_CACHE.get(key)
    if cached is not None:
        ts, val = cached
        if (now - ts) < RPC_READ_CACHE_TTL:
            return dict(val)
        _RPC_READ_CACHE.pop(key, None)

    inflight = _RPC_INFLIGHT.get(key)
    if inflight is not None and not inflight.done():
        res = await asyncio.shield(inflight)
        return dict(res)

    loop = asyncio.get_running_loop()
    fut: "asyncio.Future" = loop.create_future()
    _RPC_INFLIGHT[key] = fut
    my_epoch = _RPC_CACHE_EPOCH
    try:
        res = await rpc("action", params, timeout=timeout)
    except BaseException as exc:
        if _RPC_INFLIGHT.get(key) is fut:
            _RPC_INFLIGHT.pop(key, None)
        if not fut.done():
            fut.set_exception(exc)
            fut.exception()
        raise
    else:
        if _RPC_INFLIGHT.get(key) is fut:
            _RPC_INFLIGHT.pop(key, None)
        if (
            _RPC_CACHE_EPOCH == my_epoch
            and isinstance(res, dict)
            and res.get("rc") == 0
            and not res.get("busy")
            and not res.get("timeout")
        ):
            _RPC_READ_CACHE[key] = (time.monotonic(), dict(res))
        if not fut.done():
            fut.set_result(res)
        return dict(res)


# ── Реестр действий, которые бот показывает кнопками ────────────────────
# Ключ бота -> (имя действия у демона, args, таймаут с запасом, mutating).
# Согласован с ACTIONS в botd.py; test_bot.sh сверяет включение.
ACTION_SPECS: Dict[str, Tuple[str, List[str], int]] = {
    "cert_info":        ("cert_info", [], 45),
    "cert_hook":        ("cert_hook", [], 75),
    "upstream_report":  ("upstream_report", [], 75),
    "measure":          ("measure", [], 320),
    "ports_info":       ("ports_info", [], 30),
    "ip_map_info":      ("ip_map_info", [], 45),
    "rl_0":             ("ratelimit_set", ["0"], 200),
    "rl_100":           ("ratelimit_set", ["100"], 200),
    "rl_200":           ("ratelimit_set", ["200"], 200),
    "rl_500":           ("ratelimit_set", ["500"], 200),
    "rl_1000":          ("ratelimit_set", ["1000"], 200),
    "rotate_path":      ("rotate_path", [], 200),
    "dot_on":           ("dot_on", [], 200),
    "dot_off":          ("dot_off", [], 200),
    "test_quick":       ("test_quick", [], 200),
    "test_full":        ("test_full", [], 440),
    "test_external":    ("test_external", [], 200),
    "test_leak":        ("test_leak", [], 260),
    "svc_status":       ("svc_status", [], 75),
    "svc_start":        ("svc_start", [], 75),
    "svc_stop":         ("svc_stop", [], 75),
    "svc_apply":        ("svc_apply", [], 200),
    "svc_logs":         ("svc_logs", ["60"], 45),
    "svc_showconf":     ("svc_showconf", [], 45),
    "reload_certs":     ("reload_certs", [], 75),
    "qlog_on":          ("qlog_on", [], 75),
    "qlog_off":         ("qlog_off", [], 75),
    "stats":            ("stats", [], 45),
    "backup_create":    ("backup_create", [], 200),
    "backup_list":      ("backup_list", [], 45),
    "policy_fastest":   ("policy_set", ["fastest"], 200),
    "policy_roundrobin": ("policy_set", ["roundrobin"], 200),
    "snip_routers":     ("snippets", ["routers"], 45),
    "snip_os":          ("snippets", ["os"], 45),
    "snip_browsers":    ("snippets", ["browsers"], 45),
    "snip_profile":     ("snippets", ["profile"], 45),
    "snip_all":         ("snippets", ["all"], 45),
    "qr_android":       ("phone_qr", ["android"], 75),
    "qr_ios":           ("phone_qr", ["ios"], 75),
    "bk_daily":         ("backup_schedule_set", ["daily"], 75),
    "bk_weekly":        ("backup_schedule_set", ["weekly"], 75),
    "bk_monthly":       ("backup_schedule_set", ["monthly"], 75),
    "bk_off":           ("backup_schedule_set", ["off"], 75),
    # Текущее расписание показывается в ЗАГОЛОВКЕ меню (render_bk_sched_menu),
    # а не отдельной кнопкой — тем же способом, что состояние подробного лога
    # в «Проверке». Поэтому в ACTION_SPECS его нет: там только то, у чего
    # есть кнопка. Раньше запись тут была, кнопки не было, и возможность
    # «узнать, снимаются ли копии» оказалась недостижимой.
    # Свои апстримы: кнопки строит поток cu:* (render_ups_menu и экраны
    # шагов), а аргументы приходят из черновика — см. CUSTOM_FLOW_ACTIONS.
    "custom_list":      ("custom_list", [], 45),
    "custom_probe":     ("custom_probe", [], 90),
    "custom_add":       ("custom_add", [], 200),
    "custom_remove":    ("custom_remove", [], 200),
    "users_list":       ("users_list", [], 45),
    "users_card":       ("users_card", [], 45),
    "users_qr":         ("users_qr", [], 75),
    "users_profile":    ("users_profile", [], 75),
    "users_add":        ("users_add", [], 200),
    "users_toggle":     ("users_toggle", [], 200),
    "users_fmode":      ("users_fmode", [], 200),
    "users_rotate":     ("users_rotate", [], 200),
    "users_remove":     ("users_remove", [], 200),
    "users_sni_toggle": ("users_sni_toggle", [], 200),
    "sni_status":       ("sni_status", [], 45),
    "sni_toggle":       ("sni_toggle", [], 200),
    "sni_preset_toggle": ("sni_preset_toggle", [], 200),
    "sni_preset_domains": ("sni_preset_domains", [], 45),
    "sni_exit_set":     ("sni_exit_set", [], 200),
    "warp_setup":       ("warp_setup", [], 320),
    "warp_apply_key":   ("warp_apply_key", [], 140),
    "filters_status":   ("filters_status", [], 45),
    "filters_list":     ("filters_list", [], 45),
    "filters_on":       ("filters_on", [], 200),
    "filters_off":      ("filters_off", [], 200),
    "fl_act_nxdomain":  ("filters_action_set", ["nxdomain"], 200),
    "fl_act_zero":      ("filters_action_set", ["zero"], 200),
    "fl_act_refused":   ("filters_action_set", ["refused"], 200),
    "fl_sched_off":     ("filters_schedule_set", ["off"], 75),
    "fl_sched_6h":      ("filters_schedule_set", ["6h"], 75),
    "fl_sched_12h":     ("filters_schedule_set", ["12h"], 75),
    "fl_sched_24h":     ("filters_schedule_set", ["24h"], 75),
    "filters_custom_list": ("filters_custom_list", [], 45),
    "filters_custom_add": ("filters_custom_add", [], 200),
    "filters_custom_remove": ("filters_custom_remove", [], 200),
    "filters_sync":     ("filters_sync", [], 320),
    "filters_test":     ("filters_test", [], 45),
    "filters_source_add": ("filters_source_add", [], 260),
    "filters_source_toggle": ("filters_source_toggle", [], 260),
    "filters_source_remove": ("filters_source_remove", [], 200),
    "webui_status":     ("webui_status", [], 45),
    "webui_public_on":  ("webui_public_set", ["yes"], 75),
    "webui_public_off": ("webui_public_set", ["no"], 75),
    "webui_reset_pw":   ("webui_reset_pw", [], 75),
    "update_check":     ("update_check", [], 60),
    "update_run":       ("update_run", [], 45),
    "uninstall":        ("uninstall", [], 620),
}

# Кнопка после отчёта: куда «назад». action_key -> callback меню.
_BACK_OF = {
    "cert_info": "m:cert", "cert_hook": "m:cert",
    "upstream_report": "m:ups", "measure": "m:ups",
    "policy_fastest": "m:ups", "policy_roundrobin": "m:ups",
    "ports_info": "m:ports", "ip_map_info": "m:ports", "rotate_path": "m:ports",
    "dot_on": "m:ports", "dot_off": "m:ports",
    "rl_0": "m:ratelimit", "rl_100": "m:ratelimit", "rl_200": "m:ratelimit",
    "rl_500": "m:ratelimit", "rl_1000": "m:ratelimit",
    "test_quick": "m:test", "test_full": "m:test",
    "test_external": "m:test", "test_leak": "m:test",
    "qlog_on": "m:test", "qlog_off": "m:test",
    "svc_logs": "m:test",
    "svc_status": "m:svc", "svc_start": "m:svc", "svc_stop": "m:svc",
    "svc_apply": "m:svc", "svc_showconf": "m:svc", "reload_certs": "m:svc",
    "webui_status": "m:webui", "webui_public_on": "m:webui",
    "webui_public_off": "m:webui", "webui_reset_pw": "m:webui",
    "update_check": "m:update", "update_run": "m:update",
    "stats": "m:main",
    "backup_create": "m:bk", "backup_list": "m:bk",
    "bk_daily": "m:bk_sched", "bk_weekly": "m:bk_sched",
    "bk_monthly": "m:bk_sched", "bk_off": "m:bk_sched",
    "snip_routers": "m:cn", "snip_os": "m:cn", "snip_browsers": "m:cn",
    "snip_profile": "m:cn", "snip_all": "m:cn",
    "qr_android": "m:cn", "qr_ios": "m:cn",
    "custom_list": "m:ups", "custom_probe": "m:ups",
    "custom_add": "m:ups", "custom_remove": "m:ups",
    "users_list": "m:users", "users_card": "m:users",
    "users_qr": "m:users", "users_profile": "m:users",
    "users_add": "m:users", "users_toggle": "m:users",
    "users_fmode": "m:users", "users_rotate": "m:users",
    "users_remove": "m:users", "users_sni_toggle": "m:users",
    "sni_status": "m:sni", "sni_toggle": "m:sni",
    "sni_preset_toggle": "m:sni", "sni_preset_domains": "m:sni", "sni_exit_set": "m:sni",
    "warp_setup": "m:sni", "warp_apply_key": "m:sni",
    "filters_status": "m:filters", "filters_list": "m:filters",
    "filters_on": "m:filters", "filters_off": "m:filters",
    "fl_act_nxdomain": "m:fl_act", "fl_act_zero": "m:fl_act",
    "fl_act_refused": "m:fl_act",
    "fl_sched_off": "m:fl_sched", "fl_sched_6h": "m:fl_sched",
    "fl_sched_12h": "m:fl_sched", "fl_sched_24h": "m:fl_sched",
    "filters_custom_list": "m:filters", "filters_custom_add": "m:filters",
    "filters_custom_remove": "m:filters",
    "filters_sync": "m:filters", "filters_test": "m:filters",
    "filters_source_add": "m:filters",
    "filters_source_toggle": "m:filters",
    "filters_source_remove": "m:filters",
}

# Действия, до которых ведёт поток «свой апстрим» (cu:*), «пользователи» (us:*)
# и «фильтрация» (fl:*). Их кнопки собираются в коде, а аргументы приходят из
# интерактивного шага или карточки, а не из ACTION_SPECS. test_bot.sh читает
# этот набор при проверке «у каждого действия есть кнопка».
CUSTOM_FLOW_ACTIONS = (
    "custom_list", "custom_probe", "custom_add", "custom_remove",
    "users_list", "users_card", "users_qr", "users_profile",
    "users_add", "users_toggle", "users_fmode", "users_rotate", "users_remove",
    "users_sni_toggle",
    "sni_status", "sni_toggle", "sni_preset_toggle", "sni_preset_domains", "sni_exit_set",
    "warp_setup", "warp_apply_key",
    "filters_list", "filters_test", "filters_source_add",
    "filters_source_toggle", "filters_source_remove",
    "filters_custom_list", "filters_custom_add", "filters_custom_remove",
    "webui_status", "update_check", "update_run",
)
CU_DEFAULT_PORT = {"dot": "853", "doh": "443", "plain": "53"}


async def render_ports_menu(query, user_id: int) -> None:
    """Порты и путь — с живым состоянием DoT и лимита QPS."""
    kv = {}
    try:
        kv = await fetch_panel(user_id)
    except (RpcTransportError, RpcError):
        pass
    dot_on = (kv.get("dot_enabled") or "no") == "yes"
    label = _t(user_id, "dot_state_on") if dot_on else _t(user_id, "dot_state_off")
    rl_raw = (kv.get("ratelimit_qps") or "200").strip()
    rl_txt = (_t(user_id, "rl_cur_off") if rl_raw == "0"
              else _tf(user_id, "rl_cur_val", rl_raw))

    items = [
        ("ports_info_btn", "r:ports_info"),
        ("ports_ipmap_btn", "r:ip_map_info"),
        ("ports_dot_off_btn", "c:dot_off") if dot_on else ("ports_dot_on_btn", "c:dot_on"),
        ("ports_rl_btn", "m:ratelimit"),
        ("ports_rotate_btn", "t:rotate_path"),
    ]

    text = (_t(user_id, "ports_title") + "\n\n"
            + _t(user_id, "dot_label") + " <b>" + label + "</b>\n"
            + _t(user_id, "rl_label") + " <b>" + _esc(rl_txt) + "</b>"
            + "\n\n<i>" + _t(user_id, "ports_ssh_hint") + "</i>")
    await safe_edit(
        query, text,
        reply_markup=_menu_kb(user_id, items, cols=2, full_width_cbs=("t:rotate_path",)))


async def render_ratelimit_menu(query, user_id: int) -> None:
    kv = {}
    try:
        kv = await fetch_panel(user_id)
    except (RpcTransportError, RpcError):
        pass
    rl_raw = (kv.get("ratelimit_qps") or "200").strip()
    rl_txt = (_t(user_id, "rl_cur_off") if rl_raw == "0"
              else _tf(user_id, "rl_cur_val", rl_raw))
    title_key, items, _hint = MENUS["m:ratelimit"]
    text = (_t(user_id, title_key) + "\n\n"
            + _t(user_id, "rl_label") + " <b>" + _esc(rl_txt) + "</b>")
    await safe_edit(
        query, text,
        reply_markup=_menu_kb(user_id, items, back_cb="m:ports", cols=2))


async def render_bk_sched_menu(query, user_id: int) -> None:
    """Расписание копий — с текущей частотой в заголовке.

    ГРАБЛИ: задать расписание было можно, а УЗНАТЬ текущее — негде:
    действие backup_schedule_status написано и работает, но кнопки на
    него не эмитило ни одно меню. Оператор не видел, копии вообще
    снимаются или нет.
    """
    now = "unknown"
    try:
        res = await rpc_action("backup_schedule_status", [], user_id, 25)
        out = (res.get("output") or "").strip()
        now = out.splitlines()[0] if out else "unknown"
    except (RpcTransportError, RpcError):
        pass
    title_key, items, hint = MENUS["m:bk_sched"]
    # Первая строка вывода — это уже «Сейчас: off» целиком (её печатает
    # godns_backup_schedule_status через ключ bk_sched_current). Своя
    # подпись сверху давала «Сейчас: Сейчас: off». Берём то, что после
    # двоеточия, и подписываем сами — так частота ещё и переводится.
    freq = now.split(":", 1)[1].strip() if ":" in now else now.strip()
    freq_h = _t(user_id, "bk_freq_" + freq) if freq in ("off", "daily", "weekly", "monthly") else freq
    text = (_t(user_id, title_key) + "\n\n"
            + _t(user_id, "bk_sched_now") + " <b>" + _esc(freq_h) + "</b>")
    await safe_edit(query, text, reply_markup=_menu_kb(user_id, items))


async def render_ups_menu(query, user_id: int, note: str = "") -> None:
    """Апстримы — с живым числом своих записей и кнопками потока cu:*.

    По образцу render_ports_menu: набор кнопок зависит от состояния.
    «Добавить» есть, пока своих меньше предела — предел печатает
    custom_list первой строкой (PROV_CUSTOM_MAX из lib), бот число не
    сочиняет; «Удалить» — только когда есть что удалять. MENUS["m:ups"]
    остаётся как есть: диспетчер и контрактный тест читают его, кнопки
    cu:* живут только здесь. Список не прочитался — показываем обе кнопки
    и не врём числом: экраны потока сами скажут, что не так.
    """
    listed = False
    n, cap = 0, 8
    try:
        _n, _a, timeout = ACTION_SPECS["custom_list"]
        res = await rpc_action("custom_list", [], user_id, timeout)
        if res.get("rc") == 0:
            info = _cu_parse_list(res.get("output") or "")
            n, cap, listed = len(info["items"]), info["max"], True
    except (RpcTransportError, RpcError):
        pass
    title_key, items, hint_key = MENUS["m:ups"]
    items = list(items)
    if not listed or n < cap:
        items.append(("ups_custom_add_btn", "cu:add"))
    if not listed or n > 0:
        items.append(("ups_custom_rm_btn", "cu:rm"))
    text = _t(user_id, title_key)
    if note:
        text += "\n\n" + note
    if listed:
        text += "\n\n" + _tf(user_id, "ups_custom_line", n, cap)
        if n >= cap:
            text += "\n" + _tf(user_id, "ups_custom_limit", cap)
    text += "\n\n<i>" + _t(user_id, hint_key) + "</i>"
    await safe_edit(query, text, reply_markup=_menu_kb(user_id, items))


# ── Подтверждения ───────────────────────────────────────────────────────
# Двухшаговые (кнопкой): токен одноразовый, живёт 2 минуты.
_CONFIRMS: Dict[str, dict] = {}
# Типизированные (словом): на пользователя, живёт 2 минуты.
_PENDING_TYPED: Dict[int, dict] = {}
# Черновик «своего апстрима»: на пользователя, живёт 2 минуты с последнего
# принятого ответа. Тот же механизм, что у типизированных подтверждений:
# чистится в _sweep_confirms, гаснет любой навигацией вне cu:* и /start.
_CU_DRAFT: Dict[int, dict] = {}
# Pending single-message text prompts for users (us:add) and filters (fl:test, fl:addurl).
_BOT_PROMPT: Dict[int, dict] = {}
CONFIRM_TTL = 120

# Слова типизированных подтверждений — на языке пользователя.
TYPED_WORDS = {
    "rotate_path": {"ru": "СМЕНИТЬ", "en": "ROTATE"},
    "uninstall":   {"ru": "УДАЛИТЬ", "en": "DELETE"},
}
TYPED_WARN_KEY = {"rotate_path": "rotate_warn", "uninstall": "uninstall_warn"}

# Двухшаговые: ключ действия -> ключ текста-предупреждения.
CONFIRM_WARN_KEY = {
    "dot_on": "dot_on_warn",
    "dot_off": "dot_off_warn",
    "svc_stop": "svc_stop_warn",
    "svc_apply": "svc_apply_warn",
    "test_external": "ext_warn",
    "qlog_on": "qlog_on_warn",
    "webui_public_on": "webui_pub_on_warn",
    "webui_public_off": "webui_pub_off_warn",
    "webui_reset_pw": "webui_reset_pw_warn",
}

# ── Мелкие помощники ────────────────────────────────────────────────────

_BACKGROUND_TASKS: set = set()


def spawn_task(coro) -> "asyncio.Task":
    """asyncio.create_task без потери ссылки (иначе GC может собрать
    задачу до завершения — грабли goTelegram, перенесены дословно)."""
    task = asyncio.create_task(coro)
    _BACKGROUND_TASKS.add(task)
    task.add_done_callback(_BACKGROUND_TASKS.discard)
    return task


def _uid(update: Optional[Update]) -> Optional[int]:
    if update is None:
        return None
    user = getattr(update, "effective_user", None)
    return user.id if user else None


def _admins_now() -> set:
    """Состав админов с диска, кэш на несколько секунд.

    ADMIN_IDS заполняется один раз при импорте из окружения юнита и
    пополняется на привязке. Убрать оттуда никого нельзя было: человека
    вычёркивали из bot.env, чтобы отобрать доступ, а бот до перезапуска
    продолжал показывать ему меню. Действие демон бы отбил — он читает
    файл на каждый вызов, — но человек этого не знал и видел рабочий
    интерфейс. Обратное так же неприятно: дописанный в файл админ до
    перезапуска в меню не попадал.
    """
    now = time.time()
    if _ADMIN_CACHE["ids"] is not None and (now - _ADMIN_CACHE["at"]) < 5.0:
        return _ADMIN_CACHE["ids"]
    env: dict = {}
    try:
        for line in Path(BOT_ENV).read_text(encoding="utf-8", errors="ignore").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            env.setdefault(k.strip(), v.strip().strip('"').strip("'"))
    except OSError:
        # Файл не прочитался — остаёмся на том, что знали. Пустой ответ
        # запер бы хозяина снаружи из-за случайного сбоя чтения.
        return set(ADMIN_IDS)
    ids: set = set()
    for key in ("ADMIN_IDS", "ALLOWED_IDS", "ADMIN_ID", "CHAT_ID"):
        raw = env.get(key, "")
        if not raw:
            continue
        ids = {int(x) for x in re.split(r"[,\s]+", raw) if x.isdigit()}
        if ids:
            break
    # Keep startup ADMIN_IDS synchronized with live bot.env so revoking an
    # admin takes effect immediately without restarting godns-bot.
    ADMIN_IDS.clear()
    ADMIN_IDS.update(ids)
    _ADMIN_CACHE["ids"] = ids
    _ADMIN_CACHE["at"] = now
    return ids


def is_admin(user_id: Optional[int]) -> bool:
    if user_id is None:
        return False
    return user_id in _admins_now()


_TG_MAX_MSG = 4096
_MAX_KB_ITEMS = 48
_MAX_RESULT_CHUNKS = 5
_TG_HTML_TOK_RE = re.compile(
    r"(</?(?:b|i|u|s|code|pre|a|blockquote)(?:\s[^>]*)?>|&[a-zA-Z0-9#]+;|[^<&]+|.)",
    re.DOTALL,
)
_TG_TAG_NAME_RE = re.compile(
    r"^<(/?)(b|i|u|s|code|pre|a|blockquote)\b", re.IGNORECASE
)


def _esc(text: str) -> str:
    return html.escape(str(text), quote=False)


def _fit_tg_html(text: str, limit: int = _TG_MAX_MSG) -> str:
    """Guarantee Telegram HTML text fits within `limit` chars without breaking
    HTML tags or character entities (prevents Telegram MESSAGE_TOO_LONG /
    Can't parse entities errors on large lists, logs, or error dumps)."""
    if len(text) <= limit:
        return text
    if limit <= 16:
        return text[:limit]
    out: List[str] = []
    stack: List[str] = []
    used = 0
    ellipsis = "\n…"

    def _close_len() -> int:
        return sum(len(t) + 3 for t in stack)

    for tok in _TG_HTML_TOK_RE.findall(text):
        if tok.startswith("<") and tok.endswith(">"):
            m = _TG_TAG_NAME_RE.match(tok)
            if m:
                is_close = bool(m.group(1))
                tag = m.group(2).lower()
                if is_close:
                    if stack and stack[-1] == tag:
                        rem_close = _close_len() - (len(tag) + 3)
                        if used + len(tok) + rem_close + len(ellipsis) <= limit:
                            out.append(tok)
                            used += len(tok)
                            stack.pop()
                            continue
                        break
                    continue
                if used + len(tok) + _close_len() + len(tag) + 3 + len(ellipsis) <= limit:
                    out.append(tok)
                    used += len(tok)
                    stack.append(tag)
                    continue
                break
        avail = limit - used - _close_len() - len(ellipsis)
        if avail <= 0:
            break
        if len(tok) <= avail:
            out.append(tok)
            used += len(tok)
        else:
            if tok.startswith("&") and tok.endswith(";"):
                break
            piece = tok[:avail]
            nl = piece.rfind("\n")
            if nl > 0 and nl >= avail - 120:
                piece = piece[:nl]
            out.append(piece)
            used += len(piece)
            break

    closing = "".join(f"</{t}>" for t in reversed(stack))
    body = "".join(out).rstrip()
    res = body + ellipsis + closing
    if len(res) > limit:
        over = len(res) - limit
        res = body[:max(0, len(body) - over)] + "…" + closing
    return res


def _clip_pre_html(text: str, limit: int = 3600) -> str:
    """Render raw text inside <pre>…</pre>, guaranteed <= limit wire chars."""
    if _wire_len(text) <= limit:
        return f"<pre>{_esc(text)}</pre>"
    suffix = "\n…"
    budget = max(64, limit - len(suffix))
    lo, hi = 0, len(text)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if _wire_len(text[:mid]) <= budget:
            lo = mid
        else:
            hi = mid - 1
    cut = text[:lo]
    nl = cut.rfind("\n")
    if nl > 0 and nl >= len(cut) - 160:
        cut = cut[:nl]
    return f"<pre>{_esc(cut.rstrip())}{suffix}</pre>"


async def safe_edit(query, text: str, reply_markup=None) -> bool:
    """edit_message_text без падений на «not modified», мёртвых сообщениях
    и переполнении лимита Telegram 4096 символов."""
    text = _fit_tg_html(text)
    try:
        await query.edit_message_text(
            text, reply_markup=reply_markup, parse_mode="HTML",
            disable_web_page_preview=True)
        return True
    except BadRequest as exc:
        low = str(exc).lower()
        if "message is not modified" in low:
            return True
        if ("message to edit not found" in low
                or "message can't be edited" in low
                or "there is no text in the message" in low):
            logger.warning("cannot edit message: %s", exc)
            return False
        raise


async def _safe_answer(query, text: Optional[str] = None,
                       show_alert: bool = False) -> None:
    """Acknowledge Telegram callback query once without crashing on expired
    query IDs; keeps _MsgQuery text replies working."""
    if query is None or not hasattr(query, "answer"):
        return
    if not isinstance(query, _MsgQuery) and getattr(query, "_godns_answered", False):
        return
    if not isinstance(query, _MsgQuery):
        try:
            setattr(query, "_godns_answered", True)
        except Exception:
            pass
    try:
        if text is None and not show_alert:
            await query.answer()
        else:
            await query.answer(text, show_alert=show_alert)
    except Exception as exc:
        logger.debug("callback answer skipped: %s", exc)


def _cb_needs_inflight_slot(data: str) -> bool:
    """True for callbacks guarded by per-user _INFLIGHT."""
    if data.startswith(("r:", "y:")):
        return True
    if data in (
        "up:run", "sni:tg:on", "sni:tg:off", "sni:ex:direct", "sni:ex:warp",
        "sni:warp_setup", "cu:port:def", "cu:plain:go", "cu:save:yes", "cu:save:no",
    ):
        return True
    if data.startswith(("sni:pr:", "us:qr:", "us:prof:", "us:sni:", "fl:tg:")):
        return True
    if data.startswith(("us:fm:", "us:tg:")):
        return len(data.split(":")) == 4
    return False


def _nav_kb(user_id: Optional[int], back_cb: str) -> InlineKeyboardMarkup:
    row = []
    if back_cb and back_cb != "m:main":
        row.append(InlineKeyboardButton(
            _t(user_id, "btn_back"), callback_data=back_cb))
    row.append(InlineKeyboardButton(
        _t(user_id, "btn_main"), callback_data="m:main"))
    return InlineKeyboardMarkup([row])


class _MsgQuery:
    """Обёртка над Message: safe_edit и show_action_result ждут
    query-подобный объект (edit_message_text, message, get_bot).

    Нужна там, где экран рождается не из нажатия кнопки, а из ПРИСЛАННОГО
    текста — слово подтверждения и шаги «своего апстрима»: callback query
    там нет, есть только сообщение, которым мы ответили.
    """

    def __init__(self, message):
        self.message = message

    async def edit_message_text(self, *args, **kwargs):
        return await self.message.edit_text(*args, **kwargs)

    def get_bot(self):
        return self.message.get_bot()

    async def answer(self, text=None, show_alert=False, **_kw):
        # У callback query answer() — подтверждение нажатия, с текстом —
        # всплывашка. У сообщения нажатия нет; текст («занято») отдаём
        # ответным сообщением, чтобы он не потерялся.
        if text:
            await self.message.reply_text(text)


# Предел Telegram — 4096 символов НА ОТПРАВЛЯЕМОЕ сообщение, а отправляем
# мы не сырой текст, а `<pre>` + html-экранирование. Один «&» превращается
# в «&amp;» — рост в пять раз, «<» в «&lt;» — в четыре.
#
# ГРАБЛИ: нарезка считала длину СЫРОГО текста, и на обычном выводе (3478
# символов на проводе при пределе 3500) это было незаметно. Но имя в
# DNS-запросе задаёт клиент, dnsdist пишет его в лог, а оператор смотрит
# лог из чата — то есть текст с угловыми скобками и амперсандами приходит
# СНАРУЖИ. На проверке 4000 таких символов сообщение раздувалось до 17511
# и Telegram отвергал его целиком: оператор видел пустоту вместо журнала.
#
# Поэтому меряем то, что реально уйдёт на провод.
_WIRE_OVERHEAD = len("<pre></pre>")


def _wire_len(text: str) -> int:
    """Длина сообщения после экранирования и обёртки — то, что считает Telegram."""
    return len(_esc(text)) + _WIRE_OVERHEAD


def _chunks(text: str, limit: int = 3500) -> List[str]:
    """Режем по строкам, не по байтам посреди строки.

    `limit` — предел ДЛЯ ОТПРАВЛЯЕМОГО сообщения, а не для сырого текста.
    """
    def split_long(line: str) -> List[str]:
        # Строка, которая одна не влезает. Режем половинным делением по
        # экранированной длине: посимвольный проход по длинному журналу
        # стоил бы квадрата.
        pieces = []
        while _wire_len(line) > limit:
            lo, hi = 1, len(line)
            while lo < hi:
                mid = (lo + hi + 1) // 2
                if _wire_len(line[:mid]) <= limit:
                    lo = mid
                else:
                    hi = mid - 1
            pieces.append(line[:lo])
            line = line[lo:]
        if line:
            pieces.append(line)
        return pieces

    out: List[str] = []
    cur = ""
    for raw_line in text.split("\n"):
        for line in split_long(raw_line):
            candidate = cur + "\n" + line if cur else line
            if cur and _wire_len(candidate) > limit:
                out.append(cur)
                cur = line
            else:
                cur = candidate
    if cur:
        out.append(cur)
    return out or [""]


# Простейший антидребезг: не чаще одного нажатия в 0.7 с на пользователя.
_LAST_TAP: Dict[int, float] = {}


def _too_fast(user_id: int) -> bool:
    now = time.monotonic()
    last = _LAST_TAP.get(user_id, 0.0)
    _LAST_TAP[user_id] = now
    return (now - last) < 0.7


# У пользователя — не больше одной операции в полёте: щёлкать по кнопке
# «полная проверка» пять раз подряд не должно давать пять проверок.
_INFLIGHT: set = set()

# ── Panel: разбор TSV от actions.sh panel ───────────────────────────────


def parse_kv(text: str) -> Dict[str, str]:
    data = {}
    for line in text.split("\n"):
        if "\t" in line:
            key, _, value = line.partition("\t")
            data[key.strip()] = value.strip()
    return data


async def fetch_panel(user_id: int) -> Dict[str, str]:
    res = await rpc_action("panel", [], user_id, 25)
    return parse_kv(res.get("output") or "")


def _fmt_bytes(raw: object) -> str:
    try:
        n = max(0, int(raw or 0))
    except (TypeError, ValueError):
        return "0 B"
    if n < 1024:
        return f"{n} B"
    val = float(n)
    for unit in ("KB", "MB", "GB", "TB"):
        val /= 1024.0
        if val < 1024.0 or unit == "TB":
            return f"{val:.1f} {unit}" if val < 100 else f"{val:.0f} {unit}"
    return f"{n} B"


def _human_date(iso: str) -> str:
    """ISO → 25.11.2026. Пусто или мусор — прочерк."""
    if isinstance(iso, str) and len(iso) == 10 and iso[4] == "-" and iso[7] == "-":
        return f"{iso[8:10]}.{iso[5:7]}.{iso[0:4]}"
    return iso or "—"


def render_status_text(user_id: int, kv: Dict[str, str]) -> str:
    lines = [_t(user_id, "st_title"), ""]
    state = kv.get("state", "not_installed")
    state_txt = {
        "running": _t(user_id, "st_running"),
        "stopped": _t(user_id, "st_stopped"),
    }.get(state, _t(user_id, "st_not_installed"))
    lines.append(f"{_t(user_id, 'st_service')}: <b>{state_txt}</b>")
    if kv.get("drift") == "yes":
        lines.append(_t(user_id, "st_drift"))

    domain = kv.get("domain") or ""
    cert_mode = kv.get("cert_mode") or ""
    cert_host = kv.get("cert_host") or ""
    host_disp = domain
    if cert_mode == "ip" or (not domain and cert_host):
        host_disp = cert_host or domain
        lines.append(
            f"{_t(user_id, 'st_ip_cert')}: <b>{_esc(host_disp or '—')}</b>")
        days = kv.get("ipcert_days_left") or kv.get("cert_days") or ""
        hours = kv.get("ipcert_hours_left") or ""
        until = _human_date(kv.get("cert_until") or "")
        cert = _t(user_id, "st_none")
        if days:
            try:
                if int(days) <= 0 and (not hours or int(hours) <= 0):
                    cert = _tf(user_id, "st_cert_expired_on", until)
                elif hours.isdigit():
                    cert = _tf(user_id, "st_cert_until_hours", until, days, hours)
                else:
                    cert = _tf(user_id, "st_cert_until", until, days)
            except ValueError:
                pass
        lines.append(f"{_t(user_id, 'st_cert')}: {cert}")
    elif domain:
        # Домен и сертификат — РАЗНЫЕ сроки, и раньше они стояли одной
        # строкой: рядом с именем домена печаталось «(сертификат: осталось
        # 89 дн.)» — число без даты, читавшееся как срок ДОМЕНА. Сроки не
        # связаны и чинятся по-разному: сертификат перевыпускается за
        # минуту, регистрация продлевается у регистратора и деньгами.
        reg = ""
        if kv.get("reg_status") == "ok" and kv.get("reg_until"):
            reg = "  " + _tf(user_id, "st_domain_paid",
                             _human_date(kv["reg_until"]))
        lines.append(
            f"{_t(user_id, 'st_domain')}: <b>{_esc(domain)}</b>{reg}")

        days = kv.get("cert_days") or ""
        until = _human_date(kv.get("cert_until") or "")
        cert = _t(user_id, "st_none")
        if days:
            try:
                if int(days) <= 0:
                    cert = _tf(user_id, "st_cert_expired_on", until)
                else:
                    cert = _tf(user_id, "st_cert_until", until, days)
            except ValueError:
                pass
        lines.append(f"{_t(user_id, 'st_cert')}: {cert}")
    else:
        lines.append(
            f"{_t(user_id, 'st_domain')}: {_t(user_id, 'st_none')}")

    doh = kv.get("doh_url") or ""
    if doh:
        lines.append("")
        lines.append(f"{_t(user_id, 'st_doh')}: <code>{_esc(doh)}</code>")
        # Адрес DoT — только при dot_enabled=yes: выключенный DoT не имеет
        # права выглядеть живым адресом (железное правило goDNS).
        if kv.get("dot_enabled") == "yes":
            dot_host = (
                f"[{host_disp}]"
                if ":" in host_disp and not host_disp.startswith("[")
                else host_disp
            )
            lines.append(
                f"{_t(user_id, 'st_dot')}: <code>"
                f"{_esc(dot_host)}:{_esc(kv.get('dot_port') or '853')}</code>")
        else:
            lines.append(
                f"{_t(user_id, 'st_dot')}: {_t(user_id, 'st_dot_off')}")

    raw_bip = (kv.get("bind_ip") or "").strip()
    raw_bip6 = (kv.get("bind_ip6") or "").strip()
    v4_off = raw_bip.lower() in ("none", "off")
    v6_off = raw_bip6.lower() in ("none", "off")
    bip = "" if (v4_off or raw_bip.lower() in ("", "all", "*", "0.0.0.0")) else raw_bip
    bip6 = "" if (v6_off or raw_bip6.lower() in ("", "all", "*", "::")) else raw_bip6
    if v4_off:
        bip_show = _tf(user_id, "st_bind_v6_only", f"<code>{_esc(bip6 or '::')}</code>")
    elif bip and bip6:
        bip_show = f"<code>{_esc(bip)}</code> + <code>{_esc(bip6)}</code>"
    elif bip or bip6:
        bip_show = f"<code>{_esc(bip or bip6)}</code>"
    elif v6_off:
        bip_show = _t(user_id, "st_bind_v4_only")
    else:
        bip_show = _t(user_id, "st_bind_all")
    lines.append(f"{_t(user_id, 'st_bind_ip')}: {bip_show}")

    lines.append("")
    policy = kv.get("policy") or ""
    if policy:
        pol_txt = _t(user_id, "policy_roundrobin") \
            if policy == "roundrobin" else _t(user_id, "policy_fastest")
        lines.append(f"{_t(user_id, 'st_policy')}: {pol_txt}")
    ups_n = kv.get("upstream_count") or "0"
    ups = kv.get("upstreams") or ""
    if ups:
        ups_disp = ups
        if len(ups_disp) > 120:
            cut = ups_disp[:120]
            ups_disp = (cut.rsplit(",", 1)[0] if "," in cut else cut) + ", …"
        lines.append(
            f"{_t(user_id, 'st_upstreams')}: <b>{_esc(ups_n)}</b> "
            f"(<code>{_esc(ups_disp)}</code>)")

    u_tot = kv.get("users_total") or "0"
    if u_tot.isdigit() and int(u_tot) > 0:
        u_act = kv.get("users_active") or "0"
        lines.append(
            f"{_t(user_id, 'st_users')}: "
            f"<b>{_esc(_tf(user_id, 'st_users_fmt', u_act, u_tot))}</b>")

    fl_en = (kv.get("filters_enabled") or "no") == "yes"
    fl_cnt = kv.get("filters_rules") or "0"
    fl_cnt_fmt = (f"{int(fl_cnt):,}".replace(",", " ") if fl_cnt.isdigit() else fl_cnt)
    if fl_en:
        lines.append(
            f"{_t(user_id, 'st_filters')}: "
            f"<b>{_esc(_tf(user_id, 'st_filters_on', fl_cnt_fmt))}</b>")
    else:
        lines.append(f"{_t(user_id, 'st_filters')}: {_t(user_id, 'st_filters_off')}")

    q24_s = kv.get("q24") or ""
    b24_s = kv.get("b24") or "0"
    if (q24_s.isdigit() and int(q24_s) > 0) or kv.get("qdb_live") == "yes":
        q24_fmt = f"{int(q24_s):,}".replace(",", " ") if q24_s.isdigit() else (q24_s or "0")
        b24_fmt = f"{int(b24_s):,}".replace(",", " ") if b24_s.isdigit() else b24_s
        lines.append(
            f"{_t(user_id, 'st_q24')}: "
            f"<b>{_esc(_tf(user_id, 'st_q24_fmt', q24_fmt, b24_fmt))}</b>")

    sni_en = (kv.get("sni_enabled") or "no") == "yes"
    if sni_en:
        sni_act = kv.get("sni_active_conns") or "0"
        sni_dn = _fmt_bytes(kv.get("sni_24h_down") or 0)
        sni_up = _fmt_bytes(kv.get("sni_24h_up") or 0)
        lines.append(
            f"{_t(user_id, 'st_sni')}: "
            f"<b>{_esc(_tf(user_id, 'st_sni_on', sni_act, sni_dn, sni_up))}</b>")
    else:
        lines.append(f"{_t(user_id, 'st_sni')}: {_t(user_id, 'st_sni_off')}")
    return "\n".join(lines)


# ── Клавиатуры меню ─────────────────────────────────────────────────────


def main_menu_kb(user_id: int, webapp_url: str = "") -> InlineKeyboardMarkup:
    rows = [
        [InlineKeyboardButton(_t(user_id, "btn_status"), callback_data="v:status"),
         InlineKeyboardButton(_t(user_id, "btn_stats"), callback_data="r:stats")],
        [InlineKeyboardButton(_t(user_id, "btn_users"), callback_data="m:users"),
         InlineKeyboardButton(_t(user_id, "btn_filters"), callback_data="m:filters")],
        [InlineKeyboardButton(_t(user_id, "btn_sni"), callback_data="m:sni")],
        [InlineKeyboardButton(_t(user_id, "btn_cert"), callback_data="m:cert"),
         InlineKeyboardButton(_t(user_id, "btn_ups"), callback_data="m:ups")],
        [InlineKeyboardButton(_t(user_id, "btn_ports"), callback_data="m:ports"),
         InlineKeyboardButton(_t(user_id, "btn_test"), callback_data="m:test")],
        [InlineKeyboardButton(_t(user_id, "btn_svc"), callback_data="m:svc"),
         InlineKeyboardButton(_t(user_id, "btn_backup"), callback_data="m:bk")],
        [InlineKeyboardButton(_t(user_id, "btn_connect"), callback_data="m:cn"),
         InlineKeyboardButton(_t(user_id, "btn_lang"), callback_data="m:lang")],
    ]
    if webapp_url:
        rows.append([InlineKeyboardButton(
            _t(user_id, "btn_webapp"), web_app=WebAppInfo(url=webapp_url))])
    return InlineKeyboardMarkup(rows)


def _menu_kb(user_id: int, items: List[Tuple[str, str]],
             back_cb: str = "m:main", cols: int = 2,
             full_width_cbs: Tuple[str, ...] = ()) -> InlineKeyboardMarkup:
    rows: List[List[InlineKeyboardButton]] = []
    buf: List[InlineKeyboardButton] = []
    full_set = set(full_width_cbs)
    for key, cb in items:
        btn = InlineKeyboardButton(_t(user_id, key), callback_data=cb)
        if cols <= 1 or cb in full_set:
            if buf:
                rows.append(buf)
                buf = []
            rows.append([btn])
        else:
            buf.append(btn)
            if len(buf) >= cols:
                rows.append(buf)
                buf = []
    if buf:
        rows.append(buf)
    if back_cb != "m:main":
        rows.append([
            InlineKeyboardButton(_t(user_id, "btn_back"), callback_data=back_cb),
            InlineKeyboardButton(_t(user_id, "btn_main"), callback_data="m:main"),
        ])
    else:
        rows.append([InlineKeyboardButton(
            _t(user_id, "btn_main"), callback_data=back_cb)])
    return InlineKeyboardMarkup(rows)


MENUS = {
    "m:cert": ("cert_title", [
        ("cert_show_btn", "r:cert_info"),
        ("cert_hook_btn", "r:cert_hook"),
    ], "cert_ssh_hint"),
    "m:ups": ("ups_title", [
        ("ups_report_btn", "r:upstream_report"),
        ("ups_measure_btn", "r:measure"),
        ("ups_policy_btn", "m:policy"),
    ], "ups_ssh_hint"),
    # Кнопки этих меню собираются динамически в render_*_menu; записи в MENUS
    # сохраняют декларацию всех доступных переходов для диспетчера и тестов.
    "m:ports": ("ports_title", [
        ("ports_info_btn", "r:ports_info"),
        ("ports_ipmap_btn", "r:ip_map_info"),
        ("ports_dot_on_btn", "c:dot_on"),
        ("ports_dot_off_btn", "c:dot_off"),
        ("ports_rl_btn", "m:ratelimit"),
        ("ports_rotate_btn", "t:rotate_path"),
    ], "ports_ssh_hint"),
    "m:ratelimit": ("rl_title", [
        ("rl_off_btn", "r:rl_0"),
        ("rl_100_btn", "r:rl_100"),
        ("rl_200_btn", "r:rl_200"),
        ("rl_500_btn", "r:rl_500"),
        ("rl_1000_btn", "r:rl_1000"),
    ], None),
    "m:test": ("test_title", [
        ("test_quick_btn", "r:test_quick"),
        ("test_full_btn", "r:test_full"),
        ("test_ext_btn", "c:test_external"),
        ("test_leak_btn", "r:test_leak"),
        ("test_logs_btn", "r:svc_logs"),
        ("qlog_on_btn", "c:qlog_on"),
        ("qlog_off_btn", "r:qlog_off"),
    ], None),
    "m:svc": ("svc_title", [
        ("svc_status_btn", "r:svc_status"),
        ("svc_start_btn", "r:svc_start"),
        ("svc_stop_btn", "c:svc_stop"),
        ("svc_apply_btn", "c:svc_apply"),
        ("svc_logs_btn", "r:svc_logs"),
        ("svc_conf_btn", "r:svc_showconf"),
        ("svc_reload_btn", "r:reload_certs"),
        ("svc_webui_btn", "m:webui"),
        ("svc_update_btn", "m:update"),
        ("svc_uninstall_btn", "t:uninstall"),
    ], None),
    "m:update": ("upd_title", [], None),
    "m:sni": ("sni_title", [], None),
    "m:webui": ("webui_title", [
        ("webui_pub_on_btn", "c:webui_public_on"),
        ("webui_pub_off_btn", "c:webui_public_off"),
        ("webui_reset_pw_btn", "c:webui_reset_pw"),
    ], None),
    "m:bk": ("bk_title", [
        ("bk_create_btn", "r:backup_create"),
        ("bk_list_btn", "r:backup_list"),
        ("bk_sched_btn", "m:bk_sched"),
    ], "bk_ssh_hint"),
    "m:bk_sched": ("bk_sched_title", [
        ("bk_daily_btn", "r:bk_daily"),
        ("bk_weekly_btn", "r:bk_weekly"),
        ("bk_monthly_btn", "r:bk_monthly"),
        ("bk_off_btn", "r:bk_off"),
    ], None),
    "m:cn": ("cn_title", [
        ("cn_routers_btn", "r:snip_routers"),
        ("cn_os_btn", "r:snip_os"),
        ("cn_browsers_btn", "r:snip_browsers"),
        ("cn_qr_android_btn", "r:qr_android"),
        ("cn_qr_ios_btn", "r:qr_ios"),
        ("cn_profile_btn", "r:snip_profile"),
        ("cn_all_btn", "r:snip_all"),
    ], None),
    "m:users": ("users_title", [
        ("users_list_btn", "us:list"),
        ("users_card_btn", "us:card"),
        ("users_add_btn", "us:add"),
        ("users_toggle_btn", "us:tg"),
        ("users_rm_btn", "us:rm"),
    ], "users_hint"),
    "m:filters": ("filters_title", [
        ("filters_status_btn", "r:filters_status"),
        ("filters_on_btn", "r:filters_on"),
        ("filters_off_btn", "r:filters_off"),
        ("filters_src_btn", "fl:src"),
        ("filters_sync_btn", "r:filters_sync"),
        ("filters_act_btn", "m:fl_act"),
        ("filters_sched_btn", "m:fl_sched"),
        ("filters_custom_btn", "fl:custom"),
        ("filters_test_btn", "fl:test"),
        ("filters_addurl_btn", "fl:addurl"),
        ("filters_rm_btn", "fl:rm"),
    ], "filters_hint"),
    "m:fl_act": ("filters_act_title", [
        ("filters_act_nx_btn", "r:fl_act_nxdomain"),
        ("filters_act_zero_btn", "r:fl_act_zero"),
        ("filters_act_ref_btn", "r:fl_act_refused"),
    ], None),
    "m:fl_sched": ("filters_sched_title", [
        ("filters_sched_off_btn", "r:fl_sched_off"),
        ("filters_sched_6h_btn", "r:fl_sched_6h"),
        ("filters_sched_12h_btn", "r:fl_sched_12h"),
        ("filters_sched_24h_btn", "r:fl_sched_24h"),
    ], None),
}


# ── Отрисовка отчёта действия ───────────────────────────────────────────


def _extract_media(output: str):
    """Вынуть из вывода строки-маркеры TGPHOTO:/TGFILE:.

    Контракт с actions.sh: действие печатает `TGPHOTO:/путь` или
    `TGFILE:/путь`, бот шлёт содержимое фотографией/документом, а
    остальной текст уходит сообщением как обычно. Пути принимаются ТОЛЬКО
    из каталога состояния бота: маркер едет через тот же канал, что и
    журнал dnsdist, а в журнале бывают строки, пришедшие от посторонних
    клиентов, — путь из такой строки читать нельзя.
    """
    allowed = os.path.realpath(
        os.path.join(os.environ.get("GODNS_BOT_STATE", "/opt/godns/bot/state"),
                     "share"))
    media, kept = [], []
    for line in output.splitlines():
        s = line.strip()
        kind = None
        if s.startswith("TGPHOTO:"):
            kind = "photo"
        elif s.startswith("TGFILE:"):
            kind = "file"
        if kind is None:
            kept.append(line)
            continue
        path = s.split(":", 1)[1].strip()
        real = os.path.realpath(path)
        if real == allowed or not real.startswith(allowed + os.sep):
            # Не наш каталог — маркер игнорируем, строку не показываем:
            # в ней путь, который никому не нужен.
            continue
        media.append((kind, real))
    return media, "\n".join(kept).strip()


async def _send_media(bot, chat_id: int, media) -> None:
    for kind, path in media:
        try:
            with open(path, "rb") as fh:
                if kind == "photo":
                    await bot.send_photo(chat_id, fh)
                else:
                    await bot.send_document(
                        chat_id, fh,
                        filename=os.path.basename(path))
        except Exception:
            logger.exception("media send failed: %s", path)


async def show_action_result(query, user_id: int, action_key: str,
                             res: dict) -> None:
    back_cb = _BACK_OF.get(action_key, "m:main")
    kb = _nav_kb(user_id, back_cb)
    rc = res.get("rc")
    output = (res.get("output") or "").strip()
    media, output = _extract_media(output)

    if res.get("busy"):
        await safe_edit(query, _t(user_id, "busy"), reply_markup=kb)
        return
    if res.get("timeout"):
        await safe_edit(
            query, _tf(user_id, "timeout_msg", res["timeout"]),
            reply_markup=kb)
        return

    status = _t(user_id, "ok_done") if rc == 0 else _t(user_id, "fail_done")
    if media:
        await _send_media(query.get_bot(), query.message.chat_id, media)
    if not output:
        await safe_edit(query, status, reply_markup=kb)
        return

    parts = _chunks(output)
    first = f"<pre>{_esc(parts[0])}</pre>"
    if len(parts) == 1:
        await safe_edit(query, f"{first}\n{status}", reply_markup=kb)
        return
    await safe_edit(query, first)
    chat_id = query.message.chat_id
    bot = query.get_bot()
    if len(parts) > _MAX_RESULT_CHUNKS:
        middle_omit = parts[3:-1]
        omitted_lines = sum(p.count("\n") + 1 for p in middle_omit)
        for part in parts[1:3]:
            await bot.send_message(
                chat_id, f"<pre>{_esc(part)}</pre>", parse_mode="HTML")
        tail_msg = _fit_tg_html(
            f"<i>… +{omitted_lines} …</i>\n<pre>{_esc(parts[-1])}</pre>\n{status}"
        )
        await bot.send_message(
            chat_id, tail_msg, parse_mode="HTML", reply_markup=kb)
        return
    for part in parts[1:-1]:
        await bot.send_message(
            chat_id, f"<pre>{_esc(part)}</pre>", parse_mode="HTML")
    await bot.send_message(
        chat_id, _fit_tg_html(f"<pre>{_esc(parts[-1])}</pre>\n{status}"),
        parse_mode="HTML", reply_markup=kb)


async def _show_rpc_failure(query, user_id: int, exc: BaseException,
                            what: str) -> None:
    """Единый отчёт о сбое запуска: демон недоступен / демон отказал /
    прочее. Само сообщение шлём под try: сбой отчёта о сбое не должен
    ронять задачу с несобранным исключением."""
    if isinstance(exc, RpcTransportError):
        text = _t(user_id, "rpc_down")
    elif isinstance(exc, RpcError):
        text = f"✗ <code>{_esc(exc)}</code>"
    else:
        logger.error("action %s failed", what, exc_info=exc)
        text = _t(user_id, "fail_done")
    try:
        await safe_edit(query, text, reply_markup=_nav_kb(user_id, "m:main"))
    except Exception:
        pass


async def run_and_show(query, user_id: int, action_key: str,
                       args_override: Optional[List[str]] = None) -> None:
    """Запуск действия + отчёт. Вызывается из spawn_task: длинные
    проверки не должны замораживать обработку других сообщений.

    args_override — аргументы, известные только в момент нажатия (id
    своего апстрима из карточки удаления); по умолчанию — из ACTION_SPECS.
    """
    try:
        name, args, timeout = ACTION_SPECS[action_key]
        if args_override is not None:
            args = args_override
        res = await rpc_action(name, args, user_id, timeout)
        if action_key in ("webui_public_on", "webui_public_off") and res.get("rc") == 0:
            await _refresh_chat_menu_button(query.get_bot(), user_id, force=True)
        if action_key == "users_rotate" and res.get("rc") == 0 and not res.get("busy") and not res.get("timeout"):
            kv = parse_kv(res.get("output") or "")
            lines = [_t(user_id, "users_rotated_msg")]
            if kv.get("doh_url"):
                lines.append(f"\nDoH:\n<code>{_esc(kv['doh_url'])}</code>")
            if kv.get("dot_host"):
                lines.append(f"\nDoT:\n<code>{_esc(kv['dot_host'])}</code>")
            await safe_edit(
                query, "\n".join(lines),
                reply_markup=_nav_kb(user_id, "m:users"))
            return
        await show_action_result(query, user_id, action_key, res)
    except Exception as exc:
        await _show_rpc_failure(query, user_id, exc, action_key)
    finally:
        _INFLIGHT.discard(user_id)


async def launch_action(query, user_id: int, action_key: str,
                        args_override: Optional[List[str]] = None) -> None:
    if user_id in _INFLIGHT:
        await _safe_answer(query, _t(user_id, "busy"), show_alert=True)
        return
    await _safe_answer(query)
    _INFLIGHT.add(user_id)
    # ГРАБЛИ: между add() и spawn_task() стоит сетевой вызов. safe_edit
    # гасит только BadRequest, а TimedOut/NetworkError из PTB летят наверх —
    # и user_id оставался в _INFLIGHT НАВСЕГДА. Дальше любое нажатие
    # отвечало «другая операция ещё выполняется», и вылечить это мог только
    # перезапуск бота. Снимаем отметку на любом исходе, кроме успешного
    # запуска задачи: с этого момента её снимет run_and_show.
    try:
        _name, _args, timeout = ACTION_SPECS[action_key]
        if timeout > 90:
            text = _tf(user_id, "working_long", timeout)
        else:
            text = _t(user_id, "working")
        await safe_edit(query, text)
    except Exception:
        _INFLIGHT.discard(user_id)
        raise
    spawn_task(run_and_show(query, user_id, action_key, args_override))


# ── Экраны ──────────────────────────────────────────────────────────────


async def render_main(target, user_id: int, *, edit: bool) -> None:
    webapp = await _webapp_url(user_id)
    kb = main_menu_kb(user_id, webapp)
    text = _t(user_id, "main_title")
    if edit:
        await safe_edit(target, text, reply_markup=kb)
    else:
        await target.reply_text(
            text, reply_markup=kb, parse_mode="HTML",
            disable_web_page_preview=True)


# ГРАБЛИ: отметкой «никогда не спрашивали» здесь стоял ноль, а
# time.monotonic() отсчитывается от НЕОПРЕДЕЛЁННОГО начала: на Linux это
# время с загрузки (большое число), а на macOS — почти ноль. При малом
# значении самый первый вызов попадал в «кэш свеж» и возвращал пустую
# начальную строку, то есть кнопка мини-приложения не появлялась вовсе.
# Отметка «не спрашивали» обязана быть заведомо недостижимой, а не нулём.
_WEBAPP_NEVER = float("-inf")
_WEBAPP_CACHE = {"url": "", "ts": _WEBAPP_NEVER}


WEBAPP_TTL_OK = 300      # удачный ответ живёт 5 минут
WEBAPP_TTL_FAIL = 20     # неудачный — секунды, чтобы не долбить демона


async def _webapp_url(user_id: int, force: bool = False) -> str:
    """Адрес мини-аппа — из panel (его собирает root-демон из config.json;
    сам бот config.json прочитать не может и не должен).

    На транспортной/RPC-ошибке прежний удачный адрес сохраняется (чтобы
    временный сбой не прятал кнопку), а на УСПЕШНОМ ответе panel с пустым
    webui_url (панель выключена / HTTPS закрыт) кэш честно очищается.
    """
    now = time.monotonic()
    ttl = WEBAPP_TTL_OK if _WEBAPP_CACHE["url"] else WEBAPP_TTL_FAIL
    if not force and now - _WEBAPP_CACHE["ts"] < ttl:
        return _WEBAPP_CACHE["url"]
    url = ""
    ok_reply = False
    try:
        kv = await fetch_panel(user_id)
        ok_reply = True
        url = kv.get("webui_url") or ""
        if not url.startswith("https://"):
            url = ""
    except (RpcTransportError, RpcError):
        url = ""
    if ok_reply:
        _WEBAPP_CACHE.update(url=url, ts=now)
    else:
        # Ошибка RPC — прежний удачный адрес сохраняем, но не держим
        # неудачу в кэше дольше WEBAPP_TTL_FAIL.
        _WEBAPP_CACHE["ts"] = now
    return _WEBAPP_CACHE["url"]


async def _refresh_chat_menu_button(bot, user_id: int, force: bool = False) -> None:
    try:
        if force:
            invalidate_rpc_read_cache()
        url = await _webapp_url(user_id, force=force) if user_id else ""
        if url:
            await bot.set_chat_menu_button(
                menu_button=MenuButtonWebApp(
                    text="goDNS pro", web_app=WebAppInfo(url=url)))
        else:
            await bot.set_chat_menu_button(
                menu_button=MenuButtonCommands())
    except Exception as exc:
        logger.warning("set_chat_menu_button failed: %s", exc)


async def render_status(query, user_id: int) -> None:
    try:
        kv = await fetch_panel(user_id)
    except RpcTransportError:
        await safe_edit(query, _t(user_id, "rpc_down"),
                        reply_markup=_nav_kb(user_id, "m:main"))
        return
    except RpcError as exc:
        await safe_edit(query, f"✗ <code>{_esc(exc)}</code>",
                        reply_markup=_nav_kb(user_id, "m:main"))
        return
    kb = InlineKeyboardMarkup([[
        InlineKeyboardButton(_t(user_id, "btn_refresh"),
                             callback_data="v:status"),
        InlineKeyboardButton(_t(user_id, "btn_main"),
                             callback_data="m:main"),
    ]])
    await safe_edit(query, render_status_text(user_id, kv), reply_markup=kb)


async def render_menu(query, user_id: int, menu_key: str) -> None:
    title_key, items, hint_key = MENUS[menu_key]
    text = _t(user_id, title_key)
    if hint_key:
        text += "\n\n<i>" + _t(user_id, hint_key) + "</i>"
    full_cbs = ("t:uninstall", "t:rotate_path") if menu_key == "m:svc" else ()
    await safe_edit(
        query, text,
        reply_markup=_menu_kb(user_id, items, cols=2, full_width_cbs=full_cbs))


async def render_webui_menu(query, user_id: int) -> None:
    kv = {}
    try:
        res = await rpc_action("webui_status", [], user_id, 30)
        if res.get("rc") == 0:
            kv = parse_kv(res.get("output") or "")
    except (RpcTransportError, RpcError):
        pass
    inst = kv.get("installed") == "yes"
    if not inst:
        await safe_edit(
            query,
            _t(user_id, "webui_title") + "\n\n" + _t(user_id, "webui_not_installed"),
            reply_markup=_nav_kb(user_id, "m:svc"))
        return
    running = kv.get("running") == "yes"
    pub_on = kv.get("public_enabled", "yes") != "no"
    pw_set = kv.get("password_set") == "yes"
    login = kv.get("login") or "admin"
    url = kv.get("url") or ""
    svc_txt = _t(user_id, "st_running") if running else _t(user_id, "st_stopped")
    https_txt = _t(user_id, "webui_https_on") if pub_on else _t(user_id, "webui_https_off")
    pw_txt = _tf(user_id, "webui_pw_set", _esc(login)) if pw_set else _t(user_id, "webui_pw_unset")
    lines = [
        _t(user_id, "webui_title"), "",
        f"{_t(user_id, 'st_service')}: <b>{_esc(svc_txt)}</b>",
        f"{_t(user_id, 'webui_https_lbl')}: <b>{_esc(https_txt)}</b>",
        f"{_t(user_id, 'webui_pw_lbl')}: <b>{pw_txt}</b>",
    ]
    if url:
        lines.append(f"URL: <code>{_esc(url)}</code>")
    items = [
        ("webui_pub_off_btn", "c:webui_public_off") if pub_on else ("webui_pub_on_btn", "c:webui_public_on"),
        ("webui_reset_pw_btn", "c:webui_reset_pw"),
    ]
    await safe_edit(
        query, "\n".join(lines),
        reply_markup=_menu_kb(user_id, items, back_cb="m:svc", cols=2))


async def render_policy_menu(query, user_id: int) -> None:
    try:
        kv = await fetch_panel(user_id)
    except (RpcTransportError, RpcError):
        kv = {}
    policy = kv.get("policy") or "fastest"
    pol_txt = _t(user_id, "policy_roundrobin") \
        if policy == "roundrobin" else _t(user_id, "policy_fastest")
    kb = InlineKeyboardMarkup([
        [InlineKeyboardButton(_t(user_id, "ups_policy_fastest_btn"),
                              callback_data="r:policy_fastest")],
        [InlineKeyboardButton(_t(user_id, "ups_policy_rr_btn"),
                              callback_data="r:policy_roundrobin")],
        [InlineKeyboardButton(_t(user_id, "btn_back"), callback_data="m:ups"),
         InlineKeyboardButton(_t(user_id, "btn_main"), callback_data="m:main")],
    ])
    await safe_edit(query, _tf(user_id, "ups_policy_title", pol_txt),
                    reply_markup=kb)


async def render_test_menu(query, user_id: int) -> None:
    """Меню проверки — с живым состоянием подробного лога в заголовке
    и одной контекстной кнопкой переключения (вкл или выкл)."""
    state = "unknown"
    try:
        res = await rpc_action("qlog_state", [], user_id, 25)
        state = parse_kv(res.get("output") or "").get("qlog", "unknown")
    except (RpcTransportError, RpcError):
        pass
    items = [
        ("test_quick_btn", "r:test_quick"),
        ("test_full_btn", "r:test_full"),
        ("test_ext_btn", "c:test_external"),
        ("test_leak_btn", "r:test_leak"),
        ("test_logs_btn", "r:svc_logs"),
        ("qlog_off_btn", "r:qlog_off") if state == "on" else ("qlog_on_btn", "c:qlog_on"),
    ]
    label = {
        "on": _t(user_id, "qlog_on"),
        "off": _t(user_id, "qlog_off"),
    }.get(state, _t(user_id, "qlog_unknown"))
    text = (_t(user_id, "test_title") + "\n\n"
            + _t(user_id, "qlog_label") + " <b>" + label + "</b>")
    await safe_edit(query, text, reply_markup=_menu_kb(user_id, items, cols=2))


# ── Подтверждения ───────────────────────────────────────────────────────


def _sweep_confirms() -> None:
    """Одна функция — словари с TTL: токены, типизированные слова,
    черновики «своего апстрима» и текстовые шаги пользователей/фильтров."""
    now = time.monotonic()
    for token in [k for k, v in _CONFIRMS.items() if v["exp"] < now]:
        _CONFIRMS.pop(token, None)
    for uid in [k for k, v in _PENDING_TYPED.items() if v["exp"] < now]:
        _PENDING_TYPED.pop(uid, None)
    for uid in [k for k, v in _CU_DRAFT.items() if v["exp"] < now]:
        _CU_DRAFT.pop(uid, None)
    for uid in [k for k, v in _BOT_PROMPT.items() if v["exp"] < now]:
        _BOT_PROMPT.pop(uid, None)


async def ask_confirm(query, user_id: int, action_key: str,
                      args: Optional[List[str]] = None,
                      warn: Optional[str] = None) -> None:
    """Двухшаговое подтверждение кнопкой.

    args — аргументы действия, известные только сейчас (id своего апстрима);
    они едут в записи токена и попадают в launch_action при «y:». warn —
    готовый текст экрана; без него — ключ из CONFIRM_WARN_KEY.
    """
    _sweep_confirms()
    token = secrets.token_urlsafe(9)
    _CONFIRMS[token] = {
        "uid": user_id, "action": action_key, "args": args,
        "exp": time.monotonic() + CONFIRM_TTL,
    }
    if warn is None:
        warn = _t(user_id, CONFIRM_WARN_KEY[action_key])
    back_cb = _BACK_OF.get(action_key, "m:main")
    kb = InlineKeyboardMarkup([
        [InlineKeyboardButton(_t(user_id, "btn_confirm"),
                              callback_data=f"y:{token}")],
        [InlineKeyboardButton(_t(user_id, "btn_cancel"),
                              callback_data=back_cb)],
    ])
    await safe_edit(query, warn, reply_markup=kb)


async def ask_typed(query, user_id: int, action_key: str) -> None:
    _sweep_confirms()
    lang = get_user_lang(user_id)
    word = TYPED_WORDS[action_key].get(lang) or TYPED_WORDS[action_key]["ru"]
    _PENDING_TYPED[user_id] = {
        "action": action_key, "word": word,
        "exp": time.monotonic() + CONFIRM_TTL,
        "chat_id": query.message.chat_id if query.message else None,
    }
    back_cb = _BACK_OF.get(action_key, "m:main")
    kb = InlineKeyboardMarkup([[InlineKeyboardButton(
        _t(user_id, "btn_cancel"), callback_data=back_cb)]])
    await safe_edit(query, _tf(user_id, TYPED_WARN_KEY[action_key], word),
                    reply_markup=kb)


# ── Свой апстрим: поток cu:* ────────────────────────────────────────────
# Единственный экран бота, которому нужен СВОБОДНЫЙ текст (адрес, порт,
# имя). Механизм тот же, что у типизированных подтверждений: черновик на
# пользователя с TTL CONFIRM_TTL, чистится в _sweep_confirms, гаснет любой
# навигацией вне cu:* и /start. ConversationHandler не заводим: один
# словарь рядом с _PENDING_TYPED понятнее второго механизма состояний.
#
# Порядок шагов — тот же, что в SSH (custom_upstream_add), и решает его не
# бот, а lib/webui.sh: предупреждение о plain к публичному адресу приходит
# ДО пробы (rc 4), и без ack ни проба, ни запись не выполняются на стороне
# демона. Бот лишь показывает и переспрашивает.
#
# Экраны шагов рисуются safe_edit в исходном сообщении меню; ответы на
# текст — новым сообщением через _MsgQuery, и дальше кнопки живут на нём.

_CU_HOST_RE = re.compile(r"^[A-Za-z0-9:][A-Za-z0-9.:-]{0,252}$")
_CU_PATH_RE = re.compile(r"^/[A-Za-z0-9._~%/-]{0,127}$")
_CU_NAME_RE = re.compile(r"^[^\x00-\x1f\x7f|;]{1,40}$")
_CU_ID_RE = re.compile(r"^custom-[a-z0-9]([a-z0-9-]{0,38}[a-z0-9])?$")


def _cu_port_ok(port: str) -> bool:
    return bool(re.fullmatch(r"[1-9][0-9]{0,4}", port or "")) and int(port) <= 65535


def _cu_parse_address(proto: str, text: str) -> Optional[Tuple[str, str, str]]:
    """Адрес свободным текстом → (host, port, path) или None.

    Правила — те же, что у SSH-экрана (godns.sh custom_upstream_add):
    снять https:// и http://, для doh отделить путь после первого «/»,
    затем [v6]:port · [v6] · голый v6 (два двоеточия и больше) · host:port
    · host. Хост — только [A-Za-z0-9.:-], регэксп границы демона: бот не
    отправляет то, что демон заведомо отвергнет, — человеку нужна фраза,
    а не «-32602». Порт в адресе — 1..65535, путь — как _prov_valid_path.
    Пустой порт/путь — «по умолчанию», решает lib.

    Пробелы ВНУТРИ адреса — отказ, а не склейка: SSH-экран удаляет их
    (tr -d), и «host with space» молча превращался бы в «hostwithspace».
    Чистая функция: test_bot.sh достаёт её из дерева и гоняет по случаям.
    """
    raw = (text or "").strip()
    if not raw:
        return None
    if raw.startswith("https://"):
        raw = raw[len("https://"):]
    elif raw.startswith("http://"):
        raw = raw[len("http://"):]
    path = ""
    if proto == "doh" and "/" in raw:
        raw, _, tail = raw.partition("/")
        path = "/" + tail
    host, port = raw, ""
    if raw.startswith("["):
        host, closed, rest = raw[1:].partition("]")
        if not closed:
            return None
        if rest:
            if not rest.startswith(":"):
                return None
            port = rest[1:]
    elif raw.count(":") >= 2:
        host = raw                                   # голый IPv6
    elif ":" in raw:
        host, _, port = raw.partition(":")
    if not host or not _CU_HOST_RE.fullmatch(host):
        return None
    if port and not _cu_port_ok(port):
        return None
    if path and not _CU_PATH_RE.fullmatch(path):
        return None
    return host, port, path


def _cu_valid_name(name: str) -> bool:
    """До 40 знаков, без управляющих символов и без «|» и «;» —
    разделителей записи custom_upstreams."""
    return bool(_CU_NAME_RE.fullmatch(name or ""))


def _cu_parse_list(text: str) -> dict:
    """Вывод custom_list → {"max", "set_count", "items": [...]}.

    Строки различаются числом полей: две — служебные пары (max печатает
    фасад, set_count — lib), шесть — записи id/name/proto/addr/sni/in_set.
    Путь DoH в списке отсутствует по построению: lib его не печатает.
    """
    info = {"max": 8, "set_count": 0, "items": []}
    for line in (text or "").split("\n"):
        f = line.rstrip("\r").split("\t")
        if len(f) == 2:
            if f[0] == "max" and f[1].strip().isdigit():
                info["max"] = int(f[1])
            elif f[0] == "set_count" and f[1].strip().isdigit():
                info["set_count"] = int(f[1])
        elif len(f) >= 6 and f[0].startswith("custom-"):
            info["items"].append({
                "id": f[0], "name": f[1] or f[0], "proto": f[2] or "dot",
                "addr": f[3], "sni": f[4], "in_set": f[5].strip() == "yes",
            })
    return info


def _cu_addr_display(ip: str, port: str) -> str:
    return f"[{ip}]:{port}" if ":" in ip else f"{ip}:{port}"


def _cu_default_name(draft: dict) -> str:
    return draft.get("sni") or draft.get("ip") or draft.get("host") or ""


def _without_kv(text: str, keys=None) -> str:
    """Убрать TSV-строки (ключ<TAB>значение) из вывода: это машинные метки
    для разбора, человеку в <pre> они не нужны. keys=None — все такие."""
    kept = []
    for line in (text or "").split("\n"):
        if "\t" in line and (keys is None or line.split("\t", 1)[0] in keys):
            continue
        kept.append(line)
    return "\n".join(kept).strip()


def _cu_new_draft(proto: str, chat_id) -> dict:
    return {
        "await": None,        # чего ждём текстом: addr | port | name; None — кнопку
        "proto": proto, "host": "", "port": "", "path": "", "name": "",
        "ip": "", "sni": "", "private": None, "probe_ok": None,
        "latency": "", "ack": False,
        "exp": time.monotonic() + CONFIRM_TTL,
        "chat_id": chat_id, "step_msg": None,
    }


def _cu_touch(draft: dict) -> None:
    """Каждый принятый ответ продлевает черновик."""
    draft["exp"] = time.monotonic() + CONFIRM_TTL


def _cu_cancel_kb(user_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([[InlineKeyboardButton(
        _t(user_id, "btn_cancel"), callback_data="cu:cancel")]])


def _cu_retry_kb(user_id: int, proto: str) -> InlineKeyboardMarkup:
    # «Другой адрес» — это шаг 2 с тем же протоколом, то есть cu:proto:<p>:
    # он создаёт свежий черновик, и истёкший старый ему не помеха.
    return InlineKeyboardMarkup([
        [InlineKeyboardButton(_t(user_id, "cu_retry_btn"),
                              callback_data="cu:proto:" + proto)],
        [InlineKeyboardButton(_t(user_id, "btn_cancel"), callback_data="cu:cancel")],
    ])


def _cu_port_kb(user_id: int, proto: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [InlineKeyboardButton(_tf(user_id, "cu_port_keep_btn", CU_DEFAULT_PORT[proto]),
                              callback_data="cu:port:def")],
        [InlineKeyboardButton(_t(user_id, "cu_port_other_btn"), callback_data="cu:port:ask")],
        [InlineKeyboardButton(_t(user_id, "btn_cancel"), callback_data="cu:cancel")],
    ])


def _cu_port_text(user_id: int, proto: str) -> str:
    return _tf(user_id, "cu_port_ask", _t(user_id, "cu_proto_" + proto),
               CU_DEFAULT_PORT[proto])


def _cu_confirm_text(user_id: int, draft: dict) -> str:
    addr = _cu_addr_display(draft["ip"], draft["port"])
    if draft["host"] != draft["ip"]:
        addr = f"{draft['host']} → {addr}"
    probe = ("✅ " if draft["probe_ok"] else "✗ ") + (draft["latency"] or "?")
    return _tf(user_id, "cu_confirm", _t(user_id, "cu_proto_" + draft["proto"]),
               _esc(addr), _esc(draft["name"]), _esc(probe))


def _cu_confirm_kb(user_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [InlineKeyboardButton(_t(user_id, "cu_save_enable_btn"), callback_data="cu:save:yes")],
        [InlineKeyboardButton(_t(user_id, "cu_save_only_btn"), callback_data="cu:save:no")],
        [InlineKeyboardButton(_t(user_id, "btn_cancel"), callback_data="cu:cancel")],
    ])


async def cu_start(query, user_id: int) -> None:
    """Шаг 1 — протокол."""
    _CU_DRAFT.pop(user_id, None)
    kb = InlineKeyboardMarkup([
        [InlineKeyboardButton(_t(user_id, "cu_proto_dot_btn"), callback_data="cu:proto:dot")],
        [InlineKeyboardButton(_t(user_id, "cu_proto_doh_btn"), callback_data="cu:proto:doh")],
        [InlineKeyboardButton(_t(user_id, "cu_proto_plain_btn"), callback_data="cu:proto:plain")],
        [InlineKeyboardButton(_t(user_id, "btn_cancel"), callback_data="cu:cancel")],
    ])
    await safe_edit(query, _t(user_id, "cu_proto_title"), reply_markup=kb)


async def cu_ask_addr(query, user_id: int, proto: str) -> None:
    """Шаг 2 — адрес: черновик рождается здесь, дальше ждём текст."""
    draft = _cu_new_draft(proto, query.message.chat_id if query.message else None)
    draft["await"] = "addr"
    draft["step_msg"] = query.message
    _CU_DRAFT[user_id] = draft
    await safe_edit(query, _t(user_id, "cu_addr_ask_" + proto),
                    reply_markup=_cu_cancel_kb(user_id))


async def cu_launch_probe(query, user_id: int, draft: dict) -> None:
    """Шаг 3b — проба. _INFLIGHT-страж как у launch_action, с теми же
    граблями: между add() и spawn_task() стоит сетевой вызов, и отметку
    до запуска задачи снимает любой сбой здесь, а после — только
    cu_run_probe в finally."""
    if user_id in _INFLIGHT:
        await _safe_answer(query, _t(user_id, "busy"), show_alert=True)
        return
    await _safe_answer(query)
    _INFLIGHT.add(user_id)
    try:
        draft["await"] = None
        _cu_touch(draft)
        _n, _a, timeout = ACTION_SPECS["custom_probe"]
        await safe_edit(query, _tf(user_id, "cu_probing", timeout),
                        reply_markup=_cu_cancel_kb(user_id))
    except Exception:
        _INFLIGHT.discard(user_id)
        raise
    spawn_task(cu_run_probe(query, user_id, draft))


async def cu_run_probe(query, user_id: int, draft: dict) -> None:
    try:
        _name, _args, timeout = ACTION_SPECS["custom_probe"]
        args = [draft["proto"], draft["host"], draft["port"],
                "yes" if draft["ack"] else "no"]
        # Путь DoH — ТОЛЬКО окружением, никогда в args: см. botd.py.
        res = await rpc_action("custom_probe", args, user_id, timeout, env={"GODNS_CUSTOM_PATH": draft["path"]})
        if _CU_DRAFT.get(user_id) is not draft:
            # Пока шла проба, человек нажал «Отмена» или начал заново:
            # cu_cancel уже перерисовал экран, результат некому показывать.
            return
        await cu_show_probe(query, user_id, draft, res)
    except Exception as exc:
        _CU_DRAFT.pop(user_id, None)
        await _show_rpc_failure(query, user_id, exc, "custom_probe")
    finally:
        _INFLIGHT.discard(user_id)


async def cu_show_probe(query, user_id: int, draft: dict, res: dict) -> None:
    """Исход пробы → следующий шаг в том же сообщении."""
    proto = draft["proto"]
    if res.get("busy"):
        await safe_edit(query, _t(user_id, "busy"),
                        reply_markup=_cu_retry_kb(user_id, proto))
        return
    if res.get("timeout"):
        await safe_edit(query, _tf(user_id, "timeout_msg", res["timeout"]),
                        reply_markup=_cu_retry_kb(user_id, proto))
        return
    rc = res.get("rc")
    output = (res.get("output") or "").strip()
    kv = parse_kv(output)
    if rc == 4 or kv.get("needs_ack") == "yes":
        # plain к публичному адресу: цена названа ДО пробы, ни один пакет
        # ещё не ушёл — это правило lib, бот только переспрашивает.
        draft["private"] = False
        kb = InlineKeyboardMarkup([
            [InlineKeyboardButton(_t(user_id, "cu_plain_go_btn"), callback_data="cu:plain:go")],
            [InlineKeyboardButton(_t(user_id, "btn_cancel"), callback_data="cu:cancel")],
        ])
        await safe_edit(query, _t(user_id, "cu_plain_public"), reply_markup=kb)
        return
    if rc not in (0, 3):
        # Отказ до пробы: имя не разрешилось, IP вместо имени в SNI, порт…
        # Причина уже напечатана lib — показываем её, а не свой пересказ.
        text = _without_kv(output) or _t(user_id, "fail_done")
        await safe_edit(query, _clip_pre_html(text),
                        reply_markup=_cu_retry_kb(user_id, proto))
        return
    draft["ip"] = kv.get("ip") or draft["host"]
    draft["sni"] = kv.get("sni") or ""
    draft["port"] = kv.get("port") or draft["port"] or CU_DEFAULT_PORT[proto]
    draft["latency"] = (kv.get("latency") or "").strip()
    draft["probe_ok"] = rc == 0
    draft["private"] = {"yes": True, "no": False}.get(kv.get("private") or "")
    lines = []
    if rc == 0:
        lines.append(_tf(user_id, "cu_probe_ok", _esc(draft["latency"] or "?")))
    else:
        lines.append(_tf(user_id, "cu_probe_failed", _esc(draft["latency"] or "?")))
    if draft["ip"] != draft["host"]:
        lines.append(_tf(user_id, "cu_resolved", _esc(draft["host"]), _esc(draft["ip"])))
    if proto == "plain" and draft["private"]:
        lines.append(_t(user_id, "cu_plain_private"))
    # Шаг 4 — имя, в том же сообщении.
    lines += ["", _t(user_id, "cu_name_ask")]
    kb = InlineKeyboardMarkup([
        [InlineKeyboardButton(_tf(user_id, "cu_name_keep_btn", _cu_default_name(draft)),
                              callback_data="cu:name:host")],
        [InlineKeyboardButton(_t(user_id, "btn_cancel"), callback_data="cu:cancel")],
    ])
    draft["await"] = "name"
    _cu_touch(draft)
    await safe_edit(query, "\n".join(lines), reply_markup=kb)


async def cu_launch_add(query, user_id: int, draft: dict, enable: bool) -> None:
    """Шаг 5 → запись. Тот же _INFLIGHT-страж, что у пробы."""
    if user_id in _INFLIGHT:
        await _safe_answer(query, _t(user_id, "busy"), show_alert=True)
        return
    await _safe_answer(query)
    _INFLIGHT.add(user_id)
    try:
        _n, _a, timeout = ACTION_SPECS["custom_add"]
        await safe_edit(query, _tf(user_id, "working_long", timeout))
    except Exception:
        _INFLIGHT.discard(user_id)
        raise
    # Черновик отработал: дальше — отчёт действия. Повторное нажатие на
    # старом экране не должно записать апстрим дважды.
    _CU_DRAFT.pop(user_id, None)
    spawn_task(cu_run_add(query, user_id, draft, enable))


async def cu_run_add(query, user_id: int, draft: dict, enable: bool) -> None:
    try:
        _name, _args, timeout = ACTION_SPECS["custom_add"]
        args = [draft["proto"], draft["host"], draft["port"], draft["name"],
                "yes" if enable else "no", "yes" if draft["ack"] else "no"]
        res = await rpc_action("custom_add", args, user_id, timeout, env={"GODNS_CUSTOM_PATH": draft["path"]})
        # Строка id<TAB>… — машинная метка для панели, оператору не нужна.
        res = dict(res, output=_without_kv(res.get("output") or "", keys=("id",)))
        await show_action_result(query, user_id, "custom_add", res)
    except Exception as exc:
        await _show_rpc_failure(query, user_id, exc, "custom_add")
    finally:
        _INFLIGHT.discard(user_id)


async def _cu_fetch_list(query, user_id: int) -> Optional[dict]:
    """custom_list → разобранный список. Отказ уже показан — вернётся None."""
    try:
        _n, _a, timeout = ACTION_SPECS["custom_list"]
        res = await rpc_action("custom_list", [], user_id, timeout)
    except Exception as exc:
        await _show_rpc_failure(query, user_id, exc, "custom_list")
        return None
    if res.get("rc") != 0 or res.get("busy") or res.get("timeout"):
        await show_action_result(query, user_id, "custom_list", res)
        return None
    return _cu_parse_list(res.get("output") or "")


async def _cu_rm_render(query, user_id: int, info: dict) -> None:
    if not info["items"]:
        await safe_edit(query, _t(user_id, "cu_rm_none"),
                        reply_markup=_nav_kb(user_id, "m:ups"))
        return
    rows = []
    for it in info["items"]:
        proto_label = _t(user_id, "cu_proto_" + it["proto"])
        label = f"{it['name']} · {proto_label} · {it['addr']}"
        if it["in_set"]:
            label += " " + _t(user_id, "cu_rm_in_set_mark")
        # callback ≤ 64 байт: «cu:rm:» + id (custom-<slug ≤ 28>-NN) ≤ 45.
        rows.append([InlineKeyboardButton(label, callback_data="cu:rm:" + it["id"])])
    rows.append([InlineKeyboardButton(_t(user_id, "btn_back"), callback_data="m:ups"),
                 InlineKeyboardButton(_t(user_id, "btn_main"), callback_data="m:main")])
    await safe_edit(query, _t(user_id, "cu_rm_title"),
                    reply_markup=InlineKeyboardMarkup(rows))


async def cu_rm_list(query, user_id: int) -> None:
    info = await _cu_fetch_list(query, user_id)
    if info is not None:
        await _cu_rm_render(query, user_id, info)


async def cu_rm_card(query, user_id: int, cid: str) -> None:
    """Карточка удаления → двухшаговое подтверждение с id в записи токена."""
    if not _CU_ID_RE.fullmatch(cid):
        return
    info = await _cu_fetch_list(query, user_id)
    if info is None:
        return
    item = next((it for it in info["items"] if it["id"] == cid), None)
    if item is None:
        # Записи уже нет (сняли из SSH или панели) — список, каков он сейчас.
        await _cu_rm_render(query, user_id, info)
        return
    state = _t(user_id, "cu_rm_in_set") if item["in_set"] else _t(user_id, "cu_rm_not_in_set")
    text = _tf(user_id, "cu_rm_confirm", _esc(item["name"]),
               _t(user_id, "cu_proto_" + item["proto"]), _esc(item["addr"]), state)
    if item["in_set"] and info["set_count"] <= 1:
        # Единственный в наборе не снимаем — правило lib; бот лишь не
        # рисует кнопку, о которую человек ударился бы.
        await safe_edit(query, text + "\n\n" + _t(user_id, "cu_rm_last"),
                        reply_markup=_nav_kb(user_id, "m:ups"))
        return
    await ask_confirm(query, user_id, "custom_remove", args=[cid], warn=text)


async def cu_cancel(query, user_id: int) -> None:
    _CU_DRAFT.pop(user_id, None)
    await render_ups_menu(query, user_id, note=_t(user_id, "cu_cancelled"))


async def cu_on_callback(query, user_id: int, data: str) -> None:
    """Диспетчер кнопок cu:*. Кнопки без черновика (add/proto/rm/cancel)
    работают всегда; остальные — только при живом черновике на нужном
    шаге, иначе «ввод устарел» с дорогой назад."""
    if data == "cu:add":
        await cu_start(query, user_id)
        return
    if data == "cu:cancel":
        await cu_cancel(query, user_id)
        return
    if data.startswith("cu:proto:"):
        proto = data[len("cu:proto:"):]
        if proto in CU_DEFAULT_PORT:
            await cu_ask_addr(query, user_id, proto)
        return
    if data == "cu:rm":
        await cu_rm_list(query, user_id)
        return
    if data.startswith("cu:rm:"):
        await cu_rm_card(query, user_id, data[len("cu:rm:"):])
        return
    draft = _CU_DRAFT.get(user_id)
    if draft is None:
        await safe_edit(query, _t(user_id, "cu_expired"),
                        reply_markup=_nav_kb(user_id, "m:ups"))
        return
    _cu_touch(draft)
    if data == "cu:port:def" and draft["host"] and not draft["port"]:
        draft["port"] = CU_DEFAULT_PORT[draft["proto"]]
        await cu_launch_probe(query, user_id, draft)
        return
    if data == "cu:port:ask" and draft["host"] and not draft["port"]:
        draft["await"] = "port"
        await safe_edit(query, _t(user_id, "cu_port_type"),
                        reply_markup=_cu_cancel_kb(user_id))
        return
    if data == "cu:plain:go" and draft["host"] and draft["probe_ok"] is None:
        draft["ack"] = True
        await cu_launch_probe(query, user_id, draft)
        return
    if data == "cu:name:host" and draft["probe_ok"] is not None:
        draft["name"] = _cu_default_name(draft)
        draft["await"] = None
        await safe_edit(query, _cu_confirm_text(user_id, draft),
                        reply_markup=_cu_confirm_kb(user_id))
        return
    if data in ("cu:save:yes", "cu:save:no") and draft["probe_ok"] is not None and draft["name"]:
        await cu_launch_add(query, user_id, draft, data.endswith(":yes"))
        return
    # Кнопка другого шага (старое сообщение при живом черновике) — молча:
    # живой экран у человека уже есть, и переписывать его «устарело» врало бы.


async def _cu_probe_from_text(message, user_id: int, draft: dict) -> None:
    """Проба, запущенная присланным текстом: своё сообщение под экран."""
    if user_id in _INFLIGHT:
        await message.reply_text(_t(user_id, "busy"))
        return
    _n, _a, timeout = ACTION_SPECS["custom_probe"]
    msg = await message.reply_text(
        _tf(user_id, "cu_probing", timeout), parse_mode="HTML",
        reply_markup=_cu_cancel_kb(user_id))
    draft["step_msg"] = msg
    await cu_launch_probe(_MsgQuery(msg), user_id, draft)


async def _cu_drop_kb(draft: dict) -> None:
    """Снять кнопки с предыдущего экрана шага.

    ГРАБЛИ, увиденные глазами пользователя в Telegram Web: ответ текстом
    приходит НОВЫМ сообщением, а у прошлого экрана («Шаг 2: адрес») его
    «✖ Отмена» остаётся живой навсегда. Через две попытки в ленте висят
    две одинаковые «Отмена», и нажатие любой из них ведёт в никуда.
    """
    msg = draft.get("step_msg")
    if msg is None:
        return
    try:
        await msg.edit_reply_markup(reply_markup=None)
    except Exception:                            # noqa: BLE001 — сообщение уже изменено/удалено
        pass


async def cu_on_text(update: Update, user_id: int, draft: dict) -> None:
    """Текст на шаге адреса / порта / имени."""
    message = update.message
    text = (message.text or "").strip()
    stage = draft.get("await")
    if stage == "addr":
        parsed = _cu_parse_address(draft["proto"], text)
        if parsed is None:
            await message.reply_text(_t(user_id, "cu_addr_bad"),
                                     reply_markup=_cu_cancel_kb(user_id))
            return
        draft["host"], draft["port"], draft["path"] = parsed
        draft["await"] = None
        _cu_touch(draft)
        await _cu_drop_kb(draft)
        if draft["port"]:
            # Порт пришёл в адресе — сразу проба.
            await _cu_probe_from_text(message, user_id, draft)
            return
        msg = await message.reply_text(
            _cu_port_text(user_id, draft["proto"]), parse_mode="HTML",
            reply_markup=_cu_port_kb(user_id, draft["proto"]))
        draft["step_msg"] = msg
        return
    if stage == "port":
        if not _cu_port_ok(text):
            await message.reply_text(_t(user_id, "cu_port_bad"),
                                     reply_markup=_cu_cancel_kb(user_id))
            return
        draft["port"] = text
        draft["await"] = None
        _cu_touch(draft)
        await _cu_drop_kb(draft)
        await _cu_probe_from_text(message, user_id, draft)
        return
    if stage == "name":
        if not _cu_valid_name(text):
            await message.reply_text(_t(user_id, "cu_name_bad"),
                                     reply_markup=_cu_cancel_kb(user_id))
            return
        draft["name"] = text
        draft["await"] = None
        _cu_touch(draft)
        await _cu_drop_kb(draft)
        msg = await message.reply_text(
            _cu_confirm_text(user_id, draft), parse_mode="HTML",
            reply_markup=_cu_confirm_kb(user_id),
            disable_web_page_preview=True)
        draft["step_msg"] = msg


# ── Personal DNS Users (us:*) & DNS Filtering (fl:*) ────────────────────

_USER_ID_RE = re.compile(r"^u_[0-9a-f]{8}$")
_USER_NAME_RE = re.compile(r"^[^\x00-\x1f\x7f]{1,64}$")
_FILTER_DOM_RE = re.compile(r"^[^\x00-\x20\x7f/]{1,253}$")
_HOSTS_PREFIX_RE = re.compile(r"^(?:0\.0\.0\.0|127\.0\.0\.1|::1?|::0)\s+([^\s#]+)")
_FILTER_URL_RE = re.compile(r"^https://[^\x00-\x20\x7f]{4,500}$")
_FILTER_SRC_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,47}$")


def _normalize_filter_domain(raw: str) -> str:
    """Extract a bare lowercase hostname from a pasted URL, hosts line, or AdGuard rule."""
    s = (raw or "").strip()
    if not s or s.startswith(("!", "#")):
        return ""
    m = _HOSTS_PREFIX_RE.match(s)
    if m:
        s = m.group(1)
    else:
        if s.startswith("@@"):
            s = s[2:]
        if s.startswith("||"):
            s = s[2:]
        elif s.startswith("|"):
            s = s[1:]
        if "$" in s:
            s = s.split("$", 1)[0]
        if "^" in s:
            s = s.split("^", 1)[0]
    if "://" in s:
        s = s.split("://", 1)[1]
    s = re.split(r"[/?#]", s, maxsplit=1)[0]
    if "@" in s:
        s = s.rsplit("@", 1)[1]
    if s.startswith("[") and "]" in s:
        s = s[1:s.index("]")]
    elif ":" in s:
        s = s.split(":", 1)[0]
    return s.strip().rstrip(".").lower()


def _parse_users_list(text: str) -> List[dict]:
    items: List[dict] = []
    for line in (text or "").splitlines():
        parts = line.rstrip("\r").split("\t")
        if len(parts) >= 8 and parts[0] == "user" and _USER_ID_RE.fullmatch(parts[1]):
            items.append({
                "id": parts[1],
                "name": parts[2] or parts[1],
                "enabled": parts[3] == "yes",
                "filter_mode": parts[4] or "global",
                "q24": parts[5] or "0",
                "b24": parts[6] or "0",
                "doh_url": parts[7],
                "dot_host": parts[8] if len(parts) > 8 else "",
                "sni_enabled": (parts[9] == "yes") if len(parts) > 9 else True,
                "sni_24h_down": int(parts[10]) if (len(parts) > 10 and parts[10].isdigit()) else 0,
                "sni_24h_up": int(parts[11]) if (len(parts) > 11 and parts[11].isdigit()) else 0,
            })
    return items


async def _fetch_users(query, user_id: int) -> Optional[List[dict]]:
    try:
        _n, _a, timeout = ACTION_SPECS["users_list"]
        res = await rpc_action("users_list", [], user_id, timeout)
    except Exception as exc:
        await _show_rpc_failure(query, user_id, exc, "users_list")
        return None
    if res.get("rc") != 0 or res.get("busy") or res.get("timeout"):
        await show_action_result(query, user_id, "users_list", res)
        return None
    return _parse_users_list(res.get("output") or "")


async def render_users_menu(query, user_id: int) -> None:
    _BOT_PROMPT.pop(user_id, None)
    kv = {}
    try:
        kv = await fetch_panel(user_id)
    except (RpcTransportError, RpcError):
        pass
    u_tot = kv.get("users_total") or "0"
    u_act = kv.get("users_active") or "0"
    title_key, items, hint_key = MENUS["m:users"]
    text = (
        _t(user_id, title_key)
        + "\n\n"
        + _tf(user_id, "users_summary_line", _esc(u_act), _esc(u_tot))
        + "\n\n<i>" + _t(user_id, hint_key) + "</i>"
    )
    await safe_edit(query, text, reply_markup=_menu_kb(user_id, items))


async def render_filters_menu(query, user_id: int) -> None:
    _BOT_PROMPT.pop(user_id, None)
    kv = {}
    try:
        kv = await fetch_panel(user_id)
    except (RpcTransportError, RpcError):
        pass
    fl_on = (kv.get("filters_enabled") or "no") == "yes"
    fl_cnt = kv.get("filters_rules") or "0"
    fl_cnt_fmt = (f"{int(fl_cnt):,}".replace(",", " ") if fl_cnt.isdigit() else fl_cnt)
    fl_act = kv.get("filters_action") or "nxdomain"
    fl_sched = kv.get("filters_schedule") or "off"
    state_str = (
        _tf(user_id, "st_filters_on", fl_cnt_fmt)
        if fl_on else _t(user_id, "st_filters_off")
    )
    items = [
        ("filters_status_btn", "r:filters_status"),
        ("filters_off_btn", "r:filters_off") if fl_on else ("filters_on_btn", "r:filters_on"),
        ("filters_src_btn", "fl:src"),
        ("filters_sync_btn", "r:filters_sync"),
        ("filters_act_btn", "m:fl_act"),
        ("filters_sched_btn", "m:fl_sched"),
        ("filters_custom_btn", "fl:custom"),
        ("filters_test_btn", "fl:test"),
        ("filters_addurl_btn", "fl:addurl"),
        ("filters_rm_btn", "fl:rm"),
    ]
    text = (
        _t(user_id, "filters_title")
        + "\n\n"
        + _t(user_id, "st_filters") + ": <b>" + _esc(state_str) + "</b>"
        + f"\n<code>{_esc(fl_act)}</code> · <code>{_esc(fl_sched)}</code>"
        + "\n\n<i>" + _t(user_id, "filters_hint") + "</i>"
    )
    await safe_edit(query, text, reply_markup=_menu_kb(user_id, items, cols=2))


async def render_fl_act_menu(query, user_id: int) -> None:
    kv = {}
    try:
        kv = await fetch_panel(user_id)
    except (RpcTransportError, RpcError):
        pass
    cur = kv.get("filters_action") or "nxdomain"
    title_key, items, _hint = MENUS["m:fl_act"]
    await safe_edit(
        query, _tf(user_id, title_key, _esc(cur)),
        reply_markup=_menu_kb(user_id, items, back_cb="m:filters", cols=2))


async def render_fl_sched_menu(query, user_id: int) -> None:
    kv = {}
    try:
        kv = await fetch_panel(user_id)
    except (RpcTransportError, RpcError):
        pass
    cur = kv.get("filters_schedule") or "off"
    title_key, items, _hint = MENUS["m:fl_sched"]
    await safe_edit(
        query, _tf(user_id, title_key, _esc(cur)),
        reply_markup=_menu_kb(user_id, items, back_cb="m:filters", cols=2))


async def _render_user_card(query, user_id: int, uid: str) -> None:
    try:
        _n, _a, timeout = ACTION_SPECS["users_card"]
        res = await rpc_action("users_card", [uid], user_id, timeout)
    except Exception as exc:
        await _show_rpc_failure(query, user_id, exc, "users_card")
        return
    if res.get("rc") != 0 or res.get("busy") or res.get("timeout"):
        await show_action_result(query, user_id, "users_card", res)
        return
    kv = parse_kv(res.get("output") or "")
    name = kv.get("name") or uid
    enabled = kv.get("enabled", "yes") == "yes"
    sni_enabled = kv.get("sni_enabled", "yes") == "yes"
    sni_dn = _fmt_bytes(kv.get("sni_24h_down") or 0)
    sni_up = _fmt_bytes(kv.get("sni_24h_up") or 0)
    fmode = kv.get("filter_mode") or "global"
    q1h, q24, qtot, b24 = kv.get("q1h", "0"), kv.get("q24", "0"), kv.get("qtot", "0"), kv.get("b24", "0")
    doh, dot = kv.get("doh_url", ""), kv.get("dot_host", "")
    st_txt = _t(user_id, "users_card_on") if enabled else _t(user_id, "users_card_paused")
    sni_txt = (
        _tf(user_id, "users_card_sni_on", sni_dn, sni_up)
        if sni_enabled else _t(user_id, "users_card_sni_off")
    )
    lines = [
        _tf(user_id, "users_card_title", _esc(name)), "",
        f"{_t(user_id, 'users_card_state')}: <b>{st_txt}</b>",
        f"{_t(user_id, 'users_card_sni')}: <b>{_esc(sni_txt)}</b>",
        f"{_t(user_id, 'users_card_filter')}: <code>{_esc(fmode)}</code>",
        f"{_t(user_id, 'users_card_stats')}: <b>{_esc(q1h)} / {_esc(q24)} / {_esc(qtot)}</b> "
        f"({_t(user_id, 'users_card_blk24')}: <b>{_esc(b24)}</b>)",
    ]
    if doh:
        lines.append(f"\nDoH:\n<code>{_esc(doh)}</code>")
    if dot:
        lines.append(f"\nDoT:\n<code>{_esc(dot)}</code>")
    tg_btn = InlineKeyboardButton(
        _t(user_id, "users_pause_btn") if enabled else _t(user_id, "users_resume_btn"),
        callback_data=f"us:tg:{uid}:{'no' if enabled else 'yes'}")
    sni_btn = InlineKeyboardButton(
        _t(user_id, "users_sni_btn_on") if sni_enabled else _t(user_id, "users_sni_btn_off"),
        callback_data=f"us:sni:{uid}")
    rows = [
        [InlineKeyboardButton(_t(user_id, "users_qr_btn"), callback_data=f"us:qr:{uid}"),
         InlineKeyboardButton(_t(user_id, "users_profile_btn"), callback_data=f"us:prof:{uid}")],
        [tg_btn, sni_btn],
        [InlineKeyboardButton(_t(user_id, "users_fmode_btn"), callback_data=f"us:fm:{uid}"),
         InlineKeyboardButton(_t(user_id, "users_rotate_btn"), callback_data=f"us:rot:{uid}")],
        [InlineKeyboardButton(_t(user_id, "users_rm_btn"), callback_data=f"us:rm:{uid}")],
        [InlineKeyboardButton(_t(user_id, "btn_back"), callback_data="us:card"),
         InlineKeyboardButton(_t(user_id, "btn_main"), callback_data="m:main")],
    ]
    await safe_edit(query, "\n".join(lines), reply_markup=InlineKeyboardMarkup(rows))


async def us_on_callback(query, user_id: int, data: str) -> None:
    if data == "us:cancel":
        _BOT_PROMPT.pop(user_id, None)
        await render_users_menu(query, user_id)
        return
    if data == "us:list":
        users = await _fetch_users(query, user_id)
        if users is None:
            return
        if not users:
            await safe_edit(
                query, _t(user_id, "users_empty"),
                reply_markup=_nav_kb(user_id, "m:users"))
            return
        lines = [_t(user_id, "users_list_hdr"), ""]
        for idx, u in enumerate(users, 1):
            mark = "🟢" if u["enabled"] else "⏸"
            lines.append(
                f"{idx}. {mark} <b>{_esc(u['name'])}</b> "
                f"· 24h: <b>{_esc(u['q24'])}</b> / 🛡 {_esc(u['b24'])} "
                f"· <i>{_esc(u['filter_mode'])}</i>"
            )
            if u["doh_url"]:
                lines.append(f"   <code>{_esc(u['doh_url'])}</code>")
        # Paginate via _chunks() so >25 users never exceed Telegram's 4096-char limit.
        full_text = "\n".join(lines)
        kb = _nav_kb(user_id, "m:users")
        if len(full_text) <= 3800:
            await safe_edit(query, full_text, reply_markup=kb)
            return
        raw_lines = [f"{idx}. {'🟢' if u['enabled'] else '⏸'} {u['name']} · 24h: {u['q24']}/{u['b24']} · {u['filter_mode']}"
                     + (f"\n   {u['doh_url']}" if u['doh_url'] else "")
                     for idx, u in enumerate(users, 1)]
        hdr = _t(user_id, "users_list_hdr") + "\n"
        parts = _chunks("\n".join(raw_lines), limit=max(1200, 3500 - len(hdr)))
        if len(parts) > 4:
            omitted = sum(p.count("\n") + 1 for p in parts[3:-1])
            await safe_edit(query, _fit_tg_html(f"{hdr}<pre>{_esc(parts[0])}</pre>"))
            chat_id = query.message.chat_id
            bot = query.get_bot()
            for part in parts[1:3]:
                await bot.send_message(
                    chat_id, f"<pre>{_esc(part)}</pre>", parse_mode="HTML")
            await bot.send_message(
                chat_id,
                _fit_tg_html(f"<i>… +{omitted} …</i>\n<pre>{_esc(parts[-1])}</pre>"),
                parse_mode="HTML", reply_markup=kb)
            return
        await safe_edit(query, _fit_tg_html(f"{hdr}<pre>{_esc(parts[0])}</pre>"),
                        reply_markup=kb if len(parts) == 1 else None)
        chat_id = query.message.chat_id
        bot = query.get_bot()
        for idx_p, part in enumerate(parts[1:], 1):
            is_last = idx_p == len(parts) - 1
            await bot.send_message(
                chat_id, f"<pre>{_esc(part)}</pre>",
                parse_mode="HTML",
                reply_markup=kb if is_last else None)
        return
    if data == "us:card":
        users = await _fetch_users(query, user_id)
        if users is None:
            return
        if not users:
            await safe_edit(
                query, _t(user_id, "users_empty"),
                reply_markup=_nav_kb(user_id, "m:users"))
            return
        rows = []
        buf = []
        for u in users[:_MAX_KB_ITEMS]:
            mark = "🟢" if u["enabled"] else "⏸"
            buf.append(InlineKeyboardButton(
                f"{mark} {u['name']}", callback_data=f"us:card:{u['id']}"))
            if len(buf) >= 2:
                rows.append(buf)
                buf = []
        if buf:
            rows.append(buf)
        rows.append([
            InlineKeyboardButton(_t(user_id, "btn_back"), callback_data="m:users"),
            InlineKeyboardButton(_t(user_id, "btn_main"), callback_data="m:main"),
        ])
        msg_txt = _t(user_id, "users_card_pick")
        if len(users) > _MAX_KB_ITEMS:
            msg_txt += f"\n\n<i>… +{len(users) - _MAX_KB_ITEMS}</i>"
        await safe_edit(
            query, msg_txt,
            reply_markup=InlineKeyboardMarkup(rows))
        return
    if data.startswith("us:card:"):
        uid = data[len("us:card:"):]
        if _USER_ID_RE.fullmatch(uid):
            await _render_user_card(query, user_id, uid)
        return
    if data.startswith("us:qr:"):
        uid = data[len("us:qr:"):]
        if _USER_ID_RE.fullmatch(uid):
            await launch_action(query, user_id, "users_qr", [uid])
        return
    if data.startswith("us:prof:"):
        uid = data[len("us:prof:"):]
        if _USER_ID_RE.fullmatch(uid):
            await launch_action(query, user_id, "users_profile", [uid])
        return
    if data.startswith("us:sni:"):
        uid = data[len("us:sni:"):]
        if _USER_ID_RE.fullmatch(uid):
            if user_id in _INFLIGHT:
                await safe_edit(query, _t(user_id, "busy"), reply_markup=_nav_kb(user_id, f"us:card:{uid}"))
                return
            _INFLIGHT.add(user_id)
            await safe_edit(query, _t(user_id, "working"))

            async def _do_u_sni(u_val: str = uid) -> None:
                try:
                    _n, _a, timeout = ACTION_SPECS["users_sni_toggle"]
                    res = await rpc_action("users_sni_toggle", [u_val], user_id, timeout)
                    if res.get("rc") == 0 and not res.get("busy") and not res.get("timeout"):
                        await _render_user_card(query, user_id, u_val)
                    else:
                        await show_action_result(query, user_id, "users_sni_toggle", res)
                except Exception as exc:
                    await _show_rpc_failure(query, user_id, exc, "users_sni_toggle")
                finally:
                    _INFLIGHT.discard(user_id)

            spawn_task(_do_u_sni())
        return
    if data.startswith("us:fm:"):
        parts = data.split(":")
        if len(parts) == 3 and _USER_ID_RE.fullmatch(parts[2]):
            uid = parts[2]
            users = await _fetch_users(query, user_id)
            if users is None:
                return
            target = next((u for u in users if u["id"] == uid), None)
            name = target["name"] if target else uid
            rows = [
                [InlineKeyboardButton(_t(user_id, "users_fm_global_btn"), callback_data=f"us:fm:{uid}:global")],
                [InlineKeyboardButton(_t(user_id, "users_fm_on_btn"), callback_data=f"us:fm:{uid}:on"),
                 InlineKeyboardButton(_t(user_id, "users_fm_off_btn"), callback_data=f"us:fm:{uid}:off")],
                [InlineKeyboardButton(_t(user_id, "btn_back"), callback_data=f"us:card:{uid}"),
                 InlineKeyboardButton(_t(user_id, "btn_main"), callback_data="m:main")],
            ]
            await safe_edit(
                query, _tf(user_id, "users_fm_pick", _esc(name)),
                reply_markup=InlineKeyboardMarkup(rows))
            return
        if len(parts) == 4 and _USER_ID_RE.fullmatch(parts[2]) and parts[3] in ("global", "on", "off"):
            await launch_action(query, user_id, "users_fmode", [parts[2], parts[3]])
            return
        return
    if data.startswith("us:rot:"):
        uid = data[len("us:rot:"):]
        if not _USER_ID_RE.fullmatch(uid):
            return
        users = await _fetch_users(query, user_id)
        if users is None:
            return
        target = next((u for u in users if u["id"] == uid), None)
        name = target["name"] if target else uid
        warn = _tf(user_id, "users_rotate_confirm", _esc(name))
        await ask_confirm(query, user_id, "users_rotate", args=[uid], warn=warn)
        return
    if data == "us:add":
        _BOT_PROMPT[user_id] = {
            "kind": "user_add",
            "exp": time.monotonic() + CONFIRM_TTL,
            "step_msg": query.message,
        }
        kb = InlineKeyboardMarkup([[InlineKeyboardButton(
            _t(user_id, "btn_cancel"), callback_data="us:cancel")]])
        await safe_edit(query, _t(user_id, "users_add_prompt"), reply_markup=kb)
        return
    if data == "us:tg":
        users = await _fetch_users(query, user_id)
        if users is None:
            return
        if not users:
            await safe_edit(
                query, _t(user_id, "users_empty"),
                reply_markup=_nav_kb(user_id, "m:users"))
            return
        rows = []
        for u in users[:_MAX_KB_ITEMS]:
            if u["enabled"]:
                lbl = f"⏸ {u['name']}"
                cb = f"us:tg:{u['id']}:no"
            else:
                lbl = f"▶️ {u['name']}"
                cb = f"us:tg:{u['id']}:yes"
            rows.append([InlineKeyboardButton(lbl, callback_data=cb)])
        rows.append([
            InlineKeyboardButton(_t(user_id, "btn_back"), callback_data="m:users"),
            InlineKeyboardButton(_t(user_id, "btn_main"), callback_data="m:main"),
        ])
        msg_txt = _t(user_id, "users_toggle_pick")
        if len(users) > _MAX_KB_ITEMS:
            msg_txt += f"\n\n<i>… +{len(users) - _MAX_KB_ITEMS}</i>"
        await safe_edit(
            query, msg_txt,
            reply_markup=InlineKeyboardMarkup(rows))
        return
    if data.startswith("us:tg:"):
        parts = data.split(":")
        if len(parts) == 4 and _USER_ID_RE.fullmatch(parts[2]) and parts[3] in ("yes", "no"):
            await launch_action(query, user_id, "users_toggle", [parts[2], parts[3]])
        return
    if data == "us:rm":
        users = await _fetch_users(query, user_id)
        if users is None:
            return
        if not users:
            await safe_edit(
                query, _t(user_id, "users_empty"),
                reply_markup=_nav_kb(user_id, "m:users"))
            return
        rows = [
            [InlineKeyboardButton(f"🗑 {u['name']}", callback_data=f"us:rm:{u['id']}")]
            for u in users[:_MAX_KB_ITEMS]
        ]
        rows.append([
            InlineKeyboardButton(_t(user_id, "btn_back"), callback_data="m:users"),
            InlineKeyboardButton(_t(user_id, "btn_main"), callback_data="m:main"),
        ])
        msg_txt = _t(user_id, "users_rm_pick")
        if len(users) > _MAX_KB_ITEMS:
            msg_txt += f"\n\n<i>… +{len(users) - _MAX_KB_ITEMS}</i>"
        await safe_edit(
            query, msg_txt,
            reply_markup=InlineKeyboardMarkup(rows))
        return
    if data.startswith("us:rm:"):
        uid = data[len("us:rm:"):]
        if not _USER_ID_RE.fullmatch(uid):
            return
        users = await _fetch_users(query, user_id)
        if users is None:
            return
        target = next((u for u in users if u["id"] == uid), None)
        if target is None:
            await render_users_menu(query, user_id)
            return
        warn = _tf(user_id, "users_rm_confirm", _esc(target["name"]))
        await ask_confirm(query, user_id, "users_remove", args=[uid], warn=warn)
        return


def _parse_filter_sources(text: str) -> List[dict]:
    items: List[dict] = []
    for line in (text or "").splitlines():
        parts = line.rstrip("\r").split("\t")
        if len(parts) >= 5 and parts[0] == "source" and _FILTER_SRC_ID_RE.fullmatch(parts[1]):
            items.append({
                "id": parts[1],
                "name": parts[2] or parts[1],
                "enabled": parts[3] == "yes",
                "preset": parts[4] == "yes",
                "rules_count": parts[5] if len(parts) > 5 else "0",
                "status": parts[6] if len(parts) > 6 else "never",
            })
    return items


async def _fetch_filter_sources(query, user_id: int) -> Optional[List[dict]]:
    try:
        _n, _a, timeout = ACTION_SPECS["filters_list"]
        res = await rpc_action("filters_list", [], user_id, timeout)
    except Exception as exc:
        await _show_rpc_failure(query, user_id, exc, "filters_list")
        return None
    if res.get("rc") != 0 or res.get("busy") or res.get("timeout"):
        await show_action_result(query, user_id, "filters_list", res)
        return None
    return _parse_filter_sources(res.get("output") or "")


async def fl_on_callback(query, user_id: int, data: str) -> None:
    if data == "fl:cancel":
        _BOT_PROMPT.pop(user_id, None)
        await render_filters_menu(query, user_id)
        return
    if data == "fl:src":
        sources = await _fetch_filter_sources(query, user_id)
        if sources is None:
            return
        if not sources:
            await safe_edit(
                query, _t(user_id, "filters_src_empty"),
                reply_markup=_nav_kb(user_id, "m:filters"))
            return
        rows = []
        for s in sources[:_MAX_KB_ITEMS]:
            mark = "🟢" if s["enabled"] else "⚪"
            next_flag = "no" if s["enabled"] else "yes"
            cnt_txt = f" ({s['rules_count']})" if s["rules_count"] != "0" else ""
            lbl = f"{mark} {s['name']}{cnt_txt}"
            rows.append([InlineKeyboardButton(
                lbl, callback_data=f"fl:tg:{s['id']}:{next_flag}")])
        rows.append([
            InlineKeyboardButton(_t(user_id, "btn_back"), callback_data="m:filters"),
            InlineKeyboardButton(_t(user_id, "btn_main"), callback_data="m:main"),
        ])
        msg_txt = _t(user_id, "filters_src_pick")
        if len(sources) > _MAX_KB_ITEMS:
            msg_txt += f"\n\n<i>… +{len(sources) - _MAX_KB_ITEMS}</i>"
        await safe_edit(
            query, msg_txt,
            reply_markup=InlineKeyboardMarkup(rows))
        return
    if data.startswith("fl:tg:"):
        parts = data.split(":")
        if (
            len(parts) == 4
            and _FILTER_SRC_ID_RE.fullmatch(parts[2])
            and parts[3] in ("yes", "no")
        ):
            await launch_action(query, user_id, "filters_source_toggle", [parts[2], parts[3]])
        return
    if data == "fl:rm":
        sources = await _fetch_filter_sources(query, user_id)
        if sources is None:
            return
        custom_srcs = [s for s in sources if not s["preset"]]
        if not custom_srcs:
            await safe_edit(
                query, _t(user_id, "filters_rm_empty"),
                reply_markup=_nav_kb(user_id, "m:filters"))
            return
        rows = [
            [InlineKeyboardButton(f"🗑 {s['name']}", callback_data=f"fl:rm:{s['id']}")]
            for s in custom_srcs[:_MAX_KB_ITEMS]
        ]
        rows.append([
            InlineKeyboardButton(_t(user_id, "btn_back"), callback_data="m:filters"),
            InlineKeyboardButton(_t(user_id, "btn_main"), callback_data="m:main"),
        ])
        msg_txt = _t(user_id, "filters_rm_pick")
        if len(custom_srcs) > _MAX_KB_ITEMS:
            msg_txt += f"\n\n<i>… +{len(custom_srcs) - _MAX_KB_ITEMS}</i>"
        await safe_edit(
            query, msg_txt,
            reply_markup=InlineKeyboardMarkup(rows))
        return
    if data.startswith("fl:rm:"):
        sid = data[len("fl:rm:"):]
        if not _FILTER_SRC_ID_RE.fullmatch(sid):
            return
        sources = await _fetch_filter_sources(query, user_id)
        if sources is None:
            return
        target = next((s for s in sources if s["id"] == sid and not s["preset"]), None)
        if target is None:
            await render_filters_menu(query, user_id)
            return
        warn = _tf(user_id, "filters_rm_confirm", _esc(target["name"]))
        await ask_confirm(query, user_id, "filters_source_remove", args=[sid], warn=warn)
        return
    if data == "fl:test":
        _BOT_PROMPT[user_id] = {
            "kind": "filter_test",
            "exp": time.monotonic() + CONFIRM_TTL,
            "step_msg": query.message,
        }
        kb = InlineKeyboardMarkup([[InlineKeyboardButton(
            _t(user_id, "btn_cancel"), callback_data="fl:cancel")]])
        await safe_edit(query, _t(user_id, "filters_test_prompt"), reply_markup=kb)
        return
    if data == "fl:addurl":
        _BOT_PROMPT[user_id] = {
            "kind": "filter_addurl",
            "exp": time.monotonic() + CONFIRM_TTL,
            "step_msg": query.message,
        }
        kb = InlineKeyboardMarkup([[InlineKeyboardButton(
            _t(user_id, "btn_cancel"), callback_data="fl:cancel")]])
        await safe_edit(query, _t(user_id, "filters_addurl_prompt"), reply_markup=kb)
        return
    if data == "fl:custom":
        rules = []
        try:
            _n, _a, timeout = ACTION_SPECS["filters_custom_list"]
            res = await rpc_action("filters_custom_list", [], user_id, timeout)
            if res.get("rc") == 0:
                for line in (res.get("output") or "").splitlines():
                    if line.startswith("rule\t"):
                        rules.append(line.split("\t", 1)[1])
        except Exception as exc:
            await _show_rpc_failure(query, user_id, exc, "filters_custom_list")
            return
        lines = [_t(user_id, "filters_custom_title"), ""]
        if not rules:
            lines.append(_t(user_id, "filters_custom_empty"))
        else:
            shown: List[str] = []
            used_wire = len(lines[0]) + 48
            for rule in rules[:30]:
                disp = rule if len(rule) <= 180 else (rule[:179] + "…")
                esc_line = _esc(disp)
                if shown and used_wire + len(esc_line) + 1 > 3400:
                    break
                shown.append(esc_line)
                used_wire += len(esc_line) + 1
            lines.append("<pre>" + "\n".join(shown) + "</pre>")
            if len(rules) > len(shown):
                lines.append(f"<i>… +{len(rules) - len(shown)}</i>")
        rows = [
            [InlineKeyboardButton(_t(user_id, "filters_custom_blk_btn"), callback_data="fl:cblk"),
             InlineKeyboardButton(_t(user_id, "filters_custom_alw_btn"), callback_data="fl:calw")],
        ]
        if rules:
            rows.append([InlineKeyboardButton(_t(user_id, "filters_custom_rm_btn"), callback_data="fl:crm")])
        rows.append([
            InlineKeyboardButton(_t(user_id, "btn_back"), callback_data="m:filters"),
            InlineKeyboardButton(_t(user_id, "btn_main"), callback_data="m:main"),
        ])
        await safe_edit(query, "\n".join(lines), reply_markup=InlineKeyboardMarkup(rows))
        return
    if data in ("fl:cblk", "fl:calw", "fl:crm"):
        kind_map = {"fl:cblk": "filter_cblk", "fl:calw": "filter_calw", "fl:crm": "filter_crm"}
        prompt_map = {
            "fl:cblk": "filters_custom_blk_prompt",
            "fl:calw": "filters_custom_alw_prompt",
            "fl:crm": "filters_custom_rm_prompt",
        }
        _BOT_PROMPT[user_id] = {
            "kind": kind_map[data],
            "exp": time.monotonic() + CONFIRM_TTL,
            "step_msg": query.message,
        }
        kb = InlineKeyboardMarkup([[InlineKeyboardButton(
            _t(user_id, "btn_cancel"), callback_data="fl:custom")]])
        await safe_edit(query, _t(user_id, prompt_map[data]), reply_markup=kb)
        return


async def us_run_add(query, user_id: int, name: str) -> None:
    try:
        _n, _a, timeout = ACTION_SPECS["users_add"]
        res = await rpc_action("users_add", [name, "global"], user_id, timeout)
        if res.get("rc") == 0 and not res.get("busy") and not res.get("timeout"):
            kv = parse_kv(res.get("output") or "")
            doh = kv.get("doh_url") or ""
            dot = kv.get("dot_host") or ""
            lines = [_tf(user_id, "users_added_msg", _esc(name))]
            if doh:
                lines.append(f"\nDoH:\n<code>{_esc(doh)}</code>")
            if dot:
                lines.append(f"\nDoT:\n<code>{_esc(dot)}</code>")
            await safe_edit(
                query, "\n".join(lines),
                reply_markup=_nav_kb(user_id, "m:users"))
            return
        await show_action_result(query, user_id, "users_add", res)
    except Exception as exc:
        await _show_rpc_failure(query, user_id, exc, "users_add")
    finally:
        _INFLIGHT.discard(user_id)


async def fl_run_test(query, user_id: int, dom: str) -> None:
    try:
        _n, _a, timeout = ACTION_SPECS["filters_test"]
        res = await rpc_action("filters_test", [dom], user_id, timeout)
        if res.get("rc") == 0 and not res.get("busy") and not res.get("timeout"):
            raw = parse_kv(res.get("output") or "").get("result", "")
            cols = raw.split("\t")
            qdom = cols[0] if len(cols) > 0 else dom
            verdict = cols[1] if len(cols) > 1 else "pass"
            reason = cols[2] if len(cols) > 2 else "none"
            matched = cols[3] if len(cols) > 3 else ""
            srcs = cols[4] if len(cols) > 4 else ""
            rules = cols[5] if len(cols) > 5 else ""
            if verdict == "blocked":
                txt = _tf(user_id, "filters_verdict_blocked", _esc(qdom), _esc(matched or reason))
            elif verdict == "allowed":
                txt = _tf(user_id, "filters_verdict_allowed", _esc(qdom), _esc(matched or reason))
            else:
                txt = _tf(user_id, "filters_verdict_pass", _esc(qdom))
            if srcs or rules:
                txt += f"\n<code>{_esc(srcs)}</code>: <code>{_esc(rules)}</code>"
            await safe_edit(query, txt, reply_markup=_nav_kb(user_id, "m:filters"))
            return
        await show_action_result(query, user_id, "filters_test", res)
    except Exception as exc:
        await _show_rpc_failure(query, user_id, exc, "filters_test")
    finally:
        _INFLIGHT.discard(user_id)


async def fl_run_addurl(query, user_id: int, name: str, url: str) -> None:
    try:
        _n, _a, timeout = ACTION_SPECS["filters_source_add"]
        res = await rpc_action(
            "filters_source_add", [name, "yes"], user_id, timeout,
            env={"GODNS_FILTER_URL": url})
        await show_action_result(query, user_id, "filters_source_add", res)
    except Exception as exc:
        await _show_rpc_failure(query, user_id, exc, "filters_source_add")
    finally:
        _INFLIGHT.discard(user_id)


async def fl_run_custom_add(query, user_id: int, mode: str, dom: str) -> None:
    try:
        _n, _a, timeout = ACTION_SPECS["filters_custom_add"]
        res = await rpc_action("filters_custom_add", [mode, dom], user_id, timeout)
        await show_action_result(query, user_id, "filters_custom_add", res)
    except Exception as exc:
        await _show_rpc_failure(query, user_id, exc, "filters_custom_add")
    finally:
        _INFLIGHT.discard(user_id)


async def fl_run_custom_rm(query, user_id: int, dom: str) -> None:
    try:
        _n, _a, timeout = ACTION_SPECS["filters_custom_remove"]
        res = await rpc_action("filters_custom_remove", [dom], user_id, timeout)
        await show_action_result(query, user_id, "filters_custom_remove", res)
    except Exception as exc:
        await _show_rpc_failure(query, user_id, exc, "filters_custom_remove")
    finally:
        _INFLIGHT.discard(user_id)


async def prompt_on_text(update: Update, user_id: int, prompt: dict) -> None:
    message = update.message
    text = (message.text or "").strip()
    kind = prompt.get("kind")

    if kind == "user_add":
        if not _USER_NAME_RE.fullmatch(text):
            await message.reply_text(_t(user_id, "users_name_bad"))
            return
        _BOT_PROMPT.pop(user_id, None)
        await _cu_drop_kb(prompt)
        if user_id in _INFLIGHT:
            await message.reply_text(_t(user_id, "busy"))
            return
        _INFLIGHT.add(user_id)
        try:
            msg = await message.reply_text(_t(user_id, "working"))
        except Exception:
            _INFLIGHT.discard(user_id)
            raise
        spawn_task(us_run_add(_MsgQuery(msg), user_id, text))
        return

    if kind == "filter_test":
        dom = _normalize_filter_domain(text)
        if not _FILTER_DOM_RE.fullmatch(dom) or ".." in dom:
            await message.reply_text(_t(user_id, "filters_domain_bad_msg"))
            return
        _BOT_PROMPT.pop(user_id, None)
        await _cu_drop_kb(prompt)
        if user_id in _INFLIGHT:
            await message.reply_text(_t(user_id, "busy"))
            return
        _INFLIGHT.add(user_id)
        try:
            msg = await message.reply_text(_t(user_id, "working"))
        except Exception:
            _INFLIGHT.discard(user_id)
            raise
        spawn_task(fl_run_test(_MsgQuery(msg), user_id, dom))
        return

    if kind == "filter_addurl":
        if not _FILTER_URL_RE.fullmatch(text):
            await message.reply_text(_t(user_id, "filters_url_bad_msg"))
            return
        _BOT_PROMPT.pop(user_id, None)
        await _cu_drop_kb(prompt)
        host_part = text[len("https://"):].split("/", 1)[0][:36] or "Custom list"
        name = re.sub(r"[\x00-\x1f\x7f|;]", "", host_part)[:40] or "Custom list"
        if user_id in _INFLIGHT:
            await message.reply_text(_t(user_id, "busy"))
            return
        _INFLIGHT.add(user_id)
        try:
            _n, _a, timeout = ACTION_SPECS["filters_source_add"]
            msg = await message.reply_text(_tf(user_id, "working_long", timeout))
        except Exception:
            _INFLIGHT.discard(user_id)
            raise
        spawn_task(fl_run_addurl(_MsgQuery(msg), user_id, name, text))
        return

    if kind in ("filter_cblk", "filter_calw", "filter_crm"):
        dom = _normalize_filter_domain(text)
        if not _FILTER_DOM_RE.fullmatch(dom) or ".." in dom:
            await message.reply_text(_t(user_id, "filters_domain_bad_msg"))
            return
        _BOT_PROMPT.pop(user_id, None)
        await _cu_drop_kb(prompt)
        if user_id in _INFLIGHT:
            await message.reply_text(_t(user_id, "busy"))
            return
        _INFLIGHT.add(user_id)
        try:
            msg = await message.reply_text(_t(user_id, "working"))
        except Exception:
            _INFLIGHT.discard(user_id)
            raise
        if kind == "filter_crm":
            spawn_task(fl_run_custom_rm(_MsgQuery(msg), user_id, dom))
        else:
            mode = "allow" if kind == "filter_calw" else "block"
            spawn_task(fl_run_custom_add(_MsgQuery(msg), user_id, mode, dom))
        return

    if kind == "warp_key":
        # Delete the user's message immediately so the raw WARP+ key never lingers in chat history.
        try:
            await message.delete()
        except Exception:
            pass
        if not _WARP_KEY_RE.fullmatch(text):
            await message.reply_text(_t(user_id, "sni_warp_key_bad"))
            return
        _BOT_PROMPT.pop(user_id, None)
        await _cu_drop_kb(prompt)
        if user_id in _INFLIGHT:
            await message.reply_text(_t(user_id, "busy"))
            return
        _INFLIGHT.add(user_id)
        try:
            msg = await message.reply_text(_t(user_id, "working"))
        except Exception:
            _INFLIGHT.discard(user_id)
            raise
        spawn_task(sni_run_warp_key(_MsgQuery(msg), user_id, text))
        return


# ── SNI Proxy & Cloudflare WARP screens ─────────────────────────────────
_SNI_PRESET_LABELS: Tuple[Tuple[str, str], ...] = (
    ("gemini", "Gemini"),
    ("openai", "ChatGPT"),
    ("claude", "Claude"),
    ("dev_ai", "Dev/AI"),
    ("dev_vendors", "Dev/Cloud"),
    ("media_work", "Media/Work"),
    ("games", "Games"),
    ("streaming", "Streaming"),
)
_SNI_PRESET_IDS = frozenset(pid for pid, _lbl in _SNI_PRESET_LABELS)
_SNI_PRESET_LABEL_MAP = dict(_SNI_PRESET_LABELS)
_WARP_KEY_RE = re.compile(
    r"^(?:[A-Za-z0-9]{4}-[A-Za-z0-9]{4}-[A-Za-z0-9]{4}-[A-Za-z0-9]{4}"
    r"|[A-Za-z0-9]{8}-[A-Za-z0-9]{8}-[A-Za-z0-9]{8})$"
)


def _parse_json_tail(text: str) -> dict:
    for line in reversed((text or "").splitlines()):
        s = line.strip()
        if s.startswith("{") and s.endswith("}"):
            try:
                loaded = json.loads(s)
                if isinstance(loaded, dict):
                    return loaded
            except ValueError:
                continue
    return {}


def _format_sni_menu(user_id: int, doc: dict) -> Tuple[str, InlineKeyboardMarkup]:
    enabled = bool(doc.get("enabled"))
    eligible = bool(doc.get("eligible", True))
    inelig = str(doc.get("ineligible_reason") or "")
    svc_active = bool(doc.get("service_active"))
    spoof_v4 = str(doc.get("spoof_ipv4") or "")
    raw_presets = doc.get("presets_list")
    if isinstance(raw_presets, list):
        active_presets = {str(p) for p in raw_presets}
    else:
        active_presets = {p.strip() for p in str(doc.get("presets") or "").split(",") if p.strip()}
    exit_mode = str(doc.get("exit_mode") or "direct").strip().lower()
    act_conns = int(doc.get("active_conns") or 0)
    dev_cnt = int(doc.get("devices_count") or 0)
    d24 = _fmt_bytes(doc.get("bytes_24h_down") or 0)
    u24 = _fmt_bytes(doc.get("bytes_24h_up") or 0)
    d7 = _fmt_bytes(doc.get("bytes_7d_down") or 0)
    u7 = _fmt_bytes(doc.get("bytes_7d_up") or 0)
    w_inst = bool(doc.get("warp_installed"))
    w_conn = bool(doc.get("warp_connected"))
    w_tier = str(doc.get("warp_tier") or "off").strip().lower()
    w_port = int(doc.get("warp_port") or 40000)
    w_ip = str(doc.get("warp_egress_ip") or "")
    w_rtt = doc.get("warp_rtt_ms")

    if enabled and svc_active:
        st_str = _t(user_id, "sni_state_running")
    elif enabled:
        st_str = _t(user_id, "sni_state_stopped")
    else:
        st_str = _t(user_id, "sni_state_off")

    lines = [
        _t(user_id, "sni_title"),
        "",
        f"{_t(user_id, 'sni_state_lbl')}: <b>{st_str}</b>",
    ]
    if not eligible:
        lines.append(_t(user_id, "sni_inelig_ip" if inelig == "no_public_ipv4" else "sni_inelig_443"))
    if spoof_v4:
        lines.append(f"{_t(user_id, 'sni_spoof_lbl')}: <code>{_esc(spoof_v4)}</code>")

    lines.append("")
    lines.append(f"{_t(user_id, 'sni_traf_24h_lbl')}: <b>↓{_esc(d24)} / ↑{_esc(u24)}</b>")
    lines.append(f"{_t(user_id, 'sni_traf_7d_lbl')}: <b>↓{_esc(d7)} / ↑{_esc(u7)}</b>")
    lines.append(f"{_t(user_id, 'sni_conns_lbl')}: <b>{act_conns}</b> / <b>{dev_cnt}</b>")

    lines.append("")
    chosen_labels = [lbl for pid, lbl in _SNI_PRESET_LABELS if pid in active_presets]
    pr_str = ", ".join(chosen_labels) if chosen_labels else _t(user_id, "sni_presets_none")
    lines.append(f"{_t(user_id, 'sni_presets_lbl')}: <b>{_esc(pr_str)}</b>")

    ex_key = {"warp": "sni_exit_warp", "socks5": "sni_exit_socks5"}.get(exit_mode, "sni_exit_direct")
    lines.append(f"{_t(user_id, 'sni_exit_lbl')}: <b>{_t(user_id, ex_key)}</b>")

    if w_tier == "plus" and w_conn:
        w_badge = _t(user_id, "sni_warp_plus")
    elif (w_tier in ("free", "on") or w_conn) and w_inst:
        w_badge = _t(user_id, "sni_warp_free")
    elif w_inst:
        w_badge = _t(user_id, "sni_warp_off")
    else:
        w_badge = _t(user_id, "sni_warp_uninst")
    w_extra = f" · :{w_port}"
    if w_ip:
        w_extra += f" · <code>{_esc(w_ip)}</code>"
    if isinstance(w_rtt, (int, float)) and w_rtt >= 0:
        w_extra += f" ({int(w_rtt)} ms)"
    lines.append(f"{_t(user_id, 'sni_warp_lbl')}: <b>{w_badge}</b>{w_extra}")

    tg_btn = InlineKeyboardButton(
        _t(user_id, "sni_btn_off") if enabled else _t(user_id, "sni_btn_on"),
        callback_data="sni:tg:off" if enabled else "sni:tg:on",
    )
    rows: List[List[InlineKeyboardButton]] = [
        [tg_btn, InlineKeyboardButton(_t(user_id, "btn_refresh"), callback_data="m:sni")],
    ]
    p_buf: List[InlineKeyboardButton] = []
    for pid, lbl in _SNI_PRESET_LABELS:
        mark = "✓" if pid in active_presets else "○"
        p_buf.append(InlineKeyboardButton(f"{mark} {lbl}", callback_data=f"sni:pr:{pid}"))
        if len(p_buf) >= 2:
            rows.append(p_buf)
            p_buf = []
    if p_buf:
        rows.append(p_buf)

    ex_btn = InlineKeyboardButton(
        _t(user_id, "sni_btn_exit_direct") if exit_mode == "warp" else _t(user_id, "sni_btn_exit_warp"),
        callback_data="sni:ex:direct" if exit_mode == "warp" else "sni:ex:warp",
    )
    rows.append([
        ex_btn,
        InlineKeyboardButton(_t(user_id, "sni_btn_domains"), callback_data="sni:doms"),
    ])
    rows.append([
        InlineKeyboardButton(_t(user_id, "sni_btn_warp_setup"), callback_data="sni:warp_setup"),
        InlineKeyboardButton(_t(user_id, "sni_btn_warp_key"), callback_data="sni:warp_key"),
    ])
    rows.append([InlineKeyboardButton(_t(user_id, "btn_main"), callback_data="m:main")])
    return "\n".join(lines), InlineKeyboardMarkup(rows)


async def render_sni_menu(query, user_id: int) -> None:
    _BOT_PROMPT.pop(user_id, None)
    try:
        _n, _a, timeout = ACTION_SPECS["sni_status"]
        res = await rpc_action("sni_status", [], user_id, timeout)
    except Exception as exc:
        await _show_rpc_failure(query, user_id, exc, "sni_status")
        return
    if res.get("rc") != 0 or res.get("busy") or res.get("timeout"):
        await show_action_result(query, user_id, "sni_status", res)
        return
    doc = _parse_json_tail(res.get("output") or "")
    text, kb = _format_sni_menu(user_id, doc)
    await safe_edit(query, text, reply_markup=kb)


async def sni_run_warp_key(query, user_id: int, key: str) -> None:
    try:
        _n, _a, timeout = ACTION_SPECS["warp_apply_key"]
        res = await rpc_action("warp_apply_key", [], user_id, timeout, env={"GODNS_WARP_PLUS_KEY": key})
        doc = _parse_json_tail(res.get("output") or "")
        rsn = str(doc.get("last_reason") or doc.get("reason") or ("ok" if res.get("rc") == 0 else "failed"))
        if res.get("rc") == 0 and doc.get("ok"):
            mask = str(doc.get("masked_key") or f"***-***-***-{key[-4:]}")
            eip = str(doc.get("egress_ip") or "—")
            msg = _tf(user_id, "sni_warp_key_ok", _esc(mask), _esc(eip))
        elif rsn == "device-limit-1056":
            msg = _t(user_id, "sni_warp_key_1056")
        elif rsn == "key-free":
            msg = _t(user_id, "sni_warp_key_free")
        elif rsn == "bad-format":
            msg = _t(user_id, "sni_warp_key_bad")
        else:
            msg = _tf(user_id, "sni_warp_key_fail", _esc(rsn))
        await safe_edit(query, msg, reply_markup=_nav_kb(user_id, "m:sni"))
    except Exception as exc:
        await _show_rpc_failure(query, user_id, exc, "warp_apply_key")
    finally:
        _INFLIGHT.discard(user_id)


def _format_sni_domains_picker(user_id: int) -> Tuple[str, InlineKeyboardMarkup]:
    rows: List[List[InlineKeyboardButton]] = []
    buf: List[InlineKeyboardButton] = []
    for pid, lbl in _SNI_PRESET_LABELS:
        buf.append(InlineKeyboardButton(f"📋 {lbl}", callback_data=f"sni:dom:{pid}"))
        if len(buf) >= 2:
            rows.append(buf)
            buf = []
    if buf:
        rows.append(buf)
    rows.append([InlineKeyboardButton(_t(user_id, "btn_back"), callback_data="m:sni")])
    return _t(user_id, "sni_doms_pick_title"), InlineKeyboardMarkup(rows)


def _format_sni_preset_domains(
    user_id: int, pid: str, raw_output: str
) -> Tuple[str, InlineKeyboardMarkup]:
    lbl = _SNI_PRESET_LABEL_MAP.get(pid, pid)
    doms = [line.strip() for line in (raw_output or "").splitlines() if line.strip()]
    header = _tf(user_id, "sni_doms_view_title", _esc(lbl), len(doms))
    if not doms:
        body = _t(user_id, "sni_doms_empty")
    else:
        shown: List[str] = []
        # Reserve wire bytes for header, <code> wrapper, and trailing "more" hint.
        max_body = max(256, 3900 - len(header) - 48)
        used = 0
        for d in doms:
            line = _esc(d if len(d) <= 255 else (d[:254] + "…"))
            if shown and used + len(line) + 1 > max_body:
                rem = len(doms) - len(shown)
                shown.append(_esc(_tf(user_id, "sni_doms_more", rem)))
                break
            shown.append(line)
            used += len(line) + 1
        body = f"<code>{chr(10).join(shown)}</code>"
    kb = InlineKeyboardMarkup([
        [
            InlineKeyboardButton(_t(user_id, "sni_btn_doms_back"), callback_data="sni:doms"),
            InlineKeyboardButton(_t(user_id, "btn_back"), callback_data="m:sni"),
        ],
    ])
    return f"{header}\n\n{body}", kb


async def sni_on_callback(query, user_id: int, data: str) -> None:
    if data == "sni:cancel":
        _BOT_PROMPT.pop(user_id, None)
        await render_sni_menu(query, user_id)
        return
    if data == "sni:doms":
        text, kb = _format_sni_domains_picker(user_id)
        await safe_edit(query, text, reply_markup=kb)
        return
    if data.startswith("sni:dom:"):
        pid = data[len("sni:dom:"):]
        if pid not in _SNI_PRESET_IDS:
            return
        try:
            _n, _a, timeout = ACTION_SPECS["sni_preset_domains"]
            res = await rpc_action("sni_preset_domains", [pid], user_id, timeout)
            if res.get("rc") == 0 and not res.get("busy") and not res.get("timeout"):
                text, kb = _format_sni_preset_domains(user_id, pid, res.get("output") or "")
                await safe_edit(query, text, reply_markup=kb)
            else:
                await show_action_result(query, user_id, "sni_preset_domains", res)
        except Exception as exc:
            await _show_rpc_failure(query, user_id, exc, "sni_preset_domains")
        return
    if data == "sni:warp_key":
        _BOT_PROMPT[user_id] = {
            "kind": "warp_key",
            "ts": time.monotonic(),
            "chat_id": query.message.chat_id if query.message else None,
            "msg_id": query.message.message_id if query.message else None,
            "bot": query.get_bot() if hasattr(query, "get_bot") else None,
        }
        kb = InlineKeyboardMarkup([
            [InlineKeyboardButton(_t(user_id, "btn_cancel"), callback_data="sni:cancel")],
        ])
        await safe_edit(query, _t(user_id, "sni_warp_key_prompt"), reply_markup=kb)
        return
    if data in ("sni:tg:on", "sni:tg:off"):
        want = data.rsplit(":", 1)[1]
        if user_id in _INFLIGHT:
            await safe_edit(query, _t(user_id, "busy"), reply_markup=_nav_kb(user_id, "m:sni"))
            return
        _INFLIGHT.add(user_id)
        await safe_edit(query, _t(user_id, "working"))

        async def _do_sni_tg(w: str = want) -> None:
            try:
                _n, _a, timeout = ACTION_SPECS["sni_toggle"]
                res = await rpc_action("sni_toggle", [w], user_id, timeout)
                if res.get("rc") == 0 and not res.get("busy") and not res.get("timeout"):
                    await render_sni_menu(query, user_id)
                else:
                    await show_action_result(query, user_id, "sni_toggle", res)
            except Exception as exc:
                await _show_rpc_failure(query, user_id, exc, "sni_toggle")
            finally:
                _INFLIGHT.discard(user_id)

        spawn_task(_do_sni_tg())
        return
    if data.startswith("sni:pr:"):
        pid = data[len("sni:pr:"):]
        if pid not in _SNI_PRESET_IDS:
            return
        if user_id in _INFLIGHT:
            await safe_edit(query, _t(user_id, "busy"), reply_markup=_nav_kb(user_id, "m:sni"))
            return
        _INFLIGHT.add(user_id)
        await safe_edit(query, _t(user_id, "working"))

        async def _do_sni_pr(p: str = pid) -> None:
            try:
                _n, _a, timeout = ACTION_SPECS["sni_preset_toggle"]
                res = await rpc_action("sni_preset_toggle", [p], user_id, timeout)
                if res.get("rc") == 0 and not res.get("busy") and not res.get("timeout"):
                    await render_sni_menu(query, user_id)
                else:
                    await show_action_result(query, user_id, "sni_preset_toggle", res)
            except Exception as exc:
                await _show_rpc_failure(query, user_id, exc, "sni_preset_toggle")
            finally:
                _INFLIGHT.discard(user_id)

        spawn_task(_do_sni_pr())
        return
    if data in ("sni:ex:direct", "sni:ex:warp"):
        mode = data.rsplit(":", 1)[1]
        if user_id in _INFLIGHT:
            await safe_edit(query, _t(user_id, "busy"), reply_markup=_nav_kb(user_id, "m:sni"))
            return
        _INFLIGHT.add(user_id)
        await safe_edit(query, _t(user_id, "working"))

        async def _do_sni_ex(m: str = mode) -> None:
            try:
                _n, _a, timeout = ACTION_SPECS["sni_exit_set"]
                res = await rpc_action("sni_exit_set", [m], user_id, timeout)
                if res.get("rc") == 0 and not res.get("busy") and not res.get("timeout"):
                    await render_sni_menu(query, user_id)
                else:
                    await show_action_result(query, user_id, "sni_exit_set", res)
            except Exception as exc:
                await _show_rpc_failure(query, user_id, exc, "sni_exit_set")
            finally:
                _INFLIGHT.discard(user_id)

        spawn_task(_do_sni_ex())
        return
    if data == "sni:warp_setup":
        if user_id in _INFLIGHT:
            await safe_edit(query, _t(user_id, "busy"), reply_markup=_nav_kb(user_id, "m:sni"))
            return
        _INFLIGHT.add(user_id)
        _n, _a, timeout = ACTION_SPECS["warp_setup"]
        await safe_edit(query, _tf(user_id, "working_long", timeout))

        async def _do_warp_setup() -> None:
            try:
                res = await rpc_action("warp_setup", [], user_id, timeout)
                doc = _parse_json_tail(res.get("output") or "")
                if res.get("rc") == 0 and doc.get("ok"):
                    tier = str(doc.get("tier") or "free")
                    port = int(doc.get("socks_port") or 40000)
                    eip = str(doc.get("egress_ip") or "—")
                    await safe_edit(
                        query,
                        _tf(user_id, "sni_warp_setup_ok", _esc(tier), port, _esc(eip)),
                        reply_markup=_nav_kb(user_id, "m:sni"),
                    )
                else:
                    rsn = str(doc.get("last_reason") or doc.get("reason") or f"rc={res.get('rc')}")
                    await safe_edit(
                        query,
                        _tf(user_id, "sni_warp_setup_fail", _esc(rsn)),
                        reply_markup=_nav_kb(user_id, "m:sni"),
                    )
            except Exception as exc:
                await _show_rpc_failure(query, user_id, exc, "warp_setup")
            finally:
                _INFLIGHT.discard(user_id)

        spawn_task(_do_warp_setup())
        return


# ── Хендлеры ────────────────────────────────────────────────────────────


async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user_id = _uid(update)
    if update.message is None or user_id is None:
        return
    if update.effective_chat and update.effective_chat.type != "private":
        return

    if not is_admin(user_id):
        code = (context.args[0].strip() if context.args else "")
        if code:
            try:
                res = await rpc("claim",
                                {"code": code, "tg_id": user_id}, 20)
            except RpcTransportError:
                await update.message.reply_text(
                    _t(user_id, "rpc_down"), parse_mode="HTML")
                return
            if res.get("ok"):
                invalidate_rpc_read_cache()
                _ADMIN_CACHE["ids"] = None
                ADMIN_IDS.clear()
                for admin in res.get("admins") or []:
                    ADMIN_IDS.add(int(admin))
                await _refresh_chat_menu_button(context.bot, user_id, force=True)
                await update.message.reply_text(
                    _t(user_id, "claim_ok"), parse_mode="HTML")
                await render_main(update.message, user_id, edit=False)
                return
            reason = res.get("reason") or "wrong_code"
            key = {
                "closed": "claim_closed",
                "expired": "claim_expired",
                "rate_limited": "claim_rate_limited",
            }.get(reason, "claim_wrong")
            await update.message.reply_text(
                _t(user_id, key), parse_mode="HTML")
            return
        await update.message.reply_text(
            _t(user_id, "claim_hint") + "\n\n"
            + _tf(user_id, "your_id", user_id),
            parse_mode="HTML")
        return

    _PENDING_TYPED.pop(user_id, None)
    _CU_DRAFT.pop(user_id, None)
    _BOT_PROMPT.pop(user_id, None)
    await render_main(update.message, user_id, edit=False)


async def cmd_help(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user_id = _uid(update)
    if update.message is None:
        return
    await update.message.reply_text(_t(user_id, "help_text"))


async def cmd_id(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user_id = _uid(update)
    if update.message is None or user_id is None:
        return
    await update.message.reply_text(
        _tf(user_id, "your_id", user_id), parse_mode="HTML")


async def cmd_lang(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user_id = _uid(update)
    if update.message is None or not is_admin(user_id):
        return
    kb = InlineKeyboardMarkup([[
        InlineKeyboardButton(LANG_NAMES[code], callback_data=f"L:{code}")
        for code in SUPPORTED_LANGS
    ]])
    await update.message.reply_text(
        _t(user_id, "lang_title"), reply_markup=kb)


async def on_callback(update: Update,
                      context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    user_id = _uid(update)
    if query is None or user_id is None:
        return
    if not is_admin(user_id):
        await _safe_answer(query, _tf(user_id, "your_id", user_id)[:180],
                           show_alert=True)
        return
    # Сообщение могло исчезнуть (чат почищен): без guard'а первое же
    # обращение к query.message роняет обработчик (playbook §4).
    if query.message is None:
        await _safe_answer(query, _t(user_id, "menu_expired"), show_alert=True)
        return
    if _too_fast(user_id):
        await _safe_answer(query, _t(user_id, "too_fast"))
        return

    data = query.data or ""
    if user_id in _INFLIGHT and _cb_needs_inflight_slot(data):
        await _safe_answer(query, _t(user_id, "busy"), show_alert=True)
        return
    # Acknowledge Telegram immediately before any slow RPC or screen render
    # so inline buttons never hang with a loading spinner.
    await _safe_answer(query)
    _sweep_confirms()
    # Любая навигация отменяет ожидание типизированного слова.
    if not data.startswith("y:"):
        _PENDING_TYPED.pop(user_id, None)
    # …и черновик «своего апстрима» — всё, что не cu:*.
    if not data.startswith("cu:"):
        _CU_DRAFT.pop(user_id, None)
    if not data.startswith(("us:", "fl:", "sni:")):
        _BOT_PROMPT.pop(user_id, None)

    if data == "m:main":
        await render_main(query, user_id, edit=True)
        return
    if data == "v:status":
        await render_status(query, user_id)
        return
    if data == "m:sni":
        await render_sni_menu(query, user_id)
        return
    if data.startswith("sni:"):
        await sni_on_callback(query, user_id, data)
        return
    if data == "m:users":
        await render_users_menu(query, user_id)
        return
    if data.startswith("us:"):
        await us_on_callback(query, user_id, data)
        return
    if data == "m:filters":
        await render_filters_menu(query, user_id)
        return
    if data.startswith("fl:"):
        await fl_on_callback(query, user_id, data)
        return
    if data == "m:ups":
        await render_ups_menu(query, user_id)
        return
    if data.startswith("cu:"):
        await cu_on_callback(query, user_id, data)
        return
    if data == "m:policy":
        await render_policy_menu(query, user_id)
        return
    if data == "m:test":
        await render_test_menu(query, user_id)
        return
    if data == "m:ports":
        await render_ports_menu(query, user_id)
        return
    if data == "m:ratelimit":
        await render_ratelimit_menu(query, user_id)
        return
    if data == "m:webui":
        await render_webui_menu(query, user_id)
        return
    if data == "m:update":
        await render_update_menu(query, user_id)
        return
    if data.startswith("up:"):
        await up_on_callback(query, user_id, data)
        return
    if data == "m:fl_act":
        await render_fl_act_menu(query, user_id)
        return
    if data == "m:fl_sched":
        await render_fl_sched_menu(query, user_id)
        return
    if data == "m:bk_sched":
        await render_bk_sched_menu(query, user_id)
        return
    if data == "m:lang":
        kb = InlineKeyboardMarkup([
            [InlineKeyboardButton(LANG_NAMES[code],
                                  callback_data=f"L:{code}")
             for code in SUPPORTED_LANGS],
            [InlineKeyboardButton(_t(user_id, "btn_main"),
                                  callback_data="m:main")],
        ])
        await safe_edit(query, _t(user_id, "lang_title"), reply_markup=kb)
        return
    if data.startswith("L:"):
        code = data[2:]
        if set_user_lang(user_id, code):
            await safe_edit(
                query, _tf(user_id, "lang_saved", get_language_name(code)),
                reply_markup=_nav_kb(user_id, "m:main"))
        return
    if data in MENUS:
        await render_menu(query, user_id, data)
        return
    if data.startswith("r:"):
        action_key = data[2:]
        # ГРАБЛИ: сюда пропускалось ЛЮБОЕ действие из ACTION_SPECS,
        # включая те, что закрыты подтверждением. Крафтовый callback
        # `r:uninstall` исполнил бы удаление в обход типизированного
        # слова: у демона своего подтверждения нет, бот — единственная
        # преграда. Кнопок с такими `r:` нет ни в одном меню, то есть
        # случайно не нажать, — но защита не должна держаться на том,
        # что нужную кнопку никто не нарисовал.
        if action_key in TYPED_WORDS or action_key in CONFIRM_WARN_KEY:
            return
        # Действия потока cu:* берут аргументы из черновика, а не из
        # ACTION_SPECS: голый r:custom_add демон отвергнет по числу
        # аргументов, но и пробовать незачем.
        if action_key in CUSTOM_FLOW_ACTIONS:
            return
        if action_key in ACTION_SPECS:
            await launch_action(query, user_id, action_key)
        return
    if data.startswith("c:"):
        action_key = data[2:]
        if action_key in CONFIRM_WARN_KEY and action_key in ACTION_SPECS:
            await ask_confirm(query, user_id, action_key)
        return
    if data.startswith("t:"):
        action_key = data[2:]
        if action_key in TYPED_WORDS and action_key in ACTION_SPECS:
            await ask_typed(query, user_id, action_key)
        return
    if data.startswith("y:"):
        token = data[2:]
        entry = _CONFIRMS.pop(token, None)
        if entry is None or entry["uid"] != user_id:
            await safe_edit(query, _t(user_id, "confirm_expired"),
                            reply_markup=_nav_kb(user_id, "m:main"))
            return
        await launch_action(query, user_id, entry["action"], entry.get("args"))
        return


async def on_text(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Типизированные подтверждения и шаги «своего апстрима»; остальной
    текст игнорируем."""
    user_id = _uid(update)
    if update.message is None or user_id is None or not is_admin(user_id):
        return
    _sweep_confirms()
    entry = _PENDING_TYPED.get(user_id)
    if entry is None:
        draft = _CU_DRAFT.get(user_id)
        if draft is not None and draft.get("await"):
            await cu_on_text(update, user_id, draft)
            return
        prompt = _BOT_PROMPT.get(user_id)
        if prompt is not None:
            await prompt_on_text(update, user_id, prompt)
        return
    _PENDING_TYPED.pop(user_id, None)
    text = (update.message.text or "").strip()
    # Точное совпадение, включая регистр: последняя преграда перед
    # необратимым, её смысл — осознанный набор (как в SSH typed_confirm).
    if text != entry["word"]:
        await update.message.reply_text(
            _tf(user_id, "confirm_mismatch", entry["word"]))
        return

    action_key = entry["action"]
    if user_id in _INFLIGHT:
        await update.message.reply_text(_t(user_id, "busy"))
        return
    _INFLIGHT.add(user_id)
    try:
        _name, _args, timeout = ACTION_SPECS[action_key]
        msg = await update.message.reply_text(
            _tf(user_id, "working_long", timeout) if timeout > 90
            else _t(user_id, "working"))
    except Exception:
        _INFLIGHT.discard(user_id)
        raise
    spawn_task(run_and_show(_MsgQuery(msg), user_id, action_key))


BOT_UPDATED_FILE = os.environ.get(
    "GODNS_BOT_UPDATED_FILE",
    os.path.join(
        os.environ.get("GODNS_BOT_STATE", "/opt/godns/bot/state"),
        "updated.json",
    ),
)


def _format_update_check(user_id: int, doc: dict) -> Tuple[str, List[List[InlineKeyboardButton]]]:
    lines = [_t(user_id, "upd_title"), ""]
    if not doc.get("ok"):
        reason = str(doc.get("reason") or "network")
        key_map = {
            "token_needed": "upd_err_token_needed",
            "token_invalid": "upd_err_token_invalid",
            "rate_limit": "upd_err_rate_limit",
        }
        lines.append(_t(user_id, key_map.get(reason, "upd_err_network")))
        rows = [
            [InlineKeyboardButton(_t(user_id, "upd_recheck_btn"), callback_data="up:check")],
            [InlineKeyboardButton(_t(user_id, "btn_back"), callback_data="m:svc"),
             InlineKeyboardButton(_t(user_id, "btn_main"), callback_data="m:main")],
        ]
        return "\n".join(lines), rows

    cur = str(doc.get("current") or "?")
    rem = str(doc.get("remote") or cur)
    br = str(doc.get("branch") or "main")
    sha = str(doc.get("short_sha") or "")
    avail = bool(doc.get("update_available")) or bool(doc.get("same_version_new_sha"))

    lines.append(f"{_t(user_id, 'upd_cur_lbl')}: <b>{_esc(cur)}</b>  ({ _esc(br) })")
    sha_txt = f" · <code>{_esc(sha)}</code>" if sha else ""
    lines.append(f"{_t(user_id, 'upd_rem_lbl')}: <b>{_esc(rem)}</b>{sha_txt}")

    rows: List[List[InlineKeyboardButton]] = []
    if avail:
        lines.append("")
        lines.append(_tf(user_id, "upd_avail_msg", _esc(cur), _esc(rem)))
        wn = doc.get("whats_new") or []
        if wn:
            lines.append("")
            lines.append(f"<b>{_t(user_id, 'upd_whats_new_hdr')}</b>")
            used_len = sum(len(x) + 1 for x in lines)
            clipped = False
            for blk in wn[:3]:
                ver = str(blk.get("version") or "")
                ttl = str(blk.get("title") or "")
                hdr = f"{ver} — {ttl}" if ttl else ver
                if hdr:
                    hdr_line = f"<b>{_esc(hdr[:120] + ('…' if len(hdr) > 120 else ''))}</b>"
                    if used_len + len(hdr_line) + 1 > 3700:
                        clipped = True
                        break
                    lines.append(hdr_line)
                    used_len += len(hdr_line) + 1
                for it in (blk.get("items") or [])[:4]:
                    it_s = str(it)
                    if len(it_s) > 180:
                        it_s = it_s[:179] + "…"
                    it_line = f"• {_esc(it_s)}"
                    if used_len + len(it_line) + 1 > 3700:
                        clipped = True
                        break
                    lines.append(it_line)
                    used_len += len(it_line) + 1
                if clipped:
                    break
            if clipped:
                lines.append("<i>…</i>")
        rows.append([InlineKeyboardButton(
            _tf(user_id, "upd_install_btn", rem), callback_data="up:run")])
    else:
        lines.append("")
        lines.append(_tf(user_id, "upd_latest_msg", _esc(cur), _esc(br)))
    rows.append([InlineKeyboardButton(_t(user_id, "upd_recheck_btn"), callback_data="up:check")])
    rows.append([
        InlineKeyboardButton(_t(user_id, "btn_back"), callback_data="m:svc"),
        InlineKeyboardButton(_t(user_id, "btn_main"), callback_data="m:main"),
    ])
    return "\n".join(lines), rows


async def render_update_menu(query, user_id: int) -> None:
    await safe_edit(query, _t(user_id, "upd_checking"))
    try:
        _n, _a, timeout = ACTION_SPECS["update_check"]
        res = await rpc_action("update_check", [], user_id, timeout)
        raw = (res.get("output") or "").strip()
        doc = json.loads(raw) if raw.startswith("{") else {"ok": False, "reason": "network"}
    except (RpcTransportError, RpcError, ValueError):
        doc = {"ok": False, "reason": "network"}
    text, rows = _format_update_check(user_id, doc)
    await safe_edit(query, text, reply_markup=InlineKeyboardMarkup(rows))


async def up_on_callback(query, user_id: int, data: str) -> None:
    if data == "up:check":
        await render_update_menu(query, user_id)
        return
    if data == "up:run":
        if user_id in _INFLIGHT:
            await _safe_answer(query, _t(user_id, "busy"), show_alert=True)
            return
        await _safe_answer(query)
        _INFLIGHT.add(user_id)
        try:
            await safe_edit(query, _t(user_id, "working"))
            lang = get_user_lang(user_id)
            _n, _a, timeout = ACTION_SPECS["update_run"]
            res = await rpc_action("update_run", [str(user_id), lang], user_id, timeout)
            if res.get("rc") == 0 and not res.get("busy") and not res.get("timeout"):
                await safe_edit(
                    query, _t(user_id, "upd_started_msg"),
                    reply_markup=_nav_kb(user_id, "m:svc"))
            else:
                await show_action_result(query, user_id, "update_run", res)
        except Exception as exc:
            await _show_rpc_failure(query, user_id, exc, "update_run")
        finally:
            _INFLIGHT.discard(user_id)
        return


def _consume_bot_updated_marker(path: str) -> Optional[dict]:
    """Read post-update marker JSON if pending and mark consumed/unlinked."""
    p = Path(path)
    if not p.is_file():
        return None
    try:
        raw = p.read_text(encoding="utf-8", errors="replace").strip()
        if not raw:
            return None
        doc = json.loads(raw)
    except (OSError, ValueError):
        return None
    if not isinstance(doc, dict) or doc.get("consumed"):
        return None
    try:
        p.unlink()
    except OSError:
        try:
            p.write_text('{"consumed":true}\n', encoding="utf-8")
        except OSError:
            pass
    return doc


async def _notify_after_update(bot) -> None:
    doc = _consume_bot_updated_marker(BOT_UPDATED_FILE)
    if not doc:
        return
    try:
        chat_id = int(doc.get("chat_id") or 0)
    except (TypeError, ValueError):
        return
    if chat_id <= 0 or chat_id not in _admins_now():
        return
    old_v = str(doc.get("from") or "?")
    new_v = str(doc.get("to") or "")
    if not new_v:
        try:
            kv = await fetch_panel(chat_id)
            new_v = kv.get("version") or "?"
        except Exception:
            new_v = "?"
    if str(doc.get("state") or "") == "rolled_back":
        txt = _tf(chat_id, "upd_post_rollback_msg", _esc(old_v))
    else:
        txt = _tf(chat_id, "upd_post_restart_msg", _esc(old_v), _esc(new_v))
    try:
        await bot.send_message(
            chat_id=chat_id, text=txt, parse_mode="HTML",
            reply_markup=_nav_kb(chat_id, "m:main"))
    except Exception as exc:
        logger.warning("post-update notify failed: %s", exc)


async def _post_init(app: Application) -> None:
    user_id = None
    commands = [
        BotCommand("start", _t(user_id, "btn_main")),
        BotCommand("id", "Telegram ID"),
        BotCommand("lang", _t(user_id, "btn_lang")),
        BotCommand("help", "help"),
    ]
    try:
        await app.bot.set_my_commands(commands)
    except Exception as exc:
        logger.warning("set_my_commands failed: %s", exc)
    # Кнопка меню: мини-апп, если веб-часть настроена; иначе — команды.
    admins_live = _admins_now()
    first_admin = next(iter(admins_live), 0) if admins_live else 0
    await _refresh_chat_menu_button(app.bot, first_admin, force=True)
    await _notify_after_update(app.bot)


def main() -> int:
    token = os.environ.get("BOT_TOKEN", "").strip()
    if not token:
        logger.error("BOT_TOKEN is empty — refusing to start "
                     "(set it in /etc/godns/bot.env)")
        return 1
    if not ADMIN_IDS:
        logger.warning("ADMIN_IDS is empty — waiting for a claim "
                       "via /start <code>")

    app = Application.builder().token(token).post_init(_post_init).build()
    app.add_handler(CommandHandler("start", cmd_start))
    app.add_handler(CommandHandler("help", cmd_help))
    app.add_handler(CommandHandler("id", cmd_id))
    app.add_handler(CommandHandler("lang", cmd_lang))
    app.add_handler(CallbackQueryHandler(on_callback))
    app.add_handler(MessageHandler(
        filters.TEXT & ~filters.COMMAND & filters.ChatType.PRIVATE, on_text))

    logger.info("godns-bot starting (admins: %d)", len(ADMIN_IDS))
    # ГРАБЛИ (Ubuntu 26.04, Python 3.14): asyncio.get_event_loop() больше не
    # создаёт цикл неявно, а PTB 21 внутри run_polling зовёт именно его —
    # RuntimeError «There is no current event loop in thread 'MainThread'»,
    # и юнит уходит в петлю рестартов (88 падений за пять минут на живом
    # сервере). Ставим цикл сами; на 3.12/3.13 это безвредно.
    asyncio.set_event_loop(asyncio.new_event_loop())
    app.run_polling(allowed_updates=["message", "callback_query"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
