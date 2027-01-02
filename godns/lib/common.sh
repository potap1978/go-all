#!/bin/bash
# goDNS — Copyright (c) 2026 potap1978. All rights reserved.
#
# goDNS — Core utilities.
# Colours, logging, safety wrappers, OS gate, apt, ports, JSON config.
#
# Contract for every other lib/*.sh:
#   • All log_* write to STDERR. Never to stdout — they would poison $( ).
#   • JSON is read with python3, NOT jq: jq is absent on Ubuntu 22.04
#     standard and on every minimal cloud image, and we must read
#     goVLESS/goTelegram configs BEFORE we are allowed to apt-install.
#   • Every menu action goes through run_action.

# ── Version & paths ─────────────────────────────────────────────────────
GODNS_VERSION="1.3.15"
GODNS_SCHEMA="2"
GODNS_DIR="${GODNS_DIR:-/opt/godns}"
GODNS_ETC="${GODNS_ETC:-/etc/godns}"
GODNS_CONFIG="${GODNS_CONFIG:-${GODNS_DIR}/config.json}"
GODNS_CERT_DIR="${GODNS_CERT_DIR:-${GODNS_ETC}/cert}"
GODNS_SERVICE="dnsdist"

# Логи. Каталог СВОЙ, и это принципиально: бюджет логов (lib/logs.sh) считает
# его целиком и удаляет из него самое старое, поэтому чужих файлов там быть
# не должно. Раньше GODNS_LOG жил прямо в /var/log/godns.log и не попадал ни
# под какую ротацию вообще — переезд делает godns_logs_ensure_dir.
GODNS_LOG_DIR="${GODNS_LOG_DIR:-/var/log/godns}"
GODNS_LOG="${GODNS_LOG:-${GODNS_LOG_DIR}/godns.log}"

# Соседи, с которыми интегрируемся (ТОЛЬКО ЧТЕНИЕ).
#
# Через ${VAR:-...}, а не голым присваиванием: иначе source common.sh затирал
# бы значения, выставленные снаружи, и прогнать обнаружение сертификатов по
# фикстурам стало бы невозможно — тест молча читал бы настоящий
# /etc/letsencrypt и сообщал «ничего не найдено».
GOVLESS_CONFIG_PATH="${GOVLESS_CONFIG_PATH:-/opt/govless/config.json}"
GOTELEGRAM_CONFIG_PATH="${GOTELEGRAM_CONFIG_PATH:-/opt/gotelegram/config.json}"
GOAMNEZIA_CONFIG_PATH="${GOAMNEZIA_CONFIG_PATH:-/opt/goamnezia/config.json}"
GOKASKAD_STATE_PATH="${GOKASKAD_STATE_PATH:-/etc/kaskad/state.json}"
GOKASKAD_CONFIG_PATH="${GOKASKAD_CONFIG_PATH:-/opt/kaskad/config.env}"
TELEMT_CONFIG_PATH="${TELEMT_CONFIG_PATH:-/etc/telemt/config.toml}"
XUI_DB_PATH="${XUI_DB_PATH:-/etc/x-ui/x-ui.db}"
LE_ROOT="${LE_ROOT:-/etc/letsencrypt}"

if [ -z "${GODNS_IPMAP_PY:-}" ]; then
    if [ -n "${GODNS_LIB_DIR:-}" ] && [ -r "${GODNS_LIB_DIR}/ipmap.py" ]; then
        GODNS_IPMAP_PY="${GODNS_LIB_DIR}/ipmap.py"
    else
        GODNS_IPMAP_PY="$(cd "$(dirname "${BASH_SOURCE[0]}")" 2>/dev/null && pwd)/ipmap.py"
    fi
fi

umask 077

# NOTE: the bash 4.0+ guard lives in godns.sh (entry point) and in
# lib/i18n.sh (where the associative array actually is), NOT here — so that
# the test suite can source common.sh on a bash 3.2 host to exercise the
# pure logic (os_gate, ports, JSON) without a container.

# ── Colours ─────────────────────────────────────────────────────────────
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
BLUE='\033[0;34m'
MAGENTA='\033[0;35m'
CYAN='\033[0;36m'
WHITE='\033[1;37m'
DIM='\033[2m'
BOLD='\033[1m'
NC='\033[0m'

# ── Logging — always stderr ─────────────────────────────────────────────
log_info()    { echo -e "  ${CYAN}ℹ${NC}  $*" >&2; }
log_success() { echo -e "  ${GREEN}✓${NC}  $*" >&2; }
log_warning() { echo -e "  ${YELLOW}!${NC}  $*" >&2; }
log_error()   { echo -e "  ${RED}✗${NC}  $*" >&2; }
log_dim()     { echo -e "  ${DIM}$*${NC}" >&2; }
log_step()    { echo -e "\n  ${BOLD}${WHITE}▶ $*${NC}" >&2; }

# ── Menu safety ─────────────────────────────────────────────────────────
# The script runs under `set -euo pipefail`, but a non-zero exit is a routine
# outcome here: no certificate found, DNS not propagated, dnsdist not
# installed. A bare call in a `case` branch would kill the WHOLE script and
# the operator's terminal just closes without a single message.
#
# `f || true` in a conditional context also disables errexit for the entire
# call tree inside f — so it defuses mines several levels deep, not just the
# top-level call.
run_action() {
    local _fn="$1"; shift
    "$_fn" "$@" || true
}

# ── Header / separators ─────────────────────────────────────────────────
_GODNS_RULE55="───────────────────────────────────────────────────────"
_GODNS_STARS55="*******************************************************"

print_header() {
    echo ""
    echo -e "  ${BOLD}${WHITE}$1${NC}"
    echo -e "  ${DIM}${_GODNS_RULE55}${NC}"
}

print_rule() { echo -e "  ${DIM}${_GODNS_RULE55}${NC}"; }

# ── Confirm ─────────────────────────────────────────────────────────────
# Last command must not be `[ … ] && …` — on a false condition the function
# would return 1 and, in a non-guarded context, take the script with it.
# Ответ приводим к нижнему регистру и снимаем пробелы, а не перечисляем
# варианты написания: список «y|Y|yes|YES» пропускал «Yes» и «YES » — то
# есть ровно то, что человек и печатает. Принимаем оба языка: раскладку
# переключают не всегда.
# ── Ввод: Enter и Ctrl-D — разные ответы ────────────────────────────────
# Возвращает 0 — ответ лежит в GODNS_REPLY (пустой ответ = «просто Enter»,
# то есть согласие с умолчанием). Возвращает 1 — ввод кончился (Ctrl-D или
# закрытый stdin), и это ОТМЕНА.
#
# ГРАБЛИ, снятые с живого стенда: везде было написано `read -r x || x=""`,
# то есть Ctrl-D приравнивался к Enter. На экране «Изменить порты» это
# значило, что жест отмены проходил все вопросы на умолчаниях и уходил в
# полное применение с перезапуском службы. Соседний пункт «Сменить
# политику» на том же Ctrl-D честно отменял — две разные семантики в
# соседних строках меню.
#
# Различить их можно: Enter — это read с кодом 0 и пустой строкой.
# Но код 1 бывает и у настоящего ответа: строка без завершающего перевода
# (`printf yes | godns.sh`) приезжает в переменную, а read всё равно
# возвращает 1. Такой ввод — ответ, а не отмена.
godns_read_line() {
    GODNS_REPLY=""
    if read -r GODNS_REPLY; then return 0; fi
    [ -n "$GODNS_REPLY" ] && return 0
    return 1
}

confirm() {
    local prompt="$1" default="${2:-n}" ans="" tries=0
    local hint="[y/N]"
    [ "$default" = "y" ] && hint="[Y/n]"

    while : ; do
        echo -ne "  ${prompt} ${DIM}${hint}${NC} " >&2
        if ! godns_read_line; then
            # Ctrl-D. Раньше первый конец ввода считался за «просто Enter»
            # и брал умолчание — то есть жест отмены отвечал «да» на
            # вопросах с умолчанием «да». Отмена значит отмена.
            echo "" >&2
            return 1
        fi
        ans="$GODNS_REPLY"
        # Невидимые символы. Неразрывный пробел (U+00A0) прилетает при
        # вставке из документов и веба, [[:space:]] его НЕ ловит, и ответ
        # молча отвергается. Убираем его и обычные пробелы по краям.
        ans=$(printf '%s' "$ans" | tr -d '\302\240')
        ans="${ans#"${ans%%[![:space:]]*}"}"
        ans="${ans%"${ans##*[![:space:]]}"}"
        [ -z "$ans" ] && ans="$default"

        # Латиницу приводим к нижнему регистру через tr — он побайтовый и с
        # ASCII справляется. Кириллицу tr НЕ осилит: буква в UTF-8 занимает
        # два байта, и «ДА» превращается в мусор. `${ans,,}` тоже нельзя —
        # это синтаксис bash 4, а файл обязан разбираться на bash 3.2, иначе
        # тесты чистой логики не запустятся на macOS. Кириллица перечислена.
        ans=$(printf '%s' "$ans" | tr 'A-Z' 'a-z')
        case "$ans" in
            y|ye|yes|+|1)                  return 0 ;;
            д|Д|да|ДА|Да|дА|ага|Ага|АГА)   return 0 ;;
            n|no|-|0)                      return 1 ;;
            не|Не|НЕ|нет|Нет|НЕТ|неТ)      return 1 ;;
        esac

        # ГРАБЛИ, найденные оператором. На раскладке ЙЦУКЕН физическая
        # клавиша Y даёт «н», а N даёт «т». Однобуквенное «н» поэтому
        # смертельно двусмысленно: это либо промах раскладкой при ответе
        # «да», либо начало слова «нет». Раньше оно молча означало «нет» —
        # то есть человек жал Y, имея в виду согласие, и получал отказ.
        # Угадывать здесь нельзя: цена ошибки — не тот ответ на вопрос,
        # который меняет систему. Спрашиваем заново и называем причину.
        case "$ans" in
            н|Н|т|Т|ё|Ё)
                log_warning "$(t confirm_layout)"
                tries=$((tries + 1))
                [ "$tries" -ge 3 ] && { log_warning "$(t confirm_giving_up)"; return 1; }
                continue
                ;;
        esac

        tries=$((tries + 1))
        if [ "$tries" -ge 3 ]; then
            log_warning "$(t confirm_giving_up)"
            return 1
        fi
        log_warning "$(t confirm_unclear)"
    done
}

# Слово-подтверждение сверяем ТОЧНО, включая регистр. Пробелы по краям
# снимаем — их добавляет вставка из буфера, а не невнимательность.
#
# Регистр НЕ игнорируем намеренно: это последняя преграда перед удалением,
# и её смысл — заставить прочитать и осознанно набрать. Так же поступает
# GitHub, требуя точное имя репозитория.
typed_confirm() {
    local word="$1" ans=""
    echo -ne "  ${YELLOW}$(printf '%s' "${2:-Type}")${NC} ${BOLD}${word}${NC}: " >&2
    if ! godns_read_line; then
        echo "" >&2
        return 1
    fi
    ans="$GODNS_REPLY"
    ans="${ans#"${ans%%[![:space:]]*}"}"
    ans="${ans%"${ans##*[![:space:]]}"}"
    if [ "$ans" = "$word" ]; then return 0; fi
    return 1
}

# ── Root check ──────────────────────────────────────────────────────────
require_root() {
    if [ "$(id -u)" -ne 0 ]; then
        log_error "goDNS pro must be run as root / запустите от root"
        return 1
    fi
    return 0
}

# ═══════════════════════════════════════════════════════════════════════
# OS GATE — Ubuntu 22.04 / 24.04 only, checked BEFORE anything is installed
# ═══════════════════════════════════════════════════════════════════════
OS_RELEASE_FILE="${OS_RELEASE_FILE:-/etc/os-release}"

# Never `source` os-release: it is attacker-controllable inside an image and
# would clobber our own variables under `set -u`.
os_release_get() {
    local _k="$1" _v=""
    [ -r "$OS_RELEASE_FILE" ] || return 0
    # Без `| head -n1`: head закрыл бы пайп, sed умер бы по SIGPIPE, и под
    # pipefail подстановка вернула бы ненулевой код — то есть os_gate падал бы
    # на ровном месте. Берём весь вывод и отрезаем первую строку в bash.
    _v=$(sed -n -E "s/^[[:space:]]*${_k}=(.*)\$/\1/p" "$OS_RELEASE_FILE" 2>/dev/null) || _v=""
    _v="${_v%%$'\n'*}"
    _v="${_v%\"}"; _v="${_v#\"}"; _v="${_v%\'}"; _v="${_v#\'}"
    printf '%s' "$_v"
}

# Exported for the caller / tests.
OS_ID=""; OS_VERSION_ID=""; OS_CODENAME=""; OS_PRETTY=""

# rc 0 = supported (22.04 / 24.04)
# rc 1 = refuse (too old, interim, non-Ubuntu)
# ── Запасной вид t/tf, когда таблицы строк рядом нет ───────────────────
# lib/common.sh намеренно НЕ зависит от lib/i18n.sh: его подключают и в
# одиночку — тесты чистой логики (они идут на macOS с bash 3.2, где
# ассоциативных массивов нет) и ранние стражи. Но os_gate ниже печатает
# человеку, и делает это через tf.
#
# ГРАБЛИ: без этой заглушки `$(tf os_derivative "$id")` превращался в
# «command not found» и пустую строку — отказ переставал НАЗЫВАТЬ систему,
# из-за которой он произошёл. Перевод потерять можно, данные нельзя:
# запасной вид печатает ключ и аргументы.
#
# Определения условные: godns.sh подключает common.sh ПЕРВЫМ, а i18n.sh
# следом, и настоящие t/tf просто перекрывают эти.
if ! declare -F t >/dev/null 2>&1; then
    t()  { printf '%s' "${1:-}"; }
fi
if ! declare -F tf >/dev/null 2>&1; then
    tf() { local _k="${1:-}"; shift 2>/dev/null || true; printf '%s %s' "$_k" "$*"; }
fi

# rc 2 = newer LTS than tested — caller warns and asks
os_gate() {
    local id id_like version_id codename ubuntu_codename base_ver major minor

    id=$(os_release_get ID)
    id_like=$(os_release_get ID_LIKE)
    version_id=$(os_release_get VERSION_ID)
    codename=$(os_release_get VERSION_CODENAME)
    ubuntu_codename=$(os_release_get UBUNTU_CODENAME)
    OS_PRETTY=$(os_release_get PRETTY_NAME)

    if [ -z "$id" ]; then
        log_error "$(tf os_read_failed "$OS_RELEASE_FILE")"
        return 1
    fi

    if [ "$id" != "ubuntu" ]; then
        case " $id_like " in
            *" ubuntu "*)
                base_ver=""
                if [ -r /etc/upstream-release/lsb-release ]; then
                    base_ver=$(sed -n -E 's/^DISTRIB_RELEASE=(.*)$/\1/p' \
                        /etc/upstream-release/lsb-release | head -n1)
                fi
                log_error "$(tf os_derivative "${id}")"
                log_dim   "$(tf os_derivative_base "${ubuntu_codename:-?}" "${base_ver:-?}")"
                ;;
            *" debian "*)
                log_error "$(tf os_debian_like "${id}")" ;;
            *)
                log_error "$(tf os_unsupported "${id}")" ;;
        esac
        return 1
    fi

    OS_ID="$id"; OS_VERSION_ID="$version_id"
    OS_CODENAME="${codename:-$ubuntu_codename}"

    if [ -z "$version_id" ]; then
        log_error "$(tf os_no_version "$OS_RELEASE_FILE")"
        return 1
    fi

    major="${version_id%%.*}"
    minor="${version_id#*.}"; minor="${minor%%.*}"
    case "${major}${minor}" in
        ''|*[!0-9]*) log_error "$(tf os_bad_version "${version_id}")"; return 1 ;;
    esac
    major=$((10#$major)); minor=$((10#$minor))

    if [ "$major" -lt 22 ]; then
        log_error "$(tf os_too_old "${version_id}")"
        return 1
    fi

    # Явно поддерживаем 22.04 / 24.04 / 26.04.
    case "$version_id" in
        22.04|24.04|26.04) return 0 ;;
    esac

    # Промежуточный выпуск (x.10) — поддержка всего 9 месяцев. Не отказ,
    # но оператор должен знать, во что ввязывается.
    if [ "$minor" -ne 4 ]; then
        log_warning "$(tf os_interim "${version_id}")"
        return 2
    fi

    # Более новая LTS. Жёсткий список версий превратил бы установщик в бомбу
    # замедленного действия в день выхода следующей LTS, поэтому пропускаем
    # с предупреждением.
    log_warning "$(tf os_newer "${version_id}")"
    return 2
}

