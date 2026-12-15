"""The window of a video hint (static/setup/vid.js) and its plaques in the wizard (setup.js videoPlaques): the rules of
the page (no inline code or styles, nothing kept in the browser but the place of the window, no outside address), the
texts in both languages, the geometry of the window and how it opens (openGeo) in node (the real functions,
tests/jsparts.py), and the whole
thing in a real Chrome on the mock with the real kaskad.panel.media behind it (tests/setup/vid_check.mjs through
tools/qs_media.py serve). Skipped without node / Chrome."""

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

from unittest import mock

from kaskad.panel import media, server
from tests import jsparts
from tests.setup.test_setup_web import SetupWebCase

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
STATIC = os.path.join(ROOT, "lib", "kaskad", "panel", "static", "setup")
FIX = os.path.join(ROOT, "tests", "fixtures", "media")
TOOL = os.path.join(ROOT, "tools", "qs_media.py")
CHECK = os.path.join(ROOT, "tests", "setup", "vid_check.mjs")


def read(name):
    with open(os.path.join(STATIC, name), encoding="utf-8") as f:
        return f.read()


def code(name):
    text = re.sub(r"/\*.*?\*/", "", read(name), flags=re.S)
    return re.sub(r"(?m)(^|\s)//\s.*$", r"\1", text)


def fixture(d):
    """A folder as the branch «media» would be, with real (tiny) clips, and its manifest: «Вход» — q1 in Russian and
    English, «Режим и протоколы» — q2 (HEVC and H.264, a poster) and q3 (H.264 only)."""
    sys.path.insert(0, os.path.join(ROOT, "tools"))
    try:
        import qs_media
    finally:
        sys.path.pop(0)
    files = []
    os.makedirs(os.path.join(d, "qs"))

    def put(cid, lang, name):
        with open(os.path.join(FIX, name), "rb") as f:
            data = f.read()
        sha = hashlib.sha256(data).hexdigest()
        e = {"id": cid, "lang": lang, "bytes": len(data), "sha256": sha}
        if name.endswith(".jpg"):
            e["codec"] = "poster"
        else:
            info = qs_media.probe(data)
            e.update(codec=info["codec"], codecs=info["codecs"], duration=info["duration"])
        e["path"] = "qs/%s-%s-%s-%s.%s" % (cid, lang, e["codec"], sha[:12], name.rsplit(".", 1)[1])
        with open(os.path.join(d, e["path"]), "wb") as f:
            f.write(data)
        files.append(e)

    for cid, lang, name in (("q1", "ru", "tiny-h264.mp4"), ("q1", "ru", "tiny-poster.jpg"), ("q1", "en", "tiny-h264.mp4"),
                            ("q1", "en", "tiny-poster.jpg"), ("q2", "ru", "tiny-h264.mp4"), ("q2", "ru", "tiny-hevc.mp4"),
                            ("q2", "ru", "tiny-poster.jpg"), ("q3", "ru", "tiny-h264.mp4")):
        put(cid, lang, name)
    doc = {"schema": 1, "ref": "media", "files": files, "clips": [
        {"id": "q1", "stage": "welcome", "title": {"ru": "Что такое Kaskad", "en": "What Kaskad is"}},
        {"id": "q2", "stage": "protocols", "title": {"ru": "Узел или пробросы", "en": "Protocol translator or forwards"}},
        {"id": "q3", "stage": "protocols", "title": {"ru": "Свой домен вместо Reality", "en": "Your own domain instead of Reality"}}]}
    qs_media.write_manifest(os.path.join(d, "media.json"), doc)
    return d


if __name__ == "__main__" and len(sys.argv) == 3 and sys.argv[1] == "--fixture":
    print(fixture(sys.argv[2]))
    sys.exit(0)


