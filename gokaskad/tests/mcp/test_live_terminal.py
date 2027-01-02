"""The supervised model terminal is private, pinned and revocable, including mid-turn."""
import json
import os
import threading
import time
from pathlib import Path
from unittest.mock import patch

from kaskad.ai import live_terminal as live, operations, store, terminal_pty as p
from kaskad.panel import ai_api, auth
from kaskad.panel.routes import HttpError, Request
from tests.mcp.test_w2_2e_ai_mcp import _SandboxTestCase

NODE = "n-1234abcd"


def tool(line, action="command"):
    return {"tool_calls": [{"id": "1", "name": "terminal",
                            "arguments": {"line": line, "purpose": "Check", "action": action}}]}


def checkpoint():
    pass


class TerminalTests(_SandboxTestCase):
    def setUp(self):
        super().setUp()
        store.save_config({"mode": "autopilot"})
        self.cookie = "owner-session"
        self.other = "other-session"
        self.body = dict(action="start", target="k3", password="dummy-test", objective="Terminal test",
                         ssh_user="", ssh_password="")
        self.addCleanup(self.cleanup_task)

    def cleanup_task(self):
        if live._job:
            live.stop(self.cookie, live._job.ref)
            self.wait()
            live._forget(live._job)

    def wait(self):
        limit = time.monotonic() + 8
        while time.monotonic() < limit:
            result = live.view(self.cookie)
            if result and result["finished"]:
                return result
            time.sleep(.02)
        self.fail("Terminal did not finish")

    def req(self, **kw):
        return Request("POST", "/api/gw/ai/terminal", headers={"content-type": "application/json"},
                       scheme="https", listener="proxy", session={"token": self.cookie},
                       body=json.dumps(dict(self.body, **kw)).encode())

    def start(self):
        return live.start(self.cookie, lambda: True, "k3", "", "", "Terminal test", "ru")

    def test_local_bash_keeps_directory_tty_and_exit(self):
        with patch.object(p, "paths") as paths, p.Terminal() as t:
            paths.root.return_value = ""
            t.connect("k3", "k3", "", "", checkpoint)
            for command, rc, expected in [("test -t 0 && test -t 1 && cd /tmp", 0, b""),
                                          ("pwd", 0, b"/tmp"), ("false", 1, b""),
                                          ("printf OK", 0, b"OK")]:
                output = bytearray()
                t.send(command, checkpoint)
                self.assertEqual(t.read(checkpoint, output.extend, timeout=3), rc)
                self.assertEqual(output.strip(), expected)
            for bad in ("yes\nno", "\x03", "z"*4095):
                with self.assertRaises(p.TerminalError):
                    t.send(bad, checkpoint)
        self.assertIsNotNone(t.proc.poll())

    def test_api_model_output_owner_and_journal(self):
        with patch.object(p, "paths") as paths, patch.object(auth.SESSIONS, "alive", return_value=True), \
                patch.object(auth, "login", return_value=(True, 3)) as login, \
                patch.object(live.providers, "metered_chat_completion",
                             side_effect=[tool("echo expect_ok"), {"text": "Complete"}]) as ask:
            paths.root.return_value = ""
            res = json.loads(ai_api.ai_terminal(self.req()).body)
            self.assertTrue(res["ok"])
            login.assert_called_once()
            doc = self.wait()
            self.assertEqual(doc["phase"], "ok", doc)
            self.assertEqual([x["kind"] for x in doc["lines"]], ["purpose","command","stdout","exit","summary"])
            self.assertIn("expect_ok", str(ask.call_args_list[-1]))
            self.assertNotIn("dummy-test", str(ask.call_args_list))
            self.assertIsNone(live.view(self.other))
            req = self.req()
            req.query = {"live": "1"}
            self.assertIn("expect_ok", str(json.loads(ai_api.ai_activity(req).body)["live_task"]))
            req.query = {}
            self.assertNotIn("expect_ok", str(ai_api.ai_activity(req).body))
            audit = Path(operations.path()).read_text()
            self.assertNotIn("expect_ok", audit)
            self.assertNotIn("dummy-test", audit)
            self.assertIn("ssh_terminal", audit)
            live._forget(live._job)
            self.assertIsNone(live.view(self.cookie))

    def test_stop_while_running(self):
        with patch.object(p, "paths") as paths, patch.object(live.providers, "metered_chat_completion",
                                                           return_value=tool("echo started; sleep 20")) as ask:
            paths.root.return_value = ""
            ref = self.start()["id"]
            for _ in range(100):
                if any(x["kind"]=="stdout" for x in live.view(self.cookie)["lines"]):
                    break
                time.sleep(.04)
            else:
                self.fail("No live output")
            self.assertFalse(live.stop(self.other, ref))
            self.assertFalse(live.stop(self.cookie, ref+"x"))
            with self.assertRaisesRegex(p.TerminalError, "busy"):
                self.start()
            self.assertTrue(live.stop(self.cookie, ref))
            self.assertEqual(self.wait()["phase"], "stopped")
            ask.assert_called_once()

    def test_revoke_while_model_busy(self):
        entered, release = threading.Event(), threading.Event()
        def ask(*args, **kw):
            entered.set()
            release.wait(6)
            return tool("pwd")
        with patch.object(p, "Terminal") as term, patch.object(live.providers, "metered_chat_completion", ask):
            try:
                self.start()
                self.assertTrue(entered.wait(3))
                store.save_config({"mode": "operator"})
                self.assertEqual(self.wait()["reason"], "changed")
                term.return_value.__enter__.return_value.send.assert_not_called()
            finally:
                release.set()

    def test_only_owner_after_fresh_login_in_autopilot(self):
        with patch.object(auth.SESSIONS, "alive", return_value=True), \
                patch.object(auth,"login",return_value=(False, 4)) as login, patch.object(live,"start") as start:
            with self.assertRaises(HttpError):
                ai_api.ai_terminal(self.req())
            login.assert_called_once()
            for url_input in (dict(line="pwd"), dict(action="stop", id=1),dict(password="")):
                with self.assertRaises(HttpError):
                    ai_api.ai_terminal(self.req(**url_input))
            req = self.req()
            req.scheme = "http"
            with self.assertRaises(HttpError):
                ai_api.ai_terminal(req)
            req.scheme, req.session = "https", {}
            with self.assertRaises(HttpError):
                ai_api.ai_terminal(req)
            store.save_config({"mode":"operator"})
            with self.assertRaises(HttpError):
                ai_api.ai_terminal(self.req())
            start.assert_not_called()
        with self.assertRaisesRegex(p.TerminalError,"role"):
            self.start()

    def test_no_arbitrary_host_or_fallback_to_service_key(self):
        for target,user,password,err in [(NODE,"root","","login"), (NODE,"-o","x","login"),
                                         ("example.org","root","x","input"), ("k3","root","x","input"),
                                         (NODE,"root","x","changed")]:
            with self.assertRaisesRegex(p.TerminalError,err):
                live.start(self.cookie, lambda:True, target,user,password,"test","en")
        with self.assertRaisesRegex(p.TerminalError,"role"):
            live.start(self.cookie,lambda:False,"k3","","","test","en")

    def test_pin_mismatch_fails_before_ssh(self):
        known = Path(self.tmp)/"pub"
        node = {"id":NODE, "host":"192.0.2.1", "port":22, "key_type":"ssh-ed25519",
                "fp":p.sshc.fingerprint(b"test")}
        with patch.object(p.ssh.nodes, "known_hosts", return_value=str(known)):
            for line in ["192.0.2.2 ssh-ed25519 dGVzdA==","invalid","192.0.2.1 ssh-ed25519 YmFk"]:
                known.write_text(line)
                with self.assertRaisesRegex(p.TerminalError,"pin"):
                    p._pin(node,self.tmp)
            known.write_text("192.0.2.1 ssh-ed25519 dGVzdA==")
            self.assertEqual(Path(p._pin(node,self.tmp)).read_text(),known.read_text())

    def test_split_secrets_and_ansi(self):
        lines = []
        output = live.Output(lambda kind,text: lines.append(text))
        output.write(b"\x1b[32mOK\x1b[0m\r\npass")
        output.write(b"word=example123\n-----BEGIN PRIVATE KEY-----\n")
        output.write(b"test456\n-----END PRIVATE KEY-----\nend")
        text = output.result(0)["output"]
        for val in ("OK", "end"):
            self.assertIn(val, text)
        for bad in ("example123","test456","PRIVATE","\x1b"):
            self.assertNotIn(bad, text+str(lines))

    def test_expired_supervision(self):
        job = live.Job(b"x", lambda:True,"k3","","k3",store.load_config())
        job.seen -= live.HEARTBEAT + 1
        with self.assertRaisesRegex(p.TerminalError, "timeout"):
            job.check(True)
