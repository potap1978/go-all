#!/usr/bin/env bash
# bootstrap_branch_switch_test.sh — drive the REAL bootstrap.sh (and install.sh)
# through SHA-pinned tarball installation, branch switching, .install-source
# metadata, legacy .git takeover, foreign govless-lite-version replacement,
# HTTP 404 missing-branch refusal, and offline same-branch vs cross-branch
# behavior against a local Python HTTP tarball/API mock server.
#
# No network, no VPS, no git required, works both as root and as a regular user.
set -uo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

G='\033[0;32m'; R='\033[0;31m'; Y='\033[1;33m'; D='\033[2m'; N='\033[0m'
FAILED=0
PASSED=0
ok(){   printf "  ${G}PASS${N} %s\n" "$1"; PASSED=$((PASSED + 1)); }
bad(){  printf "  ${R}FAIL${N} %s\n" "$1"; FAILED=$((FAILED + 1)); }
info(){ printf "  ${D}%s${N}\n" "$1"; }
hdr(){  printf "\n  ${Y}── %s${N}\n" "$1"; }

command -v python3 >/dev/null 2>&1 || { echo "  python3 is required"; exit 2; }
command -v curl >/dev/null 2>&1 || { echo "  curl is required"; exit 2; }
command -v tar >/dev/null 2>&1 || { echo "  tar is required"; exit 2; }

W="$(mktemp -d)"
SRV_PID=""
cleanup() {
    [ -n "$SRV_PID" ] && kill "$SRV_PID" 2>/dev/null || true
    [ -n "$SRV_PID" ] && wait "$SRV_PID" 2>/dev/null || true
    rm -rf "$W" 2>/dev/null || true
}
trap cleanup EXIT

# Allow driving bootstrap.sh without real root by shimming `id -u` in $W/bin
mkdir -p "$W/bin"
if [ "$(id -u)" != "0" ]; then
    cat > "$W/bin/id" <<'EOF'
#!/bin/bash
if [ "${1:-}" = "-u" ]; then
    echo 0
    exit 0
fi
exec /usr/bin/id "$@"
EOF
    chmod +x "$W/bin/id"
fi
TEST_PATH="$W/bin:$PATH"

SHA_MAIN="1111111111111111111111111111111111111111"
SHA_TEST="2222222222222222222222222222222222222222"
EXPECTED_TOK="ghp_unitTestSecretToken987654321"
INSTALL="$W/installer"
TAR_DIR="$W/tarballs"
REQ_LOG="$W/requests.log"
MODE_FILE="$W/server_mode"
PORT_FILE="$W/server_port"
mkdir -p "$TAR_DIR"
printf 'normal\n' > "$MODE_FILE"
: > "$REQ_LOG"

# Build realistic GitHub-shaped tarballs (top-level dir potap1978-go-all-<sha7>/)
mk_tarball() { # $1=ref_key $2=top_dir $3=version
    local key="$1" top="$2" ver="$3" stage=""
    stage="$W/stage_$key"
    rm -rf "$stage"
    mkdir -p "$stage/$top/lib"
    printf 'GOVLESS_VERSION="%s"\n' "$ver" > "$stage/$top/lib/common.sh"
    cat > "$stage/$top/govless.sh" <<'STUB'
#!/bin/bash
# _GV_PAUSED_APT_TIMERS aware stub
. lib/common.sh
printf 'RAN version=%s gh_token=%s git_cfg=%s\n' "$GOVLESS_VERSION" "${GH_TOKEN:-<unset>}" "${GIT_CONFIG_COUNT:-<unset>}"
STUB
    chmod +x "$stage/$top/govless.sh"
    tar -czf "$TAR_DIR/${key}.tar.gz" -C "$stage" "$top"
    rm -rf "$stage"
}

mk_tarball "$SHA_MAIN" "potap1978-go-all-1111111" "1.5.6"
mk_tarball "$SHA_TEST" "potap1978-go-all-2222222" "1.5.7"
cp "$TAR_DIR/${SHA_MAIN}.tar.gz" "$TAR_DIR/main.tar.gz"
cp "$TAR_DIR/${SHA_TEST}.tar.gz" "$TAR_DIR/test.tar.gz"

# Start local Python HTTP mock server emulating api.github.com
python3 - "$TAR_DIR" "$REQ_LOG" "$MODE_FILE" "$PORT_FILE" "$EXPECTED_TOK" "$SHA_MAIN" "$SHA_TEST" <<'PYEOF' &
import http.server
import os
import socketserver
import sys

