"""NODE-HDR (owner 12.11: «добавить в шапку уведомление о процессе установки ноды, чтобы было видно там процесс») — the
header mark of an exit node's course on every page. The real pieces of app.js and pages/nodes.js (tests/jsparts) run in
node with the RU texts of the panel and the components stubbed:

- nothing going — no mark; an install / «Взять выходы» / a deletion / «Добавить выход» — its word and the stage «N из 5»;
- two nodes — «Ноды: 2 в работе» and the list (the menu) with each node; one node — its window on a click;
- a failure stays «нужна помощь» (the memory in localStorage: a reload, a second tab and a tab closed during the install
  see it) until the window is opened — anywhere; an opened failure never comes back from a stale tab (REV N2, N3, N7);
- several nodes going and broken — both said (REV N4); the words of the mark by the room in the header (REV S1, N6);
- a success — «готово» for a few seconds (one timer, not a permanent one), then nothing;
- stream mode — no address anywhere in the mark (a name that looks like an address is not shown either);
- the state after a reload comes from the server's data (running, ring, the deleting mark) and the stored failures;
- the window opened from the mark (pages/nodes.js {node}) is the step «Установка» of that node; a node gone — said;
- the server watches nodes.json for SSE «state» (a node added in another tab or by the CLI), the panel reads «nodes» on
  every page and polls them off «Все выходы» only while the mark has a course (REV N1)."""

import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from unittest import mock

from tests import jsparts

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STATIC = os.path.join(ROOT, "lib", "kaskad", "panel", "static")


def read(rel):
    with open(os.path.join(STATIC, rel), encoding="utf-8") as f:
        return f.read()


def i18n(rel):
    return dict((k, json.loads('"%s"' % v)) for k, v in re.findall(r'(?m)^\s*"([^"]+)":\s*"((?:[^"\\]|\\.)*)"', read(rel)))


def run_node(script):
    res = subprocess.run(["node", "-"], input=script.encode("utf-8"), stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=60)
    if res.returncode != 0:
        raise AssertionError(res.stderr.decode("utf-8", "replace")[-3000:])
    return json.loads(res.stdout.decode("utf-8").strip().splitlines()[-1])


APP = read("app.js")
PARTS = [("c", "fill"), ("c", "ND_KNOWN"), ("c", "ndBad"), ("c", "ND_DELETING"), ("c", "ndDeleting"), ("c", "ndGoing"),
         ("c", "ndNamed"), ("c", "ND_XADD"), ("c", "ND_HDR_KEY"), ("c", "ndHdrSeen"), ("c", "ndHdrDone"), ("c", "ndHdrFail"),
         ("l", "ndHdrTimer"), ("c", "ND_MEM0"), ("f", "ndMemRead"), ("l", "ndMem"), ("c", "ndMemGet"), ("c", "ndMemFresh"), ("f", "ndMemSave"),
         ("c", "ndFailSig"), ("c", "ndHelpHas"), ("f", "ndHdrAck"), ("c", "ndHdrAckId"), ("c", "ndHostKey"), ("f", "ndWinSeen"), ("f", "ndOp"),
         ("f", "ndHdrSync"), ("f", "ndHdrArm"), ("f", "ndHdrItems"), ("c", "ND_HDR_W"), ("c", "ND_HDR_RANK"), ("c", "ndHdrName"),
         ("f", "ndHdrWhat"), ("c", "ndHdrLabel"), ("c", "ndHdrTip"), ("f", "ndHdrRing"), ("f", "ndRingMini"), ("f", "ndHdrNode"),
         ("f", "ndHdrPaint"), ("f", "ndHdrClick"), ("f", "ndHdrOpen"), ("c", "ND_POLL_MS"), ("f", "ndPoll")]
# the cross-tab listener of the memory (a statement, not a function): the real line of app.js
STORAGE_LINE = re.search(r'(?m)^  window\.addEventListener\("storage".*$', APP).group(0)


def app_parts():
    out = []
    for kind, n in PARTS:
        out.append(jsparts.function(APP, n) if kind == "f" else jsparts.const(APP, n, "let" if kind == "l" else "const"))
    return "\n".join(out + [STORAGE_LINE])


# a small DOM: elements with attributes, classes, children (text only — no innerHTML anywhere in the mark)
STUBS = r"""
const DICT = %s;
const LANG = "ru";
const raw = (k) => (k in DICT ? DICT[k] : k);
const t = (k, v) => fill(raw(k), v);
const fmtInt = (n) => String(n);
const arr = (v) => (Array.isArray(v) ? v : []);
const isObj = (v) => v !== null && typeof v === "object" && !Array.isArray(v);
let NOW = 1e12;
Date.now = () => NOW;
const timers = [];
globalThis.setTimeout = (fn, ms) => { timers.push({ fn, ms }); return timers.length; };
globalThis.clearTimeout = (id) => { if (id && timers[id - 1]) timers[id - 1].fn = null; };
const STORE = {};
const localStorage = { getItem: (k) => (k in STORE ? STORE[k] : null), setItem: (k, v) => { STORE[k] = String(v); }, removeItem: (k) => { delete STORE[k]; } };
let SM_ON = false;
const SM = () => SM_ON;
const KS = { looks: (s) => /^[0-9.:]+$/.test(String(s)) };
const hitSafe = (s) => !SM() || !KS.looks(String(s));
let DATA = null;
const nodesData = () => DATA;
const R = { nodes: { loaded: true, missing: false }, exits: { loaded: true, data: { rows: [] } } };
const ND_PURGE = new Map();
let refreshes = 0;
const scheduleRefresh = () => { refreshes += 1; };
class Node {
  constructor(tag) { this.tagName = tag; this.nodeType = 1; this.children = []; this.attrs = {}; this.dataset = {}; this.className = ""; this.hidden = false; this.textContent = ""; this.handlers = {}; }
  setAttribute(k, v) { this.attrs[k] = String(v); if (k === "class") this.className = String(v); }
  getAttribute(k) { return k in this.attrs ? this.attrs[k] : null; }
  removeAttribute(k) { delete this.attrs[k]; }
  set title(v) { this.attrs.title = v; }
  get title() { return this.attrs.title; }
  append(...cs) { cs.forEach((c) => this.children.push(c)); }
  replaceChildren(...cs) { this.children = []; this.append(...cs); }
  addEventListener(k, fn) { this.handlers[k] = fn; }
  get classList() { const n = this; return { contains: (c) => n.className.split(" ").indexOf(c) >= 0 }; }
  text() { return this.textContent + this.children.map((c) => (c && c.text ? c.text() : "")).join(""); }
}
const document = { hidden: false, createElementNS: (ns, tag) => new Node(tag) };
const HANDLERS = {};
const window = { innerWidth: 1600, addEventListener: (k, fn) => { HANDLERS[k] = fn; } };
const ndHdrFitSoon = () => {};
const S = { page: "people" }, authGate = null;
let ndTimer = 0;
const loads = [];
const load = (k) => { loads.push(k); return Promise.resolve(); };
function el(tag, a, ...kids) {
  const n = new Node(tag);
  Object.keys(a || {}).forEach((k) => { const v = a[k]; if (v === null || v === undefined || v === false) return; if (k === "class") n.className = v; else if (k === "text") n.textContent = v; else if (k === "hidden") n.hidden = true; else n.setAttribute(k, v === true ? "" : v); });
  kids.flat().forEach((c) => { if (c !== null && c !== undefined && c !== false) n.children.push(c); });
  return n;
}
const opened = [];
const openNodeAdd = (o) => opened.push(["add", o]);
const ndWin = (n) => opened.push(["win", n.id]);
const noticeDialog = (o) => opened.push(["notice", o.title, o.text]);
const setPage = (p) => opened.push(["page", p]);
const openMenu = (b, items, o) => opened.push(["menu", o.label, items.map((x) => [x.label, x.k, x.tip])]);
const isPhone = () => false;
"""

