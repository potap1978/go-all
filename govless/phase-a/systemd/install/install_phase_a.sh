#!/usr/bin/env bash
# goVLESS — Copyright (c) 2025-2026 potap1978. All rights reserved.
# Licensed under the goVLESS Source-Available License (see the LICENSE file).
# Redistribution, mirroring, or republishing in any form — whole or partial,
# modified or not — is prohibited without prior written permission.

# install_phase_a.sh — master installer for goVLESS Phase A.
#   1. Creates govless user + dirs + bot.env (install_govless_user.sh).
#   2. Installs cloudflared if Lite mode (install_cloudflared.sh, non-fatal).
#   3. Installs systemd units + helper scripts to /etc/systemd/system/ and /usr/local/bin/.
#   4. Optionally wires the nginx snippet into the Pro site config.
#   5. daemon-reload + enables base units (govlessctl, govless-bot, audit-prune).
#   6. In Lite mode also enables cloudflared chain + webapp-frontend.
# Idempotent. Does NOT start govless-bot (needs human to set BOT_TOKEN first).

set -euo pipefail
export DEBIAN_FRONTEND=noninteractive

if [ "$(id -u)" -ne 0 ]; then
    echo "install_phase_a.sh: must run as root" >&2
    exit 1
fi

SELF_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SYSTEMD_SRC="$(cd "${SELF_DIR}/.." && pwd)"
PHASE_A_SRC="$(cd "${SYSTEMD_SRC}/.." && pwd)"
BIN_SRC="${SYSTEMD_SRC}/bin"
NGINX_SRC="${SYSTEMD_SRC}/nginx"

CONFIG_FILE="${GOVLESS_CONFIG:-/opt/govless/config.json}"
MODE="lite"  # default; overridden from config.json if present.
# GOVLESS_PHASEA_CTL_ONLY=1 — install by install key (contract v1): the control
# daemon govlessctl only. No Telegram bot, no cloudflared tunnel, no Mini App
# front-end and no nginx snippet for it: a Kaskad exit node is managed by the
# Kaskad node, and those parts would open ports and talk to the outside world.
CTL_ONLY="${GOVLESS_PHASEA_CTL_ONLY:-0}"
QUIET="${GOVLESS_QUIET:-0}"
for _arg in "$@"; do
    case "$_arg" in
        --quiet|-q) QUIET=1 ;;
    esac
done

# --- detect mode ---
if [ -r "$CONFIG_FILE" ]; then
    # Try python first (pretty-prints any JSON); fall back to grep.
    if command -v python3 >/dev/null 2>&1; then
        DETECTED_MODE="$(python3 -c "import json,sys; d=json.load(open('${CONFIG_FILE}')); print(d.get('mode','lite'))" 2>/dev/null || true)"
    fi
    if [ -z "${DETECTED_MODE:-}" ]; then
        DETECTED_MODE="$(grep -oE '"mode"[[:space:]]*:[[:space:]]*"[a-z]+"' "$CONFIG_FILE" 2>/dev/null | head -n1 | sed -E 's/.*"([a-z]+)"$/\1/' || true)"
    fi
    case "${DETECTED_MODE:-}" in
        pro|lite) MODE="$DETECTED_MODE" ;;
        *) echo "install_phase_a.sh: could not detect mode from ${CONFIG_FILE}, defaulting to lite" >&2 ;;
    esac
fi

# --- detect active :443 transport (GC-01 / KD-B1) ---
# Pro mode serves the Mini App via Xray :443 -> fallback nginx :80 ONLY when
# the :443 VLESS inbound uses raw TCP. On Pro XHTTP / gRPC, VLESS fallbacks do
# not run, so keep webapp-frontend + cloudflared-quick active just like Lite.
XUI_DB="${GOVLESS_XUI_DB:-/etc/x-ui/x-ui.db}"
TRANSPORT="tcp"
DETECTED_TRANSPORT=""
if command -v python3 >/dev/null 2>&1; then
    DETECTED_TRANSPORT="$(python3 - "$CONFIG_FILE" "$XUI_DB" <<'PY_TR' 2>/dev/null || true
import json, os, sqlite3, sys
cfg_p, db_p = sys.argv[1], sys.argv[2]
tr = ""
if os.path.isfile(db_p):
    try:
        con = sqlite3.connect(f"file:{db_p}?mode=ro", uri=True, timeout=3.0)
        try:
            for en, proto, port, ss_raw in con.execute(
                "SELECT enable, protocol, port, stream_settings FROM inbounds ORDER BY id"
            ).fetchall():
                if not en or proto != "vless" or (port or 443) != 443:
                    continue
                ss = json.loads(ss_raw or "{}")
                net = str(ss.get("network") or "").strip().lower()
                if net:
                    tr = net
                    break
        finally:
            con.close()
    except Exception:
        pass
if not tr and os.path.isfile(cfg_p):
    try:
        d = json.load(open(cfg_p, encoding="utf-8")) or {}
        tr = str(d.get("transport") or "").strip().lower()
    except Exception:
        pass
