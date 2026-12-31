#!/bin/bash
# goVLESS — Copyright (c) 2025-2026 potap1978. All rights reserved.
# Licensed under the goVLESS Source-Available License (see the LICENSE file).
# Redistribution, mirroring, or republishing in any form — whole or partial,
# modified or not — is prohibited without prior written permission.

# goVLESS v3.0.0 — nginx + certbot + SSL + template deployment
# Pro mode: real domain, Let's Encrypt, website template
# Lite mode: stub site on nginx:80 for fallback (optional)

# ── Install nginx ───────────────────────────────────────────────────────
install_nginx() {
    if command -v nginx &>/dev/null; then
        systemctl enable nginx 2>/dev/null || true
        if [ -z "${SPINNER_PID:-}" ]; then
            log_dim "$(t site_nginx_present)"
        fi
        return 0
    fi
    if [ -z "${SPINNER_PID:-}" ]; then
        log_info "$(t site_nginx_installing)"
    fi
    case "$(get_pkg_manager)" in
        apt) apt_update && apt_install nginx || return 1 ;;
        dnf) dnf install -y -q nginx || return 1 ;;
        yum) yum install -y -q nginx || return 1 ;;
    esac
    systemctl enable nginx 2>/dev/null
}

# ── Install certbot ─────────────────────────────────────────────────────
install_certbot() {
    if command -v certbot &>/dev/null; then
        if [ -z "${SPINNER_PID:-}" ]; then
            log_dim "$(t site_certbot_present)"
        fi
        return 0
    fi
    if [ -z "${SPINNER_PID:-}" ]; then
        log_info "$(t site_certbot_installing)"
    fi
    case "$(get_pkg_manager)" in
        apt) apt_update && apt_install certbot python3-certbot-nginx || return 1 ;;
        dnf) dnf install -y -q certbot python3-certbot-nginx || return 1 ;;
        yum) yum install -y -q certbot python3-certbot-nginx || return 1 ;;
    esac
}

# ── Generate nginx config for Pro mode ──────────────────────────────────
# In Pro mode: xray listens on 443 (TLS), fallback → nginx:80 (site)
generate_nginx_pro_config() {
    local domain="$1"

    mkdir -p /etc/nginx/sites-available /etc/nginx/sites-enabled

    cat > "$NGINX_SITE_CONF" << 'EONGINX'
# goVLESS Pro mode — nginx config
# Xray (3X-UI) on port 443 with TLS, fallback to nginx:80

server {
    listen 80;
    listen [::]:80;
    server_name DOMAIN_PLACEHOLDER;

    # Let's Encrypt ACME challenge
    location ^~ /.well-known/acme-challenge/ {
        root /var/www/certbot;
        allow all;
    }

    # Serve the website (fallback from xray)
    root /var/www/html;
    index index.html;

    # Security headers — applied to all responses (VPS-B 13.1 finding)
    add_header Strict-Transport-Security "max-age=31536000; includeSubDomains" always;
    add_header X-Content-Type-Options "nosniff" always;
    add_header X-Frame-Options "DENY" always;
    add_header Referrer-Policy "no-referrer" always;
    add_header Permissions-Policy "interest-cohort=()" always;

    location / {
        try_files $uri $uri/ =404;
    }

    # Cache static files
    location ~* \.(jpg|jpeg|png|gif|ico|css|js|svg|woff|woff2|ttf|eot)$ {
        expires 1y;
        add_header Cache-Control "public, immutable";
        add_header Strict-Transport-Security "max-age=31536000; includeSubDomains" always;
        add_header X-Content-Type-Options "nosniff" always;
    }

    # Hide dotfiles
    location ~ /\. { deny all; }
    location = /robots.txt { allow all; log_not_found off; access_log off; }
    location = /favicon.ico { log_not_found off; access_log off; }

    # Defence in depth for third-party templates: never follow a symlink out of
    # the web root. A user-supplied git template with `passwd.html -> /etc/passwd`
    # (or `link -> /`) served system files and nginx logs over HTTPS (QA BUG-13);
    # the deploy step strips symlinks, this makes nginx refuse them regardless.
    disable_symlinks on from=$document_root;

WEBAPP_INCLUDE_PLACEHOLDER
}
EONGINX
    # Ensure ACME webroot directory always exists with nginx-readable permissions
    # even on cert-reuse or Pro restore paths (TLS-2).
    mkdir -p /var/www/certbot/.well-known/acme-challenge 2>/dev/null || true
    chmod 755 /var/www /var/www/certbot /var/www/certbot/.well-known /var/www/certbot/.well-known/acme-challenge 2>/dev/null || true
    chown -Rh root:www-data /var/www/certbot 2>/dev/null || chown -Rh root:nginx /var/www/certbot 2>/dev/null || true
    # Kernel with ipv6.disable=1: nginx -t stays silent, restart fails on [::]:80 (QA S-16)
    [ -f /proc/net/if_inet6 ] || sed -i '/listen \[::\]:80\b/d' "$NGINX_SITE_CONF"

    local escaped_domain
    escaped_domain=$(printf '%s\n' "$domain" | sed 's/[|&/\]/\\&/g')
    sed -i "s|DOMAIN_PLACEHOLDER|${escaped_domain}|g" "$NGINX_SITE_CONF"

    # Mini App + JSON-RPC snippet. This file is REWRITTEN on every Pro install /
    # reinstall / mode switch, so the include that install_phase_a.sh once wove
    # into it was silently lost — /app/ and /api/rpc answered 404 and the bot's
    # menu button led nowhere until phase-a was re-run (QA BUG-14). Re-add it
    # here whenever the snippet exists.
    # The placeholder line is replaced (never merely deleted by a pattern that
    # might not match): a leftover `WEBAPP_INCLUDE_PLACEHOLDER` is an unknown
    # nginx directive and the whole site would fail to start.
    local webapp_line="    # Mini App snippet not installed (phase-a absent)"
    local _webapp_snip="${GOVLESS_NGINX_SNIPPET:-/etc/nginx/snippets/govless-webapp.conf}"
    [ -f "$_webapp_snip" ] && \
        webapp_line="    include ${_webapp_snip};"
    local _tmp_conf
    _tmp_conf=$(mktemp) || return 1
    if awk -v repl="$webapp_line" '
        $0 == "WEBAPP_INCLUDE_PLACEHOLDER" { print repl; next }
        { print }
    ' "$NGINX_SITE_CONF" > "$_tmp_conf" && [ -s "$_tmp_conf" ]; then
        cat "$_tmp_conf" > "$NGINX_SITE_CONF"
    fi
    rm -f "$_tmp_conf"
    if grep -q '^WEBAPP_INCLUDE_PLACEHOLDER$' "$NGINX_SITE_CONF" 2>/dev/null; then
        log_error "$(t site_nginx_tpl_unresolved)"
        return 1
    fi

    rm -f /etc/nginx/sites-enabled/default 2>/dev/null
    ln -sf "$NGINX_SITE_CONF" "$NGINX_SITE_LINK"

    log_success "$(tf site_nginx_cfg_ok "$domain")"
}

