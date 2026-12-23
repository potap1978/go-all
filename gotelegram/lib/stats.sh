#!/bin/bash
# stats.sh — Traffic statistics module for GoTelegram v2.5.0
# Tracks proxy (telemt, порт из config.json) and site (nginx) traffic.
# Порт сайта зависит от WEB-прокси: без него сайт на 127.0.0.1:8443, с ним
# через 8443 идёт весь WEB-туннель, а сайт-decoy живёт на 127.0.0.1:8444.
# Uses iptables counters + real-time snapshots + historical CSV

# Color codes (from common.sh)
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
BLUE='\033[0;34m'
NC='\033[0m' # No Color

STATS_DIR="${STATS_DIR:-/run/gotelegram}"
HISTORY_FILE="${HISTORY_FILE:-/opt/gotelegram/stats_history.csv}"
USER_HISTORY_FILE="${USER_HISTORY_FILE:-/opt/gotelegram/user_stats_history.csv}"
SNAPSHOTS_DIR="${SNAPSHOTS_DIR:-$STATS_DIR/snapshots}"
CURRENT_SNAPSHOT="${CURRENT_SNAPSHOT:-$STATS_DIR/stats_current.json}"
CONFIG_FILE="${CONFIG_FILE:-/opt/gotelegram/config.json}"
TELEMT_CONFIG_FILE="${TELEMT_CONFIG_FILE:-/etc/telemt/config.toml}"
STATS_RETENTION_DAYS="${STATS_RETENTION_DAYS:-365}"
STATS_MINUTE_RETENTION_DAYS="${STATS_MINUTE_RETENTION_DAYS:-31}"
STATS_CLEANUP_INTERVAL="${STATS_CLEANUP_INTERVAL:-3600}"
STATS_CLEANUP_STAMP="${STATS_CLEANUP_STAMP:-$STATS_DIR/last_history_cleanup}"
USER_STATS_COLLECT_STAMP="${USER_STATS_COLLECT_STAMP:-$STATS_DIR/last_user_stats_minute}"

# Кэш конфигурации/портов по mtime+size в памяти процесса демона (исключает jq/grep на каждом 1с тике)
_STATS_STAT_MODE=""
_STATS_CFG_SIG=""
_STATS_CFG_CHECK_TS=0
_STATS_CFG_CHECK_FILE=""
_STATS_CFG_ENABLED="true"
_STATS_CFG_PORT="443"
_STATS_TOML_SIG=""
_STATS_TOML_CHECK_TS=0
_STATS_TOML_CHECK_FILE=""
_STATS_TOML_SITE_PORT="8443"
_STATS_SITE_RULE_PORT=""
_STATS_LAST_HIST_FILE=""
_STATS_LAST_HIST_SIG=""
_STATS_LAST_HIST_TS=""
_STATS_HIST_CHECK_TS=0
_STATS_LAST_USER_MIN=""
_STATS_LAST_USERS_TS=0
_STATS_LAST_USERS_FILE=""
_STATS_NEXT_GUARD_TS=0
_STATS_LAST_SNAP_FILE=""
_STATS_LAST_SNAP_KEY=""
_STATS_LAST_SNAP_TS=0
_STATS_USERS_BATCH_UNSUPPORTED=0

_stats_file_sig_into() {
    local __var="$1" __f="$2" __v=""
    if [ ! -f "$__f" ]; then
        printf -v "$__var" '%s' "missing"
        return 0
    fi
    if [ "${_STATS_STAT_MODE:-}" = "gnu" ]; then
        __v=$(stat -c '%i:%Y:%s' "$__f" 2>/dev/null) || __v="present"
    elif [ "${_STATS_STAT_MODE:-}" = "bsd" ]; then
        __v=$(stat -f '%i:%m:%z' "$__f" 2>/dev/null) || __v="present"
    else
        if __v=$(stat -c '%i:%Y:%s' "$__f" 2>/dev/null); then
            _STATS_STAT_MODE="gnu"
        elif __v=$(stat -f '%i:%m:%z' "$__f" 2>/dev/null); then
            _STATS_STAT_MODE="bsd"
        else
            __v="present"
        fi
    fi
    printf -v "$__var" '%s' "${__v:-present}"
}

_stats_file_sig() {
    local _sig=""
    _stats_file_sig_into _sig "$1"
    printf '%s\n' "$_sig"
}

_stats_refresh_cfg_cache() {
    local now="${1:-0}" ttl="${2:-0}"
    local _chk_ts="${_STATS_CFG_CHECK_TS:-0}"
    if (( ttl > 0 )) && [ "${_STATS_CFG_CHECK_FILE:-}" = "$CONFIG_FILE" ] && [ -n "${_STATS_CFG_SIG:-}" ] \
       && (( now >= _chk_ts && now - _chk_ts < ttl )); then
        return 0
    fi
    _STATS_CFG_CHECK_FILE="$CONFIG_FILE"
    (( now > 0 )) && _STATS_CFG_CHECK_TS="$now"
    local _fsig="" sig=""
    _stats_file_sig_into _fsig "$CONFIG_FILE"
    sig="${CONFIG_FILE}:${_fsig}"
    [ "$sig" = "${_STATS_CFG_SIG:-}" ] && return 0
    _STATS_CFG_SIG="$sig"
    _STATS_CFG_ENABLED="true"
    _STATS_CFG_PORT="443"
    if [[ -f "$CONFIG_FILE" ]] && command -v jq &>/dev/null; then
        local _en _pt
        IFS=$'\t' read -r _en _pt < <(
            jq -r '[
                (if has("stats_enabled") then (.stats_enabled|tostring) else "true" end),
                ((.port // 443)|tostring)
            ] | @tsv' "$CONFIG_FILE" 2>/dev/null || printf 'true\t443\n'
        )
        case "$_en" in ""|null) _en="true" ;; esac
        _STATS_CFG_ENABLED="$_en"
        if [[ "$_pt" =~ ^[0-9]+$ ]] && (( _pt >= 1 && _pt <= 65535 )); then
            _STATS_CFG_PORT="$_pt"
        fi
    fi
}

# Порт прокси берём из config.json: установщик позволяет выбрать нестандартный
# порт, а правило, прибитое к 443, на нём не поймает ни байта — статистика нулевая.
_stats_proxy_port() {
    _stats_refresh_cfg_cache
    echo "${_STATS_CFG_PORT:-443}"
}

# Уважаем осознанно выключенный подсчёт: без этой проверки вход в меню
# «Статистика» и каждый старт коллектора возвращают правила вопреки настройке.
stats_is_enabled() {
    _stats_refresh_cfg_cache "${1:-0}" "${2:-0}"
    [[ "${_STATS_CFG_ENABLED:-true}" != "false" ]]
}

# Удаляем только свои файлы: в $STATS_DIR лежат ОБЩИЕ локи admin-users.lock и
# admin-config.lock, снос каталога снимает взаимное исключение SSH/бота/панели.
_stats_purge_own_runtime() {
    rm -rf "$SNAPSHOTS_DIR" 2>/dev/null
    rm -f "$CURRENT_SNAPSHOT" "$STATS_CLEANUP_STAMP" "${STATS_CLEANUP_STAMP}.users" "$USER_STATS_COLLECT_STAMP" 2>/dev/null
    _STATS_LAST_SNAP_FILE=""
    _STATS_LAST_SNAP_KEY=""
    _STATS_LAST_SNAP_TS=0
}

