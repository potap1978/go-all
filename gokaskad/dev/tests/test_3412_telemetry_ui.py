"""Regression tests for 3.4.12 Track 3 (live telemetry & schema UI):

- Item 4: VLESS / non-WG device & protocol rates in ``graph.js`` survive intermediate 2 s ``LIVE.fast()`` SSE merge
  patches and full-snapshot reloads when their counters were not re-polled, while immediately dropping to ``0`` when
  polled with 0 byte delta or when the device disconnects (and WireGuard devices polled by ``LIVE.fast()`` still update
  and zero on 2 s ticks).
- Item 6: ``collect._exits_open`` records millisecond-precision ``metrics.at`` (``round(now, 3)``), eliminating the
  ±20 % integer-second truncation jitter on 4-5 s light rounds.
- Item 7: «Фильтр узла» inspector CTA link points to ``#rules?tab=block`` instead of bare ``#rules``.
- Item 12: ``userpage._custom_base_name`` expands ``{prefix}`` alongside ``{brand}`` so custom subscription row
  templates never emit literal ``%7Bprefix%7D``.
"""

import json
import os
import shutil
import subprocess
import tempfile
import unittest
from unittest import mock

from kaskad import paths, state
from kaskad.gw import cfg, collect, exits, live, model, ops, registry
from kaskad.panel import sse, userpage
from tests import jsparts
from tests.panel.panelcase import PanelCase
from tests.panel.test_panel_live import WgLike
from tests.panel import test_scheme_edge_rates as ER
from tests.test_3316_sub_recipe import RecipeCase, name_of
from tests.test_3317_give import doc_public

STATIC = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "lib", "kaskad", "panel", "static")
MB = 1000 * 1000 / 8.0


class _Module:
    addCleanup = staticmethod(unittest.addModuleCleanup)


def setUpModule():
    doc_public(_Module)


def _run_graph_js(funcs, vars_list, prelude, script):
    with open(os.path.join(STATIC, "graph.js"), encoding="utf-8") as f:
        js = f.read()
    parts = [jsparts.const(js, n, keyword="var") for n in vars_list]
    parts += [jsparts.function(js, n) for n in funcs]
    src = prelude + "\n" + "\n".join(parts) + "\n" + script
    with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False, encoding="utf-8") as f:
        f.write(src)
        path = f.name
    try:
        res = subprocess.run(["node", path], stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30)
    finally:
        os.unlink(path)
    if res.returncode != 0:
        raise AssertionError("node: %s" % res.stderr.decode("utf-8", "replace")[-2000:])
    return json.loads(res.stdout.decode("utf-8").strip().splitlines()[-1])


