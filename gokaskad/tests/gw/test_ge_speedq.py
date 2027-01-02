"""«Измерить скорость всех» (владелец 03.11, GOAL-2026-11-02 «экран «Группы»»; бриф
BRIEF-code-groups-exits-api-2026-11-03 п. 2): очередь выходов строго по одному — тот же замок ``speedtest.lock``,
промежуток и бюджет; сверх дневного — отказ с причиной (``force`` — «Измерить всё равно»), без молчаливого пропуска;
«Остановить»; состояние на сервере переживает уход со страницы. Без сети: тест — подделка ``speed.run``/``run_up``."""

import contextlib
import json
import os
from unittest import mock

from kaskad import util
from kaskad.errors import KaskadError
from kaskad.gw import policy_ops as pops
from kaskad.gw.probe import fetch, queue, run, speed
from kaskad.i18n import trn
from tests.gw.test_probe_run import A, B, H, NOW, RunCase

MB = 1000 * 1000
C = "e-cccccccccc"


class Res(object):
    def __init__(self, ok=True, out="", err=""):
        self.ok, self.out, self.err, self.code = ok, out, err, 0 if ok else 1


class Runner(object):
    """systemd-run and systemctl of the fake node: what was asked; ``active`` — the worker unit runs."""

    def __init__(self):
        self.calls = []
        self.active = False
        self.start_ok = True

    def run(self, argv, timeout=None, **kw):
        self.calls.append(list(argv))
        if argv[:2] == ["systemctl", "is-active"]:
            return Res(self.active, "active\n" if self.active else "inactive\n")
        if argv[0] == "systemd-run":
            return Res(self.start_ok, "", "" if self.start_ok else "Failed to start transient service unit")
        return Res(True)


class QueueCase(RunCase):
    def fake_speed(self, via, url, max_mb, max_s, guard=None, deadline=None, progress=None):
        return RunCase.fake_speed(self, via, url, max_mb, max_s, guard, deadline)    # the queue gives ``progress``

    def setUp(self):
        super().setUp()
        self.snap["exits"] = {A: {"state": "ok", "reasons": []}, B: {"state": "ok", "reasons": []}}
        self.st["gateway"]["exit_policy"]["groups"] = [
            dict(run_group("main", [A, B]))]
        self.r = Runner()
        self.slept = []

        def sleep(s):
            self.slept.append(s)
            self.now += s
            self.mono += s
        self.qp = [mock.patch.object(queue, "_now", lambda: self.now),
                   mock.patch.object(queue, "_mono", lambda: self.mono),
                   mock.patch.object(queue, "_sleep", sleep),
                   mock.patch.object(pops, "pool_rows", lambda: [dict(e) for e in self.pool])]
        for p in self.qp:
            p.start()
        queue._TERM[0] = False

    def tearDown(self):
        for p in self.qp:
            p.stop()
        queue._TERM[0] = False
        super().tearDown()

    def doc(self):
        with open(queue.path()) as f:
            return json.load(f)

    def started(self, force=False, tier=None):
        q = queue.start(self.r, "main", tier, force, st=self.st, now=self.now)
        return q["id"]


def run_group(gid, exits_):
    from tests.gw.test_probe_run import group
    g = group(gid, exits_)
    g["tiers"] = [{"id": "t1", "exits": [exits_[0]]}, {"id": "t2", "exits": list(exits_[1:])}]
    return g


