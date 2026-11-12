"""The install key of an exit node (k3/handoff/SPEC-exit-node-install-key-2026-11-10.md, К2–К4, К11.1): one line
``KIK<N>.<P>.<C>`` — the whole description of one installation on one node. No secrets in it (Р5).

    encode(payload)        -> the key line: the payload canonical (keys sorted, no spaces), base64url without «=»,
                              the first 16 hex of SHA-256 of ``KIK<N>.<P>``
    decode(text)           -> (payload, None) | (None, (code, detail)) — К4 п. 1–6 (the string only)
    validate(payload)      -> None | (code, detail) — К4 п. 7–11 (fields, values, the rules К3.5, the terms)
    check(text)            -> (payload, None) | (None, (code, detail)) — п. 1–11
    make(payload)          -> the key line, checked by п. 1–11 before it leaves (Ш3: an error here is a defect of the
                              gateway — ``KeyDefect``, the installation never starts)
    product_ports(product) -> [(proto, port, bind)] of К11.1 (the rule ``port_clash``; the ports the gateway checks)
    check_fields(pid, f)   -> None | the path of the first bad value of some fields of a product (before any ssh)

Pure standard library: the codes and the order of the checks are the contract (К10), the same in every product."""

import base64
import hashlib
import ipaddress
import json
import re

VERSION = 1
SUPPORTED = (1,)
MAXLEN = 3072
MAXDEPTH = 6
SHAPE = re.compile(r"\AKIK([1-9][0-9]{0,2})\.([A-Za-z0-9_-]+)\.([0-9a-f]{16})\Z")
PRODUCTS = ("goamnezia", "govless")
DOMAIN_MODES = {"goamnezia": ("lite_site", "pro"), "govless": ("pro",)}
MODES = {"goamnezia": ("lite", "lite_site", "pro"), "govless": ("pro", "lite")}


class KeyDefect(Exception):
    """A key the gateway itself built fails its own check (Ш3): a defect of the gateway, not of the person."""

    def __init__(self, code, detail):
        self.code, self.detail = code, detail
        super().__init__("%s %s" % (code, json.dumps(detail, sort_keys=True)))


class _Fail(Exception):
    pass


def canon(obj):
    """The canonical JSON of the contract (К2, К5.2): keys sorted, no spaces, ASCII."""
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("ascii")


def _sum(head):
    return hashlib.sha256(head.encode("ascii")).hexdigest()[:16]


def encode(payload):
    p = base64.urlsafe_b64encode(canon(payload)).decode("ascii").rstrip("=")
    head = "KIK%d.%s" % (payload["v"], p)
    return head + "." + _sum(head)


def _strict(raw):
    def nodup(pairs):
        d = {}
        for k, v in pairs:
            if k in d:
                raise _Fail()
            d[k] = v
        return d

    def nofloat(_x):
        raise _Fail()

    obj = json.loads(raw, object_pairs_hook=nodup, parse_float=nofloat, parse_constant=nofloat)

    def depth(o):
        if isinstance(o, dict):
            return 1 + max([depth(v) for v in o.values()] or [0])
        if isinstance(o, list):
            return 1 + max([depth(v) for v in o] or [0])
        return 0
    if depth(obj) > MAXDEPTH:
        raise _Fail()
    return obj