print(tr or "tcp")
PY_TR
)"
elif [ -r "$CONFIG_FILE" ]; then
    DETECTED_TRANSPORT="$(grep -oE '"transport"[[:space:]]*:[[:space:]]*"[a-z0-9_-]+"' "$CONFIG_FILE" 2>/dev/null | head -n1 | sed -E 's/.*"([a-z0-9_-]+)"$/\1/' || true)"
fi
[ -n "${DETECTED_TRANSPORT:-}" ] && TRANSPORT="$DETECTED_TRANSPORT"
NEED_TUNNEL=0
if [ "$CTL_ONLY" != "1" ]; then
    if [ "$MODE" = "lite" ] || { [ "$MODE" = "pro" ] && [ "$TRANSPORT" != "tcp" ]; }; then
        NEED_TUNNEL=1
    fi
fi
echo "install_phase_a.sh: MODE=${MODE} TRANSPORT=${TRANSPORT} NEED_TUNNEL=${NEED_TUNNEL}"

# --- step 1: user/dirs/bot.env ---
bash "${SELF_DIR}/install_govless_user.sh"
# R5-UI-01: guarantee setgid 02750 on /var/lib/govless so SQLite WAL/SHM sidecars inherit gid=govless.
if [ -d /var/lib/govless ] && ! [ -L /var/lib/govless ]; then
    chown govless:govless /var/lib/govless 2>/dev/null || true
    chmod 2750 /var/lib/govless 2>/dev/null || true
fi

# --- step 1b: deploy Python control-plane, bot, and WebApp assets ---
# Wait out any boot-time apt lock (unattended-upgrades on a fresh boot) instead of
# failing silently — otherwise the venv packages don't install and venv creation
# aborts later with a confusing "ensurepip is not available" error.
# QA 1.4.0 (fresh Ubuntu 24.04): unattended-upgrades held the lock for 20+ min,
# the 180 s apt timeout expired quietly and the installer died with
# "FATAL: cannot create venv". Mirror lib/common.sh apt_lock_wait: wait up to
# 15 min with visible progress, same as the main installer does since 1.3.6.
_apt_lock_held() {
    local _lf _rc
    local -a _locks=(/var/lib/dpkg/lock-frontend /var/lib/dpkg/lock /var/lib/apt/lists/lock /var/cache/apt/archives/lock)
    if [ "${EUID:-$(id -u)}" -ne 0 ] && [ -n "${GOVLESS_APT_LOCK_FILES+x}" ]; then
        IFS=':' read -r -a _locks <<< "$GOVLESS_APT_LOCK_FILES"
    fi
    for _lf in "${_locks[@]}"; do
        [ -n "$_lf" ] && [ -e "$_lf" ] || continue
        # R4-L01: apt/dpkg/unattended-upgrades hold POSIX fcntl(F_SETLK) locks,
        # which BSD flock(2) ignores. Probe POSIX locks via fcntl.lockf first,
        # then also check flock(2) (and fuser when python3 is unavailable).
        if command -v python3 >/dev/null 2>&1; then
            _rc=0
            python3 - "$_lf" <<'PY_LOCK' 2>/dev/null || _rc=$?
import errno, fcntl, os, sys
p = sys.argv[1]
mode = fcntl.LOCK_EX
try:
    fd = os.open(p, os.O_RDWR)
except OSError:
    try:
        fd = os.open(p, os.O_RDONLY)
        mode = fcntl.LOCK_SH
    except OSError:
        sys.exit(0)
try:
    try:
        fcntl.lockf(fd, mode | fcntl.LOCK_NB)
        fcntl.lockf(fd, fcntl.LOCK_UN)
    except OSError as exc:
        if exc.errno in (errno.EACCES, errno.EAGAIN, errno.EWOULDBLOCK):
            sys.exit(42)
finally:
    os.close(fd)
PY_LOCK
            if [ "$_rc" -eq 42 ]; then
                return 0
            fi
        elif command -v fuser >/dev/null 2>&1; then
            fuser "$_lf" >/dev/null 2>&1 && return 0
        fi
        if command -v flock >/dev/null 2>&1; then
            flock -n "$_lf" true 2>/dev/null || return 0
        fi
    done
    return 1
}
_GV_PHASEA_PAUSED_TIMERS=""
_stage_dir=""
_gv_resume_apt_background() {
    [ -n "${_GV_PHASEA_PAUSED_TIMERS:-}" ] || return 0
    local _sysd_dir="/run/systemd/system"
    if [ "${EUID:-$(id -u)}" -ne 0 ]; then
        [ "${GOVLESS_APT_PAUSE_TEST:-0}" = "1" ] || return 0
        _sysd_dir="${GOVLESS_SYSTEMD_RUN_DIR:-/run/systemd/system}"
    fi
    [ -d "$_sysd_dir" ] && command -v systemctl >/dev/null 2>&1 || return 0
    local -a _timers=()
    IFS=' ' read -r -a _timers <<< "$_GV_PHASEA_PAUSED_TIMERS"
    local _t
    for _t in "${_timers[@]}"; do
        case "$_t" in
            apt-daily.timer|apt-daily-upgrade.timer)
                systemctl start --no-block "$_t" >/dev/null 2>&1 || true
                ;;
        esac
    done
    _GV_PHASEA_PAUSED_TIMERS=""
    return 0
}
_phase_a_cleanup() {
    rm -rf "${_stage_dir:-}" 2>/dev/null || true
    _gv_resume_apt_background
}
trap _phase_a_cleanup EXIT

