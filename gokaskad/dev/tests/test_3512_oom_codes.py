"""Regression tests for K-3 3.5.11 deterministic OOM/limit diagnostic codes,
partner browser dead-worker classification, /dev/kmsg EPIPE/continuation hardening,
and non-disruptive post-update unit ceiling refreshes.
"""

import errno
import io
import json
import os
import re
import signal
import subprocess
import tempfile
import time
import unittest
from unittest import mock

from kaskad import i18n, paths, state, sysrun, unit_refresh, util
from kaskad.bench import run as bench_run
from kaskad.exit_providers import browser as ep_browser, interactive
from kaskad.gw import exit_tt, hostmon as H, hostprobe as HP, live, sys as gsys, ttbin
from kaskad.gw.inbounds import tt as tt_inbound, tunnel
from kaskad.gw.probe import unit as probe_unit
from kaskad.panel import cli as panel_cli
from tests.gw.test_hostmon import Node
from tests.gw.test_hostprobe import HostProbeCase
from tests.helpers import RootCase
from tests.test_3512_oom_detect import _FakeKmsg
from tests.test_i18n_web import dictionary as web_dict

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STATIC = os.path.join(ROOT, "lib", "kaskad", "panel", "static")
MIB = 1024 ** 2


class DiagnosticErrorCodesI18nTest(unittest.TestCase):
    """Verify every new deterministic [E_*] diagnostic code in RU and EN catalogs and panel JS."""

    def test_gw_host_oom_codes_ru_and_en(self):
        expected = {
            "gw_host.find.oom.crit": "[E_HOST_OOM]",
            "gw_host.find.oom.warn": "[E_OOM_GROUP]",
            "gw_host.find.oom_svc.warn": "[E_OOM_SVC]",
            "gw_host.find.oom_svc.warn_nomax": "[E_OOM_SVC]",
            "gw_host.find.oom_svc.warn_likely": "[E_OOM_SVC_GONE]",
            "gw_host.find.oom_svc.warn_likely_nomax": "[E_OOM_SVC_GONE]",
            "gw_host.find.oom_svc.warn_probe": "[E_OOM_SVC_PROBE]",
            "gw_host.find.oom_svc.warn_any": "[E_OOM_SVC_UNKNOWN]",
        }
        for lang in ("ru", "en"):
            cat = i18n.catalog(lang)
            for key, suffix in expected.items():
                with self.subTest(lang=lang, key=key):
                    text = cat.get(key)
                    self.assertIsInstance(text, str)
                    self.assertTrue(text.endswith(" " + suffix), (lang, key, text))

    def test_gw_live_bench_and_speedq_codes_ru_and_en(self):
        for lang in ("ru", "en"):
            self.assertTrue(i18n.tr("gw_live.result.oom_kill", lang).endswith("[E_SVC_OOM]"))
            self.assertTrue(i18n.tr("bench_run.why.killed", lang).endswith("[E_BENCH_KILLED]"))
            self.assertTrue(bench_run.why_text("killed", None, lang).endswith("[E_BENCH_KILLED]"))
            self.assertTrue(i18n.tr("gw_cli.speedq.st.lost", lang).endswith("[E_SPEEDQ_LOST]"))

        # Verify live.down_reason surfaces [E_SVC_OOM] when systemd reports Result=oom-kill.
        runner = sysrun.FakeRunner()
        runner.on(
            ["systemctl", "show"],
            (0, "Id=kaskad-gw-tt.service\nLoadState=loaded\nActiveState=failed\nSubState=failed\n"
                "Result=oom-kill\nExecMainStatus=0\n", ""),
        )
        m = live.down_reason_msg(runner, ["kaskad-gw-tt.service"])
        for lang in ("ru", "en"):
            rendered = live.render(m, lang)
            self.assertIn("kaskad-gw-tt.service", rendered)
            self.assertIn("[E_SVC_OOM]", rendered)

        # Panel speedq lost-worker string in exits-groups-i18n-{ru,en}.js.
        for lang in ("ru", "en"):
            d = web_dict("pages/exits-groups-i18n-%s.js" % lang)
            self.assertTrue(d["ep.ord.runLost"].endswith("[E_SPEEDQ_LOST]"), (lang, d["ep.ord.runLost"]))

    def test_partner_browser_codes_and_reason_map(self):
        for lang in ("ru", "en"):
            d = web_dict("i18n-%s.js" % lang)
            self.assertIn("pb.oom", d)
            self.assertTrue(d["pb.oom"].endswith("[E_PARTNER_OOM]"), (lang, d["pb.oom"]))
            self.assertTrue(d["pb.memory"].endswith("[E_PARTNER_LOW_MEM]"), (lang, d["pb.memory"]))
        with open(os.path.join(STATIC, "pages", "partner-window.js"), encoding="utf-8") as f:
            js = f.read()
        self.assertIn('oom_killed: "pb.oom"', js)
        self.assertIn('low_memory: "pb.memory"', js)


