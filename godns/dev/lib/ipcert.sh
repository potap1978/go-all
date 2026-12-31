#!/bin/bash
# goDNS — Copyright (c) 2026 potap1978. All rights reserved.
#
# goDNS — Let's Encrypt shortlived IP certificate & self-signed fallback shell facade.
#
# Bash 3.2+ compatible. Wraps lib/ipcert.py, enforces strict ssl-cert secret
# isolation inside ${GODNS_ETC} before granting _dnsdist traversal rights, and
# manages the 12-hour godns-ipcert.timer systemd renewal schedule.
#
# shellcheck disable=SC2148

GODNS_ETC="${GODNS_ETC:-/etc/godns}"
if [ -z "${GODNS_IPCERT_PY:-}" ]; then
    if [ -n "${GODNS_LIB_DIR:-}" ] && [ -r "${GODNS_LIB_DIR}/ipcert.py" ]; then
        GODNS_IPCERT_PY="${GODNS_LIB_DIR}/ipcert.py"
    else
        GODNS_IPCERT_PY="$(cd "$(dirname "${BASH_SOURCE[0]}")" 2>/dev/null && pwd)/ipcert.py"
    fi
fi

IPCERT_UNIT="${IPCERT_UNIT:-godns-ipcert}"
IPCERT_UNIT_DIR="${IPCERT_UNIT_DIR:-${SYSTEMD_UNIT_DIR:-/etc/systemd/system}}"
IPCERT_BIN="${IPCERT_BIN:-/usr/local/bin/godns}"

_ipcert_py() {
    GODNS_ETC="$GODNS_ETC" \
    GODNS_CONFIG="${GODNS_CONFIG:-}" \
    GODNS_DIR="${GODNS_DIR:-}" \
    python3 "$GODNS_IPCERT_PY" "$@"
}

# Print IP certificate status JSON to stdout. Optional $1 = explicit IP.
ipcert_status_json() {
    local ip="${1:-}"
    if [ -z "$ip" ] && declare -F config_get >/dev/null 2>&1; then
        ip=$(config_get cert_host "") || ip=""
    fi
    if [ -n "$ip" ]; then
        _ipcert_py status --ip "$ip" --json
    else
        _ipcert_py status --json
    fi
}

# Ensure 10-year EC P-256 self-signed fallback cert under ${GODNS_ETC}/tls/self/.
ipcert_ensure_self() {
    _ipcert_py ensure-self "$@"
}

