"""3.3.7.17 Ш9 — сторож «замолчал» (k3/handoff/SPEC-IP2-2026-11-03.md §4.2, Р-21–Р-23, Р-26, Р-29, Р-35).

Что проверяется:
* вердикт (``edge.verdict``, часы подменой) — сценарии goAmnezia pro ``tests/test_edgeips_dryrun.sh`` §4 один в один:
  тёмный адрес, «в это время обычно молчит», одно совпадение, блок дольше суток, тихо у всех (и NC6-10), разрыв
  наблюдения (и строка-разрыв учёта), «ни разу не принимал», время суток (конец дня, ушли раньше, блок с ночи, будни,
  через день, праздник неделю назад, суббота третьей недели, праздник в прошлый понедельник); Kaskad — «мало данных»
  (< 7 дней истории, < 2 устройств);
* круг (``edge.round`` на state и кэше FilesCase: A — адрес для устройств, B — по миксу у «Мамы», 2 устройства):
  ``dark`` — только на переходе из ``ok`` (Р-35), одно событие, напоминание раз в сутки; трафик — ``addr_back``
  ``traffic``, адрес убран до кнопки (В3); **REV С-1:** «Вернуть» → 30 кругов тишины → не убран и выдаётся; «Вернуть»
  между чтением и записью круга → после круга не убран; «Микс → Один» → за 48 ч ни одного ``addr_dark``; после
  отсрочки без ``ok`` — не ``dark``; адрес для устройств не убирается (``addr_dark_host``); выдача не пустеет; state,
  ``in``, ``reissue.json``, ``issued.json`` не меняются; узел с одним адресом семейства — ни файла, ни выдачи иной;
  семейства порознь;
* **REV З-4:** закрепление на убранном — ``pin_of`` ``why: "dark"``, ``addr_fallbacks == []``, строка ``n:2`` — ``dark``;
  **REV З-5:** файл на B, B убран — пометок нет, ``drop_dark`` туда и обратно — ``reissue == []``; файл, выданный пока
  B убран, — «Вернуть» спрашивает (409 ``confirm``);
* маршруты ``PUT …/back`` (``dry``, ``ver``, ``not_dark``) и ``PUT …/give {drop_dark}`` (один — 200, П-5), CLI ``gw
  addresses back`` / ``give --drop-dark``, MCP ``gateway_addresses_back``;
* слова RU/EN (n = 1, 2, 5, 21), ``FEED_KINDS`` ↔ ``EV_LOOK`` ↔ бот, переключатель ``addr_dark``;
* файлы: ``edge.json`` 0600, ссылка вместо файла не читается и не пишется насквозь; ``edge_ips.csv`` — шапка, разрыв,
  «из России», срок.

Адреса документации (192.0.2.0/24) публичные подменой ``is_public4`` (как tests/test_3317_give.py)."""

import contextlib
import io
import json
import os
import stat
import threading
import time
import unittest
from unittest import mock

from kaskad import state
from kaskad.errors import ConflictError, KaskadError
from kaskad.gw import addresses as A
from kaskad.gw import edge, give, issued, live, mip, model
from tests.test_3317_files import FilesCase, ON_A, ON_B
from tests.test_3317_give import HA, HB, X6, Y6, cache
from tests.test_3317_sub_addr import AddrCase, U2

STEP = edge.TICK
DAY0 = 20000 * 86400                          # a midnight UTC: the clock of the scenes of the time of day
QA, QB = "192.0.2.110", "192.0.2.120"         # the pure verdicts: two addresses of one family


# ── вердикт: сценарии goAmnezia (tests/test_edgeips_dryrun.sh §4) ──────────────────────────────────────────────

def gen_history(scenario, now):
    """Eight days every 2 minutes, the last tick 2 minutes ago (gen_history of goAmnezia) -> ({ip: rows}, the start of
    the silence of A)."""
    total = 8 * 720

    def ts(k):
        t = now - (k + 1) * STEP
        if scenario == "gap" and k >= 2:
            t -= 36000                        # ten hours without observation between k = 2 and k = 1
        return t

    def live_a(k):
        if scenario in ("dark", "quiet_all", "gap", "brk"):
            return k >= 10
        if scenario == "long_block":
            return k >= 900
        if scenario == "quiet_usual":
            return 10 <= k < 70
        if scenario == "oneday":
            return 10 <= k < 70 or 720 <= k <= 740
        if scenario == "never_live":
            return False
        if scenario in ("short_all", "short_one"):
            return k >= 3
        return True

    def live_b(k):
        if scenario == "short_all":
            return k >= 12
        return k >= 10 if scenario == "quiet_all" else True
    ra, rb, s_a = [], [], 0
    for k in range(total - 1, -1, -1):
        t = ts(k)
        if live_a(k):
            s_a = 0
        elif s_a == 0:
            s_a = t
        ra.append((t, 30 if live_a(k) else 0, scenario == "brk" and k == 1))
        rb.append((t, 30 if live_b(k) else 0))
    return {QA: ra, QB: rb}, s_a


def gen_days(last, days, a, b=lambda d, m: True):
    """From the midnight of the oldest day (d = 0) to ``last`` (today, d = days − 1); ``a``/``b`` (d, minute of the
    day) — live? -> ({ip: rows}, the start of the last silence of A)."""
    start = DAY0 - (days - 1) * 86400
    ra, rb, s_a, t = [], [], 0, start
    while t <= last:
        d, m = (t - start) // 86400, (t - start) % 86400 // 60
        la = a(d, m)
        if la:
            s_a = 0
        elif s_a == 0:
            s_a = t
        ra.append((t, 30 if la else 0))
        rb.append((t, 30 if b(d, m) else 0))
        t += STEP
    return {QA: ra, QB: rb}, s_a


def at_min(m):
    return DAY0 + m * 60


