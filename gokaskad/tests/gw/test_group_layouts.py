"""3.3.7.21 «Расстановка выходов» (BRIEF-GROUP-LAYOUTS-2026-11-12): the layout templates of the exit groups —
placement by the built-ins (first match, empty levels absent, the 10-tier cap, ``sec`` classes), the automatic placing
of new exits by the template of their group, empty levels collapsing, a manual edit clearing the template, the apply
keeping the behaviour, the person's templates (CRUD, validation, delete while in use, limit), the migration (an old
state keeps its tiers and has no template) and the clean install («main» follows «IPv6, затем IPv4»)."""

import copy
import unittest

from kaskad.gw import layouts as L, policy as P, policy_ops as pops
from kaskad.errors import KaskadError
from tests.helpers import RootCase


def eid(n):
    return "e-%010x" % n


# a pool of 2 nodes × (awg3, awg2, vless) × (v4, v6) + a WireGuard key + an old AWG + a VLESS TLS key of no node
FACTS = {}
ROWS = []
_n = 0
for node in ("n1", "n2"):
    for cls in ("awg31", "awg20", "vless_reality"):
        for fam in ("v4", "v6"):
            _n += 1
            FACTS[eid(_n)] = {"fam": fam, "cls": cls, "node": node}
WG, OLD, TLS = eid(101), eid(102), eid(103)
FACTS[WG] = {"fam": "v4", "cls": "wg", "node": None}
FACTS[OLD] = {"fam": "v4", "cls": "awg_old", "node": None}
FACTS[TLS] = {"fam": "v4", "cls": "vless_tls", "node": None}
ALL = sorted(FACTS)
DATA = {"exits": FACTS, "nodes": ["n1", "n2"], "labels": {"n1": "Хельсинки", "n2": "Стокгольм"}}


def ids(**want):
    return [e for e in ALL if all(FACTS[e].get(k) == v for k, v in want.items())]


def group(exits=ALL, gid="main", layout=None):
    g = P.default_group(gid, "abroad", "standard", name="" if gid == "main" else "Другая", exits=list(exits))
    g["layout"] = layout
    return g


def doc_with(*groups, layouts=None):
    d = P.default_doc("standard")
    d["groups"] = list(groups)
    d["layouts"] = layouts or []
    return d


def arranged(lid, exits=ALL, data=DATA):
    d = doc_with(group(exits))
    g = d["groups"][0]
    res = L.apply(d, g, lid, copy.deepcopy(data), "ru")
    return d, g, res


def levels(g):
    return [(t["name"], sorted(t["exits"]), t["method"]) for t in g["tiers"]]


