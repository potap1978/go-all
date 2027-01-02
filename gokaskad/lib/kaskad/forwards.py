"""Forwards on engine nft: the logic behind ``kaskadctl fwd ...`` (later also the bash menu and the bot).

Every change follows one order (docs/k3/SPEC-wave1.md §3.6–3.7):

    under state.locked(): load -> refuse unless engine nft (UnsupportedError, code 5)
    -> conflict checks (unless --force, or the same proto:port is being replaced)
    -> new state COPY -> nft.apply(copy) FIRST -> state.save(copy) -> util.log_action (2.x text)

so a failed apply leaves state.json and /var/log/kaskad.log untouched. ``add`` also makes sure
the iptables compat rule is there (no iptables: nothing to do; refused: a warning in
``result["apply"]["warnings"]``), so the forward works at once under UFW/Docker.

Log lines are the 2.x ones: ``ADD rule: tcp :443 -> 203.0.113.5:443 (name)`` (without the
parentheses when there is no name), ``DELETE rule: tcp :443 -> 203.0.113.5:443``,
``FLUSH all kaskad rules`` — in the language of the server (catalog journal.fwd.*: RU as in 2.x, EN «ADD forward:»…).
"""

import copy

from . import compat, conflicts, names, nft, snapshot, state, sysrun, util
from .errors import ERROR, USAGE, ConflictError, KaskadError, StateError, UnsupportedError
from .i18n import tr


def require_nft(st):
    if st.get("engine") != "nft":
        raise UnsupportedError(tr("forwards.legacy_engine"))


def _fmt_host(to):
    s = str(to)
    return "[%s]" % s if ":" in s else s


def describe(f):
    """``tcp: :443 -> 203.0.113.5:443`` (or ``[2001:db8::1]:443`` for IPv6) — the line 2.x printed."""
    return "%s: :%d -> %s:%d" % (f["proto"], int(f["port"]), _fmt_host(f["to"]), int(f["to_port"]))


def legacy_line(f, traffic=False):
    """``tcp|443|203.0.113.5:443`` (+ ``|packets|bytes``) — the format of 2.x get_rules_list."""
    s = "%s|%d|%s:%d" % (f["proto"], int(f["port"]), _fmt_host(f["to"]), int(f["to_port"]))
    if traffic:
        s += "|%d|%d" % (int(f.get("packets", 0)), int(f.get("bytes", 0)))
    return s


def _log_add(f):
    kw = {"proto": f["proto"], "port": f["port"], "to": _fmt_host(f["to"]), "to_port": f["to_port"]}
    if f.get("name"):
        util.log_tr("journal.fwd.add_named", name=f["name"], **kw)
    else:
        util.log_tr("journal.fwd.add", **kw)


def _log_edit(f):
    kw = {"proto": f["proto"], "port": f["port"], "to": _fmt_host(f["to"]), "to_port": f["to_port"]}
    if f.get("name"):
        util.log_tr("journal.fwd.edit_named", name=f["name"], **kw)
    else:
        util.log_tr("journal.fwd.edit", **kw)


def _key(proto, port):
    try:
        return state.parse_proto(proto), state.parse_port(port)
    except StateError as e:
        raise KaskadError(str(e), code=USAGE)


def list_forwards(st, runner, traffic=False):
    """Forwards of ``st`` (copies, sorted by port/proto). With ``traffic`` each gets ``packets``
    and ``bytes`` from the live counters (0 when the table or the counter is missing) and
    ``live`` = the table could be read. Without ``traffic`` no command is run."""
    require_nft(st)
    rows = [dict(f) for f in state.sort_forwards(list(st.get("forwards") or []))]
    if traffic:
        try:
            live = nft.read_live(runner)
        except KaskadError:
            live = None
        has_v6 = any(state.forward_family(r) == 6 for r in rows)
        live6 = None
        if has_v6:
            try:
                live6 = nft.read_live6(runner)
            except KaskadError:
                live6 = None
        counters = (live or {}).get("counters") or {}
        counters6 = (live6 or {}).get("counters") or {}
        for r in rows:
            is6 = state.forward_family(r) == 6
            c = (counters6 if is6 else counters).get(nft.counter_name(r["proto"], r["port"])) or {}
            r["packets"] = int(c.get("packets", 0))
            r["bytes"] = int(c.get("bytes", 0))
            r["live"] = (live6 is not None) if is6 else (live is not None)
    return rows


