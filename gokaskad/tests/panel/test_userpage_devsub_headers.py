"""Tests for [q15/Ф9б] per-device standalone subscription links and [q09] Happ/Karing/v2rayN headers."""

import base64
import json
import unittest

from unittest import mock

from kaskad import paths, secrets as ksecrets, state
from kaskad.gw import model, ops
from kaskad.panel import api, routes, server, userpage
from kaskad.panel.routes import Request
from kaskad.sysrun import FakeRunner
from tests.test_usersub import SubCase, HOST, IP, NAME1, UID1


class DeviceSubscriptionAndHeadersTest(SubCase):
    def dev_sub_req(self, token, ua="Happ/3.3.1", ip=IP):
        return self.call("GET", "/p/d/%s/sub" % token, headers={"user-agent": ua}, ip=ip)

    def dev_admin(self, method, did, body=None):
        return self.call(method, "/api/gw/devices/%s/sub" % did, body=body)

    def dev_token(self, did="d-00000001"):
        url = userpage.dev_sub_enable(did)
        self.assertRegex(url, r"/p/d/[A-Za-z0-9_-]{43}/sub$")
        return url.split("/p/d/")[1].split("/")[0]

    def test_q09_headers_on_user_and_device_subs_for_all_apps(self):
        tok = self.sub_token()
        for ua in ("Happ/3.3.1", "karing/1.2.10.1301", "v2rayN/7.10.0", "Incy/1.0", "HiddifyNext/2.5.7"):
            r = self.sub(tok, ua=ua)
            self.assertEqual(r.status, 200, ua)
            self.assertEqual(r.headers["Content-Type"], "text/plain; charset=utf-8")
            self.assertEqual(r.headers["Cache-Control"], "no-store")
            self.assertEqual(r.headers["profile-update-interval"], "12")
            self.assertEqual(r.headers["subscription-userinfo"], "upload=0; download=0; total=0; expire=0")
            self.assertTrue(r.headers["profile-title"].startswith("base64:"))
            self.assertEqual(base64.b64decode(r.headers["profile-title"][7:]).decode("utf-8"),
                             "goKaskad K-3 · %s" % NAME1)
            self.assertNotIn("Content-Disposition", r.headers)
            self.assertEqual(r.headers["X-Robots-Tag"], "noindex, nofollow")
            self.assertEqual(r.headers["X-Content-Type-Options"], "nosniff")
            self.assertEqual(r.headers["Referrer-Policy"], "no-referrer")

        # _sub_headers sanitizes CR/LF and only allows clean https:// support-url
        h = userpage._sub_headers("Test\r\nInjected", support_url="https://support.example.com/help")
        self.assertEqual(base64.b64decode(h["profile-title"][7:]).decode("utf-8"), "TestInjected")
        self.assertEqual(h["support-url"], "https://support.example.com/help")
        for bad_url in ("http://insecure.example.com", "javascript:alert(1)",
                        "https://example.com/\r\nX-Evil: 1", "https://example.com/" + "a" * 300):
            self.assertNotIn("support-url", userpage._sub_headers("Ok", support_url=bad_url))

    def test_q15_device_sub_serves_only_single_device_never_siblings(self):
        # User UID1 has d-00000001 (vless+wg), d-00000002 (vless), d-00000003 (wg)
        tok1 = self.dev_token("d-00000001")
        r = self.dev_sub_req(tok1)
        self.assertEqual(r.status, 200)
        links = self.links(r)
        # ONLY d-00000001's vless and wg links — never d-00000002 or d-00000003 or other user's d-00000005
        self.assertEqual([x.split("://")[0] for x in links], ["vless", "amneziawg"])
        body = "\n".join(links)
        self.assertIn("d-00000001", body)
        for other in ("d-00000002", "d-00000003", "d-00000004", "d-00000005"):
            self.assertNotIn(other, body)
        self.assertEqual(r.headers["subscription-userinfo"], "upload=0; download=0; total=0; expire=0")
        self.assertEqual(r.headers["Cache-Control"], "no-store")
        title = base64.b64decode(r.headers["profile-title"][7:]).decode("utf-8")
        self.assertEqual(title, "goKaskad K-3 · Телефон")

    def test_q15_token_isolation_constant_time_and_security(self):
        dev_tok = self.dev_token("d-00000001")
        user_sub_tok = self.sub_token()
        user_page_tok = self.token()

        # Cross-namespace tokens must NEVER work
        self.assertIsNone(userpage.find_token(dev_tok))
        self.assertIsNone(userpage.find_token(dev_tok, sub=True))
        self.assertIsNone(userpage.find_dev_sub_token(user_sub_tok))
        self.assertIsNone(userpage.find_dev_sub_token(user_page_tok))
        self.assertEqual(self.sub(dev_tok).status, 404)
        self.assertEqual(self.shell(dev_tok).status, 404)
        self.assertEqual(self.dev_sub_req(user_sub_tok).status, 404)
        self.assertEqual(self.dev_sub_req(user_page_tok).status, 404)

        # Link-preview bot gets 404
        self.assertEqual(self.dev_sub_req(dev_tok, ua="TelegramBot (like TwitterBot)").status, 404)

        # Server access log path redaction matches /p/d/<tok>/sub
        self.assertTrue(server.PAGE_PATH.match("/p/d/%s/sub" % dev_tok))

        # Token is stored in secrets.json under dev.<id>.sub and never appears in logs or state
        sec = ksecrets.load()
        self.assertEqual(sec.get("dev.d-00000001.sub"), dev_tok)
        with open(paths.state(), encoding="utf-8") as f:
            self.assertNotIn(dev_tok, f.read())
        with open(paths.log(), encoding="utf-8") as f:
            self.assertNotIn(dev_tok, f.read())

    def test_q15_lifecycle_rotate_disable_paused_and_ban(self):
        # Admin API GET/POST enable, rotate, disable
        r = self.dev_admin("GET", "d-00000001")
        doc = json.loads(r.body)
        self.assertEqual((r.status, doc["ok"], doc["enabled"], doc["path"]), (200, True, False, None))

        doc1 = json.loads(self.dev_admin("POST", "d-00000001", {"action": "enable"}).body)
        self.assertTrue(doc1["enabled"])
        self.assertRegex(doc1["path"], r"^/p/d/[A-Za-z0-9_-]{43}/sub$")
        tok1 = doc1["path"].split("/")[3]
        self.assertEqual(self.dev_sub_req(tok1).status, 200)

        # Rotate immediately kills old token (404) and activates new one (200)
        doc2 = json.loads(self.dev_admin("POST", "d-00000001", {"action": "rotate"}).body)
        tok2 = doc2["path"].split("/")[3]
        self.assertNotEqual(tok1, tok2)
        self.assertEqual(self.dev_sub_req(tok1).status, 404)
        self.assertEqual(self.dev_sub_req(tok2).status, 200)

        # Disabled device returns 200 empty body (not a 404 miss)
        st = state.load()
        model.get_device(st, "d-00000001")["enabled"] = False
        state.save(st)
        r_off = self.dev_sub_req(tok2)
        self.assertEqual((r_off.status, r_off.body), (200, b""))

        # Re-enable device, pause user -> 200 empty body
        st = state.load()
        model.get_device(st, "d-00000001")["enabled"] = True
        model.get_user(st, UID1)["enabled"] = False
        state.save(st)
        r_paused = self.dev_sub_req(tok2)
        self.assertEqual((r_paused.status, r_paused.body), (200, b""))

        # Restore user, then disable device sub -> 404
        st = state.load()
        model.get_user(st, UID1)["enabled"] = True
        state.save(st)
        doc3 = json.loads(self.dev_admin("POST", "d-00000001", {"action": "disable"}).body)
        self.assertFalse(doc3["enabled"])
        self.assertEqual(self.dev_sub_req(tok2).status, 404)

        # Unknown device -> 404, bad action -> 400
        self.assertEqual(self.dev_admin("GET", "d-0000dead").status, 404)
        self.assertEqual(self.dev_admin("POST", "d-00000001", {"action": "nope"}).status, 400)

        # Public URL formatting
        self.write_access(public=True, port=443, host="vpn.example.com")
        tok3 = self.dev_token("d-00000001")
        self.assertEqual(userpage.dev_sub_url("d-00000001"), "https://vpn.example.com/p/d/%s/sub" % tok3)

        # Shared IP ban protects /p/d/<tok>/sub
        userpage.GUARDS.reset()
        for i in range(10):
            self.assertEqual(self.dev_sub_req(("B" * 42) + str(i)).status, 404)
        self.assertTrue(userpage.GUARDS.banned(IP))
        self.assertEqual(self.dev_sub_req(tok3).status, 404)
        self.assertEqual(self.dev_sub_req(tok3, ip="198.51.100.77").status, 200)

    def test_q15_dev_sub_plan_has_no_secrets_and_single_device(self):
        plan = userpage.dev_sub_plan("d-00000001")
        self.assertEqual(plan["device"]["id"], "d-00000001")
        self.assertEqual(set(ln["device"] for ln in plan["lines"]), {"d-00000001"})
        dump = json.dumps(plan, ensure_ascii=False)
        self.assertNotIn("vless://", dump)
        self.assertNotIn("amneziawg://", dump)

    def test_z5_device_reset_preserves_device_sub_link_with_rotated_keys(self):
        did = "d-00000001"
        tok = self.dev_token(did)
        r_before = self.dev_sub_req(tok)
        self.assertEqual(r_before.status, 200)
        links_before = self.links(r_before)
        old_vless = next(x for x in links_before if x.startswith("vless://"))
        old_key = ksecrets.load().get("dev.%s.vless.private" % did)
        self.assertIn(old_key, old_vless)

        runner = FakeRunner()

        def fake_apply(new_st, sec, _runner, probe=False):
            # Verify mutate wiped old VPN secrets while preserving dev.<did>.sub, then mint rotated keys
            self.assertIsNone(sec.get("dev.%s.vless.private" % did))
            self.assertEqual(sec.get("dev.%s.sub" % did), tok)
            sec.set("dev.%s.vless.private" % did, "ROTATED-VLESS-KEY-123")
            sec.set("dev.%s.wg.private" % did, "ROTATED-WG-KEY-456")
            return {"ok": True}

        with mock.patch.object(ops, "_apply", side_effect=fake_apply):
            ops.device_reset(runner, did)

        # Token survives reset and /p/d/<tok>/sub serves HTTP 200 with the newly rotated keys
        self.assertEqual(ksecrets.load().get("dev.%s.sub" % did), tok)
        r_after = self.dev_sub_req(tok)
        self.assertEqual(r_after.status, 200)
        links_after = self.links(r_after)
        new_vless = next(x for x in links_after if x.startswith("vless://"))
        self.assertIn("ROTATED-VLESS-KEY-123", new_vless)
        self.assertNotIn(old_key, new_vless)

        # Device deletion still removes dev.<did>.sub and immediately kills /p/d/<tok>/sub
        with mock.patch.object(ops, "_apply", return_value={"ok": True}):
            ops.device_del(runner, did)
        self.assertIsNone(ksecrets.load().get("dev.%s.sub" % did))
        self.assertEqual(self.dev_sub_req(tok).status, 404)


if __name__ == "__main__":
    unittest.main()
