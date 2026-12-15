"""Node address selection and exit probes. TCP connections are real and confined to loopback."""
import json
import os
import select
import socket
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from kaskad.gw import exits, latency, xray
from kaskad.gw.nodes import flow
from tests.test_nodes_flow import FlowCase


class NodeFamilies(FlowCase):
    def test_ipv6_only_must_not_install_without_any_exit(self):
        self.w.facts(addr6=False)
        with self.assertRaises(flow.NodeError) as err:
            self.add(families=[6])
        self.assertEqual(err.exception.ncode, "E_ADDR6")
        self.assertIn("--family 4", str(err.exception))
        self.assertFalse(self.w.systemd_runs())
        self.assertFalse(self.w.leftovers())

    def test_ipv6_only_must_not_take_a_node_without_any_exit(self):
        self.w.facts(addr6=False)
        self.w.goinstall()
        with self.assertRaises(flow.NodeError) as err:
            self.add(families=[6], take=True)
        self.assertEqual(err.exception.ncode, "E_ADDR6")
        self.assertFalse(self.w.leftovers())

    def test_families_for_new_vless_and_both_awg_profiles(self):
        v4, v6 = "192.0.2.10", "2001:db8::a"
        opts = {"products": ["goamnezia", "govless"], "ref": "test", "gv_panel_port": 55443, "gv_sub_port": 55444,
                "ga_profiles": [flow.default_ga_profile(443), {"profile": "awg2", "line": "2.0", "port": 51820}]}
        info = {"addrs": [{"family": 4, "addr": v4}, {"family": 6, "addr": v6}]}
        self.assertEqual(flow._addrs(opts, info, v6), (v4, v6))
        self.assertEqual(flow._addrs(dict(opts, addr6="none"), info, v4), (v4, None))
        self.assertEqual(flow._addrs(dict(opts, families=[4, 6]), {"addrs": info["addrs"][:1]}, v4), (v4, None))
        for families in ([4], [6], [4, 6]):
            products = flow.wanted_products(opts, info, "0123456789abcdef", families)
            users = [u for p in products for u in p["users"]]
            self.assertEqual([(u["name"], u["family"]) for u in users], [
                ("k-01234567-%s-v%d" % (kind, f), f) for kind in ("awg3", "awg2", "vless") for f in families])


def _row(host, port):
    return {"id": "node", "kind": "xray", "proto": "vless",
            "outbound": {"protocol": "vless", "settings": {"vnext": [{"address": host, "port": port}]},
                         "streamSettings": {"network": "tcp", "sockopt": {"domainStrategy": "ForceIPv4"}}}}


