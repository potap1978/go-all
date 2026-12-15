"""«Мимо выходов» везде с согласием (решение координатора 03.11, GOAL-2026-11-02; REV-merge-16-into-17 З2, З3, П1–П7).

The node's default route — ``gw route``, MCP ``default_route_set`` (``ops.default_route``), the panel's ``PUT
/api/gw/route`` (``policy_ops.set_route``) and the scheme (``POST /api/scheme/apply``) — went past the exits with a
warning at most: now the rule of every writer of the route (CONTRACT §3 п. 2, §10 п. 6): more past the exits than
before — 409 ``direct_ok`` (``data.default``, ``data.direct`` — the devices on the node's route, maybe none), nothing
written; with the consent — written and said in the journal. The scheme asks for the routes of users and devices the
same way (``cfg.route_direct``, ``cfg.users_direct``).

«Что изменится» says it before the write (З2): ``changes.direct_users`` — the users whose next devices go past the exits
with none of theirs listed (``gw template issue`` without ``--yes`` names them and asks for ``--direct-ok`` too, the
dry runs of the panel carry them); the refusal of a mixed group names its members without devices too (П7).

On the code before the fix every ``test_*`` here is red but the «asks nothing» ones."""

import json
import os
import shutil
import tempfile
import unittest
from unittest import mock

from kaskad import errors, state
from kaskad.gw import cfg, model, ops, policy_ops, templates, ugroups
from kaskad.i18n import use_lang
from kaskad.panel import scheme
from kaskad.panel.routes import HttpError
from tests import jsparts
from tests import test_3316_direct_nodev as N
from tests.test_3316_levels_ui import APP, HAS_NODE, run, scope
from tests.test_i18n_terms_sh import bash4

run_cli = N.run_cli
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
NODE_TEXT = "Маршрут узла по умолчанию пойдёт мимо выходов — подтвердите."


class NodeRouteCliTest(N.NoDeviceCase):
    """``gw route`` (CLI, MCP ``default_route_set``, the core ``ops.default_route``)."""

    def node(self):
        return state.load()["gateway"]["routes"]["default"]

    def test_direct_needs_the_consent_even_with_nobody_on_it(self):
        before = self.frozen()
        for argv in (("direct",), ("pool", "--fail", "direct")):
            rc, out, err = run_cli("gw", "route", *argv)
            self.assertEqual((rc, out), (errors.CONFLICT, ""), (argv, err))
            self.assertIn(NODE_TEXT, err)
            self.assertIn("Повторите с --direct-ok, если это и нужно.", err)
        rc, out, _ = run_cli("gw", "route", "direct", "--json")
        self.assertEqual((rc, json.loads(out)["data"]), (errors.CONFLICT, {"need": "direct_ok", "direct": [],
                                                                          "default": True}))
        with use_lang("en"):
            rc, _, err = run_cli("gw", "route", "direct")
        self.assertIn("The server’s default route will go past the exits — confirm.", err)
        self.assertEqual(self.frozen(), before)
        self.assertNotIn("маршрут узла по умолчанию ведёт мимо выходов", self.journal())
        rc, out, err = run_cli("gw", "route", "direct", "--direct-ok")
        self.assertEqual(rc, 0, out + err)
        self.assertEqual(self.node()["via"], "direct")
        self.assertIn("Путь трафика: маршрут узла по умолчанию ведёт мимо выходов, подтверждено (устройств: 0)",
                      self.journal())
        rc, out, err = run_cli("gw", "route", "direct")                          # already so: nothing grows
        self.assertEqual(rc, 0, out + err)

    def test_the_devices_on_the_node_route_are_listed_only(self):
        """«Планшет» of Петя takes the node's route; «Телефон» (group «Семья») and «Ноутбук» (his own) — not listed."""
        tab = ops.device_add(None, self.petya, "Планшет")["device"]["id"]
        rc, out, _ = run_cli("gw", "route", "direct", "--json")
        data = json.loads(out)["data"]
        self.assertEqual((rc, data["default"], [x["device"]["id"] for x in data["direct"]]),
                         (errors.CONFLICT, True, [tab]))
        rc, _, err = run_cli("gw", "route", "direct")
        self.assertIn("1 устройство пойдёт мимо выходов — подтвердите.", err)
        self.assertIn("«Планшет» (Петя)", err)
        self.assertEqual(ops.default_route(None, "direct", direct_ok=True)["route"]["via"], "direct")
        self.assertIn("подтверждено (устройств: 1)", self.journal())

    def test_through_the_exits_asks_nothing(self):
        for argv in (("block",), ("pool", "--fail", "block"), ("pool",)):
            rc, out, err = run_cli("gw", "route", *argv)
            self.assertEqual(rc, 0, (argv, out + err))
        self.assertNotIn("маршрут узла по умолчанию ведёт мимо выходов", self.journal())

    def test_the_core_of_mcp_and_its_tool(self):
        with self.assertRaises(policy_ops.Refused) as cm:
            ops.default_route(None, "pool", "direct")
        self.assertEqual((cm.exception.key, cm.exception.status, str(cm.exception)), ("direct_ok", 409, NODE_TEXT))
        with open(os.path.join(ROOT, "lib", "kaskad", "mcp", "actions.json"), encoding="utf-8") as f:
            tool = json.load(f)["actions"]["default_route_set"]
        self.assertEqual(tool["params"]["direct_ok"], {"ref": "direct_ok", "flag": "--direct-ok"})
        self.assertIs(tool["ask_human"], True)                   # the client asks the human (destructiveHint)
        self.assertIn("data.default", tool["error_words"]["Повторите с --direct-ok, если это и нужно."])

    def test_the_cli_help_names_the_flag(self):
        from kaskad.gw import cli as gw_cli
        doc = gw_cli.__doc__ or ""
        self.assertIn("gw route <via> | --via V [--fail block|direct] [--direct-ok]", doc)
        self.assertIn("gw user add <name> [--route V] [--direct-ok]", doc)
        self.assertNotIn("«inherit» past the exits confirmed", doc)                  # П1: any route, not only inherit


