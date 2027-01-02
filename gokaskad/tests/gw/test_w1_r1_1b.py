"""Wave 1 Round 1 Stream 1B unit tests:
- q38: per-group checks.pace (smart/fast/eco), Option A adaptive idle (180s/300s + instant traffic snap-back),
  Option B standby tier cadence (240s when Tier 1 ok), cadence-aware exits.merge / UNKNOWN_MAX / WINDOW / _rechecks.
- #119096: SO_MARK = 256+N hardening & isolation from awg3 inbound (no unmarked fallback).
- q39 part 1: /etc/kaskad/probe_targets.json override merge + strict validation (SSRF, NAT64, DoH-443, DoT-853, symlink).
- q16 + q19: exit domain endpoints, 2+ AWG on same domain with distinct ports, in-place exit_edit remapping
  old_eid -> new_eid across policy/exits/routes/pins/snapshot, intra-group exit_move tier fix (#137511).
- q16 + F17: relative inter-exit smart balancer with anti-flap hysteresis, internal group presets (standard/eco/strict)
  with rollback safety, least_conn balance mode for Xray exits.
- q27 + #121586: per-exit mute_notify (push: False while preserving live status & logs) and startup grace preventing
  false "waiting for first check" after collector/exit restart.
"""

import base64
import copy
import json
import os
import socket
import tempfile
import time
import unittest
from unittest import mock

from kaskad import paths, state
from kaskad.errors import KaskadError, LockedError
from kaskad.gw import assign as A, collect, exits, exitsubs, health, live, model, pins as PN, policy as P, policy_ops, xray
from tests.fakes_gw import VLESS_A, VLESS_B, awg_line, write_pool
from tests.gw.test_collect_s1 import S1World
from tests.gw.test_ru_target import HOME, RuWorld


E1 = "e-0000000001"
E2 = "e-0000000002"
E3 = "e-0000000003"
E4 = "e-0000000004"


def _doc(*tiers, **kw):
    d = P.default_doc("standard")
    g = d["groups"][0]
    g["tiers"] = [P.default_tier("t%d" % (i + 1), list(ex)) for i, ex in enumerate(tiers)]
    g.update(kw)
    return d


def _devs(n, pfx="d-"):
    return [{"id": "%s%d" % (pfx, i)} for i in range(n)]


# ── q38: Probe traffic economy (Options A + B + C) ─────────────────────────

class Q38PacePolicyTest(unittest.TestCase):
    def test_pace_soft_read_and_validation(self):
        d = _doc([E1])
        # Older state without checks.pace soft-reads as "smart"
        self.assertNotIn("pace", d["groups"][0]["checks"])
        self.assertEqual(P.pace_of(d["groups"][0]), "smart")
        self.assertEqual(P.validate(d)[0], [])

        for mode in ("smart", "fast", "eco"):
            d2 = copy.deepcopy(d)
            d2["groups"][0]["checks"]["pace"] = mode
            self.assertEqual(P.validate(d2)[0], [], mode)
            self.assertEqual(P.pace_of(d2["groups"][0]), mode)

        for bad in ("turbo", "", 123, True):
            d2 = copy.deepcopy(d)
            d2["groups"][0]["checks"]["pace"] = bad
            errs, _ = P.validate(d2)
            self.assertTrue(any(e["code"] == "gw_policy_ops.err.pace" for e in errs), bad)

    def test_effective_period_and_observatory_idle(self):
        d = _doc([E1], [E2])
        g = d["groups"][0]
        # Active Tier 1 -> 10s
        self.assertEqual(P.effective_period(d, g, "awg"), 10)
        self.assertEqual(P.observatory_s(d), 10)
        # Smart idle -> 180s
        self.assertEqual(P.effective_period(d, g, "awg", idle=True), 180)
        self.assertEqual(P.observatory_s(d, idle_groups={"main"}), 10)
        # Smart standby tier -> 240s (both idle and standby -> max(180, 240) = 240s)
        self.assertEqual(P.effective_period(d, g, "awg", standby_tier=True), 240)
        self.assertEqual(P.effective_period(d, g, "awg", idle=True, standby_tier=True), 240)
        # Eco idle -> 300s, standby -> 240s, both -> 300s
        g["checks"]["pace"] = "eco"
        self.assertEqual(P.effective_period(d, g, "awg", idle=True), 300)
        self.assertEqual(P.effective_period(d, g, "awg", standby_tier=True), 240)
        self.assertEqual(P.effective_period(d, g, "awg", idle=True, standby_tier=True), 300)
        self.assertEqual(P.observatory_s(d, idle_groups={"main"}), 10)
        # Fast -> always 10s
        g["checks"]["pace"] = "fast"
        self.assertEqual(P.effective_period(d, g, "awg", idle=True, standby_tier=True), 10)
        self.assertEqual(P.observatory_s(d, idle_groups={"main"}), 10)

    def test_transient_idle_groups_not_persisted_on_save(self):
        st = state.empty()
        d = _doc([E1])
        d["_idle_groups"] = ["main"]
        saved, _ = P.save(st, d)
        self.assertNotIn("_idle_groups", saved)
        self.assertNotIn("_idle_groups", st["gateway"]["exit_policy"])


