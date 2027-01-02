"""The levels of the path of the traffic (3.3.7.16 Ф2; handoff/SPEC-R2-3316-2026-10-30.md §2 пп. 3–4, §4 Ф2,
handoff/briefs/CONTRACT-3316-cfg.md §1–§4, §6).

The path of a user or a device is two fields, inherited each on its own (SPEC §2 п. 3): ``route`` («Куда» + «Если выходы
недоступны») and the pair ``ru`` («Российские сайты» — ``rules`` + ``ru_via``, one mark). The kernel, xray and DNS read
only the old fields through ``model.route_of`` / ``profile_of`` / ``ru_via_of``; the levels are written INTO them:

* ``compile(st, log, pool)`` — called by ``ops._change`` after every mutation, before the checks. The source of a user:
  his own template (``cfg.path.tpl``) -> his group of users (its template -> ``tpl:<t>@ug:<g>``, else its own
  ``path`` -> ``ug:<g>``); of a device — only its own template. The value goes into the old fields with the mark
  ``cfg_src.<route|ru> = {"src", "h"}`` (``h`` — 8 hex of sha256 of the WRITTEN value) by the table of transitions
  (SPEC Ф2, rows 1–9 — ``_step``): never into a field without a mark or with a mark the field no longer matches («своё»
  wins over a broken source). A broken source gives the safe value (``route`` — block; the pair — the ``rules`` of the
  source, ``all_exit`` when broken, and ``ru_via`` direct) and a line of ``gateway.cfg_warn``. It is a total function:
  any state gives in the old fields only values 3.3.7.15 and 3.3.7.13 accept, and it never raises (``_change`` would
  lose the write). No key of the levels in the state — it returns at once, the state byte for byte;
* ``effective(st, level, obj)`` — the fields with their origin for the panel, CLI and MCP (CONTRACT §6.1–§6.2);
  ``ver``, ``issue_ver``, ``paths`` (the map of the path of a group);
* ``Inherit`` — what «как выше» of the old route windows gives (the path of the group, not of the node);
  ``compile_route`` — that field compiled at once for a writer that shows its result first (the scheme);
* ``diff(old, new)`` — «Что изменится» (``path``, ``direct``, ``block``), ``need_direct_ok`` — 409 «мимо выходов»
  (``path_direct`` — of a write of the policy of the exits);
* ``put`` — the write of ``PUT /api/gw/cfg/<level>/<id>`` (``ops.cfg_set``); the helpers of the writers of the path
  (``group_refs``, ``retarget_route``, ``retarget_ru_via``, ``source_routes``, ``exit_refs``, ``blocked_by_exit``) —
  every mass move of a path changes the SOURCES first, then the fields of the people, then the compile in the same
  ``_change`` (row 7 renews the marks; SPEC Ф2 «Писатели пути»).

The templates are read here softly by the rule of CONTRACT §1 (the first acting item with an id ``t-<6 hex>``; unknown
sections lie and act on nothing) — only the section ``path`` and the name; the store of the templates is lane Б
(``gw/templates.py``)."""

import copy
import hashlib
import json
import re

from .. import util
from ..errors import CONFLICT, KaskadError
from ..i18n import tr, trn
from . import model, policy, ugroups

LEAK_NONE, LEAK_FAIL, LEAK_ALWAYS = 0, 1, 2
FIELDS = ("route", "ru")
LEVELS = ("user", "device", "ugroup")
SECTIONS = ("path", "sub", "addr")         # «addr» — the address of the giving (3.3.7.17, SPEC-R4 §3.7)
TPL_SECTIONS = ("path", "sub")             # the sections a template has (Р-7: «addr» of a template — a later release)
ADDR = "addr"
ADDR_FIELDS = ("pin", "v6")
PIN_HOST = "host"
V6_VALUES = ("on", "off")
SRC = "cfg_src"
WARN = "cfg_warn"
TEMPLATES = "templates"
TPL_ID = re.compile(r"^t-[0-9a-f]{6}$")       # fullmatch only: «$» also takes a trailing newline (REV-3316-b2 П-1)
SAFE_ROUTE = {"via": "block", "fail": "block"}          # a broken «Куда»: no leak (a level above may be «напрямую»)
SAFE_RULES = model.DEFAULT_PROFILES[0]                  # a broken «Российские сайты»: as everything (the first profile)
_WHY = ("no_group", "ru_group", "no_exit", "ru_exit", "no_tpl", "bad_section", "bad_ru", "pool_unreadable")


def _h(value):
    """8 hex of sha256 of the canonical JSON of ``value`` — the mark of a written value (SPEC §2 п. 4)."""
    text = json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), default=str)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:8]


# ── the soft read of the sources ───────────────────────────────────────────

def templates(st):
    """{id: raw item} of the templates that act (CONTRACT §1: a dict with an id ``t-<6 hex>`` not seen before); ``st``
    untouched."""
    g = (st or {}).get("gateway") if isinstance(st, dict) else None
    doc = g.get(TEMPLATES) if isinstance(g, dict) else None
    items = doc.get("items") if isinstance(doc, dict) else None
    out = {}
    for it in items if isinstance(items, list) else ():
        tid = it.get("id") if isinstance(it, dict) else None
        if isinstance(tid, str) and TPL_ID.fullmatch(tid) and tid not in out:
            out[tid] = it
    return out


def template(st, tid):
    """The raw template ``tid`` that acts, or None."""
    return templates(st).get(tid) if isinstance(tid, str) else None


def _tpl_name(t, tid):
    nm = t.get("name") if isinstance(t, dict) else None
    return nm if isinstance(nm, str) and nm else tid


def _link(obj, section):
    """The template a level is linked to in ``section`` (``cfg.<section>.tpl``, any type as stored) or None."""
    c = obj.get("cfg") if isinstance(obj, dict) else None
    s = c.get(section) if isinstance(c, dict) else None
    return s.get("tpl") if isinstance(s, dict) and "tpl" in s else None


def link_ref(st, obj, section):
    """{"id", "name"} of the template a level links ``section`` to (``_link``: its own link, not one of the level
    above), or None. For the CLI: a refusal «в следующих выпусках» of a linked section is no «ничего не связано»
    (REV-3316-v3-xui З-2)."""
    link = _link(obj, section)
    if link is None:
        return None
    if isinstance(link, str) and link:
        return _tpl_ref(st, link)
    return {"id": link, "name": str(link)}


def _groups_of_users(st):
    """{uid: the group as it acts} (``ugroups.load``: after ``normalize`` a user is in one group)."""
    out = {}
    for g in ugroups.load(st):
        for uid in g["users"]:
            out.setdefault(uid, g)
    return out


class _Users:
    """The users of a state by id for a pass over every device (REV-3316-a2 З-1: ``model.find_user`` is a scan, a pass
    with it is quadratic — 10 000 devices took 20 s under the lock). ``get`` answers as ``find_user``: an id — the
    first user with it; anything else (a name, an id of nobody) — ``find_user`` itself."""

    def __init__(self, st):
        self.st = st
        self.by_id = {}
        self.miss = {}
        for u in model.peek(st)["users"]:
            uid = u.get("id") if isinstance(u, dict) else None
            if isinstance(uid, str):
                self.by_id.setdefault(uid, u)

    def get(self, ref):
        if ref is None:
            return None
        key = str(ref)
        u = self.by_id.get(key)
        if u is None:
            if key not in self.miss:                # a name or nobody: the scan once per such reference
                self.miss[key] = model.find_user(self.st, ref)
            u = self.miss[key]
        return u


class _Ctx:
    """One pass over a state: the templates, the stored policy and the pool read once (SPEC Ф2: the pool of the exits
    is read once per compile — ``rev.pool_ids`` only when a source has an ``exit:<id>`` the policy does not hold)."""

    def __init__(self, st, pool=None):
        self.st = st
        self.tpls = templates(st)
        self.stored = policy.stored(st) or {}
        self._pool = pool
        self._pool_read = pool is not None and not callable(pool)
        self.cache = {}
        self._ugroups = None
        self.pool_broken = False                    # the pool was not read: an exit outside the policy is unknown

    def ugroup(self, gid):
        """The group of users ``gid`` as it acts (``ugroups.find``), read once per pass (REV-3316-a2 З-1)."""
        if self._ugroups is None:
            self._ugroups = {}
            for v in ugroups.load(self.st):
                self._ugroups.setdefault(v["id"], v)
        return self._ugroups.get(gid)

    def pool(self):
        if not self._pool_read:
            self._pool_read = True
            try:
                if callable(self._pool):
                    self._pool = self._pool()
                else:
                    from . import rev
                    self._pool = rev.pool_ids()
            except Exception:                       # noqa: BLE001 — no pool known: an exit outside the policy is gone
                self._pool = {}
                self.pool_broken = True
        return self._pool if self._pool is not None else {}

    def tpl_source(self, link, gid):
        tid = link if isinstance(link, str) and TPL_ID.fullmatch(link) else None
        src = "tpl:%s" % (tid or "-") + ("@ug:%s" % gid if gid else "")
        t = self.tpls.get(tid) if tid else None
        if t is None:
            return src, None, ("no_tpl", tid)
        secs = t.get("sections")
        p = secs.get("path") if isinstance(secs, dict) else None
        if not isinstance(p, dict):
            return src, None, ("bad_section", tid)
        return src, p, None

    def source(self, level, obj, ug_of):
        """(src, path doc | None, broken of the whole source | None) of a user or a device, or None (no source)."""
        link = _link(obj, "path")
        if link is not None:
            return self.tpl_source(link, None)
        if level != "user":
            return None
        g = ug_of.get(obj.get("id"))
        if g is None:
            return None
        glink = _link(g, "path")
        if glink is not None:
            return self.tpl_source(glink, g["id"])
        p = g.get("path")
        if p is None:
            return None
        src = "ug:" + g["id"]
        return (src, p, None) if isinstance(p, dict) else (src, None, ("bad_section", g["id"]))

    def route_why(self, r):
        """Why a parsed route of a source is broken ((why, ref)) or None: a group not there / not abroad, an exit of
        a Russian group or of upstream-ru.txt, an exit neither in the policy nor in the pool; ``model.check_route`` —
        the second line (it refuses — broken)."""
        gid = model.group_of_route(r)
        if gid and gid != "main":
            grp = policy.group(self.stored, gid)
            if grp is None:
                return "no_group", gid
            if grp.get("role", "abroad") != "abroad":
                return "ru_group", gid
        eid = model.exit_of(r)
        pool = {}
        if eid:
            grp = policy.group_of(self.stored, eid)
            if grp is not None:
                role = grp.get("role", "abroad")
            else:
                pool = self.pool()
                role = (policy.pool_roles(pool) or {}).get(eid)
            if role is None:                        # block either way; the reason — which (REV-3316-a2 П-3)
                return ("pool_unreadable" if self.pool_broken else "no_exit"), eid
            if role == "ru":
                return "ru_exit", eid
        try:
            model.check_route(self.st, r, pool)
        except KaskadError:
            return "bad_section", None
        return None

    def values(self, src, p, whole):
        """{"route": (value, broken), "ru": (value, broken)} of a source (cached by ``src``: one check per source)."""
        if src in self.cache:
            return self.cache[src]
        if whole is not None:                       # the whole source broken: both fields safe, its own reason
            out = {"route": (dict(SAFE_ROUTE), whole), "ru": (self._ru({})[0], whole)}
        else:
            out = {"route": self._route(p), "ru": self._ru(p)}
        self.cache[src] = out
        return out

    def _route(self, p):
        r = p.get("route")
        try:
            if not isinstance(r, dict):
                return dict(SAFE_ROUTE), ("bad_section", None)
            parsed = model.parse_route(r.get("via"), r.get("fail"))
            why = self.route_why(parsed)
        except Exception:                           # noqa: BLE001 — a broken type anywhere: broken, never a raise
            return dict(SAFE_ROUTE), ("bad_section", None)
        return (dict(SAFE_ROUTE), why) if why else (parsed, None)

    def _ru(self, p):
        rules, via = p.get("rules"), p.get("ru_via")
        ok_rules = rules if isinstance(rules, str) and rules in model.DEFAULT_PROFILES else None
        broken = None if ok_rules else ("bad_ru", None)
        try:
            ok_via = model.parse_ru_via(self.st, via) if via is not None else None
        except Exception:                           # noqa: BLE001 — no such group, a foreign one, another form
            ok_via = None
        if ok_via in (None, model.RU_VIA_INHERIT):
            ok_via = None
            if broken is None:
                gone = isinstance(via, str) and re.fullmatch(r"g-[0-9a-f]{6}", via) and policy.group(self.stored, via) is None
                broken = ("no_group", via) if gone else ("bad_ru", via if isinstance(via, str) else None)
        if broken:
            return {"rules": ok_rules or SAFE_RULES, "ru_via": model.RU_VIA_DIRECT}, broken
        return {"rules": ok_rules, "ru_via": ok_via}, None


