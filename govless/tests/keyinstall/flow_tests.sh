# shellcheck shell=bash
# goVLESS — Copyright (c) 2025-2026 potap1978. All rights reserved.
# Licensed under the goVLESS Source-Available License (see the LICENSE file).
# Redistribution, mirroring, or republishing in any form — whole or partial,
# modified or not — is prohibited without prior written permission.
#
# Whole install flow on stubs (flow_driver.sh). Sourced by test_keyinstall.sh,
# uses its helpers: T, TREE, PKG, V2, task, expect, check, field, one_line, cmp_v2.
if [ "${BASH_SOURCE[0]}" = "$0" ]; then
    exec "${BASH:-bash}" "$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)/test_keyinstall.sh" --only=flow_tests.sh
fi

mkdir -p "$T/bin2" "$T/fx"
cp "$T/bin/id" "$T/bin/flock" "$T/bin/uname" "$T/bin2/"
{
    echo '#!/bin/bash'
    echo "case \"\$1\" in is-active) [ -e '$T/fx/listening' ] ;; cat) exit 1 ;; *) exit 0 ;; esac"
} > "$T/bin2/systemctl"
{
    echo '#!/bin/bash'
    echo "[ -e '$T/fx/listening' ] || exit 0"
    echo 'for p in 0.0.0.0:443 0.0.0.0:80 [::]:28443 [::]:28444 127.0.0.1:62789; do'
    echo '    echo "LISTEN 0 4096 $p 0.0.0.0:* users:((\"x\",pid=1,fd=3))"'
    echo 'done'
} > "$T/bin2/ss"
printf '#!/bin/bash\nexit 0\n' > "$T/bin2/nginx"
# dpkg-query: a clean Ubuntu has several watched packages already (stand Н-1);
# nginx (with its dependencies) counts as installed once the install pulled it in.
# List mode (-W -f=…, no package) is the full list used for W_LEFT (Н-13).
{
    echo '#!/bin/bash'
    echo 'if [ "$#" -eq 2 ] && [ "${2#-f=}" != "$2" ]; then'
    echo "    printf 'ii %s\\n' jq git file curl openssl libc6 python3"
    echo "    [ -e '$T/fx/nginx' ] && printf 'ii %s\\n' nginx nginx-common libnginx-mod-stream"
    echo "    printf 'rc %s\\n' removed-before"
    echo '    exit 0'
    echo 'fi'
    echo 'p="${!#}"'
    echo 'case "$p" in jq|git|file|curl|openssl) echo "install ok installed" ;;'
    echo "  nginx) [ -e '$T/fx/nginx' ] && echo 'install ok installed' || exit 1 ;;"
    echo '  *) exit 1 ;; esac'
} > "$T/bin2/dpkg-query"
# user/group govless: getent answers by marker files, userdel/groupdel remove them.
{
    echo '#!/bin/bash'
    echo "[ \"\$2\" = govless ] && [ -e '$T/fx/acct-'\"\$1\" ]"
} > "$T/bin2/getent"
# userdel-kill: the rollback is killed here, after the removal (Н-28).
printf '#!/bin/bash\n[ -e "%s/fx/userdel-kill" ] && { rm -f "%s/fx/userdel-kill"; kill -9 "$PPID"; exit 0; }\n[ -e "%s/fx/userdel-fail" ] && exit 1\nrm -f "%s/fx/acct-passwd"\n' "$T" "$T" "$T" "$T" > "$T/bin2/userdel"
printf '#!/bin/bash\nrm -f "%s/fx/acct-group"\n' "$T" > "$T/bin2/groupdel"
# certbot: only `delete` from the rollback reaches it here; every call is logged.
printf '#!/bin/bash\necho "$*" >> "%s/fx/certbot-calls"\n' "$T" > "$T/bin2/certbot"
chmod +x "$T/bin2/"*
# Phase A (govlessctl only) leaves what the stand found after a rollback (Н-13).
cat > "$TREE/phase-a/systemd/install/install_phase_a.sh" <<'PHA'
#!/bin/bash
touch "$T/acct-passwd" "$T/acct-group"
mkdir -p "$T/extra/run-govless" "$T/extra/var-log-x-ui"
touch "$T/extra/tmpfiles-govless.conf" "$T/extra/govless-audit-prune" "$T/extra/var-log-x-ui/3xui.log"
PHA
mkdir -p "$T/fx/run" "$T/fx/rt"
chmod 700 "$T/fx/rt"
rm -rf "$T/ports"