class VerdictTest(unittest.TestCase):
    NOW = DAY0 + 15 * 3600

    def run_(self, scenario, devs=None):
        hist, s_a = gen_history(scenario, self.NOW)
        return edge.verdict(hist, self.NOW, devs or {QA: 2, QB: 2}), s_a

    def scene(self, minute, days, a, devs=None):
        hist, s_a = gen_days(at_min(minute), days, a)
        return edge.verdict(hist, at_min(minute), devs or {QA: 2, QB: 2})[QA], s_a

    def test_dark_and_its_start(self):
        got, s_a = self.run_("dark")
        self.assertEqual((got[QA]["v"], got[QB]["v"]), ("dark", "ok"))
        self.assertEqual(got[QA]["since"], s_a)
        self.assertEqual(got[QA]["live"], s_a - STEP)                       # the last live tick, before the silence

    def test_the_goamnezia_scenarios(self):
        for scenario, a, b in (("quiet_usual", "quiet", "ok"),           # in past days A was silent at this time
                               ("oneday", "quiet", "ok"),                # only yesterday of seven: a coincidence
                               ("quiet_all", "quiet-all", "quiet-all"),  # both silent
                               ("gap", "ok", "ok"),                      # 10 h unobserved: the silence after it only
                               ("brk", "ok", "ok"),                      # the break of Ш8 (full apply): the same
                               ("never_live", "quiet", "ok"),            # never took a packet: no false «back»
                               ("short_all", "quiet-all", "quiet-all"),  # NC6-10: both silent — one verdict
                               ("short_one", "ok", "ok")):               # A silent 6 min, B takes: still ok
            got, _ = self.run_(scenario)
            self.assertEqual((got[QA]["v"], got[QB]["v"]), (a, b), scenario)

    def test_a_block_longer_than_a_day_stays_dark(self):
        got, s_a = self.run_("long_block")
        self.assertEqual((got[QA]["v"], got[QA]["since"]), ("dark", s_a))

    def test_few_data(self):
        got, _ = self.run_("dark", devs={QA: 1, QB: 2})
        self.assertEqual(got[QA]["v"], "few")                              # one device: a day off looks the same
        got, _ = self.run_("dark", devs={QA: 0, QB: 2})
        self.assertEqual(got[QA]["v"], "unused")
        got, _ = self.scene(724, 3, lambda d, m: (d < 2 and 540 <= m < 1320) or (d == 2 and 540 <= m < 660))
        self.assertEqual(got["v"], "few")                                  # goAmnezia: dark; < 7 days — learns (Р-26)
        got, _ = self.scene(724, 2, lambda d, m: (d == 0 and 540 <= m < 1320) or (d == 1 and 540 <= m < 700))
        self.assertEqual(got["v"], "quiet")                                # one past day: not a habit

    def test_the_time_of_day(self):
        cases = (
            (1340, 8, lambda d, m: 540 <= m < 1320, "quiet"),              # 22:20 — the end of a usual day
            (1280, 8, lambda d, m: 540 <= m < (1260 if d == 7 else 1320), "quiet"),   # left an hour early
            (550, 8, lambda d, m: d < 7 and 540 <= m < 1310, "quiet"),     # blocked since the night: 09:10 — not yet
            (660, 8, lambda d, m: d < 7 and 540 <= m < 1310, "dark"),      # 11:00 — usually busy
            (630, 8, lambda d, m: d in (2, 3, 4, 5, 6) and 540 <= m < 1080, "quiet"),   # Saturday after weekdays
            (630, 10, lambda d, m: d in (2, 3, 4, 5, 6) and 540 <= m < 1080, "dark"),   # Monday, blocked since Friday
            (720, 8, lambda d, m: d % 2 == 0 and 540 <= m < 1320, "quiet"),             # every other day
            (680, 16, lambda d, m: 540 <= m < 1320 and d != 8 and not (d == 15 and m >= 660), "dark"),  # a holiday
            (630, 16, lambda d, m: d % 7 in (3, 4, 5, 6, 0) and 540 <= m < 1080, "quiet"),              # Saturday ×3
            (660, 17, lambda d, m: d % 7 in (1, 2, 3, 4, 5) and 540 <= m < 1080 and d not in (8, 16)
             and not (d == 15 and m >= 660), "dark"))                     # a holiday last Monday, Tuesday — dark
        for minute, days, a, want in cases:
            got, s_a = self.scene(minute, days, a)
            self.assertEqual(got["v"], want, (minute, days))
            if want == "dark":
                self.assertEqual(got["since"], s_a, (minute, days))        # «молчит с» — e.g. last evening

    def test_families_are_judged_apart(self):
        """The caller gives one family: IPv6 live does not make an IPv4 silence «quiet-all»→ and back (Р-29)."""
        hist, _ = gen_history("quiet_all", self.NOW)
        self.assertEqual(edge.verdict(hist, self.NOW, {QA: 2, QB: 2})[QA]["v"], "quiet-all")


# ── круг сборщика ─────────────────────────────────────────────────────────────────────────────────────────────

class GuardCase(FilesCase):
    """FilesCase (A — the address for devices, B — «Мама» by the mix: 2 devices) + 8 days of history, both live."""

    T = DAY0 + 12 * 3600

    def setUp(self):
        super().setUp()
        edge.MEM.reset()
        edge._CACHE.clear()
        self.addCleanup(edge.MEM.reset)
        self.addCleanup(edge._CACHE.clear)
        self.m = A.load_cache()
        self.t = self.T
        self.history(lambda k: True, lambda k: True)

    def history(self, live_a, live_b, days=8):
        rows = [edge.HEADER]
        for k in range(days * 720, 0, -1):
            t = self.t - k * STEP + STEP
            rows.append("%d,%s,4,%d,0," % (t - STEP, HA, 30 if live_a(k) else 0))
            rows.append("%d,%s,4,%d,0," % (t - STEP, HB, 30 if live_b(k) else 0))
        os.makedirs(os.path.dirname(edge.hist_path()), exist_ok=True)
        with open(edge.hist_path(), "w", encoding="utf-8") as f:
            f.write("\n".join(rows) + "\n")
        edge.MEM.reset()
        self.assertEqual(edge.load_history(None, self.t), days * 720 * 2)

    def sums(self, a, b, gap=False):
        return dict((ip, {"fam": 4, "pk": v, "by": v * 100, "pk_ru": None, "gap": gap}) for ip, v in ((HA, a), (HB, b)))

    def tick(self, a=30, b=30, gap=False):
        self.t += STEP
        return edge.round(state.load(), self.m, self.sums(a, b, gap), self.t)

    def ticks(self, n, a=30, b=30):
        out = []
        for _ in range(n):
            out += self.tick(a, b)
        return out

    def given(self):
        return [e["ip"] for e in give.pool(state.load(), self.m)["v4"]]

    def doc(self):
        return edge.load_doc()

    def edit_doc(self, fn):
        d = edge.load_doc()
        fn(d)
        edge._save(d)

    def files_now(self):
        """Every device × protocol issued (``mark``) on the address the giving gives it now: no file waits."""
        for d in model.devices(state.load()):
            for kind in d.get("access") or []:
                self.issue(d["id"], kind, mark=True)
        self.assertEqual(issued.host_marks(state.load(), self.m), {})

    def go_dark(self):
        self.assertEqual(self.ticks(3), [])
        evs = self.ticks(9, b=0)
        self.assertEqual(evs, [])                                          # 18 min of silence: not yet
        evs = self.tick(b=0)
        self.assertEqual([e["kind"] for e in evs], ["addr_dark"])
        self.assertNotIn(HB, self.given())
        return evs[0]


