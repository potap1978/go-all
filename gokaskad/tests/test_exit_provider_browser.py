"""No public network, real partner profile, payment or real credentials in these tests."""

import contextlib
import copy
import http.client
import http.server
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import sys
import time
import threading
import unittest
from types import SimpleNamespace
from unittest import mock

from kaskad.exit_providers import browser as b


class BrowserPolicyTest(unittest.TestCase):
    def test_queue_rejects_untyped_and_mutating_requests_before_start(self):
        with mock.patch.object(b, "_command", side_effect=AssertionError("unexpected launch")):
            for action in ("login", "send-session", "import-session", "probe", "submit", "reboot", "order", "pay", "delete", "navigate", "evaluate",
                           "session_check?x", "https://my.adminvps.ru", {"url": "http://example.invalid"}, []):
                self.assertEqual(b.run("adminvps", "default", action)["code"], "blocked")
            for account in (".", "../x", "", "x/y", "x@example.test", "A" * 65, 0, None):
                self.assertEqual(b.run("adminvps", account, "balance")["code"], "blocked")
            self.assertEqual(b.run("unknown", "default", "services")["code"], "unsupported")

    def test_worker_output_is_reconstructed(self):
        raw = dict(ok=True, code="ok", authenticated=True, balance="12.34", currency="RUB",
                   cookie="PRIVATE", url="PRIVATE", token="PRIVATE", services_count=4)
        with mock.patch.object(b, "_command", return_value=["python3", "-I", "-"]), \
                mock.patch.object(subprocess, "run", return_value=SimpleNamespace(
                    stdout=json.dumps(raw).encode(), returncode=0)) as worker:
            self.assertEqual(b.run("adminvps", "default", "balance"), {
                "ok": True, "available": True, "code": "ok", "authenticated": True,
                "balance": "12.34", "currency": "RUB"})
            self.assertEqual(worker.call_args.kwargs["env"], {"LANG": "C.UTF-8", "PATH": "/usr/bin:/bin"})
        self.assertEqual(b._public(dict(raw, balance="PRIVATE"), "balance")["code"], "layout_changed")
        self.assertEqual(b._public(dict(raw, services_count=True), "services")["code"], "layout_changed")
        self.assertEqual(b._public(dict(raw, invoices_count=1, unpaid_count=2), "invoices")["code"], "layout_changed")
        self.assertEqual(b._public({"ok": False, "code": "PRIVATE"}, "services"), b._error("unavailable"))

    def test_low_memory_keeps_chrome_stopped_but_read_checks_possible(self):
        with mock.patch.object(b.sys, "platform", "linux"), mock.patch.object(b, "_binary", return_value="/bin/test"):
            for readings in (["MemAvailable: 230000 kB"], ["MemAvailable: 4000000 kB", "0::/system.slice/app",
                                                         str(384 * 2**20), str(232 * 2**20)]):
                with mock.patch.object(Path, "read_text", side_effect=readings), mock.patch.object(b, "_command"):
                    status = b.status()
                    self.assertTrue(status["low_memory"])
                    self.assertFalse(status["capabilities"]["cloudvps"]["visual"])
                    self.assertIn("session_check", status["capabilities"]["cloudvps"]["actions"])
            with mock.patch.object(Path, "read_text", return_value="MemAvailable: 190000 kB"), \
                    mock.patch.object(subprocess, "Popen", side_effect=AssertionError), self.assertRaises(b._Stop):
                with b._chrome("/not-used", False):
                    self.fail("chrome must stay stopped")

    def test_root_needs_dedicated_uid_and_fails_closed(self):
        with mock.patch.object(b, "_binary", return_value="/usr/bin/chromium"), \
                mock.patch.object(os, "geteuid", return_value=0), \
                mock.patch.object(b.pwd, "getpwnam", side_effect=KeyError):
            self.assertFalse(b.status()["available"])
            self.assertFalse(b.run("adminvps", "default", "session_check")["available"])
            self.assertFalse(b._work("adminvps", "default", "session_check")["ok"])
        user = SimpleNamespace(pw_uid=3501, pw_gid=3502, pw_dir=b._HOME)
        with mock.patch.object(b, "_binary", return_value="/usr/bin/chromium"), \
                mock.patch.object(os, "geteuid", return_value=0), \
                mock.patch.object(b.pwd, "getpwnam", return_value=user), \
                mock.patch.object(b, "_private", return_value=True), mock.patch.object(os, "access", return_value=True):
            cmd = b._command()
            self.assertEqual(cmd[:3], ["/usr/bin/setpriv", "--reuid=3501", "--regid=3502"])
            self.assertIn("--clear-groups", cmd)
            self.assertIn("--no-new-privs", cmd)
            self.assertEqual(b.status()["write_actions"], [])

    def test_no_private_or_mixed_dns(self):
        with mock.patch.object(b.socket, "create_connection", side_effect=AssertionError("unexpected connection")):
            for address in ("127.0.0.1", "169.254.169.254", "10.1.2.3", "100.64.0.1", "224.1.2.3", "0.0.0.0"):
                peers = [(0, 0, 0, "", (ip, 443)) for ip in ("8.8.8.8", address)]
                with mock.patch.object(b.socket, "getaddrinfo", return_value=peers), self.assertRaises(b._Stop):
                    b._connect(1)

    def test_allowlist_cannot_be_extended_by_model(self):
        for action in b._READ:
            self.assertTrue(b._allowed(action, "GET", b._ORIGIN + b._READ[action], "Document"))
            for url in ("http://127.0.0.1/", "https://[::1]/", "file:///etc/passwd", "javascript:0",
                        b._ORIGIN + ".invalid/login", b._ORIGIN + "@example.invalid/login", b._ORIGIN + "/logout",
                        b._ORIGIN + "/clientarea.php?action=addfunds", b._ORIGIN + "/login?next=/",
                        b._ORIGIN + "/clientarea.php?action=invoices&pay=1"):
                self.assertFalse(b._allowed(action, "GET", url, "Document"))
            self.assertFalse(b._allowed(action, "POST", b._ORIGIN + "/login", "Document"))
            self.assertFalse(b._allowed(action, "GET", b._ORIGIN + "/login", "XHR"))
        self.assertTrue(b._allowed("login", "POST", b._ORIGIN + "/dologin.php", "Document"))
        with tempfile.TemporaryDirectory() as directory, mock.patch.object(b, "_connect") as network:
            gate = b._Gate(Path(directory), "login")
            with self.assertRaises(b._Stop):
                gate.fetch({"url": b._ORIGIN + "/login", "method": "POST",
                            "postData": "token=fake&action=pay"}, "Document", 2)
            network.assert_not_called()

    def test_lock_is_per_identity_and_unsafe_permissions_rejected(self):
        with tempfile.TemporaryDirectory() as directory, b._locked(directory, "adminvps", "a") as a:
            self.assertEqual(a.stat().st_mode & 0o777, 0o700)
            with self.assertRaisesRegex(b._Stop, "busy"), b._locked(directory, "adminvps", "a"):
                pass
            with b._locked(directory, "adminvps", "b") as other, b._locked(directory, "other", "a") as provider:
                self.assertNotEqual(a, other)
                self.assertNotEqual(a, provider)
            (a / "session").symlink_to(a / "missing")
            with self.assertRaisesRegex(b._Stop, "blocked"):
                b._Gate(a, "session_check")
            a.chmod(0o755)
            with self.assertRaisesRegex(b._Stop, "blocked"), b._locked(directory, "adminvps", "a"):
                pass


