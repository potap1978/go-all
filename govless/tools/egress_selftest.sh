#!/usr/bin/env bash
# egress_selftest.sh — parser & pool regression tests for Telegram-API egress.
# Usage:  bash egress_selftest.sh [path/to/egress_parse.py]
# Generates SYNTHETIC fixtures (no real secrets), runs the parser & pool helpers, asserts expected output.
# Exit 0 = all pass. Safe to run anywhere with python3 and bash (xray optional for the live -test step).
set -u
SELF_DIR="$(cd "$(dirname "$0")" && pwd)"
P="${1:-egress_parse.py}"
[ -f "$P" ] || P="lib/egress_parse.py"
[ -f "$P" ] || P="${SELF_DIR}/../lib/egress_parse.py"
[ -f "$P" ] || P="reference/egress_parse.py"
[ -f "$P" ] || { echo "egress_parse.py not found (pass its path as \$1)"; exit 2; }
P="$(cd "$(dirname "$P")" && pwd)/$(basename "$P")"
SH="$(dirname "$P")/egress.sh"
[ -f "$SH" ] || SH="lib/egress.sh"
[ -f "$SH" ] || SH="${SELF_DIR}/../lib/egress.sh"
[ -f "$SH" ] && SH="$(cd "$(dirname "$SH")" && pwd)/$(basename "$SH")"

PY(){ python3 "$P" "$@"; }
TMP="$(mktemp -d)"; trap 'rm -rf "$TMP"' EXIT
pass=0; fail=0
ok(){ printf '  \033[32mPASS\033[0m %s\n' "$1"; pass=$((pass+1)); }
no(){ printf '  \033[31mFAIL\033[0m %s\n     expected: %s\n     got:      %s\n' "$1" "$2" "$3"; fail=$((fail+1)); }
has(){ case "$2" in *"$1"*) return 0;; *) return 1;; esac; }

# ---------- generate fixtures ----------
python3 - "$TMP" <<'GEN'
import base64,json,zlib,struct,sys,os
T=sys.argv[1]
k=lambda s: base64.b64encode(bytes((s+i)%256 for i in range(32))).decode()
c15=f"""[Interface]
Address = 10.13.13.2/32
DNS = 1.1.1.1, 1.0.0.1
PrivateKey = {k(1)}
Jc = 4
Jmin = 40
Jmax = 70
S1 = 116
S2 = 61
H1 = 1234567801
H2 = 1234567802
H3 = 1234567803
H4 = 1234567804
[Peer]
PublicKey = {k(100)}
PresharedKey = {k(200)}
AllowedIPs = 0.0.0.0/0, ::/0
Endpoint = 198.51.100.10:51820
PersistentKeepalive = 25
"""
c20=f"""[Interface]
Address = 10.13.13.3/32
DNS = 1.1.1.1, 1.0.0.1
PrivateKey = {k(2)}
Jc = 6
Jmin = 50
Jmax = 1000
S1 = 44
S2 = 60
S3 = 37
S4 = 4
H1 = 1000000001-1500000001
H2 = 1500000002-2000000002
H3 = 2000000003-2500000003
H4 = 2500000004-3000000004
I1 = <b 0xf1c2...>
[Peer]
PublicKey = {k(101)}
PresharedKey = {k(201)}
AllowedIPs = 0.0.0.0/0, ::/0
Endpoint = 198.51.100.12:34472
PersistentKeepalive = 25
"""
def vpn(conf,name,host,params,pad=False):
    last={"config":conf}; last.update(params)
    awg=dict(params); awg["last_config"]=json.dumps(last); awg["transport_proto"]="udp"
    j={"containers":[{"awg":awg,"container":"amnezia-awg"}],"defaultContainer":"amnezia-awg",
       "description":name,"dns1":"1.1.1.1","dns2":"1.0.0.1","hostName":host.split(":")[0]}
    raw=json.dumps(j).encode(); pay=struct.pack(">I",len(raw))+zlib.compress(raw)
    enc=base64.urlsafe_b64encode(pay).decode()
    return "vpn://"+(enc if pad else enc.rstrip("="))
p15={"Jc":"4","Jmin":"40","Jmax":"70","S1":"116","S2":"61","H1":"1234567801","H2":"1234567802","H3":"1234567803","H4":"1234567804"}
p20={"Jc":"6","Jmin":"50","Jmax":"1000","S1":"44","S2":"60","S3":"37","S4":"4","H1":"1000000001-1500000001","H2":"1500000002-2000000002","H3":"2000000003-2500000003","H4":"2500000004-3000000004","I1":"<b 0xf1c2...>"}
w=lambda n,s: open(os.path.join(T,n),"w",encoding="utf-8").write(s)
w("awg_v15.conf",c15); w("awg_v20.conf",c20)
w("awg_v15.vpn",vpn(c15,"test-awg-v15","198.51.100.11:41181",p15)+"\n")
w("awg_v20.vpn",vpn(c20,"test-awg-v20","198.51.100.12:34472",p20)+"\n")
vr="vless://00000000-0000-4000-8000-000000000001@192.0.2.10:443?type=tcp&security=reality&pbk=AAAABBBBCCCCDDDDEEEEFFFFGGGGHHHHIIIIJJJJKKK&fp=chrome&sni=gateway.icloud.com&sid=0123456789abcdef&flow=xtls-rprx-vision&spx=%2F#test-reality-tcp"
vw="vless://00000000-0000-4000-8000-000000000002@203.0.113.20:8443?type=ws&security=tls&host=cdn.example.com&path=%2Fws&sni=cdn.example.com#test-tls-ws"
w("vless_keys.txt",vr+"\n"+vw+"\n"); w("sub_b64.txt",base64.b64encode((vr+"\n"+vw+"\n").encode()).decode()+"\n")
w("awg_mangled.conf",c15.replace("\n"," ").replace("[Interface]","Interface]"))
w("junk.txt","hello\nnot a key\nvless//broken\n"); w("mixed.txt",vr+"\n"+open(os.path.join(T,"awg_v15.vpn")).read())

# R2-10.1: URL-safe base64 subscription containing '-' and '_' (emoji/UTF-8 fragments)
sub_utf8=(
    "vless://11111111-1111-4111-8111-111111111111@198.51.100.1:443?type=tcp&security=reality&pbk=AbCdEfGhIjKlMnOpQrStUvWxYz0123456789ABCDEFG#🇩🇪 Frankfurt\n"
    "vless://22222222-2222-4222-8222-222222222222@198.51.100.2:443?type=tcp&security=reality&pbk=ZyXwVuTsRqPoNmLkJiHgFeDcBa9876543210ZYXWVUT#🇳🇱 Amsterdam\n"
)
sub_urlsafe=base64.urlsafe_b64encode(sub_utf8.encode("utf-8")).decode("ascii")
assert "-" in sub_urlsafe or "_" in sub_urlsafe
w("sub_urlsafe.txt", sub_urlsafe + "\n")

# R2-10.2: AWG .conf with commented-out '# Endpoint = ...', inline '# comment', and missing PublicKey
w("awg_comments.conf", f"""# Full-line comment before section
[Interface]
PrivateKey = {k(10)} # inline key comment
Address = 10.8.0.2/32
Jc = 4 # junk count
# Jc = 99

[Peer]
PublicKey = {k(110)} # peer pubkey
Endpoint = 198.51.100.55:51820 # active node
# Endpoint = 198.51.100.99:9999
AllowedIPs = 0.0.0.0/0
""")
w("awg_nopub.conf", f"""[Interface]
PrivateKey = {k(11)}
Address = 10.8.0.3/32
[Peer]
Endpoint = 198.51.100.66:51820
AllowedIPs = 0.0.0.0/0
""")

# R2-10.3: AWG v2.0 vpn:// with integer 0 params (S1=0, S2=0) and 76-col terminal line wrapping
c20_zero=f"""[Interface]
PrivateKey = {k(12)}
Address = 10.8.1.9/32
DNS = $PRIMARY_DNS, $SECONDARY_DNS
[Peer]
PublicKey = {k(112)}
AllowedIPs = 0.0.0.0/0, ::/0
Endpoint = 198.51.100.77:51820
"""
p20_zero={"Jc":5,"Jmin":50,"Jmax":1000,"S1":0,"S2":0,"S3":20,"S4":30,"H1":"100-200","I1":"<b 0xc700000001>"}
vpn_zero=vpn(c20_zero,"AWG 2.0\tNode\nLine2", "198.51.100.77:51820", p20_zero, pad=True)
wrapped_lines=[vpn_zero[i:i+72] for i in range(0,len(vpn_zero),72)]
w("awg_wrapped_zero.txt", "\n  ".join(wrapped_lines) + "\n" + vr + "\n")

# R2-10.4: VLESS literal '+' vs '%20' in query params
w("vless_plus.txt", "vless://33333333-3333-4333-8333-333333333333@198.51.100.88:443?type=xhttp&security=reality&pbk=AbCd+Ef/Gh%2B123=&path=/api/v1+v2%20ok&sni=example.com#plus+frag%20ok\n")

# R2-11.1: TSV/control-char injection in VLESS #fragment and vpn:// description
tsv_keys=[
    "vless://11111111-1111-4111-8111-111111111111@198.51.100.1:443?security=reality&pbk=AbCd#%09TabLeading",
    "vless://22222222-2222-4222-8222-222222222222@198.51.100.2:443?security=reality&pbk=AbCd#DE%09Frankfurt",
    "vless://33333333-3333-4333-8333-333333333333@198.51.100.3:443?security=reality&pbk=AbCd#Line1%0ALine2%0D%1b",
    "vless://44444444-4444-4444-8444-444444444444@198.51.100.4:443?security=reality&pbk=AbCd#%09%0A%20",
    vpn_zero,
]
w("tsv_inject.txt", "\n".join(tsv_keys) + "\n")

# R2-11.2: Skipped-key desync inputs (ws+reality, reality without pbk, http+tls, broken url + 1 valid key)
w("desync_sub.txt", (
    "vless://11111111-1111-4111-8111-111111111111@198.51.100.1:443?type=ws&security=reality&pbk=AbCd#DeadWsReality\r\n"
    "vless://22222222-2222-4222-8222-222222222222@198.51.100.2:443?type=tcp&security=reality#MissingPbk\r\n"
    "vless://33333333-3333-4333-8333-333333333333@198.51.100.3:443?type=tcp&security=reality&pbk=%20%20#BlankPbk\r\n"
    "vless://44444444-4444-4444-8444-444444444444@198.51.100.4:443?type=http&security=tls#DeadHttp\r\n"
    "vless://55555555-5555-4555-8555-555555555555@198.51.100.5:443?type=tcp&security=reality&pbk=ValidPbk123#LiveTcpReality\r\n"
))
GEN

echo "── parser tests (synthetic fixtures) ──"
o=$(PY extract < "$TMP/awg_v20.vpn" | PY list); has "amnezia-2.0	udp" "$o" && ok "T2 vpn:// v2.0 → amnezia-2.0/udp" || no "T2" "amnezia-2.0/udp" "$o"
o=$(PY extract < "$TMP/awg_v15.conf" | PY list); has "amnezia-1.5	udp" "$o" && ok "T3 .conf v1.5 → amnezia-1.5/udp" || no "T3" "amnezia-1.5/udp" "$o"
o=$(PY extract < "$TMP/awg_mangled.conf" | PY list); has "amnezia-1.5" "$o" && ok "T4 mangled .conf still parses" || no "T4" "amnezia-1.5" "$o"
o=$(PY extract < "$TMP/vless_keys.txt" | PY list); { has "reality	tcp" "$o" && has "tls	ws" "$o"; } && ok "T5 VLESS reality+ws" || no "T5" "reality/tcp + tls/ws" "$o"
o=$(PY extract < "$TMP/sub_b64.txt" | PY list | grep -c .); [ "$o" = 2 ] && ok "T6 subscription(base64) → 2 keys" || no "T6" "2" "$o"
o=$(PY extract < "$TMP/junk.txt" | grep -c .); [ "$o" = 0 ] && ok "T7 junk → 0 keys" || no "T7" "0" "$o"
o=$(PY extract < "$TMP/mixed.txt" | PY list | grep -c .); [ "$o" = 2 ] && ok "T8 mixed vless+vpn paste → 2 keys" || no "T8" "2" "$o"
o=$(PY extract < "$TMP/awg_v20.vpn" | PY awgconf 1); { has "I1 = <b 0xf1c2...>" "$o" && has "S3 = 37" "$o"; } && ok "T9 awgconf v2.0 (I-packet + S3 preserved)" || no "T9" "I1/S3 present" "$o"
o=$(PY extract < "$TMP/awg_v20.vpn" | PY awglist); has "1	kawg1	257	257" "$o" && ok "T10 awglist mark/table=256+idx" || no "T10" "1 kawg1 257 257" "$o"
sed 's/^Address = .*/Address = fd00::2\/128, 10.8.1.2\/32/; s/^AllowedIPs = .*/AllowedIPs = ::\/0, 0.0.0.0\/0/' "$TMP/awg_v15.conf" > "$TMP/awg_dual.conf"
o=$(PY extract < "$TMP/awg_dual.conf" | tee "$TMP/dual.pool" | PY awglist)
o2=$(PY awgconf 1 < "$TMP/dual.pool")
{ has "10.8.1.2/32" "$o" && has "AllowedIPs = 0.0.0.0/0" "$o2"; } && ok "T10b dual-stack AWG prefers IPv4 Address & AllowedIPs" || no "T10b" "10.8.1.2/32 + 0.0.0.0/0" "$o | $o2"