# ── Package manager helpers ─────────────────────────────────────────────
# unattended-upgrades стоит на КАЖДОМ облачном образе Ubuntu, и apt-daily
# срабатывает вскоре после первой загрузки. Установщик, запущенный в первые
# минуты жизни VPS, гарантированно упрётся в блокировку dpkg.
apt_q() {
    DEBIAN_FRONTEND=noninteractive \
    apt-get -y \
        -o DPkg::Lock::Timeout=1800 \
        -o Dpkg::Options::=--force-confdef \
        -o Dpkg::Options::=--force-confold \
        "$@"
}

# ГРАБЛИ: `timeout 300 cloud-init status --wait` — это до ПЯТИ МИНУТ полной
# тишины на свежем сервере, где cloud-init ещё доводит первую загрузку.
# Оператор видит замерший экран и делает единственный доступный вывод.
# Ждём только если он и правда ещё работает, и показываем это.
wait_for_cloud_init() {
    command -v cloud-init >/dev/null 2>&1 || return 0
    # Уже закончил — не ждём вовсе, это мгновенная проверка.
    if timeout 5 cloud-init status 2>/dev/null | grep -qE 'status:\s*(done|disabled|error)'; then
        return 0
    fi
    run_with_progress "$(t wait_cloud_init)" \
        timeout 300 cloud-init status --wait || true
    return 0
}

# ── Готовность apt: спросить ДО того, как начали ────────────────────────
#
# ГРАБЛИ, найденные на свежепереустановленном сервере: unattended-upgrades
# на первой загрузке ставит полное обновление системы — в логе было больше
# двухсот пакетов вместе с ядром — и держит блокировку dpkg ДЕСЯТКАМИ минут.
# Замерено: 47 минут и ещё не закончил.
#
# Наш apt при этом ждёт DPkg::Lock::Timeout=600, то есть 10 минут, и потом
# ОТКАЗЫВАЕТ. Получалось худшее из двух: десять минут тишины, а следом
# «не удалось установить certbot» — на машине, где всё в порядке, просто
# система занята собой.
#
# Поэтому спрашиваем ПЕРЕД началом работ и говорим правду о сроках, а не
# упираемся в таймаут молча.
apt_lock_holder() {
    local f h
    for f in /var/lib/dpkg/lock-frontend /var/lib/dpkg/lock; do
        [ -e "$f" ] || continue
        h=$(fuser "$f" 2>/dev/null | tr -d ' ') || h=""
        if [ -n "$h" ]; then
            printf '%s' "$(ps -p "$h" -o comm= 2>/dev/null | tr -d ' ')"
            return 0
        fi
    done
    printf ''
    return 1
}

# Сколько секунд держит.
apt_lock_age() {
    local f h
    for f in /var/lib/dpkg/lock-frontend /var/lib/dpkg/lock; do
        [ -e "$f" ] || continue
        h=$(fuser "$f" 2>/dev/null | tr -d ' ') || h=""
        if [ -n "$h" ]; then
            ps -p "$h" -o etimes= 2>/dev/null | tr -d ' '
            return 0
        fi
    done
    printf '0'
    return 1
}

# Последняя строка о том, чем система занята — чтобы ожидание было видимым.
_apt_current_work() {
    local l
    l=$(tail -n 40 /var/log/unattended-upgrades/unattended-upgrades-dpkg.log 2>/dev/null \
        | grep -oE '^(Unpacking|Setting up|Preparing to unpack) [^ ]+' | tail -1) || l=""
    printf '%s' "$l"
    return 0
}

# rc0 — можно работать. rc1 — оператор отказался ждать.
apt_wait_ready() {
    local holder age waited=0 step=10 work=""
    holder=$(apt_lock_holder) || holder=""
    [ -n "$holder" ] || return 0

    age=$(apt_lock_age) || age=0
    log_warning "$(tf apt_busy_who "$holder" "$((age / 60))")"
    log_dim "$(t apt_busy_why)"
    if ! confirm "$(t apt_busy_wait_ask)" y; then
        log_info "$(t apt_busy_declined)"
        return 1
    fi

    while : ; do
        holder=$(apt_lock_holder) || holder=""
        if [ -z "$holder" ]; then
            printf '\r\033[2K' >&2
            log_success "$(t apt_busy_free)"
            return 0
        fi
        work=$(_apt_current_work) || work=""
        printf '\r\033[2K  %b⋯%b %s  %b%s%b' "$CYAN" "$NC" \
            "$(tf apt_busy_waiting "$((waited / 60))")" "$DIM" "${work:-}" "$NC" >&2
        sleep "$step"
        waited=$((waited + step))
    done
}

ensure_packages() {
    local missing=() p
    for p in "$@"; do
        case "$p" in
            bind9-dnsutils) command -v dig    >/dev/null 2>&1 || missing+=("$p") ;;
            knot-dnsutils)  command -v kdig   >/dev/null 2>&1 || missing+=("$p") ;;
            ca-certificates) [ -r /etc/ssl/certs/ca-certificates.crt ] || missing+=("$p") ;;
            *)              command -v "$p"   >/dev/null 2>&1 || missing+=("$p") ;;
        esac
    done
    if [ ${#missing[@]} -eq 0 ]; then
        return 0
    fi
    apt_wait_ready || return 1
    run_with_progress "$(t deps_updating)" apt_q update || true
    if ! run_with_progress "$(tf deps_installing "${missing[*]}")" \
            apt_q install --no-install-recommends "${missing[@]}"; then
        log_error "$(tf deps_install_failed "${missing[*]}")"
        return 1
    fi
    return 0
}

# ── JSON — python3, not jq ──────────────────────────────────────────────
# python3 присутствует на всех образах Ubuntu 22.04/24.04; jq — нет.
#
# In-process bash 4.0+ cache for flat scalar keys of $GODNS_CONFIG.
# Keyed by a stat signature (path:mtime:size:inode — GNU stat -c first,
# BSD/macOS stat -f fallback) with a zero-fork raw-read fast path for normal
# <64 KiB config files. Guarded behind BASH_VERSINFO[0] >= 4 so lib/common.sh
# stays 100% compatible with macOS bash 3.2.
_GODNS_CFG_CACHE_OK=0
_GODNS_CFG_CACHE_SIG=""
_GODNS_CFG_CACHE_RAW=""
_GODNS_CFG_CACHE_SKIP_N=0
_GODNS_STAT_FLAVOR=""
_GODNS_STAT_SIG=""
if (( ${BASH_VERSINFO[0]:-0} >= 4 )); then
    if (( ${BASH_VERSINFO[0]:-0} > 4 || ${BASH_VERSINFO[1]:-0} >= 2 )); then
        declare -gA _GODNS_CFG_CACHE=()
        declare -gA _GODNS_CFG_CACHE_SKIP=()
    else
        declare -A _GODNS_CFG_CACHE=()
        declare -A _GODNS_CFG_CACHE_SKIP=()
    fi
    _GODNS_CFG_CACHE_OK=1
fi

_godns_cfg_cache_invalidate() {
    _GODNS_CFG_CACHE_SIG=""
    _GODNS_CFG_CACHE_RAW=""
    _GODNS_CFG_CACHE_SKIP_N=0
    if [ "$_GODNS_CFG_CACHE_OK" -eq 1 ]; then
        _GODNS_CFG_CACHE=()
        _GODNS_CFG_CACHE_SKIP=()
    fi
    return 0
}

# Compute path:mtime:size:inode signature (GNU stat -c first, macOS stat -f fallback).
_godns_cfg_stat_sig() {
    local file="$1" out=""
    if [ "$_GODNS_STAT_FLAVOR" = "gnu" ]; then
        out=$(stat -L -c '%Y:%y:%s:%i' "$file" 2>/dev/null) || out=""
    elif [ "$_GODNS_STAT_FLAVOR" = "bsd" ]; then
        out=$(stat -L -f '%Fm:%z:%i' "$file" 2>/dev/null) || out=""
    else
        if out=$(stat -L -c '%Y:%y:%s:%i' "$file" 2>/dev/null) && [ -n "$out" ]; then
            _GODNS_STAT_FLAVOR="gnu"
        elif out=$(stat -L -f '%Fm:%z:%i' "$file" 2>/dev/null) && [ -n "$out" ]; then
            _GODNS_STAT_FLAVOR="bsd"
        else
            out=""
        fi
    fi
    if [ -n "$out" ]; then
        _GODNS_STAT_SIG="${file}:${out}"
        return 0
    fi
    _GODNS_STAT_SIG=""
    return 1
}

# Populate _GODNS_CFG_CACHE in ONE python3 pass on miss; zero forks/subshells on hit.
_godns_cfg_cache_ensure() {
    local file="${1:-$GODNS_CONFIG}" raw="" raw2="" rrc=0 rrc2=0 sig1="" ok="" tag="" k="" v=""
    [ "$_GODNS_CFG_CACHE_OK" -eq 1 ] || return 1
    if [ ! -f "$file" ] || [ ! -r "$file" ]; then
        _godns_cfg_cache_invalidate
        return 1
    fi
    # Zero-subshell, zero-fork fast path for normal config.json (<64 KiB, no NUL bytes).
    # `read -n 65536 -d ''` returns 1 on clean EOF before NUL and before 65536 chars.
    IFS= read -r -n 65536 -d '' raw < "$file" 2>/dev/null || rrc=$?
    if [ "$rrc" -ne 0 ] && [ -n "$_GODNS_CFG_CACHE_SIG" ] && [ "${file}:${raw}" = "$_GODNS_CFG_CACHE_RAW" ]; then
        return 0
    fi
    if ! _godns_cfg_stat_sig "$file"; then
        _godns_cfg_cache_invalidate
        return 1
    fi
    sig1="$_GODNS_STAT_SIG"
    if [ "$rrc" -eq 0 ] && [ "$sig1" = "$_GODNS_CFG_CACHE_SIG" ]; then
        return 0
    fi
    _godns_cfg_cache_invalidate
    {
        IFS= read -r -d '' ok || ok=""
        if [ "$ok" = "OK" ]; then
            while IFS= read -r -d '' tag && IFS= read -r -d '' k && IFS= read -r -d '' v; do
                if [ "$tag" = "S" ]; then
                    _GODNS_CFG_CACHE_SKIP["$k"]=1
                    _GODNS_CFG_CACHE_SKIP_N=$(( _GODNS_CFG_CACHE_SKIP_N + 1 ))
                elif [ "$tag" = "V" ]; then
                    _GODNS_CFG_CACHE["$k"]="$v"
                fi
            done
        fi
    } < <(python3 - "$file" <<'PY' 2>/dev/null
import json, re, sys
path = sys.argv[1]
key_re = re.compile(r"^[A-Za-z0-9_-]+$")
try:
    with open(path, "r", encoding="utf-8", errors="replace") as fh:
        data = json.load(fh)
except Exception:
    data = None
sys.stdout.write("OK\x00")
if isinstance(data, dict):
    for k, v in data.items():
        if not isinstance(k, str) or not key_re.fullmatch(k):
            continue
        if v is None or isinstance(v, (dict, list)):
            continue
        s = ("true" if v else "false") if isinstance(v, bool) else str(v)
        if "\x00" in s:
            sys.stdout.write("S\x00" + k + "\x00\x00")
        else:
            sys.stdout.write("V\x00" + k + "\x00" + s + "\x00")
PY
    )
    if [ "$ok" != "OK" ]; then
        _godns_cfg_cache_invalidate
        return 1
    fi
    if [ "$rrc" -ne 0 ]; then
        IFS= read -r -n 65536 -d '' raw2 < "$file" 2>/dev/null || rrc2=$?
        if [ "$rrc2" -ne 0 ] && [ "$raw2" = "$raw" ]; then
            _GODNS_CFG_CACHE_SIG="$sig1"
            _GODNS_CFG_CACHE_RAW="${file}:${raw2}"
            return 0
        fi
    else
        if _godns_cfg_stat_sig "$file" && [ "$_GODNS_STAT_SIG" = "$sig1" ]; then
            _GODNS_CFG_CACHE_SIG="$sig1"
            _GODNS_CFG_CACHE_RAW=""
            return 0
        fi
    fi
    _godns_cfg_cache_invalidate
    return 1
}

json_get() {
    local file="$1" key="$2" default="${3:-}"
    [ -f "$file" ] || { printf '%s' "$default"; return 0; }
    if [ "$_GODNS_CFG_CACHE_OK" -eq 1 ] && [ "$file" = "$GODNS_CONFIG" ]; then
        case "$key" in
            ''|*[!A-Za-z0-9_-]*) ;;
            *)
                if _godns_cfg_cache_ensure "$file"; then
                    if [ "${_GODNS_CFG_CACHE_SKIP["$key"]+set}" != "set" ]; then
                        if [ "${_GODNS_CFG_CACHE["$key"]+set}" = "set" ]; then
                            printf '%s' "${_GODNS_CFG_CACHE["$key"]}"
                        else
                            printf '%s' "$default"
                        fi
                        return 0
                    fi
                fi
                ;;
        esac
    fi
    python3 - "$file" "$key" "$default" <<'PY' 2>/dev/null || printf '%s' "$default"
