#!/bin/bash
# goVLESS — Copyright (c) 2025-2026 potap1978. All rights reserved.
# Licensed under the goVLESS Source-Available License (see the LICENSE file).
# Redistribution, mirroring, or republishing in any form — whole or partial,
# modified or not — is prohibited without prior written permission.

# goVLESS v3.0.0 — 3X-UI REST API, inbound creation, user management
# Handles: API login, panel settings, VLESS inbound (Reality/TLS),
#          user creation, VLESS link generation, QR codes, online check

API_BASE=""  # set after credentials loaded

# ── Random name generator ───────────────────────────────────────────────
ADJECTIVES=(
    swift brave noble lunar solar clever silent shadow bright cosmic
    frost storm rapid steel coral amber azure ivory pearl velvet
    crystal golden silver arctic polar prism radiant serene vivid calm
    gentle mystic nimble omega prime ultra zenith echo delta sigma
    alpha brave cedar drift eagle forge ghost haven iris jade
    karma lotus maple nexus oasis pine quartz river stone terra
    unity valor willow xenon yarn zephyr atlas blaze crest dawn
    ember flame grove halo inlet jetty knoll lagoon marsh nova
    onyx plume quest ridge summit tide umbra vista wren apex
    birch cedar dusk ember fern grove haze inlet jade kelp
    larch mist nook opal plume quill ridge sage thorn ursa
    vapor weald xerus yew zinc alder brook clove dune elm
)

ANIMALS=(
    fox wolf bear hawk lynx deer hare pike bass carp
    owl ram elk yak puma crane robin finch swift raven
    eagle shark whale cobra viper gecko newt toad frog ibis
    lark wren dingo bison koala panda lemur otter stoat marten
    brant crane egret heron stork grebe diver murre shrike jay
    falcon osprey condor marmot ferret badger skunk moose reindeer bongo
    okapi genet civet camel llama tapir sloth coati kiwi tucan
    macaw quail pheasant parrot myna starling pipit wagtail oriole cedar
    tiger jaguar ocelot margay cheetah serval caracal bobcat cougar lion
    hyena jackal dhole coyote fennec mink sable ermine fisher weasel
)

generate_random_name() {
    local adj="${ADJECTIVES[$((RANDOM % ${#ADJECTIVES[@]}))]}"
    local animal="${ANIMALS[$((RANDOM % ${#ANIMALS[@]}))]}"
    echo "${adj}-${animal}"
}

# ── CSRF token & login state (3X-UI v3.x) ──────────────────────────────
API_CSRF_TOKEN=""
API_WEB_DOMAIN=""
LAST_API_LOGIN_HTTP_CODE=""

# Resolve the loopback/bind host for local panel API calls from x-ui.db
# settings.webListen (empty/0.0.0.0/:: -> 127.0.0.1; ::1 -> [::1]; IPv6 -> [addr]).
_xui_api_listen_host() {
    local db="${XUI_DB:-/etc/x-ui/x-ui.db}" wl=""
    if [ -f "$db" ] && command -v sqlite3 >/dev/null 2>&1; then
        wl=$(sqlite3 -init /dev/null -cmd ".timeout 3000" "$db" \
            "SELECT value FROM settings WHERE key='webListen' LIMIT 1;" 2>/dev/null | tr -d '[:space:]') || wl=""
    fi
    case "$wl" in
        ""|0.0.0.0|"::"|"::0"|"[::]"|"[::0]"|"*")
            printf '127.0.0.1\n'
            ;;
        "::1"|"[::1]")
            printf '[::1]\n'
            ;;
        *:*)
            wl="${wl#[}"
            wl="${wl%]}"
            printf '[%s]\n' "$wl"
            ;;
        *)
            printf '%s\n' "$wl"
            ;;
    esac
}

_xui_api_web_domain() {
    local db="${XUI_DB:-/etc/x-ui/x-ui.db}" wd=""
    if [ -f "$db" ] && command -v sqlite3 >/dev/null 2>&1; then
        wd=$(sqlite3 -init /dev/null -cmd ".timeout 3000" "$db" \
            "SELECT value FROM settings WHERE key='webDomain' LIMIT 1;" 2>/dev/null | tr -d '[:space:]') || wd=""
    fi
    printf '%s' "$wd"
}

_xui_2fa_enabled() {
    local db="${XUI_DB:-/etc/x-ui/x-ui.db}" v=""
    if [ -f "$db" ] && command -v sqlite3 >/dev/null 2>&1; then
        v=$(sqlite3 -init /dev/null -cmd ".timeout 3000" "$db" \
            "SELECT value FROM settings WHERE key='twoFactorEnable' LIMIT 1;" 2>/dev/null | tr '[:upper:]' '[:lower:]' | tr -d '[:space:]') || v=""
    fi
    [ "$v" = "true" ] || [ "$v" = "1" ]
}

# Panel URLs carry the secret webBasePath and POSTs the session's CSRF token:
# both reach curl as a config on stdin (`_api_cfg URL [csrf] | curl -K - …`),
# never as arguments — a command line is visible to every user of the node in
# `ps` (stand Н-17). Same requests as before: the header only where `csrf`.
_curl_q() {   # a double-quoted value for a curl config file
    local s="${1//$'\n'/}"; s="${s//$'\r'/}"
    s="${s//\\/\\\\}"; s="${s//\"/\\\"}"
    printf '"%s"' "$s"
}
_api_cfg() {  # _api_cfg <url> [csrf]
    printf 'url = %s\n' "$(_curl_q "$1")"
    local _wd=""
    _wd=$(_xui_api_web_domain 2>/dev/null || true)
    [ -z "$_wd" ] && _wd="${API_WEB_DOMAIN:-}"
    if [ -n "$_wd" ]; then
        printf 'header = %s\n' "$(_curl_q "Host: ${_wd}")"
    fi
    if [ "${2:-}" = csrf ] && [ -n "$API_CSRF_TOKEN" ]; then
        printf 'header = %s\n' "$(_curl_q "X-CSRF-Token: ${API_CSRF_TOKEN}")"
    fi
}

# ── Setup API base URL ──────────────────────────────────────────────────
setup_api_base() {
    local base_path="${XUI_WEB_PATH%/}"
    local host
    host=$(_xui_api_listen_host)
    API_WEB_DOMAIN="$(_xui_api_web_domain)"
    # 3X-UI panel runs HTTP by default (no built-in TLS unless configured)
    # Try HTTPS first (in case panel has TLS enabled), fall back to HTTP
    local code
    code=$(_api_cfg "https://${host}:${XUI_PORT}${base_path}/" | curl -q -sk -K - -o /dev/null -w '%{http_code}' 2>/dev/null) || true
    if [ "$code" != "000" ] && [ "$code" != "" ]; then
        API_BASE="https://${host}:${XUI_PORT}${base_path}"
    else
        API_BASE="http://${host}:${XUI_PORT}${base_path}"
    fi
}

# ── Wait for API to become available ────────────────────────────────────
wait_for_api() {
    local timeout="${1:-60}"
    local elapsed=0
    local base_path="${XUI_WEB_PATH%/}"

    while [ "$elapsed" -lt "$timeout" ]; do
        local host proto
        host=$(_xui_api_listen_host)
        API_WEB_DOMAIN="$(_xui_api_web_domain)"
        # Try both HTTPS and HTTP — panel protocol depends on config
        for proto in https http; do
            local code
            code=$(_api_cfg "${proto}://${host}:${XUI_PORT}${base_path}/" \
                | curl -q -sk -K - -o /dev/null -w '%{http_code}' 2>/dev/null) || true
            if [ "$code" = "200" ]; then
                API_BASE="${proto}://${host}:${XUI_PORT}${base_path}"
                return 0
            fi
        done
        sleep 2
        elapsed=$((elapsed + 2))
    done
    # Final attempt to set API_BASE even on timeout
    setup_api_base
    log_error "$(t api_waiting) — timeout ${timeout}s"
    return 1
}

# Fetch a session CSRF token from 3X-UI v3.x and persist the updated session
# cookie. Since 3X-UI v3.12.0, SetLoginUser() calls s.Clear() on POST /login,
# wiping the pre-login CSRF token from the session cookie and returning 307 on
# GET / without minting a new token. GET /csrf-token calls EnsureCSRFToken(c)
# + s.Save(), returning {"success":true,"obj":"<token>"} and updating Set-Cookie.
# Falls back to GET / (<meta name="csrf-token">) for older builds or test shims;
# 3X-UI v2.x yields an empty string cleanly.
_xui_fetch_csrf() {
    local cookie_file="$1" use_cookie="${2:-0}"
    local b_args=() resp tok=""
    [ "$use_cookie" = "1" ] && [ -f "$cookie_file" ] && b_args=(-b "$cookie_file")

    resp=$(_api_cfg "${API_BASE}/csrf-token" | curl -q -sk -K - ${b_args[@]+"${b_args[@]}"} -c "$cookie_file" 2>/dev/null) || resp=""
    if [ -n "$resp" ]; then
        tok=$(printf '%s' "$resp" | python3 -c '
import json, sys
try:
    d = json.load(sys.stdin)
    t = d.get("obj") if isinstance(d, dict) and d.get("success") else ""
    if isinstance(t, str) and t:
        print(t)
except Exception:
    pass
' 2>/dev/null) || tok=""
    fi
    if [ -z "$tok" ]; then
        [ -f "$cookie_file" ] && b_args=(-b "$cookie_file")
        resp=$(_api_cfg "${API_BASE}/" | curl -q -skL -K - ${b_args[@]+"${b_args[@]}"} -c "$cookie_file" 2>/dev/null) || resp=""
        tok=$(printf '%s\n' "$resp" | grep -o 'csrf-token" content="[^"]*' | head -1 | sed 's/csrf-token" content="//' 2>/dev/null) || tok=""
    fi
    printf '%s' "$tok"
}

# ── API login (cookie-based) ────────────────────────────────────────────
api_login() {
    local _rt
    _rt=$(_gv_runtime_dir) || return 1
    local _default_cookie="${_rt}/govless_cookie.txt"
    local cookie_file="${1:-$_default_cookie}"
    local resp_file="${GOVLESS_LOGIN_RESP_FILE:-${_rt}/govless_login_resp.json}"
    if [ -z "${GOVLESS_LOGIN_RESP_FILE:-}" ] && [ "$cookie_file" != "$_default_cookie" ]; then
        resp_file="${cookie_file}.login.json"
    fi
    LAST_API_LOGIN_HTTP_CODE="000"

    # Refuse directory-squatted session paths; start clean so expired cookies never poison handshake.
    if [ -d "$cookie_file" ] || [ -d "$resp_file" ]; then
        log_error "$(t api_login_fail)"
        return 1
    fi
    rm -f "$cookie_file" "$resp_file" 2>/dev/null || true

    # Step 1: Obtain anonymous session cookie + pre-login CSRF token (v3.x)
    API_CSRF_TOKEN="$(_xui_fetch_csrf "$cookie_file" 0)"

    # Optional 2FA code when twoFactorEnable=true on interactive TTY.
    local _2fa_code="${_API_LOGIN_2FA_CODE:-}"
    if [ -z "$_2fa_code" ] && _xui_2fa_enabled; then
        if [ "${KI_ACTIVE:-0}" != "1" ] && [ "${GOVLESS_NONINTERACTIVE:-0}" != "1" ] && { : </dev/tty; } 2>/dev/null; then
            read -rp "  $(t api_2fa_prompt)" _2fa_code </dev/tty || _2fa_code=""
            _2fa_code=$(printf '%s' "$_2fa_code" | tr -d '[:space:]')
        fi
    fi

    # Step 2: POST login with session cookie and CSRF token. The login, password,
    # and optional 2FA code reach curl through pipes (name@/dev/fd/N), never as
    # arguments — a command line is visible to every user in `ps` (stand Н-10).
    local http_code
    if [ -n "$_2fa_code" ]; then
        http_code=$(_api_cfg "${API_BASE}/login" csrf | curl -q -sk -K - -w '%{http_code}' -o "$resp_file" \
            -b "$cookie_file" -c "$cookie_file" \
            --data-urlencode "username@"<(printf '%s' "$XUI_USER") \
            --data-urlencode "password@"<(printf '%s' "$XUI_PASS") \
            --data-urlencode "twoFactorCode@"<(printf '%s' "$_2fa_code") 2>/dev/null) || http_code="000"
    else
        http_code=$(_api_cfg "${API_BASE}/login" csrf | curl -q -sk -K - -w '%{http_code}' -o "$resp_file" \
            -b "$cookie_file" -c "$cookie_file" \
            --data-urlencode "username@"<(printf '%s' "$XUI_USER") \
            --data-urlencode "password@"<(printf '%s' "$XUI_PASS") 2>/dev/null) || http_code="000"
    fi
    LAST_API_LOGIN_HTTP_CODE="${http_code:-000}"

    if [ "$http_code" = "200" ]; then
        # 3X-UI returns 200 even on wrong creds — check JSON success field
        local success
        success=$(python3 -c "import json,sys; d=json.load(open(sys.argv[1])); print(d.get('success', False))" "$resp_file" 2>/dev/null || echo "False")
        if [ "$success" = "True" ]; then
            # Refresh CSRF token AND persist the updated session cookie (-c):
            # 3X-UI v3.12+ clears the pre-login CSRF token on SetLoginUser(),
            # so omitting -c or keeping the pre-login token causes HTTP 403 on
            # every subsequent POST (/panel/api/inbounds/add, client ops, etc.).
            API_CSRF_TOKEN="$(_xui_fetch_csrf "$cookie_file" 1)"
            log_success "$(t api_login_ok)"
            return 0
        fi
    fi

    # If credentials/port/path changed on disk (e.g. via `x-ui` in another SSH terminal)
    # since `load_credentials` ran in this shell, reload once and retry transparently.
    if [ "${_API_LOGIN_RELOADED:-0}" = "0" ] \
       && [ -n "${_CRED_LOADED_FILE:-}" ] \
       && [ "${_CRED_LOADED_FILE:-}" = "${CREDENTIALS_FILE:-}" ] \
       && [ -f "$CREDENTIALS_FILE" ] \
       && declare -F load_credentials >/dev/null 2>&1; then
        local _cur_sig
        _cur_sig="$(stat -c '%i:%Y:%s' "$CREDENTIALS_FILE" 2>/dev/null || stat -f '%i:%m:%z' "$CREDENTIALS_FILE" 2>/dev/null || true)"
        if [ -n "$_cur_sig" ] && [ "$_cur_sig" != "${_CRED_LOADED_SIG:-}" ]; then
            load_credentials 2>/dev/null || true
            declare -F setup_api_base >/dev/null 2>&1 && setup_api_base 2>/dev/null || true
            if _API_LOGIN_2FA_CODE="$_2fa_code" _API_LOGIN_RELOADED=1 api_login "$cookie_file"; then
                return 0
            fi
        fi
    fi

    if [ "$http_code" = "200" ]; then
        log_error "$(t api_login_fail) — wrong credentials"
        return 1
    else
        log_error "$(t api_login_fail) (HTTP $http_code)"
        return 1
    fi
}

# ── API login with retry ───────────────────────────────────────────────
api_login_with_retry() {
    local _rt
    _rt=$(_gv_runtime_dir) || return 1
    local cookie_file="${1:-${_rt}/govless_cookie.txt}"
    local attempts="${2:-3}" i

    for i in $(seq 1 "$attempts"); do
        if api_login "$cookie_file"; then
            return 0
        fi
        [ "$i" -lt "$attempts" ] && sleep 3
    done
    return 1
}

# ── Safe panel login with non-destructive recovery (B-1 / B-2) ─────────
# Never calls recover_panel_login when the panel socket was unreachable or
# returned non-200 (000/4xx/5xx). On HTTP 200 auth failure:
# - Interactive TTY: prompts operator to enter current password (+ 2FA if
#   enabled) OR explicitly confirm resetting panel credentials, then shows
#   the new credentials on screen.
# - Non-interactive: refuses silent credential/2FA wipe when twoFactorEnable
#   is active or XUI_PASS_VALID=false.
api_login_or_recover_safe() {
    local _rt
    _rt=$(_gv_runtime_dir) || return 1
    local cookie_file="${1:-${_rt}/govless_cookie.txt}"
    local attempts="${2:-2}"
    local _is_tty=0
    if [ "${KI_ACTIVE:-0}" != "1" ] && [ "${GOVLESS_NONINTERACTIVE:-0}" != "1" ] && { : </dev/tty; } 2>/dev/null; then
        _is_tty=1
    fi

    # N-4: On interactive TTY, when load_credentials already proved XUI_PASS stale
    # against x-ui.db, jump straight to interactive recovery without burning a
    # guaranteed-failing login / 2FA prompt. Also cap attempts=1 whenever 2FA is
    # enabled so api_login_with_retry never double-prompts for TOTP.
    if [ "$_is_tty" -eq 1 ] && [ "${XUI_PASS_VALID:-true}" = "false" ]; then
        LAST_API_LOGIN_HTTP_CODE="200"
    else
        if [ "$attempts" -gt 1 ] && _xui_2fa_enabled; then
            attempts=1
        fi
        if api_login_with_retry "$cookie_file" "$attempts"; then
            return 0
        fi
    fi

    if [ "${LAST_API_LOGIN_HTTP_CODE:-000}" != "200" ]; then
        log_error "$(t api_login_fail) (HTTP ${LAST_API_LOGIN_HTTP_CODE:-000} — credentials preserved)"
        return 1
    fi

    if [ "$_is_tty" -eq 1 ]; then
        local _choice="" _epass="" _e2fa="" _old_pass="${XUI_PASS:-}" _confirm=""
        while true; do
            echo "" >/dev/tty
            echo -e "  ${BOLD}${YELLOW}$(t creds_auth_recovery_title)${NC}" >/dev/tty
            echo -e "    ${CYAN}1)${NC} $(t creds_auth_opt_enter)" >/dev/tty
            echo -e "    ${CYAN}2)${NC} $(t creds_auth_opt_reset)" >/dev/tty
            echo -e "    ${CYAN}0)${NC} $(t back)" >/dev/tty
            read -rp "  ▸ " _choice </dev/tty || { log_warning "$(t creds_auth_cancelled)"; return 1; }
            case "$_choice" in
                1)
                    read -rsp "  $(tf creds_auth_enter_pass "$XUI_USER") " _epass </dev/tty || _epass=""
                    echo "" >/dev/tty
                    [ -n "$_epass" ] || continue
                    _e2fa=""
                    if _xui_2fa_enabled; then
                        read -rp "  $(t api_2fa_prompt)" _e2fa </dev/tty || _e2fa=""
                        _e2fa=$(printf '%s' "$_e2fa" | tr -d '[:space:]')
                    fi
                    XUI_PASS="$_epass"
                    if _API_LOGIN_2FA_CODE="$_e2fa" api_login "$cookie_file"; then
                        XUI_PASS_VALID="true"
                        declare -F save_credentials >/dev/null 2>&1 && save_credentials 2>/dev/null || true
                        log_success "$(tf creds_auth_saved_ok "$CREDENTIALS_FILE")"
                        return 0
                    fi
                    XUI_PASS="$_old_pass"
                    ;;
                2)
                    read -rp "  $(t creds_auth_reset_confirm) [y/N]: " _confirm </dev/tty || _confirm=""
                    case "$_confirm" in
                        y|Y|yes|YES|д|Д|да|ДА)
                            if declare -F recover_panel_login >/dev/null 2>&1 && recover_panel_login; then
                                declare -F load_credentials >/dev/null 2>&1 && load_credentials 2>/dev/null || true
                                setup_api_base
                                if api_login_with_retry "$cookie_file" 2; then
                                    declare -F show_credentials >/dev/null 2>&1 && show_credentials || true
                                    return 0
                                fi
                            fi
                            return 1
                            ;;
                        *)
                            continue
                            ;;
                    esac
                    ;;
                0)
                    log_warning "$(t creds_auth_cancelled)"
                    return 1
                    ;;
                *)
                    log_warning "$(t invalid_choice)"
                    ;;
            esac
        done
    fi

    if _xui_2fa_enabled; then
        log_error "$(t api_login_fail) (2FA enabled — refusing silent reset)"
        return 1
    fi
    if [ "${XUI_PASS_VALID:-true}" = "false" ]; then
        log_error "$(t api_login_fail) (credentials changed in x-ui — refusing silent reset)"
        return 1
    fi
    if declare -F recover_panel_login >/dev/null 2>&1 && recover_panel_login \
            && { declare -F load_credentials >/dev/null 2>&1 && load_credentials 2>/dev/null || true; setup_api_base; } \
            && api_login_with_retry "$cookie_file" 2; then
        if [ "${KI_ACTIVE:-0}" != "1" ] && declare -F show_credentials >/dev/null 2>&1; then
            show_credentials || true
        fi
        return 0
    fi
    return 1
}

