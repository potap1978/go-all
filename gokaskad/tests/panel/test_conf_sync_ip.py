"""Unit tests for panel.conf.local_ips and panel.conf.sync_public_ip ([q36] / Wave 2 migration helper)."""

import json
import os
import unittest

from kaskad import sysrun
from kaskad.panel import conf
from tests.helpers import RootCase


class ConfSyncPublicIpTest(RootCase):
    def setUp(self):
        super().setUp()
        self.runner = sysrun.FakeRunner()

    def test_local_ips_none_when_unavailable_and_filters_special_addrs(self):
        self.assertIsNone(conf.local_ips(None))
        self.assertIsNone(conf.local_ips(self.runner))
        self.runner.on(["ip", "-4", "-o", "addr", "show"], (0, "\n".join([
            "1: lo    inet 127.0.0.1/8 scope host lo",
            "2: eth0  inet 169.254.1.2/16 scope link eth0",
            "2: eth0  inet 224.0.0.1/4 scope global eth0",
            "2: eth0  inet 9.9.9.9/24 scope global eth0",
            "3: eth1  inet 10.0.0.5/24 scope global eth1",
        ]) + "\n", ""))
        self.runner.on(["ip", "-6", "-o", "addr", "show"], (0, "\n".join([
            "2: eth0  inet6 2001:db8::1/64 scope global",
            "2: eth0  inet6 2001:db8::2/64 scope global temporary dynamic",
            "2: eth0  inet6 2001:db8::3/64 scope global deprecated",
            "2: eth0  inet6 fe80::1/64 scope link",
        ]) + "\n", ""))
        got = conf.local_ips(self.runner)
        self.assertEqual(got, {"9.9.9.9", "10.0.0.5", "2001:db8::1"})

    def test_sync_public_ip_no_config_and_invalid_ip_are_noops(self):
        self.assertFalse(conf.sync_public_ip(self.runner, "9.9.9.9")["changed"])
        self.assertFalse(os.path.exists(conf.config_path()))
        conf.save({"schema": 1, "public": {"on": True, "port": 41234, "bind": "1.1.1.1",
                                           "host": "1.1.1.1", "cert_host": "1.1.1.1"}})
        self.assertFalse(conf.sync_public_ip(self.runner, "not-an-ip")["changed"])
        self.assertEqual(conf.load()["public"]["cert_host"], "1.1.1.1")

    def test_sync_public_ip_updates_stale_fields_and_writes_access(self):
        conf.save({"schema": 1, "public": {"on": True, "port": 41234, "bind": "1.1.1.1",
                                           "host": "1.1.1.1", "cert_host": "1.1.1.1"}})
        self.runner.on(["ip", "-4", "-o", "addr", "show"],
                       (0, "2: eth0 inet 9.9.9.9/24 scope global eth0\n", ""))
        self.runner.on(["ip", "-6", "-o", "addr", "show"], (0, "", ""))
        self.runner.on(["ip", "-4", "route", "get", "1.1.1.1"],
                       (0, "1.1.1.1 via 10.0.0.1 dev eth0 src 9.9.9.9 uid 0\n", ""))
        res = conf.sync_public_ip(self.runner, "9.9.9.9")
        self.assertTrue(res["changed"])
        self.assertEqual(res["old_ip"], "1.1.1.1")
        self.assertEqual(set(res["updated"]), {"cert_host", "host", "bind"})
        with open(conf.access_path(), encoding="utf-8") as f:
            acc = json.load(f)
        self.assertEqual(acc["host"], "9.9.9.9")

    def test_sync_public_ip_bind_only_sets_old_ip_to_cur_bind(self):
        """P1: when only public.bind changed (domain in host/cert_host), old_ip is cur_bind (never None/?)."""
        conf.save({"schema": 1, "public": {"on": True, "port": 41234, "bind": "1.1.1.1",
                                           "host": "vpn.example.com", "cert_host": "vpn.example.com"}})
        self.runner.on(["ip", "-4", "-o", "addr", "show"],
                       (0, "2: eth0 inet 9.9.9.9/24 scope global eth0\n", ""))
        self.runner.on(["ip", "-6", "-o", "addr", "show"], (0, "", ""))
        self.runner.on(["ip", "-4", "route", "get", "1.1.1.1"],
                       (0, "1.1.1.1 via 10.0.0.1 dev eth0 src 9.9.9.9 uid 0\n", ""))
        res = conf.sync_public_ip(self.runner, "9.9.9.9")
        self.assertTrue(res["changed"])
        self.assertEqual(res["updated"], ["bind"])
        self.assertEqual(res["old_ip"], "1.1.1.1")
        self.assertEqual(conf.load()["public"]["bind"], "9.9.9.9")
        self.assertEqual(conf.load()["public"]["host"], "vpn.example.com")
        self.assertEqual(conf.load()["public"]["cert_host"], "vpn.example.com")


if __name__ == "__main__":
    unittest.main()
