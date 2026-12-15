"""3.3.7.16 Ф9 and the store of Ф2/Ф10 — ``gw/subrecipe.py`` (the strict write, the soft read, the chain of the levels,
the title) and ``gw/templates.py`` (two schemas, ``BUILTIN``, ``copy_builtin``, ``put`` that keeps the sections of a
later version byte for byte) — handoff/SPEC-R2-3316-2026-10-30.md §4 Ф9 «Тесты», §2 п. 6, 10;
handoff/briefs/CONTRACT-3316-cfg.md §1, §7.2. On the code of 3.3.7.15 every test is red (no such module)."""

import copy
import json
import unittest

from kaskad import state
from kaskad.gw import cfg, model, policy_ops, subrecipe, templates, ugroups


def recipe(*kinds, **kw):
    out = {"v": 1, "rows": [{"kind": k, "addr": "main"} for k in kinds]}
    out.update(kw)
    return out


def node():
    """Two users, «Мама» in the group «Семья», a device each; no template, no recipe."""
    st = state.empty()
    a, b = (model.add_user(st, n)["id"] for n in ("Мама", "Папа"))
    da = model.add_device(st, a, "Телефон", access=("wg",))["id"]
    db = model.add_device(st, b, "Ноутбук", access=("wg",))["id"]
    g, _ = ugroups.add(st, "Семья", [a])
    return st, a, b, da, db, g["id"]


class ValidateTest(unittest.TestCase):
    """The write is strict (§4 Ф9 «Как»): every refusal is 400 ``field`` with ``data.field``."""

    def refused(self, rec, level="user", field="sub.rows"):
        with self.assertRaises(policy_ops.Refused) as cm:
            subrecipe.validate(rec, level)
        e = cm.exception
        self.assertEqual((e.status, e.key, e.data["field"]), (400, "field", field), str(e))
        return e

    def test_a_good_recipe_is_cleaned(self):
        got = subrecipe.validate({"title": "  Семья   дома ", "rows": [{"kind": "hy2"}, {"kind": "vless"}]}, "user")
        self.assertEqual(got, recipe("hy2", "vless", title="Семья дома"))
        self.assertEqual(subrecipe.validate({"own": recipe("awg3")}, "template"), recipe("awg3"))     # {"own": …}
        self.assertEqual(subrecipe.validate(recipe(*subrecipe.KINDS), "template")["rows"][-1]["kind"], "wg")

    def test_the_title_nfc_and_its_limit(self):
        self.assertEqual(subrecipe.validate(recipe("vless", title="Café"), "user")["title"], "Café")
        self.assertEqual(len(subrecipe.validate(recipe("vless", title="я" * 64), "user")["title"]), 64)
        self.assertNotIn("title", subrecipe.validate(recipe("vless", title="  "), "user"))           # blank: none

    def test_the_title_refused(self):
        for bad, why in (("Семья‮", "char"), ("Сем\x1bья", "char"), ("я" * 65, "long"), (5, "type"),
                         ("​", "char"), ("a|b", "char")):
            with self.subTest(bad=bad):
                e = self.refused(recipe("vless", title=bad), field="sub.title")
                self.assertEqual(e.data["reason"], why)
        self.assertIn("64", str(self.refused(recipe("vless", title="я" * 65), field="sub.title")))

    def test_a_repeated_kind(self):
        e = self.refused({"rows": [{"kind": "vless"}, {"kind": "hy2"}, {"kind": "vless"}]})
        self.assertEqual((e.data["row"], e.data["reason"]), (3, "dup"))
        self.assertIn("уже есть в рецепте", str(e))

    def test_an_address_this_release_does_not_know(self):
        """3.3.7.17 (SPEC-R4 §4.1): an address of a row is one of five — «a2» is none (tests/test_3317_recipe_addr)."""
        e = self.refused({"rows": [{"kind": "vless", "addr": "a2"}]})
        self.assertEqual(e.data["reason"], "addr")
        self.assertIn("такого нет", str(e))

    def test_the_name_of_a_row_is_the_next_release(self):
        # Сн6 (V=2): sanitized custom row name is now supported and upgrades recipe to v=2
        got = subrecipe.validate({"rows": [{"kind": "vless", "addr": "main", "name": "{user} VLESS"}]}, "user")
        self.assertEqual((got["v"], got["rows"][0]["name"]), (2, "{user} VLESS"))
        e = self.refused({"rows": [{"kind": "vless", "addr": "main", "name": "a|b"}]})
        self.assertEqual(e.data["reason"], "name_char")

    def test_unknown_fields_kinds_versions_and_sizes(self):
        self.assertEqual(self.refused({"rows": [{"kind": "vless", "port": 1}]}).data["reason"], "next")
        self.assertEqual(self.refused({"rows": [{"kind": "openvpn"}]}).data["reason"], "kind")
        self.assertEqual(self.refused({"rows": [{"kind": None}]}).data["reason"], "kind")
        self.assertEqual(self.refused({"rows": ["vless"]}).data["reason"], "type")
        self.assertEqual(self.refused({"rows": "vless"}).data["reason"], "type")
        self.assertEqual(self.refused({"rows": [{"kind": "vless"}], "addr": "a2"}, field="sub").data["reason"], "next")
        self.assertEqual(self.refused(recipe("vless", v=3), field="sub").data["reason"], "version")
        self.assertEqual(self.refused(recipe("vless", v=True), field="sub").data["reason"], "version")
        self.assertEqual(self.refused({"rows": [{"kind": "vless"}] * 13}).data["reason"], "max")
        self.assertEqual(self.refused("vless", field="sub").data["reason"], "type")
        self.assertEqual(self.refused({"rows": []}, field="sub").data["reason"], "empty")
        self.assertEqual(self.refused({}, field="sub").data["reason"], "empty")

    def test_a_group_and_a_device_have_no_own_recipe(self):
        """Сн7 (V=2): ugroup and device now allow own recipes; invalid levels like server still raise ValueError."""
        for level in ("ugroup", "device"):
            for rec in (recipe("vless"), {"title": "Телефон"}, {"own": recipe("vless")}):
                with self.subTest(level=level, rec=rec):
                    got = subrecipe.validate(rec, level=level)
                    self.assertEqual(got["v"], 2)
        with self.assertRaises(ValueError):
            subrecipe.validate(recipe("vless"), "server")

    def test_english(self):
        from kaskad.i18n import tr
        self.assertEqual(tr("gw_sub.err.dup", "en", n=2, inbound="VLESS"), "Recipe row 2: VLESS is already in the recipe.")
        self.assertIn("does not exist", tr("gw_sub.err.addr", "en", n=1, addr="a2"))


