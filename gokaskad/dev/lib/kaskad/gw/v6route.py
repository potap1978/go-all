"""V6T, step V2 — the routing of IPv6 of the devices and its watchdog (k3/handoff/SPEC-V6T-2026-11-02.md §4
«Маршрутизация», И-6, С-5).

While IPv6 of the devices is on (``v6net.on``), three ``ip -6 rule`` in the block of pinned prefs of the gateway (the
one of IPv4, gw/net.py «F1»: RULE_HOME 4000, the same slots) and two routes::

    <block>+1: to P::/48 lookup main                        replies to the devices, the node's way to them
    <block>+3: fwmark 0x300/0xff00 lookup 200               the exits of xray: TPROXY6 to [::1] (gw_tun6)
    <block>+4: from P::/48 fwmark 0x0/0xffff lookup 199     an UNMARKED packet of a device ...
    local ::/0 dev lo table 200 · unreachable default table 199      ... never leaves the node (the kill switch, И-6)

No 0x200 rule (<block>+2, «по соединениям»: ``tproxy-in`` has no twin, П-2) and no <block>+0 (the replies of the
legs: IPv6 never goes through a leg of AmneziaWG). <block>+2 holds ``from <the prefix of the capture of V0> fwmark
0x0/0xffff lookup 199`` instead when V6T has a prefix of its own (``cap_of``): forwarding on, the kernel no longer drops
a packet of the capture by itself. 0x201 («напрямую») goes by main; 0x2fc («IPv6 закрыт») has no rule —
gw_fwd6 rejects it. The pinning is the one of IPv4 (``net.block_start``): the block stays at RULE_HOME, a foreign rule
standing inside its prefs moves it right above, a foreign rule that decides one of our classes — asked through kgw0,
``ip -6 route get … iif kgw0 [mark M]``; wg-quick puts ``not fwmark 51820`` for IPv6 as well, and a rule without a pref
lands right above our first one — moves it above every foreign rule; back towards RULE_HOME when they go. A route of
IKEv2's pool of IPv6 is not needed, as for IPv4: the policies of IPsec take the packets to its leases, rule +1 finds
main for the replies.

Order of the switch-on (``ensure``): the record of the system values first (``v6sys.record`` — before ANY change: a
run cut short leaves the mark ``remove`` finds), the kill route, the rules, the local route, the ip6tables twins
(compat), and only then forwarding with accept_ra before it (``v6sys.apply``). No kill switch (table 199 of IPv6 has
someone else's routes, a rule refused) — no forwarding. A failure here never stops IPv4: ``ensure`` called by
``net.ensure_routing`` tells it in the log once and returns; the minute watchdog (``check``, one line in netcheck.py)
reports it and repairs. ``raising`` (V5, the switch) raises instead.

Off — no ``gateway.v6``, ``on = false``, the record of another server, no IPv6 in the kernel — and no record
(``v6sys.recorded``): not one command runs, byte for byte as before V2 (И-5). Off with the record: what is left goes —
``remove`` (forwarding back first, then the rules, the routes, the twins, the services of IPv6 DNS) and
``v6sys.restore`` (the files, the record last). The same two run from ``net.remove_routing`` and
``net.release_networkd`` (gw disable, net teardown, purge — before /etc/kaskad/gw goes, С-5).

    ensure(runner, st, raising=False) -> [changes]     problems(runner, st) -> [(area, text)]
    remove(runner) -> [changes]                       check(st, runner, repair=False, log=None) -> [problem]
    preflight(runner) -> [text]                       what stands in the way of the switch-on (V5)
"""

import ipaddress
import os
import re

from .. import compat, nft, util
from ..errors import KaskadError
from ..i18n import tr
from . import exits, model, net, v6cap, v6net, v6sys
from . import sys as gsys

