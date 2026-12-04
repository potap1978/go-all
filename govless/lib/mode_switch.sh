#!/bin/bash
# goVLESS — Copyright (c) 2025-2026 potap1978. All rights reserved.
# Licensed under the goVLESS Source-Available License (see the LICENSE file).
# Redistribution, mirroring, or republishing in any form — whole or partial,
# modified or not — is prohibited without prior written permission.

# ═══════════════════════════════════════════════════════════════════════
# lib/mode_switch.sh — seamless Lite ↔ Pro switching
# ═══════════════════════════════════════════════════════════════════════
#
# Preserves: client UUIDs, emails, subIds, traffic stats (via email match
#            in x-ui.db client_traffics — stats are keyed by email).
# Replaces:  stream_settings (security/transport), remark, fallbacks.
#
# Subscription URLs stay the same (3X-UI generates them from client.subId).
# Bare vless:// links must be re-distributed (the URL format changes).
#
# Public API:
#   switch_mode <lite|pro> [domain] [email]   programmatic
#   switch_mode_interactive                   menu-driven
#
# Depends on: lib/common.sh, lib/xui.sh, lib/xui_api.sh, lib/website.sh
# ═══════════════════════════════════════════════════════════════════════

# ── Extract clients from current port-443 inbound ───────────────────────
mode_switch_extract_clients() {
    if [ ! -f /etc/x-ui/x-ui.db ]; then
        log_error "/etc/x-ui/x-ui.db not found — is 3X-UI installed?"
        return 1
    fi

    python3 <<'PYEOF' || return 1
import sqlite3, sys, json

try:
    conn = sqlite3.connect("/etc/x-ui/x-ui.db")
    conn.execute("PRAGMA busy_timeout = 5000")
    row = conn.execute(
        "SELECT id, settings, stream_settings FROM inbounds WHERE port=443 LIMIT 1"
    ).fetchone()
finally:
    try:
        conn.close()
    except Exception:
        pass

if not row:
    print("ERROR: No inbound on port 443 found in x-ui.db", file=sys.stderr)
    sys.exit(1)
inbound_id, settings_s, stream_s = row

settings = json.loads(settings_s)
stream = json.loads(stream_s)
clients = settings.get("clients", [])
if not clients:
    print("ERROR: no clients in inbound", file=sys.stderr)
    sys.exit(1)

with open('/tmp/govless_clients.json', 'w') as f:
    json.dump(clients, f)

mapping = {c.get("email", c["id"]): c["id"] for c in clients}
with open('/tmp/govless_users_map.json', 'w') as f:
    json.dump(mapping, f)

with open('/tmp/govless_mode_switch_meta.json', 'w') as f:
    json.dump({
        "inbound_id": int(inbound_id),
        "current_transport": stream.get("network", "tcp"),
        "current_security": stream.get("security", ""),
        "current_fp": ((stream.get("realitySettings") or stream.get("tlsSettings") or {}).get("settings") or {}).get("fingerprint", ""),
        "client_count": len(clients),
    }, f)

print(f"Extracted {len(clients)} clients from inbound id={inbound_id} "
      f"(transport={stream.get('network')}, security={stream.get('security')})",
      file=sys.stderr)
PYEOF
}

# ── Delete inbound via 3X-UI API (preserves traffic stats by email) ─────
api_delete_inbound() {
    local inbound_id="$1"
    local cookie_file="${2:-/tmp/govless_cookie.txt}"

    local http_code     # URL and CSRF header on stdin, not in `ps` (stand Н-17)
    http_code=$(_api_cfg "${API_BASE}/panel/api/inbounds/del/${inbound_id}" csrf | curl -sk -K - -w '%{http_code}' \
        -o /tmp/govless_api_resp.json -b "$cookie_file" -X POST \
        -H "Content-Type: application/json" 2>/dev/null)

    if [ "$http_code" != "200" ]; then
        log_error "$(tf ms_del_http "$http_code")"
        return 1
    fi
    local success
    success=$(python3 -c "import json; d=json.load(open('/tmp/govless_api_resp.json')); print(d.get('success', False))" 2>/dev/null || echo "False")
    [ "$success" = "True" ] || { log_error "$(t ms_del_api_false)"; return 1; }
    return 0
}

