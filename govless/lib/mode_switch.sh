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

# ── Extract clients from current active VLESS inbound ───────────────────
mode_switch_extract_clients() {
    local db="${XUI_DB:-/etc/x-ui/x-ui.db}"
    if [ ! -f "$db" ]; then
        log_error "$db not found — is 3X-UI installed?"
        return 1
    fi
    local _rt
    _rt=$(_gv_runtime_dir) || return 1

    python3 - "$db" "$_rt" <<'PYEOF' || return 1
import json, os, sqlite3, sys, tempfile

rt_dir = sys.argv[2]

def _atomic_write_json(path, obj):
    fd, tmp = tempfile.mkstemp(prefix=".govless_ms_", dir=rt_dir)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(obj, f)
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise

try:
    conn = sqlite3.connect(sys.argv[1])
    conn.execute("PRAGMA busy_timeout = 5000")
    cols = {r[1] for r in conn.execute("PRAGMA table_info(inbounds)").fetchall()}
    listen_col = "listen" if "listen" in cols else "''"
    if "protocol" in cols:
        rows = conn.execute(
            f"SELECT id, settings, stream_settings, port, protocol, {listen_col} FROM inbounds WHERE enable=1 ORDER BY id DESC"
        ).fetchall()
    else:
        rows = [(*r[:4], "vless", r[4]) for r in conn.execute(
            f"SELECT id, settings, stream_settings, port, {listen_col} FROM inbounds WHERE enable=1 ORDER BY id DESC"
        ).fetchall()]
finally:
    try:
        conn.close()
    except Exception:
        pass

vless_rows = [r for r in rows if str(r[4] or "vless").strip().lower() == "vless"]
row = next((r for r in vless_rows if int(r[3] or 443) == 443), None)
if row is None and len(vless_rows) == 1:
    row = vless_rows[0]

if not row:
    print("ERROR: No active VLESS inbound found in x-ui.db", file=sys.stderr)
    sys.exit(1)
inbound_id, settings_s, stream_s = row[0], row[1], row[2]
inb_port = int(row[3] or 443)
if not (1 <= inb_port <= 65535):
    inb_port = 443
inb_listen = str(row[5] or "")

settings = json.loads(settings_s)
stream = json.loads(stream_s)
clients = settings.get("clients", [])
if not clients:
    print("ERROR: no clients in inbound", file=sys.stderr)
    sys.exit(1)

_atomic_write_json(os.path.join(rt_dir, 'govless_clients.json'), clients)

mapping = {c.get("email", c["id"]): c["id"] for c in clients}
_atomic_write_json(os.path.join(rt_dir, 'govless_users_map.json'), mapping)

_atomic_write_json(os.path.join(rt_dir, 'govless_mode_switch_meta.json'), {
    "inbound_id": int(inbound_id),
    "port": inb_port,
    "listen": inb_listen,
    "current_transport": stream.get("network", "tcp"),
    "current_security": stream.get("security", ""),
    "current_fp": ((stream.get("realitySettings") or stream.get("tlsSettings") or {}).get("settings") or {}).get("fingerprint", ""),
    "client_count": len(clients),
})

print(f"Extracted {len(clients)} clients from inbound id={inbound_id} "
      f"(transport={stream.get('network')}, security={stream.get('security')}, port={inb_port})",
      file=sys.stderr)
PYEOF
}

# ── Delete inbound via 3X-UI API (preserves traffic stats by email) ─────
api_delete_inbound() {
    local inbound_id="$1"
    local _rt
    _rt=$(_gv_runtime_dir) || return 1
    local cookie_file="${2:-${_rt}/govless_cookie.txt}"
    local resp_tmp
    resp_tmp=$(mktemp "${_rt}/govless_api_resp.XXXXXX") || return 1
    chmod 600 "$resp_tmp" 2>/dev/null || true

    local http_code     # URL and CSRF header on stdin, not in `ps` (stand Н-17)
    http_code=$(_api_cfg "${API_BASE}/panel/api/inbounds/del/${inbound_id}" csrf | curl -q -sk -K - -w '%{http_code}' \
        -o "$resp_tmp" -b "$cookie_file" -X POST \
        -H "Content-Type: application/json" 2>/dev/null)

    if [ "$http_code" != "200" ]; then
        rm -f "$resp_tmp" 2>/dev/null || true
        log_error "$(tf ms_del_http "$http_code")"
        return 1
    fi
    local success
    success=$(python3 -c "import json,sys; d=json.load(open(sys.argv[1])); print(d.get('success', False))" "$resp_tmp" 2>/dev/null || echo "False")
    rm -f "$resp_tmp" 2>/dev/null || true
    [ "$success" = "True" ] || { log_error "$(t ms_del_api_false)"; return 1; }
    return 0
}