class SetupStepAfterTheWizardTest(N.NoDeviceCase):
    """REV-direct-consent-all З2: the wizard's screen is the consent «мимо выходов» of the node's route (D1) — while the
    wizard is open. ``kaskadctl setup step route|exits-choice`` by hand after it is finished or switched off wrote the
    node's route «напрямую» with ``direct_ok`` and «подтверждено» in the journal; now the core asks as for every writer:
    the step fails with the code ``direct_ok``, nothing written."""

    def step(self, status, name, body):
        from kaskad import sysrun
        from kaskad.setup import model as smodel, steps
        smodel.update(lambda d: d.update(status=status, password_set=True))
        with mock.patch.object(steps, "online", lambda force=False: True):
            return steps.run(name, body, sysrun.FakeRunner())

    def test_new_device_while_the_route_step_is_open_requires_consent(self):
        from kaskad.setup import steps, model as setup_model
        setup_model.update(lambda d: d.update(status="active", password_set=True))
        saved = state.load()
        self.assertTrue(saved["gateway"]["devices"])
        empty = state.load()
        empty["gateway"]["devices"] = []
        state.save(empty)
        consent = steps._direct_consent()
        state.save(saved)
        before = self.frozen()
        with self.assertRaises(policy_ops.Refused) as refusal:
            ops.default_route(None, "direct", **consent)
        self.assertEqual(refusal.exception.data["need"], "direct_ok")
        self.assertEqual(self.frozen(), before)

    def test_finished_or_off_asks_open_writes(self):
        for status in ("finished", "off"):
            for name, body in (("route", {"via": "direct"}), ("route", {"via": "pool", "fail": "direct"}),
                               ("exits-choice", {"choice": "direct"})):
                before = self.frozen()
                out = self.step(status, name, body)
                self.assertEqual((out["state"], out["error"]["code"]), ("error", "direct_ok"), (status, name, out))
                self.assertEqual(out["error"]["text"], NODE_TEXT)
                self.assertEqual(self.frozen(), before, (status, name))
        self.assertNotIn("маршрут узла по умолчанию ведёт мимо выходов", self.journal())
        # 3.3.7.28 UI-3: CfgCase already has 2 client devices on the hub, so even an active re-run wizard asks for
        # explicit direct_ok before switching; on a fresh hub with zero devices, active wizard screen auto-consents.
        out = self.step("active", "route", {"via": "direct"})
        self.assertEqual((out["state"], out["error"]["code"]), ("error", "direct_ok"), out)
        out = self.step("active", "route", {"via": "direct", "direct_ok": True})
        self.assertEqual(out["state"], "ok", out)
        self.assertEqual(state.load()["gateway"]["routes"]["default"]["via"], "direct")
        st = state.load()
        st["gateway"]["devices"] = []
        st["gateway"]["routes"]["default"] = {"via": "pool", "fail": "block"}
        state.save(st)
        out0 = self.step("active", "route", {"via": "direct"})
        self.assertEqual(out0["state"], "ok", out0)
        self.assertEqual(state.load()["gateway"]["routes"]["default"]["via"], "direct")