flow() {   # flow <task> <action> [env…]
    local tf="$1" action="$2"; shift 2
    OUT=$(env PATH="$T/bin2:$PATH" T="$T/fx" GOVLESS_DIR="$T/fx/opt" GOVLESS_CONFIG="$T/fx/opt/config.json" \
          GOVLESS_RUNTIME_DIR="$T/fx/rt" \
          GOVLESS_KI_STATE_DIR="$T/fx/state" GOVLESS_KI_LOCK="$T/fx/lock" GOVLESS_PORTS_DIR="$T/fx/ports" \
          GOVLESS_INSTALL_DIR="$T/fx/installer" GOVLESS_SHORTCUT="$T/fx/govless" GOVLESS_KI_RUN="$T/fx/run" \
          GOVLESS_KI_LE_DIR="$T/fx/le" GOVLESS_KI_ACME_DIR="$T/fx/acme" GOVLESS_KI_NGINX_DEFAULT="$T/fx/nginx-default" \
          GOVLESS_KI_LELOG_DIR="$T/fx/lelog" GOVLESS_KI_LELIB_DIR="$T/fx/lelib" GOVLESS_KI_TEST=1 "$@" \
          bash tests/keyinstall/flow_driver.sh "${FLOW_TREE:-$TREE}" "--action=$action" --json < "$tf" 2>"$T/err")
    RC=$?; ERR=$(cat "$T/err")
}
jget() { python3 -I -c "import json,sys; d=json.loads(sys.argv[1]); print(json.dumps(d$1, separators=(',',':')))" "$2"; }
GV_VER=$(sed -n 's/^GOVLESS_VERSION="\(.*\)"/\1/p' lib/common.sh)

flow "$T/v2pkg.json" key-install
SAVED="$OUT"
expect "flow V2 pro: rc 0, OK" 0 OK '{}'
check "flow V2 pro: version is the installed one ($GV_VER)" "[ \"\$(field \"['version']\")\" = '\"$GV_VER\"' ]"
OUT=$(python3 -I -c 'import json,sys; d=json.loads(sys.argv[1]); d["version"]="1.5.0"; print(json.dumps(d))' "$SAVED")
check "flow V2 pro: result equals the expected K9.1 of V2 (version aside)" "cmp_v2 install"
OUT="$SAVED"
check "flow: 3X-UI came from the package archive" "[ \"\$(cat '$T/fx/xui_from')\" = '$PKG/govless-xui/x-ui-linux-amd64.tar.gz' ]"
check "flow: panel and subscription ports are the task's" "[ \"\$(sed -n 's/^PORT=//p' '$T/fx/creds')\" = 28443 ] && [ \"\$(jq -r .sub_port '$T/fx/opt/config.json')\" = 28444 ]"
check "flow: terms accepted from the task, no prompt" "[ -s '$T/fx/opt/.disclaimer-accepted' ]"
check "flow: site from the package, links dropped, .template-id not in the web root" "[ -f '$T/fx/www/index.html' ] && [ -f '$T/fx/www/css/a.css' ] && [ ! -e '$T/fx/www/leak.txt' ] && [ ! -e '$T/fx/www/.template-id' ]"
check "flow: template id from .template-id shown to the menu" "[ \"\$(jq -r .site_template '$T/fx/opt/config.json')\" = startbootstrap-agency ] && [ \"\$(cat '$T/fx/www/.govless_template_id')\" = startbootstrap-agency ]"
check "flow: code laid out in the installer dir, shortcut points there, .gopack-ref and .install-source written" "[ -f '$T/fx/installer/govless.sh' ] && grep -q '$T/fx/installer/govless.sh' '$T/fx/govless' && [ -f '$T/fx/installer/.gopack-ref' ] && grep -qx 'repo=potap1978/go-all' '$T/fx/installer/.install-source' && grep -q '^branch=' '$T/fx/installer/.install-source'"
check "flow: registry govless.json = result ports" "[ \"\$(jq -c .ports '$T/fx/ports/govless.json')\" = \"\$(jq -c .ports tests/keyinstall/v2_result.json)\" ]"
check "flow: packages present before are recorded with commas (Н-1)" "jq -e '.pkgs_before==\"curl,openssl,jq,git,file\" or (.pkgs_before|split(\",\")|length)==5' '$T/fx/state/state.json' >/dev/null"
check "flow: xray template stored without metrics, API on 127.0.0.1:62789 (Н-3)" "sqlite3 '$T/fx/etc-x-ui/x-ui.db' \"select value from settings where key='xrayTemplateConfig'\" | python3 -I -c 'import json,sys; t=json.load(sys.stdin); sys.exit(\"metrics\" in t or t[\"inbounds\"][0][\"port\"]!=62789)'"
check "flow: no client uuids, 3X-UI install log (panel login) or cookie left in runtime dir or /tmp (Н-5, Н-13)" "[ ! -e '$T/fx/rt/govless_clients.json' ] && [ ! -e '$T/fx/rt/govless_users_map.json' ] && [ ! -e '$T/fx/rt/govless_xui_install.log' ] && [ ! -e '$T/fx/rt/govless_cookie.txt' ] && [ ! -e /tmp/govless_clients.json ] && [ ! -e /tmp/govless_users_map.json ] && [ ! -e /tmp/govless_xui_install.log ] && [ ! -e /tmp/govless_cookie.txt ]"
check "flow: full package list saved before the install (W_LEFT, Н-13)" "grep -qx curl '$T/fx/state/pkgs-before' && ! grep -q nginx '$T/fx/state/pkgs-before' && ! grep -q removed-before '$T/fx/state/pkgs-before'"
check "flow: no work directory left in the run dir" "[ -z \"\$(ls -A '$T/fx/run')\" ]"
check "flow: state ok, no secrets in the state file" "jq -e '.state==\"ok\"' '$T/fx/state/state.json' >/dev/null && ! grep -q secret1 '$T/fx/state/state.json'"
check "flow: panel password and keys never on stderr" "! grep -q secret1 '$T/err' && ! grep -q 'vless://' '$T/err'"
check "flow: stdout is one line" "one_line"
check "flow: Let's Encrypt certificate in place; LE, ACME webroot and default site recorded as absent before" "[ -s '$T/fx/le/live/vpn.example.com/fullchain.pem' ] && jq -e '.le_before==\"0\" and .acme_before==\"0\" and .nginx_default==\"0\"' '$T/fx/state/state.json' >/dev/null"

