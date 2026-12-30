#!/bin/bash
# goDNS — Copyright (c) 2026 potap1978. All rights reserved.
#
# goDNS — Offline test suite for lib/ipcert.py, lib/ipcert.sh, and cert_mode="ip"
# integration across lib/certs.sh, lib/engines/dnsdist.sh, and lib/selftest.sh.
#
# Runs anywhere (macOS bash 3.2+ and Ubuntu bash 5.2+), zero root, zero internet.
# System-mutating commands are stubbed and all state paths are sandboxed strictly
# BEFORE sourcing any project library (Guard #32 compliant).

set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

TEST_DIR=$(mktemp -d "${TMPDIR:-/tmp}/godns-ipcert-test.XXXXXX") || {
    echo "cannot create scratch directory" >&2
    exit 1
}
trap 'if [ -n "${MOCK_CA_PID:-}" ]; then kill "$MOCK_CA_PID" 2>/dev/null || true; wait "$MOCK_CA_PID" 2>/dev/null || true; fi; if [ -n "${MOCK_NGX_PID:-}" ]; then kill "$MOCK_NGX_PID" 2>/dev/null || true; wait "$MOCK_NGX_PID" 2>/dev/null || true; fi; rm -rf "$TEST_DIR"' EXIT

# ── Top-level sandbox paths (strictly BEFORE first source / .) ──────────
export GODNS_DIR="${TEST_DIR}/opt-godns"
export GODNS_ETC="${TEST_DIR}/etc-godns"
export GODNS_CONFIG="${GODNS_DIR}/config.json"
export GODNS_CERT_DIR="${GODNS_ETC}/cert"
export GODNS_STATS_DIR="${TEST_DIR}/var-lib-godns"
export GODNS_FILTERS_VAR="${TEST_DIR}/var-lib-godns/filters"
export DNSDIST_ETC="${TEST_DIR}/etc-dnsdist"
export DNSDIST_CONF="${DNSDIST_ETC}/dnsdist.conf"
export DNSDIST_DROPIN_DIR="${TEST_DIR}/systemd/dnsdist.service.d"
export DNSDIST_DROPIN="${DNSDIST_DROPIN_DIR}/10-godns.conf"
export IPCERT_UNIT_DIR="${TEST_DIR}/systemd"
export SYSTEMD_UNIT_DIR="${TEST_DIR}/systemd"
export LE_ROOT="${TEST_DIR}/etc-letsencrypt"
export GODNS_UFW_CONF="${TEST_DIR}/etc-ufw/ufw.conf"
export GODNS_LIB_DIR="${SCRIPT_DIR}/lib"
export GODNS_ACME_POLL_INTERVAL="0.05"
export GODNS_ACME_POLL_TIMEOUT="15"

mkdir -p "$GODNS_DIR" "$GODNS_ETC" "$GODNS_CERT_DIR" "$GODNS_STATS_DIR" \
         "$GODNS_FILTERS_VAR" "$DNSDIST_ETC" "$DNSDIST_DROPIN_DIR" \
         "$IPCERT_UNIT_DIR" "$LE_ROOT/live" "${TEST_DIR}/etc-ufw" "${TEST_DIR}/bin"

SYS_LOG="${TEST_DIR}/syscalls.log"
UFW_LOG="${TEST_DIR}/ufw.log"
UFW_STATUS_FILE="${TEST_DIR}/ufw.status"
: > "$SYS_LOG"
: > "$UFW_LOG"
printf 'ENABLED=yes\n' > "$GODNS_UFW_CONF"
printf 'Status: active\n\nTo                         Action      From\n--                         ------      ----\n22/tcp                     ALLOW       Anywhere\n' > "$UFW_STATUS_FILE"

# Sandboxed PATH stub for `ufw` so Python subprocess calls in lib/ipcert.py
# never invoke host ufw.
cat > "${TEST_DIR}/bin/ufw" <<EOF
#!/bin/sh
printf 'ufw %s\n' "\$*" >> "${UFW_LOG}"
if [ "\${1:-}" = "status" ]; then
    cat "${UFW_STATUS_FILE}"
    exit 0
fi
exit 0
EOF
chmod +x "${TEST_DIR}/bin/ufw"
export PATH="${TEST_DIR}/bin:${PATH}"

# ── Stub system-mutating commands BEFORE sourcing any library ───────────
systemctl() { printf 'systemctl %s\n' "$*" >> "$SYS_LOG"; return 0; }
userdel()   { printf 'userdel %s\n'   "$*" >> "$SYS_LOG"; return 0; }
useradd()   { printf 'useradd %s\n'   "$*" >> "$SYS_LOG"; return 0; }
ufw()       { "${TEST_DIR}/bin/ufw" "$@"; }
nft()       { printf 'nft %s\n'       "$*" >> "$SYS_LOG"; return 0; }
crontab()   { printf 'crontab %s\n'   "$*" >> "$SYS_LOG"; return 0; }
nginx()     { printf 'nginx %s\n'     "$*" >> "$SYS_LOG"; return 1; }

# shellcheck source=/dev/null
. "${SCRIPT_DIR}/lib/common.sh"
# shellcheck source=/dev/null
. "${SCRIPT_DIR}/lib/certs.sh"
# shellcheck source=/dev/null
. "${SCRIPT_DIR}/lib/ipcert.sh"
# shellcheck source=/dev/null
. "${SCRIPT_DIR}/lib/engine.sh"
# shellcheck source=/dev/null
. "${SCRIPT_DIR}/lib/selftest.sh"

