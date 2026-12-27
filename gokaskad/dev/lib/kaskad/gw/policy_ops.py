"""The operations of the exit policy for the panel, the CLI and MCP (SPEC-stage1-exits §7.9, §3.1; SPEC-groups §8.5,
§8.9; T7). One place for every write the forms and the buttons over one object make, the HTTP layer only checks the
bodies (``rev``/``ver`` present) and maps the refusals.

The version of the policy ``rev`` (§3.1, gw/rev.py): a write of the list of §7.9 compares the ``rev`` it was given
with ``rev.note(st)`` UNDER the lock of its own write (``ops._change`` — the same transaction as the write; a dry run —
its own ``state.transaction``, the lock only for the count); another — ``PolicyChanged`` (409 ``policy_changed``,
``data.rev``), nothing written. ``want_rev`` None — no check (CLI and MCP without ``--rev``; the panel always sends it).
A success answers the new ``rev``; a dry run (``dry=True``) answers the ``rev`` it counted on and the same ``moves`` the
write would (one function ``impact`` on one ``st``), writing nothing but the count.

The version of an object ``ver`` (§7.9 «Версия объекта»): 12 hex of sha1 of the canonical JSON of the object — the
route of a person and of a device, the default route of the node, ``probes.speed``, the zone of the node, the whole
``gateway.notify``, ``gateway.metrics_max_mb``. Compared under the lock of the write; another — ``ObjectChanged`` (409
``object_changed``, ``data.ver``). ``want_ver`` None — no check (Python callers: CLI, MCP, the bot, the SSH menu).

``moves`` — what the change does to the devices (§7.9, §7): the decision of ``assign`` on the state before and on the
state after, with the same pins, states and clock (so only the effect of the change shows):

    {"total": n, "by_group": {gid: {"total", "by_tier": {tid: n}, "last_direct", "last_block"}},
     "direct": n, "block": n,                       # devices whose own route leaves the groups
     "ru": {"total": n, "by_group": {...}, "direct": n, "none": n},  # T15 Q2: the Russian sites (``exits.ru_target``)
     "devices": [{"device", "name", "from": place, "to": place,           # ≤ DEVICES_SHOWN, place = {group, exit,
                  "ru"?: True, "ru_from": place, "ru_to": place}]}        # tier, step}; «ru» — its Russian side
``total`` counts both: a device whose Russian sites change their path (another Russian group, «напрямую» after the
deletion of its group) moves too (REV-s1-q1: «Устройства не сменят путь» was said then). ``ru.direct`` — Russia from
the IP of the server, ``ru.none`` — «Россия напрямую» no longer acts for it (its Russia goes with its route).

Refusals are ``Refused`` (a KaskadError with the word of the API ``key`` and its HTTP status; the exit code of the CLI
is ``code``); ``panel.routes.core_error`` tells them as they are.
"""

import copy
import hashlib
import json
import math
import os
import random
import re
import time

from .. import paths, state, util
from ..errors import CONFLICT, ERROR, USAGE, KaskadError, LockedError
from ..i18n import tr, trn
from . import cfg, exits, model, policy as P, rev as R

DEVICES_SHOWN = 50
PROBE_KB = {"xray": 12.2, "awg": 6.6}   # KB of one probe on the wire (T0 14.10: VLESS ≈ 105, AWG ≈ 57 MB/day at 10 s)
SPEED_KEYS = ("max_mb", "max_s", "only_quiet", "budget_day_mb", "budget_month_gb")
QUOTA_KEYS = ("period", "limit_gb", "reset_day", "warn_pct", "action")
MANUAL_STATES = {"standby": "standby", "maintenance": "maintenance", "restore": None}
METRICS_MB = (8, 1024)                  # gateway.metrics_max_mb: the size of metrics.db (T3), MB
TG_REBUILD_GAP = 60                     # s: the bot's proxy is rebuilt not more often (SE §2.9)
TG_UNIT = "kaskad-tg-rebuild"


class Refused(KaskadError):
    """A refusal with its own word for the API: ``key`` (``policy_changed``, ``gone`` …) and the HTTP ``status``."""

    def __init__(self, message, key, status=400, code=USAGE, data=None):
        KaskadError.__init__(self, message, code=code, data=data)
        self.key = key
        self.status = status


def _refuse(key, status, code, data=None, text=None, **kw):
    return Refused(text if text is not None else tr("gw_policy_ops." + key, **kw), key, status, code, data)


def policy_changed(cur):
    return _refuse("policy_changed", 409, CONFLICT, {"rev": cur})


def object_changed(cur):
    return _refuse("object_changed", 409, CONFLICT, {"ver": cur})


def moves_changed():
    """409 ``moves_changed`` (T10, REV-s1-t10-sec №1): the write would move other devices than the dry run the person
    agreed to showed — the panel set a route into the group while the question was up (routes are outside ``rev``)."""
    return _refuse("moves_changed", 409, CONFLICT, {"moves_changed": True})


def moves_sig(moves):
    """The signature of ``moves`` (a dry run, a write): what «что изменится» says — the numbers and the devices with
    their places. None (not counted) — its own signature: never equal to a counted one."""
    text = json.dumps(moves if isinstance(moves, dict) else None, sort_keys=True, ensure_ascii=False,
                      separators=(",", ":"))
    return hashlib.sha1(text.encode("utf-8")).hexdigest()[:16]


def rev_required():
    return _refuse("rev_required", 400, USAGE)


def ver_required():
    return _refuse("ver_required", 400, USAGE)


def bad_field(field, text=None):
    return _refuse("field", 400, USAGE, {"field": field}, text=text, field=field)


def gone(what, oid):
    """404 ``gone`` (§7.9 «Повтор DELETE», «Объекта нет»): ``data.gone`` and the id under ``exit`` / ``group``; an exit
    keeps the words of 3.3.5 («Такого выхода уже нет — обновите страницу»)."""
    return _refuse("gone", 404, CONFLICT, {"gone": True, what: oid},
                   text=tr("gw_ops.exit.gone") if what == "exit" else None)


# ── versions ───────────────────────────────────────────────────────────────

def ver_of(value):
    """``ver`` of an object (§7.9): 12 hex of sha1 of its canonical JSON (None and {} are different objects)."""
    text = json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha1(text.encode("utf-8")).hexdigest()[:12]


def _rev_int(v):
    """``rev`` of a request as an int; anything else — USAGE (the HTTP layer checks it is there)."""
    if v is None:
        return None
    if isinstance(v, bool):
        raise bad_field("rev")
    try:
        return int(str(v).strip())
    except (TypeError, ValueError):
        raise bad_field("rev")


def check_rev(st, want_rev):
    """Inside the lock of the write: ``rev.note(st)`` — the version now; another than ``want_rev`` — PolicyChanged.
    -> the version now."""
    cur = R.note(st)
    want = _rev_int(want_rev)
    if want is not None and want != cur:
        raise policy_changed(cur)
    return cur


def check_ver(cur, want_ver):
    if want_ver is not None and str(want_ver) != cur:
        raise object_changed(cur)
    return cur


# ── the pool, the decision, the moves ──────────────────────────────────────

def _subs():
    try:
        from . import exitsubs
        return exitsubs.load()
    except Exception:                                   # noqa: BLE001 — the hint of a subscription is only a hint
        return None


def pool_rows():
    """The rows of the pool for the decisions here: files only, no parser (``exits.pool_fallback``: ids, kinds,
    marks) — both files (T15): a Russian exit is placed and checked in its group too."""
    try:
        return exits.pool_fallback(roles=exits.ROLES)
    except (OSError, ValueError, KaskadError):
        return []


KNOWN_LOCK_WAIT = 2.0               # s: the lock of the pool for ``known_ids`` of ``after_pool`` (the collector — 0)


def known_ids(wait=None, on_busy=None):
    """The ids of both files of the pool for ``policy.prune_gone`` by role: {"abroad": [ids] | None, "ru": [ids]};
    None — nothing is taken out of any group: what is read may not be the pool (REV-3371-3 З-1) — a file is there but
    cannot be read; subs.json is there but broken (the ids of its exits are not known); the lock of the pool is not
    free within ``wait`` s (None — ``KNOWN_LOCK_WAIT``; the files are read under it, as install.sh writes them,
    egress_pool_locked; busy — ``on_busy()`` is called). upstream.txt there but with no line (a rollback of install.sh
    writes it as «: >» then the lines again; the last foreign key deleted) — «abroad» None: the foreign groups keep
    their ids, the Russian ones are pruned by upstream-ru.txt (REV-3371-pre З-2). A missing file is an empty pool."""
    fd = _pool_lock(KNOWN_LOCK_WAIT if wait is None else wait, on_busy)
    if fd is None:
        return None
    try:
        for p in (paths.egress_up(), R.ru_pool_path()):
            if os.path.lexists(p) and util.read_text(p) is None:
                return None
        if not exits.kept_ids_ok():
            return None
        ids = R.pool_ids()
        up = util.read_text(paths.egress_up())
        return {"abroad": None if up is not None and not up.strip() else list(ids.get("abroad") or []),
                "ru": list(ids.get("ru") or [])}
    finally:
        os.close(fd)


def _pool_lock(wait, on_busy=None):
    """The lock of the pool (``tofu.lock_path`` — the one of egress_pool_locked), taken within ``wait`` s (0 — one
    try): its fd (the caller closes it), or None — busy (``on_busy()`` is called then) or no lock file can be made."""
    import fcntl
    from . import tofu
    p = tofu.lock_path()
    try:
        util.ensure_run_dir(os.path.dirname(p))
        fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    except OSError:
        return None
    end = time.monotonic() + wait
    while True:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return fd
        except OSError:
            if time.monotonic() >= end:
                os.close(fd)
                if on_busy is not None:
                    on_busy()
                return None
            time.sleep(0.1)


def pool_ids():
    """Every id of both files of the pool (``rev.pool_ids``)."""
    ids = R.pool_ids()
    return list(ids.get("abroad") or []) + list(ids.get("ru") or [])


def _base(st, pool=None, subs=None):
    """The effective policy of ``st`` with every exit of the pool placed — what a write starts from (none stored —
    «main» in «compat», as the readers see it)."""
    return P.load(st, pool_rows() if pool is None else pool, _subs() if subs is None else subs)


def _base_w(st, pool=None, subs=None):
    """``_base`` for a WRITE: a node with no policy stored gets its first one now, as ``gw enable`` would give it
    (``policy.ensure_initial``: «Стандарт» on a node born on stage 1, «Как раньше» on an updated one) — a write before
    the first enable never stores «compat» on a new node. On an updated node the first policy is the view the readers
    had («main» in «compat», every exit placed): the same policy for the forms — no ``rev`` of its own (the count
    before it is taken first), so a name or the speed test there changes no ``rev`` and a form keeps the ``rev`` it read
    (проверка T7, С-1/П-2). A new node's «Стандарт» is a change: the caller's count gives it its ``rev``."""
    if P.stored(st) is None and not state.born_new(st):
        R.note(st)
        view = _base(st, pool, subs)
        if not isinstance(st.get("gateway"), dict):
            st["gateway"] = {}
        st["gateway"]["exit_policy"] = copy.deepcopy(view)
        R.resign(st)
        return view
    P.ensure_initial(st)
    return _base(st, pool, subs)


def _gone_then_rev(st, gid, want_rev, pool=None):
    """The order of a write over one group (§7.9): gone — 404 ``gone``, then ``rev`` — both on the policy as it is,
    BEFORE ``_base_w`` writes a first one (its ``rev`` would never be the one the form read; проверка T7, С-1).
    -> rev now."""
    if P.group(_base(st, pool), gid) is None:
        raise gone("group", gid)
    return check_rev(st, want_rev)


def _quota_hit(eid, quota, now):
    """The quota of ``eid`` is used up now (traffic.json, the period by the zone of the node)."""
    if not isinstance(quota, dict):
        return False
    try:
        from . import pins as PN
        from .. import tz
        doc = PN.traffic_read()
        lim = P.quota_gb(quota)
        return lim is not None and PN.used(doc, eid, quota, now, tz.zone()) >= lim * 1e9
    except Exception:                                   # noqa: BLE001 — an estimate only
        return False


MANUAL_REASONS = ("disabled", "maintenance", "manual_standby")


def _states(st, base, snap, now):
    """{eid: state} of the decision with what ``st`` says about each exit applied — the collector would apply it on
    its next tick (§4.2): off for the gateway / «Обслуживание» — off, «В запас» — standby, «Вернуть» — the state its
    probes give, a quota used up — by its action, a country accepted — no «country»."""
    out = {}
    recs = snap.get("exits") or {}
    for eid, s in (base or {}).items():
        pref = model.exit_pref(st, eid)
        rec = recs.get(eid) if isinstance(recs.get(eid), dict) else {}
        reasons = set(rec.get("reasons") or [])
        if s != "off" or reasons & set(MANUAL_REASONS) or "country" in reasons or "quota" in reasons:
            left = reasons - set(MANUAL_REASONS)
            geo = (rec.get("geo") or {}).get("loc") if isinstance(rec.get("geo"), dict) else None
            if geo and (pref.get("country") or {}).get("expected") == geo:
                left.discard("country")
            if "quota" in left and not _quota_hit(eid, pref.get("quota"), now):
                left.discard("quota")
            if reasons and not left and s in ("off", "standby"):
                s = "ok" if rec.get("alive") or rec.get("last_ok") else "off"
        if not pref["enabled"] or pref.get("manual") == "maintenance":
            s = "off"
        elif pref.get("manual") == "standby" and s != "off":
            s = "standby"
        q = pref.get("quota")
        if s in ("ok", "degraded", "standby") and _quota_hit(eid, q, now):
            act = (q or {}).get("action", "remove")
            s = "off" if act == "remove" else ("standby" if act == "standby" else s)
        out[eid] = s
    return out


def _decide(st, pool, subs, snap, pins_doc, now, node=None, health=None):
    """The decision of ``assign`` on the files, with the same TCP and HTTP windows as the collector."""
    from . import assign, collect
    pol = P.load(st, pool, subs)
    dec = exits.decision(st, snap=snap, pool_exits=pool, policy=pol, pins_doc=pins_doc)
    states = _states(st, dec["states"], snap, now)
    devs = collect.devices_by_group(st, pol, states)
    try:
        connections = collect._connection_counts(pol, now)
        metrics = collect._metrics_of(st, _snap_health(snap) if health is None else health, pool, pins_doc, connections, now)
        node = dict(node or {}, connections=connections)
    except Exception:                                   # noqa: BLE001 — «even» needs none
        metrics = {}
    return assign.assign(devs, states, pol, pins_doc, metrics, node or {}, now)


def _places(st, d, ru=False):
    """{device id: {group, exit, tier, step}} of the active devices by a decision; own routes direct/block —
    {group: None, step: via}. ``ru`` (T15 Q2) — the Russian side instead: the Russian groups of the decision, and
    ``{group: None, step: "direct"}`` for a device whose «Россия напрямую» acts with ``ru_via`` «direct»."""
    from ..rules import apply as rules_apply
    rus = set(g.get("id") for g in (d.get("policy") or {}).get("groups") or [] if isinstance(g, dict)
              and g.get("role") == "ru")
    out = {}
    for gid, g in (d.get("groups") or {}).items():
        if (gid in rus) != bool(ru):
            continue
        pins = g.get("pins") or {}
        for dev, step in (g.get("steps") or {}).items():
            p = pins.get(dev)
            if step == "exit":
                out[dev] = {"group": gid, "exit": (p or {}).get("exit"),
                            "tier": (p or {}).get("tier") or g.get("active_tier"), "step": "exit"}
            else:
                out[dev] = {"group": gid, "exit": None, "tier": None, "step": step}
    for dev in model.devices(st):
        if dev.get("id") in out or not model.device_active(st, dev):
            continue
        if ru:
            if rules_apply.device_rd(st, dev) and model.ru_via_of(st, dev)["via"] == model.RU_VIA_DIRECT:
                out[dev["id"]] = {"group": None, "exit": None, "tier": None, "step": "direct"}
            continue
        via = model.route_of(st, dev).get("via")
        if via in ("direct", "block"):
            out[dev["id"]] = {"group": None, "exit": None, "tier": None, "step": via}
    return out


def _count(out, b, total=True):
    """One move to ``b`` (a place, None — none) into ``out`` (the form of ``moves`` or of its «ru»)."""
    out["total"] += 1 if total else 0
    if b is None:
        out["none"] = out.get("none", 0) + 1
    elif b["group"] is None:
        out[b["step"]] = out.get(b["step"], 0) + 1
    else:
        g = out["by_group"].setdefault(b["group"], {"total": 0, "by_tier": {}, "last_direct": 0, "last_block": 0})
        g["total"] += 1
        if b["step"] == "exit":
            key = b["tier"] or ""
            g["by_tier"][key] = g["by_tier"].get(key, 0) + 1
        else:
            g[b["step"]] = g.get(b["step"], 0) + 1


def impact(before, after, now=None, pool=None):
    """``moves`` of the change ``before`` -> ``after`` (two states; see the module). Files only: the pool without the
    parser, the snapshot, pins.json, traffic.json; no command, no network."""
    from . import pins as PN
    pool = pool_rows() if pool is None else pool
    subs = _subs()
    snap = exits.load_snapshot()
    pins_doc = PN.read()
    now = time.time() if now is None else now
    d0 = _decide(before, pool, subs, snap, pins_doc, now)
    d1 = _decide(after, pool, subs, snap, pins_doc, now)
    d0["policy"], d1["policy"] = P.load(before, pool, subs), P.load(after, pool, subs)
    p0, p1 = _places(before, d0), _places(after, d1)
    r0, r1 = _places(before, d0, ru=True), _places(after, d1, ru=True)
    names = dict((d.get("id"), d.get("name") or "") for d in model.devices(after))
    out = {"total": 0, "by_group": {}, "direct": 0, "block": 0, "devices": []}
    ru = {"total": 0, "by_group": {}, "direct": 0, "none": 0}
    alive = set(d.get("id") for d in model.devices(after) if model.device_active(after, d))
    for dev in sorted(set(p0) | set(p1) | set(r0) | set(r1)):
        a, b = p0.get(dev), p1.get(dev)
        moved = a != b and b is not None
        if moved:
            _count(out, b, total=False)                     # ``total`` — once a device, below
        ra, rb = r0.get(dev), r1.get(dev)
        ru_moved = ra != rb and dev in alive                # «none» — its Russia no longer by itself
        if ru_moved:
            _count(ru, rb)
        if moved or ru_moved:
            out["total"] += 1
            if len(out["devices"]) < DEVICES_SHOWN:
                rec = {"device": dev, "name": names.get(dev, ""), "from": a, "to": b}
                if ru_moved:
                    rec.update(ru=True, ru_from=ra, ru_to=rb)
                out["devices"].append(rec)
    out["ru"] = ru
    return out