echo "── config generation tests ──"
o=$(head -1 "$TMP/vless_keys.txt" | PY config --mss 1000 2>/dev/null | python3 -c 'import json,sys;c=json.load(sys.stdin);print("svc",c["api"]["services"]);print("bal","balancers" in c["routing"]);print("mss",c["outbounds"][0]["streamSettings"]["sockopt"].get("tcpMaxSeg"))')
{ has "svc ['StatsService']" "$o" && has "bal False" "$o" && has "mss 1000" "$o"; } && ok "T11 single key → direct, StatsService, tcpMaxSeg=1000" || no "T11" "Stats/direct/1000" "$o"
cat <(head -1 "$TMP/vless_keys.txt") "$TMP/awg_v20.vpn" | PY extract > "$TMP/mix.txt"
o=$(PY config --mss 1000 < "$TMP/mix.txt" 2>/dev/null | python3 -c 'import json,sys;c=json.load(sys.stdin);b=c["routing"]["balancers"][0];print("obs",c["observatory"]["probeURL"]);print("strat",b["strategy"]["type"]);awg=[o for o in c["outbounds"] if o["tag"].startswith("out_") and o["protocol"]=="freedom"][0];print("mark",awg["streamSettings"]["sockopt"]["mark"],awg["streamSettings"]["sockopt"]["tcpMaxSeg"])')
{ has "obs http://" "$o" && has "strat leastPing" "$o" && has "mark 257 1160" "$o"; } && ok "T12 mixed → balancer+observatory, AWG freedom+mark 257/1160" || no "T12" "balancer/obs/mark" "$o"

if command -v xray >/dev/null 2>&1; then
  PY config --mss 1000 < "$TMP/mix.txt" > "$TMP/mix.json" 2>/dev/null
  xray -test -c "$TMP/mix.json" >/dev/null 2>&1 && ok "T13 xray -test mixed config" || no "T13" "xray -test ok" "see: xray -test -c $TMP/mix.json"
else
  echo "  SKIP T13 (xray not installed) — run on target: xray -test -c config.json"
fi

echo "── Round-2 parser & pool hardening regressions (R2-10, R2-11, R2-16) ──"

# T14 (R2-10.5 / R4-XE-11): Embedded PYEOF byte-identity & PARSER_VER=11
if [ -f "$SH" ]; then
  o=$(python3 - "$P" "$SH" <<'PYCHK'
import re, sys
standalone = open(sys.argv[1], "rb").read()
sh = open(sys.argv[2], "rb").read()
m = re.search(rb"cat > \"\$EGRESS_PARSE_PY\" <<'PYEOF'\n(.*?)\nPYEOF", sh, re.S)
embedded = (m.group(1) + b"\n") if m else b""
ver_ok = (b"# PARSER_VER=11" in standalone) and (b"grep -q 'PARSER_VER=11'" in sh) and (b"EGRESS_PARSER_VER=11" in sh)
print("OK" if (standalone == embedded and ver_ok) else f"MISMATCH ver_ok={ver_ok} len={len(standalone)}/{len(embedded)}")
PYCHK
)
  [ "$o" = "OK" ] && ok "T14 lib/egress_parse.py == embedded PYEOF (byte-identical, PARSER_VER=11)" || no "T14" "OK" "$o"
else
  no "T14" "lib/egress.sh found" "missing $SH"
fi

# T15 (R2-10.1): URL-safe base64 subscription ('-' and '_', validate=True)
o=$(PY extract < "$TMP/sub_urlsafe.txt" | tee "$TMP/sub_urlsafe.pool" | PY list)
n_u=$(grep -c . "$TMP/sub_urlsafe.pool" || true)
{ [ "$n_u" = "2" ] && has "🇩🇪 Frankfurt	198.51.100.1:443	reality	tcp" "$o" && has "🇳🇱 Amsterdam	198.51.100.2:443	reality	tcp" "$o"; } \
  && ok "T15 URL-safe base64 subscription (-/_) decoded without byte corruption" \
  || no "T15" "2 intact UTF-8 VLESS keys" "count=$n_u list=$o"

# T16 (R2-10.2): AWG .conf '# Endpoint = ...' not uncommented, inline '#' stripped, missing PublicKey rejected
o_c=$(PY extract < "$TMP/awg_comments.conf" | tee "$TMP/awg_comments.pool" | PY list)
o_cf=$(PY awgconf 1 < "$TMP/awg_comments.pool")
n_np=$(PY extract < "$TMP/awg_nopub.conf" 2>/dev/null | grep -c . || true)
if has "198.51.100.55:51820" "$o_c" && ! has "198.51.100.99" "$o_c" && ! has "#" "$o_cf" && has "Jc = 4" "$o_cf" && ! has "Jc = 99" "$o_cf" && [ "${n_np:-0}" = "0" ]; then
  ok "T16 AWG .conf strips full-line/inline # comments first & requires [Peer] PublicKey"
else
  no "T16" "endpoint=198.51.100.55:51820, no #, Jc=4, nopub=0" "list=$o_c | conf=$o_cf | nopub=$n_np"
fi

# T17 (R2-10.3): Wrapped multi-line vpn:// paste + integer 0 AWG params (S1=0, S2=0)
PY extract < "$TMP/awg_wrapped_zero.txt" > "$TMP/wrapped.pool"
n_w=$(grep -c . "$TMP/wrapped.pool" || true)
o_wl=$(PY list < "$TMP/wrapped.pool")
o_wc=$(PY awgconf 1 < "$TMP/wrapped.pool")
if [ "$n_w" = "2" ] && has "amnezia-2.0	udp" "$o_wl" && has "S1 = 0" "$o_wc" && has "S2 = 0" "$o_wc" && has "S3 = 20" "$o_wc"; then
  ok "T17 multi-line terminal-wrapped vpn:// unwrapped & integer 0 AWG params preserved"
else
  no "T17" "2 keys, amnezia-2.0, S1 = 0, S2 = 0, S3 = 20" "count=$n_w | list=$o_wl | conf=$o_wc"
fi

# T18 (R2-10.4): VLESS '+' preserved in query params while '%20' decodes to space
o_pl=$(PY config < "$TMP/vless_plus.txt" 2>/dev/null | python3 -c '
import json, sys
c = json.load(sys.stdin)
st = c["outbounds"][0]["streamSettings"]
print(st["xhttpSettings"]["path"], "|", st["realitySettings"]["publicKey"])
')
o_pl_lbl=$(PY list < "$TMP/vless_plus.txt")
if [ "$o_pl" = "/api/v1+v2 ok | AbCd+Ef/Gh+123=" ] && has "plus+frag ok	198.51.100.88:443" "$o_pl_lbl"; then
  ok "T18 VLESS query preserves literal '+' while decoding %20/%2B"
else
  no "T18" "/api/v1+v2 ok | AbCd+Ef/Gh+123=" "cfg=$o_pl | lbl=$o_pl_lbl"
fi

# T19 (R2-11.1): TSV / control-char injection stripped in vless_label & pool_label
PY extract < "$TMP/tsv_inject.txt" > "$TMP/tsv.pool"
o_tsv=$(python3 - "$P" "$TMP/tsv.pool" <<'PYTSV'
import re, subprocess, sys
out = subprocess.check_output([sys.executable, sys.argv[1], "list"], stdin=open(sys.argv[2], "rb")).decode("utf-8")
rows = out.splitlines()
bad_ctrl = any(re.search(r"[\x00-\x08\x0a-\x1f\x7f]", r) for r in rows)
cols = [r.split("\t") for r in rows]
all_4 = all(len(c) == 4 and all(x != "" and x == x.strip() for x in c) for c in cols)
names = [c[0] for c in cols]
hosts = [c[1] for c in cols]
print(f"rows={len(rows)} bad_ctrl={bad_ctrl} all_4={all_4} names={names} hosts={hosts}")
PYTSV
)
# Also verify Bash `IFS=$'\t' read -r name host sec net` sees exact 5 aligned rows
b_rows=0; b_ok=1
while IFS=$'\t' read -r _n _h _s _t; do
  b_rows=$((b_rows+1))
  case "$_h" in 198.51.100.*:*) : ;; *) b_ok=0 ;; esac
  [ -n "$_n" ] && [ -n "$_s" ] && [ -n "$_t" ] || b_ok=0
done < <(PY list < "$TMP/tsv.pool")
if [ "$b_rows" = "5" ] && [ "$b_ok" = "1" ] && has "rows=5 bad_ctrl=False all_4=True" "$o_tsv" && has "'198.51.100.4:443'" "$o_tsv"; then
  ok "T19 TSV/newline/control chars sanitized across vless_label & pool_label (5/5 rows aligned)"
else
  no "T19" "5 aligned 4-col rows, bad_ctrl=False" "b_rows=$b_rows b_ok=$b_ok $o_tsv"
fi

# T20 (R2-11.2): extract() validates vless_outbound & non-empty reality pbk (no balancer desync)
PY extract < "$TMP/desync_sub.txt" > "$TMP/desync.pool"
n_ds=$(grep -c . "$TMP/desync.pool" || true)
o_ds=$(PY config < "$TMP/desync.pool" 2>/dev/null | python3 -c '
import json, sys
c = json.load(sys.stdin)
r = c["routing"]
print("bal=" + str("balancers" in r), "rule=" + r["rules"][-1].get("outboundTag", ""))
')
if [ "$n_ds" = "1" ] && [ "$o_ds" = "bal=False rule=out_1" ]; then
  ok "T20 extract() rejects invalid VLESS / empty-pbk reality keys (upstream.txt synced with config)"
else
  no "T20" "count=1, bal=False rule=out_1" "count=$n_ds $o_ds"
fi

# T21, T22, T23 (R2-11.3, R2-11.4, R2-16): Shell pool rollback, IPv6 awg_ping_ms, and apply-override.sh persistence
if [ -f "$SH" ]; then
  o_sh=$(bash -s -- "$SH" "$TMP" <<'SHCHK'
set -euo pipefail
SH_PATH="$1"
BASE="$2/shbox"
mkdir -p "$BASE/bin" "$BASE/etc" "$BASE/systemd"
export PATH="$BASE/bin:$PATH"
export EGRESS_DIR="$BASE/egress"
export EGRESS_SYSTEMD_DIR="$BASE/systemd"
export EGRESS_PROBE_BIN="$BASE/bin/govless-egress-probe"
export BOT_ENV="$BASE/etc/bot.env"
RED=""; GREEN=""; YELLOW=""; CYAN=""; WHITE=""; NC=""
t() { echo "$1"; }
tf() { echo "$@"; }
log_info() { :; }
sleep() { :; }
systemctl() {
    echo "systemctl $*" >> "$BASE/systemctl.log"
    case "${1:-}" in
        is-active|is-enabled) return 3 ;;
        *) return 0 ;;
    esac
}