class NodeRoutePanelTest(N.NoDeviceCase):
    """``PUT /api/gw/route`` (the card «Маршрут по умолчанию») — the dry run says the consent at once."""

    call = N.G.ApiTest.call

    def test_dry_then_refused_then_written(self):
        ver = policy_ops.default_route_ver(state.load())
        dry = self.call("PUT", "/api/gw/route", {"via": "direct"}, {"dry": "1"})
        self.assertEqual((dry["need"], dry["default"], dry.get("direct")), ("direct_ok", True, None))
        before = self.frozen()
        with self.assertRaises(HttpError) as cm:
            self.call("PUT", "/api/gw/route", {"via": "direct", "ver": ver})
        self.assertEqual((cm.exception.status, cm.exception.code, cm.exception.data),
                         (409, "direct_ok", {"need": "direct_ok", "direct": [], "default": True}))
        self.assertEqual(self.frozen(), before)
        res = self.call("PUT", "/api/gw/route", {"via": "direct", "ver": ver, "direct_ok": True})
        self.assertEqual(res["route"]["via"], "direct")
        self.assertNotIn("need", self.call("PUT", "/api/gw/route", {"via": "block"}, {"dry": "1"}))

    def test_a_user_route_dry_run_names_him(self):
        """З2: the dry run of the window of a user without devices said nothing, the write asked."""
        u = model.find_user(state.load(), self.petya)
        dry = self.call("PUT", "/api/gw/users/%s/route" % self.petya, {"via": "direct"}, {"dry": "1"})
        self.assertEqual((dry["need"], N.named(dry)["direct_users"]), ("direct_ok", ["Петя"]))
        self.assertNotIn("need", self.call("PUT", "/api/gw/users/%s/route" % self.petya, {"via": "block"}, {"dry": "1"}))
        self.assertIsNone(model.find_user(state.load(), self.petya).get("route"))
        self.assertTrue(u)


class SchemeTest(N.NoDeviceCase):
    """The scheme (``POST /api/scheme/apply``): the routes of the node, a user and a device — the same rule."""

    def setUp(self):
        super().setUp()
        self.tab = ops.device_add(None, self.petya, "Планшет")["device"]["id"]
        mock.patch.object(scheme, "pool_exits", lambda: []).start()
        mock.patch.object(scheme, "exits_snapshot", lambda: {}).start()
        mock.patch.object(scheme, "live_part", lambda: {}).start()
        self.addCleanup(mock.patch.stopall)

    def apply(self, intents, **kw):
        return scheme.apply(dict({"intents": intents}, **kw), runner=None)

    def test_the_node_route_of_the_scheme(self):
        intents = [{"type": "route", "default": True, "via": "direct"}]
        dry = self.apply(intents, dry_run=True)
        need = dry["direct_need"]
        self.assertEqual((need["need"], need["default"], [x["device"]["id"] for x in need["direct"]], need["text"]),
                         ("direct_ok", True, [self.tab], "1 устройство пойдёт мимо выходов — подтвердите."))
        before = self.frozen()
        with self.assertRaises(HttpError) as cm:
            self.apply(intents)
        self.assertEqual((cm.exception.status, cm.exception.code, cm.exception.data["default"]), (409, "direct_ok", True))
        self.assertNotIn("text", cm.exception.data)
        self.assertEqual(self.frozen(), before)
        res = self.apply(intents, direct_ok=True)
        self.assertTrue(res["applied"])
        self.assertEqual(state.load()["gateway"]["routes"]["default"]["via"], "direct")
        self.assertIn("маршрут узла по умолчанию ведёт мимо выходов, подтверждено (устройств: 1)", self.journal())

    def test_a_user_without_devices_and_a_device(self):
        dry = self.apply([{"type": "route", "user": self.gleb, "via": "direct"},
                          {"type": "route", "device": self.tab, "via": "pool", "fail": "direct"}], dry_run=True)
        need = N.named(dry["direct_need"])
        self.assertEqual(([x["device"]["id"] for x in need["direct"]], need["direct_users"]), ([self.tab], ["Глеб"]))
        before = self.frozen()
        with self.assertRaises(HttpError) as cm:
            self.apply([{"type": "route", "user": self.gleb, "via": "direct"}])
        self.assertEqual((cm.exception.code, N.named(cm.exception.data)), ("direct_ok", N.refused_data("Глеб")))
        self.assertEqual(str(cm.exception), "Устройства пользователя «Глеб» пойдут мимо выходов — подтвердите.")
        self.assertEqual(self.frozen(), before)
        self.apply([{"type": "route", "user": self.gleb, "via": "direct"}], direct_ok=True)
        self.assertEqual(model.find_user(state.load(), self.gleb)["route"]["via"], "direct")
        self.assertIn("«Глеб» (%s) — свой маршрут ведёт мимо выходов, подтверждено (устройств: 0)" % self.gleb,
                      self.journal())

    def test_asked_again_under_the_lock(self):
        """The dry pass saw nothing (the state changed meanwhile): the check of ``ops._change`` refuses, 409 direct_ok."""
        real = scheme.dry_run

        def blind(*a, **kw):
            out = real(*a, **kw)
            out["direct_need"] = None
            return out
        before = self.frozen()
        with mock.patch.object(scheme, "dry_run", blind), self.assertRaises(HttpError) as cm:
            self.apply([{"type": "route", "device": self.tab, "via": "direct"}])
        self.assertEqual((cm.exception.status, cm.exception.code, cm.exception.data["direct"][0]["device"]["id"]),
                         (409, "direct_ok", self.tab))
        self.assertEqual(self.frozen(), before)

    def test_refused_before_the_lock(self):
        """REV-direct-consent-all П1: the dry pass saw the consent missing — refused BEFORE ``ops._change`` (no lock, no
        apply); the check under the lock alone (``test_asked_again_under_the_lock``) did not tell them apart."""
        from kaskad.gw import ops as gops
        with mock.patch.object(gops, "_change", side_effect=AssertionError("_change")) as ch, \
                self.assertRaises(HttpError) as cm:
            self.apply([{"type": "route", "device": self.tab, "via": "direct"}])
        self.assertEqual((cm.exception.status, cm.exception.code), (409, "direct_ok"))
        self.assertEqual(ch.call_count, 0)

    def test_through_the_exits_asks_nothing_and_a_bad_flag(self):
        dry = self.apply([{"type": "route", "device": self.tab, "via": "block"},
                          {"type": "route", "default": True, "via": "pool", "fail": "block"}], dry_run=True)
        self.assertIsNone(dry["direct_need"])
        self.assertTrue(self.apply([{"type": "route", "device": self.tab, "via": "block"}])["applied"])
        with self.assertRaises(HttpError) as cm:
            self.apply([{"type": "route", "device": self.tab, "via": "direct"}], direct_ok="yes")
        self.assertEqual(cm.exception.status, 400)