# ── the fields and the marks ───────────────────────────────────────────────

def _present(obj, f):
    """The field has a value of its own level (not «как выше»), as the readers take it: ``route`` — one ``route_of``
    reads (``{}``, ``""``, a broken type fall through to the next level there, so they are «как выше» here too —
    REV-3316-a2 П-1); the pair — ``rules`` one of the profiles ``profile_of`` reads, or any ``ru_via`` but «inherit»
    (``ru_via_of`` stops at a broken one: «напрямую» of its level). An absent one stays «как выше» (SPEC §2 п. 3)."""
    if f == "route":
        try:
            return model._route_obj(obj.get("route")) is not None
        except Exception:                           # noqa: BLE001 — not readable: the reader falls through
            return False
    return obj.get("rules") in model.DEFAULT_PROFILES or \
        obj.get("ru_via") not in (None, "", model.RU_VIA_INHERIT)


def _stored(obj, f):
    if f == "route":
        return obj.get("route")
    return {"rules": obj.get("rules"), "ru_via": obj.get("ru_via")}


def _write(obj, f, val):
    if f == "route":
        obj["route"] = dict(val)
    else:
        obj["rules"] = val["rules"]
        obj["ru_via"] = val["ru_via"]


def _clear(obj, f):
    """«Как выше» (row 6): the field goes — the level above at the read."""
    if f == "route":
        obj["route"] = None
    else:
        obj.pop("rules", None)
        obj.pop("ru_via", None)


def _label(obj, f):
    src = obj.get(SRC) if isinstance(obj, dict) else None
    lab = src.get(f) if isinstance(src, dict) else None
    if isinstance(lab, dict) and isinstance(lab.get("src"), str) and isinstance(lab.get("h"), str):
        return lab
    return None


def _set_label(obj, f, src, h):
    d = obj.get(SRC)
    if not isinstance(d, dict):
        d = obj[SRC] = {}
    if d.get(f) != {"src": src, "h": h}:
        d[f] = {"src": src, "h": h}


def _drop_label(obj, f):
    model.unmark(obj, f)


def acting_label(obj, f):
    """The mark that explains the value stored now (its hash matches the field), or None — the value is «своё» or
    «как выше»."""
    lab = _label(obj, f)
    if lab is not None and _present(obj, f) and _h(_stored(obj, f)) == lab["h"]:
        return lab
    return None


# ── the compile ────────────────────────────────────────────────────────────

class _Out:
    def __init__(self):
        self.moved = {}             # (from src, to src) -> n
        self.gone = {}              # src -> n
        self.bypass = []            # (obj, field) — row 8
        self.removed = []           # (obj, field, src) — row 9
        self.broken = {}            # (src, field) -> (why, ref)


def _has_levels(st):
    g = st.get("gateway") if isinstance(st, dict) else None
    if not isinstance(g, dict):
        return False
    if g.get(ugroups.KEY) is not None or g.get(TEMPLATES) is not None or g.get(WARN) is not None:
        return True
    for kind in ("users", "devices"):
        objs = g.get(kind)
        for o in objs if isinstance(objs, list) else ():
            if isinstance(o, dict) and ("cfg" in o or SRC in o):
                return True
    return False


def _step(obj, f, s, out):
    """One field of one object by the table of transitions (SPEC Ф2, REV З-1), rows top down, the first that fits.
    ``s`` — (src, value, broken) of the source or None."""
    lab = _label(obj, f)
    present = _present(obj, f)
    if lab is not None and not present:                     # 9: the value went past the compile («как выше» of old)
        out.removed.append((obj, f, lab["src"]))
        _drop_label(obj, f)
        lab = None
    if lab is None:
        if present or s is None:                            # 1: своё; 2: как выше
            return
        src, val, broken = s                                # 3 / 4: the value of the source (or the safe one)
        _write(obj, f, val)
        _set_label(obj, f, src, _h(val))
        if broken:
            out.broken[(src, f)] = broken
        return
    cur = _h(_stored(obj, f))
    if cur == lab["h"]:
        if s is None:                                       # 6: the source is gone — «как выше»
            _clear(obj, f)
            _drop_label(obj, f)
            out.gone[lab["src"]] = out.gone.get(lab["src"], 0) + 1
            return
        src, val, broken = s                                # 5: the same or a new source
        hv = _h(val)
        if hv != cur:
            _write(obj, f, val)
        _set_label(obj, f, src, hv)
        if lab["src"] != src:
            out.moved[(lab["src"], src)] = out.moved.get((lab["src"], src), 0) + 1
        if broken:
            out.broken[(src, f)] = broken
        return
    if s is not None and cur == _h(s[1]):                  # 7: a mass writer moved the field and the source together
        _set_label(obj, f, s[0], cur)
        if s[2]:
            out.broken[(s[0], f)] = s[2]
        return
    _drop_label(obj, f)                                     # 8: written past the compile — «своё»
    out.bypass.append((obj, f))


def compile(st, log=None, pool=None):
    """The levels into the old fields of every user and device of ``st`` (in place; module docstring). ``log`` — a list
    for the journal lines (catalog key, kw), said by the caller after the save; ``pool`` — the roles of the exits
    ({"abroad": ids, "ru": ids}, rows), a callable giving them, or None (``rev.pool_ids()`` when needed, once).
    Never raises: a failure is a journal line, the fields stay as the steps left them (each written field is a whole
    value of its own)."""
    try:
        if not _has_levels(st):
            return
        ctx = _Ctx(st, pool)
        out = _Out()
        g = st["gateway"]
        ug_of = _groups_of_users(st)
        for level, kind in (("user", "users"), ("device", "devices")):
            objs = g.get(kind)
            for o in objs if isinstance(objs, list) else ():
                if not isinstance(o, dict):
                    continue
                try:
                    s = ctx.source(level, o, ug_of)
                    vals = ctx.values(*s) if s is not None else None
                    for f in FIELDS:
                        _step(o, f, (s[0],) + vals[f] if s is not None else None, out)
                except Exception:                   # noqa: BLE001 — a broken object: its fields stay as they are
                    continue
        _warn(st, out, log)
        _notes(st, out, log)
    except Exception as e:                          # noqa: BLE001 — the write goes on, the journal says it
        if log is not None:
            log.append(("gw_cfg.log.compile_failed", {"err": type(e).__name__}))


def _warn(st, out, log):
    """``gateway.cfg_warn`` = the broken sources in use now ({"src", "field", "why", "ref", "since"}); ``since`` stays
    while the line is the same — a second compile changes nothing; a new line — one journal line (the bot — one push,
    Ф14). None left — the key goes (a node without levels stays byte for byte)."""
    g = st["gateway"]
    old = g.get(WARN) if isinstance(g.get(WARN), list) else []
    since = {}
    for w in old:
        if isinstance(w, dict):
            since.setdefault((w.get("src"), w.get("field"), w.get("why"), w.get("ref")), w.get("since"))
    new = []
    for (src, f), (why, ref) in sorted(out.broken.items()):
        key = (src, f, why, ref)
        was = since.get(key)
        new.append({"src": src, "field": f, "why": why, "ref": ref, "since": was or util.now_iso()})
        if was is None and log is not None:
            log.append(("gw_cfg.log.broken_" + f, {"src": _src_text(st, src), "why": _why_text(why, ref)}))
    if new:
        if new != g.get(WARN):
            g[WARN] = new
    elif WARN in g:
        g.pop(WARN)


def _notes(st, out, log):
    if log is None:
        return
    said = {}

    def text(src):                                  # one read of the groups per source, not per line (З-1)
        if src not in said:
            said[src] = _src_text(st, src)
        return said[src]
    for (a, b), n in sorted(out.moved.items()):
        log.append(("gw_cfg.log.src_moved", {"n": n, "old": text(a), "new": text(b)}))
    for src, n in sorted(out.gone.items()):
        log.append(("gw_cfg.log.src_gone", {"n": n, "src": text(src)}))
    for obj, f in out.bypass:
        log.append(("gw_cfg.log.bypass_" + f, {"name": str(obj.get("name") or ""), "id": str(obj.get("id") or "")}))
    for obj, f, src in out.removed:
        log.append(("gw_cfg.log.removed_" + f, {"name": str(obj.get("name") or ""), "id": str(obj.get("id") or ""),
                                                 "src": text(src)}))


def _parse_src(src):
    """(template id | None, group of users id | None) of a mark ``tpl:<t>``, ``ug:<g>``, ``tpl:<t>@ug:<g>``."""
    tid = gid = None
    for part in str(src or "").split("@"):
        if part.startswith("tpl:"):
            tid = part[4:]
        elif part.startswith("ug:"):
            gid = part[3:]
    return tid, gid


def _src_text(st, src):
    """The source for the journal, in the language of the server: «шаблон «…»», «группа «…»», both."""
    tid, gid = _parse_src(src)
    with util.journal_lang():
        g = ugroups.find(st, gid) if gid else None
        gname = g["name"] if g else gid
        if tid:
            tname = _tpl_name(template(st, tid), tid)
            return tr("gw_cfg.src.tpl_ug", tpl=tname, group=gname) if gid else tr("gw_cfg.src.tpl", tpl=tname)
        return tr("gw_cfg.src.ug", group=gname)


def _why_text(why, ref):
    with util.journal_lang():
        return tr("gw_cfg.why." + (why if why in _WHY else "bad_section"), ref=ref or "—")


# ── what a level takes, with its origin (CONTRACT §6.1–§6.2) ───────────────

def _lv(level, obj):
    return {"level": level, "id": obj.get("id") if obj else None, "name": obj.get("name") if obj else None}


