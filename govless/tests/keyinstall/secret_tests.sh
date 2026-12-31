# shellcheck shell=bash
# goVLESS — Copyright (c) 2025-2026 potap1978. All rights reserved.
# Licensed under the goVLESS Source-Available License (see the LICENSE file).
# Redistribution, mirroring, or republishing in any form — whole or partial,
# modified or not — is prohibited without prior written permission.
#
# Stand round 2 (K0 п. 8): secrets never on a command line (Н-10), nothing from
# PyPI on a key install (Н-11), W_LEFT lists every package (Н-13).
# Sourced by test_keyinstall.sh, uses its helpers: T, PY, check.
if [ "${BASH_SOURCE[0]}" = "$0" ]; then
    exec "${BASH:-bash}" "$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)/test_keyinstall.sh" --only=secret_tests.sh
fi

# ── panel login straight into x-ui.db (xuilogin) ─────────────────────────
mkxdb() {   # mkxdb <db> <stored password of the first user> [epoch]
    rm -f "$1"
    python3 -I - "$1" "$2" "${3:-}" <<'PYEOF'
import sqlite3, sys
con = sqlite3.connect(sys.argv[1])
ep = ", login_epoch INTEGER DEFAULT 0" if sys.argv[3] else ""
con.execute("CREATE TABLE users(id INTEGER PRIMARY KEY AUTOINCREMENT, username TEXT, password TEXT%s)" % ep)
con.execute("CREATE TABLE settings(id INTEGER PRIMARY KEY AUTOINCREMENT, key TEXT, value TEXT)")
con.execute("INSERT INTO users(username, password) VALUES ('admin', ?)", (sys.argv[2],))
con.execute("INSERT INTO users(username, password) VALUES ('second', 'x')")
con.execute("INSERT INTO settings(key, value) VALUES ('webBasePath', '/')")
con.commit()
PYEOF
}
xq() { sqlite3 "$1" "$2"; }
KNOWN_HASH='$2a$10$N9qo8uLOickgx2ZMRZoMyeIjZAgcfl7p92ldGxad68LJZdL17lhWy'

t_xl_plain() {   # a panel that keeps passwords plain (old 3X-UI): stored as given
    mkxdb "$T/x-plain.db" admin
    printf 'u1Login\np1Pass\nabcPath\n' | $PY xuilogin "$T/x-plain.db" >/dev/null 2>&1 || return 1
    [ "$(xq "$T/x-plain.db" "select username||':'||password from users order by id" | tr '\n' ' ')" = 'u1Login:p1Pass second:x ' ] \
        && [ "$(xq "$T/x-plain.db" "select value from settings where key='webBasePath'")" = /abcPath/ ]
}
check "xuilogin: plain-password panel — first user's login and password, webBasePath normalised" t_xl_plain

t_xl_hash() {    # 3X-UI v3 (hashes): bcrypt stored, login_epoch + 1, as UpdateFirstUser
    mkxdb "$T/x-hash.db" "$KNOWN_HASH" epoch
    python3 -I - "$T/x-hash.db" <<'PYEOF' || return 1
import importlib.util, sys
spec = importlib.util.spec_from_file_location("ki", "lib/keyinstall.py")
ki = importlib.util.module_from_spec(spec); spec.loader.exec_module(ki)
fake = lambda p: "$2b$10$" + ("A" * 53 if p == "p2Pass" else "B" * 53)
ki.set_panel_login(sys.argv[1], "u2Login", "p2Pass", None, hasher=fake)
PYEOF
    [ "$(xq "$T/x-hash.db" "select username||' '||password||' '||login_epoch from users where id=1")" = "u2Login \$2b\$10\$$(printf 'A%.0s' $(seq 53)) 1" ] \
        && [ "$(xq "$T/x-hash.db" "select username||password from users where id=2")" = secondx ] \
        && [ "$(xq "$T/x-hash.db" "select value from settings where key='webBasePath'")" = / ]
}
check "xuilogin: hashing panel (3X-UI v3) — bcrypt hash stored, login_epoch+1, other users untouched" t_xl_hash

