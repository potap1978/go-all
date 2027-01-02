"""Links of TrustTunnel «tt://?<base64url>» (DEEP_LINK.md of the TrustTunnel server, Apache-2.0; SPEC-TT §3.2, §4.7).

``encode(fields)`` — the link of version 1 (the server 1.1.0, the CLI 1.1.11 and the apps 1.2 refuse version 2): TLV, the
tag and the length — varints of TLS (RFC 9000 §16), base64url without «=», the tags in the order of the server 1.1.0
(``deeplink/src/encode.rs``): 00 version, 01 hostname, 05 username, 06 password, 02 each address, 0B
client_random_prefix, 03 custom_sni, 04 has_ipv6 (only false), 07 skip_verification (only true), 0A anti_dpi (only true),
08 certificate (DER one after another), 09 upstream_protocol (only http3), 0C name, 0D dns_upstreams; empty strings
and lists are not written. The parser of the pool writes the same bytes of a pasted TOML config (egress_parse.py
``_tt_encode`` in install.sh — a test).

``decode(link)`` — the fields of a link by its form only (tests: the round with egress_parse.py ``tt_fields``, which
also checks the names and the addresses against this node); ValueError — not a link of TrustTunnel.

The fields — the dict of egress_parse.py ``tt_fields``: {"hostname", "addresses" [«host:port» | «[v6]:port»],
"custom_sni" ("" — none), "has_ipv6", "username", "password", "skip_verification", "certificate" (PEM, "" — the
system CAs), "upstream_protocol" ("http2" | "http3"; 1 | 2 taken too), "anti_dpi", "client_random_prefix" ("" — none),
"name" ("" — none), "dns_upstreams" [str]}. A link holds the password in clear text: never in a journal, an answer of
the API or a report (util.redact hides «tt://…» whole)."""

import base64
import re

VERSION = 1                     # what Kaskad writes
VERSION_MAX = 2                 # what a link of a key may say (2 adds only the subscription of 0x0E)
LINK_MAX = 8192                 # bytes of a link (the clients take links up to 8 KiB)
TLV_MAX = 64
PROTO = {"http2": 1, "http3": 2}
_B64 = re.compile(r"^[A-Za-z0-9_-]+\Z")
_PEM = re.compile(r"-----BEGIN CERTIFICATE-----([A-Za-z0-9+/=\s]*?)-----END CERTIFICATE-----")
_STR = {0x01: "hostname", 0x03: "custom_sni", 0x05: "username", 0x06: "password", 0x0B: "client_random_prefix",
        0x0C: "name"}
_BOOL = {0x04: "has_ipv6", 0x07: "skip_verification", 0x0A: "anti_dpi"}


def varint(n):
    """The varint of RFC 9000 §16 of ``n`` — the shortest form."""
    if n < 0:
        raise ValueError("varint below zero")
    if n < 0x40:
        return bytes([n])
    if n < 0x4000:
        return (n | 0x4000).to_bytes(2, "big")
    if n < 0x40000000:
        return (n | 0x80000000).to_bytes(4, "big")
    if n < 0x4000000000000000:
        return (n | 0xC000000000000000).to_bytes(8, "big")
    raise ValueError("varint too large")


def _read_varint(b, i):
    if i >= len(b):
        raise ValueError("varint cut short")
    n = 1 << (b[i] >> 6)
    if i + n > len(b):
        raise ValueError("varint cut short")
    v = b[i] & 0x3F
    for x in b[i + 1:i + n]:
        v = (v << 8) | x
    return v, i + n


def _tlv(tag, value):
    return varint(tag) + varint(len(value)) + value


def pem_to_der(pem):
    """DER (one after another) of a PEM chain of certificates; b"" — none; ValueError — anything but
    «BEGIN/END CERTIFICATE» blocks of strict base64 and blanks."""
    pem = str(pem or "")
    if not pem.strip():
        return b""
    blocks = []
    rest = _PEM.sub(lambda m: blocks.append(m.group(1)) or "", pem)
    if rest.strip() or not blocks:
        raise ValueError("not a PEM chain of certificates")
    der = b"".join(base64.b64decode("".join(b.split()), validate=True) for b in blocks)
    if not der:
        raise ValueError("an empty certificate")
    return der


def der_to_pem(der):
    """PEM of a DER chain «30 82 <length> …» one after another — as ssl.DER_cert_to_PEM_cert writes each."""
    out, i = [], 0
    while i < len(der):
        if der[i:i + 2] != b"\x30\x82" or len(der) - i < 4:
            raise ValueError("not a DER certificate")
        n = 4 + int.from_bytes(der[i + 2:i + 4], "big")
        if n > len(der) - i:
            raise ValueError("a certificate cut short")
        b = base64.standard_b64encode(der[i:i + n]).decode("ascii")
        out.append("-----BEGIN CERTIFICATE-----\n" + "\n".join(b[k:k + 64] for k in range(0, len(b), 64))
                   + "\n-----END CERTIFICATE-----\n")
        i += n
    return "".join(out)


def _text(fields, key, need=False):
    v = fields.get(key)
    if v is None or v == "":
        if need:
            raise ValueError("no %s" % key)
        return b""
    if not isinstance(v, str):
        raise ValueError("%s is not a string" % key)
    return v.encode("utf-8")


