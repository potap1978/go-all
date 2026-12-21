#!/bin/bash
# goVLESS — Copyright (c) 2025-2026 potap1978. All rights reserved.
# Licensed under the goVLESS Source-Available License (see the LICENSE file).
# Redistribution, mirroring, or republishing in any form — whole or partial,
# modified or not — is prohibited without prior written permission.

# goVLESS bootstrap — one-liner installer
# Usage: bash <(curl -sL URL/bootstrap.sh)
set -euo pipefail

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

# Codex 019: ensure git never tries interactive auth on any path.
# Without these, `git fetch` against a private HTTPS remote with no
# credentials will fall through to `Username for 'https://github.com:'`
# prompt and block the installer indefinitely.
export GIT_TERMINAL_PROMPT=0
export GIT_ASKPASS=/bin/false
# Anti-hang on throttled links (RU DPI stalls transfers mid-stream): abort any
# git transfer that drops under 1 KB/s for 20s instead of hanging forever.
export GIT_HTTP_LOW_SPEED_LIMIT=1024
export GIT_HTTP_LOW_SPEED_TIME=20

# Source repo. goVLESS pro lives in the public monorepo potap1978/go-all,
# in the "govless" subdirectory. The whole repository is cloned because
# goInstaller reads this checkout's HEAD to learn the installed branch; the
# product's own files are run from $INSTALL_DIR/$GOVLESS_REPO_DIR.
# GH_TOKEN is optional and only needed for a fork or a private mirror:
#   1) gh auth login (interactive, GH PAT) before running this script;
#   2) GH_TOKEN env var set, passed via Authorization Basic header (NOT in URL —
#      keeps token out of .git/config and stderr on failure).
REPO="${GOVLESS_REPO:-https://github.com/potap1978/go-all.git}"
# Subdirectory of the monorepo that holds this product.
SUBDIR="${GOVLESS_REPO_DIR:-govless}"
BRANCH="${GOVLESS_BRANCH:-main}"
# Overridable only so the branch-switch test can drive the real script against a
# throwaway directory; every real install uses the default.
INSTALL_DIR="${GOVLESS_INSTALL_DIR:-/opt/govless-installer}"
# Canonical URL (no token) — for error messages and final remote
REPO_CANONICAL="$REPO"

