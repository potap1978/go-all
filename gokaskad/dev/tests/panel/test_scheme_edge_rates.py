"""«Схема» (graph.js): a line after the rules and the card of its target show the traffic that really goes through it
(user report on 3.3.7.22; FIND-scheme 14.11 LV1).

A device has one counter (what it sent and got), but up to two paths after the rules: «остальное» by its route (an exit,
a group, «Напрямую», «Блок») and the Russian sites — through an internal group or straight from the node. Before, every
line carried the whole rate of its devices («8 устройств · 12,3 Мбит/с» at the pool and at the group alike). Now
(flowModel): the exits' own counters (live.json -> metrics.cur) are shared among the devices whose paths lead there —
first those without another path, the rest by their rates, never more than a device sends; «Напрямую» is what the devices
with a path there sent minus what went through their exits; «Блок» carries nothing; an exit at work without a counter —
no number on its devices' lines (nothing is made up). The real functions of graph.js run in node (tests/jsparts.py); a
function the code does not have is skipped, so the same test runs against the code before the fix and fails there."""

import json
import os
import shutil
import subprocess
import tempfile
import unittest

from tests import jsparts

STATIC = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
                      "lib", "kaskad", "panel", "static")

FUNCS = ("mergePatch", "mergeLive", "bytePair", "exitRates", "exitRate", "liveFresh", "devRate", "sumRates", "devOnline",
         "dupExit", "ruNowOf", "flowSinks", "ruSink", "exitFlow", "ruRowOf", "flowModel", "edgeRate", "liveExitSt",
         "exitsNoData", "exitSt", "edgeLive", "fmtRate", "onNow", "edgeShort", "updateEdgesLive", "labPut")
VARS = ("LIVE_STALE", "XRATE_STALE")

GID = "g-aaaaaa"
RU_KEY = "e-ru00000001"
POOL_KEY = "e-ab00000001"
POOL_KEY2 = "e-ab00000002"
MB = 1000 * 1000 / 8.0                   # bytes of 1 Mbit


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
var nf0 = new Intl.NumberFormat('en-US', { maximumFractionDigits: 0 });
var nf1 = new Intl.NumberFormat('en-US', { maximumFractionDigits: 1, minimumFractionDigits: 1 });
function t(key, a) { return a && a.v != null ? key + '=' + a.v : a && a.n != null ? key + '=' + a.n + (a.m != null ? '/' + a.m : '') : key; }
function tn(key, n) { return key + '=' + n; }
function kindTitle(k) { return k; }
function scheduleEdges() {}
function cls() { return { toggle: function () {}, contains: function () { return false; } }; }
function line() { return { setAttribute: function () {}, removeAttribute: function () {} }; }
var S = { live: { devices: {}, exits: {}, inbounds: {}, groups: {}, ts: null }, rates: {}, prev: {}, liveAt: 0,
          V: { k: 1 }, hover: null, sel: null, onlyActive: false, trace: null, base: { gateway: { enabled: true } },
          idx: { node: {}, dev: {}, ruGroups: [] }, view: { edges: [] }, edgeEl: {}, labelEl: {} };
