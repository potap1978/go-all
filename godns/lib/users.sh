#!/bin/bash
# goDNS — Copyright (c) 2026 potap1978. All rights reserved.
#
# goDNS — Personal per-user DoH (/dns/<token>) & DoT (<slug>.<domain>) CRUD.
#
# Contract:
#   • Valid bash 3.2 (no associative arrays, no bash 4+ parameter expansions).
#   • All log_* messages write strictly to STDERR (>&2); stdout carries only
#     requested data values (IDs, counts, hashes, URLs, JSON, TSV).
#   • Every writable/readable path uses ${VAR:-...} defaults for sandboxing.
#   • Atomic read-modify-write via python3 + fcntl.flock on ${GODNS_USERS_FILE}.lock.
#   • Custom secret token is read ONLY from GODNS_USER_TOKEN env var — NEVER argv!

# ── Fallback helpers when sourced standalone in bash 3.2 tests ──────────
if ! declare -F config_get >/dev/null 2>&1; then
    _users_here="$(cd "$(dirname "${BASH_SOURCE[0]}")" 2>/dev/null && pwd)"
    if [ -n "$_users_here" ] && [ -r "${_users_here}/common.sh" ]; then
        # shellcheck source=/dev/null
        . "${_users_here}/common.sh"
    fi
    unset _users_here
fi

if ! declare -F log_error >/dev/null 2>&1; then
    log_info()    { echo "  $*" >&2; }
    log_success() { echo "  $*" >&2; }
    log_warning() { echo "  $*" >&2; }
    log_error()   { echo "  $*" >&2; }
    log_dim()     { echo "  $*" >&2; }
    log_step()    { echo "  $*" >&2; }
fi

if ! declare -F t >/dev/null 2>&1; then
    t()  { printf '%s' "${1:-}"; }
fi
if ! declare -F tf >/dev/null 2>&1; then
    tf() {
        local _k="${1:-}"
        shift 2>/dev/null || true
        printf '%s' "$_k"
        if [ "$#" -gt 0 ]; then printf ' %s' "$@"; fi
        return 0
    }
fi

# ── Paths & state ───────────────────────────────────────────────────────
GODNS_ETC="${GODNS_ETC:-/etc/godns}"
GODNS_USERS_FILE="${GODNS_USERS_FILE:-${GODNS_ETC}/users.json}"
GODNS_STATS_DIR="${GODNS_STATS_DIR:-/var/lib/godns}"
GODNS_USER_STATS_FILE="${GODNS_USER_STATS_FILE:-${GODNS_STATS_DIR}/user_stats.tsv}"

if [ -z "${GODNS_STATS_PY:-}" ]; then
    if [ -n "${GODNS_LIB_DIR:-}" ] && [ -r "${GODNS_LIB_DIR}/stats.py" ]; then
        GODNS_STATS_PY="${GODNS_LIB_DIR}/stats.py"
    else
        GODNS_STATS_PY="$(cd "$(dirname "${BASH_SOURCE[0]}")" 2>/dev/null && pwd)/stats.py"
    fi
fi

USERS_LAST_ID="${USERS_LAST_ID:-}"

# i18n-dynamic: users_err_argv_token users_err_bad_id users_err_not_found users_err_name_empty users_err_name_long users_err_filter_mode users_err_note_long users_err_bad_enabled users_err_token_short users_err_token_long users_err_token_chars users_err_token_conflict_root users_err_token_conflict_user users_err_write_failed
_users_t() {
    local _k="$1" _fb="${2:-$1}" _out=""
    _out=$(t "$_k" 2>/dev/null) || _out=""
    if [ -z "$_out" ] || [ "$_out" = "$_k" ]; then
        printf '%s' "$_fb"
    else
        printf '%s' "$_out"
    fi
    return 0
}

_users_tf() {
    local _k="$1" _fb="$2" _out="" _expect="" _a=""
    shift 2 || true
    _out=$(tf "$_k" "$@" 2>/dev/null) || _out=""
    _expect="$_k"
    for _a in "$@"; do
        _expect="${_expect} ${_a}"
    done
    if [ -z "$_out" ] || [ "$_out" = "$_k" ] || [ "$_out" = "$_expect" ] || [ "$_out" = "${_k} [$*]" ]; then
        # shellcheck disable=SC2059
        printf "$_fb" "$@" 2>/dev/null || printf '%s' "$_fb"
    else
        printf '%s' "$_out"
    fi
    return 0
}

_users_emit_error() {
    local code="${1:-}" arg="${2:-}"
    case "$code" in
        bad_id)
            log_error "$(_users_tf users_err_bad_id "Invalid user ID: %s" "$arg")" ;;
        not_found)
            log_error "$(_users_tf users_err_not_found "User not found: %s" "$arg")" ;;
        name_empty)
            log_error "$(_users_t users_err_name_empty "User name cannot be empty.")" ;;
        name_long)
            log_error "$(_users_t users_err_name_long "User name exceeds 64 characters.")" ;;
        filter_mode)
            log_error "$(_users_tf users_err_filter_mode "Invalid filter mode: %s (expected global, on, or off)." "$arg")" ;;
        note_long)
            log_error "$(_users_t users_err_note_long "User note exceeds 160 characters.")" ;;
        bad_enabled)
            log_error "$(_users_tf users_err_bad_enabled "Invalid enabled state: %s (expected yes or no)." "$arg")" ;;
        token_short)
            log_error "$(_users_t users_err_token_short "Custom token must be at least 8 characters.")" ;;
        token_long)
            log_error "$(_users_t users_err_token_long "Custom token must be at most 48 characters.")" ;;
        token_chars)
            log_error "$(_users_t users_err_token_chars "Custom token may only contain A-Z, a-z, 0-9, _ and -.")" ;;
        token_conflict_root)
            log_error "$(_users_t users_err_token_conflict_root "User path conflicts with the root admin DoH path.")" ;;
        token_conflict_user)
            log_error "$(_users_t users_err_token_conflict_user "This token is already assigned to another user.")" ;;
        *)
            log_error "$(_users_t users_err_write_failed "Failed to update users store.")" ;;
    esac
    return 0
}

