"""The bot never issues TrustTunnel (SPEC-TT Р-13, as Hysteria2 D-063) and names it «TrustTunnel», never «tt»
(REV-3317-TT-V4a З-3): the button of the inbound «tt» gives the hint «the panel or /p/» and the buttons of the other
inbounds; no tt:// link and no QR in any message."""

from unittest import mock

from kaskad.bot import menus
from kaskad.gw import model, ops
from tests.bot.test_gateway import GwBotCase

LINK = "tt://?AQEBc2VjcmV0LXBhc3N3b3JkLTAxMjM0NTY3ODk"


def fake_issue(available):
    def issue(runner, ref, inbound=None, os_name=None, where="menu", mark=True, host=None, **_kw):
        return {"ok": True, "kind": inbound or "tt", "name": "Телефон", "os": "android", "available": list(available),
                "howto": ["step"], "support": {}, "alternatives": [],
                "items": [{"format": "link", "title": "TrustTunnel", "body": LINK, "filename": None, "notes": []},
                          {"format": "qr", "title": "QR", "body": [LINK], "filename": None, "notes": []}]}
    return issue


class TtTitleTest(GwBotCase):
    def test_every_kind_has_its_name(self):
        for kind in model.INBOUND_KINDS:
            self.assertNotEqual(menus.inbound_title(kind), kind, kind)
        self.assertEqual(menus.inbound_title("tt"), "TrustTunnel")


class TtBotTest(GwBotCase):
    def setUp(self):
        super(TtBotTest, self).setUp()
        self.gateway_on()
        self.make_app()

    def sent_texts(self):
        return [m.text or "" for m in self.tg.sent("sendMessage", "sendDocument", "sendPhoto")]

    def test_the_button_of_tt_gives_the_hint_and_no_link(self):
        with mock.patch.object(ops, "issue", fake_issue(["tt", "vless"])):
            self.press("gwis:%s:tt" % self.did)
        self.assertIn("TrustTunnel", self.last_text())
        self.assertIn("/p/", self.last_text())
        btns = [d for _, d in self.buttons()]
        self.assertIn("gwis:%s:vless" % self.did, btns)
        self.assertNotIn("gwis:%s:tt" % self.did, btns)
        self.assertFalse(any("tt://" in t or "c2VjcmV0" in t for t in self.sent_texts()))
        self.assertEqual(self.tg.sent("sendPhoto"), [])                     # no QR either