_gv_pause_apt_background() {
    [ "${GOVLESS_NO_PAUSE_APT:-0}" = "1" ] && return 0
    [ "${BASHPID:-$$}" = "$$" ] || return 0
    local _sysd_dir="/run/systemd/system"
    if [ "${EUID:-$(id -u)}" -ne 0 ]; then
        [ "${GOVLESS_APT_PAUSE_TEST:-0}" = "1" ] || return 0
        _sysd_dir="${GOVLESS_SYSTEMD_RUN_DIR:-/run/systemd/system}"
    fi
    [ -d "$_sysd_dir" ] && command -v systemctl >/dev/null 2>&1 || return 0
    local _t _cur=" ${_GV_PHASEA_PAUSED_TIMERS:-} "
    for _t in apt-daily.timer apt-daily-upgrade.timer; do
        if systemctl is-active --quiet "$_t" 2>/dev/null; then
            if systemctl stop "$_t" >/dev/null 2>&1; then
                case "$_cur" in
                    *" $_t "*) ;;
                    *)
                        _GV_PHASEA_PAUSED_TIMERS="${_GV_PHASEA_PAUSED_TIMERS:+${_GV_PHASEA_PAUSED_TIMERS} }$_t"
                        _cur=" ${_GV_PHASEA_PAUSED_TIMERS} "
                        ;;
                esac
            fi
        fi
    done
    if command -v pgrep >/dev/null 2>&1 && ! pgrep -x dpkg >/dev/null 2>&1; then
        local _svc
        for _svc in apt-daily.service packagekit.service; do
            systemctl stop --no-block "$_svc" >/dev/null 2>&1 || true
        done
    fi
    return 0
}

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

_apt_lock_wait() {
    local timeout="${1:-900}" elapsed=0 holder="" _lf
    local -a _locks=(
        /var/lib/dpkg/lock-frontend
        /var/lib/dpkg/lock
        /var/lib/apt/lists/lock
        /var/cache/apt/archives/lock
    )
    if [ "${EUID:-$(id -u)}" -ne 0 ] && [ -n "${GOVLESS_APT_LOCK_FILES+x}" ]; then
        IFS=':' read -r -a _locks <<< "$GOVLESS_APT_LOCK_FILES"
    fi
    while _apt_lock_held; do
        if [ "$elapsed" -ge "$timeout" ]; then
            echo "install_phase_a.sh: WARN: apt lock still held after ${timeout}s — package install may fail" >&2
            return 1
        fi
        if [ "$elapsed" -eq 0 ]; then
            if command -v fuser >/dev/null 2>&1; then
                for _lf in "${_locks[@]}"; do
                    [ -e "$_lf" ] || continue
                    local _flf="$_lf"
                    case "$_flf" in -*) _flf="./$_flf" ;; esac
                    holder=$(LC_ALL=C fuser -v "$_flf" 2>&1 | awk 'NR>1 && NF>=4 && $NF !~ /:$/ && $NF != "COMMAND" {print $NF; exit}') || true
                    [ -n "$holder" ] && break
                done
            fi
            echo "install_phase_a.sh: waiting for apt lock (held by ${holder:-apt}, usually unattended-upgrades on a fresh server)…"
            _gv_request_unattended_upgrade_stop
        elif [ "$elapsed" -eq 10 ]; then
            _gv_request_unattended_upgrade_stop
        elif [ $((elapsed % 60)) -eq 0 ]; then
            echo "install_phase_a.sh: still waiting for apt lock (${elapsed}s / ${timeout}s)…"
        fi
        sleep 5; elapsed=$((elapsed + 5))
    done
    if [ "$elapsed" -gt 0 ]; then
        if [ "${EUID:-$(id -u)}" -eq 0 ] && command -v dpkg >/dev/null 2>&1 \
            && ! _apt_lock_held \
            && [ -n "$(dpkg --audit 2>/dev/null || true)" ]; then
            DEBIAN_FRONTEND=noninteractive UCF_FORCE_CONFFOLD=1 \
                dpkg --force-confdef --force-confold --configure -a </dev/null >/dev/null 2>&1 || true
        fi
    fi
    return 0
}

_phasea_pkg_installed() {
    local _p _out
    command -v dpkg >/dev/null 2>&1 || return 1
    for _p in "$@"; do
        _out="$(dpkg -s "$_p" 2>/dev/null)" || return 1
        printf '%s\n' "$_out" | grep -q '^Status: install ok installed$' || return 1
    done
    return 0
}

_phasea_apt_install() {
    _apt_lock_wait || true
    local _did_upd=0
    if [ "${GOVLESS_APT_UPDATED:-0}" != "1" ]; then
        if apt-get -o DPkg::Lock::Timeout=300 update -qq >/dev/null 2>&1; then
            export GOVLESS_APT_UPDATED=1
        fi
        _did_upd=1
    fi
    if apt-get -o DPkg::Lock::Timeout=300 install -y -qq "$@" >/dev/null 2>&1; then
        return 0
    fi
    if [ "$_did_upd" -eq 0 ] || [ "${GOVLESS_APT_UPDATED:-0}" != "1" ]; then
        if apt-get -o DPkg::Lock::Timeout=300 update -qq >/dev/null 2>&1; then
            export GOVLESS_APT_UPDATED=1
        fi
        apt-get -o DPkg::Lock::Timeout=300 install -y -qq "$@" >/dev/null 2>&1 && return 0
    fi
    return 1
}