@unittest.skipUnless(shutil.which("node"), "node is required to execute graph.js functions")
class LiveClobberRegressionTest(PanelCase):
    """Item 4: 2 s LIVE.fast() patches must not clobber VLESS/non-WG rates to 0, while idle polls & disconnects do."""

    def setUp(self):
        super().setUp()
        self.gateway(inbounds=())
        self.wg = WgLike(kind="wg")
        registry.register(self.wg)
        ops.inbound_install(self.w.runner, "wg")
        st = state.load()
        st["gateway"]["inbounds"]["vless"] = {"enabled": True, "port": 443}
        state.save(st)
        self.wg_did = ops.device_add(self.w.runner, self.uid, "Ноутбук WG", access=["wg"])["device"]["id"]
        self.vl_did = ops.device_add(self.w.runner, self.uid, "iPhone VLESS", access=["vless"])["device"]["id"]
        self.write("/etc/kaskad/gw/wg/peers.json", json.dumps({"PUB1": {"device": self.wg_did, "ip": "10.77.1.10"}}))
        self.transfer = ["PUB1\t0\t0\n"]
        self.w.runner.on(["/usr/bin/wg", "show", "kgw-wg", "transfer"], lambda argv, inp: (0, self.transfer[0], ""))
        for name in ("rx_bytes", "tx_bytes"):
            self.write("/sys/class/net/kgw-wg/statistics/" + name, "0\n")

    def test_vless_rate_survives_fast_patches_and_zeroes_on_idle_or_disconnect(self):
        st = state.load()
        lv = live.Live()
        pool = exits.pool(self.w.runner)

        # 1. t=1000.0: initial full round — both WG and VLESS devices online at 0 B
        stats_0 = {
            "wg": {"running": True, "sessions": [{"device": self.wg_did, "ip": "10.77.1.10",
                                                  "since": 1790000000, "rx": 0, "tx": 0}]},
            "vless": {"running": True, "rx": 0, "tx": 0,
                      "sessions": [{"device": self.vl_did, "ip": None, "since": 1790000000, "rx": 0, "tx": 0}]},
        }
        d0 = sse._view(lv.full(st, self.w.runner, stats_0, {}, pool, now=1000.0))
        self.assertEqual(d0["devices"][self.vl_did]["at"], 1000.0)
        self.assertEqual(d0["devices"][self.wg_did]["at"], 1000.0)

        # 2. t=1004.5: light round — VLESS transferred 148 Mbps (83.25 MB in 4.5 s), WG transferred 20 Mbps (11.25 MB)
        vl_b1 = int(round(148.0 * 4.5 * MB))
        wg_b1 = int(round(20.0 * 4.5 * MB))
        stats_1 = {
            "wg": {"running": True, "sessions": [{"device": self.wg_did, "ip": "10.77.1.10",
                                                  "since": 1790000000, "rx": 1000, "tx": wg_b1 - 1000}]},
            "vless": {"running": True, "rx": 2000, "tx": vl_b1 - 2000,
                      "sessions": [{"device": self.vl_did, "ip": None, "since": 1790000000,
                                    "rx": 2000, "tx": vl_b1 - 2000}]},
        }
        d1 = sse._view(lv.light(st, stats_1, now=1004.5))
        p1 = sse.merge_patch(d0, d1)

        # 3. t=1006.5: fast round — WG transfer advances (+20 Mbps over 2 s), Xray is NOT polled
        wg_b2 = wg_b1 + int(round(20.0 * 2.0 * MB))
        self.transfer[0] = "PUB1\t1000\t%d\n" % (wg_b2 - 1000)
        d2 = sse._view(lv.fast(self.w.runner, now=1006.5))
        self.assertEqual(d2["devices"][self.vl_did]["at"], 1004.5)
        self.assertEqual(d2["devices"][self.wg_did]["at"], 1006.5)
        p2 = sse.merge_patch(d1, d2)
        self.assertNotIn(self.vl_did, p2.get("devices") or {})

        # 4. t=1008.5: fast round — WG is now idle (same transfer bytes, at advances to 1008.5); VLESS still unpolled
        d3 = sse._view(lv.fast(self.w.runner, now=1008.5))
        p3 = sse.merge_patch(d2, d3)
        self.assertEqual(p3["devices"][self.wg_did], {"at": 1008.5})

        # 5. t=1010.5: light round — VLESS is now idle (same bytes as t=1004.5, at advances to 1010.5)
        stats_4 = {
            "wg": {"running": True, "sessions": [{"device": self.wg_did, "ip": "10.77.1.10",
                                                  "since": 1790000000, "rx": 1000, "tx": wg_b2 - 1000}]},
            "vless": {"running": True, "rx": 2000, "tx": vl_b1 - 2000,
                      "sessions": [{"device": self.vl_did, "ip": None, "since": 1790000000,
                                    "rx": 2000, "tx": vl_b1 - 2000}]},
        }
        d4 = sse._view(lv.light(st, stats_4, now=1010.5))
        p4 = sse.merge_patch(d3, d4)
        self.assertEqual(p4["devices"][self.vl_did], {"at": 1010.5})

        # 6. t=1014.5: active again, then t=1016.5 disconnects, then t=1020.5 reconnects
        vl_b5 = vl_b1 + int(round(100.0 * 4.0 * MB))
        stats_5 = dict(stats_4, vless={"running": True, "rx": 2000, "tx": vl_b5 - 2000,
                                       "sessions": [{"device": self.vl_did, "ip": None, "since": 1790000000,
                                                     "rx": 2000, "tx": vl_b5 - 2000}]})
        d5 = sse._view(lv.light(st, stats_5, now=1014.5))
        p5 = sse.merge_patch(d4, d5)

        stats_6 = dict(stats_5, vless={"running": True, "rx": 2000, "tx": vl_b5 - 2000, "sessions": []})
        d6 = sse._view(lv.light(st, stats_6, now=1016.5))
        p6 = sse.merge_patch(d5, d6)

        stats_7 = dict(stats_5, vless={"running": True, "rx": 500, "tx": 1500,
                                       "sessions": [{"device": self.vl_did, "ip": None, "since": 1790001020,
                                                     "rx": 500, "tx": 1500}]})
        d7 = sse._view(lv.light(st, stats_7, now=1020.5))
        p7 = sse.merge_patch(d6, d7)

        payload = {
            "vl": self.vl_did, "wg": self.wg_did,
            "full0": dict(d0, full=True), "p1": p1, "p2": p2, "full2": dict(d2, full=True),
            "p3": p3, "p4": p4, "p5": p5, "p6": p6, "p7": p7,
        }
        script = r"""
var D = %s;
var out = {};
mergeLive(D.full0, true);
out.t0 = [devRate(D.vl), devRate(D.wg)];
mergeLive(D.p1, false);
out.t1_light = [devRate(D.vl), sumRates([D.vl]), devRate(D.wg)];
mergeLive(D.p2, false);
out.t2_fast_sse = [devRate(D.vl), sumRates([D.vl]), devRate(D.wg)];
// Even a full snapshot reload (fallback poll / scheme refresh) during a fast window keeps VLESS rate
mergeLive(D.full2, true);
out.t2_fast_full = [devRate(D.vl), sumRates([D.vl]), devRate(D.wg)];
mergeLive(D.p3, false);
out.t3_fast_wg_idle = [devRate(D.vl), sumRates([D.vl]), devRate(D.wg)];
mergeLive(D.p4, false);
out.t4_light_vl_idle = [devRate(D.vl), sumRates([D.vl]), devRate(D.wg)];
mergeLive(D.p5, false);
out.t5_active = devRate(D.vl);
mergeLive(D.p6, false);
out.t6_disconnect = [S.rates[D.vl], sumRates([D.vl]), devOnline(D.vl)];
mergeLive(D.p7, false);
out.t7_reconnect_first = [devRate(D.vl), devOnline(D.vl)];
console.log(JSON.stringify(out));
""" % json.dumps(payload)
        got = ER.run(script)

        self.assertEqual(got["t0"], [None, None])
        self.assertAlmostEqual(got["t1_light"][0] / 1e6, 148.0, places=2)
        self.assertAlmostEqual(got["t1_light"][1] / 1e6, 148.0, places=2)
        self.assertAlmostEqual(got["t1_light"][2] / 1e6, 20.0, places=2)

        # Critical assertion (Symptom 2): VLESS stays 148.0 Mbps across 2 s LIVE.fast() ticks!
        self.assertAlmostEqual(got["t2_fast_sse"][0] / 1e6, 148.0, places=2)
        self.assertAlmostEqual(got["t2_fast_sse"][1] / 1e6, 148.0, places=2)
        self.assertAlmostEqual(got["t2_fast_sse"][2] / 1e6, 20.0, places=2)
        self.assertAlmostEqual(got["t2_fast_full"][0] / 1e6, 148.0, places=2)
        self.assertAlmostEqual(got["t2_fast_full"][1] / 1e6, 148.0, places=2)

        # At t3: WG went idle on 2 s fast tick -> WG drops to 0 immediately; VLESS still holds 148.0 Mbps until polled
        self.assertAlmostEqual(got["t3_fast_wg_idle"][0] / 1e6, 148.0, places=2)
        self.assertEqual(got["t3_fast_wg_idle"][2], 0)

        # At t4: VLESS polled with 0 new bytes -> VLESS and Protocol VLESS drop to 0 immediately
        self.assertEqual(got["t4_light_vl_idle"], [0, 0, 0])

        # At t5 -> t6 -> t7: active (100 Mbps) -> disconnect (0 immediately) -> reconnect (None / unknown on 1st sample)
        self.assertAlmostEqual(got["t5_active"] / 1e6, 100.0, places=2)
        self.assertEqual(got["t6_disconnect"], [0, 0, False])
        self.assertEqual(got["t7_reconnect_first"], [None, True])


