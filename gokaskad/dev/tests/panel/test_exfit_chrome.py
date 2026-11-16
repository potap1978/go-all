"""REV-26 (15.11) in a real Chrome on the panel mock (tools/k3_exfit_check.mjs) — what the page measures, not a model:

A. «Выходы › Все выходы» at 1440 RU kept «Отклик» hidden for a 3 px name shortfall: the column «Адрес» was estimated
   at 7.3 px a char (JetBrains Mono .75rem is 7.2) — 5 px too wide. Now measured with the cell font (exColW).
B. The name check measured the grid of the styles, not the one on screen: with «Тип» folded by a click (24 px, kept in
   the browser) «Отклик» stayed hidden with 150+ px free at the name — also after a reload.
C. One exit name longer than 20rem took «Тип», «Группа», «Отклик» from every row; now it gets an ellipsis and its title.
D. The node mark leaving the desktop header («готово» timed out) did not fit the header again: the title stayed in two
   20 px lines (data-hfit "2") until the next resize or route.

Every check fails on c2e3ba0e (K3_EXFIT_STATIC=<a static tree> runs it on another tree)."""

import functools
import json
import os
import subprocess
import threading
import unittest

from tests.test_332f_give import HAS_NODE
from tests.test_333q_layout import ChromeServer, _Static, chrome_path

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
STATIC = os.environ.get("K3_EXFIT_STATIC") or os.path.join(ROOT, "lib", "kaskad", "panel", "static")
CHECK = os.path.join(ROOT, "tools", "k3_exfit_check.mjs")


@unittest.skipUnless(HAS_NODE and chrome_path(), "нет node или Chrome: ширины «Все выходы» и шапка после метки ноды не проверены (K3_CHROME=…)")
class ExitsFitChromeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        srv = ChromeServer(("127.0.0.1", 0), functools.partial(_Static, directory=STATIC))
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            r = subprocess.run(["node", CHECK, "http://127.0.0.1:%d" % srv.server_address[1], chrome_path()],
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=240)
        finally:
            srv.shutdown()
            srv.server_close()
        if r.returncode:
            raise AssertionError(r.stderr.decode("utf-8", "replace")[-3000:])
        cls.r = json.loads(r.stdout.decode("utf-8").strip().splitlines()[-1])

    def test_no_script_errors(self):
        self.assertEqual(self.r["errors"], [])

    def test_a_address_measured_rtt_at_1440(self):
        """1440 RU and EN: only «Активность» hidden, «Отклик» shown; 1280 and 1440: «Тип» shown, no name or value cut;
        the column «Адрес» no wider than its longest address + 3.5 px (measured: ceil + 2)."""
        for k in ("ru1280", "en1280", "ru1440", "en1440"):
            with self.subTest(k=k):
                m = self.r["ex"][k]
                self.assertNotIn("err", m, m)
                self.assertEqual(m["cut"], [], m)
                self.assertEqual(m["type"], "on", m)
                self.assertGreater(m["addrText"], 100, m)                 # the mock's longest address: 24 chars
                self.assertLessEqual(m["slack"], 3.5, m)
        for k in ("ru1440", "en1440"):
            with self.subTest(k=k):
                m = self.r["ex"][k]
                self.assertEqual((m["exl"], m["exh"], m["rtt"], m["act"]), ("1", "act", "on", "off"), m)

    def test_b_folded_column_counts(self):
        """«Тип» folded by a click at 1440 RU: kept in the browser, «Отклик» shown, nothing cut — after a reload too."""
        c = self.r["cc"]
        self.assertNotIn("err", c, c)
        for k in ("click", "reload"):
            with self.subTest(k=k):
                m = c[k]
                self.assertEqual(json.loads(m["cc"] or "null"), ["type"], m)
                self.assertEqual(m["type"], "cc", m)
                self.assertNotIn("rtt", m["exh"].split(), m)
                self.assertEqual(m["rtt"], "on", m)
                self.assertEqual(m["cut"], [], m)

    def test_c_one_long_name_ellipsized_columns_stay(self):
        """An exit renamed to 39 chars at 1440 RU: «Тип», «Группа», «Отклик» stay; only that name is cut, its title
        carries it whole."""
        m = self.r["long"]
        self.assertNotIn("err", m, m)
        self.assertEqual((m["exh"], m["type"], m["grp"], m["rtt"]), ("act", "on", "on", "on"), m)
        self.assertEqual([x["t"] for x in m["cut"]], [m["full"]], m)
        self.assertIn(m["full"], m["cut"][0]["title"])

    def test_d_header_fitted_when_the_mark_goes(self):
        """1440 «Пользователи», 1100 «Выходы › RU»: the mark shown at the start; when it goes, without a resize or a new
        route — data-hfit "", the title one 26 px line, not cut."""
        for k in ("people1440", "exru1100"):
            with self.subTest(k=k):
                m = self.r["mark"][k]
                self.assertNotIn("err", m, m)
                self.assertTrue(m["start"]["mark"], m)
                g = m["gone"]
                self.assertFalse(g["mark"], m)
                self.assertEqual((g["hfit"], g["fs"], g["cut"]), ("", "26px", False), m)
                self.assertLess(g["h"], 1.5 * g["lh"], m)                  # one line


if __name__ == "__main__":
    unittest.main()
