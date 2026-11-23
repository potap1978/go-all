#!/usr/bin/env bash
# ══════════════════════════════════════════════════════════════════════════════
# goInstaller — self_install() ставит в goinstall только файл СВОЕЙ версии.
#
# Запуск: bash tests/test_self_install_exact_version.sh
# Ничего вне $TMP не пишем: мокаем gh_curl/fetch_raw, настоящих загрузок нет.
#
# Регрессия 2026-11-23: README зовёт releases/latest (был v1.2.8), а main уже
# 1.3.4. Fork-адаптация без токена качала main в /usr/local/bin/goinstall без
# сверки версии. При запуске через `bash <(curl …)` источник защиты видел
# goinstall 1.3.4, а запущенный скрипт — 1.2.8: вопрос не задавался, меню
# отвечало «нет файла скрипта версии 1.2.8».
# ══════════════════════════════════════════════════════════════════════════════
set -uo pipefail

ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
SRC="$ROOT/go-installer.sh"
TMP=$(mktemp -d "${TMPDIR:-/tmp}/goinst-self.XXXXXX") || exit 2
trap 'rm -rf "$TMP"' EXIT

pass=0; fail=0
ok()  { pass=$((pass + 1)); printf '  ✓ %s\n' "$1"; }
bad() { fail=$((fail + 1)); printf '  ✗ %s\n' "$1"; [ -n "${2:-}" ] && printf '      %s\n' "$2" | head -c 900; }
check() { if eval "$2" >/dev/null 2>&1; then ok "$1"; else bad "$1" "${3:-}"; fi; }
section() { printf '\n── %s\n' "$1"; }

# Достать функцию по имени из большого скрипта, не выполняя сам скрипт.
extract_fn() {
    awk -v fn="$1" '
        function isstart(s) { return s ~ "^" fn "\\(\\)[[:space:]]*\\{" }
        !p && isstart($0) { p = 1 }
        p {
            print
            depth += gsub(/\{/, "{")
            depth -= gsub(/\}/, "}")
            if (depth == 0) exit
        }
    ' "$SRC"
}

cat > "$TMP/harness.sh" <<'HARNESS'
#!/usr/bin/env bash
set -uo pipefail
bi()     { printf '%s' "$1"; }
ok()     { :; }
warn()   { :; }
err()    { :; }
osup_busy() { return 1; }
gh_cfg_net() { printf 'connect-timeout = 1\n'; }
self_ref_remember() { :; }
shield_self_update_note() { :; }
shield_log() { :; }

# Release-ассет: подменяем gh_curl. Нужный файл задаётся MOCK_ASSET_*.
gh_curl() {
    local out="" a
    while [ "$#" -gt 0 ]; do
        case "$1" in
            -o) out="$2"; shift 2 ;;
            --config|-w|--max-time|-H) shift 2 ;;
            *) shift ;;
        esac
    done
    [ -n "$out" ] || return 1
    case "${MOCK_ASSET_MODE:-ok}" in
        missing) rm -f "$out"; return 22 ;;
        *) printf '#!/bin/bash\nGOINST_VERSION="%s"\nshield_cli() { :; }\n' "${MOCK_ASSET_VERSION:?}" > "$out"; return 0 ;;
    esac
}

# Ветка GOINST_SELF_REF: подменяем fetch_raw и считаем вызовы.
fetch_raw() {
    local dest="${4:-}" n=0
    [ -f "${MOCK_CALL_FILE:-/dev/null}" ] && n=$(cat "${MOCK_CALL_FILE}" 2>/dev/null || echo 0)
    printf '%s' "$((n + 1))" > "${MOCK_CALL_FILE:-/dev/null}" 2>/dev/null || true
    case "${MOCK_RAW_MODE:-ok}" in
        missing) rm -f "$dest"; return 1 ;;
        *) printf '#!/bin/bash\nGOINST_VERSION="%s"\nshield_cli() { :; }\n' "${MOCK_RAW_VERSION:?}" > "$dest"; return 0 ;;
    esac
}

_self_put() {
    mkdir -p "$(dirname "$GOINST_BIN")" || return 1
    cp -f "$1" "$GOINST_BIN" || return 1
    chmod 755 "$GOINST_BIN" || return 1
    [ -n "${GOINST_BIN_ALIAS:-}" ] && ln -sf "$GOINST_BIN" "$GOINST_BIN_ALIAS" 2>/dev/null || true
    return 0
}
HARNESS

for fn in looks_like_script ver_extract self_fix_hint _self_valid_exact \
          _self_fetch_exact _self_put self_install; do
    extract_fn "$fn" >> "$TMP/harness.sh" || exit 2
done

write_script() {  # write_script <путь> <версия>
    printf '#!/bin/bash\nGOINST_VERSION="%s"\nshield_cli() { :; }\n' "$2" > "$1"
    chmod 755 "$1"
}
installed_version() { sed -n 's/^GOINST_VERSION="\(.*\)"/\1/p' "$GOINST_BIN" 2>/dev/null | head -1; }
fetch_calls() { cat "$TMP/calls" 2>/dev/null || echo 0; }

