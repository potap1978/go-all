"""Templates of the settings of users (3.3.7.16 Ф2 «хранилище», Ф10; handoff/SPEC-R2-3316-2026-10-30.md §2 п. 6, 10;
handoff/briefs/CONTRACT-3316-cfg.md §1, §7.2) — the store only: plain functions on the dict state, as ``ugroups``.
The callers (``ops``, ``cfg``, the API of CONTRACT А2/А4) hold the state lock, save, compile the path and count «Что
изменится»; nothing here calls ``ops`` or compiles.

    st["gateway"]["templates"] = {"items": [{"id": "t-1a2b3c", "name": "Семья", "from_builtin"?: "b-exits",
                                             "sections": {"path"?: {...}, "sub"?: recipe, <sections of a later
                                             version>}, <fields of a later version>}]}

    path = {"route": {"via", "fail"}, "rules": "all_exit" | "ru_direct", "ru_via": "direct" | "<gid of a ru group>"}
    sub  = the recipe of ``subrecipe`` ({"v": 1, "title"?, "rows": [...]})

No key — no templates: nothing here adds ``templates`` to a state that has none (a node without templates stays byte
for byte). ≤ ``MAX`` templates. Ids ``t-<6 hex>``; the built-in ones (``BUILTIN``, ``b-<word>``) live in the code, never
in the state: a level is linked only with a saved copy (``copy_builtin``).

Two ways in (REV-SPEC-R2 С-2):

* the WRITE is strict — ``validate_write``: only ``name`` and ``sections`` with ``path`` and ``sub``; ``filter``,
  ``rules``, ``addr``, ``limits``, ``access`` and any other section or field — refused with the words «в следующих
  выпусках»; ``put`` replaces only ``name``, ``path`` and ``sub`` — the other stored sections and fields stay byte for
  byte (a rollback from 3.3.7.17 or its ``.kbk`` loses nothing);
* the READ is soft — ``load``, ``find``: an item that is not a dict, has an id not of the form ``t-<6 hex>`` or repeats
  an id read before does not act (it lies as it is); a name that is not a text — the id; ``sections`` that is not a
  dict — no section. Whether a section acts is the business of its reader (the compile of the path — ``cfg``, the
  subscription — ``subrecipe.read``)."""

import copy
import random
import re

from .. import names
from ..errors import USAGE
from ..i18n import tr
from . import subrecipe

KEY = "templates"
MAX = 50                                # saved templates on a node (CONTRACT §7.2)
ID = re.compile(r"^t-[0-9a-f]{6}$")      # always ``fullmatch``: «$» lets a trailing «\n» in (REV-3316-b2 П-1)
SECTIONS = ("path", "sub")              # the sections this release writes; the rest — «в следующих выпусках»
NEXT_SECTIONS = ("filter", "rules", "addr", "limits", "access")
REQUEST_KEYS = ("ver", "confirm_not_rf", "orgs", "direct_ok", "outcome")   # words of the request, read by the API
PATH_KEYS = ("route", "rules", "ru_via")
_rng = random.SystemRandom()

# the built-in templates (§2 п. 10): in the code, never in the state; «Выдать» or «Сделать свой» — a saved copy
BUILTIN = (
    {"id": "b-exits", "name_key": "gw_sub.tpl.builtin.exits",
     "sections": {"path": {"route": {"via": "pool", "fail": "block"}, "rules": "all_exit", "ru_via": "direct"}}},
    {"id": "b-ru-direct", "name_key": "gw_sub.tpl.builtin.ru_direct",
     "sections": {"path": {"route": {"via": "pool", "fail": "block"}, "rules": "ru_direct", "ru_via": "direct"}}},
    {"id": "b-sub-vless-awg", "name_key": "gw_sub.tpl.builtin.sub_vless_awg",
     "sections": {"sub": {"v": 1, "rows": [{"kind": "vless", "addr": "main"}, {"kind": "awg3", "addr": "main"},
                                           {"kind": "awg2", "addr": "main"}, {"kind": "awg1", "addr": "main"}]}}},
)


def _refuse(text, key, data=None):
    """400 with its own word for the API (``template_limit``, ``template_name_taken``, ``field``) —
    ``policy_ops.Refused``, as the refusals of the groups."""
    from .policy_ops import Refused
    return Refused(text, key, 400, USAGE, data)


def builtin(bid, lang=None):
    """The built-in template ``bid`` with its ``name`` in ``lang`` (a deep copy), or None."""
    for b in BUILTIN:
        if b["id"] == bid:
            out = copy.deepcopy(b)
            out["name"] = tr(b["name_key"], lang)
            return out
    return None


# ── the soft read ──────────────────────────────────────────────────────────

def _doc(st):
    g = (st or {}).get("gateway")
    doc = g.get(KEY) if isinstance(g, dict) else None
    return doc if isinstance(doc, dict) else None


