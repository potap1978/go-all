#!/bin/bash
# goVLESS — Copyright (c) 2025-2026 potap1978. All rights reserved.
# Licensed under the goVLESS Source-Available License (see the LICENSE file).
# Redistribution, mirroring, or republishing in any form — whole or partial,
# modified or not — is prohibited without prior written permission.

# goVLESS v3.0.2 — 3X-UI installation and service management
# Manual tarball install, extract credentials, systemd management
# Installs 3X-UI 3.x (runtime compatibility preserved for pre-existing 2.x panels)

# ── 3X-UI version globals ──────────────────────────────────────────────
XUI_BRANCH="new"       # "new" (3.x) for all new installs
XUI_INSTALL_VERSION="" # e.g. "v3.10.2" or "" (resolve latest 3.x)



# ── Transport globals ──────────────────────────────────────────────────
XUI_TRANSPORT="tcp"    # "tcp", "xhttp", or "grpc"
XUI_FP="${GOVLESS_FP:-safari}"   # uTLS fingerprint: safari(default)/firefox/random/randomized/chrome/ios/android/edge

# ── Get latest 3.x version from GitHub API ─────────────────────────────
get_latest_3x_version() {
    local version=""
    version=$(curl -q -s --max-time 10 \
        "https://api.github.com/repos/MHSanaei/3x-ui/releases?per_page=10" 2>/dev/null \
        | python3 -c "
import json, sys
try:
    releases = json.load(sys.stdin)
    for r in releases:
        tag = r.get('tag_name', '')
        if tag.startswith('v3.') and not r.get('prerelease', False):
            print(tag)
            break
except:
    pass
" 2>/dev/null || true)

    if [[ "$version" =~ ^v3\.[0-9]+\.[0-9]+$ ]]; then
        echo "$version"
        return 0
    fi

    # No version found — use latest (master branch)
    echo ""
}

# ── Version for install_3xui when none was given (3X-UI 3.x only) ─────
# GitHub API отдаёт JSON и с переносами строк, и одной строкой. Прежний разбор
# releases/latest (grep '"tag_name"' | head -1 | cut -d'"' -f4) на одной строке
# возвращал значение первого ключа ("url"): «версия» непустая, ссылка на архив
# панели — 404, установка по умолчанию обрывалась. Теперь версию даёт
# get_latest_3x_version (разбор JSON), а если API не ответил — редирект
# github.com/…/releases/latest → …/releases/tag/<тег>, без API и JSON.
# Верим только стабильным v3.X.Y: печатает версию или возвращает 1.
xui_resolve_version() {
    local ver url re3='^v3\.[0-9]+\.[0-9]+$'
    ver=$(get_latest_3x_version) || ver=""
    if ! [[ "$ver" =~ $re3 ]]; then
        url=$(curl -q -fsSLI -o /dev/null -w '%{url_effective}' --connect-timeout 15 --max-time 30 \
            --retry 2 --retry-delay 2 https://github.com/MHSanaei/3x-ui/releases/latest 2>/dev/null) || url=""
        case "$url" in
            */releases/tag/*) ver="${url##*/releases/tag/}" ;;
            *)                ver="" ;;
        esac
        [[ "$ver" =~ $re3 ]] || ver=""   # latest когда-нибудь станет v4 — ставим только 3.x
    fi
    [[ "$ver" =~ $re3 ]] || return 1
    printf '%s\n' "$ver"
}

# ── True if 3X-UI is already installed (binary + service) ─────────────
xui_already_installed() {
    [ -f "$XUI_BIN" ] && systemctl is-enabled "$XUI_SERVICE" &>/dev/null
}

# Load currently-installed XUI_BRANCH/VERSION from config (no prompt).
# Used when re-running govless on top of an existing install — we don't
# want the prompt to pretend the user can pick a new version when
# install_3xui will short-circuit and keep the existing binary.
load_xui_version_from_config() {
    XUI_INSTALL_VERSION=$(xui_saved_version)
    XUI_BRANCH=$(config_get xui_branch "")
    # Ветки в конфиге нет (панель стояла до goVLESS) — по старшей цифре версии.
    if [ -z "$XUI_BRANCH" ]; then
        case "$XUI_INSTALL_VERSION" in
            v2.*) XUI_BRANCH="legacy" ;;
            *)    XUI_BRANCH="new" ;;
        esac
    fi
}

# Version of the installed panel binary, vX.Y.Z — or nothing. Ask the binary
# itself (/usr/local/x-ui/x-ui -v), not the /usr/bin/x-ui menu wrapper.
xui_binary_version() {
    local out
    [ -x "$XUI_BIN" ] || return 0
    if command -v timeout >/dev/null 2>&1; then
        out=$(timeout 5 "$XUI_BIN" -v 2>/dev/null) || out=""
    else
        out=$("$XUI_BIN" -v 2>/dev/null) || out=""
    fi
    out=$(printf '%s\n' "$out" | grep -oE '[0-9]+\.[0-9]+\.[0-9]+' | head -n1) || out=""
    [ -n "$out" ] && printf 'v%s\n' "$out"
    return 0
}

# Installed 3X-UI version for the status screen and re-runs. The binary wins:
# «Pro — авто» до 1.4.8 писал в xui_version пустую строку (версия жила только
# в локальной переменной install_3xui), а панель обновляют и через её меню
# («Update») — тогда в конфиге устаревший номер. Расхождение дописываем в конфиг;
# нет бинарника или он не ответил — значение из конфига.
xui_saved_version() {
    local v bin cur_branch
    v=$(config_get xui_version "")
    bin=$(xui_binary_version)
    if [ -n "$bin" ] && [ "$bin" != "$v" ]; then
        v="$bin"
        if [ -f "$GOVLESS_CONFIG" ]; then
            config_set "xui_version" "$v" || true
            case "$v" in
                3.*|v3.*)
                    cur_branch=$(config_get xui_branch "")
                    [ "$cur_branch" = "legacy" ] && { config_set "xui_branch" "latest" || true; }
                    ;;
            esac
        fi
    elif [ -n "$bin" ] && [ -f "$GOVLESS_CONFIG" ]; then
        case "$bin" in
            3.*|v3.*)
                cur_branch=$(config_get xui_branch "")
                [ "$cur_branch" = "legacy" ] && { config_set "xui_branch" "latest" || true; }
                ;;
        esac
    fi
    printf '%s\n' "$v"
}

# ── Interactive transport & fingerprint pickers ────────────────────────
# ── uTLS fingerprint picker ─────────────────────────────────────────────
# Sets the client TLS fingerprint baked into every key (fp=...). List order = our
# recommendation, top → bottom. safari (default) is a FIXED fingerprint: fastest &
# most stable to connect, but more detectable to long-term traffic surveillance.
# firefox — same trade-off, another fixed browser. random picks a REAL browser
# fingerprint at random. randomized is the stealthiest (a fresh synthetic
# fingerprint) but some clients don't support it. chrome is the most common →
# the most targeted, hence the least reliable.
select_fingerprint() {
    # honour non-interactive override
    case "${GOVLESS_FP:-}" in
        chrome|firefox|safari|ios|android|edge|random|randomized)
            XUI_FP="$GOVLESS_FP"
            case "$XUI_FP" in
                random|randomized) echo -e "  ${YELLOW}$(tf dashboard_fp_unsafe_warn "$XUI_FP")${NC}" >&2 ;;
            esac
            return 0
            ;;
    esac
    echo "" >&2
    echo -e "  ${BOLD}${WHITE}$(t fp_title)${NC}" >&2
    echo -e "  ${DIM}$(printf '─%.0s' {1..55})${NC}" >&2
    echo -e "  ${CYAN}1)${NC} ${BOLD}safari${NC} — $(t fp_safari)" >&2
    echo -e "  ${CYAN}2)${NC} firefox — $(t fp_firefox)" >&2
    echo -e "  ${CYAN}3)${NC} random — $(t fp_random)" >&2
    echo -e "  ${CYAN}4)${NC} randomized — $(t fp_randomized)" >&2
    echo -e "  ${CYAN}5)${NC} chrome — $(t fp_chrome)" >&2
    echo "" >&2
    local choice=""
    echo -ne "  $(t fp_choice) " >&2
    if ! read -r choice; then
        echo "" >&2
        return 1
    fi
    case "$choice" in
        2) XUI_FP="firefox" ;;
        3) XUI_FP="random" ;;
        4) XUI_FP="randomized" ;;
        5) XUI_FP="chrome" ;;
        *) XUI_FP="safari" ;;
    esac
    case "$XUI_FP" in
        random|randomized) echo -e "  ${YELLOW}$(tf dashboard_fp_unsafe_warn "$XUI_FP")${NC}" >&2 ;;
    esac
    log_success "$(tf fp_selected "$XUI_FP")" >&2
}

# ── Change the uTLS fingerprint of EXISTING inbounds (post-install) ──────
# Patches realitySettings.settings.fingerprint / tlsSettings.settings.fingerprint
# in x-ui.db for every VLESS inbound that carries one, persists config.fingerprint,
# refreshes the SSH-side link/QR cache, and restarts x-ui so the subscription and
# the Telegram bot immediately serve keys with the new fp.
# Usage: apply_fingerprint_to_inbounds <new_fp>   (echoes count of patched inbounds)
apply_fingerprint_to_inbounds() {
    local new_fp="$1"
    case "$new_fp" in
        chrome|firefox|safari|ios|android|edge) : ;;
        random|randomized) echo -e "  ${YELLOW}$(tf dashboard_fp_unsafe_warn "$new_fp")${NC}" >&2 ;;
        *) log_error "$(tf xui_bad_fp "$new_fp")"; return 1 ;;
    esac
    [ -f "$XUI_DB" ] || { log_error "$(tf xui_db_missing "$XUI_DB")"; return 1; }
    command -v python3 >/dev/null 2>&1 || { log_error "$(t xui_need_python)"; return 1; }

    local changed
    changed=$(python3 - "$XUI_DB" "$new_fp" <<'PYEOF'
import sqlite3, json, sys
db, new_fp = sys.argv[1], sys.argv[2]
conn = sqlite3.connect(db)
conn.execute("PRAGMA busy_timeout = 5000")
n = 0
try:
    conn.execute("BEGIN IMMEDIATE")
    rows = conn.execute("SELECT id, stream_settings FROM inbounds").fetchall()
    for iid, ss in rows:
        if not ss:
            continue
        try:
            st = json.loads(ss)
        except Exception:
            continue
        touched = False
        for key in ("realitySettings", "tlsSettings"):
            node = st.get(key)
            if isinstance(node, dict):
                settings = node.setdefault("settings", {})
                if isinstance(settings, dict) and settings.get("fingerprint") != new_fp:
                    settings["fingerprint"] = new_fp
                    touched = True
        if touched:
            conn.execute("UPDATE inbounds SET stream_settings = ? WHERE id = ?",
                         (json.dumps(st), iid))
            n += 1
    conn.commit()
except Exception as e:
    conn.rollback()
    sys.stderr.write("ERR:%s\n" % e)
    sys.exit(1)
finally:
    conn.close()
print(n)
PYEOF
    ) || { log_error "$(t xui_fp_patch_fail)"; return 1; }

    config_set "fingerprint" "$new_fp"
    export XUI_FP="$new_fp"
    # Refresh the SSH-side link/QR cache so menu output matches the new fp
    if declare -F regenerate_links_from_db >/dev/null 2>&1; then
        regenerate_links_from_db >/dev/null 2>&1 || true
    fi
    # Reload x-ui so the running xray config + subscription output pick up the fp
    systemctl restart x-ui 2>/dev/null || true
    log_success "$(tf fp_applied "$new_fp" "${changed:-0}")"
    return 0
}

select_transport() {
    # $1 = pro|lite. В Pro сайт-маскировка отдаётся через fallback VLESS-inbound
    # на nginx:80, а fallback у Xray работает только на TCP-транспорте: с XHTTP
    # и gRPC панель и VPN живут, но https://домен не открывается — ровно та
    # жалоба «панель есть, сайта нет». Поэтому в Pro не-TCP требует явного
    # согласия, по умолчанию остаётся TCP.
    local mode="${1:-}"
    echo "" >&2
    echo -e "  ${BOLD}${WHITE}$(t transport_title)${NC}" >&2
    echo -e "  ${DIM}$(printf '─%.0s' {1..55})${NC}" >&2
    echo "" >&2
    echo -e "  ${CYAN}1)${NC} ${BOLD}TCP${NC} — $(t transport_tcp_desc)" >&2
    if [ "$mode" = "pro" ]; then
        echo -e "  ${CYAN}2)${NC} ${BOLD}XHTTP${NC} — $(t transport_xhttp_desc) ${DIM}($(t transport_pro_inline_note))${NC}" >&2
        echo -e "  ${CYAN}3)${NC} ${BOLD}gRPC${NC} — $(t transport_grpc_desc) ${DIM}($(t transport_pro_inline_note))${NC}" >&2
        echo -e "  ${YELLOW}$(t transport_pro_warn)${NC}" >&2
    else
        echo -e "  ${CYAN}2)${NC} ${BOLD}XHTTP${NC} — $(t transport_xhttp_desc)" >&2
        echo -e "  ${CYAN}3)${NC} ${BOLD}gRPC${NC} — $(t transport_grpc_desc)" >&2
    fi
    echo "" >&2

    local choice=""
    echo -ne "  $(t transport_choice) " >&2
    if ! read -r choice; then
        echo "" >&2
        return 1
    fi

    case "$choice" in
        1)
            XUI_TRANSPORT="tcp"
            log_success "$(tf transport_selected "TCP")" >&2
            ;;
        2|3)
            if [ "$mode" = "pro" ] && ! confirm "$(t transport_pro_confirm)"; then
                XUI_TRANSPORT="tcp"
                log_dim "$(tf transport_selected "TCP")" >&2
            elif [ "$choice" = "2" ]; then
                XUI_TRANSPORT="xhttp"
                log_success "$(tf transport_selected "XHTTP")" >&2
            else
                XUI_TRANSPORT="grpc"
                log_success "$(tf transport_selected "gRPC")" >&2
            fi
            ;;
        *)
            XUI_TRANSPORT="tcp"
            log_dim "$(tf transport_selected "TCP (default)")" >&2
            ;;
    esac
}

# ── Install 3X-UI (manual method — no expect) ─────────────────────────
# Usage: install_3xui [version]
# version: "v3.10.2" or "" for latest 3.x
#
# Manual install steps:
#   1. Detect arch → download tarball from GitHub releases
#   2. Extract to /usr/local/x-ui/
#   3. Generate random credentials (user/pass/port/webpath)
#   4. Initialize database via x-ui CLI
#   5. Install systemd service
#   6. Start service
#
# This replaces the previous expect-based approach which was unreliable
# with 3X-UI v3.x interactive prompts (timing/buffering caused wrong
# answers ~50% of the time).
# Validate a file is a real gzip without depending on `file` (absent on minimal
# images). gzip -t is authoritative; the 1f8b magic-byte read is the fallback.
_is_gzip() {
    local f="$1"
    [ -s "$f" ] || return 1
    if command -v gzip >/dev/null 2>&1; then
        gzip -t "$f" >/dev/null 2>&1 && return 0
        return 1
    fi
    # Fallback: first two bytes must be 0x1f 0x8b
    local magic
    magic=$(od -An -tx1 -N2 "$f" 2>/dev/null | tr -d ' \n')
    [ "$magic" = "1f8b" ]
}

# ── govless shortcut ──────────────────────────────────────────────────
# Always (re)point /usr/local/bin/govless at the CURRENTLY running code. Called
# early from main() so a reinstall/update over an OLDER version can never leave
# `govless` aimed at a stale path. Must NOT live inside install_3xui() — that
# short-circuits (return 0) when the panel already exists, i.e. exactly the
# reinstall case this needs to cover.
install_xui_cred_sync_hook() {
    [ "$(id -u)" = "0" ] || [ "${GOVLESS_XUI_HOOK_TEST:-0}" = "1" ] || return 0
    command -v python3 >/dev/null 2>&1 || return 0
    local _src="${SCRIPT_DIR:-}/lib/xui_cred_sync.py"
    if [ ! -f "$_src" ]; then
        _src="$(cd "$(dirname "${BASH_SOURCE[0]}")" 2>/dev/null && pwd)/xui_cred_sync.py"
    fi
    [ -f "$_src" ] || return 0
    local _dst="${GOVLESS_XUI_SYNC_BIN:-/usr/local/bin/govless-xui-sync}"
    mkdir -p "$(dirname "$_dst")" 2>/dev/null || true
    if [ ! -x "$_dst" ] || ! cmp -s "$_src" "$_dst" 2>/dev/null; then
        local _tmp="${_dst}.tmp.$$"
        if cp "$_src" "$_tmp" 2>/dev/null; then
            chmod 0755 "$_tmp" 2>/dev/null || true
            mv -f "$_tmp" "$_dst" 2>/dev/null || rm -f "$_tmp" 2>/dev/null || true
        else
            rm -f "$_tmp" 2>/dev/null || true
        fi
    fi
    [ -f "$_dst" ] && python3 -I "$_dst" --ensure-hook >/dev/null 2>&1 || true
    return 0
}

uninstall_xui_cred_sync_hook() {
    [ "$(id -u)" = "0" ] || [ "${GOVLESS_XUI_HOOK_TEST:-0}" = "1" ] || return 0
    local _dst="${GOVLESS_XUI_SYNC_BIN:-/usr/local/bin/govless-xui-sync}"
    if [ -f "$_dst" ] && command -v python3 >/dev/null 2>&1; then
        python3 -I "$_dst" --unhook >/dev/null 2>&1 || true
    fi
    rm -f "$_dst" 2>/dev/null || true
    return 0
}

install_govless_shortcut() {
    [ "$(id -u)" = "0" ] || return 0
    local _self="${SCRIPT_DIR:-/opt/govless-installer}/govless.sh"
    [ -f "$_self" ] || return 0
    cat > /usr/local/bin/govless << goVLESSEOF
#!/bin/bash
exec bash "${_self}" "\$@"
goVLESSEOF
    chmod 0755 /usr/local/bin/govless 2>/dev/null || true
    install_xui_cred_sync_hook 2>/dev/null || true
}

# ── UFW reconciliation (B-3 / XUI-1): ONLY when ufw is already active ────
# NEVER enables ufw! Ensures 443/tcp, 80/tcp (in Pro), live non-loopback
# webPort/tcp, and active non-loopback subPort/tcp stay open if ufw is on.
reconcile_ufw_ports() {
    command -v ufw >/dev/null 2>&1 || return 0
    local st
    st=$(ufw status 2>/dev/null || true)
    printf '%s\n' "$st" | grep -q '^Status: active' || return 0

    local -a ports=()
    local -a vless_ports=()
    local mode
    mode=$(config_get mode "lite" 2>/dev/null || echo "lite")

    if [ -f "$XUI_DB" ] && command -v sqlite3 >/dev/null 2>&1; then
        local _is_full _wp _wl _se _sp _sl _vp _vl _has_listen _has_proto _has_en _vsql
        _is_full=$(sqlite3 -init /dev/null -cmd ".timeout 5000" -batch -noheader -list "$XUI_DB" \
            "SELECT COUNT(*) FROM sqlite_master WHERE type='table' AND name='inbounds';" 2>/dev/null | head -1 | tr -d '[:space:]') || _is_full=0
        if [ "${_is_full:-0}" -gt 0 ] 2>/dev/null; then
            _has_listen=$(sqlite3 -init /dev/null -cmd ".timeout 5000" -batch -noheader -list "$XUI_DB" \
                "SELECT COUNT(*) FROM pragma_table_info('inbounds') WHERE name='listen';" 2>/dev/null | head -1 | tr -d '[:space:]') || _has_listen=0
            _has_proto=$(sqlite3 -init /dev/null -cmd ".timeout 5000" -batch -noheader -list "$XUI_DB" \
                "SELECT COUNT(*) FROM pragma_table_info('inbounds') WHERE name='protocol';" 2>/dev/null | head -1 | tr -d '[:space:]') || _has_proto=0
            _has_en=$(sqlite3 -init /dev/null -cmd ".timeout 5000" -batch -noheader -list "$XUI_DB" \
                "SELECT COUNT(*) FROM pragma_table_info('inbounds') WHERE name='enable';" 2>/dev/null | head -1 | tr -d '[:space:]') || _has_en=0
            _vsql="SELECT DISTINCT port, $([ "${_has_listen:-0}" -gt 0 ] && echo "COALESCE(listen,'')" || echo "''") FROM inbounds WHERE 1=1"
            [ "${_has_en:-0}" -gt 0 ] && _vsql+=" AND enable=1"
            [ "${_has_proto:-0}" -gt 0 ] && _vsql+=" AND lower(COALESCE(protocol,'vless'))='vless'"
            while IFS='|' read -r _vp _vl; do
                _vp="${_vp//[[:space:]]/}"
                _vl=$(printf '%s' "$_vl" | tr -d '[:space:]' | tr '[:upper:]' '[:lower:]')
                if [[ "$_vp" =~ ^[0-9]{1,5}$ ]] && [ "$_vp" -ge 1 ] && [ "$_vp" -le 65535 ]; then
                    case "$_vl" in
                        127.0.0.1|::1|"[::1]"|localhost) ;;
                        *) vless_ports+=("$_vp") ;;
                    esac
                fi
            done < <(sqlite3 -init /dev/null -cmd ".timeout 5000" -batch -noheader -separator '|' "$XUI_DB" "${_vsql};" 2>/dev/null || true)
        fi
        if [ "${#vless_ports[@]}" -gt 0 ]; then
            ports+=("${vless_ports[@]}")
        else
            ports+=(443)
        fi
        [ "$mode" = "pro" ] && ports+=(80)
        _wp=$(sqlite3 -init /dev/null -cmd ".timeout 5000" -batch -noheader -list "$XUI_DB" \
            "SELECT value FROM settings WHERE key='webPort';" 2>/dev/null | head -1 | tr -d '[:space:]') || _wp=""
        _wl=$(sqlite3 -init /dev/null -cmd ".timeout 5000" -batch -noheader -list "$XUI_DB" \
            "SELECT value FROM settings WHERE key='webListen';" 2>/dev/null | head -1 | tr -d '[:space:]' | tr '[:upper:]' '[:lower:]') || _wl=""
        [ -z "$_wp" ] && [ "${_is_full:-0}" -gt 0 ] 2>/dev/null && _wp="2053"
        if [[ "$_wp" =~ ^[0-9]{1,5}$ ]] && [ "$_wp" -ge 1 ] && [ "$_wp" -le 65535 ]; then
            case "$_wl" in
                127.0.0.1|::1|"[::1]"|localhost) ;;
                *) ports+=("$_wp") ;;
            esac
        fi
        _se=$(sqlite3 -init /dev/null -cmd ".timeout 5000" -batch -noheader -list "$XUI_DB" \
            "SELECT value FROM settings WHERE key='subEnable';" 2>/dev/null | head -1 | tr -d '[:space:]' | tr '[:upper:]' '[:lower:]') || _se=""
        _sp=$(sqlite3 -init /dev/null -cmd ".timeout 5000" -batch -noheader -list "$XUI_DB" \
            "SELECT value FROM settings WHERE key='subPort';" 2>/dev/null | head -1 | tr -d '[:space:]') || _sp=""
        _sl=$(sqlite3 -init /dev/null -cmd ".timeout 5000" -batch -noheader -list "$XUI_DB" \
            "SELECT value FROM settings WHERE key='subListen';" 2>/dev/null | head -1 | tr -d '[:space:]' | tr '[:upper:]' '[:lower:]') || _sl=""
        case "$_se" in
            false|0|no|off) ;;
            *)
                if [[ "$_sp" =~ ^[0-9]{1,5}$ ]] && [ "$_sp" -ge 1 ] && [ "$_sp" -le 65535 ]; then
                    case "$_sl" in
                        127.0.0.1|::1|"[::1]"|localhost) ;;
                        *) ports+=("$_sp") ;;
                    esac
                fi
                ;;
        esac
    else
        ports=(443)
        [ "$mode" = "pro" ] && ports+=(80)
    fi

    local p _seen_ports=" "
    for p in "${ports[@]}"; do
        case "$_seen_ports" in *" ${p} "*) continue ;; esac
        _seen_ports+="${p} "
        printf '%s\n' "$st" | grep -qE "^${p}/tcp[[:space:]]+ALLOW" && continue
        ufw allow "${p}/tcp" >/dev/null 2>&1 || true
    done
    return 0
}

# ── Refresh /etc/go-ports.d/govless.json (G-4b / K-3) ────────────────────
# Detect live :443 VLESS inbound transport from x-ui.db (falling back to config.json -> "tcp").
_xui_live_443_transport() {
    local db_p="${1:-${XUI_DB:-/etc/x-ui/x-ui.db}}"
    local cfg_p="${2:-${GOVLESS_CONFIG:-/opt/govless/config.json}}"
    local tr=""
    if [ -f "$db_p" ] && command -v python3 >/dev/null 2>&1; then
        tr=$(python3 - "$db_p" <<'PYEOF' 2>/dev/null || true
import json, sqlite3, sys
try:
    con = sqlite3.connect(f"file:{sys.argv[1]}?mode=ro", uri=True, timeout=3.0)
    try:
        tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        if "inbounds" in tables:
            cols = {r[1] for r in con.execute("PRAGMA table_info(inbounds)").fetchall()}
            if "protocol" in cols:
                rows = con.execute("SELECT enable, protocol, port, stream_settings FROM inbounds ORDER BY id DESC").fetchall()
            else:
                rows = [(r[0], "vless", r[1], r[2]) for r in con.execute("SELECT enable, port, stream_settings FROM inbounds ORDER BY id DESC").fetchall()]
            for en, proto, port, ss_raw in rows:
                if not en or str(proto or "vless").strip().lower() != "vless" or int(port or 443) != 443:
                    continue
                ss = json.loads(ss_raw or "{}")
                net = str(ss.get("network") or "").strip().lower()
                if net:
                    print(net)
                    break
    finally:
        con.close()
except Exception:
    pass
PYEOF
        )
    fi
    if [ -z "$tr" ]; then
        tr=$(GOVLESS_CONFIG="$cfg_p" config_get transport "tcp" 2>/dev/null || echo "tcp")
        tr=$(printf '%s' "$tr" | tr '[:upper:]' '[:lower:]')
    fi
    printf '%s' "${tr:-tcp}"
}

