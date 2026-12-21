#!/bin/bash
# goVLESS — Copyright (c) 2025-2026 potap1978. All rights reserved.
# Licensed under the goVLESS Source-Available License (see the LICENSE file).
# Redistribution, mirroring, or republishing in any form — whole or partial,
# modified or not — is prohibited without prior written permission.

# goVLESS Installer Bootstrap
# Usage: curl -sL https://is.gd/govless | sudo bash
set -e

# R6-LC-03: Ensure standard system tool directories are on PATH (Debian `su` and
# minimal cron omit /usr/sbin:/sbin). Strictly APPEND missing directories so any
# caller-supplied PATH prefix remains first. Skip augmenting a hermetic non-system PATH.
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

# Codex 019: never let git prompt interactively (private repo + no creds
# would otherwise block on "Username for 'https://github.com:'").
export GIT_TERMINAL_PROMPT=0
export GIT_ASKPASS=/bin/false
export GIT_HTTP_LOW_SPEED_LIMIT=1024
export GIT_HTTP_LOW_SPEED_TIME=20

# Ensure root
if [ "$EUID" -ne 0 ]; then
    echo "Error: Run as root: sudo --preserve-env=GH_TOKEN,GOVLESS_BRANCH,GOVLESS_REPO,GOVLESS_LANG,GOVLESS_INSTALL_DIR bash install.sh"
    exit 1
fi

# Pause background APT timers immediately so unattended-upgrades cannot grab the
# dpkg lock mid-install. Keep _GV_APT_PAUSE_OWNER_PID unset so govless.sh claims
# ownership and resumes them in its EXIT trap; our EXIT trap restores them if
# install.sh exits before exec'ing govless.sh.
_tmp=""
_GV_PAUSED_APT_TIMERS=""
_gv_inst_resume_apt() {
    [ -n "${_GV_PAUSED_APT_TIMERS:-}" ] || return 0
    [ -d /run/systemd/system ] && command -v systemctl >/dev/null 2>&1 || return 0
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
}
_gv_inst_cleanup() {
    rm -rf "${_tmp:-}" 2>/dev/null || true
    _gv_inst_resume_apt
}
trap _gv_inst_cleanup EXIT

unset _GV_APT_PAUSE_OWNER_PID
if [ "${GOVLESS_NO_PAUSE_APT:-0}" != "1" ] && [ -d /run/systemd/system ] && command -v systemctl >/dev/null 2>&1; then
    _gv_cur_timers=" "
    for _gv_t in apt-daily.timer apt-daily-upgrade.timer; do
        if systemctl is-active --quiet "$_gv_t" 2>/dev/null; then
            if systemctl stop "$_gv_t" >/dev/null 2>&1; then
                case "$_gv_cur_timers" in
                    *" $_gv_t "*) ;;
                    *)
                        _GV_PAUSED_APT_TIMERS="${_GV_PAUSED_APT_TIMERS:+${_GV_PAUSED_APT_TIMERS} }$_gv_t"
                        _gv_cur_timers=" ${_GV_PAUSED_APT_TIMERS} "
                        ;;
                esac
            fi
        fi
    done
    export _GV_PAUSED_APT_TIMERS="${_GV_PAUSED_APT_TIMERS:-}"
    unset _gv_t _gv_cur_timers
    if command -v pgrep >/dev/null 2>&1 && ! pgrep -x dpkg >/dev/null 2>&1; then
        for _gv_s in apt-daily.service packagekit.service; do
            systemctl stop --no-block "$_gv_s" >/dev/null 2>&1 || true
        done
        unset _gv_s
    fi
fi

# Politely ask Ubuntu's /usr/bin/unattended-upgrade to finish its active
# MinimalSteps package and exit (SIGTERM only, never SIGKILL, never dpkg).
_gv_inst_stop_unattended() {
    [ "${GOVLESS_NO_STOP_UNATTENDED:-0}" = "1" ] && return 0
    [ -d /proc ] || return 0
    if command -v python3 >/dev/null 2>&1; then
        python3 - /proc "$$" "${BASHPID:-$$}" <<'PYEOF' 2>/dev/null || true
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
    fi
}

# Install minimal deps for bootstrap only when git or curl is actually missing
if ! command -v git >/dev/null 2>&1 || ! command -v curl >/dev/null 2>&1; then
    _gv_inst_stop_unattended
    if DEBIAN_FRONTEND=noninteractive timeout 360 apt-get -o DPkg::Lock::Timeout=300 update -qq >/dev/null 2>&1; then
        export GOVLESS_APT_UPDATED=1
    fi
    DEBIAN_FRONTEND=noninteractive timeout 360 apt-get -o DPkg::Lock::Timeout=300 install -y -qq git curl >/dev/null 2>&1 || true
fi

