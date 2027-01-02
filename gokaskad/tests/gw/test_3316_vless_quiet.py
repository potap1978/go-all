"""3.3.7.16 — ложное «не работает» у VLESS-выходов после перезапуска xray (живой каскад владельца, 03.11;
handoff/MSG-2026-11-03-cascade-vless-falsedown.md, stand/logs/R-3316-vless-falsedown.md).

* молчание observatory — не отказ выхода: observatory ничего нового о выходе не говорит 40 с (при любом интервале) —
  решает своя проба ``probe-<id>`` (SOCKS5) каждый такт; ответила — выход работает; не ответила, а удачной проверки не
  было минуту, — снят сразу (REV-3316-final С1, З1; решение координатора 03.11); вход не поднят — молчание, как раньше;
  «отвечает» своей пробы не перебивает отказ последней пробы observatory;
* «давно не проверял» — по интервалу observatory (``exits.stale_s``): при «Редко»/«Лениво» (120 с) каждая проба
  «замерзала» через 60 с — выходы падали и вставали каждые две минуты;
* пауза после (пере)запуска xray — до первого круга observatory, с пределом от начала молчания, только пока метрики
  xray отвечают: xray, который падает по кругу, снимает выходы за минуту при любой частоте (С1);
* снятие по молчанию xray — не падение выхода: не «нестабилен», пауза «снят» не растёт;
* свежая проба после молчания кончает молчание (не «снова работает → через 10 с не работает»);
* «gw apply» не судит замёрзшую пробу; журнал молчания observatory; узел без VLESS не трогается."""

import unittest
from unittest import mock

from kaskad import state
from kaskad.gw import collect, exits, health, xray
from kaskad.gw import policy as P
from tests.gw.test_health import E1, E2, Sim
from tests.test_335_flap import FlapCase

OK = {"alive": True, "detail": "x"}


def merge_run(snap, p, t0, t1, step, obs_s=None, mono0=100.0):
    """merge the answer ``p`` every ``step`` s from t0 to t1 -> (snap, the time of the first change to dead | None)."""
    t = t0
    down = None
    while t <= t1:
        snap, ch, _ = exits.merge(snap, {"e": p}, ["e"], now=1000.0 + t, mono=mono0 + t, obs_s=obs_s)
        if down is None and any(c[2] is False for c in ch):
            down = t
        t += step
    return snap, down


class StaleByIntervalTest(unittest.TestCase):
    def test_stale_scales_with_the_observatory(self):
        self.assertEqual([exits.stale_s(x) for x in (None, 0, 10, 25, 30, 120, 600)], [60, 60, 60, 60, 70, 250, 1210])

    def test_a_slow_observatory_is_not_the_silence(self):
        """«Редко» (120 с): one probe of xray read again for two minutes is how it works — not «xray давно не
        проверял выход» after 60 s (the cause of the owner's 2-minute cycle)."""
        snap, down = merge_run({"exits": {}}, dict(OK, try_at=500), 0, 240, 10, obs_s=120)
        self.assertIsNone(down)
        self.assertTrue(snap["exits"]["e"]["alive"])
        snap, down = merge_run(snap, dict(OK, try_at=500), 250, 260, 10, obs_s=120)
        self.assertEqual(down, 250)                               # frozen for real: the silence, as before
        self.assertEqual(snap["exits"]["e"]["detail_code"], "detail.xray_stale")

    def test_often_is_as_before(self):
        for obs_s in (None, 10):
            _, down = merge_run({"exits": {}}, dict(OK, try_at=500), 0, 120, 5, obs_s=obs_s)
            self.assertEqual(down, 60)