if [ "$CTL_ONLY" = "1" ]; then
    # Install by install key (K0 п. 8, stand Н-11): nothing from PyPI. govlessctl
    # needs only aiohttp — the distribution's package (Ubuntu 24.04 / Debian 12,
    # versions fixed by the OS release). No venv, no pip, no bot dependencies:
    # the daemon wrappers below fall back to /usr/bin/python3 without a venv.
    if ! _phasea_pkg_installed python3-aiohttp || ! /usr/bin/python3 -I -c 'import aiohttp' >/dev/null 2>&1; then
        _phasea_apt_install python3-aiohttp || \
            { echo "install_phase_a.sh: FATAL: apt-get install python3-aiohttp failed" >&2; exit 1; }
    fi
    /usr/bin/python3 -I -c 'import aiohttp' >/dev/null 2>&1 || \
        { echo "install_phase_a.sh: FATAL: python3-aiohttp is not importable" >&2; exit 1; }
else
    if ! _phasea_pkg_installed python3-venv python3-pip; then
        _phasea_apt_install python3-venv python3-pip || \
            echo "install_phase_a.sh: WARN: apt-get install python3-venv python3-pip failed (see apt lock / repo state)" >&2
    fi
fi

install -d -m 0755 /opt/govless
install -d -m 0755 /opt/govless/bin

# Always sync /opt/govless/.language (0644) from config.json:.language so
# User=govless (Telegram bot) stays aligned with SSH language across upgrades/restores.
if [ ! -L /opt/govless/.language ] && { [ ! -e /opt/govless/.language ] || [ -f /opt/govless/.language ]; }; then
    _cfg_lang=""
    if [ -r "$CONFIG_FILE" ]; then
        if command -v python3 >/dev/null 2>&1; then
            _cfg_lang="$(python3 - "$CONFIG_FILE" <<'PY_LANG' 2>/dev/null || true
import json, sys
try:
    with open(sys.argv[1], encoding="utf-8") as _f:
        d = json.load(_f) or {}
    v = str(d.get("language") or "").strip().lower()
    if v in ("ru", "en"):
        print(v)
except Exception:
    pass
PY_LANG
)"
        else
            _cfg_lang="$(grep -oE '"language"[[:space:]]*:[[:space:]]*"(ru|en)"' "$CONFIG_FILE" 2>/dev/null | head -n1 | sed -E 's/.*"([a-z]+)"$/\1/' || true)"
        fi
    fi
    if [ "$_cfg_lang" = "ru" ] || [ "$_cfg_lang" = "en" ]; then
        printf '%s\n' "$_cfg_lang" > /opt/govless/.language
        chmod 0644 /opt/govless/.language 2>/dev/null || true
    elif [ -f /opt/govless/.language ]; then
        chmod 0644 /opt/govless/.language 2>/dev/null || true
    fi
fi

# KD-N9: stage new code into a temp dir and swap atomically per package so a
# mid-copy failure (e.g. ENOSPC) never leaves running services without code.
_stage_dir="$(mktemp -d /opt/govless/.stage.XXXXXX)"
for _pkg in govlessctl bot webapp; do
    cp -R "${PHASE_A_SRC}/${_pkg}" "${_stage_dir}/${_pkg}"
done
find "${_stage_dir}/govlessctl" "${_stage_dir}/bot" -type d -name __pycache__ -prune -exec rm -rf {} + 2>/dev/null || true
find "${_stage_dir}" -type d -exec chmod 0755 {} +
find "${_stage_dir}" -type f -exec chmod 0644 {} +
chown -R root:govless "${_stage_dir}/govlessctl" "${_stage_dir}/bot" "${_stage_dir}/webapp"
for _pkg in govlessctl bot webapp; do
    _dst="/opt/govless/${_pkg}"
    _old="/opt/govless/.${_pkg}.old.$$"
    rm -rf "$_old"
    [ -e "$_dst" ] && mv "$_dst" "$_old"
    if mv "${_stage_dir}/${_pkg}" "$_dst"; then
        rm -rf "$_old"
    else
        [ -e "$_old" ] && mv "$_old" "$_dst"
        echo "install_phase_a.sh: FATAL: failed to swap ${_dst}" >&2
        exit 1
    fi
done
rm -rf "$_stage_dir"
_stage_dir=""

# --- step 1d: cover-site templates catalog for the bot / Mini App picker ---
# The daemon reads /opt/govless/templates_catalog.json; keep it equal to the
# installer's copy (the SSH menu syncs it too, but the bot may run first).
CATALOG_SRC="$(cd "${PHASE_A_SRC}/.." && pwd)/templates_catalog.json"
if [ -f "$CATALOG_SRC" ] && ! cmp -s "$CATALOG_SRC" /opt/govless/templates_catalog.json 2>/dev/null; then
    install -m 0644 "$CATALOG_SRC" /opt/govless/templates_catalog.json
    echo "install_phase_a.sh: templates catalog synced to /opt/govless/templates_catalog.json"
