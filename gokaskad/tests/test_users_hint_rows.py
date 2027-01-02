"""fix-22 — «Пользователи»: device rows with the «ждёт настроек» hint (owner's 3.3.7.22 panel, «Средне», ~2000 px, dark).

The device row is three lines — name, platform, hint (pset.css .gx-waitl) — 48 px, and sat in a fixed 40 px row
(people.css): the hint of one device lay over the name of the next, and the hint was cut mid-word («…адрес в») — the
ellipsis of the flex box .gx-waitl did not reach its text span. Now the row grows to its lines (min-height 40 / 32, a hint
row — one hint line taller), the words of the hint end with an ellipsis, the full text — in the title.

tools/k3_users_hint_check.mjs on the mock scene ?ps=waitrows (users with 1, 2 and 5 devices, long names, several reasons
and protocols): «Крупно», «Средне», «Строка» × 1920 / 1440 / 1280, RU and EN, dark (and light on 1920); phone 390 and
tablet 768 — no text outside its row, no overlapping text, no cut without an ellipsis, no ellipsis without the full text,
no tree line through text. On the static before the fix it gives rowout / overlap / noell (~200 problems).

Stand 3.3.7.23 §4a: a hint or a chip at a device's name is never cut while the cell has room (cutroom; also on a device
made like the stand's «ttcli»), and the hint shows more on a wide window (the name column takes part of the width)."""
import functools
import json
import os
import re
import subprocess
import threading
import unittest

from tests.test_332f_give import HAS_NODE, read
from tests.test_333q_layout import ChromeServer, _Static, chrome_path

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STATIC = os.path.join(ROOT, "lib", "kaskad", "panel", "static")
CHECK = os.path.join(ROOT, "tools", "k3_users_hint_check.mjs")


class StaticTest(unittest.TestCase):
    def test_device_row_grows(self):
        css = read("people.css")
        # no fixed height of a device row in «Средне» / «Строка» — at least the old one, more when the lines need it
        self.assertNotRegex(css, r"\.kk-dn--(?:md|row) \.gx-xt--k1 \.gx-xt__r--sub \{ height: \d+px; \}")
        self.assertIn(".kk-dn--md .gx-xt--k1 .gx-xt__r--sub { height: auto; min-height: 40px; }", css)
        self.assertIn(".kk-dn--md .gx-xt--k1 .gx-xt__r--sub:has(.gx-waitl) { min-height: calc(40px + 1rem); }", css)
        self.assertIn(".kk-dn--row .gx-xt--k1 .gx-xt__r--sub { height: auto; min-height: 32px; }", css)

    def test_name_block_and_column_follow_the_width(self):
        # stand 3.3.7.23 §4a: the name block of a device fills its cell (it shrink-wrapped: the hint stopped at ≈211 px,
        # a chip at the name was cut with free room); over 1100 px of table the name column takes half of the extra
        self.assertIn(".gx-xt--k1 .gx-xt__x--sub .gx-xt__nb { flex: 1 1 auto; }", read("people.css"))
        css = read("pset.css")
        self.assertIn(".kk-dn--md .gx-xt--k1.kk-pp-wait > * { --pnw: clamp(15.5rem, min(100cqw - 18.625rem - 300px, "
                      "19.5rem + max(0px, 100cqw - 1100px) / 2), 30rem); }", css)
        self.assertIn(".kk-dn--lg .gx-xt--k1.kk-pp-wait > * { --pnw: clamp(17.125rem, min(100cqw - 16.25rem - 320px, "
                      "21rem + max(0px, 100cqw - 1100px) / 2), 32rem); }", css)

    def test_hint_words_have_the_ellipsis(self):
        css, app = read("pset.css"), read("app.js")
        self.assertIn(".gx-waitl > span:not(.gi) { min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }", css)
        self.assertIn(".gx-waitl > .gi { flex: none; }", css)
        # the full text — title of the hint line (the words are its only text)
        self.assertIn('el("span", { class: "gx-waitl gx-waitl--" + w.tone, title: w.text }, icon("key", 14), el("span", { text: w.text }))', app)

    def test_hint_says_the_action_first(self):
        # review 3.3.7.23: the row is narrow and its end is cut — the action first, the reasons after it
        app = read("app.js")
        body = app[app.index("  function psDevWait(id) {"):]
        body = body[:body.index("\n  }\n")]
        self.assertIn('act = t(hard ? "ps.devAgainHard" : "ps.devAgainSoft")', body)
        self.assertIn('text: [act, why(list[0])].filter(Boolean).join(" — ")', body)        # one protocol
        self.assertIn('const head = act + ": " + list.map((x) => x.title).join(", ");', body)  # several: then the reasons
        self.assertNotIn("ps.waitHard", body)
        # stand 3.3.7.23: «Лучше выдать заново» — shorter, it fits the name column at 1280 («Средне» and «Крупно»)
        for lang, words in (("ru", ("Выдайте заново", "Лучше выдать заново", "не подключится")),
                            ("en", ("Issue again", "Better to issue again", "won’t connect"))):
            js = read("i18n-%s.js" % lang)
            for k, w in zip(("ps.devAgainHard", "ps.devAgainSoft", "ps.devNoConn"), words):
                self.assertIn('"%s": "%s",' % (k, w), js)

    def test_wait_chip_refit_after_group_tags(self):
        app = read("app.js")
        self.assertIn("tb.__psWaitFit = fit;", app)
        body = app[app.index("  function ugTagFit(tb) {"):]
        body = body[:body.index("\n  }\n")]
        self.assertRegex(body, re.compile(r'ls\.filter\(over\)\.forEach\(\(l\) => l\.classList\.add\("is-ug-x"\)\);.*if \(tb\.__psWaitFit\) tb\.__psWaitFit\(\);', re.S))

    def test_mock_scene(self):
        mock, en = read("dev-mock.js"), read("dev-mock-en.js")
        self.assertIn('if ((Q.get("ps") || "").split(",").indexOf("waitrows") >= 0) {', mock)
        self.assertIn('if (psOn("waitrows")) {', mock)
        for ru in ("Кондратьева Александра Викторовна", "Рабочий ноутбук в переговорной на третьем этаже"):
            self.assertIn('"%s": "' % ru, en)