def decode(text):
    """К4 п. 1–6. ``text`` — str or bytes (a paste: spaces and line breaks at the edges are dropped)."""
    if isinstance(text, bytes):
        s = text.strip(b" \t\r\n")
        if len(s) > MAXLEN:
            return None, ("E_KEY_TOO_LONG", {"length": len(s), "max": MAXLEN})
        try:
            s = s.decode("ascii")
        except UnicodeDecodeError:
            return None, ("E_KEY_FORMAT", {"reason": "shape"})
    elif isinstance(text, str):
        s = text.strip(" \t\r\n")
        if len(s) > MAXLEN:
            return None, ("E_KEY_TOO_LONG", {"length": len(s), "max": MAXLEN})
    else:
        return None, ("E_KEY_FORMAT", {"reason": "shape"})
    m = SHAPE.match(s)
    if not m:
        return None, ("E_KEY_FORMAT", {"reason": "shape"})
    ver = int(m.group(1))
    if ver not in SUPPORTED:
        return None, ("E_KEY_VERSION", {"got": ver, "supported": list(SUPPORTED)})
    if _sum(s.rsplit(".", 1)[0]) != m.group(3):
        return None, ("E_KEY_CHECKSUM", {})
    try:
        b = m.group(2)
        if len(b) % 4 == 1:
            raise _Fail()
        raw = base64.urlsafe_b64decode(b + "=" * (-len(b) % 4))
        if any(c < 0x20 or c > 0x7E for c in bytearray(raw)):
            raise _Fail()
        obj = _strict(raw.decode("ascii"))
        if not isinstance(obj, dict):
            raise _Fail()
    except Exception:
        return None, ("E_KEY_FORMAT", {"reason": "payload"})
    if obj.get("v") != ver or isinstance(obj.get("v"), bool):
        return None, ("E_KEY_FORMAT", {"reason": "version_mismatch"})
    return obj, None


# ── values (К3) ─────────────────────────────────────────────────────────

def is_int(x):
    return isinstance(x, int) and not isinstance(x, bool)


def _rx(p):
    c = re.compile(r"\A(?:" + p + r")\Z")
    return lambda x: isinstance(x, str) and c.match(x) is not None


def _enum(*vals):
    return lambda x: isinstance(x, str) and x in vals


def _irange(lo, hi):
    return lambda x: is_int(x) and lo <= x <= hi


_V4RE = re.compile(r"\A(25[0-5]|2[0-4][0-9]|1[0-9][0-9]|[1-9]?[0-9])(\.(25[0-5]|2[0-4][0-9]|1[0-9][0-9]|[1-9]?[0-9])){3}\Z")
_V4_DENY = [ipaddress.ip_network(n) for n in ("0.0.0.0/8", "10.0.0.0/8", "100.64.0.0/10", "127.0.0.0/8",
                                              "169.254.0.0/16", "172.16.0.0/12", "192.168.0.0/16", "224.0.0.0/3")]
_V6_GLOBAL = ipaddress.ip_network("2000::/3")


def v4_any(x):
    return isinstance(x, str) and _V4RE.match(x) is not None


def v4_pub(x):
    """IPv4 of К3.2: the usual form, not of the private, loopback, link-local, multicast nets (documentation ones
    pass: the examples are built on them)."""
    return v4_any(x) and not any(ipaddress.IPv4Address(x) in n for n in _V4_DENY)


def v6_pub(x):
    """IPv6 of К3.2: RFC 5952 (lower case, compressed), no zone, no brackets, of 2000::/3."""
    if not isinstance(x, str) or not re.match(r"\A[0-9a-f:]{2,39}\Z", x):
        return False
    try:
        a = ipaddress.IPv6Address(x)
    except ValueError:
        return False
    return str(a) == x and a in _V6_GLOBAL


def allow_item(x):
    if not isinstance(x, str):
        return False
    if "/" not in x:
        return v4_pub(x) or v6_pub(x)
    a, _, ln = x.partition("/")
    if not re.match(r"\A(0|[1-9][0-9]{0,2})\Z", ln):
        return False
    ln = int(ln)
    if v4_pub(a):
        return 24 <= ln <= 32
    if v6_pub(a):
        return 48 <= ln <= 128
    return False


_DOMAIN = _rx(r"([a-z0-9](-*[a-z0-9])*)(\.([a-z0-9](-*[a-z0-9])*))+")


def domain_ok(x):
    return _DOMAIN(x) and len(x) <= 253


