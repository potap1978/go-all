"""The results of the unit of probes in metrics.db between the releases (the owner 24.10: migration and a clean
install in every release; release review of 3.3.7.21). The code of before 14.11 wrote a result at the minute of the
collector and knew no ``meta.probe_seq``; this code writes every round by the seq. Here the old code is the real one
— ``metrics.py`` of 3.3.7.8 (tests/fixtures/gw/metrics_schema3.py.txt) and its ``collect._probe_row``:

* old data → this code: a base lived by 3.3.7.8 goes up, nothing of it is counted a second time, the new results —
  once each;
* this code → back to 3.3.7.8 → up again: what the old code wrote in between is not counted again, what it lost
  comes in, once;
* a clean install: from the first round on, every result once."""
import sqlite3

from kaskad import tz
from kaskad.gw import collect, metrics
from kaskad.gw.probe import run as prun
from tests.gw.test_metrics_activity import dump, stage_3
from tests.helpers import RootCase

MB = 1000 * 1000
T0 = 1790000000                                   # the old days
PROBE = ("speed", "svc", "geo", "traffic")


def probe_row_3378(w, r):
    """``collect._probe_row`` of 3.3.7.8 (abe39661), as it was: no upload of the speed test yet."""
    eid, ts = r.get("exit"), r.get("ts")
    k = r.get("kind")
    if k == "speed":
        w.add_speed(eid, ts, mbps=r.get("mbps"), ttfb_ms=r.get("ttfb_ms"), tls_ms=r.get("tls_ms"),
                    nbytes=r.get("bytes"), host=r.get("host"), ok=bool(r.get("ok")), why=r.get("why"))
    elif k == "svc":
        w.add_svc(eid, r.get("svc"), ts, bool(r.get("ok")), code=r.get("code"), ms=r.get("ms"))
    elif k == "geo" and r.get("loc"):
        w.add_geo(eid, ts, r.get("ip"), r.get("loc"))
    if r.get("bytes"):
        w.add_traffic(eid, tz.day(ts), probe=int(r.get("bytes") or 0))


def run_of_the_unit(ts, eid="e-1a2b3c4d5e", up=False):
    """What a run of the unit of probes commits: the countries (one not read — no row of its own, only bytes), a
    speed test (``up`` — with the upload, the unit of 3.3.7.17 and later), two services."""
    speed = {"exit": eid, "kind": "speed", "ts": ts + 3, "ok": True, "mbps": 88.5, "ttfb_ms": 120.0, "tls_ms": 30.0,
             "bytes": 10 * MB, "host": "speed.example.com"}
    if up:
        speed.update(up_mbps=40.25, up_bytes=4 * MB)
    return prun.commit([
        {"exit": eid, "kind": "geo", "ts": ts, "ip": "203.0.113.7", "loc": "FI", "ok": True, "bytes": 700},
        {"exit": "e-6f7a8b9c0d", "kind": "geo", "ts": ts, "ip": None, "loc": None, "ok": False, "why": "status",
         "bytes": 500},
        speed,
        {"exit": eid, "kind": "svc", "svc": "youtube", "ts": ts + 9, "ok": True, "code": 200, "ms": 296.0,
         "bytes": 3000},
        {"exit": eid, "kind": "svc", "svc": "telegram", "ts": ts + 9, "ok": False, "code": None, "ms": None,
         "bytes": 0}])


RUN = 700 + 10 * MB + 3000                         # the bytes of a run through e-1a2b3c4d5e (the upload — 4 MB more)
LOST = 500                                         # … and of the country not read, through e-6f7a8b9c0d


class ProbeUpCase(RootCase):
    def setUp(self):
        super().setUp()
        collect.MEM.reset()
        self.addCleanup(collect.MEM.reset)

    def old_minute(self, rows):
        """The collector of 3.3.7.8 at its minute: the results of this round, by its own writer."""
        collect.MEM.reset()                          # one writer at a time: this code's is closed
        w = stage_3().open_writer()
        self.assertIsNotNone(w)
        try:
            for r in rows:
                probe_row_3378(w, r)
        finally:
            w.close()

    def new_round(self, restart=False):
        """A round of the collector of this code (``restart`` — a new process)."""
        if restart:
            collect.MEM.reset()
        collect._probe_history()

    def base(self):
        c = sqlite3.connect(metrics.paths.metrics_db())
        try:
            return dump(c, PROBE + ("speed_up",)), dict(c.execute("SELECT k, v FROM meta"))
        finally:
            c.close()

    def probe_bytes(self):
        """{exit: the bytes of its probes in ``traffic``, all days}."""
        out = {}
        for e, _, _, _, p in self.base()[0]["traffic"]:
            out[e] = out.get(e, 0) + p
        return out


