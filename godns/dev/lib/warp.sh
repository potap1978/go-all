#!/bin/bash
# goDNS — Copyright (c) 2026 potap1978. All rights reserved.
#
# goDNS Pro — Cloudflare WARP SOCKS5 egress lifecycle & goWARP PRO coexistence.
#
# Bash 3.2+ compatible. Key invariants:
#   1. https://www.cloudflare.com/cdn-cgi/trace via --socks5-hostname 127.0.0.1:<port>
#      is the ONLY truth for warp=plus|on|off and egress IP.
#   2. Coexists with goWARP PRO (/usr/local/bin/gowarp or /etc/warp-manager/config):
#      line-parses config read-only (never sources it) and never overwrites an
#      existing registration.
#   3. Zero plaintext WARP+ key leaks: installs /etc/rsyslog.d/99-godns-warp-silence.conf
#      and scrubs /var/log/cloudflare-warp/*.txt + syslog sinks immediately after
#      applying any license key; never prints raw keys to stdout/stderr/logs or
#      passes tokens in curl argv.
#   4. SSH-safety hard guard: checks `warp-cli mode proxy` (fallback `set-mode proxy`)
#      exit code BEFORE `connect` — ABORTS CLOSED on failure so host default route /
#      SSH can never be hijacked.
#   5. Ubuntu 26.04 (`resolute`) APT codename probe: probes native, noble, jammy, focal
#      against https://pkg.cloudflareclient.com/dists/<suite>/Release.
#
# shellcheck disable=SC2148

GODNS_WARP_LOCK="${GODNS_WARP_LOCK:-/run/godns-warp.lock}"
GODNS_WARP_MANAGER_DIR="${GODNS_WARP_MANAGER_DIR:-/etc/warp-manager}"
GODNS_WARP_MANAGER_CONF="${GODNS_WARP_MANAGER_CONF:-${GODNS_WARP_MANAGER_DIR}/config}"
GODNS_GOWARP_BIN="${GODNS_GOWARP_BIN:-/usr/local/bin/gowarp}"
GODNS_WARP_APT_KEYRING="${GODNS_WARP_APT_KEYRING:-/etc/apt/keyrings/godns-cloudflare-warp.gpg}"
GODNS_WARP_APT_LIST="${GODNS_WARP_APT_LIST:-/etc/apt/sources.list.d/godns-cloudflare-warp.list}"
GODNS_WARP_RSYSLOG_CONF="${GODNS_WARP_RSYSLOG_CONF:-/etc/rsyslog.d/99-godns-warp-silence.conf}"
GODNS_WARP_LOG_DIR="${GODNS_WARP_LOG_DIR:-/var/log/cloudflare-warp}"
GODNS_WARP_SYSLOG_FILES="${GODNS_WARP_SYSLOG_FILES:-/var/log/syslog /var/log/messages /var/log/daemon.log}"
GODNS_WARP_REPO_BASE="${GODNS_WARP_REPO_BASE:-https://pkg.cloudflareclient.com}"
GODNS_WARP_TRACE_URL="${GODNS_WARP_TRACE_URL:-https://www.cloudflare.com/cdn-cgi/trace}"
GODNS_GOWARP_RAW_URL="${GODNS_GOWARP_RAW_URL:-https://raw.githubusercontent.com/potap1978/go-all/main/gowarp/warp.sh}"
GODNS_WARP_DEFAULT_PORT="${GODNS_WARP_DEFAULT_PORT:-40000}"
GODNS_WARP_CONNECT_WAIT="${GODNS_WARP_CONNECT_WAIT:-15}"

GODNS_WARP_LAST_REASON=""

# Mask a WARP+ license key for logs/JSON — never expose full key material.
warp_mask_key() {
    local k="${1:-}" tail4=""
    [ -n "$k" ] || { printf ''; return 0; }
    if [ "${#k}" -ge 4 ]; then
        tail4="${k#"${k%????}"}"
        printf '***-***-***-%s' "$tail4"
    else
        printf '***'
    fi
    return 0
}

# Validate WARP+ license key format: 4-4-4-4 or 8-8-8 alphanumeric groups.
warp_is_valid_plus_key() {
    local k="${1:-}"
    [ -n "$k" ] || return 1
    printf '%s\n' "$k" | grep -Eq '^[A-Za-z0-9]{4}-[A-Za-z0-9]{4}-[A-Za-z0-9]{4}-[A-Za-z0-9]{4}$|^[A-Za-z0-9]{8}-[A-Za-z0-9]{8}-[A-Za-z0-9]{8}$'
}

# Read secret WARP+ key from GODNS_WARP_KEY_FILE (preferred, never argv) or arg $1.
_warp_read_secret_key() {
    local arg_k="${1:-}" kf="${GODNS_WARP_KEY_FILE:-}" val=""
    if [ -n "$kf" ] && [ -f "$kf" ] && [ ! -L "$kf" ]; then
        val=$(head -n1 "$kf" 2>/dev/null | tr -d '\r\n' | sed -e 's/^[[:space:]]*//' -e 's/[[:space:]]*$//') || val=""
        printf '%s' "$val"
        return 0
    fi
    val=$(printf '%s' "$arg_k" | tr -d '\r\n' | sed -e 's/^[[:space:]]*//' -e 's/[[:space:]]*$//')
    printf '%s' "$val"
    return 0
}

