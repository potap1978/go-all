"""
goTelegram Pro Bot — i18n module
Provides per-user language preferences and a simple t()/tf() API.

Usage:
    from i18n import t, tf, set_user_lang, get_user_lang, get_language_name

    msg = t(user_id, "menu_status")
    msg = tf(user_id, "backup_created_fmt", filename)

Language files live next to this module in lang/<code>.json.
Per-user choices are persisted to USER_LANG_FILE (one JSON dict: user_id -> code).
"""

import json
import logging
import os
import time
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

logger = logging.getLogger(__name__)

# ── Paths ─────────────────────────────────────────────────────────────────
_MODULE_DIR = Path(__file__).resolve().parent
LANG_DIR = _MODULE_DIR / "lang"
USER_LANG_FILE = Path("/opt/gotelegram-bot/user_langs.json")
GOTELEGRAM_CONFIG = Path("/opt/gotelegram/config.json")
GOTELEGRAM_LANG_MARKER = Path("/opt/gotelegram/.language")

# Supported codes; keep in sync with lang/*.json
SUPPORTED_LANGS = ("en", "ru")


_DEFAULT_LANG_CACHE: Dict[str, Any] = {"key": None, "val": "en"}


def _path_sig(path: Path) -> Optional[Tuple[int, int, int]]:
    try:
        st = os.stat(path)
        return (st.st_mtime_ns, st.st_size, st.st_ino)
    except OSError:
        return None


def _detect_default_lang() -> str:
    cache_key = (
        str(GOTELEGRAM_CONFIG),
        _path_sig(GOTELEGRAM_CONFIG),
        str(GOTELEGRAM_LANG_MARKER),
        _path_sig(GOTELEGRAM_LANG_MARKER),
        os.getenv("BOT_LANG", ""),
    )
    if _DEFAULT_LANG_CACHE["key"] == cache_key:
        return _DEFAULT_LANG_CACHE["val"]

    candidates = []
    try:
        if cache_key[1] is not None:
            with open(GOTELEGRAM_CONFIG, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                candidates.extend([data.get("language"), data.get("lang")])
    except Exception as e:
        logger.warning("failed to read goTelegram Pro language config: %s", e)
    try:
        if cache_key[3] is not None:
            candidates.append(GOTELEGRAM_LANG_MARKER.read_text(encoding="utf-8").strip()[:2])
    except Exception as e:
        logger.warning("failed to read goTelegram Pro language marker: %s", e)
    candidates.append(cache_key[4])
    result = "en"
    for raw in candidates:
        code = str(raw or "").strip().lower()
        if code in SUPPORTED_LANGS:
            result = code
            break
    _DEFAULT_LANG_CACHE["key"] = cache_key
    _DEFAULT_LANG_CACHE["val"] = result
    return result


LANG_NAMES = {
    "en": "English",
    "ru": "Русский",
}

# ── Caches ────────────────────────────────────────────────────────────────
_LANG_CACHE: Dict[str, Dict[str, str]] = {}
_USER_LANGS: Dict[int, str] = {}
_USER_LANGS_LOADED = False


def _load_lang_file(code: str) -> Dict[str, str]:
    """Load lang/<code>.json into the cache and return it."""
    if code in _LANG_CACHE:
        return _LANG_CACHE[code]
    path = LANG_DIR / f"{code}.json"
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict):
            raise ValueError("lang file must contain a top-level object")
        _LANG_CACHE[code] = data
        return data
    except FileNotFoundError:
        logger.warning("lang file not found: %s", path)
    except Exception as e:
        logger.warning("failed to load %s: %s", path, e)
    _LANG_CACHE[code] = {}
    return _LANG_CACHE[code]


def _load_user_langs() -> None:
    """Load per-user language preferences from USER_LANG_FILE."""
    global _USER_LANGS, _USER_LANGS_LOADED
    _USER_LANGS_LOADED = True
    try:
        if USER_LANG_FILE.exists():
            with open(USER_LANG_FILE, "r", encoding="utf-8") as f:
                raw = json.load(f)
            if isinstance(raw, dict):
                parsed: Dict[int, str] = {}
                for k, v in raw.items():
                    if not (isinstance(v, str) and v in SUPPORTED_LANGS):
                        continue
                    try:
                        parsed[int(k)] = v
                    except (TypeError, ValueError):
                        logger.warning("ignoring invalid user_langs key: %r", k)
                _USER_LANGS = parsed
    except Exception as e:
        logger.warning("failed to load user_langs: %s", e)
        _USER_LANGS = {}


def _save_user_langs() -> None:
    """Persist per-user language preferences atomically."""
    tmp = f"{USER_LANG_FILE}.tmp.{os.getpid()}.{time.monotonic_ns()}"
    try:
        USER_LANG_FILE.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(
            {str(k): v for k, v in _USER_LANGS.items()},
            ensure_ascii=False, indent=2,
        )
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(payload)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp, 0o600)
        os.replace(tmp, USER_LANG_FILE)
    except Exception as e:
        logger.warning("failed to save user_langs: %s", e)
        try:
            os.unlink(tmp)
        except OSError:
            pass


# ── Public API ────────────────────────────────────────────────────────────

def get_user_lang(user_id: Optional[int]) -> str:
    """Return the language code for the given user (or detected default)."""
    if not _USER_LANGS_LOADED:
        _load_user_langs()
    if user_id is not None:
        uid = int(user_id)
        if uid in _USER_LANGS:
            return _USER_LANGS[uid]
    return _detect_default_lang()


def set_user_lang(user_id: int, code: str) -> bool:
    """Set the per-user language preference and persist it."""
    if not _USER_LANGS_LOADED:
        _load_user_langs()
    code = (code or "").strip().lower()
    if code not in SUPPORTED_LANGS:
        return False
    _USER_LANGS[int(user_id)] = code
    _save_user_langs()
    return True


def get_language_name(code: str) -> str:
    return LANG_NAMES.get(code, code)


def t(user_id: Optional[int], key: str, default: Optional[str] = None) -> str:
    """Translate key for the given user. Falls back to English, then default/key."""
    code = get_user_lang(user_id)
    table = _load_lang_file(code)
    if key in table:
        return table[key]
    if code != "en":
        en_table = _load_lang_file("en")
        if key in en_table:
            return en_table[key]
    return default if default is not None else key


def t_in(lang: str, key: str, default: Optional[str] = None) -> str:
    """Перевод в конкретный язык, а не в язык пользователя.

    Нужен reply-клавиатуре: она живёт в чате и после смены языка остаётся со
    старыми подписями. Чтобы прежние кнопки не превратились в мёртвые, подпись
    приходится искать по всем языкам сразу.
    """
    table = _load_lang_file(lang if lang in SUPPORTED_LANGS else "en")
    if key in table:
        return table[key]
    return default if default is not None else key


def tf(user_id: Optional[int], key: str, *args, default: Optional[str] = None) -> str:
    """Format a translated string with positional args using %-formatting."""
    template = t(user_id, key, default=default)
    try:
        return template % args if args else template
    except (TypeError, ValueError):
        return template
