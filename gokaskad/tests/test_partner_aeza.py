"""No real profiles, DNS, TLS or authenticated provider requests."""
from email.message import Message
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from kaskad.exit_providers import aeza, browser


_SYNTHETIC = b"fixture-only-not-real"
_ACCOUNT = {"id": 17, "email": "PRIVATE", "balance": 120.375, "status": "active", "currency": "RUB",
            "bonusBalance": 0, "profile": {"name": "PRIVATE"}}


class _Reply:
    def __init__(self, data, status=200, mime="application/json; charset=utf-8"):
        self.status = status
        self.headers = Message()
        self.headers["Content-Type"] = mime
        self.headers["Location"] = "http://127.0.0.1/forbidden"
        self.body = data if isinstance(data, bytes) else json.dumps(data).encode()

    def read(self, limit):
        return self.body[:limit]


class AezaTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name) / "keys"
        self.file = self.root / "aeza" / "default.key"
        for patch in (mock.patch.object(aeza, "_ROOT", self.root),
                      mock.patch.object(aeza, "_UID", os.geteuid())):
            patch.start()
            self.addCleanup(patch.stop)
        transport = mock.patch.object(browser, "_connect")
        self.connect = transport.start()
        self.addCleanup(transport.stop)
        self.client = self.connect.return_value

    def link(self):
        self.assertEqual(aeza._change("connect", "default", io.BytesIO(_SYNTHETIC + b"\n")), "connected")
        self.connect.assert_not_called()

    def test_cli_isolated_interpreter_stdin_only(self):
        # uid and storage root are redirected only inside the local test interpreter.
        script = """
import os,runpy,sys
from pathlib import Path
fn = runpy.run_path(sys.argv[1])["_main"]
fn.__globals__.update(_ROOT=Path(sys.argv[2]), _UID=os.geteuid())
sys.exit(fn(sys.argv[3:]))
"""
        cmd = [sys.executable, "-I", "-c", script, aeza.__file__, str(self.root)]
        result = subprocess.run(cmd + ["connect", "default"], input=_SYNTHETIC, capture_output=True, timeout=5)
        self.assertEqual(json.loads(result.stdout), {"ok": True, "code": "connected"})
        self.assertEqual(result.returncode, 0)
        self.assertFalse(result.stderr)
        self.assertNotIn(_SYNTHETIC, result.stdout)
        self.assertEqual(aeza.profiles(), [{"provider": "aeza", "account_id": "default"}])
        self.assertEqual(self.file.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.file.parent.stat().st_mode & 0o777, 0o700)
        self.assertEqual(self.root.stat().st_mode & 0o777, 0o700)
        result = subprocess.run(cmd + ["disconnect", "default"], input=b"", capture_output=True, timeout=5)
        self.assertEqual(result.returncode, 0)
        self.assertEqual(aeza.profiles(), [])
        self.assertFalse(self.file.exists())

    def test_api_contract_only_aggregates(self):
        self.link()
        for action, response, route, extra in (
                ("session_check", _ACCOUNT, "/api/v2/accounts/me", {}),
                ("balance", _ACCOUNT, "/api/v2/accounts/me", {"balance": "120.38", "currency": "RUB"}),
                ("services", {"items": [{"id": 22, "ip": "PRIVATE"}], "total": 18},
                 "/api/v2/services?limit=1", {"services_count": 18}),
                ("services", {"items": [], "total": 0}, "/api/v2/services?limit=1", {"services_count": 0})):
            self.connect.reset_mock()
            self.client.getresponse.return_value = _Reply(response)
            events = []
            result = aeza.run("default", action, observe=events.append)
            self.assertEqual(result, dict(ok=True, authenticated=True, available=True, code="ok", **extra))
            self.connect.assert_called_once_with(7, "aeza")
            self.client.request.assert_called_once_with("GET", route, headers={
                "x-api-key": _SYNTHETIC, "Accept": "application/json", "Accept-Encoding": "identity"})
            self.client.close.assert_called_once()
            self.assertEqual([ev["step"] for ev in events], ["session", "request", "inspect", "result"])
            self.assertTrue(all(ev["engine"] == "api" for ev in events))
            for forbidden in ("PRIVATE", _SYNTHETIC.decode(), "120.38", "email", "http"):
                self.assertNotIn(forbidden, json.dumps(events))

    def test_real_queue_bridge_never_opens_browser(self):
        from kaskad.exit_providers import control
        self.link()
        self.client.getresponse.return_value = _Reply(_ACCOUNT)
        job = dict(provider="aeza", account_id="default", action="balance", job_id="aeza-fixture",
                   events=[], visual=False)
        with mock.patch.object(browser, "run", side_effect=AssertionError("unexpected browser")):
            control._run(job)
        self.assertEqual(job["state"], "done")
        self.assertEqual(job["result"]["balance"], "120.38")
        self.assertTrue(job["events"])
        self.assertTrue(all(e["engine"] == "api" for e in job["events"]))
        self.assertNotIn("PRIVATE", json.dumps(job))
        self.assertNotIn(_SYNTHETIC.decode(), json.dumps(job))

    def test_no_writes_or_unauthorized_users(self):
        self.assertEqual(aeza.run("none", "services")["code"], "login_required")
        self.link()
        for action in ("order", "pay", "invoices", "delete", "change_ip", "promo", "register",
                       "/api/v2/accounts/me", "https://example.invalid", ["session_check"]):
            self.assertEqual(aeza.run("default", action)["code"], "blocked")
        for name in ("../default", "a@example.invalid", "", "review_guest", None):
            self.assertEqual(aeza.run(name, "services")["code"], "blocked")
        with mock.patch.object(os, "geteuid", return_value=aeza._UID + 1):
            self.assertEqual(aeza.profiles(), [])
            self.assertEqual(aeza.run("default", "services")["code"], "unavailable")
            with self.assertRaises(aeza._Stop):
                aeza._change("disconnect", "default", io.BytesIO())
        self.connect.assert_not_called()

    def test_reject_unsafe_secret_files_and_bad_input(self):
        self.link()
        for bad in (b"too", b"a" * 1025, b"some-key-here\nOther: header", b"embedded space"):
            with self.assertRaises(aeza._Stop):
                aeza._change("connect", "default", io.BytesIO(bad))
        self.assertEqual(self.file.read_bytes(), _SYNTHETIC)
        self.file.chmod(0o644)
        self.assertEqual(aeza.run("default", "balance")["code"], "blocked")
        self.assertEqual(aeza.profiles(), [])
        self.file.unlink()
        target = Path(self.tmp.name) / "untouched"
        target.write_bytes(_SYNTHETIC)
        self.file.symlink_to(target)
        with self.assertRaises(aeza._Stop):
            aeza._change("connect", "default", io.BytesIO(b"another-fake-secret"))
        self.assertEqual(aeza.run("default", "balance")["code"], "blocked")
        self.assertEqual(target.read_bytes(), _SYNTHETIC)
        self.connect.assert_not_called()

    def test_no_redirect_or_error_leak(self):
        self.link()
        for status, code in ((301, "blocked"), (302, "blocked"), (307, "blocked"), (308, "blocked"),
                             (401, "login_required"), (403, "login_required"), (429, "unavailable"),
                             (500, "unavailable")):
            self.connect.reset_mock()
            self.client.getresponse.return_value = _Reply({"message": "PRIVATE"}, status)
            result = aeza.run("default", "session_check")
            self.assertEqual(result["code"], code)
            self.assertEqual(self.client.request.call_count, 1)
            self.assertNotIn("PRIVATE", json.dumps(result))
        self.client.request.side_effect = OSError("PRIVATE")
        self.assertEqual(aeza.run("default", "balance"), {"ok": False, "available": False, "code": "unavailable"})
        self.client.request.side_effect = TimeoutError("PRIVATE")
        self.assertEqual(aeza.run("default", "balance")["code"], "timeout")

    def test_malformed_or_oversize_never_successful(self):
        self.link()
        for action, reply in (("session_check", _Reply({})), ("session_check", _Reply(_ACCOUNT, mime="text/html")),
                              ("session_check", _Reply(dict(_ACCOUNT, status="blocked"))),
                              ("balance", _Reply(dict(_ACCOUNT, balance=True))),
                              ("balance", _Reply(dict(_ACCOUNT, balance="PRIVATE"))),
                              ("balance", _Reply(dict(_ACCOUNT, currency="PRIVATE"))),
                              ("balance", _Reply(b"not JSON")), ("balance", _Reply(b"x" * (aeza._MAX_REPLY + 1))),
                              ("services", _Reply({"items": [], "total": True})),
                              ("services", _Reply({"items": [], "total": 4})),
                              ("services", _Reply({"items": [{"id": "PRIVATE"}], "total": 1}))):
            self.client.getresponse.return_value = reply
            result = aeza.run("default", action)
            self.assertFalse(result["ok"])
            self.assertNotIn("PRIVATE", json.dumps(result))