import json, sys
path, key, default = sys.argv[1], sys.argv[2], sys.argv[3]
try:
    with open(path, "r", encoding="utf-8", errors="replace") as fh:
        data = json.load(fh)
except Exception:
    sys.stdout.write(default); raise SystemExit(0)
cur = data
for part in key.split("."):
    if isinstance(cur, dict) and part in cur:
        cur = cur[part]
    else:
        sys.stdout.write(default); raise SystemExit(0)
if cur is None or isinstance(cur, (dict, list)):
    sys.stdout.write(default)
elif isinstance(cur, bool):
    sys.stdout.write("true" if cur else "false")
else:
    sys.stdout.write(str(cur))
PY
}

config_get() { json_get "$GODNS_CONFIG" "$1" "${2:-}"; }

config_set() {
    local key="$1" value="$2" ok="" ino="" tag="" k="" v="" raw="" rrc=0
    _godns_cfg_cache_invalidate
    mkdir -p "$(dirname "$GODNS_CONFIG")" 2>/dev/null || true
    [ -f "$GODNS_CONFIG" ] || echo '{}' > "$GODNS_CONFIG"
    if [ "$_GODNS_CFG_CACHE_OK" -eq 1 ]; then
        {
            IFS= read -r -d '' ok || ok=""
            if [ "$ok" = "OK" ]; then
                IFS= read -r -d '' ino || ino=""
                while IFS= read -r -d '' tag && IFS= read -r -d '' k && IFS= read -r -d '' v; do
                    if [ "$tag" = "S" ]; then
                        _GODNS_CFG_CACHE_SKIP["$k"]=1
                        _GODNS_CFG_CACHE_SKIP_N=$(( _GODNS_CFG_CACHE_SKIP_N + 1 ))
                    elif [ "$tag" = "V" ]; then
                        _GODNS_CFG_CACHE["$k"]="$v"
                    fi
                done
            fi
        } < <(python3 - "$GODNS_CONFIG" "$key" "$value" <<'PY'
import fcntl, json, os, re, sys, tempfile
path, key, value = sys.argv[1], sys.argv[2], sys.argv[3]
key_re = re.compile(r"^[A-Za-z0-9_-]+$")

lock_path = path + ".lock"
lock_fd = os.open(lock_path, os.O_CREAT | os.O_WRONLY, 0o600)
try:
    fcntl.flock(lock_fd, fcntl.LOCK_EX)
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        if not isinstance(data, dict):
            data = {}
    except Exception:
        data = {}
    data[key] = value
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path) or ".")
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=2)
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)
    ino = str(os.stat(path).st_ino)
finally:
    os.close(lock_fd)

sys.stdout.write("OK\x00" + ino + "\x00")
for k, v in data.items():
    if not isinstance(k, str) or not key_re.fullmatch(k):
        continue
    if v is None or isinstance(v, (dict, list)):
        continue
    s = ("true" if v else "false") if isinstance(v, bool) else str(v)
    if "\x00" in s:
        sys.stdout.write("S\x00" + k + "\x00\x00")
    else:
        sys.stdout.write("V\x00" + k + "\x00" + s + "\x00")
PY
        )
        if [ "$ok" != "OK" ]; then
            _godns_cfg_cache_invalidate
            return 1
        fi
        chmod 600 "$GODNS_CONFIG" 2>/dev/null || true
        if [ -n "$ino" ] && _godns_cfg_stat_sig "$GODNS_CONFIG"; then
            case "$_GODNS_STAT_SIG" in
                *":${ino}")
                    _GODNS_CFG_CACHE_SIG="$_GODNS_STAT_SIG"
                    IFS= read -r -n 65536 -d '' raw < "$GODNS_CONFIG" 2>/dev/null || rrc=$?
                    if [ "$rrc" -ne 0 ]; then
                        _GODNS_CFG_CACHE_RAW="${GODNS_CONFIG}:${raw}"
                    else
                        _GODNS_CFG_CACHE_RAW=""
                    fi
                    ;;
                *)
                    _godns_cfg_cache_invalidate
                    ;;
            esac
        else
            _godns_cfg_cache_invalidate
        fi
        return 0
    fi
    python3 - "$GODNS_CONFIG" "$key" "$value" <<'PY' || return 1
import fcntl, json, os, sys, tempfile
path, key, value = sys.argv[1], sys.argv[2], sys.argv[3]

# Межпроцессный замок. Писателей ТРИ по построению: SSH-меню, демон бота
# (root) и панель (root) — все через этот же config_set. Атомарный
# os.replace защищал файл от порчи, но не от потерянного обновления:
# двое читают один снимок, каждый пишет свой ключ, второй replace
# затирает первый. Оператор менял апстримы в панели, пока бот крутил
# путь DoH, — и пропадал либо новый путь (клиенты отваливаются молча),
# либо половина пары upstream_ids/upstreams.
#
# Замок — ОТДЕЛЬНЫЙ файл-сосед: сам config.json заменяется через
# os.replace, и flock на нём держал бы старый inode — второй писатель
# спокойно залочил бы новый файл. Файл-замок не заменяется никогда.
lock_path = path + ".lock"
lock_fd = os.open(lock_path, os.O_CREAT | os.O_WRONLY, 0o600)
try:
    fcntl.flock(lock_fd, fcntl.LOCK_EX)
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        if not isinstance(data, dict):
            data = {}
    except Exception:
        data = {}
    data[key] = value
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path) or ".")
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=2)
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)
finally:
    os.close(lock_fd)
PY
    chmod 600 "$GODNS_CONFIG" 2>/dev/null || true
    return 0
}

# ── Bind IP & Ports ─────────────────────────────────────────────────────
# Exact bind_ip / bind_ip6 contract:
#   bind_ip  : "" (wildcard IPv4 0.0.0.0) | "none" (no IPv4) | <ipv4>
#              (legacy <ipv6> in bind_ip normalizes bind_ip -> "none" and
#               migrates to godns_bind_ip6 when bind_ip6 is unset).
#   bind_ip6 : "" (auto) | "none" (no IPv6) | "all" (wildcard ::) | <ipv6>
_godns_norm_bind_ip() {
    local v="${1:-}"
    v="${v#"${v%%[![:space:]]*}"}"
    v="${v%"${v##*[![:space:]]}"}"
    v="${v#[}"; v="${v%]}"
    v="${v%%%*}"
    case "$v" in
        ''|all|ALL|'*'|0.0.0.0) printf ''; return 0 ;;
        none|NONE|off|OFF)      printf 'none'; return 0 ;;
    esac
    if valid_ip4 "$v"; then
        printf '%s' "$v"
        return 0
    fi
    if valid_ip6 "$v"; then
        printf 'none'
        return 0
    fi
    printf ''
    return 0
}

_godns_norm_bind_ip6() {
    local v="${1:-}"
    v="${v#"${v%%[![:space:]]*}"}"
    v="${v%"${v##*[![:space:]]}"}"
    v="${v#[}"; v="${v%]}"
    v="${v%%%*}"
    case "$v" in
        '')                printf ''; return 0 ;;
        none|NONE|off|OFF) printf 'none'; return 0 ;;
        all|ALL|'*'|'::')  printf 'all'; return 0 ;;
    esac
    if valid_ip6 "$v"; then
        printf '%s' "$v"
        return 0
    fi
    printf ''
    return 0
}

godns_bind_ip() {
    local v=""
    v=$(config_get bind_ip "") || v=""
    _godns_norm_bind_ip "$v"
}

godns_bind_ip6() {
    local v="" raw4=""
    v=$(config_get bind_ip6 "") || v=""
    v="${v#"${v%%[![:space:]]*}"}"
    v="${v%"${v##*[![:space:]]}"}"
    if [ -z "$v" ]; then
        raw4=$(config_get bind_ip "") || raw4=""
        raw4="${raw4#"${raw4%%[![:space:]]*}"}"
        raw4="${raw4%"${raw4##*[![:space:]]}"}"
        raw4="${raw4#[}"; raw4="${raw4%]}"
        raw4="${raw4%%%*}"
        if [ -n "$raw4" ] && valid_ip6 "$raw4"; then
            _godns_norm_bind_ip6 "$raw4"
            return 0
        fi
    fi
    _godns_norm_bind_ip6 "$v"
}

# Active PIDs of our own dnsdist and godns-sni (plus godns-web when GODNS_CHECK_PORT_INCL_WEBUI=1).
_godns_own_pids() {
    local p="" sp="" wp="" out=""
    if [ -n "${GODNS_MAIN_PID:-}" ]; then
        case "$GODNS_MAIN_PID" in ''|0|*[!0-9]*) ;; *) out="$GODNS_MAIN_PID" ;; esac
    elif command -v systemctl >/dev/null 2>&1; then
        p=$(systemctl show -p MainPID --value "${GODNS_SERVICE:-dnsdist}" 2>/dev/null || true)
        p="${p//[[:space:]]/}"
        case "$p" in ''|0|*[!0-9]*) ;; *) out="$p" ;; esac
    fi
    if [ -n "${GODNS_SNI_PID:-}" ]; then
        sp="$GODNS_SNI_PID"
    elif [ -z "${GODNS_MAIN_PID:-}" ] && command -v systemctl >/dev/null 2>&1; then
        sp=$(systemctl show -p MainPID --value "${GODNS_SNI_UNIT:-godns-sni}" 2>/dev/null || true)
    fi
    sp="${sp//[[:space:]]/}"
    case "$sp" in
        ''|0|*[!0-9]*) ;;
        *)
            case ",${out}," in
                *",${sp},"*) ;;
                *) out="${out:+${out},}${sp}" ;;
            esac
            ;;
    esac
    if [ "${GODNS_CHECK_PORT_INCL_WEBUI:-0}" = "1" ]; then
        if [ -n "${GODNS_WEB_PID:-}" ]; then
            wp="$GODNS_WEB_PID"
        elif command -v systemctl >/dev/null 2>&1; then
            wp=$(systemctl show -p MainPID --value "godns-web" 2>/dev/null || true)
        fi
        wp="${wp//[[:space:]]/}"
        case "$wp" in
            ''|0|*[!0-9]*) ;;
            *)
                case ",${out}," in
                    *",${wp},"*) ;;
                    *) out="${out:+${out},}${wp}" ;;
                esac
                ;;
        esac
    fi
    printf '%s' "$out"
    return 0
}

# True when host has at least one global non-virtual IPv6 address.
godns_host_has_global_ipv6() {
    local addr_out="" ipmap_dir="" has_addr_override="no" fix_flag="0"
    if _godns_is_addr_fixture; then
        fix_flag="1"
    fi
    if [ "${GODNS_IPMAP_ADDR_OUT+set}" = "set" ]; then
        addr_out="$GODNS_IPMAP_ADDR_OUT"
        has_addr_override="yes"
    elif [ "$(type -t ip 2>/dev/null || true)" = "function" ]; then
        addr_out=$(ip -o addr show scope global 2>/dev/null) || addr_out=""
        has_addr_override="yes"
    elif [ "$(type -t ss 2>/dev/null || true)" = "function" ] || [ "${GODNS_IPMAP_SS_OUT+set}" = "set" ]; then
        # Mocked socket fixture without IPv6 addr fixture -> stay deterministic.
        return 1
    elif command -v ip >/dev/null 2>&1; then
        addr_out=$(ip -o addr show scope global 2>/dev/null) || addr_out=""
        has_addr_override="yes"
    fi
    if [ "$has_addr_override" = "yes" ]; then
        [ -n "$addr_out" ] || return 1
        ipmap_dir="$(dirname "$GODNS_IPMAP_PY")"
        GODNS_IPMAP_FIXTURE="$fix_flag" GODNS_IPMAP_ADDR_OUT="$addr_out" PYTHONPATH="$ipmap_dir" python3 - <<'PY' >/dev/null 2>&1
import ipmap, sys
ips, _ = ipmap.discover_addresses()
sys.exit(0 if any(x["family"] == 6 and x.get("is_public") for x in ips) else 1)
PY
        return $?
    fi
    if [ -r /proc/net/if_inet6 ]; then
        python3 - <<'PY' >/dev/null 2>&1
import ipaddress, sys
try:
    with open("/proc/net/if_inet6", "r", encoding="utf-8", errors="replace") as fh:
        for line in fh:
            parts = line.split()
            if len(parts) < 6:
                continue
            raw_hex, _idx, _plen, scope, _flags, iface = parts[:6]
            if scope != "00" or iface == "lo" or "warp" in iface.lower():
                continue
            low = iface.lower()
            if low.startswith(("docker", "br-", "veth", "virbr", "tun", "tap", "wg", "awg", "kawg", "kgw", "tailscale", "zt", "podman", "lxc", "lxd", "incus", "cali", "cni", "flannel")):
                continue
            groups = [raw_hex[i:i+4] for i in range(0, 32, 4)]
            ip_obj = ipaddress.IPv6Address(":".join(groups))
            if ip_obj.is_global and not ip_obj.is_private:
                sys.exit(0)
except Exception:
    pass
sys.exit(1)
PY
        return $?
    fi
    return 1
}

# Resolve effective IPv6 listener target:
#   ""     -> no IPv6 listener
#   "::"   -> wildcard IPv6 [::]
#   <ipv6> -> specific IPv6 address
godns_effective_bind_ip6() {
    local doh="${1:-}" dot="${2:-}" dot_on="" bip="" bip6="" own_pids=""
    bip6=$(godns_bind_ip6) || bip6=""
    case "$bip6" in
        none) printf ''; return 0 ;;
        all)  printf '::'; return 0 ;;
        ?*)   printf '%s' "$bip6"; return 0 ;;
    esac
    bip=$(godns_bind_ip) || bip=""
    if [ -n "$bip" ]; then
        printf ''
        return 0
    fi
    godns_host_has_global_ipv6 || { printf ''; return 0; }
    if [ -z "$doh" ]; then
        doh=$(config_get doh_port "443") || doh="443"
    fi
    if [ -z "$dot" ]; then
        dot=$(config_get dot_port "853") || dot="853"
    fi
    dot_on=$(config_get dot_enabled "no") || dot_on="no"
    own_pids=$(_godns_own_pids) || own_pids=""
    if valid_port "$doh" && port_in_use_on_ip "$doh" "::" "$own_pids"; then
        printf ''
        return 0
    fi
    if [ "$dot_on" = "yes" ] && valid_port "$dot" && port_in_use_on_ip "$dot" "::" "$own_pids"; then
        printf ''
        return 0
    fi
    printf '::'
    return 0
}

