"""Owner-only partner sign-in. Test pages run entirely on loopback."""
import http.server
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

from kaskad.exit_providers import aeza, browser, interactive as web, sessions, workspace
from tests.panel.panelcase import PanelCase
from tests.test_exit_provider_browser import _Fixture


def opening(provider="adminvps"):
    return dict(op="open", provider=provider, account_id="default")


def turn(reply, events=None):
    return dict(op="frame", window=reply["window"], seq=reply["seq"], events=events or [])


class WindowTest(unittest.TestCase):
    def test_fixed_origins_and_inputs(self):
        for events in (None, {}, [[]], [["key", "F12"]], [["tap", -1, 100]], [["tap", 12, 800]],
                       [["tap", False, 0]], [["wheel", 730]], [["text", "\n"]], [["text", "x"*513]],
                       [["script", "a"]], [["key", "Enter"]]*25):
            self.assertFalse(web._valid(events))
        self.assertTrue(web._valid([["tap", 1279, 799], ["key", "Tab"], ["text", "пример"], ["wheel", -20]]))
        self.assertTrue(web._valid([["move", 130, 85], ["wheel", -120, 130, 85]]))
        self.assertFalse(web._valid([["move", 420, 0]], web._MOBILE))
        self.assertFalse(web._valid([["wheel", 120, -1, 0]]))
        for data in (opening("third"), dict(opening(), account_id="review_guest"),
                     dict(opening(), account_id="../x"), dict(opening(), url="about:blank"), {"op": "read"}):
            self.assertEqual(web.handle("owner", data)["code"], "invalid")
        url = "https://my.aeza.net"
        self.assertTrue(web._aeza_allowed("GET", url+"/auth/login", "Document"))
        for u in (url+".invalid/", url+"/cart", "http://my.aeza.net/", url+"/auth/login/../checkout"):
            self.assertFalse(web._aeza_allowed("GET", u, "Document"))
        self.assertFalse(web._aeza_allowed("POST", url+"/api/orders", "Fetch"))

    def test_workspace_commands_and_privacy(self):
        for path in ("https://localhost/", "https://panel.local/", "https://127.0.0.1/",
                     "https://[::1]/", "https://[::ffff:127.0.0.1]/", "https://169.254.169.254/", "https://10.10.0.8/",
                     "https://iwtsy.com@localhost/", "https://my.aeza.net:9000/", "file:///etc/passwd",
                     "javascript:void(0)", "https://client.cloudvps.by\\@example.org/"):
            self.assertFalse(workspace.command([["link", path]]))
            self.assertFalse(workspace.command([["go", path]]))
        for url in ("https://www.google.com/recaptcha/", "https://fonts.gstatic.com/a.woff2",
                    "https://my.adminvps.ru.example.org/login", "http://my.adminvps.ru/", "https://example.org/"):
            self.assertTrue(workspace.command([["link", url]]))
            self.assertTrue(workspace.command([["go", url]]))
            self.assertEqual(workspace._site(url), "web")
        for op in (["new", "unknown", "cabinet"], ["new", "iwtsy", "dns_a"], ["new", [], "cabinet"],
                   ["switch", True], ["drop", -1], ["script", "1"], ["home", "x"]):
            self.assertFalse(workspace.command([op]))
        self.assertFalse(workspace.command([["new", "aeza", "cabinet"], ["text", "x"]]))
        self.assertTrue(workspace.command([["new", "adminvps", "dns_a"]]))
        self.assertTrue(workspace.command([["link", "https://client.cloudvps.by/supporttickets.php"]]))
        meta = dict(id=1, site="cloudvps", host="client.cloudvps.by", section="page", url="private", title="private")
        d = dict(tabs=[meta], active=1, trail="private", signed=[], notice="private")
        self.assertNotIn("private", str(workspace.public(d)))
        self.assertIsNone(workspace.public(dict(d, active=2)))
        self.assertIsNone(workspace.public(dict(d, tabs=[meta, meta])))
        self.assertIsNone(workspace.public(dict(d, signed=["unknown"])))
        self.assertIsNone(workspace.public(dict(d, tabs=[dict(meta, host="iwtsy.com")])))
        public = dict(meta, site="web", host="example.org")
        self.assertNotIn("private", str(workspace.public(dict(d, tabs=[public]))))
        for host in ("example.org/path", "example.org?secret", "127.0.0.1", "client.cloudvps.by"):
            self.assertIsNone(workspace.public(dict(d, tabs=[dict(public, host=host)])))
        for provider, url in workspace.REFERRALS.items():
            self.assertEqual(workspace._site(url), provider)
            self.assertIn("=", url)

    def test_public_web_checks_all_resolved_peers_and_pins_connection(self):
        peer = (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("1.1.1.1", 443))
        private = (*peer[:4], ("192.168.1.10", 443))
        with mock.patch.object(socket, "getaddrinfo", return_value=[peer, private]) as dns, \
                mock.patch.object(socket, "socket") as sock:
            with self.assertRaises(OSError):
                workspace._connect_web("example.org", 443)
            with self.assertRaises(OSError):
                workspace._connect_web("example.org", 22)
            sock.assert_not_called()
            dns.assert_called_once()
            dns.return_value = [peer]
            workspace._connect_web("example.org", 443)
            sock.return_value.connect.assert_called_once_with(peer[4])
            self.assertEqual(dns.call_count, 2)

    def test_public_web_transport_is_scoped_and_closes(self):
        with workspace._web_transport() as port:
            with socket.create_connection(("127.0.0.1", port), timeout=2) as client:
                client.sendall(b"\x05\x01\x00")
                self.assertEqual(client.recv(2), b"\x05\x00")
                client.sendall(b"\x05\x01\x00\x01\x7f\x00\x00\x01\x01\xbb")
                self.assertEqual(client.recv(2), b"\x05\x02")
        with self.assertRaises(OSError):
            socket.create_connection(("127.0.0.1", port), timeout=2)

    @unittest.skipUnless(os.geteuid() and browser._binary(), "desktop Chromium under a normal user")
    def test_cross_site_frame_has_same_scale_and_clickable_footer(self):
        import contextlib
        from types import SimpleNamespace

        class Form(http.server.BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                body = (b'<!doctype html><body style="margin:0"><iframe style="border:0;width:400px;height:580px" '
                        b'src="http://form.test/"></iframe><script>onmessage=e=>window.info=e.data</script>'
                        if self.headers["Host"] == "site.test" else
                        b'<!doctype html><button style="position:fixed;right:8px;bottom:8px;width:120px;height:46px" '
                        b'onclick="parent.postMessage(true,\'*\')">Done</button>'
                        b'<script>function ready(){if (!innerWidth || !innerHeight) return requestAnimationFrame(ready);'
                        b'parent.postMessage([innerWidth,innerHeight,devicePixelRatio],"*")} ready()</script>')
                self.send_response(200)
                self.send_header("Content-Type", "text/html")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Form)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        threading.Thread(target=server.serve_forever, daemon=True).start()

        def local(host, port):
            if host not in ("site.test", "form.test") or port != 80:
                raise OSError("test only")
            return socket.create_connection(server.server_address, timeout=3)

        for size, ratio in ((web._VIEW, 1.5), (web._MOBILE, 2)):
            with self.subTest(size=size), contextlib.ExitStack() as stack:
                tmp = stack.enter_context(tempfile.TemporaryDirectory())
                stack.enter_context(mock.patch.object(workspace, "_connect_web", side_effect=local))
                port = stack.enter_context(workspace._web_transport())
                ch = stack.enter_context(browser._chrome(tmp, False, signin=True, workspace=True,
                                                         web_port=port, display_size=size))
                win = web._Window(*ch, SimpleNamespace(provider="aeza"), time.monotonic()+15)
                win.size = size
                tabs = workspace._Tabs(win, "cloudvps", "test", stack, tmp, "")
                target = tabs.root("Target.createTarget", url="about:blank")["targetId"]
                tabs.attach(target, "web", "about:blank")
                win.call("Page.navigate", url="http://site.test/")
                for _ in range(100):
                    if win.inspect("window.info"):
                        break
                    time.sleep(.05)
                self.assertEqual(win.inspect("devicePixelRatio"), ratio)
                self.assertEqual(win.inspect("window.info"), [400, 580, ratio])
                self.assertTrue(win.frame().startswith("/9j/"))
                win.drive([["tap", 325, 549]])
                for _ in range(40):
                    if win.inspect("window.info") is True:
                        break
                    time.sleep(.05)
                self.assertIs(win.inspect("window.info"), True)

    def test_workspace_real_tabs_one_browser_and_own_context(self):
        events = []
        class Pipe:
            session = None
            size = (1280, 800)

            def call(self, method, **params):
                events.append((self.session, method, params))
                if method == "Target.getTargets":
                    return {"targetInfos": []}
                if method == "Target.createBrowserContext":
                    return {"browserContextId": "ctx-" + str(len(events))}
                if method == "Target.createTarget":
                    return {"targetId": str(len(events))}
                if method == "Target.attachToTarget":
                    return {"sessionId": "s-" + params["targetId"]}
                return {}

        import contextlib
        with tempfile.TemporaryDirectory() as temp, contextlib.ExitStack() as stack:
            tabs = workspace._Tabs(Pipe(), "adminvps", "trial", stack, temp, "")
            tabs.add("adminvps")
            tabs.action("new", "adminvps", "dns_a")
            tabs.action("new", "iwtsy", "cabinet")
            tabs.action("new", "cloudvps", "cabinet")
            sessions = [v["session"] for v in tabs.tabs.values()]
            self.assertEqual(len(set(sessions)), 4)
            tabs.action("switch", 1)
            self.assertEqual(tabs.p.session, sessions[0])
            tabs.action("drop", 3)
            self.assertEqual(list(tabs.tabs), [1, 2, 4])
            links = [e[2]["url"] for e in events if e[1] == "Page.navigate"]
            self.assertEqual(links, [workspace.REFERRALS["adminvps"], "https://my.adminvps.ru/login",
                                     workspace.ROUTES["adminvps"]["dns_a"], "https://iwtsy.com/",
                                     workspace.REFERRALS["cloudvps"], "https://client.cloudvps.by/login"])
            contexts = [e[2]["browserContextId"] for e in events if e[1] == "Target.createTarget"]
            self.assertEqual(contexts[0], contexts[1])
            self.assertEqual(len(set(contexts)), 3)
            tabs.action("link", "https://example.org/")
            self.assertEqual(tabs.tabs[tabs.active]["site"], "web")
            self.assertNotIn("web", tabs.gates)
            tabs.action("go", "https://example.net/")
            self.assertEqual(events[-1][2]["url"], "https://example.net/")
            self.assertEqual(len(tabs.tabs), 4)

        with tempfile.TemporaryDirectory() as temp, contextlib.ExitStack() as stack:
            with browser._locked(temp, "cloudvps", "trial") as path:
                gate = browser._Gate(path, "login", "cloudvps")
                gate.cookies.set_cookie(browser._transfer_cookie(["test", "mock-session", None], "cloudvps"))
                gate._save()
                gate.mark_verified("trial")
            events.clear()
            tabs = workspace._Tabs(Pipe(), "cloudvps", "trial", stack, temp, "")
            tabs.add("cloudvps")
            tabs.add("aeza")
            self.assertEqual([e[2]["url"] for e in events if e[1] == "Page.navigate"],
                             [workspace.ROUTES["cloudvps"]["cabinet"], workspace.ROUTES["aeza"]["cabinet"]])
            self.assertEqual([e[2]["cookies"][0]["url"] for e in events if e[1] == "Network.setCookies"],
                             ["https://client.cloudvps.by/"])
            self.assertFalse(tabs.signed)  # Restoring a profile does not verify the live dashboard.
            tabs = workspace._Tabs(Pipe(), "aeza", "trial", stack, temp, "")
            tabs.add("aeza", fresh=True)
            self.assertEqual(events[-1][2]["url"], workspace.REFERRALS["aeza"])

    def test_bootstrap_leaves_first_event_on_pipe(self):
        source = b"import os,select;print(os.read(0, 3) if select.select([0], [], [], .3)[0] else None)"
        with mock.patch.object(web, "_separate", return_value=False), \
                mock.patch.object(browser, "_command", return_value=[sys.executable, "-I", "-"]):
            cmd = web._worker_command(len(source), "adminvps", "default")
        out = subprocess.check_output(cmd, input=source + b"[]\n", timeout=4)
        self.assertEqual(out.strip(), b"b'[]\\n'")

    def test_window_bound_to_owner_and_tab(self):
        channel = mock.Mock(owner="owner", handle="0"*48, seq=2, started=time.monotonic())
        channel.proc.poll.return_value = None
        channel.mutex = threading.Lock()
        frame = turn(dict(window=channel.handle, seq=2))
        with mock.patch.object(web, "_current", channel):
            self.assertEqual(web.handle("owner", opening())["code"], "busy")
            self.assertEqual(web.handle("other", frame)["code"], "expired")
            self.assertEqual(web.handle("owner", dict(frame, window="1"*48))["code"], "expired")
            self.assertEqual(web.handle("owner", dict(frame, seq=1))["code"], "stale")
            channel.screen.assert_not_called()
            close = dict(op="close", window=channel.handle)
            self.assertEqual(web.handle("other", close)["code"], "expired")
            self.assertEqual(web.handle("owner", close)["code"], "closed")
            channel.close.assert_called_once()
            self.assertIsNone(web._current)
        with mock.patch.object(browser, "_room_for_chrome", return_value=False):
            self.assertEqual(web.handle("owner", opening())["code"], "low_memory")

    def test_key_checked_before_storage(self):
        with mock.patch.object(aeza, "_change") as change, mock.patch.object(aeza, "_fetch", return_value={}), \
                mock.patch.object(aeza, "_aggregate", return_value={"authenticated": False}):
            self.assertFalse(web.connect_key(dict(account_id="default", key="x"*64))["ok"])
            change.assert_not_called()


