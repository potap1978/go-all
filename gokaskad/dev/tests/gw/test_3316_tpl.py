"""3.3.7.16 Ф10 — «Выдать шаблон», «Отвязать», API шаблонов (шаг А4; handoff/SPEC-R2-3316-2026-10-30.md §4 Ф10 «Тесты»,
Ф2 «Тесты» (9), (10), §2 п. 8; handoff/briefs/CONTRACT-3316-cfg.md §3, §4, §6.3, §7): ``cfg.issue``/``unlink``/
``drop_links``/``sub_diff``, ``ops.template_*``, the routes ``/api/gw/templates…``, ``…/cfg/<level>/<id>/unlink``,
``/api/gw/users/<id>/sub/plan``; «как выше» of ``ops.user_route``/``device_route`` (CLI, MCP, the bot) past the exits
only with ``direct_ok`` (the hole of the kind of REV-3316-a2 С-1); the subscription of the card by fields; the words of
the scheme for «как выше» of ``rules``; ids with a trailing newline (REV-3316-b2 П-1). On the code of А2 every test here
is red (no such function or route, or the old behaviour)."""

import copy
import json
import threading
import time
import unittest
from unittest import mock

from kaskad import paths, snapshot, state
from kaskad.errors import KaskadError
from kaskad.gw import addr, cfg, model, ops, policy_ops, subrecipe, templates, ugroups
from kaskad.i18n import tr
from kaskad.panel import api as _api                                      # noqa: F401 — the routes of the panel
from kaskad.panel import routes, scheme
from kaskad.panel.routes import HttpError, Request
from tests.gw.test_3316_cfg import G, G2, T1, T2, UG1, UG2, OpsCase, group, journal, path, tpl, world
from tests.test_rules_rf_consent import RfCase


def rec(*kinds, **kw):
    out = {"v": 1, "rows": [{"kind": k, "addr": "main"} for k in kinds]}
    out.update(kw)
    return out


def raw_state():
    with open(paths.state(), encoding="utf-8") as f:
        return f.read()


class Case(OpsCase):
    """Users П0…П2 (``uids``), a device each (``dids``); T1 — a template «Семья» with the path through the group G."""

    def setUp(self):
        super().setUp()
        self.uids, self.dids = self.u, self.d

        def start(st):
            tpl(st, T1, path(via="group:" + G), name="Семья")
            for k in ("wg", "vless"):                                    # installed on the node (grant — З-2)
                st["gateway"]["inbounds"][k] = {"enabled": True, "port": 443}
        self.edit(start)

    def U(self, i, st=None):
        return model.find_user(st or self.st(), self.uids[i])

    def D(self, i, st=None):
        return model.find_device(st or self.st(), self.dids[i])

    def tver(self, tid):
        return templates.ver(templates.find(self.st(), tid))

    def issue(self, tid, targets, **kw):
        dry = ops.template_issue(None, tid, targets, dry=True, **{k: v for k, v in kw.items() if k in ("grant",)})
        return ops.template_issue(None, tid, targets, want_ver=dry["ver"], **kw)

    def refused(self, fn, *a, **kw):
        with self.assertRaises(policy_ops.Refused) as cm:
            fn(*a, **kw)
        return cm.exception