def _acting(st):
    """[raw item] of the items that act: a dict with an id ``t-<6 hex>`` not seen before."""
    doc = _doc(st)
    items = doc.get("items") if doc else None
    if not isinstance(items, list):
        return []
    out, seen = [], set()
    for it in items:
        if isinstance(it, dict) and isinstance(it.get("id"), str) and ID.fullmatch(it["id"]) and it["id"] not in seen:
            seen.add(it["id"])
            out.append(it)
    return out


def _view(it):
    v = copy.deepcopy(it)
    if not isinstance(v.get("name"), str) or not v["name"]:
        v["name"] = v["id"]                 # a hand edit without a name: the id is what can be shown
    if not isinstance(v.get("sections"), dict):
        v["sections"] = {}
    if not isinstance(v.get("from_builtin"), str):
        v["from_builtin"] = None
    return v


def load(st):
    """The templates as they act (deep copies, ``st`` untouched): [{"id", "name", "from_builtin", "sections", ...the
    rest as stored}]."""
    return [_view(it) for it in _acting(st)]


def find(st, tid):
    """The saved template ``tid`` as it acts, or None (a built-in id — None: see ``builtin``)."""
    for it in _acting(st):
        if it["id"] == tid:
            return _view(it)
    return None


def ver(t):
    """``ver`` of a template (CONTRACT §2): of the template as ``load``/``find`` give it, or of the record of a built-in
    one in the code."""
    from .policy_ops import ver_of
    return ver_of(t)


def public(t):
    """A template for the API (CONTRACT §7.1): {"id", "name", "from_builtin", "sections": {"path"?, "sub"?}} — the
    sections of a later version are not shown (they lie in the state as they are)."""
    sec = t.get("sections") if isinstance(t.get("sections"), dict) else {}
    return {"id": t["id"], "name": t.get("name") or t["id"], "from_builtin": t.get("from_builtin"),
            "sections": dict((k, copy.deepcopy(sec[k])) for k in SECTIONS if k in sec)}


# ── the strict write ───────────────────────────────────────────────────────

def _path(st, value):
    """A path of a template: all three fields, checked with the state as every writer of a route
    (``model.check_route``: a group of the policy that is there and foreign, not an exit of a Russian group); ``rules``
    — ``DEFAULT_PROFILES``; ``ru_via`` — ``direct`` or a Russian group (a template sets the pair fully: no ``inherit``,
    §2 п. 3)."""
    from . import model
    from ..errors import KaskadError
    if not isinstance(value, dict):
        raise _refuse(tr("gw_sub.tpl.err.path"), "field", {"field": "sections.path"})
    for k in value:
        if k not in PATH_KEYS:
            raise _refuse(tr("gw_sub.tpl.err.next_field", name=str(k)[:40]), "field", {"field": "sections.path"})
    for k in PATH_KEYS:
        if k not in value:
            raise _refuse(tr("gw_sub.tpl.err.path"), "field", {"field": "sections.path." + k})
    try:
        if not isinstance(value["route"], dict):
            raise KaskadError(tr("gw_sub.tpl.err.path"), code=USAGE)
        route = model.check_route(st, value["route"])
    except KaskadError as e:
        raise _refuse(str(e), "field", {"field": "sections.path.route"})
    if value["rules"] not in model.DEFAULT_PROFILES:
        raise _refuse(tr("gw_sub.tpl.err.rules", rules=", ".join(model.DEFAULT_PROFILES)), "field",
                      {"field": "sections.path.rules"})
    try:
        ru_via = model.parse_ru_via(st, value["ru_via"])
    except KaskadError as e:
        raise _refuse(str(e), "field", {"field": "sections.path.ru_via"})
    if ru_via == model.RU_VIA_INHERIT:
        raise _refuse(tr("gw_sub.tpl.err.ru_via"), "field", {"field": "sections.path.ru_via"})
    return {"route": {"via": route["via"], "fail": route["fail"]}, "rules": value["rules"], "ru_via": ru_via}


def _name(st, value, self_id=None):
    """``names.check`` (1..40, NFC, no control, invisible or bidi characters — a refusal, never a replacement); the
    same name as another template (``names.same``) — refused."""
    name = names.check(value, "name")
    if names.duplicates([(v["id"], v["name"]) for v in load(st)], name, self_id=self_id):
        raise _refuse(tr("gw_sub.tpl.err.name_taken", name=name), "template_name_taken", {"field": "name"})
    return name


