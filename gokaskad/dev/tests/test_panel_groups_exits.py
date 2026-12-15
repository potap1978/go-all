"""3.3.7.16 — «Группы» и «Все выходы» по доске kaskad-groups-exits r1 и решениям владельца 03.11 (BRIEF-code-groups-
exits-panel-2026-11-03; договор API — stand/logs/R-groups-exits-api.md). В node — настоящие функции pages/exits-groups.js
и app.js (tests/jsparts.py), элементы — заглушки tests/test_ru_groups_card.py:

- ряды всегда Р1 → Р2 → Р3: список держит фокус, а ряды сервера сменились — строки и метки того показа и «Порядок
  обновился · показать» (до правки строки шли в прежнем порядке, а метки — по свежим рядам: Р2 над Р1);
- до «Сохранить» — сразу вид нового способа (ряды по данным строк);
- отклик — мс и «обычно N мс», когда хуже своей нормы больше чем на 20 %; скорость — «↓ · ↑ Мбит/с», без замера —
  «ждёт теста скорости · ≈ доля»;
- «Измерить скорость всех»: цена, прогресс, строки очереди, итог, отказ бюджета и «Измерить всё равно», занято;
- «Сняты сторожем» — причина словами, время и «Вернуть»; «Ждут первой проверки»;
- «Все выходы»: столбцы по ширине таблицы (exFit), фильтры состояния и IPv4 / IPv6."""

import shutil
import unittest

from tests import jsparts
from tests import test_panel_order as po
from tests.test_ru_groups_card import read, run

HAS_NODE = shutil.which("node") is not None

# уровень «По скорости»: k1 200 / k3 190 — Р1, k4 100 — Р2, k2 без замера (wait) — ряды сервера (CAPR) до 3.3.7.16-fix
# держали его последним рядом: так отрисовку и проверяем (любой ряд); k5 снят
CAP = r"""
const NOW = Math.floor(Date.now() / 1000);
Object.assign(ROWS.k1, { speed: { mbps: 200, up: 60, ts: NOW - 7200 } });
Object.assign(ROWS.k3, { speed: { mbps: 190, up: null, ts: NOW - 7200 } });
Object.assign(ROWS.k4, { speed: { mbps: 100, up: 30, ts: NOW - 7200 } });
const capGroup = () => { const g = home(); g.tiers[0].method = "capacity"; g.checks.speed.enabled = true; return g; };
const CAPR = { t1: { by: "capacity", queue: false, order: "auto", klass: "ok", nodata: false,
  rows: [[{ id: "k1", v: 200, share: 0.33 }, { id: "k3", v: 190, share: 0.31 }], [{ id: "k4", v: 100, share: 0.16 }], [{ id: "k2", v: null, share: 0.2, wait: true }]],
  out: [{ id: "k5", why: "off" }] } };
const txtOf = (n) => (n.a && n.a.text) || "";
const numOf = (box, id) => find(rowEl(box, id), (x) => cls(x, "kk-eg-rtt")).map(txtOf)[0];
const stOf = (box, id) => find(rowEl(box, id), (x) => cls(x, "ge-st")).map((x) => x.a.title)[0];
const hxOf = (box) => find(box, (x) => cls(x, "ge-hx")).map((h) => find(h, (y) => true).map((y) => y.btn || txtOf(y)).filter(Boolean));
"""


