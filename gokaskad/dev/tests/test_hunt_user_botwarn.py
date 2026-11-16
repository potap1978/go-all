"""HUNT-user 15.11 U-6: «В группе прокси бота нет годных ключей…» came as a blocking modal after a key of ANOTHER group was
added (on whatever page the person was by then): the rebuild of the pool says the standing state of the bot's proxy
every time, the panel shows every warning of the answer in a window. Adding keys never empties the bot's group — the
addition does not tell it; a deletion (it may) still does. The words are plain (no «годных ключей»), RU and EN."""

from kaskad.gw import exits, ops
from kaskad.i18n import use_lang
from tests.fakes_gw import VLESS_A, VLESS_B, write_pool
from tests.test_335_rename import key
from tests import test_335_words                    # the module: its TestCase is not collected here again
from tests.test_gw_exitsubs import SubsCase

BOT = "⚠ В группе прокси бота …\n@K3:egress_warn:tg_group_empty\n"


class BotWarnTest(SubsCase):
    add_with = test_335_words.ScriptWarningsTest.add_with

    def test_an_addition_does_not_tell_the_bot_state(self):
        write_pool([VLESS_A])
        with use_lang("ru"), self.add_with(BOT):
            doc = ops.exit_add(self.w.runner, VLESS_B)
        self.assertEqual(doc["warnings"], [])
        with use_lang("ru"), self.add_with(BOT + "⚠ Ключ #3: …\n@K3:egress_warn:vless_key:3:insecure\n"):
            doc = ops.exit_add(self.w.runner, key("новый"))
        self.assertEqual(len(doc["warnings"]), 1, doc["warnings"])         # the warning of the new key stays
        self.assertTrue(doc["warnings"][0].startswith("Ключ #3:"))

    def test_a_deletion_tells_it(self):
        write_pool([VLESS_A, VLESS_B])
        self.w.script.del_rebuild = (0, BOT)
        with use_lang("ru"):
            doc = ops.exit_del(self.w.runner, exits.exit_id(VLESS_B))
        self.assertEqual(len(doc["warnings"]), 1, doc["warnings"])
        self.assertIn("бот ходит напрямую", doc["warnings"][0])

    def test_plain_words(self):
        # REV-26-user П-5: the same line prints in kaskadctl / SSH — the panel's path is said as the panel's
        for lang, words, where in (("ru", "У бота в Telegram нет рабочего выхода", "(в панели: «Настройки › Бот и ИИ-агент»)"),
                                   ("en", "The Telegram bot has no working exit", "(in the panel: “Settings › Bot and AI agent”)")):
            with use_lang(lang):
                w = ops._script_warnings(["@K3:egress_warn:tg_group_empty"])
            self.assertEqual(len(w), 1)
            self.assertTrue(w[0].startswith(words), w)
            self.assertIn(where, w[0])
            self.assertNotIn("годных", w[0])