def add_forward(proto, port, to, to_port, name="", force=False, runner=None, new_only=False, family=None):
    """Add or replace the forward proto/port -> to:to_port (IPv4 or global/ULA IPv6). Returns {"ok", "forward",
    "replaced" (old record or None), "apply" (nft.apply result)}. Raises KaskadError: code 2 bad arguments,
    3 conflict (``data`` = {"kind", "conflicts"}; ``new_only`` and the forward exists — {"exists": record}),
    5 engine legacy, 1 nft failed."""
    runner = runner or sysrun.default_runner()
    if name not in (None, ""):
        name = names.check(name, "forward")          # T13: a new name — a refusal, never a silent cut (USAGE)
    raw = {"proto": proto, "port": port, "to": to, "to_port": to_port, "name": name, "origin": "k3"}
    if family is not None:
        raw["family"] = family
    try:
        rec = state.normalize_forward(raw, stamp=True)
    except StateError as e:
        raise KaskadError(str(e), code=USAGE)
    with state.locked():
        st = state.load()
        require_nft(st)
        old = state.find_forward(st, rec["proto"], rec["port"])
        if old is not None and new_only:
            raise ConflictError(tr("forwards.exists", proto=rec["proto"], port=rec["port"],
                                   to=_fmt_host(old["to"]), to_port=old["to_port"]), data={"exists": old})
        if old is None and not force:
            found = conflicts.check(rec["proto"], rec["port"], runner)
            if found:
                raise ConflictError(conflicts.message(rec["proto"], rec["port"], found),
                                    data={"kind": found[0]["kind"], "conflicts": found})
        if old is not None:
            if not rec["name"]:
                rec["name"] = old["name"]
            if (old["to"], old["to_port"], state.forward_family(old)) == (
                    rec["to"], rec["to_port"], state.forward_family(rec)):
                rec["origin"] = old["origin"]
                rec["added"] = old["added"]
        new = copy.deepcopy(st)
        state.upsert_forward(new, rec)
        had_v6 = old is not None and state.forward_family(old) == 6
        result = nft.apply(new, runner, check_v6=had_v6) if had_v6 else nft.apply(new, runner)
        state.save(new)
        _log_add(rec)
        has_v6_now = nft.has_v6_forwards(new)
        _ensure_compat(runner, result, has_v6=has_v6_now)
        if had_v6 and not has_v6_now:
            _cleanup_v6_forwards(new, runner)
    return {"ok": True, "forward": rec, "replaced": old, "apply": result}