NODE = """
const node = (id, o) => Object.assign({ id, host: "192.0.2." + id.slice(-1), name: "", state: "ready", step: "", running: false, halted: false,
  deleting: false, ring: null, text: "работает", exits: [], products: [] }, o || {});
const going = (id, stage, o) => node(id, Object.assign({ state: "installing", step: "wait", running: true, ring: { stage, part: 0.5, error: false, fact: "шаг продукта 6 из 12", since: 1 } }, o || {}));
const failed = (id, o) => node(id, Object.assign({ state: "failed", step: "failed", running: false, halted: true, ring: { stage: 2, part: 0, error: true, fact: "Установка остановилась" }, text: "не поставилась: файлы не дошли" }, o || {}));
const items = () => ndHdrItems().map((it) => [it.id, it.st, ndHdrLabel(it)]);
const set = (nodes, add) => { DATA = { nodes, add: add || null, purged: [] }; ndHdrSync(DATA); };
const fresh = () => { ndHdrSeen.clear(); ndHdrDone.clear(); ndHdrFail.clear(); ndMem = null; };   // the next scene: a new page
const mem = () => (STORE["kaskad-node-help"] ? JSON.parse(STORE["kaskad-node-help"]) : null);
"""


def script(body):
    return STUBS % json.dumps(i18n("i18n-ru.js"), ensure_ascii=False) + app_parts() + NODE + body


