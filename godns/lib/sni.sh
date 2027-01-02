#!/usr/bin/env bash
# goDNS — Copyright (c) 2026 potap1978. All rights reserved.
#
# goDNS pro — Zero-MITM :443 SNI Proxy lifecycle manager (godns-sni.service).
#
# Soft opt-in architecture:
#   - When sni_proxy_enabled != "yes", dnsdist binds external :443 directly
#     and godns-sni.service stays disabled/stopped.
#   - When sni_proxy_enabled == "yes" (and doh_port == 443 with a concrete
#     public IPv4), dnsdist moves its DoH listener to loopback
#     127.0.0.1:<sni_internal_doh_port> with PROXYv2 ACL on 127.83.78.73/32,
#     spoofs curated domains to the server's concrete IP (bypassing
#     127.83.78.74/32), and godns-sni.service multiplexes external :443.
#   - Any failure during activation rolls back automatically so DNS stays up.
#
# All diagnostic/status log lines go strictly to stderr; machine-readable
# getters (sni_spoof_ips, sni_check_eligible, sni_status) emit clean stdout.

GODNS_SNI_UNIT="${GODNS_SNI_UNIT:-godns-sni}"
GODNS_SNI_UNIT_DIR="${GODNS_SNI_UNIT_DIR:-/etc/systemd/system}"
GODNS_SNI_CONF="${GODNS_SNI_CONF:-${GODNS_SNI_CONFIG:-${GODNS_ETC:-/etc/godns}/sni-config.json}}"
GODNS_SNI_DOMAINS="${GODNS_SNI_DOMAINS:-${GODNS_ETC:-/etc/godns}/sni-domains.list}"
GODNS_SNI_RUN_DIR="${GODNS_SNI_RUN_DIR:-/run/godns-sni}"
GODNS_SNI_STATS_PERSIST="${GODNS_SNI_STATS_PERSIST:-${GODNS_STATS_DIR:-/var/lib/godns}/sni-stats.json}"
GODNS_SNI_LISTS_DIR="${GODNS_SNI_LISTS_DIR:-${GODNS_STATS_DIR:-/var/lib/godns}/sni-lists}"
GODNS_SNI_UFW_MARKER="${GODNS_SNI_UFW_MARKER:-${GODNS_ETC:-/etc/godns}/.sni-ufw-udp443}"
GODNS_SNI_APP_DIR="${GODNS_SNI_APP_DIR:-${GODNS_DIR:-/opt/godns}/sni}"
GODNS_SNI_SRC_DIR="${GODNS_SNI_SRC_DIR:-$(cd "$(dirname "${BASH_SOURCE[0]}")/.." 2>/dev/null && pwd)/godns-web}"
GODNS_WEBUI_DIR="${GODNS_WEBUI_DIR:-${GODNS_DIR:-/opt/godns}/web}"
GODNS_SNI_DEFAULT_INTERNAL_PORT="${GODNS_SNI_DEFAULT_INTERNAL_PORT:-10443}"

# Stage sni_proxy.py and sni_catalog.py into dedicated $GODNS_SNI_APP_DIR so
# godns-sni.service is decoupled from $GODNS_WEBUI_DIR (survives webui_remove
# and works on CLI-only installs without WebUI).
sni_sync_app() {
    local app_dir="${GODNS_SNI_APP_DIR:-${GODNS_DIR:-/opt/godns}/sni}"
    local src_dir="" cand="" fname="" src_f="" dst_f="" tmp_f=""

    if [ -L "$app_dir" ]; then
        log_error "sni_sync_app: refusing symlinked app dir ${app_dir}"
        return 1
    fi

    for cand in "$GODNS_SNI_SRC_DIR" "${GODNS_WEBUI_SRC:-}" "$GODNS_WEBUI_DIR"; do
        [ -n "$cand" ] || continue
        if [ -r "${cand}/sni_proxy.py" ] && [ -r "${cand}/sni_catalog.py" ]; then
            src_dir="$cand"
            break
        fi
    done

    if [ -z "$src_dir" ]; then
        # Allow unit tests with pre-populated app_dir or mock catalog-only dirs.
        if [ -r "${app_dir}/sni_proxy.py" ] || [ -r "${GODNS_WEBUI_DIR}/sni_catalog.py" ]; then
            return 0
        fi
        return 0
    fi

    mkdir -p "$app_dir" 2>/dev/null || {
        log_error "sni_sync_app: cannot create ${app_dir}"
        return 1
    }
    chmod 0755 "$app_dir" 2>/dev/null || true

    for fname in sni_proxy.py sni_catalog.py; do
        src_f="${src_dir}/${fname}"
        dst_f="${app_dir}/${fname}"
        [ -r "$src_f" ] || continue
        if [ -L "$dst_f" ]; then
            log_error "sni_sync_app: refusing symlinked target ${dst_f}"
            return 1
        fi
        if [ -f "$dst_f" ] && cmp -s "$src_f" "$dst_f" 2>/dev/null; then
            chmod 0644 "$dst_f" 2>/dev/null || true
            continue
        fi
        tmp_f="${dst_f}.tmp.$$"
        if ! cp -f "$src_f" "$tmp_f" 2>/dev/null; then
            rm -f "$tmp_f" 2>/dev/null || true
            log_error "sni_sync_app: failed to copy ${src_f} -> ${dst_f}"
            return 1
        fi
        chmod 0644 "$tmp_f" 2>/dev/null || true
        if ! mv -f "$tmp_f" "$dst_f" 2>/dev/null; then
            rm -f "$tmp_f" 2>/dev/null || true
            log_error "sni_sync_app: failed to install ${dst_f}"
            return 1
        fi
    done
    return 0
}