# Capture TCP listener lines once in bash so shell-level `ss()` stubs in the
# test suite and GODNS_IPMAP_SS_OUT fixtures both work identically.
_godns_ss_tcp_out() {
    if [ "${GODNS_IPMAP_SS_OUT+set}" = "set" ]; then
        printf '%s' "$GODNS_IPMAP_SS_OUT"
        return 0
    fi
    local out=""
    out=$(ss -Hlntp 2>/dev/null) || out=""
    if [ -z "$out" ]; then
        out=$(ss -Hlnt 2>/dev/null) || out=""
    fi
    printf '%s' "$out"
    return 0
}

_godns_is_ss_fixture() {
    if [ "${GODNS_IPMAP_FIXTURE+set}" = "set" ]; then
        [ "${GODNS_IPMAP_FIXTURE}" = "1" ]
        return $?
    fi
    if [ "${GODNS_IPMAP_SS_OUT+set}" = "set" ] || [ "${GODNS_IPMAP_ROOT+set}" = "set" ]; then
        return 0
    fi
    if [ "$(type -t ss 2>/dev/null || true)" = "function" ]; then
        return 0
    fi
    return 1
}

_godns_is_addr_fixture() {
    if [ "${GODNS_IPMAP_FIXTURE+set}" = "set" ]; then
        [ "${GODNS_IPMAP_FIXTURE}" = "1" ]
        return $?
    fi
    if [ "${GODNS_IPMAP_ADDR_OUT+set}" = "set" ] || [ "${GODNS_IPMAP_ROOT+set}" = "set" ]; then
        return 0
    fi
    if [ "$(type -t ip 2>/dev/null || true)" = "function" ]; then
        return 0
    fi
    return 1
}

_godns_has_dnat_fixture() {
    if [ "${GODNS_IPMAP_DOCKER_OUT+set}" = "set" ] \
       || [ "${GODNS_IPMAP_NFT_OUT+set}" = "set" ] \
       || [ "${GODNS_IPMAP_IPT_OUT+set}" = "set" ]; then
        return 0
    fi
    if [ -n "${GOKASKAD_STATE_PATH:-}" ] && [ -f "$GOKASKAD_STATE_PATH" ] \
       && [ "$GOKASKAD_STATE_PATH" != "/etc/kaskad/state.json" ]; then
        return 0
    fi
    return 1
}

# Returns 0 if something already listens on TCP <port> conflicting with [ip]
# (accounting for 0.0.0.0 / * / [::] wildcards and Docker/Kaskad DNAT), 1 if free.
port_in_use_on_ip() {
    local port="${1:-}" ip="${2:-}" ignore_pids="${3:-}" ss_out="" fix_flag=""
    local -a cmd_args=()
    valid_port "$port" || return 1
    case "$ip" in
        none|NONE|off|OFF) return 1 ;;
        all|ALL|'*')       ip="" ;;
        '[::]')            ip="::" ;;
    esac
    ss_out=$(_godns_ss_tcp_out) || ss_out=""
    if _godns_is_ss_fixture; then
        fix_flag="1"
        if [ -z "$ss_out" ] && ! _godns_has_dnat_fixture; then
            return 1
        fi
    else
        fix_flag="0"
    fi
    cmd_args=("$GODNS_IPMAP_PY" check-port "$port" "$ip")
    if [ -n "$ignore_pids" ]; then
        cmd_args+=(--ignore-pid "$ignore_pids")
    fi
    GODNS_IPMAP_FIXTURE="$fix_flag" \
    GOKASKAD_STATE_PATH="$GOKASKAD_STATE_PATH" \
    GODNS_IPMAP_SS_OUT="$ss_out" \
    python3 "${cmd_args[@]}" >/dev/null 2>&1
}

# Who holds TCP <port> on [ip] — "nginx (pid=123)" or "" if free/unknown.
port_owner_on_ip() {
    local port="${1:-}" ip="${2:-}" ignore_pids="${3:-}" ss_out="" who="" fix_flag=""
    local -a cmd_args=()
    valid_port "$port" || { printf ''; return 0; }
    case "$ip" in
        none|NONE|off|OFF) printf ''; return 0 ;;
        all|ALL|'*')       ip="" ;;
        '[::]')            ip="::" ;;
    esac
    ss_out=$(_godns_ss_tcp_out) || ss_out=""
    if _godns_is_ss_fixture; then
        fix_flag="1"
        if [ -z "$ss_out" ] && ! _godns_has_dnat_fixture; then
            printf ''
            return 0
        fi
    else
        fix_flag="0"
    fi
    cmd_args=("$GODNS_IPMAP_PY" check-port "$port" "$ip")
    if [ -n "$ignore_pids" ]; then
        cmd_args+=(--ignore-pid "$ignore_pids")
    fi
    who=$(GODNS_IPMAP_FIXTURE="$fix_flag" \
          GOKASKAD_STATE_PATH="$GOKASKAD_STATE_PATH" \
          GODNS_IPMAP_SS_OUT="$ss_out" \
          python3 "${cmd_args[@]}" 2>/dev/null) || who=""
    who="${who%%$'\n'*}"
    printf '%s' "$who"
    return 0
}

# Returns 0 if something already listens on the TCP port across configured
# dual-family bind targets (or on explicit $2 when passed).
port_in_use() {
    local port="${1:-}" bip="" eff6="" v4_target=""
    if [ "$#" -ge 2 ]; then
        port_in_use_on_ip "$port" "$2" "${3:-}"
        return $?
    fi
    valid_port "$port" || return 1
    bip=$(godns_bind_ip) || bip=""
    eff6=$(godns_effective_bind_ip6) || eff6=""
    if [ "$bip" != "none" ]; then
        if [ -z "$bip" ] && [ -z "$eff6" ]; then
            # Check explicit bind_ip6="none" (IPv4-only 0.0.0.0) vs default wildcard
            if [ "$(godns_bind_ip6)" = "none" ]; then
                v4_target="0.0.0.0"
            else
                v4_target="0.0.0.0"
            fi
        else
            v4_target="${bip:-0.0.0.0}"
        fi
        if port_in_use_on_ip "$port" "$v4_target"; then
            return 0
        fi
    fi
    if [ -n "$eff6" ] && [ "$eff6" != "none" ]; then
        if port_in_use_on_ip "$port" "$eff6"; then
            return 0
        fi
    fi
    return 1
}

# Who holds it — "nginx (pid=123)" or "" if unknown (prioritizes foreign owners over dnsdist).
port_owner() {
    local port="${1:-}" bip="" eff6="" v4_target="" w4="" w6=""
    if [ "$#" -ge 2 ]; then
        port_owner_on_ip "$port" "$2" "${3:-}"
        return 0
    fi
    valid_port "$port" || { printf ''; return 0; }
    bip=$(godns_bind_ip) || bip=""
    eff6=$(godns_effective_bind_ip6) || eff6=""
    if [ "$bip" != "none" ]; then
        v4_target="${bip:-0.0.0.0}"
        w4=$(port_owner_on_ip "$port" "$v4_target") || w4=""
    fi
    if [ -n "$eff6" ] && [ "$eff6" != "none" ]; then
        w6=$(port_owner_on_ip "$port" "$eff6") || w6=""
    fi
    if [ -n "$w4" ]; then
        case "$w4" in
            *dnsdist*)
                if [ -n "$w6" ]; then
                    case "$w6" in
                        *dnsdist*) ;;
                        *) printf '%s' "$w6"; return 0 ;;
                    esac
                fi
                ;;
        esac
        printf '%s' "$w4"
        return 0
    fi
    printf '%s' "$w6"
    return 0
}

# First free TCP port on <ip> from candidate list; empty (rc 1) if all taken.
first_free_port_on_ip() {
    local ip="${1:-}" p=""
    [ "$#" -ge 1 ] && shift
    for p in "$@"; do
        if [ -z "$ip" ]; then
            port_in_use "$p" || { printf '%s' "$p"; return 0; }
        else
            port_in_use_on_ip "$p" "$ip" || { printf '%s' "$p"; return 0; }
        fi
    done
    return 1
}

# First free TCP port across configured bind_ip + bind_ip6; empty if all taken.
first_free_port() {
    local p=""
    for p in "$@"; do
        port_in_use "$p" || { printf '%s' "$p"; return 0; }
    done
    return 1
}

# Structured IP / port / neighbour map (JSON and TSV) via read-only lib/ipmap.py.
godns_ip_map_json() {
    GODNS_CONFIG="$GODNS_CONFIG" \
    GOVLESS_CONFIG_PATH="$GOVLESS_CONFIG_PATH" \
    GOTELEGRAM_CONFIG_PATH="$GOTELEGRAM_CONFIG_PATH" \
    GOAMNEZIA_CONFIG_PATH="$GOAMNEZIA_CONFIG_PATH" \
    GOKASKAD_STATE_PATH="$GOKASKAD_STATE_PATH" \
    GOKASKAD_CONFIG_PATH="$GOKASKAD_CONFIG_PATH" \
    TELEMT_CONFIG_PATH="$TELEMT_CONFIG_PATH" \
    XUI_DB_PATH="$XUI_DB_PATH" \
    python3 "$GODNS_IPMAP_PY" json "$@"
}

godns_ip_map_tsv() {
    GODNS_CONFIG="$GODNS_CONFIG" \
    GOVLESS_CONFIG_PATH="$GOVLESS_CONFIG_PATH" \
    GOTELEGRAM_CONFIG_PATH="$GOTELEGRAM_CONFIG_PATH" \
    GOAMNEZIA_CONFIG_PATH="$GOAMNEZIA_CONFIG_PATH" \
    GOKASKAD_STATE_PATH="$GOKASKAD_STATE_PATH" \
    GOKASKAD_CONFIG_PATH="$GOKASKAD_CONFIG_PATH" \
    TELEMT_CONFIG_PATH="$TELEMT_CONFIG_PATH" \
    XUI_DB_PATH="$XUI_DB_PATH" \
    python3 "$GODNS_IPMAP_PY" tsv "$@"
}

# Echoes a free dedicated public IPv4 (with :443 free) when the server has 2+
# public IPv4s and goDNS currently runs on doh_port != 443 or wildcard bind_ip.
# Returns 0 with the recommended IP on stdout when an upgrade opportunity exists.
godns_multi_ip_free_443() {
    local cur_doh="" cur_bip="" map_json="" cand=""
    cur_doh=$(config_get doh_port "") || cur_doh=""
    [ -n "$cur_doh" ] || return 1
    cur_bip=$(godns_bind_ip 2>/dev/null) || cur_bip=""
    case "$cur_bip" in all|ALL|'*') cur_bip="" ;; esac
    if [ "$cur_doh" = "443" ] && [ -n "$cur_bip" ] && [ "$cur_bip" != "none" ]; then
        return 1
    fi
    map_json=$(godns_ip_map_json 2>/dev/null) || return 1
    [ -n "$map_json" ] || return 1
    cand=$(printf '%s' "$map_json" | python3 -c '
import json, sys
cur_doh, cur_bip = sys.argv[1], sys.argv[2]
try:
    doc = json.loads(sys.stdin.read())
except Exception:
    sys.exit(1)
if not isinstance(doc, dict):
    sys.exit(1)
hint = doc.get("multi_ip_hint")
if isinstance(hint, dict):
    if not hint.get("has_multiple_public_v4"):
        sys.exit(1)
    rec = str(hint.get("recommended_dedicated_ip") or "").strip()
    free_list = hint.get("free_dedicated_ips") or []
    cand = rec or (str(free_list[0]).strip() if free_list else "")
    if cand and not (cur_doh == "443" and cand == cur_bip):
        sys.stdout.write(cand)
        sys.exit(0)
    sys.exit(1)
ips = doc.get("ips")
if not isinstance(ips, list):
    sys.exit(1)
pub_v4 = [
    x for x in ips
    if isinstance(x, dict)
    and str(x.get("family") or "") == "4"
    and x.get("is_public", True)
]
if len(pub_v4) < 2:
    sys.exit(1)
free_sec = [str(x.get("ip") or "").strip() for x in pub_v4 if x.get("verdict_443") == "free" and not x.get("is_primary")]
free_any = [str(x.get("ip") or "").strip() for x in pub_v4 if x.get("verdict_443") == "free"]
cand = next((x for x in (free_sec + free_any) if x), "")
if cand and not (cur_doh == "443" and cand == cur_bip):
    sys.stdout.write(cand)
    sys.exit(0)
sys.exit(1)
' "$cur_doh" "$cur_bip" 2>/dev/null) || return 1
    [ -n "$cand" ] || return 1
    printf '%s' "$cand"
    return 0
}

valid_port() {
    local p="$1"
    case "$p" in ''|*[!0-9]*) return 1 ;; esac
    [ "$p" -ge 1 ] && [ "$p" -le 65535 ]
}