@unittest.skipUnless(shutil.which("node"), "node is required to execute graph.js functions")
class ExitsOpenPrecisionTest(unittest.TestCase):
    """Item 6: float metrics.at prevents ±20 % exit Mbps jitter on sub-second light-round intervals."""

    def setUp(self):
        p = mock.patch.object(collect, "LIVE", collect.live.Live())
        p.start()
        self.addCleanup(p.stop)
        collect.MEM.reset()
        self.addCleanup(collect.MEM.reset)

    def test_exits_open_preserves_milliseconds_for_exit_rates(self):
        eid = "e-0f15000001"
        m_ts = 1791189960
        t0, t1 = 1791190000.125, 1791190004.925          # 4.800 s apart (int() previously truncated to 4 s -> +20 %)
        bytes_delta = int(round(148.0 * (t1 - t0) * MB))
        collect.MEM.minute_bytes = {eid: (1000, 2000)}
        collect.MEM.open_base = collect.LIVE.metrics_ts = m_ts

        m0 = dict(collect._exits_open({eid: (1000, 2000)}, t0), ts=m_ts)
        m1 = dict(collect._exits_open({eid: (1000 + bytes_delta, 2000)}, t1), ts=m_ts)
        self.assertEqual(m0["at"], 1791190000.125)
        self.assertEqual(m1["at"], 1791190004.925)

        got = ER.run(r"""
mergeLive({ full: true, ts: %(t0)r, devices: {}, metrics: %(m0)s }, true);
mergeLive({ ts: %(t1)r, metrics: %(m1)s }, false);
console.log(JSON.stringify(exitRate('%(eid)s')));
""" % {"t0": t0, "t1": t1, "m0": json.dumps(m0), "m1": json.dumps(m1), "eid": eid})
        self.assertAlmostEqual(got / 1e6, 148.0, places=2)


