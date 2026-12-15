"""The live pair in All exits is separate from the time series used for route decisions."""
import socket
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from kaskad.gw import exits, latency


def row(eid="v", host="example.org", network="tcp"):
    return {"id": eid, "kind": "xray", "outbound": {"protocol": "vless", "streamSettings": {"network": network},
            "settings": {"vnext": [{"address": host, "port": 443}]}}}


class ExitLatencyTest(unittest.TestCase):
    def test_only_known_tcp_transports(self):
        self.assertEqual(latency.endpoint(row(network="ws")), ("example.org", 443))
        for e in (row(network="quic"), row(network="kcp"), dict(row(), problem="broken"), {"kind": "awg"}):
            self.assertIsNone(latency.endpoint(e))

    def test_dns_not_in_measurement_and_private_answer_skipped(self):
        target = ("2606:4700:4700::1111", 443, 0, 0)
        infos = [(socket.AF_INET, 1, 6, "", ("127.0.0.1", 443)), (socket.AF_INET6, 1, 6, "", target)]
        with patch.object(socket, "getaddrinfo", return_value=infos), patch.object(socket, "socket") as ctor, \
                patch.object(latency.time, "monotonic", side_effect=[2, 2.031]):
            self.assertEqual(latency.connect_ms(("example.org", 443)), 31)
            ctor.return_value.__enter__.return_value.connect.assert_called_once_with(target)

    def test_dedup_and_throttle(self):
        sampler = latency.Sampler()
        pool = [row(), row("copy"), row("off", "unused.example")]
        with patch.object(latency.threading, "Thread") as thread, patch.object(latency, "connect_ms", return_value=27):
            self.assertEqual(sampler.poll(pool, {"off"}), {})
            sampler.poll(pool, {"off"})
            thread.assert_called_once()
            sampler._measure(("example.org", 443))
            fresh = sampler.poll(pool, {"off"})
            self.assertEqual([v[0] for v in fresh.values()], [27, 27])
            thread.assert_called_once()
            self.assertFalse(sampler.poll([], set()))

    def test_sources_and_expiry(self):
        recs = {k: {"alive": True} for k in ("v", "dns", "awg", "ru")}
        pr = {"pool": [row(), row("dns"), {"id": "awg", "kind": "awg"}, {"id": "ru", "kind": "awg"}],
              "probed": {k: {"alive": True, "rtt": 341, "try_at": 999} for k in recs},
              "tcp": {"v": (30, 1000)}, "plan": {"socks": {"dns": True}, "http": [("awg", 1, "url")]}}
        latency.update(recs, pr, set(), 1000)
        def values(eid, now=1001):
            return latency.view(recs[eid], now, 300, 375)
        self.assertEqual(values("v"), dict(tcp_ms=30, http_ms=341, route_ms=375, rtt_ms=30, rtt_kind="tcp"))
        self.assertEqual(values("v", 1130)["rtt_kind"], "http")
        self.assertEqual(values("v", 1500)["rtt_kind"], "route")
        for eid in ("dns", "ru"):
            self.assertIsNone(values(eid)["http_ms"])
        self.assertIsNone(values("awg")["tcp_ms"])
        latency.update(recs, dict(pr, plan={}, probed={}, tcp={}), {"v"}, 1001)
        self.assertEqual(values("awg")["http_ms"], 341)
        self.assertIsNone(values("v")["tcp_ms"])

    def test_volatile_only(self):
        rec = {"latency": {"tcp_ms": 30, "tcp_ts": 1000}}
        with tempfile.TemporaryDirectory() as folder, patch.object(exits, "snapshot_path", return_value=folder+"/snap"), \
                patch.object(exits, "window_path", return_value=folder+"/win"):
            exits.save_snapshot({"exits": {"v": rec}})
            self.assertNotIn("latency", Path(folder, "snap").read_text())
            self.assertEqual(exits.load_snapshot()["exits"]["v"], rec)
