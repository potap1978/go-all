"""П8 (3.3.7.15, OBS-3315-1822): заметка «Скачать мои новые настройки» (F7) и «Выдать» в любом порядке со сменой
порта, авто-откатом и сменой сети шлюза. Путь настоящий: ``ops.issue_preview`` → ``ops.inbound_settings`` через
``pending.guard`` (администратор — Телефон в пуле WG, окно 2 мин) → ``pending.expire`` (авто-откат настоящим
``inbound_settings_undo``) → ``ops.issue`` («Выдать»).

Дыра (С5, С7, С8 — падают без правки): «Выдать» не гасил живую заметку F7, и применение той же смены в 15 мин снимало
пометку с устройства, у которого после «Выдать» старые настройки, — оно не подключится, «Ждут новых настроек» молчит.
"""

import json
import os
import time

from kaskad import state
from kaskad.gw import model, ops, pending, reissue
from tests.test_r15_net_base import NetCase

NEW = 51826


class PreviewThenGiveTest(NetCase):
    def setUp(self):
        super().setUp()
        r = self.w.runner
        self.laptop = self.did                          # «Ноутбук» NetCase
        self.phone = ops.device_add(r, self.uid, "Телефон", kind="phone", platform="android",
                                    access=["wg"])["device"]["id"]
        self.tv = ops.device_add(r, self.uid, "ТВ", kind="tv", platform="other", access=["wg"])["device"]["id"]
        self.pip = self.dev(self.phone)["ips"]["wg"]
        self.p0 = self.wgport()

    # ── helpers ──
    def who(self):
        return {"via": "panel", "ip": self.pip}         # панель из туннеля Телефона: окно подтверждения F7

    def wgport(self):
        return model.inbound(state.load(), "wg")["port"]

    def marks(self):
        return reissue.load().get("wg", {})

    def note(self):
        p = ops.preview_path()
        if not os.path.exists(p):
            return None
        with open(p, encoding="utf-8") as f:
            return json.load(f).get("wg")

    def f7(self, port=NEW):
        return ops.issue_preview(self.w.runner, None, "wg", {"port": port}, who=self.who())

    def put(self, port=NEW):
        return ops.inbound_settings(self.w.runner, "wg", port=port, yes=True, who=self.who())

    def expire(self, res):
        p = res["pending"]
        self.assertIsNotNone(p, "администратор в пуле WG: окно подтверждения")
        self.assertEqual(pending.expire(self.w.runner, p["token"], now=p["deadline"] + 1)["done"], "reverted")
        self.assertEqual(self.wgport(), self.p0)

    def give(self, dev=None):
        ops.issue(self.w.runner, dev or self.phone, inbound="wg", where="panel")

    def assert_hard(self, dev):
        m = self.marks().get(dev)
        self.assertIsNotNone(m, "нет пометки")
        self.assertEqual((m["what"], m["hard"]), (["port"], True))

    # ── порядок стенда R.5 и его варианты: так было и до П8 ──
    def test_s1_stand_order_names_the_phone(self):
        """F7 → применить → авто-откат → «Выдать» (51820) → повтор без нового F7: Телефон назван и жёсткий."""
        self.f7()
        r = self.put()
        self.assertNotIn("Телефон", r["text"])                         # первое применение: F7 засчитан
        self.assertIsNone(self.note())                                 # заметка одноразовая
        self.expire(r)
        self.assertIsNone(self.note())                                 # откат её не возвращает
        self.assert_hard(self.phone)                                   # у Телефона 51826, сервер снова 51820
        self.give()
        self.assertNotIn(self.phone, self.marks())
        r = self.put()
        self.assertIn("Телефон", r["text"])
        self.assert_hard(self.phone)

    def test_s2_a_new_preview_after_give_counts(self):
        """Перед повтором снова F7 на тот же порт (после «Выдать»): Телефон скачал 51826 — без пометки (наблюдение
        18:22 — так)."""
        self.f7()
        self.expire(self.put())
        self.give()
        self.f7()
        r = self.put()
        self.assertNotIn("Телефон", r["text"])
        self.assertNotIn(self.phone, self.marks())
        self.assert_hard(self.laptop)
        self.assert_hard(self.tv)

    def test_s3_give_inside_the_window(self):
        """«Выдать» в окне (51826) → откат: Телефон жёсткий; повтор 51826 — его файл несёт 51826: не назван, пометка
        снята (3.3.7.25 E-a; до неё — «безопасная сторона» REV-3315-p4 П-2 A→B→A). Ноутбук и ТВ (51820) — жёсткие."""
        self.f7()
        r = self.put()
        self.give()
        self.expire(r)
        self.assert_hard(self.phone)
        r = self.put()
        self.assertNotIn("Телефон", r["text"])
        self.assertNotIn(self.phone, self.marks())
        self.assert_hard(self.laptop)
        self.assert_hard(self.tv)

    def test_s4_no_give(self):
        """F7 (51826) → откат → повтор 51826: файл Телефона из F7 несёт 51826 — не назван (3.3.7.25 E-a)."""
        self.f7()
        self.expire(self.put())
        self.assert_hard(self.phone)
        r = self.put()
        self.assertNotIn("Телефон", r["text"])
        self.assertNotIn(self.phone, self.marks())
        self.assert_hard(self.laptop)

    def test_s6_a_stale_note(self):
        self.f7()
        p = ops.preview_path()
        with open(p, encoding="utf-8") as f:
            doc = json.load(f)
        doc["wg"]["at"] -= ops.PREVIEW_TTL + 1
        with open(p, "w", encoding="utf-8") as f:
            json.dump(doc, f)
        r = self.put()
        self.assertIn("Телефон", r["text"])
        self.assert_hard(self.phone)

    # ── П8: «Выдать» гасит живую заметку своего устройства (без правки падают) ──
    def test_s5_give_after_preview_takes_the_note(self):
        """F7 51826, окно закрыли без «Применить» → «Выдать» Телефону (у него 51820) → применение 51826 в 15 мин:
        Телефон назван и жёсткий."""
        self.f7()
        self.give()
        self.assertIsNone(self.note())
        r = self.put()
        self.assertIn("Телефон", r["text"])
        self.assert_hard(self.phone)

    def test_s7_refused_apply_then_give(self):
        """Применение отказано 409 (ждёт другой вид) — заметку не тратит; «Выдать» её гасит; применение — пометка."""
        self.f7()
        pending.arm(self.w.runner, "awg2", "a-other", self.who(), time.time())
        with self.assertRaises(pending.Refused):
            self.put()
        self.assertIsNotNone(self.note())
        self.assertEqual(self.wgport(), self.p0)
        pending.disarm(self.w.runner)
        self.give()
        r = self.put()
        self.assertIn("Телефон", r["text"])
        self.assert_hard(self.phone)

    def test_s8_net_base_give_after_preview(self):
        """F6: F7 на новую сеть → «Выдать» (старая сеть) → смена сети: у Телефона жёсткая ``net``."""
        ops.issue_preview(self.w.runner, None, "wg", {"base": "10.78.0.0/16"}, who=self.who())
        self.give()
        res = ops.net_base(self.w.runner, "10.78.0.0/16", yes=True)
        m = self.marks().get(self.phone)
        self.assertIsNotNone(m)
        self.assertEqual((m["what"], m["hard"]), (["net"], True))
        self.assertIn(self.phone, [r["id"] for r in res["reissue"]["wg"]])

    def test_a_give_of_another_device_keeps_the_note(self):
        """«Выдать» Ноутбуку не трогает заметку Телефона: применение той же смены его по-прежнему засчитывает."""
        self.f7()
        self.give(self.laptop)
        self.assertEqual(self.note()["device"], self.phone)
        r = self.put()
        self.assertNotIn("Телефон", r["text"])
        self.assertNotIn(self.phone, self.marks())
        self.assert_hard(self.laptop)

    # ── REV-3315-p8 З-1, З-2, З-4: the invariants of П8 the module did not hold (the mutations «``_preview_forget`` out
    # of ``if mark:``» and «``doc.pop(kind)`` → ``doc.clear()``» passed every test above), the own words of the journal
    # when the note could not be removed, the flock of issue-preview.json (the bot, CLI and the wizard give without the
    # state lock) ──
    def doc(self):
        if not os.path.exists(ops.preview_path()):
            return {}
        with open(ops.preview_path(), encoding="utf-8") as f:
            return json.load(f)

    def put_doc(self, doc):
        with open(ops.preview_path(), "w", encoding="utf-8") as f:
            json.dump(doc, f)

    def other(self):
        return [k for k in model.INBOUND_KINDS if k != "wg"][0]

    def test_r1_a_note_of_another_kind_of_the_same_device_stays(self):
        self.f7()
        doc = self.doc()
        doc[self.other()] = dict(doc["wg"])
        self.put_doc(doc)
        self.give()
        doc = self.doc()
        self.assertNotIn("wg", doc)
        self.assertIn(self.other(), doc, "«Выдать» WG took the note of another protocol")

    def test_r2_without_mark_the_note_stays(self):
        """The subscription and «Показать» of /p/ (``mark=False``) are no «Выдать»: the note of F7 counts as before."""
        self.f7()
        ops.issue(self.w.runner, self.phone, inbound="wg", where="page", mark=False)
        self.assertIsNotNone(self.note(), "mark=False took the note")
        r = self.put()
        self.assertNotIn("Телефон", r["text"])
        self.assertNotIn(self.phone, self.marks())

    def test_r5_a_failed_removal_never_fails_the_issue_and_says_so(self):
        """issue-preview.json cannot be written: «Выдать» still gives and takes the mark off; the journal says the
        note stayed (its own key, RU and EN), not «the mark stays» of ``_preview_note``."""
        from unittest import mock
        from kaskad import util
        from kaskad.i18n import tr
        self.f7()
        reissue.mark("wg", [self.phone], ["port"], True)
        seen = {}
        real = util.log_tr

        def log_tr(key, **kw):
            seen[key] = kw
            return real(key, **kw)

        def refuse(doc):
            raise OSError(30, "Read-only file system")
        with mock.patch.object(util, "log_tr", log_tr), mock.patch.object(ops, "_preview_write", refuse):
            got = ops.issue(self.w.runner, self.phone, inbound="wg", where="panel")
        self.assertTrue(got["items"])
        self.assertNotIn(self.phone, self.marks())
        self.assertIsNotNone(self.note(), "the note stayed — the journal must say so")
        self.assertIn("gw_ops.log.preview_forget", seen)
        self.assertNotIn("gw_ops.log.preview_note", seen)
        kw = seen["gw_ops.log.preview_forget"]
        for lang, word in (("ru", "не удалось убрать"), ("en", "wasn’t removed")):
            text = tr("gw_ops.log.preview_forget", lang, **kw)
            self.assertIn(word, text)
            # REV-3316-b1 П-2: the minutes from PREVIEW_TTL, not «15» written by hand
            self.assertIn(" %d " % (ops.PREVIEW_TTL // 60), text)
            self.assertNotIn("{min}", text)

    def test_r5_the_minutes_of_the_journal_follow_preview_ttl(self):
        """REV-3316-b1 П-2: another PREVIEW_TTL — another number of minutes in the line of the journal."""
        from unittest import mock
        from kaskad import util
        from kaskad.i18n import tr
        self.f7()
        reissue.mark("wg", [self.phone], ["port"], True)
        seen = {}

        def log_tr(key, **kw):
            seen[key] = kw

        def refuse(doc):
            raise OSError(30, "Read-only file system")
        with mock.patch.object(util, "log_tr", log_tr), mock.patch.object(ops, "_preview_write", refuse), \
                mock.patch.object(ops, "PREVIEW_TTL", 600):
            ops.issue(self.w.runner, self.phone, inbound="wg", where="panel")
        kw = seen["gw_ops.log.preview_forget"]
        self.assertIn(" 10 мин", tr("gw_ops.log.preview_forget", "ru", **kw))
        self.assertIn(" 10 min", tr("gw_ops.log.preview_forget", "en", **kw))

    def test_z2_a_writer_that_read_before_the_give_does_not_bring_the_note_back(self):
        """F7 of another protocol (the panel, under the state lock) read the file, a «Выдать» of the bot (no state
        lock) took the note of Телефон, F7 wrote what it had read: without the flock the note came back and the
        application of the same change took the mark off Телефон, which holds the old settings."""
        import threading
        from unittest import mock
        self.f7()
        inside, given = threading.Event(), threading.Event()
        other = self.other()

        def slow_view(st, kind, dev_id):                # F7 between its read and its write
            inside.set()
            given.wait(0.5)
            return {"ports": {"port": 1}}
        with mock.patch.object(ops, "_client_view", slow_view):
            t = threading.Thread(target=ops._preview_note, args=(other, self.laptop, state.load()))
            t.start()
            self.assertTrue(inside.wait(5))
            self.give()                                 # «Выдать» of the bot: ``ops.issue`` → ``mark_given``
            given.set()
            t.join(5)
        doc = self.doc()
        self.assertIn(other, doc)                       # the note of F7 of another protocol is written
        self.assertNotIn("wg", doc, "the note of Телефон came back")
        r = self.put()
        self.assertIn("Телефон", r["text"])
        self.assert_hard(self.phone)