class BuiltinTest(unittest.TestCase):
    """Table tests of the built-ins on the pool of the brief."""

    def test_v6_first_two_levels(self):
        """Owner 13.11 («ранее P1 все ipv6 были, а P2 все ipv4»): every IPv6 exit, then every IPv4 one — WireGuard,
        an old AWG, a key with a name instead of an address and a row no parser tells go with IPv4, no «Остальные»."""
        data = copy.deepcopy(DATA)
        named, blind = eid(104), eid(105)
        data["exits"][named] = {"fam": None, "cls": "awg31", "node": None}
        data["exits"][blind] = {"fam": None, "cls": None, "node": None}
        _d, g, res = arranged("v6-first", ALL + [named, blind], data)
        self.assertEqual(levels(g), [("IPv6", ids(fam="v6"), "best_rtt"),
                                     ("IPv4", sorted(ids(fam="v4") + [named, blind]), "best_rtt")])
        self.assertEqual(res["out"], [])
        self.assertEqual(g["layout"], {"id": "v6-first", "custom": False, "out": []})
        # no IPv6 exit: the level «IPv4» only
        _d, g, _res = arranged("v6-first", ids(fam="v4"))
        self.assertEqual(levels(g), [("IPv4", ids(fam="v4"), "best_rtt")])
        self.assertEqual(L.builtins("ru")[0]["id"], "v6-first")
        self.assertTrue(L.builtins("ru")[0]["recommended"])

    def test_table_of_builtins(self):
        """Every built-in on the pool of the brief: the names of its levels and how many exits each holds (a new
        built-in fails here until it is put into the table)."""
        want = {
            "v6-first": [("IPv6", 6), ("IPv4", 9)],
            "v6-proto": [("IPv6 · AWG 3.1", 2), ("IPv6 · AWG 2.0", 2), ("IPv6 · VLESS", 2), ("IPv4 · AWG 3.1", 2),
                         ("IPv4 · AWG 2.0", 2), ("IPv4 · VLESS", 3), ("Остальные", 2)],
            "v4-only": [("IPv4", 9)],
            "stealth": [("VLESS TLS", 1), ("VLESS Reality", 4), ("AWG 3.1", 4), ("AWG 2.0", 4), ("Остальные", 2)],
            "speed": [("Все выходы", 15)],
            "by-node": [("Хельсинки", 6), ("Стокгольм", 6), ("Остальные", 3)],
            "even": [("IPv6", 6), ("IPv4", 9)]}
        self.assertEqual(sorted(want), sorted(L.BUILTIN_IDS))
        self.assertEqual(L.BUILTIN_IDS[:3], ("v6-first", "v6-proto", "v4-only"))      # the simple one, then by protocol
        self.assertEqual([x["id"] for x in L.builtins("en") if x["recommended"]], ["v6-first"])
        for lid, lv in want.items():
            _d, g, _res = arranged(lid)
            self.assertEqual([(t["name"], len(t["exits"])) for t in g["tiers"]], lv, lid)

    def test_v6_proto(self):
        """The former six levels of «IPv6, затем IPv4» — «По протоколам» (not the recommended one)."""
        _d, g, res = arranged("v6-proto")
        self.assertEqual(levels(g), [
            ("IPv6 · AWG 3.1", ids(cls="awg31", fam="v6"), "best_rtt"),
            ("IPv6 · AWG 2.0", ids(cls="awg20", fam="v6"), "best_rtt"),
            ("IPv6 · VLESS", ids(cls="vless_reality", fam="v6"), "best_rtt"),
            ("IPv4 · AWG 3.1", ids(cls="awg31", fam="v4"), "best_rtt"),
            ("IPv4 · AWG 2.0", ids(cls="awg20", fam="v4"), "best_rtt"),
            ("IPv4 · VLESS", sorted(ids(cls="vless_reality", fam="v4") + [TLS]), "best_rtt"),
            ("Остальные", sorted([WG, OLD]), "best_rtt")])
        self.assertEqual(res["out"], [])
        self.assertEqual(g["layout"], {"id": "v6-proto", "custom": False, "out": []})
        self.assertFalse(L.builtins("ru")[1]["recommended"])

    def test_v4_only_leaves_v6_out(self):
        _d, g, res = arranged("v4-only")
        self.assertEqual(levels(g), [("IPv4", ids(fam="v4"), "best_rtt")])                  # one level (owner 13.11)
        self.assertEqual(sorted(res["out"]), ids(fam="v6"))
        self.assertEqual(sorted(g["layout"]["out"]), ids(fam="v6"))
        self.assertFalse(set(P.exits_of(g)) & set(ids(fam="v6")))

    def test_stealth_tls_before_reality_v6_first_inside(self):
        _d, g, _res = arranged("stealth")
        self.assertEqual([x[0] for x in levels(g)], ["VLESS TLS", "VLESS Reality", "AWG 3.1", "AWG 2.0", "Остальные"])
        self.assertEqual(g["tiers"][0]["exits"], [TLS])
        awg3 = g["tiers"][2]["exits"]
        self.assertEqual([FACTS[e]["fam"] for e in awg3], ["v6", "v6", "v4", "v4"])     # v6 before v4 inside

    def test_speed_one_level(self):
        _d, g, _res = arranged("speed")
        self.assertEqual(levels(g), [("Все выходы", ALL, "best_rtt")])

    def test_by_node_in_node_order_rest_last(self):
        _d, g, _res = arranged("by-node")
        self.assertEqual(levels(g), [("Хельсинки", ids(node="n1"), "best_rtt"), ("Стокгольм", ids(node="n2"), "best_rtt"),
                                     ("Остальные", sorted([WG, OLD, TLS]), "best_rtt")])
        # the node order of the group: the order its exits stand now (n2 first — n2 is the main one)
        d = doc_with(group(ids(node="n2") + ids(node="n1")))
        L.apply(d, d["groups"][0], "by-node", copy.deepcopy(DATA), "ru")
        self.assertEqual([t["name"] for t in d["groups"][0]["tiers"]], ["Стокгольм", "Хельсинки"])

    def test_even_two_levels(self):
        _d, g, _res = arranged("even")
        self.assertEqual(levels(g), [("IPv6", ids(fam="v6"), "even"), ("IPv4", sorted(ids(fam="v4")), "even")])

    def test_empty_levels_absent_and_no_v6(self):
        v4 = ids(fam="v4")
        _d, g, _res = arranged("v6-proto", v4)
        self.assertEqual([x[0] for x in levels(g)], ["IPv4 · AWG 3.1", "IPv4 · AWG 2.0", "IPv4 · VLESS", "Остальные"])
        self.assertTrue(L.has_v6_rule(L.find({}, "v6-first")))
        self.assertTrue(L.has_v6_rule(L.find({}, "v6-proto")))
        # «VLESS, если есть»: no VLESS — no level
        _d, g, _res = arranged("v6-proto", ids(cls="awg31"))
        self.assertEqual([x[0] for x in levels(g)], ["IPv6 · AWG 3.1", "IPv4 · AWG 3.1"])

    def test_first_match(self):
        rules = [L.rule("any", ["vless"]), L.rule("v6"), L.rule("any", ["awg31"])]
        d = doc_with(group(), layouts=[{"id": "l-00000a", "name": "Мой", "rules": rules}])
        g = d["groups"][0]
        L.apply(d, g, "l-00000a", copy.deepcopy(DATA), "ru")
        # VLESS of any family to the first rule; v6 AWG to the second (never the third); v4 AWG 3.1 to the third
        self.assertEqual(sorted(g["tiers"][0]["exits"]), sorted(ids(cls="vless_reality") + [TLS]))
        self.assertEqual(sorted(g["tiers"][1]["exits"]), sorted(ids(cls="awg31", fam="v6") + ids(cls="awg20", fam="v6")))
        self.assertEqual(sorted(g["tiers"][2]["exits"]), ids(cls="awg31", fam="v4"))
        self.assertEqual(g["layout"], {"id": "l-00000a", "custom": True, "out": []})

    def test_tier_cap_merges_the_tail(self):
        facts = dict((eid(200 + i), {"fam": "v4", "cls": "awg31", "node": "m%02d" % i}) for i in range(12))
        data = {"exits": facts, "nodes": ["m%02d" % i for i in range(12)], "labels": {}}
        d, g, res = arranged("by-node", sorted(facts), data)
        self.assertEqual(len(g["tiers"]), P.MAX_TIERS)
        self.assertEqual(res["merged"], 3)
        self.assertEqual(len(g["tiers"][-1]["exits"]), 3)
        self.assertEqual(g["tiers"][-1]["name"], "Остальные")
        self.assertEqual(P.validate(d)[0], [])

    def test_sec_classes(self):
        row = {"id": eid(1), "kind": "xray", "proto": "vless", "host": "[2001:db8::1]:443"}
        self.assertEqual(L.classify(dict(row, sec="tls")), "vless_tls")
        self.assertEqual(L.classify(dict(row, sec="reality")), "vless_reality")
        self.assertEqual(L.classify(dict(row, sec="none")), "vless")
        self.assertEqual(L.classify(row), "vless")                          # unknown — class vless
        self.assertEqual(L.classify({"kind": "xray", "proto": "hy2"}), "other")
        self.assertEqual(L.classify({"kind": "awg", "version": "3.1"}), "awg31")
        self.assertEqual(L.classify({"kind": "awg", "version": "1.5"}), "awg_old")
        self.assertEqual(L.classify({"kind": "awg", "version": "1.0", "wg": True}), "wg")
        self.assertIsNone(L.classify({"kind": "awg", "problem_code": "problem.no_parser"}))
        self.assertEqual(L.family_of(row), "v6")
        self.assertIsNone(L.family_of(dict(row, host="exit.example.com:443")))   # a name — not v6
        # rule «vless» takes every VLESS, «vless_tls» only TLS
        self.assertTrue(L.matches(L.rule("any", ["vless"]), {"cls": "vless_tls"}, None))
        self.assertFalse(L.matches(L.rule("any", ["vless_tls"]), {"cls": "vless_reality"}, None))
        self.assertFalse(L.matches(L.rule("v6"), {"fam": None}, None))
        self.assertTrue(L.matches(L.rule("v4"), {"fam": None}, None))

    def test_weights_kept_where_the_level_weighs(self):
        rules = [L.rule("any", ["awg31"], method="weights")]
        g = group(ids(cls="awg31"))
        g["tiers"][0]["method"] = "weights"
        g["tiers"][0]["weights"] = {ids(cls="awg31")[0]: 7}
        d = doc_with(g, layouts=[{"id": "l-00000b", "name": "Веса", "rules": rules}])
        L.apply(d, g, "l-00000b", copy.deepcopy(DATA), "ru")
        self.assertEqual(g["tiers"][0]["weights"], {ids(cls="awg31")[0]: 7})
        self.assertEqual(g["tiers"][0]["id"], "t1")                         # the tier that held them keeps its id


