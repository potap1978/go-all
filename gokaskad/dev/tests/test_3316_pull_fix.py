"""3.3.7.16 — правки натяжки по проверке stand/logs/REV-3316-pull.md (Н1–Н9): строка группы с подпиской из живого шаблона —
не «как без рецепта» (поломка — только по ``sub.broken`` сервера, CONTRACT §5); число «Без группы»; имя у метки группы не
срезано (детектор ``pname``); одно правило плиток пути на группы, шаблоны и лист устройства; «Пускать напрямую?» — один
раз и после ⚠РФ; запись уровня — с ``ver`` карточки; «своя у «Мама»»; удаление шаблона по устаревшему списку; короткое
сообщение о битой группе на телефоне. Каждый тест падает на 25284587 (до правки)."""

# k3-select: dirs=lib/kaskad/panel/static — копия статики панели со старым правилом метки группы (NameCutInChromeTest)
import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest

from tests import jsparts
from tests.test_panel_f0 import APP, read
from tests.test_panel_rf_js import run
from tests.test_3316_levels_ui import DIRECT, HOME, PEOPLE, RF, scope, tpl_scope, with_parts

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STATIC = os.path.join(ROOT, "lib", "kaskad", "panel", "static")
TOOL = os.path.join(ROOT, "tools", "k3_layout_check.mjs")
HAS_NODE = shutil.which("node") is not None
CHROMES = ("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome", "/usr/bin/google-chrome", "/usr/bin/chromium",
           "/usr/bin/chromium-browser")
CHROME = next((p for p in ((os.environ.get("CHROME") or None),) + CHROMES if p and os.path.exists(p)), None)

DOM = {"id": "t-4d5e6f", "name": "Дом"}
GROUPS = {"items": [
    {"id": "ug-1a2b3c", "name": "Семья", "users": ["u-00000001"], "ver": "v-g1",
     "path": {"src": "tpl", "tpl": DOM, "broken": False}, "sub": {"src": "tpl", "tpl": DOM, "broken": False}},
    {"id": "ug-8d9e0f", "name": "Гости", "users": ["u-00000002"], "ver": "v-g2",
     "path": {"src": "tpl", "tpl": {"id": "t-0dead0", "name": None}, "broken": True},
     "sub": {"src": "tpl", "tpl": {"id": "t-0dead0", "name": None}, "broken": True}}], "max": 50}


def ug_scope(lang="ru", phone=False):
    return scope(lang, phone) + r"""
R.people.data = %s;
R.ugroups.data = %s;
R.templates.data = { items: [], builtin: [], max: 50 };
""" % (json.dumps(PEOPLE), json.dumps(GROUPS)) + with_parts("ugroups") + r"""
const PT = PARTS["ugroups"];
const ROOT = document.createElement("div");
"""


