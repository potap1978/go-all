"""Бэклог после выпуска 3.3.7.18 (handoff/GOAL-2026-11-02.md «07.11»; стенд T-3318-recheck*, REV-3318-recheck-fix):

* тост итога удаления (и выключения) ключа, удаления группы и переноса выхода — после перечитывания списка, а не
  рядом с ещё видной плиткой (T-3318-recheck2: «Ключ «demo-a» удалён» и строка на экране);
* Н-3: в окне выдачи, открытом сразу после «Добавить устройство», счёт устройств пользователя — с этим устройством
  (список «Пользователей» к этому мигу ещё прежний: «Иван · 2 устройства» при трёх);
* Н-4: «Применить» в «Настройках протокола», когда план просит подтверждения, — сначала свежий план (?dry, 200) и
  окно подтверждения, потом запись с yes; записи без yes (409 need=yes — «ошибка» в консоли браузера) больше нет;
* Н-6: на 390 метка «сейчас» варианта порта и сети — по своим словам, не во всю ширину; подпись «S4 N» узкого сегмента
  полосы MTU — над полосой, а не срезанная «1» (проверка вида — tools/k3_layout_check.mjs psgrid, вид pset:awg2-s4);
* «применилось ли» после обрыва (как у ключа выхода, T-3318-recheck-fix2 №3) — и для удаления группы, удаления ключа из
  детали выхода, добавления подписки (окно и форма) и её удаления: изменение прошло — тост «…удалена / добавлена ·
  Изменение применилось…», а не «Нет связи… повторите» (повтор дал бы 404 или 409 «уже есть»)."""

import os
import shutil
import unittest

from tests import jsparts
from tests.test_it1_groups import STUB as GROUPS_STUB
from tests.test_panel_kit_s1 import run_node
from tests.test_r15_view import STUBS

STATIC = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "lib", "kaskad", "panel", "static")
HAS_NODE = bool(shutil.which("node"))


def read(name):
    with open(os.path.join(STATIC, name), encoding="utf-8") as f:
        return f.read()


