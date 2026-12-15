"""Правки по проверке серверной части «Групп» / «Всех выходов» (stand/logs/REV-groups-exits-api.md и «Решение
координатора» 03.11; бриф BRIEF-fix-groups-exits-2026-11-03). Каждый класс — одна находка; без правки его тесты падают
(сверка откатом — отчёт R-groups-exits-fix.md). Без сети: тест скорости — подделки ``speed.run``/``run_up``."""

import json
import os
import stat
import time
import unittest
from unittest import mock

from kaskad import errors, paths, snapshot
from kaskad.gw import collect, exits, policy_ops as pops
from kaskad.gw.probe import fetch, queue, run, speed
from kaskad.i18n import tr, trn
from tests import test_mcp as TM
from tests.gw.test_ge_speedq import MB, QueueCase
from tests.gw.test_probe_run import A, B, RunCase, group
from tests.gw.test_health import E1, E2, Sim
from tests.gw.test_s1_t10 import T10Case
from tests.helpers import RootCase
from tests.panel.test_panel_policy import PolicyCase
from tests.test_gw_ops import CliGwCase
from tests.test_mcp import call


# ── С1: плановый тест отдаёт ≤ ¼ приёма, ручной и очередь — полностью; прогноз — приём + отдача ──

class PlanUpTest(RunCase):
    def setUp(self):
        super().setUp()
        self.checks("main", speed={"enabled": True}, geo={"enabled": False})
        self.checks("g-111111", geo={"enabled": False})

    def up_mb(self):
        return [c[2][1] for c in self.what("up")]

    def test_planned_a_quarter_manual_the_whole(self):
        self.up_tx = int(2.5 * MB)
        self.tick()
        self.assertEqual(self.up_mb(), [2.5])                   # ↓ 10 МБ, ↑ — его четверть
        self.assertEqual(run.read_state()["exits"][A]["budget"]["day_b"], int(12.5 * MB))
        self.calls = []
        run.manual_speed(None, A)
        self.assertEqual(self.up_mb(), [10])                    # «Проверить скорость сейчас» — полностью

    def test_the_reservation_of_the_planned_upload_is_its_quarter(self):
        # день 13 МБ: ↓ 10 + ↑ 2,5 влезает; до правки ↑ резервировала 10 МБ — «budget_day»
        self.st["gateway"]["exit_policy"]["probes"]["speed"].update(budget_day_mb=13, budget_month_gb=1)
        self.tick()
        r = [x for x in self.results() if x["kind"] == "speed"][-1]
        self.assertEqual((r["ok"], r["up_why"], self.up_mb()), (True, None, [2.5]))


class QueueUpTest(QueueCase):
    def test_the_queue_uploads_the_whole(self):
        queue.worker(self.r, self.started())
        self.assertEqual([c[2][1] for c in self.what("up")], [10, 10])


class ForecastTest(RunCase):
    POOL = [{"id": A, "kind": "awg"}, {"id": B, "kind": "xray"}]

    def doc(self, url="default", cap=None):
        g = group("main", [A, B], speed={"enabled": True, "every_h": 3, "url": url})
        sp = {"max_mb": 10}
        if cap is not None:
            sp["budget_month_gb"] = cap
        return {"probes": {"speed": sp}, "groups": [g]}

    def test_download_and_the_planned_upload(self):
        # 2 выхода × 240 тестов в месяц × (10 МБ ↓ + 2,5 МБ ↑) = 6 ГБ (до правки — 4,8: только ↓)
        self.assertEqual(pops.forecast(self.doc(), self.POOL)["speed_gb_month"], 6.0)

    def test_own_link_has_no_upload(self):
        self.assertEqual(pops.forecast(self.doc("https://my.example.com/f"), self.POOL)["speed_gb_month"], 4.8)

    def test_the_month_budget_still_caps(self):
        self.assertEqual(pops.forecast(self.doc(cap=5), self.POOL)["speed_gb_month"], 5.0)
        self.assertEqual(speed.PLAN_UP, 0.25)


# ── З2: причина «↑ не удалось» — с её подробностью ({what}) в элементе очереди ──