valid_domain() {
    [[ "$1" =~ ^[a-zA-Z0-9]([a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?(\.[a-zA-Z0-9]([a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?)+$ ]]
}

# ── IP-литералы ─────────────────────────────────────────────────────────
# Движок прибивает каждый апстрим к ЛИТЕРАЛЬНОМУ IP (см. контракт в
# lib/engines/dnsdist.sh): dnsdist в address имя не разрешает, а нам и не
# надо — так резолвер стартует без единого открытого :53 «на разогрев».
# Свой апстрим человек вводит именем; имя разрешаем при добавлении, а в
# запись кладём адрес. Проверка здесь — чистый bash, без python на каждую
# запись при рендере.
valid_ip4() {
    local ip="${1:-}" a="" b="" c="" d="" o=""
    [[ "$ip" =~ ^[0-9]{1,3}(\.[0-9]{1,3}){3}$ ]] || return 1
    IFS=. read -r a b c d <<< "$ip"
    for o in "$a" "$b" "$c" "$d"; do
        [ "$o" -le 255 ] || return 1
    done
    return 0
}
valid_ip6() {
    local ip="${1:-}" rest=""
    case "$ip" in *:*:*) ;; *) return 1 ;; esac
    [[ "$ip" =~ ^[0-9A-Fa-f:.]{2,45}$ ]] || return 1
    case "$ip" in *:::*) return 1 ;; esac
    # «::» допустимо не больше одного раза.
    rest="${ip//::/}"
    [ $(( ${#ip} - ${#rest} )) -le 2 ] || return 1
    return 0
}
valid_ip() { valid_ip4 "$1" || valid_ip6 "$1"; }

# Приватный адрес: RFC 1918, CGNAT, loopback, link-local, ULA. Нужен ровно для
# одной фразы — «обычный DNS к 10.0.0.53 остаётся внутри вашей сети», в
# отличие от открытого текста в интернет.
godns_ip_is_private() {
    case "${1:-}" in
        10.*|127.*|192.168.*|169.254.*)                 return 0 ;;
        172.1[6-9].*|172.2[0-9].*|172.3[01].*)          return 0 ;;
        100.6[4-9].*|100.[7-9][0-9].*|100.1[01][0-9].*|100.12[0-7].*) return 0 ;;
        ::1|[fF][cCdD]*|[fF][eE][89aAbB]*)              return 0 ;;
    esac
    return 1
}

# True (rc 0) when IP literal is publicly routable (excludes RFC1918, CGNAT,
# loopback, link-local, ULA, multicast, unspecified).
godns_ip_is_public() {
    local ip="${1:-}"
    valid_ip "$ip" || return 1
    if valid_ip4 "$ip"; then
        case "$ip" in
            0.*|10.*|127.*|169.254.*|192.168.*|198.1[89].*) return 1 ;;
            172.1[6-9].*|172.2[0-9].*|172.3[01].*)          return 1 ;;
            100.6[4-9].*|100.[7-9][0-9].*|100.1[01][0-9].*|100.12[0-7].*) return 1 ;;
            22[4-9].*|23[0-9].*|24[0-9].*|25[0-5].*)        return 1 ;;
        esac
        return 0
    fi
    case "$ip" in
        '::'|'::1'|[fF][cCdD]*|[fF][eE][89aAbBcCdDeEfF]*|[fF][fF]*) return 1 ;;
    esac
    return 0
}

_godns_is_virtual_iface() {
    local low=""
    low=$(printf '%s' "${1:-}" | tr 'A-Z' 'a-z')
    case "$low" in
        ''|lo|*warp*|docker*|br-*|veth*|virbr*|cni*|cbr*|flannel*|cali*|cilium*|weave*|vxlan*|kube*) return 0 ;;
        lxc*|lxd*|incus*|podman*|tun*|tap*|ip6tnl*|sit*|gre*|erspan*|ipsec*|vti*|xfrm*)              return 0 ;;
        wg*|awg*|kawg*|kgw*|tailscale*|zt*|nebula*|ppp*|vpns*|ifb*|dummy*|macvtap*)                  return 0 ;;
    esac
    return 1
}

# Print "public_ip|priv_ip|priv_iface|first_ip6" from non-virtual host NICs.
_godns_scan_local_ips() {
    local addr_out="" ipmap_dir="" fix_flag="0"
    if _godns_is_addr_fixture; then
        fix_flag="1"
    fi
    if [ "${GODNS_IPMAP_ADDR_OUT+set}" = "set" ]; then
        addr_out="$GODNS_IPMAP_ADDR_OUT"
    elif command -v ip >/dev/null 2>&1; then
        addr_out=$(ip -o addr show scope global 2>/dev/null) || addr_out=""
    fi
    [ -n "$addr_out" ] || { printf '|||'; return 0; }
    ipmap_dir="$(dirname "$GODNS_IPMAP_PY")"
    GODNS_IPMAP_FIXTURE="$fix_flag" GODNS_IPMAP_ADDR_OUT="$addr_out" PYTHONPATH="$ipmap_dir" python3 - <<'PY' 2>/dev/null || printf '|||'
import ipmap, sys
ips, _ = ipmap.discover_addresses()
pub4 = next((x["ip"] for x in ips if x["family"] == 4 and x.get("is_public")), "")
priv4_ent = next((x for x in ips if x["family"] == 4 and not x.get("is_public")), None)
priv4 = priv4_ent["ip"] if priv4_ent else ""
priv_if = priv4_ent["iface"] if priv4_ent else ""
pub6 = next((x["ip"] for x in ips if x["family"] == 6 and x.get("is_public")), "")
sys.stdout.write(f"{pub4}|{priv4}|{priv_if}|{pub6}")
PY
    return 0
}

# Имя → адреса, по одному в строке, IPv4 первыми. Через getaddrinfo самой
# системы: это единственный резолвер, который есть на любой машине до
# того, как goDNS настроен. Пусто — не разрешилось.
#
# Порядок — ОТСОРТИРОВАННЫЙ, а не как отдал резолвер. ГРАБЛИ с живого
# сервера: dns.google при пробе разрешился в 8.8.4.4, при записи — в
# 8.8.8.8 (round-robin у резолвера), и строка «имя → адрес» на экране
# расходилась с адресом в таблице. Первый адрес обязан быть одним и тем же
# в двух вызовах подряд.
godns_resolve_host() {
    local name="${1:-}"
    [ -n "$name" ] || return 1
    python3 - "$name" <<'RES' 2>/dev/null
import ipaddress, socket, sys
name = sys.argv[1]
seen, v4, v6 = set(), [], []
try:
    for fam, _t, _p, _c, sa in socket.getaddrinfo(name, 53, type=socket.SOCK_DGRAM):
        ip = sa[0]
        if ip in seen:
            continue
        seen.add(ip)
        (v4 if fam == socket.AF_INET else v6).append(ip)
except OSError:
    pass
key = lambda a: int(ipaddress.ip_address(a))
for ip in sorted(v4, key=key) + sorted(v6, key=key):
    print(ip)
RES
}

# ── Server IP ───────────────────────────────────────────────────────────
get_server_ip() {
    local route_line="" r_ip="" r_dev="" scan="" pub4="" priv4="" priv_if="" pub6="" ext_ip=""
    local -a curl_if=()
    if command -v ip >/dev/null 2>&1 || [ "${GODNS_IPMAP_ROUTE_OUT+set}" = "set" ]; then
        if [ "${GODNS_IPMAP_ROUTE_OUT+set}" = "set" ]; then
            route_line="$GODNS_IPMAP_ROUTE_OUT"
        else
            route_line=$(ip -4 route get 1.1.1.1 2>/dev/null) || route_line=""
        fi
        route_line="${route_line%%$'\n'*}"
        r_ip=$(sed -n 's/.*src \([0-9.]*\).*/\1/p' <<< "$route_line") || r_ip=""
        r_dev=$(sed -n 's/.*dev \([^[:space:]]*\).*/\1/p' <<< "$route_line") || r_dev=""
    fi
    if [ -n "$r_ip" ] && valid_ip4 "$r_ip" && godns_ip_is_public "$r_ip"; then
        if [ -z "$r_dev" ] || ! _godns_is_virtual_iface "$r_dev"; then
            printf '%s' "$r_ip"
            return 0
        fi
    fi

    scan=$(_godns_scan_local_ips) || scan="|||"
    IFS='|' read -r pub4 priv4 priv_if pub6 <<< "$scan"
    if [ -n "$pub4" ] && valid_ip4 "$pub4"; then
        printf '%s' "$pub4"
        return 0
    fi

    if [ "${GODNS_OFFLINE_TESTS:-0}" != "1" ] && command -v curl >/dev/null 2>&1; then
        if [ -n "$priv_if" ]; then
            curl_if=(--interface "$priv_if")
        elif [ -n "$r_dev" ] && _godns_is_virtual_iface "$r_dev"; then
            # Default route goes through a WARP/VPN tunnel and no physical NIC IPv4 was found.
            curl_if=()
            r_ip=""
        fi
        if [ -z "$r_dev" ] || ! _godns_is_virtual_iface "$r_dev" || [ "${#curl_if[@]}" -gt 0 ]; then
            ext_ip=$(curl -4 -fsS --max-time 4 "${curl_if[@]}" https://api.ipify.org 2>/dev/null || true)
            ext_ip="${ext_ip//[[:space:]]/}"
            if valid_ip4 "$ext_ip" && godns_ip_is_public "$ext_ip"; then
                printf '%s' "$ext_ip"
                return 0
            fi
        fi
    fi

    if [ -n "$priv4" ] && valid_ip4 "$priv4"; then
        printf '%s' "$priv4"
        return 0
    fi
    if [ -n "$r_ip" ] && valid_ip4 "$r_ip" && { [ -z "$r_dev" ] || ! _godns_is_virtual_iface "$r_dev"; }; then
        printf '%s' "$r_ip"
        return 0
    fi
    printf ''
    return 0
}

# Concrete IPv4 bind_ip when configured, concrete IPv6 on IPv6-only bind_ip="none",
# otherwise primary server IPv4.
godns_effective_server_ip() {
    local bip="" bip6="" scan="" pub4="" priv4="" priv_if="" pub6=""
    bip=$(godns_bind_ip) || bip=""
    if [ -n "$bip" ] && [ "$bip" != "none" ] && valid_ip4 "$bip"; then
        printf '%s' "$bip"
        return 0
    fi
    if [ "$bip" = "none" ]; then
        bip6=$(godns_bind_ip6) || bip6=""
        if [ -n "$bip6" ] && [ "$bip6" != "none" ] && [ "$bip6" != "all" ] && valid_ip6 "$bip6"; then
            printf '%s' "$bip6"
            return 0
        fi
        scan=$(_godns_scan_local_ips) || scan="|||"
        IFS='|' read -r pub4 priv4 priv_if pub6 <<< "$scan"
        if [ -n "$pub6" ] && valid_ip6 "$pub6"; then
            printf '%s' "$pub6"
            return 0
        fi
    fi
    get_server_ip
}

# Best public IP for external DNS record hints, SSH tunnel commands, and client snippets.
godns_public_ip() {
    local bip="" bip6="" ext_ip="" scan="" pub4="" priv4="" priv_if="" pub6="" srv_ip=""
    bip=$(godns_bind_ip) || bip=""
    if [ -n "$bip" ] && [ "$bip" != "none" ] && valid_ip4 "$bip"; then
        if godns_ip_is_public "$bip"; then
            printf '%s' "$bip"
            return 0
        fi
        if [ "${GODNS_OFFLINE_TESTS:-0}" != "1" ] && command -v curl >/dev/null 2>&1; then
            ext_ip=$(curl -4 -fsS --max-time 4 --interface "$bip" https://api.ipify.org 2>/dev/null || true)
            ext_ip="${ext_ip//[[:space:]]/}"
            if valid_ip4 "$ext_ip" && godns_ip_is_public "$ext_ip"; then
                printf '%s' "$ext_ip"
                return 0
            fi
        fi
        scan=$(_godns_scan_local_ips) || scan="|||"
        IFS='|' read -r pub4 priv4 priv_if pub6 <<< "$scan"
        if [ -n "$pub4" ] && valid_ip4 "$pub4"; then
            printf '%s' "$pub4"
            return 0
        fi
        srv_ip=$(get_server_ip) || srv_ip=""
        if [ -n "$srv_ip" ]; then
            printf '%s' "$srv_ip"
            return 0
        fi
        printf '%s' "$bip"
        return 0
    fi
    if [ "$bip" = "none" ]; then
        bip6=$(godns_bind_ip6) || bip6=""
        if [ -n "$bip6" ] && [ "$bip6" != "none" ] && [ "$bip6" != "all" ] && valid_ip6 "$bip6"; then
            printf '%s' "$bip6"
            return 0
        fi
        scan=$(_godns_scan_local_ips) || scan="|||"
        IFS='|' read -r pub4 priv4 priv_if pub6 <<< "$scan"
        if [ -n "$pub6" ] && valid_ip6 "$pub6"; then
            printf '%s' "$pub6"
            return 0
        fi
    fi
    get_server_ip
}

# ── Random secret path ──────────────────────────────────────────────────
# NB: `tr … | head -c N` looks obvious and is wrong — head closes the pipe,
# tr dies on SIGPIPE, and under `set -o pipefail` the whole substitution
# Границы секретного пути DoH. Восемь символов — не вкус, а порог:
# точная сверка пути в dnsdist есть ЕДИНСТВЕННОЕ, что отличает наш
# резолвер от открытого, и короткий путь подбирается перебором.
GODNS_DOH_PATH_MIN="${GODNS_DOH_PATH_MIN:-8}"
GODNS_DOH_PATH_MAX="${GODNS_DOH_PATH_MAX:-64}"

# Годен ли секретный путь DoH.
# stdout: причина отказа машинным словом (short|long|chars) — вызывающий
# сам решает, что сказать человеку. rc 0 — годен.
godns_doh_path_ok() {
    local p="${1:-}"
    p="${p#/}"
    case "$p" in
        ''|*[!A-Za-z0-9_/-]*) printf 'chars'; return 1 ;;
    esac
    if [ "${#p}" -lt "$GODNS_DOH_PATH_MIN" ]; then printf 'short'; return 1; fi
    if [ "${#p}" -gt "$GODNS_DOH_PATH_MAX" ]; then printf 'long';  return 1; fi
    return 0
}

# returns non-zero. `cut -c1-N` drains its input instead, so no signal.
random_path() {
    local n="${1:-12}" out=""
    out=$(LC_ALL=C head -c 512 /dev/urandom 2>/dev/null \
          | LC_ALL=C tr -dc 'A-Za-z0-9' 2>/dev/null \
          | cut -c1-"$n") || out=""
    if [ "${#out}" -lt "$n" ]; then
        out=$(python3 -c "import secrets,sys;sys.stdout.write(secrets.token_urlsafe(64).replace('-','').replace('_','')[:${n}])" 2>/dev/null) || out=""
    fi
    printf '%s' "$out"
}

# ── Temp file bookkeeping ───────────────────────────────────────────────
# ГРАБЛИ: почти каждый вызов — `f=$(godns_mktemp)`, то есть подоболочка.
# Пополнение массива GODNS_TMP_FILES умирало вместе с ней, cleanup при
# выходе не удалял НИЧЕГО, и /tmp зарастал файлами godns.* (замечено 30+
# на живом стенде). Поэтому в имя зашит PID главного процесса: `$$` внутри
# $( ) — это PID родителя, и уборка по глобу /tmp/godns.<pid>.* находит
# файлы независимо от того, в какой оболочке они родились.
GODNS_TMP_FILES=()
godns_mktemp() {
    local f
    f=$(mktemp "/tmp/godns.$$.XXXXXX") || return 1
    GODNS_TMP_FILES+=("$f")
    printf '%s' "$f"
}
cleanup_temp_files() {
    local f
    for f in "${GODNS_TMP_FILES[@]:-}"; do
        [ -n "$f" ] && rm -f "$f" 2>/dev/null
    done
    rm -f "/tmp/godns.$$."* 2>/dev/null || true
    return 0
}

# ── Единая склейка публичного адреса DoH ────────────────────────────────
# Собирать «https://…:порт/» + путь в трёх местах руками означало три разных
# соглашения про ведущий слэш. Путь в config.json хранится БЕЗ слэша,
# слэш добавляется ровно здесь и в отрендеренном Lua.
# Optional $1 overrides subpath (e.g. "dns/<user_token>"); port 443 is omitted.
godns_doh_url() {
    local sub="${1:-}" d="" cm="" ch="" host="" p="" port=""
    _godns_cfg_cache_ensure "$GODNS_CONFIG" || true
    cm=$(config_get cert_mode "") || cm=""
    d=$(config_get domain "") || d=""
    ch=$(config_get cert_host "") || ch=""
    port=$(config_get doh_port "") || port=""
    if [ "$#" -ge 1 ]; then
        p="$sub"
    else
        p=$(config_get doh_path "") || p=""
    fi
    p="${p#/}"
    if [ "$cm" = "ip" ]; then
        host="$ch"
        if [ -z "$host" ] && declare -F godns_public_ip >/dev/null 2>&1; then
            host=$(godns_public_ip 2>/dev/null) || host=""
        fi
    elif [ -n "$d" ]; then
        host="$d"
    elif [ -n "$ch" ]; then
        host="$ch"
    fi
    [ -n "$host" ] && [ -n "$port" ] || { printf ''; return 1; }
    case "$host" in
        \[*\]) ;;
        *:*)   host="[${host}]" ;;
    esac
    if [ "$port" = "443" ]; then
        printf 'https://%s/%s' "$host" "$p"
    else
        printf 'https://%s:%s/%s' "$host" "$port" "$p"
    fi
    return 0
}