# Emit concrete spoof IPs as "ipv4|ipv6" on stdout.
# Returns 0 when a concrete public IPv4 is available, 1 otherwise.
sni_spoof_ips() {
    local bip="" bip6="" eff_ip6="" doh_port="" dot_port=""
    local cand="" scan="" pub4="" priv4="" priv_if="" pub6=""
    local ipv4="" ipv6=""

    bip=$(godns_bind_ip 2>/dev/null) || bip=""
    if [ "$bip" = "none" ]; then
        ipv4=""
    elif [ -n "$bip" ] && valid_ip4 "$bip"; then
        if godns_ip_is_public "$bip"; then
            ipv4="$bip"
        else
            cand=$(godns_public_ip 2>/dev/null) || cand=""
            if [ -n "$cand" ] && valid_ip4 "$cand" && godns_ip_is_public "$cand"; then
                ipv4="$cand"
            fi
        fi
    else
        cand=$(get_server_ip 2>/dev/null) || cand=""
        if [ -n "$cand" ] && valid_ip4 "$cand" && godns_ip_is_public "$cand"; then
            ipv4="$cand"
        fi
    fi

    doh_port=$(config_get doh_port "8443" 2>/dev/null) || doh_port="8443"
    dot_port=$(config_get dot_port "8853" 2>/dev/null) || dot_port="8853"
    if declare -F godns_effective_bind_ip6 >/dev/null 2>&1; then
        eff_ip6=$(godns_effective_bind_ip6 "$doh_port" "$dot_port" 2>/dev/null) || eff_ip6=""
    else
        bip6=$(godns_bind_ip6 2>/dev/null) || bip6=""
        case "$bip6" in
            none) eff_ip6="" ;;
            all)  eff_ip6="::" ;;
            *)    eff_ip6="$bip6" ;;
        esac
    fi
    if [ -n "$eff_ip6" ] && [ "$eff_ip6" != "none" ]; then
        if [ "$eff_ip6" = "::" ]; then
            scan=$(_godns_scan_local_ips 2>/dev/null) || scan="|||"
            IFS='|' read -r pub4 priv4 priv_if pub6 <<< "$scan"
            if [ -n "$pub6" ] && valid_ip6 "$pub6" && godns_ip_is_public "$pub6"; then
                ipv6="$pub6"
            fi
        elif valid_ip6 "$eff_ip6" && godns_ip_is_public "$eff_ip6"; then
            ipv6="$eff_ip6"
        fi
    fi

    printf '%s|%s\n' "$ipv4" "$ipv6"
    [ -n "$ipv4" ]
}

# Returns 0 iff doh_port == "443" and a concrete public spoof IPv4 exists.
# Otherwise prints a machine-readable reason ("port_not_443" or "no_public_ipv4")
# on stdout and returns 1.
sni_check_eligible() {
    local doh_port="" ips="" ipv4="" ipv6=""
    doh_port=$(config_get doh_port "8443" 2>/dev/null) || doh_port="8443"
    if [ "$doh_port" != "443" ]; then
        printf 'port_not_443\n'
        return 1
    fi
    ips=$(sni_spoof_ips 2>/dev/null) || ips="|"
    IFS='|' read -r ipv4 ipv6 <<< "$ips"
    if [ -z "$ipv4" ] || ! valid_ip4 "$ipv4"; then
        printf 'no_public_ipv4\n'
        return 1
    fi
    return 0
}

# Pick an available loopback TCP port for dnsdist's internal DoH listener.
_sni_pick_internal_port() {
    local cur_port="" own_pids="" cand=""
    cur_port=$(config_get sni_internal_doh_port "" 2>/dev/null) || cur_port=""
    if declare -F _godns_own_pids >/dev/null 2>&1; then
        own_pids=$(_godns_own_pids 2>/dev/null) || own_pids=""
    fi
    if [ -n "$cur_port" ] && valid_port "$cur_port" && [ "$cur_port" != "443" ]; then
        if ! port_in_use_on_ip "$cur_port" "127.0.0.1" "$own_pids"; then
            printf '%s' "$cur_port"
            return 0
        fi
    fi
    for cand in "$GODNS_SNI_DEFAULT_INTERNAL_PORT" 10444 10445 11443 12443 14443 18443 20443; do
        valid_port "$cand" || continue
        [ "$cand" != "443" ] || continue
        if ! port_in_use_on_ip "$cand" "127.0.0.1" "$own_pids"; then
            printf '%s' "$cand"
            return 0
        fi
    done
    return 1
}

# Write /etc/systemd/system/godns-sni.service atomically and reload systemd.
sni_write_unit() {
    local unit_file="${GODNS_SNI_UNIT_DIR}/${GODNS_SNI_UNIT}.service"
    local tmp_unit="${unit_file}.tmp.$$"
    local py_bin="/usr/bin/python3"
    local stats_dir="${GODNS_STATS_DIR:-/var/lib/godns}"
    local run_name=""

    if [ ! -x "$py_bin" ]; then
        py_bin=$(command -v python3 2>/dev/null || printf '/usr/bin/python3')
    fi
    run_name=$(basename "$GODNS_SNI_RUN_DIR")
    [ -n "$run_name" ] || run_name="godns-sni"

    mkdir -p "$GODNS_SNI_UNIT_DIR" 2>/dev/null || {
        log_error "sni_write_unit: cannot create ${GODNS_SNI_UNIT_DIR}"
        return 1
    }

    if ! cat > "$tmp_unit" <<UNIT
# goDNS pro — Zero-MITM :443 SNI Proxy (auto-generated, do not edit manually)
[Unit]
Description=goDNS pro Zero-MITM SNI Proxy
After=network-online.target dnsdist.service
Wants=network-online.target dnsdist.service

[Service]
Type=simple
ExecStart="${py_bin}" "${GODNS_SNI_APP_DIR}/sni_proxy.py" --config "${GODNS_SNI_CONF}"
ExecReload=/bin/kill -HUP \$MAINPID
Restart=on-failure
RestartSec=1s
LimitNOFILE=65535
MemoryMax=512M
TasksMax=4096
AmbientCapabilities=CAP_NET_BIND_SERVICE
CapabilityBoundingSet=CAP_NET_BIND_SERVICE
NoNewPrivileges=true
ProtectSystem=strict
ProtectHome=true
PrivateTmp=true
RuntimeDirectory=${run_name}
RuntimeDirectoryMode=0750
ReadWritePaths="${GODNS_SNI_RUN_DIR}" "${stats_dir}"

[Install]
WantedBy=multi-user.target
UNIT
    then
        rm -f "$tmp_unit" 2>/dev/null || true
        log_error "sni_write_unit: failed to write ${tmp_unit}"
        return 1
    fi

    chmod 0644 "$tmp_unit" 2>/dev/null || true
    if ! mv -f "$tmp_unit" "$unit_file"; then
        rm -f "$tmp_unit" 2>/dev/null || true
        log_error "sni_write_unit: failed to install ${unit_file}"
        return 1
    fi
    if command -v systemctl >/dev/null 2>&1; then
        systemctl daemon-reload >/dev/null 2>&1 || true
    fi
    return 0
}