# api_set_language() — REMOVED.
# Used to POST a partial settings update (only webLang) to /panel/setting/update.
# x-ui v3.x treats missing fields as defaults, which triggered the webPort=0
# validation failure (audit 002 B3). webLang is now set via direct sqlite
# UPDATE in configure_panel_tls (lib/xui.sh). DO NOT reintroduce a partial
# POST to /panel/setting/update — always write the full settings payload
# or use sqlite directly.


# ── Pro TLS mode helpers ("1.2-1.3" | "1.2" | "1.3") ────────────────────
# Pro & Lazy ("Pro — авто") default to "1.2-1.3" (minVersion=1.2, maxVersion=1.3,
# xtls-rprx-vision flow on TCP) for maximum stealth and speed out of the box.
# Operators experiencing ISP/TSP drops on TLS 1.3 can switch to "1.2" (or "1.3")
# in SSH, Telegram bot, or Mini App; TCP Vision flow is removed on "1.2" and
# restored automatically when switching back to "1.2-1.3" or "1.3".
normalize_tls_mode() {
    case "${1:-}" in
        1.2)               printf '1.2\n'; return 0 ;;
        1.2-1.3|1.2_1.3)   printf '1.2-1.3\n'; return 0 ;;
        1.3)               printf '1.3\n'; return 0 ;;
        *)                 return 1 ;;
    esac
}

_pro_tls_mode() {
    if [ "${KI_ACTIVE:-0}" = "1" ]; then
        printf '1.2-1.3\n'
        return 0
    fi
    local m=""
    if [ -n "${XUI_TLS_MODE:-}" ] && m=$(normalize_tls_mode "$XUI_TLS_MODE" 2>/dev/null); then
        printf '%s\n' "$m"
        return 0
    fi
    local cfg_m=""
    if declare -F config_get >/dev/null 2>&1 && [ -f "${GOVLESS_CONFIG:-/opt/govless/config.json}" ]; then
        cfg_m=$(config_get tls_version "" 2>/dev/null || true)
    fi
    if [ -n "$cfg_m" ] && m=$(normalize_tls_mode "$cfg_m" 2>/dev/null); then
        printf '%s\n' "$m"
        return 0
    fi
    printf '1.2-1.3\n'
}

_pro_tls_has_vision() {
    case "${1:-1.2-1.3}" in
        1.2-1.3|1.3) return 0 ;;
        *)           return 1 ;;
    esac
}

get_active_pro_tls_mode() {
    local db="${XUI_DB:-/etc/x-ui/x-ui.db}" out=""
    if [ -f "$db" ] && command -v python3 >/dev/null 2>&1; then
        out=$(python3 - "$db" <<'PYEOF' 2>/dev/null || true
import json, sqlite3, sys
try:
    conn = sqlite3.connect(sys.argv[1], timeout=3)
    conn.execute("PRAGMA busy_timeout = 3000")
    cols = {r[1] for r in conn.execute("PRAGMA table_info(inbounds)").fetchall()}
    rem_col = "remark" if "remark" in cols else "''"
    if "protocol" in cols:
        rows = conn.execute(
            f"SELECT stream_settings, port, enable, protocol, {rem_col} FROM inbounds ORDER BY id DESC"
        ).fetchall()
    else:
        rows = [(r[0], r[1], r[2], "vless", r[3]) for r in conn.execute(
            f"SELECT stream_settings, port, enable, {rem_col} FROM inbounds ORDER BY id DESC"
        ).fetchall()]
    conn.close()
    tls_rows = []
    for ss_raw, port, enable, proto, remark in rows:
        if not enable or str(proto or "vless").strip().lower() != "vless":
            continue
        ss = json.loads(ss_raw or "{}")
        if ss.get("security") != "tls":
            continue
        tls_rows.append((int(port or 443), str(remark or ""), ss))
    p443 = [x for x in tls_rows if x[0] == 443]
    cand = ([x for x in p443 if x[1].startswith("govless-")] or p443) if p443 else ([x for x in tls_rows if x[1].startswith("govless-")] or tls_rows)
    picked = cand[0][2] if cand else None
    if picked is not None:
        ts = picked.get("tlsSettings") or {}
        min_v = str(ts.get("minVersion") or "1.2")
        max_v = str(ts.get("maxVersion") or "1.3")
        if max_v == "1.2":
            print("1.2")
        elif min_v == "1.3":
            print("1.3")
        else:
            print("1.2-1.3")
        sys.exit(0)
except Exception:
    pass
PYEOF
        )
    fi
    if [ -n "$out" ]; then
        printf '%s\n' "$out"
    else
        _pro_tls_mode
    fi
}

# Sync 3X-UI v3.x normalized `clients` table flow via official API when switching
# modes (Lite <-> Pro), because v3.12+ keeps client rows across inbound recreate.
_sync_v3_clients_flow() {
    [ "${KI_ACTIVE:-0}" = "1" ] && return 0
    local target_flow="$1"
    local _rt
    _rt=$(_gv_runtime_dir) || return 0
    local cookie_file="${2:-${_rt}/govless_cookie.txt}"
    local db="${XUI_DB:-/etc/x-ui/x-ui.db}"
    [ -f "$db" ] || return 0
    [ -n "${API_BASE:-}" ] || return 0
    local tmp_dir
    tmp_dir=$(mktemp -d "${_rt}/govless_v3flow.XXXXXX") || return 0
    python3 - "$db" "$target_flow" "$tmp_dir" <<'PYEOF' 2>/dev/null || { rm -rf "$tmp_dir"; return 0; }
import json, os, sqlite3, sys, urllib.parse
db, target_flow, tmp_dir = sys.argv[1], sys.argv[2], sys.argv[3]
conn = sqlite3.connect(db, timeout=3)
conn.execute("PRAGMA busy_timeout = 3000")
tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
if "clients" not in tables:
    conn.close()
    sys.exit(0)
inb_cols = {r[1] for r in conn.execute("PRAGMA table_info(inbounds)").fetchall()}
rem_col = "remark" if "remark" in inb_cols else "''"
if "protocol" in inb_cols:
    inb_rows = conn.execute(f"SELECT id, settings, port, protocol, {rem_col} FROM inbounds WHERE enable=1 ORDER BY id DESC").fetchall()
else:
    inb_rows = [(r[0], r[1], r[2], "vless", r[3]) for r in conn.execute(f"SELECT id, settings, port, {rem_col} FROM inbounds WHERE enable=1 ORDER BY id DESC").fetchall()]
vless_rows = [r for r in inb_rows if str(r[3] or "vless").strip().lower() == "vless"]
p443 = [r for r in vless_rows if int(r[2] or 443) == 443]
cand = ([r for r in p443 if str(r[4] or "").startswith("govless-")] or p443) if p443 else ([r for r in vless_rows if str(r[4] or "").startswith("govless-")] or vless_rows)
row = cand[0] if cand else None
if not row:
    conn.close()
    sys.exit(0)
inb_id, st_raw = int(row[0]), row[1]
db_flows = {}
ci_flows = {}
try:
    c_cols = {r[1] for r in conn.execute("PRAGMA table_info(clients)").fetchall()}
    id_to_em = {}
    if "id" in c_cols:
        for cid, em, fl in conn.execute("SELECT id, email, flow FROM clients").fetchall():
            if em:
                db_flows[str(em)] = str(fl or "")
                id_to_em[cid] = str(em)
                id_to_em[str(cid)] = str(em)
    else:
        for em, fl in conn.execute("SELECT email, flow FROM clients").fetchall():
            if em:
                db_flows[str(em)] = str(fl or "")
    if "client_inbounds" in tables:
        ci_cols = {r[1] for r in conn.execute("PRAGMA table_info(client_inbounds)").fetchall()}
        if "flow_override" in ci_cols and "inbound_id" in ci_cols:
            if "client_id" in ci_cols:
                for cid, fov in conn.execute(
                    "SELECT client_id, flow_override FROM client_inbounds WHERE inbound_id = ?",
                    (inb_id,),
                ).fetchall():
                    em = id_to_em.get(cid) or id_to_em.get(str(cid))
                    if em:
                        ci_flows[em] = str(fov or "")
            elif "email" in ci_cols:
                for em, fov in conn.execute(
                    "SELECT email, flow_override FROM client_inbounds WHERE inbound_id = ?",
                    (inb_id,),
                ).fetchall():
                    if em:
                        ci_flows[str(em)] = str(fov or "")
except Exception:
    conn.close()
    sys.exit(0)
conn.close()
st = json.loads(st_raw or "{}")
def _norm_cli(c):
    out = dict(c)
    for k in ("limitIp", "totalGB", "expiryTime", "tgId", "reset"):
        v = out.get(k)
        if isinstance(v, bool):
            out[k] = int(v)
        elif isinstance(v, int):
            pass
        elif isinstance(v, str) and v.strip().lstrip("-").isdigit():
            out[k] = int(v.strip())
        else:
            out[k] = 0
    en = out.get("enable", True)
    if isinstance(en, str):
        out["enable"] = en.strip().lower() not in ("0", "false", "no", "")
    else:
        out["enable"] = bool(en)
    return out

out_lines = []
inb_drifted = False
for idx, cli in enumerate(st.get("clients") or []):
    em = str(cli.get("email") or "")
    cur_inb_fl = str(cli.get("flow") or "")
    if cur_inb_fl != target_flow:
        inb_drifted = True
    if not em:
        continue
    cur_db_fl = db_flows.get(em, cur_inb_fl)
    cur_ci_fl = ci_flows.get(em, target_flow)
    if cur_inb_fl == target_flow and cur_db_fl == target_flow and cur_ci_fl == target_flow:
        continue
    obj = _norm_cli(cli)
    obj["flow"] = target_flow
    p = os.path.join(tmp_dir, f"c_{idx}.json")
    with open(p, "w") as f:
        json.dump(obj, f)
    out_lines.append(f"{urllib.parse.quote(em, safe='')}\t{p}")
if out_lines:
    with open(os.path.join(tmp_dir, "list.txt"), "w") as f:
        f.write("\n".join(out_lines) + "\n")
if inb_drifted:
    with open(os.path.join(tmp_dir, "inb_id.txt"), "w") as f:
        f.write(str(int(inb_id)))
PYEOF
    if [ -s "${tmp_dir}/list.txt" ]; then
        local enc_em cpath code _ok
        while IFS=$'\t' read -r enc_em cpath; do
            [ -n "$enc_em" ] && [ -f "$cpath" ] || continue
            code=$(_api_cfg "${API_BASE}/panel/api/clients/update/${enc_em}" csrf \
                | curl -q -sk -K - -w '%{http_code}' -o "${tmp_dir}/cresp.json" -b "$cookie_file" \
                -X POST -H "Content-Type: application/json" -d @"$cpath" 2>/dev/null) || code=""
            [ "$code" = "404" ] && break
            if [ "$code" != "200" ]; then
                log_warning "v3 client flow sync HTTP ${code:-000} for ${enc_em}"
            else
                _ok=$(python3 -c "import json,sys; print(json.load(open(sys.argv[1])).get('success', False))" "${tmp_dir}/cresp.json" 2>/dev/null || echo "False")
                [ "$_ok" = "True" ] || log_warning "v3 client flow sync rejected for ${enc_em}"
            fi
        done < "${tmp_dir}/list.txt"
    fi
    # If v3.12+ rebuilt inbounds.settings from stale clients.flow on inbound add,
    # push an inbound update so inbounds.settings matches target_flow too (HC-04).
    if [ -s "${tmp_dir}/inb_id.txt" ]; then
        local _iid
        _iid=$(cat "${tmp_dir}/inb_id.txt" 2>/dev/null || echo "")
        if [[ "$_iid" =~ ^[0-9]+$ ]]; then
            local _gc
            _gc=$(_api_cfg "${API_BASE}/panel/api/inbounds/get/${_iid}" \
                | curl -q -sk -K - -w '%{http_code}' -o "${tmp_dir}/iget.json" -b "$cookie_file" 2>/dev/null) || _gc=""
            if [ "$_gc" = "200" ] && python3 - "${tmp_dir}/iget.json" "$target_flow" "${tmp_dir}/iupd.json" <<'PYEOF' 2>/dev/null
import json, sys
resp = json.load(open(sys.argv[1], encoding="utf-8"))
if not resp.get("success") or not isinstance(resp.get("obj"), dict):
    sys.exit(1)
obj = dict(resp["obj"])
st_raw = obj.get("settings")
st = json.loads(st_raw) if isinstance(st_raw, str) else (dict(st_raw) if isinstance(st_raw, dict) else {})
for c in st.get("clients") or []:
    c["flow"] = sys.argv[2]
obj["settings"] = json.dumps(st)
for k in ("streamSettings", "sniffing", "allocate"):
    if isinstance(obj.get(k), (dict, list)):
        obj[k] = json.dumps(obj[k])
for k in ("clientStats", " clientStats"):
    obj.pop(k, None)
with open(sys.argv[3], "w", encoding="utf-8") as f:
    json.dump(obj, f)
PYEOF
            then
                _api_cfg "${API_BASE}/panel/api/inbounds/update/${_iid}" csrf \
                    | curl -q -sk -K - -o /dev/null -b "$cookie_file" \
                    -X POST -H "Content-Type: application/json" -d @"${tmp_dir}/iupd.json" >/dev/null 2>&1 || true
            fi
        fi
    fi
    rm -rf "$tmp_dir"
    return 0
}

