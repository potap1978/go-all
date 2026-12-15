"""«Схема» in a real Chrome on the panel mock (tools/k3_scheme_check.mjs; FIND-scheme 14.11): a foreign group has its
card and its own exits (F1, F2), the pool rows by level with «сейчас» (LV3, LV9), a re-pin shows without a reload (F3,
LV11), a quiet exit is yellow (LV7), the dead group falls to «Блок» (F1 G4), the KPI counts the internal exits (LV13),
the first view is readable (LV4), the labels of the lines stand between the columns, not hidden and not on a card
(LV6), the card on the right keeps its scroll and focus through a re-read (S2), the phone list keeps the group name
whole (LV10)."""

import functools
import json
import os
import re
import subprocess
import threading
import unittest

from tests.test_332f_give import HAS_NODE
from tests.test_333q_layout import ChromeServer, _Static, chrome_path

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
STATIC = os.path.join(ROOT, "lib", "kaskad", "panel", "static")
CHECK = os.path.join(ROOT, "tools", "k3_scheme_check.mjs")
VIENNA, HELSINKI, TOKYO, NEW = "e-41a19b9cbe", "e-7c2d8e0f13", "e-9aa1b2c3d4", "e-0f0f0f0f0f"
BUNDLE = re.compile(r"^(route:|pass:|cat:[^:]+:ru$)")          # the labels of routes, rules profiles, «Сайты России»