# Preflight check on Linux: verify the host kernel allows binding secondary
# 127.0.0.0/8 loopback addresses (guards restricted LXC/OpenVZ containers
# whose lo interface only carries 127.0.0.1/32).
_sni_check_loopback_bind() {
    if [ "${GODNS_SNI_SKIP_LO_CHECK:-0}" = "1" ]; then
        return 0
    fi
    if [ "$(uname -s 2>/dev/null || true)" != "Linux" ]; then
        return 0
    fi
    python3 - <<'PY' >&2
import socket
import sys

for ip in ("127.83.78.73", "127.83.78.74"):
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        sock.bind((ip, 0))
    except OSError as exc:
        sys.stderr.write(f"sni_apply: loopback bind preflight failed for {ip}: {exc}\n")
        sys.exit(1)
    finally:
        sock.close()
PY
}

# Ensure _dnsdist can traverse $GODNS_ETC and read sni-domains.list (refusing symlinks).
_sni_ensure_domains_perms() {
    local domains_file="${1:-$GODNS_SNI_DOMAINS}"
    local parent_dir="" svc_group=""
    if declare -F _dnsdist_ensure_sni_domains_perms >/dev/null 2>&1; then
        _dnsdist_ensure_sni_domains_perms "$domains_file"
        return $?
    fi
    [ -n "$domains_file" ] || return 0
    if [ -L "$domains_file" ]; then
        log_warning "sni_apply: refusing permission change on symlink ${domains_file}"
        return 1
    fi
    parent_dir=$(dirname "$domains_file")
    if [ -n "$parent_dir" ] && [ -d "$parent_dir" ] && [ ! -L "$parent_dir" ]; then
        chmod a+x "$parent_dir" 2>/dev/null || true
    fi
    if [ -f "$domains_file" ]; then
        svc_group="${DNSDIST_GROUP:-_dnsdist}"
        if command -v getent >/dev/null 2>&1 && getent group "$svc_group" >/dev/null 2>&1; then
            chown "root:${svc_group}" "$domains_file" 2>/dev/null || true
            chmod 0640 "$domains_file" 2>/dev/null || true
        else
            chmod 0644 "$domains_file" 2>/dev/null || true
        fi
    fi
    return 0
}

# Atomically create or update sni-config.json with runtime network parameters
# while preserving all user-configured presets, custom domains, ACL, and exit keys.
# Prints "restart" on stdout when listen_ips/listen_port changed (or config is new),
# otherwise prints "reload". Refuses symlinks and writes via 0600 mkstemp -> 0640 replace.
_sni_sync_config() {
    local int_port="$1" spoof_v4="$2" spoof_v6="$3"
    local domain="" bip="" eff_ip6="" doh_port="" dot_port="" plain_listen=""
    local use_pp="yes" conf_dir="" warp_port="40000"

    domain=$(config_get domain "" 2>/dev/null) || domain=""
    doh_port=$(config_get doh_port "443" 2>/dev/null) || doh_port="443"
    dot_port=$(config_get dot_port "8853" 2>/dev/null) || dot_port="8853"
    plain_listen=$(config_get plain_listen "127.0.0.1:53" 2>/dev/null) || plain_listen="127.0.0.1:53"
    if [ -z "$plain_listen" ] || [ "$plain_listen" = "none" ]; then
        plain_listen="127.0.0.1:53"
    fi
    bip=$(godns_bind_ip 2>/dev/null) || bip=""
    if declare -F godns_effective_bind_ip6 >/dev/null 2>&1; then
        eff_ip6=$(godns_effective_bind_ip6 "$doh_port" "$dot_port" 2>/dev/null) || eff_ip6=""
    fi
    if [ "${DNSDIST_HAS_PROXY_PROTO:-yes}" != "yes" ]; then
        use_pp="no"
    fi
    if declare -F _warp_socks_port >/dev/null 2>&1; then
        warp_port=$(_warp_socks_port 2>/dev/null) || warp_port="40000"
    elif [ -f "${GODNS_WARP_MANAGER_CONF:-/etc/warp-manager/config}" ] \
         && [ ! -L "${GODNS_WARP_MANAGER_CONF:-/etc/warp-manager/config}" ]; then
        warp_port=$(awk -F= '$1~/^[[:space:]]*(export[[:space:]]+)?SOCKS_PORT[[:space:]]*$/{sub(/#.*$/,"",$2); gsub(/["'\''[:space:]]/,"",$2); print $2; exit}' "${GODNS_WARP_MANAGER_CONF:-/etc/warp-manager/config}" 2>/dev/null) || warp_port="40000"
    fi
    valid_port "$warp_port" || warp_port="40000"

    conf_dir=$(dirname "$GODNS_SNI_CONF")
    if [ -L "$conf_dir" ] || [ -L "$GODNS_SNI_CONF" ]; then
        log_error "sni_apply: refusing symlinked config path ${GODNS_SNI_CONF}"
        return 1
    fi
    mkdir -p "$conf_dir" 2>/dev/null || return 1

    python3 - "$GODNS_SNI_CONF" "$int_port" "$spoof_v4" "$spoof_v6" \
        "$domain" "$bip" "$eff_ip6" "$GODNS_SNI_DOMAINS" \
        "${GODNS_SNI_RUN_DIR}/stats.json" "$GODNS_SNI_STATS_PERSIST" \
        "${GODNS_SNI_RUN_DIR}/authorized_clients.json" "$use_pp" "$plain_listen" \
        "127.0.0.1:${warp_port}" "$GODNS_SNI_LISTS_DIR" <<'PY'
import json
import os
import sys
import tempfile

(
    conf_path,
    int_port_s,
    spoof_v4,
    spoof_v6,
    domain,
    bip,
    eff_ip6,
    domains_file,
    stats_path,
    persist_stats_path,
    auth_path,
    use_pp,
    plain_listen,
    def_warp_addr,
    lists_dir,
) = sys.argv[1:16]

conf_dir = os.path.dirname(conf_path) or "."
if os.path.islink(conf_path) or os.path.islink(conf_dir):
    sys.stderr.write(f"sni_apply: refusing symlinked config path {conf_path}\n")
    sys.exit(1)

