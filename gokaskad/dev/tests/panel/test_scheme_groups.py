"""«Схема» (scheme.build): the foreign groups (FIND-scheme 14.11, F1 F2 LV3 LV9 LV12).

F1: a route ``group:<gid>`` had no card — the line of the device ended at «Правила» (an edge to a node that is not
there), the reason said «в пуле нет живых выходов». F2: the card «Пул» counted the exits of every group. LV3: its rows
knew no levels. LV9: «сейчас» of a group named ``active_tier`` while the pins (the devices) were still on another
level. LV12: the exit cards came in the order of upstream.txt."""

import json
import os

from kaskad import paths, state
from kaskad.gw import policy as P
from tests.test_panel_scheme import SchemeCase

GID = "g-123456"


class GroupsCase(SchemeCase):
    def groups(self, route_dev=None, default=None, fail="block", main=None, other=None):
        """«Основная» = [Вена] (``main``: its tiers), «Европа» ``GID`` = [Amsterdam] (``other``); ``main`` and
        ``other`` are called once the scenario has its exits."""
        self.scenario(enabled=False)
        main = main() if main else None
        other = other() if other else None
        st = state.load()
        doc = P.default_doc("compat")
        doc["groups"][0]["tiers"] = main or [P.default_tier("t1", [self.vid])]
        grp = P.default_group(GID, "abroad", "compat", name="Европа", exits=[self.aid])
        if other is not None:
            grp["tiers"] = other
        grp["fail"] = fail
        doc["groups"].append(grp)
        st["gateway"]["exit_policy"] = doc
        for d in st["gateway"]["devices"]:
            if d["id"] == route_dev:
                d["route"] = {"via": "group:" + GID, "fail": "block"}
        if default:
            st["gateway"]["routes"]["default"] = {"via": default, "fail": "block"}
        state.save(st)

    def pins(self, groups):
        os.makedirs(os.path.dirname(paths.pins_json()), exist_ok=True)
        with open(paths.pins_json(), "w", encoding="utf-8") as f:
            json.dump({"version": 1, "groups": groups}, f)

    def dev(self, g, did):
        return next(d for n in g["nodes"] if n["type"] == "user" for d in n["data"]["devices"] if d["id"] == did)

    def assertNoDangling(self, g):
        ids = set(n["id"] for n in g["nodes"])
        bad = [e["id"] for e in g["edges"] if e["source"] not in ids or e["target"] not in ids]
        self.assertEqual(bad, [])


class ForeignGroupTest(GroupsCase):
    def test_device_routed_to_a_group_has_its_card(self):
        """F1 (G1): the group is a card «group:<gid>» with its own exits; the route of the device ends on it, the member
        line goes from it to its exit; nothing ends on a missing card."""
        self.groups(route_dev="d-00000001")
        g = self.graph()
        self.assertNoDangling(g)
        grp = self.node(g, "group:" + GID)
        self.assertEqual(grp["type"], "group")
        self.assertEqual((grp["data"]["name"], grp["data"]["exits"], grp["data"]["total"], grp["data"]["devices"]),
                         ("Европа", [self.aid], 1, 1))
        self.assertEqual(self.edge(g, "member:" + self.aid)["source"], "group:" + GID)
        self.assertEqual(self.edge(g, "member:" + self.vid)["source"], "pool")
        self.assertEqual(self.edge(g, "route:all_exit:group:" + GID)["target"], "group:" + GID)
        phone = self.dev(g, "d-00000001")
        self.assertEqual((phone["effective"]["via"], phone["now"]["target"], phone["now"]["group"]),
                         ("group:" + GID, "exit:" + self.aid, GID))
        self.assertIn("Европа", phone["now"]["why"])

    def test_default_route_to_a_group(self):
        """F1 (G2): the card of the group carries «по умолчанию», the pool does not."""
        self.groups(default="group:" + GID)
        g = self.graph()
        self.assertNoDangling(g)
        self.assertTrue(self.node(g, "group:" + GID)["data"]["default"])
        self.assertFalse(self.node(g, "pool")["data"]["default"])

    def test_dead_group_names_the_group_not_the_pool(self):
        """F1 (G4): all exits of the group dead, fail «блок» — the reason names the group, not «в пуле»."""
        self.groups(route_dev="d-00000001")
        self.dead(self.aid)
        g = self.graph()
        phone = self.dev(g, "d-00000001")
        self.assertEqual(phone["now"]["target"], "block")
        self.assertIn("Европа", phone["now"]["why"])
        self.assertNotIn("пуле", phone["now"]["why"])

    def test_pool_counts_only_its_own_exits(self):
        """F2 (G3): «Основная» = [Вена] dead, «Европа» = [Amsterdam] alive: the pool says 0 of 1, no member line from
        the pool to Amsterdam."""
        self.groups()
        self.dead(self.vid)
        g = self.graph()
        pool = self.node(g, "pool")["data"]
        self.assertEqual((pool["exits"], pool["total"], pool["usable"], pool["alive"]), ([self.vid], 1, 0, 0))
        self.assertEqual([e["source"] for e in g["edges"] if e["id"] == "member:" + self.aid], ["group:" + GID])
        grp = self.node(g, "group:" + GID)["data"]
        self.assertEqual((grp["total"], grp["usable"], grp["alive"]), (1, 1, 1))