# ── the two ways of a write ────────────────────────────────────────────────

def _warn_list(res):
    out = []
    for src in (res, (res or {}).get("apply") if isinstance(res, dict) else None):
        if isinstance(src, dict):
            out.extend(w for w in src.get("warnings") or [] if isinstance(w, str))
    return out


def _tg_indexes(st):
    """The lines of the bot's proxy for the comparison of ``run`` — «direct» when the bot goes without it (SPEC-tg-proxy
    Р6: from «Напрямую» to a group and back — a rebuild even when both have no lines)."""
    try:
        from . import tgproxy
        res = tgproxy.indexes(st)
        return P.TG_DIRECT if res.get("direct") else res["indexes"]
    except Exception:                                   # noqa: BLE001 — no pool, no policy: nothing to rebuild
        return None


def run(runner, mutate, want_rev=None, dry=False, check=True, what="", want_moves=None, after=None, direct_ok=None,
        flush_exit=None, flush_moved=False, route_only=False):
    """A write of the list of §7.9: ``mutate(st)`` -> dict of the answer (it raises a Refused/KaskadError to refuse).
    ``dry`` — in a ``state.transaction`` on a copy: ``{ok, dry, rev, moves, warnings}``, nothing written but the count;
    else through ``ops._change`` (the gateway on — applied): ``{ok, rev, moves, warnings, …mutate's}``. ``check`` —
    compare ``want_rev`` (False: the writes outside the list — names, objects with ``ver``). ``want_moves`` — the
    ``moves_sig`` of the dry run a person agreed to (the question of the CLI, T10): the write moves other devices —
    ``moves_changed``, nothing written (routes are outside ``rev``: the panel may have set one meanwhile).

    3.3.7.16 Ф2: the dry run takes the steps of the model too (``ops._model_steps``: the compile of the levels of the
    path — a group deleted with its routes moved, the sources moved with them); ``after(old, new)`` — called by
    ``ops._change`` on the state as it will be saved (after the compile; its ``check``).

    ``direct_ok`` — a write of the policy of the exits that may send somebody past the exits (the «если все выходы
    недоступны» of a group, an exit moved into another group, a group deleted — REV-direct-consent-all С2): None — not
    asked (the writes that move nobody's path); False/True — the rule of every writer of the path (CONTRACT §3 п. 2):
    more past the exits than before (``cfg.path_direct``) without ``direct_ok`` True — 409 ``direct_ok``, nothing
    written; with it — written and said in the journal. The dry run says it at once (``_dry_need``: ``need``,
    ``direct``, ``direct_users``, ``default``)."""
    from . import ops
    if dry:
        with state.transaction() as st:
            cur = check_rev(st, want_rev) if check else R.note(st)
            new = copy.deepcopy(st)
            out = mutate(new) or {}
            ops._model_steps(new, [])
            moves = impact(st, new)
            need = _dry_need(st, new) if direct_ok is not None else {}
        res = {"ok": True, "dry": True, "rev": cur, "moves": moves, "warnings": list(out.pop("warnings", []))}
        res.update(dict((k, v) for k, v in out.items() if k not in res))
        res.update(need)
        return res
    box = {}
    seen = {}

    def chk(old, new):
        box["before"], box["after"] = old, new
        if after is not None:
            after(old, new)
        if direct_ok is not None:                       # «мимо выходов» on the state as it will be saved
            seen["direct"] = cfg.path_direct(old, new)
            cfg.need_direct_ok(seen["direct"], direct_ok)

    def m(new, sec):
        cur = check_rev(new, want_rev) if check else R.note(new)
        before = copy.deepcopy(new)
        out = mutate(new) or {}
        box["before"] = before
        box["after"] = copy.deepcopy(new)
        box["moves"] = safe_impact(before, new)
        if want_moves is not None and moves_sig(box["moves"]) != want_moves:
            raise moves_changed()
        box["rev"] = R.note(new)
        box["was"] = cur
        box["tg"] = (_tg_indexes(before), _tg_indexes(new))
        return out
    out, res = ops._change(runner, m, check=chk, route_only=route_only) if (after is not None or direct_ok is not None or flush_moved) else \
        ops._change(runner, m, route_only=route_only)
    if flush_exit and box.get("before") is not None and box.get("after") is not None:
        ops.flush_exit_devices(runner, box["before"], box["after"], flush_exit)
    if flush_moved and box.get("before") is not None and box.get("after") is not None:
        ops.flush_moved_devices(runner, box["before"], box["after"])
    tg = box.get("tg") or (None, None)
    if tg[0] != tg[1] and tg[1] is not None:
        tg_rebuild(runner)
    if what:
        util.log_action("GW policy: %s (rev %s -> %s)" % (what, box.get("was"), box.get("rev")))
    ch = seen.get("direct") or {}
    if ch.get("direct") or ch.get("direct_users") or ch.get("default"):     # confirmed («мимо выходов», С2)
        util.log_tr("gw_cfg.log.direct_ok_policy", n=len(ch.get("direct") or ()), u=len(ch.get("direct_users") or ()))
    warnings = list(out.pop("warnings", [])) + _warn_list(res)
    ans = {"ok": True, "rev": box["rev"], "moves": box["moves"], "warnings": warnings}
    ans.update(dict((k, v) for k, v in out.items() if k not in ans))
    return ans


def _dry_need(old, new):
    """«Мимо выходов» of the dry run of a write of the policy (``run`` with ``direct_ok``; REV-direct-consent-all С2):
    ``need: "direct_ok"`` — the write without ``direct_ok`` is refused — with ``direct`` (the devices), ``direct_users``
    (the users with none of theirs listed whose next devices go so) and ``default`` (the node's own path) of
    ``cfg.path_direct``; nothing to ask — {}."""
    ch = cfg.path_direct(old, new)
    if not (ch["direct"] or ch.get("direct_users") or ch.get("default")):
        return {}
    out = {"need": "direct_ok", "direct": ch["direct"]}
    out.update((k, ch[k]) for k in ("direct_users", "default") if ch.get(k))
    return out


def _need_of(dry, direct_ok):
    """The refusal «мимо выходов» of a dry run (``_dry_need``) said before a step that cannot be taken back (the line of
    a key moved between the files, the keys of a group dropped) — 409 ``direct_ok`` without ``direct_ok`` True."""
    if dry.get("need") == "direct_ok":
        cfg.need_direct_ok({"direct": dry.get("direct") or [], "direct_users": dry.get("direct_users") or [],
                            "default": dry.get("default") is True}, direct_ok)


def tg_rebuild(runner, now=None):
    """The group of «Прокси для API Telegram» changed (SE §2.9): ``gokaskad --egress-tg-rebuild`` in the background
    (``systemd-run``), not more often than once in TG_REBUILD_GAP s — a later one is delayed, never lost (a timer of
    systemd, one at a time). No pool, or neither the unit of the bot's proxy (kaskad-egress) nor the mark of its turning
    off (``.bot-off``: «Напрямую» or a group without keys, REV-s1-t11 С5 — the unit is gone then, and only this rebuild
    turns the proxy on again; SPEC-tg-proxy Р6) — nothing. A failure is a line in the journal. -> "now" | "later" |
    None."""
    if runner is None or not os.path.isfile(paths.egress_up()) or not (
            os.path.exists(os.path.join(paths.systemd_dir(), exits.EGRESS_UNIT))
            or os.path.exists(os.path.join(paths.egress_dir(), ".bot-off"))):
        return None                                     # no pool or no proxy of the bot (never built): nothing to rebuild
    stamp = os.path.join(paths.run_dir(), "tg-rebuild.at")
    now = time.time() if now is None else now
    try:
        last = float((util.read_text(stamp) or "0").strip() or 0)
    except ValueError:
        last = 0.0
    wait = int(TG_REBUILD_GAP - (now - last)) + 1 if 0 <= now - last < TG_REBUILD_GAP else 0
    argv = ["systemd-run", "--collect", "--quiet"]
    if wait > 0:
        argv += ["--on-active=%ds" % wait, "--unit=%s-later" % TG_UNIT]
    else:
        argv += ["--no-block", "--unit=%s-%d" % (TG_UNIT, int(now))]
    argv += [exits._script(runner), "--egress-tg-rebuild"]
    try:
        r = runner.run(argv, timeout=15)
        if wait <= 0 and r.ok:
            util.ensure_run_dir(paths.run_dir())
            util.atomic_write(stamp, "%d\n" % int(now), 0o600)
        if not r.ok and wait <= 0:
            util.log_tr("gw_policy_ops.log.tg_rebuild_failed", rc=r.rc)
        return ("later" if wait > 0 else "now") if r.ok or wait > 0 else None
    except Exception as e:                              # noqa: BLE001 — the bot keeps its config, the next change retries
        util.log_tr("gw_policy_ops.log.tg_rebuild_failed", rc=type(e).__name__)
        return None


def after_pool(what, new_ids=(), gid=None):
    """Step 3 of a write through the script of the pool (§3.1 «Записи через скрипт пула»): its own
    ``state.transaction`` — the new lines placed (``policy.place_new``; placed already by the collector — nothing; ``gid``
    — the hint of ``exit_add --group`` for a line the preview did not see) and ``rev.note``. «По возможности» (проверка
    20, З-1): the pool has changed already, so a lock held longer than 15 s by another apply is no refusal — None and a
    line in the journal (the next ``current``/``note`` counts it, the collector places the line). A nested lock is an
    error. -> rev | None."""
    from ..errors import LockedError, NestedLockError
    if not state.exists():
        return None                                     # no state.json (a pool of the bot only): nothing to count
    try:
        with state.transaction() as st:
            if gid:
                for i in new_ids:
                    if P.group_of(P.stored(st) or {}, i) is None:
                        model.set_exit(st, i, group=gid)
            raw = P.stored(st)
            if raw is not None:
                doc = P.normalize(raw)
                gone = P.prune_gone(doc, known_ids())      # KT3-1: a key out of the pool — out of its group at once
                if (new_ids and P.place_new(doc, pool_rows(), P.hints_of(st, _subs()))) or gone:
                    st["gateway"]["exit_policy"] = doc
                # T-q Н-state: the hint «group» of a deleted line, or of a group no longer there, goes too
                model.prune_exit_groups(st, [g.get("id") for g in doc.get("groups") or [] if isinstance(g, dict)],
                                        drop=[e for e, _g in gone])
            return R.note(st)
    except NestedLockError:
        raise
    except LockedError:
        util.log_tr("gw_policy_ops.log.rev_later", what=what)
        return None


def safe_impact(before, after):
    """``impact`` of a write that goes on whatever it says: an error of the estimate is a line in the journal and
    None, never a refused write (a dry run tells its error)."""
    try:
        return impact(before, after)
    except Exception as e:                              # noqa: BLE001
        util.log_action("GW policy: moves not counted (%s)" % type(e).__name__)
        return None


def current_rev():
    """The version now for an answer outside a write (``rev.current`` on a fresh read)."""
    try:
        return R.current(state.load())[0]
    except KaskadError:
        return None


# ── reads ──────────────────────────────────────────────────────────────────

def _labels(doc, lang=None):
    """A copy of the policy with ``label`` at the groups and the tiers (§3.1 «Имена по умолчанию»)."""
    out = copy.deepcopy(doc)
    for g in out.get("groups") or []:
        if not isinstance(g, dict):
            continue
        g["label"] = P.label(g, lang)
        for i, t in enumerate(g.get("tiers") or []):
            if isinstance(t, dict):
                t["label"] = P.tier_label(g, i, lang)
    return out


def probe_mb_day(doc, grp, kind, pool=None):
    """≈ MB of probes a day of one exit of ``kind`` in the group (the period of its checks, §3.2)."""
    try:
        p = P.period(doc, grp, kind, pool)
    except Exception:                                   # noqa: BLE001
        p = None
    if not p:
        return None
    return round(PROBE_KB.get(kind, PROBE_KB["awg"]) * 86400.0 / p / 1000.0, 1)


def forecast(doc, pool):
    """{probe_mb_day: {gid: MB}, speed_gb_month} of the policy (§7.1: «≈ N МБ проб в сутки»). A planned test is its
    download and its upload (``speed.PLAN_UP`` of the download, REV-groups-exits С1); a group with its own link of the
    download — no upload (``speed.up_target``)."""
    from .probe import speed as probe_speed
    by = {}
    speed = 0.0
    kinds = P.pool_kinds(pool)
    sp = ((doc.get("probes") or {}).get("speed") or {})
    for g in doc.get("groups") or []:
        if not isinstance(g, dict):
            continue
        tot = 0.0
        ids = P.exits_of(g)
        for eid in ids:
            mb = probe_mb_day(doc, g, kinds.get(eid, "awg"), pool)
            tot += mb or 0.0
        by[g["id"]] = round(tot, 1)
        chk = (g.get("checks") or {}).get("speed") or {}
        if chk.get("enabled") and ids:
            every = chk.get("every_h") or 6
            up = probe_speed.PLAN_UP if probe_speed.up_target(chk.get("url")) else 0.0
            speed += len(ids) * (30 * 24.0 / every) * float(sp.get("max_mb") or 10) * (1 + up) / 1000.0
    cap = sp.get("budget_month_gb")
    if isinstance(cap, (int, float)) and not isinstance(cap, bool) and cap > 0:
        speed = min(speed, float(cap))
    return {"probe_mb_day": by, "speed_gb_month": round(speed, 2)}


def view(st=None, lang=None):
    """``GET /api/gw/policy`` and the reads of the CLI and MCP: the data and the version of ONE read (``rev.current``,
    the pool read after it, §3.1). -> {rev, policy (labels), presets, forecast}."""
    rev, st = R.current(state.load() if st is None else st)
    pool = pool_rows()
    doc = _base(st, pool)
    # T15 Q3 (SPEC-groups §8.9, Б12): the presets of the Russian role too — «Дом» (§6.6)
    presets = dict((role, dict((p, P.preset_fields(p, role)) for p in P.PRESETS[role] if p != P.CUSTOM))
                   for role in P.ROLES)
    out = _labels(doc, lang)
    if _no_before(st):
        out["hint_seen"] = True             # новому узлу «как раньше» нет: первый enable даст «Стандарт» — плашки нет
    from . import layouts
    ru_presets = dict((p, P.preset_fields(p, "ru")) for p in P.RU_PRESETS)
    return {"ok": True, "rev": rev, "policy": out, "presets": presets, "ru_presets": ru_presets,
            "forecast": forecast(doc, pool),
            "layouts_builtin": layouts.builtins(lang), "layouts_max": layouts.MAX_LAYOUTS}


def groups(st=None, lang=None):
    """``kaskadctl gw groups`` and MCP ``exit_groups_list`` (§7.6–7.8, T10): the groups of ONE read (``rev.current``)
    with what acts now — the role, the exits in the order of the tiers, the tier the collector holds active and the
    last step (``pins.json``), the devices without an exit (``live.no_exit`` of a fresh ``live.json``; stale — None:
    not known), the names ``name`` and ``label`` (§3.1). Files only: no command, no network.
    -> {ok, rev, groups: [...], no_exit, live}."""
    from . import live, pins as PN
    rev, st = R.current(state.load() if st is None else st)
    pool = pool_rows()
    doc = _base(st, pool)
    held = (PN.read().get("groups") or {})
    lv, age = live.read()
    fresh = live.fresh(age)
    ne = ((lv or {}).get("no_exit") or {}) if fresh and isinstance(lv, dict) else None
    ne_ru = ((lv or {}).get("no_exit_ru") or {}) if ne is not None else {}   # T15 Q6: the Russian groups apart
    active = set(d.get("id") for d in model.devices(st) if model.device_active(st, d))
    out = []
    for g in doc.get("groups") or []:
        if not isinstance(g, dict) or not g.get("id"):
            continue
        gid = g["id"]
        tiers = [t for t in g.get("tiers") or [] if isinstance(t, dict)]
        hp = held.get(gid) if isinstance(held.get(gid), dict) else {}
        at = hp.get("active_tier")
        ti = next((i for i, t in enumerate(tiers) if t.get("id") == at), None)
        src = ne_ru if g.get("role") == "ru" else ne
        steps = [v for v in (src or {}).values() if isinstance(v, dict) and v.get("group") == gid]
        since = [v["since"] for v in steps if isinstance(v.get("since"), (int, float)) and not isinstance(v.get("since"), bool)]
        # LV9 (stand 2g): a foreign group is «now» where its devices are pinned, as on «Схема» (``P.now_tiers``); a
        # Russian one — its working tier, as there (scheme._ru_now)
        now = (P.now_tiers(tiers, hp, active) if g.get("role", "abroad") != "ru"
               else ([at] if ti is not None else []))
        out.append({
            "id": gid, "name": g.get("name", ""), "label": P.label(g, lang), "role": g.get("role", "abroad"),
            "preset": P.preset_of(g), "fail": g.get("fail") if g.get("fail") in model.FAILS else "block",
            "flap_standby": bool(g.get("flap_standby")), "exits": P.exits_of(g),
            # PLAN-order Ш3: the way of choosing of each tier — «order» manual: the first working exit of the list,
            # ``method`` kept for the way back; «по соединениям» of «main» — neither acts (``per_connection``)
            "per_connection": bool(g.get("per_connection")) and gid == P.MAIN,
            "tiers": [{"id": t.get("id"), "label": P.tier_label(g, i, lang), "exits": list(t.get("exits") or []),
                       "method": t.get("method") if t.get("method") in P.ALL_METHODS else "even",
                       "order": "manual" if t.get("order") == "manual" else "auto"}
                      for i, t in enumerate(tiers)],
            "active_tier": at if ti is not None else None,
            "active_tier_label": P.tier_label(g, ti, lang) if ti is not None else None,
            "now_tiers": now,
            "now_label": ", ".join(P.tier_label(g, i, lang) for i, t in enumerate(tiers) if t.get("id") in now) or None,
            "last_step": hp.get("last_step") if hp.get("last_step") in model.FAILS else None,
            "no_exit": len(steps) if ne is not None else None, "no_exit_since": min(since) if since else None,
            "tg_proxy": doc.get("tg_proxy_group", P.MAIN) == gid, "new_exits": doc.get("new_exits_group", P.MAIN) == gid})
    return {"ok": True, "rev": rev, "groups": out, "no_exit": len(ne) if ne is not None else None, "live": fresh}


