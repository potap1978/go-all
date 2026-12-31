#!/bin/bash
# goVLESS — Copyright (c) 2025-2026 potap1978. All rights reserved.
# Licensed under the goVLESS Source-Available License (see the LICENSE file).
# Redistribution, mirroring, or republishing in any form — whole or partial,
# modified or not — is prohibited without prior written permission.

# Install by install key — contract v1 (Kaskad exit node).
#
#   govless.sh --action=key-install  --json   stdin: task K8   (one JSON line)
#   govless.sh --action=key-rollback --json   stdin: {"contract":1,"iid":"…","id":"govless"}
#   govless.sh --action=key-user-add --json   stdin: {"contract":1,"users":[…],"addr4":…,"addr6":…}
#   govless.sh --action=key-user-del --json   stdin: {"contract":1,"names":[…]}
#
# stdout carries exactly one line — the K9.1 result — and nothing else; every
# human-readable line goes to stderr. Panel logins and keys are never printed to
# stderr. The task is untrusted: lib/keyinstall.py parses it strictly and hands
# back only regex-checked values; nothing from it reaches a command line.
# The interactive installer and menu are not touched by any of this.

KI_STATE_DIR="${GOVLESS_KI_STATE_DIR:-/var/lib/govless-keyinstall}"
KI_STATE="${KI_STATE_DIR}/state.json"
KI_PORTS_DIR="${GOVLESS_PORTS_DIR:-/etc/go-ports.d}"
KI_LOCK="${GOVLESS_KI_LOCK:-/run/govless-keyinstall.lock}"
KI_INSTALL_DIR="${GOVLESS_INSTALL_DIR:-/opt/govless-installer}"
KI_SHORTCUT="${GOVLESS_SHORTCUT:-/usr/local/bin/govless}"
KI_RUN_DIR="${GOVLESS_KI_RUN:-/run}"          # work dirs: $KI_RUN_DIR/govless-ki.<pid>.XXXXXX
# Let's Encrypt, the ACME webroot, certbot's log and work dirs and nginx's
# default site (K0 п. 10, п. 11: the rollback returns them as they were).
# Every GOVLESS_* path above and here counts in the test mode only: govless.sh
# drops them otherwise (GOVLESS_KI_TEST=1 and not root).
KI_LE_DIR="${GOVLESS_KI_LE_DIR:-/etc/letsencrypt}"
KI_ACME_DIR="${GOVLESS_KI_ACME_DIR:-/var/www/certbot}"
KI_LELOG_DIR="${GOVLESS_KI_LELOG_DIR:-/var/log/letsencrypt}"
KI_LELIB_DIR="${GOVLESS_KI_LELIB_DIR:-/var/lib/letsencrypt}"
KI_NGINX_DEFAULT="${GOVLESS_KI_NGINX_DEFAULT:-/etc/nginx/sites-enabled/default}"
# W_LEFT (K14.2, K0 п. 8) lists every package the install added: the full dpkg
# list is saved before the install (state dir, pkgs-before). Installs made before
# that file existed fall back to this watch list.
KI_PKG_WATCH=(nginx certbot jq qrencode sqlite3 socat expect dnsutils git file curl openssl
              python3-venv python3-pip python3-aiohttp)
# Scratch files of an install (private runtime dir + legacy /tmp cleanup):
# client uuids, 3X-UI install log (panel login/password), certbot output,
# panel responses, session cookie, remove_everything's own logs (stand Н-5, Н-13).
KI_TMP_NAMES=(govless_clients.json govless_users_map.json govless_payload.json
              govless_xui_install.log govless_certbot.log govless_cookie.txt
              govless_login_resp.json govless_api_resp.json
              govless_remove_failures.log govless_remove_stderr.tmp)
KI_TMP_FILES=(/tmp/govless_clients.json /tmp/govless_users_map.json /tmp/govless_payload.json
              /tmp/govless_xui_install.log /tmp/govless_certbot.log /tmp/govless_cookie.txt
              /tmp/govless_login_resp.json /tmp/govless_api_resp.json
              /tmp/govless_remove_failures.log /tmp/govless_remove_stderr.tmp)
# What remove_everything leaves of a key install (stand Н-13): the tmpfiles rule
# and /run dir of the govless group, the audit-prune helper, the panel log.
KI_ROLLBACK_EXTRA=(/etc/tmpfiles.d/govless.conf /run/govless /usr/local/bin/govless-audit-prune /usr/local/bin/govless-xui-sync /var/log/x-ui)

ki_rc_for() {
    case "$1" in
        OK) echo 0 ;;
        E_USAGE) echo 64 ;;
        E_BUSY) echo 75 ;;
        E_INTERNAL) echo 1 ;;
        E_KEY_*|E_TERMS_REQUIRED|E_IID_CONFLICT|E_CONTRACT_VERSION|E_TAG_EXPIRED) echo 2 ;;
        *) echo 3 ;;
    esac
}

# ki_py <args…> — the helper, isolated (-I) and run from the work copy so a
# rollback that removes the installer tree cannot pull it from under us.
ki_py() { python3 -I "$KI_WORK/ki.py" "$@"; }

# ki_emit <status> <code> <detail-file|-> <changed 0|1> <replayed 0|1> <state-file|-> <rc>
ki_emit() {
    local out rc="$7"
    if ! out=$(ki_py result "${KI_TASK_FILE:--}" "$1" "$2" "$3" "$4" "$5" "$6"); then
        out='{"contract":1,"iid":null,"id":"govless","status":"failed","code":"E_INTERNAL","message":"goVLESS pro internal error.","detail":{},"changed":false,"replayed":false,"version":null,"ref":null,"mode":null,"domain":null,"ports":[],"exits":[],"access":[],"warnings":[]}'
        rc=1
    fi
    printf '%s\n' "$out" >&9
    ki_tmp_cleanup
    # No install of ours on the node (a refusal, nothing to roll back, a full
    # rollback): the lock file goes too (stand Н-13). We hold the lock; a run
    # that opened the file a moment ago gets E_BUSY or locks the unlinked inode
    # with nothing left to race over.
    [ "${KI_LOCKED:-0}" = 1 ] && [ ! -e "$KI_STATE" ] && rm -f "$KI_LOCK"
    [ -n "${KI_WORK:-}" ] && rm -rf "$KI_WORK"
    exit "$rc"
}

# ki_refuse <code> [detail-json] — a refusal, nothing on the node was changed.
# detail-json must be built from regex-checked values only.
ki_refuse() {
    local code="$1" f="$KI_WORK/detail.json"
    printf '{"detail":%s}\n' "${2:-{\}}" > "$f"
    log_error "key-install: ${code}"
    ki_emit refused "$code" "$f" 0 0 - "$(ki_rc_for "$code")"
}

# Python wrote {"code":…,"detail":…} into a file: refuse with it.
ki_refuse_file() {
    local f="$1" code
    code=$(sed -n '1s/^{"code":"\([A-Z0-9_]*\)".*/\1/p' "$f" 2>/dev/null || true)
    [ -n "$code" ] || code="E_INTERNAL"
    log_error "key-install: ${code}"
    ki_emit refused "$code" "$f" 0 0 - "$(ki_rc_for "$code")"
}

# Read KEY=VALUE lines from the helper into whitelisted globals.
ki_load_env() {
    local k v
    while IFS='=' read -r k v; do
        case "$k" in
            KI_IID|KI_LANG|KI_ADDR4|KI_ADDR6|KI_PKG_DIR|KI_REF|KI_VERSION|KI_MODE|KI_DOMAIN|KI_SITE|\
            KI_SNI|KI_TRANSPORT|KI_FP|KI_PANEL_PORT|KI_SUB_PORT|KI_TERMS_AT|KI_USERS_N|KI_TASK_SHA|\
            KI_XUI_TARBALL|KI_XUI_TAG|KI_SITE_DIR|KI_SITE_ID|\
            S_IID|S_SHA|S_STATE|S_MODE|S_VERSION|S_REF|S_DOMAIN|S_LANG|S_ADDR4|S_NGINX_BEFORE|S_NGINX_DEFAULT|\
            S_CERT_BEFORE|S_LE_BEFORE|S_LEACC_BEFORE|S_LELOG_BEFORE|S_LELIB_BEFORE|S_ACME_BEFORE|S_CERTBOT|\
            S_INSTALLER_BACKUP|S_WWW_BACKUP|S_PKGS_BEFORE|KU_IB|KU_N)
                printf -v "$k" '%s' "$v" ;;
        esac
    done < "$1"
}

