#!/usr/bin/env python3
# goVLESS — Copyright (c) 2025-2026 potap1978. All rights reserved.
# Licensed under the goVLESS Source-Available License (see the LICENSE file).
# Redistribution, mirroring, or republishing in any form — whole or partial,
# modified or not — is prohibited without prior written permission.
"""Install-key contract v1 helper for `govless.sh --action=key-install|key-rollback`.

The task on stdin is untrusted. Everything here parses it strictly and hands the
shell only values that already passed a regular expression, one KEY=VALUE per
line. Nothing from the task ever reaches a command line.

Subcommands (all output on stdout, one JSON object or KEY=VALUE lines):
  validate  <task>                    -> KI_*=… lines, or {"code","detail"} JSON
  rbvalidate <file>                   -> KI_*=… lines, or {"code","detail"} JSON
  pkgcheck  <task> <tree> <workdir>   -> KI_XUI_TARBALL/KI_XUI_TAG/KI_SITE_DIR/KI_SITE_ID lines, or error JSON
  portcheck <task> <ss-file> <regdir> -> "" (all free) or E_PORT_BUSY detail JSON
  ports     <task>                    -> registry document {"owner","ports"}
  xraytpl   <x-ui.db> <default.json>  -> xray template: API on 127.0.0.1:62789, no metrics
  result    <task|-> <status> <code> <detail-file|-> <changed> <replayed> <extra-file|->
                                      -> the K9.1 result line (exits/access read from x-ui)
  state     <state.json>              -> S_*=… lines of the key-install state file
  present   <config.json>             -> E_PRODUCT_PRESENT detail JSON
  clients   <task> <transport> <clients-out> <map-out> -> 3X-UI clients named after users[]
  xuilogin  <x-ui.db>                 stdin: login, password[, webBasePath] -> panel login in x-ui.db
  cfgset    <config.json> <key>       stdin: value -> one string value in config.json
  wleft     <pkgs-before> <pkgs-now>  -> W_LEFT list ["pkg:<name>", …]
Secrets (panel login, Reality private key) come on stdin, never as arguments:
a command line is readable by every user of the node through `ps` (K0 п. 8).
"""
import ctypes, ctypes.util, hashlib, hmac, json, os, re, sqlite3, stat, sys
from urllib.parse import quote

CONTRACT = 1
SUPPORTED = [1]
PRODUCT = "govless"
MAX_TASK = 65536
MAX_DEPTH = 6             # nesting of objects/arrays (K0 п. 6)
API_PORT = 62789          # 3X-UI's xray API inbound on 127.0.0.1 (K0 п. 3)

RE_IID = re.compile(r"^[0-9a-f]{16}$")
RE_VERSION = re.compile(r"^[0-9]{1,4}(\.[0-9]{1,4}){1,3}$")
RE_DOMAIN = re.compile(r"^([a-z0-9](-*[a-z0-9])*)(\.([a-z0-9](-*[a-z0-9])*))+$")
RE_TPL = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
RE_USER = re.compile(r"^[A-Za-z0-9_-]{1,32}$")
RE_PKGDIR = re.compile(r"^/[A-Za-z0-9._/-]{0,4095}$")
RE_HOLDER = re.compile(r"^[A-Za-z0-9._-]{1,32}$")
RE_SAFE = re.compile(r"^[A-Za-z0-9._-]{1,32}$")
FPS = ("chrome", "firefox", "safari", "ios", "android", "edge", "random", "randomized")


class Refuse(Exception):
    def __init__(self, code, detail):
        Exception.__init__(self, code)
        self.code, self.detail = code, detail


# ── strict JSON ──────────────────────────────────────────────────────────
def _nodup(pairs):
    d = {}
    for k, v in pairs:
        if k in d:
            raise ValueError("duplicate key")
        d[k] = v
    return d


def _nofloat(_s):
    raise ValueError("fractional number")


def _noconst(_s):
    raise ValueError("NaN/Infinity")


def _depth(o, n=1):
    if not isinstance(o, (dict, list)):
        return
    if n > MAX_DEPTH:
        raise ValueError("too deep")
    for v in (o.values() if isinstance(o, dict) else o):
        _depth(v, n + 1)


def load_strict(path, limit=MAX_TASK):
    """Task JSON → dict, or Refuse(E_KEY_FORMAT payload)."""
    try:
        with open(path, "rb") as f:
            raw = f.read(limit + 1)
        if len(raw) > limit:
            raise ValueError("too long")
        raw = raw.strip(b" \t\r\n")
        if not raw or any(c < 0x20 or c > 0x7E for c in raw):
            raise ValueError("bytes")
        obj = json.loads(raw.decode("ascii"), object_pairs_hook=_nodup,
                         parse_float=_nofloat, parse_constant=_noconst)
        _depth(obj)
    except Exception:
        raise Refuse("E_KEY_FORMAT", {"reason": "payload"})
    if not isinstance(obj, dict):
        raise Refuse("E_KEY_FORMAT", {"reason": "payload"})
    return obj


def is_int(v):
    return isinstance(v, int) and not isinstance(v, bool)


# ── addresses (K3.2) ────────────────────────────────────────────────────
def ok_addr4(s):
    if not isinstance(s, str) or not re.match(r"^[0-9]{1,3}(\.[0-9]{1,3}){3}$", s):
        return False
    parts = s.split(".")
    if any(len(p) > 1 and p[0] == "0" for p in parts):
        return False
    o = [int(p) for p in parts]
    if any(x > 255 for x in o):
        return False
    a, b = o[0], o[1]
    if a in (0, 10, 127) or a >= 224:
        return False
    if a == 100 and 64 <= b <= 127:
        return False
    if (a, b) == (169, 254) or (a == 172 and 16 <= b <= 31) or (a, b) == (192, 168):
        return False
    return True


def ok_addr6(s):
    import ipaddress
    if not isinstance(s, str) or not re.match(r"^[0-9a-f:]{2,39}$", s):
        return False
    try:
        a = ipaddress.IPv6Address(s)
    except Exception:
        return False
    if a.compressed != s:                       # RFC 5952 form only
        return False
    return (int(a) >> 125) == 1                 # 2000::/3


# ── task schema (K8 + K3.4 + K3.4b) ─────────────────────────────────────
def _enum(*vals):
    return lambda v: isinstance(v, str) and v in vals


def _re(rx):
    return lambda v: isinstance(v, str) and bool(rx.match(v))


def _int(lo, hi):
    return lambda v: is_int(v) and lo <= v <= hi


def _domain(v):
    return isinstance(v, str) and len(v) <= 253 and bool(RE_DOMAIN.match(v))


def _pkgdir(v):
    return (isinstance(v, str) and bool(RE_PKGDIR.match(v))
            and ".." not in v.split("/") and "//" not in v)


S_TERMS = {"accepted": lambda v: isinstance(v, bool), "at": _int(0, 2 ** 53)}
S_SITE = {"template": lambda v: v == "random" or _re(RE_TPL)(v)}
S_USER = {"name": _re(RE_USER), "family": lambda v: is_int(v) and v in (4, 6)}
S_PRODUCT = {
    "id": _enum("goamnezia", "govless"),
    "ref": _enum("main", "dev", "test"),
    "version": _re(RE_VERSION),
    "mode": _enum("pro", "lite"),
    "domain": ("nullable", _domain),
    "site": ("nullable", S_SITE),
    "terms": S_TERMS,
    "users": ("array", 0, 10, S_USER),
    "sni": ("nullable", lambda v: v == "auto" or _domain(v)),
    "transport": _enum("tcp", "xhttp", "grpc"),
    "fp": _enum(*FPS),
    "panel_port": _int(1024, 65535),
    "sub_port": _int(1024, 65535),
}
S_NODE = {"addr4": ok_addr4, "addr6": ("nullable", ok_addr6)}
S_TASK = {
    "contract": lambda v: is_int(v),
    "iid": _re(RE_IID),
    "lang": _enum("ru", "en"),
    "node": S_NODE,
    "pkg_dir": _pkgdir,
    "product": S_PRODUCT,
}