# Detect whether 3X-UI was migrated to PostgreSQL via systemd env, unit/drop-ins, or env files (Nit-1).
_xui_uses_postgres() {
    local _root="${GOVLESS_XUI_PG_ROOT:-}" _senv=""
    _senv=$(systemctl show -p Environment x-ui 2>/dev/null || true)
    if grep -qi 'XUI_DB_TYPE=postgres' <<<"$_senv"; then
        return 0
    fi
    local _f _factive=""
    for _f in "${_root}/etc/default/x-ui" "${_root}/etc/conf.d/x-ui" "${_root}/etc/sysconfig/x-ui" \
              "${_root}/etc/systemd/system/x-ui.service" "${_root}/lib/systemd/system/x-ui.service" \
              "${_root}/etc/systemd/system/x-ui.service.d"/*.conf "${_root}/lib/systemd/system/x-ui.service.d"/*.conf; do
        [ -f "$_f" ] || continue
        _factive=$(grep -v '^[[:space:]]*#' "$_f" 2>/dev/null || true)
        if grep -qiE "(^|[[:space:]\"'=])XUI_DB_TYPE=['\"]?postgres['\"]?([[:space:]\"']|$)" <<<"$_factive"; then
            return 0
        fi
    done
    return 1
}

# Detect whether WhiteVPN whitelist filtering is actively blocking outbound traffic/DNS.
# Purely read-only (never invokes /usr/local/bin/blockme or mutates firewall/DNS state).
_whitevpn_active() {
    local _root="${GOVLESS_WHITEVPN_ROOT:-}"
    local _ipt_cmd _out
    local _ipt_re='^-A OUTPUT[[:space:]](.*[[:space:]])?(-j[[:space:]]+WHITEVPN_BLOCK([[:space:]]|$)|--match-set[[:space:]]+blocked_ips([[:space:]]|$)|--comment[[:space:]]+["'\'']?WHITEVPN_BLOCK(["'\'':[:space:]]|$))'
    for _ipt_cmd in iptables ip6tables iptables-legacy ip6tables-legacy; do
        command -v "$_ipt_cmd" >/dev/null 2>&1 || continue
        _out=$(LC_ALL=C "$_ipt_cmd" -w 1 -S OUTPUT 2>/dev/null || true)
        if [ -n "$_out" ] && printf '%s\n' "$_out" | grep -qE "$_ipt_re"; then
            return 0
        fi
    done

    if command -v nft >/dev/null 2>&1; then
        _out=$(LC_ALL=C nft -t list ruleset 2>/dev/null || true)
        if [ -n "$_out" ] && printf '%s\n' "$_out" | grep -qE 'WHITEVPN_BLOCK|@blocked_ips'; then
            if command -v python3 >/dev/null 2>&1; then
                local _nft_py
                _nft_py=$(cat <<'PYEOF'
import re, sys
text = sys.stdin.read()
lines = [re.sub(r'#.*', '', ln) for ln in text.splitlines()]
# Parse table -> chain -> body text using brace depth tracking.
cur_table = None
table_depth = None
cur_chain = None
chain_depth = None
depth = 0
chains = {}
for ln in lines:
    # Tokenize braces while preserving statement boundaries.
    for tok in re.split(r'(\{|\}|;)', ln):
        t = tok.strip()
        if not t:
            continue
        if t == "{":
            depth += 1
            continue
        if t == "}":
            depth = max(0, depth - 1)
            if cur_chain is not None and depth < chain_depth:
                cur_chain = None
                chain_depth = None
            if cur_table is not None and depth < table_depth:
                cur_table = None
                table_depth = None
            continue
        if t == ";":
            continue
        m_tbl = re.match(r'^table\s+(\S+\s+\S+)', t)
        if m_tbl and cur_table is None:
            cur_table = m_tbl.group(1)
            table_depth = depth + 1
            continue
        m_ch = re.match(r'^chain\s+([A-Za-z0-9_.:-]+)', t)
        if m_ch and cur_table is not None and cur_chain is None:
            cur_chain = m_ch.group(1)
            chain_depth = depth + 1
            chains.setdefault((cur_table, cur_chain), [])
            continue
        if cur_table is not None and cur_chain is not None:
            chains[(cur_table, cur_chain)].append(t)

# BFS from every chain hooked to output within the same table.
by_table = {}
for (tbl, ch), stmts in chains.items():
    by_table.setdefault(tbl, {})[ch] = "\n".join(stmts)

for tbl, ch_map in by_table.items():
    queue = [ch for ch, body in ch_map.items() if re.search(r'\bhook\s+output\b', body)]
    seen = set(queue)
    while queue:
        ch = queue.pop(0)
        body = ch_map.get(ch, "")
        if re.search(r'@blocked_ips(?:\s|$|[,;})])', body):
            sys.exit(0)
        for tgt in re.findall(r'\b(?:jump|goto)\s+([A-Za-z0-9_.:-]+)', body):
            if tgt == "WHITEVPN_BLOCK":
                sys.exit(0)
            if tgt not in seen and tgt in ch_map:
                seen.add(tgt)
                queue.append(tgt)
sys.exit(1)
PYEOF
                )
                if printf '%s\n' "$_out" | python3 -c "$_nft_py" 2>/dev/null; then
                    return 0
                fi
            fi
        fi
    fi

    if command -v ipset >/dev/null 2>&1; then
        _out=$(LC_ALL=C ipset list -t blocked_ips 2>/dev/null || true)
        if [ -n "$_out" ] && printf '%s\n' "$_out" | grep -qE '^References:[[:space:]]+[1-9][0-9]*$'; then
            return 0
        fi
    fi

    local _ub_conf="${_root}/etc/unbound/blocked-domains.conf"
    if [ -f "$_ub_conf" ] && [ -s "$_ub_conf" ] \
        && grep -qE '^[[:space:]]*(local-zone|local-data|local-data-ptr|forward-zone|stub-zone):' "$_ub_conf" 2>/dev/null; then
        if command -v systemctl >/dev/null 2>&1 && systemctl is-active --quiet unbound 2>/dev/null; then
            local _ub_main="${_root}/etc/unbound/unbound.conf"
            local _inc_bd_re='^[[:space:]]*include(-toplevel)?:[[:space:]]*["'\'']?((/etc/unbound/)?blocked-domains\.conf|/etc/unbound/\*\.conf)["'\'']?([[:space:]]|#|$)'
            local _inc_dir_re='^[[:space:]]*include(-toplevel)?:[[:space:]]*["'\'']?(/etc/unbound/)?unbound\.conf\.d/\*\.conf["'\'']?([[:space:]]|#|$)'
            if [ -f "$_ub_main" ]; then
                local _ub_active_lines
                _ub_active_lines=$(grep -v '^[[:space:]]*#' "$_ub_main" 2>/dev/null || true)
                if printf '%s\n' "$_ub_active_lines" | grep -qE "$_inc_bd_re"; then
                    return 0
                fi
                local _uf
                if grep -qE "$_inc_dir_re" <<<"$_ub_active_lines"; then
                    local _uf_lines=""
                    for _uf in "${_root}/etc/unbound/unbound.conf.d"/*.conf; do
                        [ -f "$_uf" ] || continue
                        _uf_lines=$(grep -v '^[[:space:]]*#' "$_uf" 2>/dev/null || true)
                        if grep -qE "$_inc_bd_re" <<<"$_uf_lines"; then
                            return 0
                        fi
                    done
                else
                    local _inc_path _uf_lines=""
                    while IFS= read -r _inc_path; do
                        [ -n "$_inc_path" ] || continue
                        case "$_inc_path" in
                            *..*) continue ;;
                            /etc/unbound/unbound.conf.d/*.conf) _uf="${_root}${_inc_path}" ;;
                            unbound.conf.d/*.conf) _uf="${_root}/etc/unbound/${_inc_path}" ;;
                            *) continue ;;
                        esac
                        [ -f "$_uf" ] || continue
                        _uf_lines=$(grep -v '^[[:space:]]*#' "$_uf" 2>/dev/null || true)
                        if grep -qE "$_inc_bd_re" <<<"$_uf_lines"; then
                            return 0
                        fi
                    done < <(printf '%s\n' "$_ub_active_lines" | sed -nE 's/^[[:space:]]*include(-toplevel)?:[[:space:]]*["'\'']?([^"'\''#[:space:]]+\.conf)["'\'']?([[:space:]]|#|$).*/\2/p')
                fi
            fi
        fi
    fi
    return 1
}

# Echo comma-separated unsafe uTLS fingerprints (random / randomized) active in
# enabled VLESS inbounds (or config.json fallback when DB has none), and return 0.
# Returns 1 when only safe/fixed fingerprints (e.g. safari) are configured.
_xui_unsafe_fp() {
    command -v python3 >/dev/null 2>&1 || return 1
    local _db="${XUI_DB:-/etc/x-ui/x-ui.db}"
    local _cfg="${GOVLESS_CONFIG:-/opt/govless/config.json}"
    local _res
    _res=$(python3 - "$_db" "$_cfg" <<'PYEOF' 2>/dev/null || true
import json, os, sqlite3, sys, urllib.parse

db_path, cfg_path = sys.argv[1], sys.argv[2]
UNSAFE = {"random", "randomized"}

cfg_fp = ""
try:
    if os.path.isfile(cfg_path):
        with open(cfg_path, "r", encoding="utf-8") as f:
            cfg = json.load(f)
        if isinstance(cfg, dict):
            cfg_fp = str(cfg.get("fingerprint") or "").strip().lower()
except Exception:
    cfg_fp = ""

found = set()
checked_enabled = False
if os.path.isfile(db_path):
    con = None
    try:
        db_uri = "file:" + urllib.parse.quote(os.path.abspath(db_path), safe="/") + "?mode=ro"
        con = sqlite3.connect(db_uri, uri=True, timeout=2)
        con.execute("PRAGMA busy_timeout = 2000")
        con.execute("PRAGMA query_only = ON")
        cols = {r[1] for r in con.execute("PRAGMA table_info(inbounds)").fetchall()}
        if "protocol" in cols:
            rows = con.execute("SELECT enable, protocol, stream_settings FROM inbounds").fetchall()
        else:
            rows = [(r[0], "vless", r[1]) for r in con.execute("SELECT enable, stream_settings FROM inbounds").fetchall()]
        for en, proto, ss_raw in rows:
            try:
                if en in (0, None, "", False) or str(en).strip().lower() in ("0", "false", "no"):
                    continue
                if str(proto or "vless").strip().lower() != "vless":
                    continue
                ss = json.loads(ss_raw or "{}")
                if not isinstance(ss, dict):
                    continue
                sec = str(ss.get("security") or "").strip().lower()
                if sec == "reality":
                    rs = ss.get("realitySettings")
                    rset = rs.get("settings") if isinstance(rs, dict) else None
                    fp = str(rset.get("fingerprint") or "").strip().lower() if isinstance(rset, dict) else ""
                elif sec == "tls":
                    ts = ss.get("tlsSettings")
                    tset = ts.get("settings") if isinstance(ts, dict) else None
                    fp = str(tset.get("fingerprint") or "").strip().lower() if isinstance(tset, dict) else ""
                else:
                    continue
                checked_enabled = True
                eff = fp or cfg_fp
                if eff in UNSAFE:
                    found.add(eff)
            except Exception:
                continue
    except Exception:
        pass
    finally:
        if con is not None:
            try:
                con.close()
            except Exception:
                pass

if not checked_enabled and cfg_fp in UNSAFE:
    found.add(cfg_fp)

if found:
    print(",".join(sorted(found)))
PYEOF
    )
    if [ -n "$_res" ]; then
        printf '%s\n' "$_res"
        return 0
    fi
    return 1
}

# Keeps goInstaller's dynamic port registry in sync with live x-ui.db/config.json.
refresh_go_ports_registry() {
    command -v python3 >/dev/null 2>&1 || return 0
    local ports_dir="${KI_PORTS_DIR:-/etc/go-ports.d}"
    if [ "$(id -u)" != "0" ] && [ -z "${KI_PORTS_DIR:-}" ]; then
        return 0
    fi
    mkdir -p "$ports_dir" 2>/dev/null || return 0
    chmod 755 "$ports_dir" 2>/dev/null || true

    local is_ki=0
    if [ "${KI_ACTIVE:-0}" = "1" ] \
       || [ -f /etc/govless-keyinstall/state.json ] \
       || [ -f "${KI_STATE:-/var/lib/govless-keyinstall/state.json}" ] \
       || [ -f /var/lib/govless-keyinstall/state.json ]; then
        is_ki=1
    fi
    local has_webapp=0 has_egress=0
    systemctl is-active --quiet webapp-frontend 2>/dev/null && has_webapp=1
    systemctl is-active --quiet govless-egress 2>/dev/null && has_egress=1

    local tmp_p="${ports_dir}/.govless.json.tmp.$$"
    if python3 - "$XUI_DB" "${GOVLESS_CONFIG:-/opt/govless/config.json}" "$is_ki" "$has_webapp" "$has_egress" > "$tmp_p" 2>/dev/null <<'PYEOF'
import json, os, sqlite3, sys

db_path, cfg_path, is_ki, has_webapp, has_egress = (
    sys.argv[1], sys.argv[2], sys.argv[3] == "1", sys.argv[4] == "1", sys.argv[5] == "1"
)
cfg = {}
try:
    if os.path.isfile(cfg_path):
        cfg = json.load(open(cfg_path, encoding="utf-8"))
except Exception:
    cfg = {}

mode = str(cfg.get("mode") or "lite").strip().lower()
loopback_vals = ("127.0.0.1", "::1", "[::1]", "localhost")
vless_entries = []
web_port = None
web_listen = ""
sub_port = None
sub_listen = ""
sub_enabled = False
sub_explicitly_disabled = False

if os.path.isfile(db_path):
    try:
        con = sqlite3.connect(db_path, timeout=5.0)
        con.execute("PRAGMA busy_timeout = 5000")
        tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        if "inbounds" in tables:
            inb_cols = {r[1] for r in con.execute("PRAGMA table_info(inbounds)").fetchall()}
            sel_listen = "COALESCE(listen,'')" if "listen" in inb_cols else "''"
            sel_remark = "COALESCE(remark,'')" if "remark" in inb_cols else "''"
            where_parts = []
            if "protocol" in inb_cols:
                where_parts.append("lower(COALESCE(protocol,'vless'))='vless'")
            if "enable" in inb_cols:
                where_parts.append("enable=1")
            where_sql = ("WHERE " + " AND ".join(where_parts)) if where_parts else ""
            order_sql = (
                "ORDER BY (port=443 AND lower(COALESCE(remark,'')) LIKE 'govless-%') DESC, "
                "(port=443) DESC, (lower(COALESCE(remark,'')) LIKE 'govless-%') DESC, id DESC"
                if "remark" in inb_cols
                else "ORDER BY (port=443) DESC, id DESC"
            )
            rows = con.execute(
                f"SELECT port, {sel_listen}, {sel_remark} FROM inbounds {where_sql} {order_sql}"
            ).fetchall()
            seen_vp = {}
            ordered_vp = []
            for r_port, r_listen, _r_rem in rows:
                try:
                    p_int = int(r_port)
                except (TypeError, ValueError):
                    continue
                if not (1 <= p_int <= 65535):
                    continue
                l_norm = str(r_listen or "").strip().lower()
                b_val = "loopback" if l_norm in loopback_vals else "public"
                if p_int not in seen_vp:
                    seen_vp[p_int] = b_val
                    ordered_vp.append(p_int)
                elif b_val == "public":
                    seen_vp[p_int] = "public"
            vless_entries = [(p_int, seen_vp[p_int]) for p_int in ordered_vp]
        if "settings" in tables:
            smap = {
                str(k): ("" if v is None else str(v).strip())
                for k, v in con.execute(
                    "SELECT key, value FROM settings WHERE key IN ('webPort','webListen','subEnable','subPort','subListen')"
                ).fetchall()
            }
            wp = smap.get("webPort", "") or ("2053" if "inbounds" in tables else "")
            if wp.isdigit() and 1 <= int(wp) <= 65535:
                web_port = int(wp)
            web_listen = smap.get("webListen", "").lower()
            se = smap.get("subEnable", "true").lower()
            sp = smap.get("subPort", "")
            sub_listen = smap.get("subListen", "").lower()
            if se in ("false", "0", "no", "off"):
                sub_explicitly_disabled = True
            elif sp.isdigit() and 1 <= int(sp) <= 65535:
                sub_port = int(sp)
                sub_enabled = True
        con.close()
    except Exception:
        pass

if not sub_explicitly_disabled and sub_port is None and mode == "pro":
    sp_cfg = str(cfg.get("sub_port") or "").strip()
    if sp_cfg.isdigit() and 1 <= int(sp_cfg) <= 65535:
        sub_port = int(sp_cfg)
        sub_enabled = True

if not vless_entries:
    vless_entries = [(443, "public")]

ports = [
    {"proto": "tcp", "port": vp, "bind": vb, "role": "vless", "note": "xray"}
    for vp, vb in vless_entries
]
if mode == "pro" or is_ki:
    ports.append({"proto": "tcp", "port": 80, "bind": "public", "role": "acme" if mode == "pro" else "site", "note": "nginx"})
if web_port is not None:
    bind_w = "loopback" if web_listen in loopback_vals else "public"
    ports.append({"proto": "tcp", "port": web_port, "bind": bind_w, "role": "panel", "note": "x-ui"})
if sub_enabled and sub_port is not None:
    bind_s = "loopback" if sub_listen in loopback_vals else "public"
    ports.append({"proto": "tcp", "port": sub_port, "bind": bind_s, "role": "sub", "note": "x-ui"})
ports.append({"proto": "tcp", "port": 62789, "bind": "loopback", "role": "api", "note": "xray"})
if has_webapp:
    ports.append({"proto": "tcp", "port": 8443, "bind": "loopback", "role": "webapp", "note": "webapp-frontend"})
if has_egress:
    ports.append({"proto": "tcp", "port": 10808, "bind": "loopback", "role": "egress-socks", "note": "govless-egress"})
    ports.append({"proto": "tcp", "port": 10851, "bind": "loopback", "role": "egress-api", "note": "govless-egress"})

print(json.dumps({"owner": "govless", "ports": ports}, separators=(",", ":")))
PYEOF
    then
        chmod 644 "$tmp_p" 2>/dev/null || true
        mv -f "$tmp_p" "${ports_dir}/govless.json" 2>/dev/null || rm -f "$tmp_p" 2>/dev/null || true
    else
        rm -f "$tmp_p" 2>/dev/null || true
    fi
    return 0
}

