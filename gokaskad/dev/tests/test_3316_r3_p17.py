"""3.3.7.16 r3 п. 17 (на решение владельца) — как на доске, своим коммитом и своим файлом тестов: откат — git revert
одного коммита (REV-3316-pull-r3 Н3), этот файл уходит вместе с ним."""

import unittest

from tests.test_3316_pull_r3 import read, rule


class OwnerChoice17Test(unittest.TestCase):
    def test_r3_17_level_fields_span_the_card(self):
        """п. 17 пересмотрен владельцем 11.12 (3.4): поля уровня (lv-flds) и таблица уровней (ko-blk) — на всю ширину
        карточки, без колпака 880; действия — у правого края (колонка auto последней)."""
        lv = rule(read("levels.css"), ".lv-flds") or ""
        self.assertNotIn("max-width", lv)
        self.assertIn("grid-template-columns: minmax(8.5rem, 12.5rem) minmax(0, 1fr) auto", lv)
        self.assertNotRegex(rule(read("styles.css"), ".ko-blk > *") or "", r"max-width:(?!\s*none)")
        self.assertNotIn("max-width", rule(read("styles.css"), ".kk-part--form > *") or "")
        self.assertNotIn("max-width", rule(read("styles.css"), ".kk-eg-body--form > *") or "")


if __name__ == "__main__":
    unittest.main()
