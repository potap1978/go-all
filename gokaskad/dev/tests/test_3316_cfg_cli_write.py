"""3.3.7.16 Ф14 (В3) — the writes of the CLI and MCP on the contract of А4 (handoff/SPEC-R2-3316-2026-10-30.md Ф14;
handoff/briefs/CONTRACT-3316-cfg.md §3, §4, §7.1, §10): ``gw template issue|unlink`` and the MCP tools
``template_issue`` / ``template_unlink`` (destructive).

* «Что изменится» in words; ``--dry`` writes nothing; without ``--yes`` — the plan and CONFLICT (no question y/n);
* ``ver`` — of the dry run of the same call, or ``--ver`` (a stale one — 409, nothing written);
* past the exits — only with ``--direct-ok`` (one ``--yes`` is not enough); ⚠РФ — ``--confirm-not-rf``;
* targets by a name, a login or an id, a group by its name; several in one value (MCP joins them by commas);
* «Отвязать» one section or every linked one; nothing linked — a refusal; RU and EN; names are data.

On the code before В3 every test is red: no commands ``issue``/``unlink``, no tools."""

import json
import re

from kaskad import errors, state
from kaskad.gw import cfg, cli_cfg, model, templates
from kaskad.i18n import use_lang
from tests.helpers import RootCase
from tests.test_3316_cfg_cli import CfgCase, run_cli
from tests.test_3316_sub_recipe import rec
from tests.test_mcp import TOOLS, McpCase, call

RF_PHRASE = "Обязуюсь не посещать экстремистские и террористические сайты, в том числе сайты компании Meta"


def snap():
    return json.dumps(state.load(), sort_keys=True)


def no_russian_but(text, names):
    for n in names:
        text = text.replace(n, "")
    return re.search("[А-Яа-яЁё]", text) is None