class VidPageTest(unittest.TestCase):
    def test_the_page_loads_the_window_before_the_wizard(self):
        html = read("index.html")
        self.assertIn('<link rel="stylesheet" href="vid.css?v=__KASKAD_V__">', html)
        self.assertLess(html.index('src="vid.js?v=__KASKAD_V__"'), html.index('src="setup.js?v=__KASKAD_V__"'))

    def test_no_inline_code_or_styles_and_nothing_goes_outside(self):
        js = code("vid.js")
        for pat in (r"innerHTML|outerHTML|insertAdjacentHTML|document\.write", r"setAttribute\(\s*[\"']style", r"\.cssText",
                    r"\.style\.(?!(?:set|remove)Property\(\"--qsv-)",          # CSSOM: only the variables of the window
                    r"\b(?:fetch|XMLHttpRequest|EventSource|WebSocket|sendBeacon|import)\s*\(", r"https?:|//[a-z]",
                    r"console\.(?:log|info|debug|warn|error)", r"sessionStorage|indexedDB|document\.cookie", r"\beval\(|new Function"):
            m = re.search(pat, js)
            self.assertIsNone(m, "%s: %s" % (pat, js[max(0, m.start() - 60):m.end() + 60] if m else ""))
        css = code("vid.css")
        self.assertIsNone(re.search(r"url\(|@import|expression\(", css))
        # the wizard takes the addresses of the clips from the server — never puts one together itself
        glue = "".join(jsparts.function(code("setup.js"), n) for n in ("videoPlaques", "vidPic", "vidOpen", "vidAsk"))
        self.assertIn('api("media?stage=" + kind', glue)
        self.assertNotRegex(glue, r"\.src\b|href|https?:|localStorage")

    def test_every_stage_asks_for_its_clips(self):
        # a new clip is a line of the manifest: the head of every stage (welcome … done) asks the server for its clips —
        # no list of stages with video in the page
        from kaskad.setup import product
        js = code("setup.js")
        self.assertIn("videoPlaques(kind)", jsparts.function(js, "head"))
        self.assertRegex(jsparts.function(js, "draw"), r"const kind = cur\(\);[^}]*head\(kind\)")
        views = set(a or b for a, b in re.findall(r'^\s*VIEW(?:\.(\w+)|\["(\w+)"\]) = ', js, flags=re.M))
        self.assertEqual(views, set(product.STAGES))
        self.assertNotRegex(jsparts.function(js, "videoPlaques") + jsparts.function(js, "vidAsk"),
                            r'"(?:%s)"' % "|".join(product.STAGES))
        # the mock of the developer sends its mode to the stand (tools/qs_media.py serve); a node takes it from its state
        self.assertIn('u.searchParams.set("mode", S.mode)', read("dev-mock-setup.js"))

    def test_the_browser_keeps_only_the_place_of_the_window(self):
        js = code("vid.js")
        uses = re.findall(r"localStorage\.\w+\([^)]*\)", js)
        self.assertEqual(sorted(u.split("(")[0] + "(" + u.split("(")[1].split(",")[0].rstrip(")") for u in uses),
                         ["localStorage.getItem(KEY", "localStorage.setItem(KEY"])
        self.assertIn('const KEY = "kaskad.vid.win", SCREENS = 8, SCREEN = /^\\d{1,5}x\\d{1,5}$/;', js)
        for fn in ("places", "keep"):
            part = jsparts.function(js, fn)
            self.assertIn("localStorage", part)
            self.assertRegex(part, r"try \{[^}]*localStorage")                # a closed storage breaks nothing
            js = js.replace(part, "")
        self.assertNotIn("localStorage", js)
        # what is written: the screen -> three numbers (VidPlaceTest — the real functions)
        self.assertIn("geo = { x: W.geo.x, y: W.geo.y, w: W.geo.w }", jsparts.function(code("vid.js"), "keep"))

    def test_texts_in_both_languages(self):
        ru = dict(re.findall(r'^\s*"(vid\.[a-zA-Z]+)":\s*"((?:[^"\\]|\\.)*)"', read("setup-i18n-ru.js"), flags=re.M))
        en = dict(re.findall(r'^\s*"(vid\.[a-zA-Z]+)":\s*"((?:[^"\\]|\\.)*)"', read("setup-i18n-en.js"), flags=re.M))
        self.assertEqual(sorted(ru), sorted(en))
        self.assertEqual(sorted(ru), sorted("vid." + k for k in ("open", "win", "move", "size", "min", "max", "close",
                                                                 "play", "pause", "loading", "fail", "retry")))
        used = set(re.findall(r'\bt\("(vid\.[a-zA-Z]+)"', code("setup.js")))
        self.assertEqual(used, set(ru))
        for k in ru:
            self.assertTrue(ru[k].strip() and en[k].strip(), k)
            self.assertIsNone(re.search("[А-Яа-яЁё]", en[k]), k)
            self.assertEqual(sorted(re.findall(r"\{\w+\}", ru[k])), sorted(re.findall(r"\{\w+\}", en[k])), k)
        # every word of the window comes from the wizard (the window is a block of its own and has no dictionary)
        asked = set(re.findall(r'\btx\(([^)]*)\)', code("vid.js")))
        given = set(re.findall(r"(\w+): t\(\"vid\.", jsparts.function(code("setup.js"), "vidOpen")))
        self.assertEqual(given, {"win", "move", "size", "min", "max", "close", "play", "pause", "loading", "fail", "retry"})
        for a in asked:
            for word in re.findall(r'"(\w+)"', a):
                self.assertIn(word, given, a)

    def test_the_old_stub_is_gone(self):
        self.assertNotIn("vid.soon", read("setup-i18n-ru.js") + read("setup-i18n-en.js") + read("setup.js"))
        self.assertNotIn("videos", read("dev-mock-setup.js"))
        from kaskad.setup import product
        self.assertNotIn("videos", product.doc())

    def test_plaques_follow_the_cards_grid_and_the_red_is_one_token(self):
        # owner 14.11 «не выровнено»: the plaque row is the grid of the cards under it (.qs-grid-2: two columns, the
        # same gap, one column on the phone), plaques of a row of one height; «в стиле ютуба»: one red token, white text
        css = code("qs.css")
        rule = lambda sel: re.search(r"(?m)^\s*" + re.escape(sel) + r"\s*\{([^}]*)\}", css).group(1)
        grid2, row = rule(".qs-grid-2"), rule(".qs-vcards")
        for part in ("grid-template-columns: repeat(2, minmax(0, 1fr))", "gap: var(--sp-3)"):
            self.assertIn(part, grid2)
            self.assertIn(part, row)
        self.assertIn(".qs-vcards { grid-template-columns: minmax(0, 1fr); }", css)      # the phone: one column
        card = rule(".qs-vcard")
        self.assertNotIn("flex: 0 1", card)                                             # no fixed basis: fills its column
        self.assertIn("align-items: stretch", card)
        self.assertIn("background: var(--qs-video-red)", card)
        self.assertIn("color: #fff", card)
        self.assertIn("justify-content: space-between", rule(".qs-vcard__tt"))           # the duration at the bottom
        self.assertIn("-webkit-line-clamp: 2", rule(".qs-vcard__t"))
        self.assertIn("background: var(--qs-video-red)", rule(".qs-vcard__play"))
        self.assertEqual(re.findall(r"--qs-video-red:\s*(#[0-9A-Fa-f]{6})", css), ["#E6002E"])   # declared once
        self.assertEqual(len(re.findall(r"#E6002E", css, re.I)), 1)                       # used only as the token
        self.assertNotIn("gradient", card + rule(".qs-vcard__play") + rule(".qs-vcard__pic"))
        self.assertNotIn("shadow", card + rule(".qs-vcard__play"))

        def lum(h):
            c = [int(h[i:i + 2], 16) / 255.0 for i in (1, 3, 5)]
            c = [x / 12.92 if x <= 0.04045 else ((x + 0.055) / 1.055) ** 2.4 for x in c]
            return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]
        self.assertGreaterEqual(1.05 / (lum("#E6002E") + 0.05), 4.5)                     # white text on it, WCAG AA


NODE_GEO = r"""
%s
const out = [];
for (const [vw, vh] of %s) {
  const lim = widths(vw, vh);
  const row = { vw, vh, lim, fit: [], size: [] };
  for (const g of %s) for (const min of [false, true]) row.fit.push({ g: JSON.stringify(g), min, r: fitGeo(g, vw, vh, min), h: heightOf(fitGeo(g, vw, vh, min).w, min) });
  for (const w of [0, 100, 280, 500, 5000, -40]) row.size.push({ w, r: sizeGeo({ x: 100, y: 60, w: 420 }, w, vw, vh) });
  out.push(row);
}
// how a clip opens: [vw, vh, coarse, footTop]
const open = %s.map(([vw, vh, coarse, foot]) => ({ vw, vh, coarse, foot, r: openGeo(vw, vh, coarse, foot) }));
// a wider screen never opens a narrower window (tall screens: the height does not limit)
const grow = [];
for (let vw = 1100; vw <= 4000; vw += 10) grow.push(openGeo(vw, 2400, false, 2319).w);
console.log(JSON.stringify({ rows: out, open, grow }));
"""
VIEWS = [(1440, 900), (2560, 1440), (1024, 768), (820, 400), (800, 600), (768, 1024), (1100, 300)]
GEOS = [None, {}, {"x": 0, "y": 0, "w": 420}, {"x": -500, "y": -500, "w": 420}, {"x": 99999, "y": 99999, "w": 420},
        {"x": 300, "y": 200, "w": 10}, {"x": 300, "y": 200, "w": 99999}, {"x": "12", "y": None, "w": "wide"},
        {"x": 5.5, "y": 7.25, "w": 333.3}]
