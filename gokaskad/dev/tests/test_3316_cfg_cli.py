"""3.3.7.16 Ф14 (В1) — CLI and MCP where the ground is merged (handoff/SPEC-R2-3316-2026-10-30.md Ф14;
handoff/briefs/CONTRACT-3316-cfg.md §5, §7): ``gw ugroup list|show``, ``gw template list|show``, ``page sub-plan``
and the MCP tools ``ugroups_list``, ``templates_list``, ``template_show``, ``sub_plan`` — read only.

* the JSON of the CLI is the shape of the API (one shape for the panel, CLI and MCP): a group as GET /api/gw/ugroups,
  a template as CONTRACT §7.1 (``issued`` comes with А4), ``sub-plan`` as ``userpage.sub_plan``;
* the texts RU and EN, numbers n = 1, 2, 5, 21; a name of a user, group or template is data (printed as is);
* the MCP contract: the tools exist, read only, map to their commands, a bad template id never reaches kaskadctl.

В2 (after А2): ``gw cfg show <level>:<ref>`` and MCP ``cfg_show`` — the JSON is ``GET /api/gw/cfg/<level>/<id>``, the
text names where each field comes from (CONTRACT §6.1) and a broken link; a group in ``gw ugroup list|show`` is the
row of the API with ``path``/``sub`` (REV-3316-b3-v1: the path of the group is shown); a link to a recipe that is not
there reads «как без рецепта — …», never «из шаблона «…»» first (REV-3316-b3-v1 П-1). After А4: ``gw user|device route
… inherit`` past the exits — the refusal 409 ``direct_ok`` in words (CONTRACT §10 п. 6; a guard of the surface — the
rule is of ``ops``).

В3: the refusal names the devices and the flag ``--direct-ok`` (RU/EN), with the flag the route is written and the
journal says the consent; a device too (REV-3316-v2 П-4); ``gw template list|show --json`` is the API whole, ``issued``
too (REV-3316-v2 З-1); MCP ``user_route``/``device_route`` take ``direct_ok`` (the writes ``template_issue``/
``template_unlink`` — ``tests/test_3316_cfg_cli_write.py``).

On the code before В1 every test is red: no commands ``ugroup``/``template``/``sub-plan``, no tools."""

import contextlib
import io
import json
import os

import re

from kaskad import cli, errors, snapshot, state
from kaskad.gw import cfg, cli_cfg, model, templates, ugroups
from kaskad.i18n import trn, use_lang
from kaskad.panel import api as _api                                      # noqa: F401 — the routes of the panel
from kaskad.panel import routes, userpage, userpage_cli
from kaskad.panel.routes import Request
from tests.helpers import RootCase
from tests.test_3316_sub_recipe import RecipeCase, rec
from tests.test_mcp import ACTIONS, TOOLS, McpCase, call

PATH = {"route": {"via": "pool", "fail": "direct"}, "rules": "ru_direct", "ru_via": "direct"}


