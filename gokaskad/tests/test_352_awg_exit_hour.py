"""Regression tests for AmneziaWG «Выходы · час» and Exit Detail RTT charts (fix-352-awg-hour):
1. AWG HTTP RTT probe cadence in collect.probe_plan uses base group period (floored by effective_period) so q38
   idle (180/300 s) and standby-tier (240 s) stretching measures RTT on each scheduled wakeup without 12x double
   multiplication (2,160..3,600 s) and without extra collector wakeups on idle/standby/lazy/quota/RU exits.
2. metrics.exit_hour maps 'standby' to alive (st=1) and 100%-failed probe minutes (n > 0 and ok == 0) to down (st=3),
   keeping idle unprobed minutes (n == 0, ok == 0) alive (st=1) and missing rows / 'unknown' at st=0.
3. ovb.js exitsHour + app.js OVB_CTX render continuous lines for active and standby AWG exits while preserving
   disabled/gw-off suppression and honest outage/collector-down gaps; pages/exits-groups.js rttPointsOf + charts.js
   render continuous 1d RTT lines across sparse AWG samples instead of bare invisible M-only subpaths.
"""

import unittest

from kaskad import state
from kaskad.gw import collect, exits, latency, metrics, policy as P, policy_ops
from tests import jsparts
from tests.fakes_gw import VLESS_A, awg_line, write_pool
from tests.gw.test_collect_s1 import S1World
from tests.gw.test_ru_target import HOME, RuWorld
from tests.panel.test_ovb_live import run as run_ovb_live
from tests.panel.test_panel_t1_api import ExitLineCase
from tests.test_panel_kit_s1 import HAS_NODE, read as read_static, run_node