class ReadTest(unittest.TestCase):
    """The read is soft: a row of a later version is skipped with its reason, never a broken subscription."""

    def test_rows_that_do_not_act_and_why(self):
        got = subrecipe.read({"v": 2, "title": "Семья", "extra": 1,
                              "rows": [{"kind": "x9"}, {"kind": "vless", "addr": "a2"},
                                       {"kind": "hy2", "addr": "main", "name": "{user}"}, {"kind": "hy2"}, "awg2",
                                       {"kind": 7}, {"kind": "wg", "future": True}]})
        self.assertEqual(got["rows"], ["hy2", "wg"])                       # the name and unknown fields do not act
        self.assertEqual([(s["n"], s["kind"], s["why"]) for s in got["skipped"]],
                         [(1, "x9", "next_version"), (2, "vless", "next_version"), (4, "hy2", "duplicate"),
                          (5, None, "bad_row"), (6, None, "bad_row")])
        self.assertEqual((got["title"], got["ordered"]), ("Семья", True))

    def test_every_row_of_a_later_version_orders_nothing(self):
        """REV-3316-b2 З-1: ``ordered`` — only rows that act; the reasons stay in ``skipped``."""
        got = subrecipe.read({"v": 1, "rows": [{"kind": "hy2", "addr": "a2"}, {"kind": "x9"}]})
        self.assertEqual((got["rows"], got["ordered"]), ([], False))
        self.assertEqual([(s["kind"], s["why"]) for s in got["skipped"]],
                         [("hy2", "next_version"), ("x9", "next_version")])

    def test_past_twelve_rows(self):
        rows = [{"kind": k} for k in subrecipe.KINDS] * 3
        got = subrecipe.read({"rows": rows})
        self.assertEqual(got["rows"], list(subrecipe.KINDS))
        self.assertTrue(all(s["why"] in ("duplicate", "limit") for s in got["skipped"]))

    def test_not_a_recipe_and_a_bad_title(self):
        for bad in (None, [], "vless", 5):
            self.assertIsNone(subrecipe.read(bad))
        self.assertIsNone(subrecipe.read({"title": "a‮b", "rows": [{"kind": "vless"}]})["title"])
        self.assertIsNone(subrecipe.read({"title": "я" * 65})["title"])
        self.assertEqual(subrecipe.read({"title": "Только название"}),
                         {"title": "Только название", "rows": [], "pairs": [], "ordered": False, "skipped": []})