# Mock ping recording argv (rejecting -4 if ever passed, accepting IPv4 & IPv6)
cat > "$BASE/bin/ping" <<'MPING'
#!/usr/bin/env bash
printf '%s\n' "$*" >> "$(dirname "$0")/../ping.log"
for a in "$@"; do
    if [ "$a" = "-4" ]; then exit 2; fi
done
echo "64 bytes: icmp_seq=1 ttl=56 time=14.2 ms"
MPING
chmod +x "$BASE/bin/ping"

source "$SH_PATH"
egress_test() { return 0; }

# --- T22: IPv6-capable awg_ping_ms ---
p4=$(awg_ping_ms "198.51.100.10")
p6=$(awg_ping_ms "2001:db8::1")
p6b=$(awg_ping_ms "[2001:db8::2]")
[ "$p4" = "14" ] && [ "$p6" = "14" ] && [ "$p6b" = "14" ] || { echo "FAIL_PING:$p4:$p6:$p6b"; exit 1; }
grep -qxF -- "-c1 -W1 -- 198.51.100.10" "$BASE/ping.log" || { echo "FAIL_PING_ARGS4"; exit 1; }
grep -qxF -- "-c1 -W1 -- 2001:db8::1" "$BASE/ping.log" || { echo "FAIL_PING_ARGS6"; exit 1; }
grep -qxF -- "-c1 -W1 -- 2001:db8::2" "$BASE/ping.log" || { echo "FAIL_PING_ARGS6B"; exit 1; }

# Mock dedicated xray binary in $EGRESS_XRAY
mkdir -p "$EGRESS_DIR"
cat > "$EGRESS_XRAY" <<'MXRAY'
#!/usr/bin/env bash
BASE_DIR="$(cd "$(dirname "$0")/.." && pwd)"
if [ "${1:-}" = "-test" ]; then
    cfg="${3:-}"
    if grep -q "FAIL_XRAY_TEST" "$cfg" 2>/dev/null; then
        echo "invalid reality publicKey" >&2
        exit 23
    fi
    exit 0
fi
if [ "${1:-}" = "api" ] && [ "${2:-}" = "bo" ]; then
    # Optional first-attempt transient failure test
    if [ -f "$BASE_DIR/fail_once" ]; then
        rm -f "$BASE_DIR/fail_once"
        exit 1
    fi
    printf '%s\n' "$*" >> "$BASE_DIR/xray_bo.log"
    exit 0
fi
exit 0
MXRAY
chmod +x "$EGRESS_XRAY"

# Test PARSER_VER=10 -> PARSER_VER=11 auto-upgrade in egress_ensure_parser
printf '# PARSER_VER=10\n' > "$EGRESS_PARSE_PY"
egress_ensure_parser
grep -q 'PARSER_VER=11' "$EGRESS_PARSE_PY" || { echo "FAIL_VER_UPGRADE"; exit 1; }

GOOD1="vless://00000000-0000-4000-8000-000000000001@198.51.100.10:443?type=tcp&security=reality&pbk=GoodKeyOne111111111111111111111111111111111#k1"
GOOD2="vless://00000000-0000-4000-8000-000000000002@198.51.100.20:443?type=tcp&security=reality&pbk=GoodKeyTwo222222222222222222222222222222222#k2"
BADX="vless://00000000-0000-4000-8000-000000000099@198.51.100.99:443?type=tcp&security=reality&pbk=FAIL_XRAY_TEST#bad"

# --- T21: Rollback when no prior $EGRESS_UP existed ---
rm -f "$EGRESS_UP"
if egress_import "$BADX" >/dev/null 2>&1; then echo "FAIL_IMP_SHOULD_FAIL_EMPTY"; exit 1; fi
[ ! -e "$EGRESS_UP" ] || { echo "FAIL_IMP_LEFT_POISON_EMPTY"; exit 1; }
if egress_add_key "$BADX" >/dev/null 2>&1; then echo "FAIL_ADD_SHOULD_FAIL_EMPTY"; exit 1; fi
[ ! -e "$EGRESS_UP" ] || { echo "FAIL_ADD_LEFT_POISON_EMPTY"; exit 1; }

# Seed valid 1-key pool, then verify failed add_key & failed import roll back $EGRESS_UP cleanly
egress_import "$GOOD1" >/dev/null
snap_before="$(cat "$EGRESS_UP")"
if egress_add_key "$BADX" >/dev/null 2>&1; then echo "FAIL_ADD_SHOULD_FAIL"; exit 1; fi
[ "$(cat "$EGRESS_UP")" = "$snap_before" ] || { echo "FAIL_ADD_ROLLBACK"; exit 1; }
ls "$EGRESS_DIR"/upstream.txt.bak.* >/dev/null 2>&1 && { echo "FAIL_BAK_LEAK"; exit 1; } || true

if egress_import "$BADX" >/dev/null 2>&1; then echo "FAIL_IMP_SHOULD_FAIL"; exit 1; fi
[ "$(cat "$EGRESS_UP")" = "$snap_before" ] || { echo "FAIL_IMP_ROLLBACK"; exit 1; }

# --- T23: R2-16 apply-override.sh (0755), ExecStartPost, restart persistence, cleanup ---
egress_add_key "$GOOD2" >/dev/null
[ "$(_egr_count)" = "2" ] || { echo "FAIL_2KEY_COUNT"; exit 1; }
UNIT_FILE="$EGRESS_SYSTEMD_DIR/govless-egress.service"
OVR_SH="$EGRESS_DIR/apply-override.sh"
[ -f "$UNIT_FILE" ] && [ -x "$OVR_SH" ] || { echo "FAIL_OVR_FILES"; exit 1; }
grep -qxF "ExecStartPost=-/bin/bash ${EGRESS_DIR}/apply-override.sh" "$UNIT_FILE" || { echo "FAIL_EXECSTARTPOST"; exit 1; }
ovr_mode=$(python3 -c 'import os,sys; print(oct(os.stat(sys.argv[1]).st_mode & 0o777))' "$OVR_SH")
[ "$ovr_mode" = "0o755" ] || { echo "FAIL_OVR_MODE:$ovr_mode"; exit 1; }

# Pin key #2 manually
: > "$BASE/xray_bo.log"
egress_set_active 2
[ "$(cat "$EGRESS_DIR/.override")" = "2" ] || { echo "FAIL_SET_ACTIVE_FILE"; exit 1; }

# Simulate service restart where Xray API port takes 1 retry to open
: > "$BASE/xray_bo.log"
touch "$BASE/fail_once"
/bin/bash "$OVR_SH"
grep -qxF "api bo --server=127.0.0.1:10851 -b bot-bal out_2" "$BASE/xray_bo.log" || { echo "FAIL_OVR_REAPPLY"; exit 1; }

# Out-of-range .override self-heals
: > "$BASE/xray_bo.log"
echo "99" > "$EGRESS_DIR/.override"
/bin/bash "$OVR_SH"
[ ! -e "$EGRESS_DIR/.override" ] && [ ! -s "$BASE/xray_bo.log" ] || { echo "FAIL_OVR_STALE_HEAL"; exit 1; }

# Pool rebuild clears .override before restarting service
echo "2" > "$EGRESS_DIR/.override"
: > "$BASE/xray_bo.log"
egress_rebuild >/dev/null
[ ! -e "$EGRESS_DIR/.override" ] || { echo "FAIL_REBUILD_CLEAR_OVR"; exit 1; }

# egress_disable cleans up apply-override.sh, .override, and unit file
echo "2" > "$EGRESS_DIR/.override"
egress_disable >/dev/null
[ ! -e "$OVR_SH" ] && [ ! -e "$EGRESS_DIR/.override" ] && [ ! -e "$UNIT_FILE" ] || { echo "FAIL_DISABLE_CLEANUP"; exit 1; }

# egress_uninstall_all cleans up everything including $EGRESS_DIR
egress_write_service >/dev/null
echo "2" > "$EGRESS_DIR/.override"
egress_uninstall_all
[ ! -d "$EGRESS_DIR" ] && [ ! -e "$UNIT_FILE" ] || { echo "FAIL_UNINSTALL_CLEANUP"; exit 1; }

echo "ALL_SH_OK"
SHCHK
)
  if [ "$o_sh" = "ALL_SH_OK" ]; then
    ok "T21 egress_import & egress_add_key roll back \$EGRESS_UP on xray -test failure"
    ok "T22 awg_ping_ms is IPv6-capable (ping -c1 -W1 -- \$h without hardcoded -4)"
    ok "T23 apply-override.sh (0755) + ExecStartPost persists .override across restart & cleans up on disable/uninstall"
  else
    no "T21-T23" "ALL_SH_OK" "$o_sh"
  fi
else
  no "T21-T23" "lib/egress.sh present" "missing $SH"
fi

echo "── Round-3 egress audit regressions (KD-S4..S7, KD-S9, KD-N4..N6, KD-Nit3..4) ──"

