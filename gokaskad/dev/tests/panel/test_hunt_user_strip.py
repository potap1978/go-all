"""HUNT-user 15.11 U-4 (k3/handoff/HUNT-user-2026-11-15.md): «Обзор» said «Ни один выход не работает» for 27 h while
the 30-day strip coloured those days «ровно». A day the devices of «Основная» had no working exit (its last step,
``group_last_step`` … ``group_restored`` of the feed) is «сбой»: red, «Нет рабочего выхода N мин за сутки», with its
window on the day page. The collector stores the events of the feed under the key of their words
(«gw_live.event.node_offline», collect._published) — by the bare kind the strip never counted an outage of the node
either."""

import json
import os
import time

from kaskad import paths, snapshot, tz
from kaskad.gw import live
from kaskad.bench import hostscore as HS
from kaskad.gw import metrics
from kaskad.i18n import use_lang
from tests.panel.test_panel_score import DAY, SPEC
from tests.panel.test_panel_score_rules import UTC, H, ProbeCase

FEED = "gw_live.event."


class NoExitDayTest(ProbeCase):
    def day(self, back=3):
        day = tz.day(self.now - back * DAY, UTC)
        start, end = HS.day_span(day, UTC)
        self.ping(range(start, end, H))
        return day, start, end

    def events(self, *evs):
        w = metrics.open_writer()
        try:
            for ts, key, args in evs:
                w.add_event(ts, key, None, args)
        finally:
            w.close()

    def entry(self, day):
        doc = HS.score_doc(SPEC, self.now, UTC)
        return next(d for d in doc["days"] if d["day"] == day)

    def test_a_day_without_an_exit_is_red(self):
        day, start, _ = self.day()
        self.events((start + 3 * H, FEED + "group_last_step", {"group": "main", "step": "block", "devices": 2}),
                    (start + 5 * H, FEED + "group_restored", {"group": "main", "after_s": 2 * H}))
        with use_lang("ru"):
            e = self.entry(day)
            doc = HS.day_doc(SPEC, day, self.now, UTC)
        self.assertEqual((e["color"], e["reason"]["code"]), ("red", "no_exit"), e)
        self.assertEqual(e["reason"]["msg"], "Нет рабочего выхода 120 мин за сутки")
        self.assertEqual(doc["reason"]["window"], {"from": "03:00", "to": "05:00"})

    def live(self, step, no_exit=None):
        os.makedirs(os.path.dirname(paths.live_json()), exist_ok=True)
        with open(paths.live_json(), "w", encoding="utf-8") as f:
            json.dump({"v": live.V, "ts": time.time(), "no_exit": no_exit or {},
                       "groups": {"main": {"last_step": step, "since": None}}}, f)
        snapshot.forget()
        HS.reset()

    def test_still_without_an_exit(self):
        """The last step not restored yet and the collector says a device of «Основная» is still on it: up to now —
        the day after is red too (a day of no rows stays «нет данных»)."""
        self.day(back=1)
        day, start, _ = self.day(back=2)
        self.events((start + 20 * H, FEED + "group_last_step", {"group": "main", "step": "direct", "devices": 1}))
        self.live("direct", {"d-1": {"step": "last_direct", "group": "main", "since": start + 20 * H}})
        self.assertEqual(self.entry(day)["reason"]["code"], "no_exit")
        self.assertEqual(self.entry(tz.day(self.now - DAY, UTC))["reason"]["code"], "no_exit")

    def test_the_last_step_with_no_device_left(self):
        """REV-26-user С-1: the devices moved away from «Основная» (as the panel advises), it stays on its last step
        with none — no group_restored comes. No device without an exit: no day red «Нет рабочего выхода 1 440 мин»."""
        self.day(back=1)
        day, start, _ = self.day(back=2)
        self.events((start + 20 * H, FEED + "group_last_step", {"group": "main", "step": "block", "devices": 2}))
        self.live("block")
        self.assertEqual(self.entry(tz.day(self.now - DAY, UTC))["color"], "green")
        self.assertEqual(self.entry(day)["color"], "green")
        # a device of another group with no exit is not «Основная»
        self.live("block", {"d-2": {"step": "last_block", "group": "g-1a1a1a", "since": start}})
        self.assertEqual(self.entry(tz.day(self.now - DAY, UTC))["color"], "green")

    def test_a_last_step_older_than_the_rows_read(self):
        """Its group_last_step fell out of the rows read: the collector's ``since`` of the device starts the span."""
        self.day(back=1)
        day, start, _ = self.day(back=2)
        self.live("block", {"d-1": {"step": "last_block", "group": "main", "since": start + 22 * H}})
        e = self.entry(day)
        self.assertEqual((e["color"], e["reason"]["code"], e["reason"]["args"]["min"]), ("red", "no_exit", 120), e)
        self.assertEqual(self.entry(tz.day(self.now - DAY, UTC))["reason"]["code"], "no_exit")

    def test_an_open_step_the_collector_does_not_confirm(self):
        """Its group_restored was lost (a reinstall forgot pins.json): «Основная» works now — no day is red on a guess."""
        self.day(back=1)
        day, start, _ = self.day(back=2)
        self.events((start + 20 * H, FEED + "group_last_step", {"group": "main", "step": "block", "devices": 1}))
        self.live(None)
        self.assertEqual(self.entry(day)["color"], "green")
        self.assertEqual(self.entry(tz.day(self.now - DAY, UTC))["color"], "green")

    def test_a_restored_without_its_start(self):
        """The last step began before the rows read: its ``after_s`` tells when."""
        day, start, _ = self.day()
        self.events((start + 2 * H, FEED + "group_restored", {"group": "main", "after_s": 90 * 60}))
        self.assertEqual(self.entry(day)["reason"]["args"]["min"], 90)

    def test_other_groups_and_short_steps_do_not_colour(self):
        """Another group (it may be deleted: no restored ever) — not the node's day; 4 min of «Основная» — not a
        failure (the threshold of «Без сети»)."""
        day, start, _ = self.day()
        self.events((start + H, FEED + "group_last_step", {"group": "g-1a1a1a", "step": "block", "devices": 1}),
                    (start + 3 * H, FEED + "group_last_step", {"group": "main", "step": "block", "devices": 1}),
                    (start + 3 * H + 240, FEED + "group_restored", {"group": "main", "after_s": 240}))
        self.assertEqual(self.entry(day)["color"], "green")

    def test_the_node_offline_of_the_feed_counts(self):
        """The key the collector writes: «Без сети» — red (the bare kind of the tests before is read too)."""
        day, start, _ = self.day()
        self.events((start + 3 * H, FEED + "node_offline", {"since": start + 3 * H}),
                    (start + 4 * H, FEED + "node_online", {"since": start + 3 * H, "until": start + 4 * H}))
        e = self.entry(day)
        self.assertEqual((e["color"], e["reason"]["code"], e["reason"]["args"]["min"]), ("red", "offline", 60))