class PlanTest(QueueCase):
    def test_what_and_how_much(self):
        p = queue.plan(self.st, "main", now=self.now)
        self.assertEqual([(i["id"], i["state"]) for i in p["items"]], [(A, "queued"), (B, "queued")])
        self.assertEqual((p["n"], p["need_b"], p["day_b"], p["left_b"], p["over"]), (2, 40 * MB, 400 * MB, 400 * MB, []))
        p = queue.plan(self.st, "main", tier="t2", now=self.now)
        self.assertEqual([i["id"] for i in p["items"]], [B])
        self.checks("main", speed={"url": "https://my.example.com/f"})
        self.assertEqual(queue.plan(self.st, "main", now=self.now)["need_b"], 20 * MB)   # no upload: own link

    def test_skipped_with_their_reason(self):
        self.pool.append({"id": C, "index": 3, "kind": "awg", "mark": 259, "role": "abroad"})
        self.st["gateway"]["exit_policy"]["groups"][0]["tiers"][1]["exits"] = [B, C, "e-dddddddddd"]
        self.pref(B, speed_skip=True)
        self.snap["exits"][C] = {"state": "off", "reasons": ["dead"]}
        p = queue.plan(self.st, "main", now=self.now)
        self.assertEqual([(i["id"], i["state"], i["why"]) for i in p["items"]],
                         [(A, "queued", None), (B, "skipped", "speed_skip"), (C, "skipped", "off"),
                          ("e-dddddddddd", "skipped", "no_exit")])
        self.pref(B, speed_skip=False, enabled=False)
        self.snap["exits"][C] = {"state": "unknown", "reasons": ["unknown"]}
        whys = dict((i["id"], i["why"]) for i in queue.plan(self.st, "main", now=self.now)["items"])
        self.assertEqual((whys[B], whys[C]), ("disabled", "unknown"))

    def test_the_month_skips_the_day_needs_force(self):
        self.st["gateway"]["exit_policy"]["probes"]["speed"].update(budget_day_mb=15, budget_month_gb=1)
        p = queue.plan(self.st, "main", now=self.now)
        self.assertEqual([o["id"] for o in p["over"]], [A, B])
        self.assertEqual((p["left_b"], p["day_b"]), (30 * MB, 30 * MB))
        self.st["gateway"]["exit_policy"]["probes"]["speed"].update(budget_day_mb=100, budget_month_gb=0.005)
        p = queue.plan(self.st, "main", now=self.now)
        self.assertEqual([(i["state"], i["why"]) for i in p["items"]], [("skipped", "budget_month")] * 2)

    def test_gone(self):
        for gid, tier in (("g-999999", None), ("main", "t9")):
            with self.assertRaises(pops.Refused) as cm:
                queue.plan(self.st, gid, tier, now=self.now)
            self.assertEqual((cm.exception.key, cm.exception.status), ("gone", 404))