# Validate a custom CA-issued DNS-domain panel cert (S-5: Lite repair preservation).
# Echoes the first DNS SAN on success; returns 1 if invalid/expired/self-signed/IP-only.
_govless_panel_domain_cert_valid() {
    local crt="$1" key="$2"
    [ -s "$crt" ] && [ -s "$key" ] || return 1
    case "$crt" in
        /root/cert/ip/*) return 1 ;;
    esac
    openssl x509 -in "$crt" -noout -checkend 172800 >/dev/null 2>&1 || return 1
    local subj iss subj_norm iss_norm san dns_name
    subj=$(openssl x509 -in "$crt" -noout -subject -nameopt RFC2253 2>/dev/null \
        || openssl x509 -in "$crt" -noout -subject 2>/dev/null || true)
    iss=$(openssl x509 -in "$crt" -noout -issuer -nameopt RFC2253 2>/dev/null \
        || openssl x509 -in "$crt" -noout -issuer 2>/dev/null || true)
    subj_norm=$(printf '%s' "${subj#subject=}" | tr -d '[:space:]')
    iss_norm=$(printf '%s' "${iss#issuer=}" | tr -d '[:space:]')
    [ -n "$iss_norm" ] || return 1
    case "$subj_norm" in *CN=goVLESS-panel*) return 1 ;; esac
    [ "$subj_norm" = "$iss_norm" ] && return 1
    san=$(openssl x509 -in "$crt" -noout -ext subjectAltName 2>/dev/null || true)
    local _cand _low
    dns_name=""
    while IFS= read -r _cand; do
        _cand="${_cand#DNS:}"
        [ -n "$_cand" ] || continue
        # R6-XE-04: skip wildcard DNS SANs (e.g. *.example.org) and local names
        case "$_cand" in *'*'*) continue ;; esac
        _low=$(printf '%s' "$_cand" | tr '[:upper:]' '[:lower:]')
        case "$_low" in localhost|*.local) continue ;; esac
        dns_name="$_cand"
        break
    done < <(printf '%s\n' "$san" | grep -oE 'DNS:[^,[:space:]]+' || true)
    [ -n "$dns_name" ] || return 1
    printf '%s' "$dns_name"
    return 0
}

install_3xui() {
    local version="${1:-$XUI_INSTALL_VERSION}"
    log_step "$(t xui_installing)"

    # Check both binary AND systemd service — a leftover binary without
    # a working service should trigger a re-install
    if [ -f "$XUI_BIN" ] && systemctl is-enabled "$XUI_SERVICE" &>/dev/null; then
        log_dim "$(t xui_already_installed)"
        return 0
    fi

    # FRESH install path (3X-UI is NOT already installed): a stale creds file /
    # install log left over from a PREVIOUS install would make extract_credentials
    # pick the OLD panel port/path — dead after this re-install — so wipe them and
    # stop the phase-A daemon (its auto-recover could re-create a stale creds file).
    local _rt
    _rt=$(_gv_runtime_dir) || return 1
    systemctl stop govlessctl govless-bot 2>/dev/null || true
    rm -f "$CREDENTIALS_FILE" "${_rt}/govless_xui_install.log" "${_rt}"/govless_xui_install*.log 2>/dev/null || true

    # Clean up orphaned binary if service is missing
    if [ -f "$XUI_BIN" ] && ! systemctl is-enabled "$XUI_SERVICE" &>/dev/null; then
        log_dim "$(t xui_cleanup_prev)"
        systemctl stop "$XUI_SERVICE" 2>/dev/null
        rm -rf "$XUI_DIR" /usr/bin/x-ui 2>/dev/null
        rm -rf /etc/systemd/system/x-ui.service /etc/systemd/system/x-ui.service.d 2>/dev/null
        systemctl daemon-reload 2>/dev/null
    fi

    local install_log="${_rt}/govless_xui_install.log"
    rm -f "$install_log" 2>/dev/null || true
    ( umask 077 && : > "$install_log" ) 2>/dev/null || return 1
    chmod 600 "$install_log" 2>/dev/null || true

    # ── 1. Detect architecture ────────────────────────────────────────
    local arch
    arch=$(uname -m)
    case "$arch" in
        x86_64|amd64)  arch="amd64" ;;
        aarch64|arm64) arch="arm64" ;;
        armv7l)        arch="armv7" ;;
        s390x)         arch="s390x" ;;
        *)
            log_error "$(tf xui_arch_unsupported "$arch")"
            return 1
            ;;
    esac

    # ── 2. Resolve version ────────────────────────────────────────────
    # New installations support 3X-UI 3.x only; clear any stale 2.x tag.
    case "$version" in
        v2.*|2.*) version="" ;;
    esac
    if [ -z "$version" ]; then
        version=$(xui_resolve_version) || version=""
    fi
    if ! [[ "$version" =~ ^v3\.[0-9]+\.[0-9]+$ ]]; then
        log_error "$(t xui_ver_detect_fail)"
        return 1
    fi
    # Версию, найденную здесь, отдаём наружу: после установки
    # её сохраняют в config.json как xui_version.
    XUI_BRANCH="new"
    XUI_INSTALL_VERSION="$version"
    log_info "$(tf xui_installing_version "$version")"

    # ── 3. Download and extract ───────────────────────────────────────
    local tarball_url="https://github.com/MHSanaei/3x-ui/releases/download/${version}/x-ui-linux-${arch}.tar.gz"
    local tarball
    tarball=$(mktemp "${_rt}/x-ui-linux-${arch}.XXXXXX.tar.gz") || return 1
    chmod 600 "$tarball" 2>/dev/null || true

    local download_ok=false
    # Install by install key: the release archive came in the Kaskad package and
    # its checksum was verified against gopack.json — no GitHub at all (K5.3).
    if [ -n "${XUI_LOCAL_TARBALL:-}" ]; then
        if cp -f "$XUI_LOCAL_TARBALL" "$tarball" 2>/dev/null && _is_gzip "$tarball"; then
            download_ok=true
        fi
    fi
    for attempt in 1 2 3; do
        [ -n "${XUI_LOCAL_TARBALL:-}" ] && break
        : > "$tarball" 2>/dev/null || true
        if gv_step "$(tf xui_downloading "$version" "$arch")" gv_fetch "$tarball_url" "$tarball" 300; then
            # Verify the tarball is a valid gzip. Do NOT depend on the `file`
            # command — it is absent on minimal images (Ubuntu 24.04 etc.), which
            # made this check fail even when the download succeeded. Prefer
            # `gzip -t` (gzip is always present); fall back to the magic bytes.
            if _is_gzip "$tarball"; then
                download_ok=true
                break
            fi
        fi
        [ "$attempt" -lt 3 ] && { log_dim "$(tf xui_dl_retry "$attempt")"; sleep 5; }
    done

    if [ "$download_ok" != "true" ]; then
        log_error "$(t xui_install_failed) — download failed after 3 attempts"
        rm -f "$tarball" 2>/dev/null
        return 1
    fi

    # Remove old install dir, extract fresh
    rm -rf "$XUI_DIR" 2>/dev/null

    # The tarball extracts to x-ui/ directory under /usr/local/
    if ! tar -xzf "$tarball" -C /usr/local/ 2>>"$install_log"; then
        log_error "$(t xui_install_failed) — extraction failed"
        rm -f "$tarball"
        return 1
    fi
    rm -f "$tarball"

    # Verify binary exists
    if [ ! -f "$XUI_BIN" ]; then
        # Try to find it (capture output first to avoid SIGPIPE under set -euo pipefail)
        local found_bin=""
        found_bin=$(find /usr/local/x-ui/ -name "x-ui" -type f -perm -u+x 2>/dev/null || true)
        found_bin="${found_bin%%$'\n'*}"
        if [ -z "$found_bin" ]; then
            log_error "$(t xui_install_failed) — binary not found after extraction"
            ls -la "$XUI_DIR/" >>"$install_log" 2>&1
            return 1
        fi
    fi

    # Make binaries executable
    chmod +x "$XUI_BIN" 2>/dev/null
    [ -f "$XRAY_BIN" ] && chmod +x "$XRAY_BIN"
    # Also handle arm64 xray binary
    local xray_alt="${XUI_DIR}/bin/xray-linux-${arch}"
    [ -f "$xray_alt" ] && chmod +x "$xray_alt"

    # Create database directory
    mkdir -p "$(dirname "$XUI_DB")"

    # ── 4. Generate random credentials ────────────────────────────────
    local rand_user rand_pass rand_port rand_webpath
    rand_user=$(random_string 10)
    rand_pass=$(random_string 10)
    rand_port=$(random_port 10000 65000)
    local _ptry
    for _ptry in 1 2 3 4 5 6 7 8; do
        [ "$rand_port" != "10808" ] && [ "$rand_port" != "10851" ] && [ "$rand_port" != "62789" ] \
            && [ -z "$(check_port "$rand_port")" ] && break
        rand_port=$(random_port 10000 65000)
    done
    # Install by install key: the panel port is the one from the task, already
    # checked free against `ss` and /etc/go-ports.d (contract K11).
    [[ "${XUI_PANEL_PORT:-}" =~ ^[0-9]{4,5}$ ]] && rand_port="$XUI_PANEL_PORT"
    rand_webpath="/$(random_string 18)"

    # ── 5. Configure via x-ui CLI ─────────────────────────────────────
    # The x-ui binary supports these setting commands:
    #   x-ui setting -username X -password Y
    #   x-ui setting -port P
    #   x-ui setting -webBasePath /path
    #   x-ui setting -settingAutoSave true
    log_dim "$(t xui_creds_cfg)"

    # Run setting commands — the binary initializes its DB on first run
    if [ "${KI_ACTIVE:-0}" = 1 ]; then
        # Install by install key (K0 п. 8, stand Н-10): the login, password and
        # panel path never go on a command line (`ps` shows it to every user of
        # the node) — they are written into x-ui.db through stdin.
        "$XUI_BIN" setting -port "$rand_port" >>"$install_log" 2>&1
        ki_xui_login "$rand_user" "$rand_pass" "$rand_webpath" || {
            log_error "$(t xui_install_failed) — panel login"
            return 1
        }
    else
        "$XUI_BIN" setting -port "$rand_port" >>"$install_log" 2>&1
        if _xui_set_login_stdin "$rand_user" "$rand_pass" "$rand_webpath"; then
            :
        else
            "$XUI_BIN" setting -username "$rand_user" -password "$rand_pass" >>"$install_log" 2>&1
            "$XUI_BIN" setting -webBasePath "$rand_webpath" >>"$install_log" 2>&1
        fi
    fi

    # Write credentials to install log in the same format as the official installer
    # (extract_credentials will parse this)
    cat >> "$install_log" << CREDLOG
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  Username: ${rand_user}
  Password: ${rand_pass}
  Port: ${rand_port}
  WebBasePath: ${rand_webpath}
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
CREDLOG

    # ── 6. Install systemd service ────────────────────────────────────
    if ! systemctl cat "$XUI_SERVICE" &>/dev/null; then
        log_dim "$(t xui_svc_install)"
        local service_file=""
        # Try service files included in the archive
        for sf in "$XUI_DIR/x-ui.service.debian" "$XUI_DIR/x-ui.service.rhel" "$XUI_DIR/x-ui.service"; do
            [ -f "$sf" ] && { service_file="$sf"; break; }
        done

        if [ -n "$service_file" ]; then
            cp "$service_file" /etc/systemd/system/x-ui.service
        else
            # Create a minimal service file
            cat > /etc/systemd/system/x-ui.service << 'SVCEOF'
[Unit]
Description=x-ui
After=network.target

[Service]
Type=simple
ExecStart=/usr/local/x-ui/x-ui
Restart=on-failure
RestartSec=5s

[Install]
WantedBy=multi-user.target
SVCEOF
        fi
        systemctl daemon-reload 2>/dev/null
    fi

    # Install x-ui management script (the bash wrapper, not the binary)
    # The 3X-UI archive includes x-ui.sh — a management CLI
    if [ -f "${XUI_DIR}/x-ui.sh" ]; then
        cp "${XUI_DIR}/x-ui.sh" /usr/bin/x-ui 2>/dev/null
        chmod 0755 /usr/bin/x-ui 2>/dev/null
    elif [ ! -f /usr/bin/x-ui ]; then
        # Fallback: create a minimal management wrapper
        cat > /usr/bin/x-ui << 'MGMTEOF'
#!/bin/bash
# x-ui management script (installed by goVLESS)
red='\033[0;31m'; green='\033[0;32m'; yellow='\033[0;33m'; plain='\033[0m'
SERVICE="x-ui"
BIN="/usr/local/x-ui/x-ui"

show_status() {
    if systemctl is-active --quiet "$SERVICE" 2>/dev/null; then
        echo -e "${green}x-ui is running${plain}"
    else
        echo -e "${red}x-ui is not running${plain}"
    fi
}

show_menu() {
    echo -e "
  ${green}x-ui management script${plain}
  ————————————————————
  ${green}0.${plain} Exit
  ${green}1.${plain} Start
  ${green}2.${plain} Stop
  ${green}3.${plain} Restart
  ${green}4.${plain} Status
  ${green}5.${plain} Show settings
  ${green}6.${plain} Show log
  "
    show_status
    echo ""
    read -rp "  Choose [0-6]: " choice
    case "$choice" in
        0) exit 0 ;;
        1) systemctl start "$SERVICE" && echo -e "${green}Started${plain}" ;;
        2) systemctl stop "$SERVICE" && echo -e "${green}Stopped${plain}" ;;
        3) systemctl restart "$SERVICE" && echo -e "${green}Restarted${plain}" ;;
        4) systemctl status "$SERVICE" --no-pager ;;
        5)
            if [ -f "$BIN" ]; then
                "$BIN" setting -show 2>/dev/null || true
            fi
            if [ -f /root/.govless_credentials ]; then
                echo ""
                echo "  goVLESS pro credentials:"
                cat /root/.govless_credentials | grep -v '^#'
            fi
            ;;
        6) journalctl -u "$SERVICE" --no-pager -n 50 ;;
        *) echo -e "${red}Invalid choice${plain}" ;;
    esac
}

# Support CLI arguments: x-ui start, x-ui stop, etc.
case "${1:-}" in
    start)    systemctl start "$SERVICE" ;;
    stop)     systemctl stop "$SERVICE" ;;
    restart)  systemctl restart "$SERVICE" ;;
    status)   systemctl status "$SERVICE" --no-pager ;;
    log)      journalctl -u "$SERVICE" --no-pager -n 50 ;;
    setting)  shift; "$BIN" setting "$@" ;;
    settings) "$BIN" setting -show 2>/dev/null ;;
    "")       show_menu ;;
    *)        "$BIN" "$@" ;;
esac
MGMTEOF
        chmod 0755 /usr/bin/x-ui 2>/dev/null
    fi
    install_xui_cred_sync_hook 2>/dev/null || true

    # Install govless convenience command
    # Всегда обновляем ярлык на ТЕКУЩИЙ код — иначе при переустановке поверх
    # старой версии `govless` продолжал бы указывать на старый путь/код.
    : # ярлык govless ставится из main() через install_govless_shortcut (см. фикс)

    # ── 7. Enable and start ───────────────────────────────────────────
    systemctl enable "$XUI_SERVICE" 2>/dev/null
    systemctl start "$XUI_SERVICE" 2>/dev/null
    sleep 3

    if systemctl is-active --quiet "$XUI_SERVICE" 2>/dev/null; then
        reconcile_ufw_ports 2>/dev/null || true
        log_success "$(t xui_installed)"
    else
        log_error "$(t xui_install_failed) — service failed to start"
        journalctl -u "$XUI_SERVICE" --no-pager -n 10 2>/dev/null >&2
        return 1
    fi

    return 0
}

# ── Extract credentials from install log or sqlite ──────────────────────
extract_credentials() {
    local _rt=""
    _rt=$(_gv_runtime_dir 2>/dev/null || true)
    local install_log="${1:-${_rt}/govless_xui_install.log}"
    local username="" password="" port="" web_path=""

    # Method 0 (highest priority): an existing creds file holds the REAL panel
    # login PLAINTEXT. 3X-UI v3.x stores only a bcrypt hash in x-ui.db, which is
    # NOT the login secret — so once we have a good plaintext, keep it and NEVER
    # clobber it by re-reading the DB on an update / re-install-over-existing.
    if [ -f "$CREDENTIALS_FILE" ]; then
        local _l _k _v
        while IFS= read -r _l || [ -n "$_l" ]; do
            case "$_l" in ''|'#'*) continue ;; esac
            _k="${_l%%=*}"; _v="${_l#*=}"
            _v="${_v%$'\r'}"
            case "$_k" in USERNAME) username="$_v" ;; PASSWORD) password="$_v" ;; PORT) port="$_v" ;; WEB_PATH) web_path="$_v" ;; esac
        done < "$CREDENTIALS_FILE"
    fi
    # A stored bcrypt hash ($2a$/$2b$/$2y$) is a corrupted value, never a login
    # password — discard it so the methods below can recover a real one.
    case "$password" in '$2a$'*|'$2b$'*|'$2y$'*) password="" ;; esac

    # Method 1: parse the install log (a fresh `x-ui setting` prints the plaintext).
    if [ -f "$install_log" ] && { [ -z "$username" ] || [ -z "$password" ]; }; then
        local clean_log
        clean_log=$(sed 's/\x1b\[[0-9;]*m//g' "$install_log" 2>/dev/null) || true
        [ -z "$username" ] && username=$(echo "$clean_log" | grep -i 'username:' | tail -1 | sed 's/.*[Uu]sername:[[:space:]]*//' | tr -d '[:space:]') || true
        [ -z "$password" ] && password=$(echo "$clean_log" | grep -i 'password:' | tail -1 | sed 's/.*[Pp]assword:[[:space:]]*//' | tr -d '[:space:]') || true
        [ -z "$port" ] && port=$(echo "$clean_log" | grep -i 'port:' | grep -v 'webbasepath\|WebBasePath' | tail -1 | sed 's/.*[Pp]ort:[[:space:]]*//' | tr -d '[:space:]') || true
        [ -z "$web_path" ] && web_path=$(echo "$clean_log" | grep -i 'webbasepath:' | tail -1 | sed 's/.*[Ww]eb[Bb]ase[Pp]ath:[[:space:]]*//' | tr -d '[:space:]') || true
    fi

    # Method 2: sqlite for username / port / webBasePath. The password column in
    # v3.x is a bcrypt HASH — use it ONLY if it is NOT a hash (older v2.x may store
    # plaintext). We MUST NOT persist a hash as the login password.
    if [ -f "$XUI_DB" ] && command -v sqlite3 &>/dev/null; then
        # Always pass -init /dev/null -cmd ".timeout 5000" -batch -noheader -list:
        # hoster images with `.headers on` / `.mode column` in /root/.sqliterc
        # otherwise inject header lines, and 0ms busy_timeout under `set -euo pipefail`
        # crashed fresh installs on transient x-ui startup write locks (HC-05).
        [ -z "$username" ] && { username=$(sqlite3 -init /dev/null -cmd ".timeout 5000" -batch -noheader -list "$XUI_DB" "SELECT username FROM users LIMIT 1;" 2>/dev/null | head -1 | tr -d '\r\n') || username=""; }
        if [ -z "$password" ]; then
            local _dbpass=""
            _dbpass=$(sqlite3 -init /dev/null -cmd ".timeout 5000" -batch -noheader -list "$XUI_DB" "SELECT password FROM users LIMIT 1;" 2>/dev/null | head -1 | tr -d '\r\n') || _dbpass=""
            case "$_dbpass" in
                '$2a$'*|'$2b$'*|'$2y$'*|'') : ;;
                *) password="$_dbpass" ;;
            esac
        fi
        # The LIVE panel port / webBasePath are authoritative — a stale creds file
        # must NEVER override them, or we'd wait_for_api on a dead port after a
        # re-install or `x-ui setting -reset`. Always take them from x-ui.db.
        local _dbport="" _dbpath="" _is_full_db=0
        _is_full_db=$(sqlite3 -init /dev/null -cmd ".timeout 5000" -batch -noheader -list "$XUI_DB" "SELECT COUNT(*) FROM sqlite_master WHERE type='table' AND name='inbounds';" 2>/dev/null | head -1 | tr -d '[:space:]') || _is_full_db=0
        _dbport=$(sqlite3 -init /dev/null -cmd ".timeout 5000" -batch -noheader -list "$XUI_DB" "SELECT value FROM settings WHERE key='webPort';" 2>/dev/null | head -1 | tr -d '[:space:]') || _dbport=""
        _dbpath=$(sqlite3 -init /dev/null -cmd ".timeout 5000" -batch -noheader -list "$XUI_DB" "SELECT value FROM settings WHERE key='webBasePath';" 2>/dev/null | head -1 | tr -d '\r\n') || _dbpath=""
        if [[ "$_dbport" =~ ^[0-9]{1,5}$ ]]; then
            port="$_dbport"
        elif [ "${_is_full_db:-0}" -gt 0 ] 2>/dev/null; then
            port="2053"
        fi
        if [ -n "$_dbpath" ]; then
            web_path="$_dbpath"
        elif [ "${_is_full_db:-0}" -gt 0 ] 2>/dev/null; then
            web_path="/"
        fi
    fi

    [ -z "$username" ] && username="admin"
    [ -z "$password" ] && password="admin"
    [ -z "$port" ] && port="2053"
    [ -z "$web_path" ] && web_path="/"

    XUI_USER="$username"
    XUI_PASS="$password"
    XUI_PORT="$port"
    XUI_WEB_PATH="$web_path"
    [[ "$XUI_WEB_PATH" != /* ]] && XUI_WEB_PATH="/${XUI_WEB_PATH}"
    return 0
}

# Write panel login/password (and optional webBasePath) directly into x-ui.db
# via stdin so plaintext credentials never appear on `ps` argv (HC-05 / Н-10).
# Works outside `--action=key-*` without requiring KI_WORK to be set.
_xui_set_login_stdin() {
    local _u="$1" _p="$2" _wb="${3:-}"
    local _ki_py="${SCRIPT_DIR:-}/lib/keyinstall.py"
    if [ ! -f "$_ki_py" ]; then
        _ki_py="$(cd "$(dirname "${BASH_SOURCE[0]}")" 2>/dev/null && pwd)/keyinstall.py"
    fi
    [ -f "$_ki_py" ] && [ -f "$XUI_DB" ] && command -v python3 >/dev/null 2>&1 || return 1
    if printf '%s\n%s\n%s\n' "$_u" "$_p" "$_wb" | python3 -I "$_ki_py" xuilogin "$XUI_DB" >/dev/null 2>&1; then
        return 0
    fi
    # Fallback for dev/test hosts without libcrypt.so.1 (e.g. macOS): hash via
    # python `bcrypt` or `htpasswd -nbBi -C 10` (password on stdin, off argv).
    python3 - "$_ki_py" "$XUI_DB" 3<<<"$(printf '%s\n%s\n%s\n' "$_u" "$_p" "$_wb")" <<'PYEOF' >/dev/null 2>&1
import importlib.util, os, shutil, subprocess, sys
spec = importlib.util.spec_from_file_location("ki", sys.argv[1])
ki = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ki)
with os.fdopen(3, encoding="utf-8") as f:
    lines = f.read(4096).split("\n")
while len(lines) < 3:
    lines.append("")
def _fallback_bcrypt(pw):
    try:
        import bcrypt as _bc
        h = _bc.hashpw(pw.encode("utf-8"), _bc.gensalt(10)).decode("ascii")
        if ki.RE_BCRYPT.match(h):
            return h
    except Exception:
        pass
    ht = shutil.which("htpasswd") or ("/usr/sbin/htpasswd" if os.path.exists("/usr/sbin/htpasswd") else None)
    if not ht:
        raise RuntimeError("no bcrypt backend")
    r = subprocess.run([ht, "-nbBi", "-C", "10", "x"], input=pw.encode("utf-8"), capture_output=True, check=True)
    h = r.stdout.decode("ascii", "replace").strip().split(":", 1)[1]
    if not ki.RE_BCRYPT.match(h):
        raise RuntimeError("bad htpasswd bcrypt output")
    return h
ki.set_panel_login(sys.argv[2], lines[0], lines[1], lines[2] or None, hasher=_fallback_bcrypt)
PYEOF
}

# ── Recover panel login when api_login fails on an existing 3X-UI ─────────
# Cause: on an update/re-install over 3X-UI v3.x we can't read the login
# plaintext (the DB has only a bcrypt hash). Reset the panel password to a
# fresh known value via the x-ui CLI, persist it, and restart so it applies.
recover_panel_login() {
    local u p bin
    # Never resolve via `command -v x-ui` (/usr/bin/x-ui is the management shell
    # wrapper, which ignores `setting -username -password` and exits 0).
    bin="${XUI_BIN:-/usr/local/x-ui/x-ui}"
    [ -x "$bin" ] || return 1
    u=$(random_string 10)
    p=$(random_string 12)
    [ -n "$u" ] && [ -n "$p" ] || return 1
    log_info "$(t creds_resetting)"
    if [ "${KI_ACTIVE:-0}" = 1 ]; then
        ki_xui_login "$u" "$p" || return 1     # stdin, not argv (stand Н-10)
    elif _xui_set_login_stdin "$u" "$p"; then
        :
    else
        "$bin" setting -username "$u" -password "$p" >/dev/null 2>&1 || return 1
    fi
    # Rotate panel session-signing key (`settings.secret`) and clear 2FA so old
    # or forged session cookies are revoked and automated api_login succeeds.
    if [ -f "$XUI_DB" ] && command -v python3 >/dev/null 2>&1; then
        python3 - "$XUI_DB" <<'PYEOF' 2>/dev/null || true
import secrets, sqlite3, sys
con = sqlite3.connect(sys.argv[1], timeout=5.0)
try:
    con.execute("PRAGMA busy_timeout = 5000")
    con.execute("DELETE FROM settings WHERE key IN ('secret','twoFactorEnable','twoFactorToken')")
    con.execute("INSERT INTO settings(key, value) VALUES ('secret', ?)", (secrets.token_hex(32),))
    con.commit()
finally:
    con.close()
PYEOF
    fi
    systemctl reset-failed x-ui 2>/dev/null || true
    systemctl restart x-ui 2>/dev/null || true
    XUI_USER="$u"; XUI_PASS="$p"
    save_credentials
    wait_for_api 60 >/dev/null 2>&1 || sleep 3
    systemctl try-restart govlessctl 2>/dev/null || true
    return 0
}

# ── Save credentials to file ───────────────────────────────────────────
save_credentials() {
    local ip
    ip=$(get_server_ip 2>/dev/null || config_get server_ip "" 2>/dev/null || true)
    [ -z "$ip" ] && ip="127.0.0.1"

    local mode
    mode=$(config_get mode "lite") || mode="lite"

    # Prefer settings.webDomain if configured in x-ui.db (3X-UI enforces Host header match, R4-XE-12).
    # Otherwise Pro mode uses config.domain, and Lite with a custom CA DNS cert uses its SAN DNS host (S-5).
    local host="$ip" _wdom=""
    if [ -f "$XUI_DB" ] && command -v sqlite3 >/dev/null 2>&1; then
        _wdom=$(sqlite3 -init /dev/null -cmd ".timeout 5000" -batch -noheader -list "$XUI_DB" \
            "SELECT value FROM settings WHERE key='webDomain';" 2>/dev/null | head -1 | tr -d '[:space:]') || _wdom=""
    fi
    if [ -n "$_wdom" ]; then
        host="$_wdom"
    elif [ "$mode" = "pro" ]; then
        local _d
        _d=$(config_get domain 2>/dev/null || true)
        [ -n "$_d" ] && [ "$_d" != "null" ] && host="$_d"
    elif [ -f "$XUI_DB" ] && command -v sqlite3 >/dev/null 2>&1; then
        local _dc _dk _custom_san=""
        _dc=$(sqlite3 -init /dev/null -cmd ".timeout 5000" -batch -noheader -list "$XUI_DB" "SELECT value FROM settings WHERE key='webCertFile';" 2>/dev/null | head -1 | tr -d '\r\n') || _dc=""
        _dk=$(sqlite3 -init /dev/null -cmd ".timeout 5000" -batch -noheader -list "$XUI_DB" "SELECT value FROM settings WHERE key='webKeyFile';" 2>/dev/null | head -1 | tr -d '\r\n') || _dk=""
        if [ -n "$_dc" ] && [ -n "$_dk" ]; then
            _custom_san=$(_govless_panel_domain_cert_valid "$_dc" "$_dk" 2>/dev/null || true)
            [ -n "$_custom_san" ] && host="$_custom_san"
        fi
    fi
    [[ "$host" == *:* && "$host" != \[* ]] && host="[${host}]"

    if [ -z "${XUI_PORT:-}" ] && [ -f "$XUI_DB" ] && command -v sqlite3 >/dev/null 2>&1; then
        XUI_PORT=$(sqlite3 -init /dev/null -cmd ".timeout 5000" -batch -noheader -list "$XUI_DB" "SELECT value FROM settings WHERE key='webPort';" 2>/dev/null | head -1 | tr -d '[:space:]') || XUI_PORT=""
    fi
    if [ -z "${XUI_WEB_PATH:-}" ] && [ -f "$XUI_DB" ] && command -v sqlite3 >/dev/null 2>&1; then
        XUI_WEB_PATH=$(sqlite3 -init /dev/null -cmd ".timeout 5000" -batch -noheader -list "$XUI_DB" "SELECT value FROM settings WHERE key='webBasePath';" 2>/dev/null | head -1 | tr -d '\r\n') || XUI_WEB_PATH=""
    fi
    local _port="${XUI_PORT:-2053}"
    local _wpath="${XUI_WEB_PATH:-/}"
    local _scheme="${XUI_URL_SCHEME:-https}"
    if [ -f "$XUI_DB" ] && command -v sqlite3 >/dev/null 2>&1; then
        local _cert_cnt _cert_val _key_val _full_xui_cnt=0
        _full_xui_cnt=$(sqlite3 -init /dev/null -cmd ".timeout 5000" -batch -noheader -list "$XUI_DB" "SELECT COUNT(*) FROM sqlite_master WHERE type='table' AND name='inbounds';" 2>/dev/null | head -1 | tr -d '[:space:]') || _full_xui_cnt=0
        _cert_cnt=$(sqlite3 -init /dev/null -cmd ".timeout 5000" -batch -noheader -list "$XUI_DB" "SELECT COUNT(*) FROM settings WHERE key IN ('webCertFile','webKeyFile');" 2>/dev/null | head -1 | tr -d '[:space:]') || _cert_cnt=""
        if [ "${_cert_cnt:-0}" -gt 0 ] 2>/dev/null; then
            _cert_val=$(sqlite3 -init /dev/null -cmd ".timeout 5000" -batch -noheader -list "$XUI_DB" "SELECT value FROM settings WHERE key='webCertFile';" 2>/dev/null | head -1 | tr -d '[:space:]') || _cert_val=""
            _key_val=$(sqlite3 -init /dev/null -cmd ".timeout 5000" -batch -noheader -list "$XUI_DB" "SELECT value FROM settings WHERE key='webKeyFile';" 2>/dev/null | head -1 | tr -d '[:space:]') || _key_val=""
            if [ -n "$_cert_val" ] && [ -n "$_key_val" ] && [ -f "$_cert_val" ] && [ -f "$_key_val" ]; then _scheme="https"; else _scheme="http"; fi
        elif [ "${_full_xui_cnt:-0}" -gt 0 ] 2>/dev/null; then
            _scheme="http"
        fi
    fi
    XUI_URL_SCHEME="$_scheme"
    XUI_PASS_VALID="true"

    # Ensure trailing slash on web path (x-ui v3.x routes /<base>/ strictly)
    local web_path_norm="${_wpath%/}/"
    local _url_line="URL=https://${host}:${_port}${web_path_norm}"
    [ "$_scheme" = "http" ] && _url_line="URL=http://${host}:${_port}${web_path_norm}"
    local _tmp_creds="${CREDENTIALS_FILE}.tmp.$$"
    mkdir -p "$(dirname "$CREDENTIALS_FILE")" 2>/dev/null || true
    (
        umask 077
        cat > "$_tmp_creds" << CREDS
# goVLESS credentials — $(date -Iseconds)
USERNAME=${XUI_USER}
PASSWORD=${XUI_PASS}
PORT=${_port}
WEB_PATH=${_wpath}
${_url_line}
MODE=${mode}
CREDS
    )
    chmod 600 "$_tmp_creds" 2>/dev/null || true
    mv -f "$_tmp_creds" "$CREDENTIALS_FILE"
    _CRED_LOADED_FILE="$CREDENTIALS_FILE"
    _CRED_LOADED_SIG="$(stat -c '%i:%Y:%s' "$CREDENTIALS_FILE" 2>/dev/null || stat -f '%i:%m:%z' "$CREDENTIALS_FILE" 2>/dev/null || true)"
    local _rt=""
    _rt=$(_gv_runtime_dir 2>/dev/null || true)
    [ -n "$_rt" ] && rm -f "${_rt}/govless_xui_install.log" "${_rt}"/govless_xui_install*.log 2>/dev/null || true
    log_dim "$(tf creds_saved "$CREDENTIALS_FILE")"
}

_xui_cred_sync_py_path() {
    local _p="${SCRIPT_DIR:-}/lib/xui_cred_sync.py"
    if [ ! -f "$_p" ]; then
        _p="$(cd "$(dirname "${BASH_SOURCE[0]}")" 2>/dev/null && pwd)/xui_cred_sync.py"
    fi
    if [ ! -f "$_p" ]; then
        _p="${GOVLESS_XUI_SYNC_BIN:-/usr/local/bin/govless-xui-sync}"
    fi
    [ -f "$_p" ] && printf '%s' "$_p"
}

# ── Load credentials ───────────────────────────────────────────────────
load_credentials() {
    XUI_PASS_VALID="true"
    XUI_URL_SCHEME="${XUI_URL_SCHEME:-https}"
    # Scrub legacy plaintext xui_pass from config.json if present (Nit-1)
    if [ -f "${GOVLESS_CONFIG:-/opt/govless/config.json}" ] && command -v jq >/dev/null 2>&1; then
        if jq -e 'has("xui_pass")' "${GOVLESS_CONFIG:-/opt/govless/config.json}" >/dev/null 2>&1; then
            config_del "xui_pass" 2>/dev/null || true
        fi
    fi
    if [ "$(id -u)" = "0" ] || [ "${GOVLESS_XUI_HOOK_TEST:-0}" = "1" ]; then
        local _hook_bin="${GOVLESS_XUI_SYNC_BIN:-/usr/local/bin/govless-xui-sync}"
        local _menu_sh="${GOVLESS_XUI_MENU_SCRIPT:-/usr/bin/x-ui}"
        if [ ! -x "$_hook_bin" ] || { [ -f "$_menu_sh" ] && ! grep -q 'GOVLESS_XUI_CRED_SYNC_HOOK_V1' "$_menu_sh" 2>/dev/null; }; then
            install_xui_cred_sync_hook 2>/dev/null || true
        fi
    fi
    if [ -f "$CREDENTIALS_FILE" ]; then
        # Parse KEY=VALUE line-by-line — NEVER `source` this file. A value with a
        # literal '$' (e.g. a bcrypt-style password $2a$..., or a token containing $2)
        # would be shell-expanded and, under `set -u`, crash the whole script with
        # "$2: unbound variable" before the menu even loads. Line parsing treats values
        # literally and tolerates old unquoted files as well as quoted ones.
        local _l _k _v _old_url="" _orig_pass=""
        USERNAME=""; PASSWORD=""; PORT=""; WEB_PATH=""; MODE=""
        while IFS= read -r _l || [ -n "$_l" ]; do
            case "$_l" in ''|'#'*) continue ;; esac
            _k="${_l%%=*}"; _v="${_l#*=}"
            _v="${_v%$'\r'}"
            case "$_k" in
                USERNAME) USERNAME="$_v" ;;
                PASSWORD) PASSWORD="$_v" ;;
                PORT)     PORT="$_v" ;;
                WEB_PATH) WEB_PATH="$_v" ;;
                URL)      _old_url="$_v" ;;
                MODE)     MODE="$_v" ;;
            esac
        done < "$CREDENTIALS_FILE"
        _orig_pass="$PASSWORD"
        XUI_USER="${USERNAME:-admin}"
        XUI_PASS="${PASSWORD:-admin}"
        XUI_PORT="${PORT:-2053}"
        XUI_WEB_PATH="${WEB_PATH:-/}"
        [[ "$XUI_WEB_PATH" != /* ]] && XUI_WEB_PATH="/${XUI_WEB_PATH}"
        case "$_old_url" in
            http://*) XUI_URL_SCHEME="http" ;;
            *)        XUI_URL_SCHEME="https" ;;
        esac
        case "$XUI_PASS" in
            '$2a$'*|'$2b$'*|'$2y$'*) XUI_PASS_VALID="false" ;;
        esac

        # Sync live username, webPort, webBasePath, TLS scheme, and verify XUI_PASS
        # against /etc/x-ui/x-ui.db bcrypt hash so Web UI / CLI changes never desync goVLESS.
        if [ -f "$XUI_DB" ]; then
            local _dbuser="" _dbport="" _dbpath="" _dbcert_state="keep" _dblegacy_pass="" _v_valid="unknown" _changed=false
            local _sync_py=""
            _sync_py="$(_xui_cred_sync_py_path 2>/dev/null || true)"
            if [ -n "$_sync_py" ] && command -v python3 >/dev/null 2>&1; then
                {
                    IFS= read -r -d '' _v_valid || true
                    IFS= read -r -d '' _dbuser || true
                    IFS= read -r -d '' _dbport || true
                    IFS= read -r -d '' _dbpath || true
                    IFS= read -r -d '' _dbcert_state || true
                    IFS= read -r -d '' _dblegacy_pass || true
                } < <(printf '%s\n' "$XUI_PASS" | python3 -I "$_sync_py" --verify-db "$XUI_DB" 2>/dev/null || true)
            elif command -v sqlite3 >/dev/null 2>&1; then
                _dbuser=$(sqlite3 -init /dev/null -cmd ".timeout 5000" -batch -noheader -list "$XUI_DB" "SELECT username FROM users LIMIT 1;" 2>/dev/null | head -1 | tr -d '\r\n') || _dbuser=""
                _dbport=$(sqlite3 -init /dev/null -cmd ".timeout 5000" -batch -noheader -list "$XUI_DB" "SELECT value FROM settings WHERE key='webPort';" 2>/dev/null | head -1 | tr -d '[:space:]') || _dbport=""
                _dbpath=$(sqlite3 -init /dev/null -cmd ".timeout 5000" -batch -noheader -list "$XUI_DB" "SELECT value FROM settings WHERE key='webBasePath';" 2>/dev/null | head -1 | tr -d '\r\n') || _dbpath=""
            fi
            if [ "$_v_valid" = "false" ]; then
                XUI_PASS_VALID="false"
            elif [ "$_v_valid" = "true" ]; then
                XUI_PASS_VALID="true"
            fi
            if [ -n "$_dblegacy_pass" ] && [ "$_dblegacy_pass" != "$XUI_PASS" ]; then
                XUI_PASS="$_dblegacy_pass"
                XUI_PASS_VALID="true"
                _changed=true
            fi
            if [ -n "$_dbuser" ] && [ "$_dbuser" != "$XUI_USER" ]; then
                XUI_USER="$_dbuser"
                _changed=true
            fi
            if [[ "$_dbport" =~ ^[0-9]{1,5}$ ]] && [ "$_dbport" -gt 0 ] && [ "$_dbport" -le 65535 ] && [ "$_dbport" != "$XUI_PORT" ]; then
                XUI_PORT="$_dbport"
                _changed=true
            fi
            if [ -n "$_dbpath" ]; then
                [[ "$_dbpath" != /* ]] && _dbpath="/${_dbpath}"
                if [ "$_dbpath" != "$XUI_WEB_PATH" ]; then
                    XUI_WEB_PATH="$_dbpath"
                    _changed=true
                fi
            fi
            if { [ "$_dbcert_state" = "https" ] || [ "$_dbcert_state" = "http" ]; } && [ "$_dbcert_state" != "$XUI_URL_SCHEME" ]; then
                XUI_URL_SCHEME="$_dbcert_state"
                _changed=true
            fi
            local _wdom="" _old_host="" _mode="" _expected_host="" _d="" _sip=""
            _mode=$(config_get mode "${MODE:-lite}" 2>/dev/null || echo "${MODE:-lite}")
            [ -z "$_mode" ] && _mode="lite"
            if command -v sqlite3 >/dev/null 2>&1; then
                _wdom=$(sqlite3 -init /dev/null -cmd ".timeout 5000" -batch -noheader -list "$XUI_DB" \
                    "SELECT value FROM settings WHERE key='webDomain';" 2>/dev/null | head -1 | tr -d '[:space:]') || _wdom=""
            fi
            if [ -n "$_old_url" ]; then
                _old_host="${_old_url#*://}"
                _old_host="${_old_host%%/*}"
                if [[ "$_old_host" == \[*\]* ]]; then
                    _old_host="${_old_host%%\]*}]"
                else
                    _old_host="${_old_host%%:*}"
                fi
            fi
            # R5-XU-01: Always compute expected canonical host (even when webDomain is cleared back to "")
            # so deleting webDomain in 3X-UI Web UI heals URL= in /root/.govless_credentials.
            if [ -n "$_wdom" ]; then
                _expected_host="$_wdom"
            elif [ "$_mode" = "pro" ]; then
                _d=$(config_get domain "" 2>/dev/null || true)
                [ -n "$_d" ] && [ "$_d" != "null" ] && _expected_host="$_d"
            elif command -v sqlite3 >/dev/null 2>&1 && declare -F _govless_panel_domain_cert_valid >/dev/null 2>&1; then
                local _dc="" _dk="" _custom_san=""
                _dc=$(sqlite3 -init /dev/null -cmd ".timeout 5000" -batch -noheader -list "$XUI_DB" "SELECT value FROM settings WHERE key='webCertFile';" 2>/dev/null | head -1 | tr -d '\r\n') || _dc=""
                _dk=$(sqlite3 -init /dev/null -cmd ".timeout 5000" -batch -noheader -list "$XUI_DB" "SELECT value FROM settings WHERE key='webKeyFile';" 2>/dev/null | head -1 | tr -d '\r\n') || _dk=""
                if [ -n "$_dc" ] && [ -n "$_dk" ]; then
                    _custom_san=$(_govless_panel_domain_cert_valid "$_dc" "$_dk" 2>/dev/null || true)
                    [ -n "$_custom_san" ] && _expected_host="$_custom_san"
                fi
            fi
            if [ -z "$_expected_host" ]; then
                _sip=$(config_get server_ip "" 2>/dev/null || true)
                [ -n "$_sip" ] && [ "$_sip" != "null" ] && _expected_host="$_sip"
            fi
            if [ -n "$_expected_host" ]; then
                [[ "$_expected_host" == *:* && "$_expected_host" != \[* ]] && _expected_host="[${_expected_host}]"
                if [ "$_expected_host" != "$_old_host" ]; then
                    _changed=true
                fi
            fi
            local _cmp_host="${_expected_host:-$_old_host}"
            if [ -n "$_cmp_host" ]; then
                local _expected_url="${XUI_URL_SCHEME}://${_cmp_host}:${XUI_PORT}${XUI_WEB_PATH%/}/"
                if [ -n "$_old_url" ] && [ "$_old_url" != "$_expected_url" ]; then
                    _changed=true
                fi
            fi
            if [ -n "$MODE" ] && [ "$MODE" != "$_mode" ]; then
                _changed=true
            fi
            if $_changed; then
                local _host="$_expected_host" _wp_norm _tmp_creds _write_pass="$XUI_PASS"
                if [ "${XUI_PASS_VALID:-true}" = "false" ]; then
                    _write_pass="$_orig_pass"
                fi
                [ -z "$_host" ] && [ -n "$_old_host" ] && _host="$_old_host"
                [ -z "$_host" ] && _host=$(get_server_ip 2>/dev/null || echo "127.0.0.1")
                [[ "$_host" == *:* && "$_host" != \[* ]] && _host="[${_host}]"
                _wp_norm="${XUI_WEB_PATH%/}/"
                _tmp_creds=$(umask 077 && mktemp "${CREDENTIALS_FILE}.tmp.XXXXXX" 2>/dev/null) || _tmp_creds="${CREDENTIALS_FILE}.tmp.$$"
                if (
                    umask 077
                    printf '# goVLESS credentials — %s\nUSERNAME=%s\nPASSWORD=%s\nPORT=%s\nWEB_PATH=%s\nURL=%s://%s:%s%s\nMODE=%s\n' \
                        "$(date -Iseconds)" "$XUI_USER" "$_write_pass" "$XUI_PORT" "$XUI_WEB_PATH" \
                        "$XUI_URL_SCHEME" "$_host" "$XUI_PORT" "$_wp_norm" "$_mode" > "$_tmp_creds"
                ) 2>/dev/null; then
                    chmod 600 "$_tmp_creds" 2>/dev/null || true
                    mv -f "$_tmp_creds" "$CREDENTIALS_FILE" 2>/dev/null || rm -f "$_tmp_creds" 2>/dev/null || true
                else
                    rm -f "$_tmp_creds" 2>/dev/null || true
                fi
            fi
        fi
        _CRED_LOADED_FILE="$CREDENTIALS_FILE"
        _CRED_LOADED_SIG="$(stat -c '%i:%Y:%s' "$CREDENTIALS_FILE" 2>/dev/null || stat -f '%i:%m:%z' "$CREDENTIALS_FILE" 2>/dev/null || true)"
        return 0
    fi
    # Try from sqlite
    extract_credentials "/dev/null"
    if [ -f "$XUI_DB" ] && command -v python3 >/dev/null 2>&1; then
        local _sync_py2="" _v_valid2="unknown" _u2="" _p2="" _w2="" _cs2="keep"
        _sync_py2="$(_xui_cred_sync_py_path 2>/dev/null || true)"
        if [ -n "$_sync_py2" ]; then
            {
                IFS= read -r -d '' _v_valid2 || true
                IFS= read -r -d '' _u2 || true
                IFS= read -r -d '' _p2 || true
                IFS= read -r -d '' _w2 || true
                IFS= read -r -d '' _cs2 || true
            } < <(printf '%s\n' "$XUI_PASS" | python3 -I "$_sync_py2" --verify-db "$XUI_DB" 2>/dev/null || true)
            [ "$_v_valid2" = "false" ] && XUI_PASS_VALID="false"
            if [ "$_cs2" = "https" ] || [ "$_cs2" = "http" ]; then XUI_URL_SCHEME="$_cs2"; fi
        fi
    fi
}

# ── Service management ──────────────────────────────────────────────────
is_xui_installed() {
    [ -f "$XUI_BIN" ]
}

xui_status() {
    if ! is_xui_installed; then
        echo "not_installed"
        return
    fi
    if systemctl is-active --quiet "$XUI_SERVICE" 2>/dev/null; then
        echo "running"
    elif systemctl is-enabled --quiet "$XUI_SERVICE" 2>/dev/null; then
        echo "stopped"
    else
        echo "disabled"
    fi
}

start_xui() {
    systemctl reset-failed "$XUI_SERVICE" 2>/dev/null || true
    systemctl start "$XUI_SERVICE" 2>/dev/null
    sleep 2
    if systemctl is-active --quiet "$XUI_SERVICE" 2>/dev/null; then
        log_success "$(t xui_started)"
        return 0
    else
        log_error "3X-UI failed to start"
        journalctl -u "$XUI_SERVICE" --no-pager -n 10 2>/dev/null
        return 1
    fi
}

stop_xui() {
    if systemctl is-active --quiet "$XUI_SERVICE" 2>/dev/null; then
        systemctl stop "$XUI_SERVICE" 2>/dev/null
        log_success "$(t xui_stopped)"
    else
        log_dim "3X-UI already stopped"
    fi
}

restart_xui() {
    systemctl reset-failed "$XUI_SERVICE" 2>/dev/null || true
    systemctl restart "$XUI_SERVICE" 2>/dev/null
    sleep 2
    if systemctl is-active --quiet "$XUI_SERVICE" 2>/dev/null; then
        log_success "$(t xui_restarted)"
        return 0
    else
        log_error "3X-UI failed to restart"
        return 1
    fi
}

enable_xui() {
    systemctl enable "$XUI_SERVICE" 2>/dev/null
}

xui_logs() {
    local lines="${1:-40}"
    journalctl -u "$XUI_SERVICE" --no-pager -n "$lines" 2>/dev/null
}

# ── Generate x25519 keypair for Reality ─────────────────────────────────
generate_reality_keypair() {
    local output="" _dyn_bin=""
    declare -F get_xray_bin >/dev/null 2>&1 && _dyn_bin=$(get_xray_bin 2>/dev/null || true)
    if [ -n "${XRAY_BIN:-}" ] && [ -f "$XRAY_BIN" ]; then
        output=$("$XRAY_BIN" x25519 2>/dev/null || true)
    elif [ -n "$_dyn_bin" ] && [ -f "$_dyn_bin" ]; then
        XRAY_BIN="$_dyn_bin"
        output=$("$_dyn_bin" x25519 2>/dev/null || true)
    else
        # Try common paths (incl. arm64-v8a, armv7, s390x)
        local xray_path
        for xray_path in \
            "${XUI_DIR:-/usr/local/x-ui}/bin/xray-linux-amd64" \
            "${XUI_DIR:-/usr/local/x-ui}/bin/xray-linux-arm64-v8a" \
            "${XUI_DIR:-/usr/local/x-ui}/bin/xray-linux-arm64" \
            "${XUI_DIR:-/usr/local/x-ui}/bin/xray-linux-armv7" \
            "${XUI_DIR:-/usr/local/x-ui}/bin/xray-linux-s390x" \
            "${XUI_DIR:-/usr/local/x-ui}/bin/xray"; do
            if [ -f "$xray_path" ]; then
                XRAY_BIN="$xray_path"
                output=$("$xray_path" x25519 2>/dev/null || true)
                break
            fi
        done
    fi

    if [ -z "$output" ]; then
        log_error "$(t xui_x25519_no_bin)"
        return 1
    fi

    # Xray <=25.8 printed `Private key:` + `Public key:`; Xray 25.9+ (incl.
    # Xray 26.11.9 in 3X-UI v3.12.0) prints `PrivateKey:` + `Password:` + `Hash32:`.
    REALITY_PRIVATE_KEY=$(printf '%s\n' "$output" | grep -iE '^[[:space:]]*private' | head -1 | awk '{print $NF}' | tr -d '\r' || true)
    REALITY_PUBLIC_KEY=$(printf '%s\n' "$output" | grep -iE '^[[:space:]]*(public|password)' | head -1 | awk '{print $NF}' | tr -d '\r' || true)

    if [ -z "$REALITY_PRIVATE_KEY" ] || [ -z "$REALITY_PUBLIC_KEY" ]; then
        log_error "$(t xui_x25519_parse_fail)"
        return 1
    fi
    return 0
}

# ── Ensure every client has a stable 3X-UI subscription id ────────────────
# GC-02 / S-2: NEVER overwrite existing non-empty subId (incl. rotated UUIDv4
# subIds minted by 3X-UI v3.12 Web Panel) and NEVER mutate clients.flow or
# clients.uuid across multi-inbound rows. Only backfill missing/empty subIds.
ensure_client_subids() {
    [ -f "$XUI_DB" ] || return 0
    command -v python3 >/dev/null 2>&1 || return 0

    local result settings_changed normalized_changed
    if ! result=$(python3 - "$XUI_DB" <<'PYEOF'
import json, secrets, sqlite3, sys, time

db_path = sys.argv[1]
changed_settings = 0
changed_normalized = 0

try:
    conn = sqlite3.connect(db_path)
    conn.execute("PRAGMA busy_timeout = 5000")
    rows = conn.execute("SELECT id, settings FROM inbounds").fetchall()
    table_names = {r[0] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table'"
    ).fetchall()}
    client_cols = set()
    if "clients" in table_names:
        client_cols = {r[1] for r in conn.execute("PRAGMA table_info(clients)").fetchall()}

    now_ms = int(time.time() * 1000)
    for inbound_id, settings_raw in rows:
        try:
            settings = json.loads(settings_raw or "{}")
        except Exception:
            continue

        clients = settings.get("clients", [])
        if not isinstance(clients, list):
            continue

        touched_settings = False
        for client in clients:
            if not isinstance(client, dict):
                continue
            client_id = client.get("id") or client.get("uuid")
            email = client.get("email") or ""
            if not client_id:
                continue

            current_subid = str(client.get("subId") or "").strip()

            rows_norm = []
            if "clients" in table_names and "sub_id" in client_cols:
                where = []
                where_params = []
                if "uuid" in client_cols:
                    where.append("uuid = ?")
                    where_params.append(client_id)
                if email:
                    where.append("email = ?")
                    where_params.append(email)
                if where:
                    rows_norm = conn.execute(
                        f"SELECT rowid, sub_id FROM clients WHERE {' OR '.join(where)}",
                        where_params,
                    ).fetchall()

            sub_id = current_subid
            if not sub_id:
                # Adopt existing non-empty normalized clients.sub_id if present;
                # otherwise mint a fresh random token (never exposing client_id).
                for _rid, _ns in rows_norm:
                    if str(_ns or "").strip():
                        sub_id = str(_ns).strip()
                        break
                if not sub_id:
                    sub_id = secrets.token_urlsafe(12)
                client["subId"] = sub_id
                changed_settings += 1
                touched_settings = True

            for rid, norm_sub in rows_norm:
                if not str(norm_sub or "").strip():
                    sets = ["sub_id = ?"]
                    params = [sub_id]
                    if "updated_at" in client_cols:
                        sets.append("updated_at = ?")
                        params.append(now_ms)
                    params.append(rid)
                    conn.execute(
                        f"UPDATE clients SET {', '.join(sets)} WHERE rowid = ?",
                        params,
                    )
                    changed_normalized += 1

        if touched_settings:
            conn.execute(
                "UPDATE inbounds SET settings = ? WHERE id = ?",
                (json.dumps(settings, separators=(",", ":")), inbound_id),
            )

    conn.commit()
    print(f"{changed_settings} {changed_normalized}")
except Exception as exc:
    print(exc, file=sys.stderr)
    sys.exit(1)
finally:
    try:
        conn.close()
    except Exception:
        pass
PYEOF
    ); then
        log_warning "$(t xui_subid_backfill_warn)"
        return 1
    fi

    settings_changed="${result%% *}"
    normalized_changed="${result#* }"
    if [ "${settings_changed:-0}" -gt 0 ] 2>/dev/null || \
       [ "${normalized_changed:-0}" -gt 0 ] 2>/dev/null; then
        log_info "$(tf xui_subid_backfilled "${settings_changed:-0}" "${normalized_changed:-0}")"
    fi
    return 0
}

# ── Subscription server: random port + random path, persisted to config ──
# Why random: panel webPath is already random; sub URL should be at least as
# unguessable, otherwise scanning shows it on a public port and exposes the
# user list.
# Why both port AND path: port collision with the panel is the most common
# install bug; randomizing port avoids it without manual config.
configure_sub_server() {
    local mode="${1:-$(config_get mode "" 2>/dev/null || true)}"
    local _cfg_dom=""
    [ "$mode" = "pro" ] && _cfg_dom=$(config_get domain "" 2>/dev/null || true)
    local domain="${2-${_cfg_dom}}"
    local sub_port="" sub_path="" sub_listen="" sub_updates="12" sub_enable=""
    local _db_subport="" _db_subpath="" _db_sublisten="" _db_subupdates=""
    local _db_suburi="" _db_subenable="" _db_subcert="" _db_subkey=""
    local _db_webcert="" _db_webkey=""

    # S-1 / GC-06: Read live x-ui.db settings FIRST before falling back to config.json,
    # preserving explicit Web UI customizations (subPort, subPath, subListen, subUpdates,
    # subURI, subEnable, custom certs) across Repair / Reinstall / Mode Switch.
    if [ -f "$XUI_DB" ] && command -v sqlite3 >/dev/null 2>&1; then
        _db_subport=$(sqlite3 -init /dev/null -cmd ".timeout 5000" -batch -noheader -list "$XUI_DB" "SELECT value FROM settings WHERE key='subPort';" 2>/dev/null | head -1 | tr -d '[:space:]') || _db_subport=""
        _db_subpath=$(sqlite3 -init /dev/null -cmd ".timeout 5000" -batch -noheader -list "$XUI_DB" "SELECT value FROM settings WHERE key='subPath';" 2>/dev/null | head -1 | tr -d '\r\n') || _db_subpath=""
        _db_sublisten=$(sqlite3 -init /dev/null -cmd ".timeout 5000" -batch -noheader -list "$XUI_DB" "SELECT value FROM settings WHERE key='subListen';" 2>/dev/null | head -1 | tr -d '[:space:]') || _db_sublisten=""
        _db_subupdates=$(sqlite3 -init /dev/null -cmd ".timeout 5000" -batch -noheader -list "$XUI_DB" "SELECT value FROM settings WHERE key='subUpdates';" 2>/dev/null | head -1 | tr -d '[:space:]') || _db_subupdates=""
        _db_suburi=$(sqlite3 -init /dev/null -cmd ".timeout 5000" -batch -noheader -list "$XUI_DB" "SELECT value FROM settings WHERE key='subURI';" 2>/dev/null | head -1 | tr -d '[:space:]') || _db_suburi=""
        _db_subenable=$(sqlite3 -init /dev/null -cmd ".timeout 5000" -batch -noheader -list "$XUI_DB" "SELECT value FROM settings WHERE key='subEnable';" 2>/dev/null | head -1 | tr -d '[:space:]' | tr '[:upper:]' '[:lower:]') || _db_subenable=""
        _db_subcert=$(sqlite3 -init /dev/null -cmd ".timeout 5000" -batch -noheader -list "$XUI_DB" "SELECT value FROM settings WHERE key='subCertFile';" 2>/dev/null | head -1 | tr -d '\r\n') || _db_subcert=""
        _db_subkey=$(sqlite3 -init /dev/null -cmd ".timeout 5000" -batch -noheader -list "$XUI_DB" "SELECT value FROM settings WHERE key='subKeyFile';" 2>/dev/null | head -1 | tr -d '\r\n') || _db_subkey=""
        _db_webcert=$(sqlite3 -init /dev/null -cmd ".timeout 5000" -batch -noheader -list "$XUI_DB" "SELECT value FROM settings WHERE key='webCertFile';" 2>/dev/null | head -1 | tr -d '\r\n') || _db_webcert=""
        _db_webkey=$(sqlite3 -init /dev/null -cmd ".timeout 5000" -batch -noheader -list "$XUI_DB" "SELECT value FROM settings WHERE key='webKeyFile';" 2>/dev/null | head -1 | tr -d '\r\n') || _db_webkey=""
    fi

    sub_listen="$_db_sublisten"
    [ -n "$_db_subupdates" ] && sub_updates="$_db_subupdates"

    # Prefer live x-ui.db subPort if valid; else fall back to config.json; else randomize.
    if [[ "$_db_subport" =~ ^[0-9]+$ ]] && [ "$_db_subport" -ge 1 ] && [ "$_db_subport" -le 65535 ]; then
        sub_port="$_db_subport"
    else
        sub_port=$(config_get sub_port "")
    fi
    if [ -z "$sub_port" ] || ! [[ "$sub_port" =~ ^[0-9]+$ ]]; then
        # Random port 20000-65000, retry up to 8x if collides with panel
        local panel_port=""
        [ -f "$XUI_DB" ] && command -v sqlite3 >/dev/null 2>&1 && {
            panel_port=$(sqlite3 -init /dev/null -cmd ".timeout 5000" -batch -noheader -list "$XUI_DB" "SELECT value FROM settings WHERE key='webPort';" 2>/dev/null | head -1 | tr -d '[:space:]') || panel_port=""
        }
        local try
        for try in 1 2 3 4 5 6 7 8; do
            sub_port=$(random_port 20000 65000)
            [ "$sub_port" != "$panel_port" ] && [ "$sub_port" != "443" ] && [ "$sub_port" != "62789" ] \
                && [ -z "$(check_port "$sub_port")" ] && break
        done
    fi
    config_set "sub_port" "$sub_port"

    # Prefer live x-ui.db subPath (ignoring generic empty "/" or unconfigured "/sub/" when config has none);
    # else fall back to config.json; else randomize 16-char path.
    local _cfg_subpath
    _cfg_subpath=$(config_get sub_path "")
    if [ -n "$_db_subpath" ] && [ "$_db_subpath" != "/" ] \
       && { [ "$_db_subpath" != "/sub/" ] || [ -n "$_cfg_subpath" ]; }; then
        [[ "$_db_subpath" != /* ]] && _db_subpath="/${_db_subpath}"
        [[ "$_db_subpath" != */ ]] && _db_subpath="${_db_subpath}/"
        sub_path="$_db_subpath"
    elif [ -n "$_cfg_subpath" ]; then
        sub_path="$_cfg_subpath"
    else
        # Random 16-char path, leading + trailing slash
        sub_path="/$(random_string 16)/"
    fi
    config_set "sub_path" "$sub_path"

    local sub_cert=""
    local sub_key=""
    if [ "$mode" = "pro" ] && [ -n "$domain" ]; then
        sub_cert="/etc/letsencrypt/live/${domain}/fullchain.pem"
        sub_key="/etc/letsencrypt/live/${domain}/privkey.pem"
        if [ ! -f "$sub_cert" ] || [ ! -f "$sub_key" ]; then
            sub_cert=""
            sub_key=""
        fi
    fi
    # Key-install Lite contract v1 (K11.1) checks ki_listening "$KI_SUB_PORT";
    # reuse the panel's IP TLS cert/key so Kaskad's sub port listens over HTTPS, never plain HTTP.
    if [ -z "$sub_cert" ] && [ "${KI_ACTIVE:-0}" = "1" ] && [ "$mode" = "lite" ] \
       && [ -n "$_db_webcert" ] && [ -n "$_db_webkey" ] && [ -f "$_db_webcert" ] && [ -f "$_db_webkey" ]; then
        sub_cert="$_db_webcert"
        sub_key="$_db_webkey"
    fi
    # Preserve a valid pre-existing custom subCertFile/subKeyFile on disk (except stale Pro LE certs when switching to Lite)
    if [ -z "$sub_cert" ] && [ -n "$_db_subcert" ] && [ -n "$_db_subkey" ] \
       && [ -f "$_db_subcert" ] && [ -f "$_db_subkey" ]; then
        case "$mode:$_db_subcert" in
            lite:/etc/letsencrypt/live/*) ;;
            *) sub_cert="$_db_subcert"; sub_key="$_db_subkey" ;;
        esac
    fi

    # KD-B2 & S-1: Never enable an unencrypted plain-HTTP subscription server on *:<subPort>
    # when no TLS cert/key and no custom subURI are configured; also preserve explicit
    # Web UI subEnable='false' unless GOVLESS_SUB_FORCE_ENABLE=1 (e.g. Lite -> Pro switch).
    if [ "$_db_subenable" = "false" ] && [ "${GOVLESS_SUB_FORCE_ENABLE:-0}" != "1" ]; then
        sub_enable="false"
    elif [ -n "$sub_cert" ] && [ -n "$sub_key" ]; then
        sub_enable="true"
    elif [ -n "$_db_suburi" ]; then
        sub_enable="true"
    else
        sub_enable="false"
    fi

    # SQL-quote escape for single quotes (N-5)
    local _sql_path="${sub_path//\'/\'\'}"
    local _sql_listen="${sub_listen//\'/\'\'}"
    local _sql_updates="${sub_updates//\'/\'\'}"
    local _sql_cert="${sub_cert//\'/\'\'}"
    local _sql_key="${sub_key//\'/\'\'}"

    # Write to x-ui.db settings (subEnable, subPort, subPath, subListen).
    # NOTE: x-ui's `settings` table has no UNIQUE key on `key`, so INSERT OR
    # REPLACE APPENDS duplicate rows instead of updating. Delete these keys
    # first, then insert exactly one row each (preserving subURI/subDomain).
    if ! sqlite3 -init /dev/null -batch "$XUI_DB" >/dev/null <<SQL
PRAGMA busy_timeout = 5000;
BEGIN IMMEDIATE;
DELETE FROM settings WHERE key IN ('subEnable','subPort','subPath','subListen','subCertFile','subKeyFile','subUpdates');
INSERT INTO settings(key, value) VALUES
  ('subEnable', '${sub_enable}'),
  ('subPort', '${sub_port}'),
  ('subPath', '${_sql_path}'),
  ('subListen', '${_sql_listen}'),
  ('subCertFile', '${_sql_cert}'),
  ('subKeyFile',  '${_sql_key}'),
  ('subUpdates', '${_sql_updates}');
COMMIT;
SQL
    then
        log_warning "$(t xui_subsrv_save_warn)"
        return 1
    fi
    ensure_client_subids || true
    reconcile_ufw_ports 2>/dev/null || true
    refresh_go_ports_registry 2>/dev/null || true

    log_info "$(tf xui_subsrv_info "$sub_port" "${sub_path%/}")"
    return 0
}


# ── Backup goVLESS state (atomic, WAL-safe) ─────────────────────────────
# Common bug: tar czf x-ui.db without WAL checkpoint captures only the
# 4096-byte stub header (writes live in x-ui.db-wal). Restoring such a
# backup silently gives an empty DB.
#
# This function:
#  1. WAL-checkpoint TRUNCATE on both x-ui.db and state.db so all pending
#     writes flush to the main DB file.
#  2. Tar's the *.db, *.db-wal, *.db-shm together so even if checkpoint
#     missed pages, recovery is possible.
#  3. Includes config.json, bot.env, /root/.govless_credentials.
#
# ── Exclusive lock for backup_govless / restore_govless (R2-04) ────────
_backup_lock() {
    local _lck="${GOVLESS_BACKUP_LOCK:-/run/lock/govless-backup.lock}"
    if ! mkdir -p "$(dirname "$_lck")" 2>/dev/null || ! { : >>"$_lck"; } 2>/dev/null; then
        _lck="${TMPDIR:-/tmp}/govless-backup.lock"
    fi
    { exec 8>>"$_lck"; } 2>/dev/null || return 0
    if command -v flock >/dev/null 2>&1; then
        if ! flock -w 120 8; then
            { exec 8>&-; } 2>/dev/null || true
            log_error "Timed out waiting for backup lock ($_lck)"
            return 1
        fi
    elif command -v python3 >/dev/null 2>&1; then
        if ! python3 -c '
import fcntl, sys, time
deadline = time.monotonic() + 120.0
while True:
    try:
        fcntl.flock(8, fcntl.LOCK_EX | fcntl.LOCK_NB)
        sys.exit(0)
    except BlockingIOError:
        if time.monotonic() >= deadline:
            sys.exit(1)
        time.sleep(0.05)
' 2>/dev/null; then
            { exec 8>&-; } 2>/dev/null || true
            log_error "Timed out waiting for backup lock ($_lck)"
            return 1
        fi
    fi
    return 0
}

_backup_unlock() {
    { exec 8>&-; } 2>/dev/null || true
}

# Validate a goVLESS .tgz archive manifest (strict allowlist, no symlinks,
# hardlinks, devices/FIFOs, or '..' traversal), unpack to a staging dir with
# --no-same-owner --no-same-permissions, and verify SQLite PRAGMA quick_check +
# config.json syntax BEFORE stopping services or touching live files (R2-02).
_validate_and_stage_backup_tgz() {
    local archive="$1"
    local stage_dir="$2"
    [ -f "$archive" ] && [ ! -L "$archive" ] && [ -d "$stage_dir" ] || return 1

    python3 - "$archive" "${XUI_DB:-/etc/x-ui/x-ui.db}" "${GOVLESS_STATE_DB:-}" "${GOVLESS_CONFIG:-/opt/govless/config.json}" "${CREDENTIALS_FILE:-/root/.govless_credentials}" "${GOVLESS_DIR:-}" "${GOVLESS_BOT_LANGS_FILE:-}" <<'PYEOF' 2>/dev/null || return 1
import os
import re
import sys
import tarfile

archive, xui_db, custom_state_db, cfg_path, creds_path, govless_dir, bot_langs_file = sys.argv[1:8]

allowed_files = {
    "etc/x-ui/x-ui.db",
    "etc/x-ui/x-ui.db-wal",
    "etc/x-ui/x-ui.db-shm",
    "var/lib/govless/state.db",
    "var/lib/govless/state.db-wal",
    "var/lib/govless/state.db-shm",
    "var/lib/govless/bot_langs.json",
    "opt/govless/state.db",
    "opt/govless/state.db-wal",
    "opt/govless/state.db-shm",
    "opt/govless/config.json",
    "opt/govless/.language",
    "etc/govless/bot.env",
    "etc/govless/tunnel.url",
    "etc/govless/panel.access",
    "etc/govless/notify.prefs.json",
    "etc/govless/egress/upstream.txt",
    "etc/govless/egress/.override",
    "root/.govless_credentials",
}
_NOTIFY_RE = re.compile(r"^etc/govless/notify\.[A-Za-z0-9_.-]+\.json$")
core_files = {
    "etc/x-ui/x-ui.db",
    "var/lib/govless/state.db",
    "opt/govless/state.db",
    "opt/govless/config.json",
}

def _add_custom(raw_p, is_db=False, is_core=False):
    if not raw_p:
        return
    parts = [p for p in raw_p.split("/") if p not in ("", ".")]
    if not parts or ".." in parts:
        return
    rel = "/".join(parts)
    allowed_files.add(rel)
    if is_core:
        core_files.add(rel)
    if is_db:
        allowed_files.add(rel + "-wal")
        allowed_files.add(rel + "-shm")

_add_custom(xui_db, is_db=True, is_core=True)
_add_custom(custom_state_db, is_db=True, is_core=True)
_add_custom(cfg_path, is_db=False, is_core=True)
_add_custom(creds_path, is_db=False, is_core=False)
if cfg_path and os.path.dirname(cfg_path):
    _add_custom(os.path.join(os.path.dirname(cfg_path), ".language"), is_db=False, is_core=False)
if govless_dir:
    _add_custom(os.path.join(govless_dir, ".language"), is_db=False, is_core=False)
if custom_state_db and os.path.dirname(custom_state_db):
    _add_custom(os.path.join(os.path.dirname(custom_state_db), "bot_langs.json"), is_db=False, is_core=False)
if bot_langs_file:
    _add_custom(bot_langs_file, is_db=False, is_core=False)

allowed_dirs = {""}
for af in list(allowed_files):
    segs = af.split("/")
    for i in range(1, len(segs)):
        allowed_dirs.add("/".join(segs[:i]))

seen_core = False
try:
    with tarfile.open(archive, "r:gz") as tf:
        members = tf.getmembers()
        if not members:
            sys.exit(1)
        for m in members:
            raw = m.name
            if not raw or "\x00" in raw or "\\" in raw:
                sys.exit(1)
            raw_parts = raw.split("/")
            if ".." in raw_parts:
                sys.exit(1)
            if m.issym() or m.islnk() or m.ischr() or m.isblk() or m.isfifo() or m.isdev():
                sys.exit(1)
            if not (m.isfile() or m.isdir()):
                sys.exit(1)
            parts = [p for p in raw_parts if p not in ("", ".")]
            norm = "/".join(parts)
            if m.isdir():
                if norm not in allowed_dirs:
                    sys.exit(1)
            else:
                if norm not in allowed_files and not _NOTIFY_RE.match(norm):
                    sys.exit(1)
                if norm in core_files:
                    seen_core = True
except Exception:
    sys.exit(1)

if not seen_core:
    sys.exit(1)
PYEOF

    tar xzf "$archive" --no-same-owner --no-same-permissions -C "$stage_dir" >/dev/null 2>&1 || return 1
    if [ -n "$(find "$stage_dir" \( -type l -o -type b -o -type c -o -type p -o -type s \) -print -quit 2>/dev/null)" ]; then
        return 1
    fi

    python3 - "$stage_dir" "${XUI_DB:-/etc/x-ui/x-ui.db}" "${GOVLESS_STATE_DB:-}" "${GOVLESS_CONFIG:-/opt/govless/config.json}" "${GOVLESS_BOT_LANGS_FILE:-}" <<'PYEOF' 2>/dev/null || return 1
import json
import os
import sqlite3
import sys

stage_dir, xui_db, custom_state_db, cfg_path, bot_langs_file = sys.argv[1:6]

def _rel(p):
    return "/".join(x for x in (p or "").split("/") if x not in ("", "."))

xui_rels = {"etc/x-ui/x-ui.db"}
if _rel(xui_db):
    xui_rels.add(_rel(xui_db))

db_rels = set(xui_rels) | {"var/lib/govless/state.db", "opt/govless/state.db"}
if _rel(custom_state_db):
    db_rels.add(_rel(custom_state_db))

cfg_rels = {"opt/govless/config.json", "var/lib/govless/bot_langs.json"}
if _rel(cfg_path):
    cfg_rels.add(_rel(cfg_path))
if _rel(bot_langs_file):
    cfg_rels.add(_rel(bot_langs_file))
if custom_state_db and os.path.dirname(custom_state_db):
    cfg_rels.add(_rel(os.path.join(os.path.dirname(custom_state_db), "bot_langs.json")))

for rel in db_rels:
    p = os.path.join(stage_dir, rel)
    if not os.path.exists(p):
        continue
    if not os.path.isfile(p) or os.path.islink(p) or os.path.getsize(p) < 100:
        sys.exit(1)
    with open(p, "rb") as fh:
        if fh.read(16) != b"SQLite format 3\x00":
            sys.exit(1)
    conn = sqlite3.connect(p, timeout=5)
    try:
        qc = conn.execute("PRAGMA quick_check").fetchall()
        tables = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()]
    finally:
        conn.close()
    if qc != [("ok",)]:
        sys.exit(1)
    if rel in xui_rels and not tables:
        sys.exit(1)

for crel in cfg_rels:
    cp = os.path.join(stage_dir, crel)
    if not os.path.exists(cp):
        continue
    if not os.path.isfile(cp) or os.path.islink(cp):
        sys.exit(1)
    with open(cp, "r", encoding="utf-8") as fh:
        data = json.load(fh)
    if not isinstance(data, dict):
        sys.exit(1)
PYEOF
    return 0
}

# ── Internal cleanup & signal-trap helpers for backup_govless (R6-REV-01) ──
_GV_BACKUP_STAGE_DIR=""
_GV_BACKUP_TMP_FILE=""
_GV_BACKUP_OUT_FILE=""
_GV_BACKUP_CHILD_PID=""
_GV_BACKUP_PRE_BG_PID=""
_GV_BACKUP_SPAWNING_CHILD=0
_GV_BACKUP_PREV_INT_TRAP=""
_GV_BACKUP_PREV_TERM_TRAP=""

_backup_restore_traps() {
    if [ -n "${_GV_BACKUP_PREV_INT_TRAP:-}" ]; then
        eval "$_GV_BACKUP_PREV_INT_TRAP"
    else
        trap - INT
    fi
    if [ -n "${_GV_BACKUP_PREV_TERM_TRAP:-}" ]; then
        eval "$_GV_BACKUP_PREV_TERM_TRAP"
    else
        trap - TERM
    fi
    _GV_BACKUP_PREV_INT_TRAP=""
    _GV_BACKUP_PREV_TERM_TRAP=""
}

_backup_finish() {
    _GV_BACKUP_STAGE_DIR=""
    _GV_BACKUP_TMP_FILE=""
    _GV_BACKUP_OUT_FILE=""
    _GV_BACKUP_CHILD_PID=""
    _GV_BACKUP_PRE_BG_PID=""
    _GV_BACKUP_SPAWNING_CHILD=0
    _backup_restore_traps
    _backup_unlock
}

_backup_abort_sig() {
    local _sig="$1"
    local _cpid="${_GV_BACKUP_CHILD_PID:-}"
    if [ -z "$_cpid" ] && [ "${_GV_BACKUP_SPAWNING_CHILD:-0}" = "1" ] \
       && [ -n "${!:-}" ] && [ "${!:-}" != "${_GV_BACKUP_PRE_BG_PID:-}" ]; then
        _cpid="$!"
    fi
    if [ -n "$_cpid" ]; then
        kill -TERM "$_cpid" 2>/dev/null || true
        wait "$_cpid" 2>/dev/null || true
    fi
    [ -n "${_GV_BACKUP_STAGE_DIR:-}" ] && rm -rf "$_GV_BACKUP_STAGE_DIR" 2>/dev/null || true
    [ -n "${_GV_BACKUP_TMP_FILE:-}" ] && rm -f "$_GV_BACKUP_TMP_FILE" 2>/dev/null || true
    if [ -n "${_GV_BACKUP_OUT_FILE:-}" ] && [ ! -s "$_GV_BACKUP_OUT_FILE" ]; then
        rm -f "$_GV_BACKUP_OUT_FILE" 2>/dev/null || true
    fi
    _backup_finish
    kill -s "$_sig" "$$" 2>/dev/null || exit 130
}

# Usage: backup_govless [output_dir]    (default: /root/govless-backups)
# Output: /root/govless-backups/govless-YYYYMMDDTHHMMSSZ[-N].tgz
backup_govless() {
    local out_dir="${1:-${GOVLESS_TGZ_BACKUP_DIR:-/root/govless-backups}}"
    mkdir -p "$out_dir" || { log_error "$(tf xui_backup_mkdir_fail "$out_dir")"; return 1; }

    _backup_lock || return 1

    _GV_BACKUP_PREV_INT_TRAP=$(trap -p INT 2>/dev/null || true)
    _GV_BACKUP_PREV_TERM_TRAP=$(trap -p TERM 2>/dev/null || true)
    _GV_BACKUP_STAGE_DIR=""
    _GV_BACKUP_TMP_FILE=""
    _GV_BACKUP_OUT_FILE=""
    _GV_BACKUP_CHILD_PID=""
    _GV_BACKUP_PRE_BG_PID=""
    _GV_BACKUP_SPAWNING_CHILD=0
    trap '_backup_abort_sig INT' INT
    trap '_backup_abort_sig TERM' TERM

    local ts out_file="" cand _n=1
    ts=$(date -u +%Y%m%dT%H%M%SZ)
    while [ "$_n" -le 1000 ]; do
        if [ "$_n" -eq 1 ]; then
            cand="${out_dir}/govless-${ts}.tgz"
        else
            cand="${out_dir}/govless-${ts}-${_n}.tgz"
        fi
        if [ ! -e "$cand" ] && [ ! -L "$cand" ]; then
            # R7-D-01 / R7-XE-02: register _GV_BACKUP_OUT_FILE before creating $cand
            # so INT/TERM traps never leak a 0-byte placeholder archive.
            _GV_BACKUP_OUT_FILE="$cand"
            if ( set -C; umask 077; : > "$cand" ) 2>/dev/null; then
                out_file="$cand"
                break
            fi
            _GV_BACKUP_OUT_FILE=""
        fi
        _n=$((_n + 1))
    done
    if [ -z "$out_file" ]; then
        _GV_BACKUP_OUT_FILE=""
        log_error "$(t xui_tar_fail)"
        _backup_finish
        return 1
    fi

    log_step "$(tf xui_backup_creating "$out_file")"

    # R6-D-03: Stage an immutable 0700 snapshot tree before tarring so concurrent
    # SQLite writes never fail GNU tar ("file changed as we read it") and every
    # archived DB is a 100% consistent, self-contained SQLite online backup.
    # R7-D-01 / R7-XE-02: assign directly to _GV_BACKUP_STAGE_DIR with umask 077
    # (no post-mktemp chmod fork before registration) to close the INT/TERM race.
    local _stage_parent stage_dir=""
    _stage_parent=$(_gv_runtime_dir 2>/dev/null || printf '%s' "${TMPDIR:-/tmp}")
    _GV_BACKUP_STAGE_DIR=$(umask 077 && mktemp -d "${_stage_parent}/govless_backup_stage.XXXXXX" 2>/dev/null) || {
        _GV_BACKUP_STAGE_DIR=""
        rm -f "$out_file" 2>/dev/null || true
        log_error "$(t xui_tar_fail)"
        _backup_finish
        return 1
    }
    stage_dir="$_GV_BACKUP_STAGE_DIR"

    local _cfg_p="${GOVLESS_CONFIG:-/opt/govless/config.json}"
    local _cred_p="${CREDENTIALS_FILE:-/root/.govless_credentials}"
    local _lang_p="${GOVLESS_DIR:-$(dirname "$_cfg_p")}/.language"
    local _bot_langs_p="${GOVLESS_BOT_LANGS_FILE:-/var/lib/govless/bot_langs.json}"
    local -a db_candidates=()
    [ -n "${XUI_DB:-}" ] && db_candidates+=("$XUI_DB")
    db_candidates+=("/var/lib/govless/state.db" "/opt/govless/state.db")
    [ -n "${GOVLESS_STATE_DB:-}" ] && db_candidates+=("$GOVLESS_STATE_DB")

    local -a static_candidates=(
        "$_cfg_p"
        "$_lang_p"
        "/opt/govless/.language"
        "$_bot_langs_p"
        "/var/lib/govless/bot_langs.json"
        "/etc/govless/bot.env"
        "/etc/govless/tunnel.url"
        "/etc/govless/panel.access"
        "/etc/govless/egress/upstream.txt"
        "/etc/govless/egress/.override"
    )
    local _nf
    for _nf in /etc/govless/notify.*.json; do
        [ -e "$_nf" ] || continue
        static_candidates+=("$_nf")
    done
    static_candidates+=("$_cred_p")

    local -a rel_members=()
    if command -v python3 >/dev/null 2>&1; then
        local _stage_rc=0 _manifest_file="${stage_dir}/.manifest"
        _GV_BACKUP_PRE_BG_PID="${!:-}"
        _GV_BACKUP_SPAWNING_CHILD=1
        python3 - "$stage_dir" "${#db_candidates[@]}" "${db_candidates[@]}" "${static_candidates[@]}" >"$_manifest_file" <<'PYEOF' &
import math
import os
import sqlite3
import stat
import sys
import time

stage_dir = sys.argv[1]
n_db = int(sys.argv[2])
db_paths = sys.argv[3 : 3 + n_db]
static_paths = sys.argv[3 + n_db :]

O_NOFOLLOW = getattr(os, "O_NOFOLLOW", 0)
O_NONBLOCK = getattr(os, "O_NONBLOCK", 0)
SQLITE_DONE = getattr(sqlite3, "SQLITE_DONE", 101)

try:
    _raw_to = float(os.environ.get("GOVLESS_SQLITE_BACKUP_TIMEOUT", "15"))
except (TypeError, ValueError):
    _raw_to = 15.0
if not math.isfinite(_raw_to) or _raw_to <= 0:
    _raw_to = 15.0
BACKUP_TIMEOUT = max(0.5, min(300.0, _raw_to))


def _norm_rel(path):
    parts = [p for p in (path or "").split("/") if p not in ("", ".")]
    if not parts or ".." in parts:
        return ""
    return "/".join(parts)


def _is_safe_regular(path):
    if not path:
        return False
    try:
        lst = os.lstat(path)
    except OSError:
        return False
    return stat.S_ISREG(lst.st_mode)


def _sidecars_safe(db_path):
    for suf in ("-wal", "-shm", "-journal"):
        sp = db_path + suf
        try:
            st = os.lstat(sp)
        except FileNotFoundError:
            continue
        except OSError:
            return False
        if not stat.S_ISREG(st.st_mode):
            return False
    return True


def _copy_reg_nofollow(src, dst):
    flags = os.O_RDONLY | O_NOFOLLOW | O_NONBLOCK
    try:
        sfd = os.open(src, flags)
    except OSError:
        return False
    try:
        st = os.fstat(sfd)
        if not stat.S_ISREG(st.st_mode):
            return False
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        dfd = os.open(dst, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | O_NOFOLLOW, 0o600)
        try:
            with os.fdopen(sfd, "rb", closefd=False) as sf, os.fdopen(dfd, "wb", closefd=False) as df:
                while True:
                    chunk = sf.read(65536)
                    if not chunk:
                        break
                    df.write(chunk)
                df.flush()
            os.fchmod(dfd, 0o600)
        finally:
            os.close(dfd)
        return True
    except OSError:
        return False
    finally:
        try:
            os.close(sfd)
        except OSError:
            pass


def _snapshot_sqlite(src, dst):
    flags = os.O_RDONLY | O_NOFOLLOW | O_NONBLOCK
    try:
        sfd = os.open(src, flags)
    except OSError:
        return False
    try:
        st = os.fstat(sfd)
        if not stat.S_ISREG(st.st_mode):
            return False
        group_writable = bool(st.st_mode & 0o020)
    finally:
        try:
            os.close(sfd)
        except OSError:
            pass

    if not _sidecars_safe(src):
        # Adversarial symlink/FIFO sidecar next to DB: never open via SQLite
        # (could hang on FIFO or follow symlink); safely copy only the regular DB file.
        return _copy_reg_nofollow(src, dst)

    os.makedirs(os.path.dirname(dst), exist_ok=True)
    src_conn = None
    dst_conn = None
    old_umask = os.umask(0o007) if group_writable else None
    try:
        conn_timeout = min(5.0, BACKUP_TIMEOUT)
        busy_ms = max(200, min(1000, int(BACKUP_TIMEOUT * 500)))
        src_conn = sqlite3.connect(src, timeout=conn_timeout)
        src_conn.execute(f"PRAGMA busy_timeout = {busy_ms}")
        dst_conn = sqlite3.connect(dst, timeout=conn_timeout)
        deadline = time.monotonic() + BACKUP_TIMEOUT

        def _check_deadline(status, remaining, total):
            if status != SQLITE_DONE and time.monotonic() > deadline:
                raise sqlite3.OperationalError(
                    f"backup busy timeout exceeded ({BACKUP_TIMEOUT:.1f}s)"
                )

        src_conn.backup(dst_conn, pages=-1, progress=_check_deadline, sleep=0.05)
        dst_conn.commit()
    finally:
        if dst_conn is not None:
            try:
                dst_conn.close()
            except Exception:
                pass
        if src_conn is not None:
            try:
                src_conn.close()
            except Exception:
                pass
        if old_umask is not None:
            os.umask(old_umask)
    try:
        os.chmod(dst, 0o600)
    except OSError:
        pass
    for suf in ("-wal", "-shm", "-journal"):
        try:
            os.unlink(dst + suf)
        except OSError:
            pass
    return True


seen = set()
staged = []

for dbp in db_paths:
    if not dbp or not _is_safe_regular(dbp):
        continue
    rel = _norm_rel(dbp)
    if not rel or rel in seen:
        continue
    dst = os.path.join(stage_dir, rel)
    try:
        ok = _snapshot_sqlite(dbp, dst)
    except Exception as exc:
        print(f"sqlite backup failed for {dbp}: {exc}", file=sys.stderr)
        sys.exit(2)
    if ok:
        seen.add(rel)
        staged.append(rel)

for sp in static_paths:
    if not sp or not _is_safe_regular(sp):
        continue
    rel = _norm_rel(sp)
    if not rel or rel in seen:
        continue
    dst = os.path.join(stage_dir, rel)
    if _copy_reg_nofollow(sp, dst):
        seen.add(rel)
        staged.append(rel)

for rel in staged:
    print(rel)
PYEOF
        _GV_BACKUP_CHILD_PID=$!
        _GV_BACKUP_SPAWNING_CHILD=0
        wait "$_GV_BACKUP_CHILD_PID" || _stage_rc=$?
        _GV_BACKUP_CHILD_PID=""
        if [ "$_stage_rc" -ne 0 ]; then
            rm -rf "$stage_dir" 2>/dev/null || true
            rm -f "$out_file" 2>/dev/null || true
            log_error "$(t xui_tar_fail)"
            _backup_finish
            return 1
        fi
        local _ml
        while IFS= read -r _ml; do
            [ -n "$_ml" ] && rel_members+=("$_ml")
        done < "$_manifest_file"
        rm -f "$_manifest_file" 2>/dev/null || true
    else
        # Fallback when python3 is absent: sqlite3 .timeout 5000 / .backup into stage_dir
        local _seen_list=":" _p _rel _dst _dst_esc
        for _p in "${db_candidates[@]}"; do
            [ -n "$_p" ] && [ -f "$_p" ] && [ ! -L "$_p" ] && [ ! -p "$_p" ] || continue
            _rel="${_p#/}"
            case "$_seen_list" in *":${_rel}:"*) continue ;; esac
            _dst="${stage_dir}/${_rel}"
            mkdir -p "$(dirname "$_dst")" 2>/dev/null || continue
            if [ ! -L "${_p}-wal" ] && [ ! -p "${_p}-wal" ] \
               && [ ! -L "${_p}-shm" ] && [ ! -p "${_p}-shm" ] \
               && [ ! -L "${_p}-journal" ] && [ ! -p "${_p}-journal" ] \
               && command -v sqlite3 >/dev/null 2>&1; then
                _dst_esc="${_dst//\'/\'\'}"
                if ! sqlite3 -init /dev/null -batch "$_p" ".timeout 5000" ".backup '${_dst_esc}'" >/dev/null 2>&1; then
                    rm -rf "$stage_dir" 2>/dev/null || true
                    rm -f "$out_file" 2>/dev/null || true
                    log_error "$(t xui_tar_fail)"
                    _backup_finish
                    return 1
                fi
            else
                cp -f "$_p" "$_dst" 2>/dev/null || continue
            fi
            chmod 600 "$_dst" 2>/dev/null || true
            rm -f "${_dst}-wal" "${_dst}-shm" "${_dst}-journal" 2>/dev/null || true
            _seen_list="${_seen_list}${_rel}:"
            rel_members+=("$_rel")
        done
        for _p in "${static_candidates[@]}"; do
            [ -n "$_p" ] && [ -f "$_p" ] && [ ! -L "$_p" ] && [ ! -p "$_p" ] || continue
            _rel="${_p#/}"
            case "$_seen_list" in *":${_rel}:"*) continue ;; esac
            _dst="${stage_dir}/${_rel}"
            mkdir -p "$(dirname "$_dst")" 2>/dev/null || continue
            cp -f "$_p" "$_dst" 2>/dev/null || continue
            chmod 600 "$_dst" 2>/dev/null || true
            _seen_list="${_seen_list}${_rel}:"
            rel_members+=("$_rel")
        done
    fi

    if [ ${#rel_members[@]} -eq 0 ]; then
        rm -rf "$stage_dir" 2>/dev/null || true
        rm -f "$out_file" 2>/dev/null || true
        log_error "$(t xui_backup_nothing)"
        _backup_finish
        return 1
    fi

    local tmp_file=""
    # R7-D-01 / R7-XE-02: assign directly to _GV_BACKUP_TMP_FILE with umask 077
    # (no external chmod fork before trap registration; trailing XXXXXX is BSD+GNU portable).
    _GV_BACKUP_TMP_FILE=$(umask 077 && mktemp "${out_dir}/.govless-${ts}.tgz.tmp.XXXXXX" 2>/dev/null) || {
        _GV_BACKUP_TMP_FILE=""
        rm -rf "$stage_dir" 2>/dev/null || true
        rm -f "$out_file" 2>/dev/null || true
        log_error "$(t xui_tar_fail)"
        _backup_finish
        return 1
    }
    tmp_file="$_GV_BACKUP_TMP_FILE"

    if COPYFILE_DISABLE=1 tar czf "$tmp_file" -C "$stage_dir" "${rel_members[@]}" 2>/dev/null && _gv_atomic_replace "$tmp_file" "$out_file"; then
        _GV_BACKUP_TMP_FILE=""
        rm -rf "$stage_dir" 2>/dev/null || true
        _GV_BACKUP_STAGE_DIR=""
        chmod 600 "$out_file" 2>/dev/null || true
        local size
        size=$(du -h "$out_file" | cut -f1)
        log_success "$(tf xui_backup_ok "$out_file" "$size" "${#rel_members[@]}")"
        printf 'BACKUP_FILE=%s\n' "$out_file"
        # Show what's inside for confidence
        log_dim "  Contents:"
        tar tzf "$out_file" | sed 's/^/    /'
        _backup_finish
        return 0
    else
        log_error "$(t xui_tar_fail)"
        rm -rf "$stage_dir" 2>/dev/null || true
        rm -f "$tmp_file" "$out_file" 2>/dev/null || true
        _backup_finish
        return 1
    fi
}

# ── Restore from backup_govless tgz ─────────────────────────────────────
# Usage: restore_govless <backup.tgz>
# Validates archive + staged DBs/JSON → stops services → snapshots rollback →
# installs staged files → restores perms & reconciles mode services → verifies x-ui boots.
restore_govless() {
    local backup="${1:-}"
    [ -z "$backup" ] && { log_error "$(t xui_restore_usage)"; return 1; }
    if [ -L "$backup" ] || [ ! -f "$backup" ]; then
        log_error "$(tf xui_restore_no_file "$backup")"
        return 1
    fi

    _backup_lock || return 1
    log_step "$(tf xui_restoring "$backup")"

    # 1. Validate archive allowlist, unpack into staging with --no-same-owner
    #    --no-same-permissions, and check SQLite quick_check + config.json syntax
    #    BEFORE stopping services or deleting live WAL files (R2-02).
    local _stage=""
    _stage=$(mktemp -d "${TMPDIR:-/tmp}/govless_restore_stage.XXXXXX" 2>/dev/null) || {
        log_error "$(t xui_restore_tar_fail)"
        _backup_unlock
        return 1
    }
    chmod 700 "$_stage" 2>/dev/null || true
    if ! _validate_and_stage_backup_tgz "$backup" "$_stage"; then
        rm -rf "$_stage" 2>/dev/null || true
        log_error "$(t xui_restore_corrupt)"
        _backup_unlock
        return 1
    fi

    # Fail fast with a clear diagnostic if 3X-UI panel was removed (e.g. via 3->6->2)
    # instead of misreporting a valid backup archive as corrupt (R4-L11).
    if [ "${GOVLESS_DEFER_XUI_RESTART:-0}" != "1" ] && ! systemctl cat "$XUI_SERVICE" >/dev/null 2>&1; then
        rm -rf "$_stage" 2>/dev/null || true
        log_error "$(t xui_restore_panel_missing)"
        _backup_unlock
        return 1
    fi

    local _rroot="${GOVLESS_RESTORE_ROOT:-/}"
    _rpath() {
        local p="${1#/}"
        if [ "$_rroot" = "/" ] || [[ "/$p" == "${_rroot%/}/"* ]]; then
            printf '/%s' "$p"
        else
            printf '%s/%s' "${_rroot%/}" "$p"
        fi
    }

    local _xui_db_p="$XUI_DB"
    [ "$_rroot" != "/" ] && _xui_db_p="$(_rpath "$XUI_DB")"
    local _var_dir="$(_rpath "/var/lib/govless")"
    local _opt_dir="$(_rpath "/opt/govless")"
    local _etc_dir="$(_rpath "/etc/govless")"
    local _cfg_p="${GOVLESS_CONFIG:-/opt/govless/config.json}"
    [ "$_rroot" != "/" ] && _cfg_p="$(_rpath "$_cfg_p")"
    local _cred_p="${CREDENTIALS_FILE:-/root/.govless_credentials}"
    [ "$_rroot" != "/" ] && _cred_p="$(_rpath "$_cred_p")"
    local _xui_etc_dir="$(dirname "$_xui_db_p")"

    # 2. Stop services (when invoked via govlessctl backup.restore, the daemon
    # already closed state.db/XuiClient and sits in govlessctl.service's cgroup —
    # stopping govlessctl here would SIGTERM/SIGKILL our own restore process!)
    _restore_stop_services() {
        if [ "${GOVLESS_FROM_DAEMON:-0}" = "1" ]; then
            systemctl stop govless-bot 2>/dev/null || true
        else
            systemctl stop govless-bot govlessctl 2>/dev/null || true
        fi
        if [ "${GOVLESS_DEFER_XUI_RESTART:-0}" != "1" ]; then
            systemctl stop "$XUI_SERVICE" 2>/dev/null || true
        fi
    }

    _restore_restart_services() {
        if [ "${GOVLESS_DEFER_XUI_RESTART:-0}" = "1" ]; then
            GOVLESS_XUI_RESTART_DEFERRED=1
            [ -n "${GOVLESS_DEFER_RESTART_MARKER:-}" ] && : > "$GOVLESS_DEFER_RESTART_MARKER" 2>/dev/null || true
        else
            systemctl reset-failed "$XUI_SERVICE" govlessctl govless-bot 2>/dev/null || true
            systemctl restart "$XUI_SERVICE" 2>/dev/null || true
            sleep 2
        fi
        if [ "${GOVLESS_FROM_DAEMON:-0}" != "1" ]; then
            systemctl cat govlessctl.service >/dev/null 2>&1 && systemctl start govlessctl 2>/dev/null || true
        fi
        if systemctl cat govless-bot.service >/dev/null 2>&1 && grep -qE '^BOT_TOKEN=[^[:space:]]+' "${_etc_dir}/bot.env" 2>/dev/null; then
            systemctl start govless-bot 2>/dev/null || true
        fi
    }

    _restore_apply_perms() {
        # Apply ownership/modes strictly via O_NOFOLLOW + fchown/fchmod (U26-SEC-01 / U26-SEC-02)
        # so root never follows attacker-planted symlinks inside /var/lib/govless, and keep
        # /var/lib/govless at 0750 (matching install_govless_user.sh) instead of 0770.
        if command -v python3 >/dev/null 2>&1; then
            local -a _nf_files=()
            local _rnf
            for _rnf in "${_etc_dir}"/notify.*.json; do
                [ -e "$_rnf" ] || continue
                _nf_files+=("$_rnf")
            done
            local _bot_env_p="${_etc_dir}/bot.env"
            [ "$_rroot" = "/" ] && [ -e /etc/govless/bot.env ] && _bot_env_p="/etc/govless/bot.env"
            local _blangs_p="${_var_dir}/bot_langs.json"
            if [ -n "${GOVLESS_BOT_LANGS_FILE:-}" ]; then
                _blangs_p="$GOVLESS_BOT_LANGS_FILE"
                [ "$_rroot" != "/" ] && _blangs_p="$(_rpath "$_blangs_p")"
            fi
            local _cfg_lang_p="$(dirname "$_cfg_p")/.language"
            python3 - "$_etc_dir" "$_var_dir" "$_opt_dir" "$_bot_env_p" "$_cred_p" "${GOVLESS_STATE_DB:-}" "$_blangs_p" "$_cfg_lang_p" "${_nf_files[@]}" <<'PYEOF' 2>/dev/null || true
import grp, os, pwd, stat, sys

etc_dir, var_dir, opt_dir, bot_env_p, cred_p, custom_sdb, custom_blangs, cfg_lang_p = sys.argv[1:9]
notify_files = sys.argv[9:]

try:
    gov_gid = grp.getgrnam("govless").gr_gid
except KeyError:
    gov_gid = None
try:
    gov_uid = pwd.getpwnam("govless").pw_uid
except KeyError:
    gov_uid = None

def _apply_nofollow(path, expect_dir, uid, gid, mode):
    if not path:
        return
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    if expect_dir:
        flags |= getattr(os, "O_DIRECTORY", 0)
    fd = None
    try:
        fd = os.open(path, flags)
        st = os.fstat(fd)
        if expect_dir and not stat.S_ISDIR(st.st_mode):
            return
        if not expect_dir and not stat.S_ISREG(st.st_mode):
            return
        if uid is not None or gid is not None:
            try:
                os.fchown(fd, -1 if uid is None else uid, -1 if gid is None else gid)
            except OSError:
                pass
        try:
            os.fchmod(fd, mode)
        except OSError:
            pass
    except OSError:
        pass
    finally:
        if fd is not None:
            try:
                os.close(fd)
            except OSError:
                pass

_apply_nofollow(etc_dir, True, None, None, 0o755)
_apply_nofollow(
    var_dir,
    True,
    gov_uid if gov_gid is not None and gov_uid is not None else (0 if gov_gid is not None else None),
    gov_gid,
    0o2750,
)
_apply_nofollow(
    bot_env_p,
    False,
    0 if gov_gid is not None else None,
    gov_gid,
    0o640 if gov_gid is not None else 0o600,
)
_apply_nofollow(os.path.join(etc_dir, "tunnel.url"), False, None, None, 0o644)
_apply_nofollow(
    os.path.join(etc_dir, "panel.access"),
    False,
    0 if gov_gid is not None else None,
    gov_gid,
    0o640,
)
for nf in notify_files:
    _apply_nofollow(nf, False, 0 if gov_gid is not None else None, gov_gid, 0o640)

egr_dir = os.path.join(etc_dir, "egress")
_apply_nofollow(egr_dir, True, None, None, 0o700)
_apply_nofollow(os.path.join(egr_dir, "upstream.txt"), False, None, None, 0o600)
_apply_nofollow(os.path.join(egr_dir, ".override"), False, None, None, 0o600)
_apply_nofollow(cred_p, False, None, None, 0o600)
_apply_nofollow(os.path.join(opt_dir, ".language"), False, None, None, 0o644)
if cfg_lang_p and cfg_lang_p != os.path.join(opt_dir, ".language"):
    _apply_nofollow(cfg_lang_p, False, None, None, 0o644)
_bl_uid = gov_uid if (gov_gid is not None and gov_uid is not None) else (0 if gov_gid is not None else None)
_bl_mode = 0o640 if (gov_uid is not None and gov_gid is not None) else (0o660 if gov_gid is not None else 0o600)
_apply_nofollow(os.path.join(var_dir, "bot_langs.json"), False, _bl_uid, gov_gid, _bl_mode)
if custom_blangs and custom_blangs != os.path.join(var_dir, "bot_langs.json"):
    _apply_nofollow(custom_blangs, False, _bl_uid, gov_gid, _bl_mode)

sdb_paths = [
    os.path.join(var_dir, "state.db"),
    os.path.join(var_dir, "state.db-wal"),
    os.path.join(var_dir, "state.db-shm"),
    os.path.join(var_dir, "state.db-journal"),
    os.path.join(opt_dir, "state.db"),
    os.path.join(opt_dir, "state.db-wal"),
    os.path.join(opt_dir, "state.db-shm"),
    os.path.join(opt_dir, "state.db-journal"),
]
if custom_sdb:
    sdb_paths.extend([custom_sdb, custom_sdb + "-wal", custom_sdb + "-shm", custom_sdb + "-journal"])
for sdb in sdb_paths:
    _apply_nofollow(sdb, False, 0 if gov_gid is not None else None, gov_gid, 0o660)
PYEOF
        else
            [ ! -L "$_etc_dir" ] && [ -d "$_etc_dir" ] && chmod 755 "$_etc_dir" 2>/dev/null || true
            if [ ! -L "$_var_dir" ] && [ -d "$_var_dir" ]; then
                if getent group govless >/dev/null 2>&1; then
                    if id govless >/dev/null 2>&1; then
                        chown -h govless:govless "$_var_dir" 2>/dev/null || true
                    else
                        chown -h root:govless "$_var_dir" 2>/dev/null || true
                    fi
                fi
                chmod 2750 "$_var_dir" 2>/dev/null || chmod 750 "$_var_dir" 2>/dev/null || true
            fi
            if [ "$_rroot" = "/" ] && [ ! -L /etc/govless/bot.env ] && [ -f /etc/govless/bot.env ]; then
                if getent group govless >/dev/null 2>&1; then
                    chown -h root:govless /etc/govless/bot.env 2>/dev/null || true
                    chmod 640 /etc/govless/bot.env
                else
                    chmod 600 /etc/govless/bot.env
                fi
            elif [ ! -L "${_etc_dir}/bot.env" ] && [ -f "${_etc_dir}/bot.env" ]; then
                if getent group govless >/dev/null 2>&1; then
                    chown -h root:govless "${_etc_dir}/bot.env" 2>/dev/null || true
                    chmod 640 "${_etc_dir}/bot.env" 2>/dev/null || true
                else
                    chmod 600 "${_etc_dir}/bot.env" 2>/dev/null || true
                fi
            fi
            [ ! -L "${_etc_dir}/tunnel.url" ] && [ -f "${_etc_dir}/tunnel.url" ] && chmod 644 "${_etc_dir}/tunnel.url" 2>/dev/null || true
            if [ ! -L "${_etc_dir}/panel.access" ] && [ -f "${_etc_dir}/panel.access" ]; then
                getent group govless >/dev/null 2>&1 && chown -h root:govless "${_etc_dir}/panel.access" 2>/dev/null || true
                chmod 640 "${_etc_dir}/panel.access" 2>/dev/null || true
            fi
            local _rnf
            for _rnf in "${_etc_dir}"/notify.*.json; do
                [ ! -L "$_rnf" ] && [ -f "$_rnf" ] || continue
                getent group govless >/dev/null 2>&1 && chown -h root:govless "$_rnf" 2>/dev/null || true
                chmod 640 "$_rnf" 2>/dev/null || true
            done
            if [ ! -L "${_etc_dir}/egress" ] && [ -d "${_etc_dir}/egress" ]; then
                chmod 700 "${_etc_dir}/egress" 2>/dev/null || true
                [ ! -L "${_etc_dir}/egress/upstream.txt" ] && [ -f "${_etc_dir}/egress/upstream.txt" ] && chmod 600 "${_etc_dir}/egress/upstream.txt" 2>/dev/null || true
                [ ! -L "${_etc_dir}/egress/.override" ] && [ -f "${_etc_dir}/egress/.override" ] && chmod 600 "${_etc_dir}/egress/.override" 2>/dev/null || true
            fi
            [ ! -L "$_cred_p" ] && [ -f "$_cred_p" ] && chmod 600 "$_cred_p" 2>/dev/null || true
            [ ! -L "${_opt_dir}/.language" ] && [ -f "${_opt_dir}/.language" ] && chmod 644 "${_opt_dir}/.language" 2>/dev/null || true
            local _rbl
            for _rbl in "${_var_dir}/bot_langs.json" "${GOVLESS_BOT_LANGS_FILE:-}"; do
                [ -n "$_rbl" ] && [ ! -L "$_rbl" ] && [ -f "$_rbl" ] || continue
                if getent group govless >/dev/null 2>&1; then
                    if id govless >/dev/null 2>&1; then
                        chown -h govless:govless "$_rbl" 2>/dev/null || true
                        chmod 640 "$_rbl" 2>/dev/null || true
                    else
                        chown -h root:govless "$_rbl" 2>/dev/null || true
                        chmod 660 "$_rbl" 2>/dev/null || true
                    fi
                else
                    chmod 600 "$_rbl" 2>/dev/null || true
                fi
            done
            local _sdb
            for _sdb in "${_var_dir}/state.db" "${_var_dir}/state.db-wal" "${_var_dir}/state.db-shm" "${_var_dir}/state.db-journal" \
                        "${_opt_dir}/state.db" "${_opt_dir}/state.db-wal" "${_opt_dir}/state.db-shm" "${_opt_dir}/state.db-journal" \
                        "${GOVLESS_STATE_DB:-}" "${GOVLESS_STATE_DB:+${GOVLESS_STATE_DB}-wal}" "${GOVLESS_STATE_DB:+${GOVLESS_STATE_DB}-shm}" "${GOVLESS_STATE_DB:+${GOVLESS_STATE_DB}-journal}"; do
                [ -n "$_sdb" ] && [ ! -L "$_sdb" ] && [ -f "$_sdb" ] || continue
                if getent group govless >/dev/null 2>&1; then
                    chown -h root:govless "$_sdb" 2>/dev/null || true
                fi
                chmod 660 "$_sdb" 2>/dev/null || true
            done
        fi
        if [ ! -L "$_xui_etc_dir" ] && [ -d "$_xui_etc_dir" ]; then
            chown -Rh x-ui:x-ui "$_xui_etc_dir" 2>/dev/null || true
        fi
    }

    _restore_reconcile_mode_services() {
        local _rmode _rdom _rip _rtransport
        _rmode=$(GOVLESS_CONFIG="$_cfg_p" config_get mode "" 2>/dev/null || true)
        _rdom=$(GOVLESS_CONFIG="$_cfg_p" config_get domain "" 2>/dev/null || true)
        _rip=$(GOVLESS_CONFIG="$_cfg_p" config_get server_ip "" 2>/dev/null || true)
        _rtransport=$(_xui_live_443_transport "$_xui_db_p" "$_cfg_p")
        _restore_enable_tunnel_units() {
            if [ "${KI_ACTIVE:-0}" != "1" ] \
               && [ ! -f /etc/govless-keyinstall/state.json ] \
               && [ ! -f "${KI_STATE:-/var/lib/govless-keyinstall/state.json}" ] \
               && [ ! -f /var/lib/govless-keyinstall/state.json ]; then
                if systemctl cat webapp-frontend.service >/dev/null 2>&1 || [ -f "$(_rpath "/etc/systemd/system/webapp-frontend.service")" ]; then
                    systemctl enable --now webapp-frontend.service >/dev/null 2>&1 || {
                        systemctl enable webapp-frontend.service >/dev/null 2>&1 || true
                        systemctl start webapp-frontend.service >/dev/null 2>&1 || true
                    }
                    if [ ! -x "${GOVLESS_CLOUDFLARED_BIN:-/usr/local/bin/cloudflared}" ] && command -v cloudflared >/dev/null 2>&1 && [ "$_rroot" = "/" ]; then
                        ln -sf "$(command -v cloudflared)" /usr/local/bin/cloudflared 2>/dev/null || true
                    fi
                    if [ -x "${GOVLESS_CLOUDFLARED_BIN:-/usr/local/bin/cloudflared}" ]; then
                        systemctl enable cloudflared-quick.service cloudflared-url.path tunnel-health.timer >/dev/null 2>&1 || true
                        systemctl start cloudflared-url.path >/dev/null 2>&1 || true
                        systemctl restart cloudflared-quick.service >/dev/null 2>&1 || \
                            systemctl start cloudflared-quick.service >/dev/null 2>&1 || true
                        systemctl start cloudflared-url.service >/dev/null 2>&1 || true
                        systemctl start tunnel-health.timer >/dev/null 2>&1 || true
                    fi
                fi
            fi
        }
        if [ "$_rmode" = "pro" ] && [ -n "$_rdom" ]; then
            if [ "$_rroot" = "/" ] && ! command -v nginx >/dev/null 2>&1 && declare -F install_nginx >/dev/null 2>&1; then
                install_nginx >/dev/null 2>&1 || true
            fi
            if [ "$_rroot" = "/" ] && getent group govless-sock >/dev/null 2>&1; then
                local _wu
                for _wu in www-data nginx; do
                    if id -u "$_wu" >/dev/null 2>&1; then
                        usermod -a -G govless-sock "$_wu" 2>/dev/null || true
                        gpasswd -d "$_wu" govless >/dev/null 2>&1 || true
                    fi
                done
            fi
            if [ "$_rtransport" = "tcp" ]; then
                local _lu
                for _lu in tunnel-health.timer tunnel-health.service cloudflared-url.path \
                           cloudflared-url.service cloudflared-quick.service webapp-frontend.service; do
                    systemctl disable --now "$_lu" >/dev/null 2>&1 || true
                done
                rm -f /run/govless/tunnel.url 2>/dev/null || true
                # R4-L06 + N-1: On cross-mode Lite -> Pro TCP restore where Phase-A bot/webapp
                # was installed without nginx, copy govless-webapp.conf snippet before regenerating
                # the nginx vhost. Never expose /app/ or /api/rpc on CTL_ONLY=1 key-install nodes.
                local _snip_dst="${GOVLESS_NGINX_SNIPPET:-/etc/nginx/snippets/govless-webapp.conf}"
                if [ "${KI_ACTIVE:-0}" != "1" ] \
                   && [ ! -f /etc/govless-keyinstall/state.json ] \
                   && [ ! -f "$(_rpath "/etc/govless-keyinstall/state.json")" ] \
                   && [ ! -f "${KI_STATE:-/var/lib/govless-keyinstall/state.json}" ] \
                   && [ ! -f /var/lib/govless-keyinstall/state.json ] \
                   && [ ! -f "$(_rpath "/var/lib/govless-keyinstall/state.json")" ] \
                   && [ ! -f "$_snip_dst" ] && { \
                    (declare -F _bot_installed >/dev/null 2>&1 && _bot_installed) \
                    || [ -f "$(_rpath "/etc/systemd/system/govless-bot.service")" ] \
                    || systemctl cat govless-bot.service >/dev/null 2>&1; \
                }; then
                    local _snip_src="${SCRIPT_DIR:-/opt/govless-installer}/phase-a/systemd/nginx/govless-webapp.conf"
                    if [ ! -f "$_snip_src" ]; then
                        _snip_src="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." 2>/dev/null && pwd)/phase-a/systemd/nginx/govless-webapp.conf"
                    fi
                    if [ -f "$_snip_src" ]; then
                        mkdir -p "$(dirname "$_snip_dst")" 2>/dev/null || true
                        cp "$_snip_src" "$_snip_dst" 2>/dev/null && chmod 644 "$_snip_dst" 2>/dev/null || true
                    fi
                fi
            else
                # GC-01 / KD-B1 / S-3: Pro xhttp/grpc cannot serve /app/ via :443 TCP fallback;
                # keep webapp-frontend + cloudflared-quick enabled just like Lite.
                _restore_enable_tunnel_units
            fi
            [ -z "$_rip" ] && _rip=$(get_server_ip 2>/dev/null || true)
            declare -F _retire_acme_ip_cert >/dev/null 2>&1 && _retire_acme_ip_cert "$_rip" >/dev/null 2>&1 || true
            if declare -F generate_nginx_pro_config >/dev/null 2>&1; then
                [ -f "${WEBSITE_ROOT}/index.html" ] || { declare -F deploy_stub_site >/dev/null 2>&1 && deploy_stub_site >/dev/null 2>&1 || true; }
                if [ ! -L "$WEBSITE_ROOT" ] && [ -d "$WEBSITE_ROOT" ] && [ -f "${WEBSITE_ROOT}/.govless-owned" ]; then
                    chown -Rh root:www-data "$WEBSITE_ROOT" 2>/dev/null || chown -Rh root:nginx "$WEBSITE_ROOT" 2>/dev/null || true
                    find "$WEBSITE_ROOT" -type d ! -type l -exec chmod 755 {} + 2>/dev/null || true
                    find "$WEBSITE_ROOT" -type f ! -type l -exec chmod 644 {} + 2>/dev/null || true
                fi
                generate_nginx_pro_config "$_rdom" >/dev/null 2>&1 || true
            fi
            if [ -f "$NGINX_SITE_CONF" ] && nginx -t >/dev/null 2>&1; then
                if [ "${GOVLESS_DEFER_XUI_RESTART:-0}" = "1" ] && systemctl is-active --quiet nginx 2>/dev/null; then
                    systemctl enable nginx >/dev/null 2>&1 || true
                    # R5-UI-02: Graceful reload keeps in-flight Pro Mini App RPC response intact;
                    # govlessctl runs a deferred full nginx restart after flushing the response.
                    systemctl reload nginx 2>/dev/null || true
                else
                    systemctl enable --now nginx >/dev/null 2>&1 || {
                        systemctl enable nginx >/dev/null 2>&1 || true
                        systemctl start nginx >/dev/null 2>&1 || true
                    }
                    systemctl restart nginx 2>/dev/null || systemctl reload nginx 2>/dev/null || true
                fi
            fi
            # TLS-2: Restore Pro certbot deploy-hook, timer, and webroot renewal params
            if declare -F _heal_certbot_webroot_renewal >/dev/null 2>&1; then
                _heal_certbot_webroot_renewal "$_rdom" >/dev/null 2>&1 || true
            elif declare -F setup_ssl_auto_renewal >/dev/null 2>&1; then
                setup_ssl_auto_renewal >/dev/null 2>&1 || true
            fi
        elif [ "$_rmode" = "lite" ]; then
            declare -F teardown_lite_nginx >/dev/null 2>&1 && teardown_lite_nginx || true
            _restore_enable_tunnel_units
        fi
    }

    _restore_sync_language_file() {
        local _rlang=""
        if [ -f "$_cfg_p" ] && [ ! -L "$_cfg_p" ]; then
            if command -v python3 >/dev/null 2>&1; then
                _rlang=$(python3 - "$_cfg_p" <<'PYEOF' 2>/dev/null || true
import json, sys
try:
    with open(sys.argv[1], encoding="utf-8") as fh:
        d = json.load(fh) or {}
    v = str(d.get("language") or "").strip().lower()
    if v in ("ru", "en"):
        print(v)
except Exception:
    pass
PYEOF
                )
            elif command -v jq >/dev/null 2>&1; then
                _rlang=$(jq -r '.language // empty' "$_cfg_p" 2>/dev/null || true)
            fi
        fi
        if [ "$_rlang" = "ru" ] || [ "$_rlang" = "en" ]; then
            local _ltarget
            for _ltarget in "${_opt_dir}/.language" "$(dirname "$_cfg_p")/.language"; do
                [ -n "$_ltarget" ] || continue
                if [ ! -L "$_ltarget" ] && { [ ! -e "$_ltarget" ] || [ -f "$_ltarget" ]; }; then
                    mkdir -p "$(dirname "$_ltarget")" 2>/dev/null || true
                    printf '%s\n' "$_rlang" > "$_ltarget" 2>/dev/null || true
                    chmod 0644 "$_ltarget" 2>/dev/null || true
                fi
            done
        fi
    }

    _restore_stop_services

    # 3. Save a complete rollback snapshot (_db_bak) including x-ui.db*, state.db*,
    #    config.json, bot.env, tunnel.url, and .govless_credentials (R2-02).
    local _db_bak=""
    _db_bak=$(mktemp -d "${TMPDIR:-/tmp}/govless_restore_bak.XXXXXX" 2>/dev/null) || {
        rm -rf "$_stage" 2>/dev/null || true
        log_error "$(t xui_restore_tar_fail)"
        _restore_restart_services
        _backup_unlock
        return 1
    }
    chmod 700 "$_db_bak" 2>/dev/null || true
    local -a _tracked_targets=(
        "$_xui_db_p" "${_xui_db_p}-wal" "${_xui_db_p}-shm" "${_xui_db_p}-journal"
        "${_var_dir}/state.db" "${_var_dir}/state.db-wal" "${_var_dir}/state.db-shm" "${_var_dir}/state.db-journal"
        "${_var_dir}/bot_langs.json"
        "${_opt_dir}/state.db" "${_opt_dir}/state.db-wal" "${_opt_dir}/state.db-shm" "${_opt_dir}/state.db-journal"
        "$_cfg_p"
        "${_opt_dir}/.language"
        "$(dirname "$_cfg_p")/.language"
        "${_etc_dir}/bot.env"
        "${_etc_dir}/tunnel.url"
        "${_etc_dir}/panel.access"
        "${_etc_dir}/notify.prefs.json"
        "${_etc_dir}/egress/upstream.txt"
        "${_etc_dir}/egress/.override"
        "$_cred_p"
    )
    local _tnf
    for _tnf in "${_etc_dir}"/notify.*.json; do
        [ -f "$_tnf" ] && [ "$_tnf" != "${_etc_dir}/notify.prefs.json" ] && _tracked_targets+=("$_tnf")
    done
    if [ -n "${GOVLESS_BOT_LANGS_FILE:-}" ]; then
        local _cbl="$GOVLESS_BOT_LANGS_FILE"
        [ "$_rroot" != "/" ] && _cbl="$(_rpath "$_cbl")"
        _tracked_targets+=("$_cbl")
    fi
    local _csdb=""
    if [ -n "${GOVLESS_STATE_DB:-}" ]; then
        _csdb="$GOVLESS_STATE_DB"
        [ "$_rroot" != "/" ] && _csdb="$(_rpath "$_csdb")"
        _tracked_targets+=("$_csdb" "${_csdb}-wal" "${_csdb}-shm" "${_csdb}-journal")
    fi
    local _tf _trel
    for _tf in "${_tracked_targets[@]}"; do
        [ -n "$_tf" ] || continue
        _trel="${_tf#/}"
        if [ -f "$_tf" ] && [ ! -L "$_tf" ]; then
            mkdir -p "$_db_bak/files/$(dirname "$_trel")" 2>/dev/null || true
            cp -p "$_tf" "$_db_bak/files/$_trel" 2>/dev/null || cp -f "$_tf" "$_db_bak/files/$_trel" 2>/dev/null || true
            printf '%s\n' "$_tf" >> "$_db_bak/present.list"
        else
            printf '%s\n' "$_tf" >> "$_db_bak/absent.list"
        fi
    done

    # R5-REV-05: Stream src directly to an O_WRONLY|O_CREAT|O_EXCL|O_NOFOLLOW sibling
    # fd, fchmod(fd, 0o600), and atomically swap via os.replace(tmp, dst) so a compromised
    # owner of /var/lib/govless cannot win a mktemp->reopen symlink race or nest a temp
    # file inside a pre-created directory at dst (EISDIR triggers clean rollback).
    _restore_install_file() {
        local _src="$1" _dst="$2"
        if command -v python3 >/dev/null 2>&1; then
            python3 - "$_src" "$_dst" <<'PYEOF' 2>/dev/null
import os, secrets, stat, sys

src, dst = sys.argv[1], sys.argv[2]
parent = os.path.dirname(dst) or "."
base = os.path.basename(dst)
src_flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
dst_flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)

sfd = os.open(src, src_flags)
try:
    if not stat.S_ISREG(os.fstat(sfd).st_mode):
        sys.exit(1)
    dfd = None
    tmp = None
    for _ in range(64):
        cand = os.path.join(parent, f".{base}.restore.{secrets.token_hex(6)}")
        try:
            dfd = os.open(cand, dst_flags, 0o600)
            tmp = cand
            break
        except FileExistsError:
            continue
    if dfd is None or tmp is None:
        sys.exit(1)
    try:
        try:
            with os.fdopen(sfd, "rb", closefd=False) as sf, os.fdopen(dfd, "wb", closefd=False) as df:
                while True:
                    chunk = sf.read(65536)
                    if not chunk:
                        break
                    df.write(chunk)
                df.flush()
            os.fchmod(dfd, 0o600)
            try:
                os.fsync(dfd)
            except OSError:
                pass
        finally:
            os.close(dfd)
            dfd = None
        os.replace(tmp, dst)
        tmp = None
    finally:
        if dfd is not None:
            try:
                os.close(dfd)
            except OSError:
                pass
        if tmp is not None:
            try:
                os.unlink(tmp)
            except OSError:
                pass
finally:
    try:
        os.close(sfd)
    except OSError:
        pass
PYEOF
            return $?
        fi
        # Fallback only when python3 is unavailable
        if [ -d "$_dst" ] && [ ! -L "$_dst" ]; then
            return 1
        fi
        [ -L "$_dst" ] && rm -f "$_dst" 2>/dev/null || true
        local _ftmp=""
        _ftmp=$(umask 077 && mktemp "${_dst}.restore.XXXXXX" 2>/dev/null) || return 1
        if ( umask 077; cat "$_src" > "$_ftmp" && chmod 600 "$_ftmp" ) 2>/dev/null \
           && { mv -Tf "$_ftmp" "$_dst" 2>/dev/null || { [ ! -d "$_dst" ] && mv -f "$_ftmp" "$_dst" 2>/dev/null; }; }; then
            return 0
        fi
        rm -f "$_ftmp" 2>/dev/null || true
        return 1
    }

    _restore_rollback_from_bak() {
        _restore_stop_services
        local _p _rel
        if [ -f "$_db_bak/absent.list" ]; then
            while IFS= read -r _p; do
                [ -n "$_p" ] && rm -f "$_p" 2>/dev/null || true
            done < "$_db_bak/absent.list"
        fi
        if [ -f "$_db_bak/present.list" ]; then
            while IFS= read -r _p; do
                [ -n "$_p" ] || continue
                _rel="${_p#/}"
                if [ -f "$_db_bak/files/$_rel" ]; then
                    mkdir -p "$(dirname "$_p")" 2>/dev/null || true
                    _restore_install_file "$_db_bak/files/$_rel" "$_p" || true
                fi
            done < "$_db_bak/present.list"
        fi
        _restore_sync_language_file
        _restore_apply_perms
        local _rrt=""
        _rrt=$(_gv_runtime_dir 2>/dev/null || true)
        [ -n "$_rrt" ] && rm -f "${_rrt}/govless_cookie.txt" "${_rrt}/govless_links.json" "${_rrt}/govless_subs.json" "${_rrt}/govless_users_map.json" 2>/dev/null || true
        _restore_reconcile_mode_services
        _restore_restart_services
        type load_credentials >/dev/null 2>&1 && load_credentials 2>/dev/null || true
        type setup_api_base >/dev/null 2>&1 && setup_api_base 2>/dev/null || true
        declare -F regenerate_links_from_db >/dev/null 2>&1 && regenerate_links_from_db >/dev/null 2>&1 || true
        rm -rf "$_db_bak" 2>/dev/null || true
    }

    # Drop any live WAL/SHM/journal sidecars now that archive & staging succeeded (else
    # SQLite would replay stale WAL/journal pages or StateDB.reopen() would hit ELOOP on
    # a planted symlink/FIFO sidecar — R5-REV-02).
    if [ "$_rroot" = "/" ]; then
        rm -f "${XUI_DB}-wal" "${XUI_DB}-shm" "${XUI_DB}-journal" \
              /var/lib/govless/state.db-wal /var/lib/govless/state.db-shm /var/lib/govless/state.db-journal \
              /opt/govless/state.db-wal /opt/govless/state.db-shm /opt/govless/state.db-journal 2>/dev/null
    fi
    rm -f "${_xui_db_p}-wal" "${_xui_db_p}-shm" "${_xui_db_p}-journal" \
          "${_var_dir}/state.db-wal" "${_var_dir}/state.db-shm" "${_var_dir}/state.db-journal" \
          "${_opt_dir}/state.db-wal" "${_opt_dir}/state.db-shm" "${_opt_dir}/state.db-journal" \
          "${GOVLESS_STATE_DB:+${GOVLESS_STATE_DB}-wal}" "${GOVLESS_STATE_DB:+${GOVLESS_STATE_DB}-shm}" "${GOVLESS_STATE_DB:+${GOVLESS_STATE_DB}-journal}" 2>/dev/null || true
    if [ -n "$_csdb" ] && [ "$_csdb" != "${GOVLESS_STATE_DB:-}" ]; then
        rm -f "${_csdb}-wal" "${_csdb}-shm" "${_csdb}-journal" 2>/dev/null || true
    fi

    # Copy validated regular files from _stage into live paths without following symlinks.
    # Atomic O_EXCL|O_NOFOLLOW fd streaming + os.replace prevents symlink races and
    # directory-nesting inside /var/lib/govless (R5-D-06 / R5-REV-05) while keeping
    # deferred x-ui restart safe (BW-B1).
    local _copy_ok=1 _sfile _srel _dst
    while IFS= read -r -d '' _sfile; do
        _srel="${_sfile#"$_stage/"}"
        _dst="$(_rpath "$_srel")"
        if ! mkdir -p "$(dirname "$_dst")" 2>/dev/null \
           || ! _restore_install_file "$_sfile" "$_dst"; then
            _copy_ok=0
            break
        fi
    done < <(find "$_stage" -type f -print0 2>/dev/null)
    rm -rf "$_stage" 2>/dev/null || true

    if [ "$_copy_ok" -ne 1 ]; then
        log_error "$(t xui_restore_tar_fail)"
        _restore_rollback_from_bak
        _backup_unlock
        return 1
    fi

    # 4. Sync /opt/govless/.language (0644) from restored config.json:.language and
    #    restore permissions (02750 setgid /var/lib/govless, 0660 state.db*, O_NOFOLLOW)
    _restore_sync_language_file
    _restore_apply_perms

    # 4b. GC-09 / S-2: Reconcile Telegram-API Egress vs BOT_PROXY=socks5://127.0.0.1:10808
    local _egress_needs_clear=0
    if [ -s "${_etc_dir}/egress/upstream.txt" ]; then
        if { [ "$_rroot" = "/" ] || [ "${GOVLESS_RESTORE_TEST_EGRESS:-0}" = "1" ]; } && declare -F egress_rebuild >/dev/null 2>&1; then
            local _saved_ov=""
            [ -s "${_etc_dir}/egress/.override" ] && _saved_ov=$(cat "${_etc_dir}/egress/.override" 2>/dev/null || true)
            if ! GOVLESS_KEEP_OVERRIDE=1 egress_rebuild >/dev/null 2>&1; then
                if ! systemctl is-active --quiet govless-egress 2>/dev/null; then
                    _egress_needs_clear=1
                fi
            elif [ -n "$_saved_ov" ] && [ ! -s "${_etc_dir}/egress/.override" ]; then
                ( umask 077; printf '%s\n' "$_saved_ov" > "${_etc_dir}/egress/.override" ) 2>/dev/null || true
            fi
        fi
    elif ! systemctl is-active --quiet govless-egress 2>/dev/null; then
        _egress_needs_clear=1
    fi
    if [ "$_egress_needs_clear" -eq 1 ] && [ -f "${_etc_dir}/bot.env" ] \
       && grep -qE '^BOT_PROXY=socks5h?://127\.0\.0\.1:10808([[:space:]]|$)' "${_etc_dir}/bot.env" 2>/dev/null; then
        local _benv_tmp=""
        _benv_tmp=$(umask 077 && mktemp "${_etc_dir}/.bot.env.restore.XXXXXX" 2>/dev/null) || _benv_tmp=""
        if [ -n "$_benv_tmp" ] && ( umask 077; awk '/^BOT_PROXY=/ { print "BOT_PROXY="; next } { print }' "${_etc_dir}/bot.env" > "$_benv_tmp" ) 2>/dev/null; then
            if getent group govless >/dev/null 2>&1; then
                chown -h root:govless "$_benv_tmp" 2>/dev/null || true
                chmod 640 "$_benv_tmp" 2>/dev/null || true
            else
                chmod 600 "$_benv_tmp" 2>/dev/null || true
            fi
            mv -f "$_benv_tmp" "${_etc_dir}/bot.env" 2>/dev/null || rm -f "$_benv_tmp" 2>/dev/null || true
            log_warning "$(t restore_egress_cleared)"
        elif [ -n "$_benv_tmp" ]; then
            rm -f "$_benv_tmp" 2>/dev/null || true
        fi
    fi

    # Clear stale panel session cookie & link caches invalidated by the restored DB (HC-06)
    local _rrt=""
    _rrt=$(_gv_runtime_dir 2>/dev/null || true)
    [ -n "$_rrt" ] && rm -f "${_rrt}/govless_cookie.txt" "${_rrt}/govless_links.json" "${_rrt}/govless_subs.json" "${_rrt}/govless_users_map.json" 2>/dev/null || true

    # 5. Reconcile mode-specific services (Pro <-> Lite nginx & Phase-A units, R2-03)
    _restore_reconcile_mode_services

    # 6. Restart services & verify x-ui actually boots active before deleting _db_bak (R2-02)
    _restore_restart_services
    if [ "${GOVLESS_DEFER_XUI_RESTART:-0}" != "1" ] && ! systemctl is-active --quiet "$XUI_SERVICE" 2>/dev/null; then
        if ! systemctl cat "$XUI_SERVICE" >/dev/null 2>&1; then
            log_error "$(t xui_restore_panel_missing)"
        else
            log_error "$(t xui_restore_corrupt)"
        fi
        _restore_rollback_from_bak
        _backup_unlock
        return 1
    fi
    rm -rf "$_db_bak" 2>/dev/null || true

    type load_credentials >/dev/null 2>&1 && load_credentials 2>/dev/null || true
    type setup_api_base >/dev/null 2>&1 && setup_api_base 2>/dev/null || true
    declare -F regenerate_links_from_db >/dev/null 2>&1 && regenerate_links_from_db >/dev/null 2>&1 || true
    # Keep UFW and goInstaller port registry aligned with the restored mode/ports (R4-L10).
    if [ "$_rroot" = "/" ] || [ -n "${KI_PORTS_DIR:-}" ] || [ "${GOVLESS_RESTORE_TEST_PORTS:-0}" = "1" ]; then
        declare -F reconcile_ufw_ports >/dev/null 2>&1 && XUI_DB="$_xui_db_p" GOVLESS_CONFIG="$_cfg_p" reconcile_ufw_ports 2>/dev/null || true
        declare -F refresh_go_ports_registry >/dev/null 2>&1 && XUI_DB="$_xui_db_p" GOVLESS_CONFIG="$_cfg_p" refresh_go_ports_registry 2>/dev/null || true
    fi

    log_success "$(t xui_restore_done)"
    _backup_unlock
    return 0
}

# ── Remove 3X-UI ───────────────────────────────────────────────────────
remove_xui() {
    log_step "$(t xui_removing)"
    stop_xui
    systemctl disable "$XUI_SERVICE" 2>/dev/null
    rm -rf /etc/systemd/system/x-ui.service /etc/systemd/system/x-ui.service.d
    systemctl daemon-reload 2>/dev/null
    uninstall_xui_cred_sync_hook 2>/dev/null || true
    rm -rf "$XUI_DIR" /usr/bin/x-ui /etc/x-ui
    rm -f "$CREDENTIALS_FILE"
    log_success "$(t xui_removed)"
}

# ── Removal helper: try-and-record (Codex 022 P2: failure summary) ─────
# Args: $1=description  $2..=command to run
# Logs failures to $_REMOVE_FAIL_LOG (private temp dir in remove_everything), never aborts.
_REMOVE_FAIL_LOG=""
_remove_fail_log_path() {
    if [ -n "${_REMOVE_FAIL_LOG:-}" ]; then
        printf '%s' "$_REMOVE_FAIL_LOG"
    else
        printf '%s/govless_remove_failures.log' "$(_gv_runtime_dir 2>/dev/null || printf '%s' "${TMPDIR:-/tmp}")"
    fi
}
remove_try() {
    local desc="$1"; shift
    local _err_dir _err_tmp _flog
    _flog=$(_remove_fail_log_path)
    _err_dir=$(dirname "$_flog")
    if [ ! -d "$_err_dir" ] || [ ! -w "$_err_dir" ]; then
        _err_dir="${TMPDIR:-/tmp}"
    fi
    _err_tmp=$(umask 077 && mktemp "${_err_dir}/govless_rm_err.XXXXXX" 2>/dev/null || echo "")
    if [ -n "$_err_tmp" ]; then
        if "$@" 2>"$_err_tmp"; then
            rm -f "$_err_tmp" 2>/dev/null || true
            return 0
        fi
    elif "$@" 2>/dev/null; then
        return 0
    fi
    if [ -n "$_flog" ]; then
        {
            echo "[$(date -u +%Y-%m-%dT%H:%M:%SZ)] FAIL: $desc"
            echo "  cmd: $*"
            [ -n "$_err_tmp" ] && head -3 "$_err_tmp"
            echo ""
        } >> "$_flog"
    fi
    [ -n "$_err_tmp" ] && rm -f "$_err_tmp" 2>/dev/null || true
    return 0  # never propagate — we are best-effort
}

# Print the failure log summary if any failures were recorded
_remove_report_failures() {
    local _flog="${1:-}"
    [ -n "$_flog" ] || _flog=$(_remove_fail_log_path)
    if [ -n "$_flog" ] && [ -s "$_flog" ]; then
        echo ""
        log_warning "$(tf xui_remove_partial "$_flog")"
        grep -E '^\[.*FAIL:' "$_flog" | sed 's/^/  /'
        echo ""
    fi
}

# ── Granular removal helpers ────────────────────────────────────────────
# Three modes: site only / panel only / everything+traces

# Remove only the Pro website (nginx site config + webroot + LE certs scoped
# to the domain). Leaves 3X-UI, Xray, govless config, and Telegram bot intact.
#
# Safety guards (per Codex 022 P1 #2):
#  1. Refuse if mode=pro AND active inbound references the cert files —
#     would break live VPN.
#  2. Refuse to rm -rf $WEBSITE_ROOT unless our ownership marker is there
#     (.govless-owned file), to protect pre-existing sites.
#  3. Don't flip config mode — would lie about runtime state. User should
#     explicitly run mode_switch to change actual mode.
# Check whether nginx still has any other enabled server blocks in
# /etc/nginx/sites-enabled/ or non-default /etc/nginx/conf.d/*.conf (R2-07).
_nginx_has_other_vhosts() {
    local _ng_dir="${GOVLESS_NGINX_DIR:-/etc/nginx}" _cf
    if [ -d "${_ng_dir}/sites-enabled" ] && [ -n "$(ls -A "${_ng_dir}/sites-enabled" 2>/dev/null)" ]; then
        return 0
    fi
    if [ -d "${_ng_dir}/conf.d" ]; then
        for _cf in "${_ng_dir}/conf.d"/*.conf; do
            [ -e "$_cf" ] || continue
            [ "$(basename "$_cf")" = "default.conf" ] && continue
            return 0
        done
    fi
    return 1
}

remove_site_only() {
    log_step "$(t remove_site_step)"

    local cur_mode pro_domain
    cur_mode=$(config_get "mode" 2>/dev/null || true)
    pro_domain=$(config_get "domain" 2>/dev/null || true)

    # Guard 1: would deleting the cert break a live VPN?
    if [ "$cur_mode" = "pro" ] && [ -n "$pro_domain" ] && [ -f "$XUI_DB" ]; then
        local cert_in_use=""
        cert_in_use=$(sqlite3 -init /dev/null -cmd ".timeout 5000" -batch -noheader -list "$XUI_DB" \
            "SELECT 1 FROM inbounds WHERE enable=1 AND stream_settings LIKE '%letsencrypt/live/${pro_domain}/%' LIMIT 1;" \
            2>/dev/null) || cert_in_use=""
        if [ -n "$cert_in_use" ]; then
            log_error "$(t remove_site_blocked_pro)"
            log_error "$(tf remove_site_use_switch_mode "$pro_domain")"
            return 1
        fi
    fi

    # Stop nginx (will be restarted at end if other sites remain)
    systemctl stop nginx 2>/dev/null || true

    # Always safe: our own nginx config + symlink
    rm -f "$NGINX_SITE_CONF" "$NGINX_SITE_LINK"

    # Guard 2: webroot — only if we marked it
    local webroot_kept=false
    if [ -f "${WEBSITE_ROOT}/.govless-owned" ]; then
        rm -rf "$WEBSITE_ROOT"
        log_info "$(tf xui_webroot_removed "$WEBSITE_ROOT")"
    elif [ -d "$WEBSITE_ROOT" ] && [ -n "$(ls -A "$WEBSITE_ROOT" 2>/dev/null)" ]; then
        webroot_kept=true
        log_warning "$(tf remove_site_skip_webroot "$WEBSITE_ROOT")"
    fi

    # LE cert — only if config says we provisioned for this domain AND the site
    # itself is really gone. Deleting the certificate while a foreign web root
    # stays in place left the box in a half state and still reported success
    # (QA BUG-20): the site kept being served, but without HTTPS.
    if [ "$webroot_kept" = "true" ]; then
        log_warning "$(t remove_site_cert_kept)"
    elif [ -n "$pro_domain" ] && [ -d "/etc/letsencrypt/live/$pro_domain" ]; then
        # If panel TLS or subscription server still points at this LE cert
        # (e.g. legacy state or disabled inbound), re-point them to the IP cert
        # BEFORE deleting the LE files so x-ui does not fail to start on reboot.
        if [ -f "$XUI_DB" ] && command -v sqlite3 >/dev/null 2>&1; then
            local _panel_uses_le=""
            _panel_uses_le=$(sqlite3 -init /dev/null -cmd ".timeout 5000" -batch -noheader -list "$XUI_DB" \
                "SELECT 1 FROM settings WHERE key IN ('webCertFile','subCertFile') AND value LIKE '%letsencrypt/live/${pro_domain}/%' LIMIT 1;" \
                2>/dev/null || true)
            if [ -n "$_panel_uses_le" ]; then
                if ! configure_panel_tls "${LANG_CODE:-en}" "" "" 2>/dev/null; then
                    sqlite3 -init /dev/null -batch "$XUI_DB" \
                        "PRAGMA busy_timeout=5000; DELETE FROM settings WHERE key IN ('webCertFile','webKeyFile');" \
                        >/dev/null 2>&1 || true
                fi
                if ! configure_sub_server "lite" "" 2>/dev/null; then
                    sqlite3 -init /dev/null -batch "$XUI_DB" \
                        "PRAGMA busy_timeout=5000; DELETE FROM settings WHERE key IN ('subCertFile','subKeyFile');" \
                        >/dev/null 2>&1 || true
                fi
                systemctl restart "$XUI_SERVICE" 2>/dev/null || true
            fi
        fi
        if command -v certbot &>/dev/null; then
            certbot delete --cert-name "$pro_domain" --non-interactive 2>&1 | tail -3
        else
            rm -rf "/etc/letsencrypt/live/$pro_domain" \
                   "/etc/letsencrypt/archive/$pro_domain" \
                   "/etc/letsencrypt/renewal/${pro_domain}.conf"
        fi
    fi

    # Restart nginx only if any other server blocks remain (sites-enabled or conf.d)
    if _nginx_has_other_vhosts; then
        systemctl start nginx 2>/dev/null || true
    fi

    if [ "$webroot_kept" = "true" ]; then
        log_warning "$(t remove_site_partial)"
    else
        log_success "$(t remove_site_done)"
    fi
}

# Remove only the 3X-UI panel + Xray (keeps Pro site + cert + govless config).
remove_panel_only() {
    log_step "$(t remove_panel_step)"
    if command -v govlessctl >/dev/null 2>&1; then
        govlessctl notify-admins \
            --arg "message=🗑 $(t remove_panel_done)" \
            --arg event=panel_removed --arg severity=warning >/dev/null 2>&1 || true
    fi
    remove_xui
    # GC-14: Stop Phase-A control-plane units so they don't keep serving stale cached
    # panel_url / silent empty client lists / 15s write timeouts against deleted x-ui.db.
    systemctl stop govless-bot govlessctl 2>/dev/null || true
    log_success "$(t remove_panel_done)"
    log_info "$(t remove_panel_reinstall_hint)"
}

# Clean up key-install lock file on full menu uninstall (R4-L08); skipped when
# keep_self=1 so key-rollback never unlinks the lock file it currently holds.
_remove_ki_lock_file() {
    rm -f "${KI_LOCK:-/run/govless-keyinstall.lock}" 2>/dev/null || true
}

# Nuclear: panel + site + govless dir + bot + WebApp + tunnel + CLI symlink
# + logs + traces in journal + /tmp leftovers. Idempotent — won't fail if
# something is already gone.
remove_everything() {
    log_step "$(t remove_all_step)"
    # R7-LC-01: Allocate the uninstall failure log in a dedicated private 0700 temp
    # directory outside /run/govless so Step 5 (rm -rf /etc/govless /run/govless)
    # never deletes logged Steps 1a-4 failures and Step 11 never recreates /run/govless/cli.
    local _tmp_base="${TMPDIR:-/tmp}"
    while [ "${#_tmp_base}" -gt 1 ] && [ "${_tmp_base%/}" != "$_tmp_base" ]; do _tmp_base="${_tmp_base%/}"; done
    case "$_tmp_base" in
        ""|/run/govless|/run/govless/*) _tmp_base="/tmp" ;;
    esac
    local _rem_tmp="" _flog=""
    local _REMOVE_FAIL_LOG=""
    _rem_tmp=$(umask 077 && mktemp -d "${_tmp_base}/govless-remove.XXXXXX" 2>/dev/null || true)
    if [ -n "$_rem_tmp" ]; then
        _flog="${_rem_tmp}/govless_remove_failures.log"
    else
        _flog=$(umask 077 && mktemp "${_tmp_base}/govless-remove-failures.log.XXXXXX" 2>/dev/null || true)
    fi
    _REMOVE_FAIL_LOG="$_flog"
    if [ -n "$_flog" ]; then
        ( umask 077 && : > "$_flog" ) 2>/dev/null || true
    fi
    # A rollback of an install by install key (lib/keyinstall.sh) keeps our
    # command, its code and the key-install state: it removes them itself,
    # last, only once nothing else is left (K0 п. 11) — an incomplete rollback
    # is then run again by that same command. The menu removes everything.
    local keep_self="${KI_RM_KEEP_SELF:-0}"

    # 1a. «Прокси для API Telegram»: отдельный xray (govless-egress), ноги
    # AmneziaWG (govless-awg@kawgN + govless-awg-reconcile.timer) и пробник
    # потерь (govless-egress-probe.timer) — свои юниты, в список ниже не входят.
    # Снимаем его ДО остановки сервисов: egress_disable перезапускает бота,
    # чтобы тот забыл прокси, а бот через Requires= поднимает govlessctl.
    if type egress_uninstall_all >/dev/null 2>&1; then
        remove_try "uninstall Telegram-API egress" egress_uninstall_all
    elif type egress_disable >/dev/null 2>&1; then
        remove_try "disable Telegram-API egress" egress_disable
    fi
    local _awg_u
    while IFS= read -r _awg_u; do
        [ -n "$_awg_u" ] || continue
        systemctl disable --now "$_awg_u" >/dev/null 2>&1 || true
        systemctl reset-failed "$_awg_u" >/dev/null 2>&1 || true
    done < <(systemctl list-units --all --plain --no-legend 'govless-awg@*.service' 2>/dev/null | awk '{print $1}')
    systemctl disable --now govless-awg-reconcile.timer govless-awg-reconcile.service \
        govless-egress-probe.timer govless-egress-probe.service govless-egress.service >/dev/null 2>&1 || true
    systemctl reset-failed govless-awg-reconcile.timer govless-awg-reconcile.service \
        govless-egress-probe.timer govless-egress-probe.service govless-egress.service >/dev/null 2>&1 || true
    rm -f /etc/systemd/system/govless-awg@.service \
          /etc/systemd/system/govless-awg-reconcile.service \
          /etc/systemd/system/govless-awg-reconcile.timer \
          /etc/systemd/system/govless-egress.service \
          /etc/systemd/system/govless-egress-probe.service \
          /etc/systemd/system/govless-egress-probe.timer \
          /etc/systemd/system/multi-user.target.wants/govless-awg@*.service \
          /etc/systemd/system/timers.target.wants/govless-awg-reconcile.timer \
          /etc/systemd/system/timers.target.wants/govless-egress-probe.timer 2>/dev/null
    systemctl daemon-reload 2>/dev/null || true

    # 1. Stop everything goVLESS-related (remove_try for failure summary).
    # Each timer goes before its oneshot companion, and both are stopped here,
    # before step 4 unlinks the unit files (an in-flight tunnel-health /
    # audit-prune run would otherwise outlive its own unit file).
    for svc in govless-bot govlessctl cloudflared-url.path cloudflared-url.service \
               cloudflared-quick webapp-frontend tunnel-health.timer tunnel-health.service \
               govless-audit-prune.timer govless-audit-prune.service "$XUI_SERVICE"; do
        systemctl cat "$svc" >/dev/null 2>&1 || continue
        remove_try "stop $svc" systemctl stop "$svc"
        remove_try "disable $svc" systemctl disable "$svc"
        systemctl reset-failed "$svc" >/dev/null 2>&1 || true
    done

    # 2. Remove 3X-UI + Xray + creds (via remove_try for failure summary)
    remove_try "uninstall 3X-UI + Xray" remove_xui

    # 3. Remove Pro site + LE certs scoped to our active Pro domain + renewal hook
    systemctl stop nginx 2>/dev/null || true
    rm -f "$NGINX_SITE_CONF" "$NGINX_SITE_LINK" \
          /etc/letsencrypt/renewal-hooks/deploy/govless-restart.sh 2>/dev/null
    if [ -f "${WEBSITE_ROOT}/.govless-owned" ]; then
        rm -rf "$WEBSITE_ROOT"
    fi
    local cur_mode pro_domain
    cur_mode=$(config_get "mode" 2>/dev/null || true)
    pro_domain=$(config_get "domain" 2>/dev/null || true)
    if [ "$cur_mode" = "pro" ] && [ -n "$pro_domain" ]; then
        if command -v certbot &>/dev/null; then
            certbot delete --cert-name "$pro_domain" --non-interactive 2>/dev/null || true
        fi
        rm -rf "/etc/letsencrypt/live/$pro_domain" \
               "/etc/letsencrypt/archive/$pro_domain" \
               "/etc/letsencrypt/renewal/${pro_domain}.conf" 2>/dev/null
    fi
    if command -v crontab >/dev/null 2>&1; then
        local _rm_ct=""
        _rm_ct=$(crontab -l 2>/dev/null || true)
        if grep -qF "certbot renew --quiet --post-hook 'systemctl reload nginx'" <<<"$_rm_ct"; then
            if [ -z "$(ls /etc/letsencrypt/renewal/*.conf 2>/dev/null)" ]; then
                (printf '%s\n' "$_rm_ct" | grep -vF "certbot renew --quiet --post-hook 'systemctl reload nginx'" || true) | crontab - 2>/dev/null || true
            fi
        fi
    fi

    # 4. Phase A systemd units (if installed)
    rm -f /etc/systemd/system/govless-bot.service \
          /etc/systemd/system/govlessctl.service \
          /etc/systemd/system/cloudflared-quick.service \
          /etc/systemd/system/cloudflared-url.service \
          /etc/systemd/system/cloudflared-url.path \
          /etc/systemd/system/tunnel-health.service \
          /etc/systemd/system/tunnel-health.timer \
          /etc/systemd/system/govless-audit-prune.service \
          /etc/systemd/system/govless-audit-prune.timer \
          /etc/systemd/system/webapp-frontend.service \
          /etc/systemd/system/multi-user.target.wants/cloudflared-url.path \
          /etc/systemd/system/multi-user.target.wants/cloudflared-quick.service \
          /etc/systemd/system/multi-user.target.wants/webapp-frontend.service \
          /etc/systemd/system/multi-user.target.wants/govless-bot.service \
          /etc/systemd/system/multi-user.target.wants/govlessctl.service \
          /etc/systemd/system/timers.target.wants/tunnel-health.timer \
          /etc/systemd/system/timers.target.wants/govless-audit-prune.timer 2>/dev/null
    systemctl daemon-reload 2>/dev/null || true
    # Юнит без файла, но с живым процессом («not-found active») systemd всё
    # равно умеет остановить. Добиваем всё, что успело подняться снова.
    for svc in govless-bot govlessctl cloudflared-url.path cloudflared-url.service \
               cloudflared-quick webapp-frontend tunnel-health.timer tunnel-health \
               govless-audit-prune.timer govless-audit-prune; do
        if systemctl is-active --quiet "$svc" 2>/dev/null; then
            remove_try "stop leftover $svc" systemctl stop "$svc"
        fi
        systemctl reset-failed "$svc" >/dev/null 2>&1 || true
    done

    # 5. Application + data + runtime dirs
    rm -rf "$GOVLESS_DIR"          # /opt/govless (config, legacy state.db, webapp)
    rm -rf /var/lib/govless
    [ "$keep_self" = 1 ] || rm -rf /opt/govless-installer  # bootstrap.sh clone path
    rm -rf /etc/govless /run/govless
    rm -f /etc/tmpfiles.d/govless.conf \
          /etc/logrotate.d/govless \
          /etc/sysctl.d/99-govless-bbr.conf \
          /run/govlessctl.sock \
          /run/govless_acme_had_nginx \
          /run/lock/govless-site-template.lock \
          /run/lock/govless-backup.lock \
          "$CREDENTIALS_FILE" 2>/dev/null
    if [ -d /var/www/certbot ]; then
        rmdir /var/www/certbot/.well-known/acme-challenge /var/www/certbot/.well-known /var/www/certbot 2>/dev/null || true
    fi
    [ -d "/root/goVLESS" ] && rm -rf "/root/goVLESS"
    if [ -n "${SUDO_USER:-}" ]; then
        local _sudo_home
        _sudo_home=$(getent passwd "$SUDO_USER" 2>/dev/null | cut -d: -f6)
        [ -n "$_sudo_home" ] && [ -d "${_sudo_home}/goVLESS" ] && rm -rf "${_sudo_home}/goVLESS"
    fi

    # 6. govless user & groups (govless + govless-sock, if Phase A created them; R4-L08 / U26-SEC-01)
    local _gg
    for _gg in govless govless-sock; do
        if getent group "$_gg" >/dev/null 2>&1; then
            for _gu in www-data nginx govless; do
                id "$_gu" >/dev/null 2>&1 && gpasswd -d "$_gu" "$_gg" >/dev/null 2>&1 || true
            done
        fi
    done
    if id govless &>/dev/null; then
        userdel govless 2>/dev/null || true
    fi
    for _gg in govless govless-sock; do
        getent group "$_gg" >/dev/null 2>&1 && groupdel "$_gg" 2>/dev/null || true
    done

    # 7. CLI symlinks & Phase-A helper binaries (+ cloudflared binary/apt source cleanup: U26-01)
    rm -f /usr/local/bin/govlessctl \
          /usr/local/bin/govless-bot \
          /usr/local/bin/govless-xui-sync \
          /usr/local/bin/govless-tunnel-url-extract \
          /usr/local/bin/govless-tunnel-health-check \
          /usr/local/bin/govless-tunnel-escalation-check \
          /usr/local/bin/govless-audit-prune 2>/dev/null
    if [ -L /usr/local/bin/cloudflared ] || { [ -f /usr/local/bin/cloudflared ] && ! dpkg -S /usr/local/bin/cloudflared >/dev/null 2>&1; }; then
        rm -f /usr/local/bin/cloudflared 2>/dev/null || true
    fi
    rm -f /etc/apt/sources.list.d/cloudflared.list 2>/dev/null || true
    if [ -f /usr/share/keyrings/cloudflare-main.gpg ] \
       && ! grep -rqsF '/usr/share/keyrings/cloudflare-main.gpg' /etc/apt/sources.list /etc/apt/sources.list.d/ 2>/dev/null; then
        rm -f /usr/share/keyrings/cloudflare-main.gpg 2>/dev/null || true
    fi
    [ "$keep_self" = 1 ] || rm -f /usr/local/bin/govless

    # 7b. Install by install key: the port registry entry (K11.2 — the owner
    # removes it on removal) and the key-install state. Absent on menu installs.
    rm -f "${KI_PORTS_DIR:-/etc/go-ports.d}/govless.json" 2>/dev/null
    [ "$keep_self" = 1 ] || rm -rf "${KI_STATE_DIR:-/var/lib/govless-keyinstall}" 2>/dev/null
    [ "$keep_self" = 1 ] || _remove_ki_lock_file

    # 8. nginx WebApp config & snippet (Phase A)
    rm -f /etc/nginx/snippets/govless-webapp.conf \
          /etc/nginx/sites-enabled/govless-webapp.conf \
          /etc/nginx/sites-available/govless-webapp.conf 2>/dev/null
    if _nginx_has_other_vhosts; then
        systemctl start nginx 2>/dev/null || true
    fi

    # 9. Logs + journal traces (best-effort, not all distros support per-unit vacuum)
    rm -rf /var/log/x-ui 2>/dev/null
    rm -f /var/log/cloudflared.log \
          /var/log/cloudflared-quick.log \
          /var/log/govless-tunnel.log \
          /var/log/govless-tunnel-health.log 2>/dev/null
    for unit in govless-bot govlessctl cloudflared-quick tunnel-health \
                govless-audit-prune webapp-frontend x-ui; do
        journalctl --rotate 2>/dev/null
        journalctl --vacuum-time=1s --unit="${unit}.service" 2>/dev/null || true
    done

    # 10. acme.sh & IP panel cert — uninstall acme.sh including its cronjob and dir if ours
    if [ -d /root/.acme.sh ] && grep -q "potap1978\|govless" /root/.acme.sh/account.conf 2>/dev/null; then
        /root/.acme.sh/acme.sh --uninstall >/dev/null 2>&1 || true
        if command -v crontab >/dev/null 2>&1; then
            local _acme_ct=""
            _acme_ct=$(crontab -l 2>/dev/null || true)
            if grep -q "/root/.acme.sh" <<<"$_acme_ct"; then
                (printf '%s\n' "$_acme_ct" | grep -v "/root/.acme.sh" || true) | crontab - 2>/dev/null || true
            fi
        fi
        rm -rf /root/.acme.sh 2>/dev/null
    fi
    rm -rf /root/cert/ip 2>/dev/null

    # 11. Runtime & /tmp leftovers (preserve private failure log only if a step failed)
    # R7-LC-01: Never call _gv_runtime_dir here (Step 5 deleted /run/govless, and
    # calling _gv_runtime_dir would recreate orphan /run/govless/cli after uninstall).
    local _existing_rt="" _cand_rt=""
    for _cand_rt in "${GOVLESS_RUNTIME_DIR:-}" "${_GV_RUNTIME_DIR:-}"; do
        while [ "${#_cand_rt}" -gt 1 ] && [ "${_cand_rt%/}" != "$_cand_rt" ]; do _cand_rt="${_cand_rt%/}"; done
        [ -n "$_cand_rt" ] || continue
        case "$_cand_rt" in
            /run/govless|/run/govless/*) continue ;;
        esac
        if [ -d "$_cand_rt" ] && [ ! -L "$_cand_rt" ] && _gv_runtime_dir_is_safe "$_cand_rt"; then
            _existing_rt="$_cand_rt"
            break
        fi
    done
    [ -n "$_existing_rt" ] && rm -rf "${_existing_rt}"/govless_* "${_existing_rt}"/x-ui-linux-* 2>/dev/null || true
    rm -rf /tmp/govless_* /tmp/x-ui-linux-* 2>/dev/null || true
    if [ -n "$_flog" ] && [ -s "$_flog" ]; then
        _remove_report_failures "$_flog"
    else
        if [ -n "$_rem_tmp" ]; then
            rm -rf "$_rem_tmp" 2>/dev/null || true
        elif [ -n "$_flog" ]; then
            rm -f "$_flog" 2>/dev/null || true
        fi
    fi

    log_success "$(t remove_all_done)"
}

# ── Legacy alias (kept for back-compat with any caller using old name) ──
remove_all() {
    remove_everything
}

# ── Configure panel TLS + sub-server-bind + UI language ─────────────────
# Called after install_3xui completes, before extract_credentials.
#
# Strategy:
#  1. Try Let's Encrypt shortlived cert for IP (~6 days, auto-renews via
#     acme.sh cron). This is the same mechanism 3X-UI's management script
#     uses via ssl_cert_issue_for_ip — we just call acme.sh directly so we
#     can run non-interactively.
#  2. If LE fails (rate limit, port 80 in use, network), fall back to a
#     long-lived (825-day) self-signed cert. Panel still gets HTTPS,
#     user accepts cert once in browser.
#
# Also fixes B3 ('webPort 0' warning) by writing settings directly via sqlite
# instead of partial API payload. Subscription server binding is owned by
# configure_sub_server below.
# Retire a Lite 6-day shortlived IP certificate from acme.sh when switching to
# Pro so the background cronjob stops restarting nginx/x-ui in Pro mode.
_retire_acme_ip_cert() {
    local ip="${1:-}"
    [ -n "$ip" ] && _valid_ip "$ip" || return 0
    local acme_dir
    for acme_dir in "/root/.acme.sh" "${HOME:-/root}/.acme.sh"; do
        [ -d "$acme_dir" ] || continue
        if [ -x "${acme_dir}/acme.sh" ]; then
            "${acme_dir}/acme.sh" --remove -d "$ip" --ecc >/dev/null 2>&1 || true
            "${acme_dir}/acme.sh" --remove -d "$ip" >/dev/null 2>&1 || true
        fi
        rm -rf "${acme_dir:?}/${ip}_ecc" "${acme_dir:?}/${ip}" 2>/dev/null || true
    done
    return 0
}

# TLS-1: Check whether acme.sh holds renewal metadata & cronjob for this Lite IP cert.
_govless_acme_ip_conf_exists() {
    local ip="${1:-}" acme_home="${HOME:-/root}/.acme.sh"
    [ -n "$ip" ] || return 1
    [ -x "${acme_home}/acme.sh" ] || return 1
    [ -f "${acme_home}/${ip}_ecc/${ip}.conf" ] || [ -f "${acme_home}/${ip}/${ip}.conf" ]
}

_govless_acme_ip_renewal_healthy() {
    local ip="${1:-}" _ct=""
    _govless_acme_ip_conf_exists "$ip" || return 1
    command -v crontab >/dev/null 2>&1 || return 1
    _ct=$(crontab -l 2>/dev/null || true)
    grep -qF ".acme.sh" <<<"$_ct"
}

_govless_heal_acme_cronjob() {
    local acme_home="${HOME:-/root}/.acme.sh" _ct=""
    [ -x "${acme_home}/acme.sh" ] || return 1
    if ! command -v crontab >/dev/null 2>&1; then
        declare -F ensure_cron_installed >/dev/null 2>&1 && ensure_cron_installed >/dev/null 2>&1 || true
    fi
    command -v crontab >/dev/null 2>&1 || return 1
    _ct=$(crontab -l 2>/dev/null || true)
    if ! grep -qF ".acme.sh" <<<"$_ct"; then
        "${acme_home}/acme.sh" --install-cronjob >/dev/null 2>&1 || true
        _ct=$(crontab -l 2>/dev/null || true)
    fi
    grep -qF ".acme.sh" <<<"$_ct"
}

# Validate that an IP panel certificate exists, has >48h remaining, covers
# $server_ip in Subject Alternative Name, and (when require_ca=1) is CA-issued
# rather than our 825-day self-signed fallback (CN=goVLESS-panel / self-issued).
_govless_panel_ip_cert_valid() {
    local crt="$1" key="$2" server_ip="$3" require_ca="${4:-1}"
    [ -s "$crt" ] && [ -s "$key" ] || return 1
    openssl x509 -in "$crt" -noout -checkend 172800 >/dev/null 2>&1 || return 1

    if [ -n "$server_ip" ]; then
        local check_out san_out ip_re
        check_out=$(openssl x509 -in "$crt" -noout -checkip "$server_ip" 2>/dev/null || true)
        if printf '%s\n' "$check_out" | grep -q "does NOT match"; then
            return 1
        elif ! printf '%s\n' "$check_out" | grep -q "does match"; then
            san_out=$(openssl x509 -in "$crt" -noout -ext subjectAltName 2>/dev/null || true)
            ip_re="${server_ip//./\\.}"
            printf '%s\n' "$san_out" | grep -qE "IP Address:${ip_re}([,[:space:]]|$)" || return 1
        fi
    fi

    if [ "$require_ca" = "1" ]; then
        local subj iss subj_norm iss_norm
        subj=$(openssl x509 -in "$crt" -noout -subject -nameopt RFC2253 2>/dev/null \
            || openssl x509 -in "$crt" -noout -subject 2>/dev/null || true)
        iss=$(openssl x509 -in "$crt" -noout -issuer -nameopt RFC2253 2>/dev/null \
            || openssl x509 -in "$crt" -noout -issuer 2>/dev/null || true)
        subj_norm=$(printf '%s' "${subj#subject=}" | tr -d '[:space:]')
        iss_norm=$(printf '%s' "${iss#issuer=}" | tr -d '[:space:]')
        # RFC 5280 IP-only DV certs (e.g. Let's Encrypt 6-day shortlived IP profile)
        # carry an empty Subject RDNSequence (subj_norm=""); require non-empty issuer
        # and reject self-signed CN=goVLESS-panel or self-issued (subj == iss).
        [ -n "$iss_norm" ] || return 1
        case "$subj_norm" in
            *CN=goVLESS-panel*) return 1 ;;
        esac
        [ "$subj_norm" = "$iss_norm" ] && return 1
    fi
    return 0
}

configure_panel_tls() {
    local lang_code="${1:-en}"
    local server_ip="${2:-}"
    # Pro mode: the panel should be reachable at https://<domain>:<port> with a
    # browser-valid certificate. Param 3 (or config domain when mode=pro) selects
    # the domain's Let's Encrypt cert; otherwise (Lite / no cert yet) use IP cert.
    # Use ${3-...} (unset-only), NOT ${3:-...}: switch_mode (Pro -> Lite) passes
    # an explicit empty string "" in $3 to force the IP cert branch.
    local _cfg_domain=""
    if [ "$(config_get mode "lite" 2>/dev/null || echo lite)" = "pro" ]; then
        _cfg_domain=$(config_get domain 2>/dev/null || true)
    fi
    local domain="${3-${_cfg_domain}}"
    [ -z "$server_ip" ] && server_ip=$(get_server_ip 2>/dev/null) || true

    local lang_panel="en-US"
    [ "$lang_code" = "ru" ] && lang_panel="ru-RU"

    local crt key
    local le_crt="/etc/letsencrypt/live/${domain}/fullchain.pem"
    local le_key="/etc/letsencrypt/live/${domain}/privkey.pem"
    if [ -n "$domain" ] && [ -f "$le_crt" ] && [ -f "$le_key" ]; then
        # Pro: reuse the domain LE cert (same one VPN/sub use). Auto-renews via
        # certbot; x-ui re-reads it on restart (consistent with the sub server).
        crt="$le_crt"
        key="$le_key"
        _retire_acme_ip_cert "$server_ip"
        log_dim "$(tf xui_paneltls_domain "$domain")"
    else
        # Lite / pre-cert: Let's Encrypt shortlived IP cert (or self-signed fallback).
        local cert_dir="/root/cert/ip"
        mkdir -p "$cert_dir"
        crt="${cert_dir}/${server_ip}.crt"
        key="${cert_dir}/${server_ip}.key"

        local require_ca=1
        [ "${GOVLESS_PANEL_CERT_SELFSIGNED:-0}" = "1" ] && require_ca=0

        # If /usr/bin/x-ui (20 -> 6) wrote valid fullchain.pem / privkey.pem
        # directly after wiping /root/cert/ip, adopt them before checking reuse.
        if { [ ! -s "$crt" ] || [ ! -s "$key" ]; } \
           && [ -f "${cert_dir}/fullchain.pem" ] && [ ! -L "${cert_dir}/fullchain.pem" ] \
           && [ -f "${cert_dir}/privkey.pem" ] && [ ! -L "${cert_dir}/privkey.pem" ] \
           && _govless_panel_ip_cert_valid "${cert_dir}/fullchain.pem" "${cert_dir}/privkey.pem" "$server_ip" "$require_ca"; then
            cp -f "${cert_dir}/fullchain.pem" "$crt" 2>/dev/null || true
            cp -f "${cert_dir}/privkey.pem" "$key" 2>/dev/null || true
            chmod 644 "$crt" 2>/dev/null || true
            chmod 600 "$key" 2>/dev/null || true
        fi

        # Skip cert issuance only if existing cert is valid >48h, matches SAN
        # for $server_ip, and (when require_ca=1) is CA-issued AND acme.sh renewal
        # tracking + crontab are healthy (TLS-1). If only crontab is missing while
        # ${ip}_ecc/${ip}.conf exists, reinstall the cronjob without burning an LE issuance.
        local need_issue=true
        if _govless_panel_ip_cert_valid "$crt" "$key" "$server_ip" "$require_ca"; then
            if [ "$require_ca" = "0" ]; then
                log_dim "$(tf xui_paneltls_reuse "$crt")"
                need_issue=false
            elif _govless_acme_ip_renewal_healthy "$server_ip"; then
                log_dim "$(tf xui_paneltls_reuse "$crt")"
                need_issue=false
            elif _govless_acme_ip_conf_exists "$server_ip" && _govless_heal_acme_cronjob; then
                log_dim "$(tf xui_paneltls_reuse "$crt")"
                need_issue=false
            fi
        fi

        # Install by install key: no acme.sh (it comes from GitHub) — straight
        # to the self-signed cert, the same one the fallback below makes (K0 п. 2).
        if $need_issue && [ "${GOVLESS_PANEL_CERT_SELFSIGNED:-0}" = "1" ]; then
            rm -f "${cert_dir}/fullchain.pem" "${cert_dir}/privkey.pem" 2>/dev/null || true
            openssl req -x509 -newkey rsa:2048 -nodes -days 825 \
                -keyout "$key" -out "$crt" \
                -subj "/CN=goVLESS-panel" \
                -addext "subjectAltName=IP:${server_ip},IP:127.0.0.1,DNS:localhost" \
                2>/dev/null || { log_error "$(t panel_cert_failed_all)"; return 1; }
            chmod 600 "$key"
            chmod 644 "$crt"
            need_issue=false
        fi
        if $need_issue; then
            # Try the Let's Encrypt shortlived IP cert (the same browser-valid
            # ~6-day auto-renewing cert 3X-UI issues via ssl_cert_issue_for_ip) up
            # to 3 times. Only after 3 failures fall back to a self-signed cert and
            # WARN the user. Identical on panel v3.x and v2.x — the cert is
            # applied via x-ui.db (webCertFile/webKeyFile), which both versions read.
            local _cert_ok=false _try
            for _try in 1 2 3; do
                log_info "$(tf panel_cert_attempt "$_try")"
                if _govless_issue_panel_cert "$server_ip" "$crt" "$key"; then
                    _cert_ok=true; break
                fi
                [ "$_try" -lt 3 ] && sleep 2
            done
            if $_cert_ok; then
                log_success "$(t panel_cert_le_ok)"
            else
                log_warning "$(t panel_cert_le_failed)"
                rm -f "${cert_dir}/fullchain.pem" "${cert_dir}/privkey.pem" 2>/dev/null || true
                openssl req -x509 -newkey rsa:2048 -nodes -days 825 \
                    -keyout "$key" -out "$crt" \
                    -subj "/CN=goVLESS-panel" \
                    -addext "subjectAltName=IP:${server_ip},IP:127.0.0.1,DNS:localhost" \
                    2>/dev/null || {
                        log_error "$(t panel_cert_failed_all)"
                        return 1
                    }
                chmod 600 "$key"
                chmod 644 "$crt"
                log_warning "$(t panel_cert_selfsigned_note)"
            fi
        fi

        # Maintain symlinks expected by /usr/bin/x-ui (20 -> 4 Show Existing Domains)
        chmod 600 "$key" 2>/dev/null || true
        chmod 644 "$crt" 2>/dev/null || true
        ln -sfn "${server_ip}.crt" "${cert_dir}/fullchain.pem" 2>/dev/null || true
        ln -sfn "${server_ip}.key" "${cert_dir}/privkey.pem" 2>/dev/null || true
    fi

    # Apply settings via sqlite (avoids partial-API-payload bug B3)
    if ! command -v sqlite3 &>/dev/null || [ ! -f "$XUI_DB" ]; then
        log_warning "$(t xui_paneltls_skip)"
        return 1
    fi
    # NOTE: x-ui's `settings` table has no UNIQUE key on `key`, so INSERT OR
    # REPLACE APPENDS duplicate rows instead of updating, and x-ui may then read
    # a stale/empty row (e.g. empty webCertFile => panel stays HTTP). Delete
    # these keys first, then insert exactly one row each.
    sqlite3 -init /dev/null -batch "$XUI_DB" >/dev/null <<SQL
PRAGMA busy_timeout = 5000;
BEGIN IMMEDIATE;
DELETE FROM settings WHERE key IN ('webCertFile', 'webKeyFile', 'webLang');
INSERT INTO settings (key, value) VALUES ('webCertFile', '${crt}');
INSERT INTO settings (key, value) VALUES ('webKeyFile',  '${key}');
INSERT INTO settings (key, value) VALUES ('webLang',     '${lang_panel}');
COMMIT;
SQL

    # Enable subscription server (random port + random path) before the
    # post-install QR/subscription flow reads regenerated links.
    configure_sub_server 2>/dev/null || log_warning "$(t xui_subsrv_skipped)"

    if [ "${GOVLESS_DEFER_XUI_RESTART:-0}" = "1" ]; then
        GOVLESS_XUI_RESTART_DEFERRED=1
        [ -n "${GOVLESS_DEFER_RESTART_MARKER:-}" ] && : > "$GOVLESS_DEFER_RESTART_MARKER" 2>/dev/null || true
    else
        systemctl reset-failed x-ui 2>/dev/null || true
        systemctl restart x-ui 2>/dev/null || true
        sleep 2
    fi

    log_success "$(tf xui_paneltls_ok "$lang_panel")"
    return 0
}

# ── Internal: try Let's Encrypt shortlived cert for IP ────────────────
_govless_issue_panel_cert() {
    local server_ip="$1"
    local crt="$2"
    local key="$3"

    # Initialize acme issue log securely inside private runtime dir BEFORE get.acme.sh
    # so pre-check / cron / network errors are never lost and /tmp squatting cannot DoS it.
    local _rt acme_log
    _rt=$(_gv_runtime_dir) || return 1
    acme_log="${_rt}/govless_acme_issue.log"
    if [ -L "$acme_log" ] || [ -d "$acme_log" ] || { [ -e "$acme_log" ] && [ ! -O "$acme_log" ]; }; then
        rm -f "$acme_log" 2>/dev/null || return 1
    fi
    ( umask 077 && : >> "$acme_log" ) 2>/dev/null || return 1
    chmod 600 "$acme_log" 2>/dev/null || true
    printf '\n=== [%s] _govless_issue_panel_cert %s ===\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$server_ip" >>"$acme_log" 2>/dev/null || true

    # Guard: acme.sh requires crontab both for _precheck() during install and
    # for 6-day shortlived IP-cert auto-renewal.
    if ! command -v crontab >/dev/null 2>&1; then
        if declare -F ensure_cron_installed >/dev/null 2>&1; then
            ensure_cron_installed >>"$acme_log" 2>&1 || true
        fi
    fi

    # Install acme.sh if missing (canonical method: curl | sh -s email=...)
    if [ ! -x "$HOME/.acme.sh/acme.sh" ]; then
        # On RU servers raw.githubusercontent.com is often throttled by DPI: the
        # connection opens but stalls at 0 bytes, and get.acme.sh's online
        # installer has no timeout, so the whole install would hang forever.
        # Bound it hard (live spinner so it never looks frozen); on
        # timeout/failure fall through to the self-signed cert.
        gv_step "Installing acme.sh (SSL auto-renew)" \
            timeout -k 10 90 bash -c '
                set -o pipefail
                _ga=$(mktemp "$2/getacme.XXXXXX") || exit 1
                chmod 600 "$_ga" 2>/dev/null || true
                trap "rm -f \"$_ga\" 2>/dev/null || true" EXIT
                {
                    curl -q -fsSL --connect-timeout 12 --max-time 80 https://get.acme.sh -o "$_ga" \
                        && sh "$_ga" "email=admin@govless.app"
                } 2>&1 | tee -a "$1"
            ' _ "$acme_log" "$_rt"
        local _arc=$?
        rm -f "${_rt}"/getacme.* 2>/dev/null || true
        if [ $_arc -ne 0 ] || [ ! -x "$HOME/.acme.sh/acme.sh" ]; then
            pkill -f 'acme\.sh.*install-online' 2>/dev/null || true
            pkill -f 'raw\.githubusercontent\.com/acmesh' 2>/dev/null || true
            log_dim "$(tf xui_acme_install_fail "$_arc" "$acme_log")"
            return 1
        fi
    fi

    # Install socat for standalone mode
    if ! command -v socat >/dev/null 2>&1; then
        if declare -F _gv_install_pkgs >/dev/null 2>&1; then
            _gv_install_pkgs socat || { log_dim "$(t xui_socat_missing)"; return 1; }
        else
            apt_install socat || { log_dim "$(t xui_socat_missing)"; return 1; }
        fi
    fi

    # Free port 80 for HTTP-01 challenge: only stop nginx if it was active,
    # recording a marker in /run so neither --post-hook nor post-run cleanup
    # ever starts nginx when it was stopped/disabled (e.g. goVLESS Lite).
    local nginx_marker="/run/govless_acme_had_nginx"
    rm -f "$nginx_marker" 2>/dev/null || true
    if systemctl is-active --quiet nginx 2>/dev/null; then
        : > "$nginx_marker" 2>/dev/null || true
        systemctl stop nginx 2>/dev/null || true
    fi

    # Check if any non-nginx process is holding TCP :80 before standalone HTTP-01
    local port80_line port80_holder
    port80_line=$(check_port 80 2>/dev/null || true)
    if [ -n "$port80_line" ]; then
        port80_holder=$(printf '%s\n' "$port80_line" | sed -n 's/.*users:(("\([^"]*\)".*/\1/p')
        [ -z "$port80_holder" ] && port80_holder="$port80_line"
        printf 'WARN: TCP :80 is in use before standalone HTTP-01: %s\n' "$port80_line" >>"$acme_log" 2>/dev/null || true
        log_warning "$(tf panel_cert_port80_busy "$port80_holder")"
    fi

    local pre_hook='if systemctl is-active --quiet nginx 2>/dev/null; then : > /run/govless_acme_had_nginx && systemctl stop nginx 2>/dev/null || true; fi'
    local post_hook='if [ -f /run/govless_acme_had_nginx ]; then rm -f /run/govless_acme_had_nginx; systemctl start nginx 2>/dev/null || true; fi'

    # S-2: If UFW is already active with default-deny incoming, allow 80/tcp for
    # standalone HTTP-01 issuance & renewal (never enable an inactive ufw).
    if command -v ufw >/dev/null 2>&1; then
        local _ufw_st
        _ufw_st=$(ufw status 2>/dev/null || true)
        if printf '%s\n' "$_ufw_st" | grep -q '^Status: active' \
           && ! printf '%s\n' "$_ufw_st" | grep -qE '^80(/tcp)?[[:space:]]+ALLOW'; then
            ufw allow 80/tcp >/dev/null 2>&1 || true
        fi
    fi

    # Issue cert using LE shortlived profile (6-7 day validity, auto-renews)
    "$HOME/.acme.sh/acme.sh" --set-default-ca --server letsencrypt >>"$acme_log" 2>&1
    "$HOME/.acme.sh/acme.sh" --issue -d "$server_ip" --standalone \
        --server letsencrypt \
        --certificate-profile shortlived \
        --days 6 \
        --httpport 80 \
        --keylength ec-384 \
        --pre-hook  "$pre_hook" \
        --post-hook "$post_hook" \
        --force \
        >>"$acme_log" 2>&1
    local rc=$?

    if [ -f "$nginx_marker" ]; then
        rm -f "$nginx_marker" 2>/dev/null || true
        systemctl start nginx 2>/dev/null || true
    fi

    if [ $rc -ne 0 ]; then
        log_dim "$(tf xui_le_rc "$rc" "$acme_log")"
        return 1
    fi

    # Install cert files to known paths, register reload hook for renew
    local cert_dir
    cert_dir="$(dirname "$crt")"
    "$HOME/.acme.sh/acme.sh" --install-cert -d "$server_ip" --ecc \
        --key-file       "$key" \
        --fullchain-file "$crt" \
        --reloadcmd      "systemctl restart x-ui" \
        >>"$acme_log" 2>&1 || return 1

    chmod 600 "$key"
    chmod 644 "$crt"
    ln -sfn "$(basename "$crt")" "${cert_dir}/fullchain.pem" 2>/dev/null || true
    ln -sfn "$(basename "$key")" "${cert_dir}/privkey.pem" 2>/dev/null || true
    # TLS-1: Always ensure acme.sh cronjob is registered even if ~/.acme.sh pre-existed without crontab.
    local _le_ct=""
    command -v crontab >/dev/null 2>&1 && _le_ct=$(crontab -l 2>/dev/null || true)
    if ! command -v crontab >/dev/null 2>&1 || ! grep -qF ".acme.sh" <<<"$_le_ct"; then
        declare -F ensure_cron_installed >/dev/null 2>&1 && ensure_cron_installed >>"$acme_log" 2>&1 || true
        "$HOME/.acme.sh/acme.sh" --install-cronjob >>"$acme_log" 2>&1 || true
    fi
    log_success "$(tf xui_le_ok "$server_ip")"
    return 0
}