# ── Emergency rollback snapshot for mode switching ───────────────────────
mode_switch_snapshot_inbound() {
    local inbound_id="$1"
    python3 - "$inbound_id" <<'PYEOF' || return 1
import json
import sqlite3
import sys

inbound_id = int(sys.argv[1])
conn = sqlite3.connect("/etc/x-ui/x-ui.db")
conn.row_factory = sqlite3.Row
conn.execute("PRAGMA busy_timeout = 5000")
try:
    row = conn.execute("SELECT * FROM inbounds WHERE id = ?", (inbound_id,)).fetchone()
    if row is None:
        print(f"ERROR: inbound {inbound_id} not found for rollback snapshot", file=sys.stderr)
        sys.exit(1)
    with open("/tmp/govless_mode_switch_inbound_snapshot.json", "w", encoding="utf-8") as f:
        json.dump(dict(row), f)
finally:
    conn.close()
PYEOF
}

mode_switch_restore_inbound_snapshot() {
    python3 <<'PYEOF' || return 1
import json
import sqlite3

snapshot_path = "/tmp/govless_mode_switch_inbound_snapshot.json"
with open(snapshot_path, "r", encoding="utf-8") as f:
    row = json.load(f)

conn = sqlite3.connect("/etc/x-ui/x-ui.db")
conn.execute("PRAGMA busy_timeout = 5000")
try:
    columns = [r[1] for r in conn.execute("PRAGMA table_info(inbounds)").fetchall()]
    data = {k: row[k] for k in columns if k in row}
    inbound_id = data.get("id")
    port = data.get("port")
    if inbound_id is not None and port is not None:
        conn.execute("DELETE FROM inbounds WHERE port = ? AND id != ?", (port, inbound_id))
    col_sql = ", ".join(data.keys())
    placeholders = ", ".join(["?"] * len(data))
    conn.execute(
        f"INSERT OR REPLACE INTO inbounds ({col_sql}) VALUES ({placeholders})",
        list(data.values()),
    )
    conn.commit()
finally:
    conn.close()
PYEOF
    systemctl reset-failed x-ui 2>/dev/null || true
    systemctl restart x-ui 2>/dev/null || true
}

# ── Restore subscription server settings (so sub URLs survive switch) ───
mode_switch_ensure_sub_server() {
    local mode="${1:-$(config_get mode "" 2>/dev/null || true)}"
    local domain="${2:-$(config_get domain "" 2>/dev/null || true)}"
    # Delegate to configure_sub_server (full setup: random port + random path).
    # Idempotent — preserves existing port/path if already set in config.
    configure_sub_server "$mode" "$domain" 2>/dev/null || {
        # Minimal fallback if helper unavailable
        sqlite3 -init /dev/null -batch /etc/x-ui/x-ui.db \
            "DELETE FROM settings WHERE key='subEnable'; INSERT INTO settings(key, value) VALUES ('subEnable', 'true');" \
            >/dev/null 2>&1 || true
    }
}