class Q38CollectorCadenceTest(S1World):
    def test_option_a_adaptive_idle_and_instant_snapback(self):
        st = state.load()
        pool = exits.pool(self.w.runner)
        pol = P.load(st, pool)
        collect.MEM.health = {self.aid: {"state": "ok"}, self.vid: {"state": "ok"}}
        # T3 safety: when no traffic counters have ever been read, never falsely throttle to idle
        collect.MEM.start_mono = 1000.0
        self.assertEqual(collect.probe_plan(st, pol, pool, 1500.0)["idle_groups"], set())
        # Once real counters are observed (even zero delta from boot), idle activates after > 300s
        collect._note_traffic({self.aid: (0, 0)}, 1000.0, pol)
        self.assertIn("main", collect.probe_plan(st, pol, pool, 1301.0)["idle_groups"])
        collect.MEM.busy_at[self.aid] = 1000.0
        collect.MEM.awg_at[self.aid] = 1000.0

        # Active (within 300s of last traffic) -> normal 10s cadence
        p_act = collect.probe_plan(st, pol, pool, 1010.0)
        self.assertIn(self.aid, p_act["only"])
        self.assertEqual(p_act["idle_groups"], set())
        self.assertEqual(p_act["period"][self.aid], 10)

        # Idle (> 300s zero traffic) in smart -> stretched to 180s
        collect.MEM.awg_at[self.aid] = 1310.0
        p_idle_skip = collect.probe_plan(st, pol, pool, 1400.0)
        self.assertIn("main", p_idle_skip["idle_groups"])
        self.assertNotIn(self.aid, p_idle_skip["only"])
        self.assertEqual(p_idle_skip["cadence"][self.aid], 180)
        self.assertNotIn(self.vid, p_idle_skip["cadence"])
        self.assertEqual(P.observatory_s(pol, pool, idle_groups=p_idle_skip["idle_groups"]), 10)

        p_idle_due = collect.probe_plan(st, pol, pool, 1490.0)
        self.assertIn(self.aid, p_idle_due["only"])
        self.assertEqual(p_idle_due["period"][self.aid], 180)

        # Eco mode -> 300s idle cadence
        P.group(pol, "main")["checks"]["pace"] = "eco"
        p_eco = collect.probe_plan(st, pol, pool, 1490.0)
        self.assertNotIn(self.aid, p_eco["only"])
        self.assertEqual(p_eco["cadence"][self.aid], 300)
        self.assertEqual(P.observatory_s(pol, pool, idle_groups=p_eco["idle_groups"]), 10)
        self.assertIn(self.aid, collect.probe_plan(st, pol, pool, 1610.0)["only"])

        # Fast mode -> always 10s even when idle
        P.group(pol, "main")["checks"]["pace"] = "fast"
        p_fast = collect.probe_plan(st, pol, pool, 1320.0)
        self.assertEqual(p_fast["idle_groups"], set())
        self.assertIn(self.aid, p_fast["only"])

        # Snap immediately back to 10s on first client traffic (counter delta or session delta)
        P.group(pol, "main")["checks"]["pace"] = "smart"
        collect.MEM.awg_at[self.aid] = 1490.0
        self.assertNotIn(self.aid, collect.probe_plan(st, pol, pool, 1500.0)["only"])
        collect.MEM.bytes[self.aid] = 1000
        collect._note_traffic({self.aid: (30000, 10000)}, 1500.0, pol)
        p_snap = collect.probe_plan(st, pol, pool, 1500.0)
        self.assertEqual(p_snap["idle_groups"], set())
        self.assertIn(self.aid, p_snap["only"])
        self.assertEqual(p_snap["period"][self.aid], 10)

        # Also snaps back via client session byte delta
        did = model.devices(st)[0]["id"]
        collect.MEM.busy_at[self.aid] = 1000.0
        collect.MEM.group_busy_at["main"] = 1000.0
        collect.MEM.awg_at[self.aid] = 2000.0
        self.assertNotIn(self.aid, collect.probe_plan(st, pol, pool, 2010.0)["only"])
        ss1 = [{"kind": "awg2", "device": did, "ip": "10.77.3.10", "rx": 100, "tx": 100}]
        collect._note_sessions(st, ss1, pol, 2005.0)
        ss2 = [{"kind": "awg2", "device": did, "ip": "10.77.3.10", "rx": 5000, "tx": 2000}]
        collect._note_sessions(st, ss2, pol, 2010.0)
        p_sess = collect.probe_plan(st, pol, pool, 2010.0)
        self.assertEqual(p_sess["idle_groups"], set())
        self.assertIn(self.aid, p_sess["only"])

        # A transient idle hint from an older collector cannot change the Xray render.
        st_idle = copy.deepcopy(st)
        pol_idle = P.load(st_idle, pool)
        pol_idle["_idle_groups"] = ["main"]
        st_idle.setdefault("gateway", {})["exit_policy"] = pol_idle
        self.assertEqual(xray._observatory_s(st_idle, pool), 10)
        self.assertNotIn("_idle_groups", P.stored(state.load()) or {})

    def test_idle_xray_startup_traffic_does_not_wake_the_group(self):
        from tests.gw.test_xcount import row
        pool = [row(i + 1) for i in range(4)]
        ids = [e["id"] for e in pool]
        pol = _doc(ids)
        st = state.load()
        collect.MEM.health = {eid: {"state": "ok"} for eid in ids}
        collect._note_traffic({eid: (500, 500) for eid in ids}, 1000.0, pol)
        want = {"idle_xr": ["main"], "pool": pool}
        collect._observatory_applied(want, {"deferred": True})
        self.assertFalse(collect.MEM.idle_start_probes)
        self.assertFalse(collect.MEM.xray_idle)
        collect._observatory_applied(want, {"restarted": True})
        # Stand, 12 Dec. No online clients and four simultaneous startup bursts.
        burst = dict(zip(ids, (23507, 23523, 22879, 28018)))
        collect._note_traffic({k: (500 + v, 500) for k, v in burst.items()}, 1320.0, pol)
        self.assertEqual(collect.MEM.bytes[ids[3]], 29018)
        self.assertFalse(collect.MEM.idle_start_probes)
        self.assertEqual(collect.probe_plan(st, pol, pool, 1390.0)["idle_groups"], {"main"})
        # Ordinary counter deltas still wake the group on the next sample.
        collect._note_traffic({ids[0]: (500 + burst[ids[0]] + 21000, 500)}, 1400.0, pol)
        self.assertEqual(collect.probe_plan(st, pol, pool, 1401.0)["idle_groups"], set())

    def test_idle_first_round_keeps_session_and_large_transfer_wakeups(self):
        from tests.gw.test_xcount import row
        st = state.load()
        did = model.devices(st)[0]["id"]
        pool = [row(eid=self.vid)]
        pol = _doc([self.vid])
        for mode in ("session", "large", "no_restart"):
            with self.subTest(mode=mode):
                collect.MEM = collect.Mem()
                collect.MEM.health = {self.vid: {"state": "ok"}}
                collect._note_traffic({self.vid: (0, 0)}, 1000.0, pol)
                self.assertEqual(collect.probe_plan(st, pol, pool, 1301.0)["idle_groups"], {"main"})
                collect._observatory_applied({"idle_xr": ["main"], "pool": pool}, {"restarted": mode != "no_restart"})
                collect._note_traffic({self.vid: (40000 if mode == "large" else 24000, 0)}, 1310.0, pol)
                if mode == "session":
                    self.assertNotIn("main", collect.MEM.group_busy_at)
                    collect._note_sessions(st, [{"kind": "awg2", "device": did, "rx": 1, "tx": 0}], pol, 1311.0)
                self.assertEqual(collect.probe_plan(st, pol, pool, 1312.0)["idle_groups"], set())

    def test_s4_brand_new_session_wakes_idle_on_first_tick_after_note_traffic(self):
        """S4: even when _note_traffic ran on tick 1 (setting group_seen_at), probe_plan initializes MEM.start_mono
        so a brand-new active session (cur=4096, prev is None) wakes an idle group on its very first tick."""
        st = state.load()
        pool = exits.pool(self.w.runner)
        pol = P.load(st, pool)
        did = model.devices(st)[0]["id"]
        collect.MEM = collect.Mem()
        collect.MEM.health = {self.aid: {"state": "ok"}, self.vid: {"state": "ok"}}
        collect._note_traffic({self.aid: (1000, 1000)}, 1000.0, pol)
        # Tick 1 probe_plan initializes start_mono = 1000.0
        self.assertEqual(collect.probe_plan(st, pol, pool, 1000.0)["idle_groups"], set())
        self.assertEqual(collect.MEM.start_mono, 1000.0)
        # Idle at t=1400 (> 300s zero delta)
        self.assertIn("main", collect.probe_plan(st, pol, pool, 1400.0)["idle_groups"])
        # Brand-new session arrives (prev is None, cur=4096) -> wakes immediately on first tick!
        collect._note_sessions(st, [{"kind": "awg2", "device": did, "ip": "10.77.3.10", "rx": 2048, "tx": 2048}],
                               pol, 1405.0)
        p_wake = collect.probe_plan(st, pol, pool, 1405.0)
        self.assertEqual(p_wake["idle_groups"], set())

    def test_s5_wakeup_transition_does_not_lengthen_xray_stale_window(self):
        """The common Xray interval stays at 10 s, so a 110 s silence must still be detected."""
        st = state.load()
        pool = exits.pool(self.w.runner)
        pol = P.load(st, pool)
        now = 2000.0
        collect.MEM = collect.Mem()
        collect.MEM.start_mono = 1000.0
        collect.MEM.health = {self.aid: {"state": "ok"}, self.vid: {"state": "ok"}}
        collect.MEM.xray_idle = {"main"}
        collect.MEM.busy_at[self.aid] = now                  # client traffic just woke the group up!
        # Observatory last probed vid 110 s ago.
        exits.save_snapshot({
            "at": now - 10, "pool": [self.vid, self.aid],
            "exits": {
                self.vid: {"alive": True, "since": now - 500, "last_try": int(now - 110),
                           "try_seen": now - 110, "try_mono": now - 110, "tries": [[now - 110, 1]],
                           "state": "ok", "reasons": [], "state_since": now - 500},
                self.aid: {"alive": True, "since": now - 500, "tries": [[now - 10, 1]],
                           "state": "ok", "reasons": [], "state_since": now - 500},
            },
        }, state=True)
        plan = collect.probe_plan(st, pol, pool, now)
        self.assertEqual(plan["idle_groups"], set())         # group is now active
        self.assertNotIn(self.vid, plan["cadence"])
        self.assertNotIn(self.vid, plan["throttled"])
        # A healthy AWG exit still keeps the node itself online.
        probed = {self.vid: {"alive": True, "try_at": int(now - 110), "try_age": 110, "detail_code": "detail.ok"},
                  self.aid: {"alive": True, "detail_code": "detail.ok"}}
        nc = collect.node_check(pool, probed, pol, plan)
        self.assertFalse(nc["offline"])
        obs_s = collect._shared_observatory_s(pol, pool, plan["idle_groups"])
        new_snap, changes, _ = exits.merge(exits.load_snapshot(), probed, [self.vid, self.aid],
                                           now=now, mono=now, obs_s=obs_s, periods=plan["cadence"])
        self.assertEqual(new_snap["exits"][self.vid].get("detail_code"), "detail.xray_stale")

    def test_s6_mixed_xray_and_awg_least_conn_no_awg_starvation(self):
        """S6: _metrics_of provides pin counts ('conns') for both Xray and AWG exits so mixed least_conn tiers
        pick the 0-pin AWG exit instead of starving it into nometric."""
        st = state.load()
        pool = exits.pool(self.w.runner)
        pins_doc = {"groups": {"main": {"pins": {
            "d-%d" % i: {"exit": self.vid, "tier": "t1", "since": 100, "why": "new"} for i in range(5)
        }}}}
        h = {self.vid: {"state": "ok", "samples": []}, self.aid: {"state": "ok", "samples": []}}
        m = collect._metrics_of(st, h, pool, pins_doc)
        self.assertEqual(m[self.vid]["conns"], 5)
        self.assertEqual(m[self.aid]["conns"], 0)
        d = _doc([self.vid, self.aid])
        d["groups"][0]["tiers"][0]["method"] = "least_conn"
        dec = A.assign({"main": _devs(3)}, {self.vid: "ok", self.aid: "ok"}, d, None, m, {}, 200)
        # All 3 new devices go to AWG (0 pins) instead of Xray (5 pins)
        self.assertEqual(set(p["exit"] for p in dec["groups"]["main"]["pins"].values()), {self.aid})

    def test_least_conn_observed_sessions_override_pin_count_and_reach_live_and_cli(self):
        from kaskad.gw import cli_policy
        st, pool = state.load(), exits.pool(self.w.runner)
        pol = _doc([self.vid, self.aid])
        tier = pol["groups"][0]["tiers"][0]
        tier["method"] = "least_conn"
        pins = {"groups": {"main": {"pins": {
            "d-0": {"exit": self.vid}, "d-1": {"exit": self.vid}, "d-2": {"exit": self.aid}}}}}
        sample = {"at": 1000, "sessions": [{"device": "d-2", "kind": "wg"}, {"device": "d-2", "kind": "vless"}]}
        with mock.patch.object(collect.util, "read_text", return_value=json.dumps(sample)):
            active = collect._connection_counts(pol, 1010)
            self.assertEqual(active, {"d-2": 2})
            self.assertIsNone(collect._connection_counts(pol, 1040))
        metrics = collect._metrics_of(st, {}, pool, pins, active)
        self.assertEqual((metrics[self.vid]["conns"], metrics[self.aid]["conns"]), (0, 2))
        dec = A.assign({"main": _devs(4)}, {self.vid: "ok", self.aid: "ok"}, pol, pins,
                       metrics, {"connections": active}, 1010)
        self.assertEqual(dec["groups"]["main"]["pins"]["d-3"]["exit"], self.vid)
        regrouped = A.assign({"main": _devs(4)}, {self.vid: "ok", self.aid: "ok"}, pol, dec,
                             metrics, {"connections": active, "regroup": {"main"}}, 1020)
        self.assertEqual(regrouped["moves"], [])  # two sessions on one device move together, no improvement
        rank = live.groups_now(dec)["main"]["ranks"]["t1"]
        self.assertEqual(rank["by"], "least_conn")
        self.assertEqual([row[0]["v"] for row in rank["rows"]], [0, 2])
        self.assertTrue(cli_policy._ranks_fit(pol["groups"][0], tier, rank))
        self.assertNotEqual(cli_policy._kept_method(tier), "least_conn")

    def test_option_b_standby_tier_cadence_and_tier1_failover_snapback(self):
        a2 = awg_line(2, endpoint="203.0.113.22:51820", address="10.8.2.2/32")
        write_pool([exits.pool_lines("abroad")[0], exits.pool_lines("abroad")[1], a2])
        a2_id = exits.exit_id(a2)
        st = state.load()
        pool = exits.pool(self.w.runner)
        pol = P.load(st, pool)
        g = P.group(pol, "main")
        g["tiers"] = [P.default_tier("t1", [self.aid]), P.default_tier("t2", [a2_id, self.vid])]

        collect.MEM.health = {self.aid: {"state": "ok"}, a2_id: {"state": "ok"}, self.vid: {"state": "ok"}}
        collect.MEM.busy_at[self.aid] = 1000.0
        collect.MEM.awg_at[self.aid] = 1000.0
        collect.MEM.awg_at[a2_id] = 1000.0

        # Collector-owned Tier 2 probes run every 240 s. The shared observatory still probes gx- every 10 s.
        p10 = collect.probe_plan(st, pol, pool, 1010.0)
        self.assertIn(self.aid, p10["only"])
        self.assertNotIn(a2_id, p10["only"])
        self.assertEqual(p10["cadence"][a2_id], 240)
        self.assertNotIn(self.vid, p10["cadence"])
        st["gateway"]["exit_policy"] = pol
        dec = exits.decision(st, pool_exits=pool, policy=pol)
        obs = xray.render(st, {}, pool, decision=dec)["observatory"]
        self.assertEqual((obs["subjectSelector"], obs["probeInterval"]), (["gx-"], "10s"))

        # Tier 2 still skipped at +200s, probed at +240s
        self.assertNotIn(a2_id, collect.probe_plan(st, pol, pool, 1200.0)["only"])
        p240 = collect.probe_plan(st, pol, pool, 1240.0)
        self.assertIn(a2_id, p240["only"])
        self.assertEqual(p240["period"][a2_id], 240)

        # Fast mode keeps Tier 2 at 10s
        g["checks"]["pace"] = "fast"
        self.assertIn(a2_id, collect.probe_plan(st, pol, pool, 1010.0)["only"])

        # Smart mode: if Tier 1 loses its healthy exit -> Tier 2 immediately snaps to 10s
        g["checks"]["pace"] = "smart"
        collect.MEM.health[self.aid] = {"state": "off", "reasons": ["dead"]}
        p_fail = collect.probe_plan(st, pol, pool, 1010.0)
        self.assertIn(a2_id, p_fail["only"])
        self.assertEqual(p_fail["period"][a2_id], 10)
        self.assertNotIn(a2_id, p_fail["cadence"])

    def test_shared_observatory_does_not_slow_one_group_or_union_two_different_idle_sets(self):
        st, pool = state.load(), exits.pool(self.w.runner)
        pol = _doc([self.vid])
        other = _doc([self.aid])["groups"][0]
        other["id"] = "g-ab1234"
        other["checks"]["pace"] = "eco"
        pol["groups"].append(other)
        collect.MEM.health = {self.aid: {"state": "ok"}, self.vid: {"state": "ok"}}
        collect.MEM.busy_at = {self.aid: 2000, self.vid: 1000}
        collect.MEM.xray_idle = {other["id"]}
        plan = collect.probe_plan(st, pol, pool, 2000)
        self.assertEqual(plan["idle_groups"], {"main"})
        self.assertNotIn(self.vid, plan["throttled"])
        self.assertEqual(collect._shared_observatory_s(pol, pool, plan["idle_groups"]), 10)
        collect.MEM.busy_at[self.aid] = 1000
        plan = collect.probe_plan(st, pol, pool, 2000)
        self.assertEqual(plan["cadence"], {self.aid: 300})

    def test_merge_and_rechecks_adapt_to_throttled_cadence_without_false_dead(self):
        # Throttled exit (240s standby or 300s eco idle) must NEVER trigger UNKNOWN_MAX (60s) or stale dead
        snap = {"exits": {}}
        snap, ch, _ = exits.merge(snap, {E1: {"alive": True, "try_at": 100, "detail": "ok"}},
                                  [E1], now=1000.0, mono=1000.0, obs_s=180, periods={E1: 240})
        self.assertTrue(snap["exits"][E1]["alive"])
        # Same observatory try_at for 240s -> still alive (stale_s(240) = 490s)
        for dt in (60, 120, 180, 240):
            snap, ch, _ = exits.merge(snap, {E1: {"alive": True, "try_at": 100, "detail": "ok"}},
                                      [E1], now=1000.0 + dt, mono=1000.0 + dt, obs_s=180, periods={E1: 240})
            self.assertEqual(ch, [], dt)
            self.assertTrue(snap["exits"][E1]["alive"], dt)

        # UNKNOWN answer during 240s standby cadence for 180s -> NOT falsely killed at 60s
        snap2 = {"exits": {E1: {"alive": True, "since": 900.0, "fails": 0, "tries": [[900.0, 1]]}}}
        snap2, ch, _ = exits.merge(snap2, {E1: {"alive": None, "detail": "wait"}},
                                   [E1], now=1000.0, mono=1000.0, periods={E1: 240})
        self.assertEqual(ch, [])
        snap2, ch, _ = exits.merge(snap2, {E1: {"alive": None, "detail": "wait"}},
                                   [E1], now=1180.0, mono=1180.0, periods={E1: 240})
        self.assertEqual(ch, [])
        self.assertTrue(snap2["exits"][E1]["alive"])

        # Window scales across 240s probes so good checks are retained instead of expiring at 120s
        snap3 = {"exits": {}}
        for t in (1000.0, 1240.0, 1480.0):
            snap3, _, _ = exits.merge(snap3, {E1: {"alive": True, "detail": "ok"}}, [E1], now=t, periods={E1: 240})
        self.assertEqual(len(snap3["exits"][E1]["tries"]), 3)


