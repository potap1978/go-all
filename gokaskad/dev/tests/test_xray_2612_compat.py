"""Regression tests for Xray 26.12.22+ flat outbound schema & bidirectional core upgrade/rollback compatibility."""

import base64
import copy
import hashlib
import json
import os
import socket
import stat
import struct
import subprocess
import tempfile
import threading
import time
import unittest
from unittest import mock

from kaskad import nft, paths, secrets, state, sysrun, util
from kaskad.errors import KaskadError
from kaskad.exit_providers import node_install
from kaskad.gw import exit_tt, exits, latency, net, pins as PN, proxy_exit, xcount, xray
from kaskad.gw.nodes import flow
from tests import fakes_gw, realbin
from tests.gw.test_w1w2_gap_a import _FakeResp, _build_xray_zip
from tests.gwcase import GwCase


UUID_A = "11111111-2222-3333-4444-555555555555"
UUID_B = "22222222-3333-4444-5555-666666666666"


def _has_legacy_nested_outbound(cfg):
    for ob in (cfg or {}).get("outbounds") or ():
        if not isinstance(ob, dict) or ob.get("protocol") not in xray.FLAT_OUTBOUND_PROTOS:
            continue
        s = ob.get("settings") or {}
        if "vnext" in s or "servers" in s or "mux" in ob:
            return True
    return False


def _has_flat_2612_outbound(cfg):
    for ob in (cfg or {}).get("outbounds") or ():
        if not isinstance(ob, dict) or ob.get("protocol") not in xray.FLAT_OUTBOUND_PROTOS:
            continue
        s = ob.get("settings") or {}
        if "multiplex" in s or ("vnext" not in s and "servers" not in s and "address" in s):
            return True
    return False


