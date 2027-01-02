"""Regression tests for cgroup v2 MemoryHigh / MemoryMax limits (fix-3511-limits).

Covers:
  - Probe systemd units (kaskad-gw-probe.service, kaskad-gw-probe@.service) and single-source-of-truth constants
  - Probe speed queue transient unit (kaskad-gw-speedq.service)
  - unit_refresh upgrade propagation for pre-existing probe units (96M -> 192M/256M)
  - Partner browser transient unit (k3-partner-login-*.service): dynamic MemAvailable tiers,
    MemoryHigh < MemoryMax, MemorySwapMax=0 security invariant, TasksMax >= 256
  - Server benchmark transient unit (kaskad-bench-*.service): MemoryHigh=256M, MemoryMax=384M
  - Persistent bounded units (kaskad-panel.service, kaskad-gw-tt.service, kaskad-gw-ttc@.service): MemoryHigh < MemoryMax
"""

import os
from pathlib import Path
import re
import unittest
from unittest import mock

from kaskad import paths, sysrun, unit_refresh, util
from kaskad.bench import run as bench_run
from kaskad.exit_providers import interactive
from kaskad.gw import exit_tt
from kaskad.gw import sys as gsys
from kaskad.gw.inbounds import tt as tt_inbound
from kaskad.gw.probe import queue as probe_queue
from kaskad.gw.probe import unit as probe_unit
from kaskad.panel import cli as panel_cli
from kaskad.panel import conf as panel_conf
from tests.helpers import RootCase


def _parse_mib(spec):
    m = re.fullmatch(r"(\d+)M", spec)
    if not m:
        raise AssertionError("expected <N>M, got %r" % (spec,))
    return int(m.group(1))


def _unit_prop(text, key):
    for line in text.splitlines():
        s = line.strip()
        if s.startswith(key + "="):
            return s.split("=", 1)[1]
    return None


def _systemd_run_props(argv):
    props = {}
    i = 0
    while i < len(argv):
        tok = argv[i]
        if tok == "-p" and i + 1 < len(argv):
            k, _, v = argv[i + 1].partition("=")
            props[k] = v
            i += 2
            continue
        if tok.startswith("--property="):
            k, _, v = tok.split("=", 1)[1].partition("=")
            props[k] = v
        i += 1
    return props


class ProbeLimitsTest(unittest.TestCase):
    def test_single_source_of_truth_constants(self):
        self.assertEqual(probe_unit.MEMORY_HIGH, "192M")
        self.assertEqual(probe_unit.MEMORY_MAX, "256M")
        self.assertEqual(probe_unit.MEMORY_MAX_BYTES, 256 * 1024 ** 2)
        self.assertLess(_parse_mib(probe_unit.MEMORY_HIGH), _parse_mib(probe_unit.MEMORY_MAX))

    def test_probe_service_and_template_limits(self):
        for text in (probe_unit.service_text(), probe_unit.template_text()):
            self.assertEqual(_unit_prop(text, "MemoryHigh"), probe_unit.MEMORY_HIGH)
            self.assertEqual(_unit_prop(text, "MemoryMax"), probe_unit.MEMORY_MAX)
            self.assertNotIn("MemoryMax=96M", text)
            self.assertLess(text.index("MemoryHigh="), text.index("MemoryMax="))

    def test_probe_queue_uses_unit_constants(self):
        argv = probe_queue.command("0123456789", 4, 10, 8, lib="/opt/kaskad/lib/current")
        props = _systemd_run_props(argv)
        self.assertEqual(props.get("MemoryHigh"), probe_unit.MEMORY_HIGH)
        self.assertEqual(props.get("MemoryMax"), probe_unit.MEMORY_MAX)
        self.assertNotIn("--property=MemoryMax=96M", argv)


