"""No network. Fake collector and real temporary metrics.db, with recorded notification decisions."""
import json
from unittest import mock

from kaskad import score, tz
from kaskad.bench import hostscore as HS
from kaskad.gw import metrics
from kaskad.notify import feed, thresholds
from tests.gw.test_collect_host import HostWorld
from tests.panel.test_panel_score import S4
from tests.panel.test_panel_score_rules import NoonCase, DAY, SPEC


class Decisions(NoonCase):
    def setUp(self):
        super().setUp()
        self.day = tz.day(self.now - DAY)
        self.start, self.end = HS.day_span(self.day)
        self.writer = metrics.open_writer()
        self.addCleanup(self.writer.close)

    def sample(self, ts, warn=0, alarm=0, level=1):
        with self.writer.conn:
            self.writer.conn.execute("INSERT OR REPLACE INTO host_h1(ts,n,level,warn_min,alarm_min) VALUES (?,60,?,?,?)",
                                (ts, level, warn, alarm))

    def result(self, day=None):
        return HS.day_doc(SPEC, day or self.day, now=self.now)

    def test_disabled_rules_and_probe_deviation_never_colour_new_day(self):
        self.writer.host_decision(self.start, {}, True)
        self.sample(self.start, 23, 11)
        self.writer.add_event(self.start + 10, "gw_host.event.raise", args={
            "check": "loss", "push": False,
            "find": {"key": "gw_host.find.loss.warn", "args": {"pct": 3, "seen": 2, "of": 3}}})
        with self.writer.conn:
            self.writer.conn.execute("INSERT INTO host_ping_h1(anchor,ts,n,lost) VALUES ('*',?,1000,30)", (self.start,))
        self.check(DAY)
        with mock.patch.object(score, "day_devs", return_value=[{"link": "loss", "dev": "down"}]):
            d = self.result()
            self.assertEqual(d["color"], "green")
            self.assertIsNone(d["reason"])
            self.assertEqual(d["metrics"]["warn_min"], 23)
            self.assertEqual(d["metrics"]["loss"], 3)
            self.assertEqual(d["monitor"]["events"], [])
            self.assertEqual(d["monitor"]["observations"][0]["check"], "loss")
            self.assertEqual(d["monitor"]["observed_windows"][0]["min"], 23)
            self.assertEqual(HS.score_doc(SPEC, self.now)["days"][-2]["color"], "green")

    def test_first_day_and_older_days_keep_statistics(self):
        old = tz.day(self.start - DAY)
        self.sample(self.start - DAY, 23, 11)
        self.sample(self.start, 11, 11)
        archive = self.result(old)
        original = self.result()
        self.assertEqual(archive["reason"]["args"]["min"], 23)
        self.assertTrue(self.writer.host_decision(self.start + 3600, {}, False))
        self.sample(self.start + 3600, 40, 15)
        with mock.patch.object(thresholds, "host_policy", side_effect=AssertionError("read current settings")):
            self.assertEqual(self.result(old), archive)
            self.assertEqual(self.result()["reason"], original["reason"])
            self.assertEqual(self.result()["metrics"]["warn_min"], 51)
        self.assertFalse(any(e["key"] == "host_decision_v1" for e in metrics.feed()))

    def test_saved_bench_rule_applies_to_strip_and_day_even_after_another_change(self):
        for d in range(20, 4, -1):
            self.check(d * DAY)
        loose, strict = [dict(pct=p, use_spread=False) for p in (30, 10)]
        days = []
        for d, rule in ((4, strict), (3, strict), (2, None), (1, loose)):
            ts = self.now - d * DAY + 3600
            self.writer.host_decision(ts - 10, {}, True, dev_rule=rule)
            self.check(self.now - ts, dict(S4, net_down=S4["net_down"] * 0.85))
            if d == 3:
                self.writer.host_decision(ts + 10, {}, True, dev_rule=loose)
            days.append(tz.day(ts))
        def stored():
            return list(self.writer.conn.execute("SELECT * FROM events ORDER BY rowid"))
        before = stored()
        self.assertEqual(len(before), 5)
        previous = None
        for rule in (strict, loose, strict):
            HS.reset()
            strip = HS.score_doc(SPEC, self.now, rule=rule)
            self.assertEqual(strip["dev_rule"], rule)
            cards = [HS.day_doc(SPEC, day, self.now, rule=rule) for day in days[1:]]
            cells = [x for x in strip["days"] if x["day"] in days[1:]]
            self.assertEqual([x["color"] for x in cells], ["yellow", "green", "green"])
            self.assertEqual([x["color"] for x in cards], [x["color"] for x in cells])
            self.assertEqual(cards[0]["reason"]["code"], "link_down")
            # A v1 marker without a threshold keeps the measured value, with no inferred arrow.
            unrecorded = next(x for x in cards[1]["links"] if x["id"] == "down")
            self.assertIsNotNone(unrecorded["fresh_raw"])
            self.assertIsNone(unrecorded["dev"])
            if previous:
                self.assertEqual((cells, cards), previous)
            previous = cells, cards
        self.assertEqual(stored(), before)

    def test_later_cpu_check_does_not_change_the_network_threshold(self):
        for d in range(20, 3, -1):
            self.check(d * DAY)
        strict, loose = (dict(pct=p, use_spread=False) for p in (10, 30))
        slow = dict(S4, net_down=S4["net_down"] * 0.85)
        self.check(3 * DAY, slow)  # two consecutive days are needed for a deviation
        expected = {}
        for d, first, second, color in ((2, strict, loose, "yellow"), (1, loose, strict, "green")):
            ts = self.now - d * DAY
            self.writer.host_decision(ts - 10, {}, True, dev_rule=first)
            self.check(d * DAY, slow)
            self.writer.host_decision(ts + 600, {}, True, dev_rule=second)
            self.check(d * DAY - 1200, {"cpu_1t": S4["cpu_1t"], "net_down": {"ok": False, "v": None}},
                       status="partial")
            expected[tz.day(ts)] = color

        before = list(self.writer.conn.execute("SELECT * FROM events ORDER BY rowid"))
        for current in (strict, loose):
            strip = HS.score_doc(SPEC, self.now, rule=current)
            for day, color in expected.items():
                with self.subTest(day=day, current=current):
                    cell = next(x for x in strip["days"] if x["day"] == day)
                    card = HS.day_doc(SPEC, day, self.now, rule=current)
                    self.assertEqual((cell["color"], card["color"]), (color, color))
                    self.assertTrue(cell["incomplete"] and card["incomplete"])
                    for link in ("net_bw", "down"):
                        row = next(x for x in card["links"] if x["id"] == link)
                        self.assertEqual(row["dev"], "down" if color == "yellow" else None)
                    if color == "yellow":
                        self.assertEqual(cell["reason"]["args"]["test"], "net_down")
                    else:
                        self.assertIsNone(cell["reason"])
        self.assertEqual(list(self.writer.conn.execute("SELECT * FROM events ORDER BY rowid")), before)

    def test_retested_link_uses_its_new_threshold_and_reason(self):
        for d in range(20, 2, -1):
            self.check(d * DAY)
        slow = dict(S4, net_down=S4["net_down"] * 0.85, cpu_1t=S4["cpu_1t"] * 0.85)
        self.check(2 * DAY, slow)
        ts = self.now - DAY
        self.writer.host_decision(ts - 10, {}, True, dev_rule=dict(pct=30, use_spread=False))
        self.check(DAY, slow)
        self.writer.host_decision(ts + 600, {}, True, dev_rule=dict(pct=10, use_spread=False))
        self.check(DAY - 1200, {"cpu_1t": slow["cpu_1t"]}, status="partial")

        card = self.result()
        cell = HS.score_doc(SPEC, self.now)["days"][-2]
        for doc in (cell, card):
            self.assertEqual(doc["color"], "yellow")
            self.assertEqual(doc["reason"]["args"]["test"], "cpu_1t")
        self.assertEqual([x["id"] for x in card["links"] if x["dev"]], ["cpu"])

    def test_better_automatic_repeat_keeps_its_measurement_rule_after_midnight(self):
        for d in range(20, 2, -1):
            self.check(d * DAY)
        self.check(2 * DAY, dict(S4, net_down=S4["net_down"] * 0.85))
        self.writer.host_decision(self.start, {}, True, dev_rule=dict(pct=30, use_spread=False))
        original = self.check(self.now - self.end + 300, dict(S4, net_down=S4["net_down"] * 0.80))
        self.writer.host_decision(self.end, {}, True, dev_rule=dict(pct=10, use_spread=False))
        self.check(self.now - self.end - 300, {"net_down": S4["net_down"] * 0.85}, by="auto", retry_of=original)
        card = self.result()
        self.assertEqual(card["color"], "yellow")
        self.assertEqual(card["reason"]["args"]["test"], "net_down")
        self.assertEqual(HS.score_doc(SPEC, self.now)["days"][-2]["color"], "yellow")

    def test_frozen_custom_limit_changes_restart_and_midnight(self):
        t = self.start
        self.sample(t)
        self.writer.host_decision(t, {}, False)
        def at(ts, val, lim):
            self.assertTrue(self.writer.host_decision(ts, {"limit.cpu": {"value": val, "limit": lim, "level": "warn"}}, False))
        at(t + 60, 83, 80)
        at(t + 70, 86, 80)
        at(t + 90, 91, 90)
        self.writer.host_decision(t + 100, {}, False)
        self.assertEqual(self.writer.conn.execute("SELECT COUNT(*) FROM events WHERE key='host_decision_v1'").fetchone()[0], 4)
        self.writer._host_decision = None  # restart
        self.writer.host_decision(t + 110, {}, False)
        self.writer.host_decision(self.end, {}, False)
        self.sample(self.end, 50, 23)
        d = self.result()
        self.assertEqual(d["color"], "yellow")
        self.assertEqual(d["reason"]["code"], "notice")
        lines = d["monitor"]["events"]
        self.assertEqual(len(lines), 2)
        self.assertIn("83 ≥ 80", lines[0]["text"])
        self.assertIn("91 ≥ 90", lines[1]["text"])
        self.assertEqual(self.result(tz.day(self.end))["color"], "green")

    def test_actual_outages_win_even_when_all_notifications_muted(self):
        self.writer.host_decision(self.start, {}, False)
        self.writer.add_event(self.start + 1, "node_offline")
        self.writer.add_event(self.start + 601, "node_online")
        d = self.result()
        self.assertEqual((d["color"], d["reason"]["code"]), ("red", "offline"))

    def test_green_card_preserves_raw_observations_separately(self):
        from tests.test_panel_diag_screen import run
        import shutil
        if not shutil.which("node"):
            self.skipTest("no node")
        r = run("""
window.KaskadPanel.API.host.day = day => Promise.resolve({day,charts:true,color:"green",metrics:{warn_min:23,alarm_min:11},
  monitor:{events:[],observations:[{kind:"raise",label:"CPU",at:"17:44",text:"Raw sample"}],
    observed_windows:[{from:"17:44",to:"17:49",min:5}]}});
await mount([], {tab:"history",focus:"2026-12-13"});
console.log(JSON.stringify({status:SEC.querySelector(".gx-mon__status").textContent,
  raw:SEC.querySelector(".gx-mon__raw").textContent}));
""")
        self.assertEqual(r["status"], "Весь день ровно")
        self.assertIn("Raw sample", r["raw"])
        self.assertIn("23 мин", r["raw"])

    def test_native_alarm_and_custom_rule_keep_their_own_source(self):
        t = self.start
        self.writer.host_decision(t, {"disk": {"level": "crit", "find": {"key": "gw_host.check.disk"}}}, True)
        self.writer.host_decision(t + 10, {}, False)
        d = self.result()
        self.assertEqual(d["color"], "red")
        self.assertEqual(d["monitor"]["events"][0]["check"], "disk")
        self.assertEqual(d["reason"]["code"], "notice_crit")

    def test_quiet_hours_and_setting_changes(self):
        st = {"gateway": {"notify": {"push": {"host_cpu": True}}}}
        doc = {"thresholds": {"cpu": 80}, "quiet_hours": {"enabled": True}}
        health = {"checks": {"cpu": {"level": "ok", "value": 82}}}
        def tick(t):
            switches, limits = thresholds.host_policy(st)
            active = thresholds.host_active(health, {}, [], switches, limits)
            self.writer.host_decision(t, active, False)
        with mock.patch("kaskad.snapshot.read_json", return_value=doc):
            tick(self.start)
            doc["thresholds"]["cpu"] = 98
            tick(self.start + 60)
            doc["thresholds"]["cpu"] = 80
            st["gateway"]["notify"]["push"]["host_cpu"] = False
            tick(self.start + 120)
        d = self.result()
        self.assertEqual(d["color"], "yellow")
        self.assertEqual(len(d["monitor"]["events"]), 1)
        self.assertIn("82 ≥ 80", d["monitor"]["events"][0]["text"])

    def test_native_push_and_configured_limit(self):
        h = {"checks": {"cpu": {"level": "warn", "shown": "warn", "value": 91},
                        "mem": {"level": "ok", "shown": "ok", "value": 12}},
             "probes": {"on": True, "rtt10": 210}}
        state = {"rules": {"cpu": {"pushed": "warn"}}}
        def active(push, limits, auto=True):
            events = [{"key": "gw_host.event.raise", "args": {"check": "cpu", "push": auto}}]
            return thresholds.host_active(h, state, events, push, limits)
        self.assertEqual(active({}, {}, False), {})
        self.assertEqual(active({"host_cpu": False}, {}), {})
        self.assertEqual(set(active({}, {})), {"cpu"})
        self.assertEqual(active({}, {"cpu": 95}), {})
        self.assertEqual(active({"host_cpu": False}, {"cpu": 90}), {})
        self.assertEqual(set(active({}, {"cpu": 90, "mem": 12, "rtt": 200}, False)),
                         {"limit.cpu", "limit.mem", "limit.rtt"})
        h["checks"]["cpu"]["level"] = "wait"
        self.assertEqual(active({}, {"cpu": 90}), {})


