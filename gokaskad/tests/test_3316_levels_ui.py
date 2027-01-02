"""3.3.7.16, полоса В — натяжка вида «Уровни и шаблоны» (Claude Design r2, handoff/briefs/BRIEF-pull-3316-2026-11-02.md;
CONTRACT-3316-cfg §3–§7): временного раздела ``#cfg-lab`` в выпуске нет; «Пользователи» открывают части «Группы
пользователей» и «Шаблоны» по адресу; общие функции блока 13c ``app.js`` — «откуда» (``cfgFromText``/``cfgFrom``, её
зовёт блок А полосы АБ) и «Что изменится» (``cfgChanges``); части ``pages/templates.js`` и ``pages/ugroups.js`` в node
поверх настоящих ``U`` и функций блока 13c: имена — только текстом, запись идёт по договору §3 (ver из чтения или из
dry, 409 ``direct_ok`` — окно «мимо выходов» и повтор с ``direct_ok``, ⚠РФ — галочка и повтор с ``confirm_not_rf`` и
``orgs``, ``object_changed`` — «Обновить»), «уже выдан» не выбрать, удаление выданного — только с исходом.
Макет ``dev-mock-cfg.js`` (?mock=1) отвечает маршрутами А2/А4 как сервер (перенесено из test_3316_cfg_lab.py)."""

import json
import os
import shutil
import subprocess
import tempfile
import unittest

from tests import jsparts
from tests.test_panel_f0 import APP, nav_scope, read, run_node, window_with
from tests.test_panel_rf_js import run          # its fake DOM goes first

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STATIC = os.path.join(ROOT, "lib", "kaskad", "panel", "static")
HAS_NODE = shutil.which("node") is not None
LAB_FILES = ("pages/cfg-lab.js", "pages/cfg-lab-i18n-ru.js", "pages/cfg-lab-i18n-en.js")


class ReleaseHasNoLabTest(unittest.TestCase):
    """Ф15: the temporary section went away with the design pass — the release has no ``cfg-lab`` in app.js, no page
    files, no title and nothing of it in the payload."""

    def test_no_cfg_lab_in_the_release(self):
        import importlib.util
        for name in LAB_FILES:
            self.assertFalse(os.path.exists(os.path.join(STATIC, name)), name)
        self.assertNotIn("cfg-lab", APP)
        self.assertNotIn("lab: true", APP)
        for name in ("i18n-ru.js", "i18n-en.js"):
            self.assertNotIn("nav.cfgLab", read(name))
        spec = importlib.util.spec_from_file_location("k3_build_payload", os.path.join(ROOT, "tools", "build_payload.py"))
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        self.assertFalse([n for n, _ in mod.collect(os.path.join(ROOT, "lib")) if "cfg-lab" in n])


@unittest.skipUnless(HAS_NODE, "no node")
class AddressTest(unittest.TestCase):
    def test_people_parts_by_address(self):
        out = run_node(window_with("ru", []) + """
const location = { hash: "" };
const t = (k) => k;
%s
const go = (h) => { location.hash = h; const n = navState(); return [n.page, n.tab || "", n.focus || null]; };
console.log(JSON.stringify({ g: go("#people?tab=pgroups&focus=ug-1a2b3c"), tp: go("#people?tab=templates&focus=t-4d5e6f"),
  bad: go("#people?tab=templates&focus=../x"), list: go("#people?tab=templates") }));
""" % nav_scope(mock=False))
        self.assertEqual(out["g"], ["people", "pgroups", "ug-1a2b3c"])
        self.assertEqual(out["tp"], ["people", "templates", "t-4d5e6f"])
        self.assertEqual(out["bad"], ["people", "templates", None])
        self.assertEqual(out["list"], ["people", "templates", None])


# Блок 13c app.js в node: настоящие t/tn над словарями ядра и частей, U, KaskadT (templates.js); вокруг — заглушки
# путей (routeText, группы выходов), K — функции блока 13c и окно-заглушка (DLG), API отвечает из ANSWERS
# (функция вызова или значение; {status, code, data} — отказ), CALLS — что спросила страница
U_CONST = ("known", "isObj", "arr", "txt", "AL_GLYPH", "U", "rfNeedOf", "rfTick", "rsName")
U_FN = ("el", "icon", "append", "findAt", "rfBox", "routeThrough")
PART_DICTS = ("ugroups", "templates")


def block_13c():
    a = APP.index("  // ── 13c. Уровни 3.3.7.16")
    return APP[a:APP.index("  // ── 13a. Каркас", a)]