@unittest.skipUnless(shutil.which("node"), "нет node")
class HeaderMarkTest(unittest.TestCase):

    def test_nothing_going_no_mark(self):
        """Ready nodes, a refused probe, a failure nobody watched — no mark (the node rows say those)."""
        out = run_node(script("""
set([node("n-0000000a", { name: "Хельсинки" }), node("n-0000000b", { state: "refused", text: "отказ" }), failed("n-0000000c")]);
const b = ndHdrNode(false);
console.log(JSON.stringify({ items: items(), hidden: b.hidden, kids: b.children.length, timers: timers.filter((x) => x.fn).length }));
"""))
        self.assertEqual(out, {"items": [], "hidden": True, "kids": 0, "timers": 0})

    def test_install_take_delete_add_exit_words_and_stage(self):
        """One node: its name (or address) and the word of its course; install and take — «N из 5»; a node without a task
        whose add session is gone — not «ставится» (the rule of the rows, ndGoing)."""
        out = run_node(script("""
const one = (n, add) => { set([n], add); return items(); };
const r = {
  inst: one(going("n-0000000a", 3, { name: "Франкфурт" })),
  take: one(going("n-0000000a", 4, { step: "take", state: "check" })),
  del: one(node("n-0000000a", { name: "Стокгольм", deleting: true })),
  purge: one(node("n-0000000a", { state: "purging", running: true })),
  killed: one(node("n-0000000a", { state: "check", running: true })),
  asking: one(node("n-0000000a", { state: "check", running: true }), { step: "what", host: "192.0.2.10" }) };
ND_XADD.set("n-0000000a", 1);
r.xadd = one(node("n-0000000a", { name: "Рига" }));
console.log(JSON.stringify(r));
"""))
        self.assertEqual(out["inst"], [["n-0000000a", "inst", "Нода «Франкфурт» · ставится · 3 из 5"]])
        self.assertEqual(out["take"], [["n-0000000a", "take", "Нода «192.0.2.a» · подключается · 4 из 5"]])
        self.assertEqual(out["del"], [["n-0000000a", "del", "Нода «Стокгольм» · удаляется"]])
        self.assertEqual(out["purge"][0][1:], ["del", "Нода «192.0.2.a» · удаляется"])
        self.assertEqual(out["killed"], [])
        self.assertEqual(out["asking"][0][1], "inst")
        self.assertEqual(out["xadd"], [["n-0000000a", "xadd", "Нода «Рига» · добавляется выход"]])

    def test_the_mark_draws_text_only_and_ellipsizes_the_name(self):
        """The real ndHdrPaint: the ring (5 segments, the stage's part), the name in its own node (textContent — a name
        with markup stays text), quotes and the course around it; title and aria-label carry the stage's fact."""
        out = run_node(script("""
set([going("n-0000000a", 3, { name: "<b>Франкфурт-на-Майне · резерв 02</b>" })]);
const b = ndHdrNode(false);
const ring = b.children[0], txt = b.children[1];
console.log(JSON.stringify({ hidden: b.hidden, cls: b.className, id: b.attrs.id, ringCls: ring.attrs.class, segs: ring.children.map((p) => p.attrs.class),
  parts: txt.children.map((x) => [x.className, x.textContent]), title: b.attrs.title, aria: b.attrs["aria-label"], popup: b.attrs["aria-haspopup"] || null,
  short: b.children.slice(2).map((x) => [x.className, x.textContent]), forms: b.dataset.forms, fit: b.dataset.fit }));
"""))
        self.assertFalse(out["hidden"])
        self.assertEqual((out["cls"], out["id"]), ("gx-chip kk-ndh", "ndHdr"))
        self.assertEqual(out["ringCls"], "kk-ndh__r")
        self.assertEqual(out["segs"], ["gx-nring__s is-done", "gx-nring__s is-done", "gx-nring__s", "gx-nring__p", "gx-nring__s", "gx-nring__s"])
        self.assertEqual(out["parts"], [["", "Нода «"], ["kk-ndh__n", "<b>Франкфурт-на-Майне · резерв 02</b>"], ["", "» · ставится · 3 из 5"]])
        self.assertEqual(out["title"], "Нода «<b>Франкфурт-на-Майне · резерв 02</b>» · ставится · 3 из 5 · шаг продукта 6 из 12")
        self.assertEqual(out["aria"], out["title"])
        self.assertIsNone(out["popup"])
        # REV S1/N6: the short forms ndHdrFit picks from by the room in the header; before the fit — the ring
        self.assertEqual(out["short"], [["kk-ndh__w", "ставится · 3 из 5"], ["kk-ndh__g", "3 из 5"]])
        self.assertEqual((out["forms"], out["fit"]), ("full,what,stage,ring", "ring"))
        self.assertNotIn("innerHTML", jsparts.function(APP, "ndHdrPaint") + jsparts.function(APP, "ndHdrClick"))

    def test_paint_returns_nothing(self):
        """Review 3.3.7.24 (3): ndHdrPaint picks the form of its words by itself (ndHdrFit / ndHdrFitSoon); its only
        caller (headBits) takes no answer — none is given (the same mark, only the ring, a new mark, no mark), and the
        comment above it no longer promises one."""
        out = run_node(script("""
set([going("n-0000000a", 2, { name: "Вена" })]);
const b = ndHdrNode(false);
const r = [ndHdrPaint(b)];
DATA.nodes[0].ring.part = 0.7; r.push(ndHdrPaint(b));
DATA.nodes[0].ring.stage = 3; r.push(ndHdrPaint(b));
DATA = { nodes: [], add: null, purged: [] }; r.push(ndHdrPaint(b));
console.log(JSON.stringify({ got: r.map((x) => typeof x), hidden: b.hidden }));
"""))
        self.assertEqual(out, {"got": ["undefined"] * 4, "hidden": True})
        self.assertNotRegex(jsparts.function(APP, "ndHdrPaint"), r"\breturn (true|false)\b")
        above = APP[:APP.index("  function ndHdrPaint(b) {")].rstrip("\n").split("\n")[-2:]   # its comment
        self.assertNotIn("-> true", "\n".join(above))

    def test_two_nodes_count_and_list(self):
        """Two nodes going — «Ноды: 2 в работе», the number (shown when the words are not: phone, narrow desktop), a menu
        with each node and its course; one click on a single node opens its window, not a menu."""
        out = run_node(script("""
set([going("n-0000000a", 3, { name: "Франкфурт" }), node("n-0000000b", { name: "Стокгольм", deleting: true })]);
const b = ndHdrNode(true);
const r = { cls: b.className, kids: b.children.map((x) => [x.className || x.attrs.class, x.text ? x.text() : ""]), aria: b.attrs["aria-label"], popup: b.attrs["aria-haspopup"], forms: b.dataset.forms };
ndHdrClick(b);
fresh(); set([going("n-0000000a", 3, { name: "Франкфурт" })]);
ndHdrClick(b);
r.opened = opened;
console.log(JSON.stringify(r));
"""))
        self.assertEqual(out["cls"], "gx-chip kk-ndh kk-ndh--m")
        self.assertEqual(out["kids"][1:], [["kk-ndh__t", "Ноды: 2 в работе"], ["kk-ndh__c", "2"]])
        self.assertEqual(out["aria"], "Ноды: 2 в работе; Нода «Франкфурт» · ставится · 3 из 5 · шаг продукта 6 из 12; Нода «Стокгольм» · удаляется")
        self.assertEqual((out["popup"], out["forms"]), ("menu", "count"))
        self.assertEqual(out["opened"], [["menu", "Ноды выхода в работе", [["Франкфурт", "ставится · 3 из 5", "Нода «Франкфурт» · ставится · 3 из 5"],
                                          ["Стокгольм", "удаляется", "Нода «Стокгольм» · удаляется"]]],
                                         ["add", {"node": "n-0000000a", "host": "192.0.2.a"}]])

    def test_a_failure_stays_until_the_window_is_opened(self):
        """Installing, then failed — «нужна помощь» (danger), kept in localStorage and after more answers; opening the
        window (the add window at its stage — it has «Проверить снова») takes it away; a new failure after a retry — again."""
        out = run_node(script("""
set([going("n-0000000a", 2, { name: "Варшава" })]);
set([failed("n-0000000a", { name: "Варшава" })]);
const b = ndHdrNode(false);
const r = { after: items(), store: STORE["kaskad-node-help"], tone: b.className };
NOW += 600000; set([failed("n-0000000a", { name: "Варшава" })]); ndHdrPaint(b);
r.later = items();
ndHdrClick(b);
r.opened = opened.slice(); r.gone = items(); r.store2 = STORE["kaskad-node-help"] || null;
set([going("n-0000000a", 2, { name: "Варшава" })]); set([failed("n-0000000a", { name: "Варшава" })]);
r.again = items();
console.log(JSON.stringify(r));
"""))
        self.assertEqual(out["after"], [["n-0000000a", "bad", "Нода «Варшава» · нужна помощь"]])
        self.assertEqual(json.loads(out["store"]), {"w": [], "h": [["n-0000000a", "failed||2|"]], "a": []})
        self.assertEqual(out["tone"], "gx-chip kk-ndh gx-chip--danger")
        self.assertEqual(out["later"], out["after"])
        self.assertEqual(out["opened"], [["add", {"node": "n-0000000a", "host": "192.0.2.a"}]])
        self.assertEqual(out["gone"], [])
        self.assertEqual(json.loads(out["store2"]), {"w": [], "h": [], "a": [["n-0000000a", "failed||2|"]]})
        self.assertEqual(out["again"], out["after"])

    def test_done_goes_by_itself(self):
        """Installing, then ready — «готово» (success) with one timer to its end, then nothing; a node deleted — «удалена»;
        «Убрать из Kaskad» that failed (the node stays, not broken) — nothing (the delete window said the error)."""
        out = run_node(script("""
set([going("n-0000000a", 5, { name: "Вена" })]);
set([node("n-0000000a", { name: "Вена" })]);
const b = ndHdrNode(false);
const r = { done: items(), tone: b.className, timers: timers.filter((x) => x.fn).map((x) => x.ms) };
NOW += 5100; timers.filter((x) => x.fn).forEach((x) => { const f = x.fn; x.fn = null; f(); }); ndHdrPaint(b);
r.after = items(); r.hidden = b.hidden; r.timers2 = timers.filter((x) => x.fn).length;
set([node("n-0000000b", { name: "Рига", deleting: true })]); set([]);
r.deleted = items();
NOW += 5100; r.deleted2 = items();
set([node("n-0000000c", { name: "Таллин", deleting: true })]); set([node("n-0000000c", { name: "Таллин" })]);
r.kept = items();
console.log(JSON.stringify(r));
"""))
        self.assertEqual(out["done"], [["n-0000000a", "done", "Нода «Вена» · готово"]])
        self.assertEqual(out["tone"], "gx-chip kk-ndh gx-chip--success")
        self.assertEqual(out["timers"], [5050])
        self.assertEqual((out["after"], out["hidden"], out["timers2"]), ([], True, 0))
        self.assertEqual(out["deleted"], [["n-0000000b", "done", "Нода «Рига» · удалена"]])
        self.assertEqual((out["deleted2"], out["kept"]), ([], []))

    def test_the_header_refits_when_the_mark_goes(self):
        """REV-26 D: the mark in the header goes («готово» timed out) — the header is fitted again at once (headFit: the
        title takes the room back, one line), as when the mark changes words; a mark not in a header — nothing to fit.
        The real measurement: tools/k3_exfit_check.mjs (view «mark»)."""
        out = run_node(script("""
const fitted = [];
function headFit(h) { fitted.push(h.id); }
set([going("n-0000000a", 5, { name: "Вена" })]);
const b = ndHdrNode(false);
const head = { id: "head" };
b.isConnected = true; b.closest = (s) => (s === ".gx-head" ? head : null);
set([node("n-0000000a", { name: "Вена" })]); ndHdrPaint(b);
const r = { done: fitted.length };
NOW += 5100; timers.filter((x) => x.fn).forEach((x) => { const f = x.fn; x.fn = null; f(); }); ndHdrPaint(b);
r.gone = fitted.slice(); r.hidden = b.hidden;
const c = ndHdrNode(false); c.closest = () => null; ndHdrPaint(c);
r.loose = fitted.length;
console.log(JSON.stringify(r));
"""))
        self.assertEqual(out["done"], 1)                                    # «готово» drawn in the header — fitted
        self.assertEqual((out["gone"], out["hidden"]), (["head", "head"], True))
        self.assertEqual(out["loose"], 2)

    def test_stream_mode_shows_no_address(self):
        """Stream mode: a node without a name — «Нода выхода · …», a name like an address — the same; no address in the
        words, the title, the aria-label or the menu."""
        out = run_node(script("""
SM_ON = true;
set([going("n-0000000a", 3), node("n-0000000b", { name: "198.51.100.7", deleting: true }), going("n-0000000c", 1, { name: "Хельсинки" })]);
const b = ndHdrNode(false);
ndHdrClick(b);
fresh(); set([going("n-0000000a", 3)]);
const one = ndHdrNode(false);
console.log(JSON.stringify({ all: JSON.stringify([b.attrs, b.text(), one.attrs, one.text(), opened]), items: items() }));
"""))
        self.assertNotRegex(out["all"], r"192\.0\.2|198\.51\.100")
        self.assertIn("Нода выхода · удаляется", out["all"])
        self.assertIn("Хельсинки", out["all"])
        self.assertEqual(out["items"], [["n-0000000a", "inst", "Нода выхода · ставится · 3 из 5"]])

    def test_a_reload_takes_the_state_from_the_server(self):
        """A fresh page (nothing seen yet): what goes — from the server's data alone (running + ring, the deleting
        mark); a failure watched before the reload (localStorage) — still «нужна помощь»; one fixed since — gone."""
        out = run_node(script("""
STORE["kaskad-node-help"] = JSON.stringify({ w: [["n-0000000e", "inst"], ["bad-id", "inst"], ["n-0000000f", "rm -rf"]],
  h: [["n-0000000c", ""], ["n-0000000d", ""], ["<b>", ""]], a: "x" });
set([going("n-0000000a", 4), node("n-0000000b", { deleting: true }), failed("n-0000000c", { name: "Варшава" }), node("n-0000000d")]);
console.log(JSON.stringify({ items: items(), store: STORE["kaskad-node-help"] }));
"""))
        self.assertEqual([x[:2] for x in out["items"]], [["n-0000000a", "inst"], ["n-0000000b", "del"], ["n-0000000c", "bad"]])
        # watched now: the two going; «нужна помощь» kept for the broken one, dropped for the fixed one; the watched
        # node gone (not a deletion seen here) — forgotten; foreign entries — dropped
        self.assertEqual(json.loads(out["store"]), {"w": [["n-0000000a", "inst"], ["n-0000000b", "del"]], "h": [["n-0000000c", ""]], "a": []})

    def test_add_exit_failure_with_the_window_closed(self):
        """«Добавить выход» (real ndExitAdd): «добавляется выход» while this tab waits; refused with its window closed —
        «нужна помощь» with the reason (the click shows it); with the window open — the window says it, the mark goes;
        success — «готово»."""
        body = """
const ND_XDEL = new Map();
let answer = null, fail = null;
const API = { nodes: { caps: () => Promise.resolve({ products: [{ id: "govless", version: "1.4.9", can: true }], addrs: [{ family: 4, addr: "192.0.2.10" }] }),
  exitAdd: () => new Promise((ok, no) => { answer = ok; fail = no; }) } };
const U = { p: (x) => ({ p: x }), radio: () => ({}), btn: (l, k, fn) => ({ l, fn, setAttribute() {}, disabled: false }), al: (k, a) => ({ al: a }) };
const ndErr = (e) => ({ err: e.message });
const ndTitle = (x) => x;
const toast = () => {}, loadAll = () => {};
let DLG = null;
const openDialog = () => (DLG = { box: { isConnected: true }, body: { replaceChildren() {} }, setFoot(f) { DLG.foot = f; }, close() { DLG.box.isConnected = false; } });
const tick = () => new Promise((r) => setImmediate(r));
(async () => {
  const n = node("n-0000000a", { name: "Рига", products: [{ id: "govless" }], managed: true });
  set([n]);
  const r = {};
  ndExitAdd(n); await tick(); await tick();
  DLG.foot[1].fn(); await tick();
  r.going = items();
  DLG.close();                                         // the person closed the window while it waits
  fail(Object.assign(new Error("нода не ответила"), { code: "E_SSH_CONNECT" })); await tick(); await tick();
  r.failed = items();
  ndHdrClick(ndHdrNode(false)); r.opened = opened.slice(); r.after = items();
  ndExitAdd(n); await tick(); await tick(); DLG.foot[1].fn(); await tick();
  fail(new Error("отказ")); await tick(); await tick();
  r.open = items();
  DLG.foot[1].fn(); await tick(); answer({ ok: true }); await tick(); await tick();
  r.ok = items();
  console.log(JSON.stringify(r));
})();
"""
        out = run_node(script(jsparts.function(APP, "ndExitAdd") + body))
        self.assertEqual(out["going"], [["n-0000000a", "xadd", "Нода «Рига» · добавляется выход"]])
        self.assertEqual(out["failed"], [["n-0000000a", "bad", "Нода «Рига» · нужна помощь"]])
        self.assertEqual(out["opened"], [["notice", "Добавить выход ноды", "нода не ответила"]])
        self.assertEqual((out["after"], out["open"]), ([], []))
        self.assertEqual(out["ok"], [["n-0000000a", "done", "Нода «Рига» · готово"]])

    def test_the_click_opens_the_right_window(self):
        """Install/take (and their «готово» and failure) — the add window on its stage; before the node's task (the add
        window's questions) — that window («Открыть» of the block); deletion and a purge left «не убрано» — the node's
        own window (its row's content); a deleted node's «удалена» — the page «Выходы»."""
        out = run_node(script("""
const click = (nodes, add) => { fresh(); set(nodes, add); opened.length = 0; ndHdrClick(ndHdrNode(false)); return opened.slice(); };
const r = {
  inst: click([going("n-0000000a", 3)]),
  asking: click([node("n-0000000a", { state: "check", running: true })], { step: "fp", host: "192.0.2.a" }),
  del: click([node("n-0000000b", { deleting: true })]) };
fresh(); set([node("n-0000000c", { state: "purging", running: true })]);
r.stuck = ((nodes) => { set(nodes); opened.length = 0; ndHdrClick(ndHdrNode(false)); return opened.slice(); })([node("n-0000000c", { state: "stuck", text: "не убрано: нода не ответила", ring: { stage: 5, part: 1, error: true, fact: "" } })]);
fresh(); set([node("n-0000000d", { deleting: true })]);
r.gone = ((nodes) => { set(nodes); opened.length = 0; ndHdrClick(ndHdrNode(false)); return opened.slice(); })([]);
console.log(JSON.stringify(r));
"""))
        self.assertEqual(out["inst"], [["add", {"node": "n-0000000a", "host": "192.0.2.a"}]])
        self.assertEqual(out["asking"], [["add", {"resume": True}]])
        self.assertEqual(out["del"], [["win", "n-0000000b"]])
        self.assertEqual(out["stuck"], [["win", "n-0000000c"]])
        self.assertEqual(out["gone"], [["page", "exits"]])

    def test_the_node_window_of_a_node_being_deleted_has_no_actions(self):
        """The node's window opened from the mark (its row's content, ndSub) — a node being deleted (the server's mark or
        this tab's click) offers no «Добавить выход», «Проверить снова», «Удалить ноду», as its row in «Все выходы»."""
        src = "\n".join(jsparts.const(APP, n) if n != "ndSub" else jsparts.function(APP, n)
                        for n in ("ND_PURGE", "ND_DELETING", "ndDeleting", "ndLabelable", "ndCanProbe", "ndWord", "ndWhy", "ndCodeShown", "ND_COMPAT_HEALED", "ndSub"))
        out = run_node(r"""
const t = (k) => k;
const arr = (v) => (Array.isArray(v) ? v : []);
const U = new Proxy({}, { get: (_o, name) => (...args) => ({ u: name, args }) });
const ndBad = (n) => n.state === "stuck", ndCanAdd = () => true;
const ndLive = () => ({ all: 0, live: 0, rows: [] });
%s
const base = { id: "n-0000000a", state: "ready", exits: [], left: [], kept: [], access: "", running: false, halted: false, reachText: "" };
const btns = (n) => { const b = ndSub(n).find((x) => x.u === "btns"); return b ? b.args[0].filter(Boolean).map((x) => x.args[0]) : []; };
const ready = btns(base), marked = btns(Object.assign({}, base, { deleting: true }));
ND_DELETING.add("n-0000000a");
const clicked = btns(base);
ND_PURGE.set("n-0000000b", "192.0.2.b");                  // «Удалить всё с ноды» that failed: the node «не убрано»
const stuck = btns(Object.assign({}, base, { id: "n-0000000b", state: "stuck" }));
console.log(JSON.stringify({ ready, marked, clicked, stuck }));
""" % src)
        self.assertEqual(out["ready"], ["nd.exitAdd", "nd.rename", "nd.tags", "nd.retry", "nd.del"])
        self.assertEqual((out["marked"], out["clicked"]), ([], []))
        self.assertIn("nd.del", out["stuck"])                # REV N5: as the tree's «⋯» menu — delete stays for a stuck node

    def test_a_failure_while_no_tab_was_open(self):
        """REV N3: the tab was closed during the install, the install failed meanwhile — the next page flags it (the
        watched ids are kept in the memory, w); a watched node that finished — «готово»; not watched — nothing."""
        out = run_node(script("""
set([going("n-0000000a", 2, { name: "Варшава" }), going("n-0000000b", 3)]);
const r = { watched: mem().w };
fresh();                                              // the tab closed; a new page later
set([failed("n-0000000a", { name: "Варшава" }), node("n-0000000b"), failed("n-0000000c")]);
r.items = items(); r.store = mem();
console.log(JSON.stringify(r));
"""))
        self.assertEqual(out["watched"], [["n-0000000a", "inst"], ["n-0000000b", "inst"]])
        self.assertEqual([x[:2] for x in out["items"]], [["n-0000000a", "bad"], ["n-0000000b", "done"]])
        self.assertEqual(out["store"], {"w": [], "h": [["n-0000000a", "failed||2|"]], "a": []})

    def test_an_opened_failure_does_not_come_back_from_a_stale_tab(self):
        """REV N2: tab B saw the install and slept through the failure; tab A flagged it and the person opened it — B
        waking up does not flag it again (the opened failure is kept with its signature); a new, other failure of the
        same node after a retry — flagged again."""
        out = run_node(script("""
set([going("n-0000000a", 3, { name: "Варшава" })]);              // tab B: watching
const sig = ndFailSig(failed("n-0000000a"));
STORE["kaskad-node-help"] = JSON.stringify({ w: [], h: [], a: [["n-0000000a", sig]] });   // tab A: flagged, opened
ndMem = null;
set([failed("n-0000000a", { name: "Варшава" })]);                 // tab B wakes up
const r = { stale: items(), store: mem() };
set([going("n-0000000a", 4, { name: "Варшава" })]);              // «Проверить снова»
set([failed("n-0000000a", { name: "Варшава", ring: { stage: 4, part: 0, error: true, fact: "" } })]);
r.again = items(); r.store2 = mem();
fresh(); STORE["kaskad-node-help"] = JSON.stringify({ w: [], h: [], a: [["n-0000000a", "failed||2|"]] });
set([failed("n-0000000a", { state: "stuck", ring: { stage: 5, part: 0, error: true, fact: "" } })]);   // opened, then broke otherwise
r.other = items();
console.log(JSON.stringify(r));
"""))
        self.assertEqual(out["stale"], [])
        self.assertEqual(out["store"], {"w": [], "h": [], "a": [["n-0000000a", "failed||2|"]]})
        self.assertEqual([x[:2] for x in out["again"]], [["n-0000000a", "bad"]])
        self.assertEqual(out["store2"]["h"], [["n-0000000a", "failed||4|"]])
        self.assertEqual([x[:2] for x in out["other"]], [["n-0000000a", "bad"]])

    def test_another_tab_opening_the_failure_clears_the_mark_here(self):
        """REV N7 (mutation M9): the storage event of the memory key — this tab re-reads it and repaints: the failure
        opened in another tab leaves this tab's mark too; another key — nothing."""
        out = run_node(script("""
set([going("n-0000000a", 2, { name: "Варшава" })]); set([failed("n-0000000a", { name: "Варшава" })]);
const r = { before: items().length };
STORE["kaskad-node-help"] = JSON.stringify({ w: [], h: [], a: [["n-0000000a", "failed||2|"]] });   // the other tab
const n0 = refreshes;
HANDLERS.storage({ key: "kaskad-other" });
r.other = [items().length, refreshes - n0];
HANDLERS.storage({ key: "kaskad-node-help" });
r.after = [items().length, refreshes - n0];
console.log(JSON.stringify(r));
"""))
        self.assertEqual(out, {"before": 1, "other": [1, 0], "after": [0, 1]})

    def test_going_and_broken_both_said(self):
        """REV N4: one going, one broken — the red mark says both («1 в работе · 1 нужна помощь»), not only «в работе»."""
        out = run_node(script("""
set([going("n-0000000a", 3), going("n-0000000b", 2)]);
set([going("n-0000000a", 3), failed("n-0000000b")]);
const b = ndHdrNode(false);
console.log(JSON.stringify({ text: b.children[1].text(), cls: b.className }));
"""))
        self.assertEqual(out["text"], "Ноды: 1 в работе · 1 нужна помощь")
        self.assertIn("gx-chip--danger", out["cls"])

    def test_opening_the_node_elsewhere_clears_the_mark(self):
        """Nit 3: the failure opened on «Все выходы» (its row, the tree, the phone's sheet — ndHdrAckId) — the mark goes,
        the failure is kept as opened."""
        out = run_node(script("""
set([going("n-0000000a", 2)]); set([failed("n-0000000a")]);
const r = { before: items().length };
ndHdrAckId("n-0000000a"); ndHdrAckId("n-0000000z");
r.after = items().length; r.store = mem();
console.log(JSON.stringify(r));
"""))
        self.assertEqual((out["before"], out["after"]), (1, 0))
        self.assertEqual(out["store"]["a"], [["n-0000000a", "failed||2|"]])

    def test_poll_off_the_exits_page_only_while_the_mark_has_a_course(self):
        """REV N1: another page polls only while the mark has a course (install with its ring, take, deletion); a node
        «running» without a ring or add session, a stuck node after «Удалить всё с ноды» — no timer there (on «Все
        выходы» — as before); a hidden tab — no request."""
        out = run_node(script("""
const armed = () => timers.filter((x) => x.fn && (x.ms === 3000 || x.ms === 5000)).map((x) => x.ms);
const clear = () => timers.forEach((x) => { x.fn = null; });
const poll = (page, nodes) => { clear(); S.page = page; DATA = { nodes, add: null }; ndPoll(DATA); return armed(); };
ND_PURGE.set("n-0000000c", "192.0.2.c");
const stuck = node("n-0000000c", { state: "stuck", halted: true }), noRing = node("n-0000000d", { state: "installing", running: true });
const r = { ready: poll("people", [node("n-0000000a")]), going: poll("people", [going("n-0000000a", 3)]),
  del: poll("people", [node("n-0000000b", { deleting: true })]), stuck: poll("people", [stuck]), noRing: poll("people", [noRing]),
  exStuck: poll("exits", [stuck]), exNoRing: poll("exits", [noRing]) };
poll("people", [going("n-0000000a", 3)]);
document.hidden = true; timers.filter((x) => x.fn && x.ms === 3000).forEach((x) => { const f = x.fn; x.fn = null; f(); });
r.hiddenLoads = loads.length;
console.log(JSON.stringify(r));
"""))
        self.assertEqual(out, {"ready": [], "going": [3000], "del": [3000], "stuck": [], "noRing": [], "exStuck": [5000],
                               "exNoRing": [3000], "hiddenLoads": 0})

    def test_the_memory_is_read_fresh_and_kept_in_a_private_window(self):
        """The memory is read again before each change (another tab's «открыли» written a moment ago, before its storage
        event came, is not overwritten); a private window (localStorage refuses writes) keeps it in this tab."""
        out = run_node(script("""
set([going("n-0000000a", 2)]); set([failed("n-0000000a")]);
STORE["kaskad-node-help"] = JSON.stringify({ w: [], h: [], a: [["n-0000000a", "failed||2|"]] });   // the other tab, no event yet
set([failed("n-0000000a")]);
const r = { race: [items().length, mem()] };
fresh(); delete STORE["kaskad-node-help"];
localStorage.setItem = () => { throw new Error("QuotaExceededError"); };
set([going("n-0000000b", 2)]); set([failed("n-0000000b")]); set([failed("n-0000000b")]);
r.priv = items().map((x) => x[1]);
console.log(JSON.stringify(r));
"""))
        self.assertEqual(out["race"], [0, {"w": [], "h": [], "a": [["n-0000000a", "failed||2|"]]}])
        self.assertEqual(out["priv"], ["bad"])

    def test_texts_ru_en(self):
        ru, en = i18n("i18n-ru.js"), i18n("i18n-en.js")
        keys = sorted(k for k in ru if k.startswith("nh."))
        self.assertEqual(keys, sorted(k for k in en if k.startswith("nh.")))
        self.assertEqual(ru["nh.one"], "Нода «{name}» · {what}")
        self.assertEqual(en["nh.one"], "Exit node “{name}” · {what}")
        self.assertEqual((ru["nh.help"], en["nh.help"]), ("нужна помощь", "needs attention"))
        for k in keys:
            self.assertNotRegex(en[k], "[А-Яа-яЁё]", k)
            self.assertNotIn("сервер", ru[k], k)
            self.assertNotIn("server", en[k], k)
        self.assertEqual((ru["nh.manyBoth"], en["nh.manyBoth"]), ("Ноды: {n} в работе · {b} нужна помощь", "Exit nodes: {n} in progress · {b} need attention"))
        nru, nen = i18n("pages/nodes-i18n-ru.js"), i18n("pages/nodes-i18n-en.js")
        for k in nru:                                       # the backlog joke «Сервер ставит продукты…» — the exit node does
            self.assertNotRegex(nru[k], r"^Сервер ставит", k)
        self.assertEqual((nru["nw.j3a"], nen["nw.j3a"]), ("Нода выхода ставит продукты — тут лучше не торопить.",
                                                          "The exit node is installing the products — best not to rush it."))
        self.assertEqual((nru["nw.goingNode"], nen["nw.goingNode"]), ("Ставим выходы", "Installing the exits"))
        self.assertIn("nw.nodeGone", nen)


