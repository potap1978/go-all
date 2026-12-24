"""Regressions for 3.4.12 Wave 2 Track B (``w2-exits-mss-assign``):
- [С-4] ``exits.OUTBOUND_MSS == 1360`` so Xray TCP exits (VLESS, Trojan, VMess, Shadowsocks, SOCKS5, HTTP) fit a full
  1280 B inner AWG packet + TLS/Vision framing in one outer TCP segment (<= 1420 B outer IPv6) instead of splitting
  every 1280 B inner packet into two segments at ``tcpMaxSeg: 1000``.
- [С-5] ``assign.gw_all`` hysteresis (no single-tick ``gw-all`` flip on minor RTT jitter inside ``1.5x`` + ``+30 ms``)
  and active-download saturation anti-thrash (``latency.saturated`` from per-exit byte counter rates prevents 60 s
  ``best_rtt`` pin ping-ponging and ``gw-all`` flapping during sustained 100..280 Mbps streams while preserving fast
  failover on genuine packet loss or health degradation).
- [З-3] Immediate conntrack flush (``net.flush_devices``) and immediate ``maintenance`` eviction in ``exits.decision``
  on manual admin exit disable (``ops.exit_set(..., on=False)``, ``policy_ops.exit_enabled(..., False)``) or maintenance
  (``policy_ops.exit_manual(..., 'maintenance')``), plus Wave 3 ``ops.flush_moved_devices`` immediate conntrack flush on
  explicit admin route switches (``ops.device_route``, ``ops.user_route``, ``ops.default_route``, ``ops.cfg_set``,
  ``policy_ops.set_route``) and explicit group-delete / exit-move policy writes between healthy ``'ok'`` exits.
"""

import unittest
from unittest import mock

from kaskad import paths, state, util
from kaskad.gw import assign, exits, latency, model, net, ops, pins as PN, policy_ops, proxy_exit
from tests.fakes_gw import VLESS_A, VLESS_B, awg_line, write_pool
from tests.gw.test_assign import E1, E2, devs, doc, pins_of
from tests.gw.test_exit_latency import row
from tests.gwcase import GwCase


class OutboundMss1360Test(GwCase):

    def test_outbound_mss_1360_across_xray_tcp_exits_and_single_segment_fit(self):
        self.assertEqual(exits.OUTBOUND_MSS, 1360)
        # 1360 MSS -> <= 1400 B outer IPv4 / <= 1420 B outer IPv6, and >= 1348 B payload after 12 B TCP timestamps
        # (> 1280 B inner AWG MTU + ~32 B TLS/Vision framing).
        self.assertLessEqual(exits.OUTBOUND_MSS + 20 + 40, 1420)
        self.assertGreaterEqual(exits.OUTBOUND_MSS - 12, 1280 + 36)

        self.scenario(save=True)
        write_pool([
            VLESS_A,
            "trojan://secretpass@198.51.100.22:443?security=tls&sni=example.org#TrojanExit",
            "socks5://user:pass@198.51.100.23:1080#SocksExit",
            "http-proxy://user:pass@198.51.100.24:8080#HttpExit",
            "hy2://secret@198.51.100.25:8443/?sni=example.org#Hy2UdpExit",
            awg_line(2, endpoint="198.51.100.32:51820"),
        ])
        pool = exits.pool(self.w.runner)
        by_proto = dict((e.get("proto") or e.get("kind"), e) for e in pool)
        for proto in ("vless", "trojan", "socks5", "http"):
            so = by_proto[proto]["outbound"]["streamSettings"]["sockopt"]
            self.assertEqual(so.get("tcpMaxSeg"), 1360, proto)
        # Hysteria2 is UDP/QUIC (no tcpMaxSeg); AWG freedom leg keeps its own leg_mtu MSS
        hy2_so = (by_proto["hysteria2"]["outbound"].get("streamSettings") or {}).get("sockopt") or {}
        self.assertNotIn("tcpMaxSeg", hy2_so)
        self.assertEqual(by_proto["awg"]["outbound"]["streamSettings"]["sockopt"]["tcpMaxSeg"], 1160)
        self.assertEqual(proxy_exit.outbound("socks5://u:p@198.51.100.23:1080", "gx-s", exits.OUTBOUND_MSS)
                         ["streamSettings"]["sockopt"]["tcpMaxSeg"], 1360)


