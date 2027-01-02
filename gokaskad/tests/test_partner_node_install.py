"""Offline provider continuation. Fake ssh, systemd, installer, package host and exit pool."""

import unittest
from pathlib import Path
from unittest import mock

from kaskad.errors import ConflictError
from kaskad.exit_providers import node_install as ni
from kaskad.gw.nodes import flow, sshc, store
from tests import fakes_gw, nodes_world as nw, test_nodes_flow

HOST = "93.184.216.34"  # Only a fixture value. FlowCase replaces ssh and ssh-keyscan.
FP = sshc.fingerprint(b"fake")


class InputTests(unittest.TestCase):
    def test_invalid_or_unapproved_never_starts(self):
        with mock.patch.object(store, "load", return_value={"nodes": []}), \
                mock.patch.object(sshc, "scan", return_value={"fp": FP}) as scan, \
                mock.patch.object(flow, "add") as add:
            for host in ("127.0.0.1", "169.254.169.254", "10.10.0.1", "100.64.0.2", "224.0.0.1",
                         "192.0.2.3", "::1", "vps.invalid", HOST + "\n", 1):
                password = bytearray(b"x")
                self.assertEqual(ni.install(host, password, print, host_key=FP)["code"], "invalid_target")
                self.assertEqual(password, b"\0")
            for product in ("", "goVLESS", "other", None, ["govless"]):
                secret = bytearray(b"sample")
                self.assertEqual(ni.install(HOST, secret, mock.Mock(), product=product)["code"], "invalid_target")
                self.assertFalse(any(secret))
            for port in (0, 65536, True, "22"):
                self.assertFalse(ni.install(HOST, bytearray(b"x"), print, port=port, host_key=FP)["ok"])
            for secret in ("str", b"bytes", None, bytearray(), bytearray(b"a\nb"), bytearray(b"a\0")):
                self.assertEqual(ni.install(HOST, secret, print, host_key=FP)["code"], "credentials_required")
            for fp in ("", "not-a-fingerprint", None):
                self.assertEqual(ni.install(HOST, bytearray(b"x"), mock.Mock(), host_key=fp)["code"],
                                 "host_key_required")
            scan.assert_not_called()
            for answer in (False, None, 1, "yes"):
                secret = bytearray(b"x")
                trust = mock.Mock(return_value=answer)
                self.assertEqual(ni.install(HOST, secret, mock.Mock(), trust=trust)["code"], "host_key_required")
                trust.assert_called_once_with(HOST, FP)
                self.assertEqual(secret, b"\0")
            add.assert_not_called()

    def test_wait_only_for_public_key_before_authentication(self):
        failure = sshc.SshError("E_SSH_CONNECT")
        with mock.patch.object(store, "load", return_value={"nodes": []}), mock.patch.object(flow, "add") as add, \
                mock.patch.object(sshc, "scan") as scan, mock.patch.object(ni.time, "sleep"):
            for failures, expected in (([failure, {"fp": FP}], "host_key_required"),
                                       ([failure]*5, "ssh_failed"), ([sshc.SshError("E_SSH_HOSTKEY")], "host_key_mismatch")):
                scan.reset_mock()
                scan.side_effect = failures
                password = bytearray(b"sample")
                trust = mock.Mock(return_value=False)
                result = ni.install(HOST, password, mock.Mock(), trust=trust)
                self.assertEqual(result["code"], expected)
                self.assertEqual(scan.call_count, len(failures))
                self.assertEqual(trust.call_count, int(expected == "host_key_required"))
                self.assertFalse(any(password))
                add.assert_not_called()

    def test_no_automatic_resolution(self):
        ui = ni._Fresh(bytearray(b"x"), FP, mock.Mock())
        with self.assertRaises(ConflictError):
            ui.password("")
        with self.assertRaises(ConflictError):
            ui.choose("", [], default=1, flag="--retake")
        clean = dict(who=dict(node="none", nid=None, user="none"), products={}, reserved=[], listen=[],
                     ufw=dict(active=False, limit22=False), conflicts=dict(whitevpn=False),
                     addrs=[dict(family=4, addr=HOST)])
        for delta in (dict(products={"govless": "1"}), dict(addrs=[]), dict(conflicts={"hostguard": True}),
                      dict(who={"node": "here"}), dict(ufw={"active": True}),
                      dict(listen=[dict(proto="udp", port=443, holder="other")])):
            with self.assertRaises(ConflictError):
                ui.what({"host": HOST}, dict(clean, **delta))

    def test_no_success_by_state_alone(self):
        iid, nid = "a" * 16, "n-12345678"
        exits = [{"id": "e-1", "family": 4}]
        node = dict(id=nid, host=HOST, port=22, addr4=HOST, fp=FP, iid=iid, bound=True, enrolled=True,
                    state="ready", exits=exits, products=[{"id": "goamnezia"}])
        task = dict(nid=nid, iid=iid, step="done", plan=1, tag_used=True, legs_ok=True, exits=exits)
        with mock.patch.object(store, "load", return_value={"nodes": [node]}), \
                mock.patch.object(store, "load_task") as read, mock.patch.object(flow, "check_legs", return_value=False):
            for delta in (dict(tag_used=False), dict(nid="n-87654321"), dict(exits=[]), dict(legs_ok=False), {}):
                read.return_value = dict(task, **delta)
                res = ni._wait(nid, iid, HOST, 22, FP, mock.Mock())
                self.assertFalse(res["ok"])
                self.assertEqual(res["exits_count"], 0)


