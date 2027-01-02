"""T-doh-guard 14.11: the results of the unit of probes reach metrics.db every round, not only with the minute.

From 16.10 (6812bbc7) ``_results`` took the new rows every round but only ``_minute`` wrote them — and it returns
before 60 s: the rows of every other round were lost (speed/svc/geo of a live hub: 0 rows; «Проверить скорость» of
the CLI waited 60 s for nothing). Now ``collect._probe_history`` writes them by ``meta.probe_seq`` of the base, in one
transaction with it (``metrics.Writer.write_probe``)."""
import sqlite3
import time
from unittest import mock

from kaskad.gw import cli_policy, collect, metrics
from kaskad.gw.probe import run as prun
from tests.gw.test_s1_t10 import T10Case
from tests.helpers import RootCase

MB = 1000 * 1000


def _speed(eid, ts, mbps=97.52, manual=False):
    r = {"exit": eid, "kind": "speed", "ts": ts, "ok": True, "mbps": mbps, "bytes": 10 * MB, "up_mbps": 70.31,
         "up_bytes": 4 * MB}
    if manual:
        r["manual"] = True
    return r


def _table(name, cols="*"):
    c = sqlite3.connect(metrics.paths.metrics_db())
    try:
        return c.execute("SELECT %s FROM %s ORDER BY 1" % (cols, name)).fetchall()
    finally:
        c.close()


class RoundTest(T10Case):
    """The collector of a hub: a result between two minutes is in metrics.db after the next round."""

    def quiet_minute(self):
        collect.MEM.minute_at = collect._mono()          # the minute was just written: the next round is not a minute

    def tick(self):
        self.quiet_minute()
        at = collect.MEM.minute_at
        collect.tick(self.w.runner)
        self.assertEqual(collect.MEM.minute_at, at)      # the round did not write a minute (the gate of 60 s held)

    def test_a_result_between_minutes_gets_in(self):
        ts = int(time.time())
        self.tick()
        prun.commit([_speed(self.vid, ts),
                     {"exit": self.vid, "kind": "svc", "svc": "youtube", "ts": ts, "ok": True, "code": 200, "ms": 296},
                     {"exit": self.vid, "kind": "geo", "ts": ts, "ip": "203.0.113.7", "loc": "FI", "how": "plan"}])
        self.tick()
        self.assertEqual(_table("speed", "exit, ts, mbps, ok"), [(self.vid, ts, 97.52, 1)])
        self.assertEqual(_table("speed_up", "exit, ts, mbps, ok"), [(self.vid, ts, 70.31, 1)])
        self.assertEqual(_table("svc", "exit, svc, ts, ok, code"), [(self.vid, "youtube", ts, 1, 200)])
        self.assertEqual(_table("geo", "exit, ts, ip, loc"), [(self.vid, ts, "203.0.113.7", "FI")])
        self.assertEqual(_table("traffic", "exit, probe"), [(self.vid, 14 * MB)])
        self.tick()                                      # the same rows are not written twice
        self.assertEqual(_table("traffic", "exit, probe"), [(self.vid, 14 * MB)])

    def test_a_restart_neither_loses_nor_doubles(self):
        ts = int(time.time())
        self.tick()
        prun.commit([_speed(self.vid, ts)])
        self.tick()
        collect.MEM.reset()                              # the collector stops (its writer closed) …
        prun.commit([_speed(self.vid, ts + 5, mbps=50.0)])   # … a result comes meanwhile
        collect.tick(self.w.runner)                      # a new process: its first round
        self.assertEqual(_table("speed", "ts, mbps"), [(ts, 97.52), (ts + 5, 50.0)])
        self.assertEqual(_table("traffic", "exit, probe"), [(self.vid, 28 * MB)])

    def test_a_rollback_and_up_again_through_the_round(self):
        """3.3.7.22: the collector of before the seq took a run of the unit at its minute; back on this code its
        first round does not add the bytes of that run again (``RollbackTest`` — the cases)."""
        ts = int(time.time())
        self.tick()
        prun.commit([_speed(self.vid, ts)])
        self.tick()
        run = prun.commit([_speed(self.vid, ts + 60, mbps=50.0), _svc(self.vid, ts + 61)])
        old_minute(collect._writer(), run)               # the old code: the rows, not the seq
        collect.MEM.reset()
        collect.tick(self.w.runner)                      # this code again: a new process, its first round
        self.tick()
        self.assertEqual(_table("speed", "ts, mbps"), [(ts, 97.52), (ts + 60, 50.0)])
        self.assertEqual(_probe_bytes(), {self.vid: 28 * MB + 3000})

    def test_the_cli_gets_its_speed_after_the_next_round(self):
        from kaskad.gw.probe import unit
        clock = [time.time()]
        start = clock[0]
        rounds = []

        def manual(r, eid, force=False):                 # the unit: its result ≈ 8 s later
            rounds.append(eid)

        def sleep(s):                                    # one round of the collector per wait of the CLI
            clock[0] += s
            if clock[0] - start >= 8 and len(rounds) == 1:
                prun.commit([_speed(self.vid, int(start) + 1, manual=True)])
                rounds.append("done")
            self.tick()

        self.tick()
        with mock.patch.object(unit, "manual", manual), mock.patch.object(cli_policy, "_now", lambda: clock[0]), \
                mock.patch.object(cli_policy, "_sleep", sleep):
            rc, doc, err = self.run_json("gw", "exit-speedtest", self.vid)
        self.assertEqual(rc, 0, (doc, err))
        self.assertEqual(doc["speed"]["mbps"], 97.52)
        self.assertLessEqual(clock[0] - start, 8 + 2 * cli_policy.SPEED_POLL)