SLOTS6 = (("base", 1), ("vless", 3), ("kill", 4))         # offsets in the block of net.SLOTS
OFF6 = dict(SLOTS6 + (("cap", 2),))                         # «cap»: the kill switch of the capture of V0 (below)
SPAN6 = net.LEG_SLOT0 + 1                                   # = net._span([]): the block of IPv4 without legs
PROBE_DST6 = "2606:4700:4700::1111"                         # «an external address» (as addresses.PROBE_DST6)
PROBE_NET6 = 0xffff                                         # P:ffff::/64: no pool there (N <= 255 -> P:NN00::/64)
VLESS6 = ["fwmark", "0x%x/0xff00" % exits.VLESS_MARK_BASE, "lookup", str(net.ROUTE_TABLE)]
KINDS = {"route": "gw_ip6_route", "sys": "gw_ip6_sys", "compat": "gw_ip6_compat", "conflict": "gw_ip6_conflict"}
LEFT = "gw_ip6_left"
_RULE_LINE = re.compile(r"^(\d+):\s+(.*?)\s*$")
_RX_PROTO = re.compile(r" proto \S+$")
_RX_BASE6 = re.compile(r"^(?:from all )?to (\S+) lookup main$")
_RX_VLESS6 = re.compile(r"^(?:from all )?fwmark 0x%x/0xff00 lookup %d$" % (exits.VLESS_MARK_BASE, net.ROUTE_TABLE))
_RX_KILL6 = re.compile(r"^from (\S+) fwmark 0(?:x0+)?/0xffff lookup %d$" % net.KILL_TABLE)
_RX_LOOKUP = re.compile(r"\b(?:lookup|table) (\S+)")
_TOLD = {"err": None}                                       # the last failure ``ensure`` wrote to the log


def _run(runner, argv):
    res = runner.run(argv)
    if not res.ok:
        raise KaskadError("%s: %s" % (" ".join(argv), (res.err or res.out or "").strip()[:200] or "rc %s" % res.rc))
    return res


def cap_of(pfx):
    """The prefix of the capture of V0 (``v6cap``) when it is not the one of V6T (a prefix of one's own): its devices
    (OpenConnect/IKEv2 excluded by ``off``) keep it, and once forwarding is on an unmarked packet of theirs needs the
    same kill switch — the kernel no longer drops it by itself. None — the same prefix or no capture."""
    c = v6cap.prefix() if pfx and v6cap.on() else None
    return c if c and c != pfx else None


def slots(pfx):
    """[(slot, offset)] of the block: the three, and «cap» at offset 2 (free in IPv6: no 0x200) when ``cap_of``."""
    return list(SLOTS6) + ([("cap", OFF6["cap"])] if cap_of(pfx) else [])


def args6(slot, pfx):
    """``ip -6 rule`` selector + action of one of our rules."""
    if slot == "base":
        return ["to", pfx, "lookup", "main"]
    if slot == "vless":
        return list(VLESS6)
    if slot == "cap":
        pfx = cap_of(pfx)
    return ["from", pfx, "fwmark", "0x0/0xffff", "lookup", str(net.KILL_TABLE)]


def _lookup(text):
    m = _RX_LOOKUP.search(text)
    return m.group(1) if m else None


def _classify(text, pfx, mine, cap=None):
    """(id, args) of one of our rules — a slot or ``stale:<slot>:<prefix>`` (a prefix of IPv6 of the devices used
    before) — or None: a foreign rule (``to <a ULA>/48 lookup main`` of a prefix we never used is someone's own)."""
    t = _RX_PROTO.sub("", text)
    if _RX_VLESS6.match(t):
        return "vless", list(VLESS6)
    m = _RX_KILL6.match(t)
    p = v6sys.ula48(m.group(1)) if m else None
    if p:
        return ("kill" if p == pfx else "cap" if p == cap else "stale:kill:" + p), args6("kill", p)
    m = _RX_BASE6.match(t)
    p = v6sys.ula48(m.group(1)) if m else None
    if p and p in mine:
        return ("base" if p == pfx else "stale:base:" + p), args6("base", p)
    return None


def view(runner, pfx=None, known=()):
    """``ip -6 rule show`` split the way of ``net.rule_view`` (``net.block_start`` takes it): {"lines", "ours": [{"i",
    "pref", "id", "args", "text"}], "foreign": [{"i", "pref", "text"}] (the «local» rule at 0 left out), "legs": [],
    "anchor"}. ``pfx`` None — no current prefix (``remove``): every rule of ours is stale. ``known`` — the prefixes
    used before (the record); the prefix of a kill switch there counts too."""
    res = runner.run(["ip", "-6", "rule", "show"])
    lines = []
    for ln in (res.out if res.ok else "").splitlines():
        m = _RULE_LINE.match(ln.strip())
        if m:
            lines.append((int(m.group(1)), " ".join(m.group(2).split())))
    mine = set(p for p in known if p) | ({pfx} if pfx else set())
    for _, t in lines:
        m = _RX_KILL6.match(_RX_PROTO.sub("", t))
        p = v6sys.ula48(m.group(1)) if m else None
        if p:
            mine.add(p)
    out = {"lines": lines, "ours": [], "foreign": [], "legs": [], "anchor": None}
    cap = cap_of(pfx)
    for i, (pref, text) in enumerate(lines):
        got = _classify(text, pfx, mine, cap)
        if got is not None:
            out["ours"].append({"i": i, "pref": pref, "id": got[0], "args": got[1], "text": text})
        elif not (pref == 0 and _lookup(text) == "local"):
            out["foreign"].append({"i": i, "pref": pref, "text": text})
    for slot in ("kill", "vless", "cap", "base"):
        prefs = [r["pref"] for r in out["ours"] if r["id"] == slot]
        if prefs:
            out["anchor"] = min(prefs) - OFF6[slot]
            break
    return out