def kinds(evs):
    return [e["kind"] for e in evs]


class RoundTest(GuardCase):
    def test_dark_on_the_way_from_ok(self):
        ev = self.go_dark()
        self.assertEqual((ev["n"], ev["ip"], ev["fam"], ev["devs"], ev["files"], ev["reminder"]),
                         (2, HB, 4, 2, 0, False))
        self.assertEqual((ev["since"], ev["min"]), (self.t - 9 * STEP, 18))
        self.assertEqual(self.given(), [HA])                               # never empty: the address for devices
        self.assertEqual([e["ip"] for e in give.pool(state.load(), self.m, auto=False)["v4"]], [HA, HB])
        el = next(e for e in give.items_of(state.load(), self.m) if e["ip"] == HB)
        self.assertEqual((el["acts"], el["why"]), (False, "dark"))
        self.assertEqual(self.ticks(5, b=0), [])                           # once
        self.edit_doc(lambda d: d["told"].update({HB: d["told"][HB] - edge.REMIND}))
        evs = self.tick(b=0)
        self.assertEqual((kinds(evs), evs[0]["reminder"]), (["addr_dark"], True))   # a day later — a reminder
        perm = stat.S_IMODE(os.stat(edge.path()).st_mode)
        self.assertEqual(perm, 0o600)

    def test_no_dark_when_the_silence_began_unseen(self):
        """Р-35: the silence was there before the guard saw the address work (no ``ok_at``) — never ``dark``; once it
        works, a new silence is."""
        self.history(lambda k: True, lambda k: k > 15)                     # B silent for the last 30 min
        self.assertEqual(self.ticks(20, b=0), [])
        self.assertIn(HB, self.given())
        self.assertNotIn(HB, self.doc()["dark"])
        self.assertEqual(self.tick(), [])                                  # it works: ok_at
        self.assertEqual(kinds(self.ticks(10, b=0)), ["addr_dark"])

    def test_traffic_says_back_but_the_button_returns(self):
        """В3: scanners or anyone — three live ticks are «снова принимает», the address stays out until «Вернуть»."""
        self.go_dark()
        self.assertEqual(self.ticks(2), [])
        evs = self.tick()
        self.assertEqual((kinds(evs), evs[0]["by"]), (["addr_back"], "traffic"))
        self.assertNotIn(HB, self.given())
        self.assertEqual(self.ticks(5), [])                                # once
        res = edge.back(None, HB, yes=True, now=self.t)
        self.assertEqual((res["ok"], res["ip"], res["n"]), (True, HB, 2))
        self.assertIn(HB, self.given())
        evs = self.tick()
        self.assertEqual((kinds(evs), evs[0]["by"]), (["addr_back"], "button"))

    def test_back_holds_through_the_silence(self):
        """REV С-1: «Вернуть» → 30 rounds of silence → not taken out, given; the delay ends without ``ok`` — still not."""
        self.go_dark()
        edge.back(None, HB, yes=True, now=self.t)
        q = self.doc()["quiet_until"][HB]
        self.assertEqual((q["until"] - q["at"], q["users"]), (edge.QUIET_S, ["u-00000001"]))
        self.assertNotIn(HB, self.doc()["ok_at"])
        evs = self.ticks(30, b=0)
        self.assertEqual(kinds(evs), ["addr_back"])                        # the button's own, nothing dark
        self.assertIn(HB, self.given())
        self.t += edge.QUIET_S
        evs = self.ticks(30, b=0)                                          # the delay over, no ok in between
        self.assertEqual(evs, [])
        self.assertIn(HB, self.given())
        self.assertNotIn(HB, self.doc()["quiet_until"])

    def test_the_fetch_of_everyone_ends_the_delay(self):
        from kaskad.gw import subseen
        self.go_dark()
        edge.back(None, HB, yes=True, now=self.t)
        self.tick(b=0)
        self.assertIn(HB, self.doc()["quiet_until"])
        subseen.record("u-00000001", [2], True, now=self.t + 60)            # «Мама» fetched the new body
        self.tick(b=0)
        self.assertNotIn(HB, self.doc()["quiet_until"])
        self.assertEqual(self.ticks(15, b=0), [])                          # no ok since: not dark (Р-35)
        self.assertEqual(self.tick(), [])
        self.assertEqual(kinds(self.ticks(10, b=0)), ["addr_dark"])

    def test_back_between_the_read_and_the_write_of_a_round(self):
        """REV С-1 п. 2: «Вернуть» while a round holds ``edge.json`` read — it waits for the lock and wins."""
        self.go_dark()
        started, ready, go = threading.Event(), threading.Event(), threading.Event()
        real_load, real_share = edge.load_doc, edge.share

        def slow_load():
            d = real_load()
            if threading.current_thread().name == "round":
                started.set()
                go.wait(10)
            return d

        def share(*a, **kw):
            out = real_share(*a, **kw)
            if threading.current_thread().name == "back":
                ready.set()                                                # right before its lock
            return out
        res = {}
        with mock.patch.object(edge, "load_doc", slow_load), mock.patch.object(edge, "share", share):
            t1 = threading.Thread(target=lambda: res.setdefault("round", self.tick(b=0)), name="round")
            t1.start()
            self.assertTrue(started.wait(10))
            t2 = threading.Thread(target=lambda: res.setdefault("back", edge.back(None, HB, yes=True, now=self.t)), name="back")
            t2.start()
            self.assertTrue(ready.wait(10))
            time.sleep(0.2)
            go.set()
            t1.join(10)
            t2.join(10)
        self.assertTrue(res["back"]["ok"])
        self.assertNotIn(HB, self.doc()["dark"])
        self.assertEqual(kinds(self.tick(b=0)), ["addr_back"])
        self.assertIn(HB, self.given())

    def test_mix_to_one_no_dark_for_48_hours(self):
        self.assertEqual(self.ticks(3), [])
        self.addr(give={"mode": "one", "items": [{"ip": HA, "n": 1}, {"ip": HB, "n": 2}]})
        evs = self.ticks(20, b=0)                                          # the subscriptions leave B
        q = self.doc()["quiet_until"][HB]
        self.assertEqual(q["users"], ["u-00000001"])                       # who left it
        self.t += 40 * 3600
        evs += self.ticks(30, b=0)
        self.t += 7 * 3600
        evs += self.ticks(30, b=0)
        self.assertEqual([e for e in evs if e["kind"] in ("addr_dark", "addr_dark_host")], [])

    def test_an_added_address_delays_the_one_left(self):
        """Р-35: a third address — «Мама» goes over to it (HRW), B keeps its devices' files only — B is not judged 48 h."""
        hc = "192.0.2.154"                                                 # HRW: u-00000001 takes it, u-00000002 not
        self.assertEqual(self.ticks(3), [])
        A.save_cache(cache(v4=(HA, HB, hc), route=HA))
        self.m = A.load_cache()
        self.addr(give={"mode": "mix", "items": [{"ip": HA, "n": 1}, {"ip": HB, "n": 2}, {"ip": hc, "n": 3}]})
        self.assertEqual(give.user4(give.pool(state.load(), self.m), "mix", "u-00000001")["ip"], hc)
        evs = self.ticks(20, b=0)
        self.assertEqual(self.doc()["quiet_until"][HB]["users"], ["u-00000001"])
        self.assertEqual(kinds(evs), [])
        self.assertIn(HB, self.given())

    def test_a_fall_of_the_share_delays_and_after_it_needs_ok(self):
        """Р-35: the share of B fell ≥ 20 % (here 10 → 2) — not judged 48 h; then not dark without ``ok``."""
        self.assertEqual(self.ticks(3), [])
        self.edit_doc(lambda d: d["share"].update({HB: 10}))
        edge.MEM.who = None                                                # who left — not known: the whole 48 h
        self.assertEqual(self.ticks(25, b=0), [])
        self.assertIsNone(self.doc()["quiet_until"][HB]["users"])
        self.t += edge.QUIET_S
        self.assertEqual(self.ticks(25, b=0), [])
        self.assertNotIn(HB, self.doc()["quiet_until"])
        self.assertEqual(self.tick(), [])
        self.assertEqual(kinds(self.ticks(10, b=0)), ["addr_dark"])

    def test_drop_off_tells_and_keeps_it_given(self):
        """«Убирать замолчавшие» off: the guard judges and tells (``kept``), the address stays given."""
        from kaskad.i18n import tr
        self.addr(give={"mode": "mix", "items": [{"ip": HA, "n": 1}, {"ip": HB, "n": 2}], "drop_dark": {"on": False}})
        self.assertEqual(self.ticks(3), [])
        evs = self.ticks(10, b=0)
        self.assertEqual([(e["kind"], e["kept"]) for e in evs], [("addr_dark", True)])
        self.assertEqual(self.given(), [HA, HB])
        self.assertIn(HB, edge.dark())
        for lang, kept, out in (("ru", "В выдаче остаётся", "убран из выдачи"),
                                ("en", "It stays in the hand-out", "taken out of the hand-out")):
            text = edge.said("addr_dark", evs[0], lang)
            self.assertIn(kept, text)
            self.assertNotIn(out, text)
        evs = self.ticks(3)
        self.assertEqual([(e["kind"], e["by"], e["kept"]) for e in evs], [("addr_back", "traffic", True)])
        self.assertEqual(edge.said("addr_back", evs[0], "ru"), tr("gw_edge.event.back_traffic_kept", "ru",
                                                                   num=tr("gw_edge.num", "ru", n=2), ip=HB))

    def test_the_address_for_devices_is_never_taken_out(self):
        """Р-22: A silent — ``addr_dark_host`` once a day, A stays given."""
        self.assertEqual(self.ticks(3), [])
        evs = self.ticks(12, a=0)
        self.assertEqual(kinds(evs), ["addr_dark_host"])
        self.assertEqual((evs[0]["ip"], evs[0]["devs"]), (HA, 3))
        self.assertEqual(edge.dark(), {})
        self.assertEqual(self.given(), [HA, HB])
        self.assertEqual(self.ticks(5, a=0), [])
        self.edit_doc(lambda d: d["told"].update({HA: d["told"][HA] - edge.REMIND}))
        self.assertEqual(kinds(self.tick(a=0)), ["addr_dark_host"])

    def test_a_dark_address_made_the_address_for_devices_is_forgotten(self):
        """Р-22: B taken out, then made the address for devices — the guard forgets it; A for devices again — B given."""
        self.go_dark()
        self.edit(lambda g: g.update(host=HB))
        self.tick()
        self.assertNotIn(HB, self.doc()["dark"])
        self.edit(lambda g: g.update(host=HA))
        self.tick()
        self.assertEqual(self.given(), [HA, HB])

    def test_a_taken_address_not_given_is_counted_not_judged(self):
        """An address of the family taken but not given (C in the counters, not in the giving) — in the family, never
        judged or written; B goes dark as without it."""
        hc = "192.0.2.154"
        evs = []
        for k in range(13):
            self.t += STEP
            s = self.sums(30, 30 if k < 3 else 0)
            s[hc] = {"fam": 4, "pk": 0, "by": 0, "pk_ru": None, "gap": False}
            evs += edge.round(state.load(), self.m, s, self.t)
        self.assertEqual([(e["kind"], e["ip"]) for e in evs], [("addr_dark", HB)])
        d = self.doc()
        self.assertFalse([k for k in edge._SECTIONS if hc in d[k]])

    def test_nobody_on_a_dark_address_the_alarm_goes(self):
        """goAmnezia ``unused``: B out, «Мама» switched off — nobody on B: the alarm goes silently at once (the delay of
        the fall of the share does not hold it), B given again."""
        self.go_dark()
        self.edit(lambda g: next(u for u in g["users"] if u["id"] == "u-00000001").update(enabled=False))
        self.assertEqual(self.tick(b=0), [])
        self.assertNotIn(HB, self.doc()["dark"])
        self.assertEqual(self.given(), [HA, HB])

    def test_the_guard_writes_only_its_file(self):
        before = json.dumps(state.load(), sort_keys=True)
        var = os.path.dirname(edge.path())
        files = set(os.listdir(var))
        self.go_dark()
        edge.back(None, HB, yes=True, now=self.t)
        self.ticks(3)
        self.assertEqual(json.dumps(state.load(), sort_keys=True), before)       # state, in, in6: as they were
        self.assertEqual(set(os.listdir(var)) - files, {edge.NAME})
        self.assertFalse(os.path.exists(issued.path()))
        from kaskad.gw import reissue
        self.assertFalse(os.path.exists(reissue.path()))

    def test_one_address_of_a_family_no_guard(self):
        """Р-29: one IPv4 and one IPv6 — no verdict, no file; the giving byte for byte."""
        before = give.pool(state.load(), self.m)
        sums = {HA: {"fam": 4, "pk": 0, "by": 0, "pk_ru": None, "gap": False},
                X6: {"fam": 6, "pk": 30, "by": 1, "pk_ru": None, "gap": False}}
        for _ in range(20):
            self.t += STEP
            self.assertEqual(edge.round(state.load(), self.m, sums, self.t), [])
        self.assertFalse(os.path.exists(edge.path()))
        self.assertEqual(give.pool(state.load(), self.m), before)
        self.assertNotIn("dark", before)

    def test_families_apart_in_a_round(self):
        """IPv4 both silent, two IPv6 alive — the IPv4 silence is «тихо у всех» of its family: no dark."""
        self.assertEqual(self.ticks(3), [])
        for _ in range(15):
            self.t += STEP
            s = self.sums(0, 0)
            s.update(dict((ip, {"fam": 6, "pk": 30, "by": 1, "pk_ru": None, "gap": False}) for ip in (X6, Y6)))
            self.assertEqual(edge.round(state.load(), self.m, s, self.t), [])

    def test_russia_counter_rules_when_there(self):
        """Р-26: with the lists ``pk_ru`` is judged — scanners (``pk``) do not keep a blocked address «ok»."""
        self.assertEqual(self.ticks(3), [])
        evs = []
        for _ in range(10):
            self.t += STEP
            s = self.sums(30, 30)
            s[HA]["pk_ru"], s[HB]["pk_ru"] = 30, 0
            evs += edge.round(state.load(), self.m, s, self.t)
        self.assertEqual(kinds(evs), ["addr_dark"])

    def test_a_failure_is_a_line_not_a_crash(self):
        with mock.patch.object(edge, "share", mock.Mock(side_effect=RuntimeError("x"))):
            self.assertEqual(self.tick(), [])