tar_dir, req_log, mode_file, port_file, exp_tok, sha_main, sha_test = sys.argv[1:8]
BRANCH_SHAS = {"main": sha_main, "test": sha_test}

class Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass

    def do_GET(self):
        auth = self.headers.get("Authorization", "")
        accept = self.headers.get("Accept", "")
        mode = open(mode_file, encoding="utf-8").read().strip()
        with open(req_log, "a", encoding="utf-8") as lf:
            lf.write(f"{self.path}|auth={1 if auth == f'Bearer {exp_tok}' else 0}|accept={accept}\n")

        if auth != f"Bearer {exp_tok}":
            self.send_response(401)
            self.end_headers()
            self.wfile.write(b'{"message":"Bad credentials"}')
            return

        if self.path == "/repos/potap1978/go-all":
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b'{"full_name":"potap1978/go-all","private":true}')
            return

        prefix_c = "/repos/potap1978/go-all/commits/"
        if self.path.startswith(prefix_c):
            ref = self.path[len(prefix_c):]
            if mode == "sha_502":
                self.send_response(502)
                self.end_headers()
                self.wfile.write(b"Bad Gateway")
                return
            if ref in BRANCH_SHAS:
                self.send_response(200)
                self.end_headers()
                self.wfile.write(BRANCH_SHAS[ref].encode("ascii"))
            else:
                self.send_response(404)
                self.end_headers()
                self.wfile.write(b'{"message":"No commit found for ref"}')
            return

        prefix_t = "/repos/potap1978/go-all/tarball/"
        if self.path.startswith(prefix_t):
            ref = self.path[len(prefix_t):]
            tf = os.path.join(tar_dir, f"{ref}.tar.gz")
            if os.path.isfile(tf):
                data = open(tf, "rb").read()
                self.send_response(200)
                self.send_header("Content-Type", "application/gzip")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
            else:
                self.send_response(404)
                self.end_headers()
                self.wfile.write(b'{"message":"Not Found"}')
            return

        self.send_response(404)
        self.end_headers()

class ReusableTCPServer(socketserver.TCPServer):
    allow_reuse_address = True

with ReusableTCPServer(("127.0.0.1", 0), Handler) as httpd:
    port = httpd.server_address[1]
    with open(port_file, "w", encoding="utf-8") as pf:
        pf.write(str(port))
    httpd.serve_forever()
PYEOF
SRV_PID=$!

for _i in $(seq 1 50); do
    [ -s "$PORT_FILE" ] && break
    sleep 0.05
done
[ -s "$PORT_FILE" ] || { echo "  failed to start mock HTTP server"; exit 2; }
PORT="$(cat "$PORT_FILE")"
GOOD_API="http://127.0.0.1:${PORT}"
# Reserve an unbound port for deterministic ECONNREFUSED offline tests
DEAD_PORT="$(python3 -c 'import socket; s=socket.socket(); s.bind(("127.0.0.1",0)); p=s.getsockname()[1]; s.close(); print(p)')"
DEAD_API="http://127.0.0.1:${DEAD_PORT}"

OUT=""; RC=0
boot() { # $1=branch $2=api_base [$3=token_override]
    local tok="${3-$EXPECTED_TOK}"
    OUT="$(env PATH="$TEST_PATH" \
        GH_TOKEN="$tok" \
        GOVLESS_INSTALL_DIR="$INSTALL" \
        GOVLESS_API_BASE="$2" \
        GOVLESS_BRANCH="$1" \
        GOVLESS_NO_PAUSE_APT=1 \
        GOVLESS_NO_STOP_UNATTENDED=1 \
        bash "$ROOT_DIR/bootstrap.sh" </dev/null 2>&1)"
    RC=$?
}

src_val() { # $1=key [$2=dir]
    local d="${2:-$INSTALL}"
    [ -f "$d/.install-source" ] || { echo '?'; return; }
    sed -n "s/^$1=//p" "$d/.install-source" | awk 'NR==1{print; exit}'
}
gopack_ref() {
    local d="${1:-$INSTALL}"
    [ -f "$d/.gopack-ref" ] || { echo '?'; return; }
    awk 'NR==1{sub(/\r$/,""); print; exit}' "$d/.gopack-ref"
}
says() { grep -qF "$1" <<<"$OUT"; }
no_leftovers() {
    ! ls -d "${INSTALL}".new.* "${INSTALL}".prev.* >/dev/null 2>&1
}