class PanelWindowTest(PanelCase):
    route = "/api/gw/exit-providers/browser"

    def test_owner_only(self):
        with mock.patch.object(web, "handle", return_value={"ok": True, "code": "waiting"}) as call:
            self.assertIn(self.call("POST", self.route, opening(), csrf=False).status, [400, 403])
            self.assertIn(self.call("POST", self.route, opening(), tunnel=False).status, [401, 403, 404])
            self.assertEqual(self.call("POST", self.route, opening(), headers={"Content-Type": "text/plain"}).status, 400)
            call.assert_not_called()
            resp = self.call("POST", self.route, opening())
            self.assertEqual(resp.status, 200)
            self.assertIn("no-store", resp.headers["cache-control"])
            call.assert_called_once()

    def test_prepare_is_explicit_and_protected(self):
        from kaskad.exit_providers import browser_setup as setup
        with mock.patch.object(setup, "request", return_value="preparing") as provision:
            req = {"op": "prepare"}
            self.assertIn(self.call("POST", self.route, req, csrf=False).status, (400, 403))
            self.assertIn(self.call("POST", self.route, req, tunnel=False).status, (401, 403, 404))
            self.assertEqual(self.call("POST", self.route, dict(req, extra=True)).json()["code"], "invalid")
            provision.assert_not_called()
            self.assertEqual(self.call("POST", self.route, req).json()["code"], "preparing")
            provision.assert_called_once_with(start=True)
            self.call("POST", self.route, {"op": "prepare_status"})
            provision.assert_called_with(start=False)

    def test_open_reports_missing_browser_without_provisioning(self):
        from kaskad.exit_providers import browser_setup as setup
        with mock.patch.object(web, "handle", return_value={"ok": False, "code": "unavailable"}), \
                mock.patch.object(browser, "_binary", return_value=None), mock.patch.object(setup, "request") as provision:
            for provider in ("adminvps", "cloudvps", "aeza"):
                self.assertEqual(self.call("POST", self.route, opening(provider)).json()["code"], "browser_missing")
            provision.assert_not_called()

    def test_prepare_preserves_existing_browser_home_and_checks_space(self):
        from kaskad.exit_providers import browser_setup as setup
        with mock.patch.object(browser, "_binary", return_value=None), \
                mock.patch.object(setup.shutil, "disk_usage", return_value=mock.Mock(free=10)), \
                mock.patch.object(setup, "_install_package") as install:
            self.assertEqual(setup._provision(), "setup_space")
            install.assert_not_called()
        with mock.patch.object(browser, "_binary", return_value="/usr/bin/chromium"), \
                mock.patch.object(setup.pwd, "getpwnam", side_effect=KeyError), \
                mock.patch.object(setup.os.path, "lexists", return_value=True), \
                mock.patch.object(setup.subprocess, "run") as run:
            self.assertEqual(setup._provision(), "browser_profile")
            run.assert_not_called()

    def test_separate_aeza_web_and_api(self):
        web._signed("aeza", "default")
        self.assertEqual(web.web_sessions()[0]["status"], "active")
        self.assertFalse(sessions.list_status())
        web._signed("adminvps", "default")
        self.assertEqual(sessions.list_status()[0]["provider"], "adminvps")

    def test_browser_logout_revokes_only_the_confirmed_web_login(self):
        channel = object.__new__(web._Channel)
        channel.provider, channel.account, channel.signed = "cloudvps", "work", set()
        channel._sync_logins({"aeza", "adminvps", "cloudvps"})
        sessions.record(dict(action="session_check", provider="aeza", account_id="default", state="done",
                             code="ok", result={"ok": True, "authenticated": True}))
        web._signed("cloudvps", "personal")
        channel._sync_logins({"cloudvps"})
        self.assertEqual(web.web_sessions()[0]["status"], "expired")
        channel._sync_logins(set())
        def status():
            return {(r["provider"], r["account_id"]): r["status"] for r in sessions.list_status()}
        self.assertEqual(status(), {("adminvps", "default"): "expired", ("cloudvps", "work"): "expired",
                                    ("cloudvps", "personal"): "active", ("aeza", "default"): "active"})
        channel._sync_logins({"aeza", "cloudvps"})
        self.assertEqual(web.web_sessions()[0]["status"], "active")
        self.assertEqual(status()["cloudvps", "work"], "active")

    def fixture(self):
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Fixture)
        self.addCleanup(server.server_close)
        server.calls, server.redirect = [], None
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.shutdown)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        # Change only the test worker's home and network transport. The parent,
        # anonymous pipes, isolated process and actual Chromium page are real.
        patch = ("\nimport http.client,types\n"
                 "pwd.getpwuid=lambda uid:types.SimpleNamespace(pw_dir=%r)\n"
                 "b._connect=lambda timeout,provider:http.client.HTTPConnection('127.0.0.1',%d,timeout=timeout)\n"
                 % (tmp.name, server.server_port)).encode()
        marker = b'if __name__ == "__main__":\n    os.umask'
        source = web._source()
        self.assertIn(marker, source)
        inject = mock.patch.object(web, "_source", return_value=source.replace(marker, patch + marker))
        inject.start()
        self.addCleanup(inject.stop)
        def cleanup():
            if web._current:
                web.handle(web._current.owner, dict(op="close", window=web._current.handle))
        self.addCleanup(cleanup)
        return server, Path(tmp.name)

    @unittest.skipUnless(os.geteuid() and browser._binary(), "desktop Chromium under a normal user")
    def test_local_page_login(self):
        server, root = self.fixture()
        def send(data):
            return self.call("POST", self.route, data).json()
        r = send(opening())
        for _ in range(32):
            if r["code"] != "waiting":
                break
            time.sleep(.12)
            r = send(turn(r))
        self.assertEqual(r["code"], "page")
        self.assertTrue(r["frame"].startswith("/9j/"))
        self.assertEqual(send(turn(r, [["key", "F12"]]))["code"], "invalid")
        self.assertEqual(send(dict(op="close", window=r["window"]))["code"], "closed")
        self.assertFalse(list(root.rglob("session")))
        r = send(opening())
        for _ in range(32):
            if r["code"] != "waiting":
                break
            time.sleep(.12)
            r = send(turn(r))
        self.assertEqual(r["code"], "page")
        r = send(turn(r, [["key", "Enter"]]))
        for _ in range(32):
            if "window" not in r:
                break
            time.sleep(.12)
            r = send(turn(r))
        self.assertEqual(r, {"ok": True, "code": "signed"})
        self.assertEqual(server.calls.count(("POST", "/dologin.php")), 1)
        self.assertEqual(len(list(root.rglob("session"))), 1)
        self.assertEqual(sessions.list_status()[0]["status"], "active")
        self.assertNotIn("mock-session", str(sessions.list_status()))


