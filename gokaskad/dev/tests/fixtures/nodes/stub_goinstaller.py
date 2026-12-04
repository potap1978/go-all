"""A stub of goInstaller ``--install-key check|apply|rollback`` for the offline tests of exit nodes.

Its answers have the REAL shapes of К9.1/К9.2/К9.3 — the fields and their order as the live goInstaller 1.3.0 gave
them on the stand (k3/stand/logs/T-exit-node-key-2026-11-11.md: «Готово.», installer 1.3.0, node ubuntu-24.04/amd64/
1968, ``progress.json`` done/finish 5/5, the exits in the order of ``users`` with ``host`` = addr4 / addr6 without
brackets, a conf with one PrivateKey and PresharedKey, a ``vless://`` with security=tls) — so a difference of shapes
shows here and not on a server. The secrets are fake.

    python3 stub_goinstaller.py <scenario.json> --install-key check|apply|rollback [--key-file F] [--pkg-dir D]
            [--result-file F] [--iid IID] --json

The scenario (JSON): {"check": "ok" | "<code>", "apply": "ok" | "refused:<code>" | "failed:<step>" | "die" |
"rollback_left", "rollback": "ok" | "left" (the rollback leaves «left»), "replayed": false, "root": "<sandbox>",
"detail": {…}, "calls": "<file to append the calls to>", "kept": ["pkg:…"] (W_LEFT of a rollback that kept packages
by design, as goInstaller 1b0522e on the stand: in the result of a failed apply and of the rollback)}."""

import base64
import json
import os
import sys

REFUSED_RC = {"E_PORT_BUSY": 3, "E_MEM_LOW": 3, "E_PRODUCT_PRESENT": 3, "E_DNS_NO_RECORD": 3, "E_TAG_EXPIRED": 2,
              "E_KEY_FIELD_UNKNOWN": 2, "E_UNSUPPORTED": 3}


def payload(key):
    p = key.strip().split(".")[1]
    return json.loads(base64.urlsafe_b64decode(p + "=" * (-len(p) % 4)))


def top(o, status, code, detail, changed, products, shield, node=True, replayed=False, rolled_back=False):
    return {"contract": 1, "iid": o["iid"] if o else None, "status": status, "code": code,
            "message": "Готово." if status == "ok" else "Отказ.", "detail": detail, "changed": changed,
            "rolled_back": rolled_back, "replayed": replayed, "bind": {"tag": o["bind"]["tag"]} if o else None,
            "installer": {"id": "goinstaller", "version": "1.3.0"},
            "node": {"os": "ubuntu-24.04", "arch": "amd64", "mem_mb": 1968} if node else None,
            "shield": shield, "products": products, "warnings": []}


def w_left(sc):
    kept = sc.get("kept") or []
    return [{"code": "W_LEFT", "message": "После отката остались пакеты и образы: они могли стоять до установки.",
             "detail": {"left": kept}}] if kept else []


def conf(host, port, fam):
    ep = "[%s]:%d" % (host, port) if fam == 6 else "%s:%d" % (host, port)
    return ("[Interface]\nPrivateKey = %s\nAddress = 10.8.1.2/32\nDNS = 1.1.1.1\nJc = 4\n\n[Peer]\nPublicKey = %s\n"
            "PresharedKey = %s\nAllowedIPs = 0.0.0.0/0, ::/0\nEndpoint = %s\n"
            % ("A" * 43 + "=", "B" * 43 + "=", "C" * 43 + "=", ep))