class UpWhyArgsTest(QueueCase):
    def test_the_item_keeps_the_details_of_the_upload_reason(self):
        def up(via, url, mb, s, guard=None, deadline=None, progress=None):
            return speed.up_failed(speed.up_none(None), fetch.FetchError("read", what="ConnectionResetError"))
        with mock.patch.object(speed, "run_up", up):
            doc = queue.worker(self.r, self.started())
        it = doc["items"][0]
        self.assertEqual((it["state"], it["up_why"], it["up_why_args"]), ("done", "read", {"what": "ConnectionResetError"}))
        self.assertEqual(self.doc()["items"][0]["up_why_args"], {"what": "ConnectionResetError"})


# ── З3 и п. 8: отказ «за бюджет» в CLI говорит «с --force», MCP — speedtest_all_force; MCP пишет by: mcp ──

class SpeedqCliFixTest(T10Case):
    def setUp(self):
        super().setUp()
        self.w.runner._handlers[:0] = [
            (["systemctl", "is-active", queue.UNIT], (3, "inactive\n", "")),
            (["systemctl", "stop", "--no-block", queue.UNIT], (0, "", ""))]
        self.gid = self.pol()["groups"][0]["id"]
        for p in (mock.patch.object(queue, "_skip_why", lambda e, *a: None),):
            p.start()
            self.addCleanup(p.stop)

    def test_over_budget_says_how_to_agree(self):
        with mock.patch.object(run, "budget_left", lambda rec, probes, now: (0, 10 ** 12)):
            rc, doc, _ = self.run_json("gw", "speedtest-all", self.gid)
            self.assertEqual((rc, doc["data"]["why"]), (errors.CONFLICT, "over_budget"))
            self.assertIn("--force", doc["error"])
            self.assertNotIn("«Измерить всё равно»", doc["error"])     # REV-groups-exits-all П1: в терминале кнопки нет
            self.assertEqual(doc["error"].count("--force"), 1, doc["error"])
            rc, out, err = self.run_cli("gw", "speedtest-all", self.gid)
            self.assertEqual(rc, errors.CONFLICT)
            self.assertIn("--force", out + err)
            self.assertNotIn("Измерить всё равно", out + err)
            rc, doc, err = self.run_json("gw", "speedtest-all", self.gid, "--force")
            self.assertEqual(rc, 0, err)                        # согласие — замер идёт

    def test_by_mcp_is_kept(self):
        rc, doc, err = self.run_json("gw", "speedtest-all", self.gid, "--by=mcp")
        self.assertEqual((rc, doc["queue"]["by"]), (0, "mcp"), err)
        with open(queue.path()) as f:
            self.assertEqual(json.load(f)["by"], "mcp")


class SpeedqMcpFixTest(TM.McpCase):
    def test_the_agent_gets_the_force_tool_and_mcp_is_said(self):
        text = tr("gw_cli.speedq.over_budget", "ru", exits=trn("gw_cli.n.exits", 2, "ru"))     # ответ CLI (П1)
        reply = json.dumps({"ok": False, "error": text, "code": errors.CONFLICT, "data": {"why": "over_budget"}})
        s = self.run_session([call(1, "speedtest_all", {"group": "main"})], FAKE_CTL_REPLY=reply,
                             FAKE_CTL_RC=errors.CONFLICT)
        e = s.result(1)["structuredContent"]["error"]
        self.assertIn("speedtest_all_force", e)
        self.assertNotIn("--force", e)
        self.assertNotIn("Измерить всё равно", e)
        s = self.run_session([call(1, "speedtest_all", {"group": "main"}),
                              call(2, "speedtest_all_force", {"group": "main", "confirm": "main"})])
        self.assertEqual([c["argv"] for c in s.calls[-2:]], [["gw", "speedtest-all", "main", "--by=mcp", "--json"],
                                                             ["gw", "speedtest-all", "main", "--force", "--by=mcp",
                                                              "--json"]])


# ── п. 5: воркер не пишет поверх чужой очереди и сам заканчивает ──