def _no_before(st):
    """A NEW node with no policy stored yet (before its first ``gw enable``): the readers see «main» in «compat», but
    there is no «как раньше» to keep — the first write or enable gives it «Стандарт» (``ensure_initial``). The banner
    «Оставить как раньше» of §7.1 does not apply (REV-s1-t8m П-2)."""
    return P.stored(st) is None and state.born_new(st)


# ── the form of a group: PUT /api/gw/policy ────────────────────────────────

def _strip_view(doc):
    """What the panel may send back of a read: no ``label``."""
    doc = copy.deepcopy(doc)
    for g in doc.get("groups") or []:
        if isinstance(g, dict):
            g.pop("label", None)
            for t in g.get("tiers") or []:
                if isinstance(t, dict):
                    t.pop("label", None)
    return doc


def _membership(doc, ids):
    """{eid: gid} of the exits of the pool ``ids`` in ``doc``."""
    out = {}
    for eid in ids:
        g = P.group_of(doc, eid)
        out[eid] = g.get("id") if g else None
    return out


def _set_exit(st, eid, **kw):
    """``model.set_exit`` with its errors of the fields as ``Refused`` «field» (§7.9: 400 with ``data.field``)."""
    try:
        return model.set_exit(st, eid, **kw)
    except KaskadError as e:
        errs = (getattr(e, "data", None) or {}).get("errors") or []
        if errs:
            raise Refused(str(e), "field", 400, USAGE, {"field": errs[0].get("field"), "errors": errs})
        raise


def _save(st, doc, prev, pool):
    try:
        new, warnings = P.save(st, doc, pool, prev)
    except KaskadError as e:
        errs = (getattr(e, "data", None) or {}).get("errors") or []
        if errs:
            raise Refused(str(e), "field", 400, USAGE, {"field": errs[0].get("field"), "errors": errs})
        raise
    return new, [w.get("text") or w.get("code") for w in warnings or []]


def set_policy(runner, body, want_rev=None, dry=False, direct_ok=False):
    """The form of a group card (§7.1): the policy of §3.1 without its names of groups and without ``probes.speed``
    (skipped: renames — ``PUT /api/gw/groups/<gid>``, the speed test — its own form). The list of groups and their
    exits never change here: a group of the saved policy missing — 409 ``group_missing``; an exit in another group —
    400 ``use_move``; a new group — 400 ``field`` (``POST /api/gw/groups``). «Если все выходы недоступны — напрямую»
    of a group (or its role) sends its people past the exits — only with ``direct_ok`` (``run``; С2)."""
    if not isinstance(body, dict):
        raise bad_field("policy")
    body = _strip_view(body)

    def mutate(st):
        pool = pool_rows()
        prev = _base_w(st, pool)
        ids = pool_ids()
        have = [g.get("id") for g in prev.get("groups") or [] if isinstance(g, dict)]
        sent = body.get("groups")
        if not isinstance(sent, list):
            raise bad_field("groups")
        sent_ids = [g.get("id") for g in sent if isinstance(g, dict)]
        for gid in have:
            if gid not in sent_ids:
                raise _refuse("group_missing", 409, CONFLICT, {"group": gid}, name=P.label(P.group(prev, gid)))
        for i, gid in enumerate(sent_ids):
            if gid not in have:
                raise bad_field("groups[%d].id" % i, tr("gw_policy_ops.group_new"))
        doc = copy.deepcopy(body)
        for g in doc["groups"]:
            if isinstance(g, dict):
                g["name"] = (P.group(prev, g.get("id")) or {}).get("name", "")
        pr = doc.get("probes") if isinstance(doc.get("probes"), dict) else {}
        pr["speed"] = copy.deepcopy((prev.get("probes") or {}).get("speed"))
        doc["probes"] = pr
        leave = _keep_layouts(prev, doc)
        a, b = _membership(prev, ids), _membership(doc, ids)
        for eid in ids:
            if a.get(eid) is not None and b.get(eid) != a.get(eid) and \
                    not (b.get(eid) is None and eid in leave.get(a.get(eid), ())):
                raise _refuse("use_move", 400, USAGE, {"exit": eid})
        _new, warnings = _save(st, doc, P.stored(st), pool)
        return {"warnings": warnings}
    return run(runner, mutate, want_rev, dry, what="set", direct_ok=direct_ok)


def _keep_layouts(prev, doc):
    """3.3.7.21 «Расстановка выходов» in the form of a group (BRIEF п. 3): the person's templates are not the form's
    (``exit_policy.layouts`` — their own writes: ``layout_save``/``layout_delete``) — kept as stored; the template of a
    group is set only by ``group_layout`` (the apply with its preview): sent as stored — kept (its ``out`` too), sent
    ``null`` — «Своя расстановка», anything else — 400 ``field``; a manual edit of the levels (an exit moved, a level
    added, removed or moved: ``layouts.shape``) clears it on save, whatever was sent.

    ``{"id": null, "out": [...]}`` (REV-GROUP-LAYOUTS N2: «Вернуть как было» of a template that placed the exits the
    group had left out) — «Своя расстановка» with those exits out of the levels again: only exits of this group (400
    ``field`` otherwise), and never every exit of it (S1: a group is not left without exits while it holds some).
    -> {gid: {exits that may leave the levels of the group}} for the check of ``set_policy``."""
    from . import layouts
    doc["layouts"] = copy.deepcopy(prev.get("layouts") or [])
    leave = {}
    for i, g in enumerate(doc.get("groups") or []):
        if not isinstance(g, dict):
            continue
        old = P.group(prev, g.get("id")) or {}
        was = old.get("layout") if isinstance(old.get("layout"), dict) else None
        sent = g.get("layout", was)
        f = "groups[%d].layout" % i
        if isinstance(sent, dict) and sent.get("id") is None and not sent.get("custom"):
            was_out = [e for e in (was or {}).get("out") or [] if isinstance(e, str)]
            mine = set(P.exits_of(old)) | set(was_out)
            want = sent.get("out", [])
            if not isinstance(want, list) or any(not isinstance(e, str) or e not in mine for e in want):
                raise bad_field(f + ".out", tr("gw_policy_ops.layout_out"))
            out = list(dict.fromkeys(was_out + want))
            if out and not [e for e in P.exits_of(g) if e not in out]:
                raise bad_field(f + ".out", tr("gw_policy_ops.layout_empty"))
            g["layout"] = layouts.without_template({"out": out})
            leave[g.get("id")] = set(want)
            continue
        # a tab opened before the update sends the id the group had before ``layouts.upgrade`` — as stored, no 400
        # (REV-LAYOUT-2LEVELS F3: «IPv6, затем IPv4» of a group read as «По протоколам» now)
        if sent is not None and (was is None or not isinstance(sent, dict) or sent.get("id") != was.get("id")) and \
                not layouts.upgraded_from(old, sent):
            raise bad_field(f, tr("gw_policy_ops.layout_put"))
        if sent is None or layouts.shape(g) != layouts.shape(old):
            g["layout"] = layouts.without_template(was)     # the exits the template left out stay out
        else:
            g["layout"] = copy.deepcopy(was)
    return leave


def reset(runner, preset=None, group=None, want_rev=None, dry=False, want_moves=None):
    """«Включить «Стандарт»» and the reset of a group to a preset (§7.1): the fields of the preset into the group
    (``apply_preset``); the tiers, the exits, the name, ``fail`` and the node's ``probes.speed`` stay (проверка 20,
    З-3). Default — «main» and «compat»."""
    gid = group or P.MAIN
    preset = preset or "compat"

    def mutate(st):
        pool = pool_rows()
        _gone_then_rev(st, gid, want_rev, pool)
        doc = _base_w(st, pool)
        g = P.group(doc, gid)
        role = g.get("role", "abroad")
        allowed = tuple(p for p in P.PRESETS.get(role, ()) if p != P.CUSTOM)
        if role == "ru":
            allowed = allowed + tuple(p for p in ("standard", "eco", "economy", "strict") if p not in allowed)
        if preset not in allowed:
            raise bad_field("preset", tr("gw_policy_ops.preset_bad", value=preset, list=", ".join(allowed)))
        P.apply_preset(g, preset)
        _new, warnings = _save(st, doc, P.stored(st), pool)
        return {"group": gid, "preset": P.preset_of(g), "warnings": warnings}
    return run(runner, mutate, None, dry, check=False, what="reset %s %s" % (gid, preset), want_moves=want_moves)


# ── groups ─────────────────────────────────────────────────────────────────

def _new_gid(doc):
    rng = random.SystemRandom()
    have = set(g.get("id") for g in doc.get("groups") or [] if isinstance(g, dict))
    while True:
        gid = "g-%06x" % rng.randrange(1 << 24)
        if gid not in have:
            return gid


def _dup_check(doc, name, self_id, allow):
    """A duplicate of a SHOWN name of another group (both languages, ``policy.group_duplicates``) — 409
    ``confirm_duplicate`` without ``allow``."""
    dup = P.group_duplicates(doc, name, self_id)
    if dup and not allow:
        raise _refuse("confirm_duplicate", 409, CONFLICT, {"need": "confirm_duplicate", "duplicates": dup}, name=name)


def group_add(runner, name, role="abroad", fail=None, allow_duplicate=False, want_rev=None):
    """«+ Группа» (§7.1): a new group ``g-<6 hex>`` (a foreign one — «Стандарт», a Russian one — «Дом»), its name
    checked (``names.check``), a duplicate of a SHOWN name — 409 ``confirm_duplicate`` without ``allow_duplicate``.
    -> {ok, id, rev}."""
    if role not in P.ROLES:
        raise bad_field("role")
    if fail is not None and fail not in P.FAILS:
        raise bad_field("fail")
    try:
        from .. import names
        clean = names.check(name, "group")
    except KaskadError as e:
        raise Refused(str(e), "field", 400, USAGE, dict(getattr(e, "data", None) or {}, field="name"))
    box = {}

    def mutate(st):
        pool = pool_rows()
        doc = _base_w(st, pool)
        if len(doc.get("groups") or []) >= P.MAX_GROUPS:
            raise _refuse("groups_many", 409, CONFLICT, {"max": P.MAX_GROUPS}, max=P.MAX_GROUPS)
        _dup_check(doc, clean, None, allow_duplicate)
        gid = _new_gid(doc)
        g = P.default_group(gid, role, "ru_home" if role == "ru" else "standard", name=clean)
        if fail is not None:
            g["fail"] = fail
        doc["groups"].append(g)
        _new, warnings = _save(st, doc, P.stored(st), pool)
        box["id"] = gid
        return {"id": gid, "warnings": warnings}
    out = run(runner, mutate, want_rev, what="group add")
    return dict(out, id=box["id"])


def hint_seen():
    """«Оставить как раньше» on the one-time banner of §7.1: ``hint_seen`` only — outside ``rev`` (gw/rev.py), like a
    name: written in a ``state.transaction`` without an apply, so closing the banner neither restarts the gateway nor
    takes the lock of the writes for long (REV-s1-t8-a З-8). Idempotent. -> {ok, hint_seen}."""
    # новый узел до первого enable: «как раньше» нет — ничего не пишем и «Стандарт» здесь не создаём (rev не растёт)
    if _no_before(state.load()):
        return {"ok": True, "hint_seen": True}
    with state.transaction() as st:
        pool = pool_rows()
        doc = _base_w(st, pool)
        if doc.get("hint_seen") is not True:
            doc["hint_seen"] = True
            _save(st, doc, P.stored(st), pool)
            R.note(st)
    util.log_action("GW policy: hint seen")
    return {"ok": True, "hint_seen": True}


def group_rename(runner, gid, name, allow_duplicate=False):
    """The name of a group in place (``Kit.rename``; RN §4.1): without ``rev`` and outside it; ``""`` of «main» — the
    default name. A name changes no config: written in a ``state.transaction`` without an apply. -> {ok, id, name,
    label, old}."""
    with state.transaction() as st:
        pool = pool_rows()
        doc = _base_w(st, pool)
        g = P.group(doc, gid)
        if g is None:
            raise gone("group", gid)
        old = P.label(g)
        nm = name if isinstance(name, str) else ""
        if gid == P.MAIN and not nm.strip():
            clean = ""
        else:
            try:
                from .. import names
                clean = names.check(nm, "group")
            except KaskadError as e:
                raise Refused(str(e), "field", 400, USAGE, dict(getattr(e, "data", None) or {}, field="name"))
            _dup_check(doc, clean, gid, allow_duplicate)
        g["name"] = clean
        new, _w = _save(st, doc, P.stored(st), pool)
        R.note(st)
        ng = P.group(new, gid)
        out = {"ok": True, "id": gid, "name": ng.get("name", ""), "label": P.label(ng), "old": old}
    util.log_action("GW policy: group rename %s" % gid)
    return out


def group_flap_standby(runner, gid, on, want_rev=None, dry=False):
    """«Нестабильный выход — в запас на 15 мин» of one group (§4.3, правка 6, З4-5; D-071): the one field of a group
    the CLI and MCP write (``gw group-flap-standby``, ``group_flap_standby_set``), as a button over an exit; another
    value than the preset's turns the preset «Свой» (``policy.save``, §1.3). Gone — 404 before ``rev``.
    -> {ok, rev, moves, group, flap_standby, preset, warnings}."""
    if not isinstance(on, bool):
        raise bad_field("flap_standby")

    def mutate(st):
        pool = pool_rows()
        _gone_then_rev(st, gid, want_rev, pool)
        doc = _base_w(st, pool)
        g = P.group(doc, gid)
        g["flap_standby"] = on
        new, warnings = _save(st, doc, P.stored(st), pool)
        return {"group": gid, "flap_standby": on, "preset": (P.group(new, gid) or g).get("preset"),
                "warnings": warnings}
    return run(runner, mutate, None, dry, check=False, what="flap_standby %s %s" % (gid, "on" if on else "off"))


# ── F14 «Разложить заново» (SPEC-R1 §1 решения 2–4, §3 F14) ───────────────────

REGROUP_WAIT_S = 60          # s: the collector takes a request within a round (≈ 10 s); the panel waits this long


def _regroup_frozen(grp):
    """Why the layout of ``grp`` is frozen now, or None: the outage of the network of the node (an open ``node_offline``
    in live.json) — every group; of the Russian addresses (``node_ru_offline``) — a Russian group. The process of ops
    has no ``MEM.node``: the same files the collector restores itself from (З-5)."""
    from . import live
    if live.outage_open() is not None:
        return "offline"
    if (grp or {}).get("role") == "ru" and live.ru_outage_open() is not None:
        return "ru_offline"
    return None


def _snap_health(snap):
    """{eid: {"samples", "tcp", "norm_tcp", "tcp_target", "latency"}} of the snapshot and its window (/run) — what ``collect._metrics_of`` reads for the
    methods by response; the speed is not kept there (the preview is approximate, §1 решение 4)."""
    out = {}
    for eid, rec in ((snap or {}).get("exits") or {}).items():
        if isinstance(rec, dict):
            w = rec.get("h_win") if isinstance(rec.get("h_win"), dict) else {}
            out[eid] = {"samples": w.get("samples") or [], "tcp": w.get("tcp") or {},
                        "norm_tcp": rec.get("norm_tcp") or [], "tcp_target": rec.get("tcp_target"),
                        "latency": rec.get("latency") or {}}
    return out


def _on_exits(pins, devs):
    """{exit: devices} of ``pins`` ({dev: {"exit"}}) over the devices ``devs`` of the group."""
    out = {}
    for dev in devs:
        e = ((pins or {}).get(dev) or {}).get("exit")
        if e:
            out[e] = out.get(e, 0) + 1
    return out


def regroup_preview(st, gid, now=None):
    """The dry run of «Разложить заново»: ``assign.assign`` on the files with ``node.regroup = {gid}`` — the moves the
    next round of the collector would make in this group, ``before``/``after`` — the devices on each exit of the group.
    Approximate: the round takes the pins in its memory, this — pins.json (equal while the file is fresh). Writes
    nothing."""
    from . import pins as PN
    now = time.time() if now is None else now
    pool = pool_rows()
    snap = exits.load_snapshot()
    pins_doc = PN.read()
    d = _decide(st, pool, _subs(), snap, pins_doc, now, node={"regroup": {gid}}, health=_snap_health(snap))
    g = (d.get("groups") or {}).get(gid) or {}
    devs = sorted(g.get("steps") or {})
    was = ((pins_doc.get("groups") or {}).get(gid) or {}).get("pins") if isinstance(pins_doc, dict) else None
    names = dict((x.get("id"), x.get("name") or "") for x in model.devices(st))
    moves = [{"device": m["device"], "name": names.get(m["device"], ""), "from": m.get("from"), "to": m.get("to"),
              "why": m.get("why")} for m in d.get("moves") or [] if m.get("group") == gid]
    moved = sum(1 for m in moves if m["why"] == "rebalance")   # as the event ``group_regrouped`` counts (П-1)
    return {"moves": moves[:DEVICES_SHOWN], "moved": moved, "also": len(moves) - moved, "before": _on_exits(was, devs),
            "after": _on_exits(g.get("pins"), devs), "approx": True}