# Switch TLS mode ("1.2" | "1.2-1.3" | "1.3") on a live Pro :443 VLESS inbound.
# Updates tlsSettings.minVersion/maxVersion, normalizes TCP clients' Vision flow
# in both 3X-UI v3 `clients` and `inbounds`, relaunches Xray, persists config,
# and refreshes SSH cached links.
apply_pro_tls_version() {
    local new_mode
    if ! new_mode=$(normalize_tls_mode "${1:-}"); then
        log_error "$(tf tls_bad_mode "${1:-}")"
        return 1
    fi
    if [ "$(config_get mode "lite")" != "pro" ]; then
        log_error "$(t tls_pro_only)"
        return 1
    fi

    # Reload credentials from file first so credentials rotated via Bot/WebApp
    # while SSH was open are picked up without triggering recover_panel_login.
    if [ -f "${CREDENTIALS_FILE:-/root/.govless_credentials}" ] && declare -F load_credentials >/dev/null 2>&1; then
        load_credentials 2>/dev/null || true
    fi
    [ -z "${XUI_USER:-}" ] && declare -F extract_credentials >/dev/null 2>&1 && extract_credentials >/dev/null 2>&1 || true
    setup_api_base

    local _rt tmp_dir http_code _saved_csrf="${API_CSRF_TOKEN:-}"
    _rt=$(_gv_runtime_dir) || return 1
    tmp_dir=$(mktemp -d "${_rt}/govless_tls_apply.XXXXXX") || return 1
    chmod 700 "$tmp_dir" 2>/dev/null || true

    local cookie_file="${tmp_dir}/cookie.txt"
    local login_resp_file="${tmp_dir}/login_resp.json"
    if ! GOVLESS_LOGIN_RESP_FILE="$login_resp_file" api_login_or_recover_safe "$cookie_file" 2; then
        API_CSRF_TOKEN="$_saved_csrf"
        rm -rf "$tmp_dir"
        log_error "$(t tls_apply_login_fail)"
        return 1
    fi

    local db="${XUI_DB:-/etc/x-ui/x-ui.db}" inbound_id=""
    if [ -f "$db" ] && command -v python3 >/dev/null 2>&1; then
        inbound_id=$(python3 - "$db" <<'PYEOF' 2>/dev/null || true
import json, sqlite3, sys
conn = sqlite3.connect(sys.argv[1], timeout=3)
conn.execute("PRAGMA busy_timeout = 3000")
cols = {r[1] for r in conn.execute("PRAGMA table_info(inbounds)").fetchall()}
rem_col = "remark" if "remark" in cols else "''"
if "protocol" in cols:
    rows = conn.execute(f"SELECT id, stream_settings, port, enable, protocol, {rem_col} FROM inbounds ORDER BY id DESC").fetchall()
else:
    rows = [(r[0], r[1], r[2], r[3], "vless", r[4]) for r in conn.execute(f"SELECT id, stream_settings, port, enable, {rem_col} FROM inbounds ORDER BY id DESC").fetchall()]
conn.close()
tls_rows = []
for iid, ss_raw, port, enable, proto, remark in rows:
    if not enable or str(proto or "vless").strip().lower() != "vless":
        continue
    ss = json.loads(ss_raw or "{}")
    if ss.get("security") == "tls":
        tls_rows.append((int(port or 443), str(remark or ""), iid))
p443 = [x for x in tls_rows if x[0] == 443]
cand = ([x for x in p443 if x[1].startswith("govless-")] or p443) if p443 else ([x for x in tls_rows if x[1].startswith("govless-")] or tls_rows)
picked = cand[0][2] if cand else None
if picked is not None:
    print(picked)
PYEOF
        )
    fi
    if [ -z "$inbound_id" ]; then
        API_CSRF_TOKEN="$_saved_csrf"
        rm -rf "$tmp_dir"
        log_error "$(t tls_inbound_missing)"
        return 1
    fi

    http_code=$(_api_cfg "${API_BASE}/panel/api/inbounds/get/${inbound_id}" \
        | curl -q -sk -K - -w '%{http_code}' -o "${tmp_dir}/get.json" -b "$cookie_file" 2>/dev/null) || http_code=""
    if [ "$http_code" != "200" ] || [ ! -s "${tmp_dir}/get.json" ]; then
        API_CSRF_TOKEN="$_saved_csrf"
        rm -rf "$tmp_dir"
        log_error "$(t tls_apply_failed)"
        return 1
    fi

    if ! python3 - "$new_mode" "$tmp_dir" <<'PYEOF'
import json, os, sys, urllib.parse

new_mode, tmp_dir = sys.argv[1], sys.argv[2]
raw = json.load(open(os.path.join(tmp_dir, "get.json")))
cur = raw.get("obj") if isinstance(raw, dict) and raw.get("obj") else raw
if not isinstance(cur, dict) or not cur.get("port") or not cur.get("settings") or not cur.get("streamSettings"):
    sys.exit(1)

ss_raw = cur["streamSettings"]
st_raw = cur["settings"]
ss = json.loads(ss_raw) if isinstance(ss_raw, str) else dict(ss_raw)
st = json.loads(st_raw) if isinstance(st_raw, str) else dict(st_raw)
if ss.get("security") != "tls":
    sys.exit(1)

def _norm_cli(c):
    out = dict(c)
    for k in ("limitIp", "totalGB", "expiryTime", "tgId", "reset"):
        v = out.get(k)
        if isinstance(v, bool):
            out[k] = int(v)
        elif isinstance(v, int):
            pass
        elif isinstance(v, str) and v.strip().lstrip("-").isdigit():
            out[k] = int(v.strip())
        else:
            out[k] = 0
    en = out.get("enable", True)
    if isinstance(en, str):
        out["enable"] = en.strip().lower() not in ("0", "false", "no", "")
    else:
        out["enable"] = bool(en)
    return out

network = ss.get("network") or "tcp"
min_ver = "1.3" if new_mode == "1.3" else "1.2"
max_ver = "1.2" if new_mode == "1.2" else "1.3"
target_flow = "xtls-rprx-vision" if (network == "tcp" and max_ver == "1.3") else ""

TLS12_AEAD_SUITES = (
    "TLS_ECDHE_ECDSA_WITH_AES_128_GCM_SHA256:"
    "TLS_ECDHE_RSA_WITH_AES_128_GCM_SHA256:"
    "TLS_ECDHE_ECDSA_WITH_AES_256_GCM_SHA384:"
    "TLS_ECDHE_RSA_WITH_AES_256_GCM_SHA384:"
    "TLS_ECDHE_ECDSA_WITH_CHACHA20_POLY1305_SHA256:"
    "TLS_ECDHE_RSA_WITH_CHACHA20_POLY1305_SHA256"
)
ts = ss.setdefault("tlsSettings", {})
ts["minVersion"] = min_ver
ts["maxVersion"] = max_ver
cur_cs = str(ts.get("cipherSuites") or "")
if max_ver == "1.2":
    if not cur_cs:
        ts["cipherSuites"] = TLS12_AEAD_SUITES
else:
    if cur_cs == TLS12_AEAD_SUITES:
        ts["cipherSuites"] = ""

client_lines = []
for idx, cli in enumerate(st.get("clients") or []):
    em = str(cli.get("email") or "")
    if em:
        orig_obj = _norm_cli(cli)
        orig_obj["flow"] = str(cli.get("flow") or "")
        orig_path = os.path.join(tmp_dir, f"orig_cli_{idx}.json")
        with open(orig_path, "w") as f:
            json.dump(orig_obj, f)

        obj = _norm_cli(cli)
        obj["flow"] = target_flow
        cpath = os.path.join(tmp_dir, f"cli_{idx}.json")
        with open(cpath, "w") as f:
            json.dump(obj, f)
        client_lines.append(f"{urllib.parse.quote(em, safe='')}\t{cpath}\t{orig_path}")
    cli["flow"] = target_flow

if client_lines:
    with open(os.path.join(tmp_dir, "clients.list"), "w") as f:
        f.write("\n".join(client_lines) + "\n")

upd = dict(cur)
for k in ("clientStats", " clientStats"):
    upd.pop(k, None)
upd["streamSettings"] = json.dumps(ss)
upd["settings"] = json.dumps(st)
for k in ("sniffing", "allocate"):
    if isinstance(upd.get(k), (dict, list)):
        upd[k] = json.dumps(upd[k])
with open(os.path.join(tmp_dir, "inbound.json"), "w") as f:
    json.dump(upd, f)
PYEOF
    then
        API_CSRF_TOKEN="$_saved_csrf"
        rm -rf "$tmp_dir"
        log_error "$(t tls_apply_failed)"
        return 1
    fi

    local applied_rollbacks=()
    _rollback_tls_clients() {
        local _rb _rem _rpath
        for _rb in "${applied_rollbacks[@]}"; do
            _rem="${_rb%%$'\t'*}"
            _rpath="${_rb#*$'\t'}"
            [ -n "$_rem" ] && [ -f "$_rpath" ] || continue
            _api_cfg "${API_BASE}/panel/api/clients/update/${_rem}" csrf \
                | curl -q -sk -K - -o /dev/null -b "$cookie_file" \
                -X POST -H "Content-Type: application/json" -d @"$_rpath" 2>/dev/null || true
        done
    }

    # 1. Update client flows via v3 clients endpoint (404 on v2 is harmless;
    #    inbounds/update below writes full settings JSON for v2).
    if [ -s "${tmp_dir}/clients.list" ]; then
        local enc_em cpath orig_path ccode c_ok
        while IFS=$'\t' read -r enc_em cpath orig_path; do
            [ -n "$enc_em" ] && [ -f "$cpath" ] || continue
            ccode=$(_api_cfg "${API_BASE}/panel/api/clients/update/${enc_em}" csrf \
                | curl -q -sk -K - -w '%{http_code}' -o "${tmp_dir}/cresp.json" -b "$cookie_file" \
                -X POST -H "Content-Type: application/json" -d @"$cpath" 2>/dev/null) || ccode=""
            [ "$ccode" = "404" ] && break
            c_ok=$(python3 -c "import json; print(json.load(open('${tmp_dir}/cresp.json')).get('success', False))" 2>/dev/null || echo "False")
            if [ "$ccode" != "200" ] || [ "$c_ok" != "True" ]; then
                _rollback_tls_clients
                API_CSRF_TOKEN="$_saved_csrf"
                rm -rf "$tmp_dir"
                log_error "$(t tls_apply_failed)"
                return 1
            fi
            applied_rollbacks+=("${enc_em}"$'\t'"${orig_path}")
        done < "${tmp_dir}/clients.list"
    fi

    # 2. Update inbound tlsSettings + settings
    http_code=$(_api_cfg "${API_BASE}/panel/api/inbounds/update/${inbound_id}" csrf \
        | curl -q -sk -K - -w '%{http_code}' -o "${tmp_dir}/iresp.json" -b "$cookie_file" \
        -X POST -H "Content-Type: application/json" -d @"${tmp_dir}/inbound.json" 2>/dev/null) || http_code=""
    local ok
    ok=$(python3 -c "import json; print(json.load(open('${tmp_dir}/iresp.json')).get('success', False))" 2>/dev/null || echo "False")
    if [ "$http_code" != "200" ] || [ "$ok" != "True" ]; then
        _rollback_tls_clients
        API_CSRF_TOKEN="$_saved_csrf"
        rm -rf "$tmp_dir"
        log_error "$(t tls_apply_failed)"
        return 1
    fi

    # 3. Relaunch Xray child process so bin/config.json + sub server pick up changes
    local xr_ok="False"
    http_code=$(_api_cfg "${API_BASE}/panel/api/server/restartXrayService" csrf \
        | curl -q -sk -K - -w '%{http_code}' -o "${tmp_dir}/xresp.json" -b "$cookie_file" \
        -X POST -H "Content-Type: application/json" -d '{}' 2>/dev/null) || http_code=""
    if [ "$http_code" = "200" ]; then
        xr_ok=$(python3 -c "import json; print(json.load(open('${tmp_dir}/xresp.json')).get('success', False))" 2>/dev/null || echo "False")
    fi
    API_CSRF_TOKEN="$_saved_csrf"
    rm -rf "$tmp_dir"

    if [ "$xr_ok" = "True" ]; then
        sleep 1
    else
        systemctl reset-failed x-ui 2>/dev/null || true
        systemctl restart x-ui 2>/dev/null || true
        sleep 2
    fi

    config_set "tls_version" "$new_mode"
    export XUI_TLS_MODE="$new_mode"
    regenerate_links_from_db >/dev/null 2>&1 || true
    log_success "$(tf tls_applied "$new_mode")"
    if command -v govlessctl >/dev/null 2>&1; then
        govlessctl notify-admins \
            --arg "message=🔐 $(tf tls_applied "$new_mode")" \
            --arg event=mode_switched \
            --arg severity=info >/dev/null 2>&1 || true
    fi
    return 0
}


