"""HUNT-user 15.11 (k3/handoff/HUNT-user-2026-11-15.md), the words a person read wrong:

* U-5: «Ни один выход пула не работает: клиенты …» — «пул» and «клиенты» are not words of the panel;
* U-15: the tracer said «ya.ru — список «напрямую» (категория whitelist)» — a list that is no brand gets its words;
  the card said «своё у устройства», its confirm «свой у устройства» — one word now;
* U-18: the filter «На паузе» with nobody paused said «Ищем по имени пользователя…» — no search was typed;
* U-20: «Панель его не хранит» under a key the page /p/ shows any time — not true;
* U-12: a new user came >2 s after «Создать» with no word — «Применяю изменения…», as a new device;
* U-14: the QR of the user's page (an https:// link) said «v2RayTun, Hiddify · ссылка подписки», under it «Версия кода
  4, данных: 74 зн.»."""

import os
import re
import unittest

from kaskad.gw import live, trace
from kaskad.i18n import use_lang

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STATIC = os.path.join(ROOT, "lib", "kaskad", "panel", "static")


def js_text(name, key):
    with open(os.path.join(STATIC, name), encoding="utf-8") as f:
        src = f.read()
    m = re.search(r'(?m)^\s*"?%s"?: ["\'](.*?)["\'],?$' % re.escape(key), src)
    return m.group(1) if m else None


class WordsTest(unittest.TestCase):
    def test_no_pool_in_plain_words(self):
        with use_lang("ru"):
            self.assertEqual(live.NO_POOL_TEXT, "Ни один выход не работает: устройства с маршрутом через выходы заблокированы")
        with use_lang("en"):
            self.assertEqual(live.NO_POOL_TEXT, "No exit is working: devices routed through exits are blocked")

    def test_the_lists_of_the_tracer(self):
        m = {"categories": ["whitelist", "steam"], "suffix": "ya.ru", "group": "direct"}
        with use_lang("ru"):
            text = trace._match_text("ya.ru", m)
        self.assertIn("(категория белый список РФ, steam)", text)
        self.assertNotIn("whitelist", text)
        with use_lang("en"):
            self.assertIn("Russia’s whitelist, steam", trace._match_text("ya.ru", m))

    def test_one_word_for_the_own_route(self):
        self.assertEqual(js_text("i18n-ru.js", "route.sumOwnDev"), js_text("i18n-ru.js", "route.from.device"))
        self.assertEqual(js_text("i18n-ru.js", "route.sumOwnUser"), "своё у пользователя")

    def test_an_empty_filter_is_not_a_search(self):
        self.assertEqual(js_text("i18n-ru.js", "pp.nothingFilter"), "Под выбранный фильтр сейчас никто не подходит.")
        self.assertTrue(js_text("i18n-en.js", "pp.nothingFilter"))
        with open(os.path.join(STATIC, "app.js"), encoding="utf-8") as f:
            app = f.read()
        self.assertEqual(app.count('t(v.q ? "pp.nothingText" : "pp.nothingFilter")'), 2)

    def test_the_key_foot_says_what_is_true(self):
        for name in ("give-i18n-ru.js", "give-i18n-en.js"):
            foot = js_text(name, "footAdmin")
            self.assertTrue(foot, name)
            self.assertNotIn("не хранит", foot)
            self.assertNotIn("store", foot)


    def test_the_new_user_has_its_banner(self):
        self.assertIn('act(() => API.users.add(b), { busy: t("ib.applying"), ok: t("pp.userAdded")', self.app())

    def test_the_qr_of_the_page(self):
        app = self.app()
        self.assertIn('qrCard([String(p.url)], u.name, { label: "qr.forPage" })', app)
        self.assertNotIn("issue.qrInfo", app)
        self.assertEqual(js_text("i18n-ru.js", "qr.forPage"), "Камера телефона · откроет страницу пользователя")
        self.assertNotIn("Hiddify", js_text("i18n-ru.js", "qr.forUrl"))

    def app(self):
        with open(os.path.join(STATIC, "app.js"), encoding="utf-8") as f:
            return f.read()


if __name__ == "__main__":
    unittest.main()
