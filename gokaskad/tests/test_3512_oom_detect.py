"""Regression tests for K-3 3.5.11 oom_svc attribution (Blind spots A & B).

Covers:
- Blind spot A: restarted persistent MemoryMax services (oom 0 -> 0 across cgroup recreation via inode change),
  including single-unit attribution vs multi-unit ambiguity and non-bounded units.
- Blind spot B: strictly gated kernel OOM attribution via non-blocking bounded /dev/kmsg read with monotonic
  timestamp filtering, EPIPE/EAGAIN safety, journalctl -k fallback, strict unit-name sanitization against
  untrusted/malicious input, priority order in hostmon._oom_minute, and k3-* advice classification.
"""

import errno
import os
import shutil
import subprocess
import unittest
from unittest import mock

from kaskad.gw import hostmon as H
from kaskad.gw import hostprobe as HP
from tests.gw.test_hostmon import Node
from tests.gw.test_hostprobe import EVENTS, HostProbeCase

MIB = 1024 ** 2


class _FakeKmsg(object):
    """Simulates /dev/kmsg via patched os.open / os.read / os.close."""

    def __init__(self, steps, fd=9876):
        self.steps = list(steps)   # bytes chunks or Exception instances
        self.fd = fd
        self.open_calls = []
        self.read_calls = 0
        self.closed = False

    def open(self, path, flags, *a, **kw):
        self.open_calls.append((path, flags))
        return self.fd

    def read(self, fd, size):
        assert fd == self.fd
        self.read_calls += 1
        if not self.steps:
            raise BlockingIOError(errno.EAGAIN, "Resource temporarily unavailable")
        item = self.steps.pop(0)
        if isinstance(item, BaseException):
            raise item
        return item

    def close(self, fd):
        assert fd == self.fd
        self.closed = True


