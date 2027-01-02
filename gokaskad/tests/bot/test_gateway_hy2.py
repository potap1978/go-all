"""The bot never issues Hysteria2 (D-063, SPEC-stage1-hy2-inbound §5 «Бот», Р5): on the issue button of a device whose
issue comes out as Hysteria2 — a hint RU+EN «the panel or the person's page /p/» and the buttons of its other inbounds
(Hysteria2 is not among them); no hysteria2:// link and no QR in any message."""

import time
from unittest import mock

from kaskad.gw import inlog, ops, reissue
from tests.bot.botcase import BotMixin
from tests.bot.test_gateway import GwBotCase
from tests.test_gw_hy2 import Hy2Case

LINK = "hysteria2://SECRETAUTH0123456789abcdef@203.0.113.10:443/?sni=203.0.113.10#x"


def fake_issue(available):
    def issue(runner, ref, inbound=None, os_name=None, where="menu", mark=True, host=None, **kw):    # st=, m= (Sh2 №5)
        kind = inbound or "hy2"
        return {"ok": True, "kind": kind, "name": "Телефон", "os": "android", "available": list(available),
                "howto": ["step"], "support": {}, "alternatives": [],
                "items": [{"format": "link", "title": "Hysteria2", "body": LINK, "filename": None, "notes": []},
                          {"format": "qr", "title": "QR", "body": [LINK], "filename": None, "notes": []}]}
    return issue


class Hy2BotTest(GwBotCase):
    def setUp(self):
        super(Hy2BotTest, self).setUp()
        self.gateway_on()
        self.make_app()

    def sent_texts(self):
        return [m.text or "" for m in self.tg.sent("sendMessage", "sendDocument", "sendPhoto")]

    def test_the_default_hysteria2_gives_the_hint_and_the_other_inbounds(self):
        with mock.patch.object(ops, "issue", fake_issue(["hy2", "vless"])):
            self.press("gwi:" + self.did)
        self.assertIn("Hysteria2 выдаётся в панели («Выдать настройки») или на странице пользователя /p/.", self.last_text())
        btns = self.buttons()
        self.assertIn("gwis:%s:vless" % self.did, [d for _, d in btns])
        self.assertNotIn("gwis:%s:hy2" % self.did, [d for _, d in btns])
        self.assertIn("gwd:" + self.did, [d for _, d in btns])
        self.assertFalse(any("hysteria2://" in t or "SECRETAUTH" in t for t in self.sent_texts()))
        self.assertEqual(self.tg.sent("sendPhoto"), [])                     # no QR either

    def test_only_hysteria2_gives_the_hint_and_back(self):
        with mock.patch.object(ops, "issue", fake_issue(["hy2"])):
            self.press("gwis:%s:hy2" % self.did)
        self.assertIn("/p/", self.last_text())
        self.assertEqual([d for _, d in self.buttons()], ["gwd:" + self.did])
        self.assertFalse(any("hysteria2://" in t for t in self.sent_texts()))

    def test_the_hint_in_english(self):
        from kaskad.i18n import tr
        self.assertEqual(tr("bot.gw.hy2_elsewhere", "en"),
                         "Hysteria2 is issued in the panel (\"Issue settings\") or on the user’s /p/ page.")

    def test_vless_is_issued_as_before(self):
        with mock.patch.object(ops, "issue", fake_issue(["vless", "hy2"])):
            self.press("gwis:%s:vless" % self.did)
        self.assertNotIn("/p/", self.last_text())
        self.assertNotIn("gwis:%s:hy2" % self.did, [d for _, d in self.buttons()])



