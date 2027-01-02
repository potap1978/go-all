"""FIND-scheme 14.11 F4: «с ЧЧ:ММ» of a group on its last step outlives a restart of the collector.

``last_since`` lived only in the memory of the collector: after an update or a reboot the first tick took its own time —
the panel and ``kaskad gw groups`` said «с <restart>» and the feed told «последний шаг» once more. Now pins.json keeps
it next to ``last_step``; a file of an earlier version (without it) — since when the group's exits are down (2h,
3.3.7.25), not the update moment."""

import json

from kaskad.gw import collect, live, pins
from tests.gw.test_collect_s1 import S1World


class LastSinceRestartTest(S1World):
    def all_dead(self):
        self.w.leg(2, probe=False)
        self.w.curl.observatory = {"gx-" + self.vid: False}
        for _ in range(15):
            self.round(5)

    def live(self):
        return json.loads(self.read("/run/kaskad/live.json"))

    def steps(self):
        return [e for e in self.live()["events"] if e["kind"] == "group_last_step"]

    def test_since_and_the_feed_survive_a_restart(self):
        for _ in range(3):
            self.round()
        self.all_dead()
        g = self.live()["groups"]["main"]
        self.assertEqual(g["last_step"], "block")
        since = g["since"]
        self.assertIsNotNone(since)
        self.assertEqual(len(self.steps()), 1)
        self.assertEqual(pins.read()["groups"]["main"].get("last_since"), since)
        collect.MEM.reset()                                   # a restart of the collector process (an update)
        for _ in range(3):
            self.round(60)
        g = self.live()["groups"]["main"]
        self.assertEqual((g["last_step"], g["since"]), ("block", since))
        self.assertEqual(len(self.steps()), 1)                 # the feed does not say it again

    def test_a_file_without_it_takes_the_time_the_exits_went_down(self):
        """2h (stand 3.3.7.23): a pins.json of 3.3.7.22 (no ``last_since``) — the first tick of 3.3.7.23 stamped the
        update moment (CLI «последний шаг с 23:35», the panel «все выходы недоступны с 14.11, 11:39»). Now it takes
        when the group's last exit went down (the panel's rule); once set, later ticks and restarts keep it."""
        for _ in range(3):
            self.round()
        self.all_dead()
        since = self.live()["groups"]["main"]["since"]
        doc = pins.read()
        doc["groups"]["main"].pop("last_since", None)
        pins._write(pins.paths.pins_json(), doc)
        collect.MEM.reset()
        self.round(600)                                       # the update: 10 min later
        g = self.live()["groups"]["main"]
        self.assertEqual((g["last_step"], g["since"]), ("block", since))
        self.assertLess(g["since"], int(self.now) - 500)
        for _ in range(2):                                    # idempotent: later ticks and a restart change nothing
            self.round(60)
        collect.MEM.reset()
        self.round(60)
        self.assertEqual(self.live()["groups"]["main"]["since"], since)
        self.assertEqual(pins.read()["groups"]["main"]["last_since"], since)

    def test_an_update_tells_the_feed_and_the_bot_nothing_again(self):
        """HUNT-code 15.11 F1: the same file of 3.3.7.22, the update long after the feed told the step (its window of
        15 min is over, so nothing holds a repeat back): the first tick told «все выходы недоступны» again — a new line
        of the feed and the bot's 🚫."""
        for _ in range(3):
            self.round()
        self.all_dead()
        self.assertEqual(len(self.steps()), 1)
        doc = pins.read()
        doc["groups"]["main"].pop("last_since", None)
        pins._write(pins.paths.pins_json(), doc)
        collect.MEM.reset()
        self.round(live.EVENT_QUIET + 60)
        self.assertEqual(self.live()["groups"]["main"]["last_step"], "block")
        self.assertEqual(len(self.steps()), 1)
        for _ in range(3):
            self.round(60)
        self.assertEqual(len(self.steps()), 1)

    def test_back_on_an_exit_drops_it(self):
        for _ in range(3):
            self.round()
        self.all_dead()
        self.w.leg(2)
        self.w.curl.observatory = {"gx-" + self.vid: True}
        for _ in range(15):
            self.round(5)
        self.assertIsNone(self.live()["groups"]["main"]["last_step"])
        self.assertNotIn("last_since", pins.read()["groups"]["main"])

    def test_memory_without_the_group_or_its_time_does_not_tell_it_again(self):
        """HUNT-code 15.11 №4: ``_prev_decision`` took ``last_since`` from memory for every group of pins.json — a group
        memory does not have (or has without the time: the tick that put it on its last step wrote pins.json and
        failed before ``MEM.decision``) read None, and the feed told «последний шаг» again. The file's time stays."""
        for _ in range(3):
            self.round()
        self.all_dead()
        since = self.live()["groups"]["main"]["since"]
        self.assertEqual(len(self.steps()), 1)
        def told(out):
            return [e for e in (out.get("exits") or {}).get("events") or [] if e["kind"] == "group_last_step"]
        self.assertTrue(told({"exits": {"events": [{"kind": "group_last_step"}]}}))
        collect.MEM.decision["groups"].pop("main")            # memory without the group, the file has it
        self.assertEqual(told(self.round(60)), [])
        self.assertEqual(self.live()["groups"]["main"]["since"], since)
        collect.MEM.decision["groups"]["main"]["last_since"] = None     # memory of the tick before the fall
        self.assertEqual(told(self.round(60)), [])
        self.assertEqual(len(self.steps()), 1)
        self.assertEqual(self.live()["groups"]["main"]["since"], since)
        self.assertEqual(pins.read()["groups"]["main"]["last_since"], since)
