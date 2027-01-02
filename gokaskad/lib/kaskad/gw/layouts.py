"""«Расстановка выходов» — layout templates of the exit groups (3.3.7.21, BRIEF-GROUP-LAYOUTS, owner 12.11: «человек
поставил предустановку и ничего не настраивал»; variant B — strict protocol priority).

A template is an ordered list of level rules. A rule: ``{"name", "family": v6|v4|any, "classes": [CLASSES…] (empty —
any protocol), "scope": all|first|each, "method": policy.METHODS, "skip": bool}``. An exit goes to the FIRST rule it
matches; ``skip`` — it is left out of the levels (it stays in the pool, unassigned: «Только IPv4»); exits matching
nothing go to a last level «Остальные» (made only when needed). Empty levels are never made; more than
``policy.MAX_TIERS`` levels — the tail is merged into the last one (``merged`` says how many).

``scope``: ``all`` — any exit; ``first`` — only the exits of the first exit node of the group; ``each`` — every exit
node a level of its own (in the node order of the group: the order its exits stand now, then nodes.json), exits of no
node do not match. The family of an exit is the address it connects to: an IPv6 literal — ``v6``; an IPv4 literal, a
name or unknown — not v6 (a name is told by no key which family it goes by: counted with IPv4).

A group remembers its template: ``group.layout = {"id", "custom": bool, "out": [eids]}`` | None (``out`` — the exits
the template left out of the levels: ``place_new`` never places them back while the layout is set). The built-in
templates are code (``BUILTIN``), the person's ones — ``exit_policy.layouts`` (≤ MAX_LAYOUTS, id ``l-xxxxxx``).

A template never leaves a group without exits while it holds some (REV-GROUP-LAYOUTS S1): when none of its levels
gets an exit and ``out`` is not empty, those exits stand on one level «Остальные» (best_rtt) and the layout says so
— ``fallback: true`` (the apply, a removal, a new exit); an exit for a level of the template comes — the template is
followed again (they go out). ``capped: true`` — new exits went into the last level at the limit of levels. Both
notes are stored only when true (``FLAGS``) and shown on the group.

Facts of an exit (``pool_facts``): {"fam": "v6"|"v4"|None, "cls": CLASSES | None, "node": nid | None} — from the rows
of the pool (``exits.pool``: kind, version, wg, proto, sec, host) and the record of its exit node (nodes.json). A row
of ``exits.pool_fallback`` (no parser) tells nothing: the parsed pool is read once instead (``Facts`` — lazily, only
when an exit is to be placed by a template).

Plain functions on dicts; ``pool_facts`` reads the pool files and nodes.json (never writes)."""

import copy
import re

from .. import names
from ..i18n import get_lang, tr

CLASSES = ("awg31", "awg20", "awg_old", "wg", "vless_tls", "vless_reality", "vless", "other")
VLESS_CLASSES = ("vless_tls", "vless_reality", "vless")
FAMILIES = ("v6", "v4", "any")
SCOPES = ("all", "first", "each")
METHODS = ("even", "best_rtt", "weights", "capacity")          # policy.METHODS (policy imports this module lazily)
RULE_KEYS = ("name", "family", "classes", "scope", "method", "skip")
MAX_LAYOUTS = 12
MAX_RULES = 10
LID = re.compile(r"^l-[0-9a-f]{6}$")
_NODE_EXIT = re.compile(r"^k-[0-9a-z]+-(awg3|awg2|awg1|vless)-v(4|6)$")
_NODE_CLS = {"awg3": "awg31", "awg2": "awg20", "awg1": "awg_old", "vless": "vless"}
RECOMMENDED = "v6-first"
CLEAN_INSTALL = "v6-first"                     # «main» of a clean install (BRIEF п. 6)
FLAGS = ("fallback", "capped")                 # the notes of ``group.layout`` (stored only when true)


def rule(family="any", classes=(), method="best_rtt", scope="all", skip=False, name=""):
    return {"name": name, "family": family, "classes": list(classes), "scope": scope, "method": method,
            "skip": bool(skip)}