class HostmonCodePropagationTest(unittest.TestCase):
    """Verify structured code propagation in hostmon findings, events, health_in, and disk persistence."""

    def _cg(self, sys_oom=0, slices_extra=None, units=None, oom_unit=None, oom_max=None):
        slices = {"system.slice": {"oom": sys_oom, "oom_kill": sys_oom}}
        if slices_extra:
            slices.update(slices_extra)
        d = {"v": 2, "local": False, "slices": slices, "units": units or {}}
        if oom_unit is not None:
            d["oom_unit"] = oom_unit
        if oom_max is not None:
            d["oom_max"] = oom_max
        return d

    def test_oom_host_and_group_codes_and_lower_clear_lifecycle(self):
        node = Node()
        node.minute.update(oom_kill=0, cg=self._cg(0))
        node.minutes(2, mem_pct=5.0)
        node.minute.update(oom_kill=1, cg=self._cg(0))
        node.minutes(1, mem_pct=5.0)

        rs = node.rs("oom")
        self.assertEqual(rs["code"], "E_HOST_OOM")
        self.assertNotIn("code", rs["find"]["args"])
        lt = H.light(node.st, "en")
        f = next(x for x in lt["top"] if x["id"] == "oom")
        self.assertEqual(f["code"], "E_HOST_OOM")
        self.assertIn("[E_HOST_OOM]", f["text"])
        self.assertEqual(H.health_in(lt, "ru")["top"][0]["code"], "E_HOST_OOM")
        self.assertIn("[E_HOST_OOM]", H.health_in(lt, "ru")["top"][0]["text"])

        evs = node.evs("oom")
        self.assertEqual(len(evs), 1)
        self.assertEqual(evs[0]["key"], "gw_host.event.raise")
        self.assertEqual(evs[0]["args"]["code"], "E_HOST_OOM")
        self.assertIn("[E_HOST_OOM]", H.event_text(evs[0], "ru"))
        self.assertIn("[E_HOST_OOM]", H.event_text(evs[0], "en"))

        # Persistence through hostmon.json preserves structured code for stale findings.
        disk = H.to_disk(node.st)
        self.assertEqual(disk["rules"]["oom"]["code"], "E_HOST_OOM")
        restored = H.from_disk(json.loads(json.dumps(disk)), node.mono + 5.0, node.now + 5.0)
        self.assertEqual(restored["rules"]["oom"]["code"], "E_HOST_OOM")
        self.assertEqual(H.light(restored, "en")["top"][0]["code"], "E_HOST_OOM")

        # Malicious code on disk is ignored safely.
        bad_disk = json.loads(json.dumps(disk))
        bad_disk["rules"]["oom"]["code"] = "bad;code\x1b"
        bad_restored = H.from_disk(bad_disk, node.mono + 5.0, node.now + 5.0)
        self.assertNotIn("code", bad_restored["rules"]["oom"])

        # Let the 30-min OOM window expire -> ok clears code; clear event carries no code.
        node.minutes(32, mem_pct=50.0)
        self.assertEqual(node.level("oom"), "ok")
        self.assertNotIn("code", node.rs("oom"))
        clear_evs = [e for e in node.evs("oom") if e["key"] == "gw_host.event.clear"]
        self.assertTrue(clear_evs)
        self.assertNotIn("code", clear_evs[-1]["args"])

        # Group OOM (memory fine, user.slice limit hit) -> E_OOM_GROUP.
        node2 = Node(host_level="warn")
        node2.minute.update(oom_kill=0, cg=self._cg(0, {"user.slice": {"oom": 0, "oom_kill": 0}}))
        node2.minutes(2, mem_pct=50.0)
        node2.minute.update(oom_kill=1, cg=self._cg(0, {"user.slice": {"oom": 1, "oom_kill": 1}}))
        node2.minutes(1, mem_pct=50.0)
        self.assertEqual(node2.rs("oom")["code"], "E_OOM_GROUP")
        self.assertEqual(H.light(node2.st, "en")["top"][0]["code"], "E_OOM_GROUP")
        self.assertIn("[E_OOM_GROUP]", H.light(node2.st, "en")["top"][0]["text"])
        self.assertEqual(node2.evs("oom")[-1]["args"]["code"], "E_OOM_GROUP")

    def test_oom_svc_all_variants_propagate_expected_codes(self):
        # 1. Exact named unit (with max and without max) -> E_OOM_SVC
        for oom_max, want_key in ((256 * MIB, "gw_host.find.oom_svc.warn"),
                                  (None, "gw_host.find.oom_svc.warn_nomax")):
            with self.subTest(case="exact", oom_max=oom_max):
                node = Node(host_level="warn")
                node.minute.update(oom_kill=0, cg=self._cg(0))
                node.minutes(2, mem_pct=50.0)
                node.minute.update(oom_kill=1, cg=self._cg(1, oom_unit="k3-partner-login-abcdef0123456789.service",
                                                           oom_max=oom_max))
                node.minutes(1, mem_pct=50.0)
                rs = node.rs("oom_svc")
                self.assertEqual(rs["find"]["key"], want_key)
                self.assertEqual(rs["code"], "E_OOM_SVC")
                self.assertNotIn("code", rs["find"]["args"])
                lt = H.light(node.st, "ru")
                f = next(x for x in lt["top"] if x["id"] == "oom_svc")
                self.assertEqual(f["code"], "E_OOM_SVC")
                self.assertIn("[E_OOM_SVC]", f["text"])
                self.assertEqual(node.evs("oom_svc")[-1]["args"]["code"], "E_OOM_SVC")

        # 2. Likely / gone unit (with max and without max) -> E_OOM_SVC_GONE
        for mx, want_key in ((384 * MIB, "gw_host.find.oom_svc.warn_likely"),
                             (None, "gw_host.find.oom_svc.warn_likely_nomax")):
            with self.subTest(case="gone", mx=mx):
                node = Node(host_level="warn")
                u0 = {"kaskad-panel.service": {"max": mx, "oom": 0, "oom_kill": 0}}
                node.minute.update(oom_kill=0, cg=self._cg(0, units=u0))
                node.minutes(2, mem_pct=50.0)
                node.minute.update(oom_kill=1, cg=self._cg(1, units={"kaskad-panel.service": None}))
                node.minutes(1, mem_pct=50.0)
                rs = node.rs("oom_svc")
                self.assertEqual(rs["find"]["key"], want_key)
                self.assertEqual(rs["code"], "E_OOM_SVC_GONE")
                self.assertEqual(H.light(node.st, "en")["top"][0]["code"], "E_OOM_SVC_GONE")
                self.assertIn("[E_OOM_SVC_GONE]", H.light(node.st, "en")["top"][0]["text"])
                self.assertEqual(node.evs("oom_svc")[-1]["args"]["code"], "E_OOM_SVC_GONE")

        # 3. Probe coincidence -> E_OOM_SVC_PROBE
        node = Node(host_level="warn")
        node.minute.update(oom_kill=0, cg=self._cg(0))
        for _ in range(3):
            node.minute["probe_mt"] = node.now + 55.0
            node.minutes(1, mem_pct=50.0)
        node.minute["probe_mt"] = node.now - 5.0   # unchanged -> missed probe run
        node.minute.update(oom_kill=1, cg=self._cg(1))
        node.minutes(1, mem_pct=50.0)
        self.assertEqual(node.rs("oom_svc")["code"], "E_OOM_SVC_PROBE")
        self.assertEqual(H.light(node.st, "en")["top"][0]["code"], "E_OOM_SVC_PROBE")
        self.assertIn("[E_OOM_SVC_PROBE]", H.light(node.st, "en")["top"][0]["text"])
        self.assertEqual(node.evs("oom_svc")[-1]["args"]["code"], "E_OOM_SVC_PROBE")

        # 4. Unknown service -> E_OOM_SVC_UNKNOWN
        node = Node(host_level="warn")
        node.minute.update(oom_kill=0, cg=self._cg(0))
        node.minutes(2, mem_pct=50.0)
        node.minute.update(oom_kill=1, cg=self._cg(1))
        node.minutes(1, mem_pct=50.0)
        self.assertEqual(node.rs("oom_svc")["code"], "E_OOM_SVC_UNKNOWN")
        self.assertEqual(H.light(node.st, "ru")["top"][0]["code"], "E_OOM_SVC_UNKNOWN")
        self.assertIn("[E_OOM_SVC_UNKNOWN]", H.light(node.st, "ru")["top"][0]["text"])
        self.assertEqual(node.evs("oom_svc")[-1]["args"]["code"], "E_OOM_SVC_UNKNOWN")

    def test_non_oom_findings_have_no_code_key(self):
        node = Node()
        node.run(6, mem_pct=5.0)
        lt = H.light(node.st, "en")
        f = next(x for x in lt["top"] if x["id"] == "mem")
        self.assertNotIn("code", f)
        self.assertNotIn("code", node.evs("mem")[-1]["args"])
        self.assertNotIn("code", H.to_disk(node.st)["rules"]["mem"])