class AutoPlaceTest(unittest.TestCase):
    def test_new_node_exits_land_by_v6_first(self):
        """A clean install: the node of the wizard, then a second one — two levels, IPv6 then IPv4; an old AWG of no
        node goes with IPv4 (no «Остальные»); one exit at a time gives the same as the apply of all of them."""
        d = doc_with(group([], layout=L.ref_of("v6-first")))
        P.place_new(d, [{"id": e, "role": "abroad"} for e in ids(node="n1", fam="v4")], None, copy.deepcopy(DATA))
        P.place_new(d, [{"id": e, "role": "abroad"} for e in ids(node="n1", fam="v6")], None, copy.deepcopy(DATA))
        g = d["groups"][0]
        self.assertEqual([(t["name"], len(t["exits"])) for t in g["tiers"]], [("IPv6", 3), ("IPv4", 3)])
        P.place_new(d, [{"id": e, "role": "abroad"} for e in ids(node="n2") + [OLD]], None, copy.deepcopy(DATA))
        self.assertEqual([(t["name"], len(t["exits"])) for t in g["tiers"]], [("IPv6", 6), ("IPv4", 7)])
        _d2, g2, _r = arranged("v6-first", ids(node="n1") + ids(node="n2") + [OLD])
        self.assertEqual(levels(g), levels(g2))
        self.assertEqual(P.validate(d)[0], [])

    def test_new_node_exits_land_by_the_template(self):
        d = doc_with(group([], layout=L.ref_of("v6-proto")))
        pool = [{"id": e, "role": "abroad", "kind": "awg"} for e in ids(node="n1")]
        placed = P.place_new(d, pool, None, copy.deepcopy(DATA))
        self.assertEqual(len(placed), 6)
        g = d["groups"][0]
        self.assertEqual([t["name"] for t in g["tiers"]], ["IPv6 · AWG 3.1", "IPv6 · AWG 2.0", "IPv6 · VLESS",
                                                           "IPv4 · AWG 3.1", "IPv4 · AWG 2.0", "IPv4 · VLESS"])
        # the second node: into the same levels, nothing else moves
        before = copy.deepcopy(g["tiers"])
        P.place_new(d, pool + [{"id": e, "role": "abroad"} for e in ids(node="n2")], None, copy.deepcopy(DATA))
        self.assertEqual([t["id"] for t in g["tiers"]], [t["id"] for t in before])
        for t, b in zip(g["tiers"], before):
            self.assertEqual(t["exits"][:len(b["exits"])], b["exits"])
            self.assertEqual(len(t["exits"]), 2)
        # an old AWG of no node: a level «Остальные» at the end, made now
        P.place_new(d, [{"id": OLD, "role": "abroad"}], None, copy.deepcopy(DATA))
        self.assertEqual(g["tiers"][-1]["name"], "Остальные")
        # one placed exit at a time gives the same as the apply of all of them
        d2, g2, _r = arranged("v6-proto", ids(node="n1") + ids(node="n2") + [OLD])
        self.assertEqual(levels(g), levels(g2))
        self.assertEqual(P.validate(d)[0], [])

    def test_new_level_goes_to_its_place(self):
        d = doc_with(group([], layout=L.ref_of("v6-proto")))
        P.place_new(d, [{"id": e} for e in ids(fam="v4", node="n1")], None, copy.deepcopy(DATA))
        P.place_new(d, [{"id": e} for e in ids(fam="v6", cls="awg20", node="n1")], None, copy.deepcopy(DATA))
        self.assertEqual([t["name"] for t in d["groups"][0]["tiers"]],
                         ["IPv6 · AWG 2.0", "IPv4 · AWG 3.1", "IPv4 · AWG 2.0", "IPv4 · VLESS"])
        # «IPv6, затем IPv4»: the IPv6 level made before the IPv4 one
        d = doc_with(group([], layout=L.ref_of("v6-first")))
        P.place_new(d, [{"id": e} for e in ids(fam="v4", node="n1")], None, copy.deepcopy(DATA))
        P.place_new(d, [{"id": e} for e in ids(fam="v6", cls="awg20", node="n1")], None, copy.deepcopy(DATA))
        self.assertEqual([t["name"] for t in d["groups"][0]["tiers"]], ["IPv6", "IPv4"])

    def test_template_left_out_is_never_placed_back(self):
        d = doc_with(group([], layout=L.ref_of("v4-only")))
        pool = [{"id": e, "role": "abroad"} for e in ids(node="n1")]
        placed = P.place_new(d, pool, None, copy.deepcopy(DATA))
        self.assertEqual(sorted(e for e, _g, t in placed if t is None), ids(node="n1", fam="v6"))
        self.assertEqual(P.place_new(d, pool, None, copy.deepcopy(DATA)), [])          # placed: nothing more
        self.assertEqual(sorted(d["groups"][0]["layout"]["out"]), ids(node="n1", fam="v6"))

    def test_left_out_stays_out_after_the_template_goes(self):
        """«Только IPv4», then the levels edited by hand (or the template deleted, or a level chosen by hand): the
        IPv6 exits it left out stay out — «Своя расстановка» keeps ``out`` (``layout`` {id: None}), the collector does
        not put them into a level; the next template takes them; an exit moved by hand leaves ``out``."""
        d, g, res = arranged("v4-only")
        v6 = ids(fam="v6")
        self.assertEqual(sorted(res["out"]), v6)
        prev = copy.deepcopy(d)
        g["tiers"].append(dict(P.default_tier("t9"), exits=[g["tiers"][0]["exits"].pop()]))   # a manual edit
        pops._keep_layouts(prev, d)
        self.assertEqual((g["layout"]["id"], sorted(g["layout"]["out"])), (None, v6))
        self.assertFalse(L.has_template(g))
        self.assertIsNone(L.of_group(d, g))
        self.assertEqual(P.validate(d)[0], [])
        pool = [{"id": e, "role": "abroad"} for e in ALL]
        self.assertEqual(P.place_new(d, pool, None, copy.deepcopy(DATA)), [])       # nothing placed back
        self.assertFalse(L.collapse(dict(g, tiers=g["tiers"] + [P.default_tier("t99")])))   # own levels stay
        # the template deleted: the same
        d2, g2, _r = arranged("v4-only")
        g2["layout"] = L.without_template(g2["layout"])
        self.assertEqual(sorted(g2["layout"]["out"]), v6)
        self.assertIsNone(L.without_template(L.ref_of("speed")))                    # nothing left out — plain None
        # the next template takes them
        L.apply(d, g, "speed", copy.deepcopy(DATA), "ru")
        self.assertEqual(sorted(P.exits_of(g)), ALL)
        self.assertEqual(g["layout"], {"id": "speed", "custom": False, "out": []})
        # {id: None} with a «custom» flag or a bad id — refused
        g["layout"] = {"id": None, "custom": True, "out": v6}
        self.assertIn("ep.err.layout", [e["code"] for e in P.validate(d)[0]])
        g["layout"] = {"out": v6}                                                 # no «id» at all: as {id: None}
        self.assertEqual(P.validate(d)[0], [])

    def test_no_template_as_before(self):
        d = doc_with(group([]))
        P.place_new(d, [{"id": e} for e in ids(node="n1")], None, copy.deepcopy(DATA))
        self.assertEqual(len(d["groups"][0]["tiers"]), 1)
        self.assertEqual(d["groups"][0]["tiers"][0]["exits"], ids(node="n1"))

    def test_removal_collapses_empty_levels(self):
        d, g, _r = arranged("v6-proto")
        g["layout"]["out"] = [eid(150)]
        known = [e for e in ALL if e not in (WG, OLD) and e not in ids(cls="awg20", fam="v6")]
        gone = P.prune_gone(d, known)
        self.assertEqual(sorted(e for e, _g in gone), sorted([WG, OLD, eid(150)] + ids(cls="awg20", fam="v6")))
        self.assertEqual([t["name"] for t in g["tiers"]], ["IPv6 · AWG 3.1", "IPv6 · VLESS", "IPv4 · AWG 3.1",
                                                           "IPv4 · AWG 2.0", "IPv4 · VLESS"])
        self.assertEqual(g["layout"]["out"], [])
        # a group without a template keeps its empty tier (as before)
        d2 = doc_with(group([WG]))
        P.prune_gone(d2, [])
        self.assertEqual(len(d2["groups"][0]["tiers"]), 1)

    def test_russian_group_never_by_template(self):
        ru = P.default_group("g-0a0b0c", "ru", "ru_home", name="Дом")
        ru["layout"] = L.ref_of("speed")
        d = doc_with(group([]), ru)
        errs = P.validate(d)[0]
        self.assertIn("ep.err.layout_ru", [e["code"] for e in errs])


