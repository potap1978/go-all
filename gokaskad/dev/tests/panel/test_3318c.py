"""3.3.7.18 часть В (жалобы пользователей; отчёт k3/stand/logs/R-3318c-2026-11-06.md):

- В1 устройство создавалось дважды: изменение перезапускало то, через что открыта панель (xray перед сайтом на 443,
  туннель), ответ терялся, браузер сам повторял тот же POST — сервер создавал второе устройство (пользователя — отказ
  «уже есть» на созданного). Теперь повтор с тем же ``Idempotency-Key`` получает тот же ответ (panel.once.Replay);
  мастер (шаг «person») того же человека, платформы и имени отдаёт своё устройство;
- В2 «Очистить» списка событий: отметка «скрыто до» (live.json и журнал на месте), ``GET /api/overview`` и поток alert
  без скрытого, ``kaskadctl gw events clear``, MCP — в hidden."""

import contextlib
import io
import json
import threading
import time
import unittest
from unittest import mock

from kaskad import cli, paths, snapshot, state, sysrun, util
from kaskad.gw import live, model
from kaskad.panel import api, sse
from kaskad.panel.once import Replay
from tests.panel.panelcase import PanelCase


class ReplayUnitTest(unittest.TestCase):
    def test_same_key_runs_once_and_waits_for_the_first(self):
        r, calls, gate = Replay(), [], threading.Event()

        def slow():
            calls.append(1)
            gate.wait(5)
            return "device d-1"
        got = []
        th = [threading.Thread(target=lambda: got.append(r("k", slow))) for _ in range(2)]
        th[0].start()
        while not calls:
            time.sleep(0.005)
        th[1].start()
        while r.seen["k"]["n"] < 2:                        # the repeat is waiting for the first, not running its own
            time.sleep(0.005)
        gate.set()
        for t in th:
            t.join(5)
        self.assertEqual((len(calls), got), (1, ["device d-1", "device d-1"]))
        self.assertEqual(r("k", lambda: "another"), "device d-1")          # after it — the kept answer

    def test_error_is_replayed_too_and_no_key_runs_every_time(self):
        r, calls = Replay(), []

        def bad():
            calls.append(1)
            raise ValueError("409 direct_ok")
        for _ in range(2):
            with self.assertRaises(ValueError):
                r("k", bad)
        self.assertEqual(len(calls), 1)
        self.assertEqual([r(None, lambda: len(calls)) for _ in range(2)], [1, 1])   # no key: as before
        self.assertEqual(r(None, lambda: calls.append(2) or len(calls)), 2)

    def test_ttl_and_cap(self):
        now = [100.0]
        r = Replay(ttl=10, cap=2, clock=lambda: now[0])
        self.assertEqual(r("a", lambda: 1), 1)
        now[0] += 11
        self.assertEqual(r("a", lambda: 2), 2)            # forgotten after ttl
        r("b", lambda: 3)
        r("c", lambda: 4)                                 # cap 2: the oldest («a») goes
        self.assertEqual(sorted(r.seen), ["b", "c"])
        self.assertEqual(r("a", lambda: 5), 5)


def key(n):
    return "%032x" % n


