"""3.3.7.16 — натяжка по разнице выгрузок Claude Design r2 → r3 «Уровни и шаблоны» (handoff/briefs/
BRIEF-pull-3316-r3-2026-11-02.md, HANDOFF-levels §8 «Круг 3», пункты 1–17) и находки координатора по замерам
(stand/logs/D-3316-levels-r3-coord-audit.md): правила levels.css по пунктам, разметка частей там, где пункт её меняет.
Вид проверяет детектор (tools/k3_layout_check.mjs) — здесь то, что держит перенос от тихого отката."""

import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest

from tests import jsparts
from tests.test_panel_f0 import APP, run_node, window_with
from tests.test_panel_rf_js import run          # its fake DOM goes first
from tests.test_3316_levels_ui import HOME, tpl_scope
from tests.test_3316_pull_fix import CHROME, TOOL, node_ws

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STATIC = os.path.join(ROOT, "lib", "kaskad", "panel", "static")
HAS_NODE = shutil.which("node") is not None


def read(name):
    with open(os.path.join(STATIC, name), encoding="utf-8") as f:
        return f.read()


def rule(css, sel):
    """Тела всех правил с ровно этим селектором (подряд, через «;») или None."""
    ms = re.findall(r"(?m)^\s*" + re.escape(sel) + r"\s*\{([^}]*)\}", css)
    return ";".join(ms) if ms else None


class SubnavTest(unittest.TestCase):
    def test_r3_1_subnav_164_keeps_the_word_whole(self):
        """п. 1: подменю 164 px (окно 1024–1439) — зазоры пункта 8 → 6 и правое поле 8 → 6: «пользователей» целиком."""
        body = rule(read("levels.css"), ".kk-sub .gx-subnav__i")
        self.assertIsNotNone(body)
        self.assertIn("gap: 6px", body)
        self.assertIn("padding-right: 6px", body)


class NoStubsTest(unittest.TestCase):
    def test_r3_3_no_grey_stage3_in_the_menu_and_people(self):
        """п. 3: «Сценарии · этап 3» в меню и «Доступ › Лимиты · этап 3» в подменю «Пользователей» убраны — серых заглушек
        того, чего нет в выпуске, не показываем (правило владельца)."""
        app = read("app.js")
        self.assertRegex(app, r"(?m)^  const NAV_SOON = \[\];")
        people = app[app.index("    people: [[\"show\""):app.index("  const N2_ARG")]
        self.assertNotIn("stage3", people)
        self.assertNotIn('"access"', people)


class DirectNeutralTest(unittest.TestCase):
    def test_r3_4_direct_is_neutral_and_the_bar_is_warning(self):
        """п. 4: «напрямую» — нейтраль, как метка «Напрямую» в строках «Пользователей»; полоска «мимо выходов» в «Что
        изменится» — --warning. Красный — только ошибки и блок."""
        css = read("levels.css")
        for sel in (".lv-v--direct", ".lv-v--direct .lv-v__i"):
            self.assertNotIn("danger", rule(css, sel) or "danger", sel)
        self.assertIn("var(--border)", rule(css, ".lv-v--direct .lv-v__i"))
        self.assertIn("var(--warning)", rule(css, ".kk-rg__bar.lv-bar--direct > i") or "")


