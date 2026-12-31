#!/bin/bash
# goDNS — Copyright (c) 2026 potap1978. All rights reserved.
#
# Выпуск СВОЕГО сертификата, когда по известным путям ничего не нашлось.
#
# ─────────────────────────────────────────────────────────────────────────
# ГЛАВНЫЙ ИНВАРИАНТ: чужой сертификат не перезаписывается никогда.
#
# Здесь выпускается ТОЛЬКО новый lineage для домена, у которого его ещё нет.
# Если /etc/letsencrypt/live/<домен>/ или renewal/<домен>.conf уже существуют —
# выпуск отменяется, и оператору предлагается взять существующий. Причина:
# повторный `certbot certonly` для занятого домена перепишет renewal-конфиг
# соседа (webroot, плагин, хуки), и его автопродление тихо сломается.
# ─────────────────────────────────────────────────────────────────────────

# ── Пути аддитивных хуков и ACME webroot ────────────────────────────────
: "${GODNS_ACME_WEBROOT:=/var/lib/godns/acme}"
: "${GODNS_NGINX_CONF_D:=/etc/nginx/conf.d}"
: "${GODNS_NGINX_ACME_CONF:=${GODNS_NGINX_CONF_D}/godns-acme.conf}"
: "${GODNS_KASKAD_ACME_WEBROOT:=/var/www/kaskad-acme}"
: "${LE_PRE_HOOK_DIR:=${LE_ROOT:-/etc/letsencrypt}/renewal-hooks/pre}"
: "${LE_POST_HOOK_DIR:=${LE_ROOT:-/etc/letsencrypt}/renewal-hooks/post}"
: "${LE_PRE_HOOK_FILE:=${LE_PRE_HOOK_DIR}/50-godns-fw.sh}"
: "${LE_POST_HOOK_FILE:=${LE_POST_HOOK_DIR}/50-godns-fw.sh}"
: "${GODNS_ACME_UFW_STATE:=/run/godns-acme-ufw.state}"

# ── Есть ли чем выпускать ───────────────────────────────────────────────
certs_have_certbot() { command -v certbot >/dev/null 2>&1; }

certs_install_certbot() {
    if certs_have_certbot; then
        log_dim "$(t issue_certbot_present)"
        return 0
    fi
    # ГРАБЛИ: здесь тоже был молчаливый apt в /dev/null. Установка dnsdist
    # получила индикатор ещё раньше, а установка certbot осталась немой — и
    # оператор снова упёрся в «зависло» ровно на этом шаге. Долгая операция
    # без признаков жизни — всегда баг, в каком бы месте она ни была.
    wait_for_cloud_init
    apt_wait_ready || return 1
    run_with_progress "$(t issue_certbot_updating)" apt_q update || true
    if run_with_progress "$(t issue_certbot_installing)" \
            apt_q install --no-install-recommends certbot; then
        log_success "$(t issue_certbot_ok)"
        return 0
    fi
    log_error "$(t issue_certbot_failed)"
    return 1
}

# ── Предложить домен ────────────────────────────────────────────────────
# Естественный выбор — поддомен соседа: dns.example.com. Так мы не трогаем
# lineage соседа вообще и получаем отдельный сертификат под свой сервис.
certs_suggest_domain() {
    local base="" d=""
    d=$(json_get "$GOVLESS_CONFIG_PATH" domain "") || d=""
    if [ -n "$d" ] && [ "$d" != "null" ]; then base="$d"; fi
    if [ -z "$base" ]; then
        d=$(json_get "$GOTELEGRAM_CONFIG_PATH" domain "") || d=""
        if [ -n "$d" ] && [ "$d" != "null" ]; then base="$d"; fi
    fi
    if [ -z "$base" ] && [ -n "${GOAMNEZIA_CONFIG_PATH:-}" ]; then
        d=$(json_get "$GOAMNEZIA_CONFIG_PATH" domain "") || d=""
        if [ -z "$d" ] || [ "$d" = "null" ]; then
            d=$(json_get "$GOAMNEZIA_CONFIG_PATH" site.domain "") || d=""
        fi
        if [ -n "$d" ] && [ "$d" != "null" ]; then base="$d"; fi
    fi
    if [ -z "$base" ] && declare -F certs_gokaskad_domain >/dev/null 2>&1; then
        d=$(certs_gokaskad_domain) || d=""
        if [ -n "$d" ] && [ "$d" != "null" ]; then base="$d"; fi
    fi
    if [ -z "$base" ] && declare -F certs_gocdn_domain >/dev/null 2>&1; then
        d=$(certs_gocdn_domain) || d=""
        if [ -n "$d" ] && [ "$d" != "null" ]; then base="$d"; fi
    fi
    if [ -n "$base" ]; then
        base="${base#dns.}"
        printf 'dns.%s' "$base"
        return 0
    fi
    printf ''
    return 0
}

# ── Занят ли домен чужим сертификатом ───────────────────────────────────
certs_lineage_exists() {
    local d="$1"
    [ -d "${LE_ROOT}/live/${d}" ] && return 0
    [ -f "${LE_ROOT}/renewal/${d}.conf" ] && return 0
    return 1
}

# Collect newline-separated local non-virtual IPs of family $1 (4 or 6).
_certs_local_host_ips() {
    local fam="${1:-4}" addr_out="" ipmap_dir="" fix_flag="0"
    if declare -F _godns_is_addr_fixture >/dev/null 2>&1 && _godns_is_addr_fixture; then
        fix_flag="1"
    elif [ "${GODNS_IPMAP_ADDR_OUT+set}" = "set" ] || [ "${GODNS_IPMAP_FIXTURE:-}" = "1" ]; then
        fix_flag="1"
    fi
    if [ "${GODNS_IPMAP_ADDR_OUT+set}" = "set" ]; then
        addr_out="$GODNS_IPMAP_ADDR_OUT"
    elif command -v ip >/dev/null 2>&1; then
        addr_out=$(ip -o addr show scope global 2>/dev/null) || addr_out=""
    fi
    [ -n "$addr_out" ] || return 0
    ipmap_dir="$(dirname "$GODNS_IPMAP_PY")"
    GODNS_IPMAP_FIXTURE="$fix_flag" GODNS_IPMAP_ADDR_OUT="$addr_out" PYTHONPATH="$ipmap_dir" python3 - "$fam" <<'PY' 2>/dev/null || true
import ipmap, sys
want_fam = int(sys.argv[1])
ips, _ = ipmap.discover_addresses()
for ent in ips:
    if ent["family"] == want_fam:
        print(ent["ip"])
PY
    return 0
}