@unittest.skipUnless(HAS_NODE, "нет node")
class OrderShownTest(unittest.TestCase):
    scope = po.TiersOrderTest.scope

    def test_rows_go_r1_r2_with_the_held_ranks_and_show_new_order(self):
        out = run(self.scope(), CAP + r"""
const mono = (tags) => { const n = tags.map((x) => x === "ep.ord.st.active" ? 1 : x === "ep.ord.st.standby" ? 2 : (/"n":(\d+)/.exec(x) || [0, 99])[1] * 1 + 1); return n.every((v, i) => !i || v >= n[i - 1]); };
form(home()); LIVE = { main: { active_tier: "t1", ranks: RANKS } };
tiersBlock("main");                                                         // показано: k1 k3 k4 | k2 | k5
LIFTED = "k1";                                                              // список держит поднятую строку (как фокус)
const R2 = { t1: Object.assign({}, RANKS.t1, { rows: [[{ id: "k2", v: 9, share: 0.5 }, { id: "k1", v: 11, share: 0.5 }], [{ id: "k3", v: 60, share: 0 }, { id: "k4", v: 61, share: 0 }]] }) };
LIVE = { main: { active_tier: "t1", ranks: R2 } };
let box = tiersBlock("main");
const held = { rows: rowsOf(box).slice(0, 5), tags: tags(box).slice(0, 4), upd: find(box, (x) => cls(x, "ge-upd")).length, ms: numOf(box, "k2") };
const show = find(box, (x) => x.btn === "ep.ord.show")[0];
show.fn();                                                                  // «показать» — свежие ряды, хоть фокус и держит
box = tiersBlock("main");
const shown = { rows: rowsOf(box).slice(0, 5), tags: tags(box).slice(0, 4), upd: find(box, (x) => cls(x, "ge-upd")).length };
LIFTED = null; box = tiersBlock("main");
const free = { rows: rowsOf(box).slice(0, 5), upd: find(box, (x) => cls(x, "ge-upd")).length };
console.log(JSON.stringify({ held, shown, free, mono: [mono(held.tags), mono(shown.tags)] }));
""")
        self.assertEqual(out["held"]["rows"], ["k1", "k3", "k4", "k2", "k5"])      # строки того показа…
        self.assertEqual(out["held"]["tags"], ["ep.ord.st.active"] * 3 + ["ep.ord.st.standby"])   # …и метки того же показа
        self.assertEqual(out["held"]["upd"], 1)                                     # «Порядок обновился · показать»
        self.assertEqual(out["held"]["ms"], 'ep.ms{"n":"95"}')                       # число — тех же рядов, что строки
        self.assertEqual(out["shown"]["rows"], ["k2", "k1", "k3", "k4", "k5"])
        self.assertEqual(out["shown"]["tags"], ["ep.ord.st.active"] * 2 + ["ep.ord.st.standby"] * 2)
        self.assertEqual(out["shown"]["upd"], 0)
        self.assertEqual(out["free"], {"rows": ["k2", "k1", "k3", "k4", "k5"], "upd": 0})
        self.assertEqual(out["mono"], [True, True])                                 # Р1 → Р2, никогда наоборот

    def test_new_method_is_seen_before_save(self):
        out = run(self.scope(), CAP + r"""
form(home()); LIVE = { main: { active_tier: "t1", ranks: RANKS } };
SELECTS.length = 0; tiersBlock("main"); SELECTS[0].on("capacity");           // «Лучший отклик» → «По скорости», не сохранено
const rk = rankOf("main", forms.main.draft.tiers[0]);
const box = tiersBlock("main");
console.log(JSON.stringify({ st: rk.st, pv: !!rk.pv, by: rk.r.by, rows: rk.r.rows.map((r) => r.map((x) => x.id + (x.wait ? "~" : ""))),
  k2: numOf(box, "k2"), notes: notes(box), hx: hxOf(box) }));
""")
        self.assertEqual((out["st"], out["pv"], out["by"]), ("ok", True, "capacity"))
        # 190 ≥ 200 − 20 %; без замера — на месте среднего (163 ≥ 160): в Р1, а не последним рядом (бриф fix п. 5,
        # как assign._ranked сервера)
        self.assertEqual(out["rows"], [["k1", "k2~", "k3"], ["k4"]])
        self.assertTrue(out["k2"].startswith("ep.ord.spdWait · ≈ "), out["k2"])
        self.assertEqual(out["notes"][0], "ep.ord.note.changed")                    # «пересчитаются после сохранения»
        self.assertEqual(out["hx"], [])                                             # до «Сохранить» — не «Измерить всех»

    def test_speed_column_head_without_measurements(self):
        out = run(self.scope(), r"""
const head = (r) => find(colHead(false, [{ rk: { st: "ok", r }, mode: "ranked", n: true }]), (x) => cls(x, "ge-ch1"))[0].kids[0].a.text;
console.log(JSON.stringify([head({ by: "capacity", nodata: true, rows: [] }), head({ by: "rtt", nodata: true, rows: [] }), head({ by: "capacity", rows: [] })]));
""")
        self.assertEqual(out, ["ep.ord.col.cap", "ep.ord.col.share", "ep.ord.col.cap"])   # g-cap-draft: «Скорость · доля»

    def test_usual_ms_only_when_worse_than_its_norm(self):
        out = run(self.scope(), r"""
console.log(JSON.stringify([usualOf({ rttMs: 184, rttNorm: 150 }, { v: 184 }, "rtt"), usualOf({ rttMs: 184, rttNorm: 150 }, { v: 41 }, "rtt"),
  usualOf({ rttMs: 170, rttNorm: 150 }, { v: 170 }, "rtt"), usualOf({ rttMs: 184 }, { v: 184 }, "rtt"), usualOf({ rttMs: 61 }, { v: 1.7 }, "x_norm"),
  usualOf(null, { v: 50 }, "rtt")]));
""")
        # 184 при норме 150 — хуже на 23 %; ряды уже 41 (строка ещё 184) — по числу рядов; 170 — на 13 %; нормы нет; к
        # норме: 61 / 1,7 ≈ 36; строки нет — нормы нет
        self.assertEqual(out, ['ep.ord.usual{"n":"150"}', "", "", "", 'ep.ord.usual{"n":"36"}', ""])