# ── Generate nginx config for Lite mode (stub fallback) ─────────────────
# In Lite mode: xray/Reality on 443, nginx:80 shows a stub site
generate_nginx_lite_config() {
    mkdir -p /etc/nginx/sites-available /etc/nginx/sites-enabled

    cat > "$NGINX_SITE_CONF" << 'EONGINX'
# goVLESS Lite mode — stub site on port 80

server {
    listen 80 default_server;
    listen [::]:80 default_server;
    server_name _;

    root /var/www/html;
    index index.html;

    location / {
        try_files $uri $uri/ =404;
    }

    location ~* \.(jpg|jpeg|png|gif|ico|css|js|svg|woff|woff2|ttf|eot)$ {
        expires 1y;
    }

    location ~ /\. { deny all; }

    # Same symlink hardening as Pro (QA BUG-13)
    disable_symlinks on from=$document_root;
}
EONGINX
    # Kernel with ipv6.disable=1: strip [::]:80 even with default_server (KD-S10)
    [ -f /proc/net/if_inet6 ] || sed -i '/listen \[::\]:80\b/d' "$NGINX_SITE_CONF"

    rm -f /etc/nginx/sites-enabled/default 2>/dev/null
    ln -sf "$NGINX_SITE_CONF" "$NGINX_SITE_LINK"

    log_success "$(t site_nginx_stub_cfg_ok)"
}

# ── Temporary config for ACME challenge ─────────────────────────────────
generate_nginx_temp_config() {
    local domain="$1"

    cat > "$NGINX_SITE_CONF" << 'EONGINX_TEMP'
# goVLESS — temporary config for SSL certificate
server {
    listen 80;
    listen [::]:80;
    server_name DOMAIN_PLACEHOLDER;

    location ^~ /.well-known/acme-challenge/ {
        root /var/www/certbot;
        allow all;
    }

    root /var/www/html;
    index index.html;

    location / {
        try_files $uri $uri/ =404;
    }
}
EONGINX_TEMP
    # Kernel with ipv6.disable=1: nginx -t stays silent, restart fails on [::]:80 (QA S-16)
    [ -f /proc/net/if_inet6 ] || sed -i '/listen \[::\]:80\b/d' "$NGINX_SITE_CONF"

    local escaped_domain
    escaped_domain=$(printf '%s\n' "$domain" | sed 's/[|&/\]/\\&/g')
    sed -i "s|DOMAIN_PLACEHOLDER|${escaped_domain}|g" "$NGINX_SITE_CONF"

    rm -f /etc/nginx/sites-enabled/default 2>/dev/null
    ln -sf "$NGINX_SITE_CONF" "$NGINX_SITE_LINK"

    # /var/www/certbot must be readable by nginx (www-data) but root-owned so
    # www-data cannot plant symlinks/FIFOs (R5-D-01).
    mkdir -p /var/www/certbot/.well-known/acme-challenge
    chmod 755 /var/www /var/www/certbot /var/www/certbot/.well-known /var/www/certbot/.well-known/acme-challenge
    chown -Rh root:www-data /var/www/certbot 2>/dev/null || chown -Rh root:nginx /var/www/certbot 2>/dev/null || true
}