@unittest.skipUnless(HAS_NODE, "no node")
class GroupRowSubTest(unittest.TestCase):
    """Н1, Н4: в строке списка нет ``value`` подписки — «как без рецепта» только по ``sub.broken``; сообщение о битой
    группе говорит и о подписке."""

    def test_live_template_is_not_as_without_a_recipe(self):
        out = run(ug_scope(), r"""
PT.build(ROOT, {}); await settle();
const subs = ROOT.querySelectorAll(".lv-c-sub").map((c) => c.querySelector(".lv-src")).filter(Boolean).map((n) => [n.textContent, n.className.indexOf("lv-src--bad") >= 0]);
const row = cfgRowField({ src: "tpl", tpl: { name: "Дом" } });
console.log(JSON.stringify({ subs, al: ROOT.querySelectorAll(".gx-al").map((n) => n.textContent),
  short: cfgFromText(row, { level: "ugroup", sub: true, short: true }), bad: cfgFrom(row, { level: "ugroup", sub: true }).className,
  broken: cfgFromText(cfgRowField({ src: "tpl", tpl: { id: "t-0dead0" }, broken: true }), { level: "ugroup", sub: true, full: true }) }));
""")
        self.assertEqual(out["subs"], [["из шаблона «Дом»", False], ["как без рецепта", True]])
        self.assertEqual(out["short"], "из шаблона «Дом»")
        self.assertNotIn("lv-src--bad", out["bad"])
        self.assertTrue(out["broken"].startswith("как без рецепта — шаблона"), out["broken"])
        self.assertEqual(len(out["al"]), 1)
        self.assertIn("подписка — как без рецепта", out["al"][0])                  # ug.brokenAlSub (доска Г1)

    def test_phone_message_is_short_as_on_the_board(self):
        """Н9: Г6 — «“Guests”: blocked — the template t-0dead0 is gone.» и «Choose a path.» (2 строки на 390)."""
        ru = run(ug_scope(phone=True), r"""
PT.phone(ROOT, {}); await settle();
console.log(JSON.stringify({ al: ROOT.querySelectorAll(".gx-al").map((n) => n.textContent) }));
""")
        en = run(ug_scope("en", phone=True), r"""
PT.phone(ROOT, {}); await settle();
console.log(JSON.stringify({ al: ROOT.querySelectorAll(".gx-al").map((n) => n.textContent) }));
""")
        self.assertEqual(ru["al"], ["«Гости»: заблокировано — шаблона t-0dead0 больше нет. Выберите путь."])
        self.assertEqual(en["al"], ["“Гости”: blocked — the template t-0dead0 is gone. Choose a path."])


@unittest.skipUnless(HAS_NODE, "no node")
class MockGroupRowTest(unittest.TestCase):
    def test_the_mock_says_sub_broken_as_the_server(self):
        script = r"""
globalThis.window = globalThis;
globalThis.location = new URL("http://127.0.0.1/index.html?mock=1&lat=0");
require(process.argv[2]);
require(process.argv[3]);
(async () => {
  const r = await window.KASKAD_MOCK.fetch("/api/gw/ugroups", { method: "GET", headers: { "X-Kaskad-Admin": "1" } });
  console.log(JSON.stringify((await r.json()).items.map((g) => [g.id, g.sub])));
})();
"""
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "m.js")
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(script)
            r = subprocess.run(["node", path, os.path.join(STATIC, "dev-mock.js"), os.path.join(STATIC, "dev-mock-cfg.js")],
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr.decode("utf-8", "replace")[:500])
        subs = dict(json.loads(r.stdout.decode("utf-8")))
        self.assertIs(subs["ug-8d9e0f"]["broken"], True)                             # «Гости» — ссылка на t-0dead0
        self.assertTrue(all(isinstance(s.get("broken"), bool) for s in subs.values()), subs)


@unittest.skipUnless(HAS_NODE, "no node")
class NoGroupCountTest(unittest.TestCase):
    def test_no_group_counts_users_not_in_any_group(self):
        """Н2: 4 пользователя, 3 в группах — «Без группы» 1 (предикат ждёт uid, а не объект пользователя)."""
        fns = "\n".join([jsparts.const(APP, "ugList"), jsparts.function(APP, "ppGroupUsers"),
                         jsparts.function(APP, "ppUserStale30"), jsparts.function(APP, "peopleCounts")])
        out = run("", r"""
const isObj = (x) => !!x && typeof x === "object" && !Array.isArray(x);
const u = (id) => ({ id, enabled: true, devices: [] });
const R = { people: { loaded: true, data: { users: [u("u-1"), u("u-2"), u("u-3"), u("u-4")] } },
  ugroups: { loaded: true, missing: false, data: { items: [{ id: "ug-000001", name: "Семья", users: ["u-1", "u-2"] }, { id: "ug-000002", name: "Гости", users: ["u-3"] }] } } };
const devLive = () => ({}), netMarks = () => [], psWaitN = () => 0, actNow = () => null;
""" + fns + r"""
console.log(JSON.stringify(peopleCounts()));
""")
        self.assertEqual(out["nogroup"], 1)
        self.assertEqual([g["n"] for g in out["groups"]], [2, 1])


