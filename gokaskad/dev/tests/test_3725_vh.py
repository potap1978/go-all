"""3.3.7.25: visually hidden boxes do not stretch the page (backlog after 3.3.7.24 .gs-live).

.gx-vh .ux-vh .qs-vh .ks-sr .up-vh .gs-live and an empty .gx-hint[role=status|alert] are position: absolute. When the
containing block lies outside the scroller (.gx-main in the panel: the containing block is .gx-app, overflow: hidden;
#qs-scroll in the wizard: the page), the box at its static place at the end of a long page grew .gx-app or the page past
the screen, and a focus inside scrolled them (the panel's «Протоколы» at 390: .gx-app +715 px from the boxes already on
the page). Now one rule in give.css (the only sheet of the panel, the wizard and the user page) pins them to the corner
of the containing block. The pixels — tools/k3_vh_check.mjs at the 8 widths of the layout detector; the sheets —
here."""

import functools
import json
import os
import re
import shutil
import subprocess
import threading
import unittest

from tests.test_333q_layout import ChromeServer, _Static, chrome_path

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STATIC = os.path.join(ROOT, "lib", "kaskad", "panel", "static")
CHECK = os.path.join(ROOT, "tools", "k3_vh_check.mjs")
WIDTHS = [390, 768, 1024, 1280, 1440, 1680, 2000, 2560]
CLASSES = ("gx-vh", "ux-vh", "qs-vh", "ks-sr", "up-vh", "gs-live")


def css_files():
    for d, _, files in os.walk(STATIC):
        for f in files:
            if f.endswith(".css"):
                yield os.path.join(d, f)


class SheetTest(unittest.TestCase):
    def test_one_rule_in_the_sheet_every_page_loads(self):
        rules = {}
        for path in css_files():
            src = re.sub(r"/\*.*?\*/", "", open(path, encoding="utf-8").read(), flags=re.S)
            for sel, body in re.findall(r"([^{}]+)\{([^{}]*)\}", src):
                for c in CLASSES:
                    if re.search(r"\.%s(?![\w-])" % re.escape(c), sel) and "position" in body:
                        rules.setdefault(c, []).append(os.path.relpath(path, STATIC))
        self.assertEqual(rules, {c: ["give.css"] for c in CLASSES})
        for page in ("index.html", "setup/index.html", "user.html"):
            with open(os.path.join(STATIC, page), encoding="utf-8") as f:
                self.assertIn("give.css", f.read(), page)

    def test_the_rule_pins_and_clips(self):
        with open(os.path.join(STATIC, "give.css"), encoding="utf-8") as f:
            src = re.sub(r"/\*.*?\*/", "", f.read(), flags=re.S)
        sel, body = next((s, b) for s, b in re.findall(r"([^{}]+)\{([^{}]*)\}", src) if ".gx-vh" in s)
        for c in CLASSES:
            self.assertIn("." + c, sel)
        self.assertIn('.gx-hint[role="status"]:empty', sel)
        self.assertIn('.gx-hint[role="alert"]:empty', sel)
        decl = dict((k.strip(), v.strip()) for k, v in (d.split(":", 1) for d in body.split(";") if ":" in d))
        for k, v in (("position", "absolute"), ("top", "0"), ("left", "0"), ("width", "1px"), ("height", "1px"),
                     ("margin", "-1px"), ("overflow", "hidden"), ("white-space", "nowrap"),
                     ("clip-path", "inset(50%)")):
            self.assertEqual(decl.get(k), v, k)


@unittest.skipUnless(shutil.which("node") and chrome_path(), "no node or Chrome: k3_vh_check not run (K3_CHROME=…)")
class ChromeTest(unittest.TestCase):
    rows = []

    @classmethod
    def setUpClass(cls):
        srv = ChromeServer(("127.0.0.1", 0), functools.partial(_Static, directory=STATIC))
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            p = subprocess.run(["node", CHECK, "http://127.0.0.1:%d" % srv.server_address[1], chrome_path()],
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=260)
        finally:
            srv.shutdown()
            srv.server_close()
        if p.returncode != 0:
            raise AssertionError("k3_vh_check: %s" % p.stderr.decode("utf-8", "replace")[-800:])
        cls.rows = [json.loads(x) for x in p.stdout.decode("utf-8").strip().splitlines() if x.startswith("{")]

    def test_every_scene_at_the_8_widths(self):
        self.assertEqual([(r["scene"], r["w"]) for r in self.rows],
                         [(s, w) for s in ("panel", "wizard") for w in WIDTHS])
        for r in self.rows:
            self.assertTrue(r["ok"], r)
            self.assertNotIn("error", r["probe"], r)
            self.assertEqual(r["errors"], [], r)

    def test_a_hidden_box_at_the_end_of_a_long_page_grows_nothing(self):
        for r in self.rows:
            for c, v in r["probe"]["out"].items():
                self.assertEqual(v["grow"], [], (r["scene"], r["w"], c))

    def test_a_focus_on_it_scrolls_nothing(self):
        for r in self.rows:
            for c, v in r["probe"]["out"].items():
                self.assertEqual(v["moved"], [], (r["scene"], r["w"], c))

    def test_every_class_hidden_on_the_panel_and_the_wizard(self):
        for r in self.rows:
            for c, v in r["probe"]["out"].items():
                self.assertEqual(v["size"], "", (r["scene"], r["w"], c))

    def test_the_boxes_already_on_the_page(self):
        panel = [r for r in self.rows if r["scene"] == "panel"]
        self.assertGreater(min(r["real"]["n"] for r in panel), 0, panel[0]["real"])   # «Протоколы» has some
        for r in self.rows:
            self.assertEqual(r["real"]["grow"], [], (r["scene"], r["w"], r["real"]))


if __name__ == "__main__":
    unittest.main()
