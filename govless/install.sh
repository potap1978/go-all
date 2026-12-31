#!/bin/bash
# goVLESS — Copyright (c) 2025-2026 potap1978. All rights reserved.
# Licensed under the goVLESS Source-Available License (see the LICENSE file).
# Redistribution, mirroring, or republishing in any form — whole or partial,
# modified or not — is prohibited without prior written permission.

# goVLESS pro Installer Bootstrap — git-free SHA-pinned tarball loader
# Usage: see README.md (curl -K with 0600 config, token in GH_TOKEN or /opt/go-installer/token)
set -euo pipefail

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

# Ensure root
if [ "$EUID" -ne 0 ]; then
    echo "Error: Run as root: sudo --preserve-env=GH_TOKEN,GOVLESS_BRANCH,GOVLESS_REPO,GOVLESS_LANG,GOVLESS_INSTALL_DIR bash install.sh"
    exit 1
fi

# Capture auth token early (from GH_TOKEN or /opt/go-installer/token when root)
# and scrub GH_TOKEN from the environment immediately. Authorization header is
# written ONLY into a 0600 curl --config file cleaned via EXIT trap.
_gv_raw_tok="${GH_TOKEN:-}"
unset GH_TOKEN
_gv_tok_file="${GOVLESS_TOKEN_FILE:-/opt/go-installer/token}"
if [ -z "$_gv_raw_tok" ] && [ "$(id -u)" -eq 0 ] && [ -f "$_gv_tok_file" ] && [ ! -L "$_gv_tok_file" ]; then
    IFS= read -r _gv_raw_tok < "$_gv_tok_file" 2>/dev/null || true
fi
unset _gv_tok_file
_gv_raw_tok="${_gv_raw_tok//$'\r'/}"
_gv_raw_tok="${_gv_raw_tok//[[:space:]]/}"
_gv_raw_tok="${_gv_raw_tok//[\"\\]/}"
_gv_raw_tok="$(LC_ALL=C printf '%s' "$_gv_raw_tok" | tr -d '[:cntrl:]')"

INSTALL_DIR="${GOVLESS_INSTALL_DIR:-${GOVLESS_INSTALLER_DIR:-/opt/govless-installer}}"
REPO_DIR="$INSTALL_DIR"
REPO_URL="${GOVLESS_REPO:-https://github.com/potap1978/go-all.git}"
SUBDIR="${GOVLESS_REPO_DIR:-govless}"
BRANCH="${GOVLESS_BRANCH:-main}"
API_BASE="${GOVLESS_API_BASE:-https://api.github.com}"
API_BASE="${API_BASE%/}"

# Pause background APT timers immediately so unattended-upgrades cannot grab the
# dpkg lock mid-install. Keep _GV_APT_PAUSE_OWNER_PID unset so govless.sh claims
# ownership and resumes them in its EXIT trap; our EXIT trap restores them if
# install.sh exits before exec'ing govless.sh.
_tmp=""
_prev=""
_curl_cfg=""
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
    [ -n "${_curl_cfg:-}" ] && rm -f "$_curl_cfg" 2>/dev/null || true
    rm -rf "${_tmp:-}" 2>/dev/null || true
    if [ -n "${_prev:-}" ] && { [ -e "$_prev" ] || [ -L "$_prev" ]; }; then
        if [ ! -e "$REPO_DIR" ] && [ ! -L "$REPO_DIR" ]; then
            mv "$_prev" "$REPO_DIR" 2>/dev/null || true
        else
            rm -rf "$_prev" 2>/dev/null || true
        fi
    fi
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

# Install minimal deps for bootstrap only when curl or tar is actually missing (git is NOT required)
if ! command -v curl >/dev/null 2>&1 || ! command -v tar >/dev/null 2>&1; then
    _gv_inst_stop_unattended
    if DEBIAN_FRONTEND=noninteractive timeout 360 apt-get -o DPkg::Lock::Timeout=300 update -qq >/dev/null 2>&1; then
        export GOVLESS_APT_UPDATED=1
    fi
    DEBIAN_FRONTEND=noninteractive timeout 360 apt-get -o DPkg::Lock::Timeout=300 install -y -qq curl tar ca-certificates >/dev/null 2>&1 || true
    if ! command -v curl >/dev/null 2>&1 || ! command -v tar >/dev/null 2>&1; then
        echo "✗  Не удалось установить curl/tar через apt-get."
        unset _gv_raw_tok
        exit 1
    fi
fi

