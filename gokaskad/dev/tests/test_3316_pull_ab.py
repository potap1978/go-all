"""3.3.7.16 натяжка АБ (BRIEF-pull-3316-2026-11-02): «Путь трафика» и «Подписка» в листе устройства, вкладка «Подписка»
окна «Как подключить…» (С4), редактор рецепта pages/sub-recipe.js (С1–С3) и «Как увидит приложение». «Сохранить» и
«Удалить» выданного шаблона (Р1, Р2) — окна полосы В pages/templates.js (слияние 02.11: пара АБ K.tplSave, K.tplDelete
убрана решением координатора).

- строка «откуда» — функция полосы В K.cfgFrom (своей копии у АБ нет; после слияния с dev-16c определение одно);
- часть «sub-recipe» в белом списке частей, файлы на месте, протоколы и пределы — как у subrecipe (сервер);
- редактор в node поверх настоящего U из app.js: порядок ↑ ↓, «+ Протокол», число знаков, запись рецепта, ошибки
  сервера на месте поля, имена и тексты сервера — только текстом;
- «Как увидит приложение»: порядок строк, пропущенные с причиной, «как без рецепта», IPv6 «двойник строки N», черновик
  рецепта (порядок, добавленные), устройство со своей ссылкой на шаблон;
- окно «Подписка: <пользователь>»: запись PUT cfg user {section: sub, value: {own}, ver}, 409 object_changed, 400 sub.title;
- «Что изменится» у «Как выше» своего пути: имена только текстом, регистр имени группы, ответ окна;
- демо dev-mock-cfg.js отвечает GET /api/gw/users/<id>/sub/plan без ключей.
"""
import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest

from kaskad.gw import subrecipe
from tests import jsparts
from tests.test_panel_f0 import APP, read
from tests.test_panel_rf_js import run          # its fake DOM goes first

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STATIC = os.path.join(ROOT, "lib", "kaskad", "panel", "static")
HAS_NODE = shutil.which("node") is not None
SR = read("pages/sub-recipe.js")


class StaticTest(unittest.TestCase):
    def test_one_definition_of_the_origin_line(self):
        """cfgFrom / cfgFromText — функция полосы В (блок 13c). У АБ своей копии нет (до слияния с dev-16c — 0, после —
        1): две копии — повторное объявление в одной области, здесь это видно до браузера. АБ зовёт её как K.cfgFrom."""
        code = "\n".join(read(n) for n in ["app.js"] + ["pages/" + n for n in sorted(os.listdir(os.path.join(STATIC, "pages")))
                                                         if n.endswith(".js") and "-i18n-" not in n])
        for name in ("cfgFrom", "cfgFromText"):
            n = len(re.findall(r"\bfunction %s\(|\bconst %s = " % (name, name), code))
            self.assertLessEqual(n, 1, "%s: определений %d" % (name, n))
        for gone in ("cfgFromParts", "CFG_SRC_ICON", "CFG_SUB_STOP", "pth.src."):        # the stub is gone
            self.assertNotIn(gone, APP)
        self.assertIn('const lvFrom = (f, o) => { const P = window.KaskadPanel; return P && typeof P.cfgFrom === "function" ? P.cfgFrom(f, o) : null; };', APP)
        ab = APP[APP.index("  // ── 3.3.7.16 АБ: путь трафика и подписка уровня"):]
        self.assertEqual(len(re.findall(r"(?<![.\w])cfgFrom\(", ab)), 0)                  # calls only through K
        self.assertEqual(len(re.findall(r"\blvFrom\(", ab)), 3)

    def test_the_part_is_registered_and_shipped(self):
        names = re.search(r"const PART_NAMES = \[([^\]]*)\]", APP)
        self.assertIsNotNone(names)
        self.assertIn('"sub-recipe"', names.group(1))
        for f in ("pages/sub-recipe.js", "pages/sub-recipe-i18n-ru.js", "pages/sub-recipe-i18n-en.js"):
            self.assertTrue(os.path.isfile(os.path.join(STATIC, f)), f)
        self.assertIn('K.part("sub-recipe", {', SR)
        k = APP[APP.index("window.KaskadPanel = Object.freeze({"):]
        k = k[:k.index("});")]
        self.assertNotRegex(k, r"\btpl(Save|Delete)\b")        # Р1, Р2 — пара В (pages/templates.js), не K.*

    def test_kinds_and_limits_as_the_server(self):
        kinds = re.search(r"const SUB_KINDS = \[([^\]]*)\]", SR)
        self.assertEqual(tuple(re.findall(r'"(\w+)"', kinds.group(1))), tuple(subrecipe.KINDS))
        self.assertIn("const MAX = %d, TITLE_MAX = %d;" % (subrecipe.MAX_ROWS, subrecipe.TITLE_MAX), SR)

    def test_icons_are_spans_in_the_panel(self):
        """На доске значок — <k-i>, в панели — span.gi: правило «> span» шапки «Как увидит приложение» растягивало и
        значки (подпись в три строки в колонке окна «Как подключить…»). При слиянии levels.css берётся версия В — правка
        берётся из В — правка разделом в конце файла."""
        css = read("levels.css")
        own = css[css.index("/* ── натяжка АБ (3.3.7.16)"):]                       # own section at the end, V's part intact
        self.assertIn(".lv-app__h > .gi { flex: none; }", own)
        self.assertIn(".lv-app__h > span { flex: 1; min-width: 0; }", css[:css.index("/* ── натяжка АБ (3.3.7.16)")])

    def test_own_recipe_as_above_asks_first(self):
        """«Как выше» у своего рецепта удаляет его: перед записью — «Что изменится» (у кого сменится подписка), а не
        молча (confirm: false — только у выбора шаблона устройства, его можно вернуть тем же выбором)."""
        body = jsparts.function(APP, "giveSubRows")
        m = re.search(r'lvCfgWrite\("user", u\.id, \{ section: "sub", inherit: true, ver: s\.ver \}, \{([^}]*)\}', body)   # ver — карточки (Н7)
        self.assertIsNotNone(m)
        self.assertNotIn("confirm: false", m.group(1))
        self.assertIn('t("pth.subUpTitle"', m.group(1))

    def test_the_tab_calls_the_plan(self):
        """GET /api/gw/users/<id>/sub/plan — у вкладки «Подписка» и окна С1 есть вызов (UNTIL_R16 пуст)."""
        self.assertIn('plan: (id) => request("GET", "/api/gw/users/" + enc(id) + "/sub/plan")', APP)
        self.assertIn("API.sub.plan(u.id)", APP)
        give = jsparts.function(APP, "giveApp")
        self.assertIn("if (view && body && body.scrollHeight > body.clientHeight + 1) view.fold(true);", give)   # 1440×900 — no scroll
        self.assertIn("ro = new ResizeObserver(() => { if (!raf) raf = requestAnimationFrame(fit); });", give)   # columns drawn later
        self.assertIn("gapp.destroy();", jsparts.function(APP, "subView"))
        with open(os.path.join(STATIC, "people.css"), encoding="utf-8") as f:
            css = f.read()
        # the row «Протокол» with a recipe: buttons as high as the value (board: 32 on 1440×1120; panel: 1440×900)
        self.assertIn(".kk-iss__sub > .lv-gsub .lv-gsub__a > .ga-btn { height: var(--h-chip); }", css)
        self.assertIn('[data-device="phone"] .kk-iss__sub > .lv-gsub .lv-gsub__a > .ga-btn { height: var(--h-sm); }', css)
        rows = jsparts.function(APP, "giveSubRows")
        self.assertIn('D1.cfg && lvLinkedHere(c0(D1).sub, "device") ? lvSubPick(', rows)                 # «Устройство» — when linked
        self.assertIn("K.API.sub.plan(uid)", SR)