class PauseAfterRestartTest(unittest.TestCase):
    """Unknown answers of a foreign xray exit right after a (re)start of xray (``xray_up``): not judged until the
    first round of the observatory — at most ``stale_s`` s from the start of the silence."""

    def warm(self, obs_s):
        snap, _ = merge_run({"exits": {}}, dict(OK, try_at=500), 0, 0, 10, obs_s=obs_s)
        return snap

    def test_the_pause_holds_until_its_bound(self):
        snap = self.warm(120)
        p = {"alive": None, "detail_code": "detail.xray_unchecked", "xray_up": 5}
        snap, down = merge_run(snap, p, 10, 300, 10, obs_s=120)
        self.assertEqual(down, 260)                               # the silence since 10: down when it is 250 s long
        self.assertFalse(snap["exits"]["e"]["alive"])

    def test_a_fresh_round_ends_the_pause(self):
        snap = self.warm(120)
        p = {"alive": None, "detail_code": "detail.xray_unchecked", "xray_up": 5}
        snap, down = merge_run(snap, p, 10, 200, 10, obs_s=120)
        self.assertIsNone(down)
        snap, down = merge_run(snap, dict(OK, try_at=700), 210, 220, 10, obs_s=120)
        self.assertIsNone(down)
        self.assertTrue(snap["exits"]["e"]["alive"])
        self.assertNotIn("unknown_since", snap["exits"]["e"])

    def test_without_a_restart_or_at_often_the_minute_stands(self):
        for obs_s, p in ((120, {"alive": None, "detail_code": "detail.xray_silent"}),
                         (120, {"alive": None, "detail_code": "detail.xray_silent", "xray_up": 3600}),
                         (None, {"alive": None, "detail_code": "detail.xray_silent", "xray_up": 5})):
            snap = self.warm(obs_s)
            _, down = merge_run(snap, p, 10, 200, 10, obs_s=obs_s)
            self.assertEqual(down, 70, (obs_s, p))

    def test_xray_restarting_in_a_loop_is_down_all_the_same(self):
        """REV-3316-final С1: xray that dies seconds after every restart answers its metrics now and then (up 2 s),
        mostly not — ``probe`` gives ``xray_up`` only while they answer (``ProbeAnswerTest``): the silent rounds have no
        pause, down in about a minute at any interval (6238a5d9: 260 s at «Редко», 1215 s at 600 s; the collector —
        ``LoopTest``)."""
        for obs_s in (None, 120, 600):
            snap = self.warm(obs_s)
            down = None
            for i, t in enumerate(range(10, 400, 10)):
                p = {"alive": None, "detail_code": "detail.xray_unchecked", "xray_up": 2} if i % 3 == 0 \
                    else {"alive": None, "detail_code": "detail.xray_silent"}
                snap, ch, _ = exits.merge(snap, {"e": p}, ["e"], now=1000.0 + t, mono=100.0 + t, obs_s=obs_s)
                if any(c[2] is False for c in ch):
                    down = t
                    break
            # the silence since 10: the first silent round of 60 s and more («Часто»: no pause at all — 70)
            self.assertEqual(down, 70 if obs_s is None else 80, obs_s)

    def test_silence_max(self):
        self.assertEqual(exits.silence_max({"xray_up": 5}, 250), 250)
        self.assertEqual(exits.silence_max({"xray_up": 250}, 250), exits.UNKNOWN_MAX)
        self.assertEqual(exits.silence_max({}, 250), exits.UNKNOWN_MAX)
        self.assertEqual(exits.silence_max(None), exits.UNKNOWN_MAX)


class OwnProbeStepTest(unittest.TestCase):
    """``merge`` of an answer of the own probe (``rechecked``): failed with no good check for UNKNOWN_MAX s — down at
    once since the last good check; earlier — a check of the rule; the moment it came back is a good check (its window
    starts anew)."""
    NO = {"alive": False, "detail_code": "detail.server_silent"}

    def test_a_minute_without_a_good_check(self):
        o = {"alive": True, "since": 500.0, "fails": 0, "last_try": 400, "try_seen": 900.0,
             "tries": [[900.0, 1], [950.0, 1]]}
        rec, ch = exits._step("e", o, dict(self.NO), 1000.0, own=True)          # 50 s: one failed check
        self.assertIsNone(ch)
        self.assertTrue(rec["alive"])
        snap, ch, _ = exits.merge({"exits": {"e": o}}, {"e": dict(self.NO)}, ["e"], now=1010.0, mono=1010.0,
                                  rechecked={"e"})
        self.assertEqual(ch, [("e", True, False)])
        rec = snap["exits"]["e"]
        self.assertEqual((rec["fail_since"], rec.get("detail_wait"), rec["last_try"]), (950.0, 60, 400))
        _, ch, _ = exits.merge({"exits": {"e": o}}, {"e": dict(self.NO)}, ["e"], now=1010.0, mono=1010.0)
        self.assertEqual(ch, [])                                  # not an own probe: the rule, one failure

    def test_just_back_counts_as_good(self):
        o = {"alive": True, "since": 1000.0, "fails": 0, "last_try": 400, "try_seen": 900.0}    # back: no window
        rec, ch = exits._step("e", o, dict(self.NO), 1010.0, own=True)
        self.assertIsNone(ch)
        self.assertTrue(rec["alive"])
        _, ch = exits._step("e", o, dict(self.NO), 1060.0, own=True)
        self.assertEqual(ch, ("e", True, False))


