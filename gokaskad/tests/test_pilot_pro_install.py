"""Pro pilot with synthetic DNS, provider, SSH, installer and HTTP transport."""
import unittest
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

from kaskad.exit_providers import aeza_trial, node_install as ni
from kaskad.gw.nodes import flow, store
from tests import fakes_gw, nodes_world as nw, test_nodes_flow

HOST = "93.184.216.34"
DOMAIN = "exit.example.com"


class Validation(unittest.TestCase):
    def test_fail_closed_before_ssh(self):
        with patch.object(flow.HOOKS, "dns_query") as dns, patch.object(flow, "add") as add, \
                patch.object(ni.sshc, "scan") as scan, patch.object(store, "load", return_value={"nodes": []}):
            def check(domain, code):
                pwd = bytearray(b"synthetic")
                res = ni.install(HOST, pwd, lambda _: None, domain=domain, trust=lambda *_: True)
                self.assertEqual(res["code"], code)
                self.assertFalse(any(pwd))

            for value in (None, False, HOST, ".com", "private.local", "private.example", "box.home.arpa",
                          "local", "bad..com", "www.-bad.com", "x"*64 + ".com", "*.example.com", "http://a.com",
                          "exit.com.", "shop.invalid", "exit.com\n", "example.12"):
                check(value, "invalid_target")
            dns.assert_not_called()
            for a, aaaa in ((None, None), (("ok", []), None), (("ok", [HOST, "93.184.216.35"]), None),
                            (("fail", [HOST]), None), (("ok", [HOST]), ("fail", [])),
                            (("ok", [HOST]), ("nxdomain", [])), (("ok", [HOST]), ("ok", ["2001:db8::1"])),
                            (("ok", [HOST]), None), (("ok", [HOST]), OSError())):
                dns.side_effect = [a, aaaa]
                check(DOMAIN, "dns_mismatch")
            scan.assert_not_called()
            add.assert_not_called()

    def test_mode_and_tls_pins(self):
        pin = {"product": "govless", "domain": DOMAIN}
        good = dict(id="govless", mode="pro", domain=DOMAIN)
        for change in (dict(mode="lite"), dict(id="goamnezia"), dict(domain="other.example.com"), dict(domain=None)):
            self.assertFalse(flow.pilot_product_ok([dict(good, **change)], pin))
        for address in (HOST, DOMAIN):
            outbound = dict(protocol="vless", settings=dict(vnext=[dict(address=address, port=443)]),
                            streamSettings=dict(network="tcp", security="tls", tlsSettings=dict(serverName=DOMAIN)))
            self.assertTrue(flow.pilot_tls_ok(outbound, HOST, DOMAIN))
            for change in (dict(allowInsecure=True), dict(serverName="foreign.example.com"),
                           dict(verifyPeerCertByName="foreign.example.com"), dict(pinnedPeerCertSha256="other")):
                bad = deepcopy(outbound)
                bad["streamSettings"]["tlsSettings"].update(change)
                self.assertFalse(flow.pilot_tls_ok(bad, HOST, DOMAIN))
            outbound["settings"]["vnext"][0]["address"] = "93.184.216.35"
            self.assertFalse(flow.pilot_tls_ok(outbound, HOST, DOMAIN))