def scope(lang="ru", phone=False):
    dicts = [read("i18n-ru.js")] + ([read("i18n-en.js")] if lang == "en" else [])
    for p in PART_DICTS:
        dicts.append(read("pages/%s-i18n-ru.js" % p))
        if lang == "en":
            dicts.append(read("pages/%s-i18n-en.js" % p))
    parts = [jsparts.const(APP, n) for n in ("missing", "fill", "raw", "t", "pluralIdx", "tn")]
    parts += [jsparts.const(APP, n) for n in U_CONST] + [jsparts.function(APP, n) for n in U_FN]
    return "\n".join(dicts) + r"""
const LANG = %s;
const PART_D = Object.assign({}, ...%s.map((p) => Object.assign({}, (window.KASKAD_I18N_ADD || {})[p] || {}, LANG === "en" ? ((window.KASKAD_I18N_ADD_EN || {})[p] || {}) : {})));
let DICT = Object.assign({}, PART_D, window.KASKAD_I18N, LANG === "en" ? window.KASKAD_I18N_EN : {});   // ядро сильнее (как addDict)
const fmtInt = (n) => String(n), DASH = "—";
let PHONE = %s;
const isPhone = () => PHONE, SM = () => false, KS = null, mq = () => false, kindOf = () => "", layerStack = [];
""" % (json.dumps(lang), json.dumps(list(PART_DICTS)), "true" if phone else "false") + "\n".join(parts) + r"""
const R = { policy: { loaded: true, missing: false, data: { policy: { groups: [{ id: "main", label: "Основная", role: "exit" }, { id: "office", label: "Офис", role: "ru" }] } } },
  exits: { loaded: true, data: { rows: [] } }, inbounds: { loaded: true, data: [{ kind: "awg31", title: "AmneziaWG 3.1", installed: true }, { kind: "vless", title: "VLESS", installed: false }] },
  people: { loaded: true, data: { users: [], devices: [] } }, ugroups: { loaded: true, data: { items: [], max: 50 } }, templates: { loaded: true, data: { items: [], builtin: [], max: 50 } } };
const routeGroups = () => R.policy.data.policy.groups.filter((g) => g.role !== "ru"), routeGroupLabel = (g) => g.label, exAbRows = () => [], exitOwn = () => true;
const routeText = (r) => (r.via === "pool" ? t("route.group", { name: "Основная" }) : String(r.via).indexOf("group:") === 0 ? t("route.group", { name: r.via.slice(6) }) : String(r.via));
const ON_DOTS = 5, actNow = () => null, actCell = () => null, actOff = () => true, actSpark = () => null, actUser = () => null, devLive = () => null, findUser = () => null, openActGraph = () => {}, xtOnline = () => null;
""" + block_13c() + r"""
""" + read("templates.js") + r"""
const noop = () => {};
window.KaskadT.init({ el, t, tn, icon, isPhone, U, Kit: {}, layers: { openDialog: noop, openSheet: noop, openMenu: noop, confirmDialog: noop, typedConfirm: noop, toast: noop } });
const CALLS = [], ANSWERS = {}, GO = [], TOASTS = [], DLG = [], DIRECT = [];
let DIRECT_OK = true;                                          // окно «мимо выходов»: true — «Выбрать напрямую», false — «Отмена»
const answer = (name, args) => {
  CALLS.push({ name, args: JSON.parse(JSON.stringify(args)) });
  let a = ANSWERS[name];
  if (typeof a === "function") a = a(...args);
  if (a && a.status) { const e = new Error(a.error || "refused"); e.status = a.status; e.code = a.code || null; e.data = a.data || null; return Promise.reject(e); }
  return Promise.resolve(a === undefined ? {} : JSON.parse(JSON.stringify(a)));
};
const api = (group, names) => names.reduce((m, n) => { m[n] = (...args) => answer(group + "." + n, args); return m; }, {});
function openDialog(o) {
  const body = el("div", { class: "dlg-body" }, (o.blocks || []).filter(Boolean)), foot = el("div", { class: "gx-dlg__foot" });
  const d = { o, open: true, body, foot, close() { d.open = false; }, setFoot(xs) { foot.replaceChildren(...xs.filter(Boolean)); } };
  DLG.push(d);
  return d;
}
const top = () => DLG.filter((d) => d.open).pop() || null;
const footBtn = (d, text) => d.foot.querySelectorAll("button").filter((b) => b.textContent.trim() === text)[0] || null;
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const settle = async (ms) => { await sleep(ms || 0); for (let i = 0; i < 8; i += 1) await tick(); };
const K = window.KaskadPanel = { el, t, tn, icon, isPhone, U, Tpl: window.KaskadT, R,
  API: { ugroups: api("ugroups", ["list", "get", "paths", "add", "put", "del"]), cfg: api("cfg", ["get", "put", "unlink"]), templates: api("templates", ["list", "get", "add", "put", "del", "issue"]) },
  load: () => Promise.resolve(), loadAll: (ks) => { CALLS.push({ name: "loadAll", args: [ks] }); return Promise.resolve(); },
  blk: (compute, build, o) => { const n = el("div", { class: (o && o.cls) || "" }); n.replaceChildren(build(compute())); return n; },
  openDialog, toast: (a, b, c) => TOASTS.push([a, b, c]), goNav: (id, o) => GO.push([id, o]), rehead: noop,
  loadPart: (n) => Promise.reject(new Error("unknown part: " + n)),
  directAgain: (e, again) => { DIRECT.push(e.data); if (DIRECT_OK) again(); return Promise.resolve(); },
  rfBox, rfNeedOf: (x) => rfNeedOf(x), rfTick: (n) => rfTick(n), inboundTitle: (k) => { const r = R.inbounds.data.find((x) => x.kind === k); return r ? r.title : k; },
  cfgFrom, cfgFromText, cfgBrokenText, cfgRowField, cfgVal, cfgValText, cfgRouteVals, cfgChanges, cfgRouteEditor, cfgRuEditor, cfgWas, ugActivity,
  part: (id, def) => { PARTS[id] = def; return true; } };
const PARTS = {};
// пауза перед «Что изменится» (?dry=1 после ввода) — не ждать по-настоящему: таймеры страницы идут сразу, порядок тот же
const REAL_TIMEOUT = setTimeout;
globalThis.setTimeout = (f, ms, ...a) => REAL_TIMEOUT(f, 0, ...a);
"""


def with_parts(*names):
    return "\n".join(read("pages/%s.js" % n) for n in names)


@unittest.skipUnless(HAS_NODE, "no node")
class FromTest(unittest.TestCase):
    """«Откуда» (K.cfgFrom / K.cfgFromText) — одна функция для блока А и частей В: источник поля по договору §6.1."""

    def test_phrases_by_source_and_level(self):
        out = run(scope(), r"""
const grp = { level: "ugroup", id: "ug-1a2b3c", name: "Семья" }, usr = { level: "user", id: "u-00000001", name: "Папа" };
const dom = { id: "t-4d5e6f", name: "Дом" };
const f = (src, from, o, extra) => cfgFromText(Object.assign({ value: {}, src, from, tpl: src === "tpl" ? dom : null, broken: null }, extra || {}), o);
console.log(JSON.stringify({
  own: f("own", [{ level: "device", id: "d-1", name: "x" }], { level: "device" }),
  ownUser: f("own", [usr], { level: "device" }),
  tpl: f("tpl", [usr], { level: "user" }),
  tplViaGroup: f("tpl", [grp], { level: "device" }),
  group: f("ugroup", [grp], { level: "user" }),
  def: f("default", [], { level: "device" }),
  brokenShort: f("tpl", [usr], { level: "user" }, { broken: { why: "no_tpl", ref: "t-0dead0" } }),
  brokenFull: f("tpl", [usr], { level: "user", full: true }, { broken: { why: "no_tpl", ref: "t-0dead0" } }),
  subStop: cfgFromText({ value: null, src: "tpl", from: [usr], tpl: { id: "t-0dead0", name: "Старый" }, broken: null, stop: "no_tpl" }, { level: "user", sub: true }),
  subDef: cfgFromText({ value: null, src: "default", from: [], tpl: null, broken: null }, { level: "user", sub: true }),
}));
""")
        self.assertEqual(out["own"], "своё")
        self.assertEqual(out["ownUser"], "своё у пользователя «Папа»")
        self.assertEqual(out["tpl"], "из шаблона «Дом»")
        self.assertEqual(out["tplViaGroup"], "из шаблона «Дом» · через группу «Семья»")
        self.assertEqual(out["group"], "через группу «Семья»")
        self.assertEqual(out["def"], "как по умолчанию")
        self.assertIn("заблокировано", out["brokenShort"])
        self.assertIn("шаблона t-0dead0 больше нет", out["brokenFull"])
        self.assertTrue(out["subStop"].startswith("как без рецепта"), out["subStop"])   # REV-3316-b3-v1 П-1: не «из шаблона» первым
        self.assertNotIn("из шаблона", out["subStop"])
        self.assertEqual(out["subDef"], "как без рецепта")

    def test_node_keeps_names_as_text_and_marks_broken(self):
        out = run(scope(), r"""
const bad = "<b>Злой</b>";
const n = cfgFrom({ value: {}, src: "ugroup", from: [{ level: "ugroup", id: "ug-1a2b3c", name: bad }], tpl: null, broken: { why: "no_group", ref: "ug-1a2b3c" } }, { level: "user" });
console.log(JSON.stringify({ b: n.querySelectorAll("b").length, text: n.textContent, cls: n.className }));
""")
        self.assertEqual(out["b"], 0)
        self.assertIn("<b>Злой</b>", out["text"])
        self.assertIn("lv-src", out["cls"])