FOOT = 81                                                     # the bottom bar of the wizard on a computer
# (vw, vh, coarse) -> the width of the window when the clip opens on a computer (owner 14.11: about a half up to
# 1440, 40 % at 1920, a third from 2560, not narrower than 560, the window not taller than 60 % of the screen)
OPEN_FLOAT = {(1100, 800): 560, (1280, 800): 640, (1366, 768): 683, (1440, 900): 720, (1536, 864): 737, (1680, 1050): 756,
              (1920, 1080): 768, (2560, 1440): 853, (3840, 2160): 1100, (1440, 600): 536, (1280, 500): 430}
OPEN_FULL = [(390, 844, True), (844, 390, True), (1024, 768, True), (1366, 1024, True), (1920, 1080, True),
             (1099, 900, False), (800, 600, False)]


@unittest.skipUnless(shutil.which("node"), "нет node")
class VidGeometryTest(unittest.TestCase):
    """The real functions of vid.js (how the clip opens, place and size of the window) in node."""

    @classmethod
    def setUpClass(cls):
        js = read("vid.js")
        parts = [jsparts.const(js, n) for n in ("HEAD", "FULL_BELOW")] + \
            [jsparts.function(js, n) for n in ("widths", "heightOf", "fitGeo", "share", "openGeo", "sizeGeo")]
        cases = [[vw, vh, False, vh - FOOT] for vw, vh in OPEN_FLOAT] + [[vw, vh, c, vh - FOOT] for vw, vh, c in OPEN_FULL] + \
            [[1440, 900, False, 0], [1440, 900, False, 5000], [1440, 300, False, 219]]
        script = NODE_GEO % ("\n".join(parts), json.dumps(VIEWS), json.dumps(GEOS).replace("NaN", "NaN"), json.dumps(cases))
        p = subprocess.run(["node", "-e", script], stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True, timeout=60)
        if p.returncode != 0:
            raise AssertionError(p.stderr)
        got = json.loads(p.stdout)
        cls.rows, cls.open, cls.grow = got["rows"], got["open"], got["grow"]

    def inside(self, r, h, vw, vh, why):
        self.assertTrue(all(isinstance(r[k], int) for k in "xyw"), why)
        self.assertGreaterEqual(r["x"], 8, why)
        self.assertLessEqual(r["x"] + r["w"], vw - 8, why)
        self.assertGreaterEqual(r["y"], 8, why)
        self.assertLessEqual(r["y"] + h, vh - 8, why)

    def test_the_window_is_always_whole_on_the_screen(self):
        for row in self.rows:
            vw, vh, lim = row["vw"], row["vh"], row["lim"]
            self.assertLessEqual(lim["min"], lim["max"])
            self.assertLessEqual(lim["max"], 1600)
            for f in row["fit"]:
                why = "%dx%d %s min=%s -> %s" % (vw, vh, f["g"], f["min"], f["r"])
                self.inside(f["r"], f["h"], vw, vh, why)
                self.assertTrue(lim["min"] <= f["r"]["w"] <= lim["max"], why)
                self.assertEqual(f["h"], 44 if f["min"] else 44 + round(f["r"]["w"] * 9 / 16) + 14, why)   # the frame is 16:9

    def test_phone_tablet_and_a_narrow_window_open_full_screen(self):
        for o in self.open:
            want = o["coarse"] or o["vw"] < 1100
            self.assertEqual(o["r"]["mode"], "full" if want else "float", o)
            if want:
                self.assertEqual(o["r"], {"mode": "full", "x": 0, "y": 0, "w": o["vw"], "h": o["vh"]})

    def test_a_computer_opens_a_readable_window_bottom_right(self):
        for o in self.open:
            vw, vh, r = o["vw"], o["vh"], o["r"]
            if r["mode"] != "float":
                continue
            why = str(o)
            self.assertEqual(r["h"], 44 + round(r["w"] * 9 / 16) + 14, why)                  # the frame is 16:9
            self.inside(r, r["h"], vw, vh, why)
            self.assertLessEqual(r["w"], 1100, why)
            if vh >= 500:                                                                      # lower — 280 px at least
                self.assertLessEqual(r["h"], 0.6 * vh + 1, why)                                # ≤ 60 % of the screen
            if 0 < o["foot"] < vh and vh >= 600:
                self.assertEqual(r["x"], vw - r["w"] - 24, why)                                # bottom right…
                self.assertEqual(r["y"] + r["h"], o["foot"] - 16, why)                         # …above the bottom bar
        seen = {(o["vw"], o["vh"]): o["r"]["w"] for o in self.open[:len(OPEN_FLOAT)]}
        self.assertEqual(seen, OPEN_FLOAT)
        # no bottom bar on the screen (0 or below the screen) — above the bottom of the screen
        for o in self.open[-3:-1]:
            self.assertEqual((o["r"]["w"], o["r"]["y"] + o["r"]["h"]), (720, 900 - 16), o)
        low = self.open[-1]["r"]                                                               # 1440×300: what fits
        self.inside(low, low["h"], 1440, 300, str(low))

    def test_a_wider_screen_never_opens_a_narrower_window(self):
        self.assertEqual(self.grow, sorted(self.grow))
        self.assertEqual((self.grow[0], self.grow[-1]), (560, 1100))

    def test_resize_keeps_the_corner_and_the_screen(self):
        for row in self.rows:
            vw, vh, lim = row["vw"], row["vh"], row["lim"]
            for s in row["size"]:
                r, why = s["r"], "%dx%d w=%s -> %s" % (vw, vh, s["w"], s["r"])
                self.inside(r, 44 + round(r["w"] * 9 / 16) + 14, vw, vh, why)
                self.assertTrue(lim["min"] <= r["w"] <= lim["max"], why)
                if vh >= 600:
                    self.assertEqual((r["x"], r["y"]), (100, 60), why)             # the top left corner stays
            if vh >= 768 and vw >= 1024:
                self.assertEqual([s["r"]["w"] for s in row["size"]], [280, 280, 280, 500, min(lim["max"], vw - 108, int((vh - 8 - 60 - 58) * 16 / 9)), 280])


NODE_PLACE = r"""
// the real screenKey, places, saved, keep of vid.js on a fake localStorage and screen
const store = {}, g = { screen: { width: 1920, height: 1080 }, localStorage: {
  getItem: (k) => (g.closed ? (() => { throw new Error("closed"); })() : (k in store ? store[k] : null)),
  setItem: (k, v) => { if (g.closed) throw new Error("closed"); store[k] = String(v); } } };
%s
const out = {};
W.geo = { x: 100, y: 200, w: 700 }; keep();
out.one = JSON.parse(store[KEY]);
g.screen = { width: 2560, height: 1440 };
out.otherScreen = saved();
W.geo = { x: 10, y: 20, w: 900 }; keep();
g.screen = { width: 1920, height: 1080 };
out.back = saved();
// the record of 3.3.7.21 (one place, no screen) and junk: not believed, and the next keep drops them
for (const junk of ['{"x":1,"y":2,"w":300}', "not json", '[1,2,3]', '{"1920x1080":{"x":"<b>","y":1,"w":2},"__proto__":{"x":1,"y":1,"w":1},"a":{"x":1,"y":1,"w":1}}']) {
  store[KEY] = junk; W.mem = {};
  (out.junk = out.junk || []).push(saved());
}
W.geo = { x: 5, y: 6, w: 600 }; keep();
out.cleaned = JSON.parse(store[KEY]);
// no more than SCREENS screens: the oldest leave first
for (let i = 0; i < 12; i++) { g.screen = { width: 1000 + i, height: 700 }; W.geo = { x: i, y: i, w: 600 }; keep(); }
out.many = Object.keys(JSON.parse(store[KEY]));
// a closed storage: the page remembers by itself until it reloads
g.closed = true; g.screen = { width: 1600, height: 900 };
W.geo = { x: 7, y: 8, w: 640 }; keep();
out.closed = saved();
g.screen = {};
out.noScreen = screenKey();
console.log(JSON.stringify(out));
"""


