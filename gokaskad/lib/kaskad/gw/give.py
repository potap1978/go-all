"""Выдача по адресам (3.3.7.17, SPEC-R4 §3; договор handoff/briefs/CONTRACT-3317-give.md §1–§9) — чтение.

Чистые функции без записи: какой адрес сервер выдаёт пользователю и устройству сейчас. Пишут ``mip.set_role``,
``mip.set_give``, ``mip.set_give6``, ``mip.reset_roles``. Кэш адресов ``m`` (``addresses.load_cache()``) передаёт
вызывающий; ``m`` None — машина не известна: пул из одного адреса для устройств.

Данные (``state.gateway.addresses``, всё необязательное; без ключей — ровно 3.3.7.16)::

    give = {"mode"?: "one"|"mix"|"all", "v6"?: "on"|"off", "items": [{"ip", "n"}],
            "rotate"?: {"every_d": 1..90, "since": unix, "base": эпоха ≥ 0}}       # Ш10: смена адреса подписки
    nums = {"next": N, "items": [{"ip", "n"}]}
    users[].cfg.addr | devices[].cfg.addr | ugroups[].cfg.addr = {"pin"?: "n:<N>"|"host", "v6"?: "on"|"off"}

Элемент (``el``) — {"n", "fam", "ip", "name", "id", "host", "acts", "why"}; ``id`` — ключ HRW (канонический IP или
``host:<домен>``)."""

import re
import time

from ..i18n import tr
from . import addresses, model

MODES = ("one", "mix", "all")
V6S = ("on", "off")
ROLES = ("give", "reserve", "off")
V4_MAX = 8                       # выдаваемых IPv4 вместе с адресом для устройств (Р-12)
V6_MAX = 4                       # выдаваемых IPv6
NUMS_MAX = 64                    # пар реестра номеров
N_MAX = 9999                     # номер «адрес N» (n:[1-9][0-9]{0,3})
PIN_RE = re.compile(r"n:[1-9][0-9]{0,3}|host")
LATER = ("weight", "show", "fallback", "name")     # 3.3.7.18 (name — Ш6): мягко, запись — отказ (rotate — Ш10)
ROTATE_MIN, ROTATE_MAX = 1, 90   # дней: смена адреса подписки не чаще суток (В2) и не реже 90 дней (Ш10)
BASE_MAX = 10 ** 6               # эпоха, записанная при смене срока (больше — мусор, смены нет)
DAY_S = 86400
# dark — убран сторожем «замолчал» (Ш9, gw/edge.py; только при drop_dark вкл и не адрес для устройств, Р-22)
WHY_EL = ("off", "gone", "no_route", "deprecated", "no_route6", "echo_other", "host_dns", "dark")
LEVELS = ("device", "user", "ugroup", "server")
NO_V6_KINDS = ("openvpn", "l2tp", "pptp", "socks5")
CERT_KINDS = ("sstp", "ikev2")


# ── сырое чтение ────────────────────────────────────────────────────────────

def _addr(st):
    g = (st or {}).get("gateway")
    a = g.get("addresses") if isinstance(g, dict) else None
    return a if isinstance(a, dict) else {}


def _give(st):
    v = _addr(st).get("give")
    return v if isinstance(v, dict) else {}


def canon(x):
    """A canonical public IPv4 or IPv6 (``str(IPv4Address)`` / ``addresses.canon6``), None — not one."""
    if not isinstance(x, str):
        return None
    s = x.strip().strip("[]")
    v4 = addresses._v4(s)
    if v4 is not None:
        return str(v4) if addresses.is_public4(str(v4)) else None
    c = addresses.canon6(s)
    return c if c and addresses.is_public6(c) else None


def fam(ip):
    return 6 if ip and ":" in ip else 4


def _int(v):
    return v if isinstance(v, int) and not isinstance(v, bool) and 1 <= v <= N_MAX else None


def items_raw(st):
    """``give.items`` read softly: [{"ip": canonical, "n": int|None}] — an element without a public IP skipped, a
    repeated IP — the first one; the other keys of an element are not read (3.3.7.18 — they do not act)."""
    lst = _give(st).get("items")
    out, seen = [], set()
    for it in lst if isinstance(lst, list) else []:
        ip = canon(it.get("ip")) if isinstance(it, dict) else None
        if ip and ip not in seen:
            seen.add(ip)
            out.append({"ip": ip, "n": _int(it.get("n"))})
    return out


def nums(st):
    """The registry of numbers (§2 of the contract): ``nums`` of the state — the pairs with a canonical IP and a free
    number; an element of ``give.items`` not in it whose number is free joins it (written by 3.3.7.15/16 — after a
    rollback too); ``next`` > every number. No ``nums`` — from ``give.items`` (3.3.7.15/16). -> {"next", "items"}."""
    raw = _addr(st).get("nums")
    items, by_ip, by_n = [], set(), set()

    def take(ip, n):
        if ip and n and ip not in by_ip and n not in by_n:
            by_ip.add(ip)
            by_n.add(n)
            items.append({"ip": ip, "n": n})

    nxt = 1
    if isinstance(raw, dict):
        for it in raw.get("items") if isinstance(raw.get("items"), list) else []:
            if isinstance(it, dict):
                take(canon(it.get("ip")), _int(it.get("n")))
        nxt = _int(raw.get("next")) or 1
    for it in items_raw(st):
        take(it["ip"], it["n"])
    nxt = max([nxt] + [it["n"] + 1 for it in items])
    return {"next": nxt, "items": items}


def num_of(st, ip, reg=None):
    reg = nums(st) if reg is None else reg
    return next((it["n"] for it in reg["items"] if it["ip"] == ip), None)