TEMPLATE = _rx(r"[a-z0-9][a-z0-9_-]{0,63}")
NAME = _rx(r"[A-Za-z0-9_-]{1,32}")
PRODUCT_VERSION = _rx(r"[0-9]{1,4}(\.[0-9]{1,4}){1,3}")
PUBKEY = _rx(r"ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAI[A-Za-z0-9+/]{43}")
IID = _rx(r"[0-9a-f]{16}")
TAG = _rx(r"[0-9a-f]{32}")
SHA256 = _rx(r"[0-9a-f]{64}")
_TIME = lambda x: is_int(x) and 0 <= x <= 2 ** 53
_BOOL = lambda x: isinstance(x, bool)
_FAMILY = lambda x: is_int(x) and x in (4, 6)


# Schema: ("obj", {field: schema}, null ok) · ("arr", item, min, max, unique) · ("val", check, null ok) · ("prod",) —
# the fields of a product depend on its id.
def _O(fields, null=False):
    return ("obj", fields, null)


def _A(item, lo, hi, uniq=False):
    return ("arr", item, lo, hi, uniq)


def _V(check, null=False):
    return ("val", check, null)


_PROD_COMMON = {
    "id": _V(_enum(*PRODUCTS)),
    "ref": _V(_enum("main", "dev", "test")),
    "version": _V(PRODUCT_VERSION),
    "mode": _V(lambda x: isinstance(x, str)),
    "domain": _V(domain_ok, True),
    "site": _O({"template": _V(lambda x: x == "random" or TEMPLATE(x))}, True),
    "terms": _O({"accepted": _V(_BOOL), "at": _V(_TIME)}),
}
_PROD_GA = {
    "mode": _V(_enum(*MODES["goamnezia"])),
    "profiles": _A(_O({"profile": _V(_enum("awg1", "awg2", "awg3")),
                       "line": _V(_enum("1.0", "1.5", "2.0", "3.1")),
                       "port": _V(_irange(1, 65535)),
                       "preset": _V(_enum("default", "quic", "router"))}), 1, 3),
    "dns": _A(_V(v4_any), 1, 2),
    "users": _A(_O({"name": _V(NAME), "profile": _V(_enum("awg1", "awg2", "awg3")), "family": _V(_FAMILY)}), 0, 10),
}
_PROD_GV = {
    "mode": _V(_enum(*MODES["govless"])),
    "sni": _V(lambda x: x == "auto" or domain_ok(x), True),
    "transport": _V(_enum("tcp", "xhttp", "grpc")),
    "fp": _V(_enum("chrome", "firefox", "safari", "ios", "android", "edge", "random", "randomized")),
    "panel_port": _V(_irange(1024, 65535)),
    "sub_port": _V(_irange(1024, 65535)),
    "users": _A(_O({"name": _V(NAME), "family": _V(_FAMILY)}), 0, 10),
}
ROOT = _O({
    "v": _V(lambda x: x == 1 and is_int(x)),
    "iid": _V(IID),
    "created": _V(_TIME),
    "lang": _V(_enum("ru", "en")),
    "node": _O({"addr4": _V(v4_pub), "addr6": _V(v6_pub, True)}),
    "kaskad": _O({"pubkey": _V(PUBKEY)}),
    "bind": _O({"tag": _V(TAG), "expires": _V(_TIME)}),
    "pkg": _O({"manifest_sha256": _V(SHA256)}, True),
    "shield": _O({"scan": _V(_BOOL), "vk": _V(_BOOL), "allow": _A(_V(allow_item), 0, 16, True)}),
    "products": _A(("prod",), 1, 2),
})


def _prod_fields(obj, for_unknown):
    pid = obj.get("id") if isinstance(obj, dict) else None
    f = dict(_PROD_COMMON)
    if pid == "goamnezia":
        f.update(_PROD_GA)
    elif pid == "govless":
        f.update(_PROD_GV)
    elif for_unknown:                   # no known id: a field of either product is not «unknown» (the value check says)
        f.update(_PROD_GA)
        f.update(_PROD_GV)
    return f


def _fields(spec, val, for_unknown=False):
    return _prod_fields(val, for_unknown) if spec[0] == "prod" else spec[1]