def plan(v, pfx, start):
    """(adds [(pref, slot, args)], deletions [our rule dicts]) that put our rules into the block at ``start``."""
    want = [(start + off, slot, args6(slot, pfx)) for slot, off in slots(pfx)]
    have = set((r["pref"], r["id"]) for r in v["ours"])
    keep = set((p, s) for p, s, _ in want)
    return [w for w in want if (w[0], w[1]) not in have], [r for r in v["ours"] if (r["pref"], r["id"]) not in keep]


def place(runner, pfx, v=None, hijacked=None):
    """The rules into their block: the missing and the moved ones FIRST, then the copies at other prefs and the rules of
    a former prefix go (no moment without the kill switch). Returns the list of changes; raises KaskadError."""
    v = view(runner, pfx) if v is None else v
    start = net.block_start(v, bool(hijacked))
    adds, dels = plan(v, pfx, start)
    done = []
    for pref, _, args in adds:
        _run(runner, ["ip", "-6", "rule", "add", "pref", str(pref)] + args)
        done.append("ip -6 rule %d %s" % (pref, " ".join(args)))
    for r in dels:
        if runner.run(["ip", "-6", "rule", "del", "pref", str(r["pref"])] + r["args"]).ok:
            done.append(tr("gw_v6route.removed", pref=r["pref"], text=r["text"]))
    if hijacked and done:
        with util.journal_lang():
            line = tr("gw_v6route.raised", hijacks="; ".join(net.hijack_text(h) for h in hijacked), start=start,
                      end=start + SPAN6 - 1)
        util.log_action(line)
    return done


def _route_ours(table, tok):
    """"local" (``local default dev lo`` of 200), "unreachable" (``unreachable default`` of 199) or None."""
    if len(tok) < 2 or tok[1] not in ("default", "::/0"):
        return None
    if table == net.ROUTE_TABLE and tok[0] == "local" and "dev" in tok[:-1] and tok[tok.index("dev") + 1] == "lo":
        return "local"
    if table == net.KILL_TABLE and tok[0] == "unreachable":
        return "unreachable"
    return None


def routes(runner):
    """{"local", "kill_route": bool, "foreign": {table: [route]}} of tables 200 and 199 of IPv6 (a table with someone
    else's routes is never written to: its packets of ours are dropped by gw_fwd6 then — fail-closed)."""
    out = {"local": False, "kill_route": False, "foreign": {}}
    for table in (net.ROUTE_TABLE, net.KILL_TABLE):
        res = runner.run(["ip", "-6", "route", "show", "table", str(table)])
        for ln in (res.out if res.ok else "").splitlines():
            tok = ln.split()
            what = _route_ours(table, tok)
            if what == "local":
                out["local"] = True
            elif what == "unreachable":
                out["kill_route"] = True
            elif tok:
                out["foreign"].setdefault(table, []).append(" ".join(tok))
    return out


def decision(runner, dst, src, iif, mark=0):
    """``ip -6 route get <dst> from <src> iif <iif> [mark M]`` -> the shape of ``net.route_decision``."""
    argv = ["ip", "-6", "route", "get", dst, "from", src, "iif", iif] + (["mark", "0x%x" % mark] if mark else [])
    res = runner.run(argv)
    if not res.ok:
        err = " ".join((res.err or res.out or "").split())
        kind = "unreachable" if "unreachable" in err.lower() else "error"
        return {"ok": False, "type": kind, "table": None, "dev": None, "text": err}
    first = (res.out or "").strip().splitlines()[0] if (res.out or "").strip() else ""
    tok = first.split()
    kind = tok[0] if tok and tok[0] in ("local", "unreachable", "blackhole", "prohibit", "throw") else "unicast"
    table = tok[tok.index("table") + 1] if "table" in tok[:-1] else "main"
    dev = tok[tok.index("dev") + 1] if "dev" in tok[:-1] else None
    return {"ok": True, "type": kind, "table": table, "dev": dev, "text": " ".join(tok)}