@unittest.skipUnless(HAS_NODE, "no node")
class RouteTwoRowsTest(unittest.TestCase):
    def test_r3_5_where_and_fail_are_one_field_in_two_rows(self):
        """п. 5, Т3: «Куда» через выходы — одно поле lv-fld--2: «Если выходы недоступны» подписью в колонке подписей
        (lv-fld__k2), выбор «при отказе» — во второй строке значений, одни действия; «было → станет» изменённого «при
        отказе» — в его строке. «Напрямую» — обычное поле без второй строки."""
        out = run(tpl_scope(), r"""
ANSWERS["templates.get"] = %s;
PT.build(ROOT, { focus: "t-4d5e6f" }); await settle();
const f = () => ROOT.querySelector('[data-fld="route"]');
const one = { cls: f().className, kids: f().children.map((c) => c.className), k2: f().querySelector(".lv-fld__k2").textContent,
  v1seg: f().querySelector(".lv-fld__v:not(.lv-fld__v2)").querySelectorAll(".gx-seg").length, v2seg: f().querySelector(".lv-fld__v2").querySelectorAll(".gx-seg").length,
  hint: !!f().querySelector(".lv-fld__v2").querySelector(".gx-hint") };
f().querySelector(".lv-fld__v2").querySelector(".gx-seg").querySelectorAll("button").filter((b) => b.textContent === "Блок")[0].click(); await settle();
const two = { cls: f().className, was: f().querySelector(".lv-fld__v2").querySelector(".lv-was") ? f().querySelector(".lv-fld__v2").querySelector(".lv-was").textContent : null, wasMain: !!f().querySelector(".lv-fld__v:not(.lv-fld__v2)").querySelector(".lv-was") };
f().querySelector(".gx-seg").querySelectorAll("button").filter((b) => b.textContent === "Напрямую")[0].click(); await settle();
const three = { cls: f().className, k2: !!f().querySelector(".lv-fld__k2"), text: f().textContent };
console.log(JSON.stringify({ one, two, three }));
""" % json.dumps(HOME))
        self.assertEqual(out["one"]["cls"], "lv-fld lv-fld--2")
        self.assertEqual(out["one"]["kids"], ["lv-fld__k", "lv-fld__v", "lv-fld__a", "lv-fld__k lv-fld__k2", "lv-fld__v lv-fld__v2"])
        self.assertEqual(out["one"]["k2"], "Если выходы недоступны")
        self.assertEqual((out["one"]["v1seg"], out["one"]["v2seg"]), (1, 1))
        self.assertTrue(out["one"]["hint"])
        self.assertEqual(out["two"]["cls"], "lv-fld lv-fld--2 is-dirty")
        self.assertEqual(out["two"]["was"], "напрямую")
        self.assertFalse(out["two"]["wasMain"])
        self.assertEqual(out["three"]["cls"], "lv-fld is-dirty")
        self.assertFalse(out["three"]["k2"])
        self.assertNotIn("null", out["three"]["text"])


class SelectHeightTest(unittest.TestCase):
    def test_r3_6_one_select_height_in_the_new_rows(self):
        """п. 6: все новые списки — --h-md (40, на телефоне 44): ряд «сегмент 4 + 32 + 4 · список» одной высоты; своих
        высот 36 и 40 у списков подписки больше нет."""
        css = read("levels.css")
        body = rule(css, ".lv-fw select.gx-input, .lv-app select.gx-input, .lv-gsub__sel.gx-input, .lv-msub select.gx-input")
        self.assertIn("height: var(--h-md)", body or "")
        for sel in (".lv-gsub__sel.gx-input", ".lv-msub select.gx-input"):
            self.assertNotIn("height", rule(css, sel) or "height", sel)


class ValueIconTest(unittest.TestCase):
    def test_r3_7_value_plate_24_with_icon_14_everywhere(self):
        """п. 7: плашка значения lv-v__i — 24 × 24 со значком 14 везде (было 12 у --sm и 16 в карточках Т2); --sm меняет
        только размер слова; «откуда» — значок 14."""
        css = read("levels.css")
        self.assertIsNone(rule(css, ".lv-v--sm .lv-v__i"))
        self.assertNotIn("gap", rule(css, ".lv-v--sm") or "gap")
        for name in ("app.js", "pages/templates.js", "pages/ugroups.js"):
            src = read(name)
            for m in re.finditer(r'class: "lv-v__i" \}, icon\(([^()]*(?:\([^()]*\))?[^()]*)\)', src):
                self.assertRegex(m.group(1), r", 14$", (name, m.group(0)))
            for m in re.finditer(r'class: "lv-src[^"]*"[^;]*?icon\(([^()]*(?:\([^()]*\))?[^()]*)\)', src):
                self.assertRegex(m.group(1), r", 14$", (name, m.group(0)[:80]))