@unittest.skipUnless(HAS_NODE, "no node")
class OriginLineTest(unittest.TestCase):
    def test_the_origin_line_is_the_function_of_v(self):
        """«откуда» — узел функции В (K.cfgFrom) с теми же opt; до слияния (функции нет) — null, блоки его пропускают."""
        line = re.search(r"  const lvFrom = .*\n", APP).group(0)
        p = subprocess.run(["node", "-e", "const window = {};\n" + line + r"""
const out = { before: lvFrom({ src: "tpl" }, { level: "device" }) };
window.KaskadPanel = Object.freeze({ cfgFrom: (f, o) => ({ node: f.src, opt: o }) });
out.after = lvFrom({ src: "tpl" }, { sub: true, level: "user", wrap: true, sm: true });
console.log(JSON.stringify(out));"""], stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30)
        self.assertEqual(p.returncode, 0, p.stderr.decode("utf-8", "replace")[-400:])
        out = json.loads(p.stdout.decode("utf-8"))
        self.assertIsNone(out["before"])
        self.assertEqual(out["after"], {"node": "tpl", "opt": {"sub": True, "level": "user", "wrap": True, "sm": True}})


class LayoutViewsTest(unittest.TestCase):
    def test_give_view_leaves_the_groups_as_they_were(self):
        """Вид [give] детектора раскрывает группу «Мама»; память раскрытых групп (sessionStorage) возвращается, а
        страницу перезагружает следующая ширина вида или следующий раздел — иначе виды после него видели «Маму»
        раскрытой (4 находки на 360 EN). [give] — последний вид АБ (виды шаблона убраны при слиянии с В)."""
        src = open(os.path.join(ROOT, "tools", "k3_layout_check.mjs"), encoding="utf-8").read()
        ab = src[src.index("const AB_OPEN = "):src.index("})()`;", src.index("const AB_OPEN = "))]
        self.assertIn('const KEEP = sessionStorage.getItem("kaskad-people-open");', ab)
        self.assertIn('finally { if (KEEP === null) sessionStorage.removeItem("kaskad-people-open"); else sessionStorage.setItem("kaskad-people-open", KEEP); }', ab)
        self.assertIn('const PP_OPEN = "kaskad-people-open";', APP)
        self.assertIn('const AB_VIEWS = ["sub", "give", "give2"];', src)
        loop = src[src.index("for (const lang of LANGS) for (const theme of THEMES)"):]
        loop = loop[:loop.index("for (const w of ws) {")]
        self.assertLess(loop.index('cdp("Page.navigate"'), loop.index('cdp("Page.reload")'))   # каждый раздел — с чистой страницы
        ab = src[src.index("if (page === \"people\" && !qs && AB_VIEWS.includes(os)) {"):]
        self.assertTrue(ab.split("\n")[1].strip().startswith('await cdp("Page.reload")'))        # и каждая ширина вида АБ