def _dummy_up(runner):
    res = runner.run(["ip", "-o", "link", "show", "dev", net.DUMMY])
    m = re.search(r"<([^>]*)>", res.out or "") if res.ok else None
    return bool(m and "UP" in m.group(1).split(","))


def hijacks(runner, pfx, v, busy=None):
    """Classes of our rules a FOREIGN rule decides (``net.hijacks`` for IPv6), asked through kgw0 while it is up; a
    refusal is never a hijack; a class whose table has someone else's routes is not asked (told by ``routes``)."""
    if not any(r["id"] in OFF6 for r in v["ours"]) or not _dummy_up(runner):
        return []
    busy = busy or {}
    base = int(ipaddress.IPv6Network(pfx).network_address) | (PROBE_NET6 << 64)
    src, peer = str(ipaddress.IPv6Address(base | 2)), str(ipaddress.IPv6Address(base | 3))
    asks = [("base", peer, 0, "main")]
    if net.KILL_TABLE not in busy:
        asks.append(("kill", PROBE_DST6, 0, None))
    if net.ROUTE_TABLE not in busy:
        asks.append(("vless", PROBE_DST6, exits.VLESS_MARK_BASE + 1, str(net.ROUTE_TABLE)))
    out = []
    for cls, dst, mark, want in asks:
        ours = [r["i"] for r in v["ours"] if r["id"] == cls]
        if not ours:
            continue
        d = decision(runner, dst, src, net.DUMMY, mark)
        if d["ok"] and (want is None or d["table"] != want):
            above = [f for f in v["foreign"] if f["i"] < min(ours)]
            hit = [f for f in above if _lookup(f["text"]) == d["table"]]
            out.append({"id": cls, "decision": d, "culprits": hit or above[:3]})
    return out


# ── on, off ────────────────────────────────────────────────────────────────

def _tell(e):
    """A failure of ``ensure`` called by ensure_routing: into the log once until it changes (the collector may call it
    every 10 s)."""
    if _TOLD["err"] == str(e):
        return
    _TOLD["err"] = str(e)
    with util.journal_lang():
        line = tr("gw_v6route.failed", err=e)
    util.log_action(line)


def _keep_fwd6(st):
    return isinstance(st, dict) and st.get("engine") == "nft" and nft.has_v6_forwards(st)


def ensure(runner, st, raising=False):
    """IPv6 of the devices on: the routing, the twins, the system (the order — see the top). Off: nothing without the
    record, what is left with it (preserving v6sys and compat6 when standalone IPv6 port forwards exist). Returns the
    list of changes. Raises KaskadError only with ``raising``."""
    if not v6net.on(st):
        if not v6sys.recorded():
            return []
        keep = _keep_fwd6(st)
        if keep and not (v6sys.load().get("prefixes") or []):
            return []
        return _off(runner, keep_fwd6=keep)
    try:
        done, warn = _ensure(runner, st, raising)
    except KaskadError as e:
        if raising:
            raise
        _tell(e)
        return []
    if warn is not None:
        _tell(warn)
    else:
        _TOLD["err"] = None
    return done


def _ensure(runner, st, raising):
    pfx = v6net.prefix(st)
    try:
        rec = v6sys.record(runner, pfx)             # before any change
    except KaskadError:
        v6sys.keep_ra(runner)                       # the record as it was (a new interface name refused)
        raise
    done = v6sys.keep_ra(runner)                    # Р-12 first: a step below may fail, RA must not wait for it
    r = routes(runner)
    busy = r["foreign"]
    kill = r["kill_route"]
    if not kill and net.KILL_TABLE not in busy:
        _run(runner, ["ip", "-6", "route", "add", "unreachable", "default", "table", str(net.KILL_TABLE)])
        done.append("ip -6 route unreachable default table %d" % net.KILL_TABLE)
        kill = True
    done.extend(place(runner, pfx, view(runner, pfx, rec["prefixes"])))
    if not r["local"] and net.ROUTE_TABLE not in busy:
        _run(runner, ["ip", "-6", "route", "add", "local", "::/0", "dev", "lo", "table", str(net.ROUTE_TABLE)])
        done.append("ip -6 route local ::/0 dev lo table %d" % net.ROUTE_TABLE)
    v = view(runner, pfx, rec["prefixes"])
    hij = hijacks(runner, pfx, v, busy)
    if hij:
        done.extend(place(runner, pfx, v, hij))
    warn = None
    for fn, comment in ((compat.ensure6, compat.COMMENT), (compat.ensure_in6, compat.COMMENT_IN)):
        try:
            if fn(runner):
                done.append("ip6tables %s" % comment)
        except KaskadError as e:
            warn = warn or e                        # UFW then cuts IPv6 of the devices: no leak, the watchdog tells
    if not kill:
        raise KaskadError(tr("gw_v6route.no_kill", table=net.KILL_TABLE,
                             routes=", ".join(busy.get(net.KILL_TABLE, [])[:3])))
    done.extend(v6sys.apply(runner, rec))
    if raising and warn is not None:                # after apply: the system of the node is not held by the twins
        raise warn
    return done, warn


