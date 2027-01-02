"""Offline unit tests for Fix 1: normalize unsafe uTLS fp=randomized/random and empty/missing fp to 'safari'."""

import base64
import copy
import json
import unittest

from kaskad import secrets
from kaskad.gw import exits, xray
from tests import fakes_gw
from tests.gwcase import GwCase
from tests.test_334_xray import parser as egress_parser

UUID = "11111111-2222-3333-4444-555555555555"
PBK = "8FXcm8haAt5zxGJFC6-71alFTj_LhAL5hbOx7QBE6lc"


def _vless_reality(fp_part=""):
    return (
        "vless://%s@203.0.113.10:443?type=tcp&security=reality&pbk=%s&sid=0123abcd&sni=www.microsoft.com%s#test"
        % (UUID, PBK, fp_part)
    )


def _vless_tls(fp_part=""):
    return (
        "vless://%s@vpn.example.com:443?type=tcp&security=tls&sni=vpn.example.com%s#test"
        % (UUID, fp_part)
    )


def _vmess_tls(fp=None):
    j = {
        "v": "2", "ps": "VMess", "add": "vm.example.com", "port": "443", "id": UUID,
        "aid": "0", "scy": "auto", "net": "ws", "type": "none", "host": "vm.example.com",
        "path": "/vm", "tls": "tls", "sni": "vm.example.com",
    }
    if fp is not None:
        j["fp"] = fp
    return "vmess://" + base64.b64encode(json.dumps(j).encode()).decode()


class EgressParserFingerprintTest(unittest.TestCase):
    def setUp(self):
        self.p = egress_parser()

    def _fp_of(self, link, sec_key="realitySettings"):
        ob = self.p.xray_outbound(link, "out_1", 0, form="legacy")
        self.assertIsNotNone(ob, link)
        return ob["streamSettings"][sec_key]["fingerprint"]

    def test_vless_reality_fp_cases(self):
        cases = [
            ("&fp=randomized", "safari"),
            ("&fp=RANDOMIZED", "safari"),
            ("&fp=randomizednoalpn", "safari"),
            ("&fp=random", "safari"),
            ("&fp=Random", "safari"),
            ("&fp=", "safari"),
            ("", "safari"),
            ("&fp=safari", "safari"),
            ("&fp=firefox", "firefox"),
            ("&fp=ios", "ios"),
            ("&fp=chrome", "chrome"),
        ]
        for fp_part, want in cases:
            with self.subTest(fp_part=fp_part):
                got = self._fp_of(_vless_reality(fp_part), "realitySettings")
                self.assertEqual(got, want)
                if want == "safari":
                    self.assertNotEqual(got, "chrome")

    def test_vless_tls_fp_cases(self):
        cases = [
            ("&fp=randomized", "safari"),
            ("&fp=random", "safari"),
            ("&fp=", "safari"),
            ("", "safari"),
            ("&fp=safari", "safari"),
            ("&fp=firefox", "firefox"),
            ("&fp=ios", "ios"),
        ]
        for fp_part, want in cases:
            with self.subTest(fp_part=fp_part):
                got = self._fp_of(_vless_tls(fp_part), "tlsSettings")
                self.assertEqual(got, want)
                self.assertNotEqual(got, "chrome")

    def test_trojan_and_vmess_share_stream_normalization(self):
        self.assertEqual(
            self._fp_of("trojan://pw@t.example.com:443?sni=t.example.com&fp=randomized#t", "tlsSettings"),
            "safari",
        )
        self.assertEqual(
            self._fp_of("trojan://pw@t.example.com:443?sni=t.example.com#t", "tlsSettings"),
            "safari",
        )
        self.assertEqual(
            self._fp_of("trojan://pw@t.example.com:443?sni=t.example.com&fp=firefox#t", "tlsSettings"),
            "firefox",
        )
        self.assertEqual(self._fp_of(_vmess_tls("randomized"), "tlsSettings"), "safari")
        self.assertEqual(self._fp_of(_vmess_tls(""), "tlsSettings"), "safari")
        self.assertEqual(self._fp_of(_vmess_tls(None), "tlsSettings"), "safari")
        self.assertEqual(self._fp_of(_vmess_tls("firefox"), "tlsSettings"), "firefox")

    def test_telegram_egress_build_config_normalizes_vless_fp(self):
        lines = [
            _vless_reality("&fp=randomized"),
            _vless_reality("&fp=random"),
            _vless_reality(""),
            _vless_reality("&fp=firefox"),
        ]
        cfg, count = self.p.build_config(lines, 10808, "http://cp.cloudflare.com/generate_204",
                                         "leastPing", "10s", 10, 10809, 0)
        self.assertEqual(count, 4)
        got = [ob["streamSettings"]["realitySettings"]["fingerprint"] for ob in cfg["outbounds"][:4]]
        self.assertEqual(got, ["safari", "safari", "safari", "firefox"])

    def test_telegram_egress_build_config_2612_flat_preserves_safari(self):
        lines = [
            _vless_reality("&fp=randomized&flow=xtls-rprx-vision"),
            _vless_reality("&fp=random"),
            _vless_reality(""),
            _vless_reality("&fp=firefox"),
        ]
        cfg, count = self.p.build_config(lines, 10808, "http://cp.cloudflare.com/generate_204",
                                         "leastPing", "10s", 10, 10809, 1000, xray="26.12.22")
        self.assertEqual(count, 4)
        obs = cfg["outbounds"][:4]
        self.assertEqual([ob["streamSettings"]["realitySettings"]["fingerprint"] for ob in obs],
                         ["safari", "safari", "safari", "firefox"])
        for ob in obs:
            self.assertNotIn("vnext", ob["settings"])
            self.assertNotIn("mux", ob)
            self.assertIn("address", ob["settings"])
            self.assertIn("multiplex", ob["settings"])
            self.assertEqual(ob["settings"]["multiplex"]["xudpMaxInnerConns"], 64)
        self.assertEqual(obs[0]["settings"]["multiplex"]["xudpProxyUDP443"], "reject")
        self.assertEqual(obs[1]["settings"]["multiplex"]["xudpProxyUDP443"], "allow")