class IssueTest(Case):
    def test_a_link_follows_the_template(self):
        """«Выдать» — always a link: an edit of the template changes the path of the people (SPEC Ф10 «Тесты»)."""
        res = self.issue(T1, ["user:" + self.uids[0]])
        u = self.U(0)
        self.assertEqual((u["route"]["via"], u["cfg"], u["cfg_src"]["route"]["src"]),
                         ("group:" + G, {"path": {"tpl": T1}}, "tpl:" + T1))
        self.assertEqual([x["device"]["id"] for x in res["changes"]["path"]], [self.dids[0]])
        self.assertEqual((res["template"], res["copy"], res["changes"]["grant"]), ({"id": T1, "name": "Семья"}, False, []))
        res = ops.template_put(None, T1, {"sections": {"path": path(via="group:" + G2)}}, want_ver=self.tver(T1))
        self.assertEqual(self.U(0)["route"]["via"], "group:" + G2)
        self.assertEqual([x["device"]["id"] for x in res["changes"]["path"]], [self.dids[0]])
        self.assertIn("GW template issue: «Семья»", journal())

    def test_unlink_keeps_the_values_and_cuts_the_link(self):
        self.issue(T1, ["user:" + self.uids[0]])
        before = copy.deepcopy(self.U(0)["route"])
        res = ops.template_unlink(None, "user", self.uids[0], "path", want_ver=cfg.ver(self.U(0), "path"))
        u = self.U(0)
        self.assertEqual((u["route"], u.get("cfg"), u.get("cfg_src")), (before, None, None))
        self.assertEqual((res["path"]["route"]["src"], res["changes"]["path"], res["changes"]["direct"]), ("own", [], []))
        res = ops.template_put(None, T1, {"sections": {"path": path(via="group:" + G2)}}, want_ver=self.tver(T1))
        self.assertEqual((self.U(0)["route"], res["changes"]["path"]), (before, []))
        self.assertIn("путь отвязан от шаблона", journal())

    def test_the_access_is_only_added_once(self):
        """``grant`` — once, only added, to the devices there are now; a device added later gets none (REV З-4)."""
        def wg(st):
            with addr.using(st):
                model.grant(st, model.find_device(st, self.dids[0]), "wg")
        self.edit(wg)
        res = self.issue(T1, ["user:" + self.uids[0]], grant=["vless"])
        self.assertEqual(self.D(0)["access"], ["wg", "vless"])
        self.assertEqual(res["changes"]["grant"], [{"device": {"id": self.dids[0], "name": "Телефон 0"},
                                                     "user": {"id": self.uids[0], "name": "П0"}, "kinds": ["vless"]}])
        res = self.issue(T1, ["user:" + self.uids[0]], grant=["wg", "vless"])
        self.assertEqual((self.D(0)["access"], res["changes"]["grant"]), (["wg", "vless"], []))
        new = ops.device_add(None, self.uids[0], "Планшет")["device"]
        self.assertEqual(model.find_device(self.st(), new["id"])["access"], [])

    def test_a_builtin_given_to_twenty_is_one_copy(self):
        def twenty(st):
            model.set_default_route(st, "group:" + G2, "block")          # the node: not the path of «Всё через выходы»
            for i in range(20):
                u = model.add_user(st, "Гость %d" % i)
                model.add_device(st, u["id"], "Телефон")
        self.edit(twenty)
        uids = [u["id"] for u in self.st()["gateway"]["users"] if u["name"].startswith("Гость")]
        targets = ["user:" + x for x in uids]
        dry = ops.template_issue(None, "b-exits", targets, dry=True)
        self.assertEqual((dry["dry"], dry["copy"], len(dry["changes"]["path"])), (True, True, 20))
        self.assertEqual(len(templates.load(self.st())), 1)                    # the dry run made no copy
        res = ops.template_issue(None, "b-exits", targets, want_ver=dry["ver"])
        copies = [t for t in templates.load(self.st()) if t["from_builtin"] == "b-exits"]
        self.assertEqual([t["name"] for t in copies], ["Всё через выходы (копия)"])
        cid = copies[0]["id"]
        self.assertEqual((res["template"]["id"], res["copy"]), (cid, True))
        st = self.st()
        self.assertEqual({model.find_user(st, x)["cfg"]["path"]["tpl"] for x in uids}, {cid})
        self.assertEqual({model.find_user(st, x)["route"]["via"] for x in uids}, {"pool"})
        res = ops.template_put(None, cid, {"sections": {"path": path(via="group:" + G)}}, want_ver=self.tver(cid))
        self.assertEqual(len(res["changes"]["path"]), 20)
        self.assertEqual({model.find_user(self.st(), x)["route"]["via"] for x in uids}, {"group:" + G})

    def test_no_link_straight_with_a_builtin(self):
        e = self.refused(ops.cfg_set, None, "user", self.uids[0], "path", tpl="b-exits",
                         want_ver=cfg.ver(self.U(0), "path"))
        self.assertEqual((e.status, e.key), (400, "field"))
        with self.assertRaises(KaskadError):
            cfg.issue(self.st(), "b-exits", [("user", self.uids[0])])

    def test_grant_gives_only_what_the_node_has(self):
        """REV-3316-a4 З-2: a protocol not installed on the node — 409 ``not_installed`` with words, as the scheme;
        nothing written, the dry run too."""
        ver = ops.template_issue(None, T1, ["user:" + self.uids[0]], grant=["vless"], dry=True)["ver"]
        before = raw_state()
        for dry in (True, False):
            e = self.refused(ops.template_issue, None, T1, ["user:" + self.uids[0]], grant=["vless", "hy2"], dry=dry,
                             want_ver=ver)
            self.assertEqual((e.status, e.key, e.data), (409, "not_installed", {"field": "grant", "kind": "hy2"}))
            self.assertEqual(str(e), "Протокол Hysteria2 не установлен на узле — сначала установите его в «Протоколах».")
        self.assertEqual(raw_state(), before)

    def test_the_dry_run_names_the_copy_to_be(self):
        """REV-3316-a4 П-4: the dry run of a built-in one names the copy as it will be — «(копия 2)» when one is
        there already; of a saved one — the template itself."""
        dry = ops.template_issue(None, "b-exits", ["user:" + self.uids[0]], dry=True)
        self.assertEqual(dry["template"], {"id": None, "name": "Всё через выходы (копия)"})
        ops.template_issue(None, "b-exits", ["user:" + self.uids[0]], want_ver=dry["ver"])
        dry = ops.template_issue(None, "b-exits", ["user:" + self.uids[1]], dry=True)
        self.assertEqual(dry["template"], {"id": None, "name": "Всё через выходы (копия 2)"})
        self.assertEqual(len(templates.load(self.st())), 2)                    # T1 and the first copy
        dry = ops.template_issue(None, T1, ["user:" + self.uids[1]], dry=True)
        self.assertEqual((dry["copy"], dry["template"]), (False, {"id": T1, "name": "Семья"}))

    def test_the_dry_run_writes_nothing(self):
        self.edit(lambda st: group(st, UG1, self.uids[:2], name="Дети"))
        before = raw_state()
        dry = ops.template_issue(None, T1, ["ugroup:" + UG1], grant=["vless"], dry=True)
        self.assertEqual(raw_state(), before)
        self.assertEqual(sorted(x["device"]["id"] for x in dry["changes"]["path"]), sorted(self.dids[:2]))
        self.assertEqual(sorted(x["device"]["id"] for x in dry["changes"]["grant"]), sorted(self.dids[:2]))
        self.assertEqual(dry["ver"], cfg.issue_ver(self.st(), T1, [("ugroup", UG1)]))

    def test_an_edit_in_between_is_409(self):
        dry = ops.template_issue(None, T1, ["user:" + self.uids[0]], dry=True)
        ops.template_put(None, T1, {"name": "Семья 2"}, want_ver=self.tver(T1))
        before = raw_state()
        e = self.refused(ops.template_issue, None, T1, ["user:" + self.uids[0]], want_ver=dry["ver"])
        self.assertEqual((e.status, e.key), (409, "object_changed"))
        self.assertEqual(raw_state(), before)
        dry = ops.template_issue(None, T1, ["user:" + self.uids[0]], dry=True)          # a target changed
        ops.cfg_set(None, "user", self.uids[0], "path", value=path(via="pool"), want_ver=cfg.ver(self.U(0), "path"))
        e = self.refused(ops.template_issue, None, T1, ["user:" + self.uids[0]], want_ver=dry["ver"])
        self.assertEqual(e.key, "object_changed")

    def test_past_the_exits_needs_direct_ok(self):
        """A template «напрямую»: the list ``direct`` in the dry run of the issue and of an edit of a linked template;
        without ``direct_ok`` — 409, nothing written; everybody already «напрямую» — no window."""
        self.edit(lambda st: tpl(st, T2, path(via="direct"), name="Напрямую"))
        dry = ops.template_issue(None, T2, ["user:" + self.uids[0]], dry=True)
        self.assertEqual([x["device"]["id"] for x in dry["changes"]["direct"]], [self.dids[0]])
        before = raw_state()
        e = self.refused(ops.template_issue, None, T2, ["user:" + self.uids[0]], want_ver=dry["ver"])
        self.assertEqual((e.status, e.key, e.data["need"]), (409, "direct_ok", "direct_ok"))
        self.assertEqual([x["device"]["id"] for x in e.data["direct"]], [self.dids[0]])
        self.assertEqual(raw_state(), before)
        ops.template_issue(None, T2, ["user:" + self.uids[0]], want_ver=dry["ver"], direct_ok=True)
        self.assertEqual(self.U(0)["route"]["via"], "direct")
        # an edit of a linked template
        self.issue(T1, ["user:" + self.uids[1]])
        put = {"sections": {"path": path(via="pool", fail="direct")}}
        d = ops.template_put(None, T1, put, dry=True)
        self.assertEqual([x["device"]["id"] for x in d["changes"]["direct"]], [self.dids[1]])
        e = self.refused(ops.template_put, None, T1, put, want_ver=self.tver(T1))
        self.assertEqual(e.key, "direct_ok")
        ops.template_put(None, T1, put, want_ver=self.tver(T1), direct_ok=True)
        # already «напрямую» — no window (his own «напрямую» — with the consent: стенд T-3316)
        ops.user_route(None, self.uids[2], "direct", direct_ok=True)
        res = self.issue(T2, ["user:" + self.uids[2]])
        self.assertEqual(res["changes"]["direct"], [])

    def test_gone_and_bad_words(self):
        for tid, targets in ((T1, ["user:u-00000000"]), ("t-999999", ["user:" + self.uids[0]]),
                             ("b-nope", ["user:" + self.uids[0]]), (T1, ["ugroup:ug-999999"])):
            e = self.refused(ops.template_issue, None, tid, targets, dry=True)
            self.assertEqual((e.status, e.key), (404, "gone"), (tid, targets))
        for targets in ([], "user:x", ["x:1"], ["user:"], [5], ["ugroup:Дети"], ["user:u-1\n"] * 1):
            e = self.refused(ops.template_issue, None, T1, targets, dry=True, ids_only=True)
            self.assertEqual((e.status, e.key, e.data["field"]), (400, "field", "targets"), targets)
        e = self.refused(ops.template_issue, None, T1, ["user:" + self.uids[0]], grant=["nope"], dry=True)
        self.assertEqual(e.data["field"], "grant")
        e = self.refused(ops.template_issue, None, T1, ["user:П0"], dry=True, ids_only=True)
        self.assertEqual(e.data["field"], "targets")
        self.assertEqual(len(ops.template_issue(None, T1, ["user:П0"], dry=True)["changes"]["path"]), 1)   # CLI: by name
        self.edit(lambda st: tpl(st, T2, None, name="Пустой"))
        e = self.refused(ops.template_issue, None, T2, ["user:" + self.uids[0]], dry=True)
        self.assertEqual(e.data["field"], "tpl")

    def test_a_template_ru_direct_needs_the_consent(self):
        """⚠РФ: a template «Россия напрямую» on a node without the consent — 409 ``rf_consent`` from ``rfgate.check``
        in the same ``_change``, nothing written; with the tick of the shown block — written."""
        def node(st):
            model.set_rules_conf(st, default="all_exit")
            st["gateway"].pop("rf_consent", None)
            tpl(st, T2, path(via="pool", rules="ru_direct"), name="Россия напрямую")
        self.edit(node)
        dry = ops.template_issue(None, T2, ["user:" + self.uids[0]], dry=True)
        before = raw_state()
        with self.assertRaises(KaskadError) as cm:
            ops.template_issue(None, T2, ["user:" + self.uids[0]], want_ver=dry["ver"])
        self.assertEqual(cm.exception.data["need"], "rf_consent")
        self.assertEqual(raw_state(), before)
        ops.template_issue(None, T2, ["user:" + self.uids[0]], want_ver=dry["ver"],
                           rf={"confirm": True, "via": "panel", "orgs": cm.exception.data["orgs"]})
        self.assertEqual(self.U(0)["rules"], "ru_direct")


