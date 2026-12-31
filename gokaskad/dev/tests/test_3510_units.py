"""Regression tests for 3.5.10: systemd lifecycle of timers, oneshots and removed units.

- kaskad-node-compat.service is a static oneshot (no [Install], no RemainAfterExit) run only by its timer; heal-compat
  drops the legacy enable symlink, enables the timer even without WhiteVPN/HostGuard and starts one run now;
  clear_compat resets the failed state of the removed units.
- kaskad-node-docker-lock.service (RemainAfterExit=yes) is stopped (disable --now) and reset-failed on removal.
- «static»/«indirect» from ``systemctl is-enabled`` is not «enabled» (units.status, gsys.unit_enabled, tunnel.is_enabled).
- gsys.remove_unit, tunnel.remove_units, units.remove and rules/timer.stop stop the oneshot of a timer and reset-failed.
- Inbound.apply disables a unit that is stopped or failed but still enabled.
"""

import json
import os
import shutil
import tempfile
import unittest
from unittest import mock

from kaskad import units
from kaskad.gw import sys as gsys
from kaskad.gw.inbounds import base, tunnel
from kaskad.gw.nodes import agent
from kaskad.rules import timer as rtimer
from kaskad.sysrun import Result
from tests.helpers import RootCase
from tests.test_nodes_agent import AgentCase


class _Runner(object):
    """Records every argv; ``answers`` maps a tuple prefix of argv to (rc, out)."""

    def __init__(self, answers=None):
        self.calls = []
        self.answers = answers or {}

    def run(self, argv, input=None, check=False, timeout=60, env=None):
        self.calls.append(list(argv))
        for n in range(len(argv), 0, -1):
            hit = self.answers.get(tuple(argv[:n]))
            if hit is not None:
                return Result(argv, hit[0], hit[1], "")
        return Result(argv, 0, "", "")

    def which(self, name):
        return "/usr/bin/" + name

    def systemctl(self):
        return [c[1:] for c in self.calls if c and c[0] == "systemctl"]

    def index(self, *argv):
        return self.systemctl().index(list(argv))


class CompatUnitTextTest(unittest.TestCase):
    def test_compat_service_is_static_timer_driven_oneshot(self):
        text = agent.COMPAT_SERVICE_TEXT
        self.assertIn("Type=oneshot\n", text)
        self.assertNotIn("[Install]", text)
        self.assertNotIn("WantedBy=", text)
        # RemainAfterExit=yes would keep the unit active (exited) and OnUnitActiveSec would never fire again
        self.assertNotIn("RemainAfterExit", text)
        self.assertIn("OnBootSec=30s\n", agent.COMPAT_TIMER_TEXT)
        self.assertIn("OnUnitActiveSec=2min\n", agent.COMPAT_TIMER_TEXT)
        self.assertIn("Unit=%s\n" % agent.COMPAT_SERVICE, agent.COMPAT_TIMER_TEXT)
        self.assertIn("WantedBy=timers.target\n", agent.COMPAT_TIMER_TEXT)
        # the docker lock keeps RemainAfterExit=yes (restores rules once at boot) and its [Install]
        self.assertIn("RemainAfterExit=yes\n", agent.DOCKER_LOCK_UNIT_TEXT)


class _RecEnv(object):
    """agent.run: systemctl calls recorded and answered 0, everything else by the fallback."""

    def __init__(self, fallback):
        self.fallback = fallback
        self.systemctl = []

    def run(self, argv, stdin=None, timeout=60):
        if argv and argv[0] == "systemctl":
            self.systemctl.append(list(argv[1:]))
            return 0, "", ""
        return self.fallback(argv, stdin=stdin, timeout=timeout)