flow "$T/v2pkg.json" key-install
expect "flow replay: rc 0, OK" 0 OK '{}'
check "flow replay: replayed=true, changed=false, same exits" "[ \"\$(field \"['replayed']\")\" = true ] && [ \"\$(field \"['changed']\")\" = false ] && [ \"\$(field \"['exits']\")\" = \"\$(jget \"['exits']\" \"\$SAVED\")\" ]"
check "flow replay: the panel login that still opens the panel is returned" "[ \"\$(field \"['access']\")\" = \"\$(jget \"['access']\" \"\$SAVED\")\" ] && [ \"\$(field \"['access'][0]['login']\")\" = '\"admin1\"' ]"
# K0 п. 10: a replay never sets a new password; no usable login → access [].
mv "$T/fx/creds" "$T/fx/creds.off"
flow "$T/v2pkg.json" key-install
expect "flow replay without the panel login file: rc 0, OK (K0 п. 10)" 0 OK '{}'
check "… access [], replayed=true, changed=false, panel password untouched" "[ \"\$(field \"['access']\")\" = '[]' ] && [ \"\$(field \"['replayed']\")\" = true ] && [ \"\$(field \"['changed']\")\" = false ] && [ \"\$(sqlite3 '$T/fx/etc-x-ui/x-ui.db' 'select password from users')\" = secret1 ] && [ ! -e '$T/fx/creds' ]"
mv "$T/fx/creds.off" "$T/fx/creds"
sqlite3 "$T/fx/etc-x-ui/x-ui.db" "update users set password='changed1'"
flow "$T/v2pkg.json" key-install
expect "flow replay after the panel password was changed: rc 0, OK" 0 OK '{}'
check "… access [] — a login that no longer opens the panel is not handed out" "[ \"\$(field \"['access']\")\" = '[]' ] && [ \"\$(sqlite3 '$T/fx/etc-x-ui/x-ui.db' 'select password from users')\" = changed1 ]"
sqlite3 "$T/fx/etc-x-ui/x-ui.db" "update users set password='secret1'"