class DeleteTest(Case):
    """SPEC Ф2 (10): the deletion of a template that is issued — both outcomes."""

    def setUp(self):
        super().setUp()
        self.edit(lambda st: group(st, UG1, [self.uids[1]], path(via="pool"), name="Дети"))
        self.edit(lambda st: group(st, UG2, [self.uids[2]], name="Гости"))
        self.issue(T1, ["user:" + self.uids[0], "user:" + self.uids[1], "ugroup:" + UG2])

    def test_an_outcome_is_needed(self):
        for dry in (True, False):
            e = self.refused(ops.template_delete, None, T1, want_ver=self.tver(T1), dry=dry)
            self.assertEqual((e.status, e.key, e.data["need"]), (409, "need", "outcome"))
            self.assertEqual(sorted((x["level"], x["id"]) for x in e.data["issued"]),
                             sorted([("user", self.uids[0]), ("user", self.uids[1]), ("ugroup", UG2)]))
        e = self.refused(ops.template_delete, None, T1, want_ver=self.tver(T1), outcome="move")
        self.assertEqual(e.data["field"], "outcome")

    def test_unlink_leaves_a_copy(self):
        dry = ops.template_delete(None, T1, outcome="unlink", dry=True)
        self.assertEqual((dry["changes"]["path"], dry["ver"]), ([], self.tver(T1)))
        res = ops.template_delete(None, T1, want_ver=self.tver(T1), outcome="unlink")
        st = self.st()
        self.assertIsNone(templates.find(st, T1))
        for i in (0, 1):
            u = self.U(i, st)
            self.assertEqual((u["route"]["via"], u.get("cfg"), (u.get("cfg_src") or {}).get("route")),
                             ("group:" + G, None, None), i)
        g2 = ugroups.find(st, UG2)
        self.assertEqual((g2["path"], g2.get("cfg")), (path(via="group:" + G), None))
        self.assertEqual(self.U(2, st)["cfg_src"]["route"]["src"], "ug:" + UG2)
        self.assertEqual((res["changes"]["path"], res["changes"]["block"]), ([], []))
        self.assertNotIn("cfg_warn", st["gateway"])
        self.assertIn("GW template del: «Семья»", journal())

    def test_inherit_goes_as_above_and_keeps_an_own_field(self):
        ops.user_route(None, self.uids[0], "group:" + G2)                     # П0: «Куда» своё, пара — из шаблона
        res = ops.template_delete(None, T1, want_ver=self.tver(T1), outcome="inherit")
        st = self.st()
        u0, u1, u2 = self.U(0, st), self.U(1, st), self.U(2, st)
        self.assertEqual(u0["route"]["via"], "group:" + G2)
        self.assertNotIn("rules", u0)
        self.assertEqual((u1["route"]["via"], u1["cfg_src"]["route"]["src"]), ("pool", "ug:" + UG1))
        self.assertIsNone(u2["route"])                                         # «Гости» без пути — как по умолчанию
        self.assertEqual(sorted(x["device"]["id"] for x in res["changes"]["path"]),
                         sorted([self.dids[1], self.dids[2]]))            # П0: «Куда» своё, пара та же

    def test_a_subscription_of_a_device_has_no_copy(self):
        self.edit(lambda st: tpl(st, T2, None, name="Подписка", sub=rec("vless", "hy2")))
        self.issue(T2, ["device:" + self.dids[0], "user:" + self.uids[1]])
        dry = ops.template_delete(None, T2, outcome="unlink", dry=True)
        self.assertEqual(dry["sub_inherit"], [{"level": "device", "id": self.dids[0], "name": "Телефон 0"}])
        res = ops.template_delete(None, T2, want_ver=self.tver(T2), outcome="unlink")
        st = self.st()
        self.assertNotIn("cfg", self.D(0, st))
        self.assertEqual(self.U(1, st)["cfg"]["sub"], {"own": rec("vless", "hy2")})
        self.assertEqual(res["warnings"], [tr("gw_cfg.tpl_sub_inherit", n=1).split("|")[0].replace("{n}", "1")])
        self.assertEqual([x["device"]["id"] for x in res["changes"]["sub"]], [self.dids[0]])

    def test_not_issued_needs_no_outcome(self):
        self.edit(lambda st: tpl(st, T2, path(via="pool"), name="Ничей"))
        ops.template_delete(None, T2, want_ver=self.tver(T2))
        self.assertIsNone(templates.find(self.st(), T2))
        e = self.refused(ops.template_delete, None, T2, want_ver="x")
        self.assertEqual((e.status, e.key), (404, "gone"))