@unittest.skipUnless(HAS_NODE and chrome_path(), "нет node или Chrome: «Схема» в браузере не проверена (K3_CHROME=…)")
class SchemeChromeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        srv = ChromeServer(("127.0.0.1", 0), functools.partial(_Static, directory=STATIC))
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            r = subprocess.run(["node", CHECK, "http://127.0.0.1:%d" % srv.server_address[1], chrome_path()],
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=300)
        finally:
            srv.shutdown()
            srv.server_close()
        if r.returncode:
            raise AssertionError(r.stderr.decode("utf-8", "replace")[-3000:])
        cls.r = json.loads(r.stdout.decode("utf-8").strip().splitlines()[-1])

    def test_f1_f2_group_card_and_own_exits(self):
        g = self.r["groups"]
        self.assertTrue(g["card"])
        self.assertEqual(g["cardName"], "Стриминг")
        self.assertEqual(g["pool"], [VIENNA, HELSINKI, TOKYO])          # «Основная» only, by level
        self.assertEqual(g["pool"], g["mainExits"])
        self.assertEqual(g["group"], [NEW])
        self.assertTrue(g["route"])                                      # the route line ends on the group card
        self.assertTrue(g["member"])
        self.assertEqual(g["raw"], [])

    def test_lv3_lv9_levels_with_now(self):
        lv = self.r["groups"]["lv"]
        self.assertEqual(len(lv), 2)
        self.assertEqual([x["cur"] for x in lv], [True, False])
        self.assertIn("Запасной", lv[1]["text"])

    def test_lv4_first_view_readable(self):
        self.assertGreaterEqual(self.r["groups"]["zoom"], 0.62)

    def test_lv6_labels_have_a_spot(self):
        """LV6 (review 14.11: the old check filtered the hidden labels out, so it could not fail): at 1440x900 and
        1920x1080 every label of a route, a rules profile and «Сайты России» stands on a spot of its own — not hidden
        for want of one, not on a card; no label lies on another; a unit never breaks («кбит/с»); at most one label
        of the whole scheme waits for a hover."""
        for v in ("v1440", "v1920"):
            r = self.r["labels"][v]
            rows = r["rows"]
            keyed = [x for x in rows if BUNDLE.match(x["k"])]
            self.assertGreaterEqual(len(keyed), 3, (v, rows))
            self.assertEqual([x["k"] + " = " + x["text"] for x in keyed if x["nospot"]], [], v)
            self.assertEqual([(x["k"], x["over"]) for x in rows if x["over"] and not x["nospot"]], [], v)
            self.assertEqual(r["lover"], [], v)
            self.assertEqual([(x["k"], x["broken"]) for x in rows if x["broken"]], [], v)
            self.assertLessEqual(len([x for x in rows if x["nospot"]]), 1, (v, [x["k"] for x in rows if x["nospot"]]))
        g = self.r["groups"]                                             # a foreign group too (?sg=1, 1440x900)
        self.assertGreater(g["labels"], 0)
        self.assertEqual(g["over"], [])
        self.assertEqual([x for x in g["nospot"] if BUNDLE.match(x.split(" = ")[0])], [])

    def test_f3_lv11_repin_without_reload(self):
        rp = self.r["repin"]
        self.assertNotIn("err", rp)
        self.assertNotEqual(rp["before"], rp["after"])
        self.assertLess(rp["ms"], 5000)

    def test_s2_card_keeps_scroll_and_focus(self):
        """S2: the collector re-pins a device while the card of another one is open, scrolled, a list focused: the
        scheme is re-read (the pool row changes), the card keeps its scroll and the focus."""
        c = self.r["insp"]
        self.assertNotIn("err", c)
        self.assertTrue(c["repinned"])
        self.assertGreater(c["want"], 0)
        self.assertEqual(c["top"], c["want"])
        self.assertEqual((c["focus"], c["act"]), ("SELECT", True))

    def test_lv7_quiet_exit_is_yellow(self):
        self.assertEqual(self.r["quiet"]["warn"], "нет ответа 1 из 2")

    def test_f1_dead_group_falls_to_block(self):
        d = self.r["dead"]
        self.assertTrue(d["fail"])
        self.assertIn("0 из 1", d["card"])

    def test_lv13_kpi_internal_exits(self):
        k = self.r["kpi"]
        self.assertIn("внутренние: 1 из 3", k["text"])
        self.assertIn("kg-chip--warn", k["cls"])

    def test_many_devices_and_live_switch(self):
        r = self.r["many"]
        self.assertEqual((r["total"], r["outside"]), (80, 0))
        self.assertEqual((r["narrow"], r["wide"]), ("list", "canvas"))
        self.assertTrue(r["switched"], "canvas still routes through the old inbound")
        self.assertTrue(r["marked"], "protocol chips and tooltips did not follow the line")
        self.assertTrue(r["changed"], "list still shows the old inbound")
        self.assertEqual(r["writes"], 0, "list updated the hidden canvas")
        self.assertEqual(r["hiddenWrites"], 0, "live events updated a hidden tab")
        self.assertTrue(r["resumed"], "the first of two hidden live patches was lost")
        self.assertEqual(r["off"], "выключен для шлюза")
        self.assertTrue(r["kept"], "late reply replaced the new mount")

    def test_domestic_route_and_failover(self):
        home, moved, blocked = (self.r["routes"][k] for k in ("domestic", "evicted", "blocked"))
        self.assertEqual(home["value"], "all_ru_group")
        for key in ("canvas", "label", "list", "steps"):
            self.assertIn("Дом", home[key])
            self.assertNotIn("удалён", home[key])
        self.assertIn("route:ru_direct:all_ru_group", home["edges"])
        self.assertIn("rug:" + home["home"], home["nodes"])
        self.assertIn("Роутер", home["steps"])
        self.assertEqual(moved["value"], "exit:" + VIENNA)  # the editor keeps the configured exit
        for key in ("canvas", "list", "steps"):
            self.assertIn("Хельсинки", moved[key])
        self.assertIn("route:ru_direct:exit:" + HELSINKI, moved["edges"])
        self.assertNotIn("exit:" + VIENNA, moved["nodes"])
        self.assertIn("fail:ru_direct:pool:block", blocked["edges"])
        self.assertIn("Российские сайты открываются напрямую", blocked["steps"])

    def test_ping_tooltips_name_the_actual_protocol(self):
        for proto in ("Trojan", "Hysteria2", "VLESS"):
            titles = [x["title"] for x in self.r["ping"] if proto in x["kind"]]
            self.assertTrue(titles, proto)
            for title in titles:
                self.assertIn(proto, title)
                if proto != "VLESS":
                    self.assertNotIn("VLESS", title)

    def test_lv10_phone_group_name_whole(self):
        ph = self.r["phone"]
        self.assertGreater(ph["rows"], 0)
        self.assertEqual(ph["cut"], [])
        self.assertTrue(ph["switched"], "phone summary kept the first issued protocol")
        self.assertEqual(ph["group"], ["AWG 3.1 → Группа «Стриминг»", "L2TP → Группа «Стриминг»"])


if __name__ == "__main__":
    unittest.main()
