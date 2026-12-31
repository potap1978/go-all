#!/usr/bin/env bash
# goVLESS — Copyright (c) 2025-2026 potap1978. All rights reserved.
# Licensed under the goVLESS Source-Available License (see the LICENSE file).
# Redistribution, mirroring, or republishing in any form — whole or partial,
# modified or not — is prohibited without prior written permission.
#
# Install by install key (contract v1): offline tests, no root, no network.
#   • the task of example V2 (tests/keyinstall/v2_task.json) is accepted and the
#     result builder gives exactly the expected K9.1 of V2 (secrets/text aside);
#   • own refusals give the K10 code, detail and rc: unknown field, contract 2,
#     terms, pro+xhttp, busy TCP 443 / panel port, product already present, …;
#   • replay / iid conflict / pending rollback; key-rollback;
#   • stdout is exactly one JSON line; bootstrap GOVLESS_LOCAL_TREE.
# `id`, `ss`, `flock` and `systemctl` are faked through PATH; state, lock, ports
# registry and config live in a temp dir. Usage: bash test_keyinstall.sh
set -uo pipefail
# As root the path overrides below are ignored (govless.sh) and the run would
# work on the real system paths — never run these tests as root.
if [ "${EUID:-0}" -eq 0 ]; then echo "test_keyinstall.sh: run as a regular user, not root" >&2; exit 2; fi
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"
ONLY_SUITE=""
for _arg in "$@"; do
    case "$_arg" in
        --only=*) ONLY_SUITE="${_arg#--only=}" ;;
    esac
done
unset _arg
PASS=0; FAILS=0
pass() { printf '[PASS] %s\n' "$1"; PASS=$((PASS+1)); }
fail() { printf '[FAIL] %s\n' "$1" >&2; FAILS=$((FAILS+1)); }
check() { if eval "$2"; then pass "$1"; else fail "$1"; fi; }

T=$(mktemp -d)
if [ -n "${KI_KEEP:-}" ]; then echo "sandbox: $T" >&2; else trap 'rm -rf "$T"' EXIT; fi
PY="python3 -I lib/keyinstall.py"
V2="tests/keyinstall/v2_task.json"

# ── shims ────────────────────────────────────────────────────────────────
mkdir -p "$T/bin"
cat > "$T/bin/id" <<'EOF'
#!/bin/bash
[ "${1:-}" = "-u" ] && { echo "${FAKE_UID:-0}"; exit 0; }
exec /usr/bin/id "$@"
EOF
cat > "$T/bin/ss" <<'EOF'
#!/bin/bash
cat "${FAKE_SS:-/dev/null}"
EOF
printf '#!/bin/bash\nexit 0\n' > "$T/bin/flock"
printf '#!/bin/bash\n[ "${1:-}" = "-m" ] && { echo x86_64; exit 0; }\nexec /usr/bin/uname "$@"\n' > "$T/bin/uname"
printf '#!/bin/bash\nexit 1\n' > "$T/bin/systemctl"
chmod +x "$T/bin/"*

# task <jq-like python expression on t> → new task file
task() {   # task <out> <python statement modifying t>
    python3 -I -c "import json,sys; t=json.load(open(sys.argv[1])); $2; open(sys.argv[2],'w').write(json.dumps(t,separators=(',',':')))" "$V2" "$1"
}

# A package dir with a fake 3X-UI archive whose sum the test tree's gopack.json knows.
TREE="$T/tree"; mkdir -p "$TREE"
cp -R bootstrap.sh govless.sh gopack.json lib phase-a "$TREE/"
PKG="$T/pkg"; mkdir -p "$PKG/govless-xui" "$PKG/site-template/css"
printf 'not really x-ui\n' | gzip -n -c > "$PKG/govless-xui/x-ui-linux-amd64.tar.gz"
cp "$PKG/govless-xui/x-ui-linux-amd64.tar.gz" "$T/xui.orig"
printf '<html>ok</html>\n' > "$PKG/site-template/index.html"
printf 'body{}\n' > "$PKG/site-template/css/a.css"
printf 'startbootstrap-agency\n' > "$PKG/site-template/.template-id"
ln -s /etc/passwd "$PKG/site-template/leak.txt"
FAKE_SHA=$(python3 -I -c 'import hashlib,sys; print(hashlib.sha256(open(sys.argv[1],"rb").read()).hexdigest())' "$PKG/govless-xui/x-ui-linux-amd64.tar.gz")
python3 -I - "$TREE/gopack.json" "$FAKE_SHA" <<'EOF'
import json, sys
g = json.load(open(sys.argv[1])); g["deps"][0]["sha256"]["amd64"] = sys.argv[2]
open(sys.argv[1], "w").write(json.dumps(g))
EOF
task "$T/v2pkg.json" "t['pkg_dir']='$PKG'"

# run_cli <task-file> <action> [env…] → $OUT (stdout), $ERR (stderr), $RC
run_cli() {
    local tf="$1" action="$2"; shift 2
    OUT=$(env PATH="$T/bin:$PATH" GOVLESS_DIR="$T/opt" GOVLESS_CONFIG="$T/opt/config.json" \
          GOVLESS_KI_STATE_DIR="$T/state" GOVLESS_KI_LOCK="$T/lock" GOVLESS_PORTS_DIR="$T/ports" \
          GOVLESS_INSTALL_DIR="$T/installer" GOVLESS_KI_TEST=1 FAKE_SS="$T/ss.txt" "$@" \
          bash "$TREE/govless.sh" "--action=$action" --json < "$tf" 2>"$T/err")
    RC=$?; ERR=$(cat "$T/err")
}
field() { python3 -I -c "import json,sys; d=json.loads(sys.argv[1]); print(json.dumps(d$1, separators=(',',':')))" "$OUT" 2>/dev/null; }
one_line() { [ "$(printf '%s\n' "$OUT" | wc -l | tr -d ' ')" = 1 ]; }
K91_KEYS='["access","changed","code","contract","detail","domain","exits","id","iid","message","mode","ports","ref","replayed","status","version","warnings"]'
keys_ok() { [ "$(python3 -I -c 'import json,sys; print(json.dumps(sorted(json.loads(sys.argv[1])),separators=(",",":")))' "$OUT")" = "$K91_KEYS" ]; }
expect() {   # expect <name> <rc> <code> <detail-json>
    local ok=1
    [ "$RC" = "$2" ] || ok=0
    [ "$(field "['code']")" = "\"$3\"" ] || ok=0
    [ "$(field "['detail']")" = "$4" ] || ok=0
    one_line && keys_ok || ok=0
    if [ $ok = 1 ]; then pass "$1"; else fail "$1 (rc=$RC out=$OUT)"; fi
}