class UnlinkTest(Case):
    def test_a_group_takes_the_path_of_its_template(self):
        self.edit(lambda st: group(st, UG1, [self.uids[0]], name="Дети"))
        g = ugroups.find(self.st(), UG1)
        ops.cfg_set(None, "ugroup", UG1, "path", tpl=T1, want_ver=ugroups.ver(g))
        self.assertEqual(self.U(0)["cfg_src"]["route"]["src"], "tpl:%s@ug:%s" % (T1, UG1))
        res = ops.template_unlink(None, "ugroup", UG1, "path", want_ver=ugroups.ver(ugroups.find(self.st(), UG1)))
        g = ugroups.find(self.st(), UG1)
        self.assertEqual((g["path"], g.get("cfg")), (path(via="group:" + G), None))
        self.assertEqual((res["changes"]["path"], self.U(0)["cfg_src"]["route"]["src"]), ([], "ug:" + UG1))

    def test_a_subscription_of_a_user_becomes_his_own(self):
        self.edit(lambda st: tpl(st, T2, None, name="Подписка", sub=rec("hy2", "vless", title="Семья")))
        ops.cfg_set(None, "user", self.uids[0], "sub", tpl=T2, want_ver=cfg.ver(self.U(0), "sub"))
        res = ops.template_unlink(None, "user", self.uids[0], "sub", want_ver=cfg.ver(self.U(0), "sub"))
        self.assertEqual(self.U(0)["cfg"], {"sub": {"own": rec("hy2", "vless", title="Семья")}})
        self.assertEqual((res["sub"]["src"], res["changes"]["sub"]), ("own", []))

    def test_what_cannot_be_unlinked(self):
        self.edit(lambda st: tpl(st, T2, None, name="Подписка", sub=rec("hy2")))
        ops.cfg_set(None, "device", self.dids[0], "sub", tpl=T2, want_ver=cfg.ver(self.D(0), "sub"))
        e = self.refused(ops.template_unlink, None, "device", self.dids[0], "sub", want_ver=cfg.ver(self.D(0), "sub"))
        self.assertEqual((e.status, e.data["field"]), (400, "section"))
        self.assertIn("следующих выпусках", str(e))
        e = self.refused(ops.template_unlink, None, "user", self.uids[1], "path", want_ver=cfg.ver(self.U(1), "path"))
        self.assertEqual((e.status, e.key, str(e)), (400, "field", tr("gw_cfg.not_linked")))
        self.issue(T1, ["user:" + self.uids[1]])
        e = self.refused(ops.template_unlink, None, "user", self.uids[1], "path", want_ver="x")
        self.assertEqual((e.status, e.key), (409, "object_changed"))
        e = self.refused(ops.template_unlink, None, "user", "u-00000000", "path", want_ver="x")
        self.assertEqual((e.status, e.key), (404, "gone"))


    def test_a_member_without_a_link_is_not_cut_from_his_group(self):
        """REV-3316-a4 З-1: the path of his group (a mark, no link of his own) — «Отвязать» is 400 ``section``,
        nothing written; he stays in the path of his group."""
        self.edit(lambda st: group(st, UG1, [self.uids[0]], path(via="group:" + G2), name="Дети"))
        ops._change(None, lambda new, sec: None)
        self.assertEqual(self.U(0)["cfg_src"]["route"]["src"], "ug:" + UG1)
        before = raw_state()
        for dry in (True, False):
            e = self.refused(ops.template_unlink, None, "user", self.uids[0], "path", dry=dry,
                             want_ver=cfg.ver(self.U(0), "path"))
            self.assertEqual((e.status, e.key, e.data["field"], str(e)),
                             (400, "field", "section", tr("gw_cfg.not_linked")))
        self.assertEqual(raw_state(), before)

    def test_a_link_to_a_template_gone_shows_the_change_of_the_subscription(self):
        """REV-3316-a4 П-1: the user's link to a template that is gone stops his chain (the rows as without a
        recipe); «Отвязать» lets the chain go on to his group's template — the dry run shows it in ``changes.sub``."""
        def start(st):
            tpl(st, T2, None, name="Подписка", sub=rec("hy2", "vless"))
            group(st, UG1, [self.uids[0]], name="Дети")
            st["gateway"]["ugroups"]["items"][0]["cfg"] = {"sub": {"tpl": T2}}
            model.find_user(st, self.uids[0])["cfg"] = {"sub": {"tpl": "t-999999"}}
        self.edit(start)
        card = cfg.effective(self.st(), "device", self.D(0), pool={})["sub"]
        self.assertEqual((card["value"], [x["why"] for x in card["skipped"]]), (None, ["no_tpl"]))
        dry = ops.template_unlink(None, "user", self.uids[0], "sub", dry=True)
        self.assertEqual([x["device"]["id"] for x in dry["changes"]["sub"]], [self.dids[0]])
        ops.template_unlink(None, "user", self.uids[0], "sub", want_ver=dry["ver"])
        card = cfg.effective(self.st(), "device", self.D(0), pool={})["sub"]
        self.assertEqual((card["src"], card["from"][0]["level"], card["value"]), ("tpl", "ugroup", rec("hy2", "vless")))


class TemplateWriteTest(Case):
    def test_9_a_section_of_a_later_version_is_refused_with_words(self):
        """SPEC Ф2 (9): ``PUT`` of a template with the section ``rules`` or ``limits`` — refused with words; POST too."""
        for sec in ("rules", "limits"):
            e = self.refused(ops.template_put, None, T1, {"sections": {"path": path(), sec: {}}},
                             want_ver=self.tver(T1))
            self.assertEqual((e.status, e.data["field"]), (400, "sections." + sec))
            self.assertIn("следующих выпусках", str(e))
            e = self.refused(ops.template_add, None, {"name": "Новый", "sections": {sec: {}}})
            self.assertIn("следующих выпусках", str(e))

    def test_put_keeps_the_sections_of_a_later_version(self):
        self.edit(lambda st: templates._raw(st, T1).update(sections={"path": path(), "limits": {"gb": 5}}, note="н"))
        ops.template_put(None, T1, {"name": "Семья 2", "sections": {"path": path(via="pool")}}, want_ver=self.tver(T1))
        raw = templates._raw(self.st(), T1)
        self.assertEqual((raw["name"], raw["sections"], raw["note"]),
                         ("Семья 2", {"path": path(via="pool"), "limits": {"gb": 5}}, "н"))

    def test_add_and_a_copy_of_a_builtin(self):
        t = ops.template_add(None, {"name": "Новый", "sections": {"path": path(via="pool")}})["template"]
        self.assertEqual((t["name"], t["from_builtin"]), ("Новый", None))
        c = ops.template_add(None, {"from_builtin": "b-ru-direct"})["template"]
        self.assertEqual((c["name"], c["from_builtin"]), ("Россия напрямую (копия)", "b-ru-direct"))
        for body in ({"from_builtin": "b-ru-direct", "name": "x"}, {"name": "x", "ver": "1"}, {"from_builtin": "b-x"}):
            e = self.refused(ops.template_add, None, body)
            self.assertEqual(e.status, 400, body)
        self.assertIn("GW template add: «Россия напрямую (копия)»", journal())

    def test_removing_the_path_of_an_issued_template_blocks(self):
        """CONTRACT §9 п. 3: the section went by an edit — the source is broken: block + ``cfg_warn``, said in the
        dry run (``changes.block``)."""
        self.issue(T1, ["user:" + self.uids[0]])
        d = ops.template_put(None, T1, {"sections": {}}, dry=True)
        self.assertEqual([(x["device"]["id"], x["why"]) for x in d["changes"]["block"]],
                         [(self.dids[0], "bad_section"), (self.dids[0], "bad_section")])
        ops.template_put(None, T1, {"sections": {}}, want_ver=self.tver(T1))
        self.assertEqual(self.U(0)["route"], cfg.SAFE_ROUTE)


