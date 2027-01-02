"""3.3.7.17 С3 (k3/handoff/SPEC-TT-2026-11-02.md §5.3, §6.2): карточка «Домен и сайт › Общий порт 443» — офлайн в node.

tests/panel/test_sni443_card.mjs — static/pages/sni443.js на подменённых el/U/K: схема «кто на 443», получатели за
разборщиком, включение только через окно после 409 confirm и тот же запрос с yes, выключение без окна (с окном —
пока TrustTunnel «на 443»), stale, отказы, обрыв ответа на вкладке на домене — ожидание итога (REV-C3 С-1).
Без node — пропуск."""
import os
import shutil
import subprocess
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))


@unittest.skipUnless(shutil.which("node"), "нет node: карточка общего 443 не проверена")
class Sni443JsTest(unittest.TestCase):
    def test_card(self):
        r = subprocess.run(["node", os.path.join(HERE, "test_sni443_card.mjs")], stdout=subprocess.PIPE,
                           stderr=subprocess.STDOUT, timeout=120, cwd=ROOT)
        out = r.stdout.decode("utf-8", "replace")
        self.assertEqual(r.returncode, 0, out[-3000:])
        self.assertRegex(out, r"SNI443 CARD OK: \d+ проверок в 16 тестах")


if __name__ == "__main__":
    unittest.main()
