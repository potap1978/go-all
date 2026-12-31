#!/bin/bash
# goTelegram pro — common utilities
# Colors, logging, spinner, system helpers, v1 compat, i18n-aware

# ── Version ───────────────────────────────────────────────────────────────────
GOTELEGRAM_VERSION="2.10.68"
GOTELEGRAM_NAME="goTelegram pro"

# ── Пути ──────────────────────────────────────────────────────────────────────
GOTELEGRAM_DIR="${GOTELEGRAM_DIR:-/opt/gotelegram}"
GOTELEGRAM_CONFIG="${GOTELEGRAM_CONFIG:-$GOTELEGRAM_DIR/config.json}"
TELEMT_CONFIG="${TELEMT_CONFIG:-/etc/telemt/config.toml}"
TELEMT_BIN="${TELEMT_BIN:-/usr/local/bin/telemt}"
TELEMT_PINNED_VERSION="3.4.18"   # протестированная стабильная версия ядра (дефолт)
TELEMT_SERVICE="${TELEMT_SERVICE:-telemt}"
NGINX_SITE_CONF="${NGINX_SITE_CONF:-/etc/nginx/sites-available/gotelegram}"
NGINX_SITE_LINK="${NGINX_SITE_LINK:-/etc/nginx/sites-enabled/gotelegram}"
WEBSITE_ROOT="${WEBSITE_ROOT:-/var/www/gotelegram-site}"
# webroot certbot (ACME http-01): nginx отдаёт /.well-known/acme-challenge/ отсюда
ACME_WEBROOT="${ACME_WEBROOT:-/var/www/certbot}"
BACKUP_DIR="$GOTELEGRAM_DIR/backups"
LOG_FILE="${LOG_FILE:-/var/log/gotelegram.log}"
BOT_DIR="/opt/gotelegram-bot"
ADMIN_WEB_DIR="/opt/gotelegram-admin"
ADMIN_WEB_SERVICE="gotelegram-admin"
ADMIN_WEB_HOST="127.0.0.1"
ADMIN_WEB_PORT="1984"

# ── V1 совместимость ─────────────────────────────────────────────────────────
V1_CONTAINER_NAME="mtproto-proxy"
V1_CONFIG_FILE="/opt/gotelegram-bot/proxy.json"
V1_SERVICE_NAME="gotelegram-bot"

# ── Цвета ────────────────────────────────────────────────────────────────────
RED='\033[0;31m'
GREEN='\033[0;32m'
CYAN='\033[0;36m'
YELLOW='\033[1;33m'
MAGENTA='\033[0;35m'
BLUE='\033[0;34m'
WHITE='\033[1;37m'
BOLD='\033[1m'
DIM='\033[2m'
NC='\033[0m'

# ── Логирование ──────────────────────────────────────────────────────────────
log_info()    { echo -e "  ${CYAN}ℹ${NC} $*" >&2; }
log_success() { echo -e "  ${GREEN}✓${NC} $*" >&2; }
log_warning() { echo -e "  ${YELLOW}⚠${NC} $*" >&2; }
log_error()   { echo -e "  ${RED}✗${NC} $*" >&2; }
log_step()    { echo -e "\n${BOLD}${WHITE}  $*${NC}" >&2; }
log_dim()     { echo -e "  ${DIM}$*${NC}" >&2; }

log_to_file() {
    local ts; ts=$(date '+%Y-%m-%d %H:%M:%S')
    echo "[$ts] $*" >> "$LOG_FILE" 2>/dev/null
}