@unittest.skipUnless(HAS_NODE, "no node")
class ToastAfterRereadTest(unittest.TestCase):
    """Тост «Ключ «…» удалён» / «Группа … удалена» / «… перенесён» — когда свежий список уже пришёл."""

    def test_the_tile_of_an_exit(self):
        js = read("app.js")
        out = run_node(STUBS % read("i18n-ru.js") + r"""
let FREE = null;
const LOADS = [], TOASTS = [];
const loadAll = (keys) => { LOADS.push(keys.join(",")); return new Promise((r) => { FREE = r; }); };
const toast = (a, b, tone) => TOASTS.push([a, b, tone]);
const isPhone = () => false, S = { page: "exits" }, phoneExitFocus = () => "", navState = () => ({}), exitDetailBack = () => {};
const tick = () => new Promise((r) => setTimeout(r, 0));
""" + jsparts.const(js, "exitActsDone") + r"""
const out = {};
for (const how of ["ok", "applied", "gone"]) {
  TOASTS.length = 0;
  exitActsDone("ex.deletedT", "demo-a", true, "e-1")({ text: "" }, how);
  await tick();
  const before = TOASTS.length;
  FREE(); await tick();
  out[how] = { before, after: TOASTS.slice() };
}
out.loads = LOADS;
console.log(JSON.stringify(out));
""")
        for how in ("ok", "applied", "gone"):
            self.assertEqual(out[how]["before"], 0, how)                       # без правки — тост сразу, до ответа
            self.assertEqual(len(out[how]["after"]), 1, how)
        self.assertEqual(out["ok"]["after"][0][:1], ["Ключ «demo-a» удалён"])
        self.assertEqual(out["applied"]["after"][0][0], "Ключ «demo-a» удалён")
        self.assertEqual(out["applied"]["after"][0][1], "kit.appliedCut")      # слова — kit-i18n (T-3318-recheck-fix2 №3)
        self.assertEqual(out["loads"][0], "exits,overview,gw,people,policy")

    def groups(self, script):
        js = read("pages/exits-groups.js")
        stub = GROUPS_STUB.replace("reread = () => {}", "reread = () => REREAD()")
        # имя группы — по списку, как настоящее groupLabel: удалённой в свежем списке нет, имя было бы её id
        stub = stub.replace('const groupLabel = (id) => "«" + id + "»";',
                            'const groupLabel = (id) => (groupOf(id) ? "«" + id + "»" : id);')
        self.assertEqual(stub.count("reread = () => REREAD()") + stub.count('groupOf(id) ? "«"'), 2)
        stub = "let REREAD = () => undefined, FREE = null; const TOASTS = [];\n" + stub
        parts = [jsparts.const(js, "withConsent"), jsparts.const(js, "isRuLast"), jsparts.function(js, "mergeNeed"),
                 jsparts.const(js, "movedTo"), jsparts.const(js, "movedText"), jsparts.function(js, "delParams"),
                 jsparts.function(js, "delGroupDialog"), jsparts.function(js, "removeDialog")]
        return run_node(stub + "\n" + "\n".join(parts) + "\n" + script)

    def test_the_group_deleted_and_the_exit_moved(self):
        out = self.groups(r"""
K.toast = (a, b, tone) => TOASTS.push([a, b, tone]);
REREAD = () => new Promise((r) => { FREE = r; });
K.API.groups.del = async () => ({ ok: true });
K.API.exits.move = async () => ({ ok: true });
const out = {};
delGroupDialog("g2");
for (let i = 0; i < 4; i++) await tick();
CA.onDone({ ok: true }, "ok");
await tick();
out.delBefore = TOASTS.length; out.delClosed = DIALOG.closed;
const g2 = GROUPS.splice(GROUPS.findIndex((g) => g.id === "g2"), 1)[0];   // свежий список — без группы
FREE(); await tick();
GROUPS.push(g2);
out.delAfter = TOASTS.map((x) => x[0]);
TOASTS.length = 0;
removeDialog("e1", "g2");
CA.onDone({ ok: true }, "ok");
await tick();
out.moveBefore = TOASTS.length; out.moveClosed = DIALOG.closed;
FREE(); await tick();
out.moveAfter = TOASTS.map((x) => x[0]);
console.log(JSON.stringify(out));
""")
        self.assertEqual((out["delBefore"], out["delClosed"]), (0, True))       # окно закрыто сразу, тост — позже
        self.assertEqual(out["delAfter"], ['ep.groupDeleted{"g":"«g2»"}'])
        self.assertEqual((out["moveBefore"], out["moveClosed"]), (0, True))
        self.assertEqual(out["moveAfter"], ['ep.moved{"name":"N:e1","g":"«main»"}'])

    def test_every_move_waits_for_the_fresh_list(self):
        eg = read("pages/exits-groups.js")
        self.assertEqual(eg.count("fresh.then(() => K.toast(t(\"ep.moved\""), 3)
        self.assertEqual(eg.count("reread(); if (how"), 0)                     # тост до перечитывания — нигде