class ParseAndSanitizeTest(unittest.TestCase):
    """Strict parsing & security validation of untrusted kernel/journal OOM lines."""

    def test_parses_standard_and_legacy_memcg_oom_formats(self):
        cases = [
            (
                "oom-kill:constraint=CONSTRAINT_MEMCG,nodemask=(null),cpuset=/,mems_allowed=0,"
                "oom_memcg=/system.slice/k3-partner-login-0123456789abcdef.service,"
                "task_memcg=/system.slice/k3-partner-login-0123456789abcdef.service,task=python3,pid=42,uid=0",
                "k3-partner-login-0123456789abcdef.service",
            ),
            (
                "oom-kill:constraint=CONSTRAINT_MEMCG,oom_memcg=/system.slice,"
                "task_memcg=/system.slice/system-kaskad\\x2dgw\\x2dprobe.slice/kaskad-gw-probe@e-1234567890.service,"
                "task=python3,pid=43,uid=0",
                "kaskad-gw-probe@e-1234567890.service",
            ),
            (
                r"oom-kill:constraint=CONSTRAINT_MEMCG,nodemask=(null),cpuset=/,mems_allowed=0,"
                r"oom_memcg=/system.slice/system-kaskad\x5cx2dgw\x5cx2dprobe.slice/kaskad-gw-probe@e-0123456789.service,"
                r"task_memcg=/system.slice/system-kaskad\x5cx2dgw\x5cx2dprobe.slice/kaskad-gw-probe@e-0123456789.service,"
                r"task=python3,pid=44,uid=0",
                "kaskad-gw-probe@e-0123456789.service",
            ),
            (
                r"oom-kill:constraint=CONSTRAINT_MEMCG,"
                r"oom_memcg=/system.slice/system-kaskad\x5cx2dgw\x5cx2dprobe.slice/kaskad-gw-probe@e-0123456789:force.service,"
                r"task=python3,pid=45,uid=0",
                "kaskad-gw-probe@e-0123456789:force.service",
            ),
            (
                r"oom-kill:constraint=CONSTRAINT_MEMCG,"
                r"oom_memcg=/system.slice/system-kaskad\x2dgw\x2dttc.slice/kaskad-gw-ttc@e-0123456789.service,"
                r"task=tt,pid=46,uid=0",
                "kaskad-gw-ttc@e-0123456789.service",
            ),
            (
                "oom-kill:constraint=CONSTRAINT_MEMCG,"
                "oom_memcg=/system.slice/custom.slice,"
                "task_memcg=/system.slice/custom.slice/myapp.service,task=myapp,pid=47,uid=0",
                "myapp.service",
            ),
            (
                "Task in /system.slice/custom.slice/myapp.service killed as a result of limit of /system.slice/custom.slice",
                "myapp.service",
            ),
            (
                "oom-kill:constraint=CONSTRAINT_MEMCG,task_memcg=/system.slice/kaskad-bench-1234.service/sub,task=x",
                "kaskad-bench-1234.service",
            ),
            (
                "oom-kill:constraint=CONSTRAINT_MEMCG,task_memcg=/system.slice/worker_1.scope,task=x",
                "worker_1.scope",
            ),
            (
                "Memory cgroup out of memory: oom_cgroup=/system.slice/kaskad-panel.service",
                "kaskad-panel.service",
            ),
            (
                "Memory cgroup out of memory in /system.slice/nginx.service",
                "nginx.service",
            ),
            (
                "Task in /system.slice/child.service killed as a result of limit of /system.slice/parent.service",
                "parent.service",
            ),
        ]
        for line, want in cases:
            with self.subTest(line=line):
                self.assertEqual(HP._parse_oom_line(line), want)

    def test_ignores_global_oom_other_slices_and_non_oom_lines(self):
        ignored = [
            "oom-kill:constraint=CONSTRAINT_NONE,nodemask=(null),global_oom,"
            "task_memcg=/system.slice/kaskad-gw-xray.service,task=xray,pid=100,uid=0",
            "oom-kill:constraint=CONSTRAINT_MEMCG,oom_memcg=/user.slice/user-0.slice,"
            "task_memcg=/user.slice/user-0.slice,task=python3,pid=55,uid=0",
            "oom-kill:constraint=CONSTRAINT_MEMCG,oom_memcg=/docker/abc123,task_memcg=/docker/abc123,task=node",
            "systemd[1]: Started /system.slice/kaskad-panel.service",
            "Memory cgroup out of memory: Killed process 123 (python3) anon-rss:98304kB",
            "",
            None,
        ]
        for line in ignored:
            with self.subTest(line=line):
                self.assertIsNone(HP._parse_oom_line(line))

    def test_rejects_malicious_oversized_traversal_and_control_char_unit_names(self):
        bad_units = [
            "../../etc/passwd",
            "../../../etc/shadow.service",
            "foo..bar.service",
            "foo.service/../../etc/passwd",
            "evil.service\x1b[31m",
            "evil.service\x07",
            "evil\x00.service",
            "evil.service;rm",
            "evil$(id).service",
            "evil|sh.service",
            "-leading-dash.service",
            ".hidden.service",
            "wrong-suffix.slice",
            "wrong-suffix.timer",
            "a" * 129 + ".service",
            "foo.service\x7f",
            "foo\u202e.service",
        ]
        for bad in bad_units:
            line = "oom-kill:constraint=CONSTRAINT_MEMCG,task_memcg=/system.slice/%s,task=x,pid=1" % bad
            with self.subTest(bad=bad):
                self.assertIsNone(HP._parse_oom_line(line))
                self.assertIsNone(HP._valid_oom_unit(bad))
                self.assertIsNone(H._valid_oom_unit(bad))

        # Exact max length (128 prefix chars + .service) and ':force' probe instances are accepted;
        # 129 chars, leading ':', invalid slices, and excessive slice depth (> 8) are rejected.
        max_ok = "a" * 128 + ".service"
        self.assertEqual(HP._valid_oom_unit(max_ok), max_ok)
        self.assertEqual(H._valid_oom_unit(max_ok), max_ok)
        self.assertIsNone(HP._valid_oom_unit("a" * 129 + ".service"))
        force_ok = "kaskad-gw-probe@e-0123456789:force.service"
        self.assertEqual(HP._valid_oom_unit(force_ok), force_ok)
        self.assertEqual(H._valid_oom_unit(force_ok), force_ok)
        self.assertIsNone(HP._valid_oom_unit(":bad.service"))
        self.assertIsNone(H._valid_oom_unit(":bad.service"))
        self.assertIsNone(HP._extract_unit_and_rel("bad;cmd.slice/myapp.service"))
        self.assertIsNone(HP._extract_unit_and_rel("not-a-slice/myapp.service"))
        self.assertIsNone(HP._extract_unit_and_rel("a.slice/" * 8 + "too-deep.service"))
        self.assertEqual(
            HP._extract_unit_and_rel(r"system-kaskad\x5cx2dgw\x5cx2dttc.slice/kaskad-gw-ttc@e-0123456789.service"),
            (
                "kaskad-gw-ttc@e-0123456789.service",
                (r"system-kaskad\x2dgw\x2dttc.slice", "kaskad-gw-ttc@e-0123456789.service"),
            ),
        )