@unittest.skipUnless(HAS_NODE, "нет node")
class SpeedQueueTest(unittest.TestCase):
    scope = po.TiersOrderTest.scope

    def test_head_progress_rows_and_result(self):
        out = run(self.scope(), CAP + r"""
form(capGroup()); LIVE = { main: { active_tier: "t1", ranks: CAPR } };
let box = tiersBlock("main");
const idle = { hx: hxOf(box), k1: numOf(box, "k1"), k3: numOf(box, "k3"), k2: numOf(box, "k2"), why: whys(box)[0] };
const og = capGroup(); og.checks.speed.url = "https://my.example.com/f"; form(og);
const own = hxOf(tiersBlock("main"));
form(capGroup());
const up = [upOn({}), upOn({ url: "default" }), upOn({ url: "https://x.example.com/f" }), upOn(null)];
SQ.q = { id: "q1", state: "running", group: "main", tier: "t1", hb: NOW, counts: { total: 4, done: 1, failed: 0 },
  items: [{ id: "k1", state: "done", down: 210, up: 70 }, { id: "k3", state: "run", phase: "down", mbps: 55 }, { id: "k4", state: "queued" }, { id: "k2", state: "queued" }] };
box = tiersBlock("main");
const live = { hx: hxOf(box), k1: numOf(box, "k1"), k3: numOf(box, "k3"), k4: stOf(box, "k4"), k2: stOf(box, "k2"), why: whys(box)[0],
  sq: find(box, (x) => x.a && x.a["data-sq-live"]).map((x) => x.a["data-sq-live"]), max: find(box, (x) => x.a && x.a["data-sq-max"]).map((x) => x.a["data-sq-max"]) };
SQ.q = Object.assign({}, SQ.q, { state: "done", ended: NOW - 60, counts: { total: 4, done: 3, failed: 1 },
  items: [{ id: "k1", state: "done", down: 210, up: 70 }, { id: "k3", state: "done", down: 180, up: 50 }, { id: "k4", state: "done", down: 90, up: 30 }, { id: "k2", state: "failed", why: "timeout", why_text: "выход не ответил за 20 с" }] });
box = tiersBlock("main");
const done = { hx: hxOf(box), k2: numOf(box, "k2"), warn: find(rowEl(box, "k2"), (x) => cls(x, "ge-warn")).length };
console.log(JSON.stringify({ idle, live, done, own, up }));
""")
        # без очереди: кто-то ждёт теста — «Измерить скорость всех» и цена (4 выхода: снятый k5 сервер не мерит)
        self.assertEqual(out["idle"]["hx"], [["ep.ord.runAll", 'ep.ord.runCost{"v":"B83886080","n":"ep.exitsN#4"}']])
        # своя ссылка группы: ↑ не мерится — цена только приёма (как need_b плана сервера)
        self.assertEqual(out["own"], [["ep.ord.runAll", 'ep.ord.runCost{"v":"B41943040","n":"ep.exitsN#4"}']])
        self.assertEqual(out["up"], [True, True, False, True])
        self.assertEqual(out["idle"]["k1"], 'ep.ord.spd{"d":"200","u":"60"} · 33%')
        self.assertEqual(out["idle"]["k3"], 'ep.ord.spdD{"d":"190"} · 31%')          # отдача не мерилась
        self.assertEqual(out["idle"]["k2"], "ep.ord.spdWait · ≈ 20%")
        self.assertTrue(out["idle"]["why"].startswith('ep.ord.rw.cap{"t":"dur'), out["idle"]["why"])
        self.assertEqual(out["live"]["hx"][0][:2], ['ep.ord.runN{"a":"1","b":"4"}', "ep.ord.runStop"])
        self.assertIn("ep.ord.runSrv", out["live"]["hx"][0])
        self.assertEqual(out["live"]["k1"], 'ep.ord.spd{"d":"210","u":"70"}')       # итог замера — сразу
        self.assertEqual(out["live"]["k3"], 'ep.ord.runNow{"d":"55"}')
        self.assertEqual((out["live"]["k4"], out["live"]["k2"]), ('ep.ord.runQ{"n":"1"}', 'ep.ord.runQ{"n":"2"}'))
        self.assertEqual(out["live"]["why"], "ep.ord.rw.capRun")
        self.assertEqual((out["live"]["sq"], out["live"]["max"]), (["k3"], ["200"]))
        self.assertTrue(out["done"]["hx"][0][0].startswith('ep.ord.runDone{"a":"3","b":"4","f":"1","t":"ts'), out["done"]["hx"])
        self.assertEqual(out["done"]["k2"], 'ep.ord.runFail{"why":"выход не ответил за 20 с"} · ≈ 20%')
        self.assertEqual(out["done"]["warn"], 1)

    def test_a_short_upload_is_approximate(self):
        """REV-groups-exits-all З2: отдача короче разгона (¼ объёма планового теста, speed.up_short) — «≈ ↑»; полный
        замер — без «≈»; так же итог очереди (up_short элемента)."""
        out = run(self.scope(), CAP + r"""
ROWS.k1.speed.upShort = true;
form(capGroup()); LIVE = { main: { active_tier: "t1", ranks: CAPR } };
let box = tiersBlock("main");
const idle = { k1: numOf(box, "k1"), k4: numOf(box, "k4") };
SQ.q = { id: "q1", state: "running", group: "main", tier: "t1", hb: NOW, counts: { total: 2, done: 2, failed: 0 },
  items: [{ id: "k1", state: "done", down: 210, up: 70 }, { id: "k4", state: "done", down: 90, up: 30, up_short: true }] };
box = tiersBlock("main");
console.log(JSON.stringify({ idle, live: { k1: numOf(box, "k1"), k4: numOf(box, "k4") } }));
""")
        self.assertEqual(out["idle"], {"k1": 'ep.ord.spdA{"d":"200","u":"60"} · 33%', "k4": 'ep.ord.spd{"d":"100","u":"30"} · 16%'})
        self.assertEqual(out["live"], {"k1": 'ep.ord.spd{"d":"210","u":"70"}', "k4": 'ep.ord.spdA{"d":"90","u":"30"}'})

    def test_the_row_takes_the_mark_of_the_server(self):
        from tests.test_panel_live_s1 import run_node
        out = run_node({"exits": [{"id": "e-a", "speed": {"mbps": 90, "up": 20, "up_short": True, "ts": 1}},
                                  {"id": "e-b", "speed": {"mbps": 70, "up": 33, "ts": 1}},
                                  {"id": "e-c", "speed": {"mbps": 60, "up": 30, "up_short": "yes", "ts": 1}}]},
                       "console.log(JSON.stringify(normExits(DATA).rows.map((r) => r.speed.upShort)));")
        self.assertEqual(out, [True, False, False])                                  # только true сервера

    def test_budget_refusal_asks_and_force_goes(self):
        out = run(self.scope(), CAP + r"""
const CALLS = [];
K.SPEED = (gid, b) => { CALLS.push([gid, b]); if (!b.force) return Promise.reject({ code: "over_budget", data: { need_b: 600, left_b: 100, day_b: 1000, n: 3 } });
  return Promise.resolve({ queue: { id: "q2", state: "queued", group: gid, tier: b.tier, items: [] } }); };
form(capGroup()); LIVE = { main: { active_tier: "t1", ranks: CAPR } };
find(tiersBlock("main"), (x) => x.btn === "ep.ord.runAll")[0].fn();
await new Promise((r) => setTimeout(r, 0));
let box = tiersBlock("main");
const ask = find(box, (x) => x.a && x.a["aria-label"] === "ep.ord.budgetQ")[0];
const texts = find(ask, (x) => !!(x.a && x.a.text)).map((x) => x.a.text);
find(ask, (x) => x.btn === "ep.ord.budgetGo")[0].fn();
await new Promise((r) => setTimeout(r, 0));
K.SPEED = () => Promise.reject({ code: "busy", data: { queue: { id: "q3", state: "running", group: "main", tier: "t1", items: [] } } });
SQ.busy = null; sqStart("main", "t1", false);
await new Promise((r) => setTimeout(r, 0));
console.log(JSON.stringify({ calls: CALLS, texts, ask: SQ.ask, q: SQ.q && SQ.q.id, toast: LOG.filter((x) => x[0] === "toast").map((x) => x[1]) }));
""")
        self.assertEqual(out["calls"], [["main", {"tier": "t1", "force": False}], ["main", {"tier": "t1", "force": True}]])
        self.assertIn('ep.ord.budget{"left":"B100","all":"B1000","need":"B600"}', out["texts"])
        self.assertIn("ep.ord.bd.order#3", out["texts"])
        self.assertIn('ep.ord.bd.over{"v":"B500"}', out["texts"])
        self.assertIsNone(out["ask"])
        self.assertEqual(out["q"], "q3")                                            # занято — показывает идущую очередь
        self.assertEqual(out["toast"], ["ep.ord.runBusy"])


