"""HUNT-user 15.11 (Kaskad 3.3.7.25 walked as a person, k3/handoff/HUNT-user-2026-11-15.md): ``GET /api/gw/people`` —
the step of a device («нет выхода» of «Пользователи») says what the panel itself just did, not what the collector
wrote before it.

* U-10: the route was changed to a working group — the entry of ``live.no_exit`` for the group before is stale: no
  «нет выхода» on the device (it stayed until a reload);
* U-16: the only exit of the group turned off for the gateway — the device is on the last step of its group at once
  (the collector says so on its next tick; the list stayed healthy for 30 s and more), an «unknown» exit is not dead;
* U-7: a group with no exit — ``empty``, the panel says «В группе нет выходов», not «все выходы недоступны»;
* U-8: on the block of the last step the Russian sites of a device with «Россия напрямую» still open — ``ru_open``,
  the panel says «работают только российские сайты» instead of «Устройство без интернета»."""

from kaskad import snapshot, state
from kaskad.gw import exits
from kaskad.gw import policy as P
from tests.panel.test_panel_ru_via import D1, D3, HOME, ApiCase

E1, E2 = "e-c9be99c61e", "e-4e4aa1c7e5"         # the two foreign exits of the pool of RuWorld, both in «Основная»
G2 = "g-1a1a1a"


class NetsCase(ApiCase):
    def people(self):
        snapshot.forget()
        doc = self.call("GET", "/api/gw/people")
        return dict((d["id"], d) for d in doc["devices"])

    def edit(self, fn):
        st = state.load()
        fn(st["gateway"])
        state.save(st)
        snapshot.forget()

    def second_group(self, gw, exits_of_g2=(E2,)):
        """«Основная» keeps the exits not in G2; G2 — a foreign group of ``exits_of_g2``."""
        doc = gw.get("exit_policy") or P.default_doc("standard")
        for g in doc["groups"]:
            if g.get("id") == P.MAIN:
                for t in g.get("tiers") or []:
                    t["exits"] = [e for e in t.get("exits") or [] if e not in exits_of_g2]
        doc["groups"] = [g for g in doc["groups"] if g.get("id") != G2] + \
            [P.default_group(G2, "abroad", name="Вторая", exits=list(exits_of_g2))]
        gw["exit_policy"] = doc


class StaleEntryTest(NetsCase):
    def test_an_entry_of_the_group_before_the_route_change_is_stale(self):
        """U-10: D1 moved from «Основная» (no exit — the collector wrote «нет выхода») to the working group G2."""
        def go(gw):
            self.second_group(gw)
            for d in gw["devices"]:
                if d["id"] == D1:
                    d["route"] = {"via": "group:" + G2, "fail": "block"}
        self.edit(go)
        self.write_live(no_exit={D1: {"step": "last_block", "group": P.MAIN, "since": 100}})
        n = self.people()[D1]["net"]
        self.assertEqual((n["step"], n["group"], n["since"]), ("exit", G2, None))

    def test_an_entry_of_its_own_group_stays(self):
        """The collector's word for the group the route goes to now — kept with its time."""
        self.write_live(no_exit={D1: {"step": "last_block", "group": P.MAIN, "since": 100}})
        n = self.people()[D1]["net"]
        self.assertEqual((n["step"], n["group"], n["since"]), ("last_block", P.MAIN, 100))