existed = os.path.exists(conf_path)
doc = {}
if existed and os.path.isfile(conf_path):
    try:
        with open(conf_path, "r", encoding="utf-8") as fh:
            loaded = json.load(fh)
        if isinstance(loaded, dict):
            doc = loaded
    except Exception:
        doc = {}

prev_listen_ips = doc.get("listen_ips")
prev_listen_port = doc.get("listen_port")

listen_ips = []
if bip != "none":
    listen_ips.append(bip if bip else "0.0.0.0")
if eff_ip6 and eff_ip6 != "none" and eff_ip6 != bip:
    listen_ips.append(eff_ip6)
if not listen_ips:
    listen_ips = ["0.0.0.0"]

own_ips = [ip for ip in (spoof_v4, spoof_v6) if ip]

dns_server = "127.0.0.1"
dns_port = 53
pl = (plain_listen or "").strip()
if pl and pl != "none":
    if pl.startswith("[") and "]" in pl:
        host_part, _, rest = pl[1:].partition("]")
        if host_part:
            dns_server = host_part
        if rest.startswith(":") and rest[1:].isdigit():
            p = int(rest[1:])
            if 1 <= p <= 65535:
                dns_port = p
    elif pl.count(":") == 1:
        host_part, port_part = pl.rsplit(":", 1)
        if host_part.strip():
            dns_server = host_part.strip()
        if port_part.isdigit():
            p = int(port_part)
            if 1 <= p <= 65535:
                dns_port = p
    else:
        dns_server = pl

if not existed:
    doc.setdefault("presets", ["gemini", "openai", "claude", "dev_ai"])
else:
    doc.setdefault("presets", [])
doc.setdefault("custom_domains", [])
doc.setdefault("custom_blocks", [])
doc.setdefault("exclude_domains", [])
doc.setdefault("acl_mode", "authorized")
doc.setdefault("auth_ttl_hours", 24.0)
doc.setdefault("allow_cidrs", [])
doc.setdefault("blocked_devices", [])
doc.setdefault("exit_mode", "direct")
if not doc.get("warp_socks5"):
    doc["warp_socks5"] = def_warp_addr or "127.0.0.1:40000"
doc.setdefault("socks5_addr", "")
doc.setdefault("socks5_user", "")
doc.setdefault("socks5_pass", "")
doc.setdefault("warp_presets", [])
doc.setdefault("warp_domains", [])
doc.setdefault("default_excludes_enabled", True)
doc.setdefault("external_lists", [])
doc.setdefault("external_lists_cache_dir", lists_dir or "/var/lib/godns/sni-lists")
doc.setdefault("cgnat_v4_prefixlen", 24)
doc.setdefault("proxy_protocol_src_ip", "127.83.78.73")
doc.setdefault("dns_bypass_src_ip", "127.83.78.74")

doc["listen_port"] = 443
doc["listen_ips"] = listen_ips
doc["internal_doh_host"] = "127.0.0.1"
doc["internal_doh_port"] = int(int_port_s)
doc["own_domain"] = domain
doc["own_ips"] = own_ips
doc["domains_file"] = domains_file
doc["stats_path"] = stats_path
doc["persist_stats_path"] = persist_stats_path
doc["authorized_clients_path"] = auth_path
doc["use_proxy_protocol"] = (use_pp == "yes")
doc["dns_server"] = dns_server
doc["dns_port"] = dns_port

fd, tmp_path = tempfile.mkstemp(dir=conf_dir, prefix=".sni-config.")
try:
    os.chmod(tmp_path, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(doc, fh, indent=2, ensure_ascii=False)
        fh.write("\n")
        fh.flush()
        os.fsync(fh.fileno())
    os.chmod(tmp_path, 0o640)
    os.replace(tmp_path, conf_path)
except Exception:
    try:
        os.unlink(tmp_path)
    except OSError:
        pass
    raise

listen_changed = (
    not existed
    or prev_listen_ips != listen_ips
    or prev_listen_port != 443
)
sys.stdout.write("restart\n" if listen_changed else "reload\n")
PY
}

# Apply engine configuration (dispatcher or direct dnsdist fallback).
_sni_apply_engine() {
    if declare -F engine_apply >/dev/null 2>&1; then
        engine_apply
        return $?
    fi
    if declare -F dnsdist_apply >/dev/null 2>&1; then
        dnsdist_apply
        return $?
    fi
    log_error "sni_apply: neither engine_apply nor dnsdist_apply is loaded"
    return 1
}

# Recompile sni-domains.list from current sni-config.json & sni_catalog.py,
# atomically replacing the live file only when compiled output changed.
# Prints "changed" or "unchanged" on stdout.
sni_refresh_compiled_domains() {
    local enabled="" catalog_py="" dom_dir="" tmp_dom=""
    enabled=$(config_get sni_proxy_enabled "no" 2>/dev/null) || enabled="no"
    case "$enabled" in
        yes|true|1|YES|TRUE) enabled="yes" ;;
        *)                   enabled="no" ;;
    esac
    if [ "$enabled" != "yes" ] || [ ! -f "$GODNS_SNI_CONF" ] || [ -L "$GODNS_SNI_CONF" ]; then
        printf 'unchanged\n'
        return 0
    fi
    if [ -L "$GODNS_SNI_DOMAINS" ]; then
        log_warning "sni_refresh_compiled_domains: refusing symlink ${GODNS_SNI_DOMAINS}"
        printf 'unchanged\n'
        return 0
    fi
    if [ -r "${GODNS_SNI_APP_DIR}/sni_catalog.py" ] && [ ! -L "${GODNS_SNI_APP_DIR}/sni_catalog.py" ]; then
        catalog_py="${GODNS_SNI_APP_DIR}/sni_catalog.py"
    elif [ -r "${GODNS_WEBUI_DIR}/sni_catalog.py" ] && [ ! -L "${GODNS_WEBUI_DIR}/sni_catalog.py" ]; then
        catalog_py="${GODNS_WEBUI_DIR}/sni_catalog.py"
    fi
    if [ -z "$catalog_py" ]; then
        printf 'unchanged\n'
        return 0
    fi
    dom_dir=$(dirname "$GODNS_SNI_DOMAINS")
    if [ -L "$dom_dir" ]; then
        log_warning "sni_refresh_compiled_domains: refusing symlinked dir ${dom_dir}"
        printf 'unchanged\n'
        return 0
    fi
    mkdir -p "$dom_dir" 2>/dev/null || { printf 'unchanged\n'; return 0; }
    tmp_dom=$(mktemp "${dom_dir}/.sni-domains.tmp.XXXXXX" 2>/dev/null) || { printf 'unchanged\n'; return 0; }
    if ! python3 "$catalog_py" --compile --config "$GODNS_SNI_CONF" --out "$tmp_dom" >/dev/null 2>&1; then
        rm -f "$tmp_dom" 2>/dev/null || true
        printf 'unchanged\n'
        return 0
    fi
    if [ ! -f "$GODNS_SNI_DOMAINS" ] || ! cmp -s "$tmp_dom" "$GODNS_SNI_DOMAINS" 2>/dev/null; then
        if ! mv -f "$tmp_dom" "$GODNS_SNI_DOMAINS" 2>/dev/null; then
            rm -f "$tmp_dom" 2>/dev/null || true
            printf 'unchanged\n'
            return 0
        fi
        _sni_ensure_domains_perms "$GODNS_SNI_DOMAINS" >/dev/null 2>&1 || true
        printf 'changed\n'
        return 0
    fi
    rm -f "$tmp_dom" 2>/dev/null || true
    printf 'unchanged\n'
    return 0
}

