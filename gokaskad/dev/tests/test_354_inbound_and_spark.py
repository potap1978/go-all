"""Regression tests for 3.5.4:
- Part A: multi-inbound active session selection in ``kaskad.gw.live`` (active traffic wins over fresher WG/AWG
  handshakes, idle 2-min WG rekey handshakes do not hijack «Схема», reverse hot-switch to an already-connected AWG/WG
  tunnel switches within 2 s on ``Live.fast()`` with live ``graph.js`` rate, startup priming does not stamp pre-existing
  cumulative bytes as fresh traffic, hook-only inbounds still win cleanly on connect, internal ``_start`` never leaks).
- Part B: organic preview activity sparkline in ``lib/kaskad/panel/static/spark.js`` (row ceiling amplitude on shared
  log scale + within-row proportional shape, eliminating fake night hills and >500 MiB flat clipping while preserving
  light-vs-heavy table comparison and exact 3-child SVG structure).
"""

import json
import math
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from unittest import mock

from kaskad import paths, state
from kaskad.gw import exits, hooks, live, ops, registry
from kaskad.gw.inbounds.base import DummyInbound
from kaskad.panel import sse
from tests.panel import test_scheme_edge_rates as ER
from tests.panel.panelcase import PanelCase
from tests.test_panel_f0 import HAS_NODE, STATIC

MB = 1000 * 1000 / 8.0


class Awg3Like(DummyInbound):
    """WireGuard-style dummy for ``awg3`` so ``Live.fast()`` polls ``awg show kgw-awg3 transfer``."""

    iface = "kgw-awg3"

    def tool(self, runner):
        return "/usr/bin/awg"

    def peers_path(self):
        return os.path.join(paths.gw_dir(), "awg3", "peers.json")


def _spark_node(script):
    src = "globalThis.window = globalThis;\nrequire(%s);\nconst S = window.KaskadSpark;\n%s\n" % (
        json.dumps(os.path.join(STATIC, "spark.js")), script)
    with tempfile.TemporaryDirectory() as d:
        p = os.path.join(d, "t.js")
        with open(p, "w", encoding="utf-8") as f:
            f.write(src)
        r = subprocess.run(["node", p], stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30)
    if r.returncode:
        raise AssertionError(r.stderr.decode("utf-8", "replace")[-2000:])
    return json.loads(r.stdout.decode("utf-8").strip().splitlines()[-1])


def _path_endpoints(d_str):
    """Extract rendered (x, y) anchor points from an SVG path built by KaskadSpark.mono."""
    pts = []
    for m in re.finditer(r"([MC])([^MC]+)", d_str):
        cmd = m.group(1)
        vals = [float(x) for x in re.findall(r"-?\d+(?:\.\d+)?", m.group(2))]
        if cmd == "M" and len(vals) >= 2:
            pts.append((vals[0], vals[1]))
        elif cmd == "C" and len(vals) >= 6:
            pts.append((vals[4], vals[5]))
    return pts


