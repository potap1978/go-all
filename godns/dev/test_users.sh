#!/bin/bash
# goDNS — Copyright (c) 2026 potap1978. All rights reserved.
#
# goDNS — regression tests for personal per-user DoH/DoT resolvers (lib/users.sh)
# and per-user + global-blocked statistics (lib/stats.py & lib/stats.sh).
#
# Pure logic, bash 3.2 compatible, no root, no network, no live systemd touches.
# NB: must NOT run under `set -e` because negative assertions expect non-zero rc.
#
# Usage: ./test_users.sh

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

TEST_DIR=$(mktemp -d "${TMPDIR:-/tmp}/godns-users-test.XXXXXX") || {
    echo "cannot create a temp dir" >&2
    exit 1
}
trap 'rm -rf "$TEST_DIR"' EXIT

# Sandbox all writable paths BEFORE sourcing any library.
export GODNS_DIR="${TEST_DIR}/opt"
export GODNS_ETC="${TEST_DIR}/etc"
export GODNS_CONFIG="${TEST_DIR}/opt/config.json"
export GODNS_USERS_FILE="${TEST_DIR}/etc/users.json"
export GODNS_STATS_DIR="${TEST_DIR}/varlib"
export GODNS_STATS_FILE="${GODNS_STATS_DIR}/stats.tsv"
export GODNS_USER_STATS_FILE="${GODNS_STATS_DIR}/user_stats.tsv"
export GODNS_FILTERS_VAR="${GODNS_STATS_DIR}/filters"
export DNSDIST_CONF="${TEST_DIR}/etc/dnsdist/dnsdist.conf"
export DNSDIST_DROPIN_DIR="${TEST_DIR}/etc/systemd/system/dnsdist.service.d"
export GODNS_STATS_UNIT_DIR="${TEST_DIR}/units"
export GODNS_STATS_TMPFILES="${TEST_DIR}/tmpfiles.conf"
export LE_ROOT="${TEST_DIR}/le"
mkdir -p "$GODNS_DIR" "$GODNS_ETC" "$GODNS_STATS_DIR" "$GODNS_FILTERS_VAR" "$GODNS_STATS_UNIT_DIR" "$LE_ROOT" "$(dirname "$DNSDIST_CONF")"

# ── Stub system commands BEFORE sourcing libraries ──────────────────────
SYS_CALLS="${TEST_DIR}/syscalls.log"
: > "$SYS_CALLS"
systemctl()        { printf 'systemctl %s\n' "$*" >> "$SYS_CALLS"; return 0; }
systemd-tmpfiles() { printf 'systemd-tmpfiles %s\n' "$*" >> "$SYS_CALLS"; return 0; }
userdel()          { printf 'userdel %s\n' "$*" >> "$SYS_CALLS"; return 0; }
groupdel()         { printf 'groupdel %s\n' "$*" >> "$SYS_CALLS"; return 0; }
deluser()          { printf 'deluser %s\n' "$*" >> "$SYS_CALLS"; return 0; }
useradd()          { printf 'useradd %s\n' "$*" >> "$SYS_CALLS"; return 0; }
adduser()          { printf 'adduser %s\n' "$*" >> "$SYS_CALLS"; return 0; }
runuser()          { printf 'runuser %s\n' "$*" >> "$SYS_CALLS"; return 0; }
ufw()              { printf 'ufw %s\n' "$*" >> "$SYS_CALLS"; return 0; }
nft()              { printf 'nft %s\n' "$*" >> "$SYS_CALLS"; return 0; }

# Stub i18n helpers for bash 3.2 compatibility.
t()  { printf '%s' "${1:-}"; }
tf() { local _k="${1:-}"; shift 2>/dev/null || true; printf '%s %s' "$_k" "$*"; }

# shellcheck source=lib/common.sh
. "${SCRIPT_DIR}/lib/common.sh"
# shellcheck source=lib/certs.sh
. "${SCRIPT_DIR}/lib/certs.sh"
# shellcheck source=lib/stats.sh
. "${SCRIPT_DIR}/lib/stats.sh"
# shellcheck source=lib/users.sh
. "${SCRIPT_DIR}/lib/users.sh"

PASS=0
FAIL=0

ok()  { PASS=$((PASS + 1)); printf "  \033[0;32m✓\033[0m %s\n" "$1"; }
bad() {
    FAIL=$((FAIL + 1))
    printf "  \033[0;31m✗\033[0m %s\n       expected: %s\n       got:      %s\n" \
        "$1" "$2" "$3"
}
section() { printf "\n\033[1m── %s\033[0m\n" "$1"; }

eq() { if [ "$2" = "$3" ]; then ok "$1"; else bad "$1" "$2" "$3"; fi; }

rc() {
    local label="$1" want="$2" got=0
    shift 2
    "$@" >/dev/null 2>&1
    got=$?
    if [ "$got" = "$want" ]; then ok "$label"; else bad "$label" "rc $want" "rc $got"; fi
}

succeeds() { local l="$1"; shift; rc "$l" 0 "$@"; }
fails() {
    local label="$1" got=0
    shift
    "$@" >/dev/null 2>&1
    got=$?
    if [ "$got" -ne 0 ]; then ok "$label"; else bad "$label" "non-zero rc" "rc 0"; fi
}

matches() {
    local label="$1" pat="$2" val="$3"
    if [[ "$val" =~ $pat ]]; then ok "$label"; else bad "$label" "regex $pat" "$val"; fi
}