def remove(runner, keep_fwd6=False):
    """Undo ``ensure`` (``net.remove_routing``: gw disable, net teardown, purge; the watchdog after a switch-off): the
    services of IPv6 DNS stop (V4 makes them), forwarding and accept_ra back BEFORE the kill switch goes (unless
    ``keep_fwd6`` preserves IPv6 forwarding and compat6 for standalone IPv6 port forwards), our ip -6 rules of every
    prefix used, the two routes, the ip6tables twins. Nothing without the record (И-5); the record itself stays for
    ``v6sys.restore``. Never raises."""
    if not v6sys.recorded():
        return []
    rec = v6sys.load()
    if keep_fwd6 and not (rec.get("prefixes") or []):
        return []
    done = []
    for u in v6net.DNS6_UNITS:
        if os.path.exists(gsys.unit_path(u)):
            runner.run(["systemctl", "disable", "--now", u])
            done.append(u)
    if not keep_fwd6:
        done.extend(v6sys.unforward(runner, rec)[0])
    all_clean = True
    for r in view(runner, None, rec.get("prefixes") or [])["ours"]:
        if runner.run(["ip", "-6", "rule", "del", "pref", str(r["pref"])] + r["args"]).ok:
            done.append(tr("gw_v6route.removed", pref=r["pref"], text=r["text"]))
        else:
            all_clean = False
    r = routes(runner)
    if r["local"]:
        if runner.run(["ip", "-6", "route", "del", "local", "::/0", "dev", "lo", "table",
                       str(net.ROUTE_TABLE)]).ok:
            done.append("-ip -6 route local ::/0 table %d" % net.ROUTE_TABLE)
        else:
            all_clean = False
    if r["kill_route"]:
        if runner.run(["ip", "-6", "route", "del", "unreachable", "default", "table",
                       str(net.KILL_TABLE)]).ok:
            done.append("-ip -6 route unreachable default table %d" % net.KILL_TABLE)
        else:
            all_clean = False
    removed_ipt = compat.remove_in6(runner) if keep_fwd6 else (compat.remove6(runner) + compat.remove_in6(runner))
    if removed_ipt:
        done.append("-ip6tables %s" % (compat.COMMENT_IN if keep_fwd6 else compat.COMMENT))
    if keep_fwd6 and compat.available6(runner) and compat.present_in6(runner):
        all_clean = False
    if keep_fwd6 and all_clean and rec.get("prefixes"):
        rec["prefixes"] = []
        try:
            v6sys._save(rec)
        except KaskadError:
            pass
    return done


def _off(runner, log=None, keep_fwd6=False):
    if keep_fwd6:
        return remove(runner, keep_fwd6=True)
    return remove(runner) + v6sys.restore(runner, log)


def preflight(runner):
    """What stands in the way of the switch-on (V5, before it): tables 199/200 of IPv6 with someone else's routes, an
    interface depending on RA with a name sysctl cannot carry. [] — nothing."""
    out = [tr("gw_v6route.busy", table=t, routes=", ".join(rs[:3])) for t, rs in sorted(routes(runner)["foreign"].items())]
    _, bad = v6sys.ra_ifaces(runner)
    if bad:
        out.append(tr("gw_v6sys.ifname", ifaces=", ".join(sorted(bad))))
    return out


# ── the minute watchdog (net check, netcheck.py step 7) ────────────────────