# ── #119096: SO_MARK hardening & awg3 inbound isolation ────────────────────

class SoMarkIsolationTest(unittest.TestCase):
    def test_is_leg_mark_and_mark_guard(self):
        self.assertTrue(exits.is_leg_mark(257))
        self.assertTrue(exits.is_leg_mark(256 + 201))
        self.assertTrue(exits.is_leg_mark(511))
        for bad in (0, -1, 256, 512, exits.MARK_XRAY, exits.MARK_DIRECT, exits.MARK_BLOCK,
                    exits.VLESS_MARK_BASE + 1, 0x10000, None, True, False, "257"):
            self.assertFalse(exits.is_leg_mark(bad), bad)
        s = mock.Mock()
        for bad in (0, -5, None, True):
            with self.assertRaises(OSError):
                exits._mark(s, bad)
        exits._mark(s, 257)
        s.setsockopt.assert_called_once_with(socket.SOL_SOCKET, exits.SO_MARK, 257)

    def test_connect_through_require_mark_never_falls_back_unmarked(self):
        srv = socket.socket()
        srv.bind(("127.0.0.1", 0))
        srv.listen(4)
        self.addCleanup(srv.close)
        port = srv.getsockname()[1]

        seen_marks = []
        with mock.patch.object(exits, "_mark", side_effect=lambda s, m: seen_marks.append(m)):
            got = exits.connect_through([0, exits.MARK_XRAY, 0x10000, 257, 258],
                                        targets=[("127.0.0.1", port)], timeout=2, require_mark=True)
        # Invalid/zero/inbound/non-leg marks MUST return None without opening unmarked sockets!
        self.assertIsNone(got[0])
        self.assertIsNone(got[exits.MARK_XRAY])
        self.assertIsNone(got[0x10000])
        self.assertIs(got[257], True)
        self.assertIs(got[258], True)
        self.assertEqual(seen_marks, [257, 258])

    def test_http_probe_rejects_unmarked_and_non_leg_marks(self):
        seen_marks = []
        with mock.patch.object(exits, "_mark", side_effect=lambda s, m: seen_marks.append(m)), \
                mock.patch("socket.getaddrinfo", return_value=[(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 1))]):
            res = exits.http_probe([0, exits.MARK_DIRECT, 0x10000], url="http://example.com/", timeout=0.1)
        self.assertEqual(seen_marks, [])
        self.assertEqual(res, {0: None, exits.MARK_DIRECT: None, 0x10000: None})

    def test_probe_with_awg3_inbound_active_isolates_leg_marks(self):
        # Active awg3 inbound (kgw-awg3) alongside AWG exit legs kawg1 (257), kawg2 (258), kawg201 (457)
        # plus a corrupt entry with mark=0 -> only valid 256+N leg marks are probed with require_mark=True
        fake_links = {"lo", "eth0", "kgw-awg3", "kawg1", "kawg2", "kawg201", "kawg3"}
        rows = [
            {"id": E1, "index": 1, "kind": "awg", "iface": "kawg1", "mark": 257},
            {"id": E2, "index": 2, "kind": "awg", "iface": "kawg2", "mark": 258},
            {"id": E3, "index": 201, "kind": "awg", "iface": "kawg201", "mark": 457},
            {"id": E4, "index": 3, "kind": "awg", "iface": "kawg3", "mark": 0},
        ]
        calls = []

        def fake_ct(marks, targets=None, timeout=4, stagger=None, took=None, require_mark=False):
            calls.append((list(marks), require_mark))
            return dict((m, True) for m in marks)

        runner = mock.Mock()
        with mock.patch.object(exits, "links", return_value=fake_links), \
                mock.patch.object(exits, "awg_tool", return_value=None), \
                mock.patch.object(exits, "connect_through", side_effect=fake_ct):
            out = exits.probe(runner, rows, active=True)
        self.assertEqual(calls, [([257, 258, 457], True)])
        self.assertIs(out[E1]["alive"], True)
        self.assertIs(out[E2]["alive"], True)
        self.assertIs(out[E3]["alive"], True)
        self.assertIsNone(out[E4]["alive"])             # mark=0 never probed unmarked!


