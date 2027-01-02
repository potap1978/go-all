"""What the gateway renders from the lists and the model (docs/k3/SPEC-wave3.md §2). Pure renderers plus the copy
of xray's asset files; the gateway modules call them:

    kaskad.gw.net    ``kernel()`` — the ranges of gw_ru (with the sha256 that versions them; ``net.load_ru`` loads
                     them) and ``rd()`` — gw_rd: the addresses of the clients whose profile is ru_direct (static ones
                     of the devices, dynamic ones of IKEv2 from the hooks); ``ensure_kernel()`` — WHEN gw_ru is
                     loaded: after an update of the lists and by kaskad-gw-rules-load.timer (at boot, then every
                     5 min), never in an apply nor by the watchdog; a failed load waits BACKOFF before the next try
    kaskad.gw.dns    ``dnsmasq_lines()`` — ``address=/d/`` of the block group (ads, Windows telemetry; torrents by
                     their switch) for everybody, and — only while some client of the kernel path is ru_direct and
                     dnsmasq has nftset — ``max-cache-ttl=600`` + ``nftset=/d/4#ip#kaskad#gw_force`` (always through
                     the exit) and ``nftset=/d/4#ip#kaskad#gw_ru_dns`` (directly), one line per domain
    kaskad.gw.xray   ``sync_assets()`` copies roscomvpn-geoip.dat / roscomvpn-geosite.dat into the asset directory of
                     the gateway xray (the directory of its binary, /opt/kaskad/gw, 0755: user kaskad-xray reads them),
                     ``xray_rules()`` — rules of the SOCKS5 and VLESS users: block -> always through the exit (to the user's
                     route) -> directly (``ext:roscomvpn-geoip.dat:direct`` and the domain categories) -> the route

Fail-closed: without lists (no store, or a store without the networks) nobody is ru_direct — gw_rd is empty, no
nftset line, no direct rule of xray: everything goes by the route of the device. A profile ru_direct then
behaves as all_exit (``profile()`` tells both: what is asked and what applies). The same without the consent ⚠РФ
(``rfgate.allowed``, the second line of defence, docs/k3/SPEC-stage1-rf-mark-builtin.md §3.5, R2): a ru_direct that
reached state.json past the check of a write (a hand edit, an import in the mode ``need``, future code) applies as
all_exit. Every reader of «Russia directly» goes through ``profile()`` / ``ru_ok()`` (tests/test_rules_rf_guard.py).

Blocking is global: dnsmasq answers every client of the gateway the same way, so the switches «Реклама» and
«Торрент-трекеры и раздачи» block for every profile; xray blocks them for every SOCKS5 and VLESS user too (the same
behaviour on every inbound). «Торрент-трекеры и раздачи» also blocks the protocol itself — ``nft_bt_rules`` and the
rest of the section TORRENT-1 below. Profiles decide only «Russia directly».
"""

import hashlib
import ipaddress
import json
import os
import re
import shutil
import time

from .. import nft, paths, snapshot, util
from ..gw import model
from ..i18n import tr
from . import lists, rfgate, store, trackers

BACKOFF = (300, 900, 3600, 10800)    # s before the next load of the networks after 1, 2, 3, 4+ failures in a row
_now = time.time                     # tests patch this
SET_RU = "gw_ru"
SET_RU_DNS = "gw_ru_dns"
SET_FORCE = "gw_force"
SET_RD = "gw_rd"
SET_RU_VER = "gw_ru_ver"
MAX_CACHE_TTL = 600                  # s: dnsmasq adds to the sets only on answers of the upstream, never from its cache
GEOIP_ASSET = "roscomvpn-geoip.dat"
GEOSITE_ASSET = "roscomvpn-geosite.dat"
MANIFEST = "roscomvpn.json"
# inbounds without addresses (SOCKS5, VLESS, Hysteria2; TrustTunnel — its bridge gw-tt of xray, SPEC-TT §6.1,
# model.XRAY_BRIDGED): their clients never reach the kernel's sets
SOCKS_KINDS = model.XRAY_KINDS + model.XRAY_BRIDGED
# their inbounds in the gateway xray: the users are the device logins (Hysteria2: ``<login>.h2`` — ``xray_user``)
XRAY_PROTOCOLS = ("socks", "vless", "hysteria")
_USER = re.compile(r"^[A-Za-z0-9._@+-]{1,64}$")

_cache = {}                          # (path, signature) -> parsed ranges / domains (long-running processes)


# ── the lists and the profiles ─────────────────────────────────────────────

def version():
    return store.active()


def kernel_meta(v=None):
    """{"ready": bool, "count": ranges, "sha256": of ru4.txt or None} — without reading the ranges."""
    v = store.active() if v is None else v
    k = (v.meta.get("kernel") or {}) if v is not None else {}
    sha = v.sha256(store.RANGES) if v is not None else None
    count = k.get("ranges") if isinstance(k.get("ranges"), int) else 0
    return {"ready": bool(sha and count > 0), "count": count if sha else 0, "sha256": sha}


def ready(v=None):
    """The lists can make a client ru_direct: the networks of Russia are stored."""
    return kernel_meta(v)["ready"]


def _cached(path, parse):
    sig = snapshot.signature(path)
    if sig is None:
        return None
    key = (path, sig)
    hit = _cache.get(key)
    if hit is None:
        with open(path, "rb") as f:
            hit = parse(f.read())
        for k in [k for k in _cache if k[0] == path]:
            del _cache[k]
        _cache[key] = hit
    return hit


def _parse_ranges(data):
    out = []
    for line in data.decode("ascii", "replace").splitlines():
        s = line.strip()
        if not s:
            continue
        lists.parse_range(s)                        # nothing that is not an IPv4 range reaches nft text
        out.append(s)
    return out


def kernel(v=None):
    """{"ready", "count", "sha256", "ranges": [``a.b.c.d/n`` | ``a.b.c.d-e.f.g.h``]} — the ranges of gw_ru (cached
    by the file's signature: the collector and the panel do not parse 15 thousand lines again)."""
    v = store.active() if v is None else v
    out = kernel_meta(v)
    out["ranges"] = []
    if out["ready"]:
        try:
            out["ranges"] = _cached(v.file(store.RANGES), _parse_ranges) or []
        except (OSError, ValueError):
            out = {"ready": False, "count": 0, "sha256": None, "ranges": []}
    return out


_ASK = object()                      # ``why`` of profile()/ru_ok() not given: ask the lists and the consent


def _why(st, is_ready=None, v=None):
    """Why «Россия напрямую» cannot apply on this node now: None (it can), ``no_lists`` or ``no_consent``."""
    ok = (ready() if v is None else ready(v)) if is_ready is None else is_ready
    if not ok:
        return "no_lists"
    return None if rfgate.allowed(st) else "no_consent"


def profile(st, device, is_ready=None, why=_ASK):
    """{"profile", "from", "applied", "why"}: what the device asks for (``model.profile_of``) and what applies —
    ru_direct only when the lists are there AND «Россия напрямую» is allowed (``rfgate.allowed``: the consent, a mark
    of an updated node; SPEC-stage1-rf-mark-builtin §3.5, рубеж 2); else all_exit with ``why`` = ``no_lists`` |
    ``no_consent`` (None when it applies as asked). ``is_ready`` — the lists are there (None: ``ready()``); ``why`` —
    the answer of ``_why`` when the caller has it already (one per render, not one per device)."""
    p = model.profile_of(st, device)
    w = None
    if p["profile"] == "ru_direct":
        w = _why(st, is_ready) if why is _ASK else why
    p["applied"] = "all_exit" if w else p["profile"]
    p["why"] = w
    return p