class StartTest(QueueCase):
    def test_start_writes_the_queue_and_the_worker_unit(self):
        q = queue.start(self.r, "main", None, False, st=self.st, now=self.now)
        self.assertEqual((q["state"], q["group"], q["counts"]["total"], q["counts"]["left"]), ("queued", "main", 2, 2))
        self.assertTrue(queue.QID.match(q["id"]))
        argv = [c for c in self.r.calls if c[0] == "systemd-run"][0]
        self.assertEqual(argv[:6], ["systemd-run", "--unit=kaskad-gw-speedq", "--description=Kaskad 3: speed of all exits",
                                    "--collect", "--no-block", "--quiet"])
        for p in ("--property=Nice=10", "--property=MemoryHigh=192M", "--property=MemoryMax=256M",
                  "--property=TimeoutStopSec=20", "--property=IOSchedulingClass=idle"):
            self.assertIn(p, argv)
        self.assertEqual(argv[-6:-4], ["/usr/bin/python3", "-I"])
        self.assertEqual(argv[-2:], ["--queue", q["id"]])
        self.assertEqual(oct(os.stat(queue.path()).st_mode & 0o777), "0o600")

    def test_refusals(self):
        self.st["gateway"]["exit_policy"]["probes"]["speed"].update(budget_day_mb=15)
        with self.assertRaises(pops.Refused) as cm:
            self.started()
        self.assertEqual((cm.exception.key, cm.exception.status), ("over_budget", 409))
        self.assertEqual((cm.exception.data["n"], cm.exception.data["need_b"], len(cm.exception.data["over"])),
                         (2, 40 * MB, 2))
        self.assertIn(trn("gw_cli.n.exits", 2), str(cm.exception))   # «2 выхода», not «2 выходов»
        self.assertFalse(os.path.exists(queue.path()))         # nothing written, nothing started
        self.assertEqual(self.r.calls, [])
        qid = self.started(force=True)                          # «Измерить всё равно»
        self.r.active = True
        with self.assertRaises(pops.Refused) as cm:
            self.started(force=True)
        self.assertEqual(cm.exception.key, "busy")
        self.assertEqual(cm.exception.data["queue"]["id"], qid)
        self.r.active = False                                   # its worker is gone: a new start takes the place
        self.assertNotEqual(self.started(force=True), qid)
        self.pref(A, enabled=False)
        self.pref(B, enabled=False)
        os.remove(queue.path())
        with self.assertRaises(pops.Refused) as cm:
            self.started(force=True)
        self.assertEqual(cm.exception.key, "nothing")
        self.st["gateway"]["enabled"] = False
        with self.assertRaises(pops.Refused) as cm:
            self.started(force=True)
        self.assertEqual(cm.exception.key, "gw_off")

    def test_systemd_run_failed(self):
        self.r.start_ok = False
        with self.assertRaises(KaskadError):
            self.started()
        self.assertEqual((self.doc()["state"], self.doc()["why"]), ("failed", "start"))

    def test_the_id_and_the_lib_are_ours(self):
        with self.assertRaises(KaskadError):
            queue.command("abc; rm -rf /", 1, 10, 8)
        argv = queue.command("0123456789", 3, 10, 8, lib="/opt/kaskad/lib")
        self.assertIn("sys.path.insert(0, '/opt/kaskad/lib')", argv[-3])
        rt = [a for a in argv if a.startswith("--property=RuntimeMaxSec=")][0]
        self.assertGreater(int(rt.split("=")[-1]), 3 * (run.SPACING_S + 2 * speed.worst_s(10, 8)))