_certs_query_dns_a() {
    local d="$1" out=""
    if command -v dig >/dev/null 2>&1; then
        out=$(dig +short +time=3 +tries=2 A "$d" 2>/dev/null | grep -E '^[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+$') || out=""
    fi
    if [ -z "$out" ] && command -v getent >/dev/null 2>&1; then
        out=$(getent ahostsv4 "$d" 2>/dev/null | awk '{print $1}' | grep -E '^[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+$') || out=""
    fi
    if [ -n "$out" ]; then
        printf '%s\n' "$out" | LC_ALL=C sort -u
    fi
    return 0
}

_certs_query_dns_aaaa() {
    local d="$1" out=""
    if command -v dig >/dev/null 2>&1; then
        out=$(dig +short +time=3 +tries=2 AAAA "$d" 2>/dev/null | grep -E '^[0-9A-Fa-f:]+$' | grep ':') || out=""
    elif command -v getent >/dev/null 2>&1; then
        out=$(getent ahostsv6 "$d" 2>/dev/null | awk '{print $1}' | grep -E '^[0-9A-Fa-f:]+$' | grep ':' | grep -vE '^::ffff:') || out=""
    fi
    if [ -n "$out" ]; then
        python3 - "$out" <<'PY' 2>/dev/null || true
import ipaddress, sys
seen = set()
for line in sys.argv[1].splitlines():
    s = line.strip()
    if not s:
        continue
    try:
        ip = ipaddress.IPv6Address(s)
        if ip.ipv4_mapped is not None:
            continue
        n = str(ip)
        if n not in seen:
            seen.add(n)
            print(n)
    except ValueError:
        pass
PY
    fi
    return 0
}

# ── Резолвится ли домен в этот сервер ───────────────────────────────────
# Без этой проверки Let's Encrypt отдаст отказ, а мы сожжём лимит
# «5 неудачных проверок на домен в час».
# Проверяет И A, И AAAA: Let's Encrypt предпочитает AAAA (IPv6) над A (IPv4),
# поэтому чужой/непривязанный AAAA валит HTTP-01 даже при идеальном A!
certs_dns_points_here() {
    local d="$1" want="${2:-}" bind_ip="" cfg_ip6=""
    local a_list="" aaaa_list="" local_v4="" local_v6=""
    local rec="" ok_v4="no" ok_v6="no" p80_owner=""
    GODNS_DNS_SEEN=""
    bind_ip=$(godns_bind_ip) || bind_ip=""
    cfg_ip6=$(godns_bind_ip6) || cfg_ip6=""
    if [ -z "$want" ]; then
        if declare -F godns_public_ip >/dev/null 2>&1; then
            want=$(godns_public_ip) || want=""
        else
            want=$(godns_effective_server_ip) || want=""
        fi
    fi

    a_list=$(_certs_query_dns_a "$d") || a_list=""
    aaaa_list=$(_certs_query_dns_aaaa "$d") || aaaa_list=""

    if [ -z "$a_list" ] && [ -z "$aaaa_list" ]; then
        return 2
    fi

    local_v4=$(_certs_local_host_ips 4) || local_v4=""
    local_v6=$(_certs_local_host_ips 6) || local_v6=""

    # 1. Validate AAAA records first because Let's Encrypt prefers IPv6 over IPv4!
    if [ -n "$aaaa_list" ]; then
        while IFS= read -r rec; do
            [ -n "$rec" ] || continue
            ok_v6="no"
            if [ -n "$want" ] && valid_ip6 "$want" && [ "$rec" = "$want" ]; then
                ok_v6="yes"
            elif [ -n "$cfg_ip6" ] && valid_ip6 "$cfg_ip6" && [ "$rec" = "$cfg_ip6" ]; then
                ok_v6="yes"
            elif [ "$cfg_ip6" != "none" ] && [ -n "$local_v6" ] && grep -qxF "$rec" <<< "$local_v6"; then
                ok_v6="yes"
            fi
            if [ "$ok_v6" != "yes" ]; then
                GODNS_DNS_SEEN="AAAA ${rec}"
                return 1
            fi
            # When bind_ip is a specific IPv4 (and bind_ip6 is unset/none), standalone certbot
            # binds --http-01-address <bind_ip> (IPv4-only!), so AAAA will fail unless nginx
            # webroot is listening on [rec]:80 / [::]:80!
            p80_owner=$(port_owner_on_ip 80 "$rec" 2>/dev/null) || p80_owner=""
            if [ -n "$p80_owner" ]; then
                case "$p80_owner" in
                    *nginx*|*apache*|*httpd*) ;;
                    *)
                        GODNS_DNS_SEEN="AAAA ${rec} (:80 ${p80_owner})"
                        return 1
                        ;;
                esac
            elif [ -n "$bind_ip" ] && [ "$bind_ip" != "none" ] && { [ -z "$cfg_ip6" ] || [ "$cfg_ip6" = "none" ]; }; then
                GODNS_DNS_SEEN="AAAA ${rec} (IPv4-only ${bind_ip})"
                return 1
            fi
        done <<< "$aaaa_list"
    fi

    # 2. IPv6-only deployment (bind_ip="none")
    if [ "$bind_ip" = "none" ]; then
        if [ -n "$aaaa_list" ]; then
            GODNS_DNS_SEEN="${aaaa_list%%$'\n'*}"
            return 0
        fi
        GODNS_DNS_SEEN="${a_list%%$'\n'*}"
        return 1
    fi

    # 3. IPv4 / Dual-stack deployment: require A record(s) pointing to this host.
    if [ -z "$a_list" ]; then
        GODNS_DNS_SEEN="AAAA ${aaaa_list%%$'\n'*} (no A)"
        return 1
    fi

    while IFS= read -r rec; do
        [ -n "$rec" ] || continue
        ok_v4="no"
        if [ -n "$want" ] && [ "$rec" = "$want" ]; then
            ok_v4="yes"
        elif [ -n "$bind_ip" ] && [ "$rec" = "$bind_ip" ]; then
            ok_v4="yes"
        elif [ -z "$bind_ip" ] && [ -n "$local_v4" ] && grep -qxF "$rec" <<< "$local_v4"; then
            ok_v4="yes"
        fi
        if [ "$ok_v4" != "yes" ]; then
            GODNS_DNS_SEEN="$rec"
            return 1
        fi
        GODNS_DNS_SEEN="$rec"
    done <<< "$a_list"
    return 0
}

