"""Экраны «Группы» и «Все выходы» — серверная часть (владелец 03.11, k3/handoff/GOAL-2026-11-02.md; бриф
BRIEF-code-groups-exits-api-2026-11-03): выход без замера скорости — среднее по измеренным, ряды Р1 → Р2 → Р3,
«Сняты сторожем» — причина и время, адрес и семейство IP выхода, имя без адреса. Без сети."""

import json
import unittest

from kaskad import state
from kaskad.gw import assign as A, exits, live, policy_ops as pops
from tests.gw.test_s1_t10 import T10Case

E1, E2, E3, E4 = "e-1111111111", "e-2222222222", "e-3333333333", "e-4444444444"


def devs(n, pre="d-"):
    return [{"id": "%s%04d" % (pre, i)} for i in range(n)]


def doc(tier):
    return {"version": 1, "groups": [{"id": "main", "role": "abroad", "fail": "block",
                                      "tiers": [dict(tier, id="t1")]}]}


class CapacityMeanTest(unittest.TestCase):
    """Без замера = среднее по измеренным (до первого теста), признак «ждёт теста скорости»."""

    T = {"exits": [E1, E2, E3], "method": "capacity", "tolerance_pct": 20}
    M = {E1: {"speed_mbps": 100, "load": 0.0}, E2: {"speed_mbps": 50, "load": 0.0}}

    def test_the_share_of_the_mean_and_the_mark(self):
        r = A.rows(self.T, dict.fromkeys(self.T["exits"], "ok"), self.M)
        # без замера — на месте среднего (75: между 100 и 50), не хвостом (BRIEF-fix-groups-exits п. 5)
        self.assertEqual([[x["id"] for x in row] for row in r["rows"]], [[E1], [E3], [E2]])
        bare = r["rows"][1][0]
        self.assertEqual((bare["v"], bare.get("wait")), (None, True))
        self.assertNotIn("wait", r["rows"][0][0])
        # 100 · среднее 75 · 50 → 100/225, 75/225, 50/225 (было: вес 1 → 1/151 ≈ 0,7 %)
        self.assertEqual([round(x["share"], 3) for row in r["rows"] for x in row], [0.444, 0.333, 0.222])
        self.assertEqual(r["out"], [])

    def test_new_devices_reach_the_exit_without_a_test(self):
        d = doc(self.T)
        st = dict.fromkeys(self.T["exits"], "ok")
        got = [A.pick_new(x["id"], "main", st, d, self.M) for x in devs(1200)]
        self.assertTrue(0.26 <= got.count(E3) / 1200.0 <= 0.41, got.count(E3))     # ≈ 1/3, не ≈ 0,7 %
        self.assertTrue(0.36 <= got.count(E1) / 1200.0 <= 0.53, got.count(E1))

    def test_nobody_measured_is_still_even_and_all_measured_unchanged(self):
        r = A.rows(self.T, dict.fromkeys(self.T["exits"], "ok"), {})
        self.assertEqual((r["nodata"], len(r["rows"]), [x.get("wait") for x in r["rows"][0]]), (True, 1, [None] * 3))
        m = dict(self.M, **{E3: {"speed_mbps": 25}})
        r = A.rows(self.T, dict.fromkeys(self.T["exits"], "ok"), m)
        self.assertFalse(any(x.get("wait") for row in r["rows"] for x in row))
        self.assertEqual([round(x["share"], 3) for row in r["rows"] for x in row], [0.571, 0.286, 0.143])

    def test_live_keeps_the_mark(self):
        r = A.rows(self.T, dict.fromkeys(self.T["exits"], "ok"), self.M)
        v = live.ranks_view({"t1": r})["t1"]
        self.assertEqual(v["rows"][1], [{"id": E3, "v": None, "share": 0.333, "wait": True}])
        self.assertEqual(v["rows"][0], [{"id": E1, "v": 100, "share": 0.444}])
        bad = live.ranks_view({"t1": dict(r, rows=[[{"id": E1, "v": 1, "share": 1, "wait": "yes"}]])})["t1"]
        self.assertNotIn("wait", bad["rows"][0][0])                 # только True: чужое значение не проходит


class RowsOrderTest(unittest.TestCase):
    """Порядок рядов в ответе — Р1 → Р2 → Р3 всегда, «не участвуют» — после."""

    def test_rows_go_best_first_whatever_the_order_of_the_list(self):
        t = {"exits": [E1, E2, E3, E4], "method": "best_rtt", "tolerance_ms": 30, "tolerance_pct": 20}
        m = {E1: {"kind": "awg", "rtt": 300}, E2: {"kind": "awg", "rtt": 150}, E3: {"kind": "awg", "rtt": 11}}
        st = {E1: "ok", E2: "ok", E3: "ok", E4: "off"}
        r = A.rows(t, st, m)
        self.assertEqual([[x["id"] for x in row] for row in r["rows"]], [[E3], [E2], [E1]])
        v = json.loads(json.dumps(live.ranks_view({"t1": r})))["t1"]   # live.json: тот же порядок после записи
        self.assertEqual([[x["id"] for x in row] for row in v["rows"]], [[E3], [E2], [E1]])
        self.assertEqual(v["out"], [{"id": E4, "why": "off"}])
        cap = {"exits": [E1, E2, E3], "method": "capacity", "tolerance_pct": 10}
        r = A.rows(cap, dict.fromkeys(cap["exits"], "ok"), {E1: {"speed_mbps": 10}, E3: {"speed_mbps": 400}})
        self.assertEqual([[x["id"] for x in row] for row in r["rows"]], [[E3], [E2], [E1]])   # E2 — на среднем 205


