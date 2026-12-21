#!/usr/bin/env bash
# lib/mekofix_v4.sh — MEKO fix V4 «Zapret2 MTProto fix» (ЭКСПЕРИМЕНТАЛЬНО)
#
# Идея и первоисточник: @Mekotofeuka — MTPROTO_FIX_By_MEKO/data/zapret2_fix.sh,
# профили v2/v3 (PAWS) и доработки — CHKRON / Liafanx (MTProxyL, MIT).
# Здесь — самостоятельная реализация под неймспейс goTelegram Pro с изоляцией
# туннелей/loopback, контролем sysctl/conntrack и откатом при сбое.
#
# ПРОФИЛИ (V4_PROFILE):
#   v3 (paws, по умолчанию) — окно SYN+ACK + PAWS-сегменты (tsback=120000,
#                            total=55296) + нарезка ServerHello (sh=92); не зависит
#                            от wscale для разрезки ClientHello, работает на
#                            iOS, Android и Desktop из коробки.
#   v2 (tight)             — динамическое окно по wscale из SYN+ACK (win=768,
#                            len=256, release=1400) + disorder/badsum + iOS.
#   v1 (classic)           — классический window+disorder (split=400, win=1400/10)
#                            + iOS-обработка.
#
# РЕЖИМЫ iOS (V4_IOS):
#   split (по умолчанию)   — нарезка ServerHello на сегменты V4_IOS_MSS (92 б).
#   exclude                — не вмешиваться в потоки с отпечатком iOS SYN.
#   normal                 — общая обработка наравне с остальными клиентами.
#
# ПУБЛИЧНЫЙ API:
#   v4_is_installed                                   -> 0/1
#   v4_is_active                                      -> 0/1
#   v4_mode_desc                                      -> краткое описание режима
#   v4_status                                         -> человекочитаемый блок
#   v4_status_json                                    -> валидный JSON одной строкой
#   v4_counters                                       -> счётчики правил nft/iptables
#   v4_install <порт>                                 -> установка + запуск + верификация
#   v4_uninstall                                      -> полный откат (всегда 0)
#   v4_upgrade_if_needed                              -> обновление бинаря/скриптов V4
#   v4_profile_set <v1|v2|v3> [ios] [other_frag]      -> смена профиля/iOS с проверкой
#   v4_ios_set <split|exclude|normal> [mss]           -> смена режима iOS
#   v4_params_set <split_len> <win_synack> <win_ack>  -> параметры v1 + рестарт
#   v4_v2_params_set <win> <len> [release]            -> параметры v2 + рестарт
#   v4_v3_params_set <hold> <total> <chop> [other]    -> параметры v3 + рестарт
#   v4_start | v4_stop | v4_restart                   -> управление службой
#   v4_show_config                                    -> показать conf/lua/юнит/правила
#   v4_selftest                                       -> проверка окружения без установки

# ── Версия модуля ────────────────────────────────────────────────────────────
V4_MODULE_VERSION="2.0"

# ── Профиль и настройки по умолчанию ─────────────────────────────────────────
V4_PROFILE="${V4_PROFILE:-v3}"                       # v3 (paws) | v2 (tight) | v1 (classic)
V4_IOS="${V4_IOS:-split}"                           # split | exclude | normal
V4_IOS_MSS="${V4_IOS_MSS:-92}"                      # размер сегмента ServerHello для iOS (64..1460)

# v3 (PAWS)
V4_V3_HOLD="${V4_V3_HOLD:-500}"                     # окно удержания ClientHello (100..4000)
V4_V3_TOTAL="${V4_V3_TOTAL:-55296}"                 # объём PAWS-сегментов (0 или 4096..200000)
V4_V3_CHOP="${V4_V3_CHOP:-92}"                      # размер нарезки ServerHello (0 или 32..1460)
V4_V3_OTHER_FRAGMENT="${V4_V3_OTHER_FRAGMENT:-on}"  # фрагментация ServerHello для не-iOS (on|off)
V4_V3_PKT_LIMIT="${V4_V3_PKT_LIMIT:-40}"            # число первых пакетов направления в очереди v3

# v2 (tight window)
V4_V2_WIN="${V4_V2_WIN:-768}"                       # целевое окно (1..1400)
V4_V2_LEN="${V4_V2_LEN:-256}"                       # длина фрагмента ClientHello (< win)
V4_V2_RELEASE="${V4_V2_RELEASE:-1400}"              # порог отпускания окна (1..65535)

# v1 (classic)
V4_SPLIT_LEN="${V4_SPLIT_LEN:-400}"                 # размер части ClientHello
V4_WIN_SYNACK="${V4_WIN_SYNACK:-1400}"              # TCP window в SYN+ACK
V4_WIN_ACK="${V4_WIN_ACK:-10}"                      # TCP window в пустых ACK сервера

# Общие параметры nfqws2 / NFQUEUE / исключений
V4_OUT_RANGE="${V4_OUT_RANGE:-a}"
V4_IN_RANGE="${V4_IN_RANGE:-a}"
V4_EXTRA_PORTS="${V4_EXTRA_PORTS:-}"                # доп. порты/диапазоны (через запятую)
V4_EXCLUDE_IFACES_DEFAULT="awg* wg* tun* kawg* kgw-* ppp* vti* xfrm* ipsec*"
V4_EXCLUDE_IFACES="${V4_EXCLUDE_IFACES:-$V4_EXCLUDE_IFACES_DEFAULT}"
V4_UID="${V4_UID:-65534}"                           # nobody:nogroup (без initgroups / совместимо с LXC)
V4_GID="${V4_GID:-65534}"
V4_QNUM_PREF="${V4_QNUM_PREF:-201}"
V4_QNUM_MIN="${V4_QNUM_MIN:-201}"
V4_QNUM_MAX="${V4_QNUM_MAX:-299}"
V4_FWMARK="${V4_FWMARK:-0x40000000}"
V4_CTMARK="${V4_CTMARK:-0x00040000}"
V4_IOS_CTMARK="${V4_IOS_CTMARK:-0x00080000}"
V4_MARK_COMBINED="${V4_MARK_COMBINED:-0x40040000}"
V4_IOS_FWMARK="${V4_IOS_FWMARK:-0x40000}"
V4_WSCALE_MAX_BUF=16777216                          # 16 МБ: wscale<=9 (гранулярность <=512 байт)
V4_WSCALE_OPT_MEM="4096 131072 16777216"
V4_DEBUG="${V4_DEBUG:-0}"

# ── Пин версии zapret2 + контрольные суммы бинаря nfqws2 ─────────────────────
V4_ZAPRET_REPO="${V4_ZAPRET_REPO:-bol-van/zapret2}"
V4_ZAPRET_VER="${V4_ZAPRET_VER:-v1.0.7}"

_v4_pinned_sha() {
    case "${1:-}:${2:-}" in
        v1.0.3:linux-x86_64) echo "abdaa47a5edd2a2aef6401bd5824b5356643c6db45055c251ee31682fbb60a3d" ;;
        v1.0.3:linux-arm64)  echo "27cde1e9568abb04640c1550b7f771d36de73f4305aa76a2628162abb5434105" ;;
        v1.0.4:linux-x86_64) echo "58637c7b9d4bcd2dbd34e83244370df553215bc8cf370f738ac5d53e5c154b60" ;;
        v1.0.4:linux-arm64)  echo "b2827dcad28c2d3fc567cf7da34fd94832a551cbb492e8ce820ab944814a82c6" ;;
        v1.0.7:linux-x86_64) echo "4bb2634f0266bcc3cbe5988f4fc8c5e824649dd11edc418e71a415096c2505b0" ;;
        v1.0.7:linux-arm64)  echo "ca522241267acc290259bce7ef8c99a2f37c5665d63c9f37226f9d14b9805243" ;;
        v1.0.8:linux-x86_64) echo "64e15c01f1c0d29f4f42f3a069dff635d08d53dde59cf64aaf551672e2749e32" ;;
        v1.0.8:linux-arm64)  echo "46d2dc2ddb20d103a3675727531068e7c98f637ae69add5ff4d9b0df04915fea" ;;
        *) echo "" ;;
    esac
}

# ── Имена служб/таблиц/цепочек — строго в нашем неймспейсе ───────────────────
V4_SERVICE="gotelegram-mekofix-v4.service"
V4_NFT_TABLE="gotelegram_mekofix_v4"
V4_IPT_PRE="GT_MEKOFIX_V4_PRE"
V4_IPT_POST="GT_MEKOFIX_V4_POST"
V4_IPT_OUT="GT_MEKOFIX_V4_OUT"
V4_IPT_RAW="GT_MEKOFIX_V4_RAW"

# ── Логгеры-заглушки, если модуль сорсится отдельно от lib/common.sh ─────────
type log_info    >/dev/null 2>&1 || log_info()    { echo -e "  \033[0;36mi\033[0m $*" >&2; }
type log_success >/dev/null 2>&1 || log_success() { echo -e "  \033[0;32m+\033[0m $*" >&2; }
type log_warning >/dev/null 2>&1 || log_warning() { echo -e "  \033[1;33m!\033[0m $*" >&2; }
type log_error   >/dev/null 2>&1 || log_error()   { echo -e "  \033[0;31mx\033[0m $*" >&2; }
type log_step    >/dev/null 2>&1 || log_step()    { echo -e "\n\033[1m  $*\033[0m" >&2; }
type log_dim     >/dev/null 2>&1 || log_dim()     { echo -e "  \033[2m$*\033[0m" >&2; }

# ── Базовые утилиты ──────────────────────────────────────────────────────────
_v4_have() { command -v "${1:-}" >/dev/null 2>&1; }
_v4_dry()  { [ "${V4_DRY_RUN:-0}" = "1" ]; }
_v4_num()  { case "${1:-}" in ''|*[!0-9]*) echo "${2:-0}" ;; *) echo "$1" ;; esac; }

_v4_paths() {
    V4_ROOT="${V4_ROOT:-/opt/gotelegram-mekofix/v4}"
    V4_BIN_DIR="$V4_ROOT/bin"
    V4_BIN="$V4_BIN_DIR/nfqws2"
    V4_RULES="$V4_BIN_DIR/v4-rules.sh"
    V4_LUA_DIR="$V4_ROOT/lua"
    V4_LUA="$V4_LUA_DIR/mtproto.lua"
    V4_ETC_DIR="$V4_ROOT/etc"
    V4_CONF="$V4_ETC_DIR/mtproto.conf"
    V4_STATE="$V4_ETC_DIR/state.conf"
    if _v4_dry; then
        V4_UNIT_DIR="$V4_ROOT/systemd"
        V4_LOG="$V4_ROOT/log/gotelegram-mekofix-v4.log"
        V4_SYSCTL_FILE="${V4_SYSCTL_FILE_OVERRIDE:-$V4_ETC_DIR/99-zz-gotelegram-zapret2.conf}"
        V4_LEGACY_SYSCTL_FILE="$V4_ETC_DIR/99-gotelegram-zapret2.conf"
        V4_MODULES_FILE="${V4_MODULES_FILE_OVERRIDE:-$V4_ETC_DIR/modules-load-zapret2.conf}"
    else
        V4_UNIT_DIR="/etc/systemd/system"
        V4_LOG="/var/log/gotelegram-mekofix-v4.log"
        V4_SYSCTL_FILE="${V4_SYSCTL_FILE_OVERRIDE:-/etc/sysctl.d/99-zz-gotelegram-zapret2.conf}"
        V4_LEGACY_SYSCTL_FILE="/etc/sysctl.d/99-gotelegram-zapret2.conf"
        V4_MODULES_FILE="${V4_MODULES_FILE_OVERRIDE:-/etc/modules-load.d/gotelegram-zapret2.conf}"
    fi
    V4_UNIT="$V4_UNIT_DIR/$V4_SERVICE"
}

_v4_log() {
    _v4_paths
    local d; d=$(dirname "$V4_LOG")
    [ -d "$d" ] || mkdir -p "$d" 2>/dev/null || return 0
    local sz; sz=$(stat -c %s "$V4_LOG" 2>/dev/null || echo 0)
    if [ "$(_v4_num "$sz" 0)" -gt $((20*1024*1024)) ] 2>/dev/null; then
        tail -c $((10*1024*1024)) "$V4_LOG" > "$V4_LOG.tmp" 2>/dev/null && mv "$V4_LOG.tmp" "$V4_LOG"
    fi
    printf '%s [v4] %s\n' "$(date -Iseconds 2>/dev/null || date)" "$*" >> "$V4_LOG" 2>/dev/null || true
}

_v4_run() {
    if _v4_dry; then
        log_dim "[dry-run] $*"
        return 0
    fi
    "$@"
}

_v4_require_root() {
    _v4_dry && return 0
    [ "$(id -u 2>/dev/null || echo 1)" = "0" ] && return 0
    _v4_set_err "нужны права root"
    log_error "Нужны права root"
    return 1
}

# ── Last error capture, directory permissions, and serialization lock ────────
V4_LAST_ERROR=""

_v4_set_err() {
    local msg="${1:-}" clean=""
    msg=$(printf '%s' "$msg" | tr '\r\n\t' '   ' | tr -d '\000-\037\177' | sed -E 's/[[:space:]]+/ /g; s/^ //; s/ $//')
    msg="${msg:0:180}"
    if [ -n "$msg" ]; then
        if _v4_have iconv; then
            clean=$(printf '%s' "$msg" | iconv -f UTF-8 -t UTF-8 -c 2>/dev/null || true)
            [ -n "$clean" ] && msg="$clean"
        elif _v4_have python3; then
            clean=$(printf '%s' "$msg" | python3 -c 'import sys; sys.stdout.write(sys.stdin.buffer.read().decode("utf-8", "ignore"))' 2>/dev/null || true)
            [ -n "$clean" ] && msg="$clean"
        else
            while [ -n "$msg" ]; do
                case "$msg" in
                    *[!\ -~]) msg="${msg%?}" ;;
                    *) break ;;
                esac
            done
        fi
    fi
    V4_LAST_ERROR="$msg"
}

_v4_journal_err() {
    local jout="" line=""
    _v4_have journalctl || return 0
    jout=$(journalctl -u "$V4_SERVICE" -n 15 --no-pager -o cat 2>/dev/null \
        || journalctl -u "$V4_SERVICE" -n 15 --no-pager 2>/dev/null || true)
    [ -n "$jout" ] || return 0
    line=$(printf '%s\n' "$jout" | grep -iE 'error|failed|denied|permitted|invalid|syntax|not accessible|cannot|could not|занят|ошибка' | tail -1)
    [ -n "$line" ] || line=$(printf '%s\n' "$jout" | grep -v '^[[:space:]]*$' | tail -1)
    [ -n "$line" ] && _v4_set_err "$line"
    return 0
}

# Ensure traversal/read permissions for nfqws2 (--uid=65534:65534) even under umask 077.
# Keeps mtproto.conf and state.conf at 0600, nfqws2 and v4-rules.sh at 0755.
_v4_ensure_dir_perms() {
    _v4_paths
    local d parent f
    parent=$(dirname "$V4_ROOT")
    if [ -n "$parent" ] && [ "$parent" != "/" ] && [ "$parent" != "." ] && [ -d "$parent" ] && [ ! -L "$parent" ]; then
        chmod 755 "$parent" 2>/dev/null || true
    fi
    for d in "$V4_ROOT" "$V4_BIN_DIR" "$V4_LUA_DIR" "$V4_ETC_DIR"; do
        if [ -n "$d" ] && [ "$d" != "/" ] && [ "$d" != "." ] && [ -d "$d" ] && [ ! -L "$d" ]; then
            chmod 755 "$d" 2>/dev/null || true
        fi
    done
    if [ -d "$V4_LUA_DIR" ] && [ ! -L "$V4_LUA_DIR" ]; then
        for f in "$V4_LUA_DIR"/zapret-*.lua "$V4_LUA_DIR"/zapret-*.lua.gz; do
            if [ -f "$f" ] && [ ! -L "$f" ]; then
                chmod 644 "$f" 2>/dev/null || true
            fi
        done
    fi
    return 0
}

# Dedicated flock for MEKO V4 mutating operations.
# Global lock order: warp-iface.lock -> admin-users.lock -> mekofix-v4.lock.
# Runs target in the current shell (no subshell) so V4_LAST_ERROR and state survive.
_v4_with_lock() {
    [ $# -gt 0 ] || return 0
    if [ "${V4_LOCK_HELD:-0}" = "1" ]; then "$@"; return $?; fi
    command -v flock >/dev/null 2>&1 || { "$@"; return $?; }
    _v4_paths
    local _lock_file _timeout _v4fd="" _rc=0 _prev_held="${V4_LOCK_HELD:-0}"
    if _v4_dry; then
        _lock_file="${V4_LOCK_FILE:-$V4_ROOT/.mekofix-v4.lock}"
    else
        _lock_file="${V4_LOCK_FILE:-/run/gotelegram/mekofix-v4.lock}"
    fi
    _timeout="${V4_LOCK_TIMEOUT:-120}"
    [[ "$_timeout" =~ ^[1-9][0-9]*$ ]] || _timeout=120
    mkdir -p "$(dirname "$_lock_file")" 2>/dev/null || true
    if [ "${BASH_VERSINFO[0]:-4}" -gt 4 ] || { [ "${BASH_VERSINFO[0]:-4}" -eq 4 ] && [ "${BASH_VERSINFO[1]:-0}" -ge 1 ]; }; then
        if ! { exec {_v4fd}>"$_lock_file"; } 2>/dev/null; then
            _v4_set_err "не удалось открыть замок MEKO V4: $_lock_file"
            log_error "$V4_LAST_ERROR"
            return 75
        fi
        if ! flock -w "$_timeout" "$_v4fd"; then
            { exec {_v4fd}>&-; } 2>/dev/null
            _v4_set_err "MEKO V4 занят другой операцией (таймаут замка ${_timeout}с)"
            log_error "$V4_LAST_ERROR"
            return 75
        fi
        V4_LOCK_HELD=1
        "$@" || _rc=$?
        V4_LOCK_HELD="$_prev_held"
        { exec {_v4fd}>&-; } 2>/dev/null
        return $_rc
    fi
    if ! { exec 8>"$_lock_file"; } 2>/dev/null; then
        _v4_set_err "не удалось открыть замок MEKO V4: $_lock_file"
        log_error "$V4_LAST_ERROR"
        return 75
    fi
    if ! flock -w "$_timeout" 8; then
        { exec 8>&-; } 2>/dev/null
        _v4_set_err "MEKO V4 занят другой операцией (таймаут замка ${_timeout}с)"
        log_error "$V4_LAST_ERROR"
        return 75
    fi
    V4_LOCK_HELD=1
    "$@" || _rc=$?
    V4_LOCK_HELD="$_prev_held"
    { exec 8>&-; } 2>/dev/null
    return $_rc
}

# ── Валидация параметров ─────────────────────────────────────────────────────
_v4_norm_profile() {
    case "${1:-}" in
        v1|v2|v3) printf '%s\n' "$1" ;;
        *) return 1 ;;
    esac
}

_v4_norm_ios() {
    case "${1:-}" in
        split|exclude|normal) printf '%s\n' "$1" ;;
        bypass)               printf 'exclude\n' ;;
        *) return 1 ;;
    esac
}

_v4_validate_v1() {
    local sl="${1:-}" ws="${2:-}" wa="${3:-}" v
    for v in "$sl" "$ws" "$wa"; do
        [[ "$v" =~ ^[0-9]+$ ]] || return 1
    done
    [ "$sl" -ge 20 ] && [ "$sl" -le 1400 ] || return 1
    [ "$ws" -ge 1 ] && [ "$ws" -le 65535 ] || return 1
    [ "$wa" -ge 1 ] && [ "$wa" -le 65535 ] || return 1
    return 0
}

_v4_validate_v2() {
    local win="${1:-}" len="${2:-}" rel="${3:-$V4_V2_RELEASE}"
    [[ "$win" =~ ^[1-9][0-9]{0,3}$ && "$len" =~ ^[1-9][0-9]{0,3}$ ]] || return 1
    [ "$win" -le 1400 ] && [ "$len" -lt "$win" ] || return 1
    [[ "$rel" =~ ^[1-9][0-9]{0,4}$ ]] && [ "$rel" -le 65535 ] || return 1
    return 0
}

_v4_validate_v3() {
    local hold="${1:-}" total="${2:-}" chop="${3:-}" ofrag="${4:-$V4_V3_OTHER_FRAGMENT}"
    [[ "$hold" =~ ^[1-9][0-9]{0,3}$ ]] && [ "$hold" -ge 100 ] && [ "$hold" -le 4000 ] || return 1
    [[ "$total" =~ ^[0-9]{1,6}$ ]] && [ "$total" -le 200000 ] || return 1
    [ "$total" -eq 0 ] || [ "$total" -ge 4096 ] || return 1
    [[ "$chop" =~ ^[0-9]{1,4}$ ]] && [ "$chop" -le 1460 ] || return 1
    [ "$chop" -eq 0 ] || [ "$chop" -ge 32 ] || return 1
    case "$ofrag" in on|off) ;; *) return 1 ;; esac
    return 0
}

_v4_validate_ios() {
    local mode="${1:-}" mss="${2:-$V4_IOS_MSS}"
    _v4_norm_ios "$mode" >/dev/null || return 1
    [[ "$mss" =~ ^[1-9][0-9]{0,3}$ ]] && [ "$mss" -ge 64 ] && [ "$mss" -le 1460 ]
}

_v4_validate_extra_ports() {
    local spec="${1:-}" p a b
    [ -z "$spec" ] && return 0
    local IFS=','
    for p in $spec; do
        p="${p// /}"
        [ -z "$p" ] && continue
        if [[ "$p" =~ ^([0-9]{1,5})-([0-9]{1,5})$ ]]; then
            a="${BASH_REMATCH[1]}"; b="${BASH_REMATCH[2]}"
            [ "$a" -ge 1 ] && [ "$a" -le 65535 ] && [ "$b" -ge 1 ] && [ "$b" -le 65535 ] && [ "$a" -le "$b" ] || return 1
        elif [[ "$p" =~ ^[0-9]{1,5}$ ]]; then
            [ "$p" -ge 1 ] && [ "$p" -le 65535 ] || return 1
        else
            return 1
        fi
    done
    return 0
}