# Write additive /etc/nginx/conf.d/godns-acme.conf for HTTP-01 challenge when
# nginx holds :80 (including 0.0.0.0:80 alongside a secondary bind_ip IP2)
# and existing neighbour webroots return 403/404. Never touches neighbour
# sites-available/*, conf.d/gocdn-*.conf, or /etc/letsencrypt/renewal/*.conf.
_certs_setup_nginx_acme_dropin() {
    local domain="$1" parent_dir="" conf_dir="" wrote_ok="no"
    local bind_ip="" eff6="" want_v6="yes"
    valid_domain "$domain" || return 1
    if [ "${GODNS_DIR:-/opt/godns}" != "/opt/godns" ] \
       && [ "${GODNS_NGINX_ACME_CONF:-/etc/nginx/conf.d/godns-acme.conf}" = "/etc/nginx/conf.d/godns-acme.conf" ]; then
        return 1
    fi
    command -v nginx >/dev/null 2>&1 || return 1
    bind_ip=$(godns_bind_ip 2>/dev/null) || bind_ip=""
    if declare -F godns_effective_bind_ip6 >/dev/null 2>&1; then
        eff6=$(godns_effective_bind_ip6 2>/dev/null) || eff6=""
    fi
    if [ -n "$bind_ip" ] && [ "$bind_ip" != "none" ] && valid_ip4 "$bind_ip" \
       && { [ -z "$eff6" ] || [ "$eff6" = "none" ]; }; then
        want_v6="no"
    fi

    parent_dir="$(dirname "$GODNS_ACME_WEBROOT")"
    conf_dir="$(dirname "$GODNS_NGINX_ACME_CONF")"
    mkdir -p "${GODNS_ACME_WEBROOT}/.well-known/acme-challenge" "$conf_dir" 2>/dev/null || return 1
    if [ -d "$parent_dir" ] && [ "$parent_dir" != "/" ]; then
        chmod 0755 "$parent_dir" 2>/dev/null || true
    fi
    chmod 0755 "$GODNS_ACME_WEBROOT" \
               "${GODNS_ACME_WEBROOT}/.well-known" \
               "${GODNS_ACME_WEBROOT}/.well-known/acme-challenge" 2>/dev/null || true

    if [ "$want_v6" = "yes" ]; then
        cat > "$GODNS_NGINX_ACME_CONF" <<NGX 2>/dev/null || return 1
# Managed by goDNS pro — additive HTTP-01 ACME challenge vhost.
server {
    listen 80;
    listen [::]:80;
    server_name ${domain};
    location ^~ /.well-known/acme-challenge/ {
        root ${GODNS_ACME_WEBROOT};
        default_type "text/plain";
        allow all;
    }
    location / {
        return 404;
    }
}
NGX
        chmod 0644 "$GODNS_NGINX_ACME_CONF" 2>/dev/null || true
        if nginx -t >/dev/null 2>&1 && systemctl reload nginx >/dev/null 2>&1; then
            wrote_ok="yes"
        fi
    fi

    if [ "$wrote_ok" != "yes" ]; then
        # IPv4-only listen 80 (used on IPv4-only bind_ip or when IPv6 is disabled/unavailable).
        cat > "$GODNS_NGINX_ACME_CONF" <<NGX4 2>/dev/null || { rm -f "$GODNS_NGINX_ACME_CONF" 2>/dev/null || true; return 1; }
# Managed by goDNS pro — additive HTTP-01 ACME challenge vhost.
server {
    listen 80;
    server_name ${domain};
    location ^~ /.well-known/acme-challenge/ {
        root ${GODNS_ACME_WEBROOT};
        default_type "text/plain";
        allow all;
    }
    location / {
        return 404;
    }
}
NGX4
        chmod 0644 "$GODNS_NGINX_ACME_CONF" 2>/dev/null || true
        if nginx -t >/dev/null 2>&1 && systemctl reload nginx >/dev/null 2>&1; then
            wrote_ok="yes"
        fi
    fi

    if [ "$wrote_ok" != "yes" ]; then
        rm -f "$GODNS_NGINX_ACME_CONF" 2>/dev/null || true
        return 1
    fi
    if certs_probe_webroot "$domain" "$GODNS_ACME_WEBROOT"; then
        return 0
    fi
    rm -f "$GODNS_NGINX_ACME_CONF" 2>/dev/null || true
    systemctl reload nginx >/dev/null 2>&1 || true
    return 1
}

_certs_ufw_is_active() {
    local ufw_conf="${GODNS_UFW_CONF:-/etc/ufw/ufw.conf}"
    command -v ufw >/dev/null 2>&1 || return 1
    [ -r "$ufw_conf" ] || return 1
    grep -qE '^[[:space:]]*ENABLED=yes[[:space:]]*$' "$ufw_conf" 2>/dev/null
}

# True (rc 0) if active UFW already allows inbound TCP :80 for target IP ($1, "" = global).
_certs_ufw_port80_already_open() {
    local target_ip="${1:-}" status_out=""
    status_out=$(LC_ALL=C ufw status 2>/dev/null) || status_out=""
    [ -n "$status_out" ] || return 1
    python3 - "$target_ip" "$status_out" <<'PY' >/dev/null 2>&1
import ipaddress, re, sys
target = (sys.argv[1] or "").strip()
raw = sys.argv[2]
want_v6 = False
if target and target not in ("all", "*", "0.0.0.0", "::", "none"):
    try:
        want_v6 = ipaddress.ip_address(target).version == 6
    except ValueError:
        target = ""

for line in raw.splitlines():
    s = line.strip()
    if not s or s.startswith(("Status:", "To", "--")):
        continue
    if "ALLOW" not in s and "LIMIT" not in s:
        continue
    if re.search(r"\b(ALLOW|LIMIT)\s+OUT\b", s):
        continue
    left = re.split(r"\b(?:ALLOW|LIMIT)\b", s, maxsplit=1)[0].strip()
    if "/udp" in left.lower():
        continue
    is_v6_rule = "(v6)" in left.lower()
    left_clean = re.sub(r"\(v6\)", "", left, flags=re.I).strip()
    tokens = left_clean.split()
    if not tokens:
        continue
    if tokens[-1].lower() in ("80", "80/tcp", "http"):
        dest_tokens = tokens[:-1]
    elif len(tokens) >= 2 and tokens[-2] == "80" and tokens[-1].lower() == "tcp":
        dest_tokens = tokens[:-2]
    else:
        continue
    dest = dest_tokens[0] if dest_tokens else "Anywhere"
    if dest.lower() == "anywhere":
        if target:
            if want_v6 and is_v6_rule:
                sys.exit(0)
            if not want_v6 and not is_v6_rule:
                sys.exit(0)
        else:
            if not is_v6_rule:
                sys.exit(0)
    elif target and dest == target:
        sys.exit(0)
sys.exit(1)
PY
}