# ── Create VLESS Reality inbound (Lite mode) ────────────────────────────
# Supports transports: tcp, xhttp, grpc (via XUI_TRANSPORT global)
api_create_reality_inbound() {
    local mask_domain="$1"
    local _rt
    _rt=$(_gv_runtime_dir) || return 1
    local cookie_file="${2:-${_rt}/govless_cookie.txt}"
    local inb_port="${3:-443}"
    local inb_listen="${4:-}"
    if ! [[ "$inb_port" =~ ^[0-9]+$ ]] || [ "$inb_port" -lt 1 ] || [ "$inb_port" -gt 65535 ]; then
        inb_port=443
    fi
    local transport="${XUI_TRANSPORT:-tcp}"
    local clients_file="${_rt}/govless_clients.json"
    local payload_file="${_rt}/govless_payload.json"

    log_info "$(t api_creating_inbound)"

    # Validate prerequisites
    [ -f "$clients_file" ] || { log_error "$(t api_clients_file_missing)"; return 1; }
    [ -n "$REALITY_PRIVATE_KEY" ] || { log_error "$(t api_reality_priv_missing)"; return 1; }
    [ -n "$REALITY_PUBLIC_KEY" ] || { log_error "$(t api_reality_pub_missing)"; return 1; }
    # Never build an inbound around an empty/garbage masking domain: dest
    # ":443" makes xray connect to itself in a loop until the kernel OOM-kills
    # it, taking the VPN down (QA BUG-19, P0). Callers must pass a real host.
    if [ -z "$mask_domain" ] || ! valid_domain "$mask_domain"; then
        log_error "$(tf api_bad_mask_domain "${mask_domain:-<empty>}")"
        return 1
    fi

    # Build the payload using Python (injection-safe). The private key comes on
    # fd 3, not as an argument — `ps` shows arguments to every user (stand Н-10).
    if ! python3 - "$mask_domain" "$REALITY_PUBLIC_KEY" "$transport" "${XUI_FP:-safari}" "$_rt" "$inb_port" "$inb_listen" \
            3<<<"$REALITY_PRIVATE_KEY" << 'PYEOF'
import json, os, sys, tempfile

mask_domain = sys.argv[1]
with os.fdopen(3) as _f:
    private_key = _f.read().strip()
public_key = sys.argv[2]
transport = sys.argv[3]
fp = sys.argv[4] if len(sys.argv) > 4 else "safari"
rt_dir = sys.argv[5]
inb_port = int(sys.argv[6]) if len(sys.argv) > 6 and sys.argv[6].isdigit() else 443
inb_listen = sys.argv[7] if len(sys.argv) > 7 else ""

with open(os.path.join(rt_dir, 'govless_clients.json')) as f:
    clients = json.load(f)

target_flow = "xtls-rprx-vision" if transport == "tcp" else ""
for c in clients:
    c["flow"] = target_flow

# Generate short IDs
import secrets
short_ids = [secrets.token_hex(8) for _ in range(4)]

settings = json.dumps({
    "clients": clients,
    "decryption": "none",
    "fallbacks": []
})

# Build transport-specific stream settings
stream = {
    "network": transport,
    "security": "reality",
    "externalProxy": [],
    "realitySettings": {
        "show": False,
        "xver": 0,
        "dest": f"{mask_domain}:443",
        # `www.` only for an apex domain: "www.microsoft.com" used to yield
        # "www.www.microsoft.com" in serverNames (QA BUG-23) — a name the
        # masked site never presents, so that SNI could be fingerprinted.
        "serverNames": ([mask_domain] if mask_domain.startswith("www.") or mask_domain.count(".") > 1
                        else [mask_domain, f"www.{mask_domain}"]),
        "privateKey": private_key,
        "minClient": "",
        "maxClient": "",
        "maxTimediff": 0,
        "shortIds": short_ids,
        "settings": {
            "publicKey": public_key,
            "fingerprint": fp,
            "serverName": "",
            "spiderX": "/"
        }
    }
}

if transport == "tcp":
    stream["tcpSettings"] = {
        "acceptProxyProtocol": False,
        "header": {"type": "none"}
    }
elif transport == "xhttp":
    stream["xhttpSettings"] = {
        "path": "/",
        "host": "",
        "mode": "auto"
    }
elif transport == "grpc":
    stream["grpcSettings"] = {
        "serviceName": "govless",
        "multiMode": True
    }

stream_settings = json.dumps(stream)

sniffing = json.dumps({
    "enabled": True,
    "destOverride": ["http", "tls"],
    "metadataOnly": False,
    "routeOnly": True
})

payload = {
    "up": 0,
    "down": 0,
    "total": 0,
    "remark": f"govless-vless-reality-{transport}",
    "enable": True,
    "expiryTime": 0,
    "listen": inb_listen,
    "port": inb_port,
    "protocol": "vless",
    "settings": settings,
    "streamSettings": stream_settings,
    "sniffing": sniffing,
    "allocate": json.dumps({"strategy": "always", "refresh": 5, "concurrency": 3})
}

pay_path = os.path.join(rt_dir, 'govless_payload.json')
fd, _tmp_pay = tempfile.mkstemp(prefix=".govless_pay_", dir=rt_dir)
try:
    os.fchmod(fd, 0o600)
    with os.fdopen(fd, 'w') as f:
        json.dump(payload, f)
    os.replace(_tmp_pay, pay_path)
except Exception:
    try:
        os.unlink(_tmp_pay)
    except OSError:
        pass
    raise
PYEOF
    then
        log_error "$(t api_reality_payload_fail)"
        return 1
    fi

    # Send the request
    local http_code _resp_tmp
    _resp_tmp=$(mktemp "${_rt}/govless_api_resp.XXXXXX") || return 1
    chmod 600 "$_resp_tmp" 2>/dev/null || true
    http_code=$(_api_cfg "${API_BASE}/panel/api/inbounds/add" csrf | curl -q -sk -K - -w '%{http_code}' -o "$_resp_tmp" \
        -b "$cookie_file" \
        -X POST \
        -H "Content-Type: application/json" \
        -d @"$payload_file" 2>/dev/null)

    local success
    success=$(python3 -c "import json,sys; d=json.load(open(sys.argv[1])); print(d.get('success', False))" "$_resp_tmp" 2>/dev/null || echo "False")

    if [ "$success" = "True" ]; then
        rm -f "$_resp_tmp" 2>/dev/null || true
        local _rflow=""
        [ "$transport" = "tcp" ] && _rflow="xtls-rprx-vision"
        _sync_v3_clients_flow "$_rflow" "$cookie_file"
        log_success "$(tf api_inbound_created "$inb_port")"
        return 0
    else
        local msg
        msg=$(python3 -c "import json,sys; d=json.load(open(sys.argv[1])); print(d.get('msg', 'unknown'))" "$_resp_tmp" 2>/dev/null || echo "HTTP $http_code")
        rm -f "$_resp_tmp" 2>/dev/null || true
        log_error "$(t api_inbound_failed): $msg"
        return 1
    fi
}

# ── Create VLESS TLS inbound (Pro mode) ─────────────────────────────────
api_create_tls_inbound() {
    local domain="$1"           # e.g. "example.com"
    local cert_file="$2"        # /etc/letsencrypt/live/$domain/fullchain.pem
    local key_file="$3"         # /etc/letsencrypt/live/$domain/privkey.pem
    local _rt
    _rt=$(_gv_runtime_dir) || return 1
    local cookie_file="${4:-${_rt}/govless_cookie.txt}"
    local inb_port="${5:-443}"
    local inb_listen="${6:-}"
    if ! [[ "$inb_port" =~ ^[0-9]+$ ]] || [ "$inb_port" -lt 1 ] || [ "$inb_port" -gt 65535 ]; then
        inb_port=443
    fi
    local clients_file="${_rt}/govless_clients.json"
    local payload_file="${_rt}/govless_payload.json"

    log_info "$(t api_creating_inbound)"

    # Validate prerequisites
    [ -f "$clients_file" ] || { log_error "$(t api_clients_file_missing)"; return 1; }

    local transport="${XUI_TRANSPORT:-tcp}"
    local tls_mode
    tls_mode="$(_pro_tls_mode)"
    if ! python3 - "$domain" "$cert_file" "$key_file" "$transport" "${XUI_FP:-safari}" "$tls_mode" "$_rt" "$inb_port" "$inb_listen" << 'PYEOF'
import json, os, sys, tempfile

domain = sys.argv[1]
cert_file = sys.argv[2]
key_file = sys.argv[3]
transport = sys.argv[4]
fp = sys.argv[5] if len(sys.argv) > 5 else "safari"
tls_mode = sys.argv[6] if len(sys.argv) > 6 else "1.2-1.3"
rt_dir = sys.argv[7]
inb_port = int(sys.argv[8]) if len(sys.argv) > 8 and sys.argv[8].isdigit() else 443
inb_listen = sys.argv[9] if len(sys.argv) > 9 else ""

min_ver = "1.3" if tls_mode == "1.3" else "1.2"
max_ver = "1.2" if tls_mode == "1.2" else "1.3"
target_flow = "xtls-rprx-vision" if (transport == "tcp" and max_ver == "1.3") else ""
tls12_aead_suites = (
    "TLS_ECDHE_ECDSA_WITH_AES_128_GCM_SHA256:"
    "TLS_ECDHE_RSA_WITH_AES_128_GCM_SHA256:"
    "TLS_ECDHE_ECDSA_WITH_AES_256_GCM_SHA384:"
    "TLS_ECDHE_RSA_WITH_AES_256_GCM_SHA384:"
    "TLS_ECDHE_ECDSA_WITH_CHACHA20_POLY1305_SHA256:"
    "TLS_ECDHE_RSA_WITH_CHACHA20_POLY1305_SHA256"
)

with open(os.path.join(rt_dir, 'govless_clients.json')) as f:
    clients = json.load(f)

for c in clients:
    c["flow"] = target_flow

settings = json.dumps({
    "clients": clients,
    "decryption": "none",
    "fallbacks": [{"dest": 80}] if transport == "tcp" else []
})

stream = {
    "network": transport,
    "security": "tls",
    "externalProxy": [],
    "tlsSettings": {
        "serverName": domain,
        "minVersion": min_ver,
        "maxVersion": max_ver,
        "cipherSuites": tls12_aead_suites if max_ver == "1.2" else "",
        "rejectUnknownSni": True,
        "disableSystemRoot": False,
        "enableSessionResumption": False,
        "certificates": [{
            "certificateFile": cert_file,
            "keyFile": key_file,
            "ocspStapling": 3600,
            "oneTimeLoading": False,
            "usage": "encipherment",
            "buildChain": False
        }],
        "settings": {
            "allowInsecure": False,
            "fingerprint": fp
        }
    },
}

# Transport-specific stream settings + ALPN (XHTTP/gRPC require h2)
if transport == "tcp":
    stream["tlsSettings"]["alpn"] = ["http/1.1"]
    stream["tcpSettings"] = {"acceptProxyProtocol": False, "header": {"type": "none"}}
elif transport == "xhttp":
    stream["tlsSettings"]["alpn"] = ["h2", "http/1.1"]
    stream["xhttpSettings"] = {"path": "/", "host": "", "mode": "auto"}
elif transport == "grpc":
    stream["tlsSettings"]["alpn"] = ["h2"]
    stream["grpcSettings"] = {"serviceName": "govless", "multiMode": True}

stream_settings = json.dumps(stream)

sniffing = json.dumps({
    "enabled": True,
    "destOverride": ["http", "tls"],
    "metadataOnly": False,
    "routeOnly": True
})

payload = {
    "up": 0,
    "down": 0,
    "total": 0,
    "remark": "govless-vless-tls",
    "enable": True,
    "expiryTime": 0,
    "listen": inb_listen,
    "port": inb_port,
    "protocol": "vless",
    "settings": settings,
    "streamSettings": stream_settings,
    "sniffing": sniffing,
    "allocate": json.dumps({"strategy": "always", "refresh": 5, "concurrency": 3})
}

pay_path = os.path.join(rt_dir, 'govless_payload.json')
fd, _tmp_pay = tempfile.mkstemp(prefix=".govless_pay_", dir=rt_dir)
try:
    os.fchmod(fd, 0o600)
    with os.fdopen(fd, 'w') as f:
        json.dump(payload, f)
    os.replace(_tmp_pay, pay_path)
except Exception:
    try:
        os.unlink(_tmp_pay)
    except OSError:
        pass
    raise
PYEOF
    then
        log_error "$(t api_tls_payload_fail)"
        return 1
    fi

    local http_code _resp_tmp
    _resp_tmp=$(mktemp "${_rt}/govless_api_resp.XXXXXX") || return 1
    chmod 600 "$_resp_tmp" 2>/dev/null || true
    http_code=$(_api_cfg "${API_BASE}/panel/api/inbounds/add" csrf | curl -q -sk -K - -w '%{http_code}' -o "$_resp_tmp" \
        -b "$cookie_file" \
        -X POST \
        -H "Content-Type: application/json" \
        -d @"$payload_file" 2>/dev/null)

    local success
    success=$(python3 -c "import json,sys; d=json.load(open(sys.argv[1])); print(d.get('success', False))" "$_resp_tmp" 2>/dev/null || echo "False")

    if [ "$success" = "True" ]; then
        rm -f "$_resp_tmp" 2>/dev/null || true
        local _tflow=""
        if [ "$transport" = "tcp" ] && _pro_tls_has_vision "$tls_mode"; then
            _tflow="xtls-rprx-vision"
        fi
        _sync_v3_clients_flow "$_tflow" "$cookie_file"
        log_success "$(tf api_inbound_created "$inb_port")"
        return 0
    else
        local msg
        msg=$(python3 -c "import json,sys; d=json.load(open(sys.argv[1])); print(d.get('msg', 'unknown'))" "$_resp_tmp" 2>/dev/null || echo "HTTP $http_code")
        rm -f "$_resp_tmp" 2>/dev/null || true
        log_error "$(t api_inbound_failed): $msg"
        return 1
    fi
}