# Возвращает 0, если хотя бы один порт или диапазон a-b в списке перекрывает SSH-порт.
_v4_ports_overlap_ssh() {
    local spec="${1:-}" ssh_list p a b q
    [ -z "$spec" ] && return 1
    ssh_list=$(_v4_ssh_ports)
    local IFS=','
    for p in $spec; do
        p="${p// /}"
        [ -z "$p" ] && continue
        if [[ "$p" =~ ^([0-9]{1,5})-([0-9]{1,5})$ ]]; then
            a=$((10#${BASH_REMATCH[1]})); b=$((10#${BASH_REMATCH[2]}))
            local IFS=$' \t\n'
            for q in $ssh_list; do
                [[ "$q" =~ ^[0-9]+$ ]] || continue
                [ "$a" -le "$q" ] && [ "$q" -le "$b" ] && return 0
            done
        elif [[ "$p" =~ ^[0-9]{1,5}$ ]]; then
            a=$((10#$p))
            local IFS=$' \t\n'
            for q in $ssh_list; do
                [[ "$q" =~ ^[0-9]+$ ]] || continue
                [ "$a" -eq "$q" ] && return 0
            done
        fi
    done
    return 1
}

_v4_validate_ifaces() {
    local spec="${1:-}" item was_noglob=0
    [ -z "$spec" ] && return 0
    case $- in *f*) was_noglob=1 ;; esac
    set -f
    for item in $spec; do
        if ! [[ "$item" =~ ^[A-Za-z0-9_.*@:-]+$ ]]; then
            [ "$was_noglob" = "0" ] && set +f
            return 1
        fi
    done
    [ "$was_noglob" = "0" ] && set +f
    return 0
}

_v4_filter_ports() {
    local main="${1:-${V4_PORT:-443}}" extra="${2:-${V4_EXTRA_PORTS:-}}" list p
    list="$main"
    if [ -n "$extra" ]; then
        local IFS=','
        for p in $extra; do
            p="${p// /}"
            [ -n "$p" ] || continue
            [ "$p" = "$main" ] && continue
            list="${list},${p}"
        done
    fi
    printf '%s\n' "$list"
}

_v4_nft_port_spec() {
    local list; list=$(_v4_filter_ports "${1:-${V4_PORT:-443}}" "${2:-${V4_EXTRA_PORTS:-}}")
    case "$list" in
        *,*) printf '{ %s }\n' "${list//,/, }" ;;
        *)   printf '%s\n' "$list" ;;
    esac
}

# ── Состояние установки (свой парсер, без source — файл не исполняем) ────────
_v4_state_save() {
    _v4_paths
    mkdir -p "$V4_ETC_DIR" 2>/dev/null || return 1
    _v4_ensure_dir_perms
    local tmp
    tmp=$(mktemp "${V4_STATE}.XXXXXX") || return 1
    chmod 600 "$tmp" 2>/dev/null || true
    cat > "$tmp" <<EOF
# goTelegram Pro — MEKO fix V4, состояние установки. Не редактировать вручную.
V4_PORT='${V4_PORT:-}'
V4_EXTRA_PORTS='${V4_EXTRA_PORTS:-}'
V4_QNUM='${V4_QNUM:-}'
V4_PROFILE='${V4_PROFILE:-v3}'
V4_IOS='${V4_IOS:-split}'
V4_IOS_MSS='${V4_IOS_MSS:-92}'
V4_V3_HOLD='${V4_V3_HOLD:-500}'
V4_V3_TOTAL='${V4_V3_TOTAL:-55296}'
V4_V3_CHOP='${V4_V3_CHOP:-92}'
V4_V3_OTHER_FRAGMENT='${V4_V3_OTHER_FRAGMENT:-on}'
V4_V2_WIN='${V4_V2_WIN:-768}'
V4_V2_LEN='${V4_V2_LEN:-256}'
V4_V2_RELEASE='${V4_V2_RELEASE:-1400}'
V4_SPLIT_LEN='${V4_SPLIT_LEN:-400}'
V4_WIN_SYNACK='${V4_WIN_SYNACK:-1400}'
V4_WIN_ACK='${V4_WIN_ACK:-10}'
V4_EXCLUDE_IFACES='${V4_EXCLUDE_IFACES:-$V4_EXCLUDE_IFACES_DEFAULT}'
V4_UID='${V4_UID:-65534}'
V4_GID='${V4_GID:-65534}'
V4_BACKEND='${V4_BACKEND:-}'
V4_ZAPRET_VER='${V4_ZAPRET_VER:-}'
V4_BIN_SHA='${V4_BIN_SHA:-}'
V4_DEBUG='${V4_DEBUG:-0}'
V4_MODULE_VERSION='${V4_MODULE_VERSION:-}'
V4_INSTALLED_AT='${V4_INSTALLED_AT:-}'
V4_ORIG_TW_REUSE='${V4_ORIG_TW_REUSE:-}'
V4_ORIG_NF_CONNTRACK_ACCT='${V4_ORIG_NF_CONNTRACK_ACCT:-}'
V4_WSCALE_CAPPED='${V4_WSCALE_CAPPED:-0}'
V4_ORIG_RMEM_MAX='${V4_ORIG_RMEM_MAX:-}'
V4_ORIG_WMEM_MAX='${V4_ORIG_WMEM_MAX:-}'
V4_ORIG_TCP_RMEM='${V4_ORIG_TCP_RMEM:-}'
V4_ORIG_TCP_WMEM='${V4_ORIG_TCP_WMEM:-}'
EOF
    mv -f "$tmp" "$V4_STATE" || { rm -f "$tmp" 2>/dev/null; return 1; }
    chmod 600 "$V4_STATE" 2>/dev/null || true
    V4_STATE_ZAPRET_VER="${V4_ZAPRET_VER:-}"
    _V4_LOADED_BACKEND="${V4_BACKEND:-}"
}

_v4_state_reset() {
    V4_PROFILE="v3"; V4_IOS="split"; V4_IOS_MSS="92"
    V4_V3_HOLD="500"; V4_V3_TOTAL="55296"; V4_V3_CHOP="92"; V4_V3_OTHER_FRAGMENT="on"
    V4_V2_WIN="768"; V4_V2_LEN="256"; V4_V2_RELEASE="1400"
    V4_SPLIT_LEN="400"; V4_WIN_SYNACK="1400"; V4_WIN_ACK="10"
    V4_EXTRA_PORTS=""; V4_EXCLUDE_IFACES="$V4_EXCLUDE_IFACES_DEFAULT"
    V4_UID="65534"; V4_GID="65534"; V4_DEBUG="0"; V4_ZAPRET_VER="v1.0.7"
    V4_PORT=""; V4_QNUM=""; V4_BACKEND=""; V4_BIN_SHA=""
    _V4_LOADED_BACKEND=""
    V4_INSTALLED_AT=""; V4_STATE_MODULE_VERSION=""; V4_STATE_ZAPRET_VER=""
    V4_ORIG_TW_REUSE=""; V4_ORIG_NF_CONNTRACK_ACCT=""
    V4_WSCALE_CAPPED=0; V4_ORIG_RMEM_MAX=""; V4_ORIG_WMEM_MAX=""
    V4_ORIG_TCP_RMEM=""; V4_ORIG_TCP_WMEM=""
    _V4_STATE_LOADED=0
}

_v4_state_load() {
    _v4_paths
    if [ ! -f "$V4_STATE" ]; then
        [ "${_V4_STATE_LOADED:-0}" = "1" ] && _v4_state_reset
        _V4_LOADED_BACKEND=""
        _V4_STATE_LOADED=1
        return 0
    fi
    _V4_LOADED_BACKEND=""
    local line key val _loaded_mod="" _has_prof=0 _has_ios=0
    while IFS= read -r line; do
        case "$line" in \#*|'') continue ;; esac
        if [[ "$line" =~ ^(V4_[A-Z0-9_]+)=\'([^\']*)\'$ ]] || [[ "$line" =~ ^(V4_[A-Z0-9_]+)=([A-Za-z0-9_.:/-]+)$ ]]; then
            key="${BASH_REMATCH[1]}"; val="${BASH_REMATCH[2]}"
            case "$key" in
                V4_PORT|V4_EXTRA_PORTS|V4_QNUM|V4_IOS_MSS|\
                V4_V3_HOLD|V4_V3_TOTAL|V4_V3_CHOP|V4_V3_OTHER_FRAGMENT|\
                V4_V2_WIN|V4_V2_LEN|V4_V2_RELEASE|\
                V4_SPLIT_LEN|V4_WIN_SYNACK|V4_WIN_ACK|\
                V4_EXCLUDE_IFACES|V4_UID|V4_GID|V4_BACKEND|\
                V4_BIN_SHA|V4_DEBUG|V4_INSTALLED_AT|\
                V4_ORIG_TW_REUSE|V4_ORIG_NF_CONNTRACK_ACCT|V4_WSCALE_CAPPED|\
                V4_ORIG_RMEM_MAX|V4_ORIG_WMEM_MAX|V4_ORIG_TCP_RMEM|V4_ORIG_TCP_WMEM)
                    if [ "$key" = "V4_EXCLUDE_IFACES" ] || [ "$key" = "V4_EXTRA_PORTS" ] || [ -n "$val" ]; then
                        printf -v "$key" '%s' "$val"
                    fi
                    if [ "$key" = "V4_BACKEND" ] && [ -n "$val" ]; then
                        _V4_LOADED_BACKEND="$val"
                    fi
                    ;;
                V4_ZAPRET_VER)
                    [ -n "$val" ] && V4_STATE_ZAPRET_VER="$val"
                    ;;
                V4_PROFILE)
                    if _v4_norm_profile "$val" >/dev/null; then
                        V4_PROFILE="$val"
                        _has_prof=1
                    fi
                    ;;
                V4_IOS)
                    if val=$(_v4_norm_ios "$val"); then
                        V4_IOS="$val"
                        _has_ios=1
                    fi
                    ;;
                V4_MODULE_VERSION)
                    _loaded_mod="$val"
                    ;;
            esac
        fi
    done < "$V4_STATE"
    # Прежние установки 1.0 без V4_PROFILE: не теряем факт, что это была 1.0 (для статуса и upgrade).
    V4_STATE_MODULE_VERSION="${_loaded_mod:-}"
    if [ "$_has_prof" = "0" ] && [ "$_loaded_mod" = "1.0" ]; then
        V4_PROFILE="v1"
    fi
    if [ "$_has_ios" = "0" ]; then
        V4_IOS="${V4_IOS:-split}"
    fi
    _v4_validate_v1 "$V4_SPLIT_LEN" "$V4_WIN_SYNACK" "$V4_WIN_ACK" || {
        V4_SPLIT_LEN=400; V4_WIN_SYNACK=1400; V4_WIN_ACK=10
    }
    _v4_validate_v2 "$V4_V2_WIN" "$V4_V2_LEN" "$V4_V2_RELEASE" || {
        V4_V2_WIN=768; V4_V2_LEN=256; V4_V2_RELEASE=1400
    }
    _v4_validate_v3 "$V4_V3_HOLD" "$V4_V3_TOTAL" "$V4_V3_CHOP" "$V4_V3_OTHER_FRAGMENT" || {
        V4_V3_HOLD=500; V4_V3_TOTAL=55296; V4_V3_CHOP=92; V4_V3_OTHER_FRAGMENT=on
    }
    _v4_validate_ios "$V4_IOS" "$V4_IOS_MSS" || { V4_IOS=split; V4_IOS_MSS=92; }
    _v4_validate_ifaces "$V4_EXCLUDE_IFACES" || V4_EXCLUDE_IFACES="$V4_EXCLUDE_IFACES_DEFAULT"
    _v4_validate_extra_ports "$V4_EXTRA_PORTS" || V4_EXTRA_PORTS=""
    if ! [[ "${V4_UID:-65534}" =~ ^[0-9]+$ ]]; then
        log_warning "Некорректный V4_UID='${V4_UID:-}' — сброшен на 65534"
        V4_UID="65534"
    fi
    if ! [[ "${V4_GID:-65534}" =~ ^[0-9]+$ ]]; then
        log_warning "Некорректный V4_GID='${V4_GID:-}' — сброшен на 65534"
        V4_GID="65534"
    fi
    _V4_STATE_LOADED=1
    return 0
}

# ── Архитектура ──────────────────────────────────────────────────────────────
_v4_arch_tag() {
    case "$(uname -m 2>/dev/null)" in
        x86_64|amd64)   echo "linux-x86_64" ;;
        aarch64|arm64)  echo "linux-arm64" ;;
        *)              echo "" ;;
    esac
}

# ── Порты SSH: на них ставить фикс запрещено ─────────────────────────────────
_v4_ssh_ports() {
    local out=""
    out="$(sed -nE 's/^[[:space:]]*Port[[:space:]]+([0-9]+).*/\1/p' /etc/ssh/sshd_config 2>/dev/null)"
    out="$out $(cat /etc/ssh/sshd_config.d/*.conf 2>/dev/null | sed -nE 's/^[[:space:]]*Port[[:space:]]+([0-9]+).*/\1/p')"
    out="$out $(ss -tlnH 2>/dev/null | grep -E 'sshd|"ssh' | awk '{n=split($4,a,":"); print a[n]}')"
    [ -n "${SSH_CONNECTION:-}" ] && out="$out $(awk '{print $4}' <<< "${SSH_CONNECTION}")"
    # shellcheck disable=SC2086
    out="$(printf '%s\n' $out | grep -E '^[0-9]+$' | sort -un | tr '\n' ' ')"
    [ -z "${out// /}" ] && out="22"
    echo "$out"
}

_v4_port_is_ssh() {
    local p="${1:-}" q
    for q in $(_v4_ssh_ports); do [ "$p" = "$q" ] && return 0; done
    return 1
}

# ── Обнаружение ЧУЖОГО zapret/nfqws — ломать соседей нельзя ──────────────────
_v4_foreign_found() {
    _v4_paths
    local found=0 u d
    for d in /opt/zapret2 /opt/zapret /opt/mtpr-simple/zapret2 /etc/zapret2 /etc/zapret /opt/mtproxyl-zapret2; do
        [ -d "$d" ] || continue
        case "$d" in "$V4_ROOT"*) continue ;; esac
        echo "  каталог: $d"; found=1
    done
    if _v4_have systemctl; then
        local _unit_list
        _unit_list=$(systemctl list-unit-files 2>/dev/null || true)
        for u in zapret zapret2 nfqws nfqws2 mtpr-zapret2 mtproxyl-zapret2; do
            if printf '%s\n' "$_unit_list" | awk -v re="^${u}(@[^[:space:]]*)?[.]service" '$0 ~ re { f=1 } END { exit !f }'; then
                echo "  systemd-юнит: ${u}.service"; found=1
            fi
        done
    fi
    if _v4_have nft; then
        local t
        t=$(nft list tables 2>/dev/null | grep -iE 'table (ip|inet|ip6) (MTProto|MTProtoL|zapret[0-9]*|ztest)$' || true)
        [ -n "$t" ] && { echo "  nft-таблицы: $(echo "$t" | tr '\n' ';')"; found=1; }
    fi
    local pids p cmd
    pids=$( { pgrep -x nfqws2 2>/dev/null; pgrep -x nfqws 2>/dev/null; } || true )
    for p in $pids; do
        cmd=$(tr '\0' ' ' < "/proc/$p/cmdline" 2>/dev/null || true)
        case "$cmd" in *"$V4_BIN"*) continue ;; esac
        [ -n "$cmd" ] && { echo "  процесс PID $p: $cmd"; found=1; }
    done
    [ "$found" = "1" ] && return 0
    return 1
}

# ── Проверка зависимостей ────────────────────────────────────────────────────
_v4_check_deps() {
    _v4_paths
    local fatal=0 arch
    arch=$(_v4_arch_tag)
    if [ -z "$arch" ]; then
        _v4_set_err "архитектура $(uname -m 2>/dev/null) не поддерживается"
        log_error "Архитектура $(uname -m 2>/dev/null) не поддерживается (нужен x86_64 или arm64)"
        fatal=1
    else
        log_dim "Архитектура: $(uname -m) → ${arch}"
    fi

    local c
    for c in curl tar sha256sum; do
        if ! _v4_have "$c"; then
            if [ "$c" = "sha256sum" ] && _v4_have shasum; then
                log_dim "sha256sum нет, будет использован shasum -a 256"
            else
                _v4_set_err "не найдена утилита: $c"
                log_error "Не найдена утилита: $c"; fatal=1
            fi
        fi
    done

    if ! _v4_have systemctl; then
        _v4_set_err "systemd (systemctl) не найден"
        log_error "systemd (systemctl) не найден — модуль рассчитан на systemd"; fatal=1
    fi

    if [ -n "${V4_BACKEND:-}" ]; then
        if [ "$V4_BACKEND" != "nft" ] && [ "$V4_BACKEND" != "iptables" ]; then
            _v4_set_err "неизвестный бэкенд: ${V4_BACKEND}"
            log_error "Неизвестный бэкенд: ${V4_BACKEND} (допустимо nft или iptables)"; fatal=1
        elif ! _v4_have "$V4_BACKEND"; then
            _v4_set_err "бэкенд ${V4_BACKEND} не найден"
            log_error "Бэкенд ${V4_BACKEND} задан принудительно, но утилита не найдена"; fatal=1
        else
            log_dim "Бэкенд правил задан принудительно: ${V4_BACKEND}"
        fi
    elif _v4_have nft; then
        V4_BACKEND="nft"
    elif _v4_have iptables; then
        V4_BACKEND="iptables"
        log_warning "nft не найден — используется iptables (запасной вариант)"
    else
        _v4_set_err "нет ни nft, ни iptables"
        log_error "Нет ни nft, ни iptables — правила NFQUEUE применить нечем"; fatal=1
    fi

    _v4_run modprobe nf_conntrack 2>/dev/null || true
    _v4_run modprobe nfnetlink_queue 2>/dev/null || true
    if ! _v4_dry; then
        if [ ! -e /proc/net/netfilter/nfnetlink_queue ] && ! grep -qE '^nfnetlink_queue' /proc/modules 2>/dev/null; then
            log_warning "Модуль ядра nfnetlink_queue не обнаружен — NFQUEUE может не работать"
        fi
    fi

    if _v4_have ldconfig && ! ldconfig -p 2>/dev/null | grep -q 'libnetfilter_queue'; then
        log_dim "libnetfilter_queue в системе нет — это нормально: nfqws2 собран статически"
    fi

    [ "$fatal" = "1" ] && return 1
    return 0
}