# Check whether ufw is installed and active (read-only probe).
_sni_ufw_is_active() {
    command -v ufw >/dev/null 2>&1 || return 1
    LC_ALL=C ufw status 2>/dev/null | grep -qi '^Status:[[:space:]]*active'
}

# Apply or delete one neighbour-safe QUIC UDP :443 fast-reject ufw spec:
#   any       -> ufw [delete] reject 443/udp
#   v4:<ip4>  -> ufw [delete] reject proto udp from any to <ip4> port 443
#   v6:<ip6>  -> ufw [delete] reject proto udp from any to <ip6> port 443
_sni_ufw_apply_spec() {
    local op="${1:-}" spec="${2:-}" addr=""
    case "$spec" in
        any)
            if [ "$op" = "delete" ]; then
                ufw delete reject 443/udp >/dev/null 2>&1 || true
            else
                ufw reject 443/udp >/dev/null 2>&1 || true
            fi
            ;;
        v4:*)
            addr="${spec#v4:}"
            valid_ip4 "$addr" || return 0
            if [ "$op" = "delete" ]; then
                ufw delete reject proto udp from any to "$addr" port 443 >/dev/null 2>&1 || true
            else
                ufw reject proto udp from any to "$addr" port 443 >/dev/null 2>&1 || true
            fi
            ;;
        v6:*)
            addr="${spec#v6:}"
            valid_ip6 "$addr" || return 0
            if [ "$op" = "delete" ]; then
                ufw delete reject proto udp from any to "$addr" port 443 >/dev/null 2>&1 || true
            else
                ufw reject proto udp from any to "$addr" port 443 >/dev/null 2>&1 || true
            fi
            ;;
    esac
    return 0
}

# Remove previously applied SNI QUIC UDP :443 reject ufw rule(s) recorded in marker.
_sni_ufw_remove_quic_reject() {
    local marker="${GODNS_SNI_UFW_MARKER:-${GODNS_ETC:-/etc/godns}/.sni-ufw-udp443}"
    local spec=""
    if [ -L "$marker" ] || [ ! -f "$marker" ]; then
        return 0
    fi
    if _sni_ufw_is_active; then
        while IFS= read -r spec; do
            [ -n "$spec" ] || continue
            _sni_ufw_apply_spec delete "$spec"
        done < "$marker"
    fi
    rm -f "$marker" 2>/dev/null || true
    return 0
}

# Synchronize multi-IP-safe ufw reject rule(s) for UDP :443 (QUIC fast-fallback to TCP)
# strictly scoped to goDNS's effective bind IP(s) so neighbours on other IPs are untouched.
_sni_ufw_sync_quic_reject() {
    local marker="${GODNS_SNI_UFW_MARKER:-${GODNS_ETC:-/etc/godns}/.sni-ufw-udp443}"
    local marker_dir="" bip="" eff_ip6="" doh_port="" dot_port="" desired="" prev="" spec="" tmp_m=""
    if ! _sni_ufw_is_active; then
        return 0
    fi
    marker_dir=$(dirname "$marker")
    if [ -L "$marker" ] || [ -L "$marker_dir" ]; then
        return 0
    fi
    doh_port=$(config_get doh_port "443" 2>/dev/null) || doh_port="443"
    dot_port=$(config_get dot_port "853" 2>/dev/null) || dot_port="853"
    if declare -F godns_bind_ip >/dev/null 2>&1; then
        bip=$(godns_bind_ip 2>/dev/null) || bip=""
    else
        bip=$(config_get bind_ip "" 2>/dev/null) || bip=""
    fi
    if declare -F godns_effective_bind_ip6 >/dev/null 2>&1; then
        eff_ip6=$(godns_effective_bind_ip6 "$doh_port" "$dot_port" 2>/dev/null) || eff_ip6=""
    else
        eff_ip6=$(config_get bind_ip6 "" 2>/dev/null) || eff_ip6=""
    fi

    if [ -n "$bip" ] && [ "$bip" != "none" ] && [ "$bip" != "0.0.0.0" ] && [ "$bip" != "all" ] && valid_ip4 "$bip"; then
        desired="v4:${bip}"
    elif [ -z "$bip" ] || [ "$bip" = "0.0.0.0" ] || [ "$bip" = "all" ]; then
        desired="any"
    fi
    if [ -n "$eff_ip6" ] && [ "$eff_ip6" != "none" ] && [ "$eff_ip6" != "all" ] && [ "$eff_ip6" != "::" ] && valid_ip6 "$eff_ip6"; then
        if [ -n "$desired" ]; then
            desired="${desired}"$'\n'"v6:${eff_ip6}"
        else
            desired="v6:${eff_ip6}"
        fi
    fi
    [ -n "$desired" ] || return 0

    if [ -f "$marker" ]; then
        prev=$(cat "$marker" 2>/dev/null) || prev=""
        if [ "$prev" != "$desired" ]; then
            while IFS= read -r spec; do
                [ -n "$spec" ] || continue
                _sni_ufw_apply_spec delete "$spec"
            done <<< "$prev"
        fi
    fi

    while IFS= read -r spec; do
        [ -n "$spec" ] || continue
        _sni_ufw_apply_spec add "$spec"
    done <<< "$desired"

    mkdir -p "$marker_dir" 2>/dev/null || return 0
    tmp_m=$(mktemp "${marker_dir}/.sni-ufw.tmp.XXXXXX" 2>/dev/null) || return 0
    chmod 0600 "$tmp_m" 2>/dev/null || true
    if ! printf '%s\n' "$desired" > "$tmp_m" 2>/dev/null; then
        rm -f "$tmp_m" 2>/dev/null || true
        return 0
    fi
    mv -f "$tmp_m" "$marker" 2>/dev/null || rm -f "$tmp_m" 2>/dev/null || true
    return 0
}

