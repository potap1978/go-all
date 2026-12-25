#!/usr/bin/env bash
# Focused tests for upfront apt batching, lock detection/waiting, fail-fast GA_DEPS_FAIL_KIND
# propagation (deps/nginx/cert), bootstrap layout-only skip, and qr batch guard.
# Uses fake CLI tools and temp fixtures only; no root, no network, no system changes.
set -euo pipefail
cd "$(dirname "$0")/.."

# Also verify chmod +x test and use bash 5 if available (macOS /bin/bash is 3.2).
if [ -z "${BASH5:-}" ] && [ -x /opt/homebrew/bin/bash ]; then BASH5=/opt/homebrew/bin/bash; fi
BASH="${BASH5:-$BASH}"
if [ "${BASH_VERSINFO[0]:-0}" -lt 4 ]; then exec "$BASH" "$0" "$@"; fi

TMP=$(mktemp -d)
trap 'rm -rf "$TMP"' EXIT
export TMPDIR="$TMP"
export GOAMNEZIA_DRY_RUN=0

pass=0 fail=0
ok()  { pass=$((pass + 1)); printf '  ✓ %s\n' "$1"; }
bad() { fail=$((fail + 1)); printf '  ✗ %s\n' "$1"; [ -n "${2:-}" ] && printf '      %s\n' "$2"; }
check() { if ( eval "$2" ); then ok "$1"; else bad "$1" "${3:-}"; fi; }

BIN="$TMP/bin"
mkdir -p "$BIN"
cat >"$BIN/apt-get" <<'CMD'
#!/usr/bin/env bash
printf '%s\n' "$*" >>"$TMPDIR/apt.calls"
printf '%s\n' "${LC_ALL:-}" >>"$TMPDIR/apt.lc_all"
if [ "${APT_FAIL_IF_QR:-0}" = 1 ] && [ "$1" = install ]; then
    if [[ " $* " == *" qrencode "* ]]; then
        echo "E: Unable to locate package qrencode" >&2
        exit 100
    fi
    printf 'docker nginx certbot\n' >"$TMPDIR/fake_have"
fi
if [ -n "${APT_ERR_ON:-}" ] && [ "$1" = "$APT_ERR_ON" ]; then
    echo "$APT_ERROR" >&2
    exit 100
fi
if [ -n "${APT_ERROR:-}" ] && [ -z "${APT_ERR_ON:-}" ]; then
    echo "$APT_ERROR" >&2
    exit 100
fi
exit 0
CMD
cat >"$BIN/id" <<'CMD'
#!/usr/bin/env bash
echo 0
CMD
chmod +x "$BIN/apt-get" "$BIN/id"

# Minimal fake binaries toggled via FAKE_HAVE (space-separated names).
mk_tool() {
    local name="$1" out="$2"
    cat >"$BIN/$name" <<CMD
#!/usr/bin/env bash
case " \${FAKE_HAVE:-} " in
    *" $name "*) printf '%s\n' "$out"; exit 0 ;;
    *) exit 127 ;;
esac
CMD
    chmod +x "$BIN/$name"
}

export PATH="$BIN:$PATH"

# Source product modules with harmless stubs where needed.
source lib/common.sh
source lib/deps.sh
source lib/docker.sh
source lib/amnezia.sh
source lib/website.sh
source lib/keyinstall.sh

t()  { printf '%s\n' "${1:-}"; }
tf() { printf '%s\n' "${1:-}"; }
# Narrow DEPS_TABLE to the mode-relevant packages so the host's core tools never interfere.
DEPS_TABLE=(
    "core|bash|cmd:bash|bash|crit|deps_why_bash"
    "docker|docker|cmd:docker|docker.io|crit|deps_why_docker"
    "qr|qrencode|cmd:qrencode|qrencode|opt|deps_why_qrencode"
    "web|nginx|cmd:nginx|nginx|crit|deps_why_nginx"
    "tls|certbot|cmd:certbot|certbot|crit|deps_why_certbot"
)