# ── NFQUEUE: занятость и поиск свободной очереди ─────────────────────────────
_v4_queue_in_use() {
    local q="${1:-}"
    local proc_file="${V4_NFQ_PROC_FILE:-/proc/net/netfilter/nfnetlink_queue}"
    [[ "$q" =~ ^[0-9]+$ ]] || return 1
    if [ -r "$proc_file" ]; then
        awk -v q="$q" '$1 ~ /^[0-9]+$/ && ($1+0)==(q+0) { f=1 } END { exit !f }' "$proc_file" 2>/dev/null && return 0
    fi
    if _v4_have nft; then
        nft list ruleset 2>/dev/null | awk -v q="$q" -v own="${V4_NFT_TABLE}" '
            BEGIN { skip = 0; depth = 0; found = 0; qn = q + 0 }
            {
                line = $0
                sub(/#.*/, "", line)
                if (!skip && line ~ ("^[[:space:]]*table[[:space:]]+(ip|inet|ip6)[[:space:]]+" own "([[:space:]]|\\{|$)")) {
                    skip = 1
                    depth = 0
                }
                if (skip) {
                    tmp = line; n_open = gsub(/\{/, "{", tmp)
                    tmp = line; n_close = gsub(/\}/, "}", tmp)
                    depth += n_open - n_close
                    if (depth <= 0 && (n_open > 0 || n_close > 0)) skip = 0
                    next
                }
                rest = line
                while (match(rest, /(^|[[:space:];{])queue([[:space:]]|$)/)) {
                    rest = substr(rest, RSTART + RLENGTH)
                    stmt = rest
                    sub(/[;}].*/, "", stmt)
                    if (match(stmt, /(^|[[:space:]])(num|to)[[:space:]]+[0-9]+(-[0-9]+)?([^0-9]|$)/)) {
                        tok = substr(stmt, RSTART, RLENGTH)
                        sub(/^.*(num|to)[[:space:]]+/, "", tok)
                        sub(/[^0-9-].*$/, "", tok)
                        if (index(tok, "-") > 0) {
                            split(tok, ab, "-")
                            if (qn >= (ab[1] + 0) && qn <= (ab[2] + 0)) found = 1
                        } else if (qn == (tok + 0)) {
                            found = 1
                        }
                    }
                }
            }
            END { exit !found }
        ' && return 0
    fi
    local ipt_cmd
    for ipt_cmd in iptables-save ip6tables-save; do
        if _v4_have "$ipt_cmd"; then
            "$ipt_cmd" 2>/dev/null | awk -v q="$q" \
                -v c1="${V4_IPT_PRE}" -v c2="${V4_IPT_POST}" \
                -v c3="${V4_IPT_OUT}" -v c4="${V4_IPT_RAW}" '
                BEGIN { found = 0; qn = q + 0 }
                {
                    if ($0 ~ ("^-A (" c1 "|" c2 "|" c3 "|" c4 ")[[:space:]]")) next
                    rest = $0
                    while (match(rest, /--queue-num[[:space:]]+[0-9]+([^0-9]|$)/)) {
                        tok = substr(rest, RSTART, RLENGTH)
                        rest = substr(rest, RSTART + RLENGTH)
                        sub(/^--queue-num[[:space:]]+/, "", tok)
                        sub(/[^0-9].*$/, "", tok)
                        if (qn == (tok + 0)) found = 1
                    }
                    rest = $0
                    while (match(rest, /--queue-balance[[:space:]]+[0-9]+:[0-9]+([^0-9]|$)/)) {
                        tok = substr(rest, RSTART, RLENGTH)
                        rest = substr(rest, RSTART + RLENGTH)
                        sub(/^--queue-balance[[:space:]]+/, "", tok)
                        sub(/[^0-9:].*$/, "", tok)
                        split(tok, ab, ":")
                        if (qn >= (ab[1] + 0) && qn <= (ab[2] + 0)) found = 1
                    }
                }
                END { exit !found }
            ' && return 0
        fi
    done
    return 1
}

_v4_find_free_queue() {
    local q
    if ! _v4_queue_in_use "$V4_QNUM_PREF"; then echo "$V4_QNUM_PREF"; return 0; fi
    for ((q=V4_QNUM_MIN; q<=V4_QNUM_MAX; q++)); do
        _v4_queue_in_use "$q" || { echo "$q"; return 0; }
    done
    return 1
}

# ── Рекомендация по TCP-окну и буферу (wscale) ───────────────────────────────
_v4_wscale_hint() {
    local rmem tcprmem buf wscale=0 shifted scale rec real cur
    rmem=$(sysctl -n net.core.rmem_max 2>/dev/null || echo 212992)
    tcprmem=$(sysctl -n net.ipv4.tcp_rmem 2>/dev/null | awk '{print $3}')
    [ -z "$tcprmem" ] && tcprmem="$rmem"
    rmem=$(_v4_num "$rmem" 212992); tcprmem=$(_v4_num "$tcprmem" 212992)
    buf="$rmem"; [ "$tcprmem" -gt "$rmem" ] 2>/dev/null && buf="$tcprmem"
    shifted="$buf"
    while [ "$shifted" -gt 65535 ] 2>/dev/null && [ "$wscale" -lt 14 ]; do
        wscale=$((wscale+1)); shifted=$((buf >> wscale))
    done
    scale=$((1 << wscale))
    rec=$(( 1399 / scale )); [ "$rec" -lt 1 ] && rec=1
    real=$(( rec * scale ))
    cur=$(_v4_num "${V4_WIN_ACK:-10}" 10)
    echo "wscale=${wscale} scale=${scale} cur_real=$(( cur * scale )) rec_win_ack=${rec} rec_real=${real} buf=${buf}"
}

_v4_wscale_warn() {
    if [ "${V4_PROFILE:-v3}" = "v3" ]; then
        log_dim "Профиль v3 (PAWS): удержание ${V4_V3_HOLD}, поток ${V4_V3_TOTAL}, фрагмент ServerHello ${V4_V3_CHOP}"
        return 0
    fi
    local h scale cur_real rec
    h=$(_v4_wscale_hint)
    scale=$(sed -nE 's/.*scale=([0-9]+) .*/\1/p' <<< "$h")
    cur_real=$(sed -nE 's/.*cur_real=([0-9]+) .*/\1/p' <<< "$h")
    rec=$(sed -nE 's/.*rec_win_ack=([0-9]+) .*/\1/p' <<< "$h")
    scale=$(_v4_num "$scale" 1); cur_real=$(_v4_num "$cur_real" 0); rec=$(_v4_num "$rec" 1)
    if [ "$scale" -ge 1400 ] 2>/dev/null; then
        log_warning "Гранулярность TCP-окна ядра (${scale} б) >= 1400 — дробление ClientHello невозможно"
        log_dim "Уменьшите net.core.rmem_max / net.ipv4.tcp_rmem до <= 16 МБ (16777216) или используйте профиль v3."
        return 1
    fi
    if [ "${V4_PROFILE:-v3}" = "v2" ]; then
        log_dim "Профиль v2: окно в ACK пересчитывается по wscale каждого соединения (цель ${V4_V2_WIN}, шаг ${V4_V2_LEN})"
        return 0
    fi
    if [ "$cur_real" -ge 1400 ] 2>/dev/null; then
        log_warning "win ACK=${V4_WIN_ACK} даёт реальное окно ${cur_real} б (>=1400) — дробление ClientHello не сработает"
        log_dim "Рекомендуемое win ACK: ${rec}  →  v4_params_set ${V4_SPLIT_LEN} ${V4_WIN_SYNACK} ${rec}"
        return 1
    fi
    log_dim "TCP-окно: win ACK=${V4_WIN_ACK} → реально ${cur_real} б (< 1400), дробление сработает"
    return 0
}

# ── Параметры ядра (sysctl + modules-load.d) с сохранением и восстановлением ──
_v4_read_sysctl_line() {
    sysctl -n "$1" 2>/dev/null | tr '\t' ' ' | tr -s ' ' | sed 's/^[[:space:]]*//; s/[[:space:]]*$//'
}

_v4_kernel_apply() {
    _v4_paths
    mkdir -p "$(dirname "$V4_SYSCTL_FILE")" "$(dirname "$V4_MODULES_FILE")" 2>/dev/null || true

    # Загрузка модулей ядра при старте и на каждый запуск
    _v4_run modprobe nf_conntrack 2>/dev/null || true
    _v4_run modprobe nfnetlink_queue 2>/dev/null || true
    printf '# goTelegram Pro — модули ядра для MEKO fix V4 (zapret2)\nnf_conntrack\nnfnetlink_queue\n' \
        > "$V4_MODULES_FILE" 2>/dev/null || true
    chmod 644 "$V4_MODULES_FILE" 2>/dev/null || true

    local rmem_max wmem_max tcp_rmem tcp_wmem tcp_rmax tcp_wmax need_cap=0
    if ! _v4_dry; then
        # Сохраняем прежние значения ТОЛЬКО если ещё не сохраняли в активной сессии V4
        [ -z "${V4_ORIG_TW_REUSE:-}" ] && V4_ORIG_TW_REUSE="$(_v4_read_sysctl_line net.ipv4.tcp_tw_reuse)"
        [ -z "${V4_ORIG_TW_REUSE:-}" ] && V4_ORIG_TW_REUSE="2"
        if [ -z "${V4_ORIG_NF_CONNTRACK_ACCT:-}" ]; then
            V4_ORIG_NF_CONNTRACK_ACCT="$(_v4_read_sysctl_line net.netfilter.nf_conntrack_acct)"
        fi
        rmem_max="$(_v4_num "$(_v4_read_sysctl_line net.core.rmem_max)" 212992)"
        wmem_max="$(_v4_num "$(_v4_read_sysctl_line net.core.wmem_max)" 212992)"
        tcp_rmem="$(_v4_read_sysctl_line net.ipv4.tcp_rmem)"
        tcp_wmem="$(_v4_read_sysctl_line net.ipv4.tcp_wmem)"
        tcp_rmax="$(_v4_num "$(awk '{print $3}' <<< "$tcp_rmem")" 6291456)"
        tcp_wmax="$(_v4_num "$(awk '{print $3}' <<< "$tcp_wmem")" 4194304)"

        if [ "$rmem_max" -gt "$V4_WSCALE_MAX_BUF" ] || [ "$wmem_max" -gt "$V4_WSCALE_MAX_BUF" ] \
           || [ "$tcp_rmax" -gt "$V4_WSCALE_MAX_BUF" ] || [ "$tcp_wmax" -gt "$V4_WSCALE_MAX_BUF" ]; then
            need_cap=1
        fi
        # Если уже поджимали раньше — сохраняем флаг и исходные значения
        if [ "${V4_WSCALE_CAPPED:-0}" = "1" ]; then
            need_cap=1
        elif [ "$need_cap" = "1" ]; then
            V4_WSCALE_CAPPED=1
            [ "$rmem_max" -gt "$V4_WSCALE_MAX_BUF" ] && V4_ORIG_RMEM_MAX="$rmem_max"
            [ "$wmem_max" -gt "$V4_WSCALE_MAX_BUF" ] && V4_ORIG_WMEM_MAX="$wmem_max"
            [ "$tcp_rmax" -gt "$V4_WSCALE_MAX_BUF" ] && V4_ORIG_TCP_RMEM="$tcp_rmem"
            [ "$tcp_wmax" -gt "$V4_WSCALE_MAX_BUF" ] && V4_ORIG_TCP_WMEM="$tcp_wmem"
        fi
    fi

    if [ -n "${V4_LEGACY_SYSCTL_FILE:-}" ] && [ "$V4_LEGACY_SYSCTL_FILE" != "$V4_SYSCTL_FILE" ] && [ -z "${V4_SYSCTL_FILE_OVERRIDE:-}" ]; then
        _v4_run rm -f "$V4_LEGACY_SYSCTL_FILE" 2>/dev/null || true
    fi
    {
        echo "# goTelegram Pro — параметры ядра для MEKO fix V4 (zapret2)"
        echo "# Переиспользование кортежей в TIME_WAIT для клиентов за NAT:"
        echo "net.ipv4.tcp_tw_reuse = 1"
        echo "net.netfilter.nf_conntrack_acct = 1"
        if [ "$need_cap" = "1" ] || [ "${V4_WSCALE_CAPPED:-0}" = "1" ]; then
            echo "# Ограничение TCP-буферов <= 16 МБ (wscale <= 9, гранулярность <= 512 б):"
            if _v4_dry || [ "${rmem_max:-0}" -gt "$V4_WSCALE_MAX_BUF" ] || [ -n "${V4_ORIG_RMEM_MAX:-}" ]; then
                echo "net.core.rmem_max = ${V4_WSCALE_MAX_BUF}"
            fi
            if _v4_dry || [ "${wmem_max:-0}" -gt "$V4_WSCALE_MAX_BUF" ] || [ -n "${V4_ORIG_WMEM_MAX:-}" ]; then
                echo "net.core.wmem_max = ${V4_WSCALE_MAX_BUF}"
            fi
            if _v4_dry || [ "${tcp_rmax:-0}" -gt "$V4_WSCALE_MAX_BUF" ] || [ -n "${V4_ORIG_TCP_RMEM:-}" ]; then
                echo "net.ipv4.tcp_rmem = ${V4_WSCALE_OPT_MEM}"
            fi
            if _v4_dry || [ "${tcp_wmax:-0}" -gt "$V4_WSCALE_MAX_BUF" ] || [ -n "${V4_ORIG_TCP_WMEM:-}" ]; then
                echo "net.ipv4.tcp_wmem = ${V4_WSCALE_OPT_MEM}"
            fi
        fi
    } > "$V4_SYSCTL_FILE" 2>/dev/null || return 1
    chmod 644 "$V4_SYSCTL_FILE" 2>/dev/null || true

    if ! _v4_dry; then
        sysctl -w "net.ipv4.tcp_tw_reuse=1" >/dev/null 2>&1 || true
        sysctl -w "net.netfilter.nf_conntrack_acct=1" >/dev/null 2>&1 || true
        if [ "$need_cap" = "1" ]; then
            [ "$rmem_max" -gt "$V4_WSCALE_MAX_BUF" ] && sysctl -w "net.core.rmem_max=${V4_WSCALE_MAX_BUF}" >/dev/null 2>&1 || true
            [ "$wmem_max" -gt "$V4_WSCALE_MAX_BUF" ] && sysctl -w "net.core.wmem_max=${V4_WSCALE_MAX_BUF}" >/dev/null 2>&1 || true
            [ "$tcp_rmax" -gt "$V4_WSCALE_MAX_BUF" ] && sysctl -w "net.ipv4.tcp_rmem=${V4_WSCALE_OPT_MEM}" >/dev/null 2>&1 || true
            [ "$tcp_wmax" -gt "$V4_WSCALE_MAX_BUF" ] && sysctl -w "net.ipv4.tcp_wmem=${V4_WSCALE_OPT_MEM}" >/dev/null 2>&1 || true
            log_info "TCP-буферы ограничены <= 16 МБ для корректной работы окна (прежние значения сохранены для отката)"
        fi
    fi
    return 0
}

_v4_kernel_restore() {
    local remove_files="${1:-1}"
    _v4_paths
    if [ "$remove_files" = "1" ]; then
        _v4_run rm -f "$V4_SYSCTL_FILE" "$V4_MODULES_FILE"
        if [ -n "${V4_LEGACY_SYSCTL_FILE:-}" ] && [ -z "${V4_SYSCTL_FILE_OVERRIDE:-}" ]; then
            _v4_run rm -f "$V4_LEGACY_SYSCTL_FILE"
        fi
    fi
    if _v4_dry; then
        return 0
    fi
    if [ -n "${V4_ORIG_TW_REUSE:-}" ]; then
        sysctl -w "net.ipv4.tcp_tw_reuse=${V4_ORIG_TW_REUSE}" >/dev/null 2>&1 || true
    fi
    if [ -n "${V4_ORIG_NF_CONNTRACK_ACCT:-}" ]; then
        sysctl -w "net.netfilter.nf_conntrack_acct=${V4_ORIG_NF_CONNTRACK_ACCT}" >/dev/null 2>&1 || true
    fi
    if [ "${V4_WSCALE_CAPPED:-0}" = "1" ]; then
        [ -n "${V4_ORIG_RMEM_MAX:-}" ] && sysctl -w "net.core.rmem_max=${V4_ORIG_RMEM_MAX}" >/dev/null 2>&1 || true
        [ -n "${V4_ORIG_WMEM_MAX:-}" ] && sysctl -w "net.core.wmem_max=${V4_ORIG_WMEM_MAX}" >/dev/null 2>&1 || true
        [ -n "${V4_ORIG_TCP_RMEM:-}" ] && sysctl -w "net.ipv4.tcp_rmem=${V4_ORIG_TCP_RMEM}" >/dev/null 2>&1 || true
        [ -n "${V4_ORIG_TCP_WMEM:-}" ] && sysctl -w "net.ipv4.tcp_wmem=${V4_ORIG_TCP_WMEM}" >/dev/null 2>&1 || true
    fi
    if [ "$remove_files" = "1" ]; then
        V4_ORIG_TW_REUSE=""
        V4_ORIG_NF_CONNTRACK_ACCT=""
        V4_WSCALE_CAPPED=0
        V4_ORIG_RMEM_MAX=""
        V4_ORIG_WMEM_MAX=""
        V4_ORIG_TCP_RMEM=""
        V4_ORIG_TCP_WMEM=""
    fi
    return 0
}

# ── Генерация конфига nfqws2 ─────────────────────────────────────────────────
_v4_write_conf() {
    _v4_paths
    local port="${1:-${V4_PORT:-443}}"
    local filter_ports; filter_ports=$(_v4_filter_ports "$port" "${V4_EXTRA_PORTS:-}")
    mkdir -p "$V4_ETC_DIR" || return 1
    _v4_ensure_dir_perms
    local uid="${V4_UID:-65534}" gid="${V4_GID:-65534}"
    if ! [[ "$uid" =~ ^[0-9]+$ ]]; then
        log_warning "Некорректный V4_UID='${uid}' — сброшен на 65534"
        uid="65534"; V4_UID="65534"
    fi
    if ! [[ "$gid" =~ ^[0-9]+$ ]]; then
        log_warning "Некорректный V4_GID='${gid}' — сброшен на 65534"
        gid="65534"; V4_GID="65534"
    fi
    local dbg=""
    if [ "${V4_DEBUG:-0}" = "1" ]; then
        mkdir -p "$V4_ROOT/log" 2>/dev/null || true
        if [ -d "$V4_ROOT/log" ] && [ ! -L "$V4_ROOT/log" ]; then
            chmod 755 "$V4_ROOT/log" 2>/dev/null || true
            chown "${uid}:${gid}" "$V4_ROOT/log" 2>/dev/null || true
        fi
        local dbg_file="$V4_ROOT/log/nfqws2-debug.log"
        if [ ! -L "$dbg_file" ]; then
            ( umask 077; : >> "$dbg_file" ) 2>/dev/null || true
            if [ -f "$dbg_file" ] && [ ! -L "$dbg_file" ]; then
                chown "${uid}:${gid}" "$dbg_file" 2>/dev/null || true
                chmod 600 "$dbg_file" 2>/dev/null || true
            fi
        fi
        dbg="--debug=@${dbg_file}"
    fi
    printf '%s\n' \
        "Файл mtproto.conf — командная строка nfqws2 (MEKO fix V4)." \
        "Генерируется lib/mekofix_v4.sh, правки будут перезаписаны." \
        "Комментарии в mtproto.conf запрещены: nfqws2 разбирает его как argv." \
        > "${V4_ETC_DIR}/README" 2>/dev/null || true
    chmod 644 "${V4_ETC_DIR}/README" 2>/dev/null || true

    local prof="${V4_PROFILE:-v3}"
    local ios_mode; ios_mode=$(_v4_norm_ios "${V4_IOS:-split}" 2>/dev/null || echo "split")
    {
        echo "--qnum=${V4_QNUM:-${V4_QNUM_PREF:-201}}"
        echo "--fwmark=${V4_FWMARK}"
        echo "--server"
        echo "--uid=${uid}:${gid}"
        [ -n "$dbg" ] && echo "$dbg"
        echo "--lua-init=@${V4_LUA_DIR}/zapret-lib.lua"
        if [ "$prof" = "v3" ]; then
            echo "--lua-init=@${V4_LUA}"
            echo "--filter-tcp=${filter_ports}"
            echo "--out-range=a"
            echo "--in-range=a"
            echo "--payload-disable=all"
            local ios_v3="split" ofrag=""
            case "$ios_mode" in
                exclude) ios_v3="exclude" ;;
                normal)  ios_v3="all" ;;
                split)   ios_v3="split" ;;
            esac
            [ "${V4_V3_OTHER_FRAGMENT:-on}" = "off" ] && ofrag=":other_fragment=off"
            echo "--lua-desync=paws:mode=ts:hold=${V4_V3_HOLD:-500}:total=${V4_V3_TOTAL:-55296}:seg=1300:tsback=120000:seqoff=1073741824:sh=${V4_V3_CHOP:-92}:shlimit=8192:ios=${ios_v3}${ofrag}"
        else
            echo "--lua-init=@${V4_LUA_DIR}/zapret-antidpi.lua"
            echo "--lua-init=@${V4_LUA}"
            echo "--filter-tcp=${filter_ports}"
            echo "--out-range=${V4_OUT_RANGE}"
            echo "--in-range=${V4_IN_RANGE}"
            echo "--payload-disable=all"
            echo "--lua-desync=lets_resend"
        fi
    } > "$V4_CONF"
    chmod 600 "$V4_CONF" 2>/dev/null || true
    return 0
}