# Automatic rollback: disable SNI proxy, stop godns-sni.service, and restore
# dnsdist directly on external :443 so DNS stays online.
_sni_rollback() {
    local reason="${1:-activation failed}"
    log_error "sni_apply: ${reason} — rolling back to direct dnsdist on :443"
    config_set sni_proxy_enabled no 2>/dev/null || true
    if command -v systemctl >/dev/null 2>&1; then
        systemctl disable --now "$GODNS_SNI_UNIT" >/dev/null 2>&1 \
            || systemctl stop "$GODNS_SNI_UNIT" >/dev/null 2>&1 || true
    fi
    _sni_ufw_remove_quic_reject || true
    _sni_apply_engine >&2 || log_error "sni_apply: rollback dnsdist apply also failed"
    return 1
}

# Handle preflight failure inside sni_apply:
# - When godns-sni.service was already active, keep the healthy running proxy
#   untouched on transient reload preflight failures.
# - When godns-sni.service is NOT active, roll back sni_proxy_enabled="no" and
#   restore direct :443 dnsdist so DoH is never left stranded on 127.0.0.1.
_sni_preflight_fail() {
    local reason="${1:-preflight failed}" was_active="${2:-no}"
    if [ "$was_active" = "yes" ]; then
        log_error "sni_apply: ${reason} (keeping active ${GODNS_SNI_UNIT}.service running)"
        return 1
    fi
    _sni_rollback "$reason"
    return 1
}

# Soft atomic orchestrator for SNI proxy activation, reload, and deactivation.
sni_apply() {
    local enabled="" reason="" ips="" spoof_v4="" spoof_v6="" int_port=""
    local catalog_py=""
    local stats_dir="${GODNS_STATS_DIR:-/var/lib/godns}"
    local was_active="no" sni_ok="no" attempt=0 sync_action="reload"

    enabled=$(config_get sni_proxy_enabled "no" 2>/dev/null) || enabled="no"
    case "$enabled" in
        yes|true|1|YES|TRUE) enabled="yes" ;;
        *)                   enabled="no" ;;
    esac

    if [ "$enabled" != "yes" ]; then
        if command -v systemctl >/dev/null 2>&1; then
            systemctl disable --now "$GODNS_SNI_UNIT" >/dev/null 2>&1 \
                || systemctl stop "$GODNS_SNI_UNIT" >/dev/null 2>&1 || true
        fi
        _sni_ufw_remove_quic_reject || true
        _sni_apply_engine >&2
        return $?
    fi

    if command -v systemctl >/dev/null 2>&1 \
       && systemctl is-active --quiet "$GODNS_SNI_UNIT" 2>/dev/null; then
        was_active="yes"
    fi

    reason=$(sni_check_eligible) || {
        _sni_preflight_fail "not eligible (${reason:-unknown})" "$was_active"
        return 1
    }

    if ! _sni_check_loopback_bind; then
        _sni_preflight_fail "loopback bind preflight failed" "$was_active"
        return 1
    fi

    ips=$(sni_spoof_ips 2>/dev/null) || ips="|"
    IFS='|' read -r spoof_v4 spoof_v6 <<< "$ips"
    if [ -z "$spoof_v4" ] || ! valid_ip4 "$spoof_v4"; then
        _sni_preflight_fail "could not resolve concrete public IPv4" "$was_active"
        return 1
    fi

    int_port=$(_sni_pick_internal_port) || {
        _sni_preflight_fail "no free loopback port available for internal DoH listener" "$was_active"
        return 1
    }

    if ! config_set sni_internal_doh_port "$int_port" 2>/dev/null \
       || ! config_set sni_spoof_ipv4 "$spoof_v4" 2>/dev/null \
       || ! config_set sni_spoof_ipv6 "$spoof_v6" 2>/dev/null; then
        _sni_preflight_fail "failed to persist SNI runtime settings" "$was_active"
        return 1
    fi

    mkdir -p "$GODNS_SNI_RUN_DIR" "$stats_dir" "$(dirname "$GODNS_SNI_CONF")" 2>/dev/null || true
    chmod 0750 "$GODNS_SNI_RUN_DIR" 2>/dev/null || true
    if [ -n "$GODNS_SNI_LISTS_DIR" ] && [ ! -L "$GODNS_SNI_LISTS_DIR" ]; then
        mkdir -p "$GODNS_SNI_LISTS_DIR" 2>/dev/null || true
        chmod 0750 "$GODNS_SNI_LISTS_DIR" 2>/dev/null || true
    fi

    if ! sync_action=$(_sni_sync_config "$int_port" "$spoof_v4" "$spoof_v6"); then
        _sni_preflight_fail "failed to write ${GODNS_SNI_CONF}" "$was_active"
        return 1
    fi
    sync_action="${sync_action%%$'\n'*}"

    if ! sni_sync_app; then
        _sni_preflight_fail "failed to sync SNI app files" "$was_active"
        return 1
    fi
    if [ -r "${GODNS_SNI_APP_DIR}/sni_catalog.py" ]; then
        catalog_py="${GODNS_SNI_APP_DIR}/sni_catalog.py"
    elif [ -r "${GODNS_WEBUI_DIR}/sni_catalog.py" ]; then
        catalog_py="${GODNS_WEBUI_DIR}/sni_catalog.py"
    fi

    if [ -n "$catalog_py" ] && [ -r "$catalog_py" ]; then
        if ! python3 "$catalog_py" --compile --config "$GODNS_SNI_CONF" --out "$GODNS_SNI_DOMAINS" >&2; then
            _sni_preflight_fail "failed to compile ${GODNS_SNI_DOMAINS}" "$was_active"
            return 1
        fi
    fi
    if [ -e "$GODNS_SNI_DOMAINS" ] || [ -L "$GODNS_SNI_DOMAINS" ]; then
        if ! _sni_ensure_domains_perms "$GODNS_SNI_DOMAINS"; then
            _sni_preflight_fail "failed to secure ${GODNS_SNI_DOMAINS} permissions" "$was_active"
            return 1
        fi
    fi

    if ! sni_write_unit; then
        _sni_preflight_fail "failed to write ${GODNS_SNI_UNIT}.service" "$was_active"
        return 1
    fi

    # Step 1: apply dnsdist so external :443 is freed onto 127.0.0.1:<int_port>
    # (and updated SNI spoof rules take effect).
    if ! _sni_apply_engine >&2; then
        _sni_rollback "dnsdist failed to apply SNI proxy configuration"
        return 1
    fi

    # Step 2: start, restart (when listen_ips/listen_port changed), or hot-reload
    # godns-sni.service and verify active state.
    if ! command -v systemctl >/dev/null 2>&1; then
        _sni_rollback "systemctl is not available"
        return 1
    fi

    systemctl enable "$GODNS_SNI_UNIT" >/dev/null 2>&1 || true
    if [ "$was_active" = "yes" ] && [ "$sync_action" != "restart" ] \
       && [ "${GODNS_SNI_FORCE_RESTART:-0}" != "1" ]; then
        if ! systemctl reload "$GODNS_SNI_UNIT" >/dev/null 2>&1; then
            if ! systemctl restart "$GODNS_SNI_UNIT" >/dev/null 2>&1; then
                _sni_rollback "${GODNS_SNI_UNIT}.service failed to reload or restart"
                return 1
            fi
        fi
    else
        if ! systemctl restart "$GODNS_SNI_UNIT" >/dev/null 2>&1; then
            _sni_rollback "${GODNS_SNI_UNIT}.service failed to start"
            return 1
        fi
    fi

    for attempt in 1 2 3; do
        if systemctl is-active --quiet "$GODNS_SNI_UNIT" 2>/dev/null; then
            sni_ok="yes"
            break
        fi
        [ "$attempt" -lt 3 ] && sleep 1
    done

    if [ "$sni_ok" != "yes" ]; then
        _sni_rollback "${GODNS_SNI_UNIT}.service did not become active"
        return 1
    fi

    _sni_ufw_sync_quic_reject || true
    log_success "SNI proxy active on :443 (internal DoH 127.0.0.1:${int_port})"
    return 0
}