class RouteDirectOkTest(Case):
    """REV-3316-a2 (итог правок): CLI ``gw user|device route … inherit``, MCP ``user_route``/``device_route`` and the
    bot go through ``ops.user_route``/``device_route`` — «как выше» of a member past the exits needs ``direct_ok`` there
    too (the rule of ``policy_ops.set_route``, ``cfg.route_direct``); стенд T-3316 — an explicit route too."""

    def setUp(self):
        super().setUp()
        self.edit(lambda st: group(st, UG1, [self.uids[0]], name="Семья"))
        ops.user_route(None, self.uids[0], "pool")                             # his own route
        ops.cfg_set(None, "ugroup", UG1, "path", value=path(via="direct"), direct_ok=True,
                    want_ver=ugroups.ver(ugroups.find(self.st(), UG1)))

    def test_inherit_of_a_member_past_the_exits(self):
        before = raw_state()
        with self.assertRaises(KaskadError) as cm:
            ops.user_route(None, self.uids[0], "inherit")
        e = cm.exception
        self.assertEqual((e.key, e.status, e.data["need"]), ("direct_ok", 409, "direct_ok"))
        self.assertEqual([x["device"]["id"] for x in e.data["direct"]], [self.dids[0]])
        self.assertEqual(str(e), "1 устройство пойдёт мимо выходов — подтвердите.")
        self.assertEqual(raw_state(), before)
        self.assertNotIn("ведёт мимо выходов, подтверждено", journal())
        res = ops.user_route(None, self.uids[0], "inherit", direct_ok=True)
        self.assertEqual((res["user"]["route"]["via"], self.U(0)["cfg_src"]["route"]["src"]), ("direct", "ug:" + UG1))
        self.assertIn("«П0» (%s) — «как выше» ведёт мимо выходов, подтверждено (устройств: 1)" % self.uids[0], journal())

    def test_a_device_of_a_template(self):
        self.edit(lambda st: tpl(st, T2, path(via="direct"), name="Напрямую"))
        ops.cfg_set(None, "device", self.dids[1], "path", tpl=T2, want_ver=cfg.ver(self.D(1), "path"),
                    direct_ok=True)
        ops.device_route(None, self.dids[1], "pool")
        with self.assertRaises(KaskadError) as cm:
            ops.device_route(None, self.dids[1], "inherit")
        self.assertEqual(cm.exception.key, "direct_ok")
        self.assertEqual(ops.device_route(None, self.dids[1], "inherit", direct_ok=True)["device"]["route"]["via"],
                         "direct")

    def test_inherit_of_a_device_of_a_member(self):
        """REV-3316-a4 С-1: the mark is on the user (his group), the device «как выше» takes his route — «inherit» of
        the device past the exits needs ``direct_ok`` too: ``ops.device_route`` (CLI, MCP, the bot) and the old
        window (``policy_ops.set_route``). An explicit route of the device is its own choice — as ever."""
        ops.user_route(None, self.uids[0], "inherit", direct_ok=True)          # he is in the path of his group
        ops.device_route(None, self.dids[0], "group:" + G, "block")
        before = raw_state()
        for call in (lambda: ops.device_route(None, self.dids[0], "inherit"),
                     lambda: policy_ops.set_route(None, "device", self.dids[0], "inherit")):
            with self.assertRaises(KaskadError) as cm:
                call()
            e = cm.exception
            self.assertEqual((e.key, e.status, e.data["need"]), ("direct_ok", 409, "direct_ok"))
            self.assertEqual([x["device"]["id"] for x in e.data["direct"]], [self.dids[0]])
            self.assertEqual(raw_state(), before)
        ops.device_route(None, self.dids[0], "inherit", direct_ok=True)
        self.assertEqual(model.route_of(self.st(), self.D(0))["via"], "direct")
        self.assertIn("ведёт мимо выходов, подтверждено (устройств: 1)", journal())
        ops.device_route(None, self.dids[0], "group:" + G, "block")
        with self.assertRaises(KaskadError) as cm:                             # explicit: a window too (T-3316)
            ops.device_route(None, self.dids[0], "direct")
        self.assertEqual(cm.exception.key, "direct_ok")
        ops.device_route(None, self.dids[0], "direct", direct_ok=True)
        self.assertIn("свой маршрут ведёт мимо выходов, подтверждено (устройств: 1)", journal())

    def test_an_own_choice_and_the_node_past_the_exits_need_direct_ok(self):
        """Стенд T-3316 (решение координатора 03.11): an explicit «напрямую» and «как выше» to the node's «напрямую»
        over a path through the exits — 409 ``direct_ok`` as «как выше» of a source; nothing further past the exits
        (already so, or back to the exits) — no window."""
        for call in (lambda: ops.user_route(None, self.uids[1], "direct"),
                     lambda: ops.user_route(None, self.uids[1], "pool", "direct")):
            before = raw_state()
            with self.assertRaises(KaskadError) as cm:
                call()
            self.assertEqual((cm.exception.key, cm.exception.data["need"]), ("direct_ok", "direct_ok"))
            self.assertEqual([x["device"]["id"] for x in cm.exception.data["direct"]], [self.dids[1]])
            self.assertEqual(raw_state(), before)
        ops.user_route(None, self.uids[1], "direct", direct_ok=True)
        ops.user_route(None, self.uids[1], "direct")                           # already so: no window
        ops.user_route(None, self.uids[1], "pool")                             # back through the exits
        ops.default_route(None, "direct", direct_ok=True)                       # the node: the same consent (03.11)
        with self.assertRaises(KaskadError):                                   # «как выше» — the node's «напрямую»
            ops.user_route(None, self.uids[1], "inherit")
        ops.user_route(None, self.uids[1], "inherit", direct_ok=True)
        self.assertIsNone(self.U(1)["route"])

    def test_only_the_devices_of_the_route(self):
        """The route of one user lists his devices only: what the compile of a state edited by hand gives to others is
        not this write's to ask for."""
        def by_hand(st):                                                       # П2 into «Семья», not compiled
            ugroups._raw(st, UG1)[1].update(users=[self.uids[0], self.uids[2]], path=path(via="pool", fail="direct"))
        self.edit(by_hand)
        ops.user_route(None, self.uids[1], "group:" + G)                       # П1: through the exits — no window
        self.assertEqual(self.U(1)["route"]["via"], "group:" + G)
        self.assertEqual(model.route_of(self.st(), self.D(2))["fail"], "direct")  # П2 got the group's by the compile

    def test_the_old_window_is_the_same_rule(self):
        with mock.patch.object(cfg, "route_direct", wraps=cfg.route_direct) as m:
            with self.assertRaises(KaskadError):
                policy_ops.set_route(None, "user", self.uids[0], "inherit")
            with self.assertRaises(KaskadError):
                ops.user_route(None, self.uids[1], "direct")
        self.assertEqual(m.call_count, 2)