def product(o, p, replayed):
    node = o["node"]
    exits, ports, access = [], [], []
    if p["id"] == "goamnezia":
        site = p["mode"] in ("lite_site", "pro")
        if site:
            ports += [{"proto": "tcp", "port": 443, "bind": "public", "role": "site", "note": "nginx"},
                      {"proto": "tcp", "port": 80, "bind": "public", "role": "acme", "note": "nginx"}]
        ports += [{"proto": "udp", "port": x["port"], "bind": "public", "role": "awg", "note": x["profile"]}
                  for x in p["profiles"]]
        if site:
            ports.append({"proto": "tcp", "port": 1985, "bind": "loopback", "role": "panel",
                          "note": "goamnezia-admin"})
            if not replayed:
                access.append({"kind": "panel", "url": "https://%s/panel-x/" % p["domain"], "login": "admin",
                               "password": "Pw-fake-%s" % o["iid"][:6]})
        prof = dict((x["profile"], x) for x in p["profiles"])
        for u in p["users"]:
            host = node["addr4"] if u["family"] == 4 else node["addr6"]
            pr = prof[u["profile"]]
            exits.append({"name": u["name"], "kind": "awg", "profile": u["profile"], "line": pr["line"],
                          "family": u["family"], "host": host, "port": pr["port"], "transport": "udp",
                          "format": "conf", "key": conf(host, pr["port"], u["family"])})
    else:
        ports = [{"proto": "tcp", "port": 443, "bind": "public", "role": "vless", "note": "xray"},
                 {"proto": "tcp", "port": 80, "bind": "public", "role": "acme", "note": "nginx"},
                 {"proto": "tcp", "port": p["panel_port"], "bind": "public", "role": "panel", "note": "x-ui"},
                 {"proto": "tcp", "port": p["sub_port"], "bind": "public", "role": "sub", "note": "x-ui"},
                 {"proto": "tcp", "port": 62789, "bind": "loopback", "role": "api", "note": "xray"}]
        if not replayed:
            access.append({"kind": "panel", "url": "https://%s:%d/p-fake/" % (p["domain"] or node["addr4"],
                                                                             p["panel_port"]),
                           "login": "u-fake", "password": "Pw-fake-%s" % o["iid"][:6]})
        for u in p["users"]:
            host = node["addr4"] if u["family"] == 4 else node["addr6"]
            h = "[%s]" % host if u["family"] == 6 else host
            exits.append({"name": u["name"], "kind": "vless", "profile": None, "line": None, "family": u["family"],
                          "host": host, "port": 443, "transport": "tcp", "format": "uri",
                          "key": "vless://00000000-0000-4000-8000-000000000001@%s:443?security=tls&flow=xtls-rprx-"
                                 "vision&fp=chrome&sni=%s&alpn=http%%2F1.1#%s" % (h, p["domain"] or "x", u["name"])})
    return {"contract": 1, "iid": o["iid"], "id": p["id"], "status": "ok", "code": "OK", "message": "Готово.",
            "detail": {}, "changed": not replayed, "replayed": replayed, "version": p["version"], "ref": p["ref"],
            "mode": p["mode"], "domain": p["domain"], "ports": ports, "exits": exits, "access": access,
            "warnings": []}


def progress(root, o, step, index, state="running"):
    d = os.path.join(root + "/opt/go-installer/install-key", o["iid"])
    os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, "progress.json"), "w") as f:
        json.dump({"contract": 1, "iid": o["iid"], "state": state, "step": step, "index": index, "total": 5,
                   "started": 1794312610, "updated": 1794312655}, f)


# ── goinstall on the node (U1–U1.2): --version, --list --json, --install-key caps | user-add | user-del ──
# The scenario: "installed": {id: {"version", "mode", "caps": [...]}} (what stands; goInstaller 1.3.2), "gi_old": true
# (goInstaller 1.3.1: no caps), "extra_addrs": [...] (more public addresses of the node), "docker_old": true (goAmnezia
# Pro: no second IPv6), "uadd": "<code>" / "udel": "<code>" (the product refuses; "detail": {...}), "profiles": [...]
# (the profiles of goAmnezia Pro switched on; if not said — those its installation by key put (<root>/.gi-profiles.json,
# as the product: the profiles it installed are on), else ["awg2"] (a product put by hand): a user may name one, none —
# the first of awg1, awg2, awg3; one off — E_UNSUPPORTED feature:profile-<p> before any change, as goAmnezia 1.0.14), "disabled": [names or
# profiles] (those users are off in the product — E_NOT_ALLOWED disabled). The users the products hold — <root>/.gi-users.json {id: {name:
# {"family", "addr"}}}; a rollback takes the products away.

K15 = __import__("re").compile(r"\Ak-[0-9a-f]{8}-[a-z0-9]+-v([46])(?:-([0-9a-f]{4}))?\Z")
UREFUSE_RC = {"E_UNSUPPORTED": 3, "E_KEY_FIELD_VALUE": 2, "E_NOT_ALLOWED": 2, "E_PRODUCT_MISSING": 3, "E_BUSY": 75}


def _state(sc):
    path = sc.get("root", "") + "/.gi-users.json"
    try:
        with open(path) as f:
            return path, json.load(f)
    except (OSError, ValueError):
        return path, {}


def _save(path, st):
    with open(path, "w") as f:
        json.dump(st, f)


def _profiles_on(sc):
    """The profiles of goAmnezia Pro switched on: the scenario's, else those of its installation by key, else awg2."""
    if sc.get("profiles"):
        return list(sc["profiles"])
    try:
        with open(sc.get("root", "") + "/.gi-profiles.json") as f:
            return list(json.load(f)) or ["awg2"]
    except (OSError, ValueError):
        return ["awg2"]


def _installed(sc):
    gone = os.path.exists(sc.get("root", "") + "/.gi-rolled-back")
    return {} if gone else dict(sc.get("installed") or {})


def _addrs(sc):
    return ["192.0.2.10", "2001:db8:10::2"] + list(sc.get("extra_addrs") or [])


