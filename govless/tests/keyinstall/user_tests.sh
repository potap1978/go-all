# shellcheck shell=bash
# goVLESS — Copyright (c) 2025-2026 potap1978. All rights reserved.
# Licensed under the goVLESS Source-Available License (see the LICENSE file).
# Redistribution, mirroring, or republishing in any form — whole or partial,
# modified or not — is prohibited without prior written permission.
#
# key-user-add / key-user-del (U1) on stubs (user_driver.sh): a goVLESS put by
# hand — Reality inbound on :443 with a person's own client — and a fake panel.
# Sourced by test_keyinstall.sh, uses its helpers: T, TREE, check, field.
if [ "${BASH_SOURCE[0]}" = "$0" ]; then
    exec "${BASH:-bash}" "$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)/test_keyinstall.sh" --only=user_tests.sh
fi

U="$T/ux"; mkdir -p "$U/bin" "$U/run"
# The panel API as 3X-UI v3 (/panel/api/clients/…) or v2 ($U/v2panel: 404 there,
# /panel/api/inbounds/… instead). Every argv is logged; the URL comes on stdin.
cat > "$U/bin/curl" <<'EOF'
#!/usr/bin/env python3
import json, os, re, sqlite3, sys
from urllib.parse import unquote
U = os.environ["T"]
a = sys.argv[1:]
open(os.path.join(U, "curl-argv"), "a").write(" ".join(a) + "\n")
cfg = sys.stdin.read() if "-K" in a else ""
url = re.search(r'^url = "(.*)"$', cfg, re.M).group(1)
out = a[a.index("-o") + 1]
body, form = None, {}
for i, x in enumerate(a):
    if x == "--data-binary":
        body = json.load(open(a[i + 1][1:]))
    elif x == "--data-urlencode":
        k, _, v = a[i + 1].partition("@") if "@" in a[i + 1] and "=" not in a[i + 1] else (None, None, None)
        if k:
            form[k] = open(v).read()
        else:
            k, _, v = a[i + 1].partition("=")
            form[k] = v