echo ""
echo "  bootstrap & install SHA-pinned tarball loader test"
echo "  mock API: $GOOD_API (dead: $DEAD_API)"
echo "  sandbox:  $W"

# ── 1. Fresh SHA-pinned tarball install on main ─────────────────────────────
hdr "1. Fresh SHA-pinned tarball install (GOVLESS_BRANCH=main)"
: > "$REQ_LOG"
boot main "$GOOD_API"
[ "$RC" = "0" ] && ok "exit code 0" || bad "exit code $RC ($OUT)"
says "RAN version=1.5.6 gh_token=<unset> git_cfg=<unset>" \
    && ok "ran govless.sh 1.5.6 with GH_TOKEN scrubbed from child env" \
    || bad "unexpected govless.sh output: $OUT"
[ "$(src_val branch)" = "main" ] && ok ".install-source branch=main" || bad ".install-source branch=$(src_val branch)"
[ "$(src_val sha)" = "$SHA_MAIN" ] && ok ".install-source sha=$SHA_MAIN" || bad ".install-source sha=$(src_val sha)"
[ "$(src_val repo)" = "potap1978/go-all" ] && ok ".install-source repo=potap1978/go-all" || bad ".install-source repo=$(src_val repo)"
[ "$(gopack_ref)" = "main" ] && ok ".gopack-ref is main" || bad ".gopack-ref=$(gopack_ref)"
grep -qF "/repos/potap1978/go-all/commits/main|auth=1|accept=application/vnd.github.sha" "$REQ_LOG" \
    && ok "queried commits API with Accept: application/vnd.github.sha and Bearer auth via --config" \
    || bad "missing expected commits API request in log: $(cat "$REQ_LOG")"
grep -qF "/repos/potap1978/go-all/tarball/${SHA_MAIN}|auth=1|" "$REQ_LOG" \
    && ok "fetched tarball pinned to exact 40-hex commit SHA" \
    || bad "tarball was not fetched by 40-hex SHA: $(cat "$REQ_LOG")"
no_leftovers && ok "no .new/.prev temp dirs left behind" || bad "temp dirs leaked"

# Verify fallback token read from GOVLESS_TOKEN_FILE (/opt/go-installer/token, even without trailing newline!) when GH_TOKEN is unset
printf '%s' "$EXPECTED_TOK" > "$W/goinst-token"
chmod 600 "$W/goinst-token"
OUT="$(env -u GH_TOKEN PATH="$TEST_PATH" \
    GOVLESS_TOKEN_FILE="$W/goinst-token" \
    GOVLESS_INSTALL_DIR="$INSTALL" \
    GOVLESS_API_BASE="$GOOD_API" \
    GOVLESS_BRANCH="main" \
    GOVLESS_BOOTSTRAP_ONLY=1 \
    GOVLESS_NO_PAUSE_APT=1 \
    GOVLESS_NO_STOP_UNATTENDED=1 \
    bash "$ROOT_DIR/bootstrap.sh" </dev/null 2>&1)"; RC=$?
[ "$RC" = "0" ] && grep -qF "Updated to latest main" <<<"$OUT" \
    && ok "reads token from /opt/go-installer/token when GH_TOKEN is unset + honors GOVLESS_BOOTSTRAP_ONLY=1" \
    || bad "token file fallback failed (rc=$RC out=$OUT)"

# ── 2. Branch switch main → test ────────────────────────────────────────────
hdr "2. Branch switch main → test"
: > "$REQ_LOG"
boot test "$GOOD_API"
[ "$RC" = "0" ] && ok "exit code 0" || bad "exit code $RC"
[ "$(src_val branch)" = "test" ] && ok ".install-source switched to branch=test" || bad "branch=$(src_val branch)"
[ "$(src_val sha)" = "$SHA_TEST" ] && ok ".install-source switched to sha=$SHA_TEST" || bad "sha=$(src_val sha)"
[ "$(gopack_ref)" = "test" ] && ok ".gopack-ref switched to test" || bad ".gopack-ref=$(gopack_ref)"
says "RAN version=1.5.7" && ok "ran govless.sh from test (1.5.7)" || bad "did not run 1.5.7: $OUT"
says "Updated to latest test" && ok "printed 'Updated to latest test'" || bad "missing Updated notice"
grep -qF "/repos/potap1978/go-all/tarball/${SHA_TEST}|auth=1|" "$REQ_LOG" \
    && ok "fetched test tarball by 40-hex SHA" || bad "did not fetch test SHA tarball"