class AwgHttpRttCadenceTest(S1World):
    def _setup_two_tiers(self):
        pool_lines = [VLESS_A, awg_line(1, endpoint="198.51.100.21:51820"), awg_line(2, endpoint="198.51.100.22:51820")]
        write_pool(pool_lines)
        st = state.load()
        pool = exits.pool(self.w.runner)
        pol = P.load(st, pool)
        vid = next(e["id"] for e in pool if exits.is_xray(e))
        awgs = [e["id"] for e in pool if e.get("kind") == "awg"]
        g = P.group(pol, "main")
        g["tiers"] = [P.default_tier("t1", [vid, awgs[0]]), P.default_tier("t2", [awgs[1]])]
        g["checks"]["pace"] = "smart"
        return st, pol, pool, vid, awgs[0], awgs[1]

    def test_active_idle_standby_eco_and_rare_awg_http_cadence(self):
        st, pol, pool, vid, awg1, awg2 = self._setup_two_tiers()
        collect.MEM.health = {vid: {"state": "ok"}, awg1: {"state": "ok"}, awg2: {"state": "ok"}}
        collect.MEM.start_mono = 1000.0
        collect._note_traffic({vid: (1000, 1000), awg1: (1000, 1000), awg2: (0, 0)}, 1000.0, pol)

        # 1) Active Tier-1 AWG with recent traffic -> 30 s HTTP RTT; without recent traffic -> 120 s.
        collect.MEM.busy_at[awg1] = 1000.0
        p0 = collect.probe_plan(st, pol, pool, 1010.0)
        self.assertEqual(p0["period"][awg1], 10)
        self.assertEqual(p0["http_period"][awg1], 30)
        self.assertIn(awg1, [x[0] for x in p0["http"]])

        # Tier-2 standby AWG (when Tier 1 has ok exit) -> p=240 s, http_period=240 s (NOT 12*240 = 2880 s!).
        self.assertEqual(p0["period"][awg2], 240)
        self.assertEqual(p0["http_period"][awg2], 240)
        self.assertIn(awg2, [x[0] for x in p0["http"]])

        # Mark checks recorded at 1010.0: Tier-2 must NOT wake up between 1010 and 1249 (q38 standby economy intact),
        # and at 1250 (+240 s) its scheduled due wakeup MUST include HTTP 204 RTT.
        collect.MEM.awg_at[awg1] = collect.MEM.http_at[awg1] = 1010.0
        collect.MEM.awg_at[awg2] = collect.MEM.http_at[awg2] = 1010.0
        for t in (1040.0, 1130.0, 1200.0):
            pl = collect.probe_plan(st, pol, pool, t)
            self.assertNotIn(awg2, pl["only"])
            self.assertNotIn(awg2, [x[0] for x in pl["http"]])
        p_t2_due = collect.probe_plan(st, pol, pool, 1250.0)
        self.assertIn(awg2, p_t2_due["only"])
        self.assertEqual(p_t2_due["http_period"][awg2], 240)
        self.assertIn(awg2, [x[0] for x in p_t2_due["http"]])

        # Active Tier-1 without traffic in last 60 s (still within 300 s group active window) -> 120 s HTTP period.
        p_no_tr = collect.probe_plan(st, pol, pool, 1080.0)
        self.assertEqual(p_no_tr["period"][awg1], 10)
        self.assertEqual(p_no_tr["http_period"][awg1], 120)
        self.assertNotIn(awg1, [x[0] for x in p_no_tr["http"]])
        p_120_due = collect.probe_plan(st, pol, pool, 1130.0)
        self.assertIn(awg1, [x[0] for x in p_120_due["http"]])

        # 2) Smart idle group (> 300 s zero traffic) -> Tier-1 p=180 s, http_period=180 s (NOT 12*180 = 2160 s!).
        collect.MEM.awg_at[awg1] = collect.MEM.http_at[awg1] = 1320.0
        self.assertNotIn(awg1, collect.probe_plan(st, pol, pool, 1400.0)["only"])
        p_smart_idle = collect.probe_plan(st, pol, pool, 1500.0)
        self.assertIn("main", p_smart_idle["idle_groups"])
        self.assertEqual(p_smart_idle["period"][awg1], 180)
        self.assertEqual(p_smart_idle["http_period"][awg1], 180)
        self.assertIn(awg1, [x[0] for x in p_smart_idle["http"]])

        # 3) Eco idle group -> p=300 s, http_period=300 s (NOT 12*300 = 3600 s!).
        g = P.group(pol, "main")
        g["checks"]["pace"] = "eco"
        collect.MEM.awg_at[awg1] = collect.MEM.http_at[awg1] = 1500.0
        self.assertNotIn(awg1, collect.probe_plan(st, pol, pool, 1700.0)["only"])
        p_eco_idle = collect.probe_plan(st, pol, pool, 1800.0)
        self.assertEqual(p_eco_idle["period"][awg1], 300)
        self.assertEqual(p_eco_idle["http_period"][awg1], 300)
        self.assertIn(awg1, [x[0] for x in p_eco_idle["http"]])

        # 4) Manual/flap 'standby' state in Tier 1 while another Tier-1 exit is 'ok' -> p=240 s, http_period=240 s.
        g["checks"]["pace"] = "smart"
        collect.MEM.health[awg1] = {"state": "standby"}
        collect.MEM.busy_at[vid] = 1995.0
        collect.MEM.group_busy_at["main"] = 1995.0
        collect.MEM.awg_at[awg1] = collect.MEM.http_at[awg1] = 1760.0
        p_stby = collect.probe_plan(st, pol, pool, 2000.0)
        self.assertEqual(p_stby["period"][awg1], 240)
        self.assertEqual(p_stby["http_period"][awg1], 240)
        self.assertIn(awg1, [x[0] for x in p_stby["http"]])

        # 5) Normal (30 s) + standby (240 s) -> hp=360 s, http_period=480 s (2 * 240 s), latency http_ttl=540 s.
        g["checks"]["freq"] = {"mode": "normal", "every_s": None}
        collect.MEM.awg_at[awg2] = collect.MEM.http_at[awg2] = 2000.0
        p_norm_skip = collect.probe_plan(st, pol, pool, 2240.0)
        self.assertIn(awg2, p_norm_skip["only"])
        self.assertEqual(p_norm_skip["http_period"][awg2], 480)
        self.assertNotIn(awg2, [x[0] for x in p_norm_skip["http"]])
        collect.MEM.awg_at[awg2] = 2240.0
        p_norm_due = collect.probe_plan(st, pol, pool, 2480.0)
        self.assertIn(awg2, [x[0] for x in p_norm_due["http"]])

        rec = {"latency": {"udp": True}}
        e2 = next(e for e in pool if e["id"] == awg2)
        s = latency.Sampler()
        rec["latency"].update(http_ms=52, http_ts=2000, http_samples=[52], http_ttl=480 + latency.PERIOD)
        self.assertEqual(latency.metrics(rec, 2470, e2)["http_rank_ms"], 52)
        del s

        # 6) Rare (120 s) + eco (300 s) preserves rare 1440 s economy (5 * 300 = 1500 s) & rtt_keep_s.
        g["checks"]["freq"] = {"mode": "rare", "every_s": None}
        g["checks"]["pace"] = "eco"
        collect.MEM.busy_at.clear()
        collect.MEM.group_busy_at["main"] = 1000.0
        collect.MEM.awg_at[awg1] = collect.MEM.http_at[awg1] = 2000.0
        collect.MEM.health[awg1] = {"state": "ok"}
        p_rare = collect.probe_plan(st, pol, pool, 2300.0)
        self.assertEqual(p_rare["period"][awg1], 300)
        self.assertEqual(p_rare["http_period"][awg1], 1500)
        self.assertNotIn(awg1, [x[0] for x in p_rare["http"]])
        self.assertEqual(policy_ops.rtt_keep_s(g), 1560)
        self.assertEqual(policy_ops.rtt_keep_s({"checks": {"freq": {"mode": "custom", "every_s": 100},
                                                           "pace": "smart"}}), 1320)

    def test_lazy_and_quota_off_exits_get_no_extra_wakeups(self):
        st = state.load()
        pool = exits.pool(self.w.runner)
        pol = P.load(st, pool)
        g = P.group(pol, "main")
        g["checks"]["freq"] = {"mode": "lazy", "every_s": None}
        collect.MEM.health = {self.aid: {"state": "ok"}, self.vid: {"state": "ok"}}
        collect.MEM.start_mono = 1000.0
        collect._note_traffic({self.aid: (0, 0)}, 1000.0, pol)
        collect.MEM.awg_at[self.aid] = collect.MEM.http_at[self.aid] = 2000.0

        # Idle lazy group (> 600 s without traffic): not woken before LAZY_WAKE_S (300 s).
        for t in (2060.0, 2180.0, 2290.0):
            pl = collect.probe_plan(st, pol, pool, t)
            self.assertIn(self.aid, pl["idle"])
            self.assertNotIn(self.aid, pl["only"])
            self.assertEqual(pl["http"], [])
        # On the single 300 s lazy wakeup, HTTP 204 RTT piggybacks without extra rounds.
        pl_wake = collect.probe_plan(st, pol, pool, 2300.0)
        self.assertIn(self.aid, pl_wake["only"])
        self.assertEqual(pl_wake["http_period"][self.aid], 300)
        self.assertIn(self.aid, [x[0] for x in pl_wake["http"]])

        # Quota-removed exit: zero probes at all.
        collect.MEM.health[self.aid] = {"state": "off", "reasons": ["quota"], "quota": {"action": "remove"}}
        pl_off = collect.probe_plan(st, pol, pool, 3000.0)
        self.assertIn(self.aid, pl_off["off"])
        self.assertNotIn(self.aid, pl_off["only"])
        self.assertEqual(pl_off["http"], [])