def group_regroup(runner, gid, dry=False, now=None):
    """F14 «Разложить заново» of one group (§1 решения 2–4): the night rebalance now — the devices on the active tier
    with a fit exit go back to their «home» exit; the way back to the first tier still waits for ``hold_min``. Refused
    (and in a dry run): the gateway off; no such group (404 ``gone`` — the name of the request file comes only from the
    id of an existing group, so «../x» never reaches the disk); «по соединениям» — nothing to lay out; the layout
    frozen (the node offline; a Russian group without the Russian addresses).

    ``dry`` -> {ok, dry, group, moves, moved (the rebalance only), also (the other moves of the round), before, after,
    approx, text, note}: nothing written. Else the request —
    the file ``<gid>`` in ``paths.gw_regroup_dir()`` (0600, atomic; a repeat — the same file) and at once {ok,
    accepted, group, wait_s, text}: the result comes as the event ``group_regrouped`` of the feed. The policy does not
    change — no ``rev``/``ver``, a repeat is harmless. ``runner`` — the signature of the writes (not used)."""
    st = state.load()
    if not model.enabled(st):
        raise _refuse("regroup_off", 409, CONFLICT)
    grp = P.group(_base(st), gid) if isinstance(gid, str) and P._GID.match(gid) else None
    if grp is None:
        raise gone("group", gid)
    if grp.get("per_connection") and gid == P.MAIN:
        raise _refuse("regroup_nothing", 409, CONFLICT, {"group": gid})
    frozen = _regroup_frozen(grp)
    if frozen:
        raise _refuse("regroup_frozen" + ("_ru" if frozen == "ru_offline" else ""), 409, CONFLICT,
                      {"group": gid, "frozen": frozen})
    note = tr("gw_policy_ops.regroup_note")
    if dry:
        res = regroup_preview(st, gid, now)
        text = trn("gw_policy_ops.regroup_preview", res["moved"]) if res["moved"] else \
            tr("gw_policy_ops.regroup_preview_none")
        return dict(res, ok=True, dry=True, group=gid, text=text, note=note)
    now = time.time() if now is None else now
    util.atomic_write(os.path.join(paths.gw_regroup_dir(), gid), json.dumps({"at": int(now)}) + "\n", 0o600)
    util.log_action("GW policy: regroup %s requested" % gid)
    return {"ok": True, "accepted": True, "group": gid, "wait_s": REGROUP_WAIT_S,
            "text": tr("gw_policy_ops.regroup_accepted"), "note": note}


# ── «Расстановка выходов»: layout templates of a group (3.3.7.21, BRIEF-GROUP-LAYOUTS) ─────────────────────────────

def _layout_devices(st, gid, now=None):
    """Who moves after the levels of ``gid`` change (the preview of «Применить»; REV-GROUP-LAYOUTS N1): the moves of
    the real decision of ``assign`` on the changed state (``st`` holds the new levels) in this group, as the dry run of
    «Разложить заново» counts them — at once (an exit out of the group or «снят»), and on the way back to the first
    level after ``hold_min`` (a second round then: a device left on a lower level goes back only if «возврат на
    первый уровень» is on); a device on its own exit («exit:E») stays while E is in the group. «По соединениям» of
    «Основной» — nobody is pinned: ``per_conn`` (each new connection takes the level the group stands on).
    Approximate as «Разложить заново» (the pins of the file, the states of the snapshot). -> {moved, devices:
    [{device, name, from}], per_conn}."""
    from . import pins as PN
    now = time.time() if now is None else now
    pool = pool_rows()
    subs = _subs()
    grp = P.group(P.load(st, pool, subs), gid) or {}
    if grp.get("per_connection") and gid == P.MAIN:
        return {"moved": 0, "devices": [], "per_conn": True}
    snap = exits.load_snapshot()
    pins_doc = PN.read()
    health = _snap_health(snap)
    d = _decide(st, pool, subs, snap, pins_doc, now, health=health)
    hold = 60 * int((grp.get("return_to_primary") or {}).get("hold_min") or 10)
    later = _decide(st, pool, subs, snap, d, now + hold + 1, health=health)
    names = dict((x.get("id"), x.get("name") or "") for x in model.devices(st))
    moving = {}
    for m in (d.get("moves") or []) + (later.get("moves") or []):
        if m.get("group") != gid or m.get("why") == "rebalance" or m.get("device") in moving:
            continue                                # «rebalance» — the night's, not this change's
        moving[m["device"]] = {"device": m["device"], "name": names.get(m["device"], ""), "from": m.get("from")}
    rows = [moving[k] for k in sorted(moving)]
    return {"moved": len(rows), "devices": rows[:DEVICES_SHOWN], "per_conn": False}


def group_layout(runner, gid, layout, want_rev=None, dry=False, lang=None):
    """«Расстановка выходов» of one group (BRIEF п. 4): the exits of ``gid`` laid out by the template ``layout`` (a
    built-in id or «l-xxxxxx» of ``exit_policy.layouts``) — ``layouts.apply``: its tiers rewritten (the behaviour
    preset, checks, fail rule, per_connection stay; weights of an exit that stays on a level «по весам»), the group
    remembers the template (new exits — by it). A Russian group — 409 ``layout_ru``; no such template — 400 ``field``.
    ``dry`` — nothing written: the levels as they will be ({id, name, method, exits}), ``out`` (left out of the levels),
    ``merged`` (levels over the limit merged into the last), ``no_v6`` (IPv6 levels of the template found no IPv6
    exit), ``fallback`` (S1: no level of the template got an exit — the left-out ones stand on «Остальные», the group
    is not left without exits), ``named`` (exits with a name instead of an address, counted with IPv4 by the rules
    of a family), ``devices`` (who moves, ``_layout_devices``)."""
    from . import layouts

    def mutate(st):
        pool = pool_rows()
        _gone_then_rev(st, gid, want_rev, pool)
        doc = _base_w(st, pool)
        g = P.group(doc, gid)
        if g.get("role", "abroad") != "abroad":
            raise _refuse("layout_ru", 409, CONFLICT, {"group": gid})
        if layouts.find(doc, layout) is None:
            raise bad_field("layout", tr("gw_policy_ops.layout_bad", value=str(layout)[:40]))
        facts = layouts.Facts()
        res = layouts.apply(doc, g, layout, facts, lang)
        _new, warnings = _save(st, doc, P.stored(st), pool)
        fams = [facts.of(e).get("fam") for e in res["ids"]]
        by_fam = any(r.get("family") in ("v6", "v4") for r in res["tpl"].get("rules") or [])
        out = {"group": gid, "layout": {"id": layout, "custom": bool(layouts.LID.match(layout))},
               "levels": [{"id": t["id"], "name": t.get("name") or "", "method": t.get("method"),
                           "exits": list(t.get("exits") or [])} for t in res["tiers"] if t.get("exits")],
               "out": list(res["out"]), "merged": res["merged"], "fallback": res["fallback"],
               "no_v6": layouts.has_v6_rule(res["tpl"]) and "v6" not in fams,
               # a name instead of an address (or a key no parser tells) — counted with IPv4 by the rules of a family
               "named": sum(1 for x in fams if x is None) if by_fam else 0, "warnings": warnings}
        if dry:
            out["devices"] = _layout_devices(st, gid)
        return out
    return run(runner, mutate, None, dry, check=False, what="layout %s %s" % (gid, layout))


def _layout_write(change, what):
    """A write of the person's templates: in a ``state.transaction`` without an apply (a template routes nothing by
    itself; a group that loses its template keeps its tiers), ``rev`` counted. -> change's answer."""
    with state.transaction() as st:
        pool = pool_rows()
        doc = _base_w(st, pool)
        out = change(doc)
        new, _w = _save(st, doc, P.stored(st), pool)
        R.note(st)
        out["layouts"] = copy.deepcopy(new.get("layouts") or [])
    util.log_action("GW policy: %s" % what)
    return dict(out, ok=True)


def layout_save(runner, lid=None, name=None, rules=None):
    """«Свой шаблон» (BRIEF п. 5): a new template of the person (``lid`` None — «l-xxxxxx», at most
    ``layouts.MAX_LAYOUTS`` — 409 ``layouts_many``) or its edit (gone — 404 ``gone``). Validated by ``policy.save``
    (name — text, the rules — known values, 1…10; 400 ``field``). The name of another template of the person or of a
    built-in one (either language; case and spaces do not count) — 400 ``field``: two cards of one name could not be
    told apart. The groups that follow it keep their tiers: the new rules place their new exits; to lay out the
    standing ones again — «Применить» in the group. -> {ok, id, layouts}."""
    from . import layouts
    box = {}

    def change(doc):
        lst = doc.get("layouts") if isinstance(doc.get("layouts"), list) else []
        doc["layouts"] = lst
        if lid:
            x = next((y for y in lst if isinstance(y, dict) and y.get("id") == lid), None)
            if x is None:
                raise gone("layout", lid)
        if isinstance(name, str) and layouts.name_key(name) and \
                layouts.name_key(name) in layouts.names_taken(doc, but=lid):
            raise bad_field("name", tr("gw_policy_ops.layout_name_taken", name=" ".join(name.split())[:40]))
        if not lid:
            if len(layouts.own(doc)) >= layouts.MAX_LAYOUTS:
                raise _refuse("layouts_many", 409, CONFLICT, {"max": layouts.MAX_LAYOUTS}, max=layouts.MAX_LAYOUTS)
            have = set(y.get("id") for y in lst if isinstance(y, dict))
            rng = random.SystemRandom()
            nid = "l-%06x" % rng.randrange(1 << 24)
            while nid in have:
                nid = "l-%06x" % rng.randrange(1 << 24)
            x = {"id": nid}
            lst.append(x)
        x["name"] = name
        x["rules"] = rules
        box["id"] = x["id"]
        return {"id": x["id"]}
    return _layout_write(change, "layout %s saved" % (lid or "new"))


def layout_delete(runner, lid):
    """Delete a template of the person (BRIEF п. 5): the groups that follow it become «Своя расстановка» (``layout``
    None, the tiers untouched). Gone — 404 ``gone``. -> {ok, id, groups: [gids], layouts}."""
    from . import layouts

    def change(doc):
        lst = [y for y in doc.get("layouts") or [] if isinstance(y, dict)]
        if not any(y.get("id") == lid for y in lst):
            raise gone("layout", lid)
        doc["layouts"] = [y for y in lst if y.get("id") != lid]
        hit = []
        for g in doc.get("groups") or []:
            lay = g.get("layout") if isinstance(g, dict) else None
            if isinstance(lay, dict) and lay.get("id") == lid:
                g["layout"] = layouts.without_template(lay)   # its tiers and what it left out stay
                hit.append(g.get("id"))
        return {"id": lid, "groups": hit}
    return _layout_write(change, "layout %s deleted" % lid)


def layout_replace(ids):
    """REV-GROUP-LAYOUTS N3: the exits ``ids`` of a new exit node placed before its record named them
    (``nodes.flow.add_exits``: the preview of the pool did not tell the coming id) — placed again by the template of
    their group now that their node is known (``layouts.replace``; «По нодам» left them in «Остальные» otherwise). In
    its own ``state.transaction``, as ``after_pool``: the collector routes by the new levels on its next round.
    -> True if a level changed."""
    from . import layouts
    if not ids or not state.exists():
        return False
    with state.transaction() as st:
        raw = P.stored(st)
        if raw is None:
            return False                                # no policy yet: the first placing knows the node
        doc = P.normalize(raw)
        if not layouts.replace(doc, ids, layouts.Facts(rows=pool_rows())):
            return False
        st["gateway"]["exit_policy"] = doc
        R.note(st)
    util.log_action("GW policy: %s placed again by the template of the group" % ", ".join(ids))
    return True


def tg_proxy_set(runner, gid, want_rev=None, dry=False):
    """«Как бот ходит в Telegram» (SPEC-tg-proxy Р1, Р5): ``exit_policy.tg_proxy_group`` — a foreign group or
    ``policy.TG_DIRECT``; the bot's proxy is rebuilt by ``run`` (its lines changed). A group gone — 404 before ``rev``;
    a Russian group — 400 (``ep.err.tg_proxy_group``). -> {ok, rev, moves, group, warnings}."""
    if not isinstance(gid, str) or not gid:
        raise bad_field("group")
    if gid != P.TG_DIRECT and not P._GID.match(gid):
        raise bad_field("group")

    def mutate(st):
        pool = pool_rows()
        if gid != P.TG_DIRECT:
            _gone_then_rev(st, gid, want_rev, pool)
        else:
            check_rev(st, want_rev)
        doc = _base_w(st, pool)
        if gid != P.TG_DIRECT and (P.group(doc, gid) or {}).get("role", "abroad") != "abroad":
            raise bad_field("group", tr("ep.err.tg_proxy_group"))
        doc["tg_proxy_group"] = gid
        new, warnings = _save(st, doc, P.stored(st), pool)
        return {"group": new.get("tg_proxy_group", P.MAIN), "warnings": warnings}
    return run(runner, mutate, None, dry, check=False, what="tg_proxy %s" % gid)


def _refs(st, gid):
    """Who points at the group: {"users": [ids], "devices": [ids]} (their own routes ``group:<gid>``); 3.3.7.16 Ф2 — and
    the sources of the levels of the path ({"templates": [ids], "ugroups": [ids]}, only when there are such:
    ``cfg.group_refs``) — a group only a template points at needs ``reassign`` too (SPEC-R2 §2 п. 13)."""
    out = {"users": [], "devices": []}
    g = model.peek(st)
    for kind, objs in (("users", g["users"]), ("devices", g["devices"])):
        for o in objs:
            r = o.get("route") if isinstance(o, dict) else None
            if isinstance(r, dict) and model.group_of_route(r) == gid:
                out[kind].append(o.get("id"))
    d = g["routes"].get("default") or {}
    if model.group_of_route(d) == gid:
        out["default"] = True
    for kind, ids in model.ru_via_refs(st, gid).items():         # T15 Q1: «Российские сайты» of a Russian group
        out[kind] += [i for i in ids if i not in out[kind]]
    out.update(cfg.group_refs(st, gid))
    return out


def _has_refs(refs):
    return bool(refs["users"] or refs["devices"] or refs.get("default") or refs.get("templates")
                or refs.get("ugroups"))


def _subs_of(gid, subs=None):
    subs = _subs() if subs is None else subs
    rows = subs.get("subs") if isinstance(subs, dict) else subs
    return [s.get("id") for s in rows or [] if isinstance(s, dict) and s.get("group") == gid]


def group_delete(runner, gid, exits_to=None, reassign=None, tg_proxy_to=None, new_exits_to=None, subs_to=None,
                 want_rev=None, dry=False, want_moves=None, exits=None, direct_ok=False):
    """«Удалить группу» (SPEC-groups §8.5): its exits go to ``exits_to`` (the same role; onto its ``new_exits_tier``),
    the routes that point at it — to ``reassign`` (``direct`` or a group), the group of the bot's proxy, of the new keys,
    of subscriptions — to ``tg_proxy_to``/``new_exits_to``/``subs_to``. A parameter missing where it is needed — 409
    with ``data.exits``/``data.refs``/``data.uses``. «main» — 400; gone — 404 ``gone`` before the check of ``rev``.
    ``exits="drop"`` (решение владельца 8а; a Russian group only) — its keys leave the pool with it instead of moving:
    ``_group_drop``; another value of ``exits``, or ``exits`` with ``exits_to`` — 400 ``field`` «exits».
    ``reassign=direct``, or exits and routes moved into a group that goes «напрямую» when its exits fail, send people
    past the exits — only with ``direct_ok`` (``run``; REV-direct-consent-all С2).
    -> {ok, rev, moves, refs, uses, warnings}."""
    if gid == P.MAIN:
        raise _refuse("main", 400, USAGE)
    if exits is not None and (exits != "drop" or exits_to):
        raise bad_field("exits")
    if exits == "drop":
        return _group_drop(runner, gid, reassign, want_rev, dry, want_moves, direct_ok=direct_ok)
    box = {}
    mutate = _group_out(gid, box, exits_to, reassign, tg_proxy_to, new_exits_to, subs_to, want_rev)
    if dry or not subs_to:
        return run(runner, mutate, None, dry, check=False, what="group del %s" % gid, want_moves=want_moves,
                   direct_ok=direct_ok, flush_moved=True)
    # ``subs_to``: the lock of the subscriptions taken FIRST (its order — subscriptions, then state — as their refresh
    # takes them) and held over the write: busy — «занято» with nothing written; the group gone — its subscriptions
    # moved in the same lock, never left on a group that is no more (проверка T7, З-1).
    from . import exitsubs
    with exitsubs._locked():
        out = run(runner, mutate, None, dry, check=False, what="group del %s" % gid, want_moves=want_moves,
                  direct_ok=direct_ok, flush_moved=True)
        if box.get("subs"):
            _subs_group(box["subs"][0], box["subs"][1])
    return out


