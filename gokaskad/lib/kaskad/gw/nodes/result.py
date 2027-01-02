"""What comes from a node is foreign input (раздел 9 п. 1: the node may be broken into): the result К9.2 checked by its
schema and size before anything is taken from it; strings shown to a person — cleaned (``clean``).

    parse(obj, size)        -> the result as it is | ResultError(E_RESULT_INVALID): ≤ 256 KiB, exactly the fields of
                               К9.2/К9.1, their types and values
    match(res, key_obj)     -> None | E_RESULT_INVALID: the products, their exits (names, families, hosts) — those
                               of the key, in its order
    bind_check(res, task)   -> None | code: 3.5 — contract 1, the iid and the tag of the record «ждёт привязки»
                               (E_TAG_MISMATCH), the tag not used yet («used»)
    clean(text, limit)      -> one line for a screen: no control characters (C0, C1, DEL), no bidi or zero-width
                               marks, no HTML, secrets hidden, at most ``limit``
    info(obj)               -> the answer ``info`` of the mediator / the probe, checked and reduced
    kept(r)                 -> [str] — ``W_LEFT`` (what stayed on the node after a rollback by design), cleaned
    caps(obj), uadd(obj, users), udel(obj, names)
                            -> the answers of goInstaller ``caps`` and of a product ``key-user-add``/``key-user-del``
                               (U1–U1.2), checked; None — broken"""

import ipaddress
import json
import re
import urllib.parse

from ... import util
from . import agent, kik

RESULT_MAX = 256 * 1024
_CODE = re.compile(r"\A[A-Z][A-Z0-9_]{1,40}\Z")
_TOKEN = re.compile(r"\A[A-Za-z0-9._-]{1,32}\Z")
_NOTE = re.compile(r"\A[A-Za-z0-9._-]{0,32}\Z")
_ROLES = ("awg", "vless", "site", "acme", "panel", "sub", "pages", "mcp", "api", "ssh-hop")
_CTL = re.compile(u"[\u0000-\u001f\u007f-\u009f​-‏‪-‮⁠-⁩﻿  ]")
_TAGS = re.compile(r"<[^>]{0,200}>")
TOP = ("bind", "changed", "code", "contract", "detail", "iid", "installer", "message", "node", "products",
       "replayed", "rolled_back", "shield", "status", "warnings")
PROD = ("access", "changed", "code", "contract", "detail", "domain", "exits", "id", "iid", "message", "mode", "ports",
        "ref", "replayed", "status", "version", "warnings")
EXIT = ("family", "format", "host", "key", "kind", "line", "name", "port", "profile", "transport")
ACCESS = ("kind", "login", "password", "url")


class ResultError(Exception):
    def __init__(self, code, why=""):
        self.code = code
        super().__init__("%s %s" % (code, why))


def clean(text, limit=300):
    s = util.redact(str(text if text is not None else ""))
    s = _TAGS.sub(" ", s)
    s = _CTL.sub(" ", s)
    s = s.replace("<", " ").replace(">", " ")
    s = " ".join(s.split())
    return s if len(s) <= limit else s[:limit - 1] + "…"


def _is_int(x):
    return isinstance(x, int) and not isinstance(x, bool)


def _str(x, n=2000):
    return isinstance(x, str) and len(x) <= n


def _scalar(x):
    return x is None or isinstance(x, bool) or _is_int(x) or _str(x, 300)


def _detail(d):
    """``detail`` of К10: a small object of scalars or lists of scalars (``left``, ``got``, ``supported``)."""
    if not isinstance(d, dict) or len(d) > 16:
        return False
    for k, v in d.items():
        if not _TOKEN.match(k):
            return False
        if isinstance(v, list):
            if len(v) > 64 or not all(_scalar(x) for x in v):
                return False
        elif not _scalar(v):
            return False
    return True


def _warnings(w):
    return isinstance(w, list) and len(w) <= 32 and all(
        isinstance(x, dict) and set(x) == {"code", "message", "detail"} and _str(x["code"], 40)
        and _str(x["message"]) and _detail(x["detail"]) for x in w)


def _port(p):
    return (isinstance(p, dict) and set(p) == {"proto", "port", "bind", "role", "note"}
            and p["proto"] in ("tcp", "udp") and _is_int(p["port"]) and 0 < p["port"] < 65536
            and p["bind"] in ("public", "loopback") and p["role"] in _ROLES
            and isinstance(p["note"], str) and _NOTE.match(p["note"]) is not None)