# Reconcile SNI proxy state after bind_ip / doh_port / domain / restore / update.
#   - When sni_proxy_enabled == "yes" and still eligible: runs sni_apply (refreshing
#     sni_spoof_ipv4/ipv6, sni-config.json listen_ips/own_domain, dnsdist, and
#     restarting/reloading godns-sni.service).
#   - When sni_proxy_enabled == "yes" and no longer eligible (e.g. doh_port != 443
#     or no concrete public IPv4): auto-disables SNI proxy, stops/disables
#     godns-sni.service, and applies dnsdist directly.
#   - When sni_proxy_enabled != "yes": stops/disables godns-sni.service if active,
#     then applies dnsdist directly.
sni_sync_after_reconfigure() {
    local enabled="" reason=""
    enabled=$(config_get sni_proxy_enabled "no" 2>/dev/null) || enabled="no"
    case "$enabled" in
        yes|true|1|YES|TRUE) enabled="yes" ;;
        *)                   enabled="no" ;;
    esac

    if [ "$enabled" = "yes" ]; then
        if reason=$(sni_check_eligible 2>/dev/null); then
            sni_apply
            return $?
        fi
        log_warning "SNI proxy auto-disabled after network change (${reason:-ineligible})"
        config_set sni_proxy_enabled "no" 2>/dev/null || true
        if command -v systemctl >/dev/null 2>&1; then
            systemctl disable --now "$GODNS_SNI_UNIT" >/dev/null 2>&1 \
                || systemctl stop "$GODNS_SNI_UNIT" >/dev/null 2>&1 || true
        fi
        _sni_ufw_remove_quic_reject || true
        _sni_apply_engine
        return $?
    fi

    if command -v systemctl >/dev/null 2>&1 \
       && systemctl is-active --quiet "$GODNS_SNI_UNIT" 2>/dev/null; then
        systemctl disable --now "$GODNS_SNI_UNIT" >/dev/null 2>&1 \
            || systemctl stop "$GODNS_SNI_UNIT" >/dev/null 2>&1 || true
    fi
    _sni_ufw_remove_quic_reject || true
    _sni_apply_engine
    return $?
}

# Read enabled preset IDs from sni-config.json as comma-separated canonical IDs.
# Defaults to the recommended AI bundle when sni-config.json does not exist yet.
sni_presets_get() {
    if [ -L "$GODNS_SNI_CONF" ]; then
        log_error "sni_presets_get: refusing symlinked config ${GODNS_SNI_CONF}"
        return 1
    fi
    if [ ! -f "$GODNS_SNI_CONF" ]; then
        printf 'gemini,openai,claude,dev_ai\n'
        return 0
    fi
    python3 - "$GODNS_SNI_CONF" <<'PY'
import json
import os
import sys

cfg_path = sys.argv[1]
order = ("gemini", "openai", "claude", "dev_ai", "dev_vendors", "media_work", "games", "streaming")
if os.path.islink(cfg_path):
    sys.exit(1)
try:
    with open(cfg_path, "r", encoding="utf-8") as fh:
        doc = json.load(fh)
    if not isinstance(doc, dict):
        doc = {}
except Exception:
    sys.stdout.write("gemini,openai,claude,dev_ai\n")
    sys.exit(0)

raw = doc.get("presets")
if not isinstance(raw, list):
    sys.stdout.write("gemini,openai,claude,dev_ai\n")
    sys.exit(0)
picked = {str(x).strip() for x in raw if isinstance(x, str)}
out = [p for p in order if p in picked]
sys.stdout.write(",".join(out) + "\n")
PY
}