# Override command lookup for the simulated missing/present binaries.
_deps_check_cmd() {
    local cmd="${1:-}"
    case "$cmd" in
        bash) return 0 ;;
        docker|qrencode|nginx|certbot)
            local _fh="${FAKE_HAVE:-}"
            [ -f "$TMPDIR/fake_have" ] && _fh="$_fh $(cat "$TMPDIR/fake_have")"
            case " $_fh " in
                *" $cmd "*) return 0 ;;
                *) return 1 ;;
            esac ;;
        *) return 0 ;;
    esac
}
# Make command -v reflect FAKE_HAVE for docker/nginx/certbot/qrencode and omit fuser unless requested.
_orig_command_v() { builtin command "$@"; }
command() {
    if [ "${1:-}" = "-v" ]; then
        case "${2:-}" in
            docker|qrencode|nginx|certbot)
                local _fh="${FAKE_HAVE:-}"
                [ -f "$TMPDIR/fake_have" ] && _fh="$_fh $(cat "$TMPDIR/fake_have")"
                case " $_fh " in
                    *" ${2} "*) printf '%s\n' "$BIN/${2}"; return 0 ;;
                    *) return 1 ;;
                esac ;;
            fuser)
                [ "${FAKE_FUSER:-0}" = 1 ] && { printf '%s\n' "$BIN/fuser"; return 0; }
                return 1 ;;
            pgrep)
                [ "${FAKE_PGREP:-0}" = 1 ] && { printf '%s\n' "$BIN/pgrep"; return 0; }
                return 1 ;;
        esac
    fi
    builtin command "$@"
}
cat >"$BIN/docker" <<'CMD'
#!/usr/bin/env bash
printf '%s version 27.0.0\n' "${FAKE_RUNTIME:-Docker}"
CMD
chmod +x "$BIN/docker"
cat >"$BIN/fuser" <<'CMD'
#!/usr/bin/env bash
printf 'fuser %s\n' "$*" >>"$TMPDIR/fuser.calls"
[ "${FAKE_FUSER_BUSY:-0}" = 1 ]
CMD
chmod +x "$BIN/fuser"
cat >"$BIN/pgrep" <<'CMD'
#!/usr/bin/env bash
printf '%s\n' "$*" >>"$TMPDIR/pgrep.calls"
if [ -n "${FAKE_PGREP_CMD:-}" ]; then
    if [ "$1" = "-f" ] && printf '%s\n' "$FAKE_PGREP_CMD" | grep -Eq -- "$2"; then
        exit 0
    fi
fi
exit 1
CMD
chmod +x "$BIN/pgrep"

# Stub apt_lock_wait inside _gk_deps tests; we test real apt_lock_wait separately below.
apt_lock_wait() { return "${FAKE_LOCK_RC:-0}"; }

reset_calls() {
    rm -f "$TMPDIR/apt.calls" "$TMPDIR/apt.lc_all" "$TMPDIR/fake_have" "$TMPDIR/fuser.calls" "$TMPDIR/pgrep.calls"
    GA_DEPS_FAIL_KIND=""
    GA_ERR_CODE=""
    GK_STEP=""
}

printf '\n── 1. Upfront single apt batch (_gk_deps)\n'
reset_calls
FAKE_HAVE="" GK_MODE=pro _gk_deps >/dev/null 2>&1 || true
check "pro mode: 1 update + 1 install with docker.io qrencode nginx certbot" \
    '[ "$(wc -l <"$TMPDIR/apt.calls" | tr -d " ")" = 2 ] &&
     head -n 1 "$TMPDIR/apt.calls" | grep -q "^update " &&
     tail -n 1 "$TMPDIR/apt.calls" | grep -q "^install --no-remove " &&
     tail -n 1 "$TMPDIR/apt.calls" | grep -q " docker.io qrencode nginx certbot$"' \
    "$(cat "$TMPDIR/apt.calls" 2>/dev/null)"

reset_calls
FAKE_HAVE="" GK_MODE=lite_site _gk_deps >/dev/null 2>&1 || true
check "lite_site mode: 1 update + 1 install with docker.io qrencode nginx certbot" \
    '[ "$(wc -l <"$TMPDIR/apt.calls" | tr -d " ")" = 2 ] &&
     tail -n 1 "$TMPDIR/apt.calls" | grep -q " docker.io qrencode nginx certbot$"' \
    "$(cat "$TMPDIR/apt.calls" 2>/dev/null)"