@unittest.skipUnless(HAS_NODE, "no node")
class StreamHarvestTest(unittest.TestCase):
    def test_recipe_address_choice_is_not_a_secret(self):
        """Страж режима показа (k3_stream_check) берёт адреса из ответов API: «main» строк рецепта подписки — выбор
        адреса по договору, а не адрес; без правки он ловил «main» в каждом слове «Domain» на экране (people 1440 en)."""
        src = open(os.path.join(ROOT, "tools", "k3_stream_check.mjs"), encoding="utf-8").read()
        a, b = src.index("const PRIV = "), src.index("const S = new Set(LIT);")
        bodies = [{"sections": {"sub": {"v": 1, "rows": [{"kind": "vless", "addr": "main"}]}}},
                  {"devices": [{"addr": "vpn.example.com:443"}, {"addr": "203.0.113.7"}]}]
        p = subprocess.run(["node", "-e", src[a:b] + "\nconsole.log(JSON.stringify(fromBodies(%s, 'here.example.org')));"
                            % json.dumps([json.dumps(x) for x in bodies])], stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30)
        self.assertEqual(p.returncode, 0, p.stderr.decode("utf-8", "replace")[-400:])
        got = json.loads(p.stdout.decode("utf-8"))
        self.assertNotIn("main", got)
        self.assertEqual(sorted(got), sorted(["here.example.org", "vpn.example.com", "203.0.113.7"]))


# ── часть в node: настоящий U из app.js, заглушка K (API отвечает из ANSWERS, CALLS — что спросили) ───────────────
APP_CONST = ("known", "isObj", "arr", "txt", "AL_GLYPH", "U")
APP_FN = ("el", "icon", "append")


def scope(lang="ru", extra_const=(), extra_fn=()):
    parts = [jsparts.const(APP, n) for n in APP_CONST + tuple(extra_const)] + [jsparts.function(APP, n) for n in APP_FN + tuple(extra_fn)]
    dicts = read("i18n-ru.js") + "\n" + read("pages/sub-recipe-i18n-ru.js") + "\n"
    if lang == "en":
        dicts += read("i18n-en.js") + "\n" + read("pages/sub-recipe-i18n-en.js") + "\n"
    return dicts + r"""
const DICT = Object.assign({}, window.KASKAD_I18N, window.KASKAD_I18N_ADD["sub-recipe"], window.KASKAD_I18N_EN || {}, (window.KASKAD_I18N_ADD_EN || {})["sub-recipe"] || {});
const fill = (s, v) => (v ? String(s).replace(/\{(\w+)\}/g, (m, k) => (v[k] !== undefined && v[k] !== null ? String(v[k]) : m)) : String(s));
const t = (k, v) => fill(DICT[k] === undefined ? k : DICT[k], v);
const tn = (k, n, v) => { const f = String(DICT[k] === undefined ? k : DICT[k]).split("|"); const i = f.length === 3 ? (n % 10 === 1 && n % 100 !== 11 ? 0 : n % 10 >= 2 && n % 10 <= 4 && (n % 100 < 10 || n % 100 >= 20) ? 1 : 2) : (n === 1 ? 0 : 1); return fill(f[Math.min(i, f.length - 1)], Object.assign({ n }, v || {})); };
const isPhone = () => false, SM = () => false, KS = null, mq = () => false, kindOf = () => "", layerStack = [];
const fmtInt = (n) => String(n);
""" + "\n".join(parts) + r"""
const CALLS = [], ANSWERS = {}, TOASTS = [], MENUS = [], DLG = [];
const answer = (name, args) => {
  CALLS.push({ name, args: JSON.parse(JSON.stringify(args)) });
  let a = ANSWERS[name];
  if (typeof a === "function") a = a(...args);
  if (a && a.status) { const e = new Error(a.error || "refused"); e.status = a.status; e.code = a.code || null; e.data = a.data || null; return Promise.reject(e); }
  return Promise.resolve(a === undefined ? {} : JSON.parse(JSON.stringify(a)));
};
const api = (group, names) => names.reduce((m, n) => { m[n] = (...args) => answer(group + "." + n, args); return m; }, {});
const API = { cfg: api("cfg", ["get", "put", "unlink"]), sub: api("sub", ["plan"]), templates: api("templates", ["put", "del"]) };
const R = { inbounds: { loaded: true, data: [{ kind: "vless", title: "VLESS", installed: true, enabled: true }, { kind: "hy2", title: "Hysteria2", installed: true, enabled: false },
    { kind: "awg3", title: "AmneziaWG 3.1", installed: true, enabled: true }, { kind: "awg2", title: "AmneziaWG 2.0", installed: true, enabled: true },
    { kind: "awg1", title: "AmneziaWG 1.5", installed: true, enabled: true }, { kind: "wg", title: "WireGuard", installed: true, enabled: true }] },
  people: { loaded: true, data: { users: [{ id: "u-00000001", name: "Мама", devices: [{ id: "d-00000001", name: "Телефон Мамы" }, { id: "d-00000002", name: "Ноутбук" }] }],
    devices: [{ id: "d-00000001", user: "u-00000001", name: "Телефон Мамы", platform: "ios", access: ["vless", "awg3", "awg2"] },
      { id: "d-00000002", user: "u-00000001", name: "Ноутбук", platform: "windows", access: ["awg3", "vless"] }] } } };
function openDialog(o) {
  const bd = el("div", { class: "gx-dlg-bd" }), box = el("div", { class: "gx-dlg" }), body = el("div", { class: "gx-dlg__body" }), foot = el("div", { class: "gx-dlg__foot" });
  box.append(el("h2", { class: "gx-sheet__title", text: o.title || "" }));
  if (o.sub) box.append(el("div", { class: "gx-sheet__sub", text: o.sub }));
  (o.blocks || []).filter(Boolean).forEach((b) => body.append(b));
  box.append(body, foot);
  bd.append(box);
  const d = { el: bd, box, body, foot, o, open: true, setFoot: (bs) => foot.replaceChildren(...bs.filter(Boolean)), close: () => { if (!d.open) return; d.open = false; if (o.onClose) o.onClose(null); } };
  DLG.push(d);
  return d;
}
const openMenu = (anchor, items, o) => { MENUS.push({ items, o }); };
const toast = (a, b, c) => { TOASTS.push([a, c]); };
const loadAll = () => Promise.resolve();
const settle = async () => { for (let i = 0; i < 8; i += 1) await tick(); };
const btn = (root, text) => root.querySelectorAll("button").filter((b) => b.textContent.trim() === text)[0] || null;
const texts = (root, sel) => root.querySelectorAll(sel).map((n) => n.textContent);
"""