# the built-in templates (BRIEF п. 2): id -> rules; names and descriptions — gw_layouts.name.<id> / .desc.<id>.
# Owner 13.11 («ранее P1 все ipv6 были, а P2 все ipv4 — было более лаконично»): «IPv6, затем IPv4» (the recommended
# one, «main» of a clean install) is two levels — every IPv6 exit, then every IPv4 one (a name instead of an address —
# with IPv4); its former six levels by protocol — «По протоколам» (``v6-proto``, after it); «Только IPv4» — one
# level. A group laid out by the former «IPv6, затем IPv4» follows ``v6-proto`` (``upgrade``)
BUILTIN = (
    ("v6-first", [rule("v6"), rule("v4")]),
    ("v6-proto", [rule("v6", ["awg31"]), rule("v6", ["awg20"]), rule("v6", ["vless"]),
                  rule("v4", ["awg31"]), rule("v4", ["awg20"]), rule("v4", ["vless"])]),
    ("v4-only", [rule("v6", skip=True), rule("v4")]),
    ("stealth", [rule("any", ["vless_tls"]), rule("any", ["vless_reality"]), rule("any", ["awg31"]),
                 rule("any", ["awg20"])]),
    ("speed", [rule("any")]),
    ("by-node", [rule("any", scope="each")]),
    ("even", [rule("v6", method="even"), rule("v4", method="even")]),
)
BUILTIN_IDS = tuple(i for i, _r in BUILTIN)
# a built-in whose rules changed -> the built-in that holds its former rules (``upgrade``); None — no built-in holds
# them: «Своя расстановка» (``without_template``). «Только IPv4» made three IPv4 levels by protocol until 13.11
# (REV-LAYOUT-2LEVELS F2: its new IPv4 exits went into «IPv4 · AWG 3.1» whatever their protocol)
LEGACY = {"v6-first": "v6-proto", "v4-only": None}


# ── templates ──────────────────────────────────────────────────────────────

def builtin(lid):
    for i, rules in BUILTIN:
        if i == lid:
            return {"id": i, "builtin": True, "rules": copy.deepcopy(rules)}
    return None


def builtins(lang=None):
    """The built-in templates for the panel, the CLI and MCP: [{id, name, desc, rules, recommended}]."""
    lang = get_lang(lang)
    return [{"id": i, "name": tr("gw_layouts.name." + i, lang), "desc": tr("gw_layouts.desc." + i, lang),
             "rules": copy.deepcopy(rules), "recommended": i == RECOMMENDED} for i, rules in BUILTIN]


def own(doc):
    """The person's templates of the policy (a list; a broken field — none)."""
    v = (doc or {}).get("layouts")
    return [x for x in v if isinstance(x, dict)] if isinstance(v, list) else []


def find(doc, lid):
    """The template ``lid`` — built-in or the person's — or None."""
    if not isinstance(lid, str):
        return None
    if LID.match(lid):
        return next((copy.deepcopy(x) for x in own(doc) if x.get("id") == lid), None)
    return builtin(lid)


def _made_names(lid):
    """The names (``name_key``, RU and EN) of the levels the built-in ``lid`` makes; «Остальные» — unless its rules
    take every exit (a rule of a family or of any, no protocol, every node, for each family)."""
    rules = builtin(lid)["rules"]
    fams = set(r.get("family") for r in rules if not r.get("classes") and r.get("scope", "all") == "all")
    out = set()
    for lang in ("ru", "en"):
        out.update(name_key(rule_name(r, lang)) for r in rules if not r.get("skip"))
        if "any" not in fams and not {"v6", "v4"} <= fams:
            out.add(name_key(tr("gw_layouts.rest", lang)))
    return out


def upgrade(grp):
    """A group laid out by a built-in before its rules changed (``LEGACY``: «IPv6, затем IPv4» made six levels by
    protocol until 3.3.7.21 of 13.11) follows the built-in that holds those rules now (``v6-proto``): its levels stay
    as they are, its new exits are placed as before and the card marked «Сейчас» is the one of its levels — an update
    moves nothing; the two levels — by «Применить» of «IPv6, затем IPv4». Told by its levels: more of them hold exits
    than the rules of now make, or one is named as only the former rules name a level (RU/EN, «Остальные»; a level
    renamed by the person — by their number only). A name a person can type decides nothing while a level of the
    group is named as only the rules of now name one (REV-LAYOUT-2LEVELS F1: level 2 of «IPv6», «IPv4» renamed
    «Остальные» brought the six levels back). «Только IPv4» of three levels by protocol (no built-in holds those
    rules) — «Своя расстановка», by the number of its levels only (F2). Read time (``policy.normalize``): stored by
    the next write. -> True if changed."""
    lay = (grp or {}).get("layout")
    lid = lay.get("id") if isinstance(lay, dict) else None
    if not isinstance(lid, str) or lid not in LEGACY or (grp or {}).get("role", "abroad") != "abroad":
        return False
    tiers = [t for t in grp.get("tiers") or [] if isinstance(t, dict)]
    live = [t for t in tiers if t.get("exits")]
    now = builtin(lid)["rules"]
    was = LEGACY[lid]
    if len(live) <= len([r for r in now if not r.get("skip")]):
        if was is None:
            return False
        only_now = _made_names(lid) - _made_names(was)
        if any(name_key(t.get("name")) in only_now for t in tiers):
            return False
        only_old = _made_names(was) - _made_names(lid)
        if not any(name_key(t.get("name")) in only_old for t in live):
            return False
    if was is None:
        grp["layout"] = without_template(lay)
    else:
        lay["id"] = was
    return True