def edit(runner, proto, port, to=None, to_port=None, name=None, family=None, force=False, allow_duplicate=False,
         expected=None):
    """Edit an existing forward proto/port in place (q05/q06): updates destination IP (IPv4 or IPv6),
    destination port, comment/name, and/or explicit family atomically (``nft.apply(copy)`` FIRST, then
    ``state.save(copy)``). Preserves existing ``added`` and ``origin`` metadata. Rejects duplicate names
    with ``ConflictError(need="confirm_duplicate")`` unless ``allow_duplicate=True``. Rollback-safe on failure."""
    runner = runner or sysrun.default_runner()
    p, n = _key(proto, port)
    if to is None and to_port is None and name is None and family is None:
        raise KaskadError(tr("forwards.edit_empty"), code=USAGE)
    clean_name = None
    if name is not None:
        if isinstance(name, str) and not name.strip(" "):
            clean_name = ""
        else:
            clean_name = names.check(name, "forward")
    want_fam = None
    if family is not None:
        try:
            want_fam = state.parse_family(family)
        except StateError:
            raise KaskadError(tr("forwards.bad_family"), code=USAGE)
    with state.locked():
        st = state.load()
        require_nft(st)
        old = state.find_forward(st, p, n)
        if old is None:
            raise KaskadError(tr("forwards.missing", proto=p, port=n), code=ERROR, data={"gone": True})
        # The confirmation can be open while a second administrator edits this
        # port. Compare the displayed target and label under the write lock.
        if expected is not None and expected != (old["to"], int(old["to_port"]), old.get("name") or ""):
            raise ConflictError(tr("forwards.changed"), data={"stale": True})
        if clean_name:
            me = state.fwd_key(p, n)
            dup = names.duplicates([(state.fwd_key(x["proto"], x["port"]), x.get("name") or None)
                                    for x in st["forwards"]], clean_name, me)
            if dup and not allow_duplicate:
                raise ConflictError(tr("forwards.rename_dup", name=clean_name, ids=", ".join(dup)),
                                    data={"need": "confirm_duplicate", "duplicates": dup})
        raw = {
            "proto": p,
            "port": n,
            "to": old["to"] if to is None else to,
            "to_port": old["to_port"] if to_port is None else to_port,
            "name": old["name"] if clean_name is None else clean_name,
            "origin": old["origin"],
            "added": old["added"],
        }
        if want_fam is not None:
            raw["family"] = want_fam
        try:
            rec = state.normalize_forward(raw, default_origin=old["origin"], stamp=False)
        except StateError as e:
            raise KaskadError(str(e), code=USAGE)
        new = copy.deepcopy(st)
        # Preserve old["added"] verbatim (upsert_forward uses stamp=True which would stamp empty legacy added)
        old_in_new = state.find_forward(new, p, n)
        if old_in_new is not None:
            new["forwards"].remove(old_in_new)
        new["forwards"].append(rec)
        new["forwards"] = state.sort_forwards(new["forwards"])
        had_v6 = state.forward_family(old) == 6
        result = nft.apply(new, runner, check_v6=had_v6) if had_v6 else nft.apply(new, runner)
        state.save(new)
        _log_edit(rec)
        has_v6_now = any(state.forward_family(f) == 6 for f in new["forwards"])
        _ensure_compat(runner, result, has_v6=has_v6_now)
        if had_v6 and not has_v6_now:
            _cleanup_v6_forwards(new, runner)
    snapshot.bump()
    changed = []
    if old["to"] != rec["to"]:
        changed.append("to")
    if int(old["to_port"]) != int(rec["to_port"]):
        changed.append("to_port")
    if (old.get("name") or "") != (rec.get("name") or ""):
        changed.append("name")
    if state.forward_family(old) != state.forward_family(rec):
        changed.append("family")
    return {"ok": True, "forward": rec, "previous": dict(old), "changed": changed, "apply": result}


def _ensure_compat(runner, result, has_v6=False):
    """The compat rule is always there on engine nft (spec §3.3); a new forward must work at once
    under UFW/Docker, not a minute later when the watchdog would put a dropped rule back.
    When any IPv6 forward exists, also ensure the ip6tables FORWARD twin (compat.ensure6)."""
    try:
        compat.ensure(runner)
    except KaskadError as e:
        result.setdefault("warnings", []).append(str(e))
    if has_v6:
        try:
            compat.ensure6(runner)
        except KaskadError as e:
            result.setdefault("warnings", []).append(str(e))


def _cleanup_v6_forwards(st, runner):
    """Release compat6 and v6sys once the last IPv6 forward is removed and Gateway V6T is not active."""
    if nft.has_v6_forwards(st):
        return
    from .gw import model as gw_model, v6net, v6route, v6sys
    if gw_model.enabled(st) and st.get("engine") == "nft" and v6net.on(st):
        return
    if v6sys.recorded():
        v6route._off(runner, keep_fwd6=False)
    else:
        compat.remove6(runner)


