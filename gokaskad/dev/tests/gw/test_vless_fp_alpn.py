"""q07: configurable VLESS uTLS fingerprint (fp) and TLS ALPN via inbound option/settings API."""

import json
import unittest
from unittest import mock
from urllib.parse import parse_qsl, urlparse

from kaskad import secrets as ksecrets, state
from kaskad.errors import KaskadError
from kaskad.gw import model, ops
from kaskad.gw.inbounds import vless as vin
from kaskad.panel import api, routes, userpage
from kaskad.panel.routes import HttpError, Request
from kaskad.sysrun import FakeRunner
from tests.helpers import RootCase


def _call_route(method, path, body=None, query=None):
    raw = json.dumps(body).encode("utf-8") if body is not None else b""
    req = Request(method, path, query or {}, {"content-type": "application/json"}, raw, client_ip="127.0.0.1")
    rt, match = routes.find(method, path)
    req.match = match
    resp = rt.handler(req)
    return resp.status, json.loads(resp.body.decode("utf-8"))


class VlessFpAlpnUnitTest(unittest.TestCase):
    def test_valid_and_invalid_fp(self):
        for fp in ("chrome", "firefox", "safari", "ios", "android", "edge", "random"):
            self.assertEqual(vin.valid_fp(fp), fp)
            self.assertEqual(vin.validate_fp("  " + fp.upper() + " "), fp)
            self.assertEqual(vin.fp_of({"fp": fp}), fp)
        for bad in ("", "   ", "opera", "chrome\n", "chrome&x=1", None, 123, ["chrome"], True):
            with self.subTest(bad=bad):
                self.assertEqual(vin.valid_fp(bad), "")
                self.assertEqual(vin.fp_of({"fp": bad}), "chrome")
                with self.assertRaises(KaskadError) as cm:
                    vin.validate_fp(bad)
                self.assertEqual((cm.exception.data or {}).get("field"), "fp")

    def test_valid_and_invalid_alpn(self):
        for alpn in ("h2,http/1.1", "h2", "http/1.1"):
            self.assertEqual(vin.valid_alpn(alpn), alpn)
            self.assertEqual(vin.validate_alpn(" " + alpn.upper() + " "), alpn)
            self.assertEqual(vin.alpn_of({"tls": {"alpn": alpn}}), alpn)
        self.assertEqual(vin.alpn_of({}), "http/1.1")
        self.assertEqual(vin.server_alpn({"tls": {"alpn": "h2"}}), ["h2"])
        self.assertEqual(vin.server_alpn({"tls": {"alpn": "h2,http/1.1"}}), ["h2", "http/1.1"])
        self.assertEqual(vin.server_alpn({"tls": {"alpn": "http/1.1"}}), ["http/1.1"])
        for bad in ("", "h3", "http/1.1,h2", "h2,h3", "h2\n", None, 5, ["h2"], True):
            with self.subTest(bad=bad):
                self.assertEqual(vin.valid_alpn(bad), "")
                self.assertEqual(vin.alpn_of({"tls": {"alpn": bad}}), "http/1.1")
                with self.assertRaises(KaskadError) as cm:
                    vin.validate_alpn(bad)
                self.assertEqual((cm.exception.data or {}).get("field"), "alpn")

    def test_fallbacks_with_h2_only_and_http11(self):
        fb_h2 = vin.fallbacks({"tls": {"alpn": "h2"}})
        self.assertEqual(len(fb_h2), 2)
        self.assertEqual(fb_h2[1]["alpn"], "h2")
        fb_both = vin.fallbacks({"tls": {"alpn": "h2,http/1.1"}})
        self.assertEqual(len(fb_both), 2)
        fb_h1 = vin.fallbacks({"tls": {"alpn": "http/1.1"}})
        self.assertEqual(len(fb_h1), 1)