def upgraded_from(grp, sent):
    """True when the stored group ``grp`` reads as it does because ``upgrade`` moved it off the layout ``sent`` — what
    a panel tab opened before the update still holds and sends back with any setting of the group (REV-LAYOUT-2LEVELS
    F3): the same group under the id it had, read now."""
    sid = sent.get("id") if isinstance(sent, dict) else None
    if not isinstance(sid, str) or sid not in LEGACY or not isinstance(grp, dict):
        return False
    probe = copy.deepcopy(grp)
    probe["layout"] = copy.deepcopy(sent)
    if not upgrade(probe):
        return False
    now = grp.get("layout")
    return (probe.get("layout") or {}).get("id") == (now.get("id") if isinstance(now, dict) else None)


def ref_of(lid):
    return {"id": lid, "custom": bool(LID.match(lid or "")), "out": []}


def note(lay, **flags):
    """The notes ``FLAGS`` of a layout set (true — kept, false — dropped). -> ``lay``."""
    for k, on in flags.items():
        if on:
            lay[k] = True
        else:
            lay.pop(k, None)
    return lay


def name_key(s):
    """A name as two names are compared: case and runs of spaces do not count."""
    return " ".join(str(s or "").split()).casefold()


def names_taken(doc, but=None):
    """The names a template of the person cannot take (``name_key``): the person's other templates (``but`` — its own
    id) and the built-ins in both languages — two cards of the same name could not be told apart."""
    out = set(name_key(x.get("name")) for x in own(doc) if x.get("id") != but)
    for lang in ("ru", "en"):
        out.update(name_key(tr("gw_layouts.name." + i, lang)) for i in BUILTIN_IDS)
    return out


def has_template(grp):
    """The group follows a template (``layout.id`` set); ``{"id": None, "out": [...]}`` — «Своя расстановка» with the
    exits a former template left out (``without_template``)."""
    lay = (grp or {}).get("layout")
    return isinstance(lay, dict) and isinstance(lay.get("id"), str)


def without_template(lay):
    """«Своя расстановка» after a template (a manual edit of the levels, the template deleted, a level chosen by hand):
    None, or — when the template left exits out of the levels — ``{"id": None, "custom": False, "out": [...]}``: they
    stay out (the person chose a template without them, e.g. «Только IPv4» — no IPv6 exit comes back on its own); an
    exit moved into a group by hand or the next template («Применить») takes them."""
    out = [e for e in (lay.get("out") or []) if isinstance(e, str)] if isinstance(lay, dict) else []
    return {"id": None, "custom": False, "out": out} if out else None


def of_group(doc, grp):
    """The template a group follows, or None (none set, a Russian group, or the template gone)."""
    lay = (grp or {}).get("layout")
    if not isinstance(lay, dict) or (grp or {}).get("role", "abroad") != "abroad":
        return None
    return find(doc, lay.get("id"))


def out_ids(doc):
    """The ids every group's template left out of its levels (never placed back by ``place_new``)."""
    out = set()
    for g in (doc or {}).get("groups") or []:
        lay = g.get("layout") if isinstance(g, dict) else None
        if isinstance(lay, dict) and isinstance(lay.get("out"), list):
            out.update(e for e in lay["out"] if isinstance(e, str))
    return out


def forget_out(doc, ids):
    """``ids`` out of every ``layout.out`` (a key deleted, an exit moved into a group by hand). -> True if changed."""
    ids = set(ids or ())
    hit = False
    for g in (doc or {}).get("groups") or []:
        lay = g.get("layout") if isinstance(g, dict) else None
        if isinstance(lay, dict) and isinstance(lay.get("out"), list) and ids & set(lay["out"]):
            lay["out"] = [e for e in lay["out"] if e not in ids]
            hit = True
    return hit


# ── facts of the exits ─────────────────────────────────────────────────────

def classify(row):
    """The class of an exit by its row of the pool; None — not known (a row of ``pool_fallback``)."""
    if not isinstance(row, dict):
        return None
    if row.get("problem_code") == "problem.no_parser":
        return None
    kind = row.get("kind")
    if kind == "awg":
        if row.get("wg"):
            return "wg"
        v = str(row.get("version") or "")
        if v.startswith("3"):
            return "awg31"
        if v == "2.0":
            return "awg20"
        if v in ("1.5", "1.0"):
            return "awg_old"
        return None
    if kind in ("xray", "vless"):
        proto = row.get("proto") or ("vless" if kind == "vless" else "")
        if proto == "vless":
            return {"tls": "vless_tls", "reality": "vless_reality"}.get(row.get("sec"), "vless")
        return "other"
    if kind == "bad":
        return "other"
    return None


def family_of(row):
    """``v6`` | ``v4`` | None (a name, no address, or a row of ``pool_fallback``)."""
    if not isinstance(row, dict) or row.get("problem_code") == "problem.no_parser":
        return None
    from . import exits
    fam = exits.addr_family(exits.addr_of(row))
    return fam if fam in ("v6", "v4") else None


def _fallback(row):
    return isinstance(row, dict) and row.get("problem_code") == "problem.no_parser"