# Install additive pre/post renewal hooks so standalone certbot renewals pass UFW :80
# and ONLY close :80 if our pre-hook actually opened it (/run/godns-acme-ufw.state).
_certs_install_ufw_renewal_hooks() {
    local domain="$1" fw_ip="" cert_file="" ufw_conf="${GODNS_UFW_CONF:-/etc/ufw/ufw.conf}"
    local pre_tmp="" post_tmp=""
    fw_ip=$(godns_bind_ip) || fw_ip=""
    if [ "$fw_ip" = "none" ]; then
        fw_ip=$(godns_effective_bind_ip6) || fw_ip=""
        [ "$fw_ip" = "::" ] && fw_ip=""
    fi
    cert_file="${LE_ROOT}/live/${domain}/fullchain.pem"

    mkdir -p "$LE_PRE_HOOK_DIR" "$LE_POST_HOOK_DIR" 2>/dev/null || return 1
    chmod 0755 "$LE_PRE_HOOK_DIR" "$LE_POST_HOOK_DIR" 2>/dev/null || true

    pre_tmp="${LE_PRE_HOOK_FILE}.tmp.$$"
    post_tmp="${LE_POST_HOOK_FILE}.tmp.$$"

    cat > "$pre_tmp" <<PRE 2>/dev/null || { rm -f "$pre_tmp" 2>/dev/null || true; return 1; }
#!/bin/sh
# goDNS pro — additive certbot pre-hook for standalone HTTP-01 behind UFW.
set -eu
CERT_FILE='${cert_file}'
UFW_CONF='${ufw_conf}'
STATE_FILE='${GODNS_ACME_UFW_STATE}'
BIND_IP='${fw_ip}'

[ -e "\$CERT_FILE" ] || exit 0
command -v ufw >/dev/null 2>&1 || exit 0
[ -r "\$UFW_CONF" ] && grep -qE '^[[:space:]]*ENABLED=yes[[:space:]]*\$' "\$UFW_CONF" || exit 0

STATUS_OUT=\$(LC_ALL=C ufw status 2>/dev/null || true)
if printf '%s\n' "\$STATUS_OUT" | LC_ALL=C awk -v ip="\$BIND_IP" '
BEGIN { want_v6 = (index(ip, ":") > 0); found = 0 }
/ALLOW|LIMIT/ {
    if (\$0 ~ /(ALLOW|LIMIT)[ \t]+OUT/) next
    left = \$0
    sub(/[ \t]+(ALLOW|LIMIT).*$/, "", left)
    low = tolower(left)
    if (index(low, "/udp") > 0) next
    is_v6 = (index(low, "(v6)") > 0)
    gsub(/\([vV]6\)/, "", left)
    gsub(/^[ \t]+|[ \t]+$/, "", left)
    n = split(left, tok, /[ \t]+/)
    if (n < 1) next
    last = tolower(tok[n])
    if (last == "80" || last == "80/tcp" || last == "http") {
        dest = (n >= 2) ? tok[1] : ""
    } else if (n >= 2 && tok[n - 1] == "80" && last == "tcp") {
        dest = (n >= 3) ? tok[1] : ""
    } else {
        next
    }
    if (dest == "" || tolower(dest) == "anywhere") {
        if (ip != "") {
            if ((want_v6 && is_v6) || (!want_v6 && !is_v6)) { found = 1; exit }
        } else {
            if (!is_v6) { found = 1; exit }
        }
    } else if (ip != "" && tolower(dest) == tolower(ip)) {
        found = 1; exit
    }
}
END { exit(found ? 0 : 1) }
'; then
    exit 0
fi
if [ -n "\$BIND_IP" ]; then
    if ufw allow to "\$BIND_IP" port 80 proto tcp comment "goDNS ACME" >/dev/null 2>&1; then
        umask 077
        printf 'ip:%s\n' "\$BIND_IP" > "\$STATE_FILE"
    fi
else
    if ufw allow 80/tcp comment "goDNS ACME" >/dev/null 2>&1; then
        umask 077
        printf 'global\n' > "\$STATE_FILE"
    fi
fi
exit 0
PRE

    cat > "$post_tmp" <<POST 2>/dev/null || { rm -f "$pre_tmp" "$post_tmp" 2>/dev/null || true; return 1; }
#!/bin/sh
# goDNS pro — additive certbot post-hook closing only what 50-godns-fw pre-hook opened.
set -eu
STATE_FILE='${GODNS_ACME_UFW_STATE}'
[ -f "\$STATE_FILE" ] || exit 0
RULE_SPEC=\$(cat "\$STATE_FILE" 2>/dev/null || true)
rm -f "\$STATE_FILE" 2>/dev/null || true
command -v ufw >/dev/null 2>&1 || exit 0
case "\$RULE_SPEC" in
    ip:?*)
        ufw delete allow to "\${RULE_SPEC#ip:}" port 80 proto tcp >/dev/null 2>&1 || true
        ;;
    global)
        ufw delete allow 80/tcp >/dev/null 2>&1 || true
        ;;
esac
exit 0
POST

    chmod 0755 "$pre_tmp" "$post_tmp" 2>/dev/null || true
    mv -f "$pre_tmp" "$LE_PRE_HOOK_FILE" 2>/dev/null || { rm -f "$pre_tmp" "$post_tmp" 2>/dev/null || true; return 1; }
    mv -f "$post_tmp" "$LE_POST_HOOK_FILE" 2>/dev/null || { rm -f "$post_tmp" 2>/dev/null || true; return 1; }
    chmod 0755 "$LE_PRE_HOOK_FILE" "$LE_POST_HOOK_FILE" 2>/dev/null || true
    return 0
}