if [ -z "$BRANCH" ] || [ "$BRANCH" = "HEAD" ] || [[ ! "$BRANCH" =~ ^[A-Za-z0-9._/-]+$ ]] \
   || [[ "$BRANCH" == -* ]] || [[ "$BRANCH" == /* ]] || [[ "$BRANCH" == */ ]] \
   || [[ "$BRANCH" == *..* ]] || [[ "$BRANCH" == *//* ]]; then
    unset _gv_raw_tok
    echo "✗  Недопустимое имя ветки «${BRANCH}» (проверьте GOVLESS_BRANCH)."
    exit 1
fi

repo_id() {
    local u="${1%/}"
    u="${u%.git}"
    u="${u#*://}"
    u="${u#*@}"
    u="${u/github.com:/github.com/}"
    u="${u#github.com/}"
    printf '%s' "$u" | tr '[:upper:]' '[:lower:]'
}

repo_slug() {
    local u="${1%/}"
    u="${u%.git}"
    case "$u" in
        https://github.com/*|http://github.com/*) u="${u#*github.com/}" ;;
        git@github.com:*) u="${u#git@github.com:}" ;;
        ssh://git@github.com/*) u="${u#ssh://git@github.com/}" ;;
        https://*@"github.com"/*) u="${u#*@github.com/}" ;;
    esac
    if [[ "$u" =~ ^[A-Za-z0-9._-]+/[A-Za-z0-9._-]+$ ]]; then
        printf '%s' "$u"
    else
        printf 'potap1978/go-all'
    fi
}

REPO_SLUG="${GOVLESS_REPO_SLUG:-$(repo_slug "$REPO_URL")}"

_curl_cfg="$(umask 077 && mktemp "${TMPDIR:-/tmp}/govless-curl.XXXXXX")"
chmod 600 "$_curl_cfg"
printf 'user-agent = "goVLESS-installer"\n' > "$_curl_cfg"
_gv_has_token=0
if [ -n "$_gv_raw_tok" ] && { [ "$API_BASE" = "https://api.github.com" ] || [ -n "${GOVLESS_API_BASE:-}" ]; }; then
    printf 'header = "Authorization: Bearer %s"\n' "$_gv_raw_tok" >> "$_curl_cfg"
    _gv_has_token=1
fi
unset _gv_raw_tok

WAS_BRANCH=""
FOREIGN_ORIGIN=""
HAS_EXISTING=0
if [ -d "$REPO_DIR" ] && [ -f "$REPO_DIR/govless.sh" ]; then
    HAS_EXISTING=1
fi
if [ -d "$REPO_DIR" ]; then
    _src_branch=""
    _src_repo=""
    if [ -f "$REPO_DIR/.install-source" ] && [ ! -L "$REPO_DIR/.install-source" ]; then
        while IFS= read -r _ln || [ -n "$_ln" ]; do
            _ln="${_ln%$'\r'}"
            case "$_ln" in
                branch=*) _src_branch="${_ln#branch=}" ;;
                repo=*)   _src_repo="${_ln#repo=}" ;;
            esac
        done < "$REPO_DIR/.install-source"
        _src_branch="${_src_branch//[[:space:]\"\']/}"
        _src_repo="${_src_repo//[[:space:]\"\']/}"
        if [ -n "$_src_repo" ] \
           && [ "$(repo_id "$_src_repo")" != "$(repo_id "$REPO_URL")" ] \
           && [ "$(repo_id "$_src_repo")" != "$(repo_id "$REPO_SLUG")" ]; then
            FOREIGN_ORIGIN="$_src_repo"
        elif [ -n "$_src_branch" ] && [ "$_src_branch" != "HEAD" ]; then
            WAS_BRANCH="$_src_branch"
        fi
    fi
    if [ -z "$FOREIGN_ORIGIN" ] && [ -z "$WAS_BRANCH" ] \
       && [ -f "$REPO_DIR/.gopack-ref" ] && [ ! -L "$REPO_DIR/.gopack-ref" ]; then
        _gp_ref=""
        IFS= read -r _gp_ref < "$REPO_DIR/.gopack-ref" 2>/dev/null || true
        _gp_ref="${_gp_ref%$'\r'}"
        _gp_ref="${_gp_ref//[[:space:]]/}"
        if [ -n "$_gp_ref" ] && [ "$_gp_ref" != "HEAD" ]; then
            WAS_BRANCH="$_gp_ref"
        fi
    fi
    if [ -z "$FOREIGN_ORIGIN" ] && [ -e "$REPO_DIR/.git" ]; then
        _git_dir="$REPO_DIR/.git"
        if [ -f "$_git_dir" ] && [ ! -L "$_git_dir" ]; then
            _gd_line=""
            IFS= read -r _gd_line < "$_git_dir" 2>/dev/null || true
            _gd_line="${_gd_line%$'\r'}"
            case "$_gd_line" in
                "gitdir: "*)
                    _gd_path="${_gd_line#gitdir: }"
                    case "$_gd_path" in
                        /*) _git_dir="$_gd_path" ;;
                        *)  _git_dir="$REPO_DIR/$_gd_path" ;;
                    esac
                    ;;
            esac
            unset _gd_line _gd_path
        fi
        ORIGIN_URL=""
        if [ -f "$_git_dir/config" ]; then
            ORIGIN_URL="$(awk '
                /^[[:space:]]*\[/ {
                    in_orig = ($0 ~ /^[[:space:]]*\[remote[[:space:]]+"origin"\][[:space:]]*$/)
                    next
                }
                in_orig && /^[[:space:]]*url[[:space:]]*=/ {
                    sub(/^[[:space:]]*url[[:space:]]*=[[:space:]]*/, "", $0)
                    sub(/[[:space:]\r]+$/, "", $0)
                    print $0
                    exit
                }
            ' "$_git_dir/config" 2>/dev/null || true)"
        fi
        if [ -z "$ORIGIN_URL" ] && command -v git >/dev/null 2>&1; then
            ORIGIN_URL="$(git -C "$REPO_DIR" config --get remote.origin.url 2>/dev/null || true)"
        fi
        if [ ! -f "$REPO_DIR/.install-source" ] && [ ! -f "$REPO_DIR/.gopack-ref" ]; then
            if [ "$(repo_id "$ORIGIN_URL")" != "$(repo_id "$REPO_URL")" ] \
               && [ "$(repo_id "$ORIGIN_URL")" != "$(repo_id "$REPO_SLUG")" ]; then
                FOREIGN_ORIGIN="${ORIGIN_URL:-no origin}"
            fi
        fi
        if [ -z "$FOREIGN_ORIGIN" ] && [ -z "$WAS_BRANCH" ]; then
            if [ -f "$_git_dir/HEAD" ]; then
                _gh_line=""
                IFS= read -r _gh_line < "$_git_dir/HEAD" 2>/dev/null || true
                _gh_line="${_gh_line%$'\r'}"
                case "$_gh_line" in
                    "ref: refs/heads/"*) WAS_BRANCH="${_gh_line#ref: refs/heads/}" ;;
                esac
                unset _gh_line
            fi
            if [ -z "$WAS_BRANCH" ] && command -v git >/dev/null 2>&1; then
                _gb="$(git -C "$REPO_DIR" rev-parse --abbrev-ref HEAD 2>/dev/null || true)"
                [ -n "$_gb" ] && [ "$_gb" != "HEAD" ] && WAS_BRANCH="$_gb"
                unset _gb
            fi
        fi
        unset _git_dir ORIGIN_URL
    fi
    unset _src_branch _src_repo _ln _gp_ref
