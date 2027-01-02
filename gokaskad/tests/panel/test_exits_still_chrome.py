"""STILL of «Выходы › Все выходы» (3.3.7.25, backlog of 3.3.7.23): the list block built the whole table anew on each
answer of the poll (its value carries the handshake age, the traffic of the day and a minute stamp) — hover, an open
«⋯», a selected name, the expanded node rows were taken off the page every ~2 s. Now the block compares the new frame
with the table on screen (app.js stillKids, the approach of pages/nodes.js and setup.js): rows that show the same stay,
a row whose state changed is new, texts that change with the clock and the traffic are put in place.

In a real Chrome on the panel mock (tools/k3_exits_still_check.mjs): 1440 «Средне», 1024 «Крупно», 1440 «Строка» with
«Режим стрима». Fails on the code before (every row and the table replaced, menu closed, hover and selection lost)."""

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
CHECK = os.path.join(ROOT, "tools", "k3_exits_still_check.mjs")


@unittest.skipUnless(HAS_NODE and chrome_path(), "нет node или Chrome: таблица «Все выходы» под опросом не проверена (K3_CHROME=…)")
class ExitsStillChromeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        srv = ChromeServer(("127.0.0.1", 0), functools.partial(_Static, directory=STATIC))
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            r = subprocess.run(["node", CHECK, "http://127.0.0.1:%d" % srv.server_address[1], chrome_path()],
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=320)
        finally:
            srv.shutdown()
            srv.server_close()
        if r.returncode:
            raise AssertionError(r.stderr.decode("utf-8", "replace")[-3000:])
        cls.r = json.loads(r.stdout.decode("utf-8").strip().splitlines()[-1])

    VIEWS = ("w1440", "w1024", "stream")

    def test_no_script_errors(self):
        self.assertEqual(self.r["errors"], [])

    def test_polls_with_nothing_new_keep_the_table(self):
        """7 s of polls: the same table and rows, nothing taken off it (the lines of the day apart), no layout shift;
        a selected name and the row under the mouse stay; every line on screen is drawn."""
        for v in self.VIEWS:
            with self.subTest(v=v):
                m = self.r[v]
                self.assertNotIn("err", m, m)
                i = m["idle"]
                self.assertEqual((i["kept"], i["table"], i["rem"], i["cls"]), (i["rows"], True, 0, 0), i)
                self.assertEqual((m["before"]["hov"], i["hov"], i["sel"]), (True, True, True), m)
                self.assertEqual(i["undrawn"], 0, i)
                self.assertGreater(i["spark"], 0, i)        # the traffic grows: lines swapped on their own, not rows
        for v in ("w1024", "stream"):                       # «Крупно» and «Строка» show the lines
            self.assertGreater(self.r[v]["idle"]["drawn"], 0, v)

    def test_open_menu_stays_and_live_text_in_place(self):
        """«⋯» of a row (a node row) stays open over the polls; the handshake of the expanded exit gets 10 min
        older — the same node shows «10 мин назад»; the page does not scroll."""
        for v in self.VIEWS:
            with self.subTest(v=v):
                m = self.r[v]["menu"]
                self.assertEqual((m["at"], m["open"], m["kept"], m["table"], m["rem"], m["scroll"]), ("true", True, self.r[v]["idle"]["rows"], True, 0, True), m)
                self.assertEqual((m["hsSame"], m["hsNow"]), (True, "10\u00a0мин назад"), m)

    def test_a_changed_row_is_new_the_rest_stays(self):
        """One exit stops working: its row is built anew (the state, the menu); every other row, the table and the open
        menu stay."""
        for v in self.VIEWS:
            with self.subTest(v=v):
                c = self.r[v]["change"]
                self.assertNotIn("err", c, c)
                self.assertEqual((c["victimNew"], c["othersKept"], c["table"], c["menu"]), (True, c["others"], True, True), c)


class StillKeyTest(unittest.TestCase):
    """REV-25-ui П-2: a kept line keeps its old closure — the key of ``liveN`` of the line of the day (``exSpark``) must
    cover every field of the activity its window tip (``exActWin``) reads; ``now`` moves with ``frac``."""

    def test_the_key_covers_what_the_window_tip_reads(self):
        with open(os.path.join(STATIC, "app.js"), encoding="utf-8") as f:
            src = f.read()
        tip = re.search(r"function exActWin\(a, i\) \{(.*?)\n  \}", src, re.S).group(1)
        key = re.search(r"function exSpark\(.*?return liveN\(s, JSON\.stringify\(\[a \? \[([^\]]*)\]", src, re.S).group(1)
        read = set(re.findall(r"\ba\.(\w+)", tip)) - {"now"}
        self.assertTrue(read)
        self.assertEqual(sorted(read - set(re.findall(r"\ba\.(\w+)", key))), [])


if __name__ == "__main__":
    unittest.main()
