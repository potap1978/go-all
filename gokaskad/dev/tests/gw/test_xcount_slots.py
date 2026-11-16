"""3.3.7.23 — the mark of a VLESS exit with Vision is a slot bound to its id, not its line (gw/xcount.py ``assign``;
re-stand of T-release-33723-2026-11-14, B4: with 0x400 + the line, ``gw exit-del`` of line 7 moved line 8 from 0x408 to
0x407 while xray kept its 16 open sockets on 0x408 — no rule named it: the card of the exit read 0 kbit/s and its quota
stood still while its device downloaded; an exit moved into an old mark would have taken those bytes).

What is checked (each fails on the code before — no ``assign``, marks by the line):
1. a line deleted above: the marks of the exits below stay; the rules point the old mark at the same exit — what its
   sockets opened before the delete send keeps counting into its counter;
2. the mark of the exit deleted is held: not given to a new exit while the same xray runs; given after a restart of
   xray, or at once when xray is not running; never released while an xray config on the disk still names it;
3. nothing released while the state of xray is not known (no runner, systemctl failed, the unit starting);
4. the file: kept across processes (0600), only valid entries taken from it (ids of exits.exit_id, marks of the range,
   each once); a lost file takes the marks the xray configs on the disk give (the line-based build of the stand keeps
   its marks), the marks they give to outbounds not of the pool are never handed out;
5. the same id back takes its mark again;
6. 255 slots used: the mark held the longest goes to the new exit (a line of the journal); none held — no mark (not
   counted by the node);
7. ``xray_now``: the state of the unit as systemctl tells it;
8. ``free_gone`` (final stand, F4-a): the collector frees the held marks of an xray gone though the panel saw the new
   exit first — the state asked at most every FREE_EVERY s, outside the lock; nothing freed without the lock or the
   file, nor a mark held while systemctl ran."""

import fcntl
import json
import os
import stat
from unittest import mock

from kaskad import paths, sysrun
from kaskad.gw import xcount, xray
from tests.fakes_nft import FakeNft
from tests.gw.test_xcount import row, traffic
from tests.helpers import RootCase

A, B, C, D, E = ("e-aaaaaaaaaa", "e-bbbbbbbbbb", "e-cccccccccc", "e-dddddddddd", "e-eeeeeeeeee")


def fresh(idx, eid):
    """A row of ``exits.pool`` before ``assign``: no slot yet."""
    e = row(idx, eid=eid)
    e.pop("xmark", None)
    return e


class SlotsCase(RootCase):
    def setUp(self):
        super().setUp()
        os.makedirs(paths.gw_var_dir(), exist_ok=True)
        self.x = {"rc": 0, "state": "active", "ts": 5000000}
        self.show_free = []                 # each ``systemctl show``: was .xmarks.lock free (never under the lock)
        self.r = sysrun.FakeRunner()
        self.r.on(["systemctl", "show"], self._show)
        xcount._CFG_CACHE.clear()
        p = mock.patch.object(xcount, "_boot_id", lambda: "boot-1")
        p.start()
        self.addCleanup(p.stop)

    def _show(self, argv, inp):
        self.show_free.append(self._lock_free())
        if self.x["rc"]:
            return self.x["rc"], "", "Failed to connect to bus"
        return 0, "ActiveState=%s\nActiveEnterTimestampMonotonic=%d\n" % (self.x["state"], self.x["ts"]), ""

    def _lock_free(self):
        try:
            fd = os.open(os.path.join(paths.gw_var_dir(), xcount.SLOTS_LOCK), os.O_RDWR | os.O_CREAT, 0o600)
        except OSError:
            return True                     # no lock file possible: nobody holds it
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            fcntl.flock(fd, fcntl.LOCK_UN)
            return True
        except OSError:
            return False
        finally:
            os.close(fd)

    def write_slots(self, slots, held=None):
        with open(xcount.slots_path(), "w", encoding="utf-8") as f:
            json.dump({"v": 1, "slots": slots, "held": held or {}}, f)

    def restart(self):
        self.x["ts"] += 60 * 10 ** 6

    def assign(self, *ids, **kw):
        """The pool of ``ids`` line by line -> {id: mark}."""
        rows = [fresh(n, i) for n, i in enumerate(ids, 1)]
        xcount.assign(rows, kw.get("runner", self.r), full=kw.get("full", True))
        return dict((e["id"], e.get("xmark")) for e in rows)

    def doc(self):
        with open(xcount.slots_path(), encoding="utf-8") as f:
            return json.load(f)

    def write_config(self, marks, path=None):
        """An xray config on the disk with these {tag: mark} outbounds (what the render wrote)."""
        obs = [{"tag": t, "protocol": "vless", "streamSettings": {"sockopt": {"mark": m}}} for t, m in marks.items()]
        p = path or xray.config_path()
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8") as f:
            json.dump({"outbounds": obs + [{"tag": "direct", "protocol": "freedom"}]}, f)
        st = os.stat(p)
        os.utime(p, ns=(st.st_atime_ns, st.st_mtime_ns + 10 ** 9))      # a new mtime: the cache reads it again