PASS=0; FAIL=0
ok()   { PASS=$((PASS+1)); printf "  \033[0;32m✓\033[0m %s\n" "$1"; }
bad()  { FAIL=$((FAIL+1)); printf "  \033[0;31m✗\033[0m %s\n" "$1"; [ $# -gt 1 ] && printf "      \033[2m%s\033[0m\n" "$2"; }
eq()   { if [ "$2" = "$3" ]; then ok "$1"; else bad "$1" "expected [$2], got [$3]"; fi; }
head_() { printf "\n\033[1m── %s\033[0m\n" "$1"; }

file_mode() {
    stat -c '%a' "$1" 2>/dev/null || stat -f '%Lp' "$1" 2>/dev/null || echo "?"
}

command -v openssl >/dev/null 2>&1 || { echo "openssl required"; exit 1; }
command -v python3 >/dev/null 2>&1 || { echo "python3 required"; exit 1; }

# ── Embedded RFC 8555 Mock ACME CA (loopback) ───────────────────────────
CA_DIR="${TEST_DIR}/mock-ca"
mkdir -p "$CA_DIR"
CA_STATE="${CA_DIR}/state.json"
CA_PORT_FILE="${CA_DIR}/port"
cat > "${CA_DIR}/mock_acme.py" <<'PY'
import base64, hashlib, http.server, json, os, secrets, subprocess, sys, tempfile, threading, urllib.request

ca_dir = sys.argv[1]
state_path = sys.argv[2]
port_file = sys.argv[3]

ca_key = os.path.join(ca_dir, "ca.key")
ca_crt = os.path.join(ca_dir, "ca.crt")
subprocess.check_call([
    "openssl", "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1",
    "-nodes", "-days", "3650", "-keyout", ca_key, "-out", ca_crt,
    "-subj", "/CN=Mock Lets Encrypt Shortlived CA"
], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

def load_cfg():
    try:
        with open(state_path, "r", encoding="utf-8") as fh:
            return json.load(fh)
    except Exception:
        return {}

def save_cfg(doc):
    with open(state_path, "w", encoding="utf-8") as fh:
        json.dump(doc, fh)

def b64u_decode(s):
    pad = "=" * ((4 - len(s) % 4) % 4)
    return base64.urlsafe_b64decode(s + pad)

def jwk_thumbprint(jwk):
    raw = json.dumps(jwk, sort_keys=True, separators=(",", ":")).encode("ascii")
    return base64.urlsafe_b64encode(hashlib.sha256(raw).digest()).rstrip(b"=").decode("ascii")

class State:
    def __init__(self):
        self.lock = threading.Lock()
        self.nonces = set()
        self.jwk = None
        self.orders = {}
        self.authzs = {}
        self.certs = {}
        self.order_hits = 0

ST = State()

class Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass

    def _base(self):
        return "http://127.0.0.1:%d" % self.server.server_address[1]

    def _new_nonce(self):
        n = secrets.token_urlsafe(16)
        with ST.lock:
            ST.nonces.add(n)
        return n

    def _send(self, code, obj=None, raw=None, ctype="application/json", extra_hdrs=None):
        nonce = self._new_nonce()
        self.send_response(code)
        self.send_header("Replay-Nonce", nonce)
        if extra_hdrs:
            for k, v in extra_hdrs.items():
                self.send_header(k, v)
        if raw is not None:
            data = raw if isinstance(raw, bytes) else raw.encode("utf-8")
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
        elif obj is not None:
            data = json.dumps(obj).encode("utf-8")
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
        else:
            self.send_header("Content-Length", "0")
            self.end_headers()

    def do_HEAD(self):
        if self.path == "/new-nonce":
            self._send(200)
        else:
            self._send(404)

    def do_GET(self):
        if self.path == "/directory":
            cfg = load_cfg()
            meta = {}
            if cfg.get("advertise_shortlived", True):
                meta["profiles"] = {"shortlived": "Short-lived IP cert (~160h)"}
            else:
                meta["profiles"] = {"classic": "Classic 90d"}
            b = self._base()
            self._send(200, {
                "newNonce": b + "/new-nonce",
                "newAccount": b + "/new-account",
                "newOrder": b + "/new-order",
                "meta": meta,
            })
            return
        if self.path == "/stats":
            with ST.lock:
                hits = ST.order_hits
            self._send(200, {"order_hits": hits})
            return
        self._send(404)

    def _read_jws(self):
        clen = int(self.headers.get("Content-Length") or "0")
        raw = self.rfile.read(clen)
        doc = json.loads(raw.decode("utf-8"))
        prot = json.loads(b64u_decode(doc["protected"]).decode("utf-8"))
        pay_raw = doc.get("payload", "")
        pay = json.loads(b64u_decode(pay_raw).decode("utf-8")) if pay_raw else None
        nonce = prot.get("nonce")
        with ST.lock:
            valid_nonce = nonce in ST.nonces
            if valid_nonce:
                ST.nonces.discard(nonce)
        if not valid_nonce:
            self._send(400, {"type": "urn:ietf:params:acme:error:badNonce", "detail": "invalid nonce"},
                       ctype="application/problem+json")
            return None, None
        return prot, pay

    def do_POST(self):
        prot, pay = self._read_jws()
        if prot is None:
            return
        b = self._base()
        cfg = load_cfg()

        if self.path == "/new-account":
            if "jwk" in prot:
                ST.jwk = prot["jwk"]
            self._send(201, {"status": "valid"}, extra_hdrs={"Location": b + "/acct/1"})
            return

        if self.path == "/new-order":
            with ST.lock:
                ST.order_hits += 1
            if cfg.get("inject_bad_nonce_once"):
                cfg["inject_bad_nonce_once"] = False
                save_cfg(cfg)
                self._send(400, {"type": "urn:ietf:params:acme:error:badNonce", "detail": "injected badNonce"},
                           ctype="application/problem+json")
                return
            if cfg.get("inject_429"):
                self._send(429, {"type": "urn:ietf:params:acme:error:rateLimited", "detail": "too many certificates"},
                           ctype="application/problem+json", extra_hdrs={"Retry-After": "3600"})
                return
            if pay.get("profile") != "shortlived":
                self._send(400, {"type": "urn:ietf:params:acme:error:invalidProfile", "detail": "need shortlived"},
                           ctype="application/problem+json")
                return
            idents = pay.get("identifiers") or []
            if len(idents) != 1 or idents[0].get("type") != "ip":
                self._send(400, {"type": "urn:ietf:params:acme:error:unsupportedIdentifier", "detail": "ip only"},
                           ctype="application/problem+json")
                return
            ip_val = idents[0]["value"]
            oid = secrets.token_hex(6)
            aid = secrets.token_hex(6)
            tok = secrets.token_urlsafe(24)
            ST.authzs[aid] = {
                "id": aid, "ip": ip_val, "token": tok, "status": "pending",
                "challenge_url": b + "/chal/" + aid,
            }
            ST.orders[oid] = {
                "id": oid, "ip": ip_val, "authz_id": aid, "status": "pending",
                "cert_id": None,
            }
            self._send(201, {
                "status": "pending",
                "identifiers": idents,
                "authorizations": [b + "/authz/" + aid],
                "finalize": b + "/finalize/" + oid,
            }, extra_hdrs={"Location": b + "/order/" + oid})
            return

        if self.path.startswith("/authz/"):
            aid = self.path.split("/")[-1]
            az = ST.authzs.get(aid)
            if not az:
                self._send(404); return
            self._send(200, {
                "status": az["status"],
                "identifier": {"type": "ip", "value": az["ip"]},
                "challenges": [{"type": "http-01", "status": az["status"], "url": az["challenge_url"], "token": az["token"]}],
            })
            return

        if self.path.startswith("/chal/"):
            aid = self.path.split("/")[-1]
            az = ST.authzs.get(aid)
            if not az:
                self._send(404); return
            http_port = int(cfg.get("http01_port") or 18080)
            want = "%s.%s" % (az["token"], jwk_thumbprint(ST.jwk))
            try:
                req = urllib.request.Request(
                    "http://127.0.0.1:%d/.well-known/acme-challenge/%s" % (http_port, az["token"]),
                    headers={"Host": az["ip"]},
                )
                with urllib.request.urlopen(req, timeout=3) as resp:
                    got = resp.read(512).decode("ascii", "replace").strip()
                if resp.status == 200 and got == want:
                    az["status"] = "valid"
                    for o in ST.orders.values():
                        if o["authz_id"] == aid:
                            o["status"] = "ready"
                else:
                    az["status"] = "invalid"
            except Exception:
                az["status"] = "invalid"
            self._send(200, {"type": "http-01", "status": az["status"], "url": az["challenge_url"], "token": az["token"]})
            return

        if self.path.startswith("/order/"):
            oid = self.path.split("/")[-1]
            o = ST.orders.get(oid)
            if not o:
                self._send(404); return
            doc = {"status": o["status"], "finalize": b + "/finalize/" + oid}
            if o["cert_id"]:
                doc["certificate"] = b + "/cert/" + o["cert_id"]
            self._send(200, doc)
            return

        if self.path.startswith("/finalize/"):
            oid = self.path.split("/")[-1]
            o = ST.orders.get(oid)
            if not o:
                self._send(404); return
            csr_der = b64u_decode(pay["csr"])
            with tempfile.TemporaryDirectory(dir=ca_dir) as td:
                csr_p = os.path.join(td, "req.der")
                ext_p = os.path.join(td, "ext.cnf")
                leaf_p = os.path.join(td, "leaf.pem")
                with open(csr_p, "wb") as fh:
                    fh.write(csr_der)
                # Verify CSR signature + empty Subject + iPAddress SAN!
                txt = subprocess.check_output(
                    ["openssl", "req", "-inform", "DER", "-in", csr_p, "-verify", "-noout", "-text"],
                    stderr=subprocess.STDOUT, text=True
                )
                # Empty Subject check: Subject line has nothing after "Subject:"
                subj_lines = [ln for ln in txt.splitlines() if ln.strip().startswith("Subject:")]
                if not subj_lines or subj_lines[0].split("Subject:", 1)[1].strip() != "":
                    self._send(400, {"type": "urn:ietf:params:acme:error:badCSR", "detail": "CSR subject must be empty"},
                               ctype="application/problem+json")
                    return
                if "IP Address:" not in txt:
                    self._send(400, {"type": "urn:ietf:params:acme:error:badCSR", "detail": "CSR missing iPAddress SAN"},
                               ctype="application/problem+json")
                    return
                days = str(int(cfg.get("cert_days") or 7))
                with open(ext_p, "w", encoding="utf-8") as fh:
                    fh.write("basicConstraints=CA:FALSE\nsubjectAltName=IP:%s\nkeyUsage=digitalSignature\nextendedKeyUsage=serverAuth\n" % o["ip"])
                subprocess.check_call([
                    "openssl", "x509", "-req", "-inform", "DER", "-in", csr_p,
                    "-CA", ca_crt, "-CAkey", ca_key, "-CAcreateserial",
                    "-days", days, "-out", leaf_p, "-extfile", ext_p
                ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                with open(leaf_p, "r", encoding="utf-8") as f1, open(ca_crt, "r", encoding="utf-8") as f2:
                    chain = f1.read() + f2.read()
            cid = secrets.token_hex(6)
            ST.certs[cid] = chain
            o["cert_id"] = cid
            o["status"] = "valid"
            self._send(200, {"status": "valid", "certificate": b + "/cert/" + cid})
            return

        if self.path.startswith("/cert/"):
            cid = self.path.split("/")[-1]
            chain = ST.certs.get(cid)
            if not chain:
                self._send(404); return
            self._send(200, raw=chain, ctype="application/pem-certificate-chain")
            return

        self._send(404)

srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
with open(port_file, "w", encoding="utf-8") as fh:
    fh.write(str(srv.server_address[1]))
srv.serve_forever()
PY

# Pick an unused local TCP port for the standalone http-01 responder
HTTP01_PORT=$(python3 -c 'import socket; s=socket.socket(); s.bind(("127.0.0.1",0)); print(s.getsockname()[1]); s.close()')
printf '{"advertise_shortlived":true,"inject_bad_nonce_once":true,"inject_429":false,"http01_port":%s,"cert_days":7}\n' "$HTTP01_PORT" > "$CA_STATE"

python3 "${CA_DIR}/mock_acme.py" "$CA_DIR" "$CA_STATE" "$CA_PORT_FILE" </dev/null >/dev/null 2>&1 &
MOCK_CA_PID=$!
for _ in 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15 16 17 18 19 20; do
    [ -s "$CA_PORT_FILE" ] && break
    sleep 0.1
done
CA_PORT=$(cat "$CA_PORT_FILE")
export GODNS_ACME_DIRECTORY="http://127.0.0.1:${CA_PORT}/directory"
export GODNS_IPCERT_HTTP_PORT="$HTTP01_PORT"
export GODNS_IPCERT_HTTP_HOST="127.0.0.1"
export GODNS_IPCERT_SS_OUT=""

# ═══════════════════════════════════════════════════════════════════════
head_ "1. DER CSR empty Subject + iPAddress SAN (IPv4 & IPv6) + HTTPS redirect guard"
# ═══════════════════════════════════════════════════════════════════════
_csr_chk=$(python3 - "${SCRIPT_DIR}/lib" "$TEST_DIR" <<'PY'
import importlib.util, os, subprocess, sys, tempfile
spec = importlib.util.spec_from_file_location("ipcert", os.path.join(sys.argv[1], "ipcert.py"))
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)

crypto = m.OpensslCrypto()
with tempfile.TemporaryDirectory(dir=sys.argv[2]) as td:
    key = os.path.join(td, "k.pem")
    crypto.gen_ec(key)
    for ip_s, want in (("203.0.113.10", "IP Address:203.0.113.10"), ("2001:db8::42", "IP Address:2001:DB8:0:0:0:0:0:42")):
        der = m.build_csr_der(crypto, key, ip_s, td)
        p = os.path.join(td, "r.der")
        with open(p, "wb") as fh:
            fh.write(der)
        txt = subprocess.check_output(["openssl", "req", "-inform", "DER", "-in", p, "-verify", "-noout", "-text"],
                                      stderr=subprocess.STDOUT, text=True)
        subj = [l for l in txt.splitlines() if l.strip().startswith("Subject:")][0]
        assert subj.split("Subject:", 1)[1].strip() == "", "non-empty subject: %r" % subj
        assert want.lower() in txt.lower(), "missing %s in %s" % (want, txt)

# HTTPS-only redirect/URL guard
m._check_acme_url("https://acme-v02.api.letsencrypt.org/directory", allow_loopback_http=False)
for bad_u in ("http://acme-v02.api.letsencrypt.org/directory", "http://127.0.0.1/dir", "file:///etc/passwd"):
    try:
        m._check_acme_url(bad_u, allow_loopback_http=False)
        raise SystemExit("FAIL: accepted " + bad_u)
    except ValueError:
        pass
m._check_acme_url("http://127.0.0.1:8080/dir", allow_loopback_http=True)
print("OK")
PY
) || _csr_chk="ERR"
eq "DER CSR (IPv4 & IPv6, empty Subject, iPAddress 0x87) & HTTPS URL guard" "OK" "$_csr_chk"

# ═══════════════════════════════════════════════════════════════════════
head_ "2. Happy path ACME issuance: shortlived profile, badNonce retry, UFW temp rule"
# ═══════════════════════════════════════════════════════════════════════
: > "$UFW_LOG"
ISSUE_JSON=$(GODNS_IPCERT_TEST_UFW=1 ipcert_issue --ip 203.0.113.10 --json)
ISSUE_RC=$?
eq "ipcert_issue happy path rc=0 (with 1 injected badNonce retry)" "0" "$ISSUE_RC"
_iss_check=$(python3 - "$ISSUE_JSON" <<'PY'
import json, sys
d = json.loads(sys.argv[1])
assert d["ok"] is True and d["issued"] is True and d["via"] == "standalone", d
assert d["cert"]["state"] == "valid" and d["cert"]["ip"] == "203.0.113.10", d
assert d["cert"]["profile"] == "shortlived" and d["cert"]["serving"] is True, d
assert len(d["cert"]["sha256"].split(":")) == 32, d["cert"]["sha256"]
print("OK")
PY
) || _iss_check="ERR"
eq "issued shortlived IP cert metadata & SHA-256 fingerprint valid" "OK" "$_iss_check"

if [ -L "${GODNS_ETC}/tls/ip/current" ] \
   && [ -f "${GODNS_ETC}/tls/ip/current/fullchain.pem" ] \
   && [ -f "${GODNS_ETC}/tls/ip/current/privkey.pem" ]; then
    ok "atomic current symlink + fullchain.pem + privkey.pem installed"
else
    bad "missing current symlink or cert files"
fi

if grep -q 'ufw allow proto tcp from any to 203.0.113.10 port 80 comment godns-ipcert' "$UFW_LOG" \
   && grep -q 'ufw delete allow proto tcp from any to 203.0.113.10 port 80' "$UFW_LOG" \
   && ! grep -q 'ufw delete allow 80/tcp$' "$UFW_LOG"; then
    ok "temporary UFW :80 rule scoped strictly to target IPv4 and deleted in finally"
else
    bad "UFW temporary rule lifecycle failed" "$(cat "$UFW_LOG")"
fi

if [ -f "${IPCERT_UNIT_DIR}/godns-ipcert.timer" ] && [ -f "${IPCERT_UNIT_DIR}/godns-ipcert.service" ] \
   && grep -q -- '--ipcert-tick' "${IPCERT_UNIT_DIR}/godns-ipcert.service"; then
    ok "godns-ipcert.timer & godns-ipcert.service armed on issuance"
else
    bad "godns-ipcert systemd timer units missing"
fi

# Idempotent second issue without --force keeps valid cert
KEPT_JSON=$(ipcert_issue --ip 203.0.113.10 --json)
_kept_ok=$(python3 - "$KEPT_JSON" <<'PY'
import json, sys
d = json.loads(sys.argv[1])
print("OK" if d.get("ok") and d.get("kept") and not d.get("issued") else "BAD")
PY
) || _kept_ok="ERR"
eq "second ipcert_issue without --force keeps valid cert" "OK" "$_kept_ok"

# Pre-existing UFW 80/tcp rule must NOT be added or deleted for IPv4
printf 'Status: active\n\nTo                         Action      From\n--                         ------      ----\n80/tcp                     ALLOW       Anywhere\n' > "$UFW_STATUS_FILE"
: > "$UFW_LOG"
GODNS_IPCERT_TEST_UFW=1 ipcert_issue --ip 203.0.113.10 --force --json >/dev/null
if ! grep -q 'ufw allow' "$UFW_LOG" && ! grep -q 'ufw delete allow' "$UFW_LOG"; then
    ok "pre-existing UFW 80/tcp rule left untouched (not added or deleted)"
else
    bad "touched pre-existing UFW 80/tcp rule" "$(cat "$UFW_LOG")"
fi

# Wave 1 Fix #7: pre-existing IPv4 80/tcp ALLOW Anywhere + IPv6 target_ip MUST NOT delete global 80/tcp
: > "$UFW_LOG"
GODNS_IPCERT_TEST_UFW=1 ipcert_issue --ip 2001:db8::42 --force --json >/dev/null
if grep -q 'ufw allow proto tcp from any to 2001:db8::42 port 80 comment godns-ipcert' "$UFW_LOG" \
   && grep -q 'ufw delete allow proto tcp from any to 2001:db8::42 port 80' "$UFW_LOG" \
   && ! grep -q 'ufw delete allow 80/tcp' "$UFW_LOG"; then
    ok "Fix #7: IPv6 issuance with pre-existing IPv4 80/tcp opens/deletes only to 2001:db8::42 port 80"
else
    bad "Fix #7: IPv6 UFW rule scoping failed" "$(cat "$UFW_LOG")"
fi
# Restore IPv4 cert as current for subsequent sections
ipcert_issue --ip 203.0.113.10 --force --json >/dev/null

# ═══════════════════════════════════════════════════════════════════════
head_ "3. ssl-cert secret isolation (Rulebook S3)"
# ═══════════════════════════════════════════════════════════════════════
mkdir -p "${GODNS_ETC}/webui" "${GODNS_ETC}/filters" "${GODNS_ETC}/tls/self"
chmod 0755 "${GODNS_ETC}/webui" "${GODNS_ETC}/filters" "${GODNS_ETC}/tls/acme" "${GODNS_ETC}/tls/self"
for sf in bot.env github.env setup.json users.json config.json; do
    printf 'placeholder=1\n' > "${GODNS_ETC}/${sf}"
    chmod 0644 "${GODNS_ETC}/${sf}"
done
chmod 0644 "${GODNS_ETC}/tls/ip/meta.json" "${GODNS_ETC}/tls/acme/account-le.key"

ipcert_grant_dnsdist_access "_dnsdist"
_iso_bad=""
for sd in "${GODNS_ETC}/webui" "${GODNS_ETC}/filters" "${GODNS_ETC}/tls/acme" "${GODNS_ETC}/tls/self"; do
    m=$(file_mode "$sd")
    [ "$m" = "700" ] || _iso_bad="${_iso_bad} ${sd}=${m}"
done
for sf in "${GODNS_ETC}/bot.env" "${GODNS_ETC}/github.env" "${GODNS_ETC}/setup.json" \
          "${GODNS_ETC}/users.json" "${GODNS_ETC}/config.json" \
          "${GODNS_ETC}/tls/ip/meta.json" "${GODNS_ETC}/tls/acme/account-le.key"; do
    m=$(file_mode "$sf")
    [ "$m" = "600" ] || _iso_bad="${_iso_bad} ${sf}=${m}"
done
for td in "${GODNS_ETC}" "${GODNS_ETC}/tls" "${GODNS_ETC}/tls/ip" "$(cd "${GODNS_ETC}/tls/ip/current" && pwd -P)"; do
    m=$(file_mode "$td")
    [ "$m" = "750" ] || _iso_bad="${_iso_bad} ${td}=${m}"
done
for tf in "$(cd "${GODNS_ETC}/tls/ip/current" && pwd -P)/privkey.pem" "$(cd "${GODNS_ETC}/tls/ip/current" && pwd -P)/fullchain.pem"; do
    m=$(file_mode "$tf")
    [ "$m" = "640" ] || _iso_bad="${_iso_bad} ${tf}=${m}"
done
eq "ssl-cert isolation enforces 0700/0600 on secrets and 0750/0640 on ip cert path" "" "$_iso_bad"

# ═══════════════════════════════════════════════════════════════════════
head_ "4. 429 Retry-After persistence & local cooldown"
# ═══════════════════════════════════════════════════════════════════════
printf '{"advertise_shortlived":true,"inject_bad_nonce_once":false,"inject_429":true,"http01_port":%s,"cert_days":7}\n' "$HTTP01_PORT" > "$CA_STATE"
RL_RC=0
RL_JSON=$(ipcert_issue --ip 203.0.113.10 --force --json) || RL_RC=$?
[ "$RL_RC" -ne 0 ] && ok "429 rateLimited returns non-zero rc=$RL_RC" || bad "expected non-zero rc on 429"
_rl_ok=$(python3 - "$RL_JSON" "${GODNS_ETC}/tls/ip/meta.json" <<'PY'
import json, sys
d = json.loads(sys.argv[1])
m = json.load(open(sys.argv[2]))
assert d["ok"] is False and d["reason"] == "limit" and d.get("retry_after"), d
assert m["last_try"]["reason"] == "limit" and m["last_try"]["retry_after"] == d["retry_after"], m
print("OK")
PY
) || _rl_ok="ERR"
eq "429 Retry-After persisted in meta.json" "OK" "$_rl_ok"

# Verify non-forced call respects persisted Retry-After locally with 0 CA order hits
HITS_BEFORE=$(python3 -c "import json,urllib.request; print(json.load(urllib.request.urlopen('http://127.0.0.1:${CA_PORT}/stats'))['order_hits'])")
RL2_RC=0
RL2_JSON=$(ipcert_issue --ip 203.0.113.11 --json) || RL2_RC=$?
HITS_AFTER=$(python3 -c "import json,urllib.request; print(json.load(urllib.request.urlopen('http://127.0.0.1:${CA_PORT}/stats'))['order_hits'])")
if [ "$RL2_RC" -ne 0 ] && [ "$HITS_BEFORE" = "$HITS_AFTER" ] && printf '%s' "$RL2_JSON" | grep -q '"reason": "limit"'; then
    ok "persisted Retry-After blocks retry locally with 0 CA requests"
else
    bad "Retry-After cooldown did not short-circuit" "before=$HITS_BEFORE after=$HITS_AFTER out=$RL2_JSON"
fi

# ═══════════════════════════════════════════════════════════════════════
head_ "5. Port 80 busy refusal + self-signed fallback + nginx read-only webroot"
# ═══════════════════════════════════════════════════════════════════════
printf '{"advertise_shortlived":true,"inject_bad_nonce_once":false,"inject_429":false,"http01_port":%s,"cert_days":7}\n' "$HTTP01_PORT" > "$CA_STATE"
P80_RC=0
P80_JSON=$(GODNS_IPCERT_SS_OUT="LISTEN 0 128 0.0.0.0:${HTTP01_PORT} 0.0.0.0:* users:((\"caddy\",pid=999,fd=3))" \
           ipcert_issue --ip 203.0.113.20 --force --self-signed-fallback --json) || P80_RC=$?
eq "foreign port 80 holder returns exit code 3" "3" "$P80_RC"
_p80_ok=$(python3 - "$P80_JSON" <<'PY'
import json, os, sys
d = json.loads(sys.argv[1])
assert d["ok"] is False and d["reason"] == "port80" and "caddy" in d["text"], d
assert d.get("fallback") == "self_signed", d
ss = d["self_signed"]
assert ss["created"] is True and "203.0.113.20" in ss["ips"], ss
assert os.path.isfile(ss["fullchain"]) and os.path.isfile(ss["privkey"]), ss
assert len(ss["sha256"].split(":")) == 32, ss["sha256"]
print("OK")
PY
) || _p80_ok="ERR"
eq "port80 refusal generates self-signed fallback with IP SAN & SHA-256 fingerprint" "OK" "$_p80_ok"
eq "self-signed privkey mode is 0600" "600" "$(file_mode "${GODNS_ETC}/tls/self/privkey.pem")"

SS2_JSON=$(ipcert_ensure_self --ip 203.0.113.20 --json)
_ss2_ok=$(python3 - "$SS2_JSON" <<'PY'
import json, sys
d = json.loads(sys.argv[1])
print("OK" if d.get("ok") and d.get("created") is False else "BAD")
PY
) || _ss2_ok="ERR"
eq "ipcert_ensure_self is idempotent when existing cert covers IP" "OK" "$_ss2_ok"

# Private IP refusal
PRIV_RC=0
PRIV_JSON=$(ipcert_issue --ip 192.168.1.50 --force --json) || PRIV_RC=$?
if [ "$PRIV_RC" -ne 0 ] && printf '%s' "$PRIV_JSON" | grep -q '"reason": "private"'; then
    ok "RFC1918 private IP refused with reason=private"
else
    bad "RFC1918 private IP was not refused" "$PRIV_JSON"
fi

# Safe read-only nginx webroot responder (when nginx owns port and serves webroot)
NGX_ROOT="${TEST_DIR}/mock-nginx-webroot"
mkdir -p "${NGX_ROOT}/.well-known/acme-challenge"
NGX_PORT_FILE="${TEST_DIR}/mock-nginx.port"
python3 - "$NGX_ROOT" "$NGX_PORT_FILE" <<'PY' >/dev/null 2>&1 &
import functools, http.server, sys
handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=sys.argv[1])
class Quiet(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *a): pass
h = functools.partial(Quiet, directory=sys.argv[1])
srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), h)
open(sys.argv[2], "w").write(str(srv.server_address[1]))
srv.serve_forever()
PY
MOCK_NGX_PID=$!
for _ in 1 2 3 4 5 6 7 8 9 10; do [ -s "$NGX_PORT_FILE" ] && break; sleep 0.1; done
NGX_PORT=$(cat "$NGX_PORT_FILE")
printf '{"advertise_shortlived":true,"inject_bad_nonce_once":false,"inject_429":false,"http01_port":%s,"cert_days":7}\n' "$NGX_PORT" > "$CA_STATE"
WR_JSON=$(GODNS_IPCERT_HTTP_PORT="$NGX_PORT" \
          GODNS_IPCERT_WEBROOT="$NGX_ROOT" \
          GODNS_IPCERT_SS_OUT="LISTEN 0 128 0.0.0.0:${NGX_PORT} 0.0.0.0:* users:((\"nginx\",pid=777,fd=6))" \
          ipcert_issue --ip 203.0.113.10 --force --json)
WR_RC=$?
if [ "$WR_RC" -eq 0 ] && printf '%s' "$WR_JSON" | grep -q '"via": "webroot"'; then
    ok "read-only nginx ACME webroot verified via live probe and issued without touching nginx configs"
else
    bad "nginx webroot issuance failed" "rc=$WR_RC out=$WR_JSON"
fi
kill "$MOCK_NGX_PID" 2>/dev/null || true; wait "$MOCK_NGX_PID" 2>/dev/null || true; MOCK_NGX_PID=""

# ═══════════════════════════════════════════════════════════════════════
head_ "6. <72h renewal via ipcert_tick + engine_reload_certs + KEEP=2 GC"
# ═══════════════════════════════════════════════════════════════════════
# Issue a 2-day (48h < 72h) cert so status becomes "expiring"
printf '{"advertise_shortlived":true,"inject_bad_nonce_once":false,"inject_429":false,"http01_port":%s,"cert_days":2}\n' "$HTTP01_PORT" > "$CA_STATE"
ipcert_issue --ip 203.0.113.10 --force --json >/dev/null
EXP_ST=$(ipcert_status_json "203.0.113.10")
_exp_ok=$(python3 - "$EXP_ST" <<'PY'
import json, sys
d = json.loads(sys.argv[1])
print("OK" if d["state"] == "expiring" and d["hours_left"] < 72 else "BAD:%s" % d["state"])
PY
) || _exp_ok="ERR"
eq "48h remaining cert reports state=expiring (<72h threshold)" "OK" "$_exp_ok"

# Configure cert_mode=ip and stub engine_reload_certs; next CA issuance gives 7d cert
printf '{"cert_mode":"ip","cert_host":"203.0.113.10","domain":"","doh_port":443,"dot_port":853,"dot_enabled":"yes","doh_path":"secret-ip-path","upstreams":"cloudflare|dot|1.1.1.1|853|one.one.one.one"}\n' > "$GODNS_CONFIG"
printf '{"advertise_shortlived":true,"inject_bad_nonce_once":false,"inject_429":false,"http01_port":%s,"cert_days":7}\n' "$HTTP01_PORT" > "$CA_STATE"
RELOAD_FLAG="${TEST_DIR}/reload.called"
rm -f "$RELOAD_FLAG"
engine_reload_certs() { echo "RELOADED" > "$RELOAD_FLAG"; return 0; }
TICK_JSON=$(ipcert_tick --ip 203.0.113.10)
TICK_RC=$?
_tick_ok=$(python3 - "$TICK_JSON" <<'PY'
import json, sys
d = json.loads(sys.argv[1])
print("OK" if d.get("ok") and d.get("action") == "renewed" and d.get("renewed") is True and d["cert"]["state"] == "valid" else "BAD")
PY
) || _tick_ok="ERR"
eq "ipcert_tick renews expiring (<72h) cert and restores state=valid" "OK" "$_tick_ok"
[ -f "$RELOAD_FLAG" ] && ok "ipcert_tick calls engine_reload_certs when cert_mode=ip and renewed" \
    || bad "ipcert_tick did not trigger engine_reload_certs"

# Verify KEEP=2 stamp GC
STAMP_CNT=$(find "${GODNS_ETC}/tls/ip" -mindepth 1 -maxdepth 1 -type d -name '20*' | wc -l | tr -d ' ')
if [ "$STAMP_CNT" -le 2 ] && [ "$STAMP_CNT" -ge 1 ]; then
    ok "atomic storage GC keeps at most 2 stamp directories (found ${STAMP_CNT})"
else
    bad "GC left ${STAMP_CNT} stamp directories (expected <=2)"
fi

# Second tick on valid cert is a quiet no-op
rm -f "$RELOAD_FLAG"
TICK2_JSON=$(ipcert_tick --ip 203.0.113.10)
if printf '%s' "$TICK2_JSON" | grep -q '"action": "none"' && [ ! -f "$RELOAD_FLAG" ]; then
    ok "ipcert_tick is a no-op when >=72h remain"
else
    bad "ipcert_tick unexpectedly renewed valid cert" "$TICK2_JSON"
fi

# ═══════════════════════════════════════════════════════════════════════
head_ "7. cert_mode=ip integration in certs.sh, dnsdist.sh, and selftest.sh"
# ═══════════════════════════════════════════════════════════════════════
# Test IPv4 & compressed IPv6 SAN matching in certs_covers_name
ipcert_ensure_self --ip "203.0.113.10,2001:db8::42" --force --json >/dev/null
if certs_covers_name "${GODNS_ETC}/tls/self/fullchain.pem" "203.0.113.10" \
   && certs_covers_name "${GODNS_ETC}/tls/self/fullchain.pem" "2001:db8::42" \
   && certs_covers_name "${GODNS_ETC}/tls/self/fullchain.pem" "[2001:db8::42]" \
   && ! certs_covers_name "${GODNS_ETC}/tls/self/fullchain.pem" "203.0.113.99"; then
    ok "certs_covers_name matches IPv4 & compressed IPv6 SANs accurately"
else
    bad "certs_covers_name IPv4/IPv6 SAN match failed"
fi

# dnsdist cert_file / key_file / render_config with cert_mode=ip & empty domain
engine_load dnsdist >/dev/null 2>&1
eq "dnsdist_cert_file resolves tls/ip/current/fullchain.pem in cert_mode=ip" \
    "${GODNS_ETC}/tls/ip/current/fullchain.pem" "$(dnsdist_cert_file)"
eq "dnsdist_key_file resolves tls/ip/current/privkey.pem in cert_mode=ip" \
    "${GODNS_ETC}/tls/ip/current/privkey.pem" "$(dnsdist_key_file)"
if dnsdist_render_config "${TEST_DIR}/ip_mode.conf" >/dev/null 2>&1 \
   && grep -q "${GODNS_ETC}/tls/ip/current/fullchain.pem" "${TEST_DIR}/ip_mode.conf" \
   && ! grep -q "SNIRule(" "${TEST_DIR}/ip_mode.conf"; then
    ok "dnsdist_render_config succeeds with cert_mode=ip and empty domain"
else
    bad "dnsdist_render_config failed for cert_mode=ip"
fi

# selftest.sh IP DoH URL (IPv4 & bracketed IPv6), 160h shortlived expiry, IP SAN check, Apple profile
godns_public_ip() { printf '203.0.113.10'; }
selftest_load_ctx
eq "selftest_load_ctx detects cert_mode=ip & ST_HOST_IS_IP=yes" "ip|yes|203.0.113.10" "${ST_CERT_MODE}|${ST_HOST_IS_IP}|${ST_DOMAIN}"
eq "st_doh_url builds clean IPv4 DoH URL (port 443 omitted)" "https://203.0.113.10/secret-ip-path" "$(st_doh_url "$ST_DOH_PATH")"

_v6_url=$(ST_DOMAIN="2001:db8::42" ST_DOH_PORT="4443" st_doh_url "secret-ip-path")
eq "st_doh_url brackets IPv6 literal with custom port" "https://[2001:db8::42]:4443/secret-ip-path" "$_v6_url"

# Verify st_chk_tls_expiry passes on 160h shortlived cert (would fail 7-day 604800s check!)
# and st_chk_tls_san_android verifies IP SAN in cert_mode=ip
_st_ip_chk=$(
    ST_CERT_PEM="${GODNS_ETC}/tls/ip/current/fullchain.pem"
    ST_CERT_MODE="ip"
    ST_HOST_IS_IP="yes"
    ST_DOMAIN="203.0.113.10"
    st_fetch_cert() { return 0; }
    selftest_dot_on() { return 0; }
    st_note() { :; }
    st_chk_tls_expiry || exit 11
    st_chk_tls_san_android || exit 12
    echo "OK"
) || _st_ip_chk="ERR:$?"
eq "selftest st_chk_tls_expiry (160h shortlived) & st_chk_tls_san_android (IP SAN) pass" "OK" "$_st_ip_chk"

MC_OUT=$(st_apple_profile_write "${TEST_DIR}/ip.mobileconfig")
if [ -f "$MC_OUT" ] && grep -q 'https://203.0.113.10/secret-ip-path' "$MC_OUT"; then
    ok "st_apple_profile_write builds valid IP DoH mobileconfig"
else
    bad "st_apple_profile_write failed for cert_mode=ip"
fi

# ═══════════════════════════════════════════════════════════════════════
head_ "8. v1.3.1 per-IP :80 ACME isolation & direct StandaloneResponder bind"
# ═══════════════════════════════════════════════════════════════════════
_p80_iso=$(python3 - "$SCRIPT_DIR/lib/ipcert.py" <<'PY'
import importlib.util, os, socket, sys, urllib.request

spec = importlib.util.spec_from_file_location("ipcert_iso", sys.argv[1])
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)

# 1) _parse_ss_port_holders handles both `ss -Hlntp` and `ss -Hlnptu` formats & per-IP isolation
ss_ip1_only = (
    'LISTEN 0 511 203.0.113.10:80 0.0.0.0:* users:(("nginx",pid=101,fd=6))\n'
    'tcp LISTEN 0 511 203.0.113.10:80 0.0.0.0:* users:(("nginx",pid=101,fd=6))\n'
)
assert m._parse_ss_port_holders(ss_ip1_only, 80, "203.0.113.20") == []
assert len(m._parse_ss_port_holders(ss_ip1_only, 80, "203.0.113.10")) == 2

# 2) IP1:80 + [::]:80 coexisting -> [::]:80 is IPV6_V6ONLY=1 -> IPv4 IP2:80 is FREE, IPv6 still conflicts
ss_ip1_and_v6 = (
    'tcp LISTEN 0 511 203.0.113.10:80 0.0.0.0:* users:(("nginx",pid=101,fd=6))\n'
    'tcp LISTEN 0 511 [::]:80 [::]:* users:(("nginx",pid=101,fd=7))\n'
)
assert m._parse_ss_port_holders(ss_ip1_and_v6, 80, "203.0.113.20") == []
assert len(m._parse_ss_port_holders(ss_ip1_and_v6, 80, "2001:db8::20")) == 1

# 3) Standalone [::]:80 (dual-stack) conflicts with IPv4 IP2:80; 0.0.0.0:80 conflicts with IPv4, not IPv6
ss_v6_alone = 'LISTEN 0 511 [::]:80 [::]:* users:(("caddy",pid=202,fd=5))\n'
assert len(m._parse_ss_port_holders(ss_v6_alone, 80, "203.0.113.20")) == 1
ss_v4_wild = 'LISTEN 0 511 0.0.0.0:80 0.0.0.0:* users:(("caddy",pid=202,fd=5))\n'
assert len(m._parse_ss_port_holders(ss_v4_wild, 80, "203.0.113.20")) == 1
assert m._parse_ss_port_holders(ss_v4_wild, 80, "2001:db8::20") == []

# 4) choose_responder binds directly to local target_ip when IP1:80 is busy,
#    and falls back to 0.0.0.0 / :: when target_ip is NOT on local interfaces (1:1 NAT)
saved_env = {k: os.environ.get(k) for k in (
    "GODNS_IPCERT_HTTP_PORT", "GODNS_IPCERT_HTTP_HOST",
    "GODNS_IPCERT_SS_OUT", "GODNS_IPCERT_LOCAL_IPS"
)}
try:
    os.environ["GODNS_IPCERT_HTTP_PORT"] = "80"
    os.environ.pop("GODNS_IPCERT_HTTP_HOST", None)
    os.environ["GODNS_IPCERT_SS_OUT"] = ss_ip1_and_v6
    os.environ["GODNS_IPCERT_LOCAL_IPS"] = "203.0.113.10,203.0.113.20"
    r_local = m.choose_responder("203.0.113.20")
    assert isinstance(r_local, m.StandaloneResponder) and r_local.host == "203.0.113.20", r_local.host

    # NAT case: target_ip absent from local NICs -> wildcard fallback
    os.environ["GODNS_IPCERT_LOCAL_IPS"] = "10.0.0.5"
    r_nat4 = m.choose_responder("203.0.113.20")
    assert isinstance(r_nat4, m.StandaloneResponder) and r_nat4.host == "0.0.0.0", r_nat4.host
    os.environ["GODNS_IPCERT_SS_OUT"] = ""
    r_nat6 = m.choose_responder("2001:db8::20")
    assert isinstance(r_nat6, m.StandaloneResponder) and r_nat6.host == "::", r_nat6.host

    # 5) Live loopback bind proof: StandaloneResponder binds directly to 127.0.0.1 and serves HTTP-01
    os.environ["GODNS_IPCERT_LOCAL_IPS"] = "127.0.0.1,::1"
    resp = m.StandaloneResponder(port=0, target_ip="127.0.0.1")
    assert resp.host == "127.0.0.1", resp.host
    resp.start()
    try:
        resp.put("tok-iso-v4", "tok-iso-v4.thumb")
        with urllib.request.urlopen(f"http://127.0.0.1:{resp.port}/.well-known/acme-challenge/tok-iso-v4", timeout=3) as u:
            assert u.status == 200 and u.read().decode() == "tok-iso-v4.thumb"
    finally:
        resp.stop()

    # Live EADDRNOTAVAIL fallback proof on non-local IP (when local_ips says it was local)
    os.environ["GODNS_IPCERT_LOCAL_IPS"] = "203.0.113.20"
    resp_fb = m.StandaloneResponder(port=0, target_ip="203.0.113.20")
    assert resp_fb.host == "203.0.113.20"
    resp_fb.start()
    try:
        assert resp_fb.host == "0.0.0.0", f"expected EADDRNOTAVAIL fallback to 0.0.0.0, got {resp_fb.host}"
    finally:
        resp_fb.stop()

    # IPv6 ::1 bind with IPV6_V6ONLY=1 (when kernel IPv6 loopback is enabled)
    try:
        s6 = socket.socket(socket.AF_INET6, socket.SOCK_STREAM)
        s6.bind(("::1", 0))
        s6.close()
        have_v6_lo = True
    except OSError:
        have_v6_lo = False
    if have_v6_lo:
        os.environ["GODNS_IPCERT_LOCAL_IPS"] = "::1"
        resp6 = m.StandaloneResponder(port=0, target_ip="::1")
        assert resp6.host == "::1", resp6.host
        resp6.start()
        try:
            v6only_val = resp6.srv.socket.getsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY)
            assert v6only_val == 1, f"expected IPV6_V6ONLY=1, got {v6only_val}"
            resp6.put("tok-iso-v6", "tok-iso-v6.thumb")
            with urllib.request.urlopen(f"http://[::1]:{resp6.port}/.well-known/acme-challenge/tok-iso-v6", timeout=3) as u:
                assert u.status == 200 and u.read().decode() == "tok-iso-v6.thumb"
        finally:
            resp6.stop()