def encode(fields):
    """«tt://?…» of version 1 of ``fields`` (the dict of the module doc); ValueError — a required field is missing
    (hostname, addresses, username, password) or a field is of another type."""
    f = dict(fields or {})
    addrs = f.get("addresses") or []
    if not isinstance(addrs, (list, tuple)) or not addrs or not all(isinstance(a, str) and a for a in addrs):
        raise ValueError("no addresses")
    b = _tlv(0x00, varint(VERSION)) + _tlv(0x01, _text(f, "hostname", True))
    b += _tlv(0x05, _text(f, "username", True)) + _tlv(0x06, _text(f, "password", True))
    for a in addrs:
        b += _tlv(0x02, a.encode("utf-8"))
    crp = _text(f, "client_random_prefix")
    if crp:
        b += _tlv(0x0B, crp)
    sni = _text(f, "custom_sni")
    if sni:
        b += _tlv(0x03, sni)
    for key, tag, default in (("has_ipv6", 0x04, True), ("skip_verification", 0x07, False), ("anti_dpi", 0x0A, False)):
        v = f.get(key, default)
        if not isinstance(v, bool):
            raise ValueError("%s is not a bool" % key)
        if v != default:
            b += _tlv(tag, b"\x01" if v else b"\x00")
    der = pem_to_der(f.get("certificate"))
    if der:
        b += _tlv(0x08, der)
    proto = f.get("upstream_protocol") or "http2"
    proto = PROTO.get(proto, proto)
    if proto not in (1, 2):
        raise ValueError("upstream_protocol is neither http2 nor http3")
    if proto == 2:
        b += _tlv(0x09, b"\x02")
    name = _text(f, "name")
    if name:
        b += _tlv(0x0C, name)
    dns = f.get("dns_upstreams") or []
    if not isinstance(dns, (list, tuple)) or not all(isinstance(x, str) and x for x in dns):
        raise ValueError("dns_upstreams is not a list of strings")
    if dns:
        b += _tlv(0x0D, b"".join(varint(len(x.encode("utf-8"))) + x.encode("utf-8") for x in dns))
    return "tt://?" + base64.urlsafe_b64encode(b).decode("ascii").rstrip("=")


def decode(link):
    """The fields (the dict of the module doc) of a link by its form: ≤ LINK_MAX bytes, «tt://?» or «tt://», canonical
    base64url, ≤ TLV_MAX entries, the tags ≤ 0xff, version ≤ VERSION_MAX, no 0x0E/0x0F, the four required fields; the
    names and the addresses are not checked here (egress_parse.py tt_fields does). ValueError — not such a link."""
    s = str(link or "").strip()
    if len(s.encode("utf-8", "surrogateescape")) > LINK_MAX or not s.lower().startswith("tt://"):
        raise ValueError("not a link of TrustTunnel")
    body = s[5:][1:] if s[5:].startswith("?") else s[5:]
    if not _B64.match(body) or len(body) % 4 == 1:
        raise ValueError("not base64url")
    raw = base64.urlsafe_b64decode(body + "=" * (-len(body) % 4))
    if base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=") != body:
        raise ValueError("not canonical base64url")
    f = {"hostname": "", "addresses": [], "custom_sni": "", "has_ipv6": True, "username": "", "password": "",
         "skip_verification": False, "certificate": "", "upstream_protocol": "http2", "anti_dpi": False,
         "client_random_prefix": "", "name": "", "dns_upstreams": []}
    i, n_tlv, version = 0, 0, 0
    while i < len(raw):
        n_tlv += 1
        if n_tlv > TLV_MAX:
            raise ValueError("too many entries")
        tag, i = _read_varint(raw, i)
        n, i = _read_varint(raw, i)
        if tag > 0xFF or n > len(raw) - i:
            raise ValueError("a broken entry")
        v, i = raw[i:i + n], i + n
        if tag == 0x00:
            version, j = _read_varint(v, 0)
            if j != len(v):
                raise ValueError("a broken version")
        elif tag in (0x0E, 0x0F):
            raise ValueError("a link of TrustTunnel 1.3 (subscription, client_random_auth_key)")
        elif tag == 0x02:
            f["addresses"].append(v.decode("utf-8"))
        elif tag in _STR:
            f[_STR[tag]] = v.decode("utf-8")
        elif tag in _BOOL:
            if v not in (b"\x00", b"\x01"):
                raise ValueError("a broken bool")
            f[_BOOL[tag]] = v == b"\x01"
        elif tag == 0x08:
            f["certificate"] = der_to_pem(v)
        elif tag == 0x09:
            if v not in (b"\x01", b"\x02"):
                raise ValueError("a broken upstream_protocol")
            f["upstream_protocol"] = "http3" if v == b"\x02" else "http2"
        elif tag == 0x0D:
            out, k = [], 0
            while k < len(v):
                m, k = _read_varint(v, k)
                if m > len(v) - k:
                    raise ValueError("a broken dns_upstreams")
                out.append(v[k:k + m].decode("utf-8"))
                k += m
            f["dns_upstreams"] = out
    if version > VERSION_MAX:
        raise ValueError("a newer version of the link")
    if not (f["hostname"] and f["addresses"] and f["username"] and f["password"]):
        raise ValueError("a required field is missing")
    return f