def _unpack(spec):
    """→ (nullable, kind, payload) where kind is 'obj', 'arr' or 'leaf'."""
    nullable = False
    if isinstance(spec, tuple) and spec[0] == "nullable":
        nullable, spec = True, spec[1]
    if isinstance(spec, dict):
        return nullable, "obj", spec
    if isinstance(spec, tuple) and spec[0] == "array":
        return nullable, "arr", spec
    return nullable, "leaf", spec


def _walk(value, spec, path, mode):
    """K4 п. 7–9: one pass per mode, fields by ascending name, depth first."""
    nullable, kind, sp = _unpack(spec)
    if value is None and nullable:
        return
    if kind == "obj":
        if not isinstance(value, dict):
            if mode == "value":
                raise Refuse("E_KEY_FIELD_VALUE", {"path": path})
            return
        names = sorted(set(value) | (set(sp) if mode == "missing" else set()))
        for k in names:
            sub = "%s.%s" % (path, k) if path else k
            if k not in sp:
                if mode == "unknown":
                    raise Refuse("E_KEY_FIELD_UNKNOWN", {"path": sub})
                continue
            if k not in value:
                if mode == "missing":
                    raise Refuse("E_KEY_FIELD_MISSING", {"path": sub})
                continue
            _walk(value[k], sp[k], sub, mode)
    elif kind == "arr":
        _, lo, hi, item = sp
        if not isinstance(value, list):
            if mode == "value":
                raise Refuse("E_KEY_FIELD_VALUE", {"path": path})
            return
        if mode == "value" and not (lo <= len(value) <= hi):
            raise Refuse("E_KEY_FIELD_VALUE", {"path": path})
        for i, v in enumerate(value):
            _walk(v, item, "%s[%d]" % (path, i), mode)
    else:
        if mode == "value" and not sp(value):
            raise Refuse("E_KEY_FIELD_VALUE", {"path": path})


def check_contract(task, id_path):
    """K4 last paragraph + K0 п. 6: contract first, then «not our product»."""
    c = task.get("contract")
    if not is_int(c) or c not in SUPPORTED:
        raise Refuse("E_CONTRACT_VERSION",
                     {"got": c if (is_int(c) or isinstance(c, str)) else None, "supported": SUPPORTED})
    holder = task.get("product") if id_path == "product.id" else task
    if isinstance(holder, dict) and "id" in holder and holder["id"] != PRODUCT:
        raise Refuse("E_KEY_FIELD_VALUE", {"path": id_path})


def check_task(task):
    """K4, last paragraph: contract, own id, then п. 7–11 over the task (paths from its root)."""
    check_contract(task, "product.id")
    for mode in ("unknown", "missing", "value"):
        _walk(task, S_TASK, "", mode)
    p, node = task["product"], task["node"]
    pro = p["mode"] == "pro"
    rules = [
        ("mode_domain", (p["domain"] is not None) == pro),
        ("mode_site", (p["site"] is not None) == pro),
        ("mode_sni", (p["sni"] is not None) == (p["mode"] == "lite")),
        ("pro_transport", (not pro) or p["transport"] == "tcp"),
        ("user_dup", len({u["name"] for u in p["users"]}) == len(p["users"])),
        ("family_addr", all(u["family"] == 4 or node["addr6"] is not None for u in p["users"])),
        ("port_clash", p["panel_port"] != p["sub_port"]
         and not ({p["panel_port"], p["sub_port"]} & {443, 80, API_PORT})),
    ]
    for rule, ok in rules:
        if not ok:
            raise Refuse("E_KEY_COMBINATION", {"rule": rule})
    if p["terms"]["accepted"] is not True:
        raise Refuse("E_TERMS_REQUIRED", {"product": PRODUCT})


