#!/bin/bash
# goVLESS — Copyright (c) 2025-2026 potap1978. All rights reserved.
# Licensed under the goVLESS Source-Available License (see the LICENSE file).
# Redistribution, mirroring, or republishing in any form — whole or partial,
# modified or not — is prohibited without prior written permission.

# goVLESS v3.0.0 — Core utilities
# Colors, logging, spinner, apt handling, IP/geo detection, JSON config

# R6-LC-03: Ensure standard system tool directories are on PATH (Debian `su` and
# minimal cron omit /usr/sbin:/sbin). Strictly APPEND missing directories so any
# caller-supplied PATH prefix (e.g. test mocks/overrides) remains first. Skip
# augmenting a hermetic non-system PATH used by isolated unit tests.
if [ -z "${PATH:-}" ] || [[ ":${PATH}:" == *":/usr/bin:"* ]] || [[ ":${PATH}:" == *":/bin:"* ]] || [[ ":${PATH}:" == *":/usr/local/bin:"* ]] || [[ ":${PATH}:" == *":/usr/sbin:"* ]] || [[ ":${PATH}:" == *":/sbin:"* ]] || [[ ":${PATH}:" == *":/usr/local/sbin:"* ]]; then
    for _gv_pdir in /usr/local/sbin /usr/local/bin /usr/sbin /usr/bin /sbin /bin; do
        case ":${PATH:-}:" in
            *":${_gv_pdir}:"*) ;;
            *) PATH="${PATH:+${PATH}:}${_gv_pdir}" ;;
        esac
    done
    unset _gv_pdir
    export PATH
fi

# ── Version & paths ─────────────────────────────────────────────────────
GOVLESS_VERSION="1.5.10"
GOVLESS_SCHEMA="1"
GOVLESS_DIR="${GOVLESS_DIR:-/opt/govless}"
GOVLESS_CONFIG="${GOVLESS_CONFIG:-${GOVLESS_DIR}/config.json}"
XUI_DIR="${XUI_DIR:-/usr/local/x-ui}"
XUI_BIN="${XUI_DIR}/x-ui"
get_xray_bin() {
    local arch _found=""
    arch=$(uname -m)
    case "$arch" in
        x86_64|amd64)  arch="amd64" ;;
        aarch64|arm64) arch="arm64" ;;
        armv7*)        arch="armv7" ;;
        s390x)         arch="s390x" ;;
        *)             arch="amd64" ;;
    esac
    local bin="${XUI_DIR}/bin/xray-linux-${arch}"
    # Fallback: find any installed xray binary, keeping arch-specific target when dir is not created yet
    if [ ! -f "$bin" ] && [ -d "${XUI_DIR}/bin" ]; then
        _found=$(find "${XUI_DIR}/bin/" -name 'xray*' -type f 2>/dev/null || true)
        _found="${_found%%$'\n'*}"
        [ -n "$_found" ] && bin="$_found"
    fi
    echo "$bin"
}
XRAY_BIN="$(get_xray_bin)"
XUI_DB="/etc/x-ui/x-ui.db"
XUI_SERVICE="x-ui"
CREDENTIALS_FILE="/root/.govless_credentials"
WEBSITE_ROOT="/var/www/html"
NGINX_SITE_CONF="/etc/nginx/sites-available/govless"
NGINX_SITE_LINK="/etc/nginx/sites-enabled/govless"
BACKUP_DIR="${GOVLESS_DIR}/backups"
TEMPLATES_CATALOG="${GOVLESS_DIR}/templates_catalog.json"

# ── Security: restrict temp file permissions ───────────────────────────
umask 077

# ── Private 0700 runtime directory (R6-LC-01, R6-REV-02, R6-REV-03) ──────
# Replaces predictable /tmp/govless_* session/cache files that any local user
# could pre-create as directories (bypassing fs.protected_symlinks/regular).
_gv_runtime_dir_is_safe() {
    local d="${1:-}"
    [ -n "$d" ] || return 1
    while [ "${#d}" -gt 1 ] && [ "${d%/}" != "$d" ]; do
        d="${d%/}"
    done
    case "$d" in
        /|/tmp|/var/tmp|/run|/var/run|/private/tmp|/private/var/tmp)
            return 1
            ;;
    esac
    [ -d "$d" ] && [ ! -L "$d" ] && [ -O "$d" ] && [ -w "$d" ] || return 1
    # Reject any group- or world-writable directory (mode & 0022 != 0) BEFORE
    # accepting or touching its permissions. Note: /run/govless (0750) passes.
    local mode=""
    if mode=$(stat -c '%a' "$d" 2>/dev/null) && [[ "$mode" =~ ^[0-7]+$ ]]; then
        :
    elif mode=$(stat -f '%Lp' "$d" 2>/dev/null) && [[ "$mode" =~ ^[0-7]+$ ]]; then
        :
    elif command -v python3 >/dev/null 2>&1 \
         && mode=$(python3 -c 'import os, sys; print(oct(os.lstat(sys.argv[1]).st_mode & 0o7777)[2:])' "$d" 2>/dev/null) \
         && [[ "$mode" =~ ^[0-7]+$ ]]; then
        :
    else
        return 1
    fi
    (( (8#$mode & 8#022) == 0 ))
}

_gv_init_runtime_dir() {
    local d=""
    local _explicit_unsafe=0
    if [ -n "${GOVLESS_RUNTIME_DIR:-}" ]; then
        d="$GOVLESS_RUNTIME_DIR"
        while [ "${#d}" -gt 1 ] && [ "${d%/}" != "$d" ]; do d="${d%/}"; done
        if [ -n "$d" ] && [ ! -L "$d" ]; then
            case "$d" in
                /|/tmp|/var/tmp|/run|/var/run|/private/tmp|/private/var/tmp)
                    ;;
                *)
                    if [ ! -e "$d" ]; then
                        ( umask 077 && mkdir -p "$d" ) 2>/dev/null || true
                    fi
                    if _gv_runtime_dir_is_safe "$d"; then
                        chmod 700 "$d" 2>/dev/null || true
                        _GV_RUNTIME_DIR="$d"
                        _GV_RUNTIME_DIR_EPHEMERAL=0
                        _GV_RUNTIME_DIR_OWNER_PID=""
                        export _GV_RUNTIME_DIR _GV_RUNTIME_DIR_EPHEMERAL _GV_RUNTIME_DIR_OWNER_PID
                        return 0
                    fi
                    ;;
            esac
        fi
        # Unsafe explicit GOVLESS_RUNTIME_DIR (symlink/wrong-owner/group-or-world-writable/system-root):
        # fall through directly to an isolated 0700 mktemp -d without mutating the target.
        _explicit_unsafe=1
    fi

    if [ "$_explicit_unsafe" -eq 0 ]; then
        local _uid="${EUID:-$(id -u 2>/dev/null || echo 65534)}"
        if [ "$_uid" -eq 0 ] \
             && [ "$(uname -s 2>/dev/null || true)" = "Linux" ] \
             && [ -d /run ] && [ ! -L /run ] && [ -w /run ]; then
            local parent="/run/govless"
            local cand="/run/govless/cli"
            if [ ! -e "$parent" ] && [ ! -L "$parent" ]; then
                if command -v getent >/dev/null 2>&1 && getent group govless >/dev/null 2>&1; then
                    ( umask 027 && mkdir -p "$parent" && chown root:govless "$parent" && chmod 750 "$parent" ) 2>/dev/null || true
                else
                    ( umask 027 && mkdir -p "$parent" && chmod 750 "$parent" ) 2>/dev/null || true
                fi
            fi
            if _gv_runtime_dir_is_safe "$parent"; then
                if [ ! -e "$cand" ] && [ ! -L "$cand" ]; then
                    ( umask 077 && mkdir -m 700 "$cand" ) 2>/dev/null || true
                fi
                if _gv_runtime_dir_is_safe "$cand"; then
                    chmod 700 "$cand" 2>/dev/null || true
                    _GV_RUNTIME_DIR="$cand"
                    _GV_RUNTIME_DIR_EPHEMERAL=0
                    _GV_RUNTIME_DIR_OWNER_PID=""
                    export _GV_RUNTIME_DIR _GV_RUNTIME_DIR_EPHEMERAL _GV_RUNTIME_DIR_OWNER_PID
                    return 0
                fi
            fi
        fi

        # Deterministic per-UID 0700 dir (XDG_RUNTIME_DIR/govless-cli if safe, else
        # TMPDIR/govless-cli-<uid>) prevents ephemeral mktemp -d accumulation (R6-REV-02).
        if [ -n "${XDG_RUNTIME_DIR:-}" ]; then
            local _xdg="$XDG_RUNTIME_DIR"
            while [ "${#_xdg}" -gt 1 ] && [ "${_xdg%/}" != "$_xdg" ]; do _xdg="${_xdg%/}"; done
            if _gv_runtime_dir_is_safe "$_xdg"; then
                local _xdg_cand="${_xdg}/govless-cli"
                if [ ! -e "$_xdg_cand" ] && [ ! -L "$_xdg_cand" ]; then
                    ( umask 077 && mkdir -m 700 "$_xdg_cand" ) 2>/dev/null || true
                fi
                if _gv_runtime_dir_is_safe "$_xdg_cand"; then
                    chmod 700 "$_xdg_cand" 2>/dev/null || true
                    _GV_RUNTIME_DIR="$_xdg_cand"
                    _GV_RUNTIME_DIR_EPHEMERAL=0
                    _GV_RUNTIME_DIR_OWNER_PID=""
                    export _GV_RUNTIME_DIR _GV_RUNTIME_DIR_EPHEMERAL _GV_RUNTIME_DIR_OWNER_PID
                    return 0
                fi
            fi
        fi

        local _tmp_base="${TMPDIR:-/tmp}"
        while [ "${#_tmp_base}" -gt 1 ] && [ "${_tmp_base%/}" != "$_tmp_base" ]; do _tmp_base="${_tmp_base%/}"; done
        [ -n "$_tmp_base" ] || _tmp_base="/tmp"
        local _uid_cand="${_tmp_base}/govless-cli-${_uid}"
        if [ ! -e "$_uid_cand" ] && [ ! -L "$_uid_cand" ]; then
            ( umask 077 && mkdir -m 700 "$_uid_cand" ) 2>/dev/null || true
        fi
        if _gv_runtime_dir_is_safe "$_uid_cand"; then
            chmod 700 "$_uid_cand" 2>/dev/null || true
            _GV_RUNTIME_DIR="$_uid_cand"
            _GV_RUNTIME_DIR_EPHEMERAL=0
            _GV_RUNTIME_DIR_OWNER_PID=""
            export _GV_RUNTIME_DIR _GV_RUNTIME_DIR_EPHEMERAL _GV_RUNTIME_DIR_OWNER_PID
            return 0
        fi
    fi

    # Per-process private 0700 fallback ONLY when deterministic/explicit dirs are squatted or unsafe
    local _fb_base="${TMPDIR:-/tmp}"
    while [ "${#_fb_base}" -gt 1 ] && [ "${_fb_base%/}" != "$_fb_base" ]; do _fb_base="${_fb_base%/}"; done
    [ -n "$_fb_base" ] || _fb_base="/tmp"
    d=$(umask 077 && mktemp -d "${_fb_base}/govless-cli.XXXXXX" 2>/dev/null) || return 1
    if ! _gv_runtime_dir_is_safe "$d"; then
        return 1
    fi
    chmod 700 "$d" 2>/dev/null || true
    _GV_RUNTIME_DIR="$d"
    _GV_RUNTIME_DIR_EPHEMERAL=1
    _GV_RUNTIME_DIR_OWNER_PID="$$"
    export _GV_RUNTIME_DIR _GV_RUNTIME_DIR_EPHEMERAL _GV_RUNTIME_DIR_OWNER_PID
    return 0
}