@unittest.skipUnless(HAS_NODE, "no node")
class PathTilesTest(unittest.TestCase):
    """Н5: одно правило плиток пути (блок 13c) — у листа устройства (блок АБ) тот же вид, что на доске О1 и О1·битая."""

    def test_one_rule_for_the_sheet_and_the_groups(self):
        ab = APP[APP.index("  // ── 3.3.7.16 АБ: путь трафика и подписка уровня"):]
        ab = ab[:ab.index("  // «Подписка» уровня (О1")]
        for gone in ("lvRouteVal", "lvRuVal", "pthRuName", "pthWhy", "PTH_WHY", "pth.blocked"):
            self.assertFalse(gone in APP, gone)
        self.assertEqual(len(re.findall(r"const LV_RU_CLS = ", APP)), 1)
        self.assertEqual(len(re.findall(r"lv-v--dom", APP)), 1)                     # класс решения владельца — в одном месте
        self.assertEqual(len(re.findall(r"pth\.why\.", APP + read("i18n-ru.js") + read("i18n-en.js"))), 0)   # причины — lv.why.*
        self.assertIn('cfgRouteVals(route && route.value, { sm: true, long: false })', ab)
        self.assertIn('cfgVal(ru && ru.value, "ru", { sm: true })', ab)
        self.assertIn("cfgBrokenText(bad)", ab)
        self.assertIn("cfgValText(p, \"via\")", jsparts.function(APP, "lvDiffText"))

    def test_tiles_as_on_the_board(self):
        out = run(scope(), r"""
window.KaskadIcons = { svg: (name, px) => { const s = document.createElement("svg"); s.setAttribute("width", String(px)); return s; } };
const tiles = (n) => n.querySelectorAll(".lv-v").map((x) => [x.className, x.querySelector(".lv-v__t").textContent, x.querySelector("svg") ? x.querySelector("svg").getAttribute("width") : null]);
console.log(JSON.stringify({
  o1: tiles(cfgRouteVals({ via: "pool", fail: "direct" }, { sm: true, long: false })),
  o1ru: tiles(el("span", {}, cfgVal({ rules: "ru_direct", ru_via: "direct" }, "ru", { sm: true }))),
  o1b: tiles(cfgRouteVals({ via: "block", fail: "block" }, { sm: true, long: false })),
  p1b: tiles(cfgRouteVals({ via: "block", fail: "block" })),
  p1: tiles(cfgRouteVals({ via: "pool", fail: "direct" })),
  ruVia: cfgValText({ rules: "ru_direct", ru_via: "office" }, "ru") }));
""")
        self.assertEqual([x[:2] for x in out["o1"]], [["lv-v lv-v--sm", "группа «Основная»"], ["lv-v lv-v--sm lv-v--direct", "при отказе: напрямую"]])
        self.assertEqual([x[:2] for x in out["o1ru"]], [["lv-v lv-v--sm lv-v--dom", "напрямую"]])
        # битая ссылка: «блок» и «при отказе: блок» рядом (доска О1·битая, П1·битая — круг 2 п. 1)
        self.assertEqual([x[:2] for x in out["o1b"]], [["lv-v lv-v--sm lv-v--block", "блок"], ["lv-v lv-v--sm lv-v--block", "при отказе: блок"]])
        self.assertEqual([x[:2] for x in out["p1b"]], [["lv-v lv-v--block", "блок"], ["lv-v lv-v--sm lv-v--block", "при отказе: блок"]])
        self.assertEqual(out["p1"][0][1], "через выходы · группа «Основная»")
        self.assertEqual(out["ruVia"], "через «Офис»")
        icons = [x[2] for k in ("o1", "o1ru", "o1b", "p1b") for x in out[k]]
        # значки — 14 у обеих плиток (доска r2 3.3.7.17, kit.js tile; REV-3317-Sh7b З-3; доска r3 3.3.7.16 п. 7: плашка
        # значения 24 со значком 14 везде; на доске 3.3.7.16 было 12 / 14)
        self.assertEqual(icons, ["14"] * 7)