# T24 (KD-S4 & KD-Nit3): VLESS UseIPv4v6 + bracketed IPv6 vless_label
v6_lit="vless://00000000-0000-4000-8000-000000000006@[2a0b:4140:4ed1::2]:443?type=tcp&security=reality&pbk=AAAABBBBCCCCDDDDEEEEFFFFGGGGHHHHIIIIJJJJKKK&fp=chrome&sni=example.com#v6-lit"
v6_dom="vless://00000000-0000-4000-8000-000000000007@ipv6only.example.com:8443?type=tcp&security=reality&pbk=AAAABBBBCCCCDDDDEEEEFFFFGGGGHHHHIIIIJJJJKKK&fp=chrome&sni=ipv6only.example.com#v6-dom"
o_v6=$(printf '%s\n%s\n' "$v6_lit" "$v6_dom" | PY config --mss 1000 2>/dev/null | python3 -c '
import json, sys
c = json.load(sys.stdin)
ds = [o["streamSettings"]["sockopt"]["domainStrategy"] for o in c["outbounds"] if o["protocol"] == "vless"]
has_dns = "dns" in c
print(f"ds={ds} has_dns={has_dns}")
')
o_v6l=$(printf '%s\n' "$v6_lit" | PY list)
if [ "$o_v6" = "ds=['UseIPv4v6', 'UseIPv4v6'] has_dns=False" ] && has "v6-lit	[2a0b:4140:4ed1::2]:443	reality	tcp" "$o_v6l"; then
  ok "T24 (KD-S4/Nit3) VLESS uses UseIPv4v6 (not ForceIPv4) & brackets IPv6 in vless_label"
else
  no "T24" "ds=['UseIPv4v6','UseIPv4v6'] has_dns=False + [2a0b:4140:4ed1::2]:443" "cfg=$o_v6 | lbl=$o_v6l"
fi

# T25 (KD-S5 & KD-N6): multi-CIDR AllowedIPs, MTU clamping, zero deprecated freedom.domainStrategy, tunneled AWG DNS
python3 - "$TMP" <<'GENR3'
import base64, os, sys
T = sys.argv[1]
k = lambda s: base64.b64encode(bytes((s + i) % 256 for i in range(32))).decode()
def mk_awg(mtu_line, aips, ep, seed):
    return f"""[Interface]
Address = 10.13.13.{seed}/32
{mtu_line}PrivateKey = {k(seed)}
Jc = 4
Jmin = 40
Jmax = 70
S1 = 116
S2 = 61
H1 = 1234567801
H2 = 1234567802
H3 = 1234567803
H4 = 1234567804
[Peer]
PublicKey = {k(seed + 100)}
AllowedIPs = {aips}
Endpoint = {ep}
PersistentKeepalive = 25
"""
open(os.path.join(T, "awg_multi_cidr.conf"), "w").write(
    mk_awg("MTU = 1340\n", "149.154.160.0/20, 91.108.4.0/22, 0.0.0.0/0, ::/0", "198.51.100.31:51820", 31)
)
open(os.path.join(T, "awg_mtu_bounds.conf"), "w").write(
    mk_awg("MTU = 1500\n", "0.0.0.0/0", "198.51.100.32:51820", 32)
    + "\n"
    + mk_awg("MTU = 900\n", "0.0.0.0/0", "198.51.100.33:51820", 33)
    + "\n"
    + mk_awg("", "0.0.0.0/0", "198.51.100.34:51820", 34)
)
GENR3

PY extract < "$TMP/awg_multi_cidr.conf" > "$TMP/awg_multi_cidr.pool"
o_mc=$(PY awgconf 1 < "$TMP/awg_multi_cidr.pool")
o_ml=$(PY awglist < "$TMP/awg_multi_cidr.pool")
PY extract < "$TMP/awg_mtu_bounds.conf" > "$TMP/awg_mtu_bounds.pool"
o_mb=$(PY awglist < "$TMP/awg_mtu_bounds.pool" | awk -F'\t' '{print $7}' | tr '\n' ',')

# Check all 4 config matrices (single VLESS, multi VLESS, single AWG, mixed VLESS-domain+AWG)
cat <(printf '%s\n' "$v6_dom") "$TMP/awg_multi_cidr.pool" > "$TMP/vless_first_mix.pool"
o_r3cfg=$(python3 - "$P" "$TMP" <<'PYR3CFG'
import json, subprocess, sys

P, T = sys.argv[1], sys.argv[2]
def gen(pool_path, extra=()):
    raw = open(pool_path, "rb").read()
    out = subprocess.check_output([sys.executable, P, "config", "--mss", "1000", *extra], input=raw, stderr=subprocess.DEVNULL)
    return json.loads(out.decode())

# 1) Single VLESS
c_sv = gen(f"{T}/vless_keys.txt")
# Wait: vless_keys.txt has 2 keys; write 1-key file
open(f"{T}/one_vless.pool", "w").write(open(f"{T}/vless_keys.txt").readline())
c_sv = gen(f"{T}/one_vless.pool")
c_mv = gen(f"{T}/vless_keys.txt")
c_sa = gen(f"{T}/awg_multi_cidr.pool")
c_ma = gen(f"{T}/vless_first_mix.pool")

for name, c in [("sv", c_sv), ("mv", c_mv), ("sa", c_sa), ("ma", c_ma)]:
    for ob in c["outbounds"]:
        if ob["protocol"] == "freedom":
            assert "domainStrategy" not in ob.get("settings", {}), f"{name}:{ob['tag']} still has deprecated freedom.settings.domainStrategy"
            want_ds = "ForceIPv4" if ob["tag"].startswith("out_") else "UseIPv4"
            assert ob["streamSettings"]["sockopt"]["domainStrategy"] == want_ds, f"{name}:{ob['tag']} expected {want_ds}, got {ob['streamSettings']['sockopt'].get('domainStrategy')}"

assert "dns" not in c_sv and "dns" not in c_mv, "VLESS-only should not emit dns block"

# Single AWG DNS check
assert c_sa["dns"]["tag"] == "dns-in"
assert c_sa["dns"]["queryStrategy"] == "UseIPv4"
assert "tcp://1.1.1.1:53" in c_sa["dns"]["servers"] and "tcp://8.8.8.8:53" in c_sa["dns"]["servers"]
assert any(r.get("inboundTag") == ["dns-in"] and r.get("outboundTag") == "out_1" for r in c_sa["routing"]["rules"])
assert c_sa["routing"]["rules"][-1]["inboundTag"] == ["socks-in"]

# Mixed VLESS(domain)+AWG DNS check (bootstrap localhost + tunneled balancer + cold-start dns-awg)
assert c_ma["dns"]["tag"] == "dns-in"
assert c_ma["dns"]["enableParallelQuery"] is True
s0 = c_ma["dns"]["servers"][0]
assert s0["address"] == "localhost" and s0["domains"] == ["full:ipv6only.example.com"]
assert s0["queryStrategy"] == "UseIP" and s0["skipFallback"] is True and s0["finalQuery"] is True
assert any(isinstance(s, dict) and s.get("address") == "tcp://1.1.1.1:53" and s.get("timeoutMs") == 1500 for s in c_ma["dns"]["servers"])
assert any(isinstance(s, dict) and s.get("address") == "tcp://8.8.8.8:53" and s.get("tag") == "dns-awg" and s.get("timeoutMs") == 2000 for s in c_ma["dns"]["servers"])
assert any(r.get("inboundTag") == ["dns-in"] and r.get("balancerTag") == "bot-bal" for r in c_ma["routing"]["rules"])
assert any(r.get("inboundTag") == ["dns-awg"] and r.get("outboundTag") == "out_2" for r in c_ma["routing"]["rules"])
assert c_ma["routing"]["rules"][-1]["inboundTag"] == ["socks-in"]

# --skip-awg preserves 1-based line indices (KD-S7)
awg_line = open(f"{T}/awg_multi_cidr.pool").readline().strip()
vlines = [l.strip() for l in open(f"{T}/vless_keys.txt") if l.strip()]
open(f"{T}/skip_test.pool", "w").write("\n".join([awg_line, vlines[0], awg_line, vlines[1]]) + "\n")
c_sk = gen(f"{T}/skip_test.pool", ("--skip-awg",))
tags = [o["tag"] for o in c_sk["outbounds"] if o["tag"].startswith("out_")]
assert tags == ["out_2", "out_4"], f"expected ['out_2', 'out_4'], got {tags}"
assert c_sk["routing"]["balancers"][0]["fallbackTag"] == "out_2"
assert "dns" not in c_sk

open(f"{T}/skip_single.pool", "w").write("\n".join([awg_line, vlines[0]]) + "\n")
c_sk1 = gen(f"{T}/skip_single.pool", ("--skip-awg",))
tags1 = [o["tag"] for o in c_sk1["outbounds"] if o["tag"].startswith("out_")]
assert tags1 == ["out_2"], f"expected ['out_2'], got {tags1}"
assert "balancers" not in c_sk1["routing"]
assert c_sk1["routing"]["rules"][-1]["outboundTag"] == "out_2"

print("R3_CFG_OK")
PYR3CFG
)

if has "AllowedIPs = 149.154.160.0/20, 91.108.4.0/22, 0.0.0.0/0" "$o_mc" \
   && has "198.51.100.31	1340" "$o_ml" \
   && [ "$o_mb" = "1420,1200,1280," ] \
   && [ "$o_r3cfg" = "R3_CFG_OK" ]; then
  ok "T25 (KD-S5/N6/S7) multi-CIDR AllowedIPs, MTU clamp (1200..1420/1280), deprecation-free freedom, tunneled AWG DNS, --skip-awg indices"
else
  no "T25" "multi-CIDR + MTU 1340/1420,1200,1280 + R3_CFG_OK" "mc=$o_mc | ml=$o_ml | mb=$o_mb | cfg=$o_r3cfg"
fi

# T26-T29: Full shell-level Round-3 regressions in isolated sandbox
if [ -f "$SH" ]; then
  o_r3sh=$("${BASH:-bash}" -s -- "$SH" "$TMP" <<'R3SH'
set -euo pipefail
SH_PATH="$1"
BASE="$2/r3box"
mkdir -p "$BASE/bin" "$BASE/etc" "$BASE/systemd" "$BASE/logs"
export PATH="$BASE/bin:$PATH"
export EGRESS_DIR="$BASE/egress"
export EGRESS_SYSTEMD_DIR="$BASE/systemd"
export EGRESS_PROBE_BIN="$BASE/bin/govless-egress-probe"
export BOT_ENV="$BASE/etc/bot.env"
RED=""; GREEN=""; YELLOW=""; CYAN=""; WHITE=""; NC=""
t() { echo "$1"; }
tf() { echo "$@"; }
log_info() { :; }
sleep() { :; }

# Mock systemctl (tracks calls; reports govless-egress active when flag file exists)
cat > "$BASE/bin/systemctl" <<'MSCTL'
#!/usr/bin/env bash
BASE_DIR="$(cd "$(dirname "$0")/.." && pwd)"
echo "systemctl $*" >> "$BASE_DIR/logs/systemctl.log"
case "${1:-}" in
    is-active)
        if [ "${2:-}" = "--quiet" ]; then u="${3:-}"; else u="${2:-}"; fi
        if [ -f "$BASE_DIR/active_${u}" ]; then exit 0; else exit 3; fi
        ;;
    is-enabled)
        if [ "${2:-}" = "--quiet" ]; then u="${3:-}"; else u="${2:-}"; fi
        if [ -f "$BASE_DIR/enabled_${u}" ]; then exit 0; else exit 1; fi
        ;;
    *) exit 0 ;;
esac
MSCTL
chmod +x "$BASE/bin/systemctl"

# Mock ss (validates IPv6 bracketing strictly; emits bytes_sent/bytes_retrans)
cat > "$BASE/bin/ss" <<'MSS'
#!/usr/bin/env bash
BASE_DIR="$(cd "$(dirname "$0")/.." && pwd)"
printf '%s\n' "$*" >> "$BASE_DIR/logs/ss.log"
flt="${2:-}"
# Reject unbracketed IPv6 like real iproute2 ss
case "$flt" in
    *" "*:*:* )
        case "$flt" in
            *"["*"]"*) ;;
            *) echo "Error: an inet prefix is expected" >&2; exit 1 ;;
        esac
        ;;
esac
sent="${SS_MOCK_SENT:-5000}"
ret="${SS_MOCK_RETRANS:-50}"
echo "ESTAB 0 0 [2a01:e5c0:33d4::2]:48122 [2a0b:4140:4ed1::2]:443 cubic bytes_sent:${sent} bytes_retrans:${ret}"
MSS
chmod +x "$BASE/bin/ss"

# Mock ip / sysctl / pkill for awg-cfg.sh and _egress_awg_stop_iface tests
cat > "$BASE/bin/ip" <<'MIP'
#!/usr/bin/env bash
BASE_DIR="$(cd "$(dirname "$0")/.." && pwd)"
echo "ip $*" >> "$BASE_DIR/logs/ip.log"
if [ "${1:-}" = "-6" ]; then
    if [ "${MOCK_DISABLE_IPV6:-0}" = "1" ]; then
        echo "RTNETLINK answers: Operation not supported" >&2
        exit 2
    fi
    if [ "${2:-}" = "rule" ] && [ "${3:-}" = "del" ]; then exit 2; fi
    exit 0
fi
if [ "${1:-}" = "rule" ] && [ "${2:-}" = "del" ]; then exit 2; fi
if [ "${1:-}" = "-o" ] && [ "${2:-}" = "link" ]; then exit 0; fi
exit 0
MIP
cat > "$BASE/bin/sysctl" <<'MSYSCTL'
#!/usr/bin/env bash
BASE_DIR="$(cd "$(dirname "$0")/.." && pwd)"
echo "sysctl $*" >> "$BASE_DIR/logs/sysctl.log"
exit 0
MSYSCTL
cat > "$BASE/bin/pkill" <<'MPKILL'
#!/usr/bin/env bash
BASE_DIR="$(cd "$(dirname "$0")/.." && pwd)"
printf '%s\n' "$*" >> "$BASE_DIR/logs/pkill.log"
exit 0
MPKILL
chmod +x "$BASE/bin/ip" "$BASE/bin/sysctl" "$BASE/bin/pkill"

source "$SH_PATH"
egress_test() { return 0; }

# Mock xray binary
mkdir -p "$EGRESS_DIR"
cat > "$EGRESS_XRAY" <<'MXRAY'
#!/usr/bin/env bash
BASE_DIR="$(cd "$(dirname "$0")/.." && pwd)"
if [ "${1:-}" = "-test" ]; then
    if [ -f "$BASE_DIR/fail_xray_test" ]; then echo "mock test fail" >&2; exit 23; fi
    exit 0
fi
if [ "${1:-}" = "api" ] && [ "${2:-}" = "bo" ]; then
    if [ -f "$BASE_DIR/fail_xray_bo" ]; then exit 1; fi
    printf '%s\n' "$*" >> "$BASE_DIR/logs/xray_bo.log"
    exit 0
fi
if [ "${1:-}" = "api" ] && [ "${2:-}" = "bi" ]; then
    printf 'Selects:\n  %s\n' "${XRAY_MOCK_ACTIVE:-out_1}"
    exit 0
fi
exit 0
MXRAY
chmod +x "$EGRESS_XRAY"

