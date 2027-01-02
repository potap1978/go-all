"""Exit TCP decisions, route health, restart and migration. Fakes only, including DNS and connect."""
import json
import shutil
import socket
import subprocess
import unittest
from pathlib import Path
from unittest.mock import patch

from kaskad import state
from kaskad.gw import assign, cli_policy, collect, exits, health, latency, live, policy as P, policy_ops, tgproxy, xray
from tests.gw import test_collect_s1
from tests.gw.test_assign import E1, E2, devs, doc, pins_of
from tests.gw.test_exit_latency import row

ROOT = Path(__file__).resolve().parents[2]


def timing(ms, ts, target="a"):
    return {"target": target, "tcp_ms": ms, "tcp_ts": ts}


def rule(unit="ms", samples=2, then="degraded"):
    return {"id": "r-tcp", "then": then, "exits": "all",
            "when": {"conds": [P._cond("rtt", ">", 2 if unit == "x_norm" else 100, unit)], "hold": {"samples": samples}},
            "back": {"conds": [P._cond("rtt", "<", 1.5 if unit == "x_norm" else 80, unit)], "hold": {"samples": 2}}}


class TcpDecisionTest(unittest.TestCase):
    def setUp(self):
        self.policy = doc([E1, E2])
        self.grp = self.policy["groups"][0]
        self.tier = self.grp["tiers"][0]
        self.tier["method"] = "best_rtt"
        self.grp["rules"] = [rule()]
        self.h = {}

    def tick(self, now, reading, route=10, ok=True, **extra):
        obs = {E1: dict(kind="xray", latency=reading, probes=[{"ok": ok, "at": now, "rtt": route}])}
        obs[E1].update(extra)
        self.h, ev = health.evaluate(self.h, obs, self.policy, {"mono": now}, now)
        return [e for e in ev if e["kind"] != "transition"]

    def test_route_does_not_substitute_for_tcp_or_count_as_a_hold(self):
        self.tick(1, timing(None, None), 800)
        self.tick(10, timing(None, None), 800)
        self.assertEqual(self.h[E1]["state"], "ok")
        for t in (20, 30, 40, 50, 60):
            self.assertFalse(self.tick(t, timing(120, 20)))
        self.assertEqual(self.h[E1]["tcp"]["samples"], [120])
        ev = self.tick(80, timing(150, 80))
        self.assertEqual((ev[0]["kind"], ev[0]["rtt_kind"], ev[0]["value"]), ("exit_degraded", "tcp", 150))
        self.assertFalse(self.tick(140, timing(30, 140), 800))
        self.assertFalse(self.tick(150, timing(30, 140), 800))
        self.assertEqual(self.tick(200, timing(30, 200), 800)[0]["kind"], "exit_recovered")

    def test_an_attempt_gap_or_change_of_endpoint_breaks_a_streak(self):
        self.tick(10, timing(140, 10))
        self.tick(70, timing(None, 70))
        self.assertFalse(self.tick(130, timing(150, 130)))
        self.assertFalse(self.tick(190, timing(140, 190, "b")))
        self.assertFalse(self.tick(360, timing(130, 360, "b")))
        self.assertEqual(self.h[E1]["state"], "ok")
        self.assertIsNone(latency.metrics(self.h[E1], 481)["rtt"])
        self.assertIsNone(latency.metrics(self.h[E1], 350)["rtt"])

    def test_gap_discards_the_median_but_pause_preserves_the_norm(self):
        self.tick(10, timing(220, 10))
        self.tick(70, timing(None, 70))
        self.tick(130, timing(40, 130))
        self.assertEqual(latency.metrics(self.h[E1], 130)["rtt"], 40)
        self.h[E1]["norm_tcp"] = [47]
        self.tick(140, timing(40, 130), enabled=False)
        self.assertEqual(latency.norm(self.h[E1]), 47)
        self.assertIsNone(latency.metrics(self.h[E1], 140)["rtt"])

    def test_old_norm_is_ignored_and_push_keeps_unit_in_both_languages(self):
        self.grp["rules"] = [rule("x_norm", samples=1, then="push")]
        self.h[E1] = health.from_snapshot({"state": "ok", "norm_rtt": [1], "last_rtt": 999}, 100)
        for t in range(100, 3700, 60):
            self.assertFalse(self.tick(t, timing(30, t), route=10))
        ev = self.tick(3700, timing(120, 3700), route=10)[0]
        self.assertEqual((ev["kind"], ev["unit"], ev["value"]), ("exit_rule_push", "x_norm", 4))
        for lang in ("ru", "en"):
            said = live._metric(ev, lang)
            self.assertIn("TCP", said)
            self.assertIn("×4", said)
            self.assertNotIn(" ms", said)
            self.assertNotIn(" мс", said)
        self.assertEqual(self.h[E1]["norm_tcp"], [30])
        self.tick(3760, timing(120, 3760, "new"))
        self.assertIsNone(latency.norm(self.h[E1]))

    def test_switch_to_tcp_releases_old_auto_rtt_hits_even_without_a_tcp_target(self):
        P.apply_preset(self.grp, "standard")
        for kind, action, old in (("awg", "degraded", "degraded"), ("xray", "remove", "off"),
                                  ("xray", "standby", "standby")):
            with self.subTest(kind=kind, action=action):
                self.grp["rules"][0]["then"] = action
                hit = {"active": True, "then": action, "since": 800, "pushed_at": 900,
                       "info": {"metric": "rtt", "unit": "x_norm", "value": 3}}
                rec = {"state": old, "reasons": ["rule:r-rtt"], "norm_rtt": [20], "rules": {"r-rtt": hit}}
                self.h = {E1: health.from_snapshot(rec, 1000)}
                self.h, _ = health.evaluate(self.h, {E1: {"kind": kind}}, self.policy, {"mono": 1000}, 1000)
                self.assertEqual(self.h[E1]["state"], old)  # legacy consumer still uses route RTT
                self.tick(1010, {"target": None}, kind=kind)
                saved = health.snapshot(self.h[E1])
                self.assertEqual((saved["state"], saved["reasons"], saved["norm_rtt"]), ("ok", [], [20]))
                self.assertEqual(saved["rules"]["r-rtt"], dict(hit, active=False))
                self.assertTrue(hit["active"])

    def test_rtt_migration_keeps_manual_tcp_and_unrelated_reasons(self):
        for manual, info in ((True, {"metric": "rtt"}), (False, {"metric": "rtt", "rtt_kind": "tcp"}),
                             (False, {"metric": "loss"})):
            with self.subTest(manual=manual, info=info):
                self.grp["rules"][0]["back"]["manual"] = manual
                hit = {"active": True, "then": "degraded", "info": info}
                rec = {"state": "off", "reasons": ["dead", "rule:r-tcp"], "rules": {"r-tcp": hit}}
                self.h = {E1: health.from_snapshot(rec, 1000)}
                self.tick(1000, {"target": None}, probes=[])
                self.assertEqual(self.h[E1]["reasons"], ["dead", "rule:r-tcp"])

    def test_old_rtt_hit_restarts_the_hold_with_real_tcp_samples_only(self):
        hit = {"active": True, "then": "degraded", "info": {"metric": "rtt"}}
        rec = {"state": "off", "reasons": ["dead", "rule:r-tcp"], "rules": {"r-tcp": hit}}
        self.h[E1] = health.from_snapshot(rec, 1000)
        self.tick(1000, timing(140, 1000), probes=[])
        self.assertEqual(self.h[E1]["reasons"], ["dead"])
        self.tick(1060, timing(150, 1060), probes=[])
        self.assertEqual(self.h[E1]["reasons"], ["dead", "rule:r-tcp"])
        self.assertEqual(self.h[E1]["rules"]["r-tcp"]["info"]["rtt_kind"], "tcp")

    def test_http_failure_wins_over_a_working_tcp_port(self):
        for t in range(100, 230, 10):
            self.tick(t, timing(10, t), route=None, ok=False)
        self.assertEqual(self.h[E1]["state"], "off")
        self.assertIn("dead", self.h[E1]["reasons"])
        self.assertEqual(len(self.h[E1]["samples"]), 13)

    def test_only_new_tcp_samples_count_even_without_new_http(self):
        self.tick(100, timing(140, 100))
        self.assertEqual(self.tick(160, timing(150, 160), probes=[])[0]["kind"], "exit_degraded")
        self.assertEqual(len(self.h[E1]["samples"]), 1)

    def test_unmeasured_udp_or_stale_tcp_keeps_pins_and_fails_over_if_down(self):
        states = {E1: "ok", E2: "ok"}
        ds = {"main": devs(20)}
        m = {E1: {"rtt_kind": "tcp", "rtt": 25}, E2: {"rtt_kind": "tcp", "rtt": 180}}
        dec = assign.assign(ds, states, self.policy, {}, m, {}, 10)
        self.assertEqual(set(pins_of(dec).values()), {E1})
        self.grp["night_rebalance"] = {"enabled": True, "at": "04:00"}
        for t, src in enumerate(("http", None, "route"), 1):
            m = {E1: {"rtt_kind": src, "rtt": 950, "x_norm": 5}, E2: {"rtt_kind": "tcp", "rtt": 15, "x_norm": 1}}
            self.assertTrue(assign.rows(self.tier, states, m)["nodata"])
            self.assertFalse(assign.relative_better(E1, E2, states, self.tier, m))
            dec = assign.assign(ds, states, self.policy, dec, m, {"local": (str(t), "04:00")}, 60*t)
            self.assertFalse(dec["moves"])
            self.assertEqual(dec["gw_all_exit"], E1)
        dec = assign.assign(ds, {E1: "off", E2: "ok"}, self.policy, dec, m, {}, 240)
        self.assertEqual(set(pins_of(dec).values()), {E2})

    def test_smart_switch_needs_three_distinct_pairs(self):
        ds, st = {"main": devs(2)}, {E1: "ok", E2: "ok"}
        def series(ts, reverse=False):
            return {E1: {"rtt_kind": "tcp", "rtt": 220 if reverse else 30, "rtt_ts": ts},
                    E2: {"rtt_kind": "tcp", "rtt": 20 if reverse else 150, "rtt_ts": ts}}
        d = assign.assign(ds, st, self.policy, {}, series(0), {}, 0)
        for now in range(60, 180, 10):
            d = assign.assign(ds, st, self.policy, d, series(60 if now < 120 else 120, True), {}, now)
            self.assertFalse(d["moves"])
        d = assign.assign(ds, st, self.policy, d, series(180, True), {}, 180)
        self.assertEqual(set(pins_of(d).values()), {E2})

    def test_skewed_pairs_require_both_servers_to_advance(self):
        ds, st = {"main": devs(2)}, {E1: "ok", E2: "ok"}
        def series(a, b, reverse=True):
            return {E1: {"rtt_kind": "tcp", "rtt": 220 if reverse else 30, "rtt_ts": a},
                    E2: {"rtt_kind": "tcp", "rtt": 20 if reverse else 150, "rtt_ts": b}}
        d = assign.assign(ds, st, self.policy, {}, series(0, 0, False), {}, 0)
        for a, b in [(60, 80), (120, 80), (120, 140), (180, 140)]:
            d = assign.assign(ds, st, self.policy, d, series(a, b), {}, max(a, b))
            self.assertFalse(d["moves"])
        d = assign.assign(ds, st, self.policy, d, series(180, 200), {}, 200)
        self.assertEqual(set(pins_of(d).values()), {E2})

    def test_no_duplicate_or_gap_while_sampler_is_starting(self):
        pr = {"pool": [row(E1)], "probed": {}, "tcp": {E1: (123, 55)}}
        recs = {E1: {"alive": True}}
        h = health.fresh(55)
        for now, measurements, expected in [(55, pr["tcp"], 123), (65, {}, 123), (75, {E1: (None, 75)}, None)]:
            latency.update(recs, dict(pr, tcp=measurements), set(), now)
            win = recs[E1]["latency"]
            self.assertEqual(latency.observe(h, win, now), now == 55)
            self.assertEqual(latency.metrics(h, now)["rtt"], expected)
            self.assertEqual(h["tcp"]["samples"], [123])

    def test_recovery_of_one_role_with_a_late_exit(self):
        pr = {"pool": [row(E1), dict(row(E2), role="ru")], "probed": {}, "tcp": {E1: (12, 55), E2: (15, 55)}}
        recs = {E1: {"alive": True}, E2: {"alive": True}}
        latency.update(recs, pr, set(), 55)
        recs[E2]["alive"] = False
        latency.update(recs, pr, set(), 65, reset={E2})
        recs[E2]["alive"] = True
        latency.update(recs, pr, set(), 75)
        self.assertEqual(latency.view(recs[E1], 75, 600, None)["tcp_ms"], 12)
        self.assertIsNone(latency.view(recs[E2], 75, 600, None)["tcp_ms"])
        pr["tcp"][E2] = (21, 115)
        latency.update(recs, pr, set(), 115)
        self.assertEqual(latency.view(recs[E2], 115, 600, None)["tcp_ms"], 21)

    def test_pre_update_live_queue_does_not_relabel_route_as_tcp(self):
        rows = [{"id": E1, "rtt_rank_ms": None}, {"id": E2, "rtt_rank_ms": 77}]
        ranks = assign.rows(self.tier, {E1: "ok", E2: "ok"},
                            {E1: {"rtt": 230, "rtt_kind": "tcp"}, E2: {"rtt": 77, "rtt_kind": "tcp"}})
        current = live.ranks_view({self.tier["id"]: ranks})
        self.assertEqual(current[self.tier["id"]]["rtt_kind"], "tcp")
        new = cli_policy.queue_rows(rows, self.policy, {"main": current})
        self.assertEqual([ms for _, _, ms in new], [77, 230])
        del current[self.tier["id"]]["rtt_kind"]
        old = cli_policy.queue_rows(rows, self.policy, {"main": current})
        self.assertEqual([ms for _, _, ms in old], [None, None])
        old_rule = policy_ops._rules_on({"rules": {"r": {"active": True, "info": {"metric": "rtt", "value": 400}}}})
        self.assertEqual(old_rule[0]["rtt_kind"], "route")

    def test_old_live_rank_cannot_override_a_changed_path(self):
        rows = [{"id": E1, "rtt_rank_ms": None, "tcp_ms": None}, {"id": E2, "rtt_rank_ms": 77, "tcp_ms": 77}]
        ranks = assign.rows(self.tier, {E1: "ok", E2: "ok"},
                            {E1: {"rtt": 230, "rtt_kind": "tcp"}, E2: {"rtt": 77, "rtt_kind": "tcp"}})
        ranks = live.ranks_view({self.tier["id"]: ranks})
        result = cli_policy.queue_rows(rows, self.policy, {"main": ranks})
        self.assertEqual([(r["id"], ms) for r, _, ms in result], [(E1, None), (E2, None)])

    def test_mixed_any_on_udp_still_needs_consecutive_samples(self):
        side = self.grp["rules"][0]["when"]
        side["match"] = "any"
        side["conds"].append(P._cond("traffic", ">", 1, "gb_day"))
        for t, traffic in enumerate([3, 0, 4], 1):
            self.assertFalse(self.tick(t, {}, route=900, traffic={"day_gb": traffic}))
        ev = self.tick(4, {}, route=900, traffic={"day_gb": 3})[0]
        self.assertEqual((ev["metric"], ev["value"]), ("traffic", 3))
        self.assertIsNone(ev.get("rtt_kind"))

    def test_ai_uses_only_live_tcp_and_independent_path_failures(self):
        from kaskad.panel import ai_api
        rec = {"state": "ok", "last_rtt": 900, "norm_rtt": [8]}
        snap = {"at": 1000, "exits": {E1: rec}}
        with patch.object(exits, "load_snapshot", return_value=snap), patch.object(ai_api.time, "time", return_value=1000), \
                patch.object(ai_api.providers, "_iter_state_exits", return_value=[(E1, {"ping": 999})]), \
                patch.object(ai_api.state, "load", return_value={}):
            for lang in ("ru", "en"):
                rec.pop("h_win", None)
                self.assertEqual(ai_api._build_smart_chips(lang)[0]["kind"], "normal")
                rec.update(tcp_target="a", h_win={"tcp": {"ts": 999, "ms": 182, "samples": [182]}})
                self.assertIn("TCP", ai_api._build_smart_chips(lang)[0]["label"])
                rec["h_win"]["tcp"]["ts"] = 500
                self.assertEqual(ai_api._build_smart_chips(lang)[0]["kind"], "normal")
                rec["h_win"]["samples"] = [[1, False, None], [2, True, 140]]
                chip = ai_api._build_smart_chips(lang)[0]
                self.assertEqual(chip["kind"], "warn")
                self.assertNotIn("TCP", chip["label"])
                with patch.object(ai_api.time, "time", return_value=1001 + live.STALE):
                    rec["h_win"]["tcp"]["ts"] = 1000
                    self.assertEqual(ai_api._build_smart_chips(lang)[0]["kind"], "normal")

    def test_compact_ai_inventory_retains_both_sources_and_group_membership(self):
        from kaskad.ai import dispatcher
        row = dict(id=E1, group="main", tier="t2", health="ok", rtt_rank_ms=None, http_rank_ms=157,
                   udp_transport=True, rank_loss_pct=3)
        result = json.loads(dispatcher._tool_context("exits_list", {"exits": [dict(row, other="x" * 6550)]}))
        self.assertEqual(result["exits"], [row])

    def test_large_pool_drains_between_polls_without_extra_workers(self):
        sampler = latency.Sampler()
        pool = [row(str(i), "server-%d.example" % i) for i in range(48)]
        with patch.object(latency.threading, "Thread") as th, patch.object(latency, "connect_ms", return_value=13) as conn:
            self.assertFalse(sampler.poll(pool, set()))
            self.assertEqual(th.call_count, latency.MAX_ACTIVE)
            disabled = next(e["id"] for e in pool if latency.endpoint(e) in sampler.pending)
            sampler.poll(pool, {disabled})
            for args, kw in th.call_args_list:
                kw["target"](*kw["args"])
            ready = sampler.poll(pool, {disabled})
            self.assertEqual((conn.call_count, len(ready)), (47, 47))
            self.assertNotIn(disabled, ready)
            self.assertFalse(sampler.active)

    def test_bot_uses_tcp_and_keeps_current_during_missing_measurements(self):
        pool = [dict(row(E1), index=1), dict(row(E2), index=2)]
        d = {"states": {E1: "ok", E2: "ok"},
             "exit_metrics": {E1: {"rtt": 80, "rtt_kind": "tcp"}, E2: {"rtt": 12, "rtt_kind": "tcp"}}}
        # Keep the fixture independent of the host's protected or empty egress configuration.
        with patch.object(tgproxy, "indexes", return_value={"indexes": [1, 2]}), \
                patch.object(tgproxy, "configured_indexes", return_value=frozenset({1, 2})), \
                patch.object(collect, "MEM", collect.Mem()):
            self.assertEqual(collect._bot_target({}, d, pool), "out_2")
            collect.MEM.bot["target"] = "out_2"
            d["exit_metrics"][E2] = {"rtt": 888, "rtt_kind": "http"}
            self.assertEqual(collect._bot_target({}, d, pool), "out_2")
            d["exit_metrics"][E2] = {"rtt": None, "rtt_kind": None}
            self.assertEqual(collect._bot_target({}, d, pool), "out_2")
            d["states"][E2] = "off"
            self.assertEqual(collect._bot_target({}, d, pool), "out_1")

    def test_stale_tcp_record_cannot_turn_into_a_udp_measurement(self):
        h = health.fresh(100)
        win = timing(75, 100, latency.identity(row()))
        self.assertTrue(latency.observe(h, win, 100))
        for changed in ({"kind": "awg"}, {"kind": "xray", "proto": "hysteria2"}, row(network="quic"), row(host="new.example")):
            self.assertIsNone(latency.metrics(h, 101, changed)["rtt"])
            self.assertIsNone(latency.view({"latency": win}, 101, 600, 40, changed)["tcp_ms"])
        for ts in (100, 160):
            self.assertFalse(self.tick(ts, timing(300, ts), kind="awg"))

    def test_transport_and_address_family(self):
        tt = {"kind": "xray", "proto": "trusttunnel", "tt_protocol": "http2", "tt_eps": [("example.org", 8443)]}
        self.assertEqual(latency.endpoint(tt), ("example.org", 8443))
        self.assertIsNone(latency.endpoint(dict(tt, tt_protocol="http3")))
        self.assertIsNone(latency.endpoint(dict(tt, tt_eps=[("x", 1), ("y", 2)])))
        self.assertIsNone(latency.endpoint(dict(row(), outbound={"protocol": "hysteria"})))
        self.assertIsNone(latency.endpoint(row(network="kcp")))
        self.assertNotEqual(latency.identity(row(host="8.8.8.8")), latency.identity(row(host="1.1.1.1")))
        for family, ip in ((socket.AF_INET, "1.1.1.1"), (socket.AF_INET6, "2606:4700:4700::1111")):
            addr = (ip, 443) if family == socket.AF_INET else (ip, 443, 0, 0)
            with patch.object(socket, "getaddrinfo", return_value=[(family, 1, 6, "", addr)]), \
                    patch.object(socket, "socket") as ctor, patch.object(latency.time, "monotonic", side_effect=[1, 1.018]):
                self.assertEqual(latency.connect_ms((ip, 443)), 18)
                ctor.return_value.__enter__.return_value.connect.assert_called_once_with(addr)

    @unittest.skipUnless(shutil.which("bash"), "needs bash")
    def test_ssh_menu_avoids_tcp_for_udp_and_unwraps_ipv6(self):
        menu = (ROOT / "install.sh").read_text().split("_egr_measure() {", 1)[1]
        # Run the transport selector only. All probes are stubbed.
        sel = menu.split('i=$((i+1)); hp="$host";', 1)[1].split("done < <", 1)[0]
        code = r'''
egress_key_ping() { printf 'tcp %s %s' "$1" "$2"; }
awg_ping_ms() { printf 'icmp %s' "$1"; }
i=1
while read -r sec net host; do
    hp="$host"
''' + sel + '''
    printf '%s\\n' "${EGR_PING[1]}"
done
'''
        cases = 'hy2 udp x:1\ntt h3 x:1\ntls quic x:1\ntls tcp [2001:db8::2]:443\namnezia-2 udp [2001:db8::1]:42\n'
        got = subprocess.run(["bash", "-c", code], input=cases, universal_newlines=True, check=True,
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.assertEqual(got.stdout.splitlines(), ["—", "—", "—", "tcp 2001:db8::2 443", "icmp 2001:db8::1"])


class CollectorRoundTest(test_collect_s1.S1World):
    def test_path_change_hides_the_previous_tcp_in_all_snapshot_readers(self):
        self.round()
        snap = exits.load_snapshot()
        entry = next(e for e in exits.pool(None) if e["id"] == self.vid)
        cfg = Path(xray.config_path())
        self.assertIn(Path(self.root).resolve(), cfg.resolve().parents)
        ts = self.now - 1

        def source(ip):
            ob = dict(entry["outbound"], tag=exits.tag(self.vid), sendThrough=ip)
            cfg.write_text(json.dumps({"outbounds": [ob]}))

        source("192.0.2.10")
        target = latency.identity(entry)
        snap["exits"][self.vid].update(alive=True, state="ok", latency=dict(timing(23, ts, target), http_ms=71, http_ts=ts),
                                      tcp_target=target, norm_tcp=[25], h_win={"tcp": {"ts": ts, "ms": 23, "samples": [23]}})
        st = state.load()
        with patch.object(exits, "load_snapshot", return_value=snap), patch.object(policy_ops.time, "time", return_value=self.now), \
                patch.object(live, "read", return_value=({}, 1)):
            for ip, want in (("192.0.2.10", 23), ("192.0.2.111", None)):
                source(ip)
                rc, result, _ = self.run_json("gw", "exits")
                self.assertEqual(rc, 0)
                item = next(r for r in result["exits"] if r["id"] == self.vid)
                self.assertEqual((item["tcp_ms"], item["rtt_rank_ms"], item["http_ms"], item["rtt_norm"]),
                                 (want, want, 71 if want else None, 25 if want else None))
                self.assertEqual("TCP 23" in self.ok("gw", "exits")[0], bool(want))
                preview = collect._metrics_of(st, policy_ops._snap_health(snap), policy_ops.pool_rows(), now=self.now)
                self.assertEqual(preview[self.vid]["rtt"], want)
                for pool in ([entry], None):
                    decision = exits.decision(st, snap=snap, pool_exits=pool)
                    self.assertEqual(decision["exit_metrics"][self.vid]["rtt"], want)

    def test_network_recovery_does_not_replay_a_cached_tcp_hit(self):
        pol = collect._policy(state.load(), exits.pool(None))
        P.group_of(pol, self.vid)["rules"] = [rule(samples=2)]
        probe = collect.probe_round
        start, readings = self.now, {}

        def fake_round(*args, **kwargs):
            pr = probe(*args, **kwargs)
            if self.now - start in (20, 80, 140):
                readings[self.vid] = (155, self.now)
            pr["tcp"] = dict(readings)  # the same cached result for a full minute
            return pr

        with patch.object(collect, "probe_round", fake_round), patch.object(collect, "_policy", return_value=pol):
            for t in range(10, 141, 10):
                self.w.net_up = t != 30
                self.w.curl.observatory = {"gx-" + self.vid: self.w.net_up}
                if self.w.net_up:
                    self.w.curl.legs_ok.add("kawg2")
                else:
                    self.w.curl.legs_ok.discard("kawg2")
                self.round()
                self.assertEqual(collect.MEM.node["offline"], t == 30)
                if 40 <= t < 80:
                    self.assertIsNone(collect.MEM.decision["exit_metrics"][self.vid]["rtt"])
                self.assertEqual(collect.MEM.health[self.vid]["state"], "ok" if t < 140 else "degraded")
        ev = [e for e in self.events() if e["kind"] == "exit_degraded"]
        self.assertEqual([(e["ts"] - start, e["args"]["rtt_kind"]) for e in ev], [(140, "tcp")])

    def test_cli_does_not_restore_latency_or_rank_while_the_collector_is_stale(self):
        self.round()
        snap = exits.load_snapshot()
        rec = snap["exits"][self.vid]
        ts = self.now - 70
        target = latency.identity(next(e for e in exits.pool(None) if e["id"] == self.vid))
        rec.update(latency=dict(timing(23, ts, target), http_ms=71, http_ts=ts, http_samples=[71]), tcp_target=target,
                   norm_tcp=[25], h_win={"tcp": {"ts": ts, "ms": 23, "samples": [23]}, "samples": [[ts, 1, 71]]})
        metrics = {self.vid: {"ts": ts, "rtt_ms": 85, "loss_pct": 0}}
        with patch.object(exits, "load_snapshot", return_value=snap), patch.object(policy_ops.time, "time", return_value=self.now), \
                patch.object(policy_ops, "_last_metrics", return_value=(metrics, {})):
            for age in (70, None, live.STALE):
                with self.subTest(age=age), patch.object(live, "read", return_value=({}, age)):
                    rc, result, err = self.run_json("gw", "exits")
                    self.assertEqual(rc, 0, err)
                    item = next(r for r in result["exits"] if r["id"] == self.vid)
                    self.assertEqual((item["last_check_ts"], item["rtt_norm"]), (ts, 25))
                    fields = ("tcp_ms", "http_ms", "route_ms", "rtt_ms", "rtt_kind", "rtt_rank_ms",
                              "http_rank_ms", "rank_loss_pct")
                    expected = (23, 71, 85, 23, "tcp", 23, 71, 0) if live.fresh(age) else (None,) * len(fields)
                    self.assertEqual(tuple(item[k] for k in fields), expected)
                    for command in ("exits", "groups"):
                        text, _ = self.ok("gw", command)
                        # Exit diagnostics show both. The mixed group, even before live ranks arrive, shows HTTP.
                        self.assertEqual("TCP 23" in text, live.fresh(age) and command == "exits", text)
                        self.assertEqual("HTTP 71" in text, live.fresh(age), text)

    def test_real_ingestion_and_preview_agree_with_live_tcp_after_restart(self):
        probe = collect.probe_round
        def fake_round(*args, **kwargs):
            pr = probe(*args, **kwargs)
            pr["tcp"] = {self.vid: (21, self.now), self.aid: (1, self.now)}
            pr["probed"][self.vid]["rtt"] = 850
            return pr
        with patch.object(collect, "probe_round", fake_round):
            self.round()
            self.round(60)
            with patch.object(collect, "MEM", collect.Mem()):
                self.round(60)
                snap = exits.load_snapshot()
                actual = collect.MEM.decision["exit_metrics"]
                self.assertEqual(actual[self.vid]["rtt"], 21)
                self.assertIsNone(actual[self.aid]["rtt"])
                self.assertEqual(snap["exits"][self.vid]["h_win"]["tcp"]["samples"], [21, 21, 21])
                st, pool = state.load(), policy_ops.pool_rows()
                preview = collect._metrics_of(st, policy_ops._snap_health(snap), pool, now=self.now)
                self.assertEqual(preview[self.vid]["rtt"], actual[self.vid]["rtt"])
                rows = policy_ops.exit_fields(st, [{"id": self.vid}, {"id": self.aid}], snap=snap, now=self.now)
                self.assertEqual((rows[0]["tcp_ms"], rows[0]["http_ms"], rows[0]["rtt_rank_ms"]), (21, 850, 21))
                self.assertIsNone(rows[1]["tcp_ms"])
                for lang in ("ru", "en"):
                    self.assertIn("TCP 21", latency.text(rows[0], lang))
                    self.assertIn("HTTP 850", latency.text(rows[0], lang))