def _join(path, k):
    return (path + "." + k) if path else k


def _walk_unknown(val, spec, path):
    if spec[0] in ("obj", "prod") and isinstance(val, dict):
        fl = _fields(spec, val, True)
        for k in sorted(val):
            if k not in fl:
                return _join(path, k)
            r = _walk_unknown(val[k], fl[k], _join(path, k))
            if r:
                return r
    elif spec[0] == "arr" and isinstance(val, list):
        for i, it in enumerate(val):
            r = _walk_unknown(it, spec[1], "%s[%d]" % (path, i))
            if r:
                return r
    return None


def _walk_missing(val, spec, path):
    if spec[0] in ("obj", "prod") and isinstance(val, dict):
        fl = _fields(spec, val)
        for k in sorted(fl):
            if k not in val:
                return _join(path, k)
            r = _walk_missing(val[k], fl[k], _join(path, k))
            if r:
                return r
    elif spec[0] == "arr" and isinstance(val, list):
        for i, it in enumerate(val):
            r = _walk_missing(it, spec[1], "%s[%d]" % (path, i))
            if r:
                return r
    return None


def _walk_value(val, spec, path):
    kind = spec[0]
    if kind == "val":
        if val is None:
            return None if spec[2] else path
        return None if spec[1](val) else path
    if kind in ("obj", "prod"):
        if val is None and kind == "obj" and spec[2]:
            return None
        if not isinstance(val, dict):
            return path
        fl = _fields(spec, val)
        for k in sorted(fl):
            r = _walk_value(val[k], fl[k], _join(path, k))
            if r:
                return r
        return None
    if kind == "arr":
        if not isinstance(val, list) or not (spec[2] <= len(val) <= spec[3]):
            return path
        for i, it in enumerate(val):
            r = _walk_value(it, spec[1], "%s[%d]" % (path, i))
            if r:
                return r
        if spec[4] and len(set(json.dumps(x, sort_keys=True) for x in val)) != len(val):
            return path
        return None
    return path


def check_fields(pid, fields):
    """Some fields of a product object of К3.4 (what the person typed: ports, profiles, DNS) by the schema of the key,
    before anything is asked or built (Н-39: a port out of range is said before the root password). -> the path of
    the first bad value inside the product (``panel_port``, ``profiles[0].port``) or None."""
    spec = _prod_fields({"id": pid}, False)
    for k in sorted(fields):
        if k not in spec:
            return k
        r = _walk_unknown(fields[k], spec[k], k) or _walk_missing(fields[k], spec[k], k) \
            or _walk_value(fields[k], spec[k], k)
        if r:
            return r
    return None


def product_ports(p):
    """[(proto, port, bind)] a product takes by К11.1 (with К0 п. 3 and 10): public ones, then the loopback."""
    out = []
    if p["id"] == "goamnezia":
        site = p["mode"] in DOMAIN_MODES["goamnezia"]
        if site:
            out += [("tcp", 443, "public"), ("tcp", 80, "public")]
        out += [("udp", x["port"], "public") for x in p["profiles"]]
        if site:
            out += [("tcp", 1985, "loopback")]
    else:
        out += [("tcp", 443, "public"), ("tcp", 80, "public"),
                ("tcp", p["panel_port"], "public"), ("tcp", p["sub_port"], "public"), ("tcp", 62789, "loopback")]
    return out