def _uexit(pid, u, pr):
    import hashlib
    fam, addr = u["family"], u["addr"]
    if pid == "goamnezia":
        line = {"awg1": "1.5", "awg2": "2.0", "awg3": "3.1"}[pr]
        return {"name": u["name"], "kind": "awg", "profile": pr, "line": line, "family": fam, "host": addr,
                "port": 443, "transport": "udp", "format": "conf", "key": conf(addr, 443, fam),
                "addr": addr}
    h = "[%s]" % addr if fam == 6 else addr
    uid = hashlib.sha256(u["name"].encode()).hexdigest()
    return {"name": u["name"], "kind": "vless", "profile": None, "line": None, "family": fam, "host": addr,
            "port": 443, "transport": "tcp", "format": "uri", "addr": addr,
            "key": "vless://%s-%s-4%s-8%s-%s@%s:443?security=tls&flow=xtls-rprx-vision&fp=chrome&sni=x#%s"
                   % (uid[:8], uid[8:12], uid[13:16], uid[17:20], uid[20:32], h, u["name"])}


def _urefuse(code, detail, extra):
    out = {"contract": 1, "ok": False, "code": code, "message": "Отказ.", "detail": detail, "changed": False}
    out.update(extra)
    print(json.dumps(out, ensure_ascii=False))
    return UREFUSE_RC.get(code, 3)


def user(sc, verb, pid):
    import hashlib
    task = json.loads(sys.stdin.read())
    if pid not in _installed(sc):
        print(json.dumps({"ok": False, "code": "E_PRODUCT_MISSING", "message": "нет", "detail": {"product": pid}}))
        return 3
    path, st = _state(sc)
    have = st.setdefault(pid, {})
    if verb == "user-del":
        if sc.get("udel"):
            return _urefuse(sc["udel"], sc.get("detail") or {}, {"removed": [], "missing": []})
        for n in task["names"]:
            if not K15.match(n):
                return _urefuse("E_NOT_ALLOWED", {"name": n}, {"removed": [], "missing": []})
        removed = [n for n in task["names"] if n in have]
        for n in removed:
            del have[n]
        _save(path, st)
        print(json.dumps({"contract": 1, "id": pid, "ok": True, "code": "OK", "message": "Готово.", "detail": {},
                          "changed": bool(removed), "removed": removed,
                          "missing": [n for n in task["names"] if n not in removed]}))
        return 0
    if sc.get("uadd"):
        return _urefuse(sc["uadd"], sc.get("detail") or {}, {"exits": []})
    out = []
    for u in task["users"]:
        m = K15.match(u["name"])
        fam = u["family"]
        main = task["addr4"] if fam == 4 else task["addr6"]
        addr = u.get("addr", main)
        if addr is None:
            return _urefuse("E_UNSUPPORTED", {"product": pid, "what": "feature:family6"}, {"exits": []})
        if not m or int(m.group(1)) != fam:
            return _urefuse("E_KEY_FIELD_VALUE", {"field": "name"}, {"exits": []})
        if addr != main and addr not in _addrs(sc):
            return _urefuse("E_KEY_FIELD_VALUE", {"field": "addr"}, {"exits": []})
        tl = m.group(2)
        if (tl and tl != hashlib.sha256(addr.encode()).hexdigest()[:4]) or (not tl and addr != main):
            return _urefuse("E_KEY_FIELD_VALUE", {"field": "name"}, {"exits": []})
        if pid == "goamnezia" and fam == 6 and addr != main and sc.get("docker_old"):
            return _urefuse("E_UNSUPPORTED", {"product": pid, "what": "feature:addr6"}, {"exits": []})
        pr = None
        if pid == "goamnezia":
            on = _profiles_on(sc)
            pr = u.get("profile") or next((x for x in ("awg1", "awg2", "awg3") if x in on), None)
            if pr not in on:
                return _urefuse("E_UNSUPPORTED", {"product": pid, "what": "feature:profile" + ("-" + pr if pr else "")},
                                {"exits": []})
            if u["name"] in (sc.get("disabled") or []) or pr in (sc.get("disabled") or []):
                return _urefuse("E_NOT_ALLOWED", {"field": "name", "reason": "disabled"}, {"exits": []})
        existed = u["name"] in have
        have[u["name"]] = {"family": fam, "addr": addr}
        e = _uexit(pid, dict(u, addr=addr), pr)
        e["existed"] = existed
        out.append(e)
    _save(path, st)
    print(json.dumps({"contract": 1, "id": pid, "ok": True, "code": "OK", "message": "Готово.", "detail": {},
                      "changed": not all(e["existed"] for e in out), "exits": out}, ensure_ascii=False))
    return 0