class _Fixture(http.server.BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def _html(self, html):
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()
        if getattr(self.server, "implicit_body", False):
            html = html.replace("<tbody>", "").replace("</tbody>", "")
        self.wfile.write(html.encode())

    def _redirect(self, target, cookie=False):
        self.send_response(302)
        self.send_header("Location", target)
        if cookie:
            self.send_header("Set-Cookie", "test=mock-session; HttpOnly; Secure; Path=/")
        self.end_headers()

    def do_GET(self):
        self.server.calls.append(("GET", self.path))
        if self.server.redirect:
            self._redirect(self.server.redirect)
        elif self.path == "/login":
            self._html("""<form method="POST" action="/dologin.php">
                <input type="password" name="password" value="fake">
                <input name="code" value="fake"><button type="submit" autofocus>OK</button></form>""")
        elif self.headers.get("Cookie") != "test=mock-session":
            self._redirect("/login")
        else:
            self._html("""<a href="/logout">Exit</a><p>PRIVATE</p>
                <script>document.querySelector('a').remove();fetch('/mutate')</script>
                <img src="http://127.0.0.1/forbidden"><img src="/addfunds">
                <span id="creditBalance">Баланс 1 235,4 ₽</span>
                <table id="tableServicesList"><tbody><tr><td>PRIVATE</td><td>active</td></tr></tbody></table>
                <table id="tableInvoicesList"><tbody>
                <tr><td>PRIVATE</td><td class="status">Не оплачен</td></tr>
                <tr><td>PRIVATE</td><td class="status">Paid</td></tr></tbody></table>""")

    def do_POST(self):
        self.server.calls.append(("POST", self.path))
        data = self.rfile.read(int(self.headers["Content-Length"]))
        if self.path == "/dologin.php" and data == b"password=fake&code=fake":
            self._redirect("/clientarea.php", cookie=True)
        else:
            self.send_error(403)


@unittest.skipUnless(os.geteuid() != 0 and b._binary(), "requires desktop Chromium under an unprivileged UID")
class LiveBrowserTest(unittest.TestCase):
    def setUp(self):
        self.stack = contextlib.ExitStack()
        self.addCleanup(self.stack.close)
        self.directory = self.stack.enter_context(tempfile.TemporaryDirectory())
        self.server = self.stack.enter_context(http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Fixture))
        self.server.calls, self.server.redirect = [], None
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.stack.callback(self.server.shutdown)
        self.stack.enter_context(mock.patch.object(b.pwd, "getpwuid", return_value=SimpleNamespace(pw_dir=self.directory)))
        self.stack.enter_context(mock.patch.object(b, "_connect", side_effect=lambda timeout, provider:
            http.client.HTTPConnection(*self.server.server_address, timeout=timeout)))
        self.stack.enter_context(mock.patch.object(b, "_TIMEOUT", 8))

    def _simulate_manual_login(self):
        # Only this test can drive the focused native button. No production method
        # accepts keyboard commands, captcha answers, passwords or JavaScript.
        chrome, call = b._chrome, b._Pipe.call

        def enter(pipe, method, **params):
            result = call(pipe, method, **params)
            if method == "Runtime.evaluate" and result["result"].get("value", {}).get("error") == "captcha_required":
                # Autofocus may run after Page.loadEventFired when multiple headless browsers start together.
                focus = call(pipe, "Runtime.evaluate", returnByValue=True,
                             expression="document.querySelector('button').focus(); document.activeElement.tagName")
                self.assertEqual(focus["result"]["value"], "BUTTON")
                pipe.post("Input.dispatchKeyEvent", type="keyDown", key="Enter", code="Enter", windowsVirtualKeyCode=13,
                          text="\r")
                pipe.post("Input.dispatchKeyEvent", type="keyUp", key="Enter", code="Enter", windowsVirtualKeyCode=13)
            return result

        with mock.patch.object(b, "_chrome", side_effect=lambda path, visible: chrome(path, False)), \
                mock.patch.object(b._Pipe, "call", enter), mock.patch.object(b, "_LOGIN_TIMEOUT", 8):
            return b._work("adminvps", "a", "login", manual=True)

    def test_native_form_restart_private_data_and_isolation(self):
        self.assertEqual(b._work("adminvps", "a", "session_check", visual=True)["code"], "captcha_required")
        self.assertTrue(self._simulate_manual_login()["ok"])
        self.assertEqual(b._profiles_worker(), [{"provider": "adminvps", "account_id": "a"}])
        files = list(Path(self.directory).rglob("session"))
        self.assertEqual(len(files), 1)
        self.assertEqual(files[0].stat().st_mode & 0o777, 0o600)
        self.assertEqual({p.name for p in files[0].parent.iterdir()}, {"session", "verified"})
        for action, values in (("balance", {"balance": "1235.40", "currency": "RUB"}),
                               ("services", {"services_count": 1}),
                               ("invoices", {"invoices_count": 2, "unpaid_count": 1})):
            # Each invocation re-opens the on-disk session in a separate job.
            self.assertEqual(b._work("adminvps", "a", action), dict(
                ok=True, code="ok", available=True, authenticated=True, **values))
        self.assertEqual(b._work("adminvps", "b", "balance")["code"], "login_required")
        self.assertEqual([c for c in self.server.calls if c[0] != "GET"], [("POST", "/dologin.php")])
        self.assertFalse(any(p in ("/mutate", "/addfunds") for _, p in self.server.calls))

    def test_transfer_native_cookie_to_fresh_worker_profile(self):
        self.assertTrue(self._simulate_manual_login()["ok"])
        with tempfile.TemporaryDirectory() as remote:
            user = SimpleNamespace(pw_uid=os.geteuid(), pw_name=b._USER, pw_dir=remote)
            fresh = SimpleNamespace(pw_dir=remote)
            with mock.patch.object(b.pwd, "getpwuid", return_value=fresh):
                self.assertEqual(b._work("adminvps", "a", "session_check", visual=True)["code"], "captcha_required")

            def receive(cmd, **kwargs):
                stream = SimpleNamespace(isatty=lambda: False, buffer=io.BytesIO(kwargs["input"]))
                with mock.patch.object(b, "_HOME", remote), mock.patch.object(sys, "stdin", stream), \
                        mock.patch.object(b.pwd, "getpwuid", return_value=user):
                    result = b._transfer("import-session", "adminvps", "a")
                self.assertEqual(result, {"ok": True, "code": "transferred"})
                return SimpleNamespace(returncode=0)

            with mock.patch.object(sys.stdin, "isatty", return_value=True), \
                    mock.patch.object(sys.stdout, "isatty", return_value=True), \
                    mock.patch.object(subprocess, "run", side_effect=receive) as ssh:
                self.assertTrue(b._transfer("send-session", "adminvps", "a")["ok"])
                self.assertEqual(ssh.call_count, 1)
            with mock.patch.object(b.pwd, "getpwuid", return_value=fresh):
                self.assertEqual(b._work("adminvps", "a", "balance").get("balance"), "1235.40")

    def test_worker_subprocess_restart_and_probe(self):
        self.assertTrue(b.probe()["ok"])
        self.assertEqual(self.server.calls, [])
        self.assertTrue(self._simulate_manual_login()["ok"])
        # Test-only transport and fake profile in a fresh isolated interpreter.
        bootstrap = """
import http.client,sys,types
__name__ = 'test_browser_worker'
exec(sys.stdin.read())
pwd.getpwuid = lambda uid: types.SimpleNamespace(pw_dir=sys.argv[1])
_connect = lambda timeout, provider: http.client.HTTPConnection("127.0.0.1",int(sys.argv[2]),timeout=timeout)
sys.exit(_main(sys.argv[3:]))
"""
        cmd = [sys.executable, "-I", "-c", bootstrap, self.directory, str(self.server.server_address[1])]
        with mock.patch.object(b, "_command", return_value=cmd):
            self.assertEqual(b.run("adminvps", "a", "balance"), {
                "ok": True, "available": True, "code": "ok", "authenticated": True,
                "balance": "1235.40", "currency": "RUB"})
            self.assertEqual(b.run("adminvps", "b", "session_check", visual=True)["code"], "captcha_required")
            self.assertEqual(b.profiles(), [{"provider": "adminvps", "account_id": "a"}])
            events = []
            self.assertTrue(b.run("adminvps", "a", "balance", observe=events.append, visual=True)["ok"])
            self.assertEqual(events[0]["step"], "session")
            self.assertEqual(events[-1]["step"], "result")
            self.assertIn("frame", [e["step"] for e in events])
            self.assertNotIn("PRIVATE", json.dumps(events))
            self.assertNotIn("1235", json.dumps(events))
            events.clear()
            self.assertEqual(b.run("cloudvps", "b", "session_check", observe=events.append, visual=True)["code"],
                             "captcha_required")
            self.assertIn("frame", [e["step"] for e in events])
            self.assertEqual(events[-1]["view"], "captcha")
            self.assertEqual(events[-1]["code"], "captcha_required")

    def test_fast_path_uses_no_browser_and_fallback_reuses_html(self):
        with b._locked(self.directory, "cloudvps", "fast") as path:
            gate = b._Gate(path, "session_check", "cloudvps")
            gate.cookies.set_cookie(b._transfer_cookie(["test", "mock-session", None], "cloudvps"))
            gate._save()
        self.assertEqual(b._profiles_worker(), [])  # Transferred cookie not yet verified.
        with mock.patch.object(b, "_chrome", side_effect=AssertionError("unexpected Chrome")), \
                mock.patch.object(b, "_binary", return_value=None):
            self.assertEqual(b._work("cloudvps", "empty", "session_check")["code"], "login_required")
            self.assertEqual(self.server.calls, [])
            for action in b._READ:
                self.assertTrue(b._work("cloudvps", "fast", action)["ok"])
            self.assertEqual(len(self.server.calls), 4)
            self.assertEqual(b._profiles_worker(), [{"provider": "cloudvps", "account_id": "fast"}])
        self.server.calls.clear()
        self.server.implicit_body = True
        events = []

        def track(step, view, engine, *args, **kwargs):
            events.append((step, engine))

        result = b._work("cloudvps", "fast", "services", observe=track)
        self.assertEqual(result.get("services_count"), 1)
        self.assertEqual(self.server.calls, [("GET", "/clientarea.php?action=products")])
        self.assertIn(("request", "html"), events)
        self.assertIn(("frame", "chromium"), events)

    def test_visual_guest_does_not_save_login_cookies(self):
        with mock.patch.object(b._Gate, "_save", side_effect=AssertionError("guest cookie written")):
            self.assertEqual(b._work("cloudvps", "review_guest", "session_check", visual=True)["code"],
                             "captcha_required")
        self.assertEqual(b._profiles_worker(), [])
        self.assertFalse(list(Path(self.directory).rglob("session")))

    def test_external_redirect_never_reaches_transport(self):
        self.server.redirect = "http://127.0.0.1/forbidden"
        self.assertEqual(b._work("adminvps", "a", "session_check", visual=True)["code"], "blocked")
        self.assertEqual(self.server.calls, [("GET", "/login")])