fi

if [ "$CTL_ONLY" != "1" ]; then
# Pick the best Python to build the control-plane venv: prefer an already-installed
# interpreter >= 3.9; otherwise fall back to the system python3 — the code stays 3.8-safe,
# so Ubuntu 20.04 is supported. We NEVER replace/upgrade the system python3 itself (apt/OS
# depend on it); we only choose which interpreter builds our isolated venv.
GOVLESS_PYBIN=""
for _py in python3.14 python3.13 python3.12 python3.11 python3.10 python3.9 python3; do
    command -v "$_py" >/dev/null 2>&1 || continue
    _v="$("$_py" -c 'import sys;print(sys.version_info[0]*100+sys.version_info[1])' 2>/dev/null || echo 0)"
    if [ "${_v:-0}" -ge 309 ]; then GOVLESS_PYBIN="$_py"; break; fi
done
[ -n "$GOVLESS_PYBIN" ] || GOVLESS_PYBIN="python3"
echo "install_phase_a.sh: venv python = ${GOVLESS_PYBIN} ($(${GOVLESS_PYBIN} -V 2>&1))"
# Make sure the chosen interpreter can actually build a venv (ensurepip present).
# On fresh Ubuntu the version-specific pythonX.Y-venv can be missing even when
# python3-venv "installed", so install it explicitly for the picked interpreter.
_pyver_tag="$("$GOVLESS_PYBIN" -c 'import sys;print("%d.%d"%sys.version_info[:2])' 2>/dev/null || echo 3)"
if ! "$GOVLESS_PYBIN" -c 'import ensurepip' >/dev/null 2>&1; then
    _phasea_apt_install "python${_pyver_tag}-venv" || \
        echo "install_phase_a.sh: WARN: apt-get install python${_pyver_tag}-venv failed" >&2
fi
if ! "$GOVLESS_PYBIN" -c 'import ensurepip' >/dev/null 2>&1; then
    # e.g. Ubuntu 24.04 -> 26.04 left a bare python3.12 binary without ensurepip
    # while python3.14 / python3 has ensurepip available.
    for _alt_py in python3.14 python3.13 python3.12 python3.11 python3.10 python3.9 python3; do
        command -v "$_alt_py" >/dev/null 2>&1 || continue
        _alt_v="$("$_alt_py" -c 'import sys;print(sys.version_info[0]*100+sys.version_info[1])' 2>/dev/null || echo 0)"
        [ "${_alt_v:-0}" -ge 309 ] || continue
        if "$_alt_py" -c 'import ensurepip' >/dev/null 2>&1; then
            GOVLESS_PYBIN="$_alt_py"
            _pyver_tag="$("$GOVLESS_PYBIN" -c 'import sys;print("%d.%d"%sys.version_info[:2])' 2>/dev/null || echo 3)"
            echo "install_phase_a.sh: switched venv python to ${GOVLESS_PYBIN} (ensurepip available)"
            break
        fi
    done
fi
# Detect stale / broken venvs across OS upgrades (e.g. Ubuntu 24.04 -> 26.04
# removes python3.12 and leaves a dangling symlink or 3.12 site-packages under
# a 3.14 interpreter). Rebuild cleanly whenever the active interpreter or its
# lib/pythonX.Y directory does not match the chosen GOVLESS_PYBIN.
if [ -e /opt/govless/venv ] || [ -L /opt/govless/venv/bin/python ]; then
    _existing_vtag="$(/opt/govless/venv/bin/python -c 'import sys;print("%d.%d"%sys.version_info[:2])' 2>/dev/null || echo "")"
    if [ ! -x /opt/govless/venv/bin/python ] \
        || [ "$_existing_vtag" != "$_pyver_tag" ] \
        || [ ! -d "/opt/govless/venv/lib/python${_pyver_tag}" ] \
        || ! /opt/govless/venv/bin/python -c 'import pip, aiohttp, aiogram, aiohttp_socks' >/dev/null 2>&1; then
        echo "install_phase_a.sh: rebuilding /opt/govless/venv (was '${_existing_vtag:-broken}', target '${_pyver_tag}')"
        rm -rf /opt/govless/venv
    fi
fi
if [ ! -x /opt/govless/venv/bin/python ]; then
    if ! "$GOVLESS_PYBIN" -m venv /opt/govless/venv 2>/dev/null; then
        # Retry once after force-installing the versioned venv package; fail loud if still broken.
        rm -rf /opt/govless/venv
        _phasea_apt_install "python${_pyver_tag}-venv" python3-venv || true
        "$GOVLESS_PYBIN" -m venv /opt/govless/venv || { echo "install_phase_a.sh: FATAL: cannot create venv — install python${_pyver_tag}-venv and re-run" >&2; exit 1; }
    fi
fi
/opt/govless/venv/bin/python -m pip install -q --no-cache-dir --retries 3 --timeout 30 --upgrade pip >/dev/null 2>&1 || true
/opt/govless/venv/bin/python -m pip install -q --no-cache-dir --retries 3 --timeout 30 \
    -r "${PHASE_A_SRC}/govlessctl/requirements.txt" \
    -r "${PHASE_A_SRC}/bot/requirements.txt"