finally:
    for k, v in saved_env.items():
        if v is None:
            os.environ.pop(k, None)
        else:
            os.environ[k] = v

print("OK")
PY
) || _p80_iso="ERR:$?"
eq "ipcert.py isolates IP2:80 from IP1:80, binds target_ip directly (NAT/IPV6_V6ONLY safe)" "OK" "$_p80_iso"

# ═══════════════════════════════════════════════════════════════════════
head_ "9. ipcert_remove cleans up timer units and TLS files"
# ═══════════════════════════════════════════════════════════════════════
ipcert_remove
if [ ! -e "${GODNS_ETC}/tls/ip" ] && [ ! -e "${GODNS_ETC}/tls/acme" ] \
   && [ ! -e "${GODNS_ETC}/tls/self" ] && [ ! -e "${IPCERT_UNIT_DIR}/godns-ipcert.timer" ]; then
    ok "ipcert_remove deleted timer units and all tls/{ip,acme,self} state"
else
    bad "ipcert_remove left files behind"
fi

# ═══════════════════════════════════════════════════════════════════════
head_ "10. v1.3.6 Wave 2A: additive nginx webroot ACME fallback & rollback"
# ═══════════════════════════════════════════════════════════════════════
ADD_DIR="${TEST_DIR}/additive-ngx"
mkdir -p "${ADD_DIR}/etc-nginx/conf.d" "${ADD_DIR}/etc-nginx/sites-available" "${ADD_DIR}/webroot"
NEIGH_VLESS="${ADD_DIR}/etc-nginx/sites-available/govless.conf"
NEIGH_CDN="${ADD_DIR}/etc-nginx/conf.d/gocdn-ws.conf"
printf 'server { listen 80; server_name vless.example.com; return 301 https://$host$request_uri; }\n' > "$NEIGH_VLESS"
printf 'server { listen 80; server_name cdn.example.com; location / { return 200 ok; } }\n' > "$NEIGH_CDN"
VLESS_BEFORE=$(cat "$NEIGH_VLESS")
CDN_BEFORE=$(cat "$NEIGH_CDN")

