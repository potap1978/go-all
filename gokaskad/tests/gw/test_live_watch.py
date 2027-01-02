"""q27 part 2: smartwatch-friendly concise headers in kaskad.gw.live.watch_header."""

import unittest
from unittest import mock

from kaskad.gw import live, policy as gw_policy
from tests.helpers import RootCase


class WatchHeaderTest(unittest.TestCase):
    def test_all_major_event_kinds_fit_watch_budget_in_ru_and_en(self):
        events = [
            {"kind": "exit_dead", "key": "gw_live.event.exit_dead", "args": {"name": "Finland-1"}},
            {"kind": "exit_alive", "key": "gw_live.event.exit_alive", "args": {"name": "Finland-1"}},
            {"kind": "exit_recovered", "key": "gw_live.event.exit_recovered", "args": {"name": "Finland-1"}},
            {"kind": "exit_degraded", "key": "gw_live.event.exit_degraded",
             "args": {"name": "Finland-1", "metric": "rtt", "value": 400, "threshold": 300}},
            {"kind": "exit_dead", "key": "gw_live.event.exit_dead", "args": {"name": "Finland-1", "flaps": 4}},
            {"kind": "exit_standby", "key": "gw_live.event.exit_standby", "args": {"name": "Finland-1", "why": "manual"}},
            {"kind": "exit_removed", "key": "gw_live.event.exit_removed", "args": {"name": "Finland-1", "why": "quota"}},
            {"kind": "exit_rule_push", "key": "gw_live.event.exit_rule_push",
             "args": {"name": "Finland-1", "rule_name": "High RTT", "metric": "rtt", "value": 400, "threshold": 300}},
            {"kind": "exit_quota", "key": "gw_live.event.exit_quota",
             "args": {"name": "Finland-1", "pct": 90, "used_gb": 90, "limit_gb": 100}},
            {"kind": "exit_country_changed", "key": "gw_live.event.exit_country_changed",
             "args": {"name": "Finland-1", "old": "FI", "new": "NL"}},
            {"kind": "exit_failover", "key": "gw_live.event.exit_failover",
             "args": {"from_name": "Основной", "to_name": "Резерв", "moved": 3}},
            {"kind": "exit_failover", "key": "gw_live.event.exit_failover",
             "args": {"to_name": "Основной", "back": True, "moved": 3}},
            {"kind": "inbound_down", "key": "gw_live.inbound_down", "args": {"title": "WireGuard"}},
            {"kind": "inbound_up", "key": "gw_live.event.inbound_up", "args": {"title": "WireGuard"}},
            {"kind": "group_last_step", "key": "gw_live.event.group_last_step",
             "args": {"name": "Основная", "devices": 2}},
            {"kind": "group_restored", "key": "gw_live.event.group_restored", "args": {"name": "Основная"}},
            {"kind": "node_offline", "key": "gw_live.event.node_offline", "args": {"since": 1700000000}},
            {"kind": "node_online", "key": "gw_live.event.node_online",
             "args": {"since": 1700000000, "until": 1700000600, "minutes": 10}},
            {"kind": "node_ru_offline", "key": "gw_live.event.node_ru_offline", "args": {"since": 1700000000}},
            {"kind": "node_ru_online", "key": "gw_live.event.node_ru_online",
             "args": {"since": 1700000000, "until": 1700000600, "minutes": 10}},
            {"kind": "speedtest_budget", "key": "gw_live.event.speedtest_budget_day",
             "args": {"name": "Finland-1", "period": "day"}},
            {"kind": "host_conntrack", "key": "gw_host.event.raise",
             "args": {"check": "conntrack", "level": "crit",
                      "what": {"key": "gw_host.check.conntrack", "args": {}}}},
            {"kind": "host_disk", "key": "gw_host.event.clear",
             "args": {"check": "disk", "level": "ok",
                      "what": {"key": "gw_host.check.disk", "args": {}}}},
        ]
        for lang in ("ru", "en"):
            for ev in events:
                hdr = live.watch_header(ev, lang)
                self.assertTrue(hdr, (lang, ev["kind"]))
                self.assertLessEqual(len(hdr), live.WATCH_MAX, (lang, ev["kind"], hdr))
                self.assertNotIn("\n", hdr)

    def test_long_exit_name_keeps_status_intact(self):
        ev = {"kind": "exit_dead", "key": "gw_live.event.exit_dead",
              "args": {"name": "SuperLongProductionNetherlandsAmsterdamNode-99"}}
        ru = live.watch_header(ev, "ru")
        en = live.watch_header(ev, "en")
        self.assertLessEqual(len(ru), live.WATCH_MAX)
        self.assertLessEqual(len(en), live.WATCH_MAX)
        self.assertTrue(ru.endswith("— не работает"), ru)
        self.assertTrue(en.endswith("— down"), en)
        self.assertTrue(ru.startswith("SuperLong"), ru)
        self.assertTrue(en.startswith("SuperLong"), en)