@unittest.skipUnless(HAS_NODE, "no node")
class EditorTest(unittest.TestCase):
    """Общий редактор «Российские сайты» (K.cfgRuEditor): без выбранной внутренней группы в поле не появляется «null»
    (replaceChildren с null писал его текстом), на телефоне — список вместо трёх длинных кнопок в ряд."""

    def test_ru_editor_no_null_and_a_list_on_the_phone(self):
        out = run(scope(), r"""
const picked = [];
const desk = cfgRuEditor({ rules: "ru_direct", ru_via: "direct" }, (v) => picked.push(v));
PHONE = true;
const ph = cfgRuEditor({ rules: "all_exit", ru_via: "direct" }, (v) => picked.push(v));
console.log(JSON.stringify({ desk: desk.textContent, seg: desk.querySelectorAll(".gx-seg").length, phSeg: ph.querySelectorAll(".gx-seg").length,
  phSel: ph.querySelectorAll("select").length, ph: ph.textContent }));
""")
        self.assertNotIn("null", out["desk"])
        self.assertNotIn("null", out["ph"])
        self.assertEqual((out["seg"], out["phSeg"], out["phSel"]), (1, 0, 1))


@unittest.skipUnless(HAS_NODE, "no node")
class ChangesTest(unittest.TestCase):
    """«Что изменится» (K.cfgChanges, кадры Р1, В1·РФ): полоски только там, где «до» ≠ «после»; устройства с одинаковой
    сменой — одной строкой, все одного пользователя — «пользователь · N устройств»; пусто — «Путь ни у кого не сменится»
    (или свой текст opt.nothing)."""

    def test_grouped_lines_and_bars(self):
        out = run(scope(), r"""
const P = (v, f, rules, ru) => ({ via: v, fail: f, rules: rules || "all_exit", ru_via: ru || "direct" });
const row = (did, dn, uid, un, b, a) => ({ device: { id: did, name: dn }, user: { id: uid, name: un }, before: b, after: a });
const c1 = cfgChanges({ path: [row("d-1", "Телефон Мамы", "u-1", "Мама", P("pool", "direct"), P("pool", "block")),
  row("d-2", "Ноутбук Папы", "u-2", "Папа", P("pool", "direct"), P("pool", "block"))], direct: [], block: [], sub: [], grant: [] }, { lead: "Выдан 1 группе" });
const c2 = cfgChanges({ path: [1, 2, 3, 4].map((i) => row("d-" + i, "Устр" + i, "u-9", "Тест G3", P("pool", "block"), P("pool", "block", "ru_direct", "direct"))) }, {});
const c3 = cfgChanges({ path: [] }, {}), c4 = cfgChanges({ path: [] }, { nothing: "Путь ни у кого не сменится — останется копия" });
const lines = (c) => c.querySelectorAll(".gx-vdevs").map((p) => p.textContent);
console.log(JSON.stringify({ l1: lines(c1), bars1: c1.querySelectorAll(".kk-rg__row").map((r) => r.textContent), lead: c1.querySelectorAll(".lv-chg__issued").length,
  l2: lines(c2), bars2: c2.querySelectorAll(".kk-rg__row").length, e3: c3.textContent, e4: c4.textContent }));
""")
        self.assertEqual(out["l1"], ["Телефон Мамы, Ноутбук Папы — при отказе: напрямую → блок"])
        self.assertEqual(out["bars1"], ["При отказе — напрямую0из 2"])
        self.assertEqual(out["lead"], 1)
        self.assertEqual(out["l2"], ["Тест G3 · 4 устройства — российские сайты: как всё остальное → напрямую"])
        self.assertEqual(out["bars2"], 1)
        self.assertIn("Путь ни у кого не сменится", out["e3"])
        self.assertIn("останется копия", out["e4"])


HOME = {"id": "t-4d5e6f", "name": "<img src=x onerror=alert(1)>", "from_builtin": None, "ver": "v-home",
        "sections": {"path": {"route": {"via": "pool", "fail": "direct"}, "rules": "all_exit", "ru_via": "direct"},
                     "sub": {"v": 1, "rows": [{"kind": "awg31"}, {"kind": "vless"}]}},
        "issued": [{"level": "device", "id": "d-00000002", "name": "Ноутбук", "sections": ["path"]}]}
BUILTIN = [{"id": "b-exits", "name": "Всё через выходы", "sections": {"path": {"route": {"via": "pool", "fail": "block"}, "rules": "all_exit", "ru_via": "direct"}}},
           {"id": "b-ru-direct", "name": "Россия напрямую", "sections": {"path": {"route": {"via": "pool", "fail": "block"}, "rules": "ru_direct", "ru_via": "direct"}}}]
PEOPLE = {"users": [{"id": "u-00000001", "name": "Аня", "devices": ["d-00000001"]}, {"id": "u-00000002", "name": "<b>Борис</b>", "devices": ["d-00000002"]}],
          "devices": [{"id": "d-00000001", "name": "Телефон", "user": "u-00000001"}, {"id": "d-00000002", "name": "Ноутбук", "user": "u-00000002"}]}