class SilentFallTest(unittest.TestCase):
    """Item 3: a fall of an xray exit by the silence of the gateway's xray is not a fall of the exit."""

    def flaps(self, kind):
        s = Sim("standard", exits=(E1, E2), kind=kind)
        for t in range(0, 60, 10):
            s.tick(t, {E1: True, E2: True})
        t, waits = 100, []
        for _ in range(3):
            s.tick(t, per={E1: {"silent": True}})
            w = s.h[E1]["off_until"] - t
            waits.append(w)
            for dt in (w, w + 10):
                s.tick(t + dt, {E1: True, E2: True})
            t += w + 20
        return s, waits

    def test_the_silence_of_xray_is_never_unstable(self):
        s, waits = self.flaps("xray")
        h = s.h[E1]
        self.assertEqual((h["state"], h["unstable"], h["falls"]), ("ok", False, []))
        self.assertEqual(len(set(waits)), 1, waits)               # the pause «снят» does not grow
        self.assertEqual([e["kind"] for _, e in s.events if e.get("exit") == E1 and e["kind"] == "exit_standby"], [])

    def test_amneziawg_as_before(self):
        s, waits = self.flaps("awg")
        self.assertEqual((s.h[E1]["state"], s.h[E1]["unstable"]), ("standby", True))
        self.assertEqual(len(s.h[E1]["falls"]), 3)
        self.assertLess(waits[0], waits[1])


class QuietCase(FlapCase):
    """The collector over the fake node: the VLESS exit pinned, its own probe (``exits.socks_probe``) answers
    ``self.socks``."""

    def setUp(self):
        super().setUp()
        self.socks = (True, 25)
        self.asked = []

        def socks(items, timeout=exits.PROBE_TIMEOUT):
            self.asked.append(dict(items))
            return dict((k, self.socks) for k in items)
        p = mock.patch.object(exits, "socks_probe", side_effect=socks)
        p.start()
        self.addCleanup(p.stop)
        self.ok("gw", "route", "exit:" + self.vid)
        for _ in range(12):
            self.round()
        self.assertEqual(self.asked, [])                          # a probing observatory: no own probe at all

    def down_at(self, rounds, dt=5):
        for n in range(rounds):
            if self.mine(self.round(dt), self.vid):
                return n
        return None


