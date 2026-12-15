"""Stand round 14 (T-exit-node-key-2026-11-11.md, «Круг 14»), the findings of the exit node's windows and rows — the real
pieces of the scripts (tests/jsparts) run in node with the components stubbed, plus the server's side of each:

Н-101 the window's «Готово» said «не отвечает» for an exit 5 s old (alive seconds later): the panel's rule — «проверяется»
      until the checks decide (health «unknown»), «не отвечает» only for «off»; the window waits for the checks; the wizard's
      exits carry ``health`` and its node row says «выходы проверяются».
Н-102 the exits of a node: «VLESS · адрес» like «AmneziaWG 2.0 · адрес» (the inner name k-…-vless-v4 is not a label).
Н-103 «Взять 2 выхода» took 4 (goAmnezia Pro gives one per profile switched on): no number is promised for it.
Н-104 a node installing with the window closed had no row in «Все выходы»: «ставится… N из 5».
Н-105 the search field of «Все выходы» had two focus rings (in real Chrome: tests/test_node_w5_tree.py).
Н-106 «Добавить выход» right after «Удалить выход» said «выход уже есть»: the window waits for the deletion.
Н-108 a person's chosen exit deleted: the mark says where the traffic goes now (the group).
Н-109 «Удалить ноду» named the address, not the node's name.
Н-110 «Удалить всё с ноды»: the row said «работает» while the exits were taken off — «удаляется»."""

import json
import os
import re
import shutil
import subprocess
import unittest
from unittest import mock

from tests import jsparts

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STATIC = os.path.join(ROOT, "lib", "kaskad", "panel", "static")


def read(rel):
    with open(os.path.join(STATIC, rel), encoding="utf-8") as f:
        return f.read()


def run_node(script):
    res = subprocess.run(["node", "-"], input=script.encode("utf-8"), stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=60)
    if res.returncode != 0:
        raise AssertionError(res.stderr.decode("utf-8", "replace")[-2000:])
    return json.loads(res.stdout.decode("utf-8").strip().splitlines()[-1])


def i18n(rel):
    return dict((k, json.loads('"%s"' % v)) for k, v in re.findall(r'(?m)^\s*"([^"]+)":\s*"((?:[^"\\]|\\.)*)"', read(rel)))


# the window «Добавить ноду выхода» (pages/nodes.js): steps 2 and 3 with the components stubbed
WIN_STUBS = """
const arr = (v) => (Array.isArray(v) ? v : []);
const isObj = (v) => v !== null && typeof v === "object" && !Array.isArray(v);
const t = (k, v) => k + (v ? JSON.stringify(v) : "");
let ROWS = [];
const H = { tn: (k, n) => k + ":" + n, exits: () => ROWS, fmtDur: (s) => s + "s", groups: () => [] };
const U = { chip: (text, tone) => ({ chip: text, tone }), list: (items) => ({ list: items }), p: (x) => ({ p: x }),
  al: (k, a, b) => ({ al: [k, a, b] }), btn: (l) => ({ btn: l, setAttribute() {} }), radio: (items) => ({ radio: items }), check: (items) => ({ check: items }),
  kv: (x) => ({ kv: x }), field: (l, x) => ({ field: l }), input: () => ({ input: 1 }), select: () => ({ select: 1 }), seg: () => ({ seg: 1 }) };
const el = (tag, a, ...kids) => ({ tag, a, kids });
const lab = (text) => ({ lab: text });
const ringEl = () => "ring";
const N = {};
const change = () => {}, again = () => {}, what = () => {}, cancel = () => {}, domainField = () => ({ domain: 1 }), tune = () => {};
"""


def win_parts():
    src = read("pages/nodes.js")
    c = lambda n: jsparts.const(src, n)
    f = lambda n: jsparts.function(src, n)
    return "\n".join([c("FINAL"), c("JOKES"), c("TITLE"), c("CMD"), c("PICKS"), c("lastLine"), c("codeOf"), c("refusal"),
                      c("NODE_SETTLE_MS"), c("xState"), f("exitsOf"), c("settled"), c("stillChecking"), f("ringOf"), f("nExits"), f("factsLine"), c("famsOf"), f("summary"),
                      c("pickName"), c("pickOf"), c("takingOf"), f("step2"), f("step3")])


