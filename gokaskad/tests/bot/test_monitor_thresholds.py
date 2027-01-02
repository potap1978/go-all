"""Monitor thresholds. In-process API calls and synthetic readings, no sockets or bot service."""
import json
import shutil
import unittest
from types import SimpleNamespace
from unittest import mock

from kaskad import snapshot, state
from kaskad.bot import monitor
from kaskad.bot.lang import use_lang
from kaskad.gw import hostmon, limits, model, pins
from kaskad.notify import feed, thresholds
from kaskad.panel import api  # noqa: F401 — register routes
from tests import jsparts
from tests.gw.test_w2_2c_limits_api import _dispatch
from tests.helpers import RootCase

NOW = 1796913000
GB = 1024 ** 3


class ThresholdTest(RootCase):
    def setUp(self):
        super().setUp()
        snapshot.forget()
        state.save(state.empty())
        self.app = SimpleNamespace(lang=lambda: "en", clock=lambda: NOW, note_error=mock.Mock())
        self.mon = monitor.Monitor(self.app, sync=True)
        self.mon._send = mock.Mock(return_value=True)

    def config(self, **values):
        self.write("/etc/kaskad/panel/notify_ext.json", json.dumps({"thresholds": values}))
        return monitor.read_notify_ext()

    def test_presets_are_valid_and_invalid_values_cannot_disable_native_rules(self):
        for profile in ("crit", "std", "all"):
            values = {k: spec[profile] for k, spec in thresholds.SPECS.items()}
            self.assertEqual(thresholds.clean(values, strict=True), values)
        for value in (False, float("inf"), float("nan"), 1.5, -1, 101, "80", [], {}):
            self.assertIsNone(thresholds.clean({"cpu": value})["cpu"])
            with self.assertRaises(ValueError):
                thresholds.clean({"cpu": value}, strict=True)

    def test_api_partial_updates_validation_and_conflicts(self):
        got = json.loads(_dispatch("GET", "/api/notify").body)
        self.assertEqual(got["threshold_specs"], thresholds.SPECS)
        for bad in ({"cpu": True}, {"disk": 0.01}, {"future": None}, [], None):
            res = _dispatch("PUT", "/api/notify", body={"ver": got["ver"], "thresholds": bad})
            self.assertEqual(res.status, 400)
        body = {"ver": got["ver"], "thresholds": {"disk": 0.5, "cpu": 90, "rtt": 150}}
        saved = json.loads(_dispatch("PUT", "/api/notify", body=body).body)
        self.assertNotEqual(got["ver"], saved["ver"])
        self.assertEqual(_dispatch("PUT", "/api/notify", body=body).status, 409)
        self.assertEqual(_dispatch("PUT", "/api/notify", body={"ver": saved["ver"],
                         "thresholds": {"cpu": None}, "hold_delay_min": 60}).status, 200)
        ext = monitor.read_notify_ext()
        self.assertEqual(ext["hold_delay_min"], 60)
        self.assertIsNone(ext["thresholds"]["cpu"])
        self.assertEqual(ext["thresholds"]["disk"], 0.5)
        self.assertEqual(ext["thresholds"]["rtt"], 150)

    def test_real_free_space_not_used_percentage_and_site_certificate(self):
        sample = {"minute": True, "fs": [{"mount": "/", "size": 10*GB, "free": 4*GB, "avail": GB}],
                  "certs": [{"what": "site", "days_left": 6}, {"what": "ip", "hours_left": 3}]}
        st, _ = hostmon.evaluate(None, sample, {}, {}, NOW, 100)
        st, _ = hostmon.evaluate(st, {}, {}, {}, NOW + 10, 110)
        health = hostmon.light(st, lang=False)
        self.assertEqual(health["checks"]["disk"]["free_gb"], 1)
        self.assertEqual(health["checks"]["cert"]["site_days"], 6)
        health["at"] = NOW + 10
        self.mon._threshold_tick(health, NOW+10, self.config(disk=1, cert=5), {})
        self.mon._send.assert_called_once()
        self.assertIn("1 ≤ 1", self.mon._send.call_args.args[0])
        self.assertNotIn("6 ≤", self.mon._send.call_args.args[0])

    def test_fresh_crossing_merged_once_recovery_restart_and_quiet_hours(self):
        ext = self.config(cpu=90, mem=10, loss=2, rtt=150)
        health = {"at": NOW, "checks": {"cpu": {"value": 91, "level": "ok"},
                  "mem": {"value": 10, "level": "ok"}, "loss": {"value": 2, "level": "ok"},
                  "rtt": {"value": 12, "level": "ok"}}, "probes": {"on": True, "rtt10": 200}}
        tick = self.mon._threshold_tick
        tick(health, NOW+91, ext, {})
        with mock.patch.object(monitor, "is_quiet_hours_now", return_value=True):
            tick(health, NOW, ext, {"host_mem": False})
        self.mon._send.assert_not_called()
        self.mon._send.side_effect = [False, True, True]
        with use_lang("en"):
            tick(health, NOW, ext, {})
            tick(health, NOW+10, ext, {})
        text = self.mon._send.call_args.args[0]
        for val in ("91 ≥ 90", "10 ≤ 10", "2 ≥ 2", "200 ≥ 150", "CPU usage"):
            self.assertIn(val, text)
        again = monitor.Monitor(self.app, sync=True)
        again._send = self.mon._send
        again._threshold_tick(health, NOW+20, ext, {})
        health["checks"]["cpu"]["value"] = 60
        again._threshold_tick(health, NOW+30, ext, {})
        health["checks"]["cpu"]["value"] = 95
        again._threshold_tick(health, NOW+40, ext, {})
        self.assertEqual(again._send.call_count, 2)
        health["at"] += 3700
        again._threshold_tick(health, NOW+3700, ext, {})
        self.assertEqual(again._send.call_count, 3)
        self.assertIn("95 ≥ 90", again._send.call_args.args[0])

    def test_gateway_event_does_not_duplicate_or_override_threshold(self):
        self.config(cpu=95)
        self.mon._gw_seen = 0
        health = {"at": NOW, "checks": {"cpu": {"level": "warn", "value": 90}}}
        event = {"kind": "host_cpu", "ts": NOW, "args": {"push": True, "check": "cpu"}}
        live = {"host": {"health": health}, "events": [event]}
        with mock.patch.object(monitor.data, "live_doc", return_value=live):
            self.mon.gw_tick(NOW)
            self.mon._send.assert_not_called()
            event["ts"] += 1
            health["checks"]["cpu"]["value"] = 99
            self.mon.gw_tick(NOW+10)
            self.mon._send.assert_called_once()
        self.assertFalse(thresholds.replaces({"kind": "host_mem", "args": {"check": "oom"}}, {"mem": 5}))

    def test_loss_below_configured_threshold_neither_alerts_nor_recovers(self):
        self.config(loss=5)
        self.mon._gw_seen = 0
        health = {"at": NOW, "checks": {"loss": {"level": "warn", "value": 4.2}}}
        event = {"kind": "host_loss", "ts": NOW, "key": "gw_host.event.raise",
                 "args": {"push": True, "check": "loss", "level": "warn"}}
        live = {"host": {"health": health}, "events": [event]}
        with mock.patch.object(monitor.data, "live_doc", return_value=live):
            self.mon.gw_tick(NOW)
            event.update(ts=NOW + 10, key="gw_host.event.clear")
            health["checks"]["loss"].update(level="ok", value=0)
            self.mon.gw_tick(NOW + 10)
            self.mon._send.assert_not_called()
            event.update(ts=NOW + 20, key="gw_host.event.raise")
            health["checks"]["loss"].update(level="warn", value=5)
            self.mon.gw_tick(NOW + 20)
            self.mon.gw_tick(NOW + 30)
            self.mon._send.assert_called_once()

    def test_threshold_feed_without_chat_retains_one_event_through_retries(self):
        from kaskad.panel import sse
        cfg = self.config(cpu=85)
        cfg["push"] = dict(model.NOTIFY_PUSH, host_cpu=True)
        health = dict(at=NOW, checks=dict(cpu=dict(level="warn", value=84)))
        raw = dict(id=1, ts=NOW, kind="host_cpu", args=dict(check="cpu", push=True))
        doc = dict(host=dict(health=health), events=[raw])
        self.app.cfg = SimpleNamespace(chat_id=None, token=None)
        mon = monitor.Monitor(self.app, sync=True)

        def tick(at):
            health["at"] = at
            mon._threshold_tick(health, at, cfg, cfg["push"])
            with mock.patch("time.time", return_value=at):
                return sse.notification_view(doc, cleared=0)[0]

        with mock.patch.object(api, "_notify_merged", return_value=cfg):
            self.assertEqual(tick(NOW), [])
            health["checks"]["cpu"]["value"] = 91
            visible = tick(NOW+10)
            self.assertEqual(len(visible), 1)
            self.assertIn("91 ≥ 85", visible[0]["text"])
            mon._send = mock.Mock(side_effect=[False, True])
            for t in (20, 30, 40):
                self.assertEqual(tick(NOW+t), visible)
            self.assertEqual(mon._send.call_count, 2)
            self.assertIn("91 ≥ 85", mon._send.call_args.args[0])
            with mock.patch("time.time", return_value=NOW+40):
                self.assertEqual(sse.notification_view(doc, cleared=NOW+10)[0], [])

    def test_outage_thresholds_match_open_and_recovered_in_both_channels(self):
        for rule, hold in ((None, monitor.RU_HOLD), (5, 300), (15, 900)):
            cfg = self.config(node_offline=rule, node_ru_offline=rule)
            cfg["push"] = dict(model.NOTIFY_PUSH)
            doc = {"events": []}
            def tick(ts, expected):
                self.mon._send.reset_mock()
                self.mon.gw_tick(ts)
                visible, _ = feed.select(doc, doc["events"], cfg, now=ts, cleared=0)
                self.assertEqual([e["kind"] for e in visible], expected)
                self.assertEqual(self.mon._send.call_count, len(expected))
            with self.subTest(rule=rule), mock.patch.object(monitor.data, "live_doc", return_value=doc), \
                    mock.patch.object(monitor, "read_notify_ext", return_value=cfg), \
                    mock.patch.object(monitor, "push_switches", return_value=cfg["push"]):
                for duration in ((rule or 1) * 60 - 1, (rule or 1) * 60):
                    self.mon._gw_seen = NOW-1
                    doc["events"] = [dict(id=1, ts=NOW, kind="node_offline", args=dict(since=NOW))]
                    tick(NOW+1, [])
                    tick(NOW+duration, [])
                    doc["events"].append(dict(id=2, ts=NOW+duration, kind="node_online",
                                              args=dict(since=NOW, until=NOW+duration)))
                    tick(NOW+duration, ["node_online"] if duration % 60 == 0 else [])
                self.mon._gw_seen = NOW-1
                self.mon._ru_told = None
                doc["events"] = [dict(id=3, ts=NOW, kind="node_ru_offline", args=dict(since=NOW-10))]
                tick(NOW+hold-11, [])
                tick(NOW+hold-10, ["node_ru_offline"])

    def test_user_early_thresholds_quiet_final_and_no_duplicate(self):
        self.config(user_quota=80, user_remaining=3, user_expire=2)
        row = dict(user_id="u-12345678", user_name="<X>", quota_bytes=10*GB, used_bytes=7*GB,
                   period_start=NOW-10, expires_at=NOW+86400, expires_date="2026-12-11")
        with mock.patch.object(limits, "list_limits", return_value=[row]), use_lang("en"):
            with mock.patch.object(monitor, "is_quiet_hours_now", return_value=True):
                self.mon.limits_tick()
            self.mon._send.assert_not_called()
            self.mon.limits_tick()
            row["used_bytes"] = 9*GB
            self.mon.limits_tick()
            self.assertEqual(self.mon._send.call_count, 2)
            self.assertIn("3.00 GB", self.mon._send.call_args.args[0])
            self.assertIn("&lt;X&gt;", self.mon._send.call_args.args[0])
            row.update(quota_exceeded=True, expired=True, used_bytes=10*GB)
            self.mon.limits_tick()
            self.mon.limits_tick()
            self.assertEqual(self.mon._send.call_count, 4)

    def test_exit_remaining_respects_muting_and_uses_decimal_gb(self):
        self.config(exit_remaining=2, exit_quota=90)
        rec = {"label": "Example", "enabled": True, "mute_notify": True}
        live = {"exits": {"e-1234567890": rec}}
        pref = {"enabled": True, "quota": {"limit_gb": 10}}
        with mock.patch.object(monitor.data, "live_doc", return_value=live), \
                mock.patch.object(model, "exit_pref", return_value=pref), \
                mock.patch.object(pins, "used", return_value=8_000_000_000), use_lang("en"):
            self.mon.limits_tick()
            self.mon._send.assert_not_called()
            rec["mute_notify"] = False
            self.mon.limits_tick()
            self.mon.limits_tick()
            self.mon._send.assert_called_once()
            self.assertIn("2.00 GB", self.mon._send.call_args.args[0])

    @unittest.skipUnless(shutil.which("node"), "node required")
    def test_panel_actual_form_sends_only_changes_and_null_reset(self):
        from tests.test_panel_live_s1 import read, run_node
        js = read("app.js")
        parts = [jsparts.const(js, k) for k in ("nfPick", "nfKeys")]
        parts += [jsparts.function(js, k) for k in ("nfBody", "nfSave")]
        got = json.loads(_dispatch("GET", "/api/notify").body)
        out = run_node(got, "\n".join(parts) + """
const API = {notify:{put:b=>b}}, document = { getElementById: () => null }, t = k => k;
const nf = { specs: DATA.threshold_specs, ver: DATA.ver, base: nfPick(DATA, Object.keys(DATA.push)) };
nf.base.thresholds.cpu = 90;
nf.draft = JSON.parse(JSON.stringify(nf.base));
nf.draft.thresholds.cpu = null; nf.draft.thresholds.disk = 0.5;
const saved = nfSave(); nf.draft.thresholds.disk = 0.15;
let invalid = false; try {nfSave()} catch(e) { invalid = e.message === "nt.threshold.invalid"; }
console.log(JSON.stringify({saved, invalid, tracked:nfKeys().includes("thresholds.disk")}));
""")
        self.assertEqual(out, {"saved":{"thresholds":{"cpu":None,"disk":0.5}, "ver":got["ver"]},
                               "invalid":True, "tracked":True})

    def test_outage_summary_minimum_and_daily_skip_count(self):
        self.assertTrue(monitor.blip({"args": {"since": 1, "until": 600}}, 10))
        self.assertFalse(monitor.blip({"args": {"minutes": 10}}, 10))
        runs = [{"by": "schedule", "status": "skipped", "why": "busy", "ts": NOW-i*600} for i in range(3)]
        with mock.patch("kaskad.bench.history.runs", return_value={"runs": runs}):
            self.mon.skip_tick(NOW, 4)
            self.mon._send.assert_not_called()
            self.mon.skip_tick(NOW, 3)
            self.mon.skip_tick(NOW, 3)
            self.mon._send.assert_called_once()

    @unittest.skipUnless(shutil.which("node"), "node required")
    def test_panel_presets_update_inputs_and_real_api(self):
        from tests.test_panel_live_s1 import read, run_node
        js = read("app.js")
        parts = [jsparts.const(js, k) for k in ("nfPick", "nfOnOf", "NT_CRIT_SET", "NT_NOISY_SET", "NT_HOLD_STEPS")]
        parts += [jsparts.function(js, k) for k in ("nfBody", "nfHead", "nfThresholdFields")]
        got = json.loads(_dispatch("GET", "/api/notify").body)
        out = run_node(got, "\n".join(parts) + """
const stBot = null, nfBotChip = () => null, nfInfo = () => ({}), t = k => k, nfTri=()=>"mixed",
      icon=()=>null, txt=t, nfHoldLabel=t, buttons={}, inputs={}, document = {}, syncs=[];
function el(tag, attrs={}) {
  const pid = attrs["data-nt-prof"];
  const obj = {dataset:{ntProf:pid}, setAttribute(k,v){this[k]=v},addEventListener(k,v){this[k]=v}};
  if (pid) buttons[pid]=obj;
  if (tag==="input") inputs[attrs.id]=obj;
  return obj;
}
const U = {select:()=>el("select"), input:()=>({})}, nfAll=()=>el("button");
const kinds = Object.keys(DATA.push).filter(k=>k!=="coalesce");
const nf = {specs:DATA.threshold_specs,ver:DATA.ver,base:nfPick(DATA,kinds),draft:nfPick(DATA,kinds),kinds};
const refresh=()=>{for(const fn of syncs) fn(); header.nfSync()};
kinds.forEach(k=>nfThresholdFields(k,refresh,syncs));
const header=nfHead(null,refresh)[0];
const results=["crit","std","all"].map(pid=>{
  buttons[pid].click();
  return [buttons[pid]["aria-pressed"], inputs["nt-threshold-disk"].value, nf.draft.hold_delay_min,
          nf.draft.push.host_cpu,nf.draft.push.exit_degraded,nfBody()];
});
console.log(JSON.stringify({results,n:Object.keys(inputs).length}));
""")
        self.assertEqual(out["n"], len(thresholds.SPECS))
        self.assertEqual([x[:5] for x in out["results"]], [["true", "0.5", 60, False, False],
                                                          ["true", "2", 30, True, False],
                                                          ["true", "5", 0, True, True]])
        self.assertEqual(_dispatch("PUT", "/api/notify", body=out["results"][0][-1]).status, 200)
        self.assertEqual(monitor.read_notify_ext()["thresholds"]["mem"], 3)

    def test_first_enable_only_critical_and_explicit_reset(self):
        old = json.loads(_dispatch("GET", "/api/notify").body)
        self.assertIsNone(old["thresholds"]["mem"])
        self.assertEqual(old["hold_delay_min"], 30)
        st = state.empty()
        model.gw(st)["notify"] = model.initial_notifications()
        state.save(st)
        snapshot.forget()
        got = json.loads(_dispatch("GET", "/api/notify").body)
        self.assertEqual(got["thresholds"]["mem"], 3)
        self.assertEqual(got["hold_delay_min"], 60)
        self.assertEqual(monitor.read_notify_ext()["thresholds"], got["thresholds"])
        self.assertFalse(got["push"]["host_cpu"])
        self.assertTrue(got["push"]["host_mem"])
        res = _dispatch("PUT", "/api/notify", body={"ver": got["ver"], "thresholds": {"mem": None}})
        self.assertEqual(res.status, 200)
        self.assertIsNone(monitor.read_notify_ext()["thresholds"]["mem"])
        self.assertEqual(monitor.read_notify_ext()["thresholds"]["disk"], 0.5)

    def test_queue_retries_only_the_failed_item_and_tail_across_restart(self):
        for index in (0, 1):
            with self.subTest(index=index):
                self.mon._quiet_held = [dict(ts=NOW-i, text=k) for i, k in enumerate("ABC")]
                self.mon._persist()
                self.mon._send = mock.Mock(side_effect=[True] * index + [False])
                self.mon.flush_quiet_held(NOW)
                again = monitor.Monitor(self.app, sync=True)
                again._send = mock.Mock(return_value=True)
                self.assertEqual([item["text"] for item in again._quiet_held], list("ABC"[index:]))
                again.flush_quiet_held(NOW)
                self.assertEqual(again._send.call_args_list, [mock.call(k) for k in "ABC"[index:]])
                self.assertFalse(monitor.Monitor(self.app, sync=True)._quiet_held)

    def _host_events(self, st, sample, now):
        profile = model.initial_notifications()
        ext = self.config(**thresholds.for_node({}, {"gateway": {"notify": profile}})[0])
        st, events = hostmon.evaluate(st, sample, {}, dict(push=profile["push"]), now, 100 + now - NOW)
        health = dict(hostmon.light(st, lang=False), at=now)
        live = {"events": [dict(e, ts=now) for e in events], "host": {"health": health}}
        self.mon._gw_seen = now - 1
        with mock.patch.object(monitor.data, "live_doc", return_value=live), \
                mock.patch.object(monitor, "read_notify_ext", return_value=ext), \
                mock.patch.object(monitor, "push_switches", return_value=profile["push"]):
            self.mon.gw_tick(now)
        return st, events

    def test_max_inode_use_and_shortest_forecast_in_both_mount_orders(self):
        for reverse in (False, True):
            with self.subTest(reverse=reverse):
                self.mon._threshold_state = {}
                self.mon._send.reset_mock()
                st = None
                for i in range(30):
                    fs = []
                    for mount, ffree, minutes in (("/", 15, 90), ("/data", 2, 45)):
                        free = (minutes + 29 - i) * GB
                        fs.append(dict(mount=mount, size=600*GB, free=free, avail=free, files=1000, ffree=ffree))
                    sample = dict(minute=True, fs=fs[::-1] if reverse else fs)
                    if i < 29:
                        st, _ = hostmon.evaluate(st, sample, {}, {}, NOW + 60*i, 100 + 60*i)
                self._host_events(st, sample, NOW + 60*29)
                self.mon._send.assert_called_once()
                text = self.mon._send.call_args.args[0]
                self.assertIn("99.8 ≥ 99", text)
                self.assertIn("0.75 ≤ 1", text)

    def test_site_threshold_does_not_mask_ip_certificate_recovery(self):
        st, _ = self._host_events(None, dict(minute=True, certs=[dict(what="ip", hours_left=3)]), NOW)
        self.mon._send.assert_called_once()
        for cert in (dict(what="ip", hours_left=240), dict(what="site", days_left=60)):
            self.mon._send.reset_mock()
            saved = json.loads(json.dumps(hostmon.to_disk(st)))
            restored = hostmon.from_disk(saved, 3600, NOW+3500)
            _, events = self._host_events(restored, dict(minute=True, certs=[cert]), NOW+3600)
            clear = next(e for e in events if e["kind"] == "host_cert")
            self.assertIsNone(clear["args"]["find"])
            self.assertFalse(thresholds.replaces(clear, {"cert": 2}))
            self.mon._send.assert_called_once()
        st, _ = self._host_events(None, dict(minute=True, certs=[dict(what="site", days_left=1)]), NOW)
        self.mon._send.reset_mock()
        self._host_events(st, dict(minute=True, certs=[dict(what="ip", hours_left=240)]), NOW+3600)
        self.mon._send.assert_not_called()

    def test_empty_limits_snapshot_does_not_rearm_quota_reminder(self):
        self.config(user_quota=90)
        row = dict(user_id="u-12345678", quota_bytes=10*GB, used_bytes=9*GB, period_start=NOW-60)
        with mock.patch.object(limits, "list_limits", side_effect=[[row], [], [row], [dict(row, period_start=NOW+180)]]):
            for i in range(3):
                self.mon.limits_tick(NOW+i*60)
            self.mon._send.assert_called_once()
            self.mon.limits_tick(NOW+180)
            self.assertEqual(self.mon._send.call_count, 2)

    def test_same_second_recovery_is_never_covered_by_a_critical_incident(self):
        from kaskad.gw import live
        for delay in (0, 30):
            with self.subTest(delay=delay):
                self.mon._gw_seen = 0
                self.mon._quiet_held = []
                self.mon._send.reset_mock()
                self.write("/etc/kaskad/panel/notify_ext.json", json.dumps({"hold_delay_min": delay}))
                feed = live.Live()
                snap = {"exits": {"e1": {"state": "off", "reasons": ["dead"]}, "e2": {"state": "ok"}}}
                feed.publish([dict(kind="exit_dead", exit="e1"), dict(kind="exit_alive", exit="e2")],
                             {"e1": "Alpha", "e2": "Bravo"}, {}, snap, NOW)
                with mock.patch.object(monitor.data, "live_doc", return_value=dict(snap, events=feed.events)), \
                        mock.patch.object(monitor, "is_quiet_hours_now", return_value=True):
                    if not delay:
                        self.mon._send.return_value = False
                        self.mon.gw_tick(NOW)
                        self.assertFalse(self.mon._quiet_held)
                        self.mon._send.reset_mock()
                        self.mon._send.return_value = True
                    self.mon.gw_tick(NOW)
                self.assertEqual(len(self.mon._quiet_held), 1)
                self.assertIn("Bravo", self.mon._quiet_held[0]["text"])
                self.assertNotIn("Alpha", self.mon._quiet_held[0]["text"])
                if delay:
                    self.mon._send.assert_not_called()
                    self.assertIn("e1", self.mon._exit_held)
                else:
                    self.mon._send.assert_called_once()
                    self.assertIn("Alpha", self.mon._send.call_args.args[0])
                    self.assertNotIn("Bravo", self.mon._send.call_args.args[0])

    def test_ru_rechecked_after_quiet_hours_across_restart(self):
        self.write("/etc/kaskad/panel/notify_ext.json", json.dumps({
            "thresholds": {"node_ru_offline": 5}, "quiet_hours": {"critical_bypass": False}}))
        down = dict(kind="node_ru_offline", ts=NOW, args=dict(since=NOW))
        for recovered in (True, False):
            self.mon = monitor.Monitor(self.app, sync=True)
            self.mon._send = mock.Mock(return_value=True)
            live = {"events": [down]}
            with mock.patch.object(monitor, "is_quiet_hours_now", return_value=True):
                self.mon.ru_hold_tick(live, NOW+305)
                self.mon._send.assert_not_called()
                self.assertFalse(self.mon._quiet_held)
            again = monitor.Monitor(self.app, sync=True)
            again._send = mock.Mock(return_value=True)
            if recovered:
                live["events"].append(dict(kind="node_ru_online", ts=NOW+400))
            again.ru_hold_tick(live, NOW+8*3600)
            again.ru_hold_tick(live, NOW+8*3600+10)
            self.assertEqual(again._send.call_count, int(not recovered))

    def test_critical_profile_matches_recovery_to_a_reported_protocol_across_restart(self):
        from kaskad.gw import live
        feed = live.Live()
        self.mon._gw_seen = 0
        with mock.patch.object(monitor.data, "live_doc", return_value={"events": feed.events}), \
                mock.patch.object(monitor, "push_switches", return_value=model.initial_notifications()["push"]) as switches:
            for i, (kind, protocol) in enumerate((("inbound_up", "awg"), ("inbound_down", "awg"),
                                                  ("inbound_up", "wg"), ("inbound_up", "awg"),
                                                  ("inbound_up", "awg"), ("inbound_up", "wg"))):
                key = "gw_live.inbound_down" if kind == "inbound_down" else "gw_live.event.inbound_up"
                feed._event(kind, key, {"title": protocol}, NOW+i, inbound=protocol)
                if i == 2:
                    self.mon = monitor.Monitor(self.app, sync=True)
                    self.mon._send = mock.Mock(return_value=True)
                if i == 5:
                    switches.return_value = {}
                self.mon._send.reset_mock()
                self.mon.gw_tick(NOW+i)
                self.assertEqual(self.mon._send.call_count, int(i in (1, 3, 5)), (i, kind, protocol))

    def test_quiet_bypass_for_direct_checks_and_core_status(self):
        from kaskad.gw import xray
        self.write("/etc/kaskad/panel/notify_ext.json", '{"quiet_hours":{"critical_bypass":false}}')
        check = dict(ip="192.0.2.1", cooldown=60, threshold=100)
        with mock.patch.object(monitor, "is_quiet_hours_now", return_value=True) as quiet, \
                mock.patch.object(monitor, "cfg_news", return_value=(["source"], "conf")), \
                mock.patch.object(monitor, "addr_news", return_value=(["device"], "addr")), \
                mock.patch.object(monitor.monitors, "set_last_alert"), \
                mock.patch.object(xray, "core_activation", return_value={"id": "retry"}), \
                mock.patch.object(xray, "core_warning", return_value="warning"), \
                mock.patch.object(xray, "load_prefs", return_value={"auto_check": True}), \
                mock.patch.object(xray, "weekly_news", return_value=(None, None)) as weekly:
            for i in range(monitor.FAILS):
                self.mon.judge(check, None, NOW+i)
            self.mon.cfg_tick(NOW)
            self.mon.addr_tick(NOW)
            self.mon.xray_tick(NOW)
            self.mon._send.assert_not_called()
            weekly.assert_not_called()
            self.write("/etc/kaskad/panel/notify_ext.json", '{"quiet_hours":{"critical_bypass":true}}')
            self.mon.judge(check, None, NOW+30)
            self.mon.cfg_tick(NOW+30)
            self.mon.addr_tick(NOW+30)
            self.mon.xray_tick(NOW+30)
            self.assertEqual(self.mon._send.call_count, 3)
            weekly.assert_not_called()
            quiet.return_value = False
            self.mon.cfg_tick(NOW+60)
            self.mon.addr_tick(NOW+60)
            self.mon.xray_tick(NOW+60)
            self.assertEqual(self.mon._send.call_count, 4)
            self.mon._send.assert_called_with("addr")
            weekly.assert_called_once()

    def test_quiet_blocks_instant_host_alert_without_gateway(self):
        from kaskad.gw import hostprobe
        self.app.cfg = SimpleNamespace(chat_id=1, token=True)
        self.mon.host.send = self.mon._send
        self.write("/etc/kaskad/panel/notify_ext.json", '{"quiet_hours":{"critical_bypass":false}}')
        fs = [dict(mount="/", size=100*GB, free=GB, avail=GB)]
        with mock.patch.object(monitor, "is_quiet_hours_now", return_value=True), \
                mock.patch.object(hostprobe, "cert_sig", return_value=None), \
                mock.patch.object(hostprobe, "read", return_value={"fs": fs, "minute": True}):
            self.assertTrue(self.mon.host_tick(NOW, 100))
            self.mon._send.assert_not_called()
        self.assertEqual(len(self.mon._quiet_held), 1)
        self.mon.flush_quiet_held(NOW+7200)
        self.mon._send.assert_called_once()