class Xray2612SchemaUnitTest(GwCase):
    def test_version_cutoff_and_lossless_roundtrip_all_protocols(self):
        for legacy_ver in ("26.3.27", "v26.3.27", "26.10.31", "26.11.9", (26, 3, 27), (26, 11, 99)):
            self.assertFalse(xray.uses_flat_outbounds(legacy_ver), legacy_ver)
        for flat_ver in ("26.12.0", "26.12.22", "v26.12.22", "27.1.0", (26, 12, 0), (26, 12, 22)):
            self.assertTrue(xray.uses_flat_outbounds(flat_ver), flat_ver)

        parser = exits.load_parser(self.w.runner)
        vless_vision = parser.vless_outbound(fakes_gw.VLESS_A, "gx-vl-vis", 1360)
        vless_ws = parser.vless_outbound(
            "vless://%s@ws.example.com:443?security=tls&type=ws&path=%%2Fws&sni=ws.example.com#ws" % UUID_A,
            "gx-vl-ws", 1360,
        )
        vless_lvl = copy.deepcopy(vless_vision)
        vless_lvl["settings"]["vnext"][0]["users"][0]["level"] = 2
        vless_lvl["sendThrough"] = "198.51.100.10"
        vless_lvl["streamSettings"]["sockopt"]["mark"] = 0x401

        vmess_ob = {
            "tag": "gx-vm", "protocol": "vmess",
            "settings": {"vnext": [{"address": "vm.example.com", "port": 443,
                                    "users": [{"id": UUID_A, "security": "auto"}]}]},
            "streamSettings": {"network": "tcp", "security": "tls",
                               "tlsSettings": {"serverName": "vm.example.com"},
                               "sockopt": {"domainStrategy": "ForceIPv4"}},
        }
        trojan_ob = {
            "tag": "gx-tr", "protocol": "trojan",
            "settings": {"servers": [{"address": "tr.example.com", "port": 8443, "password": "secret"}]},
            "streamSettings": {"network": "tcp", "security": "tls",
                               "tlsSettings": {"serverName": "tr.example.com"},
                               "sockopt": {"domainStrategy": "ForceIPv4"}},
        }
        ss_ob = {
            "tag": "gx-ss", "protocol": "shadowsocks",
            "settings": {"servers": [{"address": "ss.example.com", "port": 8388,
                                      "method": "aes-256-gcm", "password": "pw"}]},
            "streamSettings": {"sockopt": {"domainStrategy": "ForceIPv4"}},
        }
        socks_auth = proxy_exit.outbound("socks5://alice:s3cr3t@198.51.100.20:1080?udp=1#sk", "gx-sk", 1360)
        socks_noauth = proxy_exit.outbound("socks5://198.51.100.21:1080#sk0", "gx-sk0", 1360)
        tt_ob = exit_tt.outbound({"id": "e-1234567890", "tag": "gx-e-1234567890", "index": 1,
                                  "line": "tt://dummy"}, idx=1)
        http_auth = proxy_exit.outbound("http-proxy://bob:p4ss@198.51.100.22:8080#hp", "gx-hp", 1360)
        http_hdr = copy.deepcopy(http_auth)
        http_hdr["settings"]["headers"] = {"User-Agent": "Kaskad"}
        hy2_ob = {
            "tag": "gx-hy2", "protocol": "hysteria",
            "settings": {"version": 2, "address": "hy2.example.com", "port": 443},
            "streamSettings": {"network": "hysteria"},
        }
        freedom_ob = {"tag": "direct", "protocol": "freedom", "settings": {"domainStrategy": "UseIPv4"}}

        samples = [
            vless_vision, vless_ws, vless_lvl, vmess_ob, trojan_ob, ss_ob,
            socks_auth, socks_noauth, tt_ob, http_auth, http_hdr, hy2_ob, freedom_ob,
        ]
        for orig in samples:
            flat_py = xray.adapt_outbound(orig, flat=True)
            flat_ep = parser.adapt_outbound(orig, flat=True)
            self.assertEqual(flat_py, flat_ep, orig["tag"])
            if orig["protocol"] in xray.FLAT_OUTBOUND_PROTOS:
                self.assertNotIn("vnext", flat_py["settings"], orig["tag"])
                self.assertNotIn("servers", flat_py["settings"], orig["tag"])
                self.assertNotIn("mux", flat_py, orig["tag"])
                self.assertIn("address", flat_py["settings"], orig["tag"])
                self.assertIn("port", flat_py["settings"], orig["tag"])
            back_py = xray.adapt_outbound(flat_py, flat=False)
            back_ep = parser.adapt_outbound(flat_ep, flat=False)
            self.assertEqual(back_py, orig, orig["tag"])
            self.assertEqual(back_ep, orig, orig["tag"])
            self.assertEqual(xray.adapt_outbound(flat_py, flat=True), flat_py, orig["tag"])

        # Check exact VLESS multiplex mapping (Vision UDP:443 reject vs plain WS UDP:443 allow)
        flat_vis = xray.adapt_outbound(vless_vision, flat=True)
        self.assertEqual(
            flat_vis["settings"]["multiplex"],
            {"maxInnerConns": 0, "xudpMaxInnerConns": 64, "xudpProxyUDP443": "reject"},
        )
        self.assertEqual(flat_vis["settings"]["flow"], "xtls-rprx-vision")
        self.assertEqual(flat_vis["settings"]["encryption"], "none")
        self.assertEqual(flat_vis["settings"]["id"], UUID_A if UUID_A in fakes_gw.VLESS_A else flat_vis["settings"]["id"])

        flat_ws = xray.adapt_outbound(vless_ws, flat=True)
        self.assertEqual(
            flat_ws["settings"]["multiplex"],
            {"maxInnerConns": 0, "xudpMaxInnerConns": 64, "xudpProxyUDP443": "allow"},
        )
        self.assertNotIn("flow", flat_ws["settings"])

    def test_internal_readers_handle_both_vnext_and_flat_settings(self):
        parser = exits.load_parser(self.w.runner)
        ob_vnext = parser.vless_outbound(fakes_gw.VLESS_A, "gx-e-1234567890", 1360)
        ob_flat = xray.adapt_outbound(ob_vnext, flat=True)

        # _vless_flow
        self.assertEqual(xray._vless_flow(ob_vnext), "xtls-rprx-vision")
        self.assertEqual(xray._vless_flow(ob_flat), "xtls-rprx-vision")

        # xcount.vision & xcount.outbound mark injection
        self.assertTrue(xcount.vision(ob_vnext))
        self.assertTrue(xcount.vision(ob_flat))
        row_flat = {"id": "e-1234567890", "kind": "xray", "proto": "vless", "outbound": ob_flat, "xmark": 0x405}
        self.assertTrue(xcount.eligible(row_flat))
        marked = xcount.outbound(ob_flat, row_flat)
        self.assertEqual(marked["streamSettings"]["sockopt"]["mark"], 0x405)

        # exits.outbound_server & latency.endpoint
        self.assertEqual(exits.outbound_server(ob_vnext), exits.outbound_server(ob_flat))
        self.assertEqual(
            latency.endpoint({"kind": "xray", "proto": "vless", "outbound": ob_vnext}),
            latency.endpoint({"kind": "xray", "proto": "vless", "outbound": ob_flat}),
        )

        # flow.pilot_tls_ok & node_install._socks_bound when xray.json on disk is flat 26.12.22
        pro_link = ("vless://%s@node.example.com:443?security=tls&type=tcp&flow=xtls-rprx-vision"
                    "&sni=node.example.com#pro" % UUID_A)
        pro_vnext = parser.vless_outbound(pro_link, "gx-e-abcdef0123", 1360)
        pro_vnext["streamSettings"]["tlsSettings"]["verifyPeerCertByName"] = "node.example.com"
        pro_flat = xray.adapt_outbound(pro_vnext, flat=True)
        self.assertTrue(flow.pilot_tls_ok(pro_vnext, "203.0.113.50", "node.example.com"))
        self.assertTrue(flow.pilot_tls_ok(pro_flat, "203.0.113.50", "node.example.com"))

        os.makedirs(os.path.dirname(xray.config_path()), 0o700, exist_ok=True)
        disk_cfg = {
            "inbounds": [{"tag": "probe-e-abcdef0123", "listen": "127.0.0.1", "port": 12701, "protocol": "socks"}],
            "outbounds": [pro_flat],
            "routing": {"rules": [{"inboundTag": ["probe-e-abcdef0123"], "outboundTag": "gx-e-abcdef0123"}]},
        }
        util.atomic_write(xray.config_path(), util.json_text(disk_cfg), 0o600)
        leg = {"id": "e-abcdef0123", "tag": "gx-e-abcdef0123", "outbound": pro_vnext}
        self.assertTrue(node_install._socks_bound(leg, 12701, "203.0.113.50", "node.example.com"))

    def test_render_and_hot_calls_ado_emit_flat_for_2612_and_vnext_for_2603(self):
        st = self.scenario()
        fakes_gw.write_pool([fakes_gw.VLESS_A, fakes_gw.VLESS_B])
        pool = exits.pool(self.w.runner)
        sec = secrets.load()

        cfg_2603 = xray.render(st, sec, pool, ["203.0.113.10"], xray_version="26.3.27")
        cfg_2612 = xray.render(st, sec, pool, ["203.0.113.10"], xray_version="26.12.22")
        self.assertTrue(_has_legacy_nested_outbound(cfg_2603))
        self.assertFalse(_has_flat_2612_outbound(cfg_2603))
        self.assertFalse(_has_legacy_nested_outbound(cfg_2612))
        self.assertTrue(_has_flat_2612_outbound(cfg_2612))

        # Round-trip adapting the entire rendered config back to 26.3.27 yields exact equality
        back = copy.deepcopy(cfg_2612)
        self.assertTrue(xray.adapt_config_for_version(back, "26.3.27"))
        self.assertEqual(back, cfg_2603)

        # Verify _hot_calls `ado` adapts outbounds to target daemon version even if plan holds vnext
        ado_docs = []
        plan = {"add_outbounds": [copy.deepcopy(pool[0]["outbound"])], "rm_outbounds": [],
                "add_inbounds": [], "rm_inbounds": [], "add_rules": [], "rm_rules": [],
                "routing": None, "add_users": [], "rm_users": [], "modes": {}, "inbounds": {}}

        def put(doc):
            ado_docs.append(doc)
            return "/tmp/fake-ado.json"

        def call(args):
            return True

        self.assertTrue(xray._hot_calls(plan, "--server=127.0.0.1:10854", put, call, xray_version="26.12.22"))
        self.assertEqual(len(ado_docs), 1)
        sent_ob = ado_docs[0]["outbounds"][0]
        self.assertNotIn("vnext", sent_ob["settings"])
        self.assertNotIn("mux", sent_ob)
        self.assertIn("address", sent_ob["settings"])
        self.assertIn("multiplex", sent_ob["settings"])

    def test_update_core_and_rollback_core_rewrite_gateway_and_egress_configs(self):
        st = self.scenario()
        fakes_gw.write_pool([fakes_gw.VLESS_A, fakes_gw.VLESS_B])
        pool = exits.pool(self.w.runner)
        sec = secrets.load()
        xray.install_binary(self.w.runner)
        base_sha = xray.file_sha256(paths.egress_xray())

        for u in (xray.UNIT, xray.EGRESS_UNIT):
            self.w.sysd.units[u] = {"active": True, "enabled": True, "packaged": True}

        # Seed initial 26.3.27 configs for BOTH gateway and bot egress
        os.makedirs(os.path.dirname(xray.config_path()), 0o700, exist_ok=True)
        gw_initial = xray.render(st, sec, pool, ["203.0.113.10"], xray_version="26.3.27")
        util.atomic_write(xray.config_path(), util.json_text(gw_initial), 0o600)

        parser = exits.load_parser(self.w.runner)
        eg_initial, _ = parser.build_config(
            [fakes_gw.VLESS_A, fakes_gw.VLESS_B], 10808, "http://cp.cloudflare.com/generate_204",
            "leastPing", "10s", 100, 10851, 1360, no_obs=True, xray="26.3.27",
        )
        util.atomic_write(xray.egress_config_path(), json.dumps(eg_initial, indent=2) + "\n", 0o600)
        util.atomic_write(xray.egress_built_path(), base_sha + "\n", 0o644)

        zip_2612, zip_2612_sha = _build_xray_zip(b"#!/bin/sh\necho 'Xray 26.12.22 (test)'\n")
        dgst_2612 = ("SHA2-256= %s\n" % zip_2612_sha).encode("ascii")

        def fake_urlopen(req, timeout=10.0):
            return _FakeResp(dgst_2612 if req.full_url.endswith(".dgst") else zip_2612)

        orig_run = self.w.runner.run

        def strict_run(argv, *a, **kw):
            exe = str(argv[0]) if argv else ""
            # Strict 26.12.22 validator: rejects any legacy vnext/servers/mux
            if "/.xray-upd-" in exe:
                if argv[1:2] == ["version"]:
                    return sysrun.Result(argv, 0, "Xray 26.12.22 (Xray, Penetrates Everything.)\n", "")
                if argv[1:4] == ["run", "-test", "-c"]:
                    with open(argv[4], encoding="utf-8") as fh:
                        doc = json.load(fh)
                    if _has_legacy_nested_outbound(doc):
                        return sysrun.Result(
                            argv, 23, "",
                            'The feature VLESS outbound "settings.vnext" has been removed and migrated to flat "settings"\n',
                        )
                    return sysrun.Result(argv, 0, "Configuration OK.\n", "")
            # Strict 26.3.27 rollback validator on -test: rejects any flat 26.12 outbound
            if exe == paths.egress_xray() and argv[1:3] == ["-test", "-c"]:
                with open(argv[3], encoding="utf-8") as fh:
                    doc = json.load(fh)
                if xray.active_version_tuple() < xray.XRAY_FLAT_OUTBOUND_MIN and _has_flat_2612_outbound(doc):
                    return sysrun.Result(argv, 23, "", "legacy 26.3.27 rejected flat 26.12 outbound\n")
                return sysrun.Result(argv, 0, "Configuration OK.\n", "")
            return orig_run(argv, *a, **kw)

        with mock.patch.object(self.w.runner, "run", side_effect=strict_run):
            upd = xray.update_core(runner=self.w.runner, target_version="26.12.22", urlopen=fake_urlopen)
            self.assertTrue(upd["ok"])
            self.assertEqual(upd["current_version"], "26.12.22")
            self.assertTrue(upd["restarted"])
            self.assertTrue(upd["egress_restarted"])
            self.assertTrue(xray.uses_flat_outbounds())

            gw_after_up = json.loads(util.read_text(xray.config_path()))
            eg_after_up = json.loads(util.read_text(xray.egress_config_path()))
            self.assertFalse(_has_legacy_nested_outbound(gw_after_up))
            self.assertTrue(_has_flat_2612_outbound(gw_after_up))
            self.assertFalse(_has_legacy_nested_outbound(eg_after_up))
            self.assertTrue(_has_flat_2612_outbound(eg_after_up))
            self.assertEqual(stat.S_IMODE(os.stat(xray.config_path()).st_mode), 0o600)
            self.assertEqual(stat.S_IMODE(os.stat(xray.egress_config_path()).st_mode), 0o600)
            self.assertEqual(util.read_text(xray.egress_built_path()).strip(), upd["sha256"])

            # Subsequent render() automatically emits flat 26.12.22 config matching disk
            self.assertEqual(xray.render(st, sec, pool, ["203.0.113.10"]), gw_after_up)

            # Rollback 26.12.22 -> 26.3.27 rewrites BOTH configs back to vnext + mux and passes strict 26.3.27 -test
            rb = xray.rollback_core(runner=self.w.runner)
            self.assertTrue(rb["ok"])
            self.assertEqual(rb["current_version"], "26.3.27")
            self.assertFalse(xray.uses_flat_outbounds())

            gw_after_rb = json.loads(util.read_text(xray.config_path()))
            eg_after_rb = json.loads(util.read_text(xray.egress_config_path()))
            self.assertEqual(gw_after_rb, gw_initial)
            self.assertEqual(eg_after_rb, eg_initial)
            self.assertEqual(util.read_text(xray.egress_built_path()).strip(), base_sha)

    def test_egress_parser_vet_heal_and_config_with_2612_binary(self):
        parser = exits.load_parser(self.w.runner)
        with tempfile.TemporaryDirectory() as td:
            fake_x2612 = os.path.join(td, "xray")
            script = (
                "#!/usr/bin/env python3\n"
                "import json, sys\n"
                "if sys.argv[1:2] == ['version']:\n"
                "    print('Xray 26.12.22 (mock)')\n"
                "    sys.exit(0)\n"
                "if '-test' in sys.argv:\n"
                "    p = sys.argv[sys.argv.index('-c') + 1]\n"
                "    doc = json.load(open(p))\n"
                "    for ob in doc.get('outbounds', []):\n"
                "        s = ob.get('settings') or {}\n"
                "        if 'vnext' in s or 'servers' in s:\n"
                "            sys.stderr.write('settings.vnext has been removed\\n')\n"
                "            sys.exit(23)\n"
                "    sys.exit(0)\n"
                "sys.exit(1)\n"
            )
            with open(fake_x2612, "w", encoding="utf-8") as fh:
                fh.write(script)
            os.chmod(fake_x2612, 0o755)

            vet_res = parser.xray_vet([fakes_gw.VLESS_A, fakes_gw.VLESS_B], fake_x2612)
            self.assertEqual(vet_res, {"refused": [], "unchecked": []})
            heal_res = parser.xray_heal([fakes_gw.VLESS_A, fakes_gw.VLESS_B], fake_x2612)
            self.assertEqual(heal_res["refused"], [])
            self.assertFalse(heal_res["unchecked"])

            cfg, n = parser.build_config(
                [fakes_gw.VLESS_A, fakes_gw.VLESS_B], 10808, "http://cp.cloudflare.com/generate_204",
                "leastPing", "10s", 100, 10851, exits.OUTBOUND_MSS, no_obs=True, xray=fake_x2612,
            )
            self.assertEqual(n, 2)
            self.assertFalse(_has_legacy_nested_outbound(cfg))
            self.assertTrue(_has_flat_2612_outbound(cfg))
            cfg_p = os.path.join(td, "egress.json")
            with open(cfg_p, "w", encoding="utf-8") as fh:
                json.dump(cfg, fh)
            chk = subprocess.run([fake_x2612, "-test", "-c", cfg_p], capture_output=True, text=True)
            self.assertEqual(chk.returncode, 0, chk.stderr)

    def test_failed_restart_recovery_restores_legacy_vnext_configs(self):
        st = self.scenario()
        fakes_gw.write_pool([fakes_gw.VLESS_A, fakes_gw.VLESS_B])
        pool = exits.pool(self.w.runner)
        sec = secrets.load()
        xray.install_binary(self.w.runner)

        for u in (xray.UNIT, xray.EGRESS_UNIT):
            self.w.sysd.units[u] = {"active": True, "enabled": True, "packaged": True}

        os.makedirs(os.path.dirname(xray.config_path()), 0o700, exist_ok=True)
        gw_initial = xray.render(st, sec, pool, ["203.0.113.10"], xray_version="26.3.27")
        util.atomic_write(xray.config_path(), util.json_text(gw_initial), 0o600)

        parser = exits.load_parser(self.w.runner)
        eg_initial, _ = parser.build_config(
            [fakes_gw.VLESS_A, fakes_gw.VLESS_B], 10808, "http://cp.cloudflare.com/generate_204",
            "leastPing", "10s", 100, 10851, exits.OUTBOUND_MSS, no_obs=True, xray="26.3.27",
        )
        util.atomic_write(xray.egress_config_path(), json.dumps(eg_initial, indent=2) + "\n", 0o600)

        zip_2612, zip_2612_sha = _build_xray_zip(b"#!/bin/sh\necho 'Xray 26.12.22 (test)'\n")
        dgst_2612 = ("SHA2-256= %s\n" % zip_2612_sha).encode("ascii")

        def fake_urlopen(req, timeout=10.0):
            return _FakeResp(dgst_2612 if req.full_url.endswith(".dgst") else zip_2612)

        fail_once = [True]
        orig_run = self.w.runner.run

        def run_with_fail(argv, *a, **kw):
            exe = str(argv[0]) if argv else ""
            if "/.xray-upd-" in exe:
                if argv[1:2] == ["version"]:
                    return sysrun.Result(argv, 0, "Xray 26.12.22\n", "")
                if argv[1:4] == ["run", "-test", "-c"]:
                    return sysrun.Result(argv, 0, "Configuration OK.\n", "")
            if argv[:2] == ["systemctl", "restart"] and argv[2] == xray.UNIT and fail_once[0]:
                fail_once[0] = False
                self.w.sysd.units[xray.UNIT]["active"] = False
                return sysrun.Result(argv, 1, "", "failed")
            return orig_run(argv, *a, **kw)

        with mock.patch.object(self.w.runner, "run", side_effect=run_with_fail):
            with self.assertRaises(KaskadError):
                xray.update_core(runner=self.w.runner, target_version="26.12.22", urlopen=fake_urlopen)

        self.assertEqual(xray.core_activation()["state"], "restored")
        self.assertFalse(xray.uses_flat_outbounds())
        self.assertEqual(json.loads(util.read_text(xray.config_path())), gw_initial)
        self.assertEqual(json.loads(util.read_text(xray.egress_config_path())), eg_initial)

    def test_p0_outbound_mss_1000_across_all_xray_tcp_protocols(self):
        self.assertEqual(exits.OUTBOUND_MSS, 1000)
        self.scenario(save=True)
        vmess_json = base64.b64encode(json.dumps({
            "v": "2", "ps": "VMessExit", "add": "198.51.100.26", "port": "443",
            "id": UUID_A, "aid": "0", "scy": "auto", "net": "tcp", "type": "none",
            "host": "example.org", "tls": "tls", "sni": "example.org",
        }).encode("utf-8")).decode("ascii")
        ss_cred = base64.urlsafe_b64encode(b"aes-256-gcm:supersecret").decode("ascii").rstrip("=")
        fakes_gw.write_pool([
            fakes_gw.VLESS_A,
            "vmess://" + vmess_json,
            "trojan://secretpass@198.51.100.22:443?security=tls&sni=example.org#TrojanExit",
            "ss://%s@198.51.100.27:8388#SSExit" % ss_cred,
            "socks5://user:pass@198.51.100.23:1080#SocksExit",
            "http-proxy://user:pass@198.51.100.24:8080#HttpExit",
        ])
        pool = exits.pool(self.w.runner)
        by_proto = dict((e.get("proto"), e) for e in pool)
        for proto in ("vless", "vmess", "trojan", "shadowsocks", "socks5", "http"):
            self.assertIn(proto, by_proto, proto)
            so = by_proto[proto]["outbound"]["streamSettings"]["sockopt"]
            self.assertEqual(so.get("tcpMaxSeg"), 1000, proto)

    def test_p0_split_apply_gw_out_dns_fence_guard_and_icmpv6_reject_fallback(self):
        st = self.scenario(save=True)
        # Enable an Xray client inbound (socks5) so render() emits gw-dns-local -> 10.77.0.1:5354
        fakes_gw.register_dummies(("socks5", {
            "proto": "tcp", "default_port": 1080, "ifaces": [],
            "xray_inbound": {"tag": "gw-socks5", "listen": "0.0.0.0", "port": 1080, "protocol": "socks",
                             "settings": {"auth": "password", "accounts": [{"user": "u1", "pass": "p1"}], "udp": True}},
        }))
        st["gateway"]["inbounds"]["socks5"] = {"enabled": True, "port": 1080}
        state.save(st)
        st = state.load()
        fakes_gw.write_pool([fakes_gw.VLESS_A])
        pool = exits.pool(self.w.runner)
        sec = secrets.load()

        # 1) Simulate a 3.4.11 live table BEFORE 3.5 nft.apply (has gw_xports + gw_out xray_fence, NO 5354/5394 accept)
        uid = xray.ensure_user(self.w.runner)
        with mock.patch.object(net, "xray_dns_allow", return_value=[]):
            nft.apply(st, self.w.runner)
        self.assertFalse(net.xray_dns_ready(self.w.runner, st))

        # Collector-style xray.apply MUST refuse to activate gw-dns-local while gw_out still blocks 5354/5394
        res_blocked = xray.apply(st, sec, self.w.runner, pool)
        self.assertTrue(res_blocked.get("xports_missing"))
        self.assertFalse(xray.applied_ok(res_blocked))
        self.assertFalse(os.path.exists(xray.config_path()))

        # 2) Simulate a stripped VPS kernel without nft_reject_ipv6 (rejecting `reject with icmpv6 type admin-prohibited`)
        from kaskad import sysrun
        orig_run = self.w.runner.run

        def stripped_kernel_run(argv, **kw):
            inp = kw.get("input") or ""
            if argv and argv[0] == "nft" and net.FWD6_REJECT in inp:
                return sysrun.Result(argv, 1, "",
                                     "Error: Could not process rule: No such file or directory (nft_reject_ipv6)\n")
            return orig_run(argv, **kw)

        with mock.patch.object(self.w.runner, "run", side_effect=stripped_kernel_run):
            self.assertEqual(net.probe(self.w.runner, st), (True, ""))
            nft.apply(st, self.w.runner)
            self.assertEqual(net.ip6_problems(st, self.w.runner), [])
            boot_nft = util.read_text(paths.nft_file())
            self.assertNotIn(net.FWD6_REJECT, boot_nft)

        # Now gw_out allows kaskad-xray -> 10.77.0.1:{5354, 5394} and xray.apply succeeds!
        self.assertEqual(uid, net.xray_uid())
        self.assertTrue(net.xray_dns_ready(self.w.runner, st))
        res_ok = xray.apply(st, sec, self.w.runner, pool)
        self.assertTrue(xray.applied_ok(res_ok), res_ok)
        self.assertTrue(os.path.isfile(xray.config_path()))

    def test_p0_post_update_applies_gateway_nft_before_restarting_collector(self):
        install_sh = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "install.sh")
        body = util.read_text(install_sh)
        start = body.index("k3_post_update() {")
        end = body.index("\n}\n", start)
        fn = body[start:end]
        pos_gw_apply = fn.index("gw apply")
        pos_collect = fn.index("try-restart kaskad-gw-collect.service")
        self.assertLess(pos_gw_apply, pos_collect,
                        "k3_post_update must run `k3ctl gw apply` before `try-restart kaskad-gw-collect.service`")

    def test_real_xray_26x_balancer_info_table_format(self):
        with_override = (
            "  - Selecting Override:\n"
            "    1   gx-e-4094943b0d\n"
            "  - Selects:\n"
            "    1   gx-e-4094943b0d\n"
        )
        cleared_override = (
            "  - Selecting Override:\n"
            "    1                 \n"
            "  - Selects:\n"
            "    1   gx-e-4094943b0d\n"
        )
        inline_override = "Balancer gw-all\n  Selecting Override: gx-e-c5e9df388b\n"
        self.assertEqual(xray._parse_balancer_override(with_override), "gx-e-4094943b0d")
        self.assertEqual(xray._parse_balancer_override(cleared_override), "")
        self.assertEqual(xray._parse_balancer_override(inline_override), "gx-e-c5e9df388b")
        self.assertEqual(xray._parse_balancer_override("Balancer gw-all\n"), "")

    def test_p0_live_xray_halfclosed_tcp_dns_query_not_truncated(self):
        self.assertEqual(xray.DNS_LEVEL_POLICY["uplinkOnly"], 1)
        self.assertEqual(xray.DNS_LEVEL_POLICY["downlinkOnly"], 2)
        xb = realbin.xray_path()
        if not xb:
            self.skipTest("local pinned xray binary unavailable")

        dns_srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        dns_srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        dns_srv.bind(("127.0.0.1", 0))
        dns_srv.listen(8)
        dns_port = dns_srv.getsockname()[1]

        probe_sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        probe_sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        probe_sock.bind(("127.0.0.1", 0))
        in_port = probe_sock.getsockname()[1]
        probe_sock.close()

        def handle_dns_conn(conn):
            try:
                conn.settimeout(3.0)
                hdr = conn.recv(2)
                if len(hdr) < 2:
                    return
                qlen = struct.unpack("!H", hdr)[0]
                body = b""
                while len(body) < qlen:
                    chunk = conn.recv(qlen - len(body))
                    if not chunk:
                        break
                    body += chunk
                time.sleep(0.08)  # 80 ms simulated tunnel RTT after client half-close FIN
                resp_payload = body[:2] + b"\x81\x80\x00\x01\x00\x01\x00\x00\x00\x00" + body[12:] + (
                    b"\xc0\x0c\x00\x01\x00\x01\x00\x00\x00\x3c\x00\x04\x5d\xb8\xd8\x22"
                )
                conn.sendall(struct.pack("!H", len(resp_payload)) + resp_payload)
            except OSError:
                pass
            finally:
                try:
                    conn.close()
                except OSError:
                    pass

        def delayed_tcp_dns():
            while True:
                try:
                    conn, _ = dns_srv.accept()
                except OSError:
                    break
                threading.Thread(target=handle_dns_conn, args=(conn,), daemon=True).start()

        threading.Thread(target=delayed_tcp_dns, daemon=True).start()
        proc = None
        with tempfile.TemporaryDirectory() as td:
            cfg = {
                "log": {"loglevel": "warning"},
                "policy": {"levels": {"0": {"connIdle": 300, "handshake": 4, "uplinkOnly": 2, "downlinkOnly": 5},
                                      "1": dict(xray.DNS_LEVEL_POLICY)}},
                "inbounds": [{"tag": "in-dns", "listen": "127.0.0.1", "port": in_port, "protocol": "dokodemo-door",
                              "settings": {"address": "127.0.0.1", "port": 53, "network": "tcp", "userLevel": 1}}],
                "outbounds": [{"tag": "gw-dns-local", "protocol": "freedom",
                               "settings": {"redirect": "127.0.0.1:%d" % dns_port, "domainStrategy": "ForceIPv4",
                                            "userLevel": 1,
                                            "finalRules": [{"action": "allow", "ip": ["127.0.0.1/32"],
                                                            "port": str(dns_port)}]}}],
                "routing": {"rules": [{"type": "field", "inboundTag": ["in-dns"], "outboundTag": "gw-dns-local"}]},
            }
            cfg_p = os.path.join(td, "dns.json")
            with open(cfg_p, "w", encoding="utf-8") as fh:
                json.dump(cfg, fh)
            try:
                proc = subprocess.Popen([xb, "run", "-c", cfg_p], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                deadline = time.monotonic() + 4.0
                while time.monotonic() < deadline:
                    try:
                        s = socket.create_connection(("127.0.0.1", in_port), timeout=0.2)
                        s.close()
                        break
                    except OSError:
                        time.sleep(0.05)

                q_wire = b"\xab\xcd\x01\x00\x00\x01\x00\x00\x00\x00\x00\x00\x07example\x03com\x00\x00\x01\x00\x01"
                cli = socket.create_connection(("127.0.0.1", in_port), timeout=4.0)
                try:
                    cli.settimeout(4.0)
                    cli.sendall(struct.pack("!H", len(q_wire)) + q_wire)
                    cli.shutdown(socket.SHUT_WR)
                    hdr = cli.recv(2)
                    rlen = struct.unpack("!H", hdr)[0] if len(hdr) == 2 else 0
                    body = b""
                    while len(body) < rlen:
                        chunk = cli.recv(rlen - len(body))
                        if not chunk:
                            break
                        body += chunk
                    ans = hdr + body
                finally:
                    cli.close()

                self.assertGreaterEqual(len(ans), 14, "Half-closed TCP :53 DNS reply was truncated to EOF!")
                rlen = struct.unpack("!H", ans[:2])[0]
                self.assertEqual(len(ans) - 2, rlen)
                self.assertEqual(ans[2:4], b"\xab\xcd")
            finally:
                dns_srv.close()
                if proc is not None:
                    proc.terminate()
                    proc.wait(timeout=5)
                    if proc.stdout:
                        proc.stdout.close()
                    if proc.stderr:
                        proc.stderr.close()


from tests.gw.s1_xray import S1Case


class Xray2612PostRestartBoTest(S1Case):
    def test_p0_post_restart_last_bo_cache_not_poisoned(self):
        self.node()
        for d in self.st["gateway"]["devices"]:
            d["rules"] = "all_exit"
            d["route"] = {"via": "pool", "fail": "block"}
        dec = self.dec()
        want_tag = dec["gw_all"]
        util.atomic_write(paths.pins_json(),
                          util.json_text({"version": PN.VERSION, "saved": 1000, "gw_all": want_tag}), 0o600)

        # 1) Initial start
        res1 = xray.apply(self.st, self.sec, self.w.runner, self.pool, dec, seq=1, fp="a")
        self.assertTrue(res1["started"])
        self.assertEqual(xray._LAST_BO["gw_all"], want_tag)

        # 2) Force an Xray restart (block by choice) — wipes Xray's in-memory bo override -> _LAST_BO == ""
        self.dev("d-00000001")["route"] = {"via": "block", "fail": "block"}
        res2 = xray.apply(self.st, self.sec, self.w.runner, self.pool, dec, seq=2, fp="b")
        self.assertTrue(res2["restarted"])
        self.assertEqual(xray._LAST_BO["gw_all"], "")

        # 3) Next incremental hot-apply (plan["routing"] is None, same dec["gw_all"]) MUST re-send `bo`!
        del self.w.xray.api[:]
        res3 = xray.apply(self.st, self.sec, self.w.runner, self.pool,
                          self.dec(steps={"d-00000002": "last_block"}), seq=3, fp="c")
        self.assertTrue(res3.get("hot"), res3)
        bo_calls = [c for c in self.w.xray.api if c[0] == "bo"]
        self.assertEqual(len(bo_calls), 1, self.w.xray.api)
        self.assertIn(want_tag, bo_calls[0][1])
        self.assertEqual(xray._LAST_BO["gw_all"], want_tag)


if __name__ == "__main__":
    unittest.main()