GROUPS = {"items": [{"id": "ug-1a2b3c", "name": "<i>Семья</i>", "users": ["u-00000001"], "ver": "v-g1",
                     "path": {"src": "tpl", "tpl": {"id": "t-0dead0", "name": "?"}, "broken": True}, "sub": {"src": "default", "tpl": None, "broken": False}}], "max": 50}
RF = {"status": 409, "code": "rf", "error": "⚠РФ", "data": {"need": "rf_consent", "block": "BLOCK", "consent": "TICK", "orgs": ["meta"]}}
DIRECT = {"status": 409, "code": "direct_ok", "error": "1 устройство пойдёт мимо выходов — подтвердите.",
          "data": {"need": "direct_ok", "direct": [{"device": {"id": "d-00000001", "name": "Телефон"}, "user": {"id": "u-00000001", "name": "Аня"}, "via": "pool", "fail": "direct"}]}}


def tpl_scope(lang="ru", phone=False):
    return scope(lang, phone) + r"""
R.templates.data = { items: [%s], builtin: %s, max: 50 };
R.people.data = %s;
R.ugroups.data = %s;
""" % (json.dumps(HOME), json.dumps(BUILTIN), json.dumps(PEOPLE), json.dumps(GROUPS)) + with_parts("templates") + r"""
const PT = PARTS["templates"];
const ROOT = document.createElement("div");
"""


