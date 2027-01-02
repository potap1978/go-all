"""3.3.7.16, слияние в 3.3.7.17 (бриф BRIEF-merge-16-into-17, п. 2): the consent «мимо выходов» of a write of the path
is not bypassed by a user who has no device to list — none yet, or each with its own route. ``cfg.diff`` lists the
devices there are, so ``gw user route Петя direct`` of a user without devices passed with rc 0, and every device added
to him later without its own route took the path past the exits (``device_add`` asks nothing then). Now such a write
is refused as a write with devices: 409 ``direct_ok``, ``data.direct`` = [] (as ``user add --route direct``,
REV-3316-final З2) and words that name him (or how many) — the CLI, MCP and the bot (``ops.user_route``), the window of
the panel (``policy_ops.set_route``) and every write of a group of users or a template (``ops._path_write``). With the
consent — written, the journal says it (a route: «устройств: 0»). What moves nobody further past the exits asks
nothing.

On the code before the fix the refusals are rc 0 / 200 — every ``test_*`` here but the «asks nothing» ones is red."""

import json

from kaskad import errors, state
from kaskad.gw import cfg, model, ops, policy_ops, templates, ugroups
from kaskad.i18n import use_lang
from kaskad.panel.routes import HttpError
from tests import test_3316_cfg_cli as C                       # modules, not classes: their tests are not run twice
from tests.gw import test_3316_cfg as G

run_cli = C.run_cli

DIRECT_PATH = {"route": {"via": "direct", "fail": "block"}, "rules": "all_exit", "ru_via": "direct"}
REFUSED = {"need": "direct_ok", "direct": []}


def refused_data(*names):
    """``data`` of the refusal: no device listed, the users named (``data.direct_users``; REV-merge-16-into-17 З2)."""
    return dict(REFUSED, direct_users=list(names))


def named(data):
    """``data`` with the users of ``direct_users`` by their names (their ids are random)."""
    out = dict(data or {})
    if "direct_users" in out:
        out["direct_users"] = [u["name"] for u in out["direct_users"]]
    return out


class NoDeviceCase(C.CfgCase):
    """CfgCase and «Петя», «Глеб» — users with no devices, no group: the node's default path (through the exits)."""

    journal = C.RouteOwnDirectTest.journal

    def setUp(self):
        super().setUp()
        st = state.load()
        self.petya = model.add_user(st, "Петя")["id"]
        self.gleb = model.add_user(st, "Глеб")["id"]
        cfg.compile(st)
        state.save(st)

    def frozen(self):
        return json.dumps(state.load(), sort_keys=True)

    def refused(self, fn, *a, names=("Петя",), **kw):
        with self.assertRaises(errors.KaskadError) as cm:
            fn(*a, **kw)
        e = cm.exception
        self.assertEqual((getattr(e, "status", None), named(e.data)), (409, refused_data(*names)))
        return str(e)