def sr_scope(lang="ru"):
    return scope(lang) + r"""
let PART = null;
window.KaskadPanel = { el, t, tn, icon, U, Kit: null, API, R, loadAll, openDialog, openMenu, toast, isPhone, fmtInt,
  part: (name, def) => { PART = def; return true; } };
""" + SR + "\n"


PLAN = {"user": {"id": "u-00000001", "name": "Мама", "enabled": True}, "title": "Семья", "recipe": None,
        "lines": [{"device": "d-00000001", "kind": "vless", "name": "goKaskad PRO · VLESS · Телефон Мамы", "ipv6": False},
                  {"device": "d-00000001", "kind": "awg3", "name": "goKaskad PRO · AmneziaWG 3.1 · Телефон Мамы", "ipv6": False},
                  {"device": "d-00000001", "kind": "vless", "name": "goKaskad PRO · VLESS · Телефон Мамы · IPv6", "ipv6": True},
                  {"device": "d-00000002", "kind": "awg3", "name": "goKaskad PRO · AmneziaWG 3.1 · Ноутбук", "ipv6": False}],
        "devices": [{"id": "d-00000001", "name": "Телефон Мамы", "src": "own", "tpl": None, "from": [{"level": "user", "id": "u-00000001", "name": "Мама"}],
                     "fallback": False, "skipped": [{"level": "user", "n": 6, "kind": "x", "why": "next_version", "text": "строка следующей версии"}],
                     "rows": [{"kind": "vless", "ok": True, "why": None, "text": ""}, {"kind": "hy2", "ok": False, "why": "off", "text": "протокол выключен"},
                              {"kind": "awg3", "ok": True, "why": None, "text": ""}, {"kind": "wg", "ok": False, "why": "no_access", "text": "<b>нет доступа</b>"}]},
                    {"id": "d-00000002", "name": "Ноутбук", "src": "tpl", "tpl": {"id": "t-00aa00", "name": "Дом"},
                     "from": [{"level": "device", "id": "d-00000002", "name": "Ноутбук"}], "fallback": True, "skipped": [],
                     "rows": [{"kind": "awg3", "ok": True, "why": None, "text": ""}]}]}