class ProviderFlow(test_nodes_flow.FlowCase):
    def setUp(self):
        host = mock.patch.object(nw, "HOST", HOST)
        host.start()
        self.addCleanup(host.stop)
        super().setUp()
        self.shield = "scan=1\nvk=1\n"

        def start(runner, iid):
            self.gi = Path(self.w.R, "usr/local/bin/goinstall")
            self.gi.parent.mkdir(parents=True, exist_ok=True)
            self.gi.write_text('#!/bin/sh\ncase "$*" in "--version") echo "goInstaller 1.3.5";; '
                               '"--shield status") exit 0;; *) exit 64;; esac\n')
            self.gi.chmod(0o755)
            self.settings = Path(self.w.R, "opt/go-installer/shield/settings")
            self.settings.parent.mkdir(parents=True, exist_ok=True)
            self.settings.write_text(self.shield)
            flow.run(iid)

        service = mock.patch.object(flow, "service_start", start)
        service.start()
        self.addCleanup(service.stop)
        self.secret = bytearray(nw.PASSWORD.encode())
        self.events = []

    def test_unprotected_node_never_enters_pool_and_rechecks_without_reinstall(self):
        self.shield = "scan=1\nvk=0\n"
        leg = dict(id="e-0000000001", kind="awg", host=HOST + ":443", mark=257, index=1)
        with mock.patch.object(ni.pool, "pool", return_value=[leg]), \
                mock.patch.object(ni.pool, "http_probe", return_value={257: 20}), \
                mock.patch.object(flow, "add_exits", wraps=flow.add_exits) as publish:
            res = ni.install(HOST, self.secret, self.events.append, host_key=self.w.fp)
            self.assertEqual(res["code"], "protection_failed")
            self.assertTrue(res["goinstall_ok"])
            publish.assert_not_called()
            self.shield = "scan=1\nvk=1\n"
            self.assertTrue(ni.recheck(res["node_id"], HOST)["ok"])
            publish.assert_called_once()
            self.assertEqual(len(self.w.systemd_runs()), 1)

    def test_link_with_human_pin(self):
        trust = mock.Mock(return_value=True)
        leg = dict(id="e-0000000001", kind="awg", host=HOST + ":443", mark=257, index=1)
        with mock.patch.object(ni.pool, "pool", return_value=[leg]), \
                mock.patch.object(ni.pool, "http_probe", return_value={257: 20}) as http:
            res = ni.install(HOST, self.secret, self.events.append, trust=trust)
            self.assertTrue(res["traffic_ok"])
            self.assertTrue(ni.probe_node(res["node_id"], HOST))
            self.assertFalse(ni.probe_node(res["node_id"], "93.184.216.35"))
            self.assertFalse(ni.probe_node(HOST, HOST))
            self.assertEqual(http.call_count, 2)
            nid = res["node_id"]
            self.assertTrue(res["goinstall_ok"] and res["shield_ok"], res)
            self.assertEqual(ni.recheck(nid, HOST), res)
            with mock.patch.object(flow, "kaskad_session") as session:
                self.assertFalse(ni.recheck(nid, "93.184.216.35")["ok"])
                session.assert_not_called()
            with mock.patch.object(flow, "agent_call", return_value={"ok": False}):
                self.assertEqual(ni.recheck(nid, HOST)["code"], "protection_failed")
            iid = self.node(nid)["iid"]
            store.update_task(iid, shield_applied=False)
            self.assertEqual(ni.recheck(nid, HOST)["code"], "protection_failed")
            store.update_task(iid, shield_applied=True)
            self.settings.write_text("scan=1\nvk=0\n")
            bad = ni.recheck(nid, HOST)
            self.assertTrue(bad["goinstall_ok"])
            self.assertFalse(bad["shield_ok"])
            self.assertEqual(bad["code"], "protection_failed")
            self.settings.write_text("scan=1\nvk=1\n")
            self.gi.write_text(self.gi.read_text().replace("exit 0", "exit 3"))
            self.assertFalse(ni.recheck(nid, HOST)["shield_ok"])
            self.gi.unlink()
            self.assertFalse(ni.recheck(nid, HOST)["goinstall_ok"])
            self.assertEqual(len(self.w.systemd_runs()), 1)
            http.return_value = {258: 10}
            self.assertFalse(ni.probe_node(res["node_id"], HOST))
        trust.assert_called_once_with(HOST, self.w.fp)
        self.assertEqual(res["code"], "linked")
        self.assertEqual(self.events, ["ssh", "install", "bind", "check"])
        self.assertEqual(res["exits_count"], 1)
        self.assertTrue(res["ok"])
        self.assertFalse(any(self.secret))
        node = self.node(res["node_id"])
        self.assertEqual(node["exits"][0]["name"], "k-%s-awg3-v4" % node["iid"][:8])
        self.assertNoSecrets()

    def test_reality_without_domain_and_traffic_rerun(self):
        # The shared fake installer always emits TLS. Give this isolated Lite fixture
        # a synthetic Reality key and load it through the actual K3 pool parser.
        fakes_gw.install_parser()
        fakes_gw.write_pool([fakes_gw.VLESS_A.replace("198.51.100.20", HOST)])
        leg, = ni.pool.pool()
        self.assertTrue(ni.reality_leg(leg, HOST))
        self.assertFalse(ni.reality_leg(leg, "93.184.216.35"))
        tag = ni.xray.probe_tag(leg["id"])
        port = ni.xray.probe_port(leg)
        cfg = dict(outbounds=[leg["outbound"]],
                   inbounds=[dict(tag=tag, listen="127.0.0.1", port=port, protocol="socks")],
                   routing=dict(rules=[dict(inboundTag=[tag], outboundTag=leg["tag"])]))
        with mock.patch.object(self.w.hooks, "exit_add", return_value={"added": [{"id": leg["id"]}]}), \
                mock.patch.object(self.w.hooks, "coming", return_value=[leg["id"]]), \
                mock.patch.object(ni.xray, "_read_config", return_value=cfg), \
                mock.patch.object(ni.state, "load", return_value={}), mock.patch.object(ni.fetch, "guard_for"), \
                mock.patch.object(ni.fetch, "safe_get", return_value=dict(status=204, rx=150)) as get:
            res = ni.install(HOST, self.secret, self.events.append, host_key=self.w.fp, product="govless")
            self.assertEqual(res["code"], "linked")
            self.assertTrue(res["traffic_ok"])
            self.assertFalse(any(self.secret))
            self.assertEqual(self.events, ["ssh", "install", "bind", "check"])
            node = self.node(res["node_id"])
            self.assertEqual([(p["id"], p["mode"], p["domain"]) for p in node["products"]],
                             [("govless", "lite", None)])
            self.assertEqual(node["exits"][0]["kind"], "vless")
            self.assertEqual(node["exits"][0]["family"], 4)
            via = get.call_args.args[1]
            self.assertEqual((via.kind, via.port), ("xray", port))
            get.return_value = dict(status=403, rx=100)
            self.assertFalse(ni.probe_node(node["id"], HOST))
            cfg["outbounds"] = [dict(leg["outbound"], settings={})]
            self.assertFalse(ni.probe_node(node["id"], HOST))
            cfg["outbounds"] = [leg["outbound"]]
            cfg["routing"]["rules"][0]["outboundTag"] = "other"
            self.assertFalse(ni.probe_node(node["id"], HOST))
            self.assertEqual(get.call_count, 2)
            self.assertEqual(ni.recheck(node["id"], HOST)["code"], "check_failed")
            self.assertEqual(len(self.w.systemd_runs()), 1)

    def test_key_changed_after_approval(self):
        original = sshc.scan
        with mock.patch.object(sshc, "scan", side_effect=[{"fp": FP}, original(HOST, 22)]), \
                mock.patch.object(sshc, "Session") as session:
            res = ni.install(HOST, self.secret, self.events.append, trust=lambda *_: True)
            self.assertEqual(res["code"], "host_key_mismatch")
            self.assertFalse(any(self.secret))
            session.assert_not_called()

    def test_duplicate_during_confirmation_preserves_refusal(self):
        old = {"id": "n-12345678", "host": HOST, "state": "refused", "enrolled": False}

        def trust(*args):
            store.add_node(old)
            return True

        self.assertEqual(ni.install(HOST, self.secret, self.events.append, trust=trust)["code"], "conflict")
        self.assertEqual(store.load()["nodes"], [old])

    def test_duplicate_during_scan_stops_before_auth(self):
        old = {"id": "n-12345678", "host": "other", "addr4": HOST}

        def scan(*args):
            store.add_node(old)
            return {"fp": self.w.fp, "type": "ssh-ed25519"}

        with mock.patch.object(sshc, "scan", scan), mock.patch.object(sshc, "Session") as session:
            self.assertEqual(ni.install(HOST, self.secret, self.events.append, host_key=self.w.fp)["code"], "conflict")
            session.assert_not_called()
        self.assertEqual(store.load()["nodes"], [old])