# ── REV-3317-IP2-Sh9: память при пропаже из кэша, эпизоды мигания, пол IPv6 ─────────────────────────────────

class RevSh9Test(GuardCase):
    def cache_v4(self, *ips):
        A.save_cache(cache(v4=ips, route=HA))
        self.m = A.load_cache()

    def test_c1_out_of_the_cache_for_a_round_it_stays_out(self):
        """REV С-1 (R1): B out, the cache loses B for one round (mip.watch: «адрес пропал») — B stays out and silent:
        no event; a day later — one reminder."""
        self.go_dark()
        self.cache_v4(HA)
        self.assertEqual(self.tick(b=0), [])
        self.assertIn(HB, self.doc()["dark"])
        self.assertIn(HB, self.doc()["told"])
        self.cache_v4(HA, HB)
        self.assertEqual(self.ticks(60, b=0), [])
        self.assertIn(HB, edge.dark())
        self.assertNotIn(HB, self.given())
        self.edit_doc(lambda d: d["told"].update({HB: d["told"][HB] - edge.REMIND}))
        evs = self.ticks(5, b=0)
        self.assertEqual((kinds(evs), evs[0]["reminder"]), (["addr_dark"], True))

    def test_c1_no_cache_forgets_nothing(self):
        """REV С-1 (R1b): a round without the cache (``m`` None) — the memory as it was, B stays out."""
        self.go_dark()
        before = self.doc()
        self.t += STEP
        self.assertEqual(edge.round(state.load(), None, self.sums(30, 0), self.t), [])
        after = self.doc()
        before["ok_at"].pop(HA)
        after["ok_at"].pop(HA)                                              # the host is judged: it works
        self.assertEqual(after, before)
        self.assertEqual(self.ticks(5, b=0), [])
        self.assertNotIn(HB, self.given())

    def test_c1_deleted_from_the_record_is_forgotten(self):
        self.go_dark()
        self.addr(give={"mode": "mix", "items": [{"ip": HA, "n": 1}]})
        self.tick(b=0)
        d = self.doc()
        self.assertFalse([k for k in edge._SECTIONS if HB in d[k]])

    def test_c1_out_of_the_giving_then_back_must_work_first(self):
        """Not dark, out of the giving for a round: its memory stays (share, seen), but back it must work before a
        silence is dark (Р-35: the subscriptions may have left it meanwhile)."""
        self.assertEqual(self.ticks(3), [])
        self.cache_v4(HA)
        self.tick(b=0)
        d = self.doc()
        self.assertEqual((HB in d["ok_at"], d["share"].get(HB), HB in d["seen"]), (False, 2, True))
        self.cache_v4(HA, HB)
        self.assertEqual(self.ticks(15, b=0), [])
        self.assertIn(HB, self.given())
        self.assertEqual(self.tick(), [])
        self.assertEqual(kinds(self.ticks(10, b=0)), ["addr_dark"])

    def test_c2_flapping_one_back_per_episode(self):
        """REV С-2 (R2): B out, then it flaps (3 live, 11 silent) ten times within a day — one «снова принимает»."""
        self.go_dark()
        evs = []
        for _ in range(10):
            evs += self.ticks(3)
            evs += self.ticks(11, b=0)
        self.assertEqual(kinds(evs), ["addr_back"])

    def test_c2_the_goamnezia_episodes(self):
        """goAmnezia ``test_edgeips_dryrun.sh``: dark again within a day of the alarm — no message, the episode kept
        untold; it lasts longer than a day — told; «снова принимает» only of an episode told."""
        self.go_dark()
        evs = self.ticks(3)
        self.assertEqual((kinds(evs), evs[0]["by"]), (["addr_back"], "traffic"))
        self.assertEqual(self.ticks(11, b=0), [])
        e = self.doc()["dark"][HB]
        self.assertEqual((e["live"], e["ann"], e["since"]), (False, False, self.t - 10 * STEP))
        self.assertEqual(self.ticks(3), [])                                # untold: no «снова принимает»
        self.assertEqual(self.ticks(11, b=0), [])
        self.edit_doc(lambda d: d["told"].update({HB: d["told"][HB] - edge.REMIND}))
        evs = self.tick(b=0)
        self.assertEqual(kinds(evs), ["addr_dark"])
        self.assertEqual(evs[0]["min"], 22)                                 # the silence of this episode
        self.assertTrue(self.doc()["dark"][HB]["ann"])
        self.assertEqual(kinds(self.ticks(3)), ["addr_back"])

    def test_z1_the_last_ipv6_given_stays(self):
        """REV З-1: X6, Y6 given, Z6 taken not given with packets; X6 and Y6 silent from ok — one IPv6 stays given,
        told once a day «остаётся: последний IPv6»."""
        A.save_cache(cache(v4=(HA, HB), v6=(X6, Y6), route=HA))
        self.m = A.load_cache()
        self.addr(give={"mode": "mix", "items": [{"ip": HA, "n": 1}, {"ip": HB, "n": 2}, {"ip": X6, "n": 3},
                                                 {"ip": Y6, "n": 4}]})
        z6 = "2001:db8:30::a3f"
        rows = [edge.HEADER]
        for k in range(8 * 720, 0, -1):
            rows += ["%d,%s,%d,30,0," % (self.t - k * STEP, ip, give.fam(ip)) for ip in (HA, HB, X6, Y6, z6)]
        with open(edge.hist_path(), "w", encoding="utf-8") as f:
            f.write("\n".join(rows) + "\n")
        edge.MEM.reset()
        on = {HA: {"d1", "d2"}, HB: {"d3", "d4"}, X6: {"d1", "d3"}, Y6: {"d2", "d4"}}
        who = dict((ip, {"u-00000001"}) for ip in on)

        def run(n, x=30, y=30):
            out = []
            for _ in range(n):
                self.t += STEP
                s = self.sums(30, 30)
                s.update(dict((ip, {"fam": 6, "pk": v, "by": v, "pk_ru": None, "gap": False})
                              for ip, v in ((X6, x), (Y6, y), (z6, 30))))
                out += edge.round(state.load(), self.m, s, self.t)
            return out
        with mock.patch.object(edge, "share", lambda *a, **kw: (on, who, {})):          # Ш10: + by the subscription
            self.assertEqual(run(3), [])
            evs = run(10, 0, 0)
            self.assertEqual(sorted(kinds(evs)), ["addr_dark", "addr_dark"])
            v6 = [e["ip"] for e in give.pool(state.load(), self.m)["v6"]]
            self.assertEqual(len(v6), 1)
            ev = next(e for e in evs if e["ip"] == v6[0])
            self.assertEqual((ev["kept"], ev["last6"]), (True, True))
            self.assertIn("последний выдаваемый IPv6", edge.said("addr_dark", ev, "ru"))
            self.assertIn("last IPv6", edge.said("addr_dark", ev, "en"))
            self.assertEqual(list(edge.dark()), [x for x in (X6, Y6) if x not in v6])
            self.assertEqual(run(5, 0, 0), [])                             # once a day

    def test_p1_the_share_fell_the_same_users_the_whole_48_hours(self):
        """REV П-1: the share fell, nobody left (the same users, fewer devices) — the delay holds 48 h."""
        self.assertEqual(self.ticks(3), [])
        self.edit_doc(lambda d: d["share"].update({HB: 10}))
        self.tick(b=0)
        self.assertEqual(self.doc()["quiet_until"][HB]["users"], [])
        self.assertEqual(self.ticks(25, b=0), [])
        self.assertIn(HB, self.doc()["quiet_until"])
        self.t += edge.QUIET_S
        self.tick(b=0)
        self.assertNotIn(HB, self.doc()["quiet_until"])

    def test_p2_the_cache_of_the_file_is_one_value(self):
        self.go_dark()
        self.assertIn(HB, edge.dark())
        self.assertEqual(set(edge._CACHE), {"v"})