@unittest.skipUnless(HAS_NODE, "no node")
class TemplatesPageTest(unittest.TestCase):
    def test_list_names_are_text_and_builtins_apart(self):
        out = run(tpl_scope(), r"""
PT.build(ROOT, {});
await settle();
console.log(JSON.stringify({ img: ROOT.querySelectorAll("img").length, text: ROOT.textContent,
  own: ROOT.querySelectorAll(".lv-tpx:not(.lv-tpx--bi)")[0].querySelectorAll("[data-tpl]").map((n) => n.getAttribute("data-tpl")),
  bi: ROOT.querySelector(".lv-tpx--bi").querySelectorAll("[data-tpl]").map((n) => n.getAttribute("data-tpl")) }));
""")
        self.assertEqual(out["img"], 0)
        self.assertIn("<img src=x onerror=alert(1)>", out["text"])
        self.assertIn("Своих шаблонов: 1 из 50", out["text"])
        self.assertIn("1 устройству", out["text"])
        self.assertEqual(out["own"], ["t-4d5e6f"])
        self.assertEqual(out["bi"], ["b-exits", "b-ru-direct"])

    def test_issue_dry_ver_direct_and_given(self):
        out = run(tpl_scope(), r"""
ANSWERS["templates.issue"] = (id, b, dry) => (dry ? { dry: true, ver: "iv-1", changes: { path: [], direct: [{ device: { id: "d-00000001" } }], sub: [], grant: [] } }
  : b.direct_ok ? { template: { id, name: "Дом" }, ver: "v2", changes: {} } : %s);
PT.issue("t-4d5e6f");
await settle();
const d = top();
const given = d.body.querySelector('[data-key="device:d-00000002"]');
given.click(); await settle();
const keys = () => d.body.querySelectorAll('.gx-check__i[data-key]').filter((b) => b.getAttribute("aria-checked") === "true").map((b) => b.getAttribute("data-key"));
const k0 = keys(), okBefore = footBtn(d, "Выдать").disabled;
d.body.querySelector('[data-key="user:u-00000002"]').click();
await settle();
const dryCall = CALLS.filter((c) => c.name === "templates.issue").pop();
const hint = d.foot.textContent;
footBtn(d, "Выдать").click(); await settle();
const sends = CALLS.filter((c) => c.name === "templates.issue" && !c.args[2]).map((c) => c.args[1]);
console.log(JSON.stringify({ given: [given.getAttribute("aria-disabled"), k0], okBefore, dry: dryCall.args, hint, sends, direct: DIRECT.length, closed: !d.open,
  b: d.body.querySelectorAll("b").length, toast: TOASTS.map((x) => x[0]) }));
""" % json.dumps(DIRECT))
        self.assertEqual(out["given"], ["true", ["device:d-00000002"]])        # «уже выдан» — отмечен, не снять
        self.assertTrue(out["okBefore"])                                        # никого не выбрали — «Выдать» неактивна
        self.assertEqual(out["dry"][0], "t-4d5e6f")
        self.assertEqual(out["dry"][1]["targets"], ["user:u-00000002"])
        self.assertEqual((out["dry"][1]["ver"], out["dry"][1]["grant"], out["dry"][2]), ("v-home", ["awg31"], True))   # VLESS не установлен — не выдаётся
        self.assertIn("мимо выходов", out["hint"])
        self.assertEqual([s.get("ver") for s in out["sends"]], ["iv-1", "iv-1"])  # ver — из dry
        self.assertEqual([bool(s.get("direct_ok")) for s in out["sends"]], [False, True])
        self.assertEqual(out["direct"], 1)
        self.assertTrue(out["closed"])
        self.assertEqual(out["b"], 0)                                           # «<b>Борис</b>» — текстом
        self.assertTrue(out["toast"] and "выдан" in out["toast"][0])

    def test_issue_rf_tick_then_the_same_button(self):
        out = run(tpl_scope(), r"""
let n = 0;
ANSWERS["templates.issue"] = (id, b, dry) => (dry ? { dry: true, ver: "iv-b", copy: true, template: { id: null, name: "Россия напрямую (копия 2)" }, changes: { path: [] } }
  : b.confirm_not_rf ? { template: { id: "t-0a0b0c", name: "Россия напрямую (копия 2)" }, ver: "v1", changes: {} } : %s);
PT.issue("b-ru-direct");
await settle();
const d = top();
const copy = d.body.querySelector(".gx-al").textContent;
d.body.querySelector('[data-key="ugroup:ug-1a2b3c"]').click(); await settle();
const copy2 = d.body.querySelector(".gx-al").textContent;
const dry = CALLS.filter((c) => c.name === "templates.issue").pop().args[1];
footBtn(d, "Выдать").click(); await settle();
const box = d.body.querySelectorAll('[data-rf="box"]').length, dis = footBtn(d, "Выдать").disabled, hint = d.foot.textContent;
d.body.querySelector('[data-rf="box"]').querySelector(".gx-checkcard").click(); await settle();
const dis2 = footBtn(d, "Выдать").disabled;
footBtn(d, "Выдать").click(); await settle();
const sends = CALLS.filter((c) => c.name === "templates.issue" && !c.args[2]).map((c) => c.args[1]);
console.log(JSON.stringify({ copy, copy2, dryVer: dry.ver === undefined, box, dis, hint, dis2, sends, closed: !d.open }));
""" % json.dumps(RF))
        self.assertIn("«Россия напрямую (копия)»", out["copy"])
        self.assertIn("«Россия напрямую (копия 2)»", out["copy2"])               # имя копии — из dry (§10 п. 3)
        self.assertTrue(out["dryVer"])                                          # у встроенного ver берётся из dry
        self.assertEqual(out["box"], 1)
        self.assertTrue(out["dis"])
        self.assertIn("Поставьте галочку", out["hint"])
        self.assertFalse(out["dis2"])
        self.assertEqual(len(out["sends"]), 2)
        self.assertEqual((out["sends"][1].get("confirm_not_rf"), out["sends"][1].get("orgs"), out["sends"][1].get("ver")), (True, ["meta"], "iv-b"))
        self.assertTrue(out["closed"])

    def test_issue_not_installed_shows_the_server_text(self):
        out = run(tpl_scope(), r"""
ANSWERS["templates.issue"] = { status: 409, code: "not_installed", error: "Протокол VLESS не установлен на узле — сначала установите его в «Протоколах».", data: { field: "grant", kind: "vless" } };
PT.issue("t-4d5e6f");
await settle();
const d = top();
d.body.querySelector('[data-key="user:u-00000001"]').click(); await settle();
console.log(JSON.stringify({ err: d.body.querySelector(".lv-grant").querySelectorAll(".lv-err").map((n) => n.textContent), off: d.body.querySelectorAll(".gx-chip--app.is-off").map((n) => n.textContent),
  ok: footBtn(d, "Выдать").disabled }));
""")
        self.assertEqual(len(out["err"]), 1)
        self.assertIn("не установлен на узле", out["err"][0])
        self.assertEqual(out["off"], ["VLESS · не установлен"])
        self.assertTrue(out["ok"])

    def test_delete_needs_an_outcome(self):
        out = run(tpl_scope(), r"""
ANSWERS["templates.del"] = (id, b, dry) => (dry ? { dry: true, changes: { path: [] }, sub_inherit: b.outcome === "unlink" ? [{ level: "device", id: "d-00000002", name: "Ноутбук" }] : [] } : { template: { id, name: "Дом" } });
PT.remove("t-4d5e6f"); await settle();
const d = top();
const dis0 = footBtn(d, "Удалить шаблон").disabled, txt0 = d.body.textContent, dry0 = CALLS.filter((c) => c.name === "templates.del").length;
d.body.querySelectorAll(".gx-radio__i")[0].click(); await settle();
const dis1 = footBtn(d, "Удалить шаблон").disabled, txt1 = d.body.textContent;
footBtn(d, "Удалить шаблон").click(); await settle();
console.log(JSON.stringify({ dis0, txt0, dry0, dis1, txt1, calls: CALLS.filter((c) => c.name === "templates.del").map((c) => [c.args[1], c.args[2] || false]), closed: !d.open }));
""")
        self.assertTrue(out["dis0"])                                            # выдан — без исхода не удалить
        self.assertIn("выдан 1 получателю", out["txt0"])
        self.assertIn("Выберите исход", out["txt0"])
        self.assertEqual(out["dry0"], 0)
        self.assertFalse(out["dis1"])
        self.assertIn("Путь ни у кого не сменится — останется копия", out["txt1"])
        self.assertIn("устройство «Ноутбук»", out["txt1"])                      # sub_inherit (§10 п. 4)
        self.assertEqual(out["calls"], [[{"ver": "v-home", "outcome": "unlink"}, True], [{"ver": "v-home", "outcome": "unlink"}, False]])
        self.assertTrue(out["closed"])

    def test_save_issued_goes_by_dry_and_not_issued_saves_at_once(self):
        out = run(tpl_scope(), r"""
const home = %s;
ANSWERS["templates.get"] = home;
ANSWERS["templates.put"] = (id, b, dry) => (dry ? { dry: true, changes: { path: [{ device: { id: "d-00000002", name: "Ноутбук" }, user: { id: "u-00000002", name: "Борис" },
  before: { via: "pool", fail: "direct", rules: "all_exit", ru_via: "direct" }, after: { via: "pool", fail: "block", rules: "all_exit", ru_via: "direct" } }], sub: [] } } : { template: home, ver: "v-new", changes: {} });
PT.build(ROOT, { focus: "t-4d5e6f" }); await settle();
const fail = ROOT.querySelector('[data-fld="route"]').querySelectorAll('.gx-seg')[1];
fail.querySelectorAll("button").filter((b) => b.textContent === "Блок")[0].click(); await settle();
const bar = ROOT.querySelector(".lv-dbar").textContent;
ROOT.querySelector(".lv-dbar").querySelectorAll("button").filter((b) => b.textContent === "Сохранить")[0].click(); await settle();
const d = top();
const sub = d.o.sub, chg = d.body.textContent;
footBtn(d, "Сохранить").click(); await settle();
const puts = CALLS.filter((c) => c.name === "templates.put").map((c) => [c.args[2] || false, c.args[1].ver, c.args[1].sections.path.route.fail, !!c.args[1].sections.sub]);
// не выдан: сразу запись, без окна
home.issued = []; ANSWERS["templates.get"] = home; R.templates.data.items[0].issued = [];
const n0 = DLG.length;
PT.build(ROOT, { focus: "t-4d5e6f" }); await settle();
ROOT.querySelector('[data-fld="route"]').querySelectorAll('.gx-seg')[1].querySelectorAll("button").filter((b) => b.textContent === "Блок")[0].click(); await settle();
ROOT.querySelector(".lv-dbar").querySelectorAll("button").filter((b) => b.textContent === "Сохранить")[0].click(); await settle();
console.log(JSON.stringify({ bar, sub, chg, puts, closed: !d.open, quiet: DLG.length === n0, puts2: CALLS.filter((c) => c.name === "templates.put").length }));
""" % json.dumps(HOME))
        self.assertIn("Изменений: 1", out["bar"])
        self.assertEqual(out["sub"], "Изменений: 1 — путь трафика")
        self.assertIn("Подписка не меняется — правка только пути", out["chg"])
        self.assertIn("Ноутбук · Борис — при отказе: напрямую → блок", out["chg"])
        self.assertEqual(out["puts"], [[True, "v-home", "block", True], [False, "v-home", "block", True]])
        self.assertTrue(out["closed"])
        self.assertTrue(out["quiet"])
        self.assertEqual(out["puts2"], 3)

    def test_english_and_phone(self):
        out = run(tpl_scope("en", phone=True), r"""
PT.phone(ROOT, {}); await settle();
console.log(JSON.stringify({ text: ROOT.textContent, rows: ROOT.querySelectorAll(".gx-mrow").length }));
""")
        self.assertIn("Your templates: 1 of 50", out["text"])
        self.assertIn("Built-in", out["text"])
        self.assertIn("1 device", out["text"])
        self.assertNotIn("MISSING", out["text"])
        self.assertEqual(out["rows"], 3)


