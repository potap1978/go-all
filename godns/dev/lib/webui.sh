#!/bin/bash
# goDNS — Copyright (c) 2026 potap1978. All rights reserved.
#
# goDNS — веб-панель (godns-web): установка, снятие, статус, адрес доступа
# и НЕинтерактивные действия для моста godns-web/bridge.sh.
#
# ── Устройство ──────────────────────────────────────────────────────────
# Панель — один python3-процесс (godns-web/server.py) с двумя слушателями:
#   • публичный: 0.0.0.0:<webui_port>, TLS тем же сертификатом Let's
#     Encrypt, что у dnsdist; секретный путь <webui_path>, всё прочее — 404;
#   • локальный: 127.0.0.1:<webui_local_port> без TLS — аварийный вход по
#     SSH-туннелю с токеном из ${GODNS_ETC}/webui/token.
# nginx НЕ используется: conf.d — общий с соседями каталог, а на чистом
# goDNS-сервере nginx и не установлен. Свой порт, свой сокет, имя юнита
# строго с префиксом godns-.
#
# Функции webui_set_* / webui_rotate_path / webui_service_restart — то же,
# что делают пункты SSH-меню, но без confirm(): подтверждение вводом слова
# уже спрошено в браузере, а bash-confirm при закрытом stdin молча брал бы
# умолчание — то есть решал бы за оператора.
#
# Требует: lib/common.sh (config_*, port_*, random_path, log_*),
# lib/certs.sh (grant/renewal), lib/engine.sh (+engines), lib/providers.sh.

# ── Пути. Всё через ${VAR:-…}: голое присваивание затирало бы значения,
# выставленные тестами, и проверка молча читала бы настоящий /etc ─────────
GODNS_WEBUI_DIR="${GODNS_WEBUI_DIR:-${GODNS_DIR:-/opt/godns}/web}"
GODNS_WEBUI_TOKEN_DIR="${GODNS_WEBUI_TOKEN_DIR:-${GODNS_ETC:-/etc/godns}/webui}"
GODNS_WEBUI_TOKEN_FILE="${GODNS_WEBUI_TOKEN_FILE:-${GODNS_WEBUI_TOKEN_DIR}/token}"
GODNS_WEB_PASSWORD_FILE="${GODNS_WEB_PASSWORD_FILE:-${GODNS_WEBUI_TOKEN_DIR}/password.json}"
GODNS_SSHD_CONFIG="${GODNS_SSHD_CONFIG:-/etc/ssh/sshd_config}"
GODNS_WEBUI_UNIT="${GODNS_WEBUI_UNIT:-godns-web}"
GODNS_WEBUI_UNIT_DIR="${GODNS_WEBUI_UNIT_DIR:-/etc/systemd/system}"
# Исходники панели лежат рядом с lib/ в дереве программы.
GODNS_WEBUI_SRC="${GODNS_WEBUI_SRC:-$(cd "$(dirname "${BASH_SOURCE[0]}")/.." 2>/dev/null && pwd)/godns-web}"
# База 3X-UI читается ТОЛЬКО на чтение — чтобы не занять её случайные порты.
XUI_DB_PATH="${XUI_DB_PATH:-/etc/x-ui/x-ui.db}"
WEBUI_LAST_GENERATED_PASSWORD="${WEBUI_LAST_GENERATED_PASSWORD:-}"
WEBUI_LAST_GENERATED_LOGIN="${WEBUI_LAST_GENERATED_LOGIN:-}"
WEBUI_PASSWORD_JUST_ISSUED="${WEBUI_PASSWORD_JUST_ISSUED:-no}"

# Bilingual i18n helper with built-in RU/EN fallback for v1.1.0 keys that may
# land in .i18n-keys/webui.tsv from a sibling branch. Uses dynamic lookup
# `t "$_k"` so official locale strings take precedence as soon as built.
_webui_lang_is_en() {
    local lang=""
    if [ -n "${LANG_CODE:-}" ]; then
        lang="$LANG_CODE"
    elif [ -r "${GODNS_DIR:-/opt/godns}/.language" ]; then
        lang=$(cat "${GODNS_DIR:-/opt/godns}/.language" 2>/dev/null) || lang=""
    else
        lang=$(config_get language "") || lang=""
    fi
    case "$lang" in
        en|EN|en_*|EN_*) return 0 ;;
    esac
    return 1
}

_webui_t() {
    local _k="$1" _ru="$2" _en="${3:-$2}" _out=""
    _out=$(t "$_k" 2>/dev/null) || _out=""
    if [ -n "$_out" ] && [ "$_out" != "$_k" ]; then
        printf '%s' "$_out"
        return 0
    fi
    if _webui_lang_is_en; then
        printf '%s' "$_en"
    else
        printf '%s' "$_ru"
    fi
    return 0
}

_webui_tf() {
    local _k="$1" _ru="$2" _en="$3" _out="" _expect="" _a="" _fmt=""
    shift 3 || true
    _out=$(tf "$_k" "$@" 2>/dev/null) || _out=""
    _expect="$_k"
    for _a in "$@"; do
        _expect="${_expect} ${_a}"
    done
    if [ -n "$_out" ] && [ "$_out" != "$_k" ] && [ "$_out" != "$_expect" ] && [ "$_out" != "${_k} [$*]" ]; then
        printf '%s' "$_out"
        return 0
    fi
    if _webui_lang_is_en; then
        _fmt="$_en"
    else
        _fmt="$_ru"
    fi
    # shellcheck disable=SC2059
    printf "$_fmt" "$@" 2>/dev/null || printf '%s' "$_fmt"
    return 0
}

_webui_effective_bind_ip() {
    local raw_wb="" gb_raw=""
    raw_wb=$(config_get webui_bind_ip "") || raw_wb=""
    raw_wb="${raw_wb#"${raw_wb%%[![:space:]]*}"}"
    raw_wb="${raw_wb%"${raw_wb##*[![:space:]]}"}"
    raw_wb="${raw_wb#[}"; raw_wb="${raw_wb%]}"
    case "$raw_wb" in
        all|ALL|'*'|0.0.0.0|'::')
            printf ''
            return 0
            ;;
        none|NONE|off|OFF)
            printf 'none'
            return 0
            ;;
    esac
    if [ -n "$raw_wb" ]; then
        if valid_ip4 "$raw_wb"; then
            printf '%s' "$raw_wb"
            return 0
        fi
        if valid_ip6 "$raw_wb"; then
            printf 'none'
            return 0
        fi
    fi
    gb_raw=$(config_get bind_ip "") || gb_raw=""
    gb_raw="${gb_raw#"${gb_raw%%[![:space:]]*}"}"
    gb_raw="${gb_raw%"${gb_raw##*[![:space:]]}"}"
    gb_raw="${gb_raw#[}"; gb_raw="${gb_raw%]}"
    case "$gb_raw" in
        ''|all|ALL|'*'|0.0.0.0)
            printf ''
            return 0
            ;;
        none|NONE|off|OFF)
            printf 'none'
            return 0
            ;;
    esac
    if valid_ip4 "$gb_raw"; then
        printf '%s' "$gb_raw"
        return 0
    fi
    if valid_ip6 "$gb_raw"; then
        printf 'none'
        return 0
    fi
    printf ''
    return 0
}

_webui_effective_bind_ip6() {
    local raw_wb="" gb_raw="" gb6_raw=""
    raw_wb=$(config_get webui_bind_ip "") || raw_wb=""
    raw_wb="${raw_wb#"${raw_wb%%[![:space:]]*}"}"
    raw_wb="${raw_wb%"${raw_wb##*[![:space:]]}"}"
    raw_wb="${raw_wb#[}"; raw_wb="${raw_wb%]}"
    case "$raw_wb" in
        all|ALL|'*'|0.0.0.0|'::')
            printf 'all'
            return 0
            ;;
        none|NONE|off|OFF)
            printf 'none'
            return 0
            ;;
    esac
    if [ -n "$raw_wb" ]; then
        if valid_ip6 "$raw_wb"; then
            printf '%s' "$raw_wb"
            return 0
        fi
        if valid_ip4 "$raw_wb"; then
            gb_raw=$(config_get bind_ip "") || gb_raw=""
            gb6_raw=$(config_get bind_ip6 "") || gb6_raw=""
            gb6_raw="${gb6_raw#[}"; gb6_raw="${gb6_raw%]}"
            if [ "$raw_wb" = "$gb_raw" ] && valid_ip6 "$gb6_raw"; then
                printf '%s' "$gb6_raw"
                return 0
            fi
            printf 'none'
            return 0
        fi
    fi
    gb6_raw=$(config_get bind_ip6 "") || gb6_raw=""
    gb6_raw="${gb6_raw#"${gb6_raw%%[![:space:]]*}"}"
    gb6_raw="${gb6_raw%"${gb6_raw##*[![:space:]]}"}"
    gb6_raw="${gb6_raw#[}"; gb6_raw="${gb6_raw%]}"
    case "$gb6_raw" in
        none|NONE|off|OFF)
            printf 'none'
            return 0
            ;;
        all|ALL|'*'|'::')
            printf 'all'
            return 0
            ;;
    esac
    if valid_ip6 "$gb6_raw"; then
        printf '%s' "$gb6_raw"
        return 0
    fi
    gb_raw=$(config_get bind_ip "") || gb_raw=""
    gb_raw="${gb_raw#[}"; gb_raw="${gb_raw%]}"
    if valid_ip6 "$gb_raw"; then
        printf '%s' "$gb_raw"
        return 0
    fi
    printf ''
    return 0
}

_webui_server_py() {
    if [ -f "${GODNS_WEBUI_SRC}/server.py" ]; then
        printf '%s' "${GODNS_WEBUI_SRC}/server.py"
        return 0
    fi
    if [ -f "${GODNS_WEBUI_DIR}/server.py" ]; then
        printf '%s' "${GODNS_WEBUI_DIR}/server.py"
        return 0
    fi
    return 1
}

_webui_has_cert_and_domain() {
    local dom="" cert="" key=""
    dom=$(config_get domain "") || dom=""
    [ -n "$dom" ] || return 1
    cert=$(config_get cert_path "") || cert=""
    if [ -z "$cert" ]; then
        cert=$(config_get cert_fullchain "") || cert=""
    fi
    key=$(config_get key_path "") || key=""
    if [ -z "$key" ]; then
        key=$(config_get cert_key "") || key=""
    fi
    if [ ! -f "$cert" ]; then
        cert="${LE_ROOT:-/etc/letsencrypt}/live/${dom}/fullchain.pem"
    fi
    if [ ! -f "$key" ]; then
        key="${LE_ROOT:-/etc/letsencrypt}/live/${dom}/privkey.pem"
    fi
    [ -f "$cert" ] && [ -f "$key" ]
}

_webui_ssh_port() {
    local p="${GODNS_SSH_PORT:-}" line="" tok=""
    if [ -n "$p" ] && valid_port "$p"; then
        printf '%s' "$p"
        return 0
    fi
    if [ -r "$GODNS_SSHD_CONFIG" ]; then
        while IFS= read -r line || [ -n "$line" ]; do
            line="${line%%#*}"
            line="${line#"${line%%[![:space:]]*}"}"
            case "$line" in
                [Pp][Oo][Rr][Tt][[:space:]]*)
                    tok="${line#[Pp][Oo][Rr][Tt]}"
                    tok="${tok#"${tok%%[![:space:]]*}"}"
                    tok="${tok%%[[:space:]]*}"
                    if valid_port "$tok"; then
                        printf '%s' "$tok"
                        return 0
                    fi
                    ;;
            esac
        done < "$GODNS_SSHD_CONFIG"
    fi
    printf '22'
    return 0
}

_webui_bot_admins_count() {
    local env_file="${GODNS_WEB_BOT_ENV:-${GODNS_ETC:-/etc/godns}/bot.env}"
    [ -r "$env_file" ] || { printf '0'; return 1; }
    python3 - "$env_file" <<'PY' 2>/dev/null || { printf '0'; return 1; }
import re, sys
env = {}
try:
    for raw in open(sys.argv[1], encoding="utf-8", errors="ignore"):
        s = raw.strip()
        if not s or s.startswith("#") or "=" not in s:
            continue
        k, v = s.split("=", 1)
        env.setdefault(k.strip(), v.strip().strip('"').strip("'"))
except OSError:
    sys.stdout.write("0"); raise SystemExit(1)
tok = env.get("BOT_TOKEN") or env.get("TOKEN") or ""
if not tok:
    sys.stdout.write("0"); raise SystemExit(1)
for key in ("ADMIN_IDS", "ALLOWED_IDS", "ADMIN_ID", "CHAT_ID"):
    val = env.get(key, "")
    if not val:
        continue
    ids = {p for p in re.split(r"[,\s]+", val) if p.isdigit()}
    if ids:
        sys.stdout.write(str(len(ids)))
        raise SystemExit(0)
sys.stdout.write("0")
raise SystemExit(1)
PY
}

_webui_set_password_via_py() {
    local login="$1" pwd="$2" spy=""
    spy=$(_webui_server_py) || return 1
    printf '%s\n' "$pwd" | \
        GODNS_ETC="${GODNS_ETC:-/etc/godns}" \
        GODNS_DIR="${GODNS_DIR:-/opt/godns}" \
        GODNS_CONFIG="${GODNS_CONFIG:-/opt/godns/config.json}" \
        GODNS_WEB_PASSWORD_FILE="$GODNS_WEB_PASSWORD_FILE" \
        python3 "$spy" --set-password "--login=${login}" >/dev/null
}

_webui_print_issued_password() {
    local login="$1" pwd="$2" url=""
    WEBUI_PASSWORD_JUST_ISSUED="yes"
    url=$(webui_url) || url=""
    echo "" >&2
    log_success "$(_webui_t webui_pwd_issued_title "Пароль администратора веб-панели выдан (показывается ОДИН РАЗ):" "Web panel admin password issued (shown ONCE):")"
    if [ -n "$url" ]; then
        echo -e "    ${DIM}$(_webui_t webui_access_url "Адрес" "Address"):${NC}  ${WHITE}${url}${NC}" >&2
    fi
    echo -e "    ${DIM}$(_webui_t webui_pwd_login_lbl "Логин" "Login"):${NC}  ${WHITE}${login}${NC}" >&2
    echo -e "    ${DIM}$(_webui_t webui_pwd_pass_lbl "Пароль" "Password"):${NC} ${GREEN}${BOLD}${pwd}${NC}" >&2
    log_dim "$(_webui_t webui_pwd_once_hint "Сохраните пароль сейчас: на диске хранится только хеш scrypt." "Save this password now: only the scrypt hash is stored on disk.")"
    echo "" >&2
    return 0
}

webui_issue_pending_password() {
    local pending="" login="" pwd=""
    if [ -s "$GODNS_WEB_PASSWORD_FILE" ]; then
        pending=$(config_get webui_password_pending "") || pending=""
        if [ "$pending" = "yes" ]; then
            config_set webui_password_pending "no" || true
        fi
        return 0
    fi
    pending=$(config_get webui_password_pending "no") || pending="no"
    [ "$pending" = "yes" ] || return 0
    _webui_has_cert_and_domain || return 0
    login=$(config_get webui_login "admin") || login="admin"
    [ -n "$login" ] || login="admin"
    pwd=$(random_path 20) || pwd=""
    [ "${#pwd}" -ge 12 ] || return 1
    _webui_set_password_via_py "$login" "$pwd" || return 1
    config_set webui_login "$login" || true
    config_set webui_password_pending "no" || true
    WEBUI_LAST_GENERATED_LOGIN="$login"
    WEBUI_LAST_GENERATED_PASSWORD="$pwd"
    _webui_print_issued_password "$login" "$pwd"
    return 0
}

# ── Состояние ───────────────────────────────────────────────────────────
webui_installed() {
    [ -f "${GODNS_WEBUI_UNIT_DIR}/${GODNS_WEBUI_UNIT}.service" ]
}

webui_running() {
    systemctl is-active --quiet "$GODNS_WEBUI_UNIT" 2>/dev/null
}

webui_url() {
    local dom="" port="" path="" host_fmt="" cm=""
    dom=$(config_get domain "") || dom=""
    if [ -z "$dom" ]; then
        dom=$(config_get cert_host "") || dom=""
    fi
    if [ -z "$dom" ]; then
        cm=$(config_get cert_mode "") || cm=""
        if [ "$cm" = "ip" ]; then
            if declare -F godns_public_ip >/dev/null 2>&1; then
                dom=$(godns_public_ip 2>/dev/null) || dom=""
            fi
            if [ -z "$dom" ] && declare -F godns_effective_server_ip >/dev/null 2>&1; then
                dom=$(godns_effective_server_ip 2>/dev/null) || dom=""
            fi
        fi
    fi
    port=$(config_get webui_port "") || port=""
    path=$(config_get webui_path "") || path=""
    [ -n "$dom" ] && [ -n "$port" ] && [ -n "$path" ] || { printf ''; return 1; }
    host_fmt="$dom"
    if valid_ip6 "${dom#[}"; then
        host_fmt="[${dom#[}]"
        host_fmt="${host_fmt%]*}]"
    fi
    printf 'https://%s:%s/%s/' "$host_fmt" "$port" "${path#/}"
    return 0
}

# ── Выбор портов ────────────────────────────────────────────────────────
# «Порт числится за кем-то по построению» живёт теперь в lib/common.sh
# (godns_port_reserved) — её же использует мастер. Дополнительно проверяем
# порт веб-панели соседа Kaskad K-3 (/etc/kaskad/panel/config.json), чтобы
# webui_pick_port никогда с ним не сталкивался.
_webui_kaskad_panel_port() {
    local conf="${GODNS_KASKAD_PANEL_CONF:-}"
    if [ -z "$conf" ]; then
        conf="${GODNS_KASKAD_DIR:-/etc/kaskad}/panel/config.json"
    fi
    [ -r "$conf" ] || return 1
    python3 -c '
import json, sys
try:
    d = json.load(open(sys.argv[1], encoding="utf-8", errors="ignore"))
    pub = d.get("public") if isinstance(d, dict) else None
    p = (pub.get("port") if isinstance(pub, dict) else None) or d.get("port")
    if p is not None:
        s = str(p).strip()
        if s.isdigit() and 1 <= int(s) <= 65535:
            print(s)
except Exception:
    pass
' "$conf" 2>/dev/null
}

