"""«Схема» (graph.js), the small findings of FIND-scheme 14.11 — the real functions run in node (tests/jsparts.py):

LV7  an exit still «работает» but its last checks got no answer — «нет ответа n из m» (live.json fails / dies_after);
F9, LV5  the eyebrow of an exit card names its protocol (VLESS, Hysteria2 …; WireGuard for a plain WG key);
LV2  a bundle says «3 из 5 на связи» when only some of its devices are connected (the rate comes from those);
F7   the same snapshot again keeps the rate; a counter or the clock going back — the rate is unknown, not a jump;
F6   the page trusts live numbers as long as the server does (LIVE_STALE = live.STALE);
F5   the effective route of a device is the server's (``effective``) until the owner edits a route;
LV4  the first view of a big scheme is readable (zoom >= READABLE), centred on its active part;
LV6  a label with no free spot near its line is hidden (``is-nospot``), unless the line is hovered or selected; a narrow
     gap takes the label in two lines, then three (review 14.11); a selected line asks for the layout (its label);
LV3, LV9  the rows of a group card by level, «сейчас» where the devices are (now_tiers);
LV13 the KPI with domestic exits only says how many of them work, not «работают 0 из 0» (review 14.11).
A function the code does not have is skipped, so the same test runs against the code before the fix and fails there."""

import json
import os
import shutil
import subprocess
import tempfile
import unittest

from tests import jsparts

STATIC = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
                      "lib", "kaskad", "panel", "static")

FUNCS = ("clamp", "mergePatch", "mergeLive", "bytePair", "exitRates", "liveFresh", "devRate", "devOnline", "liveExitSt",
         "dupExit", "isXrayKind", "exitProto", "exitKindText", "quiet", "onNow", "edgeShort", "sameRoute", "effRoute", "fitView",
         "bez", "mid", "labelSpot", "groupRows", "tierNow", "select", "renderKpis", "sumRates", "setText", "exitSt",
         "exitsNoData")
VARS = ("LIVE_STALE", "READABLE", "XPROTO", "LAB_GAP", "LAB_TS")


def scope():
    with open(os.path.join(STATIC, "graph.js"), encoding="utf-8") as f:
        js = f.read()
    parts = []
    for name in VARS:
        try:
            parts.append(jsparts.const(js, name, keyword="var"))
        except KeyError:
            pass
    for name in FUNCS:
        try:
            parts.append(jsparts.function(js, name))
        except KeyError:
            pass
    return r"""
var OWN = Object.prototype.hasOwnProperty;
function t(key, a) { return a ? key + JSON.stringify(a) : key; }
function tn(key, n) { return key + '=' + n; }
function kindTitle(k) { return k; }
function classes() { var s = {}; return { add: function (c) { s[c] = 1; }, remove: function (c) { delete s[c]; },
  toggle: function (c, on) { if (on) s[c] = 1; else delete s[c]; }, contains: function (c) { return !!s[c]; } }; }
var S = { live: { devices: {}, exits: {}, inbounds: {}, groups: {}, ts: null }, rates: {}, prev: {}, liveAt: 0,
          xrates: {}, idx: { node: {}, dev: {}, user: {} }, draft: null, base: {} };
""" + "\n".join(parts) + "\n"


def run(script):
    with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False, encoding="utf-8") as f:
        f.write(scope() + "\n" + script)
        path = f.name
    try:
        res = subprocess.run(["node", path], stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30)
    finally:
        os.unlink(path)
    if res.returncode != 0:
        raise AssertionError("node: %s" % res.stderr.decode("utf-8", "replace")[-2000:])
    return json.loads(res.stdout.decode("utf-8").strip().splitlines()[-1])