class XrayRenderFingerprintTest(unittest.TestCase):
    def test_normalize_outbound_fp_heals_saved_outbounds(self):
        cases = [
            ("randomized", "safari"),
            ("RANDOMIZED", "safari"),
            ("randomizednoalpn", "safari"),
            ("random", "safari"),
            ("Random", "safari"),
            ("", "safari"),
            ("   ", "safari"),
            (None, "safari"),
            ("safari", "safari"),
            ("firefox", "firefox"),
            ("ios", "ios"),
            ("chrome", "chrome"),
        ]
        for sec_key in ("realitySettings", "tlsSettings"):
            for raw, want in cases:
                with self.subTest(sec_key=sec_key, raw=raw):
                    sec = {"serverName": "example.com"}
                    if raw is not None:
                        sec["fingerprint"] = raw
                    ob = {"protocol": "vless", "streamSettings": {sec_key: sec}}
                    res = xray.normalize_outbound_fp(ob)
                    self.assertEqual(res["streamSettings"][sec_key]["fingerprint"], want)
                    if want == "safari":
                        self.assertNotEqual(res["streamSettings"][sec_key]["fingerprint"], "chrome")

    def test_missing_fingerprint_key_heals_to_safari(self):
        ob = {"protocol": "vless", "streamSettings": {"realitySettings": {"serverName": "example.com"}}}
        xray.normalize_outbound_fp(ob)
        self.assertEqual(ob["streamSettings"]["realitySettings"]["fingerprint"], "safari")

    def test_hysteria_tls_settings_untouched(self):
        ob = {"protocol": "hysteria", "streamSettings": {"tlsSettings": {"serverName": "h.example.com", "alpn": ["h3"]}}}
        snap = copy.deepcopy(ob)
        self.assertEqual(xray.normalize_outbound_fp(ob), snap)

    def test_outbound_for_heals_without_mutating_source(self):
        src = {
            "id": "e-1111111111",
            "tag": "gx-e-1111111111",
            "outbound": {
                "tag": "gx-e-1111111111",
                "protocol": "vless",
                "settings": {"vnext": [{"address": "203.0.113.10", "port": 443, "users": [{"id": UUID}]}]},
                "streamSettings": {"security": "reality", "realitySettings": {"serverName": "a.com", "fingerprint": "randomized"}},
            },
        }
        orig = copy.deepcopy(src)
        rendered = xray._outbound_for(src, {})
        self.assertEqual(rendered["streamSettings"]["realitySettings"]["fingerprint"], "safari")
        self.assertEqual(rendered["mux"], xray.vless_xudp_mux(""))
        self.assertEqual(src, orig)


