"""HTTP ranking of UDP groups and preservation of TCP-only decisions."""
import unittest
from unittest.mock import patch

from kaskad import state
from kaskad.gw import assign, cli_policy, collect, exits, latency, live, policy as P, policy_ops, tgproxy
from tests.gw import test_collect_s1
from tests.gw.test_assign import E1, E2, E3, E4, E5, devs, doc, pins_of
from tests.gw.test_exit_latency import row


def measured(http, tcp=None, at=1, udp=False):
    return dict(udp=udp, kind="awg" if udp else "xray", http_rank_ms=http, http_ts=at, http_ttl=360,
                rtt=tcp, rtt_kind="tcp" if tcp else None, rtt_ts=at if tcp else None)


class GroupSourceTest(unittest.TestCase):
    def setUp(self):
        self.pol = doc([E1, E2])
        self.group = self.pol["groups"][0]
        self.tier = self.group["tiers"][0]
        self.tier["method"] = "best_rtt"
        self.ds = {"main": devs(25)}
        self.states = {E1: "ok", E2: "ok"}

    def test_explicit_usable_exit_precedes_the_previous_auto_pin(self):
        auto = {"pins": {"phone": {"exit": E1}}, "steps": {"phone": "exit"}}
        dec = {"states": self.states, "groups": {"main": auto}, "policy": self.pol}
        route = {"via": "exit:" + E2}
        def via():
            return exits._step_of({}, {"id": "phone"}, route, dec, "main", self.group, E2, False)[1]
        for status in ("ok", "degraded"):
            self.states[E2] = status
            self.assertEqual(via(), E2)
        self.states[E2] = "off"
        self.assertEqual(via(), E1)

    def test_two_levels_four_awg_two_tcp_each_as_in_groups(self):
        ids = ["e-%010d" % n for n in range(12)]
        pol = doc(ids[:6], ids[6:])
        ts = pol["groups"][0]["tiers"]
        for t in ts:
            t.update(method="best_rtt")
        states = dict.fromkeys(ids, "ok")
        values = [80, 115, 210, 315, 230, 330, 450, 490, 240, 190, 60, 240]
        m = {e: measured(values[i], None if i % 6 < 4 else 5, udp=i % 6 < 4) for i, e in enumerate(ids)}
        d = assign.assign(self.ds, states, pol, {}, m, {}, 1)
        ranks = live.ranks_view(d["groups"]["main"]["ranks"])
        self.assertEqual([r["rtt_kind"] for r in ranks.values()], ["http", "http"])
        for t, winner in zip(ts, (ids[0], ids[10])):
            r = ranks[t["id"]]
            self.assertFalse(r["nodata"])
            self.assertEqual(r["rows"][0], [dict(id=winner, share=1, v=m[winner]["http_rank_ms"])])
            self.assertEqual({x["id"]: x["v"] for line in r["rows"] for x in line},
                             {e: m[e]["http_rank_ms"] for e in t["exits"]})
        self.assertEqual(set(pins_of(d).values()), {ids[0]})
        self.assertEqual(d["gw_all_exit"], ids[0])
        self.assertEqual(assign.pick_new("new", "main", states, pol, m), ids[0])
        states.update(dict.fromkeys(ids[:6], "off"))
        self.assertEqual(assign.pick_new("new", "main", states, pol, m), ids[10])
        self.assertEqual(m[ids[10]]["rtt"], 5)  # TCP consumer unchanged
        self.assertIsNone(m[ids[0]]["rtt"])

    def test_cli_never_reuses_tcp_order_after_adding_a_udp_reserve(self):
        pol = doc([E1, E2], [E3])
        primary = pol["groups"][0]["tiers"][0]
        primary["method"] = "best_rtt"
        rows = [dict(id=e, health="ok", udp_transport=e == E3, tcp_ms=ms, rtt_rank_ms=ms, http_rank_ms=80)
                for e, ms in [(E1, 120), (E2, 35), (E3, None)]]
        old = assign.rows(primary, self.states, {E1: measured(80, 120), E2: measured(80, 35)})
        ranks = {"main": {primary["id"]: old}}
        queue = cli_policy.queue_rows(rows, pol, ranks)
        self.assertEqual([(r.get("rank_kind"), pos, ms) for r, pos, ms in queue[:2]], [("http", None, None)] * 2)
        rows[2]["health"] = "off"
        self.assertEqual([ms for _, _, ms in cli_policy.queue_rows(rows, pol, ranks)[:2]], [35, 120])

    def test_group_scope_offline_udp_and_independent_tcp_group(self):
        self.group["tiers"].append(P.default_tier("backup", [E3]))
        another = doc([E4, E5])["groups"][0]
        another.update(id="other")
        another["tiers"][0]["method"] = "best_rtt"
        self.pol["groups"].append(another)
        m = {E1: measured(250, 5), E2: measured(50, 90), E3: measured(200, udp=True),
             E4: measured(250, 5), E5: measured(50, 90)}
        st = dict.fromkeys(m, "ok")
        for status, winner in (("ok", E2), ("off", E1)):
            st[E3] = status
            self.assertEqual(assign.pick_new("x", "main", st, self.pol, m), winner)
            self.assertEqual(assign.pick_new("x", "other", st, self.pol, m), E4)
        m[E1]["rtt"] = None
        self.assertTrue(assign.rows(self.tier, st, m)["nodata"])

    def test_udp_only_loss_tolerance_missing_and_manual(self):
        m = {E1: measured(50, udp=True), E2: measured(62, udp=True)}
        def ranks():
            return assign.rows(self.tier, self.states, m)
        self.assertEqual([x["share"] for x in ranks()["rows"][0]], [.5, .5])
        m[E1]["loss"], m[E2]["loss"] = 20, 0
        self.assertEqual(ranks()["rows"][0][0]["id"], E2)
        m[E1]["http_rank_ms"] = None
        self.assertTrue(ranks()["nodata"])
        self.assertEqual([x["share"] for x in ranks()["rows"][0]], [.5, .5])
        self.tier["order"] = "manual"
        self.assertEqual(ranks()["by"], "manual")
        self.assertEqual(assign.pick_new("x", "main", self.states, self.pol, m), E1)

    def test_node_uses_http_even_when_new_devices_are_spread_evenly(self):
        m = {E1: measured(320, 10), E2: measured(60, udp=True)}
        self.tier["method"] = "even"
        d = assign.assign(self.ds, self.states, self.pol, {}, m, {}, 1)
        self.assertEqual(d["gw_all_exit"], E2)
        self.assertEqual(d["groups"]["main"]["ranks"]["t1"]["by"], "even")
        self.assertEqual(set(pins_of(d).values()), {E1, E2})
        m[E2]["http_rank_ms"] = None
        self.assertEqual(assign.assign(self.ds, self.states, self.pol, d, m, {}, 5)["gw_all_exit"], E2)

    def test_bot_proxy_matches_transport_and_holds_current_on_stale_http(self):
        pool = [dict(row(E1), index=1), dict(id=E2, kind="awg", index=2)]
        m = {E1: measured(330, 12), E2: measured(70, udp=True)}
        d = {"states": self.states, "exit_metrics": m}
        with patch.object(tgproxy, "indexes", return_value={"indexes": [1, 2]}), \
                patch.object(tgproxy, "configured_indexes", return_value={1, 2}), \
                patch.object(collect, "_now", return_value=350), patch.object(collect, "MEM", collect.Mem()):
            self.assertEqual(collect._bot_target({}, d, pool), "out_2")
            collect.MEM.bot["target"] = "out_2"
            m[E1].update(http_rank_ms=15, http_ttl=120)
            self.assertEqual(collect._bot_target({}, d, pool), "out_2")
            m[E1]["http_ts"] = 349
            self.assertEqual(collect._bot_target({}, d, pool), "out_1")
            m[E1]["http_rank_ms"] = None
            self.assertEqual(collect._bot_target({}, d, pool), "out_2")
            self.states[E2] = "off"
            self.assertEqual(collect._bot_target({}, d, pool), "out_1")

    def test_smart_move_needs_distinct_http_pairs_not_tcp_ticks(self):
        m = {E1: measured(60, 20), E2: measured(340, udp=True)}
        d = assign.assign(self.ds, self.states, self.pol, {}, m, {}, 1)
        for at in (180, 240, 360, 420, 480, 540):
            m = {E1: measured(300, 20, at), E2: measured(60, at=at // 180 * 180, udp=True)}
            d = assign.assign(self.ds, self.states, self.pol, d, m, {}, at)
            self.assertEqual(set(pins_of(d).values()), {E2 if at == 540 else E1})

    def test_gap_keeps_the_pins_and_switch_of_source_restarts_the_hold(self):
        self.tier["exits"].append(E3)
        self.states[E3] = "off"
        m = {E1: measured(70, 20), E2: measured(240, 200), E3: measured(370, udp=True)}
        d = assign.assign(self.ds, self.states, self.pol, {}, m, {}, 1)
        for at in (60, 120, 180, 240, 300, 360, 420):
            self.states[E3] = "ok" if at >= 180 else "off"
            m = {E1: measured(300, 200, at), E2: measured(60, 20, at),
                 E3: measured(None if at == 240 else 370, at=at, udp=True)}
            d = assign.assign(self.ds, self.states, self.pol, d, m, {}, at)
            self.assertEqual(set(pins_of(d).values()), {E2 if at == 420 else E1})
            if at == 240:
                self.assertTrue(d["groups"]["main"]["ranks"]["t1"]["nodata"])
                self.assertEqual(d["gw_all_exit"], E2)

    def test_domestic_probe_set_does_not_treat_connect_as_http(self):
        self.group["checks"] = {"targets": "ru"}
        m = {E1: measured(300, 20), E2: measured(60, udp=True)}
        d = assign.assign(self.ds, self.states, self.pol, {}, m, {}, 1)
        r = d["groups"]["main"]["ranks"]["t1"]
        self.assertTrue(r["nodata"])
        self.assertEqual(r["rtt_kind"], "tcp")

    def test_awg_cadence_keeps_a_real_sample_but_never_relabels_a_connection(self):
        e = {"id": E1, "kind":  "awg"}
        rec = {"alive": True}
        def tick(now, plan):
            pr = {"pool": [e], "plan": plan, "probed": {E1: {"rtt": 150, "alive": True}}}
            latency.update({E1: rec}, pr, set(), now)
            return latency.metrics(rec, now, e)["http_rank_ms"]
        self.assertIsNone(tick(1, {"conn": [E1]}))
        self.assertEqual(tick(2, {"http": [(E1, 1, "url")], "http_period": {E1: 360}}), 150)
        self.assertEqual(tick(360, {}), 150)
        self.assertIsNone(tick(425, {}))

    def test_transport_not_a_dial_failure(self):
        for e in (row(network="quic"), row(network="kcp"), {"kind": "awg"}, {"proto": "hysteria2"},
                  {"proto": exits.TT_PROTO, "tt_protocol": "http3"}):
            self.assertTrue(latency.udp_transport(e))
        for e in (row(), row(network="grpc"), {"proto": exits.TT_PROTO, "tt_protocol": "http2"}):
            self.assertFalse(latency.udp_transport(e))

    def test_distinct_samples_expiry_and_failure(self):
        e = row(E1)
        rec = {"alive": True}
        def tick(now, ts, value, alive=True):
            pr = {"pool": [e], "probed": {E1: dict(try_at=ts, rtt=value, alive=alive)}}
            latency.update({E1: rec}, pr, set(), now)
            return latency.metrics(rec, now, e)["http_rank_ms"]
        self.assertEqual(tick(10, 10, 200), 200)
        self.assertEqual(tick(20, 20, 100), 150)
        self.assertEqual(tick(21, 20, 100), 150)
        self.assertIsNone(latency.metrics(rec, 30, row(E1, "new.example"))["http_rank_ms"])
        self.assertIsNone(latency.metrics(rec, 141, e)["http_rank_ms"])
        self.assertEqual(tick(150, 150, 60), 60)
        self.assertIsNone(tick(160, 160, 10, False))
        self.assertEqual(tick(170, 170, 170), 170)


class CollectorIntegrationTest(test_collect_s1.S1World):
    def test_uncommitted_awg_probe_does_not_delay_the_first_http_sample(self):
        self.w.curl.legs_ok.add("kawg2")
        with patch.object(exits, "http_probe", side_effect=lambda marks, url: dict.fromkeys(marks, 65)) as http:
            with patch.object(state, "locked", side_effect=collect.LockedError("busy")):
                self.assertTrue(self.round().get("skipped"))
            self.assertEqual(http.call_count, 1)
            self.round()
            self.assertEqual(http.call_count, 2)
            self.assertEqual(exits.load_snapshot()["exits"][self.aid]["latency"]["http_samples"], [65])
            self.round()
            self.assertEqual(http.call_count, 2)

    def test_ordinary_probe_plan_live_snapshot_and_cli(self):
        st = state.load()
        pol = doc([self.vid, self.aid])
        pol["groups"][0]["tiers"][0]["method"] = "best_rtt"
        self.w.curl.legs_ok.add("kawg2")
        original = collect.probe_round

        def fake(*args, **kwargs):
            pr = original(*args, **kwargs)
            pr["tcp"] = {self.vid: (8, self.now)}
            pr["probed"][self.vid]["rtt"] = 310
            return pr

        def http(marks, url):
            return dict.fromkeys(marks, 65)

        with patch.object(collect, "probe_round", fake), patch.object(collect, "_policy", return_value=pol), \
                patch.object(exits, "http_probe", http):
            self.round()
            self.round()
            d = collect.MEM.decision
            snap = exits.load_snapshot()
            rank = live.ranks_view(d["groups"]["main"]["ranks"])
            self.assertEqual(rank["t1"]["rtt_kind"], "http")
            self.assertFalse(rank["t1"]["nodata"])
            self.assertEqual(d["gw_all_exit"], self.aid)
            self.assertEqual(d["exit_metrics"][self.vid]["rtt"], 8)
            preview = collect._metrics_of(st, policy_ops._snap_health(snap), policy_ops.pool_rows(), now=self.now)
            self.assertEqual(assign.pick_new("x", "main", d["states"], pol, preview), self.aid)
            entries = [{"id": self.vid, "kind": "xray"}, {"id": self.aid, "kind": "awg"}]
            with patch.object(live, "read", return_value=({}, 1)):
                fields = policy_ops.exit_fields(st, entries, snap=snap, now=self.now)
            pairs = cli_policy.queue_rows(fields, pol, {"main": rank})
            self.assertEqual([ms for _, _, ms in pairs], [65, 310])
            for item, tag, ms in pairs:
                self.assertIn("HTTP %s" % ms, cli_policy.exit_group_line(item, pol, tag, ms))