class ForeignQueueTest(QueueCase):
    def test_another_queue_on_the_disk_is_never_overwritten(self):
        mine = self.started()
        with open(queue.path()) as f:
            doc = json.load(f)
        q = queue._Queue(doc)
        other = dict(doc, id="ffffffffff", seq=99)
        with open(queue.path(), "w") as f:
            json.dump(other, f)
        q.write(force=True)
        self.assertEqual((self.doc()["id"], self.doc()["seq"]), ("ffffffffff", 99))
        self.assertTrue(q.stopped)
        self.assertNotEqual(mine, "ffffffffff")

    def test_the_worker_ends_when_its_place_is_taken(self):
        qid = self.started()
        fake = self.fake_speed
        tests = []

        def sp(via, url, mb, s, guard=None, deadline=None, progress=None):
            tests.append(url)
            other = dict(self.doc(), id="ffffffffff", state="queued", seq=99)
            with open(queue.path(), "w") as f:
                json.dump(other, f)                             # «start» счёл воркер ушедшим и занял место
            self.mono += 1.0
            try:
                progress("down", 1 * MB, 1.0)
            except fetch.FetchError as e:
                return speed.failed({"mbps": None, "ttfb_ms": None, "tls_ms": None, "bytes": MB, "rx": MB,
                                     "host": "speed.cloudflare.com/__down", "ok": False}, e)
            return fake(via, url, mb, s, guard, deadline)
        with mock.patch.object(speed, "run", sp):
            doc = queue.worker(self.r, qid)
        self.assertEqual(self.doc()["id"], "ffffffffff")       # чужой документ цел
        self.assertEqual(self.doc()["state"], "queued")
        self.assertEqual((len(tests), self.what("up")), (1, []))   # тест A оборван, ↑ и B — не мерились
        self.assertEqual(doc["state"], "stopped")

    def test_the_code_switched_under_the_worker(self):
        # п. 10: обновление или откат сменили lib/current — воркер заканчивает «остановлен системой»
        qid = self.started()
        where = ["/opt/kaskad/lib/aaa"]
        fake = self.fake_speed

        def sp(via, url, mb, s, guard=None, deadline=None, progress=None):
            where[0] = "/opt/kaskad/lib/bbb"
            return fake(via, url, mb, s, guard, deadline)
        with mock.patch.object(queue, "_code", lambda: where[0]), mock.patch.object(speed, "run", sp):
            doc = queue.worker(self.r, qid)
        self.assertEqual((doc["state"], doc["why"]), ("stopped", "term"))
        self.assertEqual([i["state"] for i in doc["items"]], ["done", "stopped"])


# ── п. 6: «Остановить» между ↓ и ↑ — отдача не начинается ──

class StopBeforeUploadTest(QueueCase):
    def test_no_upload_after_the_stop(self):
        qid = self.started()
        fake = self.fake_speed

        def sp(via, url, mb, s, guard=None, deadline=None, progress=None):
            progress("down", 10 * MB, 1.0)                      # последняя запись ↓ — флага ещё нет
            self.r.active = True
            queue.stop(self.r, now=self.now)                    # «Остановить» — сразу после неё, в пределах WRITE_S
            return fake(via, url, mb, s, guard, deadline)
        with mock.patch.object(speed, "run", sp):
            doc = queue.worker(self.r, qid)
        self.assertEqual(self.what("up"), [])                   # safe_post не звался
        self.assertEqual((doc["items"][0]["state"], doc["items"][0]["up_why"]), ("done", "stopped"))
        self.assertEqual(doc["items"][1]["state"], "stopped")


# ── п. 7: сверх ITEMS_MAX — пропуск с причиной, а не молча ──

class TooManyTest(QueueCase):
    def test_past_the_cap_is_skipped_with_its_reason(self):
        with mock.patch.object(queue, "ITEMS_MAX", 1):
            p = queue.plan(self.st, "main", now=self.now)
        self.assertEqual([(i["id"], i["state"], i["why"]) for i in p["items"]],
                         [(A, "queued", None), (B, "skipped", "too_many")])
        self.assertIn(str(queue.ITEMS_MAX), tr("gw_probe.why.too_many", "ru"))
        self.assertIn(str(queue.ITEMS_MAX), tr("gw_probe.why.too_many", "en"))


# ── п. 10: purge и откат гасят воркер ──