class Xray2612RenderAndHotPlanFingerprintTest(GwCase):
    def test_render_2612_flat_settings_multiplex_and_xudp_mux_with_safari_fp(self):
        st = self.scenario()
        fakes_gw.write_pool([_vless_reality("&fp=randomized&flow=xtls-rprx-vision")])
        pool = exits.pool(self.w.runner)
        # Simulate a legacy saved pool entry still holding fp=randomized and no mux before render.
        pool[0]["outbound"]["streamSettings"]["realitySettings"]["fingerprint"] = "randomized"
        pool[0]["outbound"].pop("mux", None)
        sec = secrets.load()

        cfg_legacy = xray.render(st, sec, pool, ["203.0.113.10"], xray_version="26.3.27")
        ob_leg = next(o for o in cfg_legacy["outbounds"] if o.get("tag") == pool[0]["tag"])
        self.assertEqual(ob_leg["streamSettings"]["realitySettings"]["fingerprint"], "safari")
        self.assertIn("vnext", ob_leg["settings"])
        self.assertEqual(ob_leg["mux"], xray.vless_xudp_mux("xtls-rprx-vision"))

        cfg_2612 = xray.render(st, sec, pool, ["203.0.113.10"], xray_version="26.12.22")
        ob_flat = next(o for o in cfg_2612["outbounds"] if o.get("tag") == pool[0]["tag"])
        self.assertEqual(ob_flat["streamSettings"]["realitySettings"]["fingerprint"], "safari")
        self.assertNotIn("vnext", ob_flat["settings"])
        self.assertNotIn("mux", ob_flat)
        self.assertEqual(ob_flat["settings"]["address"], "203.0.113.10")
        self.assertEqual(ob_flat["settings"]["flow"], "xtls-rprx-vision")
        self.assertEqual(
            ob_flat["settings"]["multiplex"],
            {"maxInnerConns": 0, "xudpMaxInnerConns": 64, "xudpProxyUDP443": "reject"},
        )

    def test_hot_plan_and_ado_heal_saved_randomized_outbound_to_safari(self):
        st = self.scenario()
        fakes_gw.write_pool([_vless_reality("&fp=randomized&flow=xtls-rprx-vision")])
        pool = exits.pool(self.w.runner)
        sec = secrets.load()
        tag = pool[0]["tag"]

        for ver in ("26.3.27", "26.12.22"):
            with self.subTest(xray_version=ver):
                new_cfg = xray.render(st, sec, pool, ["203.0.113.10"], xray_version=ver)
                old_cfg = copy.deepcopy(new_cfg)
                for ob in old_cfg["outbounds"]:
                    if ob.get("tag") == tag:
                        ob["streamSettings"]["realitySettings"]["fingerprint"] = "randomized"

                plan = xray.hot_plan(old_cfg, new_cfg, tags=())
                self.assertIsNotNone(plan)
                self.assertEqual(plan["rm_outbounds"], [tag])
                self.assertEqual([o["tag"] for o in plan["add_outbounds"]], [tag])
                healed = plan["add_outbounds"][0]
                self.assertEqual(healed["streamSettings"]["realitySettings"]["fingerprint"], "safari")

                ado_docs = []
                calls = []
                ok = xray._hot_calls(
                    plan,
                    "--server=127.0.0.1:10854",
                    lambda doc: (ado_docs.append(doc), "/tmp/fake-ado.json")[1],
                    lambda args: (calls.append(args), True)[1],
                    xray_version=ver,
                )
                self.assertTrue(ok)
                self.assertTrue(any(c[0] == "rmo" and tag in c for c in calls))
                self.assertTrue(any(c[0] == "ado" for c in calls))
                self.assertEqual(len(ado_docs), 1)
                sent = ado_docs[0]["outbounds"][0]
                self.assertEqual(sent["streamSettings"]["realitySettings"]["fingerprint"], "safari")
                if ver == "26.12.22":
                    self.assertNotIn("vnext", sent["settings"])
                    self.assertIn("multiplex", sent["settings"])
                else:
                    self.assertIn("vnext", sent["settings"])
                    self.assertIn("mux", sent)


if __name__ == "__main__":
    unittest.main()