@unittest.skipUnless(HAS_NODE, "no node")
class TemplatesGridTest(unittest.TestCase):
    def test_r3_8_builtins_share_the_grid_of_own_templates(self):
        """п. 8, Т1: встроенные — в той же сетке lv-tpx, что свои (своей сетки --bi нет): первая колонка пустая, заголовок на
        две колонки, «Сделать свой» — в колонке «выдан», «Выдать» — в колонке действий, как у своих."""
        out = run(tpl_scope(), r"""
PT.build(ROOT, {});
await settle();
const bi = ROOT.querySelector(".lv-tpx--bi"), r = bi.querySelector(".gx-xt__r");
console.log(JSON.stringify({ head: bi.querySelector(".gx-xt__h").children.map((c) => c.className), kids: r.children.map((c) => c.className),
  isc: r.children[0].textContent, mk: r.querySelector(".lv-c-mk").textContent, acts: r.querySelector(".gx-xt__acts").textContent,
  own: ROOT.querySelector(".lv-tpx").querySelector(".gx-xt__r").children.map((c) => c.className) }));
""")
        self.assertEqual(out["head"], ["lv-c-span2", "lv-c-sec", "gx-xt__end"])
        self.assertEqual(out["kids"], ["lv-c-isc", "lv-tpn", "gx-xt__c lv-c-sec", "gx-xt__c lv-c-mk", "gx-xt__acts"])
        self.assertEqual((out["isc"], out["mk"], out["acts"]), ("", "Сделать свой", "Выдать"))
        self.assertEqual(len(out["own"]), 5)
        css = read("levels.css")
        self.assertIsNone(rule(css, ".lv-tpx--bi > *"))
        self.assertIn("7.25rem", rule(css, ".lv-tpx > *"))


class SheetGridTest(unittest.TestCase):
    def test_r3_9_sheet_fields_use_the_kv_grid_of_the_sheet(self):
        """п. 9, О1: в листе «Настроить» поля уровня — сетка gx-kv листа (подпись --kv-label · значение · действия), без
        перехода «подпись сверху» по ширине контейнера."""
        css = read("levels.css")
        self.assertIn("container-type: normal", rule(css, ".gx-sheet .lv-fw") or "")
        self.assertIn("var(--kv-label) minmax(0, 1fr) max-content", rule(css, ".gx-sheet .lv-flds") or "")


class NoEllipsisTest(unittest.TestCase):
    def test_r3_10_values_and_origins_wrap_by_words(self):
        """п. 10: значение (lv-v__t), «откуда» (lv-src__t) и имя шаблона (lv-tpn__n) — без многоточия, перенос по словам;
        значок «откуда» — у первой строки. Строка группы в одну линию (lv-ugn__x) держит своё многоточие с title; в строках
        таблиц «Списка групп» и «Шаблонов» перенос — не больше двух строк, дальше многоточие с title (стенд T-3316,
        tests/test_3316_stand_layout.py)."""
        css = read("levels.css")
        for sel in (".lv-src__t", ".lv-v__t", ".lv-tpn__n > span:first-child"):
            body = rule(css, sel) or ""
            self.assertIn("text-wrap: pretty", body, sel)
            self.assertNotIn("ellipsis", body, sel)
        self.assertIn("flex-start", rule(css, ".lv-src") or "")
        self.assertIn("ellipsis", css[css.index(".lv-ugn__x .lv-src__t, .lv-ugn__x .lv-v__t"):][:160])

    def test_r3_11_section_subtitle_wraps_whole(self):
        """п. 11: подзаголовок раздела Т3 (lv-sec__s) — переносом, целиком."""
        body = rule(read("levels.css"), ".lv-sec__s") or ""
        self.assertIn("text-wrap: pretty", body)
        self.assertNotIn("ellipsis", body)


class RecipeColumnsTest(unittest.TestCase):
    def test_r3_15_recipe_name_and_address_columns(self):
        """п. 15: строка рецепта — сетка «имя 10rem · адрес»: «адрес: основной» и причины — с одного x во всех строках;
        на телефоне — одна колонка. Разметка частей: имя первым (lv-rcp__n), остальное — второй колонкой."""
        css = read("levels.css")
        self.assertIn("minmax(0, 10rem) minmax(0, 1fr)", rule(css, ".lv-rcp__b") or "")
        self.assertIn("grid-column: 2", rule(css, ".lv-rcp__b > :not(.lv-rcp__n)") or "")
        self.assertIn("grid-column: 1", rule(css, '[data-device="phone"] .lv-rcp__b > *') or "")
        self.assertRegex(read("pages/templates.js"), r'class: "lv-rcp__b" \}, el\("span", \{ class: "lv-rcp__n"')
        sr = read("pages/sub-recipe.js")
        self.assertRegex(sr, r'const nmEl = el\("span", \{ class: "lv-rcp__n"')
        self.assertRegex(sr, r'el\("span", \{ class: "lv-rcp__b" \}, nmEl\b')


