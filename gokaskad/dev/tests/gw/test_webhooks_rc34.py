"""RC-34 outbound delivery and token expiry regressions. All state is temporary."""
import json
import queue
import socket
import threading
from types import SimpleNamespace
from unittest.mock import patch

from kaskad import secrets, snapshot
from kaskad.errors import KaskadError
from kaskad.notify import webhooks, worker
from kaskad.panel import apiv1
from tests.helpers import RootCase


EVENT = "quota.exceeded"
OLD = "synthetic-one-0000"
NEW = "synthetic-two-0000"


class WebhookBindingTest(RootCase):
    def setUp(self):
        super().setUp()
        snapshot.forget()
        self.addCleanup(snapshot.forget)
        # Run the real worker loop on a private queue with a sentinel, no timing races.
        self.jobs = queue.Queue()
        for guard in (
            patch.object(worker, "_QUEUE", self.jobs),
            patch.object(worker, "_STOP", threading.Event()),
            patch.object(worker, "_ensure_started"),
            patch.object(worker, "RETRY_DELAY_S", 0),
            patch.object(socket, "getaddrinfo", side_effect=AssertionError("unexpected DNS")),
            patch.object(socket.socket, "connect", side_effect=AssertionError("unexpected socket")),
            patch.object(webhooks, "resolve_pinned_target", return_value=(socket.AF_INET, "192.0.2.2", 443)),
        ):
            guard.start()
            self.addCleanup(guard.stop)
        self.calls = []
        self.before_retry = None
        self.wid = webhooks.create_webhook({
            "kind": "https", "url": "https://one.example/feed", "events": [EVENT], "secret": OLD,
        })["webhook"]["id"]

    def test_full_queue_rejects_entire_fanout_before_retry(self):
        second = webhooks.create_webhook({
            "kind": "https", "url": "https://two.example/feed", "events": [EVENT], "secret": NEW,
        })["webhook"]["id"]
        self.jobs.maxsize = 2
        self.jobs.put("busy")
        self.assertEqual(webhooks.emit(EVENT, {}, conn_factory=self.connection), [])
        self.assertEqual(self.jobs.qsize(), 1)
        self.assertEqual(self.jobs.get_nowait(), "busy")
        self.jobs.task_done()
        self.assertCountEqual(webhooks.emit(EVENT, {}, conn_factory=self.connection), [self.wid, second])
        self.jobs.maxsize = 0
        self.drain()
        self.assertCountEqual([entry[0] for entry in self.calls], ["one.example", "two.example"])

    def connection(self, host, *args, **kwargs):
        def request(method, path, body, headers):
            self.calls.append((host, path, body, headers))

        def response():
            status = 200
            if self.before_retry:
                change, self.before_retry = self.before_retry, None
                change()
                status = 503
            return SimpleNamespace(status=status, read=lambda n: b"")

        return SimpleNamespace(request=request, getresponse=response, close=lambda: None)

    def enqueue(self):
        self.assertEqual(webhooks.emit(EVENT, {}, conn_factory=self.connection), [self.wid])

    def drain(self):
        self.jobs.put(None)
        worker._worker_loop()
        self.assertTrue(worker.flush(timeout=0))

    def test_retry_preserves_id_in_body_and_both_headers(self):
        self.before_retry = lambda: None
        self.enqueue()
        self.drain()
        self.assertEqual(len(self.calls), 2)
        event_id = self.calls[0][3]["X-Kaskad-Delivery"]
        self.assertTrue(event_id)
        for host, path, body, headers in self.calls:
            self.assertEqual((host, path), ("one.example", "/feed"))
            self.assertEqual(json.loads(body)["id"], event_id)
            self.assertEqual(headers["X-Kaskad-Delivery"], event_id)
            self.assertEqual(headers["webhook-id"], event_id)
            ts = headers["webhook-timestamp"]
            self.assertTrue(webhooks.verify_signature(
                OLD, body, ts, headers["webhook-signature"], event_id=event_id, now=int(ts)))
        self.assertEqual(webhooks.get_webhook(self.wid)["last_status"], 200)
        self.enqueue()
        self.drain()
        self.assertNotEqual(self.calls[-1][3]["X-Kaskad-Delivery"], event_id)

    def test_change_to_ntfy_never_reuses_signing_key(self):
        view = webhooks.update_webhook(self.wid, {"kind": "ntfy", "url": "https://two.example/new"})
        self.assertFalse(view["has_secret"])
        self.assertNotIn(OLD, secrets.load().values())
        self.enqueue()
        self.drain()
        self.assertEqual(len(self.calls), 1)
        host, path, _, headers = self.calls[0]
        self.assertEqual((host, path), ("two.example", "/new"))
        self.assertNotIn("Authorization", headers)
        self.assertNotIn("X-Kaskad-Signature", headers)

    def test_https_url_change_requires_explicit_key_even_on_same_host(self):
        with self.assertRaises(webhooks.ValidationError):
            webhooks.update_webhook(self.wid, {"url": "https://one.example/other"})
        self.assertEqual(webhooks.get_webhook(self.wid)["url"], "https://one.example/feed")
        self.assertIn(OLD, secrets.load().values())

    def test_new_receiver_gets_only_fresh_events_and_its_own_key(self):
        webhooks.update_webhook(self.wid, {"kind": "ntfy", "secret": OLD})
        self.before_retry = lambda: webhooks.update_webhook(
            self.wid, {"url": "https://two.example/new", "secret": NEW})
        self.enqueue()
        self.drain()
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(self.calls[0][0], "one.example")
        self.assertEqual(self.calls[0][3]["Authorization"], "Bearer " + OLD)
        view = webhooks.get_webhook(self.wid)
        self.assertEqual(view["url"], "https://two.example/new")
        self.assertIsNone(view["last_status"])  # The old 503 must not contaminate this revision.
        self.assertIsNone(view["last_error"])
        self.assertNotIn(OLD, secrets.load().values())
        self.enqueue()
        self.drain()
        self.assertEqual(len(self.calls), 2)
        self.assertEqual(self.calls[1][:2], ("two.example", "/new"))
        self.assertEqual(self.calls[1][3]["Authorization"], "Bearer " + NEW)

    def test_deleted_receiver_is_not_retried(self):
        self.before_retry = lambda: webhooks.delete_webhook(self.wid)
        self.enqueue()
        self.drain()
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(webhooks.list_webhooks(), [])
        self.assertNotIn(OLD, secrets.load().values())

    def test_key_rotation_cancels_retry_even_when_url_is_unchanged(self):
        self.before_retry = lambda: webhooks.update_webhook(self.wid, {"secret": NEW})
        self.enqueue()
        self.drain()
        self.assertEqual(len(self.calls), 1)
        self.assertIn(NEW, secrets.load().values())
        self.assertNotIn(OLD, secrets.load().values())

    def test_queued_delivery_is_discarded_after_subscription_change(self):
        for change in ({"enabled": False}, {"events": ["access.expired"]}):
            with self.subTest(change=change):
                self.enqueue()
                webhooks.update_webhook(self.wid, change)
                self.drain()
                self.assertEqual(self.calls, [])
                self.assertEqual(webhooks.emit(EVENT, {}, conn_factory=self.connection), [])
                webhooks.update_webhook(self.wid, {"enabled": True, "events": [EVENT]})

    def test_interrupted_update_does_not_bind_new_secret_to_old_url(self):
        webhooks.update_webhook(self.wid, {"kind": "ntfy", "secret": OLD})
        with patch.object(webhooks, "_save_direct", side_effect=OSError("synthetic disk error")):
            with self.assertRaises(OSError):
                webhooks.update_webhook(self.wid, {"url": "https://two.example/new", "secret": NEW})
        self.enqueue()
        self.drain()
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(self.calls[0][0], "one.example")
        self.assertEqual(self.calls[0][3]["Authorization"], "Bearer " + OLD)
        webhooks.delete_webhook(self.wid)
        self.assertFalse(secrets.load())


class TokenExpiryTest(RootCase):
    def issue(self, **expiry):
        return apiv1.create_token(
            {"name": "sample", "scopes": ["health:read"], **expiry},
            now=1800000000)["item"]

    def test_invalid_days_never_issue_a_token(self):
        for days in (None, -1, "-1", -0.5, 0.5, 1.0, "1.5", 3651, False, True):
            with self.subTest(days=days), self.assertRaises(apiv1.ValidationError):
                self.issue(expires_days=days)
        self.assertEqual(apiv1._load_direct()["tokens"], [])

    def test_invalid_absolute_expiry_never_issues_a_token(self):
        for value in (-1, 0.5, 1800000000.5, "0.5", False, True):
            with self.subTest(value=value), self.assertRaises(KaskadError):
                self.issue(expires_at=value)
        self.assertEqual(apiv1._load_direct()["tokens"], [])

    def test_explicit_zero_and_valid_day_boundaries(self):
        for days in (0, "0", 1, "3650"):
            with self.subTest(days=days):
                expected = 1800000000 + int(days) * 86400 if int(days) else None
                self.assertEqual(self.issue(expires_days=days)["expires_at"], expected)
        self.assertEqual(self.issue(expires_at=1800000060)["expires_at"], 1800000060)