_webui_port_reserved() {
    local want="${1:-}" kp=""
    godns_port_reserved "$@" && return 0
    if [ -n "$want" ]; then
        kp=$(_webui_kaskad_panel_port 2>/dev/null) || kp=""
        [ -n "$kp" ] && [ "$kp" = "$want" ] && return 0
    fi
    return 1
}

webui_pick_port() {
    local cand out="" wbip="" wbip6=""
    wbip=$(_webui_effective_bind_ip) || wbip=""
    wbip6=$(_webui_effective_bind_ip6) || wbip6=""
    for cand in 9445 9446 9447 8446 8447 9448 9449; do
        _webui_port_reserved "$cand" && continue
        if [ "$wbip" != "none" ] && port_in_use_on_ip "$cand" "${wbip:-0.0.0.0}"; then
            continue
        fi
        if valid_ip6 "$wbip6" && port_in_use_on_ip "$cand" "$wbip6"; then
            continue
        fi
        if [ "$wbip6" = "all" ] && port_in_use_on_ip "$cand" "::"; then
            continue
        fi
        out="$cand"
        break
    done
    [ -n "$out" ] || return 1
    printf '%s' "$out"
    return 0
}

webui_pick_local_port() {
    local cand out=""
    for cand in 8642 8643 8644 8645 8646; do
        _webui_port_reserved "$cand" && continue
        port_in_use_on_ip "$cand" "127.0.0.1" && continue
        out="$cand"
        break
    done
    [ -n "$out" ] || return 1
    printf '%s' "$out"
    return 0
}

_webui_foreign_port_owner() {
    local port="${1:-}" ip="${2:-}" unit="${3:-dnsdist}" main_pid="" sni_pid="" ignore_pids="" owner=""
    valid_port "$port" || return 1
    if command -v systemctl >/dev/null 2>&1; then
        main_pid=$(systemctl show -p MainPID --value "$unit" 2>/dev/null) || main_pid=""
    fi
    main_pid="${main_pid//[[:space:]]/}"
    case "$main_pid" in ''|0|*[!0-9]*) main_pid="" ;; esac
    ignore_pids="$main_pid"
    if [ "$unit" = "dnsdist" ] || [ "$unit" = "${GODNS_SERVICE:-dnsdist}" ]; then
        if [ -n "${GODNS_SNI_PID:-}" ]; then
            sni_pid="$GODNS_SNI_PID"
        elif command -v systemctl >/dev/null 2>&1; then
            sni_pid=$(systemctl show -p MainPID --value "${GODNS_SNI_UNIT:-godns-sni}" 2>/dev/null) || sni_pid=""
        fi
        sni_pid="${sni_pid//[[:space:]]/}"
        case "$sni_pid" in
            ''|0|*[!0-9]*) sni_pid="" ;;
            *)
                if [ -n "$sni_pid" ] && [ "$sni_pid" != "$ignore_pids" ]; then
                    ignore_pids="${ignore_pids:+${ignore_pids},}${sni_pid}"
                fi
                ;;
        esac
    fi
    if ! port_in_use_on_ip "$port" "$ip" "$ignore_pids"; then
        return 1
    fi
    owner=$(port_owner_on_ip "$port" "$ip" "$ignore_pids") || owner=""
    if _webui_port_is_ours "$owner" "$unit"; then
        return 1
    fi
    printf '%s' "${owner:-busy}"
    return 0
}

_webui_fw_close_rule() {
    local pub="${1:-}" target="${2:-}" foreign=""
    valid_port "$pub" || return 0
    case "$target" in
        ''|none) return 0 ;;
        all)
            if ! foreign=$(_webui_foreign_port_owner "$pub" "" "$GODNS_WEBUI_UNIT"); then
                godns_fw_close "$pub"
            fi
            ;;
        *)
            if valid_ip "$target"; then
                godns_fw_close "$pub" "$target"
            fi
            ;;
    esac
    return 0
}

_webui_fw_sync_port() {
    local pub="" pub_en="" wb4="" wb6="" want4="none" want6="none" prev4="" prev6="" prev_port=""
    pub=$(config_get webui_port "") || pub=""
    pub_en=$(config_get webui_public_enabled "yes") || pub_en="yes"
    prev4=$(config_get webui_fw_v4 "") || prev4=""
    prev6=$(config_get webui_fw_v6 "") || prev6=""
    prev_port=$(config_get webui_fw_port "") || prev_port=""
    wb4=$(_webui_effective_bind_ip) || wb4=""
    wb6=$(_webui_effective_bind_ip6) || wb6=""

    if valid_port "$pub" && [ "$pub_en" != "no" ]; then
        if [ "$wb4" = "none" ]; then
            want4="none"
        elif [ -z "$wb4" ]; then
            want4="all"
        elif valid_ip4 "$wb4"; then
            want4="$wb4"
        fi
        if valid_ip6 "$wb6"; then
            want6="$wb6"
        elif [ "$wb6" = "all" ] && [ "$want4" != "all" ]; then
            want6="all"
        else
            want6="none"
        fi

        if [ "$want4" = "all" ] || [ "$want6" = "all" ]; then
            godns_fw_open "$pub" ""
        else
            if valid_ip4 "$want4"; then
                godns_fw_open "$pub" "$want4"
            fi
            if valid_ip6 "$want6"; then
                godns_fw_open "$pub" "$want6"
            fi
        fi
    fi

    if [ -n "$prev_port" ] && valid_port "$prev_port" && [ "$prev_port" != "$pub" ]; then
        _webui_fw_close_rule "$prev_port" "$prev4"
        _webui_fw_close_rule "$prev_port" "$prev6"
    else
        if [ -n "$prev4" ] && [ "$prev4" != "$want4" ] && [ "$prev4" != "$want6" ]; then
            _webui_fw_close_rule "$pub" "$prev4"
        fi
        if [ -n "$prev6" ] && [ "$prev6" != "$want6" ] && [ "$prev6" != "$want4" ]; then
            _webui_fw_close_rule "$pub" "$prev6"
        fi
    fi

    config_set webui_fw_port "$pub" || true
    config_set webui_fw_v4 "$want4" || true
    config_set webui_fw_v6 "$want6" || true
    return 0
}

webui_sync_after_reconfigure() {
    local no_restart="${1:-}" _wp="" _wlp=""
    if ! webui_installed || [ ! -d "$GODNS_WEBUI_DIR" ]; then
        return 0
    fi
    webui_issue_pending_password || true
    _webui_fw_sync_port || true
    _wp=$(config_get webui_port "") || _wp=""
    _wlp=$(config_get webui_local_port "") || _wlp=""
    if [ "$no_restart" != "no_restart" ] && { [ -n "$_wp" ] || [ -n "$_wlp" ]; } && webui_running; then
        systemctl restart "$GODNS_WEBUI_UNIT" >/dev/null 2>&1 || true
    fi
    return 0
}

# ── ufw: свой порт открываем сами (функции godns.sh мосту недоступны) ────


# ── Токен аварийного входа ──────────────────────────────────────────────
# Файл 0600 в каталоге 0700. Пишет его установка; server.py умеет создать
# сам, но тогда токен появился бы только после первого старта — а показать
# его оператору надо сразу.
webui_ensure_token() {
    if [ -s "$GODNS_WEBUI_TOKEN_FILE" ]; then
        return 0
    fi
    mkdir -p "$GODNS_WEBUI_TOKEN_DIR" 2>/dev/null || return 1
    chmod 700 "$GODNS_WEBUI_TOKEN_DIR" 2>/dev/null || true
    # random_path даёт [A-Za-z0-9] — безопасно и для URL, и для заголовка.
    local tok=""
    tok=$(random_path 43) || tok=""
    [ -n "$tok" ] || return 1
    ( umask 077; printf '%s\n' "$tok" > "$GODNS_WEBUI_TOKEN_FILE" ) || return 1
    chmod 600 "$GODNS_WEBUI_TOKEN_FILE" 2>/dev/null || true
    return 0
}

# ── systemd-юнит ────────────────────────────────────────────────────────
_webui_render_unit() {
    local prog_dir="$1"
    cat <<UNIT
[Unit]
Description=goDNS Pro web panel
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
ExecStart=/usr/bin/python3 ${GODNS_WEBUI_DIR}/server.py
Environment=GODNS_PROGRAM_DIR=${prog_dir}
Environment=GODNS_CONFIG=${GODNS_CONFIG}
Environment=GODNS_ETC=${GODNS_ETC:-/etc/godns}
Environment=GODNS_WEB_PASSWORD_FILE=${GODNS_WEB_PASSWORD_FILE}
Restart=on-failure
RestartSec=3
PrivateTmp=yes

[Install]
WantedBy=multi-user.target
UNIT
}

_webui_write_unit() {
    local prog_dir="$1" unit="${GODNS_WEBUI_UNIT_DIR}/${GODNS_WEBUI_UNIT}.service"
    mkdir -p "$GODNS_WEBUI_UNIT_DIR" 2>/dev/null || return 1
    _webui_render_unit "$prog_dir" > "$unit" || return 1
    [ -s "$unit" ] || return 1
    return 0
}

# Ensure qrencode (~50 KB) is installed for WebUI SVG QR codes without failing
# sandboxed non-root tests where apt-get/root are unavailable.
_webui_ensure_qr() {
    command -v qrencode >/dev/null 2>&1 && return 0
    if declare -F godns_qr_ensure >/dev/null 2>&1; then
        godns_qr_ensure >/dev/null 2>&1 || true
        command -v qrencode >/dev/null 2>&1 && return 0
    fi
    if [ "${GODNS_QR_TEST_ENSURE:-}" = "1" ] || { [ "$(id -u)" -eq 0 ] && command -v apt-get >/dev/null 2>&1; }; then
        if declare -F apt_q >/dev/null 2>&1; then
            if ! apt_q install --no-install-recommends qrencode >/dev/null 2>&1; then
                apt_q update >/dev/null 2>&1 || true
                apt_q install --no-install-recommends qrencode >/dev/null 2>&1 || true
            fi
        fi
    fi
    return 0
}