# ── Update existing active :443 Reality/TLS inbound on in-place reinstall (HC-01) ──
# Preserves existing client UUIDs/subIds and (in Lite) Reality keypair/shortIds
# while applying the newly chosen mask_domain/domain, transport, and fingerprint.
api_reconfigure_existing_reality_inbound() {
    local mask_domain="$1"
    local _rt
    _rt=$(_gv_runtime_dir) || return 1
    local cookie_file="${2:-${_rt}/govless_cookie.txt}"
    local db="${XUI_DB:-/etc/x-ui/x-ui.db}"
    local transport="${XUI_TRANSPORT:-tcp}"
    local fp="${XUI_FP:-safari}"
    [ -f "$db" ] || return 1
    if [ -z "$mask_domain" ] || ! valid_domain "$mask_domain"; then
        log_error "$(tf api_bad_mask_domain "${mask_domain:-<empty>}")"
        return 1
    fi

    local tmp_dir meta_out inb_id _rflow=""
    tmp_dir=$(mktemp -d "${_rt}/govless_reconf_r.XXXXXX") || return 1
    [ "$transport" = "tcp" ] && _rflow="xtls-rprx-vision"

    if ! meta_out=$(python3 - "$db" "$mask_domain" "$transport" "$fp" "${GOVLESS_CONFIG:-/opt/govless/config.json}" "$tmp_dir" <<'PYEOF' 2>/dev/null
import json, os, secrets, sqlite3, sys
db, mask_domain, transport, fp, cfg_p, tmp_dir = sys.argv[1:7]
conn = sqlite3.connect(db, timeout=5)
conn.row_factory = sqlite3.Row
conn.execute("PRAGMA busy_timeout = 5000")
rows = conn.execute("SELECT * FROM inbounds WHERE enable=1 ORDER BY id DESC").fetchall()
conn.close()
reality_rows = []
for r in rows:
    rd = dict(r)
    if str(rd.get("protocol") or "vless").strip().lower() != "vless":
        continue
    try:
        rss = json.loads(rd.get("stream_settings", rd.get("streamSettings")) or "{}")
    except Exception:
        continue
    if rss.get("security") == "reality":
        reality_rows.append(rd)
p443 = [rd for rd in reality_rows if int(rd.get("port") or 443) == 443]
cand = ([rd for rd in p443 if str(rd.get("remark") or "").startswith("govless-")] or p443) if p443 else ([rd for rd in reality_rows if str(rd.get("remark") or "").startswith("govless-")] or reality_rows)
d = cand[0] if cand else None
if not d:
    sys.exit(1)
inb_id = int(d["id"])
inb_port = int(d.get("port") or 443)
st = json.loads(d.get("settings") or "{}")
ss = json.loads(d.get("stream_settings", d.get("streamSettings")) or "{}")
clients = st.get("clients") or []
target_flow = "xtls-rprx-vision" if transport == "tcp" else ""
for c in clients:
    c["flow"] = target_flow
st["clients"] = clients

rs = ss.get("realitySettings") or {}
rset = rs.get("settings") or {}
priv = rs.get("privateKey") or ""
pub = rset.get("publicKey") or rs.get("publicKey") or ""
if (not priv or not pub) and os.path.isfile(cfg_p):
    try:
        cfg = json.load(open(cfg_p, encoding="utf-8"))
        priv = priv or cfg.get("reality_private_key") or ""
        pub = pub or cfg.get("reality_public_key") or ""
    except Exception:
        pass
if not priv or not pub:
    sys.exit(2)
short_ids = rs.get("shortIds") or [secrets.token_hex(8) for _ in range(4)]

new_server_names = ([mask_domain] if mask_domain.startswith("www.") or mask_domain.count(".") > 1
                    else [mask_domain, f"www.{mask_domain}"])
old_sn = str(rset.get("serverName") or "").strip()
# Keep realitySettings.settings.serverName aligned with the new mask_domain on 1->1 reinstall (R4-L04).
new_sn = old_sn if (old_sn and old_sn in new_server_names) else (mask_domain if old_sn else "")

stream = {
    "network": transport,
    "security": "reality",
    "externalProxy": ss.get("externalProxy") or [],
    "realitySettings": {
        "show": bool(rs.get("show", False)),
        "xver": int(rs.get("xver", 0) or 0),
        "dest": f"{mask_domain}:443",
        "serverNames": new_server_names,
        "privateKey": priv,
        "minClient": rs.get("minClient", ""),
        "maxClient": rs.get("maxClient", ""),
        "maxTimediff": int(rs.get("maxTimediff", 0) or 0),
        "shortIds": short_ids,
        "settings": {
            "publicKey": pub,
            "fingerprint": fp,
            "serverName": new_sn,
            "spiderX": rset.get("spiderX", "/"),
        },
    },
}
if transport == "tcp":
    stream["tcpSettings"] = {"acceptProxyProtocol": False, "header": {"type": "none"}}
elif transport == "xhttp":
    stream["xhttpSettings"] = {"path": "/", "host": "", "mode": "auto"}
elif transport == "grpc":
    stream["grpcSettings"] = {"serviceName": "govless", "multiMode": True}

payload = {
    "up": int(d.get("up") or 0),
    "down": int(d.get("down") or 0),
    "total": int(d.get("total") or 0),
    "remark": f"govless-vless-reality-{transport}",
    "enable": True,
    "expiryTime": int(d.get("expiry_time", d.get("expiryTime", 0)) or 0),
    "listen": d.get("listen") or "",
    "port": inb_port,
    "protocol": "vless",
    "settings": json.dumps(st),
    "streamSettings": json.dumps(stream),
    "sniffing": d.get("sniffing") or json.dumps({"enabled": True, "destOverride": ["http", "tls"], "metadataOnly": False, "routeOnly": True}),
    "allocate": d.get("allocate") or json.dumps({"strategy": "always", "refresh": 5, "concurrency": 3}),
}
with open(os.path.join(tmp_dir, "payload.json"), "w", encoding="utf-8") as f:
    json.dump(payload, f)
with open(os.path.join(tmp_dir, "keys.txt"), "w", encoding="utf-8") as f:
    f.write(f"{priv}\n{pub}\n")
print(f"{inb_id}|{len(clients)}|{inb_port}")
PYEOF
    ); then
        rm -rf "$tmp_dir"
        return 1
    fi

    IFS='|' read -r inb_id REUSED_USERS_COUNT REUSED_INBOUND_PORT <<< "$meta_out"
    REALITY_PRIVATE_KEY=$(sed -n '1p' "${tmp_dir}/keys.txt" 2>/dev/null || echo "")
    REALITY_PUBLIC_KEY=$(sed -n '2p' "${tmp_dir}/keys.txt" 2>/dev/null || echo "")

    # Merge payload over GET /panel/api/inbounds/get/${inb_id} obj (stripping
    # clientStats) so 3X-UI v3.12+ panel columns (trafficReset, subSortIndex,
    # excludeFromSub, etc.) are preserved, and execute inbounds/update BEFORE
    # _sync_v3_clients_flow so network=tcp is committed before Vision flow sync (R2-01).
    local _get_code=""
    _get_code=$(_api_cfg "${API_BASE}/panel/api/inbounds/get/${inb_id}" \
        | curl -q -sk -K - -w '%{http_code}' -o "${tmp_dir}/iget.json" -b "$cookie_file" 2>/dev/null) || _get_code=""
    if [ "$_get_code" = "200" ]; then
        python3 - "${tmp_dir}/iget.json" "${tmp_dir}/payload.json" <<'PYEOF' 2>/dev/null || true
import json, sys
resp = json.load(open(sys.argv[1], encoding="utf-8"))
if resp.get("success") and isinstance(resp.get("obj"), dict):
    base = dict(resp["obj"])
    for k in ("clientStats", " clientStats"):
        base.pop(k, None)
    core = json.load(open(sys.argv[2], encoding="utf-8"))
    base.update(core)
    with open(sys.argv[2], "w", encoding="utf-8") as f:
        json.dump(base, f)
PYEOF
    fi

    local http_code ok
    http_code=$(_api_cfg "${API_BASE}/panel/api/inbounds/update/${inb_id}" csrf \
        | curl -q -sk -K - -w '%{http_code}' -o "${tmp_dir}/resp.json" -b "$cookie_file" \
        -X POST -H "Content-Type: application/json" -d @"${tmp_dir}/payload.json" 2>/dev/null) || http_code=""
    ok=$(python3 -c "import json,sys; print(json.load(open(sys.argv[1])).get('success', False))" "${tmp_dir}/resp.json" 2>/dev/null || echo "False")
    rm -rf "$tmp_dir"
    if [ "$http_code" = "200" ] && [ "$ok" = "True" ]; then
        _sync_v3_clients_flow "$_rflow" "$cookie_file"
        return 0
    fi
    return 1
}

api_reconfigure_existing_tls_inbound() {
    local domain="$1"
    local cert_file="$2"
    local key_file="$3"
    local _rt
    _rt=$(_gv_runtime_dir) || return 1
    local cookie_file="${4:-${_rt}/govless_cookie.txt}"
    local db="${XUI_DB:-/etc/x-ui/x-ui.db}"
    local transport="${XUI_TRANSPORT:-tcp}"
    local fp="${XUI_FP:-safari}"
    local tls_mode
    tls_mode="$(get_active_pro_tls_mode)"
    [ -f "$db" ] || return 1

    local tmp_dir meta_out inb_id _tflow=""
    tmp_dir=$(mktemp -d "${_rt}/govless_reconf_t.XXXXXX") || return 1
    if [ "$transport" = "tcp" ] && _pro_tls_has_vision "$tls_mode"; then
        _tflow="xtls-rprx-vision"
    fi

    if ! meta_out=$(python3 - "$db" "$domain" "$cert_file" "$key_file" "$transport" "$fp" "$tls_mode" "$tmp_dir" <<'PYEOF' 2>/dev/null
import json, os, sqlite3, sys
db, domain, cert_file, key_file, transport, fp, tls_mode, tmp_dir = sys.argv[1:9]
conn = sqlite3.connect(db, timeout=5)
conn.row_factory = sqlite3.Row
conn.execute("PRAGMA busy_timeout = 5000")
rows = conn.execute("SELECT * FROM inbounds WHERE enable=1 ORDER BY id DESC").fetchall()
conn.close()
tls_rows = []
for r in rows:
    rd = dict(r)
    if str(rd.get("protocol") or "vless").strip().lower() != "vless":
        continue
    try:
        tss = json.loads(rd.get("stream_settings", rd.get("streamSettings")) or "{}")
    except Exception:
        continue
    if tss.get("security") == "tls":
        tls_rows.append(rd)
p443 = [rd for rd in tls_rows if int(rd.get("port") or 443) == 443]
cand = ([rd for rd in p443 if str(rd.get("remark") or "").startswith("govless-")] or p443) if p443 else ([rd for rd in tls_rows if str(rd.get("remark") or "").startswith("govless-")] or tls_rows)
d = cand[0] if cand else None
if not d:
    sys.exit(1)
inb_id = int(d["id"])
inb_port = int(d.get("port") or 443)
st = json.loads(d.get("settings") or "{}")
ss = json.loads(d.get("stream_settings", d.get("streamSettings")) or "{}")

min_ver = "1.3" if tls_mode == "1.3" else "1.2"
max_ver = "1.2" if tls_mode == "1.2" else "1.3"
target_flow = "xtls-rprx-vision" if (transport == "tcp" and max_ver == "1.3") else ""
tls12_aead_suites = (
    "TLS_ECDHE_ECDSA_WITH_AES_128_GCM_SHA256:"
    "TLS_ECDHE_RSA_WITH_AES_128_GCM_SHA256:"
    "TLS_ECDHE_ECDSA_WITH_AES_256_GCM_SHA384:"
    "TLS_ECDHE_RSA_WITH_AES_256_GCM_SHA384:"
    "TLS_ECDHE_ECDSA_WITH_CHACHA20_POLY1305_SHA256:"
    "TLS_ECDHE_RSA_WITH_CHACHA20_POLY1305_SHA256"
)
old_cs = str((ss.get("tlsSettings") or {}).get("cipherSuites") or "")
if max_ver == "1.2":
    new_cs = old_cs if old_cs else tls12_aead_suites
else:
    new_cs = "" if old_cs == tls12_aead_suites else old_cs

clients = st.get("clients") or []
for c in clients:
    c["flow"] = target_flow
st["clients"] = clients
st["fallbacks"] = [{"dest": 80}] if transport == "tcp" else []

stream = {
    "network": transport,
    "security": "tls",
    "externalProxy": ss.get("externalProxy") or [],
    "tlsSettings": {
        "serverName": domain,
        "minVersion": min_ver,
        "maxVersion": max_ver,
        "cipherSuites": new_cs,
        "rejectUnknownSni": True,
        "disableSystemRoot": False,
        "enableSessionResumption": False,
        "certificates": [{
            "certificateFile": cert_file,
            "keyFile": key_file,
            "ocspStapling": 3600,
            "oneTimeLoading": False,
            "usage": "encipherment",
            "buildChain": False,
        }],
        "settings": {
            "allowInsecure": False,
            "fingerprint": fp,
        },
    },
}
if transport == "tcp":
    stream["tlsSettings"]["alpn"] = ["http/1.1"]
    stream["tcpSettings"] = {"acceptProxyProtocol": False, "header": {"type": "none"}}
elif transport == "xhttp":
    stream["tlsSettings"]["alpn"] = ["h2", "http/1.1"]
    stream["xhttpSettings"] = {"path": "/", "host": "", "mode": "auto"}
elif transport == "grpc":
    stream["tlsSettings"]["alpn"] = ["h2"]
    stream["grpcSettings"] = {"serviceName": "govless", "multiMode": True}

payload = {
    "up": int(d.get("up") or 0),
    "down": int(d.get("down") or 0),
    "total": int(d.get("total") or 0),
    "remark": "govless-vless-tls",
    "enable": True,
    "expiryTime": int(d.get("expiry_time", d.get("expiryTime", 0)) or 0),
    "listen": d.get("listen") or "",
    "port": inb_port,
    "protocol": "vless",
    "settings": json.dumps(st),
    "streamSettings": json.dumps(stream),
    "sniffing": d.get("sniffing") or json.dumps({"enabled": True, "destOverride": ["http", "tls"], "metadataOnly": False, "routeOnly": True}),
    "allocate": d.get("allocate") or json.dumps({"strategy": "always", "refresh": 5, "concurrency": 3}),
}
with open(os.path.join(tmp_dir, "payload.json"), "w", encoding="utf-8") as f:
    json.dump(payload, f)
print(f"{inb_id}|{len(clients)}|{inb_port}")
PYEOF
    ); then
        rm -rf "$tmp_dir"
        return 1
    fi

    IFS='|' read -r inb_id REUSED_USERS_COUNT REUSED_INBOUND_PORT <<< "$meta_out"

    local _get_code=""
    _get_code=$(_api_cfg "${API_BASE}/panel/api/inbounds/get/${inb_id}" \
        | curl -q -sk -K - -w '%{http_code}' -o "${tmp_dir}/iget.json" -b "$cookie_file" 2>/dev/null) || _get_code=""
    if [ "$_get_code" = "200" ]; then
        python3 - "${tmp_dir}/iget.json" "${tmp_dir}/payload.json" <<'PYEOF' 2>/dev/null || true
import json, sys
resp = json.load(open(sys.argv[1], encoding="utf-8"))
if resp.get("success") and isinstance(resp.get("obj"), dict):
    base = dict(resp["obj"])
    for k in ("clientStats", " clientStats"):
        base.pop(k, None)
    core = json.load(open(sys.argv[2], encoding="utf-8"))
    base.update(core)
    with open(sys.argv[2], "w", encoding="utf-8") as f:
        json.dump(base, f)
PYEOF
    fi

    local http_code ok
    http_code=$(_api_cfg "${API_BASE}/panel/api/inbounds/update/${inb_id}" csrf \
        | curl -q -sk -K - -w '%{http_code}' -o "${tmp_dir}/resp.json" -b "$cookie_file" \
        -X POST -H "Content-Type: application/json" -d @"${tmp_dir}/payload.json" 2>/dev/null) || http_code=""
    ok=$(python3 -c "import json,sys; print(json.load(open(sys.argv[1])).get('success', False))" "${tmp_dir}/resp.json" 2>/dev/null || echo "False")
    rm -rf "$tmp_dir"
    if [ "$http_code" = "200" ] && [ "$ok" = "True" ]; then
        _sync_v3_clients_flow "$_tflow" "$cookie_file"
        return 0
    fi
    return 1
}