ADD_CONF="${ADD_DIR}/etc-nginx/conf.d/godns-acme.conf"
ADD_WEBROOT="${ADD_DIR}/webroot/acme-webroot"
ADD_STATE="${ADD_DIR}/ngx-reloaded.state"
ADD_LOG="${ADD_DIR}/mock-nginx.log"
ADD_FAIL_FLAG="${ADD_DIR}/fail-nginx-t"
: > "$ADD_LOG"

# Mock nginx binary: validates godns-acme.conf syntax (-t), reloads into state (-s reload)
MOCK_NGX_BIN="${ADD_DIR}/mock-nginx"
cat > "$MOCK_NGX_BIN" <<EOF
#!/bin/sh
printf 'nginx %s\n' "\$*" >> "${ADD_LOG}"
if [ "\${1:-}" = "-t" ]; then
    if [ -f "${ADD_FAIL_FLAG}" ]; then
        echo "nginx: [emerg] invalid directive in ${ADD_CONF}" >&2
        exit 1
    fi
    if [ -f "${ADD_CONF}" ]; then
        grep -q 'location \^~ /.well-known/acme-challenge/' "${ADD_CONF}" || { echo "missing acme location" >&2; exit 1; }
    fi
    exit 0
fi
if [ "\${1:-}" = "-s" ] && [ "\${2:-}" = "reload" ]; then
    if [ -f "${ADD_CONF}" ]; then
        printf 'ACTIVE\n' > "${ADD_STATE}"
    else
        printf 'INACTIVE\n' > "${ADD_STATE}"
    fi
    exit 0