@unittest.skipUnless(HAS_NODE, "no node")
class DirectOnceTest(unittest.TestCase):
    """Н6: 409 direct_ok → «Да» → 409 ⚠РФ → галочка → та же кнопка: окно «Пускать напрямую?» — один раз, в последнем
    запросе и direct_ok, и confirm_not_rf."""

    def test_issue_direct_then_rf_then_ok(self):
        out = run(tpl_scope(), r"""
ANSWERS["templates.issue"] = (id, b, dry) => (dry ? { dry: true, ver: "iv-1", changes: { path: [] } }
  : !b.direct_ok ? %s : !b.confirm_not_rf ? %s : { template: { id, name: "Дом" }, ver: "v2", changes: {} });
PT.issue("t-4d5e6f"); await settle();
const d = top();
d.body.querySelector('[data-key="user:u-00000001"]').click(); await settle();
footBtn(d, "Выдать").click(); await settle();
d.body.querySelector('[data-rf="box"]').querySelector(".gx-checkcard").click(); await settle();
footBtn(d, "Выдать").click(); await settle();
const sends = CALLS.filter((c) => c.name === "templates.issue" && !c.args[2]).map((c) => c.args[1]);
console.log(JSON.stringify({ direct: DIRECT.length, sends, closed: !d.open }));
""" % (json.dumps(DIRECT), json.dumps(RF)))
        self.assertEqual(out["direct"], 1)
        self.assertEqual(len(out["sends"]), 3)
        last = out["sends"][-1]
        self.assertEqual((last.get("direct_ok"), last.get("confirm_not_rf"), last.get("orgs"), last.get("ver")), (True, True, ["meta"], "iv-1"))
        self.assertTrue(out["closed"])

    def test_save_direct_then_rf_then_ok(self):
        out = run(tpl_scope(), r"""
const home = %s;
ANSWERS["templates.get"] = home;
ANSWERS["templates.put"] = (id, b, dry) => (dry ? { dry: true, changes: { path: [] } } : !b.direct_ok ? %s : !b.confirm_not_rf ? %s : { template: home, ver: "v-new", changes: {} });
PT.build(ROOT, { focus: "t-4d5e6f" }); await settle();
ROOT.querySelector('[data-fld="route"]').querySelectorAll('.gx-seg')[1].querySelectorAll("button").filter((b) => b.textContent === "Блок")[0].click(); await settle();
ROOT.querySelector(".lv-dbar").querySelectorAll("button").filter((b) => b.textContent === "Сохранить")[0].click(); await settle();
const d = top();
footBtn(d, "Сохранить").click(); await settle();
d.body.querySelector('[data-rf="box"]').querySelector(".gx-checkcard").click(); await settle();
footBtn(d, "Сохранить").click(); await settle();
const puts = CALLS.filter((c) => c.name === "templates.put" && !c.args[2]).map((c) => c.args[1]);
console.log(JSON.stringify({ direct: DIRECT.length, n: puts.length, last: puts[puts.length - 1], closed: !d.open }));
""" % (json.dumps(HOME), json.dumps(DIRECT), json.dumps(RF)))
        self.assertEqual(out["direct"], 1)
        self.assertEqual(out["n"], 3)
        self.assertEqual((out["last"].get("direct_ok"), out["last"].get("confirm_not_rf"), out["last"].get("ver")), (True, True, "v-home"))
        self.assertTrue(out["closed"])


@unittest.skipUnless(HAS_NODE, "no node")
class LevelWriteVerTest(unittest.TestCase):
    """Н7: запись уровня (блок АБ) идёт с ver карточки, а не прогона: устаревшая карточка — 409 object_changed, а не
    запись поверх чужой правки; все вызовы lvCfgWrite отдают ver карточки."""

    def test_the_write_takes_the_ver_of_the_card(self):
        out = run("", r"""
const isObj = (x) => !!x && typeof x === "object" && !Array.isArray(x), arr = (x) => (Array.isArray(x) ? x : []);
const t = (k) => k, CALLS = [], showError = () => {}, lvChgN = () => 0, lvChgConfirm = async () => true, lvStale = () => true;
const API = { cfg: { put: (level, id, body, dry) => { CALLS.push([body, !!dry]); return Promise.resolve(dry ? { dry: true, ver: "v-server", changes: {} } : { ok: true }); } } };
const lvSend = (req) => req({});
""" + jsparts.function(APP, "lvCfgWrite") + r"""
await lvCfgWrite("device", "d-1", { section: "sub", inherit: true, ver: "v-card" }, { confirm: false });
console.log(JSON.stringify({ calls: CALLS }));
""")
        self.assertEqual(out["calls"][-1], [{"section": "sub", "inherit": True, "ver": "v-card"}, False])
        calls = re.findall(r"lvCfgWrite\((.*)", APP)
        calls = [c for c in calls if not c.startswith("level, id, body")]
        self.assertEqual(len(calls), 3, calls)
        for c in calls:
            self.assertRegex(c, r"ver: (c0\(L\)\.path\.ver|s\.ver)", c)