# ── Repair: force re-detect IP, heal panel TLS & creds, ensure sub-server, regen links ──
# Idempotent fix-it-all for the common "I changed IP/port/path/cert and
# nothing in goVLESS reflects it" complaint. Does NOT touch user data
# (clients, traffic, admins) — only the derived/cached state.
repair_user_facing() {
    _gv_pause_apt_background
    log_step "$(t repair_start)"

    # N-4 / Nit-1: Warn clearly if 3X-UI was migrated to PostgreSQL via `x-ui -> 25 -> 2`.
    if _xui_uses_postgres; then
        log_warning "$(t dashboard_postgres_warn)"
    fi
    if _whitevpn_active; then
        echo -e "  ${YELLOW}$(t dashboard_whitevpn_warn)${NC}" >&2
    fi
    local _unsafe_fp=""
    if _unsafe_fp=$(_xui_unsafe_fp); then
        echo -e "  ${YELLOW}$(tf dashboard_fp_unsafe_warn "$_unsafe_fp")${NC}" >&2
    fi

    # 1. Force re-detect public IP (ignore whatever's in config — may be stale)
    local fresh_ip cur_ip target_ip
    cur_ip=$(config_get server_ip "")
    fresh_ip=$(get_server_ip 2>/dev/null)
    target_ip="$cur_ip"
    if [ -n "$fresh_ip" ] && { _valid_ip "$fresh_ip" || _valid_ipv6 "$fresh_ip"; }; then
        target_ip="$fresh_ip"
        if [ "$fresh_ip" != "$cur_ip" ]; then
            log_info "$(tf repair_ip_changed "${cur_ip:-<none>}" "${fresh_ip}")"
            config_set "server_ip" "$fresh_ip"
        else
            log_info "$(tf repair_ip_same "${fresh_ip}")"
        fi
    else
        log_warning "$(t repair_ip_fail)"
    fi

    local mode is_ki=false _xui_restarted=false
    mode=$(config_get mode "lite" 2>/dev/null || echo "lite")
    [ -z "$mode" ] && mode="lite"
    if [ "${KI_ACTIVE:-0}" = "1" ] \
       || [ -f /etc/govless-keyinstall/state.json ] \
       || [ -f "${KI_STATE:-/var/lib/govless-keyinstall/state.json}" ] \
       || [ -f /var/lib/govless-keyinstall/state.json ]; then
        is_ki=true
    fi

    # 2. Lite port-80 nginx teardown & panel TLS certificate healing
    local db_crt="" db_key=""
    if command -v sqlite3 >/dev/null 2>&1 && [ -f "$XUI_DB" ]; then
        db_crt=$(sqlite3 -init /dev/null -cmd ".timeout 5000" -batch -noheader -list "$XUI_DB" "SELECT value FROM settings WHERE key='webCertFile';" 2>/dev/null | head -1 | tr -d '\r\n') || db_crt=""
        db_key=$(sqlite3 -init /dev/null -cmd ".timeout 5000" -batch -noheader -list "$XUI_DB" "SELECT value FROM settings WHERE key='webKeyFile';" 2>/dev/null | head -1 | tr -d '\r\n') || db_key=""
    fi

    if [ "$mode" = "lite" ] && ! $is_ki; then
        declare -F teardown_lite_nginx >/dev/null 2>&1 && teardown_lite_nginx || true
        if [ -f "$XUI_DB" ] && command -v sqlite3 >/dev/null 2>&1; then
            # S-5: Preserve a valid CA-issued custom DNS-domain panel cert (configured via x-ui -> 20/21).
            if [ -n "$db_crt" ] && [ -n "$db_key" ] && _govless_panel_domain_cert_valid "$db_crt" "$db_key" >/dev/null 2>&1; then
                :
            elif [ -z "$db_crt" ] || [ -z "$db_key" ] \
                 || ! _govless_panel_ip_cert_valid "$db_crt" "$db_key" "$target_ip" 1; then
                if configure_panel_tls "${LANG_CODE:-ru}" "$target_ip" ""; then
                    _xui_restarted=true
                fi
            elif ! _govless_acme_ip_renewal_healthy "$target_ip"; then
                # TLS-1: Heal missing crontab without burning LE issuance if .conf exists; else re-issue.
                if ! { _govless_acme_ip_conf_exists "$target_ip" && _govless_heal_acme_cronjob; }; then
                    if configure_panel_tls "${LANG_CODE:-ru}" "$target_ip" ""; then
                        _xui_restarted=true
                    fi
                fi
            elif [ -n "$target_ip" ] && [ -f "/root/cert/ip/${target_ip}.crt" ] && [ -f "/root/cert/ip/${target_ip}.key" ]; then
                ln -sfn "${target_ip}.crt" /root/cert/ip/fullchain.pem 2>/dev/null || true
                ln -sfn "${target_ip}.key" /root/cert/ip/privkey.pem 2>/dev/null || true
            fi
        fi
    elif [ -f "$XUI_DB" ] && command -v sqlite3 >/dev/null 2>&1; then
        # Ensure x-ui has valid webCertFile/webKeyFile on disk in Pro or key-install mode,
        # and re-point Pro panel to the domain LE cert if x-ui.db drifted to another path.
        local _pro_dom="" _pro_le_crt="" _pro_le_key="" _need_pro_repoint=false
        if [ "$mode" = "pro" ]; then
            _pro_dom=$(config_get domain "" 2>/dev/null || true)
            if [ -n "$_pro_dom" ]; then
                # TLS-2: Ensure Pro certbot deploy-hook, timer, /var/www/certbot, and webroot renewal config exist.
                declare -F _heal_certbot_webroot_renewal >/dev/null 2>&1 && _heal_certbot_webroot_renewal "$_pro_dom" >/dev/null 2>&1 || true
                _pro_le_crt="/etc/letsencrypt/live/${_pro_dom}/fullchain.pem"
                _pro_le_key="/etc/letsencrypt/live/${_pro_dom}/privkey.pem"
                if [ -s "$_pro_le_crt" ] && [ -s "$_pro_le_key" ] \
                   && { [ "$db_crt" != "$_pro_le_crt" ] || [ "$db_key" != "$_pro_le_key" ]; }; then
                    _need_pro_repoint=true
                fi
            fi
        fi
        if $_need_pro_repoint || [ -z "$db_crt" ] || [ -z "$db_key" ] || [ ! -s "$db_crt" ] || [ ! -s "$db_key" ]; then
            if [ "$mode" = "pro" ]; then
                if configure_panel_tls "${LANG_CODE:-ru}" "$target_ip" "$_pro_dom"; then
                    _xui_restarted=true
                fi
            elif $is_ki; then
                if GOVLESS_PANEL_CERT_SELFSIGNED=1 configure_panel_tls "${LANG_CODE:-ru}" "$target_ip" ""; then
                    _xui_restarted=true
                fi
            fi
        fi
    fi

    # K-3: On key-install nodes, re-enforce contract v1 xray template (127.0.0.1:62789 API, no :11111 metrics).
    if $is_ki && [ -f "$XUI_DB" ] && command -v python3 >/dev/null 2>&1; then
        local _ki_py_heal="${SCRIPT_DIR:-}/lib/keyinstall.py"
        [ -f "$_ki_py_heal" ] || _ki_py_heal="$(cd "$(dirname "${BASH_SOURCE[0]}")" 2>/dev/null && pwd)/keyinstall.py"
        if [ -f "$_ki_py_heal" ]; then
            python3 -I "$_ki_py_heal" xraytpl "$XUI_DB" "" >/dev/null 2>&1 || true
        fi
    fi

    # 3. Ensure subscription server is configured cleanly (preserving Web UI settings)
    if ! $_xui_restarted && command -v sqlite3 >/dev/null 2>&1 && [ -f "$XUI_DB" ]; then
        if configure_sub_server; then
            if [ "${GOVLESS_DEFER_XUI_RESTART:-0}" = "1" ]; then
                GOVLESS_XUI_RESTART_DEFERRED=1
                [ -n "${GOVLESS_DEFER_RESTART_MARKER:-}" ] && : > "$GOVLESS_DEFER_RESTART_MARKER" 2>/dev/null || true
            else
                systemctl reset-failed x-ui 2>/dev/null || true
                systemctl restart x-ui 2>/dev/null || log_warning "$(t xui_restart_after_subsrv_warn)"
                sleep 2
            fi
        fi
    fi

    # B-3 & G-4b / K-3: Reconcile UFW (only if already active) and refresh /etc/go-ports.d/govless.json
    reconcile_ufw_ports 2>/dev/null || true
    refresh_go_ports_registry 2>/dev/null || true

    # 4. Sync credentials (live webPort / webBasePath from x-ui.db + fresh IP/domain URL) + x-ui hook
    install_xui_cred_sync_hook 2>/dev/null || true
    load_credentials 2>/dev/null || true
    if [ "${XUI_PASS_VALID:-true}" = "true" ] && [ -f "$CREDENTIALS_FILE" ] && declare -F save_credentials >/dev/null 2>&1; then
        save_credentials 2>/dev/null || true
    elif [ -f "$CREDENTIALS_FILE" ] && declare -F save_credentials >/dev/null 2>&1; then
        # R5-XU-01: Even when XUI_PASS_VALID=false, heal stale URL/host/port/path/mode
        # in CREDENTIALS_FILE while preserving PASSWORD and keeping XUI_PASS_VALID=false.
        local _prev_pv="${XUI_PASS_VALID:-false}" _saved_xp="$XUI_PASS" _orig_p="" _cl _ck _cv
        while IFS= read -r _cl || [ -n "$_cl" ]; do
            case "$_cl" in ''|'#'*) continue ;; esac
            _ck="${_cl%%=*}"; _cv="${_cl#*=}"; _cv="${_cv%$'\r'}"
            if [ "$_ck" = "PASSWORD" ]; then _orig_p="$_cv"; break; fi
        done < "$CREDENTIALS_FILE"
        XUI_PASS="$_orig_p"
        save_credentials 2>/dev/null || true
        XUI_PASS="$_saved_xp"
        XUI_PASS_VALID="$_prev_pv"
    fi
    declare -F setup_api_base >/dev/null 2>&1 && setup_api_base 2>/dev/null || true

    # 5. Regenerate links + subs from x-ui.db
    if regenerate_links_from_db; then
        local _rt link_count sub_count
        _rt=$(_gv_runtime_dir 2>/dev/null || printf '%s' "${TMPDIR:-/tmp}")
        link_count=$(python3 -c "import json,sys; print(len(json.load(open(sys.argv[1]))))" "${_rt}/govless_links.json" 2>/dev/null || echo "0")
        sub_count=$(python3 -c "import json,sys; print(len(json.load(open(sys.argv[1]))))" "${_rt}/govless_subs.json" 2>/dev/null || echo "0")
        log_success "$(tf repair_links "${link_count}" "${sub_count}")"
    else
        log_error "$(t repair_regen_fail)"
        return 1
    fi

    # 6. Restart active Phase-A services so Telegram bot / daemon pick up new IP/port/path.
    # Skip restarting govlessctl when invoked by govlessctl itself (GOVLESS_FROM_DAEMON=1),
    # otherwise systemd SIGTERMs our own cgroup mid-RPC (QA-LIVE-02).
    if [ "${GOVLESS_FROM_DAEMON:-0}" != "1" ]; then
        if systemctl is-active --quiet govlessctl.service 2>/dev/null || systemctl is-active --quiet govlessctl 2>/dev/null; then
            systemctl restart govlessctl.service 2>/dev/null || true
            local _rp_i
            for _rp_i in 1 2 3 4 5 6 7 8; do
                [ -S /run/govlessctl.sock ] && break
                sleep 0.3
            done
        fi
    fi
    if systemctl is-active --quiet govless-bot.service 2>/dev/null || systemctl is-active --quiet govless-bot 2>/dev/null; then
        systemctl restart govless-bot.service 2>/dev/null || true
    fi

    log_success "$(t repair_done)"
    return 0
}