def _exit(e):
    if not isinstance(e, dict) or set(e) != set(EXIT):
        return False
    if not (kik.NAME(e["name"]) and e["family"] in (4, 6) and _is_int(e["family"])):
        return False
    if not (_is_int(e["port"]) and 0 < e["port"] < 65536 and e["transport"] in ("udp", "tcp")):
        return False
    if not _str(e["host"], 64) or not _str(e["key"], 16384) or not e["key"] or "\x00" in e["key"]:
        return False
    if e["kind"] == "awg":
        return (e["format"] == "conf" and e["profile"] in ("awg1", "awg2", "awg3")
                and e["line"] in ("1.0", "1.5", "2.0", "3.1") and "[Interface]" in e["key"] and "[Peer]" in e["key"])
    if e["kind"] == "vless":
        return (e["format"] == "uri" and e["profile"] is None and e["line"] is None
                and e["key"].startswith("vless://") and len(e["key"].splitlines()) == 1 and len(e["key"]) <= 4096)
    return False


def _access(a):
    return (isinstance(a, dict) and set(a) == set(ACCESS) and a["kind"] == "panel"
            and all(_str(a[k], 512) and len(a[k].splitlines()) <= 1 for k in ("url", "login", "password")))


def _product(p):
    if not isinstance(p, dict) or set(p) != set(PROD):
        return False
    if not (p["contract"] == 1 and _is_int(p["contract"]) and (p["iid"] is None or kik.IID(p["iid"]))):
        return False
    if p["id"] not in kik.PRODUCTS or p["status"] not in ("ok", "refused", "failed") or not _CODE.match(
            str(p["code"])):
        return False
    if not (_str(p["message"]) and _detail(p["detail"]) and isinstance(p["changed"], bool)
            and isinstance(p["replayed"], bool)):
        return False
    if not (_str(p["version"], 32) and _str(p["ref"], 32) and _str(p["mode"], 32)
            and (p["domain"] is None or kik.domain_ok(p["domain"]))):
        return False
    if not (isinstance(p["ports"], list) and len(p["ports"]) <= 64 and all(_port(x) for x in p["ports"])):
        return False
    if not (isinstance(p["exits"], list) and len(p["exits"]) <= 10 and all(_exit(x) for x in p["exits"])):
        return False
    if not (isinstance(p["access"], list) and len(p["access"]) <= 4 and all(_access(x) for x in p["access"])):
        return False
    return _warnings(p["warnings"])


def parse(obj, size=None):
    """The result К9.2 as it came (a dict) -> the same dict, or ResultError(E_RESULT_INVALID)."""
    if size is None:
        try:
            size = len(json.dumps(obj, ensure_ascii=False).encode("utf-8"))
        except (TypeError, ValueError):
            raise ResultError("E_RESULT_INVALID", "not JSON")
    if size > RESULT_MAX:
        raise ResultError("E_RESULT_INVALID", "too big")
    r = obj
    if not isinstance(r, dict) or set(r) != set(TOP):
        raise ResultError("E_RESULT_INVALID", "fields")
    if not (_is_int(r["contract"]) and r["contract"] == 1):
        raise ResultError("E_RESULT_INVALID", "contract")
    if not (r["iid"] is None or kik.IID(r["iid"])):
        raise ResultError("E_RESULT_INVALID", "iid")
    if r["status"] not in ("ok", "refused", "failed") or not _CODE.match(str(r["code"])):
        raise ResultError("E_RESULT_INVALID", "status")
    if not (_str(r["message"]) and _detail(r["detail"]) and all(isinstance(r[k], bool)
                                                                for k in ("changed", "rolled_back", "replayed"))):
        raise ResultError("E_RESULT_INVALID", "flags")
    if not (r["bind"] is None or (isinstance(r["bind"], dict) and set(r["bind"]) == {"tag"}
                                  and kik.TAG(r["bind"]["tag"]))):
        raise ResultError("E_RESULT_INVALID", "bind")
    ins = r["installer"]
    if not (isinstance(ins, dict) and set(ins) == {"id", "version"} and ins["id"] == "goinstaller"
            and _str(ins["version"], 32)):
        raise ResultError("E_RESULT_INVALID", "installer")
    nd = r["node"]
    if not (nd is None or (isinstance(nd, dict) and set(nd) == {"os", "arch", "mem_mb"} and _str(nd["os"], 64)
                           and _str(nd["arch"], 32) and _is_int(nd["mem_mb"]))):
        raise ResultError("E_RESULT_INVALID", "node")
    sh = r["shield"]
    if not (sh is None or (isinstance(sh, dict) and set(sh) == {"scan", "vk", "allow"}
                           and isinstance(sh["scan"], bool) and isinstance(sh["vk"], bool)
                           and isinstance(sh["allow"], list) and len(sh["allow"]) <= 16
                           and all(kik.allow_item(x) for x in sh["allow"]))):
        raise ResultError("E_RESULT_INVALID", "shield")
    if not (isinstance(r["products"], list) and len(r["products"]) <= 2 and all(_product(p) for p in r["products"])):
        raise ResultError("E_RESULT_INVALID", "products")
    if not _warnings(r["warnings"]):
        raise ResultError("E_RESULT_INVALID", "warnings")
    return r