class RuAwgConnRttUnaffectedTest(RuWorld):
    def test_russian_awg_uses_conn_rtt_without_http_204(self):
        self.world()
        st = state.load()
        pool = exits.pool(self.w.runner, roles=("abroad", "ru"))
        pol = P.load(st, pool)
        ru_awg = next(e["id"] for e in self.ru_rows if e.get("kind") == "awg")
        collect.MEM.health = {e["id"]: {"state": "ok"} for e in pool}
        pl = collect.probe_plan(st, pol, pool, 1000.0)
        self.assertIn(ru_awg, pl.get("conn") or set())
        self.assertNotIn(ru_awg, [x[0] for x in pl["http"]])


class ExitHourStateAndLossMappingTest(ExitLineCase):
    def test_standby_unprobed_ok_and_full_probe_failure_minutes(self):
        e1 = "e-0000000001"
        now = 1798114800
        t0 = (now // 60 - 59) * 60
        # Minute 10: standby with RTT, Minute 11: standby unprobed (n=0, ok=0),
        # Minute 12: ok unprobed (n=0, ok=0), Minute 13: ok with TCP-only probe (n=1, ok=1, rtt=None),
        # Minute 14: all probes failed before state flipped to off (n=6, ok=0, loss=1.0, state='ok'),
        # Minute 15: state='unknown', Minute 16: state='degraded', Minute 17: state='off'.
        self.minute(t0 + 10 * 60, {e1: {"rtt_med": 99.0, "loss": 0.0, "ok": 1, "n": 1, "state": "standby"}})
        self.minute(t0 + 11 * 60, {e1: {"rtt_med": None, "loss": None, "ok": 0, "n": 0, "state": "standby"}})
        self.minute(t0 + 12 * 60, {e1: {"rtt_med": None, "loss": None, "ok": 0, "n": 0, "state": "ok"}})
        self.minute(t0 + 13 * 60, {e1: {"rtt_med": None, "loss": 0.0, "ok": 1, "n": 1, "state": "ok"}})
        self.minute(t0 + 14 * 60, {e1: {"rtt_med": None, "loss": 1.0, "ok": 0, "n": 6, "state": "ok"}})
        self.minute(t0 + 15 * 60, {e1: {"rtt_med": None, "loss": None, "ok": 0, "n": 0, "state": "unknown"}})
        self.minute(t0 + 16 * 60, {e1: {"rtt_med": 140.0, "loss": 0.2, "ok": 4, "n": 5, "state": "degraded"}})
        self.minute(t0 + 17 * 60, {e1: {"rtt_med": None, "loss": 1.0, "ok": 0, "n": 4, "state": "off"}})

        st_arr = metrics.exit_hour(now)["exits"][e1]["st"]
        self.assertEqual(st_arr[9], 0)    # no row
        self.assertEqual(st_arr[10], 1)   # standby measured -> alive
        self.assertEqual(st_arr[11], 1)   # standby unprobed -> alive (not missing row!)
        self.assertEqual(st_arr[12], 1)   # ok unprobed (n=0, ok=0) -> alive
        self.assertEqual(st_arr[13], 1)   # ok TCP-only probe -> alive
        self.assertEqual(st_arr[14], 3)   # n=6, ok=0 -> 100% probe loss -> down (breaks line honestly)
        self.assertEqual(st_arr[15], 0)   # unknown -> 0
        self.assertEqual(st_arr[16], 2)   # degraded -> 2
        self.assertEqual(st_arr[17], 3)   # off -> 3


@unittest.skipUnless(HAS_NODE, "no node")
class PanelAwgChartsContinuityTest(unittest.TestCase):
    def test_ovb_exits_hour_renders_continuous_lines_for_active_and_standby_awg(self):
        out = run_ovb_live(r"""
const driftSt = Array.from({ length: 60 }, (_x, i) => ([5, 14, 23, 31, 40, 48, 56, 59].includes(i) ? 0 : 1));
const awg4m = Array.from({ length: 60 }, (_x, i) => (i % 4 === 1 ? 99 + (i % 3) : null));
API_DATA.hour = {
  charts: true, step: 60, n: 60,
  exits: {
    "e-act": { rtt: awg4m, st: driftSt, loss: Array(60).fill(0) },
    "e-stby": { rtt: awg4m, st: driftSt, loss: Array(60).fill(0) },
    "e-dis": { rtt: awg4m, st: driftSt, loss: Array(60).fill(0) }
  }
};
R.exits.data.rows = [
  exitRow("e-act", "AVPS_NL_AWG 3.1", { hasPolicy: true, pstate: "ok" }),
  exitRow("e-stby", "AEZA_SWE_AWG 3.1", { hasPolicy: true, pstate: "standby" }),
  exitRow("e-dis", "OFF_AWG 3.1", { enabled: false })
];
const box = await summary();
const rows = box.querySelector('section[aria-label="ovb.xnT"]').querySelectorAll("button.kb-xn__r");
const info = rows.map((r) => {
  const d = r.querySelector("path.gx-spark__l").getAttribute("d");
  return {
    text: r.textContent,
    mCount: (d.match(/M/g) || []).length,
    hasCurve: d.includes("C"),
    hasDot: d.includes("h.01"),
    d
  };
});
console.log(JSON.stringify({ info }));
""")
        act, stby, dis = out["info"]
        # Working AWG exit: single continuous cubic curve, zero isolated dots, shows live RTT
        self.assertEqual((act["mCount"], act["hasCurve"], act["hasDot"]), (1, True, False), act)
        self.assertIn("ovb.ms", act["text"])
        # Policy/manual standby AWG exit ('в запасе'): keeps grey badge AND still shows continuous line + RTT
        self.assertEqual((stby["mCount"], stby["hasCurve"], stby["hasDot"]), (1, True, False), stby)
        self.assertIn("ex.pst.standby", stby["text"])
        self.assertIn("ovb.ms", stby["text"])
        # Disabled exit ('выключен для шлюза'): suppressed (M0 0 and '—')
        self.assertEqual((dis["d"], dis["hasCurve"]), ("M0 0", False), dis)
        self.assertTrue(dis["text"].endswith("—"), dis)

    def test_exit_detail_drawer_rtt_chart_joins_sparse_awg_and_breaks_on_outage(self):
        eg_fn = jsparts.function(read_static("pages/exits-groups.js"), "rttPointsOf")
        out = run_node("const window = globalThis;\n" + read_static("spark.js") + read_static("charts.js")
                       + "\n" + eg_fn + r"""
const C = window.KaskadCharts;
// 60 minutes of 1d m1 points (step=60): AWG HTTP RTT measured every 4 min, skipped _minute row at m=14 & m=31
const pts = [];
const states = [];
for (let m = 0; m < 60; m++) {
  if (m === 14 || m === 31) continue; // collector _minute drift skip
  const ts = 1000 * 60 + m * 60;
  const rtt = m % 4 === 2 ? 140 + (m % 5) : null;
  pts.push([ts, rtt, rtt, 0, null, 1000, 1000, 1, null]);
  const prev = states[states.length - 1];
  if (prev && prev[1] === ts) prev[1] = ts + 60;
  else states.push([ts, ts + 60, "ok"]);
}
const rawPath = C.path(pts, 1, C.scale(pts, 1));
const joined = rttPointsOf(pts, 1, 3, 60, states);
const scJoined = C.scale(joined, 1);
const scOrig = C.scale(pts, 1);
const joinedPath = C.path(joined, 1, scJoined);

// Outage case: minute 24..26 is 'off' -> must break into 2 segments
const statesOff = states.map((s) => s.slice());
const cut = 1000 * 60 + 24 * 60;
const states2 = [];
statesOff.forEach(([a, b, st]) => {
  if (b <= cut || a >= cut + 180) states2.push([a, b, st]);
  else {
    if (a < cut) states2.push([a, cut, st]);
    states2.push([Math.max(a, cut), Math.min(b, cut + 180), "off"]);
    if (b > cut + 180) states2.push([cut + 180, b, st]);
  }
});
const joinedOff = rttPointsOf(pts, 1, 3, 60, states2);
const offPath = C.path(joinedOff, 1, C.scale(joinedOff, 1));

// 100% probe-loss bucket (m1 loss=1.0, rtt_med=null) while policy state is still 'ok' -> must break into 2 segments
const ptsLoss = pts.map((p) => (p[0] === 1000 * 60 + 25 * 60 ? [p[0], null, null, 1.0, null, 1000, 1000, 1, null] : p.slice()));
const joinedLoss = rttPointsOf(ptsLoss, 1, 3, 60, states);
const lossPath = C.path(joinedLoss, 1, C.scale(joinedLoss, 1));

// Partial loss bucket (m1 loss=0.5, rtt_med=null, state='ok') -> remains 1 continuous segment
const ptsHalfLoss = pts.map((p) => (p[0] === 1000 * 60 + 25 * 60 ? [p[0], null, null, 0.5, null, 1000, 1000, 1, null] : p.slice()));
const joinedHalf = rttPointsOf(ptsHalfLoss, 1, 3, 60, states);
const halfPath = C.path(joinedHalf, 1, C.scale(joinedHalf, 1));

// Collector-down case: 3 consecutive missing minutes (m=20,21,22 absent from pts & states) -> must break into 2 segments
const ptsGap = pts.filter((p) => p[0] < 1000 * 60 + 20 * 60 || p[0] >= 1000 * 60 + 23 * 60);
const statesGap = [];
ptsGap.forEach((p) => {
  const prev = statesGap[statesGap.length - 1];
  if (prev && prev[1] === p[0]) prev[1] = p[0] + 60;
  else statesGap.push([p[0], p[0] + 60, "ok"]);
});
const joinedGap = rttPointsOf(ptsGap, 1, 3, 60, statesGap);
const gapPath = C.path(joinedGap, 1, C.scale(joinedGap, 1));

// Single point case -> visible h.01 dot
const onePt = [[0, null], [60, 99], [120, null]];
const onePath = C.path(onePt, 1, C.scale(onePt, 1));

console.log(JSON.stringify({
  rawHasL: rawPath.includes("L"),
  joinedM: (joinedPath.match(/M/g) || []).length,
  joinedHasL: joinedPath.includes("L"),
  axisAligned: scJoined.ts0 === scOrig.ts0 && scJoined.ts1 === scOrig.ts1,
  offM: (offPath.match(/M/g) || []).length,
  lossM: (lossPath.match(/M/g) || []).length,
  halfM: (halfPath.match(/M/g) || []).length,
  gapM: (gapPath.match(/M/g) || []).length,
  onePath
}));
""")
        self.assertFalse(out["rawHasL"])                   # before fix: zero L segments (invisible chart!)
        self.assertEqual(out["joinedM"], 1)                # after fix: 1 continuous M..L.. path
        self.assertTrue(out["joinedHasL"])
        self.assertTrue(out["axisAligned"])                # ts0..ts1 stays aligned with sibling charts
        self.assertEqual(out["offM"], 2)                   # 'off' outage breaks into 2 segments
        self.assertEqual(out["lossM"], 2)                  # m1 100% loss (1.0) breaks into 2 segments even while state=='ok'
        self.assertEqual(out["halfM"], 1)                  # partial loss (< 1.0) stays continuous
        self.assertEqual(out["gapM"], 2)                   # >= 3 missing minutes breaks into 2 segments
        self.assertIn("h.01", out["onePath"])              # isolated single point is visible


if __name__ == "__main__":
    unittest.main()