def _tpl_ref(st, tid):
    t = template(st, tid)
    return {"id": tid, "name": _tpl_name(t, tid)} if tid else None


def _from_label(st, ctx, level, obj, f, lab, ug_of):
    """The origin of a value written by the compile: src, from, tpl, broken (by the source as it is now)."""
    tid, gid = _parse_src(lab["src"])
    frm = [_lv(level, obj)]
    if gid:
        g = ctx.ugroup(gid)
        frm.append(_lv("ugroup", g or {"id": gid, "name": None}))
    s = ctx.source(level, obj, ug_of)
    broken = None
    if s is not None and s[0] == lab["src"]:        # else a mark of a source left: the next write recompiles it
        b = ctx.values(*s)[f][1]
        broken = {"why": b[0], "ref": b[1]} if b else None
    return {"src": "tpl" if tid else "ugroup", "from": frm, "tpl": _tpl_ref(st, tid) if tid else None,
            "broken": broken}


def _origin(level, obj):
    return {"src": "own", "from": [_lv(level, obj)], "tpl": None, "broken": None}


def _server():
    return {"src": "default", "from": [{"level": "server", "id": None, "name": None}], "tpl": None, "broken": None}


def _path_of_person(st, ctx, level, obj, ug_of, users=None):
    """{"route": field, "ru": field} of a user or a device as the readers take it (``route_of``, ``profile_of``,
    ``ru_via_of``), each with the level it comes from and its mark. ``users`` — ``_Users`` of a pass over many."""
    if level == "device":
        dev = obj
        user = (users or _Users(st)).get(obj.get("user"))
        owner = user or {}                          # the readers' owner, found once (``find_user`` semantics)
    else:
        dev = {"user": obj.get("id")}
        user = obj
        owner = None                                # the readers look him up as ever (the first with his id)
    chain = {"device": obj if level == "device" else None, "user": user}
    r = model.route_of(st, dev, owner)
    at = r.pop("from")
    out = {}
    route = {"value": {"via": r["via"], "fail": r["fail"]}}
    route.update(_field_origin(st, ctx, at, chain.get(at), "route", ug_of))
    out["route"] = route
    p, v = model.profile_of(st, dev, owner), model.ru_via_of(st, dev, owner)
    order = ("device", "user", "default")
    at = min(p["from"], v["from"], key=order.index)
    ru = {"value": {"rules": p["profile"], "ru_via": v["via"]}}
    ru.update(_field_origin(st, ctx, at, chain.get(at), "ru", ug_of))
    out["ru"] = ru
    return out


def _field_origin(st, ctx, at, obj, f, ug_of):
    if at == "default" or obj is None:
        return _server()
    lab = acting_label(obj, f)
    if lab is None:
        return _origin(at, obj)
    return _from_label(st, ctx, at, obj, f, lab, ug_of)


def _path_of_group(st, ctx, g):
    """{"route", "ru"} of a group of users: its template, its own path, else the path of the server."""
    link = _link(g, "path")
    if link is not None:
        s = ctx.tpl_source(link, None)
        base = {"src": "tpl", "from": [_lv("ugroup", g)],
                "tpl": _tpl_ref(st, link if isinstance(link, str) else None)}
    elif g.get("path") is not None:
        s = ("own:" + g["id"],) + ((g["path"], None) if isinstance(g["path"], dict) else (None, ("bad_section", g["id"])))
        base = {"src": "own", "from": [_lv("ugroup", g)], "tpl": None}
    else:
        r = model.route_of(st, {"user": None})
        r.pop("from", None)
        p = model.profile_of(st, {"user": None})
        return {"route": dict({"value": r}, **_server()),
                "ru": dict({"value": {"rules": p["profile"], "ru_via": model.RU_VIA_DIRECT}}, **_server())}
    vals = ctx.values(*s)
    out = {}
    for f in FIELDS:
        val, b = vals[f]
        out[f] = dict({"value": copy.deepcopy(val)}, **base)
        out[f]["broken"] = {"why": b[0], "ref": b[1]} if b else None
    return out


def _sub_chain(level, obj, user, g):
    """[(level, obj)] of the subscription from the near level to the far one (SPEC §2 п. 8): the device, its user, the
    user's group of users; a group of users alone."""
    if level == "ugroup":
        return [("ugroup", obj)]
    out = [("device", obj)] if level == "device" else []
    if isinstance(user, dict):
        out.append(("user", user))
        if g is not None:
            out.append(("ugroup", g))
    return out


def _sub_at(tpls, lv, o):
    """The recipe one level sets: ("tpl", the section ``sub`` of the template — as stored, None when the template is
    gone or has none, tid | None) | ("own", the own recipe as stored, None) — only a user's (Сн7) | None: the level
    sets nothing (an own recipe of a device or a group — a later version — passes to the level above too)."""
    c = o.get("cfg") if isinstance(o, dict) else None
    s = c.get("sub") if isinstance(c, dict) else None
    if not isinstance(s, dict):
        return None
    if "tpl" in s:
        tid = s.get("tpl") if isinstance(s.get("tpl"), str) else None
        t = tpls.get(tid) if tid else None
        secs = t.get("sections") if isinstance(t, dict) else None
        return "tpl", (secs.get("sub") if isinstance(secs, dict) else None), tid
    if "own" in s and lv in ("user", "ugroup", "device"):
        return "own", s.get("own"), None
    return None


def _sub_of(st, level, obj, ug_of):
    """The FIRST level of the chain that sets a recipe, whole (device -> user -> group -> none): {"value", "src",
    "from", "tpl"} — the value as stored (a link to a template that is gone — None). The step lane Б walks up by one
    field (``subrecipe._walk``: the rows, the title; the card too) — its meaning stays."""
    user = model.find_user(st, obj.get("user")) if level == "device" else (obj if level == "user" else None)
    g = ug_of.get(user.get("id")) if isinstance(user, dict) else None
    tpls = templates(st)
    for lv, o in _sub_chain(level, obj, user, g):
        at = _sub_at(tpls, lv, o)
        if at is not None:
            return {"value": copy.deepcopy(at[1]), "src": at[0], "from": [_lv(lv, o)],
                    "tpl": _tpl_ref(st, at[2]) if at[0] == "tpl" else None}
    return {"value": None, "src": "default", "from": [{"level": "server", "id": None, "name": None}], "tpl": None}


def _sub_broken(tpls, o):
    """Why the chain stopped at ``o`` (its recipe is not one): ``no_tpl``, ``no_section``, ``bad_row`` — the words of
    ``subrecipe._broken_why``."""
    c = o.get("cfg") if isinstance(o, dict) else None
    s = c.get("sub") if isinstance(c, dict) else None
    if isinstance(s, dict) and "tpl" in s:
        tid = s.get("tpl") if isinstance(s.get("tpl"), str) else None
        t = tpls.get(tid) if tid else None
        if t is None:
            return "no_tpl"
        secs = t.get("sections")
        if not isinstance(secs, dict) or secs.get("sub") is None:
            return "no_section"
    return "bad_row"


def _sub_field(tpls, chain, has):
    """The mirror of ``subrecipe._walk`` for «Что изменится» (``_sub_sigs``) only: the walk of Б reads each level
    by ``_sub_of`` — a search of the user and of the templates per device, too slow over every device of a node
    twice per write; this one takes the indexes. Step for step (``tests/gw/test_3316_tpl.OneChainTest`` holds
    them equal): up the chain by one field of the recipe (SPEC §2 п. 8): the first level whose recipe has the field
    (``has(subrecipe.read(…))``); a level whose recipe has not — the level above (``no_rows`` and the reasons of its
    rows); a recipe that is not one (a template gone or without ``sub``, an own one not a dict) stops
    the chain there; an own recipe of a device or a group — ``next_version``, the level above. -> ((level, obj, at,
    read | None) | None, skipped)."""
    from . import subrecipe                         # inside: lane Б reads the levels through cfg (CONTRACT §7.2)
    skipped = []
    for lv, o in chain:
        at = _sub_at(tpls, lv, o)
        if at is None:
            c = o.get("cfg") if isinstance(o, dict) else None
            s = c.get("sub") if isinstance(c, dict) else None
            if isinstance(s, dict) and "own" in s and "tpl" not in s:
                skipped.append({"level": lv, "id": o.get("id"), "why": subrecipe.WHY_NEXT})
            continue
        r = subrecipe.read(at[1])
        if r is None:
            skipped.append({"level": lv, "id": o.get("id"), "why": _sub_broken(tpls, o)})
            return (lv, o, at, None), skipped
        if has(r):
            return (lv, o, at, r), skipped
        skipped.append({"level": lv, "id": o.get("id"), "why": "no_rows"})
        skipped += [dict(x, level=lv) for x in r.get("skipped") or []]
    return None, skipped


def _rows_of(r):
    return bool(r["rows"])


def _title_of(r):
    return r["title"] is not None


def _sub_card(st, level, obj, ug_of):
    """«Подписка» of the card (CONTRACT §6.2, by fields): {"value": the stored recipe the rows come from | None, "src":
    own|tpl|default, "from": [the level of the rows] (a group's template — [ugroup]), "tpl", "skipped", "title":
    {"value", "src", "from", "tpl"}} — by the walk of lane Б itself (``subrecipe._walk`` over the levels of
    ``_sub_of``: the function of the subscription and of ``sub_plan``; решение координатора 01.11, REV-3316-a4 П-2):
    the rows from the level of the card up, the title from the user up. One chain — the card of a device, a user, a
    group of users and «Как увидит приложение» agree by construction."""
    from . import subrecipe                         # inside: lane Б reads the levels through cfg (CONTRACT §7.2)
    server = [{"level": "server", "id": None, "name": None}]
    user = model.find_user(st, obj.get("user")) if level == "device" else (obj if level == "user" else None)
    g = ug_of.get(user.get("id")) if isinstance(user, dict) else None
    chain = _sub_chain(level, obj, user, g)
    got, _r, skipped = subrecipe._walk(st, chain, ug_of, _rows_of)
    out = {"value": None, "src": "default", "from": server, "tpl": None, "skipped": skipped}
    if got is not None:
        out.update({"value": got["value"], "src": got["src"], "from": got["from"], "tpl": got["tpl"]})
    got, r, _sk = subrecipe._walk(st, [x for x in chain if x[0] != "device"], ug_of, _title_of)
    out["title"] = {"value": None, "src": "default", "from": server, "tpl": None} if r is None else \
        {"value": r["title"], "src": got["src"], "from": got["from"], "tpl": got["tpl"]}
    return out


def _machine(m):
    """The cache of the addresses of the machine (``addresses.load_cache``) a reader of the giving takes: the one given,
    else read once here (None again — the machine is not known: the client address alone, CONTRACT-3317-give §3)."""
    if m is not None:
        return m
    from . import addresses
    return addresses.load_cache()