class PeopleColumnsTest(unittest.TestCase):
    def test_coord_2_name_line_columns_and_more_at_the_edge(self):
        """Замер координатора п. 2: у имени пользователя — постоянные колонки (имя --pp-nw, число --pp-cw, метка группы с
        одного x, не сжимается); не входят целиком — квадраты во всех строках (is-ug-sq); «+N» — у правого края колонки.
        Сам x меряет детектор (pcols)."""
        css, app = read("levels.css"), read("app.js")
        # метки состояния целиком (З-6), имя сжимается; срезано и с квадратом — у строки метки группы нет (is-ug-x, Н3)
        self.assertIn("grid-template-columns: minmax(min(var(--pp-nw, 0px), 100%), var(--pp-nw, max-content)) calc(var(--pp-cw, 18px) + 8px) max-content max-content minmax(0, max-content);", css)
        # круг 15 (Н-115): строка is-ug-x — flex (имя уступает первым, метка — многоточием, не за край строки; boxcut)
        self.assertIn("display: flex", rule(css, ".gx-xt--k1.kk-pp-ug:not(.is-cc-tight) .gx-xt__x:not(.gx-xt__x--sub) .gx-xt__nl.is-ug-x") or "")
        self.assertIn("var(--pp-nw, auto)", rule(css, ".gx-xt--k1.kk-pp-ug:not(.is-cc-tight) .gx-xt__x:not(.gx-xt__x--sub) .gx-xt__nl.is-ug-x > .gx-xt__n") or "")
        # строка не входит и с квадратом — меток групп нет во всей таблице (is-ug-none, REV-3316-pull-r3 Н2)
        sel = ".gx-xt--k1.kk-pp-ug .gx-xt__nl.is-ug-x > .lv-ugt, .gx-xt--k1.kk-pp-ug.is-ug-none .gx-xt__nl > .lv-ugt"
        self.assertIn("display: none", rule(css, sel) or "")
        self.assertIn('ls.some((l) => tag(l) && over(l))) tb.classList.add("is-ug-none");', read("app.js"))
        self.assertIn('ls.filter(over).forEach((l) => l.classList.add("is-ug-x"));', app)
        self.assertIn("flex: none", rule(css, ".lv-ugt") or "")
        # в таблице метка не сжимается (r3 п. 12); сжимается только в строке телефона и планшета (REV-3316-pull-r3 Н1)
        shr = re.findall(r"(?m)^([^{}\n]*\.lv-ugt[^{]*)\{[^}]*flex: 0 100", css)
        self.assertEqual([x.strip() for x in shr], [".kk-prow__t > .lv-ugt"])
        self.assertIn("margin-left: auto", rule(css, ".gx-xt--k1 .gx-xt__slots > .gx-xt__more") or "")
        self.assertIn('tb.classList.add("kk-pp-ug"); ugTagFit(tb);', app)
        self.assertIn('tb.classList.toggle("is-ug-sq"', app)


