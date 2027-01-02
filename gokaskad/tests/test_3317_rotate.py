"""3.3.7.17 Ш10 — смена адреса подписки раз в N дней, предпросмотр, «переход завершён» (k3/handoff/SPEC-IP2-2026-11-03.md
§4.3, §2, Р-24, Р-25, Р-35, REV З-1; договор Ш9 stand/logs/R-3317-IP2-Sh9.md «Договор для Ш10»).

Что проверяется (часы — подменой ``now``; без сети):
* ``rotate_of``: эпоха и следующая граница, часы назад, мусор в записи — смены нет;
* смена выключена / эпоха 0 / мусор — пул подписки и тело подписки байт в байт как без ключа; узел с одним IPv4 (и
  одним IPv6) — тело байт в байт и при эпохе 5;
* «Микс»: до первой границы никто не переехал; эпоха 1 — переехали ≈ (k−1)/k (k = 3, 300 пользователей);
* «Один»: по кругу ``_ring[e % len]``, убранный сторожем — следующий по номеру, ``len`` не прыгает от сторожа; все
  убраны — адрес для устройств, пользователь без адреса не остаётся; «Все списком» — без смены, строка причины;
* Р-24: файлы, QR, окно, ``host_marks``, ``give.endpoint`` без ``pool`` — без эпохи; подписка — с эпохой;
* ``preview`` = фактическое тело подписки после границы; ``block``: ``rotate``, ``next``, «переход завершён» по
  ``sub_seen`` (``done``);
* записи ``mip.set_give(rotate=)``: включение (``since`` = сейчас, ``base`` 0), тот же срок — без изменений, смена
  срока хранит эпоху (REV З-1), ``{mode}`` и ``{drop_dark}`` эпоху не трогают, выключение — 409 с числом, 0 / 91 /
  "7" / True — 400; маршрут ``PUT …/give {rotate}``, CLI ``--rotate N|off``, MCP — поле ``rotate``;
* сторож (Ш9 → Ш10): «Один» + rotate 7, 14 дней истории, эпоха 1 → за 48 ч ни ``addr_dark``, ни ``addr_dark_host``
  (доля по подписке, Р-35); «Микс» — адрес, с которого ушли на границе, в отсрочке;
* REV-3317-IP2-Sh10: сухой прогон включения (ядро, ``?dry=1``, ``--dry``) говорит «через N дней переедут» (Н1);
  «Один» + rotate 7 — после отсрочки хост не даёт ложного ``addr_dark_host``, сторож учит его от границы (Н2);
  ``mode`` + ``rotate off`` — число ``rotate_off`` без переездов от ``mode`` (П4);
* пол IPv6 (бэклог REV-Ш9 З-1): сторож не оставляет выдачу без IPv6, страница — ``last6``;
* слова RU/EN (n = 1, 2, 5, 21).

Адреса документации (192.0.2.0/24, 2001:db8::/32) публичные подменой (как tests/test_3317_give.py)."""

import copy
import io
import json
import os
import time
import unittest
from unittest import mock

from kaskad import state
from kaskad.errors import ConflictError, KaskadError
from kaskad.gw import addresses as A
from kaskad.gw import edge, give, issued, mip, model
from kaskad.i18n import tr, trn
from kaskad.panel import userpage
from tests import test_3317_edge as TE
from tests.test_3317_edge import STEP, GuardCase, kinds
from tests.test_3317_files import ON_B, FilesCase
from tests.test_3317_give import HA, HB, HC, X6, Y6, Pure, cache, items, st_of, user
from tests.test_3317_sub_addr import AddrCase, U1, U2

DAY = 86400
T0 = 20000 * DAY
DARK = {"since": 1, "at": 1, "verdict": "dark"}
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def rot(every_d=7, since=T0, base=0):
    return {"every_d": every_d, "since": since, "base": base}


def where(st, m, now, **kw):
    """{user id: the IPv4 of his subscription by the general rule} at ``now``."""
    p = give.pool(st, m, sub=True, now=now, **kw)
    md = give.mode(st)
    return dict((u["id"], give.user4(p, md, u["id"])["ip"]) for u in model.users(st))


class _Clock:
    """``give.time`` at a fixed moment (only the module of the giving: the locks keep the real clock)."""

    def __init__(self, t):
        self.t = t

    def time(self):
        return self.t


# ── чистые функции ──────────────────────────────────────────────────────────