printf '{"contract":1,"iid":"2b9e4d7a1c6f3058","id":"govless"}' > "$T/rb.json"
# What a killed key-install leaves (stand 2.З): its work dir and scratch files.
mkdir -p "$T/fx/run/govless-ki.999999.dead" "$T/fx/run/govless-ki.OldName" "$T/fx/run/govless-ki.$$.alive"
printf 'Username: admin1\nPassword: secret1\n' > "$T/fx/rt/govless_xui_install.log"
: > "$T/fx/rt/govless_remove_failures.log"; : > "$T/fx/rt/govless_certbot.log"
printf 'Username: admin1\nPassword: secret1\n' > /tmp/govless_xui_install.log
: > /tmp/govless_remove_failures.log; : > /tmp/govless_certbot.log
flow "$T/rb.json" key-rollback
expect "flow key-rollback: rc 0, OK" 0 OK '{}'
check "flow key-rollback: user and group govless removed (Н-13)" "[ ! -e '$T/fx/acct-passwd' ] && [ ! -e '$T/fx/acct-group' ]"
check "flow key-rollback: tmpfiles rule, /run dir, audit-prune helper, panel log removed (Н-13)" "[ -z \"\$(ls -A '$T/fx/extra')\" ]"
check "flow key-rollback: runtime and legacy /tmp files of the install removed, panel login with them (Н-13)" "[ ! -e '$T/fx/rt/govless_xui_install.log' ] && [ ! -e '$T/fx/rt/govless_remove_failures.log' ] && [ ! -e '$T/fx/rt/govless_certbot.log' ] && [ ! -e /tmp/govless_xui_install.log ] && [ ! -e /tmp/govless_remove_failures.log ] && [ ! -e /tmp/govless_certbot.log ]"
check "flow key-rollback: dead work dirs removed, a live one kept (Н-13)" "[ ! -e '$T/fx/run/govless-ki.999999.dead' ] && [ ! -e '$T/fx/run/govless-ki.OldName' ] && [ -d '$T/fx/run/govless-ki.$$.alive' ]"
check "flow key-rollback: lock file removed (Н-13)" "[ ! -e '$T/fx/lock' ]"
rmdir "$T/fx/run/govless-ki.$$.alive"
check "flow key-rollback: changed=true; product dirs, registry, state, installer gone" "[ \"\$(field \"['changed']\")\" = true ] && [ ! -e '$T/fx/opt' ] && [ ! -e '$T/fx/x-ui' ] && [ ! -e '$T/fx/ports/govless.json' ] && [ ! -e '$T/fx/state' ] && [ ! -e '$T/fx/installer' ]"
check "flow key-rollback: every package the install added is in W_LEFT as pkg:<name> (Н-13)" "[ \"\$(field \"['warnings'][0]['code']\")\" = '\"W_LEFT\"' ] && [ \"\$(field \"['warnings'][0]['detail']\")\" = '{\"left\":[\"pkg:libnginx-mod-stream\",\"pkg:nginx\",\"pkg:nginx-common\"]}' ]"
check "flow key-rollback: Let's Encrypt and the ACME webroot that were not there before removed whole (K0 п. 10)" "[ ! -e '$T/fx/le' ] && [ ! -e '$T/fx/acme' ]"
check "flow key-rollback: certbot's log and work dirs that were not there before removed (Н-27)" "[ ! -e '$T/fx/lelog' ] && [ ! -e '$T/fx/lelib' ]"
check "flow key-rollback: result carries the installed version/mode/domain" "[ \"\$(field \"['mode']\")\" = '\"pro\"' ] && [ \"\$(field \"['domain']\")\" = '\"vpn.example.com\"' ]"
flow "$T/rb.json" key-rollback
expect "flow key-rollback again: nothing to do, OK" 0 OK '{}'
check "… changed=false, no lock file left" "[ \"\$(field \"['changed']\")\" = false ] && [ ! -e '$T/fx/lock' ]"

flow "$T/v2pkg.json" key-install FAIL_AT=xui
expect "flow: 3X-UI fails → E_INSTALL_FAILED step xui, rolled back, rc 4" 4 E_INSTALL_FAILED '{"product":"govless","step":"xui"}'
check "… status failed, changed=true, nothing left" "[ \"\$(field \"['status']\")\" = '\"failed\"' ] && [ \"\$(field \"['changed']\")\" = true ] && [ ! -e '$T/fx/opt' ] && [ ! -e '$T/fx/state' ]"
flow "$T/v2pkg.json" key-install FAIL_AT=inbound
expect "flow: inbound fails → step inbound, rc 4" 4 E_INSTALL_FAILED '{"product":"govless","step":"inbound"}'
flow "$T/v2pkg.json" key-install FAIL_AT=cert
expect "flow: Let's Encrypt refuses → E_INSTALL_FAILED step cert, rc 4 (K0 п. 10)" 4 E_INSTALL_FAILED '{"product":"govless","step":"cert"}'
check "… no self-signed fallback; certbot's account, LE and ACME webroot removed, nothing left" "[ ! -e '$T/fx/le' ] && [ ! -e '$T/fx/acme' ] && [ ! -e '$T/fx/opt' ] && [ ! -e '$T/fx/state' ] && [ ! -e '$T/fx/x-ui' ]"
check "… certbot's log (domain, account URL) and work dir removed too (Н-27)" "[ ! -e '$T/fx/lelog' ] && [ ! -e '$T/fx/lelib' ]"
flow "$T/v2pkg.json" key-install FAIL_AT=certfiles
expect "flow: certbot 'succeeds' without certificate files → step cert, rc 4 (never self-signed)" 4 E_INSTALL_FAILED '{"product":"govless","step":"cert"}'
flow "$T/v2pkg.json" key-install
expect "flow: install again after a full rollback works" 0 OK '{}'
flow "$T/rb.json" key-rollback

