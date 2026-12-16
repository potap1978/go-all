"""3.3.7.16 r3 п. 16 (на решение владельца) — как на доске, своим коммитом и своим файлом тестов: откат — git revert
одного коммита (REV-3316-pull-r3 Н3), этот файл уходит вместе с ним."""

import unittest

from tests.test_3316_pull_r3 import read, rule


class OwnerChoice16Test(unittest.TestCase):
    def test_r3_16_row_count_label_and_the_block_under_the_columns(self):
        """п. 16: число строк — отдельной меткой справа от заголовка (прямой ребёнок кнопки, без «·»), только у свёрнутого.
        Блок под тремя столбцами окна «Как подключить…» (доска) не перенесён: окно 1440×900 с iPhone прокручивалось на 46 px
        (T-it1b п. 4–5, tests.test_ui4_people test_give_in_one_press); блок — во 2-м столбце под ссылкой, решение за владельцем."""
        sr, app, css = read("pages/sub-recipe.js"), read("app.js"), read("levels.css")
        self.assertIn('el("span", { text: t("sr.app") }), el("span", { class: "lv-app__sum", text: tn("sr.appN", n) })', sr)
        self.assertIn('"sr.appN": "{n} строка|{n} строки|{n} строк"', read("pages/sub-recipe-i18n-ru.js"))
        self.assertIn('"sr.appN": "{n} line|{n} lines"', read("pages/sub-recipe-i18n-en.js"))
        self.assertIn("display: none", rule(css, ".lv-app:not(.is-closed) > .lv-app__h > .lv-app__sum") or "")
        self.assertIsNone(rule(css, ".kk-iss__body--sub > .kk-iss__app"))
        self.assertIn('const link = el("div", {}, sh(phone ? 1 : 2, t("pp.sharedSub"), ""), individual, box, gapp.el);', app)
        self.assertIn('...(phone ? [link, catalog] : [catalog, link])', app)


if __name__ == "__main__":
    unittest.main()