class SessionTransferTest(unittest.TestCase):
    def test_ssh_stdin_only_scope_and_remote_binding(self):
        with tempfile.TemporaryDirectory() as source, tempfile.TemporaryDirectory() as destination, \
                b._locked(source, "adminvps", "default") as src, b._locked(destination, "adminvps", "default") as dst:
            gate = b._Gate(src, "session_check")
            good = b._transfer_cookie(["mock_session", "TEST-ONLY.12/34+==", None])
            gate.cookies.set_cookie(good)
            for attr, bad in (("domain", "other.invalid"), ("domain_specified", True), ("path", "/other"),
                              ("expires", 1), ("secure", False), ("_rest", {})):
                foreign = copy.deepcopy(good)
                foreign.name, foreign.value = "foreign_" + attr, "MUST-NOT-TRANSFER"
                setattr(foreign, attr, bad)
                gate.cookies.set_cookie(foreign)
            gate.mark_verified("default")
            with mock.patch.object(subprocess, "run", return_value=SimpleNamespace(returncode=0)) as ssh:
                b._send(gate, "default")
            call = ssh.call_args
            self.assertNotIn("TEST-ONLY.12/34+==", str(call.args))
            self.assertIn("-oStrictHostKeyChecking=yes", call.args[0])
            self.assertEqual(call.kwargs["stdout"], subprocess.DEVNULL)
            self.assertEqual(call.kwargs["stderr"], subprocess.DEVNULL)
            payload = call.kwargs["input"]
            self.assertNotIn(b"MUST-NOT-TRANSFER", payload)
            b._receive(b._Gate(dst, "session_check"), payload)
            new = b._Gate(dst, "session_check")
            self.assertEqual([(c.name, c.domain, c.value) for c in new.cookies],
                             [("mock_session", "my.adminvps.ru", "TEST-ONLY.12/34+==")])
            self.assertEqual((dst / "session").stat().st_mode & 0o777, 0o600)
            with b._locked(destination, "adminvps", "another") as different:
                with self.assertRaisesRegex(b._Stop, "blocked"):
                    b._receive(b._Gate(different, "session_check"), payload)
            old = (dst / "session").read_bytes()
            for rows in ([], [["bad", "line\r\nbreak", None]], [["x", "mock", 2]],
                         [["x", "v", None, "other.invalid"]], [["x", "v", None], ["x", "v", None]]):
                with self.assertRaisesRegex(b._Stop, "blocked"):
                    b._receive(new, json.dumps([1, dst.name, int(time.time()), rows]).encode())
            self.assertEqual((dst / "session").read_bytes(), old)

    def test_transfer_requires_local_tty_or_dedicated_remote_user(self):
        with mock.patch.object(sys.stdin, "isatty", return_value=False), \
                mock.patch.object(b.pwd, "getpwuid", return_value=SimpleNamespace(pw_name="wrong")), \
                mock.patch.object(subprocess, "run") as ssh:
            for op in ("send-session", "import-session"):
                self.assertEqual(b._transfer(op, "adminvps", "default")["code"], "blocked")
            ssh.assert_not_called()