class MirroredEvents(RootCase):
    def setUp(self):
        super().setUp()
        self.cfg = dict(push=dict(model.NOTIFY_PUSH), thresholds={}, hold_delay_min=120,
                        quiet_hours={"enabled": False, "critical_bypass": True})
        self.fall = dict(id=1, ts=NOW, kind="exit_dead", exit="e-test")
        self.back = dict(id=2, ts=NOW+60, kind="exit_alive", exit="e-test")

    def visible(self, rows, at=NOW, **doc):
        from kaskad.notify import feed
        return feed.select(doc, rows, self.cfg, now=at, cleared=0)

    def test_short_pair_delayed_alarm_and_muted_exits(self):
        self.assertEqual(self.visible([self.fall], NOW+7199), ([], {1}))
        self.assertEqual(self.visible([self.fall, self.back], NOW+9000), ([], set()))
        self.assertEqual(self.visible([self.fall], NOW+7200), ([self.fall], set()))
        self.assertEqual(self.visible([self.fall], NOW+7201, exits={"e-test": {"mute_notify":True}}), ([], set()))
        recovered = dict(self.back, ts=NOW+7500)
        self.assertEqual(self.visible([self.fall, recovered], NOW+7600)[0], [self.fall, recovered])
        self.cfg["push"]["exit_alive"] = False
        self.assertEqual(self.visible([self.fall, recovered], NOW+7600)[0], [self.fall])

    def test_quiet_hours_keep_history_and_allow_critical(self):
        self.cfg["hold_delay_min"] = 0
        cpu = dict(id=3, ts=NOW, kind="host_cpu")
        old = dict(cpu, id=4, ts=NOW-600)
        with mock.patch.object(monitor, "is_quiet_hours_now", side_effect=lambda ts,q: ts >= NOW):
            self.assertEqual(self.visible([old, cpu, self.fall]), ([old, self.fall], {3}))
            self.cfg["quiet_hours"]["critical_bypass"] = False
            self.assertEqual(self.visible([self.fall]), ([], {1}))
        self.assertEqual(self.visible([cpu], NOW+3600), ([cpu], set()))

    def test_replaces_automatic_alert_and_keeps_only_matching_threshold(self):
        from kaskad.notify import feed
        self.cfg["thresholds"] = {"cpu": 90}
        cpu = dict(id=3, ts=NOW, kind="host_cpu", args={"push":True, "check":"cpu"})
        self.assertEqual(self.visible([cpu])[0], [])
        feed.record("host_cpu", "<b>CPU</b> &gt; 90%", NOW, metric="cpu", limit=90)
        rows = feed.source({"events":[cpu]}, NOW)
        self.assertEqual([e["text"] for e in self.visible(rows)[0]], ["CPU > 90%"])
        self.cfg["thresholds"]["cpu"] = 99
        self.assertEqual(self.visible(rows)[0], [])
        self.cfg["thresholds"] = {}
        self.cfg["push"]["host_cpu"] = False
        self.assertEqual(self.visible(rows)[0], [])