t_xl_real() {    # the real libcrypt: a usable $2b$ hash, or (no bcrypt here) a clean failure
    mkxdb "$T/x-real.db" "$KNOWN_HASH" epoch
    local out rc
    out=$(printf 'u3Login\np3SecretPass\n\n' | $PY xuilogin "$T/x-real.db" 2>&1); rc=$?
    case "$out" in *p3SecretPass*|*u3Login*) return 1 ;; esac
    if [ $rc = 0 ]; then
        xq "$T/x-real.db" "select password from users where id=1" | grep -Eq '^\$2b\$10\$[./A-Za-z0-9]{53}$'
    else
        [ "$(xq "$T/x-real.db" "select username||password from users where id=1")" = "admin$KNOWN_HASH" ]
    fi
}
check "xuilogin: system libcrypt — bcrypt \$2b\$10\$ (Linux) or a clean refusal, never the secret in output" t_xl_real

t_xl_bad() {
    mkxdb "$T/x-bad.db" admin
    ! printf 'u4\nbad\tpass\n\n' | $PY xuilogin "$T/x-bad.db" >/dev/null 2>&1 \
        && ! printf 'u4\nbad\rpass\n\n' | $PY xuilogin "$T/x-bad.db" >/dev/null 2>&1 \
        && ! printf '\n\n\n' | $PY xuilogin "$T/x-bad.db" >/dev/null 2>&1 \
        && ! printf 'u4\np4\n../etc\n' | $PY xuilogin "$T/x-bad.db" >/dev/null 2>&1 \
        && [ "$(xq "$T/x-bad.db" "select username||password from users where id=1")" = adminadmin ]
}
check "xuilogin: bad login/password/path refused, database untouched" t_xl_bad

t_xl_utf8_space() {
    mkxdb "$T/x-utf8.db" admin
    printf 'u 4\nпривет мир 🔑\n\n' | $PY xuilogin "$T/x-utf8.db" >/dev/null 2>&1 || return 1
    [ "$(xq "$T/x-utf8.db" "select username||'|'||password from users where id=1")" = 'u 4|привет мир 🔑' ]
}
check "xuilogin: spaces and UTF-8 accepted in username and password (R4-XE-14)" t_xl_utf8_space

t_b64() {        # bcrypt base64 of the salt: canonical salts survive decode → encode
    python3 -I - <<'PYEOF'
import importlib.util, sys
spec = importlib.util.spec_from_file_location("ki", "lib/keyinstall.py")
ki = importlib.util.module_from_spec(spec); spec.loader.exec_module(ki)
A = ki._BCRYPT_B64
def dec(s):
    acc = bits = 0; out = bytearray()
    for c in s:
        acc, bits = (acc << 6) | A.index(c), bits + 6
        if bits >= 8:
            bits -= 8; out.append((acc >> bits) & 255)
    return bytes(out)
for salt in ("N9qo8uLOickgx2ZMRZoMye", "CCCCCCCCCCCCCCCCCCCCC.", "abcdefghijklmnopqrstuu"):
    b = dec(salt)
    assert len(b) == 16 and ki.bcrypt_b64(b) == salt, salt
assert len(ki.bcrypt_b64(bytes(16))) == 22
PYEOF
}
check "bcrypt salt encoding: 16 bytes ↔ 22 chars of bcrypt's base64" t_b64

# ── replay: the stored panel login only while it still opens the panel ───
t_login_ok() {
    mkxdb "$T/x-plo.db" plainPw
    python3 -I - "$T/x-plo.db" <<'PYEOF'
import importlib.util, os, sqlite3, sys
spec = importlib.util.spec_from_file_location("ki", "lib/keyinstall.py")
ki = importlib.util.module_from_spec(spec); spec.loader.exec_module(ki)
db = sys.argv[1]
assert ki.panel_login_ok(db, "admin", "plainPw")
assert not ki.panel_login_ok(db, "admin", "plainPw2")
assert not ki.panel_login_ok(db, "second", "x")             # not the first user
assert not ki.panel_login_ok(db + ".none", "admin", "plainPw")
assert not os.path.exists(db + ".none")                     # no empty db made
try:
    h = ki.bcrypt_hash("hashPw")                            # libcrypt with bcrypt (Linux)
except RuntimeError:
    h = None
if h:
    con = sqlite3.connect(db); con.execute("UPDATE users SET password=? WHERE id=1", (h,)); con.commit(); con.close()
    assert ki.panel_login_ok(db, "admin", "hashPw") and not ki.panel_login_ok(db, "admin", "hashPw2")
PYEOF
}
check "replay access: panel_login_ok — the first user's login, plain or bcrypt; no db → false (K0 п. 10)" t_login_ok