class KmsgEpipeAndContinuationTest(HostProbeCase):
    """Verify /dev/kmsg EPIPE bounded retries (up to 2), space/tab continuations, and unit_oom_recent."""

    def _rec(self, ts_s, unit, extra=""):
        return (
            "3,10,%d,-;oom-kill:constraint=CONSTRAINT_MEMCG,"
            "oom_memcg=/system.slice/%s,task_memcg=/system.slice/%s,task=py,pid=10,uid=0%s\n"
            % (int(ts_s * 1e6), unit, unit, extra)
        ).encode("utf-8")

    def test_epipe_allows_up_to_two_retries_and_succeeds(self):
        unit = "k3-partner-login-1122334455667788.service"
        for n_epipe in (1, 2):
            with self.subTest(n_epipe=n_epipe):
                steps = [OSError(errno.EPIPE, "wrap")] * n_epipe + [
                    self._rec(495.0, unit),
                    BlockingIOError(errno.EAGAIN, "done"),
                ]
                fake = _FakeKmsg(steps)
                with mock.patch.object(os, "open", fake.open), \
                        mock.patch.object(os, "read", fake.read), \
                        mock.patch.object(os, "close", fake.close):
                    lines, complete = HP._read_kmsg_lines(30.0, 500.0)
                self.assertTrue(complete)
                self.assertEqual(len(lines), 1)
                self.assertIn(unit, lines[0])
                self.assertTrue(fake.closed)

        # Partial bytes before an EPIPE wraparound must be discarded rather than glued to the next record.
        fake_carry = _FakeKmsg([
            b"3,9,494000000,-;truncated-before-wrap",
            OSError(errno.EPIPE, "wrap"),
            self._rec(496.0, unit),
            BlockingIOError(errno.EAGAIN, "done"),
        ])
        with mock.patch.object(os, "open", fake_carry.open), \
                mock.patch.object(os, "read", fake_carry.read), \
                mock.patch.object(os, "close", fake_carry.close):
            lines, complete = HP._read_kmsg_lines(30.0, 500.0)
        self.assertTrue(complete)
        self.assertEqual(len(lines), 1)
        self.assertIn(unit, lines[0])
        self.assertNotIn("truncated-before-wrap", lines[0])

    def test_epipe_breaks_on_third_failure_and_falls_back_to_journalctl(self):
        unit = "k3-partner-login-aabbccddeeff0011.service"
        steps = [OSError(errno.EPIPE, "wrap")] * 3 + [self._rec(495.0, unit)]
        fake = _FakeKmsg(steps)
        jout = (
            "oom-kill:constraint=CONSTRAINT_MEMCG,oom_memcg=/system.slice/%s,task=py,pid=1,uid=0\n" % unit
        ).encode("utf-8")
        with mock.patch.object(os, "open", fake.open), \
                mock.patch.object(os, "read", fake.read), \
                mock.patch.object(os, "close", fake.close), \
                mock.patch.object(subprocess, "run", return_value=mock.Mock(returncode=0, stdout=jout)) as jmock:
            self.assertTrue(HP.unit_oom_recent(unit, window_s=30.0, now_mono=500.0))
        self.assertEqual(fake.read_calls, HP.KMSG_EPIPE_RETRIES + 1)
        self.assertTrue(fake.closed)
        jmock.assert_called_once()

    def test_space_and_tab_continuation_lines_are_safely_skipped(self):
        # Continuation lines starting with ' ' or '\t' must be ignored even if they resemble a header with ';'.
        self.assertEqual(HP._parse_kmsg_record(" SUBSYSTEM=cgroup"), (None, None))
        self.assertEqual(HP._parse_kmsg_record("\tDEVICE=+mem:1"), (None, None))
        self.assertEqual(
            HP._parse_kmsg_record("\t3,10,495000000,-;oom-kill:constraint=CONSTRAINT_MEMCG,task_memcg=/system.slice/fake.service"),
            (None, None),
        )
        self.assertEqual(
            HP._parse_kmsg_record(" 3,10,495000000,-;oom-kill:constraint=CONSTRAINT_MEMCG,task_memcg=/system.slice/fake.service"),
            (None, None),
        )
        real_unit = "k3-partner-login-0011223344556677.service"
        chunk = (
            b" 3,9,494000000,-;oom-kill:constraint=CONSTRAINT_MEMCG,task_memcg=/system.slice/space-fake.service\n"
            b"\t3,9,494000000,-;oom-kill:constraint=CONSTRAINT_MEMCG,task_memcg=/system.slice/tab-fake.service\n"
            + self._rec(496.0, real_unit)
            + b" SUBSYSTEM=cgroup\n\tEXTENDED=1\n"
        )
        fake = _FakeKmsg([chunk, BlockingIOError(errno.EAGAIN, "done")])
        with mock.patch.object(os, "open", fake.open), \
                mock.patch.object(os, "read", fake.read), \
                mock.patch.object(os, "close", fake.close):
            self.assertFalse(HP.unit_oom_recent("space-fake.service", window_s=30.0, now_mono=500.0))
            fake2 = _FakeKmsg([chunk, BlockingIOError(errno.EAGAIN, "done")])
        with mock.patch.object(os, "open", fake2.open), \
                mock.patch.object(os, "read", fake2.read), \
                mock.patch.object(os, "close", fake2.close):
            self.assertFalse(HP.unit_oom_recent("tab-fake.service", window_s=30.0, now_mono=500.0))
            fake3 = _FakeKmsg([chunk, BlockingIOError(errno.EAGAIN, "done")])
        with mock.patch.object(os, "open", fake3.open), \
                mock.patch.object(os, "read", fake3.read), \
                mock.patch.object(os, "close", fake3.close):
            self.assertTrue(HP.unit_oom_recent(real_unit, window_s=30.0, now_mono=500.0))

    def test_unit_oom_recent_matches_target_even_if_another_unit_oomed_after_and_preserves_cache(self):
        target = "k3-partner-login-deadbeefcafe0001.service"
        other = "kaskad-gw-probe.service"
        HP._C.last_oom_rel = ("keep.service", ("keep.service",))
        fake = _FakeKmsg([
            self._rec(460.0, target),  # stale (outside 30s window from 500.0)
            self._rec(485.0, target),  # fresh match
            self._rec(498.0, other),   # newer different unit
            BlockingIOError(errno.EAGAIN, "done"),
        ])
        with mock.patch.object(os, "open", fake.open), \
                mock.patch.object(os, "read", fake.read), \
                mock.patch.object(os, "close", fake.close), \
                mock.patch.object(subprocess, "run", side_effect=AssertionError("journalctl not needed")):
            self.assertTrue(HP.unit_oom_recent(target, window_s=30.0, now_mono=500.0))
        self.assertEqual(HP._C.last_oom_rel, ("keep.service", ("keep.service",)))

        # Rejects invalid unit names (including trailing newline) without opening /dev/kmsg.
        self.assertIsNone(HP._valid_oom_unit("foo.service\n"))
        self.assertIsNone(H._valid_oom_unit("foo.service\n"))
        self.assertIsNone(HP._extract_unit_and_rel("a.slice\n/foo.service"))
        with mock.patch.object(os, "open", side_effect=AssertionError("must not open")):
            self.assertFalse(HP.unit_oom_recent("../../etc/passwd", window_s=30.0, now_mono=500.0))
            self.assertFalse(HP.unit_oom_recent("foo.service\n", window_s=30.0, now_mono=500.0))
            self.assertFalse(HP.unit_oom_recent("", window_s=30.0, now_mono=500.0))
            self.assertFalse(HP.unit_oom_recent(None, window_s=30.0, now_mono=500.0))

    def test_kernel_kmsg_memory_limit_recovers_oom_max_for_collected_transient_unit(self):
        from tests.gw.test_hostprobe import EVENTS
        self.tree()
        self.write("/sys/fs/cgroup/system.slice/memory.events", EVENTS.format(oom=0, kill=0))
        self.write("/proc/vmstat", "oom_kill 0\n")
        cfg = {"enabled": True, "probes": False, "anchors": []}
        ctx = {"owner": "collector", "push": {}, "host_level": "warn", "services": {"dns": True, "xray": True}}
        with mock.patch.object(HP, "_adjtimex", lambda: (0, 0, 0)):
            r1 = HP.read({}, 100.0, ("minute",))
        s1 = H.derive(None, r1)
        st, _ = H.evaluate({}, s1, cfg, ctx, 1790000100.0, 100.0)

        # Simulate Linux 6.x memcg OOM dump for a transient --collect unit whose cgroup is already gone.
        self.write("/sys/fs/cgroup/system.slice/memory.events", EVENTS.format(oom=1, kill=1))
        self.write("/proc/vmstat", "oom_kill 1\n")
        self.write(
            "/dev/kmsg",
            "6,100,157000000,-;memory: usage 8192kB, limit 8192kB, failcnt 14\n"
            "6,101,157000010,-;swap: usage 0kB, limit 0kB, failcnt 0\n"
            "3,102,158000000,-;oom-kill:constraint=CONSTRAINT_MEMCG,nodemask=(null),cpuset=/,mems_allowed=0,"
            "oom_memcg=/system.slice/kaskad-oomtest-oneshot.service,"
            "task_memcg=/system.slice/kaskad-oomtest-oneshot.service,task=python3,pid=999,uid=0\n"
            "3,103,158000010,-;Memory cgroup out of memory: Killed process 999 (python3) total-vm:50000kB\n",
        )
        with mock.patch.object(HP, "_adjtimex", lambda: (0, 0, 0)):
            r2 = HP.read({}, 160.0, ("minute",))
        self.assertEqual(r2["cg"].get("oom_unit"), "kaskad-oomtest-oneshot.service")
        self.assertEqual(r2["cg"].get("oom_max"), 8 * MIB)
        s2 = H.derive(r1, r2)
        st, evs = H.evaluate(st, s2, cfg, ctx, 1790000160.0, 160.0)
        rs = st["rules"]["oom_svc"]
        self.assertEqual(rs["find"]["key"], "gw_host.find.oom_svc.warn")
        self.assertEqual(rs["find"]["args"], {"unit": "kaskad-oomtest-oneshot.service", "max": 8})
        self.assertEqual(rs["code"], "E_OOM_SVC")
        self.assertIn("8 МБ", H.light(st, "ru")["top"][0]["text"])
        self.assertIn("[E_OOM_SVC]", H.light(st, "ru")["top"][0]["text"])
        self.assertIn("8 MB", H.light(st, "en")["top"][0]["text"])
        self.assertEqual(evs[-1]["args"]["code"], "E_OOM_SVC")

        # Linux PAGE_COUNTER_MAX (~8 EiB) unlimited sentinel must be ignored.
        self.assertIsNone(HP._parse_oom_limit_bytes("memory: usage 100kB, limit 9007199254740988kB, failcnt 0"))
        self.assertIsNone(HP._parse_oom_limit_bytes("memory: usage 0kB, limit 0kB, failcnt 0"))
        self.assertEqual(HP._parse_oom_limit_bytes("memory: usage 8192kB, limit 8192kB, failcnt 1"), 8 * MIB)