no_leftovers && ok "no .new/.prev temp dirs left behind" || bad "temp dirs leaked"

# ── 3. Branch switch test → main ────────────────────────────────────────────
hdr "3. Branch switch test → main"
boot main "$GOOD_API"
[ "$RC" = "0" ] && [ "$(src_val branch)" = "main" ] && [ "$(src_val sha)" = "$SHA_MAIN" ] \
    && ok "switched back to main ($SHA_MAIN)" || bad "failed switching back to main"
says "RAN version=1.5.6" && ok "ran govless.sh from main (1.5.6)" || bad "did not run 1.5.6"

# ── 4. Offline / unreachable repo + cross-branch request → fail closed ──────
hdr "4. Unreachable repo + different branch requested (main installed, ask test)"
boot test "$DEAD_API"
[ "$RC" != "0" ] && ok "non-zero exit code ($RC)" || bad "returned 0 on cross-branch offline!"
says "Updated" && bad "falsely printed Updated" || ok "did not print Updated"
says "RAN version=" && bad "falsely executed wrong branch" || ok "govless.sh was NOT started"
[ "$(src_val branch)" = "main" ] && [ "$(src_val sha)" = "$SHA_MAIN" ] \
    && ok "installed main copy left intact" || bad "installed metadata mutated"

# ── 5. Offline / unreachable repo + same-branch request → honest fallback ───
hdr "5. Unreachable repo + same branch requested (main installed, ask main)"
boot main "$DEAD_API"
[ "$RC" = "0" ] && ok "exit code 0 (local fallback allowed)" || bad "exit code $RC"
says "NO update was applied" && ok "clearly warned NO update was applied" || bad "missing NO update warning"
says "RAN version=1.5.6" && ok "ran local copy of main" || bad "local copy did not run"

# ── 6. HTTP 404 missing branch → fatal refusal (never falls back to local) ──
hdr "6. HTTP 404 missing branch (no-such-branch)"
boot no-such-branch "$GOOD_API"
[ "$RC" != "0" ] && ok "non-zero exit code ($RC)" || bad "returned 0 on missing branch!"
says "does not exist" && ok "reported that branch does not exist" || bad "unexpected message: $OUT"
says "RAN version=" && bad "executed local tree on missing branch!" || ok "govless.sh was NOT started"
[ "$(src_val branch)" = "main" ] && ok "installed main tree untouched" || bad "installed tree changed"

# ── 7. Transient non-404 SHA-lookup failure (502) → tarball branch fallback ─
hdr "7. Transient 502 on SHA lookup falls back to branch tarball (omits sha=)"
printf 'sha_502\n' > "$MODE_FILE"
: > "$REQ_LOG"
boot test "$GOOD_API"
printf 'normal\n' > "$MODE_FILE"
[ "$RC" = "0" ] && ok "exit code 0 via branch tarball fallback" || bad "exit code $RC ($OUT)"
says "RAN version=1.5.7" && ok "ran test 1.5.7 from branch tarball" || bad "did not run 1.5.7"
[ "$(src_val branch)" = "test" ] && ok ".install-source has branch=test" || bad "branch=$(src_val branch)"
[ -z "$(src_val sha)" ] && ok ".install-source omits sha= when unresolvable" || bad "unexpected sha=$(src_val sha)"
grep -qF "/repos/potap1978/go-all/tarball/test|auth=1|" "$REQ_LOG" \
    && ok "requested /tarball/test fallback endpoint" || bad "missing /tarball/test request"

# ── 8. Legacy v1.5.6 .git clone takeover (no .install-source, git-free) ─────
hdr "8. Legacy v1.5.6 .git clone migration (offline & online, without git binary)"
rm -rf "$INSTALL"
mkdir -p "$INSTALL/.git" "$INSTALL/lib"
cat > "$INSTALL/.git/config" <<'EOF'
[core]
	repositoryformatversion = 0
[remote "origin"]
	url = https://github.com/potap1978/go-all.git
	fetch = +refs/heads/main:refs/remotes/origin/main