class RotateOfTest(Pure):
    def test_the_epoch_and_the_next_boundary(self):
        st = st_of(give_=dict(items((HA, 1), (HB, 2)), rotate=rot()))
        self.assertEqual(give.rotate_of(st, T0), {"every_d": 7, "epoch": 0, "next_at": T0 + 7 * DAY})
        self.assertEqual(give.rotate_of(st, T0 + 7 * DAY - 1)["epoch"], 0)
        self.assertEqual(give.rotate_of(st, T0 + 7 * DAY), {"every_d": 7, "epoch": 1, "next_at": T0 + 14 * DAY})
        self.assertEqual(give.rotate_of(st, T0 - 5), {"every_d": 7, "epoch": 0, "next_at": T0 + 7 * DAY})  # clock back
        st = st_of(give_=dict(items((HA, 1)), rotate=rot(3, T0, 4)))
        self.assertEqual(give.rotate_of(st, T0 + 7 * DAY), {"every_d": 3, "epoch": 6, "next_at": T0 + 9 * DAY})

    def test_no_key_or_rubbish_no_rotation(self):
        self.assertIsNone(give.rotate_of(st_of(give_=items((HA, 1))), T0))
        for bad in (None, [], "7", {"every_d": 0, "since": T0}, {"every_d": 91, "since": T0},
                    {"every_d": "7", "since": T0}, {"every_d": True, "since": T0}, {"every_d": 7},
                    {"every_d": 7, "since": -1}, {"every_d": 7, "since": T0, "base": -1},
                    {"every_d": 7, "since": T0, "base": give.BASE_MAX + 1}, {"every_d": 7.0, "since": T0}):
            st = st_of(give_=dict(items((HA, 1)), rotate=bad))
            self.assertIsNone(give.rotate_of(st, T0), bad)
            self.assertNotIn("epoch", give.pool(st, cache(), sub=True, now=T0), bad)


class PoolRotateTest(Pure):
    def st(self, md="mix", r=None, its=((HA, 1), (HB, 2), (HC, 3)), users=300):
        g = dict(items(*its), mode=md)
        if r is not None:
            g["rotate"] = r
        return st_of(give_=g, users=[user(i) for i in range(1, users + 1)])

    def test_off_and_epoch_0_the_pool_of_3_3_7_16(self):
        m = cache()
        for md in ("one", "mix", "all"):
            off = self.st(md)
            self.assertEqual(give.pool(off, m, sub=True, now=T0), give.pool(off, m))
            self.assertNotIn("epoch", give.pool(self.st(md, rot()), m, now=T0 + 30 * DAY))   # files: never
            before = where(off, m, T0)
            self.assertEqual(where(self.st(md, rot()), m, T0), before, md)              # switched on now
            self.assertEqual(where(self.st(md, rot()), m, T0 + 7 * DAY - 1), before, md)  # nobody before the boundary

    def test_mix_epoch_1_moves_about_two_thirds(self):
        m, st = cache(), self.st("mix", rot())
        e0, e1, e2 = (where(st, m, T0 + k * 7 * DAY) for k in (0, 1, 2))
        for a, b in ((e0, e1), (e1, e2)):
            moved = sum(1 for u in a if a[u] != b[u]) / float(len(a))
            self.assertTrue(0.55 <= moved <= 0.78, moved)                           # (k − 1) / k, k = 3
        self.assertEqual(set(e1.values()), {HA, HB, HC})
        self.assertEqual(where(st, m, T0 + 7 * DAY + 3600), e1)                     # sticky inside the epoch

    def test_one_goes_round_and_skips_the_dark(self):
        m, st = cache(), self.st("one", rot(), users=3)
        got = [set(where(st, m, T0 + k * 7 * DAY).values()) for k in range(6)]
        self.assertEqual(got, [{HA}, {HB}, {HC}, {HA}, {HB}, {HC}])
        dark = {HB: DARK}
        got = [set(where(st, m, T0 + k * 7 * DAY, dark=dark).values()) for k in range(6)]
        self.assertEqual(got, [{HA}, {HC}, {HC}, {HA}, {HC}, {HC}])                 # B out — the next by number
        p = give.pool(st, m, sub=True, now=T0 + 7 * DAY, dark=dark)
        self.assertEqual(([e["ip"] for e in p["_ring"]], [e["ip"] for e in p["v4"]]), ([HA, HB, HC], [HA, HC]))

    def test_never_without_an_address_the_host_stays(self):
        m = cache()
        dark = {HB: DARK, HC: DARK}
        for md in ("one", "mix"):
            st = self.st(md, rot(), users=20)
            for k in range(8):
                p = give.pool(st, m, sub=True, now=T0 + k * 7 * DAY, dark=dark)
                self.assertEqual(p["host"]["ip"], HA)
                self.assertEqual(set(give.user4(p, md, u["id"])["ip"] for u in model.users(st)), {HA}, (md, k))
        st = self.st("one", rot(), users=2)
        for k in range(6):                                                          # the machine lost B and C
            self.assertEqual(set(where(st, cache(v4=(HA,)), T0 + k * 7 * DAY).values()), {HA})

    def test_all_no_rotation_and_why(self):
        m = cache()
        st = self.st("all", rot(), users=30)
        self.assertEqual(where(st, m, T0 + 35 * DAY), where(self.st("all", users=30), m, T0))
        self.assertEqual(give.rotate_why(st, m), "mode_all")
        self.assertEqual(give.rotate_why(self.st("one", rot(), its=((HA, 1),)), m), "one_address")
        self.assertEqual(give.rotate_why(self.st("mix", rot()), cache(v4=(HA,))), "one_address")
        self.assertIsNone(give.rotate_why(self.st("one", rot()), m))
        self.assertIsNone(give.rotate_why(self.st("mix", rot()), m, ))

    def test_one_address_of_each_family_byte_for_byte(self):
        m = cache(v4=(HA,), v6=(X6,))
        off = self.st("mix", its=((HA, 1), (X6, 3)), users=50)
        for md in ("mix", "one"):
            on = self.st(md, rot(1, T0, 5), its=((HA, 1), (X6, 3)), users=50)
            p0, p1 = give.pool(off, m, sub=True, now=T0), give.pool(on, m, sub=True, now=T0 + 3 * DAY)
            self.assertEqual(p1["epoch"], 8)
            self.assertEqual(dict((k, v) for k, v in p1.items() if k not in ("epoch", "_ring")), p0)
            for u in model.users(on):
                self.assertEqual(give.user4(p1, md, u["id"]), give.user4(p0, "mix", u["id"]))
                self.assertEqual(give.user6(p1, u["id"]), give.user6(p0, u["id"]))