class GwAllHysteresisAndSaturationTest(unittest.TestCase):

    def test_gw_all_hysteresis_holds_against_minor_jitter_and_switches_when_decisively_better(self):
        pol = doc([E1, E2])
        pol["groups"][0]["tiers"][0].update(method="best_rtt", tolerance_ms=30, tolerance_pct=20)
        st = {E1: "ok", E2: "ok"}
        ds = {"main": devs(4)}

        # Initial decision: E1 (35 ms) beats E2 (70 ms)
        d0 = assign.assign(ds, st, pol, None,
                           {E1: {"kind": "xray", "rtt": 35, "rtt_kind": "http", "rtt_ts": 10},
                            E2: {"kind": "awg", "rtt": 70, "rtt_kind": "http", "rtt_ts": 10}}, {}, 10)
        self.assertEqual(d0["gw_all_exit"], E1)

        # Minor/moderate single-tick shift: E1 rises to 72 ms while E2 drops to 40 ms (72 - 40 = 32 >= 30,
        # so E1 leaves Row 1 of _ranked, YET 72 / 40 = 1.8x -> wait: test sub-threshold 68 ms vs 48 ms AND
        # 82 ms vs 50 ms where 82 > 50 + 30 = 80 so old _choose flipped immediately, while 82 < 50 * 1.5 + ... = 75?
        # Wait: 50 * 1.5 = 75, so at E1=74 vs E2=42: 74 - 42 = 32 > 30 (old _choose flipped!), 74 < 42 * 1.5 = 63?
        # Let's check E1=85 vs E2=52: 85 > 52 + 30 = 82 (old _choose flipped to E2!), while 85 < 52 * 1.5 = 78 is FALSE,
        # wait: 74 vs 43 -> 74 > 43 + 30 = 73 (old _choose flipped to E2!), while 43 * 1.5 = 64.5!
        # Let's pick E1=105 vs E2=72: 105 - 72 = 33 > 30 (and > 72*0.2=14.4), so old _choose put ONLY [E2] in Row 0
        # and flipped gw-all on 1 tick, whereas 105 < 72 * 1.5 (108.0), so hysteresis holds E1!)
        d1 = assign.assign(ds, st, pol, d0,
                           {E1: {"kind": "xray", "rtt": 105, "rtt_kind": "http", "rtt_ts": 20},
                            E2: {"kind": "awg", "rtt": 72, "rtt_kind": "http", "rtt_ts": 20}}, {}, 20)
        self.assertEqual(d1["gw_all_exit"], E1)

        # Same hold applies when tier method is "even" (where gw-all ranks by RTT)
        pol_even = doc([E1, E2])
        pol_even["groups"][0]["tiers"][0].update(method="even", tolerance_ms=30, tolerance_pct=20)
        de1 = assign.assign(ds, st, pol_even, d0,
                            {E1: {"kind": "xray", "rtt": 105, "rtt_kind": "http", "rtt_ts": 20},
                             E2: {"kind": "awg", "rtt": 72, "rtt_kind": "http", "rtt_ts": 20}}, {}, 20)
        self.assertEqual(de1["gw_all_exit"], E1)

        # Idle decisive degradation on E1 (180 ms vs 40 ms: >= 1.5x AND >= +30 ms, not saturated) -> gw-all switches
        d2 = assign.assign(ds, st, pol, d1,
                           {E1: {"kind": "xray", "rtt": 180, "rtt_kind": "http", "rtt_ts": 30},
                            E2: {"kind": "awg", "rtt": 40, "rtt_kind": "http", "rtt_ts": 30}}, {}, 30)
        self.assertEqual(d2["gw_all_exit"], E2)

        # Immediate failover when current gw-all exit degrades or goes off
        d3 = assign.assign(ds, {E1: "ok", E2: "degraded"}, pol, d2,
                           {E1: {"kind": "xray", "rtt": 60, "rtt_kind": "http", "rtt_ts": 40},
                            E2: {"kind": "awg", "rtt": 40, "rtt_kind": "http", "rtt_ts": 40}}, {}, 40)
        self.assertEqual(d3["gw_all_exit"], E1)

    def test_sustained_200mbps_download_does_not_flap_gw_all_or_thrash_best_rtt_pins(self):
        pol = doc([E1, E2])
        pol["groups"][0]["tiers"][0].update(method="best_rtt", tolerance_ms=30, tolerance_pct=20)
        states = {E1: "ok", E2: "ok"}
        ds = {"main": devs(8)}

        vless_e = row(E1)
        awg_e = {"id": E2, "kind": "awg"}
        pool = [vless_e, awg_e]

        # Subtest A: VLESS exit E1 carries 200 Mbps for 120s (http_rank_ms bloats 45 -> 190 ms, tcp_ms stays 28 ms)
        recs = {E1: {"alive": True}, E2: {"alive": True}}
        rx_bytes = 0
        dec = None
        for idx, now in enumerate(range(10, 140, 10)):
            saturated_now = idx >= 1
            if saturated_now:
                rx_bytes += 250 * 1000 * 1000       # +250 MB per 10s = 200 Mbps
            pr = {
                "pool": pool,
                "plan": {"http": [(E2, 0x102, "http://cp.cloudflare.com/generate_204")]},
                "probed": {
                    E1: {"alive": True, "rtt": 190 if saturated_now else 35, "try_at": now},
                    E2: {"alive": True, "rtt": 55 if saturated_now else 75, "try_at": now},
                },
                "tcp": {E1: (28, now)},
                "counters": {E1: (rx_bytes, 0), E2: (0, 0)},
                "obs_s": 10,
            }
            latency.update(recs, pr, set(), now)
            h1 = {"latency": recs[E1]["latency"], "tcp_target": recs[E1]["latency"]["target"],
                  "tcp": {"ms": 28, "ts": now, "samples": [28]}}
            h2 = {"latency": recs[E2]["latency"]}
            m = {
                E1: dict(kind="xray", loss=0.0, **latency.metrics(h1, now, vless_e)),
                E2: dict(kind="awg", loss=0.0, **latency.metrics(h2, now, awg_e)),
            }
            if saturated_now:
                self.assertTrue(m[E1].get("busy"))
            dec = assign.assign(ds, states, pol, dec, m, {}, now)
            self.assertEqual(dec["gw_all_exit"], E1, "gw-all flapped at t=%ds" % now)
            self.assertEqual(set(pins_of(dec).values()), {E1}, "best_rtt pins thrashed at t=%ds" % now)
            self.assertEqual(dec["moves"], [], "unexpected pin move at t=%ds" % now)

        # Subtest B: AWG 3.1 exit E2 carries 180 Mbps for 120s (http_rank_ms bloats 40 -> 195 ms, idle VLESS E1 is 55 ms)
        recs_b = {E1: {"alive": True}, E2: {"alive": True}}
        awg_bytes = 0
        dec_b = None
        for idx, now in enumerate(range(10, 140, 10)):
            saturated_now = idx >= 1
            if saturated_now:
                awg_bytes += 225 * 1000 * 1000      # +225 MB per 10s = 180 Mbps
            pr = {
                "pool": pool,
                "plan": {"http": [(E2, 0x102, "http://cp.cloudflare.com/generate_204")]},
                "probed": {
                    E1: {"alive": True, "rtt": 55 if saturated_now else 75, "try_at": now},
                    E2: {"alive": True, "rtt": 195 if saturated_now else 35, "try_at": now},
                },
                "tcp": {E1: (30, now)},
                "counters": {E1: (0, 0), E2: (awg_bytes, 0)},
                "obs_s": 10,
            }
            latency.update(recs_b, pr, set(), now)
            h1 = {"latency": recs_b[E1]["latency"], "tcp_target": recs_b[E1]["latency"]["target"],
                  "tcp": {"ms": 30, "ts": now, "samples": [30]}}
            h2 = {"latency": recs_b[E2]["latency"]}
            m = {
                E1: dict(kind="xray", loss=0.0, **latency.metrics(h1, now, vless_e)),
                E2: dict(kind="awg", loss=0.0, **latency.metrics(h2, now, awg_e)),
            }
            dec_b = assign.assign(ds, states, pol, dec_b, m, {}, now)
            self.assertEqual(dec_b["gw_all_exit"], E2, "AWG gw-all flapped at t=%ds" % now)
            self.assertEqual(set(pins_of(dec_b).values()), {E2}, "AWG best_rtt pins thrashed at t=%ds" % now)

        # Subtest C: If saturated exit E2 suffers genuine 20% packet loss, failover still fires!
        for idx, now in enumerate((200, 230, 260), 1):
            awg_bytes += 225 * 1000 * 1000
            pr = {
                "pool": pool,
                "plan": {"http": [(E2, 0x102, "http://cp.cloudflare.com/generate_204")]},
                "probed": {E1: {"alive": True, "rtt": 55, "try_at": now},
                           E2: {"alive": True, "rtt": 195, "try_at": now}},
                "tcp": {E1: (30, now)},
                "counters": {E1: (0, 0), E2: (awg_bytes, 0)},
                "obs_s": 10,
            }
            latency.update(recs_b, pr, set(), now)
            h1 = {"latency": recs_b[E1]["latency"], "tcp_target": recs_b[E1]["latency"]["target"],
                  "tcp": {"ms": 30, "ts": now, "samples": [30]}}
            h2 = {"latency": recs_b[E2]["latency"]}
            m_loss = {
                E1: dict(kind="xray", loss=0.0, **latency.metrics(h1, now, vless_e)),
                E2: dict(kind="awg", loss=20.0, **latency.metrics(h2, now, awg_e)),
            }
            dec_b = assign.assign(ds, states, pol, dec_b, m_loss, {}, now)
        self.assertEqual(dec_b["gw_all_exit"], E1)
        self.assertEqual(set(pins_of(dec_b).values()), {E1})


