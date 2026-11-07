"""T-3318-recheck (stand of 3.3.7.18, k3/stand/logs/T-3318-recheck.md): the minor findings of the panel.

* Н-2: a link of a subscription in one line with the hoster's words («Ссылка подписки: https://…») — the preview of
  the form of the panel says «ссылка подписки» (it said «Не нашёл ключей…», 400) and the form adds that link alone:
  ``exits.embedded_subscription`` (the server) and ``subLine`` of ux.js (the page) take the same one link the same
  way; two links or a key beside it — not that; the wizard and the CLI keep «no keys» (``embedded`` only for the
  panel); the words of «no keys» name tt:// as the hint above the field does;
* Н-5: the own network of a protocol left empty — the hint under «Применить» speaks of the network, not of the port
  (``psBody``: ``emptyNet`` apart from ``emptyPort``), RU and EN.
"""

import json
import shutil
import unittest
from unittest import mock

from kaskad.errors import KaskadError
from kaskad.gw import exits, ops
from kaskad.i18n import tr
from tests import jsparts
from tests.fakes_gw import VLESS_A, install_parser
from tests.gwcase import GwCase
from tests.panel.panelcase import PanelCase
from tests.test_r15_view import STUBS, read, run_node

SUB = "https://sub.example.com/s/AbCdEf123"
# (the text, the link the form adds; "" — not a subscription of the form)
CASES = [
    (SUB, SUB),                                                             # as before: the line is the link
    ("Ваш сервер готов.\nСсылка подписки:\n%s\nСпасибо!" % SUB, SUB),       # as before: the link on its own line
    ("Ссылка подписки: %s" % SUB, SUB),                                     # Н-2: in one line with the words
    ("Ваш сервер готов.\nСсылка подписки: %s.\nСпасибо!" % SUB, SUB),       # the full stop of the sentence is not its
    ("Подписка (%s), удачи" % SUB, SUB),
    ("Subscription link: «%s»" % SUB, SUB),
    ("%s — спасибо за заказ" % SUB, SUB),                                   # the link first, then the words
    ("Ссылка: %s\nЗапасная: https://sub2.example.com/x" % SUB, ""),        # two links — «one link» asked
    ("Ссылка: %s\nКлюч: %s" % (SUB, VLESS_A), ""),                         # a key beside it — the keys go
    ("Ссылка: %s\n[Interface]\nPrivateKey = x" % SUB, ""),
    ("Ссылка: %s?u=vless://x" % SUB, ""),                                   # a scheme of a key inside — not that
    ("Ссылка подписки пришлём позже.", ""),                                 # no link
    # T-3318-recheck-fix2 №5 (REV-3318-recheck-fix №5): two links wherever they stand — not one subscription
    ("Ссылка: %s\nhttps://sub2.example.com/x" % SUB, ""),                  # the second on its own line
    ("%s\nЗапасная: https://sub2.example.com/x" % SUB, ""),                # the first on its own line
    ("%s\nhttps://sub2.example.com/x" % SUB, ""),
    ("Ссылки: %s https://sub2.example.com/x" % SUB, ""),                    # two in one line
    ("Ссылка: httpſ://sub.example.com/s", ""),                             # №6: «ſ» is no «s» (re.A)
]
ONE_SUB = {"ru": "Вставьте одну ссылку подписки — отдельно от ключей и других ссылок.",
           "en": "Paste one subscription link — apart from keys and other links."}


class EmbeddedSubscriptionTest(unittest.TestCase):
    def test_the_one_link_of_the_words(self):
        for text, want in CASES:
            self.assertEqual(exits.embedded_subscription(text), want, text)

    @unittest.skipUnless(shutil.which("node"), "node is needed")
    def test_the_page_takes_the_same_link(self):
        """The twin of the server: ``subLine`` of ux.js gives the link ``POST /api/gw/exit-subs`` gets."""
        out = run_node(jsparts.function(read("ux.js"), "subLine") + "\nconsole.log(JSON.stringify(%s.map(subLine)));"
                       % json.dumps([t for t, _ in CASES]))
        self.assertEqual(list(zip([t for t, _ in CASES], out)), [(t, w) for t, w in CASES])