def node_info():
    """({eid: {"node", "cls", "fam"}}, [node ids in the order of nodes.json], {nid: shown name}) of the exit nodes;
    no file or a broken one — empty."""
    try:
        from .nodes import store
        if not store.exists():
            return {}, [], {}
        doc = store.load()
    except Exception:                                   # noqa: BLE001 — the node is only a fact for the template
        return {}, [], {}
    own_, order, labels = {}, [], {}
    for n in doc.get("nodes") or []:
        nid = n.get("id")
        order.append(nid)
        try:
            name, _tags = store.label_of(n)
        except Exception:                               # noqa: BLE001
            name = None
        labels[nid] = name or str(n.get("host") or nid)
        for e in n.get("exits") or []:
            if not isinstance(e, dict) or not isinstance(e.get("id"), str) or not e["id"]:
                continue
            m = _NODE_EXIT.match(str(e.get("name") or ""))
            rec = {"node": nid, "cls": _NODE_CLS[m.group(1)] if m else None,
                   "fam": ("v6" if m.group(2) == "6" else "v4") if m else
                   ({6: "v6", 4: "v4"}.get(e.get("family")))}
            own_.setdefault(e["id"], rec)
    return own_, order, labels


def pool_facts(rows=None):
    """{"exits": {eid: {"fam", "cls", "node"}}, "nodes": [nid], "labels": {nid: name}} of the pool. ``rows`` — rows
    of ``exits.pool`` (the collector has them); None or rows of ``pool_fallback`` — the parsed pool is read here (no
    runner: a parser that cannot be loaded leaves the facts of the rows)."""
    if not isinstance(rows, (list, tuple)) or any(not isinstance(r, dict) for r in rows):
        rows = None                                     # ids only (``rev.pool_ids``, a list of ids): nothing told
    else:
        rows = [r for r in rows if r.get("id")]
    if rows is None or any(_fallback(r) for r in rows):
        try:
            from . import exits
            parsed = exits.pool(None, exits.load_parser(None), roles=exits.ROLES)
        except Exception:                               # noqa: BLE001 — the facts of the rows then
            parsed = []
        by = dict((r["id"], r) for r in parsed if isinstance(r, dict) and r.get("id"))
        if rows is None:
            rows = list(by.values())
        else:
            rows = [by.get(r["id"], r) if _fallback(r) else r for r in rows]
    nodes, order, labels = node_info()
    out = {}
    for r in rows:
        n = nodes.get(r["id"]) or {}
        out[r["id"]] = {"fam": family_of(r) or n.get("fam"), "cls": classify(r) or n.get("cls"), "node": n.get("node")}
    for eid, n in nodes.items():
        out.setdefault(eid, {"fam": n.get("fam"), "cls": n.get("cls"), "node": n.get("node")})
    return {"exits": out, "nodes": order, "labels": labels}


class Facts(object):
    """The facts of the pool read once, on the first need (``place_new`` reads them only when an exit goes to a group
    with a template). ``data`` — given facts (tests, the collector) or None."""

    def __init__(self, rows=None, data=None):
        self._rows = rows
        self._data = data

    def data(self):
        if self._data is None:
            self._data = pool_facts(self._rows)
        return self._data

    def of(self, eid):
        return self.data()["exits"].get(eid) or {}


def as_facts(facts, rows=None):
    if isinstance(facts, Facts):
        return facts
    if isinstance(facts, dict):
        return Facts(data=facts)
    return Facts(rows=rows)


# ── matching ───────────────────────────────────────────────────────────────

def matches(r, f, first):
    fam = f.get("fam")
    want = r.get("family", "any")
    if want == "v6" and fam != "v6":
        return False
    if want == "v4" and fam == "v6":
        return False
    cls = r.get("classes") or []
    if cls:
        c = f.get("cls") or "other"
        if c not in cls and not ("vless" in cls and c in VLESS_CLASSES):
            return False
    sc = r.get("scope", "all")
    node = f.get("node")
    if sc == "first" and (node is None or node != first):
        return False
    if sc == "each" and node is None:
        return False
    return True


def key_of(rules, f, first, rank):
    """(rule index, node rank) of the level the exit goes to; (len(rules), 0) — «Остальные»; None — left out."""
    for i, r in enumerate(rules):
        if matches(r, f, first):
            if r.get("skip"):
                return None
            return (i, rank.get(f.get("node"), len(rank)) if r.get("scope") == "each" else 0)
    return (len(rules), 0)


def node_order(grp, F, extra=()):
    """The node order of the group: as their exits stand in its tiers now, then nodes.json, then the new exits."""
    from . import policy as P
    out = []
    for eid in P.exits_of(grp):
        n = F.of(eid).get("node")
        if n and n not in out:
            out.append(n)
    for n in F.data().get("nodes") or []:
        if n not in out:
            out.append(n)
    for eid in extra:
        n = F.of(eid).get("node")
        if n and n not in out:
            out.append(n)
    return out