class FallbackTest(unittest.TestCase):
    """REV-GROUP-LAYOUTS S1: a template never leaves a group without exits while ``layout.out`` holds some — neither
    when it is applied nor later, with nobody at the panel (a removal, a new exit, a move): the left-out exits stand on
    «Остальные» (best_rtt) and ``layout.fallback`` says so; an exit for a level of the template comes — the template
    is followed again."""

    V6 = [eid(301), eid(302)]
    V4 = eid(303)
    DATA = {"exits": {eid(301): {"fam": "v6", "cls": "awg31", "node": "n1"},
                      eid(302): {"fam": "v6", "cls": "vless_reality", "node": "n1"},
                      eid(303): {"fam": "v4", "cls": "awg31", "node": "n1"}},
            "nodes": ["n1"], "labels": {"n1": "Хельсинки"}}

    def data(self):
        return copy.deepcopy(self.DATA)

    def test_v4_only_on_a_v6_only_group(self):
        d = doc_with(group(self.V6))
        g = d["groups"][0]
        g["fail"] = "direct"
        res = L.apply(d, g, "v4-only", self.data(), "ru")
        self.assertEqual(levels(g), [("Остальные", sorted(self.V6), "best_rtt")])
        self.assertEqual((res["out"], res["fallback"]), ([], True))
        self.assertEqual(g["layout"], {"id": "v4-only", "custom": False, "out": [], "fallback": True})
        self.assertEqual(P.validate(d)[0], [])
        # an exit for a level of the template comes: followed again — the IPv6 ones out, the note gone
        P.place_new(d, [{"id": self.V4, "role": "abroad"}], None, self.data())
        self.assertEqual(levels(g), [("IPv4", [self.V4], "best_rtt")])
        self.assertEqual(g["layout"], {"id": "v4-only", "custom": False, "out": self.V6})

    def test_the_last_level_exit_goes_with_nobody_at_the_panel(self):
        """The probe of the review (edge2.py): «Только IPv4» on a mixed group, then the only IPv4 exit leaves the pool
        (its node deleted) — the IPv6 one stands on a level, not «out» of an empty group."""
        d = doc_with(group(self.V6[:1] + [self.V4]))
        g = d["groups"][0]
        L.apply(d, g, "v4-only", self.data(), "ru")
        self.assertEqual((levels(g), g["layout"]["out"]), ([("IPv4", [self.V4], "best_rtt")], self.V6[:1]))
        gone = P.prune_gone(d, self.V6[:1])
        self.assertEqual(gone, [(self.V4, "main")])
        self.assertEqual([(t["id"], t["exits"]) for t in g["tiers"]], [("t1", self.V6[:1])])
        self.assertEqual(g["tiers"][0]["name"], "Остальные")
        self.assertEqual(g["layout"], {"id": "v4-only", "custom": False, "out": [], "fallback": True})
        # that one goes too: no exit at all — the note goes as well
        P.prune_gone(d, [])
        self.assertEqual((P.exits_of(g), g["layout"]), ([], {"id": "v4-only", "custom": False, "out": []}))

    def test_a_new_left_out_exit_of_an_empty_group(self):
        """A group of «Только IPv4» with no exit gets an IPv6 one (a node installed): it stands on «Остальные» —
        «out» would leave the group without exits; the next IPv6 one joins it; an IPv4 one — the template again."""
        d = doc_with(group([], layout=L.ref_of("v4-only")))
        g = d["groups"][0]
        placed = P.place_new(d, [{"id": self.V6[0], "role": "abroad"}], None, self.data())
        self.assertEqual(placed, [(self.V6[0], "main", "t1")])
        self.assertEqual((levels(g), g["layout"]["fallback"]), ([("Остальные", self.V6[:1], "best_rtt")], True))
        P.place_new(d, [{"id": self.V6[1], "role": "abroad"}], None, self.data())
        self.assertEqual(levels(g), [("Остальные", sorted(self.V6), "best_rtt")])
        P.place_new(d, [{"id": self.V4, "role": "abroad"}], None, self.data())
        self.assertEqual((levels(g), sorted(g["layout"]["out"])), ([("IPv4", [self.V4], "best_rtt")], self.V6))
        self.assertNotIn("fallback", g["layout"])

    def test_a_move_by_hand_never_empties_the_group(self):
        """``exit_move`` takes the last exit on a level out of a group with a template (``collapse`` of the source):
        the left-out ones come onto «Остальные»; «Своя расстановка» keeping left-out exits — they go by
        ``new_exits_tier``, nothing stays out."""
        d = doc_with(group(self.V6[:1] + [self.V4]))
        g = d["groups"][0]
        L.apply(d, g, "v4-only", self.data(), "ru")
        g["tiers"][0]["exits"] = []                                         # the IPv4 exit moved to another group
        self.assertTrue(L.collapse(g))
        self.assertEqual((P.exits_of(g), g["layout"]["fallback"]), (self.V6[:1], True))
        d2 = doc_with(group(self.V6[:1] + [self.V4]))
        g2 = d2["groups"][0]
        L.apply(d2, g2, "v4-only", self.data(), "ru")
        g2["layout"] = L.without_template(g2["layout"])
        g2["tiers"][0]["exits"] = []
        self.assertTrue(L.collapse(g2))
        self.assertEqual((P.exits_of(g2), g2["layout"]), (self.V6[:1], None))

    def test_saved_and_validated(self):
        d = doc_with(group(self.V6))
        L.apply(d, d["groups"][0], "v4-only", self.data(), "ru")
        st = {"gen": 2, "gateway": {"exit_policy": copy.deepcopy(d)}}
        P.save(st, d)
        self.assertIs(st["gateway"]["exit_policy"]["groups"][0]["layout"]["fallback"], True)
        d["groups"][0]["layout"]["fallback"] = "yes"
        self.assertIn("ep.err.layout", [e["code"] for e in P.validate(d)[0]])


