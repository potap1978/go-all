"""Debounce unhealthy exits across ticks and monitor restarts."""
import json
from unittest import mock

from kaskad.bot import monitor
from kaskad.gw import xray
from tests.bot.test_monitor import S1PushCase, ev


class HoldTest(S1PushCase):
    def event(self, kind, ts):
        return dict(ev(kind, ts, name="Helsinki"), exit="e-1234567890")

    def delay(self, minutes):
        self.write("/etc/kaskad/panel/notify_ext.json", json.dumps({"hold_delay_min": minutes}))

    def test_default_wait_recovery_and_repeat(self):
        t = self.now
        self.live([self.event("exit_dead", t)])
        self.mon.gw_tick(t)
        self.assertFalse(self.gw_texts())
        self.assertTrue(self.stored()["exit_held"])
        mon = monitor.Monitor(self.app, sync=True)
        self.live([self.event("exit_dead", t + 60)])
        mon.gw_tick(t + 1799)
        self.assertFalse(self.gw_texts())
        mon.gw_tick(t + 1800)
        mon.gw_tick(t + 1810)
        self.assertEqual(len(self.gw_texts()), 1)
        self.assertFalse(self.stored()["exit_held"])
        self.live([self.event("exit_alive", t + 2000)])
        mon.gw_tick(t + 2000)
        self.assertEqual(len(self.gw_texts()), 2)

    def test_brief_outage_and_muted_exit_cancel(self):
        t = self.now
        self.live([self.event("exit_degraded", t), self.event("exit_recovered", t + 40)])
        self.mon.gw_tick(t + 60)
        self.live([self.event("exit_dead", t + 90)])
        self.mon.gw_tick(t + 100)
        self.switches(exit_dead=False)
        self.mon.gw_tick(t + 2000)
        self.assertFalse(self.gw_texts())
        self.assertFalse(self.stored()["exit_held"])

    def test_zero_and_two_hours_with_delivery_retry(self):
        t = self.now
        self.delay(120)
        self.live([self.event("exit_dead", t)])
        self.mon.gw_tick(t)
        self.mon.gw_tick(t + 7199)
        self.assertFalse(self.gw_texts())
        with mock.patch.object(self.mon, "_send", return_value=False):
            self.mon.gw_tick(t + 7200)
        self.mon.gw_tick(t + 7210)
        self.assertEqual(len(self.gw_texts()), 1)
        self.delay(0)
        self.live([self.event("exit_degraded", t + 7220)])
        self.mon.gw_tick(t + 7220)
        self.assertEqual(len(self.gw_texts()), 2)

    def test_quiet_recovery_does_not_release_stale_degraded_alert(self):
        self.delay(5)
        t = self.now
        self.live([self.event("exit_degraded", t)])
        with mock.patch.object(monitor, "is_quiet_hours_now", return_value=True):
            self.mon.gw_tick(t)
            self.mon.gw_tick(t + 301)
        self.live([self.event("exit_recovered", t + 400)])
        self.mon.gw_tick(t + 400)
        self.assertFalse(self.gw_texts())
        self.assertFalse(self.stored()["exit_held"])

    def test_delayed_incident_resolved_between_ticks_retries_the_pair(self):
        # The panel already shows both lines once an incident reached the configured duration.
        self.delay(5)
        t = self.now
        self.live([self.event("exit_dead", t)])
        self.mon.gw_tick(t + 299)
        self.live([self.event("exit_alive", t + 301)])
        with mock.patch.object(self.mon, "_send", return_value=False) as failed:
            self.mon.gw_tick(t + 304)
            failed.assert_called_once()
        self.assertTrue(self.stored()["exit_held"])
        mon = monitor.Monitor(self.app, sync=True)
        mon.gw_tick(t + 310)
        mon.gw_tick(t + 322)
        self.assertEqual(len(self.gw_texts()), 1)
        self.assertEqual(self.gw_texts()[0].split("Шлюз", 1)[1].count("Helsinki"), 2)
        self.assertFalse(self.stored()["exit_held"])

    def test_same_second_distinct_ids_survive_restart_and_retry(self):
        self.delay(0)
        t = self.now
        first = self.event("exit_dead", t)
        second = dict(self.event("exit_standby", t), id=first["id"] + 1)
        self.live([first])
        self.mon.gw_tick(t)
        self.live([first, second])
        mon = monitor.Monitor(self.app, sync=True)
        with mock.patch.object(mon, "_send", return_value=False) as fail:
            mon.gw_tick(t + 10)
            fail.assert_called_once()
        mon.gw_tick(t + 20)
        again = monitor.Monitor(self.app, sync=True)
        again.gw_tick(t + 30)
        self.assertEqual(len(self.gw_texts()), 2)
        self.assertEqual(self.gw_texts()[1].split("Шлюз", 1)[1].count("Helsinki"), 1)

    def test_long_incident_and_recovery_in_one_snapshot(self):
        self.delay(5)
        t = self.now
        self.live([self.event("exit_degraded", t), self.event("exit_recovered", t + 300)])
        self.mon.gw_tick(t + 305)
        self.assertEqual(sum(text.split("Шлюз", 1)[1].count("Helsinki") for text in self.gw_texts()), 2)

    def test_long_incident_before_standby_is_not_dropped(self):
        self.delay(5)
        t = self.now
        self.live([self.event("exit_dead", t), self.event("exit_standby", t + 301)])
        self.mon.gw_tick(t + 305)
        self.assertEqual(sum(text.split("Шлюз", 1)[1].count("Helsinki") for text in self.gw_texts()), 2)

    def test_delayed_incident_muted_before_recovery_is_not_replayed(self):
        self.delay(5)
        t = self.now
        self.live([self.event("exit_dead", t)])
        self.mon.gw_tick(t)
        recovery = self.event("exit_alive", t + 310)
        recovery["args"]["push"] = False
        self.live([recovery])
        self.mon.gw_tick(t + 312)
        self.assertFalse(self.gw_texts())
        self.assertFalse(self.stored()["exit_held"])

    def test_core_warning_sent_once_even_when_release_checks_disabled(self):
        doc = {"id": "a1", "state": "restored", "version": xray.XRAY_VERSION}
        with mock.patch.object(xray, "core_activation", return_value=doc), mock.patch.object(
                self.mon, "_send", return_value=True) as send:
            self.mon.xray_tick()
            self.mon.xray_tick()
            send.assert_called_once()
            self.assertEqual(self.stored()["core_sent"], "a1")