# ── Generate clients JSON array ─────────────────────────────────────────
generate_clients() {
    local count="${1:-10}"
    local mode="${2:-lite}"     # lite (Reality) or pro (TLS)
    local names=()
    local used_names=""

    # Generate unique names
    declare -A seen_names
    while [ ${#names[@]} -lt "$count" ]; do
        local name
        name=$(generate_random_name)
        if [ -z "${seen_names[$name]+x}" ]; then
            names+=("$name")
            seen_names[$name]=1
        fi
    done
    unset seen_names

    # Build JSON array with Python
    # flow=xtls-rprx-vision requires TCP AND outer TLS 1.3 (Reality or Pro 1.2-1.3 / 1.3);
    # Pro default TLS 1.2 (maxVersion=1.2) and non-TCP transports use flow="".
    local transport="${XUI_TRANSPORT:-tcp}"
    local flow=""
    if [ "$transport" = "tcp" ]; then
        if [ "$mode" = "pro" ]; then
            if _pro_tls_has_vision "$(_pro_tls_mode)"; then
                flow="xtls-rprx-vision"
            fi
        else
            flow="xtls-rprx-vision"
        fi
    fi

    local _rt
    _rt=$(_gv_runtime_dir) || return 1
    if ! python3 - "$mode" "$flow" "$_rt" "${names[@]}" << 'PYEOF'
import json, os, sys, tempfile, uuid

mode = sys.argv[1]
flow = sys.argv[2]
rt_dir = sys.argv[3]
names = sys.argv[4:]

clients = []
for name in names:
    client_id = str(uuid.uuid4())
    client = {
        "id": client_id,
        "alterId": 0,
        "email": name,
        "limitIp": 0,
        "totalGB": 0,
        "expiryTime": 0,
        "enable": True,
        "tgId": 0,
        "subId": client_id,
        "comment": f"goVLESS user {name}",
        "reset": 0
    }
    # Reality: flow = xtls-rprx-vision; TLS: also xtls-rprx-vision
    client["flow"] = flow
    clients.append(client)

def _atomic_write_tmp(path, obj):
    fd, tmp = tempfile.mkstemp(prefix=".govless_cli_", dir=rt_dir)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, 'w') as f:
            json.dump(obj, f)
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise

_atomic_write_tmp(os.path.join(rt_dir, 'govless_clients.json'), clients)

# Also save name→uuid mapping for VLESS link generation
mapping = {c["email"]: c["id"] for c in clients}
_atomic_write_tmp(os.path.join(rt_dir, 'govless_users_map.json'), mapping)
PYEOF
    then
        log_error "$(t api_clients_gen_fail)"
        return 1
    fi
}

# ── Generate VLESS link ─────────────────────────────────────────────────
generate_vless_link_reality() {
    local uuid="$1"
    local name="$2"
    local server_ip="$3"
    local mask_domain="$4"
    local public_key="$5"
    local short_id="$6"
    local transport="${7:-tcp}"
    local port="${8:-443}"

    python3 - "$uuid" "$name" "$server_ip" "$mask_domain" "$public_key" "$short_id" "$transport" "${XUI_FP:-safari}" "$port" <<'PYEOF'
import sys, urllib.parse
quote = lambda x: urllib.parse.quote(str(x), safe="")
uuid, name, raw_ip, sni, pbk, sid, transport, fp, port = sys.argv[1:10]
fp = fp.strip() or "safari"
ip_clean = raw_ip[1:-1] if (raw_ip.startswith("[") and raw_ip.endswith("]")) else raw_ip
host_uri = f"[{ip_clean}]" if ":" in ip_clean else ip_clean
params = f"encryption=none&type={quote(transport)}&security=reality&pbk={quote(pbk)}&fp={quote(fp)}&sni={quote(sni)}&sid={quote(sid)}&spx=%2F"
if transport == "tcp":
    params += "&flow=xtls-rprx-vision"
elif transport == "grpc":
    params += "&serviceName=govless&mode=multi"
elif transport == "xhttp":
    params += "&path=%2F&mode=auto"
print(f"vless://{uuid}@{host_uri}:{port}?{params}#{quote(name)}")
PYEOF
}

generate_vless_link_tls() {
    local uuid="$1"
    local name="$2"
    local domain="$3"
    local transport="${4:-${XUI_TRANSPORT:-tcp}}"
    local tls_mode="${5:-$(_pro_tls_mode)}"
    local port="${6:-443}"

    local has_vision="0"
    _pro_tls_has_vision "$tls_mode" && has_vision="1"

    python3 - "$uuid" "$name" "$domain" "$transport" "${XUI_FP:-safari}" "$has_vision" "$port" <<'PYEOF'
import sys, urllib.parse
quote = lambda x: urllib.parse.quote(str(x), safe="")
uuid, name, raw_host, transport, fp, has_vision, port = sys.argv[1:8]
fp = fp.strip() or "safari"
host_clean = raw_host[1:-1] if (raw_host.startswith("[") and raw_host.endswith("]")) else raw_host
host_uri = f"[{host_clean}]" if ":" in host_clean else host_clean
params = f"encryption=none&type={quote(transport)}&security=tls&sni={quote(host_clean)}&fp={quote(fp)}"
if transport == "tcp":
    params += "&alpn=http%2F1.1"
    if has_vision == "1":
        params += "&flow=xtls-rprx-vision"
elif transport == "grpc":
    params += "&alpn=h2&serviceName=govless&mode=multi"
elif transport == "xhttp":
    params += "&alpn=h2%2Chttp%2F1.1&path=%2F&mode=auto"
print(f"vless://{uuid}@{host_uri}:{port}?{params}#{quote(name)}")
PYEOF
}

# ── Generate all VLESS links and save ───────────────────────────────────
generate_all_vless_links() {
    local mode="$1"             # lite or pro
    local server="$2"           # IP (lite) or domain (pro)
    local mask_domain="${3:-}"   # only for lite mode
    local _rt
    _rt=$(_gv_runtime_dir) || return 1
    local users_map_file="${_rt}/govless_users_map.json"
    local payload_file="${_rt}/govless_payload.json"

    if [ ! -f "$users_map_file" ]; then
        log_error "$(t api_usermap_missing)"
        return 1
    fi

    # Get short_id (and custom port if set) from payload
    local short_id="" inb_port="443"
    if [ -f "$payload_file" ]; then
        inb_port=$(python3 -c "import json,sys; p=int(json.load(open(sys.argv[1])).get('port') or 443); print(p if 1<=p<=65535 else 443)" "$payload_file" 2>/dev/null || echo "443")
    fi
    if [ "$mode" = "lite" ] && [ -f "$payload_file" ]; then
        short_id=$(python3 -c "
import json, sys
p = json.load(open(sys.argv[1]))
ss = json.loads(p['streamSettings'])
sids = ss.get('realitySettings', {}).get('shortIds', [])
print(sids[0] if sids else '')
" "$payload_file" 2>/dev/null || true)
    fi

    if [ "$mode" = "lite" ] && [ -z "$short_id" ]; then
        log_warning "$(t api_empty_shortid)"
    fi

    # Generate links
    local transport="${XUI_TRANSPORT:-tcp}"
    local tls_mode
    tls_mode="$(_pro_tls_mode)"
    if ! python3 - "$mode" "$server" "$mask_domain" "${REALITY_PUBLIC_KEY:-}" "$short_id" "$transport" "${XUI_FP:-safari}" "$tls_mode" "$_rt" "$inb_port" << 'PYEOF'
import json, os, sys, tempfile, urllib.parse
quote = lambda x: urllib.parse.quote(str(x), safe="")

mode = sys.argv[1]
raw_server = sys.argv[2]
server_clean = raw_server[1:-1] if (raw_server.startswith("[") and raw_server.endswith("]")) else raw_server
host_uri = f"[{server_clean}]" if ":" in server_clean else server_clean
server = quote(server_clean)
mask_domain = quote(sys.argv[3])
public_key = quote(sys.argv[4])
short_id = quote(sys.argv[5])
raw_transport = sys.argv[6]
transport = quote(raw_transport)
fp = quote((sys.argv[7] if len(sys.argv) > 7 else "").strip() or "safari")
tls_mode = sys.argv[8] if len(sys.argv) > 8 else "1.2-1.3"
rt_dir = sys.argv[9]
inb_port = sys.argv[10] if len(sys.argv) > 10 and sys.argv[10].isdigit() else "443"
pro_vision = tls_mode in ("1.2-1.3", "1.3")

with open(os.path.join(rt_dir, 'govless_users_map.json')) as f:
    users = json.load(f)

links = {}
for name, uuid in users.items():
    enc_name = quote(name)
    if mode == "lite":
        # Base params
        params = f"encryption=none&type={transport}&security=reality"
        params += f"&pbk={public_key}&fp={fp}"
        params += f"&sni={mask_domain}&sid={short_id}"
        params += "&spx=%2F"

        # Transport-specific params
        if raw_transport == "tcp":
            params += "&flow=xtls-rprx-vision"
        elif raw_transport == "grpc":
            params += "&serviceName=govless&mode=multi"
        elif raw_transport == "xhttp":
            params += "&path=%2F&mode=auto"

        link = f"vless://{uuid}@{host_uri}:{inb_port}?{params}#{enc_name}"
    else:
        # Pro mode: VLESS+TLS over chosen transport
        params = f"encryption=none&type={transport}&security=tls&sni={server}&fp={fp}"
        if raw_transport == "tcp":
            params += "&alpn=http%2F1.1"
            if pro_vision:
                params += "&flow=xtls-rprx-vision"
        elif raw_transport == "xhttp":
            # XHTTP prefers h2 ALPN with http/1.1 fallback matching inbound config
            params += "&alpn=h2%2Chttp%2F1.1&path=%2F&mode=auto"
        elif raw_transport == "grpc":
            params += "&alpn=h2&serviceName=govless&mode=multi"
        link = f"vless://{uuid}@{host_uri}:{inb_port}?{params}#{enc_name}"
    links[name] = link

lnk_path = os.path.join(rt_dir, 'govless_links.json')
fd, _tmp_lnk = tempfile.mkstemp(prefix=".govless_lnk_", dir=rt_dir)
try:
    os.fchmod(fd, 0o600)
    with os.fdopen(fd, 'w') as f:
        json.dump(links, f, indent=2)
    os.replace(_tmp_lnk, lnk_path)
except Exception:
    try:
        os.unlink(_tmp_lnk)
    except OSError:
        pass
    raise
PYEOF
    then
        log_error "$(t api_links_gen_fail)"
        return 1
    fi

    log_success "$(t api_links_ok)"
}

# ── Regenerate VLESS links from 3X-UI sqlite (source of truth) ─────────
# Reads /etc/x-ui/x-ui.db (first inbound) + config.json (mode, server, domain).
# Writes /tmp/govless_links.json + /tmp/govless_users_map.json on demand.
# Idempotent. Returns 0 on success, 1 if no inbound / no config / sqlite missing.
#
# This is THE single source of truth for client lists/links/QR/subscriptions.
# Menu/bot must call this before reading the cache. /tmp files are ephemeral
# scratch — survive only until next install or /tmp cleanup, and are
# regenerated on every menu read.
# Accept either a routable IPv4 (_valid_ip) or a global/routable IPv6 literal (R2-18).
_valid_server_ip() {
    local ip="${1:-}"
    [ -n "$ip" ] || return 1
    ip="${ip#[}"
    ip="${ip%]}"
    if _valid_ip "$ip"; then
        return 0
    fi
    [[ "$ip" == *:* ]] || return 1
    python3 - "$ip" <<'PYEOF' 2>/dev/null
import ipaddress, sys
try:
    a = ipaddress.ip_address(sys.argv[1])
except ValueError:
    sys.exit(1)
if a.version != 6 or a.is_loopback or a.is_link_local or a.is_unspecified or a.is_multicast or a.is_private:
    sys.exit(1)
sys.exit(0)
PYEOF
}

regenerate_links_from_db() {
    # CRITICAL: this function MUST either succeed (writing fresh
    # govless_links.json + govless_users_map.json) or remove any stale
    # files. Callers rely on absence-on-failure to know they have no
    # source-of-truth state — per Codex 016 P1 #3.
    local _rt
    _rt=$(_gv_runtime_dir) || return 1
    local out_links="${1:-${_rt}/govless_links.json}"
    local out_users="${2:-${_rt}/govless_users_map.json}"
    local out_subs="${3:-${_rt}/govless_subs.json}"
    local tmp_links tmp_users tmp_subs
    tmp_links=$(mktemp "${out_links}.XXXXXX")
    tmp_users=$(mktemp "${out_users}.XXXXXX")
    tmp_subs=$(mktemp "${out_subs}.XXXXXX")

    _regen_fail() {
        rm -f "$tmp_links" "$tmp_users" "$tmp_subs"               "$out_links" "$out_users" "$out_subs" 2>/dev/null
        return 1
    }

    [ -f "$XUI_DB" ] || { _regen_fail; return 1; }
    command -v python3 >/dev/null 2>&1 || { _regen_fail; return 1; }
    command -v sqlite3 >/dev/null 2>&1 || { _regen_fail; return 1; }
    if declare -F ensure_client_subids >/dev/null 2>&1; then
        ensure_client_subids >/dev/null 2>&1 || true
    fi

    local mode server domain server_ip
    mode=$(config_get mode "lite")
    server_ip=$(config_get server_ip "")
    # If config says something unroutable (127.x / 10.x / 192.168.x / ::1 / fe80::),
    # discard it and re-resolve. This was the source of broken QR codes on first install.
    if [ -n "$server_ip" ] && ! _valid_server_ip "$server_ip"; then
        log_warning "$(tf api_bad_ip_redetect "$server_ip")"
        server_ip=""
    fi
    [ -z "$server_ip" ] && server_ip=$(get_server_ip 2>/dev/null) || true
    # If re-detect put valid IP, persist it so next call doesnt re-fetch
    if [ -n "$server_ip" ] && _valid_server_ip "$server_ip"; then
        config_set "server_ip" "$server_ip" 2>/dev/null || true
    fi
    domain=$(config_get domain "")
    if [ "$mode" = "pro" ] && [ -n "$domain" ]; then
        server="$domain"
    elif [ -n "$server_ip" ] && _valid_server_ip "$server_ip"; then
        server="${server_ip#[}"
        server="${server%]}"
    else
        log_error "$(t api_no_address)"
        _regen_fail
        return 1
    fi

    local sub_port sub_path
    sub_port=$(config_get sub_port "")
    sub_path=$(config_get sub_path "")
    if ! python3 - "$mode" "$server" "$XUI_DB" "$tmp_links" "$tmp_users" "$sub_port" "$sub_path" "$(config_get domain "")" "$tmp_subs" "${GOVLESS_CONFIG:-/opt/govless/config.json}" <<'PYREGEN'
import ipaddress, json, os, sys, sqlite3, urllib.parse

mode = sys.argv[1]
server = sys.argv[2]
db_path = sys.argv[3]
out_links = sys.argv[4]
out_users = sys.argv[5]
sub_port = sys.argv[6] if len(sys.argv) > 6 else ""
sub_path = sys.argv[7] if len(sys.argv) > 7 else ""
domain = sys.argv[8] if len(sys.argv) > 8 else ""
out_subs = sys.argv[9] if len(sys.argv) > 9 else ""
cfg_path = sys.argv[10] if len(sys.argv) > 10 else "/opt/govless/config.json"

sub_enabled = True
sub_uri = ""
sub_domain = ""
sub_cert = ""
sub_key = ""
sub_scheme = "https"

try:
    c = sqlite3.connect(db_path)
    c.execute("PRAGMA busy_timeout = 5000")
    tables = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
    is_full_xui_db = ("users" in tables and "inbounds" in tables and "settings" in tables)
    inb_cols = {r[1] for r in c.execute("PRAGMA table_info(inbounds)").fetchall()}
    sel_proto = "protocol" if "protocol" in inb_cols else "'vless'"
    sel_share_addr = "share_addr" if "share_addr" in inb_cols else "''"
    sel_share_strat = "share_addr_strategy" if "share_addr_strategy" in inb_cols else "''"
    rows = c.execute(
        f"SELECT id, settings, stream_settings, port, enable, {sel_proto}, {sel_share_addr}, {sel_share_strat} "
        "FROM inbounds ORDER BY id"
    ).fetchall()
    if "settings" in tables:
        try:
            s_map = dict(c.execute(
                "SELECT key, value FROM settings WHERE key IN "
                "('subEnable','subPort','subPath','subURI','subDomain','subCertFile','subKeyFile')"
            ).fetchall())
            if "subEnable" in s_map:
                se = str(s_map["subEnable"] or "").strip().lower()
                if se in ("false", "0", "no", "off", ""):
                    sub_enabled = False
            if s_map.get("subPort") and str(s_map["subPort"]).strip().isdigit() and int(s_map["subPort"]) > 0:
                sub_port = str(s_map["subPort"]).strip()
            elif is_full_xui_db and not sub_port:
                sub_port = "2096"
            if s_map.get("subPath") and str(s_map["subPath"]).strip():
                sub_path = str(s_map["subPath"]).strip()
            elif is_full_xui_db and not sub_path:
                sub_path = "/sub/"
            sub_uri = str(s_map.get("subURI") or "").strip()
            sub_domain = str(s_map.get("subDomain") or "").strip()
            sub_cert = str(s_map.get("subCertFile") or "").strip()
            sub_key = str(s_map.get("subKeyFile") or "").strip()
            if sub_cert and sub_key and os.path.isfile(sub_cert) and os.path.isfile(sub_key):
                sub_scheme = "https"
            elif ("subCertFile" in s_map) or ("subKeyFile" in s_map) or is_full_xui_db:
                sub_scheme = "http"
        except Exception:
            pass
    traffic_en = {}
    if "client_traffics" in tables:
        try:
            ct_cols = {r[1] for r in c.execute("PRAGMA table_info(client_traffics)").fetchall()}
            if "email" in ct_cols and "enable" in ct_cols:
                for em, en in c.execute("SELECT email, enable FROM client_traffics").fetchall():
                    if em:
                        traffic_en[str(em)] = bool(int(en)) if isinstance(en, (int, bool)) or str(en).isdigit() else (str(en).lower() not in ("false", "0", ""))
        except Exception:
            pass
    c.close()
except Exception:
    sys.exit(1)
if not rows:
    sys.exit(1)

quote = lambda x: urllib.parse.quote(str(x), safe="")
server_clean = server[1:-1] if (server.startswith("[") and server.endswith("]")) else server
host_uri = f"[{server_clean}]" if ":" in server_clean else server_clean
try:
    _cfg = json.load(open(cfg_path))
    cfg_fp = str(_cfg.get("fingerprint") or "").strip() or "safari"
except Exception:
    cfg_fp = "safari"
links = {}
users_map = {}
subs = {}

for row in rows:
    try:
        inb_id, settings_raw, stream_raw, port, enable, protocol, share_addr_raw, share_strat_raw = row
    except Exception as exc:
        # Malformed row — skip with warning rather than raw traceback
        print(f"regen: skipping malformed inbound row: {exc}", file=sys.stderr)
        continue
    if not enable:
        continue
    if str(protocol or "vless").strip().lower() != "vless":
        continue
    port = port or 443
    try:
        settings = json.loads(settings_raw)
        stream = json.loads(stream_raw)
    except Exception as exc:
        print(f"regen: inbound id={inb_id} has malformed settings/stream JSON, skipping ({exc})", file=sys.stderr)
        continue
    clients = settings.get("clients", [])
    if not clients:
        continue
    network_raw = stream.get("network", "tcp")
    network = quote(network_raw)
    security = stream.get("security", "tls")

    ib_bare_srv = server_clean
    ib_host_uri = host_uri
    share_addr = str(share_addr_raw or "").strip()
    share_strat = str(share_strat_raw or "").strip().lower()
    if share_addr and share_strat in ("", "custom"):
        sa = (
            share_addr[1:-1]
            if (share_addr.startswith("[") and share_addr.endswith("]"))
            else share_addr
        )
        if sa:
            ib_bare_srv = sa
            ib_host_uri = f"[{sa}]" if ":" in sa else sa

    if security == "reality":
        rs = stream.get("realitySettings", {}) or {}
        rset = rs.get("settings") or {}
        fp = str(rset.get("fingerprint") or "").strip() or cfg_fp
        if fp.lower() in ("random", "randomized"):
            print(f"warn: inbound id={inb_id} uses unsafe uTLS fp={fp} (Go 1.26 Xray clients may fail with 'tls: CurvePreferences includes unsupported curve'); recommended: safari", file=sys.stderr)
        pbk = rset.get("publicKey", "") or rs.get("publicKey", "")
        sni_list = rs.get("serverNames") or [""]
        sni = rset.get("serverName") or (sni_list[0] if sni_list else "")
        sid_list = rs.get("shortIds") or [""]
        sid = sid_list[0] if sid_list else ""
        spx = rset.get("spiderX") or "/"
        common = f"security=reality&pbk={quote(pbk)}&fp={quote(fp)}&sni={quote(sni)}&sid={quote(sid)}&spx={quote(spx)}"
    elif security == "tls":
        ts = stream.get("tlsSettings", {}) or {}
        fp = str((ts.get("settings") or {}).get("fingerprint") or "").strip() or cfg_fp
        if fp.lower() in ("random", "randomized"):
            print(f"warn: inbound id={inb_id} uses unsafe uTLS fp={fp} (Go 1.26 Xray clients may fail with 'tls: CurvePreferences includes unsupported curve'); recommended: safari", file=sys.stderr)
        sni = ts.get("serverName") or ib_bare_srv
        common = f"security=tls&sni={quote(sni)}&fp={quote(fp)}"
        # Read ALPN from DB (P2 #2)
        alpn_list = ts.get("alpn") or []
        if alpn_list:
            alpn_str = quote(",".join(alpn_list))
            common += f"&alpn={alpn_str}"
    else:
        common = f"security={quote(security)}"

    for cli in clients:
        uuid = cli.get("id")
        if not uuid:
            continue
        raw_en = cli.get("enable", True)
        if isinstance(raw_en, str):
            cli_enabled = raw_en.strip().lower() not in ("0", "false", "no", "")
        else:
            cli_enabled = bool(raw_en)
        em_raw = cli.get("email") or ""
        if not cli_enabled or (em_raw and traffic_en.get(em_raw) is False):
            continue
        name = em_raw or f"user-{uuid[:8]}"
        # Avoid name collision across inbounds: prefix with inbound id
        key = name if name not in links else f"{name}#inb{inb_id}"
        enc_name = quote(key)
        # Read flow from DB (P2 #2)
        flow = cli.get("flow") or ""

        params = f"encryption=none&type={network}&{common}"

        if network_raw == "tcp":
            if flow:
                params += f"&flow={quote(flow)}"
        elif network_raw == "xhttp":
            xs = stream.get("xhttpSettings", {}) or {}
            path_q = quote(xs.get("path", "/") or "/")
            m = quote(xs.get("mode", "auto") or "auto")
            host_x = xs.get("host", "") or ""
            params += f"&path={path_q}&mode={m}"
            if host_x:
                params += f"&host={quote(host_x)}"
        elif network_raw == "grpc":
            gs = stream.get("grpcSettings", {}) or {}
            sn = gs.get("serviceName", "") or ""
            m = "multi" if gs.get("multiMode") else "gun"
            auth = gs.get("authority", "") or ""
            params += f"&serviceName={quote(sn)}&mode={m}"
            if auth:
                params += f"&authority={quote(auth)}"
        elif network_raw == "ws":
            ws = stream.get("wsSettings", {}) or {}
            path_q = quote(ws.get("path", "/") or "/")
            host_h = ws.get("host") or (ws.get("headers", {}) or {}).get("Host", "") or ""
            params += f"&path={path_q}"
            if host_h:
                params += f"&host={quote(host_h)}"

        vless_url = f"vless://{uuid}@{ib_host_uri}:{port}?{params}#{enc_name}"
        # Subscription URL: honor subEnable, subURI, subDomain, subCertFile/subKeyFile,
        # avoid '//' on subPath='/', and never emit plain-HTTP bare-IP URLs unless subURI is set.
        sub_url = ""
        sub_id = str(cli.get("subId") or "").strip()
        if sub_enabled and sub_id:
            if sub_uri:
                sub_url = f"{sub_uri.rstrip('/')}/{quote(sub_id)}"
            else:
                sub_host = sub_domain or (domain if mode == "pro" else "")
                sub_host_clean = sub_host[1:-1] if (sub_host.startswith("[") and sub_host.endswith("]")) else sub_host
                is_bare_ip = False
                if sub_host_clean:
                    try:
                        ipaddress.ip_address(sub_host_clean)
                        is_bare_ip = True
                    except ValueError:
                        is_bare_ip = False
                if sub_host_clean and sub_port and sub_path and (sub_scheme == "https" or not is_bare_ip):
                    clean_path = sub_path.strip("/")
                    path_seg = f"/{clean_path}/{quote(sub_id)}" if clean_path else f"/{quote(sub_id)}"
                    port_s = str(sub_port).strip()
                    default_port = "443" if sub_scheme == "https" else "80"
                    port_sfx = "" if port_s == default_port else f":{port_s}"
                    sub_host_uri = f"[{sub_host_clean}]" if ":" in sub_host_clean else sub_host_clean
                    sub_url = f"{sub_scheme}://{sub_host_uri}{port_sfx}{path_seg}"

        # Backward-compat top-level shape (callers read d[name] directly)
        links[key] = vless_url
        users_map[key] = uuid
        # Sidecar: subscription URLs in a parallel dict
        if sub_url:
            subs[key] = sub_url

if not links:
    sys.exit(1)

with open(out_links, "w") as f:
    json.dump(links, f, indent=2)
with open(out_users, "w") as f:
    json.dump(users_map, f, indent=2)
# Subscription URLs file — present iff sub-server is configured
if subs and out_subs:
    with open(out_subs, "w") as f:
        json.dump(subs, f, indent=2)
PYREGEN
    then
        _regen_fail
        return 1
    fi
    # Atomic replace (os.replace / mv -Tf): never follows symlinks or nests inside directories (R6-LC-01)
    chmod 600 "$tmp_links" "$tmp_users" 2>/dev/null || true
    _gv_atomic_replace "$tmp_links" "$out_links" || { _regen_fail; return 1; }
    _gv_atomic_replace "$tmp_users" "$out_users" || { _regen_fail; return 1; }
    # subs.json is optional — present iff Python actually wrote URLs.
    # If python skipped (no sub_port/sub_path), tmp_subs stays size 0 → drop.
    if [ -s "$tmp_subs" ]; then
        chmod 600 "$tmp_subs" 2>/dev/null || true
        _gv_atomic_replace "$tmp_subs" "$out_subs" || { _regen_fail; return 1; }
    else
        rm -f "$tmp_subs" "$out_subs" 2>/dev/null
    fi
    return 0
}

# ── State DB schema (bindings + audit_log + capabilities) ──────────────
# Lives at /opt/govless/state.db (separate from x-ui.db which is 3X-UI's).
# WAL journaling + busy_timeout to coexist with bot/cron/SSH menu concurrent
# writers. Idempotent migration via CREATE TABLE IF NOT EXISTS.
#
# Tables:
#   govless_user_bindings — TG id ↔ x-ui client UUID mapping (Telegram bot
#     binds a Telegram user to a specific VLESS client). 014 Rule 5/8.
#   govless_audit         — every admin write through govlessctl. Retention
#     90 days, pruned by govless-audit-prune.timer. 014 Rule 5.
#   govless_capabilities  — cached results of 3X-UI feature probes. 014 Rule 4.
#   govless_meta          — schema version, install_at, last_audit_prune.
init_state_db() {
    mkdir -p "${GOVLESS_DIR}" 2>/dev/null || true
    # Live control-plane state.db lives at /var/lib/govless/state.db and is
    # initialized/migrated by govlessctl (state_db.py). Skip creating an orphaned
    # legacy /opt/govless/state.db on production servers (HC-13 / S-27), while
    # still allowing explicit test sandboxes (custom GOVLESS_DIR / GOVLESS_STATE_DB).
    if [ "${GOVLESS_DIR}" = "/opt/govless" ] && [ -z "${GOVLESS_STATE_DB:-}" ]; then
        return 0
    fi
    local state_db="${GOVLESS_STATE_DB:-${GOVLESS_DIR}/state.db}"
    command -v sqlite3 >/dev/null 2>&1 || return 1
    sqlite3 -init /dev/null -batch "$state_db" >/dev/null <<SQL
PRAGMA journal_mode = WAL;
PRAGMA busy_timeout = 5000;
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS govless_user_bindings (
    telegram_id     TEXT NOT NULL,
    xui_client_uuid TEXT NOT NULL,
    label           TEXT,
    created_at      INTEGER DEFAULT (strftime('%s', 'now')),
    last_seen_at    INTEGER,
    PRIMARY KEY (telegram_id, xui_client_uuid)
);
CREATE INDEX IF NOT EXISTS idx_bindings_uuid ON govless_user_bindings(xui_client_uuid);

CREATE TABLE IF NOT EXISTS govless_audit (
    ts        INTEGER NOT NULL DEFAULT (strftime('%s','now')),
    admin_tg  TEXT NOT NULL,
    action    TEXT NOT NULL,
    target    TEXT,
    before    TEXT,
    after     TEXT
);
CREATE INDEX IF NOT EXISTS idx_audit_ts ON govless_audit(ts DESC);
CREATE INDEX IF NOT EXISTS idx_audit_action ON govless_audit(action);

CREATE TABLE IF NOT EXISTS govless_capabilities (
    probe_ts  INTEGER NOT NULL DEFAULT (strftime('%s','now')),
    feature   TEXT NOT NULL UNIQUE,
    status    TEXT NOT NULL CHECK (status IN ('ok','absent','degraded','unknown')),
    details   TEXT
);

CREATE TABLE IF NOT EXISTS govless_meta (
    key   TEXT PRIMARY KEY,
    value TEXT
);
INSERT OR IGNORE INTO govless_meta(key, value) VALUES ('schema_version', '2');
INSERT OR IGNORE INTO govless_meta(key, value) VALUES ('install_at', strftime('%s','now'));
SQL
    chmod 600 "$state_db" 2>/dev/null
    return 0
}


# ── Display credentials box ─────────────────────────────────────────────
show_credentials() {
    local ip
    ip=$(get_server_ip 2>/dev/null) || ip="localhost"

    # Pro mode: show the panel URL on the domain (matches the domain LE cert the
    # panel is served with) — consistent with save_credentials / the creds file.
    # Lite (or no domain yet) keeps the IP URL (or custom panel cert DNS SAN).
    local host="$ip" _loopback_listen=0 _wl="" _wdom=""
    local _mode
    _mode=$(config_get mode "lite" 2>/dev/null) || _mode="lite"
    if [ -f "${XUI_DB:-/etc/x-ui/x-ui.db}" ] && command -v sqlite3 >/dev/null 2>&1; then
        _wl=$(sqlite3 -init /dev/null -cmd ".timeout 3000" "${XUI_DB:-/etc/x-ui/x-ui.db}" \
            "SELECT value FROM settings WHERE key='webListen' LIMIT 1;" 2>/dev/null | tr -d '[:space:]') || _wl=""
        _wdom=$(sqlite3 -init /dev/null -cmd ".timeout 3000" "${XUI_DB:-/etc/x-ui/x-ui.db}" \
            "SELECT value FROM settings WHERE key='webDomain' LIMIT 1;" 2>/dev/null | tr -d '[:space:]') || _wdom=""
    fi
    case "$_wl" in
        127.0.0.1|localhost|"::1"|"[::1]")
            _loopback_listen=1
            if [ -n "$_wdom" ]; then
                host="$_wdom"
            else
                host="localhost"
            fi
            ;;
        *)
            if [ -n "$_wdom" ]; then
                host="$_wdom"
            elif [ "$_mode" = "pro" ]; then
                local _d
                _d=$(config_get domain 2>/dev/null || true)
                [ -n "$_d" ] && [ "$_d" != "null" ] && host="$_d"
            elif [ -f "${XUI_DB:-/etc/x-ui/x-ui.db}" ] && declare -F _govless_panel_domain_cert_valid >/dev/null 2>&1; then
                local _cfile _kfile _cdom=""
                _cfile=$(sqlite3 -init /dev/null -cmd ".timeout 3000" "${XUI_DB:-/etc/x-ui/x-ui.db}" \
                    "SELECT value FROM settings WHERE key='webCertFile' LIMIT 1;" 2>/dev/null || true)
                _kfile=$(sqlite3 -init /dev/null -cmd ".timeout 3000" "${XUI_DB:-/etc/x-ui/x-ui.db}" \
                    "SELECT value FROM settings WHERE key='webKeyFile' LIMIT 1;" 2>/dev/null || true)
                if [ -n "$_cfile" ] && [ -n "$_kfile" ]; then
                    _cdom=$(_govless_panel_domain_cert_valid "$_cfile" "$_kfile" 2>/dev/null || true)
                    [ -n "$_cdom" ] && host="$_cdom"
                fi
            fi
            ;;
    esac
    if [[ "$host" == *:* ]] && [[ "$host" != \[*\] ]]; then
        host="[${host}]"
    fi

    # Normalize trailing slash on web path — x-ui v3.x is strict about
    # /<base>/ routing (Codex 012 P3, completes B4 from 005).
    local web_path_norm="${XUI_WEB_PATH%/}/"
    local url="https://${host}:${XUI_PORT}${web_path_norm}"
    [ "${XUI_URL_SCHEME:-https}" = "http" ] && url="http://${host}:${XUI_PORT}${web_path_norm}"
    local line="${YELLOW}$(printf '═%.0s' {1..55})${NC}"

    echo ""
    echo -e "  ${line}"
    echo -e "  ${BOLD}$(t creds_title)${NC}"
    echo -e "  ${line}"
    printf '  %s  %b%s%b\n' "$(t creds_user)" "$CYAN" "$XUI_USER" "$NC"
    if [ "${XUI_PASS_VALID:-true}" = "false" ]; then
        echo -e "  $(t creds_pass)  ${YELLOW}$(t creds_pass_changed_in_xui)${NC}"
    else
        printf '  %s  %b%s%b\n' "$(t creds_pass)" "$CYAN" "$XUI_PASS" "$NC"
    fi
    printf '  %s   %b%s%b\n' "$(t creds_url)" "$CYAN" "$url" "$NC"
    if [ "$_loopback_listen" -eq 1 ]; then
        local _lb_target="127.0.0.1"
        case "$_wl" in
            "::1"|"[::1]") _lb_target="[::1]" ;;
        esac
        echo -e "  ${YELLOW}$(tf creds_ssh_tunnel_hint "${_wl}" "${XUI_PORT}" "${_lb_target}" "${XUI_PORT}" "${ip}")${NC}"
        if [ -n "$_wdom" ]; then
            echo -e "  ${DIM}$(tf creds_ssh_tunnel_webdomain_hint "${_wdom}")${NC}"
        fi
    fi

    # settings.secret is never printed: it signs 3X-UI session cookies and cannot
    # be used to log in, while leaking it allows forging panel sessions.
    echo -e "  ${line}"
    if [ "${XUI_PASS_VALID:-true}" = "false" ]; then
        echo -e "  ${DIM}$(t creds_pass_sync_hint)${NC}"
    else
        echo -e "  ${BOLD}${YELLOW}$(t creds_save_warning)${NC}"
    fi
    echo -e "  ${line}"
    if [ "${XUI_URL_SCHEME:-https}" = "http" ]; then
        echo ""
        echo -e "  ${YELLOW}$(t creds_http_warn)${NC}"
        echo -e "  ${line}"
    else
        echo ""
        echo -e "  ${CYAN}$(t cert_info_title)${NC}"
        if [ "$_mode" = "pro" ]; then
            # Pro: panel + VPN + subscription all use the domain Let's Encrypt cert.
            echo -e "  $(t cert_info_pro_1)"
            echo -e "  $(t cert_info_pro_2)"
            echo -e "  ${YELLOW}$(t cert_info_pro_3)${NC}"
        else
            # Lite: x-ui's built-in short-lived self-cert for the panel only.
            echo -e "  $(t cert_info_1)"
            echo -e "  $(t cert_info_2)"
        fi
        echo ""
        echo -e "  ${GREEN}$(t cert_info_ready)${NC}"
        echo -e "  ${line}"
    fi
    echo ""
}