class ShiftTest(SlotsCase):
    def test_line_deleted_above_keeps_the_marks_below(self):
        """B4: A, B, C on lines 1–3; A deleted — B and C move up a line, their marks stay."""
        self.assertEqual(self.assign(A, B, C), {A: 0x401, B: 0x402, C: 0x403})
        self.assertEqual(self.assign(B, C), {B: 0x402, C: 0x403})
        self.assertEqual(self.assign(C, B), {B: 0x402, C: 0x403})           # moved by hand: the same

    def test_old_sockets_of_the_moved_exit_keep_counting(self):
        """B4 on the counters: B's sockets opened before the delete keep the mark they had — still B's counter (before:
        0x402 named by no rule after the shift, +9 KB / 10 s of probes while 2 Mbit/s went through)."""
        fake = FakeNft()
        fake(["nft", "-f", "-"], "add table ip kaskad\nadd table ip6 kaskad6\n")
        r = sysrun.FakeRunner()
        r.on(["nft"], fake)
        mem = xcount.Mem()
        with mock.patch.object(xcount.net, "ipv6_off", lambda: False):
            rows = [fresh(1, A), fresh(2, B)]
            xcount.assign(rows, self.r, full=True)
            xcount.tick(r, rows, mem, 1000.0)
            mb = xcount.mark_of(rows[1])
            traffic(fake, 4, mb, rx=280000)
            rows = [fresh(1, B)]                                            # A deleted: B on line 1
            xcount.assign(rows, self.r, full=True)
            self.assertEqual(xcount.mark_of(rows[0]), mb)
            xcount.tick(r, rows, mem, 1010.0)
            traffic(fake, 4, mb, rx=2500000)                                # its open sockets: the old mark
            got = xcount.values(rows, xcount.read(r))
        self.assertEqual(got, {B: (2780000, 0)})