# ── Общий Lua-блок для iOS (используется в v1, v2 и v3) ──────────────────────
# Начиная с zapret2 v1.0.5+, nfqws2 отбрасывает завершающую TCP-опцию EOL (kind=0),
# поэтому iOS SYN содержит 7 опций (2,1,3,1,1,8,4) вместо 8 (2,1,3,1,1,8,4,0).
# Функция принимает оба варианта (7 и 8 с EOL=0).
_v4_lua_ios_helper() {
    local ios_mss="${1:-0}"
    cat <<LUAEOF
local IOS_MSS, IOS_LIMIT = ${ios_mss}, 8192
local SEQ_SPACE = 4294967296

local function seq_delta(a, b)
    local d = a - b
    if d < 0 then d = d + SEQ_SPACE end
    return d
end

local function is_ios_syn(tcp)
    if tcp.th_win ~= 65535 or not tcp.options then return false end
    local o, n = tcp.options, #tcp.options
    if n == 8 and o[8] and o[8].kind == 0 then n = 7 end
    return n == 7 and o[1].kind == 2 and o[2].kind == 1 and o[3].kind == 3 and
        o[4].kind == 1 and o[5].kind == 1 and o[6].kind == 8 and o[7].kind == 4
end

local function ios_client_data(ctx, state, tcp, payload)
    if not state.ack0 then return VERDICT_PASS end
    local offset = seq_delta(tcp.th_seq, state.ack0)
    if state.hello_end then
        if state.ios_reply and offset >= state.hello_end and offset < SEQ_SPACE / 2 then
            instance_cutoff(ctx, nil)
        end
    elseif offset < 6 then
        local h = state.hello_header or {}
        state.hello_header = h
        for i = 1, math.min(#payload, 6 - offset) do h[offset + i] = payload:byte(i) end
        if h[1] and h[2] and h[3] and h[4] and h[5] and h[6] then
            local size = h[4] * 256 + h[5]
            if h[1] == 22 and h[2] == 3 and h[6] == 1 and size >= 4 and size <= 16384 then
                state.hello_end = 5 + size
            else
                instance_cutoff(ctx, nil)
            end
        end
    end
    return VERDICT_PASS
end

local function ios_server_data(ctx, desync, state, tcp, payload)
    if #payload == 0 then return VERDICT_PASS end
    if not state.ios_server_seq then return VERDICT_PASS end
    local offset = seq_delta(tcp.th_seq, state.ios_server_seq)
    if not state.hello_end or offset >= IOS_LIMIT then
        if offset >= IOS_LIMIT and offset < SEQ_SPACE / 2 then
            instance_cutoff(ctx, nil)
        elseif not state.hello_end then
            instance_cutoff(ctx, nil)
        end
        return VERDICT_PASS
    end
    state.ios_reply = true
    local limit = math.min(#payload, IOS_LIMIT - offset)
    if limit <= IOS_MSS then return VERDICT_PASS end
    for off = 0, limit - 1, IOS_MSS do
        local piece = payload:sub(off + 1, math.min(off + IOS_MSS, limit))
        if not rawsend_payload_segmented(desync, piece, off) then return VERDICT_PASS end
    end
    if limit < #payload and not rawsend_payload_segmented(desync, payload:sub(limit + 1), limit) then
        return VERDICT_PASS
    end
    return VERDICT_DROP
end
LUAEOF
}

# ── Генерация Lua-скрипта для выбранного профиля ─────────────────────────────
_v4_write_paws_lua() {
    local dst="$1"
    cat > "$dst" <<LUAEOF
-- goTelegram Pro — MEKO fix V4 (zapret2, профиль v3 PAWS) [ЭКСПЕРИМЕНТАЛЬНО]
-- Механика: удержание окна SYN+ACK + PAWS-сегменты (tsback) + нарезка ServerHello.
-- Не требует переразмерки wscale для ClientHello; iOS + Android + Desktop.

local SEQ_SPACE  = 4294967296
local DEF_HOLD   = ${V4_V3_HOLD:-500}
local DEF_TOTAL  = ${V4_V3_TOTAL:-55296}
local DEF_SEG    = 1300
local DEF_TSBACK = 120000
local DEF_SEQOFF = 0x40000000
local DEF_HOLDWIN = ${V4_V3_HOLD:-500}
local DEF_SH     = ${V4_V3_CHOP:-92}
local DEF_SHLIMIT = 8192
local DEF_BANNER = "SSH-2.0-OpenSSH_9.6p1 Ubuntu-3ubuntu13.5\r\n"
local TAIL_CAP   = 8192

local function u32be(d, pos)
    return d:byte(pos) * 16777216 + d:byte(pos + 1) * 65536 + d:byte(pos + 2) * 256 + d:byte(pos + 3)
end

local function u32bin(v)
    v = v % SEQ_SPACE
    return string.char(math.floor(v / 16777216) % 256,
        math.floor(v / 65536) % 256, math.floor(v / 256) % 256, v % 256)
end

local function is_ios_syn(tcp)
    if tcp.th_win ~= 65535 or not tcp.options then return false end
    local o, n = tcp.options, #tcp.options
    if n == 8 and o[8] and o[8].kind == 0 then n = 7 end
    return n == 7 and o[1].kind == 2 and o[2].kind == 1 and o[3].kind == 3 and
        o[4].kind == 1 and o[5].kind == 1 and o[6].kind == 8 and o[7].kind == 4
end

local function ts_shift(dis, delta)
    local tcp = dis.tcp
    if not tcp or not tcp.options then return false end
    local i = find_tcp_option(tcp.options, TCP_KIND_TS)
    if not i then return false end
    local d = tcp.options[i].data
    if not d or #d < 8 then return false end
    local tsval = u32be(d, 1)
    local tsecr = d:sub(5, 8)
    tcp.options[i].data = u32bin(tsval - delta) .. tsecr
    return true
end

local function piece(banner, off, len)
    local s = off == 0 and banner or ""
    if #s >= len then return s:sub(1, len) end
    local fill = "0123456789abcdef"
    local need = len - #s
    local reps = math.ceil(need / #fill)
    return s .. string.rep(fill, reps):sub(1, need)
end

local function fake_desync(desync, dis)
    return {
        dis = dis,
        arg = {},
        ifout = nil,
        fwmark = desync.fwmark,
        tcp_mss = desync.tcp_mss or 1400,
        outgoing = false,
        track = desync.track,
    }
end

local function send_fakes(desync, opt)
    local dis = deepcopy(desync.dis)
    local ok
    if opt.mode == "badseq" then
        dis.tcp.th_seq = (dis.tcp.th_seq + opt.seqoff) % SEQ_SPACE
        ok = true
    else
        ok = ts_shift(dis, opt.tsback)
    end
    if not ok then return 0 end
    dis.payload = ""
    local fake = {
        dis = dis,
        arg = {},
        ifout = desync.ifout,
        fwmark = desync.fwmark,
        tcp_mss = desync.tcp_mss or 1400,
        outgoing = true,
        track = desync.track,
    }
    local sent = 0
    for off = 0, opt.total - 1, opt.seg do
        local len = math.min(opt.seg, opt.total - off)
        if not rawsend_payload_segmented(fake, piece(opt.banner, off, len), off) then break end
        sent = sent + len
    end
    DLOG("paws: sent "..sent.." mode="..opt.mode.." ok="..tostring(ok).." seqoff="..opt.seqoff)
    return sent
end

local function flush_tail(desync, state)
    local list = state.paws_pending
    if not list then return 0 end
    local total = 0
    for i = 1, #list do
        local p = list[i]
        if rawsend_payload_segmented(fake_desync(desync, p.dis), p.dis.payload) then
            total = total + #p.dis.payload
        end
    end
    state.paws_pending = nil
    return total
end

local function stash(state, dis, payload, seq_off)
    if not state.paws_pending then state.paws_pending = {} end
    local used = state.paws_bytes or 0
    if used + #payload > TAIL_CAP then return false end
    local d = deepcopy(dis)
    d.payload = payload
    d.tcp.th_seq = (d.tcp.th_seq + seq_off) % SEQ_SPACE
    table.insert(state.paws_pending, { dis = d })
    state.paws_bytes = used + #payload
    return true
end

function paws(ctx, desync)
    local dis = desync.dis
    local tcp = dis.tcp
    local state = desync.track and desync.track.lua_state
    if not tcp or not state then return VERDICT_PASS end
    local flags = tcp.th_flags
    if bitand(flags, TH_FIN + TH_RST) ~= 0 then return VERDICT_PASS end
    local payload = dis.payload or ""
    local hold = tonumber(desync.arg.hold) or DEF_HOLD
    local mode = desync.arg.mode or "ts"
    local ios_mode = desync.arg.ios or "split"
    local fragment_others = desync.arg.other_fragment ~= "off"
    if state.paws_ios and ios_mode == "exclude" then
        instance_cutoff(ctx, nil)
        return VERDICT_PASS
    end

    if desync.outgoing then
        if bitand(flags, TH_SYN + TH_ACK) == TH_SYN + TH_ACK then
            if state.paws_ios and ios_mode ~= "all" then
                state.paws_sisn = tcp.th_seq
                state.paws_ok = true
                state.paws_ready = true
                DLOG("paws: ios chop only")
                return VERDICT_PASS
            end
            state.paws_client0 = tcp.th_ack
            state.paws_sisn = tcp.th_seq
            local has_ts = find_tcp_option(tcp.options, TCP_KIND_TS) ~= nil
            local effmode = mode
            if mode ~= "chop" and mode ~= "badseq" and not has_ts then effmode = "badseq" end
            state.paws_effmode = effmode
            state.paws_ok = (effmode == "badseq") or (mode == "chop") or has_ts
            DLOG("paws: synack mode="..mode.." eff="..effmode.." ts="..tostring(has_ts))
            if mode == "chop" then state.paws_ready = true; return VERDICT_PASS end
            local hw = tonumber(desync.arg.holdwin) or DEF_HOLDWIN
            if state.paws_ok and hw > 0 then
                tcp.th_win = hw
                state.paws_holdwin = hw
                DLOG("paws: synack win "..hw)
                return VERDICT_MODIFY
            end
            return VERDICT_PASS
        end
        if state.paws_ok and not state.paws_ready and #payload == 0
                and bitand(flags, TH_ACK) ~= 0 then
            local acked = (tcp.th_ack - (state.paws_client0 or 0)) % SEQ_SPACE
            if state.paws_client0 and acked >= hold then
                send_fakes(desync, {
                    mode = state.paws_effmode or mode,
                    total = tonumber(desync.arg.total) or DEF_TOTAL,
                    seg = tonumber(desync.arg.seg) or DEF_SEG,
                    tsback = tonumber(desync.arg.tsback) or DEF_TSBACK,
                    seqoff = tonumber(desync.arg.seqoff) or DEF_SEQOFF,
                    banner = desync.arg.banner or DEF_BANNER,
                })
                state.paws_ready = true
                local sent = flush_tail(desync, state)
                DLOG("paws: tail flushed "..sent)
            end
            return VERDICT_PASS
        end
        if state.paws_ok and state.paws_ready and #payload > 0 and state.paws_sisn then
            local sh = tonumber(desync.arg.sh) or DEF_SH
            local lim = tonumber(desync.arg.shlimit) or DEF_SHLIMIT
            local offset = (tcp.th_seq - (state.paws_sisn + 1)) % SEQ_SPACE
            if sh > 0 and (fragment_others or state.paws_ios) then
                if offset < lim then
                    if #payload <= sh then return VERDICT_PASS end
                    for off = 0, #payload - 1, sh do
                        if not rawsend_payload_segmented(desync, payload:sub(off + 1, off + sh), off) then
                            return VERDICT_PASS
                        end
                    end
                    DLOG("paws: sh chopped "..#payload.." by "..sh.." at "..offset)
                    return VERDICT_DROP
                elseif offset < SEQ_SPACE / 2 then
                    instance_cutoff(ctx, nil)
                end
            else
                instance_cutoff(ctx, nil)
            end
        end
        return VERDICT_PASS
    end

    if (ios_mode ~= "all" or not fragment_others) and #payload == 0 and bitand(flags, TH_SYN + TH_ACK) == TH_SYN and is_ios_syn(tcp) then
        state.paws_ios = true
        if ios_mode == "exclude" then instance_cutoff(ctx, nil) end
        DLOG("paws: ios client mode="..ios_mode)
        return VERDICT_PASS
    end

    if #payload == 0 or not state.paws_client0 or not state.paws_ok then return VERDICT_PASS end
    if state.paws_ready then return VERDICT_PASS end
    local offset = (tcp.th_seq - state.paws_client0) % SEQ_SPACE
    if not state.paws_hold then
        if offset ~= 0 or #payload <= hold then return VERDICT_PASS end
        if (state.paws_bytes or 0) + (#payload - hold) > TAIL_CAP then return VERDICT_PASS end
        local head = payload:sub(1, hold)
        if not rawsend_payload_segmented(desync, head) then return VERDICT_PASS end
        if not stash(state, dis, payload:sub(hold + 1), hold) then return VERDICT_PASS end
        state.paws_hold = true
        DLOG("paws: hold "..hold.." of "..#payload)
        return VERDICT_DROP
    end
    if stash(state, dis, payload, 0) then return VERDICT_DROP end
    state.paws_ready = true
    flush_tail(desync, state)
    return VERDICT_PASS
end
LUAEOF
}

_v4_write_v2_lua() {
    local dst="$1"
    local ios_mss=0
    local ios_mode; ios_mode=$(_v4_norm_ios "${V4_IOS:-split}" 2>/dev/null || echo "split")
    [ "$ios_mode" = "split" ] && ios_mss="${V4_IOS_MSS:-92}"
    cat > "$dst" <<LUAEOF
-- goTelegram Pro — MEKO fix V4 (zapret2, профиль v2: узкое окно + wscale + iOS) [ЭКСПЕРИМЕНТАЛЬНО]
local WIN, LEN, RELEASE_AT = ${V4_V2_WIN:-768}, ${V4_V2_LEN:-256}, ${V4_V2_RELEASE:-1400}
local IOS_MODE = "${ios_mode}"
$(_v4_lua_ios_helper "$ios_mss")

local function get_wscale(options)
    local i = find_tcp_option(options, TCP_KIND_SCALE)
    local data = i and options[i].data
    return math.min(data and data:byte(1) or 0, 14)
end

local function ack_window(shift)
    local unit = 2 ^ shift
    return math.max(math.floor(WIN / unit + 0.5), math.floor(LEN / unit) + 1)
end

function lets_resend(ctx, desync)
    local dis = desync.dis
    local tcp = dis.tcp
    local payload = dis.payload or ""
    local state = desync.track and desync.track.lua_state
    if not tcp or not state then return VERDICT_PASS end
    local flags = tcp.th_flags
    if bitand(flags, TH_FIN + TH_RST) ~= 0 then return VERDICT_PASS end
    if state.ios_exclude then return VERDICT_PASS end

    if not desync.outgoing and bitand(flags, TH_SYN + TH_ACK) == TH_SYN then
        if IOS_MODE ~= "normal" and is_ios_syn(tcp) then
            if IOS_MODE == "exclude" then
                state.ios_exclude = true
                instance_cutoff(ctx, nil)
                return VERDICT_PASS
            end
            state.ios = (IOS_MSS > 0)
        end
        return VERDICT_PASS
    end

    if desync.outgoing then
        if bitand(flags, TH_SYN + TH_ACK) == TH_SYN + TH_ACK then
            state.ack0 = tcp.th_ack
            state.broken_upto = 0
            if state.ios then
                state.ios_server_seq = (tcp.th_seq + 1) % SEQ_SPACE
                return VERDICT_PASS
            end
            state.win_ack = ack_window(get_wscale(tcp.options))
            wsize_rewrite(dis, {wsize = math.min(WIN, tcp.th_win)})
            return VERDICT_MODIFY
        end
        if not state.ack0 or bitand(flags, TH_ACK) == 0 then return VERDICT_PASS end
        if state.ios then return ios_server_data(ctx, desync, state, tcp, payload) end
        if #payload > 0 or seq_delta(tcp.th_ack, state.ack0) >= RELEASE_AT then
            instance_cutoff(ctx, nil)
            return VERDICT_PASS
        end
        wsize_rewrite(dis, {wsize = math.min(state.win_ack or WIN, tcp.th_win)})
        return VERDICT_MODIFY
    end

    if not state.ack0 or #payload == 0 then return VERDICT_PASS end
    if state.ios then return ios_client_data(ctx, state, tcp, payload) end
    local offset = seq_delta(tcp.th_seq, state.ack0)
    if offset >= RELEASE_AT or offset < (state.broken_upto or 0) then return VERDICT_PASS end
    if #payload <= LEN then return VERDICT_PASS end

    local first  = payload:sub(1, LEN)
    local middle = payload:sub(LEN + 1, 2 * LEN)
    local tail   = payload:sub(2 * LEN + 1)
    if not rawsend_payload_segmented(desync, first) then return VERDICT_PASS end
    if #tail > 0 and not rawsend_payload_segmented(desync, tail, 2 * LEN) then return VERDICT_PASS end
    local saved_badsum = desync.arg["badsum"]
    desync.arg["badsum"] = true
    local sent = rawsend_payload_segmented(desync, middle, LEN)
    desync.arg["badsum"] = saved_badsum
    if not sent then return VERDICT_PASS end

    state.broken_upto = offset + #payload
    return VERDICT_DROP
end
LUAEOF
}

_v4_write_v1_lua() {
    local dst="$1"
    local ios_mss=0
    local ios_mode; ios_mode=$(_v4_norm_ios "${V4_IOS:-split}" 2>/dev/null || echo "split")
    [ "$ios_mode" = "split" ] && ios_mss="${V4_IOS_MSS:-92}"
    cat > "$dst" <<LUAEOF
-- goTelegram Pro — MEKO fix V4 (zapret2, профиль v1: классический) [ЭКСПЕРИМЕНТАЛЬНО]
-- Параметры: split_len=${V4_SPLIT_LEN}, win SYN+ACK=${V4_WIN_SYNACK}, win ACK=${V4_WIN_ACK}, iOS=${ios_mode}

local SPLIT_LEN    = ${V4_SPLIT_LEN}
local WIN_SYNACK   = ${V4_WIN_SYNACK}
local WIN_ACK      = ${V4_WIN_ACK}
local IOS_FWMARK   = ${V4_IOS_FWMARK}
local CUTOFF_BYTES = ${V4_WIN_SYNACK}
local IOS_MODE     = "${ios_mode}"
$(_v4_lua_ios_helper "$ios_mss")

function lets_resend(ctx, desync)
    local tcp = desync.dis.tcp
    if not tcp then return VERDICT_PASS end
    if bitand(tcp.th_flags, TH_FIN + TH_RST) ~= 0 then return VERDICT_PASS end
    local flags = bitand(tcp.th_flags, TH_SYN + TH_ACK)
    local state = desync.track and desync.track.lua_state
    if state and state.ios_exclude then return VERDICT_PASS end

    -- 1) Чистый SYN клиента: определяем iOS (7 или 8 опций) и НЕ трогаем входящий пакет rawsend'ом.
    if flags == TH_SYN and not desync.outgoing then
        if state and IOS_MODE ~= "normal" and is_ios_syn(tcp) then
            if IOS_MODE == "exclude" then
                state.ios_exclude = true
                instance_cutoff(ctx, nil)
                return VERDICT_PASS
            end
            state.ios = (IOS_MSS > 0)
        end
        return VERDICT_PASS
    end

    -- 2) SYN+ACK сервера: запоминаем ack0 и зажимаем окно (кроме iOS в режиме split).
    if desync.outgoing and flags == (TH_SYN + TH_ACK) then
        if state then
            state["ack0"] = tcp.th_ack
            if state.ios then
                state.ios_server_seq = (tcp.th_seq + 1) % SEQ_SPACE
                return VERDICT_PASS
            end
        end
        tcp.th_win = WIN_SYNACK
        return VERDICT_MODIFY
    end

    if state and state.ios then
        local payload = desync.dis.payload or ""
        if desync.outgoing then
            return ios_server_data(ctx, desync, state, tcp, payload)
        elseif #payload > 0 then
            return ios_client_data(ctx, state, tcp, payload)
        end
        return VERDICT_PASS
    end

    -- 3) Исходящий ACK сервера (без SYN): держим окно маленьким до CUTOFF_BYTES.
    if direction_check(desync) and flags == TH_ACK then
        local ack0 = state and state["ack0"]
        if ack0 ~= nil and seq_delta(tcp.th_ack, ack0) >= CUTOFF_BYTES then
            local saved_fwmark = desync.arg.fwmark
            desync.arg.fwmark = IOS_FWMARK
            local sent = rawsend_dissect_segmented(desync)
            desync.arg.fwmark = saved_fwmark
            if sent then
                instance_cutoff(ctx, true)
                return VERDICT_DROP
            end
            return VERDICT_PASS
        end
        tcp.th_win = WIN_ACK
        return VERDICT_MODIFY
    end

    -- 4) Первый data-пакет клиента (relative seq == 1).
    if desync.track == nil then return VERDICT_PASS end
    if desync.track.pos == nil or desync.track.pos.client == nil then return VERDICT_PASS end
    if desync.track.pos.client.tcp.rseq ~= 1 then return VERDICT_PASS end

    local payload = desync.dis.payload or ""
    if #payload <= SPLIT_LEN then return VERDICT_PASS end

    local first  = string.sub(payload, 1, SPLIT_LEN)
    local second = string.sub(payload, SPLIT_LEN + 1, 2 * SPLIT_LEN)
    local third  = string.sub(payload, 2 * SPLIT_LEN + 1)

    if not rawsend_payload_segmented(desync, first) then
        return VERDICT_PASS
    end
    if #third > 0 then
        rawsend_payload_segmented(desync, third, 2 * SPLIT_LEN)
    end
    local saved_badsum = desync.arg["badsum"]
    desync.arg["badsum"] = true
    rawsend_payload_segmented(desync, second, SPLIT_LEN)
    desync.arg["badsum"] = saved_badsum

    instance_cutoff(ctx, false)
    return VERDICT_DROP
end
LUAEOF
}

_v4_write_lua() {
    _v4_paths
    local dst="${1:-$V4_LUA}"
    mkdir -p "$(dirname "$dst")" || return 1
    _v4_ensure_dir_perms
    case "${V4_PROFILE:-v3}" in
        v3) _v4_write_paws_lua "$dst" ;;
        v2) _v4_write_v2_lua "$dst" ;;
        *)  _v4_write_v1_lua "$dst" ;;
    esac || return 1
    chmod 644 "$dst" 2>/dev/null || true
    return 0
}

# ── Генерация скрипта правил (единый источник правды: up/down/check/show) ────
_v4_write_rules_script() {
    _v4_paths
    local port="${1:-${V4_PORT:-443}}"
    mkdir -p "$V4_BIN_DIR" || return 1
    _v4_ensure_dir_perms
    local nft_port; nft_port=$(_v4_nft_port_spec "$port" "${V4_EXTRA_PORTS:-}")
    local filter_ports; filter_ports=$(_v4_filter_ports "$port" "${V4_EXTRA_PORTS:-}")
    local ios_mode; ios_mode=$(_v4_norm_ios "${V4_IOS:-split}" 2>/dev/null || echo "split")
    local prof="${V4_PROFILE:-v3}"
    local exclude_ifaces="${V4_EXCLUDE_IFACES:-$V4_EXCLUDE_IFACES_DEFAULT}"
    _v4_validate_ifaces "$exclude_ifaces" || exclude_ifaces="$V4_EXCLUDE_IFACES_DEFAULT"

    cat > "$V4_RULES" <<EOF
#!/usr/bin/env bash
# goTelegram Pro — MEKO fix V4: правила перехвата для nfqws2.
# Сгенерировано lib/mekofix_v4.sh. Использование: v4-rules.sh up|down|check|show
#
# ВСЕ правила матчатся только по TCP-портам прокси (${filter_ports}).
# Loopback (lo) и туннели (${exclude_ifaces:-нет}) исключены полностью.
# NFQUEUE всегда с bypass (fail-open). FIN/RST не пропускаются мимо очереди.
PORT='${port}'
NFT_PORT='${nft_port}'
FILTER_PORTS='${filter_ports}'
PROFILE='${prof}'
IOS_MODE='${ios_mode}'
PKT_LIMIT='${V4_V3_PKT_LIMIT:-40}'
EXCLUDE_IFACES='${exclude_ifaces}'
QNUM='${V4_QNUM:-${V4_QNUM_PREF:-201}}'
QNUM_MIN='${V4_QNUM_MIN:-201}'
QNUM_MAX='${V4_QNUM_MAX:-299}'
CONF_FILE='${V4_CONF}'
STATE_FILE='${V4_STATE}'
V4_BIN_PATH='${V4_BIN}'
NFQ_PROC_FILE="\${NFQ_PROC_FILE:-\${V4_NFQ_PROC_FILE:-${V4_NFQ_PROC_FILE:-/proc/net/netfilter/nfnetlink_queue}}}"
BACKEND='${V4_BACKEND:-nft}'
NFT_TABLE='${V4_NFT_TABLE}'
FWMARK='${V4_FWMARK}'
CTMARK='${V4_CTMARK}'
IOS_CTMARK='${V4_IOS_CTMARK}'
COMBINED='${V4_MARK_COMBINED}'
IPT_PRE='${V4_IPT_PRE}'
IPT_POST='${V4_IPT_POST}'
IPT_OUT='${V4_IPT_OUT}'
IPT_RAW='${V4_IPT_RAW}'
WSCALE_CAPPED='${V4_WSCALE_CAPPED:-0}'
WSCALE_MAX_BUF='${V4_WSCALE_MAX_BUF:-16777216}'
WSCALE_OPT_MEM='${V4_WSCALE_OPT_MEM:-4096 131072 16777216}'
EOF

    cat >> "$V4_RULES" <<'RULESEOF'

set -u
ACTION="${1:-up}"
say() { echo "[gotelegram-mekofix-v4] $*"; }

# Отпечаток SYN iOS/macOS (окно 65535 + MSS,NOP,WS,NOP,NOP,TS,SACK)
IOS_FP="@th,108,20 0x2ffff @th,160,16 0x204 @th,192,16 0x103 @th,224,24 0x10108 @th,320,32 0x4020000"
IPT_IOS_U32="32&0x000FFFFF=0x0002FFFF&&40&0xFFFF0000=0x02040000&&44&0xFFFF0000=0x01030000&&48&0xFFFFFF00=0x01010800&&60&0xFFFFFFFF=0x04020000"
SYN_ONLY="tcp flags & (fin | syn | rst | ack) == syn"
PURE_ACK="tcp flags & (fin | syn | rst | ack) == ack"
NO_CTRL="tcp flags & (fin | syn | rst) == 0"

_nft_iface_returns() {
    local dir="$1" iface was_ng=0
    case $- in *f*) was_ng=1 ;; esac
    set -f
    for iface in $EXCLUDE_IFACES; do
        [ -n "$iface" ] || continue
        printf '\t\t%s "%s" return\n' "$dir" "$iface"
    done
    [ "$was_ng" = "0" ] && set +f
    return 0
}

# ── nftables ─────────────────────────────────────────────────────────────────
nft_ruleset() {
    local use_acct="${1:-1}"
    local pre_ios="" post_ios="" pre_limit="" post_limit=""
    if [ "$IOS_MODE" = "exclude" ]; then
        pre_ios=$(printf '\t\ttcp dport %s %s %s counter ct mark set ct mark or %s\n\t\tct mark and %s == %s tcp dport %s counter accept' \
            "$NFT_PORT" "$SYN_ONLY" "$IOS_FP" "$IOS_CTMARK" "$IOS_CTMARK" "$IOS_CTMARK" "$NFT_PORT")
        post_ios=$(printf '\t\tct mark and %s == %s tcp sport %s counter accept' "$IOS_CTMARK" "$IOS_CTMARK" "$NFT_PORT")
    fi
    if [ "$PROFILE" = "v3" ] && [ "$use_acct" = "1" ] && [ "${PKT_LIMIT:-0}" -gt 0 ] 2>/dev/null; then
        # Пропускаем мимо очереди только пакеты данных > PKT_LIMIT; FIN/RST/SYN идут в nfqws2.
        pre_limit=$(printf '\t\t%s tcp dport %s ct direction original ct original packets > %s counter accept' \
            "$NO_CTRL" "$NFT_PORT" "$PKT_LIMIT")
        post_limit=$(printf '\t\t%s tcp sport %s ct direction reply ct reply packets > %s counter accept' \
            "$NO_CTRL" "$NFT_PORT" "$PKT_LIMIT")
    fi

cat <<NFTEOF
table ip ${NFT_TABLE} {
	chain predefrag {
		type filter hook output priority -401; policy accept;
$(_nft_iface_returns oifname)
		meta mark and ${COMBINED} == ${COMBINED} tcp sport ${NFT_PORT} counter accept
		meta mark and ${COMBINED} == ${COMBINED} tcp dport ${NFT_PORT} counter accept
		meta mark and ${FWMARK} != 0x00000000 tcp sport ${NFT_PORT} counter notrack
		meta mark and ${FWMARK} != 0x00000000 tcp dport ${NFT_PORT} counter notrack
		oifname "lo" return
	}
	chain output {
		type route hook output priority mangle; policy accept;
		oifname "lo" return
$(_nft_iface_returns oifname)
		meta mark and ${COMBINED} == ${COMBINED} tcp sport ${NFT_PORT} ct mark set ct mark or ${CTMARK} counter accept
		meta mark and ${COMBINED} == ${COMBINED} tcp dport ${NFT_PORT} ct mark set ct mark or ${CTMARK} counter accept
	}
	chain postrouting {
		type filter hook postrouting priority srcnat + 1; policy accept;
		oifname "lo" return
$(_nft_iface_returns oifname)
		fib saddr type != local return
${post_ios:+${post_ios}
}		${PURE_ACK} ct mark and ${CTMARK} == ${CTMARK} tcp sport ${NFT_PORT} counter accept
${post_limit:+${post_limit}
}		meta mark and ${FWMARK} == 0x00000000 tcp sport ${NFT_PORT} counter queue num ${QNUM} bypass
	}
	chain prerouting {
		type filter hook prerouting priority mangle; policy accept;
		iifname "lo" return
$(_nft_iface_returns iifname)
		fib daddr type != local return
		tcp dport ${NFT_PORT} ct state invalid counter drop
${pre_ios:+${pre_ios}
}		${PURE_ACK} ct mark and ${CTMARK} == ${CTMARK} tcp dport ${NFT_PORT} counter accept
${pre_limit:+${pre_limit}
}		meta mark and ${FWMARK} == 0x00000000 tcp dport ${NFT_PORT} counter queue num ${QNUM} bypass
	}
}
NFTEOF
}