def _addr_card(st, level, obj, ug_of, m):
    """«Адрес» of the card (SPEC-R4 §3.7; CONTRACT-3317-give §5): {"pin": field, "v6": field, "now"?: {"n", "fam",
    "by"}} — a field as ``_origin`` / ``_server`` give it plus ``value``, each up the chain on its own (the device, its
    user, the user's group of users — ``give.own`` of each — then the server):

    * ``pin`` — the first level whose pin acts by ``give.pin_el``: ``host`` always, ``n:<N>`` while the element N is
      in ``give.pool`` (``v4``; ``v6`` — of a device only, an IPv6 pinned above it never acts); a level whose pin
      does not act passes on and is said in ``broken`` of the field — {"why": "pin_off", "level", "id", "n"} of the
      nearest; the server — ``value`` None (the mode of the giving decides);
    * ``v6`` — the first level that has it, else the server's (``give.v6_server``);
    * ``now`` — of a device only: what the giving gives it now, ``give.endpoint(st, m, device, None)`` (a number,
      never an address: the card shows no IP).

    The chain is the one of ``give.pin_of`` / ``give.v6_of`` (lane А): the card and the giving never part."""
    from . import give                              # lane А: the giving (CONTRACT-3317-give §3, §5)
    user = model.find_user(st, obj.get("user")) if level == "device" else (obj if level == "user" else None)
    g = ug_of.get(user.get("id")) if isinstance(user, dict) else None
    pool = give.pool(st, m)
    from .subrecipe import addr_n
    pin = v6 = broken = None
    for lv, o in _sub_chain(level, obj, user, g):
        mine = give.own(o)
        tok = mine.get("pin")
        if pin is None and tok is not None:
            if give.pin_el(st, m, lv, tok, pool=pool) is not None:
                pin = dict(_origin(lv, o), value=tok)
            elif broken is None:
                broken = {"why": "pin_off", "level": lv, "id": o.get("id"), "n": addr_n(tok)}
        if v6 is None and mine.get("v6") is not None:
            v6 = dict(_origin(lv, o), value=mine["v6"])
    pin = pin or dict(_server(), value=None)
    pin["broken"] = broken
    v6 = v6 or dict(_server(), value=give.v6_server(st)[0])
    for f in (pin, v6):
        if f["from"][0]["level"] == "ugroup" and level != "ugroup":
            f["src"] = "ugroup"
    out = {"pin": pin, "v6": v6}
    if level == "device":
        el = give.endpoint(st, m, obj, None, pool=pool)
        out["now"] = {"n": el.get("n"), "fam": el.get("fam"), "by": el.get("by")}
    return out


def effective(st, level, obj, pool=None, m=None):
    """{"path": {"route": field, "ru": field}, "sub": {...}, "addr": {"pin": field, "v6": field, "now"?}} of ``obj`` at
    ``level`` (user | device | ugroup; a group — as ``ugroups.find`` gives it). A field — {"value", "src":
    own|tpl|ugroup|default, "from": [{"level", "id", "name"}], "tpl": {"id", "name"} | None, "broken": None | {"why",
    "ref"}} (CONTRACT §6.1; ``addr`` — ``_addr_card``). ``m`` — the cache of the addresses (None — read here). Read
    only; no secrets."""
    ctx = _Ctx(st, pool)
    ug_of = _groups_of_users(st)
    path = _path_of_group(st, ctx, obj) if level == "ugroup" else _path_of_person(st, ctx, level, obj, ug_of)
    return {"path": path, "sub": _sub_card(st, level, obj, ug_of),
            "addr": _addr_card(st, level, obj, ug_of, _machine(m))}


def ver(obj, section):
    """``ver`` of a section of a user or a device (CONTRACT §2): ``path`` — of its ``route``, ``rules``, ``ru_via``,
    ``cfg.path`` and ``cfg_src`` (``route`` is in it: the old ``PUT …/route`` and ``PUT cfg`` see each other's
    writes); ``sub`` — of ``cfg.sub``; ``addr`` — of ``cfg.addr`` (SPEC-R4 §3.5 п. 9)."""
    from .policy_ops import ver_of
    c = obj.get("cfg") if isinstance(obj.get("cfg"), dict) else {}
    if section == "sub":
        return ver_of({"cfg_sub": c.get("sub")})
    if section == ADDR:
        return ver_of({"cfg_addr": c.get(ADDR)})
    return ver_of({"route": obj.get("route"), "rules": obj.get("rules"), "ru_via": obj.get("ru_via"),
                   "cfg_path": c.get("path"), "cfg_src": obj.get(SRC)})


def level_ver(level, obj, section):
    """``ver`` a write of ``section`` at ``level`` compares: a group of users — ``ugroups.ver`` (both sections)."""
    return ugroups.ver(obj) if level == "ugroup" else ver(obj, section)


def tpl_ver(t):
    """``ver`` of a stored template (CONTRACT §2: the whole stored item)."""
    from .policy_ops import ver_of
    return ver_of(t)


def issue_ver(st, tid, targets):
    """``ver`` of a «Выдать» (CONTRACT §2): {"tpl": ver of the template, "targets": [[level, id, ver path, ver sub], …]}
    sorted — taken from the dry run of the same issue (A4)."""
    from .policy_ops import ver_of
    rows = []
    for level, ref in targets:
        obj = find_level(st, level, ref)
        if obj is None:
            rows.append([level, ref, None, None])
        else:
            rows.append([level, obj.get("id"), level_ver(level, obj, "path"), level_ver(level, obj, "sub")])
    return ver_of({"tpl": any_tpl_ver(st, tid), "targets": sorted(rows, key=lambda x: (str(x[0]), str(x[1])))})


def any_tpl_ver(st, tid):
    """``ver`` of a template a «Выдать» takes: a saved one — ``tpl_ver``; a built-in ``b-…`` — of its record in the code
    (``templates.BUILTIN``, without the name in the language of the request: one ``ver`` in RU and EN)."""
    from .policy_ops import ver_of
    if isinstance(tid, str) and tid.startswith("b-"):
        from . import templates as tstore
        for b in tstore.BUILTIN:
            if b["id"] == tid:
                return ver_of(b)
        return ver_of(None)
    return tpl_ver(template(st, tid))


def find_level(st, level, ref):
    """The object of a level: a user, a device (raw), a group of users (as it acts) — or None."""
    if level == "user":
        return model.find_user(st, ref) if isinstance(ref, str) else None
    if level == "device":
        return model.find_device(st, ref) if isinstance(ref, str) else None
    if level == "ugroup":
        return ugroups.find(st, ref)
    return None


def paths(st, gid, pool=None):
    """The map of the path of the group ``gid`` (CONTRACT §6.2): {"ver", "devices": [{"device", "user", "route",
    "ru"}]} over every device of its members (the order of the members, then of the devices); no secrets. None — no
    such group."""
    g = ugroups.find(st, gid)
    if g is None:
        return None
    ctx = _Ctx(st, pool)
    ug_of = _groups_of_users(st)
    users = _Users(st)
    mine = {}                                       # uid -> his devices in their order (one pass, REV-3316-a2 З-1)
    for d in model.peek(st)["devices"]:
        if isinstance(d, dict) and isinstance(d.get("user"), str):
            mine.setdefault(d["user"], []).append(d)
    rows = []
    for uid in g["users"]:
        u = users.by_id.get(uid) or {}
        for d in mine.get(uid, ()):
            p = _path_of_person(st, ctx, "device", d, ug_of, users)
            rows.append({"device": {"id": d.get("id"), "name": d.get("name")},
                         "user": {"id": uid, "name": u.get("name")}, "route": p["route"], "ru": p["ru"]})
    return {"ver": ugroups.ver(g), "devices": rows}


def ugroup_row(st, g, pool=None):
    """The fields ``path`` and ``sub`` of a group of users in ``GET /api/gw/ugroups`` (CONTRACT §5): {"src", "tpl",
    "broken"} of the path, {"src", "tpl", "broken"} of the subscription — ``broken``: the link stops the chain (the
    template is gone or has no section ``sub``: the rows as without a recipe, ``subrecipe._walk``); the list has no
    ``value`` to tell it by (REV-3316-pull Н1, Н4)."""
    from . import subrecipe                         # inside: lane Б reads the levels through cfg (CONTRACT §7.2)
    ctx = _Ctx(st, pool)
    p = _path_of_group(st, ctx, g)
    s = _sub_card(st, "ugroup", g, {})
    return {"path": {"src": p["route"]["src"], "tpl": p["route"]["tpl"],
                     "broken": bool(p["route"]["broken"] or p["ru"]["broken"])},
            "sub": {"src": s["src"], "tpl": s["tpl"],
                    "broken": s["src"] != "default" and subrecipe.read(s["value"]) is None}}


# ── «как выше» of the old route windows (REV-3316-a2 С-1) ─────────────────

class Inherit:
    """What «Как по умолчанию» / «Как у пользователя» of the old route windows (the panel, the scheme) gives a user or
    a device: its own ``route`` removed, the compile run. With the levels it is the path of his source — his
    template, else his group of users — not of the node (SPEC-R2 Ф2 «Нынешнее окно маршрута»). One object per pass
    (the panel's list of people): the templates, the groups and the users are read once."""

    def __init__(self, st, pool=None):
        self.st = st
        self.ctx = _Ctx(st, pool)
        self.ug_of = _groups_of_users(st)
        self.users = None

    def source(self, level, obj):
        """(src, {"via", "fail"}, broken (why, ref) | None) of the source «как выше» takes, or None (no source:
        the next level as ever)."""
        s = self.ctx.source(level, obj, self.ug_of)
        if s is None:
            return None
        val, broken = self.ctx.values(*s)["route"]
        return s[0], dict(val), broken

    def route(self, level, obj):
        """{"via", "fail", "from": "ugroup"|"tpl"|"user"|"default", "src_name": the name of the group or of the
        template | absent, "broken": True | absent}. A group's template is «как у группы» (the group gives it)."""
        s = self.source(level, obj)
        if s is not None:
            tid, gid = _parse_src(s[0])
            if gid:
                g = self.ctx.ugroup(gid)
                out = dict(s[1], **{"from": "ugroup", "src_name": g["name"] if g else gid})
            else:
                out = dict(s[1], **{"from": "tpl", "src_name": _tpl_name(self.ctx.tpls.get(tid), tid)})
            if s[2]:
                out["broken"] = True
            return out
        if level == "device":
            if self.users is None:
                self.users = _Users(self.st)
            return model.route_of(self.st, {"user": obj.get("user")}, self.users.get(obj.get("user")) or {})
        return model.route_of(self.st, {"user": None}, {})


def compile_route(st, level, obj, pool=None):
    """«Как выше» of an old writer that shows its result before ``_change`` compiles (the scheme, its intent after
    intent): the field ``route`` of ``obj`` (its own value removed already) compiled at once, as ``compile`` will —
    the same step of the table (rows 2–4), so the compile of the write finds it done (row 5, no journal line lost:
    the broken source is said by that compile). No levels in the state — nothing."""
    compile_field(st, level, obj, "route", pool)


def compile_field(st, level, obj, f, pool=None):
    """``compile_route`` for any field (``route`` | ``ru``): «как выше» of the intent ``rules`` of the scheme compiles
    the pair at once, so its words name the group or the template that gives it (А4), not the default of the node."""
    if not _has_levels(st):
        return
    try:
        inh = Inherit(st, pool)
        s = inh.ctx.source(level, obj, inh.ug_of)
        _step(obj, f, (s[0],) + inh.ctx.values(*s)[f] if s is not None else None, _Out())
    except Exception:                               # noqa: BLE001 — the compile of the write does it then
        return