class TurnedOffTest(NetsCase):
    def off(self, *ids):
        def go(gw):
            for e in ids:
                gw.setdefault("exits", {}).setdefault(e, {})["enabled"] = False
        self.edit(go)

    def test_every_exit_of_the_group_off_is_the_last_step_now(self):
        """U-16: no ``no_exit`` yet (the collector has not ticked): both exits of «Основная» off — «нет выхода»."""
        self.write_live()
        self.off(E1, E2)
        devs = self.people()
        self.assertEqual((devs[D1]["net"]["step"], devs[D1]["net"]["group"]), ("last_block", P.MAIN))
        self.assertIsNone(devs[D1]["net"]["since"])
        # D3: its own route «exit:E1, при отказе — напрямую» — the last step of its route is «direct»
        self.assertEqual(devs[D3]["net"]["step"], "last_direct")

    def test_one_exit_left_is_not_the_last_step(self):
        self.write_live()
        self.off(E1)
        self.assertEqual(self.people()[D1]["net"]["step"], "exit")

    def test_the_only_exit_of_a_second_group_off(self):
        """The case of the stand: the only exit of the group of the route turned off; «Основная» still works."""
        def go(gw):
            self.second_group(gw)
            gw.setdefault("exits", {}).setdefault(E2, {})["enabled"] = False
            for d in gw["devices"]:
                if d["id"] == D1:
                    d["route"] = {"via": "group:" + G2, "fail": "block"}
        self.write_live()
        self.edit(go)
        devs = self.people()
        self.assertEqual((devs[D1]["net"]["step"], devs[D1]["net"]["group"]), ("last_block", G2))
        self.assertEqual((devs[D3]["net"]["step"], devs[D3]["net"]["group"]), ("exit", P.MAIN))     # exit:E1

    def test_unknown_exits_are_not_dead(self):
        """A node before the first checks: no state of the exits — nobody is «нет выхода»."""
        self.write_live()
        exits.save_snapshot({"exits": {}})
        snapshot.forget()
        self.assertEqual(self.people()[D1]["net"]["step"], "exit")


class EmptyGroupTest(NetsCase):
    def test_a_group_without_exits(self):
        """U-7: G2 holds no exit — ``empty`` and the last step; «Основная» with exits is not empty."""
        def go(gw):
            self.second_group(gw, exits_of_g2=())
            for d in gw["devices"]:
                if d["id"] == D1:
                    d["route"] = {"via": "group:" + G2, "fail": "block"}
        self.write_live()
        self.edit(go)
        devs = self.people()
        self.assertEqual((devs[D1]["net"]["step"], devs[D1]["net"]["empty"]), ("last_block", True))
        self.assertFalse(devs[D3]["net"]["empty"])


class RuOpenTest(NetsCase):
    def test_russian_sites_open_on_the_block(self):
        """U-8: «Мама» (D1) has «Россия напрямую» with the consent — her Russian sites go directly; the other person
        (d-00000002, no consent of hers) — nothing opens."""
        self.write_live(no_exit={D1: {"step": "last_block", "group": P.MAIN, "since": 100},
                                 "d-00000002": {"step": "last_block", "group": P.MAIN, "since": 100}})
        devs = self.people()
        self.assertTrue(devs[D1]["net"]["ru_open"])
        self.assertFalse(devs["d-00000002"]["net"]["ru_open"])

    def test_profile_all_through_the_exit(self):
        """«Всё через выход»: the Russian sites need the exit too."""
        def go(gw):
            for d in gw["devices"]:
                if d["id"] == D1:
                    d["rules"] = "all_exit"
        self.edit(go)
        self.write_live(no_exit={D1: {"step": "last_block", "group": P.MAIN, "since": 100}})
        self.assertFalse(self.people()[D1]["net"]["ru_open"])

    def test_a_russian_group_on_its_own_block(self):
        """REV-26-user З-2: her «Российские сайты» go through the Russian group HOME — on its own last step «блок»
        nothing opens (``ru_net`` last_block); on «напрямую» they go from the node."""
        self.call("PUT", "/api/rules/ru-via", {"items": [self.it("user", self.uid, HOME)]})
        main = {D1: {"step": "last_block", "group": P.MAIN, "since": 100}}
        self.write_live(no_exit=main, no_exit_ru={D1: {"step": "last_block", "group": HOME, "since": 100}})
        d = self.people()[D1]
        self.assertEqual((d["ru"]["via"], d["ru_net"]["step"]), (HOME, "last_block"))
        self.assertFalse(d["net"]["ru_open"])
        self.write_live(no_exit=main, no_exit_ru={D1: {"step": "last_direct", "group": HOME, "since": 100}})
        self.assertTrue(self.people()[D1]["net"]["ru_open"])

    def test_not_on_the_block_no_field(self):
        self.write_live()
        self.assertNotIn("ru_open", self.people()[D1]["net"])