# ── Долгая операция с признаками жизни ──────────────────────────────────
# ГРАБЛИ: `apt_q update >/dev/null 2>&1` на свежем сервере молчит до десяти
# минут — ровно столько DPkg::Lock::Timeout ждёт, пока unattended-upgrades
# (он стартует сам на первой загрузке) отпустит блокировку dpkg. Оператор
# видит замерший экран и делает единственный доступный вывод: «зависло».
# Молчание дольше пары секунд обязано показывать, что процесс жив и чего
# именно он ждёт.
# Третий аргумент-флаг не заводим: подсказку про apt показываем только
# тогда, когда мы и правда ждём apt. Иначе «ждём, пока система доустановит
# обновления» приписывается ЛЮБОЙ долгой операции — на живом сервере эта
# фраза висела рядом с проверкой сертификата, к apt отношения не имеющей,
# и уводила диагностику в сторону.
run_with_progress() {
    local msg="$1"; shift
    local is_apt="no"
    case "${1:-}" in apt_q|apt-get|apt|dpkg) is_apt="yes" ;; esac
    # Куда положить ВЫВОД КОМАНДЫ. По умолчанию — во временный файл, он
    # нужен только чтобы показать хвост при провале, и стирается в конце.
    #
    # ГРАБЛИ: вызывающие писали `run_with_progress … cmd >"$log" 2>&1`,
    # думая, что ловят вывод команды. Ловили спиннер: сам вывод уходил
    # СЮДА и удалялся. В /opt/godns/certbot-issue.log вместо строк certbot
    # лежала километровая строка из \r и \033[2K, а экран при этом молчал
    # всё время выпуска — спиннер-то уехал в файл. Обещание «лог живёт и
    # переживает выход» не выполнялось.
    #
    # Кому нужен настоящий вывод — передаёт путь через GODNS_PROGRESS_LOG:
    # тогда файл наш не стирает, а спиннер остаётся на экране.
    local log pid rc=0 sec=0 hint="" keep="no"
    if [ -n "${GODNS_PROGRESS_LOG:-}" ] && : > "${GODNS_PROGRESS_LOG}" 2>/dev/null; then
        log="$GODNS_PROGRESS_LOG"; keep="yes"
    else
        log=$(godns_mktemp) || log="/tmp/godns-progress.$$"
    fi

    "$@" >"$log" 2>&1 &
    pid=$!

    printf '  %b %s' "${CYAN}⋯${NC}" "$msg" >&2
    while kill -0 "$pid" 2>/dev/null; do
        sleep 1
        sec=$((sec + 1))
        # После пяти секунд объясняем, чего ждём: молчаливый счётчик и сам
        # по себе лучше пустоты, но причина полезнее.
        hint=""
        if [ "$is_apt" = "yes" ] && [ "$sec" -ge 5 ] && _apt_is_busy; then
            hint=" — $(t wait_apt_lock)"
        fi
        # Крутящийся знак важнее счётчика: он доказывает, что процесс жив,
        # даже когда секунды идут медленно. Само слово «ждите» обязательно —
        # без него счётчик читается как «сколько уже висит».
        # ГРАБЛИ: цвета в проекте хранятся как ЛИТЕРАЛЬНЫЕ последовательности
        # («\033[0;36m»), потому что весь вывод идёт через echo -e. В printf
        # их разворачивает только %b — с %s оператор увидит на экране сам
        # текст «\033[2m» вместо тусклого шрифта.
        local spin_i=$(( sec % 4 )) spin
        case "$spin_i" in 0) spin="|" ;; 1) spin="/" ;; 2) spin="-" ;; *) spin="\\" ;; esac
        # ГРАБЛИ: строка длиннее ширины терминала ПЕРЕНОСИТСЯ, \r после
        # этого возвращает курсор в начало ВТОРОЙ строки, \033[2K чистит
        # только её — и спиннер начинает штабелевать строки: на живом
        # стенде в 80 колонок «Установка dnsdist … ждём, пока система…»
        # оставляла по строке на каждую секунду. Обрезаем видимый хвост
        # по СИМВОЛАМ (str_width считает их, а не байты) под ширину.
        local cols line
        cols=$( { tput cols; } 2>/dev/null ) || cols=""
        case "$cols" in ''|*[!0-9]*) cols="${COLUMNS:-80}" ;; esac
        line="${msg}  $(t wait_please)  ⏱ ${sec}s${hint}"
        while [ "$(str_width "$line")" -gt $((cols - 5)) ] && [ -n "$line" ]; do
            line="${line%?}"
        done
        printf '\r\033[2K  %b%s%b %s' "$CYAN" "$spin" "$NC" "$line" >&2
    done
    wait "$pid" || rc=$?

    printf '\r\033[2K' >&2
    if [ "$rc" -eq 0 ]; then
        log_success "$(printf '%s' "$msg")"
    else
        log_error "$(printf '%s' "$msg")"
        tail -n 12 "$log" >&2 2>/dev/null || true
    fi
    [ "$keep" = "yes" ] || rm -f "$log" 2>/dev/null || true
    return "$rc"
}

# Держит ли кто-то apt/dpkg прямо сейчас.
_apt_is_busy() {
    local f
    for f in /var/lib/dpkg/lock-frontend /var/lib/dpkg/lock /var/cache/apt/archives/lock; do
        [ -e "$f" ] || continue
        if command -v fuser >/dev/null 2>&1 && fuser "$f" >/dev/null 2>&1; then return 0; fi
    done
    systemctl is-active --quiet unattended-upgrades.service 2>/dev/null && return 0
    systemctl is-active --quiet apt-daily.service 2>/dev/null && return 0
    systemctl is-active --quiet apt-daily-upgrade.service 2>/dev/null && return 0
    return 1
}

# ── Ширина строки в СИМВОЛАХ, а не в байтах ─────────────────────────────
# ${#s} считает байты, когда LANG не выставлен (sudo -i на минимальном
# образе, запуск из systemd), и кириллица — два байта на букву. Приём:
# под LC_ALL=C выбросить продолжающие байты UTF-8 (10xxxxxx) и посчитать
# остаток — это и есть число символов, независимо от локали.
str_width() {
    local LC_ALL=C
    local s="${1:-}"
    s="${s//[$'\x80'-$'\xbf']/}"
    printf '%s' "${#s}"
    return 0
}

# ── Мягкий перенос длинной строки ───────────────────────────────────────
# Терминал переносит ЖЁСТКО: хвост уезжает в колонку 0, и дерево отчёта
# самопроверки («└ нота») ломается — продолжение выглядит как отдельная
# запись верхнего уровня. Переносим сами, по пробелам, с отступом.
#
#   str_wrap <ширина> <отступ продолжения> <текст>
#
# Первая строка печатается БЕЗ отступа: её префикс ставит вызывающий
# («        └ »). Каждая следующая — с указанным числом пробелов.
#
# Слово длиннее ширины не режем: это всегда адрес или путь, и разорванный
# пополам он перестаёт копироваться мышью. Такая строка вылезет — но одна,
# а не весь хвост абзаца.
#
# Глоббинг на время разбора выключаем: нота вроде «пути *.gz не отвечают»
# иначе развернётся в список файлов текущего каталога.
# Ширину меряем ВНУТРИ, без вызова str_width: тот живёт в $( ), то есть
# подоболочка на КАЖДОЕ слово. На отчёте самопроверки это сотни форков на
# ровном месте. `local LC_ALL=C` переводит все подстановки в байты, и приём
# со снятием продолжающих байт UTF-8 даёт число символов прямо здесь.
# Печатаем при этом ИСХОДНУЮ строку, а не обрезанную копию.
str_wrap() {
    local LC_ALL=C
    local w="${1:-70}" ind="${2:-0}" s="${3:-}"
    local line="" word="" cand="" bare="" pad="" n=0 first=1 had_f=0
    case "$w"   in ''|*[!0-9]*) w=70 ;; esac
    case "$ind" in ''|*[!0-9]*) ind=0 ;; esac
    if [ "$w" -lt 20 ]; then w=20; fi

    n="$ind"
    while [ "$n" -gt 0 ]; do pad="${pad} "; n=$((n - 1)); done

    case "$-" in *f*) had_f=1 ;; esac
    set -f
    for word in $s; do
        if [ -z "$line" ]; then
            line="$word"
            continue
        fi
        cand="${line} ${word}"
        bare="${cand//[$'\x80'-$'\xbf']/}"
        if [ "${#bare}" -le "$w" ]; then
            line="$cand"
        else
            if [ "$first" -eq 1 ]; then printf '%s\n' "$line"; first=0
            else                        printf '%s%s\n' "$pad" "$line"; fi
            line="$word"
        fi
    done
    if [ "$had_f" -eq 0 ]; then set +f; fi

    if [ -n "$line" ]; then
        if [ "$first" -eq 1 ]; then printf '%s' "$line"
        else                        printf '%s%s' "$pad" "$line"; fi
    fi
    return 0
}

# ── Колонка «подпись → значение» ────────────────────────────────────────
# Выравнивание одно на продукт. Отступы, забитые пробелами вручную под
# длину РУССКОЙ подписи, разъезжаются при переводе: «Version:» на символ
# длиннее «Версия:», «Days left:» на четыре короче «Осталось дней:».
# Пять таких блоков давали пять разных колонок в каждом из двух языков.
#
# Ширина по умолчанию — 14: самая длинная подпись главного экрана
# («Пользователи:», 13 символов) помещается с зазором, и все значения
# выравниваются по одной вертикали.
GODNS_LBL_W="${GODNS_LBL_W:-14}"

# pad_label <текст> [ширина] [trunc]
# Выравнивание по числу UTF-8 символов; при третьем аргументе trunc/yes/1
# длинная строка безопасно усекается по символам с многоточием «…».
pad_label() {
    local s="${1:-}" w="${2:-${GODNS_LBL_W:-14}}" trunc="${3:-}" sw=0 n=0
    case "$w" in ''|*[!0-9]*) w=14 ;; esac
    sw=$(str_width "$s")
    if [ "$sw" -gt "$w" ] && [ "$w" -gt 0 ]; then
        case "$trunc" in
            trunc|yes|1)
                if [ "$w" -le 1 ]; then
                    s="…"
                else
                    s=$(python3 -c 'import sys; s,w=sys.argv[1],int(sys.argv[2]); sys.stdout.write(s[:w-1]+"…" if len(s)>w else s)' "$s" "$w" 2>/dev/null) || s="${s:0:$((w - 1))}…"
                fi
                sw=$(str_width "$s")
                ;;
        esac
    fi
    n=$(( w - sw ))
    printf '%s' "$s"
    if [ "$n" -gt 0 ]; then printf '%*s' "$n" ""; fi
    return 0
}

# Format non-negative integer with space thousands separator (267847 -> 267 847).
fmt_thousands() {
    local s="${1:-0}" out=""
    case "$s" in
        ''|*[!0-9]*) printf '%s' "$s"; return 0 ;;
    esac
    while [ "${#s}" -gt 3 ]; do
        out=" ${s: -3}${out}"
        s="${s:0:${#s}-3}"
    done
    printf '%s%s' "$s" "$out"
    return 0
}

# kv_row <подпись БЕЗ двоеточия> <значение с цветом> [ширина колонки]
# Двоеточие ставит эта функция — иначе половина подписей в каталоге строк
# была бы с ним, половина без, и разнобой уехал бы в перевод.
kv_row() {
    printf '  %s %b\n' "$(pad_label "${1}:" "${3:-${GODNS_LBL_W:-14}}")" "$2"
    return 0
}

# ── Снимок конфига на время мастера ─────────────────────────────────────
# Мастер пишет config_set на каждом шаге сразу. Если оператор отказался на
# подтверждении или прервал мастер, настройки уже изменены, а служба живёт
# по старым — панель начинает показывать адрес, которого нет. Снимок и
# откат делают отказ по-настоящему безвредным.
_wizard_snapshot_config() {
    GODNS_CFG_SNAPSHOT=""
    [ -f "$GODNS_CONFIG" ] || return 0
    local f; f=$(godns_mktemp) || return 0
    cp -a "$GODNS_CONFIG" "$f" 2>/dev/null && GODNS_CFG_SNAPSHOT="$f"
    return 0
}

_wizard_restore_config() {
    [ -n "${GODNS_CFG_SNAPSHOT:-}" ] || return 0
    [ -f "$GODNS_CFG_SNAPSHOT" ] || return 0
    if cp -a "$GODNS_CFG_SNAPSHOT" "$GODNS_CONFIG" 2>/dev/null; then
        _godns_cfg_cache_invalidate
        log_dim "$(t wiz_config_restored)"
    fi
    return 0
}