class IssueTest(CfgCase):
    """«Семья» (Аня, Борис) — its own path «блок»; «Дом» — pool, при отказе — напрямую, ru_direct (past the exits for
    «Телефон» of Аня, ⚠РФ); «Всё через выходы (копия)» — pool, при отказе — блок."""

    def lines(self, *argv):
        rc, out, err = run_cli(*argv)
        return rc, out.splitlines(), err

    def test_dry_writes_nothing_and_says_what_changes(self):
        before = snap()
        doc = json.loads(run_cli("gw", "template", "issue", self.t2["id"], "--to", "user:Аня", "--dry", "--json")[1])
        self.assertEqual((doc["ok"], doc["dry"], doc["copy"], doc["template"]),
                         (True, True, False, {"id": self.t2["id"], "name": "Всё через выходы (копия)"}))
        self.assertEqual([(x["device"]["name"], x["before"]["via"], x["after"]["via"]) for x in doc["changes"]["path"]],
                         [("Телефон", "block", "pool")])
        self.assertEqual(doc["changes"]["direct"], [])
        rc, lines, _ = self.lines("gw", "template", "issue", self.t2["id"], "--to", "user:Аня", "--dry")
        self.assertEqual(rc, 0)
        self.assertEqual(lines[:3], ["Выдать шаблон «Всё через выходы (копия)» (%s) — 1 получатель. Что изменится:"
                                     % self.t2["id"], "Путь сменится у 1 устройства:", "  «Телефон» (Аня): Куда: block → pool"])
        self.assertEqual(lines[-1], "ver: %s (для --ver)" % doc["ver"])
        self.assertEqual(snap(), before)

    def test_without_yes_the_plan_and_conflict(self):
        before = snap()
        rc, out, err = run_cli("gw", "template", "issue", self.t1["id"], "--to", "user:Аня")
        self.assertEqual(rc, errors.CONFLICT)
        self.assertIn("Пойдут мимо выходов (1 устройство):\n  «Телефон» (Аня) — pool, при отказе — напрямую", out)
        self.assertIn("Чтобы записать, повторите с --yes. Устройства пойдут мимо выходов — нужен ещё и --direct-ok.", err)
        rc, out, _ = run_cli("gw", "template", "issue", self.t2["id"], "--to", "user:Аня", "--json")
        doc = json.loads(out)
        self.assertEqual((rc, doc["ok"], doc["data"]["need"]), (errors.CONFLICT, False, "yes"))
        self.assertEqual(doc["error"], "Чтобы записать, повторите с --yes.")             # no --direct-ok: nothing past
        self.assertRegex(doc["data"]["ver"], "^[0-9a-f]{12}$")
        self.assertEqual(snap(), before)

    def test_yes_takes_the_ver_of_its_dry_and_writes(self):
        rc, lines, err = self.lines("gw", "template", "issue", self.t2["id"], "--to", "user:Аня", "--yes")
        self.assertEqual(rc, 0, err)
        self.assertEqual(lines[0], "Шаблон «Всё через выходы (копия)» (%s) выдан — 1 получатель." % self.t2["id"])
        st = state.load()
        self.assertEqual([(r["level"], r["id"], r["sections"]) for r in cfg.issued(st)[self.t2["id"]]],
                         [("user", self.uids[0], ["path"])])
        self.assertEqual(model.route_of(st, model.find_device(st, self.dev1))["via"], "pool")
        self.assertIn("GW template issue: «Всё через выходы (копия)»", self.read("/var/log/kaskad.log"))

    def test_a_stale_ver_is_refused_and_the_ver_of_the_dry_goes(self):
        before = snap()
        rc, out, _ = run_cli("gw", "template", "issue", self.t2["id"], "--to", "user:Аня", "--yes", "--ver",
                             "000000000000", "--json")
        doc = json.loads(out)
        self.assertEqual(rc, errors.CONFLICT)
        self.assertRegex(doc["data"]["ver"], "^[0-9a-f]{12}$")
        self.assertEqual(snap(), before)
        ver = json.loads(run_cli("gw", "template", "issue", self.t2["id"], "--to", "user:Аня", "--dry", "--json")[1])["ver"]
        rc, out, err = run_cli("gw", "template", "issue", self.t2["id"], "--to", "user:Аня", "--yes", "--ver", ver)
        self.assertEqual(rc, 0, out + err)
        self.assertIn(self.uids[0], [r["id"] for r in cfg.issued(state.load())[self.t2["id"]]])

    def test_past_the_exits_needs_direct_ok_and_rf_its_tick(self):
        """CONTRACT §3 п. 2: one ``--yes`` is not enough — the refusal names the devices and ``--direct-ok``; then ⚠РФ
        (the template is «Россия напрямую») — ``--confirm-not-rf``; nothing is written until both are there."""
        before = snap()
        rc, out, err = run_cli("gw", "template", "issue", self.t1["id"], "--to", "user:Аня", "--yes")
        self.assertEqual((rc, out), (errors.CONFLICT, ""))
        self.assertIn("1 устройство пойдёт мимо выходов — подтвердите.\nПойдут мимо выходов (1 устройство):\n"
                      "  «Телефон» (Аня) — pool, при отказе — напрямую\nПовторите с --direct-ok, если это и нужно.", err)
        rc, out, _ = run_cli("gw", "template", "issue", self.t1["id"], "--to", "user:Аня", "--yes", "--json")
        self.assertEqual(json.loads(out)["data"]["need"], "direct_ok")
        rc, out, err = run_cli("gw", "template", "issue", self.t1["id"], "--to", "user:Аня", "--yes", "--direct-ok")
        self.assertEqual(rc, errors.CONFLICT)
        self.assertIn("Повторите с --confirm-not-rf", err)
        self.assertEqual(snap(), before)
        rc, out, err = run_cli("gw", "template", "issue", self.t1["id"], "--to", "user:Аня", "--yes", "--direct-ok",
                               "--confirm-not-rf")
        self.assertEqual(rc, 0, out + err)
        self.assertIn("Пойдут мимо выходов (1 устройство):", out)
        self.assertIn(self.uids[0], [r["id"] for r in cfg.issued(state.load())[self.t1["id"]]])

    def test_a_builtin_is_given_by_its_copy(self):
        rc, lines, err = self.lines("gw", "template", "issue", "b-exits", "--to", "user:Вера", "--dry")
        self.assertEqual(rc, 0, err)
        self.assertIn("Будет создана копия «Всё через выходы (копия 2)» встроенного «Всё через выходы» — выдаётся она.",
                      lines)
        n = len(templates.load(state.load()))
        rc, lines, err = self.lines("gw", "template", "issue", "b-exits", "--to", "user:Вера", "--yes")
        self.assertEqual(rc, 0, err)
        self.assertIn("Создана копия «Всё через выходы (копия 2)» встроенного «Всё через выходы».", lines)
        items = templates.load(state.load())
        self.assertEqual((len(items), items[-1]["name"], items[-1]["from_builtin"]),
                         (n + 1, "Всё через выходы (копия 2)", "b-exits"))
        self.assertEqual(lines[0], "Шаблон «Всё через выходы (копия 2)» (%s) выдан — 1 получатель." % items[-1]["id"])

    def test_targets_by_name_login_id_group_and_commas(self):
        st = state.load()
        dev2 = model.find_device(st, self.dev2)
        got = cli_cfg.issue_targets(st, [["ugroup:Семья", "user:Вера"], ["device:" + dev2["login"]]])
        self.assertEqual(got, ["ugroup:" + self.g1["id"], "user:" + self.uids[2], "device:" + self.dev2])
        joined = "user:%s,device:%s,ugroup:%s,%s" % (self.uids[0], self.dev1, self.g2["id"], self.uids[1])
        self.assertEqual(cli_cfg.issue_targets(st, [joined]), ["user:" + self.uids[0], "device:" + self.dev1,
                                                              "ugroup:" + self.g2["id"], "user:" + self.uids[1]])
        with self.assertRaises(model.NotFound):                       # a comma inside a name stays in the name
            cli_cfg.issue_targets(st, ["user:Аня, Борис"])
        for bad in (["host:x"], ["Аня"], [""], []):
            with self.assertRaises(errors.KaskadError) as c:
                cli_cfg.issue_targets(st, bad)
            self.assertEqual(c.exception.code, errors.USAGE, bad)
        rc, out, err = run_cli("gw", "template", "issue", self.t2["id"], "--to", "ugroup:Дети", "user:Борис", "--to",
                               "device:Телефон", "--yes")
        self.assertEqual(rc, 0, out + err)
        self.assertIn("выдан — 3 получателя.", out.splitlines()[0])
        rc, out, _ = run_cli("gw", "template", "issue", self.t2["id"], "--to", "user:Никто", "--json")
        self.assertNotEqual(rc, 0)
        self.assertFalse(json.loads(out)["ok"])
        before = snap()
        rc, out, _ = run_cli("gw", "template", "issue", self.t2["id"], "--to", "user:u-00000000", "--yes", "--json")
        self.assertEqual((rc, json.loads(out)["data"].get("gone")), (errors.CONFLICT, True))  # an id — the core checks
        self.assertEqual(snap(), before)
        rc, out, _ = run_cli("gw", "template", "issue", "t-000000", "--to", "user:Аня", "--json")
        self.assertIn("kaskadctl gw template list", json.loads(out)["error"])

    def test_grant_of_a_protocol_not_on_the_node(self):
        before = snap()
        rc, out, err = run_cli("gw", "template", "issue", self.t2["id"], "--to", "user:Вера", "--grant", "sstp", "--yes")
        self.assertEqual(rc, errors.CONFLICT)
        self.assertIn("Протокол SSTP не установлен на узле", err)
        self.assertEqual(snap(), before)

    def test_english(self):
        names = ("Всё через выходы (копия)", "Телефон", "Аня", "Дом")
        with use_lang("en"):
            rc, out, err = run_cli("gw", "template", "issue", self.t1["id"], "--to", "user:Аня")
        self.assertEqual(rc, errors.CONFLICT)
        self.assertIn("Give the template “Дом” (%s) — 1 target. What changes:" % self.t1["id"], out)
        self.assertIn("Past the exits (1 device):\n  “Телефон” (Аня) — pool, direct on failure", out)
        self.assertIn("To write it, repeat with --yes. Devices will go past the exits — --direct-ok is needed too.", err)
        self.assertTrue(no_russian_but(out + err, names), out + err)
        with use_lang("en"):
            rc, out, err = run_cli("gw", "template", "issue", self.t2["id"], "--to", "user:Аня", "--yes")
        self.assertEqual(rc, 0, err)
        self.assertIn("The template “Всё через выходы (копия)” (%s) is given — 1 target." % self.t2["id"], out)
        self.assertTrue(no_russian_but(out + err, names), out + err)


