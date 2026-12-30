#!/usr/bin/env python3
"""goDNS Pro — Let's Encrypt shortlived IP certificate engine (RFC 8555 / 8738).

Zero-dependency stdlib Python + openssl CLI:
  - Pure DER CertificationRequestInfo (empty Subject, EC P-256 key,
    subjectAltName iPAddress 0x87 for IPv4/IPv6), signed via
    `openssl dgst -sha256 -sign <key> -hex` (keys stay 0600, never in argv).
  - Minimal RFC 8555 ACME client with RSA-2048 account key
    (`${GODNS_ETC}/tls/acme/account-{le,staging}.key`, 0600),
    `meta.profiles["shortlived"]` (~160h), Replay-Nonce + 1 badNonce retry,
    HTTPS-only redirect guard (loopback http:// allowed ONLY when
    GODNS_ACME_DIRECTORY targets loopback), and 429 Retry-After persistence.
  - Safe http-01 responder: standalone TCP/80 (SO_REUSEADDR, max 32 conns,
    10s timeout, temporary `ufw allow 80/tcp comment godns-ipcert` deleted in
    finally only if added by us) OR verified read-only nginx ACME webroot
    (never mutates neighbour nginx configs, never kills foreign :80 holders).
  - Atomic versioned storage `${GODNS_ETC}/tls/ip/<stamp>/{fullchain,privkey}.pem`
    + `current -> <stamp>` symlink (keep 2) + `meta.json` (0600), plus 10-year
    EC P-256 self-signed fallback `${GODNS_ETC}/tls/self/{fullchain,privkey}.pem`
    with SHA-256 leaf fingerprint (`AA:BB:...`).
"""

import argparse
import base64
import calendar
import datetime
import email.utils
import errno
import hashlib
import http.server
import ipaddress
import json
import os
import re
import secrets
import shutil
import socket
import socketserver
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

OPENSSL = os.environ.get("GODNS_OPENSSL_BIN") or "openssl"
OPENSSL_TIMEOUT = 120

LE_PROD = "https://acme-v02.api.letsencrypt.org/directory"
LE_STAGING = "https://acme-staging-v02.api.letsencrypt.org/directory"
PROFILE = "shortlived"
HTTP_TIMEOUT = 30
POLL_EVERY = float(os.environ.get("GODNS_ACME_POLL_INTERVAL") or "2.0")
POLL_TIMEOUT = float(os.environ.get("GODNS_ACME_POLL_TIMEOUT") or "120.0")
UA = "godns-ipcert/1.3.0"

RENEW_LEFT_H = 72
SERVE_MIN_H = 1
KEEP_ISSUES = 2

HTTP01_PREFIX = "/.well-known/acme-challenge/"
HTTP01_SOCKET_TIMEOUT = 10
HTTP01_MAX_CONN = 32
UFW_COMMENT = "godns-ipcert"

OID_SAN = "2.5.29.17"
OID_EXT_REQ = "1.2.840.113549.1.9.14"
OID_ECDSA_SHA256 = "1.2.840.10045.4.3.2"
OID_RSA = "1.2.840.113549.1.1.1"

PROBLEM_PREFIX = "urn:ietf:params:acme:error:"
_CHALLENGE_ERRORS = ("connection", "unauthorized", "incorrectResponse", "dns", "tls", "caa")
_UNSUPPORTED_ERRORS = ("rejectedIdentifier", "unsupportedIdentifier")
_RETRY_RE = re.compile(r"retry after\s+(\d{4}-\d{2}-\d{2})[T ](\d{2}:\d{2})(?::(\d{2}))?", re.I)

_RFC1918_NETS = (
    ipaddress.ip_network("10.0.0.0/8"),
    ipaddress.ip_network("172.16.0.0/12"),
    ipaddress.ip_network("192.168.0.0/16"),
    ipaddress.ip_network("100.64.0.0/10"),
    ipaddress.ip_network("169.254.0.0/16"),
    ipaddress.ip_network("fc00::/7"),
    ipaddress.ip_network("fe80::/10"),
)

_ORIG_URLOPEN = urllib.request.urlopen


# ── Errors ─────────────────────────────────────────────────────────────────

class IpcertError(Exception):
    pass


class Refusal(IpcertError):
    """Structured refusal matching {"ok": false, "reason", "text", "retry_after"?}."""

    def __init__(self, reason, text, retry_after=None, code=1):
        super().__init__(text)
        self.reason = reason
        self.text = text
        self.retry_after = retry_after
        self.code = code

    @property
    def doc(self):
        d = {"ok": False, "issued": False, "reason": self.reason, "text": self.text}
        if self.retry_after:
            d["retry_after"] = self.retry_after
        return d


class AcmeError(IpcertError):
    def __init__(self, reason, text, retry_after=None, detail=""):
        super().__init__(text)
        self.reason = reason
        self.text = text
        self.retry_after = retry_after
        self.detail = detail


# ── Paths & Utilities ──────────────────────────────────────────────────────

def _etc_dir():
    return os.environ.get("GODNS_ETC") or "/etc/godns"


def _tls_dir():
    return os.path.join(_etc_dir(), "tls")


def _ip_dir():
    return os.path.join(_tls_dir(), "ip")


def _self_dir():
    return os.path.join(_tls_dir(), "self")


def _acme_dir():
    return os.path.join(_tls_dir(), "acme")


def _work_dir():
    return os.path.join(_ip_dir(), ".work")


def _current_dir():
    return os.path.join(_ip_dir(), "current")


def _ip_fullchain_path():
    return os.path.join(_current_dir(), "fullchain.pem")


def _ip_privkey_path():
    return os.path.join(_current_dir(), "privkey.pem")


def _meta_path():
    return os.path.join(_ip_dir(), "meta.json")


def _self_fullchain_path():
    return os.path.join(_self_dir(), "fullchain.pem")


def _self_privkey_path():
    return os.path.join(_self_dir(), "privkey.pem")


def _self_meta_path():
    return os.path.join(_self_dir(), "meta.json")


def _account_key_path(staging):
    return os.path.join(_acme_dir(), "account-%s.key" % ("staging" if staging else "le"))


def _now():
    return time.time()


def _now_iso():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(_now()))


def _stamp():
    return time.strftime("%Y%m%d-%H%M%SZ", time.gmtime(_now()))


def _epoch(iso_str):
    try:
        return calendar.timegm(time.strptime(iso_str, "%Y-%m-%dT%H:%M:%SZ"))
    except (TypeError, ValueError, OverflowError):
        return None


def _redact(text):
    s = str(text or "")
    s = re.sub(r"-----BEGIN [A-Z0-9 ]+-----.*?-----END [A-Z0-9 ]+-----", "[REDACTED_PEM]", s, flags=re.S)
    s = re.sub(r"(?i)(authorization:\s*\S+\s+)\S+", r"\1[REDACTED]", s)
    return s


def _ensure_dir(path, mode=0o700):
    os.makedirs(path, exist_ok=True)
    try:
        os.chmod(path, mode)
    except OSError:
        pass