# ki_state_read — 0: read; 1: no state; 2: a state file that cannot be read —
# never taken for "nothing installed" (stand Н-28).
ki_state_read() {
    [ -e "$KI_STATE" ] || [ -L "$KI_STATE" ] || return 1
    ki_py state "$KI_STATE" > "$KI_WORK/state.env" 2>/dev/null || return 2
    ki_load_env "$KI_WORK/state.env"
}

# ki_state_rm — the state goes last (Н-28): what lies beside state.json first,
# state.json only once that is gone. 0 = no state left.
ki_state_rm() {
    [ -e "$KI_STATE_DIR" ] || [ -L "$KI_STATE_DIR" ] || return 0
    find "$KI_STATE_DIR" -mindepth 1 -maxdepth 1 ! -name state.json -exec rm -rf {} + 2>/dev/null
    [ -z "$(find "$KI_STATE_DIR" -mindepth 1 -maxdepth 1 ! -name state.json 2>/dev/null)" ] \
        && rm -f "$KI_STATE" 2>/dev/null && rmdir "$KI_STATE_DIR" 2>/dev/null
    [ ! -e "$KI_STATE_DIR" ] && [ ! -L "$KI_STATE_DIR" ]
}

# ki_state_write <state> — all values are regex-checked, so printf is safe here.
ki_state_write() {
    local tmp="${KI_STATE}.tmp.$$"
    mkdir -p "$KI_STATE_DIR" && chmod 700 "$KI_STATE_DIR"
    printf '{"contract":1,"iid":"%s","task_sha256":"%s","state":"%s","mode":"%s","version":"%s","ref":"%s","domain":"%s","lang":"%s","addr4":"%s","nginx_before":"%s","nginx_default":"%s","cert_before":"%s","le_before":"%s","le_accounts_before":"%s","le_log_before":"%s","le_lib_before":"%s","acme_before":"%s","certbot_called":"%s","installer_backup":"%s","www_backup":"%s","pkgs_before":"%s"}\n' \
        "$S_IID" "$S_SHA" "$1" "$S_MODE" "$S_VERSION" "$S_REF" "$S_DOMAIN" "$S_LANG" "$S_ADDR4" \
        "$S_NGINX_BEFORE" "$S_NGINX_DEFAULT" "$S_CERT_BEFORE" "$S_LE_BEFORE" "$S_LEACC_BEFORE" \
        "$S_LELOG_BEFORE" "$S_LELIB_BEFORE" "$S_ACME_BEFORE" "$S_CERTBOT" \
        "$S_INSTALLER_BACKUP" "$S_WWW_BACKUP" "$S_PKGS_BEFORE" > "$tmp" \
        && chmod 600 "$tmp" && mv -f "$tmp" "$KI_STATE"
    S_STATE="$1"
}

ki_pkgs_installed() {
    local p out="" _st=""
    for p in "${KI_PKG_WATCH[@]}"; do
        _st=$(dpkg-query -W -f='${Status}' "$p" 2>/dev/null || true)
        [[ "$_st" == *"install ok installed"* ]] && out="${out:+$out,}$p"
    done
    printf '%s' "$out"
}

# Every installed package, one name per line.
ki_pkg_list() {
    dpkg-query -W -f='${db:Status-Abbrev}${Package}\n' 2>/dev/null | awk '$1 == "ii" { print $2 }' | sort -u
}

# Packages this install pulled in and the rollback left behind (K14.2 W_LEFT,
# K0 п. 8: all of them, as "pkg:<name>"). $KI_WORK/pkgs-before is the list saved
# before the install (ki_rollback_do keeps a copy: the state dir goes away).
ki_left_json() {
    if [ -s "$KI_WORK/pkgs-before" ]; then
        ki_pkg_list > "$KI_WORK/pkgs-now"
        ki_py wleft "$KI_WORK/pkgs-before" "$KI_WORK/pkgs-now" 2>/dev/null && return 0
    fi
    local now p first=1 out="["
    now=",$(ki_pkgs_installed),"
    for p in "${KI_PKG_WATCH[@]}"; do
        case "$now" in *",$p,"*) ;; *) continue ;; esac
        case ",${S_PKGS_BEFORE}," in *",$p,"*) continue ;; esac
        [ $first = 1 ] || out="$out,"
        out="$out\"pkg:$p\""; first=0
    done
    printf '%s]\n' "$out"
}

# Work dirs of key-install runs that are gone (killed: no trap ran). Called under
# the lock; a run that is still alive (its pid is in the name) is left alone.
ki_stale_work_rm() {
    local d pid
    for d in "$KI_RUN_DIR"/govless-ki.*; do
        [ -d "$d" ] && [ "$d" != "$KI_WORK" ] || continue
        pid="${d##*/govless-ki.}"; pid="${pid%%.*}"
        case "$pid" in ''|*[!0-9]*) ;; *) kill -0 "$pid" 2>/dev/null && continue ;; esac
        rm -rf "$d"
    done
}

# Panel login into x-ui.db through stdin (stand Н-10, K0 п. 8): never an argument.
# ki_xui_login <login> <password> [webBasePath]
ki_xui_login() {
    printf '%s\n%s\n%s\n' "$1" "$2" "${3:-}" | ki_py xuilogin "$XUI_DB" >/dev/null 2>&1
}

ki_listening() {   # ki_listening <port> — any TCP listener on it?
    ss -Hltn 2>/dev/null | awk -v p=":$1" '{ if (substr($4, length($4)-length(p)+1) == p) f=1 } END { exit !f }'
}

ki_progress() { log_step "key-install: $*"; }

# ── present product (K4 п. 17, K0 п. 6) — any trace of it ───────────────
_ki_nonempty() { [ -d "$1" ] && [ -n "$(ls -A "$1" 2>/dev/null)" ]; }
ki_product_present() {
    [ -f "$GOVLESS_CONFIG" ] || _ki_nonempty "$GOVLESS_DIR" || _ki_nonempty "$KI_INSTALL_DIR" \
        || [ -e "$KI_SHORTCUT" ] || [ -e /usr/local/bin/govlessctl ] \
        || [ -e "$XUI_BIN" ] || systemctl cat x-ui >/dev/null 2>&1 || [ -f /etc/systemd/system/x-ui.service ]
}

# ── Reality masking site for sni = "auto" ────────────────────────────────
# Exit nodes are abroad: the international list, never github.com (the dest is
# contacted by xray on behalf of probes), first one that answers TLS 1.3 + h2.
ki_pick_mask() {
    local d cand=()
    for d in "${INT_DOMAINS[@]}"; do
        case "$d" in *github*) continue ;; esac
        cand+=("$d")
    done
    local n=0
    for d in $(printf '%s\n' "${cand[@]}" | shuf); do
        if test_reality_domain "$d"; then printf '%s' "$d"; return 0; fi
        n=$((n + 1)); [ "$n" -ge 6 ] && break
    done
    printf '%s' "${cand[0]}"   # curated list: trusted even if the probe is throttled
}

# ── rollback core (key-rollback, and after a failed key-install) ─────────
# Removes only what the install with this iid created. Returns 0 when the node
# is back to its state before the install (system packages aside), 1 otherwise;
# KI_LEFT gets a JSON list of what is still there.
# Certificates in Let's Encrypt other than this install's (live/ or renewal/)?
ki_le_foreign() {
    local f n
    for f in "$KI_LE_DIR"/live/* "$KI_LE_DIR"/renewal/*.conf; do
        [ -e "$f" ] || [ -L "$f" ] || continue
        n="${f##*/}"
        case "$n" in README|"$S_DOMAIN"|"${S_DOMAIN}.conf") continue ;; esac
        return 0
    done
    return 1
}