class CapNoteTest(unittest.TestCase):
    """The nit of the review: at the 10-level cap the automatic placing adds to the last level — and says so
    (``layout.capped``, a line on the group); the apply notes its own merge; an apply without one clears it."""

    def test_capped(self):
        facts = dict((eid(400 + i), {"fam": "v4", "cls": "awg31", "node": "m%02d" % i}) for i in range(11))
        data = {"exits": facts, "nodes": ["m%02d" % i for i in range(11)], "labels": {}}
        d, g, res = arranged("by-node", sorted(facts)[:10], data)
        self.assertEqual((len(g["tiers"]), res["merged"]), (10, 0))
        self.assertNotIn("capped", g["layout"])
        t = L.place_one(d, g, sorted(facts)[10], copy.deepcopy(data))
        self.assertIs(t, g["tiers"][-1])
        self.assertIs(g["layout"]["capped"], True)
        L.apply(d, g, "speed", copy.deepcopy(data), "ru")
        self.assertNotIn("capped", g["layout"])
        _d, g2, _r = arranged("by-node", sorted(facts), data)
        self.assertIs(g2["layout"]["capped"], True)


class ReplaceTest(unittest.TestCase):
    """REV-GROUP-LAYOUTS N3: an exit placed while its node was not known yet («По нодам» — «Остальные») is placed
    again when the record of the node names it; one whose node changes nothing stays."""

    def test_by_node(self):
        n1, n2 = ids(node="n1", cls="awg31"), ids(node="n2", cls="awg31")
        d, g, _r = arranged("by-node", n1 + n2[:1])
        new = n2[1]
        blind = copy.deepcopy(DATA)
        blind["exits"][new] = dict(FACTS[new], node=None)                  # the record of n2 does not name it yet
        P.place_new(d, [{"id": new, "role": "abroad"}], None, blind)
        self.assertEqual([t["name"] for t in g["tiers"]], ["Хельсинки", "Стокгольм", "Остальные"])
        self.assertEqual(g["tiers"][-1]["exits"], [new])
        before = copy.deepcopy(g["tiers"][:2])
        self.assertTrue(L.replace(d, [new], copy.deepcopy(DATA)))
        self.assertEqual([t["name"] for t in g["tiers"]], ["Хельсинки", "Стокгольм"])
        self.assertEqual(sorted(g["tiers"][1]["exits"]), sorted(n2))
        self.assertEqual([t["id"] for t in g["tiers"]], [t["id"] for t in before])
        # again: it stands where its rule puts it — nothing moves
        snap = copy.deepcopy(g)
        self.assertFalse(L.replace(d, [new], copy.deepcopy(DATA)))
        self.assertEqual(g, snap)
        # «IPv6, затем IPv4»: the node changes no level — nothing moves
        d2, g2, _r = arranged("v6-first", n1)
        self.assertFalse(L.replace(d2, n1[:1], copy.deepcopy(DATA)))


class ReplaceFlowTest(RootCase):
    """N3 through ``nodes.flow.add_exits``: the preview of the pool tells no coming id (``HOOKS.coming`` — []), the
    exit goes into the pool and is placed by «По нодам» before the record of its node names it — after the record
    does, it stands on the level of its node, not in «Остальные»."""

    def test_coming_unknown(self):
        from unittest import mock
        from kaskad import state
        from kaskad.gw.nodes import flow
        n1 = ids(node="n1", cls="awg31")
        new = ids(node="n2", cls="awg31")[0]
        rows = [{"id": e, "role": "abroad", "kind": "awg", "version": "3.1", "host": "198.51.100.%d:51820" % i}
                for i, e in enumerate(n1 + [new], 10)]
        nodes = {"n1": [{"id": e, "name": "x"} for e in n1], "n2": []}

        def node_info():
            own_ = dict((x["id"], {"node": nid, "cls": "awg31", "fam": "v4"}) for nid, xs in nodes.items() for x in xs
                        if x.get("id"))
            return own_, ["n1", "n2"], {"n1": "Хельсинки", "n2": "Стокгольм"}
        d, _g, _r = arranged("by-node", n1, {"exits": dict((e, FACTS[e]) for e in n1), "nodes": ["n1", "n2"],
                                             "labels": DATA["labels"]})
        st = state.load()
        st["gateway"] = {"exit_policy": d}
        state.save(st)

        class Hooks(flow.Hooks):
            def coming(self, text):
                return []

            def exit_add(self, text, group):
                with state.transaction() as s:                         # the pool's after_pool: placed at once
                    doc = P.normalize(P.stored(s))
                    P.place_new(doc, rows, None)
                    s["gateway"]["exit_policy"] = doc
                return {"ok": True, "added": [{"id": new, "name": "x"}]}

        def update_node(nid, exits=None, **kw):
            nodes[nid] = [dict(e) for e in exits or []]
        res = {"products": [{"exits": [{"name": "k-0a-awg3-v4", "key": "[Interface]", "family": 4, "kind": "awg"}]}]}
        with mock.patch.object(flow, "HOOKS", Hooks()), mock.patch.object(L, "node_info", node_info), \
                mock.patch.object(pops, "pool_rows", lambda: rows), \
                mock.patch.object(flow.store, "update_node", update_node), \
                mock.patch.object(flow.store, "update_task", lambda *a, **k: None):
            out = flow.add_exits(res, {"iid": "0a", "nid": "n2", "group": "main"})
        self.assertEqual([e["id"] for e in out], [new])
        g = P.group(P.stored(state.load()), "main")
        self.assertEqual([(t["name"], sorted(t["exits"])) for t in g["tiers"]],
                         [("Хельсинки", n1), ("Стокгольм", [new])])