file_mode() { stat -c '%a' "$1" 2>/dev/null || stat -f '%Lp' "$1" 2>/dev/null; }

jfield() {
    python3 -c '
import json, sys
data = json.loads(sys.argv[1])
cur = data
for k in sys.argv[2].split("."):
    if isinstance(cur, list):
        cur = cur[int(k)]
    else:
        cur = cur[k]
if isinstance(cur, bool):
    print("true" if cur else "false")
elif cur is None:
    print("null")
elif isinstance(cur, (list, dict)):
    print(json.dumps(cur, separators=(",", ":")))
else:
    print(cur)
' "$1" "$2"
}

# ═══════════════════════════════════════════════════════════════════════
section "users_ensure_init, counts, permissions, and empty users_sha256"
# ═══════════════════════════════════════════════════════════════════════
eq "users_count before init is 0"        "0" "$(users_count)"
eq "users_active_count before init is 0" "0" "$(users_active_count)"
EMPTY_SHA=$(users_sha256)
matches "empty users_sha256 is 64-hex" '^[0-9a-f]{64}$' "$EMPTY_SHA"

succeeds "users_ensure_init creates store" users_ensure_init
if [ -f "$GODNS_USERS_FILE" ]; then ok "users.json exists"; else bad "users.json exists" "file" "missing"; fi
eq "users.json mode is 0600" "600" "$(file_mode "$GODNS_USERS_FILE")"
eq "users.json version is 1" "1"   "$(json_get "$GODNS_USERS_FILE" version)"
eq "users_list_json empty array" "[]" "$(users_list_json)"
eq "users_list_tsv empty"        ""   "$(users_list_tsv)"

# ═══════════════════════════════════════════════════════════════════════
section "user CRUD, USERS_LAST_ID, Cyrillic slug transliteration & dedup"
# ═══════════════════════════════════════════════════════════════════════
config_set domain "dns.example.com"
config_set doh_port "443"
config_set doh_path "AdminRootSecret99"

# Direct call sets USERS_LAST_ID in current shell and prints id on stdout.
USERS_LAST_ID=""
ADD_OUT_FILE="${TEST_DIR}/add1.out"
users_add "iPhone Виталий" "global" "Личный телефон" > "$ADD_OUT_FILE"
U1="$USERS_LAST_ID"
U1_STDOUT=$(cat "$ADD_OUT_FILE")
matches "users_add id matches ^u_[0-9a-f]{8}$" '^u_[0-9a-f]{8}$' "$U1"
eq "USERS_LAST_ID equals stdout id" "$U1" "$U1_STDOUT"
eq "users.json mode remains 0600"   "600" "$(file_mode "$GODNS_USERS_FILE")"
eq "users_count is 1"               "1"   "$(users_count)"
eq "users_active_count is 1"        "1"   "$(users_active_count)"

SHA1=$(users_sha256)
if [ "$SHA1" != "$EMPTY_SHA" ]; then ok "users_sha256 changed after add"; else bad "users_sha256 changed" "!=$EMPTY_SHA" "$SHA1"; fi
eq "config.json users_sha256 synced on add" "$SHA1" "$(config_get users_sha256)"

J1=$(users_get_json "$U1")
eq "U1 name preserved UTF-8"     "iPhone Виталий" "$(jfield "$J1" name)"
eq "U1 Cyrillic slug"            "iphone-vitaliy" "$(jfield "$J1" slug)"
matches "U1 default token 16 alnum" '^[A-Za-z0-9]{16}$' "$(jfield "$J1" token)"
TOK1=$(jfield "$J1" token)
eq "U1 path is dns/<token>"      "dns/${TOK1}"    "$(jfield "$J1" path)"
eq "U1 enabled is true"          "true"           "$(jfield "$J1" enabled)"
eq "U1 filter_mode is global"    "global"         "$(jfield "$J1" filter_mode)"
eq "U1 note stored"              "Личный телефон" "$(jfield "$J1" note)"
matches "U1 created_at ISO-8601 UTC" '^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z$' "$(jfield "$J1" created_at)"

# Duplicate Cyrillic names deduplicate with -2, -3.
U2=$(users_add "iPhone Виталий" "on" "Второй")
U3=$(users_add "iPhone Виталий" "off")
eq "U2 deduplicated slug -2" "iphone-vitaliy-2" "$(jfield "$(users_get_json "$U2")" slug)"
eq "U3 deduplicated slug -3" "iphone-vitaliy-3" "$(jfield "$(users_get_json "$U3")" slug)"

# Complex Cyrillic, emoji fallback, long 60-char Cyrillic truncation + dedup, control-char stripping.
U_CYR=$(users_add $'  Подъезд №1 \t/\n Щукино\r  ')
J_CYR=$(users_get_json "$U_CYR")
eq "control chars/tabs/newlines stripped from name" "Подъезд №1 / Щукино" "$(jfield "$J_CYR" name)"
eq "complex Cyrillic slug" "podezd-1-shchukino" "$(jfield "$J_CYR" slug)"
matches "complex slug fits DNS label regex" '^[a-z0-9]([a-z0-9-]{0,30}[a-z0-9])?$' "$(jfield "$J_CYR" slug)"

U_EMOJI=$(users_add "📱🔥")
eq "emoji-only name falls back to user-<shortid>" "user-${U_EMOJI#u_}" "$(jfield "$(users_get_json "$U_EMOJI")" slug)"