# Ensure certs_covers_name is available when checking wildcard certificate coverage.
_users_ensure_certs_lib() {
    local here=""
    if declare -F certs_covers_name >/dev/null 2>&1; then
        return 0
    fi
    here="$(cd "$(dirname "${BASH_SOURCE[0]}")" 2>/dev/null && pwd)" || here=""
    if [ -n "$here" ] && [ -r "${here}/certs.sh" ]; then
        # shellcheck source=/dev/null
        . "${here}/certs.sh" || return 1
    fi
    declare -F certs_covers_name >/dev/null 2>&1 || return 1
    return 0
}

# ═══════════════════════════════════════════════════════════════════════
# Embedded Python engine (atomic fcntl.flock + schema validation)
# ═══════════════════════════════════════════════════════════════════════
_users_py() {
    GODNS_USERS_FILE="$GODNS_USERS_FILE" \
    GODNS_CONFIG="${GODNS_CONFIG:-/opt/godns/config.json}" \
    GODNS_USER_TOKEN="${GODNS_USER_TOKEN:-}" \
    GODNS_USER_SNI_ENABLED="${GODNS_USER_SNI_ENABLED:-}" \
    GODNS_USERS_STATS_JSON="${GODNS_USERS_STATS_JSON:-}" \
    python3 - "$@" <<'USERS_PY'
import datetime
import fcntl
import hashlib
import json
import os
import re
import secrets
import string
import sys
import tempfile
import unicodedata

USERS_PATH = os.environ["GODNS_USERS_FILE"]
CONFIG_PATH = os.environ.get("GODNS_CONFIG", "")
ENV_TOKEN = os.environ.get("GODNS_USER_TOKEN", "")
ENV_SNI_ENABLED = os.environ.get("GODNS_USER_SNI_ENABLED", "")

ID_RE = re.compile(r"^u_[0-9a-f]{8}$")
SLUG_RE = re.compile(r"^[a-z0-9]([a-z0-9-]{0,30}[a-z0-9])?$")
TOKEN_CHARS_RE = re.compile(r"^[A-Za-z0-9_-]+$")
ALNUM = string.ascii_letters + string.digits

CYR_MAP = dict([
    ("а", "a"), ("б", "b"), ("в", "v"), ("г", "g"), ("д", "d"),
    ("е", "e"), ("ё", "yo"), ("ж", "zh"), ("з", "z"), ("и", "i"),
    ("й", "y"), ("к", "k"), ("л", "l"), ("м", "m"), ("н", "n"),
    ("о", "o"), ("п", "p"), ("р", "r"), ("с", "s"), ("т", "t"),
    ("у", "u"), ("ф", "f"), ("х", "kh"), ("ц", "ts"), ("ч", "ch"),
    ("ш", "sh"), ("щ", "shch"), ("ъ", ""), ("ы", "y"), ("ь", ""),
    ("э", "e"), ("ю", "yu"), ("я", "ya"),
    ("і", "i"), ("ї", "yi"), ("є", "ye"), ("ґ", "g"), ("ў", "u"),
])

ZERO_STATS = dict([
    ("queries_1h", 0),
    ("queries_24h", 0),
    ("queries_7d", 0),
    ("queries_total", 0),
    ("blocked_1h", 0),
    ("blocked_24h", 0),
    ("blocked_7d", 0),
    ("blocked_total", 0),
    ("last_seen", 0),
    ("series_24h", [0] * 24),
    ("spark_24h", "·" * 24),
])


def fail(code, detail=""):
    sys.stdout.write("ERR\t%s\t%s\n" % (code, detail))
    raise SystemExit(1)


def strip_ctrl(val):
    if val is None:
        return ""
    chars = []
    for ch in str(val):
        o = ord(ch)
        if o < 32 or o == 127 or unicodedata.category(ch) == "Cc":
            continue
        chars.append(ch)
    return "".join(chars).strip()


def clean_name(raw):
    s = strip_ctrl(raw)
    if not s:
        fail("name_empty")
    if len(s) > 64:
        fail("name_long")
    return s


def clean_note(raw):
    s = strip_ctrl(raw)
    if len(s) > 160:
        fail("note_long")
    return s


def clean_filter_mode(raw):
    s = (raw or "global").strip()
    if s not in ("global", "on", "off"):
        fail("filter_mode", s)
    return s


def parse_bool_flag(raw, default=None):
    s = (raw or "").strip().lower()
    if s == "":
        return default
    if s in ("yes", "true", "1"):
        return True
    if s in ("no", "false", "0"):
        return False
    fail("bad_enabled", raw)


def normalize_user_record(u):
    if isinstance(u, dict):
        u["sni_enabled"] = bool(u.get("sni_enabled", True))
    return u


def transliterate_slug(name, uid, taken_slugs):
    lowered = name.lower()
    buf = []
    for ch in lowered:
        if ch in CYR_MAP:
            buf.append(CYR_MAP[ch])
        elif ("a" <= ch <= "z") or ("0" <= ch <= "9"):
            buf.append(ch)
        elif unicodedata.category(ch).startswith("L"):
            norm = unicodedata.normalize("NFKD", ch).lower()
            ascii_part = "".join(
                c for c in norm if ("a" <= c <= "z") or ("0" <= c <= "9")
            )
            if ascii_part:
                buf.append(ascii_part)
            else:
                buf.append("-")
        else:
            buf.append("-")
    raw = "".join(buf)
    base = re.sub(r"-+", "-", raw).strip("-")
    if len(base) > 32:
        base = base[:32].rstrip("-")
    fallback = "user-" + uid[2:]
    if not base or not SLUG_RE.fullmatch(base):
        base = fallback

    if base not in taken_slugs and SLUG_RE.fullmatch(base):
        return base

    n = 2
    while True:
        suffix = "-%d" % n
        max_prefix = 32 - len(suffix)
        prefix = base[:max_prefix].rstrip("-")
        if not prefix:
            prefix = fallback[:max_prefix].rstrip("-")
        cand = prefix + suffix
        if cand not in taken_slugs and SLUG_RE.fullmatch(cand):
            return cand
        n += 1


def compute_sha256(users):
    rows = []
    for u in sorted(users, key=lambda item: str(item.get("id", ""))):
        rows.append([
            str(u.get("id", "")),
            str(u.get("slug", "")),
            str(u.get("token", "")),
            bool(u.get("enabled", True)),
            str(u.get("filter_mode", "global")),
            bool(u.get("sni_enabled", True)),
        ])
    payload = json.dumps(rows, separators=(",", ":"), ensure_ascii=True).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def open_lock(target_path):
    parent = os.path.dirname(target_path) or "."
    os.makedirs(parent, mode=0o700, exist_ok=True)
    lock_fd = os.open(target_path + ".lock", os.O_CREAT | os.O_WRONLY, 0o600)
    fcntl.flock(lock_fd, fcntl.LOCK_EX)
    return lock_fd


def read_store_unlocked():
    if not os.path.exists(USERS_PATH):
        return dict([("version", 1), ("users", [])]), False
    try:
        with open(USERS_PATH, "r", encoding="utf-8") as fh:
            raw = fh.read()
        if not raw.strip():
            return dict([("version", 1), ("users", [])]), False
        data = json.loads(raw)
        if isinstance(data, dict) and isinstance(data.get("users"), list):
            data["version"] = 1
            for u in data["users"]:
                normalize_user_record(u)
            return data, True
    except Exception:
        pass
    return dict([("version", 1), ("users", [])]), False


def write_store_unlocked(data):
    parent = os.path.dirname(USERS_PATH) or "."
    os.makedirs(parent, mode=0o700, exist_ok=True)
    payload = dict([("version", 1), ("users", list(data.get("users", [])))])
    fd, tmp = tempfile.mkstemp(dir=parent, prefix=".users.")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, ensure_ascii=False, indent=2)
            fh.write("\n")
            fh.flush()
            os.fsync(fh.fileno())
        os.chmod(tmp, 0o600)
        os.replace(tmp, USERS_PATH)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def read_root_doh_path():
    if not CONFIG_PATH or not os.path.exists(CONFIG_PATH):
        return ""
    try:
        with open(CONFIG_PATH, "r", encoding="utf-8") as fh:
            cfg = json.load(fh)
        if isinstance(cfg, dict):
            return str(cfg.get("doh_path", "") or "").strip("/")
    except Exception:
        pass
    return ""