@unittest.skipUnless(HAS_NODE, "нет node")
class TakenOutTest(unittest.TestCase):
    scope = po.TiersOrderTest.scope

    def test_reasons_in_words_and_back(self):
        out = run(self.scope(), r"""
const g = home(); g.rules = [{ id: "r1", when: { match: "all", conds: [{ metric: "loss", op: ">", value: 10 }], hold: { minutes: 5 } } }]; form(g);
const R = (o) => Object.assign({ id: "x", enabled: true, reasons: [] }, o);
const rule = outReason("taken", "x", R({ pstate: "degraded", rulesOn: [{ id: "r1", since: 100 }], reasons: [{ code: "rule" }] }), "main");
const dead = outReason("taken", "x", R({ pstate: "off", state: "dead", silentSince: 200, fails: 3, reasons: [{ code: "dead" }] }), "main");
const first = outReason("first", "x", R({ pstate: "unknown" }), "main");
const own = outReason("own", "x", R({ pstate: "standby", manual: "standby", stateSince: 300 }), "main");
const kinds = [outKind({ id: "k1", why: "unknown" }), outKind({ id: "k1", why: "nometric" }), outKind({ id: "k1", why: "off" }), outKind({ id: "zz", why: "off" })];
ROWS.k1.manual = "standby"; kinds.push(outKind({ id: "k1", why: "standby" })); delete ROWS.k1.manual;
const order = outSorted({ out: [{ id: "k1", why: "unknown" }, { id: "k2", why: "off" }] }).map((x) => x.id);
console.log(JSON.stringify({ rule, dead, first, own, kinds, order }));
""")
        self.assertEqual(out["rule"], {"text": 'ep.ord.tk.rule{"what":"loss>10","hold":"hold5"} · ep.ord.tk.since{"t":"ts100"}',
                                       "icon": "triangle-exclamation", "tone": "warn", "back": True})
        self.assertEqual(out["dead"], {"text": 'ep.ord.tk.silent{"t":"ts200"} · ep.ord.tk.fails#3', "icon": "circle-exclamation", "tone": "bad", "back": True})
        self.assertEqual(out["first"], {"text": "ep.ord.first", "icon": "clock"})
        self.assertEqual((out["own"]["tone"], out["own"]["back"]), ("", True))      # снят вручную — «Вернуть» тоже
        self.assertEqual(out["kinds"], ["first", "first", "taken", "own", "own"])
        self.assertEqual(out["order"], ["k2", "k1"])                                # снятые сторожем — первыми

    def test_back_asks_on_the_spot_with_what_changes(self):
        out = run(self.scope(), r"""
form(home()); LIVE = { main: { active_tier: "t1", ranks: RANKS } };
ROWS.k5.diesAfter = 2;
const box = tiersBlock("main");
const o = CONFIRMS[CONFIRMS.length - 1];
const host = find(box, (x) => x.a && x.a["data-hold-row"] === "egca:k5").length;
console.log(JSON.stringify({ label: o.label, q: o.question, impact: o.impact, host, dis: o.dis() }));
""")
        self.assertEqual((out["label"], out["q"]), ("ep.restore", 'ep.restoreQ{"name":"Ключ 5"}'))
        self.assertEqual(out["impact"], {"impact": ['ep.ord.bk.join{"name":"Ключ 5","tier":"ep.tierN{\\"n\\":1}"}', "ep.ord.bk.guard#2"]})
        self.assertEqual(out["host"], 1)                                            # подтверждение — строкой под выходом
        self.assertEqual(out["dis"], "")

    def test_back_says_what_changes_by_the_reason_and_the_toast_is_honest(self):
        """REV-groups-exits-all З1, С1: «Что изменится» — по причине снятия (квота — снята до конца периода, правило —
        его условие и выдержка, упал — N проверок); тост снятого сторожем — «проверяется», не «снова в работе»."""
        out = run(self.scope(), r"""
const g = home(); g.rules = [{ id: "r1", then: "remove", when: { match: "all", conds: [{ metric: "loss", op: ">", value: 10 }], hold: { minutes: 5 } } }];
form(g); LIVE = { main: { active_tier: "t1", ranks: RANKS } };
ROWS.k5.diesAfter = 4;
// бэклог 3.3.7.18: тост — после перечитывания (fresh.then), поэтому ждём ход очереди
const look = async (o) => { CONFIRMS.length = 0; LOG.length = 0; Object.assign(ROWS.k5, { reasons: [], rulesOn: [], quota: null, manual: null }, o);
  tiersBlock("main"); const c = CONFIRMS.find((x) => x.question === 'ep.restoreQ{"name":"Ключ 5"}'); c.onDone({}, "ok");
  await new Promise((r) => setTimeout(r, 0));
  return { lines: c.impact.impact, toast: LOG.filter((x) => x[0] === "toast").map((x) => [x[1], x[3]]) }; };
const res = {
  quota: await look({ reasons: [{ code: "quota" }], quota: { action: "remove", reset: "2026-12-01" } }),
  quota0: await look({ reasons: [{ code: "quota" }], quota: { action: "standby", reset: null } }),
  rule: await look({ reasons: [{ code: "rule", args: { rule: "r1" } }], rulesOn: [{ id: "r1", since: 100 }] }),
  dead: await look({ reasons: [{ code: "dead" }] }),
  own: await look({ manual: "standby", reasons: [{ code: "manual_standby" }] }) };
console.log(JSON.stringify(res));
""")
        check = 'ep.ord.bk.check{"name":"Ключ 5","tier":"ep.tierN{\\"n\\":1}"}'
        join = 'ep.ord.bk.join{"name":"Ключ 5","tier":"ep.tierN{\\"n\\":1}"}'
        self.assertEqual(out["quota"]["lines"], [check, 'ep.ord.bk.quota{"d":"2026-12-01"}'])     # без «N проверок»
        self.assertEqual(out["quota0"]["lines"], [join, "ep.ord.bk.quota0"])        # «в запас» по квоте — сразу в работу
        self.assertEqual(out["rule"]["lines"], [check, 'ep.ord.bk.rule{"what":"loss>10","hold":"hold5","then":"ep.then.remove"}'])
        self.assertEqual(out["dead"]["lines"], [check, "ep.ord.bk.guard#4"])
        self.assertEqual(out["own"]["lines"], [join, "ep.ord.bk.guard#4"])
        for k in ("quota", "rule", "dead"):
            self.assertEqual(out[k]["toast"], [['ep.restoredCheck{"name":"Ключ 5"}', "info"]], k)
        for k in ("quota0", "own"):
            self.assertEqual(out[k]["toast"], [['ep.restored{"name":"Ключ 5"}', "success"]], k)