LONG_RU="Александра Константиновна Роутер Квартира Родителей На Даче"
U_LONG1=$(users_add "$LONG_RU")
U_LONG2=$(users_add "$LONG_RU")
SLUG_L1=$(jfield "$(users_get_json "$U_LONG1")" slug)
SLUG_L2=$(jfield "$(users_get_json "$U_LONG2")" slug)
matches "long Cyrillic slug 1 <= 32 chars valid label" '^[a-z0-9]([a-z0-9-]{0,30}[a-z0-9])?$' "$SLUG_L1"
matches "long Cyrillic slug 2 deduped <= 32 chars valid label" '^[a-z0-9]([a-z0-9-]{0,30}[a-z0-9])?$' "$SLUG_L2"
if [ "$SLUG_L1" != "$SLUG_L2" ]; then ok "long colliding slugs are unique"; else bad "long colliding slugs unique" "distinct" "$SLUG_L1"; fi

# Input validation failures for name, filter_mode, note.
fails "rejects empty name"              users_add ""
fails "rejects whitespace/ctrl name"    users_add $' \t\n '
fails "rejects >64 char name"           users_add "$(python3 -c 'print("А" * 65)')"
fails "rejects invalid filter_mode"     users_add "Alice" "strict"
fails "rejects >160 char note"          users_add "Alice" "global" "$(python3 -c 'print("n" * 161)')"

# ═══════════════════════════════════════════════════════════════════════
section "token validation & GODNS_USER_TOKEN env-only security"
# ═══════════════════════════════════════════════════════════════════════
# Custom valid token via GODNS_USER_TOKEN env var.
U_CUSTOM=$(GODNS_USER_TOKEN="My_Custom-Tok_2026" users_add "Custom User")
eq "custom env token stored" "My_Custom-Tok_2026" "$(jfield "$(users_get_json "$U_CUSTOM")" token)"
eq "custom env path stored"  "dns/My_Custom-Tok_2026" "$(jfield "$(users_get_json "$U_CUSTOM")" path)"

# Token validation rejections.
fails "rejects token < 8 chars (7 chars)"   env GODNS_USER_TOKEN="1234567" users_add "ShortTok"
fails "rejects token > 48 chars (49 chars)" env GODNS_USER_TOKEN="$(python3 -c 'print("a" * 49)')" users_add "LongTok"
fails "rejects token with slash"            env GODNS_USER_TOKEN="bad/token123" users_add "BadSlash"
fails "rejects token with space"            env GODNS_USER_TOKEN="bad token123" users_add "BadSpace"
fails "rejects token with Cyrillic"         env GODNS_USER_TOKEN="токен12345" users_add "BadCyr"
fails "rejects token colliding with another user" env GODNS_USER_TOKEN="My_Custom-Tok_2026" users_add "DupTok"

# Collision with root doh_path (both bare secret and dns/<secret>).
fails "rejects token equal to bare root doh_path" env GODNS_USER_TOKEN="AdminRootSecret99" users_add "RootCollide1"
config_set doh_path "dns/RootDnsPathTok1"
fails "rejects dns/<token> equal to root doh_path" env GODNS_USER_TOKEN="RootDnsPathTok1" users_add "RootCollide2"
config_set doh_path "/dns/RootDnsPathTok2"
fails "rejects dns/<token> equal to /dns/... root doh_path" env GODNS_USER_TOKEN="RootDnsPathTok2" users_add "RootCollide3"
config_set doh_path "AdminRootSecret99"

# Verify token MUST be passed via GODNS_USER_TOKEN env, NEVER argv!
fails "users_add rejects 4th positional argv token" users_add "ArgvAttempt" "global" "note" "ArgvSecretToken1"
fails "users_rotate_token rejects 2nd positional argv token" users_rotate_token "$U_CUSTOM" "ArgvSecretToken2"

# Prove python3 subprocess argv never contains GODNS_USER_TOKEN value.
PY_ARGV_LOG="${TEST_DIR}/py_argv.log"
REAL_PY="$(command -v python3)"
(
    python3() {
        printf '%s\n' "$@" >> "$PY_ARGV_LOG"
        "$REAL_PY" "$@"
    }
    GODNS_USER_TOKEN="UltraSecretEnvTok88" users_add "EnvProbe" >/dev/null
    GODNS_USER_TOKEN="UltraSecretRotTok99" users_rotate_token "$U_CUSTOM" >/dev/null
)
if grep -q 'UltraSecret' "$PY_ARGV_LOG" 2>/dev/null; then
    bad "GODNS_USER_TOKEN never appears in python3 argv" "absent from argv" "$(cat "$PY_ARGV_LOG")"
else
    ok "GODNS_USER_TOKEN passed via environment only (absent from python3 argv)"
fi

# ═══════════════════════════════════════════════════════════════════════
section "users_doh_url (:443 vs :4443) and users_dot_host (wildcard cert)"
# ═══════════════════════════════════════════════════════════════════════
config_set domain "dns.example.com"
config_set doh_port "443"
eq "users_doh_url omits :443 on port 443" \
   "https://dns.example.com/dns/${TOK1}" "$(users_doh_url "$U1")"
eq "users_get_json doh_url omits :443" \
   "https://dns.example.com/dns/${TOK1}" "$(jfield "$(users_get_json "$U1")" doh_url)"