def save_config_users_sha_unlocked(sha_val):
    if not CONFIG_PATH:
        return
    cfg_dir = os.path.dirname(CONFIG_PATH) or "."
    os.makedirs(cfg_dir, mode=0o700, exist_ok=True)
    cfg_lock = os.open(CONFIG_PATH + ".lock", os.O_CREAT | os.O_WRONLY, 0o600)
    try:
        fcntl.flock(cfg_lock, fcntl.LOCK_EX)
        cfg = dict()
        if os.path.exists(CONFIG_PATH):
            try:
                with open(CONFIG_PATH, "r", encoding="utf-8") as fh:
                    loaded = json.load(fh)
                if isinstance(loaded, dict):
                    cfg = loaded
            except Exception:
                cfg = dict()
        cfg["users_sha256"] = sha_val
        fd, tmp = tempfile.mkstemp(dir=cfg_dir, prefix=".cfg.")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(cfg, fh, ensure_ascii=False, indent=2)
                fh.flush()
                os.fsync(fh.fileno())
            os.chmod(tmp, 0o600)
            os.replace(tmp, CONFIG_PATH)
        except Exception:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise
    finally:
        os.close(cfg_lock)


def pick_or_validate_token(users, root_doh, exclude_uid=None, forbid_token=None):
    taken_tokens = set()
    taken_paths = set()
    for u in users:
        if exclude_uid and u.get("id") == exclude_uid:
            continue
        tok = str(u.get("token", ""))
        pth = str(u.get("path", "")).strip("/")
        if tok:
            taken_tokens.add(tok)
        if pth:
            taken_paths.add(pth)

    if ENV_TOKEN != "":
        tok = ENV_TOKEN
        if not TOKEN_CHARS_RE.fullmatch(tok):
            fail("token_chars")
        if len(tok) < 8:
            fail("token_short")
        if len(tok) > 48:
            fail("token_long")
        cand_path = "dns/" + tok
        if root_doh and (cand_path == root_doh or tok == root_doh):
            fail("token_conflict_root")
        if tok in taken_tokens or cand_path in taken_paths:
            fail("token_conflict_user")
        return tok

    while True:
        tok = "".join(secrets.choice(ALNUM) for _ in range(16))
        cand_path = "dns/" + tok
        if forbid_token and tok == forbid_token:
            continue
        if root_doh and (cand_path == root_doh or tok == root_doh):
            continue
        if tok in taken_tokens or cand_path in taken_paths:
            continue
        return tok


