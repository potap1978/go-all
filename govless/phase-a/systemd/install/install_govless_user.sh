#!/usr/bin/env bash
# goVLESS — Copyright (c) 2025-2026 potap1978. All rights reserved.
# Licensed under the goVLESS Source-Available License (see the LICENSE file).
# Redistribution, mirroring, or republishing in any form — whole or partial,
# modified or not — is prohibited without prior written permission.

# install_govless_user.sh — create govless system user, dirs, bot.env template.
# Idempotent: safe to re-run.

set -euo pipefail

USER_NAME="${GOVLESS_USER:-govless}"
GROUP_NAME="${GOVLESS_GROUP:-govless}"
SOCK_GROUP="${GOVLESS_SOCK_GROUP:-govless-sock}"
HOME_DIR="${GOVLESS_HOME:-/var/lib/govless}"
ETC_DIR="${GOVLESS_ETC:-/etc/govless}"
RUN_DIR="${GOVLESS_RUN:-/run/govless}"
BOT_ENV="${ETC_DIR}/bot.env"

if [ "$(id -u)" -ne 0 ]; then
    echo "install_govless_user.sh: must run as root" >&2
    exit 1
fi

# 1. Group + user (system, no shell).
if ! getent group "$GROUP_NAME" >/dev/null; then
    groupadd --system "$GROUP_NAME"
fi
if ! id -u "$USER_NAME" >/dev/null 2>&1; then
    useradd --system \
        --gid "$GROUP_NAME" \
        --home-dir "$HOME_DIR" \
        --no-create-home \
        --shell /usr/sbin/nologin \
        "$USER_NAME"
fi

# 1b. Dedicated socket-only group for /run/govlessctl.sock (U26-SEC-01).
# nginx workers need UNIX socket access to /run/govlessctl.sock, NEVER access to
# /etc/govless/bot.env (BOT_TOKEN), /var/lib/govless/state.db*, or /run/govless/notify.queue.
if ! getent group "$SOCK_GROUP" >/dev/null; then
    groupadd --system "$SOCK_GROUP"
fi
usermod -a -G "$SOCK_GROUP" "$USER_NAME" 2>/dev/null || true

# Grant nginx worker users access ONLY to the socket group, and remove any
# legacy membership in the privileged govless group on install/upgrade.
for web_user in www-data nginx; do
    if id -u "$web_user" >/dev/null 2>&1; then
        usermod -a -G "$SOCK_GROUP" "$web_user" 2>/dev/null || true
        gpasswd -d "$web_user" "$GROUP_NAME" >/dev/null 2>&1 || true
    fi
done

# 2. Directories (R5-UI-01: setgid 02750 on /var/lib/govless so new SQLite WAL/SHM files inherit gid=govless).
install -d -o "$USER_NAME" -g "$GROUP_NAME" -m 2750 "$HOME_DIR"
chown "$USER_NAME:$GROUP_NAME" "$HOME_DIR"
chmod 2750 "$HOME_DIR"
install -d -o root         -g "$GROUP_NAME" -m 0755 "$ETC_DIR"
install -d -o root         -g "$GROUP_NAME" -m 0750 "$RUN_DIR"

# 3. bot.env template (write only if missing — never overwrite human edits).
if [ ! -f "$BOT_ENV" ]; then
    if ! command -v openssl >/dev/null 2>&1; then
        echo "install_govless_user.sh: openssl required to generate ADMIN_CLAIM_TOKEN" >&2
        exit 1
    fi
    CLAIM_TOKEN="$(openssl rand -hex 16)"
    umask 027
    cat >"$BOT_ENV" <<EOF
# goVLESS bot environment — keep BOT_TOKEN secret.
# Fill BOT_TOKEN with the value from @BotFather, then:
#   systemctl restart govless-bot.service
BOT_TOKEN=
ADMIN_CLAIM_TOKEN=${CLAIM_TOKEN}
ADMIN_IDS=
WEBAPP_AUTH_TTL=86400
BOT_PROXY=
EOF
    chown root:"$GROUP_NAME" "$BOT_ENV"
    chmod 0640 "$BOT_ENV"
    echo "install_govless_user.sh: wrote ${BOT_ENV} (ADMIN_CLAIM_TOKEN is stored in the file)"
else
    # The file is often created BEFORE the bot is installed: the Telegram-API
    # proxy writes BOT_PROXY into it, and entering the token from the SSH menu
    # writes BOT_TOKEN. Such a file has no ADMIN_CLAIM_TOKEN, so the documented
    # first-admin path («/admin <ADMIN_CLAIM_TOKEN>» printed by this installer
    # and by the bot on /start) was a dead end: the daemon answered
    # "ADMIN_CLAIM_TOKEN not configured". Keep human edits, add what is missing.
    _added=""
    _has_key() { grep -qE "^$1=." "$BOT_ENV"; }
    # KD-S6: guarantee trailing newline before appending so a hand-edited or
    # tool-written file without trailing '\n' is never corrupted by concatenation.
    _append_env_line() {
        if [ -s "$BOT_ENV" ] && [ "$(tail -c 1 "$BOT_ENV" | wc -l)" -eq 0 ]; then
            printf '\n' >>"$BOT_ENV"
        fi
        printf '%s\n' "$1" >>"$BOT_ENV"
    }
    if ! _has_key ADMIN_CLAIM_TOKEN; then
        command -v openssl >/dev/null 2>&1 || { echo "install_govless_user.sh: openssl required to generate ADMIN_CLAIM_TOKEN" >&2; exit 1; }
        sed -i '/^ADMIN_CLAIM_TOKEN=$/d' "$BOT_ENV"
        _append_env_line "ADMIN_CLAIM_TOKEN=$(openssl rand -hex 16)"
        _added="${_added} ADMIN_CLAIM_TOKEN"
    fi
    for _k in BOT_TOKEN ADMIN_IDS BOT_PROXY; do
        grep -qE "^${_k}=" "$BOT_ENV" || { _append_env_line "${_k}="; _added="${_added} ${_k}"; }
    done
    _has_key WEBAPP_AUTH_TTL || { sed -i '/^WEBAPP_AUTH_TTL=$/d' "$BOT_ENV"; _append_env_line "WEBAPP_AUTH_TTL=86400"; _added="${_added} WEBAPP_AUTH_TTL"; }
    chown root:"$GROUP_NAME" "$BOT_ENV"
    chmod 0640 "$BOT_ENV"
    if [ -n "$_added" ]; then
        echo "install_govless_user.sh: ${BOT_ENV} already existed — added missing:${_added}"
    else
        echo "install_govless_user.sh: ${BOT_ENV} already exists — leaving untouched"
    fi
fi

# 4. tmpfiles.d so /run/govless survives reboot with root:govless 0750 (matching govlessctl.service: KD-N10).
TMPFILES=/etc/tmpfiles.d/govless.conf
cat >"$TMPFILES" <<EOF
d ${RUN_DIR} 0750 root ${GROUP_NAME} -
EOF
chmod 0644 "$TMPFILES"
if command -v systemd-tmpfiles >/dev/null 2>&1; then
    systemd-tmpfiles --create "$TMPFILES" >/dev/null 2>&1 || true
fi

exit 0