@unittest.skipUnless(shutil.which("node"), "нет node")
class FitTest(unittest.TestCase):
    """REV S1/N6: the real ndHdrFit on a model of the header — the search field grows from 0 into the free room (up to
    340, at least 40), the title shrinks only when the field is at its least; the mark takes the biggest form that keeps
    the title as it is with the ring alone, the field not narrower than 200 (or than it is with the ring) and the header
    within itself; narrower than 1440 — the short form at most. RC-21 5b: the short form («3 из 5», the count of nodes)
    takes the room of the field down to 120 — still a field with its word (find.css), never an icon."""

    def fit(self, cases):
        src = "\n".join([jsparts.const(APP, "ND_HDR_FIELD"), jsparts.const(APP, "ND_HDR_FIELD_MIN"), jsparts.const(APP, "ndHdrFitQ", "let"), jsparts.function(APP, "ndHdrFit"),
                         jsparts.function(APP, "ndHdrCutName")])
        return run_node(r"""
const window = { innerWidth: 1600 };
const ndHdrFitSoon = () => {};
const CHIP = { ring: 40, count: 52, stage: 92, what: 159, full: 432 };      // with the gap before it
let M = null;
function lay(fit) {
  const y = Number(head.dataset.ndYield || 0);                    // the header gave «A A A» (1) and the theme button (2)
  const free = M.room + (y >= 1 ? (M.fz === undefined ? 120 : M.fz) : 0) + (y >= 2 ? 56 : 0) - (b.style.display === "none" ? 0 : CHIP[fit]);
  // the path before the title («Выходы ›»): it shrinks first (the title after it does not — styles.css)
  if (M.fixedField) return { field: 40, title: Math.max(0, Math.min(M.title, free - 40)), over: Math.max(0, 40 + Math.min(M.title, 60) - free),
    crumb: Math.max(0, Math.min(M.path || 0, free - 40 - M.title)) };
  if (free - M.title >= 40) return { field: Math.min(340, free - M.title), title: M.title, over: 0 };
  return { field: 40, title: Math.max(0, free - 40), over: Math.max(0, 40 - free) };
}
let CUT = 0;                                              // the whole line is tried — its name is cut to its room first
const nm = { __full: "Имя", set textContent(v) { CUT += 1; }, get textContent() { return "Имя"; }, clientWidth: 100, scrollWidth: 10 };
const b = { dataset: {}, style: {}, isConnected: true, hidden: false, closest: () => (M.noHead ? null : head), querySelector: (q) => (q === ".kk-ndh__n" ? nm : null) };
const crumb = { getClientRects: () => [1], getBoundingClientRect: () => ({ width: lay(b.dataset.fit).crumb || 0 }) };
const head = { dataset: {}, querySelector: (q) => (q === ".gx-h1" ? h1 : q === ".kk-hfind" ? fld : null), clientWidth: 1000,
  querySelectorAll: (q) => (q === ".gx-crumb" && M.path ? [crumb] : []),
  get scrollWidth() { return 1000 + lay(b.dataset.fit).over; } };
const h1 = { getBoundingClientRect: () => ({ width: lay(b.dataset.fit).title }) };
const fld = { getBoundingClientRect: () => ({ width: lay(b.dataset.fit).field }) };
%s
const out = {};
for (const [name, c] of Object.entries(%s)) {
  M = c; window.innerWidth = c.vw || 1600; b.dataset = { forms: c.forms || "full,what,stage,ring" };
  ndHdrFit(b);
  out[name] = b.dataset.fit + (head.dataset.ndYield ? "+" + head.dataset.ndYield : "");
}
out.cut = CUT > 0;
console.log(JSON.stringify(out));
""" % (src, json.dumps(cases)))

    def test_the_form_by_the_room(self):
        out = self.fit({
            "wide": {"room": 1400, "title": 366},                         # everything fits: the whole line
            "field_first": {"room": 900, "title": 366},                   # the whole line would squeeze the field below 200
            "people_1440": {"room": 640, "title": 366},                   # «3 из 5» leaves the field 182 (≥ 120): it shows
            "stage_keeps_a_field": {"room": 568, "title": 366},           # «3 из 5» would leave 110: the ring (the title gives way)
            "many_short": {"room": 298, "title": 96, "forms": "full,count"},   # the count at a field of 150 (was +1)
            "ring_needs_room": {"room": 430, "title": 366},               # even the ring cuts: the ring, nothing else hides
            "ring_needs_more": {"room": 380, "title": 366, "fz": 0},      # under 900 (no «A A A»): the ring, the theme stays
            "icon_field": {"room": 400, "title": 96, "fixedField": True, "vw": 1024},   # the field is an icon anyway
            # HUNT-design D-1: «3 из 5» would cut the path «Выходы ›» (150 → 102) — the ring keeps it whole
            "path_kept": {"room": 330, "title": 96, "path": 150, "fixedField": True, "vw": 1024},
            "narrow_room": {"room": 2000, "title": 96, "vw": 1280},       # REV N6: under 1440 — «3 из 5» at most
            "narrow_del": {"room": 2000, "title": 96, "vw": 1280, "forms": "full,what,ring"},
            "many_wide": {"room": 1400, "title": 96, "forms": "full,count"},
            "many_narrow": {"room": 2000, "title": 96, "vw": 1100, "forms": "full,count"},
            "phone": {"room": 300, "title": 96, "forms": "count", "noHead": True}})     # the phone's line: no header to fit
        self.assertTrue(out.pop("cut"))                      # nit 1: the name is cut by hand when the whole line is tried
        # HUNT-design D-3 (15.11): the ring that does not fit takes nothing from the buttons right of the search («A A A»,
        # the theme stay — one header in all sections); the title gives way itself (headFit: no host, two lines)
        self.assertEqual(out, {"wide": "full", "field_first": "what", "people_1440": "stage", "ring_needs_room": "ring",
                               "stage_keeps_a_field": "ring", "many_short": "count",
                               "ring_needs_more": "ring",
                               "icon_field": "stage", "path_kept": "ring", "narrow_room": "stage", "narrow_del": "what", "many_wide": "full",
                               "many_narrow": "count", "phone": "count"})

    def test_the_header_title_is_whole(self):
        """HUNT-design D-1/D-3 (15.11): the real headFit on a model header. The search and the buttons right of it do not
        move; the title gets its room in order: the mark of the node (ndHdrFit — down to the ring), the host name before
        the title (whole or not at all: data-hfit «c»), two smaller lines («2»; the mark refitted by «the title is
        whole»), the path above it («p»), the mark itself («n»: it never cuts a title whole without it — REV-NODE-HDR
        S1). The host and the path are whole or not at all — a cut one goes even when the title is whole; two lines and
        the mark give way only for the title. Nothing is cut — nothing given way."""
        src = "\n".join([jsparts.function(APP, "headFit"), "let headRo = null;"])
        out = run_node(r"""
const window = {};
const ndHdrFitSoon = () => {};
let M = null, CALLS = [];
const ndHdrFit = (b, whole) => CALLS.push(whole ? "whole" : "fit");
const hf = () => (head.dataset.hfit || "").split(" ");
const over = () => M.need - (hf().includes("c") ? M.host : 0) - (hf().includes("p") ? M.path : 0) - (hf().includes("n") ? M.mark : 0);
const two = () => hf().includes("2");
const box = { clientWidth: 100, get scrollWidth() { return M.boxOver && !hf().includes("p") ? 120 : 100; } };   // the title's block
const h1 = { getClientRects: () => [1], parentElement: box,
  get clientWidth() { return 100; }, get scrollWidth() { return two() ? 100 : 100 + Math.max(0, over()); },
  get clientHeight() { return 40; }, get scrollHeight() { return two() && over() > M.two ? 60 : 40; } };
const host = { getClientRects: () => (hf().includes("c") ? [] : [1]), get clientWidth() { return M.hostRoom; }, scrollWidth: 90 };
const path = { getClientRects: () => (hf().includes("p") ? [] : [1]), children: [{ clientWidth: 40, get scrollWidth() { return M.pathCut ? 90 : 40; } }] };
const b = { hidden: false };
const head = { isConnected: true, hidden: false, dataset: {}, classList: { contains: (c) => c === "gx-head" },
  querySelector: (q) => (q === ".gx-h1" ? h1 : q === "#crumbHost" ? (M.noHost ? null : host) : q === "#ndHdr" ? (M.noMark ? null : b)
    : q === ".gx-crumb--path" ? (M.noPath ? null : path) : null) };
%s
const out = {};
for (const [name, c] of Object.entries(%s)) {
  M = Object.assign({ need: 0, host: 90, two: 80, path: 60, mark: 40, hostRoom: 90 }, c); CALLS = []; head.dataset = { hfit: "stale" };
  headFit(head);
  out[name] = (head.dataset.hfit || "-") + " " + CALLS.join(",");
}
console.log(JSON.stringify(out));
""" % (src, json.dumps({
            "fits": {},                                                    # whole as it is: nothing given way
            "host_cut": {"hostRoom": 60},                                  # «203.0.113…»: the host goes, the title stays
            "host_frees": {"need": 50},                                    # the title needs 50: the host's 90 is enough
            "two_lines": {"need": 120},                                    # more than the host: two lines, mark by «whole»
            "path": {"need": 200},                                         # two lines are not enough: the path goes
            "mark_last": {"need": 260},                                    # and the ring of the mark — the last
            "no_path": {"need": 200, "noPath": True},                      # no path: the mark right after two lines
            "no_host": {"need": 50, "noHost": True},                       # menu «Ряд» (no host): two lines at once
            "no_mark": {"need": 50, "noMark": True},                       # no node going: the same without the mark
            "path_cut": {"pathCut": True, "noHost": True},                 # «Вых… ›»: the path goes, the title one line
            "one_line_again": {"need": 140, "two": 30},                    # two lines were not enough, the path went —
                                                                           # one line is enough now: back to one line
            "long_word": {"boxOver": True},                                # whole in its box, but its longest word
                                                                           # sticks out of the block (min-width): cut
            "still_cut": {"need": 900}})))                                 # all given way (… and the tooltip)
        self.assertEqual(out, {"fits": "- fit", "host_cut": "c fit,fit", "host_frees": "c fit,fit",
                               "two_lines": "c 2 fit,fit,whole", "path": "c 2 p fit,fit,whole,whole,fit,whole",
                               "mark_last": "c 2 p n fit,fit,whole,whole", "no_path": "c 2 n fit,fit,whole",
                               "no_host": "2 fit,whole", "no_mark": "c ", "path_cut": "p fit,fit",
                               "one_line_again": "c p fit,fit,whole,whole,fit", "long_word": "c p fit,fit,whole,whole,fit",
                               "still_cut": "c 2 p n fit,fit,whole,whole"})

    def test_the_name_is_cut_without_a_gap(self):
        """Nit 1: the name is cut by hand to the room it has, «…» right after the last letter (no space, no gap before
        the closing quote); a name that fits stays whole; a later fit starts from the whole name again."""
        src = jsparts.function(APP, "ndHdrCutName")
        out = run_node(r"""
%s
const span = (full, room) => ({ __full: full, textContent: "", clientWidth: room, get scrollWidth() { return Array.from(this.textContent).length * 8; } });
const cut = (full, room) => { const s = span(full, room); ndHdrCutName({ querySelector: () => s }); return s.textContent; };
const s2 = span("Франкфурт-на-Майне · резерв 02", 100); const b2 = { querySelector: () => s2 };
ndHdrCutName(b2); const first = s2.textContent; s2.clientWidth = 1000; ndHdrCutName(b2);
console.log(JSON.stringify({ long: cut("Франкфурт-на-Майне · резерв 02", 100), space: cut("Москва основная", 64), fits: cut("Рига", 100),
  first, again: s2.textContent }));
""" % src)
        self.assertEqual(out["long"], "Франкфурт-н…")
        self.assertEqual(out["space"], "Москва…")
        self.assertEqual(out["fits"], "Рига")
        self.assertEqual((out["first"], out["again"]), ("Франкфурт-н…", "Франкфурт-на-Майне · резерв 02"))