def src_name(st, obj, f):
    """(kind "ugroup"|"tpl", name) of the source that wrote the value of ``obj``'s field ``f`` (its acting mark), or
    None — the value is its own («своё») or none. For the words of the scheme and the panel."""
    lab = acting_label(obj, f) if isinstance(obj, dict) else None
    if lab is None:
        return None
    tid, gid = _parse_src(lab["src"])
    if gid:
        g = ugroups.find(st, gid)
        return "ugroup", (g["name"] if g else gid)
    return "tpl", _tpl_name(template(st, tid), tid)


# ── «Что изменится» (CONTRACT §4) ──────────────────────────────────────────

def _path(st, dev, users=None):
    """{"via", "fail", "rules", "ru_via"} a device takes now, or None (a record the readers cannot read). ``users`` —
    ``_Users`` of a pass over every device."""
    try:
        u = (users.get(dev.get("user")) or {}) if users is not None else None
        r = model.route_of(st, dev, u)
        return {"via": r["via"], "fail": r["fail"], "rules": model.profile_of(st, dev, u)["profile"],
                "ru_via": model.ru_via_of(st, dev, u)["via"]}
    except Exception:                       # noqa: BLE001 — «Что изменится» never blocks a write by itself
        return None


def leak(p, st=None, pol=None):
    """How a path goes past the exits: ``via`` direct — always (2); through exits that go direct when they all fail —
    when the exits are dead (1); block, or exits that block — never (0). Through the exits: the route's own ``fail``
    direct, or — with ``st`` and its policy ``pol`` (``_policy``) — the «если все выходы недоступны» of its group, as
    the decision takes it (``exits.fail_of``: «main» for the pool, the group of E for exit:E, that group for
    group:<gid>). Without them only the route's own ``fail`` was read, so «напрямую» of a group (``PUT
    /api/gw/policy``), a route into such a group, an exit moved there or a group deleted into one sent the devices past
    the exits unasked (REV-direct-consent-all С2)."""
    if not p:
        return LEAK_NONE
    if p.get("via") == "direct":
        return LEAK_ALWAYS
    if p.get("via") == "block":
        return LEAK_NONE
    if p.get("fail") == "direct":
        return LEAK_FAIL
    if st is not None and pol is not None:
        try:
            from . import exits
            if exits.fail_of(st, p, {"policy": pol}) == "direct":
                return LEAK_FAIL
        except Exception:                   # noqa: BLE001 — as ``_path``: «Что изменится» never blocks by itself
            pass
    return LEAK_NONE


def _policy(st):
    """The policy of ``st`` as the readers take it (``exits.local_policy``: the unplaced exits of the pool placed) —
    read once per state of a pass and given to ``leak``; None — not readable (``leak`` reads the route's own ``fail``
    only)."""
    try:
        from . import exits
        return exits.local_policy(st)
    except Exception:                       # noqa: BLE001 — as ``_path``
        return None


def _pols(old, new, pols=None):
    """(policy of ``old``, policy of ``new``) for ``leak`` — ``pols`` as given, else read (``_policy``)."""
    return pols if pols is not None else (_policy(old), _policy(new))


def _who(st, dev, users=None):
    user = (users.get(dev.get("user")) if users is not None else model.find_user(st, dev.get("user"))) or {}
    return {"device": {"id": dev.get("id"), "name": dev.get("name")},
            "user": {"id": user.get("id"), "name": user.get("name")}}


def _warned(st):
    """{(src, field): (why, ref)} of ``gateway.cfg_warn`` (the broken sources of the last compile)."""
    g = model.peek(st)
    out = {}
    for w in g.get(WARN) or [] if isinstance(g.get(WARN), list) else []:
        if isinstance(w, dict):
            out[(w.get("src"), w.get("field"))] = (w.get("why"), w.get("ref"))
    return out


def _blocked(st, users=None):
    """{(device id, field): (src, why)} — the devices whose field comes (the level that gives it, its acting mark) from
    a broken source of ``cfg_warn``."""
    warned = _warned(st)
    if not warned:
        return {}
    users = users if users is not None else _Users(st)
    out = {}
    for d in model.peek(st)["devices"]:
        if not isinstance(d, dict) or not d.get("id"):
            continue
        try:
            user = users.get(d.get("user")) or {}
            at = model.route_of(st, d, user)["from"]
            levels = {"route": at}
            p, v = model.profile_of(st, d, user)["from"], model.ru_via_of(st, d, user)["from"]
            levels["ru"] = min(p, v, key=("device", "user", "default").index)
        except Exception:                   # noqa: BLE001
            continue
        for f, lv in levels.items():
            obj = d if lv == "device" else (user if lv == "user" else None)
            lab = acting_label(obj, f) if obj else None
            if lab and (lab["src"], f) in warned:
                out[(d["id"], f)] = (lab["src"], warned[(lab["src"], f)][0])
    return out


def diff(old, new, pols=None):
    """«Что изменится» of a write ``old`` -> ``new`` (CONTRACT §4; ``new`` — after the steps of the model, so with the
    compile; ``pols`` — ``_pols`` read already):

    * ``path`` — [{"device", "user", "before", "after"}] the devices whose ``route_of`` / ``profile_of`` /
      ``ru_via_of`` changed (``before``/``after`` — {"via", "fail", "rules", "ru_via"});
    * ``direct`` — [{"device", "user", "via", "fail"}] the devices that go past the exits more than before
      (``leak`` grew: blocked or «через выходы, при отказе — блок» -> «при отказе — напрямую» or «напрямую»; «при
      отказе — напрямую» -> «напрямую»; «при отказе» of the group counts — ``leak``). Those that already went so —
      not listed (no window, SPEC Ф2 «Договор»);
    * ``block`` — [{"device", "user", "field": "route"|"ru", "src", "why"}] those that go to the safe value by a broken
      source and did not before.

    ``device``/``user`` — {"id", "name"} (names are data: the panel shows them with textContent)."""
    u0, u1 = _Users(old), _Users(new)               # one index per state: no scan per device (REV-3316-a2 З-1)
    p0, p1 = _pols(old, new, pols)                  # one policy per state too: the «при отказе» of the groups
    was = {}
    for d in model.peek(old)["devices"]:
        if isinstance(d, dict) and d.get("id"):
            was[d["id"]] = _path(old, d, u0)
    out = {"path": [], "direct": [], "block": []}
    for d in model.peek(new)["devices"]:
        if not isinstance(d, dict) or not d.get("id"):
            continue
        now = _path(new, d, u1)
        if now is None:
            continue
        before = was.get(d["id"])
        if before is not None and before != now:
            out["path"].append(dict(_who(new, d, u1), before=before, after=now))
        if leak(now, new, p1) > leak(before, old, p0):
            out["direct"].append(dict(_who(new, d, u1), via=now["via"], fail=now["fail"]))
    b0, b1 = _blocked(old, u0), _blocked(new, u1)
    devs = dict((d.get("id"), d) for d in model.peek(new)["devices"] if isinstance(d, dict))
    for (did, f), (src, why) in sorted(b1.items()):
        if (did, f) not in b0 and did in devs:
            out["block"].append(dict(_who(new, devs[did], u1), field=f, src=src, why=why))
    return out


def need_direct_ok(changes, direct_ok):
    """The write sends somebody past the exits more than before without ``direct_ok: true`` — 409 ``direct_ok`` with
    ``data = {"need": "direct_ok", "direct": [...]}`` (the panel shows the window ``route.directTitle`` and repeats with
    ``direct_ok``; CLI — ``--direct-ok``; MCP — ``direct_ok``). Somebody: the devices of ``changes["direct"]``; the
    users of ``changes["direct_users"]`` (``unlisted``: no device of theirs listed, their next ones go so) — in
    ``data`` too; ``changes["default"]`` true — the node's default route itself (``default_direct``; ``data.default``).
    The words: the devices («N устройств пойдут мимо выходов»), else the users (named, or how many), else the node."""
    ch = changes or {}
    direct = ch.get("direct") or []
    users = ch.get("direct_users") or []
    node = ch.get("default") is True
    if not (direct or users or node) or direct_ok is True:
        return
    from .policy_ops import Refused
    if direct:
        text = trn("gw_cfg.direct_ok", len(direct))
    elif users:
        text = (tr("gw_cfg.direct_ok_user", name=str(users[0].get("name") or "")) if len(users) == 1
                else trn("gw_cfg.direct_ok_users", len(users)))
    else:
        text = tr("gw_cfg.direct_ok_default")
    data = {"need": "direct_ok", "direct": direct}
    if users:
        data["direct_users"] = users
    if node:
        data["default"] = True
    raise Refused(text, "direct_ok", 409, CONFLICT, data)


# ── the writers of the path: the sources first (SPEC Ф2 «Писатели пути») ───

def _sources(st):
    """[(kind "templates"|"ugroups", id, raw path dict)] of the sources that act and have a path."""
    out = []
    for tid, t in templates(st).items():
        secs = t.get("sections")
        p = secs.get("path") if isinstance(secs, dict) else None
        if isinstance(p, dict):
            out.append(("templates", tid, p))
    for _i, it in ugroups._acting(st):
        p = it.get("path")
        if isinstance(p, dict):
            out.append(("ugroups", it["id"], p))
    return out


def source_routes(st):
    """[(kind, id, the raw route dict)] of the paths of the sources — ``ops._routes_to`` moves ``exit:A -> exit:B`` in
    them first (``hand_over``)."""
    return [(k, i, p["route"]) for k, i, p in _sources(st) if isinstance(p.get("route"), dict)]


def group_refs(st, gid):
    """The sources pointing at the group ``gid`` of the policy: {"templates": [ids], "ugroups": [ids]} — a route
    ``group:<gid>`` (``pool`` for «main») or ``ru_via`` = gid; empty lists dropped (``policy_ops._refs``)."""
    out = {}
    for kind, i, p in _sources(st):
        r = p.get("route")
        hit = isinstance(r, dict) and model.group_of_route(r) == gid
        if hit or p.get("ru_via") == gid:
            ids = out.setdefault(kind, [])
            if i not in ids:
                ids.append(i)
    return out


def retarget_route(st, old_via, new_via):
    """Every route of a source with ``via`` = ``old_via`` -> ``new_via`` (the fail policy kept). -> how many."""
    n = 0
    for _k, _i, p in _sources(st):
        r = p.get("route")
        if isinstance(r, dict) and r.get("via") == old_via:
            p["route"] = dict(r, via=new_via)
            n += 1
    return n


def retarget_ru_via(st, gid, to):
    """Every ``ru_via`` = ``gid`` of a source -> ``to`` (``model.reassign_ru_via`` — before the group leaves). -> how
    many."""
    n = 0
    for _k, _i, p in _sources(st):
        if p.get("ru_via") == gid:
            p["ru_via"] = to
            n += 1
    return n


def exit_refs(st, eid):
    """The sources whose route goes to ``exit:<eid>``: [(kind, id)]."""
    via = "exit:" + str(eid)
    return [(k, i) for k, i, r in source_routes(st) if r.get("via") == via]