# Mock local AWG binaries in $EGRESS_DIR/awg
mkdir -p "$AWG_DIR"
cat > "$AWG_GO" <<'MAWGGO'
#!/usr/bin/env bash
exit 0
MAWGGO
cat > "$AWG_TOOL" <<'MAWGTOOL'
#!/usr/bin/env bash
BASE_DIR="$(cd "$(dirname "$0")/../.." && pwd)"
echo "awg $*" >> "$BASE_DIR/logs/awg.log"
if [ -f "$BASE_DIR/fail_awg_setconf" ]; then
    echo "setconf failed" >&2
    exit 1
fi
exit 0
MAWGTOOL
chmod +x "$AWG_GO" "$AWG_TOOL"

# --- KD-S4: IPv6 ss -tinO bracketing in egress_probe_sample AND standalone govless-egress-probe ---
egress_ensure_parser
touch "$BASE/active_govless-egress"
V6_KEY="vless://00000000-0000-4000-8000-000000000006@[2a0b:4140:4ed1::2]:443?type=tcp&security=reality&pbk=GoodKeyOne111111111111111111111111111111111#v6"
V4_KEY="vless://00000000-0000-4000-8000-000000000001@198.51.100.10:443?type=tcp&security=reality&pbk=GoodKeyTwo222222222222222222222222222222222#v4"
printf '%s\n' "$V6_KEY" > "$EGRESS_UP"
egress_rebuild >/dev/null
: > "$BASE/logs/ss.log"; rm -f "$EGRESS_LOSS" "$EGRESS_DIR/.lossnap"
SS_MOCK_SENT=1000 SS_MOCK_RETRANS=10 egress_probe_sample
SS_MOCK_SENT=3000 SS_MOCK_RETRANS=110 egress_probe_sample
grep -qxF -- "-tinO dst [2a0b:4140:4ed1::2]" "$BASE/logs/ss.log" || { echo "FAIL_SS_V6_SAMPLE:$(cat "$BASE/logs/ss.log")"; exit 1; }
tail -n1 "$EGRESS_LOSS" | grep -qE ' 2000 100$' || { echo "FAIL_LOSS_DELTA:$(cat "$EGRESS_LOSS")"; exit 1; }

# Standalone govless-egress-probe (KD-N5): syntax, executable, no govless --egress-probe, works for IPv6 VLESS & IPv6 AWG
[ -x "$EGRESS_PROBE_BIN" ] || { echo "FAIL_PROBE_BIN_MISSING"; exit 1; }
bash -n "$EGRESS_PROBE_BIN" || { echo "FAIL_PROBE_BIN_SYNTAX"; exit 1; }
grep -qxF "ExecStart=${EGRESS_PROBE_BIN}" "$EGRESS_SYSTEMD_DIR/govless-egress-probe.service" || { echo "FAIL_PROBE_SVC_EXEC"; exit 1; }
grep -qxF "LogLevelMax=warning" "$EGRESS_SYSTEMD_DIR/govless-egress-probe.service" || { echo "FAIL_PROBE_SVC_LOGLEVEL"; exit 1; }
grep -qxF "OnUnitActiveSec=15s" "$EGRESS_SYSTEMD_DIR/govless-egress-probe.timer" || { echo "FAIL_PROBE_TMR_15S"; exit 1; }
! grep -q "govless --egress-probe" "$EGRESS_SYSTEMD_DIR/govless-egress-probe.service" || { echo "FAIL_PROBE_OLD_EXEC"; exit 1; }
: > "$BASE/logs/ss.log"
SS_MOCK_SENT=4000 SS_MOCK_RETRANS=110 "$EGRESS_PROBE_BIN"
grep -qxF -- "-tinO dst [2a0b:4140:4ed1::2]" "$BASE/logs/ss.log" || { echo "FAIL_PROBE_BIN_V6"; exit 1; }

# IPv6 AWG sip bracketing in standalone probe
AWG_LINE="$(cat "$2/awg_multi_cidr.pool")"
printf '%s\n' "$AWG_LINE" > "$EGRESS_UP"
egress_rebuild >/dev/null
printf 'fd00::2/128\n' > "$AWG_DIR/.kawg1.addr"
: > "$BASE/logs/ss.log"
"$EGRESS_PROBE_BIN"
grep -qxF -- "-tinO src [fd00::2]" "$BASE/logs/ss.log" || { echo "FAIL_PROBE_BIN_AWG_V6:$(cat "$BASE/logs/ss.log")"; exit 1; }

# --- KD-S5 & KD-N6 & KD-Nit3: awg-cfg.sh fail-closed, blackhole, MTU, scoped rp_filter, After=govless-awg@* ---
grep -qxF "After=network-online.target govless-awg@kawg1.service" "$EGRESS_SYSTEMD_DIR/govless-egress.service" \
    || { echo "FAIL_AFTER_AWG:$(grep '^After=' "$EGRESS_SYSTEMD_DIR/govless-egress.service")"; exit 1; }
[ "$(cat "$AWG_DIR/.kawg1.mtu")" = "1340" ] || { echo "FAIL_MTU_FILE:$(cat "$AWG_DIR/.kawg1.mtu")"; exit 1; }
printf '10.13.13.31/32\n' > "$AWG_DIR/.kawg1.addr"

# Failure path: awg setconf fails -> awg-cfg.sh MUST exit non-zero (not blind exit 0!)
touch "$BASE/fail_awg_setconf"
if bash "$AWG_DIR/awg-cfg.sh" kawg1 >/dev/null 2>&1; then
    echo "FAIL_AWG_CFG_SWALLOWED_ERR"; exit 1
fi
rm -f "$BASE/fail_awg_setconf"

# Success path: blackhole metric 9999 + default metric 100 + mtu 1340 + scoped rp_filter only
: > "$BASE/logs/ip.log"; : > "$BASE/logs/sysctl.log"
bash "$AWG_DIR/awg-cfg.sh" kawg1
grep -qxF "ip route replace blackhole default metric 9999 table 257" "$BASE/logs/ip.log" || { echo "FAIL_AWG_BLACKHOLE"; exit 1; }
grep -qxF "ip rule add fwmark 257 table 257" "$BASE/logs/ip.log" || { echo "FAIL_AWG_RULE"; exit 1; }
grep -qxF "ip addr replace 10.13.13.31/32 dev kawg1" "$BASE/logs/ip.log" || { echo "FAIL_AWG_ADDR"; exit 1; }
grep -qxF "ip link set kawg1 up mtu 1340" "$BASE/logs/ip.log" || { echo "FAIL_AWG_MTU"; exit 1; }
grep -qxF "ip route replace default dev kawg1 metric 100 table 257" "$BASE/logs/ip.log" || { echo "FAIL_AWG_ROUTE"; exit 1; }
grep -qxF "sysctl -qw net.ipv4.conf.kawg1.rp_filter=2" "$BASE/logs/sysctl.log" || { echo "FAIL_AWG_RPF_IFACE"; exit 1; }
! grep -q "net.ipv4.conf.all.rp_filter" "$BASE/logs/sysctl.log" || { echo "FAIL_AWG_RPF_GLOBAL"; exit 1; }

# awg-decfg.sh retains blackhole during crash/restart (does not delete fwmark rule)
: > "$BASE/logs/ip.log"
bash "$AWG_DIR/awg-decfg.sh" kawg1
grep -qxF "ip route replace blackhole default metric 9999 table 257" "$BASE/logs/ip.log" || { echo "FAIL_AWG_DECFG_BLACKHOLE"; exit 1; }
! grep -q "ip rule del" "$BASE/logs/ip.log" || { echo "FAIL_AWG_DECFG_DEL_RULE"; exit 1; }

# --- KD-S7: AWG-only config does NOT trigger infinite self-heal; missing .parser_ver migrates once ---
! grep -q 'tcpKeepAliveInterval' "$EGRESS_CFG" || { echo "FAIL_AWG_CFG_HAS_KEEPALIVE"; exit 1; }
if _egr_needs_selfheal; then echo "FAIL_AWG_ONLY_SELFHEAL_LOOP"; exit 1; fi
rm -f "$EGRESS_DIR/.parser_ver"
if ! _egr_needs_selfheal; then echo "FAIL_MISSING_PVER_NO_MIGRATE"; exit 1; fi
egress_rebuild >/dev/null
if _egr_needs_selfheal; then echo "FAIL_POST_MIGRATE_LOOP"; exit 1; fi

# --- KD-S7: _egress_awg_stop_iface anchors pkill strictly so kawg1 never matches kawg10..12 ---
: > "$BASE/logs/pkill.log"
_egress_awg_stop_iface kawg1
pk_pat=$(sed -n 's/^-f //p' "$BASE/logs/pkill.log" | tail -n1)
python3 - "$pk_pat" <<'PYPK'
import re, sys
pat = sys.argv[1]
assert re.search(pat, "/etc/govless/egress/awg/amneziawg-go kawg1"), f"must match kawg1: {pat}"
assert re.search(pat, "/etc/govless/egress/awg/amneziawg-go kawg1 --flag"), f"must match kawg1 + args: {pat}"
for other in ("kawg10", "kawg11", "kawg12"):
    assert not re.search(pat, f"/etc/govless/egress/awg/amneziawg-go {other}"), f"must NOT match {other}: {pat}"
PYPK

# --- KD-S7: egress_rebuild --skip-awg keeps 1-based indices & never writes .pool.vlessonly ---
printf '%s\n%s\n' "$AWG_LINE" "$V4_KEY" > "$EGRESS_UP"
egress_ensure_awg() { return 1; }
egress_rebuild >/dev/null
[ ! -e "$EGRESS_DIR/.pool.vlessonly" ] || { echo "FAIL_POOL_VLESSONLY_CREATED"; exit 1; }
grep -q '"tag": "out_2"' "$EGRESS_CFG" || { echo "FAIL_SKIP_AWG_OUT2"; exit 1; }
! grep -q '"tag": "out_1"' "$EGRESS_CFG" || { echo "FAIL_SKIP_AWG_SHIFTED_OUT1"; exit 1; }
[ "$(egress_active_index)" = "2" ] || { echo "FAIL_SKIP_AWG_ACTIVE_IDX:$(egress_active_index)"; exit 1; }
grep -qxF "After=network-online.target" "$EGRESS_SYSTEMD_DIR/govless-egress.service" || { echo "FAIL_SKIP_AWG_AFTER"; exit 1; }
unset -f egress_ensure_awg
source "$SH_PATH"
egress_test() { return 0; }

# --- KD-S6: egress_set_bot_proxy with NO trailing newline + 0640 permissions ---
cat > "$BASE/bin/getent" <<'MGETENT'
#!/usr/bin/env bash
[ "${1:-}" = "group" ] && [ "${2:-}" = "govless" ] && exit 0
exit 2
MGETENT
cat > "$BASE/bin/chown" <<'MCHOWN'
#!/usr/bin/env bash
exit 0
MCHOWN
chmod +x "$BASE/bin/getent" "$BASE/bin/chown"

printf 'BOT_TOKEN=12345:abc\nADMIN_IDS=999' > "$BOT_ENV"
egress_set_bot_proxy "socks5://127.0.0.1:10808"
expected_env=$'BOT_TOKEN=12345:abc\nADMIN_IDS=999\nBOT_PROXY=socks5://127.0.0.1:10808'
[ "$(cat "$BOT_ENV")" = "$expected_env" ] || { echo "FAIL_BOT_ENV_NO_NL:$(cat "$BOT_ENV")"; exit 1; }
env_mode=$(python3 -c 'import os,sys; print(oct(os.stat(sys.argv[1]).st_mode & 0o777))' "$BOT_ENV")
[ "$env_mode" = "0o640" ] || { echo "FAIL_BOT_ENV_MODE:$env_mode"; exit 1; }
# Replace existing BOT_PROXY without trailing newline
printf 'BOT_TOKEN=12345:abc\nBOT_PROXY=old' > "$BOT_ENV"
egress_set_bot_proxy "socks5://127.0.0.1:10808"
[ "$(cat "$BOT_ENV")" = $'BOT_TOKEN=12345:abc\nBOT_PROXY=socks5://127.0.0.1:10808' ] || { echo "FAIL_BOT_ENV_REPLACE"; exit 1; }