class HeldTest(SlotsCase):
    def test_held_until_xray_restarts(self):
        self.assign(A, B)
        self.assertEqual(self.assign(B), {B: 0x402})                        # A deleted while xray runs
        self.assertEqual(self.doc()["held"], {"0x401": {"id": A, "xray": "boot-1:5000000", "at": mock.ANY}})
        self.assertEqual(self.assign(B, C), {B: 0x402, C: 0x403})           # not A's mark: its sockets may live on
        self.restart()
        self.assertEqual(self.assign(B, C, D), {B: 0x402, C: 0x403, D: 0x401})   # xray restarted: free again
        self.assertEqual(self.doc()["held"], {})

    def test_reboot_frees_it_too(self):
        self.assign(A, B)
        self.assign(B)
        with mock.patch.object(xcount, "_boot_id", lambda: "boot-2"):       # the same µs since another boot
            self.assertEqual(self.assign(B, C), {B: 0x402, C: 0x401})

    def test_xray_not_running_frees_at_once(self):
        self.assign(A, B)
        self.x["state"] = "inactive"
        self.assertEqual(self.assign(B), {B: 0x402})
        self.assertEqual(self.doc()["held"], {})
        self.x["state"] = "active"
        self.assertEqual(self.assign(B, C), {B: 0x402, C: 0x401})

    def test_held_freed_when_xray_stopped_later(self):
        self.assign(A, B)
        self.assign(B)
        self.x["state"] = "failed"
        self.assertEqual(self.assign(B, C), {B: 0x402, C: 0x401})

    def test_not_released_while_a_config_on_the_disk_names_it(self):
        """The render has not taken A's outbound away yet (or a closing set a config aside): A keeps its mark."""
        self.assign(A, B)
        self.write_config({"gx-" + A: 0x401, "gx-" + B: 0x402})
        self.assertEqual(self.assign(B, C), {B: 0x402, C: 0x403})
        self.assertEqual(self.doc()["slots"].get(A), 0x401)
        self.restart()
        self.assertEqual(self.assign(B, C, D)[D], 0x404)                   # still named on the disk: still A's
        self.write_config({"gx-" + B: 0x402, "gx-" + C: 0x403, "gx-" + D: 0x404})   # the render caught up
        self.assign(B, C, D)
        self.assertNotIn(A, self.doc()["slots"])
        self.assertEqual(self.doc()["held"]["0x401"]["id"], A)
        self.assertEqual(self.assign(B, C, D, E)[E], 0x405)                 # held by this xray
        self.write_config({"gx-" + B: 0x402}, path=xray.closed_path())     # the one set aside counts too
        self.write_config({"gx-" + C: 0x403, "gx-" + D: 0x404, "gx-" + E: 0x405})
        self.assign(C, D, E)                                                # B deleted, its outbound still there
        self.assertEqual(self.doc()["slots"].get(B), 0x402)

    def test_unknown_state_releases_nothing(self):
        self.assign(A, B)
        self.assign(B, runner=None)
        self.assertEqual(self.doc()["slots"].get(A), 0x401)
        for x in ({"rc": 1}, {"state": "activating"}, {"state": "deactivating"}, {"ts": 0}):
            self.x.update({"rc": 0, "state": "active", "ts": 5000000})
            self.x.update(x)
            self.assign(B)
            self.assertEqual(self.doc()["slots"].get(A), 0x401, x)
        self.x.update({"rc": 0, "state": "active", "ts": 5000000})
        self.assign(B)
        self.assertEqual(self.doc()["held"]["0x401"]["id"], A)
        self.restart()
        self.x["rc"] = 1                                                    # not known now: nothing freed either
        self.assertEqual(self.assign(B, C)[C], 0x403)

    def test_partial_pool_releases_nothing(self):
        """A reader of the foreign exits only (``exits.pool(runner)``) never releases the Russian ones."""
        self.assign(A, B)
        self.assertEqual(self.assign(B, full=False), {B: 0x402})
        self.assertEqual(self.doc()["slots"], {A: 0x401, B: 0x402})

    def test_the_same_id_back_takes_its_mark(self):
        self.assign(A, B)
        self.assign(B)
        self.assertEqual(self.assign(B, A), {A: 0x401, B: 0x402})
        self.assertEqual(self.doc()["held"], {})