def blocked_by_exit(st, eid, why):
    """«Что изменится» of a write that breaks ``exit:<eid>`` in the sources (``exit_move`` into a Russian group —
    ``ru_exit``; ``exit_del`` of a key without a copy — ``no_exit``): [{"device", "user", "field": "route", "src",
    "why"}] — the devices whose route comes from such a source (the acting mark) and is not blocked by it yet."""
    if not exit_refs(st, eid):
        return []
    ctx = _Ctx(st)                                  # the pool as it is now: a source broken already is not listed
    ug_of = _groups_of_users(st)
    via = "exit:" + str(eid)
    users = _Users(st)
    out = []
    for d in model.peek(st)["devices"]:
        if not isinstance(d, dict) or not d.get("id"):
            continue
        try:
            user = users.get(d.get("user"))
            at = model.route_of(st, d, user or {})["from"]
            obj = d if at == "device" else (user if at == "user" else None)
            lab = acting_label(obj, "route") if obj else None
            if lab is None:
                continue
            level = "device" if obj is d else "user"
            s = ctx.source(level, obj, ug_of)
            if s is None or s[0] != lab["src"] or s[1] is None:
                continue
            r = s[1].get("route")
            if isinstance(r, dict) and r.get("via") == via and ctx.values(*s)["route"][1] is None:
                out.append(dict(_who(st, d, users), field="route", src=lab["src"], why=why))
        except Exception:                   # noqa: BLE001
            continue
    return out


# ── PUT /api/gw/cfg/<level>/<id> (CONTRACT §6.3) ──────────────────────────

def _later(field):
    from .policy_ops import bad_field
    return bad_field(field, tr("gw_cfg.later", field=field))


def later(level, section, value=None, unlink=False):
    """A write the levels do not have in this release: ``sub`` template ``unlink`` of a group or device — 400 ``field``
    «в следующих выпусках» (own recipes via ``value`` are supported at all levels, Сн7). Checked before the state lock
    (стенд T-3316). -> the error to raise or None."""
    if section == "sub" and level != "user" and unlink:
        return _later("section")
    return None


def _path_value(st, value, pool=None):
    """``value`` of the section ``path`` checked: exactly {"route": {"via", "fail"}, "rules", "ru_via"} — the route by
    ``model.check_route`` (a group of the policy abroad; ``group:<внутренняя>`` is Ф4), ``rules`` — a profile of the
    node, ``ru_via`` — ``direct`` or a Russian group of the policy. -> the clean value."""
    from .policy_ops import bad_field
    if not isinstance(value, dict):
        raise bad_field("value")
    for k in sorted(value):
        if k not in ("route", "rules", "ru_via"):
            raise bad_field(k)
    for k in ("route", "rules", "ru_via"):
        if k not in value:
            raise bad_field(k, tr("gw_cfg.path_all"))
    r = value["route"]
    if not isinstance(r, dict) or sorted(r) not in (["via"], ["fail", "via"]):
        raise bad_field("route")
    route = model.check_route(st, {"via": r.get("via"), "fail": r.get("fail")}, pool)
    rules = model.parse_profile(value["rules"], allow_inherit=False)
    via = model.parse_ru_via(st, value["ru_via"])
    if via == model.RU_VIA_INHERIT:
        raise bad_field("ru_via")
    return {"route": route, "rules": rules, "ru_via": via}


def _tpl_arg(st, tid, section):
    """A saved template ``t-…`` that is there and has the section ``section`` (a built-in ``b-…`` — a copy first,
    CONTRACT §7; a link to a template without the section would only block the path) -> its id."""
    from .policy_ops import bad_field
    t = template(st, tid) if isinstance(tid, str) and TPL_ID.fullmatch(tid) else None
    if t is None:
        raise bad_field("tpl", tr("gw_cfg.no_tpl", tpl=str(tid)[:40]))
    secs = t.get("sections")
    if not isinstance(secs, dict) or (secs.get(section) is None if section == "sub" else
                                      not isinstance(secs.get(section), dict)):
        raise bad_field("tpl", tr("gw_cfg.tpl_no_section", tpl=_tpl_name(t, tid)))
    return tid


def _cfg_set(obj, section, value):
    """``obj.cfg.<section>`` = ``value`` (None — the key goes; an empty ``cfg`` goes too)."""
    c = obj.get("cfg")
    if not isinstance(c, dict):
        if value is None:
            return                                  # nothing linked (a value that is no dict lies, acts on nothing)
        c = obj["cfg"] = {}
    if value is None:
        c.pop(section, None)
        if not c:
            obj.pop("cfg")
    else:
        c[section] = value


def pin_token(value):
    """``value`` if it is a pin this release knows — ``host`` or ``n:<N>`` (``fullmatch``, as the row of a recipe) —
    else None (a later version wrote it: it acts as none, SPEC-R4 §3.2 «Мягкое чтение»)."""
    from .subrecipe import ADDR_N
    if isinstance(value, str) and (value == PIN_HOST or ADDR_N.fullmatch(value)):
        return value
    return None


def v6_token(value):
    """``on`` / ``off`` or None (anything else acts as none)."""
    return value if isinstance(value, str) and value in V6_VALUES else None


def _addr_stored(obj):
    """``cfg.addr`` of a level as stored, if a dict; else None (a value that is no dict lies, acts on nothing)."""
    c = obj.get("cfg") if isinstance(obj, dict) else None
    a = c.get(ADDR) if isinstance(c, dict) else None
    return a if isinstance(a, dict) else None


def _addr_value(value):
    """``value`` of the section ``addr`` checked (SPEC-R4 §3.7, §6.3): a dict of some of ``pin`` (``n:<N>`` | ``host``
    | null) and ``v6`` (``on`` | ``off`` | null) — null takes the field off («как выше»). -> the clean dict; a refusal
    400 ``field`` with ``data.field`` = the field."""
    from .policy_ops import bad_field
    if not isinstance(value, dict) or not value:
        raise bad_field("value", tr("gw_cfg.addr.value"))
    for k in sorted(value, key=str):
        if k not in ADDR_FIELDS:
            raise bad_field(_echo(k), tr("gw_cfg.addr.field", field=_echo(k)))
    out = {}
    if "pin" in value:
        if value["pin"] is not None and pin_token(value["pin"]) is None:
            raise bad_field("pin", tr("gw_cfg.addr.pin", value=_echo(value["pin"])))
        out["pin"] = value["pin"]
    if "v6" in value:
        if value["v6"] is not None and v6_token(value["v6"]) is None:
            raise bad_field("v6", tr("gw_cfg.addr.v6", value=_echo(value["v6"])))
        out["v6"] = value["v6"]
    return out


def _echo(value):
    """Foreign input said back in a refusal (``subrecipe._echo``: ≤ 40 printable characters)."""
    from .subrecipe import _echo as echo
    return echo(value)


def _addr_put(st, level, obj, value=None, tpl=None, inherit=False, m=None):
    """The write of the section ``addr`` (SPEC-R4 §3.7): ``value`` merges with the stored one by the fields — a field
    given is written, a field not given stays, a field null goes; ``inherit`` — the section goes; ``tpl`` — 400 «в
    следующих выпусках» (Р-7: no template has it). An empty section is not kept; the fields of a later version in the
    stored section stay as they lie (``value``) or go with it (``inherit``)."""
    if tpl is not None:
        raise _later("tpl")
    if inherit:
        _cfg_set(obj, ADDR, None)
        return
    v = _addr_value(value)
    if v.get("pin") is not None:
        from . import give                          # lane А: the giving (CONTRACT-3317-give §5)
        give.check_pin(st, _machine(m), level, v["pin"])      # the texts to confirm — ops.cfg_set asks them
    cur = copy.deepcopy(_addr_stored(obj) or {})
    for k, x in v.items():
        if x is None:
            cur.pop(k, None)
        else:
            cur[k] = x
    _cfg_set(obj, ADDR, cur or None)


def _clear_own(obj):
    """The own path of a user or a device goes with its marks (the compile gives the value of the level above)."""
    obj["route"] = None
    obj.pop("rules", None)
    obj.pop("ru_via", None)
    for f in FIELDS:
        model.unmark(obj, f)


def put(st, level, ref, section, value=None, tpl=None, inherit=False, pool=None, m=None):
    """The write of one section of one level into ``st`` (under the caller's lock; the compile follows in
    ``ops._change``). CONTRACT §6.3:

    * ``path`` of a user or a device: ``value`` — both fields «своё» (the setters: the marks go), the link to a
      template goes; ``tpl`` — linked, the own values and marks go; ``inherit`` — all of it goes, «как выше»;
    * ``path`` of a group of users: ``value`` — ``ugroups[].path``; ``tpl`` — ``cfg.path.tpl``; each drops the other;
      ``inherit`` — both go;
    * ``sub``: ``tpl`` — ``cfg.sub.tpl``; ``inherit`` — ``cfg.sub`` goes; ``value`` — only of a user (``{"own":
      recipe}``, ``subrecipe.validate`` of lane Б), else 400 «в следующих выпусках» (Сн7);
    * ``addr`` (3.3.7.17, SPEC-R4 §3.7) of any of the three: ``value`` — ``{"pin"?, "v6"?}`` merged by the fields,
      ``inherit`` — the section goes, ``tpl`` — 400 «в следующих выпусках»; a pin is checked against the giving of the
      node (``give.check_pin``: 400 ``field``; what it asks to confirm — an IPv6 pin of a device — is asked by
      ``ops.cfg_set``, CONTRACT-3317-give §5; ``m`` — the cache of the addresses, None — read here).

    -> the raw object written (a group — its raw item)."""
    from . import policy_ops as pops
    if level not in LEVELS:
        raise pops.bad_field("level")
    if section not in SECTIONS:
        raise pops.bad_field("section")
    if sum(1 for x in (value is not None, tpl is not None, inherit is True) if x) != 1:
        raise pops.bad_field("value", tr("gw_cfg.one_of"))
    if level == "ugroup":
        _doc, obj = ugroups._raw(st, ref)
    else:
        obj = find_level(st, level, ref)
        if obj is None:
            raise pops.gone(level, ref)
    if section == "path":
        if value is not None:
            v = _path_value(st, value, pool)
            if level == "ugroup":
                obj["path"] = v
            else:
                model.set_route(obj, v["route"]["via"], v["route"]["fail"], st=st, pool=pool)
                model.set_profile(obj, v["rules"])
                model.set_ru_via(st, obj, v["ru_via"])
            _cfg_set(obj, "path", None)
        elif tpl is not None:
            _cfg_set(obj, "path", {"tpl": _tpl_arg(st, tpl, "path")})
            if level == "ugroup":
                obj.pop("path", None)
            else:
                _clear_own(obj)
        else:
            _cfg_set(obj, "path", None)
            if level == "ugroup":
                obj.pop("path", None)
            else:
                _clear_own(obj)
        return obj
    if section == ADDR:
        _addr_put(st, level, obj, value=value, tpl=tpl, inherit=inherit, m=m)
        return obj
    if value is not None:
        e = later(level, "sub", value=value)
        if e is not None:
            raise e
        if not isinstance(value, dict) or sorted(value) != ["own"]:
            raise pops.bad_field("value")
        from . import subrecipe
        _cfg_set(obj, "sub", {"own": subrecipe.validate(value["own"], level, st)})
    elif tpl is not None:
        _cfg_set(obj, "sub", {"tpl": _tpl_arg(st, tpl, "sub")})
    else:
        _cfg_set(obj, "sub", None)
    return obj