def build_doh_url(domain, doh_port, path):
    d = (domain or "").strip()
    if not d or not path:
        return ""
    if ":" in d and not (d.startswith("[") and d.endswith("]")):
        d = "[%s]" % d
    p = (doh_port or "443").strip() or "443"
    clean_p = path.lstrip("/")
    if p == "443":
        return "https://%s/%s" % (d, clean_p)
    return "https://%s:%s/%s" % (d, p, clean_p)


def enrich_user(u, domain, doh_port, covered_slugs, stats_map, doh_host=None):
    out = dict([
        ("id", u["id"]),
        ("name", u["name"]),
        ("slug", u["slug"]),
        ("token", u["token"]),
        ("path", u["path"]),
        ("enabled", bool(u.get("enabled", True))),
        ("sni_enabled", bool(u.get("sni_enabled", True))),
        ("filter_mode", u.get("filter_mode", "global")),
        ("note", u.get("note", "")),
        ("created_at", u.get("created_at", "")),
    ])
    out["doh_url"] = build_doh_url(doh_host or domain, doh_port, out["path"])
    slug = out["slug"]
    if domain and slug in covered_slugs:
        out["dot_host"] = "%s.%s" % (slug, domain)
    else:
        out["dot_host"] = ""

    raw_st = stats_map.get(out["id"]) if isinstance(stats_map, dict) else None
    merged_st = dict(ZERO_STATS)
    if isinstance(raw_st, dict):
        for k in ZERO_STATS:
            if k in raw_st:
                merged_st[k] = raw_st[k]
    for k, v in merged_st.items():
        out[k] = v
    out["stats"] = dict(merged_st)
    return out


cmd = sys.argv[1]

if cmd == "ensure_init":
    lfd = open_lock(USERS_PATH)
    try:
        data, valid = read_store_unlocked()
        if not valid:
            write_store_unlocked(data)
        else:
            os.chmod(USERS_PATH, 0o600)
    finally:
        os.close(lfd)
    sys.stdout.write("OK\n")

elif cmd == "count":
    mode = sys.argv[2] if len(sys.argv) > 2 else "all"
    data, _ = read_store_unlocked()
    users = data.get("users", [])
    if mode == "active":
        n = sum(1 for u in users if bool(u.get("enabled", True)))
    else:
        n = len(users)
    sys.stdout.write("%d\n" % n)

elif cmd == "sha256":
    data, _ = read_store_unlocked()
    sys.stdout.write("%s\n" % compute_sha256(data.get("users", [])))

elif cmd == "add":
    raw_name = sys.argv[2] if len(sys.argv) > 2 else ""
    raw_fmode = sys.argv[3] if len(sys.argv) > 3 and sys.argv[3] != "" else "global"
    raw_note = sys.argv[4] if len(sys.argv) > 4 else ""

    name = clean_name(raw_name)
    fmode = clean_filter_mode(raw_fmode)
    note = clean_note(raw_note)
    val_sni = parse_bool_flag(ENV_SNI_ENABLED, default=True)

    lfd = open_lock(USERS_PATH)
    try:
        data, _ = read_store_unlocked()
        users = data.get("users", [])
        root_doh = read_root_doh_path()
        token = pick_or_validate_token(users, root_doh)

        existing_ids = set(str(u.get("id", "")) for u in users)
        while True:
            uid = "u_" + secrets.token_hex(4)
            if uid not in existing_ids and ID_RE.fullmatch(uid):
                break

        taken_slugs = set(str(u.get("slug", "")) for u in users)
        slug = transliterate_slug(name, uid, taken_slugs)
        now_iso = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

        rec = dict([
            ("id", uid),
            ("name", name),
            ("slug", slug),
            ("token", token),
            ("path", "dns/" + token),
            ("enabled", True),
            ("sni_enabled", val_sni),
            ("filter_mode", fmode),
            ("note", note),
            ("created_at", now_iso),
        ])
        users.append(rec)
        data["users"] = users
        write_store_unlocked(data)
        sha_val = compute_sha256(users)
        save_config_users_sha_unlocked(sha_val)
    finally:
        os.close(lfd)
    sys.stdout.write("OK\t%s\t%s\n" % (uid, sha_val))