reset_calls
FAKE_HAVE="" GK_MODE=lite _gk_deps >/dev/null 2>&1 || true
check "lite mode: 1 update + 1 install with docker.io qrencode only" \
    '[ "$(wc -l <"$TMPDIR/apt.calls" | tr -d " ")" = 2 ] &&
     tail -n 1 "$TMPDIR/apt.calls" | grep -q " docker.io qrencode$"' \
    "$(cat "$TMPDIR/apt.calls" 2>/dev/null)"

reset_calls
FAKE_HAVE="docker nginx" GK_MODE=pro _gk_deps >/dev/null 2>&1 || true
check "already-present docker and nginx are skipped" \
    '[ "$(wc -l <"$TMPDIR/apt.calls" | tr -d " ")" = 2 ] &&
     tail -n 1 "$TMPDIR/apt.calls" | grep -q " qrencode certbot$"' \
    "$(cat "$TMPDIR/apt.calls" 2>/dev/null)"

reset_calls
FAKE_HAVE="docker qrencode nginx certbot" GK_MODE=pro _gk_deps >/dev/null 2>&1
check "all present: 0 apt-get calls" '[ ! -e "$TMPDIR/apt.calls" ]'

reset_calls
FAKE_HAVE="docker" FAKE_RUNTIME=podman GK_MODE=lite _gk_deps >/dev/null 2>&1 || true
check "podman detected: docker excluded from upfront batch" \
    '[ "$(wc -l <"$TMPDIR/apt.calls" | tr -d " ")" = 2 ] &&
     tail -n 1 "$TMPDIR/apt.calls" | grep -q " qrencode$"' \
    "$(cat "$TMPDIR/apt.calls" 2>/dev/null)"

reset_calls
GA_KEY_DEPS_BATCHED=1 FAKE_HAVE="" ga_amn_ensure_qr_dep
check "ga_amn_ensure_qr_dep skips apt when GA_KEY_DEPS_BATCHED=1" '[ ! -e "$TMPDIR/apt.calls" ]'

reset_calls
FAKE_HAVE="" APT_FAIL_IF_QR=1 GK_MODE=pro _gk_deps >"$TMPDIR/qr.out" 2>"$TMPDIR/qr.err" || qr_rc=$?
qr_rc=${qr_rc:-0}
check "missing optional qrencode retries once without qr and succeeds" \
    '[ "$qr_rc" = 0 ] && [ "$GK_STEP" = deps ] &&
     [ "$(wc -l <"$TMPDIR/apt.calls" | tr -d " ")" = 4 ] &&
     tail -n 1 "$TMPDIR/apt.calls" | grep -q " docker.io nginx certbot$" &&
     ! tail -n 1 "$TMPDIR/apt.calls" | grep -q "qrencode"' \
    "rc=$qr_rc step=$GK_STEP calls=$(cat "$TMPDIR/apt.calls" 2>/dev/null)"

reset_calls
FAKE_HAVE="" APT_ERR_ON=update APT_ERROR="E: Unable to acquire the dpkg frontend lock PRIVATE" \
    LC_ALL=ru_RU.UTF-8 GK_MODE=pro _gk_deps >"$TMPDIR/lc.out" 2>"$TMPDIR/lc.err" || true
check "deps_install_missing forces LC_ALL=C on apt-get and hides secret from stdout" \
    '[ "$GK_STEP" = deps:lock ] && grep -qx "C" "$TMPDIR/apt.lc_all" && ! grep -q "PRIVATE" "$TMPDIR/lc.out"' \
    "step=$GK_STEP lc=$(cat "$TMPDIR/apt.lc_all" 2>/dev/null) out=$(cat "$TMPDIR/lc.out" 2>/dev/null)"