class PurgeTest(CliGwCase):
    def test_gw_purge_stops_the_worker(self):
        self.enabled_world()
        self.ok("gw", "purge", "--yes")
        self.assertIn(["systemctl", "stop", "--no-block", queue.UNIT], self.w.runner.commands(["systemctl"]))

    def test_install_sh_stops_it_on_a_new_code_and_in_the_fallback(self):
        import os
        import re
        with open(os.path.join(os.path.dirname(__file__), "..", "..", "install.sh"), encoding="utf-8") as f:
            sh = f.read()
        post = re.search(r"^k3_post_update\(\) \{\n(.*?)^\}", sh, re.S | re.M).group(1)
        changed = post[post.index('if [ -n "$changed" ]; then'):]
        changed = changed[:changed.index("\n    fi\n")]
        self.assertIn("systemctl stop --no-block kaskad-gw-speedq.service", changed)
        fb = re.search(r"^k3_gw_teardown_fallback\(\) \{\n(.*?)^\}", sh, re.S | re.M).group(1)
        self.assertRegex(fb, r"systemctl stop [^\n]*kaskad-gw-speedq\.service")


# ── п. 3 брифа: норма отклика в строке выхода — «обычно N мс» и у «Лучшего отклика» ──

# ── REV-groups-exits-all З2: отдача короче разгона (¼ планового) — признак short до строки выхода и очереди, «≈ ↑» ──

class UpShortRunTest(RootCase):
    POST = {"status": 200, "sent": 2 * MB, "tx": 2 * MB + 200, "rx": 900, "mbps": 41.5}

    def test_the_short_upload_is_told_by_run_up(self):
        with mock.patch.object(fetch, "safe_post", return_value=dict(self.POST, short=True)):
            self.assertTrue(speed.run_up("via", "default", 2, 8)["up_short"])
        with mock.patch.object(fetch, "safe_post", return_value=dict(self.POST, short=False)):
            self.assertNotIn("up_short", speed.run_up("via", "default", 2, 8))          # полный замер — без «≈»
        with mock.patch.object(fetch, "safe_post", return_value=dict(self.POST, short=True, status=413)):
            self.assertNotIn("up_short", speed.run_up("via", "default", 2, 8))          # нет числа — нет и «≈»


class UpShortTest(QueueCase):
    def test_the_row_of_the_exit_and_the_queue_item_say_it(self):
        from kaskad.gw import metrics
        w = metrics.open_writer()
        try:
            collect._probe_row(w, {"exit": "e-a", "kind": "speed", "ts": 1000, "mbps": 90.0, "bytes": 10 * MB,
                                   "ok": True, "up_mbps": 20.0, "up_bytes": 2 * MB, "up_why": None, "up_short": True})
            collect._probe_row(w, {"exit": "e-b", "kind": "speed", "ts": 1000, "mbps": 70.0, "bytes": 10 * MB,
                                   "ok": True, "up_mbps": 33.3, "up_bytes": 10 * MB, "up_why": None})
            self.assertEqual(w.conn.execute("SELECT exit, ok, why FROM speed_up ORDER BY exit").fetchall(),
                             [("e-a", 1, "short"), ("e-b", 1, None)])
        finally:
            w.close()
        _, sp = pops._last_metrics(["e-a", "e-b"], 1100)
        self.assertEqual(sp, {"e-a": {"mbps": 90.0, "ts": 1000, "up": 20.0, "up_short": True},
                              "e-b": {"mbps": 70.0, "ts": 1000, "up": 33.3}})

        def up(via, url, mb, s, guard=None, deadline=None, progress=None):
            return dict(speed.up_none(None), up_mbps=12.0, up_bytes=mb * MB, up_short=True)
        with mock.patch.object(speed, "run_up", up):
            doc = queue.worker(self.r, self.started())
        self.assertEqual([(i["state"], i.get("up_short")) for i in doc["items"]], [("done", True), ("done", True)])


class RttNormRowTest(T10Case):
    def test_the_norm_of_the_response_in_the_row(self):
        from kaskad import state
        from kaskad.gw import xcount
        # T10Case installs a real test config. The baseline belongs to that exact TCP endpoint.
        target = xcount.config_targets()[self.vid]
        self.assertTrue(target)
        snap = {"at": 1760000100, "pool": [], "exits": {
            self.vid: {"state": "ok", "reasons": [], "norm_rtt": [999], "tcp_target": target, "norm_tcp": [150, 140.4, 160, "x", None, -1, True]},
            self.aid: {"state": "ok", "reasons": [], "norm_rtt": []}}}
        rows = pops.exit_fields(state.load(), [{"id": self.vid}, {"id": self.aid}, {"id": "e-9999999999"}], snap=snap)
        self.assertEqual([r["rtt_norm"] for r in rows], [150, None, None])   # медиана часовых медиан; меньше часа — нет
        snap["exits"][self.vid]["tcp_target"] = "previous-target"
        self.assertIsNone(pops.exit_fields(state.load(), [{"id": self.vid}], snap=snap)[0]["rtt_norm"])