class TakenOutTest(unittest.TestCase):
    """«Сняты сторожем»: причина и время — в строке выхода (``state_since``, ``rules_on``)."""

    def test_rules_on(self):
        rec = {"rules": {"r-loss": {"active": True, "then": "remove", "since": 1760000000.5,
                                    "info": {"metric": "loss", "value": 12.5, "threshold": 10, "unit": "pct"}},
                         "r-off": {"active": False, "then": "remove", "since": 1},
                         "r-bad": "x", 7: {"active": True}}}
        self.assertEqual(pops._rules_on(rec), [{"id": "r-loss", "then": "remove", "since": 1760000000, "metric": "loss",
                                                "value": 12.5, "threshold": 10, "unit": "pct"}])
        self.assertEqual(pops._rules_on({"rules": {"r": {"active": True, "info": {"value": {"a": 1}, "threshold": True}}}}),
                         [{"id": "r", "then": None, "since": None, "metric": None, "value": None, "threshold": None,
                           "unit": None}])
        self.assertEqual(pops._rules_on({"rules": []}), [])
        self.assertEqual([pops._ts(v) for v in (1.9, -1, float("nan"), True, "1", None)], [1, None, None, None, None,
                                                                                          None])


class TakenOutRowTest(T10Case):
    """The row of an exit (``exit_fields`` — ``GET /api/gw/exits``, ``gw exits``) carries both, on the live world."""

    def test_state_since_and_the_rules_in_the_row(self):
        rules = dict(("r%02d" % i, {"active": True, "then": "remove", "since": 1760000000 + i,
                                    "info": {"metric": "loss", "value": i, "threshold": 10, "unit": "pct"}})
                     for i in range(20))
        snap = {"at": 1760000100, "pool": [], "exits": {self.vid: {"state": "off", "reasons": ["rule"],
                                                                   "state_since": 1760000050.9, "rules": rules}}}
        row = pops.exit_fields(state.load(), [{"id": self.vid}, {"id": self.aid}], snap=snap)
        self.assertEqual(row[0]["state_since"], 1760000050)
        self.assertEqual([x["id"] for x in row[0]["rules_on"]], ["r%02d" % i for i in range(16)])   # 16 at most
        self.assertEqual(row[0]["rules_on"][3]["since"], 1760000003)
        self.assertEqual((row[1]["state_since"], row[1]["rules_on"]), (None, []))


class AddressTest(unittest.TestCase):
    """«Все выходы»: адрес:порт отдельным полем, семейство IP, имя без адреса у автоимён."""

    def row(self, **e):
        e = dict({"id": E1, "kind": "awg", "version": "2.0", "mark": 257, "index": 1}, **e)
        exits.set_where([e])
        return exits.public(e, {"gateway": {"exits": {}}})

    def test_v4_v6_name_none(self):
        r = self.row(host="203.0.113.141:51820")
        self.assertEqual((r["addr"], r["ip"], r["name"], r["name_short"]),
                         ("203.0.113.141:51820", "v4", "AmneziaWG 2.0 · 203.0.113.141:51820", "AmneziaWG 2.0"))
        r = self.row(host="2001:db8::2:2430")
        self.assertEqual((r["addr"], r["ip"]), ("[2001:db8::2]:2430", "v6"))
        r = self.row(host="[2001:db8::7]:443")
        self.assertEqual((r["addr"], r["ip"]), ("[2001:db8::7]:443", "v6"))
        r = self.row(host="exit.example.com:443")
        self.assertEqual((r["addr"], r["ip"]), ("exit.example.com:443", "name"))
        r = self.row(host="?")
        self.assertEqual((r["addr"], r["ip"]), ("", None))
        r = self.row(host="203.0.113.9:443\x1b[31m")
        self.assertNotIn("\x1b", r["addr"])                         # чужой адрес — без управляющих байтов

    def test_own_names_stay(self):
        e = {"id": E2, "kind": "awg", "version": "2.0", "mark": 258, "index": 2, "host": "192.0.2.10:443"}
        exits.set_where([e])
        r = exits.public(e, {"gateway": {"exits": {E2: {"name": "Хельсинки"}}}})
        self.assertEqual((r["name"], r["name_short"], r["addr"]), ("Хельсинки", "Хельсинки", "192.0.2.10:443"))
        e = {"id": E3, "kind": "xray", "proto": "vless", "index": 3, "host": "192.0.2.11:443", "name": "Stockholm"}
        exits.set_where([e])
        r = exits.public(e, {})
        self.assertEqual((r["name"], r["name_short"], r["ip"]), ("Stockholm", "Stockholm", "v4"))


if __name__ == "__main__":
    unittest.main()