# ── Как проходить проверку ACME ─────────────────────────────────────────
# Возвращает через глобальные: ISSUE_METHOD=standalone|webroot,
# ISSUE_WEBROOT=<путь>, ISSUE_PORT80_OWNER=<кто>.
certs_pick_challenge() {
    local domain="$1" bind_ip="" check_ip="" eff6="" cand="" busy_ip="" aaaa=""
    ISSUE_METHOD=""; ISSUE_WEBROOT=""; ISSUE_PORT80_OWNER=""
    bind_ip=$(godns_bind_ip) || bind_ip=""
    if declare -F godns_effective_bind_ip6 >/dev/null 2>&1; then
        eff6=$(godns_effective_bind_ip6) || eff6=""
    fi
    if [ "$bind_ip" = "none" ]; then
        check_ip="${eff6:-::}"
        [ -z "$check_ip" ] && check_ip="::"
    else
        check_ip="$bind_ip"
    fi

    if port_in_use_on_ip 80 "$check_ip"; then
        busy_ip="$check_ip"
    elif [ "$bind_ip" != "none" ] && ! valid_ip6 "$bind_ip" \
         && [ -n "$eff6" ] && [ "$eff6" != "none" ]; then
        # When bound to a concrete IPv4, only treat IPv6 :80 as a blocker if
        # the domain publishes AAAA; otherwise standalone binds IPv4-only
        # --http-01-address <bind_ip> and [::]:80 does not interfere.
        if [ -z "$bind_ip" ]; then
            if port_in_use_on_ip 80 "$eff6"; then
                busy_ip="$eff6"
            fi
        else
            aaaa=$(_certs_query_dns_aaaa "$domain" 2>/dev/null) || aaaa=""
            if [ -n "$aaaa" ] && port_in_use_on_ip 80 "$eff6"; then
                busy_ip="$eff6"
            fi
        fi
    fi

    if [ -z "$busy_ip" ]; then
        ISSUE_METHOD="standalone"
        log_dim "$(t issue_ch_standalone)"
        return 0
    fi

    ISSUE_PORT80_OWNER=$(port_owner_on_ip 80 "$busy_ip") || ISSUE_PORT80_OWNER=""
    log_dim "$(tf issue_ch_port80_busy "${ISSUE_PORT80_OWNER:-$(t ports_unknown_owner)}")"

    # nginx на :80 — не останавливаем его (это сайт соседа), а доставляем
    # проверочный файл через webroot и ПРОВЕРЯЕМ, что он реально отдаётся.
    case "$ISSUE_PORT80_OWNER" in
        *nginx*|*apache*|*httpd*)
            for cand in $(certs_nginx_roots) \
                        "$GODNS_KASKAD_ACME_WEBROOT" \
                        /var/www/certbot /var/www/html /usr/share/nginx/html /var/www; do
                [ -d "$cand" ] || continue
                if certs_probe_webroot "$domain" "$cand"; then
                    ISSUE_METHOD="webroot"; ISSUE_WEBROOT="$cand"
                    log_success "$(tf issue_ch_webroot_ok "$cand")"
                    return 0
                fi
            done
            # Existing webroots failed (e.g. goVLESS Lite 403 or gocdn-ws 404):
            # install additive /etc/nginx/conf.d/godns-acme.conf and verify with probe!
            case "$ISSUE_PORT80_OWNER" in
                *nginx*)
                    if _certs_setup_nginx_acme_dropin "$domain"; then
                        ISSUE_METHOD="webroot"
                        ISSUE_WEBROOT="$GODNS_ACME_WEBROOT"
                        log_success "$(tf issue_ch_webroot_ok "$GODNS_ACME_WEBROOT")"
                        return 0
                    fi
                    ;;
            esac
            log_warning "$(t issue_ch_webroot_failed)"
            ;;
    esac

    # Ничего не вышло: предложить кратко остановить владельца :80 (только интерактивно).
    if [ "${GODNS_NONINTERACTIVE:-0}" != "1" ] && [ -n "$ISSUE_PORT80_OWNER" ]; then
        log_warning "$(tf issue_ch_stop_ask "$ISSUE_PORT80_OWNER")"
        if confirm "$(t issue_ch_stop_confirm)" n; then
            ISSUE_METHOD="standalone-stop"
            return 0
        fi
    fi
    log_error "$(t issue_ch_none)"
    return 1
}