# ── q39 part 1: /etc/kaskad/probe_targets.json override ────────────────────

class ProbeTargetsOverrideTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="k3-q39-")
        self._old_root = os.environ.get("KASKAD_ROOT")
        os.environ["KASKAD_ROOT"] = self.tmp
        os.makedirs(paths.etc(), exist_ok=True)
        exits._TARGETS.clear()
        exits._TARGETS_SIG[0] = None

    def tearDown(self):
        if self._old_root is None:
            os.environ.pop("KASKAD_ROOT", None)
        else:
            os.environ["KASKAD_ROOT"] = self._old_root
        exits._TARGETS.clear()
        exits._TARGETS_SIG[0] = None
        import shutil
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _write_ov(self, content):
        p = exits.probe_targets_override_path()
        with open(p, "w", encoding="utf-8") as f:
            f.write(content if isinstance(content, str) else json.dumps(content))
        return p

    def test_valid_partial_override_merges_over_builtin(self):
        builtin_ab = copy.deepcopy(exits.probe_targets("abroad"))
        builtin_ru = copy.deepcopy(exits.probe_targets("ru"))
        self._write_ov({
            "abroad": {"tcp": [["1.0.0.1", 80], ["140.82.121.4", 443]],
                       "http": "http://example.com/generate_204",
                       "dns_name": "example.com"},
            "ru": {"tcp": [["77.88.55.88", 443]]},
        })
        ab = exits.probe_targets("abroad")
        ru = exits.probe_targets("ru")
        self.assertEqual(ab["tcp"], [("1.0.0.1", 80), ("140.82.121.4", 443)])
        self.assertEqual(ab["http"], "http://example.com/generate_204")
        self.assertEqual(ab["dns_name"], "example.com")
        self.assertEqual(ab["direct"], builtin_ab["direct"])     # untouched fields kept
        self.assertEqual(ru["tcp"], [("77.88.55.88", 443)])
        self.assertIsNone(ru["http"])                            # ru keeps null http
        self.assertEqual(ru["dns"], builtin_ru["dns"])

    def test_rejects_loopback_private_linklocal_nat64_doh443_dot853(self):
        builtin_ab = copy.deepcopy(exits.probe_targets("abroad"))
        bad_pairs = [
            ["127.0.0.1", 80],
            ["10.0.0.1", 80],
            ["192.168.1.1", 443],
            ["172.16.0.5", 443],
            ["100.64.0.1", 80],
            ["169.254.169.254", 80],
            ["0.0.0.0", 80],
            ["64:ff9b::1.1.1.1", 80],
            ["::ffff:127.0.0.1", 80],
            ["1.1.1.1", 443],
            ["8.8.8.8", 443],
            ["9.9.9.9", 443],
            ["77.88.8.8", 443],
            ["104.16.123.96", 853],
            ["1.0.0.1", 0],
            ["1.0.0.1", 70000],
            ["1.0.0.1", True],
        ]
        self._write_ov({"abroad": {"tcp": bad_pairs, "direct": bad_pairs, "dns": bad_pairs,
                                   "http": "http://1.1.1.1:443/dns-query", "dns_name": "localhost"}})
        ab = exits.probe_targets("abroad")
        self.assertEqual(ab, builtin_ab)

        for bad_http in (
            "https://1.1.1.1/dns-query",
            "http://127.0.0.1/x",
            "http://127.0.0.1./",
            "http://169.254.169.254/latest/meta-data/",
            "http://169.254.169.254./latest",
            "http://127.1/",
            "http://2130706433/",
            "http://0x7f000001/",
            "http://0177.0.0.1/",
            "http://metadata/",
            "http://localhost/probe",
            "http://localhost.localdomain/",
            "http://sub.localhost.localdomain/",
            "http://foo.local/",
            "http://bar.internal/",
            "http://baz.home.arpa/",
            "http://1.1.1.1.:443/dns-query",
            "http://[64:ff9b::1.1.1.1]/",
            "http://[64:ff9b:1::1]/",
            "http://dns.google:443/dns-query",
            "http://cp.cloudflare.com:853/",
            "http://user:pass@example.com/",
            "file:///etc/passwd",
        ):
            self._write_ov({"abroad": {"http": bad_http}})
            exits._TARGETS_SIG[0] = None
            self.assertEqual(exits.probe_targets("abroad")["http"], builtin_ab["http"], bad_http)

        for bad_dn in ("127.0.0.1.", "127.1", "2130706433", "0x7f000001", "metadata",
                       "localhost", "localhost.localdomain", "foo.local", "bar.internal", "baz.home.arpa"):
            self._write_ov({"abroad": {"dns_name": bad_dn}})
            exits._TARGETS_SIG[0] = None
            self.assertEqual(exits.probe_targets("abroad")["dns_name"], builtin_ab["dns_name"], bad_dn)

    def test_malformed_json_symlink_inode_and_bounded_read(self):
        builtin_ab = copy.deepcopy(exits.probe_targets("abroad"))
        self._write_ov("{not valid json")
        self.assertEqual(exits.probe_targets("abroad"), builtin_ab)
        self._write_ov("[1, 2, 3]")
        exits._TARGETS_SIG[0] = None
        self.assertEqual(exits.probe_targets("abroad"), builtin_ab)

        # P3: _override_sig includes st_ino so atomic replace with identical mtime/size reloads cache!
        ov_path = exits.probe_targets_override_path()
        p1 = os.path.join(self.tmp, "ov1.json")
        p2 = os.path.join(self.tmp, "ov2.json")
        d1 = json.dumps({"abroad": {"dns_name": "alpha.example.com"}})
        d2 = json.dumps({"abroad": {"dns_name": "bravo.example.com"}})
        self.assertEqual(len(d1), len(d2))
        with open(p1, "w", encoding="utf-8") as f:
            f.write(d1)
        os.replace(p1, ov_path)
        st1 = os.lstat(ov_path)
        self.assertEqual(len(exits._override_sig(ov_path)), 4)
        self.assertEqual(exits.probe_targets("abroad")["dns_name"], "alpha.example.com")
        with open(p2, "w", encoding="utf-8") as f:
            f.write(d2)
        os.utime(p2, ns=(st1.st_atime_ns, st1.st_mtime_ns))
        os.replace(p2, ov_path)
        self.assertEqual(exits.probe_targets("abroad")["dns_name"], "bravo.example.com")

        # P3: oversized override (> 64 KiB) falls back silently
        self._write_ov('{"abroad":{"dns_name":"' + ("a" * (exits._PROBE_OVERRIDE_MAX_BYTES + 100)) + '"}}')
        self.assertEqual(exits.probe_targets("abroad"), builtin_ab)

        # Symlink rejected via O_NOFOLLOW
        real_f = os.path.join(self.tmp, "real.json")
        with open(real_f, "w", encoding="utf-8") as f:
            json.dump({"abroad": {"tcp": [["1.0.0.1", 80]]}}, f)
        ov_p = exits.probe_targets_override_path()
        os.unlink(ov_p)
        os.symlink(real_f, ov_p)
        exits._TARGETS_SIG[0] = None
        self.assertEqual(exits.probe_targets("abroad"), builtin_ab)