class CollectorPolicy(HostWorld):
    def test_without_bot_or_network(self):
        self.hm(dev={"pct": 25, "use_spread": False})
        with mock.patch.object(thresholds, "host_policy", return_value=({"host_disk": False}, {"disk": 10})):
            self.minutes(1)
            self.disk = 99
            self.minutes(1)
        self.assertFalse([x for x in feed.source(self.live_doc(), self.now) if x.get("metric")])
        with mock.patch.object(thresholds, "host_policy", return_value=({"host_disk": True}, {"disk": 10})):
            self.minutes(1)
            self.restart()
            self.round()
        cfg = dict(push={"host_disk": True}, thresholds={"disk": 10}, quiet_hours={"enabled": False},
                   hold_delay_min=0)
        doc = self.live_doc()
        visible, _ = feed.select(doc, feed.source(doc, self.now), cfg, now=self.now, cleared=0)
        notices = [x for x in visible if x.get("kind") == "host_disk"]
        self.assertEqual(len(notices), 1)
        self.assertEqual(notices[0]["metric"], "disk")
        self.assertIn("1 ≤ 10", notices[0]["text"])
        c = metrics.reader()
        try:
            marks = [json.loads(row[0]) for row in c.execute(
                "SELECT args FROM events WHERE key='host_decision_v1' ORDER BY ts")]
        finally:
            c.close()
        self.assertEqual(marks[0]["active"], {})
        self.assertEqual(marks[0]["dev_rule"], {"pct": 25, "use_spread": False})
        self.assertEqual(marks[-1]["active"]["limit.disk"]["limit"], 10)
        self.assertFalse(any(e["key"] == "host_decision_v1" for e in metrics.feed()))