# Atomically save enabled preset IDs into sni-config.json while preserving all
# existing keys (custom_domains, exclude_domains, blocked_devices, ACL, exit).
sni_presets_set() {
    local raw_list="$*" conf_dir=""
    conf_dir=$(dirname "$GODNS_SNI_CONF")
    if [ -L "$conf_dir" ] || [ -L "$GODNS_SNI_CONF" ]; then
        log_error "sni_presets_set: refusing symlinked config path ${GODNS_SNI_CONF}"
        return 1
    fi
    mkdir -p "$conf_dir" 2>/dev/null || {
        log_error "sni_presets_set: cannot create ${conf_dir}"
        return 1
    }
    python3 - "$GODNS_SNI_CONF" "$raw_list" <<'PY'
import json
import os
import re
import sys
import tempfile

cfg_path, raw_text = sys.argv[1], sys.argv[2]
cfg_dir = os.path.dirname(cfg_path) or "."
if os.path.islink(cfg_path) or os.path.islink(cfg_dir):
    sys.stderr.write(f"sni_presets_set: refusing symlinked config path {cfg_path}\n")
    sys.exit(1)

order = ("gemini", "openai", "claude", "dev_ai", "dev_vendors", "media_work", "games", "streaming")
allowed = set(order)
tokens = [tok.strip() for tok in re.split(r"[\s,]+", raw_text.strip()) if tok.strip()]
bad = [tok for tok in tokens if tok not in allowed]
if bad:
    sys.stderr.write(f"sni_presets_set: unknown preset(s): {', '.join(bad)}\n")
    sys.exit(1)

chosen_set = set(tokens)
ordered_ids = [p for p in order if p in chosen_set]

doc = {}
if os.path.isfile(cfg_path):
    try:
        with open(cfg_path, "r", encoding="utf-8") as fh:
            loaded = json.load(fh)
        if isinstance(loaded, dict):
            doc = loaded
    except Exception:
        doc = {}

doc["presets"] = ordered_ids
doc.setdefault("custom_domains", [])
doc.setdefault("custom_blocks", [])
doc.setdefault("exclude_domains", [])
doc.setdefault("acl_mode", "authorized")
doc.setdefault("auth_ttl_hours", 24.0)
doc.setdefault("allow_cidrs", [])
doc.setdefault("blocked_devices", [])
doc.setdefault("exit_mode", "direct")
doc.setdefault("warp_socks5", "127.0.0.1:40000")
doc.setdefault("socks5_addr", "")
doc.setdefault("socks5_user", "")
doc.setdefault("socks5_pass", "")
doc.setdefault("warp_presets", [])
doc.setdefault("warp_domains", [])
doc.setdefault("default_excludes_enabled", True)
doc.setdefault("external_lists", [])
doc.setdefault("external_lists_cache_dir", os.environ.get("GODNS_SNI_LISTS_DIR") or "/var/lib/godns/sni-lists")
doc.setdefault("cgnat_v4_prefixlen", 24)

fd, tmp_path = tempfile.mkstemp(dir=cfg_dir, prefix=".sni-config.")
try:
    os.chmod(tmp_path, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(doc, fh, indent=2, ensure_ascii=False)
        fh.write("\n")
        fh.flush()
        os.fsync(fh.fileno())
    os.chmod(tmp_path, 0o640)
    os.replace(tmp_path, cfg_path)
except Exception:
    try:
        os.unlink(tmp_path)
    except OSError:
        pass
    raise
PY
}

# Enable SNI proxy atomically (validates eligibility first; rolls back on failure).
sni_enable() {
    local reason="" prev=""
    reason=$(sni_check_eligible) || {
        log_error "sni_enable: not eligible (${reason:-unknown})"
        return 1
    }
    prev=$(config_get sni_proxy_enabled "no" 2>/dev/null) || prev="no"
    config_set sni_proxy_enabled "yes" || return 1
    if ! sni_apply; then
        if [ "$prev" != "yes" ]; then
            config_set sni_proxy_enabled "no" 2>/dev/null || true
        fi
        return 1
    fi
    return 0
}

# Disable SNI proxy atomically (stops godns-sni BEFORE restoring direct dnsdist).
sni_disable() {
    config_set sni_proxy_enabled "no" || return 1
    sni_apply
    return $?
}

# Print machine-readable status on stdout: running | stopped | disabled.
sni_status() {
    local enabled="" active="no"
    enabled=$(config_get sni_proxy_enabled "no" 2>/dev/null) || enabled="no"
    if command -v systemctl >/dev/null 2>&1 \
       && systemctl is-active --quiet "$GODNS_SNI_UNIT" 2>/dev/null; then
        active="yes"
    fi
    if [ "$active" = "yes" ]; then
        printf 'running\n'
        return 0
    fi
    case "$enabled" in
        yes|true|1|YES|TRUE) printf 'stopped\n' ;;
        *)                   printf 'disabled\n' ;;
    esac
    return 0
}

# Stop/disable godns-sni.service, remove unit, reload systemd, and remove all
# SNI runtime/config/domain/stats artifacts.
sni_remove() {
    local unit_file="${GODNS_SNI_UNIT_DIR}/${GODNS_SNI_UNIT}.service"
    _sni_ufw_remove_quic_reject || true
    if command -v systemctl >/dev/null 2>&1; then
        systemctl disable --now "$GODNS_SNI_UNIT" >/dev/null 2>&1 || true
    fi
    rm -f "$unit_file" 2>/dev/null || true
    if command -v systemctl >/dev/null 2>&1; then
        systemctl daemon-reload >/dev/null 2>&1 || true
    fi
    if [ -n "$GODNS_SNI_RUN_DIR" ] && [ "$GODNS_SNI_RUN_DIR" != "/" ]; then
        rm -rf "$GODNS_SNI_RUN_DIR" 2>/dev/null || true
    fi
    if [ -n "$GODNS_SNI_APP_DIR" ] && [ "$GODNS_SNI_APP_DIR" != "/" ]; then
        rm -rf "$GODNS_SNI_APP_DIR" 2>/dev/null || true
    fi
    rm -f "$GODNS_SNI_CONF" "$GODNS_SNI_DOMAINS" "$GODNS_SNI_STATS_PERSIST" 2>/dev/null || true
    return 0
}