if [ -n "$ONLY_SUITE" ]; then
    jget() { python3 -I -c "import json,sys; d=json.loads(sys.argv[1]); print(json.dumps(d$1, separators=(',',':')))" "$2"; }
    cmp_v2() {
        python3 -I - "$OUT" tests/keyinstall/v2_result.json "$1" <<'EOF'
import json, sys
got, exp = json.loads(sys.argv[1]), json.load(open(sys.argv[2]))
if sys.argv[3] == "replay":
    exp["changed"], exp["replayed"] = False, True
def same(e, g, path):
    if isinstance(e, str) and e in ("<секрет>", "<текст>", "<версия>"):
        return isinstance(g, str) and g != ""
    if type(e) is not type(g):
        raise SystemExit("type %s: %r vs %r" % (path, e, g))
    if isinstance(e, dict):
        if sorted(e) != sorted(g):
            raise SystemExit("keys %s: %s vs %s" % (path, sorted(e), sorted(g)))
        return all(same(e[k], g[k], path + "." + k) for k in e)
    if isinstance(e, list):
        if len(e) != len(g):
            raise SystemExit("len %s" % path)
        return all(same(a, b, "%s[%d]" % (path, i)) for i, (a, b) in enumerate(zip(e, g)))
    if e != g:
        raise SystemExit("value %s: %r vs %r" % (path, e, g))
    return True
same(exp, got, "")
EOF
    }
    case "$ONLY_SUITE" in
        secret_tests.sh) source tests/keyinstall/secret_tests.sh ;;
        flow_tests.sh)   source tests/keyinstall/flow_tests.sh ;;
        user_tests.sh)   source tests/keyinstall/user_tests.sh ;;
        *) echo "unknown suite: $ONLY_SUITE" >&2; exit 2 ;;
    esac
    echo
    echo "keyinstall ($ONLY_SUITE): ${PASS} passed, ${FAILS} failed"
    [ "$FAILS" = 0 ]
    exit $?
fi

# ── 1. validator: V2 is accepted ─────────────────────────────────────────
$PY validate "$V2" > "$T/env"; rc=$?
check "V2 govless task validates" "[ $rc = 0 ] && grep -qx KI_MODE=pro '$T/env' && grep -qx KI_DOMAIN=vpn.example.com '$T/env' && grep -qx KI_PANEL_PORT=28443 '$T/env' && grep -qx KI_ADDR6=2001:db8:10::2 '$T/env'"