nft_up() {
    local acct="1"
    if [ "$PROFILE" = "v3" ]; then
        sysctl -w net.netfilter.nf_conntrack_acct=1 >/dev/null 2>&1 || true
        [ "$(sysctl -n net.netfilter.nf_conntrack_acct 2>/dev/null || echo 0)" = "1" ] || acct="0"
    fi
    { printf 'table ip %s { }\ndelete table ip %s\n' "$NFT_TABLE" "$NFT_TABLE"; nft_ruleset "$acct"; } | nft -f - || return 1
    say "nft-таблица ${NFT_TABLE} применена (порты=${FILTER_PORTS} qnum=${QNUM} профиль=${PROFILE} ios=${IOS_MODE})"
}
nft_down() {
    nft delete table ip "${NFT_TABLE}" >/dev/null 2>&1 || true
    say "nft-таблица ${NFT_TABLE} удалена"
}
nft_check() {
    local acct="1"
    if [ "$PROFILE" = "v3" ]; then
        [ "$(sysctl -n net.netfilter.nf_conntrack_acct 2>/dev/null || echo 0)" = "1" ] || acct="0"
    fi
    nft_ruleset "$acct" | nft -c -f -
}

# ── iptables (запасной вариант) ──────────────────────────────────────────────
_ipt_iface_pat() {
    local p="$1"
    case "$p" in
        *\*) printf '%s+\n' "${p%\*}" ;;
        *)   printf '%s\n' "$p" ;;
    esac
}

_ipt_port_match() {
    local dir="$1" # sport | dport
    case "$FILTER_PORTS" in
        *,*) printf '%s\n' "-m multiport --${dir}s ${FILTER_PORTS//-/:}" ;;
        *-*) printf '%s\n' "-m multiport --${dir}s ${FILTER_PORTS//-/:}" ;;
        *)   printf '%s\n' "--${dir} ${FILTER_PORTS}" ;;
    esac
}

ipt_cmds_up() {
    local use_acct="${1:-1}"
    local iface ipat was_ng=0
    case $- in *f*) was_ng=1 ;; esac
    set -f
    cat <<IPTEOF
iptables -t raw -N ${IPT_RAW}
iptables -t raw -F ${IPT_RAW}
IPTEOF
    for iface in $EXCLUDE_IFACES; do
        [ -n "$iface" ] || continue
        ipat=$(_ipt_iface_pat "$iface")
        echo "iptables -t raw -A ${IPT_RAW} -o ${ipat} -j RETURN"
    done
    cat <<IPTEOF
iptables -t raw -A ${IPT_RAW} -m mark --mark ${COMBINED}/${COMBINED} -j RETURN
iptables -t raw -A ${IPT_RAW} -m mark --mark ${FWMARK}/${FWMARK} -j CT --notrack
iptables -t mangle -N ${IPT_OUT}
iptables -t mangle -F ${IPT_OUT}
IPTEOF
    for iface in $EXCLUDE_IFACES; do
        [ -n "$iface" ] || continue
        ipat=$(_ipt_iface_pat "$iface")
        echo "iptables -t mangle -A ${IPT_OUT} -o ${ipat} -j RETURN"
    done
    cat <<IPTEOF
iptables -t mangle -A ${IPT_OUT} -m mark --mark ${COMBINED}/${COMBINED} -j CONNMARK --set-xmark ${CTMARK}/${CTMARK}
iptables -t mangle -N ${IPT_PRE}
iptables -t mangle -F ${IPT_PRE}
iptables -t mangle -A ${IPT_PRE} -m addrtype ! --dst-type LOCAL -j RETURN
IPTEOF
    for iface in $EXCLUDE_IFACES; do
        [ -n "$iface" ] || continue
        ipat=$(_ipt_iface_pat "$iface")
        echo "iptables -t mangle -A ${IPT_PRE} -i ${ipat} -j RETURN"
    done
    cat <<IPTEOF
iptables -t mangle -A ${IPT_PRE} -m conntrack --ctstate INVALID -j DROP
IPTEOF
    if [ "$IOS_MODE" = "exclude" ]; then
        echo "iptables -t mangle -A ${IPT_PRE} -p tcp --tcp-flags FIN,SYN,RST,ACK SYN -m u32 --u32 ${IPT_IOS_U32} -j CONNMARK --set-xmark ${IOS_CTMARK}/${IOS_CTMARK}"
        echo "iptables -t mangle -A ${IPT_PRE} -m connmark --mark ${IOS_CTMARK}/${IOS_CTMARK} -j RETURN"
    fi
    echo "iptables -t mangle -A ${IPT_PRE} -p tcp --tcp-flags FIN,SYN,RST,ACK ACK -m connmark --mark ${CTMARK}/${CTMARK} -j RETURN"
    if [ "$PROFILE" = "v3" ] && [ "$use_acct" = "1" ] && [ "${PKT_LIMIT:-0}" -gt 0 ] 2>/dev/null; then
        echo "iptables -t mangle -A ${IPT_PRE} -p tcp --tcp-flags FIN,SYN,RST NONE -m connbytes --connbytes $((PKT_LIMIT+1)): --connbytes-dir original --connbytes-mode packets -j RETURN"
    fi
    cat <<IPTEOF
iptables -t mangle -A ${IPT_PRE} -m mark ! --mark ${FWMARK}/${FWMARK} -j NFQUEUE --queue-num ${QNUM} --queue-bypass
iptables -t mangle -N ${IPT_POST}
iptables -t mangle -F ${IPT_POST}
iptables -t mangle -A ${IPT_POST} -m addrtype ! --src-type LOCAL -j RETURN
IPTEOF
    for iface in $EXCLUDE_IFACES; do
        [ -n "$iface" ] || continue
        ipat=$(_ipt_iface_pat "$iface")
        echo "iptables -t mangle -A ${IPT_POST} -o ${ipat} -j RETURN"
    done
    if [ "$IOS_MODE" = "exclude" ]; then
        echo "iptables -t mangle -A ${IPT_POST} -m connmark --mark ${IOS_CTMARK}/${IOS_CTMARK} -j RETURN"
    fi
    echo "iptables -t mangle -A ${IPT_POST} -p tcp --tcp-flags FIN,SYN,RST,ACK ACK -m connmark --mark ${CTMARK}/${CTMARK} -j RETURN"
    if [ "$PROFILE" = "v3" ] && [ "$use_acct" = "1" ] && [ "${PKT_LIMIT:-0}" -gt 0 ] 2>/dev/null; then
        echo "iptables -t mangle -A ${IPT_POST} -p tcp --tcp-flags FIN,SYN,RST NONE -m connbytes --connbytes $((PKT_LIMIT+1)): --connbytes-dir reply --connbytes-mode packets -j RETURN"
    fi
    cat <<IPTEOF
iptables -t mangle -A ${IPT_POST} -m mark ! --mark ${FWMARK}/${FWMARK} -j NFQUEUE --queue-num ${QNUM} --queue-bypass
IPTEOF
    [ "$was_ng" = "0" ] && set +f
    return 0
}

ipt_hooks() {
    local ms md
    ms=$(_ipt_port_match sport)
    md=$(_ipt_port_match dport)
    cat <<HOOKEOF
raw|OUTPUT|-p tcp ${ms} -j ${IPT_RAW}
raw|OUTPUT|-p tcp ${md} -j ${IPT_RAW}
mangle|OUTPUT|! -o lo -p tcp ${ms} -j ${IPT_OUT}
mangle|OUTPUT|! -o lo -p tcp ${md} -j ${IPT_OUT}
mangle|PREROUTING|! -i lo -p tcp ${md} -j ${IPT_PRE}
mangle|POSTROUTING|! -o lo -p tcp ${ms} -j ${IPT_POST}
HOOKEOF
}

ipt_up() {
    local line rc=0 was_ng=0 acct="1"
    local -a argv
    if [ "$PROFILE" = "v3" ]; then
        sysctl -w net.netfilter.nf_conntrack_acct=1 >/dev/null 2>&1 || true
        [ "$(sysctl -n net.netfilter.nf_conntrack_acct 2>/dev/null || echo 0)" = "1" ] || acct="0"
    fi
    ipt_down >/dev/null 2>&1 || true
    case $- in *f*) was_ng=1 ;; esac
    set -f
    while IFS= read -r line; do
        [ -n "$line" ] || continue
        # shellcheck disable=SC2206
        argv=($line)
        [ "${argv[0]:-}" = "iptables" ] || continue
        if [ "${argv[3]:-}" = "-N" ]; then
            "${argv[@]}" >/dev/null 2>&1 || true
        elif ! "${argv[@]}" >/dev/null 2>&1; then
            rc=1
            break
        fi
    done < <(ipt_cmds_up "$acct")
    [ "$was_ng" = "0" ] && set +f
    if [ "$rc" != "0" ]; then
        ipt_down >/dev/null 2>&1 || true
        return 1
    fi
    local tbl chain rule
    while IFS='|' read -r tbl chain rule; do
        [ -n "$tbl" ] || continue
        # shellcheck disable=SC2086
        if ! iptables -t "$tbl" -C "$chain" $rule >/dev/null 2>&1 && ! iptables -t "$tbl" -A "$chain" $rule >/dev/null 2>&1; then
            ipt_down >/dev/null 2>&1 || true
            return 1
        fi
    done < <(ipt_hooks)
    say "iptables-правила применены (порты=${FILTER_PORTS} qnum=${QNUM} профиль=${PROFILE})"
}

ipt_down() {
    local tbl chain rule args n pair
    local mine="${IPT_RAW}|${IPT_OUT}|${IPT_PRE}|${IPT_POST}"
    while IFS='|' read -r tbl chain rule; do
        [ -n "$tbl" ] || continue
        n=0
        # shellcheck disable=SC2086
        while [ "$n" -lt 20 ] && iptables -t "$tbl" -C "$chain" $rule >/dev/null 2>&1; do
            n=$((n + 1))
            iptables -t "$tbl" -D "$chain" $rule >/dev/null 2>&1 || break
        done
    done < <(ipt_hooks)
    for pair in "raw OUTPUT" "raw PREROUTING" "mangle OUTPUT" "mangle PREROUTING" "mangle POSTROUTING"; do
        tbl="${pair%% *}"; chain="${pair##* }"
        n=0
        while [ "$n" -lt 100 ]; do
            n=$((n + 1))
            rule=$(iptables -t "$tbl" -S "$chain" 2>/dev/null | grep -E -- "-j (${mine})\$" | head -1)
            [ -n "$rule" ] || break
            args="${rule#-A }"
            # shellcheck disable=SC2086
            iptables -t "$tbl" -D $args >/dev/null 2>&1 || break
        done
    done
    iptables -t mangle -F "${IPT_PRE}"  >/dev/null 2>&1 || true
    iptables -t mangle -X "${IPT_PRE}"  >/dev/null 2>&1 || true
    iptables -t mangle -F "${IPT_POST}" >/dev/null 2>&1 || true
    iptables -t mangle -X "${IPT_POST}" >/dev/null 2>&1 || true
    iptables -t mangle -F "${IPT_OUT}"  >/dev/null 2>&1 || true
    iptables -t mangle -X "${IPT_OUT}"  >/dev/null 2>&1 || true
    iptables -t raw    -F "${IPT_RAW}"  >/dev/null 2>&1 || true
    iptables -t raw    -X "${IPT_RAW}"  >/dev/null 2>&1 || true
    say "iptables-правила удалены"
}

ipt_check() { command -v iptables >/dev/null 2>&1 && iptables -t mangle -S >/dev/null 2>&1; }

# ── Runtime/boot NFQUEUE collision detection & atomic re-allocation ──────────
_q_busy() {
    local q="$1"
    if [ -r "$NFQ_PROC_FILE" ]; then
        awk -v q="$q" '$1 ~ /^[0-9]+$/ && ($1+0)==(q+0) { f=1 } END { exit !f }' "$NFQ_PROC_FILE" 2>/dev/null && return 0
    fi
    if command -v nft >/dev/null 2>&1; then
        nft list ruleset 2>/dev/null | awk -v q="$q" -v own="$NFT_TABLE" '
            BEGIN { skip = 0; depth = 0; found = 0; qn = q + 0 }
            {
                line = $0
                sub(/#.*/, "", line)
                if (!skip && line ~ ("^[[:space:]]*table[[:space:]]+(ip|inet|ip6)[[:space:]]+" own "([[:space:]]|\\{|$)")) {
                    skip = 1
                    depth = 0
                }
                if (skip) {
                    tmp = line; n_open = gsub(/\{/, "{", tmp)
                    tmp = line; n_close = gsub(/\}/, "}", tmp)
                    depth += n_open - n_close
                    if (depth <= 0 && (n_open > 0 || n_close > 0)) skip = 0
                    next
                }
                rest = line
                while (match(rest, /(^|[[:space:];{])queue([[:space:]]|$)/)) {
                    rest = substr(rest, RSTART + RLENGTH)
                    stmt = rest
                    sub(/[;}].*/, "", stmt)
                    if (match(stmt, /(^|[[:space:]])(num|to)[[:space:]]+[0-9]+(-[0-9]+)?([^0-9]|$)/)) {
                        tok = substr(stmt, RSTART, RLENGTH)
                        sub(/^.*(num|to)[[:space:]]+/, "", tok)
                        sub(/[^0-9-].*$/, "", tok)
                        if (index(tok, "-") > 0) {
                            split(tok, ab, "-")
                            if (qn >= (ab[1] + 0) && qn <= (ab[2] + 0)) found = 1
                        } else if (qn == (tok + 0)) {
                            found = 1
                        }
                    }
                }
            }
            END { exit !found }
        ' && return 0
    fi
    local ipt_cmd
    for ipt_cmd in iptables-save ip6tables-save; do
        if command -v "$ipt_cmd" >/dev/null 2>&1; then
            "$ipt_cmd" 2>/dev/null | awk -v q="$q" \
                -v c1="$IPT_PRE" -v c2="$IPT_POST" -v c3="$IPT_OUT" -v c4="$IPT_RAW" '
                BEGIN { found = 0; qn = q + 0 }
                {
                    if ($0 ~ ("^-A (" c1 "|" c2 "|" c3 "|" c4 ")[[:space:]]")) next
                    rest = $0
                    while (match(rest, /--queue-num[[:space:]]+[0-9]+([^0-9]|$)/)) {
                        tok = substr(rest, RSTART, RLENGTH)
                        rest = substr(rest, RSTART + RLENGTH)
                        sub(/^--queue-num[[:space:]]+/, "", tok)
                        sub(/[^0-9].*$/, "", tok)
                        if (qn == (tok + 0)) found = 1
                    }
                    rest = $0
                    while (match(rest, /--queue-balance[[:space:]]+[0-9]+:[0-9]+([^0-9]|$)/)) {
                        tok = substr(rest, RSTART, RLENGTH)
                        rest = substr(rest, RSTART + RLENGTH)
                        sub(/^--queue-balance[[:space:]]+/, "", tok)
                        sub(/[^0-9:].*$/, "", tok)
                        split(tok, ab, ":")
                        if (qn >= (ab[1] + 0) && qn <= (ab[2] + 0)) found = 1
                    }
                }
                END { exit !found }
            ' && return 0
        fi
    done
    return 1
}

_own_nfqws_running() {
    local p cmd proc_dir="${V4_PROC_DIR:-/proc}"
    command -v pgrep >/dev/null 2>&1 || return 1
    for p in $(pgrep -x nfqws2 2>/dev/null || true); do
        [ -r "${proc_dir}/${p}/cmdline" ] || continue
        cmd=$(tr '\0' ' ' < "${proc_dir}/${p}/cmdline" 2>/dev/null || true)
        case "$cmd" in
            *"${V4_BIN_PATH}"*"@${CONF_FILE}"*) return 0 ;;
        esac
    done
    return 1
}

_atomic_write_qnum_file() {
    local target="$1" mode="$2" kind="$3" nq="$4" tmp=""
    [ -f "$target" ] && [ ! -L "$target" ] || return 1
    tmp=$(mktemp "$(dirname "$target")/.v4q.XXXXXX" 2>/dev/null) || return 1
    if [ "$kind" = "self" ]; then
        chmod 700 "$tmp" 2>/dev/null || true
    else
        chmod "$mode" "$tmp" 2>/dev/null || true
    fi
    case "$kind" in
        conf)
            awk -v nq="$nq" '
                /^--qnum=[0-9]+$/ { print "--qnum=" nq; done=1; next }
                { print }
                END { if (!done) print "--qnum=" nq }
            ' "$target" > "$tmp" || { rm -f "$tmp" 2>/dev/null; return 1; }
            ;;
        state)
            awk -v nq="$nq" -v sq="'" '
                /^V4_QNUM=/ { print "V4_QNUM=" sq nq sq; done=1; next }
                { print }
                END { if (!done) print "V4_QNUM=" sq nq sq }
            ' "$target" > "$tmp" || { rm -f "$tmp" 2>/dev/null; return 1; }
            ;;
        self)
            awk -v nq="$nq" -v sq="'" '
                !done && /^QNUM=/ { print "QNUM=" sq nq sq; done=1; next }
                { print }
            ' "$target" > "$tmp" || { rm -f "$tmp" 2>/dev/null; return 1; }
            ;;
    esac
    chmod "$mode" "$tmp" 2>/dev/null || { rm -f "$tmp" 2>/dev/null; return 1; }
    mv -f "$tmp" "$target" || { rm -f "$tmp" 2>/dev/null; return 1; }
    chmod "$mode" "$target" 2>/dev/null || true
    return 0
}

_restore_qnum_backup() {
    local bak="$1" target="$2" mode="$3" tmp=""
    [ -f "$bak" ] && [ -f "$target" ] && [ ! -L "$target" ] || return 0
    tmp=$(mktemp "$(dirname "$target")/.v4qr.XXXXXX" 2>/dev/null) || return 1
    chmod 600 "$tmp" 2>/dev/null || true
    cp -f "$bak" "$tmp" 2>/dev/null || { rm -f "$tmp" 2>/dev/null; return 1; }
    chmod "$mode" "$tmp" 2>/dev/null || { rm -f "$tmp" 2>/dev/null; return 1; }
    mv -f "$tmp" "$target" || { rm -f "$tmp" 2>/dev/null; return 1; }
    return 0
}

_ensure_free_qnum_locked() {
    local qmin="${QNUM_MIN:-201}" qmax="${QNUM_MAX:-299}"
    [[ "$qmin" =~ ^[0-9]+$ ]] || qmin=201
    [[ "$qmax" =~ ^[0-9]+$ ]] || qmax=299
    [[ "${QNUM:-}" =~ ^[0-9]+$ ]] || QNUM="$qmin"
    # Skip reallocation if our own nfqws2 instance is already running with this config (e.g., manual v4-rules.sh up).
    if _own_nfqws_running; then
        return 0
    fi
    _q_busy "$QNUM" || return 0
    local cand new_q="" old_q="$QNUM"
    for ((cand=qmin; cand<=qmax; cand++)); do
        if ! _q_busy "$cand"; then
            new_q="$cand"
            break
        fi
    done
    if [ -z "$new_q" ]; then
        say "ОШИБКА: все очереди NFQUEUE ${qmin}..${qmax} заняты"
        return 1
    fi
    local bak_dir="" wrote_conf=0 wrote_state=0 fail_what=""
    bak_dir=$(mktemp -d "${TMPDIR:-/tmp}/gt-v4q-bak.XXXXXX" 2>/dev/null) || {
        say "ОШИБКА: не удалось создать резервную копию перед сменой NFQUEUE ${new_q}"
        return 1
    }
    chmod 700 "$bak_dir" 2>/dev/null || true
    [ -f "$CONF_FILE" ]  && [ ! -L "$CONF_FILE" ]  && cp -f "$CONF_FILE" "$bak_dir/conf" 2>/dev/null || true
    [ -f "$STATE_FILE" ] && [ ! -L "$STATE_FILE" ] && cp -f "$STATE_FILE" "$bak_dir/state" 2>/dev/null || true

    if ! _atomic_write_qnum_file "$CONF_FILE" 600 conf "$new_q"; then
        fail_what="$CONF_FILE"
    else
        wrote_conf=1
        if ! _atomic_write_qnum_file "$STATE_FILE" 600 state "$new_q"; then
            fail_what="$STATE_FILE"
        else
            wrote_state=1
            if ! _atomic_write_qnum_file "$0" 755 self "$new_q"; then
                fail_what="$0"
            fi
        fi
    fi

    if [ -n "$fail_what" ]; then
        [ "$wrote_state" = "1" ] && { _restore_qnum_backup "$bak_dir/state" "$STATE_FILE" 600 || true; }
        [ "$wrote_conf" = "1" ]  && { _restore_qnum_backup "$bak_dir/conf" "$CONF_FILE" 600 || true; }
        rm -rf "$bak_dir" 2>/dev/null || true
        say "ОШИБКА: не удалось согласованно обновить --qnum=${new_q} (${fail_what}) — выполнен откат"
        return 1
    fi
    rm -rf "$bak_dir" 2>/dev/null || true
    QNUM="$new_q"
    say "очередь ${old_q} занята другим процессом — переключено на свободную NFQUEUE ${new_q}"
    return 0
}

