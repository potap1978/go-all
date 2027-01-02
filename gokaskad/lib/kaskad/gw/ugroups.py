"""Groups of users (3.3.7.16 Ф1; handoff/SPEC-R2-3316-2026-10-30.md §4 Ф1, handoff/briefs/CONTRACT-3316-cfg.md) —
plain functions on the dict state, as ``model``: callers hold the state lock and save (``ops._change``).

    st["gateway"]["ugroups"] = {"items": [{"id": "ug-1a2b3c", "name": "Семья", "users": ["u-1a2b3c4d", ...],
                                           "path"?: {...}, "cfg"?: {...}, <fields of a later version>}]}

A user is in at most one group; the members are kept by the group (never a field of the user). No key — no groups:
nothing here adds ``ugroups`` to a state that has none (a node without groups stays byte for byte).

Two ways in (REV-SPEC-R2 С-2):

* the READ is soft — ``load``, ``find``, ``group_of_user``: an item that is not a dict, has an id not of the form
  ``ug-<6 hex>`` or repeats an id read before does not act (it lies as it is); a uid of no user is dropped; a uid in
  two groups stays in the first by the order of ``items``; fields this version does not know (``paused``/``held``
  of a later one, ``note``) lie as they are and act on nothing. The read never changes ``st``;
* ``normalize(st, log)`` writes the read into ``st`` — ``ops._change`` calls it after every mutation, so after the
  first write of any kind a user is in exactly one group. It never raises.

The writers (``add``, ``rename``, ``set_members``, ``delete``, ``drop_user``) take ``st`` under the caller's lock.
3.3.7.13 and 3.3.7.15 do not know the key: their ``gw``/``peek`` leave it as it is, their ``_change`` copies the whole
state — a rollback keeps the groups (``tests/test_3316_ugroups_rollback.py``)."""

import copy
import random
import re

from .. import names
from ..errors import USAGE
from ..i18n import tr

KEY = "ugroups"
MAX = 50                                # groups on a node (SPEC-R2 Ф1)
ID = re.compile(r"^ug-[0-9a-f]{6}$")          # fullmatch only: «$» also takes a trailing newline (REV-3316-b2 П-1)
_USER_ID = re.compile(r"^u-[0-9a-f]{8}$")
_rng = random.SystemRandom()


def _refuse(text, key, data=None):
    """400 with its own word for the API (``key``: ``ugroup_limit``, ``ugroup_name_taken``, ``ugroup_no_user``,
    ``field``) — ``policy_ops.Refused``, answered by ``panel.routes.core_error`` as the refusals of the exit policy."""
    from .policy_ops import Refused
    return Refused(text, key, 400, USAGE, data)


# ── the soft read ──────────────────────────────────────────────────────────

def _doc(st):
    g = (st or {}).get("gateway")
    doc = g.get(KEY) if isinstance(g, dict) else None
    return doc if isinstance(doc, dict) else None


def _user_ids(st):
    g = (st or {}).get("gateway")
    us = g.get("users") if isinstance(g, dict) else None
    return set(u["id"] for u in us if isinstance(u, dict) and isinstance(u.get("id"), str)) if isinstance(us, list) \
        else set()


def _acting(st):
    """[(index in ``items``, raw item)] of the items that act: a dict with an id ``ug-<6 hex>`` not seen before."""
    doc = _doc(st)
    items = doc.get("items") if doc else None
    if not isinstance(items, list):
        return []
    out, seen = [], set()
    for i, it in enumerate(items):
        if isinstance(it, dict) and isinstance(it.get("id"), str) and ID.fullmatch(it["id"]) and it["id"] not in seen:
            seen.add(it["id"])
            out.append((i, it))
    return out


def _clean(acting, uids):
    """{id: [uids as they act]} and [(uid, kept id, [dropped ids])] — a uid of no user goes, a uid already in an earlier
    group goes (the first group by the order keeps him), a repeat inside one group goes."""
    taken, out, twice = {}, {}, {}
    for _i, it in acting:
        mine, seen = [], set()                      # REV-3316-a1 П-2: the checks by sets, not by lists
        raw = it.get("users")
        for u in raw if isinstance(raw, list) else ():
            if not isinstance(u, str) or u not in uids or u in seen:
                continue
            if u in taken:
                twice.setdefault(u, (taken[u], []))[1].append(it["id"])
                continue
            taken[u] = it["id"]
            mine.append(u)
            seen.add(u)
        out[it["id"]] = mine
    return out, [(u, keep, gone) for u, (keep, gone) in twice.items()]