class UnlinkTest(CfgCase):
    """«Дети» (Вера) — linked to «Дом» (path and sub); Вера herself is linked too — path and sub."""

    def setUp(self):
        super().setUp()
        st = state.load()
        cfg.put(st, "user", self.uids[2], "path", tpl=self.t1["id"])
        cfg.put(st, "user", self.uids[2], "sub", tpl=self.t1["id"])
        cfg.compile(st)
        state.save(st)

    def src(self, level, oid, section="path"):
        st = state.load()
        doc = cfg.show(st, level, cfg.find_level(st, level, oid))
        return doc["path"]["route"]["src"] if section == "path" else doc["sub"]["src"]

    def test_one_section_dry_then_yes(self):
        before = snap()
        doc = json.loads(run_cli("gw", "template", "unlink", "ugroup:Дети", "--section", "path", "--dry", "--json")[1])
        self.assertEqual((doc["ok"], doc["dry"], doc["level"], doc["id"], doc["name"]),
                         (True, True, "ugroup", self.g2["id"], "Дети"))
        self.assertEqual([(x["section"], x["dry"]) for x in doc["items"]], [("path", True)])
        self.assertRegex(doc["items"][0]["ver"], "^[0-9a-f]{12}$")
        rc, out, err = run_cli("gw", "template", "unlink", "ugroup:Дети", "--section", "path")
        self.assertEqual(rc, errors.CONFLICT)
        self.assertEqual(out.splitlines()[:2], ["Группа «Дети» (%s) — «Отвязать»:" % self.g2["id"],
                                                "путь трафика: значения останутся своими, связь с шаблоном снимется"])
        self.assertIn("Чтобы записать, повторите с --yes.", err)
        self.assertEqual(snap(), before)
        rc, out, err = run_cli("gw", "template", "unlink", "ugroup:Дети", "--section", "path", "--yes")
        self.assertEqual(rc, 0, out + err)
        self.assertIn("путь трафика отвязан от шаблона — значения оставлены своими", out.splitlines())
        self.assertEqual(self.src("ugroup", self.g2["id"]), "own")
        self.assertEqual(self.src("ugroup", self.g2["id"], "sub"), "tpl")              # the other section stays

    def test_every_linked_section_without_section(self):
        doc = json.loads(run_cli("gw", "template", "unlink", "user:Вера", "--yes", "--json")[1])
        self.assertEqual([x["section"] for x in doc["items"]], ["path", "sub"])
        self.assertEqual((self.src("user", self.uids[2]), self.src("user", self.uids[2], "sub")), ("own", "own"))
        rc, out, err = run_cli("gw", "template", "unlink", "ugroup:Дети", "--yes")   # sub of a group — a later version
        self.assertEqual(rc, 0, out + err)
        self.assertNotIn("подписка отвязана", out)
        self.assertEqual((self.src("ugroup", self.g2["id"]), self.src("ugroup", self.g2["id"], "sub")), ("own", "tpl"))

    def test_the_ver_of_cfg_show_is_what_mcp_unlinks_with(self):
        """REV-3316-v3-xui З-1: MCP ``template_unlink`` has no dry run — its ``ver`` is ``path.ver``/``sub.ver`` of
        ``cfg_show``. The argv of MCP with it writes; the link changed after the read (the human was asked meanwhile) —
        CONFLICT, nothing written."""
        st = state.load()
        t3 = templates.add(st, {"name": "Дача", "sections": {"sub": rec("wg", title="Дача")}})
        state.save(st)
        for section, other in (("path", self.t2["id"]), ("sub", t3["id"])):
            ver = json.loads(run_cli("gw", "cfg", "show", "user:" + self.uids[2], "--json")[1])[section]["ver"]
            st = state.load()                               # the admin links the section to another template
            cfg.put(st, "user", self.uids[2], section, tpl=other)
            cfg.compile(st)
            state.save(st)
            before = snap()
            argv = ("gw", "template", "unlink", "user:" + self.uids[2], "--section=" + section, "--ver=" + ver, "--yes",
                    "--json")
            rc, out, err = run_cli(*argv)
            self.assertEqual(rc, errors.CONFLICT, section)
            self.assertEqual(snap(), before, section)
            ver = json.loads(run_cli("gw", "cfg", "show", "user:" + self.uids[2], "--json")[1])[section]["ver"]
            rc, out, err = run_cli(*(argv[:5] + ("--ver=" + ver,) + argv[6:]))
            self.assertEqual(rc, 0, out + err)
            self.assertEqual(self.src("user", self.uids[2], section), "own", section)

    LATER = "подписка: связана с шаблоном «Дом» — её отвязка появится в следующих выпусках"

    def test_a_linked_subscription_of_a_later_version_is_said(self):
        """REV-3316-v3-xui З-2: the group's subscription stays linked (a later version) — said in the plan, in the
        answer and in ``items`` (``skipped``), not passed over in silence."""
        rc, out, err = run_cli("gw", "template", "unlink", "ugroup:Дети", "--dry")
        self.assertEqual(rc, 0, out + err)
        self.assertEqual(out.splitlines()[-1], self.LATER)
        rc, out, err = run_cli("gw", "template", "unlink", "ugroup:Дети")
        self.assertEqual(rc, errors.CONFLICT)
        self.assertIn(self.LATER, out.splitlines())
        doc = json.loads(run_cli("gw", "template", "unlink", "ugroup:Дети", "--yes", "--json")[1])
        self.assertEqual(doc["items"][1:], [{"section": "sub", "skipped": "later",
                                             "tpl": {"id": self.t1["id"], "name": "Дом"}}])
        self.assertEqual([x["section"] for x in doc["items"]], ["path", "sub"])
        self.assertEqual((self.src("ugroup", self.g2["id"]), self.src("ugroup", self.g2["id"], "sub")), ("own", "tpl"))
        st = state.load()                                   # a device's own link of the subscription — the same words
        cfg.put(st, "device", self.dev1, "path", tpl=self.t1["id"])
        model.find_device(st, self.dev1).setdefault("cfg", {})["sub"] = {"tpl": self.t1["id"]}
        cfg.compile(st)
        state.save(st)
        rc, out, err = run_cli("gw", "template", "unlink", "device:Телефон", "--yes")
        self.assertEqual(rc, 0, out + err)
        self.assertEqual(out.splitlines()[-1], self.LATER)

    def test_only_a_subscription_of_a_later_version_is_no_nothing_linked(self):
        st = state.load()
        cfg.put(st, "ugroup", self.g1["id"], "sub", tpl=self.t1["id"])    # «Семья»: an own path, the sub linked
        cfg.compile(st)
        state.save(st)
        before = snap()
        for argv in (("--dry",), ("--yes",)):
            rc, out, err = run_cli("gw", "template", "unlink", "ugroup:Семья", *argv)
            self.assertEqual(rc, errors.USAGE, argv)
            self.assertIn("У «Семья» с шаблоном «Дом» связана только подписка — её отвязка появится в следующих "
                          "выпусках.", err)
            self.assertNotIn("ничего не связано", err)
        doc = json.loads(run_cli("gw", "template", "unlink", "ugroup:Семья", "--yes", "--json")[1])
        self.assertEqual(doc["data"]["items"], [{"section": "sub", "skipped": "later",
                                                 "tpl": {"id": self.t1["id"], "name": "Дом"}}])
        with use_lang("en"):
            rc, out, err = run_cli("gw", "template", "unlink", "ugroup:Семья", "--yes")
        self.assertIn("Only the subscription of “Семья” is linked with a template (“Дом”) — unlinking it comes in "
                      "later releases.", err)
        self.assertTrue(no_russian_but(err, ("Семья", "Дом")), err)
        with use_lang("en"):
            rc, out, err = run_cli("gw", "template", "unlink", "ugroup:Дети", "--dry")
        self.assertIn("the subscription: linked with the template “Дом” — unlinking it comes in later releases",
                      out.splitlines())
        self.assertEqual(snap(), before)

    def test_nothing_linked_is_refused(self):
        before = snap()
        rc, out, err = run_cli("gw", "template", "unlink", "user:Аня", "--yes")
        self.assertEqual(rc, errors.USAGE)
        self.assertIn("У «Аня» ничего не связано с шаблоном — отвязывать нечего.", err)
        rc, out, err = run_cli("gw", "template", "unlink", "user:Аня", "--section", "path", "--yes")
        self.assertEqual(rc, errors.USAGE)
        self.assertIn("Этот раздел не связан с шаблоном", err)
        rc, out, err = run_cli("gw", "template", "unlink", "device:Телефон", "--section", "sub", "--yes")
        self.assertIn("в следующих выпусках", err)
        rc, out, err = run_cli("gw", "template", "unlink", "host:x", "--yes")
        self.assertEqual(rc, errors.USAGE)
        self.assertEqual(snap(), before)

    def test_ver_goes_with_its_section_and_a_stale_one_is_refused(self):
        before = snap()
        rc, out, err = run_cli("gw", "template", "unlink", "user:Вера", "--yes", "--ver", "000000000000")
        self.assertEqual(rc, errors.USAGE)
        self.assertIn("--ver — только вместе с --section", err)
        rc, out, err = run_cli("gw", "template", "unlink", "user:Вера", "--section", "path", "--yes", "--ver",
                               "000000000000")
        self.assertEqual(rc, errors.CONFLICT)
        self.assertEqual(snap(), before)
        ver = json.loads(run_cli("gw", "template", "unlink", "user:Вера", "--section", "path", "--dry",
                                 "--json")[1])["items"][0]["ver"]
        rc, out, err = run_cli("gw", "template", "unlink", "user:Вера", "--section", "path", "--yes", "--ver", ver)
        self.assertEqual(rc, 0, out + err)
        self.assertEqual(self.src("user", self.uids[2]), "own")

    def test_english(self):
        with use_lang("en"):
            rc, out, err = run_cli("gw", "template", "unlink", "user:Вера")
        self.assertEqual(rc, errors.CONFLICT)
        self.assertIn("User “Вера” (%s) — “Unlink”:" % self.uids[2], out)
        self.assertIn("the subscription: the recipe stays your own, the link with the template goes", out)
        self.assertTrue(no_russian_but(out + err, ("Вера", "Телефон", "Ноутбук")), out + err)
        with use_lang("en"):
            rc, out, err = run_cli("gw", "template", "unlink", "user:Аня", "--yes")
        self.assertIn("Nothing of “Аня” is linked with a template — nothing to unlink.", err)