class TemplateIssuePlanTest(N.NoDeviceCase):
    """З2: «Что изменится» of a write that sends members without devices past the exits — not «ничего»."""

    def setUp(self):
        super().setUp()
        st = state.load()
        self.tpl = templates.add(st, {"name": "Прямо", "sections": {"path": N.DIRECT_PATH}})
        state.save(st)

    def test_issue_without_yes_says_the_consent(self):
        rc, out, err = run_cli("gw", "template", "issue", self.tpl["id"], "--to", "user:Петя")
        self.assertEqual(rc, errors.CONFLICT, out + err)
        self.assertNotIn("Ничего не изменится.", out)
        self.assertIn("Новые устройства пойдут мимо выходов у пользователей (1):", out)
        self.assertIn("  «Петя»", out)
        self.assertIn("Устройства пойдут мимо выходов — нужен ещё и --direct-ok.", err)
        rc, out, _ = run_cli("gw", "template", "issue", self.tpl["id"], "--to", "user:Петя", "--json")
        self.assertEqual(N.named(json.loads(out)["data"]["changes"])["direct_users"], ["Петя"])
        rc, out, err = run_cli("gw", "template", "issue", self.tpl["id"], "--to", "user:Петя", "--yes", "--direct-ok")
        self.assertEqual(rc, 0, out + err)

    def test_dry_runs_of_the_core(self):
        dry = ops.template_issue(None, self.tpl["id"], ["user:" + self.petya], dry=True, ids_only=True)
        self.assertEqual(N.named(dry["changes"])["direct_users"], ["Петя"])
        g = ops.ugroup_add(None, "Друзья", [self.gleb])["ugroup"]
        dry = ops.cfg_set(None, "ugroup", g["id"], "path", value=N.DIRECT_PATH, dry=True)
        self.assertEqual(N.named(dry["changes"])["direct_users"], ["Глеб"])
        own = dict(N.DIRECT_PATH, route={"via": "pool", "fail": "block"})
        self.assertNotIn("direct_users", ops.cfg_set(None, "ugroup", g["id"], "path", value=own, dry=True)["changes"])

    def test_a_mixed_group_names_its_members_without_devices(self):
        """П7: «Аня» (her «Телефон» is listed) and «Петя» (no devices) in one group going «напрямую»."""
        g = ops.ugroup_add(None, "Смесь", [self.uids[0], self.petya], direct_ok=True)["ugroup"]
        with self.assertRaises(errors.KaskadError) as cm:
            ops.cfg_set(None, "ugroup", g["id"], "path", value=N.DIRECT_PATH)
        data = N.named(cm.exception.data)
        self.assertEqual(([x["device"]["id"] for x in data["direct"]], data["direct_users"]), ([self.dev1], ["Петя"]))
        self.assertEqual(str(cm.exception), "1 устройство пойдёт мимо выходов — подтвердите.")
        rc, _, err = run_cli("gw", "template", "issue", self.tpl["id"], "--to", "ugroup:" + g["id"], "--yes")
        self.assertEqual(rc, errors.CONFLICT)
        self.assertIn("«Телефон» (Аня)", err)
        self.assertIn("Новые устройства пойдут мимо выходов у пользователей (1):", err)


