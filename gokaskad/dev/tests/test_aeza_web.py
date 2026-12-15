"""Anonymous browser only, with synthetic HTML served over a test-only loopback transport."""
import contextlib
import http.server
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest import mock

from kaskad.exit_providers import aeza_web as web, browser as b


class LandingUnitTest(unittest.TestCase):
    def test_returns_only_sanitized_status_and_never_accepts_caller_urls(self):
        with mock.patch.object(b, "_command", return_value=["python", "-I", "-"]), \
                mock.patch.object(b, "_stream") as stream:
            for raw, expected in ((b'"reachable"', "reachable"), (b'"busy"', "busy"),
                                  (b'{"ok":true,"cookie":"PRIVATE"}', "unavailable"),
                                  (b'"authenticated"', "unavailable"), (b"PRIVATE", "unavailable")):
                stream.return_value = raw
                self.assertEqual(web.check(), {"ok": expected == "reachable", "code": expected})
                self.assertEqual(stream.call_args.args[0], ["python", "-I", "-", "aeza-check"])
            stream.side_effect = b._Stop("PRIVATE")
            self.assertEqual(web.check(), {"ok": False, "code": "unavailable"})

    def test_public_probe_uses_the_same_gate_without_a_chromium_process(self):
        with tempfile.TemporaryDirectory() as home, mock.patch.object(web.pwd, "getpwuid") as user, \
                mock.patch.object(os, "geteuid", return_value=os.getuid() or 1000), \
                mock.patch.object(b, "_slot", return_value=contextlib.nullcontext()), \
                mock.patch.object(b, "_chrome", side_effect=AssertionError), \
                mock.patch.object(b, "_room_for_chrome", return_value=False), \
                mock.patch.object(b._Gate, "fetch") as fetch:
            user.return_value.pw_dir = home
            (Path(home) / ".k3-partners").mkdir(mode=0o700)
            for body, expected in (("<title>Personal Account // aéza</title><div id='root'></div>", "reachable"),
                                   ("<title>Personal Account // aeza</title>", "layout_changed"),
                                   ("<form action='/login'></form>", "login_required"),
                                   ("<div class='g-recaptcha'></div>", "captcha_required")):
                fetch.reset_mock()
                fetch.return_value = (200, {}, body.encode())
                self.assertEqual(web._work(), expected)
                fetch.assert_called_once_with({"method": "GET", "url": "https://my.aeza.net/"}, "Document", 8)
                self.assertEqual(list((Path(home) / ".k3-partners").iterdir()), [])

    def test_gate_is_stricter_than_normal_browser_no_new_permission(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(b, "_connect") as connect:
            gate = web._Landing(Path(tmp))
            self.assertFalse(gate.persist)
            for kind, verb, url in (("Document", "POST", "https://my.aeza.net/"),
                                    ("Document", "GET", "https://my.aeza.net/login"),
                                    ("Document", "GET", "https://my.aeza.net/?support"),
                                    ("Document", "GET", "https://my.aeza.net/api/v2/accounts/me"),
                                    ("Document", "GET", "https://my.adminvps.ru/"),
                                    ("Script", "GET", "https://my.aeza.net/")):
                with self.assertRaisesRegex(b._Stop, "blocked"):
                    gate.fetch(dict(url=url, method=verb), kind, 1)
            with self.assertRaisesRegex(b._Stop, "blocked"):
                gate.fetch(dict(url="https://my.aeza.net/", method="GET", hasPostData=True), "Document", 1)
            self.assertFalse(b._allowed("session_check", "GET", "https://my.aeza.net/login", "Document", "aeza"))
            connect.assert_not_called()

    def test_root_low_memory_and_wrong_arguments_do_not_start_chromium(self):
        child = subprocess.run([sys.executable, "-I", "-", "aeza-check", "https://example.invalid"],
                               input=web._source(), capture_output=True, check=True, timeout=5)
        self.assertEqual(json.loads(child.stdout), "blocked")
        with mock.patch.object(b, "_chrome") as chrome, mock.patch.object(b, "_connect") as connect:
            with mock.patch.object(os, "geteuid", return_value=0):
                self.assertEqual(web._work(), "unavailable")
            with mock.patch.object(b, "_room_for_chrome", return_value=False):
                self.assertEqual(web._work(visual=True), "unavailable")
            chrome.assert_not_called()
            connect.assert_not_called()


class _Page(http.server.BaseHTTPRequestHandler):
    def log_message(self, *_args):
        pass

    def do_GET(self):
        self.server.calls.append((self.command, self.path, self.headers.get("Cookie")))
        status, content = self.server.example
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Set-Cookie", "session=PRIVATE; Secure; HttpOnly")
        if status == 302:
            self.send_header("Location", "/login")
        self.end_headers()
        self.wfile.write(content.encode())

    do_POST = do_GET


_BOOTSTRAP = """
import http.client, pwd, sys, types
source = sys.stdin.read()
before, sep, after = source.rpartition('if __name__ == "__main__":')
exec(before)
home, port = sys.argv[1], int(sys.argv[2])
sys.argv = [sys.argv[0]] + sys.argv[3:]
pwd.getpwuid = lambda uid: types.SimpleNamespace(pw_dir=home)
b._connect = lambda timeout, provider: http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)
exec(sep + after)
"""


@unittest.skipUnless(os.geteuid() != 0 and b._binary(), "requires unprivileged local Chromium")
class LandingChromeTest(unittest.TestCase):
    def setUp(self):
        stack = contextlib.ExitStack()
        self.addCleanup(stack.close)
        self.home = stack.enter_context(tempfile.TemporaryDirectory())
        self.server = stack.enter_context(http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Page))
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        stack.callback(self.server.shutdown)
        command = [sys.executable, "-I", "-c", _BOOTSTRAP, self.home, str(self.server.server_address[1])]
        stack.enter_context(mock.patch.object(b, "_command", return_value=command))

    def case(self, expected, html, status=200):
        self.server.example = status, html
        self.server.calls = []
        reply = web.check(visual=True)
        self.assertEqual(reply, {"ok": expected == "reachable", "code": expected})
        self.assertNotIn("PRIVATE", json.dumps(reply))
        self.assertEqual(self.server.calls, [("GET", "/", None)])
        self.assertEqual(list((Path(self.home) / ".k3-partners").iterdir()), [])

    def test_public_shell_not_authentication_and_page_cannot_send_forms(self):
        self.case("reachable", """<title>Personal Account // aéza</title><div id="root"></div>
                  <script src="/scripts/app.js"></script><form action="/" method="post"></form>
                  <script>document.forms[0].submit();fetch('/wallet')</script>""")
        self.case("layout_changed", '<a href="/logout">PRIVATE</a><div id="root"></div>')

    def test_login_captcha_and_redirect(self):
        self.case("login_required", '<form><input type="password"></form>')
        self.case("captcha_required", '<form id="challenge-form">PRIVATE</form>')
        self.case("blocked", "PRIVATE", 302)
