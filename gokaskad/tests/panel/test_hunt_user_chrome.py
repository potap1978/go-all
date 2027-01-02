"""HUNT-user 15.11 (k3/handoff/HUNT-user-2026-11-15.md): what a person saw on the stand, in a real Chrome on the panel
mock (tools/k3_hunt_user_check.mjs, 1440 px, RU). Each check fails on the code of 3.3.7.25:

* U-17 — the sidebar replaced the history entry: «Назад» left the panel (to the used one-time login link);
* U-16 — a turned-off exit's row shows no handshake; its switch says which exit it is;
* U-16 / U-8 — every exit turned off: «нет выхода» at once, and the device card says the Russian sites still work;
* U-7 — a group without exits holding a device: its card is red, the device says «В группе … нет выходов»;
* U-3 — «Добавить пользователя», «Добавить устройство», «Выдать настройки» warn before the key is issued;
* U-10 / U-16 — a change of live.no_exit (the collector's tick, no state event) re-reads the people;
* U-10 — «Применить» of the device card does not spin while its confirm is open;
* U-2 — the first press of «Скопировать» of a new subscription link copies it."""

import functools
import json
import os
import subprocess
import threading
import unittest

from tests.test_332f_give import HAS_NODE
from tests.test_333q_layout import ChromeServer, _Static, chrome_path

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
STATIC = os.path.join(ROOT, "lib", "kaskad", "panel", "static")
CHECK = os.path.join(ROOT, "tools", "k3_hunt_user_check.mjs")


@unittest.skipUnless(HAS_NODE and chrome_path(), "нет node или Chrome: находки HUNT-user не проверены (K3_CHROME=…)")
class HuntUserChromeTest(unittest.TestCase):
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

    def test_no_script_errors(self):
        self.assertEqual(self.r["errors"], [])

    def test_back_returns_to_the_section_before(self):
        """U-17: three sections — three entries; the same section — none; «Назад» walks them back."""
        h = self.r["hist"]
        self.assertNotIn("err", h, h)
        self.assertEqual((h["pushed"], h["same"]), (3, 0), h)
        self.assertEqual(h["back1"], "#scheme")
        self.assertTrue(h["back2"].startswith("#exits"), h)
        self.assertTrue(h["back3"].startswith("#overview"), h)

    def test_turned_off_exits_mark_the_devices_at_once(self):
        """U-16 / U-8: the people list gets the red marks after the state event; the card says what still works."""
        o = self.r["off"]
        self.assertNotIn("err", o, o)
        self.assertGreater(o["after"], o["before"], o)
        self.assertIn("нет выхода — работают только российские сайты", o["card"])
        self.assertIn("Зарубежные сайты не откроются", o["card"])
        # turned off just now: no «недоступны с …» from the checks before the switch (the time of a turned-off exit)
        self.assertIn("недоступны. Зарубежные", o["card"])
        self.assertNotIn("Устройство без интернета", o["card"])

    def test_a_turned_off_exit_row(self):
        """U-16: the expanded row of a turned-off AmneziaWG exit — «Рукопожатие —», not «40 с назад»; every switch of
        «Все выходы» has its own label (two unnamed exits of one kind read the same before)."""
        x = self.r["xoff"]
        self.assertNotIn("err", x, x)
        self.assertIn("Рукопожатие—", x["text"].replace(" ", ""))
        self.assertNotIn("назад", x["text"])
        self.assertTrue(x["swUnique"], x["sw"])
        self.assertTrue(any("vienna.example.net" in s for s in x["sw"]), x["sw"])

    def test_a_group_without_exits(self):
        """U-7: the device says the group has no exits (not «все выходы недоступны»); the group card is red."""
        e = self.r["empty"]
        self.assertNotIn("err", e, e)
        self.assertIn("нет выходов", e["card"])
        self.assertNotIn("Все выходы группы", e["card"])
        self.assertEqual(e["group"], "нет выходов — 1 устройство без выхода в интернет")
        self.assertIsNone(e["paused"], e)               # REV-26-user П-2: a paused device is not counted

    def test_the_overview_row_says_what_the_people_page_says(self):
        """REV-26-user З-1: «Обзор» — not «Без интернета … все выходы его группы недоступны» for a device whose Russian
        sites work or whose group has no exit; the Russian sites said, as on the people page."""
        o = self.r["ov"]
        self.assertNotIn("err", o, o)
        for k in ("one", "mix", "ru"):
            with self.subTest(k):
                self.assertNotIn("все выходы его группы недоступны", o[k] or "")
                self.assertNotIn("Без интернета", o[k] or "")
                self.assertIn("в группе нет работающего выхода", o[k] or "")
        self.assertIn("Нет выхода в интернет: 1 устройство", o["one"])
        self.assertNotIn("российские", o["one"])
        self.assertRegex(o["mix"], r"российские сайты работают у \d+ из них")
        self.assertIn("работают только российские сайты", o["ru"])

    def test_one_outage_start(self):
        """REV-26-user З-2 / П-1: the device's «недоступны с …» is the latest of its group's exits and the collector's
        step time — an exit that died later than the step (exits), or the step later than every exit (collector)."""
        s = self.r["since"]
        self.assertNotIn("err", s, s)
        for k in ("exits", "collector"):
            with self.subTest(k):
                self.assertIn("недоступны с " + s[k]["want"], s[k]["card"], s[k])

    def test_the_windows_warn_before_the_key(self):
        """U-3: the add-user window (gone with «Блокировка» chosen), the add-device window (for the owner who inherits
        the dead group; not for «Гости» on «Блокировка»), «Выдать настройки» — the warning with «Открыть «Выходы»»."""
        a = self.r["add"]
        self.assertNotIn("err", a, a)
        for k in ("user", "device", "issue"):
            with self.subTest(k):
                self.assertIn("Все выходы группы «Основная» сейчас не работают", a[k] or "")
                self.assertIn("Открыть «Выходы»", a[k] or "")
        self.assertTrue(a["userBtn"])
        self.assertIsNone(a["userBlock"])
        self.assertIsNone(a["devFirst"])
        self.assertTrue(a["issue"].startswith("Это устройство не выйдет в интернет через выход."), a["issue"])

    def test_the_button_waits_for_the_person(self):
        """U-10: the confirm of the route is open — «Применить» of the card has no ring (it is not applying yet)."""
        sp = self.r["spin"]
        self.assertNotIn("err", sp, sp)
        self.assertEqual((sp["busy"], sp["confirm"]), (0, True), sp)

    def test_live_no_exit_rereads_the_people(self):
        """U-10 / U-16: a patch without no_exit — no request; set and cleared — one re-read each."""
        lv = self.r["live"]
        self.assertNotIn("err", lv, lv)
        self.assertEqual((lv["quiet"], lv["set"], lv["cleared"]), (0, 1, 1), lv)

    def test_one_press_copies_a_new_subscription_link(self):
        """U-2: the subscription was off — the press creates the link and the clipboard holds it."""
        c = self.r["copy"]
        self.assertNotIn("err", c, c)
        self.assertEqual((c["url"], c["same"]), (True, True), c)

    def test_a_failed_request_settles_the_clipboard(self):
        """REV-26-user П-3: the request creating the link throws (network) — the text given to the clipboard settles
        (empty: nothing copied), it does not hang."""
        c = self.r["copyFail"]
        self.assertNotIn("err", c, c)
        self.assertEqual(c["cw"], "settled", c)