@unittest.skipUnless(shutil.which("node"), "нет node")
class NodeWindowTest(unittest.TestCase):

    def test_h101_a_new_exit_is_checked_not_dead(self):
        """Н-101: «Готово» 5 s after the start — one exit not usable yet, its health «unknown»: «проверяется» and the head
        «Проверяю выходы: работают 3 из 4», not «не отвечает» / «Готово: работают 3 из 4». «off» is still «не отвечает»;
        the wizard's rows (``health``) — the same; the names — those of the pool rows (Н-102)."""
        out = run_node(WIN_STUBS + win_parts() + """
const node = { id: "n-1", step: "done", exits: [{ id: "e1", name: "k-1-awg2-v4" }, { id: "e2", name: "k-1-awg2-v6" },
  { id: "e3", name: "k-1-vless-v4" }, { id: "e4", name: "k-1-vless-v6" }], products: [], access: "" };
const W = { st: { step: "started", facts: {} }, node, choice: { take: false, products: ["goamnezia"], families: [4, 6] }, at: Date.now(), d: { close() {} }, err: "" };
const show = () => { const body = []; step3(W, body); return { head: body[0].lab, chips: body.find((x) => x && x.list).list.map((x) => [x.title, x.chips[0].chip]) }; };
ROWS = [{ id: "e1", name: "AmneziaWG 2.0 · 192.0.2.10:443", usable: true, pstate: "ok" }, { id: "e2", name: "AmneziaWG 2.0 · [2001:db8::10]:443", usable: true, pstate: "ok" },
  { id: "e3", name: "VLESS · 192.0.2.10:443", usable: true, pstate: "ok" }, { id: "e4", name: "VLESS · [2001:db8::10]:443", usable: false, pstate: "unknown" }];
const checking = show();
ROWS[3] = Object.assign({}, ROWS[3], { pstate: "off" });
const dead = show();
ROWS[3] = { id: "e4", name: "VLESS · [2001:db8::10]:443", usable: false, health: "unknown", state: "err" };      // the wizard's row
const wiz = show();
ROWS[3] = { id: "e4", name: "VLESS · [2001:db8::10]:443", usable: true, pstate: "ok" };
const all = show();
console.log(JSON.stringify({ checking, dead, wiz, all }));
""")
        self.assertEqual(out["checking"]["head"], 'nw.doneCheck{"a":3,"n":4}')
        self.assertEqual(out["checking"]["chips"][3], ["VLESS · [2001:db8::10]:443", "nw.xCheck"])
        self.assertEqual([c for _n, c in out["checking"]["chips"][:3]], ["nw.xUp"] * 3)
        self.assertEqual(out["dead"]["head"], 'nw.doneSome{"a":3,"n":4}')
        self.assertEqual(out["dead"]["chips"][3][1], "nw.xDown")
        self.assertEqual(out["wiz"]["chips"][3][1], "nw.xCheck")
        self.assertEqual(out["all"]["head"], "nw.doneAll:4")
        self.assertEqual([n for n, _c in out["all"]["chips"]][2], "VLESS · 192.0.2.10:443")   # Н-102: not k-1-vless-v4
        for lang, want in (("ru", "проверяется"), ("en", "being checked")):
            d = i18n("pages/nodes-i18n-%s.js" % lang)
            self.assertEqual(d["nw.xCheck"], want)
            self.assertIn("{a}", d["nw.doneCheck"])

    def test_h101_the_window_stops_waiting(self):
        """Н-101, review 7: the window asks again after «Готово» while an exit with an id is being checked — not longer
        than NODE_SETTLE_MS, then its head is final («Готово: работают a из n») and drawn once more; an exit the pool
        refused (no id: the same key is there) waits for no check at all."""
        out = run_node(WIN_STUBS + win_parts() + """
const node = (exits) => ({ id: "n-1", step: "done", exits, products: [], access: "" });
const W = (exits, doneAt) => ({ st: { step: "started", node: "n-1", facts: {} }, node: node(exits), choice: { take: false, products: ["goamnezia"], families: [4] },
  at: Date.now(), d: { close() {}, box: { isConnected: true } }, err: "", seq: 1, doneAt });
const head = (w) => { const body = []; step3(w, body); return body[0].lab; };
ROWS = [{ id: "e1", name: "AmneziaWG 2.0 · 192.0.2.10:443", usable: true, pstate: "ok" }, { id: "e2", name: "VLESS · 192.0.2.10:443", usable: false, pstate: "unknown" }];
const old = Date.now() - NODE_SETTLE_MS - 1000;
const noId = head(W([{ id: "e1", name: "a" }, { id: null, name: "b" }]));
const capped = head(W([{ id: "e1", name: "a" }, { id: "e2", name: "b" }], old));
const early = head(W([{ id: "e1", name: "a" }, { id: "e2", name: "b" }], Date.now()));
// pollNode: the node «done», an exit checked — past the cap it stops and draws the final head; before it — goes on
let drawn = [];
const draw = (w) => { drawn.push(head(w)); if (w.age) w.doneAt = Date.now() - NODE_SETTLE_MS - 1000; };   // age: the cap passes now
H.loadExits = () => Promise.resolve();
const LIST = { nodes: [{ id: "n-1", step: "done", exits: [{ id: "e1", name: "a" }, { id: "e2", name: "b" }], products: [], running: false,
  ring: { stage: 5, stage_part: 1, error: false, fact: "" } }] };
N.list = () => Promise.resolve(LIST);
%s
const race = (p, ms) => Promise.race([p.then(() => "ended"), new Promise((r) => setTimeout(() => r("polling"), ms))]);
(async () => {
  const w1 = W([], old);
  const a = await race(pollNode(w1), 400);
  const last = drawn[drawn.length - 1];
  const w2 = W([], undefined);
  const b = await race(pollNode(w2), 400);
  w2.d.box.isConnected = false;
  drawn = [];
  H.loadExits = () => Promise.reject(new Error("net"));          // the exits not read again: only pollNode draws
  const c = await race(pollNode(Object.assign(W([], undefined), { age: true })), 400);
  console.log(JSON.stringify({ noId, capped, early, a, last, b, c, lastC: drawn[drawn.length - 1] }));
})();
""" % jsparts.function(read("pages/nodes.js"), "pollNode"))
        self.assertEqual(out["noId"], 'nw.doneSome{"a":1,"n":2}')
        self.assertEqual(out["capped"], 'nw.doneSome{"a":1,"n":2}')
        self.assertEqual(out["early"], 'nw.doneCheck{"a":1,"n":2}')
        self.assertEqual((out["a"], out["last"]), ("ended", 'nw.doneSome{"a":1,"n":2}'))
        self.assertEqual(out["b"], "polling")
        self.assertEqual((out["c"], out["lastC"]), ("ended", 'nw.doneSome{"a":1,"n":2}'))   # the cap passed: drawn again
        self.assertEqual(jsparts.const(read("pages/nodes.js"), "NODE_SETTLE_MS"), "const NODE_SETTLE_MS = 180000;")

    def test_h103_take_promises_no_number_for_goamnezia(self):
        """Н-103: «Взять выходы с установленного» of goAmnezia Pro — one exit per profile switched on (the node tells how
        many only when it gives them): «Взять выходы» and «по выходу на адрес и на каждый профиль AmneziaWG», not «Взять 2
        выхода»; goVLESS alone — the number (it has no profiles); step 3 before the exits — «Берём выходы»."""
        out = run_node(WIN_STUBS + win_parts() + """
const facts = { v6: ["2001:db8::40"], products: { goamnezia: "1.0.14", govless: null } };
const mk = (have, prods) => ({ st: { step: "what", phase: "what", facts: Object.assign({}, facts, { products: have }) }, more: false, err: "",
  choice: { products: prods, take: null, ga_mode: "lite", gv_mode: "pro", domain: "", families: null, group: "", shield: { scan: true, vk: true }, addr6: "", accept_terms: false } });
const res = (W) => { const body = []; const foot = step2(W, body); const r = body.find((x) => x && x.radio); return { go: foot[1].btn, take: r.radio[r.radio.length - 1] }; };
const ga = res(mk({ goamnezia: "1.0.14" }, ["goamnezia"])), gv = res(mk({ govless: "1.5.0" }, ["govless"]));
const W3 = { st: { step: "started", facts: {} }, node: null, choice: { take: true, products: ["goamnezia"], families: null }, at: Date.now(), d: { close() {} }, err: "" };
const body = []; step3(W3, body);
console.log(JSON.stringify({ ga: [ga.go, ga.take.desc], gv: [gv.go, gv.take.desc], going: body[0].lab }));
""")
        self.assertEqual(out["ga"], ["nw.takeGoAll", "nw.nOutProf"])
        self.assertEqual(out["gv"], ["nw.takeGo:2", "nw.nOut:2"])
        self.assertEqual(out["going"], "nw.goingTake")
        self.assertEqual(i18n("pages/nodes-i18n-ru.js")["nw.takeGoAll"], "Взять выходы")
        self.assertEqual(i18n("pages/nodes-i18n-en.js")["nw.takeGoAll"], "Take the exits")