class MultiProviderTest(unittest.TestCase):
    def test_hosts_and_capabilities_are_explicit(self):
        caps = b.status()["capabilities"]
        self.assertEqual(set(caps), {"adminvps", "cloudvps", "aeza"})
        self.assertEqual(caps["aeza"]["actions"], [])
        self.assertFalse(caps["aeza"]["login"])
        self.assertFalse(caps["aeza"]["visual"])
        with mock.patch.object(b, "_worker") as worker:
            for action in b._READ:
                self.assertEqual(b.run("aeza", "main", action, visual=True)["code"], "unsupported")
            worker.assert_not_called()
        for provider, host in b._HOSTS.items():
            url = "https://" + host + "/login"
            for other in b._HOSTS:
                if other != provider or other == "aeza":
                    self.assertFalse(b._allowed("login", "POST", url, "Document", other))
                    continue
                self.assertTrue(b._allowed("login", "POST", url, "Document", other))
                for method in ("GET", "POST"):
                    self.assertFalse(b._allowed("login", method, "https://" + host + "/register.php", "Document", other))
            with mock.patch.object(b.socket, "getaddrinfo", return_value=[]) as dns, self.assertRaises(b._Stop):
                b._connect(2, provider)
            self.assertEqual(dns.call_args.args[:2], (host, 443))

    def test_cross_partner_import_and_unverified_export_blocked(self):
        with tempfile.TemporaryDirectory() as home, b._locked(home, "cloudvps", "a") as path, \
                b._locked(home, "adminvps", "a") as other:
            gate = b._Gate(path, "session_check", "cloudvps")
            gate.cookies.set_cookie(b._transfer_cookie(["test", "mock", None], "cloudvps"))
            gate._save()
            with mock.patch.object(subprocess, "run", return_value=SimpleNamespace(returncode=0)) as ssh:
                with self.assertRaisesRegex(b._Stop, "login_required"):
                    b._send(gate, "a")
                ssh.assert_not_called()
                gate.mark_verified("a")
                self.assertTrue(gate.verified("a"))
                self.assertFalse(gate.verified("another"))
                b._send(gate, "a")
                self.assertTrue(ssh.call_args.args[0][-1].endswith("import-session cloudvps a"))
                data = ssh.call_args.kwargs["input"]
            with self.assertRaisesRegex(b._Stop, "blocked"):
                b._receive(b._Gate(other, "session_check", "adminvps"), data)
            self.assertFalse((other / "session").exists())
            gate.cookies.set_cookie(b._transfer_cookie(["test", "changed", None], "cloudvps"))
            gate._save()
            self.assertFalse(gate.verified("a"))
            self.assertFalse(b._Gate(path, "session_check", "adminvps").verified("a"))

    def test_profile_inventory_filters_guests_and_malformed_data(self):
        entries = [{"provider": "adminvps", "account_id": "default", "url": "PRIVATE"},
                   {"provider": "cloudvps", "account_id": "review_guest"},
                   {"provider": "cloudvps", "account_id": "not/email"},
                   {"provider": "unknown", "account_id": "default"}, None, {}]
        with mock.patch.object(b, "_worker", return_value=entries):
            self.assertEqual(b.profiles(), [{"provider": "adminvps", "account_id": "default"}])

    def test_events_are_bounded_numeric_and_separate_from_result(self):
        data = dict(view="cart", engine="chromium", step="typing", code="pending", length=2)
        self.assertEqual(b._event(dict(data, cookie="PRIVATE", password="PRIVATE")), data)
        for invalid in (True, -1, 13, "2", {}):
            self.assertIsNone(b._event(dict(data, length=invalid)))
        frame = dict(view="login", engine="chromium", step="frame", code="pending",
                     boxes=[[0, 0, 99, 98]], focus=[20, 30])
        self.assertEqual(b._event(dict(frame, url="PRIVATE")), frame)
        for wrong in ({"boxes": [[12, 94, 4, 16]]}, {"boxes": [[0, 0, 4, 8]] * 37},
                      {"focus": [27, "PRIVATE"]}, {"view": "PRIVATE"}, {"code": "PRIVATE"},
                      {"focus": [True, 4]}, {"boxes": []}):
            self.assertIsNone(b._event(dict(frame, **wrong)))
        script = ("import sys, json\nprint('PRIVATE', file=sys.stderr)\n"
                  "print(json.dumps(%r), file=sys.stderr, flush=True)\nprint('OK')\n" % dict(frame, url="PRIVATE"))
        events = []
        output = b._stream([sys.executable, "-I", "-"], script.encode(), events.append)
        self.assertEqual(events, [frame])
        self.assertEqual(output.strip(), b"OK")

    def test_single_chrome_slot_and_memory_watchdog(self):
        with tempfile.TemporaryDirectory() as home, b._slot(home):
            with self.assertRaisesRegex(b._Stop, "busy"), b._slot(home):
                pass
        with mock.patch.object(Path, "read_text", side_effect=["2", "Pss: 100000 kB", "", "Pss: 270000 kB"]):
            self.assertTrue(b._over_budget(1))
        with mock.patch.object(Path, "read_text", side_effect=["", "Pss: 10000 kB"]):
            self.assertFalse(b._over_budget(1))

    def test_html_summary_is_conservative(self):
        for text, code in (("123 BYN", "BYN"), ("12.00 USD", "USD"), ("1,0 EUR", "EUR"), ("2 ₽", "RUB"),
                           ("100 руб.", None), ("PRIVATE 1 BYN", None)):
            parser = b._Summary("balance", "cloudvps")
            parser.feed('<a href="/logout">Logout</a><div class="credit-balance">' + text + '</div>')
            result = parser.result()
            self.assertEqual(result.get("currency"), code)
            self.assertNotIn("PRIVATE", json.dumps(result))
            if not code:
                self.assertEqual(result["code"], "layout_changed")
        parser = b._Summary("invoices")
        parser.feed('<a href="/logout">x</a><table id="tableInvoicesList"><tbody><tr><td>a</td>'
                    '<td class="status">PRIVATE</td></tr></tbody></table>')
        self.assertEqual(parser.result()["code"], "layout_changed")