@unittest.skipUnless(HAS_NODE, "no node")
class GiveCountTest(unittest.TestCase):
    """Н-3 (T-3318-recheck): «<пользователь> · N устройств» шапки окна выдачи."""

    def run_sub(self, lang):
        js = read("app.js")
        words = read("i18n-%s.js" % lang)
        if lang == "en":
            words = read("i18n-ru.js") + "\nconst RU = window.KASKAD_I18N;\n" + words + \
                "\nwindow.KASKAD_I18N = Object.assign({}, RU, window.KASKAD_I18N_EN || window.KASKAD_I18N);"
        return run_node(STUBS % words + r"""
const LANG = "%s", fmtInt = (n) => String(n);
const raw = (k) => (DICT[k] !== undefined ? DICT[k] : k);
""" % lang + jsparts.const(js, "pluralIdx") + "\n" + jsparts.const(js, "tn") + r"""
const USERS = [{ id: "u1", name: "Иван", devices: [{ id: "d1" }, { id: "d2" }] }];
const findUser = (id) => USERS.find((u) => u.id === id) || null;
const protoSort = (k) => k, inboundTitle = (k) => ({ vless: "VLESS", tt: "TrustTunnel" })[k] || k;
""" + jsparts.function(js, "giveSub") + r"""
console.log(JSON.stringify({
  fresh: giveSub(USERS[0], { id: "d3", access: ["tt"] }),           // окно сразу после «Добавить»: d3 в списке ещё нет
  known: giveSub(USERS[0], { id: "d1", access: ["vless"] }),        // устройство из списка — как прежде
  stale: giveSub({ id: "u1", name: "Иван", devices: [] }, { id: "d2", access: [] }),   // строка под фильтром — пользователь целиком
  none: giveSub(null, { id: "d9", access: ["vless"] }) }));
""")

    def test_the_new_device_counts(self):
        out = self.run_sub("ru")
        self.assertEqual(out["fresh"], "Иван · 3 устройства · TrustTunnel")      # без правки — «2 устройства»
        self.assertEqual(out["known"], "Иван · 2 устройства · VLESS")
        self.assertEqual(out["stale"], "Иван · 2 устройства")
        self.assertEqual(out["none"], "VLESS")

    def test_english(self):
        out = self.run_sub("en")
        self.assertEqual(out["fresh"], "Иван · 3 devices · TrustTunnel")
        self.assertEqual(out["known"], "Иван · 2 devices · VLESS")


@unittest.skipUnless(HAS_NODE, "no node")
class FirstAskTest(unittest.TestCase):
    """Н-4 (T-3318-recheck): psFirstAsk — что делать на первое «Применить» окна «Настройки протокола»."""

    def test_the_first_press(self):
        js = read("app.js")
        out = run_node(STUBS % read("i18n-ru.js") + jsparts.function(js, "psHit") + "\n" + jsparts.const(js, "psDirect") + "\n" +
                       jsparts.function(js, "psFirstAsk") + r"""
const HARD = { need_yes: true, changed: { net: { old: "10.77.4.0/24", new: "10.77.42.0/24" } }, reissue: { hard: [{ id: "d1" }] } };
const XRAY = { need_yes: true, via_xray: true, reissue: { hard: [] } };
const SOFT = { need_yes: false, changed: { port: { old: 1, new: 2 } } };
const out = {};
const ask = async (name, plan, fresh) => { let n = 0;
  const r = await psFirstAsk(plan, () => { n++; return Promise.resolve(fresh); });
  out[name] = [r.plan ? (r.plan === fresh.plan ? "fresh" : "plan") : r.yes ? "yes" : "write", n]; };
await ask("hard", HARD, { dry: true, plan: Object.assign({}, HARD, { lines: ["свежий"] }) });   // спросить по свежему плану
await ask("xray", XRAY, { plan: XRAY });                                       // Н14: окно — уже подтверждение
await ask("soft", SOFT, { plan: SOFT });                                       // подтверждения не нужно — писать
await ask("early", null, { plan: HARD });                                     // план ещё не пришёл — спросить у сервера
// REV-3319 С1: план не пришёл, прогон — «прямой» (via_xray): строки xray и кнопки «с откатом» человек не видел —
// подтверждение по свежему плану, а не запись с yes
await ask("earlyXray", null, { plan: XRAY });
await ask("gone", HARD, { plan: SOFT });                                       // к нажатию подтверждение уже не нужно
await ask("xrayNow", HARD, { plan: XRAY });                                    // в окне был жёсткий план — то же (С1)
let failed = "";
try { await psFirstAsk(HARD, () => Promise.reject({ status: 400, message: "занят" })); } catch (e) { failed = e.message; }
out.failed = failed;
console.log(JSON.stringify(out));
""")
        self.assertEqual(out["hard"], ["fresh", 1])
        self.assertEqual(out["xray"], ["yes", 0])
        self.assertEqual(out["soft"], ["write", 0])
        self.assertEqual(out["early"], ["fresh", 1])
        self.assertEqual(out["earlyXray"], ["fresh", 1])                      # без правки С1 — ["yes", 1]
        self.assertEqual(out["gone"], ["write", 1])
        self.assertEqual(out["xrayNow"], ["fresh", 1])
        self.assertEqual(out["failed"], "занят")

    def test_apply_asks_before_the_write(self):
        js = read("app.js")
        a = js[js.index("    async function apply(safe, yes) {"):]
        a = a[:a.index("\n    }\n")]
        first, put = a.index("psFirstAsk(st.plan,"), a.index("API.inbounds.setPut(kind, body)")
        self.assertLess(first, put)                                            # подтверждение — до записи
        self.assertIn("Object.assign({}, b.body, { dry: true }, safe ? { safe: true } : {})", a)
        self.assertIn("if (ask.plan) { psConfirm(r, ask.plan, safe, view, (s2) => apply(s2, true)); return; }", a)
        # план сменился к записи — прежний путь по 409 остаётся
        self.assertIn('e.status === 409 && isObj(e.data) && e.data.need === "yes" && isObj(e.data.plan) && !yes', a)