elif cmd == "update":
    uid = sys.argv[2] if len(sys.argv) > 2 else ""
    raw_name = sys.argv[3] if len(sys.argv) > 3 else ""
    has_fmode = sys.argv[4] == "1" if len(sys.argv) > 4 else False
    raw_fmode = sys.argv[5] if len(sys.argv) > 5 else ""
    has_note = sys.argv[6] == "1" if len(sys.argv) > 6 else False
    raw_note = sys.argv[7] if len(sys.argv) > 7 else ""

    if not ID_RE.fullmatch(uid):
        fail("bad_id", uid)
    name = clean_name(raw_name)
    fmode = clean_filter_mode(raw_fmode) if (has_fmode and raw_fmode != "") else None
    note = clean_note(raw_note) if has_note else None
    opt_sni = parse_bool_flag(ENV_SNI_ENABLED, default=None)

    lfd = open_lock(USERS_PATH)
    try:
        data, _ = read_store_unlocked()
        users = data.get("users", [])
        target = None
        for u in users:
            if u.get("id") == uid:
                target = u
                break
        if target is None:
            fail("not_found", uid)

        old_name = target.get("name", "")
        target["name"] = name
        if name != old_name or not SLUG_RE.fullmatch(str(target.get("slug", ""))):
            other_slugs = set(
                str(u.get("slug", "")) for u in users if u.get("id") != uid
            )
            target["slug"] = transliterate_slug(name, uid, other_slugs)
        if fmode is not None:
            target["filter_mode"] = fmode
        if note is not None:
            target["note"] = note
        if opt_sni is not None:
            target["sni_enabled"] = opt_sni
        else:
            target["sni_enabled"] = bool(target.get("sni_enabled", True))

        write_store_unlocked(data)
        sha_val = compute_sha256(users)
        save_config_users_sha_unlocked(sha_val)
    finally:
        os.close(lfd)
    sys.stdout.write("OK\t%s\n" % sha_val)

elif cmd == "set_enabled":
    uid = sys.argv[2] if len(sys.argv) > 2 else ""
    raw_en = (sys.argv[3] if len(sys.argv) > 3 else "").strip().lower()
    if not ID_RE.fullmatch(uid):
        fail("bad_id", uid)
    if raw_en in ("yes", "true", "1"):
        en_val = True
    elif raw_en in ("no", "false", "0"):
        en_val = False
    else:
        fail("bad_enabled", raw_en)

    lfd = open_lock(USERS_PATH)
    try:
        data, _ = read_store_unlocked()
        users = data.get("users", [])
        target = None
        for u in users:
            if u.get("id") == uid:
                target = u
                break
        if target is None:
            fail("not_found", uid)
        target["enabled"] = en_val
        write_store_unlocked(data)
        sha_val = compute_sha256(users)
        save_config_users_sha_unlocked(sha_val)
    finally:
        os.close(lfd)
    sys.stdout.write("OK\t%s\n" % sha_val)

elif cmd == "set_sni":
    uid = sys.argv[2] if len(sys.argv) > 2 else ""
    raw_en = sys.argv[3] if len(sys.argv) > 3 else ""
    if not ID_RE.fullmatch(uid):
        fail("bad_id", uid)
    en_val = parse_bool_flag(raw_en, default=None)
    if en_val is None:
        fail("bad_enabled", raw_en)

    lfd = open_lock(USERS_PATH)
    try:
        data, _ = read_store_unlocked()
        users = data.get("users", [])
        target = None
        for u in users:
            if u.get("id") == uid:
                target = u
                break
        if target is None:
            fail("not_found", uid)
        target["sni_enabled"] = en_val
        write_store_unlocked(data)
        sha_val = compute_sha256(users)
        save_config_users_sha_unlocked(sha_val)
    finally:
        os.close(lfd)
    sys.stdout.write("OK\t%s\n" % sha_val)

elif cmd == "sni_disabled_ids":
    data, _ = read_store_unlocked()
    for u in data.get("users", []):
        if not bool(u.get("sni_enabled", True)):
            uid = u.get("id", "")
            if uid:
                sys.stdout.write("%s\n" % uid)

elif cmd == "set_filter_mode":
    uid = sys.argv[2] if len(sys.argv) > 2 else ""
    raw_fmode = sys.argv[3] if len(sys.argv) > 3 else ""
    if not ID_RE.fullmatch(uid):
        fail("bad_id", uid)
    fmode = clean_filter_mode(raw_fmode)

    lfd = open_lock(USERS_PATH)
    try:
        data, _ = read_store_unlocked()
        users = data.get("users", [])
        target = None
        for u in users:
            if u.get("id") == uid:
                target = u
                break
        if target is None:
            fail("not_found", uid)
        target["filter_mode"] = fmode
        write_store_unlocked(data)
        sha_val = compute_sha256(users)
        save_config_users_sha_unlocked(sha_val)
    finally:
        os.close(lfd)
    sys.stdout.write("OK\t%s\n" % sha_val)

elif cmd == "rotate_token":
    uid = sys.argv[2] if len(sys.argv) > 2 else ""
    if not ID_RE.fullmatch(uid):
        fail("bad_id", uid)

    lfd = open_lock(USERS_PATH)
    try:
        data, _ = read_store_unlocked()
        users = data.get("users", [])
        target = None
        for u in users:
            if u.get("id") == uid:
                target = u
                break
        if target is None:
            fail("not_found", uid)
        root_doh = read_root_doh_path()
        new_tok = pick_or_validate_token(
            users, root_doh, exclude_uid=uid, forbid_token=target.get("token")
        )
        target["token"] = new_tok
        target["path"] = "dns/" + new_tok
        write_store_unlocked(data)
        sha_val = compute_sha256(users)
        save_config_users_sha_unlocked(sha_val)
    finally:
        os.close(lfd)
    sys.stdout.write("OK\t%s\n" % sha_val)