class WriterCase(RootCase):
    """The base of a node and the collector's writer on it; ``restart`` — the collector stops and starts again."""

    def setUp(self):
        super().setUp()
        collect.MEM.reset()
        self.addCleanup(collect.MEM.reset)               # closes the writer the test left open
        self.open()

    def open(self):
        self.w = collect.MEM.metrics = metrics.open_writer()   # the collector's writer is this one
        self.assertIsNotNone(self.w)

    def restart(self):
        collect.MEM.reset()                              # its writer closed, its memory gone
        self.open()

    def journal(self):
        try:
            return self.read("/var/log/kaskad.log").splitlines()
        except OSError:
            return []


class WriteProbeTest(WriterCase):
    """``Writer.write_probe``: one transaction with the seq; a bad row skipped, a failure of the base — nothing."""

    def test_new_base_starts_after_the_unit(self):
        prun.commit([_speed("e-a", 1000)])
        collect._probe_history()
        self.assertEqual((self.w.probe_seq(), _table("speed")), (1, []))   # what was there before: not taken
        prun.commit([_speed("e-a", 1100)])
        collect._probe_history()
        self.assertEqual((self.w.probe_seq(), _table("speed", "ts")), (2, [(1100,)]))

    def test_a_bad_row_is_skipped_the_rest_written(self):
        self.assertTrue(self.w.write_probe([_speed("e-a", "not a time"), _speed("e-b", 1000)], 7, collect._probe_row))
        self.assertEqual((self.w.probe_seq(), _table("speed", "exit")), (7, [("e-b",)]))

    def test_a_failure_of_the_base_writes_nothing(self):
        def put(w, r):
            collect._probe_row(w, r)
            raise sqlite3.OperationalError("database or disk is full")
        self.assertFalse(self.w.write_probe([_speed("e-a", 1000)], 3, put))
        self.assertEqual((self.w.probe_seq(), _table("speed"), _table("traffic")), (None, [], []))
        self.assertTrue(self.w.add_geo("e-a", 1000, "203.0.113.7", "FI"))   # the writer goes on as before

    def test_the_unit_numbering_anew_takes_its_file(self):
        self.assertTrue(self.w.write_probe((), 500, collect._probe_row))
        prun.commit([_speed("e-a", 1000)])                   # probe-results.json and probe-state.json were removed
        collect._probe_history()
        self.assertEqual((self.w.probe_seq(), _table("speed", "ts")), (1, [(1000,)]))

    def test_an_unreadable_file_keeps_the_seq(self):
        prun.commit([_speed("e-a", 1000)])
        self.assertTrue(self.w.write_probe((), 9, collect._probe_row))
        with open(metrics.paths.probe_results(), "w") as f:
            f.write("{broken")
        collect._probe_history()
        self.assertEqual((self.w.probe_seq(), _table("speed")), (9, []))


# -- 3.3.7.22 (release review of 3.3.7.21): a rollback to the code of before the seq; what a failure of the base is --

def _svc(eid, ts, svc="youtube", nbytes=3000):
    return {"exit": eid, "kind": "svc", "svc": svc, "ts": ts, "ok": True, "code": 200, "ms": 296, "bytes": nbytes}