class FileTest(SlotsCase):
    def test_kept_across_processes(self):
        self.assign(A, B, C)
        mode = stat.S_IMODE(os.stat(xcount.slots_path()).st_mode)
        self.assertEqual(mode, 0o600)
        xcount._CFG_CACHE.clear()                                          # another process: only the file
        self.assertEqual(self.assign(C, A, B), {A: 0x401, B: 0x402, C: 0x403})
        self.assertEqual(self.doc(), {"v": 1, "slots": {A: 0x401, B: 0x402, C: 0x403}, "held": {}})

    def test_nothing_written_when_nothing_changed(self):
        self.assign(A, B)
        t = os.stat(xcount.slots_path()).st_mtime_ns
        os.utime(xcount.slots_path(), ns=(t - 10 ** 9, t - 10 ** 9))
        self.assign(A, B)
        self.assertEqual(os.stat(xcount.slots_path()).st_mtime_ns, t - 10 ** 9)
        self.assertEqual(self.r.calls, [])                                  # and no systemctl on the way

    def test_only_valid_entries_are_taken(self):
        bad = {"v": 1,
               "slots": {"e-AAAAAAAAAA": 0x401, 'e-aaaaaaaaaa" ; flush ruleset': 0x402, B: "0x403", C: 0x500, D: True,
                         "e-0000000001": 0x404, "e-0000000002": 0x404, "e-0000000003": 0x400},
               "held": {"0x405": {"id": "x", "xray": "a", "at": 1}, "1030": {"id": A, "xray": "a", "at": 1},
                        "0x407": {"id": A, "xray": "a\nb", "at": 1}, "0x404": {"id": A, "xray": "a", "at": 1},
                        "0x408": [], "0x409": {"id": A, "xray": "boot-0:1", "at": "x"}}}
        with open(xcount.slots_path(), "w", encoding="utf-8") as f:
            json.dump(bad, f)
        self.assertEqual(xcount._load_slots(), ({"e-0000000001": 0x404},
                                                {0x409: {"id": A, "xray": "boot-0:1", "at": 0}}, False))
        got = self.assign(B, C, D)
        self.assertEqual(got, {B: 0x401, C: 0x402, D: 0x403})
        for e in (1, 2, 3):
            self.assertNotIn("e-000000000%d" % e, got)
        for junk in ("[]", "not json", '{"slots": []}', ""):
            with open(xcount.slots_path(), "w", encoding="utf-8") as f:
                f.write(junk)
            self.assertEqual(xcount._load_slots(), ({}, {}, True), junk)

    def test_lost_file_keeps_the_marks_xray_has(self):
        """The first run on a node of the line-based build (or a lost file): the marks of the config of xray stay —
        nothing re-rendered, no socket loses its counter; the mark of an outbound not in the pool is never handed out
        until the render takes it away and a restart frees it."""
        self.write_config({"gx-" + A: 0x407, "gx-" + B: 0x408, "gx-" + C: 0x409, "gr-" + D: 0x4c9,
                           "gx-e-1111111111": 0x401, "gx-x": 0x402, "awg": 0x403})
        got = self.assign(A, B, D, E)
        self.assertEqual(got, {A: 0x407, B: 0x408, D: 0x4c9, E: 0x404})   # E: the lowest one named for nobody
        slots = self.doc()["slots"]
        self.assertEqual((slots[C], slots["e-1111111111"]), (0x409, 0x401))  # gone, still in the config: theirs
        self.write_config({"gx-" + A: 0x407, "gx-" + B: 0x408, "gr-" + D: 0x4c9, "gx-" + E: 0x404})
        self.assign(A, B, D, E)                                             # the render took them away: held
        self.assertEqual(dict((k, v["id"]) for k, v in self.doc()["held"].items()),
                         {"0x401": "e-1111111111", "0x409": C})

    def test_lost_file_never_gives_a_mark_named_for_another(self):
        self.write_config({"gx-" + A: 0x401, "gx-x": 0x402, "gx-" + B: 0x403})
        os.makedirs(os.path.dirname(xray.closed_path()), exist_ok=True)
        self.write_config({"gx-" + D: 0x404}, path=xray.closed_path())
        self.assertEqual(self.assign(C, E), {C: 0x405, E: 0x406})

    def test_no_directory_made_0700(self):
        os.rmdir(paths.gw_var_dir())
        self.assign(A)
        self.assertEqual(stat.S_IMODE(os.stat(paths.gw_var_dir()).st_mode), 0o700)
        self.assertEqual(self.doc()["slots"], {A: 0x401})

    def test_read_only_no_file_the_same_marks(self):
        """No lock possible (a read-only disk): nothing written; the marks are worked out again from the configs on
        the disk."""
        if os.geteuid() == 0:
            self.skipTest("root writes into a read-only directory")
        self.write_config({"gx-" + B: 0x405})
        os.chmod(paths.gw_var_dir(), 0o500)
        try:
            self.assertEqual(self.assign(A, B), {A: 0x401, B: 0x405})
            self.assertFalse(os.path.exists(xcount.slots_path()))
        finally:
            os.chmod(paths.gw_var_dir(), 0o700)                             # the temp root goes after the test

    def test_no_counted_exit_no_work(self):
        rows = [dict(fresh(1, A), kind="awg")]
        xcount.assign(rows, self.r, full=True)
        self.assertNotIn("xmark", rows[0])
        self.assertFalse(os.path.exists(xcount.slots_path()))
        self.assertEqual(self.r.calls, [])