fi

IS_UPDATE=0
if [ "$HAS_EXISTING" = "1" ] && [ -z "$FOREIGN_ORIGIN" ] && [ -n "$WAS_BRANCH" ]; then
    IS_UPDATE=1
elif [ -n "$FOREIGN_ORIGIN" ]; then
    echo "ℹ  $REPO_DIR содержит другой репозиторий ($FOREIGN_ORIGIN) — заменяю на goVLESS pro."
fi

_tmp="${REPO_DIR}.new.$$"
rm -rf "$_tmp"
mkdir -p "$_tmp"
chmod 755 "$_tmp" 2>/dev/null || true

_sha_file="${_tmp}/.sha.tmp"
_tar_file="${_tmp}/.repo.tar.gz"
RESOLVED_SHA=""
RESOLVED_REF="$BRANCH"
MISSING_BRANCH=0

_sha_code="$(curl -q -sS -L --config "$_curl_cfg" \
    --connect-timeout 15 --max-time 30 \
    --speed-limit 1024 --speed-time 15 \
    -H "Accept: application/vnd.github.sha" \
    -o "$_sha_file" -w '%{http_code}' \
    "${API_BASE}/repos/${REPO_SLUG}/commits/${BRANCH}" 2>/dev/null || true)"
[ -n "$_sha_code" ] || _sha_code="000"

if [ "$_sha_code" = "200" ] && [ -s "$_sha_file" ]; then
    _raw_sha=""
    IFS= read -r _raw_sha < "$_sha_file" 2>/dev/null || true
    _raw_sha="${_raw_sha//$'\r'/}"
    _raw_sha="${_raw_sha//[[:space:]]/}"
    if [[ "$_raw_sha" =~ ^[0-9a-fA-F]{40}$ ]]; then
        RESOLVED_SHA="$(printf '%s' "$_raw_sha" | tr '[:upper:]' '[:lower:]')"
        RESOLVED_REF="$RESOLVED_SHA"
    fi
    unset _raw_sha
