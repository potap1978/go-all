"""3.3.7.16 r3 п. 17 (на решение владельца) — как на доске, своим коммитом и своим файлом тестов: откат — git revert
одного коммита (REV-3316-pull-r3 Н3), этот файл уходит вместе с ним."""

import unittest

from tests.test_3316_pull_r3 import read, rule


class OwnerChoice17Test(unittest.TestCase):
    def test_r3_17_level_fields_not_wider_than_880(self):
        """п. 17: поля уровня (lv-flds) — не шире 880, как формы части: на 2560 действия стоят там же, где на 1440."""
        self.assertIn("max-width: 880px", rule(read("levels.css"), ".lv-flds") or "")


if __name__ == "__main__":
    unittest.main()