# Safe read-only line parser for /etc/warp-manager/config (never sources file).
_warp_read_manager_kv() {
    local key="${1:-}" def="${2:-}" conf="${GODNS_WARP_MANAGER_CONF:-/etc/warp-manager/config}"
    local line="" k="" v=""
    [ -n "$key" ] || { printf '%s' "$def"; return 0; }
    if [ ! -f "$conf" ] || [ -L "$conf" ]; then
        printf '%s' "$def"
        return 0
    fi
    while IFS= read -r line || [ -n "$line" ]; do
        line=$(printf '%s' "$line" | sed -e 's/^[[:space:]]*//')
        case "$line" in
            ''|'#'*) continue ;;
        esac
        line="${line#export }"
        case "$line" in
            *=*)
                k="${line%%=*}"
                k=$(printf '%s' "$k" | tr -d '[:space:]')
                if [ "$k" = "$key" ]; then
                    v="${line#*=}"
                    v="${v%%#*}"
                    v=$(printf '%s' "$v" | sed -e 's/^[[:space:]]*//' -e 's/[[:space:]]*$//')
                    case "$v" in
                        \"*\") v="${v#\"}"; v="${v%\"}" ;;
                        \'*\') v="${v#\'}"; v="${v%\'}" ;;
                    esac
                    printf '%s' "$v"
                    return 0
                fi
                ;;
        esac
    done < "$conf"
    printf '%s' "$def"
    return 0
}

_warp_is_gowarp_managed() {
    [ -x "$GODNS_GOWARP_BIN" ] || [ -f "$GODNS_WARP_MANAGER_CONF" ]
}

_warp_socks_port() {
    local p=""
    p=$(_warp_read_manager_kv "SOCKS_PORT" "$GODNS_WARP_DEFAULT_PORT")
    if declare -F valid_port >/dev/null 2>&1; then
        valid_port "$p" || p="$GODNS_WARP_DEFAULT_PORT"
    else
        case "$p" in
            ''|*[!0-9]*) p="$GODNS_WARP_DEFAULT_PORT" ;;
            *) if [ "$p" -lt 1 ] || [ "$p" -gt 65535 ]; then p="$GODNS_WARP_DEFAULT_PORT"; fi ;;
        esac
    fi
    printf '%s' "$p"
    return 0
}

# Portable mkdir-based lockdir serialization with stale-PID recovery.
_warp_lock_acquire() {
    local ldir="$GODNS_WARP_LOCK" parent="" old_pid="" attempt=0
    parent=$(dirname "$ldir")
    mkdir -p "$parent" 2>/dev/null || true
    while [ "$attempt" -lt 30 ]; do
        if mkdir "$ldir" 2>/dev/null; then
            printf '%s\n' "$$" > "${ldir}/pid" 2>/dev/null || true
            return 0
        fi
        old_pid=$(cat "${ldir}/pid" 2>/dev/null) || old_pid=""
        if [ -n "$old_pid" ] && ! kill -0 "$old_pid" 2>/dev/null; then
            rm -rf "$ldir" 2>/dev/null || true
            continue
        fi
        attempt=$((attempt + 1))
        sleep 1
    done
    log_warning "warp: lock busy (${ldir})"
    return 1
}

_warp_lock_release() {
    rm -rf "$GODNS_WARP_LOCK" 2>/dev/null || true
    return 0
}

# Ensure lib/update.sh GH token helpers are available if readable.
_warp_ensure_gh_helpers() {
    local lib_dir=""
    if declare -F godns_gh_token_read >/dev/null 2>&1; then
        return 0
    fi
    lib_dir="${GODNS_LIB_DIR:-$(cd "$(dirname "${BASH_SOURCE[0]}")" 2>/dev/null && pwd)}"
    if [ -n "$lib_dir" ] && [ -r "${lib_dir}/update.sh" ]; then
        # shellcheck source=/dev/null
        . "${lib_dir}/update.sh" || true
    fi
    declare -F godns_gh_token_read >/dev/null 2>&1
}

# Install additive rsyslog silencer so warp-svc never leaks plaintext keys to syslog.
_warp_install_rsyslog_filter() {
    local f="$GODNS_WARP_RSYSLOG_CONF" dir=""
    dir=$(dirname "$f")
    [ -d "$dir" ] && [ -w "$dir" ] || return 0
    if [ -L "$f" ] || [ -L "$dir" ]; then
        return 0
    fi
    if [ -f "$f" ]; then
        return 0
    fi
    {
        printf '%s\n' '# Managed by goDNS Pro — silence warp-svc syslog key leaks.'
        printf '%s\n' ':programname, isequal, "warp-svc" stop'
    } > "$f" 2>/dev/null || return 0
    chmod 0644 "$f" 2>/dev/null || true
    if command -v systemctl >/dev/null 2>&1; then
        systemctl restart rsyslog >/dev/null 2>&1 || true
    elif command -v service >/dev/null 2>&1; then
        service rsyslog restart >/dev/null 2>&1 || true
    fi
    return 0
}