_gv_runtime_dir() {
    if [ -n "${GOVLESS_RUNTIME_DIR:-}" ]; then
        local d="$GOVLESS_RUNTIME_DIR"
        while [ "${#d}" -gt 1 ] && [ "${d%/}" != "$d" ]; do d="${d%/}"; done
        if [ -n "$d" ] && [ ! -L "$d" ]; then
            case "$d" in
                /|/tmp|/var/tmp|/run|/var/run|/private/tmp|/private/var/tmp)
                    ;;
                *)
                    if [ ! -e "$d" ]; then
                        ( umask 077 && mkdir -p "$d" ) 2>/dev/null || true
                    fi
                    if _gv_runtime_dir_is_safe "$d"; then
                        chmod 700 "$d" 2>/dev/null || true
                        printf '%s' "$d"
                        return 0
                    fi
                    ;;
            esac
        fi
    fi
    if [ -n "${_GV_RUNTIME_DIR:-}" ] && _gv_runtime_dir_is_safe "$_GV_RUNTIME_DIR"; then
        printf '%s' "$_GV_RUNTIME_DIR"
        return 0
    fi
    _gv_init_runtime_dir >/dev/null 2>&1 || return 1
    printf '%s' "$_GV_RUNTIME_DIR"
}

# Remove ONLY an ephemeral mktemp -d runtime dir owned by this PID; never
# delete shared /run/govless/cli or deterministic govless-cli-<uid> dirs.
_gv_cleanup_ephemeral_runtime_dir() {
    if [ "${_GV_RUNTIME_DIR_EPHEMERAL:-0}" = "1" ] \
       && [ "${_GV_RUNTIME_DIR_OWNER_PID:-}" = "$$" ] \
       && [ -n "${_GV_RUNTIME_DIR:-}" ] \
       && _gv_runtime_dir_is_safe "$_GV_RUNTIME_DIR"; then
        case "$_GV_RUNTIME_DIR" in
            */govless-cli.*)
                rm -rf "$_GV_RUNTIME_DIR" 2>/dev/null || true
                ;;
        esac
    fi
    if declare -F _gv_resume_apt_background >/dev/null 2>&1; then
        _gv_resume_apt_background
    fi
}

# Atomically replace <dst> with regular file <src> without following symlinks or
# nesting <src> inside a pre-existing directory at <dst> (R6-LC-01).
_gv_atomic_replace() {
    local src="$1" dst="$2"
    [ -f "$src" ] && [ ! -L "$src" ] || return 1
    if command -v python3 >/dev/null 2>&1; then
        python3 -c 'import os, sys; os.replace(sys.argv[1], sys.argv[2])' "$src" "$dst" 2>/dev/null && return 0
        return 1
    fi
    if [ -d "$dst" ] && [ ! -L "$dst" ]; then
        return 1
    fi
    mv -Tf "$src" "$dst" 2>/dev/null && return 0
    [ ! -d "$dst" ] || return 1
    mv -f "$src" "$dst" 2>/dev/null
}

# Initialize runtime dir once in the parent shell so subshell `$(_gv_runtime_dir)`
# calls always observe the same directory even when using the mktemp -d fallback.
if [ -n "${GOVLESS_RUNTIME_DIR:-}" ] || [ -z "${_GV_RUNTIME_DIR:-}" ] || ! _gv_runtime_dir_is_safe "$_GV_RUNTIME_DIR"; then
    _gv_init_runtime_dir >/dev/null 2>&1 || true
fi

# ── Colors ──────────────────────────────────────────────────────────────
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
BLUE='\033[0;34m'
MAGENTA='\033[0;35m'
CYAN='\033[0;36m'
WHITE='\033[1;37m'
DIM='\033[2m'
BOLD='\033[1m'
NC='\033[0m'

# ── Logging ─────────────────────────────────────────────────────────────
# All log functions write to stderr to avoid polluting stdout in $() captures
log_info()    { echo -e "  ${CYAN}ℹ${NC}  $*" >&2; }
log_success() { echo -e "  ${GREEN}✓${NC}  $*" >&2; }
log_warning() { echo -e "  ${YELLOW}⚠${NC}  $*" >&2; }
log_error()   { echo -e "  ${RED}✗${NC}  $*" >&2; }

# ── Terminal QR ─────────────────────────────────────────────────────────
# Square, universally-scannable QR (classic half-block via qrencode). qrencode
# is a preflight-required dep; if missing, returns 1 (caller prints nothing).
qr_print() {
    local data="$1"
    command -v qrencode >/dev/null 2>&1 || return 1
    qrencode -t UTF8 -m 2 "$data" 2>/dev/null
}
log_step()    { echo -e "\n  ${BOLD}${WHITE}▸ $*${NC}" >&2; }
log_dim()     { echo -e "  ${DIM}$*${NC}" >&2; }

# ─────────────────────────────────────────────────────────────────────────
# Robust network + progress helpers — installer must NEVER look frozen and
# never hang forever on a throttled link (common on RU servers where DPI
# stalls connections mid-transfer).
# ─────────────────────────────────────────────────────────────────────────

# gv_fetch <url> <outfile> [max_time_s] [extra curl args…]
# curl that always gives up instead of hanging: connect timeout, total cap,
# retries, and abort if the transfer stalls under 1 KB/s for 20s.
gv_fetch() {
    local url="$1" out="$2" maxt="${3:-180}"; shift $(( $# >= 3 ? 3 : $# ))
    curl -q -fL --connect-timeout 15 --max-time "$maxt" \
         --retry 3 --retry-delay 2 --retry-connrefused \
         --speed-limit 1024 --speed-time 20 \
         -o "$out" "$@" "$url"
}

# gv_step "label" command [args…]
# Run a long command with a live heartbeat (spinner + elapsed + last log line)
# so it never feels hung. Output captured; on failure the last lines are shown.
# NOTE: runs in a subshell — use for system/filesystem side effects
# (downloads, apt, git, systemctl), NOT for functions that must set shell vars.
gv_step() {
    local label="$1"; shift
    local _rt
    _rt=$(_gv_runtime_dir 2>/dev/null || printf '%s' "${TMPDIR:-/tmp}")
    local logf; logf=$(mktemp "${_rt}/govless_step.XXXXXX" 2>/dev/null) || return 1
    ( "$@" ) >"$logf" 2>&1 &
    local pid=$! t0=$SECONDS
    local spin='⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏' i=0
    if [ -t 2 ]; then
        while kill -0 "$pid" 2>/dev/null; do
            local c="${spin:i++%${#spin}:1}" last
            last=$(tail -n1 "$logf" 2>/dev/null | tr -d '\r\t' | tr -s ' ' | cut -c1-46)
            printf "\r\033[K  \033[0;36m%s\033[0m %s… \033[2m%ss  %s\033[0m" \
                   "$c" "$label" "$((SECONDS-t0))" "$last" >&2
            sleep 0.3
        done
    else
        while kill -0 "$pid" 2>/dev/null; do
            printf "  \xe2\x8f\xb3 %s… %ss\n" "$label" "$((SECONDS-t0))" >&2; sleep 10
        done
    fi
    wait "$pid"; local rc=$?
    if [ "$rc" -eq 0 ]; then
        printf "\r\033[K  \033[0;32m\xe2\x9c\x93\033[0m %s \033[2m(%ss)\033[0m\n" "$label" "$((SECONDS-t0))" >&2
    else
        printf "\r\033[K  \033[0;31m\xe2\x9c\x97\033[0m %s \033[2m(%ss)\033[0m\n" "$label" "$((SECONDS-t0))" >&2
        tail -n3 "$logf" 2>/dev/null | sed 's/^/      /' >&2
    fi
    rm -f "$logf" 2>/dev/null
    return $rc
}

# ── Spinner ─────────────────────────────────────────────────────────────
SPINNER_PID=""
SPINNER_MSG=""
SPINNER_FRAMES=("⠋" "⠙" "⠹" "⠸" "⠼" "⠴" "⠦" "⠧" "⠇" "⠏")

start_spinner() {
    local msg="${1:-}"
    SPINNER_MSG="$msg"
    (
        local i=0
        while true; do
            printf "\r  ${CYAN}%s${NC}  %s" "${SPINNER_FRAMES[$((i % ${#SPINNER_FRAMES[@]}))]}" "$msg" >&2
            sleep 0.1
            ((i++)) || true
        done
    ) &
    SPINNER_PID=$!
    disown "$SPINNER_PID" 2>/dev/null || true
}

stop_spinner() {
    if [ -n "$SPINNER_PID" ] && kill -0 "$SPINNER_PID" 2>/dev/null; then
        kill "$SPINNER_PID" 2>/dev/null || true
        wait "$SPINNER_PID" 2>/dev/null || true
    fi
    SPINNER_PID=""
    SPINNER_MSG=""
    printf "\r\033[K" >&2
}

# run_with_spinner "message" command [args...]
run_with_spinner() {
    local msg="$1"; shift
    start_spinner "$msg"
    local rc=0
    "$@" || rc=$?
    stop_spinner
    return $rc
}

# ── Progress bar ────────────────────────────────────────────────────────
progress_bar() {
    local current=$1 total=$2 width=${3:-40}
    [ "$total" -eq 0 ] && return 0
    local pct=$((current * 100 / total))
    local filled=$((current * width / total))
    local empty=$((width - filled))
    printf "\r  ${CYAN}[${NC}" >&2
    [ "$filled" -gt 0 ] && printf "%0.s█" $(seq 1 $filled) >&2
    [ "$empty" -gt 0 ] && printf "%0.s░" $(seq 1 $empty) >&2
    printf "${CYAN}]${NC} %3d%%" "$pct" >&2
}

# ── User prompts ────────────────────────────────────────────────────────
# confirm "question" → returns 0 (yes) or 1 (no)
confirm() {
    # Numeric confirmation (1 = yes/proceed, 2 = no/back). Numeric instead of
    # [Y/n] on purpose: a y/n regex with Cyrillic letters breaks under a non
    # UTF-8 locale (regcomp fails, =~ returns error) and silently treats "Y" as
    # "no", which aborted the install. Reads from the controlling terminal.
    local prompt="${1:-Continue?}"
    local yes_label="${2:-$(t confirm_yes)}"
    local no_label="${3:-$(t confirm_no)}"
    # Read from stdin: main() already points stdin at the controlling terminal
    # for interactive runs, and piped answers (automation) arrive on stdin too.
    local answer
    while true; do
        echo "" >&2
        echo -e "  ${WHITE}${prompt}${NC}" >&2
        echo -e "    ${CYAN}1)${NC} ${yes_label}" >&2
        echo -e "    ${CYAN}2)${NC} ${no_label}" >&2
        echo -ne "  ${BOLD}$(t confirm_choice)${NC} " >&2
        read -r answer || return 1
        answer="$(printf '%s' "$answer" | tr -d '[:space:]')"
        case "$answer" in
            1) return 0 ;;
            2) return 1 ;;
            *) log_warning "$(t invalid_choice)" ;;
        esac
    done
}

# read_choice "prompt" min max → echoes chosen number (returns 1 on EOF or invalid input)
read_choice() {
    local prompt="$1" min="$2" max="$3"
    local choice=""
    echo -ne "  ${WHITE}${prompt}${NC} " >&2
    if ! read -r choice; then
        echo "" >&2
        return 1
    fi
    choice="$(printf '%s' "$choice" | tr -d '[:space:]')"
    if [[ "$choice" =~ ^[0-9]+$ ]] && [ "$choice" -ge "$min" ] && [ "$choice" -le "$max" ]; then
        echo "$choice"
        return 0
    fi
    return 1
}