@unittest.skipUnless(HAS_NODE, "no node")
class RecipeEditorTest(unittest.TestCase):
    def test_order_add_count_and_the_recipe_to_write(self):
        out = run(sr_scope(), r"""
const ed = PART.editor({ recipe: { title: "Семья", rows: [{ kind: "vless" }, { kind: "awg3" }, { kind: "vless" }, { kind: "zzz" }] }, rowState: (k) => (k === "awg3" ? { dot: "warn", text: "ключ ещё не готов" } : null), onChange: () => { o.changed += 1; } });
const o = { changed: 0 };
const root = ed.el;
const names = () => root.querySelectorAll(".lv-rcp__r").map((r) => r.querySelector(".lv-rcp__n").textContent);
o.rows = names();
o.count = root.querySelector(".gx-opt").textContent;
o.len = root.querySelector(".lv-len").textContent;
o.addr = root.querySelectorAll("select").map((s) => s.value);
o.why = root.querySelectorAll(".gx-dot").map((i) => i.getAttribute("title"));
o.dots = root.querySelectorAll(".gx-dot").map((i) => i.className);
o.upFirstDis = root.querySelectorAll(".lv-up")[0].disabled;
o.dnLastDis = root.querySelectorAll(".lv-dn")[1].disabled;
root.querySelectorAll(".lv-dn")[0].click();
o.moved = names();
o.changes = ed.changes();
btn(root, "Протокол").click();
o.menu = MENUS[0].items.map((x) => [x.label, !!x.dis, x.k]);
MENUS[0].items[1].on();
o.added = names();
root.querySelectorAll(".lv-rcp__x")[0].click();
o.removed = names();
const inp = root.querySelector("input");
inp.value = "  Семья и дача ";
inp.dispatch("input");
o.len2 = root.querySelector(".lv-len").textContent;
inp.value = "x".repeat(65);
inp.dispatch("input");
o.bad = root.querySelector(".lv-len").className;
inp.value = "  Дача ";
inp.dispatch("input");
o.get = ed.get();
o.changedN = o.changed;
console.log(JSON.stringify(o));
""")
        self.assertEqual(out["rows"], ["VLESS", "AmneziaWG 3.1"])                 # repeat and unknown dropped
        self.assertEqual((out["count"], out["len"]), ("2 из 12", "5 / 64"))
        # 3.3.7.17 Ш7б: адрес строки — выбор (строка 3.3.7.16 без адреса — «как выдача»), причина — подсказкой огонька
        self.assertEqual((out["addr"], out["why"]), (["main", "main"], [None, "ключ ещё не готов"]))
        self.assertEqual(out["dots"], ["gx-dot gx-dot--on", "gx-dot lv-dot--warn"])
        self.assertEqual((out["upFirstDis"], out["dnLastDis"]), (True, True))
        self.assertEqual((out["moved"], out["changes"]), (["AmneziaWG 3.1", "VLESS"], 1))
        self.assertEqual(out["menu"][0], ["VLESS", False, "уже в рецепте"])          # Ш7б: повтор с другим адресом
        self.assertEqual(out["menu"][1], ["Hysteria2", False, ""])
        self.assertEqual(len(out["menu"]), 6)
        self.assertEqual(out["added"], ["AmneziaWG 3.1", "VLESS", "Hysteria2"])
        self.assertEqual(out["removed"], ["VLESS", "Hysteria2"])
        self.assertEqual(out["len2"], "15 / 64")
        self.assertIn("is-bad", out["bad"])
        self.assertEqual(out["get"], {"v": 1, "rows": [{"kind": "vless", "addr": "main"}, {"kind": "hy2", "addr": "main"}], "title": "Дача"})
        self.assertGreaterEqual(out["changedN"], 6)

    def test_the_template_editor_calls_it_with_a_host(self):
        """pages/templates.js (В) зовёт editor(host, {recipe, level: "template", onChange(recipe)}): блок встаёт в host,
        правка отдаёт рецепт для записи."""
        out = run(sr_scope(), r"""
const host = el("div"), got = [];
const ed = PART.editor(host, { recipe: { v: 1, title: "Дом", rows: [{ kind: "awg3", addr: "main" }, { kind: "vless", addr: "main" }] }, level: "template", onChange: (r) => got.push(r) });
host.querySelectorAll(".lv-up")[1].click();
const root = el("div");
PART.build(root, { recipe: { rows: [{ kind: "wg" }] } });
console.log(JSON.stringify({ inHost: host.querySelectorAll(".lv-sub__main").length, same: host.querySelector(".lv-sub__main") === ed.el, got, built: root.querySelectorAll(".lv-rcp__r").length }));
""")
        self.assertEqual((out["inHost"], out["same"], out["built"]), (1, True, 1))
        self.assertEqual(out["got"], [{"v": 1, "rows": [{"kind": "vless", "addr": "main"}, {"kind": "awg3", "addr": "main"}], "title": "Дом"}])

    def test_server_errors_in_place_and_as_text(self):
        out = run(sr_scope(), r"""
const ed = PART.editor({ recipe: { rows: [{ kind: "vless" }, { kind: "awg3" }] } });
const root = ed.el, o = {};
const err = (status, field, row, msg) => { const e = new Error(msg); e.status = status; e.data = { field, row }; return e; };
o.row = ed.showError(err(400, "sub.rows", 2, "Строка 2 рецепта: <img src=x onerror=alert(1)>"));
o.rowBad = root.querySelectorAll(".lv-rcp__r").map((r) => r.className.indexOf("is-bad") >= 0);
o.rowText = texts(root, ".lv-rcp__w");
o.imgs = root.querySelectorAll("img").length;
o.title = ed.showError(err(400, "sub.title", 0, "Название подписки: длиннее 64 знаков (70)."));
o.titleText = root.querySelector(".lv-err").textContent;
o.titleHidden = root.querySelector(".lv-err").hidden;
o.rowAfter = root.querySelectorAll(".lv-rcp__w").length;
o.inv = root.querySelector("input").getAttribute("aria-invalid");
o.gen = ed.showError(err(400, "sub", 0, "В рецепте подписки не больше 12 строк, сейчас 13."));
o.genText = texts(root, ".gx-al--danger");
o.other = ed.showError(err(500, "sub", 0, "boom"));
o.net = ed.showError(new Error("net"));
console.log(JSON.stringify(o));
""")
        self.assertTrue(out["row"])
        self.assertEqual(out["rowBad"], [False, True])
        self.assertEqual(out["rowText"], ["Строка 2 рецепта: <img src=x onerror=alert(1)>"])
        self.assertEqual(out["imgs"], 0)
        self.assertTrue(out["title"])
        self.assertIn("длиннее 64", out["titleText"])
        self.assertEqual((out["titleHidden"], out["rowAfter"], out["inv"]), (False, 0, "true"))
        self.assertTrue(out["gen"])
        self.assertEqual(len(out["genText"]), 1)
        self.assertEqual((out["other"], out["net"]), (False, False))