def ip_of(st, n, reg=None):
    reg = nums(st) if reg is None else reg
    return next((it["ip"] for it in reg["items"] if it["n"] == n), None)


def mode(st):
    m = _give(st).get("mode")
    return m if m in MODES else "mix"


def mode_src(st):
    return "own" if _give(st).get("mode") in MODES else "default"


def v6_server(st):
    """«Строки IPv6» сервера -> (value, "own" | "auto"): the key ``v6``, else Р-6 — «on» when an IPv6 is written to be
    given (3.3.7.15)."""
    v = _give(st).get("v6")
    if v in V6S:
        return v, "own"
    return ("on" if any(fam(it["ip"]) == 6 for it in items_raw(st)) else "off"), "auto"


def _whole(v, lo=0, hi=None):
    return isinstance(v, int) and not isinstance(v, bool) and v >= lo and (hi is None or v <= hi)


def rotate_raw(st):
    """``give.rotate`` read softly (Ш10, SPEC-IP2 §2): {"every_d": 1..90, "since": unix, "base": epoch} | None — no
    key or rubbish (no rotation: the giving of 3.3.7.16)."""
    r = _give(st).get("rotate")
    if not isinstance(r, dict):
        return None
    e, s, b = r.get("every_d"), r.get("since"), r.get("base", 0)
    if not (_whole(e, ROTATE_MIN, ROTATE_MAX) and _whole(s) and _whole(b, 0, BASE_MAX)):
        return None
    return {"every_d": e, "since": s, "base": b}


