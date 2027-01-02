"""3.3.7.16 Ф9 — the subscription by the recipe (handoff/SPEC-R2-3316-2026-10-30.md §4 Ф9 «Тесты», §2 п. 8, 9):
``panel/userpage.build_sub`` / ``build_sub_doc`` / ``sub_plan`` over the real VLESS Reality, Hysteria2, WireGuard and
AmneziaWG 2.0 of ``Sub6Case`` (tests/test_r15_sub6.py), two devices of «Мама», the IPv6 of F13.

* the guard «без рецепта — байт в байт»: ``build_sub`` of 3.3.7.15 (``git show 5b20118c``, with its helpers) over the
  same adapters gives the same body — no recipe; a recipe of another user; templates nobody is linked with; the
  group of the user without ``sub``; a title alone; with and without the IPv6 lines;
* the order of the recipe, the IPv6 lines after all of its lines (its protocols, its order, « · IPv6»), a row of a
  later version skipped, an own recipe of a device of a later version — the user's acts, a device left without rows —
  its rows as without a recipe and one line of the journal a day, ``ops.issue`` once per device × protocol;
* ``sub_plan`` — no link, uuid or key; the names of the lines in the order of the body; the reasons;
* ``profile-title`` — the title of the recipe.
On the code of 3.3.7.15 the tests of the recipe are red (no such module, the order of 3.3.7.15)."""

import ast
import base64
import json
import os
import subprocess
import time
import unittest
from unittest import mock

from kaskad import snapshot, state
from kaskad.gw import model, ops, templates, ugroups
from kaskad.panel import api as _api                                      # noqa: F401 — the routes of the panel
from kaskad.panel import routes, userpage
from kaskad.panel.routes import Request
from tests.test_r15_addr6 import REPO
from tests.test_r15_sub6 import X6, Sub6Case, name_of
from tests.test_usersub import UID1, SubCase

REV15 = "5b20118c"
OLD_FNS = ("build_sub", "_conf_lines", "_lines6", "_issue6", "_sub_kinds_of", "_sub_conf_kinds_of", "_sub_devices",
           "_conf_title", "amneziawg_link")