# K0 п. 10 — Let's Encrypt that was there keeps the certbot account (W_LEFT);
# nginx's default site that is a file comes back as that file.
mkdir -p "$T/fx/le/live" "$T/fx/le/accounts/acme-v02/old"; printf 'readme\n' > "$T/fx/le/live/README"
printf 'server { listen 80 default_server; }\n' > "$T/fx/nginx-default"
flow "$T/v2pkg.json" key-install
expect "flow: Let's Encrypt and a default-site file already there: rc 0" 0 OK '{}'
check "… the default site (a file) saved in the state dir (0700), replaced by ours" "[ -f '$T/fx/state/nginx-default' ] && [ ! -e '$T/fx/nginx-default' ] && jq -e '.le_before==\"1\" and .nginx_default==\"1\"' '$T/fx/state/state.json' >/dev/null"
flow "$T/rb.json" key-rollback
expect "flow key-rollback with Let's Encrypt there before: rc 0, OK" 0 OK '{}'
check "… this install's certificate removed, the rest of Let's Encrypt kept" "[ ! -e '$T/fx/le/live/vpn.example.com' ] && [ ! -e '$T/fx/le/archive/vpn.example.com' ] && [ ! -e '$T/fx/le/renewal/vpn.example.com.conf' ] && [ -f '$T/fx/le/live/README' ] && [ -d '$T/fx/le/accounts/acme-v02/old' ]"
# (nginx counts as there before by now: the fixture keeps it after the first install)
check "… the certbot account that was there before is not named: no W_LEFT (K0 п. 11)" "[ \"\$(field \"['warnings']\")\" = '[]' ]"
check "… nginx's default site back as the same file, not a link" "[ -f '$T/fx/nginx-default' ] && [ ! -L '$T/fx/nginx-default' ] && grep -q default_server '$T/fx/nginx-default'"
rm -rf "$T/fx/le" "$T/fx/nginx-default"
# Let's Encrypt there, but no account yet; certbot's log and work dirs there too.
mkdir -p "$T/fx/le/live" "$T/fx/lelog" "$T/fx/lelib"; printf 'readme\n' > "$T/fx/le/live/README"
printf 'old\n' > "$T/fx/lelog/old.log"
flow "$T/v2pkg.json" key-install
flow "$T/rb.json" key-rollback
expect "flow key-rollback, Let's Encrypt there without an account: rc 0, OK" 0 OK '{}'
check "… the account this install made is named in W_LEFT as dir:<le>/accounts (K0 п. 10, п. 11)" "[ \"\$(field \"['warnings'][0]['detail']['left']\")\" = '[\"dir:$T/fx/le/accounts\"]' ] && [ -d '$T/fx/le/accounts' ]"
check "… certbot's log and work dirs that were there kept and not named (Н-27)" "[ -f '$T/fx/lelog/old.log' ] && [ -d '$T/fx/lelib' ] && ! field \"['warnings']\" | grep -q lelog"
rm -rf "$T/fx/le" "$T/fx/lelog" "$T/fx/lelib"

# A certificate someone put into Let's Encrypt after the install is not ours.
flow "$T/v2pkg.json" key-install
mkdir -p "$T/fx/le/live/other.example.org"
flow "$T/rb.json" key-rollback
expect "flow key-rollback with a foreign certificate added since: rc 0, OK" 0 OK '{}'
check "… ours removed, Let's Encrypt with the foreign one kept" "[ -d '$T/fx/le/live/other.example.org' ] && [ ! -e '$T/fx/le/live/vpn.example.com' ]"
check "… certbot's log and work dirs kept for that certbot and named in W_LEFT (K0 п. 11)" "[ -f '$T/fx/lelog/letsencrypt.log' ] && [ -f '$T/fx/lelib/.certbot.lock' ] && [ \"\$(field \"['warnings'][0]['detail']['left']\")\" = '[\"dir:$T/fx/le/accounts\",\"dir:$T/fx/lelog\",\"dir:$T/fx/lelib\"]' ]"
rm -rf "$T/fx/le" "$T/fx/lelog" "$T/fx/lelib"