# --- KD-N4: _egress_wait_socks_ready succeeds on open loopback socket and fails on closed port ---
python3 - "$BASE/port.txt" <<'PYSRV' &
import socket, sys, time
s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
s.bind(("127.0.0.1", 0))
s.listen(5)
open(sys.argv[1], "w").write(str(s.getsockname()[1]))
s.settimeout(5)
try:
    conn, _ = s.accept()
    conn.close()
except Exception:
    pass
s.close()
PYSRV
srv_pid=$!
for _ in 1 2 3 4 5 6 7 8 9 10; do [ -s "$BASE/port.txt" ] && break; /bin/sleep 0.05; done
open_port=$(cat "$BASE/port.txt")
EGRESS_SOCKS_PORT="$open_port" EGRESS_READY_TRIES=10 _egress_wait_socks_ready || { echo "FAIL_SOCKS_WAIT_OPEN"; kill "$srv_pid" 2>/dev/null || true; exit 1; }
wait "$srv_pid" 2>/dev/null || true
if EGRESS_SOCKS_PORT="$open_port" EGRESS_READY_TRIES=2 _egress_wait_socks_ready; then
    echo "FAIL_SOCKS_WAIT_CLOSED"; exit 1
fi

# --- KD-N5: egress_remove_key rollback on rebuild failure & egress_set_active rc ---
printf '%s\n%s\n' "$V4_KEY" "$V6_KEY" > "$EGRESS_UP"
egress_rebuild >/dev/null
snap_rm="$(cat "$EGRESS_UP")"
touch "$BASE/fail_xray_test"
if egress_remove_key 2 >/dev/null 2>&1; then echo "FAIL_RM_SHOULD_FAIL"; exit 1; fi
[ "$(cat "$EGRESS_UP")" = "$snap_rm" ] || { echo "FAIL_RM_ROLLBACK"; exit 1; }
ls "$EGRESS_DIR"/upstream.txt.bak.* >/dev/null 2>&1 && { echo "FAIL_RM_BAK_LEAK"; exit 1; } || true
rm -f "$BASE/fail_xray_test"

rm -f "$EGRESS_DIR/.override"
touch "$BASE/fail_xray_bo"
if egress_set_active 2; then echo "FAIL_SET_ACTIVE_SHOULD_FAIL"; exit 1; fi
[ ! -e "$EGRESS_DIR/.override" ] || { echo "FAIL_SET_ACTIVE_WROTE_OVR_ON_FAIL"; exit 1; }
rm -f "$BASE/fail_xray_bo"
egress_set_active 2 || { echo "FAIL_SET_ACTIVE_SHOULD_PASS"; exit 1; }
[ "$(cat "$EGRESS_DIR/.override")" = "2" ] || { echo "FAIL_SET_ACTIVE_OVR_VAL"; exit 1; }

# egress_disable removes standalone probe binary + units
egress_disable >/dev/null
[ ! -e "$EGRESS_PROBE_BIN" ] || { echo "FAIL_DISABLE_LEFT_PROBE_BIN"; exit 1; }
[ ! -e "$EGRESS_SYSTEMD_DIR/govless-egress-probe.service" ] || { echo "FAIL_DISABLE_LEFT_PROBE_SVC"; exit 1; }

# --- KD-S9: egress_ensure_awg uses curl -K - stdin (never argv PAT) & requires BOTH binaries before break ---
rm -f "$AWG_GO" "$AWG_TOOL"
cat > "$BASE/bin/curl" <<'MCURL_AWG'
#!/usr/bin/env bash
BASE_DIR="$(cd "$(dirname "$0")/.." && pwd)"
printf 'ARGV:%s\n' "$*" >> "$BASE_DIR/logs/curl_awg.log"
# Never allow Authorization or secret token on argv!
for a in "$@"; do
    case "$a" in
        *Authorization*|*dummy_secret_pat_999*)
            echo "PAT_IN_ARGV" >> "$BASE_DIR/logs/curl_awg.log"
            exit 99 ;;
    esac
done
out="" url="" kfile=""
while [ $# -gt 0 ]; do
    case "$1" in
        -o) out="$2"; shift 2 ;;
        -K) kfile="$2"; shift 2 ;;
        http://*|https://*) url="$1"; shift ;;
        *) shift ;;
    esac
done
if [ "$kfile" = "-" ]; then
    cat >> "$BASE_DIR/logs/curl_awg_stdin.log"
fi
# Simulate dev branch having amneziawg-go ONLY (missing awg), main branch having both
case "$url" in
    */dev/bin/amneziawg-go-linux-*) printf '#!/bin/sh\nexit 0\n' > "$out"; exit 0 ;;
    */dev/bin/awg-linux-*) exit 22 ;;
    */main/bin/amneziawg-go-linux-*|*/main/bin/awg-linux-*) printf '#!/bin/sh\nexit 0\n' > "$out"; exit 0 ;;
    *) exit 22 ;;
esac
MCURL_AWG
chmod +x "$BASE/bin/curl"

: > "$BASE/logs/curl_awg.log"; : > "$BASE/logs/curl_awg_stdin.log"
AWG_CHECKOUT_ROOTS="$BASE/empty_root" AWG_ARCH=amd64 GH_TOKEN="dummy_secret_pat_999" egress_ensure_awg >/dev/null
! grep -q "PAT_IN_ARGV" "$BASE/logs/curl_awg.log" || { echo "FAIL_PAT_IN_ARGV"; exit 1; }
grep -qxF 'header = "Authorization: token dummy_secret_pat_999"' "$BASE/logs/curl_awg_stdin.log" || { echo "FAIL_CURL_K_STDIN"; exit 1; }
[ -x "$AWG_GO" ] && [ -x "$AWG_TOOL" ] || { echo "FAIL_AWG_BOTH_BINS"; exit 1; }
grep -q "/main/bin/awg-linux-amd64" "$BASE/logs/curl_awg.log" || { echo "FAIL_AWG_DID_NOT_RETRY_MAIN"; exit 1; }

# Unsupported arch rejected in egress_ensure_awg
rm -f "$AWG_GO" "$AWG_TOOL"
if AWG_CHECKOUT_ROOTS="$BASE/empty_root" AWG_ARCH=riscv64 egress_ensure_awg >/dev/null 2>&1; then
    echo "FAIL_AWG_UNSUPPORTED_ARCH"; exit 1
fi

# --- KD-N4: egress_ensure_xray rejects unknown arch, passes --speed-limit/--speed-time, verifies .dgst SHA-256 ---
rm -f "$EGRESS_XRAY"
mkdir -p "$BASE/xzip"
printf '#!/bin/sh\necho xray-ok\n' > "$BASE/xzip/xray"
chmod +x "$BASE/xzip/xray"
python3 -c 'import sys,zipfile; z=zipfile.ZipFile(sys.argv[1],"w"); z.write(sys.argv[2],"xray"); z.close()' "$BASE/xray_good.zip" "$BASE/xzip/xray"
GOOD_SHA=$(python3 -c 'import hashlib,sys; print(hashlib.sha256(open(sys.argv[1],"rb").read()).hexdigest())' "$BASE/xray_good.zip")
printf 'SHA2-256= %s\n' "$GOOD_SHA" > "$BASE/xray_good.dgst"
printf 'SHA2-256= %064d\n' 0 > "$BASE/xray_bad.dgst"

cat > "$BASE/bin/curl" <<'MCURL_XRAY'
#!/usr/bin/env bash
BASE_DIR="$(cd "$(dirname "$0")/.." && pwd)"
printf '%s\n' "$*" >> "$BASE_DIR/logs/curl_xray.log"
out="" url=""
while [ $# -gt 0 ]; do
    case "$1" in
        -o) out="$2"; shift 2 ;;
        http://*|https://*) url="$1"; shift ;;
        *) shift ;;
    esac
done
case "$url" in
    https://api.github.com/repos/XTLS/Xray-core/releases/latest)
        printf '{"tag_name":"v26.11.9"}\n'; exit 0 ;;
    *.zip)
        cp "$BASE_DIR/xray_good.zip" "$out"; exit 0 ;;
    *.zip.dgst)
        cp "${XRAY_DGST_FILE}" "$out"; exit 0 ;;
    *) exit 22 ;;
esac
MCURL_XRAY
chmod +x "$BASE/bin/curl"

# Unsupported arch rejected before calling curl
: > "$BASE/logs/curl_xray.log"
if EGRESS_ARCH=riscv64 egress_ensure_xray >/dev/null 2>&1; then echo "FAIL_XRAY_UNSUPPORTED_ARCH"; exit 1; fi
[ ! -s "$BASE/logs/curl_xray.log" ] || { echo "FAIL_XRAY_CALLED_CURL_ON_BAD_ARCH"; exit 1; }

# Mismatched .dgst fails cleanly
rm -f "$EGRESS_XRAY"
if XRAY_DGST_FILE="$BASE/xray_bad.dgst" EGRESS_ARCH=x86_64 egress_ensure_xray >/dev/null 2>&1; then
    echo "FAIL_XRAY_BAD_SHA_PASSED"; exit 1
fi
[ ! -e "$EGRESS_XRAY" ] && [ ! -e "$EGRESS_DIR/.xray.zip" ] && [ ! -e "$EGRESS_DIR/.xray.zip.dgst" ] \
    || { echo "FAIL_XRAY_BAD_SHA_CLEANUP"; exit 1; }

# Valid .dgst passes and uses --speed-limit 1024 --speed-time 15
: > "$BASE/logs/curl_xray.log"
XRAY_DGST_FILE="$BASE/xray_good.dgst" EGRESS_ARCH=x86_64 egress_ensure_xray >/dev/null
[ -x "$EGRESS_XRAY" ] && [ ! -e "$EGRESS_DIR/.xray.zip.dgst" ] || { echo "FAIL_XRAY_GOOD_SHA"; exit 1; }
grep -q -- "--speed-limit 1024 --speed-time 15" "$BASE/logs/curl_xray.log" || { echo "FAIL_XRAY_SPEED_LIMIT"; exit 1; }

# --- KD-Nit4: Safe trap preservation/restoration in egress_menu with single quotes & vars ---
trap_out=$("${BASH:-bash}" -s -- "$SH_PATH" "$BASE" <<'TRAP_OK_SH'
    set -euo pipefail
    source "$1"
    RED=""; GREEN=""; YELLOW=""; CYAN=""; WHITE=""; NC=""
    t() { echo "$1"; }; tf() { echo "$@"; }
    egress_alt_enter() { :; }; egress_alt_leave() { :; }
    egress_cur_hide() { :; }; egress_cur_show() { :; }
    egress_readkey() { echo "F10"; }
    EGRESS_DIR="$2/trapbox"; EGRESS_UP="$EGRESS_DIR/upstream.txt"; EGRESS_PARSE_PY="$EGRESS_DIR/egress_parse.py"
    mkdir -p "$EGRESS_DIR"
    export TRAP_SENTINEL="LATER_VAL"
    trap 'printf "CALLER_TRAP:%s'\''s:%s\n" "it" "$TRAP_SENTINEL"' EXIT
    before=$(trap -p EXIT)
    egress_menu >/dev/null
    after=$(trap -p EXIT)
    [ "$before" = "$after" ] || { echo "TRAP_MISMATCH:$before!=$after"; exit 1; }
    TRAP_SENTINEL="FINAL_VAL"
    echo "TRAP_RESTORE_OK"
TRAP_OK_SH
)
echo "$trap_out" | grep -qxF "TRAP_RESTORE_OK" || { echo "FAIL_TRAP_RESTORE:$trap_out"; exit 1; }
echo "$trap_out" | grep -qxF "CALLER_TRAP:it's:FINAL_VAL" || { echo "FAIL_TRAP_EXEC:$trap_out"; exit 1; }