class ResendTest(PanelCase):
    """The browser re-sends the same POST (same body, same Idempotency-Key): one object, the same answer."""

    def setUp(self):
        super().setUp()
        self.gateway()
        self._rp = mock.patch.object(api, "_CREATED", Replay())
        self._rp.start()

    def tearDown(self):
        self._rp.stop()
        super().tearDown()

    def devices(self, name):
        return [d for d in model.devices(state.load()) if d.get("name") == name]

    def add_device(self, k, name="Телефон"):
        return self.call("POST", "/api/gw/devices", {"user": self.uid, "name": name, "kind": "phone",
                                                     "platform": "android", "access": ["wg"]},
                         headers={"Idempotency-Key": k} if k else None)

    def test_resent_device_add_makes_one_device(self):
        a, b = self.add_device(key(1)), self.add_device(key(1))
        self.assertEqual((a.status, b.status), (200, 200), (a, b))
        self.assertEqual(a.json()["device"]["id"], b.json()["device"]["id"])
        self.assertEqual(len(self.devices("Телефон")), 1)

    def test_another_call_or_body_or_no_key_is_another_device(self):
        """«Добавить» ещё раз — новый ключ (новый вызов): второе устройство, как было; тот же ключ с другим телом — другой
        запрос; без ключа (CLI, curl) и с ключом не по форме — как раньше."""
        self.add_device(key(1))
        self.add_device(key(2))
        self.assertEqual(len(self.devices("Телефон")), 2)
        self.add_device(key(1), name="Планшет")
        self.assertEqual(len(self.devices("Планшет")), 1)
        self.add_device(None, name="Ноут")
        self.add_device(None, name="Ноут")
        self.add_device("short", name="Ноут")
        self.assertEqual(len(self.devices("Ноут")), 3)

    def test_resent_user_add_answers_the_user_not_already_there(self):
        body = {"name": "Дача"}
        a = self.call("POST", "/api/gw/users", body, headers={"Idempotency-Key": key(7)})
        b = self.call("POST", "/api/gw/users", body, headers={"Idempotency-Key": key(7)})
        self.assertEqual((a.status, b.status), (200, 200), b)            # without В1: 400 «уже есть»
        self.assertEqual(a.json()["user"]["id"], b.json()["user"]["id"])
        self.assertEqual(len([u for u in model.users(state.load()) if u["name"] == "Дача"]), 1)
        c = self.call("POST", "/api/gw/users", body, headers={"Idempotency-Key": key(8)})
        self.assertNotEqual(c.status, 200)                                # a new call of the same name — refused, as before

    def test_refusal_is_replayed_and_nothing_made(self):
        """409 direct_ok (свой маршрут мимо выходов без согласия): повтор того же запроса — тот же отказ, без записи."""
        body = {"user": self.uid, "name": "Мимо", "via": "direct"}
        a = self.call("POST", "/api/gw/devices", body, headers={"Idempotency-Key": key(9)})
        b = self.call("POST", "/api/gw/devices", body, headers={"Idempotency-Key": key(9)})
        self.assertEqual((a.status, b.status), (409, 409))
        self.assertEqual(a.json().get("code"), b.json().get("code"))
        self.assertEqual(self.devices("Мимо"), [])