@unittest.skipUnless(shutil.which("node"), "node is required to execute graph.js functions")
class FilterInspectorLinkTest(unittest.TestCase):
    """Item 7: «Фильтр узла» inspector CTA points to #rules?tab=block instead of bare #rules."""

    def test_filter_inspector_cta_href(self):
        prelude = r"""
var OWN = Object.prototype.hasOwnProperty;
var SVGNS = 'http://www.w3.org/2000/svg';
var GI = { ban: 'M0 0', xmark: 'M0 0' }, CUSTOM = {}, DEV_ICON = {};
var window = { KaskadGraphI18n: {} };
function mkEl(tag) {
  return {
    tag: tag, attrs: {}, className: '', textContent: '', children: [],
    setAttribute: function (k, v) { this.attrs[k] = String(v); },
    appendChild: function (c) { this.children.push(c); return c; }
  };
}
var document = {
  createElement: mkEl,
  createElementNS: function (_ns, tag) { return mkEl(tag); },
  createTextNode: function (s) { return { tag: '#text', textContent: String(s) }; }
};
var nf0 = new Intl.NumberFormat('ru-RU', { maximumFractionDigits: 0 });
function pickForm(_n, forms) { return forms[0]; }
function btn(cls, act, text, ic, extra) {
  var a = { type: 'button', cls: 'kg-btn ' + cls, 'data-act': act };
  if (extra) for (var k in extra) if (OWN.call(extra, k)) a[k] = extra[k];
  return h('button', a, [ic ? icon(ic, 15) : null, text ? h('span', { text: text }) : null]);
}
var S = {
  ctx: {}, draft: { def: { via: 'pool' }, users: {}, devices: {} },
  idx: {
    dev: {}, devList: [],
    node: { filter: { id: 'filter', type: 'filter', data: { rows: [
      { id: 'ads', title: 'Реклама', on: true },
      { id: 'torrent', title: 'Торренты', on: false },
      { id: 'pass', title: 'Остальное' }
    ] } } }
  }
};
"""
        script = r"""
var box = mkEl('div'), body = mkEl('div');
nodeInsp(box, body, 'filter');
var hrefs = [];
function walk(n) {
  if (!n || typeof n !== 'object') return;
  if (n.tag === 'a' && n.attrs && n.attrs.href) hrefs.push(n.attrs.href);
  (n.children || []).forEach(walk);
}
walk(body);
console.log(JSON.stringify(hrefs));
"""
        hrefs = _run_graph_js(
            ("svgEl", "icon", "h", "append", "dict", "raw", "fill", "t", "tn", "inspHead", "kv", "field", "nodeInsp"),
            (),
            prelude,
            script,
        )
        self.assertEqual(hrefs, ["#rules?tab=block"])