class ChainTest(unittest.TestCase):
    """``effective``: the device's template → the user's own recipe or template → the template of his group."""

    def setUp(self):
        self.st, self.a, self.b, self.da, self.db, self.g = node()
        self.t1 = templates.add(self.st, {"name": "Сначала Hysteria2", "sections": {"sub": recipe("hy2", "vless")}})
        self.t2 = templates.add(self.st, {"name": "Только AmneziaWG", "sections": {"sub": recipe("awg3", title="AWG")}})

    def dev(self, did):
        return model.get_device(self.st, did)

    def cfg(self, obj, value):
        obj.setdefault("cfg", {})["sub"] = value

    def test_no_recipe(self):
        got = subrecipe.effective(self.st, self.dev(self.da))
        self.assertEqual((got["value"], got["read"], got["src"], got["from"], got["tpl"]),
                         (None, None, "default", [{"level": "server", "id": None, "name": None}], None))
        self.assertIsNone(subrecipe.title(self.st, model.find_user(self.st, self.a)))

    def test_the_group_template(self):
        self.cfg(self.st["gateway"]["ugroups"]["items"][0], {"tpl": self.t1["id"]})
        got = subrecipe.effective(self.st, self.dev(self.da))
        self.assertEqual((got["src"], got["read"]["rows"], [f["level"] for f in got["from"]]),
                         ("tpl", ["hy2", "vless"], ["ugroup"]))                  # as cfg.effective (REV-3316-b2 З-3)
        self.assertEqual(got["tpl"], {"id": self.t1["id"], "name": "Сначала Hysteria2"})
        self.assertEqual(subrecipe.effective(self.st, self.dev(self.db))["src"], "default")   # not in the group

    def test_the_user_over_the_group_and_the_device_over_the_user(self):
        self.cfg(self.st["gateway"]["ugroups"]["items"][0], {"tpl": self.t1["id"]})
        self.cfg(model.find_user(self.st, self.a), {"own": recipe("wg", title="Мамина")})
        got = subrecipe.effective(self.st, self.dev(self.da))
        self.assertEqual((got["src"], got["read"]["rows"], [f["level"] for f in got["from"]]),
                         ("own", ["wg"], ["user"]))
        self.cfg(self.dev(self.da), {"tpl": self.t2["id"]})
        got = subrecipe.effective(self.st, self.dev(self.da))
        self.assertEqual((got["src"], got["read"]["rows"], [f["level"] for f in got["from"]]),
                         ("tpl", ["awg3"], ["device"]))

    def test_an_own_recipe_of_a_device_or_a_group_of_a_later_version_does_not_act(self):
        """Сн7 (V=2): device own recipe overrides user; group own recipe acts when user and device have none."""
        self.cfg(model.find_user(self.st, self.a), {"tpl": self.t1["id"]})
        self.cfg(self.dev(self.da), {"own": recipe("awg1")})
        got = subrecipe.effective(self.st, self.dev(self.da))
        self.assertEqual((got["src"], got["read"]["rows"], got["from"][0]["level"]), ("own", ["awg1"], "device"))
        del self.dev(self.da)["cfg"]
        del model.find_user(self.st, self.a)["cfg"]
        self.cfg(self.st["gateway"]["ugroups"]["items"][0], {"own": recipe("awg1")})
        got = subrecipe.effective(self.st, self.dev(self.da))
        self.assertEqual((got["src"], got["read"]["rows"], got["from"][0]["level"]), ("own", ["awg1"], "ugroup"))

    def card(self, did):
        return cfg.effective(self.st, "device", self.dev(did))["sub"]

    def same_as_the_card(self, got, did):
        card = self.card(did)
        self.assertEqual({k: got[k] for k in ("value", "src", "tpl", "from")},
                         {k: card[k] for k in ("value", "src", "tpl", "from")})

    def test_a_template_gone_or_without_the_section_stops_the_chain_as_the_card(self):
        """REV-3316-b2 З-3 (CONTRACT §6.2): one chain with ``cfg.effective`` — the link stops it at the device, no rows
        (the body of the device as without a recipe), the reason; the card says the same."""
        self.cfg(model.find_user(self.st, self.a), {"tpl": self.t1["id"]})
        self.cfg(self.dev(self.da), {"tpl": "t-000000"})
        got = subrecipe.effective(self.st, self.dev(self.da))
        self.assertEqual((got["read"], got["src"], got["tpl"], [f["level"] for f in got["from"]], got["skipped"]),
                         (None, "tpl", {"id": "t-000000", "name": "t-000000"}, ["device"],
                          [{"level": "device", "id": self.da, "why": "no_tpl"}]))
        self.same_as_the_card(got, self.da)
        t3 = templates.add(self.st, {"name": "Путь", "sections": {"path": {
            "route": {"via": "pool", "fail": "block"}, "rules": "all_exit", "ru_via": "direct"}}})
        self.cfg(self.dev(self.da), {"tpl": t3["id"]})
        got = subrecipe.effective(self.st, self.dev(self.da))
        self.assertEqual((got["read"], got["skipped"][0]["why"], got["tpl"]["name"]), (None, "no_section", "Путь"))
        self.same_as_the_card(got, self.da)
        self.cfg(self.dev(self.da), {"tpl": "x"})
        self.assertEqual(subrecipe.effective(self.st, self.dev(self.da))["skipped"][0]["why"], "no_tpl")
        self.same_as_the_card(subrecipe.effective(self.st, self.dev(self.da)), self.da)
        for junk in ("t-1", 5, None, {"note": 1}, []):                 # no link at all: the level above, as the card
            self.cfg(self.dev(self.da), junk)
            got = subrecipe.effective(self.st, self.dev(self.da))
            self.assertEqual(got["read"]["rows"], ["hy2", "vless"])
            self.same_as_the_card(got, self.da)
        u = model.find_user(self.st, self.a)
        self.cfg(self.st["gateway"]["ugroups"]["items"][0], {"tpl": self.t2["id"]})
        self.cfg(u, {"tpl": "t-000000"})                                # the user's link: no title above it either
        self.assertIsNone(subrecipe.title(self.st, u))
        self.cfg(u, {"own": "vless"})
        got = subrecipe.effective(self.st, self.dev(self.da))
        self.assertEqual((got["read"], got["src"], got["skipped"][-1]["why"]), (None, "own", "bad_row"))
        self.same_as_the_card(got, self.da)

    def test_the_rows_and_the_title_by_the_field(self):
        """REV-3316-b2 З-2 (SPEC §2 п. 8): a level without rows that act gives the rows of the level above
        (``no_rows``); ``from`` — the level the rows come from; the title goes up on its own."""
        u = model.find_user(self.st, self.a)
        self.cfg(self.st["gateway"]["ugroups"]["items"][0], {"tpl": self.t1["id"]})
        self.cfg(u, {"own": {"v": 1, "title": "Мамина", "rows": []}})                  # a title only
        got = subrecipe.effective(self.st, self.dev(self.da))
        self.assertEqual((got["src"], got["read"]["rows"], got["from"], got["skipped"]),
                         ("tpl", ["hy2", "vless"], [{"level": "ugroup", "id": self.g, "name": "Семья"}],
                          [{"level": "user", "id": self.a, "why": "no_rows"}]))
        self.assertEqual(subrecipe.title(self.st, u), "Мамина")
        self.cfg(u, {"own": {"v": 1, "rows": [{"kind": "wg", "addr": "a2"}]}})       # every row of a later version
        got = subrecipe.effective(self.st, self.dev(self.da))
        self.assertEqual((got["read"]["rows"], got["skipped"]),
                         (["hy2", "vless"], [{"level": "user", "id": self.a, "why": "no_rows"},
                                             {"level": "user", "n": 1, "kind": "wg", "why": "next_version"}]))
        self.cfg(u, {"own": recipe("wg")})
        t4 = templates.add(self.st, {"name": "Ноут", "sections": {"sub": {"v": 1, "title": "Ноут", "rows": []}}})
        self.cfg(self.dev(self.da), {"tpl": t4["id"]})                                # the device's: a title only
        got = subrecipe.effective(self.st, self.dev(self.da))
        self.assertEqual((got["src"], got["read"]["rows"], [f["level"] for f in got["from"]], got["skipped"]),
                         ("own", ["wg"], ["user"], [{"level": "device", "id": self.da, "why": "no_rows"}]))
        self.assertIsNone(subrecipe.title(self.st, u))                                # never the device's «Ноут»
        del u["cfg"]
        del self.st["gateway"]["ugroups"]["items"][0]["cfg"]
        got = subrecipe.effective(self.st, self.dev(self.da))                         # no rows anywhere
        self.assertEqual((got["src"], got["read"], got["from"][0]["level"]), ("default", None, "server"))

    def test_the_title(self):
        u = model.find_user(self.st, self.a)
        self.cfg(self.st["gateway"]["ugroups"]["items"][0], {"tpl": self.t2["id"]})
        self.assertEqual(subrecipe.title(self.st, u), "AWG")                     # the group's template
        self.cfg(u, {"own": recipe("wg")})
        self.assertEqual(subrecipe.title(self.st, u), "AWG")                     # by the field: none of his own
        self.cfg(u, {"own": recipe("wg", title="Мамина")})
        self.assertEqual(subrecipe.title(self.st, u), "Мамина")
        self.cfg(self.dev(self.da), {"tpl": self.t2["id"]})
        self.assertEqual(subrecipe.title(self.st, u), "Мамина")                  # never the device's

    def test_the_read_never_changes_the_state(self):
        self.cfg(model.find_user(self.st, self.a), {"own": recipe("wg", "wg", title="x")})
        before = json.dumps(self.st, sort_keys=True)
        subrecipe.effective(self.st, self.dev(self.da))
        subrecipe.title(self.st, model.find_user(self.st, self.a))
        self.assertEqual(json.dumps(self.st, sort_keys=True), before)