class VlessFpAlpnIntegrationTest(RootCase):
    def setUp(self):
        super().setUp()
        self.runner = FakeRunner()
        p = mock.patch.object(api, "runner", return_value=self.runner)
        p.start()
        self.addCleanup(p.stop)
        self.setup_vless_device()

    def sec(self):
        return ksecrets.load()

    def setup_vless_device(self):
        st = state.empty()
        st["engine"] = "nft"
        st["gateway"]["enabled"] = True
        st["gateway"]["host"] = "198.51.100.10"
        u = model.add_user(st, "Alice")
        d = model.add_device(st, u["id"], "Phone", access=("vless",))
        st["gateway"]["inbounds"]["vless"] = {
            "enabled": True, "port": 8443, "security": "reality",
            "sni": "www.example.com", "dest": "www.example.com:443", "mask": "list",
        }
        sec = ksecrets.load()
        vin.VlessInbound().prepare(st, sec, self.runner)
        state.save(st)
        sec.save()
        self.uid, self.did = u["id"], d["id"]

    def _issue_link(self):
        doc = ops.issue(self.runner, self.did, inbound="vless", mark=False)
        link = next(it["body"] for it in doc["items"] if it["format"] == "link")
        fields = next(it["body"] for it in doc["items"] if it["format"] == "fields")
        q = dict(parse_qsl(urlparse(link).query))
        return link, q, fields

    def test_default_fp_is_chrome_and_option_updates_links_and_subscription(self):
        _link, q, fields = self._issue_link()
        self.assertEqual(q["fp"], "chrome")
        self.assertIn(["Fingerprint", "chrome"], fields)

        with mock.patch.object(ops, "_apply", return_value={"ok": True}):
            status, body = _call_route("PUT", "/api/gw/inbounds/vless/option", {"key": "fp", "value": "firefox"})
        self.assertEqual(status, 200)
        self.assertEqual((body["key"], body["value"], body["fp"]), ("fp", "firefox", "firefox"))
        self.assertIn("fp", body["changed"])
        self.assertEqual([d["id"] for d in body["reissue"]], [self.did])

        _link, q, fields = self._issue_link()
        self.assertEqual(q["fp"], "firefox")
        self.assertIn(["Fingerprint", "firefox"], fields)

        sub = userpage.build_sub_doc(model.get_user(state.load(), self.uid), self.runner)
        self.assertEqual(len(sub["links"]), 1)
        self.assertIn("fp=firefox", sub["links"][0])

    def test_tls_alpn_propagates_to_xray_links_and_subscription(self):
        st = state.load()
        st["gateway"]["inbounds"]["vless"]["security"] = "tls"
        st["gateway"]["inbounds"]["vless"]["port"] = 443
        state.save(st)

        with mock.patch.object(vin, "_tls_mode", return_value=True), \
                mock.patch.object(vin.VlessInbound, "domain", return_value="vpn.example.com"), \
                mock.patch.object(ops, "_apply", return_value={"ok": True}):
            status, body = _call_route("PUT", "/api/gw/inbounds/vless/option", {"key": "alpn", "value": "h2"})
            self.assertEqual(status, 200)
            self.assertEqual((body["key"], body["value"], body["alpn"]), ("alpn", "h2", "h2"))

            st = state.load()
            sec = self.sec()
            ibs = vin.VlessInbound().xray_inbounds(st, sec)
            self.assertEqual(ibs[0]["streamSettings"]["tlsSettings"]["alpn"], ["h2"])
            self.assertEqual(len(ibs[0]["settings"]["fallbacks"]), 2)

            _link, q, fields = self._issue_link()
            self.assertEqual(q["alpn"], "h2")
            self.assertIn(["ALPN", "h2"], fields)

            sub = userpage.build_sub_doc(model.get_user(st, self.uid), self.runner)
            self.assertIn("alpn=h2&", sub["links"][0])

            # Switch to h2,http/1.1 via option endpoint
            status2, body2 = _call_route("PUT", "/api/gw/inbounds/vless/option",
                                         {"key": "alpn", "value": "h2,http/1.1"})
            self.assertEqual(status2, 200)
            self.assertEqual(body2["alpn"], "h2,http/1.1")
            ibs2 = vin.VlessInbound().xray_inbounds(state.load(), sec)
            self.assertEqual(ibs2[0]["streamSettings"]["tlsSettings"]["alpn"], ["h2", "http/1.1"])

    def test_settings_endpoint_get_put_dry_ver_and_validation(self):
        status, view = _call_route("GET", "/api/gw/inbounds/vless/settings")
        self.assertEqual(status, 200)
        self.assertEqual(view["fp"], "chrome")
        self.assertEqual(view["fp_choices"], list(vin.FINGERPRINTS))
        self.assertEqual(view["alpn_choices"], list(vin.ALPN_LINKS))
        ver = view["ver"]

        # Dry run does not mutate state
        status, dry = _call_route("PUT", "/api/gw/inbounds/vless/settings",
                                  {"fp": "safari", "alpn": "h2", "dry": True})
        self.assertEqual(status, 200)
        self.assertTrue(dry["dry"])
        self.assertEqual((dry["fp"], dry["alpn"]), ("safari", "h2"))
        self.assertEqual(vin.fp_of(model.inbound(state.load(), "vless")), "chrome")

        # Stale ver -> 409 object_changed
        with self.assertRaises(HttpError) as cm:
            _call_route("PUT", "/api/gw/inbounds/vless/settings",
                        {"fp": "random", "ver": "000000000000"})
        self.assertEqual(cm.exception.status, 409)

        # Valid ver updates both fp and alpn cleanly
        with mock.patch.object(ops, "_apply", return_value={"ok": True}):
            status, done = _call_route("PUT", "/api/gw/inbounds/vless/settings",
                                       {"fp": "random", "alpn": "h2,http/1.1", "ver": ver})
        self.assertEqual(status, 200)
        self.assertEqual((done["fp"], done["alpn"]), ("random", "h2,http/1.1"))
        rec = model.inbound(state.load(), "vless")
        self.assertEqual(rec["fp"], "random")
        self.assertEqual(rec["tls"]["alpn"], "h2,http/1.1")

        # Invalid fp / alpn refused with 400
        for bad_body in ({"key": "fp", "value": "bogus"}, {"key": "alpn", "value": "h3"}):
            with self.assertRaises(HttpError) as cm:
                _call_route("PUT", "/api/gw/inbounds/vless/option", bad_body)
            self.assertEqual(cm.exception.status, 400)

        # Non-vless inbound rejects fp/alpn in settings
        with self.assertRaises(HttpError) as cm:
            _call_route("PUT", "/api/gw/inbounds/wg/settings", {"fp": "firefox", "dry": True})
        self.assertEqual(cm.exception.status, 400)

    def test_settings_atomic_combined_port_and_fp(self):
        # Start on port 9443 / fp=chrome so we can atomically move to port 8443 + fp=safari
        st = state.load()
        st["gateway"]["inbounds"]["vless"]["port"] = 9443
        state.save(st)
        ver = _call_route("GET", "/api/gw/inbounds/vless/settings")[1]["ver"]

        # 1. dry=True returns combined changed {port, fp} and need_yes=True without mutating state
        status, dry = _call_route("PUT", "/api/gw/inbounds/vless/settings",
                                  {"port": 8443, "fp": "safari", "dry": True})
        self.assertEqual(status, 200)
        self.assertTrue(dry["dry"])
        self.assertEqual(set(dry["changed"]), {"port", "fp"})
        self.assertTrue(dry["need_yes"])
        self.assertEqual((dry["port"], dry["fp"]), (8443, "safari"))
        rec0 = model.inbound(state.load(), "vless")
        self.assertEqual((rec0["port"], vin.fp_of(rec0)), (9443, "chrome"))

        # 2. Without yes -> 409 confirmation with both port and fp in plan, zero writes
        with self.assertRaises(HttpError) as cm:
            _call_route("PUT", "/api/gw/inbounds/vless/settings",
                        {"port": 8443, "fp": "safari", "ver": ver})
        self.assertEqual(cm.exception.status, 409)
        self.assertEqual(set(cm.exception.data["plan"]["changed"]), {"port", "fp"})
        rec_still = model.inbound(state.load(), "vless")
        self.assertEqual((rec_still["port"], vin.fp_of(rec_still)), (9443, "chrome"))

        # 3. Simulated apply failure leaves NEITHER port NOR fp saved on disk
        with mock.patch.object(ops, "_apply", side_effect=KaskadError("simulated apply error")):
            with self.assertRaises(HttpError):
                _call_route("PUT", "/api/gw/inbounds/vless/settings",
                            {"port": 8443, "fp": "safari", "ver": ver, "yes": True})
        rec_fail = model.inbound(state.load(), "vless")
        self.assertEqual((rec_fail["port"], vin.fp_of(rec_fail)), (9443, "chrome"))

        # 4. Success: single _apply call, changed contains both port and fp, state updated atomically
        with mock.patch.object(ops, "_apply", return_value={"ok": True}) as apply_mock:
            status, done = _call_route("PUT", "/api/gw/inbounds/vless/settings",
                                       {"port": 8443, "fp": "safari", "ver": ver, "yes": True})
        self.assertEqual(status, 200)
        self.assertEqual(apply_mock.call_count, 1)
        self.assertEqual(set(done["changed"]), {"port", "fp"})
        self.assertEqual((done["port"], done["fp"]), (8443, "safari"))
        rec1 = model.inbound(state.load(), "vless")
        self.assertEqual((rec1["port"], vin.fp_of(rec1)), (8443, "safari"))
        # Undo record tracks port cleanly without being poisoned by fp
        last = ops._last_read().get("vless")
        self.assertIsNotNone(last)
        self.assertTrue(ops._last_in_force(state.load(), "vless", last))


if __name__ == "__main__":
    unittest.main()