def _first(order, ids, F):
    have = set(F.of(e).get("node") for e in ids)
    return next((n for n in order if n in have), None)


def _ctx(grp, F, ids):
    order = node_order(grp, F, ids)
    return _first(order, ids, F), dict((n, i) for i, n in enumerate(order))


# ── names of the levels ────────────────────────────────────────────────────

def _cls_word(c, lang):
    return tr("gw_layouts.cls." + c, lang)


def rule_name(r, lang=None):
    """The shown name of a rule: its own, or «IPv6 · AWG 3.1» of its filter (any — «Все выходы»)."""
    lang = get_lang(lang)
    nm = str(r.get("name") or "").strip()
    if nm:
        return nm
    parts = []
    if r.get("family") in ("v6", "v4"):
        parts.append(tr("gw_layouts.fam." + r["family"], lang))
    cls = [c for c in r.get("classes") or [] if c in CLASSES]
    if cls and set(cls) != set(CLASSES):
        words = [_cls_word(c, lang) for c in cls]
        s = ", ".join(words)
        if len(" · ".join(parts + [s])) > names.MAX:
            s = "%s +%d" % (words[0], len(words) - 1)
        parts.append(s)
    return " · ".join(parts) if parts else tr("gw_layouts.all", lang)


def _fit(s):
    try:
        return names.check(s, "level")
    except Exception:                                   # noqa: BLE001 — a name that does not pass: the default one
        return ""


def level_name(rules, key, F, order, lang=None):
    lang = get_lang(lang)
    i, rk = key
    if i >= len(rules):
        return tr("gw_layouts.rest", lang)
    r = rules[i]
    if r.get("scope") == "each":
        nid = order[rk] if 0 <= rk < len(order) else None
        node = str((F.data().get("labels") or {}).get(nid) or nid or "")
        own_name = str(r.get("name") or "").strip()
        both = "%s · %s" % (own_name, node) if own_name else node
        return _fit(both) or _fit(node)
    return _fit(rule_name(r, lang))


def _method(rules, key):
    i = key[0]
    m = rules[i].get("method") if i < len(rules) else "best_rtt"
    return m if m in METHODS else "best_rtt"


# ── placing ────────────────────────────────────────────────────────────────

def _v6_first(ids, F):
    return [e for e in ids if F.of(e).get("fam") == "v6"] + [e for e in ids if F.of(e).get("fam") != "v6"]


def _fresh_id(taken):
    n = 1
    while "t%d" % n in taken:
        n += 1
    taken.add("t%d" % n)
    return "t%d" % n


def arrange(grp, tpl, ids, facts, lang=None):
    """The levels of ``tpl`` over the exits ``ids`` of the group (a dry computation; ``apply`` writes it).
    -> {"tiers": [tier], "out": [ids], "merged": n, "keys": [key per tier]} — the tiers reuse the id, tolerances and
    weights (with «weights») of the old tier that held most of their exits."""
    from . import policy as P
    F = as_facts(facts)
    rules = tpl["rules"]
    first, rank = _ctx(grp, F, ids)
    order = sorted(rank, key=lambda n: rank[n])
    buckets, out = {}, []
    for eid in ids:
        k = key_of(rules, F.of(eid), first, rank)
        if k is None:
            out.append(eid)
        else:
            buckets.setdefault(k, []).append(eid)
    keys = sorted(buckets)
    levels = [[k] for k in keys]
    merged = 0
    if len(levels) > P.MAX_TIERS:
        tail = levels[P.MAX_TIERS - 1:]
        merged = len(tail)
        levels = levels[:P.MAX_TIERS - 1] + [[k for lv in tail for k in lv]]
    old = [t for t in grp.get("tiers") or [] if isinstance(t, dict)]
    taken = set(t.get("id") for t in old)
    used = set()
    tiers = []
    for lv in levels:
        ex = _v6_first([e for k in lv for e in buckets[k]], F)
        best, hit = None, 0
        for t in old:
            n = len(set(ex) & set(t.get("exits") or []))
            if n > hit and t.get("id") not in used:
                best, hit = t, n
        tid = best.get("id") if best is not None else _fresh_id(taken)
        used.add(tid)
        name = level_name(rules, lv[0], F, order, lang) if len(lv) == 1 else tr("gw_layouts.rest", get_lang(lang))
        t = P.default_tier(tid, ex)
        t["name"] = name
        t["method"] = _method(rules, lv[0])
        if best is not None:
            for k in ("tolerance_ms", "tolerance_pct"):
                if k in best:
                    t[k] = best[k]
        if t["method"] == "weights":
            w = {}
            for o in old:
                for e, v in (o.get("weights") or {}).items() if isinstance(o.get("weights"), dict) else []:
                    if e in ex:
                        w[e] = v
            t["weights"] = w
        tiers.append(t)
    fallback = False
    if not tiers:
        keep = old[0].get("id") if old and isinstance(old[0].get("id"), str) else "t1"
        tiers = [P.default_tier(keep)]
        if out:
            # S1: no level got an exit — the ones the template leaves out stand on «Остальные»: the group never goes
            # without exits while it has some (fail «блок» — no internet, «напрямую» — past the exits, both unasked)
            _rest_level(tiers[0], _v6_first(out, F), lang)
            out, fallback = [], True
    return {"tiers": tiers, "out": out, "merged": merged, "keys": [lv for lv in levels], "fallback": fallback}