class ProbeUnitRefreshUpgradeTest(RootCase):
    def setUp(self):
        super().setUp()
        os.makedirs(paths.systemd_dir(), exist_ok=True)
        self.runner = sysrun.FakeRunner()
        self.runner.on(["systemctl"], (0, "", ""))

    def test_unit_refresh_upgrades_legacy_96m_probe_units(self):
        legacy_svc = probe_unit.service_text().replace(
            "MemoryHigh=%s\nMemoryMax=%s" % (probe_unit.MEMORY_HIGH, probe_unit.MEMORY_MAX),
            "MemoryMax=96M",
        )
        legacy_tpl = probe_unit.template_text().replace(
            "MemoryHigh=%s\nMemoryMax=%s" % (probe_unit.MEMORY_HIGH, probe_unit.MEMORY_MAX),
            "MemoryMax=96M",
        )
        self.assertIn("MemoryMax=96M", legacy_svc)
        self.assertNotIn("MemoryHigh=", legacy_svc)
        util.atomic_write(gsys.unit_path(probe_unit.SERVICE), legacy_svc, 0o644)
        util.atomic_write(gsys.unit_path(probe_unit.TEMPLATE), legacy_tpl, 0o644)

        res = unit_refresh.refresh(self.runner)
        self.assertEqual(sorted(res["written"]), sorted([probe_unit.SERVICE, probe_unit.TEMPLATE]))
        self.assertEqual(res["restarted"], [])
        self.assertEqual(res["left"], [])
        for name, expected in ((probe_unit.SERVICE, probe_unit.service_text()),
                               (probe_unit.TEMPLATE, probe_unit.template_text())):
            disk = util.read_text(gsys.unit_path(name))
            self.assertEqual(disk, expected)
            self.assertEqual(_unit_prop(disk, "MemoryHigh"), "192M")
            self.assertEqual(_unit_prop(disk, "MemoryMax"), "256M")
        self.assertEqual([a[1:] for a in self.runner.commands(["systemctl"])], [["daemon-reload"]])

        # Idempotent on a second refresh: nothing rewritten, no extra daemon-reload.
        res2 = unit_refresh.refresh(self.runner)
        self.assertEqual(res2["written"], [])
        self.assertEqual(len(self.runner.commands(["systemctl"])), 1)


class PartnerBrowserLimitsTest(unittest.TestCase):
    TIERS = (
        # (MemAvailable MiB, expected login MiB, expected workspace MiB)
        (512, 384, 384),
        (700, 384, 384),
        (831, 384, 384),
        (832, 448, 448),
        (895, 448, 448),
        (896, 448, 480),
        (1151, 448, 480),
        (1152, 512, 512),
        (1279, 512, 512),
        (1280, 512, 640),
        (1599, 512, 640),
        (1600, 640, 768),
        (4096, 640, 768),
    )

    def _meminfo(self, avail_mib):
        return "MemTotal:       %d kB\nMemAvailable:   %d kB\n" % (avail_mib * 2 * 1024, avail_mib * 1024)

    def test_mem_available_tiers_login_and_workspace(self):
        for avail_mib, want_login, want_ws in self.TIERS:
            with self.subTest(avail_mib=avail_mib), \
                    mock.patch.object(Path, "read_text", return_value=self._meminfo(avail_mib)), \
                    mock.patch.object(interactive, "_separate", return_value=True):
                login_mem = interactive._login_memory()
                ws_mem = interactive._workspace_memory()
                self.assertEqual(login_mem, want_login)
                self.assertEqual(ws_mem, want_ws)
                self.assertGreaterEqual(ws_mem, login_mem)

                for workspace, want_max, want_tasks in ((False, want_login, "256"), (True, want_ws, "512")):
                    argv = interactive._unit(["/usr/bin/python3", "-I"], workspace=workspace)
                    props = _systemd_run_props(argv)
                    self.assertEqual(props.get("MemoryMax"), "%dM" % want_max)
                    self.assertEqual(props.get("MemorySwapMax"), "0")
                    self.assertEqual(props.get("TasksMax"), want_tasks)
                    high = _parse_mib(props["MemoryHigh"])
                    self.assertLess(high, want_max)
                    self.assertEqual(high, int(want_max * 0.85))
                    self.assertGreaterEqual(high / float(want_max), 0.80)
                    self.assertLessEqual(high / float(want_max), 0.86)
                    unit_flag = next(a for a in argv if a.startswith("--unit="))
                    self.assertRegex(unit_flag, r"^--unit=k3-partner-login-[0-9a-f]{16}\.service$")

    def test_meminfo_error_falls_back_to_safe_floor(self):
        for side_effect in (OSError("no proc"), "MemTotal: 1024000 kB\n", "MemAvailable: bad\n"):
            patch_kw = {"side_effect": side_effect} if isinstance(side_effect, Exception) else {"return_value": side_effect}
            with self.subTest(case=repr(side_effect)), \
                    mock.patch.object(Path, "read_text", **patch_kw), \
                    mock.patch.object(interactive, "_separate", return_value=True):
                self.assertEqual(interactive._login_memory(), 384)
                self.assertEqual(interactive._workspace_memory(), 384)
                props = _systemd_run_props(interactive._unit(["/usr/bin/python3", "-I"], workspace=False))
                self.assertEqual(props["MemoryMax"], "384M")
                self.assertEqual(props["MemoryHigh"], "326M")
                self.assertEqual(props["MemorySwapMax"], "0")
                self.assertEqual(props["TasksMax"], "256")

    def test_pilot_mode_runtime_and_security_invariants(self):
        with mock.patch.object(Path, "read_text", return_value=self._meminfo(1600)), \
                mock.patch.object(interactive, "_separate", return_value=True):
            props = _systemd_run_props(interactive._unit(["/usr/bin/python3", "-I"], pilot=True, workspace=False))
            self.assertEqual(props["RuntimeMaxSec"], "1820s")
            self.assertEqual(props["MemoryMax"], "640M")
            self.assertEqual(props["MemoryHigh"], "544M")
            self.assertEqual(props["MemorySwapMax"], "0")
            self.assertEqual(props["TasksMax"], "256")
            self.assertEqual(props["NoNewPrivileges"], "yes")