# Also verify abnormal exit inside egress_menu runs BOTH _egr_tty_restore AND caller's quoted EXIT trap
trap_abort_out=$("${BASH:-bash}" -s -- "$SH_PATH" "$BASE" <<'TRAP_ABORT_SH'
    set -euo pipefail
    source "$1"
    RED=""; GREEN=""; YELLOW=""; CYAN=""; WHITE=""; NC=""
    t() { echo "$1"; }; tf() { echo "$@"; }
    _hide_calls=0
    egress_alt_enter() { :; }; egress_alt_leave() { echo "TTY_RESTORED" >&3; }
    egress_cur_hide() { _hide_calls=$((_hide_calls+1)); [ "$_hide_calls" -ge 2 ] && exit 0 || true; }
    egress_cur_show() { :; }
    egress_readkey() { echo "F10"; }
    EGRESS_DIR="$2/trapbox2"; EGRESS_UP="$EGRESS_DIR/upstream.txt"; EGRESS_PARSE_PY="$EGRESS_DIR/egress_parse.py"
    mkdir -p "$EGRESS_DIR"
    export TRAP_SENTINEL="ABORT_VAL"
    exec 3>&1
    trap 'printf "ABORT_TRAP:%s'\''s:%s\n" "it" "$TRAP_SENTINEL" >&3' EXIT
    egress_menu >/dev/null
TRAP_ABORT_SH
)
echo "$trap_abort_out" | grep -qxF "TTY_RESTORED" || { echo "FAIL_TRAP_ABORT_TTY:$trap_abort_out"; exit 1; }
echo "$trap_abort_out" | grep -qxF "ABORT_TRAP:it's:ABORT_VAL" || { echo "FAIL_TRAP_ABORT:$trap_abort_out"; exit 1; }

echo "ALL_R3_SH_OK"
R3SH
)
  if [ "$o_r3sh" = "ALL_R3_SH_OK" ]; then
    ok "T26 (KD-S4/S5/N6/Nit3) IPv6 ss bracketing, fail-closed awg-cfg.sh + blackhole + MTU + scoped rp_filter + After=govless-awg@*"
    ok "T27 (KD-S6/S7/N4) bot.env no-trailing-newline + 0640, SOCKS5 ready wait, AWG-only zero self-heal loop, anchored pkill, --skip-awg"
    ok "T28 (KD-S9/N4) curl -K - PAT hygiene + dual-bin retry in egress_ensure_awg, xray arch guard + .dgst SHA-256 + speed-limit"
    ok "T29 (KD-N5/Nit4) egress_remove_key rollback, egress_set_active rc, standalone probe + 15s timer + LogLevelMax, safe egress_menu trap"
  else
    no "T26-T29" "ALL_R3_SH_OK" "$o_r3sh"
  fi
else
  no "T26-T29" "lib/egress.sh present" "missing $SH"
fi

echo "── Wave-4 egress audit regressions (R4-XE-01, R4-XE-02, R4-XE-10, R4-XE-11) ──"

# T30 (R4-XE-01): IPv6 blackhole + fwmark rules in AWG lifecycle + ForceIPv4 on AWG freedom outbounds
if [ -f "$SH" ]; then
  o_xe01=$("${BASH:-bash}" -s -- "$SH" "$TMP" <<'XE01SH'
set -euo pipefail
SH_PATH="$1"
BASE="$2/xe01box"
mkdir -p "$BASE/bin" "$BASE/etc" "$BASE/systemd" "$BASE/logs"
export PATH="$BASE/bin:$PATH"
export EGRESS_DIR="$BASE/egress"
export EGRESS_SYSTEMD_DIR="$BASE/systemd"
export EGRESS_PROBE_BIN="$BASE/bin/govless-egress-probe"
export BOT_ENV="$BASE/etc/bot.env"
RED=""; GREEN=""; YELLOW=""; CYAN=""; WHITE=""; NC=""
t() { echo "$1"; }; tf() { echo "$@"; }; log_info() { :; }; sleep() { :; }

cat > "$BASE/bin/systemctl" <<'MSCTL'
#!/usr/bin/env bash
case "${1:-}" in is-active|is-enabled) exit 3 ;; *) exit 0 ;; esac
MSCTL
cat > "$BASE/bin/ip" <<'MIP'
#!/usr/bin/env bash
BASE_DIR="$(cd "$(dirname "$0")/.." && pwd)"
echo "ip $*" >> "$BASE_DIR/logs/ip.log"
if [ "${1:-}" = "-6" ]; then
    if [ "${MOCK_DISABLE_IPV6:-0}" = "1" ]; then
        echo "RTNETLINK answers: Operation not supported" >&2
        exit 2
    fi
    if [ "${2:-}" = "rule" ] && [ "${3:-}" = "del" ]; then exit 2; fi
    exit 0
fi
if [ "${1:-}" = "rule" ] && [ "${2:-}" = "del" ]; then exit 2; fi
if [ "${1:-}" = "-o" ] && [ "${2:-}" = "link" ]; then exit 0; fi
exit 0
MIP
cat > "$BASE/bin/sysctl" <<'MSYS'
#!/usr/bin/env bash
exit 0
MSYS
cat > "$BASE/bin/pkill" <<'MPK'
#!/usr/bin/env bash
exit 0
MPK
chmod +x "$BASE/bin/systemctl" "$BASE/bin/ip" "$BASE/bin/sysctl" "$BASE/bin/pkill"

source "$SH_PATH"
mkdir -p "$EGRESS_DIR" "$AWG_DIR"
printf '#!/usr/bin/env bash\nexit 0\n' > "$EGRESS_XRAY"
printf '#!/usr/bin/env bash\nexit 0\n' > "$AWG_GO"
printf '#!/usr/bin/env bash\nexit 0\n' > "$AWG_TOOL"
chmod +x "$EGRESS_XRAY" "$AWG_GO" "$AWG_TOOL"

egress_ensure_parser
cp "$2/awg_multi_cidr.pool" "$EGRESS_UP"

# 1) Dual-stack kernel: egress_awg_sync seeds IPv4 + IPv6 blackholes/rules before restart
: > "$BASE/logs/ip.log"
egress_awg_sync
grep -qxF "ip route replace blackhole default metric 9999 table 257" "$BASE/logs/ip.log" || { echo "FAIL_SYNC_V4_BH"; exit 1; }
grep -qxF "ip rule add fwmark 257 table 257" "$BASE/logs/ip.log" || { echo "FAIL_SYNC_V4_RULE"; exit 1; }
grep -qxF "ip -6 route replace blackhole default metric 9999 table 257" "$BASE/logs/ip.log" || { echo "FAIL_SYNC_V6_BH"; exit 1; }
grep -qxF "ip -6 rule add fwmark 257 table 257" "$BASE/logs/ip.log" || { echo "FAIL_SYNC_V6_RULE"; exit 1; }

# 2) awg-cfg.sh installs IPv6 blackhole + fwmark rule on dual-stack kernel
: > "$BASE/logs/ip.log"
bash "$AWG_DIR/awg-cfg.sh" kawg1
grep -qxF "ip -6 route replace blackhole default metric 9999 table 257" "$BASE/logs/ip.log" || { echo "FAIL_CFG_V6_BH"; exit 1; }
grep -qxF "ip -6 rule del fwmark 257 table 257" "$BASE/logs/ip.log" || { echo "FAIL_CFG_V6_DEL"; exit 1; }
grep -qxF "ip -6 rule add fwmark 257 table 257" "$BASE/logs/ip.log" || { echo "FAIL_CFG_V6_RULE"; exit 1; }

# 3) awg-decfg.sh retains IPv6 blackhole without deleting ip -6 rule
: > "$BASE/logs/ip.log"
bash "$AWG_DIR/awg-decfg.sh" kawg1
grep -qxF "ip -6 route del default dev kawg1 table 257" "$BASE/logs/ip.log" || { echo "FAIL_DECFG_V6_DEL_DEV"; exit 1; }
grep -qxF "ip -6 route replace blackhole default metric 9999 table 257" "$BASE/logs/ip.log" || { echo "FAIL_DECFG_V6_BH"; exit 1; }
! grep -q "ip -6 rule del" "$BASE/logs/ip.log" || { echo "FAIL_DECFG_V6_DEL_RULE"; exit 1; }

# 4) egress_awg_teardown discovers leg via .kawg1.conf & symmetrically cleans IPv4 + IPv6 rules/tables
: > "$BASE/logs/ip.log"
egress_awg_teardown
grep -qxF "ip rule del fwmark 257 table 257" "$BASE/logs/ip.log" || { echo "FAIL_TD_V4_RULE"; exit 1; }
grep -qxF "ip route flush table 257" "$BASE/logs/ip.log" || { echo "FAIL_TD_V4_FLUSH"; exit 1; }
grep -qxF "ip -6 rule del fwmark 257 table 257" "$BASE/logs/ip.log" || { echo "FAIL_TD_V6_RULE"; exit 1; }
grep -qxF "ip -6 route flush table 257" "$BASE/logs/ip.log" || { echo "FAIL_TD_V6_FLUSH"; exit 1; }

# 5) IPv6-disabled kernel: graceful degradation (all exit 0, IPv4 rules still installed & cleaned)
: > "$BASE/logs/ip.log"
MOCK_DISABLE_IPV6=1 egress_awg_up
grep -qxF "ip route replace blackhole default metric 9999 table 257" "$BASE/logs/ip.log" || { echo "FAIL_NOIPV6_SYNC_V4"; exit 1; }
! grep -qxF "ip -6 rule add fwmark 257 table 257" "$BASE/logs/ip.log" || { echo "FAIL_NOIPV6_TRIED_V6_RULE"; exit 1; }
: > "$BASE/logs/ip.log"
MOCK_DISABLE_IPV6=1 bash "$AWG_DIR/awg-cfg.sh" kawg1
grep -qxF "ip route replace default dev kawg1 metric 100 table 257" "$BASE/logs/ip.log" || { echo "FAIL_NOIPV6_CFG_V4"; exit 1; }
! grep -qxF "ip -6 rule add fwmark 257 table 257" "$BASE/logs/ip.log" || { echo "FAIL_NOIPV6_CFG_V6_RULE"; exit 1; }
MOCK_DISABLE_IPV6=1 bash "$AWG_DIR/awg-decfg.sh" kawg1
MOCK_DISABLE_IPV6=1 egress_disable >/dev/null
MOCK_DISABLE_IPV6=1 egress_uninstall_all

echo "XE01_OK"
XE01SH
)
  [ "$o_xe01" = "XE01_OK" ] \
    && ok "T30 (R4-XE-01) AWG IPv6 blackhole + fwmark rules (sync/cfg/decfg/teardown/disable/uninstall) & graceful IPv6-disabled fallback" \
    || no "T30 (R4-XE-01)" "XE01_OK" "$o_xe01"
else
  no "T30 (R4-XE-01)" "lib/egress.sh present" "missing $SH"
fi