class LaterAtOnceTest(Case):
    """Стенд T-3316 (заметно): «Отвязать» подписку группы — отказ 400 «в следующих выпусках» пришёл через 10 с: его
    проверка шла под блокировкой состояния, а её держали запись или перезапуск после ответа панели. Отказ зависит только
    от уровня и раздела — теперь он до блокировки: сразу, и пока состояние занято (так же свой рецепт группы в PUT cfg)."""

    def test_refused_at_once_while_the_state_is_busy(self):
        self.edit(lambda st: group(st, UG1, [self.uids[0]], name="Семья"))
        held, done = threading.Event(), threading.Event()

        def busy():
            with state.locked():
                held.set()
                done.wait(30)
        th = threading.Thread(target=busy, daemon=True)
        th.start()
        self.assertTrue(held.wait(5))
        try:
            for call in (lambda: ops.template_unlink(None, "ugroup", UG1, "sub", want_ver="x"),
                         lambda: ops.template_unlink(None, "device", self.dids[0], "sub", dry=True),
                         lambda: ops.cfg_set(None, "ugroup", UG1, "sub", value={"own": rec("vless")}, want_ver="x")):
                t0 = time.monotonic()
                with self.assertRaises(KaskadError) as cm:
                    call()
                self.assertLess(time.monotonic() - t0, 1.0)
                self.assertEqual((cm.exception.key, cm.exception.status), ("field", 400))
                self.assertIn("в следующих выпусках", str(cm.exception))
        finally:
            done.set()
            th.join(10)


class SchemeRulesTest(RfCase):
    """The intent ``rules`` «как выше» of a member: the words name the group (not «по умолчанию узла»); a pair his
    group gives already stays the group's (no write would make it «своё»)."""

    def setUp(self):
        super().setUp()
        self.node(enabled=False)

    def member(self, own_pair):
        with state.transaction() as st:
            u1 = model.find_user(st, "u-00000001")
            group(st, UG1, [u1["id"]], path(via="pool", rules="ru_direct"), name="Семья")
            u1.pop("ru_via", None)
            if own_pair:
                model.set_profile(u1, "all_exit")                  # her own pair: «всё через выход», no ru_via
            else:
                u1.pop("rules", None)
            cfg.compile(st, [], {})

    def test_the_words_name_the_group(self):
        self.member(own_pair=True)
        res = scheme.dry_run([{"type": "rules", "user": "u-00000001", "profile": "inherit"}])
        text = res["results"][0]["text"]
        self.assertIn("как у группы «Семья»: «Россия напрямую»", text)
        self.assertNotIn("по умолчанию узла", text)

    def test_a_pair_of_the_group_stays_the_groups(self):
        self.member(own_pair=False)
        self.assertEqual(model.find_user(state.load(), "u-00000001")["cfg_src"]["ru"]["src"], "ug:" + UG1)
        res = scheme.dry_run([{"type": "rules", "user": "u-00000001", "profile": "inherit"}])
        self.assertFalse(res["results"][0]["changed"])
        self.assertIn("как у группы «Семья»", res["results"][0]["text"])


class SubDiffTest(unittest.TestCase):
    """``changes.sub`` (CONTRACT §4): the devices whose lines change by the recipe."""

    def setUp(self):
        self.st, self.u, self.d = world()
        self.d2 = model.add_device(self.st, self.u[0], "Ноутбук")["id"]
        tpl(self.st, T1, None, name="Подписка", sub=rec("hy2", "vless"))

    def changed(self, fn):
        new = copy.deepcopy(self.st)
        fn(new)
        return sorted(x["device"]["id"] for x in cfg.sub_diff(self.st, new))

    def test_who_is_listed(self):
        link = lambda o: o.setdefault("cfg", {}).update(sub={"tpl": T1})              # noqa: E731
        self.assertEqual(self.changed(lambda s: link(model.find_user(s, self.u[0]))), sorted([self.d[0], self.d2]))
        # one device of П0 by a template: the order of his whole body changes — both devices
        self.assertEqual(self.changed(lambda s: link(model.find_device(s, self.d2))), sorted([self.d[0], self.d2]))
        model.find_user(self.st, self.u[1])["cfg"] = {"sub": {"own": rec("hy2", "vless")}}
        self.assertEqual(self.changed(lambda s: link(model.find_user(s, self.u[1]))), [])     # the same recipe
        self.assertEqual(self.changed(lambda s: model.find_user(s, self.u[1]).update(
            cfg={"sub": {"own": rec("hy2", "vless", title="Дом")}})), [self.d[1]])         # the title only

    def test_a_node_without_recipes_pays_nothing(self):
        st, _u, _d = world()
        with mock.patch.object(cfg, "_sub_sigs") as m:
            self.assertEqual(cfg.sub_diff(st, copy.deepcopy(st)), [])
        self.assertFalse(m.called)


class CardSubTest(unittest.TestCase):
    """The card's «Подписка» by fields (SPEC §2 п. 8, решение 01.11; CONTRACT §6.2) — the walk of
    ``subrecipe._walk`` of lane Б itself (REV-3316-a4 П-2)."""

    def setUp(self):
        self.st, self.u, self.d = world()
        group(self.st, UG1, [self.u[0]], name="Семья")
        tpl(self.st, T1, None, name="Порядок", sub=rec("awg2", "wg", title="Группа"))
        tpl(self.st, T2, None, name="Имя", sub={"v": 1, "title": "Телефон", "rows": []})
        ugroups._raw(self.st, UG1)[1]["cfg"] = {"sub": {"tpl": T1}}

    def card(self, level="device", ref=None):
        obj = cfg.find_level(self.st, level, ref or self.d[0])
        return cfg.effective(self.st, level, obj, pool={})["sub"]

    def test_a_title_only_of_the_user_keeps_the_rows_of_the_group(self):
        model.find_user(self.st, self.u[0])["cfg"] = {"sub": {"own": {"v": 1, "title": "Мамина", "rows": []}}}
        c = self.card()
        self.assertEqual((c["src"], c["tpl"], c["from"][0]["level"], c["value"]),
                         ("tpl", {"id": T1, "name": "Порядок"}, "ugroup", rec("awg2", "wg", title="Группа")))
        self.assertEqual((c["title"]["value"], c["title"]["src"], c["title"]["from"][0]["level"]),
                         ("Мамина", "own", "user"))
        self.assertEqual([s["why"] for s in c["skipped"]], ["no_rows"])

    def test_a_title_only_template_of_a_device(self):
        model.find_user(self.st, self.u[0])["cfg"] = {"sub": {"own": rec("hy2", "vless")}}
        model.find_device(self.st, self.d[0])["cfg"] = {"sub": {"tpl": T2}}
        c = self.card()
        self.assertEqual((c["src"], c["from"][0]["level"], c["title"]["value"]), ("own", "user", "Группа"))
        self.assertEqual(c["skipped"], [{"level": "device", "id": self.d[0], "why": "no_rows"}])

    def test_a_link_to_a_template_that_is_gone_stops_the_chain(self):
        model.find_user(self.st, self.u[0])["cfg"] = {"sub": {"own": rec("hy2")}}
        model.find_device(self.st, self.d[0])["cfg"] = {"sub": {"tpl": "t-999999"}}
        c = self.card()
        self.assertEqual((c["value"], c["src"], c["from"][0]["level"], c["tpl"]),
                         (None, "tpl", "device", {"id": "t-999999", "name": "t-999999"}))
        self.assertEqual(c["skipped"], [{"level": "device", "id": self.d[0], "why": "no_tpl"}])

    def test_rows_of_a_later_version_pass_to_the_group_and_the_group_level(self):
        model.find_user(self.st, self.u[0])["cfg"] = {"sub": {"own": rec("xx1", "xx2")}}
        c = self.card("user", self.u[0])
        self.assertEqual((c["src"], c["from"][0]["level"]), ("tpl", "ugroup"))
        g = self.card("ugroup", UG1)
        self.assertEqual((g["src"], g["from"], g["title"]["value"]),
                         ("tpl", [{"level": "ugroup", "id": UG1, "name": "Семья"}], "Группа"))
        self.assertEqual(self.card("device", self.d[1])["src"], "default")       # П1 — not in a group, no recipe