class Hy2KeepsTheMarkTest(BotMixin, Hy2Case):
    """REV-3315-p8 З-3: «Выдать настройки» in the bot, the issue comes out as Hysteria2 — the bot shows only «в панели
    или на /p/», no record: the mark «ждут новых настроек» and the note of F7 («Скачать мои новые настройки») of the
    device stay, «выдали — подключился ли кто-нибудь» does not start. Before the fix ``ops.issue`` (``mark=True``) took
    them off with nothing given. A protocol the bot does give — taken off as before. Real adapters, real marks."""

    def setUp(self):
        super(Hy2KeepsTheMarkTest, self).setUp()
        self.runner = self.w.runner
        self.bot_setup()
        self.install()                                  # Hysteria2 and the user «Мама»
        rc, _, err = self.run_json("gw", "inbound", "install", "wg")
        self.assertEqual(rc, 0, err)
        self.did = self.add_device(platform="ios", access="hy2,wg")["id"]
        for kind in ("hy2", "wg"):
            reissue.mark(kind, [self.did], ["port"], True)
        ops._preview_write(dict((k, {"device": self.did, "at": int(time.time()), "view": {"ports": {"port": 1}}})
                                for k in ("hy2", "wg")))
        self.make_app()

    def marked(self, kind):
        return self.did in reissue.load().get(kind, {})

    def noted(self, kind):
        return kind in ops._preview_read()

    def issued(self, kind):
        return bool((inlog._read_seen().get(kind) or {}).get("issued"))

    def test_hysteria2_by_default_keeps_the_mark_and_the_note(self):
        self.assertEqual(ops._first_offer("ios", ["hy2", "wg"]), "hy2")      # iOS: the issue comes out as Hysteria2
        self.press("gwi:" + self.did)
        self.assertIn("/p/", self.last_text())
        self.assertFalse(any("hysteria2://" in (m.text or "") for m in self.tg.sent("sendMessage", "sendDocument")))
        self.assertTrue(self.marked("hy2"), "the bot took the mark of Hysteria2 off with nothing given")
        self.assertTrue(self.noted("hy2"), "the note of F7 of Hysteria2 went")
        self.assertFalse(self.issued("hy2"))
        self.assertTrue(self.marked("wg") and self.noted("wg"))

    def test_a_protocol_the_bot_gives_is_taken_off_as_before(self):
        self.press("gwis:%s:wg" % self.did)
        self.assertTrue(self.tg.sent("sendDocument"))                       # the .conf went to the chat
        self.assertFalse(self.marked("wg"))
        self.assertFalse(self.noted("wg"))
        self.assertTrue(self.issued("wg"))
        self.assertTrue(self.marked("hy2") and self.noted("hy2"))          # another protocol: untouched

    def test_a_platform_that_cannot_keeps_the_mark(self):
        """The table of support says «none» for the pair: the bot shows no record and no step — no «выдали» either."""
        from kaskad.gw import install_apps
        none = {"level": "none", "hints": ["iOS не поддерживает WireGuard. Подойдёт: VLESS."]}
        with mock.patch.object(install_apps, "support", lambda *a, **kw: dict(none)):
            self.press("gwis:%s:wg" % self.did)
        self.assertEqual(self.tg.sent("sendDocument"), [])
        self.assertTrue(self.marked("wg"))
        self.assertTrue(self.noted("wg"))
        self.assertFalse(self.issued("wg"))

    # REV-3316-b1 З-1: the mark goes only once a record really reached the chat — Telegram refusing the records, the
    # header or the connection keeps it (before: ``mark_given`` before ``ctx.send`` — nothing delivered, mark gone)

    def done_text(self):
        return [m.text or "" for m in self.tg.sent("sendMessage")][-1]

    def test_wg_conf_refused_by_telegram_keeps_the_mark(self):
        self.tg.fail("sendDocument", status=400, description="Bad Request: file is too big", times=50)
        self.press("gwis:%s:wg" % self.did)
        self.assertEqual(self.tg.sent("sendDocument"), [])
        self.assertTrue(self.marked("wg"), "nothing delivered, the mark of WG went")
        self.assertTrue(self.noted("wg"))
        self.assertFalse(self.issued("wg"))
        self.assertNotIn("Готово: 1", self.done_text())                    # «Готово» counts what went, not the records

    def test_head_refused_keeps_the_mark(self):
        self.tg.fail("sendMessage", status=400, description="Bad Request: x", times=50,
                     when=lambda p: "WireGuard" in str(p.get("text", "")))
        self.press("gwis:%s:wg" % self.did)
        self.assertEqual(self.tg.sent("sendDocument"), [])
        self.assertTrue(self.marked("wg"), "head refused, nothing delivered, the mark of WG went")
        self.assertTrue(self.noted("wg"))

    def test_head_without_an_answer_keeps_the_mark(self):
        """NetworkError (the connection dropped) is not an ApiError: the job falls, the mark stays."""
        self.tg.fail("sendMessage", times=50, drop=True, when=lambda p: "WireGuard" in str(p.get("text", "")))
        self.press("gwis:%s:wg" % self.did)
        self.assertEqual(self.tg.sent("sendDocument"), [])
        self.assertTrue(self.marked("wg"), "no answer to the head, nothing delivered, the mark of WG went")

    def test_only_the_note_that_the_qr_was_not_drawn_keeps_the_mark(self):
        """The .conf refused, the QR not drawn (no qrencode): the chat got only notes, no key — the mark stays."""
        from kaskad.bot import gateway as bgw
        self.tg.fail("sendDocument", status=400, description="Bad Request: file is too big", times=50)
        with mock.patch.object(bgw, "qr_png", mock.Mock(side_effect=bgw.QrMissing())):
            self.press("gwis:%s:wg" % self.did)
        self.assertTrue(self.marked("wg"))

    def test_one_record_delivered_takes_the_mark_off(self):
        """The .conf went, the QR refused: a record reached the chat — «выдали», the mark goes."""
        self.tg.fail("sendPhoto", status=400, description="Bad Request: x", times=50)
        self.press("gwis:%s:wg" % self.did)
        self.assertTrue(self.tg.sent("sendDocument"))
        self.assertFalse(self.marked("wg"))
        self.assertTrue(self.issued("wg"))
