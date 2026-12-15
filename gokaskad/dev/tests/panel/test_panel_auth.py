"""Login to the panel (WP-P1, spec §3.1): password, floor, KDF slots, tries per address, sessions and cookies,
the SSH tunnel, one-time links."""

import json
import os
import stat
import threading
import time
from unittest import mock

from kaskad.i18n import tr
from kaskad.panel import auth, conf
from tests.helpers import RootCase
from tests.panel.panelcase import PanelCase


class PasswordTest(RootCase):
    def setUp(self):
        super().setUp()
        self._p = mock.patch.object(auth, "SCRYPT_N", 1 << 10)
        self._p.start()

    def tearDown(self):
        self._p.stop()
        super().tearDown()

    def test_set_and_verify_hash_only_0600(self):
        self.assertFalse(auth.password_set())
        res = auth.set_password("очень-секретный-1", "boss")
        self.assertEqual(res["login"], "boss")
        p = auth.password_path()
        self.assertEqual(stat.S_IMODE(os.stat(p).st_mode), 0o600)
        text = self.read("/etc/kaskad/panel/password.json")
        self.assertNotIn("очень-секретный-1", text)
        rec = json.loads(text)
        self.assertEqual((rec["algo"], rec["n"], rec["r"], rec["p"]), ("scrypt", 1 << 10, 8, 1))
        self.assertTrue(auth.verify("boss", "очень-секретный-1"))
        self.assertFalse(auth.verify("boss", "очень-секретный-2"))
        self.assertFalse(auth.verify("admin", "очень-секретный-1"))
        auth.set_password("другой-пароль-2")                       # the login stays
        self.assertTrue(auth.verify("boss", "другой-пароль-2"))

    def test_bad_new_passwords_and_records(self):
        for bad in ("short", " с пробелом в начале", "x" * 201, "line\nbreak-1234"):
            with self.assertRaises(auth.KaskadError):
                auth.set_password(bad)
        with self.assertRaises(auth.KaskadError):
            auth.set_password("хороший-пароль", "плохой логин")
        auth.set_password("хороший-пароль")
        rec = json.loads(self.read("/etc/kaskad/panel/password.json"))
        rec["n"] = 1 << 22                                           # absurd parameters are not believed
        self.write("/etc/kaskad/panel/password.json", json.dumps(rec))
        self.assertEqual(auth.record(), {})
        self.assertFalse(auth.verify("admin", "хороший-пароль"))

    def test_kdf_runs_for_an_unknown_login_and_without_a_password(self):
        calls = []
        real = auth._derive

        def spy(pw, rec):
            calls.append(rec.get("login"))
            return real(pw, rec)
        with mock.patch.object(auth, "_derive", spy):
            self.assertFalse(auth.verify("admin", "что-нибудь-длинное"))     # no password at all
            auth.set_password("хороший-пароль", "boss")
            calls[:] = []
            self.assertFalse(auth.verify("nobody", "хороший-пароль"))
            self.assertTrue(auth.verify("boss", "хороший-пароль"))
        self.assertEqual(calls, ["", "boss"])                               # the dummy, then the real record

    def test_rate_limit_slot_before_the_check(self):
        rl = auth.RateLimit(limit=5, window=900)
        got = [rl.begin("1.2.3.4", now=1000 + i) for i in range(5)]
        self.assertEqual([g[0] for g in got], [True] * 5)
        self.assertEqual(got[-1][2], 0)
        allowed, retry, _ = rl.begin("1.2.3.4", now=1010)
        self.assertFalse(allowed)
        self.assertEqual(retry, 900 - 10)
        self.assertTrue(rl.begin("1.2.3.5", now=1010)[0])                    # another address
        self.assertTrue(rl.begin("1.2.3.4", now=1000 + 901)[0])             # the first try left the window
        rl.clear("1.2.3.4")
        self.assertEqual(rl.begin("1.2.3.4", now=1950)[2], 4)

    def test_buckets_and_tunnel_rules(self):
        self.assertEqual(auth.bucket("203.0.113.5"), "203.0.113.5")
        self.assertEqual(auth.bucket("2001:db8:1:2:3:4:5:6"), "2001:db8:1:2::/64")
        self.assertEqual(auth.bucket("::ffff:127.0.0.1"), "127.0.0.1")
        self.assertTrue(auth.tunnel({}, "127.0.0.1", True))
        self.assertTrue(auth.tunnel({}, "::1", True))
        self.assertFalse(auth.tunnel({}, "127.0.0.1", False))                 # the public listener
        self.assertFalse(auth.tunnel({"x-forwarded-for": ""}, "127.0.0.1", True))
        self.assertFalse(auth.tunnel({"x-forwarded-host": "a"}, "127.0.0.1", True))
        self.assertFalse(auth.tunnel({"forwarded": "for=1.2.3.4"}, "127.0.0.1", True))
        self.assertFalse(auth.tunnel({"x-real-ip": "1.2.3.4"}, "127.0.0.1", True))
        self.assertFalse(auth.tunnel({}, "10.0.0.5", True))
        self.assertFalse(auth.tunnel({}, "127.0.0.1", True, public=True))
        self.assertFalse(auth.tunnel({}, "127.0.0.1", True, require_password=True))

    def test_links_are_stored_hashed_single_use_and_expire(self):
        now = [1790000000.0]
        with mock.patch.object(auth, "_now", lambda: now[0]):
            t1 = auth.issue_link("cli")
            t2 = auth.issue_link("bot", ttl=120)
            text = self.read("/etc/kaskad/panel/links.json")
            self.assertNotIn(t1, text)
            self.assertNotIn(t2, text)
            self.assertEqual(stat.S_IMODE(os.stat(auth.links_path()).st_mode), 0o600)
            self.assertTrue(auth.redeem_link(t1))
            self.assertFalse(auth.redeem_link(t1))                          # burnt
            now[0] += 121
            self.assertFalse(auth.redeem_link(t2))                          # expired
            self.assertFalse(auth.redeem_link("not a token"))

    def test_sessions_idle_and_password_change(self):
        now = [1790000000.0]
        with mock.patch.object(auth, "_now", lambda: now[0]):
            ss = auth.Sessions()
            seen = []
            ss.on_change = seen.append
            tok = ss.create("tunnel")
            self.assertEqual(ss.get(tok)["via"], "tunnel")
            now[0] += auth.IDLE - 10
            self.assertIsNotNone(ss.get(tok))                               # a request restarts the idle clock
            now[0] += auth.IDLE - 10
            self.assertIsNotNone(ss.get(tok))
            now[0] += auth.IDLE + 1
            self.assertIsNone(ss.get(tok))
            self.assertEqual(seen[0], 1)
            auth.set_password("первый-пароль")
            tok = ss.create("password")
            self.assertIsNotNone(ss.get(tok))
            time.sleep(0.01)
            auth.set_password("второй-пароль")
            self.assertIsNone(ss.get(tok))                                  # the password changed
            self.assertIsNone(ss.get("x" * 43))
            self.assertEqual(ss.count(), 0)

    def test_timed_storage_scope_revocation_and_invalid_records(self):
        auth.set_password("первый-пароль")
        ss = auth.Sessions()
        base = "/app-example"
        local = ss.create("password", "127.0.0.1", 3600)
        remote = ss.create("link", "192.0.2.5", 7776000, base)
        legacy = ss.create("password", "192.0.2.5")
        path = auth.session_path()
        self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600)
        raw = auth.util.read_text(path)
        for value in (local, remote, legacy, auth._hash(legacy), "192.0.2.5", base, "первый-пароль"):
            self.assertNotIn(value, raw)
        self.assertIn(auth._hash(remote), raw)
        restored = auth.Sessions()
        restored.restore("/app-new")
        self.assertTrue(restored.alive(local))
        self.assertFalse(restored.alive(remote))
        restored = auth.Sessions()
        restored.restore(base)
        self.assertEqual(restored.count(), 2)
        self.assertEqual(restored.drop_remote(), 1)
        after = auth.Sessions()
        after.restore(base)
        self.assertTrue(after.alive(local))
        self.assertFalse(after.alive(remote))
        auth.set_password("второй-пароль")
        after = auth.Sessions()
        after.restore(base)
        self.assertEqual(after.count(), 0)
        for invalid in ("broken", '{"schema":1,"sessions":[]}', '{"schema":1,"sessions":{"bad":23}}'):
            auth.util.atomic_write(path, invalid)
            after.restore(base)
            self.assertEqual(after.count(), 0)

    def test_timed_session_cannot_be_extended_by_invalid_store_or_early_clock(self):
        now = [1800000000.0]
        with mock.patch.object(auth, "_now", lambda: now[0]):
            ss = auth.Sessions()
            tok = ss.create("link", "192.0.2.9", 3600)
            now[0] -= 1
            restored = auth.Sessions()
            restored.restore("")
            self.assertFalse(restored.alive(tok))
            now[0] += 2
            path = auth.session_path()
            doc = json.loads(auth.util.read_text(path))
            doc["sessions"][auth._hash(tok)]["ttl"] = 7776001
            auth.util.atomic_write(path, json.dumps(doc))
            restored.restore("")
            self.assertFalse(restored.alive(tok))

    def test_timed_session_write_failure_does_not_leave_a_reusable_login(self):
        ss = auth.Sessions()
        with mock.patch.object(auth.util, "atomic_write", side_effect=OSError("full")):
            with self.assertRaises(OSError):
                ss.create("link", ttl=3600)
            self.assertEqual(ss.count(), 0)
        tok = ss.create("link", ttl=3600)
        ss.create("password", ttl=86400)
        with mock.patch.object(auth.util, "atomic_write", side_effect=OSError("full")):
            self.assertTrue(ss.drop(tok))
        restored = auth.Sessions()
        restored.restore("")
        self.assertFalse(restored.alive(tok))

    def test_cookie_header_parsing(self):
        tok = "A" * 43
        self.assertEqual(auth.cookie_token({"cookie": "a=b; %s=%s; c=d" % (auth.COOKIE, tok)}), tok)
        self.assertEqual(auth.cookie_token({"cookie": "%s=bad token" % auth.COOKIE}), "")
        self.assertEqual(auth.set_cookie(tok, False), "%s=%s; HttpOnly; SameSite=Strict; Path=/" % (auth.COOKIE, tok))
        self.assertTrue(auth.set_cookie(tok, True).endswith("; Secure"))