class InteractiveDeadWorkerTest(unittest.TestCase):
    """Verify partner browser dead_code(), screen(), and handle() distinguish OOM, timeout, and crash."""

    def _channel(self, rc=None, wait_rc=None, wait_timeout=False, unit_name=None, started=None):
        ch = object.__new__(interactive._Channel)
        ch.owner = "owner"
        ch.provider = "adminvps"
        ch.account = "default"
        ch.mode = None
        ch.tab = None
        ch.signed = set()
        ch.handle = "a" * 48
        ch.seq = 1
        ch.started = time.monotonic() if started is None else started
        ch.unit_name = unit_name
        ch.mutex = __import__("threading").Lock()
        proc = mock.Mock()
        proc.poll.return_value = rc
        if wait_timeout:
            proc.wait.side_effect = subprocess.TimeoutExpired(["cmd"], 0.15)
        else:
            proc.wait.return_value = rc if wait_rc is None else wait_rc
        ch.proc = proc
        return ch

    def test_errors_includes_oom_killed_and_channel_stores_unit_name(self):
        self.assertIn("oom_killed", interactive._ERRORS)
        captured = {}

        class _FakePopen(object):
            def __init__(self, cmd, **kw):
                captured["cmd"] = list(cmd)
                self.stdin = io.BytesIO()
                self.stdout = io.BytesIO()
                self.pid = 12345

            def poll(self):
                return None

            def wait(self, timeout=None):
                return 0

        with mock.patch.object(interactive, "_separate", return_value=True), \
                mock.patch.object(interactive, "_source", return_value=b"pass\n"), \
                mock.patch.object(ep_browser, "_command", return_value=["/usr/bin/python3", "-I", "-"]), \
                mock.patch.object(subprocess, "Popen", _FakePopen):
            ch = interactive._Channel("owner", "adminvps", "default", "desktop")
        self.assertRegex(ch.unit_name, r"^k3-partner-login-[0-9a-f]{16}\.service$")
        self.assertIn("MemorySwapMax=0", captured["cmd"])

        with mock.patch.object(interactive, "_separate", return_value=False), \
                mock.patch.object(interactive, "_source", return_value=b"pass\n"), \
                mock.patch.object(ep_browser, "_command", return_value=["/usr/bin/python3", "-I", "-"]), \
                mock.patch.object(subprocess, "Popen", _FakePopen):
            ch2 = interactive._Channel("owner", "adminvps", "default", "desktop")
        self.assertIsNone(ch2.unit_name)

    def test_dead_code_sigkill_137_kmsg_timeout_and_unavailable(self):
        # 1. Direct SIGKILL (-9) and shell-style 137 -> oom_killed without kmsg lookup.
        for rc in (-signal.SIGKILL, 137):
            ch = self._channel(rc=rc, unit_name="k3-partner-login-0123456789abcdef.service")
            with mock.patch.object(HP, "unit_oom_recent", side_effect=AssertionError("not needed")):
                self.assertEqual(ch.dead_code(), "oom_killed")

        # 2. poll() is None initially, brief wait(0.15) catches -9 -> oom_killed.
        ch = self._channel(rc=None, wait_rc=-signal.SIGKILL)
        self.assertEqual(ch.dead_code(), "oom_killed")
        ch.proc.wait.assert_called_once_with(timeout=0.15)

        # 3. systemd-run --wait exits rc=1 after cgroup OOM -> hostprobe.unit_oom_recent returns True -> oom_killed.
        unit = "k3-partner-login-fedcba9876543210.service"
        ch = self._channel(rc=1, unit_name=unit)
        with mock.patch.object(HP, "unit_oom_recent", return_value=True) as umock:
            self.assertEqual(ch.dead_code(), "oom_killed")
        umock.assert_called_once_with(unit, window_s=30.0)

        # 4. Non-OOM crash (rc=1, kmsg False, within _LIMIT) -> unavailable (never false timeout).
        ch = self._channel(rc=1, unit_name=unit)
        with mock.patch.object(HP, "unit_oom_recent", return_value=False):
            self.assertEqual(ch.dead_code(), "unavailable")

        # 5. Wall-clock timeout exceeded + non-OOM exit -> timeout.
        ch = self._channel(rc=1, unit_name=unit, started=time.monotonic() - interactive._LIMIT - 5)
        with mock.patch.object(HP, "unit_oom_recent", return_value=False):
            self.assertEqual(ch.dead_code(), "timeout")

        # 6. Clean exit (rc=0) after Chromium child OOM in cgroup -> oom_killed; non-OOM rc=0 -> unavailable.
        ch = self._channel(rc=0, unit_name=unit)
        with mock.patch.object(HP, "unit_oom_recent", return_value=True) as umock:
            self.assertEqual(ch.dead_code(), "oom_killed")
        umock.assert_called_once_with(unit, window_s=30.0)
        with mock.patch.object(HP, "unit_oom_recent", return_value=False):
            self.assertEqual(ch.dead_code(), "unavailable")

        # 7. Still alive past wait timeout -> unavailable.
        ch = self._channel(rc=None, wait_timeout=True, unit_name=unit)
        self.assertEqual(ch.dead_code(), "unavailable")

    def test_worker_cgroup_oom_killed_and_screen_child_oom_upgrade(self):
        # Worker _cgroup_oom_killed() reads memory.events for k3-partner-login-<16hex>.service.
        unit = "k3-partner-login-0123456789abcdef.service"
        with tempfile.TemporaryDirectory() as td:
            cg_file = os.path.join(td, "cgroup")
            cg_root = os.path.join(td, "cgroot")
            unit_dir = os.path.join(cg_root, "system.slice", unit)
            os.makedirs(unit_dir, exist_ok=True)
            with open(cg_file, "w", encoding="utf-8") as f:
                f.write("0::/system.slice/%s\n" % unit)

            with open(os.path.join(unit_dir, "memory.events"), "w", encoding="utf-8") as f:
                f.write("low 0\nhigh 3\nmax 5\noom 0\noom_kill 0\n")
            self.assertFalse(interactive._cgroup_oom_killed(cg_file, cg_root))

            with open(os.path.join(unit_dir, "memory.events"), "w", encoding="utf-8") as f:
                f.write("low 0\nhigh 3\nmax 5\noom 1\noom_kill 0\n")
            self.assertTrue(interactive._cgroup_oom_killed(cg_file, cg_root))

            with open(os.path.join(unit_dir, "memory.events"), "w", encoding="utf-8") as f:
                f.write("low 0\nhigh 3\nmax 5\noom 1\noom_kill 1\n")
            self.assertTrue(interactive._cgroup_oom_killed(cg_file, cg_root))

            # Non-partner cgroup is ignored even if its memory.events has oom_kill > 0.
            with open(cg_file, "w", encoding="utf-8") as f:
                f.write("0::/system.slice/kaskad-panel.service\n")
            self.assertFalse(interactive._cgroup_oom_killed(cg_file, cg_root))

            # Missing cgroup file fails closed (False).
            self.assertFalse(interactive._cgroup_oom_killed(os.path.join(td, "missing"), cg_root))

        # Panel screen() upgrades unavailable/timeout/layout_changed JSON replies when unit_oom_recent is True,
        # while preserving low_memory/blocked/busy/login_required untouched.
        for code in ("unavailable", "timeout", "layout_changed"):
            with self.subTest(upgrade=code):
                r_fd, w_fd = os.pipe()
                os.write(w_fd, (json.dumps({"code": code}) + "\n").encode("ascii"))
                os.close(w_fd)
                rf = os.fdopen(r_fd, "rb", buffering=0)
                self.addCleanup(rf.close)
                ch = self._channel(rc=0, unit_name=unit)
                ch.proc.stdin = io.BytesIO()
                ch.proc.stdout = rf
                with mock.patch.object(HP, "unit_oom_recent", return_value=True):
                    self.assertEqual(ch.screen([]), {"ok": False, "code": "oom_killed"})

            with self.subTest(no_oom=code):
                r_fd, w_fd = os.pipe()
                os.write(w_fd, (json.dumps({"code": code}) + "\n").encode("ascii"))
                os.close(w_fd)
                rf = os.fdopen(r_fd, "rb", buffering=0)
                self.addCleanup(rf.close)
                ch = self._channel(rc=0, unit_name=unit)
                ch.proc.stdin = io.BytesIO()
                ch.proc.stdout = rf
                with mock.patch.object(HP, "unit_oom_recent", return_value=False):
                    self.assertEqual(ch.screen([]), {"ok": False, "code": code})

        for preserved in ("low_memory", "blocked", "busy", "login_required"):
            with self.subTest(preserved=preserved):
                r_fd, w_fd = os.pipe()
                os.write(w_fd, (json.dumps({"code": preserved}) + "\n").encode("ascii"))
                os.close(w_fd)
                rf = os.fdopen(r_fd, "rb", buffering=0)
                self.addCleanup(rf.close)
                ch = self._channel(rc=0, unit_name=unit)
                ch.proc.stdin = io.BytesIO()
                ch.proc.stdout = rf
                with mock.patch.object(HP, "unit_oom_recent", side_effect=AssertionError("must not override")):
                    self.assertEqual(ch.screen([]), {"ok": False, "code": preserved})

    def test_handle_separates_wall_clock_timeout_from_dead_worker(self):
        frame = {"op": "frame", "window": "a" * 48, "seq": 1, "events": []}

        # Dead OOM worker within wall-clock limit -> oom_killed (not timeout).
        ch = self._channel(rc=-signal.SIGKILL)
        ch.close = mock.Mock()
        with mock.patch.object(interactive, "_current", ch):
            res = interactive.handle("owner", frame)
        self.assertEqual(res, {"ok": False, "code": "oom_killed"})
        ch.close.assert_called_once()

        # Dead non-OOM worker within wall-clock limit -> unavailable (not timeout).
        ch = self._channel(rc=1, unit_name="k3-partner-login-1111222233334444.service")
        ch.close = mock.Mock()
        with mock.patch.object(interactive, "_current", ch), \
                mock.patch.object(HP, "unit_oom_recent", return_value=False):
            res = interactive.handle("owner", frame)
        self.assertEqual(res, {"ok": False, "code": "unavailable"})

        # Wall-clock exceeded -> timeout.
        ch = self._channel(rc=None, started=time.monotonic() - interactive._LIMIT - 10)
        ch.close = mock.Mock()
        with mock.patch.object(interactive, "_current", ch):
            res = interactive.handle("owner", frame)
        self.assertEqual(res, {"ok": False, "code": "timeout"})

        # BrokenPipeError from ch.screen() -> inspected via ch.dead_code().
        ch = self._channel(rc=None)
        ch.close = mock.Mock()
        ch.screen = mock.Mock(side_effect=BrokenPipeError("pipe closed"))
        ch.dead_code = mock.Mock(return_value="oom_killed")
        with mock.patch.object(interactive, "_current", ch):
            res = interactive.handle("owner", frame)
        self.assertEqual(res, {"ok": False, "code": "oom_killed"})
        ch.dead_code.assert_called_once()

    def test_screen_eof_and_broken_pipe_report_dead_code(self):
        # 1. BrokenPipeError on stdin.write -> dead_code() -> oom_killed.
        ch = self._channel(rc=-signal.SIGKILL)
        ch.proc.stdin = mock.Mock()
        ch.proc.stdin.write.side_effect = BrokenPipeError("worker killed")
        self.assertEqual(ch.screen([]), {"ok": False, "code": "oom_killed"})

        # 2. EOF on stdout read (worker died mid-frame) -> dead_code() -> oom_killed.
        r_fd, w_fd = os.pipe()
        os.close(w_fd)
        r_file = os.fdopen(r_fd, "rb", buffering=0)
        self.addCleanup(r_file.close)
        ch = self._channel(rc=137)
        ch.proc.stdin = io.BytesIO()
        ch.proc.stdout = r_file
        self.assertEqual(ch.screen([]), {"ok": False, "code": "oom_killed"})


