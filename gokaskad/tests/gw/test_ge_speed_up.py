"""Тест скорости: отдача ↑ рядом с приёмом ↓ (владелец 03.11, GOAL-2026-11-02 «экран «Группы»»; бриф
BRIEF-code-groups-exits-api-2026-11-03 п. 1): тот же замок и бюджет, байты отдачи — в дневном и месячном лимите, поля в
метриках выхода (metrics.db SCHEMA 5 ``speed_up``, ``speed.up`` строки выхода). Без сети: сокеты — подделки."""

import os
import sqlite3
import socket
from unittest import mock

from kaskad import paths
from kaskad.gw import collect, metrics, policy_ops as pops
from kaskad.gw.probe import fetch, run, speed
from tests.gw import oldcode
from tests.gw.test_probe_fetch import Base, FakeSock, resp
from tests.gw.test_probe_run import A, B, NOW, RunCase
from tests.helpers import RootCase

MB = 1000 * 1000


class UpSock(FakeSock):
    """A TLS socket of a fake server that takes the upload at ``rate`` bytes/s (``stall`` — a sendall past it times
    out), then answers ``chunks``."""

    def __init__(self, clock, chunks, rate=None, stall_at=None):
        FakeSock.__init__(self, clock, chunks)
        self.rate, self.stall_at, self.n = rate, stall_at, 0

    def sendall(self, b):
        b = bytes(b)
        if self.stall_at is not None and self.n >= self.stall_at:
            self.clock.t += self.timeout or 1.0
            raise socket.timeout()
        self.n += len(b)
        if self.rate:
            self.clock.t += len(b) / float(self.rate)
        self.sent += b[:200] if self.n > 200 else b              # the head and a little: never 10 MB in memory


class SafePostTest(Base):
    def post(self, url="https://speed.cloudflare.com/__up", progress=None, **kw):
        with mock.patch.object(fetch, "open_tls", self.fake_open), \
                mock.patch.object(fetch, "resolve", self.fake_resolve):
            return fetch.safe_post(url, fetch.Via("awg", mark=257), fetch.limits(**kw), fetch.Guard(),
                                   progress=progress)

    def fake_open(self, via, ip, port, host, lim):
        self.opened.append((ip, port, host))
        s = UpSock(self.clock, self.answers.pop(0), rate=self.rate, stall_at=getattr(self, "stall_at", None))
        self.socks.append(s)
        return s, 12.5

    def setUp(self):
        super().setUp()
        self.dns = {"speed.cloudflare.com": [["8.8.8.8"]]}
        self.rate = 1250000                                     # 10 Mbit/s

    def test_the_whole_body_then_the_answer(self):
        self.answers = [[resp(200, b"{}")]]
        seen = []
        r = self.post(max_mb=2, max_s=8, progress=lambda *a: seen.append(a))
        self.assertEqual((r["status"], r["sent"], r["stopped"]), (200, 2 * MB, None))
        head = self.socks[0].sent.split(b"\r\n\r\n", 1)[0].decode()
        self.assertTrue(head.startswith("POST /__up HTTP/1.1\r\n"))
        self.assertIn("Host: speed.cloudflare.com\r\n", head)
        self.assertIn("Content-Length: 2000000\r\n", head)
        self.assertIn("User-Agent: Kaskad-speedtest\r\n", head)
        self.assertEqual(self.opened, [("8.8.8.8", 443, "speed.cloudflare.com")])     # the checked IP
        self.assertEqual(r["tx"], 2 * MB + len(head) + 4)
        self.assertAlmostEqual(r["mbps"], 10.0, delta=0.3)
        self.assertFalse(r["short"])
        self.assertTrue(self.socks[0].reset)
        self.assertTrue(seen and all(p == "up" for p, _, _ in seen))
        self.assertTrue(all(b2 >= b1 for (_, b1, _), (_, b2, _) in zip(seen, seen[1:])))

    def test_cut_by_the_time_counts_what_went(self):
        self.answers = [[resp(200)]]
        r = self.post(max_mb=50, max_s=3)                       # 50 MB at 10 Mbit/s never fits 3 s
        self.assertEqual((r["status"], r["stopped"]), (None, "max_s"))
        self.assertLess(r["sent"], 50 * MB)
        self.assertAlmostEqual(r["mbps"], 10.0, delta=0.3)

    def test_no_redirect_and_a_bad_status(self):
        self.answers = [[resp(302, headers=[("Location", "https://other.example.com/")])]]
        r = self.post(max_mb=0.1, max_s=8)
        self.assertEqual(r["status"], 302)
        self.assertEqual(len(self.opened), 1)                   # never followed

    def test_the_guard_and_the_stop(self):
        with self.assertRaises(fetch.FetchError) as cm:
            self.post("https://speed.cloudflare.com:25/__up")
        self.assertEqual(cm.exception.code, "port")
        self.assertEqual(self.opened, [])

        def stop(phase, n, t):
            raise fetch.FetchError("stopped")
        self.answers = [[resp(200)]]
        with self.assertRaises(fetch.FetchError) as cm:
            self.post(max_mb=5, max_s=8, progress=stop)
        self.assertEqual(cm.exception.code, "stopped")
        self.assertGreater(cm.exception.tx, 0)                  # what went counts for the budget
        self.assertTrue(self.socks[-1].reset)

    def test_a_stalled_upload_ends(self):
        self.stall_at = 3 * fetch.UP_CHUNK
        self.answers = [[resp(200)]]
        r = self.post(max_mb=5, max_s=20)                       # 10 s without a write: «stall», not the time
        self.assertEqual((r["status"], r["stopped"]), (None, "stall"))
        self.assertEqual(r["sent"], 3 * fetch.UP_CHUNK)

    def test_the_download_tells_its_progress(self):
        chunk = b"y" * 125000
        self.answers = [[resp(200, headers=[("Content-Length", "100000000")])] + [chunk] * 40]
        self.dt = 0.1
        seen = []
        with mock.patch.object(fetch, "open_tls", Base.fake_open.__get__(self)), \
                mock.patch.object(fetch, "resolve", self.fake_resolve):
            r = fetch.safe_get("https://speed.cloudflare.com/__down", fetch.Via("awg", mark=257),
                               fetch.limits(max_mb=50, max_s=3), fetch.Guard(), progress=lambda *a: seen.append(a))
        self.assertEqual(r["stopped"], "max_s")
        self.assertGreaterEqual(len(seen), 4)
        self.assertEqual(set(p for p, _, _ in seen), {"down"})