KEPT_MAX = 32
KEPT_READ = 1024                    # W_LEFT lines looked at before the list is cut to KEPT_MAX
IMAGE_WHY = {"in_use": "image-used", "failed": "image-failed"}      # why an image stayed -> the kind of its line


def images(doc):
    """Н-122: what the mediator says of the images of the installation after the rollback of «Удалить всё с ноды»
    (``images`` of its answer to ``install-rollback``): {"gone": {name}, "left": {name: "in_use" | "failed"}}; a
    mediator of 1.1.0 says nothing, a broken word is no word — None (the images stay named as the installer left
    them). Foreign input: names by the mediator's own rule (``agent.R_IMAGE``) only, the reasons — the two we know."""
    if not isinstance(doc, dict) or not isinstance(doc.get("gone"), list) or not isinstance(doc.get("left"), dict):
        return None

    def name(x):
        return isinstance(x, str) and len(x) <= 128 and bool(agent.R_IMAGE.match(x))
    return {"gone": set(x for x in doc["gone"][:64] if name(x)),
            "left": dict((k, v) for k, v in list(doc["left"].items())[:64]
                         if name(k) and isinstance(v, str) and v in IMAGE_WHY)}


def _is_pkg(line):
    return line.partition(":")[0] in ("pkg", "package")


def kept(r, images=None):
    """What the installer says stayed on the node after its rollback by design (``W_LEFT``: packages, images — К0 п. 8)
    in a result of the installation or of the rollback — ``warnings[].detail.left`` of the result and of its
    products, cleaned, without repeats, at most KEPT_MAX. Not ``left`` of an unfinished rollback (E_ROLLBACK_FAILED).
    Any shape is read safely (the answer of a rollback is not checked by ``parse``). -> [str].

    Н-122: ``images`` (``images()``) — the mediator took the images of the installation off: an image gone is not
    named, one that stayed says why by its kind (``image-used:<name>`` — a container uses it, ``image-failed:<name>``).
    A long list is cut to KEPT_MAX by leaving packages out, never the few other lines (two products bring 36 packages
    and more — the images, the folders and the files were cut off the end and nobody named them)."""
    out, seen = [], set()
    if not isinstance(r, dict):
        return out
    ws = list(r.get("warnings") or []) if isinstance(r.get("warnings"), list) else []
    for p in r.get("products") or [] if isinstance(r.get("products"), list) else []:
        if isinstance(p, dict) and isinstance(p.get("warnings"), list):
            ws += p["warnings"]
    for w in ws:
        if not isinstance(w, dict) or w.get("code") != "W_LEFT" or not isinstance(w.get("detail"), dict):
            continue
        for x in w["detail"].get("left") or [] if isinstance(w["detail"].get("left"), list) else []:
            s = clean(x, 80) if isinstance(x, str) else ""
            kind, _, name = s.partition(":")
            if images is not None and kind in ("image", "img") and name:
                if name in images["gone"]:
                    continue
                if name in images["left"]:
                    s = "%s:%s" % (IMAGE_WHY[images["left"][name]], name)
            if s and s not in seen and len(out) < KEPT_READ:
                seen.add(s)
                out.append(s)
    if len(out) > KEPT_MAX:
        rest = [x for x in out if not _is_pkg(x)][:KEPT_MAX]
        keep = set(rest + [x for x in out if _is_pkg(x)][:KEPT_MAX - len(rest)])
        out = [x for x in out if x in keep]
    return out