def show(st, level, obj, pool=None, m=None):
    """``GET /api/gw/cfg/<level>/<id>`` (CONTRACT §6.2; SPEC-R4 §5.2): {"level", "id", "name", "path": {"route", "ru",
    "ver"}, "sub": {"value", "src", "from", "tpl", "ver"}, "addr": {"pin", "v6", "now"?, "ver"}}."""
    eff = effective(st, level, obj, pool, m)
    path = dict(eff["path"], ver=level_ver(level, obj, "path"))
    sub = dict(eff["sub"], ver=level_ver(level, obj, "sub"))
    addr = dict(eff["addr"], ver=level_ver(level, obj, ADDR))
    return {"level": level, "id": obj.get("id"), "name": obj.get("name"), "path": path, "sub": sub, "addr": addr}


def addr_diff(old, new, m=None):
    """``changes.addr`` and ``changes.reissue`` of a write of the section ``addr`` (SPEC-R4 §5.1; CONTRACT-3317-give §8)
    — {"addr": [{"device", "user", "before": {"n", "fam"}, "after": {"n", "fam"}}], "reissue": [{"device", "user",
    "kinds", "hard"}]}: ``give.changes`` of lane А on the states before and after ``put`` (one rule for every writer
    of the giving); ``ops.cfg_set`` of lane А puts them into ``changes``. ``m`` — the cache (None — read here)."""
    from . import give                              # lane А: the giving (CONTRACT-3317-give §8)
    got = give.changes(old, new, _machine(m))
    return {"addr": list(got.get("addr") or []), "reissue": list(got.get("reissue") or [])}


# ── the old route writers past the exits (REV-3316-a2 С-1; А4 — CLI, MCP, the bot; стенд T-3316 — любой маршрут) ──────

def route_direct(old, new, obj):
    """The devices a write of the route of ``obj`` (a user or a device of ``new``, after the compile) sends past the
    exits more than before (``diff`` ``direct``): an explicit «напрямую» or «через выходы, при отказе — напрямую»
    over a path through the exits or a block — his own, of his group of users, of a template or the node's — and
    «как выше» that gives such a path. The rule of every write of the path (CONTRACT §3 п. 2), now for the old
    writers too: the window of the panel (``policy_ops.set_route``), ``ops.user_route``/``device_route`` (CLI, MCP,
    the bot). Until 3.3.7.16 an explicit route and «как выше» without a source passed without consent; the stand
    T-3316 found «напрямую» of the CLI past a group «блок» with no ``--direct-ok`` — the decision of the
    coordinator 03.11: consent only explicit. Only the devices of ``obj`` (the device itself; the devices of the user)
    — the route of one object moves no one else: what the compile of a state edited by hand gives to others is not
    this write's to ask for (any write compiles). Devices that already went so — not listed (no window); [] for no
    object."""
    if obj is None:
        return []
    oid, dev = obj.get("id"), isinstance(obj.get("user"), str)
    return [x for x in diff(old, new)["direct"] if (x["device"]["id"] if dev else x["user"]["id"]) == oid]


def created_direct(old, new, what, obj, direct_ok):
    """The consent «мимо выходов» of a user or a device created with its own route (``ops.user_add``/``device_add``
    with ``via``: CLI ``--route``, MCP ``route``, ``POST /api/gw/users|devices``; REV-3316-final З2) — the rule of a
    write of the route (``route_direct``, CONTRACT §3 п. 2, §10 п. 6): a new device whose path goes past the exits is
    listed, without ``direct_ok`` — 409 ``direct_ok``. A new user has no devices yet, but every device added to him
    without its own route takes his path (``device_add`` asks nothing then): his own path past the exits — the same
    409 with ``data.direct`` = [] and words that name him. Without an own route (the bot, the wizard) nothing is asked:
    the new object takes the path of the level above as it is. -> the rows of the devices confirmed ([] for a
    user), or None when nothing goes past the exits."""
    if what == "device":
        direct = route_direct(old, new, obj)
        need_direct_ok({"direct": direct}, direct_ok)
        return direct or None
    users = users_direct(old, new, obj) if obj is not None else []
    if not users:
        return None
    need_direct_ok_users([], users, direct_ok)
    return []


def _next_path(st, user):
    """The route the next device of ``user`` takes — one added without its own route (``model.route_of`` of a device
    with no route: his own, of his group of users or of a template after the compile, else the node's); None — no
    such user or a record the readers cannot read."""
    if not isinstance(user, dict):
        return None
    try:
        return model.route_of(st, {"user": user.get("id")}, user)
    except Exception:                       # noqa: BLE001 — as ``_path``: «Что изменится» never blocks by itself
        return None


def users_direct(old, new, obj=None, pols=None):
    """The users whose NEXT device goes past the exits more than before (``leak`` of ``_next_path`` grew) — the devices
    a write sends there that ``diff`` cannot list, for they are not there yet: ``gw user route Петя direct`` of a user
    with no device (or with each device on its own route) passed without consent, and every device added to him later
    without its own route took «напрямую» (``device_add`` asks nothing then; the merge of 3.3.7.16 into 3.3.7.17, п. 2
    of the brief). ``obj`` — only this user of ``new`` (a write of his route, a creation); None — every user of
    ``new`` (a write of a group of users or a template, ``ops._path_write``). A user not in ``old`` (created by the
    write) — before is nothing. ``pols`` — ``_pols`` read already. -> [{"id", "name"}] (names are data)."""
    u0 = _Users(old)
    p0, p1 = _pols(old, new, pols)
    users = [obj] if obj is not None else [u for u in model.peek(new)["users"] if isinstance(u, dict)]
    out = []
    for u in users:
        uid = u.get("id")
        now = leak(_next_path(new, u), new, p1) if isinstance(uid, str) else LEAK_NONE
        if now > LEAK_NONE and now > leak(_next_path(old, u0.by_id.get(uid)), old, p0):
            out.append({"id": uid, "name": u.get("name")})
    return out


def need_direct_ok_users(direct, users, direct_ok):
    """The rule of ``need_direct_ok`` for the next devices (``users_direct``), asked AFTER it: no device listed
    (``direct`` empty) but users whose next devices go past the exits more than before, without ``direct_ok: true`` —
    the same 409 ``direct_ok`` with ``data.direct`` = [] (as a user created with «напрямую», REV-3316-final З2) and
    words that name him («Устройства пользователя «Петя» пойдут мимо выходов») or say how many. Devices listed —
    their refusal asked already, its consent covers the write."""
    if direct or not users or direct_ok is True:
        return
    need_direct_ok({"direct": [], "direct_users": unlisted([], users)}, direct_ok)


def unlisted(direct, users):
    """The users of ``users_direct`` that no row of ``direct`` names, once each — their next devices go past the exits
    and none of theirs is in the list (a member without devices of a mixed group, REV-merge-16-into-17 придирка 7):
    ``changes.direct_users`` and ``data.direct_users`` (CONTRACT §3 п. 2, §4). -> [{"id", "name"}]."""
    named = set(x["user"].get("id") for x in direct or () if isinstance(x, dict) and isinstance(x.get("user"), dict))
    out, seen = [], set()
    for u in users or ():
        uid = u.get("id") if isinstance(u, dict) else None
        if uid is not None and uid not in named and uid not in seen:
            seen.add(uid)
            out.append(u)
    return out


def default_direct(old, new, pols=None):
    """The rule of a write of the node's default route — ``gw route``, MCP ``default_route_set``, ``PUT
    /api/gw/route``, the scheme (решение координатора 03.11, GOAL «мимо выходов» везде с согласием): None — the
    node's route goes past the exits no more than before (``leak``); else the rows of ``diff`` ``direct`` whose route
    comes from the node ([] — no such device yet: every next user and device without a route of its own takes it, the
    bot and the wizard ask nothing then — so the write asks even with nobody to list). Only the devices of the node's
    level: what the compile gives to others is not this write's to ask for (as ``route_direct``). ``pols`` — ``_pols``
    read already."""
    pols = _pols(old, new, pols)
    if not _node_leaks(old, new, pols):
        return None
    users = _Users(new)
    devs = dict((d.get("id"), d) for d in model.peek(new)["devices"] if isinstance(d, dict) and d.get("id"))
    out = []
    for x in diff(old, new, pols)["direct"]:
        d = devs.get(x["device"]["id"])
        try:
            frm = model.route_of(new, d, users.get(d.get("user")) or {})["from"] if d is not None else None
        except Exception:                   # noqa: BLE001 — as ``_path``
            frm = None
        if frm == "default":
            out.append(x)
    return out


def _node_leaks(old, new, pols):
    """The node's own path (the next user or device without a route of his own takes it) goes past the exits more
    than before (``leak``, the «при отказе» of its group counted)."""
    return leak(_next_path(new, {}), new, pols[1]) > leak(_next_path(old, {}), old, pols[0])


def path_direct(old, new):
    """«Мимо выходов» of a write that may move the path of anybody — the policy of the exits (``policy_ops``: the
    «если все выходы недоступны» of a group, an exit moved into another group, a group deleted with its exits and
    routes moved; REV-direct-consent-all С2): the devices of ``diff`` ``direct``, the users with none of theirs listed
    whose next devices go so (``unlisted`` of ``users_direct``) and the node's own path (``default``). -> the
    ``changes`` of ``need_direct_ok``: {"direct": [...], "direct_users"?: [...], "default"?: True} (the keys only when
    there is something)."""
    pols = _pols(old, new)
    out = {"direct": diff(old, new, pols)["direct"]}
    users = unlisted(out["direct"], users_direct(old, new, pols=pols))
    if users:
        out["direct_users"] = users
    if _node_leaks(old, new, pols):
        out["default"] = True
    return out


def need_direct_ok_default(direct, direct_ok):
    """``need_direct_ok`` of a write of the node's default route: ``direct`` — ``default_direct`` (None — asks
    nothing)."""
    if direct is not None:
        need_direct_ok({"direct": direct, "default": True}, direct_ok)


def direct_ok_log_key(via):
    """The line of the journal of a route written past the exits with consent: «как выше» (``via`` inherit or none)
    — ``gw_cfg.log.direct_ok``, an explicit route — ``gw_cfg.log.direct_ok_own``."""
    return "gw_cfg.log.direct_ok" if (via or "inherit") == "inherit" else "gw_cfg.log.direct_ok_own"


# ── «Что изменится» in the subscription (CONTRACT §4 ``sub``; А4) ──────────

def _has_sub(st):
    """Some user, device or group of users is linked with a recipe (``cfg.sub``) — else no subscription changes."""
    g = st.get("gateway") if isinstance(st, dict) else None
    if not isinstance(g, dict):
        return False
    doc = g.get(ugroups.KEY)
    items = doc.get("items") if isinstance(doc, dict) else None
    for objs in (g.get("users"), g.get("devices"), items):
        for o in objs if isinstance(objs, list) else ():
            c = o.get("cfg") if isinstance(o, dict) else None
            if isinstance(c, dict) and "sub" in c:
                return True
    return False