# Enforce strict root:root 0700/0600 isolation on ALL sensitive sibling files/dirs
# inside ${GODNS_ETC} BEFORE granting group ssl-cert traversal (0750) to
# ${GODNS_ETC}/tls/ip/<stamp>/{fullchain,privkey}.pem (0640).
ipcert_grant_dnsdist_access() {
    local svcuser="${1:-}" cur_link="" cur_real="" dir="" f="" runuser_bin=""
    local etc_dir="${GODNS_ETC:-/etc/godns}"
    local tls_dir="${etc_dir}/tls"
    local ip_dir="${tls_dir}/ip"

    if [ -z "$svcuser" ]; then
        if declare -F dnsdist_service_user >/dev/null 2>&1; then
            svcuser=$(dnsdist_service_user) || svcuser="_dnsdist"
        else
            svcuser="${DNSDIST_USER:-_dnsdist}"
        fi
    fi

    # 1) Mandatory isolation BEFORE relaxing ${GODNS_ETC} group traversal to ssl-cert:
    #    no member of ssl-cert (such as _dnsdist) may ever read panel, bot, GitHub,
    #    setup, user, or ACME account secrets.
    for dir in "${etc_dir}/webui" "${etc_dir}/filters" "${tls_dir}/acme" "${tls_dir}/self"; do
        if [ -d "$dir" ]; then
            chown root:root "$dir" 2>/dev/null || true
            chmod 0700 "$dir" 2>/dev/null || true
        fi
    done
    for f in "${etc_dir}/bot.env" "${etc_dir}/github.env" "${etc_dir}/setup.json" \
             "${etc_dir}/users.json" "${etc_dir}/config.json" \
             "${ip_dir}/meta.json" \
             "${tls_dir}/acme/account-le.key" "${tls_dir}/acme/account-staging.key"; do
        if [ -f "$f" ]; then
            chown root:root "$f" 2>/dev/null || true
            chmod 0600 "$f" 2>/dev/null || true
        fi
    done

    cur_link="${ip_dir}/current"
    if [ ! -e "${cur_link}/fullchain.pem" ] || [ ! -e "${cur_link}/privkey.pem" ]; then
        return 1
    fi
    cur_real=$(cd "$cur_link" 2>/dev/null && pwd -P) || cur_real="$cur_link"

    # 2) Ensure ssl-cert group exists and service user belongs to it (root only).
    if [ "$(id -u)" -eq 0 ] && [ "$svcuser" != "root" ]; then
        if ! getent group ssl-cert >/dev/null 2>&1; then
            if command -v addgroup >/dev/null 2>&1; then
                addgroup --system ssl-cert >/dev/null 2>&1 || true
            elif command -v groupadd >/dev/null 2>&1; then
                groupadd --system ssl-cert >/dev/null 2>&1 || true
            fi
        fi
        if id "$svcuser" >/dev/null 2>&1 && getent group ssl-cert >/dev/null 2>&1; then
            case " $(id -nG "$svcuser" 2>/dev/null || true) " in
                *" ssl-cert "*) : ;;
                *) usermod -aG ssl-cert "$svcuser" >/dev/null 2>&1 || true ;;
            esac
        fi
    fi

    # 3) Grant minimal group ssl-cert traversal along ONLY the IP-cert chain path.
    for dir in "$etc_dir" "$tls_dir" "$ip_dir" "$cur_real"; do
        if [ -d "$dir" ]; then
            chgrp ssl-cert "$dir" 2>/dev/null || true
            chmod 0750 "$dir" 2>/dev/null || true
        fi
    done
    for f in "${cur_real}/privkey.pem" "${cur_real}/fullchain.pem"; do
        if [ -f "$f" ]; then
            chgrp ssl-cert "$f" 2>/dev/null || true
            chmod 0640 "$f" 2>/dev/null || true
        fi
    done

    # 4) Prove read access as $svcuser when running as root with runuser available.
    if [ "$(id -u)" -eq 0 ] && [ "$svcuser" != "root" ] && id "$svcuser" >/dev/null 2>&1; then
        runuser_bin=$(command -v runuser 2>/dev/null) || runuser_bin=""
        if [ -z "$runuser_bin" ] && [ -x /usr/sbin/runuser ]; then
            runuser_bin=/usr/sbin/runuser
        fi
        if [ -n "$runuser_bin" ]; then
            if ! "$runuser_bin" -u "$svcuser" -g ssl-cert -- test -r "${cur_link}/privkey.pem" 2>/dev/null \
               || ! "$runuser_bin" -u "$svcuser" -g ssl-cert -- test -r "${cur_link}/fullchain.pem" 2>/dev/null; then
                return 1
            fi
        fi
    fi
    return 0
}

# Install and enable the 12-hour systemd renewal timer (godns-ipcert.timer).
ipcert_install_timer() {
    local unit="$IPCERT_UNIT" dir="$IPCERT_UNIT_DIR"
    local sfile="${dir}/${unit}.service" tfile="${dir}/${unit}.timer"
    local stmp="" ttmp=""

    mkdir -p "$dir" 2>/dev/null || return 1
    stmp="${sfile}.tmp.$$"
    ttmp="${tfile}.tmp.$$"

    if ! {
        printf '%s\n' '[Unit]'
        printf '%s\n' "Description=goDNS pro: Let's Encrypt shortlived IP certificate renewal"
        printf '%s\n' 'After=network-online.target'
        printf '%s\n' 'Wants=network-online.target'
        printf '%s\n' ''
        printf '%s\n' '[Service]'
        printf '%s\n' 'Type=oneshot'
        printf 'ExecStart=%s --ipcert-tick\n' "$IPCERT_BIN"
        printf '%s\n' 'TimeoutStartSec=10min'
    } > "$stmp" 2>/dev/null; then
        rm -f "$stmp" 2>/dev/null || true
        return 1
    fi

    if ! {
        printf '%s\n' '[Unit]'
        printf '%s\n' 'Description=goDNS pro: check shortlived IP certificate every 12 hours'
        printf '%s\n' ''
        printf '%s\n' '[Timer]'
        printf '%s\n' 'OnCalendar=*-*-* 00/12:00:00'
        printf '%s\n' 'RandomizedDelaySec=1h'
        printf '%s\n' 'Persistent=true'
        printf '%s\n' ''
        printf '%s\n' '[Install]'
        printf '%s\n' 'WantedBy=timers.target'
    } > "$ttmp" 2>/dev/null; then
        rm -f "$stmp" "$ttmp" 2>/dev/null || true
        return 1
    fi

    chmod 0644 "$stmp" "$ttmp" 2>/dev/null || true
    mv -f "$stmp" "$sfile" 2>/dev/null || { rm -f "$stmp" "$ttmp" 2>/dev/null || true; return 1; }
    mv -f "$ttmp" "$tfile" 2>/dev/null || { rm -f "$ttmp" 2>/dev/null || true; return 1; }

    if command -v systemctl >/dev/null 2>&1; then
        systemctl daemon-reload >/dev/null 2>&1 || true
        systemctl enable --now "${unit}.timer" >/dev/null 2>&1 || true
    fi
    return 0
}