def ug_scope():
    return scope() + r"""
R.people.data = %s;
R.ugroups.data = %s;
R.templates.data = { items: [], builtin: [], max: 50 };
""" % (json.dumps(PEOPLE), json.dumps(GROUPS)) + with_parts("ugroups") + r"""
const PT = PARTS["ugroups"];
const ROOT = document.createElement("div");
"""


@unittest.skipUnless(HAS_NODE, "no node")
class UgroupsPageTest(unittest.TestCase):
    def test_list_text_and_one_broken_message(self):
        out = run(ug_scope(), r"""
PT.build(ROOT, {}); await settle();
console.log(JSON.stringify({ i: ROOT.querySelectorAll("i").filter((n) => n.textContent === "Семья").length, text: ROOT.textContent,
  alerts: ROOT.querySelectorAll(".gx-al").length }));
""")
        self.assertEqual(out["i"], 0)
        self.assertIn("<i>Семья</i>", out["text"])
        self.assertIn("заблокировано", out["text"])
        self.assertEqual(out["alerts"], 1)

    def test_edit_dry_then_put_with_ver_and_object_changed(self):
        out = run(ug_scope(), r"""
let stale = true;
ANSWERS["ugroups.put"] = (id, b, dry) => (dry ? { dry: true, changes: { path: [] }, moved: [] } : stale ? { status: 409, code: "object_changed", error: "Уже изменили", data: { ver: "v-g2" } } : { ugroup: { id } });
PT.edit("ug-1a2b3c"); await settle();
const d = top();
d.body.querySelector('[data-uid="u-00000002"]').click(); await settle();
const dry = CALLS.filter((c) => c.name === "ugroups.put").pop().args;
footBtn(d, "Сохранить").click(); await settle();
const warn = d.body.querySelectorAll(".gx-al--warning").length, reload = d.body.querySelectorAll("button").filter((b) => b.textContent.trim() === "Обновить").length;
console.log(JSON.stringify({ dry, warn, reload, open: d.open, b: d.body.querySelectorAll("b").filter((n) => n.textContent === "Борис").length,
  put: CALLS.filter((c) => c.name === "ugroups.put" && !c.args[2]).map((c) => c.args[1]) }));
""")
        self.assertEqual(out["dry"][0], "ug-1a2b3c")
        self.assertEqual(out["dry"][1]["users"], ["u-00000001", "u-00000002"])
        self.assertEqual((out["dry"][1]["ver"], out["dry"][2]), ("v-g1", True))
        self.assertEqual([p["ver"] for p in out["put"]], ["v-g1"])
        self.assertEqual((out["warn"], out["reload"]), (1, 1))
        self.assertTrue(out["open"])
        self.assertEqual(out["b"], 0)