@unittest.skipUnless(HAS_NODE, "no node")
class OwnSubTest(unittest.TestCase):
    def test_own_subscription_of_the_user(self):
        """Н8: своя подписка — «своя у «Мама»» и во вкладке пользователя, и у устройства (доска С4); путь — «своё»."""
        out = run(scope(), r"""
const mama = [{ level: "user", id: "u-1", name: "Мама" }];
const f = { value: { v: 1, rows: [{ kind: "vless" }] }, src: "own", from: mama, tpl: null, skipped: [] };
console.log(JSON.stringify({ user: cfgFromText(f, { level: "user", sub: true }), dev: cfgFromText(f, { level: "device", sub: true }),
  path: cfgFromText({ value: {}, src: "own", from: [{ level: "device", id: "d-1", name: "x" }], tpl: null, broken: null }, { level: "device" }) }));
""")
        self.assertEqual((out["user"], out["dev"], out["path"]), ("своя у «Мама»", "своя у «Мама»", "своё"))


@unittest.skipUnless(HAS_NODE, "no node")
class DeleteTemplateTest(unittest.TestCase):
    """Н8: удаление невыданного шаблона — сразу запись без исхода; список устарел (сервер: 409 need: outcome) — окно
    с выбором исхода, а не только текст сервера."""

    NEED = {"status": 409, "code": "need", "error": "Шаблон «Дом» выдан 1 получателю — выберите исход.",
            "data": {"need": "outcome", "issued": [{"level": "user", "id": "u-00000001", "name": "Аня"}], "ver": "v-home"}}

    def test_not_issued_deletes_without_an_outcome(self):
        out = run(tpl_scope(), r"""
R.templates.data.items[0].issued = [];
ANSWERS["templates.del"] = (id, b, dry) => ({ template: { id, name: "Дом" } });
PT.remove("t-4d5e6f"); await settle();
const d = top();
const dis = footBtn(d, "Удалить шаблон").disabled, radios = d.body.querySelectorAll(".gx-radio__i").length;
footBtn(d, "Удалить шаблон").click(); await settle();
console.log(JSON.stringify({ dis, radios, calls: CALLS.filter((c) => c.name === "templates.del").map((c) => [c.args[1], !!c.args[2]]), closed: !d.open }));
""")
        self.assertEqual((out["dis"], out["radios"]), (False, 0))
        self.assertEqual(out["calls"], [[{"ver": "v-home"}, False]])
        self.assertTrue(out["closed"])

    def test_stale_list_asks_for_the_outcome(self):
        out = run(tpl_scope(), r"""
R.templates.data.items[0].issued = [];
let n = 0;
ANSWERS["templates.del"] = (id, b, dry) => (dry ? { dry: true, changes: { path: [] }, sub_inherit: [] } : !b.outcome ? %s : { template: { id, name: "Дом" } });
PT.remove("t-4d5e6f"); await settle();
const d = top();
footBtn(d, "Удалить шаблон").click(); await settle();
const radios = d.body.querySelectorAll(".gx-radio__i").length, dis = footBtn(d, "Удалить шаблон").disabled, text = d.body.textContent, open = d.open;
d.body.querySelectorAll(".gx-radio__i")[0].click(); await settle();
footBtn(d, "Удалить шаблон").click(); await settle();
console.log(JSON.stringify({ radios, dis, text, open, loads: CALLS.filter((c) => c.name === "loadAll").length,
  calls: CALLS.filter((c) => c.name === "templates.del").map((c) => [c.args[1], !!c.args[2]]), closed: !d.open }));
""" % json.dumps(self.NEED))
        self.assertTrue(out["open"])
        self.assertEqual((out["radios"], out["dis"]), (2, True))
        self.assertIn("выдан 1 получателю", out["text"])
        self.assertGreaterEqual(out["loads"], 1)                                       # список «Шаблонов» перечитан
        self.assertEqual(out["calls"][0], [{"ver": "v-home"}, False])
        self.assertEqual(out["calls"][-1], [{"ver": "v-home", "outcome": "unlink"}, False])
        self.assertTrue(out["closed"])