class RunUpTest(RootCase):
    def test_own_link_no_network_and_the_codes(self):
        with mock.patch.object(fetch, "safe_post", side_effect=AssertionError("network")):
            self.assertEqual(speed.run_up(None, "https://my.example.com/f", 10, 8)["up_why"], "own_url")
        ok = {"status": 200, "sent": 10 * MB, "tx": 10 * MB + 200, "rx": 900, "mbps": 41.5}
        with mock.patch.object(fetch, "safe_post", return_value=ok) as sp:
            r = speed.run_up("via", "default", 10, 8, deadline=7.0)
        self.assertEqual(sp.call_args[0][0], speed.UP_URL)
        self.assertEqual(sp.call_args[0][2]["max_bytes"], 10 * MB)
        self.assertEqual((r["up_mbps"], r["up_bytes"], r["up_tx"], r["up_rx"], r["up_why"]),
                         (41.5, 10 * MB, 10 * MB + 200, 900, None))
        with mock.patch.object(fetch, "safe_post", return_value=dict(ok, status=413)):
            r = speed.run_up("via", "default", 10, 8)
        self.assertEqual((r["up_mbps"], r["up_why"], r["up_code"]), (None, "status", 413))
        e = fetch.FetchError("timeout")
        e.rx, e.tx = 50, 4000
        with mock.patch.object(fetch, "safe_post", side_effect=e):
            r = speed.run_up("via", "default", 10, 8)
        self.assertEqual((r["up_why"], r["up_tx"], r["up_rx"]), ("timeout", 4000, 50))
        with mock.patch.object(fetch, "safe_post", side_effect=RuntimeError("bug")):
            self.assertEqual(speed.run_up("via", "default", 10, 8)["up_why"], "error")


