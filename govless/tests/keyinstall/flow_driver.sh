#!/bin/bash
# goVLESS — Copyright (c) 2025-2026 potap1978. All rights reserved.
# Licensed under the goVLESS Source-Available License (see the LICENSE file).
# Redistribution, mirroring, or republishing in any form — whole or partial,
# modified or not — is prohibited without prior written permission.
#
# Drives lib/keyinstall.sh end to end with the heavy steps (apt, nginx, certbot,
# 3X-UI, panel API) replaced by stubs, inside a temp sandbox: checks the
# orchestration — order of steps, state file, failure → rollback → rc 4,
# replay, key-rollback — not the real system. Used by test_keyinstall.sh.
#   flow_driver.sh <tree> --action=… --json      env: T (sandbox), FAIL_AT (step)
set -euo pipefail
SCRIPT_DIR="$1"; shift
for m in common i18n xui xui_api reality_domains website templates_catalog mode_switch egress migrate keyinstall; do
    # shellcheck disable=SC1090
    source "${SCRIPT_DIR}/lib/${m}.sh"
done

XUI_DIR="$T/x-ui"; XUI_BIN="$XUI_DIR/x-ui"; XUI_DB="$T/etc-x-ui/x-ui.db"
CREDENTIALS_FILE="$T/creds"; WEBSITE_ROOT="$T/www"
fail_at() { [ "${FAIL_AT:-}" = "$1" ]; }

install_dependencies() { fail_at deps && return 1; :; }
preflight_deps() { :; }
init_state_db() { :; }
install_nginx() { touch "$T/nginx"; rm -f "$KI_NGINX_DEFAULT"; }   # ours replaces the default site
install_certbot() { fail_at killcert && kill -9 $$; :; }    # killed before certbot is called
# certbot as on a node: the ACME webroot, an account, its log and work dirs even
# when it fails (Н-27), then the certificate (live/archive/renewal) on success.
obtain_ssl_certificate() {
    [ -d "$KI_LE_DIR/live/$1" ] && return 0
    mkdir -p "$KI_ACME_DIR/.well-known/acme-challenge" "$KI_LE_DIR/accounts/acme-v02/x" "$KI_LELIB_DIR"
    mkdir -p "$KI_LELOG_DIR"; echo "domain $1, account https://acme.example/acct/1" > "$KI_LELOG_DIR/letsencrypt.log"
    touch "$KI_LELIB_DIR/.certbot.lock"
    fail_at killincert && kill -9 $$                # killed while certbot runs
    fail_at cert && return 1
    fail_at certfiles && return 0             # "succeeded" without the files
    mkdir -p "$KI_LE_DIR/live/$1" "$KI_LE_DIR/archive/$1" "$KI_LE_DIR/renewal"
    echo cert > "$KI_LE_DIR/archive/$1/fullchain1.pem"; echo key > "$KI_LE_DIR/archive/$1/privkey1.pem"
    ln -s "../../archive/$1/fullchain1.pem" "$KI_LE_DIR/live/$1/fullchain.pem"
    ln -s "../../archive/$1/privkey1.pem" "$KI_LE_DIR/live/$1/privkey.pem"
    echo "[renewalparams]" > "$KI_LE_DIR/renewal/$1.conf"
}
generate_nginx_pro_config() { :; }
setup_ssl_auto_renewal() { :; }
setup_lite_nginx() { touch "$T/nginx"; }
test_reality_domain() { return 0; }
install_3xui() {
    fail_at xui && return 1
    mkdir -p "$XUI_DIR" "$(dirname "$XUI_DB")"; touch "$XUI_BIN"
    sqlite3 "$XUI_DB" "CREATE TABLE users(username TEXT, password TEXT);
        INSERT INTO users VALUES('admin1','secret1');
        CREATE TABLE settings(key TEXT, value TEXT);
        INSERT INTO settings VALUES('webPort','${XUI_PANEL_PORT}'),('webBasePath','/pp/');
        CREATE TABLE inbounds(id INTEGER PRIMARY KEY, port INTEGER, protocol TEXT, remark TEXT, settings TEXT, stream_settings TEXT);"
    printf '%s\n' "$XUI_LOCAL_TARBALL" > "$T/xui_from"
    local _rt
    _rt=$(_gv_runtime_dir)
    printf 'Username: admin1\nPassword: secret1\n' > "${_rt}/govless_xui_install.log"
    : > "${_rt}/govless_cookie.txt"
    touch "$T/listening"
}
configure_panel_tls() {
    : > "$T/cert.pem"
    : > "$T/key.pem"
    sqlite3 -init /dev/null "$XUI_DB" \
        "DELETE FROM settings WHERE key IN ('webCertFile','webKeyFile'); INSERT INTO settings VALUES('webCertFile','$T/cert.pem'),('webKeyFile','$T/key.pem');"
    configure_sub_server
}
ensure_client_subids() { :; }
setup_api_base() { :; }
wait_for_api() { :; }
api_login_with_retry() { :; }
recover_panel_login() { :; }
generate_reality_keypair() { REALITY_PRIVATE_KEY=priv; REALITY_PUBLIC_KEY=pubkey; }
_fake_inbound() {   # _fake_inbound <stream-json>
    fail_at inbound && return 1
    local _rt
    _rt=$(_gv_runtime_dir)
    python3 -I - "$XUI_DB" "$1" "${_rt}/govless_clients.json" <<'EOF'
import json, sqlite3, sys
con = sqlite3.connect(sys.argv[1])
clients = json.load(open(sys.argv[3]))
con.execute("INSERT INTO inbounds(port,protocol,remark,settings,stream_settings) VALUES (443,'vless','govless-x',?,?)",
            (json.dumps({"clients": clients}), sys.argv[2]))
con.commit()
EOF
}
api_create_tls_inbound() {
    _fake_inbound "{\"network\":\"tcp\",\"security\":\"tls\",\"tlsSettings\":{\"serverName\":\"$1\",\"settings\":{\"fingerprint\":\"$XUI_FP\"}}}"
}
api_create_reality_inbound() {
    _fake_inbound "{\"network\":\"$XUI_TRANSPORT\",\"security\":\"reality\",\"realitySettings\":{\"dest\":\"$1:443\",\"shortIds\":[\"ab12\"],\"settings\":{\"publicKey\":\"$REALITY_PUBLIC_KEY\",\"fingerprint\":\"$XUI_FP\"}}}"
}
ki_fetch_xray_default() {
    printf '{"success":true,"obj":{"inbounds":[{"listen":"127.0.0.1","port":62789,"tag":"api"}],"metrics":{"listen":"127.0.0.1:11111"},"outbounds":[]}}' > "$1"
}
tls_inbound_serving() { :; }
reality_inbound_serving() { :; }
# As the real one (lib/xui.sh): our command, its code and the key-install state
# go too, unless a key rollback asks to keep them (KI_RM_KEEP_SELF=1).
remove_everything() {
    rm -rf "$XUI_DIR" "$(dirname "$XUI_DB")" "$GOVLESS_DIR" "$WEBSITE_ROOT" "$CREDENTIALS_FILE" "$T/listening"
    [ "${KI_RM_KEEP_SELF:-0}" = 1 ] || rm -rf "$KI_INSTALL_DIR" "$KI_SHORTCUT" "${KI_STATE_DIR:-/var/lib/govless-keyinstall}"
}
KI_ROLLBACK_EXTRA=("$T/extra/tmpfiles-govless.conf" "$T/extra/run-govless" "$T/extra/govless-audit-prune" "$T/extra/var-log-x-ui")
keyinstall_main "$@"