# ── OS & arch detection ─────────────────────────────────────────────────
# Safely read KEY from /etc/os-release line-by-line without sourcing it (B1-02).
_gv_os_release_get() {
    local key="$1" file="${2:-/etc/os-release}"
    if [ -z "${2:-}" ] && [ -n "${GOVLESS_OS_RELEASE:-}" ] && [ "${EUID:-$(id -u)}" -ne 0 ]; then
        file="$GOVLESS_OS_RELEASE"
    fi
    [ -r "$file" ] || return 1
    awk -v k="$key" '
        /^[[:space:]]*#/ || /^[[:space:]]*$/ { next }
        {
            line = $0
            sub(/^[[:space:]]+/, "", line)
            sub(/\r$/, "", line)
            eq = index(line, "=")
            if (eq < 2) next
            lhs = substr(line, 1, eq - 1)
            if (lhs != k) next
            val = substr(line, eq + 1)
            sub(/[[:space:]]+$/, "", val)
            if ((substr(val, 1, 1) == "\"" && substr(val, length(val), 1) == "\"") ||
                (substr(val, 1, 1) == "\047" && substr(val, length(val), 1) == "\047")) {
                val = substr(val, 2, length(val) - 2)
            }
            gsub(/\\"/, "\"", val)
            gsub(/\\\$/, "$", val)
            gsub(/\\`/, "`", val)
            gsub(/\\\\/, "\\", val)
            val_found = val
            has = 1
        }
        END {
            if (has) print val_found
        }
    ' "$file" 2>/dev/null
}

get_os() {
    local _os_file="/etc/os-release" _id=""
    if [ -n "${GOVLESS_OS_RELEASE:-}" ] && [ "${EUID:-$(id -u)}" -ne 0 ]; then
        _os_file="$GOVLESS_OS_RELEASE"
    fi
    if [ -f "$_os_file" ]; then
        _id=$(_gv_os_release_get ID "$_os_file") || _id=""
        echo "${_id:-linux}"
    else
        uname -s | tr '[:upper:]' '[:lower:]'
    fi
}

# ── Require a modern OS for a FRESH install ──────────────────────────────
# goVLESS pro relies on packages that ship with current distros (Python 3.10+, up-to-
# date system tools). A clean install on an old OS (e.g. Ubuntu 20.04) tends to
# break; an in-place UPDATE of an already-working install is NEVER blocked, so
# existing users on older systems keep getting fixes. Override: GOVLESS_ALLOW_OLD_OS=1.
require_fresh_os() {
    [ "${GOVLESS_ALLOW_OLD_OS:-0}" = "1" ] && return 0
    local _os_file="/etc/os-release"
    if [ -n "${GOVLESS_OS_RELEASE:-}" ] && [ "${EUID:-$(id -u)}" -ne 0 ]; then
        _os_file="$GOVLESS_OS_RELEASE"
    fi
    [ -f "$_os_file" ] || return 0
    local _id="" _ver="" _pretty="" _ok=1
    _id=$(_gv_os_release_get ID "$_os_file") || _id=""
    _ver=$(_gv_os_release_get VERSION_ID "$_os_file") || _ver=""
    [ -n "$_ver" ] || _ver="0"
    _pretty=$(_gv_os_release_get PRETTY_NAME "$_os_file") || _pretty=""
    [ -n "$_pretty" ] || _pretty="${_id} ${_ver}"
    case "$_id" in
        ubuntu) awk -v v="$_ver" 'BEGIN{exit !(v+0 >= 24.04)}' || _ok=0 ;;
        debian) awk -v v="$_ver" 'BEGIN{exit !(v+0 >= 12)}'    || _ok=0 ;;
        *)      _ok=1 ;;
    esac
    [ "$_ok" = 1 ] && return 0
    print_header "$(t os_too_old_title)"
    log_error "$(tf os_too_old_cur "$_pretty")"
    echo "" >&2
    echo -e "  $(t os_too_old_why1)" >&2
    echo -e "  $(t os_too_old_why2)" >&2
    echo "" >&2
    echo -e "  ${YELLOW}${BOLD}$(t os_too_old_action)${NC}" >&2
    echo -e "  ${DIM}$(t os_too_old_update_ok)${NC}" >&2
    exit 1
}

# ── Detect a foreign service holding / configured for port 443 ───────────
# goVLESS serves VLESS on :443; a Telegram MTProxy (goTelegram/telemt) or any
# other 443 listener fights xray for the port (only one can bind it), so the VPN
# works only intermittently. Detect known TG-proxy units + any non-xray :443
# listener. Sets GV_443_CONFLICT; returns 1 on conflict. Override: GOVLESS_ALLOW_443_CONFLICT=1.
GV_443_CONFLICT=""
GV_443_KIND=""
detect_443_conflict() {
    GV_443_KIND=""
    GV_443_CONFLICT=""
    [ "${GOVLESS_ALLOW_443_CONFLICT:-0}" = "1" ] && return 0
    local _units _foreign
    _units=$(systemctl list-unit-files --type=service --no-legend 2>/dev/null \
        | awk '{print $1}' | grep -iE '^(telemt|gotelegram|mtg|mtproto|mtprotoproxy)' | sort -u | tr '\n' ' ')
    _foreign=$(ss -H -ltnp 2>/dev/null | awk '$4 ~ /:443$/{print}' \
        | grep -oE '"[^"]+"' | tr -d '"' | grep -viE '^xray' | sort -u | tr '\n' ' ')
    _units=$(echo "$_units" | tr -s ' ' | sed 's/^ *//;s/ *$//')
    _foreign=$(echo "$_foreign" | tr -s ' ' | sed 's/^ *//;s/ *$//')
    if [ -n "$_foreign" ]; then
        GV_443_CONFLICT="$_foreign"; GV_443_KIND="listener"; return 1
    elif [ -n "$_units" ]; then
        GV_443_CONFLICT="$_units"; GV_443_KIND="service"; return 1
    fi
    return 0
}

get_arch() {
    local arch
    arch=$(uname -m)
    case "$arch" in
        x86_64|amd64) echo "amd64" ;;
        aarch64|arm64) echo "arm64" ;;
        armv7*|armhf)  echo "armv7" ;;
        *)             echo "$arch" ;;
    esac
}

get_pkg_manager() {
    if command -v apt-get &>/dev/null; then echo "apt"
    elif command -v dnf &>/dev/null; then echo "dnf"
    elif command -v yum &>/dev/null; then echo "yum"
    elif command -v apk &>/dev/null; then echo "apk"
    else echo "unknown"
    fi
}

# ── APT lock handling ───────────────────────────────────────────────────
# Ждём, пока система освободит apt/dpkg-локи. На СВЕЖЕЗАГРУЖЕННОМ сервере
# Ubuntu сама запускает unattended-upgrades + apt-daily(-upgrade).timer, и они
# держат lock-frontend 10-15 минут. Прежний таймаут 120с был сильно мал:
# установка падала с "APT lock timeout (120s)" → "apt-get update failed".
# Ждём до 15 минут, объясняя пользователю что происходит и кто держит лок.
APT_LOCK_TIMEOUT="${APT_LOCK_TIMEOUT:-900}"
_apt_lock_held() {
    local lf="$1"
    [ -e "$lf" ] || return 1
    # apt-get / dpkg / unattended-upgrades use POSIX fcntl(F_SETLK) locks, which
    # BSD flock(2) cannot see on Linux (R4-L01). Probe POSIX lockf first (and
    # also check BSD flock so flock-based callers/tests are detected too).
    if command -v python3 >/dev/null 2>&1; then
        [ -r "$lf" ] || return 1
        python3 - "$lf" <<'PYEOF' 2>/dev/null
import errno, fcntl, sys

path = sys.argv[1]
try:
    try:
        f = open(path, "r+b")
        posix_mode = fcntl.LOCK_EX
    except PermissionError:
        f = open(path, "rb")
        posix_mode = fcntl.LOCK_SH
    with f:
        fd = f.fileno()
        try:
            fcntl.lockf(fd, posix_mode | fcntl.LOCK_NB)
            fcntl.lockf(fd, fcntl.LOCK_UN)
        except OSError as e:
            if e.errno in (errno.EAGAIN, errno.EACCES, errno.EWOULDBLOCK):
                sys.exit(0)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            fcntl.flock(fd, fcntl.LOCK_UN)
        except OSError as e:
            if e.errno in (errno.EAGAIN, errno.EACCES, errno.EWOULDBLOCK):
                sys.exit(0)
except Exception:
    sys.exit(1)
sys.exit(1)
PYEOF
        return $?
    elif command -v fuser >/dev/null 2>&1; then
        fuser "$lf" >/dev/null 2>&1
        return $?
    elif command -v flock >/dev/null 2>&1; then
        [ -r "$lf" ] || return 1
        flock -n "$lf" true 2>/dev/null && return 1 || return 0
    fi
    return 1
}

_apt_any_locked() {
    local -a _locks=(
        /var/lib/dpkg/lock-frontend
        /var/lib/dpkg/lock
        /var/lib/apt/lists/lock
        /var/cache/apt/archives/lock
    )
    if [ -n "${GOVLESS_APT_LOCK_FILES+x}" ]; then
        IFS=':' read -r -a _locks <<< "$GOVLESS_APT_LOCK_FILES"
    fi
    local lf
    for lf in "${_locks[@]}"; do
        [ -n "$lf" ] && _apt_lock_held "$lf" && return 0
    done
    return 1
}

# Check whether a dpkg process is currently running (conservative if undetermined).
_gv_dpkg_running() {
    if command -v pgrep >/dev/null 2>&1; then
        pgrep -x dpkg >/dev/null 2>&1
        return $?
    fi
    if [ -d /proc ]; then
        local _c
        for _c in /proc/[0-9]*/comm; do
            [ -r "$_c" ] || continue
            [ "$(cat "$_c" 2>/dev/null || true)" = "dpkg" ] && return 0
        done
        return 1
    fi
    return 0
}

# Pause active background APT timers so unattended-upgrades does not grab the
# dpkg lock mid-install. Tracks paused timers in exported _GV_PAUSED_APT_TIMERS
# and records owner PID in non-exported _GV_APT_PAUSE_OWNER_PID so only the
# owning shell resumes them on EXIT.
_gv_pause_apt_background() {
    [ "${GOVLESS_NO_PAUSE_APT:-0}" = "1" ] && return 0
    # Never stop timers from a subshell: subshells lack our EXIT trap to restore
    # them and their _GV_PAUSED_APT_TIMERS updates are discarded on subshell exit.
    [ "${BASHPID:-$$}" = "$$" ] || return 0
    local _sysd_dir="/run/systemd/system"
    if [ "${EUID:-$(id -u)}" -ne 0 ]; then
        [ "${GOVLESS_APT_PAUSE_TEST:-0}" = "1" ] || return 0
        _sysd_dir="${GOVLESS_SYSTEMD_RUN_DIR:-/run/systemd/system}"
    fi
    [ -d "$_sysd_dir" ] && command -v systemctl >/dev/null 2>&1 || return 0

    local _t _cur=" ${_GV_PAUSED_APT_TIMERS:-} "
    for _t in apt-daily.timer apt-daily-upgrade.timer; do
        if systemctl is-active --quiet "$_t" 2>/dev/null; then
            if systemctl stop "$_t" >/dev/null 2>&1; then
                case "$_cur" in
                    *" $_t "*) ;;
                    *)
                        _GV_PAUSED_APT_TIMERS="${_GV_PAUSED_APT_TIMERS:+${_GV_PAUSED_APT_TIMERS} }$_t"
                        _cur=" ${_GV_PAUSED_APT_TIMERS} "
                        ;;
                esac
            fi
        fi
    done
    export _GV_PAUSED_APT_TIMERS="${_GV_PAUSED_APT_TIMERS:-}"
    if [ -n "${_GV_PAUSED_APT_TIMERS:-}" ] && [ -z "${_GV_APT_PAUSE_OWNER_PID:-}" ]; then
        _GV_APT_PAUSE_OWNER_PID="${BASHPID:-$$}"
    fi
    if ! _gv_dpkg_running; then
        local _svc
        for _svc in apt-daily.service packagekit.service; do
            systemctl stop --no-block "$_svc" >/dev/null 2>&1 || true
        done
    fi
    return 0
}