class KmsgAndJournalFallbackTest(HostProbeCase):
    """Non-blocking /dev/kmsg reader, timestamp window, EPIPE/EAGAIN, caps, and journalctl fallback."""

    def test_kmsg_nonblock_timestamp_window_epipe_and_eagain(self):
        # now_mono = 500.0, window = 90.0 -> cutoff = 410.0
        rec_stale = (
            b"3,10,350000000,-;oom-kill:constraint=CONSTRAINT_MEMCG,"
            b"task_memcg=/system.slice/stale.service,task=py,pid=1,uid=0\n"
        )
        rec_future = (
            b"3,11,900000000,-;oom-kill:constraint=CONSTRAINT_MEMCG,"
            b"task_memcg=/system.slice/future.service,task=py,pid=2,uid=0\n"
        )
        rec_old_hit = (
            b"3,12,450000000,-;oom-kill:constraint=CONSTRAINT_MEMCG,"
            b"task_memcg=/system.slice/first.service,task=py,pid=3,uid=0\n"
        )
        rec_cont = b" SUBSYSTEM=cgroup\n"
        rec_latest = (
            b"3,13,495000000,-;oom-kill:constraint=CONSTRAINT_MEMCG,"
            b"oom_memcg=/system.slice/k3-partner-login-abcdef0123456789.service,"
            b"task_memcg=/system.slice/k3-partner-login-abcdef0123456789.service,task=py,pid=4,uid=0\n"
        )
        fake = _FakeKmsg([
            rec_stale,
            OSError(errno.EPIPE, "Broken pipe"),
            rec_old_hit,
            rec_cont,
            rec_future,
            rec_latest,
            BlockingIOError(errno.EAGAIN, "EAGAIN"),
        ])
        with mock.patch.object(os, "open", fake.open), \
                mock.patch.object(os, "read", fake.read), \
                mock.patch.object(os, "close", fake.close), \
                mock.patch.object(subprocess, "run", side_effect=AssertionError("journalctl must not run")):
            got = HP._kernel_oom_unit(since_mono_s=90.0, now_mono=500.0)

        self.assertEqual(got, "k3-partner-login-abcdef0123456789.service")
        self.assertTrue(fake.closed)
        self.assertEqual(len(fake.open_calls), 1)
        opened_path, opened_flags = fake.open_calls[0]
        self.assertTrue(opened_path.endswith("/dev/kmsg"))
        self.assertTrue(opened_flags & os.O_NONBLOCK)
        self.assertEqual(opened_flags & os.O_ACCMODE, os.O_RDONLY)

    def test_kmsg_stale_only_returns_none_without_running_journalctl(self):
        rec_stale = (
            b"3,10,100000000,-;oom-kill:constraint=CONSTRAINT_MEMCG,"
            b"task_memcg=/system.slice/old.service,task=py,pid=1,uid=0\n"
        )
        fake = _FakeKmsg([rec_stale, BlockingIOError(errno.EAGAIN, "EAGAIN")])
        with mock.patch.object(os, "open", fake.open), \
                mock.patch.object(os, "read", fake.read), \
                mock.patch.object(os, "close", fake.close), \
                mock.patch.object(subprocess, "run", side_effect=AssertionError("journalctl must not run")):
            self.assertIsNone(HP._kernel_oom_unit(since_mono_s=90.0, now_mono=500.0))
        self.assertTrue(fake.closed)

    def test_kmsg_infinite_epipe_and_record_cap_terminate_cleanly(self):
        class _InfiniteEpipe(_FakeKmsg):
            def read(self, fd, size):
                self.read_calls += 1
                raise OSError(errno.EPIPE, "Broken pipe")

        fake = _InfiniteEpipe([])
        with mock.patch.object(os, "open", fake.open), \
                mock.patch.object(os, "read", fake.read), \
                mock.patch.object(os, "close", fake.close), \
                mock.patch.object(HP, "KMSG_MAX_RECORDS", 16), \
                mock.patch.object(HP, "_journal_oom_unit", return_value=None) as jmock:
            got = HP._kernel_oom_unit(since_mono_s=90.0, now_mono=500.0)
        self.assertIsNone(got)
        self.assertEqual(fake.read_calls, HP.KMSG_EPIPE_RETRIES + 1)
        self.assertTrue(fake.closed)
        jmock.assert_called_once_with(90.0)

    def test_kmsg_truncated_falls_back_to_journalctl_for_tail(self):
        filler = b"6,1,1000000,-;normal kernel line\n" * 20
        fake = _FakeKmsg([filler, filler])
        with mock.patch.object(os, "open", fake.open), \
                mock.patch.object(os, "read", fake.read), \
                mock.patch.object(os, "close", fake.close), \
                mock.patch.object(HP, "KMSG_MAX_RECORDS", 10), \
                mock.patch.object(HP, "_journal_oom_unit", return_value="kaskad-bench-tail.service") as jmock:
            got = HP._kernel_oom_unit(since_mono_s=90.0, now_mono=500.0)
        self.assertEqual(got, "kaskad-bench-tail.service")
        self.assertTrue(fake.closed)
        jmock.assert_called_once_with(90.0)

    def test_journalctl_fallback_on_kmsg_eacces_and_enoent(self):
        journal_out = (
            b"some unrelated kernel line\n"
            b"oom-kill:constraint=CONSTRAINT_MEMCG,nodemask=(null),cpuset=/,mems_allowed=0,"
            b"oom_memcg=/system.slice/system-kaskad\\x2dgw\\x2dprobe.slice/kaskad-gw-probe@e-abcdef0123:force.service,"
            b"task_memcg=/system.slice/system-kaskad\\x2dgw\\x2dprobe.slice/kaskad-gw-probe@e-abcdef0123:force.service,"
            b"task=python3,pid=99,uid=0\n"
            b"Memory cgroup out of memory: Killed process 99 (python3) total-vm:100kB\n"
        )
        for err in (PermissionError(errno.EACCES, "denied"), FileNotFoundError(errno.ENOENT, "missing")):
            with self.subTest(err=type(err).__name__):
                with mock.patch.object(os, "open", side_effect=err), \
                        mock.patch.object(subprocess, "run",
                                          return_value=mock.Mock(returncode=0, stdout=journal_out)) as rmock:
                    got = HP._kernel_oom_unit(since_mono_s=90.0, now_mono=500.0)
                self.assertEqual(got, "kaskad-gw-probe@e-abcdef0123:force.service")
                rmock.assert_called_once()
                argv = rmock.call_args[0][0]
                kw = rmock.call_args[1]
                self.assertEqual(argv, ["journalctl", "-k", "--since", "-90s", "-n", "80", "--no-pager", "-o", "cat"])
                self.assertEqual(kw["stdin"], subprocess.DEVNULL)
                self.assertEqual(kw["timeout"], HP.JOURNAL_TIMEOUT_S)
                self.assertFalse(kw.get("shell", False))

    def test_journalctl_timeout_or_missing_returns_none(self):
        for exc in (subprocess.TimeoutExpired(["journalctl"], 1.5), FileNotFoundError("no journalctl")):
            with self.subTest(exc=type(exc).__name__):
                with mock.patch.object(os, "open", side_effect=PermissionError("no kmsg")), \
                        mock.patch.object(subprocess, "run", side_effect=exc):
                    self.assertIsNone(HP._kernel_oom_unit(since_mono_s=90.0, now_mono=500.0))