# ── q16 + q19: Exit domains, 2+ AWG on same domain, exit_edit, intra-group move ──

class ExitDomainsAndEditTest(S1World):
    def test_two_plus_awg_on_same_domain_distinct_ports_no_collision(self):
        # Even with the SAME WireGuard keypair on the SAME domain with DIFFERENT ports -> allowed (no same_peer)!
        a1 = awg_line(1, endpoint="vpn.example.com:51820", address="10.8.1.2/32", name="AWG-A")
        a2 = awg_line(1, endpoint="vpn.example.com:51821", address="10.8.1.2/32", name="AWG-B")
        a3 = awg_line(1, endpoint="vpn.example.com:51822", address="10.8.1.2/32", name="AWG-C")
        write_pool([a1, a2, a3])
        pool = exits.pool(self.w.runner)
        self.assertEqual(len(pool), 3)
        self.assertEqual([e.get("same_peer") for e in pool], [None, None, None])
        self.assertEqual(exits.same_peers([a1, a2, a3]), [])
        self.assertEqual(exits.twin_of([a1, a2, a3], 2)[1], None)

        # Preview against existing a1 allows a2 (same domain, distinct port) when pasted as .conf
        from tests.fakes_gw import awg_conf
        parser = exits.load_parser(self.w.runner)
        a2_conf = awg_conf(1, endpoint="vpn.example.com:51821", address="10.8.1.2/32")
        pool_peers = {exits.peer_key(a1, parser): (exits.exit_id(a1), a1, "AWG-A")}
        prev_ok = exits.preview(parser, a2_conf, pool_ids={exits.exit_id(a1)}, pool_peers=pool_peers)
        self.assertEqual(prev_ok[0]["in_pool"], False)
        self.assertNotIn("same_peer", prev_ok[0])

        # Same domain AND same port -> still flagged as duplicate!
        a1_same_port = awg_line(1, endpoint="vpn.example.com:51820", address="10.8.1.3/32", name="AWG-Dup")
        self.assertEqual(exits.same_peers([a1, a1_same_port]), [[1, 2]])

    def test_rewrite_endpoint_domain_and_validation(self):
        vl = exits.rewrite_endpoint(VLESS_A, host="eu1.example.com", port=8443)
        self.assertIn("@eu1.example.com:8443", vl)
        self.assertEqual(exits.key_address(vl), "eu1.example.com:8443")

        a1 = awg_line(1, endpoint="203.0.113.10:51820", address="10.8.1.2/32")
        a_dom = exits.rewrite_endpoint(a1, host="awg.example.com", port=51825)
        self.assertEqual(exits.key_address(a_dom), "awg.example.com:51825")

        # S3: legacy base64 Shadowsocks URI with special chars (@/?#:% ) in password rewrites cleanly via SIP002 b64
        legacy_payload = "aes-256-gcm:p@ss/w?rd#1@1.2.3.4:8388"
        legacy_ss = "ss://" + base64.b64encode(legacy_payload.encode("utf-8")).decode("ascii") + "#Tokyo"
        ss_rewritten = exits.rewrite_endpoint(legacy_ss, host="ss.example.com", port=9443)
        self.assertTrue(ss_rewritten.startswith("ss://"))
        self.assertTrue(ss_rewritten.endswith("#Tokyo"))
        self.assertEqual(exits.key_address(ss_rewritten), "ss.example.com:9443")
        self.assertEqual(exits.peer_key(ss_rewritten), "ss|aes-256-gcm:p@ss/w?rd#1|ss.example.com:9443")

        # B3: valid_exit_host rejects trailing-dot IP, shorthand/decimal/hex IPv4, single-label, and local domains
        for bad_host in ("127.0.0.1", "127.0.0.1.", "169.254.169.254.", "127.1", "2130706433", "0x7f000001",
                         "0177.0.0.1", "metadata", "::1", "localhost", "evil.localhost", "localhost.localdomain",
                         "sub.localhost.localdomain", "box.local", "svc.internal", "gw.home.arpa", "bad\ninject", "a..b"):
            with self.assertRaises(KaskadError, msg=bad_host):
                exits.rewrite_endpoint(VLESS_A, host=bad_host)
        for bad_port in (0, 65536, -1, True, "abc"):
            with self.assertRaises(KaskadError):
                exits.rewrite_endpoint(VLESS_A, port=bad_port)

    def test_exit_edit_in_place_preserves_placement_label_mute_pins_and_routes(self):
        # Put aid in a new tier of main with custom name, mute_notify=True, device route exit:aid, pin on aid, snapshot
        did = model.devices(state.load())[0]["id"]
        policy_ops.exit_set(self.w.runner, self.aid, name="Берлин", mute_notify=True)
        mv = policy_ops.exit_move(self.w.runner, self.aid, "main", tier="new")
        want_tier = mv["tier"]
        st = state.load()
        pol_before = P.load(st, exits.pool(self.w.runner))
        grp_b, ti_b = P.tier_of(pol_before, self.aid)
        tid_b = grp_b["tiers"][ti_b]["id"]
        self.assertEqual((grp_b["id"], tid_b), ("main", want_tier))
        self.assertTrue(P.exit_mute_notify(st, self.aid))

        # Route device, default route, and a user-group source to exit:<aid> + pin + snapshot
        with state.transaction() as stw:
            dev = model.find_device(stw, did)
            model.set_route(dev, "exit:" + self.aid, "block", st=stw, pool=exits.pool(self.w.runner))
            model.set_default_route(stw, "exit:" + self.aid, "block", pool=exits.pool(self.w.runner))
            stw["gateway"].setdefault("ugroups", {"items": []})["items"].append(
                {"id": "ug-000001", "name": "VIP", "users": [],
                 "path": {"route": {"via": "exit:" + self.aid, "fail": "block"}, "rules": "all_exit", "ru_via": "direct"}})
        PN.Store().save({"version": 1, "saved": 1000,
                         "groups": {"main": {"pins": {did: {"exit": self.aid, "tier": want_tier, "since": 900, "why": "new"}},
                                             "tier_good_since": {}, "active_tier": want_tier, "last_step": None}},
                         "gw_all": exits.tag(self.aid, "abroad")}, now=1000, force=True)
        exits.save_snapshot({"at": 1000, "pool": [self.aid, self.vid],
                             "exits": {self.aid: {"alive": True, "state": "ok", "reasons": [], "state_since": 900}}},
                            state=True)

        # Fake exitsubs.write_pool recording calls, verifying hash match, and writing pool file atomically
        wp_calls = []

        def fake_write_pool(runner, role, cur, new_pool, only=None, auto=False):
            wp_calls.append((role, list(cur), list(new_pool), only))
            if exits.pool_lines(role) != list(cur):
                return exitsubs.RC_POOL_CHANGED, [], []
            write_pool(new_pool) if role == "abroad" else None
            return 0, [], []

        with mock.patch.object(exitsubs, "write_pool", side_effect=fake_write_pool):
            # Dry run touches nothing and never calls write_pool
            pool_before = exits.pool(self.w.runner)
            orig_pos = [i for i, e in enumerate(pool_before) if e["id"] == self.aid][0]
            orig_index = pool_before[orig_pos]["index"]
            orig_lines = exits.pool_lines("abroad")
            dry = policy_ops.exit_edit(self.w.runner, self.aid, host="berlin.example.com", port=51829, dry=True)
            self.assertTrue(dry["ok"] and dry["dry"] and dry["changed"])
            self.assertNotEqual(dry["id"], self.aid)
            self.assertEqual(exits.pool_lines("abroad"), orig_lines)
            self.assertEqual(wp_calls, [])
            self.assertIn(self.aid, policy_ops.pool_ids())

            # Real edit in place delegates to exitsubs.write_pool (rebuilding live legs + bot egress)
            res = policy_ops.exit_edit(self.w.runner, self.aid, host="berlin.example.com", port=51829)
            self.assertTrue(res["ok"] and res["changed"])
            self.assertEqual(len(wp_calls), 1)
            self.assertEqual(wp_calls[0][0], "abroad")
            self.assertEqual(wp_calls[0][1], orig_lines)
            self.assertEqual(wp_calls[0][3], set())
            new_id = res["id"]
            self.assertNotEqual(new_id, self.aid)
            self.assertEqual(res["host"], "berlin.example.com:51829")
            self.assertEqual((res["group"], res["tier"]), ("main", want_tier))
            # No secret leaked in result
            self.assertNotIn("line", res)
            self.assertNotIn("raw_key", res)

            # Original pool slot / line index preserved in upstream.txt!
            pool_after = exits.pool(self.w.runner)
            self.assertEqual(pool_after[orig_pos]["id"], new_id)
            self.assertEqual(pool_after[orig_pos]["index"], orig_index)
            self.assertEqual(pool_after[orig_pos]["host"], "berlin.example.com:51829")

            # Policy placement, custom label, mute_notify, routes, pins, and snapshot all cleanly remapped!
            st_after = state.load()
            pol_after = P.load(st_after, pool_after)
            grp_a, ti_a = P.tier_of(pol_after, new_id)
            self.assertEqual((grp_a["id"], grp_a["tiers"][ti_a]["id"]), ("main", want_tier))
            self.assertIsNone(P.group_of(pol_after, self.aid))
            self.assertEqual(model.exit_pref(st_after, new_id)["name"], "Берлин")
            self.assertTrue(P.exit_mute_notify(st_after, new_id))
            self.assertFalse(P.exit_mute_notify(st_after, self.aid))
            self.assertEqual(model.find_device(st_after, did)["route"]["via"], "exit:" + new_id)
            self.assertEqual(model.gw(st_after)["routes"]["default"]["via"], "exit:" + new_id)
            self.assertEqual(st_after["gateway"]["ugroups"]["items"][0]["path"]["route"]["via"], "exit:" + new_id)
            pins_after = PN.read()
            self.assertEqual(pins_after["groups"]["main"]["pins"][did]["exit"], new_id)
            self.assertEqual(pins_after["gw_all"], exits.tag(new_id, "abroad"))
            snap_after = exits.load_snapshot()
            self.assertIn(new_id, snap_after["exits"])
            self.assertNotIn(self.aid, snap_after["exits"])

            # Raw key replacement works and preserves placement + label + mute_notify
            res2 = policy_ops.exit_edit(self.w.runner, self.vid, raw_key=VLESS_B)
            self.assertTrue(res2["ok"] and res2["changed"])
            vid2 = res2["id"]
            self.assertEqual(vid2, exits.exit_id(VLESS_B))

            # Editing an exit into a duplicate of another existing exit is rejected with 409
            with self.assertRaises(KaskadError) as ctx:
                policy_ops.exit_edit(self.w.runner, new_id, raw_key=VLESS_B)
            self.assertEqual(ctx.exception.status, 409)

            # B1 Rollback: if policy save fails after write_pool, reverse write_pool restores original pool!
            before_lines = exits.pool_lines("abroad")
            wp_calls.clear()
            with mock.patch.object(policy_ops, "_save", side_effect=[
                (None, []),  # dry pre-check succeeds
                RuntimeError("disk full"),  # real write fails
            ]):
                with self.assertRaises(RuntimeError):
                    policy_ops.exit_edit(self.w.runner, new_id, host="rollback.example.com", port=51830)
            self.assertEqual(len(wp_calls), 2)
            self.assertEqual(wp_calls[0][1], before_lines)
            self.assertEqual(wp_calls[1][1], wp_calls[0][2])  # reverse call: new_lines -> before_lines
            self.assertEqual(wp_calls[1][2], before_lines)
            self.assertEqual(exits.pool_lines("abroad"), before_lines)

        # B1: RC_POOL_CHANGED from write_pool translates cleanly to 409 policy_changed
        with mock.patch.object(exitsubs, "write_pool", return_value=(exitsubs.RC_POOL_CHANGED, [], [])):
            with self.assertRaises(KaskadError) as ctx_chg:
                policy_ops.exit_edit(self.w.runner, new_id, host="race.example.com", port=51831)
            self.assertEqual(ctx_chg.exception.status, 409)

        # B1: _pool_lock returning None raises LockedError before reading or writing pool
        with mock.patch.object(policy_ops, "_pool_lock", return_value=None):
            with self.assertRaises(LockedError):
                policy_ops.exit_edit(self.w.runner, new_id, host="locked.example.com", port=51832)

    def test_intra_group_move_tiers(self):
        # Capture initial first tier id (v6-proto collapses empty IPv6 t1 -> starts with t2)
        first_tid = P.group(P.load(state.load(), exits.pool(self.w.runner)), "main")["tiers"][0]["id"]
        # Move self.vid to a new tier inside main using tier="new"
        r1 = policy_ops.exit_move(self.w.runner, self.vid, "main", tier="new")
        self.assertTrue(r1["ok"])
        self.assertEqual(r1["group"], "main")
        new_tid = r1["tier"]
        self.assertNotEqual(new_tid, first_tid)
        # Move back to tier 1 (first tier) using group=None and 1-based tier index "1"
        r2 = policy_ops.exit_move(self.w.runner, self.vid, None, tier="1")
        self.assertTrue(r2["ok"])
        self.assertEqual((r2["group"], r2["tier"]), ("main", first_tid))
        # Move to 2nd tier using integer 2
        r3 = policy_ops.exit_move(self.w.runner, self.vid, "main", tier=2)
        self.assertEqual((r3["group"], r3["tier"]), ("main", new_tid))
        # Same-tier move by exact tier id is a clean no-op preserving placement
        r4 = policy_ops.exit_move(self.w.runner, self.vid, "main", tier=new_tid)
        self.assertTrue(r4["ok"])
        self.assertEqual((r4["group"], r4["tier"]), ("main", new_tid))
        # Exact tier id back to first_tid
        r5 = policy_ops.exit_move(self.w.runner, self.vid, None, tier=first_tid)
        self.assertEqual((r5["group"], r5["tier"]), ("main", first_tid))
        # Verify assign.assign syncs pin["tier"] after an exit is promoted from t2 -> t1
        d = _doc([E1, E2])
        d["groups"][0]["tiers"] = [
            {"id": "t1", "exits": [E1], "method": "even", "weights": {}, "tolerance_ms": 30, "tolerance_pct": 20},
            {"id": "t2", "exits": [E2], "method": "even", "weights": {}, "tolerance_ms": 30, "tolerance_pct": 20},
        ]
        prev = A.assign({"main": _devs(2)}, {E1: "dead", E2: "ok"}, d, None,
                        {E1: {"kind": "awg", "rtt": 40}, E2: {"kind": "awg", "rtt": 50}}, {}, 100)
        self.assertEqual(prev["groups"]["main"]["pins"]["d-0"]["tier"], "t2")
        # Promote E2 into t1 while devices are still pinned to E2
        d["groups"][0]["tiers"][0]["exits"].append(E2)
        d["groups"][0]["tiers"][1]["exits"] = []
        nxt = A.assign({"main": _devs(2)}, {E1: "ok", E2: "ok"}, d, prev,
                       {E1: {"kind": "awg", "rtt": 40}, E2: {"kind": "awg", "rtt": 50}}, {}, 110)
        self.assertEqual(nxt["groups"]["main"]["pins"]["d-0"]["exit"], E2)
        self.assertEqual(nxt["groups"]["main"]["pins"]["d-0"]["tier"], "t1")