def rule(o):
    """The first broken rule of К3.5 (in its order) or None."""
    ps = o["products"]
    if not (o["bind"]["expires"] > o["created"] and o["bind"]["expires"] - o["created"] <= 86400):
        return "bind_window"
    ids = [p["id"] for p in ps]
    if len(set(ids)) != len(ids):
        return "dup_product"
    if any((p["domain"] is not None) != (p["mode"] in DOMAIN_MODES[p["id"]]) for p in ps):
        return "mode_domain"
    if any((p["site"] is not None) != (p["mode"] in DOMAIN_MODES[p["id"]]) for p in ps):
        return "mode_site"
    if any(p["id"] == "govless" and (p["sni"] is not None) != (p["mode"] == "lite") for p in ps):
        return "mode_sni"
    if any(p["id"] == "govless" and p["mode"] == "pro" and p["transport"] != "tcp" for p in ps):
        return "pro_transport"
    for p in ps:
        if p["id"] == "goamnezia":
            prs = [x["profile"] for x in p["profiles"]]
            pts = [x["port"] for x in p["profiles"]]
            if len(set(prs)) != len(prs) or len(set(pts)) != len(pts):
                return "profile_dup"
    for p in ps:
        if p["id"] == "goamnezia":
            lines = {}
            for x in p["profiles"]:
                if x["line"] not in (("1.0", "1.5") if x["profile"] == "awg1" else ("2.0", "3.1")):
                    return "line_pair"
                lines[x["profile"]] = x["line"]
            if "awg2" in lines and "awg3" in lines and lines["awg2"] == lines["awg3"]:
                return "line_pair"
    if any(p["id"] == "goamnezia" and p["mode"] == "pro" and
           sum(1 for x in p["profiles"] if x["port"] == 443) != 1 for p in ps):
        return "pro_udp443"
    for p in ps:
        names = [u["name"] for u in p["users"]]
        if len(set(names)) != len(names):
            return "user_dup"
    for p in ps:
        if p["id"] == "goamnezia":
            have = set(x["profile"] for x in p["profiles"])
            if any(u["profile"] not in have for u in p["users"]):
                return "user_profile"
    if any(u["family"] == 6 for p in ps for u in p["users"]) and o["node"]["addr6"] is None:
        return "family_addr"
    seen = {}
    for p in ps:
        for proto, port, _b in product_ports(p):
            if seen.setdefault((proto, port), p["id"]) != p["id"]:
                return "port_clash"
    fixed_tcp = set()
    for p in ps:
        for proto, port, _b in product_ports(p):
            if proto == "tcp" and not (p["id"] == "govless" and port in (p["panel_port"], p["sub_port"])):
                fixed_tcp.add(port)
    for p in ps:
        if p["id"] == "govless" and (p["panel_port"] == p["sub_port"] or p["panel_port"] in fixed_tcp
                                     or p["sub_port"] in fixed_tcp):
            return "port_clash"
    return None


def validate(o):
    """К4 п. 7–11 over a decoded payload -> None | (code, detail)."""
    p = _walk_unknown(o, ROOT, "")
    if p:
        return "E_KEY_FIELD_UNKNOWN", {"path": p}
    p = _walk_missing(o, ROOT, "")
    if p:
        return "E_KEY_FIELD_MISSING", {"path": p}
    p = _walk_value(o, ROOT, "")
    if p:
        return "E_KEY_FIELD_VALUE", {"path": p}
    r = rule(o)
    if r:
        return "E_KEY_COMBINATION", {"rule": r}
    for pr in o["products"]:
        if pr["terms"]["accepted"] is not True:
            return "E_TERMS_REQUIRED", {"product": pr["id"]}
    return None


def check(text):
    obj, err = decode(text)
    if err:
        return None, err
    err = validate(obj)
    return (None, err) if err else (obj, None)


def make(payload):
    """Ш3: the key line of ``payload``, checked by К4 п. 1–11 and decoded back to the same payload; anything else —
    ``KeyDefect`` (the installation does not start)."""
    try:
        key = encode(payload)
    except (KeyError, TypeError, ValueError, UnicodeEncodeError):
        raise KeyDefect("E_KEY_FORMAT", {"reason": "payload"})
    obj, err = check(key)
    if err:
        raise KeyDefect(*err)
    if canon(obj) != canon(payload):
        raise KeyDefect("E_KEY_FORMAT", {"reason": "payload"})
    return key


def sha256_text(s):
    return hashlib.sha256(s.encode("ascii")).hexdigest()