v() {   # v <name> <python stmt> <expected refusal json>
    task "$T/t.json" "$2"
    local got; got=$($PY validate "$T/t.json")
    check "$1" "[ '$got' = '$3' ]"
}
v "unknown field → E_KEY_FIELD_UNKNOWN" "t['product']['colour']='red'" '{"code":"E_KEY_FIELD_UNKNOWN","detail":{"path":"product.colour"}}'
v "unknown top-level field" "t['zzz']=1" '{"code":"E_KEY_FIELD_UNKNOWN","detail":{"path":"zzz"}}'
v "unknown field inside users[1]" "t['product']['users'][1]['x']=1" '{"code":"E_KEY_FIELD_UNKNOWN","detail":{"path":"product.users[1].x"}}'
v "contract 2 → E_CONTRACT_VERSION" "t['contract']=2" '{"code":"E_CONTRACT_VERSION","detail":{"got":2,"supported":[1]}}'
v "no contract → E_CONTRACT_VERSION got null" "del t['contract']" '{"code":"E_CONTRACT_VERSION","detail":{"got":null,"supported":[1]}}'
v "missing field → E_KEY_FIELD_MISSING" "del t['product']['fp']" '{"code":"E_KEY_FIELD_MISSING","detail":{"path":"product.fp"}}'
v "bad fp → E_KEY_FIELD_VALUE" "t['product']['fp']='opera'" '{"code":"E_KEY_FIELD_VALUE","detail":{"path":"product.fp"}}'
v "bool as port → E_KEY_FIELD_VALUE" "t['product']['sub_port']=True" '{"code":"E_KEY_FIELD_VALUE","detail":{"path":"product.sub_port"}}'
v "private addr4 → E_KEY_FIELD_VALUE" "t['node']['addr4']='10.0.0.1'" '{"code":"E_KEY_FIELD_VALUE","detail":{"path":"node.addr4"}}'
v "non-RFC5952 addr6 → E_KEY_FIELD_VALUE" "t['node']['addr6']='2001:DB8:10::2'" '{"code":"E_KEY_FIELD_VALUE","detail":{"path":"node.addr6"}}'
v "relative pkg_dir → E_KEY_FIELD_VALUE" "t['pkg_dir']='../x'" '{"code":"E_KEY_FIELD_VALUE","detail":{"path":"pkg_dir"}}'
v "goamnezia task → product.id right after contract (K0 п. 6)" "t['product']['id']='goamnezia'; t['product']['dns']=[]" '{"code":"E_KEY_FIELD_VALUE","detail":{"path":"product.id"}}'
v "contract checked before product.id" "t['product']['id']='goamnezia'; t['contract']=3" '{"code":"E_CONTRACT_VERSION","detail":{"got":3,"supported":[1]}}'
v "nesting deeper than 6 → E_KEY_FORMAT payload" "t['product']['site']={'template':[[[[[1]]]]]}" '{"code":"E_KEY_FORMAT","detail":{"reason":"payload"}}'
v "nesting of 6 is still parsed (value error, not payload)" "t['product']['site']={'template':[[[1]]]}" '{"code":"E_KEY_FIELD_VALUE","detail":{"path":"product.site.template"}}'
v "goamnezia id → E_KEY_FIELD_VALUE product.id" "t['product']['id']='goamnezia'" '{"code":"E_KEY_FIELD_VALUE","detail":{"path":"product.id"}}'
v "pro + xhttp → E_KEY_COMBINATION pro_transport" "t['product']['transport']='xhttp'" '{"code":"E_KEY_COMBINATION","detail":{"rule":"pro_transport"}}'
v "pro without domain → mode_domain" "t['product']['domain']=None" '{"code":"E_KEY_COMBINATION","detail":{"rule":"mode_domain"}}'
v "lite with domain → mode_domain" "t['product']['mode']='lite'" '{"code":"E_KEY_COMBINATION","detail":{"rule":"mode_domain"}}'
v "pro with sni → mode_sni" "t['product']['sni']='auto'" '{"code":"E_KEY_COMBINATION","detail":{"rule":"mode_sni"}}'
v "duplicate user → user_dup" "t['product']['users'][1]['name']=t['product']['users'][0]['name']" '{"code":"E_KEY_COMBINATION","detail":{"rule":"user_dup"}}'
v "family 6 without addr6 → family_addr" "t['node']['addr6']=None" '{"code":"E_KEY_COMBINATION","detail":{"rule":"family_addr"}}'
v "panel_port = sub_port → port_clash" "t['product']['sub_port']=28443" '{"code":"E_KEY_COMBINATION","detail":{"rule":"port_clash"}}'
v "panel_port 62789 → port_clash" "t['product']['panel_port']=62789" '{"code":"E_KEY_COMBINATION","detail":{"rule":"port_clash"}}'
v "terms not accepted → E_TERMS_REQUIRED" "t['product']['terms']['accepted']=False" '{"code":"E_TERMS_REQUIRED","detail":{"product":"govless"}}'
task "$T/t.json" "t['product'].update(mode='lite',domain=None,site=None,sni='auto')"
check "lite + sni auto is valid" "$PY validate $T/t.json | grep -qx KI_SNI=auto"
printf '{"contract":1,"contract":1}' > "$T/dup.json"
check "duplicate key → E_KEY_FORMAT payload" "[ \"\$($PY validate $T/dup.json)\" = '{\"code\":\"E_KEY_FORMAT\",\"detail\":{\"reason\":\"payload\"}}' ]"
printf '{"contract":1.0}' > "$T/flt.json"
check "fractional number → E_KEY_FORMAT payload" "[ \"\$($PY validate $T/flt.json)\" = '{\"code\":\"E_KEY_FORMAT\",\"detail\":{\"reason\":\"payload\"}}' ]"
: > "$T/empty.json"
check "empty stdin → E_KEY_FORMAT payload" "[ \"\$($PY validate $T/empty.json)\" = '{\"code\":\"E_KEY_FORMAT\",\"detail\":{\"reason\":\"payload\"}}' ]"
python3 -I -c 'import sys; sys.stdout.write("{\"contract\":1,\"x\":\"" + "a"*70000 + "\"}")' > "$T/big.json"
check "task over 64 KiB → E_KEY_FORMAT payload" "[ \"\$($PY validate $T/big.json)\" = '{\"code\":\"E_KEY_FORMAT\",\"detail\":{\"reason\":\"payload\"}}' ]"
task "$T/t.json" "t['pkg_dir']='/other/dir'"
check "task SHA ignores pkg_dir (K0 п. 6)" "[ \"\$($PY validate $V2 | grep KI_TASK_SHA)\" = \"\$($PY validate $T/t.json | grep KI_TASK_SHA)\" ]"
task "$T/t.json" "t['product']['users'].pop()"
check "task SHA changes with the task" "[ \"\$($PY validate $V2 | grep KI_TASK_SHA)\" != \"\$($PY validate $T/t.json | grep KI_TASK_SHA)\" ]"
printf 'not json' > "$T/bad.json"
check "not JSON → E_KEY_FORMAT payload" "[ \"\$($PY validate $T/bad.json)\" = '{\"code\":\"E_KEY_FORMAT\",\"detail\":{\"reason\":\"payload\"}}' ]"

# ── 2. result builder: V2 expected K9.1 from a fake x-ui database ─────────
python3 -I - "$T/x-ui.db" <<'EOF'
import json, sqlite3, sys
con = sqlite3.connect(sys.argv[1])
con.execute("CREATE TABLE inbounds (id INTEGER PRIMARY KEY, port INTEGER, protocol TEXT, remark TEXT, settings TEXT, stream_settings TEXT)")
clients = [{"id": "11111111-1111-4111-8111-111111111111", "email": "k-2b9e4d7a-vless-v4"},
           {"id": "22222222-2222-4222-8222-222222222222", "email": "k-2b9e4d7a-vless-v6"}]
stream = {"network": "tcp", "security": "tls",
          "tlsSettings": {"serverName": "vpn.example.com", "settings": {"fingerprint": "safari"}}}
con.execute("INSERT INTO inbounds(port,protocol,remark,settings,stream_settings) VALUES (443,'vless','govless-vless-tls',?,?)",
            (json.dumps({"clients": clients}), json.dumps(stream)))