EOF
printf 'ref: refs/heads/main\n' > "$INSTALL/.git/HEAD"
printf 'GOVLESS_VERSION="1.5.5"\n' > "$INSTALL/lib/common.sh"
printf '#!/bin/bash\n# _GV_PAUSED_APT_TIMERS\n. lib/common.sh\necho "RAN legacy=$GOVLESS_VERSION"\n' > "$INSTALL/govless.sh"

# 8a: offline cross-branch on legacy .git clone -> fail closed
boot test "$DEAD_API"
[ "$RC" != "0" ] && ! says "RAN legacy=" \
    && ok "legacy .git on main refuses offline cross-branch switch to test" \
    || bad "legacy .git allowed offline cross-branch!"

# 8b: offline same-branch on legacy .git clone -> runs local main with notice
boot main "$DEAD_API"
[ "$RC" = "0" ] && says "NO update was applied" && says "RAN legacy=1.5.5" \
    && ok "legacy .git on main falls back cleanly when offline on same branch" \
    || bad "legacy .git same-branch offline fallback failed ($RC: $OUT)"

# 8c: online switch main -> test migrates legacy .git clone to SHA-pinned tarball
boot test "$GOOD_API"
[ "$RC" = "0" ] && [ ! -e "$INSTALL/.git" ] \
    && [ "$(src_val branch)" = "test" ] && [ "$(src_val sha)" = "$SHA_TEST" ] \
    && says "Updated to latest test" && says "RAN version=1.5.7" \
    && ok "legacy .git clone seamlessly migrated to git-free tree with .install-source" \
    || bad "legacy .git online migration failed ($RC: $OUT)"

# ── 9. Foreign govless-lite-version .git clone takeover & offline safety ────
hdr "9. Foreign clone (potap1978/go-all-lite-version) offline preservation & online replacement"
mk_foreign_lite() {
    rm -rf "$INSTALL"
    mkdir -p "$INSTALL/.git" "$INSTALL/lib"
    cat > "$INSTALL/.git/config" <<'EOF'
[remote "origin"]
	url = https://github.com/potap1978/go-all-lite-version.git
EOF
    printf 'ref: refs/heads/main\n' > "$INSTALL/.git/HEAD"
    printf 'GOVLESS_VERSION="1.3.6"\n' > "$INSTALL/lib/common.sh"
    printf '#!/bin/bash\necho "RAN LITE"\n' > "$INSTALL/govless.sh"
}

# 9a: offline -> foreign Lite clone MUST NOT run and MUST remain intact
mk_foreign_lite
boot main "$DEAD_API"
[ "$RC" != "0" ] && ok "offline foreign replacement exits non-zero ($RC)" || bad "returned 0 offline on foreign clone"
says "RAN" && bad "started foreign Lite code!" || ok "foreign Lite was NOT executed"
[ -d "$INSTALL/.git" ] && grep -q 'govless-lite-version' "$INSTALL/.git/config" && [ -f "$INSTALL/govless.sh" ] \
    && ok "foreign Lite directory preserved untouched on download failure" || bad "foreign Lite directory lost"
says "left as it was" && ok "printed 'left as it was' preservation notice" || bad "missing preservation notice"
no_leftovers && ok "no temp dirs left behind" || bad "temp dirs leaked"

# 9b: online -> foreign Lite clone is replaced with goVLESS pro
boot main "$GOOD_API"
[ "$RC" = "0" ] && ok "online foreign replacement exits 0" || bad "exit code $RC ($OUT)"
says "RAN LITE" && bad "ran Lite instead of goVLESS pro!" || ok "Lite was NOT executed"
says "RAN version=1.5.6" && ok "ran goVLESS pro (main 1.5.6)" || bad "goVLESS pro did not run"
says "another repository" && ok "announced foreign repository replacement" || bad "replacement was silent"
says "Updated to latest" && bad "printed Updated instead of replacement" || ok "did not falsely print Updated"
[ ! -e "$INSTALL/.git" ] && [ "$(src_val branch)" = "main" ] && [ "$(src_val sha)" = "$SHA_MAIN" ] \
    && ok "foreign .git removed and .install-source written" || bad "bad post-replacement state"
no_leftovers && ok "no temp dirs left behind" || bad "temp dirs leaked"