_ensure_free_qnum() {
    if ! command -v flock >/dev/null 2>&1; then
        _ensure_free_qnum_locked
        return $?
    fi
    local lock_file="${V4_QNUM_LOCK_FILE:-/run/gotelegram/mekofix-v4-qnum.lock}"
    local lock_dir; lock_dir=$(dirname "$lock_file")
    if ! mkdir -p "$lock_dir" 2>/dev/null || [ ! -w "$lock_dir" ]; then
        lock_file="$(dirname "$CONF_FILE")/.mekofix-v4-qnum.lock"
        mkdir -p "$(dirname "$lock_file")" 2>/dev/null || true
    fi
    local _qfd="" _rc=0
    if [ "${BASH_VERSINFO[0]:-4}" -gt 4 ] || { [ "${BASH_VERSINFO[0]:-4}" -eq 4 ] && [ "${BASH_VERSINFO[1]:-0}" -ge 1 ]; }; then
        if ! { exec {_qfd}>"$lock_file"; } 2>/dev/null; then
            say "ОШИБКА: не удалось открыть замок очереди ${lock_file}"
            return 1
        fi
        if ! flock -w 15 "$_qfd"; then
            { exec {_qfd}>&-; } 2>/dev/null
            say "ОШИБКА: таймаут замка очереди NFQUEUE"
            return 1
        fi
        _ensure_free_qnum_locked || _rc=$?
        { exec {_qfd}>&-; } 2>/dev/null
        return $_rc
    fi
    if ! { exec 7>"$lock_file"; } 2>/dev/null; then
        say "ОШИБКА: не удалось открыть замок очереди ${lock_file}"
        return 1
    fi
    if ! flock -w 15 7; then
        { exec 7>&-; } 2>/dev/null
        say "ОШИБКА: таймаут замка очереди NFQUEUE"
        return 1
    fi
    _ensure_free_qnum_locked || _rc=$?
    { exec 7>&-; } 2>/dev/null
    return $_rc
}

case "$ACTION" in
    up)
        modprobe nf_conntrack 2>/dev/null || true
        modprobe nfnetlink_queue 2>/dev/null || true
        sysctl -w net.ipv4.tcp_tw_reuse=1 >/dev/null 2>&1 || true
        if [ "${WSCALE_CAPPED:-0}" = "1" ]; then
            [ "$(sysctl -n net.core.rmem_max 2>/dev/null || echo 0)" -gt "$WSCALE_MAX_BUF" ] 2>/dev/null && sysctl -w "net.core.rmem_max=${WSCALE_MAX_BUF}" >/dev/null 2>&1 || true
            [ "$(sysctl -n net.core.wmem_max 2>/dev/null || echo 0)" -gt "$WSCALE_MAX_BUF" ] 2>/dev/null && sysctl -w "net.core.wmem_max=${WSCALE_MAX_BUF}" >/dev/null 2>&1 || true
            _tr=$(sysctl -n net.ipv4.tcp_rmem 2>/dev/null | awk '{print $3}' || echo 0)
            [ "${_tr:-0}" -gt "$WSCALE_MAX_BUF" ] 2>/dev/null && sysctl -w "net.ipv4.tcp_rmem=${WSCALE_OPT_MEM}" >/dev/null 2>&1 || true
            _tw=$(sysctl -n net.ipv4.tcp_wmem 2>/dev/null | awk '{print $3}' || echo 0)
            [ "${_tw:-0}" -gt "$WSCALE_MAX_BUF" ] 2>/dev/null && sysctl -w "net.ipv4.tcp_wmem=${WSCALE_OPT_MEM}" >/dev/null 2>&1 || true
        fi
        _ensure_free_qnum || exit 1
        if [ "$BACKEND" = "nft" ]; then nft_up; else ipt_up; fi
        ;;
    down)
        command -v nft >/dev/null 2>&1 && nft_down
        command -v iptables >/dev/null 2>&1 && ipt_down
        true
        ;;
    check)
        if [ "$BACKEND" = "nft" ]; then nft_check; else ipt_check; fi
        ;;
    show)
        if [ "$BACKEND" = "nft" ]; then
            nft_ruleset 1
        else
            ipt_cmds_up
            ipt_hooks | while IFS='|' read -r t c r; do echo "iptables -t $t -A $c $r"; done
        fi
        ;;
    *)
        echo "использование: $0 up|down|check|show" >&2
        exit 2
        ;;
esac
RULESEOF
    chmod 755 "$V4_RULES" 2>/dev/null || true
    return 0
}

# ── Генерация systemd-юнита ──────────────────────────────────────────────────
_v4_write_unit() {
    _v4_paths
    mkdir -p "$V4_UNIT_DIR" || return 1
    cat > "$V4_UNIT" <<EOF
[Unit]
Description=goTelegram Pro — MEKO fix V4 (zapret2/nfqws2) [ЭКСПЕРИМЕНТАЛЬНО]
Documentation=https://github.com/Mekotofeuka/MTPROTO_FIX_By_MEKO
After=network-online.target nftables.service systemd-modules-load.service
Wants=network-online.target

[Service]
Type=simple
ExecStartPre=${V4_RULES} up
ExecStart=${V4_BIN} @${V4_CONF}
ExecStopPost=${V4_RULES} down
Restart=on-failure
RestartSec=3
TimeoutStopSec=15
StandardOutput=journal
StandardError=journal

[Install]
WantedBy=multi-user.target
EOF
    chmod 644 "$V4_UNIT" 2>/dev/null || true
    return 0
}

# ── Скачивание и проверка бинаря nfqws2 + Lua-библиотек zapret2 ─────────────
_v4_sha256() {
    if _v4_have sha256sum; then sha256sum "${1:-}" 2>/dev/null | awk '{print $1}'
    elif _v4_have shasum; then shasum -a 256 "${1:-}" 2>/dev/null | awk '{print $1}'
    else echo ""; fi
}

_v4_download_bundle() {
    _v4_paths
    local arch tmp tmpd root bindir luadir want got url sz
    arch=$(_v4_arch_tag)
    [ -n "$arch" ] || { _v4_set_err "неподдерживаемая архитектура"; log_error "Неподдерживаемая архитектура"; return 1; }

    url="https://github.com/${V4_ZAPRET_REPO}/releases/download/${V4_ZAPRET_VER}/zapret2-${V4_ZAPRET_VER}.tar.gz"
    tmp=$(mktemp "${TMPDIR:-/tmp}/gt-v4-zapret2.XXXXXXXX.tar.gz") || { _v4_set_err "не удалось создать временный файл для загрузки zapret2"; return 1; }
    tmpd=$(mktemp -d "${TMPDIR:-/tmp}/gt-v4-unpack.XXXXXXXX") || { rm -f "$tmp"; _v4_set_err "не удалось создать временный каталог для распаковки zapret2"; return 1; }
    chmod 700 "$tmpd" 2>/dev/null || true

    log_info "Загрузка zapret2 ${V4_ZAPRET_VER} (${arch})"
    log_dim "$url"
    if ! curl -fsSL --max-time 180 -o "$tmp" "$url"; then
        _v4_set_err "не удалось скачать релиз zapret2 ${V4_ZAPRET_VER}"
        log_error "Не удалось скачать релиз zapret2"
        rm -f "$tmp"; rm -rf "$tmpd"; return 1
    fi

    if ! tar xzf "$tmp" -C "$tmpd" --no-same-owner --no-same-permissions 2>/dev/null; then
        _v4_set_err "архив zapret2 повреждён"
        log_error "Архив zapret2 повреждён (не распаковался)"
        rm -f "$tmp"; rm -rf "$tmpd"; return 1
    fi
    rm -f "$tmp"

    root=$(find "$tmpd" -mindepth 1 -maxdepth 1 -type d 2>/dev/null | head -1)
    [ -n "$root" ] || { _v4_set_err "не найден корень архива zapret2"; log_error "Не найден корень архива"; rm -rf "$tmpd"; return 1; }

    bindir="${root}/binaries/${arch}"
    if [ ! -f "${bindir}/nfqws2" ]; then
        _v4_set_err "в архиве zapret2 нет бинаря для ${arch}"
        log_error "В архиве нет бинаря для ${arch}"
        rm -rf "$tmpd"; return 1
    fi

    want=$(_v4_pinned_sha "$V4_ZAPRET_VER" "$arch")
    if [ -z "$want" ]; then
        want=$(curl -fsSL --max-time 60 \
            "https://github.com/${V4_ZAPRET_REPO}/releases/download/${V4_ZAPRET_VER}/sha256sum.txt" 2>/dev/null \
            | awk -v p="zapret2-${V4_ZAPRET_VER}/binaries/${arch}/nfqws2" '$2==p{print $1; exit}')
        [ -n "$want" ] && log_dim "Контрольная сумма взята из sha256sum.txt релиза"
    else
        log_dim "Контрольная сумма зафиксирована в модуле (пин версии ${V4_ZAPRET_VER})"
    fi
    got=$(_v4_sha256 "${bindir}/nfqws2")

    if [ -n "$want" ] && [ -n "$got" ]; then
        if [ "${want,,}" != "${got,,}" ]; then
            _v4_set_err "sha256 бинаря nfqws2 не совпал"
            log_error "sha256 бинаря не совпал: ожидалось ${want}, получено ${got}"
            log_dim "Установка прервана — возможна подмена релиза."
            rm -rf "$tmpd"; return 1
        fi
        log_success "sha256 бинаря nfqws2 совпал"
    else
        if [ "${V4_ALLOW_UNVERIFIED:-0}" != "1" ]; then
            _v4_set_err "не удалось получить эталонную sha256 для ${V4_ZAPRET_VER}/${arch}"
            log_error "Не удалось получить эталонную sha256 для ${V4_ZAPRET_VER}/${arch}"
            log_dim "Укажите проверенную V4_ZAPRET_VER или V4_ALLOW_UNVERIFIED=1 (на свой риск)."
            rm -rf "$tmpd"; return 1
        fi
        log_warning "Сумма не проверена (V4_ALLOW_UNVERIFIED=1) — проверяю только размер и формат"
    fi
    V4_BIN_SHA="$got"

    sz=$(_v4_num "$(stat -c %s "${bindir}/nfqws2" 2>/dev/null || echo 0)" 0)
    if [ "$sz" -lt 100000 ]; then
        _v4_set_err "бинарь nfqws2 подозрительно мал (${sz} байт)"
        log_error "Бинарь подозрительно мал (${sz} байт)"; rm -rf "$tmpd"; return 1
    fi
    if [ "$(head -c 4 "${bindir}/nfqws2" 2>/dev/null | od -An -tx1 | tr -d ' \n')" != "7f454c46" ]; then
        _v4_set_err "файл nfqws2 не является ELF-исполняемым"
        log_error "Файл nfqws2 не является ELF-исполняемым"; rm -rf "$tmpd"; return 1
    fi

    luadir=""
    local c
    for c in "${root}/lua" "${root}/nfq2/lua" "${root}/nfq/lua"; do
        if [ -d "$c" ] && ls "$c"/zapret-lib.lua* >/dev/null 2>&1; then luadir="$c"; break; fi
    done
    [ -n "$luadir" ] || { _v4_set_err "в архиве не найдены Lua-библиотеки zapret2"; log_error "В архиве не найдены Lua-библиотеки zapret2"; rm -rf "$tmpd"; return 1; }

    mkdir -p "$V4_BIN_DIR" "$V4_LUA_DIR" "$V4_ETC_DIR" || { _v4_set_err "не удалось создать каталоги V4"; rm -rf "$tmpd"; return 1; }
    _v4_ensure_dir_perms
    cp -f "${bindir}/nfqws2" "$V4_BIN" || { _v4_set_err "не удалось скопировать бинарь nfqws2"; rm -rf "$tmpd"; return 1; }
    chmod 755 "$V4_BIN"

    local name f bn ok=1
    for name in zapret-lib zapret-antidpi zapret-auto; do
        f=""
        [ -f "${luadir}/${name}.lua" ]    && f="${luadir}/${name}.lua"
        [ -f "${luadir}/${name}.lua.gz" ] && f="${luadir}/${name}.lua.gz"
        if [ -z "$f" ]; then
            [ "$name" = "zapret-auto" ] || { _v4_set_err "нет Lua-библиотеки ${name}.lua"; log_error "Нет Lua-библиотеки ${name}.lua"; ok=0; }
            continue
        fi
        # Удаляем оба возможных расширения (.lua и .lua.gz), чтобы устаревший
        # несжатый файл не затенял обновлённый .lua.gz после апгрейда zapret2.
        rm -f "${V4_LUA_DIR}/${name}.lua" "${V4_LUA_DIR}/${name}.lua.gz" 2>/dev/null || true
        bn=$(basename "$f")
        if cp -f "$f" "$V4_LUA_DIR/$bn"; then
            chmod 644 "$V4_LUA_DIR/$bn" 2>/dev/null || true
        else
            _v4_set_err "не удалось скопировать ${bn}"
            ok=0
        fi
        sz=$(_v4_num "$(stat -c %s "$f" 2>/dev/null || echo 0)" 0)
        if [ "$sz" -lt 2048 ] && [ "$name" != "zapret-auto" ]; then
            _v4_set_err "Lua-библиотека ${name} подозрительно мала (${sz} байт)"
            log_error "Lua-библиотека ${name} подозрительно мала (${sz} байт)"; ok=0
        fi
    done
    rm -rf "$tmpd"
    [ "$ok" = "1" ] || return 1

    local ver
    ver=$("$V4_BIN" --version 2>&1 | head -1)
    if [ -z "$ver" ]; then
        _v4_set_err "бинарь nfqws2 не запускается"
        log_error "Бинарь nfqws2 не запускается"; return 1
    fi
    log_success "nfqws2 установлен: ${ver}"
    printf 'zapret2 %s\nsha256 %s\narch %s\ninstalled %s\n' \
        "$V4_ZAPRET_VER" "${V4_BIN_SHA:-unknown}" "$arch" "$(date -Iseconds 2>/dev/null || date)" \
        > "${V4_ETC_DIR}/zapret2.version" 2>/dev/null || true
    chmod 644 "${V4_ETC_DIR}/zapret2.version" 2>/dev/null || true
    return 0
}

# ── Проверка конфигурации до применения ──────────────────────────────────────
_v4_verify_conf() {
    _v4_paths
    [ -x "$V4_BIN" ] || return 0
    if [ ! -r "$V4_CONF" ]; then
        _v4_set_err "конфиг nfqws2 недоступен для чтения: $V4_CONF"
        log_error "$V4_LAST_ERROR"
        return 1
    fi
    local tmp out rc err_line
    tmp=$(mktemp "${TMPDIR:-/tmp}/gt-v4-check.XXXXXXXX.conf") || {
        _v4_set_err "не удалось создать временный конфиг для проверки nfqws2"
        log_error "$V4_LAST_ERROR"
        return 1
    }
    chmod 600 "$tmp" 2>/dev/null || true
    if ! { echo "--dry-run"; grep -v '^--debug=' "$V4_CONF" || true; } > "$tmp" 2>/dev/null; then
        rm -f "$tmp"
        _v4_set_err "не удалось записать временный конфиг для проверки nfqws2"
        log_error "$V4_LAST_ERROR"
        return 1
    fi
    rc=0
    out=$("$V4_BIN" "@$tmp" 2>&1) || rc=$?
    rm -f "$tmp"
    if [ "$rc" != "0" ]; then
        err_line=$(printf '%s\n' "$out" | grep -iE 'not accessible|not permitted|permission denied|error|syntax|unknown|invalid|lua' | tail -1)
        [ -n "$err_line" ] || err_line=$(printf '%s\n' "$out" | grep -v '^[[:space:]]*$' | tail -1)
        _v4_set_err "${err_line:-nfqws2 отверг конфиг (--dry-run rc=${rc})}"
        log_error "nfqws2 отверг конфиг:"
        echo "$out" | tail -5 | sed 's/^/      /' >&2
        return 1
    fi
    log_dim "Конфиг nfqws2 проверен (--dry-run)"
    return 0
}

_v4_verify_lua() {
    _v4_paths
    [ -x "$V4_BIN" ] || return 0
    if [ ! -r "$V4_CONF" ]; then
        _v4_set_err "конфиг nfqws2 недоступен для чтения: $V4_CONF"
        log_error "$V4_LAST_ERROR"
        return 1
    fi
    local tmp out rc err_line
    tmp=$(mktemp "${TMPDIR:-/tmp}/gt-v4-lua.XXXXXXXX.conf") || {
        _v4_set_err "не удалось создать временный конфиг для проверки Lua"
        log_error "$V4_LAST_ERROR"
        return 1
    }
    chmod 600 "$tmp" 2>/dev/null || true
    if ! { echo "--intercept=0"; grep -v '^--debug=' "$V4_CONF" || true; } > "$tmp" 2>/dev/null; then
        rm -f "$tmp"
        _v4_set_err "не удалось записать временный конфиг для проверки Lua"
        log_error "$V4_LAST_ERROR"
        return 1
    fi
    rc=0
    out=$("$V4_BIN" "@$tmp" 2>&1) || rc=$?
    rm -f "$tmp"
    if [ "$rc" != "0" ] && grep -qiE 'lua|syntax|\.lua:|not accessible|permission denied' <<< "$out"; then
        err_line=$(printf '%s\n' "$out" | grep -iE 'lua|syntax|\.lua:|not accessible|permission denied' | tail -1)
        _v4_set_err "${err_line:-ошибка в Lua-скрипте}"
        log_error "Ошибка в Lua-скрипте:"
        echo "$out" | grep -iE 'lua|syntax|\.lua:|not accessible|permission denied' | tail -5 | sed 's/^/      /' >&2
        return 1
    fi
    return 0
}

_v4_validate_staged() {
    _v4_paths
    _v4_verify_conf || return 1
    _v4_verify_lua  || return 1
    local rout
    if ! rout=$("$V4_RULES" check 2>&1); then
        local rline
        rline=$(printf '%s\n' "$rout" | grep -v '^[[:space:]]*$' | tail -1)
        _v4_set_err "${rline:-правила (${V4_BACKEND:-nft}) не проходят проверку}"
        log_error "Правила (${V4_BACKEND:-nft}) не проходят проверку"
        printf '%s\n' "$rout" | tail -5 | sed 's/^/      /' >&2
        return 1
    fi
    return 0
}

# ── Универсальная подчистка iptables ─────────────────────────────────────────
_v4_ipt_purge() {
    _v4_have iptables || return 0
    local pair tbl chain rule args n
    local mine="${V4_IPT_RAW}|${V4_IPT_OUT}|${V4_IPT_PRE}|${V4_IPT_POST}"
    for pair in "raw OUTPUT" "raw PREROUTING" \
                "mangle OUTPUT" "mangle PREROUTING" "mangle POSTROUTING" \
                "mangle INPUT" "mangle FORWARD"; do
        tbl="${pair%% *}"; chain="${pair##* }"
        n=0
        while [ "$n" -lt 100 ]; do
            n=$((n + 1))
            rule=$(iptables -t "$tbl" -S "$chain" 2>/dev/null | grep -E -- "-j (${mine})\$" | head -1)
            [ -n "$rule" ] || break
            args="${rule#-A }"
            # shellcheck disable=SC2086
            iptables -t "$tbl" -D $args >/dev/null 2>&1 || break
        done
    done
    local c
    for c in "$V4_IPT_PRE" "$V4_IPT_POST" "$V4_IPT_OUT"; do
        iptables -t mangle -F "$c" >/dev/null 2>&1 || true
        iptables -t mangle -X "$c" >/dev/null 2>&1 || true
    done
    iptables -t raw -F "$V4_IPT_RAW" >/dev/null 2>&1 || true
    iptables -t raw -X "$V4_IPT_RAW" >/dev/null 2>&1 || true
    return 0
}

# ── Состояние правил и процесса ──────────────────────────────────────────────
_v4_rules_present() {
    _v4_paths; _v4_state_load
    if [ "${V4_BACKEND:-nft}" = "nft" ] && _v4_have nft; then
        nft list table ip "$V4_NFT_TABLE" 2>/dev/null | awk '/queue/{f=1} END{exit !f}' && return 0
    fi
    if _v4_have iptables; then
        if iptables -t mangle -S "$V4_IPT_PRE" 2>/dev/null | awk '/-j NFQUEUE/{f=1} END{exit !f}' \
           || iptables -t mangle -S "$V4_IPT_POST" 2>/dev/null | awk '/-j NFQUEUE/{f=1} END{exit !f}' \
           || iptables -t mangle -S "$V4_IPT_OUT" 2>/dev/null | awk '/-j CONNMARK/{f=1} END{exit !f}' \
           || iptables -t raw -S "$V4_IPT_RAW" 2>/dev/null | awk '/--notrack/{f=1} END{exit !f}'; then
            return 0
        fi
    fi
    return 1
}

_v4_pids() {
    _v4_paths
    local p cmd
    for p in $(pgrep -x nfqws2 2>/dev/null || true); do
        cmd=$(tr '\0' ' ' < "/proc/$p/cmdline" 2>/dev/null || true)
        case "$cmd" in *"$V4_BIN"*) echo "$p" ;; esac
    done
}

_v4_pid() {
    _v4_paths
    local pid=""
    if _v4_have systemctl; then
        pid=$(systemctl show -p MainPID --value "$V4_SERVICE" 2>/dev/null)
        case "$pid" in ''|0|*[!0-9]*) pid="" ;; esac
    fi
    [ -n "$pid" ] || pid=$(_v4_pids | head -1)
    echo "$pid"
}

_v4_kill_ours() {
    local p
    for p in $(_v4_pids); do kill -9 "$p" 2>/dev/null || true; done
}