elif cmd == "remove":
    uid = sys.argv[2] if len(sys.argv) > 2 else ""
    if not ID_RE.fullmatch(uid):
        fail("bad_id", uid)

    lfd = open_lock(USERS_PATH)
    try:
        data, _ = read_store_unlocked()
        users = data.get("users", [])
        kept = [u for u in users if u.get("id") != uid]
        if len(kept) == len(users):
            fail("not_found", uid)
        data["users"] = kept
        write_store_unlocked(data)
        sha_val = compute_sha256(kept)
        save_config_users_sha_unlocked(sha_val)
    finally:
        os.close(lfd)
    sys.stdout.write("OK\t%s\n" % sha_val)

elif cmd == "list_tsv":
    data, _ = read_store_unlocked()
    for u in data.get("users", []):
        en = "true" if bool(u.get("enabled", True)) else "false"
        sys.stdout.write("%s\t%s\t%s\t%s\t%s\t%s\t%s\n" % (
            u.get("id", ""),
            strip_ctrl(u.get("name", "")),
            u.get("slug", ""),
            u.get("path", ""),
            en,
            u.get("filter_mode", "global"),
            u.get("created_at", ""),
        ))

elif cmd == "slugs":
    want_id = sys.argv[2] if len(sys.argv) > 2 else ""
    data, _ = read_store_unlocked()
    for u in data.get("users", []):
        if want_id and u.get("id") != want_id:
            continue
        slug = u.get("slug", "")
        if slug:
            sys.stdout.write("%s\n" % slug)

elif cmd == "doh_url":
    uid = sys.argv[2] if len(sys.argv) > 2 else ""
    domain = sys.argv[3] if len(sys.argv) > 3 else ""
    doh_port = sys.argv[4] if len(sys.argv) > 4 else "443"
    if not ID_RE.fullmatch(uid):
        raise SystemExit(1)
    data, _ = read_store_unlocked()
    target = None
    for u in data.get("users", []):
        if u.get("id") == uid:
            target = u
            break
    if target is None:
        raise SystemExit(1)
    url = build_doh_url(domain, doh_port, target.get("path", ""))
    if not url:
        raise SystemExit(1)
    sys.stdout.write("%s\n" % url)

elif cmd == "slug_of":
    uid = sys.argv[2] if len(sys.argv) > 2 else ""
    if not ID_RE.fullmatch(uid):
        raise SystemExit(1)
    data, _ = read_store_unlocked()
    for u in data.get("users", []):
        if u.get("id") == uid:
            sys.stdout.write("%s\n" % u.get("slug", ""))
            raise SystemExit(0)
    raise SystemExit(1)

elif cmd == "json":
    mode = sys.argv[2] if len(sys.argv) > 2 else "list"
    want_id = sys.argv[3] if len(sys.argv) > 3 else ""
    domain = sys.argv[4] if len(sys.argv) > 4 else ""
    doh_port = sys.argv[5] if len(sys.argv) > 5 else "443"
    covered_csv = sys.argv[6] if len(sys.argv) > 6 else ""
    stats_raw = os.environ.get("GODNS_USERS_STATS_JSON", "")
    doh_host = (os.environ.get("GODNS_USERS_DOH_HOST") or "").strip() or domain

    covered_slugs = set(s for s in covered_csv.split(",") if s)
    stats_map = dict()
    if stats_raw.strip():
        try:
            parsed = json.loads(stats_raw)
            if isinstance(parsed, dict):
                stats_map = parsed
        except Exception:
            stats_map = dict()

    data, _ = read_store_unlocked()
    users = data.get("users", [])
    if mode == "one":
        if not ID_RE.fullmatch(want_id):
            raise SystemExit(1)
        for u in users:
            if u.get("id") == want_id:
                obj = enrich_user(u, domain, doh_port, covered_slugs, stats_map, doh_host=doh_host)
                sys.stdout.write(json.dumps(obj, ensure_ascii=False) + "\n")
                raise SystemExit(0)
        raise SystemExit(1)

    arr = [enrich_user(u, domain, doh_port, covered_slugs, stats_map, doh_host=doh_host) for u in users]
    sys.stdout.write(json.dumps(arr, ensure_ascii=False) + "\n")
USERS_PY
}

_users_handle_mutation() {
    local out="${1:-}" rc="${2:-1}" tag="" code="" arg=""
    if [ "$rc" -eq 0 ]; then
        return 0
    fi
    case "$out" in
        ERR$'\t'*)
            tag="${out#ERR$'\t'}"
            code="${tag%%$'\t'*}"
            arg="${tag#*$'\t'}"
            arg="${arg%%$'\n'*}"
            _users_emit_error "$code" "$arg"
            ;;
        *)
            _users_emit_error "write_failed" ""
            ;;
    esac
    return 1
}

# Collect per-user stats JSON from godns_user_stats_json when available, or
# directly from stats.py user-report if stats.sh was not sourced yet.
_users_collect_stats_json() {
    local out="" now_arg=""
    if declare -F godns_user_stats_json >/dev/null 2>&1; then
        out=$(godns_user_stats_json 2>/dev/null) || out=""
        [ -n "$out" ] || out="{}"
        printf '%s' "$out"
        return 0
    fi
    if [ -f "$GODNS_USER_STATS_FILE" ] && [ -r "$GODNS_STATS_PY" ]; then
        if [ -n "${GODNS_STATS_NOW:-}" ]; then
            now_arg="--now ${GODNS_STATS_NOW}"
        fi
        # shellcheck disable=SC2086
        out=$(python3 "$GODNS_STATS_PY" user-report "$GODNS_USER_STATS_FILE" --json $now_arg 2>/dev/null) || out=""
        [ -n "$out" ] || out="{}"
        printf '%s' "$out"
        return 0
    fi
    printf '{}'
    return 0
}