def _sub_sigs(st):
    """{device id: (mode, rows, title)} — what the part of a device in the body of its user's subscription depends on
    (``panel/userpage._sub_plan``): the rows that act for it (None — as without a recipe), whether ANY device of the
    user has rows (the order of the whole body changes then), the title of the user. One pass with indexes."""
    tpls = templates(st)
    ug_of = _groups_of_users(st)
    users = _Users(st)
    per_user, titles = {}, {}
    for d in model.peek(st)["devices"]:
        if not isinstance(d, dict) or not isinstance(d.get("id"), str):
            continue
        user = users.get(d.get("user"))
        uid = user.get("id") if isinstance(user, dict) else None
        chain = _sub_chain("device", d, user, ug_of.get(uid) if uid else None)
        hit, _skip = _sub_field(tpls, chain, _rows_of)
        acting = tuple((p["kind"], p["addr"], p.get("name")) for p in hit[3]["pairs"]) if hit is not None and hit[3] is not None \
            else None
        if uid not in titles:
            hit, _skip = _sub_field(tpls, chain[1:], _title_of)
            titles[uid] = hit[3]["title"] if hit is not None and hit[3] is not None else None
        h_nm, _ = _sub_field(tpls, chain, lambda r: ("clean_names" in r) or ("prefix" in r))
        h_am, _ = _sub_field(tpls, chain, lambda r: "addr_mode" in r)
        opts = (bool(h_nm[3].get("clean_names")) if h_nm and h_nm[3] else False,
                h_nm[3].get("prefix") if h_nm and h_nm[3] else None,
                h_am[3]["addr_mode"] if h_am and h_am[3] else None)
        per_user.setdefault(uid or ("?", str(d.get("user"))), []).append((d["id"], acting, titles[uid], opts))
    out = {}
    for items in per_user.values():
        mode = any(r for _did, r, _t, _o in items)
        for did, r, t, o in items:
            out[did] = (mode, r if mode else None, t, o)
    return out


def sub_diff(old, new):
    """``changes.sub`` (CONTRACT §4): [{"device", "user"}] — the devices whose lines in the subscription change by the
    recipe (its rows, the order of the body, the title). The access to protocols is ``changes.grant``. No recipe in
    either state — [] at once (a node without recipes pays nothing)."""
    if not (_has_sub(old) or _has_sub(new)):
        return []
    a, b = _sub_sigs(old), _sub_sigs(new)
    users = _Users(new)
    return [_who(new, d, users) for d in model.peek(new)["devices"]
            if isinstance(d, dict) and d.get("id") in a and d.get("id") in b and a[d["id"]] != b[d["id"]]]


# ── «Выдать» и «Отвязать» (3.3.7.16 Ф10; CONTRACT §6.3, §7.1) ──────────────

MAX_TARGETS = 10000
_TARGET_REF = {"user": re.compile(r"^u-[0-9a-f]{8}$"), "device": re.compile(r"^d-[0-9a-f]{8}$"),
               "ugroup": re.compile(r"^ug-[0-9a-f]{6}$")}


def parse_targets(targets, ids_only=False):
    """``targets`` of «Выдать» — ["user:<ref>", "device:<ref>", "ugroup:<id>"] (or pairs) -> [(level, ref)] without
    repeats, in order. ``ids_only`` (the API) — the refs are ids; else (CLI, MCP) a user or a device may be named. A bad
    one — 400 ``field`` «targets»."""
    from .policy_ops import bad_field
    if not isinstance(targets, (list, tuple)) or not targets or len(targets) > MAX_TARGETS:
        raise bad_field("targets", tr("gw_cfg.targets"))
    out, seen = [], set()
    for t in targets:
        if isinstance(t, str):
            level, _sep, ref = t.partition(":")
        elif isinstance(t, (list, tuple)) and len(t) == 2:
            level, ref = t
        else:
            raise bad_field("targets", tr("gw_cfg.targets"))
        if level not in LEVELS or not isinstance(ref, str) or not ref or len(ref) > 80 \
                or (ids_only or level == "ugroup") and not _TARGET_REF[level].fullmatch(ref):
            raise bad_field("targets", tr("gw_cfg.targets"))
        if (level, ref) not in seen:
            seen.add((level, ref))
            out.append((level, ref))
    return out


def tpl_sections(t):
    """The sections of a stored template a «Выдать» links: ``path`` (a dict) and ``sub`` (set), in that order."""
    secs = t.get("sections") if isinstance(t, dict) else None
    secs = secs if isinstance(secs, dict) else {}
    return [s for s in TPL_SECTIONS if (isinstance(secs.get(s), dict) if s == "path" else secs.get(s) is not None)]


def issued(st):
    """{tid: [{"level", "id", "name", "sections": ["path"|"sub"]}]} — who is linked with which template now (the groups
    of users as they act, then the users, then the devices); a link to a template that is gone is listed under its
    id too (the panel shows «Кому выдан» of the templates there are)."""
    out = {}

    def add(level, o):
        if not isinstance(o, dict) or not isinstance(o.get("id"), str):
            return
        by = {}
        for sec in TPL_SECTIONS:
            t = _link(o, sec)
            if isinstance(t, str):
                by.setdefault(t, []).append(sec)
        for t, secs in by.items():
            out.setdefault(t, []).append({"level": level, "id": o.get("id"), "name": o.get("name"), "sections": secs})
    for g in ugroups.load(st):
        add("ugroup", g)
    gw = model.peek(st)
    for u in gw["users"]:
        add("user", u)
    for d in gw["devices"]:
        add("device", d)
    return out


def _obj_of(st, level, ref):
    """The raw object of a level for a write (a group — its raw item) or 404 ``gone``."""
    from . import policy_ops as pops
    if level == "ugroup":
        return ugroups._raw(st, ref)[1]
    obj = find_level(st, level, ref)
    if obj is None:
        raise pops.gone(level, ref)
    return obj


def issue(st, tid, targets, grant=(), pool=None):
    """«Выдать шаблон» into ``st`` (the caller holds the lock; the compile follows in ``ops._change``): every target is
    linked with every section the saved template ``tid`` has (``put`` … ``tpl``: a user's own path goes — the values
    come by the compile); ``grant`` — the access to those protocols, once, only added, to the devices of the targets
    there are now (``model.grant``; a device added later gets none by itself — SPEC Ф10, REV З-4); a protocol not
    installed on the node — 409 ``not_installed``, as the scheme. -> {"targets":
    [(level, id)], "grant": [{"device", "user", "kinds"}]}."""
    from . import policy_ops as pops
    t = template(st, tid) if isinstance(tid, str) and TPL_ID.fullmatch(tid) else None
    if t is None:
        raise pops.gone("template", tid)
    secs = tpl_sections(t)
    if not secs:
        raise pops.bad_field("tpl", tr("gw_cfg.tpl_empty", tpl=_tpl_name(t, tid)))
    for k in grant:                                 # as the scheme gives access (REV-3316-a4 З-2)
        if model.inbound(st, k) is None:
            from . import registry
            raise pops.Refused(tr("gw_cfg.grant_not_installed", title=registry.title(k)), "not_installed", 409,
                               CONFLICT, {"field": "grant", "kind": k})
    done, devs = [], []
    users = _Users(st)
    mine = {}
    for d in model.peek(st)["devices"]:
        if isinstance(d, dict) and isinstance(d.get("user"), str):
            mine.setdefault(d["user"], []).append(d)
    for level, ref in targets:
        obj = _obj_of(st, level, ref)
        for sec in secs:
            put(st, level, obj.get("id"), sec, tpl=tid, pool=pool)
        done.append((level, obj.get("id")))
        if level == "device":
            devs.append(obj)
        elif level == "user":
            devs += mine.get(obj.get("id"), [])
        else:
            for uid in ugroups.find(st, obj.get("id"))["users"]:
                devs += mine.get(uid, [])
    given, seen = [], set()
    for d in devs:
        if id(d) in seen:
            continue
        seen.add(id(d))
        kinds = [k for k in grant if k not in (d.get("access") or [])]
        for k in kinds:
            model.grant(st, d, k)
        if kinds:
            given.append(dict(_who(st, d, users), kinds=kinds))
    return {"targets": done, "grant": given}


def unlink(st, level, ref, section, pool=None):
    """«Отвязать» (CONTRACT §6.3): the values stay, the link and the marks go — «своё». ``path`` of a user or a device:
    its fields without marks (a value a template or the group gave becomes his own); of a group of users: the path of
    its template copied into ``ugroups[].path`` (a broken template — the safe values it gives now). ``sub`` of a user:
    the recipe of the template copied into ``cfg.sub.own`` (a template gone or without ``sub`` — the link goes and
    the chain passes on to the level above: the subscription may change, ``changes.sub`` of the dry run shows it —
    REV-3316-a4 П-1); of a group or a device — 400 «в следующих выпусках» (Сн7). A section a template has not in this
    release (``addr``, Р-7: its ``tpl`` comes from a later version only) — the same 400, nothing touched (REV-3317-Sh3
    З2). Nothing linked (a mark of his group is no link) — 400 ``field`` ``section``.
    -> the raw object."""
    from . import policy_ops as pops
    if level not in LEVELS:
        raise pops.bad_field("level")
    if section not in SECTIONS:
        raise pops.bad_field("section")
    if section not in TPL_SECTIONS:
        raise _later("section")
    obj = _obj_of(st, level, ref)
    link = _link(obj, section)
    if section == "sub":
        e = later(level, section, unlink=True)
        if e is not None:
            raise e
        if link is None:
            raise pops.bad_field("section", tr("gw_cfg.not_linked"))
        t = template(st, link)
        secs = t.get("sections") if isinstance(t, dict) else None
        rec = secs.get("sub") if isinstance(secs, dict) else None
        _cfg_set(obj, "sub", {"own": copy.deepcopy(rec)} if isinstance(rec, dict) else None)
        return obj
    if level == "ugroup":
        if link is None:
            raise pops.bad_field("section", tr("gw_cfg.not_linked"))
        ctx = _Ctx(st, pool)
        vals = ctx.values(*ctx.tpl_source(link, None))
        route, ru = vals["route"][0], vals["ru"][0]
        obj["path"] = {"route": dict(route), "rules": ru["rules"], "ru_via": ru["ru_via"]}
        _cfg_set(obj, "path", None)
        return obj
    if link is None:                                # a mark of his group is not a link (REV-3316-a4 З-1)
        raise pops.bad_field("section", tr("gw_cfg.not_linked"))
    _cfg_set(obj, "path", None)
    for f in FIELDS:
        model.unmark(obj, f)
    return obj


def drop_links(st, tid, outcome, pool=None):
    """Before the template ``tid`` goes (``DELETE`` of a template, CONTRACT §7.1): every level linked with it —
    ``unlink`` (a copy in place) or ``inherit`` (the link goes; the compile gives «как выше», an own field stays own).
    The subscription of a group or a device has no copy (Сн7): it goes «как выше» either way. -> [{"level", "id",
    "name"}] of those whose subscription went «как выше» by ``unlink``."""
    went = []
    for row in issued(st).get(tid, []):
        obj = _obj_of(st, row["level"], row["id"])
        for sec in row["sections"]:
            if outcome == "unlink" and (sec == "path" or row["level"] == "user"):
                unlink(st, row["level"], row["id"], sec, pool)
            else:
                _cfg_set(obj, sec, None)
                if outcome == "unlink":
                    went.append({"level": row["level"], "id": row["id"], "name": row["name"]})
    return went