config_set doh_port "4443"
eq "users_doh_url includes :4443 on non-443 port" \
   "https://dns.example.com:4443/dns/${TOK1}" "$(users_doh_url "$U1")"
eq "users_get_json doh_url includes :4443" \
   "https://dns.example.com:4443/dns/${TOK1}" "$(jfield "$(users_get_json "$U1")" doh_url)"

# Empty domain -> doh_url fails cleanly and JSON has "".
config_set domain ""
fails "users_doh_url fails when domain is empty" users_doh_url "$U1"
eq "users_get_json doh_url empty when domain unset" "" "$(jfield "$(users_get_json "$U1")" doh_url)"
config_set domain "dns.example.com"
config_set doh_port "443"

# Wildcard vs non-wildcard certificate for users_dot_host.
if command -v openssl >/dev/null 2>&1; then
    SINGLE_CERT="${TEST_DIR}/single.pem"
    SINGLE_KEY="${TEST_DIR}/single.key"
    WILD_CERT="${TEST_DIR}/wild.pem"
    WILD_KEY="${TEST_DIR}/wild.key"

    openssl req -x509 -newkey rsa:2048 -nodes -days 30 \
        -subj "/CN=dns.example.com" \
        -addext "subjectAltName=DNS:dns.example.com" \
        -keyout "$SINGLE_KEY" -out "$SINGLE_CERT" >/dev/null 2>&1

    openssl req -x509 -newkey rsa:2048 -nodes -days 30 \
        -subj "/CN=dns.example.com" \
        -addext "subjectAltName=DNS:dns.example.com,DNS:*.dns.example.com" \
        -keyout "$WILD_KEY" -out "$WILD_CERT" >/dev/null 2>&1

    config_set cert_path "$WILD_CERT"
    config_set dot_enabled "no"
    fails "users_dot_host fails when dot_enabled=no" users_dot_host "$U1"
    eq "JSON dot_host empty when dot_enabled=no" "" "$(jfield "$(users_get_json "$U1")" dot_host)"

    config_set dot_enabled "yes"
    config_set cert_path "$SINGLE_CERT"
    fails "users_dot_host fails on non-wildcard cert" users_dot_host "$U1"
    eq "JSON dot_host empty on non-wildcard cert" "" "$(jfield "$(users_get_json "$U1")" dot_host)"

    config_set cert_path "$WILD_CERT"
    eq "users_dot_host returns <slug>.<domain> on wildcard cert" \
       "iphone-vitaliy.dns.example.com" "$(users_dot_host "$U1")"
    eq "JSON dot_host populated on wildcard cert" \
       "iphone-vitaliy.dns.example.com" "$(jfield "$(users_get_json "$U1")" dot_host)"
fi

# ═══════════════════════════════════════════════════════════════════════
section "mutations, users_sha256 drift tracking, TSV output, concurrency"
# ═══════════════════════════════════════════════════════════════════════
SHA_BEFORE=$(users_sha256)

# Changing only note does NOT change routing fields -> users_sha256 unchanged.
succeeds "users_update note-only" users_update "$U1" "iPhone Виталий" "global" "Обновлённая заметка"
eq "note updated" "Обновлённая заметка" "$(jfield "$(users_get_json "$U1")" note)"
eq "users_sha256 unchanged on note-only edit" "$SHA_BEFORE" "$(users_sha256)"

# Renaming user changes slug -> users_sha256 changes.
succeeds "users_update rename" users_update "$U1" "Роутер Дача" "on" "Keenetic"
J1_UPD=$(users_get_json "$U1")
eq "renamed user slug updated"        "router-dacha" "$(jfield "$J1_UPD" slug)"
eq "renamed user filter_mode updated" "on"           "$(jfield "$J1_UPD" filter_mode)"
SHA_RENAME=$(users_sha256)
if [ "$SHA_RENAME" != "$SHA_BEFORE" ]; then ok "users_sha256 changed on slug/filter_mode update"; else bad "users_sha256 changed" "new hash" "$SHA_RENAME"; fi
eq "config users_sha256 updated on rename" "$SHA_RENAME" "$(config_get users_sha256)"

# Enable / disable toggle.
TOTAL_BEFORE_PAUSE=$(users_count)
succeeds "users_set_enabled no" users_set_enabled "$U1" no
eq "enabled is false after pause" "false" "$(jfield "$(users_get_json "$U1")" enabled)"
eq "users_active_count decremented" "$((TOTAL_BEFORE_PAUSE - 1))" "$(users_active_count)"
SHA_PAUSE=$(users_sha256)
if [ "$SHA_PAUSE" != "$SHA_RENAME" ]; then ok "users_sha256 changed on disable"; else bad "users_sha256 changed on disable" "new hash" "$SHA_PAUSE"; fi
fails "users_set_enabled rejects invalid value" users_set_enabled "$U1" maybe

succeeds "users_set_enabled yes" users_set_enabled "$U1" yes
eq "users_active_count restored" "$TOTAL_BEFORE_PAUSE" "$(users_active_count)"

# Filter mode toggle.
SHA_PRE_FM=$(users_sha256)
succeeds "users_set_filter_mode off" users_set_filter_mode "$U1" off
eq "filter_mode is off" "off" "$(jfield "$(users_get_json "$U1")" filter_mode)"
if [ "$(users_sha256)" != "$SHA_PRE_FM" ]; then ok "users_sha256 changed on filter_mode"; else bad "users_sha256 changed" "new hash" "$(users_sha256)"; fi
fails "users_set_filter_mode rejects bad mode" users_set_filter_mode "$U1" blockall