MOCK_SCRIPT = r"""
globalThis.window = globalThis;
globalThis.location = new URL("http://127.0.0.1/index.html?mock=1&lat=0");
require(process.argv[2]);
require(process.argv[3]);
const f = async (m, p, b) => {
  const r = await window.KASKAD_MOCK.fetch(p, { method: m, headers: { "X-Kaskad-Admin": "1" }, body: b ? JSON.stringify(b) : undefined });
  return [r.status, await r.json()];
};
(async () => {
  const out = {};
  out.list = (await f("GET", "/api/gw/ugroups"))[1].items;
  out.paths = await f("GET", "/api/gw/ugroups/ug-5a6b7c/paths");
  out.dev = await f("GET", "/api/gw/cfg/device/d-7ae67ae0");
  out.guest = await f("GET", "/api/gw/cfg/user/u-9c0d1e2f");
  out.gone = await f("GET", "/api/gw/cfg/device/d-00000000");
  out.alien = await f("GET", "/api/gw/cfg/user/d-7ae67ae0");
  const g = (await f("GET", "/api/gw/cfg/ugroup/ug-5a6b7c"))[1];
  out.dry = await f("PUT", "/api/gw/cfg/ugroup/ug-5a6b7c?dry=1", { section: "path", inherit: true });
  out.noVer = await f("PUT", "/api/gw/cfg/ugroup/ug-5a6b7c", { section: "path", inherit: true });
  out.direct = await f("PUT", "/api/gw/cfg/ugroup/ug-5a6b7c", { section: "path", inherit: true, ver: g.path.ver });
  out.kept = (await f("GET", "/api/gw/cfg/ugroup/ug-5a6b7c"))[1].path.route.src;
  out.saved = await f("PUT", "/api/gw/cfg/ugroup/ug-5a6b7c", { section: "path", inherit: true, ver: g.path.ver, direct_ok: true });
  out.stale = await f("PUT", "/api/gw/cfg/ugroup/ug-5a6b7c", { section: "path", inherit: true, ver: g.path.ver });
  out.two = await f("PUT", "/api/gw/cfg/user/u-1a2b3c4d?dry=1", { section: "path", inherit: true, tpl: "t-1a2b3c" });
  out.extra = await f("PUT", "/api/gw/cfg/user/u-1a2b3c4d?dry=1", { section: "path", inherit: true, x: 1 });
  out.subDev = await f("PUT", "/api/gw/cfg/device/d-7ae67ae0?dry=1", { section: "sub", value: { own: { rows: [] } } });
  const tv = (await f("GET", "/api/gw/cfg/device/d-0a1b2c3d"))[1];
  out.own = await f("PUT", "/api/gw/cfg/device/d-0a1b2c3d", { section: "path", ver: tv.path.ver,
    value: { route: { via: "block", fail: "block" }, rules: "all_exit", ru_via: "direct" } });
  out.unlink = await f("POST", "/api/gw/cfg/user/u-1a2b3c4d/unlink?dry=1", { section: "path" });
  // А4 (CONTRACT §7, §10): шаблоны, выдача, «Отвязать»
  out.tpls = await f("GET", "/api/gw/templates");
  out.builtin = await f("GET", "/api/gw/templates/b-exits");
  out.tplGone = await f("GET", "/api/gw/templates/t-000000");
  out.builtinPut = await f("PUT", "/api/gw/templates/b-exits?dry=1", { name: "x" });
  out.laptop = await f("GET", "/api/gw/cfg/device/d-f5a6b7c8");
  out.mama = await f("GET", "/api/gw/cfg/user/u-1a2b3c4d");
  out.tplBuiltinLink = await f("PUT", "/api/gw/cfg/user/u-1a2b3c4d?dry=1", { section: "path", tpl: "b-exits" });
  out.subDevUnlink = await f("POST", "/api/gw/cfg/device/d-f5a6b7c8/unlink?dry=1", { section: "sub" });
  out.unlinkDry = await f("POST", "/api/gw/cfg/device/d-f5a6b7c8/unlink?dry=1", { section: "path" });
  out.unlinked = await f("POST", "/api/gw/cfg/device/d-f5a6b7c8/unlink", { section: "path", ver: out.unlinkDry[1].ver });
  out.issuedAfter = (await f("GET", "/api/gw/templates/t-4d5e6f"))[1].issued;
  out.badTargets = await f("POST", "/api/gw/templates/t-4d5e6f/issue?dry=1", { targets: ["Мама"] });
  out.notInstalled = await f("POST", "/api/gw/templates/t-4d5e6f/issue?dry=1", { targets: ["user:u-1a2b3c4d"], grant: ["sstp"] });
  const iv = (await f("POST", "/api/gw/templates/t-4d5e6f/issue?dry=1", { targets: ["user:u-1a2b3c4d"] }))[1].ver;
  out.mamaBefore = JSON.stringify((await f("GET", "/api/gw/cfg/user/u-1a2b3c4d"))[1]);
  out.notInstalledReal = await f("POST", "/api/gw/templates/t-4d5e6f/issue", { targets: ["user:u-1a2b3c4d"], grant: ["sstp"], ver: iv, direct_ok: true });
  out.mamaKept = JSON.stringify((await f("GET", "/api/gw/cfg/user/u-1a2b3c4d"))[1]);
  out.issued = await f("POST", "/api/gw/templates/t-4d5e6f/issue", { targets: ["user:u-1a2b3c4d"], grant: ["wg"], ver: iv, direct_ok: true });
  out.copyDry = await f("POST", "/api/gw/templates/b-exits/issue?dry=1", { targets: ["ugroup:ug-8d9e0f"] });
  out.copy = await f("POST", "/api/gw/templates/b-exits/issue", { targets: ["ugroup:ug-8d9e0f"], ver: out.copyDry[1].ver });
  out.guestAfter = (await f("GET", "/api/gw/cfg/user/u-9c0d1e2f"))[1].path.ru;     // «Куда» у него своё
  const tv2 = (await f("GET", "/api/gw/templates/t-4d5e6f"))[1].ver;
  out.need = await f("DELETE", "/api/gw/templates/t-4d5e6f", { ver: tv2 });
  out.deleted = await f("DELETE", "/api/gw/templates/t-4d5e6f", { ver: tv2, outcome: "unlink", direct_ok: true });
  out.mamaAfter = (await f("GET", "/api/gw/cfg/user/u-1a2b3c4d"))[1];
  out.notLinked = await f("POST", "/api/gw/cfg/user/u-1a2b3c4d/unlink?dry=1", { section: "sub" });
  console.log(JSON.stringify(out));
})();
"""


