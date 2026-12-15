"""Real HTTPS on a loopback-only fake node. No Telegram transport or live accounts."""
import gzip
import time
from unittest.mock import patch

from kaskad.bot import config
from kaskad.panel import auth, mini_panel, miniapp, routes, server
from tests.mcp.test_ai_operations import signed, TOKEN
from tests.panel.test_panel_proxy import DOMAIN, PREFIX, ProxyCase


class TelegramPanelTest(ProxyCase):
    def setUp(self):
        super().setUp()
        self.scenario()
        self.port_tls = self.public_on()
        self.cfg = config.Config({"BOT_TOKEN": TOKEN, "BOT_CHAT_ID": "321", "BOT_ADMINS": "322"})
        for change in (patch.object(config, "load", return_value=self.cfg), patch.object(miniapp, "_sessions", {}),
                       patch.object(miniapp, "_used", {}), patch.object(miniapp, "_attempts", auth.RateLimit(20, 60))):
            change.start()
            self.addCleanup(change.stop)
        self.key = self.sign_in(321)

    def sign_in(self, uid):
        result = self.call("POST", "/p/k3-ai/api", {"data": signed(uid)}, headers={"X-K3-Action": "login"},
                           port=self.port_tls, https=True)
        self.assertEqual(result.status, 200)
        self.assertFalse(result.cookies)
        return result.json()["session"]

    def mini(self, path, method="GET", body=None, **kw):
        headers = {"X-K3-Session": self.key, "X-Kaskad-Admin": "1"}
        headers.update(kw.pop("headers", {}))
        return self.call(method, mini_panel.BASE + "api/" + path, body, port=self.port_tls,
                         https=True, headers=headers, **kw)

    def test_frame_assets_follow_the_shipped_panel(self):
        get = lambda path, **kw: self.call("GET", path, port=self.port_tls, https=True, **kw)
        top = get("/p/k3-ai/")
        frame = get(mini_panel.BASE)
        self.assertIn("frame-src 'self'", top.headers["content-security-policy"])
        for r in (top, frame):
            self.assertEqual(r.status, 200)
            self.assertNotIn("x-frame-options", r.headers)
            self.assertIn("https://web.telegram.org", r.headers["content-security-policy"])
            self.assertNotIn("unsafe-inline", r.headers["content-security-policy"])
            self.assertNotIn(self.pb, r.text)
            self.assertNotIn(TOKEN, r.text)
            self.assertFalse(r.cookies)
        for rule in ("img-src 'self' data:", "font-src 'self'"):
            self.assertIn(rule, top.headers["content-security-policy"])
        self.assertNotIn("__KASKAD_LANG__", top.text)
        tpl = '<template id="panelTemplate" data-version="%s">' % server.STATIC.version
        self.assertEqual(top.text.count(tpl), 1)
        shell = top.text.split(tpl, 1)[1].split("</template>", 1)[0]
        self.assertNotIn("<script", shell)
        self.assertNotIn("<link", shell)
        self.assertNotIn("k3Splash", shell)
        self.assertIn('id="tabs"', shell)
        self.assertNotRegex(top.text, r'<iframe[^>]*\ssrc=')
        self.assertNotIn('id="menu"', top.text)
        self.assertIn('id="tabs"', frame.text)
        self.assertIn("telegram-panel.js", frame.text)
        admin = get(self.pb + "/")
        self.assertEqual(admin.headers["x-frame-options"], "DENY")
        self.assertIn("frame-ancestors 'none'", admin.headers["content-security-policy"])
        for ext, rx in (("css", mini_panel._CSS), ("js", mini_panel._JS)):
            r = get(mini_panel.BASE + "k3." + ext, headers={"Accept-Encoding": "gzip"})
            self.assertEqual(r.status, 200)
            data = gzip.decompress(r.body)
            pos = 0
            for filename, _ in rx.findall(admin.body):
                part = server.STATIC.entries[filename.decode()][0]
                self.assertTrue(data.startswith(part, pos), filename)
                pos += len(part) + (3 if ext == "js" else 1)
        for asset in ("pages/ovb.js", "fonts/onest.woff2", "telegram-panel.js"):
            self.assertEqual(get(mini_panel.BASE + asset).status, 200, asset)
        for asset in ("dev-mock.js", "dev-mock-scene-node3373.js", "../index.html", "user.html"):
            self.assertEqual(get(mini_panel.BASE + asset).status, 404, asset)

    def test_behind_nginx_without_a_secret_prefix(self):
        self.proxy_on(path=PREFIX, domain=DOMAIN)
        h = {"X-K3-Session": self.key, "X-Kaskad-Admin": "1", "X-Forwarded-Prefix": "/"}
        for path in ("/p/k3-ai/", mini_panel.BASE, mini_panel.BASE + "api/session", mini_panel.BASE + "api/overview"):
            r = self.pcall("GET", path, headers=h)
            self.assertEqual(r.status, 200, path)
            self.assertNotIn(PREFIX, r.text)
            self.assertFalse(r.cookies)
        path = mini_panel.BASE + "api/appearance"
        self.assertEqual(self.pcall("PUT", path, {"theme":"light"}, headers=h, origin="https://" + DOMAIN).status, 200)
        self.assertEqual(self.pcall("GET", path, headers=h, proto="http").status, 403)
        self.assertEqual(self.pcall("GET", path, headers=dict(h, **{"X-Forwarded-Prefix":"/"+PREFIX})).status, 403)

    def test_site_status_never_relays_private_preview_or_panel_links(self):
        from kaskad.site import ops
        doc = {"ok": True, "email": "owner@example.test", "site": {"panel_url_masked": "private-url",
               "guard": {"staging": {"ptok": "private-token", "preview_token": "private-token"}, "backup": True}}}
        with patch.object(ops, "status", return_value=doc):
            r = self.mini("site")
        self.assertEqual(r.status, 200)
        self.assertEqual(r.json()["site"]["guard"], {"backup": True})
        self.assertNotIn("private-", r.text)
        self.assertNotIn("owner@", r.text)
        for s in (self.pb, TOKEN, self.key):
            with patch.object(ops, "status", return_value={"ok": True, "other": s}):
                self.assertEqual(self.mini("site").status, 403)

    def test_identity_is_checked_again_and_cookies_never_grant_telegram_access(self):
        h = {"X-K3-Session": self.key, "X-Kaskad-Admin": "1"}
        self.assertEqual(self.call("GET", mini_panel.BASE + "api/overview", headers=h).status, 403)
        self.assertEqual(self.call("GET", self.pb + "/api/overview", port=self.port_tls, https=True, headers=h).status, 401)
        normal = auth.SESSIONS.create("password", "127.0.0.1")
        self.assertEqual(self.mini("overview", headers={"X-K3-Session": ""}, cookie=normal).status, 401)
        for extra in ({"X-Kaskad-Admin": ""}, {"Origin": "null"}, {"Origin": "https://other.invalid"},
                      {"Sec-Fetch-Site": "cross-site"}, {"Sec-Fetch-Site": "same-site"}):
            for path, method in (("overview", "GET"), ("appearance", "PUT")):
                self.assertEqual(self.mini(path, method, headers=extra).status, 403)
        self.assertTrue(self.mini("session").json()["owner"])
        self.cfg.token = "changed"
        self.assertEqual(self.mini("overview").status, 401)
        self.assertTrue(auth.SESSIONS.alive(normal))

    def test_shared_appearance_and_mobile_navigation(self):
        cookie = auth.SESSIONS.create("password", "127.0.0.1")
        normal = dict(port=self.port_tls, https=True, cookie=cookie)
        self.ok("PUT", self.pb + "/api/appearance", {"theme": "light", "accent": "mint"}, **normal)
        self.assertEqual(self.mini("appearance").json()["appearance"]["theme"], "light")
        self.assertEqual(self.mini("appearance", "PUT", {"theme": "system"}).status, 200)
        ap = self.ok("GET", self.pb + "/api/appearance", **normal)["appearance"]
        self.assertEqual((ap["theme"], ap["accent"]), ("system", "mint"))
        self.assertEqual(self.mini("appearance", "PUT", {"theme": "wrong"}).status, 400)
        for path in ("panel", "overview", "gw/people", "gw/exits", "gw/inbounds", "forwards", "rules", "scheme"):
            r = self.mini(path)
            self.assertEqual(r.status, 200, path)
            self.assertNotIn(self.pb, r.text)
            self.assertNotIn(TOKEN, r.text)
            self.assertNotIn(self.key, r.text)
            self.assertFalse(r.cookies)
        self.assertEqual(self.mini("panel").json()["you"]["via"], "telegram")

    def test_route_preview_is_available_without_rule_or_hosting_writes(self):
        for key in (self.key, self.sign_in(322)):
            h = {"X-K3-Session": key}
            r = self.mini("rules/dry-run", "POST", {"target": "example.org"}, headers=h)
            self.assertEqual(r.status, 200)
            self.assertTrue(r.json()["ok"])
            self.assertEqual(self.mini("host/bench/123456789a", headers=h).status, 404)
            self.assertEqual(self.mini("host/bench/compare", headers=h).status, 404)
            for method, path in (("PUT", "rules/priority"), ("POST", "rules/priority/items"),
                                 ("POST", "host/bench"), ("GET", "host/bench/export"),
                                 ("GET", "host/bench/price"), ("PUT", "host/bench/schedule"),
                                 ("GET", "gw/exit-providers"), ("POST", "gw/exit-providers/pilot")):
                self.assertEqual(self.mini(path, method, {}, headers=h).status, 403)

    def test_allowed_bot_action_and_denials_even_with_a_panel_cookie(self):
        admin = self.sign_in(322)
        cookie = auth.SESSIONS.create("password", "127.0.0.1")
        for key in (self.key, admin):
            self.key = key
            name = "Additional user" if key == admin else "Owner user"
            r = self.mini("gw/users", "POST", {"name": name})
            self.assertEqual(r.status, 200)
            self.assertIn(name, self.mini("gw/people").text)
            for method, path in (
                    ("GET", "github"), ("GET", "gw/pending"), ("GET", "site/panel-url"), ("POST", "panel/link"), ("PUT", "panel/password"),
                    ("POST", "login"), ("POST", "backup/export"), ("GET", "gw/tokens"),
                    ("POST", "gw/ai/chat"), ("GET", "gw/users/u-12345678/sub"), ("POST", "bot/test"),
                    ("POST", "gw/devices/d-12345678/issue"), ("POST", "gw/nodes/n-12345678/access"),
                    ("POST", "gw/exit-providers/browser"), ("POST", "gw/enable"), ("PUT", "gw/host"), ("GET", "unknown"),
                    ("PATCH", "gw/display-country"), ("POST", "scheme/apply"), ("PUT", "gw/policy"),
                    ("POST", "gw/awg/engine")):
                r = self.mini(path, method, {"force": True}, cookie=cookie)
                self.assertEqual(r.status, 403, path)
                self.assertFalse(r.cookies)
            self.assertEqual(self.mini("gw/users", "POST", {"name": "Denied", "via": "group:g-000000"}).status, 403)
            self.assertEqual(self.mini("site/mode", "PUT", {"confirm_sha": "x"}).status, 403)
            self.assertEqual(self.mini("lang", "POST", {"lang": "invalid"}).status, 403 if key == admin else 400)
        self.assertFalse(self.mini("session").json()["owner"])
        self.cfg.admins.clear()
        self.assertEqual(self.mini("appearance").status, 401)
        self.assertTrue(auth.SESSIONS.alive(cookie))

    def test_chat_uses_panel_language_and_only_owner_can_change_it(self):
        for lang, other in (("en", "ru"), ("ru", "en")):
            self.assertEqual(self.mini("lang", "POST", {"lang": lang}).status, 200)
            result = self.call("POST", "/p/k3-ai/api", {"data": signed(322, query_id=lang)},
                               headers={"X-K3-Action": "login", "X-K3-Lang": other},
                               port=self.port_tls, https=True)
            self.assertEqual(result.status, 200)
            self.assertEqual(result.json()["lang"], lang)
            admin = {"X-K3-Session": result.json()["session"]}
            self.assertEqual(self.mini("lang", "POST", {"lang": other}, headers=admin).status, 403)
            frame = self.call("GET", mini_panel.BASE, port=self.port_tls, https=True)
            self.assertIn('<html lang="' + lang + '"', frame.text)

    def test_events_and_logout_use_the_same_session_as_chat(self):
        req = routes.Request("GET", mini_panel.BASE + "api/events", scheme="https",
                             headers={"x-k3-session": self.key, "x-kaskad-admin": "1"})
        stream = mini_panel.panel_api(req)
        self.addCleanup(stream.hub.unsubscribe)
        self.assertTrue(stream.allowed())
        self.assertEqual(self.mini("logout", "POST", {}).status, 200)
        self.assertFalse(stream.allowed())
        self.assertEqual(self.mini("session").status, 401)
        r = self.call("POST", "/p/k3-ai/api", {}, headers={"X-K3-Action": "activity", "X-K3-Session": self.key},
                      port=self.port_tls, https=True)
        self.assertEqual(r.status, 401)

    def test_revocation_and_expiry(self):
        self.cfg.chat_id = "456"
        self.cfg.admins.append("321")
        self.assertEqual(self.mini("session").status, 401)
        self.key = self.sign_in(322)
        with patch.object(time, "time", return_value=time.time() + 1801):
            self.assertEqual(self.mini("appearance").status, 401)