def ru_ok(st, v=None, device=None, is_ready=None, why=_ASK):
    """«Россия напрямую» applies: without ``device`` — on this node at all (the lists ``v`` are there and it is
    allowed); with ``device`` — for that device (its profile is ru_direct and it applies; whether the device is active
    or its route blocks is the caller's). The only reader of a profile besides ``profile()`` (тест-страж)."""
    w = _why(st, is_ready, v) if why is _ASK else why
    if device is None:
        return w is None
    return profile(st, device, why=w)["applied"] == "ru_direct"


def _ip_key(ip):
    try:
        return tuple(int(x) for x in str(ip).split("."))
    except ValueError:
        return (999,)


def rd(st, leases=(), is_ready=None):
    """Addresses of gw_rd: the clients whose applied profile is ru_direct — static addresses of active devices on
    enabled inbounds (``model.live_ips``) and dynamic leases [(ip, device)] (IKEv2). [] without lists. Never a device
    blocked by choice — its route «block», a pause or a revoke (not active): gw_pre no longer checks ``meta mark !=
    0x2ff`` (SPEC-stage1-exits §2.3, Б1) — the fallback block of a group keeps Russia directly, a chosen one does not.
    [] without the consent ⚠РФ too (``ru_ok``, R2): gw_rd and gw_ruonly (``net.ruonly_of`` — a subset of this) are
    empty, the fallback block of a group then closes Russia as well. Only ``ru_via`` «direct» (SPEC-groups §3, Q2): a
    device whose Russia goes through its Russian group is in gw_rx (``rx``), never in both."""
    why = _why(st, is_ready)
    if why:
        return []
    kinds = model.enabled_kinds(st)
    ids = set()
    out = set()
    for d in model.devices(st):
        if not model.device_active(st, d) or not ru_ok(st, device=d, why=why) \
                or model.route_of(st, d)["via"] == "block" \
                or model.ru_via_of(st, d)["via"] != model.RU_VIA_DIRECT:
            continue
        ids.add(d.get("id"))
        out.update(model.live_ips(st, d, kinds))
    for ip, d in leases or ():
        if d.get("id") in ids:
            out.add(ip)
    return sorted(out, key=_ip_key)


def rx(st, decision=None, leases=(), is_ready=None):
    """The map gw_rx (SPEC-groups §3, Q2): {client ip: the mark of ``exits.ru_target``} of the devices whose Russia goes
    through their Russian group — its pinned exit (256+N, 0x300+N), its last step (0x201 «напрямую», 0x2ff block).
    Static addresses of active devices on enabled inbounds and dynamic leases [(ip, device)]. {} without the lists or
    the consent ⚠РФ (as ``rd``); ``ru_via`` «direct» is gw_rd's (``rd``), never here."""
    from ..gw import exits
    why = _why(st, is_ready)
    if why:
        return {}
    kinds = model.enabled_kinds(st)
    marks = {}
    out = {}
    for d in model.devices(st):
        if model.ru_via_of(st, d)["via"] == model.RU_VIA_DIRECT:
            continue
        t = exits.ru_target(st, d, decision, is_ready=is_ready)
        if t is None or t["step"] == "direct":
            continue
        marks[d.get("id")] = t["mark"]
        for ip in model.live_ips(st, d, kinds):
            out[ip] = t["mark"]
    for ip, d in leases or ():
        if d.get("id") in marks:
            out[ip] = marks[d["id"]]
    return out


def load_state_path():
    return os.path.join(paths.gw_run_dir(), "rules-load.json")


def load_state():
    """What the last load of the networks into the table did: {"ver", "ok", "at", "seconds", "elements", "fails",
    "next", "error"} ({} before the first; /run: a reboot forgets it — the first watchdog round loads again)."""
    doc = snapshot.read_json(load_state_path(), {}, copy=True)
    return doc if isinstance(doc, dict) else {}


def _save_load_state(doc):
    try:
        util.atomic_write(load_state_path(), json.dumps(doc, sort_keys=True) + "\n", 0o600)
    except OSError:
        pass


def table_recreated(wanted):
    """The table lost the networks of Russia a load put there (it was recreated: ``nft delete table``, ``nft flush
    ruleset`` and the watchdog's repair): the state of the load says «not loaded» at once — readers that run no
    command (the panel) no longer show the lists of a table that is gone (stand T-G1, D3-3) — and the next
    ``ensure_kernel`` loads without a pause."""
    _save_load_state({"ver": wanted, "ok": False, "at": util.now_iso(), "seconds": 0, "elements": 0, "fails": 0,
                      "recreated": True})


def ensure_kernel(runner, st, force=False, log=None):
    """``_ensure_kernel4`` (gw_ru) and then, only while IPv6 of the devices is on (V6T), ``ensure_ru6`` (gw_ru6) —
    under "v6" of the answer; off — the answer and the commands are those of the IPv4 part alone (И-5)."""
    out = _ensure_kernel4(runner, st, force, log)
    six = ensure_ru6(runner, st, log)
    if six is not None:
        out["v6"] = six
    return out