def _geo(eid, ts, loc="FI", nbytes=700, how="plan"):
    return {"exit": eid, "kind": "geo", "ts": ts, "ip": "203.0.113.7" if loc else None, "loc": loc, "ok": bool(loc),
            "why": None if loc else "status", "bytes": nbytes, "how": how}


def _probe_bytes():
    """{exit: the bytes of its probes in ``traffic``, all days}."""
    return dict(_table("traffic GROUP BY exit", "exit, SUM(probe)"))


def old_minute(w, rows):
    """The collector of before 14.11 (6812bbc7 … a3429230) at its minute: the results that came in this round, each
    in a transaction of its own (``for r in res["probe_rows"]: _probe_row(w, r)``); it knows no ``meta.probe_seq``."""
    for r in rows:
        collect._probe_row(w, r)


class RollbackTest(WriterCase):
    """The code of before the seq wrote results and left ``meta.probe_seq`` where it was: back on this code every
    result is in ``traffic.probe`` once."""

    def test_a_rollback_and_up_again_counts_every_result_once(self):
        collect._probe_history()                         # a new base: from the unit's seq on
        prun.commit([_speed("e-a", 1000)])
        collect._probe_history()
        self.assertEqual((self.w.probe_seq(), _probe_bytes()), (1, {"e-a": 14 * MB}))
        # the rollback: a run of the unit — the countries (one not read), a speed test, a service — and the minute
        # of the old collector takes them; the results of its other rounds it loses
        run = prun.commit([_geo("e-a", 1100), _geo("e-b", 1100, loc=None, nbytes=500), _speed("e-a", 1101),
                           _svc("e-a", 1102)])
        old_minute(self.w, run)
        prun.commit([_svc("e-a", 1200), _speed("e-b", 1201, mbps=50.0)])
        once = {"e-a": 14 * MB + 700 + 14 * MB + 3000, "e-b": 500}
        self.assertEqual((self.w.probe_seq(), _probe_bytes()), (1, once))
        self.restart()                                   # up again
        collect._probe_history()
        once = {"e-a": once["e-a"] + 3000, "e-b": 500 + 14 * MB}       # what the old one lost comes in, once
        self.assertEqual((self.w.probe_seq(), _probe_bytes()), (7, once))
        self.assertEqual(_table("speed", "exit, ts, mbps"), [("e-a", 1000, 97.52), ("e-a", 1101, 97.52),
                                                              ("e-b", 1201, 50.0)])
        self.assertEqual(_table("speed_up", "exit, ts"), [("e-a", 1000), ("e-a", 1101), ("e-b", 1201)])
        self.assertEqual(_table("svc", "exit, svc, ts"), [("e-a", "youtube", 1102), ("e-a", "youtube", 1200)])
        self.assertEqual(_table("geo", "exit, ts, loc"), [("e-a", 1100, "FI")])
        collect._probe_history()                         # and stays so
        self.restart()
        collect._probe_history()
        self.assertEqual((self.w.probe_seq(), _probe_bytes()), (7, once))

    def test_the_old_code_wrote_all_of_the_file(self):
        collect._probe_history()
        run = prun.commit([_speed("e-a", 1000), _svc("e-a", 1001), _svc("e-a", 1001, svc="telegram"),
                           _geo("e-a", 1002)])
        old_minute(self.w, run)
        was = (_table("speed"), _table("speed_up"), _table("svc"), _table("geo"), _table("traffic"))
        self.restart()
        collect._probe_history()
        self.assertEqual((_table("speed"), _table("speed_up"), _table("svc"), _table("geo"), _table("traffic")), was)
        self.assertEqual((self.w.probe_seq(), _probe_bytes()), (4, {"e-a": 14 * MB + 3000 + 3000 + 700}))

    def test_two_results_of_one_key_in_a_batch_are_both_counted(self):
        """The country of an exit read twice within a second (the reading, then the extra pass): one row of ``geo``,
        the bytes of both — as before; and once only when the old code has written them."""
        collect._probe_history()
        run = prun.commit([_geo("e-a", 1000, nbytes=700), _geo("e-a", 1000, nbytes=650, how="pass")])
        collect._probe_history()
        self.assertEqual((_table("geo", "exit, ts"), _probe_bytes()), ([("e-a", 1000)], {"e-a": 1350}))
        run = prun.commit([_geo("e-b", 1000, nbytes=700), _geo("e-b", 1000, nbytes=650, how="pass")])
        old_minute(self.w, run)
        self.restart()
        collect._probe_history()
        self.assertEqual((self.w.probe_seq(), _probe_bytes()), (4, {"e-a": 1350, "e-b": 1350}))

    def test_a_result_without_a_row_of_its_own_is_counted_when_nothing_was_written_by_another(self):
        collect._probe_history()
        prun.commit([_geo("e-a", 1000, loc=None, nbytes=500), {"exit": "e-a", "kind": "geo_pass", "ts": 1000,
                                                                "locs": {}, "direct_loc": "RU", "suspect": None}])
        collect._probe_history()
        self.assertEqual((self.w.probe_seq(), _table("geo"), _probe_bytes()), (2, [], {"e-a": 500}))
        prun.commit([_geo("e-a", 1100, loc=None, nbytes=500), _svc("e-a", 1100)])   # beside a result with a row
        collect._probe_history()
        self.assertEqual((self.w.probe_seq(), _probe_bytes()), (4, {"e-a": 500 + 500 + 3000}))

    def test_the_files_of_the_unit_put_back_are_not_counted_again(self):
        """The seq of the base above the file (the unit's files of an older copy put back): all of the file is taken
        as new — what the base has of it already is not counted a second time."""
        collect._probe_history()
        prun.commit([_speed("e-a", 1000), _svc("e-a", 1001)])
        collect._probe_history()
        self.assertTrue(self.w.write_probe((), 500, collect._probe_row))     # the seq of the files that are gone
        prun.commit([_svc("e-a", 1100)])
        collect._probe_history()
        self.assertEqual((self.w.probe_seq(), _probe_bytes()), (3, {"e-a": 14 * MB + 3000 + 3000}))

    def test_the_key_of_a_result(self):
        key = collect._probe_key
        self.assertEqual(key(_speed("e-a", 1000)), ("speed", ("e-a", 1000)))
        self.assertEqual(key(_svc("e-a", 1000.9)), ("svc", ("e-a", "youtube", 1000)))    # int(ts), as add_svc keeps it
        self.assertEqual(key(_geo("e-a", "1000")), ("geo", ("e-a", 1000)))
        for r in (_geo("e-a", 1000, loc=None), {"exit": "e-a", "kind": "geo_pass", "ts": 1000},
                  {"exit": "e-a", "kind": "later", "ts": 1000, "bytes": 5}, _speed("e-a", "not a time"),
                  _speed("e-a", None), _speed("e-a", 0), _speed("e-a", True), _speed("e-a", float("inf")),
                  _speed("e-a", [1000])):
            self.assertIsNone(key(r), r)
        self.assertTrue(self.w.add_speed("e-a", 1000, mbps=1.0))
        self.assertTrue(self.w.probe_there("speed", ("e-a", 1000)))
        for table, k in (("speed", ("e-a", 1001)), ("speed", ("e-b", 1000)), ("svc", ("e-a", "youtube", 1000)),
                         ("geo", ("e-a", 1000)), ("speed", ({"no": "key"}, 1000)), ("speed", ("e-a",)),
                         ("traffic", ("e-a", 1000))):
            self.assertFalse(self.w.probe_there(table, k), (table, k))