@unittest.skipUnless(shutil.which("node"), "нет node")
class VidPlaceTest(unittest.TestCase):
    """vid.js: the place the person chose is kept for each size of the screen, three numbers each (owner 14.11)."""

    @classmethod
    def setUpClass(cls):
        js = read("vid.js")
        parts = [jsparts.const(js, n) for n in ("KEY", "W", "num")] + [jsparts.function(js, n) for n in ("screenKey", "places", "saved", "keep")]
        p = subprocess.run(["node", "-e", NODE_PLACE % "\n".join(parts)], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                           universal_newlines=True, timeout=60)
        if p.returncode != 0:
            raise AssertionError(p.stderr)
        cls.got = json.loads(p.stdout)

    def test_each_screen_has_its_own_place(self):
        g = self.got
        self.assertEqual(g["one"], {"1920x1080": {"x": 100, "y": 200, "w": 700}})
        self.assertIsNone(g["otherScreen"])
        self.assertEqual(g["back"], {"x": 100, "y": 200, "w": 700})

    def test_an_old_or_spoiled_record_is_not_believed(self):
        self.assertEqual(self.got["junk"], [None, None, None, None])
        self.assertEqual(self.got["cleaned"], {"1920x1080": {"x": 5, "y": 6, "w": 600}})

    def test_the_record_stays_small(self):
        self.assertEqual(self.got["many"], ["%dx700" % (1000 + i) for i in range(4, 12)])

    def test_a_closed_storage_breaks_nothing(self):
        self.assertEqual(self.got["closed"], {"x": 7, "y": 8, "w": 640})
        self.assertEqual(self.got["noScreen"], "0x0")


NODE_ASK = r"""
// the real VID, VID_PICS, vidAsk, vidPic, videoPlaques of setup.js; the clock, the timers, the server and the drawing are the test's
let clock = 1000, LANG = "ru", stage = "welcome", shown = null, renders = 0, queued = false;
const timers = [], asked = [];
const now = () => clock;
const setTimeout = (fn, ms) => { timers.push({ fn, at: clock + ms / 1000 }); return timers.length; };
const clearTimeout = (id) => { if (id && timers[id - 1]) timers[id - 1].fn = null; };
const pad2 = (n) => String(n).padStart(2, "0"), arr = (v) => (Array.isArray(v) ? v : []);
const t = (k, v) => k + (v && v.title ? ":" + v.title : "");
const icon = () => null;
const imgs = [];                                              // the posters asked for: their load / error are the test's
const h = (tag, a, ...kids) => { const n = { tag, a, kids }; if (tag === "img") imgs.push(n); return n; };
const vidOpen = () => {};
const window = { KaskadVid: { current: () => "" } };
function api(path) { return new Promise((ok, no) => asked.push({ path, lang: LANG, ok, no })); }
function render() {                                           // like setup.js: a microtask, then draw → head → videoPlaques
  renders++;
  if (queued) return;
  queued = true;
  Promise.resolve().then(() => { queued = false; const v = videoPlaques(stage); shown = v ? v.kids.flat().map((b) => b.a["data-k"]) : []; });
}
%s
const flush = async () => { for (let i = 0; i < 6; i++) await new Promise((r) => setImmediate(r)); };
async function tick(sec) {                                    // the clock goes on; the timers due fire
  clock += sec;
  for (const x of timers) if (x.fn && x.at <= clock) { const f = x.fn; x.fn = null; f(); }
  await flush();
}
const ready = (id, poster) => ({ status: 200, body: { ok: true, clips: [{ id, title: id, dur: 45, ready: true, poster: poster || null }] } });
const reset = () => { clock = 1000; LANG = "ru"; stage = "welcome"; shown = null; asked.length = 0; timers.length = 0; imgs.length = 0; VID_PICS.clear();
  Object.assign(VID, { stage: "", lang: "", clips: [], at: 0, tries: 0, fail: false, busy: false, want: "", timer: 0 }); };
const out = {};

// 1. the first answer is a 500, the second (by itself, within one VID_EVERY) says ready: the button appears
for (const first of ["500", "reject", "no-clips-field"]) {
  reset();
  render(); await flush();
  if (first === "500") asked[0].ok({ status: 500, body: { ok: false } });
  else if (first === "reject") asked[0].no(new Error("no network"));
  else asked[0].ok({ status: 200, body: { ok: true } });
  await flush();
  const after1 = { asks: asked.length, shown, fail: VID.fail };
  await tick(VID_EVERY + 0.2);
  const asks2 = asked.length;
  if (asked[1]) { asked[1].ok(ready("q1")); await flush(); }
  out[first] = { after1, asks2, path: asked[1] && asked[1].path, shown, at: clock - 1000 };
}

// 2. a stage without clips (200, clips: []) is asked once: no timer, no more asks
reset();
render(); await flush();
asked[0].ok({ status: 200, body: { ok: true, clips: [] } }); await flush();
for (let i = 0; i < 5; i++) { await tick(VID_EVERY + 1); render(); await flush(); }
out.none = { asks: asked.length, timers: timers.filter((x) => x.fn).length };

// 3. the stage changes while the answer of the previous one is on its way: asked at once after it
reset();
render(); await flush();
stage = "protocols"; render(); await flush();                // busy: only remembered
const busyAsks = asked.length;
asked[0].ok({ status: 200, body: { ok: true, clips: [] } }); await flush();
out.stage = { busyAsks, asks: asked.map((a) => a.path), clock: clock - 1000 };
if (asked[1]) { asked[1].ok(ready("q2")); await flush(); }
out.stage.shown = shown;

// 4. the language changes while waiting: the same stage again in the new language
reset();
render(); await flush();
LANG = "en"; render(); await flush();
asked[0].ok(ready("q1")); await flush();
out.lang = { asks: asked.map((a) => a.path + "/" + a.lang) };

// 5. GitHub never answers: at most VID_TRIES asks for the stage, then no timer
reset();
render(); await flush();
for (let i = 0; i < 40; i++) { const a = asked[asked.length - 1]; if (a && !a.done) { a.done = true; a.ok({ status: 500, body: {} }); } await tick(VID_EVERY + 1); }
out.tries = { asks: asked.length, timers: timers.filter((x) => x.fn).length };

// 6. a clip with a poster: no plaque until the poster came; it did not come — no plaque, and no second try on the
//    same stage; the next visit of the stage tries once more; a poster that came is not asked again
reset();
render(); await flush();
asked[0].ok(ready("q1", "p1")); await flush();
const p6 = { before: shown, imgs: imgs.length, src: imgs[0] && imgs[0].a.src };
imgs[0].a.on.error(); await flush();
p6.failed = shown;
for (let i = 0; i < 3; i++) { render(); await flush(); }
p6.again = imgs.length;
stage = "protocols"; render(); await flush(); asked[1].ok({ status: 200, body: { ok: true, clips: [] } }); await flush();
stage = "welcome"; render(); await flush(); asked[2].ok(ready("q1", "p1")); await flush();
p6.retry = imgs.length;
imgs[1].a.on.load(); await flush();
p6.loaded = shown;
for (let i = 0; i < 3; i++) { render(); await flush(); }
p6.kept = imgs.length;
const plaque = videoPlaques("welcome").kids.flat()[0];
p6.pic = plaque.kids[0].kids[0] === imgs[1];                  // the same picture in every drawing
out.poster = p6;
console.log(JSON.stringify(out));
"""

