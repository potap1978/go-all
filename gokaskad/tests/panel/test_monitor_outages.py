"""An unmatched event in metrics.db must not keep the daily monitor red forever."""

import json
import os

from kaskad import paths, snapshot, tz
from kaskad.bench import hostscore as HS
from kaskad.gw import live, metrics
from tests.panel.test_panel_score import DAY, SPEC
from tests.panel.test_panel_score_rules import UTC, H, ProbeCase


class MonitorOutagesTest(ProbeCase):
    def setUp(self):
        super().setUp()
        self.mid = self.now // DAY * DAY - DAY
        self.now = self.mid + 15 * H + 14 * 60 + 55
        self.today = tz.day(self.now, UTC)
        self.ping(range(self.mid, self.now, H))

    def record(self, *events):
        w = metrics.open_writer()
        try:
            for ts, kind, args in events:
                w.add_event(ts, "gw_live.event." + kind, None, args)
        finally:
            w.close()

    def tick(self, offline, age=2, events=()):
        doc = {"v": live.V, "ts": self.now - age, "policy": {"node_offline": offline}, "events": list(events)}
        os.makedirs(os.path.dirname(paths.live_json()), exist_ok=True)
        with open(paths.live_json(), "w", encoding="utf-8") as f:
            json.dump(doc, f)
        snapshot.forget()

    def day(self):
        return HS.day_doc(SPEC, self.today, self.now, UTC)

    def test_previous_boot_cannot_mark_all_915_minutes_offline(self):
        self.record((self.mid - 150, "node_offline", {"since": self.mid - 150}))
        self.tick(False)
        day = self.day()
        score = HS.score_doc(SPEC, self.now, UTC)
        entry = next(d for d in score["days"] if d["day"] == self.today)
        self.assertEqual(day["metrics"]["offline_min"], 0)
        self.assertEqual((day["color"], entry["color"]), ("green", "green"))
        self.assertNotEqual((day.get("reason") or {}).get("code"), "offline")
        for key in ("offline_min_24h", "offline_min_7d"):
            self.assertEqual(score["stab"][key], 0)

    def test_real_interruption_while_online_and_second_interruption_in_progress(self):
        a, b = self.mid + H, self.now - 600
        self.record((self.mid - H, "node_offline", {}), (a, "node_offline", {"since": a}),
                    (a + 420, "node_online", {"since": a, "until": a + 420}),
                    (b, "node_offline", {"since": b}))
        self.tick(False)
        self.assertEqual(self.day()["metrics"]["offline_min"], 7)
        self.tick(True)
        day = self.day()
        self.assertEqual(day["metrics"]["offline_min"], 17)
        self.assertEqual(day["reason"]["window"], {"from": "15:04", "to": "15:14"})
        self.assertEqual(day["reason"]["code"], "offline")

    def test_missing_snapshot_and_stopped_collector_do_not_extend_the_gap(self):
        self.record((self.mid, "node_offline", {}))
        self.assertEqual(self.day()["metrics"]["offline_min"], 0)
        self.tick(True, age=self.now - self.mid - 420)
        self.assertEqual(self.day()["metrics"]["offline_min"], 7)
        self.tick(True, age=self.now - self.mid + H)
        self.assertEqual(self.day()["metrics"]["offline_min"], 0)

    def test_lost_recovery_in_db_is_still_in_collector_feed(self):
        self.record((self.mid, "node_offline", {}))
        self.tick(False, events=[{"ts": self.mid + 620, "kind": "node_online",
                                  "args": {"since": self.mid, "until": self.mid + 600, "restart": True}}])
        self.assertEqual(self.day()["metrics"]["offline_min"], 10)

    def test_new_outage_in_live_feed_after_an_old_open_event(self):
        self.record((self.mid - DAY, "node_offline", {}))
        self.tick(True, events=[{"ts": self.now - 600, "kind": "node_offline", "args": {"since": self.now - 600}}])
        self.assertEqual(self.day()["metrics"]["offline_min"], 10)

    def test_confirmed_outage_crosses_midnight(self):
        self.record((self.mid - 3600, "node_offline", {}))
        self.tick(True)
        day = self.day()
        self.assertEqual(day["metrics"]["offline_min"], 915)
        self.assertEqual(day["reason"]["window"], {"from": "00:00", "to": "15:14"})

    def test_new_recovery_does_not_close_an_unrelated_old_gap(self):
        start = self.mid + H
        self.record((self.mid - DAY, "node_offline", {}),
                    (start + 360, "node_online", {"since": start, "until": start + 360}))
        self.tick(False, events=[{"ts": start + 390, "kind": "node_online",
                                  "args": {"since": start, "until": start + 360}}])
        self.assertEqual(self.day()["metrics"]["offline_min"], 6)

    def test_no_snapshot_does_not_erase_a_completed_outage(self):
        a = self.mid + H
        self.record((a, "node_offline", {}), (a + 600, "node_online", {}),
                    (a + H, "node_offline", {}))
        self.assertEqual(self.day()["metrics"]["offline_min"], 10)
        self.tick(True, age=-DAY)
        self.assertEqual(self.day()["metrics"]["offline_min"], 10)