path = url.split("/pp", 1)[1]
v2 = os.path.exists(os.path.join(U, "v2panel"))
con = sqlite3.connect(os.path.join(U, "x-ui.db"))
has_ctbl = bool(con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='clients'").fetchone())
rows = {ib: json.loads(s) for ib, s in con.execute("SELECT id, settings FROM inbounds")}
emails = {c["email"] for s in rows.values() for c in s.get("clients", [])}
if has_ctbl:
    emails |= {r[0] for r in con.execute("SELECT email FROM clients")}
def save():
    for ib, s in rows.items():
        con.execute("UPDATE inbounds SET settings=? WHERE id=?", (json.dumps(s), ib))
    con.commit()
def add(ib, c):
    if c["email"] in emails or os.path.exists(os.path.join(U, "add-fail")):
        return False
    rows[ib]["clients"].append(c)
    if has_ctbl:
        con.execute("INSERT INTO clients(id, email) VALUES(?, ?)", (c["id"], c["email"]))
    save(); return True
code, ok = 200, False
if path == "/panel/api/clients/add":
    if v2: code = 404
    else: ok = add(body["inboundIds"][0], body["client"])
elif path == "/panel/api/inbounds/addClient":
    ok = add(int(form["id"]), json.loads(form["settings"])["clients"][0])
elif path.startswith("/panel/api/clients/del/"):
    if v2: code = 404
    else:
        e = unquote(path.rsplit("/", 1)[1])
        for s in rows.values():
            n = len(s["clients"]); s["clients"] = [c for c in s["clients"] if c["email"] != e]
            ok = ok or len(s["clients"]) != n
        if has_ctbl:
            cur = con.execute("DELETE FROM clients WHERE email=?", (e,))
            ok = ok or (cur.rowcount > 0)
        save()
elif re.match(r"^/panel/api/inbounds/\d+/delClient/", path):
    ib, cid = int(path.split("/")[4]), path.rsplit("/", 1)[1]
    n = len(rows[ib]["clients"]); rows[ib]["clients"] = [c for c in rows[ib]["clients"] if c["id"] != cid]
    ok = len(rows[ib]["clients"]) != n; save()
else:
    code = 404
open(out, "w").write(json.dumps({"success": ok, "msg": ""}))
sys.stdout.write(str(code))
EOF
# `ip -j addr show`: this server's addresses — two public of each family, a private one.
cat > "$U/bin/ip" <<'EOF'
#!/bin/bash
[ "$*" = "-j addr show" ] || exit 1
echo '[{"ifname":"lo","addr_info":[{"family":"inet","local":"127.0.0.1"}]},{"ifname":"eth0","addr_info":[{"family":"inet","local":"192.0.2.10"},{"family":"inet","local":"192.0.2.20"},{"family":"inet","local":"10.0.0.5"},{"family":"inet6","local":"2001:db8::10"},{"family":"inet6","local":"2001:db8::20"},{"family":"inet6","local":"fe80::1"}]}]'
EOF
chmod +x "$U/bin/curl" "$U/bin/ip"
tail4() { printf '%s' "$1" | shasum -a 256 | cut -c1-4; }   # U1.2: name tail of an address

# A goVLESS put by hand: Reality, xray on :443, the person's client "alice".
u_node() {
    rm -f "$U/x-ui.db" "$U/v2panel" "$U/add-fail" "$U/login-fail" "$U/curl-argv"
    sqlite3 "$U/x-ui.db" "CREATE TABLE users(username TEXT, password TEXT);
        INSERT INTO users VALUES('admin1','x');
        CREATE TABLE settings(key TEXT, value TEXT);
        INSERT INTO settings VALUES('webPort','2053'),('webBasePath','/pp/');
        CREATE TABLE inbounds(id INTEGER PRIMARY KEY, port INTEGER, protocol TEXT, remark TEXT, settings TEXT, stream_settings TEXT);
        INSERT INTO inbounds VALUES(1,8443,'vless','other','{\"clients\":[]}','{}');
        INSERT INTO inbounds VALUES(7,443,'vless','govless-reality',
          '{\"clients\":[{\"id\":\"11111111-2222-4333-8444-555555555555\",\"email\":\"alice\",\"flow\":\"xtls-rprx-vision\"}]}',
          '{\"network\":\"tcp\",\"security\":\"reality\",\"realitySettings\":{\"dest\":\"www.example.com:443\",\"shortIds\":[\"ab12\"],\"settings\":{\"publicKey\":\"pubkey\",\"fingerprint\":\"firefox\"}}}');"
    printf 'USERNAME=admin1\nPASSWORD=secret1\nPORT=2053\nWEB_PATH=/pp/\n' > "$U/creds"
    printf '{"mode":"lite","mask_domain":"www.example.com"}\n' > "$U/config.json"
}
# ucall <add|del> <stdin-json> [env…] → $OUT, $ERR, $RC
ucall() {
    local kind="$1" in="$2"; shift 2
    printf '%s' "$in" > "$U/in.json"
    OUT=$(env PATH="$U/bin:$T/bin:$PATH" T="$U" GOVLESS_DIR="$U/opt" GOVLESS_CONFIG="$U/config.json" \
          GOVLESS_KI_STATE_DIR="$U/state" GOVLESS_KI_LOCK="$U/lock" GOVLESS_KI_RUN="$U/run" GOVLESS_KI_TEST=1 "$@" \
          bash tests/keyinstall/user_driver.sh "$TREE" "--action=key-user-$kind" --json < "$U/in.json" 2>"$U/err")
    RC=$?; ERR=$(cat "$U/err")
}
uexpect() {   # uexpect <name> <rc> <ok> <code> [detail-json]
    local good=1
    [ "$RC" = "$2" ] && [ "$(field "['ok']")" = "$3" ] && [ "$(field "['code']")" = "\"$4\"" ] || good=0
    [ -z "${5:-}" ] || [ "$(field "['detail']")" = "$5" ] || good=0
    [ "$(printf '%s\n' "$OUT" | wc -l | tr -d ' ')" = 1 ] || good=0
    if [ $good = 1 ]; then pass "$1"; else fail "$1 (rc=$RC out=$OUT)"; fi
}
uclients() { sqlite3 "$U/x-ui.db" "select settings from inbounds where id=7" | python3 -I -c 'import json,sys; print(",".join(c["email"] for c in json.load(sys.stdin)["clients"]))'; }
A4='"addr4":"192.0.2.10","addr6":"2001:db8::10"'
N4=k-7f3a9c21-vless-v4; N6=k-7f3a9c21-vless2-v6

u_node
ucall add "{\"contract\":1,\"users\":[{\"name\":\"$N4\",\"family\":4},{\"name\":\"$N6\",\"family\":6,\"profile\":null}],$A4}"
uexpect "user-add on a goVLESS put by hand: rc 0, ok, OK" 0 true OK '{}'
ADD1="$OUT"
check "user-add: two exits, K9.1 fields, new (existed=false), changed" "[ \"\$(field \"['exits'][1]['name']\")\" = '\"$N6\"' ] && python3 -I -c 'import json,sys; d=json.loads(sys.argv[1]); e=d[\"exits\"]; sys.exit(not (d[\"changed\"] is True and len(e)==2 and all(sorted(x)==[\"addr\",\"existed\",\"family\",\"format\",\"host\",\"key\",\"kind\",\"line\",\"name\",\"port\",\"profile\",\"transport\"] and x[\"addr\"]==x[\"host\"] and x[\"existed\"] is False and x[\"kind\"]==\"vless\" and x[\"format\"]==\"uri\" and x[\"port\"]==443 for x in e)))' \"\$OUT\""
check "user-add: v4 key on addr4, v6 on [addr6], Reality from the inbound" "python3 -I -c 'import json,sys; e=json.loads(sys.argv[1])[\"exits\"]; sys.exit(not (e[0][\"host\"]==\"192.0.2.10\" and \"@192.0.2.10:443?\" in e[0][\"key\"] and e[1][\"host\"]==\"2001:db8::10\" and \"@[2001:db8::10]:443?\" in e[1][\"key\"] and \"security=reality&pbk=pubkey&fp=firefox&sni=www.example.com&sid=ab12\" in e[0][\"key\"] and \"flow=xtls-rprx-vision\" in e[0][\"key\"] and e[0][\"key\"].endswith(\"#$N4\")))' \"\$OUT\""
check "user-add: clients in the inbound on :443, the person's alice kept" "[ \"\$(uclients)\" = 'alice,$N4,$N6' ]"
check "user-add: the uuid in the key is the client's in the panel" "python3 -I -c 'import json,sqlite3,sys; k=json.loads(sys.argv[1])[\"exits\"][0][\"key\"]; u=k.split(\"//\")[1].split(\"@\")[0]; s=json.loads(sqlite3.connect(sys.argv[2]).execute(\"select settings from inbounds where id=7\").fetchone()[0]); sys.exit(not any(c[\"id\"]==u and c[\"email\"]==sys.argv[3] for c in s[\"clients\"]))' \"\$OUT\" '$U/x-ui.db' $N4"
check "user-add: v3 endpoint, client uuid and panel path not in curl's argv" "grep -q 'data-binary @' '$U/curl-argv' && ! grep -q '/pp' '$U/curl-argv' && ! grep -Eq '[0-9a-f]{8}-[0-9a-f]{4}-' '$U/curl-argv'"
check "user-add: keys not on stderr, no work dir left, lock file gone" "! grep -q 'vless://' '$U/err' && [ -z \"\$(ls -A '$U/run')\" ] && [ ! -e '$U/lock' ]"

rm -f "$U/curl-argv"
ucall add "{\"contract\":1,\"users\":[{\"name\":\"$N4\",\"family\":4}],$A4}"
uexpect "user-add again: rc 0, OK" 0 true OK '{}'
check "… the same key, existed=true, changed=false, no second client, panel not called" "[ \"\$(field \"['exits'][0]['key']\")\" = \"\$(jget \"['exits'][0]['key']\" \"\$ADD1\")\" ] && [ \"\$(field \"['exits'][0]['existed']\")\" = true ] && [ \"\$(field \"['changed']\")\" = false ] && [ \"\$(uclients)\" = 'alice,$N4,$N6' ] && [ ! -e '$U/curl-argv' ]"

ucall add "{\"contract\":1,\"users\":[{\"name\":\"alice\",\"family\":4}],$A4}"
uexpect "user-add of a name not of K15 (the person's alice): rc 2, E_KEY_FIELD_VALUE, nothing changed" 2 false E_KEY_FIELD_VALUE '{"path":"users[0].name"}'
check "… alice's key not given out" "! printf '%s' \"\$OUT\" | grep -q 11111111-2222"
ucall add "{\"contract\":1,\"users\":[{\"name\":\"$N6\",\"family\":6}],\"addr4\":\"192.0.2.10\",\"addr6\":null}"
uexpect "user-add v6 on a node without addr6: rc 3, E_UNSUPPORTED feature:family6" 3 false E_UNSUPPORTED '{"product":"govless","what":"feature:family6"}'
ucall add "{\"contract\":1,\"users\":[{\"name\":\"$N4\",\"family\":4,\"profile\":\"awg2\"}],$A4}"
uexpect "user-add with a profile: rc 3, E_UNSUPPORTED feature:profile" 3 false E_UNSUPPORTED '{"product":"govless","what":"feature:profile"}'
ucall add "{\"contract\":1,\"users\":[{\"name\":\"$N4\",\"family\":4},{\"name\":\"$N4\",\"family\":4}],$A4}"
uexpect "user-add with a name twice: rc 2, E_KEY_COMBINATION user_dup" 2 false E_KEY_COMBINATION '{"rule":"user_dup"}'
ucall add "{\"contract\":1,\"users\":[{\"name\":\"$N4\",\"family\":4}],$A4,\"x\":1}"
uexpect "user-add with an unknown field: rc 2, E_KEY_FIELD_UNKNOWN" 2 false E_KEY_FIELD_UNKNOWN '{"path":"x"}'
ucall add "{\"contract\":2,\"users\":[{\"name\":\"$N4\",\"family\":4}],$A4}"
uexpect "user-add of contract 2: rc 2, E_CONTRACT_VERSION" 2 false E_CONTRACT_VERSION
ucall add "{\"contract\":1,\"users\":[{\"name\":\"$N4\",\"family\":4,\"pad\":\"$(head -c 4100 /dev/zero | tr '\0' a)\"}],$A4}"
uexpect "user-add over 4 KiB: rc 2, E_KEY_FORMAT" 2 false E_KEY_FORMAT
ucall add "{\"contract\":1,\"users\":[{\"name\":\"$N4\",\"family\":4}],$A4}" FAKE_UID=1000
uexpect "user-add not as root: rc 3, E_NOT_ROOT" 3 false E_NOT_ROOT
check "… exits [] in a refusal" "[ \"\$(field \"['exits']\")\" = '[]' ]"
mv "$U/x-ui.db" "$U/x-ui.db.off"
ucall add "{\"contract\":1,\"users\":[{\"name\":\"$N4\",\"family\":4}],$A4}"
uexpect "user-add without goVLESS on the node: rc 3, E_PRODUCT_MISSING" 3 false E_PRODUCT_MISSING '{"product":"govless"}'
mv "$U/x-ui.db.off" "$U/x-ui.db"
N3=k-7f3a9c21-vless3-v4
touch "$U/login-fail"
ucall add "{\"contract\":1,\"users\":[{\"name\":\"$N3\",\"family\":4}],$A4}"
uexpect "user-add when the panel login fails: rc 4, E_INSTALL_FAILED step panel, nothing changed" 4 false E_INSTALL_FAILED '{"product":"govless","step":"panel"}'
check "… changed=false, no client added, panel password not reset" "[ \"\$(field \"['changed']\")\" = false ] && [ \"\$(uclients)\" = 'alice,$N4,$N6' ] && grep -q '^PASSWORD=secret1$' '$U/creds'"
rm -f "$U/login-fail"; touch "$U/add-fail"
ucall add "{\"contract\":1,\"users\":[{\"name\":\"$N3\",\"family\":4}],$A4}"
uexpect "user-add the panel refuses: rc 4, E_INSTALL_FAILED step user-add" 4 false E_INSTALL_FAILED '{"product":"govless","step":"user-add"}'
rm -f "$U/add-fail"; touch "$U/v2panel"
ucall add "{\"contract\":1,\"users\":[{\"name\":\"$N3\",\"family\":4}],$A4}"
uexpect "user-add on a 3X-UI v2 panel (inbound addClient): rc 0, OK" 0 true OK '{}'
check "… the client is in the inbound, uuid not in argv" "[ \"\$(uclients)\" = 'alice,$N4,$N6,$N3' ] && grep -q 'settings@' '$U/curl-argv' && ! grep -Eq '[0-9a-f]{8}-[0-9a-f]{4}-' '$U/curl-argv'"
rm -f "$U/v2panel"

# U1.1/U1.2: an exit on another address of this server; the name tail = its hash.
X4="k-7f3a9c21-vless-v4-$(tail4 192.0.2.20)"; X6="k-7f3a9c21-vless-v6-$(tail4 2001:db8::20)"
ucall add "{\"contract\":1,\"users\":[{\"name\":\"$X4\",\"family\":4,\"addr\":\"192.0.2.20\"},{\"name\":\"$X6\",\"family\":6,\"addr\":\"2001:db8::20\"}],$A4}"
uexpect "user-add on other addresses of the server (U1.1): rc 0, OK" 0 true OK '{}'
check "… key, host and addr are the given address, new clients" "python3 -I -c 'import json,sys; e=json.loads(sys.argv[1])[\"exits\"]; sys.exit(not (e[0][\"addr\"]==e[0][\"host\"]==\"192.0.2.20\" and \"@192.0.2.20:443?\" in e[0][\"key\"] and e[1][\"addr\"]==\"2001:db8::20\" and \"@[2001:db8::20]:443?\" in e[1][\"key\"] and not e[0][\"existed\"]))' \"\$OUT\" && [ \"\$(uclients)\" = 'alice,$N4,$N6,$N3,$X4,$X6' ]"
ucall add "{\"contract\":1,\"users\":[{\"name\":\"$N4\",\"family\":4,\"addr\":\"192.0.2.10\"}],$A4}"
uexpect "user-add with addr = the main address, no tail: rc 0, OK (existed)" 0 true OK '{}'
ucall add "{\"contract\":1,\"users\":[{\"name\":\"k-7f3a9c21-vless-v4\",\"family\":4,\"addr\":\"198.51.100.7\"}],\"addr4\":\"198.51.100.7\",\"addr6\":null}"
uexpect "user-add on the main address not on an interface (NAT): rc 0, OK" 0 true OK '{}'
for bad in 192.0.2.99 10.0.0.5 2001:db8::10; do
    ucall add "{\"contract\":1,\"users\":[{\"name\":\"k-7f3a9c21-vless-v4-$(tail4 $bad)\",\"family\":4,\"addr\":\"$bad\"}],$A4}"
    uexpect "user-add with addr $bad (not this server's / private / not v4): rc 2, E_KEY_FIELD_VALUE field addr" 2 false E_KEY_FIELD_VALUE '{"field":"addr"}'
done
ucall add "{\"contract\":1,\"users\":[{\"name\":\"k-7f3a9c21-vless-v4-$(tail4 192.0.2.10)\",\"family\":4,\"addr\":\"192.0.2.20\"}],$A4}"
uexpect "user-add with a tail of another address: rc 2, E_KEY_FIELD_VALUE field name" 2 false E_KEY_FIELD_VALUE '{"field":"name"}'
ucall add "{\"contract\":1,\"users\":[{\"name\":\"k-7f3a9c21-vless9-v4\",\"family\":4,\"addr\":\"192.0.2.20\"}],$A4}"
uexpect "user-add of another address without a tail: rc 2, E_KEY_FIELD_VALUE field name" 2 false E_KEY_FIELD_VALUE '{"field":"name"}'
check "… nothing added by the refusals" "[ \"\$(uclients)\" = 'alice,$N4,$N6,$N3,$X4,$X6' ]"
ucall del "{\"contract\":1,\"names\":[\"$X4\",\"$X6\"]}"
uexpect "user-del of names with a tail: rc 0, OK" 0 true OK '{}'
check "… both removed" "[ \"\$(field \"['removed']\")\" = '[\"$X4\",\"$X6\"]' ] && [ \"\$(uclients)\" = 'alice,$N4,$N6,$N3' ]"

ucall del "{\"contract\":1,\"names\":[\"$N4\",\"alice\"]}"
uexpect "user-del with a name not of K15: rc 3, E_NOT_ALLOWED, nothing removed" 3 false E_NOT_ALLOWED '{"path":"names[1]"}'
check "… all clients kept" "[ \"\$(uclients)\" = 'alice,$N4,$N6,$N3' ]"
rm -f "$U/curl-argv"
ucall del "{\"contract\":1,\"names\":[\"$N4\",\"k-7f3a9c21-gone-v4\"]}"
uexpect "user-del: rc 0, OK" 0 true OK '{}'
check "… removed / missing, changed=true, only that client gone" "[ \"\$(field \"['removed']\")\" = '[\"$N4\"]' ] && [ \"\$(field \"['missing']\")\" = '[\"k-7f3a9c21-gone-v4\"]' ] && [ \"\$(field \"['changed']\")\" = true ] && [ \"\$(uclients)\" = 'alice,$N6,$N3' ]"
check "… panel path not in curl's argv, no work dir, lock gone" "! grep -q '/pp' '$U/curl-argv' && [ -z \"\$(ls -A '$U/run')\" ] && [ ! -e '$U/lock' ]"
ucall del "{\"contract\":1,\"names\":[\"$N4\"]}"
uexpect "user-del again: rc 0, OK, missing" 0 true OK '{}'
check "… removed [], missing [name], changed=false" "[ \"\$(field \"['removed']\")\" = '[]' ] && [ \"\$(field \"['missing']\")\" = '[\"$N4\"]' ] && [ \"\$(field \"['changed']\")\" = false ]"
touch "$U/v2panel"
ucall del "{\"contract\":1,\"names\":[\"$N6\"]}"
uexpect "user-del on a 3X-UI v2 panel (inbound delClient): rc 0, OK" 0 true OK '{}'
check "… removed, the uuid of it not in argv" "[ \"\$(uclients)\" = 'alice,$N3' ] && ! grep -Eq '[0-9a-f]{8}-[0-9a-f]{4}-' '$U/curl-argv'"
rm -f "$U/v2panel"; touch "$U/login-fail"
ucall del "{\"contract\":1,\"names\":[\"$N3\"]}"
uexpect "user-del when the panel login fails: rc 4, E_INSTALL_FAILED step panel" 4 false E_INSTALL_FAILED '{"product":"govless","step":"panel"}'
check "… removed [], the client kept" "[ \"\$(field \"['removed']\")\" = '[]' ] && [ \"\$(uclients)\" = 'alice,$N3' ]"
rm -f "$U/login-fail"
ucall del '{"contract":1,"names":[]}'
uexpect "user-del with no names: rc 2, E_KEY_FIELD_VALUE" 2 false E_KEY_FIELD_VALUE '{"path":"names"}'
OUT=$(env PATH="$U/bin:$T/bin:$PATH" T="$U" GOVLESS_KI_STATE_DIR="$U/state" GOVLESS_KI_LOCK="$U/lock" GOVLESS_KI_RUN="$U/run" \
      GOVLESS_KI_TEST=1 bash tests/keyinstall/user_driver.sh "$TREE" --action=key-user-add < /dev/null 2>/dev/null); RC=$?
uexpect "user-add without --json: rc 64, E_USAGE in the U1 form" 64 false E_USAGE
check "… exits [] (not the install result)" "[ \"\$(field \"['exits']\")\" = '[]' ] && [ \"\$(field \"['status']\")\" = '' ]"

# Pro TCP+TLS inbound switched to TLS 1.2 (maxVersion=1.2) omits xtls-rprx-vision flow
u_tls_node() {
    local maxv="$1"
    rm -f "$U/x-ui.db" "$U/v2panel" "$U/add-fail" "$U/login-fail" "$U/curl-argv"
    sqlite3 "$U/x-ui.db" "CREATE TABLE users(username TEXT, password TEXT);
        INSERT INTO users VALUES('admin1','x');
        CREATE TABLE settings(key TEXT, value TEXT);
        INSERT INTO settings VALUES('webPort','2053'),('webBasePath','/pp/');
        CREATE TABLE inbounds(id INTEGER PRIMARY KEY, port INTEGER, protocol TEXT, remark TEXT, settings TEXT, stream_settings TEXT);
        INSERT INTO inbounds VALUES(7,443,'vless','govless-vless-tls',
          '{\"clients\":[]}',
          '{\"network\":\"tcp\",\"security\":\"tls\",\"tlsSettings\":{\"serverName\":\"vpn.example.com\",\"minVersion\":\"1.2\",\"maxVersion\":\"${maxv}\",\"settings\":{\"fingerprint\":\"safari\"}}}');"
    printf 'USERNAME=admin1\nPASSWORD=secret1\nPORT=2053\nWEB_PATH=/pp/\n' > "$U/creds"
    printf '{"mode":"pro","domain":"vpn.example.com","tls_version":"%s"}\n' "$maxv" > "$U/config.json"
}
u_tls_node "1.2"
ucall add "{\"contract\":1,\"users\":[{\"name\":\"$N4\",\"family\":4}],$A4}"
uexpect "user-add on Pro TLS 1.2 (maxVersion=1.2): rc 0, OK" 0 true OK '{}'
check "… TLS 1.2 omits flow=xtls-rprx-vision in both DB and vless:// URI" \
    "python3 -I -c 'import json,sqlite3,sys; k=json.loads(sys.argv[1])[\"exits\"][0][\"key\"]; c=json.loads(sqlite3.connect(sys.argv[2]).execute(\"select settings from inbounds where id=7\").fetchone()[0])[\"clients\"][0]; sys.exit(not (c[\"flow\"]==\"\" and \"flow=\" not in k and \"security=tls\" in k and \"alpn=http%2F1.1\" in k))' \"\$OUT\" '$U/x-ui.db'"

u_tls_node "1.3"
ucall add "{\"contract\":1,\"users\":[{\"name\":\"$N4\",\"family\":4}],$A4}"
uexpect "user-add on Pro TLS 1.3 (maxVersion=1.3): rc 0, OK" 0 true OK '{}'
check "… TLS 1.3 includes flow=xtls-rprx-vision in both DB and vless:// URI" \
    "python3 -I -c 'import json,sqlite3,sys; k=json.loads(sys.argv[1])[\"exits\"][0][\"key\"]; c=json.loads(sqlite3.connect(sys.argv[2]).execute(\"select settings from inbounds where id=7\").fetchone()[0])[\"clients\"][0]; sys.exit(not (c[\"flow\"]==\"xtls-rprx-vision\" and \"flow=xtls-rprx-vision\" in k))' \"\$OUT\" '$U/x-ui.db'"

# CTL-07: enabled :443 inbound selected over disabled :443 inbound, serverNames[0] SNI + xhttpSettings honored,
# and orphaned 3X-UI v3.12+ `clients` rows cleaned/healed on key-user-del and key-user-add
rm -f "$U/x-ui.db" "$U/v2panel" "$U/add-fail" "$U/login-fail" "$U/curl-argv"
sqlite3 "$U/x-ui.db" "CREATE TABLE users(username TEXT, password TEXT);
    INSERT INTO users VALUES('admin1','x');
    CREATE TABLE settings(key TEXT, value TEXT);
    INSERT INTO settings VALUES('webPort','2053'),('webBasePath','/pp/');
    CREATE TABLE clients(id TEXT, email TEXT UNIQUE);
    INSERT INTO clients VALUES('99999999-9999-4999-8999-999999999999','$N4');
    CREATE TABLE inbounds(id INTEGER PRIMARY KEY, port INTEGER, protocol TEXT, remark TEXT, enable INTEGER, settings TEXT, stream_settings TEXT);
    INSERT INTO inbounds VALUES(1,443,'vless','govless-old-disabled',0,'{\"clients\":[]}','{\"network\":\"tcp\",\"security\":\"reality\",\"realitySettings\":{\"dest\":\"dead.example.com:443\",\"shortIds\":[\"00\"],\"settings\":{\"publicKey\":\"deadkey\"}}}');
    INSERT INTO inbounds VALUES(2,443,'vless','govless-active',1,'{\"clients\":[]}',
      '{\"network\":\"xhttp\",\"security\":\"reality\",\"xhttpSettings\":{\"path\":\"/api/v2\",\"mode\":\"packet-up\"},\"realitySettings\":{\"dest\":\"127.0.0.1:8443\",\"serverNames\":[\"www.microsoft.com\"],\"shortIds\":[\"cd34\"],\"settings\":{\"publicKey\":\"livekey\",\"fingerprint\":\"chrome\"}}}');"
printf 'USERNAME=admin1\nPASSWORD=secret1\nPORT=2053\nWEB_PATH=/pp/\n' > "$U/creds"
printf '{"mode":"lite","mask_domain":"stale.example.com"}\n' > "$U/config.json"

ucall add "{\"contract\":1,\"users\":[{\"name\":\"$N4\",\"family\":4}],$A4}"
uexpect "CTL-07 user-add heals orphaned v3 clients row & picks enabled :443 inbound: rc 0, OK" 0 true OK '{}'
check "… added to enabled inbound #2 with serverNames[0] SNI and custom xhttp path/mode" \
    "python3 -I -c 'import json,sqlite3,sys; k=json.loads(sys.argv[1])[\"exits\"][0][\"key\"]; con=sqlite3.connect(sys.argv[2]); c1=json.loads(con.execute(\"select settings from inbounds where id=1\").fetchone()[0])[\"clients\"]; c2=json.loads(con.execute(\"select settings from inbounds where id=2\").fetchone()[0])[\"clients\"]; sys.exit(not (len(c1)==0 and len(c2)==1 and \"sni=www.microsoft.com\" in k and \"pbk=livekey\" in k and \"path=%2Fapi%2Fv2&mode=packet-up\" in k))' \"\$OUT\" '$U/x-ui.db'"

sqlite3 "$U/x-ui.db" "UPDATE inbounds SET settings='{\"clients\":[]}' WHERE id=2;"
ucall del "{\"contract\":1,\"names\":[\"$N4\"]}"
uexpect "CTL-07 user-del removes orphaned v3 clients row: rc 0, OK" 0 true OK '{}'
check "… orphaned row reported in removed and gone from clients table" \
    "[ \"\$(field \"['removed']\")\" = '[\"$N4\"]' ] && [ \"\$(sqlite3 '$U/x-ui.db' 'SELECT COUNT(*) FROM clients')\" = 0 ]"
