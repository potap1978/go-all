"""«Схема» with a VLESS exit with Vision (3.3.7.23; stand T-release-33723-2026-11-14, 2e): the card of the exit and
«Напрямую» by the counters the collector really gives (live.json -> metrics.cur), end to end.

The stand: d1 (2 Mbit/s, pinned to the VLESS exit) and d3 (1 Mbit/s through the exit + 8.5 Mbit/s of Russian sites
directly). xray's counter of the exit stood at 3274 B for ~30 s (Vision splices; its bytes come when a connection
ends): the card read 0 and «Напрямую» took d3's whole 9.5 Mbit/s. Here the open minute of the exits is made by the
collector itself (``collect._counters`` over a fake nft with the node's counters and a flat xray, then
``collect._exits_open``) and fed to the real functions of graph.js (tests/jsparts.py, as test_scheme_edge_rates):
the card ≈ 3 Mbit/s (the node's counter), «Напрямую» ≈ 8.5. Without the fix the collector gives xray's flat counter —
the card 0, «Напрямую» 9.5."""

import copy
import json
import shutil
import unittest
from unittest import mock

from kaskad import sysrun
from kaskad.gw import collect, net, xcount
from tests.fakes_nft import FakeNft
from tests.panel import test_scheme_edge_rates as ER

VIS = "e-0f15000001"                  # an id of exits.exit_id (the counters of the node are named by it)
MB = 1000 * 1000 / 8.0
OB = {"tag": "gx-" + VIS, "protocol": "vless",
      "settings": {"vnext": [{"address": "203.0.113.5", "port": 443,
                              "users": [{"id": "u", "encryption": "none", "flow": "xtls-rprx-vision"}]}]},
      "streamSettings": {"network": "tcp", "security": "tls", "sockopt": {"domainStrategy": "ForceIPv4"}}}
ROW = {"id": VIS, "index": 1, "tag": "gx-" + VIS, "kind": "xray", "proto": "vless", "outbound": OB, "mark": 0x301,
       "xmark": 0x401}                # its slot (xcount.assign, stand B4)
M0 = 1791189960                       # the point of m1 the open minute counts from
T0 = 1791190000


class Collected(object):
    """The collector's open minute over a fake nft (the node's counters) and a flat xray."""

    def __init__(self):
        self.fake = FakeNft()
        self.fake(["nft", "-f", "-"], "add table ip kaskad\nadd table ip6 kaskad6\n")
        self.r = sysrun.FakeRunner()
        self.r.on(["nft"], self.fake)
        xcount.tick(self.r, [ROW], xcount.Mem(), 1000.0)

    def counters(self, node_rx):
        self.fake.tables["kaskad"]["counters"][xcount.names(xcount.key_of(ROW))[1]]["bytes"] = int(node_rx)
        flat = {"stats": {"outbound": {"gx-" + VIS: {"downlink": 3274, "uplink": 0}}}}
        return collect._counters([copy.deepcopy(ROW)], flat, self.r)

    def minute(self):
        """metrics of live.json at T0 and T0 + 10 (3 Mbit/s through the exit: 3.75 MB in 10 s)."""
        base = 5 * 10 ** 6
        collect.MEM.minute_bytes = {VIS: self.counters(base)[VIS]}
        collect.MEM.open_base = collect.LIVE.metrics_ts = M0
        out = []
        for i, t in enumerate((T0, T0 + 10)):
            got = collect._exits_open(self.counters(base + 1.5 * MB * 40 + i * 3 * MB * 10), t)
            out.append(dict(got, ts=M0))
        return out


@unittest.skipUnless(shutil.which("node"), "нет node: функции graph.js не запустить")
class VisionSchemeTest(unittest.TestCase):
    def setUp(self):
        for p in (mock.patch.object(net, "ipv6_off", lambda: False),
                  mock.patch.object(collect, "LIVE", collect.live.Live())):
            p.start()
            self.addCleanup(p.stop)
        collect.MEM.reset()
        self.addCleanup(collect.MEM.reset)

    def test_card_and_direct_from_the_node_counter(self):
        m0, m1 = Collected().minute()
        self.assertIn(VIS, m1["cur"])
        script = r"""
world([edge('member:%(x)s', 'member', ['d1', 'd3'], {exit: '%(x)s', t: 'exit:%(x)s'}),
       edge('rule:ru', 'rule', ['d3'], {cat: 'ru'})], [], ['%(x)s']);
var d0 = {}, d1 = {};
[['d1', 2], ['d3', 9.5]].forEach(function (p) {
  d0[p[0]] = { online: true, inbound: 'wg', rx: 0, tx: 0 };
  d1[p[0]] = { online: true, inbound: 'wg', rx: 0, tx: Math.round(p[1] * 10 * %(mb)r) };
});
mergeLive({ full: true, ts: %(t0)d, devices: d0, groups: {}, metrics: %(m0)s }, true);
mergeLive({ ts: %(t1)d, devices: d1, metrics: %(m1)s }, false);
var fm = flowModel(), e = S.view.edges[0];
console.log(JSON.stringify({ x: exitRate('%(x)s'), direct: fm.direct, member: edgeRate(e, fm) }));
""" % {"x": VIS, "mb": MB, "t0": T0, "t1": T0 + 10, "m0": json.dumps(m0), "m1": json.dumps(m1)}
        got = ER.run(script)
        self.assertAlmostEqual(got["x"] / 1e6, 3.0, places=2)               # the card: the node's counter
        self.assertAlmostEqual(got["member"] / 1e6, 3.0, places=2)          # d1 2 + d3 1 through the exit
        self.assertAlmostEqual(got["direct"] / 1e6, 8.5, places=2)          # only d3's Russian part


if __name__ == "__main__":
    unittest.main()
