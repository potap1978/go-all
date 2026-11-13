"""3.3.7.21 «Расстановка выходов» through the API (BRIEF-GROUP-LAYOUTS): the built-ins in ``GET /api/gw/policy``, the
dry run equal to the apply, the apply keeping the behaviour preset, checks, the fail rule and the pins of surviving
exits, a Russian group refused, the person's templates (add, edit, validation, limit, delete while in use), a manual
edit of the levels clearing the template, a new key of the group placed by its template."""

from kaskad import state
from kaskad.gw import exits, layouts as L, ops, policy as P, policy_ops as pops
from tests.fakes_gw import VLESS_A, VLESS_B, write_pool
from tests.panel.test_panel_policy import PolicyCase


class LayoutApiTest(PolicyCase):
    def main(self):
        return [g for g in self.policy()["policy"]["groups"] if g["id"] == "main"][0]

    def apply(self, lid, gid="main", dry=False):
        b = {"layout": lid, "dry": True} if dry else {"layout": lid, "rev": self.policy()["rev"]}
        return self.ok("POST", "/api/gw/groups/%s/layout" % gid, b)

    def test_clean_install_and_builtins(self):
        doc = self.policy()
        self.assertEqual([x["id"] for x in doc["layouts_builtin"]], list(L.BUILTIN_IDS))
        self.assertEqual(doc["layouts_builtin"][0]["name"], "IPv6, затем IPv4")
        self.assertTrue(doc["layouts_builtin"][0]["recommended"])
        self.assertEqual((doc["layouts_builtin"][1]["name"], doc["layouts_builtin"][1]["recommended"]),
                         ("По протоколам", False))
        self.assertEqual(doc["layouts_max"], 12)
        g = self.main()
        self.assertEqual(g["layout"], {"id": "v6-first", "custom": False, "out": []})
        # the two exits of the fixture (VLESS Reality over IPv4, an old AWG) were placed by it: one level «IPv4»
        self.assertEqual([(t["name"], sorted(t["exits"])) for t in g["tiers"]],
                         [("IPv4", sorted([self.vid, self.aid]))])

    def test_dry_run_equals_apply_and_keeps_the_behaviour(self):
        before = self.main()
        dry = self.apply("stealth", dry=True)
        self.assertTrue(dry["dry"])
        self.assertEqual([(lv["name"], lv["exits"]) for lv in dry["levels"]],
                         [("VLESS Reality", [self.vid]), ("Остальные", [self.aid])])
        self.assertEqual((dry["out"], dry["merged"], dry["no_v6"]), ([], 0, False))
        self.assertIn("moved", dry["devices"])
        self.assertEqual(self.main(), before)                               # a dry run writes nothing
        res = self.apply("stealth")
        g = self.main()
        self.assertEqual([(t["id"], t["name"], t["exits"]) for t in g["tiers"]],
                         [(lv["id"], lv["name"], lv["exits"]) for lv in dry["levels"]])
        self.assertEqual(res["rev"], dry["rev"] + 1)
        self.assertEqual(g["layout"], {"id": "stealth", "custom": False, "out": []})
        for k in ("preset", "checks", "fail", "per_connection", "rules", "flap_standby", "return_to_primary"):
            self.assertEqual(g[k], before[k], k)
        # «IPv6, затем IPv4» on a gateway without IPv6 exits: the levels of IPv6 do not appear, the preview says so
        dry = self.apply("v6-first", dry=True)
        self.assertTrue(dry["no_v6"])
        self.assertEqual([lv["name"] for lv in dry["levels"]], ["IPv4"])
        dry = self.apply("v6-proto", dry=True)
        self.assertEqual(([lv["name"] for lv in dry["levels"]], dry["no_v6"]), (["IPv4 · VLESS", "Остальные"], True))

    def test_pins_of_surviving_exits_stay(self):
        self.both_ok()
        self.collect()
        on = self.pinned()
        self.assertIsNotNone(on)
        dry = self.apply("speed", dry=True)                                 # both exits on one level: nobody moves
        self.assertEqual(dry["devices"]["moved"], 0)
        self.apply("speed")
        self.collect()
        self.assertEqual(self.pinned(), on)
        # «Скрытность»: the VLESS level first — a device on the AWG exit is told as moving (both exits fit: the
        # snapshot of the collector of this fake node does not ask xray)
        self.both_ok()
        dry = self.apply("stealth", dry=True)
        self.assertEqual(dry["devices"]["moved"], 0 if on == self.vid else 1)

    def test_russian_group_refused(self):
        gid = self.add_group("Дом", role="ru")
        e = self.err(409, "POST", "/api/gw/groups/%s/layout" % gid, {"layout": "speed", "dry": True})
        self.assertEqual(e["code"], "layout_ru")
        self.assertEqual(self.err(400, "POST", "/api/gw/groups/main/layout", {"layout": "nope", "dry": True})["code"],
                         "field")

    def test_own_templates(self):
        rules = [L.rule("any", ["vless"], method="even"), L.rule("any", ["awg_old", "wg"])]
        res = self.ok("POST", "/api/gw/layouts", {"name": "  Мой  порядок ", "rules": rules})
        lid = res["id"]
        self.assertRegex(lid, r"^l-[0-9a-f]{6}$")
        self.assertEqual(res["layouts"], [{"id": lid, "name": "Мой порядок", "rules": L.norm_rules(rules)}])
        # validation: a class nobody knows, no rules, a bad name — 400 field, nothing written
        for bad in ({"name": "x", "rules": [dict(L.rule(), classes=["awg9"])]}, {"name": "x", "rules": []},
                    {"name": "", "rules": rules}):
            self.assertEqual(self.err(400, "POST", "/api/gw/layouts", bad)["code"], "field")
        # edit
        res = self.ok("PUT", "/api/gw/layouts/" + lid, {"name": "Мой", "rules": rules[:1]})
        self.assertEqual(res["layouts"][0]["rules"], L.norm_rules(rules[:1]))
        self.assertEqual(self.err(404, "PUT", "/api/gw/layouts/l-ffffff", {"name": "a", "rules": rules})["code"], "gone")
        # in use, then deleted: «Своя расстановка», tiers untouched
        self.apply(lid)
        tiers = self.main()["tiers"]
        self.assertEqual(self.main()["layout"]["id"], lid)
        res = self.ok("DELETE", "/api/gw/layouts/" + lid)
        self.assertEqual(res["groups"], ["main"])
        g = self.main()
        self.assertIsNone(g["layout"])
        self.assertEqual(g["tiers"], tiers)
        self.assertEqual(self.err(404, "DELETE", "/api/gw/layouts/" + lid)["code"], "gone")
        # the limit
        for i in range(L.MAX_LAYOUTS):
            self.ok("POST", "/api/gw/layouts", {"name": "Ш%d" % i, "rules": rules})
        self.assertEqual(self.err(409, "POST", "/api/gw/layouts", {"name": "Ещё", "rules": rules})["code"],
                         "layouts_many")

    def test_deleted_template_keeps_what_it_left_out(self):
        """A template that leaves the AWG exit out («не ставить в уровни»), deleted: «Своя расстановка» — the tiers
        stay, the AWG exit stays out of the levels after the collector's round (no device goes through it)."""
        rules = [L.rule("any", ["vless"]), L.rule("any", [], skip=True)]
        lid = self.ok("POST", "/api/gw/layouts", {"name": "Только VLESS", "rules": rules})["id"]
        dry = self.apply(lid, dry=True)
        self.assertEqual(dry["out"], [self.aid])
        self.apply(lid)
        tiers = self.main()["tiers"]
        self.assertEqual([t["exits"] for t in tiers], [[self.vid]])
        self.ok("DELETE", "/api/gw/layouts/" + lid)
        g = self.main()
        self.assertEqual((g["layout"], g["tiers"]), ({"id": None, "custom": False, "out": [self.aid]}, tiers))
        self.collect()
        self.assertEqual(self.main()["tiers"], tiers)
        # the form sends it back as it got it: kept; the next template takes the AWG exit back
        doc = self.policy()
        self.ok("PUT", "/api/gw/policy", {"policy": doc["policy"], "rev": doc["rev"]})
        self.assertEqual(self.main()["layout"]["out"], [self.aid])
        self.apply("speed")
        self.assertEqual(sorted(self.main()["tiers"][0]["exits"]), sorted([self.vid, self.aid]))

    def test_undo_of_the_panel_puts_the_levels_back(self):
        """«Вернуть как было» of the panel for «своя расстановка» before: the old levels by the form with ``layout``
        null — an exit the template left out is back on its level and no longer «out» (save keeps in ``out`` only the
        exits that stand on no level)."""
        before = self.main()
        rules = [L.rule("any", ["vless"]), L.rule("any", [], skip=True)]
        lid = self.ok("POST", "/api/gw/layouts", {"name": "Только VLESS", "rules": rules})["id"]
        self.apply(lid)
        self.assertEqual(self.main()["layout"]["out"], [self.aid])
        doc = self.policy()
        g = [x for x in doc["policy"]["groups"] if x["id"] == "main"][0]
        g["tiers"], g["layout"] = before["tiers"], None
        for x in doc["policy"]["groups"]:
            x.pop("label", None)
            for t in x["tiers"]:
                t.pop("label", None)
        self.ok("PUT", "/api/gw/policy", {"policy": doc["policy"], "rev": doc["rev"]})
        g = self.main()
        self.assertEqual(([t["exits"] for t in g["tiers"]], g["layout"]), ([t["exits"] for t in before["tiers"]], None))

    def test_manual_edit_clears_the_template(self):
        self.apply("v6-proto")                                              # two levels to move an exit between
        doc = self.policy()
        pol = doc["policy"]
        g = pol["groups"][0]
        g["tiers"][0]["method"] = "even"                                    # not an edit of the arrangement
        self.ok("PUT", "/api/gw/policy", {"policy": pol, "rev": doc["rev"]})
        self.assertEqual(self.main()["layout"]["id"], "v6-proto")
        doc = self.policy()
        pol = doc["policy"]
        g = pol["groups"][0]
        g["tiers"][0]["exits"] += g["tiers"][1]["exits"]                    # an exit moved to another level
        g["tiers"][1]["exits"] = []
        self.ok("PUT", "/api/gw/policy", {"policy": pol, "rev": doc["rev"]})
        self.assertIsNone(self.main()["layout"])
        # a template is never set by the form
        doc = self.policy()
        doc["policy"]["groups"][0]["layout"] = L.ref_of("speed")
        self.assertEqual(self.err(400, "PUT", "/api/gw/policy", {"policy": doc["policy"], "rev": doc["rev"]})["code"],
                         "field")

    def test_new_key_placed_by_the_template(self):
        self.apply("stealth")
        write_pool([VLESS_A, exits.pool_lines()[1], VLESS_B])               # a VLESS TLS key comes (the collector)
        self.collect()
        g = self.main()
        bid = exits.exit_id(VLESS_B)
        self.assertEqual([(t["name"], t["exits"]) for t in g["tiers"]],
                         [("VLESS TLS", [bid]), ("VLESS Reality", [self.vid]), ("Остальные", [self.aid])])
        # the key goes: its level goes too
        write_pool([VLESS_A, exits.pool_lines()[1]])
        self.collect()
        self.assertEqual([t["name"] for t in self.main()["tiers"]], ["VLESS Reality", "Остальные"])