# Compute comma-separated slugs covered by the configured certificate when
# dot_enabled=yes and domain is non-empty.
_users_covered_dot_slugs() {
    local want_id="${1:-}" domain="${2:-}" dot_on="" cert="" slugs="" s="" csv=""
    [ -n "$domain" ] || { printf ''; return 0; }
    dot_on=$(config_get dot_enabled "no") || dot_on="no"
    [ "$dot_on" = "yes" ] || { printf ''; return 0; }
    _users_ensure_certs_lib || { printf ''; return 0; }
    cert=$(config_get cert_path "") || cert=""

    slugs=$(_users_py slugs "$want_id" 2>/dev/null) || slugs=""
    [ -n "$slugs" ] || { printf ''; return 0; }

    # Fast path for wildcard certs (*.domain): 1 openssl check covers all slugs.
    if certs_covers_name "$cert" "godns-wc-probe.${domain}" >/dev/null 2>&1; then
        while IFS= read -r s; do
            [ -n "$s" ] || continue
            csv="${csv}${csv:+,}${s}"
        done <<EOF
$slugs
EOF
        printf '%s' "$csv"
        return 0
    fi

    # Fallback: check individual <slug>.<domain> SANs (or custom test stubs).
    while IFS= read -r s; do
        [ -n "$s" ] || continue
        if certs_covers_name "$cert" "${s}.${domain}" >/dev/null 2>&1; then
            csv="${csv}${csv:+,}${s}"
        fi
    done <<EOF
$slugs
EOF
    printf '%s' "$csv"
    return 0
}

# ═══════════════════════════════════════════════════════════════════════
# Public API
# ═══════════════════════════════════════════════════════════════════════

users_ensure_init() {
    local out="" rc=0
    out=$(_users_py ensure_init) || rc=$?
    if [ "$rc" -ne 0 ]; then
        _users_emit_error "write_failed" ""
        return 1
    fi
    return 0
}

users_count() {
    if [ ! -e "$GODNS_USERS_FILE" ]; then
        printf '0\n'
        return 0
    fi
    _users_py count all || return 1
    return 0
}

users_active_count() {
    if [ ! -e "$GODNS_USERS_FILE" ]; then
        printf '0\n'
        return 0
    fi
    _users_py count active || return 1
    return 0
}

users_sha256() {
    _users_py sha256 || return 1
    return 0
}

# users_add <name> [filter_mode] [note]
# Optional custom token is read ONLY from GODNS_USER_TOKEN env var (never argv).
# Prints new id on stdout AND sets USERS_LAST_ID in the current shell.
users_add() {
    local name="" fmode="" note="" out="" rc=0 rest="" new_id=""
    if [ "$#" -gt 3 ]; then
        log_error "$(_users_t users_err_argv_token "Secret token must be passed via GODNS_USER_TOKEN environment variable, never argv.")"
        return 1
    fi
    name="${1:-}"
    fmode="${2:-global}"
    note="${3:-}"

    out=$(_users_py add "$name" "$fmode" "$note") || rc=$?
    if [ "$rc" -ne 0 ]; then
        _users_handle_mutation "$out" "$rc"
        return 1
    fi
    rest="${out#OK$'\t'}"
    new_id="${rest%%$'\t'*}"
    new_id="${new_id%%$'\n'*}"
    USERS_LAST_ID="$new_id"
    printf '%s\n' "$new_id"
    return 0
}

# users_update <id> <name> [filter_mode] [note]
users_update() {
    local uid="" name="" has_fmode="0" fmode="" has_note="0" note="" out="" rc=0
    if [ "$#" -gt 4 ]; then
        log_error "$(_users_t users_err_argv_token "Too many arguments to users_update.")"
        return 1
    fi
    uid="${1:-}"
    name="${2:-}"
    if [ "$#" -ge 3 ]; then
        has_fmode="1"
        fmode="${3:-}"
    fi
    if [ "$#" -ge 4 ]; then
        has_note="1"
        note="${4:-}"
    fi

    out=$(_users_py update "$uid" "$name" "$has_fmode" "$fmode" "$has_note" "$note") || rc=$?
    if [ "$rc" -ne 0 ]; then
        _users_handle_mutation "$out" "$rc"
        return 1
    fi
    return 0
}

# users_set_enabled <id> <yes|no>
users_set_enabled() {
    local uid="${1:-}" flag="${2:-}" out="" rc=0
    out=$(_users_py set_enabled "$uid" "$flag") || rc=$?
    if [ "$rc" -ne 0 ]; then
        _users_handle_mutation "$out" "$rc"
        return 1
    fi
    return 0
}

# users_set_sni <id> <yes|no>
users_set_sni() {
    local uid="${1:-}" flag="${2:-}" out="" rc=0
    out=$(_users_py set_sni "$uid" "$flag") || rc=$?
    if [ "$rc" -ne 0 ]; then
        _users_handle_mutation "$out" "$rc"
        return 1
    fi
    return 0
}

# users_sni_disabled_ids — prints one user ID per line for users with sni_enabled=false.
users_sni_disabled_ids() {
    _users_py sni_disabled_ids || return 1
    return 0
}