fi
if [ "\${1:-}" = "-T" ]; then
    echo "# mock nginx -T without pre-existing webroot"
    exit 0
fi
exit 0
EOF
chmod +x "$MOCK_NGX_BIN"

# Live mock nginx HTTP server: only serves ADD_WEBROOT when ADD_STATE == ACTIVE (proves drop-in + reload)
ADD_PORT_FILE="${ADD_DIR}/ngx.port"
python3 - "$ADD_WEBROOT" "$ADD_STATE" "$ADD_PORT_FILE" <<'PY' >/dev/null 2>&1 &
import http.server, os, sys

webroot, state_file, port_file = sys.argv[1], sys.argv[2], sys.argv[3]

class MockNginx(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        active = False
        try:
            active = open(state_file, "r", encoding="utf-8").read().strip() == "ACTIVE"
        except OSError:
            pass
        if active and self.path.startswith("/.well-known/acme-challenge/"):
            tok = self.path[len("/.well-known/acme-challenge/"):].split("?", 1)[0]
            p = os.path.join(webroot, ".well-known", "acme-challenge", tok)
            if os.path.isfile(p):
                data = open(p, "rb").read()
                self.send_response(200)
                self.send_header("Content-Type", "text/plain")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
                return
        self.send_response(404)
        self.send_header("Content-Length", "0")
        self.end_headers()

srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), MockNginx)
open(port_file, "w", encoding="utf-8").write(str(srv.server_address[1]))
srv.serve_forever()
PY
MOCK_NGX_PID=$!
for _ in 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15 16 17 18 19 20; do
    [ -s "$ADD_PORT_FILE" ] && break
    sleep 0.1