@unittest.skipUnless(HAS_NODE, "no node")
class ApplyFirstPressTest(unittest.TestCase):
    """REV-3319 С1, З1: apply окна «Настройки протокола» на первое «Применить» — с заглушками окна, API и подвала."""

    HARNESS = r"""
const HARD = { need_yes: true, changed: { net: { old: "10.77.4.0/24", new: "10.77.42.0/24" } }, reissue: { hard: [{ id: "d1" }] } };
const XRAY = { need_yes: true, via_xray: true, reissue: { hard: [] }, changed: { port: { old: 1, new: 2 } } };
const st = { plan: null, lock: false }, b = { n: 1, body: { port: 2 } }, kind = "hy2", view = { ver: "v1" }, r = { kind: "hy2", title: "Hysteria2" };
const PUTS = [], CONFIRMS = [], LOADS = [], ERRS = [];
let ANSWER = null;
const psBody = () => b;
const errBox = { hidden: true };
const showErr = (text) => ERRS.push(text);
const foot = () => {};
const d = { close: () => {} };
const afterApply = () => {};
const withBusy = (name, fn) => Promise.resolve().then(fn);
const loadAll = (k) => { LOADS.push(k.join(",")); return Promise.resolve(); };
const PS_RES = ["gw", "pending"];
const psConfirm = (r0, plan, safe, v, again) => { CONFIRMS.push({ plan, safe }); };
const API = { inbounds: { setPut: (k, body) => { PUTS.push(Object.assign({}, body)); return ANSWER(body); } } };
"""

    def run_apply(self, body):
        js = read("app.js")
        a = js[js.index("    async function apply(safe, yes) {"):]
        return run_node(STUBS % read("i18n-ru.js") + jsparts.function(js, "psHit") + "\n" + jsparts.const(js, "psDirect") + "\n" +
                        jsparts.function(js, "psFirstAsk") + self.HARNESS + jsparts.function(a, "apply") + "\n" + body)

    def test_no_plan_yet_and_a_direct_dry(self):
        # «Случайный» и сразу «Применить» (план окна ещё не пришёл): прогон «прямой» — окно подтверждения, ни одной записи с yes
        out = self.run_apply(r"""
ANSWER = (body) => Promise.resolve({ plan: XRAY });
await apply(false);
console.log(JSON.stringify({ puts: PUTS, confirms: CONFIRMS.length, plan: CONFIRMS.length && CONFIRMS[0].plan === XRAY }));
""")
        self.assertEqual(out["confirms"], 1)                                   # без правки С1 — 0 и запись с yes
        self.assertTrue(out["plan"])
        self.assertEqual([p.get("dry") for p in out["puts"]], [True])
        self.assertFalse([p for p in out["puts"] if p.get("yes")])

    def test_a_refused_dry_locks_apply(self):
        # З1: отказ прогона (занятый порт, 400) — как у записи: «Применить» недоступна до правки поля (Е5, Е10 r2);
        # обрыв и ожидание другого протокола — не запирают
        out = self.run_apply(r"""
const out = {};
for (const [name, err] of [["busy", { status: 400, code: "port_busy", message: "Порт занят" }], ["net", { status: 0, code: "net", message: "Нет связи" }],
    ["pending", { status: 409, code: "pending_busy", message: "Ждёт подтверждения" }]]) {
  st.plan = HARD; st.lock = false; PUTS.length = 0; LOADS.length = 0; ERRS.length = 0;
  ANSWER = () => Promise.reject(err);
  await apply(false);
  const lock = st.lock;
  await apply(false);                                                          // второе нажатие
  out[name] = { lock, puts: PUTS.length, loads: LOADS.slice(), errs: ERRS.slice() };
}
console.log(JSON.stringify(out));
""")
        self.assertEqual(out["busy"]["lock"], True)                            # без правки З1 — False
        self.assertEqual(out["busy"]["puts"], 1)                               # запертая «Применить» не шлёт второй прогон
        self.assertEqual(out["busy"]["errs"], ["Порт занят"])
        self.assertEqual((out["net"]["lock"], out["net"]["loads"]), (False, ["gw,pending", "gw,pending"]))
        self.assertEqual((out["pending"]["lock"], out["pending"]["puts"]), (False, 2))
        js = read("app.js")
        self.assertIn("const dis = b.bad || b.empty || !b.n || st.lock;", js)    # запертая — недоступна в подвале


