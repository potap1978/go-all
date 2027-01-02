# goVLESS — Copyright (c) 2025-2026 potap1978. All rights reserved.
# Licensed under the goVLESS Source-Available License (see the LICENSE file).
# Redistribution, mirroring, or republishing in any form — whole or partial,
# modified or not — is prohibited without prior written permission.

"""
Bot i18n engine: RU / EN language resolution, per-admin preference persistence,
and context-scoped translation helpers.

Import-safe: zero disk writes or Telegram API calls at import time.
Python 3.8+ compatible.
"""

from __future__ import annotations

import contextvars
import json
import logging
import os
import stat
import tempfile
import threading
from collections import OrderedDict
from typing import Any, Dict, List, Optional, Tuple

LOG = logging.getLogger(__name__)

SUPPORTED_LANGS: Tuple[str, str] = ("ru", "en")
DEFAULT_LANG_PREFS_PATH = "/var/lib/govless/bot_langs.json"
DEFAULT_SERVER_LANG_FILES: Tuple[str, ...] = (
    "/opt/govless/.language",
    "/opt/go-installer/.language",
    "/opt/gotelegram/.language",
    "/opt/godns/.language",
    "/opt/goamnezia/.language",
    "/opt/gowarp/.language",
    "/opt/gokaskad/.language",
)
MAX_SAVED_USERS = 256
MAX_SEEN_USERS = 1024
MAX_TG_ID = 9223372036854775807
_MAX_PREFS_BYTES = 65536
_CIS_LANG_CODES = ("ru", "uk", "be", "kk")

# Optional direct override for tests; when None, reads GOVLESS_BOT_LANGS_FILE env.
LANG_PREFS_PATH: Optional[str] = None

CURRENT_LANG: contextvars.ContextVar[Optional[str]] = contextvars.ContextVar(
    "govless_bot_lang", default=None
)

_LOCK = threading.Lock()
_FILE_CACHE_KEY: Optional[Tuple[str, int, int, int]] = None
_FILE_CACHE_DATA: "OrderedDict[str, str]" = OrderedDict()
_MEM_SAVED_BY_PATH: Dict[str, "OrderedDict[str, str]"] = {}
_SEEN_TG_LANG: "OrderedDict[int, str]" = OrderedDict()

# Keep in sync with bot.py _build_commands()
COMMAND_SPECS: Tuple[Tuple[str, str, str], ...] = (
    ("start", "Главное меню / статус", "Main menu / status"),
    ("menu", "Открыть меню", "Open inline menu"),
    ("lang", "Сменить язык (RU / EN)", "Switch language (RU / EN)"),
    ("admin", "Привязать первого админа", "Claim first admin"),
    ("invite", "Добавить админа по Telegram ID", "Invite an admin by tg_id"),
    ("audit", "Журнал действий", "Show last audit entries"),
    ("addclient", "Добавить клиента", "Add a client"),
    ("setlimit", "Лимит трафика клиента", "Set client traffic limit"),
    ("setexpiry", "Срок действия клиента", "Set client expiry"),
    ("tls", "Режим TLS (Pro: 1.2-1.3 / 1.2 / 1.3)", "TLS mode (Pro: 1.2-1.3 / 1.2 / 1.3)"),
    ("site", "Сайт-маскировка (Pro): статус / поиск", "Cover site template (Pro): status / search"),
    ("siteurl", "Свой шаблон сайта из Git URL", "Deploy a custom site template from a git URL"),
    ("help", "Справка", "Help"),
)


def _prefs_path() -> str:
    if LANG_PREFS_PATH is not None:
        return LANG_PREFS_PATH
    return os.environ.get("GOVLESS_BOT_LANGS_FILE", DEFAULT_LANG_PREFS_PATH)


def _server_lang_files() -> Tuple[str, ...]:
    if "GOVLESS_BOT_LANG_FILES" in os.environ:
        raw = os.environ.get("GOVLESS_BOT_LANG_FILES", "")
        return tuple(p for p in raw.split(":") if p)
    return DEFAULT_SERVER_LANG_FILES


def _valid_uid(uid: Any) -> Optional[int]:
    if isinstance(uid, bool) or not isinstance(uid, int):
        return None
    if uid < 1 or uid > MAX_TG_ID:
        return None
    return uid


def _normalize_tg_language_code(raw: Any) -> Optional[str]:
    if not isinstance(raw, str):
        return None
    cleaned = raw.strip().lower()
    if not cleaned:
        return None
    base = cleaned.split("-", 1)[0].split("_", 1)[0]
    if base in _CIS_LANG_CODES:
        return "ru"
    if base == "en":
        return "en"
    return None