def _view(it, users):
    v = copy.deepcopy(it)
    v["users"] = list(users)
    if not isinstance(v.get("name"), str) or not v["name"]:
        v["name"] = v["id"]                 # a hand edit without a name: the id is what can be shown
    return v


def load(st):
    """The groups as they act (deep copies, ``st`` untouched): [{"id", "name", "users", ...the rest as stored}]."""
    acting = _acting(st)
    members, _twice = _clean(acting, _user_ids(st))
    return [_view(it, members[it["id"]]) for _i, it in acting]


def find(st, gid):
    """The group ``gid`` as it acts, or None."""
    for v in load(st):
        if v["id"] == gid:
            return v
    return None


def group_of_user(st, uid):
    """The group of the user ``uid`` as it acts (the first by the order of ``items``), or None."""
    for v in load(st):
        if uid in v["users"]:
            return v
    return None


def ver(item):
    """``ver`` of a group (CONTRACT-3316-cfg «Версии»): of the group as it acts — ``load``'s view, so a uid an old version
    left behind (its ``del_user`` does not know the groups) changes nothing an open window shows."""
    from .policy_ops import ver_of
    return ver_of(item)


# ── normalize ──────────────────────────────────────────────────────────────

def normalize(st, log=None):
    """Write the soft read into ``st``: in the acting items ``users`` becomes the list as it acts (a uid of no user, a
    second group, a repeat — gone). No key, a key that is not a dict, ``items`` not a list — nothing (no key is ever
    added); items that do not act lie as they are. ``log`` — a list: (catalog key, kw) of the journal lines (the
    caller says them after the save). Twice in a row changes nothing the second time. -> True when ``st`` changed."""
    try:
        acting = _acting(st)
        if not acting:
            return False
        uids = _user_ids(st)
        members, twice = _clean(acting, uids)
        names_of = dict((it["id"], it.get("name") if isinstance(it.get("name"), str) else it["id"]) for _i, it in acting)
        changed, dropped = False, 0
        for _i, it in acting:
            raw = it.get("users")
            if raw is None:
                continue                    # no members written: none act, nothing to write
            want = members[it["id"]]
            if raw != want:
                if isinstance(raw, list):
                    dropped += sum(1 for u in raw if not isinstance(u, str) or u not in uids)
                it["users"] = list(want)
                changed = True
        if log is not None:
            for u, keep, gone in twice:
                log.append(("gw_cfg.log.ugroup_twice", {"user": u, "kept": names_of[keep], "kept_id": keep,
                                                        "dropped": ", ".join(names_of[g] for g in gone)}))
            if dropped:
                log.append(("gw_cfg.log.ugroup_dangling", {"n": dropped}))
        return changed
    except Exception:                       # noqa: BLE001 — a step of every write: a fault here never blocks one
        if log is not None:
            log.append(("gw_cfg.log.ugroup_normalize_failed", {}))
        return False


# ── writers (the caller holds the lock) ────────────────────────────────────

def _doc_w(st):
    """``gateway.ugroups`` for a write: made when absent; a value that is not a dict, ``items`` that are not a list
    (a hand edit: nothing of it acted) — replaced by an empty one."""
    from . import model
    g = model.gw(st)
    doc = g.get(KEY)
    if not isinstance(doc, dict):
        doc = {}
        g[KEY] = doc
    if not isinstance(doc.get("items"), list):
        doc["items"] = []
    return doc


def _raw(st, gid):
    """The acting raw item ``gid`` -> (doc, item) or ``policy_ops.gone`` (404 ``gone``, ``data.ugroup``)."""
    from . import policy_ops
    for _i, it in _acting(st):
        if it["id"] == gid:
            return _doc_w(st), it
    raise policy_ops.gone("ugroup", gid)


def _name(st, value, self_id=None):
    """A new name of a group: ``names.check`` (1..40, NFC, no control, invisible or bidi characters — a refusal, never
    a replacement); the same name as another group (``names.same``) — refused."""
    name = names.check(value, "group")
    if names.duplicates([(v["id"], v["name"]) for v in load(st)], name, self_id=self_id):
        raise _refuse(tr("gw_cfg.ugroup.name_taken", name=name), "ugroup_name_taken", {"field": "name"})
    return name