# Leading-zero lock wait values must not trigger bash octal arithmetic errors.
rm -f "$TMPDIR/apt.calls" "$TMPDIR/apt.lc_all" "$TMPDIR/fake_have"
GA_DEPS_FAIL_KIND=space FAKE_HAVE="docker qrencode nginx certbot" deps_install_missing --yes core docker qr web tls >/dev/null 2>&1
check "deps_install_missing clears stale GA_DEPS_FAIL_KIND even when nothing to install" \
    '[ -z "$GA_DEPS_FAIL_KIND" ]' "got=$GA_DEPS_FAIL_KIND"

rm -f "$TMPDIR/apt.calls" "$TMPDIR/apt.lc_all" "$TMPDIR/fake_have"
oct_rc=0
FAKE_HAVE="" GA_APT_LOCK_WAIT=008 FAKE_LOCK_RC=1 deps_install_missing --yes core docker >"$TMPDIR/oct.out" 2>"$TMPDIR/oct.err" || oct_rc=$?
check "GA_APT_LOCK_WAIT=008 does not trigger octal arithmetic error" \
    '[ "$oct_rc" = 1 ] && [ "$GA_DEPS_FAIL_KIND" = lock ] && ! grep -qi "value too great for base" "$TMPDIR/oct.err"' \
    "rc=$oct_rc kind=$GA_DEPS_FAIL_KIND err=$(cat "$TMPDIR/oct.err" 2>/dev/null)"

printf '\n── 2. Fail-fast lock/space/dns diagnostics (deps, nginx, cert)\n'
reset_calls
if FAKE_HAVE="" FAKE_LOCK_RC=1 GK_MODE=pro _gk_deps >/dev/null 2>&1; then
    bad "deps:lock unexpectedly succeeded"
else
    check "deps:lock fails fast with 0 apt-get calls" \
        '[ "$GK_STEP" = deps:lock ] && [ ! -e "$TMPDIR/apt.calls" ]' \
        "step=$GK_STEP calls=$(cat "$TMPDIR/apt.calls" 2>/dev/null)"
fi

reset_calls
if FAKE_HAVE="" APT_ERR_ON=update APT_ERROR="E: Unable to acquire the dpkg frontend lock (/var/lib/dpkg/lock-frontend)" GK_MODE=pro _gk_deps >/dev/null 2>&1; then
    bad "deps:lock on update unexpectedly succeeded"
else
    check "deps:lock on apt-get update skips install" \
        '[ "$GK_STEP" = deps:lock ] && [ "$(wc -l <"$TMPDIR/apt.calls" | tr -d " ")" = 1 ]' \
        "step=$GK_STEP calls=$(cat "$TMPDIR/apt.calls" 2>/dev/null)"
fi

reset_calls
if FAKE_HAVE="" APT_ERR_ON=install APT_ERROR="E: No space left on device" GK_MODE=pro _gk_deps >/dev/null 2>&1; then
    bad "deps:space unexpectedly succeeded"
else
    check "deps:space on first install skips retry" \
        '[ "$GK_STEP" = deps:space ] && [ "$(wc -l <"$TMPDIR/apt.calls" | tr -d " ")" = 2 ]' \
        "step=$GK_STEP calls=$(cat "$TMPDIR/apt.calls" 2>/dev/null)"
fi

reset_calls
if FAKE_HAVE="" APT_ERROR="E: Temporary failure resolving 'deb.debian.org'" GK_MODE=pro _gk_deps >/dev/null 2>&1; then
    bad "deps:dns unexpectedly succeeded"
else
    check "deps:dns propagated from _gk_deps" '[ "$GK_STEP" = deps:dns ]' "step=$GK_STEP"
fi

reset_calls
if FAKE_HAVE="" APT_ERROR="E: Unable to locate package certbot" GK_MODE=pro _gk_deps >/dev/null 2>&1; then
    bad "deps:package unexpectedly succeeded"
else
    check "deps:package propagated from _gk_deps" '[ "$GK_STEP" = deps:package ]' "step=$GK_STEP"
fi

reset_calls
FAKE_HAVE="" APT_ERROR="E: Unable to acquire the dpkg frontend lock (/var/lib/dpkg/lock-frontend)" \
    GA_APT_LOCK_WAIT=120 GK_MODE=pro _gk_deps >/dev/null 2>&1 || true