class FrozenObservatoryTest(QuietCase):
    def test_own_probe_answers_nothing_goes_down(self):
        """The owner's case: the observatory silent, probe-<id> answers — never «не работает», the device stays."""
        self.w.curl.try_at = int(self.now) + 1                    # frozen at a good probe
        self.assertIsNone(self.down_at(40))                       # 200 s of 5 s rounds
        self.assertEqual(self.w.nft.elements("gw_route"), {"10.77.1.10": 0x301})
        self.assertNotIn("не работает", self.log())
        self.assertNotIn("давно не проверял", self.log())
        self.assertNotIn("exit_dead", [e["kind"] for e in self.events()])
        e = [x for x in exits.pool(self.w.runner) if x["id"] == self.vid][0]
        self.assertEqual(self.asked[0], {self.vid: (xray.probe_port(e), [("1.1.1.1", 53), ("8.8.8.8", 53)],
                                                    "cp.cloudflare.com")})
        first = len(self.asked)
        self.assertTrue(28 <= first + 0 <= 40, first)             # from 50 s of the frozen probe, every round
        self.assertEqual(self.log().count("observatory шлюза не обновлял проверки выходов VLESS"), 1)
        rec = exits.load_snapshot()["exits"][self.vid]
        self.assertEqual((rec["alive"], rec.get("detail_code")), (True, "detail.server_answers"))
        self.w.curl.try_at = None                                 # xray probes again
        self.round(5)
        self.round(5)
        self.assertEqual(self.log().count("observatory шлюза снова проверяет выходы VLESS"), 1)
        n = len(self.asked)
        for _ in range(6):
            self.round()
        self.assertEqual(len(self.asked), n)                      # no own probe while it probes

    def test_own_probe_fails_is_down_in_about_a_minute(self):
        """A real failure while the observatory is silent: the own probes from 40 s, no good check for a minute — down
        at once (REV-3316-final З1)."""
        self.socks = (False, None)
        self.w.curl.try_at = int(self.now) + 1
        n = self.down_at(40)
        self.assertEqual(n, 11)                                   # seen at the 1st round: 60 s later
        self.assertEqual(self.w.nft.elements("gw_route"), {"10.77.1.10": 0x102})
        rec = exits.load_snapshot()["exits"][self.vid]
        self.assertEqual(rec.get("detail_code"), "detail.server_silent")
        self.assertIn("не работает", self.log())

    def test_no_probe_inbound_is_the_silence_as_before(self):
        """probe-<id> refused (xray does not serve it): no evidence — the frozen probe is the silence after 60 s."""
        self.socks = (None, None)
        self.w.curl.try_at = int(self.now) + 1
        self.assertEqual(self.down_at(20), 12)
        rec = exits.load_snapshot()["exits"][self.vid]
        self.assertEqual(rec.get("detail_code"), "detail.xray_stale")
        self.assertIn("xray давно не проверял выход", self.log())

    def test_a_fresh_probe_ends_the_silence(self):
        """«снова работает» and 10 s later «не работает» (12:32:06 → 12:32:16 of the owner): one fresh probe, a silence
        again (merge counts its good checks anew, health does not), one more fresh probe — health tells «снова
        работает»; the record of merge still said «xray давно не проверял» and took the exit down at the next round. A
        fresh probe ends the silence: it is not judged again."""
        self.socks = (None, None)
        self.w.curl.try_at = int(self.now) + 1
        self.assertEqual(self.down_at(20), 12)
        self.w.curl.try_at = int(self.now) + 1                    # one fresh probe …
        self.round(5)
        for _ in range(13):                                       # … frozen again for 65 s: the silence again
            self.round(5)
        self.assertEqual(exits.load_snapshot()["exits"][self.vid].get("detail_code"), "detail.xray_stale")
        self.w.curl.try_at = int(self.now) + 1                    # … then a fresh one more: «снова работает»
        self.round(5)
        kinds = [e["kind"] for e in self.events() if e.get("exit") == self.vid]
        self.assertEqual(kinds[-1:], ["exit_alive"])
        before = self.log().count("не работает")
        for _ in range(8):                                        # 40 s of the same probe: no silence at all
            self.round(5)
        self.assertEqual(self.log().count("не работает"), before)
        self.assertEqual([e["kind"] for e in self.events() if e.get("exit") == self.vid], kinds)

    def test_observatory_without_the_exit_own_probe_decides(self):
        """The metrics answer, the observatory does not list the exit (unknown): after 50 s its own probe every round —
        alive for minutes while it answers; it stops answering — down in about a minute (rule «упал»)."""
        self.w.curl.observatory = {}
        self.assertIsNone(self.down_at(40))                       # 200 s
        self.assertTrue(30 <= len(self.asked) <= 34, len(self.asked))     # from 40 s of the silence (П1)
        self.assertEqual(self.w.nft.elements("gw_route"), {"10.77.1.10": 0x301})
        self.socks = (False, None)
        n = self.down_at(30)
        self.assertIsNotNone(n)
        self.assertTrue(4 <= n <= 16, n)
        self.assertEqual(self.w.nft.elements("gw_route"), {"10.77.1.10": 0x102})

    def test_gw_apply_does_not_judge_the_frozen_probe(self):
        self.w.curl.try_at = int(self.now) + 1
        self.assertIsNone(self.down_at(20))                       # 100 s: past the silence, the own probe answers
        self.ok("gw", "apply")
        rec = exits.load_snapshot()["exits"][self.vid]
        self.assertTrue(rec["alive"])
        self.assertNotEqual(rec.get("detail_code"), "detail.xray_stale")
        self.assertIsNone(self.down_at(4))