class CompatLifecycleTest(AgentCase):
    REQ = {"contract": 1, "ru_v4": ["203.0.113.10"], "ru_v6": [], "udp_ports": [51820], "tcp_ports": [443],
           "need_v6": False, "ssh_port": 22, "ufw_enable": False, "domain_tls": False}

    def test_heal_without_whitevpn_enables_timer_not_service_and_starts_once(self):
        env = _RecEnv(agent.run)
        with mock.patch.object(agent, "run", side_effect=env.run):
            doc = self.call("heal-compat", json.dumps(self.REQ).encode("ascii"))
        self.assertTrue(doc["ok"], doc)
        self.assertIn("compat_service", doc["fixed"])
        sc = env.systemctl
        # never «enable kaskad-node-compat.service»: the oneshot is static now
        self.assertNotIn(["enable", agent.COMPAT_SERVICE], sc)
        self.assertNotIn(["enable", "--now", agent.COMPAT_SERVICE], sc)
        # the legacy ≤3.5.9 symlink is dropped, the timer is the only trigger (boot included), one run right now
        i_dis = sc.index(["disable", agent.COMPAT_SERVICE])
        i_tim = sc.index(["enable", "--now", agent.COMPAT_TIMER])
        i_run = sc.index(["start", "--no-block", agent.COMPAT_SERVICE])
        self.assertLess(sc.index(["daemon-reload"]), i_dis)
        self.assertLess(i_dis, i_tim)
        self.assertLess(i_tim, i_run)
        self.assertTrue(doc["timer"])
        with open(self.R + agent.COMPAT_UNIT, encoding="ascii") as fh:
            self.assertNotIn("[Install]", fh.read())

    def test_clear_compat_timer_first_then_service_then_reset_failed(self):
        for rel, text in ((agent.COMPAT_UNIT, agent.COMPAT_SERVICE_TEXT), (agent.COMPAT_TIMER_UNIT, agent.COMPAT_TIMER_TEXT)):
            os.makedirs(os.path.dirname(self.R + rel), exist_ok=True)
            with open(self.R + rel, "w", encoding="ascii") as fh:
                fh.write(text)
        env = _RecEnv(lambda argv, stdin=None, timeout=60: (0, "", ""))
        with mock.patch.object(agent, "run", side_effect=env.run):
            agent.clear_compat()
        sc = env.systemctl
        i_t = sc.index(["disable", "--now", agent.COMPAT_TIMER])
        i_s = sc.index(["disable", "--now", agent.COMPAT_SERVICE])
        i_r = sc.index(["daemon-reload"])
        i_f = sc.index(["reset-failed", agent.COMPAT_SERVICE, agent.COMPAT_TIMER])
        self.assertLess(i_t, i_s)
        self.assertLess(i_s, i_r)
        self.assertLess(i_r, i_f)
        self.assertFalse(os.path.lexists(self.R + agent.COMPAT_UNIT))
        self.assertFalse(os.path.lexists(self.R + agent.COMPAT_TIMER_UNIT))

    def test_remove_docker_lock_stops_remain_after_exit_unit_and_resets(self):
        os.makedirs(os.path.dirname(self.R + agent.DOCKER_LOCK_UNIT), exist_ok=True)
        with open(self.R + agent.DOCKER_LOCK_UNIT, "w", encoding="ascii") as fh:
            fh.write(agent.DOCKER_LOCK_UNIT_TEXT)
        env = _RecEnv(lambda argv, stdin=None, timeout=60: (0, "", ""))
        with mock.patch.object(agent, "run", side_effect=env.run):
            agent._remove_docker_lock_persistence()
        sc = env.systemctl
        self.assertNotIn(["disable", agent.DOCKER_LOCK_SERVICE], sc)       # a bare disable left «active (exited)»
        i_d = sc.index(["disable", "--now", agent.DOCKER_LOCK_SERVICE])
        i_r = sc.index(["daemon-reload"])
        i_f = sc.index(["reset-failed", agent.DOCKER_LOCK_SERVICE])
        self.assertLess(i_d, i_r)
        self.assertLess(i_r, i_f)
        self.assertFalse(os.path.lexists(self.R + agent.DOCKER_LOCK_UNIT))