check "DPkg::Lock::Timeout is bounded to <= 30s" \
    'grep -q "DPkg::Lock::Timeout=30" "$TMPDIR/apt.calls" && ! grep -q "DPkg::Lock::Timeout=120" "$TMPDIR/apt.calls"' \
    "$(cat "$TMPDIR/apt.calls" 2>/dev/null)"

# _gk_cert mapping for nginx_install_failed and certbot_install_failed
cert_case() {
    local err_code="$1" fail_kind="$2" want="$3"
    reset_calls
    GK_DOMAIN=vpn.example.com
    GK_MODE=pro
    website_enable_pro() {
        GA_ERR_CODE="$err_code"
        GA_DEPS_FAIL_KIND="$fail_kind"
        return 1
    }
    if _gk_cert >/dev/null 2>&1; then
        bad "$want unexpectedly succeeded"
        return
    fi
    check "_gk_cert maps $err_code+$fail_kind -> $want" '[ "$GK_STEP" = "'"$want"'" ]' "got=$GK_STEP"
}
cert_case nginx_install_failed lock nginx:lock
cert_case nginx_install_failed dns nginx:dns
cert_case nginx_install_failed space nginx:space
cert_case nginx_install_failed "" nginx:package
cert_case certbot_install_failed lock cert:lock
cert_case certbot_install_failed dns cert:dns
cert_case certbot_install_failed space cert:space
cert_case certbot_install_failed "" cert:package
cert_case certbot_failed "" cert

# website_ensure_nginx and website_ensure_certbot skip apt when already installed.
reset_calls
FAKE_HAVE="nginx certbot"
GOAMNEZIA_NGINX_DIR="$TMP/nginx"
mkdir -p "$GOAMNEZIA_NGINX_DIR"
systemctl() { return 0; }
website_ensure_nginx >/dev/null 2>&1 && website_ensure_certbot >/dev/null 2>&1
check "website_ensure_nginx and website_ensure_certbot skip apt when binaries present" \
    '[ ! -e "$TMPDIR/apt.calls" ]' \
    "$(cat "$TMPDIR/apt.calls" 2>/dev/null)"

printf '\n── 3. apt_lock_busy / apt_lock_wait hardening\n'
# Test the exact /proc/locks python matcher extracted from lib/common.sh against temp files.
LOCK_FILE_SIM="$TMP/lock-frontend"
: >"$LOCK_FILE_SIM"
OTHER_FILE="$TMP/other"
: >"$OTHER_FILE"
PY_MATCH=$(sed -n '/^apt_lock_busy()/,/^}/p' lib/common.sh | sed -n "/<<'PY'/,/^PY$/p" | sed '1d;$d')
python3 -I - "$LOCK_FILE_SIM" "$OTHER_FILE" "$TMP/proc_locks" "$PY_MATCH" <<'PYTEST'
import os, subprocess, sys
lf, other, plocks, code = sys.argv[1:]
st = os.stat(lf)
ost = os.stat(other)
def run(lines):
    open(plocks, "w").write("\n".join(lines) + "\n")
    return subprocess.run([sys.executable, "-I", "-c", code, plocks, lf, "/nonexistent/lock"],
                          capture_output=True).returncode
held_posix = f"1: POSIX  ADVISORY  WRITE 1234 {os.major(st.st_dev):02x}:{os.minor(st.st_dev):02x}:{st.st_ino} 0 EOF"
held_flock = f"2: FLOCK  ADVISORY  WRITE 1235 {os.major(st.st_dev):02x}:{os.minor(st.st_dev):02x}:{st.st_ino} 0 EOF"
held_ofd   = f"3: OFD    ADVISORY  WRITE 1236 {os.major(st.st_dev):02x}:{os.minor(st.st_dev):02x}:{st.st_ino} 0 EOF"
waiter     = f"4: -> POSIX  ADVISORY  WRITE 1237 {os.major(st.st_dev):02x}:{os.minor(st.st_dev):02x}:{st.st_ino} 0 EOF"
unrelated  = f"5: POSIX  ADVISORY  WRITE 1238 {os.major(ost.st_dev):02x}:{os.minor(ost.st_dev):02x}:{ost.st_ino} 0 EOF"
assert run([held_posix]) == 0, "POSIX lock must match"
assert run([held_flock]) == 0, "FLOCK lock must match"
assert run([held_ofd]) == 0, "OFD lock must match"
assert run([waiter]) == 1, "waiter line (->) must be ignored"
assert run([unrelated]) == 1, "unrelated inode must not match"
assert run([]) == 1, "empty /proc/locks must not match"
PYTEST
check "/proc/locks matcher detects POSIX/FLOCK/OFD and ignores waiters/unrelated inodes" true