class From3378Test(ProbeUpCase):
    def test_a_base_lived_by_3_3_7_8_goes_up_and_counts_nothing_twice(self):
        for i in range(3):                           # 3.3.7.8 lives: three runs at its minutes …
            self.old_minute(run_of_the_unit(T0 + 600 * i))
        run_of_the_unit(T0 + 1800)                   # … and one between them, lost by it
        rows, meta = self.base()
        self.assertEqual((meta["schema"], "probe_seq" in meta), ("3", False))
        self.assertEqual(self.probe_bytes(), {"e-1a2b3c4d5e": 3 * RUN, "e-6f7a8b9c0d": 3 * LOST})
        self.new_round()                             # the way up: SCHEMA and the seq of the unit, nothing else
        up, meta = self.base()
        self.assertEqual((meta["schema"], meta["probe_seq"]), (str(metrics.SCHEMA), "20"))
        self.assertEqual(dict((t, up[t]) for t in PROBE), dict((t, rows[t]) for t in PROBE))
        self.assertEqual(up["speed_up"], [])
        run_of_the_unit(T0 + 2400, up=True)          # the unit of this code: every result once
        self.new_round()
        self.new_round(restart=True)
        self.new_round()
        up, meta = self.base()
        self.assertEqual(meta["probe_seq"], "25")
        self.assertEqual(self.probe_bytes(), {"e-1a2b3c4d5e": 4 * RUN + 4 * MB, "e-6f7a8b9c0d": 4 * LOST})
        self.assertEqual((len(up["speed"]), len(up["speed_up"]), len(up["svc"]), len(up["geo"])), (4, 1, 8, 4))


class BackTest(ProbeUpCase):
    def test_back_to_3_3_7_8_and_up_again(self):
        self.new_round()                             # this code lives: a run, written by the seq
        run_of_the_unit(T0, up=True)
        self.new_round()
        self.assertEqual(self.base()[1]["probe_seq"], "5")
        self.old_minute(run_of_the_unit(T0 + 600))   # back to 3.3.7.8: a run at its minute …
        run_of_the_unit(T0 + 1200)                   # … one it lost …
        self.old_minute(run_of_the_unit(T0 + 1800))  # … and one more at a minute
        rows, meta = self.base()
        self.assertEqual((meta["schema"], meta["probe_seq"]), (str(metrics.SCHEMA), "5"))   # the seq: not its to move
        self.assertEqual(self.probe_bytes(), {"e-1a2b3c4d5e": 3 * RUN + 4 * MB, "e-6f7a8b9c0d": 3 * LOST})
        self.new_round()                             # up again: the three runs of the file are above the seq
        up, meta = self.base()
        self.assertEqual(meta["probe_seq"], "20")
        self.assertEqual(self.probe_bytes()["e-1a2b3c4d5e"], 4 * RUN + 4 * MB)      # the lost run in, nothing twice
        # the country not read leaves no row: the run 3.3.7.8 lost goes with those it wrote — not counted, not twice
        self.assertEqual(self.probe_bytes()["e-6f7a8b9c0d"], 3 * LOST)
        self.assertEqual((len(up["speed"]), len(up["svc"]), len(up["geo"])), (4, 8, 4))
        for t in ("speed", "svc", "geo"):            # what 3.3.7.8 wrote is as it wrote it
            self.assertEqual([r for r in up[t] if r in rows[t]], rows[t], t)
        self.new_round(restart=True)                 # and stays so; the next run — once
        run_of_the_unit(T0 + 2400, up=True)
        self.new_round()
        self.new_round(restart=True)
        self.assertEqual(self.base()[1]["probe_seq"], "25")
        self.assertEqual(self.probe_bytes(), {"e-1a2b3c4d5e": 5 * RUN + 8 * MB, "e-6f7a8b9c0d": 4 * LOST})


class NewInstallTest(ProbeUpCase):
    def test_a_new_install_counts_every_result_once(self):
        self.new_round()                             # no base, no file of the unit: both begin
        rows, meta = self.base()
        self.assertEqual((meta["schema"], meta["probe_seq"]), (str(metrics.SCHEMA), "0"))
        self.assertEqual(rows, dict((t, []) for t in PROBE + ("speed_up",)))
        run_of_the_unit(T0, up=True)
        self.new_round()
        self.new_round()
        run_of_the_unit(T0 + 600, up=True)           # a result while the collector is down
        self.new_round(restart=True)
        rows, meta = self.base()
        self.assertEqual(meta["probe_seq"], "10")
        self.assertEqual(self.probe_bytes(), {"e-1a2b3c4d5e": 2 * (RUN + 4 * MB), "e-6f7a8b9c0d": 2 * LOST})
        self.assertEqual((len(rows["speed"]), len(rows["speed_up"]), len(rows["svc"]), len(rows["geo"])), (2, 2, 4, 2))

    def test_the_unit_was_there_before_the_base(self):
        run_of_the_unit(T0)                          # the files of the unit of a node whose base is made anew
        self.new_round()
        rows, meta = self.base()
        self.assertEqual((meta["probe_seq"], rows["speed"], rows["traffic"]), ("5", [], []))
        run_of_the_unit(T0 + 600)
        self.new_round()
        self.assertEqual(self.probe_bytes(), {"e-1a2b3c4d5e": RUN, "e-6f7a8b9c0d": LOST})