class BudgetTest(RunCase):
    """Тот же замок и бюджет: ↓ и ↑ — каждая фаза резервирует свой объём и правится по байтам через выход."""

    def setUp(self):
        super().setUp()
        self.checks("main", speed={"enabled": True}, geo={"enabled": False})
        self.checks("g-111111", geo={"enabled": False})

    def test_both_phases_are_counted(self):
        self.up_tx = 9 * MB
        self.tick()
        r = [x for x in self.results() if x["kind"] == "speed"][-1]
        self.assertEqual((r["mbps"], r["up_mbps"], r["up_why"]), (50.0, 20.0, None))
        self.assertEqual([c[0] for c in self.calls if c[0] in ("speed", "up")], ["speed", "up"])
        self.assertEqual(run.read_state()["exits"][A]["budget"]["day_b"], 10 * MB + 9 * MB)
        self.assertEqual(run.read_state()["exits"][A]["budget"]["month_b"], 10 * MB + 9 * MB)

    def test_the_upload_over_the_day_waits_force_passes_it_the_month_never(self):
        # the planned test: ↓ 10 MB + ↑ ¼ of it (2,5 MB) — 12,5 MB past a day of 12 (REV С1: ↑ ≤ ¼ of ↓)
        self.st["gateway"]["exit_policy"]["probes"]["speed"].update(budget_day_mb=12, budget_month_gb=1)
        self.up_tx = 10 * MB
        self.tick()
        r = [x for x in self.results() if x["kind"] == "speed"][-1]
        self.assertEqual((r["ok"], r["up_mbps"], r["up_why"]), (True, None, "budget_day"))
        self.assertEqual(self.what("up"), [])                   # no upload started past the budget
        self.assertEqual(run.read_state()["exits"][A]["budget"]["day_b"], 10 * MB)
        self.st["gateway"]["exit_policy"]["probes"]["speed"].update(budget_day_mb=1, budget_month_gb=0.045)
        self.calls = []
        got = run.manual_speed(None, A, force=True)
        self.assertEqual((got["ok"], got["up_why"], got["manual"]), (True, None, True))
        self.assertEqual(len(self.what("up")), 1)
        self.calls = []
        got = run.manual_speed(None, A, force=True)             # 40 MB of 45: the download fits, the upload not
        self.assertEqual((got["ok"], got["up_why"]), (True, "budget_month"))
        self.assertEqual(self.what("up"), [])

    def test_no_upload_after_a_failed_download_or_with_the_own_link(self):
        fake = self.fake_speed
        with mock.patch.object(speed, "run", lambda *a, **k: dict(fake(*a, **k), ok=False, why="status", mbps=None)):
            self.tick()
        r = [x for x in self.results() if x["kind"] == "speed"][-1]
        self.assertEqual((r["ok"], r["up_why"]), (False, "down_failed"))
        self.assertEqual(self.what("up"), [])
        self.checks("main", speed={"url": "https://my.example.com/file"})
        got = run.manual_speed(None, A)
        self.assertEqual(got["up_why"], "own_url")
        self.assertEqual(self.what("up"), [])

    def test_no_upload_past_the_time_of_the_run(self):
        real = run._speed_worst
        with mock.patch.object(run, "_speed_worst", lambda mb, s: real(mb, s)), \
                mock.patch.object(run.Run, "fits", lambda self_, w: not self.what("speed")):
            self.tick()
        r = [x for x in self.results() if x["kind"] == "speed"][-1]
        self.assertEqual((r["ok"], r["up_why"]), (True, "time"))
        self.assertEqual(self.what("up"), [])