# Verify unattended-upgrade regex matches Ubuntu 24.04 python3 cmdline and excludes shutdown daemon.
check "apt_lock_busy matches /usr/bin/python3 /usr/bin/unattended-upgrade" \
    'FAKE_FUSER=0 FAKE_PGREP=1 FAKE_PGREP_CMD="/usr/bin/python3 /usr/bin/unattended-upgrade" apt_lock_busy'
check "apt_lock_busy ignores unattended-upgrade-shutdown daemon" \
    '! (FAKE_FUSER=0 FAKE_PGREP=1 FAKE_PGREP_CMD="/usr/bin/python3 /usr/share/unattended-upgrades/unattended-upgrade-shutdown --wait-for-signal" apt_lock_busy)'
check "apt_lock_busy matches /bin/sh /usr/lib/apt/apt.systemd.daily install" \
    'FAKE_FUSER=0 FAKE_PGREP=1 FAKE_PGREP_CMD="/bin/sh /usr/lib/apt/apt.systemd.daily install" apt_lock_busy'
# On macOS /proc/locks does not exist, exercising the fuser fallback.
if [ ! -r /proc/locks ]; then
    check "apt_lock_busy falls back to fuser when /proc/locks absent" \
        'FAKE_FUSER=1 FAKE_FUSER_BUSY=1 FAKE_PGREP=0 apt_lock_busy'
fi

# Real apt_lock_wait timeout with mocked sleep (must terminate cleanly without hanging).
unset -f apt_lock_wait
source lib/common.sh
sleep() { :; }
apt_lock_busy() { return 0; }
GA_LAST_ERROR_CODE=""
check "apt_lock_wait(0) fails immediately with apt_locked" \
    '! apt_lock_wait 0 >/dev/null 2>&1 && [ "$GA_LAST_ERROR_CODE" = apt_locked ]'
GA_LAST_ERROR_CODE=""
check "apt_lock_wait(6) terminates deterministically with apt_locked" \
    '! apt_lock_wait 6 >/dev/null 2>&1 && [ "$GA_LAST_ERROR_CODE" = apt_locked ]'
GA_LAST_ERROR_CODE=""
check "apt_lock_wait(08) does not trigger octal arithmetic error" \
    '! apt_lock_wait 08 >"$TMPDIR/lw08.out" 2>"$TMPDIR/lw08.err" && [ "$GA_LAST_ERROR_CODE" = apt_locked ] && ! grep -qi "value too great for base" "$TMPDIR/lw08.err"' \
    "err=$(cat "$TMPDIR/lw08.err" 2>/dev/null)"

printf '\n── 4. bootstrap.sh GOAMNEZIA_BS_LAYOUT_ONLY=1 skips apt\n'
BS_TREE="$TMP/bs-tree"
BS_DEST="$TMP/bs-dest"
mkdir -p "$BS_TREE"
while read -r _ rel; do
    [ -n "$rel" ] || continue
    mkdir -p "$BS_TREE/$(dirname "$rel")"
    cp -p "$rel" "$BS_TREE/$rel"