def _group_out(gid, box, exits_to=None, reassign=None, tg_proxy_to=None, new_exits_to=None, subs_to=None,
               want_rev=None, drop=None):
    """The write of «Удалить группу» as ``mutate(st)`` of ``run`` (``group_delete``). ``drop`` — a drop of its keys
    (8а, ``_group_drop``; a Russian group only — another, 400 ``field`` «exits» before the check of ``rev``): "plan" —
    step 1 on a copy: the keys of the group the pool has are the ones to drop (``box["drop"]``), off in the copy so the
    ``moves`` count them gone (as ``ops.exit_del`` does); "final" — step 3: the keys left the pool already; a key of the
    group still there (the pool got it between the steps) — 409 ``drop_more`` with ``data.exits``, nothing written. A
    drop needs no ``exits_to`` and is no ``ru_last``; its subscriptions are never moved — ``uses`` «subs» is 409 ``need``
    whatever ``subs_to`` says («сначала удалите подписку»)."""

    def mutate(st):
        pool = pool_rows()
        if drop is not None:
            g0 = P.group(_base(st, pool), gid)
            if g0 is not None and g0.get("role", "abroad") != "ru":
                raise bad_field("exits")
        _gone_then_rev(st, gid, want_rev, pool)         # «Повтор DELETE»: gone before the check of ``rev`` (§7.9)
        doc = _base_w(st, pool)
        g = P.group(doc, gid)
        role = g.get("role", "abroad")
        members = P.exits_of(g)
        live = []
        if drop is not None:
            in_pool = set(e.get("id") for e in pool if isinstance(e, dict) and e.get("role") == "ru")
            live = [e for e in members if e in in_pool]
            if drop == "final" and live:
                raise _refuse("drop_more", 409, CONFLICT, {"exits": live})
            box["drop"] = live
        refs = _refs(st, gid)
        subs = _subs()
        uses = []
        if doc.get("tg_proxy_group") == gid:
            uses.append("tg_proxy")
        if doc.get("new_exits_group") == gid:
            uses.append("new_exits")
        sub_ids = _subs_of(gid, subs)
        if sub_ids:
            uses.append("subs")
        need = {}
        if members and not exits_to and drop is None:
            need["exits"] = members
        if _has_refs(refs) and not reassign:
            need["refs"] = refs
        missing = [u for u, v in (("tg_proxy", tg_proxy_to), ("new_exits", new_exits_to), ("subs", subs_to))
                   if u in uses and (not v or (u == "subs" and drop is not None))]
        if missing:
            need["uses"] = missing
        if members and drop is None and role == "ru" and not any(
                x.get("role") == "ru" and x.get("id") != gid for x in doc["groups"] if isinstance(x, dict)):
            raise _refuse("ru_last", 409, CONFLICT, {"exits": members})
        if need:
            raise _refuse("need", 409, CONFLICT, need)

        def target(v, field, want_role):
            t = P.group(doc, v)
            if t is None or v == gid:
                raise bad_field(field, tr("gw_policy_ops.group_target", field=field, value=v))
            if t.get("role", "abroad") != want_role:
                raise bad_field(field, tr("gw_policy_ops.group_role", field=field, value=v))
            return t
        if members and drop is None:
            t = target(exits_to, "exits_to", role)
            from . import layouts
            facts = layouts.Facts()
            for eid in members:                     # onto its new_exits_tier; a Russian group — each its own (§6.6);
                P.place_in(doc, t, eid, facts)      # a group with a template — the level of its rule (3.3.7.21)
        for eid in live if drop == "plan" else ():
            model.set_exit(st, eid, enabled=False)  # the count of the plan: the key gone, as exit_del counts it
        if reassign and _has_refs(refs) and role == "ru":
            if reassign != "direct":
                target(reassign, "reassign", "ru")
            model.reassign_ru_via(st, gid, reassign)    # T15 Q1: to «direct» or another Russian group, explicitly
        elif reassign and _has_refs(refs):
            if reassign != "direct":
                target(reassign, "reassign", "abroad")
            via = "direct" if reassign == "direct" else ("pool" if reassign == P.MAIN else model.GROUP_VIA + reassign)
            cfg.retarget_route(st, model.GROUP_VIA + gid, via)  # 3.3.7.16 Ф2: the sources first, then the people
            gw = model.gw(st)
            for kind, objs in (("users", gw["users"]), ("devices", gw["devices"])):
                for o in objs:
                    if o.get("id") in refs[kind]:
                        o["route"] = dict(o["route"], via=via)
            if refs.get("default"):
                gw["routes"]["default"] = dict(gw["routes"]["default"], via=via)
        if "tg_proxy" in uses:
            target(tg_proxy_to, "tg_proxy_to", "abroad")
            doc["tg_proxy_group"] = tg_proxy_to
        if "new_exits" in uses:
            target(new_exits_to, "new_exits_to", "abroad")
            doc["new_exits_group"] = new_exits_to
        if "subs" in uses:
            target(subs_to, "subs_to", role)
            box["subs"] = (sub_ids, subs_to)
        for eid in members:                              # the hint of a key for the gone group goes too
            p = model.peek(st)["exits"].get(eid)
            if isinstance(p, dict) and p.get("group") == gid:
                p.pop("group", None)
        doc["groups"] = [x for x in doc["groups"] if not (isinstance(x, dict) and x.get("id") == gid)]
        _new, warnings = _save(st, doc, P.stored(st), pool)
        model.prune_exit_groups(st, [x.get("id") for x in doc["groups"] if isinstance(x, dict)])   # T-q Н-state
        return {"refs": {"users": refs["users"], "devices": refs["devices"]}, "uses": uses, "warnings": warnings}
    return mutate


def _group_drop(runner, gid, reassign=None, want_rev=None, dry=False, want_moves=None, direct_ok=False):
    """«Удалить группу» with its keys (решение владельца 8а): the panel sends it for the last Russian group — its keys
    have nowhere to go — with ``reassign=direct`` (the Russian sites of the people who chose it go from the server
    directly). Three steps, as «Удалить ключ» (``ops.exit_del``; §3.1 «Записи через скрипт пула»):

    1. a short ``state.transaction``: a foreign group — 400 ``field`` «exits»; gone — 404 ``gone``; ``rev`` — 409
       ``policy_changed``; what is missing — 409 ``need`` (``refs`` without ``reassign``; ``uses: ["subs"]`` — its
       subscriptions: nowhere to move them, never deleted silently); the keys to drop — the keys of the group in
       upstream-ru.txt — and ``moves`` with them gone and the group deleted. ``dry`` stops here: {ok, dry, rev, moves,
       drop: [ids], refs, uses, warnings} — nothing written but the count of ``rev``;
    2. the keys out of upstream-ru.txt in ONE write of the script, WITHOUT the state lock (``_drop_ru_keys``); then
       ``after_pool`` — their ids out of the groups, ``rev`` counted;
    3. the group out of the policy (``run``; the people to ``reassign``) — no ``rev`` compared: step 2 changed it, the
       checks of step 1 are made again on the state as it is now.

    Keys first: a key never stays in upstream-ru.txt without its group (with no Russian group left — out of every group,
    seen nowhere). Step 2 failed — nothing written (the script writes the file whole or not at all): the group and its
    keys as they were, the error as it is. Step 3 failed (the state busy, the gateway not applied, the group given to a
    person meanwhile) — the keys are gone, the group stays, empty: the error carries ``data.dropped`` (the ids gone) and
    ``data.rev`` (the version now), and the same DELETE with that ``rev`` finishes it (nothing left to drop); done —
    404 ``gone``. A key the group got between the steps (a subscription of a deleted Russian group: its keys go to the
    first Russian group) — 409 ``drop_more`` at step 3, the repeat drops it too.

    «Мимо выходов» (``run`` with ``direct_ok``, REV-direct-consent-all С2) — counted at step 1 too (the dry run says
    it, a refusal comes before the keys go) and again at step 3 under the lock.
    -> {ok, rev, moves, dropped: [ids], refs, uses, warnings}."""
    from . import ops
    box = {}
    plan = _group_out(gid, box, reassign=reassign, want_rev=want_rev, drop="plan")
    with state.transaction() as st0:
        cur = R.note(st0)
        new = copy.deepcopy(st0)
        out = plan(new) or {}
        moves = impact(st0, new) if dry else safe_impact(st0, new)
        stepped = copy.deepcopy(new)
        ops._model_steps(stepped, [])                   # «мимо выходов» on the state as the write saves it
        need = _dry_need(st0, stepped)
    drop = list(box.get("drop") or [])
    if dry:
        res = {"ok": True, "dry": True, "rev": cur, "moves": moves, "drop": drop,
               "warnings": list(out.pop("warnings", []))}
        res.update(dict((k, v) for k, v in out.items() if k not in res))
        res.update(need)
        return res
    if want_moves is not None and moves_sig(moves) != want_moves:
        raise moves_changed()
    _need_of(need, direct_ok)                           # before the keys go: they never come back
    pool0 = exits.pool_fallback(roles=exits.ROLES)
    dec0 = exits.decision(st0, pool_exits=pool0)
    dropped, warnings = _drop_ru_keys(runner, drop)
    if dropped:
        after_pool("group drop")
    try:
        ans = run(runner, _group_out(gid, {}, reassign=reassign, drop="final"), None, False, check=False,
                  what="group del %s with %d keys" % (gid, len(dropped)), direct_ok=direct_ok)
    except KaskadError as e:
        if dropped:
            e.data = dict(getattr(e, "data", None) or {}, dropped=dropped, rev=current_rev())
            util.log_action("GW policy: group del %s broke off, its keys are gone: %s" % (gid, ", ".join(dropped)))
        raise
    ops.flush_moved_devices(runner, st0, state.load(), before_pool=pool0, before_dec=dec0)
    if moves is not None:
        ans["moves"] = moves                    # counted before the keys went: what the person was shown
    ans["dropped"] = dropped
    ans["warnings"] = warnings + list(ans.get("warnings") or [])
    return ans


def _drop_ru_keys(runner, ids):
    """Step 2 of ``_group_drop``: every line of upstream-ru.txt with a key of ``ids`` — and a repeat of it («e-…-20N»:
    never left to take its place) — out in ONE write (``exitsubs.write_pool``: ``--egress-ru-apply``, its legs and gw
    apply, the bot untouched). The file changed meanwhile (code 3) — read and written again (REPLACE_TRIES), then
    ConflictError. A key no longer in the file is gone already. The script failed and the lines are there — its error
    (nothing written); the lines are gone (cut off after its write) — gone, its error a warning. A node with
    subscriptions — the id of the text of every line to subs-excluded.pending (SE §3.8, as ``ops._exit_del_ru``): no
    subscription brings them back. The journal gets the ids, never a key. -> (ids gone, warnings)."""
    from ..errors import ConflictError
    from . import exitsubs
    want = set(ids or ())
    if not want:
        return [], []

    def lines_of():
        cur = exits.pool_lines("ru")
        kept = exits.kept_ids()
        taken = set(exits.pool_id(l, kept) for l in exits.pool_lines("abroad"))
        rows = exits.line_ids(cur, "ru", taken)
        hit = [(i, n - exits.RU_INDEX_BASE) for i, n in rows if i in want or i.rsplit("-", 1)[0] in want]
        return cur, hit
    for _ in range(exitsubs.REPLACE_TRIES):
        cur, hit = lines_of()
        if not hit:
            return [], []
        places = set(k for _i, k in hit)
        out = [cur[k - 1] for k in sorted(places)]
        try:
            rc, warnings, _notes = exitsubs.write_pool(runner, "ru", cur, [l for k, l in enumerate(cur, 1)
                                                                            if k not in places], set())
        except KaskadError as e:
            if lines_of()[1]:
                raise                               # the lines are there: the script wrote nothing
            rc, warnings = 0, [str(e)]
        if rc != 0:
            continue
        if os.path.exists(exitsubs.path()):
            try:
                with open(exitsubs.pending_path(), "a", encoding="utf-8") as f:
                    f.write("".join(exits.exit_id(l) + "\n" for l in out))
                os.chmod(exitsubs.pending_path(), 0o600)
            except OSError:
                pass
        out = cur = None                            # the keys themselves are not kept longer than needed
        dropped = [i for i, _k in hit if i in want]
        util.log_action("GW group drop: keys out (ru): %s" % ", ".join(dropped))
        return dropped, warnings
    raise ConflictError(tr("gw_ops.exit.pool_changed"))


def _subs_group(ids, gid):
    """The subscriptions ``ids`` now give their keys to ``gid`` (``subs[].group``); the caller holds the lock of the
    subscriptions (``exitsubs._locked``)."""
    from . import exitsubs
    doc = exitsubs.load()
    for s in doc.get("subs") or []:
        if s.get("id") in ids:
            s["group"] = gid
    exitsubs.save(doc)


# ── one exit ───────────────────────────────────────────────────────────────

def _is_dup(eid):
    return isinstance(eid, str) and eid.count("-") == 2


def find_exit(st, eid, want_rev):
    """The order of «Объекта нет» (§7.9): an exit with an id of its own — 404 ``gone`` BEFORE the check of ``rev``; a
    repeat of a key ``e-…-N`` (its id moves with the lines above) — the check of ``rev`` first. -> rev now."""
    ids = pool_ids()
    if _is_dup(eid):
        cur = check_rev(st, want_rev)
        if eid not in ids:
            raise gone("exit", eid)
        return cur
    if eid not in ids:
        raise gone("exit", eid)
    return check_rev(st, want_rev)


def _exit_run(runner, eid, change, want_rev, dry, what, want_moves=None, direct_ok=None, flush=False,
              flush_moved=False):
    """A button over one exit: gone first, then ``rev``, then ``change(st)``; ``direct_ok`` — as ``run``."""
    def mutate(st):
        find_exit(st, eid, want_rev)
        return change(st) or {}
    return run(runner, mutate, None, dry, check=False, what=what, want_moves=want_moves, direct_ok=direct_ok,
               flush_exit=eid if (flush and not dry) else None, flush_moved=bool(flush_moved and not dry))


def exit_manual(runner, eid, how, want_rev=None, dry=False):
    """«В запас» / «Вернуть» / «Обслуживание» (§7.9 ``/manual``): ``exit_pref.manual``; «Вернуть» clears
    ``manual_why`` too and (not dry) asks the collector for the one-shot ``restore`` of the exit (``_restore_request``:
    what the watchdog holds — a rule, «упал», «нестабилен», the quota of the period — goes, the exit is «проверяется»
    until its next check; BRIEF-fix-groups-exits п. 4). -> {ok, state, rev, moves, warnings}."""
    if how not in MANUAL_STATES:
        raise bad_field("state")

    def change(st):
        model.set_exit(st, eid, manual=MANUAL_STATES[how])
        return {"state": how}
    out = _exit_run(runner, eid, change, want_rev, dry, "exit %s %s" % (eid, how), flush=(how == "maintenance"))
    if how == "restore" and not dry:
        _restore_request(eid)
    return out


_RESTORE_ID = re.compile(r"^e-[0-9a-f]{10}(-[0-9]{1,4})?$")


def _restore_request(eid, now=None):
    """The file ``<eid>`` in ``paths.gw_restore_dir()`` (0600, atomic; a repeat — the same file), taken by the next
    round of the collector (``collect.restore_take``). The name — an id the write above found in the pool (``find_exit``:
    ``e-`` and hex, a repeat ``-N``), so never a path of its own."""
    if not isinstance(eid, str) or not _RESTORE_ID.match(eid):
        return
    now = time.time() if now is None else now
    util.atomic_write(os.path.join(paths.gw_restore_dir(), eid), json.dumps({"at": int(now)}) + "\n", 0o600)


def exit_country(runner, eid, want_rev=None, dry=False):
    """«Принять новую страну» (§7.9 ``/country``): the country the exit shows now becomes the expected one
    (``exit_pref.country``: expected, accepted_at, notified emptied). Outside the fingerprint: ``rev`` stays.
    -> {ok, country, rev, moves, warnings}."""
    def change(st):
        rec = (exits.load_snapshot().get("exits") or {}).get(eid) or {}
        loc = ((rec.get("geo") or {}) if isinstance(rec.get("geo"), dict) else {}).get("loc")
        if not loc:
            raise _refuse("no_country", 409, CONFLICT, {"exit": eid})
        model.set_exit(st, eid, country={"expected": loc, "accepted_at": int(time.time()), "notified": []})
        return {"country": loc}
    return _exit_run(runner, eid, change, want_rev, dry, "exit %s country" % eid)


def exit_enabled(runner, eid, on, want_rev=None, dry=False):
    """Вкл/выкл выхода (§7.9 ``/enabled``). -> {ok, enabled, rev, moves, warnings}."""
    def change(st):
        model.set_exit(st, eid, enabled=bool(on))
        return {"enabled": bool(on)}
    return _exit_run(runner, eid, change, want_rev, dry, "exit %s %s" % (eid, "on" if on else "off"),
                     flush=not bool(on))


def _role_target(eid, group, confirm_role, want_rev):
    """T15 Q4 (SPEC-groups §2.2): the role ``group`` asks of exit ``eid`` when it is not the role of the file that holds
    its line (None — the same role, an unknown group or exit: ``change`` says why). Another role without
    ``confirm_role`` — 409 ``confirm_role``. ``rev`` and «gone» are checked here first (a short transaction): the move of
    the line changes the pool, so the later write does not compare ``rev`` again."""
    if group is None:
        return None
    from . import ops
    with state.transaction() as st0:
        find_exit(st0, eid, want_rev)
        t = P.group(_base(st0), group)
        block = cfg.blocked_by_exit(st0, eid, "ru_exit") if t is not None and t.get("role") == "ru" else []
    have = ops.role_of_exit(eid)
    if t is None or have is None or t.get("role", "abroad") == have:
        return None
    if not confirm_role:
        raise _refuse("confirm_role", 409, CONFLICT, dict({"exit": eid, "from": have, "to": group},
                                                          **({"block": block} if block else {})))
    return t.get("role", "abroad")


def _resolve_target_tier(tiers, tier):
    """Resolve destination tier inside a group for ``exit_move`` (#137511): exact tier id (``t2``),
    1-based tier index (``2`` or ``"2"``), or ``"new"`` (creates a new tier up to ``P.MAX_TIERS``). -> tier dict."""
    if tier == "new":
        if len(tiers) >= P.MAX_TIERS:
            raise bad_field("tier")
        ids = set(x.get("id") for x in tiers if isinstance(x, dict))
        n = len(tiers) + 1
        while "t%d" % n in ids:
            n += 1
        dst = P.default_tier("t%d" % n)
        tiers.append(dst)
        return dst
    if isinstance(tier, int) and not isinstance(tier, bool):
        if 1 <= tier <= len(tiers) and isinstance(tiers[tier - 1], dict):
            return tiers[tier - 1]
        raise bad_field("tier")
    if isinstance(tier, str):
        dst = next((x for x in tiers if isinstance(x, dict) and x.get("id") == tier), None)
        if dst is not None:
            return dst
        if tier.isdigit():
            idx = int(tier) - 1
            if 0 <= idx < len(tiers) and isinstance(tiers[idx], dict):
                return tiers[idx]
    raise bad_field("tier")