chmod -R a+rX /opt/govless/venv
fi   # CTL_ONLY: no venv (see above)

# --- step 1c: Python 3.8 / old-Ubuntu (20.04) compatibility guard (runs on every update) ---
# The control-plane targets Python 3.8+. If this box's venv runs an interpreter older than
# 3.9, defensively rewrite any 3.9-only construct in the DEPLOYED code to a 3.8-safe form so
# the daemon can't 500 with "Server got itself in trouble". Idempotent: a no-op on fixed source.
_venv_py="/opt/govless/venv/bin/python"
[ -x "$_venv_py" ] || _venv_py="/usr/bin/python3"
_pyver="$("$_venv_py" -c 'import sys;print(sys.version_info[0]*100+sys.version_info[1])' 2>/dev/null || echo 0)"
if [ "${_pyver:-0}" -lt 309 ]; then
    echo "install_phase_a.sh: Python <3.9 detected (v${_pyver}, e.g. Ubuntu 20.04) — applying 3.8 compat hotfix"
    # asyncio.to_thread(fn) -> asyncio.get_running_loop().run_in_executor(None, fn)  [3.9 -> 3.7+]
    for _d in /opt/govless/govlessctl /opt/govless/bot /opt/govless/webapp; do
        [ -d "$_d" ] || continue
        { grep -rlE 'asyncio\.to_thread\(' "$_d" 2>/dev/null || true; } | while IFS= read -r _f; do
            sed -i -E 's/asyncio\.to_thread\(([A-Za-z_][A-Za-z0-9_]*)\)/asyncio.get_running_loop().run_in_executor(None, \1)/g' "$_f"
            echo "install_phase_a.sh:   patched $_f"
        done
    done
else
    echo "install_phase_a.sh: Python OK (v${_pyver}) — no 3.8 compat patch needed"
fi

cat >/opt/govless/bin/govlessctl-daemon <<'EOF_DAEMON'
#!/usr/bin/env bash
set -euo pipefail
export DEBIAN_FRONTEND=noninteractive
cd /opt/govless
PY=/opt/govless/venv/bin/python
[ -x "$PY" ] || PY=/usr/bin/python3
exec "$PY" -m govlessctl.daemon "$@"
EOF_DAEMON
cat >/usr/local/bin/govlessctl <<'EOF_CLI'
#!/usr/bin/env bash
set -euo pipefail
export DEBIAN_FRONTEND=noninteractive
cd /opt/govless
PY=/opt/govless/venv/bin/python
[ -x "$PY" ] || PY=/usr/bin/python3
exec "$PY" -m govlessctl.cli "$@"
EOF_CLI
chmod 0755 /opt/govless/bin/govlessctl-daemon /usr/local/bin/govlessctl
chown root:root /opt/govless/bin/govlessctl-daemon /usr/local/bin/govlessctl

# --- step 2: cloudflared (Lite or Pro non-TCP where Xray :443 has no HTTP fallback) ---
if [ "$NEED_TUNNEL" = "1" ]; then
    bash "${SELF_DIR}/install_cloudflared.sh" || true
    # Heal /usr/local/bin/cloudflared symlink if cloudflared is installed elsewhere (e.g. /usr/bin/cloudflared via apt)
    if [ ! -x /usr/local/bin/cloudflared ] && command -v cloudflared >/dev/null 2>&1; then
        ln -sf "$(command -v cloudflared)" /usr/local/bin/cloudflared 2>/dev/null || true
    fi
fi

# --- step 2b: logrotate config for Phase-A tunnel logs (KD-N10) ---
if [ "$CTL_ONLY" != "1" ]; then
    install -d -m 0755 /etc/logrotate.d
    cat >/etc/logrotate.d/govless <<'EOF_LOGROTATE'
/var/log/cloudflared.log /var/log/govless-tunnel.log /var/log/govless-tunnel-health.log {
    weekly
    rotate 4
    maxsize 10M
    missingok
    notifempty
    compress
    delaycompress
    copytruncate
}
EOF_LOGROTATE
    chmod 0644 /etc/logrotate.d/govless
fi

# --- step 3: copy scripts to /usr/local/bin ---
install -d -m 0755 /usr/local/bin
BIN_LIST=(govless-bot govless-tunnel-url-extract govless-tunnel-health-check
          govless-tunnel-escalation-check govless-audit-prune)
[ "$CTL_ONLY" = "1" ] && BIN_LIST=(govless-audit-prune)
for s in "${BIN_LIST[@]}"; do
    if [ -f "${BIN_SRC}/${s}" ]; then
        install -m 0755 "${BIN_SRC}/${s}" "/usr/local/bin/${s}"
    else
        echo "install_phase_a.sh: WARN: ${BIN_SRC}/${s} missing" >&2
    fi
done

# --- step 4: copy systemd units ---
UNIT_DST=/etc/systemd/system
install -d -m 0755 "$UNIT_DST"