done <gopack.sha256
cp -p bootstrap.sh "$BS_TREE/bootstrap.sh"
cp -p gopack.sha256 "$BS_TREE/gopack.sha256"
BS_BIN="$TMP/bs-bin"
mkdir -p "$BS_BIN"
printf '#!/bin/sh\necho "apt-get $*" >>"%s/bs-apt.calls"\nexit 1\n' "$TMP" >"$BS_BIN/apt-get"
printf '#!/bin/sh\necho 0\n' >"$BS_BIN/id"
# Stub ln so bootstrap.sh never touches /usr/local/bin.
cat >"$BS_BIN/ln" <<CMD
#!/bin/sh
echo "ln \$*" >>"$TMP/bs-ln.calls"
exit 0
CMD
# Populate a minimal PATH without curl, jq, or tar to prove the bootstrap loop skips apt-get.
for tool in dirname basename mkdir cp rm mv cat chmod sed grep awk head tail tr cut wc sort stat readlink mktemp python3 find; do
    tpath=$(builtin command -v "$tool" 2>/dev/null || true)
    [ -n "$tpath" ] && ln -sf "$tpath" "$BS_BIN/$tool"
done
chmod +x "$BS_BIN/apt-get" "$BS_BIN/id" "$BS_BIN/ln"
rm -f "$TMP/bs-apt.calls" "$TMP/bs-ln.calls"
env -i HOME="$TMP" TMPDIR="$TMP" PATH="$BS_BIN" GOAMNEZIA_DIR="$BS_DEST" GOAMNEZIA_LOCAL_TREE="$BS_TREE" \
    GOAMNEZIA_BS_LAYOUT_ONLY=1 GOAMNEZIA_DRY_RUN=0 GOAMNEZIA_BRANCH=main GOAMNEZIA_LANG=en \
    "$BASH" "$BS_TREE/bootstrap.sh" >"$TMP/bs.out" 2>"$TMP/bs.err"
bs_rc=$?
check "bootstrap.sh layout-only (without curl/jq/tar) exits 0 and never calls apt-get" \
    '[ "$bs_rc" = 0 ] && [ ! -e "$TMP/bs-apt.calls" ] && [ -f "$BS_DEST/install.sh" ]' \
    "rc=$bs_rc calls=$(cat "$TMP/bs-apt.calls" 2>/dev/null) err=$(tail -n 5 "$TMP/bs.err" 2>/dev/null)"