def problems(runner, st):
    """[(area, text)] of IPv6 of the devices that is on: "route" (a rule missing, stale, out of its block, decided by
    a foreign rule while the block can still go above it; a route missing), "compat" (a twin of ip6tables), "sys"
    (``v6sys.problems``) — ``ensure`` repairs them; "conflict" — a table of someone else, a foreign rule the block
    cannot rise above: told, never fought."""
    pfx = v6net.prefix(st)
    rec = v6sys.load()
    v = view(runner, pfx, rec.get("prefixes") or [])
    r = routes(runner)
    busy = r["foreign"]
    out = []
    have = set(x["id"] for x in v["ours"])
    for slot, _ in slots(pfx):
        if slot not in have:
            out.append(("route", tr("gw_v6route.missing", rule=" ".join(args6(slot, pfx)))))
    for x in v["ours"]:
        if x["id"].startswith("stale:"):
            out.append(("route", tr("gw_v6route.stale", pref=x["pref"], text=x["text"])))
    start = net.block_start(v)
    moved = sorted(set(x["id"] for x in plan(v, pfx, start)[1] if not x["id"].startswith("stale:")))
    if moved:
        out.append(("route", tr("gw_v6route.moved", ids=", ".join(moved), start=start, end=start + SPAN6 - 1)))
    if not r["kill_route"] and net.KILL_TABLE not in busy:
        out.append(("route", tr("gw_v6route.no_kill_route", table=net.KILL_TABLE)))
    if not r["local"] and net.ROUTE_TABLE not in busy:
        out.append(("route", tr("gw_v6route.no_local", table=net.ROUTE_TABLE)))
    for t, rs in sorted(busy.items()):
        out.append(("conflict", tr("gw_v6route.busy", table=t, routes=", ".join(rs[:3]))))
    hij = hijacks(runner, pfx, v, busy)
    if hij:
        area = "route" if any(plan(v, pfx, net.block_start(v, True))) else "conflict"
        out.extend((area, tr("gw_v6route.hijack", text=net.hijack_text(h))) for h in hij)
    if compat.available6(runner):
        for present, comment in ((compat.present6, compat.COMMENT), (compat.present_in6, compat.COMMENT_IN)):
            if not present(runner):
                out.append(("compat", tr("gw_v6route.compat", comment=comment)))
    out.extend(("sys", t) for t in v6sys.problems(runner, rec))
    return out


def check(st, runner, repair=False, log=None):
    """The part of IPv6 of the devices of the minute watchdog: [{"kind", "detail", "repaired", "error"?}] — kinds
    gw_ip6_route, gw_ip6_sys, gw_ip6_compat (one ``ensure`` repairs them), gw_ip6_conflict (told only), gw_ip6_left
    (switched off, the gateway off or IPv6 gone from the kernel, and the record is there: ``remove`` + ``restore``).
    Off and no record — [] with no command (И-5)."""
    log = log or (lambda kind, text: util.log_action(text))
    if not (model.enabled(st) and st.get("engine") == "nft" and v6net.on(st)):
        if not v6sys.recorded():
            return []
        keep = _keep_fwd6(st)
        if keep and not (v6sys.load().get("prefixes") or []):
            return []
        p = {"kind": LEFT, "detail": tr("gw_v6route.left"), "repaired": False}
        if repair:
            _off(runner, log=lambda text: log(LEFT + "_failed", text), keep_fwd6=keep)
            p["repaired"] = (not bool(v6sys.load().get("prefixes"))) if keep else (not v6sys.recorded())
            if p["repaired"]:
                with util.journal_lang():
                    log(LEFT, tr("gw_ops.log.repaired", detail=tr("gw_v6route.left")))
            else:
                p["error"] = tr("gw_v6route.left_stays", file=v6sys.record_path())
        return [p]
    found = problems(runner, st)
    out, texts = [], {}
    for area, text in found:
        if area != "conflict":
            texts.setdefault(KINDS[area], []).append(text)
    for kind in sorted(texts):
        out.append({"kind": kind, "detail": "; ".join(texts[kind]), "repaired": False})
    if repair and out:
        try:
            ensure(runner, st, raising=True)
        except KaskadError as e:
            for p in out:
                p["error"] = str(e)
        else:
            for p in out:
                p["repaired"] = True
                with util.journal_lang():
                    log(p["kind"], tr("gw_ops.log.repaired", detail=p["detail"]))
    for area, text in found:
        if area == "conflict":
            out.append({"kind": KINDS["conflict"], "detail": text, "repaired": False})
            if repair:
                log(KINDS["conflict"], "GW: %s" % text)
    return out