WIN_STUBS = """
const arr = (v) => (Array.isArray(v) ? v : []);
const isObj = (v) => v !== null && typeof v === "object" && !Array.isArray(v);
const t = (k, v) => k + (v ? JSON.stringify(v) : "");
const H = { tn: (k, n) => k + ":" + n, exits: () => [], fmtDur: (s) => s + "s", groups: () => [], loadExits: () => Promise.resolve() };
const U = { chip: (text, tone) => ({ chip: text, tone }), list: (items) => ({ list: items }), p: (x) => ({ p: x }),
  al: (k, a, b) => ({ al: [k, a, b] }), btn: (l) => ({ btn: l }), kv: (x) => ({ kv: x }) };
const el = (tag, a, ...kids) => ({ tag, a, kids });
const lab = (text) => ({ lab: text });
const ringEl = (r) => ({ ring: r });
const change = () => {}, cancel = () => {}, showAccess = () => {};
let LIST = { nodes: [] };
const N = { list: () => Promise.resolve(LIST), retry: () => Promise.resolve() };
let drawn = 0;
const draw = () => { drawn += 1; };
"""


def win_parts():
    src = read("pages/nodes.js")
    c = lambda n: jsparts.const(src, n)
    f = lambda n: jsparts.function(src, n)
    return "\n".join([c("FINAL"), c("JOKES"), c("TITLE"), c("CMD"), c("PICKS"), c("lastLine"), c("codeOf"), c("refusal"), c("NODE_SETTLE_MS"),
                      c("xState"), f("exitsOf"), c("settled"), c("stillChecking"), f("ringOf"), f("nExits"), c("famsOf"), c("takingOf"), f("step3"), f("pollNode")])