@unittest.skipUnless(HAS_NODE, "no node")
class AppViewTest(unittest.TestCase):
    def view(self, script):
        return run(sr_scope(), "const PLAN = %s;\n" % json.dumps(PLAN, ensure_ascii=False) + script)

    def test_lines_in_order_skips_v6_and_fallback(self):
        out = self.view(r"""
const a = PART.app({ plan: PLAN, dev: "d-00000001", pick: true });
const o = {};
const rows = (r) => r.querySelectorAll(".lv-app__l").map((l) => [l.querySelector(".lv-app__n").textContent, (l.querySelector(".lv-app__why") || { textContent: "" }).textContent, l.className]);
o.phone = rows(a.el);
o.sum = a.el.querySelector(".lv-app__sum").textContent;
o.ttl = a.el.querySelector(".lv-app__ttl").querySelector("b").textContent;
o.opts = a.el.querySelectorAll("option").map((x) => x.textContent);
o.bold = a.el.querySelectorAll("b").length;
const sel = a.el.querySelector("select");
sel.value = "d-00000002";
sel.dispatch("change");
o.laptop = rows(a.el);
a.el.querySelector(".lv-app__h").click();
o.closed = a.el.className;
a.el.querySelector(".lv-app__h").click();
o.reopened = a.el.className;
a.fold(true);
o.manual = a.el.className;
const b = PART.app({ plan: PLAN, dev: "d-00000001" });
b.fold(true);
o.folded = [b.el.className, b.el.querySelector(".lv-app__h").getAttribute("aria-expanded")];
b.el.querySelector(".lv-app__h").click();
b.fold(true);
o.opened = b.el.className;
console.log(JSON.stringify(o));
""")
        self.assertEqual([r[0] for r in out["phone"]], ["goKaskad PRO · VLESS · Телефон Мамы", "Hysteria2", "goKaskad PRO · AmneziaWG 3.1 · Телефон Мамы",
                                                     "WireGuard", "строка 6", "goKaskad PRO · VLESS · Телефон Мамы · IPv6"])
        self.assertEqual(out["phone"][1][1:], ["протокол выключен", "lv-app__l is-skip"])
        self.assertEqual(out["phone"][3][1], "<b>нет доступа</b>")                 # the text of the server — as text
        self.assertEqual(out["bold"], 1)                                          # only the title
        self.assertEqual(out["phone"][5][1:], ["двойник строки 1", "lv-app__l lv-app__l--v6"])
        self.assertEqual((out["sum"], out["ttl"]), ("3 строки", "Семья"))         # with IPv6; r3 п. 16 — отдельной меткой, без «·»
        self.assertEqual(out["opts"], ["Телефон Мамы · iPhone / iPad", "Ноутбук · Windows"])
        self.assertEqual(out["laptop"], [["goKaskad PRO · AmneziaWG 3.1 · Ноутбук", "строки как без рецепта", "lv-app__l"]])
        self.assertIn("is-closed", out["closed"])
        self.assertNotIn("is-closed", out["reopened"])
        self.assertEqual(out["folded"], ["lv-app is-closed", "false"])           # the tab folds it when the window would scroll
        self.assertNotIn("is-closed", out["manual"])                             # opened by the person — stays open
        self.assertNotIn("is-closed", out["opened"])

    def test_the_draft_of_the_recipe(self):
        out = self.view(r"""
let D = { title: "", rows: ["awg3", "vless", "awg2", "hy2"], upTitle: "" };
const a = PART.app({ plan: PLAN, dev: "d-00000001", pick: true, draft: () => D });
const o = {};
const rows = () => a.el.querySelectorAll(".lv-app__l").map((l) => [l.querySelector(".lv-app__n").textContent, (l.querySelector(".lv-app__why") || { textContent: "" }).textContent]);
o.draft = rows();
o.ttl = a.el.querySelector(".lv-app__ttl").querySelector("b").textContent;
D = { title: "", rows: ["vless"], upTitle: "Дом" };
a.redraw();
o.up = a.el.querySelector(".lv-app__ttl").querySelector("b").textContent;
o.noSkip = rows();
D = { title: "", rows: [], upTitle: "" };
a.redraw();
o.empty = [rows().length, texts(a.el, ".lv-app__note")[0]];
const sel = a.el.querySelector("select");
sel.value = "d-00000002";
sel.dispatch("change");
D = { title: "Новая", rows: ["vless"], upTitle: "" };
a.redraw();
o.own = [rows(), a.el.querySelector(".lv-app__dev").textContent, texts(a.el, ".lv-app__note")[0], a.el.querySelector(".lv-app__ttl").querySelector("b").textContent];
console.log(JSON.stringify(o));
""")
        self.assertEqual(out["draft"], [["goKaskad PRO · AmneziaWG 3.1 · Телефон Мамы", ""], ["goKaskad PRO · VLESS · Телефон Мамы", ""],
                                        ["AmneziaWG 2.0", "появится после сохранения"], ["Hysteria2", "протокол выключен"],
                                        ["goKaskad PRO · VLESS · Телефон Мамы · IPv6", "двойник строки 2"]])
        self.assertEqual(out["noSkip"], [["goKaskad PRO · VLESS · Телефон Мамы", ""], ["goKaskad PRO · VLESS · Телефон Мамы · IPv6", ""]])
        self.assertEqual(out["ttl"], "goKaskad PRO · Мама")                          # no title anywhere — as the app
        self.assertEqual(out["up"], "Дом")
        self.assertEqual(out["empty"], [0, "После сохранения строки возьмёт уровень выше."])
        # the device has its own link to a template (Сн7): the user's draft does not change its lines, the title — yes
        self.assertEqual(out["own"][0], [["goKaskad PRO · AmneziaWG 3.1 · Ноутбук", "строки как без рецепта"]])
        self.assertEqual(out["own"][1], "Ноутбук · шаблон «Дом»")
        self.assertIn("своя подписка", out["own"][2])
        self.assertEqual(out["own"][3], "Новая")