def _ensure_kernel4(runner, st, force=False, log=None):
    """The networks of Russia in the table (gw_ru + gw_ru_ver) = the lists of the store. Called under the state
    lock by ``kaskadctl rules load`` (kaskad-gw-rules-load.timer: at boot after kaskad-net, then every 5 min) and
    after an update of the lists — never by an apply, a change of people or the watchdog. It reads gw_ru_ver alone
    (never the whole table); a load that fails (or does not fit RU_LOAD_TIMEOUT) leaves the table as it was (one
    transaction), is logged once and is not tried again before the pause BACKOFF[n] (``force`` ignores the pause);
    a new version of the lists is tried at once.

    Returns {"action": "ok" | "loaded" | "failed" | "waiting" | "no_table", "wanted", "loaded", ...}."""
    from ..errors import KaskadError
    from ..gw import net
    log = log or util.log_action
    wanted = net.ru_wanted()
    try:
        have = net.read_ru_version(runner)
    except KaskadError as e:
        return {"action": "no_table", "wanted": wanted, "loaded": None, "error": str(e)}
    out = {"wanted": wanted, "loaded": have}
    if have is None:                                    # the gateway part is not in the table: its repair first
        out["action"] = "no_table"
        return out
    if have == wanted:
        out["action"] = "ok"
        return out
    state = load_state()
    now = _now()
    same = state.get("ver") == wanted and not state.get("ok")
    if not force and same and now < float(state.get("next") or 0):
        out.update(action="waiting", next=state.get("next"), error=state.get("error"))
        return out
    plan = net.ru_plan() if wanted else {"ver": 0, "ranges": []}
    if plan["ver"] != wanted:
        res = {"ok": False, "ver": wanted, "elements": 0, "seconds": 0.0,
               "error": tr("rules.kernel.no_file")}
    else:
        res = net.load_ru(runner, plan)
    if res["ok"]:
        _save_load_state({"ver": wanted, "ok": True, "at": util.now_iso(), "seconds": res["seconds"],
                          "elements": res["elements"], "fails": 0})
        if wanted:
            log(tr("rules.log.loaded", n=res["elements"], sec=res["seconds"]))
        out.update(action="loaded", loaded=wanted, seconds=res["seconds"], elements=res["elements"])
        return out
    fails = int(state.get("fails") or 0) + 1 if same else 1
    pause = BACKOFF[min(fails, len(BACKOFF)) - 1]
    _save_load_state({"ver": wanted, "ok": False, "at": util.now_iso(), "seconds": res["seconds"],
                      "elements": res["elements"], "fails": fails, "next": now + pause, "error": res["error"]})
    if fails == 1:
        log(tr("rules.log.load_failed", error=res["error"], min=pause // 60))
    out.update(action="failed", error=res["error"], seconds=res["seconds"], next=now + pause, fails=fails)
    return out


def kernel_problem(st, live):
    """For ``gw check`` / ``gw status`` without repair: a text when the table holds other lists than the store
    (and the gateway part is there), else None. No command is run."""
    from ..gw import net
    wanted = net.ru_wanted()
    have = net.live_ru_version(live)
    if have is None or have == wanted:
        return None
    state = load_state()
    if not wanted:
        return tr("rules.kernel.stale")
    text = tr("rules.kernel.not_loaded")
    if state.get("ver") == wanted and not state.get("ok") and state.get("error"):
        text += tr("rules.kernel.next", error=state.get("error") or tr("rules.kernel.error"),
                   at=time.strftime("%H:%M", time.localtime(float(state.get("next") or 0))))
    return text


# ── the networks of Russia by IPv6 (V6T, SPEC-V6T Р-5, §6: gw_ru6 of ip6 kaskad6) ───────────────────────────────
#
# Only while IPv6 of the devices is on AND some device with it applies «Россия напрямую» (gw_rd or its Russian group,
# ``ru6_needed``); else gw_ru6 is emptied. The networks — the IPv6 part of geoip ``direct`` the store keeps
# (geoip.dat; a text source keeps no IPv6 — nothing then), each through ``lists.check6`` against the prefix of V6T and
# gw_priv6. Which lists gw_ru6 holds is told by one element of its own in ::ffff:0:0/96 (gw_tun6 drops that range
# before any mark, a list never has it): it goes with the set — a re-created table or a switch-off and on loses it
# with the networks, and the next round loads them again. Off — nothing read, nothing run.

SET_RU6 = "gw_ru6"
RU6_CHUNK = 500
RU6_LOAD_TIMEOUT = 30
_MAPPED = ipaddress.IPv6Network("::ffff:0:0/96")


def ru6_needed(st, is_ready=None):
    """gw_ru6 is wanted: IPv6 of the devices is on and an active device on a protocol carrying it applies «Россия
    напрямую» (directly or through its Russian group — both start at ``device_rd``)."""
    from ..gw import v6net
    if not v6net.on(st):
        return False
    ks = set(v6net.kinds_on(st))
    if not ks or _why(st, is_ready):
        return False
    return any(any(k in ks for k in d.get("access") or []) and device_rd(st, d, is_ready=True)
               for d in model.devices(st))


def _geoip6(data):
    from . import dat
    return (dat.geoip(data, [lists.GEOIP_DIRECT]).get(lists.GEOIP_DIRECT.upper()) or {}).get("v6") or []


def ru6_version(sha, pfx):
    """The version gw_ru6 holds for the geoip ``sha`` and the prefix ``pfx`` of V6T: never 0 (0 — nothing loaded)."""
    return int(hashlib.sha256(("v6:plain:%s:%s" % (sha, pfx)).encode("ascii")).hexdigest()[:8], 16) or 1


def ru6_wanted(st, v=None):
    """The version gw_ru6 should hold now — from the meta of the lists, nothing parsed; 0 — empty."""
    from ..gw import v6net
    v = store.active() if v is None else v
    if v is None or not ru6_needed(st, ready(v)):
        return 0
    sha = v.sha256(store.GEOIP) if v.file(store.GEOIP) else None
    return ru6_version(sha, v6net.prefix(st)) if sha else 0


def ru6_plan(st, v=None):
    """{"ver", "nets": [IPv6 networks], "kept", "dropped"} of gw_ru6 for ``st`` (``lists.check6``; the geoip parsed
    once per file by its signature)."""
    from ..gw import v6net
    v = store.active() if v is None else v
    ver = ru6_wanted(st, v)
    if not ver:
        return {"ver": 0, "nets": [], "kept": 0, "dropped": 0}
    try:
        raw = _cached(v.file(store.GEOIP), _geoip6) or []
    except (OSError, ValueError):
        return {"ver": 0, "nets": [], "kept": 0, "dropped": 0}
    got = lists.check6(raw, own=[v6net.prefix(st)], private=v6net.PRIVATE6)
    return dict(got, ver=ver)


def _addr6_of(x):
    """The first IPv6 address in an element of ``nft -j`` (a string, a prefix, a range, a concatenation)."""
    if isinstance(x, str):
        try:
            return ipaddress.IPv6Address(x)
        except ValueError:
            return None
    if isinstance(x, list):
        for y in x:
            a = _addr6_of(y)
            if a is not None:
                return a
        return None
    if isinstance(x, dict):
        for k in ("concat", "prefix", "range", "val", "elem", "addr"):
            if k in x:
                a = _addr6_of(x[k])
                if a is not None:
                    return a
    return None


def read_ru6(runner):
    """(version, the number of networks) gw_ru6 holds: (0, n) without its own element, (None, n) with more than one;
    None — no such set (the table or V6T is not there). KaskadError when nft fails otherwise."""
    from ..errors import KaskadError
    from ..gw import net
    res = runner.run([nft.NFT, "-j", "list", "set", net.TABLE6_FAMILY, net.TABLE6_NAME, SET_RU6])
    if not res.ok:
        if res.rc != 127 and "No such file or directory" in (res.err or "") + (res.out or ""):
            return None
        raise KaskadError(tr("rules.kernel.read6", set=SET_RU6, error=(res.err or res.out or "").strip()[:200]))
    try:
        doc = json.loads(res.out)
    except ValueError:
        raise KaskadError(tr("rules.kernel.json6"))
    for it in doc.get("nftables") or [] if isinstance(doc, dict) else []:
        s = it.get("set") if isinstance(it, dict) else None
        if isinstance(s, dict) and s.get("name") == SET_RU6:
            vers, n = set(), 0
            for e in s.get("elem") or []:
                a = _addr6_of(e)
                if a is not None and a in _MAPPED:
                    vers.add(int(a) & 0xffffffff)
                else:
                    n += 1
            return (vers.pop() if len(vers) == 1 else 0 if not vers else None), n
    return None


def ru6_lines(plan):
    """gw_ru6 emptied, filled (chunks of RU6_CHUNK, plain IPv6 CIDRs) and its own element of the version — one
    transaction."""
    from ..gw import net
    T = net.TABLE6
    out = ["flush set %s %s" % (T, SET_RU6)]
    els = [str(n) for n in plan.get("nets") or []]
    out += ["add element %s %s { %s }" % (T, SET_RU6, ", ".join(els[i:i + RU6_CHUNK]))
            for i in range(0, len(els), RU6_CHUNK)]
    if plan.get("ver"):
        out.append("add element %s %s { %s }" % (T, SET_RU6, ipaddress.IPv6Address(int(_MAPPED.network_address)
                                                                                 | plan["ver"])))
    return out


def load6_state_path():
    return os.path.join(paths.gw_run_dir(), "rules-load6.json")


def load6_state():
    """What the last load of gw_ru6 did: {"ver", "ok", "at", "nets", "kept", "dropped", "error"?} ({} before it)."""
    doc = snapshot.read_json(load6_state_path(), {}, copy=True)
    return doc if isinstance(doc, dict) else {}


def ensure_ru6(runner, st, log=None):
    """gw_ru6 = what ``ru6_plan`` says (``ensure_kernel``, kaskad-gw-rules-load.timer: every 5 min, after an update of
    the lists). None — IPv6 of the devices is off (nothing read or run: its switch-off drops gw_ru6 with the rest of
    V6T). A load reads geoip only when the version gw_ru6 holds is not the one wanted; a failed one leaves gw_ru6 as
    it was (one transaction) and is logged once per error. -> {"action": "ok" | "loaded" | "failed" | "no_table",
    "wanted", ...}."""
    from ..errors import KaskadError
    from ..gw import v6net
    if not v6net.on(st):
        return None
    log = log or util.log_action
    wanted = ru6_wanted(st)
    try:
        have = read_ru6(runner)
    except KaskadError as e:
        return {"action": "failed", "wanted": wanted, "error": str(e)}
    if have is None:
        return {"action": "no_table", "wanted": wanted}
    ver, n = have
    if ver == wanted and (wanted or not n):
        return {"action": "ok", "wanted": wanted, "nets": n}
    plan = ru6_plan(st) if wanted else {"ver": 0, "nets": [], "kept": 0, "dropped": 0}
    t0 = time.monotonic()
    res = runner.run([nft.NFT, "-f", nft.STDIN], input="\n".join(ru6_lines(plan)) + "\n", timeout=RU6_LOAD_TIMEOUT)
    doc = {"ver": plan["ver"], "ok": res.ok, "at": util.now_iso(), "nets": len(plan["nets"]), "kept": plan["kept"],
           "dropped": plan["dropped"], "seconds": round(time.monotonic() - t0, 2)}
    was = load6_state()
    if not res.ok:
        doc["error"] = ((res.err or res.out or "").strip().splitlines() or [""])[0][:300]
        if (was.get("ver"), was.get("error")) != (doc["ver"], doc["error"]):
            log(tr("rules.log.load6_failed", error=doc["error"]))
    elif plan["ver"] and (was.get("ver"), was.get("ok")) != (plan["ver"], True):
        log(tr("rules.log.loaded6", n=len(plan["nets"]), dropped=plan["dropped"]))
    _save_json(load6_state_path(), doc)
    return dict(doc, action="loaded" if res.ok else "failed", wanted=wanted)


def _save_json(path, doc):
    try:
        util.atomic_write(path, json.dumps(doc, sort_keys=True) + "\n", 0o600)
    except OSError:
        pass


def device_rd(st, device, is_ready=None):
    """A device whose dynamic address goes into gw_rd (``gw hook``) — as ``rd()``: active, ru_direct applies (the
    lists and the consent ⚠РФ), never a route «block» by choice."""
    return bool(model.device_active(st, device) and ru_ok(st, device=device, is_ready=is_ready)
                and model.route_of(st, device)["via"] != "block")


def kernel_clients(st, is_ready=None):
    """Some active device on an enabled inbound of the kernel path (anything but SOCKS5 and VLESS) applies ru_direct: only
    then dnsmasq fills the sets (each answer costs it a call of libnftables)."""
    why = _why(st, is_ready)
    if why:
        return False
    kinds = [k for k in model.enabled_kinds(st) if k not in SOCKS_KINDS]
    for d in model.devices(st):
        if not model.device_active(st, d) or not any(k in kinds for k in d.get("access") or []):
            continue
        if ru_ok(st, device=d, why=why):
            return True
    return False


def dnsru_clients(st, is_ready=None):
    """Some active device on an enabled inbound (kernel path or Xray client inbound) applies ``ru_direct`` and needs
    ``kaskad-gw-dnsru`` (3.4.12): ``nftset=`` in ``dnsmasq_lines`` stays gated on ``kernel_clients`` alone."""
    if kernel_clients(st, is_ready=is_ready):
        return True
    why = _why(st, is_ready)
    if why:
        return False
    xkinds = [k for k in model.enabled_kinds(st) if k in SOCKS_KINDS]
    if not xkinds:
        return False
    for d in model.devices(st):
        if (not model.device_active(st, d)
                or not any(k in xkinds for k in d.get("access") or [])
                or model.route_of(st, d)["via"] == "block"):
            continue
        if ru_ok(st, device=d, why=why):
            return True
    return False


# ── domains (dnsmasq) ──────────────────────────────────────────────────────

def _parse_domains(data):
    doc = json.loads(data.decode("utf-8"))
    if not isinstance(doc, dict):
        raise ValueError("domains.json: not an object")
    out = {}
    for code, rec in doc.items():
        if isinstance(rec, dict) and isinstance(rec.get("domains"), list):
            names = [n for n in (lists.norm_domain(x) for x in rec["domains"]) if n]
            out[str(code).lower()] = dict(rec, domains=names)
    return out


def categories(v=None):
    """{category: {"domains": [...], "keyword": n, ...}} of the stored geosite, None when there is none."""
    v = store.active() if v is None else v
    if v is None or not v.file(store.DOMAINS):
        return None
    try:
        return _cached(v.file(store.DOMAINS), _parse_domains)
    except (OSError, ValueError):
        return None


_groups_memo = {}


def groups(st, v=None):
    """The domain groups under the switches of ``st`` (``lists.groups``), None without a geosite (unless custom priority
    rules or public DoH blocking add domains offline). Kept per (lists, switches): the panel asks on every page."""
    from . import priority
    v = store.active() if v is None else v
    cats = categories(v)
    if priority.is_customized(st) or priority.public_doh_on(st):
        comp = priority.compile_global_domains(st, v=v)
        if (cats is None and not comp["block"] and not comp["force"] and not comp["direct"]
                and not priority.has_custom_kernel_domains(st, v=v)):
            return None
        return {
            "block": comp["block"],
            "force": comp["force"],
            "direct": comp["direct"],
            "unblock_servers": comp["unblock_servers"],
            "missing": [c for c in lists.CATEGORIES if c not in (cats or {})],
        }
    if cats is None:
        return None
    conf = model.rules_conf(st)
    key = (v.path if v is not None else None, id(cats), conf["block_ads"], conf["block_torrent"], trackers.version())
    hit = _groups_memo.get(key)
    if hit is None:
        hit = lists.groups(cats, conf["block_ads"], conf["block_torrent"],
                           trackers.block_names(cats) if conf["block_torrent"] else ())
        _groups_memo.clear()
        _groups_memo[key] = hit
    return hit


def nftset_target(name):
    return "4#%s#%s#%s" % (nft.TABLE_FAMILY, nft.TABLE_NAME, name)


def nftset_target6(name):
    """V6T: the set of ``ip6 kaskad6`` the same answer fills with its AAAA (gw_force6, gw_ru_dns6)."""
    from ..gw import net
    return "6#%s#%s#%s" % (net.TABLE6_FAMILY, net.TABLE6_NAME, name)


def dnsmasq_lines(st, nftset=True, v=None, aaaa=False):
    """Lines for dnsmasq.conf (docs/k3/research/rules.md «dnsmasq nftset»): [] without lists. ``aaaa`` — the config of
    a dnsmasq without filter-AAAA (V6T, SPEC-V6T §6): its nftset lines fill the sets of IPv6 too (gw_force6,
    gw_ru_dns6); the two old dnsmasq never get them."""
    v = store.active() if v is None else v
    g = groups(st, v)
    if not g:                                   # TORRENT-2: no lists of RoscomVPN — Kaskad's tracker list all the same
        names = lists.minimal(torrent_names(st, v))
        if not names:
            return []
        head = "# Kaskad: торрент-трекеры %d (доменов; списков RoscomVPN нет)" % len(names)  # i18n: skip — dnsmasq.conf
        return [head] + ["address=/%s/" % d for d in names]
    out = ["# Kaskad: правила RoscomVPN — блок %d, всегда через выход %d, напрямую %d (доменов)"  # i18n: skip — dnsmasq.conf
           % (len(g["block"]), len(g["force"]), len(g["direct"]))]
    for d in g.get("unblock_servers") or ():
        out.append("server=/%s/#" % d)
    out.extend("address=/%s/" % d for d in g["block"])
    has_kc = kernel_clients(st, ready(v))
    from . import priority
    has_prio_doms = priority.has_custom_kernel_domains(st, v=v)
    if has_kc or has_prio_doms:
        if nftset:
            out.append("max-cache-ttl=%d" % MAX_CACHE_TTL)
            if has_kc:
                force, direct = nftset_target(SET_FORCE), nftset_target(SET_RU_DNS)
                if aaaa:
                    from ..gw import v6net
                    force += "," + nftset_target6(v6net.FORCE6)
                    direct += "," + nftset_target6(v6net.RU_DNS6)
                out.extend("nftset=/%s/%s" % (d, force) for d in g["force"])
                out.extend("nftset=/%s/%s" % (d, direct) for d in g["direct"])
            if has_prio_doms:
                kp = priority.compile_kernel_priority(st, v=v)
                for entry in kp["dnsmasq_nftsets"]:
                    t_parts = []
                    if entry.get("set4"):
                        t_parts.append(nftset_target(entry["set4"]))
                    if aaaa and entry.get("set6"):
                        t_parts.append(nftset_target6(entry["set6"]))
                    if t_parts:
                        joined = ",".join(t_parts)
                        out.extend("nftset=/%s/%s" % (d, joined) for d in entry["domains"])
        elif has_kc:
            out.append("# dnsmasq без nftset: домены «напрямую» и «всегда через выход» не учитываются, "  # i18n: skip — dnsmasq.conf
                       "напрямую идут только сети России")
    return out


# ── «Торрент-трекеры и раздачи»: the protocol itself, not only the names of the list (TORRENT-1) ──────────
#
# The switch block_torrent blocked only the ~430 names of the category torrent (dnsmasq, xray by name): the exchange
# itself went on (k3/stand/logs/T-torrent-block-2026-11-12.md). While it is on, besides the names:
#
#   the kernel path (gw/net.py gw_pre — before the route marks and TPROXY, so the forwards, the AmneziaWG legs and the
#   VLESS legs of WireGuard/AmneziaWG/L2TP/SSTP/OpenConnect/IKEv2 alike; gw/v6net.py gw_tun6 — IPv6 of the devices):
#     ``nft_bt_rules`` — DHT (UDP whose payload starts «d1:ad2:id20:» a query / «d1:rd2:id20:» an answer: KRPC is never
#     encrypted), the connect of a UDP tracker (BEP 15: the magic 0x41727101980 in the first 8 bytes) and the plain
#     handshake of BitTorrent over TCP («\x13BitTorrent prot», 16 of its 20 bytes, right after the TCP header — one
#     rule per data offset 5…15: nft has no search in the payload, the offset of the data is fixed by ``tcp doff``);
#     uTP is not matched (its first byte alone — QUIC and games would be cut);
#     ``nft_dns_guard`` — DNS of a device only through the gateway (any :53 is DNAT-ed to its dnsmasq: gw/net.py
#     ``dns_match``), DoT/DoQ (853) and DoH of the public resolvers (DOH4/DOH6, port 443) dropped;
#   the sockets of the gateway xray (gw_out, ``meta skuid``): the same signatures for what xray sends out itself —
#     directly or through an AmneziaWG leg (the payload is plain there); through a VLESS exit it is encrypted;
#   xray (SOCKS5, VLESS, TrustTunnel, Hysteria2, tproxy-*): ``XRAY_SNIFF`` + ``xray_bt_rule`` (protocol bittorrent ->
#     block). The sniffing only names the protocol: ``destOverride`` is empty, so no sniffed name ever replaces the
#     destination nor its routing target, and IPOnDemand checks the real address as before (gw/xray.py notes).
# Off — none of it: the tables and the config of xray are those without the switch, byte for byte.
BT_DHT = ("64313a6164323a696432303a", "64313a7264323a696432303a")    # «d1:ad2:id20:», «d1:rd2:id20:»
BT_UDP_TRACKER = "41727101980"                                     # BEP 15, the connect request
BT_HANDSHAKE = "13426974546f7272656e742070726f74"                  # «\x13BitTorrent prot»
BT_DOFFS = tuple(range(5, 16))                                     # the data offset of TCP, 32-bit words
DOT_PORT = 853
DOH_PORT = 443
# well-known public resolvers of DoH (their 443 serves DNS only): Google, Cloudflare, Quad9, AdGuard, OpenDNS, Yandex,
# Mullvad — a device that set one of them up never asks the gateway
DOH4 = ("1.0.0.1", "1.0.0.2", "1.0.0.3", "1.1.1.1", "1.1.1.2", "1.1.1.3", "8.8.4.4", "8.8.8.8", "9.9.9.9", "9.9.9.10",
        "9.9.9.11", "77.88.8.1", "77.88.8.8", "94.140.14.14", "94.140.14.15", "94.140.15.15", "94.140.15.16",
        "146.112.41.2", "149.112.112.10", "149.112.112.11", "149.112.112.112", "194.242.2.2", "208.67.220.220",
        "208.67.222.222")
DOH6 = ("2001:4860:4860::8844", "2001:4860:4860::8888", "2606:4700:4700::1001", "2606:4700:4700::1002",
        "2606:4700:4700::1003", "2606:4700:4700::1111", "2606:4700:4700::1112", "2606:4700:4700::1113", "2620:fe::9",
        "2620:fe::10", "2620:fe::11", "2620:fe::fe", "2620:fe::fe:10", "2620:fe::fe:11", "2620:119:35::35",
        "2620:119:53::53", "2a02:6b8::feed:ff", "2a02:6b8:0:1::feed:ff", "2a07:e340::2", "2a10:50c0::ad1:ff",
        "2a10:50c0::ad2:ff")
XRAY_SNIFF = {"enabled": True, "destOverride": [], "metadataOnly": False, "routeOnly": True}
# TORRENT-2: the announce of a plain HTTP tracker — the request line from its FIXED start, right after the TCP header
# (one rule per data offset, as the handshake). nft cannot search the payload, so «starts with GET /announce? and holds
# info_hash= somewhere» is not said; these are the starts of the announce of aria2, libtorrent (qBittorrent, Deluge),
# Transmission and µTorrent, whose first parameter is info_hash. Not caught: a passkey before info_hash
# (``/ann?pk=…&info_hash=``, ``/<passkey>/announce``) — such private trackers are blocked by name (rules/trackers.py),
# and HTTPS. Each start is a multiple of 4 bytes (loaded in pieces of at most 16 bytes — one register of nft).
BT_ANNOUNCE = (b"GET /announce?info_hash=", b"GET /announce.php?info_hash=", b"GET /ann?info_ha")


def torrent_on(st, now_dt=None):
    """The switch «Торрент-трекеры и раздачи» (``gateway.rules.block_torrent``), honoring its priority-rule schedule."""
    from . import priority
    return priority.is_builtin_active(st, "torrent", now_dt=now_dt)


def doh_on(st):
    """The independent switch blocking public DoH/DoT resolvers ([q24], Ф3б/Ф6)."""
    from . import priority
    return priority.public_doh_on(st)


def doh_block_on(st):
    """True when independent public DoH/DoT resolver blocking is enabled ([q24], ``B5``)."""
    return bool(doh_on(st))


def nft_doh_only_rules(st, family="ip"):
    """nft rules dropping public DoH/DoT resolvers (``:853`` and ``DOH4``/``DOH6`` ``:443``) ONLY when ``doh_block_on``
    is True and ``torrent_on`` is False (avoiding duplicate rules when ``torrent_on`` already emits ``nft_dns_guard``)."""
    if doh_block_on(st) and not torrent_on(st):
        return nft_dns_guard(family)
    return []


def nft_doh_rules(st, family="ip"):
    """nft rules dropping public DoH/DoT resolvers when either public DoH blocking or torrent blocking is enabled."""
    return nft_dns_guard(family) if (doh_on(st) or torrent_on(st)) else []


def nft_priority_sets_and_rules(st, family="ip", decision=None, leases=(), v=None):
    """Render structured ``nftables`` priority sets and subchain rules for ``gw/net.py`` (``family='ip'``) and
    ``gw/v6net.py`` (``family='ip6'``):
        {"sets": {name: {"spec", "elements", "dynamic"}}, "chain": str, "jump": str|None, "rules": [str], "set_blocks": [str]}
    """
    from . import priority
    kp = priority.compile_kernel_priority(st, decision=decision, leases=leases, v=v)
    if family == "ip6":
        sets = kp["sets6"]
        chain = kp["chain6"]
        jump = kp["jump6"]
        rules = kp["rules6"]
    else:
        sets = kp["sets4"]
        chain = kp["chain4"]
        jump = kp["jump4"]
        rules = kp["rules4"]
    set_blocks = []
    for sname in sorted(sets):
        srec = sets[sname]
        elems = srec.get("elements") or []
        el_part = (" elements = { %s };" % ", ".join(elems)) if elems else ""
        set_blocks.append("set %s { %s%s }" % (sname, srec["spec"], el_part))
    return {
        "customized": kp["customized"],
        "targets": kp.get("targets6" if family == "ip6" else "targets4", {}),
        "sets": sets,
        "set_blocks": set_blocks,
        "chain": chain,
        "jump": jump,
        "rules": rules,
    }


def _raw_at(bit, data):
    """``@th,<bit>,<len> 0x…`` matches of ``data`` from bit ``bit`` on, in pieces of at most 128 bits."""
    out = []
    for i in range(0, len(data), 16):
        piece = data[i:i + 16]
        out.append("@th,%d,%d 0x%s" % (bit + i * 8, len(piece) * 8, piece.hex()))
    return " ".join(out)


def nft_bt_rules(match=""):
    """nft rules (texts) that drop the BitTorrent protocol: DHT, the connect of a UDP tracker, the plain handshake, the
    announce of a plain HTTP tracker (TORRENT-2, ``BT_ANNOUNCE``). ``match`` — what goes before each (``meta skuid 990 ``
    for the sockets of xray); the same text in ip and ip6."""
    out = ["%smeta l4proto udp @th,64,96 0x%s drop" % (match, h) for h in BT_DHT]
    out.append("%smeta l4proto udp @th,64,64 0x%s drop" % (match, BT_UDP_TRACKER))
    out += ["%stcp doff %d @th,%d,128 0x%s drop" % (match, d, d * 32, BT_HANDSHAKE) for d in BT_DOFFS]
    out += ["%stcp doff %d %s drop" % (match, d, _raw_at(d * 32, a)) for d in BT_DOFFS for a in BT_ANNOUNCE]
    return out


def torrent_names(st, v=None):
    """The names of Kaskad's tracker list (rules/trackers.py: the bundled ones and the downloaded ones) while the switch
    is on — the category torrent gets them in dnsmasq (``groups``) and in xray (``xray_rules``); [] off."""
    if not torrent_on(st):
        return []
    v = store.active() if v is None else v
    return trackers.block_names(categories(v))


def nft_tracker_ip_rules(family="ip", match="", pairs=None):
    """The trackers of the downloaded list known by address (TORRENT-2): ``address . port`` (tcp and udp) dropped — the
    port with it, never the whole address (an untrusted list). [] without any. ``pairs`` — [(address, port)], else the
    stored list of ``family`` (ip | ip6)."""
    pairs = trackers.ip_ports(family) if pairs is None else list(pairs)
    if not pairs:
        return []
    return ["%smeta l4proto { tcp, udp } %s daddr . th dport { %s } drop"
            % (match, family, ", ".join("%s . %d" % (a, p) for a, p in pairs))]


def xray_tracker_ip_rules(tags, pairs):
    """Xray rules for the same trackers by exact ``(address, port)`` relation (SOCKS5, VLESS, TrustTunnel, Hysteria2 —
    through a VLESS exit gw_out never sees them): grouped per port / identical IP set so a ``:6969`` tracker IP never
    gets ``:80``/``:443`` blocked; ``[]`` without any."""
    if not pairs:
        return []
    by_port = {}
    for addr, port in pairs:
        by_port.setdefault(int(port), set()).add(addr)
    ip_key = lambda a: (ipaddress.ip_address(a).version, ipaddress.ip_address(a))
    ports_by_ips = {}
    for port in sorted(by_port):
        ips_t = tuple(sorted(by_port[port], key=ip_key))
        ports_by_ips.setdefault(ips_t, []).append(port)
    t_list = list(tags)
    return [
        {
            "type": "field",
            "inboundTag": t_list,
            "ip": list(ips_t),
            "port": ",".join(str(p) for p in plist),
            "outboundTag": "block",
        }
        for ips_t, plist in ports_by_ips.items()
    ]


def xray_tracker_ip_rule(tags, pairs):
    """Single-rule compatibility helper; multi-port callers use ``xray_tracker_ip_rules``."""
    rules = xray_tracker_ip_rules(tags, pairs)
    return rules[0] if rules else None


def nft_dns_guard(family="ip"):
    """DoT/DoQ of any server and DoH of the public resolvers — dropped with packet/byte counters (``family`` ip | ip6).
    Plain DNS is not here: IPv4 is DNAT-ed to the gateway (gw/net.py ``dns_match``), IPv6 of the devices has no DNS of
    the gateway — its :53 is dropped (``v6net.tun_rules``)."""
    doh = DOH4 if family == "ip" else DOH6
    return ["meta l4proto { tcp, udp } th dport %d counter drop" % DOT_PORT,
            "%s daddr { %s } meta l4proto { tcp, udp } th dport %d counter drop" % (family, ", ".join(doh), DOH_PORT)]


def xray_sniff(st):
    """The ``sniffing`` of a client inbound of xray while the switch is on (a copy), else None."""
    return dict(XRAY_SNIFF, destOverride=[]) if torrent_on(st) else None


def xray_bt_rule(tags):
    """The rule of xray that closes a sniffed BitTorrent handshake of the inbounds ``tags``."""
    return {"type": "field", "inboundTag": list(tags), "protocol": ["bittorrent"], "outboundTag": "block"}


# ── xray of the gateway (SOCKS5) ───────────────────────────────────────────

def asset_dir():
    """Where the gateway xray looks for ext: files — the directory of its binary (xray.run_binary)."""
    return os.path.join(paths.opt(), "gw")


def manifest():
    """What is in the asset directory: {"geoip"|"geosite": {"file", "sha256", "codes": [...]}} — only entries
    whose file is there."""
    doc = snapshot.read_json(os.path.join(asset_dir(), MANIFEST), {})
    out = {}
    if not isinstance(doc, dict):
        return out
    for key, name in (("geoip", GEOIP_ASSET), ("geosite", GEOSITE_ASSET)):
        rec = doc.get(key)
        if isinstance(rec, dict) and rec.get("file") == name and isinstance(rec.get("codes"), list) \
                and os.path.isfile(os.path.join(asset_dir(), name)):
            out[key] = {"file": name, "sha256": rec.get("sha256"), "codes": [str(c).upper() for c in rec["codes"]]}
    return out


def _user(device):
    u = str(device.get("login") or device.get("id") or "")
    return u if _USER.match(u) else None


def _xray_user(ad, device):
    """The xray user of ``device`` in the inbound of ``ad`` (``xray_user``: the login; Hysteria2 — ``<login>.h2``)."""
    fn = getattr(ad, "xray_user", None)
    if not callable(fn):
        return _user(device)
    try:
        u = str(fn(device) or "")
    except Exception:                                   # noqa: BLE001 — adapters are other work packages
        return None
    return u if _USER.match(u) else None


def socks_users(st, sec, adapters):
    """[(inbound tags, [(user, device)])] of the adapters that add user inbounds to xray (SOCKS5, VLESS, Hysteria2) —
    the user as xray knows it (``xray_user`` of the adapter)."""
    out = []
    for kind, ad in adapters:
        try:
            ibs = ad.xray_inbounds(st, sec) or []
        except Exception:                               # noqa: BLE001 — adapters are other work packages
            continue
        tags = sorted(set(ib.get("tag") for ib in ibs if isinstance(ib, dict) and ib.get("protocol") in XRAY_PROTOCOLS
                          and isinstance(ib.get("tag"), str)))
        if not tags:
            continue
        users = []
        for d in model.devices_for(st, kind):
            u = _xray_user(ad, d)
            if u:
                users.append((u, d))
        if users:
            out.append((tags, users))
    return out


def xray_wanted(st, sec, adapters, is_ready=None):
    """The asset files are needed: SOCKS5 or VLESS users exist and either a switch blocks or one of them is ru_direct."""
    from . import priority
    why = _why(st, is_ready)
    conf = model.rules_conf(st)
    extra = priority.is_customized(st) or priority.public_doh_on(st)
    if conf["block_ads"] or conf["block_torrent"] or extra:
        for _, ad in adapters:                      # VLESS: its block rule stands before its first user (xray_rules)
            try:
                if getattr(ad, "xray_hot", False) and ad.xray_inbounds(st, sec):
                    return True
            except Exception:                       # noqa: BLE001 — adapters are other work packages
                continue
    for _, users in socks_users(st, sec, adapters):
        if conf["block_ads"] or conf["block_torrent"] or extra:
            return True
        if not why and any(ru_ok(st, device=d, why=why) for _, d in users):
            return True
    return False


def _ext(fname, code):
    return "ext:%s:%s" % (fname, code.lower())


def _codes(st, man):
    """(block, force, direct, geoip-direct present) — the codes of the copied files the rules may name."""
    site = set(c.lower() for c in (man.get("geosite") or {}).get("codes") or [])
    ipc = set(c.lower() for c in (man.get("geoip") or {}).get("codes") or [])
    conf = model.rules_conf(st)
    block = [c for c in (lists.BLOCK_ADS if conf["block_ads"] else ()) + (lists.BLOCK_TORRENT if conf["block_torrent"]
                                                                         else ()) if c in site]
    return block, [c for c in lists.FORCE if c in site], [c for c in lists.DIRECT if c in site], \
        lists.GEOIP_DIRECT in ipc


def xray_rules(st, sec, target, adapters, man=None, is_ready=None, chained=(), shared=None):
    """Rules for the SOCKS5 and VLESS users — after xray's block of private addresses, before the adapters' route rules:

        block    domains of category-ads/win-spy (and torrent) for every user (the switches)        -> block
        force    domains of the force group, per route target, for the ru_direct users             -> their route
        direct   domains of the direct group, then ``ext:roscomvpn-geoip.dat:direct``, ru_direct users -> direct

    Only codes present in the copied files are used (xray refuses a config with a missing code); no files —
    no rules (xray must start). ``target(route, device)`` is xray.render's mapping of a route (stage 1: the exit the
    device is pinned to, §2.4). ``chained`` — inbound tags whose users are routed one by one (their users come and go
    through xray's API without a restart): only the block rule here, the lists per user — ``user_chain``; with
    ``shared`` (stage 1 — ``target.shared_lists`` of xray.render, SPEC-stage1-exits §2.4, T0 С0.9) the lists of the
    chained inbounds are SHARED rules instead: one per (list, target), ``inboundTag`` — every chained inbound, ``user``
    — the users with that target, ``ruleTag ls-<hash>``; never a rule with an empty list (З9: a rule without
    ``user`` is a rule for EVERY user of the inbound)."""
    man = manifest() if man is None else man
    ok = _why(st, is_ready) is None                 # the lists and the consent ⚠РФ (R2): else no rule «directly»
    shared = bool(getattr(target, "shared_lists", False)) if shared is None else bool(shared)
    from . import priority
    if priority.is_customized(st) or priority.public_doh_on(st):
        rules = []
        found = socks_users(st, sec, adapters)
        tpairs = (trackers.ip_ports("ip") + trackers.ip_ports("ip6")) if torrent_on(st) else []
        pooled = []
        for tags, users in found:
            if set(tags) & set(chained):
                if tpairs:
                    rules.extend(xray_tracker_ip_rules(tags, tpairs))
                if shared:
                    pooled.extend(users)
                continue
            if tpairs:
                rules.extend(xray_tracker_ip_rules(tags, tpairs))
            rules.extend(priority.compile_xray_priority_rules(st, target, list(tags), users, ok, man))
        if chained:
            c_tags = sorted(set(chained))
            seen, c_users = set(), []
            if shared:
                for u, d in pooled:
                    if u not in seen:
                        seen.add(u)
                        c_users.append((u, d))
            if tpairs and not any(set(tags) & set(chained) for tags, _ in found):
                rules.extend(xray_tracker_ip_rules(c_tags, tpairs))
            seen_tags = set()
            for idx, rule in enumerate(priority.compile_xray_priority_rules(st, target, c_tags, c_users, ok, man)):
                if "user" in rule:
                    base_h = hashlib.sha256(json.dumps(rule, sort_keys=True).encode("utf-8")).hexdigest()[:12]
                    rtag = "ls-" + base_h
                    if rtag in seen_tags:
                        rtag = "ls-" + hashlib.sha256(("%d:%s" % (idx, base_h)).encode("utf-8")).hexdigest()[:12]
                    seen_tags.add(rtag)
                    rule["ruleTag"] = rtag
                rules.append(rule)
        return rules
    rules = []
    found = socks_users(st, sec, adapters)
    block, force, direct, geoip = _codes(st, man)
    # TORRENT-2: Kaskad's tracker list with the category torrent — by name (``domain:`` takes the subdomains) and by
    # address and port; needs no asset file, so it stands also without the lists of RoscomVPN
    tnames = ["domain:" + n for n in torrent_names(st)]
    tpairs = (trackers.ip_ports("ip") + trackers.ip_ports("ip6")) if torrent_on(st) else []
    if block or tnames or tpairs:   # a chained inbound blocks before its first user too: it comes without a restart
        have = set(t for tags, _ in found for t in tags)
        found = found + [([t], []) for t in sorted(chained) if t not in have]
    pooled = []
    for tags, users in found:
        if block or tnames:
            rules.append({"type": "field", "inboundTag": list(tags),
                          "domain": [_ext(GEOSITE_ASSET, c) for c in block] + tnames, "outboundTag": "block"})
        if tpairs:
            rules.extend(xray_tracker_ip_rules(tags, tpairs))
        if set(tags) & set(chained):
            if shared:
                pooled.extend(users)
            continue
        rules.extend(_list_rules(st, target, list(tags), users, ok, force, direct, geoip))
    if shared and chained:
        seen, users = set(), []
        for u, d in pooled:              # one login — one device (logins are unique); the first one wins
            if u not in seen:
                seen.add(u)
                users.append((u, d))
        for rule in _list_rules(st, target, sorted(set(chained)), users, ok, force, direct, geoip):
            rule["ruleTag"] = "ls-" + hashlib.sha256(json.dumps(rule, sort_keys=True).encode("utf-8")).hexdigest()[:12]
            rules.append(rule)
    return rules


def _list_rules(st, target, tags, users, ok, force, direct, geoip):
    """force (per target) -> direct domains -> networks of Russia for the ru_direct users of ``users``; [] when none.
    ``ok`` — «Россия напрямую» applies on the node (``_why`` is None: the lists and the consent ⚠РФ)."""
    # маршрут «блок» по выбору закрывает всё, и Россию тоже: иначе прямые правила ниже открыли бы российские сайты
    # с адреса узла (стенд T-O, O-8); запасной блок группы («fail-block», §2.2) Россию не закрывает
    ru = [(u, d) for u, d in users if ok and model.device_active(st, d)
          and ru_ok(st, device=d, why=None)
          and target(model.route_of(st, d), d) != {"outboundTag": "block"}
          and _ru_out(target, d) is not None]
    if not ru:
        return []
    rules = []
    if force:
        by = {}
        for u, d in ru:
            t = target(model.route_of(st, d), d)
            key = json.dumps(t, sort_keys=True)
            by.setdefault(key, (t, []))[1].append(u)
        for key in sorted(by):
            t, us = by[key]
            rule = {"type": "field", "inboundTag": list(tags), "user": sorted(us),
                    "domain": [_ext(GEOSITE_ASSET, c) for c in force] + ["domain:" + n for n in lists.FORCE_EXTRA]}
            rule.update(t)
            rules.append(rule)
    for out, names in _by_ru_target(target, ru):
        if direct:
            rules.append({"type": "field", "inboundTag": list(tags), "user": names,
                          "domain": [_ext(GEOSITE_ASSET, c) for c in direct], "outboundTag": out})
        if geoip:
            rules.append({"type": "field", "inboundTag": list(tags), "user": names,
                          "ip": [_ext(GEOIP_ASSET, lists.GEOIP_DIRECT)], "outboundTag": out})
    return rules


def _ru_out(target, device):
    """The outbound of the Russian lists of ``device`` (SPEC-groups §4.1, Q2): ``target.ru`` of xray.render (the
    Russian target by ``exits.ru_target``: «direct», «gr-<id>» or «fail-block»; None — no Russian rule for it); a render
    without it — «direct», as before part B."""
    ru = getattr(target, "ru", None)
    return ru(device) if ru is not None else "direct"


def _by_ru_target(target, users):
    """[(outbound, sorted logins)] of ``users`` [(login, device)] by their Russian target — «direct» first (a node
    without a Russian group draws the rules of part A byte for byte), then the others sorted."""
    by = {}
    for u, d in users:
        by.setdefault(_ru_out(target, d), []).append(u)
    return [(o, sorted(by[o])) for o in sorted(by, key=lambda o: (o != "direct", o))]


def user_chain(st, target, tags, user, device, man=None, is_ready=None):
    """The wave-3 rules of ONE user of a ``chained`` inbound, in the order of ``xray_rules`` (force -> direct domains ->
    networks of Russia); the ads block stays one rule for the whole inbound. [] when the user is not ru_direct, its
    route is «block» (by choice), the lists are not ready or there is no consent ⚠РФ (R2) — and always with the shared
    lists of stage 1 (``target.shared_lists``: they are the rules ``ls-`` of ``xray_rules``, the chain is the route rule
    alone, §2.4)."""
    if getattr(target, "shared_lists", False):
        return []
    man = manifest() if man is None else man
    from . import priority
    if priority.is_customized(st):
        ok = _why(st, is_ready) is None
        return priority.compile_xray_priority_rules(
            st, target, list(tags), [(user, device)], ok, man, skip_leading_global_block=True
        )
    why = _why(st, is_ready)
    t = target(model.route_of(st, device), device)
    if not (why is None and model.device_active(st, device) and ru_ok(st, device=device, why=why)
            and t != {"outboundTag": "block"}):
        return []
    _, force, direct, geoip = _codes(st, man)
    out = []
    if force:
        rule = {"type": "field", "inboundTag": list(tags), "user": [user],
                "domain": [_ext(GEOSITE_ASSET, c) for c in force] + ["domain:" + n for n in lists.FORCE_EXTRA]}
        rule.update(t)
        out.append(rule)
    ro = _ru_out(target, device)
    if ro is None:
        return []
    if direct:
        out.append({"type": "field", "inboundTag": list(tags), "user": [user],
                    "domain": [_ext(GEOSITE_ASSET, c) for c in direct], "outboundTag": ro})
    if geoip:
        out.append({"type": "field", "inboundTag": list(tags), "user": [user],
                    "ip": [_ext(GEOIP_ASSET, lists.GEOIP_DIRECT)], "outboundTag": ro})
    return out


def _copy(src, dst):
    tmp = dst + ".new"
    shutil.copyfile(src, tmp)
    os.chmod(tmp, 0o644)
    os.rename(tmp, dst)


def sync_assets(st, sec, adapters, v=None):
    """Copy the stored .dat files into the asset directory of the gateway xray when SOCKS5 needs them and they
    differ (0644 in a 0755 directory: the user kaskad-xray reads them; the config itself stays root's). Returns
    {"wanted", "changed", "geoip", "geosite"}. Files are never removed here: a running xray loaded them at its start
    and an old config may still name them (``xray.remove`` takes them with the gateway)."""
    v = store.active() if v is None else v
    out = {"wanted": xray_wanted(st, sec, adapters, ready(v)), "changed": False, "geoip": False, "geosite": False}
    if not out["wanted"] or v is None:
        m = manifest()
        out["geoip"], out["geosite"] = "geoip" in m, "geosite" in m
        return out
    d = asset_dir()
    util.ensure_dir(d, 0o755)
    raw = snapshot.read_json(os.path.join(d, MANIFEST), {})
    cur = raw if isinstance(raw, dict) else {}
    new = {}
    for key, name, asset in (("geoip", store.GEOIP, GEOIP_ASSET), ("geosite", store.GEOSITE, GEOSITE_ASSET)):
        src = v.file(name)
        codes = (v.meta.get(key) or {}).get("codes")
        if not src or not isinstance(codes, list):
            if isinstance(cur.get(key), dict):
                new[key] = cur[key]                 # an older file stays usable (a text fallback has no geoip.dat)
            continue
        sha = v.sha256(name)
        dst = os.path.join(d, asset)
        have = cur.get(key) if isinstance(cur.get(key), dict) else {}
        try:
            same = have.get("sha256") == sha and os.path.getsize(dst) == os.path.getsize(src)
        except OSError:
            same = False
        if not same:
            _copy(src, dst)
            out["changed"] = True
        new[key] = {"file": asset, "sha256": sha, "codes": sorted(str(c).upper() for c in codes)}
    if new != cur:
        util.atomic_write(os.path.join(d, MANIFEST), util.json_text(new), 0o644)
        out["changed"] = True
    m = manifest()
    out["geoip"], out["geosite"] = "geoip" in m, "geosite" in m
    return out


def remove_assets():
    """The asset files and their manifest (``gw purge``)."""
    gone = False
    for name in (GEOIP_ASSET, GEOSITE_ASSET, MANIFEST, GEOIP_ASSET + ".new", GEOSITE_ASSET + ".new"):
        try:
            os.unlink(os.path.join(asset_dir(), name))
            gone = True
        except OSError:
            pass
    return gone