class WizardPersonTest(unittest.TestCase):
    """Мастер, шаг «person»: тот же запрос ещё раз (браузер повторил после обрыва) — то же устройство, не второе."""

    def test_same_person_platform_and_name_is_the_same_device(self):
        from kaskad.setup import model as smodel, steps
        devs, answers = [], {}

        def device_add(runner, uid, name, kind="other", platform="other", access=(), via=None, fail=None):
            d = {"id": "d-%08x" % (len(devs) + 1), "user": uid, "name": name, "platform": platform,
                 "access": list(access)}
            devs.append(d)
            return {"device": d}

        def st():
            return {"gateway": {"users": [{"id": "u-00000001", "name": "Мама"}], "devices": [dict(d) for d in devs]}}

        doc = {"answers": answers}
        offers = {"offers": [{"inbound": "awg2", "enabled": True}], "notes": []}
        body = {"user": "Мама", "device": "Мама · iPhone", "platform": "ios"}
        with mock.patch("kaskad.state.load", st), mock.patch("kaskad.gw.ops.device_add", device_add), \
                mock.patch("kaskad.gw.ops.offers", lambda p, st=None: offers), \
                mock.patch.object(smodel, "load", lambda: doc), \
                mock.patch.object(smodel, "update", lambda fn: fn(doc)):
            c = steps.Ctx(sysrun.FakeRunner(), body, None, "panel")
            a = steps.s_person(c)
            b = steps.s_person(steps.Ctx(sysrun.FakeRunner(), dict(body), None, "panel"))
            other = steps.s_person(steps.Ctx(sysrun.FakeRunner(), dict(body, platform="android",
                                                                       device="Мама · Android"), None, "panel"))
        self.assertEqual((a["state"], b["state"]), ("ok", "ok"), (a, b))
        self.assertEqual(a["data"]["device"], b["data"]["device"])
        self.assertEqual(len(devs), 2)                                    # iPhone once; another platform — its own
        self.assertNotEqual(other["data"]["device"], a["data"]["device"])

    def test_resent_while_the_first_is_still_adding_waits_for_it(self):
        """REV-3318c З-1: the browser re-sends «person» while the first is still inside device_add (the change, the
        restart of xray) — the second waits under steps._PERSON and takes that device; without the lock it would not
        see answers.device yet and make a second one."""
        from kaskad.setup import model as smodel, steps
        devs, answers, calls = [], {}, []
        inside, second, go = threading.Event(), threading.Event(), threading.Event()

        def device_add(runner, uid, name, kind="other", platform="other", access=(), via=None, fail=None):
            calls.append(name)
            (second if len(calls) > 1 else inside).set()
            go.wait(5)                                                    # the first: applying, xray restarting
            d = {"id": "d-%08x" % (len(devs) + 1), "user": uid, "name": name, "platform": platform,
                 "access": list(access)}
            devs.append(d)
            return {"device": d}

        def st():
            return {"gateway": {"users": [{"id": "u-00000001", "name": "Мама"}], "devices": [dict(d) for d in devs]}}

        doc = {"answers": answers}
        offers = {"offers": [{"inbound": "awg2", "enabled": True}], "notes": []}
        body = {"user": "Мама", "device": "Мама · iPhone", "platform": "ios"}
        got = {}

        def person(k):
            got[k] = steps.s_person(steps.Ctx(sysrun.FakeRunner(), dict(body), None, "panel"))

        with mock.patch("kaskad.state.load", st), mock.patch("kaskad.gw.ops.device_add", device_add), \
                mock.patch("kaskad.gw.ops.offers", lambda p, st=None: offers), \
                mock.patch.object(smodel, "load", lambda: doc), \
                mock.patch.object(smodel, "update", lambda fn: fn(doc)):
            a = threading.Thread(target=person, args=("a",))
            a.start()
            self.assertTrue(inside.wait(5))
            b = threading.Thread(target=person, args=("b",))
            b.start()
            second.wait(0.5)                                              # without the lock it is inside device_add now
            go.set()
            a.join(10)
            b.join(10)
        self.assertEqual((got["a"]["state"], got["b"]["state"]), ("ok", "ok"), got)
        self.assertEqual((len(calls), len(devs)), (1, 1), calls)          # one device_add, one device
        self.assertEqual(got["a"]["data"]["device"], got["b"]["data"]["device"])
        self.assertEqual(answers["device"], devs[0]["id"])