class LoginHttpTest(PanelCase):
    def setUp(self):
        super().setUp()
        auth.set_password("правильный-пароль", "admin")

    def test_good_login_cookie_and_the_session(self):
        r = self.call("POST", "/api/login", {"login": "admin", "password": "правильный-пароль"}, tunnel=False)
        self.assertEqual(r.status, 200, r)
        self.assertEqual(r.json(), {"ok": True, "via": "password"})
        (c,) = r.cookies
        self.assertRegex(c, r"^kaskad_session=[A-Za-z0-9_-]{40,}; HttpOnly; SameSite=Strict; Path=/$")
        tok = self.cookie_of(r)
        self.assertEqual(self.err(401, "GET", "/api/overview", tunnel=False)["data"], {"auth": "required"})
        self.assertTrue(self.ok("GET", "/api/overview", tunnel=False, cookie=tok)["ok"])
        doc = self.ok("GET", "/api/session", tunnel=False, cookie=tok)
        self.assertEqual((doc["auth"], doc["via"], doc["login"]), (True, "password", "admin"))
        self.assertIn("вход по паролю", self.read("/var/log/kaskad.log"))
        self.assertNotIn("правильный-пароль", self.read("/var/log/kaskad.log"))
        r = self.call("POST", "/api/logout", tunnel=False, cookie=tok)
        self.assertEqual(r.status, 200)
        self.assertIn("Max-Age=0", r.cookies[0])
        self.err(401, "GET", "/api/overview", tunnel=False, cookie=tok)

    def test_every_duration_expires_at_the_fixed_deadline_even_for_active_tabs(self):
        now = [1800000000.0]
        with mock.patch.object(auth, "_now", lambda: now[0]):
            for seconds in (3600, 86400, 604800, 2592000, 7776000):
                with self.subTest(seconds=seconds):
                    r = self.call("POST", "/api/login", {"password": "правильный-пароль", "session_ttl": seconds},
                                  tunnel=False)
                    self.assertEqual(r.status, 200)
                    c, = r.cookies
                    self.assertIn("Max-Age=%d" % seconds, c)
                    self.assertIn("HttpOnly; SameSite=Strict", c)
                    self.assertIn("Max-Age=%d; Path=/app-example/; Secure" % seconds,
                                  auth.cookie_for(c, True, "/app-example/"))
                    tok = self.cookie_of(r)
                    now[0] += seconds - 1
                    restored = auth.Sessions()
                    restored.restore("")
                    self.assertTrue(restored.alive(tok))
                    self.assertEqual(restored.get(tok)["expires_in"], 1)
                    session = self.ok("GET", "/api/session", tunnel=False, cookie=tok)
                    self.assertEqual(session["expires_in"], 1)
                    now[0] += 1
                    self.assertFalse(auth.SESSIONS.alive(tok))
                    self.assertFalse(restored.alive(tok))
                    self.err(401, "GET", "/api/overview", tunnel=False, cookie=tok)
                    self.assertFalse(os.path.exists(auth.session_path()))

    def test_timed_logout_and_password_change_survive_restart(self):
        now = [1800000000.0]
        with mock.patch.object(auth, "_now", lambda: now[0]):
            def signin():
                return self.cookie_of(self.call("POST", "/api/login",
                                                {"password": "правильный-пароль", "session_ttl": 86400}, tunnel=False))
            first, other = signin(), signin()
            now[0] += 120
            r = self.call("PUT", "/api/panel/password", {"current": "правильный-пароль", "password": "новый-пароль-123"},
                          tunnel=False, cookie=first)
            self.assertEqual(r.status, 200)
            self.assertIn("Max-Age=86280", r.cookies[0])
            current = self.cookie_of(r)
            restored = auth.Sessions()
            restored.restore("")
            self.assertFalse(restored.alive(first))
            self.assertFalse(restored.alive(other))
            self.assertEqual(restored.get(current)["expires_in"], 86280)
            self.ok("POST", "/api/logout", tunnel=False, cookie=current)
            after = auth.Sessions()
            after.restore("")
            self.assertFalse(after.alive(current))

    def test_invalid_duration_issues_no_cookie_and_does_not_spend_link(self):
        token = auth.issue_link("cli")
        for value in (None, True, False, 3600.0, -1, 0, 7200, 7776001, "3600", [], {}):
            with self.subTest(value=value):
                self.err(400, "POST", "/api/login", {"password": "правильный-пароль", "session_ttl": value},
                         tunnel=False)
                self.err(400, "POST", "/login", {"t": token, "session_ttl": value}, tunnel=False)
        self.assertTrue(auth.link_alive(token))
        self.assertEqual(auth.SESSIONS.count(), 0)
        r = self.call("POST", "/login", {"t": token, "session_ttl": 2592000}, tunnel=False)
        self.assertIn("Max-Age=2592000", r.cookies[0])
        self.assertFalse(auth.link_alive(token))
        self.assertTrue(auth.SESSIONS.alive(self.cookie_of(r)))

    def test_the_session_says_what_the_server_has_only_to_the_admin(self):
        """T-3377 Н-2: «has» of /api/session — what the panel may ask for of its optional parts; activity is true only
        with the route (3.3.7.10), so the panel does not ask a server without it (no 404 in the console). Before the
        login the public answer has no «has»."""
        from kaskad.panel import routes
        doc = self.ok("GET", "/api/session", tunnel=False)
        self.assertEqual(doc["auth"], False)
        self.assertNotIn("has", doc)
        r = self.call("POST", "/api/login", {"login": "admin", "password": "правильный-пароль"}, tunnel=False)
        tok = self.cookie_of(r)
        doc = self.ok("GET", "/api/session", tunnel=False, cookie=tok)
        route = routes.find("GET", "/api/gw/activity")[0]
        self.assertEqual(doc["has"], {"activity": isinstance(route, routes.Route)})
        self.assertIs(doc["has"]["activity"], True)                          # 3.3.7.9: the route is there
        with mock.patch.object(routes, "ROUTES", [r for r in routes.ROUTES if r.pattern != r"/api/gw/activity"]):
            self.assertIs(self.ok("GET", "/api/session", tunnel=False, cookie=tok)["has"]["activity"], False)

    def test_login_needs_the_csrf_header_too(self):
        self.err(403, "POST", "/api/login", {"password": "правильный-пароль"}, csrf=False, tunnel=False)

    def test_bad_password_then_the_address_is_blocked(self):
        for left in (4, 3, 2, 1, 0):
            doc = self.err(401, "POST", "/api/login", {"login": "admin", "password": "неправильный-пароль"},
                           tunnel=False)
            self.assertEqual(doc["data"], {"left": left, "auth": "failed"})
            self.assertEqual(doc["error"], "Неверный логин или пароль.")
        r = self.call("POST", "/api/login", {"login": "admin", "password": "правильный-пароль"}, tunnel=False)
        self.assertEqual(r.status, 429)                                   # even the right one: blocked
        self.assertTrue(900 - 5 <= int(r.headers["retry-after"]) <= 900)
        self.assertEqual(r.json()["data"]["auth"], "limit")
        self.assertIn("5 неверных паролей с адреса 127.0.0.1", self.read("/var/log/kaskad.log"))

    def test_good_login_clears_the_tries(self):
        for _ in range(4):
            self.err(401, "POST", "/api/login", {"password": "неправильный-пароль"}, tunnel=False)
        self.login("правильный-пароль")
        for _ in range(4):
            self.err(401, "POST", "/api/login", {"password": "неправильный-пароль"}, tunnel=False)

    def test_parallel_burst_gets_no_more_than_five_tries_and_two_kdf_at_once(self):
        active, peak, lock = [0], [0], threading.Lock()
        real = auth._derive

        def slow(pw, rec):
            with lock:
                active[0] += 1
                peak[0] = max(peak[0], active[0])
            time.sleep(0.15)
            try:
                return real(pw, rec)
            finally:
                with lock:
                    active[0] -= 1
        codes = []
        with mock.patch.object(auth, "_derive", slow):
            def one():
                r = self.call("POST", "/api/login", {"password": "неправильный-пароль"}, tunnel=False)
                with lock:
                    codes.append(r.status)
            ts = [threading.Thread(target=one) for _ in range(8)]
            for t in ts:
                t.start()
            for t in ts:
                t.join(20)
        self.assertEqual(sorted(codes), [401] * 5 + [429] * 3)
        self.assertEqual(peak[0], 2)

    def test_floor_of_the_answer(self):
        with mock.patch.object(auth, "FLOOR", 0.35):
            t = time.monotonic()
            self.err(401, "POST", "/api/login", {"login": "nobody", "password": "что-нибудь-длинное"}, tunnel=False)
            self.assertGreaterEqual(time.monotonic() - t, 0.34)

    def test_password_change_ends_the_other_sessions(self):
        tok = self.login("правильный-пароль")
        other = self.login("правильный-пароль")
        r = self.call("PUT", "/api/panel/password", {"current": "правильный-пароль", "password": "новый-пароль-123"},
                      tunnel=False, cookie=tok)
        self.assertEqual(r.status, 200, r)
        mine = self.cookie_of(r)
        self.assertTrue(mine and mine != tok)
        self.err(401, "GET", "/api/overview", tunnel=False, cookie=other)
        self.err(401, "GET", "/api/overview", tunnel=False, cookie=tok)
        self.assertTrue(self.ok("GET", "/api/overview", tunnel=False, cookie=mine)["ok"])
        self.err(403, "PUT", "/api/panel/password", {"current": "не-тот-пароль", "password": "ещё-один-пароль"},
                 tunnel=False, cookie=mine)