def node_cmd(sc, a):
    if a[:1] == ["--version"]:
        print("goinstall %s" % ("1.3.1" if sc.get("gi_old") else "1.3.2"))
        return 0
    if a[:1] == ["--list"]:
        inst = _installed(sc)
        print(json.dumps({"products": [{"id": k, "installed": True, "version": v.get("version")}
                                       for k, v in sorted(inst.items())]}))
        return 0
    verb = a[1]
    if verb == "caps":
        if sc.get("gi_old"):
            print(json.dumps({"ok": False, "code": "E_USAGE", "message": "?", "detail": {}}))
            return 64
        inst = _installed(sc)
        print(json.dumps({"ok": True, "goinstaller": "1.3.2",
                          "addrs": [{"family": 6 if ":" in x else 4, "addr": x} for x in _addrs(sc)],
                          "products": dict((k, {"version": v.get("version"), "mode": v.get("mode"),
                                                "caps": v.get("caps", ["key-user-add", "key-user-del"])})
                                           for k, v in inst.items())}))
        return 0
    return user(sc, verb, a[a.index("--product") + 1])


def main():
    sc_path = sys.argv[1]
    with open(sc_path) as f:
        sc = json.load(f)
    a = sys.argv[2:]
    if a[:1] in (["--version"], ["--list"]) or (a[:1] == ["--install-key"] and a[1] in ("caps", "user-add",
                                                                                          "user-del")):
        if sc.get("calls"):
            with open(sc["calls"], "a") as f:
                f.write(json.dumps({"verb": a[1] if a[0] == "--install-key" else a[0], "env": sorted(os.environ),
                                    "argv": a}) + "\n")
        return node_cmd(sc, a)
    verb = a[a.index("--install-key") + 1]
    if sc.get("calls"):
        with open(sc["calls"], "a") as f:
            f.write(json.dumps({"verb": verb, "env": sorted(os.environ)}) + "\n")
    if verb == "rollback":
        iid = a[a.index("--iid") + 1]
        left = sc.get("apply") == "rollback_left" or sc.get("rollback") == "left"
        res = top({"iid": iid, "bind": {"tag": "0" * 32}}, "failed" if left else "ok",
                  "E_ROLLBACK_FAILED" if left else "OK", {"left": ["product:goamnezia"]} if left else {},
                  not left, [], None, node=False, rolled_back=not left)
        res["bind"] = None
        res["warnings"] = w_left(sc)
        if not left and sc.get("root"):
            open(sc["root"] + "/.gi-rolled-back", "w").close()      # the products are gone (goinstall --list)
        print(json.dumps(res, ensure_ascii=False))
        return 5 if left else 0
    key = open(a[a.index("--key-file") + 1]).read()
    o = payload(key)
    if verb == "check":
        c = sc.get("check", "ok")
        if c != "ok":
            print(json.dumps(top(o, "refused", c, sc.get("detail") or {}, False, [], None), ensure_ascii=False))
            return REFUSED_RC.get(c, 3)
        print(json.dumps(top(o, "ok", "OK", {}, False, [], None), ensure_ascii=False))
        return 0
    rf = a[a.index("--result-file") + 1]
    root = sc.get("root", "")
    for i, step in enumerate(("check", "self", "shield") + tuple("product:" + p["id"] for p in o["products"])):
        progress(root, o, step, i + 1)
    ap = sc.get("apply", "ok")
    if ap == "die":
        return 137
    if ap.startswith("refused:"):
        code = ap.split(":", 1)[1]
        res = top(o, "refused", code, sc.get("detail") or {}, False, [], None)
        rc = REFUSED_RC.get(code, 3)
    elif ap.startswith("failed:"):
        res = top(o, "failed", "E_INSTALL_FAILED", {"product": o["products"][0]["id"], "step": ap.split(":", 1)[1]},
                  True, [], None, rolled_back=True)
        res["warnings"] = w_left(sc)
        rc = 4
    else:
        rep = bool(sc.get("replayed"))
        prods = [product(o, p, rep) for p in o["products"]]
        sh = {"scan": o["shield"]["scan"], "vk": o["shield"]["vk"], "allow": o["shield"]["allow"]}
        res = top(o, "ok", "OK", {}, not rep, prods, sh, replayed=rep)
        rc = 0
        for p in o["products"]:
            if p["id"] == "goamnezia" and root:                # the profiles it installed are on (user-add)
                _save(root + "/.gi-profiles.json", [x["profile"] for x in p["profiles"]])
    progress(root, o, "finish", 5, "done")
    tmp = rf + ".tmp"
    with open(tmp, "w") as f:
        json.dump(res, f, ensure_ascii=False)
    os.chmod(tmp, 0o600)
    os.rename(tmp, rf)
    print(json.dumps({"contract": 1, "iid": o["iid"], "status": res["status"], "code": res["code"]}))
    return rc


if __name__ == "__main__":
    sys.exit(main())