class MutedExitsLiveTest(RootCase):
    def test_muted_exits_helper_supports_policy_fn_and_dict_fallback(self):
        # Real policy.py schema: gateway.exit_policy.exit_prefs and decision["policy"]["exit_prefs"]
        pol_doc = {}
        gw_policy.set_exit_mute_notify(pol_doc, "e1", True)
        gw_policy.set_exit_mute_notify(pol_doc, "e2", False)
        st = {"gateway": {"exit_policy": pol_doc, "exits": {"e4": {"mute_notify": True}}}}
        dec_doc = {}
        gw_policy.set_exit_mute_notify(dec_doc, "e3", True)
        dec = {"policy": dec_doc}
        self.assertEqual(gw_policy.muted_exits(st), {"e1", "e4"})
        self.assertEqual(live._muted_exits(st, dec), {"e1", "e3", "e4"})
        # Dict fallback for legacy gateway.policy.exits shape
        legacy_st = {"gateway": {"policy": {"exits": {"e5": {"mute_notify": True}}}}}
        self.assertEqual(live._muted_exits(legacy_st), {"e5"})

    def test_publish_marks_muted_exit_events_and_keeps_group_events_unmuted(self):
        lv = live.Live()
        names = {"e1": "MutedNL", "e2": "Riga"}
        glabels = {"main": "Основная"}
        snap = {"exits": {"e1": {"state": "off", "reasons": ["dead"]}, "e2": {"state": "ok"}}}
        now = 1700000100.0
        events = [
            {"kind": "exit_dead", "exit": "e1"},
            {"kind": "exit_rule_push", "exit": "e1", "rule_name": "High RTT", "metric": "rtt", "value": 400, "threshold": 300},
            {"kind": "exit_alive", "exit": "e2"},
            {"kind": "group_restored", "group": "main", "exit": "e1"},
        ]
        lv.publish(events, names, glabels, snap, now, notify={}, muted={"e1"})
        by_kind = {}
        for ev in lv.events:
            by_kind[(ev["kind"], ev.get("exit"))] = ev
        self.assertIs(by_kind[("exit_dead", "e1")]["args"].get("push"), False)
        self.assertIs(by_kind[("exit_rule_push", "e1")]["args"].get("push"), False)
        self.assertNotIn("push", by_kind[("exit_alive", "e2")]["args"])
        self.assertNotIn("push", by_kind[("group_restored", None)]["args"])

    def test_window_end_preserves_push_false_for_muted_exit(self):
        lv = live.Live()
        names = {"e1": "MutedNL", "e2": "Riga"}
        snap_down = {"exits": {"e1": {"state": "off", "reasons": ["dead"]}, "e2": {"state": "off", "reasons": ["dead"]}}}
        snap_up = {"exits": {"e1": {"state": "ok"}, "e2": {"state": "ok"}}}
        t0 = 1700000100.0
        # Publish initial exit_dead for both, then hold a repeat inside EVENT_QUIET window
        lv.publish([{"kind": "exit_dead", "exit": "e1"}, {"kind": "exit_dead", "exit": "e2"}],
                   names, {}, snap_down, t0, notify={}, muted={"e1"})
        lv.publish([{"kind": "exit_dead", "exit": "e1"}, {"kind": "exit_dead", "exit": "e2"}],
                   names, {}, snap_down, t0 + 30.0, notify={}, muted={"e1"})
        self.assertIn("e1", lv.held)
        self.assertIn("e2", lv.held)
        # Window ends with both exits recovered: muted exit keeps push=False, unmuted stays pushable
        dec = {"policy": {"exits": {"e1": {"mute_notify": True}}}}
        before = len(lv.events)
        lv._window_end(names, snap_up, t0 + live.EVENT_QUIET + 10.0, decision=dec)
        emitted = dict((e.get("exit"), e) for e in lv.events[before:])
        self.assertEqual(emitted["e1"]["kind"], "exit_alive")
        self.assertIs(emitted["e1"]["args"].get("push"), False)
        self.assertEqual(emitted["e2"]["kind"], "exit_alive")
        self.assertNotIn("push", emitted["e2"]["args"])

    def test_settle_feed_preserves_push_false_for_muted_exit(self):
        lv = live.Live()
        t0 = 1700000100.0
        lv.said = {"e1": (t0, "exit_alive"), "e2": (t0, "exit_alive")}
        names = {"e1": "MutedNL", "e2": "Riga"}
        snap_down = {"exits": {"e1": {"state": "off", "reasons": ["dead"]}, "e2": {"state": "off", "reasons": ["dead"]}}}
        lv._settle_feed(names, snap_down, t0 + 120.0, muted={"e1"})
        emitted = dict((e.get("exit"), e) for e in lv.events)
        self.assertEqual(emitted["e1"]["kind"], "exit_dead")
        self.assertIs(emitted["e1"]["args"].get("push"), False)
        self.assertEqual(emitted["e2"]["kind"], "exit_dead")
        self.assertNotIn("push", emitted["e2"]["args"])


if __name__ == "__main__":
    unittest.main()