class Floor6Test(Pure):
    """The backlog of REV-Ш9 З-1: the guard never leaves the giving without IPv6."""

    def st(self, drop=True):
        g = items((HA, 1), (X6, 3), (Y6, 4))
        if not drop:
            g["drop_dark"] = {"on": False}
        return st_of(give_=g)

    def v6(self, st, m, dark):
        p = give.pool(st, m, dark=dark)
        return [e["ip"] for e in p["v6"]], [e["ip"] for e in p.get("dark") or ()]

    def test_the_first_by_number_stays(self):
        m = cache(v6=(X6, Y6))
        self.assertEqual(self.v6(self.st(), m, {X6: DARK, Y6: DARK}), ([X6], [Y6]))
        self.assertEqual(self.v6(self.st(), m, {X6: DARK}), ([Y6], [X6]))         # another acts: no floor
        self.assertEqual(self.v6(self.st(), cache(v6=(Y6,)), {Y6: DARK}), ([Y6], []))   # the last one left
        self.assertEqual(self.v6(self.st(drop=False), m, {X6: DARK, Y6: DARK}), ([X6, Y6], []))
        self.assertEqual(self.v6(self.st(), m, {}), ([X6, Y6], []))
        row = next(e for e in give.items_of(self.st(), m, dark={X6: DARK, Y6: DARK}) if e["ip"] == X6)
        self.assertEqual((row["acts"], row["why"]), (True, None))


# ── подписка, файлы, страница ───────────────────────────────────────────────

def moving_epoch(st, m, uid, frm, to, now):
    """The first epoch e ≥ 1 where ``uid`` is on ``frm`` in e − 1 and on ``to`` in e (the base of the record)."""
    for e in range(1, 200):
        def at(k):
            s = copy.deepcopy(st)
            s["gateway"]["addresses"]["give"]["rotate"] = rot(1, now - 3600, k)
            return where(s, m, now)[uid]
        if (at(e - 1) if e > 1 else where(st, m, now)[uid]) == frm and at(e) == to:
            return e
    raise AssertionError("no epoch")