elif [ "$_sha_code" = "422" ]; then
    MISSING_BRANCH=1
elif [ "$_sha_code" = "404" ]; then
    if [ "$API_BASE" != "https://api.github.com" ]; then
        grep -q 'repo_not_found' "$_sha_file" 2>/dev/null || MISSING_BRANCH=1
    elif [ "$_gv_has_token" = "1" ]; then
        _repo_code="$(curl -q -sS -L --config "$_curl_cfg" \
            --connect-timeout 10 --max-time 20 \
            -o /dev/null -w '%{http_code}' \
            "${API_BASE}/repos/${REPO_SLUG}" 2>/dev/null || true)"
        [ "$_repo_code" = "200" ] && MISSING_BRANCH=1
        unset _repo_code
    fi
fi
rm -f "$_sha_file"

if [ "$MISSING_BRANCH" = "1" ]; then
    rm -rf "$_tmp"; _tmp=""
    rm -f "$_curl_cfg" 2>/dev/null || true; _curl_cfg=""
    echo "✗  Ветка «${BRANCH}» не существует в ${REPO_URL} (Branch '${BRANCH}' does not exist)."
    echo "✗  Проверьте GOVLESS_BRANCH. Ничего не изменено."
    exit 1
fi

DOWNLOAD_OK=0
if [ "$_sha_code" != "000" ] && [ "$_sha_code" != "401" ] \
   && ! { [ "$API_BASE" = "https://api.github.com" ] && [ "$_gv_has_token" != "1" ] && [ "$_sha_code" = "404" ]; }; then
    _tar_code="$(curl -q -sS -L --config "$_curl_cfg" \
        --connect-timeout 15 --max-time 180 \
        --retry 2 --retry-delay 2 --retry-connrefused \
        --speed-limit 1024 --speed-time 20 \
        -o "$_tar_file" -w '%{http_code}' \
        "${API_BASE}/repos/${REPO_SLUG}/tarball/${RESOLVED_REF}" 2>/dev/null || true)"
    [ -n "$_tar_code" ] || _tar_code="000"
    if [ "$_tar_code" = "422" ] || { [ "$_tar_code" = "404" ] && [ "$API_BASE" != "https://api.github.com" ]; }; then
        rm -rf "$_tmp"; _tmp=""
        rm -f "$_curl_cfg" 2>/dev/null || true; _curl_cfg=""
        echo "✗  Ветка «${BRANCH}» не существует в ${REPO_URL} (Branch '${BRANCH}' does not exist)."
        echo "✗  Проверьте GOVLESS_BRANCH. Ничего не изменено."
        exit 1
    fi
    if [ "$_tar_code" = "200" ] && [ -s "$_tar_file" ]; then
        if tar -xzf "$_tar_file" -C "$_tmp" --strip-components=1 2>/dev/null; then
            # B+ monorepo: product lives in $SUBDIR/ inside potap1978/go-all tarball.
            if [ -f "$_tmp/${SUBDIR}/govless.sh" ]; then
                _sub="$_tmp/.monorepo-sub.$$"
                mv "$_tmp/${SUBDIR}" "$_sub" 2>/dev/null || true
                find "$_tmp" -mindepth 1 -maxdepth 1 ! -name ".monorepo-sub.$$" -exec rm -rf {} + 2>/dev/null || true
                find "$_sub" -mindepth 1 -maxdepth 1 -exec mv {} "$_tmp/" \; 2>/dev/null || true
                rmdir "$_sub" 2>/dev/null || true
                unset _sub
            fi
            rm -f "$_tar_file"
            if [ -f "$_tmp/govless.sh" ] && [ ! -L "$_tmp/govless.sh" ]; then
                _first_line=""
                IFS= read -r _first_line < "$_tmp/govless.sh" 2>/dev/null || true
                _first_line="${_first_line%$'\r'}"
                case "$_first_line" in
                    "#!/bin/bash"*|"#!/usr/bin/env bash"*)
                        DOWNLOAD_OK=1
                        ;;
                esac
                unset _first_line
            fi
        fi
    fi
    rm -f "$_tar_file" 2>/dev/null || true
    unset _tar_code
fi
rm -f "$_curl_cfg" 2>/dev/null || true
_curl_cfg=""