@unittest.skipUnless(HAS_NODE, "no node")
class PanelJsTest(unittest.TestCase):
    """The window «Пускать напрямую?» names the users and the node's route (П7, З3); «Что изменится» — the users (З2)."""

    def test_the_window_and_the_changes(self):
        out = run(scope() + jsparts.function(APP, "directAsk") + r"""
const SEEN = [];
const confirmDialog = async (o) => { SEEN.push(o); return true; };
const loadAll = () => Promise.resolve();
""", r"""
const yes = await directAsk({ message: "M", data: { direct: [{ device: { id: "d-1", name: "Телефон" }, user: { id: "u-1", name: "Аня" }, via: "direct", fail: "block" }],
  direct_users: [{ id: "u-2", name: "<b>Петя</b>" }], default: true } });
const c = cfgChanges({ path: [], direct: [], direct_users: [{ id: "u-2", name: "Петя" }, { id: "u-3", name: "Глеб" }] }, {});
console.log(JSON.stringify({ yes, list: SEEN[0].list, lead: SEEN[0].lead, chg: c.textContent }));
""")
        self.assertTrue(out["yes"])
        self.assertEqual(out["lead"], "M")
        self.assertEqual(out["list"][1:], ["<b>Петя</b> — новые устройства",
                                           "Маршрут узла по умолчанию — так пойдут и новые устройства без своего маршрута"])
        self.assertIn("У 2 пользователей новые устройства пойдут мимо выходов — спросим согласие: Петя, Глеб", out["chg"])

    def test_the_scheme_and_the_card_send_the_consent(self):
        with open(os.path.join(ROOT, "lib", "kaskad", "panel", "static", "graph.js"), encoding="utf-8") as f:
            graph = f.read()
        self.assertIn("if (A.direct) body.direct_ok = true;", graph)
        self.assertIn("if (dn) items.push(directBox(dn));", graph)
        card = APP[APP.index("function defaultRouteCard()"):APP.index("function exitDeadText(")]
        self.assertIn('if (b.via === "direct") b.direct_ok = true;', card)
        self.assertIn('e.code === "direct_ok"', card)


@unittest.skipUnless(HAS_NODE, "node")
class PanelConsentJsTest(unittest.TestCase):
    """REV-direct-consent-all: the windows of «Выходы» that write the policy (the bar of a group card, «Удалить
    группу», the three windows of a move) ask «Пускать напрямую?» on 409 ``direct_ok`` and repeat with the consent (С2);
    the window of the node's route on a phone sends ``ver`` and the consent like the card (З3); the dry run says who
    goes past the exits before «Сохранить» (П2)."""

    EG = os.path.join(ROOT, "lib", "kaskad", "panel", "static", "pages", "exits-groups.js")

    def test_the_writes_of_the_exits_ask_and_repeat(self):
        from tests.test_panel_kit_s1 import run_node
        with open(self.EG, encoding="utf-8") as f:
            eg = f.read()
        out = run_node(jsparts.const(eg, "withConsent") + r"""
const ASKED = [];
let say = true;
const K = { directAsk: async (e) => { ASKED.push(e.code); return say; } };
const send = (seen) => (b) => { seen.push(b); return seen.length === 1 ? Promise.reject({ status: 409, code: "direct_ok", data: {} }) : Promise.resolve({ ok: true }); };
const a = [], b = [], c = [];
const ra = await withConsent(send(a), { policy: {}, rev: 3 });
const rb = await withConsent(send(b), { reassign: "g-1", rev: 3 }, 1);
say = false;
let refused = null;
await withConsent(send(c), { group: "g-1", rev: 3 }).catch((e) => { refused = e.code; });
console.log(JSON.stringify({ a, b, c, ra, rb, refused, asked: ASKED }));
""")
        self.assertEqual(out["a"], [{"policy": {}, "rev": 3}, {"policy": {}, "rev": 3, "direct_ok": True}])
        self.assertEqual(out["b"][1], {"reassign": "g-1", "rev": 3, "direct_ok": 1})          # DELETE: «1» in the query
        self.assertEqual((out["c"], out["refused"]), ([{"group": "g-1", "rev": 3}], "direct_ok"))    # «Отмена»
        self.assertEqual(out["asked"], ["direct_ok"] * 3)
        self.assertIn("onSave: () => withConsent((b) => K.API.policy.put(b), policyBody(gid)),", eg)
        self.assertIn("withConsent((q) => K.API.groups.del(gid, q), Object.assign(delParams(st.need, st), extra), 1)", eg)
        self.assertEqual(eg.count("run: (rev) => withConsent((b) => K.API.exits.move("), 4)
        self.assertNotIn("run: (rev) => K.API.exits.move(", eg)
        self.assertIn("directAgain, directAsk, rfBox", APP)

    def test_the_node_route_on_a_phone(self):
        from tests.test_panel_kit_s1 import run_node
        out = run_node(jsparts.function(APP, "sendDefaultRoute") + r"""
const SENT = [];
const API = { gw: { route: (b) => { SENT.push(Object.assign({}, b)); return b.direct_ok ? Promise.resolve({ ok: true }) : Promise.reject({ status: 409, code: "direct_ok", data: { default: true } }); } } };
const directAsk = async () => true;
await sendDefaultRoute({ via: "pool", fail: "direct", ver: "v-1" });
const one = SENT.splice(0);
await sendDefaultRoute({ via: "direct", fail: "block", ver: "v-2" });
console.log(JSON.stringify({ one, two: SENT }));
""")
        self.assertEqual(out["one"], [{"via": "pool", "fail": "direct", "ver": "v-1"},
                                      {"via": "pool", "fail": "direct", "ver": "v-1", "direct_ok": True}])
        # «напрямую» — asked by the window of the choice (confirmRoute): sent with the consent at once
        self.assertEqual(out["two"][0], {"via": "direct", "fail": "block", "ver": "v-2", "direct_ok": True})
        win = jsparts.function(APP, "openDefaultRoute")
        self.assertIn("const ver = R.exits.data ? R.exits.data.defaultRouteVer : null;", win)
        self.assertIn("sendDefaultRoute({ via: rt.via, fail: rt.fail, ver })", win)
        self.assertNotIn("API.gw.route(", win)

    def test_the_words_of_the_scheme_window(self):
        """П3: «…если это нужно именно им» was unclear when the list holds only the node's route."""
        st = os.path.join(ROOT, "lib", "kaskad", "panel", "static")
        for lang, text in (("ru", "Выбирайте, если так и задумано."), ("en", "Choose this only if that is what you intend.")):
            with open(os.path.join(st, "graph-i18n-%s.js" % lang), encoding="utf-8") as f:
                src = f.read()
            line = [x for x in src.splitlines() if "'graph.direct.text'" in x][0]
            self.assertIn(text, line, lang)

    def test_the_dry_run_says_who_goes_past_the_exits(self):
        from tests.test_panel_kit_s1 import run_node, scope as kit_scope
        out = run_node(kit_scope() + r"""
const mv = { total: 0, by_group: {} };
out.need = Kit.impactLines({ moves: mv, warnings: [], need: "direct_ok", direct: [{ device: { id: "d-1" } }], direct_users: [{ id: "u-1" }, { id: "u-2" }], default: true });
out.node = Kit.impactLines({ moves: mv, warnings: [], need: "direct_ok", direct: [], default: true });
out.none = Kit.impactLines({ moves: mv, warnings: [], direct: [{ device: { id: "d-1" } }] });
console.log(JSON.stringify(out));
""")
        self.assertEqual(out["need"][1:], ["Мимо выходов пойдёт 1 устройство — спросим согласие",
                                           "Мимо выходов пойдут новые устройства 2 пользователей",
                                           "Мимо выходов пойдёт маршрут узла по умолчанию — и новые устройства без своего маршрута"])
        self.assertEqual(out["node"][1:], ["Мимо выходов пойдёт маршрут узла по умолчанию — и новые устройства без своего маршрута"])
        self.assertEqual([x for x in out["none"] if "Мимо выходов" in x], [])