# Clone or update repo (standardized on /opt/govless-installer to match bootstrap.sh)
INSTALL_DIR="${GOVLESS_INSTALL_DIR:-${GOVLESS_INSTALLER_DIR:-/opt/govless-installer}}"
REPO_DIR="$INSTALL_DIR"
# Build auth env once (never pass PAT via git -c on argv — visible in /proc/<pid>/cmdline)
REPO_URL="${GOVLESS_REPO:-https://github.com/potap1978/go-all.git}"
BRANCH="${GOVLESS_BRANCH:-main}"
# Product subdirectory inside the monorepo.
SUBDIR="${GOVLESS_REPO_DIR:-govless}"
if [ -n "${GH_TOKEN:-}" ] && [[ "$REPO_URL" == https://github.com/* ]] && [[ "$REPO_URL" != *"@"* ]]; then
    AUTH_B64=$(printf "x-access-token:%s" "$GH_TOKEN" | base64 | tr -d '\r\n')
    export GIT_CONFIG_COUNT=1
    export GIT_CONFIG_KEY_0="http.${REPO_URL}.extraHeader"
    export GIT_CONFIG_VALUE_0="Authorization: Basic $AUTH_B64"
    unset GH_TOKEN
fi

if [ -d "$REPO_DIR/.git" ]; then
    cd "$REPO_DIR"
    WAS_BRANCH="$(git rev-parse --abbrev-ref HEAD 2>/dev/null || true)"
    # Same trap as bootstrap.sh: on a single-branch clone `git fetch origin dev`
    # never creates origin/dev, so the switch silently no-ops. Widen the refspec
    # and normalize origin URL before fetching into an explicit destination ref.
    git config remote.origin.url "$REPO_URL" 2>/dev/null || true
    git config --replace-all remote.origin.fetch '+refs/heads/*:refs/remotes/origin/*' 2>/dev/null || true
    # Codex 019 fail-soft: if private-repo update can't auth, continue
    # with local copy rather than crashing. Avoid `git pull` (combines
    # fetch+merge, less predictable); use explicit fetch + checkout -B.
    if timeout 180 git fetch origin "+refs/heads/${BRANCH}:refs/remotes/origin/${BRANCH}" --quiet 2>/dev/null; then
        # -B in one step, then verify. The old `checkout || true` + `reset --hard
        # origin/$BRANCH` reset WHATEVER branch was checked out onto the requested
        # commit, so HEAD kept the old branch name over the new branch's code.
        git checkout -q -f -B "$BRANCH" "origin/$BRANCH" 2>/dev/null || true
        _now="$(git rev-parse --abbrev-ref HEAD 2>/dev/null || true)"
        if [ "$_now" != "$BRANCH" ] || \
           [ "$(git rev-parse HEAD 2>/dev/null || true)" != "$(git rev-parse "origin/$BRANCH" 2>/dev/null || true)" ]; then
            echo "✗  Не удалось переключить $REPO_DIR на ветку «$BRANCH» (сейчас «${_now:-неизвестно}»)."
            echo "✗  Ничего не запускаю. Удалите $REPO_DIR и повторите команду."
            exit 1
        fi
    else
        # Обновление не удалось (обычно — нет доступа/токена). НЕ крутим молча
        # возможно-УСТАРЕВШУЮ локальную копию: пробуем переклонировать начисто в
        # temp и подменить; только если и это не вышло — оставляем локальную копию
        # и ГРОМКО предупреждаем, показывая её версию.
        echo "ℹ  Не удалось обновить из $REPO_URL — переклонирую начисто…"
        _tmp="${REPO_DIR}.new.$$"
        rm -rf "$_tmp"
        if timeout 180 git clone -q --depth 1 --branch "$BRANCH" "$REPO_URL" "$_tmp" 2>/dev/null; then
            cd / && rm -rf "$REPO_DIR" && mv "$_tmp" "$REPO_DIR" && _tmp="" && cd "$REPO_DIR"
            git config --replace-all remote.origin.fetch '+refs/heads/*:refs/remotes/origin/*' 2>/dev/null || true
            echo "✓  Обновлено начисто."
        else
            rm -rf "$_tmp"
            _tmp=""
            _lv=$(grep -oE 'GOVLESS_VERSION=\"[^\"]+\"' "$REPO_DIR/$SUBDIR/lib/common.sh" 2>/dev/null | head -1)
            # Running a stale copy of the SAME branch is a judgement call the
            # operator can live with. Running a different branch under the name
            # they asked for is not — stop instead.
            if [ "$WAS_BRANCH" != "$BRANCH" ]; then
                echo "✗  Запрошена ветка «$BRANCH», но репозиторий недоступен,"
                echo "✗  а локальная копия — на ветке «${WAS_BRANCH:-неизвестно}». Ничего не запускаю."
                echo "✗  Задайте корректный GH_TOKEN (или почините сеть) и повторите команду."
                exit 1
            fi
            echo "⚠  ВНИМАНИЕ: обновиться не удалось — запускается ЛОКАЛЬНАЯ копия (${_lv:-версия неизвестна}) ветки «$BRANCH»."
            echo "⚠  Она может быть УСТАРЕВШЕЙ. Если ловите ошибки установки —"
            echo "⚠  задайте корректный GH_TOKEN и запустите команду снова."
        fi
    fi
else
    _tmp="${REPO_DIR}.new.$$"
    rm -rf "$_tmp"
    if ! timeout 180 git clone -q --depth 1 --branch "$BRANCH" "$REPO_URL" "$_tmp" 2>/dev/null; then
        rm -rf "$_tmp"
        _tmp=""
        echo "Error: failed to clone $REPO_URL"
        echo "Check the network, or set GH_TOKEN / run 'gh auth login' if the repository needs auth."
        echo "Or set GOVLESS_REPO to another mirror URL."
        exit 1
    fi
    rm -rf "$REPO_DIR"
    mv "$_tmp" "$REPO_DIR"
    _tmp=""
    git -C "$REPO_DIR" config --replace-all remote.origin.fetch '+refs/heads/*:refs/remotes/origin/*' 2>/dev/null || true
fi

cd "$REPO_DIR/$SUBDIR"
chmod +x govless.sh
unset GIT_CONFIG_COUNT GIT_CONFIG_KEY_0 GIT_CONFIG_VALUE_0 AUTH_B64 GH_TOKEN
grep -q '_GV_PAUSED_APT_TIMERS' govless.sh 2>/dev/null || _gv_inst_resume_apt
exec bash ./govless.sh "$@"