class FullTest(SlotsCase):
    IDS = ["e-%010x" % n for n in range(1, 256)]

    def test_no_slot_free_the_one_held_the_longest(self):
        got = self.assign(*self.IDS)
        self.assertEqual(sorted(got.values()), list(range(0x401, 0x500)))
        left = [i for i in self.IDS if i not in (self.IDS[9], self.IDS[19])]
        with mock.patch.object(xcount.time, "time", lambda: 2000):
            self.assign(*([i for i in self.IDS if i != self.IDS[19]]))     # 0x414 held first
        with mock.patch.object(xcount.time, "time", lambda: 3000):
            self.assign(*left)                                              # then 0x40a
        with mock.patch.object(xcount.util, "log_tr") as log:
            got = self.assign(*(left + [A]))
        self.assertEqual(got[A], 0x414)
        log.assert_called_once_with("gw_exits.log.xmark_reused", eid=A, old=self.IDS[19])
        self.assertEqual(list(self.doc()["held"]), ["0x40a"])

    def test_none_free_none_held_not_counted(self):
        self.assign(*self.IDS)
        rows = [fresh(n, i) for n, i in enumerate(self.IDS + [A], 1)]
        xcount.assign(rows, self.r, full=True)
        self.assertNotIn("xmark", rows[-1])
        self.assertFalse(xcount.counted(rows[-1]))
        self.assertTrue(xcount.counted(rows[0]))


class XrayNowTest(SlotsCase):
    def test_states(self):
        self.assertEqual(xcount.xray_now(self.r), "boot-1:5000000")
        self.assertEqual(self.r.calls[-1][0], ["systemctl", "show", "-p", "ActiveState", "-p",
                                               "ActiveEnterTimestampMonotonic", "kaskad-gw-xray.service"])
        for state, want in (("inactive", ""), ("failed", ""), ("activating", None), ("deactivating", None),
                            ("reloading", None), ("", None)):
            self.x["state"] = state
            self.assertEqual(xcount.xray_now(self.r), want, state)
        self.x.update(state="active", ts=0)
        self.assertIsNone(xcount.xray_now(self.r))
        self.x["rc"] = 1
        self.assertIsNone(xcount.xray_now(self.r))
        self.assertIsNone(xcount.xray_now(None))
        boom = mock.Mock()
        boom.run.side_effect = OSError("no systemctl")
        self.assertIsNone(xcount.xray_now(boom))


class SafeTest(SlotsCase):
    def test_a_failure_never_breaks_the_pool(self):
        """``exits.pool`` calls ``assign_safe``: a failure of the counting leaves the rows unmarked (xray counts them,
        as in 3.3.7.22) and tells it once."""
        rows = [row(1, eid=A)]
        with mock.patch.object(xcount, "_load_slots", side_effect=RuntimeError("boom")), \
                mock.patch.object(xcount.util, "log_tr") as log:
            self.assertIs(xcount.assign_safe(rows, self.r, full=True), rows)
            xcount.assign_safe(rows, self.r, full=True)
        self.assertNotIn("xmark", rows[0])
        log.assert_called_once_with("gw_exits.log.xmarks_failed", err="RuntimeError: boom")
        self.assertEqual(xcount.assign_safe([fresh(1, B)], self.r, full=True)[0]["xmark"], 0x401)

    def test_journal_lines_in_both_languages(self):
        from kaskad.i18n import tr
        for lang in ("ru", "en"):
            for key, kw in (("gw_exits.log.xmarks", {"err": "e"}), ("gw_exits.log.xmarks_failed", {"err": "e"}),
                            ("gw_exits.log.xmark_reused", {"eid": A, "old": B})):
                text = tr(key, lang, **kw)
                self.assertNotEqual(text, key)
                self.assertNotIn("{", text)