done
ADD_PORT=$(cat "$ADD_PORT_FILE")
printf '{"advertise_shortlived":true,"inject_bad_nonce_once":false,"inject_429":false,"http01_port":%s,"cert_days":7}\n' "$ADD_PORT" > "$CA_STATE"

# 10a) nginx holds 0.0.0.0:port -> additive godns-acme.conf created, validated, reloaded, issued, cleaned up
ADD_JSON=$(GODNS_IPCERT_HTTP_PORT="$ADD_PORT" \
           GODNS_IPCERT_HTTP_HOST="127.0.0.1" \
           GODNS_ACME_WEBROOT="$ADD_WEBROOT" \
           GODNS_NGINX_ACME_CONF="$ADD_CONF" \
           GODNS_NGINX_BIN="$MOCK_NGX_BIN" \
           GODNS_IPCERT_SS_OUT="LISTEN 0 511 0.0.0.0:${ADD_PORT} 0.0.0.0:* users:((\"nginx\",pid=888,fd=6))" \
           ipcert_issue --ip 203.0.113.20 --force --json)
ADD_RC=$?
_add_ok=$(python3 - "$ADD_JSON" "$ADD_CONF" "$ADD_WEBROOT" "$ADD_LOG" <<'PY'
import json, os, sys
d = json.loads(sys.argv[1])
conf_p, wr_p, log_p = sys.argv[2], sys.argv[3], sys.argv[4]
assert d["ok"] is True and d["issued"] is True and d["via"] == "nginx_webroot", d
assert d["cert"]["ip"] == "203.0.113.20" and d["cert"]["state"] == "valid", d
assert not os.path.exists(conf_p), "godns-acme.conf was not cleaned up after issuance"
ac_dir = os.path.join(wr_p, ".well-known", "acme-challenge")
assert os.path.isdir(ac_dir) and os.listdir(ac_dir) == [], f"leftover challenge tokens: {os.listdir(ac_dir)}"
log_txt = open(log_p, encoding="utf-8").read()
assert "nginx -t" in log_txt and "nginx -s reload" in log_txt, log_txt
print("OK")
PY
) || _add_ok="ERR"
eq "10a: occupied 0.0.0.0:80 nginx falls back to additive godns-acme.conf, issues cert & cleans up" "0|OK" "${ADD_RC}|${_add_ok}"

