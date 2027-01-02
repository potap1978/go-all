"""``kaskadctl gw hook <kind> up|down <identity> <ip>`` — daemons tell the core about client sessions
(spec §3.4, §3.6, §7).

* Dynamic kinds (IKEv2: strongSwan gives addresses from its pool): ``up`` puts ``<ip> : <mark of the
  device>`` into gw_route at once, ``down`` takes it out. The lease is kept in
  /run/kaskad/gw/leases.json, so every later render of the table (nft.apply, the watchdog, the exits
  watchdog) keeps the element until ``down`` (or a reboot: /run is tmpfs, sessions are gone too).
* Other kinds (ocserv connect/disconnect, ...): only the session record, for ``gw sessions``.
* IPv6 of IKEv2 (V6T, k3/handoff/SPEC-V6T-2026-11-02.md §7.2; only while gw/v6net.py gives IPv6 to IKEv2): the updown
  sends the IPv6 of the device (``$PLUTO_PEER_SOURCEIP6_1``) in its IPv6 pair. Its lease goes into
  /run/kaskad/gw/leases6.json — apart from leases.json: ``sessions`` never counts it twice (Зм-4), an older version
  reads nothing of it, and it dies with the SAs at a reboot as leases.json. ``up`` puts ``<ip6> : <the mark of the
  device>`` into gw_route6 and the address into gw_live6 AT ONCE, in one transaction that also takes it out of
  gw_rd6/gw_rx6 (a previous owner's «Россия»: the collector puts the device's own there within its tick); ``down`` (and
  an unknown or blocked device) takes it out of gw_live6 first — the next owner of the address never inherits the
  path of the last one (REV-V1 З-3). The address must lie inside the pool of IKEv2 of V6T (``v6net.ikev2_pool6``).

``identity`` is the device login (EAP identity, ocserv user; PPTP: ``<login>-pptp``); ``login@realm`` is
accepted. The address
must be inside the gateway base (dynamic kinds: inside the kind's subnet). An unknown login gets no
element — gw_pre blocks unknown addresses anyway. Leases change under a lock of their own; the element
is written under the state lock when it is free within a few seconds (so an apply running at that
moment cannot drop it), otherwise without it — the next render takes the lease from the file.
"""

import contextlib
import fcntl
import ipaddress
import json
import os
import re

from .. import paths, state, util
from ..errors import USAGE, KaskadError, LockedError
from ..i18n import tr
from . import addr, model

DYNAMIC_KINDS = ("ikev2",)
DYNAMIC6_KINDS = ("ikev2",)          # V6T: the IPv6 of a lease (strongSwan's pool of IPv6)
ACTIONS = ("up", "down")
LOCK_WAIT = 3.0                      # a daemon waits for its hook: short
_IDENT = re.compile(r"^[A-Za-z0-9._@+=:-]{1,128}$")


def leases_path():
    return os.path.join(paths.gw_run_dir(), "leases.json")


def leases6_path():
    """V6T: the leases of IPv6 of IKEv2 — {"ikev2": {"<IPv6>": {"device", "identity", "since", "count"}}} (0600)."""
    return os.path.join(paths.gw_run_dir(), "leases6.json")


