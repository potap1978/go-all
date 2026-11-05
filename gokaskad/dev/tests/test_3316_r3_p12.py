"""3.3.7.16 r3 п. 12 (на решение владельца) — как на доске, своим коммитом и своим файлом тестов: откат — git revert
одного коммита (REV-3316-pull-r3 Н3), этот файл уходит вместе с ним."""

import unittest

from tests.test_3316_pull_r3 import read


class OwnerChoice12Test(unittest.TestCase):
    def test_r3_12_narrow_table_shows_only_the_square(self):
        """п. 12: в таблице уже 720 — у метки группы только квадрат с буквами (имя — в title метки)."""
        css = read("levels.css")
        self.assertIn("@container xt (max-width: 719.98px) { .lv-ugt { padding: 0 3px; } .lv-ugt > span:last-child { display: none; } }", css)
        self.assertIn('class: "lv-ugt", title: t("ug.tagTip"', read("app.js"))


if __name__ == "__main__":
    unittest.main()