class WorkerTest(QueueCase):
    def test_one_by_one_with_the_gap_both_ways(self):
        self.up_tx = 9 * MB
        run.commit((), lambda st: st.update(last_speed=self.now - 20))     # a planned test 20 s ago
        qid = self.started()
        doc = queue.worker(self.r, qid)
        self.assertEqual(doc["state"], "done")
        self.assertEqual([c[:2] for c in self.calls if c[0] in ("speed", "up")],
                         [("speed", A), ("up", A), ("speed", B), ("up", B)])
        self.assertEqual([(i["state"], i["down"], i["up"]) for i in doc["items"]], [("done", 50.0, 20.0)] * 2)
        self.assertGreaterEqual(sum(self.slept), 40 + run.SPACING_S - 1)  # the gap before A (40 s) and before B (60 s)
        rows = [r for r in self.results() if r["kind"] == "speed"]
        self.assertEqual([(r["exit"], r["queue"], r["manual"]) for r in rows], [(A, qid, True), (B, qid, True)])
        self.assertEqual(rows[1]["ts"] - rows[0]["ts"], run.SPACING_S)
        st = run.read_state()
        self.assertEqual(st["last_speed"], rows[1]["ts"])
        self.assertEqual(st["exits"][A]["budget"]["day_b"], 19 * MB)        # ↓ 10 + ↑ 9 — the same budget
        self.assertEqual(queue.view(self.now)["queue"]["counts"], {"total": 2, "done": 2, "failed": 0, "stopped": 0,
                                                                   "left": 0, "skipped": 0})

    def test_a_clock_gone_back_is_no_endless_gap(self):
        run.commit((), lambda st: st.update(last_speed=self.now + 3 * H))   # the clock went back 3 h
        qid = self.started()
        n = [0]
        real = queue._sleep

        def sleep(s):
            n[0] += 1
            if n[0] > 500:
                raise AssertionError("the queue waits for ever")
            real(s)
        with mock.patch.object(queue, "_sleep", sleep):
            doc = queue.worker(self.r, qid)
        self.assertEqual([i["state"] for i in doc["items"]], ["done", "done"])
        self.assertLess(sum(self.slept), run.SPACING_S + 5)     # A at once, B after the gap of A

    def test_the_lock_held_elsewhere_waits_then_busy(self):
        real = run.flocked
        busy = {"n": 3}

        @contextlib.contextmanager
        def flocked(path, block=True):
            if path == run.speed_lock_path() and busy["n"] > 0:
                busy["n"] -= 1
                yield False
                return
            with real(path, block) as held:
                yield held
        qid = self.started()
        with mock.patch.object(run, "flocked", flocked), mock.patch.object(queue.run, "flocked", flocked):
            doc = queue.worker(self.r, qid)
        self.assertEqual([i["state"] for i in doc["items"]], ["done", "done"])
        self.assertEqual(len(self.what("speed")), 2)
        busy["n"] = 10 ** 6                                    # held for ever: LOCK_WAIT_S, then «busy» — not silent
        os.remove(queue.path())
        qid = self.started()
        with mock.patch.object(run, "flocked", flocked), mock.patch.object(queue, "LOCK_WAIT_S", 5):
            doc = queue.worker(self.r, qid)
        self.assertEqual([(i["state"], i["why"]) for i in doc["items"]], [("failed", "busy")] * 2)

    def test_stop_during_a_test_and_the_rest(self):
        fake = self.fake_speed
        qid = self.started()

        def sp(via, url, mb, s, guard=None, deadline=None, progress=None):
            progress("down", 1 * MB, 0.6)
            self.r.active = True                                # the worker runs: the stop is only marked
            queue.stop(self.r, now=self.now)                    # «Остановить» from the panel
            self.mono += 1.0                                    # the next write (WRITE_S) reads it
            try:
                progress("down", 2 * MB, 1.2)
            except fetch.FetchError as e:
                return speed.failed({"mbps": None, "ttfb_ms": None, "tls_ms": None, "bytes": 2 * MB, "rx": 2 * MB,
                                     "host": "speed.cloudflare.com/__down", "ok": False}, e)
            return fake(via, url, mb, s, guard, deadline)
        with mock.patch.object(speed, "run", sp):
            doc = queue.worker(self.r, qid)
        self.assertEqual((doc["state"], doc["why"]), ("stopped", "stopped"))
        self.assertEqual([i["state"] for i in doc["items"]], ["stopped", "stopped"])
        self.assertEqual(self.what("up"), [])                   # no upload after a stopped download
        self.assertEqual(run.read_state()["exits"][A]["budget"]["day_b"], 2 * MB)   # what went counts

    def test_live_numbers_of_the_test(self):
        fake = self.fake_speed
        seen = []
        qid = self.started()

        def sp(via, url, mb, s, guard=None, deadline=None, progress=None):
            for i in range(1, 4):
                self.mono += 1.0
                progress("down", i * 5 * MB, i * 1.0)
                seen.append(dict(self.doc()["items"][0]))
            return fake(via, url, mb, s, guard, deadline)
        with mock.patch.object(speed, "run", sp):
            queue.worker(self.r, qid)
        self.assertEqual([(x["state"], x["phase"], x["bytes"], x["mbps"]) for x in seen[:3]],
                         [("run", "down", 5 * MB, 40.0), ("run", "down", 10 * MB, 40.0), ("run", "down", 15 * MB, 40.0)])

    def test_stop_without_a_worker_and_lost(self):
        qid = self.started()
        q = queue.stop(self.r, now=self.now)                    # the unit is not active: ended here
        self.assertEqual((q["state"], [i["state"] for i in q["items"]]), ("stopped", ["stopped", "stopped"]))
        self.assertIsNone(queue.worker(self.r, qid))            # a late worker does nothing
        os.remove(queue.path())
        self.started()
        self.assertEqual(queue.view(self.now + queue.HB_LOST_S + 1)["queue"]["state"], "lost")
        self.assertEqual(queue.view(self.now + 5)["queue"]["state"], "queued")
        os.remove(queue.path())
        self.assertIsNone(queue.stop(self.r, now=self.now))   # nothing to stop

    def test_term_ends_it_as_a_stop(self):
        qid = self.started()
        fake = self.fake_speed

        def sp(via, url, mb, s, guard=None, deadline=None, progress=None):
            queue._on_term(15, None)
            try:
                progress("down", MB, 0.6)
            except fetch.FetchError as e:
                return speed.failed({"mbps": None, "ttfb_ms": None, "tls_ms": None, "bytes": MB, "rx": MB,
                                     "host": "h", "ok": False}, e)
            return fake(via, url, mb, s, guard, deadline)
        with mock.patch.object(speed, "run", sp):
            doc = queue.worker(self.r, qid)
        self.assertEqual((doc["state"], doc["why"]), ("stopped", "term"))

    def test_a_failure_has_its_reason_and_the_budget_of_the_day_is_kept(self):
        fake = self.fake_speed
        qid = self.started()
        self.st["gateway"]["exit_policy"]["probes"]["speed"].update(budget_day_mb=15)   # changed after the start
        with mock.patch.object(speed, "run", lambda *a, **k: dict(fake(*a[:4]), ok=False, mbps=None, why="connect",
                                                                  why_args={"what": "ECONNREFUSED"})):
            doc = queue.worker(self.r, qid)
        self.assertEqual([(i["state"], i["why"], i.get("why_args")) for i in doc["items"]],
                         [("failed", "connect", {"what": "ECONNREFUSED"})] * 2)
        os.remove(queue.path())
        self.st["gateway"]["exit_policy"]["probes"]["speed"].update(budget_day_mb=1000)
        qid = self.started()
        self.st["gateway"]["exit_policy"]["probes"]["speed"].update(budget_day_mb=15)   # 10 MB went already
        doc = queue.worker(self.r, qid)
        self.assertEqual([(i["state"], i["why"]) for i in doc["items"]], [("failed", "budget_day")] * 2)
        self.assertEqual(len(self.what("speed")), 2)            # only the failed run before: nothing new went
        os.remove(queue.path())
        self.st["gateway"]["exit_policy"]["probes"]["speed"].update(budget_day_mb=1000)
        qid = self.started()
        self.st["gateway"]["exit_policy"]["probes"]["speed"].update(budget_day_mb=25)   # ↓ fits, ↑ does not
        doc = queue.worker(self.r, qid)
        self.assertEqual([(i["state"], i["why"]) for i in doc["items"]][0], ("done", None))
        self.assertEqual(doc["items"][0]["up_why"], "budget_day")   # the upload past the day: said, not silent


class GoneTest(QueueCase):
    def test_gw_disable_stops_the_worker(self):
        from kaskad.gw.probe import unit
        r = Runner()
        unit.remove(r)
        self.assertIn(["systemctl", "stop", "--no-block", "kaskad-gw-speedq.service"], r.calls)

    def test_main_runs_the_worker(self):
        with mock.patch.object(queue, "worker") as w, mock.patch.object(run.sysrun, "default_runner", lambda: self.r):
            self.assertEqual(run.main(["--queue", "0123456789"]), 0)
        w.assert_called_once_with(self.r, "0123456789")
        self.assertIsNone(queue.worker(self.r, "../../etc"))


class SecretFreeTest(QueueCase):
    def test_the_document_holds_no_key(self):
        self.pool[0]["line"] = "awg://SECRET-KEY-MATERIAL"
        self.started()
        text = util.read_text(queue.path())
        self.assertNotIn("SECRET", text)
        self.assertEqual(sorted(self.doc()), sorted(["v", "id", "state", "group", "tier", "force", "by", "created",
                                                     "started", "ended", "hb", "stop", "why", "seq", "need_b", "items"]))
