"""Backlog 3.3.7.24, layout in a real headless Chrome on the mock (tools/k3_b24_check.mjs; without node or Chrome —
skipped with the reason):

4. «Выходы › Все выходы» in stream mode (2560 and 1440): the eye of the «Адрес» column went under the dots (the eye is
   gx-kv__copy, display: grid — a block in the cell) — now on their line, inside the cell.
7. The wizard, stage «Готово» on a phone (390): the live region of the issue window (span.gs-live) had the page as its
   containing block (not #qs-scroll) and stretched the page to its place at the end of the stage (2742 px of 928).
8. The header mark of an installing exit node was rebuilt at every poll of the node list (the part of the stage and
   the node's fact change each time): the mark fell back to its ring form until the next frame and the search field
   jumped (CLS). Now the words stay (the same node), the form does not drop, no layout shift; the ring changes."""

import functools
import json
import os
import shutil
import subprocess
import threading
import unittest

from tests.test_333q_layout import ChromeServer, _Static, chrome_path

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STATIC = os.path.join(ROOT, "lib", "kaskad", "panel", "static")
CHECK = os.path.join(ROOT, "tools", "k3_b24_check.mjs")


@unittest.skipUnless(shutil.which("node") and chrome_path(), "no node or Chrome: k3_b24_check not run (K3_CHROME=…)")
class LayoutTest(unittest.TestCase):
    rows = []

    @classmethod
    def setUpClass(cls):
        srv = ChromeServer(("127.0.0.1", 0), functools.partial(_Static, directory=STATIC))
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            p = subprocess.run(["node", CHECK, "http://127.0.0.1:%d" % srv.server_address[1], chrome_path()],
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=200)
        finally:
            srv.shutdown()
            srv.server_close()
        if p.returncode != 0:
            raise AssertionError("k3_b24_check: %s" % p.stderr.decode("utf-8", "replace")[-800:])
        cls.rows = [json.loads(x) for x in p.stdout.decode("utf-8").strip().splitlines() if x.startswith("{")]

    def kind(self, k):
        return [r for r in self.rows if r.get("kind") == k]

    def test_exit_address_eye_on_the_line(self):
        rows = self.kind("exa")
        self.assertEqual([r["w"] for r in rows], [2560, 1440])
        for r in rows:
            self.assertTrue(r["ok"], r)
            self.assertGreater(len(r["rows"]), 0, r)
            for c in r["rows"]:
                self.assertLessEqual(c["dy"], 2, (r["w"], c))           # the eye on the line of the dots
                self.assertGreaterEqual(c["after"], 0, (r["w"], c))     # after them, not under
                self.assertLessEqual(c["out"], 0, (r["w"], c))          # inside its cell

    def test_wizard_done_live_region_keeps_the_page(self):
        r = self.kind("live")[0]
        self.assertTrue(r["btn"] and r["gs"], r)                         # the issue window is there
        self.assertLessEqual(r["sw"], r["cw"], r)                         # not wider than the screen
        self.assertLessEqual(r["sh"], r["appBottom"] + 1, r)              # not taller than the wizard itself
        left, top, right, bottom = r["live"]
        self.assertTrue(-2 <= left and right <= r["vw"] and -2 <= top and bottom <= r["appBottom"], r)


    def test_header_node_mark_in_place(self):
        r = self.kind("hdr")[0]
        self.assertTrue(r["ok"], r)
        self.assertGreaterEqual(r["polls"], 3, r)                          # the polls did bring new parts and facts
        self.assertIn("ставится · 3 из 5", r["text"], r)
        self.assertGreaterEqual(r["ring"], 1, r)                           # the ring follows the part of the stage
        self.assertTrue(r["same"], r)                                     # the words are the same nodes
        self.assertEqual((r["falls"], r["shift"]), (0, 0), r)             # no fall to the ring form, no layout shift


if __name__ == "__main__":
    unittest.main()