def _rest_level(t, exits, lang=None):
    """``t`` made the level «Остальные» (best_rtt) holding ``exits`` (S1: what the template leaves out)."""
    t["exits"] = list(exits)
    t["name"] = tr("gw_layouts.rest", get_lang(lang))
    t["method"] = "best_rtt"
    t["weights"] = {}
    return t


def apply(doc, grp, lid, facts, lang=None):
    """Lay the exits of ``grp`` out by the template ``lid`` (in place): its exits and the ones its template left out
    before. The behaviour preset, checks, fail rule, ``per_connection`` stay; ``new_exits_tier`` — «last» when its tier
    is gone. -> the result of ``arrange`` + {"ids", "tpl"}; None — no such template."""
    from . import policy as P
    tpl = find(doc, lid)
    if tpl is None:
        return None
    lay = grp.get("layout") if isinstance(grp.get("layout"), dict) else {}
    ids = P.exits_of(grp)
    ids += [e for e in lay.get("out") or [] if isinstance(e, str) and e not in ids and P.group_of(doc, e) is None]
    res = arrange(grp, tpl, ids, facts, lang)
    grp["tiers"] = res["tiers"]
    grp["layout"] = note({"id": lid, "custom": bool(LID.match(lid)), "out": list(res["out"])},
                         fallback=res["fallback"], capped=bool(res["merged"]))
    _fix_new_tier(grp)
    res.update(ids=ids, tpl=tpl)
    return res


def _fix_new_tier(grp):
    nt = grp.get("new_exits_tier") or "last"
    if nt not in ("last", "first") and nt not in [t.get("id") for t in grp.get("tiers") or [] if isinstance(t, dict)]:
        grp["new_exits_tier"] = "last"


def _insert(t, eid, F):
    """``eid`` into the tier ``t`` — an IPv6 one after the IPv6 ones there, else at the end."""
    ex = t.setdefault("exits", [])
    if F.of(eid).get("fam") == "v6":
        n = 0
        while n < len(ex) and F.of(ex[n]).get("fam") == "v6":
            n += 1
        ex.insert(n, eid)
    else:
        ex.append(eid)
    return t


def place_one(doc, grp, eid, facts, lang=None):
    """A new exit of a group with a template (``place_new``, a move, a group deleted): into the level its rule gives —
    the tier that holds that level, else a new tier at its place among the levels (empty tiers dropped; at
    MAX_TIERS — the last one, ``capped`` noted). S1: the template leaves it out while the group has no exit on a level
    (or stands on «Остальные» of the left-out ones, ``fallback``) — it goes there too, the group never stays without
    exits; an exit for a level comes to a group on ``fallback`` — the template is followed again (``_relay``).
    -> the tier, "out" (the template leaves it out: ``layout.out``), or None (no template)."""
    from . import policy as P
    tpl = of_group(doc, grp)
    if tpl is None:
        return None
    F = as_facts(facts)
    rules = tpl["rules"]
    ids = P.exits_of(grp)
    first, rank = _ctx(grp, F, ids + [eid])
    k = key_of(rules, F.of(eid), first, rank)
    lay = grp["layout"]
    if k is not None and lay.get("fallback"):
        return _relay(grp, tpl, ids + [eid], eid, F, lang)
    if k is None:
        if not ids or lay.get("fallback"):
            return _fallback_in(grp, eid, F, lang)
        if not isinstance(lay.get("out"), list):
            lay["out"] = []
        if eid not in lay["out"]:
            lay["out"].append(eid)
        return "out"
    tiers = [t for t in grp.get("tiers") or [] if isinstance(t, dict)]
    where = {}
    for t in tiers:
        for e in t.get("exits") or []:
            ke = key_of(rules, F.of(e), first, rank)
            if ke is not None:
                where.setdefault(ke, t)
    t = where.get(k)
    if t is None:
        tiers = [x for x in tiers if x.get("exits")]
        if len(tiers) >= P.MAX_TIERS:
            t = tiers[-1]
            note(lay, capped=True)                  # the brief: «merge the tail into the last level and say so»
        else:
            order = sorted(rank, key=lambda n: rank[n])
            taken = set(x.get("id") for x in grp.get("tiers") or [] if isinstance(x, dict))
            t = P.default_tier(_fresh_id(taken))
            t["name"] = level_name(rules, k, F, order, lang)
            t["method"] = _method(rules, k)
            at = len(tiers)
            for i, x in enumerate(tiers):
                ks = [key_of(rules, F.of(e), first, rank) for e in x.get("exits") or []]
                ks = [y for y in ks if y is not None]
                if ks and min(ks) > k:
                    at = i
                    break
            tiers.insert(at, t)
        grp["tiers"] = tiers
        _fix_new_tier(grp)
    return _insert(t, eid, F)


