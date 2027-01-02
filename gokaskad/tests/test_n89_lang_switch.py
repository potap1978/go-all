"""Н-89 (стенд круг 12): после RU → EN «Обзор» иногда показывал ~34 сырых ключа ``ovb.*`` вместо текста.

Причина: boot() при английском сначала грузит i18n-en.js (и словари Kit), а потом ЗАМЕНЯЕТ словарь DICT ядром EN. Пока
шли эти загрузки, обработчик resize (окно меняет размер в момент загрузки) рисовал «Обзор»: часть ovb грузилась и
вливала свой словарь в старый DICT (addDict), а замена его теряла; часть уже зарегистрирована — словарь второй раз не
вливается, и ни английского, ни русского запаса у её ключей нет. Правка: resize до boot() не рисует (lastLayout ещё
пуст), а замена словаря ядра сохраняет ключи, уже влитые частями (DICT_OWNER).

Проверка — в настоящем Chrome на заглушке панели (tools/k3_lang_switch_check.mjs): сервер теста отдаёт i18n-en.js с
задержкой, страница шлёт себе resize, пока грузится; RU, затем несколько загрузок EN — в тексте страницы нет ``ovb.``."""
import functools
import json
import os
import shutil
import subprocess
import threading
import time
import unittest

from tests.test_333q_layout import ChromeServer, _Static, chrome_path

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STATIC = os.path.join(ROOT, "lib", "kaskad", "panel", "static")
CHECK = os.path.join(ROOT, "tools", "k3_lang_switch_check.mjs")
HAS_NODE = bool(shutil.which("node"))
EN_DELAY = 1.2                     # с: словарь ядра EN приходит позже части «Обзора» — окно гонки стенда


class _SlowEn(_Static):
    def do_GET(self):
        if self.path.split("?")[0].rsplit("/", 1)[-1] == "i18n-en.js":
            time.sleep(EN_DELAY)
        return super().do_GET()


class BootDictTest(unittest.TestCase):
    """Без Chrome: правка на месте — resize до boot() не рисует, замена словаря ядра EN не теряет словари частей."""

    def test_the_fix_is_in_place(self):
        with open(os.path.join(STATIC, "app.js"), encoding="utf-8") as f:
            app = f.read()
        boot = app[app.index("  async function boot() {"):app.index('    addDict("kit");')]
        self.assertIn("Object.keys(DICT_OWNER).forEach((k) => { if (DICT[k] !== undefined) next[k] = DICT[k]; });", boot)
        self.assertNotIn("DICT = Object.assign({}, window.KASKAD_I18N || {}, window.KASKAD_I18N_EN || {});", boot)
        rs = app[app.index('  window.addEventListener("resize", () => {'):]
        self.assertTrue(rs.split("\n")[1].strip().startswith("if (!lastLayout) return;"), rs[:200])


@unittest.skipUnless(HAS_NODE and chrome_path(), "нет node или Chrome: смена языка не проверена (K3_CHROME=…)")
class ChromeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        srv = ChromeServer(("127.0.0.1", 0), functools.partial(_SlowEn, directory=STATIC))
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            r = subprocess.run(["node", CHECK, "http://127.0.0.1:%d" % srv.server_address[1], chrome_path()],
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=200)
        finally:
            srv.shutdown()
            srv.server_close()
        if r.returncode:
            raise AssertionError(r.stderr.decode("utf-8", "replace")[-3000:])
        cls.r = json.loads(r.stdout.decode("utf-8").strip().splitlines()[-1])

    def test_switch_ru_to_en_has_no_raw_keys(self):
        """RU, затем 4 загрузки EN: в тексте страницы нет ``ovb.``, «Обзор» дорисован, ошибок страницы нет."""
        self.assertEqual((self.r["ru"]["lang"], self.r["ru"]["raw"]), ("ru", []))
        self.assertEqual(len(self.r["en"]), 4)
        for run in self.r["en"]:
            self.assertEqual((run["lang"], run["n"], run["raw"]), ("en", 0, []), run)
            self.assertTrue(run["filled"], run)
            self.assertTrue(run["page"].startswith("#overview"), run)
        self.assertEqual(self.r["errors"], [])

if __name__ == "__main__":
    unittest.main()