class LayoutReviewFixesTest(PolicyCase):
    """REV-GROUP-LAYOUTS-2026-11-13: S1 (the dry run says the group would be left without exits), N1 (who moves —
    the moves of the real decision), N2 («Вернуть как было» after a template placed the exits the group had left
    out), the nits (the name of a rule cleaned, two templates of one name)."""

    main = LayoutApiTest.main
    apply = LayoutApiTest.apply

    def own(self, name, rules):
        return self.ok("POST", "/api/gw/layouts", {"name": name, "rules": rules})["id"]

    def test_s1_dry_run_says_fallback(self):
        lid = self.own("Только AWG 3.1", [L.rule("any", ["awg31"]), L.rule("any", [], skip=True)])
        dry = self.apply(lid, dry=True)
        self.assertTrue(dry["fallback"])
        self.assertEqual((dry["out"], [sorted(lv["exits"]) for lv in dry["levels"]]),
                         ([], [sorted([self.vid, self.aid])]))
        self.assertEqual(dry["levels"][0]["name"], "Остальные")
        self.apply(lid)
        g = self.main()
        self.assertEqual((g["layout"]["fallback"], g["layout"]["out"]), (True, []))
        self.assertEqual(sorted(P.exits_of(g)), sorted([self.vid, self.aid]))
        self.assertFalse(self.apply("speed", dry=True)["fallback"])

    def test_named_counted_with_ipv4(self):
        """A key with a name instead of an address: the dry run counts it for the preview line «шаблон считает их IPv4»
        (only a template with IPv4/IPv6 rules: «Скорость» has none)."""
        from unittest import mock
        orig = L.family_of
        with mock.patch.object(L, "family_of", side_effect=lambda r: None if r.get("id") == self.vid else orig(r)):
            self.assertEqual((self.apply("v6-first", dry=True)["named"], self.apply("speed", dry=True)["named"]), (1, 0))
        self.assertEqual(self.apply("v6-first", dry=True)["named"], 0)

    def test_n1_per_connection(self):
        doc = self.policy()
        doc["policy"]["groups"][0]["per_connection"] = True
        self.ok("PUT", "/api/gw/policy", {"policy": doc["policy"], "rev": doc["rev"]})
        dv = self.apply("stealth", dry=True)["devices"]
        self.assertEqual((dv["per_conn"], dv["moved"]), (True, 0))

    def test_n1_own_exit_stays(self):
        """A device on its own exit («exit:E») stays on E while E is in the group: the old count said it moves when E
        left the active level."""
        self.both_ok()
        pops.set_route(self.w.runner, "device", self.did, "exit:" + self.aid)
        self.collect()
        self.assertEqual(self.pinned(), self.aid)
        self.both_ok()                  # the round above re-checked the VLESS exit: «ok» again, the active level is its
        dry = self.apply("stealth", dry=True)                                 # VLESS first: the AWG exit below
        self.assertEqual([lv["exits"] for lv in dry["levels"]], [[self.vid], [self.aid]])
        self.assertEqual((dry["devices"]["moved"], dry["devices"]["per_conn"]), (0, False))
        self.apply("stealth")
        self.collect()
        self.assertEqual(self.pinned(), self.aid)                           # the real round: it stayed

    def test_n1_the_way_back_after_hold_min_is_counted(self):
        """REV-RC-33721 N4: a device left on a lower level after «Применить» stays there at once and goes back to the
        first level after ``hold_min`` («возврат на первый уровень» on, as by default): the second round of the
        preview counts it — dropping that round said «никто не переедет»."""
        import time
        from kaskad import paths
        from kaskad.gw import pins as PN
        self.both_ok()
        self.collect()
        self.both_ok()
        tier_of = dict((e, t["id"]) for t in self.main()["tiers"] for e in t["exits"])
        doc = PN.read()
        gp = doc["groups"][P.MAIN]
        gp["pins"][self.did] = {"exit": self.aid, "tier": tier_of[self.aid], "since": time.time(), "why": "new"}
        gp["tier_good_since"] = {}                  # the first level has been good for no time yet: no return at once
        PN._write(paths.pins_json(), doc)
        self.assertEqual(self.pinned(), self.aid)
        self.assertTrue(self.main()["return_to_primary"]["enabled"])
        dry = self.apply("stealth", dry=True)                                 # VLESS first: the AWG exit below
        self.assertEqual([lv["exits"] for lv in dry["levels"]], [[self.vid], [self.aid]])
        self.assertEqual((dry["devices"]["moved"], [x["from"] for x in dry["devices"]["devices"]]), (1, [self.aid]))
        # «возврат на первый уровень» off: the device stays on the lower level — nobody moves
        doc = self.policy()
        for g in doc["policy"]["groups"]:
            if g["id"] == P.MAIN:
                g["return_to_primary"]["enabled"] = False
        self.ok("PUT", "/api/gw/policy", {"policy": doc["policy"], "rev": doc["rev"]})
        self.assertEqual(self.apply("stealth", dry=True)["devices"]["moved"], 0)

    def test_n2_undo_after_a_template_placed_the_left_out(self):
        lid = self.own("Только VLESS", [L.rule("any", ["vless"]), L.rule("any", [], skip=True)])
        self.apply(lid)
        self.ok("DELETE", "/api/gw/layouts/" + lid)
        before = self.main()
        self.assertEqual(before["layout"], {"id": None, "custom": False, "out": [self.aid]})
        self.apply("speed")                                                 # the AWG exit back on a level
        self.assertIn(self.aid, P.exits_of(self.main()))

        def undo(out, tiers=None):
            doc = self.policy()
            for x in doc["policy"]["groups"]:
                x.pop("label", None)
                for t in x["tiers"]:
                    t.pop("label", None)
                if x["id"] == "main":
                    x["tiers"] = tiers or before["tiers"]
                    x["layout"] = {"id": None, "custom": False, "out": out}
            return doc
        doc = undo(["e-00000000ff"])                                       # not an exit of this group — refused
        self.assertEqual(self.err(400, "PUT", "/api/gw/policy", {"policy": doc["policy"], "rev": doc["rev"]})["code"],
                         "field")
        doc = undo([self.aid, self.vid], [dict(before["tiers"][0], exits=[])])   # every exit out — refused (S1)
        self.assertEqual(self.err(400, "PUT", "/api/gw/policy", {"policy": doc["policy"], "rev": doc["rev"]})["code"],
                         "field")
        doc = undo([self.aid])
        self.ok("PUT", "/api/gw/policy", {"policy": doc["policy"], "rev": doc["rev"]})
        g = self.main()
        self.assertEqual((g["tiers"], g["layout"]), (before["tiers"], before["layout"]))

    def test_names(self):
        rules = [L.rule("any", ["vless"], name="  Мой   уровень ")]
        res = self.ok("POST", "/api/gw/layouts", {"name": "Мой", "rules": rules})
        self.assertEqual(res["layouts"][0]["rules"][0]["name"], "Мой уровень")
        lid = res["id"]
        for taken in ("мой", " Мой  ", "Скорость", "speed", "IPv6, then IPv4"):
            e = self.err(400, "POST", "/api/gw/layouts", {"name": taken, "rules": rules})
            self.assertEqual(e["code"], "field", taken)
        self.ok("PUT", "/api/gw/layouts/" + lid, {"name": "мой", "rules": rules})     # its own name — fine
        other = self.ok("POST", "/api/gw/layouts", {"name": "Второй", "rules": rules})["id"]
        self.assertEqual(self.err(400, "PUT", "/api/gw/layouts/" + other, {"name": "МОЙ", "rules": rules})["code"],
                         "field")