@unittest.skipUnless(shutil.which("node"), "нет node")
class NodeWindowFromTheMarkTest(unittest.TestCase):

    def test_the_window_opens_on_the_nodes_stage(self):
        """pages/nodes.js {node}: no choice known — the head «Ставим выходы» (not «Ставим 1 выход» from a default choice),
        «Берём выходы» for a take; the ring of the record; a node gone — «Этой ноды выхода больше нет», no endless poll."""
        out = run_node(WIN_STUBS + win_parts() + """
const W = { byNode: true, went: true, seq: 1, at: 0, err: "", d: { box: { isConnected: true } }, st: { step: "started", node: "n-0000000a" },
  choice: { products: ["goamnezia"], take: null, families: null, addr6: "" } };
(async () => {
  LIST = { nodes: [{ id: "n-0000000a", step: "wait", state: "installing", running: true, exits: [], products: [], ring: { stage: 3, stage_part: 0.5, error: false, fact: "шаг", since: 1 } }] };
  const p = pollNode(W); await new Promise((r) => setImmediate(r));
  const body = []; step3(W, body);
  W.node.step = "take"; const body2 = []; step3(W, body2);
  W.seq = 2; W.seq = 1;
  LIST = { nodes: [] };
  const W2 = Object.assign({}, W, { node: null, st: { step: "started", node: "n-0000000a" } });
  await pollNode(W2);
  const body3 = []; const foot3 = step3(W2, body3);
  console.log(JSON.stringify({ head: body[0], ring: body[1], take: body2[0], lost: W2.st, bad: body3[2], foot: foot3 }));
  process.exit(0);
})();
""")
        self.assertEqual(out["head"], {"lab": "nw.goingNode"})
        self.assertEqual(out["ring"]["ring"]["stage"], 3)
        self.assertEqual(out["take"], {"lab": "nw.goingTake"})
        self.assertEqual(out["lost"]["step"], "lost")
        self.assertEqual(out["lost"]["text"], "nw.nodeGone")
        self.assertEqual(out["bad"]["al"][1], "nw.nodeGone")
        self.assertEqual(out["foot"], [{"btn": "c.close"}])      # nit 2: no «Назад» into an empty add window

    def test_open_takes_only_a_node_id(self):
        """open(host, {node}) — only an id of a node (n-xxxxxxxx); the address is the subtitle; the add window's own
        resets (fresh) clear the mode."""
        src = read("pages/nodes.js")
        self.assertIn('typeof o.node === "string" && /^n-[0-9a-f]{8}$/.test(o.node)', src)
        self.assertIn("byNode: false", jsparts.const(src, "fresh"))
        self.assertIn("openNodeAdd({ node: n.id, host: n.host })", APP)


