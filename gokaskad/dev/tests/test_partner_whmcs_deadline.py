"""Offline CDP event ordering and deadline tests. No Chrome, sockets or real timeouts."""
import contextlib
import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from urllib.parse import urlencode

from kaskad.exit_providers import browser as b, whmcs_order as w


class TestOrderDeadline(unittest.TestCase):
    def setUp(self):
        stack = contextlib.ExitStack()
        self.addCleanup(stack.close)
        self.home = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        self.gate = w._Gate(self.home, "adminvps", "home", None)
        self.gate._exchange = lambda *args: (200, {}, b"")
        self.now = 0
        stack.enter_context(patch.object(w.time, "monotonic", lambda: self.now))
        stack.enter_context(patch.object(b._Pipe, "over_budget", return_value=False))
        stack.enter_context(patch.object(b, "_connect", side_effect=AssertionError("offline")))
        def idle(seconds):
            self.now += seconds
            return []
        selector = stack.enter_context(patch.object(b.selectors, "DefaultSelector"))
        selector.return_value.__enter__.return_value.select.side_effect = idle
        send = stack.enter_context(open(os.devnull, "wb"))
        self.chrome = (send.fileno(), -1, SimpleNamespace(poll=lambda: None))
        self.pipe = w._OrderPipe(*self.chrome, self.gate, 1800)
        self.name = "k3-0123456789ab.example.com"
        self.order = w._Order(self.pipe, self.name)

    def feed(self, pipe, path, *messages, form=None):
        pipe.session = "fixture"
        req = dict(url=pipe.gate.origin + path, method="GET")
        if form:
            req.update(method="POST", postData=urlencode(form))
        paused = dict(method="Fetch.requestPaused", params=dict(requestId="doc", resourceType="Document", request=req))
        for msg in (paused, *messages):
            pipe.buf.extend(json.dumps(dict(sessionId="fixture", **msg)).encode() + b"\0")

    def test_load_before_navigate_reply_is_preserved(self):
        self.feed(self.pipe, w._ROOT, dict(method="Page.loadEventFired"), dict(id=1, result={}))
        self.order._visit(w._ROOT)
        self.assertEqual((self.now, self.pipe.deadline, self.pipe.documents), (0, 1800, 1))

    def test_missing_load_does_not_consume_provisioning_time(self):
        self.feed(self.pipe, w._ROOT, dict(id=1, result={}), dict(method="Page.frameStoppedLoading"))
        with self.assertRaisesRegex(b._Stop, "^timeout$"):
            self.order._visit(w._ROOT)
        self.assertEqual((self.now, self.pipe.deadline), (b._TIMEOUT, 1800))

    def test_silent_command_and_shorter_global_limit(self):
        for limit in (1800, 2):
            self.now, self.pipe.deadline = 0, limit
            with self.assertRaisesRegex(b._Stop, "^timeout$"):
                self.pipe.call("Page.enable")
            self.assertEqual((self.now, self.pipe.deadline), (min(b._TIMEOUT, limit), limit))

    def test_timeout_after_checkout_never_repeats_or_confirms_it(self):
        submitted = []
        def execute(order, *_):
            gate = order.gate
            gate.approved = gate.configured = True
            def exchange(path, method, *_):
                submitted.append((path, method))
                gate.committed = True
                return 200, {}, b""
            gate._exchange = exchange
            form = w._purchase("a" * 32)
            self.feed(order.pipe, w._CHECKOUT, dict(id=1, result=dict(result=dict(value=True))), form=form)
            order._visit(w._CHECKOUT, form)
        with patch.object(os, "geteuid", return_value=1000), \
                patch.object(w.pwd, "getpwuid", return_value=SimpleNamespace(pw_dir=str(self.home))), \
                patch.object(b, "_locked", return_value=contextlib.nullcontext(self.home)), \
                patch.object(b, "_slot", return_value=contextlib.nullcontext()), \
                patch.object(b, "_chrome", return_value=contextlib.nullcontext(self.chrome)), \
                patch.object(w._Gate, "verified", return_value=True), patch.object(w._Order, "execute", execute):
            with self.assertRaisesRegex(b._Stop, "^unverified$"):
                w.run("adminvps", "home", self.name, None, None, None)
        self.assertEqual(submitted, [(w._CHECKOUT, "POST")])
        self.assertEqual(self.now, b._TIMEOUT)