def canon(o):
    return json.dumps(o, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def task_sha(task):
    """K14.1 / K0 п. 6: SHA-256 of the canonical task without pkg_dir."""
    return hashlib.sha256(canon({k: v for k, v in task.items() if k != "pkg_dir"}).encode()).hexdigest()


def emit_env(pairs):
    for k, v in pairs:
        v = "" if v is None else str(v)
        # Every value is regex-checked above; this is the last line of defence.
        # The set must cover every field regex used by the callers — ',' and '+'
        # come from pkgs_before (state file), ':' from IPv6, '/' from paths.
        if not re.match(r"^[A-Za-z0-9._:/@,+-]*$", v):
            raise Refuse("E_INTERNAL", {})
        print("%s=%s" % (k, v))


def cmd_validate(path):
    task = load_strict(path)
    check_task(task)
    p, node = task["product"], task["node"]
    emit_env([
        ("KI_IID", task["iid"]), ("KI_LANG", task["lang"]),
        ("KI_ADDR4", node["addr4"]), ("KI_ADDR6", node["addr6"]),
        ("KI_PKG_DIR", task["pkg_dir"]),
        ("KI_REF", p["ref"]), ("KI_VERSION", p["version"]), ("KI_MODE", p["mode"]),
        ("KI_DOMAIN", p["domain"]), ("KI_SITE", (p["site"] or {}).get("template")),
        ("KI_SNI", p["sni"]), ("KI_TRANSPORT", p["transport"]), ("KI_FP", p["fp"]),
        ("KI_PANEL_PORT", p["panel_port"]), ("KI_SUB_PORT", p["sub_port"]),
        ("KI_TERMS_AT", p["terms"]["at"]), ("KI_USERS_N", len(p["users"])),
        ("KI_TASK_SHA", task_sha(task)),
    ])


def cmd_rbvalidate(path):
    """key-rollback stdin: {"contract":1,"iid":"…","id":"govless"} (K7.2)."""
    task = load_strict(path)
    check_contract(task, "id")
    spec = {"contract": lambda v: is_int(v), "iid": _re(RE_IID), "id": _enum("goamnezia", "govless")}
    for mode in ("unknown", "missing", "value"):
        _walk(task, spec, "", mode)
    emit_env([("KI_IID", task["iid"])])


# ── package dependencies (K5.1, K5.3, K0 п. 1) ──────────────────────────
def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _regular(path):
    try:
        return stat.S_ISREG(os.lstat(path).st_mode)
    except OSError:
        return False


def copy_site(src, dst):
    """Plain files and directories only: links, devices and fifos are dropped."""
    total = 0
    os.makedirs(dst, mode=0o755, exist_ok=True)
    for root, dirs, files in os.walk(src, followlinks=False):
        rel = os.path.relpath(root, src)
        out = dst if rel == "." else os.path.join(dst, rel)
        for d in list(dirs):
            if os.path.islink(os.path.join(root, d)):
                dirs.remove(d)
                continue
            os.makedirs(os.path.join(out, d), mode=0o755, exist_ok=True)
        for fn in files:
            sp = os.path.join(root, fn)
            if not _regular(sp) or (rel == "." and fn == ".template-id"):
                continue
            total += os.lstat(sp).st_size
            if total > 200 * 1024 * 1024:
                raise Refuse("E_PKG_CHECKSUM", {"name": "site-template"})
            with open(sp, "rb") as fi, open(os.path.join(out, fn), "wb") as fo:
                while True:
                    b = fi.read(1 << 20)
                    if not b:
                        break
                    fo.write(b)


def template_id(site):
    """K0 п. 5, п. 10: `.template-id` is a regular file holding one line — the
    template id by K3.4 (a final newline is allowed). Anything else -> None."""
    fn = os.path.join(site, ".template-id")
    if not _regular(fn):
        return None
    try:
        fd = os.open(fn, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
        with os.fdopen(fd, "rb") as f:
            raw = f.read(129)
        text = raw.decode("ascii")
    except (OSError, UnicodeDecodeError):
        return None
    if text.endswith("\n"):
        text = text[:-1]
    return text if RE_TPL.fullmatch(text) else None


def cmd_pkgcheck(path, tree, workdir):
    task = load_strict(path)
    p, pkg = task["product"], task["pkg_dir"]
    arch = os.environ.get("KI_ARCH", "amd64")
    with open(os.path.join(tree, "gopack.json")) as f:
        gopack = json.load(f)
    dep = next((d for d in gopack.get("deps", []) if d.get("name") == "govless-xui"), None)
    if not dep:
        raise Refuse("E_INTERNAL", {})
    want = (dep.get("sha256") or {}).get(arch)
    if not want:
        # No 3X-UI archive for this architecture in gopack.json (K0 п. 7: E_UNSUPPORTED.what
        # is only contract / mode:… / feature:… — an architecture is E_ARCH_UNSUPPORTED).
        raise Refuse("E_ARCH_UNSUPPORTED", {"arch": arch if RE_SAFE.match(arch) else "unknown"})
    asset = dep["asset"].replace("{arch}", arch)
    tarball = os.path.join(pkg, "govless-xui", asset)
    if not _regular(tarball):
        raise Refuse("E_PKG_MISSING", {"name": "govless-xui"})
    if sha256_file(tarball) != want:
        raise Refuse("E_PKG_CHECKSUM", {"name": "govless-xui"})
    out = [("KI_XUI_TARBALL", tarball), ("KI_XUI_TAG", dep["tag"])]
    if p.get("site") is not None:
        site = os.path.join(pkg, "site-template")
        if os.path.islink(site) or not os.path.isdir(site) or not _regular(os.path.join(site, "index.html")):
            raise Refuse("E_PKG_MISSING", {"name": "site-template"})
        # K0 п. 10: the id the node put next to the site is the one ordered
        # (any id for "random"); otherwise the component is not what was asked for.
        tid, want = template_id(site), p["site"]["template"]
        if tid is None or (want != "random" and tid != want):
            raise Refuse("E_PKG_MISSING", {"name": "site-template"})
        dst = os.path.join(workdir, "site-template")
        copy_site(site, dst)
        out.append(("KI_SITE_DIR", dst))
        out.append(("KI_SITE_ID", tid))
    emit_env(out)


# ── ports (K11.1, K11.2) ────────────────────────────────────────────────
# Intentional K11.1 vs interactive Lite contract (B1-06, documented in NEIGHBOURS.md):
# Interactive Lite (govless.sh v1.5.3+) tears down nginx on TCP/80 via teardown_lite_nginx
# so TCP/80 stays free except during transient acme.sh standalone IP-cert renewal.
# Key-install Lite MUST keep TCP/80 (`role="site"`, `note="nginx"`, setup_lite_nginx)
# because goInstaller (go-installer.sh:21677) and goKaskad pro exit-node contract v1 K11.1
# explicitly mandate ("tcp", 80, "public") in both pro and lite key-install modes.
def port_list(task):
    p = task["product"]
    pro = p["mode"] == "pro"
    return [
        {"proto": "tcp", "port": 443, "bind": "public", "role": "vless", "note": "xray"},
        {"proto": "tcp", "port": 80, "bind": "public", "role": "acme" if pro else "site", "note": "nginx"},
        {"proto": "tcp", "port": p["panel_port"], "bind": "public", "role": "panel", "note": "x-ui"},
        {"proto": "tcp", "port": p["sub_port"], "bind": "public", "role": "sub", "note": "x-ui"},
        {"proto": "tcp", "port": API_PORT, "bind": "loopback", "role": "api", "note": "xray"},
    ]


def _ss_listeners(ss_file):
    """`ss -Hltnp` lines → [(port, holder)]."""
    out = []
    try:
        lines = open(ss_file, encoding="utf-8", errors="replace").read().splitlines()
    except OSError:
        return out
    for ln in lines:
        cols = ln.split()
        if len(cols) < 4 or cols[0] != "LISTEN":
            continue
        local = cols[3]
        m = re.search(r":(\d{1,5})$", local)
        if not m:
            continue
        h = re.search(r'users:\(\("([^"]*)"', ln)
        holder = h.group(1) if h else "unknown"
        out.append((int(m.group(1)), holder if RE_HOLDER.match(holder) else "unknown"))
    return out


def _registry(regdir):
    taken = {}
    try:
        names = sorted(os.listdir(regdir))
    except OSError:
        return taken
    for fn in names:
        if not fn.endswith(".json") or fn == PRODUCT + ".json":
            continue
        try:
            with open(os.path.join(regdir, fn)) as f:
                doc = json.load(f)
            owner = doc.get("owner")
            owner = owner if isinstance(owner, str) and RE_HOLDER.match(owner) else "unknown"
            for e in doc.get("ports", []):
                if is_int(e.get("port")) and e.get("proto") in ("tcp", "udp"):
                    taken.setdefault((e["proto"], e["port"]), owner)
        except Exception:
            continue
    return taken


def cmd_portcheck(path, ss_file, regdir, extra_443=""):
    task = load_strict(path)
    listeners = _ss_listeners(ss_file)
    reg = _registry(regdir)
    for e in port_list(task):
        busy = [h for (port, h) in listeners if port == e["port"]]
        holder = busy[0] if busy else None
        if holder is None and e["port"] == 443 and extra_443:
            holder = extra_443 if RE_HOLDER.match(extra_443) else "unknown"
        if holder is None and (e["proto"], e["port"]) in reg:
            holder = reg[(e["proto"], e["port"])]          # K0 п. 6: owner from the registry
        if holder is not None:
            print(json.dumps({"product": PRODUCT, "proto": e["proto"], "port": e["port"], "holder": holder},
                             separators=(",", ":")))
            return


def _unwrap_template(raw):
    """3X-UI may store the template wrapped as {"xraySetting": …} (its UnwrapXrayTemplateConfig)."""
    for _ in range(8):
        top = json.loads(raw) if isinstance(raw, str) else raw
        if not isinstance(top, dict) or "xraySetting" not in top or any(
                k in top for k in ("inbounds", "outbounds", "routing", "api", "dns", "log", "policy", "stats")):
            return top
        raw = top["xraySetting"]
    return top


def cmd_xraytpl(db, default_file):
    """K0 п. 3 + stand finding Н-3: in the xray template of 3X-UI the API inbound is
    127.0.0.1:62789 and there is no `metrics` block (it listens on 127.0.0.1:11111,
    a port the contract does not declare; 3X-UI only loses its xray metrics graphs).
    The stored template is edited; with none stored, 3X-UI's own default
    (GET /panel/api/xray/getDefaultJsonConfig, saved in default_file) is edited and stored."""
    con = sqlite3.connect(db, timeout=10)
    try:
        con.execute("PRAGMA busy_timeout = 5000")
        rows = con.execute("SELECT value FROM settings WHERE key='xrayTemplateConfig'").fetchall()
        stored = bool(rows and (rows[-1][0] or "").strip())
        if stored:
            tpl = _unwrap_template(rows[-1][0])
        else:
            if not default_file or not os.path.isfile(default_file):
                raise RuntimeError("no default xray template")
            with open(default_file) as f:
                resp = json.load(f)
            tpl = resp.get("obj") if isinstance(resp, dict) and resp.get("success") else None
            if isinstance(tpl, str):
                tpl = json.loads(tpl)
        if not isinstance(tpl, dict):
            raise RuntimeError("no xray template")
        api = [i for i in tpl.get("inbounds", []) if isinstance(i, dict) and i.get("tag") == "api"]
        if len(api) != 1:
            raise RuntimeError("no api inbound")
        changed = not stored or "metrics" in tpl
        if api[0].get("port") != API_PORT or api[0].get("listen") != "127.0.0.1":
            api[0]["port"], api[0]["listen"] = API_PORT, "127.0.0.1"
            changed = True
        tpl.pop("metrics", None)
        if not changed:
            print("ok")
            return
        con.execute("BEGIN IMMEDIATE")
        con.execute("DELETE FROM settings WHERE key='xrayTemplateConfig'")
        con.execute("INSERT INTO settings(key, value) VALUES ('xrayTemplateConfig', ?)",
                    (json.dumps(tpl, indent=2),))
        con.commit()
        print("stored")
    finally:
        con.close()


def cmd_ports(path):
    task = load_strict(path)
    print(json.dumps({"owner": PRODUCT, "ports": port_list(task)}, separators=(",", ":")))


# ── exits and access (K9.1) ─────────────────────────────────────────────
def _read_kv(path):
    d = {}
    try:
        for ln in open(path, encoding="utf-8", errors="replace"):
            ln = ln.rstrip("\r\n")
            if not ln or ln.startswith("#") or "=" not in ln:
                continue
            k, v = ln.split("=", 1)
            d[k] = v
    except OSError:
        pass
    return d


def _vless_inbound_full(db):
    """goVLESS's inbound: enabled VLESS (prefer :443, govless-* first, then any govless-*, else latest) -> (id, port, settings, stream)."""
    con = sqlite3.connect("file:%s?mode=ro" % db, uri=True, timeout=10)
    try:
        cols = {r[1] for r in con.execute("PRAGMA table_info(inbounds)").fetchall()}
        if "enable" in cols:
            rows = con.execute(
                "SELECT id, port, remark, settings, stream_settings FROM inbounds "
                "WHERE protocol='vless' AND enable=1 ORDER BY id DESC"
            ).fetchall()
        else:
            rows = con.execute(
                "SELECT id, port, remark, settings, stream_settings FROM inbounds "
                "WHERE protocol='vless' ORDER BY id DESC"
            ).fetchall()
    finally:
        con.close()
    p443 = [r for r in rows if int(r[1] or 443) == 443]
    if p443:
        cand = [r for r in p443 if (r[2] or "").startswith("govless-")] or p443
    elif rows:
        cand = [r for r in rows if (r[2] or "").startswith("govless-")] or rows
    else:
        cand = []
    if not cand:
        raise RuntimeError("no active vless inbound")
    ib, port, _remark, settings, stream = cand[0]
    return ib, int(port or 443), json.loads(settings or "{}"), json.loads(stream or "{}")


def _vless_inbound(db):
    """goVLESS's inbound -> (id, settings, stream)."""
    ib, _port, settings, stream = _vless_inbound_full(db)
    return ib, settings, stream


def _vless_exit(name, family, host, cid, stream, config, fp_def, domain_def, port=443, cli_flow=None):
    """One exit (K9.1 exits[]) of a client of the inbound."""
    port = int(port or 443)
    hp = host if family == 4 else "[%s]" % host
    net = stream.get("network", "tcp") or "tcp"
    sec = stream.get("security")
    if sec == "reality":
        rs = stream.get("realitySettings") or {}
        rset = rs.get("settings") or {}
        sn_list = [s.strip() for s in (rs.get("serverNames") or []) if isinstance(s, str) and s.strip()]
        sni = (rset.get("serverName") or (sn_list[0] if sn_list else "")
               or config.get("mask_domain") or (rs.get("dest", "").rsplit(":", 1)[0]) or "")
        fp = str(rset.get("fingerprint") or "").strip() or str(config.get("fingerprint") or "").strip() or str(fp_def or "").strip() or "safari"
        sid = (rs.get("shortIds") or [""])[0] or ""
        pbk = rset.get("publicKey") or rs.get("publicKey", "") or ""
        spx = rset.get("spiderX") or "/"
        q = "encryption=none&type=%s&security=reality&pbk=%s&fp=%s&sni=%s&sid=%s&spx=%s" % (
            quote(str(net), safe=""), quote(str(pbk), safe=""), quote(str(fp), safe=""),
            quote(str(sni), safe=""), quote(str(sid), safe=""), quote(str(spx), safe=""))
        if net == "tcp":
            fl = "xtls-rprx-vision" if cli_flow is None else str(cli_flow or "")
            if fl:
                q += "&flow=%s" % quote(fl, safe="")
        elif net == "grpc":
            gs = stream.get("grpcSettings") or {}
            sn = quote(str(gs.get("serviceName") or ""), safe="")
            gmode = "multi" if gs.get("multiMode") else "gun"
            q += "&serviceName=%s&mode=%s" % (sn, gmode)
            if gs.get("authority"):
                q += "&authority=%s" % quote(str(gs["authority"]), safe="")
        elif net == "xhttp":
            xs = stream.get("xhttpSettings") or {}
            xp = quote(str(xs.get("path") or "/"), safe="")
            xm = quote(str(xs.get("mode") or "auto"), safe="")
            q += "&path=%s&mode=%s" % (xp, xm)
            if xs.get("host"):
                q += "&host=%s" % quote(str(xs["host"]), safe="")
        elif net == "ws":
            ws = stream.get("wsSettings") or {}
            wp = quote(str(ws.get("path") or "/"), safe="")
            wh = ws.get("host") or (ws.get("headers") or {}).get("Host") or ""
            q += "&path=%s" % wp
            if wh:
                q += "&host=%s" % quote(str(wh), safe="")
    elif sec == "tls":
        ts = stream.get("tlsSettings") or {}
        sni = ts.get("serverName") or domain_def or config.get("domain") or ""
        fp = str((ts.get("settings") or {}).get("fingerprint") or "").strip() or str(config.get("fingerprint") or "").strip() or str(fp_def or "").strip() or "safari"
        q = "encryption=none&type=%s&security=tls&sni=%s&fp=%s" % (
            quote(str(net), safe=""), quote(str(sni), safe=""), quote(str(fp), safe=""))
        alpn_list = [str(a) for a in (ts.get("alpn") or []) if a]
        if "alpn" in ts:
            alpn_q = quote(",".join(alpn_list), safe="") if alpn_list else ""
        else:
            alpn_q = {"tcp": "http%2F1.1", "xhttp": "h2%2Chttp%2F1.1", "grpc": "h2", "ws": "http%2F1.1"}.get(net, "")
        if alpn_q:
            q += "&alpn=%s" % alpn_q
        if net == "tcp":
            if cli_flow is None:
                fl = "xtls-rprx-vision" if str(ts.get("maxVersion") or "1.3") != "1.2" else ""
            else:
                fl = str(cli_flow or "")
            if fl:
                q += "&flow=%s" % quote(fl, safe="")
        elif net == "xhttp":
            xs = stream.get("xhttpSettings") or {}
            xp = quote(str(xs.get("path") or "/"), safe="")
            xm = quote(str(xs.get("mode") or "auto"), safe="")
            q += "&path=%s&mode=%s" % (xp, xm)
            if xs.get("host"):
                q += "&host=%s" % quote(str(xs["host"]), safe="")
        elif net == "grpc":
            gs = stream.get("grpcSettings") or {}
            sn = quote(str(gs.get("serviceName") or ""), safe="")
            gmode = "multi" if gs.get("multiMode") else "gun"
            q += "&serviceName=%s&mode=%s" % (sn, gmode)
            if gs.get("authority"):
                q += "&authority=%s" % quote(str(gs["authority"]), safe="")
        elif net == "ws":
            ws = stream.get("wsSettings") or {}
            wp = quote(str(ws.get("path") or "/"), safe="")
            wh = ws.get("host") or (ws.get("headers") or {}).get("Host") or ""
            q += "&path=%s" % wp
            if wh:
                q += "&host=%s" % quote(str(wh), safe="")
    else:
        raise RuntimeError("unknown security")
    return {"name": name, "kind": "vless", "profile": None, "line": None,
            "family": family, "host": host, "port": port, "transport": "tcp",
            "format": "uri",
            "key": "vless://%s@%s:%d?%s#%s" % (cid, hp, port, q, quote(str(name), safe=""))}


def build_exits(task, db, config, replay=False):
    p, node = task["product"], task["node"]
    if not p["users"]:
        return []
    _ib, port, settings, stream = _vless_inbound_full(db)
    by_name = {c.get("email"): c for c in settings.get("clients", [])}
    exits = []
    for u in p["users"]:
        c = by_name.get(u["name"])
        if not c or not c.get("id"):
            if replay:
                continue
            raise RuntimeError("client missing")
        host = node["addr4"] if u["family"] == 4 else node["addr6"]
        cli_flow = c["flow"] if "flow" in c else None
        exits.append(_vless_exit(
            u["name"], u["family"], host, c["id"], stream, config,
            p["fp"], p["domain"] or config.get("domain") or "",
            port=port, cli_flow=cli_flow,
        ))
    return exits


def build_access(creds_file, db=None):
    """The panel login from the credentials file. With db (a replay, K0 п. 10):
    only if it still opens the panel, else [] — a replay never sets a new one."""
    c = _read_kv(creds_file)
    if not c.get("URL") or not c.get("USERNAME") or not c.get("PASSWORD"):
        if db:
            return []
        raise RuntimeError("no panel credentials")
    if db and not panel_login_ok(db, c["USERNAME"], c["PASSWORD"]):
        return []
    return [{"kind": "panel", "url": c["URL"], "login": c["USERNAME"], "password": c["PASSWORD"]}]


MESSAGES = {
    "OK": ("goVLESS pro установлен.", "goVLESS pro is installed."),
    "OK_REPLAY": ("goVLESS pro уже установлен этим ключом — отдан прежний итог.",
                  "goVLESS pro is already installed with this key; the earlier result is returned."),
    "OK_ROLLBACK": ("goVLESS pro снят с ноды.", "goVLESS pro has been removed from the node."),
    "OK_NOTHING": ("Откатывать нечего: goVLESS pro этим ключом не ставился.",
                   "Nothing to roll back: goVLESS pro was not installed with this key."),
    "E_USAGE": ("Неверный вызов.", "Invalid invocation."),
    "E_KEY_FORMAT": ("Задание — не JSON-объект нужного вида.", "The task is not a valid JSON object."),
    "E_KEY_FIELD_UNKNOWN": ("В задании неизвестное поле.", "The task has an unknown field."),
    "E_KEY_FIELD_MISSING": ("В задании нет обязательного поля.", "The task lacks a required field."),
    "E_KEY_FIELD_VALUE": ("Недопустимое значение поля задания.", "A task field has an invalid value."),
    "E_KEY_COMBINATION": ("Поля задания не сочетаются.", "Task fields do not fit together."),
    "E_TERMS_REQUIRED": ("Условия использования goVLESS pro не приняты.", "goVLESS pro terms of use were not accepted."),
    "E_CONTRACT_VERSION": ("goVLESS pro не знает эту версию задания.", "goVLESS pro does not support this task version."),
    "E_IID_CONFLICT": ("goVLESS pro на этой ноде поставлен другой установкой — не трогаем.",
                       "goVLESS pro on this node belongs to another installation; left untouched."),
    "E_NOT_ROOT": ("Нужен root.", "Root is required."),
    "E_PKG_MISSING": ("В пакете нет нужного компонента.", "A required package component is missing."),
    "E_PKG_CHECKSUM": ("Сумма компонента пакета не сошлась.", "A package component checksum does not match."),
    "E_UNSUPPORTED": ("Эта версия goVLESS pro так не умеет.", "This goVLESS pro version cannot do that."),
    "E_ARCH_UNSUPPORTED": ("Архитектура сервера не поддерживается.", "The server architecture is not supported."),
    "E_PRODUCT_PRESENT": ("goVLESS pro уже стоит на ноде — не трогаем.", "goVLESS pro is already on the node; left untouched."),
    "E_PORT_BUSY": ("Нужный порт занят другой программой.", "A required port is taken by another program."),
    "E_ROLLBACK_PENDING": ("Сначала завершите откат прошлой установки.",
                           "Finish rolling back the previous installation first."),
    "E_BUSY": ("Идёт другая установка goVLESS pro.", "Another goVLESS pro installation is running."),
    "E_INSTALL_FAILED": ("goVLESS pro не встал.", "goVLESS pro failed to install."),
    "E_ROLLBACK_FAILED": ("Откат не довёл ноду до исходного состояния.",
                          "Rollback did not return the node to its original state."),
    "E_INTERNAL": ("Внутренняя ошибка goVLESS pro.", "goVLESS pro internal error."),
    "OK_UADD": ("Выходы готовы.", "The exits are ready."),
    "OK_UDEL": ("Выходы удалены.", "The exits are removed."),
    "E_NOT_ALLOWED": ("Это имя не из Kaskad — не трогаем.", "Not a Kaskad name; left untouched."),
    "E_PRODUCT_MISSING": ("goVLESS pro на ноде не установлен.", "goVLESS pro is not installed on the node."),
    "E_UFAILED": ("goVLESS pro не смог изменить выходы.", "goVLESS pro could not change the exits."),
}


def message(code, lang, detail):
    ru, en = MESSAGES.get(code, MESSAGES["E_INTERNAL"])
    s = ru if lang == "ru" else en
    if code == "E_PORT_BUSY" and detail:
        s += " %s %s: %s" % (detail.get("proto", "").upper(), detail.get("port", ""), detail.get("holder", ""))
    elif code in ("E_KEY_FIELD_UNKNOWN", "E_KEY_FIELD_MISSING", "E_KEY_FIELD_VALUE") and detail:
        s += " %s" % detail.get("path", "")
    elif code == "E_KEY_COMBINATION" and detail:
        s += " %s" % detail.get("rule", "")
    elif code == "E_INSTALL_FAILED" and detail:
        s += " (%s)" % detail.get("step", "")
    return s


def _raw_task(path):
    """Best effort for refusals: the task may be broken, never crash on it."""
    try:
        t = load_strict(path)
    except Exception:
        return {}
    return t


def _load_file(path, key=None):
    if not path or path == "-":
        return {}
    with open(path) as f:
        d = json.load(f)
    return d.get(key, {}) if key else d


def cmd_result(path, status, code, detail_file, changed, replayed, extra_file):
    detail = _load_file(detail_file, "detail")
    state = _load_file(extra_file)
    task = _raw_task(path) if path != "-" else {}
    p = task.get("product") if isinstance(task.get("product"), dict) else {}
    lang = task.get("lang") if task.get("lang") in ("ru", "en") else state.get("lang", "en")
    iid = task.get("iid") if isinstance(task.get("iid"), str) and RE_IID.match(task["iid"]) else state.get("iid")
    msg_code = state.get("msg") or code
    res = {
        "contract": CONTRACT, "iid": iid, "id": PRODUCT, "status": status, "code": code,
        "message": message(msg_code, lang, detail), "detail": detail,
        "changed": changed == "1", "replayed": replayed == "1",
        "version": p.get("version") if isinstance(p.get("version"), str) else None,
        "ref": p.get("ref") if isinstance(p.get("ref"), str) else None,
        "mode": p.get("mode") if isinstance(p.get("mode"), str) else None,
        "domain": p.get("domain") if isinstance(p.get("domain"), str) else None,
        "ports": [], "exits": [], "access": [], "warnings": state.get("warnings", []),
    }
    for k in ("version", "ref", "mode", "domain"):
        if k in state:
            res[k] = state[k]
    if status == "ok" and state.get("with_exits"):
        replay = replayed == "1"
        cfg = {}
        try:
            with open(state["config"]) as f:
                cfg = json.load(f)
        except Exception:
            pass
        ports = port_list(task)
        if replay:
            live_mode = cfg.get("mode")
            if live_mode in ("lite", "pro"):
                res["mode"] = live_mode
                res["domain"] = (cfg.get("domain") or res["domain"]) if live_mode == "pro" else None
                for pe in ports:
                    if pe["port"] == 80 and pe["note"] == "nginx":
                        pe["role"] = "acme" if live_mode == "pro" else "site"
            try:
                con = sqlite3.connect("file:%s?mode=ro" % state["db"], uri=True, timeout=5)
                try:
                    tbls = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
                    if "settings" in tbls:
                        is_full = "inbounds" in tbls and "users" in tbls
                        smap = {
                            str(k): ("" if v is None else str(v).strip())
                            for k, v in con.execute(
                                "SELECT key, value FROM settings WHERE key IN "
                                "('webPort','webListen','subEnable','subPort','subListen')"
                            ).fetchall()
                        }
                        wp = smap.get("webPort", "") or ("2053" if is_full else "")
                        wl = smap.get("webListen", "").lower()
                        wl_bind = "loopback" if wl in ("127.0.0.1", "::1", "[::1]", "localhost") else "public"
                        se = smap.get("subEnable", "").lower()
                        sp = smap.get("subPort", "")
                        sl = smap.get("subListen", "").lower()
                        sl_bind = "loopback" if sl in ("127.0.0.1", "::1", "[::1]", "localhost") else "public"
                        sub_disabled = se in ("false", "0", "no", "off")
                        new_ports = []
                        for pe in ports:
                            if pe["role"] == "panel":
                                if wp.isdigit() and 1 <= int(wp) <= 65535:
                                    pe["port"] = int(wp)
                                pe["bind"] = wl_bind
                                new_ports.append(pe)
                            elif pe["role"] == "sub":
                                if sub_disabled:
                                    continue
                                if sp.isdigit() and 1 <= int(sp) <= 65535:
                                    pe["port"] = int(sp)
                                pe["bind"] = sl_bind
                                new_ports.append(pe)
                            else:
                                new_ports.append(pe)
                        ports = new_ports
                finally:
                    con.close()
            except Exception:
                pass
            try:
                _ib, live_port, _st, _ss = _vless_inbound_full(state["db"])
                for pe in ports:
                    if pe["role"] == "vless":
                        pe["port"] = int(live_port)
            except Exception:
                pass
        res["ports"] = ports
        res["exits"] = build_exits(task, state["db"], cfg, replay=replay)
        try:
            res["access"] = build_access(state["creds"], state["db"] if replay else None)
        except Exception:
            if not replay:
                raise
            res["access"] = []
    sys.stdout.write(json.dumps(res, ensure_ascii=False, separators=(",", ":")) + "\n")


def cmd_state(path):
    with open(path) as f:
        st = json.load(f)
    pairs = []
    for k, env, rx in (("iid", "S_IID", RE_IID), ("task_sha256", "S_SHA", re.compile(r"^[0-9a-f]{64}$")),
                       ("state", "S_STATE", RE_SAFE), ("mode", "S_MODE", RE_SAFE),
                       ("version", "S_VERSION", RE_SAFE), ("ref", "S_REF", RE_SAFE),
                       ("domain", "S_DOMAIN", RE_DOMAIN), ("lang", "S_LANG", re.compile(r"^(ru|en)$")),
                       ("addr4", "S_ADDR4", re.compile(r"^[0-9.]{7,15}$")),
                       ("nginx_before", "S_NGINX_BEFORE", re.compile(r"^[012]$")),
                       ("nginx_default", "S_NGINX_DEFAULT", re.compile(r"^[01]$")),
                       ("cert_before", "S_CERT_BEFORE", re.compile(r"^[01]$")),
                       ("le_before", "S_LE_BEFORE", re.compile(r"^[01]$")),
                       ("le_accounts_before", "S_LEACC_BEFORE", re.compile(r"^[01]$")),
                       ("le_log_before", "S_LELOG_BEFORE", re.compile(r"^[01]$")),
                       ("le_lib_before", "S_LELIB_BEFORE", re.compile(r"^[01]$")),
                       ("certbot_called", "S_CERTBOT", re.compile(r"^[01]$")),
                       ("acme_before", "S_ACME_BEFORE", re.compile(r"^[01]$")),
                       ("installer_backup", "S_INSTALLER_BACKUP", RE_PKGDIR),
                       ("www_backup", "S_WWW_BACKUP", RE_PKGDIR),
                       ("pkgs_before", "S_PKGS_BEFORE", re.compile(r"^[a-z0-9.+,-]{1,512}$"))):
        v = st.get(k)
        pairs.append((env, v if isinstance(v, str) and rx.match(v) else ""))
    # Without its iid and state it is not a state one can act on (stand Н-28):
    # the caller refuses rather than taking it for "nothing installed".
    if not pairs[0][1] or not pairs[2][1]:
        raise ValueError("state")
    emit_env(pairs)


def cmd_present(path):
    cfg = {}
    try:
        with open(path) as f:
            cfg = json.load(f)
    except Exception:
        pass
    v, m = cfg.get("version"), cfg.get("mode")
    print(json.dumps({"product": PRODUCT,
                      "version": v if isinstance(v, str) and RE_SAFE.match(v) else None,
                      "mode": m if isinstance(m, str) and RE_SAFE.match(m) else None},
                     separators=(",", ":")))


# ── panel login straight into x-ui.db (stand Н-10, K0 п. 8) ──────────────
# `x-ui setting -username … -password …` puts both on the command line. This
# writes them the way 3X-UI's UserService.UpdateFirstUser does (v3.10.2): the
# first user gets the new name and password, login_epoch + 1 (open sessions
# end). The password is stored as the panel stores it: a bcrypt hash when the
# panel hashes (its own default user is a bcrypt hash), the plain text on old
# panels that keep it plain.
RE_BCRYPT = re.compile(r"^\$2[aby]\$[0-9]{2}\$[./A-Za-z0-9]{53}$")
RE_LOGIN = re.compile(r"^[^\x00-\x1f\x7f-\x9f]{1,128}\Z")  # printable non-control chars (spaces & UTF-8 allowed)
RE_BASEPATH = re.compile(r"^/((?!\.{1,2}/)[A-Za-z0-9._~-]{1,64}/){0,8}$")   # no "." / ".." segments
_BCRYPT_B64 = "./ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789"


def bcrypt_b64(data):
    """bcrypt's base64 (own alphabet, no padding): 16 salt bytes -> 22 chars."""
    out, acc, bits = [], 0, 0
    for b in data:
        acc, bits = (acc << 8) | b, bits + 8
        while bits >= 6:
            bits -= 6
            out.append(_BCRYPT_B64[(acc >> bits) & 63])
    if bits:
        out.append(_BCRYPT_B64[(acc << (6 - bits)) & 63])
    return "".join(out)


def _crypt():
    lib = None
    for name in ("libcrypt.so.1", ctypes.util.find_library("crypt")):
        if name:
            try:
                lib = ctypes.CDLL(name)
                break
            except OSError:
                pass
    if lib is None:
        raise RuntimeError("libcrypt not found")
    crypt = lib.crypt
    crypt.restype, crypt.argtypes = ctypes.c_char_p, (ctypes.c_char_p, ctypes.c_char_p)
    return crypt


def bcrypt_check(password, h):
    raw = _crypt()(password.encode(), h.encode())
    return bool(raw) and hmac.compare_digest(raw, h.encode())


def panel_login_ok(db, user, password):
    """Does this login still open the panel (the first user of x-ui.db)?"""
    try:
        if not os.path.isfile(db):
            return False
        con = sqlite3.connect(db, timeout=10)
        try:
            row = con.execute("SELECT username, password FROM users ORDER BY rowid LIMIT 1").fetchone()
        finally:
            con.close()
        if not row or row[0] != user:
            return False
        stored = row[1] or ""
        if RE_BCRYPT.match(stored):
            return bcrypt_check(password, stored)
        return hmac.compare_digest(stored.encode(), password.encode())
    except Exception:
        return False


def bcrypt_hash(password):
    """$2b$, cost 10 (Go's bcrypt.DefaultCost), from the system libcrypt
    (libxcrypt on Ubuntu 24.04 / Debian 12). Checked before use."""
    crypt = _crypt()
    salt = "$2b$10$" + bcrypt_b64(os.urandom(16))
    raw = crypt(password.encode(), salt.encode())
    h = raw.decode("ascii", "replace") if raw else ""
    if not (RE_BCRYPT.match(h) and h.startswith(salt)):
        raise RuntimeError("libcrypt has no bcrypt")
    again = crypt(password.encode(), h.encode())
    if not again or again.decode("ascii", "replace") != h:
        raise RuntimeError("bcrypt self-check failed")
    return h


def _panel_hashes(con):
    row = con.execute("SELECT password FROM users ORDER BY id LIMIT 1").fetchone()
    if row is not None:
        return bool(RE_BCRYPT.match(row[0] or ""))
    try:
        return con.execute("SELECT 1 FROM history_of_seeders WHERE seeder_name='UserPasswordHash'").fetchone() is not None
    except sqlite3.Error:
        return False


def set_panel_login(db, user, password, base_path=None, hasher=None):
    if not (RE_LOGIN.match(user or "") and RE_LOGIN.match(password or "")):
        raise ValueError("bad login")
    if base_path:
        base_path = ("" if base_path.startswith("/") else "/") + base_path
        base_path += "" if base_path.endswith("/") else "/"
        if not RE_BASEPATH.match(base_path):
            raise ValueError("bad webBasePath")
    if not os.path.isfile(db):
        raise RuntimeError("no x-ui.db")
    con = sqlite3.connect(db, timeout=10)
    try:
        con.execute("PRAGMA busy_timeout = 5000")
        cols = {r[1] for r in con.execute("PRAGMA table_info(users)")}
        if not {"id", "username", "password"} <= cols:
            raise RuntimeError("no users table")
        stored = (hasher or bcrypt_hash)(password) if _panel_hashes(con) else password
        con.execute("BEGIN IMMEDIATE")
        first = con.execute("SELECT id FROM users ORDER BY id LIMIT 1").fetchone()
        if first is None:
            con.execute("INSERT INTO users(username, password) VALUES (?, ?)", (user, stored))
        elif "login_epoch" in cols:
            con.execute("UPDATE users SET username = ?, password = ?, login_epoch = COALESCE(login_epoch, 0) + 1 "
                        "WHERE id = ?", (user, stored, first[0]))
        else:
            con.execute("UPDATE users SET username = ?, password = ? WHERE id = ?", (user, stored, first[0]))
        if base_path:
            con.execute("DELETE FROM settings WHERE key = 'webBasePath'")
            con.execute("INSERT INTO settings(key, value) VALUES ('webBasePath', ?)", (base_path,))
        con.commit()
    finally:
        con.close()


def cmd_xuilogin(db):
    lines = sys.stdin.read(4096).split("\n")
    while len(lines) < 3:
        lines.append("")
    set_panel_login(db, lines[0], lines[1], lines[2] or None)
    print("ok")


def cmd_cfgset(path, key):
    """One string value into config.json, the value on stdin (a secret, K0 п. 8)."""
    if not re.match(r"^[a-z_]{1,32}$", key):
        raise RuntimeError("bad key")
    val = sys.stdin.read(4096).strip()
    if not re.match(r"^[A-Za-z0-9_-]{1,128}$", val):
        raise RuntimeError("bad value")
    try:
        with open(path) as f:
            cfg = json.load(f)
    except FileNotFoundError:
        cfg = {}
    if not isinstance(cfg, dict):
        raise RuntimeError("config is not an object")
    cfg[key] = val
    tmp = path + ".ki.tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(cfg, f, indent=2, ensure_ascii=False)
        f.write("\n")
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)


# ── W_LEFT: every system package the install added (K0 п. 8) ─────────────
RE_DEBPKG = re.compile(r"^[a-z0-9][a-z0-9.+-]{1,127}$")


def _pkg_set(path):
    with open(path) as f:
        return {l.strip() for l in f if RE_DEBPKG.match(l.strip())}


def cmd_wleft(before, now):
    b = _pkg_set(before)
    if not b:
        raise RuntimeError("empty package list")   # never report the whole system
    print(json.dumps(["pkg:" + n for n in sorted(_pkg_set(now) - b)], separators=(",", ":")))


def cmd_clients(path, transport, out_clients, out_map, max_ver=""):
    import uuid
    task = load_strict(path)
    check_task(task)
    pro = task["product"]["mode"] == "pro"
    eff_max = str(max_ver or os.environ.get("XUI_TLS_MAX_VERSION") or "").strip()
    if not eff_max:
        tls_mode = str(os.environ.get("XUI_TLS_MODE") or "").strip()
        eff_max = "1.2" if tls_mode == "1.2" else "1.3"
    use_vision = transport == "tcp" and (not pro or eff_max != "1.2")
    flow = "xtls-rprx-vision" if use_vision else ""
    clients = []
    for u in task["product"]["users"]:
        cid = str(uuid.uuid4())
        clients.append({"id": cid, "alterId": 0, "email": u["name"], "limitIp": 0, "totalGB": 0,
                        "expiryTime": 0, "enable": True, "tgId": 0, "subId": cid,
                        "comment": "goVLESS user %s" % u["name"], "reset": 0, "flow": flow})
    def _safe_write_json(dst, data):
        try:
            os.unlink(dst)
        except FileNotFoundError:
            pass
        fd = os.open(dst, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f)
    _safe_write_json(out_clients, clients)
    _safe_write_json(out_map, {c["email"]: c["id"] for c in clients})


# ── key-user-add / key-user-del (U1): exits of Kaskad on an installed goVLESS ──
# Works on a goVLESS installed by a key or by hand: only the 3X-UI inbound on
# :443 and the K15 names count. Stdin ≤ 4 KiB, parsed as strictly as a task.
MAX_UTASK = 4096
RE_K15 = re.compile(r"^k-[0-9a-f]{8}-[a-z0-9]{1,48}-v[46](?:-([0-9a-f]{4}))?$")   # U1.1: tail of the address
RE_UUID = re.compile(r"^[0-9A-Fa-f]{8}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{12}$")
_UUSER = {"name": _re(RE_K15), "family": lambda v: is_int(v) and v in (4, 6)}
S_UADD = {"contract": is_int,
          "users": ("array", 1, 10, dict(_UUSER, profile=("nullable", _re(RE_SAFE)), addr=lambda v: True)),
          "addr4": ok_addr4, "addr6": ("nullable", ok_addr6)}
S_UADD_REQ = dict(S_UADD, users=("array", 1, 10, _UUSER))         # "profile", "addr" may be left out
S_UDEL = {"contract": is_int, "names": ("array", 1, 32, lambda v: isinstance(v, str) and len(v) <= 64)}


def _ureq(path, kind):
    t = load_strict(path, MAX_UTASK)
    check_contract(t, "id")
    spec, req = (S_UADD, S_UADD_REQ) if kind == "add" else (S_UDEL, S_UDEL)
    _walk(t, spec, "", "unknown")
    _walk(t, req, "", "missing")
    _walk(t, spec, "", "value")
    return t


def _uinbound(db):
    try:
        return _vless_inbound(db)
    except Exception:
        raise Refuse("E_PRODUCT_MISSING", {"product": PRODUCT})


def _uclients(db):
    """email → [(inbound id, client id)] over every inbound + 3X-UI v3 clients table."""
    con = sqlite3.connect("file:%s?mode=ro" % db, uri=True, timeout=10)
    try:
        rows = con.execute("SELECT id, settings FROM inbounds").fetchall()
        tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        crows = con.execute("SELECT email, id FROM clients").fetchall() if "clients" in tables else []
    finally:
        con.close()
    out = {}
    for ib, settings in rows:
        for c in (json.loads(settings or "{}").get("clients") or []):
            if isinstance(c, dict) and isinstance(c.get("email"), str):
                out.setdefault(c["email"], []).append((ib, c.get("id")))
    for em, cid in crows:
        if isinstance(em, str) and em and em not in out:
            out[em] = [(0, cid)]
    return out


def _local_addrs(ip_json):
    """Addresses of this server, from `ip -j addr show` (canonical form)."""
    import ipaddress
    out = set()
    try:
        with open(ip_json) as f:
            ifs = json.load(f)
        for i in ifs:
            for a in i.get("addr_info") or []:
                try:
                    out.add(str(ipaddress.ip_address(a.get("local"))))
                except Exception:
                    pass
    except Exception:
        pass
    return out


def _uaddr(u, t, local):
    """U1.1/U1.2: the address of the exit — "addr", or the main one of its family;
    a tail of the name is the first 4 hex of SHA-256 of it, no tail = the main one."""
    fam = u["family"]
    main = t["addr4"] if fam == 4 else t["addr6"]
    addr = u.get("addr")
    if addr is None:
        if main is None:
            raise Refuse("E_UNSUPPORTED", {"product": PRODUCT, "what": "feature:family6"})
        addr = main
    elif not (ok_addr4(addr) if fam == 4 else ok_addr6(addr)) or (addr != main and addr not in local):
        # The main address is the node's own as Kaskad reaches it (behind NAT it is
        # not on an interface); any other must be a public address of this server.
        raise Refuse("E_KEY_FIELD_VALUE", {"field": "addr"})
    tail = RE_K15.match(u["name"]).group(1)
    if (tail is not None and hashlib.sha256(addr.encode()).hexdigest()[:4] != tail) \
            or (tail is None and addr != main):
        raise Refuse("E_KEY_FIELD_VALUE", {"field": "name"})
    return addr


def _uwrite(path, obj):
    old = os.umask(0o077)
    try:
        with open(path, "w") as f:
            json.dump(obj, f, separators=(",", ":"))
    finally:
        os.umask(old)


def cmd_uplan(kind, path, db, udir, ip_json):
    """Check the request, read the node; write what to send to the panel.
    add: add-<n>.json / add-<n>.form — one new client each (its uuid only there);
    del: del.list — "<email> <inbound id> <uuid|->" per client found."""
    import secrets, uuid
    t = _ureq(path, kind)
    if kind == "add":
        users = t["users"]
        if len({u["name"] for u in users}) != len(users):
            raise Refuse("E_KEY_COMBINATION", {"rule": "user_dup"})
        local = _local_addrs(ip_json)
        for u in users:
            if u.get("profile") is not None:
                raise Refuse("E_UNSUPPORTED", {"product": PRODUCT, "what": "feature:profile"})
            u["addr"] = _uaddr(u, t, local)
        ib, settings, stream = _uinbound(db)
        have = {c.get("email") for c in (settings.get("clients") or []) if isinstance(c, dict)}
        all_by = _uclients(db)
        pre_del = []
        sec = stream.get("security")
        ts = stream.get("tlsSettings") or {}
        use_vision = (
            stream.get("network", "tcp") == "tcp"
            and (
                sec == "reality"
                or (sec == "tls" and str(ts.get("maxVersion") or "1.3") != "1.2")
            )
        )
        new = []
        for u in users:
            if u["name"] in have:
                continue
            existing_locs = all_by.get(u["name"]) or []
            if existing_locs and all(int(loc_ib) == 0 for loc_ib, _cid in existing_locs):
                pre_del.append(u["name"])
            cid = str(uuid.uuid4())
            c = {"id": cid, "email": u["name"], "flow": "xtls-rprx-vision" if use_vision else "",
                 "limitIp": 0, "totalGB": 0, "expiryTime": 0, "enable": True, "tgId": 0,
                 "subId": secrets.token_urlsafe(12), "comment": "Kaskad", "reset": 0}
            _uwrite(os.path.join(udir, "add-%d.json" % len(new)), {"client": c, "inboundIds": [ib]})
            _uwrite(os.path.join(udir, "add-%d.form" % len(new)), {"clients": [c]})
            new.append(u["name"])
        if pre_del:
            old = os.umask(0o077)
            try:
                with open(os.path.join(udir, "pre-del.list"), "w") as f:
                    for em in pre_del:
                        f.write("%s\n" % em)
            finally:
                os.umask(old)
        plan = {"users": [{"name": u["name"], "family": u["family"], "addr": u["addr"]} for u in users],
                "new": new}
        n = len(new)
    else:
        for i, name in enumerate(t["names"]):
            if not RE_K15.match(name):
                raise Refuse("E_NOT_ALLOWED", {"path": "names[%d]" % i})
        _uinbound(db)
        names = list(dict.fromkeys(t["names"]))
        by = _uclients(db)
        found = [x for x in names if x in by]
        lines = []
        for x in found:
            for ib, cid in by[x]:
                lines.append("%s %d %s\n" % (x, int(ib), cid if isinstance(cid, str) and RE_UUID.match(cid) else "-"))
        old = os.umask(0o077)
        try:
            with open(os.path.join(udir, "del.list"), "w") as f:
                f.writelines(lines)
        finally:
            os.umask(old)
        plan = {"names": names, "found": found}
        ib, n = 0, len(found)
    _uwrite(os.path.join(udir, "plan.json"), plan)
    emit_env([("KU_IB", int(ib)), ("KU_N", n)])


def cmd_uout(kind, code, detail_file, udir, db, config, step, lang):
    """The result line (one JSON line); returns its rc. code CHECK: the plan is
    checked against the panel database — what is there now is the result."""
    detail = _load_file(detail_file, "detail")
    lang = lang if lang in ("ru", "en") else "en"
    res = {"contract": CONTRACT, "id": PRODUCT, "ok": False, "code": code, "message": "",
           "detail": detail, "changed": False}
    if kind == "add":
        res["exits"] = []
    else:
        res["removed"], res["missing"] = [], []
    rc = None
    if code == "CHECK":
        plan = _load_file(os.path.join(udir, "plan.json"))
        if kind == "add":
            _ib, port, settings, stream = _vless_inbound_full(db)
            by = {c.get("email"): c for c in (settings.get("clients") or []) if isinstance(c, dict)}
            added = [x for x in plan["new"] if x in by]
            res["changed"] = bool(added)
            if all(by.get(u["name"], {}).get("id") for u in plan["users"]):
                cfg = {}
                try:
                    with open(config) as f:
                        cfg = json.load(f)
                except Exception:
                    pass
                for u in plan["users"]:
                    cli_row = by[u["name"]]
                    cli_flow = cli_row["flow"] if "flow" in cli_row else None
                    e = _vless_exit(u["name"], u["family"], u["addr"], cli_row["id"], stream, cfg,
                                    "safari", cfg.get("domain") or "", port=port, cli_flow=cli_flow)
                    e["addr"] = u["addr"]
                    e["existed"] = u["name"] not in plan["new"]
                    res["exits"].append(e)
                res.update(ok=True, code="OK", message=message("OK_UADD", lang, {}))
                rc = 0
        else:
            by = _uclients(db)
            still = [x for x in plan["found"] if x in by]
            res["removed"] = [x for x in plan["found"] if x not in by]
            res["missing"] = [x for x in plan["names"] if x not in plan["found"]]
            res["changed"] = bool(res["removed"])
            if not still:
                res.update(ok=True, code="OK", message=message("OK_UDEL", lang, {}))
                rc = 0
        if rc is None:
            res.update(code="E_INSTALL_FAILED", detail={"product": PRODUCT, "step": step},
                       message="%s (%s)" % (message("E_UFAILED", lang, {}), step))
            rc = 5 if res["changed"] else 4
    else:
        res["message"] = message(code, lang, detail)
        rc = {"E_USAGE": 64, "E_BUSY": 75, "E_INTERNAL": 1, "E_CONTRACT_VERSION": 2}.get(
            code, 2 if code.startswith("E_KEY_") else 3)
    sys.stdout.write(json.dumps(res, ensure_ascii=False, separators=(",", ":")) + "\n")
    return rc


def main(argv):
    cmd = argv[1] if len(argv) > 1 else ""
    try:
        if cmd == "validate" and len(argv) == 3:
            cmd_validate(argv[2])
        elif cmd == "rbvalidate" and len(argv) == 3:
            cmd_rbvalidate(argv[2])
        elif cmd == "pkgcheck" and len(argv) == 5:
            cmd_pkgcheck(argv[2], argv[3], argv[4])
        elif cmd == "portcheck" and len(argv) in (5, 6):
            cmd_portcheck(*argv[2:])
        elif cmd == "xraytpl" and len(argv) == 4:
            cmd_xraytpl(argv[2], argv[3])
        elif cmd == "ports" and len(argv) == 3:
            cmd_ports(argv[2])
        elif cmd == "result" and len(argv) == 9:
            cmd_result(*argv[2:])
        elif cmd == "state" and len(argv) == 3:
            cmd_state(argv[2])
        elif cmd == "present" and len(argv) == 3:
            cmd_present(argv[2])
        elif cmd == "clients" and len(argv) in (6, 7):
            cmd_clients(*argv[2:])
        elif cmd == "xuilogin" and len(argv) == 3:
            cmd_xuilogin(argv[2])
        elif cmd == "cfgset" and len(argv) == 4:
            cmd_cfgset(argv[2], argv[3])
        elif cmd == "wleft" and len(argv) == 4:
            cmd_wleft(argv[2], argv[3])
        elif cmd == "uplan" and len(argv) == 7 and argv[2] in ("add", "del"):
            cmd_uplan(*argv[2:])
        elif cmd == "uout" and len(argv) == 10 and argv[2] in ("add", "del"):
            return cmd_uout(*argv[2:])
        else:
            sys.stderr.write("usage: keyinstall.py validate|rbvalidate|pkgcheck|portcheck|ports|result …\n")
            return 64
    except Refuse as r:
        sys.stdout.write(json.dumps({"code": r.code, "detail": r.detail}, separators=(",", ":")) + "\n")
        return 10
    except Exception as e:   # never a traceback with task data on stderr
        sys.stderr.write("keyinstall.py: %s: %s\n" % (cmd, type(e).__name__))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