class RareObservatoryTest(QuietCase):
    def test_a_two_minute_observatory_never_goes_down(self):
        """«Редко»: xray probes every ~2 min (+ the time of the round) — the exits stay up (the owner's cascade after
        the change of the policy, 12:28–12:41)."""
        st = state.load()
        st["gateway"]["exit_policy"]["groups"][0]["checks"]["freq"] = {"mode": "rare", "every_s": None}
        state.save(st)
        self.assertEqual(P.observatory_s(P.load(st, exits.pool(self.w.runner, roles=exits.ROLES)),
                                          exits.pool(self.w.runner, roles=exits.ROLES)), 120)
        self.w.curl.every = 122
        self.assertIsNone(self.down_at(48, dt=10))               # 8 min
        self.assertNotIn("давно не проверял", self.log())
        self.assertNotIn("не работает", self.log())
        self.assertNotIn("observatory шлюза не обновлял", self.log())     # 2 min is how it works: no «frozen» line
        self.assertTrue(self.asked)          # from 40 s of each probe — the own one (REV-3316-final С1/З1: 60 s bound)

    def test_the_owners_preset_is_never_unstable(self):
        """The same with «Стандарт» (the pause «снят», «нестабилен» — the card of the owner: «падал 3 раза за 15 мин»,
        в запас на 15 минут): before the fix 3 falls in 8 minutes."""
        st = state.load()
        grp = st["gateway"]["exit_policy"]["groups"][0]
        P.apply_preset(grp, "standard")
        grp["checks"]["freq"] = {"mode": "rare", "every_s": None}
        state.save(st)
        self.w.curl.every = 122
        for _ in range(48):
            self.round()
        self.assertNotIn("exit_dead", [e["kind"] for e in self.events() if e.get("exit") == self.vid])
        h = collect.MEM.health[self.vid]
        self.assertEqual((h["state"], h["unstable"], h.get("falls")), ("ok", False, []))