# Initialize stats infrastructure
# Порт, на котором сейчас живёт сайт: 8444 при собранном WEB, иначе 8443.
_stats_refresh_toml_cache() {
    local now="${1:-0}" ttl="${2:-0}"
    local c="${TELEMT_CONFIG:-${TELEMT_CONFIG_FILE:-/etc/telemt/config.toml}}"
    local _chk_ts="${_STATS_TOML_CHECK_TS:-0}"
    if (( ttl > 0 )) && [ "${_STATS_TOML_CHECK_FILE:-}" = "$c" ] && [ -n "${_STATS_TOML_SIG:-}" ] \
       && (( now >= _chk_ts && now - _chk_ts < ttl )); then
        return 0
    fi
    _STATS_TOML_CHECK_FILE="$c"
    (( now > 0 )) && _STATS_TOML_CHECK_TS="$now"
    local _fsig="" sig=""
    _stats_file_sig_into _fsig "$c"
    sig="${c}:${_fsig}"
    if [ "$sig" != "${_STATS_TOML_SIG:-}" ]; then
        _STATS_TOML_SIG="$sig"
        # WEB на основном домене: сайт — это decoy на 8444. WEB на отдельном имени
        # (главный listener ждёт PROXY-заголовок от nginx stream): сайт основного
        # домена снова на 8443, а WEB-туннель — на своём порту и сайтом не считается.
        if [ -f "$c" ] && awk '
            /^transport = "web"/ { web=1 }
            /^proxy_protocol = true/ { pp=1 }
            END { exit !(web && !pp) }
        ' "$c" 2>/dev/null; then
            _STATS_TOML_SITE_PORT="8444"
        else
            _STATS_TOML_SITE_PORT="8443"
        fi
    fi
}

_stats_site_port() {
    _stats_refresh_toml_cache
    echo "${_STATS_TOML_SITE_PORT:-8443}"
}

# Правило учёта сайта на loopback — ровно одно и на текущем порту. Вызывается и
# при старте, и на каждом тике: включение/выключение WEB меняет порт сайта, и
# коллектор не должен ждать рестарта, чтобы перестать считать туннель сайтом.
_stats_ensure_site_rule() {
    local site_port="$1" stale
    while read -r stale; do
        [[ -n "$stale" && "$stale" != "$site_port" ]] || continue
        iptables -D GOTELEGRAM_STATS -i lo -p tcp --dport "$stale" 2>/dev/null
    done < <(iptables -S GOTELEGRAM_STATS 2>/dev/null | awk '/^-A GOTELEGRAM_STATS/ && /-i lo/ && /--dport/ {print $NF}')
    if ! iptables -C GOTELEGRAM_STATS -i lo -p tcp --dport "$site_port" 2>/dev/null; then
        iptables -A GOTELEGRAM_STATS -i lo -p tcp --dport "$site_port" 2>/dev/null
    fi
}

stats_init() {
    # Подсчёт выключен пользователем — не воссоздаём цепочку и правила.
    stats_is_enabled || return 0

    if ! command -v iptables &>/dev/null; then
        log_warning "iptables не найден: установите пакет iptables или запустите установку зависимостей"
        return 1
    fi

    # Create runtime directory (and remove any legacy snapshots backlog from tmpfs)
    mkdir -p "$STATS_DIR" 2>/dev/null
    chmod 755 "$STATS_DIR" 2>/dev/null
    [ -d "$SNAPSHOTS_DIR" ] && rm -rf "$SNAPSHOTS_DIR" 2>/dev/null || true

    # Create iptables chain if not exists
    if ! iptables -L GOTELEGRAM_STATS -n >/dev/null 2>&1; then
        iptables -N GOTELEGRAM_STATS 2>/dev/null
    fi

    # Add chain to INPUT if not already present
    if ! iptables -C INPUT -j GOTELEGRAM_STATS 2>/dev/null; then
        iptables -I INPUT -j GOTELEGRAM_STATS 2>/dev/null
    fi

    # Add rule for proxy traffic (порт из config.json, TCP)
    local proxy_port stale_port
    _stats_refresh_cfg_cache
    proxy_port="${_STATS_CFG_PORT:-443}"

    # После смены порта правило на старом порту продолжает висеть и путает разбор
    # счётчиков — снимаем чужие порты до того, как добавим текущий.
    while read -r stale_port; do
        [[ -n "$stale_port" ]] || continue
        [[ "$stale_port" == "$proxy_port" ]] && continue
        iptables -D GOTELEGRAM_STATS -p tcp --dport "$stale_port" 2>/dev/null
    done < <(iptables -S GOTELEGRAM_STATS 2>/dev/null | awk '/^-A GOTELEGRAM_STATS/ && /--dport/ && !/-i lo/ {print $NF}')

    if ! iptables -C GOTELEGRAM_STATS -p tcp --dport "$proxy_port" 2>/dev/null; then
        iptables -A GOTELEGRAM_STATS -p tcp --dport "$proxy_port" 2>/dev/null
    fi

    # Правило учёта сайта (loopback, порт зависит от WEB)
    _stats_refresh_toml_cache
    _stats_ensure_site_rule "${_STATS_TOML_SITE_PORT:-8443}"
    _STATS_SITE_RULE_PORT="${_STATS_TOML_SITE_PORT:-8443}"

    # Initialize CSV header if file doesn't exist
    mkdir -p "$(dirname "$HISTORY_FILE")" "$(dirname "$USER_HISTORY_FILE")" 2>/dev/null || true
    if [[ ! -f "$HISTORY_FILE" ]]; then
        echo "epoch,proxy_bytes,site_bytes" > "$HISTORY_FILE" 2>/dev/null
    fi
    if [[ ! -f "$USER_HISTORY_FILE" ]]; then
        echo "epoch,user,total_octets,current_connections,active_unique_ips,recent_unique_ips" > "$USER_HISTORY_FILE" 2>/dev/null
    fi

    # Write initial snapshot
    stats_collect
}

_stats_write_current_json() {
    local json="$1" key="${2:-}" ts="${3:-0}"
    local _last_ts="${_STATS_LAST_SNAP_TS:-0}"
    if [ -n "$key" ] && [ "$CURRENT_SNAPSHOT" = "${_STATS_LAST_SNAP_FILE:-}" ] \
       && [ "$key" = "${_STATS_LAST_SNAP_KEY:-}" ] && [ -f "$CURRENT_SNAPSHOT" ] \
       && (( ts >= _last_ts && ts - _last_ts < 5 )); then
        return 0
    fi
    [ -d "$STATS_DIR" ] || mkdir -p "$STATS_DIR" 2>/dev/null || true
    local tmp="${CURRENT_SNAPSHOT}.tmp.${BASHPID:-$$}"
    if [ -L "$tmp" ] || [ -e "$tmp" ]; then
        rm -f "$tmp" 2>/dev/null || true
    fi
    if ( umask 022; set -C; printf '%s\n' "$json" > "$tmp" ) 2>/dev/null \
       && mv -f "$tmp" "$CURRENT_SNAPSHOT" 2>/dev/null; then
        _STATS_LAST_SNAP_FILE="$CURRENT_SNAPSHOT"
        _STATS_LAST_SNAP_KEY="$key"
        _STATS_LAST_SNAP_TS="$ts"
        return 0
    fi
    rm -f "$tmp" 2>/dev/null || true
    [ -L "$CURRENT_SNAPSHOT" ] && rm -f "$CURRENT_SNAPSHOT" 2>/dev/null || true
    ( umask 022; printf '%s\n' "$json" > "$CURRENT_SNAPSHOT" ) 2>/dev/null || true
    _STATS_LAST_SNAP_FILE="$CURRENT_SNAPSHOT"
    _STATS_LAST_SNAP_KEY="$key"
    _STATS_LAST_SNAP_TS="$ts"
}