# Random token rotation.
OLD_TOK=$(jfield "$(users_get_json "$U1")" token)
SHA_PRE_ROT=$(users_sha256)
succeeds "users_rotate_token random" users_rotate_token "$U1"
NEW_TOK=$(jfield "$(users_get_json "$U1")" token)
matches "rotated token is 16 alnum" '^[A-Za-z0-9]{16}$' "$NEW_TOK"
if [ "$NEW_TOK" != "$OLD_TOK" ]; then ok "rotated token differs from old token"; else bad "rotated token differs" "!=$OLD_TOK" "$NEW_TOK"; fi
eq "rotated path updated" "dns/${NEW_TOK}" "$(jfield "$(users_get_json "$U1")" path)"
if [ "$(users_sha256)" != "$SHA_PRE_ROT" ]; then ok "users_sha256 changed on token rotation"; else bad "users_sha256 changed" "new hash" "$(users_sha256)"; fi
fails "rotate rejects collision with another user's token" env GODNS_USER_TOKEN="UltraSecretRotTok99" users_rotate_token "$U1"

# Unknown / malformed IDs fail cleanly.
fails "users_get_json rejects unknown id"      users_get_json "u_00000000"
fails "users_get_json rejects malformed id"    users_get_json "bad_id"
fails "users_update rejects unknown id"        users_update "u_00000000" "Ghost"
fails "users_remove rejects unknown id"        users_remove "u_00000000"

# users_list_tsv format: 7 columns (id, name, slug, path, enabled, filter_mode, created_at).
TSV_LINE=$(users_list_tsv | awk -F'\t' -v id="$U1" '$1 == id { print }')
TSV_COLS=$(printf '%s\n' "$TSV_LINE" | awk -F'\t' '{ print NF }')
eq "users_list_tsv has 7 tab-separated columns" "7" "$TSV_COLS"
eq "users_list_tsv col 2 is name"        "Роутер Дача"  "$(printf '%s' "$TSV_LINE" | cut -f2)"
eq "users_list_tsv col 3 is slug"        "router-dacha" "$(printf '%s' "$TSV_LINE" | cut -f3)"
eq "users_list_tsv col 4 is path"        "dns/${NEW_TOK}" "$(printf '%s' "$TSV_LINE" | cut -f4)"
eq "users_list_tsv col 5 is enabled"     "true"         "$(printf '%s' "$TSV_LINE" | cut -f5)"
eq "users_list_tsv col 6 is filter_mode" "off"          "$(printf '%s' "$TSV_LINE" | cut -f6)"

# Concurrent writers test (fcntl.flock protection).
BEFORE_PAR=$(users_count)
for _i in 1 2 3 4 5 6 7 8 9 10; do
    users_add "Parallel ${_i}" >/dev/null &
done
wait
eq "all 10 parallel users_add writers survived" "$((BEFORE_PAR + 10))" "$(users_count)"
eq "config users_sha256 matches store after parallel race" "$(users_sha256)" "$(config_get users_sha256)"

# ═══════════════════════════════════════════════════════════════════════
section "per-user & global-blocked stats: restarts, windows, series, purge"
# ═══════════════════════════════════════════════════════════════════════
T0=1700000400  # Exact multiple of 3600? 1700000400 = 472222 * 3600 + 1200

# 1. Baseline slice at T0: establishes counter baseline without fabricating traffic.
godns_user_stats_ingest <<EOF
$T0 MARK_A _global 0 100
$T0 MARK_A _admin 500 50
$T0 MARK_A _dot 200 10
$T0 MARK_A $U1 100 20
$T0 MARK_A $U2 50 5
EOF

eq "user_stats.tsv permissions are 0640" "640" "$(file_mode "$GODNS_USER_STATS_FILE")"
GODNS_STATS_NOW=$((T0 + 10))
ST_BASE=$(godns_user_stats_json)
eq "baseline queries_1h is 0"    "0" "$(jfield "$ST_BASE" "${U1}.queries_1h")"
eq "baseline queries_total is 0" "0" "$(jfield "$ST_BASE" "${U1}.queries_total")"
eq "baseline last_seen is 0"     "0" "$(jfield "$ST_BASE" "${U1}.last_seen")"

# 2. Second slice (+60s, same svcmark MARK_A): U1 has +40 q / +6 b, U2 has +0 q / +0 b.
T1=$((T0 + 60))
godns_user_stats_ingest <<EOF
$T1 MARK_A _global 0 112
$T1 MARK_A _admin 525 56
$T1 MARK_A _dot 205 10
$T1 MARK_A $U1 140 26
$T1 MARK_A $U2 50 5
EOF

GODNS_STATS_NOW=$((T1 + 5))
ST1=$(godns_user_stats_json)
eq "U1 queries_1h after +60s"    "40"  "$(jfield "$ST1" "${U1}.queries_1h")"
eq "U1 blocked_1h after +60s"    "6"   "$(jfield "$ST1" "${U1}.blocked_1h")"
eq "U1 last_seen updated to T1"  "$T1" "$(jfield "$ST1" "${U1}.last_seen")"
eq "U2 last_seen stays 0 on 0 dq" "0"  "$(jfield "$ST1" "${U2}.last_seen")"
eq "_global blocked_1h tracked"  "12"  "$(jfield "$ST1" "_global.blocked_1h")"
eq "_admin queries_1h tracked"   "25"  "$(jfield "$ST1" "_admin.queries_1h")"
eq "_dot queries_1h tracked"     "5"   "$(jfield "$ST1" "_dot.queries_1h")"