class TemplatesTest(unittest.TestCase):
    PATH = {"route": {"via": "pool", "fail": "block"}, "rules": "ru_direct", "ru_via": "direct"}

    def setUp(self):
        self.st = node()[0]

    def refused(self, fn, *a, **kw):
        key = kw.pop("key", "field")
        with self.assertRaises(policy_ops.Refused) as cm:
            fn(*a, **kw)
        self.assertEqual((cm.exception.status, cm.exception.key), (400, key), str(cm.exception))
        return cm.exception

    def test_no_key_no_templates(self):
        before = copy.deepcopy(self.st)
        self.assertEqual((templates.load(self.st), templates.find(self.st, "t-000001")), ([], None))
        self.assertEqual(self.st, before)

    def test_an_id_with_a_trailing_newline_does_not_act(self):
        """REV-3316-b2 П-1: ``$`` of the id let «t-abcdef\\n» act while ``find("t-abcdef")`` did not see it."""
        st = {"gateway": {"templates": {"items": [{"id": "t-abcdef\n", "name": "x", "sections": {}}]}}}
        self.assertEqual((templates.load(st), templates.find(st, "t-abcdef\n")), ([], None))

    def test_the_builtin_three(self):
        self.assertEqual([b["id"] for b in templates.BUILTIN], ["b-exits", "b-ru-direct", "b-sub-vless-awg"])
        self.assertEqual(templates.builtin("b-ru-direct")["name"], "Россия напрямую")
        self.assertEqual(templates.builtin("b-sub-vless-awg", "en")["name"], "VLESS, then AmneziaWG")
        self.assertIsNone(templates.builtin("b-none"))
        for b in templates.BUILTIN:                       # every built-in passes the strict write of its sections
            got = templates.validate_write(self.st, {"name": "x", "sections": b["sections"]})
            self.assertEqual(got["sections"], b["sections"], b["id"])
        sub = templates.builtin("b-sub-vless-awg")["sections"]["sub"]
        self.assertEqual([r["kind"] for r in sub["rows"]], ["vless", "awg3", "awg2", "awg1"])

    def test_add_find_put_remove(self):
        t = templates.add(self.st, {"name": "Семья", "sections": {"path": self.PATH, "sub": {"rows": [
            {"kind": "hy2"}]}}, "ver": "x", "direct_ok": True})
        self.assertRegex(t["id"], r"^t-[0-9a-f]{6}$")
        self.assertEqual(templates.find(self.st, t["id"])["sections"]["sub"], recipe("hy2"))
        v1 = templates.ver(templates.find(self.st, t["id"]))
        templates.put(self.st, t["id"], {"name": "Семья 2"})
        got = templates.find(self.st, t["id"])
        self.assertEqual((got["name"], sorted(got["sections"])), ("Семья 2", ["path", "sub"]))   # name only
        self.assertNotEqual(templates.ver(got), v1)
        templates.put(self.st, t["id"], {"sections": {"sub": recipe("vless")}})
        self.assertEqual(templates.find(self.st, t["id"])["sections"], {"sub": recipe("vless")})  # path went
        self.assertEqual(templates.remove(self.st, t["id"])["id"], t["id"])
        self.assertIsNone(templates.find(self.st, t["id"]))
        with self.assertRaises(policy_ops.Refused) as cm:
            templates.remove(self.st, t["id"])
        self.assertEqual((cm.exception.status, cm.exception.key, cm.exception.data),
                         (404, "gone", {"gone": True, "template": t["id"]}))

    def test_put_keeps_the_sections_of_a_later_version_byte_for_byte(self):
        t = templates.add(self.st, {"name": "Семья", "sections": {"sub": recipe("hy2")}})
        raw = self.st["gateway"]["templates"]["items"][0]
        later = {"filter": {"block": ["ads"]}, "limits": {"mbit": 50}}
        raw["sections"].update(copy.deepcopy(later))
        raw["note"] = "заметка"
        templates.put(self.st, t["id"], {"name": "Дом", "sections": {"path": self.PATH}})
        raw = self.st["gateway"]["templates"]["items"][0]
        self.assertEqual({k: raw["sections"][k] for k in later}, later)
        self.assertEqual((raw["note"], "sub" in raw["sections"], raw["sections"]["path"]), ("заметка", False, self.PATH))
        self.assertEqual(sorted(templates.public(templates.find(self.st, t["id"]))["sections"]), ["path"])

    def test_the_strict_write(self):
        for sec in ("filter", "rules", "addr", "limits", "access", "whatever"):
            e = self.refused(templates.validate_write, self.st, {"name": "x", "sections": {sec: {}}})
            self.assertEqual(e.data["field"], "sections." + sec)
            self.assertIn("в следующих выпусках", str(e))
        self.assertEqual(self.refused(templates.validate_write, self.st, {"name": "x", "mode": 1}).data["field"],
                         "mode")
        self.refused(templates.validate_write, self.st, {"name": "x", "sections": []})
        self.refused(templates.validate_write, self.st, "x")
        bad_paths = (({"route": {"via": "pool"}, "rules": "all_exit"}, "sections.path.ru_via"),
                     (dict(self.PATH, route={"via": "group:g-abcdef", "fail": "block"}), "sections.path.route"),
                     (dict(self.PATH, route="pool"), "sections.path.route"),
                     (dict(self.PATH, rules="everything"), "sections.path.rules"),
                     (dict(self.PATH, ru_via="inherit"), "sections.path.ru_via"),
                     (dict(self.PATH, ru_via="g-abcdef"), "sections.path.ru_via"),
                     (dict(self.PATH, extra=1), "sections.path"))
        for p, field in bad_paths:
            with self.subTest(path=p):
                e = self.refused(templates.validate_write, self.st, {"name": "x", "sections": {"path": p}})
                self.assertEqual(e.data["field"], field)
        e = self.refused(templates.validate_write, self.st, {"name": "x", "sections": {"sub": recipe("vless",
                                                                                                  title="a‮")}})
        self.assertEqual(e.data["field"], "sub.title")
        with self.assertRaises(Exception) as cm:
            templates.validate_write(self.st, {"name": "a‮b"})
        self.assertEqual(cm.exception.data["reason"], "char")
        with self.assertRaises(Exception):
            templates.validate_write(self.st, {"sections": {}})               # POST: the name is needed
        self.assertEqual(templates.validate_write(self.st, {"sections": None}, partial=True), {"sections": {}})

    def test_names_and_the_limit(self):
        templates.add(self.st, {"name": "Семья"})
        self.refused(templates.add, self.st, {"name": "семья"}, key="template_name_taken")
        t = templates.add(self.st, {"name": "Дача"})
        templates.put(self.st, t["id"], {"name": "дача"})                      # itself: not a duplicate
        self.refused(templates.put, self.st, t["id"], {"name": "СЕМЬЯ"}, key="template_name_taken")
        while len(templates.load(self.st)) < templates.MAX:
            templates.add(self.st, {"name": "Шаблон %d" % len(templates.load(self.st))})
        e = self.refused(templates.add, self.st, {"name": "Ещё"}, key="template_limit")
        self.assertEqual(e.data, {"max": templates.MAX})
        self.refused(templates.copy_builtin, self.st, "b-exits", key="template_limit")

    def test_copy_builtin(self):
        a = templates.copy_builtin(self.st, "b-sub-vless-awg")
        b = templates.copy_builtin(self.st, "b-sub-vless-awg")
        c = templates.copy_builtin(self.st, "b-exits", lang="en")
        self.assertEqual(a["name"], "Подписка: VLESS, затем AmneziaWG (копия)")
        self.assertTrue(b["name"].endswith(" (копия 2)") and len(b["name"]) <= 40, b["name"])
        self.assertEqual(c["name"], "All through exits (copy)")
        d = templates.copy_builtin(self.st, "b-sub-vless-awg", lang="en")             # REV-3316-b2 П-2: not cut
        self.assertEqual(d["name"], "VLESS, then AmneziaWG (copy)")
        self.assertEqual((a["from_builtin"], a["sections"]), ("b-sub-vless-awg",
                                                              templates.builtin("b-sub-vless-awg")["sections"]))
        self.assertEqual(templates.find(self.st, a["id"])["from_builtin"], "b-sub-vless-awg")
        a["sections"]["sub"]["rows"].pop()                    # a copy: the built-in in the code stays as it is
        self.assertEqual(len(templates.builtin("b-sub-vless-awg")["sections"]["sub"]["rows"]), 4)
        self.refused(templates.copy_builtin, self.st, "b-none")

    def test_the_soft_read(self):
        self.st["gateway"]["templates"] = {"items": [
            {"id": "t-aaaaaa", "name": "Первый", "sections": {"sub": recipe("vless")}, "note": "x"},
            {"id": "t-aaaaaa", "name": "Повтор"}, "мусор", {"id": "b-exits"}, {"id": "t-bbbbbb", "name": 5,
                                                                             "sections": [1]},
            {"id": "t-cccccc", "name": "Будущий", "sections": {"sub": recipe("vless"), "filter": {}},
             "from_builtin": 7}], "ver": 9}
        got = templates.load(self.st)
        self.assertEqual([(t["id"], t["name"]) for t in got], [("t-aaaaaa", "Первый"), ("t-bbbbbb", "t-bbbbbb"),
                                                               ("t-cccccc", "Будущий")])
        self.assertEqual((got[1]["sections"], got[2]["from_builtin"], got[0]["note"]), ({}, None, "x"))
        self.assertIsNone(templates.find(self.st, "b-exits"))
        templates.add(self.st, {"name": "Новый"})
        self.assertEqual(self.st["gateway"]["templates"]["ver"], 9)              # an unknown field of the box stays
        self.assertEqual(len(self.st["gateway"]["templates"]["items"]), 7)       # the junk lies as it is
        templates.remove(self.st, "t-aaaaaa")
        self.assertEqual([it.get("id") for it in self.st["gateway"]["templates"]["items"] if isinstance(it, dict)],
                         ["b-exits", "t-bbbbbb", "t-cccccc", templates.load(self.st)[-1]["id"]])


if __name__ == "__main__":
    unittest.main()