def _atomic_write_text(path, content, mode=0o600):
    parent = os.path.dirname(path) or "."
    os.makedirs(parent, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".tmp.", dir=parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(content)
            fh.flush()
            os.fsync(fh.fileno())
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _read_text(path):
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            return fh.read()
    except OSError:
        return None


def norm_ip(raw):
    try:
        s = str(raw or "").strip()
        if s.startswith("[") and s.endswith("]"):
            s = s[1:-1]
        if "%" in s:
            s = s.split("%", 1)[0]
        return str(ipaddress.ip_address(s))
    except ValueError:
        return None


def _run_cmd(argv, stdin_text=None, timeout=OPENSSL_TIMEOUT, env=None):
    try:
        p = subprocess.run(
            argv,
            input=stdin_text,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=timeout,
            check=False,
            env=env,
        )
        return p.returncode, p.stdout or "", p.stderr or ""
    except FileNotFoundError:
        return 127, "", "command not found: %s" % (argv[0],)
    except subprocess.TimeoutExpired:
        return 124, "", "command timed out: %s" % (argv[0],)
    except OSError as exc:
        return 1, "", str(exc)


# ── DER & Cryptographic Primitives ─────────────────────────────────────────

def b64u(data):
    if isinstance(data, str):
        data = data.encode("utf-8")
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def pem_der(pem_text):
    m = re.search(r"-----BEGIN [^-]+-----(.*?)-----END [^-]+-----", pem_text or "", re.S)
    if not m:
        raise ValueError("no PEM block found")
    return base64.b64decode("".join(m.group(1).split()))


def _der_len(n):
    if n < 0x80:
        return bytes([n])
    raw = n.to_bytes((n.bit_length() + 7) // 8, "big")
    return bytes([0x80 | len(raw)]) + raw


def der(tag, body):
    return bytes([tag]) + _der_len(len(body)) + body


def seq(*parts):
    return der(0x30, b"".join(parts))


def set_of(*parts):
    return der(0x31, b"".join(parts))


def integer(n):
    raw = n.to_bytes(max(1, (n.bit_length() + 7) // 8), "big")
    if raw[0] & 0x80:
        raw = b"\x00" + raw
    return der(0x02, raw)


def oid(dotted):
    nums = [int(x) for x in dotted.split(".")]
    out = bytearray([40 * nums[0] + nums[1]])
    for n in nums[2:]:
        chunk = [n & 0x7F]
        n >>= 7
        while n:
            chunk.append(0x80 | (n & 0x7F))
            n >>= 7
        out.extend(reversed(chunk))
    return der(0x06, bytes(out))


def octets(data):
    return der(0x04, data)


def bits(data):
    return der(0x03, b"\x00" + data)


def tlv(data, pos):
    tag = data[pos]
    n = data[pos + 1]
    pos += 2
    if n & 0x80:
        k = n & 0x7F
        if not 1 <= k <= 4:
            raise ValueError("invalid DER length")
        n = int.from_bytes(data[pos:pos + k], "big")
        pos += k
    if pos + n > len(data):
        raise ValueError("truncated DER element")
    return tag, pos, n


def children(data, start, end):
    out = []
    pos = start
    while pos < end:
        tag, vp, vl = tlv(data, pos)
        out.append((tag, vp, vl))
        pos = vp + vl
    return out


def rsa_jwk(spki):
    try:
        _, sp, sl = tlv(spki, 0)
        alg, key = children(spki, sp, sp + sl)[:2]
        _, ap, al = alg
        oid_rsa_bytes = oid(OID_RSA)
        if spki[ap:ap + al][:len(oid_rsa_bytes)] != oid_rsa_bytes:
            raise ValueError("account key is not RSA")
        _, kp, kl = key
        inner = spki[kp + 1:kp + kl]
        _, rp, rl = tlv(inner, 0)
        n_el, e_el = children(inner, rp, rp + rl)[:2]
        n = inner[n_el[1]:n_el[1] + n_el[2]].lstrip(b"\x00")
        e = inner[e_el[1]:e_el[1] + e_el[2]].lstrip(b"\x00")
    except (IndexError, ValueError) as exc:
        raise IpcertError("invalid RSA account key: %s" % exc)
    return {"e": b64u(e), "kty": "RSA", "n": b64u(n)}


def jwk_thumbprint(jwk):
    raw = json.dumps(jwk, sort_keys=True, separators=(",", ":")).encode("ascii")
    return b64u(hashlib.sha256(raw).digest())


def csr_info(spki, ip_str):
    """DER CertificationRequestInfo: version 0, empty Subject, SPKI, SAN iPAddress (0x87)."""
    ip_packed = ipaddress.ip_address(ip_str).packed
    san = seq(oid(OID_SAN), octets(seq(der(0x87, ip_packed))))
    attrs = der(0xA0, seq(oid(OID_EXT_REQ), set_of(seq(san))))
    return seq(integer(0), seq(), spki, attrs)


def build_csr_der(crypto, key_path, ip_str, workdir):
    spki = crypto.public_der(key_path)
    info = csr_info(spki, ip_str)
    _ensure_dir(workdir, 0o700)
    fd, tmp = tempfile.mkstemp(prefix=".csr-", dir=workdir)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(info)
        sig = crypto.sign(key_path, path=tmp)
    finally:
        try:
            os.unlink(tmp)
        except OSError:
            pass
    return seq(info, seq(oid(OID_ECDSA_SHA256)), bits(sig))


def leaf_sha256_fingerprint(pem_text):
    digest = hashlib.sha256(pem_der(pem_text)).digest()
    return ":".join("%02X" % b for b in digest)


class OpensslCrypto:
    def available(self):
        return bool(shutil.which(OPENSSL))

    def _run(self, argv, stdin_text=None, what="openssl"):
        env = dict(os.environ)
        env["LC_ALL"] = "C"
        rc, out, err = _run_cmd([OPENSSL] + argv, stdin_text=stdin_text, timeout=OPENSSL_TIMEOUT, env=env)
        if rc != 0:
            detail = _redact((err or out or "").strip()[:300]) or ("rc=%d" % rc)
            raise IpcertError("%s failed: %s" % (what, detail))
        return out

    def _gen(self, path, argv, what):
        parent = os.path.dirname(path)
        _ensure_dir(parent, 0o700)
        tmp = os.path.join(parent, ".new-" + os.path.basename(path) + ".%d" % os.getpid())
        try:
            self._run(["genpkey"] + argv + ["-out", tmp], what=what)
            os.chmod(tmp, 0o600)
            os.replace(tmp, path)
        finally:
            if os.path.exists(tmp):
                try:
                    os.unlink(tmp)
                except OSError:
                    pass
        return path

    def gen_rsa(self, path):
        return self._gen(path, ["-algorithm", "RSA", "-pkeyopt", "rsa_keygen_bits:2048"], "gen_rsa")

    def gen_ec(self, path):
        return self._gen(path, ["-algorithm", "EC", "-pkeyopt", "ec_paramgen_curve:P-256"], "gen_ec")

    def public_der(self, path):
        return pem_der(self._run(["pkey", "-in", path, "-pubout"], what="public_der"))

    def sign(self, key_path, data=None, path=None):
        argv = ["dgst", "-sha256", "-sign", key_path, "-hex"]
        if path is not None:
            argv.append(path)
        out = self._run(argv, stdin_text=data, what="sign")
        hexed = out.strip().rsplit("=", 1)[-1].strip()
        if not re.fullmatch(r"[0-9a-fA-F]+", hexed):
            raise IpcertError("unexpected openssl sign output")
        return bytes.fromhex(hexed)


# ── Certificate Inspection ─────────────────────────────────────────────────

_MONTH_ABBR = {
    "jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6,
    "jul": 7, "aug": 8, "sep": 9, "oct": 10, "nov": 11, "dec": 12,
}


def _parse_openssl_date(raw):
    s = (raw or "").strip()
    for suf in (" GMT", " UTC"):
        if s.endswith(suf):
            s = s[:-len(suf)].strip()
            break
    m = re.fullmatch(r"([A-Za-z]{3})\s+(\d{1,2})\s+(\d{2}):(\d{2}):(\d{2})\s+(\d{4})", s)
    if m:
        mon = _MONTH_ABBR.get(m.group(1).lower())
        if mon is not None:
            dt = datetime.datetime(
                int(m.group(6)), mon, int(m.group(2)),
                int(m.group(3)), int(m.group(4)), int(m.group(5)),
                tzinfo=datetime.timezone.utc,
            )
            return dt.strftime("%Y-%m-%dT%H:%M:%SZ"), dt.timestamp()
    for fmt in ("%Y%m%d%H%M%SZ", "%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%SZ"):
        try:
            dt = datetime.datetime.strptime(s, fmt).replace(tzinfo=datetime.timezone.utc)
            return dt.strftime("%Y-%m-%dT%H:%M:%SZ"), dt.timestamp()
        except ValueError:
            continue
    raise ValueError("unparseable certificate date: %r" % (raw,))


def parse_cert_pem(pem_text):
    if not pem_text or "-----BEGIN CERTIFICATE-----" not in pem_text:
        raise ValueError("invalid certificate PEM")
    fp = leaf_sha256_fingerprint(pem_text)

    env = dict(os.environ)
    env["LC_ALL"] = "C"
    rc, out, err = _run_cmd(
        [OPENSSL, "x509", "-noout", "-dates", "-issuer", "-subject", "-text"],
        stdin_text=pem_text,
        timeout=30,
        env=env,
    )
    if rc != 0:
        raise ValueError("openssl x509 failed: %s" % _redact((err or out).strip()[:200]))

    not_before_raw = ""
    not_after_raw = ""
    issuer = ""
    subject = ""
    san_line = ""
    take_san = False

    for line in out.splitlines():
        s = line.strip()
        if line.startswith("notBefore="):
            not_before_raw = line.split("=", 1)[1].strip()
        elif line.startswith("notAfter="):
            not_after_raw = line.split("=", 1)[1].strip()
        elif line.startswith("issuer="):
            issuer = line.split("=", 1)[1].strip()
        elif line.startswith("subject="):
            subject = line.split("=", 1)[1].strip()
        elif "X509v3 Subject Alternative Name" in line:
            take_san = True
        elif take_san:
            if s:
                san_line = s
                take_san = False

    not_before, not_before_ts = _parse_openssl_date(not_before_raw)
    not_after, not_after_ts = _parse_openssl_date(not_after_raw)

    ips = []
    dns_names = []
    if san_line:
        for tok in san_line.split(","):
            t = tok.strip()
            low = t.lower()
            if low.startswith("ip address:"):
                v = norm_ip(t.split(":", 1)[1].strip())
                if v and v not in ips:
                    ips.append(v)
            elif low.startswith("ip:"):
                v = norm_ip(t.split(":", 1)[1].strip())
                if v and v not in ips:
                    ips.append(v)
            elif low.startswith("dns:"):
                v = t.split(":", 1)[1].strip().lower().rstrip(".")
                if v and v not in dns_names:
                    dns_names.append(v)

    self_signed = bool(subject and issuer and subject == issuer)
    iss_low = issuer.lower()
    staging = any(m in iss_low for m in ("staging", "fake le", "(stg)", "pebble", "pretend pear"))

    return {
        "not_before": not_before,
        "not_before_ts": not_before_ts,
        "not_after": not_after,
        "not_after_ts": not_after_ts,
        "issuer": issuer,
        "subject": subject,
        "self_signed": self_signed,
        "staging": staging,
        "ips": ips,
        "dns_names": dns_names,
        "sha256": fp,
    }


def read_cert_info(cert_path):
    pem = _read_text(cert_path)
    if not pem:
        return None
    try:
        return parse_cert_pem(pem)
    except ValueError:
        return None


def cert_key_matches(cert_path, key_path):
    if not (os.path.isfile(cert_path) and os.path.isfile(key_path)):
        return False
    rc1, pub1, _ = _run_cmd([OPENSSL, "x509", "-in", cert_path, "-noout", "-pubkey"], timeout=30)
    rc2, pub2, _ = _run_cmd([OPENSSL, "pkey", "-in", key_path, "-pubout"], timeout=30)
    return rc1 == 0 and rc2 == 0 and bool(pub1.strip()) and pub1.strip() == pub2.strip()


# ── ACME Client (RFC 8555) ─────────────────────────────────────────────────

def _is_loopback_http(url):
    try:
        u = urllib.parse.urlsplit(str(url or "").strip())
    except ValueError:
        return False
    return u.scheme.lower() == "http" and (u.hostname or "").lower() in ("127.0.0.1", "::1", "localhost")


def _check_acme_url(url, allow_loopback_http=False):
    if not isinstance(url, str) or not url or any(ord(c) <= 0x20 or ord(c) == 0x7F for c in url):
        raise ValueError("invalid ACME URL")
    u = urllib.parse.urlsplit(url)
    scheme = u.scheme.lower()
    host = (u.hostname or "").lower()
    if not host or "%" in host or u.username is not None or u.password is not None:
        raise ValueError("invalid ACME URL authority")
    if scheme == "https":
        return url
    if scheme == "http" and allow_loopback_http and host in ("127.0.0.1", "::1", "localhost"):
        return url
    raise ValueError("unsupported ACME URL scheme: %s" % (scheme or "none"))


class _SafeRedirect(urllib.request.HTTPRedirectHandler):
    def __init__(self, allow_loopback_http=False):
        self.allow_loopback_http = allow_loopback_http

    def http_error_302(self, req, fp, code, msg, headers):
        loc = headers.get("location") if headers else None
        if loc is not None:
            newurl = urllib.parse.urljoin(req.full_url, loc)
            try:
                _check_acme_url(newurl, allow_loopback_http=self.allow_loopback_http)
                if req.type.lower() == "https" and urllib.parse.urlsplit(newurl).scheme.lower() != "https":
                    raise ValueError("ACME redirect from https to non-https")
            except ValueError:
                try:
                    fp.close()
                except OSError:
                    pass
                raise
        return urllib.request.HTTPRedirectHandler.http_error_302(self, req, fp, code, msg, headers)

    http_error_301 = http_error_303 = http_error_307 = http_error_308 = http_error_302


def http_request(method, url, body=None, headers=None, timeout=HTTP_TIMEOUT, allow_loopback_http=None):
    if allow_loopback_http is None:
        allow_loopback_http = _is_loopback_http(url)
    try:
        _check_acme_url(url, allow_loopback_http=allow_loopback_http)
        req_headers = dict(headers or {})
        req_headers["User-Agent"] = UA
        req = urllib.request.Request(url, data=body, method=method, headers=req_headers)
        if urllib.request.urlopen is not _ORIG_URLOPEN:
            ctx = urllib.request.urlopen(req, timeout=timeout)
        else:
            opener = urllib.request.build_opener(
                urllib.request.HTTPSHandler,
                urllib.request.HTTPHandler,
                _SafeRedirect(allow_loopback_http),
            )
            ctx = opener.open(req, timeout=timeout)
        with ctx as r:
            return r.status, {k.lower(): v for k, v in r.headers.items()}, r.read(1 << 20)
    except urllib.error.HTTPError as exc:
        try:
            data = exc.read(1 << 16)
        except OSError:
            data = b""
        hdrs = {k.lower(): v for k, v in (exc.headers or {}).items()}
        exc.close()
        return exc.code, hdrs, data
    except (urllib.error.URLError, socket.timeout, OSError, ValueError) as exc:
        reason = getattr(exc, "reason", None)
        why = _redact(str(reason if reason is not None else exc))[:160] or type(exc).__name__
        raise AcmeError("net", "ACME network error: %s" % why)


def _iso_after(seconds):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(_now() + max(0, int(seconds))))


def parse_retry_after(headers, detail):
    raw = (headers or {}).get("retry-after")
    if raw:
        raw = raw.strip()
        if raw.isdigit():
            return _iso_after(int(raw))
        try:
            dt = email.utils.parsedate_to_datetime(raw)
            if dt is not None:
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=datetime.timezone.utc)
                return dt.astimezone(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        except (TypeError, ValueError, OverflowError):
            pass
    found = _RETRY_RE.findall(detail or "")
    if found:
        day, hm, sec = found[-1]
        return "%sT%s:%sZ" % (day, hm, sec or "00")
    return None


def problem_error(status, headers, body, during=""):
    try:
        doc = json.loads(body.decode("utf-8")) if body else {}
    except (ValueError, UnicodeDecodeError):
        doc = {}
    if not isinstance(doc, dict):
        doc = {}
    kind = str(doc.get("type") or "")
    if kind.startswith(PROBLEM_PREFIX):
        kind = kind[len(PROBLEM_PREFIX):]
    detail = _redact(str(doc.get("detail") or ""))[:400]
    for sub in doc.get("subproblems") or []:
        if isinstance(sub, dict) and sub.get("detail"):
            detail += " | " + _redact(str(sub["detail"]))[:200]
            st = str(sub.get("type") or "")
            if kind in ("", "malformed", "compound") and st.startswith(PROBLEM_PREFIX):
                kind = st[len(PROBLEM_PREFIX):]

    if kind == "rateLimited" or status == 429:
        ra = parse_retry_after(headers, detail)
        msg = "ACME rate limit reached" + (" (retry after %s)" % ra if ra else "")
        return AcmeError("limit", msg, ra, detail)
    if kind in _CHALLENGE_ERRORS:
        return AcmeError("challenge", "HTTP-01 challenge failed: %s" % (detail or kind), None, detail)
    if kind in _UNSUPPORTED_ERRORS:
        return AcmeError("unsupported", "CA rejected IP identifier: %s" % (detail or kind), None, detail)
    if kind == "invalidProfile" or "profile" in detail.lower():
        return AcmeError("profile", "ACME profile '%s' not supported: %s" % (PROFILE, detail or kind), None, detail)
    if kind == "badNonce":
        return AcmeError("nonce", "badNonce", None, detail)
    why = detail or kind or "no detail"
    if during:
        return AcmeError("server", "ACME %s failed (HTTP %d): %s" % (during, int(status), why), None, detail)
    return AcmeError("server", "ACME error (HTTP %d): %s" % (int(status), why), None, detail)


class AcmeClient:
    def __init__(self, directory_url, crypto, account_key, transport=http_request):
        self.directory_url = directory_url
        self.crypto = crypto
        self.account_key = account_key
        self.transport = transport
        self._dir = None
        self._nonces = []
        self._jwk = None
        self.kid = None

    def _request(self, method, url, body=None, headers=None):
        allow_loop = _is_loopback_http(self.directory_url)
        try:
            _check_acme_url(url, allow_loopback_http=allow_loop)
        except ValueError as exc:
            raise AcmeError("net", "ACME URL rejected: %s" % exc)
        if self.transport is http_request:
            status, hdrs, data = http_request(
                method, url, body, headers or {}, HTTP_TIMEOUT, allow_loopback_http=allow_loop
            )
        else:
            status, hdrs, data = self.transport(method, url, body, headers or {}, HTTP_TIMEOUT)
        nonce = hdrs.get("replay-nonce")
        if nonce:
            self._nonces.append(nonce)
        return status, hdrs, data

    def directory(self):
        if self._dir is None:
            status, hdrs, data = self._request("GET", self.directory_url)
            if status != 200:
                raise problem_error(status, hdrs, data, "directory")
            try:
                doc = json.loads(data.decode("utf-8"))
            except (ValueError, UnicodeDecodeError):
                raise AcmeError("server", "ACME directory is not valid JSON")
            if not isinstance(doc, dict) or not doc.get("newOrder"):
                raise AcmeError("server", "ACME directory missing newOrder")
            self._dir = doc
        return self._dir

    def profiles(self):
        meta = self.directory().get("meta") or {}
        prof = meta.get("profiles") if isinstance(meta, dict) else None
        return dict(prof) if isinstance(prof, dict) else {}

    def _nonce(self):
        if self._nonces:
            return self._nonces.pop()
        status, hdrs, data = self._request("HEAD", self.directory()["newNonce"])
        if self._nonces:
            return self._nonces.pop()
        raise problem_error(status, hdrs, data, "nonce")

    def jwk(self):
        if self._jwk is None:
            self._jwk = rsa_jwk(self.crypto.public_der(self.account_key))
        return self._jwk

    def thumbprint(self):
        return jwk_thumbprint(self.jwk())

    def _jws(self, url, payload, use_jwk=False):
        protected = {"alg": "RS256", "nonce": self._nonce(), "url": url}
        if use_jwk or not self.kid:
            protected["jwk"] = self.jwk()
        else:
            protected["kid"] = self.kid
        p64 = b64u(json.dumps(protected, sort_keys=True, separators=(",", ":")))
        b64 = "" if payload is None else b64u(json.dumps(payload, sort_keys=True, separators=(",", ":")))
        sig = self.crypto.sign(self.account_key, data="%s.%s" % (p64, b64))
        return json.dumps({"protected": p64, "payload": b64, "signature": b64u(sig)}).encode("ascii")

    def post(self, url, payload, use_jwk=False, during="", ok=(200, 201)):
        for attempt in (1, 2):
            body = self._jws(url, payload, use_jwk)
            status, hdrs, data = self._request("POST", url, body, {"Content-Type": "application/jose+json"})
            if status in ok:
                return status, hdrs, data
            err = problem_error(status, hdrs, data, during)
            if err.reason == "nonce" and attempt == 1:
                continue
            if err.reason == "nonce":
                err = AcmeError("server", "ACME badNonce persisted after retry")
            raise err
        raise AcmeError("server", "ACME request failed")

    @staticmethod
    def _json(data):
        try:
            doc = json.loads(data.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            raise AcmeError("server", "ACME response is not JSON")
        if not isinstance(doc, dict):
            raise AcmeError("server", "ACME response is not a JSON object")
        return doc

    def register(self):
        payload = {"termsOfServiceAgreed": True}
        _, hdrs, _ = self.post(self.directory()["newAccount"], payload, use_jwk=True, during="newAccount")
        self.kid = hdrs.get("location")
        if not self.kid:
            raise AcmeError("server", "ACME newAccount missing Location header")
        return self.kid

    def new_order(self, ip_str, profile=PROFILE):
        payload = {"identifiers": [{"type": "ip", "value": str(ip_str)}]}
        if profile:
            payload["profile"] = profile
        _, hdrs, data = self.post(self.directory()["newOrder"], payload, during="newOrder", ok=(201, 200))
        url = hdrs.get("location")
        if not url:
            raise AcmeError("server", "ACME newOrder missing Location header")
        return url, self._json(data)

    def http01(self, authz_url):
        _, _, data = self.post(authz_url, None, during="authz")
        authz = self._json(data)
        if authz.get("status") == "valid":
            return None
        for ch in authz.get("challenges") or []:
            if isinstance(ch, dict) and ch.get("type") == "http-01":
                token = str(ch.get("token") or "")
                if not re.fullmatch(r"[A-Za-z0-9_-]{16,256}", token):
                    raise AcmeError("server", "ACME returned invalid http-01 token")
                return ch, token, "%s.%s" % (token, self.thumbprint())
        raise AcmeError("unsupported", "CA offered no http-01 challenge for IP identifier")

    def answer(self, challenge_url):
        self.post(challenge_url, {}, during="challenge")

    def poll(self, url, want=("valid",), during="poll"):
        until = time.monotonic() + POLL_TIMEOUT
        while True:
            _, hdrs, data = self.post(url, None, during=during)
            doc = self._json(data)
            st = doc.get("status")
            if st in want:
                return doc
            if st == "invalid":
                err = None
                for ch in doc.get("challenges") or []:
                    if isinstance(ch, dict) and isinstance(ch.get("error"), dict):
                        err = ch["error"]
                err = err or doc.get("error")
                body = json.dumps(err).encode("utf-8") if isinstance(err, dict) else b""
                raise problem_error(400, hdrs, body, during)
            if time.monotonic() >= until:
                raise AcmeError("challenge", "ACME polling timed out after %ds" % int(POLL_TIMEOUT))
            wait = hdrs.get("retry-after")
            delay = min(10.0, float(wait)) if wait and wait.isdigit() else POLL_EVERY
            time.sleep(min(delay, max(0.05, until - time.monotonic())))

    def finalize(self, order, csr_der):
        _, _, data = self.post(order["finalize"], {"csr": b64u(csr_der)}, during="finalize")
        return self._json(data)

    def certificate(self, url):
        _, _, data = self.post(url, None, during="certificate")
        text = data.decode("ascii", "replace")
        if "-----BEGIN CERTIFICATE-----" not in text:
            raise AcmeError("server", "CA certificate response did not contain PEM")
        return text


# ── Safe HTTP-01 Responder (:80 standalone or read-only nginx webroot) ─────

class _Http01Handler(http.server.BaseHTTPRequestHandler):
    server_version = "godns"
    sys_version = ""
    timeout = HTTP01_SOCKET_TIMEOUT

    def log_message(self, fmt, *args):
        pass

    def do_GET(self):
        path = self.path.split("?", 1)[0]
        body = None
        if path.startswith(HTTP01_PREFIX):
            body = self.server.tokens.get(path[len(HTTP01_PREFIX):])
        if body is None:
            self.send_response(404)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        data = body.encode("ascii")
        self.send_response(200)
        self.send_header("Content-Type", "application/octet-stream")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    do_HEAD = do_GET


class _Http01Server(http.server.ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True
    request_queue_size = HTTP01_MAX_CONN

    def __init__(self, server_address, handler_cls, is_v6=False, v6only=True):
        self.address_family = socket.AF_INET6 if is_v6 else socket.AF_INET
        self._v6only = bool(v6only)
        self._lock = threading.Lock()
        self._socks = set()
        super().__init__(server_address, handler_cls)

    def server_bind(self):
        # Skip HTTPServer's socket.getfqdn() reverse lookup while keeping SO_REUSEADDR.
        if self.address_family == socket.AF_INET6:
            try:
                self.socket.setsockopt(
                    socket.IPPROTO_IPV6,
                    socket.IPV6_V6ONLY,
                    1 if self._v6only else 0,
                )
            except OSError:
                pass
        socketserver.TCPServer.server_bind(self)

    def process_request(self, request, client_address):
        with self._lock:
            busy = len(self._socks) >= HTTP01_MAX_CONN
            if not busy:
                self._socks.add(request)
        if busy:
            self.shutdown_request(request)
            return
        try:
            request.settimeout(HTTP01_SOCKET_TIMEOUT)
            super().process_request(request, client_address)
        except Exception:
            with self._lock:
                self._socks.discard(request)
            self.shutdown_request(request)

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            with self._lock:
                self._socks.discard(request)

    def close_connections(self):
        with self._lock:
            socks = list(self._socks)
            self._socks.clear()
        for s in socks:
            try:
                s.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            try:
                s.close()
            except OSError:
                pass


def _ufw_is_active():
    ufw_conf = os.environ.get("GODNS_UFW_CONF") or "/etc/ufw/ufw.conf"
    if not shutil.which("ufw") or not os.path.isfile(ufw_conf):
        return False
    txt = _read_text(ufw_conf) or ""
    return bool(re.search(r"^\s*ENABLED=yes\s*$", txt, re.M))


def _ufw_port80_already_open(target_ip=""):
    env = dict(os.environ)
    env["LC_ALL"] = "C"
    rc, out, _ = _run_cmd(["ufw", "status"], timeout=10, env=env)
    if rc != 0 or not out:
        return False
    want_v6 = ":" in (target_ip or "")
    for line in out.splitlines():
        s = line.strip()
        if not s or s.startswith(("Status:", "To", "--")):
            continue
        if "ALLOW" not in s and "LIMIT" not in s:
            continue
        if re.search(r"\b(ALLOW|LIMIT)\s+OUT\b", s):
            continue
        left = re.split(r"\b(?:ALLOW|LIMIT)\b", s, maxsplit=1)[0].strip()
        if "/udp" in left.lower():
            continue
        is_v6_rule = "(v6)" in left.lower()
        clean = re.sub(r"\(v6\)", "", left, flags=re.I).strip()
        toks = clean.split()
        if not toks:
            continue
        if toks[-1].lower() in ("80", "80/tcp", "http"):
            dest_toks = toks[:-1]
        elif len(toks) >= 2 and toks[-2] == "80" and toks[-1].lower() == "tcp":
            dest_toks = toks[:-2]
        else:
            continue
        dest = dest_toks[0] if dest_toks else "Anywhere"
        if dest.lower() == "anywhere":
            if want_v6 and is_v6_rule:
                return True
            if not want_v6 and not is_v6_rule:
                return True
        elif target_ip and dest.lower() == target_ip.lower():
            return True
    return False


def _ufw_open_temp(target_ip=""):
    if not _ufw_is_active():
        return None
    ip_clean = norm_ip(target_ip) if target_ip else ""
    if _ufw_port80_already_open(ip_clean):
        return None
    if ip_clean:
        argv = ["ufw", "allow", "proto", "tcp", "from", "any", "to", ip_clean, "port", "80", "comment", UFW_COMMENT]
        spec = ("ip", ip_clean)
    else:
        argv = ["ufw", "allow", "80/tcp", "comment", UFW_COMMENT]
        spec = ("global", "")
    rc, _, _ = _run_cmd(argv, timeout=15)
    return spec if rc == 0 else None


def _ufw_close_temp(spec):
    if not spec:
        return
    kind, ip_clean = spec
    if kind == "ip" and ip_clean:
        _run_cmd(["ufw", "delete", "allow", "proto", "tcp", "from", "any", "to", ip_clean, "port", "80"], timeout=15)
    else:
        _run_cmd(["ufw", "delete", "allow", "80/tcp"], timeout=15)


def _local_interface_ips():
    """Return set of normalized IPs on local interfaces, or None if unavailable."""
    env_ips = os.environ.get("GODNS_IPCERT_LOCAL_IPS")
    if env_ips is not None:
        out = set()
        for tok in re.split(r"[\s,]+", env_ips.strip()):
            n = norm_ip(tok)
            if n:
                out.add(n)
        return out
    addr_out = os.environ.get("GODNS_IPMAP_ADDR_OUT")
    if addr_out is None:
        if not shutil.which("ip"):
            return None
        rc, addr_out, _ = _run_cmd(["ip", "-o", "addr", "show"], timeout=5)
        if rc != 0:
            return None
    out = set()
    for line in (addr_out or "").splitlines():
        m = re.search(r"\binet6?\s+([^\s/]+)", line)
        if not m:
            continue
        n = norm_ip(m.group(1).split("%", 1)[0])
        if n:
            out.add(n)
    return out


class StandaloneResponder:
    kind = "standalone"

    def __init__(self, port=80, host="", target_ip=""):
        self.port = int(port)
        self.target_ip = norm_ip(target_ip) if target_ip else ""
        self.explicit_host = bool(host)
        if host:
            self.host = host
        elif self.target_ip:
            local_ips = _local_interface_ips()
            is_local = False
            try:
                if ipaddress.ip_address(self.target_ip).is_loopback:
                    is_local = True
            except ValueError:
                pass
            if not is_local:
                if local_ips is None:
                    # Interface inventory unavailable (e.g. macOS): attempt direct
                    # bind and gracefully fall back to wildcard on EADDRNOTAVAIL.
                    is_local = True
                else:
                    is_local = self.target_ip in local_ips
            if is_local:
                self.host = self.target_ip
            else:
                self.host = "::" if ":" in self.target_ip else "0.0.0.0"
        else:
            self.host = "0.0.0.0"
        self.srv = None
        self.thread = None
        self.ufw_rule = None

    def start(self):
        is_v6 = ":" in self.host
        v6only = True
        try:
            self.srv = _Http01Server(
                (self.host, self.port), _Http01Handler, is_v6=is_v6, v6only=v6only
            )
        except OSError as exc:
            if (
                exc.errno == errno.EADDRNOTAVAIL
                and not self.explicit_host
                and self.host not in ("0.0.0.0", "::")
            ):
                fallback = "::" if is_v6 else "0.0.0.0"
                try:
                    self.srv = _Http01Server(
                        (fallback, self.port),
                        _Http01Handler,
                        is_v6=is_v6,
                        v6only=v6only,
                    )
                    self.host = fallback
                except OSError as exc2:
                    if exc2.errno in (errno.EADDRINUSE, errno.EACCES):
                        raise Refusal(
                            "port80",
                            "TCP port %d is unavailable (%s)"
                            % (self.port, exc2.strerror or exc2),
                            code=3,
                        )
                    raise
            elif exc.errno in (errno.EADDRINUSE, errno.EACCES):
                raise Refusal(
                    "port80",
                    "TCP port %d is unavailable (%s)" % (self.port, exc.strerror or exc),
                    code=3,
                )
            else:
                raise
        self.srv.tokens = {}
        self.port = self.srv.server_address[1]
        self.thread = threading.Thread(
            target=self.srv.serve_forever,
            kwargs={"poll_interval": 0.2},
            name="godns-ipcert-http01",
            daemon=True,
        )
        self.thread.start()
        if self.port == 80 or os.environ.get("GODNS_IPCERT_TEST_UFW") == "1":
            self.ufw_rule = _ufw_open_temp(self.target_ip)
        return self

    def put(self, token, key_auth):
        self.srv.tokens[token] = key_auth

    def stop(self):
        if self.srv is not None:
            try:
                self.srv.shutdown()
            except Exception:
                pass
            self.srv.close_connections()
            try:
                self.srv.server_close()
            except Exception:
                pass
            if self.thread is not None:
                self.thread.join(2.0)
                self.thread = None
            self.srv = None
        if self.ufw_rule:
            _ufw_close_temp(self.ufw_rule)
            self.ufw_rule = None


class WebrootResponder:
    kind = "webroot"

    def __init__(self, root):
        self.root = root
        self.files = []

    def start(self):
        wk = os.path.join(self.root, ".well-known")
        ac = os.path.join(wk, "acme-challenge")
        os.makedirs(ac, exist_ok=True)
        try:
            os.chmod(wk, 0o755)
            os.chmod(ac, 0o755)
        except OSError:
            pass
        return self

    def put(self, token, key_auth):
        p = os.path.join(self.root, ".well-known", "acme-challenge", token)
        _atomic_write_text(p, key_auth, 0o644)
        self.files.append(p)

    def stop(self):
        for p in self.files:
            try:
                os.unlink(p)
            except OSError:
                pass
        self.files = []


def _parse_ss_port_holders(ss_out, port, target_ip=""):
    """Return list of (proc_name, addr_str) listening on TCP `port` conflicting with `target_ip`."""
    parsed = []
    port_str = str(port)
    for line in (ss_out or "").splitlines():
        cols = line.split()
        if len(cols) < 4:
            continue
        head = cols[0].lower()
        if head in ("tcp", "tcp6"):
            if len(cols) < 5:
                continue
            local = cols[4]
        elif head in ("udp", "udp6", "unconn"):
            continue
        elif head in ("listen", "estab"):
            local = cols[3]
        else:
            local = cols[3]
        if ":" not in local:
            continue
        addr_part, p_str = local.rsplit(":", 1)
        if p_str != port_str:
            continue
        addr_clean = addr_part.strip("[]")
        if "%" in addr_clean:
            addr_clean = addr_clean.split("%", 1)[0]
        if addr_clean not in ("0.0.0.0", "*", "::", ""):
            try:
                ip_o = ipaddress.ip_address(addr_clean)
                if isinstance(ip_o, ipaddress.IPv6Address) and ip_o.ipv4_mapped is not None:
                    ip_o = ip_o.ipv4_mapped
                addr_clean = str(ip_o)
            except ValueError:
                pass
        m = re.search(r'users:\(\("([^"]+)"', line)
        proc = m.group(1) if m else "unknown"
        parsed.append((proc, local, addr_clean))

    # On Linux, coexistence of a non-loopback AF_INET socket on the same TCP port
    # proves [::]:port has IPV6_V6ONLY=1 and does not conflict with IPv4 targets.
    v6_is_v6only = False
    for _, _, ac in parsed:
        if ac == "0.0.0.0":
            v6_is_v6only = True
            break
        if ac not in ("*", "::", ""):
            try:
                ip_o = ipaddress.ip_address(ac)
                if ip_o.version == 4 and not ip_o.is_loopback:
                    v6_is_v6only = True
                    break
            except ValueError:
                pass

    t_norm = norm_ip(target_ip) if target_ip else ""
    want_v6 = ":" in t_norm
    holders = []
    for proc, local, ac in parsed:
        matches = False
        if not t_norm:
            matches = True
        elif ac == "*":
            matches = True
        elif ac == "0.0.0.0":
            matches = not want_v6
        elif ac in ("::", ""):
            matches = want_v6 or (not v6_is_v6only)
        else:
            matches = norm_ip(ac) == t_norm
        if matches:
            holders.append((proc, local))
    return holders


def _acme_webroot_dir():
    return os.environ.get("GODNS_ACME_WEBROOT") or "/var/lib/godns/acme-webroot"


def _nginx_acme_conf_path():
    return os.environ.get("GODNS_NGINX_ACME_CONF") or "/etc/nginx/conf.d/godns-acme.conf"


def _nginx_bin():
    explicit = (os.environ.get("GODNS_NGINX_BIN") or "").strip()
    if explicit:
        return explicit if os.path.isfile(explicit) or shutil.which(explicit) else None
    return shutil.which("nginx")


def _nginx_is_running():
    if shutil.which("systemctl"):
        rc, _, _ = _run_cmd(["systemctl", "is-active", "--quiet", "nginx"], timeout=5)
        if rc == 0:
            return True
    if shutil.which("pgrep"):
        rc, _, _ = _run_cmd(["pgrep", "-x", "nginx"], timeout=5)
        if rc == 0:
            return True
    return False


def _nginx_reload(nginx_bin):
    """Reload nginx without disrupting active connections; honors GODNS_NGINX_BIN in sandboxes."""
    if (os.environ.get("GODNS_NGINX_BIN") or "").strip() and nginx_bin:
        rc, _, _ = _run_cmd([nginx_bin, "-s", "reload"], timeout=15)
        return rc == 0
    if shutil.which("systemctl"):
        rc, _, _ = _run_cmd(["systemctl", "reload", "nginx"], timeout=15)
        if rc == 0:
            return True
    if nginx_bin:
        rc, _, _ = _run_cmd([nginx_bin, "-s", "reload"], timeout=15)
        if rc == 0:
            return True
    return False


class AdditiveNginxWebrootResponder:
    """Additive nginx HTTP-01 webroot drop-in (/etc/nginx/conf.d/godns-acme.conf).

    Used when local nginx holds 0.0.0.0:80 or <target_ip>:80 (e.g. goVLESS Pro,
    goTelegram Pro, goAmnezia Pro, goKaskad, goCDN) and no existing read-only
    webroot already responds for <target_ip>. Never edits any neighbour nginx
    config; validates with `nginx -t` before reloading and rolls back immediately
    on any failure or on cleanup in stop().
    """

    kind = "nginx_webroot"

    def __init__(self, target_ip, port=80, holders=None):
        self.target_ip = norm_ip(target_ip) if target_ip else ""
        self.port = int(port)
        self.holders = list(holders or [])
        self.webroot = _acme_webroot_dir()
        self.conf_path = _nginx_acme_conf_path()
        self.nginx_bin = _nginx_bin()
        self.files = []
        self._wrote_conf = False
        self._prev_conf = None
        self._ufw_rule = None

    def _sandbox_allows_conf(self):
        # Mirror lib/certs_issue.sh guard: never touch real /etc/nginx/conf.d/godns-acme.conf
        # when running inside a sandboxed GODNS_ETC unless GODNS_NGINX_ACME_CONF is overridden.
        if _etc_dir() != "/etc/godns" and self.conf_path == "/etc/nginx/conf.d/godns-acme.conf":
            return False
        return True

    def _candidate_configs(self):
        t_clean = self.target_ip
        is_v6 = ":" in t_clean
        srv_name = ("[%s] %s" % (t_clean, t_clean)) if is_v6 else t_clean
        wild_listen = ("[::]:%d" % self.port) if is_v6 else str(self.port)
        spec_listen = ("[%s]:%d" % (t_clean, self.port)) if is_v6 else ("%s:%d" % (t_clean, self.port))

        has_specific_ip_holder = False
        for _, local_str in self.holders:
            addr_part = local_str.rsplit(":", 1)[0].strip("[]").split("%", 1)[0]
            if norm_ip(addr_part) == t_clean:
                has_specific_ip_holder = True
                break

        listens = [spec_listen, wild_listen] if has_specific_ip_holder else [wild_listen, spec_listen]
        configs = []
        for l_dir in listens:
            configs.append(
                "# Managed by goDNS Pro — additive HTTP-01 ACME challenge vhost.\n"
                "server {\n"
                "    listen %s;\n"
                "    server_name %s;\n"
                "    location ^~ /.well-known/acme-challenge/ {\n"
                "        root %s;\n"
                "        default_type \"text/plain\";\n"
                "        allow all;\n"
                "    }\n"
                "    location / {\n"
                "        return 404;\n"
                "    }\n"
                "}\n" % (l_dir, srv_name, self.webroot)
            )
        return configs

    def _restore_conf(self, reload_nginx=False):
        if not self._wrote_conf:
            return
        try:
            if self._prev_conf is None:
                if os.path.lexists(self.conf_path):
                    os.unlink(self.conf_path)
            else:
                _atomic_write_text(self.conf_path, self._prev_conf, 0o644)
        except OSError:
            pass
        self._wrote_conf = False
        if reload_nginx and self.nginx_bin:
            rc_t, _, _ = _run_cmd([self.nginx_bin, "-t"], timeout=15)
            if rc_t == 0:
                _nginx_reload(self.nginx_bin)

    def start(self):
        if not self.target_ip:
            raise Refusal("port80", "Cannot configure additive nginx ACME webroot without a target IP", code=3)
        if not self._sandbox_allows_conf():
            raise Refusal(
                "port80",
                "Port %d is held by nginx and no read-only ACME webroot responded for %s" % (self.port, self.target_ip),
                code=3,
            )
        if not self.nginx_bin:
            raise Refusal("port80", "Port %d is held by nginx but nginx binary is not in PATH" % self.port, code=3)

        parent_dir = os.path.dirname(self.webroot)
        wk = os.path.join(self.webroot, ".well-known")
        ac = os.path.join(wk, "acme-challenge")
        conf_dir = os.path.dirname(self.conf_path)
        os.makedirs(ac, exist_ok=True)
        if conf_dir:
            os.makedirs(conf_dir, exist_ok=True)
        for d in (parent_dir, self.webroot, wk, ac):
            if d and d != "/" and os.path.isdir(d):
                try:
                    os.chmod(d, 0o755)
                except OSError:
                    pass

        self._prev_conf = _read_text(self.conf_path) if os.path.isfile(self.conf_path) else None
        last_err = ""
        for cfg_text in self._candidate_configs():
            _atomic_write_text(self.conf_path, cfg_text, 0o644)
            self._wrote_conf = True
            rc_t, out_t, err_t = _run_cmd([self.nginx_bin, "-t"], timeout=15)
            if rc_t != 0:
                last_err = _redact((err_t or out_t or "").strip()[:240]) or ("nginx -t rc=%d" % rc_t)
                self._restore_conf(reload_nginx=False)
                continue
            if not _nginx_reload(self.nginx_bin):
                last_err = "failed to reload nginx"
                self._restore_conf(reload_nginx=False)
                continue
            if _probe_webroot(self.webroot, self.port, self.target_ip):
                if self.port == 80 or os.environ.get("GODNS_IPCERT_TEST_UFW") == "1":
                    self._ufw_rule = _ufw_open_temp(self.target_ip)
                return self
            last_err = "additive nginx ACME probe did not return expected token for %s" % self.target_ip
            self._restore_conf(reload_nginx=True)

        raise Refusal(
            "port80",
            "Additive nginx ACME webroot fallback failed for %s: %s" % (self.target_ip, last_err or "unknown error"),
            code=3,
        )

    def put(self, token, key_auth):
        p = os.path.join(self.webroot, ".well-known", "acme-challenge", token)
        _atomic_write_text(p, key_auth, 0o644)
        self.files.append(p)

    def stop(self):
        for p in self.files:
            try:
                os.unlink(p)
            except OSError:
                pass
        self.files = []
        self._restore_conf(reload_nginx=True)
        if self._ufw_rule:
            _ufw_close_temp(self._ufw_rule)
            self._ufw_rule = None


def _discover_nginx_webroots():
    """Read-only discovery of existing ACME webroot directories (never modifies nginx configs)."""
    cands = []
    env_wr = os.environ.get("GODNS_IPCERT_WEBROOT")
    if env_wr:
        cands.append(env_wr)
    godns_acme_conf = _nginx_acme_conf_path()
    if os.path.isfile(godns_acme_conf):
        cands.append(_acme_webroot_dir())
        if _acme_webroot_dir() != "/var/lib/godns/acme":
            cands.append("/var/lib/godns/acme")
    kaskad_wr = "/var/www/kaskad-acme"
    if os.path.isdir(kaskad_wr):
        cands.append(kaskad_wr)

    ngx = _nginx_bin()
    if ngx:
        rc, out, _ = _run_cmd([ngx, "-T"], timeout=10)
        if rc == 0 and out:
            in_acme = False
            for line in out.splitlines():
                s = line.strip()
                if "acme-challenge" in s and s.startswith("location"):
                    in_acme = True
                elif in_acme and s.startswith("}"):
                    in_acme = False
                elif in_acme:
                    m = re.match(r"^(?:root|alias)\s+([^;]+);", s)
                    if m:
                        d = m.group(1).strip().strip("\"'")
                        if d.endswith("/.well-known/acme-challenge") or d.endswith("/.well-known/acme-challenge/"):
                            d = re.sub(r"/\.well-known/acme-challenge/?$", "", d)
                        if d and os.path.isdir(d):
                            cands.append(d)
    if os.path.isdir("/var/www/html"):
        cands.append("/var/www/html")

    seen = set()
    uniq = []
    for d in cands:
        if d and d not in seen and os.path.isdir(d) and os.access(d, os.W_OK):
            seen.add(d)
            uniq.append(d)
    return uniq


def _probe_webroot(root_dir, port, target_ip):
    token = "godns-ipcert-probe-" + secrets.token_hex(8)
    expected = token + ".ok"
    wk = os.path.join(root_dir, ".well-known")
    ac = os.path.join(wk, "acme-challenge")
    probe_file = os.path.join(ac, token)
    try:
        os.makedirs(ac, exist_ok=True)
        try:
            os.chmod(wk, 0o755)
            os.chmod(ac, 0o755)
        except OSError:
            pass
        _atomic_write_text(probe_file, expected, 0o644)
        t_clean = norm_ip(target_ip) if target_ip else ""
        is_v6 = ":" in t_clean
        host_hdr = ("[%s]" % t_clean) if is_v6 else (t_clean or "127.0.0.1")
        env_host = (os.environ.get("GODNS_IPCERT_HTTP_HOST") or "").strip()
        connect_hosts = []
        if env_host:
            connect_hosts.append(
                ("[%s]" % env_host) if (":" in env_host and not env_host.startswith("[")) else env_host
            )
        if t_clean:
            ch = ("[%s]" % t_clean) if is_v6 else t_clean
            if ch not in connect_hosts:
                connect_hosts.append(ch)
        lo_host = "[::1]" if is_v6 else "127.0.0.1"
        if lo_host not in connect_hosts:
            connect_hosts.append(lo_host)
        for connect_host in connect_hosts:
            url = "http://%s:%d%s%s" % (connect_host, int(port), HTTP01_PREFIX, token)
            req = urllib.request.Request(url, headers={"Host": host_hdr, "User-Agent": UA})
            try:
                with urllib.request.urlopen(req, timeout=3) as r:
                    body = r.read(256).decode("ascii", "replace").strip()
                    if r.status == 200 and body == expected:
                        return True
            except Exception:
                continue
        return False
    except Exception:
        return False
    finally:
        try:
            os.unlink(probe_file)
        except OSError:
            pass


def _try_nginx_webroot_fallback(target_ip, port, holders=None):
    """Attempt existing read-only nginx webroot first, then additive godns-acme.conf drop-in."""
    for wr in _discover_nginx_webroots():
        if _probe_webroot(wr, port, target_ip):
            resp = WebrootResponder(wr)
            resp.start()
            return resp
    if holders is None:
        # EADDRINUSE fallback: only attempt additive nginx drop-in if local nginx is available/active
        if not _nginx_bin():
            return None
        if not (os.environ.get("GODNS_NGINX_ACME_CONF") or _nginx_is_running()):
            return None
    resp = AdditiveNginxWebrootResponder(target_ip, port=port, holders=holders)
    resp.start()
    return resp


def choose_responder(target_ip):
    port = int(os.environ.get("GODNS_IPCERT_HTTP_PORT") or "80")
    bind_host = os.environ.get("GODNS_IPCERT_HTTP_HOST") or ""

    if "GODNS_IPCERT_SS_OUT" in os.environ:
        ss_out = os.environ.get("GODNS_IPCERT_SS_OUT", "")
    elif shutil.which("ss"):
        _, ss_out, _ = _run_cmd(["ss", "-Hlntp"], timeout=10)
    else:
        ss_out = ""

    holders = _parse_ss_port_holders(ss_out, port, target_ip)
    if holders:
        procs = sorted({p for p, _ in holders})
        if procs == ["nginx"]:
            for wr in _discover_nginx_webroots():
                if _probe_webroot(wr, port, target_ip):
                    return WebrootResponder(wr)
            return AdditiveNginxWebrootResponder(target_ip, port=port, holders=holders)
        desc = ", ".join("%s (%s)" % (p, a) for p, a in holders[:4])
        raise Refusal("port80", "Port %d is busy (held by %s)" % (port, desc), code=3)

    return StandaloneResponder(port=port, host=bind_host, target_ip=target_ip)


# ── Storage & Metadata ─────────────────────────────────────────────────────

def load_meta():
    raw = _read_text(_meta_path())
    if not raw:
        return {}
    try:
        doc = json.loads(raw)
        return doc if isinstance(doc, dict) else {}
    except ValueError:
        return {}


def save_meta(doc):
    _ensure_dir(_ip_dir(), 0o700)
    _atomic_write_text(_meta_path(), json.dumps(doc, ensure_ascii=False, indent=2) + "\n", 0o600)


def note_try(ok, reason=None, text=None, retry_after=None):
    doc = load_meta()
    doc["last_try"] = {
        "at": _now_iso(),
        "ok": bool(ok),
        "reason": reason,
        "text": text,
        "retry_after": retry_after,
    }
    save_meta(doc)
    return doc


def _gc_old_stamps(keep_name):
    try:
        names = sorted(
            n for n in os.listdir(_ip_dir())
            if n[:1].isdigit() and os.path.isdir(os.path.join(_ip_dir(), n))
        )
    except OSError:
        return
    for name in names[:-KEEP_ISSUES]:
        if name != keep_name:
            shutil.rmtree(os.path.join(_ip_dir(), name), ignore_errors=True)


def install_ip_cert(chain_pem, key_src):
    _ensure_dir(_ip_dir(), 0o700)
    base = _stamp()
    target = os.path.join(_ip_dir(), base)
    idx = 1
    while os.path.exists(target):
        target = os.path.join(_ip_dir(), "%s-%d" % (base, idx))
        idx += 1
    os.makedirs(target, 0o700)
    _atomic_write_text(os.path.join(target, "fullchain.pem"), chain_pem, 0o644)
    os.chmod(key_src, 0o600)
    shutil.move(key_src, os.path.join(target, "privkey.pem"))
    tmp_link = os.path.join(_ip_dir(), ".current.new.%d" % os.getpid())
    if os.path.lexists(tmp_link):
        os.unlink(tmp_link)
    os.symlink(os.path.basename(target), tmp_link)
    os.replace(tmp_link, _current_dir())
    _gc_old_stamps(os.path.basename(target))
    return target


# ── Self-Signed Fallback Certificate ───────────────────────────────────────

def _parse_ip_list(raw_ip):
    ips = []
    if raw_ip:
        for tok in re.split(r"[,\s]+", str(raw_ip).strip()):
            n = norm_ip(tok)
            if n and n not in ips:
                ips.append(n)
    return ips


def _detect_default_ip():
    cfg_path = os.environ.get("GODNS_CONFIG") or os.path.join(
        os.environ.get("GODNS_DIR") or "/opt/godns", "config.json"
    )
    raw = _read_text(cfg_path)
    if raw:
        try:
            cfg = json.loads(raw)
        except ValueError:
            cfg = {}
        if isinstance(cfg, dict):
            for k in ("cert_host", "bind_ip", "bind_ip6"):
                v = norm_ip(cfg.get(k))
                if v and v not in ("0.0.0.0", "::"):
                    return v
    m = load_meta()
    if m.get("ip"):
        v = norm_ip(m.get("ip"))
        if v:
            return v
    if shutil.which("ip"):
        rc, out, _ = _run_cmd(["ip", "-4", "route", "get", "1.1.1.1"], timeout=5)
        if rc == 0:
            m2 = re.search(r"\bsrc\s+([0-9.]+)", out)
            if m2:
                v = norm_ip(m2.group(1))
                if v:
                    return v
    return None


def self_signed_status():
    fc = _self_fullchain_path()
    pk = _self_privkey_path()
    inf = read_cert_info(fc)
    if inf is None or not os.path.isfile(pk):
        return {
            "present": False,
            "fullchain": fc,
            "privkey": pk,
            "ips": [],
            "not_after": None,
            "sha256": None,
        }
    return {
        "present": True,
        "fullchain": fc,
        "privkey": pk,
        "ips": inf["ips"],
        "not_after": inf["not_after"],
        "sha256": inf["sha256"],
    }


def ensure_self_signed(ip_arg=None, force=False):
    crypto = OpensslCrypto()
    if not crypto.available():
        raise Refusal("openssl", "openssl CLI is not available")

    ips = _parse_ip_list(ip_arg)
    if not ips:
        det = _detect_default_ip()
        ips = [det] if det else ["127.0.0.1"]

    fc = _self_fullchain_path()
    pk = _self_privkey_path()
    if not force:
        inf = read_cert_info(fc)
        if (
            inf is not None
            and cert_key_matches(fc, pk)
            and (inf["not_after_ts"] - _now()) > 30 * 86400
            and all(x in inf["ips"] for x in ips)
        ):
            return {
                "ok": True,
                "created": False,
                "ips": inf["ips"],
                "fullchain": fc,
                "privkey": pk,
                "not_after": inf["not_after"],
                "sha256": inf["sha256"],
            }

    _ensure_dir(_self_dir(), 0o700)
    san_val = ", ".join("IP:%s" % x for x in ips)
    primary = ips[0]
    tmp_key = os.path.join(_self_dir(), ".new-privkey.%d.pem" % os.getpid())
    tmp_crt = os.path.join(_self_dir(), ".new-fullchain.%d.pem" % os.getpid())
    tmp_cfg = os.path.join(_self_dir(), ".openssl.%d.cnf" % os.getpid())
    cfg_body = (
        "[req]\n"
        "distinguished_name = dn\n"
        "x509_extensions = v3_ext\n"
        "prompt = no\n"
        "[dn]\n"
        "CN = %s\n"
        "[v3_ext]\n"
        "basicConstraints = CA:FALSE\n"
        "keyUsage = digitalSignature\n"
        "extendedKeyUsage = serverAuth\n"
        "subjectAltName = %s\n"
    ) % (primary, san_val)
    try:
        crypto.gen_ec(tmp_key)
        _atomic_write_text(tmp_cfg, cfg_body, 0o600)
        rc, out, err = _run_cmd(
            [
                OPENSSL, "req", "-x509", "-new", "-sha256",
                "-key", tmp_key,
                "-out", tmp_crt,
                "-days", "3650",
                "-config", tmp_cfg,
                "-extensions", "v3_ext",
            ],
            timeout=OPENSSL_TIMEOUT,
        )
        if rc != 0:
            raise IpcertError("openssl self-signed failed: %s" % _redact((err or out).strip()[:240]))
        os.chmod(tmp_key, 0o600)
        os.chmod(tmp_crt, 0o644)
        os.replace(tmp_key, pk)
        os.replace(tmp_crt, fc)
    finally:
        for p in (tmp_key, tmp_crt, tmp_cfg):
            if os.path.exists(p):
                try:
                    os.unlink(p)
                except OSError:
                    pass

    inf = read_cert_info(fc)
    if inf is None:
        raise IpcertError("generated self-signed certificate is unreadable")
    _atomic_write_text(
        _self_meta_path(),
        json.dumps(
            {
                "ips": inf["ips"],
                "not_after": inf["not_after"],
                "issued_at": _now_iso(),
                "sha256": inf["sha256"],
            },
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        0o600,
    )
    return {
        "ok": True,
        "created": True,
        "ips": inf["ips"],
        "fullchain": fc,
        "privkey": pk,
        "not_after": inf["not_after"],
        "sha256": inf["sha256"],
    }


# ── High-Level Operations ──────────────────────────────────────────────────

def directory_url(staging=False):
    env_url = os.environ.get("GODNS_ACME_DIRECTORY")
    if env_url:
        return env_url.strip()
    return LE_STAGING if staging else LE_PROD


def validate_public_ip(raw_ip, dir_url):
    ip_str = norm_ip(raw_ip)
    if not ip_str:
        raise Refusal("private", "No valid IP address available for IP certificate")
    addr = ipaddress.ip_address(ip_str)
    if _is_loopback_http(dir_url):
        if addr.is_unspecified or addr.is_multicast:
            raise Refusal("private", "IP address %s is not routable" % ip_str)
        if os.environ.get("GODNS_IPCERT_ALLOW_TEST_IP") != "1":
            for net in _RFC1918_NETS:
                if addr in net:
                    raise Refusal("private", "Private/non-public IP address %s cannot get a Let's Encrypt certificate" % ip_str)
        return ip_str
    if not addr.is_global:
        raise Refusal("private", "Private/non-public IP address %s cannot get a Let's Encrypt certificate" % ip_str)
    return ip_str


def ip_cert_status(target_ip=None):
    fc = _ip_fullchain_path()
    pk = _ip_privkey_path()
    inf = read_cert_info(fc)
    m = load_meta()
    norm_target = norm_ip(target_ip) if target_ip else norm_ip(_detect_default_ip())
    out = {
        "ok": True,
        "state": "none",
        "ip": m.get("ip"),
        "for_ip": norm_target,
        "not_before": None,
        "not_after": None,
        "hours_left": None,
        "days_left": None,
        "staging": False,
        "issuer": None,
        "profile": m.get("profile"),
        "sha256": None,
        "fullchain": fc,
        "privkey": pk,
        "serving": False,
        "renew_left_h": RENEW_LEFT_H,
        "last_try": m.get("last_try"),
        "self_signed": self_signed_status(),
    }
    if inf is None or not os.path.isfile(pk):
        return out

    left_h = (inf["not_after_ts"] - _now()) / 3600.0
    cert_ip = inf["ips"][0] if inf["ips"] else m.get("ip")
    out.update(
        ip=cert_ip,
        not_before=inf["not_before"],
        not_after=inf["not_after"],
        hours_left=round(left_h, 1),
        days_left=round(left_h / 24.0, 1),
        staging=bool(inf["staging"] or m.get("staging")),
        issuer=inf["issuer"],
        sha256=inf["sha256"],
    )
    covers_target = (norm_target is None) or (norm_target in inf["ips"])
    if left_h <= 0:
        out["state"] = "expired"
    elif not covers_target:
        out["state"] = "other_ip"
    elif left_h < RENEW_LEFT_H:
        out["state"] = "expiring"
    else:
        out["state"] = "valid"

    out["serving"] = bool(
        not out["staging"]
        and covers_target
        and left_h > SERVE_MIN_H
    )
    return out


def issue_ip_cert(ip_arg=None, staging=False, force=False, self_signed_fallback=False):
    dir_url = directory_url(staging)
    crypto = OpensslCrypto()
    resolved_ip = norm_ip(ip_arg) if ip_arg else _detect_default_ip()
    try:
        ip_str = validate_public_ip(resolved_ip, dir_url)
    except Refusal as exc:
        note_try(False, exc.reason, exc.text)
        return _handle_refusal(exc, resolved_ip, self_signed_fallback)

    cur = ip_cert_status(ip_str)
    if not force and cur["state"] == "valid" and bool(cur["staging"]) == bool(staging):
        return {
            "ok": True,
            "issued": False,
            "kept": True,
            "cert": cur,
            "via": None,
            "text": "IP certificate for %s is valid (%sh left)" % (ip_str, int(cur["hours_left"] or 0)),
        }

    if not crypto.available():
        exc = Refusal("openssl", "openssl CLI is not available")
        note_try(False, exc.reason, exc.text)
        return _handle_refusal(exc, ip_str, self_signed_fallback)

    last = load_meta().get("last_try") or {}
    wait_ts = _epoch(last.get("retry_after") or "")
    if not force and last.get("reason") == "limit" and wait_ts and wait_ts > _now():
        exc = Refusal(
            "limit",
            last.get("text") or ("Rate limited until %s" % last.get("retry_after")),
            retry_after=last.get("retry_after"),
        )
        return _handle_refusal(exc, ip_str, self_signed_fallback)

    try:
        res = _do_issue(ip_str, dir_url, staging, crypto)
    except AcmeError as exc:
        note_try(False, exc.reason, exc.text, exc.retry_after)
        ref = Refusal(exc.reason, exc.text, retry_after=exc.retry_after, code=1)
        return _handle_refusal(ref, ip_str, self_signed_fallback)
    except Refusal as exc:
        note_try(False, exc.reason, exc.text, exc.retry_after)
        return _handle_refusal(exc, ip_str, self_signed_fallback)
    except (IpcertError, OSError, ValueError) as exc:
        msg = _redact(str(exc))
        note_try(False, "server", msg)
        ref = Refusal("server", msg, code=1)
        return _handle_refusal(ref, ip_str, self_signed_fallback)

    note_try(True)
    return res


def _handle_refusal(exc, ip_str, self_signed_fallback):
    doc = dict(exc.doc)
    if self_signed_fallback:
        try:
            ss = ensure_self_signed(ip_str)
            doc["fallback"] = "self_signed"
            doc["self_signed"] = ss
        except Exception as ss_exc:
            doc["fallback_error"] = _redact(str(ss_exc))
    doc["code"] = exc.code
    return doc


def _do_issue(ip_str, dir_url, staging, crypto):
    _ensure_dir(_ip_dir(), 0o700)
    _ensure_dir(_work_dir(), 0o700)
    akey = _account_key_path(staging)
    if not os.path.isfile(akey):
        crypto.gen_rsa(akey)

    client = AcmeClient(dir_url, crypto, akey)
    profiles = client.profiles()
    if profiles and PROFILE not in profiles:
        raise AcmeError("profile", "ACME CA does not advertise '%s' profile" % PROFILE)
    client.register()

    responder = choose_responder(ip_str)
    try:
        responder.start()
    except Refusal as exc:
        if exc.reason == "port80" and isinstance(responder, StandaloneResponder):
            fb = _try_nginx_webroot_fallback(ip_str, responder.port)
            if fb is not None:
                responder = fb
            else:
                raise
        else:
            raise
    via = responder.kind
    try:
        order_url, order = client.new_order(ip_str, PROFILE)
        for authz_url in order.get("authorizations") or []:
            got = client.http01(authz_url)
            if got is None:
                continue
            ch, token, key_auth = got
            responder.put(token, key_auth)
            client.answer(ch["url"])
            client.poll(authz_url, want=("valid",), during="http-01")
    finally:
        responder.stop()

    key_tmp = os.path.join(_work_dir(), "privkey.%d.pem" % os.getpid())
    if os.path.exists(key_tmp):
        os.unlink(key_tmp)
    crypto.gen_ec(key_tmp)
    try:
        csr_der = build_csr_der(crypto, key_tmp, ip_str, _work_dir())
        order = client.poll(order_url, want=("ready", "valid"), during="order")
        if order.get("status") == "ready":
            client.finalize(order, csr_der)
            order = client.poll(order_url, want=("valid",), during="finalize")
        cert_url = order.get("certificate")
        if not cert_url:
            raise AcmeError("server", "ACME order valid but missing certificate URL")
        chain_pem = client.certificate(cert_url)
        try:
            inf = parse_cert_pem(chain_pem)
        except ValueError as exc:
            raise AcmeError("server", "issued certificate unreadable: %s" % exc)
        if ip_str not in inf["ips"]:
            raise AcmeError("server", "issued certificate does not cover IP %s" % ip_str)
        install_ip_cert(chain_pem, key_tmp)
    finally:
        if os.path.exists(key_tmp):
            try:
                os.unlink(key_tmp)
            except OSError:
                pass

    m = load_meta()
    m.update(
        ip=ip_str,
        not_after=inf["not_after"],
        issued_at=_now_iso(),
        profile=PROFILE,
        staging=bool(staging),
        ca="letsencrypt-staging" if staging else "letsencrypt",
        sha256=inf["sha256"],
    )
    save_meta(m)
    st = ip_cert_status(ip_str)
    return {
        "ok": True,
        "issued": True,
        "kept": False,
        "cert": st,
        "via": via,
        "text": "Issued IP certificate for %s via %s (valid until %s)" % (ip_str, via, inf["not_after"]),
    }


def tick_ip_cert(ip_arg=None):
    ip_str = norm_ip(ip_arg) if ip_arg else _detect_default_ip()
    st = ip_cert_status(ip_str)
    if st["state"] == "valid" and not st["staging"]:
        return {
            "ok": True,
            "action": "none",
            "renewed": False,
            "why": "valid",
            "cert": st,
            "text": "IP certificate is valid (%sh left)" % int(st["hours_left"] or 0),
        }
    res = issue_ip_cert(ip_arg=ip_str, staging=False, force=False, self_signed_fallback=False)
    if res.get("ok"):
        renewed = bool(res.get("issued"))
        res["action"] = "renewed" if renewed else "none"
        res["renewed"] = renewed
        return res
    res["action"] = "failed"
    res["renewed"] = False
    return res


def remove_ip_cert():
    removed = False
    for d in (_ip_dir(), _acme_dir(), _self_dir()):
        if os.path.lexists(d):
            shutil.rmtree(d, ignore_errors=True)
            removed = True
    try:
        if os.path.isdir(_tls_dir()) and not os.listdir(_tls_dir()):
            os.rmdir(_tls_dir())
    except OSError:
        pass
    return {"ok": True, "removed": removed}


# ── CLI Entrypoint ─────────────────────────────────────────────────────────

def _emit(doc, as_json=True, quiet=False):
    if as_json:
        sys.stdout.write(json.dumps(doc, ensure_ascii=False) + "\n")
    elif not quiet:
        txt = doc.get("text") or ("OK" if doc.get("ok") else doc.get("reason") or "error")
        sys.stdout.write(str(txt) + "\n")


def main(argv=None):
    p = argparse.ArgumentParser(prog="ipcert.py", description="goDNS Pro IP certificate manager")
    sub = p.add_subparsers(dest="cmd")

    p_st = sub.add_parser("status")
    p_st.add_argument("--ip", default=None)
    p_st.add_argument("--json", action="store_true")

    p_is = sub.add_parser("issue")
    p_is.add_argument("--ip", default=None)
    p_is.add_argument("--staging", action="store_true")
    p_is.add_argument("--force", action="store_true")
    p_is.add_argument("--self-signed-fallback", action="store_true")
    p_is.add_argument("--json", action="store_true")

    p_ss = sub.add_parser("ensure-self")
    p_ss.add_argument("--ip", default=None)
    p_ss.add_argument("--force", action="store_true")
    p_ss.add_argument("--json", action="store_true")

    p_tk = sub.add_parser("tick")
    p_tk.add_argument("--ip", default=None)
    p_tk.add_argument("--quiet", action="store_true")
    p_tk.add_argument("--json", action="store_true")

    p_rm = sub.add_parser("remove")
    p_rm.add_argument("--json", action="store_true")

    args = p.parse_args(argv)
    if not args.cmd:
        p.print_help(sys.stderr)
        return 2

    if args.cmd == "status":
        doc = ip_cert_status(args.ip)
        _emit(doc, as_json=args.json or True)
        return 0

    if args.cmd == "issue":
        doc = issue_ip_cert(
            ip_arg=args.ip,
            staging=args.staging,
            force=args.force,
            self_signed_fallback=args.self_signed_fallback,
        )
        _emit(doc, as_json=args.json)
        return 0 if doc.get("ok") else int(doc.get("code") or 1)

    if args.cmd == "ensure-self":
        try:
            doc = ensure_self_signed(ip_arg=args.ip, force=args.force)
        except Refusal as exc:
            _emit(exc.doc, as_json=args.json)
            return int(exc.code or 1)
        except (IpcertError, OSError, ValueError) as exc:
            _emit({"ok": False, "reason": "server", "text": _redact(str(exc))}, as_json=args.json)
            return 1
        _emit(doc, as_json=args.json)
        return 0

    if args.cmd == "tick":
        doc = tick_ip_cert(ip_arg=args.ip)
        _emit(doc, as_json=args.json, quiet=args.quiet)
        return 0 if doc.get("ok") else int(doc.get("code") or 1)

    if args.cmd == "remove":
        doc = remove_ip_cert()
        _emit(doc, as_json=args.json)
        return 0

    return 2


if __name__ == "__main__":
    raise SystemExit(main())