@unittest.skipUnless(shutil.which("node"), "нет node")
class WizardNodeRowTest(unittest.TestCase):

    def test_h101_the_wizard_row_says_checking(self):
        """Н-101: the wizard's row of a node whose exits are new and not checked yet — «выходы проверяются» (wait), not
        «не отвечает»; an exit the checks found dead («off») — «не отвечает» as before; names — those of the pool."""
        src = read("setup/setup.js")
        out = run_node("""
const arr = (v) => (Array.isArray(v) ? v : []);
const t = (k, v) => k + (v ? JSON.stringify(v) : "");
const tn = (k, n) => k + ":" + n;
const NODE_API = {}, reload = () => {}, toast = () => {}, openNodeWin = () => {};
%s
const node = { id: "n-1", host: "192.0.2.44", state: "ready", running: false, halted: false, exits: [{ id: "e1", name: "k-1-vless-v4" }], products: [] };
const row = (x) => { const r = nodeUxRow(node, { exits: [Object.assign({ id: "e1", name: "VLESS · 192.0.2.44:443" }, x)] }); return [r.status, r.statusText, r.host]; };
console.log(JSON.stringify({ check: row({ usable: false, health: "unknown" }), off: row({ usable: false, health: "off" }), ok: row({ usable: true, health: "ok" }) }));
""" % "\n".join([jsparts.const(src, "ND_GOING"), jsparts.const(src, "nodeBad"), jsparts.function(src, "nodeUxRow")]))
        self.assertEqual(out["check"], ["wait", "ex.nodeCheck", "VLESS · 192.0.2.44:443"])
        self.assertEqual(out["off"][:2], ["err", "ex.nodeDown"])
        self.assertEqual(out["ok"][0], "ok")
        self.assertEqual(i18n("setup/setup-i18n-ru.js")["ex.nodeCheck"], "выходы проверяются")
        self.assertEqual(i18n("setup/setup-i18n-en.js")["ex.nodeCheck"], "exits being checked")

    def test_h101_the_wizard_exits_carry_health(self):
        """Н-101: the step «exits» gives each exit the panel's state of health (the snapshot): a new one — «unknown»."""
        from tests.test_qs330_e import WizardCase

        class Case(WizardCase):
            def runTest(self):
                pass
        c = Case()
        c.setUp()
        try:
            from kaskad.gw import exits as gexits
            from kaskad.setup import steps
            c.exits = [{"id": "e-1", "usable": True, "enabled": True}, {"id": "e-2", "usable": False, "enabled": True}]
            snap = {"exits": {"e-1": {"state": "ok", "alive": True}}}
            with mock.patch.object(gexits, "load_snapshot", lambda *a, **k: snap):
                out = steps.run("exits", {}, c.runner)
            self.assertEqual([(e["id"], e["state"], e["health"]) for e in out["data"]["exits"]],
                             [("e-1", "ok", "ok"), ("e-2", "err", "unknown")])
        finally:
            c.doCleanups()