# 3. Trap 1: service restart (svcmark changes MARK_A -> MARK_B, counters reset below previous!).
T2=$((T0 + 120))
godns_user_stats_ingest <<EOF
$T2 MARK_B _global 0 5
$T2 MARK_B _admin 10 1
$T2 MARK_B _dot 3 0
$T2 MARK_B $U1 25 4
$T2 MARK_B $U2 12 0
EOF

GODNS_STATS_NOW=$((T2 + 5))
ST2=$(godns_user_stats_json)
eq "U1 restart delta added (+25 -> 65), never negative" "65"  "$(jfield "$ST2" "${U1}.queries_1h")"
eq "U1 restart blocked added (+4 -> 10)"                "10"  "$(jfield "$ST2" "${U1}.blocked_1h")"
eq "U1 last_seen advanced to T2"                        "$T2" "$(jfield "$ST2" "${U1}.last_seen")"
eq "U2 queries_1h across restart is 12"                 "12"  "$(jfield "$ST2" "${U2}.queries_1h")"
eq "U2 last_seen set to T2"                             "$T2" "$(jfield "$ST2" "${U2}.last_seen")"
eq "_global blocked across restart (12 + 5 = 17)"       "17"  "$(jfield "$ST2" "_global.blocked_1h")"

# 4. Idle tick (+180s, 0 new queries for U1): last_seen MUST NOT advance!
T3=$((T0 + 180))
godns_user_stats_ingest <<EOF
$T3 MARK_B $U1 25 4
EOF
GODNS_STATS_NOW=$((T3 + 5))
eq "U1 last_seen unchanged when delta_queries == 0" "$T2" "$(jfield "$(godns_user_stats_json)" "${U1}.last_seen")"

# 5. Window aging: 1h -> 24h -> 7d -> lifetime total + 24h series & sparkline.
# Advance +3 hours: T0..T3 traffic leaves 1h window, stays in 24h & 7d.
T_3H=$((T0 + 3 * 3600))
godns_user_stats_ingest <<EOF
$T_3H MARK_B $U1 55 9
EOF
GODNS_STATS_NOW=$((T_3H + 5))
ST_3H=$(godns_user_stats_json)
eq "after 3h: queries_1h has only new +30"         "30" "$(jfield "$ST_3H" "${U1}.queries_1h")"
eq "after 3h: blocked_1h has only new +5"          "5"  "$(jfield "$ST_3H" "${U1}.blocked_1h")"
eq "after 3h: queries_24h has 65 + 30 = 95"        "95" "$(jfield "$ST_3H" "${U1}.queries_24h")"
eq "after 3h: blocked_24h has 10 + 5 = 15"         "15" "$(jfield "$ST_3H" "${U1}.blocked_24h")"
eq "after 3h: queries_7d is 95"                    "95" "$(jfield "$ST_3H" "${U1}.queries_7d")"
eq "after 3h: queries_total is 95"                 "95" "$(jfield "$ST_3H" "${U1}.queries_total")"

# Verify 24h series (24 integers summing to 95) and 24-char spark_24h.
SERIES_LEN=$(python3 -c 'import json,sys; d=json.loads(sys.argv[1]); s=d[sys.argv[2]]["series_24h"]; print(len(s))' "$ST_3H" "$U1")
SERIES_SUM=$(python3 -c 'import json,sys; d=json.loads(sys.argv[1]); s=d[sys.argv[2]]["series_24h"]; print(sum(s))' "$ST_3H" "$U1")
SPARK_LEN=$(python3 -c 'import json,sys; d=json.loads(sys.argv[1]); s=d[sys.argv[2]]["spark_24h"]; print(len(s))' "$ST_3H" "$U1")
eq "series_24h has 24 hourly points"   "24" "$SERIES_LEN"
eq "series_24h sum matches 24h traffic" "95" "$SERIES_SUM"
eq "spark_24h has 24 characters"       "24" "$SPARK_LEN"

# Advance to +2 days: traffic from day 0 leaves 24h window, stays in 7d & total.
T_2D=$((T0 + 2 * 86400))
godns_user_stats_ingest <<EOF
$T_2D MARK_B $U1 65 11
EOF
GODNS_STATS_NOW=$((T_2D + 5))
ST_2D=$(godns_user_stats_json)
eq "after 2d: queries_1h is +10"           "10"  "$(jfield "$ST_2D" "${U1}.queries_1h")"
eq "after 2d: queries_24h is +10"          "10"  "$(jfield "$ST_2D" "${U1}.queries_24h")"
eq "after 2d: queries_7d is 95 + 10 = 105" "105" "$(jfield "$ST_2D" "${U1}.queries_7d")"
eq "after 2d: queries_total is 105"        "105" "$(jfield "$ST_2D" "${U1}.queries_total")"