class TunnelTest(PanelCase):
    def test_loopback_without_proxy_headers_is_admin(self):
        doc = self.ok("GET", "/api/session")
        self.assertEqual((doc["auth"], doc["via"], doc["password"]), (True, "tunnel", False))
        self.assertTrue(self.ok("GET", "/api/overview")["ok"])
        self.err(401, "GET", "/api/overview", tunnel=False)
        self.err(401, "GET", "/api/overview", headers={"X-Forwarded-Proto": "https"})

    def test_require_password_and_open_mode_take_the_tunnel_away(self):
        self.err(400, "PUT", "/api/panel/settings", {"require_password": True})     # no password yet: refused
        auth.set_password("правильный-пароль")
        self.ok("PUT", "/api/panel/settings", {"require_password": True})
        self.err(401, "GET", "/api/overview")
        tok = self.login("правильный-пароль", tunnel=True)
        self.assertTrue(self.ok("GET", "/api/overview", cookie=tok)["ok"])
        cfg = conf.load()
        cfg["require_password"] = False
        conf.save(cfg)
        self.panel.reload()
        self.assertTrue(self.ok("GET", "/api/overview")["ok"])
        self.public_on()
        self.err(401, "GET", "/api/overview")                              # open mode: the tunnel asks too


class LinkTest(PanelCase):
    SLACK = "Slackbot-LinkExpanding 1.0 (+https://api.slack.com/robots)"

    def links_file(self):
        return self.read("/etc/kaskad/panel/links.json")

    def test_the_get_shows_a_page_and_spends_nothing_the_post_logs_in_once(self):
        """HUNT-security 2026-11-15 S-1: a plain GET of /login?t= redeemed the link — a link-preview robot got the admin
        session, the owner «ссылка устарела». Now the GET is a page with a button; only its POST spends the link."""
        token = auth.issue_link("cli")
        before = self.links_file()
        for _ in range(2):                                              # a preview fetch, then the owner's own
            r = self.call("GET", "/login?t=" + token, tunnel=False)
            self.assertEqual(r.status, 200, r)
            self.assertEqual(r.cookies, [])
            self.assertEqual(self.links_file(), before)                 # nothing spent
        self.assertEqual(r.headers["content-type"], "text/html; charset=utf-8")
        self.assertEqual(r.headers["cache-control"], "no-store")
        self.assertEqual(r.headers["referrer-policy"], "no-referrer")
        self.assertIn("noindex", r.headers["x-robots-tag"])
        self.assertIn("script-src 'self'", r.headers["content-security-policy"])
        self.assertEqual(r.text.count(token), 1)                        # only in the hidden field of the POST form
        self.assertIn('<input type="hidden" name="t" value="%s">' % token, r.text)
        self.assertIn('method="post" action="login"', r.text)
        self.assertIn(">Войти</button>", r.text)
        self.assertIn('src="linkin.js?v=', r.text)
        self.assertNotIn("<script>", r.text)                            # CSP: no inline script
        post = self.call("POST", "/login", {"t": token}, tunnel=False)
        self.assertEqual((post.status, post.json()), (200, {"ok": True}), post)
        tok = self.cookie_of(post)
        self.assertTrue(tok)
        self.assertEqual(self.ok("GET", "/api/session", tunnel=False, cookie=tok)["via"], "link")
        r = self.call("GET", "/login?t=" + token, tunnel=False)         # spent: the panel explains
        self.assertEqual((r.status, r.headers["location"], r.cookies), (303, "/?link=expired", []))
        again = self.call("POST", "/login", {"t": token}, tunnel=False)
        self.assertEqual((again.status, again.json(), again.cookies), (410, {"ok": False, "link": "expired"}, []))
        self.assertIn("вход по одноразовой ссылке", self.read("/var/log/kaskad.log"))
        self.assertNotIn(token, self.read("/var/log/kaskad.log"))

    def test_the_page_speaks_the_language_of_the_server(self):
        import re
        from kaskad.panel import lang as weblang
        token = auth.issue_link("cli")
        with mock.patch.object(weblang, "server_lang", return_value="en"):
            r = self.call("GET", "/login?t=" + token, tunnel=False)
        self.assertEqual(r.status, 200, r)
        self.assertIn('<html lang="en"', r.text)
        self.assertIn("<title>Sign in to the goKaskad K-3 panel</title>", r.text)
        self.assertIn(">Sign in</button>", r.text)
        self.assertIsNone(re.search("[\u0400-\u04FF]", r.text))           # no Russian in English

    def test_preview_robots_get_the_404_and_burn_nothing(self):
        token = auth.issue_link("cli")
        before = self.links_file()
        for ua in (self.SLACK, "TelegramBot (like TwitterBot)", "facebookexternalhit/1.1", "Discordbot/2.0",
                   "WhatsApp/2.23.20.0"):
            r = self.call("GET", "/login?t=" + token, tunnel=False, headers={"User-Agent": ua})
            self.assertEqual((r.status, r.cookies), (404, []), ua)
            self.assertNotIn(token.encode(), r.body)
            r = self.call("POST", "/login", {"t": token}, tunnel=False, headers={"User-Agent": ua})
            self.assertEqual((r.status, r.cookies), (404, []), ua)
        self.assertEqual(self.links_file(), before)
        self.assertEqual(self.link_login("/login?t=" + token).status, 200)       # the owner still gets in

    def test_the_post_keeps_the_csrf_rules(self):
        token = auth.issue_link("cli")
        before = self.links_file()
        # no X-Kaskad-Admin (a plain form post of another page) — the server's 403
        self.assertEqual(self.call("POST", "/login", {"t": token}, tunnel=False, csrf=False).status, 403)
        # another site
        for h in ({"Origin": "https://evil.example"}, {"Sec-Fetch-Site": "cross-site"}):
            self.assertEqual(self.call("POST", "/login", {"t": token}, tunnel=False, headers=h).status, 403, h)
        # a form body, a same-site (not same-origin) page, no token of the right form — the 404, nothing spent
        form = self.call("POST", "/login", None, tunnel=False, raw_body=("t=" + token).encode(),
                         headers={"Content-Type": "application/x-www-form-urlencoded"})
        self.assertEqual(form.status, 404)
        self.assertEqual(self.call("POST", "/login", {"t": token}, tunnel=False,
                                   headers={"Sec-Fetch-Site": "same-site"}).status, 404)
        self.assertEqual(self.call("POST", "/login", {"t": "x"}, tunnel=False).status, 404)
        self.assertEqual(self.links_file(), before)
        ok = self.call("POST", "/login", {"t": token}, tunnel=False,
                       headers={"Sec-Fetch-Site": "same-origin", "Origin": "http://127.0.0.1:%d" % self.port})
        self.assertEqual(ok.status, 200, ok)

    def test_link_from_the_panel_and_tries_of_bad_links(self):
        doc = self.ok("POST", "/api/panel/link", {})
        self.assertTrue(doc["url"].startswith("http://127.0.0.1:%d/login?t=" % self.port))
        r = self.link_login(doc["url"].split(str(self.port), 1)[1])
        self.assertEqual((r.status, r.json()), (200, {"ok": True}))
        for _ in range(auth.LINK_ATTEMPTS):
            self.assertEqual(self.call("GET", "/login?t=" + "x" * 43, tunnel=False).headers["location"],
                             "/?link=expired")
        self.assertEqual(self.call("GET", "/login?t=" + auth.issue_link(), tunnel=False).headers["location"],
                         "/?link=limit")
        self.assertEqual(self.call("POST", "/login", {"t": auth.issue_link()}, tunnel=False).json(),
                         {"ok": False, "link": "limit"})
        self.assertEqual(self.call("GET", "/login", tunnel=False).headers["location"], "/")

    def test_the_button_without_the_script_gets_a_plain_page(self):
        """REV-26 S1-d: with JavaScript off the form posts natively (no X-Kaskad-Admin) — the server's CSRF refusal
        was a raw 403 JSON. Now a plain HTML page in the server's language; the link is not spent."""
        token = auth.issue_link("cli")
        before = self.links_file()
        r = self.call("POST", "/login", None, tunnel=False, csrf=False, raw_body=("t=" + token).encode(),
                      headers={"Content-Type": "application/x-www-form-urlencoded"})
        self.assertEqual(r.status, 403)
        self.assertTrue(r.headers["content-type"].startswith("text/html"), r.headers)
        page = r.body.decode("utf-8")
        self.assertIn("<!doctype html>", page)
        self.assertIn(tr("panel.linkpage.nojsAgain"), page)
        self.assertNotIn(token, page)
        self.assertNotIn("<script", page)
        self.assertEqual(self.links_file(), before)
        self.assertEqual(self.call("POST", "/login", {"t": token}, tunnel=False, csrf=False).status, 403)  # JSON: as before
        self.assertEqual(self.link_login("/login?t=" + token).status, 200)          # the link still works

    def test_reloads_of_a_live_link_never_wear_the_limit(self):
        """REV-26 S1-a: the GET of a live link took a try of auth.LINKS that was never given back — 5 reloads and the
        POST used 6 of 10, a few more and the owner read «expired links opened too many times» about a live one."""
        token = auth.issue_link("cli")
        for _ in range(auth.LINK_ATTEMPTS + 2):
            self.assertEqual(self.call("GET", "/login?t=" + token, tunnel=False).status, 200)
        r = self.call("POST", "/login", {"t": token}, tunnel=False)
        self.assertEqual((r.status, r.json()), (200, {"ok": True}))
        for _ in range(auth.LINK_ATTEMPTS):                                  # dead links still count on the GET
            self.call("GET", "/login?t=" + "x" * 43, tunnel=False)
        self.assertEqual(self.call("GET", "/login?t=" + auth.issue_link(), tunnel=False).headers["location"],
                         "/?link=limit")

    def test_wrong_links_by_post_are_counted_too(self):
        for _ in range(auth.LINK_ATTEMPTS):
            r = self.call("POST", "/login", {"t": "z" * 43}, tunnel=False)
            self.assertEqual((r.status, r.json()), (410, {"ok": False, "link": "expired"}))
        r = self.call("POST", "/login", {"t": auth.issue_link()}, tunnel=False)
        self.assertEqual((r.status, r.json()), (429, {"ok": False, "link": "limit"}))

    def test_wrong_passwords_never_close_the_link_of_the_menu(self):
        """T-G1b N5: over the SSH tunnel everybody is 127.0.0.1 — five typos of the password closed the login for 15
        minutes, and the fresh link the menu (root) gave was refused too («?link=limit»). The links have a count of
        their own now; the password stays closed after five wrong ones."""
        auth.set_password("правильный-пароль", "admin")
        for _ in range(auth.ATTEMPTS):
            self.err(401, "POST", "/api/login", {"password": "неправильный-пароль"}, tunnel=False)
        self.assertEqual(self.call("POST", "/api/login", {"password": "правильный-пароль"}, tunnel=False).status, 429)
        r = self.link_login("/login?t=" + auth.login_link(by="cli")["token"])
        self.assertEqual(r.status, 200, r)
        self.assertEqual(self.ok("GET", "/api/session", tunnel=False, cookie=self.cookie_of(r))["via"], "link")
        self.assertEqual(self.call("POST", "/api/login", {"password": "правильный-пароль"}, tunnel=False).status, 429)
        # and the other way round: spent links do not close the password
        auth.LIMIT.clear(auth.bucket("127.0.0.1"))
        for _ in range(auth.LINK_ATTEMPTS):
            self.call("GET", "/login?t=" + "y" * 43, tunnel=False)
        self.assertEqual(self.call("GET", "/login?t=" + auth.issue_link(), tunnel=False).headers["location"],
                         "/?link=limit")
        self.login("правильный-пароль")

    def test_an_empty_current_password_is_asked_for_and_not_counted(self):
        auth.set_password("правильный-пароль", "admin")
        tok = self.login("правильный-пароль")
        for _ in range(auth.ATTEMPTS + 2):
            doc = self.err(400, "PUT", "/api/panel/password", {"current": "", "password": "новый-пароль-123"},
                           tunnel=False, cookie=tok)
            self.assertEqual(doc["error"], "Введите текущий пароль.")
        doc = self.err(403, "PUT", "/api/panel/password", {"current": "не-тот-пароль", "password": "новый-пароль-123"},
                       tunnel=False, cookie=tok)
        # the first try that counts: the empty ones before it did not take any
        self.assertEqual((doc["error"], doc["data"]["left"]), ("Текущий пароль не подошёл.", auth.ATTEMPTS - 1))