con.execute("CREATE TABLE users (id INTEGER PRIMARY KEY, username TEXT, password TEXT)")
con.execute("INSERT INTO users(username, password) VALUES ('u1', 'p1')")    # the creds file's login
con.commit()
EOF
printf 'USERNAME=u1\nPASSWORD=p1\nPORT=28443\nWEB_PATH=/abc\nURL=https://vpn.example.com:28443/abc/\nMODE=pro\n' > "$T/creds"
printf '{"mode":"pro","domain":"vpn.example.com"}' > "$T/cfg.json"
printf '{"with_exits":true,"db":"%s","config":"%s","creds":"%s","version":"1.5.0"}' "$T/x-ui.db" "$T/cfg.json" "$T/creds" > "$T/st.json"
OUT=$($PY result "$V2" ok OK - 1 0 "$T/st.json")
cmp_v2() {
    python3 -I - "$OUT" tests/keyinstall/v2_result.json "$1" <<'EOF'
import json, sys
got, exp = json.loads(sys.argv[1]), json.load(open(sys.argv[2]))
if sys.argv[3] == "replay":
    exp["changed"], exp["replayed"] = False, True
def same(e, g, path):
    if isinstance(e, str) and e in ("<секрет>", "<текст>", "<версия>"):
        return isinstance(g, str) and g != ""
    if type(e) is not type(g):
        raise SystemExit("type %s: %r vs %r" % (path, e, g))
    if isinstance(e, dict):
        if sorted(e) != sorted(g):
            raise SystemExit("keys %s: %s vs %s" % (path, sorted(e), sorted(g)))
        return all(same(e[k], g[k], path + "." + k) for k in e)
    if isinstance(e, list):
        if len(e) != len(g):
            raise SystemExit("len %s" % path)
        return all(same(a, b, "%s[%d]" % (path, i)) for i, (a, b) in enumerate(zip(e, g)))
    if e != g:
        raise SystemExit("value %s: %r vs %r" % (path, e, g))
    return True
same(exp, got, "")
EOF
}
check "V2: result equals the expected K9.1 (letter for letter)" "cmp_v2 install"
check "V2: v4 exit is vless://…@192.0.2.10:443, sni=domain" "field \"['exits'][0]['key']\" | grep -q 'vless://11111111-1111-4111-8111-111111111111@192.0.2.10:443?encryption=none&type=tcp&security=tls&sni=vpn.example.com&fp=safari&alpn=http%2F1.1&flow=xtls-rprx-vision#k-2b9e4d7a-vless-v4'"
check "V2: v6 exit uses [addr6] in the link, host without brackets" "field \"['exits'][1]['key']\" | grep -q '@\[2001:db8:10::2\]:443?' && [ \"\$(field \"['exits'][1]['host']\")\" = '\"2001:db8:10::2\"' ]"
check "V2: access is the panel login from the credentials file" "[ \"\$(field \"['access']\")\" = '[{\"kind\":\"panel\",\"url\":\"https://vpn.example.com:28443/abc/\",\"login\":\"u1\",\"password\":\"p1\"}]' ]"
OUT=$($PY result "$V2" ok OK - 0 1 "$T/st.json")
check "V2 replay: same result with changed=false, replayed=true" "cmp_v2 replay"
check "registry document for V2" "[ \"\$($PY ports $V2)\" = \"\$(python3 -I -c 'import json; r=json.load(open(\"tests/keyinstall/v2_result.json\")); print(json.dumps({\"owner\":\"govless\",\"ports\":r[\"ports\"]},separators=(\",\",\":\")))')\" ]"

# xray template: API pinned to 127.0.0.1:62789, metrics removed (K0 п. 3, stand Н-3)
python3 -I - "$T/pin.db" <<'PYEOF'
import json, sqlite3, sys
con = sqlite3.connect(sys.argv[1])
con.execute("CREATE TABLE settings(key TEXT, value TEXT)")
tpl = {"inbounds": [{"tag": "api", "listen": "0.0.0.0", "port": 10085, "protocol": "tunnel"}], "outbounds": [],
       "metrics": {"listen": "127.0.0.1:11111", "tag": "metrics_out"}}
con.execute("INSERT INTO settings VALUES ('xrayTemplateConfig', ?)", (json.dumps({"xraySetting": json.dumps(tpl)}),))
con.commit()
PYEOF
tplcheck() { sqlite3 "$T/pin.db" "select value from settings where key='xrayTemplateConfig'" | python3 -I -c 'import json,sys; t=json.load(sys.stdin); i=[x for x in t["inbounds"] if x["tag"]=="api"][0]; sys.exit(not (i["port"]==62789 and i["listen"]=="127.0.0.1" and "metrics" not in t and "outbounds" in t))'; }
check "xraytpl: stored (wrapped) template — API pinned, metrics removed, second run no-op" "[ \"\$($PY xraytpl $T/pin.db /nonexistent)\" = stored ] && [ \"\$($PY xraytpl $T/pin.db /nonexistent)\" = ok ] && tplcheck"
sqlite3 "$T/pin.db" "DELETE FROM settings"
printf '{"success":true,"msg":"","obj":{"api":{"tag":"api"},"inbounds":[{"listen":"127.0.0.1","port":62789,"protocol":"tunnel","tag":"api"}],"metrics":{"listen":"127.0.0.1:11111","tag":"metrics_out"},"outbounds":[{"tag":"direct"}]}}' > "$T/xdef.json"
check "xraytpl: no stored template — 3X-UI default stored without metrics" "[ \"\$($PY xraytpl $T/pin.db $T/xdef.json)\" = stored ] && tplcheck"
sqlite3 "$T/pin.db" "DELETE FROM settings"; : > "$T/xempty.json"
check "xraytpl: no stored template and no default from the panel → error (install fails, not silent)" "! $PY xraytpl $T/pin.db $T/xempty.json >/dev/null 2>&1"