@unittest.skipUnless(shutil.which("node"), "нет node: функции graph.js не запустить")
class LiveBitsTest(unittest.TestCase):
    def test_lv7_quiet_exit(self):
        """«работает», 2 checks of 3 without an answer — {n: 2, m: 3}; no fails, dead, or stale data — nothing."""
        out = run(r"""
S.live.ts = 1000; S.liveAt = Date.now();
S.live.exits = { a: { state: 'ok', fails: 2, dies_after: 3 }, b: { state: 'ok', fails: 0, dies_after: 3 },
                 c: { state: 'dead', fails: 3, dies_after: 3 }, d: { state: 'ok', fails: 4 } };
var r = { a: quiet('a'), b: quiet('b'), c: quiet('c'), d: quiet('d') };
S.liveAt = 0; r.stale = quiet('a');
console.log(JSON.stringify(r));
""")
        self.assertEqual(out, {"a": {"n": 2, "m": 3}, "b": None, "c": None, "d": {"n": 4, "m": 4}, "stale": None})

    def test_f9_lv5_exit_kind(self):
        out = run(r"""
console.log(JSON.stringify([exitKindText({ id: 'e-0000000001', kind: 'xray', proto: 'hy2' }),
  exitKindText({ id: 'e-0000000002', kind: 'xray' }), exitKindText({ id: 'e-0000000003', kind: 'awg', wg: true }),
  exitKindText({ id: 'e-0000000004', kind: 'awg' }), exitKindText({ id: 'e-0000000005-2', kind: 'awg' })]));
""")
        self.assertEqual(out, ['graph.exit.kind.proto{"proto":"Hysteria2"}', 'graph.exit.kind.proto{"proto":"VLESS"}',
                               "graph.exit.kind.wg", "graph.exit.kind.awg", "graph.exit.kind.dup"])

    def test_lv2_bundle_counts_the_connected(self):
        out = run(r"""
S.live.ts = 1000; S.liveAt = Date.now();
S.live.devices = { a: { online: true }, b: { online: true }, c: { online: true }, d: { online: false }, e: { online: false } };
var r = { some: edgeShort({ type: 'route', devs: ['a', 'b', 'c', 'd', 'e'] }), all: edgeShort({ type: 'route', devs: ['a', 'b', 'c'] }),
          none: edgeShort({ type: 'route', devs: ['d', 'e'] }) };
S.liveAt = 0; r.stale = edgeShort({ type: 'route', devs: ['a', 'b', 'c', 'd', 'e'] });
console.log(JSON.stringify(r));
""")
        self.assertEqual(out, {"some": 'graph.edge.devsOn{"n":3,"m":5}', "all": "graph.devices=3",
                               "none": "graph.devices=2", "stale": "graph.devices=5"})

    def test_f7_same_snapshot_and_counter_back(self):
        out = run(r"""
var r = {};
mergeLive({ full: true, ts: 1000, devices: { a: { online: true, rx: 0, tx: 0 } } }, true);
mergeLive({ ts: 1010, devices: { a: { online: true, rx: 0, tx: 12500000 } } }, false); r.first = S.rates.a;
mergeLive({ full: true, ts: 1010, devices: { a: { online: true, rx: 0, tx: 12500000 } } }, true); r.same = S.rates.a;
mergeLive({ ts: 1020, devices: { a: { online: true, rx: 0, tx: 100 } } }, false); r.back = S.rates.a;
mergeLive({ ts: 1030, devices: { a: { online: true, rx: 0, tx: 12500100 } } }, false); r.after = S.rates.a;
console.log(JSON.stringify(r));
""")
        self.assertEqual(out, {"first": 10e6, "same": 10e6, "back": None, "after": 10e6})

    def test_f6_stale_as_the_server(self):
        from kaskad.gw import live
        out = run("console.log(JSON.stringify(LIVE_STALE));")
        self.assertEqual(out, live.STALE)

    def test_f5_server_route_until_edited(self):
        """The device route points to a group that is gone: the server falls to the default route (``effective``);
        the page shows that, not the dead route. Once the owner edits the device route — the draft."""
        out = run(r"""
var gone = { via: 'group:g-000000', fail: 'block' }, def = { via: 'pool', fail: 'block' };
S.base = { default_route: def };
S.idx.dev = { d1: { id: 'd1', user: 'u1', route: gone, effective: { via: 'pool', fail: 'block', from: 'default' } } };
S.idx.user = { u1: { id: 'u1', route: null } };
S.draft = { devices: { d1: { user: 'u1', route: gone } }, users: { u1: { route: null } }, def: def };
var r = { server: effRoute('d1') };
S.draft.devices.d1.route = { via: 'direct', fail: 'block' }; r.edited = effRoute('d1');
console.log(JSON.stringify(r));
""")
        self.assertEqual(out["server"], {"via": "pool", "fail": "block", "from": "default"})
        self.assertEqual(out["edited"], {"via": "direct", "fail": "block", "from": "device"})

    def test_lv4_first_view_readable(self):
        """1440x900, a scheme 3000x1400: whole it would be ~0.3 — the first view keeps >= READABLE and the active part
        on the screen; «Вписать» (all) still shows all of it."""
        out = run(r"""
var b = { x1: 0, y1: 0, x2: 3000, y2: 1400 }, act = { x1: 2000, y1: 600, x2: 2600, y2: 900 };
var v = fitView(b, 1440, 900, false, 0.3, act), all = fitView(b, 1440, 900, true, 0.3, null);
var wideAct = { x1: 300, y1: 0, x2: 2800, y2: 900 }, wv = fitView(b, 1440, 900, false, 0.3, wideAct);
console.log(JSON.stringify({ wl: wideAct.x1 * wv.k + wv.x, k: v.k, l: act.x1 * v.k + v.x, r: act.x2 * v.k + v.x, top: act.y1 * v.k + v.y, bot: act.y2 * v.k + v.y, all: all.k, R: READABLE }));
""")
        self.assertGreaterEqual(out["k"], out["R"])
        self.assertGreaterEqual(out["R"], 0.6)
        self.assertTrue(0 <= out["l"] < out["r"] <= 1440 and 0 <= out["top"] < out["bot"] <= 900, out)
        self.assertLess(out["all"], 0.5)
        self.assertAlmostEqual(out["wl"], 28, delta=1)                  # an active part wider than the canvas: from its start

    def test_lv6_label_without_a_spot_is_hidden(self):
        out = run(r"""
function lab() { return { hidden: false, offsetWidth: 60, offsetHeight: 16, classList: classes() }; }
var a = { x: 0, y: 0 }, b = { x: 400, y: 0 }, card = [{ x1: -10, y1: -40, x2: 410, y2: 40 }];
var l1 = lab(); labelSpot(l1, a, b, card, [], false);
var l2 = lab(); labelSpot(l2, a, b, card, [], true);
var l3 = lab(); labelSpot(l3, a, b, [], [], false);
console.log(JSON.stringify([l1.classList.contains('is-nospot'), l2.classList.contains('is-nospot'), l3.classList.contains('is-nospot')]));
""")
        self.assertEqual(out, [True, False, False])

    def test_lv6_narrow_gap_three_lines(self):
        """Review 14.11: a gap of 88 between two cards — the label one line (150) and two lines (95) do not fit, three
        (70: «4 из 5» / «на связи» / «781 кбит/с») do: it stands there, not hidden."""
        out = run(r"""
function lab3() { var c = classes(); return { hidden: false, classList: c,
  get offsetWidth() { return c.contains('is-3l') ? 70 : c.contains('is-2l') ? 95 : 150; },
  get offsetHeight() { return c.contains('is-3l') ? 46 : c.contains('is-2l') ? 32 : 18; } }; }
var a = { x: 8, y: 0 }, b = { x: 80, y: 200 }, cards = [{ x1: -200, y1: -300, x2: 0, y2: 500 }, { x1: 88, y1: -300, x2: 300, y2: 500 }];
var l = lab3(), c = labelSpot(l, a, b, cards, [], false);
console.log(JSON.stringify({ three: l.classList.contains('is-3l'), nospot: l.classList.contains('is-nospot'), x: c.x }));
""")
        self.assertEqual((out["three"], out["nospot"]), (True, False), out)
        self.assertTrue(41 <= out["x"] <= 47, out)

    def test_lv6_select_asks_for_the_layout(self):
        """A line selected by a tap (no hover): its label gets placed again — on top when it has no spot."""
        out = run(r"""
var n = 0;
function scheduleEdges() { n++; } function markSelection() {} function updateEdgeClasses() {} function updateEdgesLive() {}
function renderInspector() {} function structureChanged() {}
S.onlyActive = false;
select({ t: 'edge', id: 'route:all:pool' });
console.log(JSON.stringify(n));
""")
        self.assertGreaterEqual(out, 1)

    def test_lv13_kpi_domestic_exits_only(self):
        """No foreign exits, two keys of a domestic group (one works): «Выходы: только внутренние, работают 1 из 2»
        (yellow), not «работают 0 из 0 · внутренние: 1 из 2»."""
        out = run(r"""
function chip() { return { textContent: '', className: '' }; }
function fmtRate(v) { return String(v); }
S.dom = { kOn: chip(), kRate: chip(), kExit: chip() };
S.idx = { node: {}, dev: {}, user: {}, devList: [], exits: [], ruGroups: [{ data: { exits: [
  { id: 'e-ru00000001', enabled: true, state: 'alive' }, { id: 'e-ru00000002', enabled: true, state: 'dead' }] } }] };
S.base = { gateway: { enabled: true } };
S.live.ts = 1000; S.liveAt = Date.now();
renderKpis();
var r = { text: S.dom.kExit.textContent, cls: S.dom.kExit.className };
S.idx.ruGroups[0].data.exits[0].state = 'dead'; renderKpis(); r.dead = S.dom.kExit.className;
console.log(JSON.stringify(r));
""")
        self.assertEqual(out["text"], 'graph.kpi.exitsRuOnly{"n":1,"m":2}')
        self.assertEqual(out["cls"], "kg-chip kg-chip--warn")
        self.assertEqual(out["dead"], "kg-chip kg-chip--bad")

    def test_lv3_lv9_group_rows_by_level(self):
        out = run(r"""
var n = { data: { tiers: [{ id: 't1', name: 'IPv6', exits: ['e-0000000001'] }, { id: 't2', name: 'IPv4', exits: ['e-0000000002', 'e-0000000003'] }],
                  now_tiers: ['t2'] } };
var rows = groupRows(n).map(function (r) { return r.level ? 'L' + r.n + ':' + r.tier.id : r.id + '#' + r.n; });
console.log(JSON.stringify({ rows: rows, now1: tierNow(n, 't1'), now2: tierNow(n, 't2') }));
""")
        self.assertEqual(out["rows"], ["L1:t1", "e-0000000001#1", "L2:t2", "e-0000000002#2", "e-0000000003#3"])
        self.assertEqual((out["now1"], out["now2"]), (False, True))


if __name__ == "__main__":
    unittest.main()