def _members(st, uids):
    """``uids`` checked: a list of ids of users that are there (repeats dropped, the order kept)."""
    if not isinstance(uids, (list, tuple)):
        raise _refuse(tr("gw_cfg.ugroup.users_list"), "field", {"field": "users"})
    have = _user_ids(st)
    out, seen = [], set()
    for u in uids:
        if not isinstance(u, str) or not _USER_ID.fullmatch(u) or u not in have:
            raise _refuse(tr("gw_cfg.ugroup.no_user", user=u if isinstance(u, str) else repr(u)[:40]),
                          "ugroup_no_user", {"field": "users", "user": u if isinstance(u, str) else None})
        if u not in seen:
            seen.add(u)
            out.append(u)
    return out


def _take(st, gid, uids):
    """The users ``uids`` out of every acting group but ``gid`` -> [{"user", "from": {"id", "name"}}] in the order of
    ``uids``. Every group — not only the first that acts: the user must end up in ``gid`` even when another one is
    earlier in ``items``."""
    moved, done = [], set()
    pos = {}
    for i, u in enumerate(uids):                    # REV-3316-a1 П-2: the order by a dict of indexes
        pos.setdefault(u, i)
    for _i, it in _acting(st):
        if it["id"] == gid or not isinstance(it.get("users"), list):
            continue
        out = [u for u in it["users"] if not (isinstance(u, str) and u in pos)]
        if len(out) != len(it["users"]):
            for u in it["users"]:
                if isinstance(u, str) and u in pos and u not in done:
                    done.add(u)
                    moved.append({"user": u, "from": {"id": it["id"], "name": it.get("name") if isinstance(
                        it.get("name"), str) else it["id"]}})
            it["users"] = out
    moved.sort(key=lambda m: pos[m["user"]])
    return moved


def _new_id(st):
    doc = _doc(st)
    taken = set(it.get("id") for it in (doc or {}).get("items") or () if isinstance(it, dict)) if doc else set()
    while True:
        i = "ug-%06x" % _rng.randrange(1 << 24)
        if i not in taken:
            return i


def add(st, name, users=()):
    """A new group ``name`` with the members ``users`` (each taken out of his group) -> (the new raw item, moved)."""
    if len(load(st)) >= MAX:
        raise _refuse(tr("gw_cfg.ugroup.limit", max=MAX), "ugroup_limit", {"max": MAX})
    clean = _name(st, name)
    members = _members(st, users)
    item = {"id": _new_id(st), "name": clean, "users": []}
    moved = _take(st, item["id"], members)
    item["users"] = members
    _doc_w(st)["items"].append(item)
    return item, moved


def rename(st, gid, name):
    """The name of the group ``gid`` -> the old name."""
    _doc, it = _raw(st, gid)
    clean = _name(st, name, self_id=gid)
    old = it.get("name")
    it["name"] = clean
    return old


def set_members(st, gid, uids):
    """The members of ``gid`` become exactly ``uids`` (a user of another group leaves it) -> {"added", "removed",
    "moved"}: ids in the order of ``uids`` / of the old list; moved — [{"user", "from": {"id", "name"}}]."""
    _doc, it = _raw(st, gid)
    members = _members(st, uids)
    have = set(_user_ids(st))
    was = [u for u in it.get("users") if isinstance(u, str) and u in have] if isinstance(it.get("users"), list) else []
    moved = _take(st, gid, members)
    it["users"] = members
    return {"added": [u for u in members if u not in was], "removed": [u for u in was if u not in members],
            "moved": moved}


def delete(st, gid):
    """The group ``gid`` goes (every item with that id — a repeat that did not act too); its members stay without a
    group (Ф2: the compile of ``ops._change`` takes the values it wrote for them back, rows 6/8). -> the raw item."""
    doc, it = _raw(st, gid)
    doc["items"] = [x for x in doc["items"] if not (isinstance(x, dict) and x.get("id") == gid)]
    return it


def drop_user(st, uid):
    """``model.del_user``: the user ``uid`` out of every group (no key — nothing, none is added)."""
    doc = _doc(st)
    items = doc.get("items") if doc else None
    for it in items if isinstance(items, list) else ():
        if isinstance(it, dict) and isinstance(it.get("users"), list) and uid in it["users"]:
            it["users"] = [u for u in it["users"] if u != uid]