# ── Display user links with QR ──────────────────────────────────────────
show_user_link() {
    local name="$1"
    local link="$2"

    echo ""
    echo -e "  ${BOLD}${WHITE}$(tf qr_title "$name")${NC}"
    echo -e "  ${DIM}$(printf '─%.0s' {1..55})${NC}"
    echo -e "  ${GREEN}${link}${NC}"
    echo ""

    qr_print "$link"

    echo -e "  ${DIM}$(t qr_scan_hint)${NC}"
}

# ── show_user_link_choice: pick subscription (Pro) or direct key ──
# Pro shows subscription first because it has a real domain. Lite does not
# generate subscription URLs because many clients refuse HTTP subscriptions by
# bare IP, so this function falls straight back to direct VLESS key/QR there.
show_user_link_choice() {
    local name="$1"
    local vless_url="$2"
    local sub_url="$3"   # may be empty if sub-server not configured

    # If no subscription available, fall back to direct link (no duplicate header)
    if [ -z "$sub_url" ]; then
        show_user_link "$name" "$vless_url"
        return 0
    fi

    echo ""
    echo -e "  ${BOLD}${WHITE}$(tf qr_title "$name")${NC}"
    echo -e "  ${DIM}$(printf '─%.0s' {1..55})${NC}"

    local pick=""
    # When no controlling TTY is available (e.g. non-TTY piped Pro install),
    # default to option 1 (subscription) without reading /dev/stdin so piped
    # menu commands belonging to the caller are never stolen (R2-09).
    if ! { : < /dev/tty; } 2>/dev/null; then
        show_user_link "$name (subscription)" "$sub_url"
        return 0
    fi
    while true; do
        echo -e "  $(t link_choice_prompt)"
        echo -e "    ${CYAN}1)${NC} $(t link_choice_sub)  ${DIM}$(t link_choice_sub_hint)${NC}"
        echo -e "    ${CYAN}2)${NC} $(t link_choice_key)  ${DIM}$(t link_choice_key_hint)${NC}"
        echo -e "    ${CYAN}3)${NC} $(t link_choice_both)"
        echo ""
        # Read from the terminal, not inherited stdin: this function is called
        # inside `while ... done < <(show_all_users)` (submenu_users QR), where stdin
        # is the user-list stream — a plain read would steal a user row, not the key.
        read -rp "  ▸ " pick < /dev/tty || { echo ""; return 0; }
        case "$pick" in
            1|"")
                show_user_link "$name (subscription)" "$sub_url"
                return 0
                ;;
            2)
                show_user_link "$name (direct key)" "$vless_url"
                return 0
                ;;
            3)
                show_user_link "$name (subscription)" "$sub_url"
                echo ""
                show_user_link "$name (direct key)" "$vless_url"
                return 0
                ;;
            *)
                log_warning "$(t invalid_choice)"
                ;;
        esac
    done
}