# K0 п. 11 (№ 17): those strings only if this install called certbot. Killed
# before the cert step, then a person got a certificate of their own with
# certbot: its log, work dir and account are not ours — kept, not named, and
# the rollback runs no certbot of its own in them.
rm -f "$T/fx/certbot-calls"
flow "$T/v2pkg.json" key-install FAIL_AT=killcert
check "flow: install killed before the cert step → state installing, certbot not called" "[ $RC != 0 ] && jq -e '.state==\"installing\" and .certbot_called==\"0\"' '$T/fx/state/state.json' >/dev/null"
mkdir -p "$T/fx/le/live/other.example.org" "$T/fx/le/accounts/acme-v02/p" "$T/fx/lelog" "$T/fx/lelib"
printf 'person\n' > "$T/fx/lelog/letsencrypt.log"; touch "$T/fx/lelib/.certbot.lock"
FLOW_TREE="$T/fx/installer" flow "$T/rb.json" key-rollback
expect "… key-rollback with the person's certificate there: rc 0, OK" 0 OK '{}'
check "… the person's certbot account, log and work dirs kept and not named: no W_LEFT (№ 17)" "[ \"\$(field \"['warnings']\")\" = '[]' ] && [ -d '$T/fx/le/accounts/acme-v02/p' ] && [ \"\$(cat '$T/fx/lelog/letsencrypt.log')\" = person ] && [ -f '$T/fx/lelib/.certbot.lock' ] && [ -d '$T/fx/le/live/other.example.org' ]"
check "… no certbot run by the rollback, nothing of ours left" "[ ! -e '$T/fx/certbot-calls' ] && [ ! -e '$T/fx/state' ] && [ ! -e '$T/fx/installer' ] && [ ! -e '$T/fx/govless' ]"
rm -rf "$T/fx/le" "$T/fx/lelog" "$T/fx/lelib"
# The same with Let's Encrypt there before (no account) and no foreign
# certificate: an account the person made is not named either.
mkdir -p "$T/fx/le/live"; printf 'readme\n' > "$T/fx/le/live/README"
flow "$T/v2pkg.json" key-install FAIL_AT=killcert
mkdir -p "$T/fx/le/accounts/acme-v02/p"
flow "$T/rb.json" key-rollback
expect "… Let's Encrypt there before, the person made an account: rc 0, OK" 0 OK '{}'
check "… that account kept and not named: no W_LEFT (№ 17)" "[ \"\$(field \"['warnings']\")\" = '[]' ] && [ -d '$T/fx/le/accounts/acme-v02/p' ]"
rm -rf "$T/fx/le"
# Killed while certbot runs: the mark was in the state already, so with a
# foreign certificate added since the strings are named.
flow "$T/v2pkg.json" key-install FAIL_AT=killincert
check "flow: install killed while certbot runs → certbot_called in the state" "[ $RC != 0 ] && jq -e '.state==\"installing\" and .certbot_called==\"1\"' '$T/fx/state/state.json' >/dev/null"
mkdir -p "$T/fx/le/live/other.example.org"
FLOW_TREE="$T/fx/installer" flow "$T/rb.json" key-rollback
expect "… key-rollback: rc 0, OK" 0 OK '{}'
check "… our certbot's account, log and work dirs named in W_LEFT; certbot delete for our domain" "[ \"\$(field \"['warnings'][0]['detail']['left']\")\" = '[\"dir:$T/fx/le/accounts\",\"dir:$T/fx/lelog\",\"dir:$T/fx/lelib\"]' ] && grep -qx 'delete --cert-name vpn.example.com --non-interactive' '$T/fx/certbot-calls'"
rm -rf "$T/fx/le" "$T/fx/lelog" "$T/fx/lelib" "$T/fx/certbot-calls"

# Not removable → incomplete rollback, rc 5, the strings of K0 п. 10 in `left`.
flow "$T/v2pkg.json" key-install
chmod 555 "$T/fx/le/live"; touch "$T/fx/userdel-fail"
flow "$T/rb.json" key-rollback
expect "flow key-rollback that cannot remove the certificate and the user → E_ROLLBACK_FAILED rc 5" 5 E_ROLLBACK_FAILED "{\"left\":[\"cert:vpn.example.com\",\"dir:$T/fx/le\",\"user:govless\"]}"
check "… state rollback_failed, the package list kept for the next attempt" "jq -e '.state==\"rollback_failed\"' '$T/fx/state/state.json' >/dev/null && [ -s '$T/fx/state/pkgs-before' ]"
chmod 755 "$T/fx/le/live"; rm -f "$T/fx/userdel-fail"
flow "$T/rb.json" key-rollback
expect "… the next key-rollback finishes it: rc 0, OK" 0 OK '{}'
check "… nothing left: LE, user, state" "[ ! -e '$T/fx/le' ] && [ ! -e '$T/fx/acct-passwd' ] && [ ! -e '$T/fx/state' ]"