class ServerAndPollTest(unittest.TestCase):

    def test_the_hub_says_nodes_when_nodes_json_changes(self):
        """REV N7: a node added, installing or deleted elsewhere (another tab, the CLI, the bot) changes nodes.json — the
        real sse.Hub gives the part «nodes» to the streams."""
        from kaskad.gw.nodes import store
        from kaskad.panel import sse
        base = tempfile.mkdtemp(prefix="kn-hub-")
        self.addCleanup(shutil.rmtree, base, True)
        with mock.patch.dict(os.environ, {"KASKAD_ROOT": base + "/g"}):
            hub = sse.Hub()
            hub.check()
            path = store.nodes_file()
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w") as f:
                f.write('{"nodes": []}')
            hub.check()
            self.assertIn("nodes", hub.parts_since(0))

    @unittest.skipUnless(shutil.which("node"), "нет node")
    def test_the_part_nodes_reloads_nodes_on_any_page(self):
        """REV N7: the SSE part «nodes» (PART_RES) on a page without nodes of its own — reloadPage reads «nodes»; the
        part of another resource does not."""
        src = "\n".join([jsparts.const(APP, "PART_RES"), jsparts.function(APP, "reloadPage")])
        out = run_node(r"""
const authGate = null, S = { page: "people" }, PAGES = { people: { res: ["people", "ugroups"] }, exits: { res: ["exits", "nodes"] } };
const got = [];
const loadAll = (keys, o) => got.push(keys);
%s
const part = (p) => reloadPage(new Set([].concat(...p.map((x) => PART_RES[x]))));
part(["nodes"]); S.page = "exits"; part(["nodes"]); S.page = "people"; part(["pool"]); reloadPage();
console.log(JSON.stringify(got));
""" % src)
        self.assertEqual(out, [["nodes"], ["nodes"], ["people", "overview"], ["people", "ugroups", "overview", "pending", "nodes"]])

    def test_the_page_start_and_the_menu_tip(self):
        """Plumbing read from the source (the functions are too big to run here; the browser checks cover them): the
        page's start reads «nodes» once; the list of nodes reacts after each answer; a menu item's tooltip."""
        self.assertIn('loadQuiet("nodes", { auto: true });', jsparts.function(APP, "start"))
        self.assertIn("after: (d) => { ndPurgeSeen(d); ndPoll(d); ndHdrSync(d); } });", APP)
        self.assertIn("title: it.tip || null }", jsparts.function(APP, "openMenu"))


if __name__ == "__main__":
    unittest.main()