class SchemaUpTest(RootCase):
    """metrics.db SCHEMA 5: ``speed_up``; путь вверх с базы 4 (df3f7815) целиком и обратно — код 4 её не трогает."""

    def rows(self, w, t):
        return sorted(w.conn.execute("SELECT * FROM %s" % t).fetchall())

    def test_up_from_4_and_back(self):
        old = oldcode.load("metrics", "df3f7815")
        if old is None:
            self.skipTest("нет git или коммита df3f7815")
        self.assertEqual(old.SCHEMA, 4)
        w = old.open_writer()
        try:
            w.add_speed("e-a", 1000, mbps=90.0, nbytes=10 * MB, host="speed.cloudflare.com/__down")
            w.add_traffic("e-a", "2026-11-03", 10, 20, 5)
            before = (self.rows(w, "speed"), self.rows(w, "traffic"))
            self.assertNotIn("speed_up", [r[0] for r in w.conn.execute("SELECT name FROM sqlite_master")])
        finally:
            w.close()
        w = metrics.open_writer()
        try:
            self.assertEqual(w.meta("schema"), "5")
            self.assertEqual((self.rows(w, "speed"), self.rows(w, "traffic")), before)
            self.assertTrue(w.add_speed_up("e-a", 1000, mbps=33.3, nbytes=10 * MB, ok=True))
            self.assertTrue(w.maintain(NOW))
            up = self.rows(w, "speed_up")
        finally:
            w.close()
        w = old.open_writer()                                   # back to the code of 4
        try:
            self.assertEqual(w.meta("schema"), "5")             # the number only grows
            self.assertTrue(w.add_speed("e-a", 2000, mbps=80.0))
            self.assertTrue(w.maintain(NOW))
            self.assertEqual(self.rows(w, "speed_up"), up)      # never touched
        finally:
            w.close()

    def test_the_age(self):
        w = metrics.open_writer()
        try:
            w.add_speed_up("e-a", NOW - 91 * 86400, mbps=1.0)
            w.add_speed_up("e-a", NOW - 89 * 86400, mbps=2.0)
            self.assertTrue(w.maintain(NOW))
            self.assertEqual([r[2] for r in self.rows(w, "speed_up")], [2.0])
        finally:
            w.close()


class CollectAndShowTest(RootCase):
    """Сборщик кладёт ↑ в speed_up и в трафик проб; строка выхода — ``speed.up``."""

    def test_probe_row_and_last_metrics(self):
        w = metrics.open_writer()
        try:
            collect._probe_row(w, {"exit": "e-a", "kind": "speed", "ts": 1000, "mbps": 90.0, "bytes": 10 * MB,
                                   "ok": True, "up_mbps": 33.3, "up_bytes": 8 * MB, "up_why": None})
            collect._probe_row(w, {"exit": "e-b", "kind": "speed", "ts": 1000, "mbps": 70.0, "bytes": 5 * MB,
                                   "ok": True, "up_mbps": None, "up_bytes": 0, "up_why": "budget_day"})
            collect._probe_row(w, {"exit": "e-c", "kind": "speed", "ts": 1000, "mbps": 60.0, "bytes": 1 * MB,
                                   "ok": True})                                  # a result of 3.3.7.15: no ↑
            self.assertEqual(w.conn.execute("SELECT exit, mbps, bytes, ok, why FROM speed_up ORDER BY exit").fetchall(),
                             [("e-a", 33.3, 8 * MB, 1, None), ("e-b", None, 0, 0, "budget_day")])
            self.assertEqual(dict(w.conn.execute("SELECT exit, probe FROM traffic").fetchall()),
                             {"e-a": 18 * MB, "e-b": 5 * MB, "e-c": 1 * MB})
        finally:
            w.close()
        _, sp = pops._last_metrics(["e-a", "e-b", "e-c"], 1100)
        self.assertEqual(sp, {"e-a": {"mbps": 90.0, "ts": 1000, "up": 33.3}, "e-b": {"mbps": 70.0, "ts": 1000, "up": None},
                              "e-c": {"mbps": 60.0, "ts": 1000, "up": None}})

    def test_a_base_without_the_table_still_shows_the_download(self):
        os.makedirs(os.path.dirname(paths.metrics_db()), exist_ok=True)
        c = sqlite3.connect(paths.metrics_db())
        c.execute("CREATE TABLE speed (exit TEXT, ts INTEGER, mbps REAL, ttfb_ms REAL, tls_ms REAL, bytes INTEGER, "
                  "host TEXT, ok INTEGER, why TEXT, PRIMARY KEY (exit, ts)) WITHOUT ROWID")
        c.execute("CREATE TABLE m1 (exit TEXT, ts INTEGER, rtt_med REAL, rtt_p90 REAL, loss REAL, jitter REAL, ok INTEGER, "
                  "n INTEGER, rx INTEGER, tx INTEGER, devices INTEGER, state TEXT, PRIMARY KEY (exit, ts)) WITHOUT ROWID")
        c.execute("INSERT INTO speed VALUES ('e-a', 1000, 90.0, 1, 1, 10, 'h', 1, NULL)")
        c.commit()
        c.close()
        _, sp = pops._last_metrics(["e-a"], 1100)
        self.assertEqual(sp, {"e-a": {"mbps": 90.0, "ts": 1000, "up": None}})


if __name__ == "__main__":
    import unittest
    unittest.main()