# ── п. 4 брифа: «Вернуть» у «Сняты сторожем» — и выход, снятый сторожем: «проверяется», сторож решает заново ──

class RestoreHealthTest(unittest.TestCase):
    def rule(self, then="remove"):
        return {"id": "r-x", "name": "", "enabled": True, "exits": "all", "then": then, "push": True,
                "when": {"match": "all", "conds": [{"metric": "loss", "op": ">", "value": 10, "unit": "pct"}],
                         "hold": {"samples": 2}},
                "back": {"match": "all", "conds": [{"metric": "loss", "op": "<", "value": 5, "unit": "pct"}],
                         "hold": {"samples": 2}, "manual": True}}

    def test_a_dead_exit_is_checked_anew(self):
        s = Sim("standard", exits=(E1, E2))
        for t in range(0, 60, 10):
            s.tick(t, {E1: True, E2: True})
        s.tick(60, {E2: True}, per={E1: {"silent": True}})
        self.assertEqual((s.state(), s.h[E1]["reasons"]), ("off", ["dead"]))
        s.tick(70, {E2: True}, per={E1: {"restore": True}})
        self.assertEqual((s.state(), s.h[E1]["reasons"], s.h[E1]["off_until"]), ("unknown", ["unknown"], None))
        t = 80
        while s.state() == "unknown" and t < 400:               # не отвечает — сторож снимает снова, по своему окну
            s.tick(t, {E1: False, E2: True})
            t += 10
        self.assertEqual((s.state(), s.h[E1]["reasons"]), ("off", ["dead"]))
        self.assertGreaterEqual(t - 80, 30)                     # не сразу: окно «упал» заново

    def test_a_dead_exit_that_answers_works_again(self):
        s = Sim("standard", exits=(E1, E2))
        for t in range(0, 60, 10):
            s.tick(t, {E1: True, E2: True})
        s.tick(60, {E2: True}, per={E1: {"silent": True}})
        s.tick(70, {E1: True, E2: True}, per={E1: {"restore": True}})
        self.assertEqual(s.state(), "ok")

    def test_a_rule_exit_is_checked_anew_and_the_rule_decides(self):
        s = Sim("standard", exits=(E1, E2))
        s.doc["groups"][0]["rules"] = [self.rule()]
        for t in range(0, 40, 10):
            s.tick(t, {E1: True, E2: True})
        s.h[E1]["rules"]["r-x"].update(active=True, then="remove")      # снят правилом «вернуть только вручную»
        s.tick(40, {E2: True})
        self.assertEqual(s.state(), "off")
        s.tick(50, {E2: True}, per={E1: {"restore": True}})
        self.assertEqual((s.state(), s.h[E1]["rules"]["r-x"]["active"]), ("unknown", False))
        s.tick(60, {E1: True, E2: True})
        self.assertEqual(s.state(), "ok")                       # первая годная проверка — снова в работе

    # REV-groups-exits-all С1: «Вернуть» на ещё лежащем выходе — не новое падение: пауза не удваивается, после ответа
    # выход в работе как без нажатий (±1 круг), без «нестабилен» (до правки: 3 нажатия — пауза 240 с, standby 900 с)
    def _silent_then_answers(self, presses, kind="awg"):
        s = Sim("standard", exits=(E1, E2), kinds={E1: kind})
        for t in range(0, 60, 10):
            s.tick(t, {E1: True, E2: True})
        s.tick(60, {E2: True}, per={E1: {"silent": True}})          # xray перезапущен: данных нет ≥ 60 с — «упал»
        for t in (70, 80, 90):
            s.tick(t, {E2: True}, per={E1: dict({"silent": True}, **({"restore": True} if t in presses else {}))})
        return s, self._until_ok(s, 100)

    def _probes_fail_then_answer(self, presses):
        s = Sim("standard", exits=(E1, E2))
        for t in range(0, 60, 10):
            s.tick(t, {E1: True, E2: True})
        for t in range(60, 260, 10):                                # не проходят пробы 200 с, «Вернуть» — пока лежит
            s.tick(t, {E1: False, E2: True}, per={E1: {"restore": True}} if t in presses else None)
        return s, self._until_ok(s, 260)

    def _until_ok(self, s, t):
        while s.state() != "ok" and t < 3000:
            s.tick(t, {E1: True, E2: True})
            t += 10
        return t - 10

    def _no_fall_of_its_own(self, s, at, at0):
        self.assertLessEqual(abs(at - at0), 10, (at, at0))          # в работе — как без нажатий, ±1 круг
        self.assertLessEqual(len(s.h[E1].get("falls") or []), 1, s.h[E1].get("falls"))
        self.assertIsNone(s.first("exit_standby"))
        self.assertFalse(s.h[E1].get("unstable"))
        self.assertNotIn("unstable", s.h[E1]["reasons"])

    def test_restore_of_a_silent_exit_is_no_fall(self):
        s0, at0 = self._silent_then_answers(())
        s, at = self._silent_then_answers((70, 80, 90))
        self.assertEqual((s0.state(), s.state()), ("ok", "ok"))
        self._no_fall_of_its_own(s, at, at0)

    def test_restore_of_a_silent_xray_exit_is_no_fall(self):
        # слияние с dev-17: молчание xray узла — не падение выхода (count=False), «Вернуть» — тоже
        s0, at0 = self._silent_then_answers((), "xray")
        s, at = self._silent_then_answers((70, 80, 90), "xray")
        self.assertEqual((s0.state(), s.state()), ("ok", "ok"))
        self._no_fall_of_its_own(s, at, at0)

    def test_restore_while_probes_fail_is_no_fall(self):
        s0, at0 = self._probes_fail_then_answer(())
        s, at = self._probes_fail_then_answer((120, 180))
        self._no_fall_of_its_own(s, at, at0)

    def test_a_fall_after_restore_pauses_from_the_base(self):
        s = Sim("standard", exits=(E1, E2))
        for t in range(0, 60, 10):
            s.tick(t, {E1: True, E2: True})
        s.tick(60, {E2: True}, per={E1: {"silent": True}})
        s.tick(70, {E2: True}, per={E1: {"silent": True, "restore": True}})
        self.assertEqual((s.state(), s.h[E1]["falls"]), ("unknown", []))     # в тике просьбы — «проверяется»
        s.tick(80, {E2: True}, per={E1: {"silent": True}})                  # всё ещё молчит — снят снова
        self.assertEqual((s.state(), s.h[E1]["falls"]), ("off", [80]))
        self.assertEqual(s.h[E1]["off_until"], 80 + 30)                     # пауза с начала, не 60 с

    def test_a_manual_only_restore_stays_as_it_was(self):
        s = Sim("standard", exits=(E1, E2))
        for t in range(0, 40, 10):
            s.tick(t, {E1: True, E2: True})
        s.tick(40, {E2: True}, per={E1: {"manual": "standby"}})
        self.assertEqual(s.state(), "standby")
        s.tick(50, {E2: True}, per={E1: {"restore": True}})
        self.assertEqual(s.state(), "ok")                       # ручной запрет — сразу в работу, без «проверяется»