@unittest.skipUnless(HAS_NODE, "no node")
class MockCfgTest(unittest.TestCase):
    """dev-mock-cfg.js answers the routes of А2 as the server (CONTRACT §6): ?mock=1 shows the path by levels and the
    map of the path, a write goes by dry → ver → «мимо выходов»; and the routes of А4 (§7, §10)."""

    def run_mock(self):
        with tempfile.TemporaryDirectory() as d:
            script = os.path.join(d, "mock_cfg.js")
            with open(script, "w", encoding="utf-8") as fh:
                fh.write(MOCK_SCRIPT)
            r = subprocess.run(["node", script, os.path.join(STATIC, "dev-mock.js"), os.path.join(STATIC, "dev-mock-cfg.js")],
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr.decode("utf-8", "replace")[:500])
        return json.loads(r.stdout.decode("utf-8"))

    def test_the_routes_of_a2(self):
        out = self.run_mock()
        rows = dict((g["name"], g) for g in out["list"])
        self.assertEqual(rows["Семья"]["path"], {"src": "own", "tpl": None, "broken": False})    # as cfg.ugroup_row
        self.assertEqual(rows["Гости"]["path"]["broken"], True)
        status, paths = out["paths"]
        self.assertEqual(status, 200)
        phone = [x for x in paths["devices"] if x["device"]["id"] == "d-7ae67ae0"][0]
        self.assertEqual((phone["route"]["src"], [x["level"] for x in phone["route"]["from"]]), ("ugroup", ["user", "ugroup"]))
        self.assertEqual(phone["route"]["value"], {"via": "pool", "fail": "block"})
        status, dev = out["dev"]
        self.assertEqual(sorted(dev), ["addr", "id", "level", "name", "path", "sub"])          # 3.3.7.17 Ш7б: раздел «Адрес»
        self.assertEqual(sorted(dev["path"]), ["route", "ru", "ver"])
        self.assertEqual(sorted(dev["path"]["route"]), ["broken", "from", "src", "tpl", "value"])
        self.assertEqual((dev["sub"]["src"], dev["sub"]["value"]["rows"][0]["kind"]), ("own", "vless"))
        self.assertEqual((dev["sub"]["title"]["value"], dev["sub"]["title"]["from"][0]["level"]), ("Семья", "user"))   # §10 п. 1
        guest = out["guest"][1]
        self.assertEqual(guest["path"]["ru"]["broken"], {"why": "no_tpl", "ref": "t-0dead0"})
        self.assertEqual((guest["sub"]["src"], guest["sub"]["value"]), ("tpl", None))           # a link with no recipe
        for k in ("gone", "alien"):
            self.assertEqual((out[k][0], out[k][1]["code"]), (404, "gone"), k)
        status, dry = out["dry"]
        self.assertEqual((status, dry["dry"]), (200, True))
        self.assertEqual([x["device"]["id"] for x in dry["changes"]["direct"]], ["d-7ae67ae0"])   # block -> direct on fail
        self.assertEqual((out["noVer"][0], out["noVer"][1]["code"]), (400, "ver_required"))
        status, direct = out["direct"]
        self.assertEqual((status, direct["code"], direct["data"]["need"]), (409, "direct_ok", "direct_ok"))
        self.assertEqual(direct["data"]["direct"][0]["user"]["name"], "Мама")
        self.assertEqual(out["kept"], "own")                                    # refused — nothing written
        status, saved = out["saved"]
        self.assertEqual((status, saved["path"]["route"]["src"], len(saved["changes"]["direct"])), (200, "default", 1))
        self.assertEqual(saved["ver"], saved["path"]["ver"])
        self.assertEqual((out["stale"][0], out["stale"][1]["code"], out["stale"][1]["data"]["ver"]),
                         (409, "object_changed", saved["ver"]))
        for k in ("two", "extra", "subDev"):
            self.assertEqual((out[k][0], out[k][1]["code"]), (400, "field"), k)
        status, own = out["own"]
        self.assertEqual((status, own["path"]["route"]["src"], own["changes"]["direct"]), (200, "own", []))
        self.assertEqual((out["unlink"][0], out["unlink"][1]["code"], out["unlink"][1]["data"]), (400, "field", {"field": "section"}))

    def test_the_routes_of_a4(self):
        """Templates, issue and «Отвязать» as the server (CONTRACT §7, §10): the new refusals of А4 — ``grant`` of a
        protocol not installed (409 ``not_installed``, nothing written), ``unlink`` with no link (400 ``section``),
        a template given away and deleted without ``outcome`` (409 ``need``); a built-in one is issued as a copy."""
        out = self.run_mock()
        status, tpls = out["tpls"]
        self.assertEqual((status, tpls["max"], [x["id"] for x in tpls["builtin"]]), (200, 50, ["b-exits", "b-ru-direct", "b-sub-vless-awg"]))
        home = tpls["items"][0]
        self.assertEqual(sorted(home), ["from_builtin", "id", "issued", "name", "sections", "ver"])          # as _tpl_json
        self.assertEqual(home["issued"], [{"level": "device", "id": "d-f5a6b7c8", "name": "Ноутбук Папы", "sections": ["path"]}])
        self.assertEqual((out["builtin"][0], out["builtin"][1]["issued"], len(out["builtin"][1]["ver"])), (200, [], 12))
        self.assertEqual((out["tplGone"][0], out["tplGone"][1]["code"]), (404, "gone"))
        self.assertEqual(out["builtinPut"][0], 404)                              # a built-in one is never written
        route = out["laptop"][1]["path"]["route"]
        self.assertEqual((route["src"], route["from"][0]["level"], route["tpl"], route["value"]),
                         ("tpl", "device", {"id": "t-4d5e6f", "name": "Дом"}, {"via": "pool", "fail": "direct"}))
        sub = out["mama"][1]["sub"]
        self.assertEqual((sub["skipped"], sub["title"]["value"], sub["title"]["src"]), ([], "Семья", "own"))   # §10 п. 1
        for k, field in (("tplBuiltinLink", "tpl"), ("subDevUnlink", "field"), ("badTargets", "targets")):
            self.assertEqual((out[k][0], out[k][1]["code"]), (400, "field"), k)
        self.assertEqual(out["badTargets"][1]["data"], {"field": "targets"})
        status, dry = out["unlinkDry"]
        self.assertEqual((status, dry["dry"], dry["changes"]["path"]), (200, True, []))   # the values stay: nothing changes
        status, un = out["unlinked"]
        self.assertEqual((status, un["path"]["route"]["src"], un["path"]["route"]["value"]), (200, "own", {"via": "pool", "fail": "direct"}))
        self.assertEqual(out["issuedAfter"], [])
        for k in ("notInstalled", "notInstalledReal"):                          # §10 п. 9
            self.assertEqual((out[k][0], out[k][1]["code"], out[k][1]["data"]), (409, "not_installed", {"field": "grant", "kind": "sstp"}), k)
            self.assertIn("не установлен на узле", out[k][1]["error"])
        self.assertEqual(out["mamaKept"], out["mamaBefore"])                     # refused — nothing written
        status, issued = out["issued"]
        self.assertEqual((status, issued["template"], issued["copy"]), (200, {"id": "t-4d5e6f", "name": "Дом"}, False))
        self.assertEqual(sorted(issued["changes"]), ["block", "direct", "grant", "path", "sub"])
        self.assertTrue(issued["changes"]["sub"] and issued["changes"]["grant"])
        self.assertTrue(all(x["kinds"] == ["wg"] for x in issued["changes"]["grant"]))
        status, cdry = out["copyDry"]
        self.assertEqual((status, cdry["copy"], cdry["template"]), (200, True, {"id": None, "name": "Всё через выходы (копия)"}))
        status, copy = out["copy"]
        self.assertEqual((status, copy["copy"], copy["template"]["name"]), (200, True, "Всё через выходы (копия)"))
        self.assertRegex(copy["template"]["id"], r"^t-[0-9a-f]{6}$")
        self.assertEqual((out["guestAfter"]["src"], out["guestAfter"]["broken"]), ("tpl", None))   # the broken link is mended
        status, need = out["need"]
        self.assertEqual((status, need["code"], need["data"]["need"]), (409, "need", "outcome"))            # §10 п. 4
        self.assertEqual([x["id"] for x in need["data"]["issued"]], ["u-1a2b3c4d"])
        status, gone = out["deleted"]
        self.assertEqual((status, gone["template"], gone["sub_inherit"]), (200, {"id": "t-4d5e6f", "name": "Дом"}, []))
        after = out["mamaAfter"]
        self.assertEqual((after["path"]["route"]["src"], after["sub"]["src"], after["sub"]["title"]["value"]), ("own", "own", "Дом"))
        self.assertEqual((out["notLinked"][0], out["notLinked"][1]["data"]), (400, {"field": "section"}))   # §10 п. 5


if __name__ == "__main__":
    unittest.main()