class IconScaleTest(unittest.TestCase):
    """Ч. 3 п. 1 (замер координатора: 11 размеров значков): 14 — строки и метки, 16 — кнопки и пункты меню, 20 — шапки
    окон и листов и плитки, 24 — крупные; 12 и 18 — только осознанно, со словом «осознанно» в комментарии строкой выше.
    Файлы — панель общая (app.js, kit.js), части экранов уровней и (REV-3316-pull-r3 Н5) окно «График», «Выходы ›
    Группы» и «РФ», «Адреса», «Расписание проверок», страница пользователя. Размер-выражение (П1): числа в нём — по той
    же шкале, размер-переменная — только из списка VARS."""
    FILES = ("app.js", "kit.js", "pages/templates.js", "pages/ugroups.js", "pages/sub-recipe.js",
             "graph.js", "pages/exits-groups.js", "pages/addresses.js", "pages/diag.js", "user.js")
    # icon(имя, размер…): имя — со скобками до двух уровней вложенности (icon(kind(isObj(x) ? …), 18) — REV Н5 / П1)
    CALL = re.compile(r"\bicon\(((?:[^()]|\((?:[^()]|\([^()]*\))*\))*?),\s*([^,()]+)\s*[,)]")
    VARS = {("app.js", "sz")}            # статус кнопки «Проверить» — размер её же значка (14 или 16, app.js U.btn)

    def bad_sizes(self, files):
        bad = []
        for f, text in files:
            lines = text.split("\n")
            for i, s in enumerate(lines):
                if "function icon(" in s:
                    continue
                for m in self.CALL.finditer(s):
                    a = m.group(2).strip()
                    nums = [int(x) for x in re.findall(r"\b\d+\b", a)]
                    if not nums and (f, a) not in self.VARS:
                        bad.append("%s:%d icon(…, %s) — размер-переменная не из списка" % (f, i + 1, a))
                    why = "осознанно" in s or (i and "осознанно" in lines[i - 1])
                    bad += ["%s:%d icon(…, %s)" % (f, i + 1, a) for n in nums
                            if n not in (14, 16, 20, 24) and not (n in (12, 18) and why)]
        return bad

    def test_literal_sizes_on_scale(self):
        self.assertEqual(self.bad_sizes([(f, read(f)) for f in self.FILES]), [])

    def test_check_sees_nested_and_expression_sizes(self):
        # П1: тернарный размер, вложенные скобки в имени и новая переменная — находки
        bad = self.bad_sizes([("x.js", 'b.append(icon("x", a ? 13 : 16));\nicon(kind(isObj(d) ? d.id : ""), 18);\nicon("y", px);')])
        self.assertEqual(len(bad), 3, bad)

    def test_button_icon_16(self):
        # кнопки — 16 и у маленькой (было: sm — 14, у О1 значки 14 и 16 вперемешку); 14 — только «Скопировать»
        # и ссылка внутри текста
        # o.isz (3.3.7.17 Ш7б, REV-3317-Sh7b З-2) — размер значка, заданный вызовом; без него — 16 (слияние 3.3.7.16 в 3.3.7.17)
        self.assertIn("icon(o.icon, special ? 14 : o.isz || 16,", read("app.js"))
        self.assertNotIn("sm || special ? 14 : 16", read("app.js"))


class DetectorFixesTest(unittest.TestCase):
    """Находки новых проверок детектора, исправленные в этом шаге (ч. 2): перенос по буквам и разная высота кнопок
    в одном ряду на экранах уровней. Вид держит детектор; здесь — от тихого отката правил."""

    def test_overview_exit_name_not_broken(self):
        # word: «Хельсинк|и» в «Обзоре» на 1280 — полоска задержки уступает имени
        self.assertIn("grid-template-columns: minmax(0, 1fr) min(96px, 25%) 74px;", rule(read("ovb.css"), ".kb-xn__r"))

    def test_row_buttons_one_height(self):
        # ctl: QR (xs 24) и «⋯» (32) в строке списка планшета; «⋯» в шапке открытого шаблона и группы;
        # «Переименовать» и «Закрыть» в шапке листа
        self.assertIn("height: var(--h-sm)", rule(read("people.css"), ".kk-plist .kk-prow > .kk-prow__qr"))
        self.assertIn("height: 32px", rule(read("levels.css"), ".lv-phead__a > .ga-btn--xs"))
        self.assertIn("height: 36px", rule(read("components.css"), ".gx-sheet__head .kk-rnb"))

    def test_detector_has_the_checks(self):
        with open(TOOL, encoding="utf-8") as f:
            src = f.read()
        for k in ("'word'", "'icon'", "'ctl'", "'stub'", "'pcols'", "'prow'", "'gsrc'"):
            self.assertIn("out.push([" + k, src)
        self.assertIn('quick: ["390,768,820,1024,1100,1280,1440"', src)
        self.assertIn("1280,1366,1440,2560", src)
        self.assertIn('const AB_VIEWS = ["sub", "give", "give2"];', src)
        # REV-3316-pull-r3: Н4 — значки одной роли в ряду расходятся хоть на 1 px; Н1, Н2 — вид с длинным именем группы
        self.assertIn("Math.max(...ws) - Math.min(...ws) > 0.5) out.push(['icon',", src)
        self.assertIn('QS.push(UGL); QS_PAGES[UGL] = ["people"];', src)
        self.assertIn("метка группы видна не во всех строках с группой", src)
        self.assertRegex(read("dev-mock-cfg.js"), r"UG_LONG \? L\('Семья и близкие друзья из соседнего дома'")

    def test_give_rows_observer_released(self):
        # П2: окно «Как подключить…» закрыто — наблюдатель за строкой снят (5 открытий — 0 висящих, проверка в Chrome)
        self.assertIn("if (!row1.isConnected) ro.disconnect(); else later();", read("app.js"))