# ── q16 + F17: Smart relative balancer, RU presets, least_conn ─────────────

class SmartBalancerAndF17Test(unittest.TestCase):
    def test_smart_relative_balancer_hysteresis_and_anti_flap(self):
        d = _doc([E1, E2])
        d["groups"][0]["tiers"][0].update(method="best_rtt", tolerance_ms=30, tolerance_pct=20)
        st = {E1: "ok", E2: "ok"}
        ds = _devs(6)
        # Initial pin onto E1 (E1 fast initially)
        m0 = {E1: {"kind": "awg", "rtt": 30}, E2: {"kind": "awg", "rtt": 120}}
        dec = A.assign({"main": ds}, st, d, None, m0, {}, 100)
        self.assertEqual(set(p["exit"] for p in dec["groups"]["main"]["pins"].values()), {E1})

        # Now E1 degrades to 200ms while E2 is 40ms (ratio 5x >= 1.5, diff 160 >= 30)
        m_bad = {E1: {"kind": "awg", "rtt": 200}, E2: {"kind": "awg", "rtt": 40}}
        # Round 1 (t=110): NOT switched yet (hysteresis)
        dec1 = A.assign({"main": ds}, st, d, dec, m_bad, {}, 110)
        self.assertEqual(dec1["moves"], [])
        self.assertEqual(set(p["exit"] for p in dec1["groups"]["main"]["pins"].values()), {E1})

        # Round 2 (t=140): still < 3 rounds & < 60s -> NOT switched
        dec2 = A.assign({"main": ds}, st, d, dec1, m_bad, {}, 140)
        self.assertEqual(dec2["moves"], [])

        # Round 3 (t=170, elapsed=60s, rounds=3): SWITCHES cleanly to E2!
        dec3 = A.assign({"main": ds}, st, d, dec2, m_bad, {}, 170)
        self.assertEqual(len(dec3["moves"]), 6)
        self.assertTrue(all(mv["to"] == E2 and mv["why"] == "rebalance" for mv in dec3["moves"]))
        self.assertEqual(set(p["exit"] for p in dec3["groups"]["main"]["pins"].values()), {E2})

        # Anti-flap: slight RTT difference (45ms vs 40ms) NEVER switches back
        m_close = {E1: {"kind": "awg", "rtt": 40}, E2: {"kind": "awg", "rtt": 45}}
        cur = dec3
        for t in (180, 220, 260, 300):
            cur = A.assign({"main": ds}, st, d, cur, m_close, {}, t)
            self.assertEqual(cur["moves"], [])

        # Anti-flap: oscillating RTT resets hysteresis every reversal -> zero ping-pong!
        cur = dec3
        for step, (r1, r2) in enumerate([(40, 200), (200, 40), (40, 200), (200, 40)]):
            cur = A.assign({"main": ds}, st, d, cur, {E1: {"kind": "awg", "rtt": r1}, E2: {"kind": "awg", "rtt": r2}},
                           {}, 400 + step * 40)
            self.assertEqual(cur["moves"], [])

    def test_smart_relative_loss_and_speed(self):
        d = _doc([E1, E2])
        d["groups"][0]["tiers"][0].update(method="best_rtt", tolerance_ms=30, tolerance_pct=20)
        st = {E1: "ok", E2: "ok"}
        ds = _devs(4)
        # Pin to E1 first
        dec = A.assign({"main": ds}, st, d, None,
                       {E1: {"kind": "awg", "rtt": 40, "loss": 0}, E2: {"kind": "awg", "rtt": 120, "loss": 0}}, {}, 100)
        # Same RTT (50ms), but E1 has 20% loss vs E2 0% loss -> rows demotes E1 and sustained rounds switch to E2
        m_loss = {E1: {"kind": "awg", "rtt": 50, "loss": 20.0}, E2: {"kind": "awg", "rtt": 50, "loss": 0.0}}
        r = A.rows(d["groups"][0]["tiers"][0], st, m_loss)
        self.assertEqual([x["id"] for x in r["rows"][0]], [E2])
        for t in (110, 140, 170):
            dec = A.assign({"main": ds}, st, d, dec, m_loss, {}, t)
        self.assertEqual(set(p["exit"] for p in dec["groups"]["main"]["pins"].values()), {E2})

        # Speed ratio (20 Mbps vs 120 Mbps, same RTT & 0% loss) -> switches to E1 after sustained rounds
        m_spd = {E1: {"kind": "awg", "rtt": 50, "loss": 0.0, "speed_mbps": 120},
                 E2: {"kind": "awg", "rtt": 50, "loss": 0.0, "speed_mbps": 20}}
        for t in (200, 230, 260):
            dec = A.assign({"main": ds}, st, d, dec, m_spd, {}, t)
        self.assertEqual(set(p["exit"] for p in dec["groups"]["main"]["pins"].values()), {E1})

        # Never switch to faster exit if it has worse loss
        m_bad_loss = {E1: {"kind": "awg", "rtt": 50, "loss": 0.0, "speed_mbps": 20},
                      E2: {"kind": "awg", "rtt": 50, "loss": 15.0, "speed_mbps": 200}}
        self.assertFalse(A.relative_better(E1, E2, st, d["groups"][0]["tiers"][0], m_bad_loss))

    def test_f17_internal_group_presets_and_rollback(self):
        # standard == ru_home, eco == normal freq & no rules, strict == no YouTube & geo.every_h == 24
        self.assertEqual(P.preset_fields("standard", "ru"), P.preset_fields("ru_home", "ru"))
        eco = P.preset_fields("eco", "ru")
        self.assertEqual(eco["checks"]["freq"]["mode"], "normal")
        self.assertEqual(eco["rules"], [])
        self.assertEqual(eco["checks"]["services"], [])
        self.assertEqual(eco["checks"]["geo"]["every_h"], 24)
        self.assertEqual(eco["checks"]["geo"]["expect"], "RU")

        strict = P.preset_fields("strict", "ru")
        self.assertEqual(strict["checks"]["services"], [])              # REV П-2: no YouTube on RU strict
        self.assertEqual(strict["checks"]["geo"]["every_h"], 24)        # REV П-2: geo.every_h == 24
        self.assertEqual(strict["checks"]["geo"]["expect"], "RU")
        self.assertEqual(len(strict["rules"]), 3)

        # Rollback safety: eco and strict are stored with preset="custom" so old validate accepts them!
        g = P.default_group("g-aabbcc", "ru", "ru_home", name="Дом")
        P.apply_preset(g, "eco")
        self.assertEqual(g["preset"], P.CUSTOM)
        self.assertEqual(P.preset_of(g), "eco")
        self.assertEqual(P.pace_of(g), "eco")

        P.apply_preset(g, "strict")
        self.assertEqual(g["preset"], P.CUSTOM)
        self.assertEqual(P.preset_of(g), "strict")
        self.assertEqual(P.pace_of(g), "smart")

        # Modifying a field turns it into "custom"
        g["flap_standby"] = False
        self.assertEqual(P.preset_of(g), P.CUSTOM)

        P.apply_preset(g, "standard")
        self.assertEqual(g["preset"], "ru_home")
        self.assertEqual(P.preset_of(g), "ru_home")

    def test_least_conn_reserves_each_new_device_keeps_pins_and_stabilizes_regroup(self):
        pol = _doc([E1, E2])
        tier = pol["groups"][0]["tiers"][0]
        tier["method"] = "least_conn"
        old = {"groups": {"main": {"pins": {"d-0": {"exit": E1, "tier": "t1", "since": 10}}}}}
        states = {E1: "ok", E2: "ok"}
        for measured in ({}, {E1: {"conns": 1}, E2: {"conns": 0}}):
            original = copy.deepcopy(measured)
            result = A.assign({"main": _devs(21)}, states, pol, old, measured, {}, 200)
            self.assertEqual(measured, original)
            pins = result["groups"]["main"]["pins"]
            self.assertEqual(pins["d-0"], old["groups"]["main"]["pins"]["d-0"])
            self.assertIn(sum(p["exit"] == E1 for p in pins.values()), (10, 11))
            self.assertEqual(result["moves"], [])
            stable = A.assign({"main": _devs(21)}, states, pol, result, {}, {"regroup": {"main"}}, 220)
            self.assertEqual(stable["moves"], [])
        # The fixed route must be counted first even when it is the last device of the batch.
        devs = _devs(4)
        devs[-1]["exit"] = E2
        result = A.assign({"main": devs}, states, pol, None, {}, {}, 300)
        self.assertEqual(sum(p["exit"] == E1 for p in result["groups"]["main"]["pins"].values()), 2)
        tier["order"] = "manual"
        result = A.assign({"main": _devs(8)}, states, pol, None, {}, {}, 301)
        self.assertEqual({p["exit"] for p in result["groups"]["main"]["pins"].values()}, {E1})

    def test_least_conn_sticks_to_healthy_exit_and_rebalances_only_on_request(self):
        pol = _doc([E1, E2])
        pol["groups"][0]["tiers"][0]["method"] = "least_conn"
        states = {E1: "ok", E2: "ok"}
        devs = _devs(12)
        old = {"groups": {"main": {"pins": {d["id"]: {"exit": E1, "tier": "t1"} for d in devs}}}}
        self.assertEqual(A.assign({"main": devs}, states, pol, old, {}, {}, 400)["moves"], [])
        result = A.assign({"main": devs}, states, pol, old, {}, {"regroup": {"main"}}, 410)
        self.assertEqual(len(result["moves"]), 6)
        self.assertEqual(A.assign({"main": devs}, states, pol, result, {}, {"regroup": {"main"}}, 420)["moves"], [])

    def test_f17_least_conn_balance_mode(self):
        # Policy validates least_conn while preserving policy.METHODS for 3.3.7 release invariant
        self.assertEqual(P.METHODS, ("even", "best_rtt", "weights", "capacity"))
        self.assertIn("least_conn", P.ALL_METHODS)
        d = _doc([E1, E2, E3])
        d["groups"][0]["tiers"][0]["method"] = "least_conn"
        self.assertEqual(P.validate(d)[0], [])

        st = {E1: "ok", E2: "ok", E3: "ok"}
        m = {E1: {"kind": "xray", "conns": 15}, E2: {"kind": "xray", "conns": 3}, E3: {"kind": "xray", "conns": 3}}
        r = A.rows(d["groups"][0]["tiers"][0], st, m)
        self.assertEqual(r["by"], "least_conn")
        self.assertEqual([x["id"] for x in r["rows"][0]], [E2, E3])
        picked = set(A.pick_new(x["id"], "main", st, d, m) for x in _devs(50))
        self.assertEqual(picked, {E2, E3})

        # Fallback to nodata -> even when no conns known
        r0 = A.rows(d["groups"][0]["tiers"][0], st, {})
        self.assertTrue(r0["nodata"])