class ChangesLinesTest(RootCase):
    """«Что изменится» in words (CONTRACT §4): each list with its head, at most 10 rows and «и ещё N»; a missing key —
    an empty list; nothing — one line; names — as they are."""

    def who(self, i, name="Телефон"):
        return {"device": {"id": "d-%08d" % i, "name": name}, "user": {"id": "u-00000001", "name": "<b>Аня</b>"}}

    def test_words(self):
        ch = {"path": [dict(self.who(1), before={"via": "block", "fail": "block", "rules": "all_exit", "ru_via": "direct"},
                            after={"via": "direct", "fail": "block", "rules": "all_exit", "ru_via": "direct"})],
              "direct": [dict(self.who(i), via="direct", fail="block") for i in range(12)],
              "block": [dict(self.who(2), field="ru", src="t-1a2b3c", why="no_tpl")],
              "grant": [dict(self.who(3), kinds=["wg", "vless"])]}
        lines = cli_cfg.changes_lines(ch, state.empty())
        self.assertEqual(lines[:2], ["Путь сменится у 1 устройства:", "  «Телефон» (<b>Аня</b>): Куда: block → direct"])
        self.assertIn("Пойдут мимо выходов (12 устройств):", lines)
        self.assertIn("  и ещё 2", lines)
        self.assertEqual(sum(1 for x in lines if x.startswith("  «Телефон» (<b>Аня</b>) — direct")), 10)
        self.assertIn("  «Телефон» (<b>Аня</b>): «Российские сайты» — битая ссылка в t-1a2b3c", lines)
        self.assertEqual(lines[-2:], ["Доступ к протоколам получат (1 устройство):", "  «Телефон» (<b>Аня</b>): wg, vless"])
        self.assertNotIn("Подписка", "\n".join(lines))
        self.assertEqual(cli_cfg.changes_lines({}), ["Ничего не изменится."])
        self.assertEqual(cli_cfg.changes_lines(None), ["Ничего не изменится."])
        with use_lang("en"):
            self.assertEqual(cli_cfg.changes_lines({"sub": [self.who(1), self.who(2)]}),
                             ["The subscription changes for 2 devices:", "  “Телефон” (<b>Аня</b>)", "  “Телефон” (<b>Аня</b>)"])