class ImmediateConntrackFlushOnDisableOrMaintenanceTest(GwCase):

    def setUp(self):
        super().setUp()
        self.st = self.scenario(save=True)
        write_pool([VLESS_A, VLESS_B, awg_line(1)])
        self.pool = exits.pool(self.w.runner)
        self.e1, self.e2, self.e3 = [e["id"] for e in self.pool]
        self.m1, self.m2, self.m3 = [e["mark"] for e in self.pool]
        exits.save_snapshot({
            "at": 1000,
            "pool": [self.e1, self.e2, self.e3],
            "exits": {
                self.e1: {"alive": True, "state": "ok"},
                self.e2: {"alive": True, "state": "ok"},
                self.e3: {"alive": True, "state": "ok"},
            },
        })
        dev_ids = [d["id"] for d in model.devices(state.load()) if model.device_active(state.load(), d)]
        self.dev_ips = sorted(
            ip for d in model.devices(state.load()) if model.device_active(state.load(), d)
            for ip in model.live_ips(state.load(), d, model.enabled_kinds(state.load()))
        )
        util.atomic_write(paths.pins_json(), util.json_text({
            "version": PN.VERSION,
            "saved": 1000,
            "gw_all": exits.tag(self.e1),
            "groups": {
                "main": {
                    "pins": dict((did, {"exit": self.e1, "tier": "t1", "since": 900, "why": "new"})
                                 for did in dev_ids),
                    "active_tier": "t1",
                    "tier_good_since": {"t1": 900},
                    "last_step": None,
                }
            },
        }), 0o600)

    def test_ops_exit_set_off_flushes_moved_device_conntrack_immediately(self):
        flushed = []
        with mock.patch.object(net, "flush_devices",
                               side_effect=lambda runner, ips, mark: flushed.append((sorted(ips), mark)) or 1):
            ops.exit_set(self.w.runner, self.e1, on=False)
        self.assertEqual(flushed, [(self.dev_ips, self.m1)])
        dec = exits.decision(state.load(), pool_exits=self.pool)
        self.assertEqual(dec["states"][self.e1], "off")
        self.assertNotEqual(dec["gw_all"], exits.tag(self.e1))

    def test_policy_ops_maintenance_and_disable_evict_immediately_and_flush_conntrack(self):
        flushed = []
        with mock.patch.object(net, "flush_devices",
                               side_effect=lambda runner, ips, mark: flushed.append((sorted(ips), mark)) or 1):
            # Dry-run must NEVER flush conntrack or mutate state
            policy_ops.exit_manual(self.w.runner, self.e1, "maintenance", dry=True)
            self.assertEqual(flushed, [])

            # Live maintenance switch immediately marks e1 "off" in exits.decision and flushes old mark m1
            policy_ops.exit_manual(self.w.runner, self.e1, "maintenance")
        self.assertEqual(flushed, [(self.dev_ips, self.m1)])
        st_maint = state.load()
        dec_maint = exits.decision(st_maint, pool_exits=self.pool)
        self.assertEqual(dec_maint["states"][self.e1], "off")
        self.assertNotIn(self.e1, [e["id"] for e in exits.usable(st_maint, self.pool, {self.e1, self.e2, self.e3})])
        self.assertNotEqual(dec_maint["gw_all"], exits.tag(self.e1))
        for dev in model.devices(st_maint):
            if model.device_active(st_maint, dev):
                self.assertNotEqual(exits.target(st_maint, dev, decision=dec_maint)["mark"], self.m1)

        # Pin devices to AWG exit e3 (m3) and test policy_ops.exit_enabled(..., False)
        dev_ids = [d["id"] for d in model.devices(st_maint) if model.device_active(st_maint, d)]
        util.atomic_write(paths.pins_json(), util.json_text({
            "version": PN.VERSION,
            "saved": 1010,
            "gw_all": exits.tag(self.e3),
            "groups": {
                "main": {
                    "pins": dict((did, {"exit": self.e3, "tier": "t1", "since": 1010, "why": "new"})
                                 for did in dev_ids),
                    "active_tier": "t1",
                    "tier_good_since": {"t1": 1010},
                    "last_step": None,
                }
            },
        }), 0o600)
        flushed2 = []
        with mock.patch.object(net, "flush_devices",
                               side_effect=lambda runner, ips, mark: flushed2.append((sorted(ips), mark)) or 1):
            policy_ops.exit_enabled(self.w.runner, self.e3, False)
        self.assertEqual(flushed2, [(self.dev_ips, self.m3)])