# Build auth args for git: use Authorization header (NEVER put token in URL,
# git would persist it into .git/config and leak via stderr on failure).
GIT_AUTH_ARGS=()
if [ -n "${GH_TOKEN:-}" ] && [[ "$REPO" == https://github.com/* ]] && [[ "$REPO" != *"@"* ]]; then
    AUTH_B64=$(printf "x-access-token:%s" "$GH_TOKEN" | base64 | tr -d '\r\n')
    # Через окружение, а не `git -c …`: аргументы командной строки читает любой
    # локальный пользователь в `ps`/`/proc/<pid>/cmdline`, окружение — только root
    # (QA S-22). git ≥ 2.31 (Ubuntu 22.04+, Debian 12+).
    export GIT_CONFIG_COUNT=1
    export GIT_CONFIG_KEY_0="http.${REPO}.extraHeader"
    export GIT_CONFIG_VALUE_0="Authorization: Basic $AUTH_B64"
    unset GH_TOKEN
fi

# Colors
RED='\033[0;31m'; GREEN='\033[0;32m'; CYAN='\033[0;36m'; NC='\033[0m'; BOLD='\033[1m'
# Install by install key (Kaskad exit node, contract v1): the code is the
# package tree the Kaskad node delivered — no git, no network, no GitHub token.
# Only the machine actions run this way; govless.sh itself refuses before any
# change, then lays the tree out in $INSTALL_DIR. stdout stays clean: it carries
# the one JSON result line of govless.sh and nothing else.
if [ -n "${GOVLESS_LOCAL_TREE:-}" ]; then
    _lt_ok=0
    for _a in "$@"; do case "$_a" in --action=*) _lt_ok=1 ;; esac; done
    LOCAL_TREE="$(cd "$GOVLESS_LOCAL_TREE" 2>/dev/null && pwd -P)" || LOCAL_TREE=""
    if [ "$_lt_ok" != 1 ] || [ -z "$LOCAL_TREE" ] || [ ! -f "$LOCAL_TREE/govless.sh" ] \
        || [ ! -f "$LOCAL_TREE/gopack.json" ]; then
        echo "goVLESS: GOVLESS_LOCAL_TREE needs a package tree (govless.sh, gopack.json) and --action=…" >&2
        exit 64
    fi
    unset GIT_CONFIG_COUNT GIT_CONFIG_KEY_0 GIT_CONFIG_VALUE_0 AUTH_B64 GH_TOKEN
    exec bash "$LOCAL_TREE/govless.sh" "$@"
fi

# Stop with an explanation instead of running code from a branch nobody asked
# for. First argument is the headline, the rest are indented detail lines;
# empty ones are dropped so callers can pass an optional git error through.
die() {
    echo -e "  ${RED}✗${NC} $1"
    shift
    while [ $# -gt 0 ]; do
        [ -z "$1" ] || echo "     $1"
        shift
    done
    echo ""
    exit 1
}

echo ""
echo -e "  ${CYAN}${BOLD}goVLESS Installer${NC}"
echo -e "  ${CYAN}─────────────────${NC}"
echo ""

# Root check
if [ "$(id -u)" -ne 0 ]; then
    echo -e "  ${RED}✗${NC} Run as root: ${BOLD}sudo --preserve-env=GH_TOKEN,GOVLESS_BRANCH,GOVLESS_REPO,GOVLESS_LANG,GOVLESS_INSTALL_DIR bash bootstrap.sh${NC}"
    exit 1
fi

# Pause background APT timers immediately so unattended-upgrades cannot grab the
# dpkg lock mid-install. Keep _GV_APT_PAUSE_OWNER_PID unset so govless.sh claims
# ownership and resumes them in its EXIT trap; our EXIT trap restores them if
# bootstrap exits before exec'ing govless.sh (e.g. error or GOVLESS_BOOTSTRAP_ONLY=1).
NEW_DIR=""
_GV_PAUSED_APT_TIMERS=""
_gv_boot_resume_apt() {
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
_gv_boot_cleanup() {
    rm -rf "${NEW_DIR:-}" 2>/dev/null || true
    _gv_boot_resume_apt
}
trap _gv_boot_cleanup EXIT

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
_gv_boot_stop_unattended() {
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

# Install git if missing (wait up to 300s for boot-time unattended-upgrades dpkg lock)
if ! command -v git &>/dev/null; then
    echo -e "  ${CYAN}ℹ${NC}  Installing git..."
    _gv_boot_stop_unattended
    if DEBIAN_FRONTEND=noninteractive timeout 360 apt-get -o DPkg::Lock::Timeout=300 update -qq >/dev/null 2>&1; then
        export GOVLESS_APT_UPDATED=1
    fi
    DEBIAN_FRONTEND=noninteractive timeout 360 apt-get -o DPkg::Lock::Timeout=300 install -y -qq git >/dev/null 2>&1 || true
    command -v git &>/dev/null || die "Failed to install git via apt-get." "Wait for system package updates to finish or run: apt-get update && apt-get install -y git"
fi

# Clone or update.
#
# `git clone -b <branch> --depth 1` produces a SINGLE-BRANCH clone: its only
# fetch refspec is +refs/heads/<that branch>:refs/remotes/origin/<that branch>.
# A later `git fetch origin dev` on such a clone writes FETCH_HEAD and nothing
# else — refs/remotes/origin/dev is never created, so every checkout against it
# fails, the old `|| true` chain swallowed the failures, and "Updated to latest
# dev" got printed over a tree that was still on main. goInstaller reads this
# clone's HEAD to decide which branch is live, so that lie reached its UI too.
# Hence: widen the refspec, switch with a single -B checkout, and VERIFY before
# claiming anything.
ALL_BRANCHES_REFSPEC='+refs/heads/*:refs/remotes/origin/*'

# The clone has to be OURS before it is updated. goVLESS Lite from the public
# guide (potap1978/go-all-lite-version) clones itself into this very directory,
# and "updating" that clone fetched Lite again: goInstaller's "install goVLESS
# pro" printed "Updated to latest main" and opened the Lite menu. A clone of any
# other repository is replaced with a fresh clone of $REPO. Only installer code
# lives here: the VPN, the 3X-UI panel, keys and users are in /opt/govless and
# the panel database, and govless.sh takes them over as an existing install
# (Lite and pro share the config schema). Lite's own remove_everything deletes
# this directory for the same reason: nothing but code is in it.
#
# Compared as lower-case owner/repo: https, ssh, token-in-URL and ".git"-less
# spellings of one repository must match, and GitHub names ignore case.
repo_id() {
    local u="${1%/}"
    u="${u%.git}"
    u="${u#*://}"                     # scheme
    u="${u#*@}"                       # user:token@ or git@
    u="${u/github.com:/github.com/}"  # scp-like git@github.com:owner/repo
    printf '%s' "$u" | tr '[:upper:]' '[:lower:]'
}
FOREIGN_ORIGIN=""
if [ -d "$INSTALL_DIR/.git" ]; then
    ORIGIN_URL="$(git -C "$INSTALL_DIR" config --get remote.origin.url 2>/dev/null || true)"
    if [ "$(repo_id "$ORIGIN_URL")" != "$(repo_id "$REPO_CANONICAL")" ]; then
        FOREIGN_ORIGIN="${ORIGIN_URL:-no origin}"
    fi
fi

if [ -d "$INSTALL_DIR/.git" ] && [ -z "$FOREIGN_ORIGIN" ]; then
    echo -e "  ${CYAN}ℹ${NC}  Updating..."
    cd "$INSTALL_DIR"
    # Read BEFORE touching anything: needed to tell "no update happened, same
    # branch" (survivable) from "no update happened, wrong branch" (fatal).
    WAS_BRANCH="$(git rev-parse --abbrev-ref HEAD 2>/dev/null || true)"
    # Heals clones made by earlier versions of this script, which are still
    # single-branch on every server installed so far, and normalizes origin URL
    # to $REPO_CANONICAL so GIT_CONFIG_KEY_0 (http.<REPO>.extraHeader) matches
    # even when the existing clone's origin lacked `.git` or differed in case (HC-12).
    git config remote.origin.url "$REPO_CANONICAL" 2>/dev/null || true
    git config --replace-all remote.origin.fetch "$ALL_BRANCHES_REFSPEC" 2>/dev/null || true

    # Keep a shallow clone shallow — otherwise fetching a branch it has never
    # seen drags in that branch's entire history.
    FETCH_ARGS=()
    if [ -f "$(git rev-parse --git-dir 2>/dev/null || echo .git)/shallow" ]; then
        FETCH_ARGS=(--depth 1)
    fi
    # Explicit destination ref rather than a bare branch name: this creates
    # origin/$BRANCH even if the config rewrite above did not stick.
    if timeout 180 git "${GIT_AUTH_ARGS[@]}" fetch "${FETCH_ARGS[@]}" origin \
        "+refs/heads/${BRANCH}:refs/remotes/origin/${BRANCH}" --quiet 2>/dev/null; then
        # -B creates the local branch or force-moves it onto the remote one, in
        # one step; -f makes a dirty working copy a non-issue.
        CHECKOUT_ERR="$(git checkout -q -f -B "$BRANCH" "origin/$BRANCH" 2>&1 || true)"

        # Verify rather than trust. A broken index, a missing origin/$BRANCH or a
        # permissions problem all leave HEAD where it was, and "Updated" must
        # never be printed over a HEAD that did not move.
        NOW_BRANCH="$(git rev-parse --abbrev-ref HEAD 2>/dev/null || true)"
        NOW_HEAD="$(git rev-parse HEAD 2>/dev/null || true)"
        WANT_HEAD="$(git rev-parse "origin/$BRANCH" 2>/dev/null || true)"
        if [ "$NOW_BRANCH" != "$BRANCH" ] || [ -z "$WANT_HEAD" ] || [ "$NOW_HEAD" != "$WANT_HEAD" ]; then
            die "Could not switch $INSTALL_DIR to branch '$BRANCH'." \
                "HEAD is on '${NOW_BRANCH:-unknown}' (${NOW_HEAD:0:7}), expected '$BRANCH' (${WANT_HEAD:0:7})." \
                "${CHECKOUT_ERR}" \
                "Nothing was started. Fix: rm -rf $INSTALL_DIR and run this installer again."
        fi
        echo -e "  ${GREEN}✓${NC}  Updated to latest $BRANCH"
    else
        # Two very different problems land here: a branch that does not exist
        # (bad GOVLESS_BRANCH) and a repo we cannot reach (token/network). One
        # cheap ls-remote separates them, and only on the failure path.
        if REMOTE_HEADS="$(timeout 60 git "${GIT_AUTH_ARGS[@]}" ls-remote --heads origin "$BRANCH" 2>/dev/null)"; then
            [ -n "$REMOTE_HEADS" ] || die \
                "Branch '$BRANCH' does not exist in $REPO_CANONICAL." \
                "Check GOVLESS_BRANCH. Nothing was changed."
        fi
        if [ "$WAS_BRANCH" = "$BRANCH" ]; then
            # Same branch as installed: the local copy IS $BRANCH, just possibly
            # stale. Run it, but never call that an update.
            echo -e "  ${CYAN}ℹ${NC}  Could not reach the repo — running the LOCAL copy of '$BRANCH'."
            echo -e "  ${CYAN}ℹ${NC}  NO update was applied; this copy may be outdated."
            echo -e "  ${CYAN}ℹ${NC}  To update next time: fix the network and run the installer again."
        else
            # A different branch was asked for and we have no way to get it.
            # Starting the installed one would run code the operator did not pick.
            die "Asked for branch '$BRANCH', but the repo is unreachable." \
                "The installed copy is on '${WAS_BRANCH:-unknown}', so running it would be the wrong branch." \
                "Fix the network (or set GH_TOKEN for a private mirror) and run again. Nothing was changed."
        fi
    fi
else
    if [ -n "$FOREIGN_ORIGIN" ]; then
        echo -e "  ${CYAN}ℹ${NC}  $INSTALL_DIR is a clone of another repository: $FOREIGN_ORIGIN"
        echo -e "  ${CYAN}ℹ${NC}  Replacing it with goVLESS pro. The VPN, the panel, keys and users stay as they are."
    fi
    echo -e "  ${CYAN}ℹ${NC}  Downloading goVLESS..."
    # Clone NEXT TO the target and swap only once the clone is complete: with no
    # key or no network the server keeps the installer it had, and the `govless`
    # command pointing into it keeps working.
    NEW_DIR="${INSTALL_DIR}.new.$$"
    rm -rf "$NEW_DIR"
    if ! timeout 180 git "${GIT_AUTH_ARGS[@]}" clone --progress -b "$BRANCH" --depth 1 "$REPO_CANONICAL" "$NEW_DIR"; then
        rm -rf "$NEW_DIR"
        NEW_DIR=""
        echo -e "  ${RED}✗${NC} Failed to reach $REPO_CANONICAL (branch $BRANCH)."
        echo -e "  ${RED}✗${NC} Check the network; set GH_TOKEN only if the repository needs auth."
        if [ -e "$INSTALL_DIR" ]; then
            echo -e "  ${RED}✗${NC} $INSTALL_DIR was left as it was. Nothing was started."
        fi
        exit 1
    fi
    rm -rf "$INSTALL_DIR"
    mv "$NEW_DIR" "$INSTALL_DIR"
    NEW_DIR=""
    # Widen it here too, not only on update: the FIRST branch switch after a
    # fresh install has to work without a reinstall.
    git -C "$INSTALL_DIR" config --replace-all remote.origin.fetch "$ALL_BRANCHES_REFSPEC" 2>/dev/null || true
    CLONED_BRANCH="$(git -C "$INSTALL_DIR" rev-parse --abbrev-ref HEAD 2>/dev/null || true)"
    [ "$CLONED_BRANCH" = "$BRANCH" ] || die \
        "Cloned $REPO_CANONICAL but HEAD is on '${CLONED_BRANCH:-unknown}', not '$BRANCH'."
fi

if [ ! -f "$INSTALL_DIR/$SUBDIR/govless.sh" ]; then
    echo -e "  ${RED}✗${NC} Download failed"
    exit 1
fi

echo -e "  ${GREEN}✓${NC}  Ready"
echo ""

# Sync-only mode: bring the checkout to $BRANCH, verify it, and stop there
# without starting the installer. goInstaller reads the branch from this clone's
# HEAD and the version from lib/common.sh, and a caller that only wants those
# two answers — or an operator verifying a branch move on a live server — must
# not have an install kicked off underneath them.
if [ "${GOVLESS_BOOTSTRAP_ONLY:-0}" = "1" ]; then
    echo -e "  ${CYAN}ℹ${NC}  Sync only (GOVLESS_BOOTSTRAP_ONLY=1) — installer not started."
    echo ""
    exit 0
fi

# Run
cd "$INSTALL_DIR/$SUBDIR"
# curl|bash puts THIS script on stdin; reconnect the child's stdin to the
# controlling terminal (when one exists) IN the exec so govless.sh prompts read
# keystrokes. Detached/non-interactive runs (no /dev/tty) keep piped stdin.
#
# The probe OPENS /dev/tty instead of asking `test -r`: with no controlling
# terminal (systemd unit, cron, `ssh host bash ...` without -t) the device node
# is still readable by access(2) but opening it fails with ENXIO, and the old
# `[ -r /dev/tty ]` sent the installer straight into
# "bootstrap.sh: /dev/tty: No such device or address" right after "✓ Ready".
# Scrub GitHub auth env vars before handing off to interactive govless.sh (KD-S9, R4-L05)
unset GIT_CONFIG_COUNT GIT_CONFIG_KEY_0 GIT_CONFIG_VALUE_0 AUTH_B64 GH_TOKEN
# If offline fallback landed on a pre-v1.5.5 govless.sh that does not handle
# _GV_PAUSED_APT_TIMERS, resume our paused timers before exec so they never leak.
# Keep EXIT trap armed: successful exec does not fire EXIT, while failed exec/tty
# open retains recovery.
grep -q '_GV_PAUSED_APT_TIMERS' govless.sh 2>/dev/null || _gv_boot_resume_apt
if [ ! -t 0 ] && (exec 3</dev/tty) 2>/dev/null; then
    exec bash govless.sh "$@" < /dev/tty
else
    exec bash govless.sh "$@"
fi