def _fallback_in(grp, eid, F, lang=None):
    """S1: ``eid`` (the template leaves it out) onto «Остальные» of the left-out ones — the group has no exit on a
    level of its template. -> the tier."""
    from . import policy as P
    tiers = [t for t in grp.get("tiers") or [] if isinstance(t, dict)]
    t = next((x for x in tiers if x.get("exits")), None)
    if t is None:
        t = _rest_level(tiers[0] if tiers else P.default_tier("t1"), [], lang)
        grp["tiers"] = [t]
    note(grp["layout"], fallback=True)
    _fix_new_tier(grp)
    return _insert(t, eid, F)


def _relay(grp, tpl, ids, eid, F, lang=None):
    """S1: the group stood on «Остальные» of the exits its template leaves out (``fallback``); ``eid`` has a level of
    the template — the template is followed again: the levels laid out anew over ``ids`` (the left-out ones go out of
    them). -> the tier of ``eid``."""
    lay = grp["layout"]
    res = arrange(grp, tpl, ids, F, lang)
    grp["tiers"] = res["tiers"]
    lay["out"] = [e for e in lay.get("out") or [] if isinstance(e, str) and e not in ids] + list(res["out"])
    note(lay, fallback=res["fallback"], capped=bool(lay.get("capped") or res["merged"]))
    _fix_new_tier(grp)
    return next((t for t in grp["tiers"] if eid in (t.get("exits") or [])), "out")


def collapse(grp, lang=None):
    """The empty tiers of a group with a template out (its exits left): at least one tier stays. S1 (``rescue``): no
    exit left on a level while ``layout.out`` holds some — they come back onto one. -> True if changed."""
    changed = False
    if has_template(grp):
        tiers = [t for t in grp.get("tiers") or [] if isinstance(t, dict)]
        keep = [t for t in tiers if t.get("exits")]
        if len(keep) != len(tiers):
            grp["tiers"] = keep or tiers[:1]
            changed = True
    if rescue(grp, lang):
        changed = True
    if changed:
        _fix_new_tier(grp)
    return changed


def rescue(grp, lang=None):
    """S1 (REV-GROUP-LAYOUTS): a group whose levels hold no exit while ``layout.out`` holds some never stays so (its
    devices would lose the internet with «блок», or go past the exits with «напрямую», nobody asked): a group with a
    template — the left-out exits onto one level «Остальные» (best_rtt), ``fallback`` noted; «Своя расстановка» (no
    template, ``{id: None, out}``) — they go where its new exits go (``new_exits_tier``), nothing stays out. A group on
    ``fallback`` with no exit at all — the note goes. -> True if changed."""
    from . import policy as P
    lay = (grp or {}).get("layout")
    if not isinstance(lay, dict) or P.exits_of(grp):
        return False
    out = [e for e in lay.get("out") or [] if isinstance(e, str)]
    if not out:
        return lay.pop("fallback", None) is not None
    if has_template(grp):
        tiers = [t for t in grp.get("tiers") or [] if isinstance(t, dict)][:1] or [P.default_tier("t1")]
        grp["tiers"] = [_rest_level(tiers[0], out, lang)]
        lay["out"] = []
        note(lay, fallback=True)
    else:
        for e in out:
            P.new_tier(grp).setdefault("exits", []).append(e)
        grp["layout"] = None
    _fix_new_tier(grp)
    return True


def replace(doc, ids, facts, lang=None):
    """REV-GROUP-LAYOUTS N3: the exits ``ids`` placed while their exit node was not known yet (the record of the node
    named the exit only after the pool had it) — placed again by the template of their group now that it is: «По
    нодам» or a rule of the first node put them into «Остальные» for good otherwise (``place_one`` places an exit
    once). An exit whose node changes nothing of its level stays as it is. -> True if changed."""
    from . import policy as P
    F = as_facts(facts)
    hit = False
    for eid in ids or ():
        grp, ti = P.tier_of(doc, eid)
        tpl = of_group(doc, grp) if grp is not None else None
        if tpl is None or not has_template(grp):
            continue
        f = F.of(eid)
        first, rank = _ctx(grp, F, P.exits_of(grp))
        if f.get("node") is None or key_of(tpl["rules"], f, first, rank) == \
                key_of(tpl["rules"], dict(f, node=None), first, rank):
            continue
        was = copy.deepcopy((grp.get("tiers"), grp.get("layout")))
        cur = grp["tiers"][ti]
        cur["exits"] = [e for e in cur.get("exits") or [] if e != eid]
        if isinstance(cur.get("weights"), dict):
            cur["weights"].pop(eid, None)
        if place_one(doc, grp, eid, F, lang) is cur:
            grp["tiers"], grp["layout"] = was        # it stands where its rule puts it: nothing moves
            continue
        collapse(grp, lang)
        hit = True
    return hit