class CustomRowPrefixPlaceholderTest(RecipeCase):
    """Item 12: custom row name templates expand {prefix} when prefix is configured or unset."""

    def test_prefix_placeholder_expands_custom_prefix_and_default_brand(self):
        # 1. With custom prefix configured
        self.own({"v": 2, "prefix": "AntenVPN", "rows": [
            {"kind": "vless", "name": "{prefix}-{device}-{protocol}"},
        ]})
        doc_custom = self.doc()
        self.assertTrue(doc_custom["links"])
        for ln in doc_custom["links"]:
            self.assertNotIn("%7Bprefix%7D", ln)
            self.assertNotIn("{prefix}", name_of(ln))
        self.assertEqual(name_of(doc_custom["links"][0]), "AntenVPN-\u0422\u0435\u043b\u0435\u0444\u043e\u043d-VLESS")

        # 2. Without custom prefix configured (stand KT1 reproduction: AlicePhone "{prefix}-{device}-{protocol}")
        self.own({"v": 2, "rows": [
            {"kind": "vless", "name": "{prefix}-{device}-{protocol}"},
        ]})
        doc_default = self.doc()
        self.assertTrue(doc_default["links"])
        for ln in doc_default["links"]:
            self.assertNotIn("%7Bprefix%7D", ln)
            self.assertNotIn("{prefix}", name_of(ln))
        self.assertEqual(name_of(doc_default["links"][0]), "goKaskad K-3-\u0422\u0435\u043b\u0435\u0444\u043e\u043d-VLESS")

        # 3. Single-pass safety: a device name containing "{user}" or "{brand}" is not double-expanded
        self.edit_state(lambda st: model.get_device(st, self.dev).update(name="Dev{user}"))
        doc_safe = userpage.build_device_sub_doc(model.get_device(state.load(), self.dev), self.w.runner)
        self.assertEqual(name_of(doc_safe["links"][0]), "goKaskad K-3-Dev{user}-VLESS")