class ReviewTest(SlotsCase):
    """Review of 7a97f122: systemctl never under the lock (1), no release or free without the lock or the file (2),
    the guards the mutants got past (3)."""

    def test_systemctl_never_under_the_lock(self):
        self.assign(A, B)
        self.assign(B)                                                      # a release: the state of xray asked
        self.restart()
        self.assertEqual(self.assign(B, C)[C], 0x401)                       # a free: asked again
        self.assertEqual(self.show_free, [True, True])
        self.assertLessEqual(xcount.XRAY_SHOW_TIMEOUT, 3)
        r = mock.Mock()
        r.run.return_value = sysrun.Result(["systemctl"], 0, "ActiveState=inactive\n", "")
        self.assertEqual(xcount.xray_now(r), "")
        self.assertEqual(r.run.call_args[1]["timeout"], xcount.XRAY_SHOW_TIMEOUT)

    def _unwritable(self, lock_file):
        if os.geteuid() == 0:
            self.skipTest("root writes into a read-only directory")
        self.write_slots({B: 0x402}, {"0x401": {"id": A, "xray": "boot-0:1", "at": 1}})   # A's xray long gone
        if lock_file:
            open(os.path.join(paths.gw_var_dir(), xcount.SLOTS_LOCK), "a").close()
        os.chmod(paths.gw_var_dir(), 0o500)

    def test_unlocked_runner_independent(self):
        """No lock possible: the collector (a runner) and the panel (none) give the new exit the same mark — nothing
        held is freed, nothing released (before: the collector freed 0x401, the panel gave 0x403)."""
        self._unwritable(lock_file=False)
        try:
            got = [self.assign(B, C, runner=r)[C] for r in (self.r, None, self.r)]
            gone = [self.assign(C, runner=r)[C] for r in (self.r, None)]      # B gone: not released either
        finally:
            os.chmod(paths.gw_var_dir(), 0o700)
        self.assertEqual(got, [0x403] * 3)
        self.assertEqual(gone, [0x403] * 2)
        self.assertEqual(self.doc()["slots"], {B: 0x402})

    def test_not_written_runner_independent(self):
        """The lock taken, the file not written: as without the lock."""
        self._unwritable(lock_file=True)
        try:
            with mock.patch.object(xcount.util, "log_tr") as log:
                got = [self.assign(B, C, runner=r)[C] for r in (self.r, None)]
        finally:
            os.chmod(paths.gw_var_dir(), 0o700)
        self.assertEqual(got, [0x403, 0x403])
        self.assertEqual(log.call_args_list[0][0][0], "gw_exits.log.xmarks")

    def test_held_mark_named_by_the_closed_config_stays_held(self):
        """3b: A released and held; a closing set a config aside that names A's mark — after a restart of xray the
        mark stays held (not dropped) and no new exit gets it."""
        self.assign(A, B)
        self.assign(B)
        self.write_config({"gx-" + A: 0x401}, path=xray.closed_path())
        self.restart()
        self.assertEqual(self.assign(B, C)[C], 0x403)
        self.assertEqual(self.doc()["held"]["0x401"]["id"], A)
        os.unlink(xray.closed_path())                                       # gone: free at the next new exit
        self.assertEqual(self.assign(B, C, D)[D], 0x401)

    def test_an_id_missing_from_the_file_takes_its_mark_from_the_config(self):
        """3c: the file is there but lacks B, whose outbound the config on the disk marks 0x405 — B keeps 0x405."""
        self.assign(A)
        self.write_config({"gx-" + A: 0x401, "gx-" + B: 0x405})
        self.assertEqual(self.assign(A, B), {A: 0x401, B: 0x405})