class SubRotateTest(AddrCase):
    def _now(self):
        return int(time.time())

    def test_off_epoch_0_and_rubbish_byte_for_byte(self):
        before = (self.links(U1), self.links(U2))
        self.give_(rotate=rot(7, self._now() - 3600))
        self.assertEqual((self.links(U1), self.links(U2)), before)                    # on: nobody moves yet
        self.give_(rotate={"every_d": 0, "since": self._now() - 30 * DAY})
        self.assertEqual((self.links(U1), self.links(U2)), before)

    def test_one_address_of_each_family_byte_for_byte(self):
        self.give_(items=[{"ip": HA, "n": 1}, {"ip": X6, "n": 3}])
        for md in ("mix", "one"):
            self.give_(mode=md)
            self.give_(rotate=None)
            before = (self.links(U1), self.links(U2))
            self.give_(rotate=rot(1, self._now() - 3 * DAY, 5))
            self.assertEqual((self.links(U1), self.links(U2)), before, md)

    def test_the_subscription_moves_the_files_do_not(self):
        st, m, now = state.load(), A.load_cache(), self._now()
        e = moving_epoch(st, m, U1, HB, HA, now)
        dev = next(d for d in model.devices(st) if d["user"] == U1 and "wg" in d.get("access") or ())
        from kaskad.gw import ops
        file0 = ops.issue(self.w.runner, dev["id"], inbound="wg", mark=False)["items"][0]["body"]
        self.assertIn(HB, [w for s, w, _n in self.table(U1) if s == "vless"])
        self.give_(rotate=rot(1, now - 3600, e))
        self.assertEqual(set(w for s, w, _n in self.table(U1) if s == "vless" and not w.startswith("[")), {HA})   # the subscription: A
        file1 = ops.issue(self.w.runner, dev["id"], inbound="wg", mark=False)["items"][0]["body"]
        self.assertEqual(file1, file0)                                                  # Р-24: the file stays on B
        st = state.load()
        self.assertEqual(give.endpoint(st, m, dev, "wg")["ip"], HB)                     # the window, the bot, /p/
        self.assertEqual(give.endpoint(st, m, dev, "wg", give.pool(st, m, sub=True))["ip"], HA)

    def test_preview_is_what_the_body_has_after_the_boundary(self):
        now = self._now()
        self.give_(rotate=rot(1, now - 3600, 0))
        st, m = state.load(), A.load_cache()
        e = moving_epoch(st, m, U1, HB, HA, now)
        self.give_(rotate=rot(1, now - 3600, e - 1))                                 # U1 moves at the next boundary
        st = state.load()
        pv = give.preview(st, m, now)
        self.assertEqual((pv["epoch"], pv["next_at"]), (e - 1, now - 3600 + DAY))
        sets0 = userpage.addr_sets(st, m)
        with mock.patch.object(give, "time", _Clock(pv["next_at"] + 1)):
            sets1 = userpage.addr_sets(st, m)
            after = dict((uid, set(w for s, w, _n in self.table(uid) if s == "vless" and not w.startswith("["))) for uid in (U1, U2))
            p1 = give.pool(st, m, sub=True)
        moved = set(uid for uid in sets0 if sets0[uid] != sets1[uid])
        self.assertIn(U1, moved)
        self.assertEqual(pv["move"], len(moved))
        self.assertEqual(after[U1], {give.user4(p1, "mix", U1)["ip"]})
        self.assertEqual(pv["next"], give._by_addr(st, p1))
        self.assertEqual(sum(x["users"] for x in pv["next"]), 2)
        self.assertEqual(pv["now"], give._by_addr(st, give.pool(st, m, sub=True, now=now)))

    def test_block_rotate_next_and_done(self):
        now = self._now()
        st, m = state.load(), A.load_cache()
        self.assertEqual((give.block(st, m)["rotate"], give.block(st, m)["next"]), (None, None))
        self.give_(rotate=rot(1, now - DAY - 3600, 0))                               # epoch 1
        st = state.load()
        blk = give.block(st, m)
        r = blk["rotate"]
        self.assertEqual((r["every_d"], r["epoch"], r["acts"], r["why"], r["done"]), (1, 1, True, None, None))
        self.assertEqual(blk["next"]["at"], r["next_at"])
        self.assertEqual(sum(x["users"] for x in blk["next"]["users"]), 2)
        self.assertEqual(sum(it["users"] for it in blk["items"] if it["fam"] == 4), 2)   # by the subscription
        from kaskad.gw import subseen
        sets = userpage.addr_sets(st, m)
        for uid in (U1, U2):
            subseen.record(uid, sets[uid]["n"], sets[uid]["host"], now=now)
        self.assertIs(give.block(state.load(), m)["rotate"]["done"], True)           # «переход завершён»
        for e in range(2, 200):                                                      # a boundary that moves someone
            self.give_(rotate=rot(1, now - DAY - 3600, e - 1))
            if userpage.addr_sets(state.load(), m) != sets:
                break
        blk = give.block(state.load(), m)
        self.assertIs(blk["rotate"]["done"], False)
        from kaskad.gw import cli_addr
        text = "\n".join(cli_addr.rotate_lines(blk))
        self.assertIn(tr("gw_give.cli.rotate_wait", fresh=blk["seen"]["fresh"], total=2), text)
        self.assertIn(trn("gw_give.n.days", 1), text)
        self.give_(mode="all")
        blk = give.block(state.load(), m)
        self.assertEqual((blk["rotate"]["acts"], blk["rotate"]["why"], blk["rotate"]["done"], blk["next"]),
                         (False, "mode_all", None, None))
        self.assertIn(tr("gw_give.rotate.why.mode_all"), "\n".join(cli_addr.rotate_lines(blk)))


class FilesRotateTest(FilesCase):
    def test_files_qr_window_and_marks_never_move_for_the_epoch(self):
        """Р-24: the files, the QR and the window — the address of the giving without the epoch; ``host_marks`` empty."""
        for d in model.devices(state.load()):
            for kind in d.get("access") or []:
                self.issue(d["id"], kind, mark=True)
        bodies = dict(((d["id"], k), self.body(d["id"], k)) for d in model.devices(state.load())
                      for k in d.get("access") or [])
        st, m, now = state.load(), A.load_cache(), int(time.time())
        e = moving_epoch(st, m, "u-00000001", HB, HA, now)
        self.addr(give=dict(st["gateway"]["addresses"]["give"], rotate=rot(1, now - 3600, e)))
        st = state.load()
        self.assertEqual(where(st, m, now)["u-00000001"], HA)                       # the subscription moved
        self.assertEqual(issued.host_marks(st, m), {})
        for (dev_id, k), body in bodies.items():
            self.assertEqual(self.body(dev_id, k), body, (dev_id, k))
        d = model.get_device(st, ON_B)
        self.assertEqual(give.endpoint(st, m, d, "wg")["ip"], HB)
        self.assertEqual(give.changes(st, st, m)["reissue"], [])