def exit_move(runner, eid, group=None, tier=None, confirm_role=False, want_rev=None, dry=False, want_moves=None,
              direct_ok=False):
    """«Перенести в группу» / «Добавить выход» (§7.9 ``/move``): out of its tier into ``tier`` of ``group`` (none —
    the ``new_exits_tier`` of the group; ``group=None`` with ``tier`` moves between tiers within the exit's current
    group, #137511; ``tier="new"`` creates a new tier in the group). Another role — 409 without ``confirm_role`` (T15).
    -> {ok, rev, moves, warnings}. A change of role (T15 Q4, SPEC-groups §2.2): the line moves between upstream.txt and
    upstream-ru.txt as it is — the id of the exit stays (``ops.exit_role_move``) — then the exit goes into ``group``
    and its state, windows, expected country and old pins are reset (``ops.role_reset``); ``dry`` moves nothing. Atomic
    (REV-s1-q4 С2, SEC-s1-q4 З-1): the group, the tier and the check of the policy (``_save``) run dry BEFORE the line
    moves; the write of the policy failed after the move — the line goes back (the error of the write is told; the key
    is where it was), the way back failed too — an honest error. Into a group that goes «напрямую» when its exits fail:
    the devices on this exit go past the exits — only with ``direct_ok`` (``run``; REV-direct-consent-all С2; another
    role — asked by the dry run before the line moves too)."""
    from . import ops
    to_role = _role_target(eid, group, confirm_role, want_rev)
    what = "exit %s move %s" % (eid, group or ("tier:%s" % tier))
    moved = None

    def change(st):
        # 3.3.7.16 Ф2: who goes to «блок» if ``exit:<eid>`` of the sources of the levels breaks — counted on the state
        # as it acts now, before the policy of this write is built (a source broken already is not listed)
        pre_block = cfg.blocked_by_exit(st, eid, "ru_exit")
        pool = pool_rows()
        if to_role is not None:                         # dry: the exit as it will be (its file, so its role)
            pool = [dict(e, role=to_role) if e.get("id") == eid else e for e in pool]
        doc = _base_w(st, pool)
        src, src_ti = P.tier_of(doc, eid)
        target_gid = group if group is not None else (src.get("id") if isinstance(src, dict) else None)
        t = P.group(doc, target_gid)
        if t is None:
            raise bad_field("group", tr("gw_policy_ops.group_target", field="group", value=target_gid))
        # into a Russian group — their people go to «блок» (the compile of this write); the dry run, the answer and
        # the 409 list them (``block``, when any)
        block = pre_block if t.get("role") == "ru" else []
        if src is not None and src.get("role", "abroad") != t.get("role", "abroad") and not confirm_role:
            raise _refuse("confirm_role", 409, CONFLICT, dict({"exit": eid, "from": src.get("id"), "to": target_gid},
                                                              **({"block": block} if block else {})))
        from . import layouts
        tiers = t.get("tiers") or []
        if not tiers:
            tiers = t["tiers"] = [P.default_tier("t1")]
        same_tier = False
        if tier is not None and tier != "":
            dst_pre = None if tier == "new" else _resolve_target_tier(tiers, tier)
            same_tier = (src is t and src_ti is not None and dst_pre is tiers[src_ti])
        if not same_tier:
            for g in doc.get("groups") or []:
                for x in (g.get("tiers") or []) if isinstance(g, dict) else []:
                    if isinstance(x, dict) and eid in (x.get("exits") or []):
                        x["exits"] = [e for e in x["exits"] if e != eid]
                        (x.get("weights") or {}).pop(eid, None)
                        if g is not t:
                            layouts.collapse(g)             # 3.3.7.21: a level of its template left empty goes
            layouts.forget_out(doc, [eid])                  # moved by hand: no template keeps it out any more
            if tier is not None and tier != "":
                dst = _resolve_target_tier(tiers, tier)
                if layouts.has_template(t):
                    t["layout"] = layouts.without_template(t["layout"])    # a level chosen by hand: «Своя расстановка»
                dst.setdefault("exits", []).append(eid)
            else:
                # new_exits_tier; a Russian group — a tier of its own (§6.6); a group with a template — the level of its
                # rule (3.3.7.21); the template leaves it out — moved by hand, so the template gives way («Своя
                # расстановка») and the exit goes by new_exits_tier
                dst = P.place_in(doc, t, eid, layouts.Facts())
                if dst == "out":
                    layouts.forget_out(doc, [eid])
                    t["layout"] = layouts.without_template(t["layout"])
                    dst = P.place_in(doc, t, eid)
        else:
            dst = tiers[src_ti]
        _new, warnings = _save(st, doc, P.stored(st), pool)
        out = {"group": target_gid, "tier": dst.get("id"), "warnings": warnings}
        if block:                                       # the key only when somebody goes to «блок» (CONTRACT §4)
            out["block"] = block
        if moved:                                       # the files of the reset — after the save (REV-s1-q4-2 З-1)
            out["role"] = {"from": moved["from"], "to": moved["to"], "id": eid,
                           "reset": ops.role_reset_state(st, eid)}
        return out
    if to_role is None or dry:
        return _exit_run(runner, eid, change, want_rev, dry, what, want_moves, direct_ok=direct_ok, flush_moved=True)
    # С2 (REV-s1-q4): every refusal before the line moves
    pre = _exit_run(runner, eid, change, want_rev, True, what, direct_ok=direct_ok)
    if want_moves is not None and moves_sig(pre.get("moves") or []) != want_moves:
        raise moves_changed()                           # KT3-9 (``--yes``): the moves a person agreed to — before the line
    _need_of(pre, direct_ok)                            # «мимо выходов» — before the line moves too
    st_pre = state.load()
    pool_pre = exits.pool_fallback(roles=exits.ROLES)
    dec_pre = exits.decision(st_pre, pool_exits=pool_pre)
    moved = ops.exit_role_move(runner, eid, to_role)
    if moved is None:                                   # moved meanwhile: the policy as usual
        return _exit_run(runner, eid, change, None, False, what, want_moves, direct_ok=direct_ok, flush_moved=True)
    try:
        ans = _exit_run(runner, eid, change, None, False, what, want_moves, direct_ok=direct_ok)    # rev checked above
    except Exception as e:
        if _group_of_exit(eid) == group:                # the policy is written (a later step failed): the move stands
            _reset_files(eid, None)
            raise
        try:
            ops.exit_role_back(runner, moved)           # REV-s1-q4-2 З-1: at its place, not at the end of the file
        except Exception as back:
            util.log_action("GW policy: %s broke off, the key stays in the file of %s" % (what, to_role))
            raise KaskadError(tr("gw_ops.exit.role_move_half", id=eid, err=str(e), back=str(back)))
        util.log_action("GW policy: %s refused, the key back in the file of %s" % (what, moved["from"]))
        raise
    _reset_files(eid, ans)
    ops.flush_moved_devices(runner, st_pre, state.load(), before_pool=pool_pre, before_dec=dec_pre)
    if pre.get("block") and "block" not in ans:        # 3.3.7.16 Ф2: counted before the line moved (then the source
        ans["block"] = pre["block"]                     # of the levels is broken already and lists nobody)
    return ans


def _reset_files(eid, ans):
    """``ops.role_reset_files`` once the move stands (its state saved); what it reset — into the answer's ``role``."""
    from . import ops
    try:
        if state.held():
            done = ops.role_reset_files(eid)
        else:           # REV-s1-q4-3 П-1: the collector reads and writes the snapshot and pins.json under the state lock
            with state.locked():
                done = ops.role_reset_files(eid)
    except (OSError, ValueError, KaskadError) as e:
        util.log_action("GW exit role: %s — the reset of its files failed: %s" % (eid, util.redact(str(e))))
        return
    role = (ans or {}).get("role")
    if isinstance(role, dict):
        role["reset"] = list(role.get("reset") or []) + done


def _group_of_exit(eid):
    """The id of the group whose tier holds ``eid`` in the saved policy (None — none, or unreadable)."""
    try:
        g = P.group_of(P.load(state.load()), eid)
    except (KaskadError, ValueError, OSError):
        return None
    return g.get("id") if isinstance(g, dict) else None


def _quota_body(q):
    if q is None:
        return None
    if not isinstance(q, dict):
        raise bad_field("quota")
    extra = [k for k in q if k not in QUOTA_KEYS]
    if extra:
        raise bad_field("quota." + sorted(extra)[0])
    return dict(q)


_KEEP = object()


def exit_mute_notify(runner, eid, mute, want_rev=None, dry=False):
    """Per-exit push notification mute toggle (q27): stores ``mute_notify`` in ``exit_policy.exit_prefs``.
    Suppresses bot push alerts for this exit while keeping live status and logs intact. -> {ok, id, mute_notify, rev}."""
    if not isinstance(mute, bool):
        raise bad_field("mute_notify")

    def change(st):
        pool = pool_rows()
        doc = _base_w(st, pool)
        P.set_exit_mute_notify(doc, eid, mute)
        _new, warnings = _save(st, doc, P.stored(st), pool)
        return {"id": eid, "mute_notify": mute, "warnings": warnings}
    return _exit_run(runner, eid, change, want_rev, dry, "exit %s mute %s" % (eid, "on" if mute else "off"))


def _remap_routes(st, old_eid, new_eid, pool=None):
    """Remap ``exit:<old_eid>`` -> ``exit:<new_eid>`` across sources (ugroups/templates), users, devices,
    and default route via the official setters (SPEC F2 ``GuardTest`` compliant)."""
    if not old_eid or not new_eid or old_eid == new_eid:
        return 0
    old_via, new_via = "exit:" + old_eid, "exit:" + new_eid
    n = cfg.retarget_route(st, old_via, new_via)
    gw = model.gw(st)
    # Keep disabled and custom rules as well as built-ins. A normalized view
    # omits some stored items and may introduce synthetic default entries.
    rules = gw.get("rules_priority")
    if isinstance(rules, dict) and isinstance(rules.get("items"), list):
        for item in rules["items"]:
            if isinstance(item, dict) and item.get("action") == old_via:
                item["action"] = new_via
                n += 1
    for bucket in ("users", "devices"):
        for obj in gw.get(bucket) or ():
            if not isinstance(obj, dict):
                continue
            r = obj.get("route")
            if isinstance(r, dict) and r.get("via") == old_via:
                model.set_route(obj, new_via, r.get("fail"), st=st, pool=pool)
                n += 1
    dr = (gw.get("routes") or {}).get("default")
    if isinstance(dr, dict) and dr.get("via") == old_via:
        model.set_default_route(st, new_via, dr.get("fail"), pool=pool)
        n += 1
    return n


def _remap_pins_file(old_eid, new_eid, role="abroad"):
    """Remap ``old_eid`` -> ``new_eid`` in pins.json across all groups and ``gw_all`` (q19)."""
    if not old_eid or not new_eid or old_eid == new_eid:
        return False
    from . import pins as PN
    try:
        doc = PN.read()
    except (OSError, ValueError):
        return False
    changed = False
    for gp in (doc.get("groups") or {}).values():
        if not isinstance(gp, dict):
            continue
        for p in (gp.get("pins") or {}).values():
            if isinstance(p, dict) and p.get("exit") == old_eid:
                p["exit"] = new_eid
                changed = True
    old_tag = exits.tag(old_eid, role)
    if doc.get("gw_all") == old_tag:
        doc["gw_all"] = exits.tag(new_eid, role)
        changed = True
    if changed:
        PN.Store().save(doc, force=True)
    return changed


def _remap_snapshot_file(old_eid, new_eid, fallback_rec=None):
    """Carry persisted snapshot record ``old_eid`` -> ``new_eid`` in exits.json smoothly (q19 + #121586)."""
    if not old_eid or not new_eid or old_eid == new_eid:
        return False
    try:
        snap = exits.load_snapshot()
    except (OSError, ValueError):
        return False
    ex = snap.get("exits")
    if not isinstance(ex, dict):
        return False
    src = ex.pop(old_eid, None)
    if src is None:
        if not isinstance(fallback_rec, dict):
            return False
        src = fallback_rec
    rec = copy.deepcopy(src)
    rec.pop("last_try", None)
    rec.pop("try_seen", None)
    rec.pop("try_mono", None)
    rec.pop("unknown_since", None)
    rec.pop("proxy_udp", None)
    ex[new_eid] = rec
    if isinstance(snap.get("pool"), list):
        snap["pool"] = [new_eid if x == old_eid else x for x in snap["pool"]]
    exits.save_snapshot(snap, state=True)
    return True


def _extract_edit_line(raw_key, parser):
    """Extract and validate a single pool key line from ``raw_key`` (link, vpn://, or AWG .conf) for ``exit_edit`` (q19)."""
    text = str(raw_key or "").strip()
    if text.lower().startswith(("http://", "http-proxy://", "socks5://", "socks://")):
        # Editing accepts one proxy URI. Never pass an http:// URL to a subscription fetcher.
        from . import proxy_import
        try:
            text = proxy_import.to_link(proxy_import.parse_link(text))
        except ValueError:
            raise bad_field("raw_key", tr("gw_policy_ops.edit_bad_key")) from None
    if not text or exits.is_subscription(text):
        raise bad_field("raw_key", tr("gw_policy_ops.edit_bad_key"))
    if parser is not None and callable(getattr(parser, "extract", None)):
        try:
            with exits._quiet():
                got = parser.extract(text) or []
        except Exception:
            got = []
        if len(got) != 1 or not isinstance(got[0], str) or not got[0].strip():
            raise bad_field("raw_key", tr("gw_policy_ops.edit_bad_key"))
        line = got[0].strip()
    else:
        if "\n" in text or "\r" in text:
            raise bad_field("raw_key", tr("gw_policy_ops.edit_bad_key"))
        line = text
    if "\n" in line or "\r" in line or not (line.startswith("awg://") or exits.link_proto(line)):
        raise bad_field("raw_key", tr("gw_policy_ops.edit_bad_key"))
    if line.startswith("awg://"):
        try:
            rec = exits._awg_record(parser, line[6:])
            ep = (rec.get("peer") or {}).get("endpoint")
            h, p = exits._addr_host_port(ep)
            if not h or not p:
                raise ValueError("endpoint")
            exits.valid_exit_host(h)
        except Exception:
            raise bad_field("raw_key", tr("gw_policy_ops.edit_bad_key"))
    else:
        addr = exits.key_address(line, parser)
        h, p = exits._addr_host_port(addr)
        if not h or not p:
            raise bad_field("raw_key", tr("gw_policy_ops.edit_bad_key"))
        exits.valid_exit_host(h)
    return line


def exit_edit(runner, eid, host=None, port=None, raw_key=None, want_rev=None, dry=False, want_moves=None, udp=None):
    """Update an exit's endpoint (``host``/``port`` or ``raw_key``) in place (q19 #138198) while preserving its
    group/tier placement, exact position, custom label, exit_pref, and ``mute_notify`` flag, remapping
    ``old_eid -> new_eid`` across policy, pins, traffic totals, routes and priority rules. Validate
    before touching the pool and roll back on save failure. Never log or return key secrets."""
    if _is_dup(eid):
        raise KaskadError(tr("panel.api.dupExit"), code=CONFLICT, data={"exit": eid.rsplit("-", 1)[0]})
    if host is None and port is None and raw_key is None and udp is None:
        raise bad_field("host", tr("gw_policy_ops.edit_nothing"))
    if raw_key is not None and (host is not None or port is not None or udp is not None):
        raise bad_field("raw_key", tr("gw_policy_ops.edit_bad_key"))

    try:
        parser = exits.load_parser(runner)
    except KaskadError:
        parser = None

    def _read_pool_target():
        ids_map = exits.kept_ids()
        f_role, f_idx, f_lines = None, None, None
        others = []
        for role in P.ROLES:
            lines = exits.pool_lines(role)
            for idx, ln in enumerate(lines):
                cur_id = exits.pool_id(ln, ids_map)
                if cur_id == eid and f_role is None:
                    f_role, f_idx, f_lines = role, idx, list(lines)
                else:
                    others.append((cur_id, ln))
        return ids_map, f_role, f_idx, f_lines, others

    fd = _pool_lock(KNOWN_LOCK_WAIT)
    if fd is None:
        raise LockedError(tr("gw_exitsubs.pool_busy"))
    try:
        ids_map, found_role, found_idx, old_lines, all_other = _read_pool_target()
    finally:
        os.close(fd)
    if found_role is None:
        raise gone("exit", eid)

    old_line = old_lines[found_idx]
    if udp is not None and (type(udp) is not bool or exits.link_proto(old_line) != "socks5"):
        raise bad_field("udp", tr("gw_policy_ops.edit_bad_key"))
    if raw_key is not None:
        new_line = _extract_edit_line(raw_key, parser)
    else:
        try:
            new_line = exits.rewrite_endpoint(old_line, host=host, port=port, parser=parser, udp=udp)
        except KaskadError as e:
            field = "port" if (port is not None and host is None) else "host"
            raise Refused(str(e), "field", 400, USAGE, {"field": field})
    new_eid = exits.pool_id(new_line, ids_map)
    new_pk = exits.peer_key(new_line, parser)
    for other_id, other_ln in all_other:
        if new_eid == other_id:
            raise _refuse("edit_dup", 409, CONFLICT, {"exit": other_id}, id=other_id)
        if exits.peer_key(other_ln, parser) == new_pk and not exits._distinct_awg_domain_port(new_line, other_ln, parser):
            raise _refuse("edit_dup", 409, CONFLICT, {"exit": other_id}, id=other_id)

    from . import exitsubs, proxy_exit
    new_addr = exits.host_port(exits.key_address(new_line, parser))
    changed = (new_line != old_line)
    owner = None
    if changed and exits.link_proto(old_line) in proxy_exit.PROTOS and exits.peer_key(old_line, parser) == new_pk:
        owner = (exitsubs.owners().get(eid) or {}).get("sub")
        if owner:
            new_eid = eid
            if raw_key is not None and exits.link_proto(new_line) == "socks5":
                udp = proxy_exit.pool_label(new_line)["udp"]
    saved_snap_rec = copy.deepcopy(((exits.load_snapshot() or {}).get("exits") or {}).get(eid))
    undo = {}

    def _mutate(st, check_old=True, commit=False):
        if check_old:
            find_exit(st, eid, want_rev)
        pool = pool_rows()
        if check_old and new_eid != eid:
            pool_for_base = pool
        elif not check_old and new_eid != eid:
            # pool file already holds new_eid; build base with eid so _base_w doesn't place new_eid separately
            pool_for_base = [dict(e, id=eid, tag=exits.tag(eid, e.get("role") or found_role))
                             if e.get("id") == new_eid else e for e in pool]
        else:
            pool_for_base = pool
        doc = _base_w(st, pool_for_base)
        grp, ti = P.tier_of(doc, eid)
        gid = grp.get("id") if isinstance(grp, dict) else None
        tid = (grp.get("tiers") or [{}])[ti].get("id") if isinstance(grp, dict) and ti is not None else None
        if new_eid != eid:
            P.remap_exit(doc, eid, new_eid)
            ex_map = model.gw(st)["exits"]
            if eid in ex_map:
                ex_map[new_eid] = copy.deepcopy(ex_map.pop(eid))
            pool_save = [dict(e, id=new_eid, tag=exits.tag(new_eid, e.get("role") or found_role), host=new_addr)
                         if e.get("id") == eid else e for e in pool_for_base]
            _remap_routes(st, eid, new_eid, pool=pool_save)
        else:
            pool_save = pool_for_base
        _new, warnings = _save(st, doc, P.stored(st), pool_save)
        if new_eid != eid:
            from . import collect
            # Validate the existing file before replacing the pool. On commit
            # take the freshest counters under the state lock.
            src = collect._traffic_doc(strict=True)["exits"].get(eid)
            if commit:
                if src is not None:
                    # Preserve daily/period totals and warning thresholds. The new
                    # hardware counters (including Vision's node counter) have no
                    # comparable baseline until the first reading of the new leg.
                    moved = dict(src, last={"rx": None, "tx": None})
                    undo["traffic"] = collect.replace_traffic_records({eid: None, new_eid: moved})
                undo["pins"] = _remap_pins_file(eid, new_eid, found_role)
                undo["snapshot"] = _remap_snapshot_file(eid, new_eid, fallback_rec=saved_snap_rec)
        elif owner and commit:
            # An edited subscription keeps its id. Discard only its previous UDP probe, as on id remap.
            snapshot = exits.load_snapshot()
            rec = snapshot["exits"].get(eid)
            if isinstance(rec, dict) and rec.pop("proxy_udp", None) is not None:
                exits.save_snapshot(snapshot, state=False)
        return {"id": new_eid, "old_id": eid, "changed": changed, "host": new_addr,
                "group": gid, "tier": tid, "warnings": warnings}

    # Always validate dry first (gone, rev, policy, want_moves) BEFORE touching the pool file
    pre = run(runner, lambda st: _mutate(st, check_old=True, commit=False), None, True, check=False,
              what="exit %s edit" % eid)
    if dry:
        return pre
    if want_moves is not None and moves_sig(pre.get("moves") or []) != want_moves:
        raise moves_changed()
    if not changed:
        return run(runner, lambda st: _mutate(st, check_old=True, commit=True), None, False, check=False,
                   what="exit %s edit" % eid)

    # Verify the pool line has not changed under lock, then release lock before calling exitsubs.write_pool
    # (which locks the pool itself, rebuilds live AWG legs + bot egress, and runs gw apply).
    fd = _pool_lock(KNOWN_LOCK_WAIT)
    if fd is None:
        raise LockedError(tr("gw_exitsubs.pool_busy"))
    try:
        current = _read_pool_target()
    finally:
        os.close(fd)
    # The duplicate check used BOTH files and the map of subscription ids. A new peer in the other file
    # can invalidate it even though the original line is unchanged.
    if current != (ids_map, found_role, found_idx, old_lines, all_other):
        raise policy_changed(current_rev())
    with exitsubs.proxy_edit(owner, eid, old_line, new_line, udp):
        new_lines = list(old_lines)
        new_lines[found_idx] = new_line

        try:
            rc, wp_warnings, _wp_notes = exitsubs.write_pool(runner, found_role, old_lines, new_lines, set())
        except Exception:
            # The script may report failure after it has replaced the pool file.
            if exits.pool_lines(found_role) == new_lines:
                exitsubs.write_pool(runner, found_role, new_lines, old_lines, set())
            raise
        if rc == exitsubs.RC_POOL_CHANGED:
            raise policy_changed(current_rev())

        try:
            ans = run(runner, lambda st: _mutate(st, check_old=False, commit=True), None, False, check=False,
                      what="exit %s edit" % eid)
            if wp_warnings:
                ans["warnings"] = list(ans.get("warnings") or []) + list(wp_warnings)
            return ans
        except Exception:
            try:
                if undo:
                    from . import collect
                    with state.locked():
                        if undo.get("traffic"):
                            collect.replace_traffic_records(undo["traffic"])
                        if undo.get("pins"):
                            _remap_pins_file(new_eid, eid, found_role)
                        if undo.get("snapshot"):
                            _remap_snapshot_file(new_eid, eid, fallback_rec=saved_snap_rec)
            finally:
                exitsubs.write_pool(runner, found_role, new_lines, old_lines, set())
            raise