# «Все выходы»: exFit — столбцы по ширине таблицы; фильтры — состояние и IPv4 / IPv6 (решения координатора 1–4)
APP = r"""
const P = { exits: { f: "all", ip: [] } };
const EX_F = ["all", "ok", "bad"];
const exRowSt = (r) => ({ k: r.st });
// REV-26 B: ccFit1 builds the grid of the collapsed columns (t.cc px freed for the name) — the name is measured after it
const XT = () => ({ ccOn: () => false, ccFit1: (t) => { t.fitted = (t.fitted || 0) + 1; return true; } });
const exQ = () => "", exTagNow = () => "", exRowHit = () => true, exTagOn = () => true;   // NODE-W5: поиск и теги нод — tests/test_node_w5_tree.py
// HUNT-design D-2: ширины «Состояния», «Типа», «Группы», «Отклика» — замер (exColW); здесь — числа стилей до замера
// (CW — свои), имя — exNameW (NEED), ширина столбца «Выход» на сетке data-exl — NAMECOL
let CW = null, NEED = 0, NAMECOL = null;
const document = { documentElement: {} }, getComputedStyle = () => ({ fontSize: "16px" });
const exColW = (t) => CW || { st: 108, ty: 96, gr: t.closest(".kk-dn--lg") ? 84 : 68, rt: 48 };
const exNameW = (t, cap) => (NEED > cap ? 0 : NEED);         // a name over the cap does not count (the real one: test below)
const tb = (w, dn, addr, cc) => { const at = {}, cl = new Set(), ccx = ["type", "grp", "rtt", "act"].map((k) => ({ k, hidden: false, getAttribute: () => k }));
  const hd = { getBoundingClientRect: () => ({ width: NAMECOL ? NAMECOL[at["data-exl"]] + (cc && o.fitted ? cc : 0) : 1000 }) };
  const o = { clientWidth: w, at, cl, ccx, __xtCc: cc ? {} : undefined, style: { getPropertyValue: (p) => (p === "--exa-a" ? String(addr || 153) : ""), setProperty() {} }, closest: (s) => (s === ".kk-dn--" + dn ? {} : null),
    setAttribute(k, v) { at[k] = v; }, classList: { toggle(c, on) { if (on) cl.add(c); else cl.delete(c); } },
    querySelector: (s) => (NAMECOL && s === ":scope > .gx-xt__hw .gx-xt__h > .gx-xt__hf" ? hd : null), querySelectorAll: (s) => (s === "[data-ccx]" ? ccx : []) };
  return o; };
const fit = (w, dn, addr, tree, cc) => { const t = tb(w, dn, addr, cc); const q0 = t.querySelector; if (tree) t.querySelector = (s) => (s === ".gx-xt__g.gx-xt--tree" ? {} : q0(s));
  exFit(t); return [t.at["data-exl"], t.at["data-exh"], t.cl.has("kk-ex-one"), t.ccx.filter((x) => !x.hidden).map((x) => x.k).join(",")]; };
"""