class QuietBoundTest(QuietCase):
    """REV-3316-final С1, З1, П1 (the coordinator 03.11): the observatory silent for a minute — the own probe decides at
    any interval: answers — the exit stays (not down, not «нестабилен»); does not — down within 70 s of the last good
    check; xray that dies after every restart — down in 65 s; a failed probe of the observatory is not overruled."""

    def freq(self, mode, every_s=None, every=None):
        st = state.load()
        st["gateway"]["exit_policy"]["groups"][0]["checks"]["freq"] = {"mode": mode, "every_s": every_s}
        state.save(st)
        self.w.curl.every = every

    def fresh(self):
        """5 s rounds up to the one that first sees a new probe of the observatory -> its last_try_time."""
        last = exits.load_snapshot()["exits"][self.vid].get("last_try")
        for _ in range(200):
            self.round(5)
            t = exits.load_snapshot()["exits"][self.vid].get("last_try")
            if t != last:
                return t
        self.fail("no fresh probe")

    def moved_after(self, limit, each=None):
        t0 = self.now
        n = 0
        while self.now - t0 < limit:
            if each:
                each(n)
            n += 1
            self.round(5)
            if self.w.nft.elements("gw_route") != {"10.77.1.10": 0x301}:
                return self.now - t0
        return None

    def dead_frozen(self, mode, every_s, every):
        self.freq(mode, every_s, every)
        for _ in range(3):                       # three rounds of the observatory: the window full of good checks
            self.fresh()
        self.w.curl.try_at = self.fresh()        # a fresh good probe — xray freezes on it, the exit dies
        self.socks = (False, None)
        took = self.moved_after(300)
        self.assertIsNotNone(took)
        self.assertLessEqual(took, 70)           # 6238a5d9: 365 s at «Редко», 1805 s at 600 s; the rule alone: 80 s
        self.assertEqual(self.w.nft.elements("gw_route"), {"10.77.1.10": 0x102})
        rec = exits.load_snapshot()["exits"][self.vid]
        self.assertEqual((rec["alive"], rec.get("detail_code")), (False, "detail.server_silent"))
        self.assertIn("не работает", self.log())
        self.assertNotIn("давно не проверял", self.log())
        self.assertEqual(collect.MEM.health[self.vid].get("falls"), [])      # the silence: no fall («нестабилен»)

    def test_rare_dead_exit_frozen_observatory(self):
        self.dead_frozen("rare", None, 122)

    def test_600_dead_exit_frozen_observatory(self):
        self.dead_frozen("custom", 600, 600)

    def alive_frozen(self, mode, every_s, every, minutes):
        self.freq(mode, every_s, every)
        self.fresh()
        self.w.curl.try_at = self.fresh()

        def lossy(n):                            # one own probe of seven lost: no fall, no flap
            self.socks = (False, None) if n % 7 == 6 else (True, 25)
        self.assertIsNone(self.moved_after(minutes * 60, lossy))
        h = collect.MEM.health[self.vid]
        self.assertEqual((h["state"], h["unstable"], h.get("falls")), ("ok", False, []))
        self.assertNotIn("exit_dead", [e["kind"] for e in self.events() if e.get("exit") == self.vid])
        self.assertNotIn("не работает", self.log())
        self.assertNotIn("давно не проверял", self.log())

    def test_rare_alive_exit_frozen_observatory(self):
        self.alive_frozen("rare", None, 122, 15)

    def test_600_alive_exit_frozen_observatory(self):
        self.alive_frozen("custom", 600, 600, 30)

    def test_a_failed_probe_of_the_observatory_is_not_overruled(self):
        """«Редко»: the observatory says «dead» (its HTTP probe through the outbound fails) while a DNS query through
        the exit passes — the exit goes down as before (about 200 s at «Редко»); the own probe from 40 s of each probe
        does not hold it between two probes of the observatory."""
        self.freq("rare", None, 122)
        self.fresh()
        self.fresh()
        self.w.curl.observatory = {"gx-" + self.vid: False}
        took = self.moved_after(400)
        self.assertIsNotNone(took)
        self.assertLessEqual(took, 260)
        self.assertEqual(self.w.nft.elements("gw_route"), {"10.77.1.10": 0x102})

    def test_flaky_own_probes_count_at_the_collectors_period(self):
        """З1: the observatory frozen at «Редко», two own probes of three fail (no minute without a good one) — the rule
        «упал» on the own checks, counted by health at CHECK_PERIOD (at the observatory's 120 s each one replaced the
        last: health never «упал», merge did)."""
        self.freq("rare", None, 122)
        self.fresh()
        self.w.curl.try_at = self.fresh()

        def flaky(n):
            self.socks = (True, 25) if n % 6 >= 4 else (False, None)      # 5 s rounds: 10 s of each
        took = self.moved_after(300, flaky)
        self.assertIsNotNone(took)
        self.assertLessEqual(took, 120)                           # 95 s; health at 120 s per check: 160 s
        self.assertEqual(self.w.nft.elements("gw_route"), {"10.77.1.10": 0x102})
        self.assertFalse(exits.load_snapshot()["exits"][self.vid]["alive"])     # merge says the same, the same round

    def test_a_slow_round_does_not_judge_the_frozen_probe(self):
        """П1: the probes and the lock of a round took 12 s — merge reads the frozen probe 12 s older than ``_rechecks``
        did; the own probe is due RECHECK_LEAD (20 s) before the silence: no «давно не проверял» for an exit that
        answers (with 10 s it was taken down)."""
        delay = {"s": 0}
        real = exits.probe

        def slow(*a, **kw):
            self.now += delay["s"]
            delay["s"] = 0
            return real(*a, **kw)
        p = mock.patch.object(exits, "probe", side_effect=slow)
        p.start()
        self.addCleanup(p.stop)
        self.w.curl.try_at = int(self.now) + 1
        self.round(5)                                             # first seen now
        for _ in range(7):
            self.round(5)                                         # 35 s
        delay["s"] = 12
        self.round(14)                                            # _rechecks at 49 s, merge at 61 s
        for _ in range(10):
            self.round(5)
        rec = exits.load_snapshot()["exits"][self.vid]
        self.assertTrue(rec["alive"])
        self.assertNotIn("давно не проверял", self.log())
        self.assertEqual(self.w.nft.elements("gw_route"), {"10.77.1.10": 0x301})


class LoopTest(QuietCase):
    """REV-3316-final С1: xray that dies seconds after every restart — the metrics refused, probe-<id> refused: the
    devices leave its VLESS exit in about a minute at any interval of the observatory (6238a5d9: 255 s at «Редко»,
    1215 s at 600 s)."""

    def loop(self, mode, every_s, every):
        st = state.load()
        st["gateway"]["exit_policy"]["groups"][0]["checks"]["freq"] = {"mode": mode, "every_s": every_s}
        state.save(st)
        self.w.curl.every = every
        for _ in range(30):
            self.round(5)
        self.socks = (None, None)
        t0 = self.now
        for _ in range(60):
            self.w.sysd.units[xray.UNIT]["active"] = False        # down again seconds after its restart
            self.w.sysd.units[xray.UNIT]["since_mono"] = exits._mono() - 3
            self.round(5)
            if self.w.nft.elements("gw_route") != {"10.77.1.10": 0x301}:
                return self.now - t0
        return None

    def test_rare(self):
        self.assertLessEqual(self.loop("rare", None, 122) or 999, 70)

    def test_600(self):
        self.assertLessEqual(self.loop("custom", 600, 600) or 999, 70)


