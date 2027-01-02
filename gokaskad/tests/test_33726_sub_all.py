"""3.3.7.26 stand T-release-33726, A5-1: «Выдать настройки» › «Подписка» of a user with 2+ devices. The link is one for
all his devices — the app gets the lines of every device — but «Как увидит приложение» showed only the lines of the
device of the window (``giveApp(u, dev)`` → ``app({dev})`` filtered by it), «1 строка» where the app gets four.

Now the tab (``app({all: true})``) shows every line of the body in its order and names (plan.lines — as
userpage.sub_plan, the order of the body), the lines of the device of the window marked «это устройство» / «this
device», the count — of all lines; the skipped rows of this device (with the reason of the server) after the lines of
the body. The editor С1 (``pick``, ``draft``) — one device as before (tests.test_3316_pull_ab)."""
# k3-select: files=lib/kaskad/panel/static/pages/sub-recipe.js,lib/kaskad/panel/static/app.js

import json
import unittest

from tests.test_3316_pull_ab import APP, HAS_NODE, PLAN, SR, read, run, sr_scope

ROWS = r"""
const rows = (r) => r.querySelectorAll(".lv-app__l").map((l) => [l.querySelector(".lv-app__n").textContent,
  l.querySelectorAll(".lv-app__why").map((x) => x.textContent).join(" | "), l.className]);
"""


@unittest.skipUnless(HAS_NODE, "no node")
class AllDevicesTest(unittest.TestCase):
    def view(self, script, lang="ru"):
        return run(sr_scope(lang), "const PLAN = %s;\n" % json.dumps(PLAN, ensure_ascii=False) + ROWS + script)

    def test_the_tab_shows_every_device_and_marks_this_one(self):
        out = self.view(r"""
const o = {};
const a = PART.app({ plan: PLAN, dev: "d-00000002", all: true });
o.laptop = rows(a.el); o.lsum = a.el.querySelector(".lv-app__sum").textContent;
const b = PART.app({ plan: PLAN, dev: "d-00000001", all: true });
o.phone = rows(b.el); o.psum = b.el.querySelector(".lv-app__sum").textContent;
const c = PART.app({ plan: PLAN, dev: "d-00000002" });                 // without «all» — one device, as the editor С1
o.one = rows(c.el).length; o.osum = c.el.querySelector(".lv-app__sum").textContent;
console.log(JSON.stringify(o));
""")
        body = ["goKaskad K-3 · VLESS · Телефон Мамы", "goKaskad K-3 · AmneziaWG 3.1 · Телефон Мамы",
                "goKaskad K-3 · VLESS · Телефон Мамы · IPv6", "goKaskad K-3 · AmneziaWG 3.1 · Ноутбук"]
        # the laptop: all 4 lines of the body in its order, only its own line marked
        self.assertEqual([r[0] for r in out["laptop"]], body)
        self.assertEqual(out["lsum"], "4 строки")
        self.assertEqual([("is-mine" in r[2], "это устройство" in r[1]) for r in out["laptop"]],
                         [(False, False)] * 3 + [(True, True)])
        self.assertIn("lv-app__l--v6", out["laptop"][2][2])
        # the phone: the same 4 lines, its 3 marked; then its skipped rows (marked, with the reason), not counted
        self.assertEqual([r[0] for r in out["phone"]][:4], body)
        self.assertEqual(out["psum"], "4 строки")
        self.assertEqual([r[0] for r in out["phone"]][4:], ["Hysteria2", "WireGuard", "строка 6"])
        self.assertEqual(["is-mine" in r[2] for r in out["phone"]], [True, True, True, False, True, True, True])
        self.assertEqual(out["phone"][4][1:], ["протокол выключен | это устройство", "lv-app__l is-skip is-mine"])
        self.assertEqual((out["one"], out["osum"]), (1, "1 строка"))

    def test_english(self):
        out = self.view(r"""
const a = PART.app({ plan: PLAN, dev: "d-00000002", all: true });
console.log(JSON.stringify({ sum: a.el.querySelector(".lv-app__sum").textContent, rows: rows(a.el) }));
""", lang="en")
        self.assertEqual(out["sum"], "4 lines")
        # the laptop is a device without a recipe (fallback): its line says so, as in the window of one device
        self.assertEqual([r[1] for r in out["rows"]], ["", "", "", "lines as without a recipe | this device"])

    def test_an_ipv6_address_is_not_a_twin_and_a_fallback_line_keeps_its_reason(self):
        # REV-26-last A5: «v6: !!x.ipv6» gave the twin style to a line of the IPv6 address (addr.how "v6" — a line
        # of its own, as appLines tells: lineHow); the lines of a device without a recipe lost «строки как без
        # рецепта». Twins (how "twin", or ipv6 without addr from an older server) keep the style and get no reason
        plan = dict(PLAN, lines=[
            {"device": "d-00000001", "kind": "vless", "name": "VLESS", "ipv6": False,
             "addr": {"how": "main", "ip": "203.0.113.5", "fam": 4}},
            {"device": "d-00000001", "kind": "vless", "name": "VLESS · v6", "ipv6": True,
             "addr": {"how": "v6", "ip": "2001:db8::5", "fam": 6}},
            {"device": "d-00000001", "kind": "vless", "name": "VLESS · twin", "ipv6": True,
             "addr": {"how": "twin", "ip": "2001:db8::5", "fam": 6}},
            {"device": "d-00000002", "kind": "awg3", "name": "AWG · laptop", "ipv6": False},
            {"device": "d-00000002", "kind": "awg3", "name": "AWG · laptop · IPv6", "ipv6": True}])
        out = run(sr_scope("ru"), "const PLAN = %s;\n" % json.dumps(plan, ensure_ascii=False) + ROWS + r"""
const a = PART.app({ plan: PLAN, dev: "d-00000001", all: true });
console.log(JSON.stringify(rows(a.el).slice(0, 5)));
""")
        self.assertEqual([("lv-app__l--v6" in r[2], r[1]) for r in out], [
            (False, "это устройство"), (False, "это устройство"), (True, "это устройство"),
            (False, "строки как без рецепта"), (True, "")])

    def test_no_devices_and_a_device_out_of_the_subscription(self):
        out = self.view(r"""
const none = PART.app({ plan: Object.assign({}, PLAN, { lines: [], devices: [] }), dev: "d-00000002", all: true });
const away = PART.app({ plan: PLAN, dev: "d-0000ffff", all: true });   // the device of the window is not in the body
console.log(JSON.stringify({ none: [rows(none.el).length, none.el.querySelector(".lv-app__note").textContent],
  away: rows(away.el).map((r) => r[2].indexOf("is-mine") >= 0), sum: away.el.querySelector(".lv-app__sum").textContent }));
""")
        self.assertEqual(out["none"], [0, "У пользователя нет устройств — строк в подписке нет."])
        self.assertEqual(out["away"], [False] * 4)                               # nothing marked, no other device taken
        self.assertEqual(out["sum"], "4 строки")


class WiredTest(unittest.TestCase):
    def test_the_tab_asks_for_all(self):
        self.assertIn("SR.app({ plan, dev: dev.id, closed: isPhone(), all: true })", APP)
        for lang, word in (("ru", "это устройство"), ("en", "this device")):
            self.assertIn('"sr.thisDev": "%s"' % word, read("pages/sub-recipe-i18n-%s.js" % lang))
        self.assertIn('t("sr.thisDev")', SR)


if __name__ == "__main__":
    unittest.main()