@unittest.skipUnless(HAS_NODE, "нет node")
class AllExitsTest(unittest.TestCase):
    def scope(self):
        js = read("app.js")
        return [APP] + [jsparts.const(js, n) for n in ("EXF", "EX_IND", "EXC", "EXC_LG_GR", "exIpOk")] + [jsparts.function(js, n) for n in ("exFiltered", "exFit")] + [
            jsparts.function(js, "exNameW").replace("function exNameW(", "function exNameWReal(", 1)]

    def test_columns_hide_one_by_one_and_address_goes_under_the_name(self):
        out = run(self.scope(), r"""
console.log(JSON.stringify({ md: [1400, 1000, 900, 800, 700, 600, 524].map((w) => fit(w, "md")), lg: [1000, 800, 690].map((w) => fit(w, "lg")),
  row: [1180, 1190, 600].map((w) => fit(w, "row", 156)) }));
""")
        md = out["md"]
        # основа 436 + адрес 153 = 589: 1400 — все; 900 — без «Активности»; 800 — и без «Группы»; 700 — без «Типа»;
        # 600 — без TCP / HTTP; 524 — адрес и метка второй строкой под именем (s)
        self.assertEqual([x[0] for x in md], ["0", "0", "1", "2", "3", "4", "s"])
        self.assertEqual(md[2][1], "act")
        self.assertEqual(md[3][1], "grp act")
        self.assertEqual(md[4][1], "type grp act")
        self.assertEqual(md[5][1], "rtt type grp act")
        self.assertEqual(md[6][1], "rtt type grp act addr")
        self.assertEqual(md[2][3], "act")                                           # строка раскрытия спрятанного — видна
        self.assertEqual([x[0] for x in out["lg"]], ["0", "2", "s"])                # «Крупно»: отклик и активность — всегда в раскрытии
        self.assertEqual(out["lg"][0][1], "rtt act")
        # «Строка» — одной колонкой, пока в половину не помещается основа с адресом (436 + 156 = 592; две — от 1185)
        self.assertEqual([x[2] for x in out["row"]], [True, False, True])

    def test_columns_by_their_values_and_the_name_first(self):
        """HUNT-design D-2: the optional columns are as wide as their longest value (exColW), the thresholds follow; then
        the name first — while the column «Выход» is narrower than the longest visible name, one more column hides."""
        out = run(self.scope(), r"""
const res = {};
CW = { st: 91, ty: 113, gr: 64, rt: 58 };
res.measured = fit(914, "md", 178, true);                    // 436 − 108 + 91 + 52 + 178 = 649: +type 121, +grp 72, +rtt 66
res.wide = fit(1400, "md", 178, true);
NAMECOL = { "0": 150, "1": 198, "2": 268, "3": 344, "4": 470 }; NEED = 284;
res.name = fit(1150, "md", 178, true);                       // by the values — all; the name needs 284 → act, grp, type go
NEED = 9999; res.cap = fit(1150, "md", 178, true);            // REV-26 C: a name over 20rem (320) — the columns stay
// REV-26 C: the name does not fit even with no optional column (299 < 300) — they all stay
NAMECOL = { "0": 150, "1": 198, "2": 268, "3": 290, "4": 299 }; NEED = 300; res.none = fit(1150, "md", 178, true);
// REV-26 B: «Тип» collapsed by the person frees 89 px — measured on that grid (ccFit1), not on the grid of the styles
NAMECOL = { "0": 150, "1": 198, "2": 268, "3": 344, "4": 470 }; NEED = 284; res.cc = fit(1150, "md", 178, true, 89);
const cut = (o) => ({ getBoundingClientRect: () => ({ left: 0 }), querySelector: () => ({ getClientRects: () => [1], getBoundingClientRect: () => ({ left: o[0] }), scrollWidth: o[1] }) });
const T = { querySelectorAll: () => [[52, 147], [52, 343], [20, 100]].map(cut) };
res.nw = [exNameWReal(T, 320), exNameWReal(T, 9999), exNameWReal(T, 100)];
console.log(JSON.stringify(res));
""")
        self.assertEqual(out["measured"][:2], ["1", "act"])          # with the fixed 96 / 68 / 48 — the same; act 80 does not fit
        self.assertEqual(out["wide"][0], "0")
        self.assertEqual(out["name"][:2], ["3", "type grp act"])
        self.assertEqual(out["cap"][:2], ["0", ""])
        self.assertEqual(out["none"][:2], ["0", ""])
        self.assertEqual(out["cc"][:2], ["1", "act"])               # 198 + 89 ≥ 284: only «Активность» goes
        # the longest name within the cap: 52 + 147 + 2; over the cap (397 > 320) — not counted; none within — 0
        self.assertEqual(out["nw"], [201, 397, 0])

    def test_tree_takes_its_indent_from_the_columns(self):
        # NODE-W5: есть группа ноды (дерево) — имя выхода сдвинуто на --xt-ind (52 · 70 · 48), столбцы прячутся раньше
        # на столько же: дерево на ширине w = без дерева на w − отступ
        out = run(self.scope(), r"""
const ws = [1400, 1000, 900, 800, 700, 640, 600, 560, 524];
const pick = (x) => [x[0], x[1]];
console.log(JSON.stringify({ md: ws.map((w) => [pick(fit(w, "md", 0, true)), pick(fit(w - 52, "md"))]),
  lg: ws.map((w) => [pick(fit(w, "lg", 0, true)), pick(fit(w - 70, "lg"))]), row: ws.map((w) => [pick(fit(w, "row", 156, true)), pick(fit(w - 48, "row", 156))]),
  plain: fit(640, "md"), tree: fit(640, "md", 0, true) }));
""")
        for dn in ("md", "lg", "row"):
            for got, want in out[dn]:
                self.assertEqual(got, want, dn)
        self.assertNotEqual(out["plain"][0], out["tree"][0])                        # на 640 дерево прячет на столбец больше

    def test_filters_state_and_family(self):
        out = run(self.scope(), r"""
const rows = [{ id: 1, st: "ok", ip: "v4" }, { id: 2, st: "bad", ip: "v6" }, { id: 3, st: "ok", ip: "name" }, { id: 4, st: "ok", ip: null }];
const ids = () => exFiltered(rows).map((r) => r.id);
const res = { all: ids() };
P.exits.ip = ["v4"]; res.v4 = ids();
P.exits.ip = ["v4", "v6"]; res.both = ids();
P.exits.ip = []; P.exits.f = "ok"; res.ok = ids();
P.exits.ip = ["v6"]; res.okV6 = ids();
console.log(JSON.stringify(res));
""")
        self.assertEqual(out["all"], [1, 2, 3, 4])                                  # ничего не выбрано — все, и «имя»
        self.assertEqual(out["v4"], [1])
        self.assertEqual(out["both"], [1, 2])
        self.assertEqual(out["ok"], [1, 3, 4])
        self.assertEqual(out["okV6"], [])