@unittest.skipUnless(CHROME and node_ws(), "no Chrome or node without WebSocket")
class MeasureInChromeTest(unittest.TestCase):
    """Ч. 2–3: проверки детектора word, icon, ctl, stub, pcols, gsrc ловят поломку на экранах уровней (копия статики
    с внесёнными поломками, K3_LAYOUT_STATIC); без поломок те же виды зелёные (полный прогон k3_test.sh). REV-3316-pull-r3:
    Н4 — значок 15 рядом с 16; Н2 — метка группы видна не у всех строк; Н1 — длинное имя группы на телефоне."""

    def test_each_check_catches_its_breakage(self):
        d = tempfile.mkdtemp(prefix="k3ms-")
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
        # gsrc: без выравнивания «откуда» строк окна «Как подключить…» (вид [give2]) — снова с разных x
        patch("app.js", "  function gsubAlign(rows) {\n", "  function gsubAlign(rows) { return;\n")
        # stub: «скоро» в кнопке шапки открытого шаблона
        patch("pages/templates-i18n-ru.js", '"tp.issue": "Выдать",', '"tp.issue": "Выдать · скоро",')
        # Н2: без is-ug-none у «Мамы» (не входит и с квадратом) метки нет, у «Папы» — квадрат
        patch("app.js", '      if (tb.classList.contains("is-ug-sq") && ls.some((l) => tag(l) && over(l))) tb.classList.add("is-ug-none");\n', "")
        # Н1: метка группы в строке телефона снова не сжимается — длинное имя группы залезает на QR
        patch("levels.css", ".kk-prow__t > .lv-ugt { flex: 0 100 auto; min-width: 24px; overflow: hidden; }", ".kk-prow__t > .lv-ugt { flex: none; }")
        with open(os.path.join(st, "levels.css"), "a", encoding="utf-8") as f:
            f.write("\n.lv-phead__a > .ga-btn--xs { height: 24px; }"                                # ctl: «⋯» 24 рядом с 32
                    "\n.gx-xt__r[data-uid] .gx-xt__acts > .ga-btn:first-child svg { width: 15px; height: 15px; }"   # icon, Н4
                    "\n.gx-xt__r.is-off .gx-xt__acts { padding-right: 9px; }"                         # pcols: «Гости» на паузе
                    "\n.lv-phead__s { width: 14px; word-break: break-all; }\n")                       # word: по буквам
        e = dict(os.environ, K3_PAGES="people,people?tab=templates&focus=t-4d5e6f", K3_LAYOUT_STATIC=st)
        for k in ("K3_SHARD", "K3_LAYOUT_JOBS", "K3_LAYOUT_MAP_OUT", "K3_FONT", "K3_LAYOUT_NOTES"):
            e.pop(k, None)
        r = subprocess.run(["node", TOOL, "390,1440", "light", "ru"], env=e, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                           universal_newlines=True, timeout=900)
        self.assertEqual(r.returncode, 1, r.stdout[-3000:])
        for kind in ("gsrc", "stub", "ctl", "icon", "pcols", "word"):
            self.assertRegex(r.stdout, r"FAIL people[^\n]* 1440 light ru: " + kind + r" \|", kind)
        self.assertRegex(r.stdout, r"FAIL people \[give2\] 1440 light ru: gsrc \|")
        self.assertRegex(r.stdout, r"FAIL people[^\n]* 1440 light ru: pcols \| \.lv-ugt \| метка группы видна не во всех строках с группой")
        self.assertRegex(r.stdout, r"FAIL people&ug=long 390 light ru: prow \| [^|]*span\.kk-prow__t > span\.lv-ugt \|")


if __name__ == "__main__":
    unittest.main()