# ki_left_add <path> — a leftover path as "dir:<path>" or "file:<path>" (K0 п. 10).
ki_left_add() {
    if [ -d "$1" ] && [ ! -L "$1" ]; then left+=("dir:$1")
    elif [ -e "$1" ] || [ -L "$1" ]; then left+=("file:$1"); fi
}

ki_rollback_do() {
    ki_progress "rollback ${S_IID}"
    KI_WLEFT_EXTRA=()
    # Stand Н-28 (K0 п. 11): from here until the node is verified clean the state
    # says the rollback is incomplete — one that is killed or stops short is
    # redone by the next key-rollback, run by our own command: that command, its
    # code and the state go last, and only when nothing else is left (the
    # package tree is the fallback entry).
    # Backups of what was here before stay in the state dir meanwhile. One that an
    # earlier, incomplete attempt has already put back is in place again: it goes
    # aside once more, or the removal below would take it.
    [ -n "$S_WWW_BACKUP" ] && S_WWW_BACKUP="${KI_STATE_DIR}/www-before"
    [ -n "$S_INSTALLER_BACKUP" ] && S_INSTALLER_BACKUP="${KI_STATE_DIR}/installer-before"
    ki_state_write rollback_failed 2>/dev/null
    if [ -n "$S_WWW_BACKUP" ] && [ ! -e "$S_WWW_BACKUP" ] && [ -d "$WEBSITE_ROOT" ] \
            && [ ! -e "$WEBSITE_ROOT/.govless-owned" ]; then
        mv "$WEBSITE_ROOT" "$S_WWW_BACKUP" 2>/dev/null
    fi
    if [ -n "$S_INSTALLER_BACKUP" ] && [ ! -e "$S_INSTALLER_BACKUP" ] && [ ! -L "$S_INSTALLER_BACKUP" ] \
            && { [ -e "$KI_INSTALL_DIR" ] || [ -L "$KI_INSTALL_DIR" ]; } && [ ! -e "$KI_INSTALL_DIR/.gopack-ref" ]; then
        mv "$KI_INSTALL_DIR" "$S_INSTALLER_BACKUP" 2>/dev/null
    fi
    # The certificate is this install's only if the domain had none before (K0
    # п. 10); someone else's is hidden from remove_everything, which would
    # otherwise run `certbot delete` on it. certbot itself runs only if this
    # install called it (K0 п. 11, № 17): where only a person did, its log and
    # work dirs are theirs and stay untouched — the files go by hand.
    local our_cert=0 le_rm=0 le_foreign=0
    [ "$S_CERT_BEFORE" != "1" ] && [ -n "$S_DOMAIN" ] && our_cert=1
    if [ "$S_CERT_BEFORE" = "1" ] && [ -f "$GOVLESS_CONFIG" ] && command -v jq >/dev/null 2>&1; then
        config_set domain "" 2>/dev/null || true
    elif [ "$our_cert" = 1 ]; then
        if [ "$S_CERTBOT" = 1 ] && command -v certbot >/dev/null 2>&1; then
            certbot delete --cert-name "$S_DOMAIN" --non-interactive >/dev/null 2>&1 || true
        fi
        rm -rf "$KI_LE_DIR/live/$S_DOMAIN" "$KI_LE_DIR/archive/$S_DOMAIN" \
               "$KI_LE_DIR/renewal/${S_DOMAIN}.conf" 2>/dev/null
    fi
    # The package list for W_LEFT, read after the state is gone.
    [ -s "$KI_STATE_DIR/pkgs-before" ] && cp "$KI_STATE_DIR/pkgs-before" "$KI_WORK/pkgs-before" 2>/dev/null
    # The same removal the menu does («Удалить всё»), without questions — but
    # our command, its code and the state stay: they go last, below.
    KI_RM_KEEP_SELF=1 remove_everything >/dev/null 2>&1 || true
    rm -f /etc/nginx/snippets/govless-webapp.conf \
          "$KI_LE_DIR/renewal-hooks/deploy/govless-restart.sh" 2>/dev/null
    # K0 п. 10: Let's Encrypt that was not here before goes as a whole (unless
    # someone has put a certificate of their own there since); one that was
    # keeps the certbot account — named in W_LEFT if this install made it (п. 11):
    # it called certbot (№ 17), and there was no account before.
    [ -d "$KI_LE_DIR" ] && ki_le_foreign && le_foreign=1
    if [ "$our_cert" = 1 ] && [ -d "$KI_LE_DIR" ]; then
        if [ "$S_LE_BEFORE" = "0" ] && [ "$le_foreign" = 0 ]; then
            le_rm=1
            rm -rf "$KI_LE_DIR" 2>/dev/null
        elif [ -d "$KI_LE_DIR/accounts" ] && [ "$S_LEACC_BEFORE" = "0" ] && [ "$S_CERTBOT" = 1 ]; then
            KI_WLEFT_EXTRA+=("dir:$KI_LE_DIR/accounts")
        fi
    fi
    # The ACME webroot and certbot's log and work dirs (Н-27: domains and the
    # account URL in its log) that were not here before; ones that were stay.
    # With someone else's certificate in Let's Encrypt the log and work dirs
    # are its certbot's too (records, .certbot.lock): kept, and named in W_LEFT
    # only if this install called certbot as well (K0 п. 11, № 17) — if only a
    # person did, they are not ours to name. The rollback is still complete.
    if [ -n "$S_DOMAIN" ]; then
        [ "$S_ACME_BEFORE" = "0" ] && rm -rf "$KI_ACME_DIR" 2>/dev/null
        if [ "$le_foreign" = 1 ]; then
            if [ "$S_CERTBOT" = 1 ]; then
                [ "$S_LELOG_BEFORE" = "0" ] && [ -d "$KI_LELOG_DIR" ] && KI_WLEFT_EXTRA+=("dir:$KI_LELOG_DIR")
                [ "$S_LELIB_BEFORE" = "0" ] && [ -d "$KI_LELIB_DIR" ] && KI_WLEFT_EXTRA+=("dir:$KI_LELIB_DIR")
            fi
        else
            [ "$S_LELOG_BEFORE" = "0" ] && rm -rf "$KI_LELOG_DIR" 2>/dev/null
            [ "$S_LELIB_BEFORE" = "0" ] && rm -rf "$KI_LELIB_DIR" 2>/dev/null
        fi
    fi
    [ -n "$S_ADDR4" ] && rm -f "/root/cert/ip/${S_ADDR4}.crt" "/root/cert/ip/${S_ADDR4}.key" 2>/dev/null
    rmdir /root/cert/ip /root/cert 2>/dev/null || true
    rm -f "${KI_PORTS_DIR}/govless.json" 2>/dev/null
    rmdir "$KI_PORTS_DIR" 2>/dev/null || true
    # Stand Н-13 (K0 п. 8): the user and group of the product (www-data is in the
    # group), its tmpfiles rule, /run dir, helper and the panel log; scratch files
    # in /tmp, including those of a killed install, and its work directories.
    getent passwd govless >/dev/null 2>&1 && userdel govless >/dev/null 2>&1
    getent group govless >/dev/null 2>&1 && groupdel govless >/dev/null 2>&1
    rm -rf "${KI_ROLLBACK_EXTRA[@]}" 2>/dev/null
    local _krt="" _kn
    _krt=$(_gv_runtime_dir 2>/dev/null || true)
    if [ -n "$_krt" ]; then
        for _kn in "${KI_TMP_NAMES[@]}"; do rm -f "${_krt}/${_kn}" 2>/dev/null || true; done
    fi
    rm -f "${KI_TMP_FILES[@]}" 2>/dev/null
    ki_stale_work_rm
    # nginx back to how it was: absent → off (the package stays, W_LEFT);
    # present → its default site back, and running only if it was running.
    if [ "$S_NGINX_BEFORE" = "0" ]; then
        systemctl disable --now nginx >/dev/null 2>&1 || true
    else
        # Its default site as it was — a link or a file (K0 п. 10), saved at install.
        if [ "$S_NGINX_DEFAULT" = "1" ] && [ ! -e "$KI_NGINX_DEFAULT" ] && [ ! -L "$KI_NGINX_DEFAULT" ]; then
            if [ -e "$KI_STATE_DIR/nginx-default" ] || [ -L "$KI_STATE_DIR/nginx-default" ]; then
                cp -a "$KI_STATE_DIR/nginx-default" "$KI_NGINX_DEFAULT" 2>/dev/null || true
            elif [ -f /etc/nginx/sites-available/default ]; then
                ln -s /etc/nginx/sites-available/default "$KI_NGINX_DEFAULT" 2>/dev/null || true
            fi
        fi
        if [ "$S_NGINX_BEFORE" = "2" ]; then
            systemctl restart nginx >/dev/null 2>&1 || true
        else
            systemctl stop nginx >/dev/null 2>&1 || true
        fi
    fi
    if [ -n "$S_WWW_BACKUP" ] && [ -d "$S_WWW_BACKUP" ]; then
        rm -rf "$WEBSITE_ROOT" && mv "$S_WWW_BACKUP" "$WEBSITE_ROOT"
    fi
    systemctl daemon-reload >/dev/null 2>&1 || true

    # Verify (K14.2): nothing this install created is left — services, listeners,
    # directories and files, the certificate. Strings of `left` (K0 п. 7, п. 10):
    # dir:<path>, file:<path>, cert:<domain>, port:tcp/<n>; and service:<unit>,
    # user:govless, group:govless.
    local left=() p
    systemctl is-active --quiet x-ui 2>/dev/null && left+=("service:x-ui")
    systemctl is-active --quiet govlessctl 2>/dev/null && left+=("service:govlessctl")
    for p in "$XUI_DIR" "$GOVLESS_DIR" /etc/x-ui "${KI_PORTS_DIR}/govless.json" "$CREDENTIALS_FILE" \
             "$NGINX_SITE_CONF" "$NGINX_SITE_LINK" \
             "$KI_LE_DIR/renewal-hooks/deploy/govless-restart.sh" "${KI_ROLLBACK_EXTRA[@]}"; do
        ki_left_add "$p"
    done
    [ -n "$S_ADDR4" ] && { ki_left_add "/root/cert/ip/${S_ADDR4}.crt"; ki_left_add "/root/cert/ip/${S_ADDR4}.key"; }
    if [ "$our_cert" = 1 ] && { [ -e "$KI_LE_DIR/live/$S_DOMAIN" ] || [ -e "$KI_LE_DIR/archive/$S_DOMAIN" ] \
            || [ -e "$KI_LE_DIR/renewal/${S_DOMAIN}.conf" ]; }; then
        left+=("cert:$S_DOMAIN")
    fi
    [ "$le_rm" = 1 ] && ki_left_add "$KI_LE_DIR"
    if [ -n "$S_DOMAIN" ]; then
        [ "$S_ACME_BEFORE" = "0" ] && ki_left_add "$KI_ACME_DIR"
        if [ "$le_foreign" = 0 ]; then
            [ "$S_LELOG_BEFORE" = "0" ] && ki_left_add "$KI_LELOG_DIR"
            [ "$S_LELIB_BEFORE" = "0" ] && ki_left_add "$KI_LELIB_DIR"
        fi
    fi
    # A site backup not back in place yet: our files are still where it
    # belongs, and the state (which holds it) stays for the next attempt.
    [ -n "$S_WWW_BACKUP" ] && [ -e "$S_WWW_BACKUP" ] && left+=("dir:$WEBSITE_ROOT")
    getent passwd govless >/dev/null 2>&1 && left+=("user:govless")
    getent group govless >/dev/null 2>&1 && left+=("group:govless")
    for p in 443 62789; do ki_listening "$p" && left+=("port:tcp/$p"); done
    [ "$S_NGINX_BEFORE" != "2" ] && ki_listening 80 && left+=("port:tcp/80")
    # Nothing else left: now, and only now, our code, then our command (kept
    # while the code is not gone), the installer dir that was here before back
    # in place, and the state last (K0 п. 11). Whatever of them cannot go is
    # named, and the rollback is incomplete.
    if [ ${#left[@]} -eq 0 ]; then
        rm -rf "$KI_INSTALL_DIR" 2>/dev/null
        if [ ! -e "$KI_INSTALL_DIR" ] && [ ! -L "$KI_INSTALL_DIR" ]; then
            rm -f "$KI_SHORTCUT" 2>/dev/null
            if [ -n "$S_INSTALLER_BACKUP" ] && { [ -e "$S_INSTALLER_BACKUP" ] || [ -L "$S_INSTALLER_BACKUP" ]; }; then
                mv "$S_INSTALLER_BACKUP" "$KI_INSTALL_DIR" 2>/dev/null
            fi
        fi
        if [ -n "$S_INSTALLER_BACKUP" ]; then
            { [ -e "$S_INSTALLER_BACKUP" ] || [ -L "$S_INSTALLER_BACKUP" ]; } && left+=("dir:$KI_INSTALL_DIR")
        else
            ki_left_add "$KI_INSTALL_DIR"
        fi
        ki_left_add "$KI_SHORTCUT"
        [ ${#left[@]} -eq 0 ] && ki_state_rm && return 0
        [ ${#left[@]} -eq 0 ] && left+=("dir:$KI_STATE_DIR")
    fi
    KI_LEFT="$(printf '%s\n' "${left[@]}" | python3 -I -c 'import json,sys; print(json.dumps(list(dict.fromkeys(l for l in sys.stdin.read().split("\n") if l)), separators=(",", ":")))' 2>/dev/null || echo '[]')"
    ki_state_write rollback_failed 2>/dev/null
    return 1
}

# A step failed after changes began: roll back, then report (K10: rc 4 or 5).
ki_fail() {
    local step="$1" st="$KI_WORK/st.json" df="$KI_WORK/detail.json"
    log_error "key-install: step ${step} failed — rolling back"
    local rc=5
    ki_rollback_do && rc=4
    printf '{"detail":{"product":"govless","step":"%s"}}\n' "$step" > "$df"
    printf '{"warnings":[%s]}\n' "$(ki_w_left)" > "$st"
    ki_emit failed E_INSTALL_FAILED "$df" 1 0 "$st" "$rc"
}

ki_w_left() {
    local left x; left=$(ki_left_json)
    left="${left:-[]}"
    # Left on purpose besides packages (K0 п. 10), fixed strings: the certbot account.
    for x in ${KI_WLEFT_EXTRA[@]+"${KI_WLEFT_EXTRA[@]}"}; do
        if [ "$left" = "[]" ]; then left="[\"$x\"]"; else left="${left%]},\"$x\"]"; fi
    done
    [ "$left" = "[]" ] && return 0
    printf '{"code":"W_LEFT","message":"%s","detail":{"left":%s}}' \
        "$( [ "${KI_LANG:-$S_LANG}" = ru ] && echo 'После отката оставлено то, чем могут пользоваться другие программы.' || echo 'Left after the rollback: what other software may use.')" "$left"
}

# Clients named after task users (K9.1: one exit per users[], same order).
# api_create_*_inbound read them from $(_gv_runtime_dir); ki_tmp_cleanup removes them (Н-5).
ki_make_clients() {
    KI_TMP_MADE=1
    local _rt
    _rt=$(_gv_runtime_dir) || return 1
    ki_py clients "$KI_TASK_FILE" "$XUI_TRANSPORT" "$KI_WORK/clients.json" "$KI_WORK/users_map.json" || return 1
    local _ctmp _utmp
    _ctmp=$(mktemp "${_rt}/.govless_clients.XXXXXX") || return 1
    _utmp=$(mktemp "${_rt}/.govless_users_map.XXXXXX") || { rm -f "$_ctmp"; return 1; }
    chmod 600 "$_ctmp" "$_utmp" 2>/dev/null || true
    if cp "$KI_WORK/clients.json" "$_ctmp" && cp "$KI_WORK/users_map.json" "$_utmp" \
       && _gv_atomic_replace "$_ctmp" "${_rt}/govless_clients.json" \
       && _gv_atomic_replace "$_utmp" "${_rt}/govless_users_map.json"; then
        return 0
    fi
    rm -f "$_ctmp" "$_utmp" 2>/dev/null || true
    return 1
}

# 3X-UI's default xray template, from its own API (used when none is stored).
ki_fetch_xray_default() {
    local _rt
    _rt=$(_gv_runtime_dir) || return 1
    local cookie_file="${2:-${_rt}/govless_cookie.txt}"
    _api_cfg "${API_BASE}/panel/api/xray/getDefaultJsonConfig" \
        | curl -q -sk -K - -m 20 -b "$cookie_file" -o "$1" 2>/dev/null \
        || : > "$1"
}

# Scratch files of this install with client uuids / certbot output (stand Н-5).
# Only ours: on a refusal they may belong to a menu session running alongside.
ki_tmp_cleanup() {
    [ "${KI_TMP_MADE:-0}" = 1 ] || return 0
    local _krt="" _kn
    _krt=$(_gv_runtime_dir 2>/dev/null || true)
    if [ -n "$_krt" ]; then
        for _kn in "${KI_TMP_NAMES[@]}"; do rm -f "${_krt}/${_kn}" 2>/dev/null || true; done
    fi
    rm -f "${KI_TMP_FILES[@]}" 2>/dev/null
}

# ═══════════════════════════════════════════════════════════════════════
ki_install() {
    KI_TASK_FILE="$KI_WORK/task.json"
    if ! ki_py validate "$KI_TASK_FILE" > "$KI_WORK/env" 2>/dev/null; then
        [ -s "$KI_WORK/env" ] && ki_refuse_file "$KI_WORK/env"
        ki_refuse E_INTERNAL
    fi
    ki_load_env "$KI_WORK/env"
    load_language "$KI_LANG"
    [ "$(id -u)" -eq 0 ] || ki_refuse E_NOT_ROOT

    exec 8>"$KI_LOCK" && flock -n 8 || ki_refuse E_BUSY
    KI_LOCKED=1
    ki_stale_work_rm

    # K4 п. 12 / K14.1 — the same iid: replay, or conflict, or a pending rollback.
    local srd=0
    ki_state_read || srd=$?
    [ "$srd" = 2 ] && ki_refuse E_INTERNAL
    if [ "$srd" = 0 ]; then
        if [ "$S_IID" = "$KI_IID" ]; then
            [ "$S_SHA" = "$KI_TASK_SHA" ] || ki_refuse E_IID_CONFLICT "{\"iid\":\"$KI_IID\"}"
            [ "$S_STATE" = "ok" ] || ki_refuse E_ROLLBACK_PENDING "{\"iid\":\"$KI_IID\"}"
            ki_replay
        fi
        [ "$S_STATE" = "ok" ] || ki_refuse E_ROLLBACK_PENDING "{\"iid\":\"$S_IID\"}"
        ki_refuse E_PRODUCT_PRESENT \
            "{\"product\":\"govless\",\"version\":\"${S_VERSION}\",\"mode\":\"${S_MODE}\"}"
    fi
    # K4 п. 16, K5.1/K5.3/K0 — the 3X-UI archive and the site come from the package.
    if ! KI_ARCH="$(get_arch)" ki_py pkgcheck "$KI_TASK_FILE" "$SCRIPT_DIR" "$KI_WORK" > "$KI_WORK/pkg.env" 2>/dev/null; then
        [ -s "$KI_WORK/pkg.env" ] && ki_refuse_file "$KI_WORK/pkg.env"
        ki_refuse E_INTERNAL
    fi
    ki_load_env "$KI_WORK/pkg.env"
    # K4 п. 17 — goVLESS (or Lite, or a bare 3X-UI panel) is already here.
    if ki_product_present; then
        ki_py present "$GOVLESS_CONFIG" > "$KI_WORK/present.json" 2>/dev/null \
            || printf '{"product":"govless","version":null,"mode":null}' > "$KI_WORK/present.json"
        ki_refuse E_PRODUCT_PRESENT "$(cat "$KI_WORK/present.json")"
    fi
    # K4 п. 18 — every port from K11.1, by `ss` and the registry K11.2.
    ss -Hltnp > "$KI_WORK/ss.txt" 2>/dev/null || : > "$KI_WORK/ss.txt"
    local extra=""
    if ! detect_443_conflict && [ "$GV_443_KIND" = "service" ]; then
        extra="${GV_443_CONFLICT%% *}"
    fi
    ki_py portcheck "$KI_TASK_FILE" "$KI_WORK/ss.txt" "$KI_PORTS_DIR" "$extra" > "$KI_WORK/port.json" 2>/dev/null \
        || ki_refuse E_INTERNAL
    [ -s "$KI_WORK/port.json" ] && ki_refuse E_PORT_BUSY "$(cat "$KI_WORK/port.json")"

    # ── changes start here ──────────────────────────────────────────────
    _gv_pause_apt_background
    S_IID="$KI_IID"; S_SHA="$KI_TASK_SHA"; S_MODE="$KI_MODE"; S_VERSION="$GOVLESS_VERSION"
    S_REF="$KI_REF"; S_DOMAIN="$KI_DOMAIN"; S_LANG="$KI_LANG"; S_ADDR4="$KI_ADDR4"
    S_NGINX_BEFORE=0; S_NGINX_DEFAULT=0
    if command -v nginx >/dev/null 2>&1; then
        S_NGINX_BEFORE=1
        systemctl is-active --quiet nginx 2>/dev/null && S_NGINX_BEFORE=2
        { [ -e "$KI_NGINX_DEFAULT" ] || [ -L "$KI_NGINX_DEFAULT" ]; } && S_NGINX_DEFAULT=1
    fi
    S_CERT_BEFORE=0; [ -n "$KI_DOMAIN" ] && [ -d "$KI_LE_DIR/live/$KI_DOMAIN" ] && S_CERT_BEFORE=1
    S_LE_BEFORE=0; { [ -e "$KI_LE_DIR" ] || [ -L "$KI_LE_DIR" ]; } && S_LE_BEFORE=1
    S_LEACC_BEFORE=0; { [ -e "$KI_LE_DIR/accounts" ] || [ -L "$KI_LE_DIR/accounts" ]; } && S_LEACC_BEFORE=1
    S_LELOG_BEFORE=0; { [ -e "$KI_LELOG_DIR" ] || [ -L "$KI_LELOG_DIR" ]; } && S_LELOG_BEFORE=1
    S_LELIB_BEFORE=0; { [ -e "$KI_LELIB_DIR" ] || [ -L "$KI_LELIB_DIR" ]; } && S_LELIB_BEFORE=1
    S_ACME_BEFORE=0; { [ -e "$KI_ACME_DIR" ] || [ -L "$KI_ACME_DIR" ]; } && S_ACME_BEFORE=1
    S_CERTBOT=0
    S_PKGS_BEFORE="$(ki_pkgs_installed)"
    S_INSTALLER_BACKUP=""; S_WWW_BACKUP=""
    ki_state_write installing || ki_refuse E_INTERNAL
    ki_pkg_list > "$KI_STATE_DIR/pkgs-before" 2>/dev/null; chmod 600 "$KI_STATE_DIR/pkgs-before" 2>/dev/null
    # nginx's default site goes away for ours; the rollback puts back this copy
    # (a link stays a link, a file a file — K0 п. 10).
    if [ "$S_NGINX_DEFAULT" = "1" ]; then
        cp -a "$KI_NGINX_DEFAULT" "$KI_STATE_DIR/nginx-default" || ki_fail self
    fi
    # Our own cleanup (and a pre-existing site) must survive remove_everything.
    if [ -d "$WEBSITE_ROOT" ] && [ ! -e "$WEBSITE_ROOT/.govless-owned" ] && [ -n "$(ls -A "$WEBSITE_ROOT" 2>/dev/null)" ]; then
        S_WWW_BACKUP="${KI_STATE_DIR}/www-before"
        # Under a temporary name first: a half-made copy is never taken for the backup.
        rm -rf "${S_WWW_BACKUP}.tmp"
        cp -a "$WEBSITE_ROOT" "${S_WWW_BACKUP}.tmp" && mv "${S_WWW_BACKUP}.tmp" "$S_WWW_BACKUP" || ki_fail self
        ki_state_write installing
    fi

    # Server address = the node address from the task, never a lookup service.
    get_server_ip() { printf '%s\n' "$KI_ADDR4"; }

    ki_progress "self"
    local src; src="$(cd "$SCRIPT_DIR" && pwd -P)"
    if [ "$src" != "$(cd "$KI_INSTALL_DIR" 2>/dev/null && pwd -P)" ]; then
        if [ -e "$KI_INSTALL_DIR" ]; then
            S_INSTALLER_BACKUP="${KI_STATE_DIR}/installer-before"
            mv "$KI_INSTALL_DIR" "$S_INSTALLER_BACKUP" || ki_fail self
        fi
        ki_state_write installing
        rm -rf "${KI_INSTALL_DIR}.new.$$"
        cp -a "$src" "${KI_INSTALL_DIR}.new.$$" && mv "${KI_INSTALL_DIR}.new.$$" "$KI_INSTALL_DIR" || ki_fail self
    fi
    printf '%s\n' "$KI_REF" > "$KI_INSTALL_DIR/.gopack-ref"
    local _ki_sha=""
    if [ -f "$src/.install-source" ]; then
        _ki_sha=$(sed -n 's/^[[:space:]]*sha=\([0-9a-f]\{40\}\)[[:space:]]*$/\1/p' "$src/.install-source" 2>/dev/null | awk 'NR==1{print; exit}') || _ki_sha=""
    fi
    if [ -z "$_ki_sha" ] && [[ "${GOVLESS_COMMIT_SHA:-}" =~ ^[0-9a-f]{40}$ ]]; then
        _ki_sha="$GOVLESS_COMMIT_SHA"
    fi
    if [[ "$_ki_sha" =~ ^[0-9a-f]{40}$ ]]; then
        printf 'branch=%s\nsha=%s\nrepo=potap1978/go-all\n' "$KI_REF" "$_ki_sha" > "$KI_INSTALL_DIR/.install-source"
    else
        printf 'branch=%s\nrepo=potap1978/go-all\n' "$KI_REF" > "$KI_INSTALL_DIR/.install-source"
    fi
    chmod 644 "$KI_INSTALL_DIR/.gopack-ref" "$KI_INSTALL_DIR/.install-source" 2>/dev/null || true
    printf '#!/bin/bash\nexec bash "%s/govless.sh" "$@"\n' "$KI_INSTALL_DIR" > "$KI_SHORTCUT" \
        && chmod 755 "$KI_SHORTCUT" || ki_fail self

    ki_progress "terms"
    mkdir -p "$GOVLESS_DIR" && chmod 755 "$GOVLESS_DIR"
    date -u -d "@${KI_TERMS_AT}" +%Y-%m-%dT%H:%M:%SZ > "${GOVLESS_DIR}/.disclaimer-accepted" 2>/dev/null \
        || date -u +%Y-%m-%dT%H:%M:%SZ > "${GOVLESS_DIR}/.disclaimer-accepted"
    save_language "$KI_LANG"
    LANG_CODE="$KI_LANG"

    ki_progress "deps"
    install_dependencies || ki_fail deps
    preflight_deps || ki_fail deps
    init_state_db 2>/dev/null || true

    XUI_BRANCH="new"; XUI_INSTALL_VERSION="$KI_XUI_TAG"
    XUI_TRANSPORT="$KI_TRANSPORT"; XUI_FP="$KI_FP"
    local mask=""
    if [ "$KI_MODE" = "pro" ]; then
        ki_progress "site"
        install_nginx || ki_fail site
        install_certbot || ki_fail site
        deploy_template_to_nginx "$KI_SITE_DIR" "$KI_SITE_ID" || ki_fail site
        KI_TMP_MADE=1
        # K0 п. 11 (№ 17): in the state before certbot runs — its log, work dir and
        # account are this install's to name only if it called certbot. Not
        # written → certbot is not called.
        S_CERTBOT=1
        ki_state_write installing || { S_CERTBOT=0; ki_fail cert; }
        obtain_ssl_certificate "$KI_DOMAIN" "" || ki_fail cert
        # K0 п. 10: Let's Encrypt or a failed install — never a self-signed
        # certificate in pro (the panel would fall back to one without these).
        { [ -s "$KI_LE_DIR/live/$KI_DOMAIN/fullchain.pem" ] && [ -s "$KI_LE_DIR/live/$KI_DOMAIN/privkey.pem" ]; } \
            || ki_fail cert
        generate_nginx_pro_config "$KI_DOMAIN" || ki_fail site
        nginx -t >/dev/null 2>&1 && systemctl restart nginx || ki_fail site
        setup_ssl_auto_renewal
        config_set "site_template" "$KI_SITE_ID"
    else
        ki_progress "site"
        setup_lite_nginx || ki_fail site
        if [ "$KI_SNI" = "auto" ]; then mask="$(ki_pick_mask)"; else mask="$KI_SNI"; fi
        valid_domain "$mask" || ki_fail sni
    fi

    ki_progress "xui"
    KI_TMP_MADE=1
    XUI_LOCAL_TARBALL="$KI_XUI_TARBALL" XUI_PANEL_PORT="$KI_PANEL_PORT" install_3xui || ki_fail xui

    ki_progress "panel"
    extract_credentials
    [ "$XUI_PORT" = "$KI_PANEL_PORT" ] || ki_fail panel
    config_set "mode" "$KI_MODE"
    config_set "server_ip" "$KI_ADDR4"
    config_set "sub_port" "$KI_SUB_PORT"
    if [ "$KI_MODE" = "pro" ]; then
        config_set "domain" "$KI_DOMAIN"
        configure_panel_tls "$KI_LANG" "$KI_ADDR4" "$KI_DOMAIN" || ki_fail panel
        configure_sub_server "pro" "$KI_DOMAIN" || ki_fail panel
    else
        config_set "mask_domain" "$mask"
        GOVLESS_PANEL_CERT_SELFSIGNED=1 configure_panel_tls "$KI_LANG" "$KI_ADDR4" "" || ki_fail panel
    fi
    [ "$(config_get sub_port "")" = "$KI_SUB_PORT" ] || ki_fail panel
    save_credentials
    # The plaintext login now lives in the credentials file (0600) only.
    local _krt=""
    _krt=$(_gv_runtime_dir 2>/dev/null || true)
    [ -n "$_krt" ] && rm -f "${_krt}/govless_xui_install.log" 2>/dev/null || true
    rm -f /tmp/govless_xui_install.log 2>/dev/null || true
    setup_api_base
    if ! { wait_for_api 90 && api_login_with_retry; }; then
        if [ "${LAST_API_LOGIN_HTTP_CODE:-000}" = "200" ] && ! _xui_2fa_enabled; then
            { recover_panel_login && { load_credentials 2>/dev/null || true; } && setup_api_base && api_login_with_retry; } || ki_fail panel
        else
            ki_fail panel
        fi
    fi
    # K0 п. 3, stand Н-3: xray API on 127.0.0.1:62789 and no metrics listener
    # (127.0.0.1:11111) — only the ports of K11.1 listen. Applied by the x-ui
    # restart of the inbound step.
    ki_fetch_xray_default "$KI_WORK/xray-default.json"
    ki_py xraytpl "$XUI_DB" "$KI_WORK/xray-default.json" || ki_fail xray

    ki_progress "inbound"
    ki_make_clients || ki_fail inbound
    local _try _ok=false
    if [ "$KI_MODE" = "pro" ]; then
        api_create_tls_inbound "$KI_DOMAIN" "$KI_LE_DIR/live/${KI_DOMAIN}/fullchain.pem" \
            "$KI_LE_DIR/live/${KI_DOMAIN}/privkey.pem" || ki_fail inbound
        for _try in 1 2 3; do
            systemctl restart x-ui 2>/dev/null || true; sleep 3
            if tls_inbound_serving; then _ok=true; break; fi
        done
    else
        generate_reality_keypair || ki_fail inbound
        # v2.9.4 API may report failure on a committed row — judge by the result.
        api_create_reality_inbound "$mask" || true
        for _try in 1 2 3; do
            systemctl restart x-ui 2>/dev/null || true; sleep 3
            if reality_inbound_serving; then _ok=true; break; fi
        done
    fi
    $_ok || ki_fail inbound

    ki_progress "config"
    config_set "transport" "$XUI_TRANSPORT"
    config_set "fingerprint" "$XUI_FP"
    config_set fp_offer_done "1"
    config_set "xui_branch" "$XUI_BRANCH"
    [ -n "$XUI_INSTALL_VERSION" ] && config_set "xui_version" "$XUI_INSTALL_VERSION"
    config_set "email" ""
    config_set_int "port" 443
    config_set_int "users_count" "$KI_USERS_N"
    config_set "version" "$GOVLESS_VERSION"
    config_set_int "schema" "$GOVLESS_SCHEMA"
    config_set "installed_at" "$(date -Iseconds)"
    config_set "install_iid" "$KI_IID"
    if [ "$KI_MODE" = "lite" ]; then
        # The private key on stdin, never on a command line (stand Н-10).
        if [ -n "${REALITY_PRIVATE_KEY:-}" ]; then
            ki_py cfgset "$GOVLESS_CONFIG" reality_private_key <<<"$REALITY_PRIVATE_KEY" >/dev/null 2>&1 || ki_fail config
        fi
        [ -n "${REALITY_PUBLIC_KEY:-}" ] && config_set "reality_public_key" "$REALITY_PUBLIC_KEY"
    fi

    ki_progress "govlessctl"
    GOVLESS_PHASEA_CTL_ONLY=1 bash "$KI_INSTALL_DIR/phase-a/systemd/install/install_phase_a.sh" || ki_fail govlessctl
    systemctl is-active --quiet govlessctl 2>/dev/null || ki_fail govlessctl

    ki_progress "registry"
    mkdir -p "$KI_PORTS_DIR" && chmod 755 "$KI_PORTS_DIR"
    ki_py ports "$KI_TASK_FILE" > "${KI_PORTS_DIR}/.govless.json.tmp" \
        && chmod 644 "${KI_PORTS_DIR}/.govless.json.tmp" \
        && mv -f "${KI_PORTS_DIR}/.govless.json.tmp" "${KI_PORTS_DIR}/govless.json" || ki_fail registry

    ki_progress "verify"
    local p _w
    for p in 443 80 "$KI_PANEL_PORT" "$KI_SUB_PORT" 62789; do
        for _w in 1 2 3 4 5 6 7 8 9 10; do ki_listening "$p" && break; sleep 3; done
        ki_listening "$p" || ki_fail verify
    done
    ss -Hltn 2>/dev/null | awk '$4 == "127.0.0.1:62789" {found=1} END {exit !found}' || ki_fail verify
    # 3X-UI xray metrics must be off (Н-3): no xray listener on 11111.
    ss -Hltnp 2>/dev/null | awk '$4 ~ /:11111$/ && /"xray/ {found=1} END {exit !found}' && ki_fail verify
    ki_state_write ok
    ki_result_ok 1 0
}

# The result of a finished install: exits and the panel login re-read from x-ui.
ki_result_ok() {
    local st="$KI_WORK/st.json"
    printf '{"with_exits":true,"db":"%s","config":"%s","creds":"%s","version":"%s"%s}\n' \
        "$XUI_DB" "$GOVLESS_CONFIG" "$CREDENTIALS_FILE" "$S_VERSION" \
        "$( [ "$2" = 1 ] && printf ',"msg":"OK_REPLAY"')" > "$st"
    if ! ki_py result "$KI_TASK_FILE" ok OK - "$1" "$2" "$st" > "$KI_WORK/out.json" 2>/dev/null; then
        [ "$2" = 1 ] && ki_refuse E_INTERNAL
        ki_fail verify
    fi
    printf '%s\n' "$(cat "$KI_WORK/out.json")" >&9
    ki_tmp_cleanup
    rm -rf "$KI_WORK"
    exit 0
}

# K14.1: same key again → nothing changes, exits are read again.
ki_replay() {
    ki_progress "replay ${KI_IID}"
    ki_result_ok 0 1
}

# ═══════════════════════════════════════════════════════════════════════
ki_rollback() {
    KI_TASK_FILE="$KI_WORK/task.json"
    if ! ki_py rbvalidate "$KI_TASK_FILE" > "$KI_WORK/env" 2>/dev/null; then
        [ -s "$KI_WORK/env" ] && ki_refuse_file "$KI_WORK/env"
        ki_refuse E_INTERNAL
    fi
    ki_load_env "$KI_WORK/env"
    [ "$(id -u)" -eq 0 ] || ki_refuse E_NOT_ROOT
    exec 8>"$KI_LOCK" && flock -n 8 || ki_refuse E_BUSY
    KI_LOCKED=1
    ki_stale_work_rm
    local st="$KI_WORK/st.json" srd=0
    ki_state_read || srd=$?
    # A state that is there but unreadable is not "nothing to roll back" (Н-28).
    [ "$srd" = 2 ] && ki_refuse E_INTERNAL
    if [ "$srd" = 1 ]; then
        # Not installed by a key. Somebody else's goVLESS is not ours to remove.
        ki_product_present && ki_refuse E_IID_CONFLICT "{\"iid\":\"$KI_IID\"}"
        printf '{"msg":"OK_NOTHING"}\n' > "$st"
        ki_emit ok OK - 0 0 "$st" 0
    fi
    [ "$S_IID" = "$KI_IID" ] || ki_refuse E_IID_CONFLICT "{\"iid\":\"$KI_IID\"}"
    load_language "${S_LANG:-en}"
    KI_LANG="$S_LANG"
    local meta
    meta=$(printf '"version":"%s","ref":"%s","mode":"%s","domain":%s' "$S_VERSION" "$S_REF" "$S_MODE" \
        "$( [ -n "$S_DOMAIN" ] && printf '"%s"' "$S_DOMAIN" || printf 'null')")
    if ki_rollback_do; then
        printf '{"msg":"OK_ROLLBACK","lang":"%s","iid":"%s",%s,"warnings":[%s]}\n' \
            "$S_LANG" "$S_IID" "$meta" "$(ki_w_left)" > "$st"
        ki_emit ok OK - 1 0 "$st" 0
    fi
    printf '{"detail":{"left":%s}}\n' "$KI_LEFT" > "$KI_WORK/detail.json"
    printf '{"lang":"%s","iid":"%s",%s,"warnings":[%s]}\n' "$S_LANG" "$S_IID" "$meta" "$(ki_w_left)" > "$st"
    ki_emit failed E_ROLLBACK_FAILED "$KI_WORK/detail.json" 1 0 "$st" 5
}

# ═══════════════════════════════════════════════════════════════════════
# key-user-add / key-user-del (U1): give out one more exit of Kaskad, or take
# exits back, on a goVLESS installed by a key or by hand. Only names of K15
# (k-…) are made or removed; the panel login is the node's own (credentials
# file / x-ui.db) and is never reset here. The exit key goes to stdout only.

# ku_out <code|CHECK> [detail-json] [step] — the result line, then exit with its rc.
ku_out() {
    local f="$KI_WORK/detail.json" out rc=0
    printf '{"detail":%s}\n' "${2:-{\}}" > "$f"
    out=$(ki_py uout "$KU_KIND" "$1" "$f" "$KI_WORK/u" "$XUI_DB" "$GOVLESS_CONFIG" "${3:--}" "${KI_LANG:-en}" 2>/dev/null) || rc=$?
    if [ -z "$out" ]; then
        out='{"contract":1,"id":"govless","ok":false,"code":"E_INTERNAL","message":"goVLESS pro internal error.","detail":{},"changed":false,'
        out+="$( [ "$KU_KIND" = add ] && printf '"exits":[]}' || printf '"removed":[],"missing":[]}')"
        rc=1
    fi
    printf '%s\n' "$out" >&9
    [ "${KI_LOCKED:-0}" = 1 ] && [ ! -e "$KI_STATE" ] && rm -f "$KI_LOCK"
    rm -rf "$KI_WORK"
    exit "$rc"
}

# ku_post <panel path> [curl args…] — 0: done; 2: no such endpoint (404); 1: failed.
# The panel URL (secret path) and the session token go to curl on stdin; the
# body (client uuid) from a file of the work dir — never in argv.
ku_post() {
    local p="$1" code; shift
    code=$(_api_cfg "${API_BASE}${p}" csrf | curl -q -sk -K - -m 30 -w '%{http_code}' -o "$KI_WORK/u/resp" \
        -b "$KI_WORK/u/cookie" -X POST "$@" 2>/dev/null)
    [ "$code" = 404 ] && return 2
    [ "$code" = 200 ] && grep -Eq '"success": ?true' "$KI_WORK/u/resp"
}

ki_user() {
    KI_TASK_FILE="$KI_WORK/task.json"
    mkdir -m 700 "$KI_WORK/u" || ku_out E_INTERNAL
    [ "$(id -u)" -eq 0 ] || ku_out E_NOT_ROOT
    exec 8>"$KI_LOCK" && flock -n 8 || ku_out E_BUSY
    KI_LOCKED=1
    ki_state_read && [ -n "${S_LANG:-}" ] && KI_LANG="$S_LANG"
    # U1.1: an exit on another address of this server — its public addresses.
    [ "$KU_KIND" = add ] && ip -j addr show > "$KI_WORK/u/ip.json" 2>/dev/null
    if ! ki_py uplan "$KU_KIND" "$KI_TASK_FILE" "$XUI_DB" "$KI_WORK/u" "$KI_WORK/u/ip.json" > "$KI_WORK/env" 2>/dev/null; then
        local code detail
        code=$(sed -n '1s/^{"code":"\([A-Z0-9_]*\)".*/\1/p' "$KI_WORK/env" 2>/dev/null || true)
        detail=$(python3 -I -c 'import json,sys; print(json.dumps(json.load(open(sys.argv[1]))["detail"],separators=(",",":")))' "$KI_WORK/env" 2>/dev/null)
        [ -n "$code" ] && [ -n "$detail" ] && ku_out "$code" "$detail"
        ku_out E_INTERNAL
    fi
    ki_load_env "$KI_WORK/env"
    local step="user-$KU_KIND" i=0 r em ib id
    [ "$KU_N" = 0 ] && ku_out CHECK '{}' "$step"     # all there already / none of them on the node
    load_language "${KI_LANG:-en}"
    extract_credentials /dev/null
    setup_api_base
    if declare -F _xui_2fa_enabled >/dev/null 2>&1 && _xui_2fa_enabled; then
        log_error "key-user: 2FA is enabled on 3X-UI panel — automated login refused"
        ku_out E_INSTALL_FAILED '{"product":"govless","step":"panel","reason":"2fa_enabled"}' panel
    fi
    GOVLESS_LOGIN_RESP_FILE="$KI_WORK/u/login_resp.json" api_login_with_retry "$KI_WORK/u/cookie" 2 || ku_out CHECK '{}' panel
    if [ "$KU_KIND" = add ]; then
        if [ -f "$KI_WORK/u/pre-del.list" ]; then
            while read -r em; do
                [ -n "$em" ] && ku_post "/panel/api/clients/del/$em"
            done < "$KI_WORK/u/pre-del.list"
        fi
        while [ "$i" -lt "$KU_N" ]; do
            ku_post /panel/api/clients/add -H 'Content-Type: application/json' \
                --data-binary "@$KI_WORK/u/add-$i.json"
            r=$?
            [ "$r" = 2 ] && ku_post /panel/api/inbounds/addClient \
                --data-urlencode "id=$KU_IB" --data-urlencode "settings@$KI_WORK/u/add-$i.form"
            i=$((i + 1))
        done
    else
        while read -r em ib id; do
            ku_post "/panel/api/clients/del/$em"
            r=$?
            [ "$r" = 2 ] && [ "${ib:-0}" -gt 0 ] 2>/dev/null && [ "$id" != - ] && ku_post "/panel/api/inbounds/$ib/delClient/$id"
        done < "$KI_WORK/u/del.list"
    fi
    rm -f "$KI_WORK/u"/add-* "$KI_WORK/u/pre-del.list" "$KI_WORK/u/del.list" "$KI_WORK/u/resp" "$KI_WORK/u/login_resp.json"
    ku_out CHECK '{}' "$step"
}

# ═══════════════════════════════════════════════════════════════════════
keyinstall_main() {
    set +e
    set +o pipefail
    exec 9>&1 1>&2          # stdout: the result line only
    local a action="" json=0
    for a in "$@"; do
        case "$a" in
            --action=key-install)  [ -z "$action" ] && action=install  || action=bad ;;
            --action=key-rollback) [ -z "$action" ] && action=rollback || action=bad ;;
            --action=key-user-add) [ -z "$action" ] && action=uadd || action=bad ;;
            --action=key-user-del) [ -z "$action" ] && action=udel || action=bad ;;
            --json) json=1 ;;
            *) action=bad ;;
        esac
    done
    KI_ACTIVE=1             # shared installer code: the key-install ways (no secrets in argv)
    KI_WORK=$(mktemp -d "${KI_RUN_DIR}/govless-ki.$$.XXXXXX" 2>/dev/null || mktemp -d)
    chmod 700 "$KI_WORK"
    if ! command -v python3 >/dev/null 2>&1; then
        # K0 п. 6: no python3 → E_OS_UNSUPPORTED; nothing is installed before the checks.
        local os _os_id="" _os_ver=""
        if declare -F _gv_os_release_get >/dev/null 2>&1; then
            _os_id=$(_gv_os_release_get ID /etc/os-release 2>/dev/null || true)
            _os_ver=$(_gv_os_release_get VERSION_ID /etc/os-release 2>/dev/null || true)
        fi
        os=$(printf '%s-%s' "${_os_id:-unknown}" "${_os_ver:-}" | tr -cd 'A-Za-z0-9._-' | cut -c1-32)
        printf '{"contract":1,"iid":null,"id":"govless","status":"refused","code":"E_OS_UNSUPPORTED","message":"python3 is required.","detail":{"os":"%s"},"changed":false,"replayed":false,"version":null,"ref":null,"mode":null,"domain":null,"ports":[],"exits":[],"access":[],"warnings":[]}\n' "${os:-unknown}" >&9
        rm -rf "$KI_WORK"; exit 3
    fi
    cp "${SCRIPT_DIR}/lib/keyinstall.py" "$KI_WORK/ki.py" || { rm -rf "$KI_WORK"; exit 1; }
    KI_TASK_FILE="-"
    case "$action" in uadd) KU_KIND=add ;; udel) KU_KIND=del ;; esac
    if [ "$json" != 1 ] || [ -z "$action" ] || [ "$action" = bad ]; then
        [ -n "${KU_KIND:-}" ] && ku_out E_USAGE
        ki_refuse E_USAGE
    fi
    # A terminal on stdin counts as an empty task (K0 п. 6) — never wait on it.
    if [ -t 0 ]; then : > "$KI_WORK/task.json"; else head -c 65537 > "$KI_WORK/task.json"; fi
    case "$action" in
        install)  ki_install ;;
        rollback) ki_rollback ;;
        uadd|udel) ki_user ;;
    esac
    ki_refuse E_INTERNAL
}