class NodeSockets(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.cfg = Path(tmp.name, "xray.json")
        config = patch.object(xray, "config_path", return_value=str(self.cfg))
        config.start()
        self.addCleanup(config.stop)

    def publish(self, outbounds):
        # Match Xray's atomic config switch. Keep mtime identical to exercise
        # cache invalidation even for equal-size edits in one filesystem tick.
        pending = self.cfg.with_suffix(".new.json")
        pending.write_text(json.dumps({"outbounds": outbounds}))
        os.utime(pending, (100, 100))
        pending.replace(self.cfg)

    def listener(self, addr):
        family = socket.AF_INET6 if ":" in addr else socket.AF_INET
        try:
            s = socket.socket(family, socket.SOCK_STREAM)
            self.addCleanup(s.close)
            if family == socket.AF_INET6:
                s.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 1)
            s.bind((addr, 0))
        except OSError as exc:
            if family == socket.AF_INET6:
                self.skipTest("IPv6 loopback unavailable: %s" % exc)
            raise
        s.listen(4)
        s.settimeout(1)
        return s

    def sample(self, entry, answers, mp=None):
        # Replace only the DNS answers and the public-address check. The collector opens real sockets.
        sampler = latency.Sampler()
        with patch.object(socket, "getaddrinfo", return_value=answers), \
                patch.object(exits, "_probe_ip_ok", lambda ip, **kw: ip in ("127.0.0.1", "::1")):
            strategy = xray._outbound_for(entry, mp or {})["streamSettings"]["sockopt"]["domainStrategy"]
            end = time.monotonic() + 2
            while time.monotonic() < end:
                readings = sampler.poll([entry], set())
                if readings:
                    return strategy, readings[entry["id"]][0]
                time.sleep(0.005)
        self.fail("TCP measurement did not finish")

    def test_dual_stack_unreachable_a_is_not_measured_on_aaaa(self):
        v6 = self.listener("::1")
        port = v6.getsockname()[1]
        # Reserve the same IPv4 port without listening. IPv6 is available, IPv4 is not.
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as v4:
            v4.bind(("127.0.0.1", port))
            answers = [socket.getaddrinfo(ip, port, type=socket.SOCK_STREAM)[0] for ip in ("::1", "127.0.0.1")]
            entry = _row("dual.example.test", port)
            for order in (answers, answers[::-1]):
                self.assertEqual(self.sample(entry, order), ("ForceIPv4", None))
            self.assertFalse(select.select([v6], [], [], 0)[0])
            v4.listen(1)
            self.assertTrue(latency.valid(self.sample(entry, answers)[1]))
            self.assertEqual(select.select([v4, v6], [], [], 1)[0], [v4])

    def test_dns_change_does_not_override_the_active_outbound(self):
        v6 = self.listener("::1")
        port = v6.getsockname()[1]
        entry = dict(_row("dual.example.test", port), id="e-0123456789")
        entry["outbound"]["tag"] = exits.tag(entry["id"])
        answers = [socket.getaddrinfo(ip, port, type=socket.SOCK_STREAM)[0] for ip in ("127.0.0.1", "::1")]
        with patch.object(socket, "getaddrinfo", return_value=answers[1:]):
            ob = xray._outbound_for(entry, {})
        self.publish([ob])
        self.assertEqual(ob["streamSettings"]["sockopt"]["domainStrategy"], "ForceIPv6")
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as v4:
            v4.bind(("127.0.0.1", port))
            v4.listen(1)
            self.assertTrue(latency.valid(self.sample(entry, answers)[1]))
            self.assertEqual(select.select([v4, v6], [], [], 1)[0], [v6])

    def test_same_address_different_sources_and_change_during_poll(self):
        v4 = self.listener("127.0.0.1")
        port = v4.getsockname()[1]
        entries = [dict(_row("127.0.0.1", port), id=eid) for eid in ("e-0123456789", "e-012345678a")]
        good, gone = "127.0.0.1", "192.0.2.31"
        obs = [dict(e["outbound"], tag=exits.tag(e["id"]), sendThrough=src)
               for e, src in zip(entries, (good, gone))]
        self.publish(obs)
        sampler, targets = latency.Sampler(), {}
        a, b = (e["id"] for e in entries)
        end = time.monotonic() + 3
        with patch.object(exits, "_probe_ip_ok", side_effect=lambda ip, **kw: ip == good):
            while time.monotonic() < end:
                result = sampler.poll(entries, set(), targets)
                if len(result) == 2:
                    break
                time.sleep(0.005)
        self.assertNotEqual(targets[a], targets[b])
        self.assertTrue(latency.valid(result[a][0]))
        self.assertIsNone(result[b][0])
        conn, addr = v4.accept()
        conn.close()
        self.assertEqual(addr[0], good)
        self.assertFalse(select.select([v4], [], [], 0)[0])
        obs[0]["sendThrough"] = gone
        self.publish(obs)
        self.assertFalse(latency.matches(entries[0], targets[a]))
        records = {a: {"alive": True}}
        latency.update(records, dict(pool=entries, probed={}, tcp=result, tcp_targets=targets), set(), int(time.time()))
        self.assertIsNone(records[a]["latency"].get("tcp_ms"))

    def test_family_change_discards_both_cached_readings_until_new_probes(self):
        eid = "e-0123456789"
        entry = dict(_row("dual.example.test", 443), id=eid)
        public = exits.public(entry)
        rec = {"alive": True}
        probe = {"alive": True, "rtt": 250, "try_at": 100}
        pr = {"pool": [entry], "probed": {eid: probe}, "tcp": {eid: (13, 100)}}

        def switch(family):
            ob = dict(entry["outbound"], tag=exits.tag(eid),
                      streamSettings={"sockopt": {"domainStrategy": "ForceIPv%d" % family}})
            self.publish([ob])
            return latency.identity(entry)

        def readings(now):
            v = latency.view(rec, now, 600, None, public)
            return v["tcp_ms"], v["http_ms"]

        pr["tcp_targets"] = {eid: switch(6)}
        latency.update({eid: rec}, pr, set(), 100)
        self.assertEqual(readings(100), (13, 250))
        target = switch(4)
        self.assertNotEqual(target, pr["tcp_targets"][eid])
        self.assertEqual(readings(101), (None, None))
        latency.update({eid: rec}, pr, set(), 102)
        self.assertEqual(readings(102), (None, None))
        pr.update(tcp={eid: (22, 105)}, tcp_targets={eid: target})
        latency.update({eid: rec}, pr, set(), 106)
        self.assertEqual(readings(106), (22, None))
        probe.update(rtt=177, try_at=110)
        latency.update({eid: rec}, pr, set(), 111)
        self.assertEqual(readings(111), (22, 177))

    def test_aaaa_only_with_an_ipv4_source_or_ru_role_is_not_measured_on_ipv6(self):
        v6 = self.listener("::1")
        port = v6.getsockname()[1]
        answers = socket.getaddrinfo("::1", port, type=socket.SOCK_STREAM)
        entry = dict(_row("v6.example.test", port), id="e-0123456789")
        self.assertEqual(self.sample(dict(entry, role="ru"), answers), ("ForceIPv4", None))
        src = "192.0.2.10"
        ob = dict(entry["outbound"], tag=exits.tag(entry["id"]), sendThrough=src)
        self.publish([ob])
        mp = {"xsrc": {entry["id"]: src}}
        self.assertEqual(self.sample(entry, answers, mp), ("ForceIPv4", None))
        self.assertFalse(select.select([v6], [], [], 0)[0])

    def test_aaaa_only_tcp_does_not_imply_http_success(self):
        v6 = self.listener("::1")
        port = v6.getsockname()[1]
        entry = _row("v6.example.test", port)
        answers = socket.getaddrinfo("::1", port, type=socket.SOCK_STREAM)
        strategy, ms = self.sample(entry, answers)
        self.assertEqual(strategy, "ForceIPv6")
        self.assertTrue(latency.valid(ms))
        with v6.accept()[0] as client:
            self.assertEqual(client.getpeername()[0], "::1")
            self.assertEqual(client.recv(1), b"")
        rec = {"node": {"alive": True}}
        pr = {"pool": [entry], "tcp": {"node": (ms, 100)}, "probed": {"node": {"alive": False, "try_at": 100}}}
        latency.update(rec, pr, set(), 100)
        view = latency.view(rec["node"], 100, 60, None, entry)
        self.assertEqual((view["tcp_ms"], view["http_ms"]), (ms, None))