# ── Main switch function ────────────────────────────────────────────────
# Usage: switch_mode <lite|pro> [target_domain] [target_email]
switch_mode() {
    local target_mode="$1"
    local target_domain="${2:-}"
    local target_email="${3:-}"

    if [ "$target_mode" != "lite" ] && [ "$target_mode" != "pro" ]; then
        log_error "$(tf ms_bad_target "$target_mode")"
        return 1
    fi

    local current_mode
    current_mode=$(config_get "mode" 2>/dev/null || echo "")

    log_step "$(tf ms_switching "${current_mode:-unknown}" "$target_mode")"

    # ── 1. Load creds + API login ───────────────────────────────────────
    load_credentials || { log_error "$(t ms_creds_fail)"; return 1; }
    setup_api_base
    wait_for_api 30 2>/dev/null || setup_api_base
    api_login_with_retry || { log_error "$(t ms_login_fail)"; return 1; }

    # ── 2. Snapshot current clients ─────────────────────────────────────
    mode_switch_extract_clients || return 1
    local inbound_id current_transport count
    inbound_id=$(python3 -c "import json; print(json.load(open('/tmp/govless_mode_switch_meta.json'))['inbound_id'])")
    current_transport=$(python3 -c "import json; print(json.load(open('/tmp/govless_mode_switch_meta.json'))['current_transport'])")
    count=$(python3 -c "import json; print(json.load(open('/tmp/govless_mode_switch_meta.json'))['client_count'])")
    log_info "$(tf ms_preserving "$count" "$current_transport")"
    mode_switch_snapshot_inbound "$inbound_id" || {
        log_error "$(t ms_snapshot_fail)"
        return 1
    }

    # Preserve the active transport by default. lib/xui.sh initializes
    # XUI_TRANSPORT=tcp, so ${XUI_TRANSPORT:-...} would silently downgrade
    # existing XHTTP/gRPC installs during a mode switch.
    local target_transport="${GOVLESS_SWITCH_TRANSPORT:-$current_transport}"
    [ -z "$target_transport" ] && target_transport="tcp"
    export XUI_TRANSPORT="$target_transport"

    # Preserve the TLS fingerprint across the switch too — same reason as
    # transport: XUI_FP defaults to safari in a fresh process, which would
    # silently downgrade a firefox/randomized install and desync SSH vs bot keys.
    local current_fp
    current_fp=$(python3 -c "import json; print(json.load(open('/tmp/govless_mode_switch_meta.json')).get('current_fp',''))" 2>/dev/null)
    [ -z "$current_fp" ] && current_fp=$(config_get fingerprint safari 2>/dev/null)
    [ -z "$current_fp" ] && current_fp="safari"
    export XUI_FP="$current_fp"

    local server_ip
    server_ip=$(get_server_ip) || { log_error "$(t common_no_ip)"; return 1; }

    # ── 3. Target-specific infrastructure prep ──────────────────────────
    # Snapshot the vhost first: steps below rewrite it, and a failure after that
    # point used to leave the new mode's nginx config with the old inbound
    # ("состояние могло частично измениться" — QA BUG-18).
    local nginx_snapshot=""
    if [ -f "$NGINX_SITE_CONF" ]; then
        nginx_snapshot=$(mktemp) && cp -a "$NGINX_SITE_CONF" "$nginx_snapshot" 2>/dev/null || nginx_snapshot=""
    fi
    local cert_file=""
    local key_file=""

    if [ "$target_mode" = "pro" ]; then
        target_domain="${target_domain:-$(config_get domain 2>/dev/null || true)}"
        target_email="${target_email:-$(config_get email 2>/dev/null || true)}"

        if [ -z "$target_domain" ]; then
            echo -ne "  $(tf ms_enter_domain "${server_ip}") "
            read -r target_domain
            target_domain=$(echo "$target_domain" | tr -d '[:space:]' | tr '[:upper:]' '[:lower:]')
        fi
        if [ -z "$target_email" ]; then
            echo -ne "  $(t ms_enter_email) "
            read -r target_email
            target_email=$(echo "$target_email" | tr -d '[:space:]')
        fi
        if [ -z "$target_domain" ] || ! valid_domain "$target_domain"; then
            log_error "$(tf ms_bad_domain "$target_domain")"
            [ -n "$nginx_snapshot" ] && rm -f "$nginx_snapshot" 2>/dev/null
            return 1
        fi

        # DNS sanity — interactive menu with wait+countdown option
        check_dns "$target_domain" "$server_ip" || {
            dns_wait_or_choose "$target_domain" "$server_ip" || {
                log_info "$(t ms_cancelled)"
                [ -n "$nginx_snapshot" ] && rm -f "$nginx_snapshot" 2>/dev/null
                return 0
            }
        }

        cert_file="/etc/letsencrypt/live/${target_domain}/fullchain.pem"
        key_file="/etc/letsencrypt/live/${target_domain}/privkey.pem"

        if [ ! -f "$cert_file" ]; then
            log_info "$(t ms_cert_obtaining)"
            install_nginx          || { [ -n "$nginx_snapshot" ] && rm -f "$nginx_snapshot" 2>/dev/null; return 1; }
            install_certbot        || { [ -n "$nginx_snapshot" ] && rm -f "$nginx_snapshot" 2>/dev/null; return 1; }
            deploy_stub_site
            if ! obtain_ssl_certificate "$target_domain" "$target_email"; then
                if [ -n "$nginx_snapshot" ] && [ -s "$nginx_snapshot" ]; then
                    cp -a "$nginx_snapshot" "$NGINX_SITE_CONF" 2>/dev/null || true
                    ln -sf "$NGINX_SITE_CONF" "$NGINX_SITE_LINK" 2>/dev/null || true
                    rm -f "$nginx_snapshot"
                    nginx -t >/dev/null 2>&1 && { systemctl reload nginx 2>/dev/null || systemctl restart nginx 2>/dev/null || true; }
                fi
                [ -n "$nginx_snapshot" ] && rm -f "$nginx_snapshot" 2>/dev/null
                return 1
            fi
            generate_nginx_pro_config "$target_domain"
            setup_ssl_auto_renewal
        else
            log_info "$(tf ms_cert_reused "${target_domain}")"
            generate_nginx_pro_config "$target_domain"
            # Web root may be empty after "remove site only" — nginx would 404
            # behind the xray fallback. Put the stub back; the operator can pick
            # a real template right after the switch (or later: govless → 1 → 5).
            [ -f "${WEBSITE_ROOT}/index.html" ] || deploy_stub_site
        fi
        # nginx нужен на :80 чтобы отдавать сайт-фронтенд и ACME;
        # xray займёт :443
        systemctl reload nginx 2>/dev/null || systemctl restart nginx || true

    elif [ "$target_mode" = "lite" ]; then
        # Reality keys: восстановить из config.json или сгенерировать
        REALITY_PRIVATE_KEY="${REALITY_PRIVATE_KEY:-$(config_get reality_private_key 2>/dev/null || true)}"
        REALITY_PUBLIC_KEY="${REALITY_PUBLIC_KEY:-$(config_get reality_public_key 2>/dev/null || true)}"
        export REALITY_PRIVATE_KEY REALITY_PUBLIC_KEY
        if [ -z "$REALITY_PRIVATE_KEY" ] || [ -z "$REALITY_PUBLIC_KEY" ]; then
            log_info "$(t ms_reality_keys_gen)"
            generate_reality_keypair || { [ -n "$nginx_snapshot" ] && rm -f "$nginx_snapshot" 2>/dev/null; return 1; }
            config_set "reality_private_key" "$REALITY_PRIVATE_KEY"
            config_set "reality_public_key"  "$REALITY_PUBLIC_KEY"
        fi
        # nginx можно оставить как есть — не помешает; будет жить на :80 со
        # статикой и ACME, xray всё равно на :443
    fi

    # ── 4. Tear down old inbound ────────────────────────────────────────
    log_info "$(tf ms_delete_inbound "${inbound_id}")"
    api_delete_inbound "$inbound_id" || { [ -n "$nginx_snapshot" ] && rm -f "$nginx_snapshot" 2>/dev/null; return 1; }

    # ── 5. Create new inbound with the SAME clients ─────────────────────
    log_info "$(tf ms_create_inbound "${target_mode}" "${XUI_TRANSPORT}")"
    local create_ok=false
    if [ "$target_mode" = "pro" ]; then
        api_create_tls_inbound "$target_domain" "$cert_file" "$key_file" && create_ok=true
    else
        # config_get ALWAYS exits 0 (it echoes the default), so the old
        # `$(config_get mask_domain || echo google.com)` never fell back and a
        # config without mask_domain (every install that started as Pro) built
        # `dest: ":443"` with empty serverNames. Xray then dialled itself in a
        # loop: +2 MB/s RSS until the kernel OOM-killed it and the VPN died
        # (QA BUG-19, P0). Pass the default properly and validate it.
        local mask_domain
        mask_domain=$(config_get mask_domain "")
        if [ -z "$mask_domain" ] || ! valid_domain "$mask_domain"; then
            mask_domain="$REALITY_FALLBACK_DOMAIN"
            log_warning "$(tf ms_mask_domain_fallback "$mask_domain")"
            config_set "mask_domain" "$mask_domain"
        fi
        api_create_reality_inbound "$mask_domain" && create_ok=true
    fi
    if [ "$create_ok" != "true" ]; then
        log_error "$(t ms_create_fail_rollback)"
        # Roll the vhost back too, otherwise the site keeps serving the new
        # mode's config while xray serves the old inbound (QA BUG-18).
        if [ -n "$nginx_snapshot" ] && [ -s "$nginx_snapshot" ]; then
            cp -a "$nginx_snapshot" "$NGINX_SITE_CONF" 2>/dev/null || true
            rm -f "$nginx_snapshot"
            if nginx -t >/dev/null 2>&1; then
                systemctl reload nginx 2>/dev/null || systemctl restart nginx 2>/dev/null || true
                log_info "$(t ms_nginx_rolled_back)"
            fi
        fi
        if mode_switch_restore_inbound_snapshot; then
            # Agent smoke 2026-05-25: rollback restores DB but xray runtime
            # config can briefly drift until next x-ui restart. Belt-and-
            # braces — explicit restart so the served config matches DB.
            systemctl reset-failed x-ui 2>/dev/null || true
            systemctl restart x-ui 2>/dev/null || log_warning "$(t ms_rollback_restart_fail)"
            sleep 2
            log_warning "$(t ms_rollback_ok)"
        else
            log_error "$(t ms_rollback_fail)"
        fi
        return 1
    fi

    [ -n "$nginx_snapshot" ] && rm -f "$nginx_snapshot" 2>/dev/null
    # Pro -> Lite: replace the Pro nginx vhost (which wired govless-webapp.conf
    # /api/rpc behind Xray's :443 fallback) with the plain Lite stub so /api/rpc
    # is never left exposed over cleartext HTTP :80.
    if [ "$target_mode" = "lite" ] && [ -f "$NGINX_SITE_CONF" ] && command -v nginx >/dev/null 2>&1; then
        generate_nginx_lite_config >/dev/null 2>&1 || true
        nginx -t >/dev/null 2>&1 && { systemctl reload nginx 2>/dev/null || systemctl restart nginx 2>/dev/null || true; }
    fi

    # ── 6. Persist new state + subscription server + panel TLS ──────────
    # Persist mode/domain BEFORE configure_panel_tls so configure_sub_server
    # sees the target mode/domain, and restart x-ui ONCE (with reset-failed so
    # rapid install -> switch -> switch never trips systemd StartLimitBurst).
    config_set "mode" "$target_mode"
    config_set "transport" "$XUI_TRANSPORT"
    config_set "fingerprint" "$XUI_FP"
    local _tls_restarted=false
    if [ "$target_mode" = "pro" ]; then
        config_set "domain" "$target_domain"
        [ -n "$target_email" ] && config_set "email" "$target_email"
        mode_switch_ensure_sub_server "$target_mode" "$target_domain"
        # Re-point the panel at the domain LE cert so it is reachable at
        # https://<domain>:<port> with a valid certificate (was: IP self-signed).
        if configure_panel_tls "${LANG_CODE:-en}" "$server_ip" "$target_domain"; then
            _tls_restarted=true
        else
            log_warning "$(t panel_tls_domain_warn)"
        fi
    else
        mode_switch_ensure_sub_server "$target_mode" ""
        # pro -> lite: reset the panel back to the IP self-signed cert so the
        # shown https://<IP>:<port> URL matches the cert (empty domain arg forces
        # the IP branch); otherwise the panel keeps the domain cert and a browser
        # shows a name-mismatch on the IP URL.
        if configure_panel_tls "${LANG_CODE:-en}" "$server_ip" ""; then
            _tls_restarted=true
        else
            log_warning "$(t panel_tls_ip_warn)"
        fi
    fi
    if ! $_tls_restarted; then
        systemctl reset-failed x-ui 2>/dev/null || true
        systemctl restart x-ui
    fi
    sleep 2
    # Rebuild /root/.govless_credentials so MODE= and the panel URL host
    # (domain for pro, IP for lite) match the new mode.
    if declare -F save_credentials >/dev/null 2>&1; then
        save_credentials 2>/dev/null || true
    elif [ -f /root/.govless_credentials ]; then
        if grep -q '^MODE=' /root/.govless_credentials; then
            sed -i "s/^MODE=.*/MODE=${target_mode}/" /root/.govless_credentials
        else
            echo "MODE=${target_mode}" >> /root/.govless_credentials
        fi
    fi

    # Reconcile Phase-A control-plane units & nginx snippet for the new mode
    # (Lite uses cloudflared + webapp-frontend; Pro uses nginx snippet).
    if declare -F _bot_installed >/dev/null 2>&1 && _bot_installed; then
        if [ "$target_mode" = "pro" ]; then
            systemctl disable --now cloudflared-quick.service cloudflared-url.path tunnel-health.timer webapp-frontend.service >/dev/null 2>&1 || true
        fi
        declare -F bot_install_phasea >/dev/null 2>&1 && bot_install_phasea >/dev/null 2>&1 || true
    else
        systemctl try-restart govlessctl 2>/dev/null || true
    fi

    # ── 9. Regenerate VLESS links file (for showing to the user) ────────
    if [ "$target_mode" = "pro" ]; then
        generate_all_vless_links "pro" "$target_domain" 2>/dev/null || true
    else
        generate_all_vless_links "lite" "$server_ip" "$(config_get mask_domain)" 2>/dev/null || true
    fi

    # Уведомить админов бота (тумблер mode_switched в Mini App). Best-effort:
    # без установленного бота/демона просто ничего не произойдёт.
    if command -v govlessctl >/dev/null 2>&1; then
        govlessctl notify-admins \
            --arg "message=🔁 $(tf ms_notify_switched "$target_mode")" \
            --arg event=mode_switched --arg severity=info >/dev/null 2>&1 || true
    fi

    # ── 10. Summary ─────────────────────────────────────────────────────
    print_header "$(t ms_done_header)"
    log_success "$(tf ms_mode_now "${target_mode}")"
    log_info "$(tf ms_clients_preserved "${count}")"
    log_info "$(t ms_sub_unchanged)"
    log_info "$(t ms_sub_auto_refresh)"
    log_info "$(t ms_bare_links_redistribute)"
    log_info "$(t ms_view_links)"
    return 0
}