# ── REV З-4, З-5: закрепления, пометки, «Вернуть» с файлами ─────────────────────────────────────────────────

class MarksTest(GuardCase):
    def test_a_pin_on_a_dark_address(self):
        """REV З-4: ``why`` "dark", not ``pin_off`` — no push «закреплённый адрес не выдаётся», no journal line."""
        from kaskad.bot import monitor
        from kaskad.panel import userpage
        self.edit(lambda g: next(d for d in g["devices"] if d["id"] == ON_B).update(cfg={"addr": {"pin": "n:2"}}))
        self.go_dark()
        st = state.load()
        d = model.find_device(st, ON_B)
        self.assertEqual(give.pin_of(st, self.m, d)["why"], "dark")
        self.assertEqual(monitor.addr_fallbacks(st, self.m), [])
        self.assertEqual(give.endpoint(st, self.m, d, "wg")["ip"], HA)
        self.assertEqual(give.lines(st, self.m, d, "n:2", "wg")[0][1], "dark")
        self.assertIn("2", userpage._why_text("dark", n=2))
        with mock.patch.object(userpage, "_say_fallback") as said:
            b = userpage._Build(None, st, self.m)
            self.assertEqual(userpage._reason(b, d, "wg", "n:2", "dark"), ("dark", 2))
            self.assertEqual(userpage._reason(b, d, "wg", "main", "dark"), ("dark", 2))
        said.assert_not_called()

    def test_files_on_the_dark_address_are_not_marked(self):
        """REV З-5 (Р-23): the file on B, B out — no mark; «Убирать замолчавшие» off and on — ``reissue == []``."""
        self.files_now()
        self.assertEqual(issued.of(state.load(), ON_B, "wg")["ip"], HB)
        self.go_dark()
        st = state.load()
        self.assertEqual(issued.host_marks(st, self.m), {})
        self.assertEqual(self.waiting(), {})
        off = edge.set_drop(None, False, dry=True)
        self.assertEqual(off["changes"]["reissue"], [])
        edge.set_drop(None, False)
        self.assertEqual(state.load()["gateway"]["addresses"]["give"]["drop_dark"], {"on": False})
        self.assertIn(HB, self.given())                                    # off: the guard only tells
        self.assertEqual(edge.set_drop(None, True, dry=True)["changes"]["reissue"], [])
        edge.set_drop(None, True)
        self.assertNotIn("drop_dark", state.load()["gateway"]["addresses"]["give"])
        self.assertEqual(issued.host_marks(state.load(), self.m), {})
        self.assertNotIn(HB, self.given())

    def test_a_change_of_the_mode_while_out_marks_the_file_on_it(self):
        """Р-23: the file on B, B out, «Микс → Один» — now the file waits (B is not given without the guard either)."""
        self.files_now()
        self.go_dark()
        d = mip.set_give(self.w.runner, mode="one", dry=True)
        self.assertIn(ON_B, [r["device"]["id"] for r in d["changes"]["reissue"]])

    def test_back_asks_when_a_file_was_issued_while_out(self):
        self.files_now()
        self.go_dark()
        self.issue(ON_B, "wg", mark=True)                                  # while B is out: the file on A
        self.assertEqual(issued.of(state.load(), ON_B, "wg")["ip"], HA)
        d = edge.back(None, HB, dry=True)
        self.assertTrue(d["dry"])
        self.assertEqual([r["device"]["id"] for r in d["changes"]["reissue"]], [ON_B])
        self.assertTrue(d["confirm"])
        self.assertIn(HB, edge.dark())                                     # a dry run writes nothing
        with self.assertRaises(ConflictError) as c:
            edge.back(None, HB)
        self.assertEqual(c.exception.data["need"], "confirm")
        self.assertIn(HB, edge.dark())
        self.assertTrue(edge.back(None, HB, yes=True, now=self.t)["ok"])
        self.assertNotIn(HB, edge.dark())

    def test_back_refusals(self):
        self.go_dark()
        with self.assertRaises(ConflictError) as c:
            edge.back(None, HA)
        self.assertEqual(c.exception.data["reason"], "not_dark")
        with self.assertRaises(KaskadError) as c:
            edge.back(None, "10.0.0.1")
        self.assertEqual(c.exception.data["field"], "ip")
        with self.assertRaises(KaskadError) as c:
            edge.back(None, HB, want_ver="0" * 12, yes=True)
        self.assertEqual(getattr(c.exception, "key", None), "object_changed")
        self.assertIn(HB, edge.dark())