# ── cfgset: one config value through stdin ───────────────────────────────
t_cfgset() {
    printf '{"mode":"lite","port":443}\n' > "$T/cfg.json"
    printf 'aB3_-xyz\n' | $PY cfgset "$T/cfg.json" reality_private_key >/dev/null 2>&1 || return 1
    [ "$(jq -c . "$T/cfg.json")" = '{"mode":"lite","port":443,"reality_private_key":"aB3_-xyz"}' ] \
        && [ "$(stat -c %a "$T/cfg.json" 2>/dev/null || stat -f %Lp "$T/cfg.json")" = 600 ] \
        && ! printf 'bad value"\n' | $PY cfgset "$T/cfg.json" reality_private_key >/dev/null 2>&1 \
        && ! printf 'x\n' | $PY cfgset "$T/cfg.json" 'Bad-Key' >/dev/null 2>&1 \
        && [ "$(jq -r .reality_private_key "$T/cfg.json")" = aB3_-xyz ]
}
check "cfgset: value from stdin into config.json (0600, other keys kept), bad value/key refused" t_cfgset

# ── wleft: every package the install added ───────────────────────────────
t_wleft() {
    printf 'curl\njq\nlibc6\n' > "$T/pb"; printf 'curl\njq\nlibc6\nnginx\nlibnginx-mod-http\nBAD NAME\n' > "$T/pn"
    [ "$($PY wleft "$T/pb" "$T/pn")" = '["pkg:libnginx-mod-http","pkg:nginx"]' ] \
        && : > "$T/pe" && ! $PY wleft "$T/pe" "$T/pn" >/dev/null 2>&1
}
check "wleft: W_LEFT = installed now minus before, as pkg:<name>; empty 'before' never lists the system" t_wleft

# ── no secret on any command line (behaviour, argv-logging shims) ─────────
mkdir -p "$T/argv-bin"
REAL_PY=$(command -v python3); REAL_SQ=$(command -v sqlite3); REAL_JQ=$(command -v jq)
for _b in python3:"$REAL_PY" sqlite3:"$REAL_SQ" jq:"$REAL_JQ"; do
    printf '#!/bin/bash\nprintf "%%s " "%s" "$@" >> "%s/argv.log"; echo >> "%s/argv.log"\nexec "%s" "$@"\n' \
        "${_b%%:*}" "$T" "$T" "${_b#*:}" > "$T/argv-bin/${_b%%:*}"
done
cat > "$T/argv-bin/curl" <<EOF
#!/bin/bash
printf '%s ' curl "\$@" >> "$T/argv.log"; echo >> "$T/argv.log"
out=""; w=0; url=""
while [ \$# -gt 0 ]; do
    case "\$1" in
        -K) [ "\$2" = - ] && while IFS= read -r l; do
                printf '%s\n' "\$l" >> "$T/curl-cfg.log"
                case "\$l" in 'url = "'*) url="\${l#url = \"}"; url="\${url%\"}" ;; esac
            done; shift ;;
        -o) out="\$2"; shift ;;
        -w) w=1; shift ;;
        -c) : > "\$2"; shift ;;
        --data-urlencode) n="\${2%%@*}"; f="\${2#*@}"; printf '%s=%s\n' "\$n" "\$(cat "\$f")" >> "$T/curl-body.log"; shift ;;
    esac
    shift