def remember_user_tg_lang(user: Any) -> Optional[str]:
    """Cache Telegram client language_code in bounded memory (never writes disk)."""
    if user is None:
        return None
    norm = _normalize_tg_language_code(getattr(user, "language_code", None))
    uid = _valid_uid(getattr(user, "id", None))
    if uid is not None and norm in SUPPORTED_LANGS:
        with _LOCK:
            _SEEN_TG_LANG[uid] = norm
            _SEEN_TG_LANG.move_to_end(uid)
            while len(_SEEN_TG_LANG) > MAX_SEEN_USERS:
                _SEEN_TG_LANG.popitem(last=False)
    return norm


def _read_regular_file_bytes(path: str, max_bytes: int) -> Optional[bytes]:
    """Read a regular non-symlink file safely using O_NOFOLLOW."""
    try:
        st0 = os.lstat(path)
    except OSError:
        return None
    if stat.S_ISLNK(st0.st_mode) or not stat.S_ISREG(st0.st_mode):
        LOG.debug("ignoring symlink or non-regular file: %s", path)
        return None
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    fd: Optional[int] = None
    try:
        fd = os.open(path, flags)
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            return None
        chunks: List[bytes] = []
        remaining = max_bytes
        while remaining > 0:
            chunk = os.read(fd, min(4096, remaining))
            if not chunk:
                break
            chunks.append(chunk)
            remaining -= len(chunk)
        return b"".join(chunks)
    except OSError as exc:
        LOG.debug("failed reading %s: %s", path, exc)
        return None
    finally:
        if fd is not None:
            try:
                os.close(fd)
            except OSError:
                pass


def _read_server_lang() -> Optional[str]:
    for path in _server_lang_files():
        raw = _read_regular_file_bytes(path, 32)
        if not raw:
            continue
        try:
            token = raw.decode("utf-8", errors="ignore").strip().lower()
        except Exception:  # noqa: BLE001
            continue
        if not token:
            continue
        # Only accept exact "ru"/"en" or locale tags like "ru_RU"/"en-US" (never "enabled"/"runtime").
        first_line = token.splitlines()[0].strip()
        code = first_line.split(".", 1)[0].split("-", 1)[0].split("_", 1)[0]
        if code in SUPPORTED_LANGS:
            return code
    return None


def _load_prefs_file_locked(path: str) -> Optional["OrderedDict[str, str]"]:
    """Load persisted prefs dict from `path`. Returns None if path is invalid/symlink."""
    global _FILE_CACHE_KEY, _FILE_CACHE_DATA
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        if _FILE_CACHE_KEY is not None and _FILE_CACHE_KEY[0] == path:
            _FILE_CACHE_KEY = None
            _FILE_CACHE_DATA = OrderedDict()
        return OrderedDict()
    except OSError as exc:
        LOG.debug("lstat failed for %s: %s", path, exc)
        return None

    if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode):
        LOG.warning("refusing symlink or non-regular language prefs file: %s", path)
        return None

    cache_key = (path, st.st_ino, st.st_mtime_ns, st.st_size)
    if _FILE_CACHE_KEY == cache_key:
        return OrderedDict(_FILE_CACHE_DATA)

    raw = _read_regular_file_bytes(path, _MAX_PREFS_BYTES)
    if raw is None:
        return None
    parsed: "OrderedDict[str, str]" = OrderedDict()
    try:
        obj = json.loads(raw.decode("utf-8"))
        if isinstance(obj, dict):
            for k, v in obj.items():
                ks = str(k).strip()
                vs = str(v).strip().lower()
                if ks.isascii() and ks.isdigit() and vs in SUPPORTED_LANGS:
                    kid = int(ks)
                    if 1 <= kid <= MAX_TG_ID:
                        parsed[str(kid)] = vs
                        while len(parsed) > MAX_SAVED_USERS:
                            parsed.popitem(last=False)
        else:
            LOG.warning("ignoring non-dict JSON in language prefs file: %s", path)
    except (ValueError, UnicodeDecodeError) as exc:
        LOG.warning("invalid or truncated JSON in language prefs file %s: %s", path, exc)
        return OrderedDict()

    _FILE_CACHE_KEY = cache_key
    _FILE_CACHE_DATA = OrderedDict(parsed)
    return parsed