# state file round trip with realistic values (stand Н-1: commas in pkgs_before)
mkdir -p "$T/strt"
printf '{"contract":1,"iid":"2b9e4d7a1c6f3058","task_sha256":"%s","state":"ok","mode":"pro","version":"1.5.0","ref":"main","domain":"vpn.example.com","lang":"ru","addr4":"192.0.2.10","nginx_before":"2","nginx_default":"1","cert_before":"0","le_before":"1","le_accounts_before":"1","le_log_before":"0","le_lib_before":"1","acme_before":"0","certbot_called":"1","installer_backup":"/var/lib/govless-keyinstall/installer-before","www_backup":"/var/lib/govless-keyinstall/www-before","pkgs_before":"jq,git,file,curl,openssl,python3-venv,libc++1"}' "$(printf 'a%.0s' $(seq 64))" > "$T/strt/state.json"
$PY state "$T/strt/state.json" > "$T/strt/env"; rc=$?
check "state file with several packages, backups and every field reads back (Н-1)" "[ $rc = 0 ] && grep -qx 'S_PKGS_BEFORE=jq,git,file,curl,openssl,python3-venv,libc++1' $T/strt/env && grep -qx 'S_INSTALLER_BACKUP=/var/lib/govless-keyinstall/installer-before' $T/strt/env && grep -qx S_NGINX_BEFORE=2 $T/strt/env && grep -qx S_LE_BEFORE=1 $T/strt/env && grep -qx S_ACME_BEFORE=0 $T/strt/env && grep -qx S_LEACC_BEFORE=1 $T/strt/env && grep -qx S_LELOG_BEFORE=0 $T/strt/env && grep -qx S_LELIB_BEFORE=1 $T/strt/env && grep -qx S_CERTBOT=1 $T/strt/env && [ \"\$(grep -c '^S_' $T/strt/env)\" = 21 ]"