class PreviewTest(GwCase):
    def setUp(self):
        super().setUp()
        install_parser()

    def test_the_panel_hears_a_subscription(self):
        text = "Ваш сервер готов.\nСсылка подписки: %s.\nСпасибо!" % SUB
        got = ops.exit_preview(self.w.runner, text, embedded=True)
        self.assertEqual((got["subscription"], got["items"], got["text"]), (True, [], exits.SUBSCRIPTION_TEXT))
        self.assertNotIn(SUB, json.dumps(got, ensure_ascii=False))            # the link is never in the answer

    def test_the_wizard_and_the_cli_as_before(self):
        with self.assertRaises(KaskadError) as c:
            ops.exit_preview(self.w.runner, "Ссылка подписки: %s" % SUB)
        self.assertEqual(str(c.exception), tr("gw_exits.preview.no_keys"))

    def test_a_key_beside_the_link_is_a_key(self):
        got = ops.exit_preview(self.w.runner, "Ссылка: %s\n%s" % (SUB, VLESS_A), embedded=True)
        self.assertEqual((got["subscription"], len(got["items"])), (False, 1))
        with self.assertRaises(KaskadError):        # a key inside the words: the parser finds none — no subscription
            ops.exit_preview(self.w.runner, "Ссылка: %s\nКлюч: %s" % (SUB, VLESS_A), embedded=True)

    def test_two_links_no_keys(self):
        with self.assertRaises(KaskadError):
            ops.exit_preview(self.w.runner, "А: %s\nБ: https://sub2.example.com/x" % SUB, embedded=True)

    def test_two_links_one_link_asked_as_the_form_asks(self):
        """T-3318-recheck-fix2 №5: two links — on their own lines, one of them or none, in one line — the form of the
        panel hears «Вставьте одну ссылку подписки», the words of the form itself (ux.js ``ei.oneSub``), RU and EN;
        a link line beside a key — the same. The wizard and the CLI as before; «httpſ://» is no link (№6)."""
        sub2 = "https://sub2.example.com/x"
        for text in ("%s\n%s" % (SUB, sub2), "Ссылка: %s\n%s" % (SUB, sub2), "%s\nЗапасная: %s" % (SUB, sub2),
                     "А: %s\nБ: %s" % (SUB, sub2), "Ссылки: %s %s" % (SUB, sub2), "%s\n%s" % (SUB, VLESS_A)):
            with self.assertRaises(KaskadError) as c:
                ops.exit_preview(self.w.runner, text, embedded=True)
            self.assertEqual(str(c.exception), tr("gw_exits.preview.one_sub"), text)
        self.assertTrue(ops.exit_preview(self.w.runner, "%s\n%s" % (SUB, sub2))["subscription"])     # the wizard
        for lang in ("ru", "en"):
            self.assertEqual(tr("gw_exits.preview.one_sub", lang=lang), ONE_SUB[lang])
            self.assertIn('"ei.oneSub": "%s"' % ONE_SUB[lang], read("ux-i18n-%s.js" % lang))
        with self.assertRaises(KaskadError) as c:
            ops.exit_preview(self.w.runner, "httpſ://sub.example.com/s", embedded=True)
        self.assertEqual(str(c.exception), tr("gw_exits.preview.no_keys"))

    def test_a_failure_of_the_pool_is_no_subscription(self):
        """REV-3318-recheck-fix №8: the pool unreadable for the preview — its error, never «a subscription»."""
        with mock.patch.object(ops, "_pool_peers", side_effect=KaskadError("пул не прочитан")):
            with self.assertRaises(KaskadError) as c:
                ops.exit_preview(self.w.runner, "Ссылка подписки: %s" % SUB, embedded=True)
        self.assertEqual(str(c.exception), "пул не прочитан")

    def test_the_words_of_no_keys_name_tt(self):
        for lang in ("ru", "en"):
            self.assertIn("tt,", tr("gw_exits.preview.no_keys", lang=lang), lang)


class PanelPreviewTest(PanelCase):
    def test_the_form_of_the_panel(self):
        install_parser()
        r = self.call("POST", "/api/gw/exits/preview", {"key": "Ссылка подписки: %s" % SUB})
        self.assertEqual(r.status, 200, r)
        doc = r.json()
        self.assertEqual((doc["subscription"], doc["items"]), (True, []))
        self.assertNotIn(SUB, json.dumps(doc, ensure_ascii=False))
        r = self.call("POST", "/api/gw/exits/preview", {"key": "А: %s\nБ: https://sub2.example.com/x" % SUB})
        self.assertEqual(r.status, 400, r)
        r = self.call("POST", "/api/gw/exits/preview", {"key": "%s\nhttps://sub2.example.com/x" % SUB},
                      headers={"X-Kaskad-Lang": "en"})
        self.assertEqual((r.status, r.json().get("error")), (400, ONE_SUB["en"]), r)


class OwnNetHintTest(unittest.TestCase):
    def test_the_hint_of_an_empty_network(self):
        js = read("app.js")
        self.assertIn('b.emptyPort ? t("ps.footOwn") : b.emptyNet ? t("ps.footOwnNet")', js)
        self.assertIn("const dis = b.bad || b.empty || !b.n || st.lock;", js)       # «Применить» stays closed
        for lang, want in (("ru", "Впишите третье число своей сети"), ("en", "Enter the third number of your network")):
            words = read("i18n-%s.js" % lang)
            self.assertIn('"ps.footOwnNet": "%s"' % want, words)
            self.assertNotIn("порт", want)

    @unittest.skipUnless(shutil.which("node"), "node is needed")
    def test_the_flags_of_the_body(self):
        js = read("app.js")
        parts = "\n".join([STUBS % read("i18n-ru.js")]
                          + [jsparts.function(js, n) for n in ("psPortVal", "psNetVal", "psBody")])
        out = run_node(parts + r"""
const port = (o) => Object.assign({ key: "p", cur: 51820, proto: null, sel: "cur", own: "", chk: null, rnd: null }, o);
const net = (o) => Object.assign({ key: "n", cur: "10.77.4.0/24", prefix: "10.77.", sel: "cur", oct: "", chk: null,
  rnd: null }, o);
const b = (groups, nets) => {
  const x = psBody({ groups, mtu: null, tls: null, nets });
  return [x.empty, x.emptyPort, x.emptyNet];
};
console.log(JSON.stringify([b([port()], [net({ sel: "own" })]), b([port({ sel: "own" })], [net()]),
  b([port({ sel: "own" })], [net({ sel: "own" })]), b([port()], [net()])]));
""")
        self.assertEqual(out, [[True, False, True], [True, True, False], [True, True, True], [False, False, False]])


if __name__ == "__main__":
    unittest.main()
