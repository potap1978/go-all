#!/bin/bash
# goTelegram Pro — shared TCP/443 dispatcher helpers

SHARED443_STREAM_CONF="${SHARED443_STREAM_CONF:-/etc/nginx/stream-conf.d/gotelegram-shared443.conf}"
SHARED443_TELEMT_PORT="${SHARED443_TELEMT_PORT:-7443}"
SHARED443_PUBLIC_PORT="${SHARED443_PUBLIC_PORT:-443}"

_shared443_cfg_path() {
    if [ -n "${SHARED443_CONFIG:-}" ]; then
        printf '%s\n' "$SHARED443_CONFIG"
    else
        printf '%s/shared-443.json\n' "${GOTELEGRAM_DIR:-/opt/gotelegram}"
    fi
}

SHARED443_LIB_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
type log_error >/dev/null 2>&1 || source "$SHARED443_LIB_DIR/common.sh"
type install_nginx >/dev/null 2>&1 || source "$SHARED443_LIB_DIR/website.sh"

shared443_detect_nginx_stream() {
    # ВАЖНО про `--with-stream=dynamic`. На Ubuntu nginx собран именно так, и
    # прежняя проверка считала это «stream есть» — подстрока `--with-stream`
    # совпадает. На деле «=dynamic» означает ровно обратное: модуль вынесен в
    # отдельный пакет, без него директива `stream` неизвестна. Проверено на
    # живом сервере: детектор говорил «есть», пакет не ставился, nginx падал на
    # `unknown directive "stream"`.
    local v; v="$(nginx -V 2>&1)"

    # Статическая сборка: stream внутри бинаря, ставить нечего. Требуем ПРОБЕЛ
    # или конец строки после «--with-stream»: иначе шаблон цепляет соседей —
    # --with-stream_ssl_module, --with-stream_realip_module и прочие, которые
    # есть всегда и о наличии самого модуля не говорят ничего.
    printf '%s' "$v" | grep -Eq -- '--with-stream([[:space:]]|$)' && return 0

    # Динамическая: годится, только если .so есть и модуль реально подключён в nginx.conf.
    if printf '%s' "$v" | grep -q -- '--with-stream=dynamic'; then
        local _main_conf="${NGINX_MAIN_CONF:-/etc/nginx/nginx.conf}" _has_so=0
        if [ -f /usr/lib/nginx/modules/ngx_stream_module.so ] \
           || [ -f /etc/nginx/modules/ngx_stream_module.so ] \
           || [ -f /usr/lib64/nginx/modules/ngx_stream_module.so ]; then
            _has_so=1
        fi
        nginx -T 2>/dev/null | awk '/ngx_stream_module/{f=1} END{exit !f}' && return 0
        [ "$_has_so" = "1" ] || return 1
        if ls /etc/nginx/modules-enabled/*stream* >/dev/null 2>&1 \
           && awk '{ sub(/#.*/, ""); if ($0 ~ /modules-enabled\/\*\.conf|load_module[[:space:]]+.*ngx_stream_module/) f=1 } END { exit !f }' "$_main_conf" 2>/dev/null; then
            return 0
        fi
        awk '{ sub(/#.*/, ""); if ($0 ~ /^[[:space:]]*load_module[[:space:]]+.*ngx_stream_module/) f=1 } END { exit !f }' "$_main_conf" 2>/dev/null && return 0
        return 1
    fi
    return 1
}

shared443_install_stream_module() {
    if shared443_detect_nginx_stream; then
        return 0
    fi

    case "$(get_pkg_manager 2>/dev/null || echo unknown)" in
        apt)
            apt_update >/dev/null 2>&1 || true
            apt_install libnginx-mod-stream || return 1
            ;;
        dnf|yum)
            install_pkg nginx-mod-stream || true
            ;;
    esac

    shared443_detect_nginx_stream
}

SHARED443_LAST_NGINX_BAK=""