def pro_link_matches(leg, domain):
    """Check the public VLESS link, not the internal inbound behind a reverse proxy."""
    try:
        link = urllib.parse.urlsplit(leg["key"])
        args = urllib.parse.parse_qs(link.query, keep_blank_values=True)
        host = link.hostname
        if host != domain and ipaddress.ip_address(host) != ipaddress.ip_address(leg["host"]):
            return False
        return (link.scheme == "vless" and leg["transport"] == "tcp" and link.port == leg["port"] == 443
                and args.get("security") == ["tls"] and args.get("sni", [host]) == [domain]
                and args.get("type", ["tcp"]) in (["tcp"], ["raw"])
                and all(v.lower() in ("0", "false") for k, vals in args.items()
                        if k.lower() in ("allowinsecure", "insecure") for v in vals))
    except (KeyError, TypeError, ValueError):
        return False


def match(res, key):
    """The products and exits of an «ok» result against the key (К11 «Сквозная сверка стыков»). -> None | reason."""
    if res["status"] != "ok":
        return None
    if [p["id"] for p in res["products"]] != [p["id"] for p in key["products"]]:
        return "products"
    for got, want in zip(res["products"], key["products"]):
        if got["status"] != "ok":
            return "product_status"
        if [e["name"] for e in got["exits"]] != [u["name"] for u in want["users"]]:
            return "exits"
        for e, u in zip(got["exits"], want["users"]):
            if e["family"] != u["family"]:
                return "family"
            host = key["node"]["addr4"] if u["family"] == 4 else key["node"]["addr6"]
            if e["host"] != host:
                return "host"
            if e["kind"] != ("awg" if want["id"] == "goamnezia" else "vless"):
                return "kind"
            if want["id"] == "govless" and want["mode"] == "pro" and (
                    got["mode"] != "pro" or got["domain"] != want["domain"]
                    or not pro_link_matches(e, want["domain"])):
                return "vless_tls"
    return None


def bind_check(res, task):
    """3.5. -> None (accept) | "used" (this tag took a result already: nothing new) | E_TAG_MISMATCH."""
    if res["contract"] != 1 or res["iid"] != task["iid"]:
        return "E_TAG_MISMATCH"
    if not isinstance(res["bind"], dict) or res["bind"].get("tag") != task.get("tag"):
        return "E_TAG_MISMATCH"
    if task.get("tag_used"):
        return "used"
    return None


def _addr_ok(fam, a):
    try:
        ip = ipaddress.ip_address(a)
    except ValueError:
        return False
    return ip.version == fam


def info(obj):
    """The answer of ``info`` (or of the probe) -> its fields checked; anything off — None."""
    if not isinstance(obj, dict) or obj.get("ok") is not True:
        return None
    nd = obj.get("node")
    if not (isinstance(nd, dict) and _str(nd.get("os"), 64) and _str(nd.get("arch"), 32)
            and _is_int(nd.get("mem_mb")) and _is_int(nd.get("disk_free_mb"))):
        return None
    if not _is_int(obj.get("time")):
        return None
    addrs = [a for a in obj.get("addrs") or [] if isinstance(a, dict) and _is_int(a.get("family"))
             and a["family"] in (4, 6) and isinstance(a.get("addr"), str) and _addr_ok(a["family"], a["addr"])]
    listen = [p for p in obj.get("listen") or [] if isinstance(p, dict) and p.get("proto") in ("tcp", "udp")
              and _is_int(p.get("port")) and 0 < p["port"] < 65536]
    reserved = [p for p in obj.get("reserved") or [] if isinstance(p, dict) and p.get("proto") in ("tcp", "udp")
                and _is_int(p.get("port")) and 0 < p["port"] < 65536]
    prods = obj.get("products") if isinstance(obj.get("products"), dict) else {}
    ufw = obj.get("ufw") if isinstance(obj.get("ufw"), dict) else {}
    pend = obj.get("pending_rollback")
    partial = obj.get("partial_products") if isinstance(obj.get("partial_products"), list) else []
    partial_clean = []
    for p in partial[:8]:
        if isinstance(p, str) and p in kik.PRODUCTS and p not in partial_clean:
            partial_clean.append(p)
    return {"agent": obj.get("agent") if _str(obj.get("agent"), 32) else None, "time": obj["time"],
            "node": {"os": clean(nd["os"], 64), "arch": clean(nd["arch"], 32), "mem_mb": nd["mem_mb"],
                     "disk_free_mb": nd["disk_free_mb"]},
            "addrs": [{"if": clean(a.get("if"), 32), "family": a["family"], "addr": a["addr"]} for a in addrs[:64]],
            "listen": [{"proto": p["proto"], "port": p["port"], "bind": "loopback" if p.get("bind") == "loopback"
                        else "public", "holder": clean(p.get("holder"), 32) or "unknown"} for p in listen[:512]],
            "reserved": [{"proto": p["proto"], "port": p["port"], "owner": clean(p.get("owner"), 32)}
                         for p in reserved[:512]],
            "products": dict((k, clean(prods.get(k), 32) if isinstance(prods.get(k), str) else None)
                             for k in ("goinstaller", "goamnezia", "govless")),
            "ufw": {"active": ufw.get("active") is True, "limit22": ufw.get("limit22") is True},
            "caps": _probe_caps(obj.get("caps")),
            "pending_rollback": pend if isinstance(pend, str) and kik.IID(pend) else None,
            "partial_products": partial_clean}