# ── Отпечаток применённой конфигурации ──────────────────────────────────
# Единственный способ отличить «настроено» от «работает»: запомнить, с
# какими значениями служба была поднята, и сверять. Без этого расхождение
# видно только когда клиент жалуется, что DNS не работает.
#
# Набор полей = всё, что влияет на отрендеренный конфиг движка. Раньше тут
# было шесть «главных» полей, и правка cert_path/acl/plain_listen руками в
# config.json (шапка dnsdist.conf прямо предлагает «меняйте config.json»)
# не зажигала «есть непринятые изменения» — панель молчала о расхождении.
# ГРАБЛИ: эта функция сначала жила в lib/bot.sh, а зовут её ОБА приложения —
# и бот, и панель. В godns.sh подключены оба модуля, поэтому меню работало;
# а веб-мост подключает только webui.sh, и там она превращалась в
# «command not found» ровно в тот момент, когда панель пыталась обновиться.
# ── Отпечаток исходников установленного приложения ─────────────────────
# Отпечаток исходников приложения: имя+содержимое всех файлов, что мы
# копируем. sha256sum есть не везде, openssl — есть.
godns_app_fingerprint() {   # <каталог-источник> [расширения…]
    local src="$1"; shift
    [ -d "$src" ] || return 1
    find "$src" -type f \( -name '*.py' -o -name '*.js' -o -name '*.css' \
         -o -name '*.html' -o -name '*.json' -o -name '*.sh' -o -name '*.txt' \) \
         2>/dev/null | LC_ALL=C sort | while IFS= read -r f; do
        printf '%s\n' "${f#"$src"}"
        cat "$f" 2>/dev/null
    done \
    | { command -v sha256sum >/dev/null 2>&1 && sha256sum || openssl dgst -sha256; } 2>/dev/null \
    | tr -dc 'a-f0-9' | cut -c1-32
}

godns_config_fingerprint() {
    # dot_enabled ОБЯЗАН быть здесь: он меняет отрендеренный конфиг
    # (addTLSLocal есть или нет), но в отпечаток не входил. Включённый и
    # непринятый DoT давал совпадающий отпечаток, метка «есть непринятые
    # изменения» не зажигалась, и панель состояния печатала адрес DoT
    # рядом с мёртвым портом — а это ровно то место, откуда адрес копируют.
    # ratelimit_qps, bind_ip/bind_ip6, filters_*, users_sha256 — по той же
    # причине: меняют отрендеренный конфиг движка.
    if [ "$_GODNS_CFG_CACHE_OK" -eq 1 ] && [ "$_GODNS_CFG_CACHE_SKIP_N" -eq 0 ] \
       && _godns_cfg_cache_ensure "$GODNS_CONFIG" \
       && [ "$_GODNS_CFG_CACHE_SKIP_N" -eq 0 ]; then
        printf '%s|%s|%s|%s|%s|%s|%s|%s|%s|%s|%s|%s|%s|%s|%s|%s|%s|%s|%s|%s|%s|%s|%s|%s|%s|%s|%s' \
            "${_GODNS_CFG_CACHE[domain]:-}"          "${_GODNS_CFG_CACHE[doh_port]:-}" \
            "${_GODNS_CFG_CACHE[dot_port]:-}"        "${_GODNS_CFG_CACHE[doh_path]:-}" \
            "${_GODNS_CFG_CACHE[policy]:-}"          "${_GODNS_CFG_CACHE[upstreams]:-}" \
            "${_GODNS_CFG_CACHE[cert_path]:-}"       "${_GODNS_CFG_CACHE[key_path]:-}" \
            "${_GODNS_CFG_CACHE[cert_mode]:-}"       "${_GODNS_CFG_CACHE[cert_host]:-}" \
            "${_GODNS_CFG_CACHE[acl]:-}"             "${_GODNS_CFG_CACHE[plain_listen]:-}" \
            "${_GODNS_CFG_CACHE[cache]:-}"           "${_GODNS_CFG_CACHE[dot_enabled]:-}" \
            "${_GODNS_CFG_CACHE[ratelimit_qps]:-}"   "$(godns_bind_ip)" \
            "$(godns_bind_ip6)"                      "${_GODNS_CFG_CACHE[filters_enabled]:-}" \
            "${_GODNS_CFG_CACHE[filters_action]:-}"  "${_GODNS_CFG_CACHE[filters_sha256]:-}" \
            "${_GODNS_CFG_CACHE[users_sha256]:-}"    "${_GODNS_CFG_CACHE[cache_size]:-}" \
            "${_GODNS_CFG_CACHE[cache_ttl_max]:-}"   "${_GODNS_CFG_CACHE[cache_ttl_min]:-}" \
            "${_GODNS_CFG_CACHE[console]:-}"         "${_GODNS_CFG_CACHE[console_addr]:-}" \
            "${_GODNS_CFG_CACHE[webserver]:-}" \
        | { command -v sha256sum >/dev/null 2>&1 && sha256sum || openssl dgst -sha256; } 2>/dev/null \
        | cut -c1-16
        return 0
    fi
    printf '%s|%s|%s|%s|%s|%s|%s|%s|%s|%s|%s|%s|%s|%s|%s|%s|%s|%s|%s|%s|%s|%s|%s|%s|%s|%s|%s' \
        "$(config_get domain "")"          "$(config_get doh_port "")" \
        "$(config_get dot_port "")"        "$(config_get doh_path "")" \
        "$(config_get policy "")"          "$(config_get upstreams "")" \
        "$(config_get cert_path "")"       "$(config_get key_path "")" \
        "$(config_get cert_mode "")"       "$(config_get cert_host "")" \
        "$(config_get acl "")"             "$(config_get plain_listen "")" \
        "$(config_get cache "")"           "$(config_get dot_enabled "")" \
        "$(config_get ratelimit_qps "")"   "$(godns_bind_ip)" \
        "$(godns_bind_ip6)"                "$(config_get filters_enabled "")" \
        "$(config_get filters_action "")"  "$(config_get filters_sha256 "")" \
        "$(config_get users_sha256 "")"    "$(config_get cache_size "")" \
        "$(config_get cache_ttl_max "")"   "$(config_get cache_ttl_min "")" \
        "$(config_get console "")"         "$(config_get console_addr "")" \
        "$(config_get webserver "")" \
    | { command -v sha256sum >/dev/null 2>&1 && sha256sum || openssl dgst -sha256; } 2>/dev/null \
    | cut -c1-16
    return 0
}

# Штамп «эта конфигурация была применена ЭТОЙ версией». Версия и схема
# пишутся ровно здесь, а не при первом запуске меню: момент успешного
# применения — единственный, про который честно можно сказать «установка
# дошла до конца». Именно по нему lib/update.sh отличает обновление от
# первой установки, и именно поэтому просмотр меню без установки не
# оставляет следа, который потом читался бы как «уже стояло».
godns_mark_applied() {
    config_set applied_fingerprint "$(godns_config_fingerprint)" || return 1
    config_set godns_version "$GODNS_VERSION" || return 1
    config_set schema "$GODNS_SCHEMA" || return 1
    return 0
}

# rc0 — есть непринятые изменения.
godns_config_drifted() {
    local now saved
    _godns_cfg_cache_ensure "$GODNS_CONFIG" || true
    now=$(godns_config_fingerprint) || return 1
    saved=$(config_get applied_fingerprint "") || saved=""
    [ -n "$saved" ] || return 1
    [ "$now" != "$saved" ]
}

# Каталог, куда install.sh кладёт саму программу.
GODNS_INSTALLER_DIR="${GODNS_INSTALLER_DIR:-/opt/godns-installer}"

# ── Межсетевой экран: открыть и закрыть свой порт ──────────────────────
# ГРАБЛИ: этих помощников было ДВЕ почти одинаковых пары — в godns.sh и в
# lib/webui.sh, — и они уже разошлись: одна ставила на правило пометку
# «goDNS», другая нет, и регулярки для ufw.conf отличались якорем. Пара в
# общем модуле нужна ещё и потому, что веб-мост подключает webui.sh без
# godns.sh: там версия из godns.sh была недоступна в принципе.
# Установлен ли рядом сосед. Печатает его имя (одно или через запятую),
# rc 1 — соседей нет.
#
# ЗАЧЕМ: «порт свободен» и «порт останется свободным» — РАЗНЫЕ утверждения.
# goTelegram ставит nginx на :443 только когда настроят прокси, а до того
# порт свободен. Мастер это видел и радостно занимал 443, обещая, что там
# «DoH не отличить от HTTPS», — а через день оператор настраивал соседа, и
# либо сосед не поднимался, либо резолвер отваливался у всех клиентов
# разом. Предупреждали при этом только про goVLESS, хотя стоять мог любой.
# Порты 3X-UI выбираются случайно при установке, статического списка не
# существует — читаем базу. Только чтение; sqlite3-бинарника на
# minimal-образах нет, python3 есть.
godns_xui_ports() {
    [ -r "$XUI_DB_PATH" ] || return 0
    python3 - "$XUI_DB_PATH" <<'XUIPY' 2>/dev/null || true
import sqlite3, sys
try:
    con = sqlite3.connect("file:" + sys.argv[1] + "?mode=ro", uri=True)
    rows = con.execute(
        "select value from settings where key in ('webPort','subPort')").fetchall()
    for (v,) in rows:
        v = str(v).strip()
        if v.isdigit():
            print(v)
except Exception:
    pass
XUIPY
    return 0
}

# Порт числится за кем-то ПО ПОСТРОЕНИЮ, даже если сейчас его никто не
# слушает: таблица портов соседей, наши собственные, случайные порты 3X-UI.
#
# ГРАБЛИ: это умела панель (_webui_port_reserved) и НЕ умел мастер. Мастер
# смотрел только «занят ли сейчас», а goTelegram занимает :443 своим nginx
# лишь после настройки прокси. На машине с установленным, но ещё не
# настроенным соседом мастер брал 443 — а следом предлагал 8443, то есть
# порт САЙТА goTelegram. Через день соседа настраивали, и либо он не
# поднимался, либо резолвер отваливался у всех клиентов разом.
GODNS_NEIGHBOUR_PORTS="${GODNS_NEIGHBOUR_PORTS:- 80 443 853 1980 1984 1985 1986 1987 7443 8443 8444 8445 9090 9091 9443 10808 10851 18080 18181 40000 }"

godns_port_reserved() {
    local p="${1:-}" r
    [ -n "$p" ] || return 1
    case "$GODNS_NEIGHBOUR_PORTS" in
        *" $p "*) return 0 ;;
    esac
    for r in "$(config_get doh_port "")" "$(config_get dot_port "")" \
             "$(config_get webui_port "")" "$(config_get webui_local_port "")" \
             $(godns_xui_ports); do
        [ -n "$r" ] && [ "$r" = "$p" ] && return 0
    done
    return 1
}

# Первый кандидат, который и свободен СЕЙЧАС, и ни за кем не числится.
godns_first_free_port() {
    local p
    for p in "$@"; do
        port_in_use "$p" && continue
        godns_port_reserved "$p" && continue
        printf '%s' "$p"
        return 0
    done
    return 1
}

godns_neighbour_present() {
    local found=""
    local govless_cfg="${GOVLESS_DIR:-/opt/govless}/config.json"
    local govless_bin="${GOVLESS_XUI_BIN:-/usr/local/x-ui/x-ui}"
    local gotelegram_cfg="${GOTELEGRAM_DIR:-/opt/gotelegram}/config.json"
    local gotelegram_bin="${GOTELEGRAM_TELEMT_BIN:-/usr/local/bin/telemt}"
    local goamnezia_cfg="${GOAMNEZIA_DIR:-/opt/goamnezia}/config.json"
    local gokaskad_bin="${GOKASKAD_BIN:-/usr/local/bin/gokaskad}"
    local gokaskad_cfg="${GOKASKAD_ETC_DIR:-/etc/kaskad}/config"
    local gowarp_cfg="${GODNS_WARP_MANAGER_CONF:-/etc/warp-manager/config}"
    local sd_dir="${GODNS_SYSTEMD_DIR:-/etc/systemd/system}"
    local gocdn_cfg="${GOCDN_DIR:-/opt/gocdn}/config.json"
    local gocdn_home_cfg="${GOCDN_HOME_DIR:-/root/goCDN}/config.json"
    local ngx_conf_d="${GODNS_NGINX_CONF_D:-/etc/nginx/conf.d}"
    local gocdn_ngx_dump="${ngx_conf_d}/gocdn-dumplog.conf"
    local gocdn_ngx_ws="${ngx_conf_d}/gocdn-ws.conf"

    if [ -f "$govless_bin" ] && [ -f "$govless_cfg" ]; then
        found="goVLESS pro"
    fi
    if [ -x "$gotelegram_bin" ] && [ -f "$gotelegram_cfg" ]; then
        found="${found}${found:+, }goTelegram pro"
    fi
    if [ -f "$goamnezia_cfg" ] \
       && grep -qE '"installed"[[:space:]]*:[[:space:]]*true' "$goamnezia_cfg" 2>/dev/null; then
        found="${found}${found:+, }goAmnezia pro"
    fi
    if [ -x "$gokaskad_bin" ] || [ -f "$gokaskad_cfg" ]; then
        found="${found}${found:+, }goKaskad pro"
    fi
    if [ -f "$gowarp_cfg" ] \
       || [ -f "${sd_dir}/gowarp-health.service" ] \
       || [ -f "${sd_dir}/gowarp-bot.service" ]; then
        found="${found}${found:+, }goWARP pro"
    fi
    if [ -f "$gocdn_cfg" ] || [ -f "$gocdn_home_cfg" ] \
       || [ -f "$gocdn_ngx_dump" ] || [ -f "$gocdn_ngx_ws" ]; then
        found="${found}${found:+, }goCDN"
    fi
    [ -n "$found" ] || return 1
    printf '%s' "$found"
    return 0
}

# Normalize bind_ip / bind_ip6 value into UFW target token:
#   ""     -> global rule (<port>/tcp)
#   "none" -> family disabled (skip)
#   <ip>   -> IP-scoped rule (to <ip> port <port> proto tcp)
_godns_fw_target_v4() {
    local n=""
    n=$(_godns_norm_bind_ip "${1:-}") || n=""
    if [ "$n" = "none" ]; then
        printf 'none'
    else
        printf '%s' "$n"
    fi
    return 0
}

_godns_fw_target_v6() {
    local n=""
    n=$(_godns_norm_bind_ip6 "${1:-}") || n=""
    case "$n" in
        ''|none) printf 'none' ;;
        all)     printf '' ;;
        *)       printf '%s' "$n" ;;
    esac
    return 0
}