class OneChainTest(CardSubTest):
    """CONTRACT §6.2: the card (``cfg.effective(...)["sub"]``) and the subscription (``subrecipe.effective``, ``title``
    of lane Б) say the same — ``value``, ``src``, ``tpl``, ``from`` of the rows and the title — on every case of the card
    above and on random levels; the mirror ``_sub_field`` (user and group cards, «Что изменится») walks the same."""

    def agree(self):
        for d in self.st["gateway"]["devices"]:
            c = cfg.effective(self.st, "device", d, pool={})["sub"]
            e = subrecipe.effective(self.st, d)
            self.assertEqual([c[k] for k in ("value", "src", "tpl", "from")], [e[k] for k in ("value", "src", "tpl", "from")],
                             d["id"])
            u = model.find_user(self.st, d["user"])
            self.assertEqual(c["title"]["value"], subrecipe.title(self.st, u), d["id"])
            self.assertEqual(c["skipped"], e["skipped"], d["id"])
            # the device card IS the walk of Б; the mirror ``_sub_field`` (the user and group cards, «Что изменится»)
            # must walk the same: the rows and the title of ``_sub_sigs`` = those of the subscription
            hit, _sk = cfg._sub_field(cfg.templates(self.st), cfg._sub_chain("device", d, u, self.ug_of().get(u["id"])),
                                      cfg._rows_of)
            self.assertEqual(hit[3] if hit else None, e["read"] if e["read"] and e["read"]["rows"] else None, d["id"])
            self.assertEqual(cfg._sub_sigs(self.st)[d["id"]][2], subrecipe.title(self.st, u), d["id"])
        for o in self.st["gateway"]["users"]:
            c, e = cfg.effective(self.st, "user", o, pool={})["sub"], subrecipe.effective(self.st, {"user": o["id"]})
            self.assertEqual([c[k] for k in ("src", "tpl", "from", "skipped")],
                             [e[k] for k in ("src", "tpl", "from", "skipped")], o["id"])

    def ug_of(self):
        return cfg._groups_of_users(self.st)

    def card(self, level="device", ref=None):
        out = CardSubTest.card(self, level, ref)
        self.agree()
        return out

    def test_random_levels(self):
        import random
        rnd = random.Random(1316)
        recs = [None, {"own": rec("hy2")}, {"own": {"v": 1, "title": "Имя", "rows": []}}, {"own": rec("xx")},
                {"own": "x"}, {"tpl": T1}, {"tpl": T2}, {"tpl": "t-999999"}, {"tpl": 5}, {"x": 1}]
        for _ in range(200):
            for o in list(self.st["gateway"]["users"]) + list(self.st["gateway"]["devices"]) + \
                    [ugroups._raw(self.st, UG1)[1]]:
                c = rnd.choice(recs)
                if c is None:
                    o.pop("cfg", None)
                else:
                    o["cfg"] = {"sub": copy.deepcopy(c)}
            self.agree()


class IdNewlineTest(unittest.TestCase):
    """REV-3316-b2 П-1: «$» of a regex takes a trailing newline — an id «t-…\\n» / «ug-…\\n» does not act."""

    def test_ids_with_a_newline(self):
        st, u, _d = world()
        tpl(st, T1 + "\n", path(via="pool"), name="Хвост")
        group(st, UG1 + "\n", [u[0]], path(via="pool"), name="Хвост")
        self.assertEqual((cfg.templates(st), cfg.template(st, T1 + "\n")), ({}, None))
        self.assertEqual(ugroups.load(st), [])
        model.find_user(st, u[1])["cfg"] = {"path": {"tpl": T1 + "\n"}}
        cfg.compile(st, [], {})
        self.assertEqual(model.find_user(st, u[1])["route"], cfg.SAFE_ROUTE)         # a link to nothing: block
        with self.assertRaises(KaskadError):
            cfg.parse_targets(["ugroup:" + UG1 + "\n"])