class PostUpdateUnitCeilingRefreshTest(RootCase):
    """Verify upgrading a 3.5.7-3.5.10 server refreshes all 5 bounded units without disrupting VPN traffic."""

    def setUp(self):
        super().setUp()
        os.makedirs(paths.systemd_dir(), exist_ok=True)
        self.runner = sysrun.FakeRunner()
        self.runner.on(["systemctl"], (0, "", ""))

    def _legacy_without_memory_high(self, text, old_max=None):
        lines = [ln for ln in text.splitlines() if not ln.startswith("MemoryHigh=")]
        out = "\n".join(lines) + "\n"
        if old_max is not None:
            out = re.sub(r"(?m)^MemoryMax=\S+$", "MemoryMax=%s" % old_max, out)
        return out

    def test_unit_refresh_upgrades_probe_tt_and_ttc_with_one_reload_and_zero_restarts(self):
        # Configure TT inbound on a low port (< 1024) in state.json to verify CAP_NET_BIND_SERVICE is preserved.
        st = state.empty()
        st["gateway"] = {"enabled": True, "inbounds": {"tt": {"port": 443, "enabled": True}}}
        state.save(st)

        want_probe = probe_unit.service_text()
        want_probe_tpl = probe_unit.template_text()
        want_tt = tt_inbound.TtInbound().unit_texts(self.runner, st)[tt_inbound.UNIT]
        want_ttc = exit_tt.unit_text()
        self.assertIn("AmbientCapabilities=CAP_NET_BIND_SERVICE", want_tt)

        # Write 3.5.10-style unit files on disk (96M probe, no MemoryHigh on any of the four).
        legacy = {
            probe_unit.SERVICE: self._legacy_without_memory_high(want_probe, old_max="96M"),
            probe_unit.TEMPLATE: self._legacy_without_memory_high(want_probe_tpl, old_max="96M"),
            tt_inbound.UNIT: self._legacy_without_memory_high(want_tt),
            exit_tt.TEMPLATE: self._legacy_without_memory_high(want_ttc),
        }
        for name, body in legacy.items():
            self.assertNotIn("MemoryHigh=", body, name)
            util.atomic_write(gsys.unit_path(name), body, 0o644)

        res = unit_refresh.refresh(self.runner)
        self.assertEqual(sorted(res["written"]), sorted(legacy))
        self.assertEqual(res["restarted"], [])
        self.assertEqual(res["left"], [])
        self.assertEqual([a[1:] for a in self.runner.commands(["systemctl"])], [["daemon-reload"]])

        self.assertEqual(util.read_text(gsys.unit_path(probe_unit.SERVICE)), want_probe)
        self.assertEqual(util.read_text(gsys.unit_path(probe_unit.TEMPLATE)), want_probe_tpl)
        self.assertEqual(util.read_text(gsys.unit_path(tt_inbound.UNIT)), want_tt)
        self.assertEqual(util.read_text(gsys.unit_path(exit_tt.TEMPLATE)), want_ttc)

        # Hard change (binary version in ExecStart) on TT units is still left to its owner (not silently rewritten).
        hard_tt = want_tt.replace("trusttunnel_endpoint", "trusttunnel_endpoint_old")
        hard_ttc = want_ttc.replace("trusttunnel_client", "trusttunnel_client_old")
        util.atomic_write(gsys.unit_path(tt_inbound.UNIT), hard_tt, 0o644)
        util.atomic_write(gsys.unit_path(exit_tt.TEMPLATE), hard_ttc, 0o644)
        self.runner.calls = []
        res2 = unit_refresh.refresh(self.runner)
        self.assertEqual(res2["written"], [])
        self.assertEqual(sorted(res2["left"]), sorted([tt_inbound.UNIT, exit_tt.TEMPLATE]))
        self.assertEqual(self.runner.commands(["systemctl"]), [])

    def test_memory_ceiling_change_alone_never_restarts_active_tt_or_ttc(self):
        # Soft-line contract in both gw/sys.py and gw/inbounds/tunnel.py.
        want_tt = tt_inbound.TtInbound().unit_texts(self.runner)[tt_inbound.UNIT]
        old_tt = self._legacy_without_memory_high(want_tt)
        self.assertFalse(tunnel.unit_needs_restart(old_tt, want_tt))
        self.assertFalse(gsys.unit_needs_restart(old_tt, want_tt))
        self.assertTrue(tunnel.unit_needs_restart(old_tt, want_tt.replace("ExecStart=", "ExecStart=/bin/x ")))

        want_ttc = exit_tt.unit_text()
        old_ttc = self._legacy_without_memory_high(want_ttc)
        self.assertFalse(gsys.unit_needs_restart(old_ttc, want_ttc))
        self.assertTrue(gsys.unit_needs_restart(old_ttc, want_ttc.replace("User=kaskad-ttc", "User=other")))

        # Verify exit_tt.ensure() refreshes legacy template with daemon-reload and ZERO sidecar restarts.
        util.atomic_write(gsys.unit_path(exit_tt.TEMPLATE), old_ttc, 0o644)
        eid = "e-0123456789"
        fields = {
            "hostname": "tt.example.com", "addresses": ["203.0.113.10:443"], "has_ipv6": False,
            "username": "u", "password": "p", "certificate": "", "upstream_protocol": "http2",
            "anti_dpi": False, "client_random_prefix": "",
        }
        ex = {"id": eid, "index": 1, "kind": "xray", "proto": exit_tt.PROTO, "tag": "gx-1",
              "line": "tt://example-line-for-test"}
        user, pw = exit_tt.creds(ex)
        exit_tt._write_conf(exit_tt.conf_path(eid), exit_tt.conf_text(fields, exit_tt.port_of(1), user, pw))
        r = sysrun.FakeRunner()
        r.on(["systemctl", "is-active"], (0, "active\n", ""))
        r.on(["systemctl"], (0, "", ""))
        parser = mock.Mock(tt_fields=lambda line: fields)
        with mock.patch.object(exit_tt, "uid", return_value=991), \
                mock.patch.object(ttbin, "installed", return_value=True):
            res = exit_tt.ensure(r, [ex], parser=parser, force=False, pool={"abroad": [ex["line"]], "ru": []})
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["restarted"], [])
        self.assertEqual(res["started"], [])
        self.assertEqual(util.read_text(gsys.unit_path(exit_tt.TEMPLATE)), want_ttc)
        self.assertIn(["systemctl", "daemon-reload"], r.commands(["systemctl"]))
        self.assertEqual(r.commands(["systemctl", "restart"]), [])

    def test_panel_unit_refresh_upgrades_legacy_unit_and_post_update_hooks_present(self):
        want_panel = panel_cli.unit_text()
        old_panel = self._legacy_without_memory_high(want_panel, old_max="384M")
        util.atomic_write(gsys.unit_path(panel_cli.UNIT), old_panel, 0o644)
        args = mock.Mock(refresh=True, quiet=True, json=False)
        with mock.patch.object(panel_cli, "_r", return_value=self.runner):
            rc = panel_cli.cmd_unit(args)
        self.assertEqual(rc, 0)
        self.assertEqual(util.read_text(gsys.unit_path(panel_cli.UNIT)), want_panel)
        self.assertEqual([a[1:] for a in self.runner.commands(["systemctl"])], [["daemon-reload"]])

        # Verify install.sh k3_post_update calls both unit refresh hooks before restarts/gw apply.
        with open(os.path.join(ROOT, "install.sh"), encoding="utf-8") as f:
            sh = f.read()
        post = re.search(r"^k3_post_update\(\) \{\n(.*?)^\}", sh, re.S | re.M).group(1)
        self.assertIn("k3ctl panel unit --refresh --quiet", post)
        self.assertIn("k3ctl update units --quiet", post)
        self.assertLess(post.index("k3ctl panel unit --refresh --quiet"), post.index("systemctl try-restart"))
        self.assertLess(post.index("k3ctl update units --quiet"), post.index("k3ctl gw apply"))