def delete_forward(proto, port, runner=None):
    """Delete the forward proto/port. Returns {"ok", "removed" (record), "apply"}. Raises
    KaskadError code 1 if there is no such forward."""
    runner = runner or sysrun.default_runner()
    p, n = _key(proto, port)
    with state.locked():
        st = state.load()
        require_nft(st)
        old = state.find_forward(st, p, n)
        if old is None:
            raise KaskadError(tr("forwards.missing", proto=p, port=n), code=ERROR)
        new = copy.deepcopy(st)
        state.remove_forward(new, p, n)
        had_v6 = state.forward_family(old) == 6
        result = nft.apply(new, runner, check_v6=had_v6) if had_v6 else nft.apply(new, runner)
        state.save(new)
        if had_v6:
            _cleanup_v6_forwards(new, runner)
        util.log_tr("journal.fwd.delete", proto=p, port=n, to=_fmt_host(old["to"]), to_port=old["to_port"])
    return {"ok": True, "removed": old, "apply": result}


def flush_forwards(runner=None):
    """Delete every forward. Returns {"ok", "removed" (count), "forwards" (removed records), "apply"}."""
    runner = runner or sysrun.default_runner()
    with state.locked():
        st = state.load()
        require_nft(st)
        removed = list(st.get("forwards") or [])
        new = copy.deepcopy(st)
        new["forwards"] = []
        had_v6 = any(state.forward_family(f) == 6 for f in removed)
        result = nft.apply(new, runner, check_v6=had_v6) if had_v6 else nft.apply(new, runner)
        state.save(new)
        if had_v6:
            _cleanup_v6_forwards(new, runner)
        util.log_tr("journal.fwd.flush")
    return {"ok": True, "removed": len(removed), "forwards": removed, "apply": result}


def rename(proto, port, name, allow_duplicate=False, via="cli"):
    """The name of the forward proto/port (T13, SPEC-stage1-rename §3.2): ``names.check`` (a refusal — USAGE), ""
    — no name («tcp :8443» is shown); the same name of another forward — ConflictError with ``data.need =
    "confirm_duplicate"`` and ``data.duplicates`` (["tcp:8443", …]) unless ``allow_duplicate``. The name is not in nft:
    state.json alone, no apply. -> {"ok", "what": "forward", "id": "tcp:8443", "old", "name", "shown",
    "duplicates", "note"}."""
    p, n = _key(proto, port)
    clean = ""
    if not (name is None or isinstance(name, str) and not name.strip(" ")):
        clean = names.check(name, "forward")
    with state.locked():
        st = state.load()
        require_nft(st)
        f = state.find_forward(st, p, n)
        if f is None:
            raise KaskadError(tr("forwards.missing", proto=p, port=n), code=ERROR, data={"gone": True})
        me = state.fwd_key(p, n)
        dup = names.duplicates([(state.fwd_key(x["proto"], x["port"]), x.get("name") or None)
                                for x in st["forwards"]], clean, me) if clean else []
        if dup and not allow_duplicate:
            raise ConflictError(tr("forwards.rename_dup", name=clean, ids=", ".join(dup)),
                                data={"need": "confirm_duplicate", "duplicates": dup})
        old = f.get("name") or ""
        new = copy.deepcopy(st)
        state.find_forward(new, p, n)["name"] = clean
        state.save(new)
    snapshot.bump()
    if old != clean:
        util.log_action("RENAME forward %s: «%s» -> «%s» (via=%s)" % (me, old, clean, via))
    return {"ok": True, "what": "forward", "id": me, "old": old, "name": clean,
            "shown": clean or "%s :%d" % (p, n), "duplicates": dup, "note": tr("gw_rename.note.forward")}