class ApiTest(Case):
    def call(self, method, path_, body=None, query=None):
        snapshot.forget()
        r, m = routes.find(method, path_)
        self.assertIsInstance(r, routes.Route, path_)
        resp = r.handler(Request(method, path_, query=query or {},
                                 body=json.dumps(body).encode() if body is not None else b"", match=m))
        return json.loads(resp.body)

    def bad(self, method, path_, body=None, query=None):
        with self.assertRaises(HttpError) as cm:
            self.call(method, path_, body, query)
        return cm.exception

    def test_the_list_and_one(self):
        self.issue(T1, ["user:" + self.uids[0]])
        doc = self.call("GET", "/api/gw/templates")
        self.assertEqual((doc["max"], [t["id"] for t in doc["builtin"]]), (50, ["b-exits", "b-ru-direct", "b-sub-vless-awg"]))
        t = doc["items"][0]
        self.assertEqual(sorted(t), ["from_builtin", "id", "issued", "name", "sections", "ver"])
        self.assertEqual(t["issued"], [{"level": "user", "id": self.uids[0], "name": "П0", "sections": ["path"]}])
        self.assertEqual(self.call("GET", "/api/gw/templates/" + T1), t)
        e = self.bad("GET", "/api/gw/templates/t-999999")
        self.assertEqual((e.status, e.code), (404, "gone"))

    def test_the_ver_of_a_builtin_is_of_its_record(self):
        """The stitch with В1 (``gw template show``, the panel): the ``ver`` of a built-in one — of its record in the
        code, one in RU and EN — and that is what a «Выдать» of it compares (``issue_ver``)."""
        rec_ = [b for b in templates.BUILTIN if b["id"] == "b-exits"][0]
        b = self.call("GET", "/api/gw/templates/b-exits")
        self.assertEqual((b["ver"], b["issued"], b["name"]), (templates.ver(rec_), [], "Всё через выходы"))
        with mock.patch.dict("os.environ", {"KASKAD_LANG": "en"}):
            with mock.patch("kaskad.i18n.get_lang", return_value="en"):
                self.assertEqual(self.call("GET", "/api/gw/templates/b-exits")["ver"], templates.ver(rec_))
        self.assertEqual(cfg.any_tpl_ver(None, "b-exits"), templates.ver(rec_))

    def test_add_put_delete(self):
        t = self.call("POST", "/api/gw/templates", {"name": "Дом", "sections": {"path": path(via="pool")}})["template"]
        self.assertEqual((t["name"], t["issued"]), ("Дом", []))
        c = self.call("POST", "/api/gw/templates", {"from_builtin": "b-sub-vless-awg"})["template"]
        self.assertEqual(c["from_builtin"], "b-sub-vless-awg")
        e = self.bad("POST", "/api/gw/templates", {"name": "x", "sections": {"limits": {}}})
        self.assertEqual((e.status, e.code), (400, "field"))
        d = self.call("PUT", "/api/gw/templates/" + t["id"], {"name": "Дом 2"}, {"dry": "1"})
        self.assertEqual((d["dry"], d["ver"]), (True, t["ver"]))
        res = self.call("PUT", "/api/gw/templates/" + t["id"], {"name": "Дом 2", "ver": t["ver"]})
        self.assertEqual((res["template"]["name"], res["ver"]), ("Дом 2", res["template"]["ver"]))
        self.assertIn("warnings", res)
        e = self.bad("PUT", "/api/gw/templates/" + t["id"], {"name": "Дом 3", "ver": t["ver"]})
        self.assertEqual((e.status, e.code), (409, "object_changed"))
        for body in ({"name": "x"}, {"ver": "x"}, {"ver": "x", "name": "y", "outcome": "unlink"}):
            e = self.bad("PUT", "/api/gw/templates/" + t["id"], body)
            self.assertEqual(e.status, 400, body)
        self.call("POST", "/api/gw/templates/%s/issue" % t["id"], {"targets": ["user:" + self.uids[0]],
                                                                     "ver": self.call("POST", "/api/gw/templates/%s/issue" % t["id"], {"targets": ["user:" + self.uids[0]]}, {"dry": "1"})["ver"]})
        e = self.bad("DELETE", "/api/gw/templates/" + t["id"], {"ver": res["ver"]})
        self.assertEqual((e.status, e.code, e.data["need"]), (409, "need", "outcome"))
        out = self.call("DELETE", "/api/gw/templates/" + t["id"], {"ver": res["ver"], "outcome": "unlink"})
        self.assertEqual((out["template"]["id"], [x["id"] for x in out["issued"]]), (t["id"], [self.uids[0]]))
        e = self.bad("DELETE", "/api/gw/templates/" + t["id"], {"ver": res["ver"]})
        self.assertEqual((e.status, e.code), (404, "gone"))
        r, _m = routes.find("DELETE", "/api/gw/templates/b-exits")             # a built-in one is never written
        self.assertNotIsInstance(r, routes.Route)

    def test_issue_and_unlink(self):
        q = {"targets": ["user:" + self.uids[0]], "grant": ["vless"]}
        d = self.call("POST", "/api/gw/templates/%s/issue" % T1, q, {"dry": "1"})
        self.assertEqual((d["dry"], d["copy"], sorted(d["changes"])), (True, False,
                                                                        ["block", "direct", "grant", "path", "sub"]))
        res = self.call("POST", "/api/gw/templates/%s/issue" % T1, dict(q, ver=d["ver"]))
        self.assertEqual((res["template"], res["ver"]), ({"id": T1, "name": "Семья"}, self.tver(T1)))
        for body in (dict(q, mode="link", ver="x"), dict(q, targets=["user:П0"], ver="x"), dict(q, grant="vless", ver="x")):
            e = self.bad("POST", "/api/gw/templates/%s/issue" % T1, body)
            self.assertEqual((e.status, e.code), (400, "field"), body)
        e = self.bad("POST", "/api/gw/templates/%s/issue" % T1, q)
        self.assertEqual((e.status, e.code), (400, "ver_required"))
        b = self.call("POST", "/api/gw/templates/b-exits/issue", {"targets": ["user:" + self.uids[1]]}, {"dry": "1"})
        self.assertTrue(b["copy"])
        doc = self.call("GET", "/api/gw/cfg/user/" + self.uids[0])
        u = self.call("POST", "/api/gw/cfg/user/%s/unlink" % self.uids[0], {"section": "path"}, {"dry": "1"})
        self.assertEqual((u["dry"], u["ver"], u["changes"]["path"]), (True, doc["path"]["ver"], []))
        u = self.call("POST", "/api/gw/cfg/user/%s/unlink" % self.uids[0], {"section": "path", "ver": doc["path"]["ver"]})
        self.assertEqual(u["path"]["route"]["src"], "own")
        for body in ({"section": "path", "ver": "x", "value": 1}, {"section": "x", "ver": "x"}):
            e = self.bad("POST", "/api/gw/cfg/user/%s/unlink" % self.uids[0], body)
            self.assertEqual((e.status, e.code), (400, "field"), body)

    def test_the_consent_reaches_the_change(self):
        """⚠РФ and «мимо выходов» of the bodies of the templates reach ``ops._change`` (a mutation dropping them in the
        API makes this red)."""
        tick = {"confirm_not_rf": True, "orgs": ["meta"], "direct_ok": True}
        with mock.patch.object(ops, "_change", wraps=ops._change) as ch:
            d = self.call("POST", "/api/gw/templates/%s/issue" % T1, {"targets": ["user:" + self.uids[0]]}, {"dry": "1"})
            self.call("POST", "/api/gw/templates/%s/issue" % T1, dict(tick, targets=["user:" + self.uids[0]],
                                                                       ver=d["ver"]))
            self.call("PUT", "/api/gw/templates/" + T1, dict(tick, name="Семья 2", ver=self.tver(T1)))
            self.call("DELETE", "/api/gw/templates/" + T1, dict(tick, ver=self.tver(T1), outcome="inherit"))
        self.assertEqual(ch.call_count, 3)
        for c in ch.call_args_list:
            self.assertEqual((c.kwargs["rf"]["confirm"], c.kwargs["rf"]["orgs"]), (True, ["meta"]))

    def test_the_plan_of_the_subscription(self):
        with mock.patch("kaskad.panel.userpage.sub_plan", return_value={"user": {"id": self.uids[0]}}) as m:
            self.assertEqual(self.call("GET", "/api/gw/users/%s/sub/plan" % self.uids[0]),
                             {"user": {"id": self.uids[0]}})
        self.assertEqual(m.call_args.args[0], self.uids[0])
        e = self.bad("GET", "/api/gw/users/u-00000000/sub/plan")
        self.assertEqual((e.status, e.code), (404, "gone"))


class GroupDeleteWindowTest(unittest.TestCase):
    """REV-3316-a2 П-4: the window of the deletion of a group of exits says the templates and the groups of users whose
    path points at it (``need.refs.templates`` / ``ugroups``), not only the people — RU and EN."""

    def test_the_refs_of_the_levels_are_shown(self):
        import os
        base = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "lib",
                            "kaskad", "panel", "static", "pages")
        with open(os.path.join(base, "exits-groups.js"), encoding="utf-8") as f:
            js = f.read()
        self.assertIn('t("ep.delRefsLvl", { t: (r.templates || []).length, g: (r.ugroups || []).length })', js)
        for lang in ("ru", "en"):
            with open(os.path.join(base, "exits-groups-i18n-%s.js" % lang), encoding="utf-8") as f:
                text = f.read()
            self.assertRegex(text, r'"ep\.delRefsLvl": "[^"]*\{t\}[^"]*\{g\}', lang)


if __name__ == "__main__":
    unittest.main()