class ProbeAnswerTest(FlapCase):
    def test_unknown_answer_tells_how_long_xray_runs(self):
        mono = exits._mono()
        self.w.sysd.units[xray.UNIT]["since_mono"] = mono - 12
        pool = exits.pool(self.w.runner)
        self.w.curl.observatory = {}                              # not listed yet: unknown
        self.assertEqual(exits.probe(self.w.runner, pool, only={self.vid})[self.vid]["xray_up"], 12)
        self.w.sysd.units[xray.UNIT]["active"] = False            # the metrics silent: unknown, no pause (С1)
        got = exits.probe(self.w.runner, pool, only={self.vid})[self.vid]
        self.assertIsNone(got["alive"])
        self.assertNotIn("xray_up", got)
        self.w.sysd.units[xray.UNIT]["active"] = True
        self.w.curl.observatory = {"gx-" + self.vid: True}        # a definite answer: no pause to know of
        self.assertNotIn("xray_up", exits.probe(self.w.runner, pool, only={self.vid})[self.vid])


class ObsNoteTest(FlapCase):
    def test_told_once_and_its_end_once(self):
        lines = []
        collect._obs_frozen_note({"obs_s": 10, "obs_frozen": 55}, lines.append, 100.0)
        collect._obs_frozen_note({"obs_s": 10, "obs_frozen": 65}, lines.append, 110.0)
        collect._obs_frozen_note({"obs_s": 10}, lines.append, 120.0)          # the metrics silent: nothing to tell
        self.assertEqual(len(lines), 1)
        self.assertIn("не обновлял проверки выходов VLESS 55 с", lines[0])
        collect._obs_frozen_note({"obs_s": 10, "obs_frozen": None}, lines.append, 130.0)
        collect._obs_frozen_note({"obs_s": 10, "obs_frozen": None}, lines.append, 140.0)
        self.assertEqual(len(lines), 2)
        self.assertIn("снова проверяет", lines[1])

    def test_metrics_silent_tell_nothing_of_the_observatory(self):
        self.w.curl.try_at = int(self.now) + 1
        for _ in range(12):
            self.round(5)
        self.w.sysd.units[xray.UNIT]["active"] = False           # the metrics refused: no «снова проверяет»
        pr = collect.probe_round(self.w.runner)
        self.assertNotIn("obs_frozen", pr)


class NodeCheckTest(unittest.TestCase):
    def test_a_rechecked_exit_is_fresh(self):
        """A foreign exit answered by its own probe this round (no ``try_age``) — the network of the node is not
        suspected: no direct probe every round while the observatory is silent."""
        rows = [{"id": "e-0000000001", "kind": "xray", "role": "abroad", "tag": "gx-e-0000000001"}]
        pol = P.default_doc("compat")
        pol["groups"][0]["tiers"][0]["exits"] = ["e-0000000001"]
        probed = {"e-0000000001": {"alive": True, "detail": "x"}}
        plan = {"only": {"e-0000000001"}, "socks": {}, "rechecked": {"e-0000000001"}}
        with mock.patch.object(exits, "direct_probe", return_value=True) as dp:
            got = collect.node_check(rows, probed, pol, plan)
        self.assertFalse(got["checked"])
        dp.assert_not_called()
        plan["rechecked"] = set()
        with mock.patch.object(exits, "direct_probe", return_value=True):
            self.assertTrue(collect.node_check(rows, probed, pol, plan)["checked"])   # the frozen probe: suspected


class NoVlessTest(FlapCase):
    def test_a_node_without_xray_exits_is_untouched(self):
        from tests.test_gw_ops import write_pool, awg_line
        write_pool([awg_line(2)])
        with mock.patch.object(exits, "socks_probe") as sp, \
                mock.patch.object(collect, "_rechecks", wraps=collect._rechecks) as rc:
            for _ in range(10):
                pr = collect.probe_round(self.w.runner)
        sp.assert_not_called()
        rc.assert_not_called()
        self.assertNotIn("obs_frozen", pr)
        self.assertIsNone(pr.get("obs_s"))


if __name__ == "__main__":
    unittest.main()