APP_STUBS = """
const arr = (v) => (Array.isArray(v) ? v : []);
const isObj = (v) => v !== null && typeof v === "object" && !Array.isArray(v);
const t = (k, v) => k + (v ? JSON.stringify(v) : "");
const tn = (k, n) => k + ":" + n;
const fmtInt = (n) => String(n);
let NODES = null;
const nodesData = () => NODES;
const ND_PURGE = new Map();
let SM_ON = false;
const SM = () => SM_ON;
const hitSafe = (s) => !/^[0-9.:]+$/.test(String(s));
"""


def app_parts(*names):
    src = read("app.js")
    out = []
    for kind, n in names:
        out.append(jsparts.const(src, n) if kind == "c" else jsparts.function(src, n))
    return "\n".join(out)


@unittest.skipUnless(shutil.which("node"), "нет node")
class PanelNodeRowsTest(unittest.TestCase):

    ROW_PARTS = (("c", "ND_KNOWN"), ("c", "ndBad"), ("c", "ndWord"), ("c", "ND_DELETING"), ("c", "ndDeleting"), ("c", "ndGoing"),
                 ("c", "exGoingSt"), ("c", "exPurgeSt"), ("c", "exHeldSt"))

    def test_h104_h110_rows_of_a_node_going_or_deleted(self):
        """Н-104: a node installing whose exits are not in the pool — held as a row «ставится» (stage in the tip); review
        2: «Взять выходы» — «подключается», its ring (web.stage of the step «take») never «Установка остановилась»;
        review 8: a node left «check» with no task (the service killed) — not held «ставится» for ever; Н-110: a node
        being deleted — from this window, or by the mark of the server (another tab, a reload) — «удаляется»."""
        from kaskad.gw.nodes import web
        take = web.stage({"state": "check", "exits": []}, {"step": "take"})
        legs = web.stage({"state": "legs", "exits": [{"name": "x"}]}, {"step": "take"})
        self.assertEqual((take["stage"], take["error"], legs["stage"], legs["error"]), (4, False, 5, False))
        out = run_node(APP_STUBS + app_parts(*self.ROW_PARTS, ("f", "exHeld"), ("f", "ndState")) + """
NODES = { nodes: [
  { id: "n-1", host: "192.0.2.10", state: "installing", step: "start", running: true, halted: false, ring: { stage: 3, fact: "шаг продукта 4 из 6" }, text: "установка", exits: [] },
  { id: "n-2", host: "192.0.2.20", state: "ready", running: false, halted: false, ring: null, text: "работает", exits: [{ id: "e2" }] },
  { id: "n-3", host: "192.0.2.30", state: "refused", running: false, halted: false, ring: null, text: "отказ", exits: [] },
  { id: "n-4", host: "192.0.2.40", state: "check", step: "", running: true, halted: false, ring: null, text: "проверка", exits: [] },
  { id: "n-5", host: "192.0.2.50", state: "check", step: "take", running: true, halted: false, ring: %s, text: "проверка", exits: [] },
  { id: "n-6", host: "192.0.2.60", state: "ready", running: false, halted: false, ring: null, text: "работает", exits: [], deleting: true }] };
const held = exHeld([]).map((n) => [n.id, exHeldSt(n).w, exHeldSt(n).full]);
const before = ndState(NODES.nodes[1], { all: 1, live: 1 }).text;
ND_DELETING.add("n-2");
const during = [ndState(NODES.nodes[1], { all: 1, live: 1 }).text, exHeldSt(NODES.nodes[1]).w];
const withRows = exHeld([{ node: { id: "n-1" } }]).map((n) => n.id);
NODES.add = { step: "what", host: "192.0.2.40" };             // the add window going (the questions before the task)
const adding = exHeld([]).map((n) => [n.id, exHeldSt(n).w]).find((x) => x[0] === "n-4");
console.log(JSON.stringify({ held, before, during, mark: ndState(NODES.nodes[5], { all: 0, live: 0 }).text, withRows, adding }));
""" % json.dumps(take))
        self.assertEqual([h[0] for h in out["held"]], ["n-1", "n-5", "n-6"])             # not n-4: no task (killed)
        self.assertEqual(out["held"][0][1:], ["nd.goingW", 'nd.goingN{"n":"3"} · шаг продукта 4 из 6'])
        self.assertEqual(out["held"][1][1], "nd.takingW")
        self.assertTrue(out["held"][1][2].startswith('nd.takingN{"n":"4"} · '))
        self.assertNotIn("остановилась", out["held"][1][2])
        self.assertEqual(out["held"][2][1], "nd.purgingW")
        # n-1: its exits came — the row of its tree, not a held one; n-2 deleted from this window — held «удаляется»
        self.assertEqual(out["withRows"], ["n-2", "n-5", "n-6"])
        self.assertEqual(out["before"], "nd.up")
        self.assertEqual(out["during"], ["nd.purgingW", "nd.purgingW"])
        self.assertEqual(out["mark"], "nd.purgingW")
        # no task yet, the add session alive — held; stand 3.3.7.23 §5d: «подключается», not «ставится» (nothing installs)
        self.assertEqual(out["adding"], ["n-4", "nd.takingW"])
        self.assertEqual(i18n("i18n-ru.js")["nd.goingN"], "ставится… {n} из 5")         # the stage — in the tip and aria
        self.assertEqual(i18n("i18n-en.js")["nd.goingN"], "installing… {n} of 5")
        self.assertEqual((i18n("i18n-ru.js")["nd.goingW"], i18n("i18n-en.js")["nd.goingW"]), ("ставится", "installing"))
        self.assertEqual((i18n("i18n-ru.js")["nd.takingW"], i18n("i18n-en.js")["nd.takingW"]), ("подключается", "connecting"))

    def test_h104_h110_the_tree_row_of_a_node(self):
        """Н-104, Н-110, review 8: the row of a node whose exits are in the pool (exNodeXRow) — its own course while a
        task goes («ставится», «подключается») or it is deleted («удаляется»); a node «check» with no task — its exits'
        state, not «ставится»."""
        out = run_node(APP_STUBS + """
const el = (tag, a, ...kids) => ({ tag, a: a || {}, kids, querySelector: (sel) => sel === ".kk-xwt > .gx-xt__t" ? {dataset:{}} : null });
const countryBadge = (id) => el("span", {"data-server-country": id});
const icon = () => null, hitText = (s) => [s], ndTagSlots = () => null, ndTagsShown = () => [], ndTitle = (x) => x, exAddrNode = () => null;
const exNodeSt = () => ({ dot: "ok", w: "XS", full: "XS" }), DASH = "—";
const U = { menu: (acts) => ({ menu: acts.map((x) => x.label) }) };
const ndCanAdd = () => true, ndRename = () => {}, ndTags = () => {}, ndExitAdd = () => {}, ndRetry = () => {}, ndDel = () => {};
""" + app_parts(*self.ROW_PARTS, ("c", "ndNamed"), ("c", "ndShown"), ("c", "ndLabelable"), ("c", "ndCanProbe"), ("f", "exNodeXRow")) + """
const cell = (r) => r.kids.find((k) => k && k.a && /kk-exst/.test(k.a.class || ""));
const st = (n) => { NODES = { nodes: [n] }; const c = cell(exNodeXRow({ id: n.id, host: n.host, name: "", tags: [] }, [{ id: "e1" }], null, "")); return c.kids[1].a.text; };
const base = { id: "n-1", host: "192.0.2.10", state: "ready", step: "", running: false, halted: false, ring: null, text: "", exits: [{ id: "e1" }], products: [] };
console.log(JSON.stringify({
  ready: st(base),
  killed: st(Object.assign({}, base, { state: "check", running: true })),
  going: st(Object.assign({}, base, { state: "installing", running: true, step: "start", ring: { stage: 3, fact: "" } })),
  take: st(Object.assign({}, base, { state: "check", running: true, step: "take", ring: { stage: 4, fact: "" } })),
  mark: st(Object.assign({}, base, { deleting: true })) }));
""")
        self.assertEqual(out, {"ready": "XS", "killed": "XS", "going": "nd.goingW", "take": "nd.takingW", "mark": "nd.purgingW"})

    def test_h110_the_click_marks_the_row_until_the_answer(self):
        """Н-110, review 5: the real ``ndDel`` — «удаляется» from the click, before the server answers (its request is
        pending), and back to the node's own state after the answer; a window of the answer that fails itself leaves
        no row «удаляется» (finally)."""
        out = run_node(APP_STUBS + app_parts(*self.ROW_PARTS, ("f", "ndState"), ("f", "ndDel")) + """
const node = { id: "n-2", host: "192.0.2.20", state: "ready", running: false, halted: false, ring: null, text: "работает", exits: [{ id: "e2" }] };
NODES = { nodes: [node] };
let answer = null, fail = false, loads = 0;
const ndDelChoice = () => Promise.resolve("kaskad");
const ndHdrSync = () => {};                                     // NODE-HDR: the header mark (tests/test_node_hdr.py)
const API = { nodes: { del: () => new Promise((ok) => { answer = ok; }) } };
const toast = () => {}, scheduleRefresh = () => {}, loadAll = () => { loads += 1; };
const noticeDialog = () => { if (fail) throw new Error("dialog"); }, showError = (e) => { if (fail) throw e; };
const tick = () => new Promise((r) => setTimeout(r, 10));
const now = () => [ndState(node, { all: 1, live: 1 }).text, exHeldSt(node).w];
(async () => {
  const p = ndDel(node);
  await tick();
  const waiting = now();
  answer({ ok: true, manual: null, purging: false });
  await p;
  const after = now();
  fail = true;
  const q = ndDel(node).catch((e) => "threw:" + e.message);
  await tick();
  answer({ ok: true, manual: "на ноде остались пользователи", purging: false });
  const threw = await q;
  console.log(JSON.stringify({ waiting, after, threw, left: now(), size: ND_DELETING.size, loads }));
})();
""")
        self.assertEqual(out["waiting"], ["nd.purgingW", "nd.purgingW"])
        self.assertEqual(out["after"][0], "nd.up")
        self.assertEqual(out["threw"], "threw:dialog")
        self.assertEqual((out["left"][0], out["size"], out["loads"]), ("nd.up", 0, 2))

    def test_h109_delete_names_the_node(self):
        """Н-109, review 1: the real ``openDialog`` draws «Удалить ноду выхода «Стокгольм»?» and the address under it;
        without a name — the address in the title, nothing under it; stream mode — no address anywhere."""
        out = run_node(APP_STUBS + r"""
class Node {
  constructor(tag) { this.tagName = tag; this.nodeType = 1; this.children = []; this.className = ""; this.textContent = ""; this.attrs = {}; this.style = { setProperty() {} }; this.dataset = {}; }
  setAttribute(k, v) { this.attrs[k] = v; }
  append(...cs) { cs.forEach((c) => this.children.push(c)); }
  replaceChildren(...cs) { this.children = []; this.append(...cs); }
  get childNodes() { return this.children; }
  addEventListener() {}
  remove() {}
  get isConnected() { return true; }
  querySelector() { return null; }
  find(cls) { if ((" " + this.className + " ").indexOf(" " + cls + " ") >= 0) return this; for (const c of this.children) { const f = c.find && c.find(cls); if (f) return f; } return null; }
}
const document = { createElement: (t) => new Node(t), createTextNode: (s) => ({ nodeType: 3, data: s }), documentElement: { dataset: {} }, activeElement: null };
const window = {};
const LAYERS = new Node("div");
const apeLayer = (o) => { const btn = new Node("button"); btn.dataset.apeStage = o.ape; return btn; };
const $ = (q) => (q === "#layers" ? LAYERS : null);
const pushLayer = () => {}, dropLayer = () => {}, restoreFocus = () => {};
const exitPinned = () => [];
const U = { radio: () => new Node("div"), al: () => new Node("div"), btn: () => new Node("button") };
""" + app_parts(("f", "append"), ("f", "el"), ("f", "icon"), ("c", "isPhone"), ("c", "TONE_ICON"), ("f", "openDialog"),
                 ("c", "ndNamed"), ("c", "ndShown"), ("f", "ndDelChoice")) + """
const seen = [];
const show = (n) => { ndDelChoice(n); const box = LAYERS.children[LAYERS.children.length - 1].children[0];
  const sub = box.find("gx-sheet__sub"); seen.push([box.find("gx-dlg__title").textContent, sub ? sub.textContent : null]); };
show({ id: "n-1", host: "192.0.2.30", name: "Стокгольм", exits: [], byKaskad: false, managed: true });
show({ id: "n-2", host: "192.0.2.31", name: null, exits: [], byKaskad: false, managed: true });
SM_ON = true;
show({ id: "n-1", host: "192.0.2.30", name: "Стокгольм", exits: [], byKaskad: false, managed: true });
show({ id: "n-2", host: "192.0.2.31", name: null, exits: [], byKaskad: false, managed: true });     // REV-RC-33721 N6
show({ id: "n-3", host: "192.0.2.32", name: "192.0.2.32", exits: [], byKaskad: false, managed: true });
console.log(JSON.stringify(seen));
setTimeout(() => process.exit(0), 50);
""")
        self.assertEqual(out, [['nd.delTitle{"name":"Стокгольм"}', "192.0.2.30"], ['nd.delTitle{"name":"192.0.2.31"}', None],
                               ['nd.delTitle{"name":"Стокгольм"}', None], ["nd.delTitle0", None], ["nd.delTitle0", None]])
        self.assertEqual(i18n("i18n-ru.js")["nd.delTitle"], "Удалить ноду выхода «{name}»?")
        self.assertEqual(i18n("i18n-en.js")["nd.delTitle"], "Delete exit node “{name}”?")
        self.assertEqual((i18n("i18n-ru.js")["nd.delTitle0"], i18n("i18n-en.js")["nd.delTitle0"]),
                         ("Удалить эту ноду выхода?", "Delete this exit node?"))

    def test_h106_add_exit_waits_for_the_deletion(self):
        """Н-106: «Добавить выход» opened while an exit of the same node is being deleted asks the node only after the
        deletion ended (its record no longer has the exit — the address is free), and says so meanwhile."""
        out = run_node(APP_STUBS + app_parts(("c", "ND_XDEL"), ("c", "ND_XDEL_IDS"), ("f", "ndExitDel"), ("f", "ndExitAdd"), ("c", "ndNamed"), ("c", "ndShown")) + """
const log = [], scheduleRefresh = () => {};
let endDel = null;
const ndExitDelNow = () => new Promise((ok) => { endDel = () => { log.push("deleted"); ok({ ok: true }); }; });
const API = { nodes: { caps: () => { log.push("caps"); return Promise.resolve({ products: [], addrs: [] }); } } };
const U = { p: (x) => ({ p: x }), btn: () => ({ setAttribute() {} }), radio: () => ({}), al: () => ({}) };
const ndErr = () => ({}), toast = () => {}, loadAll = () => {}, ndTitle = (x) => x;
const shown = [];
const openDialog = () => ({ box: { isConnected: true }, body: { replaceChildren: (...k) => shown.push(k.map((x) => x && x.p).join("|")) }, setFoot() {}, close() {} });
(async () => {
  const del = ndExitDel({ id: "e-1", node: { id: "n-1" } }, 3);
  const add = ndExitAdd({ id: "n-1", host: "192.0.2.10" });
  await new Promise((r) => setTimeout(r, 30));
  log.push("waited");
  endDel();
  await del; await add;
  await ndExitAdd({ id: "n-1", host: "192.0.2.10" });          // nothing being deleted: asks at once
  console.log(JSON.stringify({ log, shown, left: ND_XDEL.size }));
})();
""")
        self.assertEqual(out["log"], ["waited", "deleted", "caps", "caps"])
        self.assertIn("nd.exitWaitDel", out["shown"])
        self.assertEqual(out["left"], 0)
        self.assertTrue(i18n("i18n-ru.js")["nd.exitWaitDel"])
        self.assertTrue(i18n("i18n-en.js")["nd.exitWaitDel"])

    def test_h108_a_deleted_exit_says_where_the_traffic_goes(self):
        """Н-108: the chosen exit deleted, the device has internet through its group: the mark says «через «Основная»»
        (not counted in «Без выхода» — that is for devices without internet); review 4: only by fresh data of the
        collector (stale — the server says «exit» of every device: where the traffic goes is not known) — then the
        plain «выход удалён»; the group is down — no «через»."""
        out = run_node(APP_STUBS + "const S = { liveOk: true }, R = { exits: { loaded: false } };\n" + app_parts(("f", "netMarks"), ("f", "groupDownSince")) + """
const routeGroups = () => [{ id: "main", label: "Основная" }];
const routeGroupLabel = (g) => (g ? g.label : "");
const fmtTs = () => "12:00";
const dev = (step) => ({ enabled: true, net: { group: "main", missing: true, step, since: 1 } });
const m = (step) => netMarks(dev(step), true).map((x) => [x.key, x.chip, x.short, x.rowS]);
const via = m("exit"), block = m("last_block");
S.liveOk = false;
const stale = m("exit");
S.liveOk = null;
const unknown = m("exit");
console.log(JSON.stringify({ via, block, stale, unknown }));
""")
        self.assertEqual(out["via"], [["missing", 'pp.exitGoneVia{"g":"Основная"}', 'pp.k1.goneViaS{"g":"Основная"}', 'pp.k1.goneViaR{"g":"Основная"}']])
        self.assertEqual(out["block"][0][0], "block")
        self.assertEqual(out["block"][1][1:], ["pp.exitGone", "pp.k1.goneS", "pp.k1.goneR"])
        for k in ("stale", "unknown"):
            self.assertEqual(out[k], [["missing", "pp.exitGone", "pp.k1.goneS", "pp.k1.goneR"]], k)
        self.assertEqual(i18n("i18n-ru.js")["pp.k1.goneViaS"], "выход удалён · через «{g}»")
        self.assertIn("{g}", i18n("i18n-en.js")["pp.exitGoneVia"])


