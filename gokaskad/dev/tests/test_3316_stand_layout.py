"""3.3.7.16, стенд T-3316 (заметно, вёрстка 1440): строки «Списка групп» и «Шаблонов» не вылезают по вертикали.

* «Список групп»: «из шаблона «Подписка: VLESS, затем AmneziaWG (копия)»» в колонке «Подписка» шло в 4 строки и
  вылезало из строки высотой 52 px — теперь не больше двух строк, дальше многоточие (полный текст — title);
* «Шаблоны»: имя копии шло в 3 строки при пустых ≈ 240 px у «Выдан» — колонка имени шире за счёт «Выдан», имя и «Выдан»
  не больше двух строк;
* на 768–1280 высота строки 64 px из запроса @container не доходила до строк (запрос на самом контейнере xt не
  действует) — теперь задана детям, как --cols;
* детектор вёрстки: проверка lvrow и вид &tpl=long (dev-mock-cfg ?tpl=long) — ловят каждую из трёх поломок на копии
  статики (K3_LAYOUT_STATIC); без поломок те же виды зелёные (прогон 8 ширин в отчёте R-3316-stand-fix)."""

import os
import re
import shutil
import subprocess
import tempfile
import unittest

from tests.test_3316_pull_fix import CHROME, TOOL, node_ws

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STATIC = os.path.join(ROOT, "lib", "kaskad", "panel", "static")

CLAMP = "display: -webkit-box; -webkit-box-orient: vertical; -webkit-line-clamp: 2; line-clamp: 2; overflow: hidden;"


def read(name):
    with open(os.path.join(STATIC, name), encoding="utf-8") as f:
        return f.read()


class RulesTest(unittest.TestCase):
    def test_the_rules_are_there(self):
        css = read("levels.css")
        self.assertIn(".lv-ugx .gx-xt__c > .lv-src > .lv-src__t { " + CLAMP + " }", css)
        self.assertIn(".lv-tpn__n > span:first-child { min-width: 0; text-wrap: pretty; " + CLAMP + " }", css)
        self.assertIn(".lv-tpx > * { --cols: minmax(5rem, 8rem) minmax(13rem, 1.4fr) minmax(11rem, .8fr) minmax(12rem, .8fr) "
                      "7.25rem; }", css)
        self.assertIn(".lv-ugx > * { --xt-row: 64px; }", css)
        self.assertIn(".lv-tpx > * { --xt-row: 64px; }", css)
        self.assertNotRegex(css, r"\n\s*\.lv-(ugx|tpx) \{ --xt-row: 64px; \}")     # not on the container itself
        tpl = read("pages/templates.js")
        self.assertIn('el("span", { class: "gx-xt__t", text: issuedText(x), title: issuedText(x) })', tpl)
        self.assertIn('el("span", { class: "gx-mrow__s", text: sub, title: sub })', read("pages/ugroups.js"))
        self.assertRegex(read("dev-mock-cfg.js"), r"TPL_LONG \? L\('Подписка: VLESS, затем AmneziaWG \(копия\)'")


@unittest.skipUnless(CHROME and node_ws(), "no Chrome or node without WebSocket")
class LvRowInChromeTest(unittest.TestCase):
    def test_lvrow_catches_each_breakage(self):
        d = tempfile.mkdtemp(prefix="k3lvrow-")
        self.addCleanup(shutil.rmtree, d, True)
        st = os.path.join(d, "static")
        shutil.copytree(STATIC, st)

        def patch(name, a, b):
            f = os.path.join(st, name)
            with open(f, encoding="utf-8") as h:
                s = h.read()
            self.assertEqual(s.count(a), 1, a)
            with open(f, "w", encoding="utf-8") as h:
                h.write(s.replace(a, b))
        # as before the fix: «откуда» без двух строк, имя шаблона без двух строк и в прежней колонке, 64 px — на контейнере
        patch("levels.css", ".lv-ugx .gx-xt__c > .lv-src > .lv-src__t { " + CLAMP + " }\n", "")
        patch("levels.css", ".lv-tpn__n > span:first-child { min-width: 0; text-wrap: pretty; " + CLAMP + " }",
              ".lv-tpn__n > span:first-child { min-width: 0; text-wrap: pretty; }")
        patch("levels.css", "minmax(13rem, 1.4fr) minmax(11rem, .8fr) minmax(12rem, .8fr) 7.25rem;",
              "minmax(11rem, 1.2fr) minmax(11rem, .8fr) minmax(17rem, 1fr) 7.25rem;")
        patch("levels.css", "  .lv-ugx > * { --xt-row: 64px; }", "  .lv-ugx { --xt-row: 64px; }")
        e = dict(os.environ, K3_PAGES="people?tab=pgroups,people?tab=templates", K3_LAYOUT_STATIC=st)
        for k in ("K3_SHARD", "K3_LAYOUT_JOBS", "K3_LAYOUT_MAP_OUT", "K3_FONT", "K3_LAYOUT_NOTES"):
            e.pop(k, None)
        r = subprocess.run(["node", TOOL, "1024,1440", "light", "ru"], env=e, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                           universal_newlines=True, timeout=900)
        self.assertEqual(r.returncode, 1, r.stdout[-3000:])
        self.assertRegex(r.stdout, r"FAIL people\?tab=pgroups&tpl=long 1440 light ru: lvrow \| \.lv-src__t \| текст «из "
                                   r"шаблона[^\n]*вылез за строку")
        self.assertRegex(r.stdout, r"FAIL people\?tab=templates&tpl=long 1440 light ru: lvrow \| \.lv-tpn__n \| имя шаблона "
                                   r"«Подписка: VLESS, затем Amnezia[^»\n]*» в 3 строки")
        self.assertRegex(r.stdout, r"FAIL people\?tab=pgroups 1024 light ru: lvrow \| [^|]+ \| текст «[^»]+» вылез за строку")
        self.assertFalse(re.search(r"FAIL people\?tab=templates 1440 light ru: lvrow", r.stdout), r.stdout[-3000:])


if __name__ == "__main__":
    unittest.main()