def _probe_caps(c):
    """The probe's ``caps`` (Н-75: can the products already on the node give exits) -> {"goinstaller": "ok" | "old" |
    "none", "products": {id: [caps]}} or None — not asked (``info`` of the mediator) or not known."""
    if not isinstance(c, dict) or c.get("goinstaller") not in ("ok", "old", "none"):
        return None
    ps = c.get("products") if c["goinstaller"] == "ok" and isinstance(c.get("products"), dict) else {}
    return {"goinstaller": c["goinstaller"],
            "products": dict((p, [x for x in ps[p][:16] if isinstance(x, str) and _CAP.match(x)])
                             for p in kik.PRODUCTS if isinstance(ps.get(p), list))}


# ── the exits of a product already on the node (SPEC-exit-node-web-manual U1, U1.1, U1.2) ──

_CAP = re.compile(r"\A[a-z0-9-]{1,32}\Z")
CAPS_ADDRS_MAX = 32


def _pub(fam, a):
    if not isinstance(a, str):
        return False
    if fam == 4:
        return kik.v4_pub(a)
    if fam == 6:
        return kik.v6_pub(a)
    return False


def caps(obj):
    """The answer of ``goinstall --install-key caps --json`` -> {"goinstaller", "addrs": [{"family", "addr"}] (public,
    canonical, no repeats, ≤ 32), "products": {id: {"version", "mode", "caps": [...]}}} of goAmnezia pro and goVLESS
    only — foreign strings cleaned; anything off — None."""
    if not isinstance(obj, dict) or obj.get("ok") is not True or not _str(obj.get("goinstaller"), 32):
        return None
    addrs, seen = [], set()
    for a in obj.get("addrs") if isinstance(obj.get("addrs"), list) else []:
        if isinstance(a, dict) and _is_int(a.get("family")) and _pub(a["family"], a.get("addr")) \
                and a["addr"] not in seen:
            seen.add(a["addr"])
            addrs.append({"family": a["family"], "addr": a["addr"]})
    prods = obj.get("products") if isinstance(obj.get("products"), dict) else {}
    out = {}
    for pid in kik.PRODUCTS:
        x = prods.get(pid)
        if not isinstance(x, dict):
            continue
        c = x.get("caps") if isinstance(x.get("caps"), list) else []
        out[pid] = {"version": clean(x["version"], 32) if isinstance(x.get("version"), str) else None,
                    "mode": clean(x["mode"], 32) if isinstance(x.get("mode"), str) else None,
                    "caps": [y for y in c[:16] if isinstance(y, str) and _CAP.match(y)]}
    return {"goinstaller": clean(obj["goinstaller"], 32), "addrs": addrs[:CAPS_ADDRS_MAX], "products": out}