class RestoreRequestTest(PolicyCase):
    """«Вернуть» панели → файл просьбы → круг сборщика: выход, снятый сторожем («упал»), — «проверяется»."""

    def dead(self):
        self.both_ok()
        snap = exits.load_snapshot()
        snap["exits"][self.aid].update(state="off", reasons=["dead"], alive=False, off_until=time.time() + 600,
                                       state_since=time.time() - 60)
        exits.save_snapshot(snap)
        snapshot.forget()
        self._mem = collect.MEM
        self.addCleanup(lambda: setattr(collect, "MEM", self._mem))
        collect.MEM = collect.Mem()
        self.collect()

    def health(self, eid):
        return (exits.load_snapshot()["exits"][eid].get("state"), exits.load_snapshot()["exits"][eid].get("reasons"))

    def names(self):
        try:
            return sorted(os.listdir(paths.gw_restore_dir()))
        except OSError:
            return []

    def test_restore_of_a_dead_exit(self):
        self.dead()
        self.assertEqual(self.health(self.aid), ("off", ["dead"]))
        self.ok("POST", "/api/gw/exits/%s/manual?dry=1" % self.aid, {"state": "restore", "rev": self.rev()})
        self.assertEqual(self.names(), [])                      # сухой прогон ничего не просит
        self.ok("POST", "/api/gw/exits/%s/manual" % self.aid, {"state": "restore", "rev": self.rev()})
        self.assertEqual(self.names(), [self.aid])
        self.assertEqual(stat.S_IMODE(os.stat(os.path.join(paths.gw_restore_dir(), self.aid)).st_mode), 0o600)
        self.collect()
        self.assertEqual(self.health(self.aid), ("unknown", ["unknown"]))
        self.assertEqual(self.names(), [])                      # просьба взята один раз
        row = [r for r in self.ok("GET", "/api/gw/exits")["exits"] if r["id"] == self.aid][0]
        self.assertEqual(row["health"], "unknown")
        self.assertEqual(self.health(self.vid), ("ok", []))     # другой выход не тронут

    def test_foreign_names_are_dropped(self):
        d = paths.gw_restore_dir()
        os.makedirs(d, exist_ok=True)
        for n in ("e-0000000000", ".tmp.1"):
            with open(os.path.join(d, n), "w") as f:
                f.write("{}")
        got, taken = collect.restore_take([self.aid])
        self.assertEqual((got, taken), (set(), []))
        self.assertEqual(self.names(), [".tmp.1"])               # чужой выход — прочь; временный файл не трогаем


