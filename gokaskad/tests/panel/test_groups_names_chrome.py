"""Exit names in the levels table of «Выходы › Группы» in a real Chrome on the panel mock (tools/k3_egnames_check.mjs;
owner 14.11, 3.3.7.22 on a 4K screen: «K3_FI_itgar_3_1 · AmneziaWG …» cut, the table 850 px of 2000, browser zoom-out
and the panel «A A A» gave the names no room — the exit and node columns were capped at 24rem since 1237cfef).
Scene ?ge=long: names without spaces, Cyrillic with signs and a flag, ~100 chars. The name column is as wide as the
longest name (no holes). Since 3.4 the table fills the block and the node column takes the spare space; when it is still too narrow a name wraps to two lines
and keeps its full text in the title; zoom-out and a smaller text give the names more room."""

import functools
import json
import subprocess
import threading
import unittest
import os

from tests.test_332f_give import HAS_NODE
from tests.test_333q_layout import ChromeServer, _Static, chrome_path

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
STATIC = os.path.join(ROOT, "lib", "kaskad", "panel", "static")
CHECK = os.path.join(ROOT, "tools", "k3_egnames_check.mjs")


@unittest.skipUnless(HAS_NODE and chrome_path(), "нет node или Chrome: имена в таблице уровней не проверены (K3_CHROME=…)")
class GroupsNamesChromeTest(unittest.TestCase):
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

    def cut(self, v):
        return [x["text"] for x in self.r[v]["rows"] if x["cut"]]

    def test_wide_screens_show_every_name_whole(self):
        """3840 (100 % and 80 %), 2560, 1920 dark EN without stream: no name cut; from 2560 — no node cut either (at
        1920 the node column gives way first, the full node in its title)."""
        for v in ("w3840", "w3840z80", "w2560", "w1920dark"):
            with self.subTest(v=v):
                m = self.r[v]
                self.assertEqual(self.cut(v), [])
                if v != "w1920dark":
                    self.assertEqual([x["text"] for x in m["rows"] if x["nodeCut"]], [])

    def test_2560_the_table_grows_past_the_old_cap(self):
        """The owner's 2000 px page: 1237cfef kept the table at 896 of 1978 px (45 %) with the names cut."""
        m = self.r["w2560"]
        self.assertGreaterEqual(m["table"] / m["avail"], 0.6, m)

    def test_no_holes_name_column_is_the_longest_name(self):
        """The owner's 13.11 rule stays: the name column is not wider than the longest name (or the type under it, or the
        column caption) — short names keep the compact table (ge=1, «Внутренние группы»)."""
        for v in ("w3840", "w2560", "w1920dark", "ge1", "ru"):
            with self.subTest(v=v):
                m = self.r[v]
                self.assertEqual(self.cut(v), [])
                self.assertLessEqual(m["col"], m["need"] + 3, m)
        # 3.4, решение владельца 11.12. Таблица до правой границы даже при коротких именах.
        for k in ("ge1", "ru"):
            self.assertAlmostEqual(self.r[k]["table"], self.r[k]["avail"], delta=1, msg=k)

    def test_the_table_takes_the_whole_block_before_a_name_is_cut(self):
        """The name column holds the longest name up to 30rem (review 3.3.7.23), or the table is as wide as the block."""
        for v in ("w3840", "w3840z80", "w2560", "w1920dark", "w1600", "w1600s", "w1440", "w1280", "w1280z80", "w1280s"):
            with self.subTest(v=v):
                m = self.r[v]
                self.assertTrue(m["col"] >= min(m["need"], 30 * m["rem"]) - 1 or m["table"] >= m["avail"] - 1, m)
                if self.cut(v):
                    self.assertGreaterEqual(m["table"], m["avail"] - 1, m)

    def test_one_long_name_does_not_stretch_the_column(self):
        """Review 3.3.7.23: «Выход» is not wider than 30rem — the ~100-character name of the scene wraps to the second
        line (whole, its title — the full name) instead of widening the column for every row."""
        for v in ("w3840", "w3840z80", "w2560", "w1920dark"):
            with self.subTest(v=v):
                m = self.r[v]
                cap = 30 * m["rem"]
                self.assertLessEqual(m["col"], cap + 3, m)
                long = [x for x in m["rows"] if x["natural"] > cap]
                self.assertTrue(long, m)                                     # the scene does have a longer name
                for x in long:
                    self.assertEqual((x["lines"], x["cut"], x["title"]), (2, False, x["text"]), x)

    def test_a_cut_name_wraps_to_two_lines_and_has_its_title(self):
        """Never silently cut: too long for two lines — the rest in the title (full name)."""
        for v in ("w1440", "w1280", "w1280s", "w1100", "w390"):
            with self.subTest(v=v):
                rows = [x for x in self.r[v]["rows"] if x["cut"]]
                self.assertTrue(rows or v in ("w1440", "w390"), v)           # the scene does cut at 1280 and in the narrow part
                if rows:
                    self.assertIn(2, [x["lines"] for x in rows], rows)       # wraps (a word wider than the line — «…»)
                for x in rows:
                    self.assertIn(x["lines"], (1, 2), x)
                    self.assertEqual(x["title"], x["text"], x)
                for x in self.r[v]["rows"]:
                    if x["nodeCut"]:
                        self.assertTrue(x["nodeTitle"], x)

    def test_zoom_out_gives_the_names_room(self):
        """Browser zoom 80 % at a 1280 px window (1600 CSS px): the name column is wider, fewer names are cut."""
        a, b = self.r["w1280"], self.r["w1280z80"]
        self.assertGreater(b["col"], a["col"] + 100, (a["col"], b["col"]))
        self.assertLess(len(self.cut("w1280z80")), len(self.cut("w1280")))

    def test_a_smaller_text_gives_the_names_room(self):
        """«A» (93.75 %) at 1600 (the names do not fit): the name column holds more text (in rem); 1237cfef kept it at
        13.33rem — the cap shrank with the text."""
        a, b = self.r["w1600"], self.r["w1600s"]
        self.assertGreater(b["col"] / b["rem"], a["col"] / a["rem"] + 1.5, (a["col"], a["rem"], b["col"], b["rem"]))
        self.assertLessEqual(len(self.cut("w1600s")), len(self.cut("w1600")))

    def test_stream_reveal_fits_and_keeps_the_actions_in_place(self):
        """На 2560 у «Ноды» есть запас. Адрес и глаз помещаются без сдвига правых колонок,
        при повторном скрытии размер содержимого возвращается к исходному."""
        v = self.r["reveal"]
        self.assertEqual(v["shown"]["value"], "2001:db8:9::3")
        self.assertGreater(v["shown"]["need"], v["before"]["need"], v)
        self.assertGreaterEqual(v["shown"]["cell"], v["shown"]["text"] - 1, v)
        self.assertAlmostEqual(v["after"]["need"], v["before"]["need"], delta=1, msg=v)
        self.assertGreater(v["before"]["col"], v["shown"]["need"], v)
        for state in v.values():
            self.assertGreaterEqual(state["col"], state["need"] - 1, v)
            self.assertAlmostEqual(state["col"], v["before"]["col"], delta=1, msg=v)
            self.assertAlmostEqual(state["actions"], v["before"]["actions"], delta=1, msg=v)
            self.assertLessEqual(abs(state["rightGap"]), 1, v)

    def test_no_page_scroll_no_errors(self):
        for v in ("w3840", "w2560", "w1440", "w1280", "w1100", "w390"):
            self.assertFalse(self.r[v]["hscroll"], v)
        self.assertEqual(self.r["errs"], [])


if __name__ == "__main__":
    unittest.main()