def rotate_of(st, now=None):
    """«Менять адрес раз в N дней» (Ш10, Р-24) now -> {"every_d", "epoch", "next_at"} | None (off). ``epoch`` = ``base``
    + whole periods of ``every_d`` days since ``since`` (a clock before ``since`` — ``base``); ``next_at`` — the next
    boundary. Epoch 0 — no salt: switched on, nobody moves before the first boundary."""
    r = rotate_raw(st)
    if r is None:
        return None
    now = int(time.time() if now is None else now)
    per = r["every_d"] * DAY_S
    k = max(0, (now - r["since"]) // per)
    return {"every_d": r["every_d"], "epoch": r["base"] + k, "next_at": r["since"] + (k + 1) * per}


def own(obj):
    """``obj.cfg.addr`` of one level read softly -> {"pin"?: token, "v6"?: "on"|"off"}; broken — {}."""
    cfg = obj.get("cfg") if isinstance(obj, dict) else None
    a = cfg.get("addr") if isinstance(cfg, dict) else None
    out = {}
    if isinstance(a, dict):
        if isinstance(a.get("pin"), str) and PIN_RE.fullmatch(a["pin"]):
            out["pin"] = a["pin"]
        if a.get("v6") in V6S:
            out["v6"] = a["v6"]
    return out


# ── адрес для устройств и машина ────────────────────────────────────────────

def _host(st, reg):
    host = model.public_host(st).strip()
    ip = canon(host) if host else None
    if ip:
        return _el(num_of(st, ip, reg), fam(ip), ip, None, ip, True)
    if host and (addresses._v4(host) is not None or addresses.canon6(host.strip("[]"))):
        return _el(None, fam(host), host, None, host, True)          # a private literal: as written, never a member
    return _el(None, 4, None, host or None, "host:" + host, True)


def _el(n, f, ip, name, id_, host=False, acts=True, why=None):
    return {"n": n, "fam": f, "ip": ip, "name": name, "id": id_, "host": host, "acts": acts, "why": why}


def _accepts4(st, ip):
    from . import mip
    lst = mip.in_list(st)
    return lst is None or ip in lst


def _accepts6(st, ip):
    lst = addresses.in6_list(st)
    return lst is None or ip in lst


def _host_dns(st):
    """The IPv4 of the A records of the host's domain (``addresses._dns_a``): they are the address for devices, never a
    member of their own (REV З-5). None — the host is no domain or its records are not known."""
    host = model.public_host(st).strip()
    if not host or canon(host) or addresses._v4(host) is not None or ":" in host:
        return None
    from . import mip
    a = mip._site_a(st, host)                           # REV-3317-Sh1 С-1: the records of the host's own domain only
    return set(x for x in (canon(y) for y in a) if x) if a is not None else None


def _why4(st, v, ip):
    from . import mip
    if not _accepts4(st, ip):
        return "off"
    loc = mip.local_of(st, v, ip)
    if loc is None:
        return "gone"
    if mip.route_ok(v, loc) is not True:
        return "no_route"
    return None


def _why6(st, m, ip):
    if not _accepts6(st, ip):
        return "off"
    row = next((a for a in (m or {}).get("addresses6") or [] if isinstance(a, dict)
                and addresses.canon6(a.get("ip")) == ip), None)
    if row is None:
        return "gone"
    if row.get("deprecated") is True:
        return "deprecated"
    if row.get("route_ok6") is not True:
        return "no_route6"
    if addresses.canon6(row.get("echo6") or "") not in (None, ip):
        return "echo_other"
    return None


def _dark(st, auto, dark):
    """The addresses the guard took out (Ш9, ``edge.dark``) that the giving leaves out now: ``auto`` and «Убирать
    замолчавшие» on (``drop_dark``, no key — on); ``dark`` — such a map given by the caller (``changes`` of «Вернуть»),
    None — read. No guard in this tree or its file unreadable — none (the giving of 3.3.7.16)."""
    if not auto:
        return {}
    try:
        from . import edge
    except ImportError:
        return {}
    try:
        if not edge.drop_on(st):
            return {}
        return edge.dark() if dark is None else dark
    except Exception:                                   # noqa: BLE001 — the guard never breaks the giving
        return {}


def items_of(st, m, auto=True, dark=None):
    """Every element of the give as it is now (the page, the locks): [host] + the written IPv4 and IPv6 elements by
    number, each with ``acts`` and ``why`` (``WHY_EL``). ``m`` None — none acts but the host (``why`` "gone").
    ``auto`` False — without the guard (Ш9: an address it took out acts, Р-23, Р-35); else such an address — ``acts``
    False, ``why`` "dark" (never the address for devices, Р-22)."""
    from . import mip
    reg = nums(st)
    host = _host(st, reg)
    v = mip.view(m) if m is not None else None
    dns = _host_dns(st) or set()
    gone = _dark(st, auto, dark)
    out = [host]
    for it in items_raw(st):
        ip = it["ip"]
        if ip == host["ip"]:
            continue
        n = num_of(st, ip, reg)
        f = fam(ip)
        if f == 4:
            why = "host_dns" if ip in dns else ("gone" if v is None else _why4(st, v, ip))
        else:
            why = "gone" if m is None else _why6(st, m, ip)
        if why is None and ip in gone:
            why = "dark"
        out.append(_el(n, f, ip, None, ip, False, why is None, why))
    return _floor6([out[0]] + sorted(out[1:], key=lambda e: (e["fam"], e["n"] is None, e["n"] or 0, e["ip"])))


def _floor6(els):
    """The floor of IPv6 (Ш10, the backlog of REV-Ш9 З-1): the guard never empties the IPv6 of the giving — no IPv6
    acts but some only the guard took out (``dark``: both went dark while «Убирать замолчавшие» was off, then it was
    switched on; the last one given left the machine) — the first of them by number acts (the IPv4 has the host)."""
    six = [e for e in els[1:] if e["fam"] == 6]
    if not any(e["acts"] for e in six):
        el = next((e for e in six if e["why"] == "dark"), None)
        if el is not None:
            el["acts"], el["why"] = True, None
    return els


def pool(st, m, auto=True, dark=None, sub=False, now=None):
    """{"host": el, "v4": [el], "v6": [el], "warn": [code]} — what is given now (§3 of the contract). Never empty:
    ``v4`` holds the host. ``v4`` ≤ ``V4_MAX``, ``v6`` ≤ ``V6_MAX`` (more written by hand — the first by number); an
    element without a number (§2 of the contract) is a member, but the rows ``n:`` never lead to it. ``auto`` False —
    without the guard «замолчал» (Ш9: the shares of the guard, the marks Р-23); the addresses it took out — the key
    ``dark`` ([el], only when there are such: the pins on them say ``why`` "dark", REV З-4). ``sub`` — the pool of
    the subscription (Ш10, Р-24): with the rotation on, the key ``epoch`` (``rotate_of`` at ``now``) and ``_ring`` —
    the IPv4 without the guard («Один» goes round it, Р-25); files, QR, the window, the bot — never ``sub``."""
    els = items_of(st, m, auto, dark)
    host = els[0]
    v4 = [host] + [e for e in els[1:] if e["fam"] == 4 and e["acts"]][:V4_MAX - 1]
    v6 = [e for e in els[1:] if e["fam"] == 6 and e["acts"]][:V6_MAX]
    warn = []
    if len(v4) > 1 and host["ip"] is None and host["name"] and _host_dns(st) is None:
        warn.append("dns_unknown")
    nets = [addresses.net64(e["ip"]) for e in v6]
    if len(nets) != len(set(nets)):
        warn.append("same64")
    out = {"host": host, "v4": v4, "v6": v6, "warn": warn}
    gone = [e for e in els[1:] if e["why"] == "dark"]
    if gone:
        out["dark"] = gone
    r = rotate_of(st, now) if sub else None
    if r is not None:
        out["epoch"] = r["epoch"]
        out["_ring"] = [host] + [e for e in els[1:] if e["fam"] == 4 and (e["acts"] or e["why"] == "dark")][:V4_MAX - 1]
    return out


def raw_pool(st, m, p):
    """The pool without the guard «замолчал» (Ш9) next to the pool ``p`` of the giving: ``p`` itself when the guard
    takes nothing out of it (a stand-in for ``give.pool`` without ``auto`` — a test, a later version — acts too)."""
    return p if "dark" not in p else pool(st, m, auto=False)


def _pool(st, m):
    """``pool`` for the readers below, whose parameter ``pool=`` hides the function. Looked up at the call, so a
    stand-in for ``give.pool`` (a test, a later version) acts inside this module too."""
    return pool(st, m)


def role(st, m, ip):
    """The role of ``ip`` (canonical) by the table of SPEC-R4 §3.1 — of the record: «give» | «reserve» | «off». The
    address for devices (and an IPv4 of the A records of its domain) — «give» while it takes connections."""
    f = fam(ip)
    acc = _accepts4(st, ip) if f == 4 else _accepts6(st, ip)
    if not acc:
        return "off"
    if is_host(st, ip):
        return "give"
    return "give" if any(it["ip"] == ip for it in items_raw(st)) else "reserve"


def is_host(st, ip):
    """``ip`` is the address for devices: ``gateway.host`` itself or an IPv4 of the A records of its domain."""
    host = canon(model.public_host(st).strip())
    return ip == host or ip in (_host_dns(st) or set())


# ── пользователи и устройства ───────────────────────────────────────────────

def user4(p, md, uid):
    """The IPv4 element of the user ``uid``: «one», «all» — the host; «mix» — HRW among ``v4`` (sticky by user). A pool
    of the subscription in the epoch ``e`` ≥ 1 of the rotation (Ш10, Р-25): «mix» — HRW with the salt ``uid|r<e>``;
    «one» — the address ``e % len`` of the ring without the guard (``_ring``: ``len`` never jumps for the guard), one
    the guard took out — the next by number; «all» — no rotation."""
    e = p.get("epoch") or 0
    if md == "one" and e >= 1:
        return _one_of(p, e)
    if md != "mix" or len(p["v4"]) < 2:
        return p["host"]
    from .exits import hrw
    return hrw(str(uid or "") if e < 1 else "%s|r%d" % (uid or "", e), p["v4"]) or p["host"]


def _one_of(p, e):
    """«Один адрес» in the epoch ``e`` (Р-25): ``_ring[e % len]``, else the next given one by number (the host — always)."""
    ring = p.get("_ring") or p["v4"]
    given = dict((x["id"], x) for x in p["v4"])
    i = e % len(ring)
    for k in range(len(ring)):
        el = given.get(ring[(i + k) % len(ring)]["id"])
        if el is not None:
            return el
    return p["host"]


def user6(p, uid):
    """The IPv6 element of the user ``uid`` (HRW among ``v6``), None — no IPv6 given."""
    if not p["v6"]:
        return None
    from .exits import hrw
    return hrw(str(uid or ""), p["v6"])


def _levels(st, p=None):
    """({uid: own of the user}, {uid: own of the group of the user}) — once per pool (``p["_lv"]``): a build of the
    subscription asks it for every device (REV-3317-Sh1 придирка 5)."""
    if p is not None and "_lv" in p:
        return p["_lv"]
    from . import ugroups
    users = dict((u.get("id"), own(u)) for u in model.users(st))
    groups = {}
    for g in ugroups.load(st):
        for uid in g.get("users") or []:
            groups.setdefault(uid, own(g))                # a user in two groups — the first one (as group_of_user)
    lv = (users, groups)
    if p is not None:
        p["_lv"] = lv
    return lv


def _chain(st, device, p=None):
    """[(level, own)] from the device up to the group of its user (the server is the caller's last step)."""
    users, groups = _levels(st, p)
    out = [("device", own(device))]
    uid = (device or {}).get("user")
    if uid in users:
        out.append(("user", users[uid]))
        if uid in groups:
            out.append(("ugroup", groups[uid]))
    return out


def v6_of(st, device, pool=None):
    """«Строки IPv6» of ``device`` -> {"value": "on"|"off", "level": the level it comes from}."""
    for level, o in _chain(st, device, pool):
        if "v6" in o:
            return {"value": o["v6"], "level": level}
    return {"value": v6_server(st)[0], "level": "server"}


def _member(p, n):
    if n is None:
        return None
    return next((e for e in p["v4"] + p["v6"] if e["n"] == n), None)


def _dark_n(p, level, tok):
    """The pin ``tok`` of ``level`` leads to an address the guard took out (Ш9, REV З-4: ``why`` "dark", not
    ``pin_off``: the push of the guard tells it, once)."""
    if not tok.startswith("n:"):
        return False
    el = next((e for e in p.get("dark") or () if e["n"] == int(tok[2:])), None)
    return el is not None and (el["fam"] == 4 or level == "device")


def _pin_el(p, level, tok):
    """The element a token of ``level`` leads to now, None — it does not act (an IPv6 pinned above the device — never)."""
    if tok == "host":
        return p["host"]
    el = _member(p, int(tok[2:]))
    if el is not None and el["fam"] == 6 and level != "device":
        return None
    return el


def pin_el(st, m, level, tok, pool=None):
    """The element the pin ``tok`` (a token ``own`` let through) of ``level`` leads to now; None — it does not act.
    The card of the levels (``cfg._addr_card``, lane Б) asks it: the card and ``pin_of`` share one rule
    (REV-3317-Sh3 З1)."""
    return _pin_el(_pool(st, m) if pool is None else pool, level, tok)


def pin_of(st, m, device, pool=None, kind=None):
    """The pin acting for ``device`` -> {"el": el|None, "level", "tok", "why": None|"pin_off"|"dark"}: the first level
    of the chain whose token acts; a level whose token does not act — ``why`` "pin_off" (an address the guard took out
    — "dark", Ш9) and the next one up. ``kind`` — skip a pinned IPv6 the protocol does not take (``takes``: v6_kind,
    route_only) — then the IPv4 by the general rule."""
    p = _pool(st, m) if pool is None else pool
    why = None
    for level, o in _chain(st, device, p):
        tok = o.get("pin")
        if not tok:
            continue
        el = _pin_el(p, level, tok)
        if el is None:
            why = why or ("dark" if _dark_n(p, level, tok) else "pin_off")
            continue
        if kind and el["fam"] == 6 and takes(st, m, kind, el, p) in ("v6_kind", "route_only"):
            continue
        return {"el": el, "level": level, "tok": tok, "why": why}
    return {"el": None, "level": None, "tok": None, "why": why}


def _with(el, by, why):
    out = dict(el)
    out["by"], out["why"] = by, why
    return out


def endpoint(st, m, device, kind, pool=None):
    """The address of the file, the QR, the window, the bot, ``/p/`` and of a line «как выдача» of ``device`` ×
    ``kind``: the pin (device → user → group) → the mode of the server; the protocol does not take it (§4 of the
    contract) — the address for devices. -> el + {"by": "pin"|"one"|"mix"|"all"|"host", "why": None|code}.
    ``kind`` None — no table of the protocols (the address of the level: «сейчас», ``changes.addr``)."""
    p = _pool(st, m) if pool is None else pool
    host = p["host"]
    if kind and kind not in model.INBOUND_KINDS:
        return _with(host, "host", None)
    code = _kind_host(st, m, kind, p) if kind else None
    if code is not None:
        return _with(host, "host", code)
    pin = pin_of(st, m, device, p, kind)
    if pin["el"] is not None:
        el, by = pin["el"], "pin"
    else:
        md = mode(st)
        el, by = user4(p, md, (device or {}).get("user")), md
    why = pin["why"]
    if kind and not el["host"]:
        code = takes(st, m, kind, el, p)
        if code is not None:
            return _with(host, "host", code)
    return _with(el, by, why)


def _general(st, m, device, kind, p):
    """The IPv4 by the general rule (the pins of IPv4 above the device, then the mode) — the second line of a device
    with a pinned IPv6 (SPEC-R4 §4.3: a subscription without IPv4 never happens)."""
    d = dict(device or {})
    o = own(d)
    if o.get("pin", "").startswith("n:") and (_member(p, int(o["pin"][2:])) or {}).get("fam") == 6:
        d["cfg"] = dict(d.get("cfg") or {}, addr=dict(o, pin=None))
    return endpoint(st, m, d, kind, p)


def lines(st, m, device, addr, kind, pool=None):
    """A row of a recipe ``addr`` unfolded into addresses -> [(el, why)] (§3.2 of the contract); every ``el`` carries
    ``by``. Never empty."""
    p = _pool(st, m) if pool is None else pool

    def main(why=None):
        ep = endpoint(st, m, device, kind, p)
        if ep["fam"] == 6 and ep["by"] == "pin":
            rest = _general(st, m, device, kind, p)
            out = [(ep, why if why is not None else ep["why"])]
            if rest["id"] != ep["id"]:
                out.append((rest, rest["why"]))
            return out
        w = why if why is not None else ep["why"]
        if ep["by"] == "all":
            els = [_with(e, "all", None) for e in _by_num(p["v4"]) if takes(st, m, kind, e, p) is None]
            return [(els[0], w)] + [(e, None) for e in els[1:]]
        return [(ep, w)]

    if addr in (None, "main"):
        return main()
    if addr in ("host", "domain"):
        return [(_with(p["host"], "host", None), None)]
    if addr == "ip":
        code = _kind_host(st, m, kind, p)
        if code is not None:
            return [(_with(p["host"], "host", code), code)]
        ep = endpoint(st, m, device, kind, p)
        if ep["ip"] is not None and ep["fam"] == 4:
            return [(ep, ep["why"])]
        ip_v4 = [e for e in _by_num(p["v4"]) if e["ip"] is not None and takes(st, m, kind, e, p) is None]
        if ip_v4:
            chosen = user4({"v4": ip_v4, "host": ip_v4[0], "salt": p.get("salt", "")}, mode(st),
                           (device or {}).get("user"))
            return [(_with(chosen, "ip", ep["why"]), ep["why"])]
        dns = sorted(_host_dns(st) or ())
        if dns:
            reg = nums(st)
            ip0 = dns[0]
            el = _el(num_of(st, ip0, reg), 4, ip0, None, ip0, False)
            if takes(st, m, kind, el, p) is None:
                return [(_with(el, "ip", None), None)]
        if m is not None:
            from . import mip
            v = mip.view(m)
            pub = (v or {}).get("pub") or {}
            for ip0 in sorted(pub):
                if fam(ip0) == 4 and mip.route_ok(v, pub[ip0]) is True:
                    reg = nums(st)
                    el = _el(num_of(st, ip0, reg), 4, ip0, None, ip0, False)
                    if takes(st, m, kind, el, p) is None:
                        return [(_with(el, "ip", None), None)]
        return main()
    if isinstance(addr, str) and re.fullmatch(r"n:[1-9][0-9]{0,3}", addr):
        n = int(addr[2:])
        el = _member(p, n)
        if el is None:
            return main(_why_n(st, m, n))
        code = takes(st, m, kind, el, p) if not el["host"] else None
        if code is not None:
            return main(code)
        return [(_with(el, None, None), None)]
    if addr == "all":
        cands = _by_num(p["v4"]) + (_by_num(p["v6"]) if v6_of(st, device, p)["value"] == "on" else [])
        out, why = [], None
        for e in cands:
            code = takes(st, m, kind, e, p) if not e["host"] else None
            if code is None:
                out.append((_with(e, None, None), None))
            else:
                why = why or code
        if why is not None and out:
            out[0] = (out[0][0], why)
        return out or [(_with(p["host"], "host", why), why)]
    if addr == "v6":
        el = _v6_dev(st, m, device, p)
        if el is None:
            return main("no_v6")
        code = takes(st, m, kind, el, p)
        if code is not None:
            return main("v6_kind" if code == "v6_kind" else code)
        return [(_with(el, None, None), None)]
    return main("next_version")


def _by_num(els):
    host = [e for e in els if e["host"] and e["n"] is None]
    return host + sorted((e for e in els if not (e["host"] and e["n"] is None)), key=lambda e: e["n"] or 0)


def _why_n(st, m, n):
    """Why the row ``n:<N>`` is on the given address: no such number — addr_none; gone from the machine — addr_gone;
    else (reserve, off, no route…) — addr_off."""
    ip = ip_of(st, n)
    if ip is None:
        return "addr_none"
    el = next((e for e in items_of(st, m) if e["ip"] == ip), None)
    if el is not None and el["why"] == "gone":
        return "addr_gone"
    if el is not None and el["why"] == "dark":
        return "dark"                                   # Ш9: the guard took it out (its push tells it, REV З-4)
    return "addr_off"


def _v6_dev(st, m, device, p):
    """The IPv6 of the device: its own pinned IPv6 (device level only), else the user's (HRW)."""
    tok = own(device).get("pin")
    if tok and tok.startswith("n:"):
        el = _member(p, int(tok[2:]))
        if el is not None and el["fam"] == 6:
            return el
    return user6(p, (device or {}).get("user"))


def twin(st, m, device, kind, pool=None):
    """The IPv6 twin of a row whose addresses are IPv4 only (SPEC-R4 §4.3) -> (el|None, why)."""
    p = _pool(st, m) if pool is None else pool
    v6 = v6_of(st, device, p)
    if v6["value"] != "on":
        return None, None
    el = _v6_dev(st, m, device, p)
    if el is None:
        return None, ("no_v6" if v6["level"] != "server" else None)
    code = takes(st, m, kind, el, p)
    if code is not None:
        return None, code
    return _with(el, None, None), None


# ── что берёт протокол (SPEC-R4 §3.8) ───────────────────────────────────────

def _ctx(st, m, p):
    """What the table of the protocols needs, once per pool."""
    if p is not None and "_k" in p:
        return p["_k"]
    from . import mip, registry
    k = {"tls": False, "hy2dom": False, "reply": set(), "ocdom": False, "src6": addresses.route6_src(m)}
    try:
        k["tls"] = registry.get("vless") is not None and registry.get("vless").security(st) == "tls"
    except Exception:                                   # noqa: BLE001 — not known: Reality
        pass
    try:
        k["hy2dom"] = registry.get("hy2") is not None and registry.get("hy2").cert_mode(st) == "domain"
    except Exception:                                   # noqa: BLE001
        pass
    try:
        k["reply"] = set(kd for kd, _ in mip.reply_kinds(st))
    except Exception:                                   # noqa: BLE001
        pass
    try:
        from kaskad.site import model as smodel
        k["ocdom"] = bool(smodel.use_for(st, "ocserv"))
    except Exception:                                   # noqa: BLE001
        pass
    k["tt6"] = False                                    # TrustTunnel listens on [::] (стык С-1, SPEC-TT §4.4)
    try:
        from .inbounds import tt as ttin
        k["tt6"] = bool(ttin.ipv6_on())
    except Exception:                                   # noqa: BLE001 — not known: IPv4 only (0.0.0.0)
        pass
    if p is not None:
        p["_k"] = k
    return k


def _kind_host(st, m, kind, p=None):
    """The protocol takes the address for devices only (a certificate on the address or the domain) -> code | None."""
    k = _ctx(st, m, p)
    if kind == "vless" and k["tls"]:
        return "tls_name"
    if kind == "hy2" and k["hy2dom"]:
        return "hy2_domain"
    if kind in CERT_KINDS or (kind == "ocserv" and k["ocdom"]) or kind not in model.INBOUND_KINDS:
        return "cert_host"
    return None


def takes(st, m, kind, el, pool=None):
    """None — ``kind`` takes the address of ``el``; else the code why not (§4 of the contract). The address for devices
    is always taken."""
    p = pool
    if el is None or el.get("host"):
        return None
    if kind is None:
        return None
    code = _kind_host(st, m, kind, p)
    if code is not None:
        return code
    k = _ctx(st, m, p)
    if kind in k["reply"]:
        return None if el["fam"] == 6 and el["ip"] == k["src6"] else "route_only"
    if el["fam"] == 6 and kind in NO_V6_KINDS:
        return "v6_kind"
    if el["fam"] == 6 and kind == "tt" and not k["tt6"]:   # SPEC-TT §4.4: IPv6 only while it listens on [::]; its
        return "v6_kind"                                # HTTP/3 link takes the address for devices alone (tt.py)
    return None


def notes(st, m, pool=None):
    """The warnings of a write of the give said in words (``set_role``, ``set_give``): the protocols that stay on the
    address for devices (§3.8 — VLESS TLS, Hysteria2 on the domain, OpenConnect on the domain, SSTP, IKEv2: their
    certificate is for that address or domain) while another address is given; ``dns_unknown``, ``same64``. -> [text]."""
    from . import registry
    p = _pool(st, m) if pool is None else pool
    out = []
    if len(p["v4"]) > 1 or p["v6"]:
        kinds = [k for k in model.enabled_kinds(st) if k in model.INBOUND_KINDS and _kind_host(st, m, k, p)]
        if kinds:
            out.append(tr("gw_give.why.cert_host", kinds=", ".join(registry.title(k) for k in kinds)))
    if "dns_unknown" in p["warn"]:
        out.append(tr("gw_give.warn.dns_unknown", domain=p["host"]["name"] or "—"))
    if "same64" in p["warn"]:
        out.append(tr("gw_give.warn.same64"))
    return out


def later(field):
    """A key of a later version (3.3.7.18: ``weight``, ``show``, ``fallback``; ``name`` — Ш6) in the body of a write —
    400 ``field`` «пока не поддерживается» (the routes of lane В call it). ``drop_dark`` — Ш9 (``edge.set_drop``),
    ``rotate`` — Ш10 (``mip.set_give``)."""
    from . import policy_ops as pops
    return pops.bad_field(field, tr("gw_give.err.later", field=field))


# ── проверка закрепления (SPEC-R4 §3.7) ─────────────────────────────────────

def check_pin(st, m, level, tok):
    """The write of ``pin`` of ``level`` -> [the texts to confirm] (an IPv6 at a device); refusals — KaskadError 400
    ``field`` (``data.field`` "pin", ``data.reason``)."""
    from ..errors import KaskadError, USAGE
    from . import policy_ops as pops
    if not isinstance(tok, str) or not PIN_RE.fullmatch(tok):
        raise pops.bad_field("pin")
    if tok == "host":
        return []
    n = int(tok[2:])
    ip = ip_of(st, n)
    if ip is None or role(st, m, ip) != "give":
        raise KaskadError(tr("gw_give.err.pin_none", n=n), code=USAGE, data={"field": "pin", "reason": "pin_none"})
    if fam(ip) == 6:
        if level != "device":
            raise KaskadError(tr("gw_give.err.pin6_level"), code=USAGE,
                              data={"field": "pin", "reason": "pin6_level"})
        out = [tr("gw_give.confirm.pin6")]
        row = next((a for a in (m or {}).get("addresses6") or [] if isinstance(a, dict)
                    and addresses.canon6(a.get("ip")) == ip), None)
        if row and row.get("dynamic") is True and row.get("valid_lft") is not None:
            out.append(tr("gw_give.confirm.slaac"))
        return out
    return []


# ── «Что изменится» (§8 of the contract) ────────────────────────────────────

def _who(st, d):
    u = model.find_user(st, d.get("user")) or {}
    return {"device": {"id": d.get("id"), "name": d.get("name")}, "user": {"id": u.get("id"), "name": u.get("name")}}


def _nf(el):
    return {"n": el["n"], "fam": el["fam"]}


def _file_id(rec, p):
    """The ``id`` of the address a record of ``issued.json`` names (no record, or the host's domain — the host)."""
    if rec is None or rec.get("ip") is None:
        return p["host"]["id"]
    return rec["ip"]


def changes(old, new, m, dark=None, now=None):
    """{"addr": [...], "reissue": [...]} between two states (``old`` — before the write, ``new`` — after). Р-23 (Ш9):
    a mark — only when the address of the file is neither the address of the giving now nor the one of the pool
    without the guard (what the guard takes out never marks a file); ``dark`` — (before, after) maps of ``edge.dark``
    («Вернуть»), None — the file of the guard on both sides. ``addr`` — by the pool of the subscription (Ш10: the
    epoch of the rotation at ``now``), ``reissue`` — by the pool of the files (Р-24: the epoch never marks a file)."""
    from . import issued
    d_old, d_new = dark if dark is not None else (None, None)
    po = pool(old, m) if d_old is None else pool(old, m, dark=d_old)
    pn = pool(new, m) if d_new is None else pool(new, m, dark=d_new)
    ro, rn = raw_pool(old, m, po), raw_pool(new, m, pn)
    so = po if rotate_raw(old) is None else pool(old, m, dark=d_old, sub=True, now=now)
    sn = pn if rotate_raw(new) is None else pool(new, m, dark=d_new, sub=True, now=now)
    doc = issued.load()
    olds = dict((d.get("id"), d) for d in model.devices(old))
    addr, reissue = [], []
    for d in model.devices(new):
        od = olds.get(d.get("id")) or d
        b, a = endpoint(old, m, od, None, so), endpoint(new, m, d, None, sn)
        if b["id"] != a["id"]:
            addr.append(dict(_who(new, d), before=_nf(b), after=_nf(a)))
        kinds, hard = [], False
        for kind in d.get("access") or []:
            fid = _file_id(issued.of(new, d.get("id"), kind, doc), po)
            if fid in (endpoint(new, m, d, kind, pn)["id"], endpoint(new, m, d, kind, rn)["id"]):
                continue
            was = fid in (endpoint(old, m, od, kind, po)["id"], endpoint(old, m, od, kind, ro)["id"])
            was_hard = not was and not _accepted(old, m, fid, po)
            now_hard = not _accepted(new, m, fid, pn)
            if was or (now_hard and not was_hard):      # a new mark, or a soft one turning hard
                kinds.append(kind)
                hard = hard or now_hard
        if kinds:
            reissue.append(dict(_who(new, d), kinds=kinds, hard=hard))
    return {"addr": addr, "reissue": reissue}


def _accepted(st, m, fid, p):
    """The address ``fid`` (an IP or the host's ``id``) still takes connections in ``st`` (and is on the machine)."""
    if fid == p["host"]["id"]:
        return True
    if fam(fid) == 4:
        from . import mip
        v = mip.view(m) if m is not None else None
        return _accepts4(st, fid) and (v is None or mip.local_of(st, v, fid) is not None)
    if not _accepts6(st, fid):
        return False
    return m is None or any(addresses.canon6(a.get("ip")) == fid for a in (m or {}).get("addresses6") or []
                            if isinstance(a, dict))


# ── смена адреса раз в N дней (Ш10, SPEC-IP2 §4.3) ─────────────────────────

def movers(old, new, m, po, pn):
    """The users with a device whose address of the subscription differs between ``po`` (of ``old``) and ``pn`` (of
    ``new``) — the pins of the levels included -> {user id}."""
    olds = dict((d.get("id"), d) for d in model.devices(old))
    out = set()
    for d in model.devices(new):
        od = olds.get(d.get("id")) or d
        if endpoint(old, m, od, None, po)["id"] != endpoint(new, m, d, None, pn)["id"]:
            out.add(d.get("user"))
    return out


def _by_addr(st, p):
    """[{"n", "fam", "users"}] — the users by the IPv4 of their subscription by the general rule (as ``users`` of the
    items of ``block``), in the order of ``v4``."""
    md, cnt = mode(st), {}
    for u in model.users(st):
        el = user4(p, md, u.get("id"))
        cnt[el["id"]] = cnt.get(el["id"], 0) + 1
    return [{"n": e["n"], "fam": e["fam"], "users": cnt[e["id"]]} for e in p["v4"] if e["id"] in cnt]


def rotate_why(st, m):
    """Why the rotation does not move anyone (the line of the page and of the write): "mode_all" — «Все списком» gives
    every address (Р-25); "one_address" — one IPv4 to give (the pool without the guard); None — it acts."""
    if mode(st) == "all":
        return "mode_all"
    return "one_address" if len(pool(st, m, auto=False)["v4"]) < 2 else None


def preview(st, m, now=None):
    """The users by the addresses of their subscription now and from the next boundary -> {"every_d", "epoch",
    "next_at", "now": [{"n", "fam", "users"}], "next": [...], "move": users whose subscription moves at ``next_at``
    (the pins included)} | None — no rotation."""
    r = rotate_of(st, now)
    if r is None:
        return None
    a = pool(st, m, sub=True, now=now)
    b = pool(st, m, sub=True, now=r["next_at"])
    return dict(r, now=_by_addr(st, a), next=_by_addr(st, b), move=len(movers(st, st, m, a, b)))


def _rotate_block(st, m, seen, now=None):
    """(``rotate``, ``next``) of the page: ``rotate`` — {"every_d", "epoch", "next_at", "acts", "why", "done"} | None
    (off); ``done`` — «переход завершён» after a boundary (epoch ≥ 1): everyone who fetched since 3.3.7.17 has the
    addresses the body has now (``seen``: ``fresh == total``), None — not known; ``next`` — {"at", "move", "users"} of
    ``preview`` while it acts."""
    r = rotate_of(st, now)
    if r is None:
        return None, None
    why = rotate_why(st, m)
    done = None
    if why is None and r["epoch"] >= 1 and isinstance(seen, dict) and seen.get("total"):
        done = seen.get("fresh") == seen["total"]
    nxt = None
    if why is None:
        pv = preview(st, m, now)
        nxt = {"at": pv["next_at"], "move": pv["move"], "users": pv["next"]}
    return dict(r, acts=why is None, why=why, done=done), nxt


# ── страница «Адреса» (§9 of the contract) ──────────────────────────────────

def block(st, m, doc=None):
    """The block ``give`` of ``GET /api/gw/addresses``."""
    from . import issued, ugroups
    p = pool(st, m)
    ps = pool(st, m, sub=True)                          # Ш10: the users — by their subscription (the epoch)
    md = mode(st)
    users = {}
    for u in model.users(st):
        for el in (user4(ps, md, u.get("id")), user6(ps, u.get("id"))):
            if el is not None:
                users[el["id"]] = users.get(el["id"], 0) + 1
    pins = {}
    objs = list(model.users(st)) + list(model.devices(st)) + list(ugroups.load(st))
    for o in objs:
        tok = own(o).get("pin")
        if tok:
            pins[tok] = pins.get(tok, 0) + 1
    fdoc = issued.load()
    items = []
    for e in items_of(st, m):
        tok = "host" if e["host"] else ("n:%d" % e["n"] if e["n"] else None)
        files = issued.devices_on(st, e["ip"], host=e["host"], doc=fdoc) if e["ip"] or e["host"] else []
        row = {"n": e["n"], "fam": e["fam"], "ip": e["ip"], "acts": e["acts"], "why": e["why"],
               "users": users.get(e["id"], 0) if e["acts"] else 0,
               "pinned": pins.get(tok, 0) + (pins.get("n:%d" % e["n"], 0) if e["host"] and e["n"] else 0),
               "files": len(files)}
        if e["host"]:
            row["client"] = True
            if e["name"]:
                row["host"] = e["name"]
        items.append(row)
    v6, v6_src = v6_server(st)
    h = p["host"]
    seen = None
    try:
        from . import subseen                           # lane Б (Ш4): «Забрали новое»
        seen = subseen.stats(st)
    except ImportError:
        seen = None
    out = {"mode": md, "mode_src": mode_src(st), "v6": v6, "v6_src": v6_src,
           "host": {"n": h["n"], "fam": h["fam"], "ip": h["ip"], "host": h["name"]},
           "warn": list(p["warn"]), "items": items, "seen": seen}
    out["rotate"], out["next"] = _rotate_block(st, m, seen)
    out.update(_guard_block(st, m))
    return out


def _guard_block(st, m):
    """The guard «замолчал» on the page (Ш9, SPEC-IP2 §4.2): ``drop_dark`` — «Убирать замолчавшие»; ``dark`` — the
    addresses it took out [{n, since}] (while ``drop_dark`` is off — those it would take out); ``quiet`` — not judged
    until [{n, until}] (Р-35); ``learn`` — {n: days} it still learns; ``noise`` — no lists of Russia: it sees the
    scanners too (Р-26). No guard in this tree — the keys of a guard that is on and knows nothing."""
    out = {"drop_dark": True, "dark": [], "quiet": [], "learn": {}, "noise": False}
    try:
        from . import edge
    except ImportError:
        return out
    try:
        out["drop_dark"] = edge.drop_on(st)
        doc = edge.load_doc()
        reg = nums(st)
        floor = set(e["ip"] for e in items_of(st, m, dark=edge.dark(doc)) if e["fam"] == 6 and e["acts"]) \
            if out["drop_dark"] else set()
        for ip, e in sorted(edge.dark(doc).items(), key=lambda x: (num_of(st, x[0], reg) or 0, x[0])):
            if not is_host(st, ip):
                row = {"n": num_of(st, ip, reg), "since": e["since"]}
                if ip in floor:
                    row["last6"] = True                 # Ш10 (_floor6): the last IPv6 — given all the same
                out["dark"].append(row)
        for ip, q in sorted(edge.quiet(doc).items(), key=lambda x: (num_of(st, x[0], reg) or 0, x[0])):
            out["quiet"].append({"n": num_of(st, ip, reg), "until": q["until"]})
        for ip in sorted(doc["seen"]):
            n, left = num_of(st, ip, reg), edge.learn(ip, doc=doc)
            if n is not None and left:
                out["learn"][str(n)] = left
        if doc["seen"]:
            from . import net
            out["noise"] = net.ru_wanted() == 0
    except Exception:                                   # noqa: BLE001 — the page of the addresses never fails for it
        pass
    return out