class ExitNamesTest(unittest.TestCase):

    def test_h102_the_exits_of_a_node_are_named_like_the_others(self):
        """Н-102: «k-<iid8>-vless-v4» — the name Kaskad gave the user on the node, not a label: «VLESS · адрес» like
        «AmneziaWG 2.0 · адрес»; a name the key carries otherwise, and one given in Kaskad, stay."""
        from kaskad.gw import exits
        for n in ("k-3e36fc40-vless-v4", "k-3e36fc40-vless-v6", "k-c21d6481-awg3-v4", "k-c21d6481-awg2-v6-1a2b"):
            self.assertEqual(exits.own_name({"name": n, "host": "192.0.2.10:443"}), "", n)
        for n in ("Helsinki", "k-node-vless-v4", "k-3e36fc40-vless", "my k-3e36fc40-vless-v4"):
            self.assertEqual(exits.own_name({"name": n, "host": "192.0.2.10:443"}), n, n)
        e = {"id": "e-0000000001", "name": "k-3e36fc40-vless-v4", "host": "192.0.2.10:443", "where": "VLESS · 192.0.2.10:443"}
        self.assertEqual(exits.label({}, e), "VLESS · 192.0.2.10:443")
        st = {"gateway": {"exits": {"e-0000000001": {"name": "Хельсинки"}}}}
        with mock.patch("kaskad.gw.model.exit_pref", lambda s, i: {"name": "Хельсинки"} if s is st else {"name": None}):
            self.assertEqual(exits.label(st, e), "Хельсинки")