# ── сторож (Ш9 → Ш10, Р-35) ─────────────────────────────────────────────────

class GuardRotateTest(GuardCase):
    def subs(self):
        return set(where(state.load(), self.m, self.t).values())

    def test_one_rotate_7_no_alarm_for_48_hours(self):
        """SPEC-IP2 §4.2 (за Ш10): «Один» + rotate 7, 14 days of history, epoch 1 — the subscriptions leave A (the
        address for devices: the files keep its share) for B, A goes silent — neither ``addr_dark`` nor
        ``addr_dark_host`` for 48 h; ``_ring[epoch % len]`` never moves for the guard."""
        self.history(lambda k: True, lambda k: True, days=14)
        since = self.t + 3 * STEP + 60 - 7 * DAY                                     # the boundary: after tick 3
        self.addr(give={"mode": "one", "items": [{"ip": HA, "n": 1}, {"ip": HB, "n": 2}], "rotate": rot(7, since)})
        self.assertEqual(self.ticks(3), [])
        self.assertEqual(self.subs(), {HA})
        evs = self.ticks(20, a=0)
        self.assertEqual(self.subs(), {HB})
        self.assertEqual(self.doc()["quiet_until"][HA]["users"], ["u-00000001", "u-00000002"])
        self.t += 40 * 3600
        evs += self.ticks(30, a=0)
        self.t += 7 * 3600
        evs += self.ticks(30, a=0)
        self.assertEqual([e for e in evs if e["kind"] in ("addr_dark", "addr_dark_host")], [])
        self.assertEqual(self.subs(), {HB})
        p = give.pool(state.load(), self.m, sub=True, now=self.t, dark={HB: DARK})
        self.assertEqual((len(p["_ring"]), give.user4(p, "one", "u-00000001")["ip"]), (2, HA))

    def test_one_after_the_delay_the_host_learns_anew(self):
        """REV-3317-IP2-Sh10 Н2 (проба probe2): «Один» + rotate 7 — after the 48 h the host A (the subscriptions left
        it by the epoch) wakes for a device on a file and falls silent at an hour its history before the boundary was
        busy: no ``addr_dark_host`` — the guard learns A from the boundary (``seen``: «учится» of ``edge.learn``)."""
        self.history(lambda k: True, lambda k: True, days=14)
        since = self.t + 3 * STEP + 60 - 7 * DAY
        self.addr(give={"mode": "one", "items": [{"ip": HA, "n": 1}, {"ip": HB, "n": 2}], "rotate": rot(7, since)})
        evs = self.ticks(3)
        first = self.doc()["seen"][HA]
        self.assertLess(first, since)                                   # before the boundary: from the history
        evs += self.ticks(1, a=0)
        mark = self.t
        self.assertEqual((self.doc()["seen"][HA], self.doc()["seen"][HB]), (mark, first))   # B gained: as it was
        evs += self.ticks(19, a=0)
        self.t += 47 * 3600
        evs += self.ticks(40, a=0)                                      # past the 48 h of the delay
        self.assertEqual(self.doc()["quiet_until"], {})
        evs += self.ticks(5, a=30)                                      # a device on a file: A works
        evs += self.ticks(30, a=0)                                      # silent at an hour it was busy before
        self.assertEqual([e for e in evs if e["kind"] in ("addr_dark", "addr_dark_host")], [])
        self.assertEqual(edge.learn(HA, self.t, self.doc()), 5)         # 7 days from the mark, ≈ 2 days gone
        self.t = mark + 7 * DAY - 2 * 3600                              # the epoch still 1 (the next boundary later)
        evs = self.ticks(3, a=30) + self.ticks(30, a=0)
        self.assertEqual(kinds(evs), [])                                # still learning: under 7 days from the mark

    def test_the_share_before_is_of_a_fresh_boundary(self):
        """Н2: the share «before» is of the last boundary, within the 48 h of Р-35 — a fall later, or without a
        boundary since the switch, is not of the rotation (the history stays the norm)."""
        def at(since):
            self.addr(give={"mode": "one", "items": [{"ip": HA, "n": 1}, {"ip": HB, "n": 2}], "rotate": rot(7, since)})
            return edge._sub_before(state.load(), self.m, self.t)
        got = at(self.t - 7 * DAY - 3600)                               # the boundary an hour ago: A had them
        self.assertTrue(got.get(HA) and not got.get(HB), got)
        self.assertIsNone(at(self.t - 7 * DAY - 3 * DAY))               # three days ago
        self.assertIsNone(at(self.t - 3600))                            # switched on an hour ago: no boundary

    def test_mix_the_address_left_at_the_boundary_waits(self):
        st, now = state.load(), self.t
        e = moving_epoch(st, self.m, "u-00000001", HB, HA, now + 3 * STEP + 60)
        since = self.t + 3 * STEP + 60 - DAY
        self.addr(give=dict(st["gateway"]["addresses"]["give"], rotate=rot(1, since, e - 1)))
        self.assertEqual(self.ticks(3), [])
        self.assertIn(HB, set(where(state.load(), self.m, self.t).values()))
        evs = self.ticks(20, b=0)
        self.assertEqual(where(state.load(), self.m, self.t)["u-00000001"], HA)
        self.assertEqual(self.doc()["quiet_until"][HB]["users"], ["u-00000001"])
        self.assertEqual(kinds(evs), [])
        self.assertIn(HB, [e["ip"] for e in give.pool(state.load(), self.m)["v4"]])

    def test_the_page_says_last6(self):
        A.save_cache(cache(v4=(HA, HB), v6=(X6, Y6), route=HA))
        self.m = A.load_cache()
        self.addr(give={"mode": "mix", "items": [{"ip": HA, "n": 1}, {"ip": HB, "n": 2}, {"ip": X6, "n": 3},
                                                 {"ip": Y6, "n": 4}]})
        self.edit_doc(lambda d: d["dark"].update(dict((ip, {"since": self.t, "at": self.t, "verdict": "dark",
                                                            "said": True, "live": False, "ann": True})
                                                      for ip in (X6, Y6))))
        blk = give.block(state.load(), self.m)
        self.assertEqual(blk["dark"], [{"n": 3, "since": self.t, "last6": True}, {"n": 4, "since": self.t}])
        self.assertEqual([e["ip"] for e in give.pool(state.load(), self.m)["v6"]], [X6])