# run_case <имя> <версия запущенного> <версия в goinstall до запуска> <$0>
run_case() {
    local name="$1" run_ver="$2" pre_ver="$3" arg0="$4"
    rm -rf "$TMP/bin" "$TMP/calls"; mkdir -p "$TMP/bin"
    GOINST_BIN="$TMP/bin/goinstall"
    GOINST_BIN_ALIAS="$TMP/bin/go-installer"
    GOINST_VERSION="$run_ver"
    GOINST_SELF_REPO="potap1978/go-all"
    GOINST_SELF_REF="main"
    GOINST_SELF_PATH="$arg0"
    TMPDIR="$TMP"
    TOKEN=""
    SELF_REF_HIT=""; SELF_REF_MANY=""
    MOCK_CALL_FILE="$TMP/calls"
    export GOINST_BIN GOINST_BIN_ALIAS GOINST_VERSION GOINST_SELF_REPO GOINST_SELF_REF \
           GOINST_SELF_PATH TMPDIR TOKEN SELF_REF_HIT SELF_REF_MANY MOCK_CALL_FILE \
           MOCK_ASSET_MODE MOCK_ASSET_VERSION MOCK_RAW_MODE MOCK_RAW_VERSION
    [ -n "$pre_ver" ] && write_script "$GOINST_BIN" "$pre_ver"
    bash -c '. "$1"; self_install' "$arg0" "$TMP/harness.sh" >/dev/null 2>"$TMP/err"
    CASE_RC=$?
}

section 'Синтаксис и наличие новой проверки версии'
check 'bash -n go-installer.sh' "bash -n '$SRC'"
check '_self_fetch_exact определена' "grep -q '^_self_fetch_exact()' '$SRC'"
NOTOKEN_LINE=$(grep -n 'if \[ -z "\$TOKEN" \]; then' "$SRC" | head -1 | cut -d: -f1)
check 'ветка без токена зовёт _self_fetch_exact' \
      "awk -v s='${NOTOKEN_LINE:-0}' 'NR>=s && NR<=s+15 && /self_fetch_exact/{f=1} END{exit !f}' '$SRC'"

section 'Stale release asset v1.2.8 + main 1.3.4'
MOCK_ASSET_MODE=ok   MOCK_ASSET_VERSION=1.2.8
MOCK_RAW_MODE=ok     MOCK_RAW_VERSION=1.3.4
run_case stale 1.2.8 1.3.4 /dev/fd/63
check 'в goinstall легла версия запущенного скрипта' '[ "$(installed_version)" = 1.2.8 ]' "got=$(installed_version)"
check 'чужая ветка main не скачивалась' '[ "$(fetch_calls)" = 0 ]' "calls=$(fetch_calls)"
check 'источник таймера shield_cli() на месте' "grep -q '^shield_cli()' '$GOINST_BIN'"

section 'Нет ассета, но main той же версии'
MOCK_ASSET_MODE=missing MOCK_ASSET_VERSION=""
MOCK_RAW_MODE=ok        MOCK_RAW_VERSION=1.3.4
run_case rawmatch 1.3.4 1.2.8 /dev/fd/63
check 'goinstall обновлён до версии скрипта' '[ "$(installed_version)" = 1.3.4 ]' "got=$(installed_version)"
check 'fallback на ветку сработал один раз' '[ "$(fetch_calls)" = 1 ]' "calls=$(fetch_calls)"

section 'Оба источника другой версии — goinstall не трогаем'
MOCK_ASSET_MODE=ok MOCK_ASSET_VERSION=1.4.0
MOCK_RAW_MODE=ok   MOCK_RAW_VERSION=1.4.0
run_case mismatch 1.3.4 1.3.4 /dev/fd/63
check 'прежняя версия осталась' '[ "$(installed_version)" = 1.3.4 ]' "got=$(installed_version)"
check 'self_install завершился без ошибки' '[ "$CASE_RC" -eq 0 ]' "rc=$CASE_RC"

section 'Запуск из файла по-прежнему использует файл, не сеть'
write_script "$TMP/launched.sh" 1.3.4
MOCK_ASSET_MODE=ok MOCK_ASSET_VERSION=1.4.0
MOCK_RAW_MODE=ok   MOCK_RAW_VERSION=1.4.0
run_case file 1.3.4 1.2.8 "$TMP/launched.sh"
check 'установлен запущенный файл' '[ "$(installed_version)" = 1.3.4 ]' "got=$(installed_version)"
check 'сеть не дёргалась' '[ "$(fetch_calls)" = 0 ]' "calls=$(fetch_calls)"

printf '\nИтого: %d OK, %d FAIL\n' "$pass" "$fail"
[ "$fail" -eq 0 ]