# ── Interactive entry point ─────────────────────────────────────────────
switch_mode_interactive() {
    local current_mode
    current_mode=$(config_get "mode" 2>/dev/null || echo "")

    if [ -z "$current_mode" ] || [ "$current_mode" = "null" ]; then
        log_error "$(t ms_unknown_mode)"
        return 1
    fi

    print_header "$(t ms_switch_title)"

    local target
    if [ "$current_mode" = "lite" ]; then
        echo -e "  $(tf ms_now_lite "${CYAN}" "${NC}")"
        echo -e "  $(tf ms_target_pro "${BOLD}" "${NC}")"
        target="pro"
    elif [ "$current_mode" = "pro" ]; then
        echo -e "  $(tf ms_now_pro "${CYAN}" "$(config_get domain)" "${NC}")"
        echo -e "  $(tf ms_target_lite "${BOLD}" "${NC}")"
        target="lite"
    else
        log_error "$(tf ms_unknown_mode_err "${current_mode}")"
        return 1
    fi

    echo ""
    echo -e "  ${DIM}$(t ms_what_happens)${NC}"
    echo -e "  ${DIM}  $(t ms_w_uuid_preserved)${NC}"
    echo -e "  ${DIM}  $(t ms_w_traffic_preserved)${NC}"
    echo -e "  ${DIM}  $(t ms_w_sub_stable)${NC}"
    echo -e "  ${DIM}  $(t ms_w_bare_redistribute)${NC}"
    echo ""

    confirm "$(tf ms_confirm_switch "${target}")" || { log_info "$(t ms_decline)"; return 0; }

    switch_mode "$target" || {
        log_error "$(t ms_switch_failed)"
        log_error "$(t ms_switch_check)"
        return 1
    }

    # Lite → Pro lands on the built-in stub page; offer a real cover-site
    # template right away (the picker used to exist only inside install_pro).
    if [ "$target" = "pro" ] && type site_offer_template_after_switch &>/dev/null; then
        site_offer_template_after_switch
    fi
}