""" + "\n".join(parts) + r"""
// the scheme: «Пул» = pool keys, the internal group = Russian keys (as /api/scheme gives them), one line per link
function world(edges, ruKeys, poolKeys) {
  S.idx.node = { pool: { data: { exits: poolKeys || ['""" + POOL_KEY + r"""'] } }, direct: { data: {} }, block: { data: {} } };
  (poolKeys || ['""" + POOL_KEY + r"""']).forEach(function (id) { S.idx.node['exit:' + id] = { data: { id: id, state: 'alive', enabled: true } }; });
  var rug = { data: { group: '""" + GID + r"""', now: { step: 'exit' }, exits: (ruKeys || ['""" + RU_KEY + r"""']).map(function (id) {
    return { id: id, enabled: true, missing: false, state: 'alive', tier: 't1' }; }) } };
  S.idx.node['rug:""" + GID + r"""'] = rug; S.idx.ruGroups = [rug];
  S.view = { edges: edges };
  S.edgeEl = {}; S.labelEl = {};
  edges.forEach(function (e) {
    S.edgeEl[e.k] = { g: { classList: cls() }, base: line() };
    S.labelEl[e.k] = { hidden: true, textContent: '', className: 'kg-elab', classList: cls() };
  });
}
function edge(k, type, devs, extra) { var e = { k: k, type: type, devs: devs, state: '' }; for (var x in extra || {}) e[x] = extra[x]; return e; }
// two snapshots of live.json 10 s apart: device bytes and exit counters (metrics.cur of one minute)
function feed(devs, keys, opts) {
  opts = opts || {};
  var t0 = 1791190000, m0 = opts.minute == null ? t0 - 40 : opts.minute;
  var d0 = {}, d1 = {}, c0 = {}, c1 = {};
  Object.keys(devs).forEach(function (id) {
    d0[id] = { online: true, inbound: 'wg', rx: 0, tx: 0 };
    d1[id] = { online: true, inbound: 'wg', rx: 0, tx: Math.round(devs[id] * 10 * """ + repr(MB) + r""") };
  });
  Object.keys(keys).forEach(function (id) { c0[id] = [0, 0]; c1[id] = [0, Math.round(keys[id] * 10 * """ + repr(MB) + r""")]; });
  var full = { full: true, ts: t0, devices: d0, groups: opts.groups || {} };
  if (!opts.noMetrics) full.metrics = { ts: m0, at: opts.at0 == null ? t0 : opts.at0, cur: c0 };
  mergeLive(full, true);
  var p = { ts: t0 + 10, devices: d1 };
  if (!opts.noMetrics) p.metrics = { ts: m0, at: opts.at == null ? t0 + 10 : opts.at, cur: c1 };
  mergeLive(p, false);
}
function labels() { updateEdgesLive(); var o = {}; Object.keys(S.labelEl).forEach(function (k) { o[k] = S.labelEl[k].hidden ? null : S.labelEl[k].textContent; }); return o; }
"""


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


ROUTE = "route:ru_direct:pool"
RULINK = "rulink:" + GID


def rate_of(label):
    """«graph.devices=2 · graph.unit.mbit=9.0» -> 9.0 (Mbit/s); None — no rate in the label."""
    if not label:
        return None
    for part in label.replace("\u00a0", " ").split(" · "):
        if part.startswith("graph.unit.mbit="):
            return float(part.split("=", 1)[1].replace(",", ""))
        if part.startswith("graph.unit.kbit="):
            return float(part.split("=", 1)[1].replace(",", "")) / 1000.0
    return None


@unittest.skipUnless(shutil.which("node"), "нет node: функции graph.js не запустить")
class EdgeRateTest(unittest.TestCase):
    def labels(self, edges, devs, keys, opts=None, ru_keys=None, pool_keys=None):
        return run("world(%s, %s, %s); feed(%s, %s, %s); console.log(JSON.stringify(labels()));" % (
            edges, json.dumps(ru_keys), json.dumps(pool_keys), json.dumps(devs), json.dumps(keys),
            json.dumps(opts or {})))

    SAME = ("[edge('%s', 'route', ['dA', 'dB'], {t: 'pool', profile: 'ru_direct', via: 'pool'}), "
            "edge('%s', 'ru', ['dA', 'dB'], {group: '%s'})]" % (ROUTE, RULINK, GID))

    def test_same_devices_two_groups_own_rates(self):
        """The report: the same 2 devices at the pool and at the internal group — the counts are the same (both lines
        carry them), the rates are each group's own: 12 Mbit/s of the devices = 3 through the group's key + 9 through
        the pool's. Before the fix both labels said 12."""
        out = self.labels(self.SAME, {"dA": 10, "dB": 2}, {RU_KEY: 3, POOL_KEY: 9})
        self.assertNotEqual(out[ROUTE], out[RULINK], out)
        self.assertIn("graph.devices=2", out[ROUTE])
        self.assertIn("graph.devices=2", out[RULINK])
        self.assertAlmostEqual(rate_of(out[RULINK]), 3.0, places=1)
        self.assertAlmostEqual(rate_of(out[ROUTE]), 9.0, places=1)

    def test_different_devices_per_group(self):
        """dA: Russian sites through the group, the rest to the pool; dB: «Всё через выход» to the pool (no group). The
        pool's key is shared: dB has no other path — all of its 4 first, dA the remaining 6; the group's line — its key."""
        edges = ("[edge('%s', 'route', ['dA'], {t: 'pool', profile: 'ru_direct', via: 'pool'}), "
                 "edge('route:all_exit:pool', 'route', ['dB'], {t: 'pool', profile: 'all_exit', via: 'pool'}), "
                 "edge('%s', 'ru', ['dA'], {group: '%s'})]" % (ROUTE, RULINK, GID))
        out = self.labels(edges, {"dA": 8, "dB": 4}, {RU_KEY: 2, POOL_KEY: 10})
        self.assertAlmostEqual(rate_of(out[RULINK]), 2.0, places=1)
        self.assertAlmostEqual(rate_of(out[ROUTE]), 6.0, places=1)
        self.assertAlmostEqual(rate_of(out["route:all_exit:pool"]), 4.0, places=1)
        out = self.labels(edges, {"dA": 8, "dB": 4}, {RU_KEY: 2})               # the pool's key without a counter
        self.assertAlmostEqual(rate_of(out[RULINK]), 2.0, places=1)
        self.assertIsNone(rate_of(out[ROUTE]))
        self.assertIsNone(rate_of(out["route:all_exit:pool"]))

    def test_no_counters_no_invented_rate(self):
        """No metrics in live.json (no history base, the collector's first minute): every line after the rules shows
        only its devices — not the whole rate of the devices (LV1)."""
        out = self.labels(self.SAME, {"dA": 10, "dB": 2}, {}, {"noMetrics": True})
        self.assertEqual(out[RULINK], "graph.devices=2")
        self.assertEqual(out[ROUTE], "graph.devices=2")
        out = self.labels(self.SAME, {"dA": 10, "dB": 2}, {POOL_KEY: 9})       # counters of the pool's key only
        self.assertEqual(out[RULINK], "graph.devices=2")
        self.assertAlmostEqual(rate_of(out[ROUTE]), 9.0, places=1)

    def test_group_key_carries_nothing(self):
        """The group's key carries nothing (nobody opens a Russian site): no rate at the group; the pool its own."""
        out = self.labels(self.SAME, {"dA": 10, "dB": 2}, {RU_KEY: 0, POOL_KEY: 12})
        self.assertEqual(out[RULINK], "graph.devices=2")
        self.assertAlmostEqual(rate_of(out[ROUTE]), 12.0, places=1)

    def test_group_on_its_last_step_direct(self):
        """The internal group stands on «напрямую» (live.groups last_step direct): its Russian part goes from the node —
        the line «группа -> Напрямую» carries the devices' rate without what went through the pool."""
        edges = self.SAME[:-1] + ", edge('rudirect:%s', 'rudirect', ['dA', 'dB'], {})]" % GID
        out = self.labels(edges, {"dA": 10, "dB": 2}, {POOL_KEY: 9},
                          {"groups": {GID: {"last_step": "direct", "since": 1791189000}}})
        self.assertAlmostEqual(rate_of(out[ROUTE]), 9.0, places=1)
        self.assertAlmostEqual(rate_of(out["rudirect:" + GID]), 3.0, places=1)

    def test_key_counter_above_the_devices_is_capped(self):
        """A speed test of a key (probe bytes on its counter): a line is never above what its devices send."""
        out = self.labels(self.SAME, {"dA": 1, "dB": 1}, {RU_KEY: 50, POOL_KEY: 0})
        self.assertAlmostEqual(rate_of(out[RULINK]), 2.0, places=1)
        self.assertEqual(out[ROUTE], "graph.devices=2")                     # 0 — no rate in the label
        out = self.labels(self.SAME, {"dA": 1, "dB": 1}, {RU_KEY: 50, POOL_KEY: 50})
        self.assertAlmostEqual(rate_of(out[RULINK]) + rate_of(out[ROUTE]), 2.0, places=1)

    def test_two_keys_of_the_group_add_up(self):
        out = self.labels(self.SAME, {"dA": 10, "dB": 2}, {RU_KEY: 1, "e-ru00000002": 2, POOL_KEY: 9},
                          ru_keys=[RU_KEY, "e-ru00000002"])
        self.assertAlmostEqual(rate_of(out[RULINK]), 3.0, places=1)
        self.assertAlmostEqual(rate_of(out[ROUTE]), 9.0, places=1)

    def test_old_counters_are_not_a_rate(self):
        """The exits' counters read more than 30 s before the snapshot (the collector no longer updates them): the
        rate of the lines is unknown, not the last one and not the devices' whole rate."""
        t0 = 1791190000
        fresh = self.labels(self.SAME, {"dA": 10, "dB": 2}, {RU_KEY: 3, POOL_KEY: 9},
                            {"minute": t0 - 60, "at0": t0 - 30, "at": t0 - 20})
        self.assertAlmostEqual(rate_of(fresh[RULINK]), 3.0, places=1)          # read 30 s before the snapshot: current
        old = self.labels(self.SAME, {"dA": 10, "dB": 2}, {RU_KEY: 3, POOL_KEY: 9},
                          {"minute": t0 - 60, "at0": t0 - 45, "at": t0 - 35})
        self.assertEqual(old[RULINK], "graph.devices=2")
        self.assertEqual(old[ROUTE], "graph.devices=2")

    def test_pinned_exits_each_its_own(self):
        """LV1: two keys of the pool, a device pinned to each — each member line shows its key, not the device's whole
        rate; the pool's line — the sum of the keys."""
        edges = ("[edge('route:all_exit:pool', 'route', ['dA', 'dB'], {t: 'pool'}), "
                 "edge('member:%s', 'member', ['dA'], {exit: '%s', t: 'exit:%s'}), "
                 "edge('member:%s', 'member', ['dB'], {exit: '%s', t: 'exit:%s'})]"
                 % (POOL_KEY, POOL_KEY, POOL_KEY, POOL_KEY2, POOL_KEY2, POOL_KEY2))
        out = self.labels(edges, {"dA": 4, "dB": 5}, {POOL_KEY: 3, POOL_KEY2: 5}, pool_keys=[POOL_KEY, POOL_KEY2])
        self.assertAlmostEqual(rate_of(out["member:" + POOL_KEY]), 3.0, places=1)
        self.assertAlmostEqual(rate_of(out["member:" + POOL_KEY2]), 5.0, places=1)
        self.assertAlmostEqual(rate_of(out["route:all_exit:pool"]), 8.0, places=1)

    def test_n1_pinned_device_not_above_its_exit(self):
        """N1 (review 14.11): dB is pinned to X1 (a member line), dA is not (the pool: X1 and X2); both have «Россия
        напрямую», so neither is «sole». X1 carried 1 Mbit/s, X2 — 9. dB's line shows what X1 carried, not a third of
        the pool's 10 (before the fix: 3.3 on a line whose exit carried 1); dA gets the rest of the pool."""
        edges = ("[edge('route:ru_direct:pool', 'route', ['dA', 'dB'], {t: 'pool', profile: 'ru_direct', via: 'pool'}), "
                 "edge('member:%s', 'member', ['dB'], {exit: '%s', t: 'exit:%s'}), "
                 "edge('cat:ru_direct:ru', 'rule', ['dA', 'dB'], {t: 'direct', cat: 'ru'})]" % ((POOL_KEY,) * 3))
        out = self.labels(edges, {"dA": 20, "dB": 10}, {POOL_KEY: 1, POOL_KEY2: 9}, pool_keys=[POOL_KEY, POOL_KEY2])
        self.assertAlmostEqual(rate_of(out["member:" + POOL_KEY]), 1.0, places=1)
        self.assertAlmostEqual(rate_of(out["route:ru_direct:pool"]), 10.0, places=1)
        self.assertAlmostEqual(rate_of(out["cat:ru_direct:ru"]), 20.0, places=1)

    def test_n1_pinned_sole_devices_share_their_exit(self):
        """Two devices pinned to X1 with no other path and X1 carried less than they sent: they share X1, the pool's
        other key goes to the unpinned device only."""
        edges = ("[edge('route:all:pool', 'route', ['dA', 'dB', 'dC'], {t: 'pool'}), "
                 "edge('member:%s', 'member', ['dB', 'dC'], {exit: '%s', t: 'exit:%s'})]" % ((POOL_KEY,) * 3))
        out = self.labels(edges, {"dA": 6, "dB": 3, "dC": 1}, {POOL_KEY: 2, POOL_KEY2: 6}, pool_keys=[POOL_KEY, POOL_KEY2])
        self.assertAlmostEqual(rate_of(out["member:" + POOL_KEY]), 2.0, places=1)
        self.assertAlmostEqual(rate_of(out["route:all:pool"]), 8.0, places=1)

    def test_n2_online_without_a_rate_is_not_zero(self):
        """N2: a device is online, its rate is not known yet (one snapshot): «Напрямую» and its line say nothing, not
        «0 кбит/с». A second device on «Напрямую» with a known rate — its rate (the known part, as everywhere)."""
        script = r"""
world([edge('route:all:direct', 'route', DEVS, {t: 'direct'})]);
var full = { full: true, ts: 1791190000, devices: { dA: { online: true, inbound: 'wg', rx: 5, tx: 5 }, dB: { online: true, inbound: 'wg', rx: 0, tx: 0 } },
             metrics: { ts: 1791189960, at: 1791190000, cur: {} } };
mergeLive(full, true);
mergeLive({ ts: 1791190010, devices: { dB: { rx: 0, tx: 2500000 } } }, false);
S.rates.dA = null;                                     // dA: the counter went back — rate unknown (F7)
var fm = flowModel();
console.log(JSON.stringify({ direct: fm.direct, edge: edgeRate(S.view.edges[0], fm) }));
"""
        out = run(script.replace("DEVS", "['dA']"))
        self.assertIsNone(out["direct"], out)
        self.assertIsNone(out["edge"], out)
        out = run(script.replace("DEVS", "['dA', 'dB']"))
        self.assertAlmostEqual(out["direct"], 2e6, delta=1)
        self.assertAlmostEqual(out["edge"], 2e6, delta=1)

    def test_n3_switched_off_exit_carries_nothing(self):
        """N3: X2 of the pool is switched off (enabled: false; its last state «alive», no counter): nothing goes
        through it — the pool's line is X1's counter, not «unknown» for every device of the pool."""
        edges = ("[edge('route:all:pool', 'route', ['dA'], {t: 'pool'}), "
                 "edge('route:all:direct', 'route', ['dB'], {t: 'direct'})]")
        out = run("world(%s, null, %s); S.idx.node['exit:%s'].data.enabled = false; feed({dA: 4, dB: 2}, {'%s': 4}); "
                  "var fm = flowModel(); console.log(JSON.stringify({ pool: edgeRate(S.view.edges[0], fm), direct: fm.direct }));"
                  % (edges, json.dumps([POOL_KEY, POOL_KEY2]), POOL_KEY2, POOL_KEY))
        self.assertAlmostEqual(out["pool"], 4e6, delta=1)
        self.assertAlmostEqual(out["direct"], 2e6, delta=1)
        out = run("world(%s, %s); S.idx.ruGroups[0].data.exits[1].enabled = false; feed({dA: 4}, {'%s': 1}); "
                  "console.log(JSON.stringify({ ru: edgeRate(S.view.edges[0], flowModel()) }));"
                  % ("[edge('%s', 'ru', ['dA'], {group: '%s'})]" % (RULINK, GID), json.dumps([RU_KEY, "e-ru00000002"]), RU_KEY))
        self.assertAlmostEqual(out["ru"], 1e6, delta=1)              # the group's switched-off key: 0, not unknown

    def test_block_and_filters_carry_nothing(self):
        """«Блок» (a route, the fall of a dead group) and the filters (ads, torrents -> «Блок»): no rate on the line."""
        edges = ("[edge('route:all_exit:block', 'route', ['dA'], {t: 'block'}), "
                 "edge('filter:ads', 'rule', ['dA', 'dB'], {t: 'block', cat: 'ads'}), "
                 "edge('route:all_exit:pool', 'route', ['dB'], {t: 'pool'})]")
        out = self.labels(edges, {"dA": 4, "dB": 5}, {POOL_KEY: 5})
        self.assertIsNone(rate_of(out["route:all_exit:block"]))
        self.assertEqual(out["filter:ads"], "graph.devices=2")
        self.assertAlmostEqual(rate_of(out["route:all_exit:pool"]), 5.0, places=1)