class DarkRowTest(AddrCase):
    """REV З-4: a row «адрес 2» of a recipe while 2 is taken out — on the given address, the words of the guard, no line
    «строка … — адрес 2 не выдаётся» in the journal (the push ``addr_dark`` tells it once)."""

    def test_a_row_on_a_dark_address(self):
        from kaskad.i18n import tr
        base = dict(self.base(U2))
        self.edit_state(lambda st: model.find_user(st, U2).setdefault("cfg", {}).update(
            sub={"own": {"v": 1, "rows": [{"kind": "vless", "addr": "n:2"}]}}))
        edge._CACHE.clear()
        self.addCleanup(edge._CACHE.clear)
        d = edge._clean(None)
        d["dark"][HB] = {"since": 1, "at": 1, "verdict": "dark", "said": True, "live": False}
        edge._save(d)
        t = self.table(U2)
        self.assertEqual(t[0][:2], ("vless", HA))
        self.assertEqual(t[0][2], base["vless"])
        row = self.plan(U2)["devices"][0]["rows"][0]
        self.assertEqual([x["why"] for x in row["notes"]], ["dark"])
        self.assertEqual(row["notes"][0]["text"], tr("gw_edge.why.dark", n=2))
        self.links(U2)
        self.links(U2)
        self.assertNotIn("«VLESS · адрес 2»", self.journal())