# T31 (R4-XE-02): Mixed VLESS + multi-AWG & pure multi-AWG DNS + Observatory anti-deadlock config
o_xe02=$(python3 - "$P" "$SH" "$TMP" <<'PYXE02'
import json, re, subprocess, sys

P, SH, T = sys.argv[1], sys.argv[2], sys.argv[3]
vless1 = "vless://11111111-1111-4111-8111-111111111111@192.0.2.1:443?type=tcp&security=reality&pbk=AAAABBBBCCCCDDDDEEEEFFFFGGGGHHHHIIIIJJJJKKK&fp=chrome&sni=example.com#dead-vless"
awg_lines = [l.strip() for l in open(f"{T}/awg_mtu_bounds.pool") if l.strip()]
assert len(awg_lines) >= 3

def gen(lines, extra=()):
    raw = ("\n".join(lines) + "\n").encode()
    out = subprocess.check_output([sys.executable, P, "config", "--mss", "1000", *extra], input=raw, stderr=subprocess.DEVNULL)
    return json.loads(out.decode())

# Check default EGRESS_OBSPROBE in lib/egress.sh uses literal IPv4 HTTP URL
sh_txt = open(SH, "r", encoding="utf-8").read()
assert 'EGRESS_OBSPROBE="${EGRESS_OBSPROBE:-http://1.1.1.1/cdn-cgi/trace}"' in sh_txt, "lib/egress.sh EGRESS_OBSPROBE not literal IPv4 HTTP"

# Case A: Mixed 1 VLESS + 2 AWG (exact R4-XE-02 reproducer topology)
c_mix2 = gen([vless1, awg_lines[0], awg_lines[1]])
assert c_mix2["observatory"]["probeURL"] == "http://1.1.1.1/cdn-cgi/trace"
assert c_mix2["observatory"]["enableConcurrency"] is True
assert c_mix2["dns"]["enableParallelQuery"] is True
# All AWG outbounds use ForceIPv4
awg_obs = [o for o in c_mix2["outbounds"] if o["tag"] in ("out_2", "out_3")]
assert len(awg_obs) == 2 and all(o["streamSettings"]["sockopt"]["domainStrategy"] == "ForceIPv4" for o in awg_obs)
# Primary dns-in timeout < 4000ms (1500ms) + 2 parallel dns-awg servers (2000ms)
dns_in = [s for s in c_mix2["dns"]["servers"] if isinstance(s, dict) and not s.get("tag") and s.get("address") != "localhost"]
dns_awg = [s for s in c_mix2["dns"]["servers"] if isinstance(s, dict) and s.get("tag") == "dns-awg"]
assert len(dns_in) == 1 and dns_in[0]["timeoutMs"] == 1500
assert len(dns_awg) == 2 and all(s["timeoutMs"] == 2000 for s in dns_awg)
assert {s["address"] for s in dns_awg} == {"tcp://8.8.8.8:53", "tcp://9.9.9.9:53"}
# Balancers: bot-bal first (leastPing), dns-bal second (roundRobin over AWG tags)
bals = c_mix2["routing"]["balancers"]
assert bals[0]["tag"] == "bot-bal" and bals[0]["strategy"]["type"] == "leastPing" and bals[0]["fallbackTag"] == "out_1"
assert bals[1]["tag"] == "dns-bal" and bals[1]["strategy"]["type"] == "roundRobin"
assert bals[1]["selector"] == ["out_2", "out_3"] and bals[1]["fallbackTag"] == "out_2"
# Routing rules: dns-in -> bot-bal, dns-awg -> dns-bal (NOT hardcoded out_2!)
assert any(r.get("inboundTag") == ["dns-in"] and r.get("balancerTag") == "bot-bal" for r in c_mix2["routing"]["rules"])
assert any(r.get("inboundTag") == ["dns-awg"] and r.get("balancerTag") == "dns-bal" for r in c_mix2["routing"]["rules"])

# Case B: Mixed 1 VLESS + 3 AWG -> 3 parallel dns-awg servers, dns-bal covers all 3 AWG tags
c_mix3 = gen([vless1, awg_lines[0], awg_lines[1], awg_lines[2]])
dns_awg3 = [s for s in c_mix3["dns"]["servers"] if isinstance(s, dict) and s.get("tag") == "dns-awg"]
assert len(dns_awg3) == 3 and {s["address"] for s in dns_awg3} == {"tcp://8.8.8.8:53", "tcp://9.9.9.9:53", "tcp://1.0.0.1:53"}
assert c_mix3["routing"]["balancers"][1]["selector"] == ["out_2", "out_3", "out_4"]

# Case C: Pure 2-AWG pool also gets dns-bal + parallel DNS + concurrent literal-IP observatory
c_awg2 = gen([awg_lines[0], awg_lines[1]])
assert c_awg2["observatory"]["enableConcurrency"] is True
assert c_awg2["dns"]["enableParallelQuery"] is True
assert len(c_awg2["routing"]["balancers"]) == 2
assert c_awg2["routing"]["balancers"][1]["tag"] == "dns-bal"
assert c_awg2["routing"]["balancers"][1]["selector"] == ["out_1", "out_2"]
assert any(r.get("inboundTag") == ["dns-awg"] and r.get("balancerTag") == "dns-bal" for r in c_awg2["routing"]["rules"])

print("XE02_OK")
PYXE02
)
[ "$o_xe02" = "XE02_OK" ] \
  && ok "T31 (R4-XE-02) literal IPv4 probeURL + concurrent Observatory + parallel DNS & roundRobin dns-bal across multi-AWG pools" \
  || no "T31 (R4-XE-02)" "XE02_OK" "$o_xe02"

# T32 (R4-XE-10): egress_menu() self-heal preserves manually pinned .override
if [ -f "$SH" ]; then
  o_xe10=$("${BASH:-bash}" -s -- "$SH" "$TMP" <<'XE10SH'
set -euo pipefail
SH_PATH="$1"
BASE="$2/xe10box"
mkdir -p "$BASE/bin" "$BASE/etc" "$BASE/systemd"
export PATH="$BASE/bin:$PATH"
export EGRESS_DIR="$BASE/egress"
export EGRESS_SYSTEMD_DIR="$BASE/systemd"
export EGRESS_PROBE_BIN="$BASE/bin/govless-egress-probe"
export BOT_ENV="$BASE/etc/bot.env"
RED=""; GREEN=""; YELLOW=""; CYAN=""; WHITE=""; NC=""
t() { echo "$1"; }; tf() { echo "$@"; }; log_info() { :; }; sleep() { :; }

cat > "$BASE/bin/systemctl" <<'MSCTL'
#!/usr/bin/env bash
case "${1:-}" in is-active|is-enabled) exit 3 ;; *) exit 0 ;; esac
MSCTL
chmod +x "$BASE/bin/systemctl"

source "$SH_PATH"
egress_alt_enter() { :; }; egress_alt_leave() { :; }
egress_cur_hide() { :; }; egress_cur_show() { :; }
egress_readkey() { echo "F10"; }
egress_ping_ms() { echo "42"; }
egress_key_ping() { echo "15"; }
egress_traffic() { echo "0 0"; }

mkdir -p "$EGRESS_DIR"
printf '#!/usr/bin/env bash\nexit 0\n' > "$EGRESS_XRAY"
chmod +x "$EGRESS_XRAY"

V1="vless://00000000-0000-4000-8000-000000000001@198.51.100.10:443?type=tcp&security=reality&pbk=GoodKeyOne111111111111111111111111111111111#k1"
V2="vless://00000000-0000-4000-8000-000000000002@198.51.100.20:443?type=tcp&security=reality&pbk=GoodKeyTwo222222222222222222222222222222222#k2"
printf '%s\n%s\n' "$V1" "$V2" > "$EGRESS_UP"
egress_rebuild >/dev/null
printf '2\n' > "$EGRESS_DIR/.override"
# Simulate older install before PARSER_VER bump
printf '9\n' > "$EGRESS_DIR/.parser_ver"
_egr_needs_selfheal || { echo "FAIL_SHOULD_SELFHEAL"; exit 1; }

egress_menu >/dev/null

[ "$(cat "$EGRESS_DIR/.override" 2>/dev/null || true)" = "2" ] || { echo "FAIL_OVERRIDE_WIPED"; exit 1; }
[ "$(cat "$EGRESS_DIR/.parser_ver" 2>/dev/null || true)" = "$EGRESS_PARSER_VER" ] || { echo "FAIL_PVER_NOT_UPDATED"; exit 1; }
if _egr_needs_selfheal; then echo "FAIL_SELFHEAL_STILL_TRUE"; exit 1; fi
echo "XE10_OK"
XE10SH
)
  [ "$o_xe10" = "XE10_OK" ] \
    && ok "T32 (R4-XE-10) egress_menu() self-heal preserves pinned .override via GOVLESS_KEEP_OVERRIDE=1" \
    || no "T32 (R4-XE-10)" "XE10_OK" "$o_xe10"
else
  no "T32 (R4-XE-10)" "lib/egress.sh present" "missing $SH"
fi

# T33 (R4-XE-11): VLESS gRPC authority query parameter preserved when present, omitted when empty
o_xe11=$(python3 - "$P" <<'PYXE11'
import json, subprocess, sys

P = sys.argv[1]
u_auth_gun = "vless://11111111-1111-4111-8111-111111111111@198.51.100.1:443?type=grpc&security=reality&pbk=PUBKEY123&fp=chrome&sni=example.com&sid=abcd&serviceName=mygrpc&mode=gun&authority=auth.example.com#grpc-auth"
u_auth_multi = "vless://22222222-2222-4222-8222-222222222222@198.51.100.2:443?type=grpc&security=tls&sni=tls.example.com&serviceName=svc2&mode=multi&authority=cdn-auth.example.com#grpc-multi"
u_no_auth = "vless://33333333-3333-4333-8333-333333333333@198.51.100.3:443?type=grpc&security=tls&sni=tls.example.com&serviceName=svc3&mode=gun#grpc-noauth"
u_blank_auth = "vless://44444444-4444-4444-8444-444444444444@198.51.100.4:443?type=grpc&security=tls&sni=tls.example.com&serviceName=svc4&authority=%20%20#grpc-blank"

raw = ("\n".join([u_auth_gun, u_auth_multi, u_no_auth, u_blank_auth]) + "\n").encode()
out = subprocess.check_output([sys.executable, P, "config"], input=raw, stderr=subprocess.DEVNULL)
c = json.loads(out.decode())
obs = {o["tag"]: o["streamSettings"]["grpcSettings"] for o in c["outbounds"] if o["tag"].startswith("out_")}

assert obs["out_1"] == {"serviceName": "mygrpc", "multiMode": False, "authority": "auth.example.com"}, obs["out_1"]
assert obs["out_2"] == {"serviceName": "svc2", "multiMode": True, "authority": "cdn-auth.example.com"}, obs["out_2"]
assert obs["out_3"] == {"serviceName": "svc3", "multiMode": False}, obs["out_3"]
assert obs["out_4"] == {"serviceName": "svc4", "multiMode": False}, obs["out_4"]
print("XE11_OK")
PYXE11
)
[ "$o_xe11" = "XE11_OK" ] \
  && ok "T33 (R4-XE-11) VLESS gRPC preserves non-empty authority in grpcSettings and omits blank/absent authority" \
  || no "T33 (R4-XE-11)" "XE11_OK" "$o_xe11"

# --- T34: VLESS fp defaults to safari (never chrome) and warns on randomized/random ---
o_fp=$(python3 - "$P" <<'PYFP'
import json, subprocess, sys
P = sys.argv[1]
links = [
    "vless://11111111-1111-4111-8111-111111111111@198.51.100.10:443?type=tcp&security=reality&pbk=PUBKEY123&sni=example.com&sid=abcd#no-fp",
    "vless://11111111-1111-4111-8111-111111111111@198.51.100.11:443?type=tcp&security=tls&sni=example.com&fp=#empty-fp",
    "vless://11111111-1111-4111-8111-111111111111@198.51.100.12:443?type=tcp&security=tls&sni=example.com&fp=%20#space-fp",
    "vless://11111111-1111-4111-8111-111111111111@198.51.100.13:443?type=tcp&security=reality&pbk=PUBKEY123&sni=example.com&fp=firefox#explicit-ff",
    "vless://11111111-1111-4111-8111-111111111111@198.51.100.14:443?type=tcp&security=reality&pbk=PUBKEY123&sni=example.com&fp=randomized#unsafe-rndz",
    "vless://11111111-1111-4111-8111-111111111111@198.51.100.15:443?type=tcp&security=tls&sni=example.com&fp=random#unsafe-rnd",
    "vless://11111111-1111-4111-8111-111111111111@198.51.100.16:443?type=tcp&security=tls&sni=example.com&fp=RANDOMIZED#unsafe-rndz-uc",
]
p = subprocess.run([sys.executable, P, "config"], input=("\n".join(links) + "\n").encode(), capture_output=True, check=True)
c = json.loads(p.stdout.decode())
err = p.stderr.decode()
fps = {}
for o in c["outbounds"]:
    t = o["tag"]
    if not t.startswith("out_"):
        continue
    ss = o["streamSettings"]
    fps[t] = (ss.get("realitySettings") or ss.get("tlsSettings") or {}).get("fingerprint")
assert fps["out_1"] == "safari", fps
assert fps["out_2"] == "safari", fps
assert fps["out_3"] == "safari", fps
assert fps["out_4"] == "firefox", fps
assert fps["out_5"] == "randomized", fps
assert fps["out_6"] == "random", fps
assert fps["out_7"] == "RANDOMIZED", fps
assert "chrome" not in fps.values(), fps
assert "fp=randomized" in err and "fp=RANDOMIZED" in err and "CurvePreferences" in err and "safari" in err, err
assert "fp=random " in err, err
print("FP_OK")
PYFP
)
[ "$o_fp" = "FP_OK" ] \
  && ok "T34 VLESS fp defaults to safari (never chrome) and warns on randomized/random" \
  || no "T34" "FP_OK" "$o_fp"

echo "────────────────────────────"
echo "  PASS=$pass  FAIL=$fail"
[ "$fail" = 0 ]