# ── 3. CLI refusals (fake root, fake ss) ─────────────────────────────────
: > "$T/ss.txt"
OUT=$(bash "$TREE/govless.sh" --action=key-install < "$V2" 2>/dev/null); RC=$?
expect "no --json → E_USAGE rc 64" 64 E_USAGE '{}'
run_cli "$V2" key-install FAKE_UID=1000
expect "non-root → E_NOT_ROOT rc 3" 3 E_NOT_ROOT '{}'
task "$T/t.json" "t['product']['colour']='red'"; run_cli "$T/t.json" key-install
expect "CLI unknown field → rc 2" 2 E_KEY_FIELD_UNKNOWN '{"path":"product.colour"}'
check "refusal echoes task version/mode/domain, empty ports/exits/access" "[ \"\$(python3 -I -c 'import json,sys; d=json.loads(sys.argv[1]); print(d[\"version\"],d[\"mode\"],d[\"domain\"],d[\"ports\"],d[\"exits\"],d[\"access\"],d[\"changed\"],d[\"status\"])' \"\$OUT\")\" = '1.5.0 pro vpn.example.com [] [] [] False refused' ]"
task "$T/t.json" "t['contract']=2"; run_cli "$T/t.json" key-install
expect "CLI contract 2 → E_CONTRACT_VERSION rc 2" 2 E_CONTRACT_VERSION '{"got":2,"supported":[1]}'
task "$T/t.json" "t['product']['terms']['accepted']=False"; run_cli "$T/t.json" key-install
expect "CLI terms false → E_TERMS_REQUIRED rc 2" 2 E_TERMS_REQUIRED '{"product":"govless"}'
task "$T/t.json" "t['product']['transport']='xhttp'"; run_cli "$T/t.json" key-install
expect "CLI pro+xhttp → E_KEY_COMBINATION rc 2" 2 E_KEY_COMBINATION '{"rule":"pro_transport"}'
run_cli "$V2" key-install
expect "no package on node → E_PKG_MISSING govless-xui" 3 E_PKG_MISSING '{"name":"govless-xui"}'
printf '#!/bin/bash\n[ "${1:-}" = "-m" ] && { echo aarch64; exit 0; }\nexec /usr/bin/uname "$@"\n' > "$T/bin/uname"
run_cli "$T/v2pkg.json" key-install
expect "no 3X-UI archive for arm64 → E_ARCH_UNSUPPORTED (not E_UNSUPPORTED, K0 п. 7)" 3 E_ARCH_UNSUPPORTED '{"arch":"arm64"}'
printf '#!/bin/bash\n[ "${1:-}" = "-m" ] && { echo x86_64; exit 0; }\nexec /usr/bin/uname "$@"\n' > "$T/bin/uname"
printf 'tampered' >> "$PKG/govless-xui/x-ui-linux-amd64.tar.gz"
run_cli "$T/v2pkg.json" key-install
expect "tampered 3X-UI archive → E_PKG_CHECKSUM" 3 E_PKG_CHECKSUM '{"name":"govless-xui"}'
cp "$T/xui.orig" "$PKG/govless-xui/x-ui-linux-amd64.tar.gz"
mv "$PKG/site-template" "$PKG/site.off"; run_cli "$T/v2pkg.json" key-install
expect "pro without site-template → E_PKG_MISSING site-template" 3 E_PKG_MISSING '{"name":"site-template"}'
mv "$PKG/site.off" "$PKG/site-template"
# K0 п. 10: .template-id — one line, the id by K3.4, the ordered one unless "random".
pk() {   # pk <task> → pkgcheck output
    rm -rf "$T/pkw"; mkdir -p "$T/pkw"
    KI_ARCH=amd64 $PY pkgcheck "$1" "$TREE" "$T/pkw" 2>/dev/null
}
TID="$PKG/site-template/.template-id"
SITE_MISS='{"code":"E_PKG_MISSING","detail":{"name":"site-template"}}'
tid_refused() { [ "$(pk "$T/v2pkg.json")" = "$SITE_MISS" ]; }
mv "$TID" "$T/tid.off"
check ".template-id missing → E_PKG_MISSING site-template" tid_refused
run_cli "$T/v2pkg.json" key-install
expect "… via the CLI: rc 3, before any change" 3 E_PKG_MISSING '{"name":"site-template"}'
check "… nothing on the node: no state, no installer dir" "[ ! -e '$T/state' ] && [ ! -e '$T/installer' ]"
ln -s "$T/tid.off" "$TID"; check ".template-id a symlink → refused" tid_refused; rm -f "$TID"
mkdir "$TID"; check ".template-id a directory → refused" tid_refused; rmdir "$TID"
printf 'startbootstrap-agency\nsecond\n' > "$TID"; check ".template-id with two lines → refused" tid_refused
printf 'startbootstrap-agency\n\n' > "$TID"; check ".template-id with an empty second line → refused" tid_refused
printf 'startbootstrap-agency\r\n' > "$TID"; check ".template-id with CRLF → refused" tid_refused
printf 'Start Bootstrap\n' > "$TID"; check ".template-id not by K3.4 → refused" tid_refused
printf '%s\n' "$(printf 'a%.0s' $(seq 65))" > "$TID"; check ".template-id of 65 chars → refused" tid_refused
: > "$TID"; check "empty .template-id → refused" tid_refused
printf 'startbootstrap-agency' > "$TID"
check ".template-id without a final newline, site random → accepted, id for the menu" "pk '$T/v2pkg.json' | grep -qx KI_SITE_ID=startbootstrap-agency"
task "$T/v2id.json" "t['pkg_dir']='$PKG'; t['product']['site']={'template':'startbootstrap-agency'}"
check "ordered id = .template-id → accepted" "pk '$T/v2id.json' | grep -qx KI_SITE_ID=startbootstrap-agency"
task "$T/v2id.json" "t['pkg_dir']='$PKG'; t['product']['site']={'template':'other-site'}"
check "ordered id ≠ .template-id → E_PKG_MISSING site-template" "[ \"\$(pk '$T/v2id.json')\" = '$SITE_MISS' ]"
rm -f "$T/tid.off"; printf 'startbootstrap-agency\n' > "$TID"
printf 'LISTEN 0 511 0.0.0.0:443 0.0.0.0:* users:(("nginx",pid=1,fd=6))\n' > "$T/ss.txt"
run_cli "$T/v2pkg.json" key-install
expect "TCP 443 held by nginx → E_PORT_BUSY rc 3" 3 E_PORT_BUSY '{"product":"govless","proto":"tcp","port":443,"holder":"nginx"}'
printf 'UNCONN 0 0 0.0.0.0:443 0.0.0.0:*\nLISTEN 0 4096 [::]:28443 [::]:* users:(("openvpn",pid=2,fd=3))\n' > "$T/ss.txt"
run_cli "$T/v2pkg.json" key-install
expect "panel_port busy → E_PORT_BUSY with holder" 3 E_PORT_BUSY '{"product":"govless","proto":"tcp","port":28443,"holder":"openvpn"}'
: > "$T/ss.txt"; mkdir -p "$T/ports"
printf '{"owner":"goamnezia","ports":[{"proto":"udp","port":443,"bind":"public","role":"awg","note":"awg2"}]}' > "$T/ports/goamnezia.json"
printf '{"owner":"kaskad-node","ports":[{"proto":"tcp","port":28444,"bind":"public","role":"ssh-hop","note":""}]}' > "$T/ports/kaskad-node.json"
run_cli "$T/v2pkg.json" key-install
expect "port only in registry K11.2 → E_PORT_BUSY holder = owner (UDP 443 of goAmnezia is fine)" 3 E_PORT_BUSY '{"product":"govless","proto":"tcp","port":28444,"holder":"kaskad-node"}'
rm -f "$T/ports/kaskad-node.json"
mkdir -p "$T/installer"; touch "$T/installer/govless.sh"
run_cli "$T/v2pkg.json" key-install
expect "non-empty installer dir in /opt → E_PRODUCT_PRESENT (any trace)" 3 E_PRODUCT_PRESENT '{"product":"govless","version":null,"mode":null}'
rm -rf "$T/installer"
mkdir -p "$T/opt"; printf '{"mode":"lite","version":"1.4.8"}' > "$T/opt/config.json"
run_cli "$T/v2pkg.json" key-install
expect "goVLESS already installed (menu) → E_PRODUCT_PRESENT" 3 E_PRODUCT_PRESENT '{"product":"govless","version":"1.4.8","mode":"lite"}'
rm -f "$T/opt/config.json"

# state file of an earlier key install
SHA=$($PY validate "$T/v2pkg.json" | sed -n 's/^KI_TASK_SHA=//p')
state() { mkdir -p "$T/state"; printf '{"contract":1,"iid":"%s","task_sha256":"%s","state":"%s","mode":"pro","version":"1.4.8","ref":"main","domain":"vpn.example.com","lang":"en","addr4":"192.0.2.10","nginx_before":"0","nginx_default":"0","cert_before":"0","installer_backup":"","www_backup":"","pkgs_before":""}\n' "$1" "$2" "$3" > "$T/state/state.json"; }
state 2b9e4d7a1c6f3058 0000000000000000000000000000000000000000000000000000000000000000 ok
run_cli "$T/v2pkg.json" key-install
expect "same iid, other task → E_IID_CONFLICT rc 2" 2 E_IID_CONFLICT '{"iid":"2b9e4d7a1c6f3058"}'
state 2b9e4d7a1c6f3058 "$SHA" installing
run_cli "$T/v2pkg.json" key-install
expect "same iid, install not finished → E_ROLLBACK_PENDING" 3 E_ROLLBACK_PENDING '{"iid":"2b9e4d7a1c6f3058"}'
state 7f3a9c21d4e85b60 "$SHA" rollback_failed
run_cli "$T/v2pkg.json" key-install
expect "another key's rollback unfinished → E_ROLLBACK_PENDING with its iid" 3 E_ROLLBACK_PENDING '{"iid":"7f3a9c21d4e85b60"}'
state 7f3a9c21d4e85b60 "$SHA" ok
run_cli "$T/v2pkg.json" key-install
expect "installed by another key → E_PRODUCT_PRESENT" 3 E_PRODUCT_PRESENT '{"product":"govless","version":"1.4.8","mode":"pro"}'