ISSUE_ARGV = ["gw", "template", "issue"]


class McpWriteTest(McpCase):
    def test_the_tools(self):
        ti, tu = TOOLS["template_issue"], TOOLS["template_unlink"]
        self.assertEqual((ti["cmd"], ti["destructive"], ti["readonly"], ti["args"]),
                         (ISSUE_ARGV, True, False, ["--yes", "--via=mcp"]))
        self.assertEqual(sorted(ti["params"]), ["confirm_not_rf", "direct_ok", "dry", "orgs", "template", "to", "ver"])
        self.assertEqual(ti["params"]["confirm_not_rf"]["phrase"], "rules.rf.consent")
        self.assertTrue(ti["params"]["to"]["required"])
        self.assertEqual((tu["cmd"], tu["destructive"], tu["readonly"], tu["args"]),
                         (["gw", "template", "unlink"], True, False, ["--yes"]))
        self.assertEqual(sorted(tu["params"]), ["section", "target", "ver"])
        # REV-3316-v3-xui З-1: unlink — ver of cfg_show, required; issue — no write without a seen dry run
        self.assertEqual(tu["params"]["ver"], {"ref": "cfg_level_ver", "flag": "--ver", "required": True})
        self.assertEqual(ti["one_of"], [["dry", "ver"]])
        for name in ("user_route", "device_route"):                     # REV-3316-a2, decision of 01.11
            self.assertEqual(TOOLS[name]["params"]["direct_ok"], {"ref": "direct_ok", "flag": "--direct-ok"}, name)
            self.assertIs(TOOLS[name]["ask_human"], True, name)
            self.assertIs(TOOLS[name]["destructive"], False, name)

    def test_argv_and_bad_values_never_reach_kaskadctl(self):
        to = "user:u-1a2b3c4d,ugroup:ug-1a2b3c"
        s = self.run_session([
            call(1, "template_issue", {"template": "t-1a2b3c", "to": to, "dry": True, "confirm": "t-1a2b3c"}),
            call(2, "template_issue", {"template": "b-exits", "to": "device:d-1a2b3c4d", "ver": "0123456789ab",
                                       "direct_ok": True, "confirm_not_rf": RF_PHRASE, "orgs": "meta",
                                       "confirm": "b-exits"}),
            call(3, "template_unlink", {"target": "user:u-1a2b3c4d", "section": "sub", "ver": "0123456789ab",
                                        "confirm": "user:u-1a2b3c4d"}),
            call(4, "user_route", {"user": "Мама", "via": "inherit", "direct_ok": True}),
            call(5, "device_route", {"device": "d-1a2b3c4d", "via": "inherit"}),
            call(6, "template_issue", {"template": "t-1a2b3c", "to": to}),                     # no confirm
            call(7, "template_issue", {"template": "t-1a2b3c", "to": "host:x", "confirm": "t-1a2b3c"}),
            call(8, "template_issue", {"template": "t-1a2b3c", "to": "user:a\nb", "confirm": "t-1a2b3c"}),
            call(9, "template_issue", {"template": "t-1a2b3c", "to": to, "ver": "zzz", "confirm": "t-1a2b3c"}),
            call(10, "template_issue", {"template": "t-1a2b3c", "confirm": "t-1a2b3c"}),        # no targets
            call(11, "template_issue", {"template": "t-1a2b3c", "to": to, "confirm_not_rf": "true", "orgs": "meta",
                                        "confirm": "t-1a2b3c"}),
            call(12, "template_unlink", {"target": "user:u-1a2b3c4d", "section": "rules", "confirm": "user:u-1a2b3c4d"}),
            call(13, "template_unlink", {"target": "user:u-1a2b3c4d", "confirm": "user:u-1a2b3c4d"}),
            call(14, "template_unlink", {"target": "user:u-1a2b3c4d", "section": "path", "confirm": "x"}),
            call(15, "user_route", {"user": "Мама", "via": "inherit", "direct_ok": "yes"}),
            call(16, "template_unlink", {"target": "user:u-1a2b3c4d", "section": "path",          # no ver
                                         "confirm": "user:u-1a2b3c4d"}),
            call(17, "template_unlink", {"target": "user:u-1a2b3c4d", "section": "path", "ver": "zzz",
                                         "confirm": "user:u-1a2b3c4d"}),
            call(18, "template_issue", {"template": "t-1a2b3c", "to": to, "confirm": "t-1a2b3c"}),  # no dry, no ver
            call(19, "template_issue", {"template": "t-1a2b3c", "to": to, "dry": False, "confirm": "t-1a2b3c"}),
            call(20, "template_issue", {"template": "t-1a2b3c", "to": to, "dry": True, "ver": "0123456789ab",
                                        "confirm": "t-1a2b3c"})])
        self.assertEqual([c["argv"] for c in s.calls], [
            ISSUE_ARGV + ["t-1a2b3c", "--to=" + to, "--dry", "--yes", "--via=mcp", "--json"],
            ISSUE_ARGV + ["b-exits", "--to=device:d-1a2b3c4d", "--ver=0123456789ab", "--confirm-not-rf", "--orgs=meta",
                          "--direct-ok", "--yes", "--via=mcp", "--json"],
            ["gw", "template", "unlink", "user:u-1a2b3c4d", "--section=sub", "--ver=0123456789ab", "--yes", "--json"],
            ["gw", "user", "route", "Мама", "inherit", "--direct-ok", "--json"],
            ["gw", "device", "route", "d-1a2b3c4d", "inherit", "--json"]])
        for i in range(6, 21):
            self.assertEqual(s.error(i)["code"], -32602, i)
        self.assertEqual(s.error(16)["data"], {"missing": ["ver"]})
        for i in (18, 19, 20):
            self.assertEqual(s.error(i)["data"], {"one_of": ["dry", "ver"]}, i)

    def test_the_agent_gets_its_words_for_the_refusal(self):
        reply = json.dumps({"ok": False, "code": 3, "data": {"need": "direct_ok", "direct": []},
                            "error": "1 устройство пойдёт мимо выходов — подтвердите.\nПовторите с --direct-ok, если это и нужно."})
        for i, (tool, args) in enumerate((("user_route", {"user": "Мама", "via": "inherit"}),
                                          ("template_issue", {"template": "t-1a2b3c", "to": "user:Мама",
                                                              "ver": "0123456789ab", "confirm": "t-1a2b3c"}))):
            s = self.run_session([call(1, tool, args)], FAKE_CTL_REPLY=reply, FAKE_CTL_RC=3)
            e = s.result(1)["structuredContent"]["error"]
            self.assertIn("только с его согласия повторите с direct_ok=true", e, tool)
            self.assertNotIn("--direct-ok", e, tool)