show_all_users() {
    # Always regen from 3X-UI DB (source of truth).
    local _rt
    _rt=$(_gv_runtime_dir) || return 1
    local links_file="${_rt}/govless_links.json"
    regenerate_links_from_db 2>/dev/null
    if [ ! -s "$links_file" ]; then
        log_error "$(t api_no_links)"
        return 1
    fi

    python3 - "$links_file" << 'PYEOF'
import base64, json, sys
with open(sys.argv[1]) as f:
    links = json.load(f)
enc = lambda value: base64.b64encode(str(value).encode()).decode()
for i, (name, link) in enumerate(links.items(), 1):
    print(f"{i}\t{enc(name)}\t{enc(link)}")
PYEOF
}

# ── Check user online status ────────────────────────────────────────────
check_client_online() {
    # Three-layer detection (Codex-flagged race + user report 2026-05-24):
    #
    #   Layer 1: /panel/api/inbounds/onlines  (xray's live online set)
    #            Can be stale: x-ui flushes this cache every 10-30s, and a
    #            recent inbound recreate (switch_mode) invalidates it.
    #
    #   Layer 2: re-login + retry once if Layer 1 returns empty/auth-fail
    #            Cookie may have expired during long install.
    #
    #   Layer 3: traffic-stats fallback via x-ui.db client_traffics table.
    #            If up_bytes+down_bytes > 100KB for this email, the client
    #            HAS connected at least once — that's what the user cares
    #            about. Bytes are written by xray directly, no API round-trip.
    local email="$1"
    local _rt
    _rt=$(_gv_runtime_dir) || return 1
    local cookie_file="${2:-${_rt}/govless_cookie.txt}"

    # ── Layer 1: live online set (v3 /clients/onlines -> v2 /inbounds/onlines) ──
    local resp="" http_code="" _onlines_tmp=""
    _onlines_tmp=$(mktemp "${_rt}/govless_onlines.XXXXXX") || return 1
    _xui_query_onlines() {
        local _cf="$1" _ok="False"
        http_code=$(_api_cfg "${API_BASE}/panel/api/clients/onlines" csrf | curl -q -sk -K - -b "$_cf" \
            -o "$_onlines_tmp" -w '%{http_code}' -X POST 2>/dev/null) || http_code=""
        resp=$(cat "$_onlines_tmp" 2>/dev/null || true)
        if [ "$http_code" = "200" ] && [ -n "$resp" ]; then
            _ok=$(printf '%s' "$resp" | python3 -c "import json,sys; print(bool(json.load(sys.stdin).get('success')))" 2>/dev/null || echo "False")
            [ "$_ok" = "True" ] && return 0
        fi
        case "$http_code" in
            401|403|302|307) return 0 ;;
        esac
        http_code=$(_api_cfg "${API_BASE}/panel/api/inbounds/onlines" csrf | curl -q -sk -K - -b "$_cf" \
            -o "$_onlines_tmp" -w '%{http_code}' -X POST 2>/dev/null) || http_code=""
        resp=$(cat "$_onlines_tmp" 2>/dev/null || true)
    }

    _xui_query_onlines "$cookie_file"

    # ── Layer 2: cookie expired? re-login and retry once ───────────────
    # Gated to auth-failure codes only (Codex 022 P2): empty body alone
    # can mean "no online clients", not auth failure — re-logging in that
    # case would spam the panel up to N times per wait window.
    if [ "$http_code" = "401" ] || [ "$http_code" = "403" ] || [ "$http_code" = "307" ] || [ "$http_code" = "302" ]; then
        api_login "$cookie_file" >/dev/null 2>&1 || true
        # _api_cfg reads API_CSRF_TOKEN anew — api_login may have rotated it
        _xui_query_onlines "$cookie_file"
    fi
    rm -f "$_onlines_tmp" 2>/dev/null || true

    if [ -n "$resp" ]; then
        if echo "$resp" | python3 -c "
import json, sys
try:
    d = json.load(sys.stdin)
    clients = d.get('obj') or []
    target = sys.argv[1]
    # x-ui may return list-of-strings (emails) or list-of-dicts {email: ...}
    found = False
    for c in clients:
        if isinstance(c, str) and c == target: found = True; break
        if isinstance(c, dict) and c.get('email') == target: found = True; break
    sys.exit(0 if found else 1)
except Exception:
    sys.exit(1)
" "$email" 2>/dev/null; then
            return 0
        fi
    fi

    # ── Layer 3: traffic-stats fallback (parameterized — Codex 022 P2) ──
    # Use Python sqlite3 with bound params instead of string-interpolated
    # WHERE — emails can contain quotes (3X-UI lets admin set arbitrary
    # client emails), which would break the literal SQL or allow injection.
    if [ -f /etc/x-ui/x-ui.db ]; then
        local total
        total=$(python3 - "$email" <<'PYEOF' 2>/dev/null
import sys, sqlite3
email = sys.argv[1]
try:
    con = sqlite3.connect("/etc/x-ui/x-ui.db", timeout=2)
    con.execute("PRAGMA busy_timeout = 2000")
    row = con.execute(
        "SELECT COALESCE(up,0) + COALESCE(down,0) FROM client_traffics WHERE email = ?",
        (email,)
    ).fetchone()
    print(row[0] if row and row[0] is not None else 0)
except Exception:
    print(0)
PYEOF
)
        if [ -n "$total" ] && [ "$total" -gt 102400 ]; then
            return 0
        fi
    fi

    return 1
}

# True if xray is actually serving a Reality inbound on :443 (the config.json
# xray runs). 3X-UI v2.9.4's API can report inbound-create "failure" even after
# the row is committed to the DB; restarting x-ui regenerates config.json, so we
# verify by RESULT instead of trusting the API return code.
reality_inbound_serving() {
    systemctl is-active --quiet "${XUI_SERVICE:-x-ui}" || return 1
    local cfg="${XUI_DIR:-/usr/local/x-ui}/bin/config.json"
    [ -f "$cfg" ] || return 1
    python3 - "$cfg" <<'PYIN' 2>/dev/null
import json, sys
try:
    c = json.load(open(sys.argv[1]))
except Exception:
    sys.exit(1)
inbs = [
    i for i in c.get("inbounds", [])
    if (i.get("protocol") or "vless") == "vless"
    and (i.get("streamSettings") or {}).get("security") == "reality"
]
sys.exit(0 if inbs else 1)
PYIN
}

tls_inbound_serving() {
    systemctl is-active --quiet "${XUI_SERVICE:-x-ui}" || return 1
    local cfg="${XUI_DIR:-/usr/local/x-ui}/bin/config.json"
    [ -f "$cfg" ] || return 1
    python3 - "$cfg" <<'PYIN' 2>/dev/null
import json, sys
try:
    c = json.load(open(sys.argv[1]))
except Exception:
    sys.exit(1)
inbs = [
    i for i in c.get("inbounds", [])
    if (i.get("protocol") or "vless") == "vless"
    and (i.get("streamSettings") or {}).get("security") == "tls"
]
sys.exit(0 if inbs else 1)
PYIN
}