class BenchLimitsTest(unittest.TestCase):
    def test_bench_props_and_command(self):
        self.assertEqual(bench_run.MEMORY_HIGH, "256M")
        self.assertEqual(bench_run.MEMORY_MAX, "384M")
        self.assertIn("MemoryHigh=256M", bench_run.PROPS)
        self.assertIn("MemoryMax=384M", bench_run.PROPS)
        self.assertNotIn("MemoryMax=256M", bench_run.PROPS)
        argv = bench_run.command("0123456789", "quick", "panel")
        props = _systemd_run_props(argv)
        self.assertEqual(props["MemoryHigh"], "256M")
        self.assertEqual(props["MemoryMax"], "384M")
        self.assertLess(_parse_mib(props["MemoryHigh"]), _parse_mib(props["MemoryMax"]))


class PersistentBoundedUnitsTest(unittest.TestCase):
    def test_panel_unit_memory_high_and_max(self):
        self.assertEqual(panel_cli.MEMORY_HIGH, "384M")
        self.assertEqual(panel_cli.MEMORY_MAX, "512M")
        self.assertEqual(panel_conf.MEMORY_HIGH, panel_cli.MEMORY_HIGH)
        self.assertEqual(panel_conf.MEMORY_MAX, panel_cli.MEMORY_MAX)
        text = panel_cli.unit_text()
        self.assertEqual(_unit_prop(text, "MemoryHigh"), "384M")
        self.assertEqual(_unit_prop(text, "MemoryMax"), "512M")
        self.assertLess(_parse_mib(_unit_prop(text, "MemoryHigh")), _parse_mib(_unit_prop(text, "MemoryMax")))

    def test_tt_inbound_and_exit_sidecar_memory_high_and_max(self):
        tt_text = tt_inbound.TtInbound().unit_texts(sysrun.FakeRunner())[tt_inbound.UNIT]
        self.assertEqual(_unit_prop(tt_text, "MemoryHigh"), "320M")
        self.assertEqual(_unit_prop(tt_text, "MemoryMax"), "384M")
        self.assertLess(_parse_mib(_unit_prop(tt_text, "MemoryHigh")), _parse_mib(_unit_prop(tt_text, "MemoryMax")))

        ttc_text = exit_tt.unit_text()
        self.assertEqual(_unit_prop(ttc_text, "MemoryHigh"), "96M")
        self.assertEqual(_unit_prop(ttc_text, "MemoryMax"), "128M")
        self.assertLess(_parse_mib(_unit_prop(ttc_text, "MemoryHigh")), _parse_mib(_unit_prop(ttc_text, "MemoryMax")))


if __name__ == "__main__":
    unittest.main()
