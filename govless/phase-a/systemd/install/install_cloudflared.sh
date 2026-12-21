#!/usr/bin/env bash
# goVLESS — Copyright (c) 2025-2026 potap1978. All rights reserved.
# Licensed under the goVLESS Source-Available License (see the LICENSE file).
# Redistribution, mirroring, or republishing in any form — whole or partial,
# modified or not — is prohibited without prior written permission.

# install_cloudflared.sh — per Resolved Q5.
# Prefer apt repo (Debian/Ubuntu); else GitHub release tarball.
# Non-fatal: prints WARNING to stderr and exits 0 on failure.

set -uo pipefail
export DEBIAN_FRONTEND=noninteractive

TARGET="${CLOUDFLARED_BIN:-/usr/local/bin/cloudflared}"

warn() { printf 'install_cloudflared.sh: WARN: %s\n' "$*" >&2; }
info() { printf 'install_cloudflared.sh: %s\n' "$*"; }

_cleanup_cloudflared_apt_repo() {
    rm -f /etc/apt/sources.list.d/cloudflared.list 2>/dev/null || true
    if [ -f /usr/share/keyrings/cloudflare-main.gpg ] \
       && ! grep -rqsF '/usr/share/keyrings/cloudflare-main.gpg' /etc/apt/sources.list /etc/apt/sources.list.d/ 2>/dev/null; then
        rm -f /usr/share/keyrings/cloudflare-main.gpg 2>/dev/null || true
    fi
}

# Heal stale/unsupported distro codename (e.g. Ubuntu 26.04 'resolute') left by
# earlier releases even when /usr/local/bin/cloudflared is already present (U26-01).
if [ "$(id -u)" -eq 0 ] && [ -f /etc/apt/sources.list.d/cloudflared.list ]; then
    if command -v dpkg >/dev/null 2>&1 && dpkg -s cloudflared >/dev/null 2>&1; then
        if ! grep -qE 'pkg\.cloudflare\.com/cloudflared/?[[:space:]]+any[[:space:]]+main' /etc/apt/sources.list.d/cloudflared.list 2>/dev/null; then
            echo "deb [signed-by=/usr/share/keyrings/cloudflare-main.gpg] https://pkg.cloudflare.com/cloudflared any main" \
                >/etc/apt/sources.list.d/cloudflared.list
        fi
    elif ! grep -qE 'pkg\.cloudflare\.com/cloudflared/?[[:space:]]+any[[:space:]]+main' /etc/apt/sources.list.d/cloudflared.list 2>/dev/null; then
        _cleanup_cloudflared_apt_repo
    fi
fi

if [ -x "$TARGET" ] && "$TARGET" --version >/dev/null 2>&1; then
    info "cloudflared already present at ${TARGET} ($("$TARGET" --version 2>&1 | head -n1)) — skip"
    exit 0
fi

if [ "$(id -u)" -ne 0 ]; then
    warn "must run as root — skipping cloudflared install (non-fatal)"
    exit 0
fi

ARCH="$(uname -m)"
case "$ARCH" in
    x86_64|amd64) PKG_ARCH=amd64 ;;
    aarch64|arm64) PKG_ARCH=arm64 ;;
    armv7l) PKG_ARCH=arm ;;
    *) warn "unsupported arch ${ARCH} — skip cloudflared (non-fatal)"; exit 0 ;;
esac

apt_install() {
    command -v apt-get >/dev/null 2>&1 || return 1
    info "trying apt repo install"
    mkdir -p --mode=0755 /usr/share/keyrings
    if ! curl -q -fsSL --connect-timeout 15 --max-time 60 --retry 2 https://pkg.cloudflare.com/cloudflare-main.gpg \
            | tee /usr/share/keyrings/cloudflare-main.gpg >/dev/null; then
        _cleanup_cloudflared_apt_repo
        return 1
    fi
    # pkg.cloudflare.com/cloudflared publishes a distro-agnostic 'any' suite
    # (whereas brand-new Ubuntu codenames like 26.04 'resolute' 404 and break apt-get update: U26-01).
    echo "deb [signed-by=/usr/share/keyrings/cloudflare-main.gpg] https://pkg.cloudflare.com/cloudflared any main" \
        >/etc/apt/sources.list.d/cloudflared.list
    if apt-get -o DPkg::Lock::Timeout=180 update -y >/dev/null 2>&1 \
       && timeout 180 apt-get -o DPkg::Lock::Timeout=180 install -y cloudflared; then
        # apt installs to /usr/bin/cloudflared; symlink expected location.
        if [ -x /usr/bin/cloudflared ] && [ ! -e "$TARGET" ]; then
            ln -sf /usr/bin/cloudflared "$TARGET"
        fi
        return 0
    fi
    _cleanup_cloudflared_apt_repo
    return 1
}

github_install() {
    info "falling back to GitHub release binary (${PKG_ARCH})"
    local url="https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-${PKG_ARCH}"
    local tmp
    tmp="$(mktemp)"
    if ! curl -q -fsSL --connect-timeout 15 --max-time 120 --retry 2 --retry-delay 2 "$url" -o "$tmp"; then
        rm -f "$tmp"
        return 1
    fi
    chmod 0755 "$tmp"
    if ! "$tmp" --version >/dev/null 2>&1; then
        warn "downloaded cloudflared binary failed --version smoke check (corrupt or wrong arch)"
        rm -f "$tmp"
        return 1
    fi
    install -m 0755 "$tmp" "$TARGET"
    rm -f "$tmp"
    return 0
}

if apt_install; then
    info "cloudflared installed via apt: $("$TARGET" --version 2>&1 | head -n1)"
    exit 0
fi

if github_install; then
    info "cloudflared installed via GitHub release: $("$TARGET" --version 2>&1 | head -n1)"
    exit 0
fi

warn "cloudflared install FAILED via both apt and GitHub. Lite mode tunnel will be unavailable until you install cloudflared manually. This is non-fatal — Phase A install continues."
exit 0