# ── маршруты, CLI, MCP ───────────────────────────────────────────────────────────────────────────────────────

class RouteTest(GuardCase):
    def api(self, fn, body, query=None, ver=True):
        from kaskad.panel import api

        class Req:
            after = []

            def json(self):
                return dict(body, **({"ver": mip.addresses_ver(state.load())} if ver else {}))
        Req.listener, Req.local_ip, Req.query = "local", None, dict(query or {})
        with mock.patch.object(api, "runner", lambda: self.w.runner), mock.patch.object(api, "_changed", lambda: None):
            return json.loads(getattr(api, fn)(Req()).body)

    def refused(self, fn, body, **kw):
        from kaskad.panel import routes
        try:
            self.api(fn, body, **kw)
        except routes.HttpError as e:
            return e
        except KaskadError as e:
            return routes.core_error(e)
        self.fail("no refusal")

    def test_back_route(self):
        self.files_now()
        self.go_dark()
        got = self.api("gw_addresses_back", {"ip": HB}, query={"dry": "1"}, ver=False)
        self.assertEqual((got["ok"], got["dry"], got["changes"]["reissue"]), (True, True, []))
        self.assertIn(HB, edge.dark())
        e = self.refused("gw_addresses_back", {"ip": HB}, ver=False)
        self.assertEqual(e.status, 400)                                    # ver required
        e = self.refused("gw_addresses_back", {"ip": HA})
        self.assertEqual((e.status, (e.data or {}).get("reason")), (409, "not_dark"))
        e = self.refused("gw_addresses_back", {"ip": HB, "x": 1})
        self.assertEqual((e.status, (e.data or {}).get("field")), (400, "x"))
        got = self.api("gw_addresses_back", {"ip": HB})
        self.assertEqual((got["ok"], got["ip"], got["n"]), (True, HB, 2))
        self.assertIn(HB, self.given())

    def test_give_drop_dark_alone(self):
        """П-5: ``{drop_dark}`` alone is a body (no ``mode``/``v6`` needed); a dry run too; with ``mode`` — 400."""
        got = self.api("gw_addresses_give", {"drop_dark": False}, query={"dry": "1"}, ver=False)
        self.assertEqual((got["ok"], got["dry"]), (True, True))
        self.assertTrue(edge.drop_on(state.load()))
        got = self.api("gw_addresses_give", {"drop_dark": False})
        self.assertEqual((got["ok"], got["drop_dark"]), (True, False))
        self.assertFalse(edge.drop_on(state.load()))
        self.assertEqual(give.mode(state.load()), "mix")                   # nothing else written
        e = self.refused("gw_addresses_give", {"drop_dark": True, "mode": "one"})
        self.assertEqual((e.status, e.data["field"]), (400, "drop_dark"))
        got = self.api("gw_addresses_give", {"drop_dark": True})
        self.assertTrue(got["drop_dark"])
        self.assertTrue(edge.drop_on(state.load()))

    def test_the_page_block(self):
        self.go_dark()
        blk = give.block(state.load(), self.m)
        self.assertEqual((blk["drop_dark"], blk["dark"], blk["quiet"], blk["learn"]),
                         (True, [{"n": 2, "since": self.t - 9 * STEP}], [], {}))
        self.assertIn("noise", blk)
        row = next(r for r in blk["items"] if r["ip"] == HB)
        self.assertEqual((row["acts"], row["why"], row["users"]), (False, "dark", 0))
        edge.back(None, HB, yes=True, now=self.t)
        blk = give.block(state.load(), self.m)
        self.assertEqual(([x["n"] for x in blk["quiet"]], blk["dark"]), ([2], []))

    def run_cli(self, *argv):
        from kaskad import cli
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                rc = cli.main(list(argv))
            except SystemExit as e:
                rc = e.code
        return rc, out.getvalue(), err.getvalue()

    def test_cli(self):
        self.files_now()
        self.go_dark()
        rc, out, err = self.run_cli("gw", "addresses", "back", HB, "--dry", "--json")
        self.assertEqual(rc, 0, out + err)
        self.assertTrue(json.loads(out)["dry"])
        self.assertIn(HB, edge.dark())
        rc, out, err = self.run_cli("gw", "addresses", "back", HB, "--json")
        self.assertEqual((rc, json.loads(out)["ip"]), (0, HB), out + err)
        self.assertNotIn(HB, edge.dark())
        rc, out, err = self.run_cli("gw", "addresses", "back", HB)
        self.assertEqual(rc, 3, out + err)                                 # not taken out
        rc, out, err = self.run_cli("gw", "addresses", "give", "--drop-dark", "off", "--json")
        self.assertEqual(rc, 0, out + err)
        self.assertFalse(edge.drop_on(state.load()))
        rc, out, err = self.run_cli("gw", "addresses", "give", "--drop-dark", "on", "--mode", "one")
        self.assertEqual(rc, 2, out + err)