@unittest.skipUnless(shutil.which("node"), "нет node: функции graph.js не запустить")
class ExitRatesTest(unittest.TestCase):
    def test_rates_by_minute(self):
        """exitRates: the difference of two readings of one minute; a new minute keeps the rate till its next reading;
        an exit gone from cur — unknown; metrics gone — all unknown."""
        out = run(r"""
var r = {};
S.live.ts = 1000; S.liveAt = Date.now();
exitRates({ ts: 960, at: 1000, cur: { a: [0, 0], b: [10, 10] } }); r.first = S.xrates;
exitRates({ ts: 960, at: 1010, cur: { a: [0, 12500000], b: [10, 10] } }); r.second = S.xrates;
exitRates({ ts: 960, at: 1010, cur: { a: [0, 12500000], b: [10, 10] } }); r.same = S.xrates;
exitRates({ ts: 1020, at: 1025, cur: { a: [0, 100], c: [0, 0] } }); r.minute = S.xrates;
exitRates({ ts: 1020, at: 1030, cur: { a: [0, 6250100] } }); r.next = S.xrates;
exitRates({ ts: 1020, at: 1035, cur: { a: [0, 50] } }); r.reset = S.xrates;
exitRates({ ts: 1020 }); r.none = S.xrates;
console.log(JSON.stringify(r));
""")
        self.assertEqual(out["first"], {})
        self.assertEqual(out["second"], {"a": 10e6, "b": 0})
        self.assertEqual(out["same"], {"a": 10e6, "b": 0})
        self.assertEqual(out["minute"], {"a": 10e6})                   # new minute: the last rate of a; c not yet
        self.assertEqual(out["next"], {"a": 10e6})                     # 6.25 MB in 5 s
        self.assertEqual(out["reset"], {})                             # the counter went down: unknown, not negative
        self.assertEqual(out["none"], {})

    def test_reload_of_the_scheme_keeps_the_rates(self):
        """A reload of the scheme (setBase: GET /api/scheme -> live as a full snapshot, now with metrics) keeps the
        exits' rates, and the SSE patches after it (only what changed: no metrics.ts) still count them."""
        out = run(r"""
var r = {};
mergeLive({ full: true, ts: 1000, devices: {}, metrics: { ts: 960, at: 1000, cur: { a: [0, 0] } } }, true);
mergeLive({ ts: 1002, metrics: { at: 1002, cur: { a: [0, 2500000] } } }, false); r.sse = S.xrates.a;
mergeLive({ ts: 1003, seq: 1, devices: {}, exits: {}, inbounds: {}, groups: {}, metrics: { ts: 960, at: 1002, cur: { a: [0, 2500000] } } }, true);
r.reload = S.xrates.a;
mergeLive({ ts: 1004, metrics: { at: 1004, cur: { a: [0, 5000000] } } }, false); r.after = S.xrates.a; r.ts = S.live.metrics.ts;
console.log(JSON.stringify(r));
""")
        self.assertEqual(out, {"sse": 10e6, "reload": 10e6, "after": 10e6, "ts": 960})

    def test_direct_card_is_the_rest(self):
        """The card «Напрямую» (updateLive -> flowModel().direct): dC's route is «напрямую» (all of it), dA's Russian
        sites go straight (the rule «Сайты России» -> «Напрямую»): its rate without what went through the pool. An exit
        of dA's path without a counter — «Напрямую» unknown, not a guess."""
        script = r"""
world([edge('route:all_exit:direct', 'route', ['dC'], {t: 'direct'}),
       edge('route:ru_direct:pool', 'route', ['dA'], {t: 'pool'}),
       edge('cat:ru_direct:ru', 'rule', ['dA'], {t: 'direct', cat: 'ru'})]);
feed({ dA: 8, dC: 3 }, KEYS);
console.log(JSON.stringify({ direct: flowModel().direct }));
"""
        out = run(script.replace("KEYS", json.dumps({POOL_KEY: 5})))
        self.assertAlmostEqual(out["direct"], 6e6, delta=1)            # dC 3 + dA (8 - 5)
        out = run(script.replace("KEYS", "{}"))
        self.assertIsNone(out["direct"])


if __name__ == "__main__":
    unittest.main()