class F17RuPolicyOpsTest(RuWorld):
    def test_view_exposes_ru_presets_and_reset_applies_them(self):
        self.world()
        v = policy_ops.view()
        self.assertEqual(sorted(v["ru_presets"]), ["eco", "standard", "strict"])
        self.assertEqual(v["ru_presets"]["strict"]["checks"]["services"], [])
        self.assertEqual(v["ru_presets"]["strict"]["checks"]["geo"]["every_h"], 24)

        r_eco = policy_ops.reset(self.w.runner, preset="eco", group=HOME)
        self.assertTrue(r_eco["ok"])
        self.assertEqual(r_eco["preset"], "eco")
        r_str = policy_ops.reset(self.w.runner, preset="strict", group=HOME)
        self.assertTrue(r_str["ok"])
        self.assertEqual(r_str["preset"], "strict")
        r_std = policy_ops.reset(self.w.runner, preset="standard", group=HOME)
        self.assertTrue(r_std["ok"])
        self.assertEqual(r_std["preset"], "ru_home")


# ── q27 mute_notify + #121586 startup grace ────────────────────────────────

class MuteNotifyAndStartupGraceTest(S1World):
    def test_q27_mute_notify_suppresses_push_but_keeps_status_and_logs(self):
        # Default is False (soft-read)
        self.assertFalse(P.exit_mute_notify(state.load(), self.aid))
        r = policy_ops.exit_mute_notify(self.w.runner, self.aid, True)
        self.assertTrue(r["ok"] and r["mute_notify"])
        self.assertTrue(P.exit_mute_notify(state.load(), self.aid))

        pol = P.load(state.load(), exits.pool(self.w.runner))
        # Evaluate down and up transitions on muted exit (self.aid) vs unmuted exit (self.vid)
        h0 = {self.aid: health.from_snapshot({"state": "ok", "reasons": [], "state_since": 900}, 1000, pol),
              self.vid: health.from_snapshot({"state": "ok", "reasons": [], "state_since": 900}, 1000, pol)}
        h1, ev1 = health.evaluate(h0, {self.aid: {"kind": "awg", "silent": True},
                                       self.vid: {"kind": "xray", "silent": True}}, pol, {"mono": 1010}, 1010)
        self.assertEqual((h1[self.aid]["state"], h1[self.vid]["state"]), ("off", "off"))
        dead_a = [e for e in ev1 if e["kind"] == "exit_dead" and e["exit"] == self.aid][0]
        dead_v = [e for e in ev1 if e["kind"] == "exit_dead" and e["exit"] == self.vid][0]
        self.assertIs(dead_a.get("push"), False)               # muted -> push suppressed!
        self.assertNotIn("push", dead_v)                       # unmuted -> normal push!
        # Transition event still emitted for metrics history
        self.assertTrue(any(e["kind"] == "transition" and e["exit"] == self.aid and e["to"] == "off" for e in ev1))

        # live.Live.publish preserves args["push"] = False for muted exit while still showing in feed
        lv = live.Live()
        lv.publish(ev1, {self.aid: "A", self.vid: "V"}, {"main": "Main"}, {}, 1010)
        pub_a = [e for e in lv.events if e["kind"] == "exit_dead" and e["args"]["id"] == self.aid][0]
        self.assertIs(pub_a["args"].get("push"), False)

        # Journal lines still logged even when muted
        logs = []
        collect._exit_lines(state.load(), exits.pool(self.w.runner), {"exits": {}}, {}, ev1, logs.append, 1010)
        self.assertTrue(any(self.aid in ln for ln in logs))

        # Recovery transition is also muted (immediate via R7 when last usable exit recovers)
        h2, ev2 = health.evaluate(h1, {self.aid: {"kind": "awg", "probes": [{"ok": True, "at": 1020}, {"ok": True, "at": 1030}]},
                                       self.vid: {"kind": "xray", "probes": [{"ok": True, "at": 1020}, {"ok": True, "at": 1030}]}},
                                  pol, {"mono": 1030}, 1030)
        self.assertEqual(h2[self.aid]["state"], "ok")
        alive_a = [e for e in ev2 if e["kind"] == "exit_alive" and e["exit"] == self.aid][0]
        self.assertIs(alive_a.get("push"), False)

        # Unmute works cleanly
        r2 = policy_ops.exit_mute_notify(self.w.runner, self.aid, False)
        self.assertTrue(r2["ok"] and not r2["mute_notify"])
        self.assertFalse(P.exit_mute_notify(state.load(), self.aid))

    def test_121586_no_false_waiting_for_first_check_after_restart(self):
        pol = P.load(state.load(), exits.pool(self.w.runner))
        now = 2000.0
        # Case 1: persisted exits.json has recent state="ok" (even without "reasons" key) + last_rtt
        h_partial = health.from_snapshot({"state": "ok", "state_since": 1500.0, "last_ok": 1950.0, "last_rtt": 42.0},
                                         now, pol, snap_at=1990.0)
        self.assertEqual(h_partial["state"], "ok")
        self.assertEqual(h_partial["reasons"], [])
        self.assertEqual(h_partial["last_rtt"], 42.0)

        # Case 2: persisted exits.json has state="unknown" with shown="ok" within STARTUP_GRACE_S -> smooth "ok"
        h_grace = health.from_snapshot({"state": "unknown", "shown": "ok", "reasons": ["unknown"],
                                        "state_since": 1900.0, "last_ok": 1950.0, "last_rtt": 35.0},
                                       now, pol, snap_at=1990.0)
        self.assertEqual(h_grace["state"], "ok")
        self.assertEqual(h_grace["reasons"], [])

        # Case 3: stale unknown snapshot (> STARTUP_GRACE_S old) stays "unknown"
        h_stale = health.from_snapshot({"state": "unknown", "shown": "ok", "reasons": ["unknown"],
                                        "state_since": 100.0, "last_ok": 100.0},
                                       now, pol, snap_at=100.0)
        self.assertEqual(h_stale["state"], "unknown")

        # Case 4: brand-new exit never checked (new=True) stays "unknown"
        h_new = health.from_snapshot({"alive": False, "new": True, "since": 1995.0}, now, pol, snap_at=1995.0)
        self.assertEqual(h_new["state"], "unknown")

        # Case 5: after a reboot the persisted state stays usable. Its old route delay is not TCP.
        pool = exits.pool(self.w.runner)
        st = state.load()
        m = collect._metrics_of(st, {self.aid: h_partial, self.vid: h_grace}, pool)
        self.assertIsNone(m[self.aid]["rtt"])
        self.assertIsNone(m[self.vid]["rtt"])
        self.assertEqual(h_grace["last_rtt"], 35.0)
        # Case 6: end-to-end collector restart (MEM reset) with persisted exits.json + unknown probe during startup grace
        exits.save_snapshot({"at": now - 10, "pool": [self.aid, self.vid],
                             "exits": {
                                 self.aid: {"alive": True, "state": "ok", "reasons": [], "state_since": now - 300,
                                            "last_ok": now - 15, "last_rtt": 42.0},
                                 self.vid: {"alive": True, "state": "unknown", "shown": "ok", "reasons": ["unknown"],
                                            "state_since": now - 60, "last_ok": now - 20, "last_rtt": 35.0},
                             }}, state=True)
        collect.MEM = collect.Mem()
        pr = {"pool": pool,
              "probed": {self.aid: {"alive": None, "detail_code": "detail.leg_booting",
                                    "detail_args": {"iface": "kawg1"}},
                         self.vid: {"alive": None, "detail_code": "detail.xray_unchecked"}},
              "legs": {"ok": True}, "plan": {"only": {self.aid, self.vid}, "targets": {}, "http": [], "socks": {},
                                             "idle": set(), "off": set(), "cadence": {}, "throttled": set(),
                                             "idle_groups": set()},
              "node": {}, "counters": {}}
        with mock.patch.object(collect, "_now", return_value=now), \
                mock.patch.object(collect, "_mono", return_value=now), \
                mock.patch.object(exits, "_now", return_value=now), \
                mock.patch.object(exits, "_mono", return_value=now):
            res = collect.exits_tick(st, self.w.runner, probed=pr)
        self.assertEqual(res["decision"]["states"][self.aid], "ok")
        self.assertEqual(res["decision"]["states"][self.vid], "ok")


if __name__ == "__main__":
    unittest.main()