@unittest.skipUnless(HAS_NODE, "нет node")
class FocusKeepTest(unittest.TestCase):
    def test_background_redraw_keeps_the_focused_button(self):
        """Фоновое обновление «Групп» (cardsBox живёт между перерисовками) не роняет фокус в body: та же кнопка того же
        ряда (data-hold-row) нового дерева (до правки — body, ядро запоминало фокус уже после замены детей)."""
        out = run([jsparts.function(read("pages/exits-groups.js"), "focusKeep")], r"""
const body = { tag: "BODY" };
globalThis.document = { activeElement: body, body };
globalThis.CSS = { escape: String };
const btn = (label, row) => ({ tagName: "BUTTON", row, label, isConnected: true, getAttribute: (k) => (k === "aria-label" ? label : null),
  closest: () => row, focus() { document.activeElement = this; } });
const mkRow = (key, labels) => { const r = { key, getAttribute: () => key }; r.btns = labels.map((l) => btn(l, r)); r.querySelectorAll = () => r.btns; return r; };
const box = { rows: [], contains: (n) => box.rows.some((r) => r.btns.indexOf(n) >= 0),
  querySelector: (sel) => box.rows.find((r) => sel === '[data-hold-row="' + r.key + '"]') || null };
box.rows = [mkRow("eg:k1", ["Выше: K1", "Ниже: K1"]), mkRow("eg:k2", ["Выше: K2", "Ниже: K2"])];
document.activeElement = box.rows[0].btns[1];
const back = focusKeep(box);
box.rows[0].btns[1].isConnected = false; document.activeElement = body;     // детей заменили — фокус упал в body
box.rows = [mkRow("eg:k2", ["Выше: K2", "Ниже: K2"]), mkRow("eg:k1", ["Выше: K1", "Ниже: K1"])];
back();
const a = document.activeElement;
document.activeElement = body;
console.log(JSON.stringify({ to: [a.row && a.row.key, a.label], none: focusKeep(box) === null }));
""")
        self.assertEqual(out["to"], ["eg:k1", "Ниже: K1"])
        self.assertTrue(out["none"])                                                # фокус не в карточках — нечего возвращать