# ── Spinner ──────────────────────────────────────────────────────────────────
_spin_pid=""
spinner_start() {
    local default_msg
    default_msg=$(type t &>/dev/null && t wait || echo "Please wait...")
    local msg="${1:-$default_msg}"
    (
        local frames=('⠋' '⠙' '⠹' '⠸' '⠼' '⠴' '⠦' '⠧' '⠇' '⠏')
        local i=0
        while true; do
            printf "\r  ${CYAN}${frames[$i]}${NC} ${msg}" >&2
            i=$(( (i+1) % ${#frames[@]} ))
            sleep 0.1
        done
    ) &
    _spin_pid=$!
}

spinner_stop() {
    [ -n "$_spin_pid" ] && kill "$_spin_pid" 2>/dev/null && wait "$_spin_pid" 2>/dev/null
    _spin_pid=""
    printf "\r\033[K" >&2
}

# ── Прогресс-бар ─────────────────────────────────────────────────────────────
progress_bar() {
    local current="$1" total="$2" label="${3:-}"
    local pct=$(( current * 100 / total ))
    local filled=$(( pct / 2 ))
    local empty=$(( 50 - filled ))
    local bar=""
    for ((i=0; i<filled; i++)); do bar+="█"; done
    for ((i=0; i<empty; i++)); do bar+="░"; done
    printf "\r  ${GREEN}[${bar}]${NC} ${pct}%% ${label}" >&2
    [ "$current" -eq "$total" ] && echo "" >&2
}

# ── Выполнение с индикатором ─────────────────────────────────────────────────
run_with_spinner() {
    local label="$1"; shift
    # mktemp, а не предсказуемый /tmp/.gotelegram_spinner_err_$$: иначе локальный
    # непривилегированный юзер подкладывает симлинк и root пишет по нему.
    local err_file
    err_file=$(mktemp "${TMPDIR:-/tmp}/.gotelegram_spinner_err.XXXXXXXX" 2>/dev/null) || err_file="/dev/null"
    spinner_start "$label"
    "$@" >/dev/null 2>"$err_file"
    local rc=$?
    spinner_stop
    if [ $rc -eq 0 ]; then
        log_success "$label"
    else
        local err_label
        err_label=$(type t &>/dev/null && t error || echo "error")
        log_error "$label ${RED}(${err_label}, code: $rc)${NC}"
        if [ "$err_file" != "/dev/null" ] && [ -s "$err_file" ]; then
            log_dim "  $(head -3 "$err_file")"
        fi
    fi
    [ "$err_file" != "/dev/null" ] && rm -f "$err_file"
    return $rc
}

# ── Banner ───────────────────────────────────────────────────────────────────
show_banner() {
    local line
    line=$(printf '━%.0s' $(seq 1 60))
    echo ""
    echo -e "${CYAN}${line}${NC}"
    if type tf &>/dev/null; then
        echo -e "  ${BOLD}${WHITE}🚀 $(tf banner_title "$GOTELEGRAM_VERSION")${NC}"
        echo -e "  ${DIM}$(t banner_subtitle)${NC}"
        echo -e "  ${DIM}$(t banner_features)${NC}"
    else
        echo -e "  ${BOLD}${WHITE}🚀 goTelegram pro v${GOTELEGRAM_VERSION}${NC}"
        echo -e "  ${DIM}MTProxy powered by telemt (Rust + Tokio)${NC}"
        echo -e "  ${DIM}Anti-DPI • Fake TLS • TCP Splice • JA3/JA4${NC}"
    fi
    echo -e "${CYAN}${line}${NC}"
    echo ""
}

# ── Credits ──────────────────────────────────────────────────────────────────
show_credits() {
    local line
    line=$(printf '─%.0s' $(seq 1 60))
    echo ""
    echo -e "${MAGENTA}${line}${NC}"
    echo -e "  ${BOLD}$(type t &>/dev/null && t credits_title || echo 'Credits')${NC}"
    echo -e "${MAGENTA}${line}${NC}"
    echo -e "  ${WHITE}telemt${NC} — MTProxy engine (Rust)"
    echo -e "  ${DIM}github.com/telemt/telemt${NC}"
    echo ""
    echo -e "  ${WHITE}HTML5 UP${NC} — responsive HTML/CSS templates"
    echo -e "  ${DIM}html5up.net • CC BY 3.0 • @ajlkn${NC}"
    echo ""
    echo -e "  ${WHITE}learning-zone${NC} — 150+ HTML5 templates"
    echo -e "  ${DIM}github.com/learning-zone/website-templates${NC}"
    echo ""
    echo -e "  ${WHITE}Start Bootstrap${NC} — MIT license"
    echo -e "  ${DIM}startbootstrap.com${NC}"
    echo -e "${MAGENTA}${line}${NC}"
    echo ""
}

# ── Системные утилиты ────────────────────────────────────────────────────────
_valid_ip() {
    # Validate that each octet is 0-255
    local ip="$1"
    local IFS='.'
    read -ra octets <<< "$ip"
    [ ${#octets[@]} -ne 4 ] && return 1
    for octet in "${octets[@]}"; do
        [[ "$octet" =~ ^[0-9]+$ ]] || return 1
        [ "$octet" -gt 255 ] && return 1
    done
    return 0
}

# Публичный IPv4: годится в ссылки tg:// и в сверку с DNS. Не публичные:
# 0/8, 10/8, 100.64/10 (CGNAT), 127/8, 169.254/16, 172.16/12, 192.0.0/24
# (src на IPv6-only VPS с CLAT/464XLAT), 192.168/16, 198.18/15 (fake-ip в
# TUN-режиме mihomo/sing-box) и 224/3 (мультикаст и резерв). Запись только
# каноническая — четыре числа 0–255 без ведущих нулей и лишних символов: адрес
# из кэша и ответы внешних сервисов дальше идут в echo -e, ссылки и jq как есть.
_ip_is_public4() {
    local o='(25[0-5]|2[0-4][0-9]|1[0-9][0-9]|[1-9]?[0-9])' re a b c
    re="^${o}\\.${o}\\.${o}\\.${o}\$"
    [[ "${1:-}" =~ $re ]] || return 1
    a="${BASH_REMATCH[1]}"; b="${BASH_REMATCH[2]}"; c="${BASH_REMATCH[3]}"
    case "$a" in 0|10|127) return 1 ;; esac
    [ "$a" -ge 224 ] && return 1
    [ "$a" = 100 ] && [ "$b" -ge 64 ] && [ "$b" -le 127 ] && return 1
    [ "$a" = 169 ] && [ "$b" = 254 ] && return 1
    [ "$a" = 172 ] && [ "$b" -ge 16 ] && [ "$b" -le 31 ] && return 1
    [ "$a" = 192 ] && [ "$b" = 0 ] && [ "$c" = 0 ] && return 1
    [ "$a" = 192 ] && [ "$b" = 168 ] && return 1
    [ "$a" = 198 ] && { [ "$b" = 18 ] || [ "$b" = 19 ]; } && return 1
    return 0
}

# Адрес, с которого сервер ходит наружу: src маршрута к 1.1.1.1, без сети
# (так же telemt_web_public_addr). WARP-egress (lib/warp_egress.sh) уводит в
# свою таблицу только подсети Telegram — маршрут к 1.1.1.1 он не меняет.
_server_route_src4() {
    local out
    command -v ip >/dev/null 2>&1 || return 1
    out=$(ip -4 route get 1.1.1.1 2>/dev/null) || return 1
    [[ "$out" =~ [[:space:]]src[[:space:]]+([0-9.]+) ]] || return 1
    printf '%s\n' "${BASH_REMATCH[1]}"
}

# Кэш адреса за NAT — SERVER_IP_CACHE (/run/gotelegram/server_ip, tmpfs: после
# перезагрузки пуст). Одна строка «epoch ip»: время внутри файла — переносимо,
# без stat. Печатает адрес; rc 0 — свежий (моложе SERVER_IP_TTL, 1 ч),
# 2 — устаревший или из будущего, 1 — файла нет или в нём не то.
_server_ip_cache_get() {
    local f="${SERVER_IP_CACHE:-/run/gotelegram/server_ip}" ttl="${SERVER_IP_TTL:-3600}"
    local ts="" ip="" rest="" now
    local IFS=$' \t\n'   # поля строки — не по IFS вызывающего
    [ -f "$f" ] || return 1
    { read -r ts ip rest; } 2>/dev/null < "$f" || true
    [[ "$ts" =~ ^[1-9][0-9]{0,11}$ ]] && [ -z "$rest" ] && _ip_is_public4 "$ip" || return 1
    printf '%s\n' "$ip"
    [[ "$ttl" =~ ^[0-9]{1,9}$ ]] || ttl=3600
    printf -v now '%(%s)T' -1
    [ "$ts" -le "$now" ] && [ $((now - ts)) -lt "$ttl" ] && return 0
    return 2
}

# Запись атомарная: временный файл в том же каталоге и mv поверх (mv заменяет
# и ссылку, а не пишет через неё). Права — 600 от mktemp. $1 — файл, $2 — строка.
_server_ip_file_put() {
    local f="$1" d tmp
    case "$f" in */*) d="${f%/*}" ;; *) d=. ;; esac
    d="${d:-/}"
    [ -d "$f" ] && return 1
    mkdir -p "$d" 2>/dev/null || return 1
    tmp=$(mktemp "$f.XXXXXX" 2>/dev/null) || return 1
    if printf '%s\n' "$2" > "$tmp" 2>/dev/null && mv -f "$tmp" "$f" 2>/dev/null; then
        return 0
    fi
    rm -f "$tmp" 2>/dev/null
    return 1
}

_server_ip_cache_put() {
    local now
    _ip_is_public4 "${1:-}" || return 1
    printf -v now '%(%s)T' -1
    _server_ip_file_put "${SERVER_IP_CACHE:-/run/gotelegram/server_ip}" "$now $1"
}

# Отметка отказа внешних сервисов — «<кэш>.fail», одна строка «epoch».
# get_server_ip пишет её после каждого неудачного опроса и снимает при успехе.
# Читает — только по просьбе вызывающего (SERVER_IP_FAIL_BACKOFF): rc 0 —
# отметка моложе $1 секунд; из будущего, кривая или нет файла — rc 1.
_server_ip_fail_fresh() {
    local f="${SERVER_IP_CACHE:-/run/gotelegram/server_ip}.fail" win="${1:-}" ts="" rest="" now
    local IFS=$' \t\n'
    [[ "$win" =~ ^[1-9][0-9]{0,8}$ ]] || return 1
    [ -f "$f" ] || return 1
    { read -r ts rest; } 2>/dev/null < "$f" || true
    [[ "$ts" =~ ^[1-9][0-9]{0,11}$ ]] && [ -z "$rest" ] || return 1
    printf -v now '%(%s)T' -1
    [ "$ts" -le "$now" ] && [ $((now - ts)) -lt "$win" ]
}

# Ловушка и уборка _server_ip_external: гасит недождавшиеся curl (с «wait» —
# и дожидается), удаляет каталог. Переменные — локальные _server_ip_external
# (динамическая область видимости bash); второй вызов ничего не делает.
_server_ip_ext_cleanup() {
    local k
    for k in ${files[@]+"${!files[@]}"}; do
        [ -n "${files[$k]}" ] && kill "${pids[$k]}" 2>/dev/null
    done
    [ "${1:-}" = wait ] && wait ${pids[@]+"${pids[@]}"} 2>/dev/null
    files=(); pids=()
    [ -n "${dir:-}" ] && rm -rf "$dir"
    dir=""
}

# Внешние сервисы — параллельно, общий бюджет SERVER_IP_BUDGET (3 с): каждому
# curl --max-time на весь бюджет. Первый годный публичный IPv4 побеждает,
# остальные запросы гасим и дожидаемся, временный каталог удаляем. curl — сам
# фоновый процесс (без подоболочки вокруг), поэтому kill гасит именно его.
# Ответ берём только целиком: -w дописывает строку «gt-http:код» после конца
# передачи; пока её нет, файл ещё пишется. Готовность — опросом раз в 0,1 с,
# не дольше бюджета + 1 с (curl, зависший мимо --max-time, не держит).
# Опрос, а не wait -n: wait -n — с bash 4.3, и на пробе с настоящим curl один
# прогон из нескольких ждал таймер (3 с вместо 2); опрос от таблицы заданий не зависит.
# Тело — подоболочка с ловушками: Ctrl+C или обрыв SSH посреди опроса не
# оставляют ни каталога, ни curl (фоновые curl SIGINT игнорируют). После
# уборки сигнал повторяется себе — вызывающие видят прерывание, как раньше.
_server_ip_external() (
    local budget="${SERVER_IP_BUDGET:-3}" dir="" url n=0 i alive body got="" tick=0 start=$SECONDS
    local -a pids=() files=()
    trap '_server_ip_ext_cleanup' EXIT
    trap '_server_ip_ext_cleanup; trap - INT; kill -INT $BASHPID' INT
    trap '_server_ip_ext_cleanup; trap - TERM; kill -TERM $BASHPID' TERM
    trap '_server_ip_ext_cleanup; trap - HUP; kill -HUP $BASHPID' HUP
    command -v curl >/dev/null 2>&1 || return 1
    [[ "$budget" =~ ^[1-9][0-9]?$ ]] || budget=3
    dir=$(mktemp -d "${TMPDIR:-/tmp}/gt-ip.XXXXXX" 2>/dev/null) || return 1
    for url in "https://api.ipify.org" "https://icanhazip.com" "https://ifconfig.me"; do
        n=$((n + 1))
        curl -s -4 --max-time "$budget" -w '\ngt-http:%{http_code}\n' "$url" > "$dir/$n" 2>/dev/null &
        pids+=("$!"); files+=("$dir/$n")
    done
    while :; do
        n=0
        for i in "${!files[@]}"; do
            [ -n "${files[$i]}" ] || continue
            # сначала жив ли, потом файл: умер до чтения — файл уже окончательный
            alive=0; kill -0 "${pids[$i]}" 2>/dev/null && alive=1
            body=""; IFS= read -r -d '' body 2>/dev/null < "${files[$i]}" || true
            body="${body%$'\n'}"
            case "$body" in
                *gt-http:[0-9][0-9][0-9]) ;;
                *) [ "$alive" = 1 ] && { n=$((n + 1)); continue; } ;;
            esac
            files[$i]=""
            [ "${body##*gt-http:}" = 200 ] || continue
            body="${body%gt-http:*}"; body="${body//[[:space:]]/}"
            _ip_is_public4 "$body" && { got="$body"; break; }
        done
        { [ -n "$got" ] || [ "$n" = 0 ]; } && break
        tick=$((tick + 1))
        [ "$tick" -le $((budget * 10 + 10)) ] && [ $((SECONDS - start)) -le $((budget + 1)) ] || break
        sleep 0.1 2>/dev/null || sleep 1   # sleep без дробей — раз в секунду
    done
    _server_ip_ext_cleanup wait   # недождавшиеся гасим и дожидаемся, каталог удаляем
    [ -n "$got" ] || return 1
    printf '%s\n' "$got"
)

# Публичный IPv4 сервера — шапка меню, ссылки tg:// в Lite, сверка DNS.
# Порядок (2.10.55):
#   1) src маршрута наружу, если он публичный, — сразу, без сети и кэша;
#   2) за NAT (src приватный, нет ip или маршрута) — свежий кэш (1 ч);
#   3) внешние сервисы параллельно, ≈3 с на всё; успех — в кэш, отметку
#      отказа снять; отказ — отметка «<кэш>.fail» с временем. Шапка меню
#      зовёт с SERVER_IP_FAIL_BACKOFF=300: после отказа 5 мин не спрашивает
#      и не ждёт 3 с при каждой перерисовке. Остальные (ссылки tg://,
#      установка, сверка DNS) без неё спрашивают каждый раз — краткий сбой
#      сети не должен давать им «0.0.0.0»;
#   4) устаревший кэш любого возраста — лучше, чем ничего;
#   5) иначе «0.0.0.0» и rc 1 — на этот контракт опираются
#      telemt_web_public_addr и edgeips_server_ips.
# Раньше три сервиса шли по очереди, по 5 с и без кэша: при сбойном DNS
# хостера шапка меню (перерисовка раз в 30 с) ждала до 15 с и показывала 0.0.0.0.
get_server_ip() {
    local ip stale now fail="${SERVER_IP_CACHE:-/run/gotelegram/server_ip}.fail"
    if ip=$(_server_route_src4) && _ip_is_public4 "$ip"; then
        printf '%s\n' "$ip"; return 0
    fi
    if ip=$(_server_ip_cache_get); then
        printf '%s\n' "$ip"; return 0
    fi
    stale="$ip"   # устаревший адрес из кэша или пусто
    if _server_ip_fail_fresh "${SERVER_IP_FAIL_BACKOFF:-}"; then
        :   # недавний отказ, вызывающий просил паузу — сервисы не спрашиваем
    elif ip=$(_server_ip_external); then
        _server_ip_cache_put "$ip" || true
        rm -f "$fail" 2>/dev/null
        printf '%s\n' "$ip"; return 0
    else
        printf -v now '%(%s)T' -1
        _server_ip_file_put "$fail" "$now" || true
    fi
    if [ -n "$stale" ]; then
        printf '%s\n' "$stale"; return 0
    fi
    echo "0.0.0.0"
    return 1
}

# AAAA-записи домена, по одной в строке; пусто — записей нет или DNS молчит.
# Прокси слушает только IPv4 (generate_telemt_toml), поэтому AAAA у домена
# отправляет клиентов с IPv6 туда, где их никто не ждёт: подключение висит до
# таймаута или обрывается, пока клиент не догадается попробовать IPv4.
domain_aaaa_records() {
    local domain="$1"
    [ -n "$domain" ] || return 0
    command -v dig >/dev/null 2>&1 || return 0
    # +short печатает и звенья CNAME — оставляем только сами адреса
    dig +short +time=2 +tries=1 AAAA "$domain" 2>/dev/null | grep -E '^[0-9A-Fa-f:]+$' | grep ':' || true
}

_t_or() {
    # Helper: translate if i18n available, otherwise return fallback
    local key="$1" fallback="$2"
    if type t &>/dev/null; then
        t "$key"
    else
        echo "$fallback"
    fi
}

check_root() {
    if [ "$EUID" -ne 0 ]; then
        log_error "$(_t_or err_need_root 'Run the script with sudo / as root')"
        exit 1
    fi
}

# Safe line-by-line reader for /etc/os-release (never executes/sources the file).
# Usage: gt_os_release_field <KEY> [file]
gt_os_release_field() {
    local key="${1:-}" file="${2:-${GT_OS_RELEASE:-/etc/os-release}}"
    [ -n "$key" ] && [ -r "$file" ] || return 1
    awk -v k="$key" '
        {
            sub(/\r$/, "")
            if ($0 ~ /^[[:space:]]*(#|$)/) next
            line = $0
            sub(/^[[:space:]]+/, "", line)
            prefix = k "="
            if (index(line, prefix) != 1) next
            v = substr(line, length(prefix) + 1)
            sub(/[[:space:]]+$/, "", v)
            if (length(v) >= 2 && substr(v, 1, 1) == "\"" && substr(v, length(v), 1) == "\"") {
                v = substr(v, 2, length(v) - 2)
                gsub(/\\"/, "\"", v)
                gsub(/\\\\/, "\\", v)
            } else if (length(v) >= 2 && substr(v, 1, 1) == "\047" && substr(v, length(v), 1) == "\047") {
                v = substr(v, 2, length(v) - 2)
            }
            val = v
            found = 1
        }
        END { if (found) print val }
    ' "$file" 2>/dev/null
}

check_os() {
    local os_file="${GT_OS_RELEASE:-/etc/os-release}"
    if [ ! -f "$os_file" ]; then
        log_error "$(_t_or err_os_unknown 'Failed to detect OS. Linux is required.')"
        return 1
    fi
    local os_id os_pretty
    os_id=$(gt_os_release_field ID "$os_file" || true)
    os_pretty=$(gt_os_release_field PRETTY_NAME "$os_file" || true)
    case "$os_id" in
        ubuntu|debian|centos|rocky|almalinux|fedora|rhel)
            log_dim "OS: ${os_pretty:-$os_id}"
            return 0
            ;;
        *)
            log_warning "OS ${os_id:-unknown} may be incompatible. Supported: Ubuntu, Debian, CentOS, Rocky."
            return 0
            ;;
    esac
}

get_arch() {
    local arch
    arch=$(uname -m)
    case "$arch" in
        x86_64|amd64) echo "amd64" ;;
        aarch64|arm64) echo "arm64" ;;
        armv7*|armhf) echo "armv7" ;;
        *) echo "$arch" ;;
    esac
}

get_pkg_manager() {
    if command -v apt-get &>/dev/null; then echo "apt"
    elif command -v dnf &>/dev/null; then echo "dnf"
    elif command -v yum &>/dev/null; then echo "yum"
    else echo "unknown"
    fi
}

install_pkg() {
    local pkg="$1"
    case "$(get_pkg_manager)" in
        apt) apt_install "$pkg" ;;
        dnf) dnf install -y -q "$pkg" ;;
        yum) yum install -y -q "$pkg" ;;
        *) log_error "$(_t_or err_bad_pkg_mgr 'Unknown package manager')"; return 1 ;;
    esac
}

# ── apt lock wait + install ─────────────────────────────────────────────────
# На свежих Ubuntu/Debian unattended-upgrades часто держит dpkg lock на старте
# → любой apt-get install падает с "Could not get lock /var/lib/dpkg/lock-frontend".
# Эти функции ждут освобождения лока до 300с, потом запускают apt с нативным
# таймаутом DPkg::Lock::Timeout. Использовать везде, где раньше был
# "apt-get install ...".
apt_lock_wait() {
    local max_wait="${1:-300}"
    local waited=0
    local warned=0
    while fuser /var/lib/dpkg/lock-frontend &>/dev/null \
          || fuser /var/lib/dpkg/lock &>/dev/null \
          || fuser /var/lib/apt/lists/lock &>/dev/null \
          || pgrep -f '^/usr/bin/unattended-upgrade' &>/dev/null; do
        if [ "$warned" = "0" ]; then
            log_warning "apt/dpkg locked by unattended-upgrades, waiting up to ${max_wait}s..."
            warned=1
        fi
        sleep 3
        waited=$((waited + 3))
        if [ "$waited" -ge "$max_wait" ]; then
            log_error "apt lock not released after ${max_wait}s"
            log_dim "Manual fix: systemctl stop unattended-upgrades && killall -9 unattended-upgr 2>/dev/null; dpkg --configure -a"
            return 1
        fi
    done
    [ "$warned" = "1" ] && log_success "apt lock released (waited ${waited}s)"
    return 0
}

# apt_install <pkg> [pkg2 ...] — ждёт lock + ставит пакеты + показывает ошибку
apt_install() {
    [ $# -eq 0 ] && return 0
    apt_lock_wait || return 1
    export DEBIAN_FRONTEND=noninteractive
    local opts="-o DPkg::Lock::Timeout=120"
    local err_file; err_file=$(mktemp 2>/dev/null || echo /tmp/apt_err.$$)
    if ! apt-get $opts install -y -qq "$@" 2>"$err_file"; then
        log_error "apt-get install failed: $*"
        [ -s "$err_file" ] && tail -n 5 "$err_file" | sed 's/^/    /' >&2
        rm -f "$err_file"
        return 1
    fi
    rm -f "$err_file"
    return 0
}

# apt_update — тихий update с ожиданием лока
apt_update() {
    apt_lock_wait || return 1
    export DEBIAN_FRONTEND=noninteractive
    apt-get -o DPkg::Lock::Timeout=120 update -qq 2>/dev/null || true
    return 0
}

# ── Зависимости GoTelegram ──────────────────────────────────────────────────
# Полный список внешних команд, которые скрипт использует. Для каждой команды
# указан пакет на apt и dnf/yum (имена различаются: например dig = dnsutils на
# Debian, bind-utils на RHEL).
#
# КРИТИЧЕСКИЕ (без них скрипт просто не работает):
#   jq       — парсинг config.json, templates_catalog.json
#   curl     — скачивание telemt и проверки HTTPS
#   openssl  — генерация секретов, шифрование бекапов, SSL проверка
#   git      — клонирование шаблонов через download_template
#   xxd      — hex-encode домена для fake-TLS секрета (ee-prefix)
#   tar      — распаковка telemt архива и бекапы
#   dig      — DNS-проверка домена в Pro-режиме
#
# ЖЕЛАТЕЛЬНЫЕ (есть fallback, но с ними лучше):
#   qrencode  — QR-коды для прокси-ссылок
#   bc        — красивое форматирование чисел в статистике
#   logrotate — почасовая ротация логов (иначе работает только сторож бюджета)
#
# Pro-режим доустанавливает nginx/certbot через install_nginx/install_certbot
# (они большие и нужны только если пользователь выбрал Pro).

# Маппинг команды -> (apt_pkg, dnf_pkg). apt_pkg_for_cmd <cmd>
apt_pkg_for_cmd() {
    case "$1" in
        dig)       echo "dnsutils" ;;
        xxd)       echo "xxd" ;;           # Ubuntu 22+: отдельный пакет, fallback ниже
        nslookup)  echo "dnsutils" ;;
        host)      echo "dnsutils" ;;
        ss)        echo "iproute2" ;;
        netstat)   echo "net-tools" ;;
        flock)     echo "util-linux" ;;
        iptables)  echo "iptables" ;;
        *)         echo "$1" ;;            # команда == имя пакета
    esac
}

dnf_pkg_for_cmd() {
    case "$1" in
        dig|nslookup|host) echo "bind-utils" ;;
        xxd)               echo "vim-common" ;;
        ss)                echo "iproute" ;;
        netstat)           echo "net-tools" ;;
        flock)             echo "util-linux" ;;
        iptables)          echo "iptables" ;;
        *)                 echo "$1" ;;
    esac
}

ensure_deps() {
    # Критические зависимости — без них скрипт не работает.
    # flock используется bot_action_dispatch для сериализации параллельных
    # вызовов (иначе гонка на config.json при одновременных change-template /
    # change-lite-domain из бота).
    local critical=(curl jq openssl git xxd tar dig flock)
    # Желательные — есть fallback, устанавливать всё равно, но не падать если не смогли
    local optional=(qrencode bc iptables logrotate)

    local missing_critical=() missing_optional=() cmd
    for cmd in "${critical[@]}"; do
        command -v "$cmd" &>/dev/null || missing_critical+=("$cmd")
    done
    for cmd in "${optional[@]}"; do
        command -v "$cmd" &>/dev/null || missing_optional+=("$cmd")
    done

    local all_missing=("${missing_critical[@]}" "${missing_optional[@]}")
    [ ${#all_missing[@]} -eq 0 ] && return 0

    # Собираем список пакетов для выбранного менеджера
    local pkg_mgr pkg pkgs=()
    pkg_mgr=$(get_pkg_manager)

    for cmd in "${all_missing[@]}"; do
        case "$pkg_mgr" in
            apt)       pkg=$(apt_pkg_for_cmd "$cmd") ;;
            dnf|yum)   pkg=$(dnf_pkg_for_cmd "$cmd") ;;
            *)         pkg="$cmd" ;;
        esac
        pkgs+=("$pkg")
    done

    # Убираем дубликаты (например dig+nslookup оба = dnsutils)
    local uniq_pkgs=()
    for pkg in "${pkgs[@]}"; do
        local found=0 p
        for p in "${uniq_pkgs[@]}"; do
            [ "$p" = "$pkg" ] && { found=1; break; }
        done
        [ "$found" = "0" ] && uniq_pkgs+=("$pkg")
    done

    if type tf &>/dev/null; then
        log_step "$(tf deps_installing "${all_missing[*]}")"
    else
        log_step "Installing dependencies: ${all_missing[*]} (packages: ${uniq_pkgs[*]})"
    fi

    case "$pkg_mgr" in
        apt)
            apt_update
            apt_install "${uniq_pkgs[@]}" || true
            ;;
        dnf) dnf install -y -q "${uniq_pkgs[@]}" 2>/dev/null ;;
        yum) yum install -y -q "${uniq_pkgs[@]}" 2>/dev/null ;;
        *)
            log_error "Unknown package manager — install manually: ${uniq_pkgs[*]}"
            return 1
            ;;
    esac

    # Фолбэки для xxd: на некоторых системах нужен vim-common вместо xxd
    if ! command -v xxd &>/dev/null && [ "$pkg_mgr" = "apt" ]; then
        apt_install vim-common || true
    fi

    # Повторная проверка критических команд
    local still_missing=()
    for cmd in "${critical[@]}"; do
        command -v "$cmd" &>/dev/null || still_missing+=("$cmd")
    done

    if [ ${#still_missing[@]} -gt 0 ]; then
        log_error "Critical dependencies still missing: ${still_missing[*]}"
        log_error "Install manually and re-run gotelegram"
        return 1
    fi

    # Опциональные — только предупреждение
    local still_missing_opt=()
    for cmd in "${optional[@]}"; do
        command -v "$cmd" &>/dev/null || still_missing_opt+=("$cmd")
    done
    if [ ${#still_missing_opt[@]} -gt 0 ]; then
        log_warning "Optional deps missing (features degraded): ${still_missing_opt[*]}"
    fi

    log_success "Dependencies ready"
    return 0
}

# Быстрая проверка — только смотрит что критические установлены, ничего не ставит.
# Возвращает 0 если всё ок, 1 если что-то отсутствует. Используется на старте
# main() чтобы не дёргать apt-get update при каждом запуске меню.
check_deps_present() {
    local cmd
    for cmd in curl jq openssl git xxd tar dig flock; do
        command -v "$cmd" &>/dev/null || return 1
    done
    return 0
}

check_port() {
    local port="${1:-}" raw="" line=""
    [[ "$port" =~ ^[0-9]+$ ]] || return 1
    raw=$(ss -H -tlnp 2>/dev/null || true)
    if [ -n "$raw" ]; then
        line=$(printf '%s\n' "$raw" | awk -v p=":${port}" '!found && length($4)>=length(p) && substr($4, length($4)-length(p)+1) == p {print; found=1}')
    fi
    if [ -z "$line" ]; then
        raw=$(netstat -tlnp 2>/dev/null || true)
        if [ -n "$raw" ]; then
            line=$(printf '%s\n' "$raw" | awk -v p=":${port}" 'NR>2 && !found && length($4)>=length(p) && substr($4, length($4)-length(p)+1) == p {print; found=1}')
        fi
    fi
    if [ -n "$line" ]; then
        echo "$line"
        return 0  # порт занят
    fi
    return 1  # свободен
}

detect_3xui() {
    local units
    units=$(systemctl list-unit-files 2>/dev/null || true)
    if grep -Eq '^(x-ui|3x-ui)\.service' <<< "$units"; then
        return 0
    fi
    [ -d /etc/x-ui ] || [ -d /usr/local/x-ui ] || [ -f /etc/x-ui/x-ui.db ]
}

detect_3xui_443_listener() {
    local out
    out=$(ss -ltnp 2>/dev/null || true)
    awk '/(:|\])443[[:space:]]/ && tolower($0) ~ /(xray|x-ui|3x-ui)/ { found=1 } END { exit !found }' <<< "$out"
}

warn_3xui_443_conflict() {
    detect_3xui_443_listener || return 1
    log_warning "Обнаружен 3x-ui/Xray, который уже слушает TCP/443."
    log_warning "goTelegram pro не будет молча останавливать или переписывать 3x-ui."
    log_dim "Для настоящего shared-443 нужен один фронтовой TLS/SNI-диспетчер и разные SNI-домены для Xray и goTelegram pro."
    mkdir -p "$GOTELEGRAM_DIR" 2>/dev/null
    cat > "$GOTELEGRAM_DIR/shared-443-3xui.md" <<'EOF' 2>/dev/null || true
# goTelegram pro + 3x-ui on one TCP/443

goTelegram pro detected that 3x-ui/Xray already owns TCP/443. Two independent
processes cannot bind the same IP:port at the same time. A safe shared setup
needs one front TLS/SNI dispatcher on 443 and internal backends, for example:

- dispatcher: 0.0.0.0:443 (nginx stream ssl_preread)
- goTelegram pro telemt: 127.0.0.1:7443
- 3x-ui/Xray inbound: 127.0.0.1:9443
- goTelegram pro nginx mask site: 127.0.0.1:8443

The dispatcher routes Xray SNI domains to Xray. Everything else goes to telemt;
telemt then decides whether the session is MTProxy or regular HTTPS and forwards
the website to nginx through dns_overrides.

goTelegram pro can generate the dispatcher with:

    source /opt/gotelegram/lib/shared443.sh
    shared443_enable <gotelegram-domain> <xray-sni-domain> 127.0.0.1:9443

Move the 3x-ui/Xray inbound from 0.0.0.0:443 to 127.0.0.1:9443 in the panel first,
or nginx will not be able to own the public 443 socket. goTelegram pro intentionally
does not rewrite the 3x-ui SQLite database or generated Xray config without explicit
operator confirmation, because 3x-ui can overwrite manual JSON edits on the next
panel change.
EOF
    return 0
}

check_disk_space() {
    local min_mb="${1:-500}"
    local avail_mb
    avail_mb=$(df -m / | awk 'NR==2 {print $4}')
    if [ "$avail_mb" -lt "$min_mb" ]; then
        if type tf &>/dev/null; then
            log_error "$(tf err_low_disk "$avail_mb" "$min_mb")"
        else
            log_error "Low disk space: ${avail_mb}MB (need ${min_mb}MB+)"
        fi
        return 1
    fi
    return 0
}

# ── Конфигурация GoTelegram (JSON) ──────────────────────────────────────────
save_gotelegram_config() { gt_with_config_lock _save_gotelegram_config_locked "$@"; }
_save_gotelegram_config_locked() {
    mkdir -p "$(dirname "$GOTELEGRAM_CONFIG")"
    local cur_lang
    cur_lang=$(type get_language &>/dev/null && get_language || echo en)
    local port="${3:-443}"
    # не-числовой порт или ведущий ноль развалили бы --argjson и оставили конфиг незаписанным
    if ! [[ "$port" =~ ^[1-9][0-9]*$ ]] || [ "${#port}" -gt 5 ] || [ "$port" -gt 65535 ]; then
        port=443
    fi
    # Мерж поверх старого конфига: cat > с фиксированными 11 полями терял
    # warp_key/warp_egress/telemt_version/stats_enabled/miniapp_path при переустановке
    local old_json
    old_json=$(jq -c 'if type == "object" then . else {} end' "$GOTELEGRAM_CONFIG" 2>/dev/null) || old_json="{}"
    [ -n "$old_json" ] || old_json="{}"
    # temp рядом с целью + mv (как env_file_set): mv в одной ФС атомарен,
    # читатели (бот/панель) не увидят обрезанный config.json
    local tmp
    tmp=$(mktemp "${GOTELEGRAM_CONFIG}.XXXXXX") || return 1
    chmod 600 "$tmp" 2>/dev/null || true
    # Новая установка (в старом конфиге нет installed_at): TLS сайта и WEB — 1.2
    # явным ключом, и пометка разового перевода (lib/website.sh:
    # nginx_tls_force12_once) уже стоит — первое обновление ничего не объявляет.
    # Переустановка поверх старого конфига ключ и пометку не трогает: без пометки
    # перевод сделает следующее обновление.
    jq -n \
        --argjson old "$old_json" \
        --arg tlsmark "${NGINX_TLS_FORCE_MARK:-}" \
        --arg version "$GOTELEGRAM_VERSION" \
        --arg engine "${1:-telemt}" \
        --arg mode "${2:-lite}" \
        --argjson port "$port" \
        --arg secret "${4:-}" \
        --arg mask_host "${5:-google.com}" \
        --arg domain "${6:-}" \
        --arg template_id "${7:-}" \
        --arg language "$cur_lang" \
        --arg now "$(date -Iseconds)" \
        '$old * {
            version: $version,
            engine: $engine,
            mode: $mode,
            port: $port,
            secret: $secret,
            mask_host: $mask_host,
            domain: $domain,
            template_id: $template_id,
            language: $language,
            installed_at: ($old.installed_at // $now),
            updated_at: $now
        }
        + (if ($old.installed_at // "") == "" and $tlsmark != ""
           then {tls_protocols: ($old.tls_protocols // "TLSv1.2"), tls12_forced: ($old.tls12_forced // $tlsmark)}
           else {} end)' > "$tmp" || { rm -f "$tmp"; return 1; }
    chmod 600 "$tmp" 2>/dev/null || true
    mv -f "$tmp" "$GOTELEGRAM_CONFIG" || { rm -f "$tmp"; return 1; }
}

load_gotelegram_config() {
    if [ -f "$GOTELEGRAM_CONFIG" ]; then
        cat "$GOTELEGRAM_CONFIG"
        return 0
    fi
    echo "{}"
    return 1
}

config_get() {
    local key="$1"
    if [ ! -f "$GOTELEGRAM_CONFIG" ]; then
        return 2  # file missing
    fi
    local val
    val=$(jq -r ".$key // empty" "$GOTELEGRAM_CONFIG" 2>/dev/null)
    if [ $? -ne 0 ]; then
        return 3  # invalid JSON
    fi
    if [ -z "$val" ]; then
        return 1  # key missing or empty
    fi
    echo "$val"
    return 0
}

# ── V1 совместимость ─────────────────────────────────────────────────────────
detect_v1_installation() {
    # Проверяем наличие mtg Docker контейнера (v1)
    if command -v docker &>/dev/null; then
        local containers
        containers=$(docker ps -a --format '{{.Names}}' 2>/dev/null || true)
        if grep -Fxq "$V1_CONTAINER_NAME" <<< "$containers"; then
            return 0  # v1 обнаружена
        fi
    fi
    # Проверяем наличие конфига v1
    if [ -f "$V1_CONFIG_FILE" ]; then
        return 0
    fi
    return 1
}

get_v1_config() {
    # Извлекаем данные из работающего v1 контейнера
    if ! command -v docker &>/dev/null; then
        echo "{}"
        return 1
    fi

    local running
    running=$(docker ps --format '{{.Names}}' 2>/dev/null | grep "^${V1_CONTAINER_NAME}$")

    if [ -z "$running" ]; then
        # Пробуем из сохранённого конфига
        if [ -f "$V1_CONFIG_FILE" ]; then
            cat "$V1_CONFIG_FILE"
            return 0
        fi
        echo "{}"
        return 1
    fi

    # Достаём из Docker
    local cmd_str port secret ip
    cmd_str=$(docker inspect "$V1_CONTAINER_NAME" --format='{{range .Config.Cmd}}{{.}} {{end}}' 2>/dev/null)
    secret=$(echo "$cmd_str" | awk '{print $NF}')
    port=$(docker inspect "$V1_CONTAINER_NAME" --format='{{range $p,$c := .HostConfig.PortBindings}}{{(index $c 0).HostPort}}{{end}}' 2>/dev/null)
    ip=$(get_server_ip)

    jq -n \
        --arg secret "$secret" \
        --arg port "${port:-443}" \
        --arg ip "$ip" \
        '{secret: $secret, port: ($port | tonumber), ip: $ip, engine: "mtg"}'
}

migrate_v1_to_v2() {
    log_step "$(_t_or v1_migration_step 'Migrating from v1 (mtg) to v2 (telemt)')"

    local v1_config
    v1_config=$(get_v1_config)

    local old_port old_secret
    old_port=$(echo "$v1_config" | jq -r '.port // 443')
    old_secret=$(echo "$v1_config" | jq -r '.secret // empty')

    if [ -z "$old_secret" ]; then
        log_warning "Failed to extract secret from v1. A new one will be generated."
        return 1
    fi

    echo ""
    echo -e "  ${WHITE}$(_t_or v1_found_title 'Found v1 (mtg) installation:')${NC}"
    if type tf &>/dev/null; then
        echo -e "  $(tf v1_port "$old_port")"
        echo -e "  $(tf v1_secret "${old_secret:0:16}")"
    else
        echo -e "  Port: ${CYAN}${old_port}${NC}"
        echo -e "  Secret: ${CYAN}${old_secret:0:16}...${NC}"
    fi
    echo ""
    echo -e "  ${YELLOW}$(_t_or warning 'Warning'):${NC} $(_t_or v1_incompatible 'mtg secret is NOT directly compatible with telemt.')"
    echo -e "  $(_t_or v1_new_link 'Clients will need a new link.')"
    echo ""
    echo -ne "  $(_t_or v1_stop_migrate 'Stop v1 container and migrate to v2? [Y/n]:') "
    read -r ans
    if [[ "$ans" =~ ^[Nn] ]]; then
        log_info "$(_t_or v1_migration_cancelled 'Migration cancelled. v1 left intact.')"
        return 1
    fi

    # Stop v1
    log_info "$(_t_or v1_stopping 'Stopping v1 container...')"
    docker stop "$V1_CONTAINER_NAME" 2>/dev/null
    docker rm "$V1_CONTAINER_NAME" 2>/dev/null

    # Backup v1 config
    if [ -f "$V1_CONFIG_FILE" ]; then
        mkdir -p "$GOTELEGRAM_DIR"
        cp "$V1_CONFIG_FILE" "$GOTELEGRAM_DIR/v1_backup_proxy.json" 2>/dev/null
        if type tf &>/dev/null; then
            log_success "$(tf v1_config_saved "$GOTELEGRAM_DIR/v1_backup_proxy.json")"
        else
            log_success "v1 config saved to $GOTELEGRAM_DIR/v1_backup_proxy.json"
        fi
    fi

    if type tf &>/dev/null; then
        log_success "$(tf v1_port_freed "$old_port")"
    else
        log_success "v1 stopped. Port $old_port freed."
    fi
    return 0
}

# ── Confirm prompt ───────────────────────────────────────────────────────────
confirm() {
    local default_msg
    default_msg=$(_t_or install_continue_anyway 'Continue?')
    local msg="${1:-$default_msg}"
    local ans=""
    echo -ne "  ${msg} [y/N]: " >&2
    # Читаем из управляющего терминала, а не из stdin: при запуске через bootstrap
    # (exec bash) / пайп stdin может не быть tty, и обычный read получал EOF -> пусто
    # -> [Y/n] трактовал как Yes и ставил/менял БЕЗ согласия. Нет tty/ввода -> No.
    if [ -r /dev/tty ]; then
        IFS= read -r ans </dev/tty || ans="n"
    else
        IFS= read -r ans || ans="n"
    fi
    # Согласие только явное y/yes/д/да: «нет»/«н»/«отмена» не матчили ^[Nn] и сходили за ДА при необратимых операциях
    ans="$(printf '%s' "$ans" | tr -d '[:space:]' | tr 'A-Z' 'a-z')"
    # литералы вместо классов [Дд]: класс с кириллицей матчит побайтово и вне UTF-8 локали пропускает «н» как согласие
    case "$ans" in
        y|yes|д|Д|да|Да|ДА|дА) return 0 ;;
        *) return 1 ;;
    esac
}

# ── Выбор из списка ──────────────────────────────────────────────────────────
select_option() {
    local title="$1"
    shift
    local options=("$@")

    echo "" >&2
    echo -e "  ${BOLD}${WHITE}${title}${NC}" >&2
    echo -e "  ${DIM}$(printf '─%.0s' {1..50})${NC}" >&2
    local i=1
    for opt in "${options[@]}"; do
        echo -e "  ${CYAN}${i})${NC} ${opt}" >&2
        ((i++))
    done
    echo -e "  ${DIM}$(printf '─%.0s' {1..50})${NC}" >&2
    echo -ne "  ${WHITE}$(_t_or choose 'Choose'):${NC} " >&2
    if ! read -r choice; then
        echo "" >&2
        return 1
    fi
    echo "$choice"
}

# ── Генерация случайного hex ─────────────────────────────────────────────────
generate_hex() {
    local len="${1:-32}"
    openssl rand -hex "$((len/2))" 2>/dev/null || head -c "$((len/2))" /dev/urandom | xxd -p | tr -d '\n'
}

# ── Проверка домена ──────────────────────────────────────────────────────────
validate_domain() {
    local domain="$1"
    # Проверяем ЗНАЧЕНИЕ ЦЕЛИКОМ, а не построчно. Прежняя проверка была
    # `echo "$domain" | grep -qE '^…$'`, а grep сопоставляет по строкам и говорит
    # «подходит», если подошла ХОТЯ БЫ ОДНА. Значение вида
    #   a.com\n" \n[access.users]\nhacker = "…"
    # проходило целиком: первой строки хватало. Дальше домен уходит в
    # generate_telemt_toml и подставляется в TOML-строки (lib/telemt_config.sh:
    # dns_overrides, public_host, tls_domain), а перевод строки внутри базовой
    # TOML-строки недопустим — конфиг становится нечитаемым, и telemt не
    # поднимается при ближайшем перезапуске. [[ =~ ]] сопоставляет строку
    # целиком, поэтому многострочное значение теперь отвергается.
    [[ "$domain" =~ ^([a-zA-Z0-9]([a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?\.)+[a-zA-Z]{2,}$ ]]
}

# ── Init: создание директорий ────────────────────────────────────────────────
init_dirs() {
    mkdir -p "$GOTELEGRAM_DIR" "$BACKUP_DIR" /etc/telemt 2>/dev/null
    touch "$LOG_FILE" 2>/dev/null
}


# ── Дисклеймер (порт из goVLESS). Инфо-режим или gate (--gate, кэш .disclaimer-accepted) ──
show_disclaimer() {
    local gate=false
    [ "${1:-}" = "--gate" ] && gate=true

    # Уже принято? при gate — молча пропускаем
    if $gate && [ -f "${GOTELEGRAM_DIR}/.disclaimer-accepted" ]; then
        return 0
    fi

    echo ""
    echo -e "  ${BOLD}${WHITE}$(t disclaimer_title)${NC}"
    echo -e "  ${DIM}$(printf '─%.0s' {1..58})${NC}"
    echo -e "  ${YELLOW}$(t disclaimer_intro)${NC}"
    echo ""
    echo -e "  ${BOLD}$(t disclaimer_uses_header)${NC}"
    echo -e "  ${DIM}$(t disclaimer_uses_1)${NC}"
    echo -e "  ${DIM}$(t disclaimer_uses_2)${NC}"
    echo -e "  ${DIM}$(t disclaimer_uses_3)${NC}"
    echo -e "  ${DIM}$(t disclaimer_uses_4)${NC}"
    echo -e "  ${DIM}$(t disclaimer_uses_5)${NC}"
    echo ""
    echo -e "  ${BOLD}$(t disclaimer_legal_header)${NC}"
    echo -e "  ${DIM}$(t disclaimer_legal_1)${NC}"
    echo -e "  ${DIM}$(t disclaimer_legal_2)${NC}"
    echo -e "  ${DIM}$(t disclaimer_legal_3)${NC}"
    echo -e "  ${DIM}$(t disclaimer_legal_4)${NC}"
    echo -e "  ${YELLOW}$(t disclaimer_legal_5)${NC}"
    echo ""
    echo -e "  ${BOLD}${RED}$(t disclaimer_prohibited_header)${NC}"
    echo -e "  ${DIM}$(t disclaimer_prohibited_1)${NC}"
    echo -e "  ${DIM}$(t disclaimer_prohibited_2)${NC}"
    echo -e "  ${DIM}$(t disclaimer_prohibited_3)${NC}"
    echo -e "  ${DIM}$(t disclaimer_prohibited_4)${NC}"
    echo ""
    echo -e "  ${YELLOW}$(t disclaimer_anonymity_note)${NC}"
    echo ""

    if ! $gate; then
        return 0  # инфо-режим (меню «О программе»)
    fi

    # Gate: читаем ответ из управляющего терминала, если stdin не tty
    local _src=/dev/stdin
    if [ ! -t 0 ] && { : < /dev/tty; } 2>/dev/null; then _src=/dev/tty; fi
    echo -e "  ${BOLD}$(t disclaimer_accept_prompt)${NC}"
    echo -e "  ${CYAN}1)${NC} $(t disclaimer_agree)"
    echo -e "  ${CYAN}2)${NC} $(t disclaimer_decline)"
    local ans
    while true; do
        echo -ne "  ${BOLD}$(t disclaimer_choice)${NC} "
        if ! read -r ans < "$_src"; then
            echo "" >&2
            log_warning "$(t disclaimer_declined)"
            return 1
        fi
        ans="$(printf '%s' "$ans" | tr -d '[:space:]')"
        case "$ans" in
            1|y|Y|д|Д)
                mkdir -p "$GOTELEGRAM_DIR" 2>/dev/null
                date -u +%Y-%m-%dT%H:%M:%SZ > "${GOTELEGRAM_DIR}/.disclaimer-accepted" 2>/dev/null
                echo -e "  ${DIM}$(tf disclaimer_accepted_marker_hint "${GOTELEGRAM_DIR}/.disclaimer-accepted")${NC}"
                echo ""
                return 0 ;;
            2|n|N|н|Н|"")
                log_warning "$(t disclaimer_declined)"
                return 1 ;;
            *)
                log_warning "$(t invalid_choice)" ;;
        esac
    done
}

# ── Единый замок на /etc/telemt/config.toml ─────────────────────────────────
# Раньше замков было три и они не пересекались: бот и вебка брали
# /run/gotelegram/admin-users.lock, `install.sh --action=*` — свой
# /var/lock/gotelegram-bot-action.lock, а SSH-меню (apply_preset, установка,
# миграция) не брало ничего. Параллельная запись из двух интерфейсов молча
# теряла ключи: в тесте пропало 9 из 40. Теперь путь один и тот же во всех.
GT_CONFIG_LOCK="${GT_CONFIG_LOCK:-/run/gotelegram/admin-users.lock}"
gt_with_config_lock() {
    [ $# -gt 0 ] || return 0
    # реентрантность: flock не рекурсивен, вложенный вызов просто выполняет тело
    if [ -n "${GT_CONFIG_LOCK_HELD:-}" ]; then "$@"; return $?; fi
    command -v flock >/dev/null 2>&1 || { "$@"; return $?; }
    local _timeout="${GT_CONFIG_LOCK_TIMEOUT:-30}"
    [[ "$_timeout" =~ ^[1-9][0-9]*$ ]] || _timeout=30
    mkdir -p "$(dirname "$GT_CONFIG_LOCK")" 2>/dev/null || true
    # Динамический fd (bash 4.1+): жёсткий exec 9> закрывал fd 9, на котором bot_action_dispatch уже держит flock, и молча снимал его замок
    local _gtfd
    # ВАЖНО: скобки обязательны. `exec {fd}>f 2>/dev/null` без группировки вешает
    # перенаправление stderr на ВСЮ оболочку до конца её жизни — после первого же
    # вызова замка все log_error/log_warning уходили в никуда, и пользователь
    # видел молчание вместо ошибок.
    if ! { exec {_gtfd}>"$GT_CONFIG_LOCK"; } 2>/dev/null; then
        log_error "Не удалось открыть замок конфигурации: $GT_CONFIG_LOCK"
        return 75
    fi
    if ! flock -w "$_timeout" "$_gtfd"; then
        { exec {_gtfd}>&-; } 2>/dev/null
        log_error "Конфиг занят другим интерфейсом (таймаут замка ${_timeout}с)"
        return 75
    fi
    local _rc=0
    GT_CONFIG_LOCK_HELD=1 GT_CONFIG_LOCK_FD="$_gtfd" "$@" || _rc=$?
    { exec {_gtfd}>&-; } 2>/dev/null
    return $_rc
}