# Advance to +8 days: day 0 traffic (>7d old) pruned from 7d, day 2 (+10) stays in 7d, lifetime total keeps all!
T_8D=$((T0 + 8 * 86400))
godns_user_stats_ingest <<EOF
$T_8D MARK_B $U1 70 12
EOF
GODNS_STATS_NOW=$((T_8D + 5))
ST_8D=$(godns_user_stats_json)
eq "after 8d: queries_1h is +5"                 "5"   "$(jfield "$ST_8D" "${U1}.queries_1h")"
eq "after 8d: queries_24h is +5"                "5"   "$(jfield "$ST_8D" "${U1}.queries_24h")"
eq "after 8d: queries_7d has day2+day8 (10+5)"  "15"  "$(jfield "$ST_8D" "${U1}.queries_7d")"
eq "after 8d: queries_total keeps lifetime 110" "110" "$(jfield "$ST_8D" "${U1}.queries_total")"
eq "after 8d: blocked_total keeps lifetime 18"  "18"  "$(jfield "$ST_8D" "${U1}.blocked_total")"

# Check TSV report output & merged stats in users_get_json / users_list_json.
TSV_UST=$(godns_user_stats_tsv | awk -F'\t' -v k="$U1" '$1 == k { print }')
eq "godns_user_stats_tsv has 12 columns" "12" "$(printf '%s\n' "$TSV_UST" | awk -F'\t' '{ print NF }')"
eq "godns_user_stats_tsv queries_total" "110" "$(printf '%s' "$TSV_UST" | cut -f5)"

MERGED_U1=$(users_get_json "$U1")
eq "users_get_json merges queries_total top-level" "110"   "$(jfield "$MERGED_U1" queries_total)"
eq "users_get_json merges stats.queries_7d"        "15"    "$(jfield "$MERGED_U1" stats.queries_7d)"
eq "users_get_json merges last_seen"               "$T_8D" "$(jfield "$MERGED_U1" last_seen)"