# Re-start background APT timers that this shell (or bootstrap.sh handoff) paused.
_gv_resume_apt_background() {
    [ "${_GV_APT_PAUSE_OWNER_PID:-}" = "${BASHPID:-$$}" ] || return 0
    [ -n "${_GV_PAUSED_APT_TIMERS:-}" ] || return 0
    local _sysd_dir="/run/systemd/system"
    if [ "${EUID:-$(id -u)}" -ne 0 ]; then
        [ "${GOVLESS_APT_PAUSE_TEST:-0}" = "1" ] || return 0
        _sysd_dir="${GOVLESS_SYSTEMD_RUN_DIR:-/run/systemd/system}"
    fi
    [ -d "$_sysd_dir" ] && command -v systemctl >/dev/null 2>&1 || return 0

    local -a _timers=()
    IFS=' ' read -r -a _timers <<< "$_GV_PAUSED_APT_TIMERS"
    local _t
    for _t in "${_timers[@]}"; do
        case "$_t" in
            apt-daily.timer|apt-daily-upgrade.timer)
                systemctl start --no-block "$_t" >/dev/null 2>&1 || true
                ;;
        esac
    done
    _GV_PAUSED_APT_TIMERS=""
    export _GV_PAUSED_APT_TIMERS=""
    return 0
}

# Politely ask Ubuntu's /usr/bin/unattended-upgrade to finish its active
# MinimalSteps package cleanly and exit. Sends SIGTERM ONLY (never SIGKILL),
# strictly excluding unattended-upgrade-shutdown, dpkg, apt-get, apt, and our
# own PID/ancestors.
_gv_request_unattended_upgrade_stop() {
    [ "${GOVLESS_NO_STOP_UNATTENDED:-0}" = "1" ] && return 0
    local _proc_root="/proc"
    if [ "${EUID:-$(id -u)}" -ne 0 ]; then
        [ -n "${GOVLESS_UNATTENDED_PROC_ROOT:-}" ] || return 0
        _proc_root="$GOVLESS_UNATTENDED_PROC_ROOT"
    fi
    _gv_pause_apt_background
    [ -d "$_proc_root" ] || return 0

    if command -v python3 >/dev/null 2>&1; then
        python3 - "$_proc_root" "$$" "${BASHPID:-$$}" <<'PYEOF' 2>/dev/null || true
import os, re, signal, sys

proc_root = sys.argv[1]
exclude = {0, 1, os.getpid(), os.getppid()}
for raw in sys.argv[2:]:
    try:
        exclude.add(int(raw))
    except ValueError:
        pass

if os.path.isdir("/proc"):
    cur = os.getpid()
    seen = set()
    while cur > 1 and cur not in seen:
        seen.add(cur)
        exclude.add(cur)
        try:
            with open(f"/proc/{cur}/status", "r", encoding="utf-8", errors="ignore") as f:
                ppid = 0
                for line in f:
                    if line.startswith("PPid:"):
                        ppid = int(line.split(":", 1)[1].strip())
                        break
            cur = ppid
        except Exception:
            break

EXACT_TARGETS = ("/usr/bin/unattended-upgrade", "/bin/unattended-upgrade")
DENYLIST = {"dpkg", "apt-get", "apt", "unattended-upgrade-shutdown"}
PY_BIN_RE = re.compile(r"^python(\d+(\.\d+)*)?$")
NOARG_FLAGS = set("BEIOPSbdiqsuvx")
ARG_FLAGS = set("WXQ")

def is_unattended_upgrade(argv):
    if not argv:
        return False
    arg0 = argv[0]
    base0 = os.path.basename(arg0)
    if base0 in DENYLIST:
        return False
    if arg0 in EXACT_TARGETS:
        return True
    if PY_BIN_RE.match(base0):
        i = 1
        n = len(argv)
        while i < n:
            a = argv[i]
            if a == "--":
                i += 1
                break
            if a == "-" or not a.startswith("-"):
                break
            if a.startswith("--"):
                return False
            flags = a[1:]
            j = 0
            while j < len(flags):
                ch = flags[j]
                if ch in NOARG_FLAGS:
                    j += 1
                elif ch in ARG_FLAGS:
                    if j + 1 < len(flags):
                        break
                    if i + 1 >= n:
                        return False
                    i += 1
                    break
                else:
                    return False
            i += 1
        if i >= n:
            return False
        script = argv[i]
        if script == "-" or os.path.basename(script) in DENYLIST:
            return False
        return script in EXACT_TARGETS
    return False

def is_root_proc(proc_dir):
    try:
        with open(os.path.join(proc_dir, "status"), "r", encoding="utf-8", errors="ignore") as f:
            for line in f:
                if line.startswith("Uid:"):
                    parts = line.split(":", 1)[1].split()
                    return bool(parts) and parts[0] == "0"
    except OSError:
        return False
    return False

try:
    entries = os.listdir(proc_root)
except OSError:
    sys.exit(0)

for name in entries:
    if not name.isdigit():
        continue
    pid = int(name)
    if pid <= 1 or pid in exclude:
        continue
    try:
        with open(os.path.join(proc_root, name, "cmdline"), "rb") as f:
            raw = f.read(65536)
    except OSError:
        continue
    if not raw:
        continue
    argv = [p.decode("utf-8", "ignore") for p in raw.split(b"\x00") if p]
    if is_unattended_upgrade(argv):
        if os.geteuid() == 0 and proc_root == "/proc":
            if not is_root_proc(os.path.join(proc_root, name)):
                continue
        try:
            os.kill(pid, signal.SIGTERM)
        except OSError:
            pass
PYEOF
    else
        local _anc=" $$ ${BASHPID:-$$} ${PPID:-0} " _cur="${BASHPID:-$$}" _hop=0 _pp _sline
        if [ -d /proc ]; then
            while [ "${_cur:-0}" -gt 1 ] && [ "$_hop" -lt 32 ]; do
                _anc="${_anc}${_cur} "
                _pp=""
                if [ -r "/proc/${_cur}/status" ]; then
                    while IFS= read -r _sline; do
                        case "$_sline" in
                            PPid:*)
                                _sline="${_sline#PPid:}"
                                read -r _pp _ <<< "$_sline" || _pp=""
                                break
                                ;;
                        esac
                    done < "/proc/${_cur}/status" 2>/dev/null || true
                fi
                case "$_pp" in ''|*[!0-9]*) break ;; esac
                [ "$_pp" != "$_cur" ] || break
                _cur="$_pp"
                _hop=$((_hop + 1))
            done
        fi
        local _d _pid _a _arg0 _base0 _matched _idx _argc _bad _tok _fl _fi _flen _ch _script _sbase _uid
        local -a _argv=()
        for _d in "$_proc_root"/[0-9]*; do
            [ -r "$_d/cmdline" ] || continue
            _pid="${_d##*/}"
            case "$_pid" in ''|*[!0-9]*) continue ;; esac
            if [ "$_pid" -le 1 ]; then continue; fi
            case "$_anc" in *" $_pid "*) continue ;; esac
            _argv=()
            {
                while IFS= read -r -d '' _a || [ -n "$_a" ]; do
                    if [ -n "$_a" ]; then
                        _argv+=("$_a")
                    fi
                done < "$_d/cmdline"
            } 2>/dev/null || continue
            [ ${#_argv[@]} -gt 0 ] || continue
            _arg0="${_argv[0]}"
            _base0="${_arg0##*/}"
            case "$_base0" in
                dpkg|apt-get|apt|unattended-upgrade-shutdown) continue ;;
            esac
            _matched=0
            case "$_arg0" in
                /usr/bin/unattended-upgrade|/bin/unattended-upgrade)
                    _matched=1
                    ;;
                *)
                    if [[ "$_base0" =~ ^python([0-9]+(\.[0-9]+)*)?$ ]]; then
                        _idx=1
                        _argc=${#_argv[@]}
                        _bad=0
                        while [ "$_idx" -lt "$_argc" ]; do
                            _tok="${_argv[$_idx]}"
                            if [ "$_tok" = "--" ]; then
                                _idx=$((_idx + 1))
                                break
                            fi
                            if [ "$_tok" = "-" ] || [[ "$_tok" != -* ]]; then
                                break
                            fi
                            if [[ "$_tok" == --* ]]; then
                                _bad=1
                                break
                            fi
                            _fl="${_tok#-}"
                            _fi=0
                            _flen=${#_fl}
                            while [ "$_fi" -lt "$_flen" ]; do
                                _ch="${_fl:$_fi:1}"
                                case "$_ch" in
                                    B|E|I|O|P|S|b|d|i|q|s|u|v|x)
                                        _fi=$((_fi + 1))
                                        ;;
                                    W|X|Q)
                                        if [ $((_fi + 1)) -lt "$_flen" ]; then
                                            break
                                        fi
                                        _idx=$((_idx + 1))
                                        if [ "$_idx" -ge "$_argc" ]; then
                                            _bad=1
                                        fi
                                        break
                                        ;;
                                    *)
                                        _bad=1
                                        break
                                        ;;
                                esac
                            done
                            if [ "$_bad" -eq 1 ]; then break; fi
                            _idx=$((_idx + 1))
                        done
                        if [ "$_bad" -eq 0 ] && [ "$_idx" -lt "$_argc" ]; then
                            _script="${_argv[$_idx]}"
                            _sbase="${_script##*/}"
                            case "$_sbase" in
                                dpkg|apt-get|apt|unattended-upgrade-shutdown) ;;
                                *)
                                    case "$_script" in
                                        /usr/bin/unattended-upgrade|/bin/unattended-upgrade)
                                            _matched=1
                                            ;;
                                    esac
                                    ;;
                            esac
                        fi
                    fi
                    ;;
            esac
            [ "$_matched" -eq 1 ] || continue
            if [ "${EUID:-$(id -u)}" -eq 0 ] && [ "$_proc_root" = "/proc" ]; then
                _uid=""
                if [ -r "$_d/status" ]; then
                    while IFS= read -r _sline; do
                        case "$_sline" in
                            Uid:*)
                                _sline="${_sline#Uid:}"
                                read -r _uid _ <<< "$_sline" || _uid=""
                                break
                                ;;
                        esac
                    done < "$_d/status" 2>/dev/null || true
                fi
                [ "$_uid" = "0" ] || continue
            fi
            kill -TERM "$_pid" 2>/dev/null || true
        done
    fi
    return 0
}

apt_lock_wait() {
    local timeout="${1:-$APT_LOCK_TIMEOUT}"
    local elapsed=0 holder="" lf _flf="" _saved_spinner=""
    local -a _locks=(
        /var/lib/dpkg/lock-frontend
        /var/lib/dpkg/lock
        /var/lib/apt/lists/lock
        /var/cache/apt/archives/lock
    )
    if [ -n "${GOVLESS_APT_LOCK_FILES+x}" ]; then
        IFS=':' read -r -a _locks <<< "$GOVLESS_APT_LOCK_FILES"
    fi
    while _apt_any_locked; do
        if [ -n "${SPINNER_PID:-}" ]; then
            _saved_spinner="${SPINNER_MSG:-}"
            stop_spinner
        fi
        if [ "$elapsed" -ge "$timeout" ]; then
            log_error "$(tf apt_lock_timeout "$timeout")"
            log_warning "$(t apt_lock_hint)"
            return 1
        fi
        if [ "$elapsed" -eq 0 ]; then
            if command -v fuser >/dev/null 2>&1; then
                for lf in "${_locks[@]}"; do
                    [ -e "$lf" ] || continue
                    _flf="$lf"
                    case "$_flf" in -*) _flf="./$_flf" ;; esac
                    holder=$(LC_ALL=C fuser -v "$_flf" 2>&1 | awk 'NR>1 && NF>=4 && $NF !~ /:$/ && $NF != "COMMAND" {print $NF; exit}') || true
                    [ -n "$holder" ] && break
                done
            fi
            log_dim "$(tf apt_lock_waiting "${holder:-apt}")"
            _gv_request_unattended_upgrade_stop
        elif [ "$elapsed" -eq 10 ]; then
            _gv_request_unattended_upgrade_stop
        elif [ $((elapsed % 30)) -eq 0 ]; then
            log_dim "$(tf apt_lock_still "$elapsed" "$timeout")"
        fi
        sleep 2
        elapsed=$((elapsed + 2))
    done
    if [ "$elapsed" -gt 0 ]; then
        if [ "${EUID:-$(id -u)}" -eq 0 ] && command -v dpkg >/dev/null 2>&1 \
            && ! _apt_any_locked \
            && [ -n "$(dpkg --audit 2>/dev/null || true)" ]; then
            DEBIAN_FRONTEND=noninteractive UCF_FORCE_CONFFOLD=1 \
                dpkg --force-confdef --force-confold --configure -a </dev/null >/dev/null 2>&1 || true
        fi
        log_success "$(t apt_lock_free)"
    fi
    if [ -n "$_saved_spinner" ]; then
        start_spinner "$_saved_spinner"
    fi
    return 0
}