class PartnerThemeTest(unittest.TestCase):
    def test_static_assets_are_fixed_origin_get_only(self):
        def path(suffix, kind="Image", method="GET"):
            return browser._theme_path("adminvps", {"url": browser._ORIGIN+suffix, "method": method}, kind)
        self.assertEqual(path("/images/logo.svg"), "/images/logo.svg")
        self.assertEqual(path("/assets/webfonts/fa-solid-900.woff2?v=4", "Font"), "/assets/webfonts/fa-solid-900.woff2")
        self.assertEqual(path("/templates/six_by_adminvps/css/custom.css?v=202510", "Stylesheet"),
                         "/templates/six_by_adminvps/css/custom.css")
        for suffix in (".other/images/logo.svg", "/images/../account/a.png", "/images/%2e/a.png",
                       "/images/status.php", "/images/logo.svg?key=private", "/clientarea.php", "/images/a.js"):
            self.assertIsNone(path(suffix))
        self.assertIsNone(path("/images/logo.svg", method="POST"))
        self.assertIsNone(path("/images/logo.svg", kind="Document"))
        self.assertIsNone(path("/images/logo.svg", kind="Stylesheet"))

    def test_images_no_session_headers_or_redirects(self):
        gate = mock.Mock(provider="adminvps")
        pipe = browser._Pipe(None, None, mock.Mock(), gate, time.monotonic()+10)
        conn = mock.Mock()
        r = conn.getresponse.return_value
        r.status = 200
        r.headers.get_content_type.return_value = "image/svg+xml"
        r.read.return_value = b"<svg/>"
        with mock.patch.object(browser, "_connect", return_value=conn), mock.patch.object(pipe, "remaining", return_value=5):
            self.assertEqual(pipe.resource("/images/logo.svg")[2], b"<svg/>")
            self.assertEqual(pipe.resource("/images/logo.svg")[2], b"<svg/>")
            conn.request.assert_called_once_with("GET", "/images/logo.svg", None,
                                                 {"Accept-Encoding": "identity", "Accept": "image/svg+xml"})
            r.status = 302
            with self.assertRaises(browser._Stop):
                pipe.resource("/images/avatar.svg")
            self.assertEqual(conn.request.call_count, 2)