LIST_JSON=$(users_list_json)
LIST_U1_TOT=$(python3 -c '
import json, sys
arr = json.loads(sys.argv[1])
u = [x for x in arr if x["id"] == sys.argv[2]][0]
print(u["queries_total"])
' "$LIST_JSON" "$U1")
eq "users_list_json merges per-user stats" "110" "$LIST_U1_TOT"

# 6. Bounded file size stress test: 50 users over 9 days of hourly + last-2h minute samples (<50 KB).
BOUND_FILE="${TEST_DIR}/bounded_user_stats.tsv"
python3 - "$BOUND_FILE" <<'PY'
import subprocess, sys
path = sys.argv[1]
t0 = 1700000000
lines = []
keys = ["_global", "_admin", "_dot"] + ["u_%08x" % i for i in range(1, 51)]
q = dict((k, 0) for k in keys)
b = dict((k, 0) for k in keys)
# 9 days of hourly samples (216 hours) + 120 1-minute samples at the tail
for h in range(216):
    ts = t0 + h * 3600
    for idx, k in enumerate(keys):
        q[k] += (h + idx) % 17 + 1
        b[k] += (h + idx) % 3
        lines.append("%d M1 %s %d %d" % (ts, k, q[k], b[k]))
base_tail = t0 + 216 * 3600
for m in range(1, 121):
    ts = base_tail + m * 60
    for idx, k in enumerate(keys):
        q[k] += (m + idx) % 5
        b[k] += m % 2
        lines.append("%d M1 %s %d %d" % (ts, k, q[k], b[k]))
proc = subprocess.run(
    [sys.executable, "lib/stats.py", "user-ingest", path],
    input="\n".join(lines) + "\n",
    text=True,
    check=True,
)
PY
BOUND_BYTES=$(wc -c < "$BOUND_FILE" | tr -d ' ')
if [ "$BOUND_BYTES" -lt 51200 ]; then
    ok "bounded user_stats.tsv size after 9d x 53 keys < 50 KB (${BOUND_BYTES} bytes)"
else
    bad "bounded user_stats.tsv size < 50 KB" "< 51200 bytes" "${BOUND_BYTES} bytes"
fi

# 7. godns_stats_sample integration test with stubbed engine snapshots.
SAMPLE_T=$((T_8D + 120))
GODNS_STATS_NOW="$SAMPLE_T"
(
    engine_dispatch() { return 0; }
    engine_loaded() { return 0; }
    engine_stats_snapshot() { printf 'MARK_B 1000 300 2\n'; }
    engine_user_stats_snapshot() {
        printf '_global 0 20\n'
        printf '_admin 600 8\n'
        printf '%s 95 16\n' "$U1"
    }
    godns_stats_sample
)
eq "godns_stats_sample ingested U1 delta (+25 -> 135 total)" \
   "135" "$(jfield "$(godns_user_stats_json)" "${U1}.queries_total")"

# 8. users_remove purges user from both users.json and user_stats.tsv!
COUNT_PRE_DEL=$(users_count)
SHA_PRE_DEL=$(users_sha256)
succeeds "users_remove deletes U1" users_remove "$U1"
eq "users_count decremented after remove" "$((COUNT_PRE_DEL - 1))" "$(users_count)"
fails "users_get_json fails for removed U1" users_get_json "$U1"
if [ "$(users_sha256)" != "$SHA_PRE_DEL" ]; then ok "users_sha256 updated on remove"; else bad "users_sha256 updated on remove" "new hash" "$(users_sha256)"; fi
IN_STATS=$(python3 -c 'import json,sys; d=json.loads(sys.argv[1]); print("yes" if sys.argv[2] in d else "no")' "$(godns_user_stats_json)" "$U1")
eq "users_remove purged U1 from user_stats.tsv" "no" "$IN_STATS"
IN_STATS_U2=$(python3 -c 'import json,sys; d=json.loads(sys.argv[1]); print("yes" if sys.argv[2] in d else "no")' "$(godns_user_stats_json)" "$U2")
eq "other users remain in user_stats.tsv after purge" "yes" "$IN_STATS_U2"

# 9. Wave 2: queries_24h matches sum(series_24h) across hour boundaries (zero 1h skew).
SKEW_FILE="${TEST_DIR}/skew_user_stats.tsv"
SKEW_OK=$(python3 - "$SKEW_FILE" "${SCRIPT_DIR}/lib/stats.py" <<'PY'
import json, subprocess, sys
path, script = sys.argv[1], sys.argv[2]
# Pick now = exact_hour + 1800s (30m into current hour).
# Put +100 queries in bucket (cur_hour - 24*3600) — which overlaps now-86400
# by 30m but is OUTSIDE the 24 hourly buckets of series_24h — and +40 in cur_hour - 3600.
cur_h = 1700100000 - (1700100000 % 3600)
now = cur_h + 1800
t_old_base = cur_h - 24 * 3600
t_old = t_old_base + 100
t_mid = cur_h - 3600 + 100
t_now = now - 60
payload = "\n".join([
    f"{t_old_base} M u_deadbeef 10 1",
    f"{t_old} M u_deadbeef 110 11",
    f"{t_mid} M u_deadbeef 150 15",
    f"{t_now} M u_deadbeef 165 17",
]) + "\n"
subprocess.run([sys.executable, script, "user-ingest", path], input=payload, text=True, check=True)
out = subprocess.run([sys.executable, script, "user-report", path, "--json", "--now", str(now)], capture_output=True, text=True, check=True).stdout
d = json.loads(out)["u_deadbeef"]
print("OK" if d["queries_24h"] == sum(d["series_24h"]) == 55 else f"BAD q24={d['queries_24h']} sum={sum(d['series_24h'])}")
PY
)
eq "Wave 2: queries_24h equals sum(series_24h) across hour boundary" "OK" "$SKEW_OK"

unset GODNS_STATS_NOW

# ═══════════════════════════════════════════════════════════════════════
section "v1.3.0 Finding #4b: personal /dns/<token> URLs in cert_mode=ip (IPv4 & IPv6)"
# ═══════════════════════════════════════════════════════════════════════
_IPU_RES=$(
    export GODNS_CONFIG="${TEST_DIR}/ip_users_config.json"
    export GODNS_USERS_FILE="${TEST_DIR}/etc/ip_users.json"
    printf '{"domain":"","cert_mode":"ip","cert_host":"203.0.113.55","doh_port":"443","doh_path":"RootSec","dot_enabled":"yes"}\n' > "$GODNS_CONFIG"
    GODNS_USER_TOKEN="IpUserTok1234567" users_add "IP Phone" "global" >/dev/null 2>&1 || exit 1
    uid=$(users_list_tsv | awk -F'\t' 'NR==1{print $1}')
    u1=$(users_doh_url "$uid")
    [ "$u1" = "https://203.0.113.55/dns/IpUserTok1234567" ] || { echo "BAD_V4_443:$u1"; exit 0; }
    if users_dot_host "$uid" >/dev/null 2>&1; then echo "BAD_DOT_HOST_IN_IP_MODE"; exit 0; fi
    j1=$(users_get_json "$uid")
    python3 -c '
import json, sys
d = json.loads(sys.argv[1])
assert d["doh_url"] == "https://203.0.113.55/dns/IpUserTok1234567", d
assert d["dot_host"] == "", d
' "$j1" || { echo "BAD_JSON_V4:$j1"; exit 0; }
    config_set doh_port "8443" >/dev/null
    u2=$(users_doh_url "$uid")
    [ "$u2" = "https://203.0.113.55:8443/dns/IpUserTok1234567" ] || { echo "BAD_V4_8443:$u2"; exit 0; }
    config_set cert_host "2001:db8::55" >/dev/null
    config_set doh_port "443" >/dev/null
    u3=$(users_doh_url "$uid")
    [ "$u3" = "https://[2001:db8::55]/dns/IpUserTok1234567" ] || { echo "BAD_V6_443:$u3"; exit 0; }
    jl=$(users_list_json)
    python3 -c '
import json, sys
arr = json.loads(sys.argv[1])
assert len(arr) == 1 and arr[0]["doh_url"] == "https://[2001:db8::55]/dns/IpUserTok1234567" and arr[0]["dot_host"] == "", arr
' "$jl" || { echo "BAD_LIST_V6:$jl"; exit 0; }
    echo "OK"
)
eq "Finding #4b: users_doh_url/get_json/list_json support cert_mode=ip (IPv4 & bracketed IPv6, dot_host empty)" "OK" "$_IPU_RES"

# Verify zero real system calls leaked outside stubs.
eq "no real systemd calls were needed during unit tests" "" "$(grep -v '^$' "$SYS_CALLS" || true)"

# ═══════════════════════════════════════════════════════════════════════
printf "\n────────────────────────────────────────────────────────────\n"
if [ "$FAIL" -eq 0 ]; then
    printf "  \033[0;32m✓ all %d checks passed\033[0m\n\n" "$PASS"
    exit 0
fi
printf "  \033[0;31m✗ %d failed\033[0m, %d passed\n\n" "$FAIL" "$PASS"
exit 1