# ── п. 5 брифа: без замера («в очереди», «меряю…») — на месте среднего, в ряду измеренных рядом с ним ──

class RunRowsTest(unittest.TestCase):
    IDS = ["e-a000000001", "e-a000000002", "e-a000000003", "e-a000000004", "e-a000000005", "e-a000000006"]
    T = {"exits": IDS, "method": "capacity", "tolerance_pct": 20}

    def test_the_frame_g_run(self):
        # кадр g-run: Амстердам 184 и Париж 162 измерены, Рига «меряю…», Вильнюс, Мадрид, AWG 2.0 «в очереди» —
        # среднее 173 → все в Р1 (до правки — Р2 / Р3 / Р4 хвостом по старым замерам или отдельным рядом)
        m = {self.IDS[0]: {"speed_mbps": 184}, self.IDS[1]: {"speed_mbps": 162}}
        from kaskad.gw import assign as A
        r = A.rows(self.T, dict.fromkeys(self.IDS, "ok"), m)
        self.assertEqual([[x["id"] for x in row] for row in r["rows"]], [self.IDS])
        self.assertEqual([x.get("wait", False) for x in r["rows"][0]], [False, False, True, True, True, True])



class QueuePendingTest(RootCase):
    def test_the_queue_items_not_measured_yet_count_as_without_a_test(self):
        ids = RunRowsTest.IDS[:4]
        q = {"v": 1, "id": "0123456789", "state": "running", "group": "main", "tier": None, "force": False,
             "by": "panel", "created": 1, "started": 1, "ended": None, "hb": int(time.time()), "stop": None,
             "why": None, "seq": 1, "need_b": 0,
             "items": [{"id": ids[0], "state": "done"}, {"id": ids[1], "state": "run"},
                       {"id": ids[2], "state": "queued"}, {"id": ids[3], "state": "skipped"}]}
        os.makedirs(os.path.dirname(queue.path()), exist_ok=True)
        with open(queue.path(), "w") as f:
            json.dump(q, f)
        health = dict((e, {"speed": 100.0 + i}) for i, e in enumerate(ids))
        pool = [{"id": e, "kind": "awg"} for e in ids]
        st = {"gateway": {"exits": {}}}
        got = collect._metrics_of(st, health, pool)
        self.assertEqual([got[e]["speed_mbps"] for e in ids], [100.0, None, None, 103.0])
        q["hb"] = 1                                             # воркер молчит — «lost»: старые замеры снова в счёт
        with open(queue.path(), "w") as f:
            json.dump(q, f)
        self.assertEqual([collect._metrics_of(st, health, pool)[e]["speed_mbps"] for e in ids],
                         [100.0, 101.0, 102.0, 103.0])
        os.remove(queue.path())
        self.assertEqual([collect._metrics_of(st, health, pool)[e]["speed_mbps"] for e in ids],
                         [100.0, 101.0, 102.0, 103.0])
