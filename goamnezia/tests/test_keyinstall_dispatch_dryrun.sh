#!/usr/bin/env bash
# ══════════════════════════════════════════════════════════════════════════════
# goAmnezia pro — вызов ga_key_main из main() (регрессия порта на монорепозиторий).
#
# Запуск: bash tests/test_keyinstall_dispatch_dryrun.sh
# Ничего вне $TMP не пишем: GOAMNEZIA_DRY_RUN=1, свои каталоги и журналы.
#
# Коммит d6ed124 перенёс `done` цикла разбора аргументов НИЖЕ блока key-install.
# Из-за `break` в первом `case` блок стал мёртвым: goInstaller получал пустой
# stdout вместо строки К9.1, prodres отвечал «invalid -», установка ноды —
# E_INSTALL_FAILED. В original (goamnezia_pro --test/--main) `done` стоит сразу
# после `break ;; esac`, и ga_key_main вызывается до общего пути моста.
# ══════════════════════════════════════════════════════════════════════════════
set -uo pipefail

ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
TMP=$(mktemp -d "${TMPDIR:-/tmp}/goamnezia-keyinstall.XXXXXX") || exit 2
trap 'rm -rf "$TMP"' EXIT

pass=0; fail=0
ok()  { pass=$((pass + 1)); printf '  ✓ %s\n' "$1"; }
bad() { fail=$((fail + 1)); printf '  ✗ %s\n' "$1"; [ -n "${2:-}" ] && printf '      %s\n' "$2" | head -c 900; }
check() { if eval "$2" >/dev/null 2>&1; then ok "$1"; else bad "$1" "${3:-}"; fi; }
section() { printf '\n── %s\n' "$1"; }

section 'Синтаксис скриптов пути key-install'
for f in install.sh bootstrap.sh lib/common.sh lib/keyinstall.sh; do
    check "bash -n $f" "bash -n '$ROOT/$f'"
done

section 'Порядок разбора аргументов в main()'
MAIN=$(grep -n '^main() {' "$ROOT/install.sh" | head -n 1 | cut -d: -f1)
BREAK=$(awk -v s="${MAIN:-1}" 'NR>=s && /break ;; esac/ {print NR; exit}' "$ROOT/install.sh")
DONE=$(awk -v s="${BREAK:-1}" 'NR>s && /^    done$/ {print NR; exit}' "$ROOT/install.sh")
CASE=$(awk -v s="${DONE:-1}" 'NR>s && index($0, "case \"$action_name\" in") {print NR; exit}' "$ROOT/install.sh")
KEY=$(awk -v s="${CASE:-1}" 'NR>s && index($0, "ga_key_main \"$@\"") {print NR; exit}' "$ROOT/install.sh")
EXIT=$(awk -v s="${KEY:-1}" 'NR>s && NR<=s+2 && index($0, "exit $?") {print NR; exit}' "$ROOT/install.sh")
check 'цикл for закрыт до блока key-install' '[ -n "$DONE" ] && [ "$DONE" -lt "${CASE:-0}" ]' \
      "break=$BREAK done=$DONE case=$CASE"
check 'key-install вызывает ga_key_main' '[ -n "$KEY" ] && [ "$KEY" -gt "${CASE:-0}" ]' \
      "case=$CASE key=$KEY"
check 'код ga_key_main уходит наружу' '[ -n "$EXIT" ] && [ "$EXIT" -gt "${KEY:-0}" ]' \
      "key=$KEY exit=$EXIT"

section 'Ответ К9.1 даже на пустом задании'
export GOAMNEZIA_DRY_RUN=1
export GOAMNEZIA_DIR="$TMP/opt"
export GOAMNEZIA_LOCK_DIR="$TMP/run"
export GOAMNEZIA_LOG_FILE="$TMP/ga.log"
export GOAMNEZIA_AUDIT_LOG="$TMP/audit.log"
export GOAMNEZIA_SECRET_TMPDIR="$TMP/shm"
mkdir -p "$GOAMNEZIA_DIR" "$GOAMNEZIA_LOCK_DIR" "$GOAMNEZIA_SECRET_TMPDIR"
out=$(bash "$ROOT/install.sh" --action=key-install --json </dev/null 2>"$TMP/err")
last=$(printf '%s\n' "$out" | tail -n 1)
is_k91() { case "$1" in '{"contract":1,'*'"id":"goamnezia"'*'}') return 0 ;; *) return 1 ;; esac; }
has_code() { case "$1" in *'"code":"'*'"'*) return 0 ;; *) return 1 ;; esac; }
if is_k91 "$last"; then ok 'на stdout — одна строка К9.1'; else bad 'на stdout — одна строка К9.1' "$last"; fi
if has_code "$last"; then ok 'в ответе есть код'; else bad 'в ответе есть код' "$last"; fi

printf '\nИтого: %d OK, %d FAIL\n' "$pass" "$fail"
[ "$fail" -eq 0 ]