@unittest.skipUnless(shutil.which("node"), "node is required to execute graph.js functions")
class MultiSessionHotSwitchTest(PanelCase):
    """Wave 2 [C-1]: hot-switching from AWG/WG to VLESS (while WG session lingers for ACTIVE_SECONDS=180s)
    must neither clobber device/VLESS protocol rate to 0 on LIVE.fast() nor spike ~1.8x on the next light round,
    even when the lingering WG session receives stray keepalive packets."""

    def setUp(self):
        super().setUp()
        self.gateway(inbounds=())
        self.wg = WgLike(kind="wg")
        registry.register(self.wg)
        ops.inbound_install(self.w.runner, "wg")
        st = state.load()
        st["gateway"]["inbounds"]["vless"] = {"enabled": True, "port": 443}
        state.save(st)
        self.did = ops.device_add(self.w.runner, self.uid, "Artem iPhone", access=["wg", "vless"])["device"]["id"]
        self.write("/etc/kaskad/gw/wg/peers.json", json.dumps({"PUB1": {"device": self.did, "ip": "10.77.1.10"}}))
        self.transfer = ["PUB1\t50000\t120000\n"]
        self.w.runner.on(["/usr/bin/wg", "show", "kgw-wg", "transfer"], lambda argv, inp: (0, self.transfer[0], ""))
        for name in ("rx_bytes", "tx_bytes"):
            self.write("/sys/class/net/kgw-wg/statistics/" + name, "0\n")

    def test_multi_session_awg_to_vless_hot_switch_holds_steady_148_mbps(self):
        st = state.load()
        lv = live.Live()
        pool = exits.pool(self.w.runner)

        # Device started on WG (since=1790000000), then hot-switched to VLESS (since=1790000010); WG lingers 180 s
        wg_rx0, wg_tx0 = 50000, 120000
        stats_0 = {
            "wg": {"running": True, "sessions": [{"device": self.did, "ip": "10.77.1.10",
                                                  "since": 1790000000, "rx": wg_rx0, "tx": wg_tx0}]},
            "vless": {"running": True, "rx": 1000, "tx": 2000,
                      "sessions": [{"device": self.did, "ip": None, "since": 1790000010, "rx": 1000, "tx": 2000}]},
        }
        d0 = sse._view(lv.full(st, self.w.runner, stats_0, {}, pool, now=1000.0))
        self.assertEqual(d0["devices"][self.did]["inbound"], "vless")
        self.assertEqual(d0["devices"][self.did]["at"], 1000.0)

        # t=1004.5: light round — VLESS streamed 148.0 Mbps over 4.5 s (83.25 MB); WG idle
        vl_b1 = 3000 + int(round(148.0 * 4.5 * MB))
        stats_1 = {
            "wg": stats_0["wg"],
            "vless": {"running": True, "rx": 1000, "tx": vl_b1 - 1000,
                      "sessions": [{"device": self.did, "ip": None, "since": 1790000010,
                                    "rx": 1000, "tx": vl_b1 - 1000}]},
        }
        d1 = sse._view(lv.light(st, stats_1, now=1004.5))
        p1 = sse.merge_patch(d0, d1)

        # t=1006.5: fast round #1 — lingering WG peer polled (+0 B), VLESS NOT polled -> device.at MUST stay 1004.5
        d2 = sse._view(lv.fast(self.w.runner, now=1006.5))
        self.assertEqual(d2["devices"][self.did]["at"], 1004.5)
        p2 = sse.merge_patch(d1, d2)
        self.assertNotIn(self.did, p2.get("devices") or {})

        # t=1008.5: fast round #2 — lingering WG peer receives +64 B stray keepalive while VLESS is still unpolled
        self.transfer[0] = "PUB1\t%d\t%d\n" % (wg_rx0 + 64, wg_tx0)
        d3 = sse._view(lv.fast(self.w.runner, now=1008.5))
        self.assertEqual(d3["devices"][self.did]["at"], 1004.5)
        p3 = sse.merge_patch(d2, d3)

        # t=1009.0: next light round (+4.5 s after 1004.5) — VLESS streamed another 148.0 Mbps over 4.5 s
        vl_b2 = vl_b1 + int(round(148.0 * 4.5 * MB))
        stats_4 = {
            "wg": {"running": True, "sessions": [{"device": self.did, "ip": "10.77.1.10",
                                                  "since": 1790000000, "rx": wg_rx0 + 64, "tx": wg_tx0}]},
            "vless": {"running": True, "rx": 1000, "tx": vl_b2 - 1000,
                      "sessions": [{"device": self.did, "ip": None, "since": 1790000010,
                                    "rx": 1000, "tx": vl_b2 - 1000}]},
        }
        d4 = sse._view(lv.light(st, stats_4, now=1009.0))
        self.assertEqual(d4["devices"][self.did]["at"], 1009.0)
        p4 = sse.merge_patch(d3, d4)

        payload = {"d": self.did, "full0": dict(d0, full=True), "p1": p1, "p2": p2, "p3": p3, "p4": p4}
        got = ER.run(r"""
var D = %s, out = {};
mergeLive(D.full0, true);
mergeLive(D.p1, false); out.light1 = [devRate(D.d), sumRates([D.d])];
mergeLive(D.p2, false); out.fast_zero = [devRate(D.d), sumRates([D.d])];
mergeLive(D.p3, false); out.fast_keepalive = [devRate(D.d), sumRates([D.d])];
mergeLive(D.p4, false); out.light2 = [devRate(D.d), sumRates([D.d])];
console.log(JSON.stringify(out));
""" % json.dumps(payload))

        for step in ("light1", "fast_zero", "fast_keepalive", "light2"):
            self.assertAlmostEqual(got[step][0] / 1e6, 148.0, places=2, msg=step)
            self.assertAlmostEqual(got[step][1] / 1e6, 148.0, places=2, msg=step)