# Disable and remove godns-ipcert.{timer,service}.
ipcert_remove_timer() {
    local unit="$IPCERT_UNIT" dir="$IPCERT_UNIT_DIR"
    local sfile="${dir}/${unit}.service" tfile="${dir}/${unit}.timer"

    if [ -e "$sfile" ] || [ -e "$tfile" ]; then
        if command -v systemctl >/dev/null 2>&1; then
            systemctl disable --now "${unit}.timer" >/dev/null 2>&1 || true
            systemctl stop "${unit}.service" >/dev/null 2>&1 || true
        fi
        rm -f "$sfile" "$tfile" 2>/dev/null || true
        if command -v systemctl >/dev/null 2>&1; then
            systemctl daemon-reload >/dev/null 2>&1 || true
            systemctl reset-failed "${unit}.timer" "${unit}.service" >/dev/null 2>&1 || true
        fi
    fi
    return 0
}

# Issue a Let's Encrypt shortlived IP certificate (args forwarded to ipcert.py issue).
# Grants _dnsdist read access and arms the 12h renewal timer on success.
ipcert_issue() {
    local out="" rc=0
    out=$(_ipcert_py issue "$@") || rc=$?
    if [ "$rc" -eq 0 ]; then
        ipcert_grant_dnsdist_access || true
        ipcert_install_timer || true
    fi
    if [ -n "$out" ]; then
        printf '%s\n' "$out"
    fi
    return "$rc"
}

# Periodic renewal tick invoked by godns-ipcert.timer (`godns --ipcert-tick`).
# Re-grants ssl-cert access and live-reloads dnsdist certs when cert_mode=ip and renewed.
ipcert_tick() {
    local out="" rc=0 renewed="no" cmode=""
    out=$(_ipcert_py tick --json "$@") || rc=$?
    case "$out" in
        *'"renewed": true'*|*'"renewed":true'*) renewed="yes" ;;
    esac
    if [ "$renewed" = "yes" ]; then
        ipcert_grant_dnsdist_access || true
        if declare -F config_get >/dev/null 2>&1; then
            cmode=$(config_get cert_mode "") || cmode=""
        fi
        if [ "$cmode" = "ip" ]; then
            if declare -F engine_reload_certs >/dev/null 2>&1; then
                engine_reload_certs >/dev/null 2>&1 || true
            elif command -v systemctl >/dev/null 2>&1; then
                systemctl reload "${GODNS_SERVICE:-dnsdist}" >/dev/null 2>&1 \
                    || systemctl restart "${GODNS_SERVICE:-dnsdist}" >/dev/null 2>&1 || true
            fi
        fi
    fi
    if [ -n "$out" ]; then
        printf '%s\n' "$out"
    fi
    return "$rc"
}

# Remove timer units and all IP/ACME/self-signed TLS files under ${GODNS_ETC}/tls/.
ipcert_remove() {
    ipcert_remove_timer || true
    _ipcert_py remove --json >/dev/null 2>&1 || true
    return 0
}