# ── Установка ───────────────────────────────────────────────────────────
# Неинтерактивное ядро: порты и путь берутся из config.json, если уже
# заданы (переустановка не меняет адрес), иначе выбираются заново.
webui_install() {
    if ! command -v python3 >/dev/null 2>&1; then
        log_error "$(t webui_need_python)"
        return 1
    fi
    if [ ! -f "${GODNS_WEBUI_SRC}/server.py" ]; then
        log_error "$(tf webui_src_missing "$GODNS_WEBUI_SRC")"
        return 1
    fi

    _webui_ensure_qr

    local pub local_p path pub_en trust_tun bind_ip login gen_pwd
    pub=$(config_get webui_port "") || pub=""
    local_p=$(config_get webui_local_port "") || local_p=""
    path=$(config_get webui_path "") || path=""
    pub_en=$(config_get webui_public_enabled "") || pub_en=""
    trust_tun=$(config_get webui_trust_tunnel "") || trust_tun=""
    if [ -z "$pub" ]; then
        pub=$(webui_pick_port) || pub=""
        if [ -z "$pub" ]; then
            log_error "$(t webui_no_free_port)"
            return 1
        fi
    fi
    if [ -z "$local_p" ]; then
        local_p=$(webui_pick_local_port) || local_p=""
        if [ -z "$local_p" ]; then
            log_error "$(t webui_no_free_port)"
            return 1
        fi
    fi
    if [ -z "$path" ]; then
        path=$(random_path 16) || path=""
        if [ -z "$path" ]; then
            log_error "$(t webui_path_failed)"
            return 1
        fi
    fi

    # Файлы панели — копией из дерева программы в СВОЙ каталог состояния.
    # Копия, а не симлинк: дерево программы подменяется целиком при
    # обновлении, и работающая служба не должна держать за него ссылок.
    mkdir -p "$GODNS_WEBUI_DIR" 2>/dev/null || { log_error "$(tf webui_copy_failed "$GODNS_WEBUI_DIR")"; return 1; }
    if ! cp -R "${GODNS_WEBUI_SRC}/." "$GODNS_WEBUI_DIR/"; then
        log_error "$(tf webui_copy_failed "$GODNS_WEBUI_DIR")"
        return 1
    fi
    local _pyf=""
    for _pyf in "${GODNS_WEBUI_SRC}"/*.py; do
        [ -f "$_pyf" ] || continue
        cp -f "$_pyf" "$GODNS_WEBUI_DIR/" 2>/dev/null || true
    done
    if [ -d "${GODNS_WEBUI_SRC}/static/setup" ]; then
        mkdir -p "${GODNS_WEBUI_DIR}/static/setup" 2>/dev/null || true
        cp -R "${GODNS_WEBUI_SRC}/static/setup/." "${GODNS_WEBUI_DIR}/static/setup/" 2>/dev/null || true
    fi
    chmod 755 "$GODNS_WEBUI_DIR" 2>/dev/null || true

    local app_fp=""
    if declare -F godns_app_fingerprint >/dev/null 2>&1; then
        app_fp=$(godns_app_fingerprint "$GODNS_WEBUI_SRC") || app_fp=""
        [ -n "$app_fp" ] && app_fp="${GODNS_VERSION:-}:${app_fp}"
    fi

    webui_ensure_token || { log_error "$(t webui_token_failed)"; return 1; }

    config_set webui_port "$pub" || return 1
    config_set webui_local_port "$local_p" || return 1
    config_set webui_path "${path#/}" || return 1
    config_set webui_enabled "yes" || return 1
    if [ -n "$app_fp" ]; then
        config_set webui_app_fingerprint "$app_fp" || true
    fi
    if [ -z "$pub_en" ]; then
        config_set webui_public_enabled "yes" || return 1
        pub_en="yes"
    fi
    if [ -z "$trust_tun" ]; then
        config_set webui_trust_tunnel "yes" || return 1
    fi

    # Auto-generate admin password once when a certificate + domain exist,
    # preserving any existing password.json on reinstall.
    if [ -s "$GODNS_WEB_PASSWORD_FILE" ]; then
        config_set webui_password_pending "no" || true
    elif _webui_has_cert_and_domain; then
        login=$(config_get webui_login "admin") || login="admin"
        [ -n "$login" ] || login="admin"
        gen_pwd=$(random_path 20) || gen_pwd=""
        if [ "${#gen_pwd}" -ge 12 ] && _webui_set_password_via_py "$login" "$gen_pwd"; then
            config_set webui_login "$login" || true
            config_set webui_password_pending "no" || true
            WEBUI_LAST_GENERATED_LOGIN="$login"
            WEBUI_LAST_GENERATED_PASSWORD="$gen_pwd"
            _webui_print_issued_password "$login" "$gen_pwd"
        fi
    else
        config_set webui_password_pending "yes" || true
    fi

    local prog_dir
    prog_dir=$(cd "${GODNS_WEBUI_SRC}/.." 2>/dev/null && pwd) || prog_dir="${GODNS_INSTALLER_DIR:-/opt/godns-installer}"
    _webui_write_unit "$prog_dir" || { log_error "$(t webui_unit_failed)"; return 1; }

    if command -v systemctl >/dev/null 2>&1; then
        systemctl daemon-reload >/dev/null 2>&1 || true
        if ! systemctl enable --now "$GODNS_WEBUI_UNIT" >/dev/null 2>&1; then
            log_error "$(t webui_start_failed)"
            return 1
        fi
        systemctl restart "$GODNS_WEBUI_UNIT" >/dev/null 2>&1 || true
    fi
    _webui_fw_sync_port || true

    # Fresh setup / IP-cert bootstrap: ensure self-signed IP fallback exists
    # when lib/ipcert.sh is loaded and no domain or IP cert is present yet.
    local cert="" _ip_crt="${GODNS_ETC:-/etc/godns}/tls/ip/current/fullchain.pem"
    local _self_crt="${GODNS_ETC:-/etc/godns}/tls/self/fullchain.pem"
    cert=$(config_get cert_path "") || cert=""
    if [ -z "$cert" ] && [ -z "$(config_get domain "")" ] \
       && [ ! -f "$_ip_crt" ] && [ ! -f "$_self_crt" ]; then
        if declare -F ipcert_ensure_self >/dev/null 2>&1; then
            ipcert_ensure_self >/dev/null 2>&1 || true
        fi
    fi
    if [ -z "$cert" ] && [ -z "$(config_get domain "")" ] \
       && [ ! -f "$_ip_crt" ] && [ ! -f "$_self_crt" ]; then
        log_warning "$(t webui_no_cert_warn)"
    fi

    log_success "$(t webui_installed_ok)"
    return 0
}

# ── Снятие ──────────────────────────────────────────────────────────────
# Разоружаем ВСЁ своё: службу, юнит, файлы, правило ufw. Токен и адрес
# (порт/путь в config.json) остаются: повторная установка вернёт панель
# по тому же адресу, ничего не раздавая заново.
webui_remove() {
    local pub="" bind_ip="" bind_ip6="" prev4="" prev6="" is_global="no" foreign=""
    pub=$(config_get webui_port "") || pub=""
    bind_ip=$(_webui_effective_bind_ip) || bind_ip=""
    bind_ip6=$(_webui_effective_bind_ip6) || bind_ip6=""
    prev4=$(config_get webui_fw_v4 "") || prev4=""
    prev6=$(config_get webui_fw_v6 "") || prev6=""
    local was="no"
    if [ -d "$GODNS_WEBUI_DIR" ] \
       || [ -f "${GODNS_WEBUI_UNIT_DIR}/${GODNS_WEBUI_UNIT}.service" ]; then
        was="yes"
    fi
    if command -v systemctl >/dev/null 2>&1; then
        systemctl disable --now "$GODNS_WEBUI_UNIT" >/dev/null 2>&1 || true
    fi
    rm -f "${GODNS_WEBUI_UNIT_DIR}/${GODNS_WEBUI_UNIT}.service" 2>/dev/null || true
    if command -v systemctl >/dev/null 2>&1; then
        systemctl daemon-reload >/dev/null 2>&1 || true
    fi
    rm -rf "$GODNS_WEBUI_DIR" 2>/dev/null || true
    if valid_port "$pub"; then
        if [ -z "$bind_ip" ] || [ "$bind_ip6" = "all" ] || [ "$prev4" = "all" ] || [ "$prev6" = "all" ]; then
            is_global="yes"
        fi
        if [ "$is_global" = "no" ]; then
            if valid_ip4 "$bind_ip"; then
                godns_fw_close "$pub" "$bind_ip"
            fi
            if valid_ip6 "$bind_ip6"; then
                godns_fw_close "$pub" "$bind_ip6"
            fi
            if valid_ip "$prev4" && [ "$prev4" != "$bind_ip" ]; then
                godns_fw_close "$pub" "$prev4"
            fi
            if valid_ip "$prev6" && [ "$prev6" != "$bind_ip6" ]; then
                godns_fw_close "$pub" "$prev6"
            fi
        else
            if valid_ip4 "$bind_ip"; then
                godns_fw_close "$pub" "$bind_ip"
            fi
            if valid_ip6 "$bind_ip6"; then
                godns_fw_close "$pub" "$bind_ip6"
            fi
            if ! foreign=$(_webui_foreign_port_owner "$pub" "" "$GODNS_WEBUI_UNIT"); then
                godns_fw_close "$pub"
            fi
        fi
    fi
    config_set webui_fw_v4 "none" || true
    config_set webui_fw_v6 "none" || true
    config_set webui_enabled "no" || true
    if [ "$was" = "yes" ]; then
        log_success "$(t webui_removed)"
    else
        log_info "$(t webui_not_installed)"
    fi
    return 0
}

# То же для панели: server.py и статика живут копией в своём каталоге,
# и без синхронизации обновление goDNS оставляет работать старую панель.
webui_sync_app() {
    webui_installed || return 0
    [ -d "$GODNS_WEBUI_DIR" ] || return 0
    _webui_ensure_qr
    local now="" was="" _wp="" _wlp="" prog_dir="" unit_file="" tmp_unit=""
    local app_changed="no" unit_changed="no"
    now=$(godns_app_fingerprint "$GODNS_WEBUI_SRC") || now=""
    [ -n "$now" ] && now="${GODNS_VERSION:-}:${now}"
    was=$(config_get webui_app_fingerprint "") || was=""
    if [ -n "$now" ] && [ "$now" != "$was" ]; then
        app_changed="yes"
    fi

    prog_dir=$(cd "${GODNS_WEBUI_SRC}/.." 2>/dev/null && pwd) || prog_dir="${GODNS_INSTALLER_DIR:-/opt/godns-installer}"
    unit_file="${GODNS_WEBUI_UNIT_DIR}/${GODNS_WEBUI_UNIT}.service"
    tmp_unit=$(mktemp 2>/dev/null) || tmp_unit=""
    if [ -n "$tmp_unit" ]; then
        if _webui_render_unit "$prog_dir" > "$tmp_unit" 2>/dev/null; then
            if [ ! -f "$unit_file" ] || ! cmp -s "$tmp_unit" "$unit_file" 2>/dev/null; then
                unit_changed="yes"
            fi
        fi
        rm -f "$tmp_unit" 2>/dev/null || true
    fi

    if [ "$app_changed" != "yes" ] && [ "$unit_changed" != "yes" ]; then
        webui_issue_pending_password || true
        return 0
    fi

    log_info "$(t webui_app_updating)"
    if [ "$app_changed" = "yes" ]; then
        if [ -d "${GODNS_WEBUI_SRC}/static" ]; then
            local _stage="${GODNS_WEBUI_DIR}/.static.new.$$"
            rm -rf "$_stage" 2>/dev/null || true
            if ! cp -R "${GODNS_WEBUI_SRC}/static" "$_stage" 2>/dev/null; then
                rm -rf "$_stage" 2>/dev/null || true
                log_warning "$(t webui_app_update_failed)"
                return 1
            fi
            rm -rf "${GODNS_WEBUI_DIR}/static" 2>/dev/null || true
            mv "$_stage" "${GODNS_WEBUI_DIR}/static" 2>/dev/null || {
                rm -rf "$_stage" 2>/dev/null || true
                log_warning "$(t webui_app_update_failed)"
                return 1
            }
        fi
        if ! cp -R "${GODNS_WEBUI_SRC}/." "$GODNS_WEBUI_DIR/" 2>/dev/null; then
            log_warning "$(t webui_app_update_failed)"
            return 1
        fi
        local _pyf=""
        for _pyf in "${GODNS_WEBUI_SRC}"/*.py; do
            [ -f "$_pyf" ] || continue
            cp -f "$_pyf" "$GODNS_WEBUI_DIR/" 2>/dev/null || true
        done
        if [ -d "${GODNS_WEBUI_SRC}/static/setup" ]; then
            mkdir -p "${GODNS_WEBUI_DIR}/static/setup" 2>/dev/null || true
            cp -R "${GODNS_WEBUI_SRC}/static/setup/." "${GODNS_WEBUI_DIR}/static/setup/" 2>/dev/null || true
        fi
        if [ -d "${GODNS_SNI_APP_DIR:-${GODNS_DIR:-/opt/godns}/sni}" ] \
           || [ "$(config_get sni_proxy_enabled no 2>/dev/null || printf 'no')" = "yes" ]; then
            local _sni_sync_lib="${GODNS_LIB_DIR:-$(cd "$(dirname "${BASH_SOURCE[0]}")" 2>/dev/null && pwd)}/sni.sh"
            if ! declare -F sni_sync_app >/dev/null 2>&1 && [ -r "$_sni_sync_lib" ]; then
                # shellcheck source=/dev/null
                . "$_sni_sync_lib" || true
            fi
            if declare -F sni_sync_app >/dev/null 2>&1; then
                sni_sync_app || true
            fi
        fi
        config_set webui_app_fingerprint "$now" || true
    fi

    if [ "$unit_changed" = "yes" ]; then
        if _webui_write_unit "$prog_dir"; then
            if command -v systemctl >/dev/null 2>&1; then
                systemctl daemon-reload >/dev/null 2>&1 || true
            fi
        else
            log_warning "$(t webui_unit_failed)"
        fi
    fi

    webui_issue_pending_password || true

    _wp=$(config_get webui_port "") || _wp=""
    _wlp=$(config_get webui_local_port "") || _wlp=""
    if [ -n "$_wp" ] || [ -n "$_wlp" ]; then
        systemctl restart "$GODNS_WEBUI_UNIT" >/dev/null 2>&1 || true
    fi
    log_success "$(t webui_app_updated)"
    return 0
}

webui_restart() {
    if ! webui_installed; then
        log_warning "$(t webui_not_installed)"
        return 1
    fi
    if systemctl restart "$GODNS_WEBUI_UNIT" >/dev/null 2>&1; then
        log_success "$(t webui_restarted)"
        return 0
    fi
    log_error "$(t webui_restart_failed)"
    return 1
}

# Rotate the panel's own secret path (not DoH). Pass $1 == "no_restart" from
# bridge.sh: server.py re-reads webui_path live, and restarting from inside a
# bridge call would kill the HTTP worker before sending the response.
webui_rotate_panel_path() {
    local no_restart="${1:-}" p=""
    p=$(random_path 16) || p=""
    if [ -z "$p" ]; then
        log_error "$(t webui_path_failed)"
        return 1
    fi
    config_set webui_path "$p" || return 1
    if [ "$no_restart" != "no_restart" ] && webui_installed; then
        systemctl restart "$GODNS_WEBUI_UNIT" >/dev/null 2>&1 || true
    fi
    log_success "$(tf webui_panel_newpath_ok "$(webui_url)")" || true
    return 0
}

webui_reset_password() {
    local login="${1:-}" spy="" status_json="" pwd=""
    spy=$(_webui_server_py) || {
        log_error "$(tf webui_src_missing "$GODNS_WEBUI_SRC")"
        return 1
    }
    if [ -z "$login" ]; then
        status_json=$(GODNS_ETC="${GODNS_ETC:-/etc/godns}" \
                      GODNS_WEB_PASSWORD_FILE="$GODNS_WEB_PASSWORD_FILE" \
                      python3 "$spy" --password-status 2>/dev/null) || status_json=""
        if [ -n "$status_json" ]; then
            login=$(python3 -c 'import json,sys;print(json.loads(sys.argv[1]).get("login",""))' "$status_json" 2>/dev/null) || login=""
        fi
    fi
    if [ -z "$login" ]; then
        login=$(config_get webui_login "admin") || login="admin"
    fi
    [ -n "$login" ] || login="admin"
    if [[ ! "$login" =~ ^[A-Za-z0-9_.-]{3,32}$ ]]; then
        log_error "$(_webui_t webui_bad_login "Логин: 3–32 символа (латиница, цифры, . _ -)" "Login: 3–32 chars (A-Z, a-z, 0-9, . _ -)")"
        return 1
    fi
    pwd=$(random_path 20) || pwd=""
    if [ "${#pwd}" -lt 12 ]; then
        log_error "$(_webui_t webui_pwd_gen_failed "Не удалось сгенерировать пароль" "Failed to generate password")"
        return 1
    fi
    if ! _webui_set_password_via_py "$login" "$pwd"; then
        log_error "$(_webui_t webui_pwd_save_failed "Не удалось сохранить хеш пароля" "Failed to save password hash")"
        return 1
    fi
    config_set webui_login "$login" || true
    config_set webui_password_pending "no" || true
    WEBUI_LAST_GENERATED_LOGIN="$login"
    WEBUI_LAST_GENERATED_PASSWORD="$pwd"
    _webui_print_issued_password "$login" "$pwd"
    return 0
}

webui_set_login() {
    local login="${1:-}" spy=""
    if [[ ! "$login" =~ ^[A-Za-z0-9_.-]{3,32}$ ]]; then
        log_error "$(_webui_t webui_bad_login "Логин: 3–32 символа (латиница, цифры, . _ -)" "Login: 3–32 chars (A-Z, a-z, 0-9, . _ -)")"
        return 1
    fi
    if [ -s "$GODNS_WEB_PASSWORD_FILE" ]; then
        spy=$(_webui_server_py) || {
            log_error "$(tf webui_src_missing "$GODNS_WEBUI_SRC")"
            return 1
        }
        if ! GODNS_ETC="${GODNS_ETC:-/etc/godns}" \
             GODNS_WEB_PASSWORD_FILE="$GODNS_WEB_PASSWORD_FILE" \
             python3 "$spy" "--set-login=${login}" >/dev/null; then
            log_error "$(_webui_t webui_bad_login "Не удалось обновить логин" "Failed to update login")"
            return 1
        fi
    fi
    config_set webui_login "$login" || return 1
    log_success "$(_webui_tf webui_login_updated "Логин администратора: %s" "Admin login updated: %s" "$login")"
    return 0
}

webui_panel_set_access() {
    local pub_want="${1:-}" trust_want="${2:-}" no_restart="${3:-}"
    local prev_pub="" pub_port="" bind_ip=""
    prev_pub=$(config_get webui_public_enabled "yes") || prev_pub="yes"
    case "$pub_want" in
        yes|no) : ;;
        '') pub_want="$prev_pub" ;;
        *) log_error "$(t webui_bad_arg)"; return 1 ;;
    esac
    case "$trust_want" in
        yes|no) : ;;
        '') trust_want=$(config_get webui_trust_tunnel "no") || trust_want="no" ;;
        *) log_error "$(t webui_bad_arg)"; return 1 ;;
    esac

    config_set webui_public_enabled "$pub_want" || return 1
    config_set webui_trust_tunnel "$trust_want" || return 1

    _webui_fw_sync_port || true

    if [ "$no_restart" != "no_restart" ] && [ "$pub_want" != "$prev_pub" ] && webui_installed; then
        systemctl restart "$GODNS_WEBUI_UNIT" >/dev/null 2>&1 || true
    fi
    return 0
}

webui_toggle_public() {
    local want="${1:-}" cur=""
    cur=$(config_get webui_public_enabled "yes") || cur="yes"
    if [ -z "$want" ]; then
        if [ "$cur" = "no" ]; then want="yes"; else want="no"; fi
    fi
    webui_panel_set_access "$want" "" "" || return 1
    if [ "$want" = "yes" ]; then
        log_success "$(_webui_t webui_public_on "Доступ к панели по домену (HTTPS) включён" "HTTPS domain panel access enabled")"
    else
        log_success "$(_webui_t webui_public_off "Доступ к панели по домену (HTTPS) выключен (остаётся SSH-туннель)" "HTTPS domain panel access disabled (SSH tunnel remains active)")"
    fi
    return 0
}

webui_toggle_trust_tunnel() {
    local want="${1:-}" cur=""
    cur=$(config_get webui_trust_tunnel "no") || cur="no"
    if [ -z "$want" ]; then
        if [ "$cur" = "yes" ]; then want="no"; else want="yes"; fi
    fi
    webui_panel_set_access "" "$want" "no_restart" || return 1
    if [ "$want" = "yes" ]; then
        log_success "$(_webui_t webui_trust_on "Доверие SSH-туннелю 127.0.0.1 включено (вход без токена)" "Local SSH tunnel 127.0.0.1 trusted (tokenless access enabled)")"
    else
        log_success "$(_webui_t webui_trust_off "Внутри SSH-туннеля снова требуется токен или пароль" "Token or login required inside SSH tunnel")"
    fi
    return 0
}

# ── Panel Access Screen (Section 1: HTTPS domain, Section 2: SSH tunnel) ──
# Emergency token is printed ONLY here inside the operator's SSH session;
# it never enters service logs or browser API responses.
webui_show_access() {
    local url="" tok="" local_p="" pub_p="" pub_en="" trust_tun="" bind_ip="" _b6=""
    local dom="" cert="" cert_until="" cert_days="" has_cert="no"
    local spy="" pwd_json="" pwd_set="no" pwd_login="admin" pwd_upd=""
    local bot_cnt="0" ssh_p="22" srv_ip="" ssh_cmd="" bind_desc=""
    local svc_line="" cert_line="" pub_badge="" pwd_line="" bot_line="" mini_line=""

    if webui_installed; then
        webui_issue_pending_password || true
    fi

    print_header "$(t webui_access_title)"

    url=$(webui_url) || url=""
    local_p=$(config_get webui_local_port "8642") || local_p="8642"
    pub_p=$(config_get webui_port "") || pub_p=""
    pub_en=$(config_get webui_public_enabled "yes") || pub_en="yes"
    trust_tun=$(config_get webui_trust_tunnel "no") || trust_tun="no"
    bind_ip=$(_webui_effective_bind_ip) || bind_ip=""
    dom=$(config_get domain "") || dom=""
    cert=$(config_get cert_path "") || cert=""
    if [ -z "$cert" ] && [ -n "$dom" ] && [ -f "${LE_ROOT:-/etc/letsencrypt}/live/${dom}/fullchain.pem" ]; then
        cert="${LE_ROOT:-/etc/letsencrypt}/live/${dom}/fullchain.pem"
    fi
    if _webui_has_cert_and_domain; then
        has_cert="yes"
        if declare -F certs_expiry_iso >/dev/null 2>&1; then
            cert_until=$(certs_expiry_iso "$cert" 2>/dev/null) || cert_until=""
        fi
        if declare -F certs_days_left >/dev/null 2>&1; then
            cert_days=$(certs_days_left "$cert" 2>/dev/null) || cert_days=""
        fi
    fi

    if [ "$pub_en" != "no" ] && [ "$has_cert" = "yes" ]; then
        if [ "$bind_ip" = "none" ]; then
            _b6=$(_webui_effective_bind_ip6) || _b6=""
            bind_desc="[${_b6:-::}] + 127.0.0.1"
        else
            bind_desc="${bind_ip:-0.0.0.0} + 127.0.0.1"
        fi
    else
        bind_desc="127.0.0.1"
    fi
    if ! webui_installed; then
        svc_line="${DIM}○ $(t webui_state_not_installed)${NC}"
    elif webui_running; then
        svc_line="${GREEN}● $(t webui_state_on)${NC} ${DIM}(${GODNS_WEBUI_UNIT} · ${bind_desc})${NC}"
    else
        svc_line="${YELLOW}○ $(t webui_state_off)${NC} ${DIM}(${GODNS_WEBUI_UNIT})${NC}"
    fi
    kv_row "$(_webui_t webui_acc_service "Служба панели" "Panel service")" "$svc_line" 17

    if [ "$has_cert" = "yes" ]; then
        cert_line="${GREEN}● ${dom}${NC}"
        if [ -n "$cert_until" ] && [ -n "$cert_days" ] && [ "$cert_days" != "?" ]; then
            cert_line="${cert_line} ${DIM}(${cert_until}, ${cert_days}d)${NC}"
        elif [ -n "$cert_until" ]; then
            cert_line="${cert_line} ${DIM}(${cert_until})${NC}"
        fi
    else
        cert_line="${YELLOW}○ $(_webui_t webui_acc_nocert "нет домена/сертификата (работает локальный вход)" "no domain/certificate yet (local tunnel active)")${NC}"
    fi
    kv_row "$(_webui_t webui_acc_cert "Сертификат TLS" "TLS certificate")" "$cert_line" 17

    echo ""
    if [ "$pub_en" = "no" ]; then
        pub_badge="${YELLOW}[$(_webui_t webui_acc_off "ВЫКЛЮЧЕН" "DISABLED")]${NC}"
    elif [ "$has_cert" = "yes" ] && [ -n "$url" ]; then
        pub_badge="${GREEN}[✓ $(_webui_t webui_acc_on "ВКЛЮЧЁН" "ENABLED")${pub_p:+ :${pub_p}}]${NC}"
    else
        pub_badge="${YELLOW}[$(_webui_t webui_acc_wait_cert "ОЖИДАЕТ СЕРТИФИКАТ" "NEEDS CERTIFICATE")]${NC}"
    fi
    echo -e "  ${CYAN}${BOLD}── $(_webui_t webui_acc_sec_https "1. Вход через браузер по домену (HTTPS)" "1. Browser access via domain (HTTPS)") ──${NC}  ${pub_badge}"

    if [ -n "$url" ] && [ "$pub_en" != "no" ]; then
        kv_row "$(t webui_access_url)" "${WHITE}${url}${NC}" 17
    elif [ "$pub_en" = "no" ]; then
        kv_row "$(t webui_access_url)" "${DIM}$(_webui_t webui_acc_url_disabled "отключён оператором" "disabled by operator")${NC}" 17
    else
        kv_row "$(t webui_access_url)" "${DIM}$(t webui_access_url_none)${NC}" 17
    fi

    spy=$(_webui_server_py) || spy=""
    if [ -n "$spy" ]; then
        pwd_json=$(GODNS_ETC="${GODNS_ETC:-/etc/godns}" \
                   GODNS_WEB_PASSWORD_FILE="$GODNS_WEB_PASSWORD_FILE" \
                   python3 "$spy" --password-status 2>/dev/null) || pwd_json=""
        if [ -n "$pwd_json" ]; then
            pwd_set=$(python3 -c 'import json,sys;print("yes" if json.loads(sys.argv[1]).get("set") else "no")' "$pwd_json" 2>/dev/null) || pwd_set="no"
            pwd_login=$(python3 -c 'import json,sys;print(json.loads(sys.argv[1]).get("login","admin"))' "$pwd_json" 2>/dev/null) || pwd_login="admin"
            pwd_upd=$(python3 -c 'import json,sys;u=json.loads(sys.argv[1]).get("updated","");print(u[:10] if u else "")' "$pwd_json" 2>/dev/null) || pwd_upd=""
        fi
    fi
    if [ "$pwd_set" = "yes" ]; then
        pwd_line="${GREEN}● $(_webui_t webui_acc_active "активен" "active")${NC} · $(_webui_t webui_pwd_login_lbl "логин" "login"): ${WHITE}${pwd_login}${NC}"
        if [ -n "$pwd_upd" ]; then
            pwd_line="${pwd_line} ${DIM}(${pwd_upd})${NC}"
        fi
    else
        pwd_line="${YELLOW}○ $(_webui_t webui_acc_pwd_unset "не задан" "not set")${NC}"
    fi
    kv_row "$(_webui_t webui_acc_by_pwd "По паролю" "Password")" "$pwd_line" 17
    if [ -n "$WEBUI_LAST_GENERATED_PASSWORD" ]; then
        kv_row "$(_webui_t webui_pwd_pass_lbl "Новый пароль" "New password")" "${GREEN}${BOLD}${WEBUI_LAST_GENERATED_PASSWORD}${NC} ${DIM}(1x)${NC}" 17
        WEBUI_LAST_GENERATED_PASSWORD=""
    fi

    bot_cnt=$(_webui_bot_admins_count) || bot_cnt="0"
    if [ "${bot_cnt:-0}" -gt 0 ] 2>/dev/null; then
        bot_line="${GREEN}● $(_webui_tf webui_acc_bot_on "активен (админов: %s)" "active (admins: %s)" "$bot_cnt")${NC}"
        if [ "$pub_en" != "no" ] && [ "$has_cert" = "yes" ] && [ -n "$url" ]; then
            mini_line="${GREEN}● $(_webui_t webui_acc_active "активен" "active")${NC}"
        else
            mini_line="${DIM}○ $(_webui_t webui_acc_mini_need_https "требуется HTTPS-доступ с сертификатом" "requires HTTPS domain access")${NC}"
        fi
    else
        bot_line="${DIM}○ $(_webui_t webui_acc_bot_off "бот не подключён (на форме входа показан только пароль)" "bot not connected (login page shows password only)")${NC}"
        mini_line="${DIM}○ $(_webui_t webui_acc_mini_off "появится автоматически после привязки бота" "appears automatically once the bot is linked")${NC}"
    fi
    kv_row "$(_webui_t webui_acc_tg_code "Код в Telegram" "Telegram code")" "$bot_line" 17
    kv_row "Mini App" "$mini_line" 17

    echo ""
    echo -e "  ${CYAN}${BOLD}── $(_webui_t webui_acc_sec_local "2. Локальный вход по SSH-туннелю (аварийный, работает всегда)" "2. Local SSH tunnel access (emergency, always active)") ──${NC}"
    ssh_p=$(_webui_ssh_port) || ssh_p="22"
    srv_ip=""
    if [ -n "$bind_ip" ] && valid_ip4 "$bind_ip" && godns_ip_is_public "$bind_ip"; then
        srv_ip="$bind_ip"
    elif declare -F godns_public_ip >/dev/null 2>&1; then
        srv_ip=$(godns_public_ip 2>/dev/null) || srv_ip=""
    elif declare -F godns_effective_server_ip >/dev/null 2>&1; then
        srv_ip=$(godns_effective_server_ip) || srv_ip=""
    else
        srv_ip=$(get_server_ip) || srv_ip=""
    fi
    if [ -n "$srv_ip" ] && valid_ip4 "$srv_ip" && ! godns_ip_is_public "$srv_ip" && [ -n "$dom" ]; then
        srv_ip="$dom"
    fi
    [ -n "$srv_ip" ] || srv_ip="${dom:-SERVER_IP}"
    if [ -n "$local_p" ]; then
        if [ "$ssh_p" != "22" ]; then
            ssh_cmd="ssh -p ${ssh_p} -L ${local_p}:127.0.0.1:${local_p} root@${srv_ip}"
        else
            ssh_cmd="ssh -L ${local_p}:127.0.0.1:${local_p} root@${srv_ip}"
        fi
        kv_row "$(t webui_access_tunnel)" "${WHITE}${ssh_cmd}${NC}" 17
        tok=""
        if [ -r "$GODNS_WEBUI_TOKEN_FILE" ]; then
            tok=$(cat "$GODNS_WEBUI_TOKEN_FILE" 2>/dev/null) || tok=""
        fi
        if [ "$trust_tun" = "yes" ]; then
            kv_row "$(t webui_access_local)" "${WHITE}http://127.0.0.1:${local_p}/${NC}" 17
            if [ -n "$tok" ]; then
                kv_row "$(_webui_t webui_acc_tok_url "С токеном" "With token")" "${DIM}http://127.0.0.1:${local_p}/?token=${tok}${NC}" 17
            fi
            kv_row "$(_webui_t webui_acc_tokenless "Без токена" "Tokenless")" "${GREEN}$(_webui_t webui_acc_trust_yes "включено (доверие 127.0.0.1)" "enabled (127.0.0.1 trusted)")${NC}" 17
        else
            if [ -n "$tok" ]; then
                kv_row "$(t webui_access_local)" "${WHITE}http://127.0.0.1:${local_p}/?token=${tok}${NC}" 17
            else
                kv_row "$(t webui_access_local)" "${WHITE}http://127.0.0.1:${local_p}/${NC}" 17
            fi
            kv_row "$(_webui_t webui_acc_tokenless "Без токена" "Tokenless")" "${DIM}$(_webui_t webui_acc_trust_no "выключено (требуется ?token=… или вход)" "disabled (?token=… or login required)")${NC}" 17
        fi
    fi
    return 0
}

webui_status_line() {
    if ! webui_installed; then
        printf '%s' "$(t webui_state_not_installed)"
        return 0
    fi
    if webui_running; then
        printf '%s' "$(t webui_state_on)"
    else
        printf '%s' "$(t webui_state_off)"
    fi
    return 0
}

# ═══════════════════════════════════════════════════════════════════════
# НЕИНТЕРАКТИВНЫЕ ДЕЙСТВИЯ ДЛЯ МОСТА (и повторного применения)
# ═══════════════════════════════════════════════════════════════════════

# Хвост reconfigure() из godns.sh: права на ключ, реакция на перевыпуск,
# применение, файрвол, штамп. Функции godns.sh мосту недоступны (main там
# исполняется при source), поэтому логика повторена здесь — и ровно
# поэтому она обязана оставаться маленькой.
# Закрыть порты, с которых ушли. Только ПОСЛЕ открытия новых.
_webui_is_pre_deploy() {
    [ "${GODNS_SETUP_DEFER_APPLY:-0}" = "1" ] && return 0
    [ -z "$(config_get applied_fingerprint "")" ] && [ -z "$(config_get upstreams "")" ]
}

webui_apply() {
    if ! engine_is_installed; then
        log_dim "$(t reconf_not_installed)"
        return 0
    fi
    local dom="" cm="" rc=0 sni_en="" sni_active_svc="no" apply_ok="no" _sni_lib=""
    dom=$(config_get domain "") || dom=""
    cm=$(config_get cert_mode "") || cm=""
    if [ "$cm" = "ip" ]; then
        certs_grant_read_access "" "$(engine_service_user)" || rc=$?
        if [ "$rc" -eq 1 ]; then
            log_error "$(t deploy_cert_access_failed)"
            log_warning "$(t reconf_saved_not_applied)"
            return 1
        fi
        certs_setup_renewal_reaction "" "$(config_get cert_path "")" \
            || log_warning "$(t deploy_hook_failed)"
    elif [ -n "$dom" ]; then
        certs_grant_read_access "$dom" "$(engine_service_user)" || rc=$?
        if [ "$rc" -eq 1 ]; then
            log_error "$(t deploy_cert_access_failed)"
            log_warning "$(t reconf_saved_not_applied)"
            return 1
        fi
        certs_setup_renewal_reaction "$dom" "$(config_get cert_path "")" \
            || log_warning "$(t deploy_hook_failed)"
    fi
    sni_en=$(config_get sni_proxy_enabled "no" 2>/dev/null) || sni_en="no"
    if command -v systemctl >/dev/null 2>&1 \
       && systemctl is-active --quiet "${GODNS_SNI_UNIT:-godns-sni}" 2>/dev/null; then
        sni_active_svc="yes"
    fi
    if [ "$sni_en" = "yes" ] || [ "$sni_active_svc" = "yes" ]; then
        if ! declare -F sni_sync_after_reconfigure >/dev/null 2>&1; then
            _sni_lib="${GODNS_LIB_DIR:-$(cd "$(dirname "${BASH_SOURCE[0]}")" 2>/dev/null && pwd)}/sni.sh"
            if [ -r "$_sni_lib" ]; then
                # shellcheck source=/dev/null
                . "$_sni_lib" || true
            fi
        fi
    fi
    if { [ "$sni_en" = "yes" ] || [ "$sni_active_svc" = "yes" ]; } \
       && declare -F sni_sync_after_reconfigure >/dev/null 2>&1; then
        if sni_sync_after_reconfigure; then
            apply_ok="yes"
        fi
    elif engine_apply; then
        apply_ok="yes"
    fi
    if [ "$apply_ok" = "yes" ]; then
        # Общая логика — та же, что у SSH и бота (см. godns_fw_apply_ports).
        godns_fw_apply_ports || true
        godns_mark_applied
        if webui_installed; then
            webui_issue_pending_password || true
        fi
        log_success "$(t reconf_applied)"
        return 0
    fi
    log_error "$(t reconf_apply_failed)"
    log_warning "$(t reconf_saved_not_applied)"
    return 1
}

# Порт занят, но НАШИМ же dnsdist (или godns-sni на :443) — это не «занят»:
# при повторном применении порты держит наша работающая служба.
_webui_port_is_ours() {
    local owner="$1" unit="${2:-dnsdist}" main_pid="" sni_pid=""
    [ -n "$owner" ] || return 1
    if command -v systemctl >/dev/null 2>&1; then
        main_pid=$(systemctl show -p MainPID --value "$unit" 2>/dev/null) || main_pid=""
    fi
    main_pid="${main_pid//[[:space:]]/}"
    case "$main_pid" in
        ''|0|*[!0-9]*) ;;
        *)
            case "$owner" in *"pid=${main_pid}"*) return 0 ;; esac
            ;;
    esac
    if [ "$unit" = "dnsdist" ] || [ "$unit" = "${GODNS_SERVICE:-dnsdist}" ]; then
        if [ -n "${GODNS_SNI_PID:-}" ]; then
            sni_pid="$GODNS_SNI_PID"
        elif command -v systemctl >/dev/null 2>&1; then
            sni_pid=$(systemctl show -p MainPID --value "${GODNS_SNI_UNIT:-godns-sni}" 2>/dev/null) || sni_pid=""
        fi
        sni_pid="${sni_pid//[[:space:]]/}"
        case "$sni_pid" in
            ''|0|*[!0-9]*) ;;
            *)
                case "$owner" in *"pid=${sni_pid}"*) return 0 ;; esac
                ;;
        esac
    fi
    return 1
}

webui_set_ports() {
    local doh="$1" dot="$2" owner="" bip="" bip6="" p=""
    local -a checks=()
    if ! valid_port "$doh" || ! valid_port "$dot"; then
        log_error "$(t webui_bad_port)"
        return 1
    fi
    if [ "$doh" = "$dot" ]; then
        log_error "$(t webui_ports_equal)"
        return 1
    fi
    bip=$(config_get bind_ip "") || bip=""
    case "$bip" in ''|all|ALL|'*'|0.0.0.0) bip="" ;; none|NONE|off|OFF) bip="none" ;; esac
    bip6=$(config_get bind_ip6 "") || bip6=""
    bip6="${bip6#[}"; bip6="${bip6%]}"
    checks=("$doh")
    if [ "$(config_get dot_enabled "no")" = "yes" ]; then
        checks+=("$dot")
    fi
    for p in "${checks[@]}"; do
        if [ "$bip" != "none" ] && owner=$(_webui_foreign_port_owner "$p" "${bip:-0.0.0.0}" "dnsdist"); then
            log_error "$(tf ports_busy "$p" "$owner")"
            return 1
        fi
        if valid_ip6 "$bip6" && owner=$(_webui_foreign_port_owner "$p" "$bip6" "dnsdist"); then
            log_error "$(tf ports_busy "[${bip6}]:${p}" "$owner")"
            return 1
        fi
        if [ "$bip6" = "all" ] && owner=$(_webui_foreign_port_owner "$p" "::" "dnsdist"); then
            log_error "$(tf ports_busy "[::]:${p}" "$owner")"
            return 1
        fi
    done
    config_set doh_port_prev "$(config_get doh_port "")" || true
    config_set dot_port_prev "$(config_get dot_port "")" || true
    config_set doh_port "$doh" || return 1
    config_set dot_port "$dot" || return 1
    webui_apply
}

webui_set_dot() {
    local want="$1" port="" owner="" bip="" bip6=""
    case "$want" in yes|no) : ;; *) log_error "$(t webui_bad_arg)"; return 1 ;; esac
    if [ "$want" = "yes" ]; then
        port=$(config_get dot_port "853") || port="853"
        bip=$(config_get bind_ip "") || bip=""
        case "$bip" in ''|all|ALL|'*'|0.0.0.0) bip="" ;; none|NONE|off|OFF) bip="none" ;; esac
        bip6=$(config_get bind_ip6 "") || bip6=""
        bip6="${bip6#[}"; bip6="${bip6%]}"
        if [ "$bip" != "none" ] && owner=$(_webui_foreign_port_owner "$port" "${bip:-0.0.0.0}" "dnsdist"); then
            log_error "$(tf ports_busy "$port" "$owner")"
            return 1
        fi
        if valid_ip6 "$bip6" && owner=$(_webui_foreign_port_owner "$port" "$bip6" "dnsdist"); then
            log_error "$(tf ports_busy "[${bip6}]:${port}" "$owner")"
            return 1
        fi
        if [ "$bip6" = "all" ] && owner=$(_webui_foreign_port_owner "$port" "::" "dnsdist"); then
            log_error "$(tf ports_busy "[::]:${port}" "$owner")"
            return 1
        fi
        config_set dot_enabled "yes" || return 1
        config_set dot_port "$port" || return 1
        log_success "$(tf ports_dot_on "$port")"
    else
        config_set dot_enabled "no" || return 1
        log_success "$(t ports_dot_off)"
        log_dim "$(t ports_dot_android_lost)"
    fi
    webui_apply
}

# Смена секретного пути DoH: сначала применяем, потом объявляем успех —
# на провале откатываем путь (та же дисциплина, что rotate_path в godns.sh).
webui_rotate_path() {
    local p old
    old=$(config_get doh_path "") || old=""
    p=$(random_path 12) || p=""
    if [ -z "$p" ]; then
        log_error "$(t webui_path_failed)"
        return 1
    fi
    config_set doh_path "${p#/}" || return 1
    if engine_is_installed; then
        if ! engine_apply; then
            config_set doh_path "$old"
            log_error "$(t reconf_apply_failed)"
            log_warning "$(t ports_newpath_rolled_back)"
            return 1
        fi
        godns_mark_applied
    fi
    log_success "$(tf ports_newpath_ok "$p")"
    return 0
}

webui_set_upstreams() {
    local ids="$1" policy="$2" id
    case "$policy" in roundrobin|fastest) : ;; *) log_error "$(t webui_bad_policy)"; return 1 ;; esac
    [ -n "$ids" ] || { log_error "$(t webui_no_upstreams)"; return 1; }
    # ГРАБЛИ: printf '%s' без завершающего \n — последний id приходит в
    # read с кодом 1, цикл выходит, НЕ проверив его. Именно так «cloudflare,
    # evil» проскакивал бы валидацию. printf '%s\n' закрывает дыру.
    while IFS= read -r id; do
        [ -n "$id" ] || continue
        if ! prov_exists "$id"; then
            log_error "$(tf webui_unknown_upstream "$id")"
            return 1
        fi
    done < <(printf '%s\n' "$ids" | tr ',' '\n')
    # Через общую сборку: панель раньше писала ТОЛЬКО upstream_ids, движок
    # рендерил из старых канонических записей, и смена набора из панели не
    # доезжала до dnsdist вовсе — при бодром «апстримы применены».
    local skipped=""
    skipped=$(engine_upstreams_store "$ids") || {
        log_error "$(t prov_none_usable)"
        return 1
    }
    [ -n "$skipped" ] && log_warning "$(tf prov_skipped "$skipped")"
    config_set policy "$policy" || return 1
    if ! _webui_is_pre_deploy; then
        webui_apply
    fi
}

webui_service_restart() {
    engine_apply || return 1
    godns_mark_applied
    return 0
}

webui_cert_rehook() {
    local d
    d=$(config_get domain "") || d=""
    if [ -z "$d" ]; then
        log_warning "$(t cert_none_configured)"
        return 1
    fi
    if certs_setup_renewal_reaction "$d" "$(config_get cert_path "")"; then
        log_success "$(t cert_hook_ok)"
        return 0
    fi
    return 1
}

webui_cert_list_json() {
    local n=0 i=1 dom="" cert="" key="" raw_lbl="" lbl="" days="" sans="" usable="" raw_why="" why=""
    local cur_dom="" cur_cert="" sug="" rows_tsv=""
    certs_discover >/dev/null 2>&1 || true
    n="${#CERT_CANDIDATES[@]}"
    cur_dom=$(config_get domain "") || cur_dom=""
    cur_cert=$(config_get cert_path "") || cur_cert=""
    if declare -F certs_suggest_domain >/dev/null 2>&1; then
        sug=$(certs_suggest_domain 2>/dev/null) || sug=""
    fi
    while [ "$i" -le "$n" ]; do
        dom=$(certs_field "$i" 1) || dom=""
        cert=$(certs_field "$i" 2) || cert=""
        key=$(certs_field "$i" 3) || key=""
        raw_lbl=$(certs_field "$i" 4) || raw_lbl=""
        days=$(certs_field "$i" 5) || days=""
        sans=$(certs_field "$i" 6) || sans=""
        usable=$(certs_field "$i" 7) || usable=""
        raw_why=$(certs_field "$i" 8) || raw_why=""
        lbl=$(_certs_render_label "$raw_lbl") || lbl="$raw_lbl"
        if [ -n "$raw_why" ]; then
            why="$(t "$raw_why")"
        else
            why=""
        fi
        rows_tsv="${rows_tsv}${dom}"$'\t'"${cert}"$'\t'"${key}"$'\t'"${lbl}"$'\t'"${days}"$'\t'"${sans}"$'\t'"${usable}"$'\t'"${why}"$'\n'
        i=$((i+1))
    done
    GODNS_CL_CUR_DOM="$cur_dom" \
    GODNS_CL_CUR_CERT="$cur_cert" \
    GODNS_CL_SUG="$sug" \
    python3 -c '
import json, os, sys
cur_dom = os.environ.get("GODNS_CL_CUR_DOM", "")
cur_cert = os.environ.get("GODNS_CL_CUR_CERT", "")
sug = os.environ.get("GODNS_CL_SUG", "")
items = []
for raw in sys.stdin.read().splitlines():
    if not raw.strip():
        continue
    parts = raw.split("\t")
    while len(parts) < 8:
        parts.append("")
    dom, cert, key, lbl, days, sans, usable, why = parts[:8]
    san_list = [s.strip() for s in sans.split(",") if s.strip()]
    days_num = int(days) if days.lstrip("-").isdigit() else None
    is_cur = bool((cur_cert and cert == cur_cert) or (not cur_cert and cur_dom and dom.lower() == cur_dom.lower()))
    items.append({
        "domain": dom,
        "cert_path": cert,
        "key_path": key,
        "source": lbl,
        "days": days_num,
        "san": san_list,
        "usable": usable == "yes",
        "why": why,
        "current": is_cur,
    })
sys.stdout.write(json.dumps({
    "items": items,
    "current_domain": cur_dom,
    "current_cert_path": cur_cert,
    "suggested_domain": sug,
}, ensure_ascii=False) + "\n")
' <<< "$rows_tsv"
}

webui_cert_select() {
    local target="${1:-}" target_lc="" dom_lc="" n=0 i=1 dom="" cert="" key="" raw_lbl="" lbl="" usable="" raw_why=""
    local pick_idx=0 unusable_why="" old_dom="" old_cert="" old_key="" old_src="" old_owned="" new_owned="no"
    local old_cmode="" old_chost=""
    target="${target#"${target%%[![:space:]]*}"}"
    target="${target%"${target##*[![:space:]]}"}"
    if [ -z "$target" ]; then
        log_error "$(t webui_bad_arg)"
        return 1
    fi
    target_lc=$(printf '%s' "$target" | tr 'A-Z' 'a-z')
    certs_discover >/dev/null 2>&1 || true
    n="${#CERT_CANDIDATES[@]}"
    while [ "$i" -le "$n" ]; do
        dom=$(certs_field "$i" 1) || dom=""
        cert=$(certs_field "$i" 2) || cert=""
        usable=$(certs_field "$i" 7) || usable=""
        raw_why=$(certs_field "$i" 8) || raw_why=""
        dom_lc=$(printf '%s' "$dom" | tr 'A-Z' 'a-z')
        if [ "$cert" = "$target" ] || [ "$dom_lc" = "$target_lc" ]; then
            if [ "$usable" = "yes" ]; then
                pick_idx="$i"
                break
            elif [ -z "$unusable_why" ]; then
                if [ -n "$raw_why" ]; then
                    unusable_why="$(t "$raw_why")"
                else
                    unusable_why="unusable"
                fi
            fi
        fi
        i=$((i+1))
    done
    if [ "$pick_idx" -eq 0 ]; then
        if [ -n "$unusable_why" ]; then
            log_error "$(tf webui_cert_not_usable "$unusable_why")"
        else
            log_error "$(tf webui_cert_not_found "$target")"
        fi
        return 1
    fi
    dom=$(certs_field "$pick_idx" 1) || dom=""
    cert=$(certs_field "$pick_idx" 2) || cert=""
    key=$(certs_field "$pick_idx" 3) || key=""
    raw_lbl=$(certs_field "$pick_idx" 4) || raw_lbl=""
    lbl=$(_certs_render_label "$raw_lbl") || lbl="$raw_lbl"

    old_dom=$(config_get domain "") || old_dom=""
    old_cert=$(config_get cert_path "") || old_cert=""
    old_key=$(config_get key_path "") || old_key=""
    old_src=$(config_get cert_source "") || old_src=""
    old_owned=$(config_get cert_owned_by_godns "no") || old_owned="no"
    old_cmode=$(config_get cert_mode "") || old_cmode=""
    old_chost=$(config_get cert_host "") || old_chost=""
    if [ "$old_owned" = "yes" ] && [ "$old_cert" = "$cert" ]; then
        new_owned="yes"
    fi

    config_set domain "$dom" || return 1
    config_set cert_path "$cert" || return 1
    config_set key_path "$key" || return 1
    config_set cert_source "$lbl" || true
    config_set cert_owned_by_godns "$new_owned" || true
    config_set cert_mode "domain" || return 1
    config_set cert_host "" || true

    certs_setup_renewal_reaction "$dom" "$cert" >/dev/null 2>&1 || true

    if ! _webui_is_pre_deploy; then
        if ! webui_apply; then
            config_set domain "$old_dom" || true
            config_set cert_path "$old_cert" || true
            config_set key_path "$old_key" || true
            config_set cert_source "$old_src" || true
            config_set cert_owned_by_godns "$old_owned" || true
            config_set cert_mode "$old_cmode" || true
            config_set cert_host "$old_chost" || true
            if engine_is_installed; then
                engine_apply >/dev/null 2>&1 || true
                if declare -F engine_is_running >/dev/null 2>&1 && engine_is_running; then
                    godns_mark_applied
                fi
            fi
            return 1
        fi
    fi
    webui_sync_after_reconfigure "no_restart" || true
    log_success "$(tf webui_cert_selected_ok "$dom" "$lbl")"
    return 0
}

webui_cert_issue() {
    local domain="${1:-}" email="${GODNS_CERT_EMAIL:-${2:-}}" _fn="" ip="" bind_ip="" cand="" log="" cert="" key="" rc=0
    domain=$(printf '%s' "$domain" | tr -d '[:space:]' | tr 'A-Z' 'a-z')
    domain="${domain%.}"
    email=$(printf '%s' "$email" | tr -d '[:space:]')
    if [ -z "$domain" ] || ! valid_domain "$domain"; then
        log_error "$(tf issue_domain_bad "${domain:-?}")"
        return 1
    fi
    if [ -n "$email" ] && ! printf '%s' "$email" | grep -qE '^[^@[:space:]]+@[^@[:space:]]+\.[a-zA-Z]{2,}$'; then
        log_error "$(t issue_email_bad)"
        return 1
    fi
    if certs_lineage_exists "$domain"; then
        log_error "$(tf issue_lineage_exists "$domain")"
        return 1
    fi

    if declare -F certs_issue_noninteractive >/dev/null 2>&1; then
        _fn="certs_issue_noninteractive"
        "$_fn" "$domain" "$email" || return 1
        config_set cert_mode "domain" || return 1
        config_set cert_host "" || true
    else
        ip=$(godns_effective_server_ip) || ip=""
        if [ -n "$ip" ]; then
            certs_dns_points_here "$domain" "$ip" || rc=$?
            if [ "$rc" -ne 0 ]; then
                log_warning "$(tf issue_dns_mismatch "$domain" "${GODNS_DNS_SEEN:-?}" "$ip")"
            fi
        fi
        certs_install_certbot || return 1
        ISSUE_METHOD=""; ISSUE_WEBROOT=""; ISSUE_PORT80_OWNER=""
        bind_ip=$(godns_bind_ip) || bind_ip=""
        if ! port_in_use_on_ip 80 "$bind_ip"; then
            ISSUE_METHOD="standalone"
        else
            ISSUE_PORT80_OWNER=$(port_owner_on_ip 80 "$bind_ip") || ISSUE_PORT80_OWNER=""
            case "$ISSUE_PORT80_OWNER" in
                *nginx*|*apache*|*httpd*)
                    for cand in $(certs_nginx_roots) /var/www/certbot /var/www/html /usr/share/nginx/html /var/www; do
                        [ -d "$cand" ] || continue
                        if certs_probe_webroot "$domain" "$cand"; then
                            ISSUE_METHOD="webroot"
                            ISSUE_WEBROOT="$cand"
                            break
                        fi
                    done
                    ;;
            esac
        fi
        if [ -z "$ISSUE_METHOD" ]; then
            log_error "$(t issue_ch_none)"
            return 1
        fi
        _certs_certbot_args "$domain" "$email" || return 1
        mkdir -p "$GODNS_DIR" 2>/dev/null || true
        log="${GODNS_DIR}/certbot-issue.log"
        if ! : > "$log" 2>/dev/null; then
            log=$(godns_mktemp) || log="/tmp/godns-certbot.log"
        fi
        log_step "$(t issue_dryrun)"
        if ! certbot "${CERTBOT_ARGS[@]}" --dry-run >>"$log" 2>&1; then
            log_error "$(t issue_dryrun_failed)"
            tail -n 20 "$log" >&2 || true
            return 1
        fi
        log_step "$(tf issue_issuing "$domain")"
        if ! certbot "${CERTBOT_ARGS[@]}" >>"$log" 2>&1; then
            log_error "$(t issue_failed)"
            tail -n 20 "$log" >&2 || true
            return 1
        fi
        cert="${LE_ROOT}/live/${domain}/fullchain.pem"
        key="${LE_ROOT}/live/${domain}/privkey.pem"
        if [ ! -f "$cert" ] || [ ! -f "$key" ]; then
            log_error "$(tf issue_no_files "$cert")"
            return 1
        fi
        certs_enable_autorenew "$domain" || log_warning "$(t issue_autorenew_warn)"
        config_set domain "$domain" || return 1
        config_set cert_path "$cert" || return 1
        config_set key_path "$key" || return 1
        config_set cert_source "goDNS Pro (Let's Encrypt)" || true
        config_set cert_owned_by_godns "yes" || true
        config_set cert_mode "domain" || return 1
        config_set cert_host "" || true
        log_success "$(tf issue_ok "$domain")"
    fi

    if ! _webui_is_pre_deploy; then
        webui_apply || return 1
    fi
    webui_sync_after_reconfigure "no_restart" || true
    return 0
}

# Проверка снаружи БЕЗ bash-confirm: согласие «host:port уйдёт третьей
# стороне» уже дано вводом слова в браузере. Тело — selftest_external_check
# из lib/selftest.sh минус вопрос.
webui_external_check() {
    local rc=0
    print_header "$(t test_title_external)"
    if ! selftest_prepare; then
        return 1
    fi
    echo -e "  ${DIM}$(t test_ext_discloses)${NC}"
    echo -e "  ${DIM}$(t test_ext_no_secret)${NC}"
    ST_ALLOW_THIRDPARTY=1
    st_reset_tally
    ST_SUITE=()
    st_add st_chk_external_reach test_c_external_reach test_g_listen
    st_run_suite
    st_print_tally || rc=$?
    ST_ALLOW_THIRDPARTY=0
    cleanup_temp_files
    return "$rc"
}

# ═══════════════════════════════════════════════════════════════════════
# СВОИ АПСТРИМЫ — неинтерактивно, для моста панели и фасада бота
# ═══════════════════════════════════════════════════════════════════════
# Порядок шагов — тот же, что у SSH-экрана custom_upstream_add в godns.sh
# (он эталон): протокол → адрес → имя в IP → цена открытого :53 → живая
# проба → запись → включение в набор. Здесь он закреплён один раз, а не
# повторён в двух интерфейсах: панель и бот зовут ровно эти функции.
#
# Путь DoH приходит обычным позиционным параметром: аргументы bash-функции
# в /proc не видны. На границе процесса (bridge.sh, actions.sh) он ездит
# переменной окружения GODNS_CUSTOM_PATH, а не argv: /proc/<pid>/cmdline
# читает любой локальный пользователь, а у чужого резолвера путь может
# быть чужим секретом (второй goDNS как апстрим).
#
# В stdout — только машинный TSV «ключ<TAB>значение»; всё для человека —
# log_* в stderr. Сервер панели вынимает TSV-строки, остальное показывает.

# _webui_custom_resolve <proto> <host> <port>
#   stdout: ip<TAB>sni<TAB>port. rc 1 — отказ, причина уже напечатана.
#   IP берётся как есть; имя → valid_domain → godns_resolve_host, первый
#   адрес. Для dot/doh SNI обязан быть именем: по IP сертификат не
#   проверить, а проверка у своих включена всегда. Порт пустой →
#   853/443/53 по протоколу.
_webui_custom_resolve() {
    local proto="${1:-}" host="${2:-}" port="${3:-}" ip="" sni="" addrs=""
    case "$proto" in
        dot|doh|plain) ;;
        *) log_error "$(tf prov_custom_bad_proto "$proto")"; return 1 ;;
    esac
    if [ -z "$port" ]; then
        case "$proto" in dot) port=853 ;; doh) port=443 ;; *) port=53 ;; esac
    fi
    if ! valid_port "$port"; then
        log_error "$(tf prov_custom_bad_port "$port")"
        return 1
    fi
    if [ -z "$host" ] || [[ "$host" =~ [^A-Za-z0-9.:_-] ]]; then
        log_error "$(t ups_custom_bad_url)"
        return 1
    fi
    if valid_ip "$host"; then
        ip="$host"
        if [ "$proto" != "plain" ]; then sni="$host"; fi
    else
        if ! valid_domain "$host"; then
            log_error "$(t ups_custom_bad_url)"
            return 1
        fi
        log_info "$(tf ups_custom_resolving "$host")"
        addrs=$(godns_resolve_host "$host") || addrs=""
        if [ -z "$addrs" ]; then
            log_error "$(tf ups_custom_resolve_failed "$host")"
            return 1
        fi
        ip="${addrs%%$'\n'*}"
        log_dim "$(tf ups_custom_resolved "$host" "$(printf '%s' "$addrs" | tr '\n' ' ')")"
        sni="$host"
    fi
    # Для TLS с IP вместо имени сертификат проверить нельзя — сервер обязан
    # иметь имя. IP в SNI dnsdist примет, но валидация не пройдёт.
    if [ "$proto" != "plain" ] && valid_ip "$sni"; then
        log_error "$(tf prov_custom_bad_sni "$sni")"
        return 1
    fi
    printf '%s\t%s\t%s\n' "$ip" "$sni" "$port"
    return 0
}

# webui_custom_probe <proto> <host> <port> <path> <ack_plain yes|no>
#   stdout (TSV): ip, sni, port, private (yes|no — только plain),
#   needs_ack (yes), ok (yes|no), latency.
#   rc 0 — ответил;  rc 3 — не ответил (latency несёт причину: «— таймаут»,
#   «— TLS»…);  rc 4 — открытый DNS к публичному адресу без подтверждения:
#   проба НЕ выполнялась, ни один пакет не ушёл — цена названа ДО пробы,
#   как в SSH;  rc 1 — протокол/порт/имя/путь/SNI негодны или имя не
#   разрешилось.
webui_custom_probe() {
    local proto="${1:-}" host="${2:-}" port="${3:-}" path="${4:-}" ack="${5:-no}"
    local res="" rest="" ip="" sni="" private="" line="" url="" lat="" ok="yes"
    res=$(_webui_custom_resolve "$proto" "$host" "$port") || return 1
    # ГРАБЛИ: не `IFS=$'\t' read -r ip sni port`. Табуляция — пробельный
    # символ IFS, подряд идущие схлопываются, и у plain (sni пустой) порт
    # уезжал бы в sni. Расширение параметров пустое поле сохраняет.
    ip="${res%%$'\t'*}"; rest="${res#*$'\t'}"
    sni="${rest%%$'\t'*}"; port="${rest#*$'\t'}"

    if [ "$proto" = "doh" ]; then
        [ -n "$path" ] || path="/dns-query"
        case "$path" in /*) ;; *) path="/$path" ;; esac
        if ! _prov_valid_path "$path"; then
            log_error "$(tf prov_custom_bad_path "$path")"
            return 1
        fi
    else
        path=""
    fi

    # ── открытый :53 — цена названа до того, как ушёл первый пакет ──────
    if [ "$proto" = "plain" ]; then
        if godns_ip_is_private "$ip"; then
            private="yes"
            log_dim "$(t ups_custom_plain_private)"
        else
            private="no"
            if [ "$ack" != "yes" ]; then
                log_warning "$(t ups_custom_plain_public)"
                printf 'ip\t%s\nsni\t%s\nport\t%s\nprivate\tno\nneeds_ack\tyes\nok\t-\n' \
                    "$ip" "$sni" "$port"
                return 4
            fi
        fi
    fi

    # ── живая проба — строка кандидата та же, что у SSH-экрана ──────────
    case "$proto" in
        doh)
            url="https://${sni}"
            if [ "$port" != "443" ]; then url="${url}:${port}"; fi
            url="${url}${path}"
            line="probe|doh|${sni}||${url}|${ip}" ;;
        dot)   line="probe|dot|${sni}|${port}||${ip}" ;;
        plain) line="probe|plain|${ip}|${port}||${ip}" ;;
    esac
    log_info "$(t ups_custom_probing)"
    lat=$(bench_probe_line "$line") || ok="no"
    lat="${lat#"${lat%%[![:space:]]*}"}"
    if [ "$ok" = "yes" ]; then
        log_success "$(tf ups_custom_probe_result "$lat")"
    else
        log_warning "$(tf ups_custom_probe_failed "${lat:-?}")"
    fi
    printf 'ip\t%s\nsni\t%s\nport\t%s\n' "$ip" "$sni" "$port"
    if [ -n "$private" ]; then printf 'private\t%s\n' "$private"; fi
    printf 'ok\t%s\nlatency\t%s\n' "$ok" "$lat"
    if [ "$ok" = "yes" ]; then return 0; fi
    return 3
}

# webui_custom_add <proto> <host> <port> <path> <name> <enable yes|no> <ack_plain yes|no>
#   stdout: id<TAB>custom-…  rc 0 — записан (и применён, если enable=yes);
#   rc 1 — отказ: см. _webui_custom_resolve, дубль/предел (prov_custom_add),
#   открытый DNS к публичному адресу без подтверждения, набор не собрался.
#   Пробы здесь нет: интерфейс обязан был спросить webui_custom_probe до
#   записи — как SSH пробует до вопроса «добавить всё равно?».
webui_custom_add() {
    local proto="${1:-}" host="${2:-}" port="${3:-}" path="${4:-}" name="${5:-}"
    local enable="${6:-no}" ack="${7:-no}"
    local res="" rest="" ip="" sni="" id="" cur="" skipped=""
    res=$(_webui_custom_resolve "$proto" "$host" "$port") || return 1
    ip="${res%%$'\t'*}"; rest="${res#*$'\t'}"
    sni="${rest%%$'\t'*}"; port="${rest#*$'\t'}"
    # Серверное правило, а не галочка в JS: без явного ack открытый DNS к
    # публичному адресу не записывается — тот же confirm с умолчанием «нет»,
    # что у SSH, только ответ пришёл параметром.
    if [ "$proto" = "plain" ] && [ "$ack" != "yes" ] && ! godns_ip_is_private "$ip"; then
        log_error "$(t ups_custom_plain_public)"
        log_error "$(t webui_custom_need_ack)"
        return 1
    fi
    # Напрямую, не через `$( )`: в подоболочке таблица перечиталась бы
    # только там, а здесь осталась бы старой (см. prov_custom_add).
    prov_custom_add "$proto" "$ip" "$port" "$sni" "$path" "$name" >/dev/null || return 1
    id="$PROV_CUSTOM_LAST_ID"
    [ -n "$id" ] || return 1
    log_success "$(tf ups_custom_added "$(prov_name "$id")")"
    printf 'id\t%s\n' "$id"
    if [ "$enable" != "yes" ]; then
        log_dim "$(t webui_custom_enable_hint)"
        return 0
    fi
    cur=$(config_get upstream_ids "") || cur=""
    skipped=$(engine_upstreams_store "${cur}${cur:+,}${id}") || {
        log_error "$(t prov_none_usable)"
        return 1
    }
    if [ -n "$skipped" ]; then log_warning "$(tf prov_skipped "$skipped")"; fi
    webui_apply
}

# webui_custom_remove <id>
#   Единственный апстрим набора снять нельзя — правило проверяется ДО любой
#   записи, чтобы отказ ничего не оставил полусделанным. Не из набора →
#   службу не трогаем: «ничего не изменилось» — не повод применять.
webui_custom_remove() {
    local id="${1:-}" cur="" rest="" x="" shown=""
    if [ -z "$id" ] || ! prov_exists "$id" || [ "$(prov_field "$id" custom)" != "yes" ]; then
        log_error "$(tf webui_custom_unknown "${id:-?}")"
        return 1
    fi
    cur=$(config_get upstream_ids "") || cur=""
    for x in ${cur//,/ }; do
        if [ "$x" != "$id" ]; then rest="${rest}${rest:+,}${x}"; fi
    done
    if [ -n "$cur" ] && [ -z "$rest" ]; then
        log_error "$(t ups_custom_last_one)"
        return 1
    fi
    shown=$(prov_name "$id") || shown="$id"
    if ! prov_custom_remove "$id"; then
        log_error "$(tf webui_custom_unknown "$id")"
        return 1
    fi
    log_success "$(tf ups_custom_removed "$shown")"
    if [ "$rest" = "$cur" ]; then
        return 0
    fi
    engine_upstreams_store "$rest" >/dev/null || {
        log_error "$(t prov_none_usable)"
        return 1
    }
    webui_apply
}

# _webui_custom_addr <id> — «ip:port» / «[v6]:port» из первого bootstrap-
# адреса и dot_port записи (у своей это её порт, у каталога — порт DoT).
_webui_custom_addr() {
    local id="${1:-}" ip="" port=""
    ip=$(prov_bootstrap_first "$id" v4) || ip=""
    if [ -z "$ip" ]; then
        ip=$(prov_bootstrap_first "$id" v6) || ip=""
        if [ -n "$ip" ]; then ip="[${ip}]"; fi
    fi
    if [ -z "$ip" ]; then
        printf '%s' ""
        return 0
    fi
    port=$(prov_field "$id" dot_port) || port=""
    printf '%s:%s' "$ip" "${port:-853}"
    return 0
}

# webui_custom_list_tsv — свои апстримы машинному читателю. Первой строкой
# set_count<TAB>N — размер рабочего набора: боту он нужен для правила
# «единственный не снимать» ещё до вызова. Дальше по строке на запись:
# id, name, proto, addr, sni, in_set (yes|no). Путь DoH не печатается —
# он может быть чужим секретом, а вывод бота живёт на серверах Telegram.
webui_custom_list_tsv() {
    local cur="" n=0 x="" id="" name="" proto="" addr="" sni="" in_set=""
    cur=$(config_get upstream_ids "") || cur=""
    for x in ${cur//,/ }; do
        if [ -n "$x" ]; then n=$((n + 1)); fi
    done
    printf 'set_count\t%s\n' "$n"
    while IFS= read -r id; do
        [ -n "$id" ] || continue
        name=$(prov_name "$id") || name="$id"
        proto=$(prov_field "$id" proto) || proto=""
        addr=$(_webui_custom_addr "$id") || addr=""
        sni=""
        if [ "$proto" != "plain" ]; then
            sni=$(prov_field "$id" dot_host) || sni=""
        fi
        in_set="no"
        case ",${cur}," in *",${id},"*) in_set="yes" ;; esac
        printf '%s\t%s\t%s\t%s\t%s\t%s\n' \
            "$id" "$name" "${proto:-dot}" "$addr" "$sni" "$in_set"
    done < <(prov_custom_list)
    return 0
}

# Список копий машинному читателю: TSV имя/версия/дата/домен/размер/шифр.
webui_backup_list_tsv() {
    local files="" f ver date_str dom size enc
    files=$(godns_backup_files) || files=""
    [ -n "$files" ] || return 0
    while IFS= read -r f; do
        [ -n "$f" ] || continue
        ver=$(godns_backup_manifest_field "$f" godns_version "?") || ver="?"
        date_str=$(godns_backup_manifest_field "$f" created "?") || date_str="?"
        dom=$(godns_backup_manifest_field "$f" domain "") || dom=""
        size=$(_bk_size "$f") || size="?"
        enc="no"
        case "$f" in *.enc) enc="yes" ;; esac
        printf '%s\t%s\t%s\t%s\t%s\t%s\n' \
            "$(basename "$f")" "$ver" "$date_str" "$dom" "$size" "$enc"
    done <<EOF
$files
EOF
    return 0
}

# Каталог провайдеров машинному читателю: TSV для /api/upstreams.
# Поля: id, name, filter, filter_label, region, custom (yes|no), proto
# (пусто → dot), addr (_webui_custom_addr), sni (dot_host; у plain пусто).
# Путь DoH в каталог не попадает никогда. Регион — переводом, как в
# SSH-списке: сырой код «own» рядом с бейджем «свой» читался бы как ошибка.
webui_catalog_tsv() {
    local id name filt filt_label region custom proto addr sni
    while IFS= read -r id; do
        [ -n "$id" ] || continue
        name=$(prov_name "$id") || name="$id"
        filt=$(prov_field "$id" filter) || filt=""
        filt_label=$(prov_filter_text "$id") || filt_label=""
        region=$(prov_region_text "$id") || region=""
        custom=$(prov_field "$id" custom) || custom=""
        if [ "$custom" != "yes" ]; then custom="no"; fi
        proto=$(prov_field "$id" proto) || proto=""
        [ -n "$proto" ] || proto="dot"
        addr=$(_webui_custom_addr "$id") || addr=""
        sni=""
        if [ "$proto" != "plain" ]; then
            sni=$(prov_field "$id" dot_host) || sni=""
        fi
        printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\n' \
            "$id" "$name" "${filt:-none}" "$filt_label" "$region" \
            "$custom" "$proto" "$addr" "$sni"
    done < <(prov_menu_ids)
    return 0
}

# ═══════════════════════════════════════════════════════════════════════
# v1.1.0 BRIDGE ACTIONS: USERS, FILTERS, BIND IP / NETWORK, LIVE LOGS
# ═══════════════════════════════════════════════════════════════════════

webui_users_list_json() {
    users_ensure_init || return 1
    users_list_json
}

webui_user_get_json() {
    local uid="${1:-}"
    users_ensure_init || return 1
    users_get_json "$uid"
}

# webui_user_add <name> <filter_mode> <note>  (custom token in GODNS_USER_TOKEN env, NEVER argv!)
webui_user_add() {
    local name="${1:-}" fmode="${2:-global}" note="${3:-}"
    if [ "$#" -gt 3 ]; then
        log_error "webui_user_add: token must be passed via GODNS_USER_TOKEN env, never argv"
        return 1
    fi
    users_ensure_init || return 1
    USERS_LAST_ID=""
    users_add "$name" "$fmode" "$note" >/dev/null || return 1
    [ -n "$USERS_LAST_ID" ] || return 1
    printf 'id\t%s\n' "$USERS_LAST_ID"
    webui_apply
}

webui_user_update() {
    local uid="${1:-}" name="${2:-}" fmode="${3:-global}" note="${4:-}"
    users_ensure_init || return 1
    users_update "$uid" "$name" "$fmode" "$note" || return 1
    webui_apply
}

webui_user_toggle() {
    local uid="${1:-}" flag="${2:-}"
    users_ensure_init || return 1
    users_set_enabled "$uid" "$flag" || return 1
    webui_apply
}

# webui_user_rotate <id>  (optional custom token in GODNS_USER_TOKEN env, NEVER argv!)
webui_user_rotate() {
    local uid="${1:-}"
    if [ "$#" -gt 1 ]; then
        log_error "webui_user_rotate: token must be passed via GODNS_USER_TOKEN env, never argv"
        return 1
    fi
    users_ensure_init || return 1
    users_rotate_token "$uid" || return 1
    webui_apply
}

webui_user_remove() {
    local uid="${1:-}"
    users_ensure_init || return 1
    users_remove "$uid" || return 1
    webui_apply
}

# Write Apple .mobileconfig for _admin or u_... into $1 and print path on stdout.
webui_user_profile_write() {
    local out_file="${1:-}" uid="${2:-_admin}" ujson="" upath="" uname="" udothost=""
    [ -n "$out_file" ] || out_file="${GODNS_DIR:-/opt/godns}/godns-doh.mobileconfig"
    if [ "$uid" = "_admin" ] || [ -z "$uid" ]; then
        st_apple_profile_write "$out_file"
        return $?
    fi
    users_ensure_init || return 1
    ujson=$(users_get_json "$uid") || return 1
    upath=$(python3 -c 'import json,sys;print(json.loads(sys.argv[1]).get("path",""))' "$ujson" 2>/dev/null) || upath=""
    uname=$(python3 -c 'import json,sys;print(json.loads(sys.argv[1]).get("name",""))' "$ujson" 2>/dev/null) || uname=""
    udothost=$(users_dot_host "$uid" 2>/dev/null) || udothost=""
    [ -n "$upath" ] || return 1
    GODNS_MC_DOT_HOST="$udothost" st_apple_profile_write "$out_file" "$upath" "$uname"
}

webui_filters_status_json() {
    filters_status_json
}

webui_filters_custom_get() {
    filters_custom_get
}

webui_filters_settings() {
    local en="${1:-}" act="${2:-}" sched="${3:-}" cur_sched=""
    filters_ensure_init || return 1
    if [ -n "$en" ]; then
        filters_set_enabled "$en" || return 1
    fi
    if [ -n "$act" ]; then
        filters_set_action "$act" || return 1
    fi
    if [ -n "$sched" ]; then
        cur_sched=$(config_get filters_schedule "off") || cur_sched="off"
        if [ "$sched" != "$cur_sched" ]; then
            if command -v systemctl >/dev/null 2>&1; then
                filters_schedule_set "$sched" || return 1
            else
                case "$sched" in
                    off|6h|12h|24h) config_set filters_schedule "$sched" || return 1 ;;
                    *) log_error "$(t webui_bad_arg)"; return 1 ;;
                esac
            fi
        fi
    fi
    filters_compile || return 1
    webui_apply
}

webui_filters_source_toggle() {
    local sid="${1:-}" flag="${2:-}" is_preset="no" raw_cache=""
    filters_ensure_init || return 1
    case "$sid" in
        adguard-dns|oisd-small|oisd-big|stevenblack|hagezi-pro) is_preset="yes" ;;
    esac
    if [ "$is_preset" = "yes" ]; then
        filters_preset_toggle "$sid" "$flag" || return 1
    else
        filters_source_toggle "$sid" "$flag" || return 1
    fi
    raw_cache="${GODNS_FILTERS_LISTS_DIR:-${GODNS_ETC:-/etc/godns}/filters/lists}/${sid}.raw"
    if [ "$flag" = "yes" ] && [ ! -f "$raw_cache" ]; then
        filters_sync_all "$sid" || true
        if godns_config_drifted; then
            webui_apply || return 1
        fi
        return 0
    fi
    webui_apply
}

# webui_filters_source_add <name> <enable:yes|no>  (URL strictly in GODNS_FILTER_URL env!)
webui_filters_source_add() {
    local name="${1:-}" enable="${2:-yes}" new_id=""
    if [ "$#" -gt 2 ]; then
        log_error "$(t filters_url_in_argv)"
        return 1
    fi
    FILTERS_LAST_SOURCE_ID=""
    filters_source_add "$name" "$enable" >/dev/null || return 1
    new_id="$FILTERS_LAST_SOURCE_ID"
    [ -n "$new_id" ] || return 1
    printf 'id\t%s\n' "$new_id"
    if [ "$enable" = "yes" ]; then
        filters_sync_all "$new_id" || true
        if godns_config_drifted; then
            webui_apply || return 1
        fi
    fi
    return 0
}

webui_filters_source_remove() {
    local sid="${1:-}"
    filters_source_remove "$sid" || return 1
    webui_apply
}

# webui_filters_custom_set  (rules strictly in GODNS_FILTER_RULES_FILE env, ZERO argv!)
webui_filters_custom_set() {
    if [ "$#" -gt 0 ]; then
        log_error "$(t filters_rules_in_argv)"
        return 1
    fi
    filters_custom_set || return 1
    webui_apply
}

webui_filters_sync() {
    local sid="${1:-}" rc=0
    filters_sync_all "$sid" || rc=$?
    if godns_config_drifted; then
        webui_apply || return 1
    fi
    return "$rc"
}

webui_filters_test() {
    local dom="${1:-}"
    filters_test_domain --json "$dom"
}

webui_ip_map_json() {
    godns_ip_map_json "$@"
}

_webui_host_has_ip() {
    local want="${1:-}" map_json=""
    [ -n "$want" ] || return 0
    map_json=$(webui_ip_map_json 2>/dev/null) || map_json=""
    [ -n "$map_json" ] || return 0
    GODNS_WANT_IP="$want" GODNS_HAS_ADDR_ENV="${GODNS_IPMAP_ADDR_OUT+1}" python3 -c '
import ipaddress, json, os, sys
raw = sys.stdin.read()
try:
    doc = json.loads(raw)
except Exception:
    raise SystemExit(0)
ips = doc.get("ips") or []
if not ips and not os.environ.get("GODNS_HAS_ADDR_ENV"):
    raise SystemExit(0)
want = ipaddress.ip_address(os.environ["GODNS_WANT_IP"])
for item in ips:
    try:
        if ipaddress.ip_address(str(item.get("ip", ""))) == want:
            raise SystemExit(0)
    except ValueError:
        continue
raise SystemExit(1)
' <<< "$map_json"
}

webui_set_bind() {
    local raw_bip="${1:-}" raw_bip6="${2:-}" raw_wbip="${3:-}" raw_doh="${4:-}"
    local bip="" bip6="" wbip="" doh="" dot="" dot_on="" owner=""
    local old_bip="" old_bip6="" old_doh="" old_wbip="" old_bip_prev="" old_bip6_prev="" old_doh_prev=""
    local pub_port="" pub_en="" target_wb4="" target_wb6="" eff_dns6="" eff_wb6="" p="" chk_ip="" wbip_check=""
    local -a checks=()

    raw_bip="${raw_bip#[}"; raw_bip="${raw_bip%]}"
    case "$raw_bip" in
        ''|all|ALL|'*'|0.0.0.0) bip="" ;;
        none|NONE|off|OFF) bip="none" ;;
        *)
            if valid_ip6 "$raw_bip" && [ -z "$raw_bip6" ]; then
                bip="none"
                raw_bip6="$raw_bip"
            elif ! valid_ip4 "$raw_bip"; then
                log_error "$(_webui_tf webui_bad_bind_ip "Некорректный IPv4 привязки: %s" "Invalid IPv4 bind address: %s" "$raw_bip")"
                return 1
            else
                bip="$raw_bip"
            fi
            ;;
    esac
    raw_bip6="${raw_bip6#[}"; raw_bip6="${raw_bip6%]}"
    case "$raw_bip6" in
        '') bip6="" ;;
        none|NONE|off|OFF) bip6="none" ;;
        all|ALL|'*'|'::') bip6="all" ;;
        *)
            if ! valid_ip6 "$raw_bip6"; then
                log_error "$(_webui_tf webui_bad_bind_ip6 "Некорректный IPv6 привязки: %s" "Invalid IPv6 bind address: %s" "$raw_bip6")"
                return 1
            fi
            bip6="$raw_bip6"
            ;;
    esac
    if [ "$bip" = "none" ] && { [ -z "$bip6" ] || [ "$bip6" = "none" ]; }; then
        log_error "$(t webui_bind_both_none)"
        return 1
    fi

    raw_wbip="${raw_wbip#[}"; raw_wbip="${raw_wbip%]}"
    case "$raw_wbip" in
        '') wbip="" ;;
        all|ALL|'*'|0.0.0.0|'::') wbip="all" ;;
        *)
            if ! valid_ip "$raw_wbip"; then
                log_error "$(_webui_tf webui_bad_bind_ip "Некорректный IP панели: %s" "Invalid panel bind IP: %s" "$raw_wbip")"
                return 1
            fi
            wbip="$raw_wbip"
            wbip_check="$raw_wbip"
            ;;
    esac

    for chk_ip in "$bip" "$bip6" "$wbip_check"; do
        case "$chk_ip" in ''|none|all) continue ;; esac
        if ! _webui_host_has_ip "$chk_ip"; then
            log_error "$(_webui_tf webui_bind_ip_not_on_host "Адрес %s не назначен этому серверу" "IP address %s is not assigned to this host" "$chk_ip")"
            return 1
        fi
    done

    old_doh=$(config_get doh_port "443") || old_doh="443"
    if [ -n "$raw_doh" ]; then
        if ! valid_port "$raw_doh"; then
            log_error "$(t webui_bad_port)"
            return 1
        fi
        doh="$raw_doh"
    else
        doh="$old_doh"
    fi
    dot=$(config_get dot_port "853") || dot="853"
    if [ "$doh" = "$dot" ]; then
        log_error "$(t webui_ports_equal)"
        return 1
    fi

    checks=("$doh")
    dot_on=$(config_get dot_enabled "no") || dot_on="no"
    if [ "$dot_on" = "yes" ]; then
        checks+=("$dot")
    fi
    for p in "${checks[@]}"; do
        if [ "$bip" != "none" ] && owner=$(_webui_foreign_port_owner "$p" "${bip:-0.0.0.0}" "dnsdist"); then
            log_error "$(tf ports_busy "$p" "$owner")"
            return 1
        fi
        if valid_ip6 "$bip6" && owner=$(_webui_foreign_port_owner "$p" "$bip6" "dnsdist"); then
            log_error "$(tf ports_busy "[${bip6}]:${p}" "$owner")"
            return 1
        fi
        if [ "$bip6" = "all" ] && owner=$(_webui_foreign_port_owner "$p" "::" "dnsdist"); then
            log_error "$(tf ports_busy "[::]:${p}" "$owner")"
            return 1
        fi
    done

    pub_port=$(config_get webui_port "") || pub_port=""
    pub_en=$(config_get webui_public_enabled "yes") || pub_en="yes"
    if valid_port "$pub_port" && [ "$pub_en" != "no" ]; then
        if [ "$wbip" = "all" ]; then
            target_wb4=""
            target_wb6="all"
        elif valid_ip4 "$wbip"; then
            target_wb4="$wbip"
            if [ "$wbip" = "$bip" ] && valid_ip6 "$bip6"; then
                target_wb6="$bip6"
            else
                target_wb6="none"
            fi
        elif valid_ip6 "$wbip"; then
            target_wb4="none"
            target_wb6="$wbip"
        else
            target_wb4="$bip"
            target_wb6="$bip6"
        fi
        eff_dns6="$bip6"
        if [ -z "$eff_dns6" ]; then
            if [ -z "$bip" ]; then eff_dns6="all"; else eff_dns6="none"; fi
        fi
        eff_wb6="$target_wb6"
        if [ -z "$eff_wb6" ]; then
            if [ -z "$target_wb4" ]; then eff_wb6="all"; else eff_wb6="none"; fi
        fi
        if [ "$pub_port" = "$doh" ] || { [ "$dot_on" = "yes" ] && [ "$pub_port" = "$dot" ]; }; then
            if [ "$target_wb4" != "none" ] && [ "$bip" != "none" ] \
               && { [ -z "$target_wb4" ] || [ -z "$bip" ] || [ "$target_wb4" = "$bip" ]; }; then
                log_error "$(tf ports_busy "$pub_port" "dnsdist")"
                return 1
            fi
            if [ "$eff_wb6" != "none" ] && [ "$eff_dns6" != "none" ] \
               && { [ "$eff_wb6" = "all" ] || [ "$eff_dns6" = "all" ] || [ "$eff_wb6" = "$eff_dns6" ]; }; then
                log_error "$(tf ports_busy "$pub_port" "dnsdist")"
                return 1
            fi
        fi
        if [ "$target_wb4" != "none" ] && owner=$(_webui_foreign_port_owner "$pub_port" "${target_wb4:-0.0.0.0}" "$GODNS_WEBUI_UNIT"); then
            log_error "$(tf ports_busy "$pub_port" "$owner")"
            return 1
        fi
        if valid_ip6 "$target_wb6" && owner=$(_webui_foreign_port_owner "$pub_port" "$target_wb6" "$GODNS_WEBUI_UNIT"); then
            log_error "$(tf ports_busy "[${target_wb6}]:${pub_port}" "$owner")"
            return 1
        fi
    fi

    old_bip=$(config_get bind_ip "") || old_bip=""
    old_bip6=$(config_get bind_ip6 "") || old_bip6=""
    old_wbip=$(config_get webui_bind_ip "") || old_wbip=""
    old_bip_prev=$(config_get bind_ip_prev "") || old_bip_prev=""
    old_bip6_prev=$(config_get bind_ip6_prev "") || old_bip6_prev=""
    old_doh_prev=$(config_get doh_port_prev "") || old_doh_prev=""
    local old_cm="" old_chost="" new_chost="" old_cpath="" old_kpath="" new_cpath="" new_kpath=""
    local _ip_base="" _self_base="" _ip_match=""
    old_cm=$(config_get cert_mode "") || old_cm=""
    old_chost=$(config_get cert_host "") || old_chost=""
    old_cpath=$(config_get cert_path "") || old_cpath=""
    old_kpath=$(config_get key_path "") || old_kpath=""

    config_set bind_ip_prev "${old_bip:-all}" || true
    config_set bind_ip6_prev "$old_bip6" || true
    config_set doh_port_prev "$old_doh" || true
    config_set bind_ip "$bip" || return 1
    config_set bind_ip6 "$bip6" || return 1
    config_set webui_bind_ip "$wbip" || return 1
    config_set doh_port "$doh" || return 1
    if [ "$old_cm" = "ip" ]; then
        if valid_ip4 "$bip"; then
            new_chost="$bip"
        elif [ "$bip" = "none" ] && valid_ip6 "$bip6"; then
            new_chost="$bip6"
        fi
        if [ -n "$new_chost" ] && [ "$new_chost" != "$old_chost" ]; then
            config_set cert_host "$new_chost" || true
            if [ "${GODNS_SKIP_ACME:-0}" != "1" ] && declare -F ipcert_issue >/dev/null 2>&1; then
                ipcert_issue --ip "$new_chost" --self-signed-fallback --json >/dev/null 2>&1 || true
            elif declare -F ipcert_ensure_self >/dev/null 2>&1; then
                ipcert_ensure_self --ip "$new_chost" >/dev/null 2>&1 || true
            fi
            _ip_base="${GODNS_ETC:-/etc/godns}/tls/ip/current"
            _self_base="${GODNS_ETC:-/etc/godns}/tls/self"
            if [ -r "${_ip_base}/fullchain.pem" ] && [ -r "${_ip_base}/privkey.pem" ]; then
                _ip_match=$(python3 -c '
import ipaddress, json, subprocess, sys
want_raw, crt, meta = sys.argv[1], sys.argv[2], sys.argv[3]
try:
    want = str(ipaddress.ip_address(want_raw))
except ValueError:
    want = want_raw
try:
    p = subprocess.run(["openssl", "x509", "-in", crt, "-noout", "-ext", "subjectAltName"], capture_output=True, text=True, timeout=5)
    if p.returncode == 0 and p.stdout:
        for tok in p.stdout.replace(",", "\n").splitlines():
            t = tok.strip()
            if t.startswith("IP Address:"):
                cand = t.split("IP Address:", 1)[1].strip()
                try:
                    if str(ipaddress.ip_address(cand)) == want:
                        print("yes"); sys.exit(0)
                except ValueError:
                    if cand == want:
                        print("yes"); sys.exit(0)
        print("no"); sys.exit(0)
except Exception:
    pass
try:
    d = json.load(open(meta, encoding="utf-8", errors="ignore"))
    if isinstance(d, dict) and d.get("ip"):
        cand = str(d.get("ip")).strip()
        try:
            cand = str(ipaddress.ip_address(cand))
        except ValueError:
            pass
        print("yes" if cand == want else "no"); sys.exit(0)
except Exception:
    pass
print("no")
' "$new_chost" "${_ip_base}/fullchain.pem" "${GODNS_ETC:-/etc/godns}/tls/ip/meta.json" 2>/dev/null) || _ip_match="no"
                if [ "$_ip_match" = "yes" ]; then
                    new_cpath="${_ip_base}/fullchain.pem"
                    new_kpath="${_ip_base}/privkey.pem"
                fi
            fi
            if [ -z "$new_cpath" ] && [ -r "${_self_base}/fullchain.pem" ] && [ -r "${_self_base}/privkey.pem" ]; then
                new_cpath="${_self_base}/fullchain.pem"
                new_kpath="${_self_base}/privkey.pem"
            fi
            if [ -n "$new_cpath" ] && [ -n "$new_kpath" ]; then
                config_set cert_path "$new_cpath" || true
                config_set key_path "$new_kpath" || true
            fi
        fi
    fi

    if ! webui_apply; then
        config_set bind_ip "$old_bip" || true
        config_set bind_ip6 "$old_bip6" || true
        config_set webui_bind_ip "$old_wbip" || true
        config_set doh_port "$old_doh" || true
        config_set bind_ip_prev "$old_bip_prev" || true
        config_set bind_ip6_prev "$old_bip6_prev" || true
        config_set doh_port_prev "$old_doh_prev" || true
        if [ "$old_cm" = "ip" ] && [ -n "$new_chost" ] && [ "$new_chost" != "$old_chost" ]; then
            config_set cert_host "$old_chost" || true
            if [ -n "$new_cpath" ] || [ -n "$new_kpath" ]; then
                config_set cert_path "$old_cpath" || true
                config_set key_path "$old_kpath" || true
            fi
        fi
        if engine_is_installed; then
            engine_apply >/dev/null 2>&1 || true
            if declare -F engine_is_running >/dev/null 2>&1 && engine_is_running; then
                godns_mark_applied
            fi
        fi
        return 1
    fi

    webui_sync_after_reconfigure "no_restart" || true
    return 0
}

webui_set_ratelimit() {
    local qps="${1:-}"
    case "$qps" in
        ''|*[!0-9]*) log_error "$(t webui_bad_arg)"; return 1 ;;
    esac
    if [ "${#qps}" -gt 6 ]; then
        log_error "$(t webui_bad_arg)"
        return 1
    fi
    qps=$((10#$qps))
    if [ "$qps" -lt 0 ] || [ "$qps" -gt 100000 ]; then
        log_error "$(t webui_bad_arg)"
        return 1
    fi
    config_set ratelimit_qps "$qps" || return 1
    webui_apply
}

webui_logs_status_json() {
    local qstate="unknown" budget="" servers="" feed="" mon_py="" _ls_tmp=""
    local _p_q="" _p_b="" _p_s="" _p_f=""
    _ls_tmp=$(mktemp -d "${TMPDIR:-/tmp}/godns-ls.XXXXXX" 2>/dev/null) || _ls_tmp=""
    if [ -n "$_ls_tmp" ]; then
        chmod 700 "$_ls_tmp" 2>/dev/null || true
        if declare -F engine_query_log_state >/dev/null 2>&1; then
            ( engine_query_log_state 2>/dev/null > "$_ls_tmp/q" || true ) &
            _p_q=$!
        fi
        if declare -F godns_logs_report >/dev/null 2>&1; then
            ( godns_logs_report > "$_ls_tmp/b" 2>&1 || true ) &
            _p_b=$!
        fi
        if declare -F dnsdist_is_running >/dev/null 2>&1 \
           && declare -F dnsdist_console_configured >/dev/null 2>&1 \
           && declare -F dnsdist_console >/dev/null 2>&1; then
            if dnsdist_is_running && dnsdist_console_configured; then
                (
                    if dnsdist_console 'showServers()' >/dev/null 2>&1; then
                        printf '%s' "${DNSDIST_CONSOLE_OUTPUT:-}"
                    fi
                ) > "$_ls_tmp/s" &
                _p_s=$!
                (
                    if dnsdist_console "grepq('', 50)" >/dev/null 2>&1; then
                        printf '%s' "${DNSDIST_CONSOLE_OUTPUT:-}"
                    fi
                ) > "$_ls_tmp/f" &
                _p_f=$!
            fi
        fi
        [ -n "$_p_q" ] && wait "$_p_q" || true
        [ -n "$_p_b" ] && wait "$_p_b" || true
        [ -n "$_p_s" ] && wait "$_p_s" || true
        [ -n "$_p_f" ] && wait "$_p_f" || true
        [ -f "$_ls_tmp/q" ] && qstate=$(cat "$_ls_tmp/q") || qstate="unknown"
        [ -f "$_ls_tmp/b" ] && budget=$(cat "$_ls_tmp/b") || budget=""
        [ -f "$_ls_tmp/s" ] && servers=$(cat "$_ls_tmp/s") || servers=""
        [ -f "$_ls_tmp/f" ] && feed=$(cat "$_ls_tmp/f") || feed=""
        rm -rf "$_ls_tmp" 2>/dev/null || true
    else
        if declare -F engine_query_log_state >/dev/null 2>&1; then
            qstate=$(engine_query_log_state 2>/dev/null) || qstate="unknown"
        fi
        if declare -F godns_logs_report >/dev/null 2>&1; then
            budget=$(godns_logs_report 2>&1) || budget=""
        fi
        if declare -F dnsdist_is_running >/dev/null 2>&1 \
           && declare -F dnsdist_console_configured >/dev/null 2>&1 \
           && declare -F dnsdist_console >/dev/null 2>&1; then
            if dnsdist_is_running && dnsdist_console_configured; then
                if dnsdist_console 'showServers()' >/dev/null 2>&1; then
                    servers="${DNSDIST_CONSOLE_OUTPUT:-}"
                fi
                if dnsdist_console "grepq('', 50)" >/dev/null 2>&1; then
                    feed="${DNSDIST_CONSOLE_OUTPUT:-}"
                fi
            fi
        fi
    fi
    case "$qstate" in on|off|unknown) : ;; *) qstate="unknown" ;; esac
    mon_py="${GODNS_LIB_DIR:-$(cd "$(dirname "${BASH_SOURCE[0]}")" 2>/dev/null && pwd)}/monitor.py"
    GODNS_LS_QSTATE="$qstate" \
    GODNS_LS_BUDGET="$budget" \
    GODNS_LS_SERVERS="$servers" \
    GODNS_LS_FEED="$feed" \
    GODNS_LS_MON_PY="$mon_py" \
    python3 - <<'PY'
import importlib.util, json, os, re, sys

ansi_re = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
qstate = os.environ.get("GODNS_LS_QSTATE", "unknown")
raw_budget = os.environ.get("GODNS_LS_BUDGET", "")
budget = "\n".join(ansi_re.sub("", ln) for ln in raw_budget.splitlines()).strip()
servers_txt = os.environ.get("GODNS_LS_SERVERS", "")
feed_txt = os.environ.get("GODNS_LS_FEED", "")
mon_path = os.environ.get("GODNS_LS_MON_PY", "")

recent = []
if feed_txt.strip() and mon_path and os.path.isfile(mon_path):
    try:
        spec = importlib.util.spec_from_file_location("godns_mon", mon_path)
        mon = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mon)
        servers = mon.parse_servers(servers_txt)
        by_addr = {s["address"]: s["name"] for s in servers if s.get("address")}
        exchanges = mon.pair_exchanges(mon.parse_feed(feed_txt))
        for ex in reversed(exchanges[-40:]):
            ago = float(ex.get("ago") or 0.0)
            age_str = ("%.1fs" % ago) if ago < 60 else ("%dm%ds" % (int(ago) // 60, int(ago) % 60))
            client = (ex.get("client") or "").rsplit(":", 1)[0]
            srv = ex.get("server") or ""
            low = srv.lower()
            if not ex.get("answered"):
                up = "..." if ago < 2.0 else "Timeout"
                rc_txt = "—"
                lat_ms = "—"
            elif any(m in low for m in mon.CACHE_MARKERS) or not srv:
                up = "Cache"
                rc_txt = mon.short_rcode(ex.get("rcode", ""))
                lat_ms = mon.fmt_ms(ex.get("lat"))
            else:
                up = by_addr.get(srv, srv)
                rc_txt = mon.short_rcode(ex.get("rcode", ""))
                lat_ms = mon.fmt_ms(ex.get("lat"))
            recent.append({
                "age": age_str,
                "client": client,
                "name": (ex.get("name") or "").rstrip("."),
                "type": ex.get("qtype") or "",
                "server": up,
                "rcode": rc_txt,
                "lat_ms": lat_ms,
            })
    except Exception:
        recent = []

sys.stdout.write(json.dumps({
    "query_log": qstate,
    "budget_report": budget,
    "recent_queries": recent,
}, ensure_ascii=False) + "\n")
PY
}

webui_set_querylog() {
    local want="${1:-}" mins="${DNSDIST_QLOG_MINUTES:-15}" rc=0
    case "$want" in
        yes|no) : ;;
        *) log_error "$(t webui_bad_arg)"; return 1 ;;
    esac
    if [ "$want" = "no" ]; then
        engine_query_log_disable
        return $?
    fi
    if ! declare -F dnsdist_is_running >/dev/null 2>&1 || ! dnsdist_is_running; then
        log_warning "$(t mon_not_running)"
        return 1
    fi
    if ! declare -F dnsdist_console_configured >/dev/null 2>&1 || ! dnsdist_console_configured; then
        log_error "$(t mon_no_console)"
        return 1
    fi
    dnsdist_console 'setVerbose(true)' || rc=$?
    if [ "$rc" -ne 0 ]; then
        log_error "$(t qlog_failed)"
        return 1
    fi
    if declare -F dnsdist_query_log_arm_timeout >/dev/null 2>&1 && dnsdist_query_log_arm_timeout "$mins"; then
        log_success "$(tf qlog_enabled "$mins")"
    else
        log_success "$(t qlog_enabled_no_timer)"
    fi
    return 0
}

# ═══════════════════════════════════════════════════════════════════════
# Quick-Setup Bridge Actions (K-3 Browser Wizard)
# ═══════════════════════════════════════════════════════════════════════
webui_setup_scan_certs_json() {
    local cl_json="" ip_json="{}"
    cl_json=$(webui_cert_list_json 2>/dev/null) || cl_json='{"items":[]}'
    if declare -F ipcert_status_json >/dev/null 2>&1; then
        ip_json=$(ipcert_status_json 2>/dev/null) || ip_json='{}'
    fi
    GODNS_SC_CL="$cl_json" \
    GODNS_SC_IP="$ip_json" \
    GODNS_SC_ETC="${GODNS_ETC:-/etc/godns}" \
    python3 - <<'PY'
import json, os, sys
from pathlib import Path
try:
    cl = json.loads(os.environ.get("GODNS_SC_CL") or "{}")
except ValueError:
    cl = {}
try:
    ipst = json.loads(os.environ.get("GODNS_SC_IP") or "{}")
except ValueError:
    ipst = {}
etc = Path(os.environ.get("GODNS_SC_ETC", "/etc/godns"))
out = {
    "certs": cl.get("items") or [],
    "current_domain": cl.get("current_domain") or "",
    "current_cert_path": cl.get("current_cert_path") or "",
    "suggested_domain": cl.get("suggested_domain") or "",
    "ip_cert": ipst,
    "has_ip_cert": (etc / "tls" / "ip" / "current" / "fullchain.pem").is_file(),
    "has_self_cert": (etc / "tls" / "self" / "fullchain.pem").is_file(),
}
sys.stdout.write(json.dumps(out, ensure_ascii=False) + "\n")
PY
}

webui_setup_issue_domain() {
    local domain="${1:-}"
    if [ -z "$domain" ]; then
        log_error "$(t webui_bad_arg)"
        return 1
    fi
    if ! webui_cert_issue "$domain"; then
        return 1
    fi
    config_set cert_mode "domain" || true
    config_set cert_host "" || true
    return 0
}

webui_setup_issue_ip() {
    local ip="${1:-}" staging="${2:-no}" fallback="${3:-yes}"
    local -a args=()
    if ! declare -F ipcert_issue >/dev/null 2>&1; then
        printf '{"ok":false,"reason":"ipcert_unavailable","text":"lib/ipcert.sh not loaded"}\n'
        return 1
    fi
    args=(--json)
    if [ -n "$ip" ]; then
        args+=(--ip "$ip")
    fi
    if [ "$staging" = "yes" ]; then
        args+=(--staging)
    fi
    if [ "$fallback" = "yes" ]; then
        args+=(--self-signed-fallback)
    fi
    ipcert_issue "${args[@]}"
}

webui_setup_deploy() {
    local cm="" doh_path="" doh_port="" dot_port="" ups="" rc=0
    printf '@STEP:engine:wait:Checking dnsdist installation\n'
    if ! engine_is_installed; then
        if ! engine_install; then
            printf '@STEP:engine:err:%s\n' "${DNSDIST_INSTALL_ERR_REASON:-Failed to install dnsdist}"
            log_error "$(_webui_t webui_setup_deploy_failed "Не удалось развернуть dnsdist." "Failed to deploy dnsdist.")"
            return 1
        fi
    fi
    printf '@STEP:engine:ok:dnsdist installed\n'

    doh_path=$(config_get doh_path "") || doh_path=""
    if [ -z "$doh_path" ]; then
        doh_path=$(random_path 16) || doh_path="dns-query"
        config_set doh_path "${doh_path#/}" || true
    fi
    doh_port=$(config_get doh_port "") || doh_port=""
    if [ -z "$doh_port" ]; then
        config_set doh_port "443" || true
    fi
    dot_port=$(config_get dot_port "") || dot_port=""
    if [ -z "$dot_port" ]; then
        config_set dot_port "853" || true
    fi
    ups=$(config_get upstreams "") || ups=""
    if [ -z "$ups" ]; then
        if declare -F engine_upstreams_store >/dev/null 2>&1; then
            engine_upstreams_store "cloudflare,quad9-unfiltered" "fastest" >/dev/null 2>&1 || true
        fi
    fi

    printf '@STEP:certs:wait:Granting certificate permissions\n'
    cm=$(config_get cert_mode "") || cm=""
    local _dom="" _svcuser="_dnsdist"
    _dom=$(config_get domain "") || _dom=""
    if declare -F engine_service_user >/dev/null 2>&1; then
        _svcuser=$(engine_service_user 2>/dev/null) || _svcuser="_dnsdist"
    fi
    if [ "$cm" = "ip" ] && declare -F ipcert_grant_dnsdist_access >/dev/null 2>&1; then
        ipcert_grant_dnsdist_access || true
    elif [ -n "$_dom" ] && declare -F certs_grant_read_access >/dev/null 2>&1; then
        certs_grant_read_access "$_dom" "$_svcuser" || true
    fi
    printf '@STEP:certs:ok:Certificate permissions applied\n'

    printf '@STEP:apply:wait:Rendering and applying dnsdist configuration\n'
    if ! engine_apply; then
        printf '@STEP:apply:err:engine_apply failed\n'
        log_error "$(_webui_t webui_setup_deploy_failed "Не удалось применить конфигурацию dnsdist." "Failed to apply dnsdist configuration.")"
        return 1
    fi
    godns_mark_applied || true
    printf '@STEP:apply:ok:dnsdist running\n'

    if declare -F godns_stats_installed >/dev/null 2>&1 && declare -F godns_stats_install >/dev/null 2>&1; then
        if ! godns_stats_installed; then
            godns_stats_install >/dev/null 2>&1 || true
        fi
    fi
    if [ "$cm" = "ip" ] && declare -F ipcert_install_timer >/dev/null 2>&1; then
        ipcert_install_timer >/dev/null 2>&1 || true
    fi
    webui_sync_after_reconfigure "no_restart" || true

    printf '@STEP:selftest:wait:Running quick self-test\n'
    if declare -F selftest_quick >/dev/null 2>&1; then
        selftest_quick >/dev/null 2>&1 || rc=$?
        if [ "$rc" -eq 0 ]; then
            printf '@STEP:selftest:ok:Quick self-test passed\n'
        else
            printf '@STEP:selftest:warn:Quick self-test reported warnings\n'
        fi
    fi
    log_success "$(_webui_t webui_setup_deploy_ok "Сервер goDNS Pro развёрнут и запущен." "goDNS Pro server deployed and running.")"
    return 0
}

webui_setup_probe_doh() {
    local uid="${1:-_admin}" dom="" port="" path="" url="" tok="" bind_ip="" bind_ip6="" cert_p="" insecure="no"
    dom=$(config_get domain "") || dom=""
    if [ -z "$dom" ]; then
        dom=$(config_get cert_host "") || dom=""
    fi
    port=$(config_get doh_port "443") || port="443"
    path=$(config_get doh_path "") || path=""
    path="${path#/}"
    if [ -n "$uid" ] && [ "$uid" != "_admin" ] && declare -F users_get_json >/dev/null 2>&1; then
        local _uj=""
        _uj=$(users_get_json "$uid" 2>/dev/null) || _uj=""
        if [ -n "$_uj" ]; then
            tok=$(python3 -c 'import json,sys;d=json.loads(sys.argv[1]);print(d.get("token",""))' "$_uj" 2>/dev/null) || tok=""
            if [ -n "$tok" ]; then
                path="dns/${tok}"
            fi
        fi
    fi
    if [ -z "$dom" ] || [ -z "$path" ]; then
        printf '{"probe_ok":false,"status_code":0,"rcode":-1,"latency_ms":null,"doh_url":"","detail":"missing host or doh_path"}\n'
        return 1
    fi
    if valid_ip6 "${dom#[}"; then
        if [ "$port" = "443" ]; then
            url="https://[${dom#[}]/${path}"
        else
            url="https://[${dom#[}]:${port}/${path}"
        fi
    else
        if [ "$port" = "443" ]; then
            url="https://${dom}/${path}"
        else
            url="https://${dom}:${port}/${path}"
        fi
    fi
    bind_ip=$(config_get bind_ip "") || bind_ip=""
    bind_ip6=$(config_get bind_ip6 "") || bind_ip6=""
    cert_p=$(config_get cert_path "") || cert_p=""
    case "$cert_p" in
        */tls/self/*) insecure="yes" ;;
    esac
    if [ "$insecure" = "no" ] && [ -n "$cert_p" ] && [ -f "$cert_p" ] && declare -F certs_is_self_signed >/dev/null 2>&1; then
        if certs_is_self_signed "$cert_p" 2>/dev/null; then
            insecure="yes"
        fi
    fi
    GODNS_PROBE_URL="$url" \
    GODNS_PROBE_HOST="$dom" \
    GODNS_PROBE_PORT="$port" \
    GODNS_PROBE_BIND="$bind_ip" \
    GODNS_PROBE_BIND6="$bind_ip6" \
    GODNS_PROBE_INSECURE="$insecure" \
    python3 - <<'PY'
import base64, ipaddress, json, os, struct, subprocess, sys, time

url = os.environ.get("GODNS_PROBE_URL", "")
host = os.environ.get("GODNS_PROBE_HOST", "").strip("[]")
port = os.environ.get("GODNS_PROBE_PORT", "443")
bind = os.environ.get("GODNS_PROBE_BIND", "").strip("[]")
bind6 = os.environ.get("GODNS_PROBE_BIND6", "").strip("[]")
insecure = os.environ.get("GODNS_PROBE_INSECURE", "no") == "yes"

hdr = struct.pack(">HHHHHH", 0x4242, 0x0100, 1, 0, 0, 0)
wire = hdr + b"\x07example\x03com\x00" + struct.pack(">HH", 1, 1)
dns_b64 = base64.urlsafe_b64encode(wire).decode("ascii").rstrip("=")
full_url = f"{url}?dns={dns_b64}"

def _is_ip(val: str) -> bool:
    try:
        ipaddress.ip_address(val)
        return True
    except ValueError:
        return False

def _cfg_quote(val: str) -> str:
    return val.replace("\\", "\\\\").replace('"', '\\"')

cfg_lines = [
    "silent",
    "show-error",
    "http2",
    "max-time = 5",
    'header = "Accept: application/dns-message"',
    'write-out = "\\n%{http_code}"',
    f'url = "{_cfg_quote(full_url)}"',
]
if host and not _is_ip(host):
    if bind.lower() in ("none", "off"):
        target_ip = bind6 if (bind6 and bind6.lower() not in ("all", "none", "off")) else "::1"
    elif bind and bind.lower() not in ("all", "*"):
        target_ip = bind
    else:
        target_ip = "127.0.0.1"
    if ":" in target_ip and not target_ip.startswith("["):
        target_ip = f"[{target_ip}]"
    cfg_lines.append(f'resolve = "{_cfg_quote(host)}:{_cfg_quote(port)}:{_cfg_quote(target_ip)}"')
if insecure:
    cfg_lines.append("insecure")

# Secret doh_path / user token travels ONLY over stdin config (`curl -q -K -`), never in argv.
cmd = ["curl", "-q", "-K", "-"]
cfg_bytes = ("\n".join(cfg_lines) + "\n").encode("utf-8")

t0 = time.monotonic()
try:
    res = subprocess.run(cmd, input=cfg_bytes, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=8)
    dt_ms = round((time.monotonic() - t0) * 1000.0, 1)
    raw = res.stdout
    idx = raw.rfind(b"\n")
    body, code_b = (raw[:idx], raw[idx + 1 :]) if idx >= 0 else (b"", raw)
    st = int(code_b.decode("ascii", "ignore").strip() or "0")
    rcode = -1
    ok = False
    if st == 200 and len(body) >= 12:
        flags, qd, an = struct.unpack(">HHH", body[2:8])
        rcode = flags & 0x000F
        ok = bool(flags & 0x8000) and rcode == 0 and qd == 1 and an >= 1
    out = {
        "probe_ok": ok,
        "status_code": st,
        "rcode": rcode,
        "latency_ms": dt_ms,
        "doh_url": url,
        "detail": "" if ok else (res.stderr.decode("utf-8", "ignore").strip()[:200] or f"HTTP {st} rcode={rcode}"),
    }
    sys.stdout.write(json.dumps(out, ensure_ascii=False) + "\n")
    sys.exit(0 if ok else 1)
except Exception as exc:
    sys.stdout.write(json.dumps({
        "probe_ok": False, "status_code": 0, "rcode": -1, "latency_ms": None,
        "doh_url": url, "detail": str(exc)[:200],
    }, ensure_ascii=False) + "\n")
    sys.exit(1)
PY
}

# ── Cloudflare WARP bridge wrappers (v1.3.6 Wave 3A) ────────────────────
# Exposed for godns-web/bridge.sh (Wave 3B) and CLI/tests. Secret WARP+ keys
# are read strictly from GODNS_WARP_KEY_FILE (0600 file), NEVER from argv.
_webui_ensure_warp_lib() {
    local lib_dir=""
    if declare -F warp_status_json >/dev/null 2>&1; then
        return 0
    fi
    lib_dir="${GODNS_LIB_DIR:-$(cd "$(dirname "${BASH_SOURCE[0]}")" 2>/dev/null && pwd)}"
    if [ -n "$lib_dir" ] && [ -r "${lib_dir}/warp.sh" ]; then
        # shellcheck source=/dev/null
        . "${lib_dir}/warp.sh" || return 1
    fi
    declare -F warp_status_json >/dev/null 2>&1
}

webui_warp_status() {
    local mode="${1:-}"
    _webui_ensure_warp_lib || {
        printf '{"ok":false,"installed":false,"connected":false,"tier":"off","reason":"warp-lib-missing"}\n'
        return 1
    }
    case "$mode" in
        --probe|probe|1|yes|true) warp_status_json --probe ;;
        *)                        warp_status_json ;;
    esac
}

webui_warp_setup() {
    local act_sni="${1:-no}"
    case "$act_sni" in
        yes|true|1) act_sni="yes" ;;
        *)          act_sni="no" ;;
    esac
    _webui_ensure_warp_lib || {
        printf '{"ok":false,"tier":"off","reason":"warp-lib-missing","sni_activated":false}\n'
        return 1
    }
    # Optional WARP+ key is picked up from GODNS_WARP_KEY_FILE inside warp_oneclick_setup.
    warp_oneclick_setup "" "$act_sni"
}

webui_warp_apply_key() {
    local rc=0 reason="" st_json=""
    _webui_ensure_warp_lib || {
        printf '{"ok":false,"reason":"warp-lib-missing"}\n'
        return 1
    }
    if [ -z "${GODNS_WARP_KEY_FILE:-}" ] || [ ! -f "${GODNS_WARP_KEY_FILE}" ] || [ -L "${GODNS_WARP_KEY_FILE}" ]; then
        printf '{"ok":false,"reason":"missing-key"}\n'
        return 1
    fi
    warp_apply_key "" >/dev/null || rc=$?
    reason="${GODNS_WARP_LAST_REASON:-ok}"
    st_json=$(warp_status_json --probe 2>/dev/null) || st_json='{}'
    python3 - "$rc" "$reason" "$st_json" <<'PY'
import json, sys
rc = int(sys.argv[1])
rsn = sys.argv[2]
try:
    st = json.loads(sys.argv[3])
    if not isinstance(st, dict):
        st = {}
except Exception:
    st = {}
st["ok"] = (rc == 0)
st["reason"] = rsn
st["rc"] = rc
print(json.dumps(st, ensure_ascii=False))
PY
    return "$rc"
}

webui_warp_connect() {
    local rc=0 reason="" st_json=""
    _webui_ensure_warp_lib || {
        printf '{"ok":false,"reason":"warp-lib-missing"}\n'
        return 1
    }
    warp_connect >/dev/null || rc=$?
    reason="${GODNS_WARP_LAST_REASON:-ok}"
    st_json=$(warp_status_json --probe 2>/dev/null) || st_json='{}'
    python3 - "$rc" "$reason" "$st_json" <<'PY'
import json, sys
rc = int(sys.argv[1])
rsn = sys.argv[2]
try:
    st = json.loads(sys.argv[3])
    if not isinstance(st, dict):
        st = {}
except Exception:
    st = {}
st["ok"] = (rc == 0)
st["reason"] = "ok" if rc == 0 else rsn
print(json.dumps(st, ensure_ascii=False))
PY
    return "$rc"
}

webui_warp_disconnect() {
    local rc=0 st_json=""
    _webui_ensure_warp_lib || {
        printf '{"ok":false,"reason":"warp-lib-missing"}\n'
        return 1
    }
    warp_disconnect >/dev/null || rc=$?
    st_json=$(warp_status_json 2>/dev/null) || st_json='{}'
    python3 - "$rc" "$st_json" <<'PY'
import json, sys
rc = int(sys.argv[1])
try:
    st = json.loads(sys.argv[2])
    if not isinstance(st, dict):
        st = {}
except Exception:
    st = {}
st["ok"] = (rc == 0)
print(json.dumps(st, ensure_ascii=False))
PY
    return "$rc"
}