# Collect current traffic statistics from iptables
stats_collect() {
    local ts=""
    printf -v ts '%(%s)T' -1 2>/dev/null || ts=""
    [[ "$ts" =~ ^[0-9]+$ ]] || ts=$(date +%s)

    # Сторож запасного входа по SSH — раньше проверки stats_is_enabled: он про
    # доступ к серверу, а не про статистику, и выключенный сбор не должен
    # оставлять администратора без присмотра за запасными адресами.
    local _guard_step=30
    if [[ "${EDGEIPS_SSH_INTERVAL:-}" =~ ^[0-9]+$ ]] && (( EDGEIPS_SSH_INTERVAL < _guard_step )); then
        _guard_step="$EDGEIPS_SSH_INTERVAL"
    fi
    local _next_guard="${_STATS_NEXT_GUARD_TS:-0}"
    if (( ts >= _next_guard || _next_guard - ts > _guard_step )); then
        _STATS_NEXT_GUARD_TS=$(( ts + _guard_step ))
        type edgeips_ssh_guard >/dev/null 2>&1 && edgeips_ssh_guard 0 "$ts" >/dev/null 2>&1 || true
    fi

    # Удаляем устаревший каталог $SNAPSHOTS_DIR, если остался после старой версии
    [ -d "$SNAPSHOTS_DIR" ] && rm -rf "$SNAPSHOTS_DIR" 2>/dev/null || true

    # Подсчёт выключен пользователем — тик коллектора не должен его «оживлять».
    stats_is_enabled "$ts" 5 || return 0

    local proxy_bytes=0 proxy_pkts=0 site_bytes=0 site_pkts=0
    local proxy_port="${_STATS_CFG_PORT:-443}" site_port
    _stats_refresh_toml_cache "$ts" 5
    site_port="${_STATS_TOML_SITE_PORT:-8443}"

    if ! command -v iptables &>/dev/null; then
        _stats_write_current_json "{\"ts\":$ts,\"proxy_bytes\":0,\"proxy_pkts\":0,\"site_bytes\":0,\"site_pkts\":0,\"error\":\"iptables_missing\"}" "iptables_missing" "$ts"
        return 1
    fi

    # Parse iptables output in a single awk pass (anchored dpt:port prevents 443 vs 4430 collision)
    local has_site_rule=0
    read -r proxy_pkts proxy_bytes site_pkts site_bytes has_site_rule < <(
        iptables -L GOTELEGRAM_STATS -v -n -x 2>/dev/null | awk -v pp="$proxy_port" -v sp="$site_port" '
            BEGIN {
                pp_re = "dpt:" pp "([[:space:]]|$)"
                sp_re = "dpt:" sp "([[:space:]]|$)"
            }
            !got_p && $0 ~ pp_re && $0 !~ /[[:space:]]lo[[:space:]]/ && $6 != "lo" {
                p_pkts = $1 + 0; p_bytes = $2 + 0; got_p = 1
            }
            !got_s && $0 ~ sp_re && ($0 ~ /[[:space:]]lo[[:space:]]/ || $6 == "lo") {
                s_pkts = $1 + 0; s_bytes = $2 + 0; got_s = 1
            }
            END { printf "%d %d %d %d %d\n", p_pkts+0, p_bytes+0, s_pkts+0, s_bytes+0, got_s+0 }
        '
    )

    # Переключение WEB меняет порт сайта (или правило могло пропасть) — синхронизируем только при изменении/отсутствии
    if [ "$site_port" != "${_STATS_SITE_RULE_PORT:-}" ] || [ "${has_site_rule:-0}" != "1" ]; then
        _stats_ensure_site_rule "$site_port"
        _STATS_SITE_RULE_PORT="$site_port"
    fi

    # Default to 0 if not found
    proxy_bytes=${proxy_bytes:-0}
    proxy_pkts=${proxy_pkts:-0}
    site_bytes=${site_bytes:-0}
    site_pkts=${site_pkts:-0}

    # Write current snapshot atomically (no snap_*.json backlog in tmpfs)
    _stats_write_current_json \
        "{\"ts\":$ts,\"proxy_bytes\":$proxy_bytes,\"proxy_pkts\":$proxy_pkts,\"site_bytes\":$site_bytes,\"site_pkts\":$site_pkts}" \
        "${proxy_bytes}:${proxy_pkts}:${site_bytes}:${site_pkts}" "$ts"

    # Append to history CSV (once per minute; cache last_ts in memory instead of scanning 1-year CSV every second)
    if [[ ! -f "$HISTORY_FILE" ]]; then
        local _hdir="${HISTORY_FILE%/*}"
        [ "$_hdir" != "$HISTORY_FILE" ] && [ ! -d "$_hdir" ] && mkdir -p "$_hdir" 2>/dev/null
        echo "epoch,proxy_bytes,site_bytes" > "$HISTORY_FILE" 2>/dev/null
        _STATS_LAST_HIST_FILE="$HISTORY_FILE"
        _stats_file_sig_into _STATS_LAST_HIST_SIG "$HISTORY_FILE"
        _STATS_LAST_HIST_TS=0
        _STATS_HIST_CHECK_TS="$ts"
    fi

    if [[ -f "$HISTORY_FILE" ]]; then
        local last_ts="${_STATS_LAST_HIST_TS:-0}" current_minute=$((ts - (ts % 60))) hist_sig=""
        local _hchk="${_STATS_HIST_CHECK_TS:-0}" _need_hist_check=0
        if [ "${_STATS_LAST_HIST_FILE:-}" != "$HISTORY_FILE" ] || [ -z "${_STATS_LAST_HIST_TS:-}" ] \
           || (( last_ts == 0 || current_minute - last_ts >= 60 )) \
           || (( ts < _hchk || ts - _hchk >= 10 )); then
            _need_hist_check=1
        fi
        if [ "$_need_hist_check" = "1" ]; then
            _stats_file_sig_into hist_sig "$HISTORY_FILE"
            _STATS_HIST_CHECK_TS="$ts"
            if [ "${_STATS_LAST_HIST_FILE:-}" != "$HISTORY_FILE" ] || [ "${_STATS_LAST_HIST_SIG:-}" != "$hist_sig" ] || [ -z "${_STATS_LAST_HIST_TS:-}" ]; then
                last_ts=$(tail -n 5 "$HISTORY_FILE" 2>/dev/null | awk -F, '$1 ~ /^[0-9]+$/ { last = $1 } END { print last + 0 }')
                _STATS_LAST_HIST_FILE="$HISTORY_FILE"
                _STATS_LAST_HIST_SIG="$hist_sig"
                _STATS_LAST_HIST_TS="${last_ts:-0}"
            fi
        fi
        last_ts="${_STATS_LAST_HIST_TS:-0}"

        if [[ "$last_ts" -eq 0 ]] || [[ $((current_minute - last_ts)) -ge 60 ]]; then
            echo "$current_minute,$proxy_bytes,$site_bytes" >> "$HISTORY_FILE" 2>/dev/null
            _STATS_LAST_HIST_TS="$current_minute"

            # Cleanup/compact history at most once per hour.
            stats_cleanup_history
            _stats_file_sig_into _STATS_LAST_HIST_SIG "$HISTORY_FILE"
            _STATS_HIST_CHECK_TS="$ts"
        fi
    fi

    stats_collect_users "$ts"

    # Учёт по адресам сервера. Вызывается каждый тик, но снимает не чаще
    # EDGEIPS_INTERVAL — модуль отсекает лишние вызовы сам. Отдельный юнит ради
    # этого заводить незачем, а писать раз в секунду нельзя.
    type edgeips_sample >/dev/null 2>&1 && edgeips_sample 0 "$ts" >/dev/null 2>&1 || true
}