class ValidateTest(unittest.TestCase):
    def codes(self, d):
        return [e["code"] for e in P.validate(d)[0]]

    def test_rules(self):
        ok = {"id": "l-0000aa", "name": "Мой", "rules": [L.rule("v6", ["awg31", "vless"], scope="first")]}
        self.assertEqual(self.codes(doc_with(group(), layouts=[ok])), [])
        for bad in ({"family": "v5"}, {"classes": ["awg9"]}, {"scope": "some"}, {"method": "fast"}, {"skip": "yes"},
                    {"classes": ["awg31", "awg31"]}, {"extra": 1}):
            r = dict(L.rule(), **bad)
            self.assertEqual(self.codes(doc_with(group(), layouts=[dict(ok, rules=[r])])), ["ep.err.layout_rule"], bad)
        self.assertEqual(self.codes(doc_with(group(), layouts=[dict(ok, rules=[])])), ["ep.err.layout_rules"])
        self.assertEqual(self.codes(doc_with(group(), layouts=[dict(ok, rules=[L.rule()] * 11)])), ["ep.err.layout_rules"])
        self.assertEqual(self.codes(doc_with(group(), layouts=[dict(ok, name="")])), ["ep.err.name"])
        self.assertEqual(self.codes(doc_with(group(), layouts=[dict(ok, name="a\u0007b")])), ["ep.err.name"])
        self.assertEqual(self.codes(doc_with(group(), layouts=[dict(ok, id="x-1")])), ["ep.err.layout_id"])
        self.assertEqual(self.codes(doc_with(group(), layouts=[ok, ok])), ["ep.err.layout_twice"])
        many = [dict(ok, id="l-%06x" % i) for i in range(13)]
        self.assertIn("ep.err.layouts_many", self.codes(doc_with(group(), layouts=many)))

    def test_group_layout_refs(self):
        self.assertEqual(self.codes(doc_with(group(layout=L.ref_of("stealth")))), [])
        self.assertEqual(self.codes(doc_with(group(layout={"id": "nope", "custom": False, "out": []}))),
                         ["ep.err.layout"])
        self.assertEqual(self.codes(doc_with(group(layout=L.ref_of("l-0000aa")))), ["ep.err.layout"])
        self.assertEqual(self.codes(doc_with(group(layout=dict(L.ref_of("speed"), out=["x"])))), ["ep.err.layout"])


class MigrationTest(RootCase):
    """An old state (3.3.7.19/20: no ``layout``, no ``layouts``) loads with ``layout`` None and its tiers as they were;
    a clean install — «main» follows «IPv6, затем IPv4»."""

    OLD = {"version": 1, "hint_seen": True, "new_exits_group": "main", "tg_proxy_group": "main",
           "groups": [{"id": "main", "name": "", "role": "abroad", "preset": "standard",
                       "tiers": [{"id": "t1", "name": "", "exits": [eid(1), eid(2)], "method": "even"},
                                 {"id": "t3", "name": "Запас", "exits": [eid(3)], "method": "best_rtt"}],
                       "new_exits_tier": "last"}]}

    def test_old_state_keeps_its_tiers(self):
        st = {"gen": 1, "gateway": {"exit_policy": copy.deepcopy(self.OLD)}}
        d = P.load(st, [{"id": e, "role": "abroad", "kind": "awg"} for e in (eid(1), eid(2), eid(3), eid(4))])
        g = d["groups"][0]
        self.assertIsNone(g["layout"])
        self.assertEqual(d["layouts"], [])
        self.assertEqual([(t["id"], t["exits"]) for t in g["tiers"]],
                         [("t1", [eid(1), eid(2)]), ("t3", [eid(3), eid(4)])])     # a new one — by new_exits_tier
        self.assertEqual(P.validate(d)[0], [])
        P.save(st, d)
        self.assertIsNone(st["gateway"]["exit_policy"]["groups"][0]["layout"])
        self.assertFalse(P.ensure_initial(st))                                    # a policy there — untouched

    def test_clean_install_main_follows_v6_first(self):
        st = {"gen": 2, "gateway": {}}
        self.assertTrue(P.ensure_initial(st))
        g = st["gateway"]["exit_policy"]["groups"][0]
        self.assertEqual(g["layout"], {"id": "v6-first", "custom": False, "out": []})
        self.assertEqual(P.validate(st["gateway"]["exit_policy"])[0], [])
        # the node of the wizard: two levels, IPv6 then IPv4 (owner 13.11), the read keeps «IPv6, затем IPv4»
        d = P.load(st)
        P.place_new(d, [{"id": e, "role": "abroad"} for e in ids(node="n1")], None, copy.deepcopy(DATA))
        self.assertEqual([(t["name"], len(t["exits"])) for t in d["groups"][0]["tiers"]], [("IPv6", 3), ("IPv4", 3)])
        P.save(st, d)
        self.assertEqual(P.load(st)["groups"][0]["layout"]["id"], "v6-first")
        upd = {"gen": 1, "gateway": {}}
        P.ensure_initial(upd)
        self.assertIsNone(upd["gateway"]["exit_policy"]["groups"][0]["layout"])