@unittest.skipUnless(HAS_NODE, "no node")
class SubDeletedAfterRereadTest(unittest.TestCase):
    """REV-3319 З2: тост «Подписка удалена» — когда свежий список уже пришёл (тот же класс, что №1)."""

    def test_the_toast_waits(self):
        js = read("app.js")
        out = run_node(STUBS % read("i18n-ru.js") + r"""
let FREE = null;
const TOASTS = [], LOADS = [];
let checks = 0;
const exitsUx = { recheck: () => { checks++; } };
const withBusy = (name, fn) => Promise.resolve().then(fn);
const showError = () => {};
const loadAll = (k) => { LOADS.push(k.join(",")); return new Promise((res) => { FREE = res; }); };
const EXIT_RES = ["exits", "overview", "gw", "people"];
const toast = (a, b, tone) => TOASTS.push([a, b, tone]);
const oneAtATime = (key, fn) => fn();
const subDeleteChoice = () => Promise.resolve("with");
const subGone = () => () => Promise.resolve(false);
const API = { exitSubs: { del: () => Promise.resolve({ text: "Удалена подписка" }) } };
const tick = () => new Promise((r) => setTimeout(r, 0));
""" + jsparts.function(js, "subsRun") + "\n" + jsparts.function(js, "deleteSub") + r"""
await deleteSub({ id: "s-1", name: "example.com" });
await tick(); await tick();
const before = TOASTS.length, early = checks;
FREE(); await tick();
console.log(JSON.stringify({ before, after: TOASTS, loads: LOADS, early, checks }));
""")
        self.assertEqual(out["before"], 0)                                      # без правки З2 — 1 до перечитывания
        self.assertEqual([out["early"], out["checks"]], [0, 1])
        self.assertEqual(len(out["after"]), 1)
        self.assertEqual(out["after"][0][:2], ["Подписка удалена", "Удалена подписка"])
        self.assertEqual(out["loads"], ["exits,overview,gw,people"])


class NarrowLabelsTest(unittest.TestCase):
    """Н-6 (T-3318-recheck, 390): разметка и правила; сам вид — в Chrome (k3_layout_check.mjs, шаг layout k3_test.sh)."""

    def test_the_rules(self):
        pset, ux = read("pset.css"), read("ux.css")
        self.assertIn(".gx-mtu__seg--s4 { container: mtus4 / inline-size; overflow: visible; }", pset)
        q = pset[pset.index("@container mtus4 (max-width: 7ch) {"):]
        q = q[:q.index("\n}\n")]
        self.assertIn(".gx-mtu__lab { position: absolute; right: 0; bottom: calc(100% + 4px);", q)
        self.assertIn(".kb2-pp__b > b > .gx-chip { justify-self: start; }", ux)
        self.assertIn('el("span", { class: "gx-mtu__lab", text: "S4 " + geo0.s4 })', read("app.js"))

    def test_the_layout_check_sees_it(self):
        here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        with open(os.path.join(here, "tools", "k3_layout_check.mjs"), encoding="utf-8") as f:
            lc = f.read()
        self.assertIn('PSVIEWS.push(["awg2-s4", "inbounds", PSOPEN("awg2", false), "ps=s4small"]);', lc)
        self.assertIn("шире сегмента", lc)
        self.assertIn("подписи полосы MTU друг на друге", lc)
        self.assertIn("растянута", lc)
        self.assertIn('if (psOn("s4small")) PS_S4.awg2 = 12;', read("dev-mock.js"))