def run_cli(*argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            rc = cli.main(list(argv))
        except SystemExit as e:
            rc = e.code
    return rc, out.getvalue(), err.getvalue()


class CliCase(RootCase):
    def setUp(self):
        super().setUp()
        st = state.empty()
        self.uids = [model.add_user(st, n)["id"] for n in ("Аня", "Борис", "Вера")]
        self.g1, _ = ugroups.add(st, "Семья", self.uids[:2])
        self.g2, _ = ugroups.add(st, "Дети", [])
        self.t1 = templates.add(st, {"name": "Дом", "sections": {"path": PATH, "sub": rec("vless", "awg3", title="Дом")}})
        st["gateway"]["templates"]["items"][0]["sections"]["sub"]["rows"].append({"kind": "vless9", "addr": "main"})
        self.t2 = templates.copy_builtin(st, "b-exits")
        state.save(st)

    def json_of(self, *argv):
        rc, out, err = run_cli(*(argv + ("--json",)))
        self.assertEqual(rc, 0, out + err)
        self.assertEqual(len(out.strip().splitlines()), 1, out)
        return json.loads(out)

    def api(self, path):
        snapshot.forget()
        r, m = routes.find("GET", path)
        return json.loads(r.handler(Request("GET", path, query={}, body=b"", match=m)).body)


class UgroupTest(CliCase):
    def test_list_is_the_shape_of_the_api(self):
        doc = self.json_of("gw", "ugroup", "list")
        api = self.api("/api/gw/ugroups")
        self.assertEqual(doc["max"], api["max"])
        self.assertEqual([g["id"] for g in doc["items"]], [g["id"] for g in api["items"]])
        for mine in doc["items"]:
            self.assertEqual(sorted(mine), ["id", "name", "path", "sub", "users", "ver"])
        self.assertEqual(doc["items"], api["items"])                       # В2: the whole row, path/sub too (А2)
        self.assertEqual(doc["items"][0]["ver"], ugroups.ver(ugroups.find(state.load(), self.g1["id"])))

    def test_text_ru_en(self):
        rc, out, _ = run_cli("gw", "ugroup", "list")
        self.assertEqual(rc, 0)
        self.assertIn("Группы пользователей: 2 из 50", out)
        self.assertIn("%s  Семья · 2 пользователя: Аня, Борис" % self.g1["id"], out)
        self.assertIn("%s  Дети · без пользователей" % self.g2["id"], out)
        with use_lang("en"):
            rc, out, _ = run_cli("gw", "ugroup", "list")
        self.assertIn("Groups of users: 2 of 50", out)
        self.assertIn("Семья · 2 users: Аня, Борис", out)

    def test_counts(self):
        names = dict(("u-%08d" % i, "П%d" % i) for i in range(21))
        for n, ru, en in ((1, "1 пользователь", "1 user"), (2, "2 пользователя", "2 users"),
                          (5, "5 пользователей", "5 users"), (21, "21 пользователь", "21 users")):
            g = {"users": ["u-%08d" % i for i in range(n)]}
            text = cli_cfg._members_text(g, names)
            self.assertTrue(text.startswith(ru + ": П0"), text)
            self.assertEqual(text.endswith(", …"), n > 3, text)
            with use_lang("en"):
                self.assertTrue(cli_cfg._members_text(g, names).startswith(en + ": "))

    def test_show_by_id_or_name_and_none(self):
        a = self.json_of("gw", "ugroup", "show", self.g1["id"])
        b = self.json_of("gw", "ugroup", "show", "СЕМЬЯ")                     # names.same, as the panel
        self.assertEqual(a, b)
        api = self.api("/api/gw/ugroups/" + self.g1["id"])                     # since А2 the API adds path/sub (Ф2)
        self.assertEqual(a["ugroup"], api)                                     # В2: the CLI gives them too
        self.assertEqual(a["members"], [{"id": self.uids[0], "name": "Аня"}, {"id": self.uids[1], "name": "Борис"}])
        rc, out, _ = run_cli("gw", "ugroup", "show", self.g1["id"])
        self.assertEqual(out.splitlines()[0], "Группа «Семья» (%s) · 2 пользователя" % self.g1["id"])
        self.assertIn("Куда: pool (как по умолчанию)", out.splitlines())                          # the path of the group
        self.assertIn("Подписка: строки как без рецепта (как по умолчанию)", out.splitlines())
        rc, out, err = run_cli("gw", "ugroup", "show", "Никто", "--json")
        self.assertNotEqual(rc, 0)
        doc = json.loads(out)
        self.assertFalse(doc["ok"])
        self.assertIn("kaskadctl gw ugroup list", doc["error"])

    def test_no_groups_no_key_written(self):
        st = state.empty()
        state.save(st)
        doc = self.json_of("gw", "ugroup", "list")
        self.assertEqual(doc, {"ok": True, "items": [], "max": 50})
        self.assertNotIn("ugroups", state.load().get("gateway", {}))         # a read writes nothing
        rc, out, _ = run_cli("gw", "ugroup", "list")
        self.assertIn("Групп пользователей нет", out)


class TemplateTest(CliCase):
    def test_list_shape(self):
        doc = self.json_of("gw", "template", "list")
        self.assertEqual(doc["max"], templates.MAX)
        st = state.load()
        self.assertEqual([t["id"] for t in doc["items"]], [self.t1["id"], self.t2["id"]])
        for t in doc["items"]:
            self.assertEqual(sorted(t), ["from_builtin", "id", "issued", "name", "sections", "ver"])
            self.assertEqual(t["ver"], templates.ver(templates.find(st, t["id"])))
        self.assertEqual(doc["items"][1]["from_builtin"], "b-exits")
        self.assertEqual([b["id"] for b in doc["builtin"]], ["b-exits", "b-ru-direct", "b-sub-vless-awg"])
        api = self.api("/api/gw/templates")
        self.assertEqual((doc["items"], doc["builtin"], doc["max"]), (api["items"], api["builtin"], api["max"]))
        with use_lang("en"):
            en = self.json_of("gw", "template", "list")
        self.assertEqual(en["builtin"][0]["name"], "All through exits")

    def test_issued_is_the_api_whole(self):
        """REV-3316-v2 З-1: to whom a template is given — ``issued`` of the API (``cfg.issued``), in the list and in
        ``show``, the whole document equal to GET /api/gw/templates[/<id>]; the text says it."""
        st = state.load()
        cfg.put(st, "ugroup", self.g1["id"], "path", tpl=self.t1["id"])
        cfg.put(st, "user", self.uids[2], "sub", tpl=self.t1["id"])
        cfg.compile(st)
        state.save(st)
        doc = self.json_of("gw", "template", "list")
        api = self.api("/api/gw/templates")
        self.assertEqual(doc["items"], api["items"])
        self.assertEqual(doc["builtin"], api["builtin"])
        given = doc["items"][0]["issued"]
        self.assertEqual(sorted((x["level"], x["id"], tuple(x["sections"])) for x in given),
                         [("ugroup", self.g1["id"], ("path",)), ("user", self.uids[2], ("sub",))])
        self.assertEqual(doc["items"][1]["issued"], [])
        for tid in (self.t1["id"], self.t2["id"], "b-exits"):
            self.assertEqual(self.json_of("gw", "template", "show", tid)["template"], self.api("/api/gw/templates/" + tid),
                             tid)
        rc, out, _ = run_cli("gw", "template", "list")
        self.assertIn("%s  Дом · путь трафика, подписка · выдан: группа «Семья», «Вера»" % self.t1["id"], out.splitlines())
        self.assertIn("%s  Всё через выходы (копия) · путь трафика · не выдан" % self.t2["id"], out.splitlines())
        rc, out, _ = run_cli("gw", "template", "show", self.t1["id"])
        self.assertIn("Шаблон выдан: группа «Семья», «Вера».", out.splitlines())
        with use_lang("en"):
            rc, out, _ = run_cli("gw", "template", "show", self.t1["id"])
        self.assertIn("Template given to: group “Семья”, “Вера”.", out.splitlines())

    def test_a_section_of_a_later_version_is_not_shown(self):
        st = state.load()
        st["gateway"]["templates"]["items"][0]["sections"]["filter"] = {"later": True}
        state.save(st)
        doc = self.json_of("gw", "template", "show", self.t1["id"])
        self.assertEqual(sorted(doc["template"]["sections"]), ["path", "sub"])
        self.assertIn("filter", state.load()["gateway"]["templates"]["items"][0]["sections"])   # kept as it is

    def test_show_text_ru_en(self):
        rc, out, _ = run_cli("gw", "template", "show", self.t1["id"])
        self.assertEqual(rc, 0)
        lines = out.splitlines()
        self.assertEqual(lines[0], "Шаблон «Дом» (%s)" % self.t1["id"])
        self.assertIn("Куда: pool, при отказе — напрямую", lines)
        self.assertIn("Профиль: Россия напрямую; российские сайты — напрямую с сервера", lines)
        self.assertIn("Подписка: VLESS, AmneziaWG 3.1", lines)
        self.assertIn("Название подписки в приложении: «Дом»", lines)
        self.assertIn("  строка 3 (vless9) не действует: строка следующей версии", lines)
        with use_lang("en"):
            rc, out, _ = run_cli("gw", "template", "show", self.t1["id"])
        self.assertIn("Where: pool, direct on failure", out)
        self.assertIn("Profile: Russian sites direct — directly from the server", out)
        self.assertIn("  line 3 (vless9) does not act: a row of a later version", out)

    def test_builtin_and_copy(self):
        doc = self.json_of("gw", "template", "show", "b-sub-vless-awg")
        t = doc["template"]
        self.assertEqual((t["id"], t["from_builtin"], sorted(t["sections"])), ("b-sub-vless-awg", None, ["sub"]))
        self.assertEqual(t["ver"], cli_cfg.builtin_ver("b-sub-vless-awg"))
        with use_lang("en"):
            self.assertEqual(self.json_of("gw", "template", "show", "b-sub-vless-awg")["template"]["ver"], t["ver"])
        rc, out, _ = run_cli("gw", "template", "show", self.t2["id"])
        self.assertIn("Сделан из встроенного «Всё через выходы»", out)
        self.assertIn("Профиль: всё через выход", out)
        self.assertIn("Подписка: не задана", out)
        for bad in ("t-000000", "b-nope", "--x"):
            rc, out, err = run_cli("gw", "template", "show", bad, "--json")
            self.assertNotEqual(rc, 0, bad)


class SubPlanCliTest(RecipeCase):
    def test_json_is_sub_plan_and_text_has_no_secret(self):
        self.own(rec("wg", "vless", title="Семья"))
        rc, out, err = self.run_cli("page", "sub-plan", self.uid, "--json")
        self.assertEqual(rc, 0, out + err)
        doc = json.loads(out)
        self.assertEqual(doc, dict(userpage.sub_plan(self.uid, self.w.runner), ok=True))
        rc, text, _ = self.run_cli("page", "sub-plan", "Мама")
        self.assertEqual(rc, 0)
        for bad in ("vless://", "hysteria2://", "amneziawg://", "PrivateKey"):
            self.assertNotIn(bad, text)
        lines = text.splitlines()
        self.assertEqual(lines[:3], ["Подписка «Мама» — как увидит приложение", "Название: «Семья»", "Порядок строк: по рецепту"])
        self.assertGreaterEqual(len(doc["lines"]), 2)
        self.assertIn("Строки — %s:" % trn("gw_cfgcli.plan.lines_n", len(doc["lines"])), lines)
        self.assertTrue(any(l.startswith("  1. %s — " % doc["lines"][0]["name"]) for l in lines), text)
        self.assertIn("Ноутбук: свой рецепт пользователя", lines)
        self.assertNotIn("{", text)                                           # every placeholder filled

    def test_paused_and_reasons_text(self):
        self.own(rec("awg3", "hy2", "wg"))
        rc, text, _ = self.run_cli("page", "sub-plan", self.uid)
        self.assertIn("    AmneziaWG 3.1 — строки нет: протокол выключен", text)
        self.assertIn("    Hysteria2 — строки нет: нет доступа к протоколу", text)
        self.edit_state(lambda st: model.find_user(st, self.uid).update(enabled=False))
        rc, text, _ = self.run_cli("page", "sub-plan", self.uid)
        self.assertEqual(text.splitlines(), ["Подписка «Мама» — как увидит приложение",
                                             "Пользователь на паузе — подписка пустая."])
        rc, out, _ = self.run_cli("page", "sub-plan", "u-0000dead", "--json")
        self.assertNotEqual(rc, 0)


class CfgCase(CliCase):
    """«Семья» (Аня, Борис) — its own path; «Дети» (Вера) — linked to the template «Дом» that is deleted then; devices:
    «Телефон» of Аня without a route, «Ноутбук» of Борис with his own; Борис has his own «Куда»."""

    OWN = {"route": {"via": "block", "fail": "block"}, "rules": "all_exit", "ru_via": "direct"}

    def setUp(self):
        super().setUp()
        st = state.load()
        g1 = ugroups.find(st, self.g1["id"])
        cfg.put(st, "ugroup", g1["id"], "path", value=self.OWN)
        ugroups.set_members(st, self.g2["id"], [self.uids[2]])
        cfg.put(st, "ugroup", self.g2["id"], "path", tpl=self.t1["id"])
        cfg.put(st, "ugroup", self.g2["id"], "sub", tpl=self.t1["id"])
        self.dev1 = model.add_device(st, self.uids[0], "Телефон")["id"]
        self.dev2 = model.add_device(st, self.uids[1], "Ноутбук", route=model.parse_route("direct", "block"))["id"]
        model.set_route(model.find_user(st, self.uids[1]), "pool", "direct", st=st)
        cfg.compile(st)
        state.save(st)

    def drop_template(self):
        st = state.load()
        st["gateway"]["templates"]["items"] = [t for t in st["gateway"]["templates"]["items"] if t["id"] != self.t1["id"]]
        cfg.compile(st)
        state.save(st)


class CfgShowTest(CfgCase):
    def test_json_is_the_get_of_the_api(self):
        for level, ref, path in (("device", self.dev1, "device/" + self.dev1), ("user", "Аня", "user/" + self.uids[0]),
                                 ("ugroup", "Семья", "ugroup/" + self.g1["id"])):
            doc = self.json_of("gw", "cfg", "show", "%s:%s" % (level, ref))
            self.assertIs(doc.pop("ok"), True)
            self.assertEqual(doc, self.api("/api/gw/cfg/" + path), level)
            self.assertEqual(doc, cfg.show(state.load(), level, cfg.find_level(state.load(), level, doc["id"])))
        self.assertEqual(self.json_of("gw", "cfg", "show", self.dev1)["id"], self.dev1)      # a bare id names its level
        self.assertEqual(self.json_of("gw", "cfg", "show", self.g1["id"])["level"], "ugroup")

    def test_text_names_where_each_field_comes_from(self):
        rc, out, _ = run_cli("gw", "cfg", "show", "device:Телефон")
        self.assertEqual(rc, 0, out)
        lines = out.splitlines()
        self.assertEqual(lines[0], "Устройство «Телефон» (%s) · пользователь «Аня»" % self.dev1)
        self.assertIn("Куда: block (через группу «Семья» · у пользователя «Аня»)", lines)
        self.assertIn("Профиль: всё через выход (через группу «Семья» · у пользователя «Аня»)", lines)
        self.assertIn("Подписка: строки как без рецепта (как по умолчанию)", lines)
        rc, out, _ = run_cli("gw", "cfg", "show", "device:Ноутбук")
        self.assertIn("Куда: direct (своё)", out.splitlines())
        rc, out, _ = run_cli("gw", "cfg", "show", "user:Борис")
        self.assertIn("Куда: pool, при отказе — напрямую (своё)", out.splitlines())
        rc, out, _ = run_cli("gw", "cfg", "show", "ugroup:Дети")
        lines = out.splitlines()
        self.assertEqual(lines[0], "Группа «Дети» (%s)" % self.g2["id"])
        self.assertIn("Куда: pool, при отказе — напрямую (из шаблона «Дом»)", lines)   # no « · через группу» of itself
        self.assertIn("Подписка: VLESS, AmneziaWG 3.1 (из шаблона «Дом»)", lines)

    def test_the_name_of_the_subscription_and_where_it_comes_from(self):
        """В3 (R-3316-v2 «С А4»): the card's ``sub.title`` (CONTRACT §10 п. 1: from the user up) is printed with where
        it comes from; none — no line."""
        rc, out, _ = run_cli("gw", "cfg", "show", "user:Вера")
        self.assertIn("Название подписки: «Дом» (из шаблона «Дом» · через группу «Дети»)", out.splitlines())
        rc, out, _ = run_cli("gw", "cfg", "show", "ugroup:Дети")
        self.assertIn("Название подписки: «Дом» (из шаблона «Дом»)", out.splitlines())
        rc, out, _ = run_cli("gw", "cfg", "show", "user:Аня")
        self.assertFalse([x for x in out.splitlines() if x.startswith("Название подписки")], out)
        with use_lang("en"):
            rc, out, _ = run_cli("gw", "cfg", "show", "user:Вера")
        self.assertIn("Subscription name: “Дом” (from the template “Дом” · through the group “Дети”)", out.splitlines())

    def test_a_broken_link_blocks_and_says_so(self):
        self.drop_template()
        rc, out, _ = run_cli("gw", "cfg", "show", "user:Вера")
        lines = out.splitlines()
        tid = self.t1["id"]
        self.assertIn("Куда: block (из шаблона «%s» · через группу «Дети»)" % tid, lines)
        self.assertIn("  заблокировано: шаблона %s больше нет — выберите путь заново" % tid, lines)
        sub = [x for x in lines if x.startswith("Подписка: ")]
        self.assertEqual(sub, ["Подписка: строки как без рецепта (как без рецепта — шаблона «%s» нет · через группу «Дети»)"
                               % tid])                                         # П-1: not «из шаблона» first
        with use_lang("en"):
            rc, out, _ = run_cli("gw", "cfg", "show", "user:Вера")
        self.assertIn("  blocked: template %s is gone — choose the path again" % tid, out.splitlines())
        self.assertIn("(as without a recipe — the template “%s” is gone · through the group “Дети”)" % tid, out)

    def test_english_has_no_russian_but_the_names(self):
        for target in ("device:Телефон", "user:Борис", "ugroup:Дети", "ugroup:Семья"):
            with use_lang("en"):
                rc, out, _ = run_cli("gw", "cfg", "show", target)
            self.assertEqual(rc, 0, out)
            rest = out
            for name in ("Телефон", "Ноутбук", "Аня", "Борис", "Вера", "Семья", "Дети", "Дом"):
                rest = rest.replace(name, "")
            self.assertIsNone(re.search("[А-Яа-яЁё]", rest), out)
            self.assertNotIn("{", out)

    def test_bad_targets(self):
        for bad in ("Телефон", "host:x", "user:", "u-123", "ug-12345"):
            rc, out, err = run_cli("gw", "cfg", "show", bad, "--json")
            self.assertEqual(rc, errors.USAGE, bad)
            self.assertIn("device:d-1a2b3c4d", json.loads(out)["error"], bad)
        rc, out, _ = run_cli("gw", "cfg", "show", "device:Никто", "--json")
        self.assertNotEqual(rc, 0)
        self.assertFalse(json.loads(out)["ok"])
        rc, out, _ = run_cli("gw", "cfg", "show", "ugroup:Никто", "--json")
        self.assertIn("kaskadctl gw ugroup list", json.loads(out)["error"])
        self.assertEqual(cli_cfg.parse_target("ugroup:ug-1a2b3c"), ("ugroup", "ug-1a2b3c"))
        self.assertEqual(cli_cfg.parse_target("d-1a2b3c4d"), ("device", "d-1a2b3c4d"))

    def test_a_read_writes_nothing(self):
        before = json.dumps(state.load(), sort_keys=True)
        for target in ("device:Телефон", "ugroup:Дети", "user:Вера"):
            self.json_of("gw", "cfg", "show", target)
        self.assertEqual(json.dumps(state.load(), sort_keys=True), before)


class RouteDirectOkTest(CfgCase):
    """CONTRACT §10 п. 6 (А4): «inherit» of the old writer ``gw user|device route`` that sends a device past the exits
    more than before — 409 ``direct_ok``: the CLI says it in words with the devices and the flag (RU/EN), the JSON
    carries the list, exit 3, nothing is written; with ``--direct-ok`` (В3) — written, the journal says the consent."""

    def setUp(self):
        super().setUp()
        st = state.load()
        cfg.put(st, "ugroup", self.g1["id"], "path", value={"route": {"via": "direct", "fail": "block"},
                                                             "rules": "all_exit", "ru_via": "direct"})
        cfg.compile(st)
        state.save(st)
        rc, out, err = run_cli("gw", "user", "route", "Аня", "pool", "--fail", "block")       # her own: through the exits
        self.assertEqual(rc, 0, out + err)

    def test_inherit_past_the_exits_is_refused_in_words(self):
        before = json.dumps(state.load(), sort_keys=True)
        rc, out, err = run_cli("gw", "user", "route", "Аня", "inherit")
        self.assertEqual((rc, out), (errors.CONFLICT, ""))
        self.assertIn("1 устройство пойдёт мимо выходов — подтвердите.", err)
        self.assertIn("Пойдут мимо выходов (1 устройство):\n  «Телефон» (Аня) — direct\n"
                      "Повторите с --direct-ok, если это и нужно.", err)                  # В3: the devices and the flag
        rc, out, _ = run_cli("gw", "user", "route", "Аня", "inherit", "--json")
        doc = json.loads(out)
        self.assertEqual((rc, doc["ok"], doc["data"]["need"]), (errors.CONFLICT, False, "direct_ok"))
        self.assertEqual([(x["device"]["name"], x["user"]["name"], x["via"]) for x in doc["data"]["direct"]],
                         [("Телефон", "Аня", "direct")])
        with use_lang("en"):
            rc, _, err = run_cli("gw", "user", "route", "Аня", "inherit")
        self.assertIn("1 device will go past the exits — confirm.", err)
        self.assertIn("Past the exits (1 device):\n  “Телефон” (Аня) — direct\nRepeat with --direct-ok if that is "
                      "what you want.", err)
        self.assertEqual(json.dumps(state.load(), sort_keys=True), before)                  # nothing written

    def test_direct_ok_writes_and_the_journal_says_so(self):
        rc, out, err = run_cli("gw", "user", "route", "Аня", "inherit", "--direct-ok")
        self.assertEqual(rc, 0, out + err)
        st = state.load()
        route = cfg.show(st, "user", model.find_user(st, self.uids[0]))["path"]["route"]
        self.assertEqual((route["src"], route["value"]["via"]), ("ugroup", "direct"))        # «как выше»: the group's
        self.assertIn("«как выше» ведёт мимо выходов, подтверждено (устройств: 1)", self.read("/var/log/kaskad.log"))

    def test_a_device_inherit_past_the_exits(self):
        """REV-3316-v2 П-4: the branch of the device — «inherit» of a device whose user goes past the exits by his
        group: refused (RU/EN, ``data.direct``, nothing written), with ``--direct-ok`` written."""
        rc, out, err = run_cli("gw", "user", "route", "Аня", "inherit", "--direct-ok")       # Аня — by the group: direct
        self.assertEqual(rc, 0, out + err)
        rc, out, err = run_cli("gw", "device", "route", "Телефон", "pool", "--fail", "block")
        self.assertEqual(rc, 0, out + err)
        before = json.dumps(state.load(), sort_keys=True)
        rc, out, err = run_cli("gw", "device", "route", "Телефон", "inherit")
        self.assertEqual((rc, out), (errors.CONFLICT, ""))
        self.assertIn("1 устройство пойдёт мимо выходов — подтвердите.", err)
        self.assertIn("  «Телефон» (Аня) — direct", err.splitlines())
        self.assertIn("Повторите с --direct-ok, если это и нужно.", err)
        rc, out, _ = run_cli("gw", "device", "route", "Телефон", "inherit", "--json")
        doc = json.loads(out)
        self.assertEqual((rc, doc["data"]["need"]), (errors.CONFLICT, "direct_ok"))
        self.assertEqual([(x["device"]["id"], x["via"]) for x in doc["data"]["direct"]], [(self.dev1, "direct")])
        with use_lang("en"):
            rc, _, err = run_cli("gw", "device", "route", "Телефон", "inherit")
        self.assertIn("1 device will go past the exits — confirm.", err)
        self.assertEqual(json.dumps(state.load(), sort_keys=True), before)                  # nothing written
        rc, out, err = run_cli("gw", "device", "route", "Телефон", "inherit", "--direct-ok")
        self.assertEqual(rc, 0, out + err)
        self.assertIsNone(model.find_device(state.load(), self.dev1).get("route"))

    def test_inherit_not_past_the_exits_goes_as_ever(self):
        rc, out, err = run_cli("gw", "device", "route", "Ноутбук", "inherit")                # direct before, direct after
        self.assertEqual(rc, 0, out + err)
        self.assertIn("как у пользователя", out)


class RouteOwnDirectTest(CfgCase):
    """Стенд T-3316 (СЕРЬЁЗНО, решение координатора 03.11): an explicit «напрямую» (or «через выходы, при отказе —
    напрямую») of ``gw user|device route`` over a path through the exits or a block — here the group «Семья» «блок»
    of Аня — is refused as the panel refuses it (409 ``direct_ok``: the devices, the flag, RU/EN; exit 3; nothing
    written); with ``--direct-ok`` — written, the journal says the consent. Before the fix the CLI wrote «direct» with
    rc 0 and the phone of Аня went past the exits."""

    def journal(self):
        p = self.path("/var/log/kaskad.log")
        return self.read("/var/log/kaskad.log") if os.path.exists(p) else ""

    def test_user_direct_over_a_group_block(self):
        before = json.dumps(state.load(), sort_keys=True)
        rc, out, err = run_cli("gw", "user", "route", "Аня", "direct")
        self.assertEqual((rc, out), (errors.CONFLICT, ""), err)
        self.assertIn("1 устройство пойдёт мимо выходов — подтвердите.", err)
        self.assertIn("Пойдут мимо выходов (1 устройство):\n  «Телефон» (Аня) — direct\n"
                      "Повторите с --direct-ok, если это и нужно.", err)
        rc, out, _ = run_cli("gw", "user", "route", "Аня", "direct", "--json")
        doc = json.loads(out)
        self.assertEqual((rc, doc["ok"], doc["data"]["need"]), (errors.CONFLICT, False, "direct_ok"))
        self.assertEqual([(x["device"]["id"], x["user"]["name"], x["via"]) for x in doc["data"]["direct"]],
                         [(self.dev1, "Аня", "direct")])
        with use_lang("en"):
            rc, _, err = run_cli("gw", "user", "route", "Аня", "direct")
        self.assertIn("1 device will go past the exits — confirm.", err)
        self.assertIn("Repeat with --direct-ok if that is what you want.", err)
        self.assertEqual(json.dumps(state.load(), sort_keys=True), before)                  # nothing written
        self.assertNotIn("мимо выходов, подтверждено", self.journal())
        rc, out, err = run_cli("gw", "user", "route", "Аня", "direct", "--direct-ok")
        self.assertEqual(rc, 0, out + err)
        self.assertEqual(model.route_of(state.load(), model.find_device(state.load(), self.dev1))["via"], "direct")
        self.assertIn("«Аня» (%s) — свой маршрут ведёт мимо выходов, подтверждено (устройств: 1)" % self.uids[0],
                      self.journal())

    def test_device_direct_and_fail_direct(self):
        before = json.dumps(state.load(), sort_keys=True)
        for argv in (("direct",), ("pool", "--fail", "direct")):
            rc, out, err = run_cli("gw", "device", "route", "Телефон", *argv)
            self.assertEqual((rc, out), (errors.CONFLICT, ""), argv)
            self.assertIn("Повторите с --direct-ok, если это и нужно.", err)
            self.assertEqual(json.dumps(state.load(), sort_keys=True), before, argv)
        rc, out, err = run_cli("gw", "device", "route", "Телефон", "pool", "--fail", "direct", "--direct-ok")
        self.assertEqual(rc, 0, out + err)
        self.assertEqual(model.find_device(state.load(), self.dev1)["route"], {"via": "pool", "fail": "direct"})
        rc, out, err = run_cli("gw", "device", "route", "Телефон", "direct")                # «при отказе» -> always
        self.assertEqual(rc, errors.CONFLICT, out + err)

    def test_no_window_when_nobody_goes_further_past_the_exits(self):
        rc, out, err = run_cli("gw", "device", "route", "Ноутбук", "direct")                 # direct already
        self.assertEqual(rc, 0, out + err)
        rc, out, err = run_cli("gw", "device", "route", "Ноутбук", "pool", "--fail", "direct")   # less than before
        self.assertEqual(rc, 0, out + err)
        rc, out, err = run_cli("gw", "user", "route", "Аня", "block")
        self.assertEqual(rc, 0, out + err)
        self.assertNotIn("мимо выходов, подтверждено", self.journal())


class CreateDirectTest(CfgCase):
    """REV-3316-final З2: the consent «мимо выходов» is not bypassed by a creation — ``gw device add … --route direct``
    (or ``--fail direct``) is refused as ``device route`` (409 ``direct_ok``, exit 3, nothing written); ``gw user add
    --route direct`` too — he has no devices yet, but every device added to him without its own route would take it
    (before the fix both rc 0: «Планшет» of Аня past the group «Семья» «блок»). With ``--direct-ok`` — written, the
    journal says the consent; without an own route nothing is asked."""

    journal = RouteOwnDirectTest.journal

    def tablet(self, *extra):
        return run_cli("gw", "device", "add", "Аня", "Планшет", "--kind", "other", "--platform", "other", *extra)

    def test_device_add_direct(self):
        before = json.dumps(state.load(), sort_keys=True)
        for argv in (("--route", "direct"), ("--route", "pool", "--fail", "direct")):
            rc, out, err = self.tablet(*argv)
            self.assertEqual((rc, out), (errors.CONFLICT, ""), (argv, err))
            self.assertIn("1 устройство пойдёт мимо выходов — подтвердите.", err)
            self.assertIn("«Планшет» (Аня)", err)
            self.assertIn("Повторите с --direct-ok, если это и нужно.", err)
            self.assertEqual(json.dumps(state.load(), sort_keys=True), before, argv)       # byte for byte
        rc, out, _ = self.tablet("--route", "direct", "--json")
        doc = json.loads(out)
        self.assertEqual((rc, doc["data"]["need"]), (errors.CONFLICT, "direct_ok"))
        self.assertEqual([(x["device"]["name"], x["user"]["name"], x["via"]) for x in doc["data"]["direct"]],
                         [("Планшет", "Аня", "direct")])
        self.assertNotIn("мимо выходов, подтверждено", self.journal())
        rc, out, err = self.tablet("--route", "direct", "--direct-ok")
        self.assertEqual(rc, 0, out + err)
        d = model.find_device(state.load(), "Планшет")
        self.assertEqual(d["route"], {"via": "direct", "fail": "block"})
        self.assertIn("«Планшет» (%s) — свой маршрут ведёт мимо выходов, подтверждено (устройств: 1)" % d["id"],
                      self.journal())

    def test_device_add_through_the_exits_asks_nothing(self):
        for name, argv in (("Планшет", ("--route", "block")), ("Часы", ("--route", "pool")), ("ТВ", ())):
            rc, out, err = run_cli("gw", "device", "add", "Аня", name, *argv)
            self.assertEqual(rc, 0, (name, out + err))
        self.assertNotIn("мимо выходов, подтверждено", self.journal())

    def test_user_add_direct(self):
        before = json.dumps(state.load(), sort_keys=True)
        rc, out, err = run_cli("gw", "user", "add", "Петя", "--route", "direct")
        self.assertEqual((rc, out), (errors.CONFLICT, ""), err)
        self.assertIn("Устройства пользователя «Петя» пойдут мимо выходов — подтвердите.", err)
        self.assertIn("Повторите с --direct-ok, если это и нужно.", err)
        with use_lang("en"):
            rc, _, err = run_cli("gw", "user", "add", "Петя", "--route", "pool", "--fail", "direct")
        self.assertEqual(rc, errors.CONFLICT)
        self.assertIn("The devices of the user «Петя» will go past the exits — confirm.", err)
        rc, out, _ = run_cli("gw", "user", "add", "Петя", "--route", "direct", "--json")
        data = json.loads(out)["data"]
        self.assertEqual((data, [u["name"] for u in data.pop("direct_users")]),       # the user named (З2)
                         ({"need": "direct_ok", "direct": []}, ["Петя"]))
        self.assertEqual(json.dumps(state.load(), sort_keys=True), before)
        rc, out, err = run_cli("gw", "user", "add", "Петя", "--route", "direct", "--direct-ok")
        self.assertEqual(rc, 0, out + err)
        u = model.find_user(state.load(), "Петя")
        self.assertIn("«Петя» (%s) — свой маршрут ведёт мимо выходов, подтверждено (устройств: 0)" % u["id"],
                      self.journal())
        rc, out, err = run_cli("gw", "device", "add", "Петя", "Телефон Пети")      # his path: consented with him
        self.assertEqual(rc, 0, out + err)
        rc, out, err = run_cli("gw", "user", "add", "Вася", "--route", "block")
        self.assertEqual(rc, 0, out + err)


class CreateDirectMcpTest(McpCase):
    def test_add_with_a_route_past_the_exits_needs_direct_ok(self):
        s = self.run_session([
            call(1, "user_add", {"name": "Мама", "route": "direct"}),
            call(2, "user_add", {"name": "Мама", "route": "direct", "direct_ok": True}),
            call(3, "user_add", {"name": "Папа"}),
            call(4, "device_add", {"user": "Папа", "name": "Телефон", "route": "pool", "fail": "direct"}),
            call(5, "device_add", {"user": "Папа", "name": "Телефон", "route": "pool", "fail": "direct",
                                   "direct_ok": True})],
            timeout=120, KASKAD_MCP_CTL="")
        for i in (2, 3, 5):
            self.assertFalse(s.result(i)["isError"], (i, s.result(i)))
        for i in (1, 4):
            r = s.result(i)
            self.assertTrue(r["isError"], i)
            doc = r["structuredContent"]
            self.assertEqual((doc["code_name"], doc["data"]["need"]), ("conflict", "direct_ok"), i)
            self.assertIn("direct_ok=true", doc["error"], i)
        self.assertEqual([x["device"]["name"] for x in s.result(4)["structuredContent"]["data"]["direct"]], ["Телефон"])
        with open(os.path.join(self.tmp, "root", "etc", "kaskad", "state.json"), encoding="utf-8") as f:
            st = json.load(f)
        self.assertEqual([(u["name"], (u.get("route") or {}).get("via")) for u in st["gateway"]["users"]],
                         [("Мама", "direct"), ("Папа", None)])
        self.assertEqual([(d["name"], d["route"]) for d in st["gateway"]["devices"]],
                         [("Телефон", {"via": "pool", "fail": "direct"})])

class RouteOwnDirectMcpTest(McpCase):
    """The same through MCP and the real kaskadctl: ``user_route``/``device_route`` «direct» over the node's «через
    выходы» without ``direct_ok`` — an error with ``data.need = "direct_ok"`` and the devices, said with the parameter
    (not the flag); with ``direct_ok=true`` — written."""

    def test_direct_needs_direct_ok(self):
        s = self.run_session([
            call(1, "user_add", {"name": "Мама"}),
            call(2, "device_add", {"user": "Мама", "name": "Телефон"}),
            call(3, "user_route", {"user": "Мама", "via": "direct"}),
            call(4, "user_route", {"user": "Мама", "via": "direct", "direct_ok": True}),
            call(5, "device_route", {"device": "Телефон", "via": "block"}),
            call(6, "device_route", {"device": "Телефон", "via": "direct"}),
            call(7, "device_route", {"device": "Телефон", "via": "direct", "direct_ok": True})],
            timeout=120, KASKAD_MCP_CTL="")
        for i in (1, 2, 4, 5, 7):
            self.assertFalse(s.result(i)["isError"], (i, s.result(i)))
        for i in (3, 6):
            r = s.result(i)
            self.assertTrue(r["isError"], i)
            doc = r["structuredContent"]
            self.assertEqual((doc["code_name"], doc["data"]["need"]), ("conflict", "direct_ok"), i)
            self.assertEqual([x["device"]["name"] for x in doc["data"]["direct"]], ["Телефон"], i)
            self.assertIn("direct_ok=true", doc["error"], i)
            self.assertNotIn("--direct-ok", doc["error"], i)
        with open(os.path.join(self.tmp, "root", "etc", "kaskad", "state.json"), encoding="utf-8") as f:
            st = json.load(f)
        self.assertEqual([(d["name"], (d.get("route") or {}).get("via")) for d in st["gateway"]["devices"]],
                         [("Телефон", "direct")])
        self.assertEqual(st["gateway"]["users"][0]["route"]["via"], "direct")


class SubPlanStopTest(RecipeCase):
    def test_a_link_to_a_gone_template_reads_as_without_a_recipe(self):
        tid = self.template("Семья", rec("wg", "vless"))
        self.edit_state(lambda st: model.find_user(st, self.uid).setdefault("cfg", {}).update(sub={"tpl": tid}))
        rc, text, _ = self.run_cli("page", "sub-plan", self.uid)
        self.assertIn("Телефон: из шаблона «Семья»", text.splitlines())
        self.edit_state(lambda st: st["gateway"]["templates"].update(items=[]))
        rc, text, _ = self.run_cli("page", "sub-plan", self.uid)
        lines = text.splitlines()
        self.assertIn("Телефон: как без рецепта — шаблона «%s» нет" % tid, lines)    # П-1: not «из шаблона» first
        self.assertFalse([x for x in lines if ": из шаблона" in x], text)


class SrcTextTest(RootCase):
    def test_a_link_without_a_recipe_is_not_from_the_template(self):
        tpl = {"id": "t-00dead", "name": "t-00dead"}
        d = {"src": "tpl", "tpl": tpl, "from": [{"level": "user", "id": "u-1a2b3c4d", "name": "Мама"}],
             "skipped": [{"level": "user", "id": "u-1a2b3c4d", "why": "no_tpl"}]}
        self.assertEqual(userpage_cli._src_text(d), "как без рецепта — шаблона «t-00dead» нет")
        d["skipped"][0]["why"] = "no_section"
        self.assertEqual(userpage_cli._src_text(d), "как без рецепта — в шаблоне «t-00dead» нет подписки")
        d["skipped"] = [{"level": "device", "id": "d-1a2b3c4d", "why": "no_tpl"}]       # another level: not this link
        self.assertEqual(userpage_cli._src_text(d), "из шаблона «t-00dead»")
        own = {"src": "own", "from": [{"level": "user"}], "skipped": [{"level": "user", "why": "bad_row"}]}
        self.assertEqual(userpage_cli._src_text(own), "как без рецепта — рецепт не читается")
        grp = {"src": "tpl", "tpl": tpl, "from": [{"level": "ugroup", "id": "ug-1a2b3c", "name": "Дом"}],
               "skipped": [{"level": "ugroup", "why": "no_tpl"}]}
        self.assertEqual(userpage_cli._src_text(grp), "как без рецепта — шаблона «t-00dead» нет · через группу «Дом»")
        # the card of А2 has no skipped: by the value (a link whose value is no recipe)
        self.assertEqual(cli_cfg.sub_src_text({"src": "tpl", "tpl": tpl, "from": [{"level": "user"}], "value": None}),
                         "как без рецепта — шаблона «t-00dead» нет")
        self.assertEqual(cli_cfg.sub_src_text({"src": "tpl", "tpl": tpl, "from": [{"level": "user"}],
                                               "value": {"v": 1, "rows": []}}), "из шаблона «t-00dead»")
        with use_lang("en"):
            self.assertEqual(userpage_cli._src_text(grp),
                             "as without a recipe — the template “t-00dead” is gone · through the group “Дом”")

    def test_where_the_recipe_comes_from(self):
        tpl = {"id": "t-1a2b3c", "name": "Семья"}
        self.assertEqual(userpage_cli._src_text({"src": "tpl", "tpl": tpl, "from": [{"level": "user"}]}), "из шаблона «Семья»")
        self.assertEqual(userpage_cli._src_text({"src": "tpl", "tpl": tpl, "from": [
            {"level": "user"}, {"level": "ugroup", "id": "ug-1a2b3c", "name": "Дом"}]}), "из шаблона «Семья» · через группу «Дом»")
        self.assertEqual(userpage_cli._src_text({"src": "default", "tpl": None, "from": []}), "как по умолчанию")
        with use_lang("en"):
            self.assertEqual(userpage_cli._src_text({"src": "own", "from": [{"level": "user"}]}), "the user’s own recipe")


NEW_TOOLS = {"ugroups_list": ["gw", "ugroup", "list"], "templates_list": ["gw", "template", "list"],
             "template_show": ["gw", "template", "show"], "sub_plan": ["page", "sub-plan"],
             "cfg_show": ["gw", "cfg", "show"]}                                # В2 (after А2)


class McpContractTest(McpCase):
    def test_the_tools_are_reads_of_their_commands(self):
        for name, cmd in NEW_TOOLS.items():
            a = TOOLS[name]
            self.assertEqual(a["cmd"], cmd, name)
            self.assertIs(a["readonly"], True, name)
            self.assertIs(a["destructive"], False, name)
            self.assertNotIn("secret", a, name)                               # sub_plan: no link, no key
            self.assertTrue(a["description"]["ru"] and a["description"]["en"], name)
        self.assertEqual(TOOLS["template_show"]["params"], {"template": {"ref": "cfg_template", "pos": True, "required": True}})
        self.assertEqual(TOOLS["sub_plan"]["params"], {"user": {"ref": "person", "pos": True, "required": True}})
        self.assertEqual(TOOLS["cfg_show"]["params"], {"target": {"ref": "cfg_target", "pos": True, "required": True}})
        self.assertIn("gw ugroup show", ACTIONS["hidden"])                    # ugroups_list gives every group with path/sub
        for word in ("path", "sub"):                                         # В2: the agent knows the row has them
            self.assertIn(word, TOOLS["ugroups_list"]["description"]["en"])

    def test_argv_and_bad_ids_never_reach_kaskadctl(self):
        s = self.run_session([call(1, "ugroups_list"), call(2, "templates_list"),
                              call(3, "template_show", {"template": "t-1a2b3c"}),
                              call(4, "template_show", {"template": "b-sub-vless-awg"}),
                              call(5, "sub_plan", {"user": "u-1a2b3c4d"}),
                              call(6, "template_show", {"template": "--json"}),
                              call(7, "template_show", {"template": "t-ZZZ"}),
                              call(8, "sub_plan", {"user": "-x"}),
                              call(9, "ugroups_list", {"group": "ug-1a2b3c"}),
                              call(10, "cfg_show", {"target": "device:d-1a2b3c4d"}),
                              call(11, "cfg_show", {"target": "ugroup:Семья"}),
                              call(12, "cfg_show", {"target": "u-1a2b3c4d"}),
                              call(13, "cfg_show", {"target": "--json"}),
                              call(14, "cfg_show", {"target": "host:x"}),
                              call(15, "cfg_show", {"target": "user:-x"}),
                              call(16, "cfg_show", {"target": "user:a\nb"}),
                              call(17, "cfg_show", {})])
        self.assertEqual([c["argv"] for c in s.calls], [
            ["gw", "ugroup", "list", "--json"], ["gw", "template", "list", "--json"],
            ["gw", "template", "show", "t-1a2b3c", "--json"], ["gw", "template", "show", "b-sub-vless-awg", "--json"],
            ["page", "sub-plan", "u-1a2b3c4d", "--json"], ["gw", "cfg", "show", "device:d-1a2b3c4d", "--json"],
            ["gw", "cfg", "show", "ugroup:Семья", "--json"], ["gw", "cfg", "show", "u-1a2b3c4d", "--json"]])
        for i in (6, 7, 8, 9, 13, 14, 15, 16, 17):
            self.assertEqual(s.error(i)["code"], -32602, i)