@unittest.skipUnless(HAS_NODE, "no node")
class OpenUserTest(unittest.TestCase):
    def test_save_the_own_recipe_and_refusals(self):
        out = run(sr_scope(), "ANSWERS['sub.plan'] = %s;\n" % json.dumps(PLAN, ensure_ascii=False) + r"""
ANSWERS["cfg.get"] = { level: "user", id: "u-00000001", sub: { value: { v: 1, title: "Семья", rows: [{ kind: "vless" }, { kind: "awg3" }] }, src: "own", tpl: null,
  from: [{ level: "user", id: "u-00000001", name: "Мама" }], ver: "v1", skipped: [], title: { value: "Семья", src: "own", from: [{ level: "user", id: "u-00000001", name: "Мама" }], tpl: null } } };
const o = {};
let saved = null;
const pr = PART.openUser("u-00000001", { onSaved: () => { saved = true; } });
await settle();
const d = DLG[0];
o.title = d.box.querySelector(".gx-sheet__title").textContent;
o.sub = d.box.querySelector(".gx-sheet__sub").textContent;
o.warn = texts(d.box, ".gx-al--warning");
const save = btn(d.foot, "Сохранить");
o.dis0 = save.disabled;
d.box.querySelectorAll(".lv-dn")[0].click();
o.dis1 = save.disabled;
o.preview = d.box.querySelectorAll(".lv-app__n").map((n) => n.textContent);
ANSWERS["cfg.put"] = { status: 409, code: "object_changed", error: "changed" };
save.click();
await settle();
o.stale = texts(d.box, ".gx-al--warning").length;
o.refresh = !!btn(d.box, "Обновить");
ANSWERS["cfg.put"] = { status: 400, error: "Название подписки: недопустимый знак «|».", data: { field: "sub.title" } };
save.click();
await settle();
o.inPlace = d.box.querySelector(".lv-err").textContent;
ANSWERS["cfg.put"] = { ok: true };
save.click();
await settle();
o.put = CALLS.filter((c) => c.name === "cfg.put").map((c) => c.args);
o.saved = saved;
o.res = await pr;
o.closed = !d.open;
console.log(JSON.stringify(o));
""")
        self.assertEqual(out["title"], "Подписка: Мама")
        self.assertEqual(out["sub"], "своя · 2 устройства — Телефон Мамы, Ноутбук")
        self.assertEqual(len(out["warn"]), 1)                                      # hy2, wg and line 6 of the phone
        self.assertIn("3 строки", out["warn"][0])
        self.assertEqual((out["dis0"], out["dis1"]), (True, False))
        self.assertEqual(out["preview"][:2], ["goKaskad PRO · AmneziaWG 3.1 · Телефон Мамы", "goKaskad PRO · VLESS · Телефон Мамы"])
        self.assertEqual((out["stale"] >= 2, out["refresh"]), (True, True))
        self.assertIn("недопустимый знак", out["inPlace"])
        body = {"section": "sub", "value": {"own": {"v": 1, "rows": [{"kind": "awg3", "addr": "main"}, {"kind": "vless", "addr": "main"}], "title": "Семья"}}, "ver": "v1"}
        self.assertEqual(out["put"], [["user", "u-00000001", body]] * 3)
        self.assertEqual((out["saved"], out["res"], out["closed"]), (True, True, True))


