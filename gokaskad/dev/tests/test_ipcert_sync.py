"""[q36 bugfix] kaskad-ipcert stale-IP auto-detection, panel/config.json sync, re-issue on tick(), and calm copy."""

import json
import os
import unittest
from unittest import mock

from kaskad import state, sysrun, util
from kaskad.i18n import use_lang
from kaskad.ipcert import ops, store
from kaskad.panel import conf
from tests.ipcert.fakeca import FakeCA
from tests.ipcert.test_ipcert import IP, IpCase, public_cfg

OLD_IP = "1.1.1.1"
NEW_IP = "9.9.9.9"
SEC_IP = "8.8.8.8"


class StaleIpSyncTest(IpCase):
    def _stub_net(self, addrs4, route_src, echo_ip=None):
        """Stub ``ip -4 -o addr show``, ``ip -4 route get 1.1.1.1``, and optional curl echo."""
        self.runner = sysrun.FakeRunner()
        addr_lines = "\n".join(
            "%d: eth0    inet %s/24 brd %s scope global eth0" % (i + 2, ip, ip)
            for i, ip in enumerate(addrs4)
        ) + "\n"
        self.runner.on(["ip", "-4", "-o", "addr", "show"], (0, addr_lines, ""))
        self.runner.on(["ip", "-6", "-o", "addr", "show"], (0, "", ""))
        self.runner.on(["ip", "-4", "route", "get", "1.1.1.1"],
                       (0, "1.1.1.1 via 10.0.0.1 dev eth0 src %s uid 0\n" % route_src, ""))
        if echo_ip is not None:
            self.runner.on(["curl"], (0, echo_ip + "\n", ""))

    def _save_gw_host(self, host):
        st = state.empty()
        st["gateway"]["host"] = host
        state.save(st)

    def test_stale_ip_detected_synced_and_reissued_on_tick(self):
        # Issue initial cert for OLD_IP (1.1.1.1)
        public_cfg(OLD_IP)
        self.issue()
        self.assertEqual(store.status(OLD_IP)["state"], "valid")

        # VPS IP changes to NEW_IP (9.9.9.9); gateway.host updated, panel/config.json still stale
        self._save_gw_host(NEW_IP)
        self._stub_net([NEW_IP], NEW_IP)

        # public_ip() is read-only: returns NEW_IP without mutating panel/config.json
        self.assertEqual(ops.public_ip(self.runner), NEW_IP)
        self.assertEqual(conf.load()["public"]["cert_host"], OLD_IP)
        self.assertEqual(ops.status(self.runner)["state"], "other_ip")

        # tick() syncs panel/config.json + access.json and re-issues cert for NEW_IP
        self.ca = FakeCA(NEW_IP)
        orig_issue = ops.issue
        with mock.patch.object(ops, "issue",
                               side_effect=lambda runner, ip=None, **kw: orig_issue(
                                   runner, ip=ip, crypto=self.crypto, transport=self.ca.transport,
                                   responder=self.standalone(), **kw)) as iss:
            res = ops.tick(self.runner)
        self.assertEqual(res["action"], "renewed")
        self.assertTrue(res["issued"])
        iss.assert_called_once_with(self.runner, ip=NEW_IP)
        cfg = conf.load()
        self.assertEqual((cfg["public"]["cert_host"], cfg["public"]["host"], cfg["public"]["bind"]),
                         (NEW_IP, NEW_IP, NEW_IP))
        self.assertEqual(store.status(NEW_IP)["state"], "valid")
        self.assertIsNotNone(conf.ip_cert())
        with open(conf.access_path(), encoding="utf-8") as f:
            self.assertEqual(json.load(f)["host"], NEW_IP)

    def test_stale_ip_healed_even_when_state_gateway_host_is_also_stale(self):
        public_cfg(OLD_IP)
        self._save_gw_host(OLD_IP)
        self._stub_net([NEW_IP], NEW_IP)

        self.assertEqual(ops.public_ip(self.runner), NEW_IP)
        got = ops.sync_public_ip(self.runner)
        self.assertTrue(got["changed"])
        self.assertEqual(got["old_ip"], OLD_IP)
        self.assertEqual(got["ip"], NEW_IP)
        self.assertEqual(conf.load()["public"]["cert_host"], NEW_IP)
        self.assertEqual(conf.load()["public"]["host"], NEW_IP)
        self.assertEqual(conf.load()["public"]["bind"], NEW_IP)

    def test_valid_secondary_server_ip_is_never_clobbered(self):
        # Multi-IP VPS: host has both NEW_IP (route src / gateway.host) and SEC_IP (configured in panel/config.json)
        public_cfg(SEC_IP)
        self._save_gw_host(NEW_IP)
        self._stub_net([NEW_IP, SEC_IP], NEW_IP)

        self.assertEqual(ops.public_ip(self.runner), SEC_IP)
        got = ops.sync_public_ip(self.runner)
        self.assertFalse(got["changed"])
        self.assertEqual(conf.load()["public"]["cert_host"], SEC_IP)
        self.assertEqual(conf.load()["public"]["host"], SEC_IP)

    def test_domain_hostnames_are_never_clobbered(self):
        # host is a domain, cert_host is stale IP -> ONLY cert_host updated
        conf.save({"schema": 1, "public": {"on": True, "port": 41234, "bind": OLD_IP,
                                           "host": "vpn.example.com", "cert_host": OLD_IP}})
        self._stub_net([NEW_IP], NEW_IP)
        got = ops.sync_public_ip(self.runner)
        self.assertTrue(got["changed"])
        self.assertEqual(conf.load()["public"]["host"], "vpn.example.com")
        self.assertEqual(conf.load()["public"]["cert_host"], NEW_IP)
        self.assertEqual(conf.load()["public"]["bind"], NEW_IP)

        # Both host and cert_host are domains -> neither is overwritten
        conf.save({"schema": 1, "public": {"on": True, "port": 41234, "bind": NEW_IP,
                                           "host": "vpn.example.com", "cert_host": "vpn.example.com"}})
        got2 = ops.sync_public_ip(self.runner)
        self.assertFalse(got2["changed"])
        self.assertEqual(conf.load()["public"]["host"], "vpn.example.com")
        self.assertEqual(conf.load()["public"]["cert_host"], "vpn.example.com")

    def test_nat_vps_keeps_private_bind_and_updates_when_public_ip_changes(self):
        conf.save({"schema": 1, "public": {"on": True, "port": 41234, "bind": "10.0.0.5",
                                           "host": OLD_IP, "cert_host": OLD_IP}})
        # Unchanged NAT IP (echo agrees with OLD_IP): no update
        self._stub_net(["10.0.0.5"], "10.0.0.5", echo_ip=OLD_IP)
        self.assertEqual(ops.public_ip(self.runner), OLD_IP)
        self.assertFalse(ops.sync_public_ip(self.runner)["changed"])

        # NAT Elastic IP changed to NEW_IP: host & cert_host updated, private bind preserved!
        self._stub_net(["10.0.0.5"], "10.0.0.5", echo_ip=NEW_IP)
        self.assertEqual(ops.public_ip(self.runner), NEW_IP)
        got = ops.sync_public_ip(self.runner)
        self.assertTrue(got["changed"])
        pub = conf.load()["public"]
        self.assertEqual((pub["bind"], pub["host"], pub["cert_host"]), ("10.0.0.5", NEW_IP, NEW_IP))

    def test_domain_gateway_ipcert_issue_and_serving_status_without_explicit_ip(self):
        """KT1-S1 + KT1-M1: when gateway.host and public.host/cert_host are a domain, ipcert issue (no --ip)
        resolves the server's global IPv4 via bind / detect_host and ipcert status reports serving=True."""
        self._save_gw_host("gw.example.com")
        conf.save({"schema": 1, "public": {"on": True, "port": 34918, "bind": NEW_IP,
                                           "host": "gw.example.com", "cert_host": "gw.example.com"}})
        self._stub_net([NEW_IP], NEW_IP)
        self.runner.on(["systemctl"], (0, "", ""))
        self.ca = FakeCA(NEW_IP)

        self.assertEqual(ops.public_ip(self.runner), NEW_IP)
        res = self.issue()  # no explicit ip= argument!
        self.assertTrue(res["ok"])
        self.assertTrue(res["issued"])
        self.assertEqual(res["cert"]["ip"], NEW_IP)
        self.assertEqual(res["cert"]["state"], "valid")

        # Domain hostnames in panel/config.json remain intact while panel serves the issued IP cert
        pub = conf.load()["public"]
        self.assertEqual((pub["host"], pub["cert_host"], pub["bind"]),
                         ("gw.example.com", "gw.example.com", NEW_IP))
        self.assertIsNotNone(conf.ip_cert())
        st = ops.status(self.runner)
        self.assertEqual(st["state"], "valid")
        self.assertEqual(st["for_ip"], NEW_IP)
        self.assertTrue(st["needed"])
        self.assertIs(st["serving"], True)

    def test_nat_domain_gateway_ipcert_issue_falls_back_to_detect_host(self):
        """KT1-S1 + KT1-M1 (1:1 NAT + domain): private bind + domain host falls back to net.detect_host echo IP."""
        self._save_gw_host("gw.example.com")
        conf.save({"schema": 1, "public": {"on": True, "port": 34918, "bind": "10.0.0.5",
                                           "host": "gw.example.com", "cert_host": "gw.example.com"}})
        self._stub_net(["10.0.0.5"], "10.0.0.5", echo_ip=NEW_IP)
        self.runner.on(["systemctl"], (0, "", ""))
        self.ca = FakeCA(NEW_IP)

        self.assertEqual(ops.public_ip(self.runner), NEW_IP)
        res = self.issue()
        self.assertTrue(res["issued"])
        self.assertEqual(res["cert"]["ip"], NEW_IP)
        st = ops.status(self.runner)
        self.assertEqual(st["state"], "valid")
        self.assertEqual(st["for_ip"], NEW_IP)
        self.assertIs(st["serving"], True)

    def test_calm_certificate_copy_in_ipcert_catalog(self):
        for lang in ("ru", "en"):
            p = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                             "lib", "kaskad", "i18n", "catalog", lang, "ipcert.json")
            with open(p, encoding="utf-8") as f:
                cat = json.load(f)
            all_text = "\n".join(cat.values()).lower()
            self.assertNotIn("не защищено", all_text)
            self.assertNotIn("not secure", all_text)
            with use_lang(lang):
                self.assertIn("encrypted" if lang == "en" else "зашифрован", cat["ipcert.cli.serving_own"].lower())
                self.assertIn("encrypted" if lang == "en" else "зашифрован", cat["ipcert.cli.serving_until"].lower())
                self.assertIn("ipcert.log.ip_synced", cat)


if __name__ == "__main__":
    unittest.main()