def validate_write(st, doc, partial=False, self_id=None):
    """The clean ``{"name"?, "sections"?: {"path"?, "sub"?}}`` of a body of the API, or a refusal 400 with
    ``data.field``. ``partial`` (``PUT``): ``name`` may be absent; else (``POST``) it is needed. ``sections`` given —
    it says the whole of ``path`` and ``sub`` (no key, or null — the section goes). The words of the request
    (``REQUEST_KEYS``) are the API's, not checked here; any other key — refused."""
    if not isinstance(doc, dict):
        raise _refuse(tr("gw_sub.tpl.err.type"), "field", {"field": "body"})
    for k in doc:
        if k not in ("name", "sections") and k not in REQUEST_KEYS:
            raise _refuse(tr("gw_sub.tpl.err.next_field", name=str(k)[:40]), "field", {"field": str(k)[:40]})
    out = {}
    if "name" in doc or not partial:
        out["name"] = _name(st, doc.get("name"), self_id=self_id)
    if "sections" in doc:
        sec = doc["sections"]
        if sec is None:
            sec = {}
        if not isinstance(sec, dict):
            raise _refuse(tr("gw_sub.tpl.err.sections"), "field", {"field": "sections"})
        for k in sec:
            if k not in SECTIONS:
                key = "gw_sub.tpl.err.next_section"
                raise _refuse(tr(key, name=str(k)[:40]), "field", {"field": "sections." + str(k)[:40]})
        clean = {}
        if sec.get("path") is not None:
            clean["path"] = _path(st, sec["path"])
        if sec.get("sub") is not None:
            clean["sub"] = subrecipe.validate(sec["sub"], "template", st)      # n:<N> of this server
        out["sections"] = clean
    return out


# ── the writers (the caller holds the lock and saves) ──────────────────────

def _doc_w(st):
    """``gateway.templates`` for a write — made when missing; ``items`` not a list — a new list (a hand edit)."""
    g = st.setdefault("gateway", {})
    doc = g.get(KEY)
    if not isinstance(doc, dict):
        doc = g[KEY] = {}
    if not isinstance(doc.get("items"), list):
        doc["items"] = []
    return doc


def _raw(st, tid):
    """The acting raw item ``tid`` or ``policy_ops.gone`` (404 ``gone``, ``data.template``)."""
    from . import policy_ops
    for it in _acting(st):
        if it["id"] == tid:
            return it
    raise policy_ops.gone("template", tid)


def _new_id(st):
    doc = _doc(st)
    items = doc.get("items") if doc else None
    taken = set(it.get("id") for it in items if isinstance(it, dict)) if isinstance(items, list) else set()
    while True:
        i = "t-%06x" % _rng.randrange(1 << 24)
        if i not in taken:
            return i


def _room(st):
    if len(_acting(st)) >= MAX:
        raise _refuse(tr("gw_sub.tpl.err.limit", max=MAX), "template_limit", {"max": MAX})


def add(st, doc):
    """A new template of the body ``doc`` (``validate_write``, ``name`` needed) -> the new raw item."""
    _room(st)
    clean = validate_write(st, doc)
    item = {"id": _new_id(st), "name": clean["name"], "sections": clean.get("sections", {})}
    _doc_w(st)["items"].append(item)
    return item


def put(st, tid, doc):
    """The template ``tid`` takes ``name`` and, when ``sections`` is given, ``path`` and ``sub`` of ``doc`` (absent —
    the section goes); its other sections and fields stay byte for byte -> the raw item."""
    it = _raw(st, tid)
    clean = validate_write(st, doc, partial=True, self_id=tid)
    if "name" in clean:
        it["name"] = clean["name"]
    if "sections" in clean:
        if not isinstance(it.get("sections"), dict):
            it["sections"] = {}
        for k in SECTIONS:
            if k in clean["sections"]:
                it["sections"][k] = clean["sections"][k]
            else:
                it["sections"].pop(k, None)
    return it


def remove(st, tid):
    """The template ``tid`` goes (every item with that id — a repeat that did not act too). What becomes of the levels
    linked with it (``unlink`` / ``inherit``) is the caller's (``cfg``, CONTRACT §7.1). -> the raw item."""
    it = _raw(st, tid)
    doc = _doc_w(st)
    doc["items"] = [x for x in doc["items"] if not (isinstance(x, dict) and x.get("id") == tid)]
    return it


def copy_name(st, base, lang=None):
    """«<base> (копия)», then «(копия 2)», «(копия 3)» … — the first name no template has (``names.same``); a long
    ``base`` is cut with «…», the tail stays whole (``names.fit``)."""
    have = [(v["id"], v["name"]) for v in load(st)]
    n = 1
    while True:
        tail = tr("gw_sub.tpl.copy", lang) if n == 1 else tr("gw_sub.tpl.copy_n", lang, n=n)
        name = names.fit(base, tail)
        if not names.duplicates(have, name):
            return name
        n += 1


def copy_builtin(st, bid, lang=None):
    """A saved copy of the built-in template ``bid`` — «<имя> (копия)», ``from_builtin = bid`` — appended -> the new raw
    item. No such built-in — 400 ``field``; ≤ ``MAX`` — 400 ``template_limit``."""
    b = builtin(bid, lang)
    if b is None:
        raise _refuse(tr("gw_sub.tpl.err.no_builtin", id=str(bid)[:40]), "field", {"field": "from_builtin"})
    _room(st)
    item = {"id": _new_id(st), "name": copy_name(st, b["name"], lang), "from_builtin": bid,
            "sections": copy.deepcopy(b["sections"])}
    _doc_w(st)["items"].append(item)
    return item