BASE_UNITS=(
    govlessctl.service
    govless-bot.service
    govless-audit-prune.service
    govless-audit-prune.timer
)
LITE_UNITS=(
    cloudflared-quick.service
    cloudflared-url.path
    cloudflared-url.service
    tunnel-health.service
    tunnel-health.timer
    webapp-frontend.service
)

if [ "$CTL_ONLY" = "1" ]; then
    BASE_UNITS=(govlessctl.service govless-audit-prune.service govless-audit-prune.timer)
    LITE_UNITS=()
fi
for u in "${BASE_UNITS[@]}" "${LITE_UNITS[@]}"; do
    if [ -f "${SYSTEMD_SRC}/${u}" ]; then
        install -m 0644 "${SYSTEMD_SRC}/${u}" "${UNIT_DST}/${u}"
    else
        echo "install_phase_a.sh: WARN: unit ${u} missing in ${SYSTEMD_SRC}" >&2
    fi
done

# --- step 5: nginx snippet (installed whenever nginx exists so Lite -> Pro has it ready) ---
if [ "$CTL_ONLY" != "1" ] && command -v nginx >/dev/null 2>&1; then
    SNIP_DST=/etc/nginx/snippets
    install -d -m 0755 "$SNIP_DST"
    install -m 0644 "${NGINX_SRC}/govless-webapp.conf" "${SNIP_DST}/govless-webapp.conf"
fi
if [ "$MODE" = "pro" ] && [ "$CTL_ONLY" != "1" ] && command -v nginx >/dev/null 2>&1; then

    # Try to wire the include into the existing Pro site, if not present already.
    # Prefer /etc/nginx/sites-available/* over sites-enabled/* and resolve symlinks
    # so /etc/nginx/sites-enabled/govless remains a symlink (QA-LIVE-04).
    if [ -n "${GOVLESS_NGINX_SITE:-}" ]; then
        SITE="$GOVLESS_NGINX_SITE"
    else
        SITE=""
        for candidate in \
            /etc/nginx/sites-available/govless \
            /etc/nginx/sites-available/govless-pro.conf \
            /etc/nginx/sites-enabled/govless \
            /etc/nginx/sites-enabled/govless-pro.conf; do
            if [ -f "$candidate" ]; then
                SITE="$candidate"
                break
            fi
        done
    fi
    if [ -n "${SITE:-}" ] && [ -L "$SITE" ]; then
        _resolved_site="$(readlink -f "$SITE" 2>/dev/null || true)"
        [ -n "$_resolved_site" ] && [ -f "$_resolved_site" ] && SITE="$_resolved_site"
    fi

    if [ -n "${SITE:-}" ] && [ -f "$SITE" ] && ! grep -q 'govless-webapp.conf' "$SITE"; then
        # Pro usually has Xray on :443 with fallback to nginx :80. If a classic
        # TLS server exists, prefer it; otherwise insert into the first server.
        webapp_insert_mode="first-server"
        if grep -qE 'listen[[:space:]]+(\[::\]:)?443[[:space:]]+ssl' "$SITE"; then
            webapp_insert_mode="tls-server"
        fi
        if awk -v mode="$webapp_insert_mode" '
            BEGIN { inserted=0; in_target=0 }
            /^[[:space:]]*server[[:space:]]*\{/ {
                if (mode == "first-server" && !inserted) in_target=1
            }
            mode == "tls-server" && /listen[[:space:]]+(\[::\]:)?443[[:space:]]+ssl/ {
                in_target=1
            }
            in_target && /^}/ && !inserted {
                print "    include /etc/nginx/snippets/govless-webapp.conf;"
                inserted=1
                in_target=0
            }
            { print }
            END { if (!inserted) exit 9 }
        ' "$SITE" >"${SITE}.govless.tmp"; then
            cat "${SITE}.govless.tmp" >"$SITE" && rm -f "${SITE}.govless.tmp"
            echo "install_phase_a.sh: wired govless-webapp.conf into ${SITE}"
        else
            rm -f "${SITE}.govless.tmp"
            echo "install_phase_a.sh: WARN: could not wire govless-webapp.conf into ${SITE}" >&2
        fi
    elif [ -z "${SITE:-}" ]; then
        echo "install_phase_a.sh: WARN: goVLESS nginx site not found; WebApp not wired" >&2
    fi

    if nginx -t >/dev/null 2>&1; then
        systemctl restart nginx >/dev/null 2>&1 || systemctl reload nginx >/dev/null 2>&1 || true
    else
        echo "install_phase_a.sh: WARN: nginx -t failed; review ${SITE}" >&2
    fi
fi

# --- step 6: daemon-reload + enable ---
systemctl daemon-reload

# Base units: enable (do NOT start govless-bot — needs BOT_TOKEN).
systemctl enable govlessctl.service >/dev/null 2>&1 || true
[ "$CTL_ONLY" = "1" ] || systemctl enable govless-bot.service >/dev/null 2>&1 || true
systemctl enable govless-audit-prune.timer >/dev/null 2>&1 || true

# Clear any prior StartLimitBurst failure (e.g. after Ubuntu Python 3.12 -> 3.14
# upgrade crashed services before this venv rebuild).
systemctl reset-failed govlessctl.service govless-bot.service webapp-frontend.service >/dev/null 2>&1 || true