from tests.gw.test_tt_inbound import TtCase as _TtCase


class TtInboundApplySoftUpgradeTest(_TtCase):
    """Verify TtInbound.apply() refreshes legacy 3.5.10 kaskad-gw-tt.service without restarting active VPN."""

    def test_tt_apply_adds_memory_high_with_daemon_reload_and_no_restart(self):
        self.apply()
        cur = util.read_text(tunnel.unit_file(tt_inbound.UNIT))
        self.assertIn("MemoryHigh=%s" % tt_inbound.MEMORY_HIGH, cur)
        legacy = "\n".join(ln for ln in cur.splitlines() if not ln.startswith("MemoryHigh=")) + "\n"
        util.atomic_write(tunnel.unit_file(tt_inbound.UNIT), legacy, 0o644)
        before = len(self.runner.calls)
        res = self.apply()
        self.assertEqual(res["action"], "unchanged")
        self.assertEqual(util.read_text(tunnel.unit_file(tt_inbound.UNIT)), cur)
        sys_cmds = [a for a, _ in self.runner.calls[before:] if a[0] == "systemctl"]
        self.assertIn(["systemctl", "daemon-reload"], sys_cmds)
        self.assertFalse([a for a in sys_cmds if len(a) > 1 and a[1] == "restart"], sys_cmds)


if __name__ == "__main__":
    unittest.main()