class GroupCliMcpTest(unittest.TestCase):
    """REV-direct-consent-all С2: ``gw exit-move`` / ``gw group-del`` that send devices past the exits (into a group
    «напрямую» when its exits fail, ``--reassign direct``) — only with ``--direct-ok``: ``--dry`` names who, the write
    without it is refused with the list and the flag (before the question on a terminal), nothing written; MCP
    ``exit_move``, ``exit_move_role``, ``group_delete`` carry ``direct_ok`` and say it with their words."""

    def setUp(self):
        from tests.gw.test_s1_t10 import T10Case

        class Case(T10Case):
            def runTest(self):
                pass
        self.c = Case()
        self.c.setUp()
        self.addCleanup(self.c.doCleanups)
        self.addCleanup(self.c.tearDown)

    def test_exit_move_and_group_del(self):
        from kaskad.gw import cli_policy, policy as P
        c = self.c
        gid = policy_ops.group_add(c.w.runner, "Прямая", fail="direct")["id"]
        ops.device_route(c.w.runner, c.did, "exit:" + c.vid)
        before = c.state_bytes()
        rc, out, err = c.run_cli("gw", "exit-move", c.vid, "--group", gid, "--dry")
        self.assertEqual(rc, 0, err)
        self.assertIn("1 устройство пойдёт мимо выходов — подтвердите.", out)
        self.assertIn("«Телефон» (Мама)", out)
        self.assertIn("Повторите с --direct-ok, если это и нужно.", out)
        for argv in (("--yes",), ()):
            with mock.patch.object(cli_policy, "_tty", lambda: True), mock.patch("sys.stdin") as stdin:
                stdin.readline.return_value = "1\n"
                rc, out, err = c.run_cli("gw", "exit-move", c.vid, "--group", gid, *argv)
            self.assertEqual(rc, errors.CONFLICT, (argv, out, err))
            self.assertIn("1 устройство пойдёт мимо выходов — подтвердите.", err)
            self.assertIn("«Телефон» (Мама)", err)
            self.assertIn("Повторите с --direct-ok, если это и нужно.", err)
            self.assertNotIn("1) Перенести", err)                    # refused before the question
            self.assertEqual(c.state_bytes(), before)
        rc, doc, _ = c.run_json("gw", "exit-move", c.vid, "--group", gid, "--yes")
        self.assertEqual((rc, doc["data"]["need"], [x["device"]["id"] for x in doc["data"]["direct"]]),
                         (errors.CONFLICT, "direct_ok", [c.did]))
        rc, out, err = c.run_cli("gw", "exit-move", c.vid, "--group", gid, "--yes", "--direct-ok")
        self.assertEqual(rc, 0, out + err)
        self.assertEqual(P.group_of(c.pol(), c.vid)["id"], gid)
        self.assertIn("Путь трафика: правка групп выходов ведёт мимо выходов, подтверждено (устройств: 1",
                      c.log())
        # group-del --reassign direct: the device on the group goes «напрямую»
        g2 = policy_ops.group_add(c.w.runner, "Стриминг")["id"]
        ops.device_route(c.w.runner, c.did, "group:" + g2)
        before = c.state_bytes()
        rc, out, err = c.run_cli("gw", "group-del", g2, "--reassign", "direct", "--yes")
        self.assertEqual(rc, errors.CONFLICT, out + err)
        self.assertIn("Повторите с --direct-ok, если это и нужно.", err)
        self.assertEqual(c.state_bytes(), before)
        rc, out, err = c.run_cli("gw", "group-del", g2, "--reassign", "direct", "--yes", "--direct-ok")
        self.assertEqual(rc, 0, out + err)
        self.assertEqual(model.find_device(state.load(), c.did)["route"]["via"], "direct")

    def test_the_tools_of_mcp(self):
        import io
        from kaskad.mcp import server
        path = os.path.join(ROOT, "lib", "kaskad", "mcp", "actions.json")
        with open(path, encoding="utf-8") as f:
            acts = json.load(f)["actions"]
        cat = server.load_catalog(path, "ru", server.Log("error", io.StringIO()))
        for name in ("exit_move", "exit_move_role", "group_delete"):
            self.assertEqual(acts[name]["params"]["direct_ok"], {"ref": "direct_ok", "flag": "--direct-ok"}, name)
            said = cat.tools[name].agent_words("1 устройство пойдёт мимо выходов — подтвердите.\n"
                                               "Повторите с --direct-ok, если это и нужно.")
            self.assertIn("только с его согласия повторите с direct_ok=true", said, name)
            self.assertNotIn("--direct-ok", said, name)


