"""«Схема» (graph.js): the background re-read of the scheme once a minute (F3) must not disturb the page (review
14.11, S2). Before: every 60 s ``load({keep: true})`` -> ``setBase`` -> ``renderInspector`` -> ``clear`` — an open list
in the card on the right closed, its scroll went to the top, the focus was lost; with the server unreachable a toast
«не удалось загрузить» came every minute.

Now: the same document (without the live numbers, the seconds of a silent exit and the layout the tab saves itself) —
only the live numbers; the focus in the card on the right — not this round; no answer — silently (next round). A real
change (a re-pin of the collector, another tab's layout) still rebuilds — the card keeps its scroll and focus
(``inspState``/``inspRestore``, checked in Chrome by tools/k3_scheme_check.mjs). The real functions run in node
(tests/jsparts.py); a function the code does not have is skipped, so the test fails against the code before the fix."""

import json
import os
import shutil
import subprocess
import tempfile
import unittest

from tests import jsparts

STATIC = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
                      "lib", "kaskad", "panel", "static")
FUNCS = ("later", "safetyRefetch", "inspFocused", "docSig", "load")


def scope():
    with open(os.path.join(STATIC, "graph.js"), encoding="utf-8") as f:
        js = f.read()
    parts = []
    for name in FUNCS:
        try:
            parts.append(jsparts.function(js, name))
        except KeyError:
            pass
    return r"""
var SAFETY_MS = 5;
var insp = { hidden: false, contains: function (el) { return !!(el && el.inInsp); } };
var document = { hidden: false, activeElement: { inInsp: false }, body: {} };
var N = { get: 0, setBase: 0, toast: 0, merge: 0, live: 0 }, ANSWER = null;
var S = { timers: {}, base: null, baseSig: null, layoutVersion: 0, loadSeq: 0, dialog: null, gesture: null, busy: false,
          live: { ts: 100 }, dom: { insp: insp, loading: { hidden: true, textContent: '' } } };
function t(k) { return k; }
function errText() { return 'no'; }
function toast() { N.toast++; }
function mergeLive() { N.merge++; }
function updateLive() { N.live++; }
function call() { N.get++; return Promise.resolve(ANSWER); }
""" + "\n".join(parts) + r"""
function setBase(doc) { N.setBase++; S.base = doc; S.baseSig = typeof docSig === 'function' ? docSig(doc) : null;
  S.layoutVersion = doc.layout_version; }
function doc(extra) {
  var d = { ok: true, version: 'g1', layout_version: 3, nodes: [
      { id: 'u-1', type: 'user', position: { x: 10, y: 20 }, data: { name: 'Мама', devices: [{ id: 'd-2', now: { exit: 'e-1' } }, { id: 'd-1', now: null }] } },
      { id: 'exit:e-1', type: 'exit', position: null, data: { id: 'e-1', state: 'alive', fails: 1, silent: 12, silent_since: 1791190000 } }],
    edges: [], live: { ts: 200, devices: {} } };
  (extra || function () {})(d);
  return d;
}
var wait = function (ms) { return new Promise(function (r) { setTimeout(r, ms); }); };
"""


def run(script):
    with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False, encoding="utf-8") as f:
        f.write(scope() + "\n(async function () {\n" + script + "\n})().catch(function (e) { console.log(JSON.stringify({ crash: String(e && e.stack || e) })); });\n")
        path = f.name
    try:
        res = subprocess.run(["node", path], stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30)
    finally:
        os.unlink(path)
    if res.returncode != 0:
        raise AssertionError("node: %s" % res.stderr.decode("utf-8", "replace")[-2000:])
    out = json.loads(res.stdout.decode("utf-8").strip().splitlines()[-1])
    if isinstance(out, dict) and "crash" in out:
        raise AssertionError(out["crash"])
    return out


@unittest.skipUnless(shutil.which("node"), "нет node: функции graph.js не запустить")
class SafetyRefetchTest(unittest.TestCase):
    def test_same_document_only_live(self):
        """The same scheme, new live numbers, other seconds of a silent exit, other positions and device order (the
        tab saved its layout): nothing is rebuilt, the live numbers are taken."""
        out = run(r"""
setBase(doc()); N.setBase = 0;
ANSWER = { ok: true, data: doc(function (d) { d.live = { ts: 260, devices: { 'd-1': { online: true } } }; d.nodes[1].data.silent = 72; d.nodes[1].data.silent_since = 1791190072;
  d.nodes[0].position = { x: 300, y: 40 }; d.nodes[0].data.devices.reverse(); }) };
safetyRefetch(); await wait(30); clearTimeout(S.timers.safety);
console.log(JSON.stringify(N));
""")
        self.assertGreaterEqual(out["get"], 1)
        self.assertEqual(out["setBase"], 0, out)
        self.assertGreaterEqual(out["merge"], 1)
        self.assertGreaterEqual(out["live"], 1)

    def test_a_change_still_rebuilds(self):
        """A re-pin of the collector (only the device's «now» changed) and another tab's layout (layout_version) —
        the scheme is rebuilt (F3 stays)."""
        out = run(r"""
var r = {};
setBase(doc()); N.setBase = 0;
ANSWER = { ok: true, data: doc(function (d) { d.nodes[0].data.devices[1].now = { exit: 'e-1' }; }) };
await new Promise(function (ok) { load({ keep: true, safety: true }); setTimeout(ok, 5); }); r.repin = N.setBase;
ANSWER = { ok: true, data: doc(function (d) { d.nodes[0].data.devices[1].now = { exit: 'e-1' }; d.layout_version = 4; }) };
await new Promise(function (ok) { load({ keep: true, safety: true }); setTimeout(ok, 5); }); r.layout = N.setBase;
console.log(JSON.stringify(r));
""")
        self.assertEqual(out, {"repin": 1, "layout": 2})

    def test_focus_in_the_card_waits(self):
        """A list or a field of the card on the right has the focus (an open dropdown): this round does not re-read."""
        out = run(r"""
setBase(doc());
document.activeElement = { inInsp: true };
ANSWER = { ok: true, data: doc(function (d) { d.version = 'g2'; }) };
safetyRefetch(); await wait(30); clearTimeout(S.timers.safety);
var r = { focused: N.get };
document.activeElement = { inInsp: false };
safetyRefetch(); await wait(12); clearTimeout(S.timers.safety);
r.free = N.get;
console.log(JSON.stringify(r));
""")
        self.assertEqual(out["focused"], 0)
        self.assertGreaterEqual(out["free"], 1)

    def test_no_toast_from_the_background(self):
        """The server does not answer: the background re-read is silent; a re-read the owner asked for still says it."""
        out = run(r"""
setBase(doc());
ANSWER = { ok: false, status: 0, data: null };
safetyRefetch(); await wait(30); clearTimeout(S.timers.safety);
var r = { safety: N.toast };
await new Promise(function (ok) { load({ keep: true }); setTimeout(ok, 5); });
r.asked = N.toast;
console.log(JSON.stringify(r));
""")
        self.assertEqual(out["safety"], 0)
        self.assertEqual(out["asked"], 1)


if __name__ == "__main__":
    unittest.main()