apt_update() {
    local _force=0
    [ "${1:-}" = "--force" ] && _force=1
    if [ "$_force" -eq 0 ] && [ "${GOVLESS_APT_UPDATED:-0}" = "1" ]; then
        return 0
    fi
    apt_lock_wait || return 1
    # A single apt-get update refreshes every healthy repo before exiting non-zero
    # if a broken third-party repo (expired GPG key, 404, etc.) fails.
    if apt-get -o DPkg::Lock::Timeout=300 update -qq 2>/dev/null; then
        export GOVLESS_APT_UPDATED=1
        return 0
    fi
    # Succeed as long as healthy base archive lists (Ubuntu/Debian) are populated.
    local _pol=""
    _pol=$(apt-cache policy 2>/dev/null || true)
    if grep -qE "https?://|o=(Ubuntu|Debian)|resolute|plucky|noble|jammy|trixie|bookworm|/(updates|security)" <<<"$_pol"; then
        log_dim "$(t apt_thirdparty_repo_warn)"
        export GOVLESS_APT_UPDATED=1
        return 0
    fi
    return 1
}

apt_install() {
    apt_lock_wait || return 1
    # A broken third-party repo (expired GPG key, 404) can make apt refuse to
    # proceed. Our deps live in the Ubuntu archive, so try a normal install
    # first; if cached lists were stale, refresh once via apt_update --force and
    # retry before tolerating unsigned third-party repo metadata.
    DEBIAN_FRONTEND=noninteractive apt-get -o DPkg::Lock::Timeout=300 install -y -qq "$@" >/dev/null 2>&1 && return 0
    if [ "${GOVLESS_APT_UPDATED:-0}" = "1" ]; then
        apt_update --force || true
        DEBIAN_FRONTEND=noninteractive apt-get -o DPkg::Lock::Timeout=300 install -y -qq "$@" >/dev/null 2>&1 && return 0
    fi
    # Only tolerate a broken third-party repo's metadata (e.g. cloudflared GPG).
    # Packages stay signed: AllowUnauthenticated would disable signature checks
    # for all sources and allow package substitution on HTTP mirrors (QA S-08).
    DEBIAN_FRONTEND=noninteractive apt-get -o DPkg::Lock::Timeout=300 install -y -qq \
        -o Acquire::AllowInsecureRepositories=true \
        "$@" >/dev/null 2>&1
}

# ── Dependency management ───────────────────────────────────────────────
CRITICAL_DEPS=(curl jq openssl qrencode sqlite3 python3 socat)
OPTIONAL_DEPS=(git nginx certbot file expect dnsutils)

# Install cron/crontab without pulling an MTA (exim4) on Debian/Ubuntu, and
# enable the cron daemon on RHEL/Rocky/Alma/Fedora (cronie/crond) and Alpine (dcron).
ensure_cron_installed() {
    local pm
    pm="$(get_pkg_manager)"
    if command -v crontab >/dev/null 2>&1; then
        case "$pm" in
            apt)     systemctl enable --now cron >/dev/null 2>&1 || service cron start >/dev/null 2>&1 || true ;;
            dnf|yum) systemctl enable --now crond >/dev/null 2>&1 || service crond start >/dev/null 2>&1 || true ;;
            apk)     rc-update add dcron default >/dev/null 2>&1 || true
                     rc-service dcron start >/dev/null 2>&1 || true ;;
        esac
        return 0
    fi
    case "$pm" in
        apt)
            apt_lock_wait || return 1
            if ! DEBIAN_FRONTEND=noninteractive apt-get -o DPkg::Lock::Timeout=300 \
                install -y -qq --no-install-recommends cron >/dev/null 2>&1; then
                apt_update --force || return 1
                DEBIAN_FRONTEND=noninteractive apt-get -o DPkg::Lock::Timeout=300 \
                    install -y -qq --no-install-recommends cron >/dev/null 2>&1 \
                || return 1
            fi
            systemctl enable --now cron >/dev/null 2>&1 || service cron start >/dev/null 2>&1 || true
            ;;
        dnf)
            dnf install -y -q cronie >/dev/null 2>&1 || return 1
            systemctl enable --now crond >/dev/null 2>&1 || service crond start >/dev/null 2>&1 || true
            ;;
        yum)
            yum install -y -q cronie >/dev/null 2>&1 || return 1
            systemctl enable --now crond >/dev/null 2>&1 || service crond start >/dev/null 2>&1 || true
            ;;
        apk)
            apk add --no-cache -q dcron >/dev/null 2>&1 || return 1
            rc-update add dcron default >/dev/null 2>&1 || true
            rc-service dcron start >/dev/null 2>&1 || crond >/dev/null 2>&1 || true
            ;;
        *)
            return 1
            ;;
    esac
    command -v crontab >/dev/null 2>&1
}

_gv_install_pkgs() {
    case "$(get_pkg_manager)" in
        apt) apt_update && apt_install "$@" ;;
        dnf) dnf install -y -q "$@" >/dev/null 2>&1 ;;
        yum) yum install -y -q "$@" >/dev/null 2>&1 ;;
        apk) apk add --no-cache -q "$@" >/dev/null 2>&1 ;;
        *)   return 1 ;;
    esac
}

_gv_dpkg_installed() {
    local _p _out
    command -v dpkg >/dev/null 2>&1 || return 1
    for _p in "$@"; do
        _out="$(dpkg -s "$_p" 2>/dev/null)" || return 1
        printf '%s\n' "$_out" | grep -q '^Status: install ok installed$' || return 1
    done
    return 0
}