class McpTest(unittest.TestCase):
    def test_the_action(self):
        path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "lib", "kaskad", "mcp",
                            "actions.json")
        with open(path, encoding="utf-8") as f:
            acts = json.load(f)["actions"]
        a = acts["gateway_addresses_back"]
        self.assertEqual((a["cmd"], a["readonly"], a["destructive"]), (["gw", "addresses", "back"], False, False))
        self.assertNotIn("confirm", a)                 # nothing breaks: old settings work, ``yes`` asks for files
        self.assertEqual(sorted(a["params"]), ["dry", "ip", "yes"])
        self.assertEqual(acts["gateway_addresses_give"]["params"]["drop_dark"], {"ref": "on_off", "flag": "--drop-dark"})


# ── слова, лента, бот ───────────────────────────────────────────────────────────────────────────────────────

class WordsTest(unittest.TestCase):
    def test_the_words_ru_en(self):
        forms = {1: "устройство", 2: "устройства", 5: "устройств", 21: "устройство"}
        for n in (1, 2, 5, 21):
            for kind in edge.KINDS:
                for extra in ({}, {"reminder": True}, {"by": "button"}, {"kept": True, "last6": True}):
                    a = dict({"n": 2, "ip": HB, "fam": 4, "devs": n, "files": n, "since": 1, "min": 75}, **extra)
                    for lang in ("ru", "en"):
                        text = edge.said(kind, a, lang)
                        self.assertTrue(text and "{" not in text and "}" not in text, (kind, lang, text))
                        if kind != "addr_back":
                            self.assertIn(str(n), text)
                    if kind == "addr_dark" and not extra:
                        self.assertIn("%d %s" % (n, forms[n]), edge.said(kind, a, "ru"))
                        self.assertIn("1 ч 15 мин", edge.said(kind, a, "ru"))
        self.assertIsNone(edge.said("exit_dead", {}, "ru"))
        self.assertIn("адрес для клиентов", edge.said("addr_dark", {"n": None, "ip": HA, "devs": 2}, "ru"))

    def test_the_feed_and_the_bot(self):
        from kaskad.bot import monitor
        self.assertEqual(live.ADDR_KINDS, edge.KINDS)
        for k in edge.KINDS:
            self.assertIn(k, live.FEED_KINDS)
            self.assertIn(k, monitor.GW_KINDS)
            self.assertIn(k, monitor.GW_ICONS)
        ev = {"kind": "addr_dark", "key": "gw_live.event.addr_dark", "text": "",
              "args": {"n": 2, "ip": HB, "fam": 4, "devs": 2, "files": 0, "since": 1, "min": 20}}
        self.assertEqual(live.event_text(ev, "en"), edge.said("addr_dark", ev["args"], "en"))
        self.assertTrue(monitor.gw_line(ev).startswith("🔕 "))
        from kaskad.i18n import tr
        for lang, out in (("ru", "убран"), ("en", "out of")):              # REV П-3: «пока молчал» — for kept too
            self.assertNotIn(out, tr("bot.mon.gw_addr_dark", lang))
        # no switch yet (its place on the page — the view, Ш13: «Уведомления» take no row more at 1100×900) — the kinds
        # without a switch are sent (``push_on``); the switch ``addr_dark`` rules all three when it comes (``PUSH_OF``)
        self.assertNotIn("addr_dark", model.NOTIFY_PUSH)
        for k in edge.KINDS:
            self.assertTrue(monitor.push_on(k, {}))
            self.assertTrue(monitor.push_on(k, {"addr_dark": False}))
        with mock.patch.dict(model.NOTIFY_PUSH, {"addr_dark": True}):
            for k in edge.KINDS:
                self.assertFalse(monitor.push_on(k, {"addr_dark": False}), k)     # one switch for the three


# ── файлы ───────────────────────────────────────────────────────────────────────────────────────────────────

class FilesTest(GuardCase):
    def test_a_link_is_not_followed(self):
        os.makedirs(os.path.dirname(edge.path()), exist_ok=True)
        target = os.path.join(self.root, "elsewhere.json")
        with open(target, "w", encoding="utf-8") as f:
            f.write(json.dumps({"v": 1, "dark": {HB: {"since": 1, "at": 1}}}))
        os.symlink(target, edge.path())
        self.assertEqual(edge.dark(), {})                                  # not read through the link
        self.assertIn(HB, self.given())
        self.ticks(2)
        self.assertFalse(os.path.islink(edge.path()))                      # replaced, not written through
        with open(target, encoding="utf-8") as f:
            self.assertIn('"since": 1', f.read())

    def test_a_broken_file_is_an_empty_memory(self):
        os.makedirs(os.path.dirname(edge.path()), exist_ok=True)
        for text in ("{", "[]", json.dumps({"dark": {"10.0.0.1": {"since": 1, "at": 1}, HB: "x"}})):
            with open(edge.path(), "w", encoding="utf-8") as f:
                f.write(text)
            edge._CACHE.clear()
            self.assertEqual(edge.dark(), {}, text)
            self.assertIn(HB, self.given())

    def test_the_history_file(self):
        p = edge.hist_path()
        t = self.t
        rows = [edge.HEADER,
                "%d,%s,4,30,10," % (t - 20 * 86400, HB),                   # older than 15 days
                "%d,%s,4,30,10,5" % (t - 600, HB),                         # «из России» — 5
                "%d,%s,4,,,," % (t - 480, HB),                             # a break: the wrong number of fields
                "%d,%s,4,,," % (t - 480, HB),                              # a break
                "%d,%s,4,7,1," % (t - 360, HB),
                "%d,192.0.2.020,4,7,1," % (t - 360),                       # not canonical
                "x,%s,4,7,1," % HB, "%d,%s,4,7,1," % (t - 360, HB)]        # rubbish, a repeat
        with open(p, "w", encoding="utf-8") as f:
            f.write("\n".join(rows) + "\n")
        self.assertEqual(edge.load_history(p, t), 2)
        h = edge.MEM.hist[HB]
        self.assertEqual((list(h.ts), list(h.val), list(h.brk)), ([t - 600, t - 360], [5, 7], [0, 1]))
        with open(p, "w", encoding="utf-8") as f:
            f.write("timestamp,ip,port,packets\n%d,%s,40000,5\n" % (t, HB))   # another format: learns anew
        self.assertEqual(edge.load_history(p, t), 0)
        self.assertEqual(edge.MEM.hist, {})


if __name__ == "__main__":
    unittest.main()