class EnabledStatesTest(RootCase):
    def test_static_and_indirect_are_not_enabled(self):
        for out, rc, want in (("enabled\n", 0, True), ("enabled-runtime\n", 0, True), ("alias\n", 0, True),
                              ("static\n", 0, False), ("indirect\n", 0, False), ("generated\n", 0, False),
                              ("disabled\n", 1, False), ("masked\n", 1, False), ("", 1, False)):
            r = _Runner({("systemctl", "is-enabled"): (rc, out), ("systemctl", "is-active"): (3, "inactive\n")})
            self.assertIs(gsys.unit_enabled(r, "kaskad-x.service"), want, out)
            self.assertIs(tunnel.is_enabled(r, "kaskad-x.service"), want, out)
            st = units.status(r)
            for name in units.UNITS:
                self.assertIs(st[name]["enabled"], want, (name, out))
                self.assertIs(st[name]["active"], False)

    def test_net_watch_service_static_reports_not_enabled(self):
        r = _Runner({("systemctl", "is-enabled", units.WATCH_SERVICE): (0, "static\n"),
                     ("systemctl", "is-enabled"): (0, "enabled\n"),
                     ("systemctl", "is-active", units.WATCH_SERVICE): (3, "inactive\n"),
                     ("systemctl", "is-active"): (0, "active\n")})
        st = units.status(r)
        self.assertEqual(st[units.WATCH_SERVICE], {"enabled": False, "active": False})
        self.assertEqual(st[units.WATCH_TIMER], {"enabled": True, "active": True})


class RemoveUnitsTest(RootCase):
    def _unit(self, name):
        return self.write("/etc/systemd/system/" + name, "[Unit]\n", 0o644)

    def test_gsys_remove_timer_stops_its_oneshot_and_resets(self):
        self._unit("kaskad-exit-sub.timer")
        r = _Runner()
        self.assertTrue(gsys.remove_unit(r, "kaskad-exit-sub.timer"))
        i_d = r.index("disable", "--now", "kaskad-exit-sub.timer")
        i_s = r.index("stop", "--no-block", "kaskad-exit-sub.service")
        i_r = r.index("daemon-reload")
        i_f = r.index("reset-failed", "kaskad-exit-sub.timer", "kaskad-exit-sub.service")
        self.assertLess(i_d, i_s)
        self.assertLess(i_s, i_r)
        self.assertLess(i_r, i_f)
        self.assertFalse(os.path.lexists(self.path("/etc/systemd/system/kaskad-exit-sub.timer")))

    def test_gsys_remove_service_resets_without_companion(self):
        self._unit("kaskad-exit-sub.service")
        r = _Runner()
        self.assertTrue(gsys.remove_unit(r, "kaskad-exit-sub.service"))
        self.assertLess(r.index("daemon-reload"), r.index("reset-failed", "kaskad-exit-sub.service"))
        self.assertFalse([c for c in r.systemctl() if c[:1] == ["stop"]])

    def test_gsys_remove_absent_unit_no_reload_no_reset(self):
        r = _Runner()
        self.assertFalse(gsys.remove_unit(r, "kaskad-gone.timer"))
        self.assertNotIn(["daemon-reload"], r.systemctl())
        self.assertFalse([c for c in r.systemctl() if c[:1] == ["stop"]])
        self.assertFalse([c for c in r.systemctl() if c[:1] == ["reset-failed"]])

    def test_gsys_remove_timer_stop_companion_false_keeps_self_service(self):
        self._unit("kaskad-bench-sched.timer")
        self._unit("kaskad-bench-sched.service")
        r = _Runner()
        self.assertTrue(gsys.remove_unit(r, "kaskad-bench-sched.timer", stop_companion=False))
        self.assertIn(["disable", "--now", "kaskad-bench-sched.timer"], r.systemctl())
        self.assertFalse([c for c in r.systemctl() if c[:1] == ["stop"]])
        self.assertLess(r.index("daemon-reload"), r.index("reset-failed", "kaskad-bench-sched.timer"))

    def test_tunnel_remove_units_stops_oneshot_and_resets_after_reload(self):
        self._unit("kaskad-gw-tt-watch.timer")
        self._unit("kaskad-gw-tt-watch.service")
        r = _Runner()
        tunnel.remove_units(r, ["kaskad-gw-tt-watch.timer", "kaskad-gw-tt-watch.service", "kaskad-gw-none.service"])
        i_t = r.index("disable", "--now", "kaskad-gw-tt-watch.timer")
        i_s = r.index("stop", "--no-block", "kaskad-gw-tt-watch.service")
        i_r = r.index("daemon-reload")
        i_f = r.index("reset-failed", "kaskad-gw-tt-watch.timer", "kaskad-gw-tt-watch.service")
        self.assertLess(i_t, i_s)
        self.assertLess(i_s, i_r)
        self.assertLess(i_r, i_f)
        self.assertEqual(r.systemctl().count(["daemon-reload"]), 1)
        self.assertNotIn(["disable", "--now", "kaskad-gw-none.service"], r.systemctl())

    def test_units_remove_stops_watch_oneshot_and_resets_all(self):
        for name in units.UNITS:
            self._unit(name)
        r = _Runner()
        out = units.remove(r)
        self.assertEqual(sorted(out["removed"]), sorted(units.UNITS))
        i_w = r.index("stop", "--no-block", units.WATCH_SERVICE)
        i_r = r.index("daemon-reload")
        i_f = r.index("reset-failed", *units.UNITS)
        self.assertLess(r.index("disable", "--now", units.WATCH_TIMER), i_w)
        self.assertLess(i_w, i_r)
        self.assertLess(i_r, i_f)

    def test_rules_timer_stop_stops_inflight_oneshots(self):
        for name in rtimer.UNITS:
            self._unit(name)
        r = _Runner()
        self.assertTrue(rtimer.stop(r))
        for t in rtimer.TIMERS:
            self.assertIn(["disable", "--now", t], r.systemctl())
        for s in (rtimer.SERVICE, rtimer.LOAD_SERVICE):
            self.assertLess(r.index("disable", "--now", rtimer.LOAD_TIMER), r.index("stop", "--no-block", s))
        self.assertIn(["reset-failed", rtimer.TIMER, rtimer.LOAD_TIMER, rtimer.SERVICE, rtimer.LOAD_SERVICE],
                      r.systemctl())

    def test_rules_timer_stop_nothing_installed(self):
        r = _Runner()
        self.assertFalse(rtimer.stop(r))
        self.assertEqual(r.systemctl(), [])