class UserRouteNoDeviceTest(NoDeviceCase):
    def test_cli_user_route_direct_of_a_user_without_devices(self):
        before = self.frozen()
        for argv in (("direct",), ("pool", "--fail", "direct")):
            rc, out, err = run_cli("gw", "user", "route", "Петя", *argv)
            self.assertEqual((rc, out), (errors.CONFLICT, ""), (argv, err))
            self.assertIn("Устройства пользователя «Петя» пойдут мимо выходов — подтвердите.", err)
            self.assertIn("Повторите с --direct-ok, если это и нужно.", err)
        rc, out, _ = run_cli("gw", "user", "route", "Петя", "direct", "--json")
        self.assertEqual((rc, named(json.loads(out)["data"])), (errors.CONFLICT, refused_data("Петя")))
        with use_lang("en"):
            rc, _, err = run_cli("gw", "user", "route", "Петя", "direct")
        self.assertEqual(rc, errors.CONFLICT)
        self.assertIn("The devices of the user «Петя» will go past the exits — confirm.", err)
        self.assertEqual(self.frozen(), before)                                          # nothing written
        self.assertNotIn("мимо выходов, подтверждено", self.journal())
        rc, out, err = run_cli("gw", "user", "route", "Петя", "direct", "--direct-ok")
        self.assertEqual(rc, 0, out + err)
        self.assertEqual(model.find_user(state.load(), self.petya)["route"]["via"], "direct")
        self.assertIn("«Петя» (%s) — свой маршрут ведёт мимо выходов, подтверждено (устройств: 0)" % self.petya,
                      self.journal())
        rc, out, err = run_cli("gw", "device", "add", "Петя", "Телефон Пети")            # consented with him
        self.assertEqual(rc, 0, out + err)
        rc, out, err = run_cli("gw", "user", "route", "Петя", "direct")                  # nothing grows
        self.assertEqual(rc, 0, out + err)

    def test_every_device_with_its_own_route(self):
        """Борис: «через выходы, при отказе — напрямую», his only device «Ноутбук» has its own route — no device to list,
        but his next device takes «напрямую»."""
        before = self.frozen()
        rc, out, err = run_cli("gw", "user", "route", "Борис", "direct")
        self.assertEqual((rc, out), (errors.CONFLICT, ""), err)
        self.assertIn("Устройства пользователя «Борис» пойдут мимо выходов — подтвердите.", err)
        self.assertEqual(self.frozen(), before)
        rc, out, err = run_cli("gw", "user", "route", "Борис", "direct", "--direct-ok")
        self.assertEqual(rc, 0, out + err)

    def test_inherit_of_a_member_without_devices(self):
        """Вера (no devices) of «Дети», linked to «Дом» («при отказе — напрямую»): her own «блок», then «как выше»."""
        rc, out, err = run_cli("gw", "user", "route", "Вера", "block")                  # less: asks nothing
        self.assertEqual(rc, 0, out + err)
        before = self.frozen()
        rc, out, err = run_cli("gw", "user", "route", "Вера", "inherit")
        self.assertEqual((rc, out), (errors.CONFLICT, ""), err)
        self.assertIn("Устройства пользователя «Вера» пойдут мимо выходов — подтвердите.", err)
        self.assertEqual(self.frozen(), before)
        rc, out, err = run_cli("gw", "user", "route", "Вера", "inherit", "--direct-ok")
        self.assertEqual(rc, 0, out + err)
        self.assertIn("«Вера» (%s) — «как выше» ведёт мимо выходов, подтверждено (устройств: 0)" % self.uids[2],
                      self.journal())

    def test_through_the_exits_asks_nothing(self):
        for argv in (("block",), ("pool",), ("pool", "--fail", "block"), ("inherit",)):
            rc, out, err = run_cli("gw", "user", "route", "Петя", *argv)
            self.assertEqual(rc, 0, (argv, out + err))
        self.assertNotIn("мимо выходов, подтверждено", self.journal())

    def test_a_user_with_listed_devices_keeps_the_list(self):
        """Аня — her «Телефон» is listed: the refusal of the devices, as before (not the words of the user)."""
        rc, out, _ = run_cli("gw", "user", "route", "Аня", "direct", "--json")
        doc = json.loads(out)
        self.assertEqual((rc, [x["device"]["id"] for x in doc["data"]["direct"]]), (errors.CONFLICT, [self.dev1]))

    call = G.ApiTest.call

    def test_panel_window_route(self):
        u = model.find_user(state.load(), self.petya)
        body = {"via": "direct", "ver": policy_ops.route_ver(u)}
        with self.assertRaises(HttpError) as cm:
            self.call("PUT", "/api/gw/users/%s/route" % self.petya, body)
        self.assertEqual((cm.exception.status, cm.exception.code, named(cm.exception.data)),
                         (409, "direct_ok", refused_data("Петя")))
        self.assertIsNone(model.find_user(state.load(), self.petya).get("route"))
        res = self.call("PUT", "/api/gw/users/%s/route" % self.petya, dict(body, direct_ok=True))
        self.assertEqual(res["user"]["route"]["via"], "direct")
        self.assertIn("«Петя» (%s) — свой маршрут ведёт мимо выходов, подтверждено (устройств: 0)" % self.petya,
                      self.journal())

    def test_bot_and_mcp_core(self):
        """``ops.user_route`` — the core of MCP ``user_route`` and of the bot (``bot.gateway._set_route``)."""
        msg = self.refused(ops.user_route, None, self.petya, "direct")
        self.assertEqual(msg, "Устройства пользователя «Петя» пойдут мимо выходов — подтвердите.")
        self.assertEqual(ops.user_route(None, self.petya, "direct", direct_ok=True)["user"]["route"]["via"], "direct")