# The answer of the core to «gw … route … direct --json» without --direct-ok (cli_cfg.direct_gated): 409 with the list —
# a device named with «\» (data: it must be shown once, not run, REV-s1-t13) — and the hint of the command line last
CORE_409 = json.dumps({
    "ok": False, "code": 3,
    "error": "1 устройство пойдёт мимо выходов — подтвердите.\nПойдут мимо выходов (1 устройство):\n"
             "  «Пла\\ншет» (Петя) — напрямую\nПовторите с --direct-ok, если это и нужно.",
    "data": {"need": "direct_ok", "direct": [{"device": {"id": "d-1", "name": "Пла\\ншет"},
                                              "user": {"id": "u-1", "name": "Петя"}, "via": "direct", "fail": "block"}]}},
    ensure_ascii=False)

# only kaskadctl is a stub (the core: a refusal without --direct-ok, a write with it); the rest — install.sh as it is
MENU = r"""
K3_TERM_COLS=200
k3ctl() {
    printf '%s\n' "$*" >> "$CALLS"
    case " $* " in *" --direct-ok "*) echo '{"ok": true}'; return 0 ;; esac
    case " $* " in *" direct "*) printf '%s\n' "$CORE"; return 3 ;; esac
    echo '{"ok": true}'; return 0
}
k3_gw_pick_route() { K3_GW_VIA="$VIA"; K3_GW_FAIL=""; return 0; }
k3_gw_pause() { :; }
k3_gw_via_text() { printf 'VIA:%s' "$1"; }
"""