# Print active telemt usernames from [access.users]. Usernames are restricted by
# goTelegram to A-Z/a-z/0-9/_.- so they are safe in URLs and CSV fields.
stats_active_users() {
    [[ -f "$TELEMT_CONFIG_FILE" ]] || return 0
    awk '
        /^\[access\.users\]$/ { in_users=1; next }
        in_users && /^\[/ { exit }
        in_users && /^[[:space:]]*#/ { next }
        in_users && /=/ {
            key=$1
            gsub(/^[[:space:]]+|[[:space:]]+$/, "", key)
            gsub(/^"|"$/, "", key)
            if (key ~ /^[A-Za-z0-9_.-]{1,48}$/) print key
        }
    ' "$TELEMT_CONFIG_FILE" 2>/dev/null
}

stats_collect_users() {
    local ts="${1:-}"
    if [ -z "$ts" ]; then
        printf -v ts '%(%s)T' -1 2>/dev/null || ts=""
        [[ "$ts" =~ ^[0-9]+$ ]] || ts=$(date +%s)
    fi
    local current_minute=$((ts - (ts % 60)))
    local _lu_ts="${_STATS_LAST_USERS_TS:-0}"

    if [ "${_STATS_LAST_USERS_FILE:-}" = "$USER_HISTORY_FILE" ] \
       && [ "${_STATS_LAST_USER_MIN:-}" = "$current_minute" ] \
       && (( ts >= _lu_ts )); then
        return 0
    fi

    local _udir="${USER_HISTORY_FILE%/*}"
    [ "$_udir" != "$USER_HISTORY_FILE" ] && [ ! -d "$_udir" ] && mkdir -p "$_udir" 2>/dev/null
    if [[ ! -f "$USER_HISTORY_FILE" ]]; then
        echo "epoch,user,total_octets,current_connections,active_unique_ips,recent_unique_ips" > "$USER_HISTORY_FILE" 2>/dev/null
    fi

    if ! command -v curl &>/dev/null || ! command -v jq &>/dev/null; then
        _STATS_LAST_USER_MIN="$current_minute"
        _STATS_LAST_USERS_FILE="$USER_HISTORY_FILE"
        _STATS_LAST_USERS_TS="$ts"
        return 0
    fi

    local _stamp_min=""
    if [[ -r "$USER_STATS_COLLECT_STAMP" ]]; then
        IFS= read -r _stamp_min < "$USER_STATS_COLLECT_STAMP" 2>/dev/null || _stamp_min=""
    fi
    if [[ "$_stamp_min" == "$current_minute" ]]; then
        _STATS_LAST_USER_MIN="$current_minute"
        _STATS_LAST_USERS_FILE="$USER_HISTORY_FILE"
        _STATS_LAST_USERS_TS="$ts"
        return 0
    fi

    local -A seen=()
    local -a need_users=()
    local user payload total conns active_ips recent_ips batch_done=0
    while IFS= read -r user; do
        [[ -n "$user" ]] && seen["$user"]=1
    done < <(awk -F, -v ts="$current_minute" '$1 == ts { print $2 }' "$USER_HISTORY_FILE" 2>/dev/null || true)

    while IFS= read -r user; do
        [[ -n "$user" ]] || continue
        [[ -n "${seen[$user]:-}" ]] && continue
        need_users+=("$user")
    done < <(stats_active_users)

    # Batch GET /v1/users when >=2 users need sampling: 1 curl + 1 jq instead of 5*U forks/min.
    if (( ${#need_users[@]} >= 2 )) && [ "${_STATS_USERS_BATCH_UNSUPPORTED:-0}" != "1" ]; then
        local batch_payload need_str batch_rows=""
        batch_payload=$(curl -sS --max-time 3 "http://127.0.0.1:9091/v1/users" 2>/dev/null || true)
        if [[ -z "$batch_payload" ]]; then
            batch_done=1
        else
            need_str=$(printf '%s\n' "${need_users[@]}")
            if batch_rows=$(printf '%s' "$batch_payload" | jq -r --arg users "$need_str" '
                (if type == "object" and .ok == false then error("unsupported")
                 elif type == "array" then
                     reduce .[] as $e ({}; if ($e|type) == "object" then (($e.username // $e.name // $e.user // "")|tostring) as $u | if $u != "" then .[$u] = $e else . end else . end)
                 elif type == "object" and (.data | type) == "array" then
                     reduce .data[] as $e ({}; if ($e|type) == "object" then (($e.username // $e.name // $e.user // "")|tostring) as $u | if $u != "" then .[$u] = $e else . end else . end)
                 elif type == "object" and (.data | type) == "object" and ((.data | to_entries | length) == 0 or ((.data | to_entries[0].value | type) == "object")) then
                     .data
                 else error("not_batch") end) as $map
                | "__BATCH_OK__",
                  (
                    ($users | split("\n")[]) as $u
                    | select($u != "" and ($map | has($u)))
                    | $map[$u] as $v
                    | [
                        $u,
                        (($v.total_octets // 0) | tostring),
                        (($v.current_connections // 0) | tostring),
                        (($v.active_unique_ips // 0) | tostring),
                        (($v.recent_unique_ips // 0) | tostring)
                      ] | @tsv
                  )
            ' 2>/dev/null) && [[ "$batch_rows" == "__BATCH_OK__"* ]]; then
                batch_done=1
                while IFS=$'\t' read -r user total conns active_ips recent_ips; do
                    [[ -n "$user" && "$user" != "__BATCH_OK__" ]] || continue
                    [[ "$total" =~ ^[0-9]+$ ]] || total=0
                    [[ "$conns" =~ ^[0-9]+$ ]] || conns=0
                    [[ "$active_ips" =~ ^[0-9]+$ ]] || active_ips=0
                    [[ "$recent_ips" =~ ^[0-9]+$ ]] || recent_ips=0
                    echo "$current_minute,$user,$total,$conns,$active_ips,$recent_ips" >> "$USER_HISTORY_FILE" 2>/dev/null
                done <<< "$batch_rows"
            else
                _STATS_USERS_BATCH_UNSUPPORTED=1
            fi
        fi
    fi

    if [ "$batch_done" != "1" ]; then
        for user in ${need_users[@]+"${need_users[@]}"}; do
            payload=$(curl -sS --max-time 2 "http://127.0.0.1:9091/v1/users/${user}" 2>/dev/null || true)
            [[ -n "$payload" ]] || continue
            total=0; conns=0; active_ips=0; recent_ips=0
            IFS=$'\t' read -r total conns active_ips recent_ips < <(
                printf '%s' "$payload" | jq -r '[
                    (.data.total_octets // .total_octets // 0),
                    (.data.current_connections // .current_connections // 0),
                    (.data.active_unique_ips // .active_unique_ips // 0),
                    (.data.recent_unique_ips // .recent_unique_ips // 0)
                ] | @tsv' 2>/dev/null || printf '0\t0\t0\t0\n'
            )
            [[ "$total" =~ ^[0-9]+$ ]] || total=0
            [[ "$conns" =~ ^[0-9]+$ ]] || conns=0
            [[ "$active_ips" =~ ^[0-9]+$ ]] || active_ips=0
            [[ "$recent_ips" =~ ^[0-9]+$ ]] || recent_ips=0
            echo "$current_minute,$user,$total,$conns,$active_ips,$recent_ips" >> "$USER_HISTORY_FILE" 2>/dev/null
        done
    fi

    echo "$current_minute" > "$USER_STATS_COLLECT_STAMP" 2>/dev/null || true
    _STATS_LAST_USER_MIN="$current_minute"
    _STATS_LAST_USERS_FILE="$USER_HISTORY_FILE"
    _STATS_LAST_USERS_TS="$ts"
    stats_cleanup_user_history
}

# Read current snapshot as JSON
stats_read_current() {
    if [[ -f "$CURRENT_SNAPSHOT" ]]; then
        cat "$CURRENT_SNAPSHOT"
    else
        echo "{}"
    fi
}

# Extract value from JSON (fallback if jq not available)
json_get() {
    local json="$1"
    local key="$2"

    if command -v jq &>/dev/null; then
        echo "$json" | jq -r ".${key}" 2>/dev/null || echo "0"
    else
        echo "$json" | grep -o "\"$key\":[^,}]*" | cut -d: -f2 | tr -d ' "' || echo "0"
    fi
}

# Convert bytes to human-readable format
format_bytes() {
    local bytes=$1

    if (( bytes < 1024 )); then
        printf "%.0f B" "$bytes"
    elif (( bytes < 1024 * 1024 )); then
        printf "%.1f KB" "$(echo "scale=1; $bytes / 1024" | bc 2>/dev/null || echo "$((bytes / 1024))")"
    elif (( bytes < 1024 * 1024 * 1024 )); then
        printf "%.1f MB" "$(echo "scale=1; $bytes / 1024 / 1024" | bc 2>/dev/null || echo "$((bytes / 1024 / 1024))")"
    elif (( bytes < 1024 * 1024 * 1024 * 1024 )); then
        printf "%.1f GB" "$(echo "scale=1; $bytes / 1024 / 1024 / 1024" | bc 2>/dev/null || echo "$((bytes / 1024 / 1024 / 1024))")"
    else
        printf "%.1f TB" "$(echo "scale=1; $bytes / 1024 / 1024 / 1024 / 1024" | bc 2>/dev/null || echo "$((bytes / 1024 / 1024 / 1024 / 1024))")"
    fi
}

# Convert bytes/sec to human-readable rate
format_rate() {
    local bytes_per_sec=$1

    if (( bytes_per_sec < 1024 )); then
        printf "%.0f B/s" "$bytes_per_sec"
    elif (( bytes_per_sec < 1024 * 1024 )); then
        printf "%.1f KB/s" "$(echo "scale=1; $bytes_per_sec / 1024" | bc 2>/dev/null || echo "$((bytes_per_sec / 1024))")"
    elif (( bytes_per_sec < 1024 * 1024 * 1024 )); then
        printf "%.1f MB/s" "$(echo "scale=1; $bytes_per_sec / 1024 / 1024" | bc 2>/dev/null || echo "$((bytes_per_sec / 1024 / 1024))")"
    else
        printf "%.1f GB/s" "$(echo "scale=1; $bytes_per_sec / 1024 / 1024 / 1024" | bc 2>/dev/null || echo "$((bytes_per_sec / 1024 / 1024 / 1024))")"
    fi
}

# Safely convert value to integer (returns 0 for empty/non-numeric)
_to_int() {
    local val="${1:-0}"
    # Strip non-numeric chars, default to 0
    val="${val//[^0-9]/}"
    echo "${val:-0}"
}

# Calculate diff safely (never negative, never crashes on empty)
_safe_diff() {
    local a=$(_to_int "$1")
    local b=$(_to_int "$2")
    local d=$((a - b))
    (( d < 0 )) && d=0
    echo "$d"
}

# Calculate traffic rates and totals from history (all 7 periods in 1 awk pass, 0 bc forks)
stats_calculate_rates() {
    local traffic_type="$1"  # "proxy" or "site"
    local col_idx=2  # proxy_bytes is column 2
    [[ "$traffic_type" == "site" ]] && col_idx=3

    local now=""
    printf -v now '%(%s)T' -1 2>/dev/null || now=""
    [[ "$now" =~ ^[0-9]+$ ]] || now=$(date +%s)

    if [[ ! -f "$HISTORY_FILE" ]]; then
        echo "0 B|0 B/s|0 B|0 B/s|0 B|0 B/s|0 B|0 B/s|0 B|0 B/s|0 B|0 B/s|0 B|0 B/s"
        return 0
    fi

    awk -F, -v now="$now" -v col="$col_idx" '
        function fmt_bytes(b) {
            if (b < 1024)                    return sprintf("%.0f B", b)
            if (b < 1048576)                 return sprintf("%.1f KB", b / 1024)
            if (b < 1073741824)              return sprintf("%.1f MB", b / 1048576)
            if (b < 1099511627776)           return sprintf("%.1f GB", b / 1073741824)
            return sprintf("%.1f TB", b / 1099511627776)
        }
        function fmt_rate(r) {
            if (r < 1024)                    return sprintf("%.0f B/s", r)
            if (r < 1048576)                 return sprintf("%.1f KB/s", r / 1024)
            if (r < 1073741824)              return sprintf("%.1f MB/s", r / 1048576)
            return sprintf("%.1f GB/s", r / 1073741824)
        }
        BEGIN {
            n = split("60 300 3600 86400 604800 2592000 31536000", secs, " ")
            for (i = 1; i <= n; i++) {
                cutoff[i] = now - secs[i]
                tot[i] = 0
            }
        }
        $1 !~ /^[0-9]+$/ { next }
        {
            ts = $1 + 0
            cur = $col + 0
            if (started) { d = cur - prev; if (d < 0) d = cur } else { d = cur }
            for (i = 1; i <= n; i++) {
                if (ts > cutoff[i]) tot[i] += d
            }
            prev = cur; started = 1
        }
        END {
            out = ""
            for (i = 1; i <= n; i++) {
                r = (secs[i] > 0) ? int(tot[i] / secs[i]) : 0
                seg = fmt_bytes(tot[i]) "|" fmt_rate(r)
                out = (out == "") ? seg : (out "|" seg)
            }
            print out
        }
    ' "$HISTORY_FILE" 2>/dev/null || echo "0 B|0 B/s|0 B|0 B/s|0 B|0 B/s|0 B|0 B/s|0 B|0 B/s|0 B|0 B/s|0 B|0 B/s"
}

# Перевод с запасным текстом: t() при отсутствующем ключе печатает само имя
# ключа, а экран статистики не должен ломаться на старом языковом файле.
_stats_t() {
    local key="$1" fallback="$2" val=""
    if type t &>/dev/null; then
        val=$(t "$key" 2>/dev/null)
        [[ -n "$val" && "$val" != "$key" ]] && { echo "$val"; return 0; }
    fi
    echo "$fallback"
}

# printf добивает поля по БАЙТАМ, а кириллица в UTF-8 — два байта на символ:
# без добора по символам колонки таблицы разъезжаются на русских подписях.
_stats_pad_var() {
    local __name="$1" __width="$2" __value="${!1}" __gap
    __gap=$(( __width - ${#__value} ))
    (( __gap > 0 )) && printf -v "$__name" '%s%*s' "$__value" "$__gap" ""
    return 0
}

# Main display function for traffic statistics
show_traffic_stats() {
    # Ctrl-C убивает скрипт мимо trap RETURN вызывающего и оставляет терминал со
    # скрытым курсором (tput civis) — возвращаем курсор перед смертью процесса,
    # а по обычному выходу восстанавливаем прежний обработчик INT вызывающего.
    local _prev_int_trap
    _prev_int_trap=$(trap -p INT)
    trap 'tput cnorm 2>/dev/null; trap - INT; kill -INT $$' INT

    # Ensure stats are collected
    stats_collect

    # Get current counters
    local current_json=$(stats_read_current)
    local proxy_pkts=$(json_get "$current_json" "proxy_pkts")
    local site_pkts=$(json_get "$current_json" "site_pkts")
    # jq на пустом снимке отдаёт строку "null", и printf "%d" ниже валился
    # ошибкой bash прямо на экран — ровно после выключения сбора статистики.
    [[ "$proxy_pkts" =~ ^[0-9]+$ ]] || proxy_pkts=0
    [[ "$site_pkts" =~ ^[0-9]+$ ]] || site_pkts=0

    # Calculate rates for proxy
    local proxy_rates=$(stats_calculate_rates "proxy")
    IFS='|' read -r p1m p1mr p5m p5mr p60m p60mr p1d p1dr p7d p7dr p30d p30dr p365d p365dr <<< "$proxy_rates"

    # Calculate rates for site
    local site_rates=$(stats_calculate_rates "site")
    IFS='|' read -r s1m s1mr s5m s5mr s60m s60mr s1d s1dr s7d s7dr s30d s30dr s365d s365dr <<< "$site_rates"

    # Подписи экрана — через i18n: раньше таблица была жёстко русской и
    # игнорировала выбранный язык. Порт в заголовке тоже берём фактический.
    local proxy_port
    proxy_port=$(_stats_proxy_port)
    local hdr_proxy hdr_site c_period c_in c_rate c_pkts
    hdr_proxy=$(printf "$(_stats_t stats_hdr_proxy 'Proxy (telemt, порт %s):')" "$proxy_port")
    hdr_site=$(printf "$(_stats_t stats_hdr_site 'Сайт (nginx, порт %s):')" "$(_stats_site_port)")
    c_period=$(_stats_t stats_col_period "Период")
    c_in=$(_stats_t stats_col_in "Входящий")
    c_rate=$(_stats_t stats_col_rate "Скорость")
    c_pkts=$(_stats_t stats_packets "Пакетов")
    local l1m l5m l60m l1d l7d l30d l365d lbl
    l1m=$(_stats_t stats_period_1m "1 мин")
    l5m=$(_stats_t stats_period_5m "5 мин")
    l60m=$(_stats_t stats_period_60m "60 мин")
    l1d=$(_stats_t stats_period_1d "1 день")
    l7d=$(_stats_t stats_period_7d "7 дней")
    l30d=$(_stats_t stats_period_30d "30 дней")
    l365d=$(_stats_t stats_period_365d "365 дней")
    _stats_pad_var c_period 10
    _stats_pad_var c_in 14
    for lbl in l1m l5m l60m l1d l7d l30d l365d; do
        _stats_pad_var "$lbl" 9
    done

    # Display proxy stats
    {
        echo ""
        echo -e "${BLUE}  ${hdr_proxy}${NC}"
        echo -e "${BLUE}  ─────────────────────────────────────────${NC}"
        printf "${BLUE}  %s │ %s │ %s${NC}\n" "$c_period" "$c_in" "$c_rate"
        echo -e "${BLUE}  ─────────────────────────────────────────${NC}"
        printf "   %-9s │ %14s │ %s\n" "$l1m" "$p1m" "$p1mr"
        printf "   %-9s │ %14s │ %s\n" "$l5m" "$p5m" "$p5mr"
        printf "   %-9s │ %14s │ %s\n" "$l60m" "$p60m" "$p60mr"
        printf "   %-9s │ %14s │ %s\n" "$l1d" "$p1d" "$p1dr"
        printf "   %-9s │ %14s │ %s\n" "$l7d" "$p7d" "$p7dr"
        printf "   %-9s │ %14s │ %s\n" "$l30d" "$p30d" "$p30dr"
        printf "   %-9s │ %14s │ %s\n" "$l365d" "$p365d" "$p365dr"
        echo -e "${BLUE}  ─────────────────────────────────────────${NC}"
        printf "  %s: %d\n\n" "$c_pkts" "$proxy_pkts"

        echo -e "${BLUE}  ${hdr_site}${NC}"
        echo -e "${BLUE}  ─────────────────────────────────────────${NC}"
        printf "${BLUE}  %s │ %s │ %s${NC}\n" "$c_period" "$c_in" "$c_rate"
        echo -e "${BLUE}  ─────────────────────────────────────────${NC}"
        printf "   %-9s │ %14s │ %s\n" "$l1m" "$s1m" "$s1mr"
        printf "   %-9s │ %14s │ %s\n" "$l5m" "$s5m" "$s5mr"
        printf "   %-9s │ %14s │ %s\n" "$l60m" "$s60m" "$s60mr"
        printf "   %-9s │ %14s │ %s\n" "$l1d" "$s1d" "$s1dr"
        printf "   %-9s │ %14s │ %s\n" "$l7d" "$s7d" "$s7dr"
        printf "   %-9s │ %14s │ %s\n" "$l30d" "$s30d" "$s30dr"
        printf "   %-9s │ %14s │ %s\n" "$l365d" "$s365d" "$s365dr"
        echo -e "${BLUE}  ─────────────────────────────────────────${NC}"
        printf "  %s: %d\n" "$c_pkts" "$site_pkts"
        echo ""
    } >&2

    if [ -n "${_prev_int_trap:-}" ]; then
        eval "$_prev_int_trap"
    else
        trap - INT
    fi
}

_stats_positive_int() {
    local value="${1:-0}"
    [[ "$value" =~ ^[0-9]+$ ]] && [[ "$value" -gt 0 ]] && echo "$value" || echo "$2"
}

stats_should_cleanup() {
    local stamp="$1"
    local now="" last=0 interval="${STATS_CLEANUP_INTERVAL:-3600}"
    [ -d "$STATS_DIR" ] || mkdir -p "$STATS_DIR" 2>/dev/null || true
    printf -v now '%(%s)T' -1 2>/dev/null || now=""
    [[ "$now" =~ ^[0-9]+$ ]] || now=$(date +%s)
    [[ "$interval" =~ ^[0-9]+$ && "$interval" -gt 0 ]] || interval=3600
    if [ -r "$stamp" ]; then
        IFS= read -r last < "$stamp" 2>/dev/null || last=0
    fi
    [[ "$last" =~ ^[0-9]+$ ]] || last=0
    if (( now >= last && now - last < interval )); then
        return 1
    fi
    echo "$now" > "$stamp" 2>/dev/null || true
    return 0
}

stats_retention_cutoffs() {
    local now="" retention_days minute_days
    printf -v now '%(%s)T' -1 2>/dev/null || now=""
    [[ "$now" =~ ^[0-9]+$ ]] || now=$(date +%s)
    retention_days=$(_stats_positive_int "$STATS_RETENTION_DAYS" 365)
    minute_days=$(_stats_positive_int "$STATS_MINUTE_RETENTION_DAYS" 31)
    if (( minute_days > retention_days )); then
        minute_days="$retention_days"
    fi
    echo "$((now - retention_days * 86400)) $((now - minute_days * 86400))"
}

# Keep history for at most one year. Recent points stay per-minute; older
# points are compacted to one last cumulative snapshot per hour.
stats_cleanup_history() {
    if [[ ! -f "$HISTORY_FILE" ]]; then
        return 0
    fi

    stats_should_cleanup "$STATS_CLEANUP_STAMP" || return 0

    local retention_cutoff minute_cutoff temp_file dir hdr
    read -r retention_cutoff minute_cutoff <<< "$(stats_retention_cutoffs)"
    dir=$(dirname "$HISTORY_FILE")
    temp_file=$(mktemp -p "$dir" ".stats_hist.XXXXXX" 2>/dev/null || mktemp "$dir/.stats_hist.XXXXXX" 2>/dev/null) || return 1

    hdr=$(head -n 1 "$HISTORY_FILE" 2>/dev/null)
    if [ -z "$hdr" ]; then
        rm -f "$temp_file" 2>/dev/null
        return 1
    fi
    if (
        set -o pipefail
        printf '%s\n' "$hdr"
        awk -F, -v keep="$retention_cutoff" -v minute="$minute_cutoff" '
            BEGIN { OFS="," }
            NR == 1 { next }
            $1 !~ /^[0-9]+$/ { next }
            $1 < keep { next }
            $1 >= minute { print $1, $2, $3; next }
            {
                bucket = int($1 / 3600)
                compact[bucket] = $1 OFS $2 OFS $3
            }
            END {
                for (bucket in compact) print compact[bucket]
            }
        ' "$HISTORY_FILE" | sort -t, -k1,1n
    ) > "$temp_file" 2>/dev/null && [ -s "$temp_file" ]; then
        mv -f "$temp_file" "$HISTORY_FILE" 2>/dev/null || { rm -f "$temp_file" 2>/dev/null; return 1; }
        return 0
    fi
    rm -f "$temp_file" 2>/dev/null
    return 1
}

stats_cleanup_user_history() {
    if [[ ! -f "$USER_HISTORY_FILE" ]]; then
        return 0
    fi

    stats_should_cleanup "${STATS_CLEANUP_STAMP}.users" || return 0

    local retention_cutoff minute_cutoff temp_file dir hdr
    read -r retention_cutoff minute_cutoff <<< "$(stats_retention_cutoffs)"
    dir=$(dirname "$USER_HISTORY_FILE")
    temp_file=$(mktemp -p "$dir" ".user_hist.XXXXXX" 2>/dev/null || mktemp "$dir/.user_hist.XXXXXX" 2>/dev/null) || return 1

    hdr=$(head -n 1 "$USER_HISTORY_FILE" 2>/dev/null)
    if [ -z "$hdr" ]; then
        rm -f "$temp_file" 2>/dev/null
        return 1
    fi
    if (
        set -o pipefail
        printf '%s\n' "$hdr"
        awk -F, -v keep="$retention_cutoff" -v minute="$minute_cutoff" '
            BEGIN { OFS="," }
            NR == 1 { next }
            $1 !~ /^[0-9]+$/ { next }
            $1 < keep { next }
            $1 >= minute { print $1, $2, $3, $4, $5, $6; next }
            {
                bucket = $2 SUBSEP int($1 / 3600)
                compact[bucket] = $1 OFS $2 OFS $3 OFS $4 OFS $5 OFS $6
            }
            END {
                for (bucket in compact) print compact[bucket]
            }
        ' "$USER_HISTORY_FILE" | sort -t, -k1,1n -k2,2
    ) > "$temp_file" 2>/dev/null && [ -s "$temp_file" ]; then
        mv -f "$temp_file" "$USER_HISTORY_FILE" 2>/dev/null || { rm -f "$temp_file" 2>/dev/null; return 1; }
        return 0
    fi
    rm -f "$temp_file" 2>/dev/null
    return 1
}

# Toggle stats collection on/off
toggle_stats() {
    local current_state="false"

    # Read current state from config. Считаем состояние так же, как меню: без
    # ключа подсчёт идёт и показан как «вкл», значит первое нажатие обязано
    # выключать, а не печатать «ВКЛЮЧЕН» на уже включённой статистике.
    stats_is_enabled && current_state="true"

    # Toggle
    if [[ "$current_state" == "true" ]]; then
        # Disable stats
        if [[ -f "$CONFIG_FILE" ]]; then
            if command -v jq &>/dev/null; then
                local tmp_cfg
                tmp_cfg=$(mktemp "${CONFIG_FILE}.XXXXXX")
                if jq '.stats_enabled = false' "$CONFIG_FILE" > "$tmp_cfg" 2>/dev/null; then
                    mv "$tmp_cfg" "$CONFIG_FILE"
                    chmod 600 "$CONFIG_FILE" 2>/dev/null || true
                else
                    rm -f "$tmp_cfg" 2>/dev/null
                fi
            fi
        fi

        # Коллектор с Restart=always пересоздал бы правила на следующем же тике и
        # после ребута — без остановки сервиса «выключено» не держится.
        # Исключение: на машине с несколькими внешними адресами тот же цикл
        # крутит сторож запасного входа по SSH (он про доступ к серверу, а не
        # про статистику). Там службу оставляем — сбор всё равно отключён
        # проверкой stats_is_enabled внутри stats_collect.
        local _keep_for_guard=0
        if type edgeips_list >/dev/null 2>&1 && [ "$(edgeips_list 2>/dev/null | grep -c .)" -gt 1 ]; then
            _keep_for_guard=1
        fi
        if command -v systemctl &>/dev/null; then
            if [ "$_keep_for_guard" = "1" ]; then
                systemctl restart gotelegram-stats.service 2>/dev/null || true
            else
                systemctl stop gotelegram-stats.service 2>/dev/null || true
                systemctl disable gotelegram-stats.service 2>/dev/null || true
            fi
        fi

        # Remove iptables rules
        iptables -D INPUT -j GOTELEGRAM_STATS 2>/dev/null
        iptables -F GOTELEGRAM_STATS 2>/dev/null
        iptables -X GOTELEGRAM_STATS 2>/dev/null

        # Clean up directories
        _stats_purge_own_runtime

        if [ "$_keep_for_guard" = "1" ]; then
            echo "Сбор статистики ОТКЛЮЧЕН (служба оставлена: она же сторожит запасной вход по SSH)" >&2
        else
            echo "Сбор статистики ОТКЛЮЧЕН" >&2
        fi
    else
        # Enable stats
        if [[ -f "$CONFIG_FILE" ]]; then
            if command -v jq &>/dev/null; then
                local tmp_cfg
                tmp_cfg=$(mktemp "${CONFIG_FILE}.XXXXXX")
                if jq '.stats_enabled = true' "$CONFIG_FILE" > "$tmp_cfg" 2>/dev/null; then
                    mv "$tmp_cfg" "$CONFIG_FILE"
                    chmod 600 "$CONFIG_FILE" 2>/dev/null || true
                else
                    rm -f "$tmp_cfg" 2>/dev/null
                fi
            fi
        fi

        # Initialize stats collection
        stats_init

        # Симметрично выключению поднимаем коллектор: иначе после включения
        # счётчики стоят на месте до ручной переустановки сервиса.
        if command -v systemctl &>/dev/null; then
            systemctl enable gotelegram-stats.service 2>/dev/null || true
            systemctl start gotelegram-stats.service 2>/dev/null || true
        fi

        echo "Сбор статистики ВКЛЮЧЕН" >&2
    fi
}

# Install systemd service for stats collection
install_stats_collector() {
    local service_file="/etc/systemd/system/gotelegram-stats.service"

    # Check if running as root
    if [[ $EUID -ne 0 ]]; then
        echo "Требуется root для установки сервиса" >&2
        return 1
    fi

    if ! command -v iptables &>/dev/null; then
        log_info "Установка iptables для подсчёта трафика..."
        install_pkg "$(apt_pkg_for_cmd iptables)" || {
            echo "Не удалось установить iptables" >&2
            return 1
        }
    fi

    # Get script directory (resolve symlinks)
    local script_dir=$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")
    local lib_dir=$(dirname "$script_dir")

    # Create systemd service file
    cat > "$service_file" <<'EOF'
[Unit]
Description=goTelegram Pro Traffic Stats Collector
After=network.target
Wants=network-online.target

[Service]
Type=simple
User=root
Nice=10
ExecStart=/bin/bash -c 'source /opt/gotelegram/lib/common.sh; source /opt/gotelegram/lib/stats.sh; [ -f /opt/gotelegram/lib/edgeips.sh ] && source /opt/gotelegram/lib/edgeips.sh; stats_init; while true; do stats_collect; sleep 1; done'
Restart=always
RestartSec=5
StandardOutput=journal
StandardError=journal

[Install]
WantedBy=multi-user.target
EOF

    # Флаг ставим ДО запуска: stats_init/stats_collect уважают stats_enabled и
    # при false стартующий коллектор молча ничего бы не собирал.
    # Но НЕ переписываем осознанное «выключено»: установка коллектора идёт и при
    # каждом обновлении панели, и сбор включался сам, без единого слова.
    local was_disabled=0
    if [[ -f "$CONFIG_FILE" ]] && command -v jq &>/dev/null; then
        [ "$(jq -r 'if has("stats_enabled") then (.stats_enabled|tostring) else "true" end' "$CONFIG_FILE" 2>/dev/null)" = "false" ] && was_disabled=1
        if [ "$was_disabled" = "0" ]; then
            local tmp
            tmp=$(mktemp "${CONFIG_FILE}.XXXXXX")
            if jq '.stats_enabled = true' "$CONFIG_FILE" > "$tmp" 2>/dev/null; then
                mv -f "$tmp" "$CONFIG_FILE"
                chmod 600 "$CONFIG_FILE" 2>/dev/null || true
            else
                rm -f "$tmp" 2>/dev/null
            fi
        fi
    fi

    chmod 644 "$service_file"
    systemctl daemon-reload
    if [ "$was_disabled" = "1" ]; then
        # На сервере с несколькими внешними IP юнит крутит сторож запасного SSH-входа
        # (edgeips_ssh_guard) даже при stats_enabled=false — сохраняем его, как в toggle_stats.
        local _keep_for_guard=0
        if type edgeips_list >/dev/null 2>&1 && [ "$(edgeips_list 2>/dev/null | grep -c .)" -gt 1 ]; then
            _keep_for_guard=1
        fi
        if [ "$_keep_for_guard" = "1" ]; then
            systemctl enable gotelegram-stats.service 2>/dev/null || true
            systemctl restart gotelegram-stats.service 2>/dev/null || true
            echo "Сервис gotelegram-stats обновлён и оставлен (сторож запасного SSH-входа); сбор статистики выключен" >&2
        else
            systemctl disable gotelegram-stats.service 2>/dev/null || true
            systemctl stop gotelegram-stats.service 2>/dev/null || true
            echo "Сервис gotelegram-stats обновлён; сбор оставлен выключенным (настройка владельца)" >&2
        fi
        return 0
    fi
    systemctl enable gotelegram-stats.service
    systemctl restart gotelegram-stats.service

    echo "Сервис gotelegram-stats установлен и запущен" >&2
}

# Remove stats collector service
remove_stats_collector() {
    if [[ $EUID -ne 0 ]]; then
        echo "Требуется root для удаления сервиса" >&2
        return 1
    fi

    systemctl stop gotelegram-stats.service 2>/dev/null
    systemctl disable gotelegram-stats.service 2>/dev/null
    rm -f /etc/systemd/system/gotelegram-stats.service
    systemctl daemon-reload

    # Remove iptables rules
    iptables -D INPUT -j GOTELEGRAM_STATS 2>/dev/null
    iptables -F GOTELEGRAM_STATS 2>/dev/null
    iptables -X GOTELEGRAM_STATS 2>/dev/null

    # Clean up directories and files
    _stats_purge_own_runtime
    rm -f "$HISTORY_FILE" "$USER_HISTORY_FILE" 2>/dev/null

    echo "Сервис статистики удалён" >&2
}

# Export functions for external use
export -f stats_init stats_collect stats_collect_users stats_active_users stats_read_current stats_calculate_rates
export -f show_traffic_stats format_bytes format_rate toggle_stats
export -f stats_cleanup_history stats_cleanup_user_history stats_should_cleanup stats_retention_cutoffs install_stats_collector remove_stats_collector
export -f json_get
# Панель и бот дёргают stats_init/stats_collect в отдельном bash — им нужны и
# новые помощники, иначе функции окажутся неопределёнными в дочернем шелле.
export -f stats_is_enabled _stats_proxy_port _stats_file_sig _stats_file_sig_into _stats_refresh_cfg_cache _stats_refresh_toml_cache _stats_purge_own_runtime _stats_t _stats_pad_var _stats_write_current_json _stats_site_port _stats_ensure_site_rule