class MultiInboundActiveSessionTest(PanelCase):
    """Part A: active inbound selection across Hy2/VLESS, AWG3/WG, and hook-only inbounds."""

    def setUp(self):
        super().setUp()
        self.gateway(inbounds=())
        self.awg3 = Awg3Like(kind="awg3")
        registry.register(self.awg3)
        registry.register(DummyInbound(kind="hy2"))
        registry.register(DummyInbound(kind="ikev2"))
        ops.inbound_install(self.w.runner, "awg3")
        st = state.load()
        st["gateway"]["inbounds"]["hy2"] = {"enabled": True, "port": 443}
        st["gateway"]["inbounds"]["ikev2"] = {"enabled": True, "port": 500}
        state.save(st)
        self.did = ops.device_add(self.w.runner, self.uid, "Phone Multi",
                                  access=["awg3", "hy2"])["device"]["id"]
        self.write("/etc/kaskad/gw/awg3/peers.json",
                   json.dumps({"PUB_AWG3": {"device": self.did, "ip": "10.77.3.10"}}))
        self.transfer = ["PUB_AWG3\t1000\t2000\n"]
        self.w.runner.on(["/usr/bin/awg", "show", "kgw-awg3", "transfer"],
                         lambda argv, inp: (0, self.transfer[0], ""))
        for name in ("rx_bytes", "tx_bytes"):
            self.write("/sys/class/net/kgw-awg3/statistics/" + name, "0\n")

    def _assert_no_internal_keys(self, doc):
        raw = json.dumps(doc)
        self.assertNotIn('"_start"', raw)
        for rec in (doc.get("devices") or {}).values():
            self.assertEqual(set(rec.keys()), {"online", "inbound", "addr", "since", "rx", "tx", "at"})

    def test_1_fresher_awg3_handshake_does_not_steal_active_hy2(self):
        """(1) AWG3 has fresher handshake (since=1040) while Hy2 has active traffic (since=1000, last=1050)
        -> inbound must be hy2 in both stateless devices_of(sessions_of(...)) and stateful Live.full/light."""
        st = state.load()
        stats = {
            "awg3": {"running": True, "sessions": [
                {"device": self.did, "ip": "10.77.3.10", "since": 1040, "rx": 1000, "tx": 2000},
            ]},
            "hy2": {"running": True, "rx": 50000, "tx": 150000, "sessions": [
                {"device": self.did, "ip": None, "since": 1000, "last": 1050, "rx": 50000, "tx": 150000},
            ]},
        }

        # Stateless path: sessions_of preserves "last", devices_of ranks by last > since.
        sess = live.sessions_of(st, stats, [], now=1051.0)
        hy2_rec = [s for s in sess if s["kind"] == "hy2"][0]
        self.assertEqual(hy2_rec.get("last"), 1050)
        devs = live.devices_of(st, sess)
        self.assertEqual(devs[self.did]["inbound"], "hy2")

        # Stateful Live.full + Live.light path.
        lv = live.Live()
        pool = exits.pool(self.w.runner)
        d_full = lv.full(st, self.w.runner, stats, {}, pool, now=1051.0)
        self.assertEqual(d_full["devices"][self.did]["inbound"], "hy2")
        self._assert_no_internal_keys(d_full)

        stats_next = {
            "awg3": {"running": True, "sessions": [
                {"device": self.did, "ip": "10.77.3.10", "since": 1040, "rx": 1000, "tx": 2000},
            ]},
            "hy2": {"running": True, "rx": 60000, "tx": 190000, "sessions": [
                {"device": self.did, "ip": None, "since": 1000, "last": 1055, "rx": 60000, "tx": 190000},
            ]},
        }
        d_light = lv.light(st, stats_next, now=1055.5)
        self.assertEqual(d_light["devices"][self.did]["inbound"], "hy2")
        self._assert_no_internal_keys(d_light)

    def test_2_idle_awg3_rekey_handshake_does_not_hijack_paused_hy2(self):
        """(2) Idle AWG3 performs a 2-min WG rekey handshake (since jumps to 1065, byte delta 240 B < 512 B)
        during a 15 s reading pause on Hysteria2 (last=1050) -> inbound stays hy2."""
        st = state.load()
        lv = live.Live()
        pool = exits.pool(self.w.runner)

        stats_0 = {
            "awg3": {"running": True, "sessions": [
                {"device": self.did, "ip": "10.77.3.10", "since": 945, "rx": 10000, "tx": 20000},
            ]},
            "hy2": {"running": True, "rx": 50000, "tx": 150000, "sessions": [
                {"device": self.did, "ip": None, "since": 1000, "last": 1050, "rx": 50000, "tx": 150000},
            ]},
        }
        d0 = lv.full(st, self.w.runner, stats_0, {}, pool, now=1050.0)
        self.assertEqual(d0["devices"][self.did]["inbound"], "hy2")

        # 15 s later: Hy2 is in a reading pause (last still 1050); AWG3 does an empty ~240 B WG rekey (since=1065).
        stats_rekey = {
            "awg3": {"running": True, "sessions": [
                {"device": self.did, "ip": "10.77.3.10", "since": 1065, "rx": 10120, "tx": 20120},
            ]},
            "hy2": {"running": True, "rx": 50000, "tx": 150000, "sessions": [
                {"device": self.did, "ip": None, "since": 1000, "last": 1050, "rx": 50000, "tx": 150000},
            ]},
        }
        d1 = lv.light(st, stats_rekey, now=1065.0)
        self.assertEqual(d1["devices"][self.did]["inbound"], "hy2")
        self._assert_no_internal_keys(d1)

        # Follow-up 2 s fast tick with another 32 B keepalive on AWG3 still keeps hy2.
        self.transfer[0] = "PUB_AWG3\t10136\t20136\n"
        d2 = lv.fast(self.w.runner, now=1067.0)
        self.assertEqual(d2["devices"][self.did]["inbound"], "hy2")
        self.assertEqual(d2["devices"][self.did]["at"], 1065.0)
        self._assert_no_internal_keys(d2)

    @unittest.skipUnless(shutil.which("node"), "node is required to execute graph.js functions")
    def test_3_reverse_hot_switch_hy2_to_already_connected_awg3_on_fast_tick(self):
        """(3) Traffic switches on the fly from Hy2 (last=1050) to already-connected AWG3 (since=950,
        byte delta >= 512 B on 2 s Live.fast() at t=1052) -> inbound switches immediately to awg3 AND
        graph.js computes non-zero live speed."""
        st = state.load()
        lv = live.Live()
        pool = exits.pool(self.w.runner)

        stats_0 = {
            "awg3": {"running": True, "sessions": [
                {"device": self.did, "ip": "10.77.3.10", "since": 950, "rx": 1000, "tx": 2000},
            ]},
            "hy2": {"running": True, "rx": 100000, "tx": 400000, "sessions": [
                {"device": self.did, "ip": None, "since": 1000, "last": 1050, "rx": 100000, "tx": 400000},
            ]},
        }
        d0 = sse._view(lv.full(st, self.w.runner, stats_0, {}, pool, now=1050.0))
        self.assertEqual(d0["devices"][self.did]["inbound"], "hy2")
        self.assertEqual(d0["devices"][self.did]["at"], 1050.0)
        self._assert_no_internal_keys(d0)

        # t=1052.0: user switches active flow to already-up AWG3 -> +20 Mbps over 2 s (5 MB transfer growth).
        add_bytes = int(round(20.0 * 2.0 * MB))
        self.transfer[0] = "PUB_AWG3\t%d\t%d\n" % (1000 + add_bytes // 4, 2000 + (add_bytes - add_bytes // 4))
        d1 = sse._view(lv.fast(self.w.runner, now=1052.0))
        self.assertEqual(d1["devices"][self.did]["inbound"], "awg3")
        self.assertEqual(d1["devices"][self.did]["at"], 1052.0)
        self._assert_no_internal_keys(d1)
        p1 = sse.merge_patch(d0, d1)

        # Subsequent light round at t=1055.0 where AWG3 keeps carrying traffic stays on awg3.
        add_bytes_2 = int(round(20.0 * 3.0 * MB))
        stats_2 = {
            "awg3": {"running": True, "sessions": [
                {"device": self.did, "ip": "10.77.3.10", "since": 950,
                 "rx": 1000 + add_bytes // 4, "tx": 2000 + (add_bytes - add_bytes // 4) + add_bytes_2},
            ]},
            "hy2": {"running": True, "rx": 100000, "tx": 400000, "sessions": [
                {"device": self.did, "ip": None, "since": 1000, "last": 1050, "rx": 100000, "tx": 400000},
            ]},
        }
        d2 = sse._view(lv.light(st, stats_2, now=1055.0))
        self.assertEqual(d2["devices"][self.did]["inbound"], "awg3")
        p2 = sse.merge_patch(d1, d2)

        payload = {"did": self.did, "d0": dict(d0, full=True), "p1": p1, "p2": p2}
        got = ER.run(r"""
var D = %s;
mergeLive(D.d0, true);
var r0 = devRate(D.did);
mergeLive(D.p1, false);
var r1 = devRate(D.did), in1 = S.live.devices[D.did].inbound;
mergeLive(D.p2, false);
var r2 = devRate(D.did), in2 = S.live.devices[D.did].inbound;
console.log(JSON.stringify({ r0: r0, r1: r1, in1: in1, r2: r2, in2: in2 }));
""" % json.dumps(payload))
        self.assertIsNone(got["r0"])
        self.assertEqual(got["in1"], "awg3")
        self.assertIsNotNone(got["r1"])
        self.assertAlmostEqual(got["r1"] / 1e6, 20.0, places=1)
        self.assertEqual(got["in2"], "awg3")
        self.assertAlmostEqual(got["r2"] / 1e6, 20.0, places=1)

    def test_4_startup_priming_does_not_stamp_cumulative_bytes_as_fresh_traffic(self):
        """(4) Collector startup priming with pre-existing cumulative AWG3 rx+tx = 500 MB must NOT stamp fake
        last=now on round 1."""
        st = state.load()
        lv = live.Live()
        pool = exits.pool(self.w.runner)

        stats_0 = {
            "awg3": {"running": True, "sessions": [
                {"device": self.did, "ip": "10.77.3.10", "since": 1040,
                 "rx": 200 * 1024 * 1024, "tx": 300 * 1024 * 1024},
            ]},
            "hy2": {"running": True, "rx": 50000, "tx": 150000, "sessions": [
                {"device": self.did, "ip": None, "since": 1000, "last": 1050, "rx": 50000, "tx": 150000},
            ]},
        }
        d0 = lv.full(st, self.w.runner, stats_0, {}, pool, now=1100.0)
        # If round 1 had stamped last=1100 on AWG3 because rx+tx >= 512 B, AWG3 would falsely beat Hy2 (last=1050).
        self.assertEqual(d0["devices"][self.did]["inbound"], "hy2")
        awg_track = lv._sess_track[(self.did, "awg3", "10.77.3.10")]
        self.assertIsNone(awg_track["last"])
        self.assertEqual(awg_track["start"], 1040)
        self.assertTrue(lv._sess_primed)
        self._assert_no_internal_keys(d0)

        # Round 2: if a brand-new AWG3 peer appears AFTER startup with real bytes (>= 512 B), it DOES get stamped.
        did2 = ops.device_add(self.w.runner, self.uid, "Tablet", access=["awg3", "hy2"])["device"]["id"]
        st2 = state.load()
        stats_1 = {
            "awg3": {"running": True, "sessions": [
                {"device": self.did, "ip": "10.77.3.10", "since": 1040,
                 "rx": 200 * 1024 * 1024, "tx": 300 * 1024 * 1024},
                {"device": did2, "ip": "10.77.3.11", "since": 1105, "rx": 1024, "tx": 2048},
            ]},
            "hy2": {"running": True, "rx": 50000, "tx": 150000, "sessions": [
                {"device": self.did, "ip": None, "since": 1000, "last": 1050, "rx": 50000, "tx": 150000},
                {"device": did2, "ip": None, "since": 1000, "last": 1104, "rx": 1000, "tx": 2000},
            ]},
        }
        d1 = lv.light(st2, stats_1, now=1106.0)
        self.assertEqual(d1["devices"][self.did]["inbound"], "hy2")
        self.assertEqual(d1["devices"][did2]["inbound"], "awg3")
        self.assertEqual(lv._sess_track[(did2, "awg3", "10.77.3.11")]["last"], 1106.0)

    def test_6_hook_only_inbound_newly_connected_after_hy2_last_wins(self):
        """(6) Hook-only inbound (rx=None, tx=None) newly connected after Hy2.last wins cleanly via start/since."""
        st = state.load()
        lv = live.Live()
        pool = exits.pool(self.w.runner)

        stats_0 = {
            "hy2": {"running": True, "rx": 10000, "tx": 20000, "sessions": [
                {"device": self.did, "ip": None, "since": 1000, "last": 1050, "rx": 10000, "tx": 20000},
            ]},
        }
        with mock.patch.object(hooks, "sessions", return_value=[]):
            d0 = lv.full(st, self.w.runner, stats_0, {}, pool, now=1051.0)
        self.assertEqual(d0["devices"][self.did]["inbound"], "hy2")

        # Hook-only IKEv2 session connects at t=1054 (after Hy2 last=1050) with rx=None, tx=None.
        hook_rows = [{"kind": "ikev2", "device": self.did, "ip": "10.77.8.5", "since": 1054}]
        with mock.patch.object(hooks, "sessions", return_value=hook_rows):
            d1 = lv.light(st, stats_0, now=1055.0)
        self.assertEqual(d1["devices"][self.did]["inbound"], "ikev2")
        self.assertEqual(d1["devices"][self.did]["addr"], "10.77.8.5")
        self._assert_no_internal_keys(d1)

        # Stale tracking entries are pruned once unseen for > SINCE_KEEP.
        with mock.patch.object(hooks, "sessions", return_value=[]):
            lv.light(st, {"hy2": {"running": True, "rx": 10000, "tx": 20000, "sessions": []}},
                     now=1055.0 + live.SINCE_KEEP + 5.0)
        self.assertEqual(lv._sess_track, {})

    def test_7_same_second_hy2_to_vless_switch_and_512b_fin_tail(self):
        """(7) UI-8: VlessInbound.traffic() preserves positive-growth s['last'] for gw/reissue port-change detection,
        while Live._stamp_sessions + _sess_rank suppress <512 B FIN/ACK tails via _act and tie-break same-second
        active timestamps by largest byte delta (without leaking _act/_delta into live.json)."""
        from kaskad.gw.inbounds.vless import VlessInbound

        vl = VlessInbound()
        # 1. VlessInbound.traffic() (inherited by Hy2) keeps advancing s["last"] on any >0 growth for reissue.fresh.
        with mock.patch.object(vl, "counters", return_value={"u-1": (10000, 20000)}):
            s0, _, _ = vl.traffic(self.w.runner, {"u-1": self.did}, now=1000.0)
        self.assertEqual(s0[0]["last"], 1000)
        with mock.patch.object(vl, "counters", return_value={"u-1": (10100, 20100)}):  # +200 B < 512 B
            s1, _, _ = vl.traffic(self.w.runner, {"u-1": self.did}, now=1003.0)
        self.assertEqual(s1[0]["last"], 1003)

        # 2. Live._stamp_sessions keeps _act at 1000 on +200 B Hy2 noise even when adapter last jumps to 1003,
        #    so VLESS (active at 1002 with >=512 B) wins; and on same-second activity, larger byte delta wins.
        st = state.load()
        st["gateway"]["inbounds"]["vless"] = {"enabled": True, "port": 8443}
        state.save(st)
        lv = live.Live()
        pool = exits.pool(self.w.runner)
        stats_0 = {
            "hy2": {"running": True, "rx": 50000, "tx": 100000, "sessions": [
                {"device": self.did, "ip": None, "since": 900, "last": 1000, "rx": 50000, "tx": 100000},
            ]},
            "vless": {"running": True, "rx": 1000, "tx": 2000, "sessions": [
                {"device": self.did, "ip": None, "since": 900, "last": 990, "rx": 1000, "tx": 2000},
            ]},
        }
        d0 = lv.full(st, self.w.runner, stats_0, {}, pool, now=1000.0)
        self.assertEqual(d0["devices"][self.did]["inbound"], "hy2")

        # t=1002: VLESS carries real traffic (+3000 B >= 512 B); Hy2 idle.
        stats_v = {
            "hy2": {"running": True, "rx": 50000, "tx": 100000, "sessions": [
                {"device": self.did, "ip": None, "since": 900, "last": 1000, "rx": 50000, "tx": 100000},
            ]},
            "vless": {"running": True, "rx": 2000, "tx": 4000, "sessions": [
                {"device": self.did, "ip": None, "since": 900, "last": 1002, "rx": 2000, "tx": 4000},
            ]},
        }
        dv = lv.light(st, stats_v, now=1002.0)
        self.assertEqual(dv["devices"][self.did]["inbound"], "vless")

        # t=1003: Hy2 gets +200 B FIN/ACK tail (adapter advances last -> 1003!), VLESS pauses -> _act for Hy2 stays 1000, VLESS stays winner!
        stats_noise = {
            "hy2": {"running": True, "rx": 50100, "tx": 100100, "sessions": [
                {"device": self.did, "ip": None, "since": 900, "last": 1003, "rx": 50100, "tx": 100100},
            ]},
            "vless": {"running": True, "rx": 2000, "tx": 4000, "sessions": [
                {"device": self.did, "ip": None, "since": 900, "last": 1002, "rx": 2000, "tx": 4000},
            ]},
        }
        dn = lv.light(st, stats_noise, now=1003.0)
        self.assertEqual(dn["devices"][self.did]["inbound"], "vless")
        self.assertEqual(lv._sess_track[(self.did, "hy2", "")]["last"], 1000)

        # t=1005: same-second switch where both grow >= 512 B (hy2 +600 B teardown vs vless +50,000 B) -> vless wins by delta.
        stats_1 = {
            "hy2": {"running": True, "rx": 50400, "tx": 100400, "sessions": [
                {"device": self.did, "ip": None, "since": 900, "last": 1005, "rx": 50400, "tx": 100400},
            ]},
            "vless": {"running": True, "rx": 12000, "tx": 44000, "sessions": [
                {"device": self.did, "ip": None, "since": 900, "last": 1005, "rx": 12000, "tx": 44000},
            ]},
        }
        d1 = lv.light(st, stats_1, now=1005.0)
        self.assertEqual(d1["devices"][self.did]["inbound"], "vless")
        raw = json.dumps(d1)
        self.assertNotIn('"_delta"', raw)
        self.assertNotIn('"_act"', raw)
        self._assert_no_internal_keys(d1)


@unittest.skipUnless(HAS_NODE, "node is required to execute spark.js")
class OrganicSparklineTest(unittest.TestCase):
    """Part B: organic preview activity sparkline (peak amplitude on shared log scale + within-row proportional shape)."""

    def test_5_balabanovo_profile_and_light_user_comparison(self):
        """(5) Balabanovo-like 48-window profile: 11:00 (650 MB) at 100% (y=top), 17:00-20:00 (220 MB) at ~38-42%,
        14:00 (15 MB) at <5%, 00:00-08:30 (1.5 MB) at <1% baseline, no >500 MiB flat clipping, and a light
        10 MB-peak user reaches ~44% height (preserving light-vs-heavy table comparison)."""
        kb = [0.0] * 48
        # 00:00-08:30 (indices 0..17): 1.5 MB night background sync
        for i in range(0, 18):
            kb[i] = 1.5 * 1024
        # 11:00 (index 22): 650 MB morning spike (> 500 MiB ceiling)
        kb[22] = 650 * 1024
        # 11:30 (index 23): 500 MiB (512000 KiB) — must stay strictly below the 650 MB peak (no flat clipping!)
        kb[23] = 512000
        # 14:00 (index 28): 15 MB afternoon lull
        kb[28] = 15 * 1024
        # 17:00-20:00 (indices 34..40): 220 MB evening cluster
        for i in range(34, 41):
            kb[i] = 220 * 1024
        # 23:00 (index 46): 95 MB blip
        kb[46] = 95 * 1024

        light_kb = [0.0] * 48
        light_kb[22] = 10 * 1024      # 10 MB peak

        r = _spark_node("""
const W = 192, H = 24;
const nd = new Array(48).fill(false);
const heavy = S.line({ kb: %s, nd, frac: 1 }, W, H);
const light = S.line({ kb: %s, nd, frac: 1 }, W, H);
console.log(JSON.stringify({ heavy, light, W, H }));
""" % (json.dumps(kb), json.dumps(light_kb)))

        base = r["H"] - 0.75
        top = 1.0
        span_h = base - top

        heavy_pts = _path_endpoints(r["heavy"]["l"])
        # seg = [left-edge(0), center(0), center(1), ..., center(47), right-edge(W)] -> 50 points total
        self.assertEqual(len(heavy_pts), 50)
        frac_heavy = lambda idx: (base - heavy_pts[idx + 1][1]) / span_h

        # 11:00 (650 MB) hits exact ceiling y=top (100%)
        self.assertAlmostEqual(heavy_pts[22 + 1][1], top, delta=0.02)
        self.assertAlmostEqual(frac_heavy(22), 1.0, delta=0.002)

        # 500 MiB bucket next to 650 MB peak is NOT flat-clipped at 100%
        self.assertGreater(heavy_pts[23 + 1][1], top + 2.0)
        self.assertLess(frac_heavy(23), 0.88)

        # 17:00-20:00 (220 MB) sits at ~38-42%
        for i in range(34, 41):
            h = frac_heavy(i)
            self.assertGreaterEqual(h, 0.38, "window %d height %.4f" % (i, h))
            self.assertLessEqual(h, 0.42, "window %d height %.4f" % (i, h))

        # 23:00 (95 MB) is a distinct ~19-20% blip (below evening, well above afternoon)
        self.assertGreater(frac_heavy(46), 0.17)
        self.assertLess(frac_heavy(46), 0.22)

        # 14:00 (15 MB) sits below 5%
        self.assertLess(frac_heavy(28), 0.05)

        # 00:00-08:30 (1.5 MB) stays at < 1% baseline (zero fake night hills)
        for i in range(0, 18):
            self.assertLess(frac_heavy(i), 0.01, "night window %d height %.4f" % (i, frac_heavy(i)))

        # Light 10 MB-peak user reaches ~44% height (preserving light-vs-heavy table comparison)
        light_pts = _path_endpoints(r["light"]["l"])
        self.assertEqual(len(light_pts), 50)
        light_peak_h = (base - light_pts[22 + 1][1]) / span_h
        want_light = math.pow(math.log((10 * 1024) / 20.0) / math.log(512000.0 / 20.0), 1.7)
        self.assertAlmostEqual(light_peak_h, want_light, delta=0.01)
        self.assertGreater(light_peak_h, 0.41)
        self.assertLess(light_peak_h, 0.46)

    def test_svg_keeps_exact_three_children(self):
        """draw() preserves the exact 3 SVG children: path.gx-spark__nd, path.gx-spark__l, circle.gx-spark__dot."""
        r = _spark_node("""
const mkNode = (tag) => ({
  tag, attrs: {}, children: [],
  setAttribute(k, v) { this.attrs[k] = v; },
  appendChild(c) { this.children.push(c); },
  remove() {}
});
globalThis.document = { createElementNS: (_, tag) => mkNode(tag) };
const cell = {
  __sp: { kb: Array.from({ length: 48 }, (_, i) => i === 22 ? 650000 : 1500),
          nd: new Array(48).fill(false), frac: 1, any: true, dot: "on" },
  isConnected: true,
  getClientRects() { return [1]; },
  getBoundingClientRect() { return { width: 120, height: 24 }; },
  querySelectorAll() { return []; },
  insertBefore(v) { this.svg = v; }
};
S.draw(cell);
console.log(JSON.stringify(cell.svg.children.map(c => [c.tag, c.attrs.class])));
""")
        self.assertEqual(r, [
            ["path", "gx-spark__nd"],
            ["path", "gx-spark__l"],
            ["circle", "gx-spark__dot gx-spark__dot--on"],
        ])


if __name__ == "__main__":
    unittest.main()