NODE_SEEK = r"""
// the real W, unseek, unload, remember, load of vid.js on a fake <video>: the seek to the place of before belongs to
// the load that set it
const el = (tag, a) => Object.assign(new EventTarget(), { tag, a });
const state = () => {}, play = () => {};
class Video extends EventTarget {
  constructor() { super(); this.t = 0; this.seeks = []; this.readyState = 0; this.duration = NaN; this.paused = true; }
  get currentTime() { return this.t; }
  set currentTime(v) { this.t = v; this.seeks.push(v); }
  replaceChildren() {} append() {} setAttribute() {} removeAttribute() {} pause() {} load() { this.readyState = 0; this.t = 0; }
  canPlayType() { return "maybe"; }
  meta() { this.readyState = 1; this.duration = 60; this.dispatchEvent(new Event("loadedmetadata")); }
}
%s
W.body = { removeAttribute() {}, setAttribute() {} };
const clip = (id) => ({ id, sources: [{ src: id + "-hevc", type: "x" }, { src: id + "-h264", type: "y" }] });
const out = {};
const v = W.video = new Video();
// q2 was watched to 30 s; opened again, and q3 is chosen before q2 knew its length
W.pos = { q2: 30 };
W.clip = clip("q2"); load(true);
remember(); W.clip = clip("q3"); load(true);
v.meta();
out.swap = { seeks: v.seeks.slice(), at: v.t, kept: W.pos.q2 };
// back to q2: its place is still there and is taken
remember(); W.clip = clip("q2"); load(true);
v.meta();
out.back = { seeks: v.seeks.slice(), at: v.t };
// the decoder of the first source gave up before the length was known: the next source starts at the same place, once
v.seeks.length = 0; W.pos = { q2: 30 };
W.clip = clip("q2"); load(true);
remember(); load(true, 1);
v.meta(); v.meta();
out.fallback = { seeks: v.seeks.slice(), pending: W.seek === null };
// the window closed before the length was known: nothing waits on the element
v.seeks.length = 0;
W.clip = clip("q2"); load(true); unload();
v.meta();
out.closed = { seeks: v.seeks.slice(), pending: W.seek === null };
console.log(JSON.stringify(out));
"""


@unittest.skipUnless(shutil.which("node"), "нет node")
class VidAskTest(unittest.TestCase):
    """setup.js vidAsk in node: the list of a stage is asked again by itself after a failed answer, after the stage or
    the language changed while waiting, never more than VID_TRIES times."""

    @classmethod
    def setUpClass(cls):
        js = read("setup.js")
        parts = [jsparts.const(js, n) for n in ("VID", "VID_EVERY", "VID_PICS", "vidDur")] + \
            [jsparts.function(js, n) for n in ("vidAsk", "vidPic", "videoPlaques")]
        p = subprocess.run(["node", "--input-type=module", "-e", NODE_ASK % "\n".join(parts)], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                           universal_newlines=True, timeout=60)
        if p.returncode != 0:
            raise AssertionError(p.stderr)
        cls.got = json.loads(p.stdout)
        cls.every = int(re.search(r"VID_EVERY = (\d+)", js).group(1))
        cls.tries = int(re.search(r"VID_TRIES = (\d+)", js).group(1))

    def test_a_failed_answer_is_asked_again_and_the_button_comes(self):
        for first in ("500", "reject", "no-clips-field"):
            g = self.got[first]
            self.assertEqual(g["after1"], {"asks": 1, "shown": [], "fail": True}, first)
            self.assertEqual((g["asks2"], g["path"], g["shown"]), (2, "media?stage=welcome", ["vid-q1"]), first)
            self.assertLessEqual(g["at"], self.every + 1, first)                  # within one VID_EVERY

    def test_a_stage_without_clips_is_asked_once(self):
        self.assertEqual(self.got["none"], {"asks": 1, "timers": 0})

    def test_the_stage_changed_while_waiting(self):
        s = self.got["stage"]
        self.assertEqual((s["busyAsks"], s["asks"], s["clock"]), (1, ["media?stage=welcome", "media?stage=protocols"], 0))
        self.assertEqual(s["shown"], ["vid-q2"])

    def test_the_language_changed_while_waiting(self):
        self.assertEqual(self.got["lang"]["asks"], ["media?stage=welcome/ru", "media?stage=welcome/en"])

    def test_never_more_than_the_tries(self):
        self.assertEqual(self.got["tries"], {"asks": self.tries, "timers": 0})

    def test_a_plaque_only_with_its_poster(self):
        # the poster is asked only for the stage shown; it did not come — no plaque (as a clip without the network);
        # one more try on the next visit of the stage; a poster that came is one picture for every drawing
        self.assertEqual(self.got["poster"], {"before": [], "imgs": 1, "src": "p1", "failed": [], "again": 1, "retry": 2,
                                              "loaded": ["vid-q1"], "kept": 2, "pic": True})


@unittest.skipUnless(shutil.which("node"), "нет node")
class VidSeekTest(unittest.TestCase):
    """vid.js: the place of before is taken by the load that asked for it — never by the next clip (F4)."""

    @classmethod
    def setUpClass(cls):
        js = read("vid.js")
        parts = [jsparts.const(js, "W")] + [jsparts.function(js, n) for n in ("unseek", "unload", "remember", "load")]
        p = subprocess.run(["node", "-e", NODE_SEEK % "\n".join(parts)], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                           universal_newlines=True, timeout=60)
        if p.returncode != 0:
            raise AssertionError(p.stderr)
        cls.got = json.loads(p.stdout)

    def test_the_next_clip_starts_from_its_beginning(self):
        self.assertEqual(self.got["swap"], {"seeks": [], "at": 0, "kept": 30})

    def test_the_clip_comes_back_to_its_place(self):
        self.assertEqual(self.got["back"], {"seeks": [30], "at": 30})

    def test_the_next_source_of_the_same_clip_seeks_once(self):
        self.assertEqual(self.got["fallback"], {"seeks": [30], "pending": True})

    def test_a_closed_window_seeks_nothing(self):
        self.assertEqual(self.got["closed"], {"seeks": [], "pending": True})