def get_saved_user_lang(uid: Any) -> Optional[str]:
    valid = _valid_uid(uid)
    if valid is None:
        return None
    key = str(valid)
    path = _prefs_path()
    with _LOCK:
        if path:
            disk = _load_prefs_file_locked(path)
            if disk is None:
                return None
            if key in disk:
                return disk[key]
            return None
        mem = _MEM_SAVED_BY_PATH.get(path)
        if mem is not None and key in mem:
            return mem[key]
    return None


def set_saved_user_lang(uid: Any, lang: str) -> bool:
    """Persist explicit per-admin language choice. Caller MUST enforce @admin_only."""
    global _FILE_CACHE_KEY, _FILE_CACHE_DATA
    valid = _valid_uid(uid)
    if valid is None or lang not in SUPPORTED_LANGS:
        return False
    key = str(valid)
    path = _prefs_path()
    with _LOCK:
        if not path:
            mem = _MEM_SAVED_BY_PATH.setdefault(path, OrderedDict())
            mem[key] = lang
            mem.move_to_end(key)
            while len(mem) > MAX_SAVED_USERS:
                mem.popitem(last=False)
            return True

        # Reject symlinked or non-regular target file strictly before touching disk.
        try:
            st0 = os.lstat(path)
            if stat.S_ISLNK(st0.st_mode) or not stat.S_ISREG(st0.st_mode):
                LOG.warning("refusing to write symlink/non-regular language prefs file: %s", path)
                return False
        except FileNotFoundError:
            pass
        except OSError as exc:
            LOG.warning("cannot inspect language prefs file %s: %s", path, exc)
            return False

        parent = os.path.dirname(path) or "."
        try:
            pst = os.lstat(parent)
            if stat.S_ISLNK(pst.st_mode) or not stat.S_ISDIR(pst.st_mode):
                LOG.warning("refusing to write language prefs under symlink/non-dir: %s", parent)
                return False
        except OSError as exc:
            LOG.warning("language prefs parent unavailable (%s): %s", parent, exc)
            return False

        data = _load_prefs_file_locked(path)
        if data is None:
            return False
        data[key] = lang
        data.move_to_end(key)
        while len(data) > MAX_SAVED_USERS:
            data.popitem(last=False)

        tmp_name = ""
        try:
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                dir=parent,
                prefix=".bot_langs.",
                suffix=".tmp",
                delete=False,
            ) as f:
                tmp_name = f.name
                json.dump(dict(data), f, indent=2, ensure_ascii=False)
                f.write("\n")
                f.flush()
                os.fsync(f.fileno())
            os.chmod(tmp_name, 0o640)
            # Re-verify target has not been swapped for a symlink right before replace.
            try:
                st_now = os.lstat(path)
                if stat.S_ISLNK(st_now.st_mode) or not stat.S_ISREG(st_now.st_mode):
                    LOG.warning("refusing replace over symlinked language prefs: %s", path)
                    return False
            except FileNotFoundError:
                pass
            os.replace(tmp_name, path)
            tmp_name = ""
            try:
                st_new = os.lstat(path)
                _FILE_CACHE_KEY = (path, st_new.st_ino, st_new.st_mtime_ns, st_new.st_size)
                _FILE_CACHE_DATA = OrderedDict(data)
            except OSError:
                _FILE_CACHE_KEY = None
            return True
        except OSError as exc:
            LOG.warning("failed persisting language prefs to %s: %s", path, exc)
            return False
        finally:
            if tmp_name:
                try:
                    os.unlink(tmp_name)
                except OSError:
                    pass


def resolve_lang(user: Any = None, uid: Optional[int] = None) -> str:
    """Resolve effective language ('ru' or 'en') according to priority rules."""
    if uid is None and user is not None:
        uid = getattr(user, "id", None)
    valid_uid = _valid_uid(uid)

    tg_norm = remember_user_tg_lang(user) if user is not None else None
    if tg_norm is None and valid_uid is not None:
        with _LOCK:
            tg_norm = _SEEN_TG_LANG.get(valid_uid)

    # 1. Saved per-user preference (highest priority).
    saved = get_saved_user_lang(valid_uid)
    if saved in SUPPORTED_LANGS:
        return saved

    # 2. Explicit BOT_LANG env override.
    env_lang = os.environ.get("BOT_LANG", "").strip().lower()
    if env_lang in SUPPORTED_LANGS:
        return env_lang

    # 3. Telegram client language_code for RU/CIS locales.
    if tg_norm == "ru":
        return "ru"

    # 4. Server .language seed file (/opt/govless/.language, /opt/go-installer/.language, ...).
    server_lang = _read_server_lang()
    if server_lang in SUPPORTED_LANGS:
        return server_lang

    # 5. Telegram client language_code for EN.
    if tg_norm == "en":
        return "en"

    # 6. Active request contextvar (only when no explicit uid was requested,
    # so Admin A's active language never bleeds into Admin B's resolution).
    if valid_uid is None:
        cur = CURRENT_LANG.get()
        if cur in SUPPORTED_LANGS:
            return cur

    # 7. Default fallback (keeps direct unit-test helper calls deterministic in EN).
    return "en"