@unittest.skipUnless(HAS_NODE, "no node")
class AppliedAfterCutMoreTest(unittest.TestCase):
    """«Применилось ли» (Kit.confirmAction o.applied, как у ключа выхода в T-3318-recheck-fix2 №3) — ещё для удаления
    группы, удаления ключа из детали выхода, добавления и удаления подписки (замена пула подпиской)."""

    def groups(self, script):
        js = read("pages/exits-groups.js")
        stub = GROUPS_STUB.replace("reread = () => {}", "reread = () => Promise.resolve()")
        # имя группы — по списку, как настоящее groupLabel: после проверки «применилось ли» группы в нём уже нет
        stub = stub.replace('const groupLabel = (id) => "«" + id + "»";',
                            'const groupLabel = (id) => (groupOf(id) ? "«" + id + "»" : id);')
        self.assertIn('groupOf(id) ? "«"', stub)
        stub = "const TOASTS = [];\n" + stub
        parts = [jsparts.const(js, "withConsent"), jsparts.const(js, "isRuLast"), jsparts.function(js, "mergeNeed"),
                 jsparts.const(js, "movedTo"), jsparts.const(js, "movedText"), jsparts.function(js, "delParams"),
                 jsparts.function(js, "delGroupDialog")]
        return run_node(stub + "\n" + "\n".join(parts) + "\n" + script)

    def test_the_group_deleted_through_a_cut(self):
        out = self.groups(r"""
K.toast = (a, b, tone) => TOASTS.push([a, b, tone]);
const NET = Object.assign(new Error("Нет связи с панелью."), { status: 0, code: "net" });
K.API.groups.del = async (gid, q) => { if (q && q.dry) return { ok: true }; throw NET; };
let LOADED = 0;
K.load = (k) => { LOADED++; if (k === "policy" && GONE) GROUPS.splice(GROUPS.findIndex((g) => g.id === "g2"), 1); return Promise.resolve(); };
let GONE = false;
delGroupDialog("g2");
for (let i = 0; i < 4; i++) await tick();
const no = await CA.applied();                    // группа ещё в свежей политике — не применилось
await CA.run(7).catch(() => null);                // «Удалить» нажато — запись оборвалась
GONE = true;
const yes = await CA.applied();                   // свежая политика без группы — применилось
CA.onDone(null, "applied");
for (let i = 0; i < 3; i++) await tick();
console.log(JSON.stringify({ no, yes, closed: DIALOG.closed, toasts: TOASTS, loaded: LOADED }));
""")
        self.assertEqual((out["no"], out["yes"]), (False, True))       # без правки — o.applied нет: «Нет связи»
        self.assertTrue(out["closed"])
        self.assertEqual(out["toasts"], [['ep.groupDeleted{"g":"«g2»"}', "kit.appliedCut", "success"]])

    def test_subscription_added_or_deleted(self):
        js = read("app.js")
        out = run_node(STUBS % read("i18n-ru.js") + r"""
let SUBS = [{ id: "s-aaaaaa", domain: "sub.example.com" }];
let LOADED = true;
const R = { exits: { get loaded() { return LOADED; }, get data() { return LOADED ? { subs: SUBS } : null; } } };
const load = () => Promise.resolve(R.exits.data);
window.Kit = { appliedAfterCut: (check) => Promise.resolve().then(check).then((x) => x === true, () => false) };
""" + "\n".join([jsparts.const(js, "subIds"), jsparts.const(js, "subHost"), jsparts.const(js, "subAdded"),
                  jsparts.const(js, "subGone")]) + r"""
const out = {};
let before = subIds();
out.none = await subAdded(before, "https://new.example.com/s/abc");             // новой подписки нет
SUBS = SUBS.concat([{ id: "s-bbbbbb", domain: "new.example.com" }]);
out.added = await subAdded(before, "https://New.Example.com/s/abc");            // новая, с тем же доменом
out.other = await subAdded(before, "https://third.example.com/s/abc");          // новая, но чужая (другой домен)
SUBS = SUBS.concat([{ id: "s-cccccc", domain: "" }]);
out.ip = await subAdded(before, "https://192.0.2.10:8443/s/abc");               // по IP: домена у строки нет
out.ip6 = await subAdded(before, "https://[2001:db8::1]/s/abc");
out.bad = await subAdded(before, "not a url");
LOADED = false;
out.unknown = await subAdded(subIds(), "https://new.example.com/s/abc");         // список не загружен — не знаем
LOADED = true;
out.goneNo = await subGone("s-aaaaaa")();
SUBS = SUBS.filter((x) => x.id !== "s-aaaaaa");
out.goneYes = await subGone("s-aaaaaa")();
console.log(JSON.stringify(out));
""")
        self.assertEqual(out["none"], False)
        self.assertEqual(out["added"], True)
        self.assertEqual(out["other"], False)
        self.assertEqual((out["ip"], out["ip6"], out["bad"]), (True, True, False))
        self.assertEqual(out["unknown"], False)
        self.assertEqual((out["goneNo"], out["goneYes"]), (False, True))

    def test_subs_run_after_a_cut(self):
        js = read("app.js")
        out = run_node(STUBS % read("i18n-ru.js") + r"""
const ERRORS = [], LOADS = [];
const withBusy = (name, fn) => Promise.resolve().then(fn);
const showError = (e) => ERRORS.push(e.code);
const loadAll = (k) => { LOADS.push(k); return Promise.resolve(); };
const EXIT_RES = ["exits"];
const NET = { status: 0, code: "net", message: "Нет связи с панелью." };
""" + jsparts.function(js, "subsRun") + r"""
const out = {};
out.yes = await subsRun("…", () => Promise.reject(NET), () => Promise.resolve(true));
out.yesErr = ERRORS.length;
out.no = await subsRun("…", () => Promise.reject(NET), () => Promise.resolve(false));
out.noErr = ERRORS.slice();
ERRORS.length = 0;
out.plain = await subsRun("…", () => Promise.reject(NET));                      // без applied — как прежде
out.plainErr = ERRORS.slice();
ERRORS.length = 0;
out.other = await subsRun("…", () => Promise.reject({ status: 500, code: "x" }), () => Promise.resolve(true));
out.otherErr = ERRORS.slice();
out.ok = await subsRun("…", () => Promise.resolve({ text: "готово" }), () => Promise.resolve(true));
console.log(JSON.stringify(out));
""")
        self.assertEqual((out["yes"], out["yesErr"]), ({"applied": True}, 0))
        self.assertEqual((out["no"], out["noErr"]), (None, ["net"]))
        self.assertEqual((out["plain"], out["plainErr"]), (None, ["net"]))
        self.assertEqual((out["other"], out["otherErr"]), (None, ["x"]))     # отказ сервера — не обрыв: без проверки
        self.assertEqual(out["ok"], {"text": "готово"})

    def test_the_places(self):
        app, eg = read("app.js"), read("pages/exits-groups.js")
        self.assertIn("applied: () => K.load(\"policy\").then(() => !groupOf(gid)),", eg)
        self.assertIn("applied: () => K.load(\"exits\").then(() => !rowOf(id)),", eg)           # «Удалить ключ» детали
        self.assertIn('applied: (kind, text) => (kind === "key" ? keysAdded(text) : kind === "sub" ? subAdded(subsBefore, text) : Promise.resolve(false)),', app)
        self.assertIn("addSub: (b) => { subsBefore = subIds(); return API.exitSubs.add(b); }", app)
        self.assertIn('if (!r && failed && failed.code === "net" && await subAdded(before, url)) {', app)   # окно «Подписка»
        self.assertIn('subsRun(t("xs.deleting"), () => API.exitSubs.del(x.id, how === "keep"), subGone(x.id))', app)


if __name__ == "__main__":
    unittest.main()