@unittest.skipUnless(bash4(), "нужен bash 4+")
class SshMenuTest(unittest.TestCase):
    """The SSH menu on the REAL functions of install.sh (k3_gw, k3_e, k3_term_esc, k3_gw_fold, k3_choose; only kaskadctl
    is a stub; REV-direct-consent-all С1, С3, З1): the route of a user or a device and «Маршрут по умолчанию» past the
    exits — the words of the core and its list line by line (a «\» in a name once; not the CLI's «Повторите с
    --direct-ok»), the question with numbers, «1» — again with ``--direct-ok``; «2» — «не изменён» as a plain line, no
    red «[ERROR]». Before: a user's route only said «[ERROR] … Повторите с --direct-ok» (С1); the menu of the node's route
    showed a bare question — K3_GW_ERR is one line after k3_e, and «sed '$d'» dropped it (С3); «нет» was red (З1)."""

    def menu(self, script, answer, via="direct"):
        from tests.test_ssh_live332 import run_lib
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        calls = os.path.join(d, "calls")
        rc, out, _ = run_lib(MENU + script + "\necho \"RC $?\"\n", env_add={"CALLS": calls, "CORE": CORE_409, "VIA": via},
                             stdin=answer.encode())
        self.assertEqual(rc, 0, out[-3000:])
        with open(calls, encoding="utf-8") as f:
            return out, f.read().splitlines()

    def said(self, out, question):
        core = "1 устройство пойдёт мимо выходов — подтвердите."
        self.assertIn(core, out)
        self.assertIn("Пойдут мимо выходов (1 устройство):", out)
        self.assertEqual(out.count("«Пла\\ншет» (Петя) — напрямую"), 1, out)          # «\» once, as text
        self.assertNotIn("Пла\\\\ншет", out)
        self.assertNotIn("Повторите с --direct-ok", out)                         # the CLI's hint is not the menu's
        self.assertLess(out.index(core), out.index(question))                    # who goes — before the question

    def test_a_user_route_direct(self):
        q = "Пускать «Петя» мимо выходов — с адреса этого сервера?"
        out, calls = self.menu("k3_gw_route_set user u-1 'Петя'", "1\n")
        self.said(out, q)
        self.assertIn(" 1) Да, пускать напрямую", out)
        self.assertIn(" 2) Нет", out)
        self.assertEqual(calls, ["gw user route u-1 direct --json", "gw user route u-1 direct --direct-ok --json"])
        self.assertIn("[OK] Маршрут «Петя»: VIA:direct.", out)
        self.assertNotIn("[ERROR]", out)
        out, calls = self.menu("k3_gw_route_set device d-1 'Пла\\\\ншет'", "2\n")
        self.assertEqual(calls, ["gw device route d-1 direct --json"])
        self.assertIn("Маршрут «Пла\\ншет» не изменён.", out)
        self.assertNotIn("[ERROR]", out)
        out, calls = self.menu("k3_gw_route_set user u-1 'Петя'", "", via="pool")    # nothing to ask
        self.assertEqual(calls, ["gw user route u-1 pool --json"])
        self.assertNotIn(q, out)

    def test_the_node_route(self):
        ask = '"$(t GWX_DIRECT_OK_Q)" "$(t GWX_DIRECT_OK_YES)" "$(t GWX_DIRECT_OK_NO)"'
        out, calls = self.menu("k3_gw_direct_ok %s route direct" % ask, "1\n")
        self.said(out, "Пускать маршрут по умолчанию мимо выходов, с адреса этого сервера?")
        self.assertEqual(calls, ["gw route direct --json", "gw route direct --direct-ok --json"])
        self.assertIn("RC 0", out)
        out, calls = self.menu("k3_gw_direct_ok %s route direct" % ask, "2\n")
        self.assertEqual((calls, out.strip().splitlines()[-1]), (["gw route direct --json"], "RC 2"))
        from tests.test_ssh_live332 import function
        body = function("k3_gw_exits_menu")
        self.assertIn('k3_gw_direct_ok "$(t GWX_DIRECT_OK_Q)" "$(t GWX_DIRECT_OK_YES)" "$(t GWX_DIRECT_OK_NO)"', body)
        self.assertIn('2) echo -e "$(t GWX_DIRECT_OK_KEPT)" ;;', body)       # «нет» — a plain line (З1)

    def test_the_menu_and_the_wizard_send_it(self):
        from tests.test_ssh_live332 import function
        body = function("k3_gw_exits_menu")
        # «При отказе»: «1) Да» на вопрос меню — с согласием; вопроса не было (группа и так «с сервера напрямую») —
        # без него, отказ ядра — его список и вопрос (04.11; поведение — k3_install_test.sh, раздел 23b)
        self.assertIn('k3_gw route "$via" --fail direct --direct-ok', body)
        self.assertIn('k3_gw_direct_ok "$(t GWX_FAIL_DIRECT_Q)" "$(t GWX_FAIL_DIRECT_YES)" "$(t GWX_FAIL_DIRECT_NO)" \\\n'
                      '                       route "$via" --fail "$nf"', body)
        self.assertNotIn('--fail "$nf" $([ "$nf" = direct ] && echo --direct-ok)', body)
        with open(os.path.join(ROOT, "install.sh"), encoding="utf-8") as f:
            src = f.read()
        self.assertIn('k3_gw route "$K3_GW_ROUTE" $([ "$K3_GW_ROUTE" = direct ] && echo --direct-ok)', src)
        self.assertNotIn("k3_gw_route_ok", src)
        for lang in ("ru", "en"):
            for key in ("GWX_DIRECT_OK_Q", "GWX_DIRECT_OK_YES", "GWX_DIRECT_OK_NO", "GWX_DIRECT_OK_KEPT",
                        "GWU_DIRECT_OK_Q", "GWU_DIRECT_OK_YES", "GWU_DIRECT_OK_NO", "GWU_DIRECT_OK_KEPT"):
                self.assertTrue("\nM_%s_%s='" % (lang, key) in src, (lang, key))     # the payload has them


if __name__ == "__main__":
    unittest.main()