class GroupNoDeviceTest(NoDeviceCase):
    """The writes of a group of users (``ops._path_write``): a path past the exits for members without devices."""

    def test_the_path_of_a_group_of_one_user_without_devices(self):
        g = ops.ugroup_add(None, "Друзья", [self.petya])["ugroup"]
        before = self.frozen()
        msg = self.refused(ops.cfg_set, None, "ugroup", g["id"], "path", value=DIRECT_PATH)
        self.assertEqual(msg, "Устройства пользователя «Петя» пойдут мимо выходов — подтвердите.")
        self.assertEqual(self.frozen(), before)
        res = ops.cfg_set(None, "ugroup", g["id"], "path", value=DIRECT_PATH, direct_ok=True)
        self.assertTrue(res["ok"])
        self.assertEqual(model.route_of(state.load(), {"user": self.petya})["via"], "direct")

    def test_members_without_devices_join_a_group_past_the_exits(self):
        st = state.load()
        g, _ = ugroups.add(st, "Друзья", [])
        cfg.put(st, "ugroup", g["id"], "path", value=DIRECT_PATH)
        cfg.compile(st)
        state.save(st)
        before = self.frozen()
        msg = self.refused(ops.ugroup_update, None, g["id"], users=[self.petya, self.gleb], names=("Петя", "Глеб"))
        self.assertEqual(msg, "Устройства 2 пользователей пойдут мимо выходов — подтвердите.")
        with use_lang("en"):
            msg = self.refused(ops.ugroup_update, None, g["id"], users=[self.petya, self.gleb], names=("Петя", "Глеб"))
        self.assertEqual(msg, "The devices of 2 users will go past the exits — confirm.")
        self.assertEqual(self.frozen(), before)
        res = ops.ugroup_update(None, g["id"], users=[self.petya, self.gleb], direct_ok=True)
        self.assertEqual(sorted(res["ugroup"]["users"]), sorted([self.petya, self.gleb]))

    def test_a_dry_run_and_a_path_through_the_exits_ask_nothing(self):
        g = ops.ugroup_add(None, "Друзья", [self.petya])["ugroup"]
        res = ops.cfg_set(None, "ugroup", g["id"], "path", value=DIRECT_PATH, dry=True)
        self.assertTrue(res["dry"])
        own = dict(DIRECT_PATH, route={"via": "pool", "fail": "block"})
        self.assertTrue(ops.cfg_set(None, "ugroup", g["id"], "path", value=own)["ok"])


class TemplateNoDeviceTest(NoDeviceCase):
    """A template (``ops.template_put``, ``ops.template_issue`` — ``ops._path_write``): its path past the exits for a
    linked user without devices (REV-merge-16-into-17 П6: checked once by hand as ``zz_rev_tpl2``, now here)."""

    def setUp(self):
        super().setUp()
        st = state.load()
        own = dict(DIRECT_PATH, route={"via": "pool", "fail": "block"})
        self.tpl = templates.add(st, {"name": "Дом Пети", "sections": {"path": own}})
        self.direct = templates.add(st, {"name": "Прямо", "sections": {"path": DIRECT_PATH}})
        state.save(st)
        ops.template_issue(None, self.tpl["id"], ["user:" + self.petya], ids_only=True,
                           want_ver=ops.template_issue(None, self.tpl["id"], ["user:" + self.petya], dry=True,
                                                       ids_only=True)["ver"])

    def test_put_of_a_linked_template_past_the_exits(self):
        ver = templates.ver(templates.find(state.load(), self.tpl["id"]))
        before = self.frozen()
        msg = self.refused(ops.template_put, None, self.tpl["id"], {"sections": {"path": DIRECT_PATH}}, want_ver=ver)
        self.assertEqual(msg, "Устройства пользователя «Петя» пойдут мимо выходов — подтвердите.")
        self.assertEqual(self.frozen(), before)
        ops.template_put(None, self.tpl["id"], {"sections": {"path": DIRECT_PATH}}, want_ver=ver, direct_ok=True)
        self.assertEqual(model.route_of(state.load(), {"user": self.petya})["via"], "direct")

    def test_issue_of_a_template_past_the_exits(self):
        tg = ["user:" + self.gleb]
        ver = ops.template_issue(None, self.direct["id"], tg, dry=True, ids_only=True)["ver"]
        before = self.frozen()
        msg = self.refused(ops.template_issue, None, self.direct["id"], tg, want_ver=ver, ids_only=True, names=("Глеб",))
        self.assertEqual(msg, "Устройства пользователя «Глеб» пойдут мимо выходов — подтвердите.")
        self.assertEqual(self.frozen(), before)
        ops.template_issue(None, self.direct["id"], tg, want_ver=ver, ids_only=True, direct_ok=True)
        self.assertEqual(model.route_of(state.load(), {"user": self.gleb})["via"], "direct")


if __name__ == "__main__":
    import unittest
    unittest.main()