done
if [ -n "\$out" ]; then printf '{"success":true,"msg":"","obj":{"id":1}}' > "\$out"
elif [ "\${url%/}" != "\$url" ]; then echo '<meta name="csrf-token" content="argvCsrfZ8">'; fi
[ \$w = 1 ] && printf 200
exit 0
EOF
chmod +x "$T/argv-bin/"*
: > "$T/argv.log"; : > "$T/curl-body.log"; : > "$T/curl-cfg.log"
mkxdb "$T/argv-x.db" admin
env PATH="$T/argv-bin:$PATH" T="$T" bash tests/keyinstall/argv_driver.sh "$ROOT" 2>"$T/argv.err"
check "argv: the shims saw the calls (curl, python3, sqlite3/jq or ki.py)" "grep -q '^curl ' '$T/argv.log' && grep -q 'xuilogin' '$T/argv.log' && grep -q 'cfgset' '$T/argv.log' && ! grep -q 'argv_driver:' '$T/argv.err'"
check "argv: no panel login/password/path or Reality private key on any command line (Н-10)" "! grep -Eq 'argv(User|Pass|Path|Priv)Z' '$T/argv.log'"
check "argv: no panel path or CSRF token in curl arguments; they went on stdin (Н-17)" "! grep -Eq 'argv(PanelPath|Csrf)Z|https?://' '$T/argv.log' && [ \"\$(grep -c '^url = \"https://127.0.0.1:2053/argvPanelPathZ7/' '$T/curl-cfg.log')\" -ge 6 ] && grep -qx 'header = \"X-CSRF-Token: argvCsrfZ8\"' '$T/curl-cfg.log'"
check "argv: CSRF header only on POSTs, as before (login, inbound add, inbound delete)" "[ \"\$(grep -c '^header = ' '$T/curl-cfg.log')\" = 3 ] && ! grep -B1 '^header = ' '$T/curl-cfg.log' | grep -Eq 'url = \"[^\"]*(/|getDefaultJsonConfig)\"$'"
check "argv: panel login posted to 3X-UI through pipes" "grep -qx 'username=argvUserZ1' '$T/curl-body.log' && grep -qx 'password=argvPassZ2' '$T/curl-body.log'"
check "argv: login/password/path written into x-ui.db" "[ \"\$(xq '$T/argv-x.db' \"select username||' '||password from users where id=1\")\" = 'argvUserZ3 argvPassZ4' ] && [ \"\$(xq '$T/argv-x.db' \"select value from settings where key='webBasePath'\")\" = /argvPathZ5/ ]"
check "argv: private key reached the inbound payload and config.json" "jq -e '(.streamSettings|fromjson|.realitySettings.privateKey)==\"argvPrivZ6\"' '$T/argv-payload.json' >/dev/null && [ \"\$(jq -r .reality_private_key '$T/argv-config.json')\" = argvPrivZ6 ]"

# Code paths the shims above do not drive (install_3xui needs a real archive).
t_xui_paths() {
    local body ki_branch
    body=$(awk '/^install_3xui\(\)/,/^}/' lib/xui.sh)
    ki_branch=$(printf '%s\n' "$body" | awk '/if \[ "\$\{KI_ACTIVE:-0\}" = 1 \]; then/{f=1} f&&/^    else$/{exit} f')
    [ -n "$ki_branch" ] && printf '%s\n' "$ki_branch" | grep -q 'ki_xui_login' \
        && ! printf '%s\n' "$ki_branch" | grep -Eq -- '-password|-username|-webBasePath' \
        && awk '/^recover_panel_login\(\)/,/^}/' lib/xui.sh | grep -A1 'KI_ACTIVE:-0}" = 1' | grep -q 'ki_xui_login' \
        && ! grep -q 'config_set "reality_private_key"' lib/keyinstall.sh \
        && ! grep -q 'password=\${XUI_PASS}' lib/xui_api.sh
}
check "install by key: install_3xui / recover_panel_login / config write keep secrets off the command line" t_xui_paths

# ── Н-11: nothing from PyPI on a key install ─────────────────────────────
t_pypi() {
    local f=phase-a/systemd/install/install_phase_a.sh g0 g1 ctl
    g1=$(grep -n '^fi   # CTL_ONLY: no venv' "$f" | head -n 1 | cut -d: -f1)
    [ -n "$g1" ] || return 1
    g0=$(awk -v b="$g1" 'NR<b && /^if \[ "\$CTL_ONLY" != "1" \]; then$/{a=NR} END{print a}' "$f")
    [ -n "$g0" ] || return 1
    # every pip / venv creation is inside the non-key branch
    ! awk -v a="$g0" -v b="$g1" 'NR<a || NR>b' "$f" | grep -Eq 'pip install|-m venv|requirements\.txt' || return 1
    ctl=$(awk '/^if \[ "\$CTL_ONLY" = "1" \]; then$/{f=1} f&&/^else$/{exit} f' "$f")
    printf '%s\n' "$ctl" | grep -Eq '(install -y -qq|_phasea_apt_install) python3-aiohttp' \
        && grep -q 'apt-get -o DPkg::Lock::Timeout=300 install -y -qq "\$@"' "$f" \
        && ! printf '%s\n' "$ctl" | grep -Eq 'pip install|python3-pip|-m venv'
}
check "Н-11: key install takes aiohttp from apt; pip/venv/bot requirements only on menu installs" t_pypi