def old_build_sub():
    """``build_sub`` of 3.3.7.15 with the helpers it calls (``git show``) over this module's adapters, ``ops`` and
    ``state`` — the reference of «без рецепта — байт в байт». SkipTest without git or the commit."""
    try:
        src = subprocess.run(["git", "-C", REPO, "show", REV15 + ":lib/kaskad/panel/userpage.py"], capture_output=True,
                             text=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        raise unittest.SkipTest("no git")
    if src.returncode != 0:
        raise unittest.SkipTest("no commit %s" % REV15)
    fns = [n for n in ast.parse(src.stdout).body if isinstance(n, ast.FunctionDef) and n.name in OLD_FNS]
    assert sorted(f.name for f in fns) == sorted(OLD_FNS), [f.name for f in fns]
    ns = dict(userpage.__dict__)
    exec(compile(ast.Module(body=fns, type_ignores=[]), "<3.3.7.15 userpage>", "exec"), ns)
    return ns["build_sub"]


def schemes(links):
    return [l.split("://")[0] for l in links]


def rec(*kinds, **kw):
    out = {"v": 1, "rows": [{"kind": k, "addr": "main"} for k in kinds]}
    out.update(kw)
    return out


class RecipeCase(Sub6Case):
    """«Мама»: «Телефон» (VLESS, Hysteria2, WireGuard, AmneziaWG 2.0) and «Ноутбук» (VLESS, WireGuard)."""

    def setUp(self):
        super().setUp()
        self.dev2 = self.add_device(name="Ноутбук", platform="linux", access="vless,wg")["id"]
        self.ok("gw", "apply")
        st = state.load()
        self.uid = model.get_device(st, self.dev)["user"]

    def user(self):
        return model.find_user(state.load(), self.uid)

    def sub(self):
        return userpage.build_sub(self.user(), self.w.runner)[1]

    def doc(self):
        return userpage.build_sub_doc(self.user(), self.w.runner)

    def set_cfg(self, fn):
        self.edit_state(fn)

    def own(self, recipe):
        def fn(st):
            model.find_user(st, self.uid).setdefault("cfg", {})["sub"] = {"own": recipe}
        self.edit_state(fn)

    def template(self, name, recipe):
        out = {}

        def fn(st):
            out.update(templates.add(st, {"name": name, "sections": {"sub": recipe}}))
        self.edit_state(fn)
        return out["id"]

    def journal(self):
        try:
            with open(self.path("/var/log/kaskad.log"), encoding="utf-8") as f:
                return f.read()
        except OSError:
            return ""


class WithoutRecipeTest(RecipeCase):
    """The guard: no recipe acts for the user — the body of 3.3.7.15 byte for byte."""

    def same(self, note):
        old = old_build_sub()
        u = self.user()
        self.assertEqual(userpage.build_sub(u, self.w.runner), old(u, self.w.runner), note)

    def test_the_same_body_with_and_without_ipv6(self):
        self.same("no recipe")
        self.assertEqual(schemes(self.sub()), ["vless", "hysteria2", "vless", "amneziawg", "amneziawg", "amneziawg"])
        rc, _, err = self.give6(X6, "--yes")
        self.assertEqual(rc, 0, err)
        self.same("no recipe, IPv6")
        self.assertEqual(len(self.sub()), 12)

    def test_recipes_that_act_for_nobody_here(self):
        self.give6(X6, "--yes")
        tid = self.template("Сначала Hysteria2", rec("hy2", "vless", title="Семья"))
        self.edit_state(lambda st: model.add_user(st, "Папа").setdefault("cfg", {}).update(sub={"tpl": tid}))

        def group(st):
            g, _ = ugroups.add(st, "Семья", [self.uid])
            st["gateway"]["ugroups"]["items"][0]["path"] = {"route": {"via": "pool", "fail": "block"},
                                                            "rules": "all_exit", "ru_via": "direct"}
        self.edit_state(group)
        self.same("a template of another user, the group without sub")

    def test_a_title_alone_keeps_the_order(self):
        self.give6(X6, "--yes")
        before = self.sub()
        self.own({"v": 1, "title": "Семья"})
        self.same("a title alone")
        doc = self.doc()
        self.assertEqual((doc["links"], doc["title"]), (before, "Семья"))

    def test_a_recipe_whose_rows_are_all_of_a_later_version_is_none(self):
        """A paused user: no links, as before; a broken cfg — the body as now."""
        for junk in ({"own": "vless"}, {"own": None}, {"tpl": "t-000000"}, "x", {"own": {"rows": "vless"}},
                     {"own": {"v": 1, "rows": [{"kind": "hy2", "addr": "a2"}]}}):            # REV-3316-b2 З-1
            with self.subTest(junk=junk):
                self.edit_state(lambda st, j=junk: model.find_user(st, self.uid).__setitem__("cfg", {"sub": j}))
                self.same(repr(junk))


class OrderTest(RecipeCase):
    def test_hysteria2_then_vless(self):
        """Рецепт [hy2, vless] → в теле сначала hysteria2:// (3.3.7.15: vless:// первым)."""
        self.own(rec("hy2", "vless"))
        links = self.sub()
        self.assertEqual(schemes(links), ["hysteria2", "vless", "vless"])           # «Телефон», then «Ноутбук»
        self.assertIn("Телефон", name_of(links[1]))
        self.assertIn("Ноутбук", name_of(links[2]))

    def test_amneziawg_only_has_no_vless_in_ipv4_or_ipv6(self):
        """Рецепт [awg] → в теле нет vless:// ни IPv4, ни IPv6 (one device: «Ноутбук», without AmneziaWG, would get its
        rows as without a recipe — EmptyDeviceTest)."""
        self.give6(X6, "--yes")
        self.edit_state(lambda st: model.get_device(st, self.dev2).update(enabled=False))
        self.own(rec("awg2"))
        links = self.sub()
        self.assertFalse([l for l in links if l.startswith(("vless://", "hysteria2://"))], links)
        self.assertEqual([(s, "IPv6" in name_of(l)) for s, l in zip(schemes(links), links)],
                         [("amneziawg", False), ("amneziawg", True)])
        self.assertIn("AmneziaWG 2.0", name_of(links[0]))

    def test_the_ipv6_lines_after_every_recipe_line_in_its_order(self):
        self.give6(X6, "--yes")
        self.own(rec("wg", "hy2", "vless"))
        links = self.sub()
        v4 = [l for l in links if "IPv6" not in name_of(l)]
        v6 = [l for l in links if "IPv6" in name_of(l)]
        self.assertEqual(links, v4 + v6)                                           # every IPv6 line after the IPv4 ones
        self.assertEqual(schemes(v4), ["amneziawg", "hysteria2", "vless", "amneziawg", "vless"])
        self.assertEqual(schemes(v6), ["amneziawg", "hysteria2", "vless", "amneziawg", "vless"])
        for a, b in zip(v4, v6):
            self.assertEqual(name_of(b), name_of(a) + " · IPv6")
        self.assertNotIn("AmneziaWG 2.0", " ".join(name_of(l) for l in links))  # not in the recipe: not in the body

    def test_a_row_of_a_later_version_is_skipped(self):
        """state со строкой addr: "a2" → тело = тело без этой строки; в sub_plan причина."""
        self.own(rec("hy2", "wg"))
        without = self.sub()
        r = rec("hy2", "wg")
        r["rows"].insert(1, {"kind": "vless", "addr": "a2", "name": "{user}"})
        r["rows"].append({"kind": "x9"})
        self.own(r)
        self.assertEqual(self.sub(), without)
        plan = userpage.sub_plan(self.uid, self.w.runner)
        skipped = plan["devices"][0]["skipped"]
        self.assertEqual([(s["kind"], s["why"], s["text"]) for s in skipped],
                         [("vless", "next_version", "строка следующей версии"),
                          ("x9", "next_version", "строка следующей версии")])

    def test_a_recipe_whose_every_row_is_of_a_later_version_is_as_none(self):
        """REV-3316-b2 З-1 (проба p1): every row of a later version (a rollback from 3.3.7.17, a hand edit) — the body
        of 3.3.7.15 byte for byte, no line «по рецепту не осталось», the reason in ``sub_plan``."""
        userpage._EMPTY_SAID.clear()
        self.own({"v": 1, "rows": [{"kind": "hy2", "addr": "a2"}]})
        self.assertEqual(self.sub(), old_build_sub()(self.user(), self.w.runner)[1])
        self.assertEqual([l for l in self.journal().splitlines() if "по рецепту не осталось" in l], [])
        plan = userpage.sub_plan(self.uid, self.w.runner)
        self.assertFalse(plan["recipe"])
        self.assertIn(("hy2", "next_version", "строка следующей версии"),
                      [(x.get("kind"), x["why"], x["text"]) for x in plan["devices"][0]["skipped"]])
        self.assertEqual(plan["devices"][0]["src"], "default")

    def test_a_title_only_template_of_a_device_keeps_the_users_rows(self):
        """REV-3316-b2 З-2 (проба p2; SPEC §2 п. 8 — by the field): the device's template of a title only passes the
        rows of the user's recipe; ``from`` — where the rows come from; the device's title does not act."""
        self.own(rec("hy2", "vless"))
        with_user = self.sub()
        tid = self.template("Только название", {"v": 1, "title": "Ноут", "rows": []})
        self.edit_state(lambda st: model.get_device(st, self.dev).setdefault("cfg", {}).update(sub={"tpl": tid}))
        doc = self.doc()
        self.assertEqual((doc["links"], doc["title"]), (with_user, None))
        phone = userpage.sub_plan(self.uid, self.w.runner)["devices"][0]
        self.assertEqual((phone["src"], phone["from"], [(x["level"], x["why"]) for x in phone["skipped"]]),
                         ("own", [{"level": "user", "id": self.uid, "name": "Мама"}], [("device", "no_rows")]))

    def test_a_title_only_recipe_of_the_user_keeps_the_rows_of_the_group(self):
        """REV-3316-b2 З-2 (проба p3): a user who renames the subscription keeps the order of his group's template."""
        tid = self.template("Сначала AWG", rec("awg2", "wg"))
        self.edit_state(lambda st: ugroups.add(st, "Семья", [self.uid]))
        self.edit_state(lambda st: st["gateway"]["ugroups"]["items"][0].update(cfg={"sub": {"tpl": tid}}))
        by_group = self.sub()
        self.own({"v": 1, "title": "Мамина"})
        doc = self.doc()
        self.assertEqual((doc["links"], doc["title"]), (by_group, "Мамина"))
        self.assertEqual(schemes(by_group)[:3], ["amneziawg", "amneziawg", "amneziawg"])
        phone = userpage.sub_plan(self.uid, self.w.runner)["devices"][0]
        self.assertEqual(([f["level"] for f in phone["from"]], phone["tpl"]["name"], phone["skipped"][0]["why"]),
                         (["ugroup"], "Сначала AWG", "no_rows"))

    def test_an_own_recipe_of_a_device_of_a_later_version_leaves_the_users(self):
        # Сн7 (V=2): device own recipe overrides user's recipe
        self.own(rec("hy2"))
        self.edit_state(lambda st: model.get_device(st, self.dev).setdefault("cfg", {}).update(
            sub={"own": rec("wg")}))
        self.assertEqual(schemes(self.sub())[:1], ["amneziawg"])

    def test_the_device_template_over_the_user(self):
        self.own(rec("hy2", "vless"))
        tid = self.template("Ноутбуку WireGuard", rec("wg"))
        self.edit_state(lambda st: model.get_device(st, self.dev2).setdefault("cfg", {}).update(sub={"tpl": tid}))
        links = self.sub()
        self.assertEqual(schemes(links), ["hysteria2", "vless", "amneziawg"])
        self.assertIn("Ноутбук", name_of(links[2]))

    def test_the_group_template(self):
        tid = self.template("Сначала AmneziaWG", rec("awg2", "wg", "vless", "hy2", title="Семья"))
        self.edit_state(lambda st: ugroups.add(st, "Семья", [self.uid]))
        self.edit_state(lambda st: st["gateway"]["ugroups"]["items"][0].update(cfg={"sub": {"tpl": tid}}))
        doc = self.doc()
        self.assertEqual(schemes(doc["links"]), ["amneziawg", "amneziawg", "vless", "hysteria2", "amneziawg", "vless"])
        self.assertEqual(doc["title"], "Семья")

    def test_one_issue_per_device_and_protocol(self):
        self.own(rec("hy2", "vless", "wg", "awg2"))
        seen = []
        real = ops.issue
        with mock.patch.object(ops, "issue", lambda *a, **kw: seen.append((a[1], kw.get("inbound"), kw.get("host")))
                               or real(*a, **kw)):
            self.sub()
        self.assertEqual(sorted(seen), sorted(set(seen)))
        self.assertEqual(sorted(seen), sorted([(self.dev, k, None) for k in ("hy2", "vless", "wg", "awg2")] +
                                              [(self.dev2, k, None) for k in ("vless", "wg")]))
        self.assertFalse(any(m for _, _, m in seen))                               # never a mark of an issue


class EmptyDeviceTest(RecipeCase):
    """§2 п. 9: a device the recipe leaves without any line — its rows as without a recipe + the journal, once a day."""

    def test_its_rows_as_without_a_recipe_and_one_line_a_day(self):
        self.own(rec("awg3", "hy2"))                     # «Ноутбук»: no AmneziaWG 3.1 (not installed), no Hysteria2
        userpage._EMPTY_SAID.clear()
        now = [1000000.0]
        with mock.patch.object(time, "time", lambda: now[0]):
            first = self.sub()
            self.sub()
        lines = [l for l in self.journal().splitlines() if "по рецепту не осталось" in l]
        self.assertEqual(len(lines), 1, lines)
        self.assertIn(self.dev2, lines[0])
        self.assertIn("протокол выключен", lines[0])
        self.assertIn("нет доступа к протоколу", lines[0])
        laptop = [l for l in first if "Ноутбук" in name_of(l)]
        self.assertEqual(schemes(laptop), ["vless", "amneziawg"])                  # as without a recipe
        self.assertEqual(schemes(first)[:1], ["hysteria2"])                        # «Телефон» by the recipe
        now[0] += userpage.RECIPE_EMPTY_EVERY
        with mock.patch.object(time, "time", lambda: now[0]):
            self.sub()
        self.assertEqual(len([l for l in self.journal().splitlines() if "по рецепту не осталось" in l]), 2)

    def test_a_key_not_ready(self):
        self.own(rec("wg"))
        real = ops.issue

        def issue(*a, **kw):
            if kw.get("inbound") == "wg":
                from kaskad.errors import KaskadError
                raise KaskadError("ключ ещё не готов")
            return real(*a, **kw)
        with mock.patch.object(ops, "issue", issue):
            links = self.sub()
            plan = userpage.sub_plan(self.uid, self.w.runner)
        self.assertEqual(schemes(links), ["vless", "hysteria2", "amneziawg", "vless"])    # both: as without one
        self.assertEqual([(r["kind"], r["why"]) for r in plan["devices"][0]["rows"]], [("wg", "not_ready")])
        self.assertTrue(plan["devices"][0]["fallback"])
        self.assertEqual(plan["devices"][0]["rows"][0]["text"], "ключ ещё не готов")

    def test_a_recipe_never_breaks_the_subscription(self):
        self.own(rec("hy2"))
        before = old_build_sub()(self.user(), self.w.runner)[1]
        from kaskad.gw import subrecipe
        with mock.patch.object(subrecipe, "effective", mock.Mock(side_effect=RuntimeError("x"))):
            self.assertEqual(self.sub(), before)
            plan = userpage.sub_plan(self.uid, self.w.runner)
        self.assertEqual((plan["devices"][0]["src"], plan["devices"][0]["from"]),
                         ("default", [{"level": "server", "id": None, "name": None}]))     # as the card says it
        self.assertIn("рецепт подписки не прочитан (RuntimeError) — отдана подписка без рецепта", self.journal())


class PlanTest(RecipeCase):
    def secrets_of(self):
        st = state.load()
        out = []
        for d in model.devices(st, user=self.uid):
            for kind in ("vless", "hy2"):
                for it in ops.issue(self.w.runner, d["id"], inbound=kind, where="page", mark=False)["items"] \
                        if kind in d["access"] else []:
                    if it["format"] == "link":
                        out.append(it["body"].split("://", 1)[1].split("@", 1)[0])    # uuid / the password
        return [s for s in out if s]

    def test_no_secret_and_the_names_in_the_order_of_the_body(self):
        self.give6(X6, "--yes")
        for recipe in (None, rec("wg", "hy2", "vless", title="Семья")):
            with self.subTest(recipe=recipe):
                if recipe:
                    self.own(recipe)
                plan = userpage.sub_plan(self.uid, self.w.runner)
                text = json.dumps(plan, ensure_ascii=False)
                for bad in ("vless://", "hysteria2://", "amneziawg://", "PrivateKey", "[Interface]"):
                    self.assertNotIn(bad, text)
                for s in self.secrets_of():
                    self.assertNotIn(s, text)
                self.assertEqual([l["name"] for l in plan["lines"]], [name_of(l) for l in self.sub()])
                self.assertEqual([l["ipv6"] for l in plan["lines"]], ["IPv6" in name_of(l) for l in self.sub()])
                self.assertEqual(plan["recipe"], bool(recipe))
        self.assertEqual(plan["title"], "Семья")
        self.assertEqual(plan["devices"][0]["src"], "own")
        self.assertEqual(plan["devices"][0]["from"], [{"level": "user", "id": self.uid, "name": "Мама"}])

    def test_the_reasons(self):
        self.own(rec("awg3", "hy2", "wg"))
        plan = userpage.sub_plan(self.uid, self.w.runner)
        laptop = [d for d in plan["devices"] if d["id"] == self.dev2][0]
        self.assertEqual([(r["kind"], r["why"], r["ok"]) for r in laptop["rows"]],
                         [("awg3", "off", False), ("hy2", "no_access", False), ("wg", None, True)])
        self.assertFalse(laptop["fallback"])
        self.assertEqual(laptop["rows"][1]["text"], "нет доступа к протоколу")
        self.assertEqual(laptop["rows"][0]["inbound"], "AmneziaWG 3.1")

    def test_a_paused_user_and_no_user(self):
        self.edit_state(lambda st: model.find_user(st, self.uid).update(enabled=False))
        plan = userpage.sub_plan(self.uid, self.w.runner)
        self.assertEqual((plan["lines"], plan["user"]["enabled"]), ([], False))
        with self.assertRaises(model.NotFound):
            userpage.sub_plan("u-0000dead", self.w.runner)


class OneChainTest(RecipeCase):
    """REV-3316-b2 З-3 (CONTRACT §6.2): the card «откуда» (``GET /api/gw/cfg/device/<id>`` → ``sub``) and the
    subscription (``sub_plan``, the body) read one chain: the same ``src``, ``tpl``, ``from`` for every device."""

    def card(self, did):
        snapshot.forget()
        path_ = "/api/gw/cfg/device/" + did
        r, m = routes.find("GET", path_)
        return json.loads(r.handler(Request("GET", path_, query={}, body=b"", match=m)).body)["sub"]

    def agree(self, note):
        plan = userpage.sub_plan(self.uid, self.w.runner)
        for d in plan["devices"]:
            card = self.card(d["id"])
            self.assertEqual({k: d[k] for k in ("src", "tpl", "from")}, {k: card[k] for k in ("src", "tpl", "from")},
                             "%s: %s" % (note, d["name"]))
        return plan

    def test_a_link_to_a_template_that_is_gone(self):
        """The device's link to a template that is gone stops both at the device: the card «из шаблона», the body of
        the device as without a recipe (here the only device — byte for byte), the reason in ``sub_plan``."""
        self.edit_state(lambda st: model.get_device(st, self.dev2).update(enabled=False))
        self.own(rec("hy2"))
        self.edit_state(lambda st: model.get_device(st, self.dev).setdefault("cfg", {}).update(
            sub={"tpl": "t-00dead"}))
        plan = self.agree("a template gone")
        phone = plan["devices"][0]
        self.assertEqual((phone["src"], phone["tpl"], [f["level"] for f in phone["from"]]),
                         ("tpl", {"id": "t-00dead", "name": "t-00dead"}, ["device"]))
        self.assertEqual([(x["level"], x["why"], x["text"]) for x in phone["skipped"]],
                         [("device", "no_tpl", "шаблона уже нет")])
        self.assertEqual(self.sub(), old_build_sub()(self.user(), self.w.runner)[1])

    def test_every_level(self):
        self.agree("no recipe")
        tg = self.template("Группе", rec("awg2", "wg"))
        self.edit_state(lambda st: ugroups.add(st, "Семья", [self.uid]))
        self.edit_state(lambda st: st["gateway"]["ugroups"]["items"][0].update(cfg={"sub": {"tpl": tg}}))
        self.assertEqual([f["level"] for f in self.agree("the group's")["devices"][0]["from"]], ["ugroup"])
        self.own(rec("hy2"))
        self.agree("the user's own")
        td = self.template("Ноутбуку", rec("wg"))
        self.edit_state(lambda st: model.get_device(st, self.dev2).setdefault("cfg", {}).update(sub={"tpl": td}))
        plan = self.agree("the device's")
        self.assertEqual([d["src"] for d in plan["devices"]], ["own", "tpl"])
        self.edit_state(lambda st: model.find_user(st, self.uid)["cfg"].update(sub={"tpl": "t-00dead"}))
        plan = self.agree("the user's link gone")
        self.assertEqual([(d["src"], d["from"][0]["level"]) for d in plan["devices"]], [("tpl", "user"),
                                                                                       ("tpl", "device")])


class TitleHeaderTest(SubCase):
    def test_profile_title_from_the_recipe(self):
        tok = self.sub_token()
        title = lambda r: base64.b64decode(r.headers["profile-title"][7:]).decode("utf-8")    # noqa: E731
        self.assertTrue(title(self.sub(tok)).startswith("goKaskad K-3 · "))
        with state.locked():
            st = state.load()
            model.find_user(st, UID1)["cfg"] = {"sub": {"own": {"v": 1, "title": "Семья · дом", "rows": []}}}
            state.save(st)
        self.assertEqual(title(self.sub(tok)), "Семья · дом")
        with state.locked():
            st = state.load()
            model.find_user(st, UID1)["cfg"] = {"sub": {"own": {"v": 1, "title": "x‮y", "rows": []}}}
            state.save(st)
        self.assertTrue(title(self.sub(tok)).startswith("goKaskad K-3 · "))      # a bad title is no title


if __name__ == "__main__":
    unittest.main()