# Start/restart govlessctl FIRST (both webapp-frontend and govless-bot Require it).
if systemctl is-active --quiet govlessctl.service 2>/dev/null; then
    systemctl try-restart govlessctl.service >/dev/null 2>&1 \
        && echo "install_phase_a.sh: restarted govlessctl.service (new code)" \
        || echo "install_phase_a.sh: WARN: could not restart govlessctl.service" >&2
else
    systemctl start govlessctl.service >/dev/null 2>&1 || \
        echo "install_phase_a.sh: WARN: govlessctl.service did not start (check /opt/govless/bin/govlessctl-daemon)" >&2
fi
systemctl start govless-audit-prune.timer >/dev/null 2>&1 || true

# Configure tunnel/frontend stack BEFORE starting/restarting govless-bot so
# /run/govless/tunnel.url is ready before apply_menu_buttons_once() runs (GC-11 / BW-S6).
if [ "$NEED_TUNNEL" = "1" ]; then
    systemctl enable webapp-frontend.service >/dev/null 2>&1 || true
    systemctl enable cloudflared-quick.service >/dev/null 2>&1 || true
    systemctl enable cloudflared-url.path >/dev/null 2>&1 || true
    systemctl enable tunnel-health.timer >/dev/null 2>&1 || true

    if systemctl is-active --quiet webapp-frontend.service 2>/dev/null; then
        systemctl try-restart webapp-frontend.service >/dev/null 2>&1 \
            && echo "install_phase_a.sh: restarted webapp-frontend.service (new code)" \
            || echo "install_phase_a.sh: WARN: could not restart webapp-frontend.service" >&2
    else
        systemctl start webapp-frontend.service >/dev/null 2>&1 || true
    fi
    if [ ! -x /usr/local/bin/cloudflared ] && command -v cloudflared >/dev/null 2>&1; then
        ln -sf "$(command -v cloudflared)" /usr/local/bin/cloudflared 2>/dev/null || true
    fi
    if [ -x /usr/local/bin/cloudflared ]; then
        systemctl start cloudflared-url.path >/dev/null 2>&1 || true
        systemctl restart cloudflared-quick.service >/dev/null 2>&1 || \
            systemctl start cloudflared-quick.service >/dev/null 2>&1 || true
        # cloudflared can print the quick-tunnel URL before the .path unit is
        # active; run the extractor synchronously so /run/govless/tunnel.url is
        # populated before govless-bot starts below.
        systemctl start cloudflared-url.service >/dev/null 2>&1 || true
        systemctl start tunnel-health.timer >/dev/null 2>&1 || true
    else
        echo "install_phase_a.sh: NOTE: cloudflared not present; tunnel stack enabled but not started." >&2
    fi
elif [ "$MODE" = "pro" ] || [ "$CTL_ONLY" = "1" ]; then
    # Pro (TCP transport) serves the Mini App directly via nginx (/app/ + /api/rpc);
    # ensure Lite Quick Tunnel & webapp-frontend units are stopped/disabled.
    # (Pro with xhttp/grpc enters NEED_TUNNEL=1 above and keeps Quick Tunnel active.)
    for _lu in tunnel-health.timer tunnel-health.service cloudflared-url.path \
               cloudflared-url.service cloudflared-quick.service webapp-frontend.service; do
        systemctl disable --now "$_lu" >/dev/null 2>&1 || true
    done
    rm -f /run/govless/tunnel.url 2>/dev/null || true
fi

# Restart/start govless-bot AFTER webapp-frontend & cloudflared-quick so
# apply_menu_buttons_once() immediately sees the live Mini App URL (GC-11 / BW-S6).
if [ "$CTL_ONLY" != "1" ]; then
    if systemctl is-active --quiet govless-bot.service 2>/dev/null; then
        systemctl try-restart govless-bot.service >/dev/null 2>&1 \
            && echo "install_phase_a.sh: restarted govless-bot.service (new code)" \
            || echo "install_phase_a.sh: WARN: could not restart govless-bot.service" >&2
    elif grep -qE '^BOT_TOKEN=[^[:space:]]+' /etc/govless/bot.env 2>/dev/null; then
        systemctl start govless-bot.service >/dev/null 2>&1 || \
            echo "install_phase_a.sh: WARN: govless-bot.service did not start" >&2
    fi
fi

# Friendly reminder about BOT_TOKEN (suppressed during quiet in-place upgrades: R2-19).
if [ "$CTL_ONLY" != "1" ] && [ "$QUIET" != "1" ] && grep -qE '^BOT_TOKEN=[[:space:]]*$' /etc/govless/bot.env 2>/dev/null; then
    cat <<EOF

────────────────────────────────────────────────────────────────────
goVLESS Phase A installed (mode=${MODE}).

NEXT STEP: edit /etc/govless/bot.env, set BOT_TOKEN=<value from @BotFather>,
then start the bot:

    systemctl restart govlessctl.service
    systemctl start govless-bot.service
    systemctl status govless-bot.service

Use /admin <ADMIN_CLAIM_TOKEN> in the bot chat to claim the first admin seat.
────────────────────────────────────────────────────────────────────
EOF
fi

exit 0