# ── Атомарное применение изменений конфигурации (Lua/conf/rules/state) ───────
_v4_apply_config_change() {
    _v4_paths
    V4_LAST_ERROR=""
    [ -f "$V4_STATE" ] && [ "${_V4_STATE_LOADED:-0}" != "1" ] && _v4_state_load
    local port="${1:-${V4_PORT:-443}}"
    local snap="" was_active=0 rc=0

    if ! _v4_dry && v4_is_active; then
        was_active=1
    fi

    snap=$(mktemp -d "${TMPDIR:-/tmp}/gt-v4-cfg.XXXXXX") || {
        _v4_set_err "не удалось создать временный снимок конфигурации V4"
        return 1
    }
    chmod 700 "$snap" 2>/dev/null || true
    [ -f "$V4_LUA" ]   && cp -p "$V4_LUA" "$snap/mtproto.lua" 2>/dev/null || true
    [ -f "$V4_CONF" ]  && cp -p "$V4_CONF" "$snap/mtproto.conf" 2>/dev/null || true
    [ -f "$V4_RULES" ] && cp -p "$V4_RULES" "$snap/v4-rules.sh" 2>/dev/null || true
    [ -f "$V4_STATE" ] && cp -p "$V4_STATE" "$snap/state.conf" 2>/dev/null || true

    _v4_write_lua                                     || { _v4_set_err "не удалось записать Lua-скрипт V4"; rc=1; }
    [ "$rc" = "0" ] && { _v4_write_conf "$port"         || { _v4_set_err "не удалось записать конфиг V4"; rc=1; }; }
    [ "$rc" = "0" ] && { _v4_write_rules_script "$port" || { _v4_set_err "не удалось записать скрипт правил V4"; rc=1; }; }
    [ "$rc" = "0" ] && { _v4_state_save                 || { _v4_set_err "не удалось сохранить состояние V4"; rc=1; }; }

    if [ "$rc" = "0" ] && ! _v4_dry; then
        _v4_validate_staged || rc=1
    fi

    if [ "$rc" = "0" ] && [ "$was_active" = "1" ] && ! _v4_dry; then
        systemctl restart "$V4_SERVICE" >/dev/null 2>&1 || true
        sleep 2
        if ! v4_is_active || ! _v4_rules_present; then
            _v4_journal_err
            [ -n "${V4_LAST_ERROR:-}" ] || _v4_set_err "служба ${V4_SERVICE} не поднялась с новыми настройками"
            log_error "Служба не поднялась с новыми настройками — выполняю откат"
            journalctl -u "$V4_SERVICE" -n 10 --no-pager 2>/dev/null | sed 's/^/      /' >&2
            rc=1
        fi
    fi

    if [ "$rc" != "0" ]; then
        [ -f "$snap/mtproto.lua" ]  && cp -p "$snap/mtproto.lua" "$V4_LUA" 2>/dev/null || true
        [ -f "$snap/mtproto.conf" ] && cp -p "$snap/mtproto.conf" "$V4_CONF" 2>/dev/null || true
        [ -f "$snap/v4-rules.sh" ]  && cp -p "$snap/v4-rules.sh" "$V4_RULES" 2>/dev/null || true
        [ -f "$snap/state.conf" ]   && cp -p "$snap/state.conf" "$V4_STATE" 2>/dev/null || true
        _v4_state_load
        if [ "$was_active" = "1" ] && ! _v4_dry; then
            systemctl restart "$V4_SERVICE" >/dev/null 2>&1 || true
        fi
        rm -rf "$snap"
        return 1
    fi

    rm -rf "$snap"
    return 0
}

# ═════════════════════════════ ПУБЛИЧНЫЙ API ════════════════════════════════

v4_is_installed() {
    _v4_paths
    [ -x "$V4_BIN" ] && [ -f "$V4_CONF" ] && [ -f "$V4_LUA" ]
}

v4_is_active() {
    _v4_paths
    v4_is_installed || return 1
    if _v4_have systemctl && [ -f "$V4_UNIT" ]; then
        systemctl is-active --quiet "$V4_SERVICE" 2>/dev/null || return 1
    fi
    [ -n "$(_v4_pid)" ]
}

v4_mode_desc() {
    _v4_paths; _v4_state_load
    local prof="${V4_PROFILE:-v3}" ios="${V4_IOS:-split}"
    case "$prof" in
        v3)
            local frag=""
            [ "${V4_V3_OTHER_FRAGMENT:-on}" = "off" ] && frag=" · other=off"
            printf 'zapret2 v3 (paws hold=%s sh=%s · iOS:%s%s)\n' \
                "${V4_V3_HOLD:-500}" "${V4_V3_CHOP:-92}" "$ios" "$frag"
            ;;
        v2)
            printf 'zapret2 v2 (win=%s len=%s · iOS:%s)\n' \
                "${V4_V2_WIN:-768}" "${V4_V2_LEN:-256}" "$ios"
            ;;
        *)
            printf 'zapret2 v1 (split=%s win=%s/%s · iOS:%s)\n' \
                "${V4_SPLIT_LEN:-400}" "${V4_WIN_SYNACK:-1400}" "${V4_WIN_ACK:-10}" "$ios"
            ;;
    esac
}

v4_counters() {
    _v4_paths; _v4_state_load
    if [ "${V4_BACKEND:-nft}" = "nft" ] && _v4_have nft && nft list table ip "$V4_NFT_TABLE" >/dev/null 2>&1; then
        nft list table ip "$V4_NFT_TABLE" 2>/dev/null | grep -E 'chain |counter|queue|notrack|drop'
        return 0
    fi
    if _v4_have iptables; then
        iptables -t mangle -L "$V4_IPT_PRE" -v -n 2>/dev/null || true
        iptables -t mangle -L "$V4_IPT_POST" -v -n 2>/dev/null || true
    fi
}

v4_status() {
    _v4_paths; _v4_state_load
    local state pid rules ver q port
    port=$(_v4_num "${V4_PORT:-0}" 0)
    q=$(_v4_num "${V4_QNUM:-0}" 0)
    ver="${V4_ZAPRET_VER:-—}"
    if ! v4_is_installed; then
        echo "  Фикс V4 (zapret2/nfqws2) — ЭКСПЕРИМЕНТАЛЬНО"
        echo "  Состояние:   не установлен"
        echo "  Профиль:     ${V4_PROFILE:-v3} · iOS: ${V4_IOS:-split}"
        echo "  Метод:       коррекция TCP-рукопожатия (PAWS / окно + фрагментация)"
        return 0
    fi
    [ -n "${V4_STATE_ZAPRET_VER:-}" ] && ver="$V4_STATE_ZAPRET_VER"
    if v4_is_active; then state="активен"; else state="установлен, остановлен"; fi
    pid=$(_v4_pid); [ -n "$pid" ] || pid="—"
    if _v4_rules_present; then rules="на месте"; else rules="ОТСУТСТВУЮТ"; fi
    echo "  Фикс V4 (zapret2/nfqws2) — ЭКСПЕРИМЕНТАЛЬНО"
    echo "  Состояние:   ${state}"
    echo "  Режим:       $(v4_mode_desc)"
    echo "  Порт(ы):     $(_v4_filter_ports "$port" "${V4_EXTRA_PORTS:-}")"
    echo "  NFQUEUE:     ${q}  (бэкенд правил: ${V4_BACKEND:-nft})"
    echo "  Правила:     ${rules}"
    echo "  Туннели мимо:${V4_EXCLUDE_IFACES:-нет}"
    echo "  Процесс:     PID ${pid} (uid=${V4_UID:-65534}:${V4_GID:-65534})"
    echo "  zapret2:     ${ver}"
    echo "  Логи:        journalctl -u ${V4_SERVICE} -n 50"
    if v4_is_active && ! _v4_rules_present; then
        echo "  ВНИМАНИЕ:    процесс жив, но правил нет — трафик не обрабатывается"
    fi
    return 0
}

_v4_json_str() {
    local v="${1:-}"
    v=$(printf '%s' "$v" | tr -d '\000-\037\177')
    v="${v//\\/\\\\}"
    v="${v//\"/\\\"}"
    printf '%s' "$v"
}

v4_status_json() {
    _v4_paths; _v4_state_load
    local inst act port q sl ws wa ver backend prof ios ios_mss hold total chop ofrag v2w v2l v2r modv
    v4_is_installed && inst="true" || inst="false"
    v4_is_active    && act="true"  || act="false"
    port=$(_v4_num "${V4_PORT:-0}" 0)
    q=$(_v4_num "${V4_QNUM:-0}" 0)
    sl=$(_v4_num "${V4_SPLIT_LEN:-400}" 400)
    ws=$(_v4_num "${V4_WIN_SYNACK:-1400}" 1400)
    wa=$(_v4_num "${V4_WIN_ACK:-10}" 10)
    v2w=$(_v4_num "${V4_V2_WIN:-768}" 768)
    v2l=$(_v4_num "${V4_V2_LEN:-256}" 256)
    v2r=$(_v4_num "${V4_V2_RELEASE:-1400}" 1400)
    hold=$(_v4_num "${V4_V3_HOLD:-500}" 500)
    total=$(_v4_num "${V4_V3_TOTAL:-55296}" 55296)
    chop=$(_v4_num "${V4_V3_CHOP:-92}" 92)
    ios_mss=$(_v4_num "${V4_IOS_MSS:-92}" 92)
    prof=$(_v4_json_str "${V4_PROFILE:-v3}")
    ios=$(_v4_json_str "${V4_IOS:-split}")
    ofrag=$(_v4_json_str "${V4_V3_OTHER_FRAGMENT:-on}")
    local disp_ver="${V4_ZAPRET_VER:-}"
    if [ "$inst" = "true" ] && [ -n "${V4_STATE_ZAPRET_VER:-}" ]; then
        disp_ver="$V4_STATE_ZAPRET_VER"
    fi
    ver=$(_v4_json_str "$disp_ver")
    backend=$(_v4_json_str "${V4_BACKEND:-}")
    modv=$(_v4_json_str "${V4_MODULE_VERSION:-}")
    printf '{"installed":%s,"active":%s,"port":%s,"qnum":%s,"profile":"%s","ios":"%s","ios_mss":%s,"v3_hold":%s,"v3_total":%s,"v3_chop":%s,"v3_other_fragment":"%s","v2_win":%s,"v2_len":%s,"v2_release":%s,"split_len":%s,"win_synack":%s,"win_ack":%s,"version":"%s","backend":"%s","module_version":"%s","experimental":true}\n' \
        "$inst" "$act" "$port" "$q" "$prof" "$ios" "$ios_mss" "$hold" "$total" "$chop" "$ofrag" "$v2w" "$v2l" "$v2r" "$sl" "$ws" "$wa" "$ver" "$backend" "$modv"
}

v4_selftest() {
    _v4_paths
    log_step "MEKO fix V4 — проверка окружения (ЭКСПЕРИМЕНТАЛЬНО)"
    local rc=0 q foreign
    _v4_check_deps || rc=1
    if q=$(_v4_find_free_queue); then
        log_dim "Свободная NFQUEUE: ${q}"
    else
        log_error "Нет свободной NFQUEUE в диапазоне ${V4_QNUM_MIN}..${V4_QNUM_MAX}"; rc=1
    fi
    log_dim "SSH-порты (установка на них запрещена): $(_v4_ssh_ports)"
    _v4_wscale_warn || true
    if foreign=$(_v4_foreign_found); then
        log_warning "Обнаружен ЧУЖОЙ zapret/nfqws — установка будет заблокирована:"
        echo "$foreign" >&2
    fi
    if [ "$rc" = "0" ]; then log_success "Окружение пригодно для V4"; else log_error "Окружение непригодно"; fi
    return $rc
}

v4_show_config() {
    _v4_paths; _v4_state_load
    echo "=== ${V4_CONF} ==="
    cat "$V4_CONF" 2>/dev/null || echo "(нет)"
    echo
    echo "=== ${V4_LUA} ==="
    cat "$V4_LUA" 2>/dev/null || echo "(нет)"
    echo
    echo "=== ${V4_UNIT} ==="
    cat "$V4_UNIT" 2>/dev/null || echo "(нет)"
    echo
    echo "=== правила (${V4_BACKEND:-nft}) ==="
    if [ -x "$V4_RULES" ]; then "$V4_RULES" show 2>/dev/null || echo "(ошибка генерации)"; else echo "(нет)"; fi
    return 0
}

# Установка. Аргумент — внешний TCP-порт прокси (в shared443/WEB-front это публичный 443).
v4_install() { _v4_with_lock _v4_install_locked "$@"; }

_v4_install_locked() {
    _v4_paths
    V4_LAST_ERROR=""
    local _caller_backend=""
    if [ -n "${V4_BACKEND:-}" ] && { [ "${_V4_STATE_LOADED:-0}" = "0" ] || [ "$V4_BACKEND" != "${_V4_LOADED_BACKEND:-}" ]; }; then
        _caller_backend="$V4_BACKEND"
    fi
    _v4_state_load
    [ -n "$_caller_backend" ] && V4_BACKEND="$_caller_backend"
    local port="${1:-}"

    # При чистой установке берём дефолты (v3 PAWS + iOS split), если явно не переопределены
    V4_PROFILE=$(_v4_norm_profile "${V4_PROFILE:-v3}" 2>/dev/null || echo "v3")
    V4_IOS=$(_v4_norm_ios "${V4_IOS:-split}" 2>/dev/null || echo "split")

    log_step "MEKO fix V4 — Zapret2 MTProto fix (ЭКСПЕРИМЕНТАЛЬНО)"
    log_warning "ЭКСПЕРИМЕНТАЛЬНЫЙ режим (профиль ${V4_PROFILE}, iOS: ${V4_IOS}); основной рекомендуемый — V3."
    log_dim "Метод: коррекция TCP-рукопожатия + нарезка ServerHello для устойчивости соединения."

    case "$port" in
        ''|*[!0-9]*) _v4_set_err "не указан TCP-порт прокси"; log_error "Укажите TCP-порт прокси: v4_install <порт>"; return 1 ;;
    esac
    if [ "$port" -lt 1 ] || [ "$port" -gt 65535 ]; then
        _v4_set_err "некорректный порт: ${port}"
        log_error "Некорректный порт: ${port}"; return 1
    fi
    if _v4_port_is_ssh "$port"; then
        _v4_set_err "порт ${port} используется SSH"
        log_error "Порт ${port} используется SSH — установка запрещена (риск потери доступа)"
        log_dim "SSH-порты: $(_v4_ssh_ports)"
        return 1
    fi
    if [ -n "${V4_EXTRA_PORTS:-}" ]; then
        if ! _v4_validate_extra_ports "$V4_EXTRA_PORTS"; then
            _v4_set_err "некорректные доп. порты V4_EXTRA_PORTS: ${V4_EXTRA_PORTS}"
            log_error "Некорректные доп. порты V4_EXTRA_PORTS: ${V4_EXTRA_PORTS}"
            return 1
        fi
        if _v4_ports_overlap_ssh "$V4_EXTRA_PORTS"; then
            _v4_set_err "V4_EXTRA_PORTS перекрывает SSH-порт"
            log_error "V4_EXTRA_PORTS (${V4_EXTRA_PORTS}) перекрывает SSH-порт — установка запрещена (риск потери доступа)"
            log_dim "SSH-порты: $(_v4_ssh_ports)"
            return 1
        fi
    fi
    V4_PORT="$port"

    _v4_require_root || return 1

    local foreign
    if foreign=$(_v4_foreign_found); then
        if [ "${V4_FORCE:-0}" = "1" ]; then
            log_warning "Найден чужой zapret/nfqws, продолжаю по V4_FORCE=1:"
            echo "$foreign" >&2
        else
            _v4_set_err "на сервере уже есть чужой zapret/nfqws"
            log_error "На сервере уже есть ЧУЖОЙ zapret/nfqws — установка отменена:"
            echo "$foreign" >&2
            log_dim "Удалите чужую установку вручную либо запустите с V4_FORCE=1 (на свой риск)."
            return 1
        fi
    fi

    _v4_check_deps || return 1

    if [ "${V4_NO_CONFIRM:-0}" != "1" ] && ! _v4_dry && type confirm >/dev/null 2>&1 && [ -r /dev/tty ]; then
        confirm "Установить ЭКСПЕРИМЕНТАЛЬНЫЙ фикс V4 на порт ${port}?" || { _v4_set_err "установка отменена пользователем"; log_info "Отменено"; return 1; }
    fi

    if ! _v4_dry; then
        if _v4_have systemctl; then
            systemctl stop "$V4_SERVICE" >/dev/null 2>&1 || true
        fi
        [ -x "$V4_RULES" ] && { "$V4_RULES" down >/dev/null 2>&1 || true; }
        if _v4_have nft; then
            nft delete table ip "$V4_NFT_TABLE" >/dev/null 2>&1 || true
        fi
        _v4_ipt_purge
        _v4_kill_ours
        sleep 1
    fi

    local q
    if _v4_dry; then
        q="${V4_QNUM:-$V4_QNUM_PREF}"
    elif ! q=$(_v4_find_free_queue); then
        _v4_set_err "нет свободной NFQUEUE в диапазоне ${V4_QNUM_MIN}..${V4_QNUM_MAX}"
        log_error "Нет свободной NFQUEUE в диапазоне ${V4_QNUM_MIN}..${V4_QNUM_MAX}"
        return 1
    fi
    V4_QNUM="$q"
    log_dim "NFQUEUE: ${V4_QNUM}, бэкенд правил: ${V4_BACKEND:-nft}, профиль: ${V4_PROFILE}, iOS: ${V4_IOS}"

    if _v4_dry; then
        log_dim "[dry-run] пропускаю скачивание zapret2 ${V4_ZAPRET_VER}"
        mkdir -p "$V4_BIN_DIR" "$V4_LUA_DIR" "$V4_ETC_DIR"
        _v4_ensure_dir_perms
    else
        local need_dl=1 cur want
        if [ -x "$V4_BIN" ] && grep -q "^zapret2 ${V4_ZAPRET_VER}$" "${V4_ETC_DIR}/zapret2.version" 2>/dev/null; then
            cur=$(_v4_sha256 "$V4_BIN"); want=$(_v4_pinned_sha "$V4_ZAPRET_VER" "$(_v4_arch_tag)")
            if [ -n "$want" ] && [ "${cur,,}" = "${want,,}" ]; then
                need_dl=0; V4_BIN_SHA="$cur"
                log_dim "zapret2 ${V4_ZAPRET_VER} уже установлен, сумма совпадает — скачивание пропущено"
            fi
        fi
        if [ "$need_dl" = "1" ]; then
            _v4_download_bundle || { [ -n "${V4_LAST_ERROR:-}" ] || _v4_set_err "установка zapret2 не удалась"; log_error "Установка zapret2 не удалась"; return 1; }
        fi
    fi

    # Ядерные параметры (tw_reuse=1, nf_conntrack_acct=1, wscale<=16MB при >16MB, modules-load)
    _v4_kernel_apply || log_warning "Не удалось применить sysctl/modules-load для zapret2"

    local _wfail=0
    _v4_write_lua                  || { _v4_set_err "не удалось записать Lua-скрипт"; log_error "Не удалось записать Lua-скрипт"; _wfail=1; }
    [ "$_wfail" = "0" ] && { _v4_write_conf "$port"         || { _v4_set_err "не удалось записать конфиг"; log_error "Не удалось записать конфиг"; _wfail=1; }; }
    [ "$_wfail" = "0" ] && { _v4_write_rules_script "$port" || { _v4_set_err "не удалось записать скрипт правил"; log_error "Не удалось записать скрипт правил"; _wfail=1; }; }
    [ "$_wfail" = "0" ] && { _v4_write_unit                 || { _v4_set_err "не удалось записать systemd-юнит"; log_error "Не удалось записать systemd-юнит"; _wfail=1; }; }
    if [ "$_wfail" = "1" ]; then
        _v4_kernel_restore 1
        _v4_run rm -f "$V4_UNIT"
        _v4_state_reset
        return 1
    fi
    V4_INSTALLED_AT="$(date -Iseconds 2>/dev/null || date)"
    _v4_state_save
    _v4_ensure_dir_perms
    log_success "Артефакты записаны в ${V4_ROOT}"

    if ! _v4_dry; then
        if ! _v4_validate_staged; then
            [ -n "${V4_LAST_ERROR:-}" ] || _v4_set_err "проверка конфигурации перед запуском не прошла"
            log_error "Проверка перед запуском не прошла — откат"
            v4_uninstall >/dev/null 2>&1
            return 1
        fi
        log_dim "Конфиг, Lua и правила проверены до запуска"
    fi
    _v4_wscale_warn || true

    if _v4_dry; then
        log_success "[dry-run] установка сымитирована, файлы в ${V4_ROOT}"
        log_dim "Правила, которые были бы применены:"
        "$V4_RULES" show 2>/dev/null | sed 's/^/      /' >&2
        return 0
    fi

    systemctl daemon-reload >/dev/null 2>&1 || true
    systemctl reset-failed "$V4_SERVICE" >/dev/null 2>&1 || true
    if ! systemctl enable --now "$V4_SERVICE" >/dev/null 2>&1; then
        log_warning "systemctl enable --now вернул ошибку, проверяю фактическое состояние"
    fi
    sleep 2

    # Sync V4_QNUM if ExecStartPre (v4-rules.sh up) reallocated a busy queue during startup
    local _live_q=""
    if [ -f "$V4_STATE" ] && [ ! -L "$V4_STATE" ]; then
        _live_q=$(sed -nE "s/^V4_QNUM='?([0-9]+)'?$/\1/p" "$V4_STATE" 2>/dev/null | tail -1)
        [[ "$_live_q" =~ ^[0-9]+$ ]] && V4_QNUM="$_live_q"
    fi

    local ok=1 _err_hint=""
    v4_is_active      || { _err_hint="служба ${V4_SERVICE} не запустилась"; log_error "Служба ${V4_SERVICE} не запустилась"; ok=0; }
    _v4_rules_present || { [ -n "$_err_hint" ] || _err_hint="правила перехвата не применились"; log_error "Правила перехвата не применились"; ok=0; }
    if [ "$ok" = "1" ] && ! _v4_queue_in_use "$V4_QNUM"; then
        log_warning "Очередь ${V4_QNUM} не видна в /proc/net/netfilter/nfnetlink_queue"
    fi

    if [ "$ok" != "1" ]; then
        _v4_journal_err
        [ -n "${V4_LAST_ERROR:-}" ] || _v4_set_err "${_err_hint:-верификация запуска V4 не прошла}"
        journalctl -u "$V4_SERVICE" -n 15 --no-pager 2>/dev/null | sed 's/^/      /' >&2
        log_error "Верификация не прошла — выполняю автоматический откат"
        _v4_log "install FAILED port=${port} qnum=${V4_QNUM} profile=${V4_PROFILE} err=${V4_LAST_ERROR} — rollback"
        v4_uninstall >/dev/null 2>&1
        return 1
    fi

    _v4_state_save
    _v4_log "install OK port=${port} qnum=${V4_QNUM} profile=${V4_PROFILE} ios=${V4_IOS} backend=${V4_BACKEND:-nft} zapret=${V4_ZAPRET_VER}"
    log_success "Фикс V4 установлен и запущен: $(v4_mode_desc)"
    log_dim "Порт: ${port} | NFQUEUE: ${V4_QNUM} | Служба: ${V4_SERVICE}"
    log_warning "Режим ЭКСПЕРИМЕНТАЛЬНЫЙ — проверьте подключение с iOS, Android и Desktop."
    return 0
}

_v4_merge_exclude_ifaces() {
    local cur="${1:-}" defs="${2:-$V4_EXCLUDE_IFACES_DEFAULT}" item was_ng=0
    [ -z "$cur" ] && { printf '%s\n' "$defs"; return 0; }
    case $- in *f*) was_ng=1 ;; esac
    set -f
    for item in $defs; do
        [ -n "$item" ] || continue
        case " $cur " in
            *" $item "*) ;;
            *) cur="${cur} ${item}" ;;
        esac
    done
    [ "$was_ng" = "0" ] && set +f
    printf '%s\n' "$cur"
}