class FreeGoneTest(SlotsCase):
    """Final stand of 3.3.7.23, F4-a: a held mark was freed only by the reader that first saw a NEW exit, and only with
    a runner; the panel and the CLI read the pool without one and usually saw it first — after ``systemctl restart
    kaskad-gw-xray`` three new exits took 0x406–0x408 and 0x403 of the dead xray stayed held. ``free_gone`` (the
    collector, every round) frees it — rate-limited, systemctl outside the lock, never without the lock or the file."""

    def held_by_this_xray(self):
        self.assign(A, B)
        self.assign(B)                                                      # A deleted while xray runs: 0x401 held
        self.assertEqual(list(self.doc()["held"]), ["0x401"])

    def test_the_collector_frees_it_when_the_panel_saw_the_new_exit_first(self):
        self.held_by_this_xray()
        self.restart()
        self.assertEqual(self.assign(B, C, runner=None)[C], 0x403)         # the panel: first to see C, no runner
        self.assertEqual(self.assign(B, C)[C], 0x403)                       # the collector's pool: nothing new
        self.assertEqual(list(self.doc()["held"]), ["0x401"])               # the stand: held for good
        self.assertEqual(xcount.free_gone(self.r, xcount.Mem(), 1000.0), [0x401])
        self.assertEqual(self.doc()["held"], {})
        self.assertEqual(self.doc()["slots"], {B: 0x402, C: 0x403})
        self.assertEqual(self.assign(B, C, D, runner=None)[D], 0x401)      # the next add takes it
        self.assertTrue(self.show_free and all(self.show_free))             # systemctl never under the lock

    def test_same_xray_keeps_it_and_the_probe_is_rate_limited(self):
        self.held_by_this_xray()
        mem, n = xcount.Mem(), len(self.show_free)
        self.assertEqual(xcount.free_gone(self.r, mem, 1000.0), [])        # the xray that held it still runs
        self.assertEqual(list(self.doc()["held"]), ["0x401"])
        self.assertEqual(len(self.show_free), n + 1)
        self.restart()
        for t in (1010.0, 1000.0 + xcount.FREE_EVERY - 1):                 # collector rounds: not asked again so soon
            self.assertEqual(xcount.free_gone(self.r, mem, t), [])
        self.assertEqual(len(self.show_free), n + 1)
        self.assertEqual(xcount.free_gone(self.r, mem, 1000.0 + xcount.FREE_EVERY), [0x401])
        self.assertEqual(len(self.show_free), n + 2)
        self.assertEqual(xcount.free_gone(self.r, mem, 2000.0), [])         # nothing held: nothing asked
        self.assertEqual(len(self.show_free), n + 2)
        self.assertLessEqual(xcount.FREE_EVERY, 60)

    def test_nothing_asked_without_need(self):
        mem = xcount.Mem()
        self.assertEqual(xcount.free_gone(self.r, mem, 1000.0), [])        # no file
        self.assign(A, B)
        self.assertEqual(xcount.free_gone(self.r, mem, 1000.0), [])        # nothing held
        self.assertEqual(self.show_free, [])
        self.assign(B)
        n = len(self.show_free)
        self.restart()
        self.write_config({"gx-" + A: 0x401}, path=xray.closed_path())     # a config set aside still names it
        self.assertEqual(xcount.free_gone(self.r, mem, 1000.0), [])
        self.assertEqual(xcount.free_gone(None, mem, 1000.0), [])          # no runner (never in the collector)
        self.assertEqual((len(self.show_free), mem.free_at), (n, None))
        self.assertEqual(list(self.doc()["held"]), ["0x401"])
        os.unlink(xray.closed_path())
        self.assertEqual(xcount.free_gone(self.r, mem, 1000.0), [0x401])

    def test_unknown_state_frees_nothing(self):
        self.held_by_this_xray()
        self.restart()
        mem = xcount.Mem()
        for i, x in enumerate(({"rc": 1}, {"state": "activating"}, {"ts": 0})):
            self.x.update(rc=0, state="active", ts=9000000)
            self.x.update(x)
            self.assertEqual(xcount.free_gone(self.r, mem, 1000.0 + i * xcount.FREE_EVERY), [], x)
            self.assertEqual(list(self.doc()["held"]), ["0x401"], x)

    def test_unknown_state_is_rate_limited_too(self):
        # review F4-a: a failing or activating unit must not be asked every round (one probe per FREE_EVERY)
        self.held_by_this_xray()
        self.restart()
        mem, n = xcount.Mem(), len(self.show_free)
        self.x.update(state="activating")
        for t in (1000.0, 1010.0, 1000.0 + xcount.FREE_EVERY - 1):
            self.assertEqual(xcount.free_gone(self.r, mem, t), [])
        self.assertEqual(len(self.show_free), n + 1)
        self.assertEqual(list(self.doc()["held"]), ["0x401"])

    def _unwritable(self, lock_file):
        if os.geteuid() == 0:
            self.skipTest("root writes into a read-only directory")
        self.write_slots({B: 0x402}, {"0x401": {"id": A, "xray": "boot-0:1", "at": 1}})   # A's xray long gone
        if lock_file:
            open(os.path.join(paths.gw_var_dir(), xcount.SLOTS_LOCK), "a").close()
        os.chmod(paths.gw_var_dir(), 0o500)

    def test_no_lock_or_not_written_frees_nothing(self):
        for lock_file in (False, True):
            self._unwritable(lock_file)
            try:
                with mock.patch.object(xcount.util, "log_tr") as log:
                    got = xcount.free_gone(self.r, xcount.Mem(), 1000.0)
            finally:
                os.chmod(paths.gw_var_dir(), 0o700)
            self.assertEqual(got, [], lock_file)
            self.assertEqual(list(self.doc()["held"]), ["0x401"], lock_file)
            self.assertEqual([c[0][0] for c in log.call_args_list], ["gw_exits.log.xmarks"] if lock_file else [])
        self.assertEqual(xcount.free_gone(self.r, xcount.Mem(), 1000.0), [0x401])  # writable again

    def test_a_mark_held_while_systemctl_ran_stays(self):
        """xray restarted again while ``free_gone`` asked, and another reader held C's mark with that newer xray: only
        what was held before the question goes."""
        self.write_slots({B: 0x402}, {"0x401": {"id": A, "xray": "boot-1:1", "at": 1}})

        def show(argv, inp):
            doc = self.doc()
            doc["held"]["0x403"] = {"id": C, "xray": "boot-1:9000000", "at": 2}
            self.write_slots(doc["slots"], doc["held"])
            return self._show(argv, inp)
        r = sysrun.FakeRunner()
        r.on(["systemctl", "show"], show)
        self.assertEqual(xcount.free_gone(r, xcount.Mem(), 1000.0), [0x401])
        self.assertEqual(list(self.doc()["held"]), ["0x403"])

    def test_the_collector_round_calls_it(self):
        """``collect._xc_round`` (after the round, with its runner): ``free_gone`` with the memory of the process and
        its clock; a failure of it never stops the round nor ``tick``."""
        from kaskad.gw import collect
        collect.MEM.reset()
        self.addCleanup(collect.MEM.reset)
        with mock.patch.object(xcount, "tick") as tick, mock.patch.object(xcount, "free_gone") as fg, \
                mock.patch.object(collect, "_mono", lambda: 4242.0):
            collect._xc_round(self.r, [])
            fg.side_effect = RuntimeError("boom")
            collect._xc_round(self.r, [])
        self.assertEqual(fg.call_args_list, [mock.call(self.r, collect.MEM.xc, 4242.0)] * 2)
        self.assertEqual(tick.call_count, 2)
        with mock.patch.object(xcount, "tick", side_effect=RuntimeError("boom")), \
                mock.patch.object(xcount, "free_gone") as fg:
            collect._xc_round(self.r, [])
        fg.assert_called_once()
