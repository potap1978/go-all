"""Offline partner browser lifecycle, including the worker-to-panel JSON protocol."""
import contextlib
import io
import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock

from kaskad.exit_providers import browser, control, interactive as web, sessions, workspace as ws


class _Pipe:
    session = None
    size = web._VIEW
    deadline = float("inf")
    state = "waiting"
    offline = False

    def __init__(self):
        self.contexts, self.urls, self.restored = {}, {}, []
        self.counter = 0

    def call(self, method, **kw):
        self.counter += 1
        if method == "Target.getTargets":
            return {"targetInfos": []}
        if method == "Target.createBrowserContext":
            return {"browserContextId": str(self.counter)}
        if method == "Target.createTarget":
            target = str(self.counter)
            self.contexts[target] = kw.get("browserContextId", "aeza")
            return {"targetId": target}
        if method == "Target.attachToTarget":
            return {"sessionId": kw["targetId"]}
        if method == "Page.navigate":
            self.urls[self.session] = kw["url"]
        if method == "Page.getFrameTree":
            frame = {"url": self.urls[self.session]}
            if self.offline:
                frame["unreachableUrl"] = frame["url"]
            return {"frameTree": {"frame": frame}}
        if method == "Page.getNavigationHistory":
            return {"currentIndex": 0, "entries": [{"id": 1, "url": self.urls[self.session]}]}
        if method == "Network.setCookies":
            self.restored.extend(c["url"] for c in kw["cookies"])
        if method == "Network.getCookies":
            return {"cookies": [dict(domain=kw["urls"][0].split("/")[2], path="/", httpOnly=True,
                                     secure=True, session=True, name="fixture", value="offline")]}
        return {}

    def inspect(self, expr):
        if expr == web._AEZA_STATE:
            return self.state
        if expr == ws._SIGNED:
            return self.state == "signed"
        if "input[type=password]" in expr:
            return self.state == "page"
        return ""

    def frame(self):
        return "/9j/"


def _login(site):
    return "https://" + browser._HOSTS[site] + ("/auth/login" if site == "aeza" else "/login")


def _status(site, account="work"):
    rows = web.web_sessions() if site == "aeza" else sessions.list_status()
    return next((r["status"] for r in rows if (r["provider"], r["account_id"]) == (site, account)), None)


