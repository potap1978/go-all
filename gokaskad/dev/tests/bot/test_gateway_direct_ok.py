"""3.3.7.16 В3 (REV-3316-a2, decision of the coordinator 01.11; CONTRACT §3 п. 2, §10 п. 6): «Маршрут» of the bot —
«как выше» of a member of a group of users whose path goes past the exits. The core refuses (409 ``direct_ok``, nothing
written); the bot shows the devices (names — data, escaped) and «⚠️ Подтвердить — мимо выходов» (``gwrk:``) — the
same route again with ``direct_ok``; «Назад» changes nothing. RU and EN.

On the code before В3 the press of «как выше» ends in the error text of the core and there is no ``gwrk:``."""

import re

from kaskad import state
from kaskad.bot import menus
from kaskad.gw import cfg, model, ops, ugroups
from tests.bot.test_gateway import GwBotCase

DIRECT = {"route": {"via": "direct", "fail": "block"}, "rules": "all_exit", "ru_via": "direct"}
CYRILLIC = re.compile("[А-Яа-яЁё]")


class DirectOkCase(GwBotCase):
    LANG = None

    def setUp(self):
        super(DirectOkCase, self).setUp()
        if self.LANG:
            self.write_config(KASKAD_LANG=self.LANG)
        self.gateway_on()
        self.did2 = ops.device_add(self.runner, self.uid, "<b>Ноут</b>", kind="laptop", platform="windows",
                                   access=["wg"])["device"]["id"]
        st = state.load()
        g, _ = ugroups.add(st, "Семья", [self.uid])
        cfg.put(st, "ugroup", g["id"], "path", value=DIRECT)
        cfg.compile(st)
        state.save(st)
        ops.user_route(self.runner, self.uid, "pool", "block")          # her own route: through the exits
        self.make_app()

    def route_src(self):
        st = state.load()
        f = cfg.show(st, "user", model.find_user(st, self.uid))["path"]["route"]
        return f["src"], f["value"]["via"]


class DirectOkTest(DirectOkCase):
    def test_inherit_past_the_exits_asks_then_confirm_writes(self):
        before = model.find_user(state.load(), self.uid).get("route")
        self.press("gwrs:u:%s:inherit" % self.uid)
        text = self.last_text()
        self.assertIn("⚠️ Маршрут «Мама»: 2 устройства пойдут мимо выходов — подтвердите.", text)
        self.assertIn("• «Телефон» (Мама) — напрямую", text)
        self.assertIn("• «&lt;b&gt;Ноут&lt;/b&gt;» (Мама) — напрямую", text)              # a name is data: escaped
        self.assertNotIn("<b>Ноут", text)
        self.assertEqual(self.buttons(), [("⚠️ Подтвердить — мимо выходов", "gwrk:u:%s:inherit" % self.uid),
                                          ("⬅️ Назад", "gwu:" + self.uid)])
        self.assertEqual(model.find_user(state.load(), self.uid).get("route"), before)   # nothing written
        self.assertEqual(self.route_src(), ("own", "pool"))
        self.press("gwrk:u:%s:inherit" % self.uid)
        self.assertEqual(self.route_src(), ("ugroup", "direct"))                         # «как выше»: the group's path
        self.assertIn("✅ Маршрут «Мама»", self.last_text())
        self.assertIn("«как выше» ведёт мимо выходов, подтверждено (устройств: 2)", self.read("/var/log/kaskad.log"))

    def test_a_device_and_the_fail_step_go_through_the_button(self):
        ops.user_route(self.runner, self.uid, "inherit", None, direct_ok=True)          # Мама — by the group: direct
        ops.device_route(self.runner, self.did, "pool", "block")
        self.press("gwrs:d:%s:inherit" % self.did)
        self.assertIn("1 устройство пойдёт мимо выходов", self.last_text())
        self.assertEqual(self.buttons()[0][1], "gwrk:d:%s:inherit" % self.did)
        self.assertEqual(model.find_device(state.load(), self.did).get("route"), {"via": "pool", "fail": "block"})
        self.press("gwrk:d:%s:inherit" % self.did)
        self.assertIsNone(model.find_device(state.load(), self.did).get("route"))

    def test_routes_not_past_the_exits_ask_nothing_and_old_buttons(self):
        self.press("gwrs:u:%s:block" % self.uid)                                      # not past the exits
        self.assertIn("✅ Маршрут «Мама»: блок.", self.last_text())
        for bad in ("gwrk:u:%s:zzz" % self.uid, "gwrk:u:%s:pool:x" % self.uid, "gwrk:u:%s" % self.uid):
            self.press(bad)
            self.assertEqual(self.last_text(), menus.old_button(), bad)
        self.press("gwrk:x:%s:inherit" % self.uid)                                   # no such kind: nothing found
        self.assertNotIn("✅", self.last_text())
        self.assertEqual(model.find_user(state.load(), self.uid)["route"], {"via": "block", "fail": "block"})


class DirectOkEnglishTest(DirectOkCase):
    LANG = "en"

    def test_english(self):
        self.press("gwrs:u:%s:inherit" % self.uid)
        text = self.last_text()
        self.assertIn("⚠️ Route “Мама”: 2 devices will go past the exits — confirm.", text)
        self.assertIn("• “Телефон” (Мама) — direct", text)
        self.assertEqual(self.buttons()[0][0], "⚠️ Confirm — past the exits")
        rest = text
        for name in ("Мама", "Телефон", "Ноут"):
            rest = rest.replace(name, "")
        self.assertIsNone(CYRILLIC.search(rest), text)