class EventsClearTest(PanelCase):
    def setUp(self):
        super().setUp()
        self.gateway()
        self.collect()
        self.now = int(time.time())
        # Exercise clearing independently of the critical preset and the exit hold.
        notify = self.ok("GET", "/api/notify")
        self.ok("PUT", "/api/notify", {"ver": notify["ver"], "hold_delay_min": 0,
                "thresholds": {"node_ru_offline": 4}, "push": {"exit_alive": True, "exit_degraded": True}})
        self.feed([(1, self.now - 300, "exit_dead"), (2, self.now - 200, "exit_degraded"),
                   (3, self.now - 100, "exit_alive")])

    def feed(self, rows):
        p = paths.live_json()
        with open(p, encoding="utf-8") as f:
            doc = json.load(f)
        doc["events"] = [{"id": i, "ts": ts, "kind": k, "text": "событие %d" % i, "exit": "e-0123456789"}
                         for i, ts, k in rows]
        with open(p, "w", encoding="utf-8") as f:
            json.dump(doc, f)
        snapshot.forget()

    def shown(self):
        doc = self.ok("GET", "/api/overview")
        return [e["id"] for e in doc["events"]], doc["events_cleared"]

    def test_clear_hides_what_was_seen_and_keeps_the_feed(self):
        self.assertEqual(self.shown(), ([1, 2, 3], 0))
        r = self.ok("POST", "/api/events/clear", {"before": self.now - 200})
        self.assertEqual((r["cleared"], r["hidden"]), (self.now - 200, 2))
        self.assertEqual(self.shown(), ([3], self.now - 200))
        with open(paths.live_json(), encoding="utf-8") as f:
            self.assertEqual([e["id"] for e in json.load(f)["events"]], [1, 2, 3])     # the file keeps them
        # the mark goes only forward; a time of the page ahead of the server — now, never the future
        self.assertEqual(self.ok("POST", "/api/events/clear", {"before": self.now - 250})["cleared"], self.now - 200)
        r = self.ok("POST", "/api/events/clear", {"before": self.now + 86400})
        self.assertLessEqual(r["cleared"], int(time.time()))
        self.assertEqual(self.shown()[0], [])
        self.feed([(1, self.now - 300, "exit_dead"), (4, int(time.time()) + 5, "exit_dead")])
        self.assertEqual(self.shown()[0], [4])                             # what comes later is shown

    def test_bad_before_and_csrf(self):
        for bad in ("1", True, -5, 1.5):
            self.err(400, "POST", "/api/events/clear", {"before": bad})
        self.assertEqual(self.call("POST", "/api/events/clear", {}, csrf=False).status, 403)
        self.assertEqual(live.cleared(), 0)
        self.ok("POST", "/api/events/clear", {})                           # no «before» — now
        self.assertEqual(self.shown()[0], [])

    def test_alerts_skip_the_hidden_and_tabs_reread(self):
        self.assertIn(("events", paths.events_cleared()), sse._watched())
        live.clear_feed(self.now - 200)
        self.assertEqual([e["id"] for e in live.shown([{"id": 1, "ts": self.now - 300}, {"id": 3, "ts": self.now - 100},
                                                        {"id": 5}])], [3, 5])

    def test_cli(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rc = cli.main(["gw", "events", "clear", "--json"])
        doc = json.loads(out.getvalue())
        self.assertEqual((rc, doc["ok"], doc["hidden"]), (0, True, 3))
        self.assertEqual(self.shown()[0], [])
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            cli.main(["gw", "events", "clear"])
        self.assertIn("Список событий панели очищен", out.getvalue())

    def test_an_outage_going_on_stays(self):
        """Clearing keeps an eligible Russian-address alarm. A whole-node outage gets one summary on return."""
        n = self.now
        self.feed([(1, n - 600, "node_offline"), (2, n - 500, "exit_dead"), (3, n - 450, "node_ru_offline")])
        r = self.ok("POST", "/api/events/clear", {})
        self.assertEqual(r["hidden"], 1)                                  # exit_dead only
        self.assertEqual(self.shown()[0], [3])                             # node_offline still awaits its summary
        self.feed([(1, n - 600, "node_offline"), (2, n - 500, "exit_dead"), (3, n - 450, "node_ru_offline"),
                   (4, int(time.time()) + 5, "node_online")])
        self.assertEqual(self.shown()[0], [3, 4])                          # over: the summary; the other one goes on
        raw = [{"id": 1, "ts": n - 600, "kind": "node_offline"}, {"id": 2, "ts": n - 590, "kind": "node_online"},
               {"id": 3, "ts": n - 580, "kind": "node_ru_offline"}, {"id": 4, "ts": n - 570, "kind": "node_offline"}]
        self.assertEqual([e["id"] for e in live.shown(raw, n)], [3, 4])   # the raw file (alerts): the closed one goes
        self.assertEqual(live.going(raw), {2, 3})

    def test_alerts_of_an_outage_going_on_pass(self):
        """З-2 in the stream: an alert up to the mark passes when it is an outage going on — by the whole file, so a
        start its end closed in the same file is no news."""
        from tests.panel.test_panel_sse import SseClient
        n = self.now
        live.clear_feed(n - 100)
        s = SseClient(self.port)
        self.addCleanup(s.close)
        s.until("live")
        p = paths.live_json()
        with open(p, encoding="utf-8") as f:
            doc = json.load(f)
        base = 1791190000000
        rows = [(base + 1, n - 300, "node_ru_offline"), (base + 2, n - 250, "exit_dead"),
                (base + 3, n - 240, "node_offline"), (base + 4, n - 230, "node_online"), (base + 5, n - 50, "exit_alive")]
        doc["events"] = list(doc.get("events") or []) + [{"id": i, "ts": ts, "kind": k, "text": k} for i, ts, k in rows]
        doc["ts"] = doc.get("ts", n) + 2
        doc["seq"] = doc.get("seq", 0) + 1
        util.atomic_write(p, json.dumps(doc), 0o600)
        got = []
        while not got or got[-1] != base + 5:
            got.append(s.until("alert")["id"])
        self.assertEqual(got, [base + 1, base + 5])

    def test_a_mark_ahead_of_the_clock_hides_nothing(self):
        """REV-3318c З-3: the clock went back after «Очистить» (NTP) — the mark ahead of it hides nothing new."""
        util.atomic_write(paths.events_cleared(), json.dumps({"before": self.now + 3600, "at": self.now + 3600}), 0o644)
        self.assertEqual(self.shown(), ([1, 2, 3], 0))
        ev = {"id": 9, "ts": int(time.time()), "kind": "exit_dead"}
        self.assertEqual(live.shown([ev]), [ev])                            # the alerts of the stream pass too
        self.assertEqual(live.cleared(), 0)
        self.assertEqual(live.cleared(now=self.now + 3600), self.now + 3600)      # the clock there — the mark holds
        self.assertEqual(live.cleared(now=self.now + 3600 - live.CLEARED_SKEW), self.now + 3600)   # a small skew too
        r = self.ok("POST", "/api/events/clear", {"before": self.now - 200})
        self.assertEqual(r["cleared"], self.now - 200)                     # a new «Очистить» is by the clock of now
        self.assertEqual(self.shown(), ([3], self.now - 200))

    def test_two_clears_at_once_never_move_the_mark_back(self):
        """REV-3318c П-3: read, max, write of the mark under one lock — the smaller one written last is never kept."""
        go, inside, done_b = threading.Event(), threading.Event(), threading.Event()
        real = util.atomic_write

        def slow(path, data, *a, **kw):
            if path == paths.events_cleared() and json.loads(data)["before"] == 100:
                inside.set()
                go.wait(5)                                                 # the first clear stops before its write
            return real(path, data, *a, **kw)

        out = {}

        def clear(k, before):
            out[k] = live.clear_feed(before)["before"]
            if k == "b":
                done_b.set()

        with mock.patch.object(util, "atomic_write", slow):
            a = threading.Thread(target=clear, args=("a", 100))
            a.start()
            self.assertTrue(inside.wait(5))
            b = threading.Thread(target=clear, args=("b", 200))
            b.start()
            done_b.wait(0.5)                                               # without the lock B has written 200 now
            go.set()
            a.join(10)
            b.join(10)
        self.assertEqual(out, {"a": 100, "b": 200})
        self.assertEqual(live.cleared(), 200)



class UserGroupRenameTest(PanelCase):
    """В3, проверка второй группы — «Пользователи › Группы»: окно «Изменить группу» шлёт имя вместе с составом, имя
    без смены состава записывается и видно (ver группы меняется). Здесь ошибки не было — тест держит это."""

    def setUp(self):
        super().setUp()
        self.gateway()

    def test_name_alone_is_saved(self):
        g = self.ok("POST", "/api/gw/ugroups", {"name": "Семья", "users": [self.uid]})["ugroup"]
        ver = [x for x in self.ok("GET", "/api/gw/ugroups")["items"] if x["id"] == g["id"]][0]["ver"]
        self.ok("PUT", "/api/gw/ugroups/" + g["id"], {"ver": ver, "name": "Родные", "users": [self.uid]})
        got = [x for x in self.ok("GET", "/api/gw/ugroups")["items"] if x["id"] == g["id"]][0]
        self.assertEqual((got["name"], got["users"]), ("Родные", [self.uid]))
        self.assertNotEqual(got["ver"], ver)