# key-rollback
printf '{"contract":1,"iid":"2b9e4d7a1c6f3058","id":"govless"}' > "$T/rb.json"
run_cli "$T/rb.json" key-rollback
expect "rollback of another iid → E_IID_CONFLICT" 2 E_IID_CONFLICT '{"iid":"2b9e4d7a1c6f3058"}'
rm -rf "$T/state"
run_cli "$T/rb.json" key-rollback
expect "rollback with nothing installed → OK, changed false" 0 OK '{}'
check "… and changed=false, status ok" "[ \"\$(field \"['changed']\")\" = false ] && [ \"\$(field \"['status']\")\" = '\"ok\"' ]"
mkdir -p "$T/opt"; printf '{"mode":"pro","version":"1.4.8"}' > "$T/opt/config.json"
run_cli "$T/rb.json" key-rollback
expect "rollback of a menu-installed goVLESS → E_IID_CONFLICT (not ours)" 2 E_IID_CONFLICT '{"iid":"2b9e4d7a1c6f3058"}'
rm -f "$T/opt/config.json"
# A state file that cannot be read is never "nothing to roll back" (Н-28).
mkdir -p "$T/state"; printf '{"iid":' > "$T/state/state.json"
run_cli "$T/rb.json" key-rollback
expect "rollback with a broken state file → E_INTERNAL rc 1, not OK" 1 E_INTERNAL '{}'
run_cli "$T/v2pkg.json" key-install
expect "install with a broken state file → E_INTERNAL rc 1 (the state is not overwritten)" 1 E_INTERNAL '{}'
check "… the state file is left as it was" "[ \"\$(cat '$T/state/state.json')\" = '{\"iid\":' ]"
printf '{"contract":1,"state":"rollback_failed"}\n' > "$T/state/state.json"
run_cli "$T/rb.json" key-rollback
expect "rollback with a state file without an iid → E_INTERNAL rc 1" 1 E_INTERNAL '{}'
rm -rf "$T/state"
# Outside the test mode (GOVLESS_KI_TEST=1, not root) the path overrides are
# dropped: a broken state file at the overridden path is seen only in test mode.
mkdir -p "$T/gate-state"; printf '{"iid":' > "$T/gate-state/state.json"
gate() {
    OUT=$(env PATH="$T/bin:$PATH" GOVLESS_KI_STATE_DIR="$T/gate-state" GOVLESS_KI_LOCK="$T/gate-lock" \
          GOVLESS_KI_RUN="$T" "$@" bash "$TREE/govless.sh" --action=key-rollback --json < "$T/rb.json" 2>/dev/null); RC=$?
}
gate GOVLESS_KI_TEST=1
check "test mode: path overrides count (the broken state there → E_INTERNAL)" "[ \"\$(field \"['code']\")\" = '\"E_INTERNAL\"' ] && [ -e '$T/gate-lock' ]"
rm -f "$T/gate-lock"   # kept on purpose while a state file is there
gate
check "without GOVLESS_KI_TEST=1 the path overrides are ignored (that state is not seen)" "[ \"\$(field \"['code']\")\" != '\"E_INTERNAL\"' ] && one_line && [ ! -e '$T/gate-lock' ]"
gate GOVLESS_KI_TEST=0
check "… nor with GOVLESS_KI_TEST=0" "[ \"\$(field \"['code']\")\" != '\"E_INTERNAL\"' ] && one_line"
rm -rf "$T/gate-state" "$T/gate-lock"
check "W_LEFT names certbot's dirs exactly dir:/var/log/letsencrypt, dir:/var/lib/letsencrypt (K0 п. 11)" "grep -qF 'KI_LELOG_DIR=\"\${GOVLESS_KI_LELOG_DIR:-/var/log/letsencrypt}\"' lib/keyinstall.sh && grep -qF 'KI_LELIB_DIR=\"\${GOVLESS_KI_LELIB_DIR:-/var/lib/letsencrypt}\"' lib/keyinstall.sh && grep -qF 'KI_WLEFT_EXTRA+=(\"dir:\$KI_LELOG_DIR\")' lib/keyinstall.sh && grep -qF 'KI_WLEFT_EXTRA+=(\"dir:\$KI_LELIB_DIR\")' lib/keyinstall.sh"
check "remove_everything keeps our command, its code and the key-install state for a key rollback (K0 п. 11)" "grep -qF 'local keep_self=\"\${KI_RM_KEEP_SELF:-0}\"' lib/xui.sh && grep -qF '[ \"\$keep_self\" = 1 ] || rm -rf /opt/govless-installer' lib/xui.sh && grep -qF '[ \"\$keep_self\" = 1 ] || rm -f /usr/local/bin/govless' lib/xui.sh && grep -qF '[ \"\$keep_self\" = 1 ] || rm -rf \"\${KI_STATE_DIR:-/var/lib/govless-keyinstall}\"' lib/xui.sh && [ \"\$(awk '/^remove_everything\\(\\)/,/^}/' lib/xui.sh | grep -cE 'opt/govless-installer|bin/govless( |\$)|govless-keyinstall')\" = 3 ] && grep -qF 'KI_RM_KEEP_SELF=1 remove_everything' lib/keyinstall.sh"
printf '{"contract":2,"iid":"2b9e4d7a1c6f3058","id":"govless"}' > "$T/rb2.json"; run_cli "$T/rb2.json" key-rollback
expect "rollback contract 2 → E_CONTRACT_VERSION" 2 E_CONTRACT_VERSION '{"got":2,"supported":[1]}'
printf '{"contract":1,"iid":"2b9e4d7a1c6f3058","id":"govless","x":1}' > "$T/rb3.json"; run_cli "$T/rb3.json" key-rollback
expect "rollback unknown field → E_KEY_FIELD_UNKNOWN" 2 E_KEY_FIELD_UNKNOWN '{"path":"x"}'
printf '{"contract":1,"iid":"2b9e4d7a1c6f3058","id":"goamnezia"}' > "$T/rb4.json"; run_cli "$T/rb4.json" key-rollback
expect "rollback of another product → E_KEY_FIELD_VALUE id" 2 E_KEY_FIELD_VALUE '{"path":"id"}'