class RecoveryTest(unittest.TestCase):
    def setUp(self):
        self.stack = contextlib.ExitStack()
        self.addCleanup(self.stack.close)
        self.home = self.stack.enter_context(tempfile.TemporaryDirectory())
        self.stack.enter_context(mock.patch.object(control, "_path", return_value=self.home + "/db"))
        self.stack.enter_context(mock.patch.object(ws, "_headroom", return_value=None))
        self.stack.enter_context(mock.patch("socket.socket.connect", side_effect=AssertionError("offline only")))

    def open(self, site, fresh=False):
        stack = self.stack.enter_context(contextlib.ExitStack())
        self.pipe = _Pipe()
        self.tabs = ws._Tabs(self.pipe, site, "work", stack, self.home, web._AEZA_STATE)
        self.tabs.add(site, fresh=fresh)
        ch = self.channel = object.__new__(web._Channel)
        ch.provider, ch.account, ch.signed = site, "work", set()
        ch.mode, ch.seq, ch.tab, ch.handle = "login" if fresh else "browse", 0, None, "fixture"
        return stack

    def screen(self, state, url):
        self.pipe.urls[self.pipe.session], self.pipe.state = url, state
        self.tabs.check()
        payload = {}
        self.tabs.reply(payload.update)
        r, w = os.pipe()
        with os.fdopen(r, "rb") as reader, os.fdopen(w, "wb", buffering=0) as writer:
            writer.write((json.dumps(payload) + "\n").encode())
            self.channel.proc = SimpleNamespace(stdin=io.BytesIO(), stdout=reader)
            return self.channel.screen([])

    def seed(self, site):
        with self.open(site, fresh=True):
            self.assertEqual(self.screen("signed", ws.ROUTES[site]["cabinet"])["signed"], [site])
            self.assertEqual(_status(site), "active")

    def test_expired_first_frame_and_relogin_for_each_provider(self):
        sessions.record(dict(action="session_check", provider="aeza", account_id="work", state="done",
                             code="ok", result={"ok": True, "authenticated": True}))
        for site in browser._HOSTS:
            with self.subTest(site=site):
                self.seed(site)
                web._signed(site, "other")
                with self.open(site):
                    if site != "aeza":
                        self.assertEqual(self.pipe.restored, ["https://" + browser._HOSTS[site] + "/"])
                    result = self.screen("page", _login(site))
                    self.assertEqual(result["signed"], [])
                    self.assertEqual(result.get("expired"), [site])
                    self.assertEqual(_status(site), "expired")
                    self.assertEqual(_status(site, "other"), "active")
                    if site != "aeza":
                        self.assertFalse(self.tabs.gates[site].verified("work"))
                    self.assertNotIn("expired", self.screen("page", _login(site)))
                    self.assertEqual(self.screen("signed", ws.ROUTES[site]["cabinet"])["signed"], [site])
                    self.assertEqual(_status(site), "active")
                    self.assertEqual(self.screen("page", _login(site))["expired"], [site])
        api = next(r for r in sessions.list_status() if r["provider"] == "aeza")
        self.assertEqual(api["status"], "active")

    def test_fresh_login_and_unconfirmed_frames_preserve_verified_sessions(self):
        for site in browser._HOSTS:
            self.seed(site)
            for fresh in (True, False):
                with self.subTest(site=site, fresh=fresh), self.open(site, fresh=fresh):
                    if fresh:
                        self.assertFalse(self.pipe.restored)
                        self.assertNotIn("expired", self.screen("page", _login(site)))
                    else:
                        self.pipe.offline = True
                        self.assertEqual(self.screen("page", _login(site))["notice"], "offline")
                        self.pipe.offline = False
                        self.assertNotIn("expired", self.screen("waiting", _login(site)))
                        self.assertNotIn("expired", self.screen("page", "https://example.org/login"))
                        path = "/auth/register" if site == "aeza" else "/register.php"
                        self.assertNotIn("expired", self.screen("page", "https://" + browser._HOSTS[site] + path))
                    self.assertEqual(_status(site), "active")
                    if site != "aeza":
                        self.assertTrue(self.tabs.gates[site].verified("work"))

    def test_first_login_without_a_saved_account_does_not_create_expired_rows(self):
        web._signed("adminvps", "other")  # DB exists, web_login does not.
        for site in browser._HOSTS:
            with self.subTest(site=site), self.open(site):
                self.assertNotIn("expired", self.screen("page", _login(site)))
                self.assertIsNone(_status(site))

    @unittest.skipUnless(os.geteuid(), "the workspace worker requires a non-root UID")
    def test_aeza_worker_recognises_the_chromium_directory_on_restart(self):
        def chrome(directory, *args, **kwargs):
            (Path(directory) / "chrome" / "Default").mkdir(parents=True, exist_ok=True)
            return contextlib.nullcontext(())

        with mock.patch.object(ws.pwd, "getpwuid", return_value=SimpleNamespace(pw_dir=self.home)), \
                mock.patch.object(ws, "_web_transport", side_effect=lambda: contextlib.nullcontext(12345)), \
                mock.patch.object(browser, "_chrome", side_effect=chrome), \
                mock.patch.object(ws._Tabs, "add", side_effect=StopIteration) as add:
            for mode, fresh in (("browse", True), ("browse", False), ("wizard", False), ("login", True)):
                with self.assertRaises(StopIteration):
                    ws.run(lambda *args: _Pipe(), web._valid, None, web._AEZA_STATE, web._VIEW, web._MOBILE,
                           "aeza", "work", "desktop", mode, "cabinet")
                add.assert_called_with("aeza", "cabinet", fresh=fresh)

    def test_address_uses_destination_context_and_profile(self):
        with self.open("adminvps"):
            primary = self.pipe.session
            web._signed("aeza", "default")
            web._signed("aeza", "work")
            self.tabs.action("go", "https://my.aeza.net/services")
            self.assertEqual(self.pipe.contexts[self.pipe.session], "aeza")
            self.assertEqual(self.screen("page", _login("aeza"))["expired"], ["aeza"])
            self.assertEqual(_status("aeza", "default"), "expired")
            self.assertEqual(_status("aeza", "work"), "active")
            self.tabs.action("home")
            self.assertEqual(self.pipe.urls[self.pipe.session], ws.ROUTES["aeza"]["cabinet"])
            self.tabs.action("go", "https://my.aeza.net/tickets")
            self.assertEqual(len(self.tabs.tabs), 2)
            self.tabs.action("go", "https://example.org/")
            self.assertNotIn(self.pipe.contexts[self.pipe.session], ("aeza", self.pipe.contexts[primary]))
            self.tabs.action("go", ws.ROUTES["adminvps"]["cabinet"])
            self.assertEqual(self.pipe.contexts[self.pipe.session], self.pipe.contexts[primary])
            self.assertEqual(self.screen("signed", ws.ROUTES["adminvps"]["cabinet"])["signed"], ["adminvps"])
            self.assertEqual(_status("adminvps"), "active")
            self.assertIsNone(_status("adminvps", "default"))
            self.tabs.action("link", ws.ROUTES["adminvps"]["cabinet"])
            self.assertEqual(len(self.tabs.tabs), 5)
            self.assertEqual(self.pipe.contexts[self.pipe.session], self.pipe.contexts[primary])

    def test_cross_site_address_does_not_fall_back_to_the_old_profile_when_full(self):
        with self.open("adminvps"):
            self.tabs.action("go", ws.ROUTES["adminvps"]["tickets"])
            self.assertEqual(len(self.tabs.tabs), 1)
            original = dict(self.pipe.urls)
            with mock.patch.object(ws, "LIMIT", 1):
                self.tabs.action("go", ws.ROUTES["cloudvps"]["cabinet"])
                self.assertEqual(self.tabs.notice, "limit")
            with mock.patch.object(ws, "_headroom", return_value=0):
                self.tabs.action("go", ws.ROUTES["cloudvps"]["cabinet"])
                self.assertEqual(self.tabs.notice, "memory")
            self.assertEqual(self.pipe.urls, original)

    def test_expiry_protocol_rejects_invalid_or_conflicting_providers(self):
        tab = dict(id=1, site="aeza", section="login", host=browser._HOSTS["aeza"])
        for value in ("aeza", ["iwtsy"], ["web"], ["aeza"], [None], [["adminvps"]]):
            self.assertIsNone(ws.public(dict(active=1, tabs=[tab], signed=["aeza"], expired=value)))