class UpgradeTest(unittest.TestCase):
    """Owner 13.11: «IPv6, затем IPv4» became two levels. A group laid out by it before (six levels by protocol —
    the owner's «main» after the wizard: four levels of one node) is not laid out again on an update: it follows
    «По протоколам» (the same rules under their new id) — its levels stay, its new exits go as before, the card
    «Сейчас» is the one of its levels; the two levels — by «Применить» of «IPv6, затем IPv4»."""

    OWNER = [("t1", "IPv6 · AWG 2.0", ids(node="n1", cls="awg20", fam="v6")),
             ("t2", "IPv6 · VLESS", ids(node="n1", cls="vless_reality", fam="v6")),
             ("t3", "IPv4 · AWG 2.0", ids(node="n1", cls="awg20", fam="v4")),
             ("t4", "IPv4 · VLESS", ids(node="n1", cls="vless_reality", fam="v4"))]

    def old(self, tiers, lid="v6-first"):
        g = group([])
        g["tiers"] = [dict(P.default_tier(tid), name=nm, exits=list(ex)) for tid, nm, ex in tiers]
        g["layout"] = L.ref_of(lid)
        return {"gen": 2, "gateway": {"exit_policy": doc_with(g)}}

    def shape(self, g):
        return [(t["id"], t["name"], t["exits"]) for t in g["tiers"]]

    def test_former_six_levels_follow_v6_proto(self):
        st = self.old(self.OWNER)
        d = P.load(st)
        g = d["groups"][0]
        self.assertEqual(g["layout"], {"id": "v6-proto", "custom": False, "out": []})
        self.assertEqual(self.shape(g), [(t, n, e) for t, n, e in self.OWNER])        # nothing moves
        self.assertEqual(P.validate(d)[0], [])
        # its new exits go by the rules they went by: an IPv6 AWG 3.1 gets its own level in front
        P.place_new(d, [{"id": e, "role": "abroad"} for e in ids(node="n1", cls="awg31")], None, copy.deepcopy(DATA))
        self.assertEqual([t["name"] for t in g["tiers"]], ["IPv6 · AWG 3.1", "IPv6 · AWG 2.0", "IPv6 · VLESS",
                                                           "IPv4 · AWG 3.1", "IPv4 · AWG 2.0", "IPv4 · VLESS"])
        P.save(st, d)
        self.assertEqual(st["gateway"]["exit_policy"]["groups"][0]["layout"]["id"], "v6-proto")
        # «Применить» of «IPv6, затем IPv4»: the two levels
        L.apply(d, g, "v6-first", copy.deepcopy(DATA), "ru")
        self.assertEqual([(t["name"], len(t["exits"])) for t in g["tiers"]], [("IPv6", 3), ("IPv4", 3)])
        self.assertEqual(P.normalize(d)["groups"][0]["layout"]["id"], "v6-first")         # and it stays so

    def test_told_by_the_levels(self):
        v6, v4 = ids(node="n1", fam="v6"), ids(node="n1", fam="v4")
        cases = [
            # (levels, id after the read)
            ([("t1", "IPv4 · VLESS", v4[2:]), ("t2", "Остальные", [OLD])], "v6-proto"),    # names of the former rules
            ([("t1", "Others", [OLD])], "v6-proto"),                                     # EN, one level
            ([("t1", "А", v6[:1]), ("t2", "Б", v6[1:2]), ("t3", "В", v4[:1])], "v6-proto"),   # renamed, three levels
            ([("t1", "IPv6", v6), ("t2", "IPv4", v4)], "v6-first"),                      # the two levels of now
            ([("t1", "Основной", v6), ("t2", "Запас", v4)], "v6-first"),                 # renamed, two levels
            ([("t1", "", [])], "v6-first"),                                              # a clean install, no exit
            ([("t1", "IPv6 · AWG 2.0", [])], "v6-first"),                                # its levels hold no exit
        ]
        for tiers, want in cases:
            self.assertEqual(P.load(self.old(tiers))["groups"][0]["layout"]["id"], want, tiers)
        # a broken «id» (a list) — never raises on a read (validate refuses it)
        st = self.old(self.OWNER)
        st["gateway"]["exit_policy"]["groups"][0]["layout"]["id"] = ["v6-first"]
        self.assertEqual(P.load(st)["groups"][0]["layout"]["id"], ["v6-first"])
        # another template, no template, «Своя расстановка» — never touched
        for lay in (L.ref_of("v6-proto"), L.ref_of("stealth"), None, {"id": None, "custom": False, "out": [OLD]}):
            st = self.old(self.OWNER)
            st["gateway"]["exit_policy"]["groups"][0]["layout"] = copy.deepcopy(lay)
            self.assertEqual(P.load(st)["groups"][0]["layout"], lay)

    def test_the_form_and_the_collector_see_the_same(self):
        """``set_policy`` starts from ``load`` (v6-proto) and sends it back: kept, no 400; the collector's placing
        (``normalize`` of the stored one) — the rules of v6-proto too."""
        st = self.old(self.OWNER)
        prev = P.load(st)
        doc = copy.deepcopy(prev)
        doc["groups"][0]["tiers"][0]["method"] = "even"
        pops._keep_layouts(prev, doc)
        self.assertEqual(doc["groups"][0]["layout"]["id"], "v6-proto")
        raw = P.normalize(P.stored(st))
        self.assertEqual(raw["groups"][0]["layout"]["id"], "v6-proto")
        self.assertEqual(P.stored(st)["groups"][0]["layout"]["id"], "v6-first")         # a read writes nothing

    def test_a_renamed_level_decides_nothing(self):
        """REV-LAYOUT-2LEVELS F1: level 2 of a clean-install «IPv6, затем IPv4» renamed by the person into a name of
        the former rules — the group still follows v6-first (the level «IPv6» says the rules of now), and its new
        exits go into the two levels, not into levels by protocol."""
        for new in ("Остальные", "Others", "IPv4 · VLESS", "остальные  ", "IPv6 · AWG 3.1"):
            d, g, _r = arranged("v6-first", ids(node="n1"))
            self.assertEqual([t["name"] for t in g["tiers"]], ["IPv6", "IPv4"])
            g["tiers"][-1]["name"] = new
            d2 = P.load({"gen": 2, "gateway": {"exit_policy": d}})
            self.assertEqual(d2["groups"][0]["layout"]["id"], "v6-first", new)
            P.place_new(d2, [{"id": e, "role": "abroad"} for e in ids(node="n2")], None, copy.deepcopy(DATA))
            self.assertEqual([(t["name"], len(t["exits"])) for t in d2["groups"][0]["tiers"]], [("IPv6", 6), (new, 6)])
        # the level named as now — in either language, empty or not, any case: the names decide nothing
        for tiers in ([("t1", "ipv6 ", []), ("t2", "Остальные", [OLD])], [("t1", "Остальные", [OLD]), ("t2", "IPv4", [])]):
            self.assertEqual(P.load(self.old(tiers))["groups"][0]["layout"]["id"], "v6-first", tiers)

    def test_former_v4_only_is_own_layout(self):
        """REV-LAYOUT-2LEVELS F2: «Только IPv4» made three IPv4 levels by protocol before 13.11 — such a group reads as
        «Своя расстановка» (no built-in holds those rules; the IPv6 exits it left out stay out); its new exits no longer
        go into «IPv4 · AWG 3.1» by the one rule of now. One live level (the rules of now) — kept."""
        v4, v6 = ids(node="n1", fam="v4"), ids(node="n1", fam="v6")
        old3 = [("t%d" % (i + 1), nm, [e]) for i, (nm, e) in enumerate(zip(["IPv4 · AWG 3.1", "IPv4 · AWG 2.0", "IPv4 · VLESS"], v4))]
        st = self.old(old3, "v4-only")
        st["gateway"]["exit_policy"]["groups"][0]["layout"]["out"] = list(v6)
        d = P.load(st)
        g = d["groups"][0]
        self.assertEqual(g["layout"], {"id": None, "custom": False, "out": v6})
        self.assertEqual(self.shape(g), [(t, n, e) for t, n, e in old3])                # nothing moves
        self.assertFalse(L.upgrade(g))                                                   # once
        P.place_new(d, [{"id": e, "role": "abroad"} for e in ids(node="n2", fam="v4")], None, copy.deepcopy(DATA))
        self.assertEqual(g["tiers"][0]["exits"], v4[:1])                                 # not into «IPv4 · AWG 3.1»
        # no IPv6 exit was left out — «Своя расстановка» with nothing out (None)
        self.assertIsNone(P.load(self.old(old3, "v4-only"))["groups"][0]["layout"])
        # the one level of now (any name), a level of no exit beside it — v4-only stays
        for tiers in ([("t1", "IPv4", v4)], [("t1", "IPv4 · AWG 3.1", v4)], [("t1", "IPv4", v4), ("t2", "IPv4 · VLESS", [])]):
            self.assertEqual(P.load(self.old(tiers, "v4-only"))["groups"][0]["layout"]["id"], "v4-only", tiers)

    def test_a_tab_of_before_the_update(self):
        """REV-LAYOUT-2LEVELS F3: a tab opened before the update sends the id the group had (v6-first, v4-only) with
        any setting of the group — kept as stored now, no 400; another id — 400 as before."""
        st = self.old(self.OWNER)
        prev = P.load(st)
        stale = copy.deepcopy(P.stored(st))
        self.assertEqual(stale["groups"][0]["layout"]["id"], "v6-first")
        stale["groups"][0]["tiers"][0]["method"] = "even"
        pops._keep_layouts(prev, stale)
        self.assertEqual(stale["groups"][0]["layout"], {"id": "v6-proto", "custom": False, "out": []})
        v4 = ids(node="n1", fam="v4")
        st = self.old([("t%d" % (i + 1), "IPv4 · %d" % i, [e]) for i, e in enumerate(v4)], "v4-only")
        prev = P.load(st)
        stale = copy.deepcopy(P.stored(st))
        pops._keep_layouts(prev, stale)
        self.assertIsNone(stale["groups"][0]["layout"])
        for lay in (L.ref_of("stealth"), L.ref_of("v4-only")):                           # never laid out by it
            stale = copy.deepcopy(P.stored(self.old(self.OWNER)))
            stale["groups"][0]["layout"] = lay
            with self.assertRaises(KaskadError):
                pops._keep_layouts(P.load(self.old(self.OWNER)), stale)
        st = self.old([("t1", "Основной", v4)], "v6-first")                              # v6-first of now: stays
        stale = copy.deepcopy(P.stored(st))
        stale["groups"][0]["layout"] = L.ref_of("v4-only")
        with self.assertRaises(KaskadError):
            pops._keep_layouts(P.load(st), stale)

    def test_a_russian_group_is_left_as_is(self):
        """REV-LAYOUT-2LEVELS F8: templates are for abroad groups only — a Russian group with a v6-first layout and six
        levels (a broken file: validate refuses it) is not read as v6-proto."""
        st = self.old(self.OWNER + [("t5", "IPv6 · AWG 3.1", []), ("t6", "IPv4 · AWG 3.1", [])])
        g = st["gateway"]["exit_policy"]["groups"][0]
        g["role"] = "ru"
        self.assertFalse(L.upgrade(copy.deepcopy(g)))
        self.assertEqual(P.normalize(P.stored(st))["groups"][0]["layout"]["id"], "v6-first")