if [ "$DOWNLOAD_OK" = "1" ]; then
    if [[ "$RESOLVED_SHA" =~ ^[0-9a-f]{40}$ ]]; then
        printf 'branch=%s\nsha=%s\nrepo=%s\n' "$BRANCH" "$RESOLVED_SHA" "$REPO_SLUG" > "$_tmp/.install-source"
    else
        printf 'branch=%s\nrepo=%s\n' "$BRANCH" "$REPO_SLUG" > "$_tmp/.install-source"
    fi
    printf '%s\n' "$BRANCH" > "$_tmp/.gopack-ref"
    chmod 644 "$_tmp/.install-source" "$_tmp/.gopack-ref" 2>/dev/null || true
    chmod +x "$_tmp/govless.sh" "$_tmp/bootstrap.sh" "$_tmp/install.sh" 2>/dev/null || true

    _prev="${REPO_DIR}.prev.$$"
    rm -rf "$_prev"
    mkdir -p "$(dirname "$REPO_DIR")"
    if [ -e "$REPO_DIR" ] || [ -L "$REPO_DIR" ]; then
        mv "$REPO_DIR" "$_prev"
    fi
    if mv "$_tmp" "$REPO_DIR"; then
        _tmp=""
        rm -rf "$_prev"
        _prev=""
    else
        if [ -e "$_prev" ] || [ -L "$_prev" ]; then
            mv "$_prev" "$REPO_DIR" 2>/dev/null || true
        fi
        _prev=""
        rm -rf "$_tmp"
        _tmp=""
        echo "✗  Не удалось обновить каталог $REPO_DIR."
        exit 1
    fi

    _now=""
    if [ -f "$REPO_DIR/.install-source" ]; then
        while IFS= read -r _vln || [ -n "$_vln" ]; do
            _vln="${_vln%$'\r'}"
            case "$_vln" in branch=*) _now="${_vln#branch=}"; break ;; esac
        done < "$REPO_DIR/.install-source"
        unset _vln
    fi
    if [ "$_now" != "$BRANCH" ]; then
        echo "✗  Не удалось переключить ${REPO_DIR} на ветку «${BRANCH}» (сейчас «${_now:-неизвестно}»)."
        exit 1
    fi
    if [ "$IS_UPDATE" = "1" ]; then
        echo "✓  Обновлено до актуальной ветки ${BRANCH}."
    fi
else
    rm -rf "$_tmp"
    _tmp=""
    if [ "$IS_UPDATE" = "1" ]; then
        if [ "$WAS_BRANCH" != "$BRANCH" ]; then
            echo "✗  Запрошена ветка «${BRANCH}», но репозиторий недоступен,"
            echo "✗  а локальная копия — на ветке «${WAS_BRANCH:-неизвестно}». Ничего не запускаю."
            echo "✗  Задайте корректный GH_TOKEN (или почините сеть) и повторите команду."
            exit 1
        fi
        _lv=""
        if [ -f "$REPO_DIR/lib/common.sh" ]; then
            _lv=$(sed -n 's/^\(GOVLESS_VERSION="[^"]*"\).*/\1/p' "$REPO_DIR/lib/common.sh" 2>/dev/null | awk 'NR==1{print; exit}') || _lv=""
        fi
        echo "⚠  ВНИМАНИЕ: обновиться не удалось (NO update was applied) — запускается ЛОКАЛЬНАЯ копия (${_lv:-версия неизвестна}) ветки «${BRANCH}»."
        echo "⚠  Она может быть УСТАРЕВШЕЙ. Задайте корректный GH_TOKEN или /opt/go-installer/token и запустите команду снова."
    else
        echo "Error: failed to download $REPO_URL (branch $BRANCH)"
        echo "goVLESS pro is private. Set GH_TOKEN env var or /opt/go-installer/token first."
        if [ -e "$REPO_DIR" ]; then
            echo "$REPO_DIR was left as it was. Nothing was started."
        fi
        exit 1
    fi
fi

if [ "${GOVLESS_BOOTSTRAP_ONLY:-0}" = "1" ]; then
    echo "ℹ  Sync only (GOVLESS_BOOTSTRAP_ONLY=1) — installer not started."
    exit 0
fi

cd "$REPO_DIR"
chmod +x govless.sh
unset GIT_CONFIG_COUNT GIT_CONFIG_KEY_0 GIT_CONFIG_VALUE_0 AUTH_B64 GH_TOKEN _gv_has_token
grep -q '_GV_PAUSED_APT_TIMERS' govless.sh 2>/dev/null || _gv_inst_resume_apt
if [ ! -t 0 ] && (exec 3</dev/tty) 2>/dev/null; then
    exec bash ./govless.sh "$@" < /dev/tty
else
    exec bash ./govless.sh "$@"
fi