class StaticTest(unittest.TestCase):
    def test_forecast_counts_planned_upload_and_routes_are_called(self):
        js, app = read("pages/exits-groups.js"), read("app.js")
        # прогноз «≈ N ГБ/мес»: приём и плановая отдача (до 1/4 приёма) — решение координатора 03.11; своя ссылка группы
        # — без отдачи, как forecast сервера (REV-groups-exits-api С1)
        self.assertIn("const PLAN_UP = 0.25;", js)
        self.assertIn("* (Number(pr.max_mb) || 10) * (1 + (upOn(sp) ? PLAN_UP : 0)) / 1000", js)
        for route in ('"/api/gw/exits/fp"', '"/api/gw/groups/" + enc(gid) + "/speedtest"', '"/api/gw/speedtest"', '"/api/gw/speedtest/stop"'):
            self.assertIn(route, app)
        # опрос очереди — цепочкой setTimeout и только пока она идёт (без setInterval)
        self.assertNotIn("setInterval", js)
        self.assertIn("SQ.timer = setTimeout(sqLoad, SQ_MS)", js)

    def test_the_panel_says_its_own_button_not_the_flag_of_the_terminal(self):
        # REV-groups-exits-all П1: отказ бюджета в панели — «Измерить всё равно», без «--force» терминала
        for lang in ("ru", "en"):
            self.assertNotIn("--force", read("pages/exits-groups-i18n-%s.js" % lang))
        self.assertIn('if (code === "over_budget") SQ.ask = { key, gid, tid, d };', read("pages/exits-groups.js"))


if __name__ == "__main__":
    unittest.main()


@unittest.skipUnless(HAS_NODE, "нет node")
class ProtoNameTest(unittest.TestCase):
    """Бриф fix-groups-exits п. 6: имя протокола выхода — «Hysteria2» везде (не заглавными), как exits.PROTO_TITLES."""

    def test_kind_text_of_the_pages(self):
        import json
        from kaskad.gw import exits
        app = read("app.js")
        want = json.loads(json.dumps(exits.PROTO_TITLES))
        for page in ("pages/exits-groups.js", "pages/addresses.js"):
            js = read(page)
            self.assertNotIn(".toUpperCase()", jsparts.const(js, "kindText"), page)
            parts = "\n".join([jsparts.const(js, n) for n in ("PROTO_TITLE", "protoText", "kindText")] + [jsparts.const(app, "EXIT_PROTO")])
            out = run(["const P6 = (() => {\n%s\nreturn { kindText, PROTO_TITLE, EXIT_PROTO };\n})();" % parts], r"""
const rows = [{ kind: "xray", proto: "hysteria2" }, { kind: "xray", proto: "trusttunnel" }, { kind: "vless" }, { kind: "xray" },
  { kind: "xray", proto: "shadowsocks" }, { kind: "xray", proto: "newproto" }, { kind: "awg", version: "3.1" }, { kind: "awg", wg: true }];
console.log(JSON.stringify({ texts: rows.map(P6.kindText), map: P6.PROTO_TITLE, app: P6.EXIT_PROTO }));
""")
            self.assertEqual(out["map"], want, page)                 # те же имена, что у сервера и ядра панели
            self.assertEqual(out["app"], want)
            self.assertEqual(out["texts"][:6], ["Hysteria2", "TrustTunnel", "VLESS", "VLESS", "Shadowsocks", "newproto"], page)
            self.assertTrue(out["texts"][6].startswith("AmneziaWG"), page)