def exit_set(runner, eid, name=None, quota=_KEEP, speed_skip=None, allow_duplicate=False, want_rev=None, dry=False,
             via="panel", mute_notify=None):
    """The form of an exit (§7.9 ``PUT /api/gw/exits/<id>``): ``name`` (outside ``rev``), ``quota`` (only its five
    settings; None — removed), ``speed_skip`` and ``mute_notify`` (with ``rev``). The order of the checks is the HTTP
    layer's (the body), then here: gone, the repeat of a key, ``rev``, the name. -> {ok, rev, moves?, id, pref}."""
    if quota is not _KEEP:
        quota = _quota_body(quota)
    if speed_skip is not None and not isinstance(speed_skip, bool):
        raise bad_field("speed_skip")
    if mute_notify is not None and not isinstance(mute_notify, bool):
        raise bad_field("mute_notify")
    pol_part = quota is not _KEEP or speed_skip is not None or mute_notify is not None
    if not pol_part and name is not None and not dry:
        # a name alone (T13, SPEC-stage1-rename §3.2): the light write — no config has it, no apply, ``rev`` unchanged
        from . import rename
        r = rename.rename(runner, "exit", eid, name, allow_duplicate=allow_duplicate, via=via)
        return {"ok": True, "rev": r["rev"], "id": eid, "pref": r["pref"], "warnings": [], "rename": r}

    def mutate(st):
        if _is_dup(eid):
            raise KaskadError(tr("panel.api.dupExit"), code=CONFLICT, data={"exit": eid.rsplit("-", 1)[0]})
        if eid not in pool_ids():
            raise gone("exit", eid)
        if pol_part:
            check_rev(st, want_rev)
        clean = None
        if name is not None:
            clean = _exit_name(st, eid, name, allow_duplicate)
        kw = {}
        if quota is not _KEEP:
            kw["quota"] = quota
        p = _set_exit(st, eid, name=clean, speed_skip=speed_skip, **kw)
        if mute_notify is not None:
            pool = pool_rows()
            doc = _base_w(st, pool)
            P.set_exit_mute_notify(doc, eid, mute_notify)
            _save(st, doc, P.stored(st), pool)
        pref_out = copy.deepcopy(p)
        if mute_notify is not None:
            pref_out["mute_notify"] = mute_notify
        return {"id": eid, "pref": pref_out}
    out = run(runner, mutate, None, dry, check=False, what="exit %s set" % eid)
    if not pol_part:
        out.pop("moves", None)
    return out


def _exit_name(st, eid, name, allow):
    """The name of an exit: «» — the name by the key again; else ``names.check``, a duplicate of a SHOWN name of another
    exit — 409 ``confirm_duplicate`` without ``allow``."""
    if not isinstance(name, str):
        raise bad_field("name")
    if not name.strip():
        return ""
    try:
        from .. import names
        clean = names.check(name, "exit")
    except KaskadError as e:
        raise Refused(str(e), "field", 400, USAGE, dict(getattr(e, "data", None) or {}, field="name"))
    items = []
    try:
        for e in exits.pool(None):
            if e["id"] != eid:
                items.append((e["id"], exits.label(st, e)))
    except KaskadError:
        pass
    from .. import names
    dup = names.duplicates(items, clean, eid)
    if dup and not allow:
        raise _refuse("confirm_duplicate", 409, CONFLICT, {"need": "confirm_duplicate", "duplicates": dup},
                      name=clean)
    return clean


# ── objects with their own ``ver`` ─────────────────────────────────────────

def route_ver(obj):
    """``ver`` of the route of a person or a device (its own ``route``; with T15 — and ``ru_via``). 3.3.7.16 Ф2: and
    the mark of the compile on it (``cfg_src.route``, only when there is one — the ``ver`` of everybody else stays
    the same): the same route moved to another source (a group of users, a template) is another thing an open window
    showed («как у группы «…»») — 409 ``object_changed`` (REV-3316-a2 С-1)."""
    obj = obj or {}
    doc = {"route": obj.get("route")}
    src = obj.get("cfg_src")
    if isinstance(src, dict) and src.get("route") is not None:
        doc["cfg_src"] = src.get("route")
    return ver_of(doc)


def default_route_ver(st):
    return ver_of((model.peek(st)["routes"] or {}).get("default"))


def set_route(runner, what, ref, via, fail=None, want_ver=None, dry=False, direct_ok=False):
    """The route of a person (``what`` = "user"), a device ("device") or the node ("default", ``ref`` None) with its
    ``ver`` (§7.9): compared under the lock of the write; ``dry`` — the moves by the policy now and the ``ver`` now.
    -> {ok, ver, moves, warnings, user|device|route}.

    3.3.7.16 Ф2 (REV-3316-a2 С-1): «inherit» of a user or a device with a source of the levels (his group of users,
    a template) is «как выше» — the compile of the write gives him the path of the source, not of the node. When the
    write sends devices past the exits more than before (``cfg.diff`` ``direct``) — by «как выше» or by an explicit
    route (стенд T-3316: «напрямую» over a group «блок»), the write needs ``direct_ok`` — 409 ``direct_ok`` with the
    list, nothing written (the contract of the writes of the path, §3 п. 2); with it — a line in the journal. The
    window of the panel asks before and sends ``direct_ok`` itself (``routeSummary(...).leaks``); the dry run answers
    that list as ``direct``. A user with no device to list whose next device would go so — the same 409 with
    ``data.direct`` = [] (``cfg.users_direct``; the window repeats it by ``directAgain``). The node's route
    («default») — the same rule (``cfg.default_direct``, 03.11): its own path past the exits more than before needs
    ``direct_ok`` even with no device to list. The dry run says it at once (``_dry_direct``: ``need``)."""
    box = {}
    from . import cfg

    def leak(old, new, obj):
        """The devices the write of the route of ``obj`` sends past the exits more than before ([] — none): one rule
        with ``ops.user_route``/``device_route`` (CLI, MCP, the bot) — ``cfg.route_direct``."""
        return cfg.route_direct(old, new, obj)

    def mutate(st):
        if what == "default":
            check_ver(default_route_ver(st), want_ver)
            r = model.set_default_route(st, via, fail or model.kept_fail(st, "default"))
            box["ver"] = default_route_ver(st)
            return {"route": copy.deepcopy(r)}
        obj = model.get_user(st, ref) if what == "user" else model.get_device(st, ref)
        check_ver(route_ver(obj), want_ver)
        model.set_route(obj, via or "inherit", fail or model.kept_fail(st, what, obj), st=st)
        box["id"] = obj.get("id")
        return {}

    def saved(old, new):
        """3.3.7.16 Ф2: the object and its ``ver`` as saved — after the compile («inherit» of a member of a group of
        users gives him the path of his group at once); «мимо выходов» by that path — only with ``direct_ok``."""
        if what == "default":                    # the node's route: the same rule (решение координатора 03.11)
            box["node"] = cfg.default_direct(old, new)
            cfg.need_direct_ok_default(box["node"], direct_ok)
        else:
            obj = (model.find_user if what == "user" else model.find_device)(new, box["id"])
            box["direct"] = leak(old, new, obj)
            cfg.need_direct_ok({"direct": box["direct"]}, direct_ok)
            box["users"] = cfg.users_direct(old, new, obj) if what == "user" and obj is not None else []
            cfg.need_direct_ok_users(box["direct"], box["users"], direct_ok)  # his next devices too (п. 2, 03.11)
            box["obj"] = copy.deepcopy(obj)
            box["ver"] = route_ver(obj)
    if dry:
        with state.transaction() as st:
            cur = R.note(st)
            new = copy.deepcopy(st)
            if what == "default":
                v0 = default_route_ver(st)
            else:
                v0 = route_ver(model.get_user(st, ref) if what == "user" else model.get_device(st, ref))
            mutate(new)
            from . import ops
            ops._model_steps(new, [])
            moves = impact(st, new)
            res = {"ok": True, "dry": True, "rev": cur, "ver": v0, "moves": moves, "warnings": []}
            res.update(_dry_direct(st, new, what, None if what == "default" else
                                   (model.find_user if what == "user" else model.find_device)(new, box["id"])))
        return res
    out = run(runner, mutate, None, check=False, after=saved, flush_moved=True, route_only=True)
    out["ver"] = box.get("ver")
    if what != "default":
        out[what] = box.get("obj")
    obj = out.get(what) or {}
    util.log_action("GW %s route: %s -> %s" % (what, obj.get("id") or "default",
                                                ((obj.get("route") or out.get("route") or {}).get("via") or "inherit")))
    if box.get("direct") or box.get("users"):          # confirmed («мимо выходов», С-1; своим маршрутом — T-3316)
        util.log_tr(cfg.direct_ok_log_key(via), n=len(box.get("direct") or ()), name=str(obj.get("name") or ""),
                    id=str(obj.get("id") or ""))
    if box.get("node") is not None:                     # the node's route past the exits, confirmed
        util.log_tr("gw_cfg.log.direct_ok_default", n=len(box["node"]))
    return out


def _dry_direct(old, new, what, obj):
    """«Что изменится» of the dry run of ``set_route`` about «мимо выходов» (REV-merge-16-into-17 З2: the dry run named
    only the devices, the write then asked): ``direct`` — the devices, ``direct_users`` — the users with none of
    theirs listed whose next devices go so (``cfg.unlisted``), ``default`` — the node's route itself; ``need:
    "direct_ok"`` — the write without ``direct_ok`` is refused. Nothing to ask — {}."""
    from . import cfg
    out = {}
    if what == "default":
        direct = cfg.default_direct(old, new)
        if direct is None:
            return out
        out["default"] = True
        users = []
    else:
        direct = cfg.route_direct(old, new, obj)
        users = cfg.unlisted(direct, cfg.users_direct(old, new, obj)) if what == "user" and obj is not None else []
    if direct:
        out["direct"] = direct
    if users:
        out["direct_users"] = users
    if direct or users or out.get("default"):
        out["need"] = "direct_ok"
    return out


def _speed_now(st):
    return copy.deepcopy((_base(st).get("probes") or {}).get("speed") or {})


def speed_get(st=None):
    """``GET /api/gw/probes/speed``: the speed test common to the node (§3.2) and its ``ver``."""
    st = state.load() if st is None else st
    sp = _speed_now(st)
    out = dict((k, sp.get(k)) for k in SPEED_KEYS)
    out["ver"] = ver_of(sp)
    return out


def speed_set(body, want_ver=None):
    """``PUT /api/gw/probes/speed`` (§7.9): the five settings, checked (§3.2), compared by ``ver``; written in a
    ``state.transaction`` without an apply (the unit of probes reads them every run, §5.7); ``rev`` untouched."""
    if not isinstance(body, dict):
        raise bad_field("speed")
    extra = [k for k in body if k not in SPEED_KEYS and k != "ver"]
    if extra:
        raise bad_field(sorted(extra)[0])
    with state.transaction() as st:
        pool = pool_rows()
        doc = _base_w(st, pool)
        sp = copy.deepcopy((doc.get("probes") or {}).get("speed") or {})
        check_ver(ver_of(sp), want_ver)
        for k in SPEED_KEYS:
            if k in body:
                sp[k] = body[k]
        doc.setdefault("probes", {})["speed"] = sp
        _save(st, doc, P.stored(st), pool)
        R.note(st)
        out = speed_get(st)
    util.log_action("GW policy: speed test %s" % json.dumps(dict((k, out.get(k)) for k in SPEED_KEYS), sort_keys=True))
    return dict(out, ok=True)


def notify_get(st=None):
    """``GET /api/notify`` (§8.1): the switches of the pushes and ``flap_summary`` as they act, and ``ver`` of the whole
    ``gateway.notify``."""
    st = state.load() if st is None else st
    n = model.notify(st)
    return {"push": dict(n.get("push") or {}), "flap_summary": bool(n.get("flap_summary")), "ver": ver_of(n)}


def notify_set(push=None, flap_summary=None, want_ver=None):
    """``PUT /api/notify``: the switches given (the known kinds only, bools) and ``flap_summary``; ``ver`` compared under
    the lock. -> as notify_get + ok."""
    if push is not None:
        if not isinstance(push, dict):
            raise bad_field("push")
        for k, v in push.items():
            if k not in model.NOTIFY_PUSH:
                raise bad_field("push." + str(k))
            if not isinstance(v, bool):
                raise bad_field("push." + str(k))
    if flap_summary is not None and not isinstance(flap_summary, bool):
        raise bad_field("flap_summary")
    with state.transaction() as st:
        check_ver(ver_of(model.notify(st)), want_ver)
        g = model.gw(st)
        n = g.get("notify") if isinstance(g.get("notify"), dict) else {}
        if push is not None:
            n["push"] = dict(n.get("push") or {}, **push)
        if flap_summary is not None:
            n["flap_summary"] = flap_summary
        g["notify"] = n
        out = notify_get(st)
    util.log_action("GW notify: %s" % json.dumps({"push": push, "flap_summary": flap_summary}, sort_keys=True))
    return dict(out, ok=True)


def metrics_get(st=None):
    """The size of metrics.db (``gateway.metrics_max_mb``, 64 by default; T3) and its ``ver``."""
    st = state.load() if st is None else st
    v = model.peek(st).get("metrics_max_mb")
    from . import metrics
    cur = v if isinstance(v, int) and not isinstance(v, bool) and v > 0 else None
    return {"max_mb": cur or metrics.MAX_MB, "default": metrics.MAX_MB, "ver": ver_of(cur)}


def metrics_set(max_mb, want_ver=None):
    if isinstance(max_mb, bool) or not isinstance(max_mb, int) or not METRICS_MB[0] <= max_mb <= METRICS_MB[1]:
        raise bad_field("max_mb", tr("gw_policy_ops.metrics_bad", lo=METRICS_MB[0], hi=METRICS_MB[1]))
    with state.transaction() as st:
        check_ver(metrics_get(st)["ver"], want_ver)
        model.gw(st)["metrics_max_mb"] = max_mb
        out = metrics_get(st)
    util.log_action("GW metrics: max %d MB" % max_mb)
    return dict(out, ok=True)


def _activity_ver(st):
    a = model.peek(st).get("activity")
    return ver_of(a if isinstance(a, dict) else None)