# Обновление уже установленного V4 (вызывается из миграции goTelegram при обновлении версии).
v4_upgrade_if_needed() { _v4_with_lock _v4_upgrade_if_needed_locked "$@"; }

_v4_upgrade_if_needed_locked() {
    _v4_paths; _v4_state_load
    v4_is_installed || return 0
    _v4_require_root || return 1

    local was_active=0 did_dl=0 kernel_applied=0 port="${V4_PORT:-443}" cur want arch upg_snap="" _lf
    if [ -n "${1:-}" ]; then
        if ! [[ "$1" =~ ^[0-9]+$ ]] || [ "$1" -lt 1 ] || [ "$1" -gt 65535 ]; then
            log_error "Некорректный порт для обновления V4: $1"
            return 1
        fi
        if _v4_port_is_ssh "$1"; then
            log_error "Порт $1 используется SSH — обновление V4 на него запрещено"
            return 1
        fi
        port="$1"
    fi
    if _v4_port_is_ssh "$port"; then
        log_error "Порт ${port} используется SSH — обновление V4 запрещено"
        return 1
    fi
    if [ -n "${V4_EXTRA_PORTS:-}" ] && _v4_ports_overlap_ssh "$V4_EXTRA_PORTS"; then
        log_error "V4_EXTRA_PORTS (${V4_EXTRA_PORTS}) перекрывает SSH-порт — обновление V4 запрещено"
        return 1
    fi
    V4_PORT="$port"
    v4_is_active && was_active=1
    [[ "$port" =~ ^[0-9]+$ ]] || port=443

    # Старые установки 1.0 (без V4_PROFILE) переводим на v3 (PAWS) + iOS split по умолчанию
    if [ "${V4_STATE_MODULE_VERSION:-}" = "1.0" ] || [ -z "${V4_STATE_MODULE_VERSION:-}" ]; then
        V4_PROFILE="${V4_PROFILE:-v3}"
        [ "$V4_PROFILE" = "v1" ] && V4_PROFILE="v3"
        V4_IOS="split"
        V4_EXCLUDE_IFACES=$(_v4_merge_exclude_ifaces "${V4_EXCLUDE_IFACES:-}" "$V4_EXCLUDE_IFACES_DEFAULT")
    elif [ "${V4_EXCLUDE_IFACES:-}" = "awg* wg* tun*" ] || [ "${V4_EXCLUDE_IFACES:-}" = "awg* wg* tun* kawg* kgw-*" ]; then
        V4_EXCLUDE_IFACES="$V4_EXCLUDE_IFACES_DEFAULT"
    fi
    V4_EXCLUDE_IFACES="${V4_EXCLUDE_IFACES:-$V4_EXCLUDE_IFACES_DEFAULT}"

    _v4_upg_rollback() {
        local d="$1" act="$2" kap="${3:-0}" f
        [ -d "$d" ] || return 0
        if [ "$kap" = "1" ]; then
            _v4_kernel_restore 1 >/dev/null 2>&1 || true
        fi
        if [ -n "${V4_SYSCTL_FILE:-}" ]; then
            if [ -f "$d/sysctl.conf" ]; then cp -p "$d/sysctl.conf" "$V4_SYSCTL_FILE" 2>/dev/null || true
            elif [ -f "$d/sysctl.none" ]; then rm -f "$V4_SYSCTL_FILE" 2>/dev/null || true; fi
        fi
        if [ -n "${V4_LEGACY_SYSCTL_FILE:-}" ]; then
            if [ -f "$d/legacy_sysctl.conf" ]; then cp -p "$d/legacy_sysctl.conf" "$V4_LEGACY_SYSCTL_FILE" 2>/dev/null || true
            elif [ -f "$d/legacy_sysctl.none" ]; then rm -f "$V4_LEGACY_SYSCTL_FILE" 2>/dev/null || true; fi
        fi
        if [ -n "${V4_MODULES_FILE:-}" ]; then
            if [ -f "$d/modules.conf" ]; then cp -p "$d/modules.conf" "$V4_MODULES_FILE" 2>/dev/null || true
            elif [ -f "$d/modules.none" ]; then rm -f "$V4_MODULES_FILE" 2>/dev/null || true; fi
        fi
        [ -f "$d/nfqws2" ]          && cp -p "$d/nfqws2" "$V4_BIN" 2>/dev/null || true
        [ -f "$d/zapret2.version" ] && cp -p "$d/zapret2.version" "${V4_ETC_DIR}/zapret2.version" 2>/dev/null || true
        [ -f "$d/unit" ]            && cp -p "$d/unit" "$V4_UNIT" 2>/dev/null || true
        [ -f "$d/mtproto.conf" ]    && cp -p "$d/mtproto.conf" "$V4_CONF" 2>/dev/null || true
        [ -f "$d/v4-rules.sh" ]     && cp -p "$d/v4-rules.sh" "$V4_RULES" 2>/dev/null || true
        [ -f "$d/state.conf" ]      && cp -p "$d/state.conf" "$V4_STATE" 2>/dev/null || true
        if [ -d "$d/lua" ]; then
            mkdir -p "$V4_LUA_DIR" 2>/dev/null || true
            rm -f "$V4_LUA_DIR"/*.lua "$V4_LUA_DIR"/*.lua.gz 2>/dev/null || true
            for f in "$d/lua/"*; do
                [ -e "$f" ] && cp -p "$f" "$V4_LUA_DIR/" 2>/dev/null || true
            done
        fi
        _v4_state_load
        if ! _v4_dry && _v4_have systemctl; then
            systemctl daemon-reload >/dev/null 2>&1 || true
            [ "$act" = "1" ] && systemctl restart "$V4_SERVICE" >/dev/null 2>&1 || true
        fi
    }

    if ! _v4_dry; then
        upg_snap=$(mktemp -d "${TMPDIR:-/tmp}/gt-v4-upg.XXXXXX" 2>/dev/null) || {
            log_error "Не удалось создать каталог снимка для безопасного обновления V4 — обновление отменено"
            return 1
        }
        chmod 700 "$upg_snap" 2>/dev/null || true
        mkdir -p "$upg_snap/lua" 2>/dev/null || { rm -rf "$upg_snap"; return 1; }
        [ -f "$V4_BIN" ]                     && cp -p "$V4_BIN" "$upg_snap/nfqws2" 2>/dev/null || true
        [ -f "${V4_ETC_DIR}/zapret2.version" ] && cp -p "${V4_ETC_DIR}/zapret2.version" "$upg_snap/zapret2.version" 2>/dev/null || true
        [ -f "$V4_UNIT" ]                    && cp -p "$V4_UNIT" "$upg_snap/unit" 2>/dev/null || true
        [ -f "$V4_CONF" ]                    && cp -p "$V4_CONF" "$upg_snap/mtproto.conf" 2>/dev/null || true
        [ -f "$V4_RULES" ]                   && cp -p "$V4_RULES" "$upg_snap/v4-rules.sh" 2>/dev/null || true
        [ -f "$V4_STATE" ]                   && cp -p "$V4_STATE" "$upg_snap/state.conf" 2>/dev/null || true
        if [ -n "${V4_SYSCTL_FILE:-}" ]; then
            if [ -f "$V4_SYSCTL_FILE" ]; then cp -p "$V4_SYSCTL_FILE" "$upg_snap/sysctl.conf" 2>/dev/null || true
            else : > "$upg_snap/sysctl.none"; fi
        fi
        if [ -n "${V4_LEGACY_SYSCTL_FILE:-}" ]; then
            if [ -f "$V4_LEGACY_SYSCTL_FILE" ]; then cp -p "$V4_LEGACY_SYSCTL_FILE" "$upg_snap/legacy_sysctl.conf" 2>/dev/null || true
            else : > "$upg_snap/legacy_sysctl.none"; fi
        fi
        if [ -n "${V4_MODULES_FILE:-}" ]; then
            if [ -f "$V4_MODULES_FILE" ]; then cp -p "$V4_MODULES_FILE" "$upg_snap/modules.conf" 2>/dev/null || true
            else : > "$upg_snap/modules.none"; fi
        fi
        for _lf in "$V4_LUA_DIR"/*; do
            [ -f "$_lf" ] && cp -p "$_lf" "$upg_snap/lua/" 2>/dev/null || true
        done
    fi

    arch=$(_v4_arch_tag)
    want=$(_v4_pinned_sha "$V4_ZAPRET_VER" "$arch")
    cur=$(_v4_sha256 "$V4_BIN")
    if ! _v4_dry && { ! grep -q "^zapret2 ${V4_ZAPRET_VER}$" "${V4_ETC_DIR}/zapret2.version" 2>/dev/null || { [ -n "$want" ] && [ "${cur,,}" != "${want,,}" ]; }; }; then
        log_info "Обновляю бинарь zapret2 до ${V4_ZAPRET_VER}..."
        [ "$was_active" = "1" ] && systemctl stop "$V4_SERVICE" >/dev/null 2>&1 || true
        if ! _v4_download_bundle; then
            _v4_upg_rollback "$upg_snap" "$was_active" "$kernel_applied"
            [ -n "$upg_snap" ] && rm -rf "$upg_snap"
            return 1
        fi
        did_dl=1
    fi

    if ! _v4_write_unit; then
        _v4_upg_rollback "$upg_snap" "$was_active" "$kernel_applied"
        [ -n "$upg_snap" ] && rm -rf "$upg_snap"
        return 1
    fi
    if ! _v4_dry && _v4_have systemctl; then
        systemctl daemon-reload >/dev/null 2>&1 || true
    fi
    if [ "$was_active" = "1" ]; then
        kernel_applied=1
        _v4_kernel_apply || true
    fi
    if ! _v4_apply_config_change "$port"; then
        _v4_upg_rollback "$upg_snap" "$was_active" "$kernel_applied"
        [ -n "$upg_snap" ] && rm -rf "$upg_snap"
        return 1
    fi
    if ! _v4_dry && _v4_have systemctl && [ "$did_dl" = "1" ] && [ "$was_active" = "1" ]; then
        systemctl restart "$V4_SERVICE" >/dev/null 2>&1 || true
        sleep 2
        if ! v4_is_active || ! _v4_rules_present; then
            log_error "Служба ${V4_SERVICE} не поднялась после обновления zapret2 — выполняю откат"
            journalctl -u "$V4_SERVICE" -n 15 --no-pager 2>/dev/null | sed 's/^/      /' >&2
            _v4_upg_rollback "$upg_snap" "$was_active" "$kernel_applied"
            [ -n "$upg_snap" ] && rm -rf "$upg_snap"
            return 1
        fi
    fi
    [ -n "$upg_snap" ] && rm -rf "$upg_snap"
    _v4_log "upgrade OK module=${V4_MODULE_VERSION} zapret=${V4_ZAPRET_VER} profile=${V4_PROFILE} ios=${V4_IOS}"
    return 0
}

# Полный откат. Безопасен при частичной установке, всегда возвращает 0.
v4_uninstall() { _v4_with_lock _v4_uninstall_locked "$@"; }

_v4_uninstall_locked() {
    _v4_paths; _v4_state_load
    log_step "MEKO fix V4 — удаление"

    if ! _v4_require_root; then
        log_error "Для удаления нужны права root"
        return 0
    fi

    if _v4_have systemctl; then
        _v4_run systemctl stop "$V4_SERVICE" >/dev/null 2>&1 || true
        _v4_run systemctl disable "$V4_SERVICE" >/dev/null 2>&1 || true
    fi

    if [ -x "$V4_RULES" ]; then
        _v4_run "$V4_RULES" down >/dev/null 2>&1 || true
    fi
    if ! _v4_dry; then
        if _v4_have nft; then
            nft delete table ip "$V4_NFT_TABLE" >/dev/null 2>&1 || true
        fi
        _v4_ipt_purge
    fi

    if ! _v4_dry; then
        _v4_kill_ours
        if _v4_foreign_found >/dev/null 2>&1; then
            log_dim "Найден чужой nfqws — общий pkill не выполняю"
        else
            pkill -9 -x nfqws2 >/dev/null 2>&1 || true
        fi
    fi

    _v4_kernel_restore 1

    _v4_run rm -f "$V4_UNIT"
    if [ -n "${V4_ROOT:-}" ] && [ "$V4_ROOT" != "/" ]; then
        _v4_run rm -rf "$V4_ROOT"
    fi

    if _v4_have systemctl; then
        _v4_run systemctl daemon-reload >/dev/null 2>&1 || true
        _v4_run systemctl reset-failed "$V4_SERVICE" >/dev/null 2>&1 || true
    fi

    _v4_log "uninstall done"
    _v4_state_reset
    log_success "Фикс V4 удалён (служба, правила, параметры ядра, файлы)"
    return 0
}

# ── Переключение профиля и параметров на установленном V4 ────────────────────
v4_profile_set() { _v4_with_lock _v4_profile_set_locked "$@"; }

_v4_profile_set_locked() {
    _v4_paths; _v4_state_load
    V4_LAST_ERROR=""
    local prof="${1:-}" ios="${2:-}" ofrag="${3:-}"
    prof=$(_v4_norm_profile "$prof") || {
        _v4_set_err "неизвестный профиль V4: '${1:-}'"
        log_error "Неизвестный профиль V4: '${1:-}' (доступно: v3, v2, v1)"; return 1
    }
    if [ -n "$ios" ]; then
        ios=$(_v4_norm_ios "$ios") || {
            _v4_set_err "неизвестный режим iOS: '${2:-}'"
            log_error "Неизвестный режим iOS: '${2:-}' (доступно: split, exclude, normal)"; return 1
        }
        V4_IOS="$ios"
        if [ "$prof" = "v3" ] && [ "$ios" = "split" ] && [ "$(_v4_num "${V4_V3_CHOP:-0}" 0)" = "0" ]; then
            V4_V3_CHOP="${V4_IOS_MSS:-92}"
        fi
    fi
    if [ -n "$ofrag" ]; then
        case "$ofrag" in
            on|off) V4_V3_OTHER_FRAGMENT="$ofrag" ;;
            *) _v4_set_err "некорректный флаг other_fragment: '${3:-}'"; log_error "Некорректный флаг other_fragment: '${3:-}' (нужно on или off)"; return 1 ;;
        esac
    fi
    V4_PROFILE="$prof"

    if ! v4_is_installed && ! _v4_dry; then
        _v4_state_save || true
        log_success "Выбран профиль V4: $(v4_mode_desc) (применится при включении V4)"
        return 0
    fi

    v4_is_active 2>/dev/null && { _v4_kernel_apply || true; }
    if _v4_apply_config_change "${V4_PORT:-443}"; then
        log_success "Профиль V4: $(v4_mode_desc)"
        _v4_wscale_warn || true
        _v4_log "profile $(v4_mode_desc)"
        return 0
    fi
    return 1
}

v4_ios_set() { _v4_with_lock _v4_ios_set_locked "$@"; }

_v4_ios_set_locked() {
    _v4_paths; _v4_state_load
    V4_LAST_ERROR=""
    local mode="${1:-}" mss="${2:-$V4_IOS_MSS}"
    mode=$(_v4_norm_ios "$mode") || {
        _v4_set_err "некорректный режим iOS: '${1:-}'"
        log_error "Использование: v4_ios_set <split|exclude|normal> [mss 64..1460]"; return 1
    }
    _v4_validate_ios "$mode" "$mss" || {
        _v4_set_err "некорректный MSS для iOS: '${mss}'"
        log_error "Некорректный MSS для iOS: '${mss}' (допустимо 64..1460)"; return 1
    }
    V4_IOS="$mode"; V4_IOS_MSS="$mss"
    if [ "${V4_PROFILE:-v3}" = "v3" ] && [ "$mode" = "split" ]; then
        V4_V3_CHOP="$mss"
    fi
    if ! v4_is_installed && ! _v4_dry; then
        _v4_state_save || true
        log_success "Режим iOS: ${V4_IOS} (MSS=${V4_IOS_MSS}, применится при включении V4)"
        return 0
    fi
    if _v4_apply_config_change "${V4_PORT:-443}"; then
        log_success "Режим iOS обновлён: $(v4_mode_desc)"
        _v4_log "ios mode=${V4_IOS} mss=${V4_IOS_MSS}"
        return 0
    fi
    return 1
}

v4_params_set() { _v4_with_lock _v4_params_set_locked "$@"; }

_v4_params_set_locked() {
    _v4_paths; _v4_state_load
    V4_LAST_ERROR=""
    local sl="${1:-}" ws="${2:-}" wa="${3:-}"
    _v4_validate_v1 "$sl" "$ws" "$wa" || {
        _v4_set_err "некорректные параметры v1"
        log_error "Использование: v4_params_set <split_len 20..1400> <win_synack 1..65535> <win_ack 1..65535>"
        return 1
    }
    if ! v4_is_installed && ! _v4_dry; then
        _v4_set_err "фикс V4 не установлен"
        log_error "Фикс V4 не установлен — сначала v4_install <порт>"; return 1
    fi

    V4_SPLIT_LEN="$sl"; V4_WIN_SYNACK="$ws"; V4_WIN_ACK="$wa"; V4_PROFILE="v1"
    if _v4_apply_config_change "${V4_PORT:-443}"; then
        log_success "Параметры v1: split=${sl} win SYN+ACK=${ws} win ACK=${wa}"
        _v4_wscale_warn || true
        _v4_log "params v1 split=${sl} win_synack=${ws} win_ack=${wa}"
        return 0
    fi
    return 1
}

v4_v2_params_set() { _v4_with_lock _v4_v2_params_set_locked "$@"; }

_v4_v2_params_set_locked() {
    _v4_paths; _v4_state_load
    V4_LAST_ERROR=""
    local win="${1:-}" len="${2:-}" rel="${3:-$V4_V2_RELEASE}"
    _v4_validate_v2 "$win" "$len" "$rel" || {
        _v4_set_err "некорректные параметры v2"
        log_error "Использование: v4_v2_params_set <win 2..1400> <len 1..win-1> [release 1..65535]"
        return 1
    }
    V4_V2_WIN="$win"; V4_V2_LEN="$len"; V4_V2_RELEASE="$rel"; V4_PROFILE="v2"
    if ! v4_is_installed && ! _v4_dry; then
        _v4_state_save || true
        log_success "Параметры v2 сохранены (win=${win}, len=${len}, release=${rel})"
        return 0
    fi
    if _v4_apply_config_change "${V4_PORT:-443}"; then
        log_success "Параметры v2: win=${win} len=${len} release=${rel}"
        _v4_log "params v2 win=${win} len=${len} release=${rel}"
        return 0
    fi
    return 1
}

v4_v3_params_set() { _v4_with_lock _v4_v3_params_set_locked "$@"; }

_v4_v3_params_set_locked() {
    _v4_paths; _v4_state_load
    V4_LAST_ERROR=""
    local hold="${1:-}" total="${2:-}" chop="${3:-}" ofrag="${4:-$V4_V3_OTHER_FRAGMENT}"
    _v4_validate_v3 "$hold" "$total" "$chop" "$ofrag" || {
        _v4_set_err "некорректные параметры v3"
        log_error "Использование: v4_v3_params_set <hold 100..4000> <total 0|4096..200000> <chop 0|32..1460> [other on|off]"
        return 1
    }
    V4_V3_HOLD="$hold"; V4_V3_TOTAL="$total"; V4_V3_CHOP="$chop"; V4_V3_OTHER_FRAGMENT="$ofrag"; V4_PROFILE="v3"
    if ! v4_is_installed && ! _v4_dry; then
        _v4_state_save || true
        log_success "Параметры v3 сохранены (hold=${hold}, total=${total}, chop=${chop}, other=${ofrag})"
        return 0
    fi
    if _v4_apply_config_change "${V4_PORT:-443}"; then
        log_success "Параметры v3: $(v4_mode_desc)"
        _v4_log "params v3 hold=${hold} total=${total} chop=${chop} other=${ofrag}"
        return 0
    fi
    return 1
}

# ── Управление службой ───────────────────────────────────────────────────────
v4_start() { _v4_with_lock _v4_start_locked "$@"; }

_v4_start_locked() {
    _v4_paths; _v4_state_load
    V4_LAST_ERROR=""
    v4_is_installed || { _v4_set_err "фикс V4 не установлен"; log_error "Фикс V4 не установлен"; return 1; }
    _v4_require_root || return 1
    _v4_kernel_apply || true
    _v4_state_save || true
    _v4_run systemctl enable --now "$V4_SERVICE" >/dev/null 2>&1 || true
    _v4_dry && return 0
    sleep 2
    if v4_is_active && _v4_rules_present; then
        log_success "Фикс V4 запущен: $(v4_mode_desc)"; return 0
    fi
    _v4_journal_err
    [ -n "${V4_LAST_ERROR:-}" ] || _v4_set_err "фикс V4 не запустился"
    log_error "Фикс V4 не запустился"
    journalctl -u "$V4_SERVICE" -n 10 --no-pager 2>/dev/null | sed 's/^/      /' >&2
    return 1
}

v4_stop() { _v4_with_lock _v4_stop_locked "$@"; }

_v4_stop_locked() {
    _v4_paths; _v4_state_load
    _v4_require_root || return 1
    _v4_run systemctl stop "$V4_SERVICE" >/dev/null 2>&1 || true
    _v4_run systemctl disable "$V4_SERVICE" >/dev/null 2>&1 || true
    if [ -x "$V4_RULES" ]; then
        _v4_run "$V4_RULES" down >/dev/null 2>&1 || true
    elif ! _v4_dry; then
        _v4_have nft && nft delete table ip "$V4_NFT_TABLE" >/dev/null 2>&1 || true
        _v4_ipt_purge
    fi
    _v4_dry || _v4_kill_ours
    _v4_kernel_restore 1
    _v4_state_save || true
    log_success "Фикс V4 остановлен (правила и системные лимиты ядра сняты, файлы на месте)"
    return 0
}

v4_restart() { _v4_with_lock _v4_restart_locked "$@"; }

_v4_restart_locked() {
    _v4_paths; _v4_state_load
    V4_LAST_ERROR=""
    v4_is_installed || { _v4_set_err "фикс V4 не установлен"; log_error "Фикс V4 не установлен"; return 1; }
    _v4_require_root || return 1
    _v4_kernel_apply || true
    _v4_state_save || true
    _v4_run systemctl restart "$V4_SERVICE" >/dev/null 2>&1 || true
    _v4_dry && return 0
    sleep 2
    if v4_is_active && _v4_rules_present; then log_success "Фикс V4 перезапущен: $(v4_mode_desc)"; return 0; fi
    _v4_journal_err
    [ -n "${V4_LAST_ERROR:-}" ] || _v4_set_err "фикс V4 не поднялся после перезапуска"
    log_error "Фикс V4 не поднялся после перезапуска"
    journalctl -u "$V4_SERVICE" -n 10 --no-pager 2>/dev/null | sed 's/^/      /' >&2
    return 1
}