def _uhead(obj):
    if not isinstance(obj, dict) or not isinstance(obj.get("ok"), bool) or not _CODE.match(str(obj.get("code"))):
        return None
    d = obj.get("detail", {})
    return {"ok": obj["ok"], "code": obj["code"], "detail": dict(d) if _detail(d) else {}}


def uadd(obj, users):
    """The answer of a product to ``key-user-add`` for the asked ``users`` ([{"name", "family", "addr"}]) -> {"ok",
    "code", "detail", "exits"}: a refusal with its code and detail; an «ok» — one exit per user in its order, with the
    fields of К9.1 plus ``addr`` and ``existed`` (U1.2), the name, the family and the address asked, ``host`` =
    ``addr``. A broken answer — None."""
    head = _uhead(obj)
    if head is None:
        return None
    if not head["ok"]:
        return dict(head, exits=[])
    ex = obj.get("exits")
    if not isinstance(ex, list) or len(ex) != len(users):
        return None
    out = []
    for e, u in zip(ex, users):
        if not isinstance(e, dict) or not set(EXIT) <= set(e) <= set(EXIT) | {"addr", "existed"} \
                or not isinstance(e.get("existed"), bool):
            return None
        base = dict((k, e[k]) for k in EXIT)
        if not _exit(base) or e["name"] != u["name"] or e["family"] != u["family"] or e.get("addr") != u["addr"] \
                or e["host"] != e["addr"] or (u.get("profile") is not None and e["profile"] != u["profile"]):
            return None
        out.append(dict(base, addr=e["addr"], existed=e["existed"]))
    return dict(head, detail={}, exits=out)


def udel(obj, names):
    """The answer of a product to ``key-user-del`` for ``names`` -> {"ok", "code", "detail", "removed", "missing"}
    (only names asked, in their order); a broken answer — None."""
    head = _uhead(obj)
    if head is None:
        return None
    if not head["ok"]:
        return dict(head, removed=[], missing=[])
    rm, ms = obj.get("removed"), obj.get("missing")
    if not isinstance(rm, list) or not isinstance(ms, list) or any(x not in names for x in rm + ms):
        return None
    return dict(head, detail={}, removed=[x for x in names if x in rm], missing=[x for x in names if x in ms])


_SECRET_CTL = re.compile(r"[\x00-\x1f\x7f-\x9f]")


def xui_access(res):
    """[q18] Extract and strictly validate auto-installed 3X-UI panel access from a goVLESS onboarding result.
    Returns {"url", "username", "password", "panel_port", "web_base_path"} or None (foreign input validated)."""
    if not isinstance(res, dict) or res.get("status") != "ok":
        return None
    prods = res.get("products")
    if not isinstance(prods, list):
        return None
    for p in prods:
        if not isinstance(p, dict) or p.get("id") != "govless" or p.get("status") != "ok":
            continue
        panel_port = None
        for pt in p.get("ports") if isinstance(p.get("ports"), list) else []:
            if isinstance(pt, dict) and pt.get("role") == "panel" and _is_int(pt.get("port")) and 0 < pt["port"] < 65536:
                panel_port = pt["port"]
                break
        for a in p.get("access") if isinstance(p.get("access"), list) else []:
            if not isinstance(a, dict) or a.get("kind") != "panel":
                continue
            url = a.get("url")
            login = a.get("login")
            password = a.get("password")
            if not (isinstance(url, str) and isinstance(login, str) and isinstance(password, str)):
                continue
            url = url.strip()
            login = login.strip()
            if not (1 <= len(url) <= 512 and 1 <= len(login) <= 128 and 1 <= len(password) <= 512):
                continue
            if _CTL.search(url) or any(c in url for c in (" ", "\t", "<", ">")) or _CTL.search(login) or _SECRET_CTL.search(password):
                continue
            try:
                u = urllib.parse.urlsplit(url)
                u_port = u.port
            except ValueError:
                continue
            scheme = (u.scheme or "").lower()
            if scheme not in ("https", "http") or not u.hostname or "@" in u.netloc:
                continue
            if u_port is not None and not (1 <= u_port <= 65535):
                continue
            port = u_port if u_port is not None else (panel_port if panel_port is not None else (443 if scheme == "https" else 80))
            path = u.path or "/"
            if not path.startswith("/") or len(path) > 256:
                continue
            return {
                "url": url,
                "username": login,
                "password": password,
                "panel_port": port,
                "web_base_path": path,
            }
    return None