# ── записи: ядро, маршрут, CLI, MCP ─────────────────────────────────────────

class WriteTest(GuardCase):
    api, refused, run_cli = TE.RouteTest.api, TE.RouteTest.refused, TE.RouteTest.run_cli

    def rec(self):
        return state.load()["gateway"]["addresses"]["give"].get("rotate")

    def moved_now(self):
        """A record in an epoch where a user's subscription is not where it is without the rotation."""
        st, now = state.load(), int(time.time())
        e = moving_epoch(st, self.m, "u-00000001", HB, HA, now)
        self.addr(give=dict(st["gateway"]["addresses"]["give"], rotate=rot(1, now - 3600, e)))
        return e

    def test_on_same_change_and_other_keys(self):
        r = self.w.runner
        before = where(state.load(), self.m, int(time.time()))
        t = int(time.time())
        res = mip.set_give(r, rotate=7)
        rec = self.rec()
        self.assertEqual((rec["every_d"], rec["base"]), (7, 0))
        self.assertTrue(t <= rec["since"] <= int(time.time()))
        self.assertEqual((res["rotate"]["epoch"], res["changes"]["addr"], res["changes"]["reissue"]), (0, [], []))
        self.assertTrue(any(trn("gw_give.n.days", 7) in w for w in res["warnings"]), res["warnings"])
        self.assertIn(tr("gw_give.rotate.set", days=trn("gw_give.n.days", 7)), res["text"])
        self.assertEqual(where(state.load(), self.m, int(time.time())), before)
        rec = rot(7, rec["since"] - 3 * DAY)
        self.addr(give=dict(state.load()["gateway"]["addresses"]["give"], rotate=rec))
        mip.set_give(r, rotate=7)
        self.assertEqual(self.rec(), rec)                         # the same: untouched (the next boundary stays)
        self.addr(give=dict(state.load()["gateway"]["addresses"]["give"], rotate=rot(7, rec["since"] - 15 * DAY)))
        now = int(time.time())
        before = where(state.load(), self.m, now)
        ep = give.rotate_of(state.load(), now)["epoch"]
        self.assertEqual(ep, 2)
        res = mip.set_give(r, rotate=3)                                              # REV З-1: the epoch kept
        self.assertEqual((self.rec()["every_d"], self.rec()["base"]), (3, 2))
        self.assertTrue(any(tr("gw_give.rotate.guard") == w for w in res["warnings"]))
        self.assertEqual(where(state.load(), self.m, int(time.time())), before)
        self.assertEqual(give.rotate_of(state.load())["next_at"], self.rec()["since"] + 3 * DAY)
        keep = self.rec()
        mip.set_give(r, mode="one", yes=True)
        mip.set_give(r, mode="mix", yes=True)
        edge.set_drop(r, False, yes=True)                                            # REV З-1: {drop_dark}
        self.assertEqual(self.rec(), keep)
        self.assertEqual(give.rotate_of(state.load())["epoch"], 2)

    def test_off_asks_with_the_number(self):
        self.moved_now()
        with self.assertRaises(ConflictError) as c:
            mip.set_give(self.w.runner, rotate="off")
        self.assertEqual(c.exception.data["need"], "confirm")
        self.assertIsNotNone(self.rec())
        d = mip.set_give(self.w.runner, rotate="off", dry=True)
        who = set(x["user"]["id"] for x in d["changes"]["addr"])
        self.assertIn("u-00000001", who)
        self.assertEqual(c.exception.data["consequences"], d["confirm"])
        self.assertIn(trn("gw_give.n.users_move", len(who)), d["confirm"][0])
        res = mip.set_give(self.w.runner, rotate="off", yes=True)
        self.assertIsNone(self.rec())
        self.assertIsNone(res["rotate"])
        self.assertIn(tr("gw_give.rotate.set_off"), res["text"])
        self.addr(give=dict(state.load()["gateway"]["addresses"]["give"], rotate=rot(7, int(time.time()) - 60)))
        mip.set_give(self.w.runner, rotate="off")                                    # epoch 0: nobody moves — no ask
        self.assertIsNone(self.rec())

    def test_dry_says_the_later_move_core_route_cli(self):
        """REV-3317-IP2-Sh10 Н1: «Что изменится» of switching it on says «через N дней ≈ X переедут» (and the guard
        line under 7 days) — in the core, the route ``?dry=1`` and ``--dry``; nothing written."""
        days = trn("gw_give.n.days", 7)
        d = mip.set_give(self.w.runner, rotate=7, dry=True)
        self.assertEqual((d["confirm"], d["changes"]["addr"]), ([], []))
        self.assertTrue(any(days in w for w in d["warnings"]), d)
        self.assertNotIn(tr("gw_give.rotate.guard"), d["warnings"])
        self.assertIsNone(self.rec())
        self.assertIn(tr("gw_give.rotate.guard"), mip.set_give(self.w.runner, rotate=3, dry=True)["warnings"])
        got = self.api("gw_addresses_give", {"rotate": 7}, query={"dry": "1"}, ver=False)
        self.assertEqual(got["warnings"], d["warnings"])
        self.assertIsNone(self.rec())
        rc, out, err = self.run_cli("gw", "addresses", "give", "--rotate", "7", "--dry")
        self.assertEqual(rc, 0, out + err)
        self.assertIn(tr("gw_cli.addr.dry_head"), out)
        self.assertIn("  " + d["warnings"][0], out)
        self.assertIsNone(self.rec())
        res = mip.set_give(self.w.runner, rotate=7)                     # the write says what its dry run said
        self.assertEqual([w for w in res["warnings"] if w in d["warnings"]], d["warnings"])
        self.assertNotIn("warnings", self.api("gw_addresses_role", {"ip": HB, "role": "reserve"}, query={"dry": "1"},
                                              ver=False))               # the other dry runs: as they were

    def test_off_with_mode_counts_the_rotation_alone(self):
        """REV-3317-IP2-Sh10 П4: ``mode`` + ``rotate off`` — the number of ``rotate_off`` is the moves of the rotation,
        those of the mode are not added to it."""
        e = self.moved_now()
        st, now = state.load(), int(time.time())
        mid = copy.deepcopy(st)
        mid["gateway"]["addresses"]["give"]["mode"] = "one"
        new = copy.deepcopy(mid)
        new["gateway"]["addresses"]["give"].pop("rotate")
        a, b = where(mid, self.m, now), where(new, self.m, now)
        n_rot = len([u for u in a if a[u] != b[u]])
        n_all = len([u for u, ip in where(st, self.m, now).items() if ip != b[u]])
        self.assertNotEqual(n_rot, n_all, (e, n_rot, n_all))           # the case tells the two apart
        with self.assertRaises(ConflictError) as c:
            mip.set_give(self.w.runner, mode="one", rotate="off")
        off = [x for x in c.exception.data["consequences"] if x.startswith(tr("gw_give.confirm.rotate_off", who="")[:20])]
        if n_rot:
            self.assertEqual(off, [tr("gw_give.confirm.rotate_off", who=trn("gw_give.n.users_move", n_rot))])
        else:
            self.assertEqual(off, [])

    def test_refusals(self):
        for bad in (0, 91, -1, "7", True, 7.0, [7]):
            with self.assertRaises(KaskadError) as c:
                mip.set_give(self.w.runner, rotate=bad)
            self.assertEqual((c.exception.data or {}).get("field"), "rotate", bad)
        self.assertIsNone(self.rec())
        res = mip.set_give(self.w.runner, mode="all", rotate=1, yes=True)
        self.assertIn(tr("gw_give.rotate.why.mode_all"), res["warnings"])

    def test_route(self):
        got = self.api("gw_addresses_give", {"rotate": 7}, query={"dry": "1"}, ver=False)
        self.assertEqual((got["dry"], got["changes"]["addr"]), (True, []))
        self.assertIsNone(self.rec())
        got = self.api("gw_addresses_give", {"rotate": 7})
        self.assertEqual((got["rotate"]["every_d"], got["rotate"]["epoch"]), (7, 0))
        got = self.api("gw_addresses_give", {"mode": "one", "rotate": 3, "yes": True})
        self.assertEqual((got["mode"], got["rotate"]["every_d"], self.rec()["every_d"]), ("one", 3, 3))
        for body, field in (({"rotate": 0}, "rotate"), ({"rotate": 91}, "rotate"), ({"rotate": "7"}, "rotate"),
                            ({"rotate": True}, "rotate"), ({"rotate": "off"}, "rotate"), ({"rotate": 1.5}, "rotate"),
                            ({"rotate": 7, "drop_dark": True}, "drop_dark"), ({"rotate": 7, "ip6": X6}, "ip6")):
            e = self.refused("gw_addresses_give", body)
            self.assertEqual((e.status, (e.data or {}).get("field")), (400, field), body)
        self.assertEqual(self.rec()["every_d"], 3)
        self.api("gw_addresses_give", {"mode": "mix", "yes": True})
        self.moved_now()
        e = self.refused("gw_addresses_give", {"rotate": None})
        self.assertEqual((e.status, e.data["need"]), (409, "confirm"))
        got = self.api("gw_addresses_give", {"rotate": None, "yes": True})
        self.assertIsNone(got["rotate"])
        self.assertIsNone(self.rec())

    def test_cli(self):
        rc, out, err = self.run_cli("gw", "addresses", "give", "--rotate", "7", "--json")
        self.assertEqual((rc, json.loads(out)["rotate"]["every_d"]), (0, 7), out + err)
        rc, out, err = self.run_cli("gw", "addresses")
        self.assertIn(tr("gw_give.cli.rotate", days=trn("gw_give.n.days", 7), at="", who="")[:24], out)
        A.save_cache(cache(v4=(HA, HB), route=HA))                       # ``gw addresses`` read the fake machine
        self.m = A.load_cache()
        for argv in (("--rotate", "0"), ("--rotate", "91"), ("--rotate", "x"), ("--rotate", "7", "--drop-dark", "on")):
            rc, out, err = self.run_cli("gw", "addresses", "give", *argv)
            self.assertEqual(rc, 2, (argv, out, err))
        self.moved_now()
        rc, out, err = self.run_cli("gw", "addresses", "give", "--rotate", "off")
        self.assertEqual(rc, 3, out + err)
        self.assertIn("--rotate off --yes", out + err)
        rc, out, err = self.run_cli("gw", "addresses", "give", "--rotate", "off", "--yes")
        self.assertEqual(rc, 0, out + err)
        self.assertIsNone(self.rec())