class FailureKindTest(WriterCase):
    """What of a failure of sqlite may pass (the same rows next round) and what never will (left out, the rest
    written): by the errors SQLite itself raises here."""

    def raised(self, conn, sql, args=()):
        with self.assertRaises(sqlite3.Error) as cm:
            conn.execute(sql, args)
        return cm.exception

    def test_no_place_in_the_base(self):
        c = sqlite3.connect(":memory:")
        self.addCleanup(c.close)
        c.execute("CREATE TABLE t (a, b)")
        for sql in ("INSERT INTO nope VALUES (1)", "SELECT 1 FROM nope WHERE a = 1", "UPDATE t SET c = c + 1",
                    "SELECT 1 FROM t WHERE c = 1", "INSERT OR REPLACE INTO t VALUES (1)",
                    "INSERT INTO t VALUES (1, 2, 3)", "INSERT INTO t (a, c) VALUES (1, 2)"):
            e = self.raised(c, sql)
            self.assertIsInstance(e, sqlite3.OperationalError, sql)
            self.assertTrue(metrics._schema_failure(e), (sql, str(e)))
            self.assertFalse(metrics._base_failure(e), (sql, str(e)))

    def test_a_lock_may_pass(self):
        other = sqlite3.connect(self.w.path, timeout=0)
        self.addCleanup(other.close)
        other.execute("BEGIN IMMEDIATE")
        self.w.conn.execute("PRAGMA busy_timeout=0")
        e = self.raised(self.w.conn, "INSERT OR REPLACE INTO meta (k, v) VALUES ('x', '1')")
        other.rollback()
        self.assertIn("locked", str(e))
        self.assertEqual((metrics._base_failure(e), metrics._schema_failure(e)), (True, False))

    def test_the_words_of_what_may_pass(self):
        for text in ("database is locked", "database table is locked", "disk I/O error", "database or disk is full",
                     "attempt to write a readonly database", "unable to open database file", "locking protocol",
                     "database schema has changed", "interrupted", "cannot commit - no transaction is active",
                     "something this code has never seen"):
            e = sqlite3.OperationalError(text)
            self.assertEqual((metrics._base_failure(e), metrics._schema_failure(e)), (True, False), text)
        for e in (sqlite3.DatabaseError("database disk image is malformed"), sqlite3.InternalError("internal")):
            self.assertEqual((metrics._base_failure(e), metrics._schema_failure(e)), (True, False), e)
        busy = sqlite3.OperationalError("no such table: speed")          # Python 3.11+: the code says «busy»
        busy.sqlite_errorcode = 5
        self.assertEqual((metrics._base_failure(busy), metrics._schema_failure(busy)), (True, False))
        plain = sqlite3.OperationalError("no such table: speed")
        plain.sqlite_errorcode = 1
        self.assertEqual((metrics._base_failure(plain), metrics._schema_failure(plain)), (False, True))

    def test_a_bad_row_is_neither(self):
        for e in (sqlite3.IntegrityError("UNIQUE constraint failed"), sqlite3.DataError("too big"),
                  sqlite3.InterfaceError("Error binding parameter 0"), sqlite3.ProgrammingError("no such table: x"),
                  ValueError("no such table: x"), TypeError("x")):
            self.assertEqual((metrics._base_failure(e), metrics._schema_failure(e)), (False, False), e)


