"""A change of outbound source can precede the next tick of the collector."""

import json
import os
import time
from unittest.mock import patch

from kaskad import snapshot, util
from kaskad.gw import exits, latency, live, xray
from kaskad.panel import ai_api
from tests.panel.test_panel_policy import PolicyCase


class ExitDialChange(PolicyCase):
    def test_source_change_invalidates_http_cache_and_suggestions(self):
        def change(address):
            outbound = dict(entry["outbound"], tag=exits.tag(self.vid), sendThrough=address)
            util.atomic_write(path, json.dumps({"outbounds": [outbound]}), 0o600)

        def row():
            doc = self.ok("GET", "/api/gw/exits")
            return next(r for r in doc["exits"] if r["id"] == self.vid)

        entry = next(e for e in exits.pool(None) if e["id"] == self.vid)
        path = xray.config_path()
        self.assertTrue(os.path.abspath(path).startswith(self.path("/").rstrip("/") + "/"))
        change("192.0.2.10")
        target = latency.identity(entry)
        self.assertTrue(target)
        now = int(time.time())
        snap = exits.load_snapshot()
        snap["at"] = now
        snap["exits"][self.vid].update(
            state="ok", reasons=[], alive=True, tcp_target=target, norm_tcp=[188],
            latency={"target": target, "tcp_ms": 185, "tcp_ts": now},
            h_win={"tcp": {"ts": now, "ms": 185, "samples": [185]}})
        exits.save_snapshot(snap)
        snapshot.forget()
        with patch.object(live, "read", return_value=({}, 1)):
            self.assertEqual(row()["tcp_ms"], 185)
            before = self.call("GET", "/api/gw/exits/fp")
            self.assertIn("TCP", ai_api._build_smart_chips("en")[0]["label"])
            # No snapshot.forget() here. A config written by another process must invalidate the data.
            change("192.0.2.111")
            after = self.call("GET", "/api/gw/exits/fp", headers={"If-None-Match": before.headers["etag"]})
            self.assertEqual(after.status, 200)
            self.assertNotEqual(before.json()["parts"]["exits"], after.json()["parts"]["exits"])
            current = row()
            self.assertIsNone(current["tcp_ms"])
            self.assertIsNone(current["rtt_rank_ms"])
            self.assertNotIn("TCP", ai_api._build_smart_chips("en")[0]["label"])