class KeepLayoutsTest(unittest.TestCase):
    """The form of a group (``set_policy``): a manual edit of the levels clears the template, the templates stay."""

    def setUp(self):
        self.prev, self.g, _r = arranged("v6-first")
        self.prev["layouts"] = [{"id": "l-0000aa", "name": "Мой", "rules": [L.rule()]}]

    def test_same_shape_keeps_it(self):
        doc = copy.deepcopy(self.prev)
        doc["layouts"] = []
        doc["groups"][0]["tiers"][0]["method"] = "even"                  # a method is no arrangement
        doc["groups"][0]["tiers"][0]["exits"].reverse()                  # nor the order inside a level
        doc["groups"][0]["layout"] = {"id": "v6-first", "custom": False, "out": ["e-0000000999"]}
        pops._keep_layouts(self.prev, doc)
        self.assertEqual(doc["groups"][0]["layout"], self.prev["groups"][0]["layout"])
        self.assertEqual(doc["layouts"], self.prev["layouts"])

    def test_moved_exit_clears_it(self):
        for edit in ("move", "add", "drop", "swap"):
            doc = copy.deepcopy(self.prev)
            ts = doc["groups"][0]["tiers"]
            if edit == "move":
                ts[1]["exits"].append(ts[0]["exits"].pop())
            elif edit == "add":
                ts.append(P.default_tier("t99"))
            elif edit == "drop":
                ts[-1]["exits"] = []
                ts.pop()
            else:
                ts[0], ts[1] = ts[1], ts[0]
            pops._keep_layouts(self.prev, doc)
            self.assertIsNone(doc["groups"][0]["layout"], edit)

    def test_null_clears_another_is_refused(self):
        doc = copy.deepcopy(self.prev)
        doc["groups"][0]["layout"] = None
        pops._keep_layouts(self.prev, doc)
        self.assertIsNone(doc["groups"][0]["layout"])
        doc = copy.deepcopy(self.prev)
        doc["groups"][0]["layout"] = L.ref_of("stealth")
        with self.assertRaises(KaskadError):
            pops._keep_layouts(self.prev, doc)


class CliWordTest(unittest.TestCase):
    """``kaskadctl gw policy``: «Новые и перенесённые выходы» of a group with a template — by its name (an own one from
    the policy), the levels of before the templates as before."""

    def test_new_tier_line(self):
        from kaskad.gw import cli_policy as C
        doc, g, _r = arranged("v6-first")
        self.assertIn("«IPv6, затем IPv4»", C._new_tier_word(g, doc))
        doc["layouts"] = [{"id": "l-0000aa", "name": "Мой порядок", "rules": [L.rule()]}]
        g["layout"] = L.ref_of("l-0000aa")
        self.assertIn("«Мой порядок»", C._new_tier_word(g, doc))
        g["layout"] = None
        self.assertEqual(C._new_tier_word(g, doc), C._new_tier_word(dict(g, new_exits_tier="last")))
        self.assertNotIn("шаблон", C._new_tier_word(g, doc))


if __name__ == "__main__":
    unittest.main()