def shape(grp):
    """What «a manual edit of the levels» changes: the tiers in order, each its id and set of exits (the order inside
    a level, names, methods and weights are no edit of the arrangement)."""
    return [(t.get("id"), sorted(e for e in t.get("exits") or [] if isinstance(e, str)))
            for t in (grp or {}).get("tiers") or [] if isinstance(t, dict)]


def has_v6_rule(tpl):
    return any(r.get("family") == "v6" and not r.get("skip") for r in (tpl or {}).get("rules") or [])


# ── validation of the person's templates ───────────────────────────────────

def validate(out, doc):
    """Errors of ``exit_policy.layouts`` and of ``layout`` of every group into ``out`` (policy._Out)."""
    from . import policy as P
    v = doc.get("layouts", [])
    if v is None:
        v = []
    if not isinstance(v, list):
        out.err("ep.err.type", "layouts")
        v = []
    if len(v) > MAX_LAYOUTS:
        out.err("ep.err.layouts_many", "layouts", max=MAX_LAYOUTS)
    seen = set()
    for i, x in enumerate(v):
        f = "layouts[%d]" % i
        if not isinstance(x, dict):
            out.err("ep.err.type", f)
            continue
        lid = x.get("id")
        if not isinstance(lid, str) or not LID.match(lid):
            out.err("ep.err.layout_id", f + ".id", value=repr(lid))
        elif lid in seen:
            out.err("ep.err.layout_twice", f + ".id", id=lid)
        seen.add(lid)
        P._check_name(out, x.get("name"), f + ".name", "name")
        validate_rules(out, x.get("rules"), f + ".rules")
    ids = set(BUILTIN_IDS) | seen
    for gi, g in enumerate(doc.get("groups") or []):
        if not isinstance(g, dict) or g.get("layout") is None:
            continue
        f = "groups[%d].layout" % gi
        lay = g["layout"]
        if not isinstance(lay, dict) or not (lay.get("id") is None or isinstance(lay.get("id"), str)):
            out.err("ep.err.layout", f, value=repr(lay))
            continue
        if g.get("role", "abroad") != "abroad":
            out.err("ep.err.layout_ru", f)
            continue
        lid = lay.get("id")
        if lid is None:                             # «Своя расстановка» keeping what a former template left out
            if lay.get("custom"):
                out.err("ep.err.layout", f, value=repr(lay)[:80])
        elif lid not in ids or bool(lay.get("custom")) != bool(LID.match(lid)):
            out.err("ep.err.layout", f, value=repr(lid))
        o = lay.get("out", [])
        if not isinstance(o, list) or any(not isinstance(e, str) or not P._EID.match(e) for e in o):
            out.err("ep.err.layout", f + ".out", value=repr(o)[:80])
        for k in FLAGS:
            if k in lay and not isinstance(lay[k], bool):
                out.err("ep.err.layout", "%s.%s" % (f, k), value=repr(lay[k])[:40])


def validate_rules(out, rules, f):
    if not isinstance(rules, list) or not rules:
        out.err("ep.err.layout_rules", f, max=MAX_RULES)
        return
    if len(rules) > MAX_RULES:
        out.err("ep.err.layout_rules", f, max=MAX_RULES)
    from . import policy as P
    for i, r in enumerate(rules[:MAX_RULES]):
        rf = "%s[%d]" % (f, i)
        if not isinstance(r, dict) or any(k not in RULE_KEYS for k in r):
            out.err("ep.err.layout_rule", rf)
            continue
        if r.get("name") not in ("", None):
            P._check_name(out, r.get("name"), rf + ".name", "level")
        cls = r.get("classes", [])
        if r.get("family", "any") not in FAMILIES or r.get("scope", "all") not in SCOPES or \
                r.get("method", "best_rtt") not in METHODS or not isinstance(r.get("skip", False), bool) or \
                not isinstance(cls, list) or any(c not in CLASSES for c in cls) or len(set(cls)) != len(cls):
            out.err("ep.err.layout_rule", rf)


def _rule_name(v):
    """The name of a rule as stored: clean as every name (``names.check``: NFC, runs of spaces, no control
    characters; validate refused a bad one), none — ""."""
    s = str(v or "").strip()
    if not s:
        return ""
    try:
        return names.check(s, "level")
    except Exception:                                   # noqa: BLE001 — refused by validate before; never stored raw
        return ""


def norm_rules(rules):
    """The rules as stored: every key, the default where none (validate refused the wrong ones)."""
    return [{"name": _rule_name(r.get("name")), "family": r.get("family", "any"),
             "classes": [c for c in CLASSES if c in (r.get("classes") or [])], "scope": r.get("scope", "all"),
             "method": r.get("method", "best_rtt"), "skip": bool(r.get("skip", False))} for r in rules]