# ── Obtain SSL certificate ──────────────────────────────────────────────
obtain_ssl_certificate() {
    local domain="$1"
    local email="${2:-}"

    # Tech-debt: clean up legacy XUIFAST nginx symlinks before our temp
    # config + nginx -t in Pro path too.
    cleanup_legacy_xuifast_nginx

    if [ -d "/etc/letsencrypt/live/$domain" ]; then
        log_dim "$(tf site_ssl_exists "$domain")"
        _heal_certbot_webroot_renewal "$domain" || true
        return 0
    fi

    log_info "$(tf site_ssl_obtaining "$domain")"

    # Snapshot any pre-existing non-temporary Pro nginx vhost & active state so
    # a failed ACME challenge on 1->1 domain change (domainA -> domainB) restores
    # domainA's live vhost and keeps nginx up instead of taking the site offline (R2-08).
    local _prev_conf_bak="" _prev_had_link=0 _prev_nginx_active=0
    if systemctl is-active --quiet nginx 2>/dev/null; then
        _prev_nginx_active=1
    fi
    if [ -f "$NGINX_SITE_CONF" ] \
       && ! grep -q '^# goVLESS — temporary config for SSL certificate' "$NGINX_SITE_CONF" 2>/dev/null; then
        _prev_conf_bak=$(mktemp "${TMPDIR:-/tmp}/govless_prev_nginx.XXXXXX" 2>/dev/null || echo "")
        if [ -n "$_prev_conf_bak" ]; then
            chmod 600 "$_prev_conf_bak" 2>/dev/null || true
            cp -p "$NGINX_SITE_CONF" "$_prev_conf_bak" 2>/dev/null || cp -f "$NGINX_SITE_CONF" "$_prev_conf_bak" 2>/dev/null || true
        fi
        if [ -L "$NGINX_SITE_LINK" ] || [ -e "$NGINX_SITE_LINK" ]; then
            _prev_had_link=1
        fi
    fi

    _cleanup_temp_acme_nginx() {
        if [ "${KI_ACTIVE:-0}" != 1 ] && [ -f "$NGINX_SITE_CONF" ] \
           && grep -q '^# goVLESS — temporary config for SSL certificate' "$NGINX_SITE_CONF" 2>/dev/null; then
            if [ -n "$_prev_conf_bak" ] && [ -s "$_prev_conf_bak" ]; then
                cp -p "$_prev_conf_bak" "$NGINX_SITE_CONF" 2>/dev/null || cp -f "$_prev_conf_bak" "$NGINX_SITE_CONF" 2>/dev/null || true
                if [ "$_prev_had_link" -eq 1 ]; then
                    ln -sf "$NGINX_SITE_CONF" "$NGINX_SITE_LINK" 2>/dev/null || true
                else
                    rm -f "$NGINX_SITE_LINK" 2>/dev/null || true
                fi
                if [ "$_prev_nginx_active" -eq 1 ]; then
                    systemctl reload nginx 2>/dev/null || systemctl restart nginx 2>/dev/null || systemctl start nginx 2>/dev/null || true
                else
                    systemctl stop nginx 2>/dev/null || true
                fi
            else
                rm -f "$NGINX_SITE_CONF" "$NGINX_SITE_LINK" 2>/dev/null
                local _has_other=0 _cf
                if [ -n "$(ls -A "$(dirname "$NGINX_SITE_LINK")" 2>/dev/null)" ]; then
                    _has_other=1
                elif [ -d "${GOVLESS_NGINX_DIR:-/etc/nginx}/conf.d" ]; then
                    for _cf in "${GOVLESS_NGINX_DIR:-/etc/nginx}/conf.d"/*.conf; do
                        [ -e "$_cf" ] || continue
                        [ "$(basename "$_cf")" = "default.conf" ] && continue
                        _has_other=1
                        break
                    done
                fi
                if [ "$_has_other" -eq 0 ]; then
                    systemctl stop nginx 2>/dev/null || true
                elif [ "$_prev_nginx_active" -eq 1 ]; then
                    systemctl reload nginx 2>/dev/null || systemctl restart nginx 2>/dev/null || true
                else
                    systemctl stop nginx 2>/dev/null || true
                fi
            fi
        fi
        [ -n "$_prev_conf_bak" ] && rm -f "$_prev_conf_bak" 2>/dev/null || true
    }

    # Temp config for ACME
    generate_nginx_temp_config "$domain"
    # S-2: If UFW is already active with default-deny incoming, allow 80/tcp
    # before certbot runs HTTP-01 validation (never enable an inactive ufw).
    if command -v ufw >/dev/null 2>&1; then
        local _ufw_st
        _ufw_st=$(ufw status 2>/dev/null || true)
        if printf '%s\n' "$_ufw_st" | grep -q '^Status: active' \
           && ! printf '%s\n' "$_ufw_st" | grep -qE '^80(/tcp)?[[:space:]]+ALLOW'; then
            ufw allow 80/tcp >/dev/null 2>&1 || true
        fi
    fi
    if ! systemctl restart nginx 2>/dev/null; then
        log_error "$(t site_acme_restart_fail)"
        _cleanup_temp_acme_nginx
        return 1
    fi

    local certbot_args=(
        certonly --webroot
        -w /var/www/certbot
        -d "$domain"
        --non-interactive --agree-tos
    )

    if [ -n "$email" ]; then
        certbot_args+=(--email "$email")
    else
        certbot_args+=(--register-unsafely-without-email)
    fi

    # Wait for nginx to be fully ready
    sleep 2

    # Try certbot with one retry (handles transient nginx timing issues)
    local _rt _cb_log attempt _cb_tmp
    _rt=$(_gv_runtime_dir) || { _cleanup_temp_acme_nginx; return 1; }
    _cb_log="${_rt}/govless_certbot.log"
    for attempt in 1 2; do
        rm -f "$_cb_log" 2>/dev/null || true
        _cb_tmp=$(mktemp "${_rt}/govless_certbot.XXXXXX") || { _cleanup_temp_acme_nginx; return 1; }
        chmod 600 "$_cb_tmp" 2>/dev/null || true
        if certbot "${certbot_args[@]}" >"$_cb_tmp" 2>&1; then
            _gv_atomic_replace "$_cb_tmp" "$_cb_log" || rm -f "$_cb_tmp"
            [ -n "$_prev_conf_bak" ] && rm -f "$_prev_conf_bak" 2>/dev/null || true
            log_success "$(tf site_ssl_ok "$domain")"
            return 0
        fi
        _gv_atomic_replace "$_cb_tmp" "$_cb_log" || rm -f "$_cb_tmp"
        if [ "$attempt" -eq 1 ]; then
            log_warning "$(t site_certbot_retry)"
            sleep 5
            systemctl restart nginx 2>/dev/null || true
            sleep 2
        fi
    done

    log_error "$(t site_ssl_fail)"
    # Show the real certbot failure tail instead of blaming DNS blindly (QA U-04)
    [ -s "$_cb_log" ] && grep -v '^\s*$' "$_cb_log" | tail -n 6 | sed 's/^/    /' >&2
    log_dim "$(tf site_ssl_fail_dns "$domain")"
    log_dim "$(t site_ssl_fail_port)"
    # Clean up our temporary ACME nginx vhost so an aborted fresh Pro install
    # does not leave nginx holding TCP :80 (keyinstall handles its own rollback).
    _cleanup_temp_acme_nginx
    return 1
}

_install_certbot_deploy_hook() {
    # Codex 029 + agent finding: deploy_hook restarts x-ui + reloads nginx
    # after auto-renewal. Without this, xray keeps stale FD pointing at the
    # about-to-expire cert until next x-ui restart.
    local hook_path="${GOVLESS_LE_DIR:-/etc/letsencrypt}/renewal-hooks/deploy/govless-restart.sh"
    mkdir -p "$(dirname "$hook_path")" 2>/dev/null
    cat > "$hook_path" <<'HOOK'
#!/bin/bash
# Auto-installed by goVLESS — reloads services after LE cert renewal.
if systemctl is-active --quiet nginx 2>/dev/null; then
    systemctl reload nginx 2>/dev/null || systemctl restart nginx 2>/dev/null
fi
if systemctl is-active --quiet x-ui 2>/dev/null; then
    systemctl restart x-ui 2>/dev/null
fi
exit 0
HOOK
    chmod +x "$hook_path"
    log_info "$(tf site_hook_installed "$hook_path")"
}

# ── Auto-renewal setup ──────────────────────────────────────────────────
setup_ssl_auto_renewal() {
    _install_certbot_deploy_hook

    local _ufiles=""
    command -v systemctl >/dev/null 2>&1 && _ufiles=$(systemctl list-unit-files certbot.timer 2>/dev/null || true)
    if [ -f /etc/systemd/system/certbot.timer ] \
       || [ -f /lib/systemd/system/certbot.timer ] \
       || [ -f /usr/lib/systemd/system/certbot.timer ] \
       || grep -q 'certbot\.timer' <<<"$_ufiles"; then
        systemctl enable certbot.timer 2>/dev/null || true
        systemctl start certbot.timer 2>/dev/null || true
        log_success "$(t site_renew_timer)"
        return 0
    fi

    local _ct=""
    command -v crontab >/dev/null 2>&1 && _ct=$(crontab -l 2>/dev/null || true)
    if ! grep -q "certbot renew" <<<"$_ct"; then
        (printf '%s\n' "$_ct" | sed '/^$/d'; echo "0 3 * * * certbot renew --quiet --post-hook 'systemctl reload nginx'") | crontab -
        log_success "$(t site_renew_cron)"
    fi
}

# Check whether any neighbor vhost (godns, gotelegram, goamnezia, kaskad) owns $1 (B1-07).
_govless_domain_owned_by_neighbour() {
    local domain="${1:-}"
    [ -n "$domain" ] || return 1
    local ng_dir="${GOVLESS_NGINX_DIR:-/etc/nginx}"
    [ -d "$ng_dir" ] || return 1
    command -v python3 >/dev/null 2>&1 || return 1
    python3 - "$ng_dir" "$domain" <<'PYEOF' 2>/dev/null
import os, re, sys

ng_dir, domain = sys.argv[1], sys.argv[2].strip().lower()
if not domain:
    sys.exit(1)

NEIGH_NAME_RE = re.compile(r"(godns|gotelegram|goamnezia|gokaskad|kaskad)", re.I)
NEIGH_BODY_RE = re.compile(r"\b(godns|gotelegram|goamnezia|gokaskad|kaskad|telemt|dnsdist)\b", re.I)
DOM_RE = re.compile(rf"(?<![A-Za-z0-9.-]){re.escape(domain)}(?![A-Za-z0-9.-])", re.I)

for sub in ("sites-enabled", "sites-available", "conf.d", "stream-conf.d"):
    d = os.path.join(ng_dir, sub)
    if not os.path.isdir(d):
        continue
    try:
        entries = sorted(os.listdir(d))
    except OSError:
        continue
    for fn in entries:
        low = fn.lower()
        if low.startswith("govless"):
            continue
        fp = os.path.join(d, fn)
        if not os.path.isfile(fp):
            continue
        try:
            txt = open(fp, encoding="utf-8", errors="replace").read(262144)
        except OSError:
            continue
        if not DOM_RE.search(txt):
            continue
        if NEIGH_NAME_RE.search(fn) or NEIGH_BODY_RE.search(txt):
            sys.exit(0)
sys.exit(1)
PYEOF
}

# Heal webroot ACME renewal on cert reuse / Pro restore / repair (TLS-2, B1-07):
# - ensures /var/www/certbot/.well-known/acme-challenge exists
# - only mutates /etc/letsencrypt/renewal/${domain}.conf when ${domain} matches
#   goVLESS pro's configured domain and no neighbor vhost (godns, gotelegram,
#   goamnezia, kaskad) owns it, backing up ${domain}.conf.govless.bak first
# - ensures deploy hook + certbot timer/cron are active
_heal_certbot_webroot_renewal() {
    local domain="${1:-}"
    [ -n "$domain" ] || return 0
    local le_dir="${GOVLESS_LE_DIR:-/etc/letsencrypt}"
    local webroot="${GOVLESS_CERTBOT_WEBROOT:-/var/www/certbot}"
    mkdir -p "${webroot}/.well-known/acme-challenge" 2>/dev/null || true
    chmod 755 "$webroot" "${webroot}/.well-known" "${webroot}/.well-known/acme-challenge" 2>/dev/null || true
    chown -Rh root:www-data "$webroot" 2>/dev/null || chown -Rh root:nginx "$webroot" 2>/dev/null || true

    # Ownership guard (B1-07): verify ${domain} belongs to goVLESS pro and not a neighbor.
    local _owned_dom=""
    if [ -f "${GOVLESS_CONFIG:-/opt/govless/config.json}" ]; then
        _owned_dom=$(config_get domain "" 2>/dev/null || true)
    fi
    if [ -z "$_owned_dom" ] && [ "${KI_ACTIVE:-0}" = "1" ] && [ -n "${KI_DOMAIN:-}" ]; then
        _owned_dom="$KI_DOMAIN"
    fi
    if [ -z "$_owned_dom" ] && [ -f "${NGINX_SITE_CONF:-/etc/nginx/sites-available/govless}" ] \
       && grep -q '^# goVLESS Pro mode' "${NGINX_SITE_CONF:-/etc/nginx/sites-available/govless}" 2>/dev/null; then
        _owned_dom=$(sed -nE 's/^[[:space:]]*server_name[[:space:]]+([^;[[:space:]]+).*/\1/p' "${NGINX_SITE_CONF:-/etc/nginx/sites-available/govless}" 2>/dev/null | awk 'NR==1{print; exit}') || _owned_dom=""
    fi
    local _dom_lc _owned_lc
    _dom_lc=$(printf '%s' "$domain" | tr '[:upper:]' '[:lower:]')
    _owned_lc=$(printf '%s' "$_owned_dom" | tr '[:upper:]' '[:lower:]')
    if [ -z "$_owned_lc" ] || [ "$_dom_lc" != "$_owned_lc" ]; then
        return 0
    fi
    if _govless_domain_owned_by_neighbour "$domain"; then
        return 0
    fi

    local rconf="${le_dir}/renewal/${domain}.conf"
    if [ -f "$rconf" ] && [ ! -L "$rconf" ] && command -v python3 >/dev/null 2>&1; then
        python3 - "$rconf" "$domain" "$webroot" <<'PYEOF' 2>/dev/null || true
import os, re, shutil, sys, tempfile
rconf, domain, webroot = sys.argv[1], sys.argv[2], sys.argv[3]
txt = open(rconf, encoding="utf-8", errors="replace").read()
# Refuse to rewrite a renewal file that references a neighbor product's paths/hooks.
if re.search(r'\b(godns|gotelegram|goamnezia|gokaskad|kaskad|telemt|dnsdist)\b', txt, re.I):
    sys.exit(0)
changed = False
if re.search(r'(?m)^\s*authenticator\s*=\s*standalone\s*$', txt):
    txt = re.sub(r'(?m)^(\s*authenticator\s*=\s*)standalone(\s*)$', r'\1webroot\2', txt)
    changed = True
if re.search(r'(?m)^\s*authenticator\s*=\s*webroot\s*$', txt):
    if not re.search(r'(?m)^\s*webroot_path\s*=', txt):
        txt = re.sub(r'(?m)^(\s*authenticator\s*=\s*webroot\s*)$', rf'\1\nwebroot_path = {webroot},', txt, count=1)
        changed = True
    if "[[webroot_map]]" not in txt:
        if not txt.endswith("\n"):
            txt += "\n"
        txt += f"\n[[webroot_map]]\n{domain} = {webroot}\n"
        changed = True
    elif not re.search(rf'(?m)^\s*{re.escape(domain)}\s*=\s*{re.escape(webroot)}\s*$', txt):
        if re.search(rf'(?m)^\s*{re.escape(domain)}\s*=', txt):
            txt = re.sub(rf'(?m)^\s*{re.escape(domain)}\s*=.*$', f"{domain} = {webroot}", txt)
        else:
            txt = txt.replace("[[webroot_map]]", f"[[webroot_map]]\n{domain} = {webroot}", 1)
        changed = True
if changed:
    bak = rconf + ".govless.bak"
    if not os.path.exists(bak):
        shutil.copy2(rconf, bak)
    d = os.path.dirname(rconf) or "."
    st_mode = os.stat(rconf).st_mode & 0o777
    fd, tmp = tempfile.mkstemp(prefix=".rconf.", dir=d)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(txt)
    os.chmod(tmp, st_mode)
    os.replace(tmp, rconf)
PYEOF
    fi
    if command -v certbot >/dev/null 2>&1 || [ -f "$rconf" ] || [ -d "${le_dir}/live/${domain}" ]; then
        setup_ssl_auto_renewal >/dev/null 2>&1 || true
    fi
    return 0
}

# ── Get SSL expiry date ─────────────────────────────────────────────────
get_ssl_expiry() {
    local domain="$1"
    local cert="/etc/letsencrypt/live/$domain/fullchain.pem"
    if [ -f "$cert" ]; then
        openssl x509 -enddate -noout -in "$cert" 2>/dev/null | sed 's/notAfter=//'
    else
        echo "N/A"
    fi
}

# Atomically install staged file $1 onto $2 without following symlinks or
# opening FIFOs (R5-D-01). Uses `mv -Tf` on Linux with `os.replace` fallback
# on BSD/macOS where `mv` lacks `-T`.
_gv_atomic_install_file() {
    local src="$1" dst="$2"
    if mv -Tf "$src" "$dst" 2>/dev/null; then
        return 0
    fi
    if command -v python3 >/dev/null 2>&1; then
        python3 -c 'import os, sys; os.replace(sys.argv[1], sys.argv[2])' "$src" "$dst" 2>/dev/null && return 0
    fi
    if [ -L "$dst" ] || [ -p "$dst" ]; then
        rm -f "$dst" 2>/dev/null || true
    fi
    mv -f "$src" "$dst"
}

# ── Deploy stub site (Lite mode) ───────────────────────────────────────
deploy_stub_site() {
    # R5-D-01: Refuse to follow a symlinked webroot and install stub files via
    # root-owned staging + atomic rename so pre-existing symlinks/FIFOs cannot
    # be written through or hang the installer.
    if [ -L "$WEBSITE_ROOT" ]; then
        log_error "Refusing to deploy stub into symlink webroot: $WEBSITE_ROOT"
        return 1
    fi
    mkdir -p "$WEBSITE_ROOT" || return 1
    if [ -L "$WEBSITE_ROOT" ] || [ ! -d "$WEBSITE_ROOT" ]; then
        log_error "Invalid webroot directory: $WEBSITE_ROOT"
        return 1
    fi

    local _parent _stage
    _parent=$(dirname "$WEBSITE_ROOT")
    _stage=$( (umask 077 && mktemp -d "${_parent}/.govless_stub.XXXXXX" 2>/dev/null) \
           || (umask 077 && mktemp -d "${TMPDIR:-/tmp}/govless_stub.XXXXXX" 2>/dev/null) ) || return 1

    # Ownership marker — used by remove_site_only to know it's safe to rm -rf
    : > "${_stage}/.govless-owned" || { rm -rf "$_stage" 2>/dev/null || true; return 1; }

    cat > "${_stage}/index.html" << 'STUBHTML'
<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Welcome</title>
    <style>
        * { margin: 0; padding: 0; box-sizing: border-box; }
        body { font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif;
               background: #f5f5f5; color: #333; display: flex; justify-content: center;
               align-items: center; min-height: 100vh; }
        .card { background: #fff; border-radius: 12px; box-shadow: 0 2px 20px rgba(0,0,0,0.08);
                padding: 3rem; max-width: 480px; text-align: center; }
        h1 { font-size: 1.8rem; margin-bottom: 0.5rem; color: #1a1a1a; }
        p { color: #666; line-height: 1.6; margin-top: 1rem; }
        .status { display: inline-block; background: #e8f5e9; color: #2e7d32;
                  padding: 0.3rem 1rem; border-radius: 20px; font-size: 0.85rem; margin-top: 1.5rem; }
    </style>
</head>
<body>
    <div class="card">
        <h1>Server is running</h1>
        <p>This server is configured and operating normally.</p>
        <span class="status">● Online</span>
    </div>
</body>
</html>
STUBHTML

    # Template marker so menus/bot can tell "built-in stub" from a real template
    printf '__stub__\n' > "${_stage}/.govless_template_id" || { rm -rf "$_stage" 2>/dev/null || true; return 1; }
    chown root:www-data "${_stage}/.govless-owned" "${_stage}/index.html" "${_stage}/.govless_template_id" 2>/dev/null \
        || chown root:nginx "${_stage}/.govless-owned" "${_stage}/index.html" "${_stage}/.govless_template_id" 2>/dev/null || true
    chmod 644 "${_stage}/.govless-owned" "${_stage}/index.html" "${_stage}/.govless_template_id" 2>/dev/null || true

    if ! _gv_atomic_install_file "${_stage}/.govless-owned" "${WEBSITE_ROOT}/.govless-owned" \
       || ! _gv_atomic_install_file "${_stage}/index.html" "${WEBSITE_ROOT}/index.html" \
       || ! _gv_atomic_install_file "${_stage}/.govless_template_id" "${WEBSITE_ROOT}/.govless_template_id"; then
        rm -rf "$_stage" 2>/dev/null || true
        return 1
    fi
    rm -rf "$_stage" 2>/dev/null || true
    rm -f "$WEBSITE_ROOT/.govless_template_source" 2>/dev/null || true
    chown -Rh root:www-data "$WEBSITE_ROOT" 2>/dev/null || chown -Rh root:nginx "$WEBSITE_ROOT" 2>/dev/null || true
    # dirs 755, files 644 — `chmod -R 755` marked every html/css/js executable (QA B13)
    find "$WEBSITE_ROOT" -type d ! -type l -exec chmod 755 {} + 2>/dev/null || true
    find "$WEBSITE_ROOT" -type f ! -type l -exec chmod 644 {} + 2>/dev/null || true
    log_success "$(t site_stub_deployed)"
}

# Deploy stub cleanly over an existing cover site: backs up existing $WEBSITE_ROOT,
# removes orphaned template assets, and preserves .well-known (R4-L12).
deploy_stub_site_clean() {
    local _stub_tmp=""
    _stub_tmp=$(mktemp -d "${TMPDIR:-/tmp}/govless_stub_clean.XXXXXX" 2>/dev/null) || return 1
    WEBSITE_ROOT="$_stub_tmp" deploy_stub_site >/dev/null 2>&1 || true
    if [ ! -f "$_stub_tmp/index.html" ]; then
        rm -rf "$_stub_tmp" 2>/dev/null || true
        return 1
    fi
    rm -f "$_stub_tmp/.govless-owned" 2>/dev/null || true
    local _rc=0
    deploy_template_to_nginx "$_stub_tmp" "__stub__" || _rc=1
    rm -rf "$_stub_tmp" 2>/dev/null || true
    return $_rc
}

# ── Service files must never reach the web root ────────────────────────
# README/LICENSE/package.json/gulpfile/.github… served from the site give the
# template and its author away (https://domain/Readme.txt → "Template Name …").
# Root and one level below; dotfiles are additionally denied in nginx.
strip_template_service_files() {
    local root="$1"
    [ -d "$root" ] || return 0
    # Symlinks first (QA BUG-13, P1): a third-party template may ship
    # `passwd.html -> /etc/passwd` or `x -> /`, and `cp -a` copies the link
    # itself, so nginx happily served /etc/passwd and its own access.log over
    # HTTPS. A cover site is plain static files — a symlink has no business here.
    local n_links
    n_links=$(find "$root" -type l 2>/dev/null | wc -l | tr -d ' ')
    if [ "${n_links:-0}" -gt 0 ]; then
        find "$root" -type l -delete 2>/dev/null || true
        log_warning "$(tf website_symlinks_removed "$n_links")"
    fi
    local patterns=(README readme Readme LICENSE license License LICENCE CHANGELOG changelog CONTRIBUTING SECURITY CODE_OF_CONDUCT
                    package.json package-lock.json yarn.lock pnpm-lock.yaml composer.json composer.lock
                    gulpfile.js gulpfile.babel.js Gruntfile.js webpack.config.js webpack.mix.js vite.config.js tailwind.config.js postcss.config.js
                    .gitignore .gitattributes .editorconfig .eslintrc .eslintrc.json .prettierrc .stylelintrc .travis.yml .nojekyll .htaccess .DS_Store Thumbs.db)
    local pat
    for pat in "${patterns[@]}"; do
        find "$root" -maxdepth 2 \( -iname "$pat" -o -iname "$pat.*" \) -type f -delete 2>/dev/null || true
    done
    find "$root" -maxdepth 2 -type f -iname '*.md' -delete 2>/dev/null || true
    local dir
    for dir in .git .github .sass-cache node_modules .vscode .idea; do
        rm -rf "${root:?}/$dir" 2>/dev/null || true
    done
}

# ── Deploy template site ───────────────────────────────────────────────
# Backups of the previous site go to $SITE_BACKUP_DIR (/opt/govless/site-backups,
# last $SITE_BACKUP_KEEP kept) so "bring the old site back" works from the menu.
# Sets LAST_SITE_BACKUP to the archive path (empty if no backup was made).
deploy_template_to_nginx() {
    local template_dir="$1"
    local template_id="${2:-}"
    local source_url=""
    LAST_SITE_BACKUP=""

    if [ ! -d "$template_dir" ] || [ ! -f "$template_dir/index.html" ]; then
        log_error "$(tf site_tpl_no_index "$template_dir")"
        return 1
    fi

    [ -z "$template_id" ] && template_id=$(basename "$template_dir")
    [ -f "$template_dir/.custom_git_source" ] && source_url=$(head -1 "$template_dir/.custom_git_source" 2>/dev/null || echo "")
    # Restoring a backup: the archive carries .govless_template_source, keep it
    # (the menu/bot showed "custom from Git: git" after a restore — QA BUG-05).
    [ -z "$source_url" ] && [ -f "$template_dir/.govless_template_source" ] && source_url=$(head -1 "$template_dir/.govless_template_source" 2>/dev/null || echo "")

    # Stage new site in a sibling directory BEFORE touching $WEBSITE_ROOT so a
    # copy/ENOSPC failure never leaves the live cover site destroyed (KD-N8).
    local _parent _base _stage _old_bak
    _parent=$(dirname "$WEBSITE_ROOT")
    _base=$(basename "$WEBSITE_ROOT")
    mkdir -p "$_parent" 2>/dev/null || return 1
    _stage="${_parent}/.${_base}.new.$$"
    _old_bak="${_parent}/.${_base}.old.$$"
    rm -rf "$_stage" "$_old_bak" 2>/dev/null || true
    if ! mkdir -p "$_stage" || ! cp -a "$template_dir/." "$_stage/"; then
        rm -rf "$_stage" 2>/dev/null || true
        log_error "$(t site_apply_failed)"
        return 1
    fi
    rm -f "$_stage/.custom_git_source" "$_stage/.last_error" 2>/dev/null || true
    strip_template_service_files "$_stage"
    echo "$template_id" > "$_stage/.govless_template_id" 2>/dev/null || true
    if [ -n "$source_url" ]; then
        echo "$source_url" > "$_stage/.govless_template_source" 2>/dev/null || true
    else
        rm -f "$_stage/.govless_template_source" 2>/dev/null || true
    fi
    # Preserve existing ACME/verification .well-known tree across atomic site swap (R4-L12).
    if [ ! -L "$WEBSITE_ROOT" ] && [ -d "$WEBSITE_ROOT/.well-known" ] && [ ! -L "$WEBSITE_ROOT/.well-known" ] && [ ! -e "$_stage/.well-known" ]; then
        cp -a "$WEBSITE_ROOT/.well-known" "$_stage/.well-known" 2>/dev/null || true
    fi
    touch "${_stage}/.govless-owned" 2>/dev/null || true
    chown -Rh root:www-data "$_stage" 2>/dev/null || chown -Rh root:nginx "$_stage" 2>/dev/null || true
    # dirs 755, files 644 — `chmod -R 755` marked every html/css/js executable (QA B13)
    find "$_stage" -type d ! -type l -exec chmod 755 {} + 2>/dev/null || true
    find "$_stage" -type f ! -type l -exec chmod 644 {} + 2>/dev/null || true

    # Backup old site (atomic .tgz: write to .tmp, then mv into place so a
    # crash mid-tar never leaves a half-written archive). Skip if the backup
    # filesystem has < 100MB free.
    if [ ! -L "$WEBSITE_ROOT" ] && [ -d "$WEBSITE_ROOT" ] && [ "$(ls -A "$WEBSITE_ROOT" 2>/dev/null)" ]; then
        local backup_dir="${SITE_BACKUP_DIR:-${GOVLESS_DIR:-/opt/govless}/site-backups}"
        mkdir -p "$backup_dir" 2>/dev/null && chmod 700 "$backup_dir" 2>/dev/null
        local _b_ts backup_final backup_tmp _b_idx=1
        _b_ts=$(date +%Y%m%d_%H%M%S)
        backup_final="${backup_dir}/site_${_b_ts}.tgz"
        while [ -e "$backup_final" ]; do
            backup_final="${backup_dir}/site_${_b_ts}_${_b_idx}.tgz"
            _b_idx=$((_b_idx + 1))
        done
        backup_tmp="${backup_final}.tmp.$$"
        # Free space on the backup filesystem, in KB (100MB = 102400 KB).
        local free_kb
        free_kb=$(df -Pk "$backup_dir" 2>/dev/null | awk 'NR==2 {print $4}')
        if [ -n "$free_kb" ] && [ "$free_kb" -lt 102400 ]; then
            log_warning "$(tf site_backup_skip_space "$backup_dir" "$free_kb")"
        elif tar -czf "$backup_tmp" -C "$WEBSITE_ROOT" . 2>/dev/null; then
            mv "$backup_tmp" "$backup_final"
            LAST_SITE_BACKUP="$backup_final"
            log_dim "$(tf site_backup_archived "$backup_final")"
            # Keep only the newest $SITE_BACKUP_KEEP snapshots
            ls -t "$backup_dir"/site_*.tgz 2>/dev/null | tail -n +"$(( ${SITE_BACKUP_KEEP:-5} + 1 ))" | xargs -r rm -f 2>/dev/null || true
        else
            rm -f "$backup_tmp" 2>/dev/null
            log_warning "$(t site_backup_failed_go)"
        fi
    fi

    # Atomic directory swap with rollback if moving staged tree into place fails.
    if [ -e "$WEBSITE_ROOT" ]; then
        if ! mv "$WEBSITE_ROOT" "$_old_bak" 2>/dev/null; then
            rm -rf "$_stage" 2>/dev/null || true
            log_error "$(t site_apply_failed)"
            return 1
        fi
    fi
    if ! mv "$_stage" "$WEBSITE_ROOT" 2>/dev/null; then
        [ -e "$_old_bak" ] && mv "$_old_bak" "$WEBSITE_ROOT" 2>/dev/null || true
        rm -rf "$_stage" 2>/dev/null || true
        log_error "$(t site_apply_failed)"
        return 1
    fi
    rm -rf "$_old_bak" 2>/dev/null || true
    strip_template_service_files "$WEBSITE_ROOT"
    touch "${WEBSITE_ROOT}/.govless-owned" 2>/dev/null || true

    log_success "$(t website_deployed)"
}

# ── Full Pro mode setup ─────────────────────────────────────────────────
setup_pro_website() {
    local domain="$1"
    local template_dir="$2"
    local email="${3:-}"

    log_step "$(t site_pro_setup)"
    if [ ! -d "$template_dir" ] || [ ! -f "$template_dir/index.html" ]; then
        log_error "$(tf site_tpl_no_index "$template_dir")"
        return 1
    fi
    [ -d "$WEBSITE_ROOT" ] || mkdir -p "$WEBSITE_ROOT" 2>/dev/null || true

    # 1. Install nginx
    run_with_spinner "$(t site_nginx_installing)" install_nginx || return 1

    # 2. Install certbot
    run_with_spinner "$(t site_certbot_installing)" install_certbot || return 1

    # 3. Get SSL certificate BEFORE overwriting $WEBSITE_ROOT so a failed ACME
    #    challenge on 1->1 domain change preserves the live cover site (R2-08)
    obtain_ssl_certificate "$domain" "$email" || return 1

    # 4. Deploy template (creates .govless-owned marker)
    deploy_template_to_nginx "$template_dir" || return 1

    # 5. Generate nginx config
    generate_nginx_pro_config "$domain" || return 1

    # 6. Test and restart nginx
    if nginx -t 2>/dev/null; then
        systemctl restart nginx
        log_success "$(t site_nginx_running)"
    else
        log_error "$(t site_nginx_cfg_error)"
        nginx -t
        return 1
    fi

    # 7. Auto-renewal
    setup_ssl_auto_renewal

    log_success "$(tf site_pro_ready "$domain")"
    return 0
}

# ── Full Lite mode nginx setup ──────────────────────────────────────────
# ── Tech-debt cleanup: remove legacy XUIFAST nginx symlinks ────────────
# Codex audit 002 P1 #2 + Codex 012 P1 #3. Pre-launch (zero users) we
# don't do data migration, but stale nginx symlinks would still break
# nginx -t on upgrade hosts. Idempotent: no-op if absent.
cleanup_legacy_xuifast_nginx() {
    # P3 #1 Codex 016: previous version checked only -L (symlink). Some
    # legacy installs may have written a regular file in sites-enabled
    # instead of a symlink — those went uncleaned. Use -e (exists) for
    # both paths, idempotent and safe (no-op if absent).
    if [ -e /etc/nginx/sites-enabled/xuifast ]; then
        log_dim "$(t site_legacy_link_rm)"
        rm -f /etc/nginx/sites-enabled/xuifast
    fi
    if [ -e /etc/nginx/sites-available/xuifast ]; then
        log_dim "$(t site_legacy_cfg_rm)"
        rm -f /etc/nginx/sites-available/xuifast
    fi
}

# Tear down goVLESS's nginx site in interactive Lite mode so TCP :80 stays free.
# Skips key-install nodes (contract v1 K11.1 keeps Lite stub on :80).
teardown_lite_nginx() {
    if [ "${KI_ACTIVE:-0}" = "1" ] \
       || [ -f /etc/govless-keyinstall/state.json ] \
       || [ -f "${KI_STATE:-/var/lib/govless-keyinstall/state.json}" ] \
       || [ -f /var/lib/govless-keyinstall/state.json ]; then
        # K-1: On key-install nodes transitioning Pro -> Lite, never leave a Pro
        # vhost (with govless-webapp.conf / acme-challenge) exposed on TCP :80 —
        # replace it with the clean Lite stub while preserving contract K11.1.
        if [ -f "$NGINX_SITE_CONF" ] \
           && grep -qE 'govless-webapp\.conf|/\.well-known/acme-challenge/|goVLESS Pro mode' "$NGINX_SITE_CONF" 2>/dev/null; then
            generate_nginx_lite_config >/dev/null 2>&1 || true
            deploy_stub_site >/dev/null 2>&1 || true
            if nginx -t >/dev/null 2>&1; then
                if [ "${GOVLESS_DEFER_XUI_RESTART:-0}" = "1" ] && systemctl is-active --quiet nginx 2>/dev/null; then
                    systemctl reload nginx >/dev/null 2>&1 || true
                else
                    systemctl reload nginx >/dev/null 2>&1 || systemctl restart nginx >/dev/null 2>&1 || true
                fi
            fi
        fi
        return 0
    fi

    [ -z "${GOVLESS_NGINX_SITES_ENABLED:-}" ] && cleanup_legacy_xuifast_nginx 2>/dev/null || true
    rm -f "$NGINX_SITE_LINK" "$NGINX_SITE_CONF" \
          "${GOVLESS_LE_DIR:-/etc/letsencrypt}/renewal-hooks/deploy/govless-restart.sh" 2>/dev/null || true

    if ! command -v nginx >/dev/null 2>&1 \
       && ! systemctl is-active --quiet nginx 2>/dev/null \
       && ! systemctl is-enabled --quiet nginx 2>/dev/null; then
        return 0
    fi

    local _sites_enabled="${GOVLESS_NGINX_SITES_ENABLED:-/etc/nginx/sites-enabled}"
    local _conf_d="${GOVLESS_NGINX_CONF_D:-/etc/nginx/conf.d}"
    local has_other_sites=false _f
    if [ -d "$_sites_enabled" ] && [ -n "$(ls -A "$_sites_enabled" 2>/dev/null)" ]; then
        has_other_sites=true
    fi
    if ! $has_other_sites && [ -d "$_conf_d" ]; then
        for _f in "$_conf_d"/*.conf; do
            [ -e "$_f" ] || continue
            [ "$(basename "$_f")" = "default.conf" ] && continue
            has_other_sites=true
            break
        done
    fi

    if ! $has_other_sites; then
        if [ "${GOVLESS_DEFER_XUI_RESTART:-0}" = "1" ] && systemctl is-active --quiet nginx 2>/dev/null; then
            # R5-REV-04: Pro Mini App Pro->Lite restore defers stopping nginx until
            # govlessctl flushes HTTP 200 over the active nginx reverse proxy.
            systemctl disable nginx >/dev/null 2>&1 || true
        else
            systemctl stop nginx >/dev/null 2>&1 || true
            systemctl disable nginx >/dev/null 2>&1 || true
        fi
    elif systemctl is-active --quiet nginx 2>/dev/null; then
        if [ "${GOVLESS_DEFER_XUI_RESTART:-0}" = "1" ]; then
            nginx -t >/dev/null 2>&1 && { systemctl reload nginx >/dev/null 2>&1 || true; }
        else
            nginx -t >/dev/null 2>&1 && { systemctl reload nginx >/dev/null 2>&1 || systemctl restart nginx >/dev/null 2>&1 || true; }
        fi
    fi
    return 0
}

setup_lite_nginx() {
    log_step "$(t site_stub_setup)"

    run_with_spinner "$(t site_nginx_installing)" install_nginx || return 1

    # Tech-debt: clean up legacy XUIFAST nginx symlinks before our nginx -t
    cleanup_legacy_xuifast_nginx

    deploy_stub_site
    generate_nginx_lite_config

    if nginx -t 2>/dev/null; then
        systemctl restart nginx
        log_success "$(t site_stub_running)"
    else
        log_error "$(t site_nginx_cfg_error)"
        return 1
    fi
    return 0
}

# ── nginx management ───────────────────────────────────────────────────
nginx_status() {
    if systemctl is-active --quiet nginx 2>/dev/null; then
        echo "running"
    else
        echo "stopped"
    fi
}

restart_nginx() {
    if nginx -t 2>/dev/null; then
        systemctl restart nginx 2>/dev/null
        log_success "$(t site_nginx_restarted)"
    else
        log_error "$(t site_nginx_cfg_error)"
        nginx -t
        return 1
    fi
}

# ── Remove Pro mode ────────────────────────────────────────────────────
remove_pro_mode() {
    log_info "$(t site_pro_removing)"
    rm -f "$NGINX_SITE_CONF" "$NGINX_SITE_LINK"
    rm -rf "$WEBSITE_ROOT"
    systemctl restart nginx 2>/dev/null
    log_success "$(t site_pro_removed)"
}