# no python3 on the node → E_OS_UNSUPPORTED (K0 п. 6)
mkdir -p "$T/nopy"
for d in /bin /usr/bin; do
    for f in "$d"/*; do case "${f##*/}" in python*) continue ;; esac
        [ -e "$T/nopy/${f##*/}" ] || [ -L "$T/nopy/${f##*/}" ] || ln -s "$f" "$T/nopy/${f##*/}"; done
done
OUT=$(env PATH="$T/nopy" "$BASH" "$TREE/govless.sh" --action=key-install --json < "$V2" 2>/dev/null); RC=$?
check "no python3 → E_OS_UNSUPPORTED rc 3, one JSON line" "[ $RC = 3 ] && one_line && [ \"\$(field \"['code']\")\" = '\"E_OS_UNSUPPORTED\"' ] && keys_ok"

# ── 3b. whole install flow on stubs ──────────────────────────────────────
# shellcheck source=tests/keyinstall/secret_tests.sh
source tests/keyinstall/secret_tests.sh
# shellcheck source=tests/keyinstall/flow_tests.sh
source tests/keyinstall/flow_tests.sh
# shellcheck source=tests/keyinstall/user_tests.sh
source tests/keyinstall/user_tests.sh

# ── 4. bootstrap GOVLESS_LOCAL_TREE ──────────────────────────────────────
OUT=$(env PATH="$T/bin:$PATH" FAKE_UID=1000 GOVLESS_LOCAL_TREE="$TREE" bash bootstrap.sh --action=key-install --json < "$V2" 2>/dev/null); RC=$?
expect "bootstrap LOCAL_TREE runs the package tree, stdout = one JSON line" 3 E_NOT_ROOT '{}'
env GOVLESS_LOCAL_TREE="$TREE" bash bootstrap.sh </dev/null >/dev/null 2>&1; rc=$?
check "bootstrap LOCAL_TREE without --action → rc 64, menu is not started" "[ $rc = 64 ]"
env GOVLESS_LOCAL_TREE="$T/nowhere" bash bootstrap.sh --action=key-install --json </dev/null >/dev/null 2>&1; rc=$?
check "bootstrap LOCAL_TREE pointing nowhere → rc 64" "[ $rc = 64 ]"

# ── 5. static pins ───────────────────────────────────────────────────────
check "gopack.json: id, version = GOVLESS_VERSION, contract [1], modes, family6, deps v3.x + sha256" \
    "python3 -I -c 'import json,re,sys; g=json.load(open(\"gopack.json\")); v=re.search(r\"GOVLESS_VERSION=\\\"([^\\\"]+)\\\"\", open(\"lib/common.sh\").read()).group(1); d=g[\"deps\"][0]; sys.exit(not (g[\"id\"]==\"govless\" and g[\"version\"]==v and g[\"contract\"]==[1] and sorted(g[\"modes\"])==[\"lite\",\"pro\"] and \"family6\" in g[\"features\"] and d[\"name\"]==\"govless-xui\" and re.match(r\"^v3\\.[0-9]+\\.[0-9]+$\", d.get(\"tag\",\"\")) and re.match(r\"^[0-9a-f]{64}$\", d[\"sha256\"][\"amd64\"])))'"
check "gopack.json: caps key-user-add, key-user-del (U1)" "python3 -I -c 'import json,sys; sys.exit(json.load(open(\"gopack.json\")).get(\"caps\")!=[\"key-user-add\",\"key-user-del\"])'"
check "gopack.sha256 and docs/terms.*.txt are current" "bash tools/gopack_build.sh --check >/dev/null"
check "key install never prints panel secrets to stderr (show_credentials not called)" "! grep -q 'show_credentials' lib/keyinstall.sh"
check "phase-a CTL_ONLY: no bot, cloudflared, webapp units" "grep -q 'CTL_ONLY' phase-a/systemd/install/install_phase_a.sh && grep -q 'BASE_UNITS=(govlessctl.service govless-audit-prune.service govless-audit-prune.timer)' phase-a/systemd/install/install_phase_a.sh"
check "install_3xui takes the packaged archive and the task's panel port" "grep -q 'XUI_LOCAL_TARBALL' lib/xui.sh && grep -q 'XUI_PANEL_PORT' lib/xui.sh"
check "lite panel cert by key is self-signed (no acme.sh)" "grep -q 'GOVLESS_PANEL_CERT_SELFSIGNED' lib/xui.sh && grep -q 'GOVLESS_PANEL_CERT_SELFSIGNED=1 configure_panel_tls' lib/keyinstall.sh"

echo
echo "keyinstall: ${PASS} passed, ${FAILS} failed"
[ "$FAILS" = 0 ]