class ExplicitHealthyRouteSwitchFlushTest(GwCase):

    def setUp(self):
        super().setUp()
        self.st = self.scenario(save=True)
        write_pool([VLESS_A, VLESS_B, awg_line(1)])
        self.pool = exits.pool(self.w.runner)
        self.e1, self.e2, self.e3 = [e["id"] for e in self.pool]
        self.m1, self.m2, self.m3 = [e["mark"] for e in self.pool]
        exits.save_snapshot({
            "at": 1000,
            "pool": [self.e1, self.e2, self.e3],
            "exits": {
                self.e1: {"alive": True, "state": "ok"},
                self.e2: {"alive": True, "state": "ok"},
                self.e3: {"alive": True, "state": "ok"},
            },
        })
        # Create a clean 2-user, 3-device topology:
        #   Alice (u1): d1, d2
        #   Bob   (u2): d3
        st = state.load()
        users = model.users(st)
        self.u1 = users[0]["id"]
        devs_u1 = [d for d in model.devices(st, user=self.u1) if model.device_active(st, d)]
        while len(devs_u1) < 2:
            ops.device_add(self.w.runner, self.u1, "AliceExtra%d" % len(devs_u1), access=("wg",))
            st = state.load()
            devs_u1 = [d for d in model.devices(st, user=self.u1) if model.device_active(st, d)]
        if len(users) < 2:
            u2_res = ops.user_add(self.w.runner, "BobRouteTest")
            self.u2 = u2_res["user"]["id"]
            ops.device_add(self.w.runner, self.u2, "BobPhone", access=("wg",))
        else:
            self.u2 = users[1]["id"]
            if not [d for d in model.devices(state.load(), user=self.u2) if model.device_active(state.load(), d)]:
                ops.device_add(self.w.runner, self.u2, "BobPhone", access=("wg",))
        st = state.load()
        for u in model.users(st):
            u["route"] = None
        for d in model.devices(st):
            d["route"] = None
        state.save(st)
        st = state.load()
        u1_devs = [d for d in model.devices(st, user=self.u1) if model.device_active(st, d)]
        u2_devs = [d for d in model.devices(st, user=self.u2) if model.device_active(st, d)]
        self.d1, self.d2 = u1_devs[0]["id"], u1_devs[1]["id"]
        self.d3 = u2_devs[0]["id"]
        kinds = model.enabled_kinds(st)
        self.ips_d1 = sorted(model.live_ips(st, model.find_device(st, self.d1), kinds))
        self.ips_d2 = sorted(model.live_ips(st, model.find_device(st, self.d2), kinds))
        self.ips_d3 = sorted(model.live_ips(st, model.find_device(st, self.d3), kinds))
        self.assertTrue(self.ips_d1 and self.ips_d2 and self.ips_d3)
        all_dev_ids = [d["id"] for d in model.devices(st) if model.device_active(st, d)]
        util.atomic_write(paths.pins_json(), util.json_text({
            "version": PN.VERSION,
            "saved": 1000,
            "gw_all": exits.tag(self.e1),
            "groups": {
                "main": {
                    "pins": dict((did, {"exit": self.e1, "tier": "t1", "since": 900, "why": "new"})
                                 for did in all_dev_ids),
                    "active_tier": "t1",
                    "tier_good_since": {"t1": 900},
                    "last_step": None,
                }
            },
        }), 0o600)

    def test_ops_device_user_and_default_route_flush_only_moved_healthy_devices(self):
        flushed = []
        with mock.patch.object(net, "flush_devices",
                               side_effect=lambda runner, ips, mark: flushed.append((sorted(ips), mark)) or 1):
            # 1. Explicit device_route on d1 (e1 -> e2): flushes d1's old mark m1 only; d2 & d3 untouched
            ops.device_route(self.w.runner, self.d1, "exit:" + self.e2)
            self.assertEqual(flushed, [(self.ips_d1, self.m1)])
            del flushed[:]

            # 2. Explicit user_route on u1 (e1 -> e3): d1 keeps own route (e2, untouched); d2 moves e1 -> e3
            ops.user_route(self.w.runner, self.u1, "exit:" + self.e3)
            self.assertEqual(flushed, [(self.ips_d2, self.m1)])
            del flushed[:]

            # 3. Explicit default_route (pool/e1 -> exit:e2): d1 (e2) and d2 (u1 -> e3) untouched; d3 moves e1 -> e2
            ops.default_route(self.w.runner, "exit:" + self.e2)
            self.assertEqual(flushed, [(self.ips_d3, self.m1)])
            del flushed[:]

            # 4. Panel unified path drawer (ops.cfg_set section="path"): dry=True does not flush; dry=False flushes d1's m2
            path_val = {"route": {"via": "exit:" + self.e3, "fail": "block"}, "rules": "all_exit", "ru_via": "direct"}
            ops.cfg_set(self.w.runner, "device", self.d1, "path", value=path_val, dry=True)
            self.assertEqual(flushed, [])
            ops.cfg_set(self.w.runner, "device", self.d1, "path", value=path_val, dry=False)
            self.assertEqual(flushed, [(self.ips_d1, self.m2)])

    def test_policy_ops_set_route_group_delete_exit_move_and_passive_add_guard(self):
        # Create a second foreign group g_alt holding healthy exit e2 (main holds e1, e3)
        g_res = policy_ops.group_add(self.w.runner, "AltAbroad")
        gid_alt = next(g["id"] for g in policy_ops.groups()["groups"] if g.get("name") == "AltAbroad")
        policy_ops.exit_move(self.w.runner, self.e2, group=gid_alt)

        flushed = []
        with mock.patch.object(net, "flush_devices",
                               side_effect=lambda runner, ips, mark: flushed.append((sorted(ips), mark)) or 1):
            # 1. policy_ops.set_route dry=True must NEVER flush conntrack
            policy_ops.set_route(self.w.runner, "device", self.d1, "group:" + gid_alt, dry=True)
            self.assertEqual(flushed, [])

            # 2. policy_ops.set_route dry=False on device d1 (e1 -> g_alt/e2) flushes d1's m1 only
            policy_ops.set_route(self.w.runner, "device", self.d1, "group:" + gid_alt, dry=False)
            self.assertEqual(flushed, [(self.ips_d1, self.m1)])
            del flushed[:]

            # 3. policy_ops.set_route dry=False on user u2 (e1 -> exit:e3) flushes d3's m1 only
            policy_ops.set_route(self.w.runner, "user", self.u2, "exit:" + self.e3, dry=False)
            self.assertEqual(flushed, [(self.ips_d3, self.m1)])
            del flushed[:]

            # 4. policy_ops.set_route dry=False on default (pool/e1 -> group:gid_alt/e2) flushes d2's m1 only
            policy_ops.set_route(self.w.runner, "default", None, "group:" + gid_alt, dry=False)
            self.assertEqual(flushed, [(self.ips_d2, self.m1)])
            del flushed[:]

            # 5. policy_ops.group_delete dry=True does not flush; dry=False reassigning routes back to main (pinned e1)
            #    flushes d1 & d2 off m2
            policy_ops.group_delete(self.w.runner, gid_alt, exits_to="main", reassign="main", dry=True)
            self.assertEqual(flushed, [])
            policy_ops.group_delete(self.w.runner, gid_alt, exits_to="main", reassign="main", dry=False)
            self.assertEqual(flushed, [(sorted(self.ips_d1 + self.ips_d2), self.m2)])
            del flushed[:]

            # 6. policy_ops.exit_move moving healthy e1 out of main into a new group flushes main devices (d1, d2) off m1
            policy_ops.group_add(self.w.runner, "HoldE1")
            gid_hold = next(g["id"] for g in policy_ops.groups()["groups"] if g.get("name") == "HoldE1")
            policy_ops.exit_move(self.w.runner, self.e1, group=gid_hold, dry=True)
            self.assertEqual(flushed, [])
            policy_ops.exit_move(self.w.runner, self.e1, group=gid_hold, dry=False)
            self.assertEqual(flushed, [(sorted(self.ips_d1 + self.ips_d2), self.m1)])
            del flushed[:]

            # 7. Passive pool addition (after_pool + apply_all) does NOT flush existing healthy device connections
            write_pool([VLESS_A, VLESS_B, awg_line(1), awg_line(2, endpoint="198.51.100.44:51820")])
            new_ids = [e["id"] for e in exits.pool(self.w.runner) if e["id"] not in (self.e1, self.e2, self.e3)]
            self.assertEqual(len(new_ids), 1)
            policy_ops.after_pool("exit add", new_ids)
            ops.apply_all(self.w.runner)
            self.assertEqual(flushed, [])


if __name__ == "__main__":
    unittest.main()
