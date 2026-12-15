"""q27 part 2: smartwatch-friendly push notification header in kaskad.bot.monitor."""

import html
import re
import unittest

from kaskad.bot import monitor
from kaskad.i18n import use_lang
from tests.bot.fake_tg import OWNER
from tests.bot.test_monitor import S1PushCase, ev as live_ev

TAG_RE = re.compile(r"<[^>]+>")


def plain_first_line(msg):
    first = msg.split("\n", 1)[0]
    return html.unescape(TAG_RE.sub("", first))


class WatchPushHeaderTest(unittest.TestCase):
    def test_single_exit_alert_puts_emoji_name_status_within_45_chars(self):
        ev = {"kind": "exit_dead", "key": "gw_live.event.exit_dead_why",
              "args": {"name": "Finland-1", "detail": "сервер выхода не отвечает"}}
        for lang, word in (("ru", "не работает"), ("en", "down")):
            with use_lang(lang):
                msg = monitor.gw_message([monitor.gw_line(ev)])
            lines = msg.splitlines()
            first = plain_first_line(msg)
            self.assertLessEqual(len(first), 45, (lang, first))
            self.assertTrue(first.startswith("🔴 "), first)
            self.assertIn("Finland-1", first)
            self.assertIn(word, first)
            self.assertGreaterEqual(len(lines), 3)
            self.assertIn("сервер выхода не отвечает", "\n".join(lines[1:]))

    def test_batch_picks_highest_severity_and_fits_45_chars(self):
        e_ok = {"kind": "exit_alive", "key": "gw_live.event.exit_alive", "args": {"name": "Riga"}}
        e_dead = {"kind": "exit_dead", "key": "gw_live.event.exit_dead",
                  "args": {"name": "VeryLongExitNameThatWouldOverflowWatchScreen"}}
        e_deg = {"kind": "exit_degraded", "key": "gw_live.event.exit_degraded",
                 "args": {"name": "Berlin", "metric": "rtt", "value": 450, "threshold": 300}}
        for lang in ("ru", "en"):
            with use_lang(lang):
                msg = monitor.gw_message([monitor.gw_line(e_ok), monitor.gw_line(e_dead), monitor.gw_line(e_deg)])
            first = plain_first_line(msg)
            self.assertLessEqual(len(first), 45, (lang, first))
            self.assertTrue(first.startswith("🔴 "), first)
            self.assertTrue(first.endswith(" (+2)"), first)
            self.assertIn("VeryLong", first)
            self.assertIn("Riga", msg)
            self.assertIn("Berlin", msg)

    def test_html_escaped_in_watch_header_and_body(self):
        ev = {"kind": "exit_dead", "key": "gw_live.event.exit_dead", "args": {"name": "A<B>&C"}}
        with use_lang("en"):
            msg = monitor.gw_message([monitor.gw_line(ev)])
        first_raw = msg.splitlines()[0]
        self.assertIn("A&lt;B&gt;&amp;C", first_raw)
        self.assertNotIn("A<B>", first_raw)


class MutedExitPushTest(S1PushCase):
    def test_sends_suppresses_push_false_on_all_exit_kinds(self):
        kinds = (
            "exit_dead", "exit_alive", "exit_degraded", "exit_recovered",
            "exit_standby", "exit_removed", "exit_rule_push",
        )
        for kind in kinds:
            self.assertFalse(monitor.sends({"kind": kind, "args": {"name": "NL", "push": False}}, {}), kind)
            self.assertFalse(monitor.sends({"kind": kind, "push": False, "args": {"name": "NL"}}, {}), kind)
            self.assertTrue(monitor.sends({"kind": kind, "args": {"name": "NL"}}, {}), kind)

    def test_live_round_with_only_muted_exit_dead_sends_zero_messages(self):
        t = self.now
        self.live([live_ev("exit_dead", t, name="NL", push=False)])
        self.tick()
        self.tick()
        self.assertEqual(self.tg.texts(OWNER), [])
        self.assertEqual(self.stored()["gw_ts"], t)

    def test_batch_with_muted_exit_dead_and_unmuted_exit_alive_sends_only_unmuted(self):
        t = self.now
        self.live([
            live_ev("exit_dead", t, name="MutedNL", push=False),
            live_ev("exit_alive", t, name="Riga"),
        ])
        self.tick()
        self.tick()
        msgs = self.gw_texts()
        self.assertEqual(len(msgs), 1)
        msg = msgs[0]
        first = plain_first_line(msg)
        self.assertTrue(first.startswith("🟢 "), first)
        self.assertIn("Riga", first)
        self.assertNotIn("(+1)", first)
        self.assertNotIn("MutedNL", msg)

    def test_end_to_end_policy_muted_exits_live_and_bot_monitor(self):
        from kaskad.bot import data
        from kaskad.gw import live, policy as gw_policy

        pol_doc = {}
        gw_policy.set_exit_mute_notify(pol_doc, "e1", True)
        st = {"gateway": {"exit_policy": pol_doc, "exits": {
            "e1": {"name": "MutedNL"},
            "e2": {"name": "Riga"},
        }}}
        dec = {"policy": pol_doc}
        self.assertEqual(gw_policy.muted_exits(st), {"e1"})
        self.assertEqual(live._muted_exits(st, dec), {"e1"})

        lv = live.Live()
        names = {"e1": "MutedNL", "e2": "Riga"}
        snap_down = {"exits": {
            "e1": {"state": "off", "reasons": ["dead"]},
            "e2": {"state": "off", "reasons": ["dead"]},
        }}
        snap_up = {"exits": {"e1": {"state": "ok"}, "e2": {"state": "ok"}}}
        t = self.now
        lv._muted = live._muted_exits(st, dec)
        # The test checks per-exit mute independently of the configurable hold.
        self.write("/etc/kaskad/panel/notify_ext.json", '{"hold_delay_min":0}')
        # Round 1: both exits go dead
        lv.publish(
            [{"kind": "exit_dead", "exit": "e1"}, {"kind": "exit_dead", "exit": "e2"}],
            names, {}, snap_down, t, notify={}, muted=lv._muted,
        )
        # Repeat inside quiet window + window_end with recovery
        lv.publish(
            [{"kind": "exit_dead", "exit": "e1"}],
            names, {}, snap_down, t + 10.0, notify={}, muted=lv._muted,
        )
        lv._window_end(names, snap_up, t + live.EVENT_QUIET + 10.0, decision=dec)
        # Feed live.Live's real serialized events into live.json and tick the real bot monitor
        self.live(lv.events)
        self.tick()
        self.tick()
        # Feed retains muted events (with push=False), bot sends ONLY Riga (zero MutedNL)
        feed_exits = [(e.get("exit"), e["kind"], (e.get("args") or {}).get("push")) for e in data.live_doc()["events"]]
        self.assertIn(("e1", "exit_dead", False), feed_exits)
        self.assertIn(("e1", "exit_alive", False), feed_exits)
        msgs = self.gw_texts()
        self.assertEqual(len(msgs), 1)
        self.assertIn("Riga", msgs[0])
        self.assertNotIn("MutedNL", msgs[0])


if __name__ == "__main__":
    unittest.main()