# ── «Что изменится» у «Как выше» своего пути в node: lvChgConfirm и lvChanges из app.js ─────────────────────────────
# Р1, Р2 шаблона — окна pages/templates.js полосы В (решение координатора 02.11 при слиянии; их проверки —
# tests/test_3316_levels_ui.py TemplatesPageTest: dry → ver, исход удаления обязателен, sub_inherit)
CHG_FN = ("lvChgConfirm", "lvChanges", "lvDiffText", "cfgValText")      # слова значений — cfgValText блока 13c (REV-3316-pull Н5)
CHG_STUBS = r"""
const routeThrough = (p) => p.via !== "direct" && p.via !== "block";
const routeText = (r) => "Группа «Основная»";
const lvRuName = (g) => g, DASH = "—";
"""


def chg_scope():
    return scope() + CHG_STUBS + "\n".join(jsparts.function(APP, n) for n in CHG_FN) + "\n"


@unittest.skipUnless(HAS_NODE, "no node")
class ChangesConfirmTest(unittest.TestCase):
    def test_names_as_text_case_kept_and_the_answer(self):
        out = run(chg_scope(), r"""
const o = {};
const ch = { path: [{ device: { id: "d-1", name: "<i>ТВ</i>" }, before: { via: "pool", fail: "block", rules: "all_exit" }, after: { via: "direct", fail: "block", rules: "all_exit" } }], sub: [{ device: "d-1" }] };
const pr = lvChgConfirm({ title: "Как выше?", changes: ch, okLabel: "Применить" });
await settle();
const d = DLG[0];
o.title = d.box.querySelector(".gx-sheet__title").textContent;
o.impact = texts(d.box, ".gx-impact__i");
o.vdevs = texts(d.box, ".gx-vdevs");
o.bars = d.box.querySelectorAll(".kk-rg__row").length;
o.italic = d.box.querySelectorAll("i").filter((x) => x.textContent === "ТВ").length;
btn(d.foot, "Применить").click();
o.res = await pr;
console.log(JSON.stringify(o));
""")
        self.assertEqual(out["title"], "Как выше?")
        self.assertEqual(len(out["impact"]), 2)                                  # путь и подписка
        self.assertTrue(out["bars"] >= 1)
        self.assertIn("<i>ТВ</i>", out["vdevs"][0])                             # имя — только текстом
        self.assertIn("группа «Основная» → напрямую", out["vdevs"][0])         # the name is not lowercased
        self.assertEqual(out["italic"], 0)
        self.assertTrue(out["res"])


MOCK_SCRIPT = r"""
globalThis.window = globalThis;
globalThis.location = new URL("http://127.0.0.1/index.html?mock=1&lat=0");
require(process.argv[2]);
require(process.argv[3]);
const f = async (m, p) => { const r = await window.KASKAD_MOCK.fetch(p, { method: m, headers: { "X-Kaskad-Admin": "1" } }); return [r.status, await r.json()]; };
(async () => {
  const out = {};
  out.mama = await f("GET", "/api/gw/users/u-1a2b3c4d/sub/plan");
  out.gone = await f("GET", "/api/gw/users/u-00000000/sub/plan");
  console.log(JSON.stringify(out));
})();
"""


@unittest.skipUnless(HAS_NODE, "no node")
class MockPlanTest(unittest.TestCase):
    def test_the_demo_answers_the_plan_without_keys(self):
        with tempfile.TemporaryDirectory() as d:
            script = os.path.join(d, "mock_plan.js")
            with open(script, "w", encoding="utf-8") as fh:
                fh.write(MOCK_SCRIPT)
            r = subprocess.run(["node", script, os.path.join(STATIC, "dev-mock.js"), os.path.join(STATIC, "dev-mock-cfg.js")],
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr.decode("utf-8", "replace")[:500])
        out = json.loads(r.stdout.decode("utf-8"))
        status, plan = out["mama"]
        self.assertEqual(status, 200)
        self.assertEqual(sorted(plan), ["devices", "lines", "ok", "recipe", "title", "user"])
        self.assertEqual(plan["title"], "Семья")
        phone = [x for x in plan["devices"] if x["id"] == "d-7ae67ae0"][0]
        self.assertEqual([x["kind"] for x in phone["rows"]], ["vless", "awg3"])
        # 3.3.7.17 Ш7б: строка рецепта — с номером, адресом, повтором и заметками (userpage.sub_plan)
        self.assertEqual(sorted(phone["rows"][0]), ["addr", "inbound", "kind", "n", "notes", "ok", "same", "text", "why"])
        names = [x["name"] for x in plan["lines"] if x["device"] == "d-7ae67ae0"]
        self.assertEqual(names, ["goKaskad PRO · VLESS · Телефон Мамы", "goKaskad PRO · AmneziaWG 3.1 · Телефон Мамы",
                                 "goKaskad PRO · VLESS · Телефон Мамы · IPv6", "goKaskad PRO · AmneziaWG 3.1 · Телефон Мамы · IPv6"])
        dacha = [x for x in plan["devices"] if x["id"] == "d-b1c2d3e4"][0]
        self.assertEqual([(x["kind"], x["why"]) for x in dacha["rows"]], [("vless", "no_access"), ("awg3", "no_access")])
        blob = json.dumps(plan)
        for bad in ("vless://", "PrivateKey", "uuid", "/p/"):
            self.assertNotIn(bad, blob)
        self.assertEqual((out["gone"][0], out["gone"][1]["code"]), (404, "gone"))


if __name__ == "__main__":
    unittest.main()