class ProFlow(test_nodes_flow.FlowCase):
    def setUp(self):
        host = patch.object(nw, "HOST", HOST)
        host.start()
        self.addCleanup(host.stop)
        super().setUp()
        self.aaaa = []
        self.protected = False
        for p in (patch.object(flow, "service_start", self.start),
                  patch.object(flow, "pilot_certificate_ok", return_value=True),
                  patch.object(flow.HOOKS, "dns_query", side_effect=self.dns)):
            p.start()
            self.addCleanup(p.stop)

    def dns(self, name, qtype):
        self.assertEqual(name, DOMAIN)
        return "ok", [HOST] if qtype == 1 else self.aaaa

    def start(self, runner, iid):
        gi = Path(self.w.R, "usr/local/bin/goinstall")
        gi.parent.mkdir(parents=True, exist_ok=True)
        gi.write_text('#!/bin/sh\ncase "$*" in "--version") echo "goInstaller 1.3.5";; '
                      '"--shield status") exit 0;; *) exit 64;; esac\n')
        gi.chmod(0o755)
        settings = Path(self.w.R, "opt/go-installer/shield/settings")
        settings.parent.mkdir(parents=True, exist_ok=True)
        settings.write_text("scan=1\nvk=%d\n" % self.protected)
        flow.run(iid)

    def install(self, product):
        return ni.install(HOST, bytearray(nw.PASSWORD.encode()), lambda _: None,
                          host_key=self.w.fp, product=product, domain=DOMAIN)

    def test_amnezia_pro_resume(self):
        leg = dict(id="e-0000000001", kind="awg", host=HOST + ":443", mark=257, index=1)
        with patch.object(ni.pool, "pool", return_value=[leg]), \
                patch.object(ni.pool, "http_probe", return_value={257: 20}), \
                patch.object(flow, "add_exits", wraps=flow.add_exits) as publish:
            res = self.install("goamnezia")
            self.assertEqual(res["code"], "protection_failed", res)
            nid = res["node_id"]
            self.protected = True
            self.aaaa = ["2001:db8::1"]
            self.assertEqual(ni.recheck(nid, HOST)["code"], "dns_mismatch")
            publish.assert_not_called()
            self.aaaa = []
            self.assertTrue(ni.recheck(nid, HOST)["ok"])
            publish.assert_called_once()
            self.assertEqual(len(self.w.systemd_runs()), 1)
            node = self.node(nid)
            self.assertEqual(store.load_task(node["iid"])["pilot"]["domain"], DOMAIN)
            self.assertEqual(node["products"][0]["mode"], "pro")
            store.update_node(nid, products=[dict(node["products"][0], domain="foreign.example.com")])
            with patch.object(flow, "kaskad_session") as ssh:
                self.assertFalse(ni.recheck(nid, HOST)["ok"])
                self.assertFalse(ni.probe_node(nid, HOST))
                ssh.assert_not_called()

    def test_no_publication_without_trusted_certificate(self):
        self.protected = True
        with patch.object(flow, "pilot_certificate_ok", return_value=False), patch.object(flow, "add_exits") as publish:
            result = self.install("goamnezia")
            self.assertEqual(result["code"], "check_failed")
            publish.assert_not_called()
            self.assertEqual(ni.recheck(result["node_id"], HOST)["code"], "check_failed")
            publish.assert_not_called()

    def test_dns_changed_before_publish(self):
        self.protected = True
        leg = dict(id="e-0000000001", kind="awg", host=HOST, mark=257, index=1)
        with patch.object(ni.pool, "pool", return_value=[leg]), \
                patch.object(ni.pool, "http_probe", return_value={257: 20}), \
                patch.object(flow, "add_exits", wraps=flow.add_exits) as publish:
            with patch.object(flow, "pilot_dns_ok", side_effect=[True, True, False]):
                res = self.install("goamnezia")
            self.assertEqual(res["code"], "dns_mismatch")
            publish.assert_not_called()
            self.assertTrue(ni.recheck(res["node_id"], HOST)["ok"])
            publish.assert_called_once()
            self.assertEqual(len(self.w.systemd_runs()), 1)

    def test_vless_pro_tls(self):
        self.protected = True
        fakes_gw.install_parser()
        fakes_gw.write_pool(["vless://00000000-0000-4000-8000-000000000001@%s:443?security=tls&sni=%s" % (HOST, DOMAIN)])
        leg, = ni.pool.pool()
        tag = ni.xray.probe_tag(leg["id"])
        cfg = dict(outbounds=[deepcopy(leg["outbound"])],
                   inbounds=[dict(tag=tag, listen="127.0.0.1", port=ni.xray.probe_port(leg), protocol="socks")],
                   routing=dict(rules=[dict(inboundTag=[tag], outboundTag=leg["tag"])]))
        with patch.object(self.w.hooks, "exit_add", return_value={"added": [{"id": leg["id"]}]}), \
                patch.object(self.w.hooks, "coming", return_value=[leg["id"]]), \
                patch.object(ni.xray, "_read_config", return_value=cfg), \
                patch.object(ni.state, "load", return_value={}), patch.object(ni.fetch, "guard_for"), \
                patch.object(ni.fetch, "safe_get", return_value=dict(status=204, rx=150)) as get:
            res = self.install("govless")
            self.assertEqual(res["code"], "linked", res)
            nid = res["node_id"]
            self.assertEqual(ni.recheck(nid, HOST), res)
            row = dict(node=nid, host=HOST, node_product="govless", domain=DOMAIN, last=0, since=0)
            with patch.object(ni.pool, "load_snapshot", return_value={"exits": {leg["id"]: {"state": "ok"}}}):
                self.assertTrue(aeza_trial._probe(row))
                self.assertIsNone(aeza_trial._probe(dict(row, domain="other.example.com")))
            self.aaaa = ["2001:db8::1"]
            self.assertFalse(ni.probe_node(nid, HOST))
            self.aaaa = []
            cfg["outbounds"][0]["streamSettings"]["tlsSettings"]["allowInsecure"] = True
            self.assertFalse(ni.probe_node(nid, HOST))
            self.assertEqual(get.call_count, 3)
