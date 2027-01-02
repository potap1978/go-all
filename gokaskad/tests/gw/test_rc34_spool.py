"""Optional webhook spool persists per-recipient progress without binding a future subscriber."""
import json
import os
from pathlib import Path
from unittest.mock import patch

from kaskad import snapshot, util
from kaskad.notify import webhooks, worker
from tests.helpers import RootCase


EVENT = "quota.exceeded"
SECRET = "synthetic-one-0000"
PAYLOAD = {"quota": 9}


class WebhookSpoolTest(RootCase):
    def setUp(self):
        super().setUp()
        snapshot.forget()
        self.addCleanup(snapshot.forget)
        self.first = self.subscribe("one")
        guard = patch.object(webhooks, "deliver_one", return_value={"ok": True, "status": 204})
        self.send = guard.start()
        self.addCleanup(guard.stop)

    def subscribe(self, name):
        return webhooks.create_webhook({
            "kind": "https", "url": "https://%s.example/private" % name,
            "events": [EVENT], "secret": SECRET,
        })["webhook"]["id"]

    def test_partial_fanout_recovery_uses_same_delivery_id_once(self):
        self.subscribe("two")
        path = Path(worker.spool_write(EVENT, PAYLOAD))
        self.assertEqual(0o600, path.stat().st_mode & 0o777)
        for text in (SECRET, ".example", "/private"):
            self.assertNotIn(text, path.read_text())
        self.send.side_effect = [{"ok": True}, {"ok": False, "status": 503}, {"ok": True}]
        self.assertEqual(0, worker.drain_spool())
        self.assertEqual(1, len(json.loads(path.read_text())["pending"]))
        self.subscribe("later")
        self.assertEqual(1, worker.drain_spool())
        self.assertFalse(path.exists())
        first, failed, recovered = self.send.call_args_list
        self.assertNotEqual(first[0][0]["id"], failed[0][0]["id"])
        self.assertNotEqual(first[1]["event_id"], failed[1]["event_id"])
        self.assertEqual(failed, recovered)

    def test_old_revision_and_unbound_files_never_go_to_new_subscribers(self):
        old = Path(worker.spool_write(EVENT, PAYLOAD))
        legacy = old.with_name("legacy.json")
        legacy.write_text(json.dumps({"event": EVENT, "data": PAYLOAD}))
        corrupt = old.with_name("corrupt.json")
        corrupt.write_text("{")
        webhooks.update_webhook(self.first, {"kind": "ntfy", "url": "https://replacement.example/topic"})
        with patch.object(webhooks, "matching_webhooks", return_value=[]):
            unbound = Path(worker.spool_write(EVENT, PAYLOAD))
        fresh = Path(worker.spool_write(EVENT, PAYLOAD))
        self.assertEqual(1, worker.drain_spool(limit=1))
        self.assertFalse(fresh.exists())
        self.assertEqual(0, worker.drain_spool())
        for path in (old, legacy, corrupt, unbound):
            self.assertTrue(path.exists())
        self.assertEqual(1, self.send.call_count)
        self.assertEqual("ntfy", self.send.call_args[0][0]["kind"])

    def test_permanent_failure_kept_but_not_resent(self):
        path = Path(worker.spool_write(EVENT, PAYLOAD))
        self.send.return_value = {"ok": False, "status": 403}
        self.assertEqual(0, worker.drain_spool())
        self.assertEqual(0, worker.drain_spool())
        self.assertEqual(1, self.send.call_count)
        self.assertEqual(1, len(json.loads(path.read_text())["failed"]))

    def test_failed_checkpoint_does_not_lose_the_only_copy(self):
        path = Path(worker.spool_write(EVENT, PAYLOAD))
        original = path.read_bytes()
        with patch.object(util, "atomic_write", side_effect=OSError("checkpoint failed")):
            self.assertEqual(0, worker.drain_spool())
        self.assertEqual(original, path.read_bytes())
        self.assertEqual(1, worker.drain_spool())
        self.assertEqual(self.send.call_args_list[0], self.send.call_args_list[1])

    def test_acknowledged_targets_not_replayed_if_unlink_fails(self):
        path = Path(worker.spool_write(EVENT, PAYLOAD))
        with patch.object(os, "unlink", side_effect=OSError("unlink failed")):
            self.assertEqual(0, worker.drain_spool())
        self.assertTrue(path.exists())
        self.assertEqual(1, worker.drain_spool())
        self.assertFalse(path.exists())
        self.assertEqual(1, self.send.call_count)

    def test_drain_lock_and_delivery_exception(self):
        path = Path(worker.spool_write(EVENT, PAYLOAD))
        concurrent = []
        def nested(*args, **kwargs):
            if not concurrent:
                concurrent.append(None)
                concurrent[0] = worker.drain_spool()
            raise RuntimeError("temporary interruption")
        self.send.side_effect = nested
        self.assertEqual(0, worker.drain_spool())
        self.assertEqual([0], concurrent)
        self.assertTrue(path.exists())
        self.send.side_effect = None
        self.assertEqual(1, worker.drain_spool())
        self.assertEqual(2, self.send.call_count)

    def test_retry_at_head_does_not_starve_fresh_events(self):
        retry = Path(worker.spool_write(EVENT, PAYLOAD))
        fresh = Path(worker.spool_write(EVENT, PAYLOAD))
        os.utime(retry, (1, 1))
        os.utime(fresh, (2, 2))
        self.send.side_effect = [{"ok": False, "status": 429}, {"ok": True}]
        self.assertEqual(0, worker.drain_spool(limit=0))
        self.send.assert_not_called()
        self.assertEqual(0, worker.drain_spool(limit=1))
        self.assertEqual(1, worker.drain_spool(limit=1))
        self.assertTrue(retry.exists())
        self.assertFalse(fresh.exists())