shared443_ensure_nginx_include() {
    local main_conf="${NGINX_MAIN_CONF:-/etc/nginx/nginx.conf}"
    local stream_dir; stream_dir="$(dirname "$SHARED443_STREAM_CONF")"
    SHARED443_LAST_NGINX_BAK=""
    mkdir -p "$stream_dir"
    if awk -v pat="${stream_dir}/*.conf" '{ sub(/#.*/, ""); if (index($0, pat) > 0) f=1 } END { exit !f }' "$main_conf" 2>/dev/null \
       || nginx -T 2>/dev/null | awk -v pat="${stream_dir}/*.conf" '{ sub(/#.*/, ""); if (index($0, pat) > 0) f=1 } END { exit !f }'; then
        return 0
    fi
    if awk '{ sub(/#.*/, ""); if ($0 ~ /^[[:space:]]*stream[[:space:]]*\{/) f=1 } END { exit !f }' "$main_conf" 2>/dev/null; then
        log_warning "В nginx уже есть stream-блок, но нет include ${stream_dir}/*.conf"
        log_dim "Добавьте include вручную или перенесите $SHARED443_STREAM_CONF в существующий stream-блок."
        return 1
    fi

    local bak="${main_conf}.gotelegram.$(date +%Y%m%d_%H%M%S).$$.bak"
    if cp -p "$main_conf" "$bak" 2>/dev/null; then
        SHARED443_LAST_NGINX_BAK="$bak"
    fi
    cat >> "$main_conf" <<EOF

# goTelegram Pro shared TCP/443 routes
stream {
    include ${stream_dir}/*.conf;
}
EOF
}

shared443_rewrite_telemt_bind() {
    local listen_port="${1:-$SHARED443_TELEMT_PORT}"
    local public_port="${2:-$SHARED443_PUBLIC_PORT}"
    local listen_addr="${3:-127.0.0.1}"
    local cfg_path="${TELEMT_CONFIG:-/etc/telemt/config.toml}"

    if command -v python3 >/dev/null 2>&1; then
        python3 - "$cfg_path" "$listen_port" "$public_port" "$listen_addr" <<'PY'
import os
import re
import sys
import tempfile
from pathlib import Path

path = Path(sys.argv[1])
listen_port = sys.argv[2]
public_port = sys.argv[3]
listen_addr = sys.argv[4]
lines = path.read_text(encoding="utf-8", errors="ignore").splitlines() if path.exists() else []
out = []
section = ""
server_seen = False
server_port_seen = False
server_addr_seen = False
links_seen = False
public_seen = False
has_listeners = any(l.strip() == "[[server.listeners]]" for l in lines)
listener_buf = []

def flush_listener():
    is_web = any(re.match(r'transport\s*=\s*"web"', l.strip()) for l in listener_buf)
    has_port = any(re.match(r'port\s*=', l.strip()) for l in listener_buf)
    for l in listener_buf:
        st = l.strip()
        if not is_web and re.match(r'ip\s*=', st):
            out.append(f'ip = "{listen_addr}"')
            if not has_port:
                out.append(f"port = {listen_port}")
            continue
        if not is_web and re.match(r'port\s*=', st):
            out.append(f"port = {listen_port}")
            continue
        out.append(l)
    listener_buf.clear()

def flush_section(next_line=None):
    global section, server_port_seen, server_addr_seen, public_seen
    if section == "server.listeners":
        flush_listener()
    if section == "server":
        if not server_port_seen:
            out.append(f"port = {listen_port}")
        if not server_addr_seen and not has_listeners:
            out.append(f'listen_addr_ipv4 = "{listen_addr}"')
    if section == "general.links" and not public_seen:
        out.append(f"public_port = {public_port}")
    if next_line is not None:
        out.append(next_line)

for raw in lines:
    stripped = raw.strip()
    if stripped.startswith("[") and stripped.endswith("]"):
        flush_section(raw)
        section = stripped.strip("[]")
        if section == "server":
            server_seen = True
            server_port_seen = False
            server_addr_seen = False
        elif section == "general.links":
            links_seen = True
            public_seen = False
        continue

    if section == "server.listeners":
        listener_buf.append(raw)
        continue
    if section == "server" and stripped.startswith("port") and "=" in stripped:
        out.append(f"port = {listen_port}")
        server_port_seen = True
        continue
    if section == "server" and stripped.startswith("listen_addr_ipv4") and "=" in stripped:
        out.append(f'listen_addr_ipv4 = "{listen_addr}"')
        server_addr_seen = True
        continue
    if section == "general.links" and stripped.startswith("public_port") and "=" in stripped:
        out.append(f"public_port = {public_port}")
        public_seen = True
        continue
    out.append(raw)

flush_section()
if not links_seen:
    if out and out[-1].strip():
        out.append("")
    out.extend(["[general.links]", f"public_port = {public_port}"])
if not server_seen:
    if out and out[-1].strip():
        out.append("")
    out.extend(["[server]", f"port = {listen_port}", f'listen_addr_ipv4 = "{listen_addr}"'])

path.parent.mkdir(parents=True, exist_ok=True)
fd, tmp_name = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
try:
    os.chmod(tmp_name, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write("\n".join(out).rstrip() + "\n")
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp_name, path)
    os.chmod(path, 0o600)
except Exception:
    try:
        os.unlink(tmp_name)
    except OSError:
        pass
    raise
PY
        return $?
    fi

    # Pure-awk fallback when python3 is absent (minimal OS images)
    local tmp
    [ -f "$cfg_path" ] || return 1
    tmp=$(mktemp "${cfg_path}.XXXXXX") || return 1
    chmod 600 "$tmp" 2>/dev/null || true
    if ! awk -v lp="$listen_port" -v pp="$public_port" -v la="$listen_addr" '
        BEGIN {
            sec = ""; lcnt = 0; has_listeners = 0
            srv_seen = 0; srv_port = 0; srv_addr = 0; lnk_seen = 0; pub_seen = 0
        }
        NR == FNR {
            s = $0; gsub(/^[ \t]+|[ \t]+$/, "", s)
            if (s == "[[server.listeners]]") has_listeners = 1
            next
        }
        function flush_listener(    i, is_web, has_port, st) {
            is_web = 0; has_port = 0
            for (i = 1; i <= lcnt; i++) {
                st = lbuf[i]; gsub(/^[ \t]+|[ \t]+$/, "", st)
                if (st ~ /^transport[ \t]*=[ \t]*"web"/) is_web = 1
                if (st ~ /^port[ \t]*=/) has_port = 1
            }
            for (i = 1; i <= lcnt; i++) {
                st = lbuf[i]; gsub(/^[ \t]+|[ \t]+$/, "", st)
                if (!is_web && st ~ /^ip[ \t]*=/) {
                    print "ip = \"" la "\""
                    if (!has_port) print "port = " lp
                    continue
                }
                if (!is_web && st ~ /^port[ \t]*=/) {
                    print "port = " lp
                    continue
                }
                print lbuf[i]
            }
            lcnt = 0
        }
        function flush_sec(next_line) {
            if (sec == "server.listeners") flush_listener()
            if (sec == "server") {
                if (!srv_port) print "port = " lp
                if (!srv_addr && !has_listeners) print "listen_addr_ipv4 = \"" la "\""
            }
            if (sec == "general.links" && !pub_seen) print "public_port = " pp
            if (next_line != "") print next_line
        }
        {
            st = $0; gsub(/^[ \t]+|[ \t]+$/, "", st)
            if (st ~ /^\[.*\]$/) {
                flush_sec($0)
                sec = st; gsub(/^\[+|\]+$/, "", sec)
                if (sec == "server") { srv_seen = 1; srv_port = 0; srv_addr = 0 }
                else if (sec == "general.links") { lnk_seen = 1; pub_seen = 0 }
                next
            }
            if (sec == "server.listeners") { lbuf[++lcnt] = $0; next }
            if (sec == "server" && st ~ /^port[ \t]*=/) { print "port = " lp; srv_port = 1; next }
            if (sec == "server" && st ~ /^listen_addr_ipv4[ \t]*=/) { print "listen_addr_ipv4 = \"" la "\""; srv_addr = 1; next }
            if (sec == "general.links" && st ~ /^public_port[ \t]*=/) { print "public_port = " pp; pub_seen = 1; next }
            print
        }
        END {
            flush_sec("")
            if (!lnk_seen) { print ""; print "[general.links]"; print "public_port = " pp }
            if (!srv_seen) { print ""; print "[server]"; print "port = " lp; print "listen_addr_ipv4 = \"" la "\"" }
        }
    ' "$cfg_path" "$cfg_path" > "$tmp"; then
        rm -f "$tmp" 2>/dev/null
        return 1
    fi
    sync "$tmp" 2>/dev/null || true
    mv -f "$tmp" "$cfg_path" || { rm -f "$tmp" 2>/dev/null; return 1; }
    chmod 600 "$cfg_path" 2>/dev/null || true
    return 0
}

shared443_is_active() {
    local cfg; cfg="$(_shared443_cfg_path)"
    [ -f "${SHARED443_STREAM_CONF:-/etc/nginx/stream-conf.d/gotelegram-shared443.conf}" ] \
        || [ -f "$cfg" ]
}

shared443_sync_telemt_if_active() {
    shared443_is_active || return 0
    local cfg; cfg="$(_shared443_cfg_path)"
    local listen_port="${SHARED443_TELEMT_PORT:-7443}"
    local public_port="${SHARED443_PUBLIC_PORT:-443}"
    if [ -f "$cfg" ] && command -v jq >/dev/null 2>&1; then
        local t p
        t=$(jq -r '.telemt_target // empty' "$cfg" 2>/dev/null || echo "")
        p=$(jq -r '.public_port // empty' "$cfg" 2>/dev/null || echo "")
        [[ "${t##*:}" =~ ^[0-9]+$ ]] && listen_port="${t##*:}"
        [[ "$p" =~ ^[0-9]+$ ]] && public_port="$p"
    fi
    shared443_rewrite_telemt_bind "$listen_port" "$public_port" "127.0.0.1"
}

_shared443_valid_domain() {
    local d="${1:-}"
    [ -n "$d" ] || return 1
    if type validate_domain >/dev/null 2>&1; then
        validate_domain "$d"
        return $?
    fi
    [[ "$d" =~ ^([a-zA-Z0-9]([a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?\.)+[a-zA-Z]{2,}$ ]]
}

_shared443_valid_port() {
    local p="${1:-}"
    [[ "$p" =~ ^[1-9][0-9]{0,4}$ ]] && [ "$p" -ge 1 ] && [ "$p" -le 65535 ]
}

_shared443_valid_target() {
    local t="${1:-}" host port
    [ -n "$t" ] || return 1
    # Reject whitespace (including CR/LF/tabs) and nginx config metacharacters
    [[ "$t" == *$'\n'* || "$t" == *$'\r'* || "$t" =~ [[:space:]] || "$t" == *';'* || "$t" == *'{'* || "$t" == *'}'* ]] && return 1

    # 1) Bracketed IPv6: [addr]:port
    if [[ "$t" =~ ^\[([0-9A-Fa-f:]+)\]:([1-9][0-9]{0,4})$ ]]; then
        host="${BASH_REMATCH[1]}"
        port="${BASH_REMATCH[2]}"
        [[ "$host" == *:* ]] || return 1
        [[ "$host" == *:::* ]] && return 1
        [[ "$host" == :* && "$host" != ::* ]] && return 1
        [[ "$host" == *: && "$host" != *:: ]] && return 1
        [[ "$host" =~ [0-9A-Fa-f]{5} ]] && return 1
        local _rest="${host#*::}"
        [[ "$host" == *::* && "$_rest" == *::* ]] && return 1
        local _groups=() _g _count=0
        IFS=':' read -r -a _groups <<< "$host"
        for _g in "${_groups[@]}"; do
            [ -n "$_g" ] && _count=$((_count + 1))
        done
        if [[ "$host" == *::* ]]; then
            (( _count <= 7 )) || return 1
        else
            (( _count == 8 )) || return 1
        fi
        _shared443_valid_port "$port"
        return $?
    fi

    # 2) IPv4: a.b.c.d:port (canonical octets 0..255)
    local _o='(25[0-5]|2[0-4][0-9]|1[0-9][0-9]|[1-9]?[0-9])'
    local _re4="^${_o}\\.${_o}\\.${_o}\\.${_o}:([1-9][0-9]{0,4})\$"
    if [[ "$t" =~ $_re4 ]]; then
        port="${BASH_REMATCH[5]}"
        _shared443_valid_port "$port"
        return $?
    fi

    # 3) Hostname: host:port (localhost or valid domain)
    if [[ "$t" =~ ^([^:]+):([1-9][0-9]{0,4})$ ]]; then
        host="${BASH_REMATCH[1]}"
        port="${BASH_REMATCH[2]}"
        _shared443_valid_port "$port" || return 1
        if [ "$host" = "localhost" ]; then
            return 0
        fi
        _shared443_valid_domain "$host"
        return $?
    fi
    return 1
}

shared443_write_stream_config() {
    local domain="$1"
    local xray_domain="${2:-}"
    local xray_target="${3:-}"
    local telemt_target="${4:-127.0.0.1:${SHARED443_TELEMT_PORT}}"

    if ! _shared443_valid_domain "$domain"; then
        log_error "shared-443: некорректный домен: ${domain:-<пусто>}"
        return 1
    fi
    if ! _shared443_valid_port "$SHARED443_PUBLIC_PORT"; then
        log_error "shared-443: некорректный публичный порт: ${SHARED443_PUBLIC_PORT:-<пусто>}"
        return 1
    fi
    if ! _shared443_valid_target "$telemt_target"; then
        log_error "shared-443: некорректный telemt_target: ${telemt_target:-<пусто>}"
        return 1
    fi
    if [ -n "$xray_domain" ] || [ -n "$xray_target" ]; then
        if ! _shared443_valid_domain "$xray_domain"; then
            log_error "shared-443: некорректный xray_domain: ${xray_domain:-<пусто>}"
            return 1
        fi
        if ! _shared443_valid_target "$xray_target"; then
            log_error "shared-443: некорректный xray_target: ${xray_target:-<пусто>}"
            return 1
        fi
    fi

    if type web_front_tune_nginx_limits >/dev/null 2>&1; then
        web_front_tune_nginx_limits || return 1
    fi

    local _bsize=128 _max_len="${#domain}"
    [ "${#xray_domain}" -gt "$_max_len" ] && _max_len="${#xray_domain}"
    [ "$_max_len" -gt 96 ] && _bsize=256
    [ "$_max_len" -gt 200 ] && _bsize=512
    local _bucket_line="" _mb_file="" _mb_rc=0 _ng_main="${NGINX_MAIN_CONF:-/etc/nginx/nginx.conf}"
    if type _web_front_stream_map_bucket_state >/dev/null 2>&1; then
        _mb_file=$(_web_front_stream_map_bucket_state "$_bsize" "$SHARED443_STREAM_CONF") || _mb_rc=$?
        if [ "$_mb_rc" = "1" ]; then
            _bucket_line="map_hash_bucket_size ${_bsize};"$'\n'
        elif [ "$_mb_rc" = "2" ]; then
            if [ "$_mb_file" = "$_ng_main" ] && type _web_front_raise_stream_map_bucket >/dev/null 2>&1; then
                _web_front_raise_stream_map_bucket "$_ng_main" "$_bsize" \
                    || log_warning "shared-443: map_hash_bucket_size в ${_ng_main} меньше ${_bsize}"
            else
                log_warning "shared-443: в ${_mb_file} уже задан map_hash_bucket_size меньше ${_bsize}; дубликат не добавлен"
            fi
        fi
    else
        _bucket_line="map_hash_bucket_size ${_bsize};"$'\n'
    fi

    mkdir -p "$(dirname "$SHARED443_STREAM_CONF")"
    local _tmp_stream
    _tmp_stream=$(mktemp "${SHARED443_STREAM_CONF}.XXXXXX") || return 1
    {
        echo "# goTelegram Pro shared TCP/443 dispatcher"
        echo "# Browser/Telegram for goTelegram domain goes to telemt; telemt masks the site to nginx."
        printf '%s' "$_bucket_line"
        echo "map \$ssl_preread_server_name \$gotelegram_shared443_backend {"
        echo "    hostnames;"
        if [[ -n "$xray_domain" && -n "$xray_target" ]]; then
            echo "    ${xray_domain} ${xray_target};"
        fi
        echo "    default ${telemt_target};"
        echo "}"
        echo ""
        echo "server {"
        echo "    listen 0.0.0.0:${SHARED443_PUBLIC_PORT} backlog=4096 so_keepalive=15s:15s:4;"
        echo "    proxy_pass \$gotelegram_shared443_backend;"
        echo "    ssl_preread on;"
        echo "    proxy_connect_timeout 5s;"
        echo "    proxy_timeout 10m;"
        echo "    proxy_socket_keepalive on;"
        echo "}"
    } > "$_tmp_stream"
    chmod 644 "$_tmp_stream" 2>/dev/null || true
    mv -f "$_tmp_stream" "$SHARED443_STREAM_CONF" || { rm -f "$_tmp_stream"; return 1; }

    local cfg; cfg="$(_shared443_cfg_path)"
    mkdir -p "$(dirname "$cfg")"
    if command -v jq >/dev/null 2>&1; then
        jq -n \
            --arg domain "$domain" \
            --arg telemt "$telemt_target" \
            --arg xdomain "$xray_domain" \
            --arg xtarget "$xray_target" \
            --arg updated "$(date -Iseconds)" \
            --argjson public_port "$SHARED443_PUBLIC_PORT" \
            '{
                enabled: true,
                dispatcher: "nginx-stream",
                public_port: $public_port,
                domain: $domain,
                telemt_target: $telemt,
                site_target: "127.0.0.1:8443",
                xray_routes: (if ($xdomain != "" and $xtarget != "") then [{public: ($xdomain + ":443"), target: $xtarget}] else [] end),
                updated_at: $updated
            }' > "$cfg"
    else
        local _xroutes="[]"
        if [[ -n "$xray_domain" && -n "$xray_target" ]]; then
            _xroutes="[{\"public\":\"${xray_domain}:443\",\"target\":\"${xray_target}\"}]"
        fi
        cat > "$cfg" <<EOF
{"enabled":true,"dispatcher":"nginx-stream","public_port":${SHARED443_PUBLIC_PORT},"domain":"${domain}","telemt_target":"${telemt_target}","site_target":"127.0.0.1:8443","xray_routes":${_xroutes},"updated_at":"$(date -Iseconds)"}
EOF
    fi
    chmod 600 "$cfg" 2>/dev/null || true
}

shared443_enable() {
    local domain="$1"
    local xray_domain="${2:-}"
    local xray_target="${3:-}"
    local telemt_target="127.0.0.1:${SHARED443_TELEMT_PORT}"

    [[ -n "$domain" ]] || domain="$(config_get domain 2>/dev/null || echo "")"
    [[ -n "$domain" ]] || {
        log_error "Не указан домен goTelegram Pro для shared-443"
        return 1
    }

    # WEB уже настроен в telemt (на отдельном имени или на основном домене) —
    # shared-443 с ним несовместим и сломал бы конфиг/443 при следующем переключении.
    if { type web_front_in_core >/dev/null 2>&1 && web_front_in_core; } \
       || { type telemt_web_active >/dev/null 2>&1 && telemt_web_active; } \
       || { type web_configured_in_core >/dev/null 2>&1 && web_configured_in_core; }; then
        log_error "shared-443 несовместим с WEB-прокси — сначала выключите WEB"
        return 1
    fi

    install_nginx || return 1
    shared443_install_stream_module || {
        log_error "nginx stream/ssl_preread недоступен"
        return 1
    }
    SHARED443_LAST_NGINX_BAK=""
    shared443_ensure_nginx_include || return 1
    local _this_ng_bak="$SHARED443_LAST_NGINX_BAK"

    # Снимки конфигов ДО правок: без них после неудачи вернуть 443 наружу нечем.
    local stream_bak="" telemt_bak="" telemt_moved=0 failed=""
    if [ -f "$SHARED443_STREAM_CONF" ]; then
        stream_bak="${SHARED443_STREAM_CONF}.gotelegram.bak"
        cp -p "$SHARED443_STREAM_CONF" "$stream_bak" 2>/dev/null || stream_bak=""
    fi
    if [ -f "${TELEMT_CONFIG:-}" ]; then
        telemt_bak="${TELEMT_CONFIG}.shared443.bak"
        cp -p "$TELEMT_CONFIG" "$telemt_bak" 2>/dev/null || telemt_bak=""
    fi

    # Порядок важен: nginx -t портов не занимает, поэтому проверяем диспетчер
    # ПЕРЕД уводом telemt на loopback — иначе при негодном nginx внешний 443 пуст.
    if ! shared443_write_stream_config "$domain" "$xray_domain" "$xray_target" "$telemt_target"; then
        failed="некорректные параметры shared-443"
    elif ! nginx -t 2>/dev/null; then
        nginx -t
        failed="nginx -t не прошёл"
    elif ! shared443_rewrite_telemt_bind "$SHARED443_TELEMT_PORT" "$SHARED443_PUBLIC_PORT" "127.0.0.1"; then
        failed="не удалось перевести telemt на ${telemt_target}"
    else
        telemt_moved=1
        systemctl restart "$TELEMT_SERVICE" 2>/dev/null || true
        systemctl restart nginx || failed="nginx не запустился на ${SHARED443_PUBLIC_PORT}"
    fi

    if [ -n "$failed" ]; then
        log_error "shared-443: ${failed} — откатываю, telemt остаётся на ${SHARED443_PUBLIC_PORT}"
        # СНАЧАЛА убираем/возвращаем свой stream-конфиг, и только ПОТОМ проверяем nginx -t:
        # иначе битый stream-конфиг ложно валит nginx -t и заставляет откатить живой nginx.conf.
        if [ -n "$stream_bak" ]; then
            mv -f "$stream_bak" "$SHARED443_STREAM_CONF" 2>/dev/null || true
        else
            rm -f "$SHARED443_STREAM_CONF" "$(_shared443_cfg_path)" 2>/dev/null || true
        fi
        # Откатываем nginx.conf ТОЛЬКО из бекапа, созданного ЭТИМ вызовом (никогда из чужих/старых .bak).
        local _main_conf="${NGINX_MAIN_CONF:-/etc/nginx/nginx.conf}"
        if [ -n "$_this_ng_bak" ] && [ -f "$_this_ng_bak" ] && ! nginx -t >/dev/null 2>&1; then
            cp -p "$_this_ng_bak" "$_main_conf" 2>/dev/null \
                && log_warning "shared-443: nginx.conf возвращён из ${_this_ng_bak}"
        fi
        if [ "$telemt_moved" = "1" ]; then
            if [ -n "$telemt_bak" ]; then
                mv -f "$telemt_bak" "$TELEMT_CONFIG" 2>/dev/null || true
            else
                shared443_rewrite_telemt_bind "$SHARED443_PUBLIC_PORT" "$SHARED443_PUBLIC_PORT" "0.0.0.0" || true
            fi
            systemctl restart "$TELEMT_SERVICE" 2>/dev/null || true
        fi
        [ -n "$telemt_bak" ] && rm -f "$telemt_bak" 2>/dev/null
        return 1
    fi

    [ -n "$stream_bak" ] && rm -f "$stream_bak" 2>/dev/null
    [ -n "$telemt_bak" ] && rm -f "$telemt_bak" 2>/dev/null
    log_success "shared-443 включён: 0.0.0.0:${SHARED443_PUBLIC_PORT} -> nginx stream -> telemt ${telemt_target}"
    if [[ -n "$xray_domain" && -n "$xray_target" ]]; then
        log_success "Xray route: ${xray_domain}:443 -> ${xray_target}"
    fi
}

# ── Снятие ────────────────────────────────────────────────────────────────────
# Обратная операция к shared443_enable. Раньше её не существовало вовсе, и
# удаление продукта оставляло stream-конфиг в nginx: тот продолжал держать
# 0.0.0.0:443 и раскидывать по SNI на 127.0.0.1:7443, где после удаления telemt
# уже никто не слушает. Домен Xray, прописанный явной строкой карты, продолжал
# работать — а ВСЁ остальное на 443 (обращение по IP, любое другое имя, любой
# новый сервис, который захотят поставить на этот порт) умирало молча, и причину
# — осиротевший файл — ничто не называло.
#
# $1 = 1 (по умолчанию) вернуть telemt на внешний 443; при удалении продукта
# передаётся 0 — telemt всё равно уходит.
shared443_disable() {
    local restore_telemt="${1:-1}"
    local had=0 cfg; cfg="$(_shared443_cfg_path)"
    [ -f "$SHARED443_STREAM_CONF" ] && had=1
    rm -f "$SHARED443_STREAM_CONF" "$cfg" 2>/dev/null || true

    # Порядок важен: сначала освободить 443 у nginx, и только потом возвращать
    # туда telemt — иначе он не сможет занять уже занятый порт.
    local nginx_released=0
    if [ "$had" = "1" ]; then
        if nginx -t 2>/dev/null; then
            systemctl reload nginx 2>/dev/null || systemctl restart nginx 2>/dev/null || true
            if command -v ss >/dev/null 2>&1; then
                local _wi
                for _wi in 1 2 3 4 5 6 7 8 9 10; do
                    if ! ss -ltnpH "( sport = :${SHARED443_PUBLIC_PORT} )" 2>/dev/null | grep -q nginx; then
                        nginx_released=1
                        break
                    fi
                    [ "$_wi" -lt 10 ] && sleep 0.5
                done
                if [ "$nginx_released" != "1" ]; then
                    log_warning "shared-443: nginx всё ещё держит порт ${SHARED443_PUBLIC_PORT} — telemt не возвращаю, проверьте конфиг nginx вручную"
                fi
            else
                nginx_released=1
            fi
        else
            log_warning "shared-443: nginx -t не прошёл после снятия диспетчера — перезагрузку не делаю, проверьте конфиг вручную"
        fi
    fi

    local _web_front=0
    if type web_front_in_core >/dev/null 2>&1; then
        web_front_in_core && _web_front=1
    elif [ -f "${TELEMT_CONFIG:-}" ] \
         && grep -q '^transport = "web"' "$TELEMT_CONFIG" 2>/dev/null \
         && grep -q '^proxy_protocol = true' "$TELEMT_CONFIG" 2>/dev/null; then
        _web_front=1
    fi

    if [ "$had" = "1" ] && [ "$nginx_released" = "1" ] && [ "$restore_telemt" = "1" ] && [ "$_web_front" = "0" ] && [ -f "${TELEMT_CONFIG:-}" ]; then
        if shared443_rewrite_telemt_bind "$SHARED443_PUBLIC_PORT" "$SHARED443_PUBLIC_PORT" "0.0.0.0"; then
            systemctl restart "${TELEMT_SERVICE:-telemt}" 2>/dev/null || true
        else
            log_warning "shared-443: не удалось вернуть telemt на ${SHARED443_PUBLIC_PORT} — проверьте $TELEMT_CONFIG"
        fi
    fi

    [ "$had" = "1" ] && [ "$nginx_released" = "1" ] && log_success "shared-443 снят: порт ${SHARED443_PUBLIC_PORT} освобождён от диспетчера"
    return 0
}

shared443_detect_direct_conflict() {
    ss -ltnp 2>/dev/null | grep -E '(:|])443[[:space:]]' | grep -Eiv '(nginx|telemt)' || true
}

shared443_status() {
    local cfg; cfg="$(_shared443_cfg_path)"
    echo "shared-443 config: $cfg"
    [ -f "$cfg" ] && cat "$cfg" || echo "not enabled"
    local conflict
    conflict="$(shared443_detect_direct_conflict)"
    if [[ -n "$conflict" ]]; then
        echo ""
        echo "direct 443 listeners that need migration behind dispatcher:"
        echo "$conflict"
    fi
}

export -f _shared443_cfg_path _shared443_valid_domain _shared443_valid_port _shared443_valid_target shared443_is_active shared443_sync_telemt_if_active
export -f shared443_detect_nginx_stream shared443_install_stream_module shared443_ensure_nginx_include
export -f shared443_rewrite_telemt_bind shared443_write_stream_config shared443_enable shared443_disable
export -f shared443_detect_direct_conflict shared443_status