# Stand 5.10 (Н-28, K0 п. 11): a file of the product dir cannot be removed →
# rc 5, and our command with its code stays; once the file can go, key-rollback
# run again by that command (its code: the installed tree) checks the node
# again and finishes — not "nothing to roll back".
flow "$T/v2pkg.json" key-install
chmod 555 "$T/fx/opt"
flow "$T/rb.json" key-rollback
expect "flow 5.10: the product dir cannot be removed → E_ROLLBACK_FAILED rc 5" 5 E_ROLLBACK_FAILED "{\"left\":[\"dir:$T/fx/opt\"]}"
check "… our command and its code kept, state rollback_failed kept (K0 п. 11)" "grep -q '$T/fx/installer/govless.sh' '$T/fx/govless' && [ -f '$T/fx/installer/govless.sh' ] && [ -f '$T/fx/installer/lib/keyinstall.sh' ] && jq -e '.state==\"rollback_failed\"' '$T/fx/state/state.json' >/dev/null"
chmod 755 "$T/fx/opt"
FLOW_TREE="$T/fx/installer" flow "$T/rb.json" key-rollback
expect "… key-rollback again by our command (installed code): rc 0, OK" 0 OK '{}'
check "… it did the work (changed=true); product dir, command, code and state gone" "[ \"\$(field \"['changed']\")\" = true ] && [ ! -e '$T/fx/opt' ] && [ ! -e '$T/fx/govless' ] && [ ! -e '$T/fx/installer' ] && [ ! -e '$T/fx/state' ]"
# Coordinator's case (K0 п. 11): the node has run for long — the package dir
# and the package tree are gone (install-ack) → an incomplete rollback by our
# command → the command is there and answers → the obstacle goes → key-rollback
# by the installed command finishes: rc 0, nothing left, no command, no state.
# (The installed code runs with the stubs; the command itself is run only up to
# its non-root refusal — the real one would touch this machine.)
flow "$T/v2pkg.json" key-install
mv "$PKG" "$PKG.gone"; mv "$TREE" "$TREE.gone"
chmod 555 "$T/fx/opt"
FLOW_TREE="$T/fx/installer" flow "$T/rb.json" key-rollback
expect "no package, no package tree: incomplete rollback by our command → rc 5" 5 E_ROLLBACK_FAILED "{\"left\":[\"dir:$T/fx/opt\"]}"
OUT=$(env PATH="$T/bin:$PATH" FAKE_UID=1000 "$T/fx/govless" --action=key-rollback --json < "$T/rb.json" 2>/dev/null); RC=$?
expect "… our command is there and answers (one JSON line; as non-root E_NOT_ROOT)" 3 E_NOT_ROOT '{}'
chmod 755 "$T/fx/opt"
FLOW_TREE="$T/fx/installer" flow "$T/rb.json" key-rollback
expect "… the obstacle gone, key-rollback by the installed command: rc 0, OK" 0 OK '{}'
check "… changed=true; nothing left, no command, no code, no state" "[ \"\$(field \"['changed']\")\" = true ] && [ ! -e '$T/fx/opt' ] && [ ! -e '$T/fx/govless' ] && [ ! -e '$T/fx/installer' ] && [ ! -e '$T/fx/state' ] && [ ! -e '$T/fx/acct-passwd' ]"
mv "$PKG.gone" "$PKG"; mv "$TREE.gone" "$TREE"
# The package tree stays a fallback entry for the same repeat.
flow "$T/v2pkg.json" key-install
chmod 555 "$T/fx/opt"; flow "$T/rb.json" key-rollback; chmod 755 "$T/fx/opt"
flow "$T/rb.json" key-rollback
expect "… or from the package tree: rc 0, OK, nothing left" 0 OK '{}'
check "… command, code and state gone" "[ ! -e '$T/fx/govless' ] && [ ! -e '$T/fx/installer' ] && [ ! -e '$T/fx/state' ]"
flow "$T/v2pkg.json" key-install
expect "… a new install goes through, no E_ROLLBACK_PENDING" 0 OK '{}'
flow "$T/rb.json" key-rollback

# A rollback killed after the removal: the state says "incomplete" until the
# node is clean, so the next key-rollback finishes it (Н-28).
flow "$T/v2pkg.json" key-install
touch "$T/fx/userdel-kill"
flow "$T/rb.json" key-rollback
check "flow: key-rollback killed after the removal → state rollback_failed, our command and code still there" "[ $RC != 0 ] && jq -e '.state==\"rollback_failed\"' '$T/fx/state/state.json' >/dev/null && [ -e '$T/fx/acct-passwd' ] && [ -x '$T/fx/govless' ] && [ -f '$T/fx/installer/govless.sh' ]"
FLOW_TREE="$T/fx/installer" flow "$T/rb.json" key-rollback
expect "… the next key-rollback finishes it: rc 0, OK" 0 OK '{}'
check "… changed=true, the user and the state gone, the dead run's work dir removed" "[ \"\$(field \"['changed']\")\" = true ] && [ ! -e '$T/fx/acct-passwd' ] && [ ! -e '$T/fx/state' ] && [ -z \"\$(ls -A '$T/fx/run')\" ]"