# ── Emergency rollback snapshot for mode switching ───────────────────────
mode_switch_snapshot_inbound() {
    local inbound_id="$1"
    local db="${XUI_DB:-/etc/x-ui/x-ui.db}"
    local _rt
    _rt=$(_gv_runtime_dir) || return 1
    python3 - "$inbound_id" "$db" "$_rt" <<'PYEOF' || return 1
import json
import os
import sqlite3
import sys
import tempfile

inbound_id = int(sys.argv[1])
rt_dir = sys.argv[3]
conn = sqlite3.connect(sys.argv[2])
conn.row_factory = sqlite3.Row
conn.execute("PRAGMA busy_timeout = 5000")
try:
    row = conn.execute("SELECT * FROM inbounds WHERE id = ?", (inbound_id,)).fetchone()
    if row is None:
        print(f"ERROR: inbound {inbound_id} not found for rollback snapshot", file=sys.stderr)
        sys.exit(1)
    snap_doc = dict(row)
    snap_port = int(snap_doc.get("port") or 443)
    pre_ids = [
        int(r[0])
        for r in conn.execute("SELECT id FROM inbounds WHERE port = ? ORDER BY id", (snap_port,)).fetchall()
    ]
    snap_doc["_pre_port443_ids"] = pre_ids
    snap_path = os.path.join(rt_dir, "govless_mode_switch_inbound_snapshot.json")
    fd, tmp = tempfile.mkstemp(prefix=".govless_mssnap_", dir=rt_dir)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(snap_doc, f)
        os.replace(tmp, snap_path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
finally:
    conn.close()
PYEOF
}

mode_switch_restore_inbound_snapshot() {
    local db="${XUI_DB:-/etc/x-ui/x-ui.db}"
    local _rt
    _rt=$(_gv_runtime_dir) || return 1
    local cookie_file="${_rt}/govless_cookie.txt"
    local snap_path="${_rt}/govless_mode_switch_inbound_snapshot.json"
    local meta_path="${_rt}/govless_mode_switch_meta.json"
    local api_restored=false

    # Purge any port-443/custom-port inbound rows created AFTER mode_switch_snapshot_inbound
    # (e.g. a failed api_create_*_inbound that committed a DB row before Xray
    # reload failed), while preserving all pre-existing rows in _pre_port443_ids (R2-13).
    if [ -f "$snap_path" ] && [ -f "$db" ]; then
        local _new_ids="" _nid
        _new_ids=$(python3 - "$db" "$snap_path" <<'PYEOF' 2>/dev/null || true
import json, sqlite3, sys
snap = json.load(open(sys.argv[2], encoding="utf-8"))
snap_port = int(snap.get("port") or 443)
snap_id = int(snap.get("id") or 0)
pre_raw = snap.get("_pre_port443_ids")
if isinstance(pre_raw, list):
    keep_ids = {int(x) for x in pre_raw}
else:
    keep_ids = {snap_id} if snap_id else set()
keep_ids.add(snap_id)
conn = sqlite3.connect(sys.argv[1])
conn.execute("PRAGMA busy_timeout = 5000")
try:
    cur_ids = [int(r[0]) for r in conn.execute("SELECT id FROM inbounds WHERE port = ? ORDER BY id", (snap_port,)).fetchall()]
finally:
    conn.close()
for cid in cur_ids:
    if cid not in keep_ids:
        print(cid)
PYEOF
        )
        if [ -n "$_new_ids" ]; then
            while IFS= read -r _nid; do
                [[ "$_nid" =~ ^[0-9]+$ ]] || continue
                if [ -n "${API_BASE:-}" ] && declare -F api_delete_inbound >/dev/null 2>&1; then
                    api_delete_inbound "$_nid" "$cookie_file" >/dev/null 2>&1 || true
                fi
                python3 - "$db" "$_nid" <<'PYEOF' 2>/dev/null || true
import sqlite3, sys
conn = sqlite3.connect(sys.argv[1])
conn.execute("PRAGMA busy_timeout = 5000")
nid = int(sys.argv[2])
try:
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
    if "client_inbounds" in tables:
        conn.execute("DELETE FROM client_inbounds WHERE inbound_id = ?", (nid,))
    conn.execute("DELETE FROM inbounds WHERE id = ?", (nid,))
    conn.commit()
finally:
    conn.close()
PYEOF
            done <<< "$_new_ids"
        fi
    fi

    # Prefer re-adding through 3X-UI's HTTP API first so 3X-UI v3.12+ rebuilds
    # its normalized relational `clients` / `client_inbounds` rows cleanly (HC-04).
    if [ -n "${API_BASE:-}" ] && [ -f "$snap_path" ]; then
        local _pay_tmp _resp_tmp _hcode _succ _rflow=""
        _pay_tmp=$(mktemp "${_rt}/govless_ms_restore_pay.XXXXXX" 2>/dev/null || echo "")
        _resp_tmp=$(mktemp "${_rt}/govless_ms_restore_resp.XXXXXX" 2>/dev/null || echo "")
        if [ -n "$_pay_tmp" ] && [ -n "$_resp_tmp" ]; then
            chmod 600 "$_pay_tmp" "$_resp_tmp" 2>/dev/null || true
            if _rflow=$(python3 - "$_pay_tmp" "$snap_path" <<'PYEOF' 2>/dev/null
import json, sys
row = json.load(open(sys.argv[2], encoding="utf-8"))
payload = {
    "up": int(row.get("up") or 0),
    "down": int(row.get("down") or 0),
    "total": int(row.get("total") or 0),
    "remark": row.get("remark") or "govless-vless",
    "enable": bool(row.get("enable", 1)),
    "expiryTime": int(row.get("expiry_time", row.get("expiryTime", 0)) or 0),
    "listen": row.get("listen") or "",
    "port": int(row.get("port") or 443),
    "protocol": row.get("protocol") or "vless",
    "settings": row.get("settings") or "{}",
    "streamSettings": row.get("stream_settings", row.get("streamSettings")) or "{}",
    "sniffing": row.get("sniffing") or "{}",
    "allocate": row.get("allocate") or json.dumps({"strategy": "always", "refresh": 5, "concurrency": 3}),
}
with open(sys.argv[1], "w", encoding="utf-8") as f:
    json.dump(payload, f)
st = json.loads(payload["settings"] or "{}")
cs = st.get("clients") or []
print(str(cs[0].get("flow") or "") if cs else "")
PYEOF
            ); then
                _hcode=$(_api_cfg "${API_BASE}/panel/api/inbounds/add" csrf | curl -q -sk -K - -w '%{http_code}' \
                    -o "$_resp_tmp" -b "$cookie_file" -X POST \
                    -H "Content-Type: application/json" -d @"$_pay_tmp" 2>/dev/null) || _hcode=""
                _succ=$(python3 -c "import json,sys; print(json.load(open(sys.argv[1])).get('success', False))" "$_resp_tmp" 2>/dev/null || echo "False")
                if [ "$_hcode" = "200" ] && [ "$_succ" = "True" ]; then
                    api_restored=true
                    declare -F _sync_v3_clients_flow >/dev/null 2>&1 && _sync_v3_clients_flow "$_rflow" "$cookie_file" || true
                fi
            fi
        fi
        rm -f "$_pay_tmp" "$_resp_tmp" 2>/dev/null || true
    fi

    if ! $api_restored; then
        python3 - "$db" "$snap_path" <<'PYEOF' || return 1
import json
import sqlite3
import sys

snapshot_path = sys.argv[2]
with open(snapshot_path, "r", encoding="utf-8") as f:
    row = json.load(f)

conn = sqlite3.connect(sys.argv[1])
conn.execute("PRAGMA busy_timeout = 5000")
try:
    columns = [r[1] for r in conn.execute("PRAGMA table_info(inbounds)").fetchall()]
    data = {k: row[k] for k in columns if k in row}
    # Never DELETE pre-existing inbounds on the same port (HC-04: could destroy a live active inbound)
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
    fi
    rm -f "$snap_path" "$meta_path" 2>/dev/null || true
    systemctl reset-failed x-ui 2>/dev/null || true
    systemctl restart x-ui 2>/dev/null || true
}

# ── Restore subscription server settings (so sub URLs survive switch) ───
mode_switch_ensure_sub_server() {
    local mode="${1:-$(config_get mode "" 2>/dev/null || true)}"
    local _cfg_dom=""
    [ "$mode" = "pro" ] && _cfg_dom=$(config_get domain "" 2>/dev/null || true)
    local domain="${2-${_cfg_dom}}"
    # Delegate to configure_sub_server (full setup: random port + random path).
    # Idempotent — preserves existing port/path if already set in config.
    configure_sub_server "$mode" "$domain" 2>/dev/null || {
        # Minimal fallback only when Pro domain TLS is expected; never force plain-HTTP in Lite.
        if [ "$mode" = "pro" ] && [ -n "$domain" ]; then
            sqlite3 -init /dev/null -batch /etc/x-ui/x-ui.db \
                "DELETE FROM settings WHERE key='subEnable'; INSERT INTO settings(key, value) VALUES ('subEnable', 'true');" \
                >/dev/null 2>&1 || true
        fi
    }
}

# ── Main switch function ────────────────────────────────────────────────
# Usage: switch_mode <lite|pro> [target_domain] [target_email]
MODE_SWITCH_MUTATED=0

switch_mode() {
    local target_mode="$1"
    local target_domain="${2:-}"
    local target_email="${3:-}"
    local arg_domain_given=0 arg_email_given=0
    [ -n "${2:-}" ] && arg_domain_given=1
    [ $# -ge 3 ] && arg_email_given=1
    MODE_SWITCH_MUTATED=0

    if [ "$target_mode" != "lite" ] && [ "$target_mode" != "pro" ]; then
        log_error "$(tf ms_bad_target "$target_mode")"
        return 1
    fi

    _gv_pause_apt_background

    local current_mode
    current_mode=$(config_get "mode" 2>/dev/null || echo "")

    log_step "$(tf ms_switching "${current_mode:-unknown}" "$target_mode")"

    # ── 1. Load creds + pre-flight API login (0 mutations before auth) ──
    load_credentials || { log_error "$(t ms_creds_fail)"; return 1; }
    setup_api_base
    wait_for_api 30 2>/dev/null || setup_api_base
    if ! api_login_or_recover_safe; then
        log_error "$(t ms_login_fail)"
        return 1
    fi

    # ── 2. Snapshot current clients ─────────────────────────────────────
    local _rt
    _rt=$(_gv_runtime_dir) || return 1
    local meta_path="${_rt}/govless_mode_switch_meta.json"
    local snap_path="${_rt}/govless_mode_switch_inbound_snapshot.json"
    mode_switch_extract_clients || return 1
    local inbound_id current_transport count inb_port inb_listen
    inbound_id=$(python3 -c "import json,sys; print(json.load(open(sys.argv[1]))['inbound_id'])" "$meta_path")
    current_transport=$(python3 -c "import json,sys; print(json.load(open(sys.argv[1]))['current_transport'])" "$meta_path")
    count=$(python3 -c "import json,sys; print(json.load(open(sys.argv[1]))['client_count'])" "$meta_path")
    inb_port=$(python3 -c "import json,sys; p=int(json.load(open(sys.argv[1])).get('port') or 443); print(p if 1<=p<=65535 else 443)" "$meta_path" 2>/dev/null || echo "443")
    inb_listen=$(python3 -c "import json,sys; print(str(json.load(open(sys.argv[1])).get('listen') or ''))" "$meta_path" 2>/dev/null || echo "")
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
    current_fp=$(python3 -c "import json,sys; print(json.load(open(sys.argv[1])).get('current_fp',''))" "$meta_path" 2>/dev/null)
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
        nginx_snapshot=$(mktemp "${_rt}/govless_nginx_snap.XXXXXX") && cp -a "$NGINX_SITE_CONF" "$nginx_snapshot" 2>/dev/null || nginx_snapshot=""
    fi
    _ms_restore_nginx_on_abort() {
        if [ -n "$nginx_snapshot" ] && [ -s "$nginx_snapshot" ]; then
            cp -a "$nginx_snapshot" "$NGINX_SITE_CONF" 2>/dev/null || true
            ln -sf "$NGINX_SITE_CONF" "$NGINX_SITE_LINK" 2>/dev/null || true
            rm -f "$nginx_snapshot" 2>/dev/null || true
            nginx_snapshot=""
            if nginx -t >/dev/null 2>&1; then
                systemctl reload nginx 2>/dev/null || systemctl restart nginx 2>/dev/null || true
                log_info "$(t ms_nginx_rolled_back)"
            fi
        elif [ "$current_mode" = "lite" ]; then
            declare -F teardown_lite_nginx >/dev/null 2>&1 && teardown_lite_nginx || true
        fi
        [ -n "$nginx_snapshot" ] && rm -f "$nginx_snapshot" 2>/dev/null || true
        nginx_snapshot=""
    }
    local cert_file=""
    local key_file=""

    if [ "$target_mode" = "pro" ]; then
        local _saved_dom _saved_em
        _saved_dom=$(config_get domain "" 2>/dev/null || true)
        _saved_em=$(config_get email "" 2>/dev/null || true)

        if [ "$arg_domain_given" = "0" ]; then
            if [ -n "$_saved_dom" ]; then
                echo -ne "  $(tf ms_enter_domain "${server_ip}") [${_saved_dom}] "
            else
                echo -ne "  $(tf ms_enter_domain "${server_ip}") "
            fi
            read -r target_domain || target_domain=""
            [ -z "$target_domain" ] && target_domain="$_saved_dom"
        fi
        target_domain=$(normalize_domain "$target_domain")
        if [ "$target_domain" = "0" ]; then
            log_info "$(t ms_cancelled)"
            [ -n "$nginx_snapshot" ] && rm -f "$nginx_snapshot" 2>/dev/null
            rm -f "$snap_path" "$meta_path" 2>/dev/null || true
            return 0
        fi
        if [ -z "$target_domain" ] || ! valid_domain "$target_domain"; then
            log_error "$(tf ms_bad_domain "$target_domain")"
            [ -n "$nginx_snapshot" ] && rm -f "$nginx_snapshot" 2>/dev/null
            rm -f "$snap_path" "$meta_path" 2>/dev/null || true
            return 1
        fi

        cert_file="${GOVLESS_LE_DIR:-/etc/letsencrypt}/live/${target_domain}/fullchain.pem"
        key_file="${GOVLESS_LE_DIR:-/etc/letsencrypt}/live/${target_domain}/privkey.pem"

        if [ "$arg_email_given" = "0" ]; then
            target_email="$_saved_em"
            if [ -z "$target_email" ] && [ ! -f "$cert_file" ]; then
                local _em_try=0
                while :; do
                    echo -ne "  $(t ms_enter_email) "
                    read -r target_email || target_email=""
                    target_email=$(printf '%s' "$target_email" | tr -d '[:space:]')
                    [ -z "$target_email" ] && break
                    printf '%s' "$target_email" | grep -qE '^[^@[:space:]]+@[^@[:space:]]+\.[A-Za-z]{2,}$' && break
                    log_warning "$(t pro_bad_email)"
                    _em_try=$((_em_try+1))
                    [ "$_em_try" -ge 3 ] && { target_email=""; break; }
                done
            fi
        else
            target_email=$(printf '%s' "$target_email" | tr -d '[:space:]')
            if [ -n "$target_email" ] && ! printf '%s' "$target_email" | grep -qE '^[^@[:space:]]+@[^@[:space:]]+\.[A-Za-z]{2,}$'; then
                log_error "$(t pro_bad_email)"
                [ -n "$nginx_snapshot" ] && rm -f "$nginx_snapshot" 2>/dev/null
                rm -f "$snap_path" "$meta_path" 2>/dev/null || true
                return 1
            fi
        fi

        # DNS sanity — interactive menu with wait+countdown option
        check_dns "$target_domain" "$server_ip" || {
            dns_wait_or_choose "$target_domain" "$server_ip" || {
                log_info "$(t ms_cancelled)"
                [ -n "$nginx_snapshot" ] && rm -f "$nginx_snapshot" 2>/dev/null
                return 0
            }
        }

        if [ ! -f "$cert_file" ]; then
            log_info "$(t ms_cert_obtaining)"
            MODE_SWITCH_MUTATED=1
            install_nginx          || { _ms_restore_nginx_on_abort; return 1; }
            install_certbot        || { _ms_restore_nginx_on_abort; return 1; }
            [ -d "$WEBSITE_ROOT" ] || mkdir -p "$WEBSITE_ROOT" 2>/dev/null || true
            if ! obtain_ssl_certificate "$target_domain" "$target_email"; then
                _ms_restore_nginx_on_abort
                return 1
            fi
            if declare -F deploy_stub_site_clean >/dev/null 2>&1; then
                deploy_stub_site_clean || deploy_stub_site
            else
                deploy_stub_site
            fi
            generate_nginx_pro_config "$target_domain"
            setup_ssl_auto_renewal
        else
            log_info "$(tf ms_cert_reused "${target_domain}")"
            MODE_SWITCH_MUTATED=1
            install_nginx || { _ms_restore_nginx_on_abort; return 1; }
            generate_nginx_pro_config "$target_domain"
            declare -F _heal_certbot_webroot_renewal >/dev/null 2>&1 && _heal_certbot_webroot_renewal "$target_domain" || true
            # Web root may be empty after "remove site only" — nginx would 404
            # behind the xray fallback. Put the stub back; the operator can pick
            # a real template right after the switch (or later: govless → 1 → 5).
            [ -f "${WEBSITE_ROOT}/index.html" ] || deploy_stub_site
        fi
        # nginx нужен на :80 чтобы отдавать сайт-фронтенд и ACME;
        # xray займёт :443
        systemctl enable nginx 2>/dev/null || true
        systemctl reload nginx 2>/dev/null || systemctl restart nginx || true

    elif [ "$target_mode" = "lite" ]; then
        # Reality keys: восстановить из config.json или сгенерировать
        REALITY_PRIVATE_KEY="${REALITY_PRIVATE_KEY:-$(config_get reality_private_key 2>/dev/null || true)}"
        REALITY_PUBLIC_KEY="${REALITY_PUBLIC_KEY:-$(config_get reality_public_key 2>/dev/null || true)}"
        export REALITY_PRIVATE_KEY REALITY_PUBLIC_KEY
        if [ -z "$REALITY_PRIVATE_KEY" ] || [ -z "$REALITY_PUBLIC_KEY" ]; then
            log_info "$(t ms_reality_keys_gen)"
            generate_reality_keypair || { [ -n "$nginx_snapshot" ] && rm -f "$nginx_snapshot" 2>/dev/null; return 1; }
            MODE_SWITCH_MUTATED=1
            config_set "reality_private_key" "$REALITY_PRIVATE_KEY"
            config_set "reality_public_key"  "$REALITY_PUBLIC_KEY"
        fi
    fi

    # ── 4. Tear down old inbound ────────────────────────────────────────
    MODE_SWITCH_MUTATED=1
    log_info "$(tf ms_delete_inbound "${inbound_id}")"
    if ! api_delete_inbound "$inbound_id"; then
        _ms_restore_nginx_on_abort
        # R6-LC-01: If the delete POST already removed the inbound row in x-ui.db
        # before failing (e.g. response parse / transport error), restore the snapshot
        # so clients are never left without a live VPN inbound.
        local _db_chk="${XUI_DB:-/etc/x-ui/x-ui.db}" _still_present="1"
        if [ -f "$_db_chk" ] && command -v python3 >/dev/null 2>&1; then
            _still_present=$(python3 - "$_db_chk" "$inbound_id" <<'PYEOF' 2>/dev/null || echo "0"
import sqlite3, sys
conn = sqlite3.connect(sys.argv[1], timeout=5)
conn.execute("PRAGMA busy_timeout = 5000")
try:
    row = conn.execute("SELECT 1 FROM inbounds WHERE id = ? LIMIT 1", (int(sys.argv[2]),)).fetchone()
    print("1" if row else "0")
finally:
    conn.close()
PYEOF
            )
        fi
        if [ "$_still_present" != "1" ]; then
            log_error "$(t ms_create_fail_rollback)"
            if mode_switch_restore_inbound_snapshot; then
                systemctl reset-failed x-ui 2>/dev/null || true
                systemctl restart x-ui 2>/dev/null || log_warning "$(t ms_rollback_restart_fail)"
                sleep 2
                log_warning "$(t ms_rollback_ok)"
            else
                log_error "$(t ms_rollback_fail)"
            fi
        fi
        return 1
    fi

    # ── 5. Create new inbound with the SAME clients ─────────────────────
    log_info "$(tf ms_create_inbound "${target_mode}" "${XUI_TRANSPORT}")"
    local create_ok=false
    if [ "$target_mode" = "pro" ]; then
        api_create_tls_inbound "$target_domain" "$cert_file" "$key_file" "" "$inb_port" "$inb_listen" && create_ok=true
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
            mask_domain="${REALITY_FALLBACK_DOMAIN:-www.microsoft.com}"
            log_warning "$(tf ms_mask_domain_fallback "$mask_domain")"
            config_set "mask_domain" "$mask_domain"
        fi
        api_create_reality_inbound "$mask_domain" "" "$inb_port" "$inb_listen" && create_ok=true
    fi
    if [ "$create_ok" != "true" ]; then
        log_error "$(t ms_create_fail_rollback)"
        # Roll the vhost back too (or tear down Lite nginx if current_mode=lite),
        # otherwise the site keeps serving the new mode's config on :80 while
        # xray serves the old inbound (QA BUG-18).
        _ms_restore_nginx_on_abort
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
    rm -f "$snap_path" "$meta_path" 2>/dev/null || true
    # Pro -> Lite: tear down goVLESS's nginx site and free TCP :80 so Lite never
    # leaves /api/rpc exposed on :80 or blocks standalone ACME HTTP-01 renewals.
    if [ "$target_mode" = "lite" ]; then
        declare -F teardown_lite_nginx >/dev/null 2>&1 && teardown_lite_nginx || true
        rm -f "${GOVLESS_LE_DIR:-/etc/letsencrypt}/renewal-hooks/deploy/govless-restart.sh" 2>/dev/null || true
    fi

    # ── 6. Persist new state + subscription server + panel TLS ──────────
    # Persist mode/domain BEFORE configure_panel_tls so configure_sub_server
    # sees the target mode/domain, and restart x-ui ONCE (with reset-failed so
    # rapid install -> switch -> switch never trips systemd StartLimitBurst).
    config_set "mode" "$target_mode"
    config_set "transport" "$XUI_TRANSPORT"
    config_set "fingerprint" "$XUI_FP"
    config_set_int "port" "$inb_port"
    local _tls_restarted=false
    if [ "$target_mode" = "pro" ]; then
        config_set "domain" "$target_domain"
        config_set "tls_version" "$(get_active_pro_tls_mode)"
        [ -n "$target_email" ] && config_set "email" "$target_email"
        GOVLESS_SUB_FORCE_ENABLE=1 mode_switch_ensure_sub_server "$target_mode" "$target_domain"
        # Re-point the panel at the domain LE cert so it is reachable at
        # https://<domain>:<port> with a valid certificate (was: IP self-signed).
        if configure_panel_tls "${LANG_CODE:-en}" "$server_ip" "$target_domain"; then
            _tls_restarted=true
        else
            log_warning "$(t panel_tls_domain_warn)"
        fi
        # Retire Lite's 6-day IP cert from acme.sh so its cronjob stops
        # restarting nginx/x-ui in Pro mode.
        if declare -F _retire_acme_ip_cert >/dev/null 2>&1; then
            _retire_acme_ip_cert "$server_ip"
        elif [ -x /root/.acme.sh/acme.sh ] && [ -n "$server_ip" ]; then
            /root/.acme.sh/acme.sh --remove -d "$server_ip" --ecc >/dev/null 2>&1 || true
            /root/.acme.sh/acme.sh --remove -d "$server_ip" >/dev/null 2>&1 || true
            rm -rf "/root/.acme.sh/${server_ip}_ecc" "/root/.acme.sh/${server_ip}" 2>/dev/null || true
        fi
    else
        # Clear Pro-only keys from config.json so Lite never leaks stale domain /
        # site_template / tls_version or deletes a former Pro LE cert on uninstall (QA-LIVE-05).
        declare -F config_del >/dev/null 2>&1 && {
            config_del "domain" || true
            config_del "site_template" || true
            config_del "tls_version" || true
        }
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
    declare -F reconcile_ufw_ports >/dev/null 2>&1 && reconcile_ufw_ports 2>/dev/null || true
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
    # (Lite and Pro non-TCP use cloudflared + webapp-frontend; Pro TCP uses nginx snippet).
    if declare -F _bot_installed >/dev/null 2>&1 && _bot_installed; then
        local _target_transport="${target_transport:-${XUI_TRANSPORT:-tcp}}"
        _target_transport=$(printf '%s' "$_target_transport" | tr '[:upper:]' '[:lower:]')
        if [ "$target_mode" = "pro" ] && [ "${_target_transport:-tcp}" = "tcp" ]; then
            systemctl disable --now cloudflared-quick.service cloudflared-url.path tunnel-health.timer webapp-frontend.service >/dev/null 2>&1 || true
        fi
        declare -F bot_install_phasea >/dev/null 2>&1 && bot_install_phasea >/dev/null 2>&1 || true
    else
        if systemctl try-restart govlessctl 2>/dev/null; then
            local _sw_i
            for _sw_i in 1 2 3 4 5 6 7 8; do
                [ -S /run/govlessctl.sock ] && break
                sleep 0.3
            done
        fi
    fi
    # Refresh port registry AFTER Phase-A reconciliation so webapp-frontend (:8443) matches live state (R4-L10)
    declare -F refresh_go_ports_registry >/dev/null 2>&1 && refresh_go_ports_registry 2>/dev/null || true

    # ── 9. Regenerate VLESS links + subscription URLs from x-ui.db ──────
    if ! (declare -F regenerate_links_from_db >/dev/null 2>&1 && regenerate_links_from_db >/dev/null 2>&1); then
        if [ "$target_mode" = "pro" ]; then
            generate_all_vless_links "pro" "$target_domain" 2>/dev/null || true
        else
            generate_all_vless_links "lite" "$server_ip" "$(config_get mask_domain "")" 2>/dev/null || true
        fi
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
    if [ "$target_mode" = "pro" ]; then
        log_info "$(t ms_sub_unchanged)"
        log_info "$(t ms_sub_auto_refresh)"
        log_info "$(t ms_bare_links_redistribute)"
    else
        log_info "$(t ms_sub_pro_to_lite)"
    fi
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
    if [ "$target" = "pro" ]; then
        echo -e "  ${DIM}  $(t ms_w_sub_stable)${NC}"
        echo -e "  ${DIM}  $(t ms_w_bare_redistribute)${NC}"
    else
        echo -e "  ${DIM}  $(t ms_w_sub_to_lite)${NC}"
    fi
    echo ""

    confirm "$(tf ms_confirm_switch "${target}")" || { log_info "$(t ms_decline)"; return 0; }

    local _override_tr=""
    if [ "$target" = "pro" ]; then
        local _cur_tr
        _cur_tr=$(config_get transport "tcp" 2>/dev/null || echo "tcp")
        case "$_cur_tr" in
            xhttp|grpc)
                log_warning "$(t transport_pro_warn)"
                if ! confirm "$(t transport_pro_confirm)"; then
                    _override_tr="tcp"
                    log_info "$(tf transport_selected "TCP")"
                fi
                ;;
        esac
    fi

    if ! GOVLESS_SWITCH_TRANSPORT="${_override_tr:-${GOVLESS_SWITCH_TRANSPORT:-}}" switch_mode "$target"; then
        if [ "${MODE_SWITCH_MUTATED:-0}" = "1" ]; then
            log_error "$(t ms_switch_failed)"
        else
            log_error "$(t ms_switch_aborted_clean)"
        fi
        log_error "$(t ms_switch_check)"
        return 1
    fi

    # Lite → Pro lands on the built-in stub page; offer a real cover-site
    # template right away (the picker used to exist only inside install_pro).
    if [ "$target" = "pro" ] && type site_offer_template_after_switch &>/dev/null; then
        site_offer_template_after_switch
    fi
}