# 10b) EADDRINUSE fallback when ss output is empty but port is actually bound by mock nginx
: > "$ADD_LOG"
EADDR_JSON=$(GODNS_IPCERT_HTTP_PORT="$ADD_PORT" \
             GODNS_IPCERT_HTTP_HOST="127.0.0.1" \
             GODNS_ACME_WEBROOT="$ADD_WEBROOT" \
             GODNS_NGINX_ACME_CONF="$ADD_CONF" \
             GODNS_NGINX_BIN="$MOCK_NGX_BIN" \
             GODNS_IPCERT_SS_OUT="" \
             ipcert_issue --ip 203.0.113.21 --force --json)
EADDR_RC=$?
_eaddr_ok=$(python3 - "$EADDR_JSON" "$ADD_CONF" <<'PY'
import json, os, sys
d = json.loads(sys.argv[1])
assert d["ok"] is True and d["issued"] is True and d["via"] == "nginx_webroot", d
assert d["cert"]["ip"] == "203.0.113.21"
assert not os.path.exists(sys.argv[2]), "godns-acme.conf leaked on EADDRINUSE fallback"
print("OK")
PY
) || _eaddr_ok="ERR"
eq "10b: StandaloneResponder EADDRINUSE automatically falls back to additive nginx webroot" "0|OK" "${EADDR_RC}|${_eaddr_ok}"