class LevelsTest(GroupsCase):
    def two_levels(self):
        self.groups(main=lambda: [dict(P.default_tier("t1", [self.aid]), name="IPv6 · AWG"),
                                  dict(P.default_tier("t2", [self.vid]), name="IPv6 · VLESS")],
                    other=lambda: [P.default_tier("t1", [])])

    def test_rows_by_level_in_the_order_of_use(self):
        """LV3: the pool card lists its levels in the order of use with their names and exits."""
        self.two_levels()
        g = self.graph()
        tiers = self.node(g, "pool")["data"]["tiers"]
        self.assertEqual([(t["id"], t["name"], t["exits"]) for t in tiers],
                         [("t1", "IPv6 · AWG", [self.aid]), ("t2", "IPv6 · VLESS", [self.vid])])
        self.assertEqual(self.node(g, "pool")["data"]["exits"], [self.aid, self.vid])

    def test_now_is_where_the_devices_are(self):
        """LV9: the first level is healthy again (``active_tier`` t1), the devices still wait on t2 for the return —
        «сейчас» is t2; without pins — ``active_tier``."""
        self.two_levels()
        self.pins({"main": {"active_tier": "t1", "pins": {"d-00000001": {"exit": self.vid, "tier": "t2",
                                                                           "since": 1, "why": "evict"}}}})
        g = self.graph()
        data = self.node(g, "pool")["data"]
        self.assertEqual(data["now_tiers"], ["t2"])
        self.assertEqual([t["pins"] for t in data["tiers"]], [0, 1])
        self.pins({"main": {"active_tier": "t1", "pins": {}}})
        self.assertEqual(self.node(self.graph(), "pool")["data"]["now_tiers"], ["t1"])

    def test_exit_cards_by_group_and_level(self):
        """LV12: the exit cards come by group -> level, whatever the order of upstream.txt (Вена is line 1 there)."""
        self.two_levels()
        g = self.graph()
        order = [n["id"] for n in g["nodes"] if n["type"] == "exit"]
        self.assertEqual(order, ["exit:" + self.aid, "exit:" + self.vid])
        ex = self.node(g, "exit:" + self.vid)["data"]
        self.assertEqual((ex["owner"], ex["level"], ex["level_name"]), ("pool", 2, "IPv6 · VLESS"))


class PinsStateKeyTest(GroupsCase):
    def test_a_repin_is_a_state_change_the_slow_fields_are_not(self):
        """F3, LV11: a device re-pinned changes only pins.json — the SSE ``state`` key (and the part «pins») follows it,
        so «Схема» re-reads at once; the once-a-minute rewrite of ``tier_good_since``/``saved`` is no change."""
        from kaskad.panel import sse
        self.groups()
        pin = {"exit": self.vid, "tier": "t1", "since": 1, "why": "new"}
        self.pins({"main": {"active_tier": "t1", "pins": {"d-00000001": pin}}})
        names = [n for n, _ in sse._watched()]
        self.assertIn("pins", names)
        k0 = sse.state_key()
        self.pins({"main": {"active_tier": "t1", "tier_good_since": {"t1": 5}, "pins": {"d-00000001": dict(pin, since=2)}}})
        os.utime(paths.pins_json(), (2000000000, 2000000000))           # another signature, the same decision
        self.assertEqual(sse.state_key(), k0)
        self.pins({"main": {"active_tier": "t1", "pins": {"d-00000001": dict(pin, exit=self.aid)}}})
        k1 = sse.state_key()
        self.assertNotEqual(k1, k0)
        self.assertEqual([n for n, a, b in zip(names, k0[1:], k1[1:]) if a != b], ["pins"])