# users_set_filter_mode <id> <global|on|off>
users_set_filter_mode() {
    local uid="${1:-}" fmode="${2:-}" out="" rc=0
    out=$(_users_py set_filter_mode "$uid" "$fmode") || rc=$?
    if [ "$rc" -ne 0 ]; then
        _users_handle_mutation "$out" "$rc"
        return 1
    fi
    return 0
}

# users_rotate_token <id>
# Optional custom token is read ONLY from GODNS_USER_TOKEN env var (never argv).
users_rotate_token() {
    local uid="" out="" rc=0
    if [ "$#" -gt 1 ]; then
        log_error "$(_users_t users_err_argv_token "Secret token must be passed via GODNS_USER_TOKEN environment variable, never argv.")"
        return 1
    fi
    uid="${1:-}"
    out=$(_users_py rotate_token "$uid") || rc=$?
    if [ "$rc" -ne 0 ]; then
        _users_handle_mutation "$out" "$rc"
        return 1
    fi
    return 0
}

# users_remove <id>
users_remove() {
    local uid="${1:-}" out="" rc=0
    out=$(_users_py remove "$uid") || rc=$?
    if [ "$rc" -ne 0 ]; then
        _users_handle_mutation "$out" "$rc"
        return 1
    fi
    if [ -f "$GODNS_USER_STATS_FILE" ] && [ -r "$GODNS_STATS_PY" ]; then
        python3 "$GODNS_STATS_PY" user-purge "$GODNS_USER_STATS_FILE" "$uid" >/dev/null 2>&1 || true
    fi
    return 0
}

# Resolve DoH authority host (supports cert_mode=ip / cert_host fallback).
_users_doh_host() {
    local cm="" dom="" ch=""
    cm=$(config_get cert_mode "") || cm=""
    dom=$(config_get domain "") || dom=""
    ch=$(config_get cert_host "") || ch=""
    if [ "$cm" = "ip" ]; then
        if [ -n "$ch" ]; then
            printf '%s' "$ch"; return 0
        fi
        if declare -F godns_public_ip >/dev/null 2>&1; then
            godns_public_ip 2>/dev/null && return 0
        fi
        printf ''; return 0
    fi
    if [ -n "$dom" ]; then
        printf '%s' "$dom"; return 0
    fi
    printf '%s' "$ch"
    return 0
}

# users_doh_url <id>
users_doh_url() {
    local uid="${1:-}" host="" doh_port=""
    host=$(_users_doh_host) || host=""
    doh_port=$(config_get doh_port "443") || doh_port="443"
    _users_py doh_url "$uid" "$host" "$doh_port" || return 1
    return 0
}

# users_dot_host <id>
users_dot_host() {
    local uid="${1:-}" cm="" domain="" dot_on="" cert="" slug="" candidate=""
    cm=$(config_get cert_mode "") || cm=""
    [ "$cm" = "ip" ] && return 1
    domain=$(config_get domain "") || domain=""
    [ -n "$domain" ] || return 1
    dot_on=$(config_get dot_enabled "no") || dot_on="no"
    [ "$dot_on" = "yes" ] || return 1
    slug=$(_users_py slug_of "$uid") || return 1
    [ -n "$slug" ] || return 1
    _users_ensure_certs_lib || return 1
    cert=$(config_get cert_path "") || cert=""
    candidate="${slug}.${domain}"
    if certs_covers_name "$cert" "$candidate" >/dev/null 2>&1; then
        printf '%s\n' "$candidate"
        return 0
    fi
    return 1
}

# users_get_json <id>
users_get_json() {
    local uid="${1:-}" cm="" domain="" doh_host="" doh_port="" covered="" stats_json=""
    cm=$(config_get cert_mode "") || cm=""
    if [ "$cm" = "ip" ]; then
        domain=""
    else
        domain=$(config_get domain "") || domain=""
    fi
    doh_host=$(_users_doh_host) || doh_host="$domain"
    doh_port=$(config_get doh_port "443") || doh_port="443"
    covered=$(_users_covered_dot_slugs "$uid" "$domain") || covered=""
    stats_json=$(_users_collect_stats_json) || stats_json="{}"
    GODNS_USERS_STATS_JSON="$stats_json" GODNS_USERS_DOH_HOST="$doh_host" \
        _users_py json one "$uid" "$domain" "$doh_port" "$covered" || return 1
    return 0
}

# users_list_json
users_list_json() {
    local cm="" domain="" doh_host="" doh_port="" covered="" stats_json=""
    cm=$(config_get cert_mode "") || cm=""
    if [ "$cm" = "ip" ]; then
        domain=""
    else
        domain=$(config_get domain "") || domain=""
    fi
    doh_host=$(_users_doh_host) || doh_host="$domain"
    doh_port=$(config_get doh_port "443") || doh_port="443"
    covered=$(_users_covered_dot_slugs "" "$domain") || covered=""
    stats_json=$(_users_collect_stats_json) || stats_json="{}"
    GODNS_USERS_STATS_JSON="$stats_json" GODNS_USERS_DOH_HOST="$doh_host" \
        _users_py json list "" "$domain" "$doh_port" "$covered" || return 1
    return 0
}

# users_list_tsv — id \t name \t slug \t path \t enabled \t filter_mode \t created_at
users_list_tsv() {
    _users_py list_tsv || return 1
    return 0
}