class XrayStatsqueryDedupTest(PanelCase):
    """Wave 2 [Z-5a]: inbound_statuses() shares at most ONE xray api statsquery (and one systemctl is-active)
    per round across all enabled Xray-backed inbounds (vless, hy2, socks5), without stale cross-round caching."""

    def setUp(self):
        super().setUp()
        self.gateway(inbounds=())
        from kaskad.gw.inbounds import hy2 as hy2_mod, socks5 as s5_mod, vless as vl_mod
        self.vl = vl_mod.VlessInbound()
        self.h2 = hy2_mod.Hy2Inbound()
        self.s5 = s5_mod.Socks5Inbound()
        for ad in (self.vl, self.h2, self.s5):
            registry.register(ad)
        st = state.load()
        st["gateway"]["inbounds"]["vless"] = {"enabled": True, "port": 443}
        st["gateway"]["inbounds"]["hy2"] = {"enabled": True, "port": 8443}
        st["gateway"]["inbounds"]["socks5"] = {"enabled": True, "port": 1080}
        self.d_vl = model.add_device(st, self.uid, "Phone VLESS", access=("vless",))
        self.d_h2 = model.add_device(st, self.uid, "Tablet Hy2", access=("hy2",))
        self.d_s5 = model.add_device(st, self.uid, "Laptop SOCKS", access=("socks5",))
        state.save(st)
        for ad, port, users in (
            (self.vl, 443, {self.d_vl["login"]: self.d_vl["id"]}),
            (self.h2, 8443, {self.d_h2["login"] + ".h2": self.d_h2["id"]}),
            (self.s5, 1080, {self.d_s5["login"]: self.d_s5["id"]}),
        ):
            os.makedirs(os.path.dirname(ad.state_path()), exist_ok=True)
            with open(ad.state_path(), "w", encoding="utf-8") as f:
                f.write(json.dumps({"port": port, "accounts": 1, "users": users}))
        self.write("/opt/kaskad/gw/xray", "#!/bin/sh\n", 0o755)
        self.write("/etc/kaskad/gw/xray.json", json.dumps({"inbounds": [
            {"tag": "gw-vless", "port": 443, "protocol": "vless"},
            {"tag": "gw-hy2", "port": 8443, "protocol": "hysteria"},
            {"tag": "gw-socks5", "port": 1080, "protocol": "socks"},
        ]}))
        self.w.sysd.units["kaskad-gw-xray.service"] = {"enabled": True, "active": True}

    def test_one_statsquery_per_collection_round_across_vless_hy2_and_socks5(self):
        st = state.load()
        self.w.xray.stats = {
            self.d_vl["login"]: (1000, 50000),
            self.d_h2["login"] + ".h2": (2000, 60000),
            self.d_s5["login"]: (3000, 70000),
        }
        q_before = len(self.w.xray.queries)
        c_before = len(self.w.runner.calls)
        stats = collect.inbound_statuses(st, self.w.runner)
        q_round1 = self.w.xray.queries[q_before:]
        is_active_calls = [c for c, _ in self.w.runner.calls[c_before:]
                           if c == ["systemctl", "is-active", "kaskad-gw-xray.service"]]

        # Exactly 1 statsquery and 1 systemctl is-active across all 3 enabled Xray inbounds!
        self.assertEqual(len(q_round1), 1, q_round1)
        self.assertEqual(len(is_active_calls), 1, is_active_calls)
        self.assertEqual((stats["vless"]["rx"], stats["vless"]["tx"]), (1000, 50000))
        self.assertEqual((stats["hy2"]["rx"], stats["hy2"]["tx"]), (2000, 60000))
        self.assertEqual((stats["socks5"]["rx"], stats["socks5"]["tx"]), (3000, 70000))
        self.assertEqual([s["device"] for s in stats["vless"]["sessions"]], [self.d_vl["id"]])
        self.assertEqual([s["device"] for s in stats["hy2"]["sessions"]], [self.d_h2["id"]])
        self.assertEqual([s["device"] for s in stats["socks5"]["sessions"]], [self.d_s5["id"]])

        # Next round immediately sees updated Xray counters (no stale cross-round cache!)
        self.w.xray.stats[self.d_vl["login"]] = (4000, 90000)
        stats2 = collect.inbound_statuses(st, self.w.runner)
        self.assertEqual(len(self.w.xray.queries) - q_before, 2)
        self.assertEqual((stats2["vless"]["rx"], stats2["vless"]["tx"]), (4000, 90000))


if __name__ == "__main__":
    unittest.main()