@unittest.skipUnless(HAS_NODE and chrome_path(), "no node or Chrome: device rows with hints not checked (K3_CHROME=…)")
class ChromeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        srv = ChromeServer(("127.0.0.1", 0), functools.partial(_Static, directory=STATIC))
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            r = subprocess.run(["node", CHECK, "http://127.0.0.1:%d" % srv.server_address[1], chrome_path()],
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=400)
        finally:
            srv.shutdown()
            srv.server_close()
        if r.returncode:
            raise AssertionError(r.stderr.decode("utf-8", "replace")[-3000:])
        cls.r = json.loads(r.stdout.decode("utf-8").strip().splitlines()[-1])

    def test_no_problems(self):
        self.assertEqual(self.r["problems"], [])

    def test_views_and_scene(self):
        st = self.r["stats"]
        self.assertEqual(len(st), 30, sorted(st))
        for k, v in st.items():
            self.assertEqual(sorted(v["devs"]), [1, 2, 2, 5], k)            # users with 1, 2 and 5 devices open
            if not k.startswith("row-"):
                self.assertEqual(v["hints"], 8, k)                           # every hint line seen
                # review 3.3.7.23: every cut hint ends with its own ellipsis and has the full text in a title, and what
                # to do («Выдайте заново», «Лучше выдать заново», "Issue again") is never the cut part — the hint says
                # the action first, the reasons after it; in every view, 1280 too (stand 3.3.7.23: no exception)
                self.assertEqual(v["hcutOk"], v["hcut"], k)
                self.assertGreaterEqual(v["hcut"], 1, k)
                self.assertEqual(v["act"], v["hints"], k)

    def test_hint_follows_the_name_column(self):
        # stand 3.3.7.23 §4a: the hint was ≈211 px at 1440 and at 1920 alike — on a wide window it shows more
        st = self.r["stats"]
        for dn in ("md", "lg"):
            for lang in ("ru", "en"):
                narrow, wide = st["%s-1440 %s dark" % (dn, lang)]["hintW"], st["%s-1920 %s dark" % (dn, lang)]["hintW"]
                self.assertGreaterEqual(wide, narrow + 100, (dn, lang, narrow, wide))

    def test_row_heights(self):
        # «Средне»: a row without the hint keeps 40 (frame 01b), with it — exactly one hint line (16) taller, as the
        # «Протоколы» rows (№13 r2); «Строка» — 32 (no hint line); «Крупно» — 64 with and without
        for k, v in self.r["stats"].items():
            hs = v["rowsH"]
            if k.startswith("md-"):
                self.assertEqual({h for h, w in hs if not w}, {40}, k)
                self.assertEqual({h for h, w in hs if w}, {56}, k)
            elif k.startswith("row-"):
                self.assertEqual({h for h, w in hs}, {32}, k)
            elif k.startswith("lg-"):
                self.assertEqual({h for h, w in hs}, {64}, k)