# 10c) nginx -t failure immediately deletes godns-acme.conf and reports clean port80 refusal
touch "$ADD_FAIL_FLAG"
FAIL_RC=0
FAIL_JSON=$(GODNS_IPCERT_HTTP_PORT="$ADD_PORT" \
            GODNS_IPCERT_HTTP_HOST="127.0.0.1" \
            GODNS_ACME_WEBROOT="$ADD_WEBROOT" \
            GODNS_NGINX_ACME_CONF="$ADD_CONF" \
            GODNS_NGINX_BIN="$MOCK_NGX_BIN" \
            GODNS_IPCERT_SS_OUT="LISTEN 0 511 0.0.0.0:${ADD_PORT} 0.0.0.0:* users:((\"nginx\",pid=888,fd=6))" \
            ipcert_issue --ip 203.0.113.22 --force --json) || FAIL_RC=$?
rm -f "$ADD_FAIL_FLAG"
_fail_ok=$(python3 - "$FAIL_JSON" "$ADD_CONF" <<'PY'
import json, os, sys
d = json.loads(sys.argv[1])
assert d["ok"] is False and d["reason"] == "port80", d
assert "invalid directive" in d["text"] or "nginx -t" in d["text"] or "failed" in d["text"], d
assert not os.path.exists(sys.argv[2]), "broken godns-acme.conf was NOT removed after nginx -t failure!"
print("OK")
PY
) || _fail_ok="ERR"
eq "10c: nginx -t failure immediately removes godns-acme.conf and returns rc=3 port80 refusal" "3|OK" "${FAIL_RC}|${_fail_ok}"

# 10d) Neighbor nginx configs untouched byte-for-byte
if [ "$(cat "$NEIGH_VLESS")" = "$VLESS_BEFORE" ] && [ "$(cat "$NEIGH_CDN")" = "$CDN_BEFORE" ]; then
    ok "10d: neighbor nginx configs (sites-available/govless.conf & conf.d/gocdn-ws.conf) untouched"
else
    bad "10d: neighbor nginx config was modified!"
fi
kill "$MOCK_NGX_PID" 2>/dev/null || true; wait "$MOCK_NGX_PID" 2>/dev/null || true; MOCK_NGX_PID=""

# ═══════════════════════════════════════════════════════════════════════
head_ "11. v1.3.6 Wave 2A: ipmap.py goTelegram shared443, goWARP config & IP2 acme_webroot_available"
# ═══════════════════════════════════════════════════════════════════════
_ipmap_w2a=$(python3 - "${SCRIPT_DIR}/lib/ipmap.py" "$TEST_DIR" <<'PY'
import json, os, subprocess, sys

ipmap_py, tdir = sys.argv[1], sys.argv[2]

def run_ipmap(root_dir, addr_out, ss_out, units_out=""):
    env = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "GODNS_IPMAP_FIXTURE": "1",
        "GODNS_IPMAP_ROOT": root_dir,
        "GODNS_IPMAP_ADDR_OUT": addr_out,
        "GODNS_IPMAP_SS_OUT": ss_out,
        "GODNS_IPMAP_UNITS_OUT": units_out,
    }
    out = subprocess.check_output([sys.executable, ipmap_py, "json"], env=env, text=True)
    return json.loads(out)

# Case A: goTelegram Pro via gotelegram-shared443.conf alone + goWARP custom SOCKS_PORT + IP2 acme_webroot_available
r1 = os.path.join(tdir, "ipmap-w2a-a")
os.makedirs(os.path.join(r1, "etc/nginx/stream-conf.d"), exist_ok=True)
os.makedirs(os.path.join(r1, "etc/warp-manager"), exist_ok=True)
os.makedirs(os.path.join(r1, "usr/local/bin"), exist_ok=True)
open(os.path.join(r1, "etc/nginx/stream-conf.d/gotelegram-shared443.conf"), "w").write("# shared443\n")
open(os.path.join(r1, "usr/local/bin/gowarp"), "w").write("#!/bin/sh\n")
open(os.path.join(r1, "etc/warp-manager/config"), "w").write(
    '# goWARP config\n'
    'SOCKS_PORT="41234" # custom socks port\n'
    "MODE='proxy'\n"
    'WARP_KEY_MODE_3XUI="plus"\n'
    'ACTIVE_KEY_NAME_3XUI="main-warp"\n'
)

addr_2ip = (
    "2: eth0    inet 203.0.113.10/24 brd 203.0.113.255 scope global eth0\n"
    "2: eth0    inet 203.0.113.20/24 brd 203.0.113.255 scope global secondary eth0\n"
)
ss_2ip = (
    'tcp LISTEN 0 511 203.0.113.10:443 0.0.0.0:* users:(("nginx",pid=101,fd=6))\n'
    'tcp LISTEN 0 511 0.0.0.0:80 0.0.0.0:* users:(("nginx",pid=101,fd=7))\n'
    'tcp LISTEN 0 128 127.0.0.1:41234 0.0.0.0:* users:(("wireproxy",pid=202,fd=5))\n'
)
doc_a = run_ipmap(r1, addr_2ip, ss_2ip)
comps = {c["id"]: c for c in doc_a["components"]}
assert "gotelegram" in comps and comps["gotelegram"]["name"] == "goTelegram Pro" and comps["gotelegram"]["mode"] == "pro", comps
assert any(p["port"] == 443 for p in comps["gotelegram"]["ports"]), comps["gotelegram"]

warp = doc_a["warp"]
assert warp["installed"] is True and warp["gowarp_cli"] is True and warp["active"] is True, warp
assert warp["socks_listening"] is True and warp["socks_port"] == 41234, warp
assert warp["mode"] == "proxy" and warp["key_mode"] == "plus" and warp["active_key_name"] == "main-warp", warp
assert "gowarp" in comps and comps["gowarp"]["socks_port"] == 41234 and 41234 in comps["gowarp"]["reserved_ports"], comps["gowarp"]
assert any(p["port"] == 41234 for p in comps["gowarp"]["ports"]), comps["gowarp"]

ips = {x["ip"]: x for x in doc_a["ips"]}
ip1, ip2 = ips["203.0.113.10"], ips["203.0.113.20"]
assert ip1["verdict_443"] == "ip_busy" and ip1["acme_webroot_available"] is False, ip1
assert ip2["verdict_443"] == "free" and ip2["acme_webroot_available"] is True, ip2
assert ip2["acme_http01_method"] == "nginx_webroot", ip2
assert ip2["ports"]["80"]["state"] == "wildcard_busy" and ip2["ports"]["80"]["process"] == "nginx", ip2["ports"]["80"]
assert ip2["ports"]["80"]["acme_method"] == "nginx_webroot" and ip2["ports"]["80"]["acme_webroot_available"] is True, ip2["ports"]["80"]

# Case B: non-nginx caddy holding 0.0.0.0:80 -> IP2 acme_webroot_available MUST be False & acme_method == "blocked"
r2 = os.path.join(tdir, "ipmap-w2a-b")
os.makedirs(r2, exist_ok=True)
ss_caddy = (
    'tcp LISTEN 0 511 203.0.113.10:443 0.0.0.0:* users:(("xray",pid=301,fd=6))\n'
    'tcp LISTEN 0 511 0.0.0.0:80 0.0.0.0:* users:(("caddy",pid=302,fd=7))\n'
)
doc_b = run_ipmap(r2, addr_2ip, ss_caddy)
assert doc_b["warp"]["installed"] is False and doc_b["warp"]["socks_port"] == 40000 and doc_b["warp"]["active"] is False, doc_b["warp"]
ip2_b = {x["ip"]: x for x in doc_b["ips"]}["203.0.113.20"]
assert ip2_b["verdict_443"] == "free" and ip2_b["acme_webroot_available"] is False, ip2_b
assert ip2_b["acme_http01_method"] == "blocked" and ip2_b["ports"]["80"]["acme_method"] == "blocked", ip2_b["ports"]["80"]

print("OK")
PY
) || _ipmap_w2a="ERR:$?"
eq "ipmap.py detects gotelegram-shared443, custom goWARP SOCKS_PORT/summary & IP2 acme_webroot_available" "OK" "$_ipmap_w2a"

printf "\n────────────────────────────────────────────────────────────\n"
if [ "$FAIL" -eq 0 ]; then
    printf "  \033[0;32m✓ all %d checks passed\033[0m\n\n" "$PASS"
    exit 0
fi
printf "  \033[0;31m✗ %d check(s) failed\033[0m, %d passed\n\n" "$FAIL" "$PASS"
exit 1