# Корни документов, которые ДЕЙСТВИТЕЛЬНО настроены у работающего nginx.
# Только чтение: `nginx -T` печатает действующую конфигурацию целиком и
# ничего не меняет. Дубликаты убираем, порядок сохраняем — первым идёт то,
# что nginx назвал раньше.
certs_nginx_roots() {
    command -v nginx >/dev/null 2>&1 || return 0
    local dump="" seen=" " r=""
    dump=$(nginx -T 2>/dev/null) || return 0
    [ -n "$dump" ] || return 0
    while IFS= read -r r; do
        [ -n "$r" ] || continue
        case "$r" in /*) ;; *) continue ;; esac
        case "$seen" in *" $r "*) continue ;; esac
        seen="${seen}${r} "
        printf '%s\n' "$r"
    done < <(printf '%s\n' "$dump" \
             | sed -n -E 's/^[[:space:]]*(root|alias)[[:space:]]+([^;]+);.*$/\2/p' \
             | tr -d '"'"'"'"')
    return 0
}

# Кладём файл в webroot и забираем его снаружи по HTTP. Это доказательство,
# а не догадка: ровно тем же путём пойдёт Let's Encrypt.
certs_probe_webroot() {
    local domain="$1" root="$2" bind_ip="" eff6=""
    local dir="${root}/.well-known/acme-challenge"
    local token="" body="" got="" rc=1
    bind_ip=$(godns_bind_ip) || bind_ip=""
    if declare -F godns_effective_bind_ip6 >/dev/null 2>&1; then
        eff6=$(godns_effective_bind_ip6) || eff6=""
    fi
    token="godns-probe-$(random_path 16)"
    body="godns-${token}"

    mkdir -p "$dir" 2>/dev/null || return 1
    printf '%s' "$body" > "${dir}/${token}" 2>/dev/null || return 1
    chmod 644 "${dir}/${token}" 2>/dev/null || true

    if [ -n "$bind_ip" ] && valid_ip4 "$bind_ip"; then
        got=$(curl -fsS --max-time 8 --resolve "${domain}:80:${bind_ip}" \
                  "http://${domain}/.well-known/acme-challenge/${token}" 2>/dev/null) || got=""
    fi
    if [ "$got" != "$body" ] && [ -n "$eff6" ] && [ "$eff6" != "::" ] && valid_ip6 "$eff6"; then
        got=$(curl -fsS --max-time 8 --resolve "${domain}:80:[${eff6}]" \
                  "http://${domain}/.well-known/acme-challenge/${token}" 2>/dev/null) || got=""
    fi
    if [ "$got" != "$body" ]; then
        got=$(curl -fsS --max-time 8 --resolve "${domain}:80:127.0.0.1" \
                  "http://${domain}/.well-known/acme-challenge/${token}" 2>/dev/null) || got=""
    fi
    if [ "$got" != "$body" ]; then
        got=$(curl -fsS --max-time 8 --resolve "${domain}:80:[::1]" \
                  "http://${domain}/.well-known/acme-challenge/${token}" 2>/dev/null) || got=""
    fi
    if [ "$got" != "$body" ]; then
        got=$(curl -fsS --max-time 8 \
                  "http://${domain}/.well-known/acme-challenge/${token}" 2>/dev/null) || got=""
    fi
    [ "$got" = "$body" ] && rc=0

    rm -f "${dir}/${token}" 2>/dev/null || true
    return $rc
}

# ── Сборка аргументов certbot ───────────────────────────────────────────
_certs_certbot_args() {
    local domain="$1" email="$2" bind_ip="" eff6="" aaaa=""
    bind_ip=$(godns_bind_ip) || bind_ip=""
    if declare -F godns_effective_bind_ip6 >/dev/null 2>&1; then
        eff6=$(godns_effective_bind_ip6) || eff6=""
    fi
    CERTBOT_ARGS=(certonly --non-interactive --agree-tos --no-eff-email -d "$domain")
    case "$ISSUE_METHOD" in
        webroot)
            CERTBOT_ARGS+=(--webroot -w "$ISSUE_WEBROOT")
            ;;
        standalone|standalone-stop)
            CERTBOT_ARGS+=(--standalone)
            if [ "$bind_ip" = "none" ]; then
                if [ -n "$eff6" ] && [ "$eff6" != "::" ]; then
                    CERTBOT_ARGS+=(--http-01-address "$eff6")
                fi
            elif [ -n "$bind_ip" ] && valid_ip6 "$bind_ip"; then
                CERTBOT_ARGS+=(--http-01-address "$bind_ip")
            elif [ -n "$bind_ip" ]; then
                if [ -n "$eff6" ] && [ "$eff6" != "none" ]; then
                    aaaa=$(_certs_query_dns_aaaa "$domain") || aaaa=""
                fi
                if [ -n "$aaaa" ]; then
                    # Let's Encrypt prefers AAAA over A; binding IPv4-only --http-01-address
                    # would refuse the IPv6 challenge. Omit --http-01-address when :80 is
                    # globally free so certbot listens dual-stack, else bind IPv6 directly.
                    if ! port_in_use_on_ip 80 ""; then
                        :
                    elif [ -n "$eff6" ] && [ "$eff6" != "::" ] && ! port_in_use_on_ip 80 "$eff6"; then
                        CERTBOT_ARGS+=(--http-01-address "$eff6")
                    else
                        CERTBOT_ARGS+=(--http-01-address "$bind_ip")
                    fi
                else
                    CERTBOT_ARGS+=(--http-01-address "$bind_ip")
                fi
            fi
            ;;
        *) return 1 ;;
    esac
    if [ -n "$email" ]; then
        CERTBOT_ARGS+=(-m "$email")
    else
        CERTBOT_ARGS+=(--register-unsafely-without-email)
    fi
    return 0
}

_certs_close_temp_ufw80() {
    local spec="${GODNS_TEMP_UFW80_OPENED:-}"
    [ -n "$spec" ] || return 0
    GODNS_TEMP_UFW80_OPENED=""
    rm -f "$GODNS_ACME_UFW_STATE" 2>/dev/null || true
    case "$spec" in
        ip:?*) ufw delete allow to "${spec#ip:}" port 80 proto tcp >/dev/null 2>&1 || true ;;
        global) ufw delete allow 80/tcp >/dev/null 2>&1 || true ;;
    esac
    return 0
}

_certs_with_port80_free() {
    # Выполняет "$@", при необходимости открыв UFW :80 (если ещё не открыт)
    # и/или остановив владельца :80, гарантированно возвращая всё на место.
    local svc="" rc=0 bind_ip="" fw_ip="" arg="" next_is_addr="no" saw_certbot="no" saw_http01_addr="no"
    if [ "$ISSUE_METHOD" = "standalone-stop" ]; then
        case "$ISSUE_PORT80_OWNER" in
            *nginx*)  svc="nginx" ;;
            *apache*) svc="apache2" ;;
            *httpd*)  svc="httpd" ;;
        esac
    fi
    if [ "$ISSUE_METHOD" = "standalone" ] || [ "$ISSUE_METHOD" = "standalone-stop" ]; then
        if [ "${1:-}" = "certbot" ]; then
            saw_certbot="yes"
            for arg in "$@"; do
                if [ "$next_is_addr" = "yes" ]; then
                    fw_ip="$arg"
                    saw_http01_addr="yes"
                    next_is_addr="no"
                elif [ "$arg" = "--http-01-address" ]; then
                    next_is_addr="yes"
                fi
            done
        fi
        if [ "$saw_certbot" = "yes" ]; then
            # Dual-stack standalone without --http-01-address binds globally (v4+v6).
            [ "$saw_http01_addr" = "yes" ] || fw_ip=""
        else
            bind_ip=$(godns_bind_ip) || bind_ip=""
            if [ "$bind_ip" = "none" ]; then
                fw_ip=$(godns_effective_bind_ip6) || fw_ip=""
                [ "$fw_ip" = "::" ] && fw_ip=""
            else
                fw_ip="$bind_ip"
            fi
        fi
        if _certs_ufw_is_active && ! _certs_ufw_port80_already_open "$fw_ip"; then
            if [ -n "$fw_ip" ] && valid_ip "$fw_ip"; then
                if ufw allow to "$fw_ip" port 80 proto tcp comment "goDNS ACME" >/dev/null 2>&1; then
                    GODNS_TEMP_UFW80_OPENED="ip:${fw_ip}"
                    printf 'ip:%s\n' "$fw_ip" > "$GODNS_ACME_UFW_STATE" 2>/dev/null || true
                fi
            else
                if ufw allow 80/tcp comment "goDNS ACME" >/dev/null 2>&1; then
                    GODNS_TEMP_UFW80_OPENED="global"
                    printf 'global\n' > "$GODNS_ACME_UFW_STATE" 2>/dev/null || true
                fi
            fi
        fi
    fi
    if [ -n "${GODNS_TEMP_UFW80_OPENED:-}" ]; then
        trap '_certs_close_temp_ufw80' INT TERM
    fi
    if [ -n "$svc" ]; then
        log_info "$(tf issue_stopping "$svc")"
        systemctl stop "$svc" >/dev/null 2>&1 || true
    fi
    "$@" || rc=$?
    if [ -n "$svc" ]; then
        systemctl start "$svc" >/dev/null 2>&1 || log_warning "$(tf issue_restart_failed "$svc")"
    fi
    if [ -n "${GODNS_TEMP_UFW80_OPENED:-}" ]; then
        _certs_close_temp_ufw80
        trap - INT TERM
    fi
    return $rc
}

# Shared issuance pipeline (certbot install -> challenge pick -> dry-run -> issue -> autorenew -> config.json).
_certs_issue_execute() {
    local domain="$1" email="${2:-}" log="" cert="" key="" skip_dry="0"
    certs_install_certbot || return 1
    certs_pick_challenge "$domain" || return 1
    _certs_certbot_args "$domain" "$email" || return 1

    log_step "$(t issue_dryrun)"
    mkdir -p "$GODNS_DIR" 2>/dev/null || true
    log="${GODNS_DIR}/certbot-issue.log"
    if ! : > "$log" 2>/dev/null; then
        log=$(godns_mktemp) || log="/tmp/godns-certbot.log"
    fi
    if ! GODNS_PROGRESS_LOG="$log" run_with_progress "$(t issue_dryrun)" \
            _certs_with_port80_free certbot "${CERTBOT_ARGS[@]}" --dry-run; then
        log_error "$(t issue_dryrun_failed)"
        echo "" >&2
        tail -n 20 "$log" >&2 || true
        echo "" >&2
        log_dim "$(tf issue_log_at "$log")"
        return 1
    fi
    log_success "$(t issue_dryrun_ok)"

    log_step "$(tf issue_issuing "$domain")"
    if ! GODNS_PROGRESS_LOG="$log" run_with_progress "$(tf issue_issuing "$domain")" \
            _certs_with_port80_free certbot "${CERTBOT_ARGS[@]}"; then
        log_error "$(t issue_failed)"
        tail -n 20 "$log" >&2 || true
        log_dim "$(tf issue_log_at "$log")"
        return 1
    fi

    cert="${LE_ROOT}/live/${domain}/fullchain.pem"
    key="${LE_ROOT}/live/${domain}/privkey.pem"
    if [ ! -f "$cert" ] || [ ! -f "$key" ]; then
        log_error "$(tf issue_no_files "$cert")"
        return 1
    fi
    log_success "$(tf issue_ok "$domain")"

    if [ "$ISSUE_METHOD" = "standalone-stop" ]; then
        # The owner of :80 has just been restarted onto :80, so unattended
        # standalone renewal cannot bind :80 without manual hooks — warn honestly
        # instead of running a duplicate dry-run guaranteed to hit EADDRINUSE.
        skip_dry="1"
        log_warning "$(tf issue_renew_broken "${ISSUE_PORT80_OWNER:-:80}")"
        log_dim "$(t issue_renew_broken_why)"
        log_dim "$(t issue_renew_broken_fix)"
    fi

    GODNS_SKIP_RENEW_DRYRUN="$skip_dry" certs_enable_autorenew "$domain" \
        || log_warning "$(t issue_autorenew_warn)"

    config_set domain "$domain"
    config_set cert_path "$cert"
    config_set key_path "$key"
    config_set cert_source "goDNS pro (Let's Encrypt)"
    config_set cert_owned_by_godns "yes"
    config_set cert_mode "domain"
    config_set cert_host ""
    return 0
}

# Non-interactive certificate issuance API (WebUI bridge / automation).
# Never overwrites existing certificate lineages!
certs_issue_noninteractive() {
    local domain="${1:-}" email="${2:-}" ip="" rc=0
    domain=$(printf '%s' "$domain" | tr -d '[:space:]' | tr 'A-Z' 'a-z')
    email=$(printf '%s' "$email" | tr -d '[:space:]')

    if [ -z "$domain" ] || ! valid_domain "$domain"; then
        log_error "$(tf issue_domain_bad "${domain:-?}")"
        return 1
    fi
    if certs_lineage_exists "$domain"; then
        log_error "$(tf issue_lineage_exists "$domain")"
        return 1
    fi
    if [ -n "$email" ] && ! printf '%s' "$email" | grep -qE '^[^@[:space:]]+@[^@[:space:]]+\.[a-zA-Z]{2,}$'; then
        log_warning "$(t issue_email_bad)"
        email=""
    fi

    if declare -F godns_public_ip >/dev/null 2>&1; then
        ip=$(godns_public_ip) || ip=""
    fi
    if [ -z "$ip" ]; then
        ip=$(godns_effective_server_ip) || ip=""
    fi
    if [ -z "$ip" ] && [ "${GODNS_CERT_FORCE_DNS:-0}" != "1" ]; then
        log_error "$(t issue_no_ip)"
        return 1
    fi

    GODNS_DNS_SEEN=""
    rc=0
    certs_dns_points_here "$domain" "$ip" || rc=$?
    if [ "$rc" -ne 0 ] && [ "${GODNS_CERT_FORCE_DNS:-0}" != "1" ]; then
        case "$rc" in
            2) log_error "$(tf issue_dns_none "$domain")" ;;
            *) log_error "$(tf issue_dns_mismatch "$domain" "${GODNS_DNS_SEEN:-?}" "${ip:-?}")" ;;
        esac
        return 1
    fi

    GODNS_NONINTERACTIVE=1 _certs_issue_execute "$domain" "$email"
}

# ── Выпуск ──────────────────────────────────────────────────────────────
certs_issue_interactive() {
    print_header "$(t issue_title)"
    # Вступление зависит от того, ЕСТЬ ли уже сертификат: «по известным
    # путям нет» врёт на машине, где он есть и работает (дашборд двумя
    # строками выше показывает срок). certs_lineage_exists — только чтение.
    #
    # ГРАБЛИ, стоившие всего сценария первичной установки: здесь стояло
    # `certs_lineage_exists "$domain"`, а local domain объявляется на
    # пятнадцать строк НИЖЕ. Под `set -u` это фатальная ошибка раскрытия —
    # её не гасит ни run_action, ни условный контекст: терминал оператора
    # закрывался сразу после заголовка. Ломались все три пути к функции,
    # включая шаг 1 мастера на машине без сертификатов.
    #
    # Берём домен из конфига: на этом экране своего ещё нет, а сравнивать
    # надо именно с уже настроенным.
    local cur_domain="" ip="" suggested="" domain="" rc=0 c="" email="" cert=""
    cur_domain=$(config_get domain "") || cur_domain=""
    if [ -n "$cur_domain" ] && certs_lineage_exists "$cur_domain" 2>/dev/null; then
        echo -e "  ${DIM}$(t issue_intro_have)${NC}"
    else
        echo -e "  ${DIM}$(t issue_intro)${NC}"
    fi
    echo ""

    if declare -F godns_public_ip >/dev/null 2>&1; then
        ip=$(godns_public_ip) || ip=""
    fi
    if [ -z "$ip" ]; then
        ip=$(godns_effective_server_ip) || ip=""
    fi
    if [ -z "$ip" ]; then
        log_error "$(t issue_no_ip)"
        return 1
    fi
    log_dim "$(tf issue_server_ip "$ip")"

    # ── домен ────────────────────────────────────────────────────────────
    suggested=$(certs_suggest_domain) || suggested=""
    while true; do
        if [ -n "$suggested" ]; then
            echo -ne "  $(tf issue_ask_domain_sug "$suggested") " >&2
        else
            echo -ne "  $(t issue_ask_domain) " >&2
        fi
        read -r domain || { echo ""; return 1; }
        domain=$(printf '%s' "$domain" | tr -d '[:space:]' | tr 'A-Z' 'a-z')
        [ -z "$domain" ] && domain="$suggested"
        [ -z "$domain" ] && { log_warning "$(t issue_domain_required)"; continue; }
        if ! valid_domain "$domain"; then
            log_warning "$(tf issue_domain_bad "$domain")"
            continue
        fi
        # Инвариант: занятый домен не трогаем.
        if certs_lineage_exists "$domain"; then
            log_error "$(tf issue_lineage_exists "$domain")"
            log_dim "$(t issue_lineage_hint)"
            confirm "$(t issue_try_other_domain)" y || return 1
            continue
        fi
        break
    done

    # ── DNS ──────────────────────────────────────────────────────────────
    GODNS_DNS_SEEN=""
    rc=0
    while true; do
        rc=0
        certs_dns_points_here "$domain" "$ip" || rc=$?
        case "$rc" in
            0) log_success "$(tf issue_dns_ok "$domain" "${GODNS_DNS_SEEN:-$ip}")"; break ;;
            2) log_warning "$(tf issue_dns_none "$domain")" ;;
            *) log_warning "$(tf issue_dns_mismatch "$domain" "${GODNS_DNS_SEEN:-?}" "$ip")" ;;
        esac
        echo -e "  ${DIM}$(tf issue_dns_hint "$domain" "$ip")${NC}"
        echo ""
        echo -e "  ${CYAN}1)${NC} $(t issue_dns_recheck)"
        echo -e "  ${CYAN}2)${NC} $(t issue_dns_ignore)"
        echo -e "  ${CYAN}0)${NC} $(t issue_dns_abort)"
        c=""
        echo -ne "  ▸ " >&2
        read -r c || { echo ""; return 1; }
        case "$c" in
            1) rc=0; sleep 3; continue ;;
            2) log_warning "$(t issue_dns_ignored)"; break ;;
            *) return 1 ;;
        esac
    done

    # ── почта ────────────────────────────────────────────────────────────
    echo -ne "  $(t issue_ask_email) " >&2
    godns_read_line || { echo "" >&2; return 1; }
    email="$GODNS_REPLY"
    email=$(printf '%s' "$email" | tr -d '[:space:]')
    if [ -n "$email" ] && ! printf '%s' "$email" | grep -qE '^[^@[:space:]]+@[^@[:space:]]+\.[a-zA-Z]{2,}$'; then
        log_warning "$(t issue_email_bad)"
        email=""
    fi
    [ -z "$email" ] && log_dim "$(t issue_email_none)"

    _certs_issue_execute "$domain" "$email" || return 1
    cert="${LE_ROOT}/live/${domain}/fullchain.pem"

    echo ""
    echo -e "  $(t plan_domain):  ${WHITE}${domain}${NC}"
    kv_row "$(t cert_file)" "${DIM}${cert}${NC}"                    14
    kv_row "$(t cert_days)" "${WHITE}$(certs_days_left "$cert")${NC}" 14
    return 0
}

# ── Автопродление ───────────────────────────────────────────────────────
# certbot из пакета сам ставит systemd-таймер. Наша задача — убедиться, что
# он включён, и добавить СВОЙ deploy-хук. Каталог renewal-hooks/deploy чисто
# аддитивный: certbot выполняет все файлы в нём, поэтому хуки goVLESS и
# goTelegram остаются нетронутыми.
certs_enable_autorenew() {
    local domain="$1" ok=1 line="17 3 * * * certbot renew --quiet # goDNS"
    local -a renew_cmd=(certbot renew --dry-run --no-random-sleep-on-renew --cert-name "$domain")
    if command -v timeout >/dev/null 2>&1; then
        renew_cmd=(timeout 180 "${renew_cmd[@]}")
    fi

    # `systemctl list-unit-files X` exits 0 even with "0 unit files listed",
    # so the timer looked present everywhere and a missing certbot.timer was
    # reported as issue_timer_failed. `systemctl cat` fails for an absent unit.
    if systemctl cat certbot.timer >/dev/null 2>&1; then
        systemctl enable --now certbot.timer >/dev/null 2>&1 && ok=0
        if [ "$ok" -eq 0 ]; then
            log_success "$(t issue_timer_ok)"
        else
            log_warning "$(t issue_timer_failed)"
        fi
    else
        log_warning "$(t issue_timer_absent)"
    fi

    if [ "$ok" -ne 0 ] && command -v crontab >/dev/null 2>&1; then
        if ! crontab -l 2>/dev/null | grep -qF "certbot renew"; then
            if { crontab -l 2>/dev/null || true; echo "$line"; } | crontab - 2>/dev/null; then
                log_success "$(t issue_cron_ok)"
                config_set cron_added_by_godns "yes" || true
            fi
        fi
    fi

    certs_install_renewal_hook "$domain" || return 1
    if [ "${ISSUE_METHOD:-}" = "standalone" ]; then
        _certs_install_ufw_renewal_hooks "$domain" || true
    fi

    if [ "${GODNS_SKIP_RENEW_DRYRUN:-0}" != "1" ]; then
        if run_with_progress "$(t issue_renew_check)" "${renew_cmd[@]}"; then
            log_success "$(t issue_renew_dryrun_ok)"
        else
            log_warning "$(t issue_renew_dryrun_warn)"
        fi
    fi
    return 0
}