def serve(d):
    """tools/qs_media.py serve on a free port -> (process, base address)."""
    p = subprocess.Popen([sys.executable, TOOL, "serve", "--dir", d, "--port", "0"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                         universal_newlines=True)
    for _ in range(3):
        line = p.stdout.readline()
        m = re.match(r"(http://127\.0\.0\.1:\d+)/setup/index\.html\?mock=1&media=1", line.strip())
        if m:
            return p, m.group(1)
    p.kill()
    raise AssertionError("tools/qs_media.py serve did not start")


@unittest.skipUnless(shutil.which("node"), "нет node")
class VidChromeTest(unittest.TestCase):
    """The plaques of a stage and the window in a real Chrome; the clips come through the real kaskad.panel.media."""

    @classmethod
    def setUpClass(cls):
        cls.dir = tempfile.mkdtemp(prefix="k3vid-")
        cls.srv = None
        try:
            fixture(os.path.join(cls.dir, "m"))
            cls.srv, base = serve(os.path.join(cls.dir, "m"))
            r = subprocess.run(["node", CHECK, base], stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=300)
        finally:
            if cls.srv is not None:
                cls.srv.kill()
                cls.srv.wait()
                cls.srv.stdout.close()
            shutil.rmtree(cls.dir, ignore_errors=True)
        if r.returncode != 0:
            raise AssertionError(r.stderr.decode("utf-8", "replace")[-1500:])
        cls.got = json.loads(r.stdout.decode("utf-8").strip().split("\n")[-1])

    def setUp(self):
        if self.got.get("skip"):
            self.skipTest(self.got["skip"])

    def on_screen(self, g, edge=8):
        w = g["win"]
        self.assertTrue(w["x"] >= edge and w["y"] >= edge and w["r"] <= g["vw"] - edge and w["b"] <= g["vh"] - edge, w)

    def frame_16_9(self, g):
        b = g["body"]
        self.assertAlmostEqual(b["w"] / float(b["h"]), 16 / 9.0, delta=0.03, msg=str(b))

    def test_no_errors_on_the_page(self):
        self.assertEqual(self.got["errors"], [])

    def test_no_media_no_buttons(self):
        self.assertEqual(self.got["none"], {"btns": [], "win": False})

    def test_two_clips_two_plaques(self):
        b = self.got["buttons"]
        self.assertEqual([(x["k"], x["title"], x["dur"], x["tag"], x["exp"]) for x in b],
                         [("vid-q2", "Узел или пробросы", "0:02", "BUTTON", "false"), ("vid-q3", "Свой домен вместо Reality", "0:02", "BUTTON", "false")])
        self.assertEqual(b[0]["aria"], "Открыть видео «Узел или пробросы», 0:02")
        # the poster of the clip (the address from the server); q3 has none in the manifest — an empty frame with «▶»
        self.assertEqual((b[0]["img"], b[1]["img"]), ({"ok": True, "src": "api/setup/media/q2-ru-poster", "alt": ""}, None))
        # side by side, one row, the same height; under the text of the head
        self.assertEqual((b[0]["r"]["y"], b[0]["r"]["h"]), (b[1]["r"]["y"], b[1]["r"]["h"]))
        self.assertLess(b[0]["r"]["x"] + b[0]["r"]["w"], b[1]["r"]["x"])
        # owner 14.11 «не выровнено»: the row has the edges, the columns and the gap of the mode cards under it, its
        # left edge is the left edge of the title; YouTube red, white title, duration and «▶»
        w = self.got["row"]
        self.assertEqual((w["row"], w["cols"], w["gap"]), (w["grid"], w["gcols"], w["ggap"]), w)
        self.assertEqual(w["row"]["l"], w["h1"]["l"])
        self.assertEqual((b[0]["r"]["x"], b[1]["r"]["x"] + b[1]["r"]["w"]), (w["grid"]["l"], w["grid"]["r"]))
        self.assertEqual((w["bg"], w["play"]), ("rgb(230, 0, 46)", "rgb(230, 0, 46)"))
        self.assertEqual((w["fg"], w["d"], w["playFg"]), ("rgb(255, 255, 255)",) * 3)
        self.assertEqual(self.got["list"], [{"id": "q2", "ready": True, "types": ["hvc1", "avc1"]}, {"id": "q3", "ready": True, "types": ["avc1"]}])

    def test_open(self):
        g = self.got["open"]
        self.assertEqual((g["role"], g["modal"], g["label"], g["title"]), ("dialog", "false", "Видео: Узел или пробросы", "Узел или пробросы"))
        self.assertTrue(g["focusIn"])
        self.assertEqual((g["dock"], g["btn"]["exp"], g["html"], g["appInert"]), ("float", "true", None, False))
        self.on_screen(g)
        # 1440 × 900: half of the screen, bottom right, above the bottom bar of the page (openGeo)
        self.assertEqual(g["st"]["geo"], {"x": 1440 - 720 - 24, "y": g["foot"]["y"] - 16 - (44 + 405 + 14), "w": 720})
        self.assertLessEqual(g["win"]["b"], g["foot"]["y"])
        self.assertTrue(g["mainFree"])
        self.frame_16_9(g)
        self.assertEqual(g["poster"], "api/setup/media/q2-ru-poster")
        self.assertEqual(g["nsrc"], int(self.got["canHevc"]) + int(self.got["canH264"]))
        if not self.got["canH264"]:
            self.skipTest("этот Chrome не играет H.264")
        # HEVC first when the browser plays it, H.264 otherwise
        self.assertEqual((g["state"], g["src"]), ("ok", "q2-ru-hevc" if self.got["canHevc"] else "q2-ru-h264"))

    def test_drag_by_the_header(self):
        d = self.got["drag"]
        self.assertEqual(d["to"], {"x": d["from"]["x"] - 300, "y": d["from"]["y"] - 200, "w": d["from"]["w"]})
        out = self.got["dragOut"]
        self.assertEqual(out["st"]["geo"], {"x": 8, "y": 8, "w": d["from"]["w"]})
        self.assertEqual(list(json.loads(out["saved"]).values()), [out["st"]["geo"]])   # the browser remembers the place (of this screen)
        self.on_screen(self.got["dragOut2"])

    def test_resize_by_the_corner(self):
        s = self.got["size"]
        self.assertEqual(s["to"]["st"]["geo"], dict(s["from"], w=s["from"]["w"] + 160))
        self.frame_16_9(s["to"])
        self.assertEqual(self.got["sizeMin"]["w"], 280)
        big = self.got["sizeMax"]
        self.on_screen(big)
        self.frame_16_9(big)
        self.assertEqual((big["st"]["geo"]["x"], big["st"]["geo"]["y"]), (s["from"]["x"], s["from"]["y"]))

    def test_keyboard(self):
        k = self.got["keys"]
        self.assertEqual(k["k1"], {"x": k["k0"]["x"] - 16 + 64, "y": k["k0"]["y"] + 16, "w": k["k0"]["w"]})    # ←, ↓, Shift+→
        self.assertEqual(k["k2"], dict(k["k1"], w=k["k1"]["w"] + 32))
        self.assertEqual(list(json.loads(k["saved"]).values()), [k["k2"]])
        self.assertEqual(k["labels"][:4], ["Переместить окно. С клавиатуры — стрелками", "Изменить размер окна. С клавиатуры — стрелками",
                                           "Свернуть видео", "Закрыть видео"])
        # the 2-s fixture clip has usually ended by now («Смотреть»); on a loaded machine it may still play («Пауза»)
        self.assertIn(k["labels"][4], ("Смотреть", "Пауза"))
        self.assertTrue(self.got["escInert"])                                  # under a window of the page Esc is not ours
        e = self.got["esc"]
        self.assertEqual((e["st"]["open"], e["win"], e["focusK"]), (False, None, "vid-q3"))

    def test_minimize(self):
        m = self.got["min"]
        self.assertEqual((m["st"]["min"], m["body"], m["exp"], m["playShown"]), (True, None, "false", True))
        self.assertLessEqual(m["win"]["h"], 46)
        if self.got["canH264"]:
            self.assertTrue(m["toggled"])
        u = self.got["unmin"]
        self.assertFalse(u["st"]["min"])
        self.frame_16_9(u)

    def test_another_clip_in_the_same_window(self):
        s = self.got["swap"]
        self.assertEqual((s["st"]["id"], s["wins"], s["title"], s["poster"]), ("q3", 1, "Свой домен вместо Reality", ""))
        self.assertEqual([(b["k"], b["exp"]) for b in s["btns"]], [("vid-q2", "false"), ("vid-q3", "true")])
        if self.got["canH264"]:
            self.assertEqual(s["src"], "q3-ru-h264")

    def test_place_is_remembered_and_a_spoiled_record_is_not_believed(self):
        r = self.got["reload"]
        self.assertEqual(r["after"], r["before"])
        self.assertEqual(self.got["closed"]["focusK"], "vid-q2")
        # another screen: its own place (none yet — openGeo); back on the first — the place chosen there
        o = self.got["otherScreen"]
        self.assertNotEqual(o["sk"], o["sk2"])
        self.assertEqual(o["g"]["st"]["geo"], {"x": 696, "y": o["g"]["foot"]["y"] - 16 - 463, "w": 720})
        self.assertEqual(o["back"], r["before"])
        self.assertEqual(json.loads(o["g"]["saved"])[o["sk"]], r["before"])
        # junk, and the record of 3.3.7.21 (one place without a screen): not believed — openGeo
        for g in self.got["badSaved"][:3]:
            self.assertEqual((g["st"]["geo"]["w"], g["st"]["geo"]["x"]), (720, g["vw"] - 720 - 24), g["saved"])
            self.assertLessEqual(g["win"]["b"], g["foot"]["y"])
        self.on_screen(self.got["badSaved"][3])                                  # a place off the screen: back on it
        self.assertEqual(self.got["badSaved"][3]["st"]["geo"]["w"], 280)

    def test_a_clip_that_did_not_load(self):
        f = self.got["fail"]
        self.assertEqual((f["state"], f["retry"], f["text"]), ("fail", True, "не загрузилосьПовторить"))

    def test_the_decoder_gave_up_the_next_source_plays(self):
        f = self.got["fallback"]
        if not (self.got["canHevc"] and self.got["canH264"]):
            self.skipTest("этот Chrome не играет оба кодека")
        self.assertEqual((f["from"], f["to"]), (["q2-ru-hevc", 2], ["q2-ru-h264", 1, "ok"]))
        self.assertEqual(f["last"], "fail")                                    # no source left — the line and «Повторить»

    def full(self, g, vw, vh, coarse=True):
        # the whole screen; the page under it does not react, scroll or take the focus; an own entry in the history
        self.assertEqual((g["dock"], g["st"]["dock"], g["coarse"]), ("full", "full", coarse))
        self.assertEqual(g["win"], {"x": 0, "y": 0, "w": vw, "h": vh, "r": vw, "b": vh})
        self.assertEqual((g["html"], g["scrollOv"], g["appInert"], g["layersInert"]), ("full", "hidden", True, True))
        self.assertEqual((g["st"]["hist"], g["histOwn"], g["modal"], g["focusIn"]), (True, True, "true", True))

    def closed(self, g, before):
        self.assertEqual((g["win"], g["html"], g["scrollOv"], g["appInert"], g["layersInert"]), (None, None, "auto", False, False))
        self.assertEqual((g["histOwn"], g["focusK"], g["scroll"]), (False, "vid-q2", before["scroll"]))

    def test_phone_plaques_in_a_column_the_clip_full_screen(self):
        before, p = self.got["phoneBefore"], self.got["phone"]
        r = [b["r"] for b in before["btns"]]
        self.assertEqual((r[0]["x"], r[0]["w"]), (r[1]["x"], r[1]["w"]))           # one under the other, the width of the page
        self.assertGreater(r[1]["y"], r[0]["y"] + r[0]["h"])
        self.assertLessEqual(r[0]["x"] + r[0]["w"], before["vw"])
        w = before["row"]                                                           # one column, the edges of the cards
        self.assertEqual((w["row"], len(w["cols"].split())), (w["grid"], 1))
        self.assertEqual((r[0]["x"], r[0]["x"] + r[0]["w"]), (w["grid"]["l"], w["grid"]["r"]))
        self.full(p, 390, 844)
        self.assertEqual(p["shown"], [False, False, False, False, True])             # no grip, size, minimize — only ×
        self.assertEqual(p["fsAsk"], 1)                                             # a finger: the full screen of the browser asked
        c = p["close"]
        self.assertEqual((c["w"], c["h"]), (44, 44))
        self.assertGreaterEqual(c["r"], 390 - 8)                                    # top right
        self.assertLessEqual(c["t"], 8)
        self.full(self.got["phoneLand"], 844, 390)                                 # lying, too

    def test_phone_esc_back_and_the_cross_close(self):
        before = self.got["phoneBefore"]
        self.closed(self.got["phoneEsc"], before)
        self.full(self.got["phoneBack"]["open"], 390, 844)
        self.closed(self.got["phoneBack"]["closed"], before)                        # «Назад» of the browser
        self.closed(self.got["phoneX"], before)                                     # × takes its history entry off

    def test_tablet_and_a_narrow_window_full_screen(self):
        self.full(self.got["tablet"], 1024, 768)
        self.assertEqual(self.got["tablet"]["shown"], [False, False, False, False, True])
        n = self.got["narrow"]
        self.full(n, 1000, 800, coarse=False)
        self.assertEqual((n["fsAsk"], n["st"]["fs"]), (0, False))                   # a mouse: not the full screen of the browser
        self.assertEqual((self.got["narrowClosed"]["win"], self.got["narrowClosed"]["html"], self.got["narrowClosed"]["focusK"]), (None, None, "vid-q2"))

    def test_the_video_own_full_screen_does_not_close_the_window(self):
        # review 3.3.7.22 F1: a narrow computer window, the fullscreen button of the <video> and Esc — the clip stays;
        # the full screen of the window itself (a phone, a tablet) and out of it — the clip is closed, as before
        v = self.got["narrowVideoFs"]
        self.assertEqual((v["in"]["open"], v["in"]["fs"], v["out"]["open"], v["out"]["dock"]), (True, False, True, "full"))
        o = self.got["narrowOwnFs"]
        self.assertEqual((o["in"]["open"], o["in"]["fs"]), (True, True))
        self.assertEqual((o["out"]["win"], o["out"]["html"], o["out"]["st"]["open"]), (None, None, False))

    def test_a_reload_with_the_clip_full_screen_leaves_no_mark_in_the_history(self):
        # review 3.3.7.22 F2: the record { qsv } of a full-screen clip does not outlive a reload of the page
        r = self.got["phoneReload"]
        self.assertEqual((r["before"], r["after"]), (True, {"qsv": False, "win": False}))

    def test_the_screen_of_a_closed_wizard_closes_the_window(self):
        self.assertFalse(self.got["sys"])
        # the page closes it in the middle of its own drawing: quiet — no onChange (no second drawing of the page)
        self.assertEqual(self.got["quiet"], {"quiet": ["q3"], "all": ["q3", "q3", ""], "open": False})

    def test_english(self):
        e = self.got["en"]
        self.assertEqual([(b["k"], b["title"], b["dur"], b["aria"]) for b in e["btns"]], [("vid-q1", "What Kaskad is", "0:02", "Open the video “What Kaskad is”, 0:02")])
        self.assertEqual(e["win"], {"label": "Video: What Kaskad is", "title": "What Kaskad is", "src": "q1-en-h264" if self.got["canH264"] else e["win"]["src"],
                                    "poster": "api/setup/media/q1-en-poster"})
        self.assertEqual(e["labels"], ["Move the window. On a keyboard — arrow keys", "Resize the window. On a keyboard — arrow keys",
                                       "Minimize the video", "Close the video"])


PANEL_CHECK = os.path.join(ROOT, "tests", "setup", "vid_panel_check.mjs")


@unittest.skipUnless(shutil.which("node"), "нет node")
class VidPanelTest(SetupWebCase):
    """The whole way through the REAL panel: the page of the wizard under its secret path, the one-time link, the
    routes api/setup/media of the server, its CSP. K3_VID_DIR=<folder of tools/qs_media.py add> — the same with real
    clips instead of the tiny ones (K3_VID_SEEK=<second> to seek to)."""

    def test_the_clip_plays_and_seeks_through_the_panel(self):
        own = os.environ.get("K3_VID_DIR")
        d = own or fixture(os.path.join(tempfile.mkdtemp(prefix="k3vidp-"), "m"))
        if not own:
            self.addCleanup(shutil.rmtree, os.path.dirname(d), True)
        with open(os.path.join(d, "media.json"), encoding="utf-8") as f:
            man = media.parse(json.load(f))
        asked = []

        def local(f, ref, probe=False):                                        # GitHub of the test: the folder
            asked.append((f.key, probe))
            with open(os.path.join(d, f.path), "rb") as fh:
                return b"" if probe else bytearray(fh.read(f.bytes + 1))

        p = mock.patch.object(media, "_remote", local)
        p.start()
        self.addCleanup(p.stop)
        self.addCleanup(media.use, None)
        media.use(man)
        url = "http://127.0.0.1:%d%s/?t=%s" % (self.port, self.base, self.token)
        r = subprocess.run(["node", PANEL_CHECK, url, os.environ.get("K3_VID_SEEK", "1.2")], stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=300)
        self.assertEqual(r.returncode, 0, r.stderr.decode("utf-8", "replace")[-1500:])
        got = json.loads(r.stdout.decode("utf-8").strip().split("\n")[-1])
        if got.get("skip"):
            self.skipTest(got["skip"])
        if own:
            print(json.dumps(got, ensure_ascii=False, indent=1))
        self.assertEqual(got["errors"], [])
        self.assertEqual(got["outside"], [])                                   # the page asks nobody but its server
        self.assertEqual(got["address"], self.base + "/")                      # the token left the address bar
        # the link opened the page of the button first (HUNT-security S-1): the token already off the address bar, a
        # script's click went nowhere, the real press opened the wizard
        self.assertEqual(got["linkPage"]["address"], self.base + "/", got["linkPage"])
        self.assertTrue(got["linkPage"]["field"])
        self.assertEqual(got["linkPage"]["scriptClick"], "stayed")
        self.assertTrue(got["csp"] and all(c == server.CSP for c in got["csp"]), got["csp"])
        self.assertNotIn("media-src", server.CSP)
        self.assertIn("default-src 'self'", server.CSP)
        self.assertTrue(got["button"], "нет кнопки ролика на этапе «Вход»")
        if not got["canPlay"]:
            self.skipTest("этот Chrome не играет ни HEVC, ни H.264")
        play, seek = got["play"], got["seek"]
        self.assertEqual((play["state"], play["err"]), ("ok", 0), play)
        self.assertRegex(play["src"], r"^q1-ru-(hevc|h264)$")
        self.assertGreater(play["w"], 0)
        self.assertEqual((seek["err"], seek["seeking"]), (0, False), seek)
        self.assertGreaterEqual(seek["ready"], 2, seek)
        self.assertGreater(seek["time"], 0.5, seek)
        clips = [m for m in got["media"] if not m["key"].endswith("-poster")]
        self.assertTrue(clips and all(m["status"] in (200, 206) and m["type"] == "video/mp4" for m in clips), got["media"])
        self.assertTrue(any(m["status"] == 206 and re.match(r"bytes \d+-\d+/\d+$", m["range"]) for m in clips), got["media"])
        self.assertTrue(all(m["cache"] == "private, max-age=86400" for m in got["media"]), got["media"])
        self.assertEqual(got["session"], 401)                                  # without the cookie of the wizard — nothing
        self.assertEqual(len([k for k, probe in asked if not probe and not k.endswith("-poster")]), 1)   # one download


if __name__ == "__main__":
    unittest.main()