@contextlib.contextmanager
def _leases_lock():
    d = paths.gw_run_dir()
    util.ensure_dir(d, 0o700)                          # /run/kaskad above it stays passable (nginx → the panel)
    fd = os.open(os.path.join(d, "leases.lock"), os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        try:
            fcntl.flock(fd, fcntl.LOCK_UN)
        finally:
            os.close(fd)


def load_leases(path=None):
    raw = util.read_text(path or leases_path())
    try:
        doc = json.loads(raw) if raw else {}
    except ValueError:
        doc = {}
    if not isinstance(doc, dict):
        doc = {}
    return dict((k, v) for k, v in doc.items() if isinstance(v, dict))


def _save_leases(doc, path=None):
    util.atomic_write(path or leases_path(), util.json_text(doc), 0o600)


def load_leases6():
    return load_leases(leases6_path())


PPTP_SUFFIX = "-pptp"                 # PPTP logs in as <login>-pptp (inbounds/accel.py)


def _device_by_identity(st, identity, kind=None):
    d = model.find_device_by_login(st, identity)
    if d is None and "@" in identity:
        d = model.find_device_by_login(st, identity.split("@", 1)[0])
    if d is None and kind == "pptp" and identity.endswith(PPTP_SUFFIX):
        d = model.find_device_by_login(st, identity[:-len(PPTP_SUFFIX)])
    if d is None:
        d = next((x for x in model.devices(st) if x.get("id") == identity), None)
    return d


def leases_for(st):
    """[(ip, device)] of the dynamic leases that may be in gw_route: the inbound is enabled, the device
    exists, has the kind in its access and the address is inside the kind's subnet."""
    out = []
    doc = load_leases()
    enabled = model.enabled_kinds(st)
    for kind in DYNAMIC_KINDS:
        if kind not in enabled:
            continue
        try:
            net = ipaddress.IPv4Network(addr.subnet(kind, st))
        except KaskadError:
            continue
        for ip, rec in sorted((doc.get(kind) or {}).items()):
            d = next((x for x in model.devices(st) if x.get("id") == (rec or {}).get("device")), None)
            try:
                ok = ipaddress.IPv4Address(ip) in net
            except ValueError:
                ok = False
            if ok and d is not None and kind in (d.get("access") or []):
                out.append((ip, d))
    return out


def leases6_for(st):
    """[(ip6, device)] of the leases of IPv6 that may be in gw_route6 (V6T; ``v6net._ike6`` pairs each with the IPv4
    lease of the same device — its mark): IKEv2 enabled and given IPv6, the device exists and has IKEv2 in its access,
    the address inside the pool of IKEv2 of V6T."""
    from . import v6net
    out = []
    doc = load_leases6()
    enabled, given = model.enabled_kinds(st), v6net.kinds_on(st)
    for kind in DYNAMIC6_KINDS:
        if kind not in enabled or kind not in given:
            continue
        pool = ipaddress.IPv6Network(v6net.ikev2_pool6(st))
        for ip, rec in sorted((doc.get(kind) or {}).items()):
            d = next((x for x in model.devices(st) if x.get("id") == (rec or {}).get("device")), None)
            a = v6net.canon(ip)
            if a is not None and ipaddress.IPv6Address(a) in pool and d is not None and kind in (d.get("access") or []):
                out.append((a, d))
    return out


def sessions(kind=None):
    """[{"kind", "device", "identity", "ip", "since"}] recorded by hooks."""
    out = []
    for k, recs in sorted(load_leases().items()):
        if kind and k != kind:
            continue
        for ip, rec in sorted(recs.items()):
            out.append({"kind": k, "ip": ip, "device": rec.get("device"), "identity": rec.get("identity"),
                        "since": rec.get("since")})
    return out


def _check(kind, action, identity, ip):
    if kind not in model.INBOUND_KINDS:
        raise KaskadError(tr("gw_hooks.bad_kind", kind=repr(kind)), code=USAGE)
    if action not in ACTIONS:
        raise KaskadError(tr("gw_hooks.bad_action", action=repr(action)), code=USAGE)
    if not _IDENT.match(str(identity or "")):
        raise KaskadError(tr("gw_hooks.bad_identity", identity=repr(identity)), code=USAGE)
    text = str(ip).split("/", 1)[0]
    try:
        if kind in DYNAMIC6_KINDS and ":" in text:       # V6T: the IPv6 of a lease of IKEv2
            if "%" in text:                              # «fd00::1%<anything>» would reach the script of nft: refused
                raise ValueError(text)                   # by the text — Python 3.8 has no scope id (REV-V6T-V3 №1)
            return str(ipaddress.IPv6Address(text))
        return str(ipaddress.IPv4Address(text))
    except ValueError:
        raise KaskadError(tr("gw_hooks.bad_ip", ip=repr(ip)), code=USAGE)


@contextlib.contextmanager
def _maybe_state_lock():
    """The state lock if it is free within LOCK_WAIT seconds (yields True), else go on without it."""
    cm = state.locked(timeout=LOCK_WAIT)
    try:
        cm.__enter__()
    except LockedError:
        yield False
        return
    try:
        yield True
    finally:
        cm.__exit__(None, None, None)


def hook(kind, action, identity, ip, runner):
    """Handle one event. Returns {"ok", "kind", "action", "ip", "device", "mark"?, "element"?}.
    Raises KaskadError (code 2) on bad arguments, code 1 if the address is outside the gateway."""
    ip = _check(kind, action, identity, ip)
    if ":" in ip:
        return _hook6(kind, action, identity, ip, runner)
    from . import exits, net
    with _maybe_state_lock() as locked:
        st = state.load()
        if not addr.in_base(st, ip):
            raise KaskadError(tr("gw_hooks.outside_base", ip=ip, base=addr.base(st)))
        if kind in DYNAMIC_KINDS and ipaddress.IPv4Address(ip) not in ipaddress.IPv4Network(addr.subnet(kind, st)):
            raise KaskadError(tr("gw_hooks.outside_subnet", ip=ip, kind=kind, subnet=addr.subnet(kind, st)))
        dev = _device_by_identity(st, identity, kind)
        if dev is not None and kind not in (dev.get("access") or []):
            dev = None                    # the daemon let in someone this inbound was not given to
        res = {"ok": True, "kind": kind, "action": action, "ip": ip, "device": dev["id"] if dev else None}
        with _leases_lock():
            doc = load_leases()
            recs = doc.setdefault(kind, {})
            old = recs.get(ip) or {}
            if action == "up" and dev is not None:
                # strongSwan re-assigns an online lease: "up" of the new SA can come before "down" of the
                # old one with the same address — count, and let the address go only at zero
                n = int(old.get("count") or 0) + 1 if old.get("device") == dev["id"] else 1
                recs[ip] = {"device": dev["id"], "identity": identity, "since": old.get("since") or util.now_iso(),
                            "count": n}
            elif action == "down" and old and int(old.get("count") or 1) > 1:
                old["count"] = int(old.get("count") or 1) - 1
                res["still"] = old["count"]
            else:
                recs.pop(ip, None)
            if not recs:
                doc.pop(kind, None)
            _save_leases(doc)
        if kind in DYNAMIC_KINDS and model.enabled(st) and "still" not in res:
            from ..rules import apply as rules_apply
            if action == "up" and dev is not None and model.device_active(st, dev) \
                    and kind in model.enabled_kinds(st):
                pool_exits, snap = exits.current(st)
                dec = exits.decision(st, snap, pool_exits)
                t = exits.target(st, dev, dec)                              # the pin of the device (§2.2)
                res["mark"] = t["mark"]
                # wave 3: «Russia directly» for this address too (gw_rd), or certainly not (a lease reused). Only under
                # the state lock (SEC-s1-r2 П4): without it ``st`` may be older than a change that took the choice or
                # the consent ⚠РФ away a moment ago — the address waits for the collector (``net.update_map`` puts it
                # into gw_rd by ``rd()`` within its tick), never «directly» by a stale state. Q2 (§3): the Russian
                # target (``exits.ru_target``) puts it into gw_rd («direct») OR into gw_rx (its Russian group)
                rt = exits.ru_target(st, dev, dec)
                if rt is not None and not locked:
                    rt, res["rd_wait"] = None, True
                res["ru_direct"] = bool(rt is not None and rt["step"] == "direct")
                rx = rt["mark"] if rt is not None and rt["step"] != "direct" else None
                if rx is not None:
                    res["ru_mark"] = rx
                # stage 1 (§2.3, Б1): the last step «block» of its group keeps Russia open — gw_live + gw_ruonly
                ru_open = res["ru_direct"] or rx not in (None, exits.MARK_BLOCK)
                res["ru_only"] = bool(ru_open and t["mark"] == exits.MARK_BLOCK and t["step"] == "last_block")
                # SEC-s1-q2 П-1: gw_rd and gw_rx in one transaction, BEFORE the address is live — and seen: gw_rx that
                # may keep another owner's mark keeps the address closed until the collector's tick
                if net.set_ru(runner, st, ip, res["ru_direct"], rx, rx=net.ru_groups(dec.get("policy"))):
                    res["element"] = net.set_element(runner, st, ip, t["mark"], ruonly=res["ru_only"])
                else:
                    res["element"], res["ru_failed"] = net.del_element(runner, st, ip), True
                    util.log_tr("gw_hooks.log.ru_failed", ip=ip)
            else:
                res["element"] = net.del_element(runner, st, ip)
                # Б10: a stale gw_rx entry would lead the next owner home — out of it; no Russian group — no gw_rx in
                # the table (one left by a failed apply is a difference ``verify`` repairs), no call (REV-s1-q2 П-2)
                net.set_ru(runner, st, ip, False, None, rx=net.ru_groups(model.peek(st).get("exit_policy")))
        if action == "up" and dev is None:
            res["ok"] = False
            util.log_tr("gw_hooks.log.unknown_client", kind=kind, identity=identity, ip=ip)
    return res


def forget(kind=None):
    """Drop recorded leases (of one kind or all) — e.g. when an inbound is uninstalled; those of IPv6 too."""
    with _leases_lock():
        doc = load_leases()
        if kind:
            doc.pop(kind, None)
        else:
            doc = {}
        _save_leases(doc)
    forget6(kind)


def forget6(kind=None):
    """Drop the leases of IPv6 (V6T: of one kind or all). No file — nothing is touched (no lock, no directory)."""
    if not os.path.exists(leases6_path()):
        return
    with _leases_lock():
        doc = load_leases6()
        if kind:
            doc.pop(kind, None)
        else:
            doc = {}
        _save_leases(doc, leases6_path())


# ── V6T: the IPv6 of a lease of IKEv2 ─────────────────────────────────────────

def _count(recs, ip, action, dev, identity):
    """The lease after an event (as for IPv4: strongSwan re-assigns an online lease, «up» of the new SA can come
    before «down» of the old one). -> the count left after a «down» that keeps it, else None."""
    old = recs.get(ip) or {}
    if action == "up" and dev is not None:
        n = int(old.get("count") or 0) + 1 if old.get("device") == dev["id"] else 1
        recs[ip] = {"device": dev["id"], "identity": identity, "since": old.get("since") or util.now_iso(), "count": n}
        return None
    if action == "down" and old and int(old.get("count") or 1) > 1:
        old["count"] = int(old.get("count") or 1) - 1
        return old["count"]
    recs.pop(ip, None)
    return None


def _nft_first(runner, variants):
    from .. import nft
    for lines in variants:
        if runner.run([nft.NFT, "-f", nft.STDIN], input="\n".join(lines) + "\n").ok:
            return True
    return False


def _el6(op, name, a, mark=None):
    from . import net
    return "%s element %s %s { %s }" % (op, net.TABLE6, name, a if mark is None else "%s : 0x%x" % (a, mark))


def _gone6(name, a, mark):
    """The ways to take ``a`` out of a map, whether it is there (any mark) or not: ``delete``, or ``add`` + ``delete``
    (``add`` of another mark clashes — then the first one works)."""
    return ([_el6("delete", name, a)], [_el6("add", name, a, mark), _el6("delete", name, a)])


def _set6(runner, a, mark):
    """``a`` into gw_route6 with ``mark`` and into gw_live6 — in ONE transaction that takes it out of gw_rd6 and
    gw_rx6 (whatever a previous owner left there). Refused (no sets of IPv6 in the table) — out of gw_live6 at least:
    closed until the collector. -> True when the address is in with its mark."""
    from . import v6net
    rd = [_el6("add", v6net.RD6, a), _el6("delete", v6net.RD6, a)]
    put = [_el6("add", v6net.ROUTE6, a, mark), _el6("add", v6net.LIVE6, a)]
    variants = [rd + rx + route + put for route in ([], [_el6("delete", v6net.ROUTE6, a)])
                for rx in reversed(_gone6(v6net.RX6, a, mark))]
    if _nft_first(runner, variants):
        return True
    _close6(runner, a)
    return False


def _close6(runner, a):
    """``a`` out of gw_live6 (that alone closes all its IPv6: ``ip6 saddr != @gw_live6 drop``), gw_route6, gw_rd6 and
    gw_rx6 — in one transaction; refused — out of gw_live6 alone. -> True when that went (False: no gw_live6 — no
    gw_tun6 either, nothing of IPv6 is forwarded)."""
    from . import exits, v6net
    live = [_el6("add", v6net.LIVE6, a), _el6("delete", v6net.LIVE6, a)]
    rd = [_el6("add", v6net.RD6, a), _el6("delete", v6net.RD6, a)]
    variants = [live + rd + route + rx for route in _gone6(v6net.ROUTE6, a, exits.MARK_BLOCK)
                for rx in _gone6(v6net.RX6, a, exits.MARK_BLOCK)]
    return _nft_first(runner, variants + [live])


def _hook6(kind, action, identity, ip, runner):
    """The IPv6 of a lease of IKEv2 (V6T). Not given IPv6 now — the lease is only dropped on ``down``, nothing else.
    Raises KaskadError (code 1) for an address outside the pool of IKEv2 of V6T."""
    from . import exits, v6net
    with _maybe_state_lock():
        st = state.load()
        given = kind in v6net.kinds_on(st)
        if given:
            pool = ipaddress.IPv6Network(v6net.ikev2_pool6(st))
            if ipaddress.IPv6Address(ip) not in pool:
                raise KaskadError(tr("gw_hooks.outside6", ip=ip, kind=kind, pool=str(pool)))
        dev = _device_by_identity(st, identity, kind)
        if dev is not None and kind not in (dev.get("access") or []):
            dev = None
        res = {"ok": True, "kind": kind, "action": action, "ip": ip, "device": dev["id"] if dev else None, "v6": True}
        if not given:
            res["off"] = True
        if given or action == "down":
            with _leases_lock():
                doc = load_leases6()
                recs = doc.setdefault(kind, {})
                still = _count(recs, ip, action, dev, identity)
                if still is not None:
                    res["still"] = still
                if not recs:
                    doc.pop(kind, None)
                if doc or os.path.exists(leases6_path()):
                    _save_leases(doc, leases6_path())
        if given and model.enabled(st) and "still" not in res:
            if action == "up" and dev is not None and model.device_active(st, dev) \
                    and kind in model.enabled_kinds(st):
                pool_exits, snap = exits.current(st)
                t = exits.target(st, dev, exits.decision(st, snap, pool_exits))   # the mark of its IPv4 (И-3)
                res["mark"] = t["mark"]
                if t["mark"] != exits.MARK_BLOCK:
                    res["element"] = _set6(runner, ip, t["mark"])
                else:                                   # a block (its «Россия» too — the collector): closed
                    res["element"], res["closed"] = False, _close6(runner, ip)
            else:
                res["element"], res["closed"] = False, _close6(runner, ip)
        if action == "up" and dev is None:
            res["ok"] = False
            util.log_tr("gw_hooks.log.unknown_client", kind=kind, identity=identity, ip=ip)
    return res