def activity_get(st=None):
    """«Хранить историю активности» (SPEC-activity ACT-8, §6.4; «Настройки › Хранение данных», Н1): ``keep`` (on by
    default), its ``ver``, what the history holds now — ``since`` (the first window kept), ``bytes`` (roughly), ``db``
    (sqlite3 and the base are there) — and how long each step is kept."""
    st = state.load() if st is None else st
    from . import metrics
    info = metrics.dev_info()
    return {"keep": model.activity_keep(st), "ver": _activity_ver(st), "db": info["db"], "since": info["since"],
            "bytes": info["bytes"], "kept": {"m5_hours": metrics.KEEP["dev_m5"] // 3600,
                                             "h1_days": metrics.KEEP["dev_h1"] // metrics.DAY,
                                             "d1_days": metrics.KEEP["dev_d1"] // metrics.DAY}}


def activity_set(keep, want_ver=None):
    """Turn the history of activity on or off (``gateway.activity.keep``) by its ``ver`` (409 — changed elsewhere).
    Off: the collector stops writing and erases dev_* within its next round (≤ 5 min, ACT-8)."""
    if not isinstance(keep, bool):
        raise bad_field("keep")
    with state.transaction() as st:
        check_ver(_activity_ver(st), want_ver)
        model.gw(st)["activity"] = {"keep": keep}
    util.log_action("GW activity: history %s" % ("on" if keep else "off"))
    return dict(activity_get(), ok=True)


def activity_wipe(dry=False, now=None):
    """«Удалить историю активности» (№41) — «Хранить» stays as it is: dev_* and their marks erased now
    (``metrics.wipe_dev``: one transaction beside the collector, ``meta.dev_wiped`` = ``now``); the collector writes
    nothing counted before it (the windows that began at or before ``now`` — of its accumulator, /run, a round that was
    under way). «Хранить» off — 409 ``activity_off`` (the history is erased by the switch already); no sqlite3 — 409
    ``nosqlite``; no base yet — 409 ``nodb``; the base locked or failing — 409 ``db_busy``, nothing erased.
    ``dry`` — {ok, dry, bytes, since}: what would go (``dev_info``), nothing erased. -> {ok, freed (bytes erased),
    …activity_get()}."""
    from . import metrics
    if not model.activity_keep(state.load()):
        raise _refuse("activity_off", 409, CONFLICT, text=tr("gw_policy_ops.activity.off"))
    if not metrics.available():
        raise _refuse("nosqlite", 409, CONFLICT, text=tr("gw_policy_ops.activity.nosqlite"))
    info = metrics.dev_info()
    if not info["db"]:
        raise _refuse("nodb", 409, CONFLICT, text=tr("gw_policy_ops.activity.nodb"))
    if dry:
        return {"ok": True, "dry": True, "bytes": info["bytes"], "since": info["since"]}
    from . import limits
    with limits._maybe_locked():
        st = state.load()
        if not model.activity_keep(st):
            raise _refuse("activity_off", 409, CONFLICT, text=tr("gw_policy_ops.activity.off"))
        at = int(time.time() if now is None else now)
        periods = limits.quota_periods(st, now=at) if limits.has_active_quotas() else {}
        res, why = metrics.wipe_dev(at, periods=periods) if periods else metrics.wipe_dev(at)
    if why in ("nosqlite", "nodb"):
        raise _refuse(why, 409, CONFLICT, text=tr("gw_policy_ops.activity." + why))
    if why:
        raise _refuse("db_busy", 409, CONFLICT, text=tr("gw_policy_ops.activity.busy"))
    util.log_action("GW activity: the history of activity wiped — %d rows erased" % (res["rows"] + res["nodes"]))
    return dict(activity_get(), ok=True, freed=res["bytes"])


def tz_get():
    """``GET /api/settings/time`` (§3.7, §7.4): the zone of the node, of the OS, the clock, the offset, NTP (None —
    unknown), the zones of the system database, a warning, ``ver``."""
    from .. import tz
    name = tz.name()
    now = time.time()
    out = {"tz": name, "os_tz": _os_tz(), "now": int(now), "offset": tz.offset(now), "ntp": _ntp(),
           "zones": zones(), "ver": ver_of(name)}
    w = tz.warning()
    if w:
        out["warn"] = w
    return out


def tz_set(name, want_ver=None):
    """``PUT /api/settings/time``: the zone of the node (KASKAD_TZ) compared by ``ver`` under the state lock (the
    writers of the zone take it). A bad name — 400 ``field``."""
    from .. import tz
    with state.locked():
        check_ver(ver_of(tz.name()), want_ver)
        try:
            tz.set_name(name)
        except ValueError as e:
            raise bad_field("tz", str(e))
    util.log_action("TZ: %s" % tz.name())
    _bench_timer()
    return dict(tz_get(), ok=True)


def _bench_timer():
    """A new zone moves the lines of the timer of the schedule (§2.4: the zone is the suffix of OnCalendar): ``apply``.
    A failing systemctl — a line of the journal; the zone is saved."""
    from ..bench import sched_unit
    runner = sched_unit.system_runner()
    if runner is None:
        return
    try:
        r = sched_unit.apply(runner, state.load())
        if not r.get("applied"):
            util.log_tr("bench.log.sched_not_applied", why=r.get("why") or "-")
    except Exception:                                # noqa: BLE001 — the timer never fails the save of the zone
        pass


def _os_tz():
    try:
        link = os.readlink("/etc/localtime")
        if "zoneinfo/" in link:
            return link.split("zoneinfo/", 1)[1]
    except OSError:
        pass
    raw = util.read_text("/etc/timezone")
    return (raw or "").strip() or None


def _ntp():
    """The clock synchronised (the kernel's flag); None — not known here."""
    try:
        import ctypes
        import ctypes.util

        class _Timex(ctypes.Structure):
            _fields_ = [("modes", ctypes.c_uint)] + [("f%d" % i, ctypes.c_long) for i in range(40)]
        libc = ctypes.CDLL(ctypes.util.find_library("c") or None, use_errno=True)
        if hasattr(libc, "adjtimex"):
            tx = _Timex()
            rc = libc.adjtimex(ctypes.byref(tx))
            if rc >= 0:
                return rc != 5
    except Exception:                                   # noqa: BLE001 — not Linux
        pass
    return None


ZONE_AREAS = ("Africa", "America", "Antarctica", "Arctic", "Asia", "Atlantic", "Australia", "Europe", "Indian",
              "Pacific")


def zones():
    """The names of the zones of the system database (the areas of IANA and «UTC»), sorted."""
    from .. import tz
    out = []
    for area in ZONE_AREAS:
        root = os.path.join(tz.ZONEINFO, area)
        for dirpath, _dirs, files in os.walk(root):
            for f in files:
                n = os.path.relpath(os.path.join(dirpath, f), tz.ZONEINFO)
                if tz.valid_name(n):
                    out.append(n)
    if os.path.exists(os.path.join(tz.ZONEINFO, "UTC")):
        out.append("UTC")
    return sorted(set(out))


ERROR_CODE = ERROR                         # (kept for the CLI: a refusal without its own code)


# ── the fields of stage 1 in the rows of the exits (GET /api/gw/exits, ``gw exits --json``) ──

def _reason(code):
    """``rule:<id>`` -> {code: rule, args: {rule: id}}; else {code, args: {}}."""
    c = str(code)
    if ":" in c:
        head, _, tail = c.partition(":")
        return {"code": head, "args": {head: tail}}
    return {"code": c, "args": {}}


LAST_POINT_S = 600          # the last minute point of an exit is «now» while it is at most this old


def rtt_keep_s(grp):
    """How old the last measured response of an exit of ``grp`` may be to stand for «now» (Л3, «Отклик —»): the HTTP
    probe of an idle AmneziaWG exit runs once in max(12 * base_P, 120, eff_P) s (``awg_rtt_period``) — a minute without
    traffic has no rtt_med; at least LAST_POINT_S, else the scheduled idle HTTP interval and a minute of slack."""
    base = P.freq_p(grp)
    hp = int(P.awg_rtt_period(base, traffic=False))
    pace = P.pace_of(grp)
    cads = ((base, P.STANDBY_TIER_S, P.IDLE_ECO_S) if pace == "eco"
            else (base, P.IDLE_SMART_S, P.STANDBY_TIER_S) if pace == "smart" else (base,))
    eff = max([((hp + int(c) - 1) // int(c)) * int(c) for c in cads if int(c) > 0] or [hp])
    return max(LAST_POINT_S, eff + 60)


def _last_metrics(ids, now, keep=None):
    """{eid: {"rtt_ms", "loss_pct", "jitter_ms", "ts"}} of the last minute point of metrics.db (≤ LAST_POINT_S old) and
    {eid: {"mbps", "ts", "up"[, "up_short"]}} of the last good speed test (``up`` — its upload, ``_up_of``); no base — empty. ``rtt_ms`` — of the last minute with a measured
    response within ``keep[eid]`` s (default LAST_POINT_S) while the last minute has good probes (``ok`` > 0; a dead
    exit keeps «—»): the probe of an idle exit is not in every minute (stand it1 Н-2), «Все выходы › Отклик» said «—»
    for a working exit while «Выходы · час» showed its last value."""
    from . import metrics
    pts, speed = {}, {}
    conn = metrics._reader()
    if conn is None or not ids:
        return pts, speed
    try:
        for eid in ids:
            r = conn.execute("SELECT ts, rtt_med, loss, jitter, ok FROM m1 WHERE exit = ? ORDER BY ts DESC LIMIT 1",
                             (eid,)).fetchone()
            if r and now - r[0] <= LAST_POINT_S:
                rtt = r[1]
                if rtt is None and (r[4] or 0) > 0:     # the exit answers this minute: its response of a minute ago
                    q = conn.execute("SELECT rtt_med FROM m1 WHERE exit = ? AND ts >= ? AND rtt_med IS NOT NULL "
                                     "ORDER BY ts DESC LIMIT 1",
                                     (eid, now - ((keep or {}).get(eid) or LAST_POINT_S))).fetchone()
                    rtt = q[0] if q else None
                pts[eid] = {"ts": r[0], "rtt_ms": metrics._round(rtt), "loss_pct": metrics._round(r[2]),
                            "jitter_ms": metrics._round(r[3])}
            s = conn.execute("SELECT ts, mbps FROM speed WHERE exit = ? AND ok = 1 ORDER BY ts DESC LIMIT 1",
                             (eid,)).fetchone()
            if s:
                up, short = _up_of(conn, eid, s[0])
                speed[eid] = dict({"mbps": metrics._round(s[1]), "ts": s[0], "up": up}, **({"up_short": True} if short else {}))
    except Exception:                                   # noqa: BLE001 — a broken base: no history, the rest works
        pass
    finally:
        try:
            conn.close()
        except Exception:                               # noqa: BLE001
            pass
    return pts, speed


def _up_of(conn, eid, ts):
    """(Mbit/s, short) of the upload of the speed test ``(eid, ts)`` (metrics.db SCHEMA 5, ``speed_up``); (None, False)
    — not measured, or a base the collector has not taken up to 5 yet (no table: the download still shows). ``short``
    — a good row with ``why`` «short»: the body went faster than the warm-up, the number has the TCP/TLS start in it
    (``fetch._up_mbps``; the ¼ of the planned test — REV-groups-exits-all З2): the panel shows «≈ ↑»."""
    from . import metrics
    try:
        r = conn.execute("SELECT mbps, why FROM speed_up WHERE exit = ? AND ts = ? AND ok = 1", (eid, ts)).fetchone()
    except Exception:                                   # noqa: BLE001
        return None, False
    return (metrics._round(r[0]), r[1] == "short") if r else (None, False)


def _quota_view(st, eid, q, now):
    """The whole quota of an exit (§7.9: the settings and the counters) or None."""
    if not isinstance(q, dict):
        return None
    from . import pins as PN
    from .. import tz
    out = dict((k, q.get(k)) for k in QUOTA_KEYS)
    try:
        doc = PN.traffic_read()
        z = tz.zone()
        used = PN.used(doc, eid, q, now, z)
        out["used_gb"] = round(used / 1e9, 2)
        lim = P.quota_gb(q)
        out["pct"] = int(min(999, round(100.0 * used / (lim * 1e9)))) if lim is not None else None
        out["reset"] = PN.next_reset(q, now, z, start=PN.period_of(doc, eid, q, now, z))
    except Exception:                                   # noqa: BLE001 — no counters yet
        out.update(used_gb=None, pct=None, reset=None)
    out["paused_until"] = None
    return out


def exit_fields(st, rows, snap=None, now=None):
    """The rows of ``exits.public`` with the fields of stage 1 (§7.9 ``GET /api/gw/exits``, in place): ``health``
    (ok/degraded/standby/off/unknown — the ``state`` of §7.9; ``state`` keeps the words of 3.3.5: alive/dead/unknown),
    ``reasons`` [{code, args}], ``group``, ``tier``, ``devices``, ``rtt_ms``, ``loss_pct``, ``jitter_ms``,
    ``country``, ``speed`` {mbps, ts, up[, up_short]} (``up`` — Mbit/s of the upload of that test, None — not measured;
    ``up_short`` true — measured shorter than the warm-up, «≈ ↑»),
    ``quota`` (whole) | None, ``speed_skip``, ``probe_mb_day``, ``last_check_ts``, ``recovering``, ``off_until``,
    ``unstable``, ``unstable_until``, ``manual``, ``manual_why``, ``state_since``, ``rules_on`` (``_rules_on``),
    ``rtt_norm`` (ms | None, ``_rtt_norm``). -> rows."""
    from . import latency, live, pins as PN
    now = time.time() if now is None else now
    snap = exits.load_snapshot() if snap is None else snap
    # A sample may still be within its own TTL after the collector has stopped. Neither
    # the snapshot nor the minute history may put a live reading back into the CLI rows.
    collecting = live.fresh(live.read()[1])
    recs = snap.get("exits") or {}
    pool = pool_rows()
    pol = _base(st, pool)
    kinds = P.pool_kinds(pool)
    pins_doc = PN.read()
    on = {}
    # the pins of the ACTIVE devices, as «Схема» and ``gw groups`` count them (review of 2g): a device paused since the
    # last round is not «on» its exit — the card of «Группы» names its level by these counts (``nowLine``)
    active = set(d.get("id") for d in model.devices(st) if model.device_active(st, d))
    for g in (pins_doc.get("groups") or {}).values():
        for did, p in ((g or {}).get("pins") or {}).items():
            if isinstance(p, dict) and p.get("exit") and did in active:
                on[p["exit"]] = on.get(p["exit"], 0) + 1
    ids = [r.get("id") for r in rows if r.get("id")]
    keep = {eid: rtt_keep_s(P.tier_of(pol, eid)[0]) for eid in ids}
    pts, speed = _last_metrics(ids, now, keep=keep)
    for r in rows:
        eid = r.get("id")
        rec = recs.get(eid) if isinstance(recs.get(eid), dict) else {}
        hs, _shown = exits.health_of(rec) if rec else ("unknown", None)
        pref = model.exit_pref(st, eid) if eid and "-" not in eid[2:] else model.exit_pref(st, "")
        grp, ti = P.tier_of(pol, eid)
        m = pts.get(eid) or {}
        geo = rec.get("geo") if isinstance(rec.get("geo"), dict) else {}
        q = _quota_view(st, eid, pref.get("quota"), now)
        if q is not None and hs == "off" and "quota" in (rec.get("reasons") or []) and q.get("action") == "remove":
            q["paused_until"] = q.get("reset")
        kind = kinds.get(eid) or ("xray" if exits.is_xray(r) else "awg")
        checked = pref["enabled"] and not r.get("gw_off") and not r.get("problem")
        measured = checked and collecting
        recent = rec if measured else {}
        if r.get("udp") and not measured:
            r["udp_status"] = "unknown"
        rank = latency.metrics(recent, now, r)
        live_state = r.get("state") if "state" in r else exits.state_of(rec)
        filt_on = bool(
            r.get("role", "abroad") == "abroad"
            and checked
            and model.enabled(st)
            and hs in ("ok", "degraded")
            and live_state == "alive"
            and rec.get("alive") is not False
            and isinstance(rec.get("filtered"), dict)
            and rec["filtered"].get("on") is True
        )
        if not filt_on:
            r.pop("filter_warning", None)
        r.update({
            "health": hs, "reasons": [_reason(x) for x in (rec.get("reasons") or []) if x != "filtered" or filt_on],
            "group": grp.get("id") if grp else None,
            "tier": grp["tiers"][ti].get("id") if grp is not None else None,
            "devices": on.get(eid, 0),
            **latency.view(recent, now, keep.get(eid, LAST_POINT_S), m.get("rtt_ms") if measured else None, r),
            "loss_pct": m.get("loss_pct"), "jitter_ms": m.get("jitter_ms"),
            "country": geo.get("loc"), "country_expected": (pref.get("country") or {}).get("expected"),
            "speed": speed.get(eid), "quota": q, "speed_skip": bool(pref.get("speed_skip")),
            "probe_mb_day": probe_mb_day(pol, grp, kind, pool) if grp is not None else None,
            "last_check_ts": m.get("ts") or (snap.get("at") if rec else None),
            "recovering": bool(rec.get("recovering")), "off_until": rec.get("off_until"),
            "unstable": bool(rec.get("unstable")), "unstable_until": rec.get("unstable_until"),
            "filtered": filt_on,
            "filter_domains": (sorted(str(k) for k, v in (rec["filtered"].get("domains") or {}).items() if v != "ok")
                               if filt_on else []),
            "manual": pref.get("manual"), "manual_why": pref.get("manual_why"),
            # 03.11 «Сняты сторожем»: since when in this state and the rules that took it out (what they saw)
            "state_since": _ts(rec.get("state_since")), "rules_on": _rules_on(rec),
            # the norm of the response (the median of its hourly medians, as the rules «к норме» take it): «обычно
            # N мс» of «Лучший отклик» too (BRIEF-fix-groups-exits п. 3)
            "rtt_rank_ms": rank["rtt"], "http_rank_ms": rank["http_rank_ms"],
            "udp_transport": kind == "awg" or rank["udp"], "rank_loss_pct": latency.loss(recent),
            "rtt_norm": _rtt_norm(rec) if checked and latency.matches(r, rec.get("tcp_target")) else None})
    return rows


def _rtt_norm(rec):
    """TCP baseline of the current endpoint only. A previous route norm is a different series."""
    from . import latency
    base = latency.norm(rec)
    return round(base, 1) if base else None


def _ts(v):
    return int(v) if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) and v > 0 else None


def _rules_on(rec):
    """[{"id", "then", "since", "metric", "value", "threshold", "unit"}] — the active rules of a record of the snapshot
    (``health.snapshot``: ``rules.<id>`` {active, then, info, since}); the hold — of the rule in the policy."""
    out = []
    rules = rec.get("rules") if isinstance(rec.get("rules"), dict) else {}
    for rid, rh in sorted(rules.items(), key=lambda kv: str(kv[0])):
        if not isinstance(rid, str) or not isinstance(rh, dict) or rh.get("active") is not True:
            continue
        info = rh.get("info") if isinstance(rh.get("info"), dict) else {}
        val = info.get("value")
        out.append({"id": rid[:64], "then": rh.get("then") if isinstance(rh.get("then"), str) else None,
                    "since": _ts(rh.get("since")), "metric": info.get("metric") if isinstance(info.get("metric"), str)
                    else None, "value": val if isinstance(val, (int, float, str, bool)) else None,
                    "threshold": info.get("threshold") if isinstance(info.get("threshold"), (int, float, str))
                    and not isinstance(info.get("threshold"), bool) else None,
                    "unit": info.get("unit") if isinstance(info.get("unit"), str) else None})
        if info.get("metric") == "rtt":
            out[-1]["rtt_kind"] = "tcp" if info.get("rtt_kind") == "tcp" else "route"
    return out[:16]