class ComingIdsTest(unittest.TestCase):

    def test_h104_the_hook_previews_the_pool_ids(self):
        """Н-104: ``Hooks.coming`` — the ids the pool's preview gives the key (ops._found, before the pool changes); review
        6: as ops.exit_add, an id whose line is in the pool already is not coming (the record never names a line of
        another key); a refused or unreadable key, an unreadable pool — [] (exit_add then says why)."""
        from kaskad.errors import ConflictError, KaskadError
        from kaskad.gw import exits, ops
        from kaskad.gw.nodes import flow
        h = flow.Hooks()
        two = lambda r, text: [{"id": "e-00000000aa"}, {"name": "x"}, {"id": "e-00000000bb"}] if r == "R" else None
        with mock.patch.object(h, "runner", lambda: "R"), mock.patch.object(ops, "_found", two):
            with mock.patch.object(exits, "line_ids", lambda: []):
                self.assertEqual(h.coming("vless://…"), ["e-00000000aa", "e-00000000bb"])
            with mock.patch.object(exits, "line_ids", lambda: [("e-00000000aa", "vless://…")]):
                self.assertEqual(h.coming("vless://…"), ["e-00000000bb"])

            def unreadable():
                raise OSError("pool")
            with mock.patch.object(exits, "line_ids", unreadable):
                self.assertEqual(h.coming("vless://…"), [])
        for err in (KaskadError("no parser"), ConflictError("key_in_other_role")):
            def boom(r, text, err=err):
                raise err
            with mock.patch.object(h, "runner", lambda: "R"), mock.patch.object(ops, "_found", boom):
                self.assertEqual(h.coming("vless://…"), [])
        with mock.patch.object(h, "runner", lambda: "R"), mock.patch.object(ops, "_found", lambda r, text: None), \
                mock.patch.object(exits, "line_ids", lambda: []):
            self.assertEqual(h.coming("https://sub.example.com/x"), [])


if __name__ == "__main__":
    unittest.main()