install_dependencies() {
    local pm
    pm="$(get_pkg_manager)"
    local missing=() extra_req=() extra_opt=() batch=() seen=" "
    local need_cron=false cmd pkg

    for cmd in "${CRITICAL_DEPS[@]}"; do
        if ! command -v "$cmd" &>/dev/null; then
            missing+=("$cmd")
            seen="${seen}${cmd} "
        fi
    done
    command -v crontab >/dev/null 2>&1 || need_cron=true

    if [ "$pm" = "apt" ] && [ $# -gt 0 ]; then
        for pkg in "$@"; do
            [ -n "$pkg" ] || continue
            case "$seen" in
                *" ${pkg} "*) continue ;;
            esac
            if _gv_dpkg_installed "$pkg"; then
                continue
            fi
            seen="${seen}${pkg} "
            case "$pkg" in
                python3-venv|python3-pip) extra_opt+=("$pkg") ;;
                *)                        extra_req+=("$pkg") ;;
            esac
        done
    fi

    if [ "$pm" = "apt" ]; then
        batch=("${missing[@]}" "${extra_req[@]}" "${extra_opt[@]}")
        if [ ${#batch[@]} -gt 0 ]; then
            log_info "$(tf deps_installing "${batch[*]}")"
            apt_update || { log_error "$(t apt_update_failed)"; return 1; }
            if ! apt_install "${batch[@]}"; then
                if [ ${#extra_opt[@]} -gt 0 ]; then
                    # Keep python3-venv/python3-pip non-fatal if a distro lacks one
                    # so install_phase_a.sh can still run its versioned venv fallback.
                    local req_only=("${missing[@]}" "${extra_req[@]}")
                    if [ ${#req_only[@]} -gt 0 ]; then
                        apt_install "${req_only[@]}" || {
                            log_error "$(tf deps_install_failed "${req_only[*]}")"
                            return 1
                        }
                    fi
                    local _opkg
                    for _opkg in "${extra_opt[@]}"; do
                        apt_install "$_opkg" || true
                    done
                else
                    log_error "$(tf deps_install_failed "${batch[*]}")"
                    return 1
                fi
            fi
            log_success "$(t deps_installed)"
        fi
    elif [ ${#missing[@]} -gt 0 ]; then
        log_info "$(tf deps_installing "${missing[*]}")"
        _gv_install_pkgs "${missing[@]}" || {
            log_error "$(tf deps_install_failed "${missing[*]}")"
            return 1
        }
        log_success "$(t deps_installed)"
    fi

    if $need_cron; then
        log_info "$(tf deps_installing "cron")"
        ensure_cron_installed || {
            log_error "$(tf deps_install_failed "cron")"
            return 1
        }
        if [ ${#batch[@]} -eq 0 ] && [ ${#missing[@]} -eq 0 ]; then
            log_success "$(t deps_installed)"
        fi
    else
        ensure_cron_installed >/dev/null 2>&1 || true
    fi
    # Speed-up: enable BBR congestion control (best-effort, never fatal).
    enable_bbr
    return 0
}

# ── Preflight: verify + install everything the installer needs, up front ──
# Runs once at startup (before any mode is chosen) so a missing tool can never
# surface as a confusing mid-install failure. command -> package mapping;
# base-system tools (grep/sed/awk/tar/gzip/systemctl...) are assumed present.
preflight_deps() {
    local pm dig_pkg="dnsutils" cron_pkg="cron"
    pm="$(get_pkg_manager)"
    case "$pm" in
        dnf|yum) dig_pkg="bind-utils"; cron_pkg="cronie" ;;
        apk)     dig_pkg="bind-tools"; cron_pkg="dcron" ;;
    esac
    declare -A _pkg_for=(
        [curl]=curl [jq]=jq [openssl]=openssl [qrencode]=qrencode
        [expect]=expect [sqlite3]=sqlite3 [dig]="$dig_pkg" [python3]=python3
        [tar]=tar [gzip]=gzip
    )
    local need=() seen_pkg="" need_cron=false
    local cmd pkg
    for cmd in "${!_pkg_for[@]}"; do
        if ! command -v "$cmd" >/dev/null 2>&1; then
            pkg="${_pkg_for[$cmd]}"
            case " $seen_pkg " in *" $pkg "*) : ;; *) need+=("$pkg"); seen_pkg="$seen_pkg $pkg" ;; esac
        fi
    done
    command -v crontab >/dev/null 2>&1 || need_cron=true

    if [ ${#need[@]} -eq 0 ] && ! $need_cron; then
        ensure_cron_installed >/dev/null 2>&1 || true
        log_success "$(t preflight_ok)"
        enable_bbr
        return 0
    fi

    _gv_pause_apt_background
    local display_need=("${need[@]}")
    $need_cron && display_need+=("$cron_pkg")
    _gv_preflight_run() {
        if [ $# -gt 0 ]; then
            _gv_install_pkgs "$@" || return 1
        fi
        ensure_cron_installed
    }
    if ! gv_step "$(tf preflight_installing "${display_need[*]}")" _gv_preflight_run "${need[@]}"; then
        log_error "$(tf preflight_failed "${display_need[*]}")"; return 1
    fi
    if [ "$pm" = "apt" ] && [ ${#need[@]} -gt 0 ]; then
        export GOVLESS_APT_UPDATED=1
    fi
    # Verify the criticals are now actually runnable.
    local cmd2 still=()
    for cmd2 in curl jq openssl qrencode expect sqlite3 python3 dig crontab; do
        command -v "$cmd2" >/dev/null 2>&1 || still+=("$cmd2")
    done
    if [ ${#still[@]} -gt 0 ]; then
        log_error "$(tf preflight_failed "${still[*]}")"
        return 1
    fi
    log_success "$(t preflight_ok)"
    enable_bbr
    return 0
}

# ── Enable BBR congestion control ───────────────────────────────────────
# BBR (+ fq qdisc) markedly improves TCP throughput on lossy / long-haul
# links — exactly the VLESS use-case. Idempotent, kernel-guarded, and
# never fatal to the install.
enable_bbr() {
    local cur_cc
    cur_cc=$(sysctl -n net.ipv4.tcp_congestion_control 2>/dev/null)
    if [ "$cur_cc" = "bbr" ]; then
        log_success "$(t bbr_already)"
        return 0
    fi
    log_info "$(t bbr_enabling)"
    # bbr is built-in on kernel >= 4.9; otherwise try to load the module.
    local _avail_cc=""
    _avail_cc=$(sysctl -n net.ipv4.tcp_available_congestion_control 2>/dev/null || true)
    if ! grep -qw bbr <<<"$_avail_cc"; then
        modprobe tcp_bbr 2>/dev/null || true
        _avail_cc=$(sysctl -n net.ipv4.tcp_available_congestion_control 2>/dev/null || true)
    fi
    if ! grep -qw bbr <<<"$_avail_cc"; then
        log_warning "$(t bbr_unsupported)"
        return 0
    fi
    # Persistent, idempotent drop-in.
    cat > /etc/sysctl.d/99-govless-bbr.conf <<'SYSCTL'
# goVLESS: BBR + buffer/MTU tuning for smoother VLESS, fewer stalls
net.core.default_qdisc = fq
net.ipv4.tcp_congestion_control = bbr
net.core.rmem_max = 16777216
net.core.wmem_max = 16777216
net.ipv4.tcp_rmem = 4096 87380 16777216
net.ipv4.tcp_wmem = 4096 65536 16777216
net.ipv4.tcp_fastopen = 3
net.ipv4.tcp_mtu_probing = 1
net.ipv4.tcp_slow_start_after_idle = 0
net.core.netdev_max_backlog = 16384
SYSCTL
    sysctl --system >/dev/null 2>&1 || sysctl -p /etc/sysctl.d/99-govless-bbr.conf >/dev/null 2>&1
    cur_cc=$(sysctl -n net.ipv4.tcp_congestion_control 2>/dev/null)
    if [ "$cur_cc" = "bbr" ]; then
        log_success "$(t bbr_enabled)"
    else
        log_warning "$(t bbr_unsupported)"
    fi
}

# ── IP detection ────────────────────────────────────────────────────────
_valid_ipv6() {
    local ip="${1:-}"
    ip="${ip#[}"; ip="${ip%]}"
    [[ "$ip" == *:* ]] || return 1
    command -v python3 >/dev/null 2>&1 || return 1
    python3 - "$ip" <<'PYEOF' 2>/dev/null
import ipaddress, sys
try:
    a = ipaddress.ip_address(sys.argv[1])
except ValueError:
    sys.exit(1)
if a.version != 6 or not a.is_global or a.ipv4_mapped is not None:
    sys.exit(1)
sys.exit(0)
PYEOF
}

get_server_ip() {
    local raw_ip svc
    # Prefer IPv4 over HTTPS first so dual-stack hosts never fail _valid_ip
    for svc in https://api.ipify.org https://ifconfig.me/ip https://icanhazip.com https://ipinfo.io/ip; do
        raw_ip=$(curl -q -4 -fsSL --max-time 8 "$svc" 2>/dev/null | tr -d '[:space:]') || raw_ip=""
        if _valid_ip "$raw_ip"; then
            echo "$raw_ip"
            return 0
        fi
    done
    # Fallback to local IPv4 global interface
    raw_ip=$(ip -4 -o addr show scope global 2>/dev/null | awk '{sub(/\/.*/,"",$4); print $4; exit}') || raw_ip=""
    if _valid_ip "$raw_ip"; then
        echo "$raw_ip"
        return 0
    fi
    # IPv6-only VPS fallback: HTTPS IPv6 echo endpoints, then local global IPv6 interface
    for svc in https://api64.ipify.org https://ifconfig.me/ip https://icanhazip.com; do
        raw_ip=$(curl -q -6 -fsSL --max-time 8 "$svc" 2>/dev/null | tr -d '[:space:]') || raw_ip=""
        if _valid_ipv6 "$raw_ip"; then
            echo "$raw_ip"
            return 0
        fi
    done
    raw_ip=$(ip -6 -o addr show scope global 2>/dev/null | awk '{sub(/\/.*/,"",$4); print $4; exit}') || raw_ip=""
    if _valid_ipv6 "$raw_ip"; then
        echo "$raw_ip"
        return 0
    fi
    log_error "$(t common_no_server_ip)"
    return 1
}


_valid_ip() {
    # Strict: rejects 127.x (loopback), 10.x / 172.16-31.x / 192.168.x
    # (RFC 1918), 169.254.x (link-local), 0.0.0.0, 255.255.255.255, and
    # multicast/reserved (>= 224). We never want to advertise these as
    # the VPN server address in a vless:// link.
    local ip="$1"
    [[ -z "$ip" ]] && return 1
    local IFS='.'
    read -ra o <<< "$ip"
    [[ ${#o[@]} -ne 4 ]] && return 1
    for x in "${o[@]}"; do
        [[ ! "$x" =~ ^[0-9]+$ ]] && return 1
        (( x < 0 || x > 255 )) && return 1
    done
    # Reject non-routable ranges
    (( o[0] == 0 ))                                    && return 1   # 0.0.0.0/8
    (( o[0] == 127 ))                                  && return 1   # loopback
    (( o[0] == 10 ))                                   && return 1   # private
    (( o[0] == 172 && o[1] >= 16 && o[1] <= 31 ))      && return 1   # private
    (( o[0] == 192 && o[1] == 168 ))                   && return 1   # private
    (( o[0] == 169 && o[1] == 254 ))                   && return 1   # link-local
    (( o[0] >= 224 ))                                  && return 1   # multicast + reserved
    return 0
}

# ── IP geolocation (for Lite mode domain suggestions) ───────────────────
# Returns 2-letter country code: "RU", "US", "DE", etc.
get_ip_country() {
    local ip="${1:-}"
    local country=""

    # Try ipinfo.io first (lightweight, no key needed)
    if [ -n "$ip" ]; then
        country=$(curl -q -s --max-time 5 "https://ipinfo.io/${ip}/country" 2>/dev/null | tr -d '[:space:]"') || true
    else
        country=$(curl -q -s --max-time 5 "https://ipinfo.io/country" 2>/dev/null | tr -d '[:space:]"') || true
    fi

    # Validate: must be 2 uppercase letters
    if [[ "$country" =~ ^[A-Z]{2}$ ]]; then
        echo "$country"
        return 0
    fi

    # Fallback: ip-api.com
    if [ -n "$ip" ]; then
        country=$(curl -q -s --max-time 5 "http://ip-api.com/line/${ip}?fields=countryCode" 2>/dev/null | tr -d '[:space:]') || true
    else
        country=$(curl -q -s --max-time 5 "http://ip-api.com/line/?fields=countryCode" 2>/dev/null | tr -d '[:space:]') || true
    fi

    if [[ "$country" =~ ^[A-Z]{2}$ ]]; then
        echo "$country"
        return 0
    fi

    echo "US"  # default fallback
}

is_russian_ip() {
    local country
    country=$(get_ip_country "$1")
    [[ "$country" == "RU" ]]
}

# ── Domain validation ───────────────────────────────────────────────────
normalize_domain() {
    # Accept a pasted URL and reduce it to a bare hostname so validation passes:
    #   "https://Example.com:443/path?x=1#f"  ->  "example.com"
    # Strips control chars (stray arrow-key escapes), whitespace, scheme,
    # user:pass@, /path, ?query, #fragment, :port; lowercases.
    local d="$1"
    # lowercase FIRST so HTTPS:// / mixed-case schemes are stripped too
    d=$(printf '%s' "$d" | tr -d '[:cntrl:]' | tr -d '[:space:]' | tr '[:upper:]' '[:lower:]')
    d="${d#https://}"; d="${d#http://}"
    d="${d##*@}"
    d="${d%%/*}"
    d="${d%%\?*}"
    d="${d%%#*}"
    d="${d%%:*}"
    printf '%s' "$d"
}

valid_domain() {
    local domain="$1"
    [[ "$domain" =~ ^[a-zA-Z0-9]([a-zA-Z0-9-]*[a-zA-Z0-9])?(\.[a-zA-Z0-9]([a-zA-Z0-9-]*[a-zA-Z0-9])?)*\.([a-zA-Z]{2,}|[xX][nN]--[a-zA-Z0-9-]{2,})$ ]]
}

# DNS check: does domain point to our IP?
# Resolve all A records for a domain. Prefers `getent` (in glibc/musl,
# always present) over `dig` (needs dnsutils, which only lands after
# install_dependencies). Returns newline-separated IPs on stdout.
resolve_domain_a() {
    local domain="$1"
    local out
    # getent ahosts returns "IP STREAM domain" lines — filter v4 only
    if command -v getent >/dev/null 2>&1; then
        out=$(getent ahostsv4 "$domain" 2>/dev/null | awk '{print $1}' | sort -u)
        if [ -n "$out" ]; then
            echo "$out"
            return 0
        fi
    fi
    # Fallback to dig if dnsutils is installed
    if command -v dig >/dev/null 2>&1; then
        out=$(dig +short "$domain" A 2>/dev/null | grep -E '^[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+$')
        if [ -n "$out" ]; then
            echo "$out"
            return 0
        fi
    fi
    # Last resort: host (also part of dnsutils on most distros)
    if command -v host >/dev/null 2>&1; then
        out=$(host -t A "$domain" 2>/dev/null | awk '/has address/ {print $NF}')
        if [ -n "$out" ]; then
            echo "$out"
            return 0
        fi
    fi
    return 1
}

DNS_BAD_AAAA=""

# Resolve real public IPv6 AAAA records for a domain (never IPv4-mapped ::ffff:,
# and never link-local fe80::/10 or ::1 synthesized by local NSS/hosts; broken
# public-DNS AAAA -> fe80:: or ::1 from @1.1.1.1/@8.8.8.8 is preserved so
# check_dns_aaaa_ok flags it before certbot runs).
resolve_domain_aaaa() {
    local domain="$1" out="" raw="" ns drc
    if command -v dig >/dev/null 2>&1; then
        for ns in "@1.1.1.1" "@8.8.8.8" ""; do
            drc=0
            raw=$(dig ${ns:+"$ns"} +time=2 +tries=1 +noall +comments +answer "$domain" AAAA 2>/dev/null) || drc=$?
            if [ "$drc" -eq 0 ] && printf '%s\n' "$raw" | grep -qE 'status: (NOERROR|NXDOMAIN),'; then
                if [ -n "$ns" ]; then
                    out=$(printf '%s\n' "$raw" | awk '!/^;/ && $4 == "AAAA" {print $5}' | grep -E '^[0-9a-fA-F:]+$' | grep -F ':' | grep -vi '^::ffff:' | sort -u) || out=""
                else
                    out=$(printf '%s\n' "$raw" | awk '!/^;/ && $4 == "AAAA" {print $5}' | grep -E '^[0-9a-fA-F:]+$' | grep -F ':' | grep -viE '^(::ffff:|fe80:|fe[89ab][0-9a-f]:|::1$)' | sort -u) || out=""
                fi
                if [ -n "$out" ]; then
                    echo "$out"
                    return 0
                fi
                # Authoritative NOERROR/NXDOMAIN with no AAAA — do not fall back
                # to getent ahostsv6 (glibc AI_V4MAPPED / NSS link-local synthesis).
                return 1
            fi
        done
    fi
    if command -v host >/dev/null 2>&1; then
        out=$(host -t AAAA "$domain" 2>/dev/null | awk '/has IPv6 address/ {print $NF}' | grep -F ':' | grep -viE '^(::ffff:|fe80:|fe[89ab][0-9a-f]:|::1$)' | sort -u) || out=""
        if [ -n "$out" ]; then
            echo "$out"
            return 0
        fi
        return 1
    fi
    if command -v getent >/dev/null 2>&1; then
        out=$(getent ahostsv6 "$domain" 2>/dev/null | awk '{print $1}' | sed 's/%.*//' | grep -F ':' | grep -viE '^(::ffff:|fe80:|fe[89ab][0-9a-f]:|::1$)' | sort -u) || out=""
        if [ -n "$out" ]; then
            echo "$out"
            return 0
        fi
    fi
    return 1
}

# True (0) if the domain has NO AAAA record OR every AAAA record belongs to one
# of this machine's own IPv6 addresses. When an AAAA record points elsewhere
# (e.g. registrar parking IPv6 or unroutable fe80::/::1 published in public DNS),
# Let's Encrypt prefers IPv6 and fails HTTP-01 — record the offending address
# in DNS_BAD_AAAA and return 1.
check_dns_aaaa_ok() {
    local domain="$1" aaaa local6 bad=""
    DNS_BAD_AAAA=""
    aaaa=$(resolve_domain_aaaa "$domain") || return 0
    [ -z "$aaaa" ] && return 0
    if [ -n "${GOVLESS_LOCAL_IPV6+x}" ]; then
        local6="$GOVLESS_LOCAL_IPV6"
    else
        local6=$({ ip -6 -o addr show scope global 2>/dev/null | awk '{sub(/\/.*/,"",$4); print $4}'; hostname -I 2>/dev/null | tr ' ' '\n' | grep -F ':'; } 2>/dev/null || true)
    fi
    bad=$(python3 - "$aaaa" "$local6" <<'PYEOF' 2>/dev/null
import ipaddress, sys
aaaa_raw = [x.strip() for x in sys.argv[1].splitlines() if x.strip()]
local_raw = [x.strip() for x in sys.argv[2].splitlines() if x.strip()]
local_set = set()
for x in local_raw:
    try:
        local_set.add(ipaddress.ip_address(x.split("%")[0]))
    except ValueError:
        pass
for x in aaaa_raw:
    try:
        ip = ipaddress.ip_address(x.split("%")[0])
    except ValueError:
        continue
    if getattr(ip, "ipv4_mapped", None) is not None:
        continue
    if ip not in local_set:
        print(str(ip))
        break
PYEOF
    ) || bad=""
    if [ -n "$bad" ]; then
        DNS_BAD_AAAA="$bad"
        return 1
    fi
    return 0
}

# Check whether a newline-separated list of IPv6 addresses contains target_ip
# after RFC 5952 normalization (handles expanded vs compressed forms and brackets).
_ipv6_list_contains() {
    local list="${1:-}" target="${2:-}"
    [ -n "$list" ] && [ -n "$target" ] || return 1
    command -v python3 >/dev/null 2>&1 || return 1
    python3 - "$list" "$target" <<'PYEOF' 2>/dev/null
import ipaddress, sys
t = sys.argv[2].strip().strip("[]").split("%")[0]
try:
    tip = ipaddress.ip_address(t)
except ValueError:
    sys.exit(1)
if tip.version != 6:
    sys.exit(1)
for line in sys.argv[1].splitlines():
    s = line.strip().strip("[]").split("%")[0]
    if not s:
        continue
    try:
        if ipaddress.ip_address(s) == tip:
            sys.exit(0)
    except ValueError:
        pass
sys.exit(1)
PYEOF
}

# True if expected_ip is in the A record set (IPv4 VPS) or AAAA record set
# (IPv6-only VPS) for domain AND no AAAA record points to a foreign host.
check_dns() {
    local domain="$1"
    local expected_ip="$2"
    local all primary_ok=0
    DNS_BAD_AAAA=""
    if _valid_ipv6 "$expected_ip"; then
        if all=$(resolve_domain_aaaa "$domain") && _ipv6_list_contains "$all" "$expected_ip"; then
            primary_ok=1
        fi
    else
        if all=$(resolve_domain_a "$domain") && grep -qFx "$expected_ip" <<<"$all"; then
            primary_ok=1
        fi
    fi
    check_dns_aaaa_ok "$domain" || return 1
    [ "$primary_ok" -eq 1 ]
}

# ── JSON config management ──────────────────────────────────────────────
# Requires jq. Config stored in $GOVLESS_CONFIG
config_get() {
    local key="$1"
    local default="${2:-}"
    if [ -f "$GOVLESS_CONFIG" ] && command -v jq &>/dev/null; then
        local val
        val=$(jq -r --arg k "$key" 'if has($k) and .[$k] != null then .[$k] else empty end' "$GOVLESS_CONFIG" 2>/dev/null)
        if [ -n "$val" ]; then
            echo "$val"
            return 0
        fi
    fi
    echo "$default"
}

config_set() {
    local key="$1"
    local value="$2"
    mkdir -p "$(dirname "$GOVLESS_CONFIG")"

    if [ ! -f "$GOVLESS_CONFIG" ]; then
        ( umask 077 && echo '{}' > "$GOVLESS_CONFIG" )
    fi

    local tmp
    tmp=$(mktemp "${GOVLESS_CONFIG}.tmp.XXXXXX") || return 1
    if jq --arg k "$key" --arg v "$value" '. + {($k): $v}' "$GOVLESS_CONFIG" > "$tmp" 2>/dev/null; then
        chmod 600 "$tmp" 2>/dev/null || true
        mv -f "$tmp" "$GOVLESS_CONFIG"
    else
        rm -f "$tmp"
        return 1
    fi
}

config_set_int() {
    local key="$1"
    local value="$2"
    mkdir -p "$(dirname "$GOVLESS_CONFIG")"

    if [ ! -f "$GOVLESS_CONFIG" ]; then
        ( umask 077 && echo '{}' > "$GOVLESS_CONFIG" )
    fi

    local tmp
    tmp=$(mktemp "${GOVLESS_CONFIG}.tmp.XXXXXX") || return 1
    if jq --arg k "$key" --argjson v "$value" '. + {($k): $v}' "$GOVLESS_CONFIG" > "$tmp" 2>/dev/null; then
        chmod 600 "$tmp" 2>/dev/null || true
        mv -f "$tmp" "$GOVLESS_CONFIG"
    else
        rm -f "$tmp"
        return 1
    fi
}

config_del() {
    local key="$1"
    [ -f "$GOVLESS_CONFIG" ] && command -v jq &>/dev/null || return 0
    local tmp
    tmp=$(mktemp "${GOVLESS_CONFIG}.tmp.XXXXXX") || return 1
    if jq --arg k "$key" 'del(.[$k])' "$GOVLESS_CONFIG" > "$tmp" 2>/dev/null; then
        chmod 600 "$tmp" 2>/dev/null || true
        mv -f "$tmp" "$GOVLESS_CONFIG"
    else
        rm -f "$tmp"
        return 1
    fi
}

# ── Random generation ───────────────────────────────────────────────────
random_hex() {
    local len="${1:-16}" raw=""
    raw=$(openssl rand -hex "$(( (len + 1) / 2 ))" 2>/dev/null || true)
    raw="${raw//[^0-9a-fA-F]/}"
    printf '%s' "${raw:0:$len}"
}

random_port() {
    local min="${1:-10000}" max="${2:-65000}"
    if command -v shuf &>/dev/null; then
        shuf -i "${min}-${max}" -n 1
    else
        echo $(( RANDOM % (max - min) + min ))
    fi
}

random_string() {
    local len="${1:-12}" out="" chunk=""
    while [ "${#out}" -lt "$len" ]; do
        chunk=$(openssl rand -base64 48 2>/dev/null || true)
        chunk="${chunk//[^a-zA-Z0-9]/}"
        [ -n "$chunk" ] || break
        out+="$chunk"
    done
    printf '%s' "${out:0:$len}"
}

# ── Port check ──────────────────────────────────────────────────────────
check_port() {
    local port="$1"
    ss -H -tlnp 2>/dev/null | awk -v p=":${port}" 'substr($4, length($4)-length(p)+1) == p {print; exit}'
}

# ── Disk space check ───────────────────────────────────────────────────
check_disk_space() {
    local required_mb="${1:-500}"
    local available_mb
    available_mb=$(df -Pm / 2>/dev/null | awk 'NR==2 {print $4}')
    if ! [[ "$available_mb" =~ ^[0-9]+$ ]]; then
        log_warning "$(t common_no_disk_space)"
        return 0
    fi
    if [ "$available_mb" -lt "$required_mb" ]; then
        return 1
    fi
    return 0
}

# ── Cleanup trap helper ────────────────────────────────────────────────
cleanup_temp_files() {
    local _rt="" _grt="${GOVLESS_RUNTIME_DIR:-}"
    while [ "${#_grt}" -gt 1 ] && [ "${_grt%/}" != "$_grt" ]; do _grt="${_grt%/}"; done
    if [ -n "$_grt" ] && _gv_runtime_dir_is_safe "$_grt"; then
        _rt="$_grt"
    elif [ -n "${_GV_RUNTIME_DIR:-}" ] && _gv_runtime_dir_is_safe "$_GV_RUNTIME_DIR"; then
        _rt="$_GV_RUNTIME_DIR"
    fi
    if [ -n "$_rt" ]; then
        rm -f "${_rt}/govless_cookie.txt" "${_rt}/govless_login_resp.json" "${_rt}/govless_api_resp.json" \
              "${_rt}/govless_payload.json" "${_rt}/govless_links.json" "${_rt}/govless_subs.json" \
              "${_rt}/govless_users_map.json" "${_rt}/govless_clients.json" \
              "${_rt}/govless_xui_install.log" "${_rt}"/govless_xui_install*.log \
              "${_rt}/govless_mode_switch_meta.json" "${_rt}/govless_mode_switch_inbound_snapshot.json" \
              "${_rt}/govless_certbot.log" 2>/dev/null || true
        if [ "$_rt" = "${_GV_RUNTIME_DIR:-}" ]; then
            _gv_cleanup_ephemeral_runtime_dir
        fi
    fi
    rm -rf /tmp/govless_clone_* 2>/dev/null || true
    # Downloaded site templates (mktemp dir, see lib/templates_catalog.sh)
    type cleanup_templates_cache &>/dev/null && cleanup_templates_cache
    stop_spinner
    _gv_resume_apt_background
}

# ── Safe process kill on TCP port (never touches UDP listeners like goAmnezia pro) ──
kill_port() {
    local port="$1"
    if command -v fuser &>/dev/null; then
        fuser -k "${port}/tcp" 2>/dev/null || true
    elif command -v lsof &>/dev/null; then
        local _pids="" _pid
        _pids=$(lsof -ti "TCP:${port}" -sTCP:LISTEN 2>/dev/null || true)
        for _pid in $_pids; do
            [[ "$_pid" =~ ^[0-9]+$ ]] && kill "$_pid" 2>/dev/null || true
        done
    elif command -v ss &>/dev/null; then
        local pids pid
        pids=$(ss -tlnp "sport = :${port}" 2>/dev/null | grep -o 'pid=[0-9]*' | sed 's/pid=//' | sort -u) || true
        for pid in $pids; do kill "$pid" 2>/dev/null || true; done
    fi
}

# ── Banner ──────────────────────────────────────────────────────────────
# Frame-less by design: a 4-sided box requires the right edge to land on
# a fixed column, but our content (i18n + emoji + cyrillic) has variable
# DISPLAY width, so the box always broke. Bottom/top rules don't care.
print_banner() {
    local ver="$GOVLESS_VERSION"
    local rule
    rule="${YELLOW}━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━${NC}"
    echo ""
    echo -e "  $rule"
    echo -e "  ${BOLD}${YELLOW}goVLESS pro${NC}  ${DIM}v${ver}${NC}"
    echo -e "  ${DIM}$(t banner_subtitle)${NC}"
    echo -e "  ${DIM}$(t banner_features)${NC}"
    echo -e "  $rule"
    echo ""
}

# ── Print header (section separator) ───────────────────────────────────
print_header() {
    local title="$1"
    echo ""
    echo -e "  ${BOLD}${WHITE}${title}${NC}"
    echo -e "  ${DIM}$(printf '─%.0s' {1..55})${NC}"
}

# ── Credits ─────────────────────────────────────────────────────────────
show_credits() {
    echo ""
    echo -e "  ${DIM}$(printf '─%.0s' {1..55})${NC}"
    echo -e "  ${MAGENTA}$(t credits_title)${NC}"
    echo -e "  ${DIM}3X-UI: github.com/MHSanaei/3x-ui${NC}"
    echo -e "  ${DIM}Xray-core: github.com/XTLS/Xray-core${NC}"
    echo -e "  ${DIM}goVLESS: potap1978${NC}"
    echo -e "  ${DIM}$(printf '─%.0s' {1..55})${NC}"
}

# ── DNS mismatch UX (Codex 019 tightening) ─────────────────────────────
# Args: $1=domain  $2=expected_ip
# Returns 0 if DNS resolved correctly during wait,
#         1 if user chose exit (or wait timed out without recovery).
#
# Env overrides (for tests & impatient ops):
#   GOVLESS_DNS_WAIT_SECONDS    total wait window (default 1800 = 30 min)
#   GOVLESS_DNS_CHECK_INTERVAL  recheck cadence in seconds (default 30)
#
# No "continue anyway" option — only Wait + Exit. Forcing past a real
# DNS mismatch in Pro mode guarantees LE cert failure.
dns_wait_or_choose() {
    local domain="$1"
    local expected_ip="$2"
    local total_sec="${GOVLESS_DNS_WAIT_SECONDS:-1800}"
    local interval="${GOVLESS_DNS_CHECK_INTERVAL:-30}"
    local wait_minutes=$((total_sec / 60))
    [ "$wait_minutes" -lt 1 ] && wait_minutes=1

    # Immediate re-check before showing menu — DNS may have settled
    local resolved _is_v6=0 _disp_ip="${expected_ip#[}"
    _disp_ip="${_disp_ip%]}"
    if _valid_ipv6 "$expected_ip"; then
        _is_v6=1
    fi
    if check_dns "$domain" "$expected_ip"; then
        log_success "$(tf dns_resolved_ok "$domain")"
        return 0
    fi
    # For display, show the first resolved IP (or N/A if none)
    if [ "$_is_v6" -eq 1 ]; then
        resolved=$(resolve_domain_aaaa "$domain" 2>/dev/null || true)
    else
        resolved=$(resolve_domain_a "$domain" 2>/dev/null || true)
    fi
    resolved="${resolved%%$'\n'*}"

    _dns_primary_missing() {
        local _all=""
        if [ "$_is_v6" -eq 1 ]; then
            _all=$(resolve_domain_aaaa "$domain" 2>/dev/null || true)
            [ -z "$resolved" ] || ! _ipv6_list_contains "$_all" "$expected_ip"
        else
            _all=$(resolve_domain_a "$domain" 2>/dev/null || true)
            [ -z "$resolved" ] || ! grep -qFx "$expected_ip" <<<"$_all"
        fi
    }

    while true; do
        local _pmiss=0
        _dns_primary_missing && _pmiss=1
        if [ -n "${DNS_BAD_AAAA:-}" ]; then
            log_warning "$(tf pro_dns_aaaa_mismatch "$domain" "$DNS_BAD_AAAA")"
        fi
        if [ "$_pmiss" -eq 1 ]; then
            log_warning "$(tf pro_dns_mismatch "$domain" "${resolved:-N/A}" "$_disp_ip")"
        fi
        echo ""
        echo -e "  $(t dns_menu_title)"
        echo -e "    ${CYAN}1)${NC} $(tf dns_menu_wait "$wait_minutes")"
        echo -e "    ${CYAN}2)${NC} $(t dns_menu_exit)"
        if [ "$_pmiss" -eq 1 ]; then
            if [ "$_is_v6" -eq 1 ]; then
                echo -e "    ${DIM}$(t dns_set_aaaa_record_hint)${NC}"
                echo -e "    ${DIM}AAAA  ${domain}  →  ${_disp_ip}${NC}"
            else
                echo -e "    ${DIM}$(t dns_set_record_hint)${NC}"
                echo -e "    ${DIM}A  ${domain}  →  ${_disp_ip}${NC}"
            fi
        fi
        if [ -n "${DNS_BAD_AAAA:-}" ]; then
            echo -e "    ${DIM}$(tf dns_remove_aaaa_hint "$DNS_BAD_AAAA")${NC}"
        fi
        echo ""
        local choice=""
        if ! read -rp "  ▸ " choice; then
            echo "" >&2
            log_info "$(t dns_user_exit)"
            return 1
        fi
        case "$choice" in
            1)
                # Cancellable wait via `read -t` — Enter cancels, otherwise polls
                log_info "$(tf dns_waiting_start "$wait_minutes")"
                local elapsed=0
                while [ "$elapsed" -lt "$total_sec" ]; do
                    local remaining=$((total_sec - elapsed))
                    local min=$((remaining / 60))
                    local sec=$((remaining % 60))
                    printf "  ${CYAN}⏱${NC}  $(tf dns_countdown "$min" "$sec")  ${DIM}$(t dns_cancel_hint)${NC}    "
                    if read -t "$interval" -r _cancel 2>/dev/null; then
                        echo ""
                        log_info "$(t dns_wait_cancelled)"
                        break
                    fi
                    elapsed=$((elapsed + interval))
                    # check_dns matches any A record (or AAAA on IPv6-only VPS), getent-first (no dnsutils needed)
                    if check_dns "$domain" "$expected_ip"; then
                        echo ""
                        log_success "$(tf dns_resolved_ok "$domain")"
                        return 0
                    fi
                    if [ "$_is_v6" -eq 1 ]; then
                        resolved=$(resolve_domain_aaaa "$domain" 2>/dev/null || true)
                    else
                        resolved=$(resolve_domain_a "$domain" 2>/dev/null || true)
                    fi
                    resolved="${resolved%%$'\n'*}"
                done
                if [ "$elapsed" -ge "$total_sec" ]; then
                    echo ""
                    if [ -n "${DNS_BAD_AAAA:-}" ]; then
                        log_warning "$(tf pro_dns_aaaa_mismatch "$domain" "$DNS_BAD_AAAA")"
                    fi
                    if _dns_primary_missing; then
                        log_warning "$(tf dns_timeout_still_mismatch "$domain" "${resolved:-N/A}" "$_disp_ip")"
                    fi
                fi
                # Loop back to show menu — user can wait again or exit
                ;;
            2|0|"")
                log_info "$(t dns_user_exit)"
                return 1
                ;;
            *)
                log_warning "$(t invalid_choice)"
                ;;
        esac
    done
}
# ── Typed-confirm: user must type EXACT string (no yes/no) ─────────────
# Args: $1=expected_string  $2=prompt_text
# Returns 0 if user typed the string exactly, 1 otherwise.
# Used for destructive actions (remove, switch_mode, reset).
typed_confirm() {
    local expected="$1"
    local prompt_text="$2"
    echo ""
    log_warning "$prompt_text"
    echo -e "  $(t remove_typed_hint)  ${RED}${BOLD}${expected}${NC}"
    echo ""
    local input=""
    if ! read -rp "  ▸ " input; then
        echo "" >&2
        log_warning "$(t typed_confirm_cancelled)"
        return 1
    fi
    if [ "$input" = "$expected" ]; then
        return 0
    fi
    log_warning "$(t typed_confirm_cancelled)"
    return 1
}
# ── Disclaimer (legal RF-context + neutral EN) ──────────────────────────
# Two modes:
#   show_disclaimer            — info-only render (used by About menu)
#   show_disclaimer --gate     — print + require y/N; persists accept at
#                                $GOVLESS_DIR/.disclaimer-accepted; skipped
#                                on subsequent runs.
# Returns 0 if accepted/info-only, 1 if declined at gate.
#
# Content is i18n-keyed; sections:
#   intro → lawful uses (5) → legality+responsibility (5) → prohibited (4)
#   → anonymity-note → (gate only) accept prompt
show_disclaimer() {
    local gate=false
    [ "${1:-}" = "--gate" ] && gate=true

    # Already accepted? silently skip when gating
    if $gate && [ -f "${GOVLESS_DIR}/.disclaimer-accepted" ]; then
        return 0
    fi

    print_header "$(t disclaimer_title)"
    echo -e "  ${YELLOW}$(t disclaimer_intro)${NC}"
    echo ""
    echo -e "  ${BOLD}$(t disclaimer_uses_header)${NC}"
    echo -e "  ${DIM}$(t disclaimer_uses_1)${NC}"
    echo -e "  ${DIM}$(t disclaimer_uses_2)${NC}"
    echo -e "  ${DIM}$(t disclaimer_uses_3)${NC}"
    echo -e "  ${DIM}$(t disclaimer_uses_4)${NC}"
    echo -e "  ${DIM}$(t disclaimer_uses_5)${NC}"
    echo ""
    echo -e "  ${BOLD}$(t disclaimer_legal_header)${NC}"
    echo -e "  ${DIM}$(t disclaimer_legal_1)${NC}"
    echo -e "  ${DIM}$(t disclaimer_legal_2)${NC}"
    echo -e "  ${DIM}$(t disclaimer_legal_3)${NC}"
    echo -e "  ${DIM}$(t disclaimer_legal_4)${NC}"
    echo -e "  ${YELLOW}$(t disclaimer_legal_5)${NC}"
    echo ""
    echo -e "  ${BOLD}${RED}$(t disclaimer_prohibited_header)${NC}"
    echo -e "  ${DIM}$(t disclaimer_prohibited_1)${NC}"
    echo -e "  ${DIM}$(t disclaimer_prohibited_2)${NC}"
    echo -e "  ${DIM}$(t disclaimer_prohibited_3)${NC}"
    echo -e "  ${DIM}$(t disclaimer_prohibited_4)${NC}"
    echo ""
    echo -e "  ${YELLOW}$(t disclaimer_anonymity_note)${NC}"
    echo ""

    if ! $gate; then
        return 0  # info-only (About menu)
    fi

    # Gate: numbered choice (clearer than y/N + retries on bad input). Read from
    # the controlling terminal when stdin isn't one (e.g. run via curl|bash) so
    # the prompt sees the user's keystrokes; fall back to stdin for automated runs.
    local _src=/dev/stdin
    if [ ! -t 0 ] && { : < /dev/tty; } 2>/dev/null; then _src=/dev/tty; fi
    echo ""
    echo -e "  ${BOLD}$(t disclaimer_accept_prompt)${NC}"
    echo -e "  ${CYAN}1)${NC} $(t disclaimer_agree)"
    echo -e "  ${CYAN}2)${NC} $(t disclaimer_decline)"
    local ans=""
    while true; do
        echo -ne "  ${BOLD}$(t disclaimer_choice)${NC} "
        if ! read -r ans < "$_src"; then
            echo "" >&2
            log_warning "$(t disclaimer_declined)"
            return 1
        fi
        ans="$(printf '%s' "$ans" | tr -d '[:space:]')"
        case "$ans" in
            1|[Yy]|[Yy][Ee][Ss]|[Дд]|[Дд][Аа])
                mkdir -p "$GOVLESS_DIR" 2>/dev/null
                echo "$(date -u +%Y-%m-%dT%H:%M:%SZ)" > "${GOVLESS_DIR}/.disclaimer-accepted"
                echo -e "  ${DIM}$(tf disclaimer_accepted_marker_hint "${GOVLESS_DIR}/.disclaimer-accepted")${NC}"
                echo ""
                return 0 ;;
            2|[Nn]|[Nn][Oo]|[Нн]|[Нн][Ее][Тт]|"")
                log_warning "$(t disclaimer_declined)"
                return 1 ;;
            *)
                log_warning "$(t invalid_choice)" ;;
        esac
    done
}