# A site that was in the web root before: an incomplete rollback puts it back,
# the next one must not take it (Н-28).
mkdir -p "$T/fx/www"; printf 'mine\n' > "$T/fx/www/index.html"
flow "$T/v2pkg.json" key-install
check "flow: a site already in the web root is saved in the state dir" "grep -q mine '$T/fx/state/www-before/index.html' && [ ! -e '$T/fx/state/www-before.tmp' ]"
touch "$T/fx/userdel-fail"
flow "$T/rb.json" key-rollback
expect "… rollback that cannot remove the user → rc 5" 5 E_ROLLBACK_FAILED '{"left":["user:govless"]}'
check "… the site is back already" "grep -q mine '$T/fx/www/index.html' && [ ! -e '$T/fx/www/.govless-owned' ]"
rm -f "$T/fx/userdel-fail"
flow "$T/rb.json" key-rollback
expect "… the next key-rollback: rc 0, OK" 0 OK '{}'
check "… the site that was there before is still there, the state is gone" "grep -q mine '$T/fx/www/index.html' && [ ! -e '$T/fx/www/.govless-owned' ] && [ ! -e '$T/fx/state' ]"
rm -rf "$T/fx/www"

# Our command goes only after its code (K0 п. 11): code that cannot be removed
# keeps the command, rc 5; the next attempt finishes.
flow "$T/v2pkg.json" key-install
chmod 555 "$T/fx/installer/lib"
flow "$T/rb.json" key-rollback
expect "flow: our code cannot be removed → E_ROLLBACK_FAILED rc 5, dir:<code> and the kept command named" 5 E_ROLLBACK_FAILED "{\"left\":[\"dir:$T/fx/installer\",\"file:$T/fx/govless\"]}"
check "… the command stays, so does the state" "[ -x '$T/fx/govless' ] && jq -e '.state==\"rollback_failed\"' '$T/fx/state/state.json' >/dev/null"
chmod 755 "$T/fx/installer/lib"
flow "$T/rb.json" key-rollback
expect "… the next key-rollback finishes it: rc 0, OK" 0 OK '{}'
check "… command, code and state gone" "[ ! -e '$T/fx/govless' ] && [ ! -e '$T/fx/installer' ] && [ ! -e '$T/fx/state' ]"

# An (empty) installer dir that was here before: an incomplete rollback keeps
# our code in it; the complete one puts the old one back, after our code is gone.
mkdir -p "$T/fx/installer"; touch "$T/fx/userdel-fail"
flow "$T/v2pkg.json" key-install
flow "$T/rb.json" key-rollback
expect "flow: installer dir there before, rollback incomplete → rc 5" 5 E_ROLLBACK_FAILED '{"left":["user:govless"]}'
check "… our code still in place, the old dir kept in the state dir" "[ -f '$T/fx/installer/.gopack-ref' ] && [ -d '$T/fx/state/installer-before' ] && [ -x '$T/fx/govless' ]"
rm -f "$T/fx/userdel-fail"
FLOW_TREE="$T/fx/installer" flow "$T/rb.json" key-rollback
expect "… key-rollback again by our command: rc 0, OK" 0 OK '{}'
check "… the empty installer dir that was there is back, our command and state gone" "[ -d '$T/fx/installer' ] && [ -z \"\$(ls -A '$T/fx/installer')\" ] && [ ! -e '$T/fx/govless' ] && [ ! -e '$T/fx/state' ]"
rmdir "$T/fx/installer"

task "$T/lite.json" "t['pkg_dir']='$PKG'; t['product'].update(mode='lite',domain=None,site=None,sni='auto',transport='xhttp',fp='chrome')"
flow "$T/lite.json" key-install
expect "flow lite + sni auto + xhttp: rc 0" 0 OK '{}'
check "flow lite: Reality link on the node address, pbk, xhttp" "field \"['exits'][0]['key']\" | grep -q '@192.0.2.10:443?encryption=none&type=xhttp&security=reality&pbk=pubkey&fp=chrome&sni=' && field \"['exits'][1]['key']\" | grep -qF '@[2001:db8:10::2]:443?'"
check "flow lite: masking site is never github; port 80 role site" "! field \"['exits'][0]['key']\" | grep -q github && [ \"\$(field \"['ports'][1]['role']\")\" = '\"site\"' ]"
check "flow lite: Reality private key in config.json (written through stdin, 0600)" "[ \"\$(jq -r .reality_private_key '$T/fx/opt/config.json')\" = priv ] && [ \"\$(stat -c %a '$T/fx/opt/config.json' 2>/dev/null || stat -f %Lp '$T/fx/opt/config.json')\" = 600 ]"
check "flow lite: domain null, panel URL on the node address" "[ \"\$(field \"['domain']\")\" = null ] && field \"['access'][0]['url']\" | grep -q 'https://192.0.2.10:28443/pp/'"
flow "$T/rb.json" key-rollback
expect "flow lite: key-rollback OK" 0 OK '{}'
rm -f "$T/fx/rt/govless_clients.json" "$T/fx/rt/govless_users_map.json" /tmp/govless_clients.json /tmp/govless_users_map.json