class McpRotateTest(unittest.TestCase):
    def test_the_field(self):
        with open(os.path.join(ROOT, "lib", "kaskad", "mcp", "actions.json"), encoding="utf-8") as f:
            acts = json.load(f)
        g = acts["actions"]["gateway_addresses_give"]
        self.assertEqual(g["params"]["rotate"], {"ref": "addr_rotate", "flag": "--rotate"})
        self.assertEqual(acts["param_types"]["addr_rotate"]["type"], "string")
        for lang in ("ru", "en"):
            self.assertIn("rotate=off", g["description"][lang])
        from tests.test_mcp import McpCase, call

        class Case(McpCase):
            def runTest(self):
                pass
        c = Case()
        c.setUp()
        try:
            s = c.run_session([call(1, "gateway_addresses_give", {"rotate": "7", "confirm": "gateway_addresses_give"}),
                               call(2, "gateway_addresses_give", {"rotate": "off", "yes": True,
                                                                  "confirm": "gateway_addresses_give"})])
            self.assertEqual([x["argv"] for x in s.calls], [
                ["gw", "addresses", "give", "--rotate=7", "--json"],
                ["gw", "addresses", "give", "--rotate=off", "--yes", "--json"]])
        finally:
            c.tearDown()


class WordsTest(unittest.TestCase):
    def test_ru_en(self):
        cat = {}
        for lang in ("ru", "en"):
            with open(os.path.join(ROOT, "lib", "kaskad", "i18n", "catalog", lang, "gw_give.json"), encoding="utf-8") as f:
                cat[lang] = json.load(f)
        self.assertEqual(sorted(cat["ru"]), sorted(cat["en"]))
        for k in ("gw_give.rotate.why.mode_all", "gw_give.rotate.why.one_address", "gw_give.confirm.rotate_off",
                  "gw_give.err.rotate", "gw_give.rotate.later", "gw_give.rotate.guard", "gw_give.log.rotate"):
            self.assertIn(k, cat["ru"])
        want = {"ru": {1: "1 день", 2: "2 дня", 5: "5 дней", 21: "21 день"},
                "en": {1: "1 day", 2: "2 days", 5: "5 days", 21: "21 days"}}
        move = {"ru": {1: "1 пользователь переедет", 2: "2 пользователя переедут", 5: "5 пользователей переедут",
                       21: "21 пользователь переедет"},
                "en": {1: "1 user moves", 2: "2 users move", 5: "5 users move", 21: "21 users move"}}
        for lang in ("ru", "en"):
            for n in (1, 2, 5, 21):
                self.assertEqual(trn("gw_give.n.days", n, lang), want[lang][n])
                self.assertTrue(trn("gw_give.n.users_move", n, lang).startswith(move[lang][n]), (lang, n))
            for k, v in cat[lang].items():
                if k.startswith(("gw_give.rotate.", "gw_give.cli.rotate")):
                    self.assertNotRegex(v, r"\.ru\b|\b(?:[0-9]{1,3}\.){3}[0-9]{1,3}\b", k)


if __name__ == "__main__":
    unittest.main()