def resolve_event_lang(event: Any) -> str:
    user = getattr(event, "from_user", None)
    return resolve_lang(user=user)


def set_current_lang(lang: Optional[str]) -> contextvars.Token:
    val = lang if lang in SUPPORTED_LANGS else None
    return CURRENT_LANG.set(val)


def reset_current_lang(token: contextvars.Token) -> None:
    CURRENT_LANG.reset(token)


def get_lang(lang: Optional[str] = None) -> str:
    if lang in SUPPORTED_LANGS:
        return lang
    cur = CURRENT_LANG.get()
    if cur in SUPPORTED_LANGS:
        return cur
    return resolve_lang()


def is_ru(lang: Optional[str] = None) -> bool:
    return get_lang(lang) == "ru"


def pick(ru: str, en: str, *, lang: Optional[str] = None) -> str:
    return ru if get_lang(lang) == "ru" else en


def plural_ru(n: Any, one: str, few: str, many: str) -> str:
    """Select Russian plural form (e.g. 1 клиент, 2 клиента, 5 клиентов)."""
    try:
        val = abs(int(n))
    except (TypeError, ValueError):
        return many
    mod100 = val % 100
    mod10 = val % 10
    if 11 <= mod100 <= 14:
        return many
    if mod10 == 1:
        return one
    if 2 <= mod10 <= 4:
        return few
    return many


def plural_en(n: Any, one: str, many: str) -> str:
    """Select English plural form (e.g. 1 client, 2 clients)."""
    try:
        val = abs(int(n))
    except (TypeError, ValueError):
        return many
    return one if val == 1 else many


def stale_menu_text(lang: Optional[str] = None) -> str:
    return pick(
        "Меню устарело — отправьте /start",
        "Menu expired — send /start",
        lang=lang,
    )


def parse_lang_arg(raw: str) -> Optional[str]:
    tok = (raw or "").strip().lower()
    if tok in ("ru", "рус", "русский", "russian", "1"):
        return "ru"
    if tok in ("en", "eng", "english", "английский", "2"):
        return "en"
    return None


def build_bot_commands(lang: str) -> List[Any]:
    """Build aiogram BotCommand list for `lang` (returns [] if aiogram unavailable)."""
    try:
        from aiogram.types import BotCommand
    except Exception:  # noqa: BLE001
        return []
    use_ru = lang == "ru"
    return [
        BotCommand(command=cmd, description=ru_desc if use_ru else en_desc)
        for cmd, ru_desc, en_desc in COMMAND_SPECS
    ]


async def apply_chat_commands_for_user(bot: Any, uid: int, lang: str) -> bool:
    """Best-effort update of per-chat slash commands after switching language."""
    if bot is None or not callable(getattr(bot, "set_my_commands", None)):
        return False
    valid = _valid_uid(uid)
    if valid is None or lang not in SUPPORTED_LANGS:
        return False
    cmds = build_bot_commands(lang)
    if not cmds:
        return False
    try:
        from aiogram.types import BotCommandScopeChat
    except Exception:  # noqa: BLE001
        BotCommandScopeChat = None  # type: ignore[assignment]
    if BotCommandScopeChat is None:
        return False
    try:
        await bot.set_my_commands(cmds, scope=BotCommandScopeChat(chat_id=valid))
        return True
    except Exception as exc:  # noqa: BLE001
        LOG.debug("set_my_commands(scope=chat:%s) failed: %s", valid, exc)
        return False


def reset_caches_for_tests() -> None:
    """Clear in-memory caches and active ContextVar (for isolated unit tests)."""
    global _FILE_CACHE_KEY, _FILE_CACHE_DATA
    with _LOCK:
        _FILE_CACHE_KEY = None
        _FILE_CACHE_DATA = OrderedDict()
        _MEM_SAVED_BY_PATH.clear()
        _SEEN_TG_LANG.clear()
    CURRENT_LANG.set(None)