class StrictGatingAndInoProbeTest(HostProbeCase):
    """hostprobe.read(): zero kernel/journal reads unless system.slice oom strictly grows, plus unit ino."""

    def test_zero_kernel_reads_when_system_slice_oom_does_not_grow(self):
        self.tree()
        with mock.patch.object(HP, "_kernel_oom_unit",
                               side_effect=AssertionError("must not read kernel log")) as kmock, \
                mock.patch.object(HP, "_adjtimex", lambda: (0, 0, 0)):
            # First minute sample (prev_oom is None, even though system.slice oom == 1): no kernel read.
            r1 = HP.read({}, 100.0, ("minute",))
            # Non-minute round: no kernel read.
            HP.read({}, 110.0)
            # Second minute sample with unchanged oom (1 -> 1): no kernel read.
            r2 = HP.read({}, 160.0, ("minute",))
            # Counter reset / decrease (1 -> 0): no kernel read.
            self.write("/sys/fs/cgroup/system.slice/memory.events", EVENTS.format(oom=0, kill=0))
            r3 = HP.read({}, 220.0, ("minute",))
            # Still 0 -> 0: no kernel read.
            r4 = HP.read({}, 280.0, ("minute",))
        kmock.assert_not_called()
        for r in (r1, r2, r3, r4):
            self.assertNotIn("oom_unit", r["cg"])
            self.assertIn("ino", r["cg"]["units"]["kaskad-gw-probe.service"])

    def test_kernel_read_fires_once_on_system_slice_oom_growth_and_attaches_oom_unit(self):
        self.tree()
        self.write("/sys/fs/cgroup/system.slice/memory.events", EVENTS.format(oom=1, kill=1))
        with mock.patch.object(HP, "_adjtimex", lambda: (0, 0, 0)):
            HP.read({}, 100.0, ("minute",))

        # Write a real /dev/kmsg file under KASKAD_ROOT and bump system.slice oom 1 -> 2.
        self.write(
            "/dev/kmsg",
            "3,42,155000000,-;oom-kill:constraint=CONSTRAINT_MEMCG,"
            "oom_memcg=/system.slice/k3-partner-login-0123456789abcdef.service,"
            "task_memcg=/system.slice/k3-partner-login-0123456789abcdef.service,task=python3,pid=777,uid=0\n",
        )
        self.write("/sys/fs/cgroup/system.slice/memory.events", EVENTS.format(oom=2, kill=2))
        with mock.patch.object(HP, "_adjtimex", lambda: (0, 0, 0)), \
                mock.patch.object(subprocess, "run", side_effect=AssertionError("journalctl not needed")):
            r2 = HP.read({}, 160.0, ("minute",))
        self.assertEqual(r2["cg"].get("oom_unit"), "k3-partner-login-0123456789abcdef.service")
        self.assertNotIn("oom_max", r2["cg"])  # transient unit cgroup already gone

        # Next minute (2 -> 2): strictly gated off again!
        with mock.patch.object(HP, "_kernel_oom_unit",
                               side_effect=AssertionError("must not read on steady oom")), \
                mock.patch.object(HP, "_adjtimex", lambda: (0, 0, 0)):
            r3 = HP.read({}, 220.0, ("minute",))
        self.assertNotIn("oom_unit", r3["cg"])

    def test_recreated_unit_cgroup_reports_changed_ino(self):
        self.tree()
        udir = self.path("/sys/fs/cgroup/system.slice/kaskad-gw-probe.service")
        with mock.patch.object(HP, "_adjtimex", lambda: (0, 0, 0)):
            r1 = HP.read({}, 100.0, ("minute",))
        ino1 = r1["cg"]["units"]["kaskad-gw-probe.service"]["ino"]
        # Keep the old directory alive under a sibling name so the OS allocates a distinct inode for the new dir.
        os.rename(udir, self.path("/sys/fs/cgroup/system.slice/.old-probe-dir"))
        self.unit("kaskad-gw-probe.service", "100663296", oom=0, kill=0)
        with mock.patch.object(HP, "_adjtimex", lambda: (0, 0, 0)):
            r2 = HP.read({}, 160.0, ("minute",))
        ino2 = r2["cg"]["units"]["kaskad-gw-probe.service"]["ino"]
        self.assertIsInstance(ino1, int)
        self.assertIsInstance(ino2, int)
        self.assertNotEqual(ino1, ino2)