printf '\n── 5. Interrupted key-install (awg3 running, installed:false, state:installing) -> key-rollback\n'
run_live_rollback_case() {
    local label="$1" profiles_json="$2"
    local rb="$TMP/rb-$label" dlog="$TMP/docker-$label.log"
    mkdir -p "$rb/goamnezia/lib" "$rb/bin" "$rb/build/amnezia-awg3" "$rb/work" "$rb/ports" "$rb/state"
    : >"$rb/goamnezia/install.sh"
    : >"$rb/goamnezia/lib/common.sh"
    ln -s "$rb/goamnezia/install.sh" "$rb/bin/goamnezia"
    printf '{"installed":false,"mode":"lite","profiles":%s}\n' "$profiles_json" >"$rb/goamnezia/config.json"
    printf '{"iid":"7f3a9c21d4e85b60","state":"installing","profiles":["awg3"],"net_before":false,"builds_before":[]}\n' \
        >"$rb/goamnezia/.key-install.json"
    : >"$rb/goamnezia/.key-install.pkgs"
    printf '{"contract":1,"id":"goamnezia","iid":"7f3a9c21d4e85b60"}\n' >"$rb/work/task.json"
    printf '1\n' >"$rb/docker.c_up"
    printf '1\n' >"$rb/docker.n_up"
    rm -f "$dlog"
    local rc=0
    (
        set +e
        GOAMNEZIA_DRY_RUN=0
        GOAMNEZIA_DIR="$rb/goamnezia"
        CONFIG_FILE="$rb/goamnezia/config.json"
        USERS_FILE="$rb/goamnezia/users.json"
        STATE_DIR="$rb/state"
        BOT_DIR="$rb/bot"
        ADMIN_DIR="$rb/admin"
        MCP_DIR="$rb/mcp"
        GK_W="$rb/work"
        GK_ACT=rollback
        GK_PY=python3
        LIB_DIR="$PWD/lib"
        GA_DOCKER_NET="amnezia-dns-net"
        _cfg() { jq -r "${1} // empty" "$CONFIG_FILE" 2>/dev/null; }
        _gk_bindir() { printf '%s' "$rb/bin"; }
        _gk_portsdir() { printf '%s' "$rb/ports"; }
        _gk_build_root() { printf '%s' "$rb/build"; }
        _gk_journald_dir() { return 1; }
        _gk_py() {
            case "$1 $2" in
                "marker get")
                    case "$3" in
                        profiles) printf 'awg3\n' ;;
                        net_before) printf '0\n' ;;
                        builds_before) : ;;
                        mode) printf 'lite\n' ;;
                        *) return 1 ;;
                    esac ;;
                "registry remove") return 0 ;;
                *) return 1 ;;
            esac
        }
        # Refuse any system path mutations in this unit test subshell.
        rm() {
            local a
            for a in "$@"; do
                case "$a" in
                    -*) ;;
                    "$TMP"/*|"$TMP") ;;
                    /etc/*|/var/*|/run/*|/opt/*) return 0 ;;
                esac
            done
            builtin command rm "$@"
        }
        rmdir() {
            local a
            for a in "$@"; do
                case "$a" in
                    "$TMP"/*|"$TMP") ;;
                    /etc/*|/var/*|/run/*|/opt/*) return 0 ;;
                esac
            done
            builtin command rmdir "$@"
        }
        systemctl() { return 0; }
        iptables() { return 0; }
        # Stateful fake docker CLI matching real container inspect / stop / rm -fv / network inspect / network rm.
        docker() {
            printf '%s\n' "$*" >>"$dlog"
            case "$1 ${2:-}" in
                "inspect "*|"container inspect")
                    if [ -f "$rb/docker.c_up" ]; then
                        case "$*" in
                            *"State.Status"*) printf 'running\n' ;;
                            *) printf 'cid123\n' ;;
                        esac
                        return 0
                    fi
                    echo "Error: No such container: ${*: -1}" >&2; return 1 ;;
                "stop "*)
                    return 0 ;;
                "rm "*)
                    rm -f "$rb/docker.c_up"; return 0 ;;
                "network inspect")
                    [ -f "$rb/docker.n_up" ] || return 1
                    if [ "${3:-}" = "-f" ]; then
                        if [ -f "$rb/docker.c_up" ]; then printf '1\n'; else printf '0\n'; fi
                    fi
                    return 0 ;;
                "network rm")
                    rm -f "$rb/docker.n_up"; return 0 ;;
                "image prune")
                    return 0 ;;
                *) return 0 ;;
            esac
        }
        ga_docker() { docker "$@"; }
        # Force live docker path even on macOS where docker is absent.
        command() {
            if [ "${1:-}" = "-v" ] && [ "${2:-}" = "docker" ]; then printf '/usr/bin/docker\n'; return 0; fi
            builtin command "$@"
        }
        ga_dry() { return 1; }
        docker_api_pin() { :; }
        docker_netdeps_list() { :; }
        docker_netdeps_remember() { :; }
        # Ensure rm inside _amnezia_profile_remove_locked skips /opt/amnezia too (handled by rm wrapper above).
        _gk_remove_all
    ) || rc=$?
    check "$label: _gk_remove_all succeeds, removes awg3 container, network, /opt/goamnezia, symlink" \
        '[ "$rc" = 0 ] && [ ! -f "$rb/docker.c_up" ] && [ ! -f "$rb/docker.n_up" ] &&
         grep -q "^stop amnezia-awg3$" "$dlog" && grep -q "^rm -fv amnezia-awg3$" "$dlog" &&
         grep -q "^network rm amnezia-dns-net$" "$dlog" &&
         [ ! -e "$rb/goamnezia" ] && [ ! -L "$rb/bin/goamnezia" ] && [ ! -e "$rb/build/amnezia-awg3" ]' \
        "rc=$rc log=$(cat "$dlog" 2>/dev/null | tr '\n' '|') left=$(cat "$rb/work/remove_left" 2>/dev/null)"
}
run_live_rollback_case "with_installed_at" '{"awg3":{"installed_at":"2026-12-24T11:30:00Z","port":443,"container":"amnezia-awg3"}}'
run_live_rollback_case "without_installed_at" '{}'

printf '\nTotal: %d ✓, %d ✗\n' "$pass" "$fail"
[ "$fail" = 0 ]