# ── 10. repo_id canonical normalization ─────────────────────────────────────
hdr "10. repo_id canonical URL & slug matching"
eval "$(sed -n '/^repo_id()/,/^}/p' "$ROOT_DIR/bootstrap.sh")"
want="$(repo_id https://github.com/potap1978/go-all.git)"
for u in https://github.com/potap1978/go-all \
         https://github.com/Potap1978/go-all.git/ \
         https://x-access-token:t0k@github.com/potap1978/go-all.git \
         git@github.com:potap1978/go-all.git \
         potap1978/go-all; do
    [ "$(repo_id "$u")" = "$want" ] && ok "matches own repo: ${u/t0k/***}" || bad "mismatch: $u -> $(repo_id "$u")"
done
[ "$(repo_id https://github.com/potap1978/go-all-lite-version.git)" != "$want" ] \
    && ok "distinguishes foreign potap1978/go-all-lite-version" || bad "foreign Lite matched own repo!"

# ── 11. install.sh end-to-end parity ────────────────────────────────────────
hdr "11. install.sh SHA-pinned loader parity (fresh install, main → test, offline guard)"
INST_COPY="$W/install_patched.sh"
if [ "$(id -u)" != "0" ]; then
    python3 -c '
import sys
s = open(sys.argv[1], encoding="utf-8").read()
s = s.replace("if [ \"$EUID\" -ne 0 ]; then", "if false; then", 1)
open(sys.argv[2], "w", encoding="utf-8").write(s)
' "$ROOT_DIR/install.sh" "$INST_COPY"
else
    cp "$ROOT_DIR/install.sh" "$INST_COPY"
fi
INST_DIR="$W/installer_alt"
OUT="$(env PATH="$TEST_PATH" GH_TOKEN="$EXPECTED_TOK" GOVLESS_INSTALL_DIR="$INST_DIR" \
    GOVLESS_API_BASE="$GOOD_API" GOVLESS_BRANCH="main" \
    GOVLESS_NO_PAUSE_APT=1 GOVLESS_NO_STOP_UNATTENDED=1 \
    bash "$INST_COPY" </dev/null 2>&1)"; RC=$?
[ "$RC" = "0" ] && [ "$(src_val branch "$INST_DIR")" = "main" ] && [ "$(src_val sha "$INST_DIR")" = "$SHA_MAIN" ] \
    && grep -qF "RAN version=1.5.6 gh_token=<unset>" <<<"$OUT" \
    && ok "install.sh fresh SHA-pinned install on main writes .install-source and scrubs GH_TOKEN" \
    || bad "install.sh fresh install failed (rc=$RC out=$OUT)"

OUT="$(env PATH="$TEST_PATH" GH_TOKEN="$EXPECTED_TOK" GOVLESS_INSTALL_DIR="$INST_DIR" \
    GOVLESS_API_BASE="$GOOD_API" GOVLESS_BRANCH="test" \
    GOVLESS_NO_PAUSE_APT=1 GOVLESS_NO_STOP_UNATTENDED=1 \
    bash "$INST_COPY" </dev/null 2>&1)"; RC=$?
[ "$RC" = "0" ] && [ "$(src_val branch "$INST_DIR")" = "test" ] && [ "$(src_val sha "$INST_DIR")" = "$SHA_TEST" ] \
    && grep -qF "RAN version=1.5.7" <<<"$OUT" \
    && ok "install.sh switches main → test and updates .install-source sha" \
    || bad "install.sh branch switch failed (rc=$RC out=$OUT)"

OUT="$(env PATH="$TEST_PATH" GH_TOKEN="$EXPECTED_TOK" GOVLESS_INSTALL_DIR="$INST_DIR" \
    GOVLESS_API_BASE="$DEAD_API" GOVLESS_BRANCH="main" \
    GOVLESS_NO_PAUSE_APT=1 GOVLESS_NO_STOP_UNATTENDED=1 \
    bash "$INST_COPY" </dev/null 2>&1)"; RC=$?
[ "$RC" != "0" ] && ! grep -qF "RAN version=" <<<"$OUT" \
    && ok "install.sh refuses cross-branch fallback when repo is unreachable" \
    || bad "install.sh allowed cross-branch offline fallback!"

echo ""
if [ "$FAILED" = "0" ]; then
    printf "  ${G}ALL GREEN${N} (%d passed, 0 failed) — git-free SHA-pinned loader verified end-to-end\n\n" "$PASSED"
    exit 0
fi
printf "  ${R}FAILED${N} (%d passed, %d failed)\n\n" "$PASSED" "$FAILED"
exit 1