class LayoutViewIsolationTest(unittest.TestCase):
    def test_each_view_starts_without_open_rows_of_earlier_views(self):
        """Детектор: каждый вид начинается без памяти раскрытых строк «Пользователей» прошлых видов той же вкладки
        (раскрытая «Мама» давала чужие находки m:people-* 360 EN и people&ps=pend в части прогона)."""
        with open(TOOL, encoding="utf-8") as f:
            src = f.read()
        m = re.search(r"^const FONT_LS = (.*)$", src, re.M)
        self.assertIsNotNone(m)
        self.assertIn('sessionStorage.removeItem("kaskad-people-open")', m.group(1))
        setups = re.findall(r'await js\(`\$\{FONT_LS\}localStorage\.setItem\("kaskad-appearance-v1"', src)
        reloads = re.findall(r'localStorage\.setItem\("kaskad-appearance-v1"', src)
        self.assertEqual(len(setups), len(reloads))                                  # каждая настройка вида — с FONT_LS


def node_ws():
    try:
        out = subprocess.run(["node", "-e", "process.stdout.write(String(typeof WebSocket))"], stdout=subprocess.PIPE,
                             stderr=subprocess.DEVNULL, timeout=20).stdout
        return out == b"function"
    except (OSError, subprocess.SubprocessError):
        return False


@unittest.skipUnless(CHROME and node_ws(), "no Chrome or node without WebSocket")
class NameCutInChromeTest(unittest.TestCase):
    """Н3: «Пользователи» 1440, «Средне»: у «Мамы» метка группы и «идёт напрямую» — имя целиком; с колонкой имени уже
    самого имени (3.3.7.16 r3: имя — колонкой --pp-nw, метка группы — с одного x, levels.css kk-pp-ug) детектор видит
    «Ма…» правилом pname (ширина текста по Range, scrollWidth её не видит)."""

    def check(self, **env):
        e = dict(os.environ, K3_PAGES="people", **env)
        for k in ("K3_SHARD", "K3_LAYOUT_JOBS", "K3_LAYOUT_MAP_OUT", "K3_FONT"):
            e.pop(k, None)
        r = subprocess.run(["node", TOOL, "1440", "light", "ru"], env=e, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                           universal_newlines=True, timeout=600)
        return r.returncode, r.stdout

    def test_name_is_whole_beside_the_group_tag(self):
        rc, out = self.check()
        self.assertNotIn("pname", out)
        d = tempfile.mkdtemp(prefix="k3pn-")
        self.addCleanup(shutil.rmtree, d, True)
        st = os.path.join(d, "static")
        shutil.copytree(STATIC, st)
        with open(os.path.join(st, "levels.css"), "a", encoding="utf-8") as f:
            # имя срезано, а метка группы видна: ugTagFit прячет такую метку (is-ug-x) — поломка возвращает её
            f.write("\n.gx-xt--k1.kk-pp-ug .gx-xt__nl > .gx-xt__n { max-width: 30px; }"
                    "\n.gx-xt--k1.kk-pp-ug .gx-xt__nl.is-ug-x > .lv-ugt { display: inline-flex; }\n")
        rc2, out2 = self.check(K3_LAYOUT_STATIC=st)
        self.assertEqual(rc2, 1, out2)
        self.assertIn("pname | .gx-xt__n | имя «Мама» срезано", out2)


if __name__ == "__main__":
    unittest.main()