class HostmonAttributionTest(unittest.TestCase):
    """hostmon._oom_minute & _ev_oom_svc: inode restart detection, kernel priority, and k3-* advice."""

    def cg(self, sys_oom, units=None, oom_unit=None, oom_max=None):
        d = {
            "v": 2,
            "local": False,
            "slices": {"system.slice": {"oom": sys_oom, "oom_kill": sys_oom}},
            "units": units or {},
        }
        if oom_unit is not None:
            d["oom_unit"] = oom_unit
        if oom_max is not None:
            d["oom_max"] = oom_max
        return d

    def run_oom(self, cg0, cg1, pmt0=None, pmt1=None):
        node = Node()
        node.minute.update(oom_kill=0, cg=cg0)
        if pmt0 is not None:
            node.minute["probe_mt"] = pmt0(node.now + 60.0)
        node.minutes(2, mem_pct=40.0)
        node.minute.update(oom_kill=1, cg=cg1)
        if pmt1 is not None:
            node.minute["probe_mt"] = pmt1(node.now + 60.0)
        node.minutes(1, mem_pct=40.0)
        return node

    def test_blind_spot_a_single_restarted_unit_oom_0_to_0_with_ino_change(self):
        u0 = {
            "kaskad-panel.service": {"max": 384 * MIB, "oom": 0, "oom_kill": 0, "ino": 1001},
            "kaskad-bot.service": {"max": 256 * MIB, "oom": 0, "oom_kill": 0, "ino": 2001},
        }
        u1 = {
            "kaskad-panel.service": {"max": 384 * MIB, "oom": 0, "oom_kill": 0, "ino": 1002},
            "kaskad-bot.service": {"max": 256 * MIB, "oom": 0, "oom_kill": 0, "ino": 2001},
        }
        node = self.run_oom(self.cg(0, u0), self.cg(1, u1))
        rs = node.rs("oom_svc")
        self.assertEqual(rs["level"], "warn")
        self.assertEqual(rs["find"]["key"], "gw_host.find.oom_svc.warn_likely")
        self.assertEqual(rs["find"]["args"], {"unit": "kaskad-panel.service", "max": 384})
        self.assertEqual(rs["advice"]["key"], "gw_host.advice.oom_svc")

    def test_blind_spot_a_ambiguous_multi_unit_restart_does_not_guess(self):
        u0 = {
            "kaskad-panel.service": {"max": 384 * MIB, "oom": 0, "oom_kill": 0, "ino": 1001},
            "kaskad-bot.service": {"max": 256 * MIB, "oom": 0, "oom_kill": 0, "ino": 2001},
        }
        u1 = {
            "kaskad-panel.service": {"max": 384 * MIB, "oom": 0, "oom_kill": 0, "ino": 1002},
            "kaskad-bot.service": {"max": 256 * MIB, "oom": 0, "oom_kill": 0, "ino": 2002},
        }
        node = self.run_oom(self.cg(0, u0), self.cg(1, u1))
        rs = node.rs("oom_svc")
        self.assertEqual(rs["find"]["key"], "gw_host.find.oom_svc.warn_any")
        self.assertEqual(rs["advice"]["key"], "gw_host.advice.oom_svc_any")

    def test_blind_spot_a_multi_unit_restart_disambiguated_by_kernel_oom_unit(self):
        u0 = {
            "kaskad-panel.service": {"max": 384 * MIB, "oom": 0, "oom_kill": 0, "ino": 1001},
            "kaskad-bot.service": {"max": 256 * MIB, "oom": 0, "oom_kill": 0, "ino": 2001},
        }
        u1 = {
            "kaskad-panel.service": {"max": 384 * MIB, "oom": 0, "oom_kill": 0, "ino": 1002},
            "kaskad-bot.service": {"max": 256 * MIB, "oom": 0, "oom_kill": 0, "ino": 2002},
        }
        node = self.run_oom(self.cg(0, u0), self.cg(1, u1, oom_unit="kaskad-bot.service"))
        rs = node.rs("oom_svc")
        self.assertEqual(rs["find"]["key"], "gw_host.find.oom_svc.warn")
        self.assertEqual(rs["find"]["args"], {"unit": "kaskad-bot.service", "max": 256})
        self.assertEqual(rs["advice"]["key"], "gw_host.advice.oom_svc")

    def test_blind_spot_a_ignores_unbounded_unit_ino_change(self):
        u0 = {"kaskad-panel.service": {"max": None, "oom": 0, "oom_kill": 0, "ino": 1001}}
        u1 = {"kaskad-panel.service": {"max": None, "oom": 0, "oom_kill": 0, "ino": 1002}}
        node = self.run_oom(self.cg(0, u0), self.cg(1, u1))
        self.assertEqual(node.rs("oom_svc")["find"]["key"], "gw_host.find.oom_svc.warn_any")

    def test_k3_partner_login_transient_gets_exact_name_and_kaskad_advice(self):
        unit = "k3-partner-login-0123456789abcdef.service"
        node = self.run_oom(self.cg(0), self.cg(1, oom_unit=unit))
        rs = node.rs("oom_svc")
        self.assertEqual(rs["find"]["key"], "gw_host.find.oom_svc.warn_nomax")
        self.assertEqual(rs["find"]["args"], {"unit": unit})
        self.assertEqual(rs["advice"]["key"], "gw_host.advice.oom_svc")
        self.assertIn(unit, H.light(node.st, "en")["top"][0]["text"])
        self.assertIn(unit, H.light(node.st, "ru")["top"][0]["text"])

    def test_third_party_unit_from_kernel_gets_other_advice(self):
        node = self.run_oom(self.cg(0), self.cg(1, oom_unit="nginx.service", oom_max=128 * MIB))
        rs = node.rs("oom_svc")
        self.assertEqual(rs["find"]["key"], "gw_host.find.oom_svc.warn")
        self.assertEqual(rs["find"]["args"], {"unit": "nginx.service", "max": 128})
        self.assertEqual(rs["advice"]["key"], "gw_host.advice.oom_svc_other")

    def test_probe_template_unit_from_kernel_uses_probe_max(self):
        from kaskad.gw.probe import unit as probe_unit
        self.assertEqual(H.PROBE_MAX, probe_unit.MEMORY_MAX_BYTES)
        self.assertEqual(H.PROBE_MAX, 256 * MIB)
        for unit in ("kaskad-gw-probe@e-0123456789.service", "kaskad-gw-speedq.service"):
            with self.subTest(unit=unit):
                node = self.run_oom(self.cg(0), self.cg(1, oom_unit=unit))
                rs = node.rs("oom_svc")
                self.assertEqual(rs["find"]["key"], "gw_host.find.oom_svc.warn")
                self.assertEqual(rs["find"]["args"], {"unit": unit, "max": 256})
                self.assertEqual(rs["advice"]["key"], "gw_host.advice.oom_svc")

    def test_priority_order_named_beats_kernel_and_kernel_beats_gone(self):
        # 1. named (Δ oom > 0) beats cg["oom_unit"]
        u0 = {"kaskad-panel.service": {"max": 384 * MIB, "oom": 0, "oom_kill": 0, "ino": 1}}
        u1 = {"kaskad-panel.service": {"max": 384 * MIB, "oom": 1, "oom_kill": 1, "ino": 1}}
        node = self.run_oom(self.cg(0, u0), self.cg(1, u1, oom_unit="other.service"))
        self.assertEqual(node.rs("oom_svc")["find"]["args"]["unit"], "kaskad-panel.service")

        # 2. cg["oom_unit"] beats gone (exact likely=False instead of warn_likely)
        u0 = {"kaskad-gw-probe.service": {"max": H.PROBE_MAX, "oom": 0, "oom_kill": 0, "ino": 1}}
        u1 = {"kaskad-gw-probe.service": None}
        node = self.run_oom(self.cg(0, u0), self.cg(1, u1, oom_unit="kaskad-gw-probe.service"))
        self.assertEqual(node.rs("oom_svc")["find"]["key"], "gw_host.find.oom_svc.warn")
        self.assertEqual(node.rs("oom_svc")["find"]["args"],
                         {"unit": "kaskad-gw-probe.service", "max": H.PROBE_MAX // MIB})

    def test_malformed_oom_unit_in_cg_is_ignored_safely(self):
        for bad in ("../../etc/passwd", "bad\x1b[31m.service", 12345, ["a.service"]):
            with self.subTest(bad=bad):
                node = self.run_oom(self.cg(0), self.cg(1, oom_unit=bad))
                self.assertEqual(node.rs("oom_svc")["find"]["key"], "gw_host.find.oom_svc.warn_any")


class EndToEndProbeToHostmonTest(HostProbeCase):
    """End-to-end hostprobe.read -> hostmon.derive -> hostmon.evaluate for both blind spots."""

    def test_e2e_transient_k3_unit_named_from_kmsg(self):
        self.tree()
        self.write("/sys/fs/cgroup/system.slice/memory.events", EVENTS.format(oom=0, kill=0))
        self.write("/proc/vmstat", "oom_kill 0\n")
        cfg = {"enabled": True, "probes": False, "anchors": []}
        ctx = {"owner": "collector", "push": {}, "host_level": "crit", "services": {"dns": True, "xray": True}}
        with mock.patch.object(HP, "_adjtimex", lambda: (0, 0, 0)):
            r1 = HP.read({}, 100.0, ("minute",))
        s1 = H.derive(None, r1)
        st, _ = H.evaluate({}, s1, cfg, ctx, 1790000100.0, 100.0)

        # Transient k3-partner-login hits MemoryMax and disappears before the next minute read.
        self.write("/sys/fs/cgroup/system.slice/memory.events", EVENTS.format(oom=1, kill=1))
        self.write("/proc/vmstat", "oom_kill 1\n")
        self.write(
            "/dev/kmsg",
            "3,100,158000000,-;oom-kill:constraint=CONSTRAINT_MEMCG,"
            "oom_memcg=/system.slice/k3-partner-login-deadbeef01234567.service,"
            "task_memcg=/system.slice/k3-partner-login-deadbeef01234567.service,task=python3,pid=900,uid=0\n",
        )
        with mock.patch.object(HP, "_adjtimex", lambda: (0, 0, 0)):
            r2 = HP.read({}, 160.0, ("minute",))
        s2 = H.derive(r1, r2)
        st, _ = H.evaluate(st, s2, cfg, ctx, 1790000160.0, 160.0)
        rs = st["rules"]["oom_svc"]
        self.assertEqual(rs["level"], "warn")
        self.assertEqual(rs["find"]["key"], "gw_host.find.oom_svc.warn_nomax")
        self.assertEqual(rs["find"]["args"], {"unit": "k3-partner-login-deadbeef01234567.service"})
        self.assertEqual(rs["advice"]["key"], "gw_host.advice.oom_svc")

    def test_e2e_restarted_persistent_unit_named_by_ino_without_kmsg(self):
        self.tree()
        self.unit("kaskad-panel.service", str(384 * MIB), oom=0, kill=0)
        self.write("/sys/fs/cgroup/system.slice/memory.events", EVENTS.format(oom=0, kill=0))
        self.write("/proc/vmstat", "oom_kill 0\n")
        cfg = {"enabled": True, "probes": False, "anchors": []}
        ctx = {"owner": "collector", "push": {}, "host_level": "crit", "services": {"dns": True, "xray": True}}
        with mock.patch.object(HP, "_adjtimex", lambda: (0, 0, 0)):
            r1 = HP.read({}, 100.0, ("minute",))
        s1 = H.derive(None, r1)
        st, _ = H.evaluate({}, s1, cfg, ctx, 1790000100.0, 100.0)

        # kaskad-panel hits MemoryMax from oom=0 and systemd recreates its cgroup with oom=0 and a new inode;
        # simulate unreadable /dev/kmsg + absent journalctl so Blind spot A (ino) is exercised end-to-end.
        os.rename(
            self.path("/sys/fs/cgroup/system.slice/kaskad-panel.service"),
            self.path("/sys/fs/cgroup/system.slice/.old-panel-dir"),
        )
        self.unit("kaskad-panel.service", str(384 * MIB), oom=0, kill=0)
        self.write("/sys/fs/cgroup/system.slice/memory.events", EVENTS.format(oom=1, kill=1))
        self.write("/proc/vmstat", "oom_kill 1\n")
        with mock.patch.object(HP, "_adjtimex", lambda: (0, 0, 0)), \
                mock.patch.object(HP, "_kernel_oom_unit", return_value=None):
            r2 = HP.read({}, 160.0, ("minute",))
        s2 = H.derive(r1, r2)
        st, _ = H.evaluate(st, s2, cfg, ctx, 1790000160.0, 160.0)
        rs = st["rules"]["oom_svc"]
        self.assertEqual(rs["level"], "warn")
        self.assertEqual(rs["find"]["key"], "gw_host.find.oom_svc.warn_likely")
        self.assertEqual(rs["find"]["args"], {"unit": "kaskad-panel.service", "max": 384})
        self.assertEqual(rs["advice"]["key"], "gw_host.advice.oom_svc")

    def test_e2e_template_subslice_kmsg_and_ttc_oom_max_disk_lookup(self):
        self.tree()
        self.write("/sys/fs/cgroup/system.slice/memory.events", EVENTS.format(oom=0, kill=0))
        self.write("/proc/vmstat", "oom_kill 0\n")
        # Create persistent template sidecar cgroup inside systemd's escaped template sub-slice.
        ttc_slice = r"system-kaskad\x2dgw\x2dttc.slice"
        ttc_unit = "kaskad-gw-ttc@e-0123456789.service"
        self.write(
            "/sys/fs/cgroup/system.slice/%s/%s/memory.max" % (ttc_slice, ttc_unit),
            "%d\n" % (128 * MIB),
        )
        cfg = {"enabled": True, "probes": False, "anchors": []}
        ctx = {"owner": "collector", "push": {}, "host_level": "crit", "services": {"dns": True, "xray": True}}
        with mock.patch.object(HP, "_adjtimex", lambda: (0, 0, 0)):
            r1 = HP.read({}, 100.0, ("minute",))
        s1 = H.derive(None, r1)
        st, _ = H.evaluate({}, s1, cfg, ctx, 1790000100.0, 100.0)

        # Kernel /dev/kmsg escapes '\' in the template slice name as '\x5c'.
        self.write("/sys/fs/cgroup/system.slice/memory.events", EVENTS.format(oom=1, kill=1))
        self.write("/proc/vmstat", "oom_kill 1\n")
        self.write(
            "/dev/kmsg",
            "3,200,158000000,-;oom-kill:constraint=CONSTRAINT_MEMCG,"
            r"oom_memcg=/system.slice/system-kaskad\x5cx2dgw\x5cx2dttc.slice/kaskad-gw-ttc@e-0123456789.service,"
            r"task_memcg=/system.slice/system-kaskad\x5cx2dgw\x5cx2dttc.slice/kaskad-gw-ttc@e-0123456789.service,"
            "task=tt,pid=901,uid=0\n",
        )
        with mock.patch.object(HP, "_adjtimex", lambda: (0, 0, 0)):
            r2 = HP.read({}, 160.0, ("minute",))
        self.assertEqual(r2["cg"].get("oom_unit"), ttc_unit)
        self.assertEqual(r2["cg"].get("oom_max"), 128 * MIB)
        s2 = H.derive(r1, r2)
        st, _ = H.evaluate(st, s2, cfg, ctx, 1790000160.0, 160.0)
        rs = st["rules"]["oom_svc"]
        self.assertEqual(rs["level"], "warn")
        self.assertEqual(rs["find"]["key"], "gw_host.find.oom_svc.warn")
        self.assertEqual(rs["find"]["args"], {"unit": ttc_unit, "max": 128})
        self.assertEqual(rs["advice"]["key"], "gw_host.advice.oom_svc")

        # Also test :force probe template instance (transient, cgroup gone) via /dev/kmsg -> PROBE_MAX (256 MB).
        force_unit = "kaskad-gw-probe@e-0123456789:force.service"
        self.write("/sys/fs/cgroup/system.slice/memory.events", EVENTS.format(oom=2, kill=2))
        self.write("/proc/vmstat", "oom_kill 2\n")
        self.write(
            "/dev/kmsg",
            "3,201,218000000,-;oom-kill:constraint=CONSTRAINT_MEMCG,"
            r"oom_memcg=/system.slice/system-kaskad\x5cx2dgw\x5cx2dprobe.slice/kaskad-gw-probe@e-0123456789:force.service,"
            "task=python3,pid=902,uid=0\n",
        )
        with mock.patch.object(HP, "_adjtimex", lambda: (0, 0, 0)):
            r3 = HP.read({}, 220.0, ("minute",))
        self.assertEqual(r3["cg"].get("oom_unit"), force_unit)
        s3 = H.derive(r2, r3)
        st, _ = H.evaluate(st, s3, cfg, ctx, 1790000220.0, 220.0)
        rs = st["rules"]["oom_svc"]
        self.assertEqual(rs["find"]["key"], "gw_host.find.oom_svc.warn")
        self.assertEqual(rs["find"]["args"], {"unit": force_unit, "max": 256})
        self.assertEqual(rs["advice"]["key"], "gw_host.advice.oom_svc")


if __name__ == "__main__":
    unittest.main()