# Immediately scrub Cloudflare WARP daemon logs and matching syslog lines after applying any key.
# Preserves syslog inode, syslog:adm ownership, 0640 mode, and rsyslogd's open FD; never runs
# host-wide journalctl --vacuum-time.
_warp_scrub_cf_logs() {
    local f="" lf="" tmp_f=""
    if [ -d "$GODNS_WARP_LOG_DIR" ] && [ ! -L "$GODNS_WARP_LOG_DIR" ]; then
        for f in "${GODNS_WARP_LOG_DIR}"/*; do
            [ -f "$f" ] && [ ! -L "$f" ] || continue
            : > "$f" 2>/dev/null || true
            chmod 0600 "$f" 2>/dev/null || true
        done
        chmod 0700 "$GODNS_WARP_LOG_DIR" 2>/dev/null || true
    fi
    for lf in $GODNS_WARP_SYSLOG_FILES; do
        [ -f "$lf" ] && [ ! -L "$lf" ] && [ -w "$lf" ] || continue
        grep -q 'warp-svc' "$lf" 2>/dev/null && grep -q 'license' "$lf" 2>/dev/null || continue
        tmp_f=$(mktemp "${TMPDIR:-/tmp}/godns-warp-scrub.XXXXXX" 2>/dev/null) || continue
        chmod 0600 "$tmp_f" 2>/dev/null || true
        if awk '!(index($0, "warp-svc") > 0 && index($0, "license") > 0)' "$lf" > "$tmp_f" 2>/dev/null; then
            cat "$tmp_f" > "$lf" 2>/dev/null || true
        fi
        rm -f "$tmp_f" 2>/dev/null || true
    done
    return 0
}

# Probe Cloudflare cdn-cgi/trace via SOCKS5 gateway (the ONLY truth for tier & egress IP).
# Emits "tier|egress_ip|rtt_ms" on stdout; rc=0 iff tier is plus or free.
_warp_probe_trace() {
    local port="${1:-$(_warp_socks_port)}" raw="" tier="" eip="" rtt_s="" rtt_ms="0"
    raw=$(curl -fsS --max-time 6 --socks5-hostname "127.0.0.1:${port}" \
          -w '\n__GODNS_RTT__=%{time_total}\n' "$GODNS_WARP_TRACE_URL" 2>/dev/null) || raw=""
    if [ -z "$raw" ]; then
        printf 'off||0\n'
        return 1
    fi
    tier=$(printf '%s\n' "$raw" | awk -F= '$1=="warp"{print $2; exit}' | tr -d '\r\n') || tier=""
    eip=$(printf '%s\n' "$raw" | awk -F= '$1=="ip"{print $2; exit}' | tr -d '\r\n') || eip=""
    rtt_s=$(printf '%s\n' "$raw" | awk -F= '$1=="__GODNS_RTT__"{print $2; exit}' | tr -d '\r\n') || rtt_s=""
    if [ -n "$rtt_s" ]; then
        rtt_ms=$(python3 -c 'import sys
try: print(max(0, int(round(float(sys.argv[1]) * 1000.0))))
except Exception: print(0)' "$rtt_s" 2>/dev/null) || rtt_ms="0"
    fi
    case "$tier" in
        plus) printf 'plus|%s|%s\n' "$eip" "$rtt_ms"; return 0 ;;
        on)   printf 'free|%s|%s\n' "$eip" "$rtt_ms"; return 0 ;;
        off)  printf 'off|%s|%s\n' "$eip" "$rtt_ms"; return 1 ;;
        *)    printf 'off||0\n'; return 1 ;;
    esac
}

# Ubuntu 26.04 (`resolute`) APT codename probe against pkg.cloudflareclient.com.
_warp_probe_apt_codename() {
    local native="${OS_CODENAME:-}" os_f="${OS_RELEASE_FILE:-/etc/os-release}"
    local cand="" seen=""
    if [ -z "$native" ] && [ -r "$os_f" ]; then
        native=$(awk -F= '$1=="VERSION_CODENAME"{gsub(/["'\'']/, "", $2); print $2; exit}' "$os_f" 2>/dev/null) || native=""
    fi
    for cand in "$native" noble jammy focal; do
        [ -n "$cand" ] || continue
        case " $seen " in *" $cand "*) continue ;; esac
        seen="$seen $cand"
        if curl -fsSL --max-time 5 "${GODNS_WARP_REPO_BASE}/dists/${cand}/Release" >/dev/null 2>&1; then
            printf '%s\n' "$cand"
            return 0
        fi
    done
    return 1
}

# Install cloudflare-warp (warp-cli + warp-svc) using godns-prefixed apt files.
_warp_install_cli() {
    local codename="" key_tmp="" kdir="" ldir="" i=0
    if command -v warp-cli >/dev/null 2>&1; then
        return 0
    fi
    codename=$(_warp_probe_apt_codename) || {
        GODNS_WARP_LAST_REASON="no-apt-codename"
        log_error "warp: no compatible codename found on ${GODNS_WARP_REPO_BASE}"
        return 1
    }
    kdir=$(dirname "$GODNS_WARP_APT_KEYRING")
    ldir=$(dirname "$GODNS_WARP_APT_LIST")
    mkdir -p "$kdir" "$ldir" 2>/dev/null || return 1

    key_tmp=$(mktemp "${TMPDIR:-/tmp}/godns-warp-key.XXXXXX" 2>/dev/null) || return 1
    chmod 0600 "$key_tmp" 2>/dev/null || true
    if ! curl -fsSL --max-time 30 -o "$key_tmp" "${GODNS_WARP_REPO_BASE}/pubkey.gpg" 2>/dev/null; then
        rm -f "$key_tmp" 2>/dev/null || true
        GODNS_WARP_LAST_REASON="apt-key-failed"
        log_error "warp: failed to download Cloudflare GPG key"
        return 1
    fi
    if command -v gpg >/dev/null 2>&1; then
        gpg --yes --dearmor -o "$GODNS_WARP_APT_KEYRING" "$key_tmp" >/dev/null 2>&1 || cp -f "$key_tmp" "$GODNS_WARP_APT_KEYRING"
    else
        cp -f "$key_tmp" "$GODNS_WARP_APT_KEYRING"
    fi
    rm -f "$key_tmp" 2>/dev/null || true
    chmod 0644 "$GODNS_WARP_APT_KEYRING" 2>/dev/null || true

    printf 'deb [signed-by=%s] %s %s main\n' \
        "$GODNS_WARP_APT_KEYRING" "$GODNS_WARP_REPO_BASE" "$codename" \
        > "$GODNS_WARP_APT_LIST" || return 1
    chmod 0644 "$GODNS_WARP_APT_LIST" 2>/dev/null || true

    if declare -F apt_wait_ready >/dev/null 2>&1; then
        apt_wait_ready || return 1
    fi
    if declare -F apt_q >/dev/null 2>&1; then
        apt_q update >/dev/null 2>&1 || true
        apt_q install --no-install-recommends cloudflare-warp >/dev/null 2>&1 || {
            GODNS_WARP_LAST_REASON="apt-install-failed"
            return 1
        }
    else
        DEBIAN_FRONTEND=noninteractive apt-get update -qq >/dev/null 2>&1 || true
        DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends cloudflare-warp >/dev/null 2>&1 || {
            GODNS_WARP_LAST_REASON="apt-install-failed"
            return 1
        }
    fi
    command -v warp-cli >/dev/null 2>&1 || {
        GODNS_WARP_LAST_REASON="apt-install-failed"
        return 1
    }
    if command -v systemctl >/dev/null 2>&1; then
        systemctl enable --now warp-svc >/dev/null 2>&1 || true
    fi
    while [ "$i" -lt 15 ]; do
        warp-cli --accept-tos status >/dev/null 2>&1 && break
        i=$((i + 1))
        sleep 1
    done
    return 0
}

# Best-effort download of goWARP PRO CLI (warp.sh -> /usr/local/bin/gowarp)
# when a valid GitHub token is present; uses 0600 curl config (never argv).
_warp_maybe_install_gowarp_cli() {
    local tok="" cfg_f="" out_tmp="" first="" bdir=""
    [ -x "$GODNS_GOWARP_BIN" ] && return 0
    _warp_ensure_gh_helpers || return 0
    tok=$(godns_gh_token_read 2>/dev/null) || tok=""
    [ -n "$tok" ] || return 0

    bdir=$(dirname "$GODNS_GOWARP_BIN")
    [ -d "$bdir" ] && [ -w "$bdir" ] || return 0

    cfg_f=$(mktemp "${TMPDIR:-/tmp}/godns-gw-cfg.XXXXXX" 2>/dev/null) || return 0
    out_tmp=$(mktemp "${TMPDIR:-/tmp}/godns-gw-sh.XXXXXX" 2>/dev/null) || { rm -f "$cfg_f"; return 0; }
    chmod 0600 "$cfg_f" "$out_tmp" 2>/dev/null || true
    {
        printf 'silent\nfail\nlocation\nmax-time = 20\n'
        printf 'header = "Authorization: Bearer %s"\n' "$tok"
        printf 'header = "User-Agent: goDNS-Pro"\n'
    } > "$cfg_f"
    if curl --config "$cfg_f" -o "$out_tmp" "$GODNS_GOWARP_RAW_URL" 2>/dev/null; then
        first=$(head -n1 "$out_tmp" 2>/dev/null) || first=""
        case "$first" in
            '#!'*)
                chmod 0755 "$out_tmp" 2>/dev/null || true
                mv -f "$out_tmp" "$GODNS_GOWARP_BIN" 2>/dev/null || rm -f "$out_tmp" 2>/dev/null || true
                ;;
            *)
                rm -f "$out_tmp" 2>/dev/null || true
                ;;
        esac
    else
        rm -f "$out_tmp" 2>/dev/null || true
    fi
    rm -f "$cfg_f" 2>/dev/null || true
    return 0
}

# Idempotent Free WARP registration (keeps existing registration intact).
_warp_ensure_registered() {
    local reg_out=""
    command -v warp-cli >/dev/null 2>&1 || return 1
    if reg_out=$(warp-cli --accept-tos registration show 2>/dev/null); then
        if ! printf '%s' "$reg_out" | grep -qi "registration missing"; then
            return 0
        fi
    fi
    if warp-cli --accept-tos registration new >/dev/null 2>&1; then
        return 0
    fi
    if warp-cli --accept-tos register >/dev/null 2>&1; then
        return 0
    fi
    GODNS_WARP_LAST_REASON="register-failed"
    return 1
}

# SSH-SAFETY HARD GUARD: switch to SOCKS5 proxy mode BEFORE connecting.
# ABORTS CLOSED if neither CLI dialect accepts proxy mode or settings report non-proxy.
_warp_set_proxy_and_connect() {
    local port="${1:-$(_warp_socks_port)}" mode_ok="no" active_mode=""
    local wait_max="${GODNS_WARP_CONNECT_WAIT:-15}" i=0 probe="" tier=""
    command -v warp-cli >/dev/null 2>&1 || { GODNS_WARP_LAST_REASON="no-warpcli"; return 1; }

    if warp-cli --accept-tos mode proxy >/dev/null 2>&1; then
        mode_ok="yes"
    elif warp-cli --accept-tos set-mode proxy >/dev/null 2>&1; then
        mode_ok="yes"
    fi
    if [ "$mode_ok" != "yes" ]; then
        GODNS_WARP_LAST_REASON="proxy-mode-failed"
        log_error "warp: ABORT — failed to set SOCKS5 proxy mode (refusing full-tunnel connect to protect SSH)"
        return 1
    fi

    warp-cli --accept-tos proxy port "$port" >/dev/null 2>&1 \
        || warp-cli --accept-tos set-proxy-port "$port" >/dev/null 2>&1 || true

    active_mode=$(warp-cli --accept-tos settings 2>/dev/null \
        | awk -F: '!f && tolower($1) ~ /^[[:space:]]*mode[[:space:]]*$/ {print tolower($2); f=1}') || active_mode=""
    if [ -n "$active_mode" ]; then
        case "$active_mode" in
            *proxy*) : ;;
            *)
                GODNS_WARP_LAST_REASON="proxy-mode-failed"
                log_error "warp: ABORT — warp-cli active mode is '${active_mode}', not proxy"
                return 1
                ;;
        esac
    fi

    warp-cli --accept-tos connect >/dev/null 2>&1 || true

    while [ "$i" -lt "$wait_max" ]; do
        if probe=$(_warp_probe_trace "$port" 2>/dev/null); then
            tier="${probe%%|*}"
            if [ "$tier" = "plus" ] || [ "$tier" = "free" ]; then
                return 0
            fi
        fi
        i=$((i + 1))
        [ "$i" -lt "$wait_max" ] && sleep 1
    done
    GODNS_WARP_LAST_REASON="connect-timeout"
    return 1
}

# Internal (unlocked) WARP+ key apply + scrub + edge verification.
# Returns: 0=Plus verified, 1=bad format/rejected/precondition, 2=Free/1056, 3=unverifiable.
_warp_apply_key_inner() {
    local key="${1:-}" port="${2:-$(_warp_socks_port)}"
    local err_f="" rc=0 xtrace="no" acct_type="" probe="" tier=""
    if ! warp_is_valid_plus_key "$key"; then
        GODNS_WARP_LAST_REASON="bad-format"
        log_error "warp: invalid WARP+ key format"
        return 1
    fi
    if ! command -v warp-cli >/dev/null 2>&1; then
        GODNS_WARP_LAST_REASON="no-warpcli"
        log_error "warp: warp-cli is not installed"
        return 1
    fi

    _warp_install_rsyslog_filter
    err_f=$(mktemp "${TMPDIR:-/tmp}/godns-warp-lic.XXXXXX" 2>/dev/null) || err_f=""
    [ -n "$err_f" ] && chmod 0600 "$err_f" 2>/dev/null || true

    case "$-" in *x*) xtrace="yes"; set +x ;; esac
    if [ -n "$err_f" ]; then
        warp-cli --accept-tos registration license "$key" >/dev/null 2>"$err_f" || rc=$?
    else
        warp-cli --accept-tos registration license "$key" >/dev/null 2>&1 || rc=$?
    fi
    [ "$xtrace" = "yes" ] && set -x

    _warp_scrub_cf_logs

    if [ "$rc" -ne 0 ]; then
        if [ -n "$err_f" ] && grep -q '1056' "$err_f" 2>/dev/null; then
            GODNS_WARP_LAST_REASON="device-limit-1056"
            log_warning "warp: WARP+ key $(warp_mask_key "$key") hit 5-device limit (1056)"
            rm -f "$err_f" 2>/dev/null || true
            return 2
        fi
        rm -f "$err_f" 2>/dev/null || true
        GODNS_WARP_LAST_REASON="rejected"
        log_warning "warp: warp-cli rejected key $(warp_mask_key "$key")"
        return 1
    fi
    rm -f "$err_f" 2>/dev/null || true

    # Edge trace is the primary truth when gateway is up.
    if probe=$(_warp_probe_trace "$port" 2>/dev/null); then
        tier="${probe%%|*}"
        if [ "$tier" = "plus" ]; then
            GODNS_WARP_LAST_REASON="ok"
            config_set warp_masked_key "$(warp_mask_key "$key")" >/dev/null 2>&1 || true
            return 0
        fi
        if [ "$tier" = "free" ]; then
            GODNS_WARP_LAST_REASON="key-free"
            log_warning "warp: Cloudflare edge still serves Free after key $(warp_mask_key "$key")"
            return 2
        fi
    fi

    # Fallback when gateway is not connected yet: inspect registration show / account.
    acct_type=$(warp-cli --accept-tos registration show 2>/dev/null \
        | awk -F: '!f && tolower($1) ~ /^account type/ {gsub(/[[:space:]]/, "", $2); print tolower($2); f=1}') || acct_type=""
    case "$acct_type" in
        premium|limited|"warp+"|unlimited)
            GODNS_WARP_LAST_REASON="ok"
            config_set warp_masked_key "$(warp_mask_key "$key")" >/dev/null 2>&1 || true
            return 0
            ;;
        free)
            GODNS_WARP_LAST_REASON="key-free"
            return 2
            ;;
        "")
            if warp-cli --accept-tos account 2>/dev/null | grep -qiE 'unlimited|warp\+|premium|limited'; then
                GODNS_WARP_LAST_REASON="ok"
                config_set warp_masked_key "$(warp_mask_key "$key")" >/dev/null 2>&1 || true
                return 0
            fi
            GODNS_WARP_LAST_REASON="unverifiable"
            return 3
            ;;
        *)
            GODNS_WARP_LAST_REASON="ok"
            config_set warp_masked_key "$(warp_mask_key "$key")" >/dev/null 2>&1 || true
            return 0
            ;;
    esac
}

# Public serialized WARP+ key apply. Reads key from GODNS_WARP_KEY_FILE or $1.
warp_apply_key() {
    local key="" rc=0
    key=$(_warp_read_secret_key "${1:-}")
    _warp_lock_acquire || { GODNS_WARP_LAST_REASON="lock-busy"; return 1; }
    _warp_apply_key_inner "$key" "$(_warp_socks_port)" || rc=$?
    _warp_lock_release
    return "$rc"
}

# Public serialized connect (SSH-safe proxy mode enforced).
warp_connect() {
    local port="${1:-$(_warp_socks_port)}" rc=0
    _warp_lock_acquire || { GODNS_WARP_LAST_REASON="lock-busy"; return 1; }
    if command -v systemctl >/dev/null 2>&1; then
        systemctl enable --now warp-svc >/dev/null 2>&1 || true
    fi
    _warp_set_proxy_and_connect "$port" || rc=$?
    _warp_lock_release
    return "$rc"
}

# Public serialized disconnect (keeps registration & Plus slot).
warp_disconnect() {
    local rc=0
    command -v warp-cli >/dev/null 2>&1 || return 1
    _warp_lock_acquire || return 1
    warp-cli --accept-tos disconnect >/dev/null 2>&1 || rc=$?
    _warp_lock_release
    return "$rc"
}

# Atomically update sni-config.json to exit_mode="warp" + warp_socks5="127.0.0.1:<port>"
# preserving all existing fields (presets, custom/exclude, blocked_devices, ACL).
_warp_activate_sni_egress() {
    local port="$1" conf_p="${GODNS_SNI_CONF:-${GODNS_SNI_CONFIG:-${GODNS_ETC:-/etc/godns}/sni-config.json}}"
    local conf_d=""
    conf_d=$(dirname "$conf_p")
    if [ -L "$conf_p" ] || [ -L "$conf_d" ]; then
        return 1
    fi
    mkdir -p "$conf_d" 2>/dev/null || return 1
    python3 - "$conf_p" "127.0.0.1:${port}" <<'PY' || return 1
import json, os, sys, tempfile
cfg_p, addr = sys.argv[1], sys.argv[2]
cfg_d = os.path.dirname(cfg_p) or "."
if os.path.islink(cfg_p) or os.path.islink(cfg_d):
    sys.exit(1)
doc = {}
if os.path.isfile(cfg_p):
    try:
        loaded = json.load(open(cfg_p, "r", encoding="utf-8"))
        if isinstance(loaded, dict):
            doc = loaded
    except Exception:
        doc = {}
doc.setdefault("presets", ["gemini", "openai", "claude", "dev_ai"])
doc.setdefault("custom_domains", [])
doc.setdefault("exclude_domains", [])
doc.setdefault("acl_mode", "authorized")
doc.setdefault("auth_ttl_hours", 24.0)
doc.setdefault("allow_cidrs", [])
doc.setdefault("blocked_devices", [])
doc["exit_mode"] = "warp"
doc["warp_socks5"] = addr
doc.setdefault("socks5_addr", "")
doc.setdefault("socks5_user", "")
doc.setdefault("socks5_pass", "")
fd, tmp_p = tempfile.mkstemp(dir=cfg_d, prefix=".sni-config.")
try:
    os.chmod(tmp_p, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(doc, fh, indent=2, ensure_ascii=False)
        fh.write("\n")
        fh.flush()
        os.fsync(fh.fileno())
    os.chmod(tmp_p, 0o640)
    os.replace(tmp_p, cfg_p)
except Exception:
    try:
        os.unlink(tmp_p)
    except OSError:
        pass
    raise
PY
    if [ "$(config_get sni_proxy_enabled "no" 2>/dev/null || printf 'no')" = "yes" ] \
       && declare -F sni_sync_after_reconfigure >/dev/null 2>&1; then
        sni_sync_after_reconfigure >/dev/null 2>&1 || return 1
    fi
    return 0
}

# Print clean machine-readable JSON status. Pass --probe to verify via cdn-cgi/trace.
warp_status_json() {
    local do_probe="no" installed="no" gw_cli="no" gw_mgr="no"
    local gh_avail="no" gh_src="none" svc_act="no" conn="no"
    local tier="off" port="" eip="" rtt_ms="0" masked="" reason="$GODNS_WARP_LAST_REASON"
    local st_out="" acct_type="" probe="" rest=""

    if [ "${1:-}" = "--probe" ]; then
        do_probe="yes"
    fi
    command -v warp-cli >/dev/null 2>&1 && installed="yes"
    [ -x "$GODNS_GOWARP_BIN" ] && gw_cli="yes"
    _warp_is_gowarp_managed && gw_mgr="yes"
    if _warp_ensure_gh_helpers; then
        gh_src=$(godns_gh_token_source 2>/dev/null) || gh_src="none"
        if [ -n "$gh_src" ] && [ "$gh_src" != "none" ]; then
            gh_avail="yes"
        fi
    fi
    port=$(_warp_socks_port)
    masked=$(config_get warp_masked_key "" 2>/dev/null) || masked=""

    if command -v systemctl >/dev/null 2>&1 \
       && systemctl is-active --quiet warp-svc 2>/dev/null; then
        svc_act="yes"
    fi
    if [ "$installed" = "yes" ]; then
        st_out=$(warp-cli --accept-tos status 2>/dev/null) || st_out=""
        if printf '%s' "$st_out" | grep -qi "status.*connected" \
           && ! printf '%s' "$st_out" | grep -qi "disconnected"; then
            conn="yes"
        fi
    fi

    if [ "$do_probe" = "yes" ] && { [ "$installed" = "yes" ] || [ "$svc_act" = "yes" ]; }; then
        probe=$(_warp_probe_trace "$port" 2>/dev/null) || probe="off||0"
        tier="${probe%%|*}"; rest="${probe#*|}"
        eip="${rest%%|*}"; rtt_ms="${rest#*|}"
        if [ "$tier" = "plus" ] || [ "$tier" = "free" ]; then
            conn="yes"
        elif [ "$tier" = "off" ]; then
            conn="no"
        fi
    elif [ "$conn" = "yes" ]; then
        acct_type=$(warp-cli --accept-tos registration show 2>/dev/null \
            | awk -F: '!f && tolower($1) ~ /^account type/ {gsub(/[[:space:]]/, "", $2); print tolower($2); f=1}') || acct_type=""
        case "$acct_type" in
            premium|limited|"warp+"|unlimited) tier="plus" ;;
            *)                                 tier="free" ;;
        esac
    fi

    python3 - "$installed" "$gw_cli" "$gw_mgr" "$gh_avail" "$gh_src" \
        "$svc_act" "$conn" "$tier" "$port" "$eip" "$rtt_ms" "$masked" "$reason" <<'PY'
import json, sys
(inst, gwc, gwm, gha, ghs, svc, con, tier, port, eip, rtt, mkey, rsn) = sys.argv[1:14]
print(json.dumps({
    "ok": True,
    "installed": inst == "yes",
    "gowarp_cli": gwc == "yes",
    "gowarp_managed": gwm == "yes",
    "gh_token_available": gha == "yes",
    "gh_token_source": ghs,
    "service_active": svc == "yes",
    "connected": con == "yes",
    "tier": tier,
    "socks_port": int(port) if port.isdigit() else 40000,
    "egress_ip": eip,
    "rtt_ms": int(rtt) if rtt.isdigit() else 0,
    "masked_key": mkey,
    "last_reason": rsn,
}, ensure_ascii=False))
PY
    return 0
}

# One-click Cloudflare WARP setup (coexists with goWARP PRO; installs fresh if absent).
# Usage: warp_oneclick_setup [plus_key] [activate_sni=yes|no]
# Outputs compact JSON summary to stdout.
warp_oneclick_setup() {
    local arg1="${1:-}" arg2="${2:-}" plus_key="" act_sni="no"
    local port="" managed="no" gw_cli="no" sni_act="no"
    local ok_flag="no" tier="off" eip="" rtt_ms="0" reason="ok" probe="" rest="" key_rc=0

    if [ -n "${GODNS_WARP_KEY_FILE:-}" ] && [ -f "${GODNS_WARP_KEY_FILE}" ]; then
        plus_key=$(_warp_read_secret_key "")
        case "$arg1" in
            yes|no) act_sni="$arg1" ;;
            *)      act_sni="${arg2:-no}" ;;
        esac
    else
        plus_key=$(_warp_read_secret_key "$arg1")
        act_sni="${arg2:-no}"
    fi
    [ "$act_sni" = "yes" ] || act_sni="no"

    GODNS_WARP_LAST_REASON=""
    _warp_lock_acquire || {
        printf '{"ok":false,"tier":"off","socks_port":%s,"egress_ip":"","rtt_ms":0,"reason":"lock-busy","gowarp_cli":false,"sni_activated":false}\n' "$(_warp_socks_port)"
        return 1
    }

    port=$(_warp_socks_port)
    _warp_is_gowarp_managed && managed="yes"

    if [ "$managed" = "yes" ] && command -v warp-cli >/dev/null 2>&1; then
        # Coexist with goWARP PRO: never overwrite registration, reuse SOCKS_PORT.
        if command -v systemctl >/dev/null 2>&1; then
            systemctl enable --now warp-svc >/dev/null 2>&1 || true
        fi
        if ! _warp_probe_trace "$port" >/dev/null 2>&1; then
            if ! _warp_set_proxy_and_connect "$port"; then
                reason="${GODNS_WARP_LAST_REASON:-connect-failed}"
                _warp_lock_release
                [ -x "$GODNS_GOWARP_BIN" ] && gw_cli="yes"
                python3 - "$port" "$reason" "$gw_cli" <<'PY'
import json, sys
print(json.dumps({"ok": False, "tier": "off", "socks_port": int(sys.argv[1]), "egress_ip": "", "rtt_ms": 0, "reason": sys.argv[2], "gowarp_cli": sys.argv[3] == "yes", "sni_activated": False}, ensure_ascii=False))
PY
                return 1
            fi
        fi
        if [ -n "$plus_key" ]; then
            _warp_apply_key_inner "$plus_key" "$port" || key_rc=$?
            reason="${GODNS_WARP_LAST_REASON:-ok}"
        fi
    else
        # Fresh installation path.
        if ! _warp_install_cli; then
            reason="${GODNS_WARP_LAST_REASON:-install-failed}"
            _warp_lock_release
            python3 - "$port" "$reason" <<'PY'
import json, sys
print(json.dumps({"ok": False, "tier": "off", "socks_port": int(sys.argv[1]), "egress_ip": "", "rtt_ms": 0, "reason": sys.argv[2], "gowarp_cli": False, "sni_activated": False}, ensure_ascii=False))
PY
            return 1
        fi
        _warp_maybe_install_gowarp_cli || true
        if ! _warp_ensure_registered; then
            reason="${GODNS_WARP_LAST_REASON:-register-failed}"
            _warp_lock_release
            [ -x "$GODNS_GOWARP_BIN" ] && gw_cli="yes"
            python3 - "$port" "$reason" "$gw_cli" <<'PY'
import json, sys
print(json.dumps({"ok": False, "tier": "off", "socks_port": int(sys.argv[1]), "egress_ip": "", "rtt_ms": 0, "reason": sys.argv[2], "gowarp_cli": sys.argv[3] == "yes", "sni_activated": False}, ensure_ascii=False))
PY
            return 1
        fi
        if ! _warp_set_proxy_and_connect "$port"; then
            reason="${GODNS_WARP_LAST_REASON:-proxy-mode-failed}"
            _warp_lock_release
            [ -x "$GODNS_GOWARP_BIN" ] && gw_cli="yes"
            python3 - "$port" "$reason" "$gw_cli" <<'PY'
import json, sys
print(json.dumps({"ok": False, "tier": "off", "socks_port": int(sys.argv[1]), "egress_ip": "", "rtt_ms": 0, "reason": sys.argv[2], "gowarp_cli": sys.argv[3] == "yes", "sni_activated": False}, ensure_ascii=False))
PY
            return 1
        fi
        if [ -n "$plus_key" ]; then
            _warp_apply_key_inner "$plus_key" "$port" || key_rc=$?
            reason="${GODNS_WARP_LAST_REASON:-ok}"
        fi
        # Write goWARP-compatible /etc/warp-manager/config (0600) if absent.
        if [ ! -e "$GODNS_WARP_MANAGER_CONF" ] && [ ! -L "$GODNS_WARP_MANAGER_CONF" ]; then
            mkdir -p "$GODNS_WARP_MANAGER_DIR" 2>/dev/null || true
            chmod 0700 "$GODNS_WARP_MANAGER_DIR" 2>/dev/null || true
            (
                umask 077
                printf 'MODE="3xui"\nSOCKS_PORT="%s"\n' "$port" > "$GODNS_WARP_MANAGER_CONF"
            ) 2>/dev/null || true
            chmod 0600 "$GODNS_WARP_MANAGER_CONF" 2>/dev/null || true
        fi
    fi

    # Final ground-truth edge verification via cdn-cgi/trace.
    if probe=$(_warp_probe_trace "$port" 2>/dev/null); then
        tier="${probe%%|*}"; rest="${probe#*|}"
        eip="${rest%%|*}"; rtt_ms="${rest#*|}"
        ok_flag="yes"
        if [ -z "$plus_key" ]; then
            reason="ok"
        elif [ "$tier" = "plus" ]; then
            reason="ok"
        elif [ "$reason" = "ok" ] || [ -z "$reason" ]; then
            reason="key-free"
        fi
    else
        ok_flag="no"
        tier="off"
        reason="${GODNS_WARP_LAST_REASON:-unverifiable}"
    fi

    if [ "$ok_flag" = "yes" ] && [ "$act_sni" = "yes" ]; then
        if _warp_activate_sni_egress "$port"; then
            sni_act="yes"
        fi
    fi

    [ -x "$GODNS_GOWARP_BIN" ] && gw_cli="yes"
    _warp_lock_release

    python3 - "$ok_flag" "$tier" "$port" "$eip" "$rtt_ms" "$reason" "$gw_cli" "$sni_act" <<'PY'
import json, sys
ok_f, tier, port, eip, rtt, rsn, gwc, sni_a = sys.argv[1:9]
print(json.dumps({
    "ok": ok_f == "yes",
    "tier": tier,
    "socks_port": int(port) if port.isdigit() else 40000,
    "egress_ip": eip,
    "rtt_ms": int(rtt) if rtt.isdigit() else 0,
    "reason": rsn,
    "gowarp_cli": gwc == "yes",
    "sni_activated": sni_a == "yes",
}, ensure_ascii=False))
PY
    [ "$ok_flag" = "yes" ]
}