# True (rc 0) if no foreign listener (nor protected neighbour on global :443/:80)
# blocks closing UFW rule (cip, cport).
_godns_fw_can_close_tuple() {
    local cip="${1:-}" cport="${2:-}" own_pids="${3:-}" owner=""
    valid_port "$cport" || return 1
    [ "$cip" = "none" ] && return 1
    if [ -z "$cip" ]; then
        if { [ "$cport" = "443" ] || [ "$cport" = "80" ]; } \
           && godns_neighbour_present >/dev/null 2>&1; then
            return 1
        fi
        owner=$(port_owner_on_ip "$cport" "" "$own_pids" 2>/dev/null) || owner=""
        if [ -n "$owner" ]; then
            if [ -z "$own_pids" ]; then
                case "$owner" in *dnsdist*) return 0 ;; esac
            fi
            return 1
        fi
        return 0
    fi
    return 0
}

# Привести файрвол в соответствие текущим портам: открыть DoH; DoT —
# только если включён, иначе закрыть; закрыть порты, с которых ушли.
#
# ГРАБЛИ, из-за которых функция здесь, а не в godns.sh: её звал бот
# (bot_apply_if_installed), а определена она была ТОЛЬКО в godns.sh,
# который бот не сорсит вовсе. В процессе демона это `command not found`,
# проглоченный `|| true`: «Включить DoT» из Telegram применяло конфиг, но
# порт в ufw не открывало — при зелёном ответе клиенты ловили таймаут.
# check-callgraph слеп к границе наборов source, поэтому вызов «резолвился»
# определением из godns.sh и страж молчал. Три пути (SSH, панель, бот)
# теперь зовут ОДНУ функцию — расхождению зеркал неоткуда взяться.
godns_fw_apply_ports() {
    local doh="" dot="" dot_on="no" raw_bip="" raw_bip6="" fw_bip="" fw_bip6=""
    local raw_doh_prev="" raw_dot_prev="" raw_bip_prev="" raw_bip6_prev=""
    local old_doh="" old_dot="" old_bip="" old_bip6="" own_pids=""
    local active_set=" " closed_set=" " tup="" cip="" cport="" owner=""
    local -a close_candidates=()

    doh=$(config_get doh_port "") || doh=""
    dot=$(config_get dot_port "") || dot=""
    dot_on=$(config_get dot_enabled "no") || dot_on="no"
    raw_bip=$(config_get bind_ip "") || raw_bip=""
    raw_bip6=$(config_get bind_ip6 "") || raw_bip6=""
    fw_bip=$(_godns_fw_target_v4 "$raw_bip") || fw_bip=""
    fw_bip6=$(_godns_fw_target_v6 "$(godns_bind_ip6)") || fw_bip6="none"

    raw_doh_prev=$(config_get doh_port_prev "") || raw_doh_prev=""
    raw_dot_prev=$(config_get dot_port_prev "") || raw_dot_prev=""
    raw_bip_prev=$(config_get bind_ip_prev "") || raw_bip_prev=""
    raw_bip6_prev=$(config_get bind_ip6_prev "") || raw_bip6_prev=""

    old_doh="${raw_doh_prev:-$doh}"
    old_dot="${raw_dot_prev:-$dot}"
    if [ -n "$raw_bip_prev" ]; then
        old_bip=$(_godns_fw_target_v4 "$raw_bip_prev") || old_bip=""
    else
        old_bip="$fw_bip"
    fi
    if [ -n "$raw_bip6_prev" ]; then
        old_bip6=$(_godns_fw_target_v6 "$raw_bip6_prev") || old_bip6="none"
    elif [ -n "$raw_bip_prev" ] && valid_ip6 "${raw_bip_prev#[}" 2>/dev/null; then
        old_bip6=$(_godns_fw_target_v6 "$raw_bip_prev") || old_bip6="none"
    else
        old_bip6="$fw_bip6"
    fi

    # 1. Open all currently active (ip, port) tuples FIRST before closing stale ones.
    if valid_port "$doh"; then
        if [ "$fw_bip" != "none" ]; then
            godns_fw_open "$doh" "$fw_bip" || true
            active_set="${active_set}${fw_bip}|${doh} "
        fi
        if [ "$fw_bip6" != "none" ] && [ "$fw_bip6" != "$fw_bip" ]; then
            godns_fw_open "$doh" "$fw_bip6" || true
            active_set="${active_set}${fw_bip6}|${doh} "
        fi
    fi
    if [ "$dot_on" = "yes" ] && valid_port "$dot"; then
        if [ "$fw_bip" != "none" ]; then
            godns_fw_open "$dot" "$fw_bip" || true
            active_set="${active_set}${fw_bip}|${dot} "
        fi
        if [ "$fw_bip6" != "none" ] && [ "$fw_bip6" != "$fw_bip" ]; then
            godns_fw_open "$dot" "$fw_bip6" || true
            active_set="${active_set}${fw_bip6}|${dot} "
        fi
    fi

    # 2. Collect exact previous / disabled (ip, port) tuples.
    if [ "$old_bip" != "none" ]; then
        close_candidates+=(
            "${old_bip}|${old_doh}"
            "${old_bip}|${old_dot}"
        )
    fi
    if [ "$old_bip6" != "none" ]; then
        close_candidates+=(
            "${old_bip6}|${old_doh}"
            "${old_bip6}|${old_dot}"
        )
    fi
    if [ "$dot_on" != "yes" ]; then
        if [ "$fw_bip" != "none" ]; then
            close_candidates+=("${fw_bip}|${dot}")
        fi
        if [ "$fw_bip6" != "none" ]; then
            close_candidates+=("${fw_bip6}|${dot}")
        fi
    fi

    own_pids=$(_godns_own_pids) || own_pids=""

    # 3. Close only stale (ip, port) tuples that are neither active nor held by a foreign listener.
    for tup in "${close_candidates[@]}"; do
        cip="${tup%%|*}"
        cport="${tup#*|}"
        [ "$cip" = "none" ] && continue
        valid_port "$cport" || continue
        case "$active_set" in *" ${cip}|${cport} "*) continue ;; esac
        case "$closed_set" in *" ${cip}|${cport} "*) continue ;; esac
        if ! _godns_fw_can_close_tuple "$cip" "$cport" "$own_pids"; then
            continue
        fi
        if [ -n "$cip" ]; then
            owner=$(port_owner_on_ip "$cport" "$cip" "$own_pids" 2>/dev/null) || owner=""
            # Only block IP-scoped removal if a foreign socket is bound directly to this IP
            # (a wildcard neighbour uses the global rule, not our IP-scoped rule).
            if [ -n "$owner" ] && ! port_in_use_on_ip "$cport" "0.0.0.0" "$own_pids"; then
                case "$owner" in
                    *dnsdist*) [ -n "$own_pids" ] && continue ;;
                    *) continue ;;
                esac
            fi
        fi
        closed_set="${closed_set}${cip}|${cport} "
        godns_fw_close "$cport" "$cip" || true
    done

    config_set doh_port_prev "" || true
    config_set dot_port_prev "" || true
    config_set bind_ip_prev "" || true
    config_set bind_ip6_prev "" || true
    return 0
}

# Remove all UFW rules owned by goDNS on uninstall (CLI & Telegram bot),
# closing exact IP-scoped rules and never deleting global rules shared with
# neighbours or any foreign listener.
godns_fw_remove_all() {
    local doh="" dot="" doh_prev="" dot_prev="" raw_bip="" raw_bip6=""
    local raw_bip_prev="" raw_bip6_prev="" fw_bip="" fw_bip6="" old_bip="none" old_bip6="none"
    local own_pids="" closed_set=" " tup="" cip="" cport="" p=""
    local -a candidates=()

    doh=$(config_get doh_port "") || doh=""
    dot=$(config_get dot_port "") || dot=""
    doh_prev=$(config_get doh_port_prev "") || doh_prev=""
    dot_prev=$(config_get dot_port_prev "") || dot_prev=""
    raw_bip=$(config_get bind_ip "") || raw_bip=""
    raw_bip6=$(config_get bind_ip6 "") || raw_bip6=""
    raw_bip_prev=$(config_get bind_ip_prev "") || raw_bip_prev=""
    raw_bip6_prev=$(config_get bind_ip6_prev "") || raw_bip6_prev=""

    fw_bip=$(_godns_fw_target_v4 "$raw_bip") || fw_bip=""
    fw_bip6=$(_godns_fw_target_v6 "$(godns_bind_ip6)") || fw_bip6="none"
    if [ -n "$raw_bip_prev" ]; then
        old_bip=$(_godns_fw_target_v4 "$raw_bip_prev") || old_bip="none"
    fi
    if [ -n "$raw_bip6_prev" ]; then
        old_bip6=$(_godns_fw_target_v6 "$raw_bip6_prev") || old_bip6="none"
    fi

    for p in "$doh" "$dot"; do
        valid_port "$p" || continue
        [ "$fw_bip" != "none" ] && candidates+=("${fw_bip}|${p}")
        [ "$fw_bip6" != "none" ] && candidates+=("${fw_bip6}|${p}")
    done
    for p in "$doh_prev" "$dot_prev"; do
        valid_port "$p" || continue
        [ "$old_bip" != "none" ] && candidates+=("${old_bip}|${p}")
        [ "$old_bip6" != "none" ] && candidates+=("${old_bip6}|${p}")
        [ "$fw_bip" != "none" ] && candidates+=("${fw_bip}|${p}")
        [ "$fw_bip6" != "none" ] && candidates+=("${fw_bip6}|${p}")
    done
    if [ "$old_bip" != "none" ]; then
        valid_port "$doh" && candidates+=("${old_bip}|${doh}")
        valid_port "$dot" && candidates+=("${old_bip}|${dot}")
    fi
    if [ "$old_bip6" != "none" ]; then
        valid_port "$doh" && candidates+=("${old_bip6}|${doh}")
        valid_port "$dot" && candidates+=("${old_bip6}|${dot}")
    fi

    own_pids=$(_godns_own_pids) || own_pids=""

    for tup in "${candidates[@]:-}"; do
        [ -n "$tup" ] || continue
        cip="${tup%%|*}"
        cport="${tup#*|}"
        [ "$cip" = "none" ] && continue
        valid_port "$cport" || continue
        case "$closed_set" in *" ${cip}|${cport} "*) continue ;; esac
        if ! _godns_fw_can_close_tuple "$cip" "$cport" "$own_pids"; then
            continue
        fi
        closed_set="${closed_set}${cip}|${cport} "
        godns_fw_close "$cport" "$cip" || true
    done
    return 0
}

godns_fw_open() {
    local p="${1:-}" bip="${2:-}" ufw_conf="${GODNS_UFW_CONF:-/etc/ufw/ufw.conf}" _blk=""
    valid_port "$p" || return 0
    if [ -n "$bip" ]; then
        case "$bip" in none|NONE|off|OFF) return 0 ;; esac
        case "$bip" in all|ALL|'*'|0.0.0.0|'::'|'[::]') bip="" ;; esac
        if [ -n "$bip" ] && ! valid_ip "$bip"; then return 0; fi
    fi
    if command -v ufw >/dev/null 2>&1 && [ -r "$ufw_conf" ] \
       && grep -qE '^[[:space:]]*ENABLED=yes[[:space:]]*$' "$ufw_conf"; then
        if [ -n "$bip" ]; then
            ufw allow to "$bip" port "$p" proto tcp comment "goDNS pro" >/dev/null 2>&1 \
                && log_dim "$(tf fw_opened "${bip}:${p}")"
        else
            ufw allow "${p}/tcp" comment "goDNS pro" >/dev/null 2>&1 \
                && log_dim "$(tf fw_opened "$p")"
        fi
        return 0
    fi
    if command -v nft >/dev/null 2>&1; then
        # ГРАБЛИ со стенда: совет «откройте порт вручную» печатался на любой
        # машине, где вообще есть input-цепочка — в том числе с policy accept
        # и без единого drop, то есть там, где не блокируется ничего. Оператор
        # шёл открывать открытое (и check-host.net в это же время видел порт
        # open). Смотрим не на наличие цепочки, а на то, может ли она ронять.
        _blk=$(nft list ruleset 2>/dev/null | awk '
            /hook input/ { c = 1 }
            c            { print }
            c && /^[[:space:]]*}[[:space:]]*$/ { c = 0 }
        ') || _blk=""
        if [ -n "$_blk" ]; then
            if grep -qE 'policy[[:space:]]+(drop|reject)|(^|[[:space:]])(drop|reject)([[:space:]]|;|$)' <<< "$_blk"; then
                log_dim "$(tf fw_manual_nft "$p")"
            elif [ -z "${GODNS_FW_NFT_OPEN_SAID:-}" ]; then
                GODNS_FW_NFT_OPEN_SAID=1
                log_dim "$(t fw_nft_accept)"
            fi
            return 0
        fi
    fi
    # «Файрвола нет» не зависит от порта, а _fw_open зовётся на каждый.
    # Без стража одна и та же строка печаталась дважды подряд (DoH и DoT),
    # и оператор читал это как заикание, а не как факт. Один раз на процесс.
    if [ -z "${GODNS_FW_NONE_SAID:-}" ]; then
        GODNS_FW_NONE_SAID=1
        log_dim "$(t fw_none)"
    fi
    return 0
}

godns_fw_close() {
    local p="${1:-}" bip="${2:-}" ufw_conf="${GODNS_UFW_CONF:-/etc/ufw/ufw.conf}"
    valid_port "$p" || return 0
    if [ -n "$bip" ]; then
        case "$bip" in none|NONE|off|OFF) return 0 ;; esac
        case "$bip" in all|ALL|'*'|0.0.0.0|'::'|'[::]') bip="" ;; esac
        if [ -n "$bip" ] && ! valid_ip "$bip"; then return 0; fi
    fi
    command -v ufw >/dev/null 2>&1 || return 0
    [ -r "$ufw_conf" ] || return 0
    grep -qE '^[[:space:]]*ENABLED=yes' "$ufw_conf" 2>/dev/null || return 0
    if [ -n "$bip" ]; then
        ufw delete allow to "$bip" port "$p" proto tcp >/dev/null 2>&1 \
            && log_dim "$(tf fw_closed "${bip}:${p}")"
    else
        ufw delete allow "${p}/tcp" >/dev/null 2>&1 \
            && log_dim "$(tf fw_closed "$p")"
    fi
    return 0
}

# Pre-warm in-process config cache on source when $GODNS_CONFIG already exists
# so subsequent $(config_get ...) subshells inherit a hot cache with zero python3 spawns.
if [ "$_GODNS_CFG_CACHE_OK" -eq 1 ] && [ -f "$GODNS_CONFIG" ] && [ -r "$GODNS_CONFIG" ]; then
    _godns_cfg_cache_ensure "$GODNS_CONFIG" || true
fi