class _Plain(base.Inbound):
    kind = "zz3510"

    def wanted(self, st):
        return False


class InboundApplyStopTest(RootCase):
    def test_stopped_but_enabled_unit_is_disabled(self):
        u = "kaskad-gw-zz3510.service"
        r = _Runner({("systemctl", "is-active", u): (3, "failed\n"), ("systemctl", "is-enabled", u): (0, "enabled\n")})
        res = _Plain().apply({}, {}, r)
        self.assertIn(["disable", "--now", u], r.systemctl())
        self.assertEqual(res["action"], "off")          # nothing was running: «off», but the boot link is gone

    def test_disabled_and_inactive_unit_is_left_alone(self):
        u = "kaskad-gw-zz3510.service"
        r = _Runner({("systemctl", "is-active", u): (3, "inactive\n"), ("systemctl", "is-enabled", u): (1, "disabled\n")})
        res = _Plain().apply({}, {}, r)
        self.assertNotIn(["disable", "--now", u], r.systemctl())
        self.assertEqual(res["action"], "off")

    def test_active_unit_is_stopped(self):
        u = "kaskad-gw-zz3510.service"
        r = _Runner({("systemctl", "is-active", u): (0, "active\n"), ("systemctl", "is-enabled", u): (0, "enabled\n")})
        res = _Plain().apply({}, {}, r)
        self.assertIn(["disable", "--now", u], r.systemctl())
        self.assertEqual(res["action"], "stopped")


if __name__ == "__main__":
    unittest.main()