class _LookupLocked(object):
    """The connection of the writer whose «is the row there» (``Writer.probe_there``: SELECT 1 FROM …) finds the base
    locked; everything else goes to the real one."""

    def __init__(self, conn):
        self._conn = conn

    def execute(self, sql, *args):
        if sql.startswith("SELECT 1 FROM"):
            raise sqlite3.OperationalError("database is locked")
        return self._conn.execute(sql, *args)

    def __getattr__(self, name):
        return getattr(self._conn, name)

    def __enter__(self):
        return self._conn.__enter__()

    def __exit__(self, *exc):
        return self._conn.__exit__(*exc)


class NoPlaceTest(WriterCase):
    """A base this code cannot write a table of (altered by a later code, then the code rolled back; a table gone):
    that part of a result is left out with one line in the journal, the rest is written and the seq moves — the
    results do not come again every round. A lock, a full disk: nothing written, the same results next round."""

    HOST = "speed.example.com"

    def run_of_the_unit(self, ts):
        return prun.commit([dict(_speed("e-a", ts), host=self.HOST), _svc("e-a", ts + 1), _geo("e-a", ts + 2)])

    def no_place(self):
        return [ln for ln in self.journal() if "no place" in ln]

    def test_a_table_of_another_shape_does_not_hold_the_rest(self):
        collect._probe_history()
        self.w.conn.execute("ALTER TABLE speed ADD COLUMN later TEXT")       # a later code; then back to this one
        self.w.conn.commit()
        self.run_of_the_unit(1000)
        collect._probe_history()
        self.assertEqual(self.w.probe_seq(), 3)
        self.assertEqual((_table("speed"), _table("speed_up", "exit, ts"), _table("svc", "exit, ts"),
                          _table("geo", "exit, ts")), ([], [("e-a", 1000)], [("e-a", 1001)], [("e-a", 1002)]))
        self.assertEqual(_probe_bytes(), {"e-a": 14 * MB + 3000 + 700})      # the bytes went through the exit: counted
        said = self.no_place()
        self.assertEqual(len(said), 1, said)
        self.assertIn("GW metrics.db: speed: the base has no place for it (table speed has 10 columns but 9 values "
                      "were supplied)", said[0])
        for secret in (self.HOST, "e-a", "97.52"):                           # no value of the row in the line
            self.assertNotIn(secret, said[0])
        for ts in (1100, 1200):                                              # the next runs: no new line, no retry
            self.run_of_the_unit(ts)
            collect._probe_history()
            collect._probe_history()
        self.assertEqual((self.w.probe_seq(), len(self.no_place())), (9, 1))
        self.assertEqual((_table("speed"), len(_table("svc")), _probe_bytes()),
                         ([], 3, {"e-a": 3 * (14 * MB + 3000 + 700)}))
        self.assertTrue(self.w.add_geo("e-a", 5000, "203.0.113.7", "FI"))    # the writer goes on as before

    def test_a_table_that_is_gone(self):
        collect._probe_history()
        for t in ("speed_up", "traffic"):
            self.w.conn.execute("DROP TABLE %s" % t)
        self.w.conn.commit()
        self.run_of_the_unit(1000)
        collect._probe_history()
        self.assertEqual((self.w.probe_seq(), _table("speed", "exit, ts"), _table("svc", "exit, ts")),
                         (3, [("e-a", 1000)], [("e-a", 1001)]))
        self.assertEqual(sorted(ln.split("GW metrics.db: ")[1].split(":")[0] for ln in self.no_place()),
                         ["speed_up", "traffic"])

    def test_a_table_gone_is_not_taken_for_a_result_written(self):
        """``probe_there`` on a table the base does not have: «not there», the result goes its usual way."""
        collect._probe_history()
        self.w.conn.execute("DROP TABLE svc")
        self.w.conn.commit()
        self.run_of_the_unit(1000)
        collect._probe_history()
        self.assertEqual((self.w.probe_seq(), _probe_bytes()), (3, {"e-a": 14 * MB + 3000 + 700}))

    def test_a_lock_holds_everything_and_the_results_come_again(self):
        collect._probe_history()
        self.run_of_the_unit(1000)
        other = sqlite3.connect(self.w.path, timeout=0)                      # somebody holds the base
        self.addCleanup(other.close)
        other.execute("BEGIN IMMEDIATE")
        self.w.conn.execute("PRAGMA busy_timeout=0")
        collect._probe_history()
        collect._probe_history()
        self.assertEqual((self.w.probe_seq(), _table("speed"), _table("svc"), _table("traffic")), (0, [], [], []))
        self.assertEqual(self.no_place(), [])
        self.assertEqual(len([ln for ln in self.journal() if "probe_seq failed: database is locked" in ln]), 1)
        other.rollback()
        collect._probe_history()
        collect._probe_history()
        self.assertEqual((self.w.probe_seq(), len(_table("speed")), _probe_bytes()), (3, 1, {"e-a": 14 * MB + 3700}))

    def test_a_lock_on_the_lookup_holds_the_round(self):
        """``Writer.probe_there`` with the base locked raises (release review 3.3.7.22): taken for «not there», what the
        code of before the seq has written would be counted a second time. Nothing is written; next round — once."""
        collect._probe_history()
        old_minute(self.w, self.run_of_the_unit(1000))      # a rollback: the old code wrote them, the seq stayed
        self.restart()                                       # up again
        once = (0, {"e-a": 14 * MB + 3700})
        self.assertEqual((self.w.probe_seq(), _probe_bytes()), once)
        with mock.patch.object(self.w, "conn", _LookupLocked(self.w.conn)):
            with self.assertRaises(sqlite3.OperationalError) as cm:
                collect._probe_history()
        self.assertEqual(str(cm.exception), "database is locked")
        self.assertEqual((self.w.probe_seq(), _probe_bytes()), once)
        collect._probe_history()
        self.assertEqual((self.w.probe_seq(), _probe_bytes()), (3, once[1]))
        collect._probe_history()
        self.assertEqual((self.w.probe_seq(), _probe_bytes(), len(_table("speed"))), (3, once[1], 1))

    def test_a_full_disk_in_the_middle_writes_nothing(self):
        collect._probe_history()
        self.run_of_the_unit(1000)
        real = self.w.add_geo
        with mock.patch.object(self.w, "add_geo", side_effect=sqlite3.OperationalError("database or disk is full")):
            collect._probe_history()                     # speed and svc were in the transaction already
            self.assertEqual((self.w.probe_seq(), _table("speed"), _table("svc"), _table("traffic")), (0, [], [], []))
        self.assertEqual(self.w.add_geo, real)
        collect._probe_history()
        self.assertEqual((self.w.probe_seq(), _probe_bytes()), (3, {"e-a": 14 * MB + 3700}))
