"""Stand round 16 (k3/stand/logs/T-exit-node-key-2026-11-11.md, «Round 16»): the findings of the panel and the push — the
real pieces of the scripts (tests/jsparts) run in node with the components stubbed, the server's words in Python.

Н-128 the window head «Ставим 4 выхода» keeps the plan while the exits come one by one (never «Ставим 1 выход»)
Н-129 a level row and the layout chips name the node of a node's exit («AmneziaWG 2.0 · Нода · IPv6»), stream mode — no address
Н-130 phone: a node installing without exits in the pool is a row «ставится · N из 5»; the header chip shows «3 из 5» when it fits
Н-131 «Вернуть как было» stays a line of «Расстановка выходов» until the group's levels or template change, or the page is left
Н-132 «Вернуть как было» answers at once («Возвращаю…», the button busy)
Н-133 a template that left exits out of the levels says so on the group, not only in its preview
Н-134 an own template changed after «Применить» — the group says its levels follow the former version (this tab)
Н-135 the name fields of the layout editor count «n из 40»
Н-136 the push of a level switch names the level («IPv6 · AWG 2.0», «Уровень 1»), never its id «t1»
Н-137 the main menu to «Выходы» from «Группы»: the page heading follows the part of the new address
Н-138 a refusal shown by the add window of this tab does not light «нужна помощь» for the same node"""

import os
import shutil
import unittest

from tests import jsparts
from tests.test_r14_nodes_ui import APP_STUBS, WIN_STUBS, app_parts, i18n, read, run_node, win_parts

HAS_NODE = bool(shutil.which("node"))
EG = "pages/exits-groups.js"


def eg(*names):
    src = read(EG)
    return "\n".join(jsparts.const(src, n) if k == "c" else jsparts.function(src, n) for k, n in names)


class FailoverWordsTest(unittest.TestCase):
    """Н-136: ``exit_failover`` of a foreign group — the owner's name of the level (``to_label``), a level without a name
    «Уровень N» (``to_n``, its place); an event of an earlier version — its exits by name, else the id as it was."""

    def said(self, args, lang="ru"):
        from kaskad.gw import live
        return live.event_text({"kind": "exit_failover", "key": "gw_live.event.exit_failover", "args": args, "group": "main"}, lang)

    def test_the_level_by_its_name_or_place(self):
        named = self.said({"group": "main", "to_tier": "t1", "back": True, "moved": 1, "to_label": "IPv6 · AWG 2.0", "to_n": 1})
        self.assertIn("«IPv6 · AWG 2.0»", named)
        self.assertNotIn("t1", named)
        plain = self.said({"group": "main", "to_tier": "t2", "from_tier": "t1", "moved": 2, "to_label": "", "from_label": "",
                           "to_n": 2, "from_n": 1})
        self.assertIn("«Уровень 1»", plain)
        self.assertIn("«Уровень 2»", plain)
        en = self.said({"group": "main", "to_tier": "t2", "moved": 0, "back": True, "to_label": "", "to_n": 2}, "en")
        self.assertIn("Level 2", en)
        self.assertNotIn("t2", en)
        old = self.said({"group": "main", "to_tier": "t3", "back": True, "moved": 0})
        self.assertIn("«t3»", old)                      # an event of 3.3.7.20: the value as it was, nothing invented

    def test_assign_gives_the_place(self):
        from kaskad.gw import assign
        tiers = [{"id": "t4", "name": "", "exits": ["e1"]}, {"id": "t1", "name": "IPv4", "exits": ["e2"]}]
        self.assertEqual(assign._tier_said(tiers, "t1", "to_"), {"to_label": "IPv4", "to_exits": ["e2"], "to_n": 2})
        self.assertEqual(assign._tier_said(tiers, "t9", "from_"), {"from_label": "", "from_exits": []})

    def test_a_merged_push_says_the_last_level(self):
        """REV-R16 D (M14): two level switches of one group within a minute — one push; its level is that of the last
        one, «Уровень 3» of a level without a name (``to_n`` goes with ``to_tier`` into the merged push)."""
        from unittest import mock
        from kaskad.gw import live
        L = live.Live()
        L._loaded = True
        clock = [100000.0, 1790000000.0]
        with mock.patch.object(live, "_mono", lambda: clock[0]), mock.patch.object(live, "_now", lambda: clock[1]):
            for t, to, n in ((0, "t2", 2), (20, "t3", 3)):
                clock[0], clock[1] = 100000.0 + t, 1790000000.0 + t
                L.publish([{"kind": "exit_failover", "group": "main", "from_tier": "t1", "to_tier": to, "moved": 1, "back": False,
                            "from_label": "", "to_label": "", "from_n": 1, "to_n": n, "from_exits": [], "to_exits": []}],
                          {}, {"main": "M"}, {"exits": {}}, clock[1])
            clock[0], clock[1] = 100000.0 + 70, 1790000000.0 + 70
            L.publish([], {}, {}, {"exits": {}}, clock[1])
        evs = [e for e in L.events if e["kind"] == "exit_failover"]
        self.assertEqual(len(evs), 1)
        self.assertEqual(evs[0]["args"]["moved"], 2)
        self.assertIn("«Уровень 3»", live.event_text(evs[0], "ru"))
        self.assertNotIn("t3", live.event_text(evs[0], "ru"))

    def test_catalogs(self):
        import json
        for lang, want in (("ru", "Уровень {n}"), ("en", "Level {n}")):
            path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "lib", "kaskad", "i18n",
                                "catalog", lang, "gw_live.json")
            with open(path, encoding="utf-8") as f:
                self.assertEqual(json.load(f)["gw_live.tier_n"], want)


@unittest.skipUnless(HAS_NODE, "no node")
class GroupsPageTest(unittest.TestCase):
    STUB = """
const window = { KaskadStream: { on: false, looks: (s) => /\\d+\\.\\d+\\.\\d+\\.\\d+|::/.test(String(s)) } };
const K = { R: {} };
const t = (k, v) => k + (v ? JSON.stringify(v) : "");
"""

    def test_h129_the_node_of_an_exit(self):
        out = run_node(self.STUB + eg(("c", "rows"), ("c", "rowOf"), ("c", "nodeWhere"), ("c", "exitName"), ("c", "KS"), ("c", "SM"),
                                      ("c", "ipWord"), ("c", "exitWhere"), ("c", "exitTag")) + """
const ex = (id, node, ip, addr) => ({ id, name: "AmneziaWG 2.0 · " + addr, nameShort: "AmneziaWG 2.0", node, ip, addr });
K.R.exits = { loaded: true, data: { rows: [
  ex("a1", { id: "n-1", name: "Хельсинки", host: "192.0.2.10" }, "v6", "[2001:db8::10]:51820"),
  ex("b1", { id: "n-2", name: "192.0.2.20", host: "192.0.2.20" }, "v6", "[2001:db8::20]:51820"),
  { id: "own", name: "Мой ключ", nameShort: "Мой ключ", node: null, ip: "v4", addr: "198.51.100.1:443" },
  ex("c1", { id: "n-3", name: "198.51.100.7", host: "198.51.100.7" }, "v4", "198.51.100.7:443")] } };
const tags = () => ["a1", "b1", "own", "c1", "zz"].map(exitTag);
const plain = tags(), where = ["a1", "b1", "own"].map((id) => exitWhere(rowOf(id)));
window.KaskadStream.on = true;
const sm = tags();
K.R.exits.data.rows[0].node.name = "10.0.0.1";                      // a name that looks like an address — not in stream mode
const smAddrName = exitTag("a1");
console.log(JSON.stringify({ plain, where, sm, smAddrName }));
""")
        # two nodes' AWG exits of one level are told apart: the named node by its name and family, the unnamed by the address
        self.assertEqual(out["plain"], ["AmneziaWG 2.0 · Хельсинки · IPv6", "AmneziaWG 2.0 · [2001:db8::20]:51820", "Мой ключ",
                                        "AmneziaWG 2.0 · 198.51.100.7:443", "zz"])
        self.assertEqual(out["where"], [["Хельсинки", "IPv6"], ["[2001:db8::20]:51820"], []])
        # stream mode: no address anywhere — the family word; a node name stays (it is the person's word, not an address)
        self.assertEqual(out["sm"], ["AmneziaWG 2.0 · Хельсинки · IPv6", "AmneziaWG 2.0 · IPv6", "Мой ключ", "AmneziaWG 2.0 · IPv4", "zz"])
        self.assertEqual(out["smAddrName"], "AmneziaWG 2.0 · IPv6")
        src = read(EG)
        for c in ("layChip", "layNames"):
            self.assertIn("exitTag", jsparts.const(src, c), c)
        # the level row (compact table, owner 13.11): where the exit is — the «Нода» column (nodeCell), not once more
        # under the bold short name (that line is the kind only); behaviour — test_lay2_levels_ui.LevelsTableTest
        tb = jsparts.function(src, "tiersBlock")
        self.assertIn("nodeCell(r)", tb)
        line = tb[tb.index("const kd = r ? kindText(r)"):]
        self.assertNotIn("exitWhere", line[:line.index(".join(")])

    UNDO = """
const el = (tag, a, ...kids) => ({ tag, a, kids: kids.flat().filter((x) => x !== null && x !== undefined) });
const U = { btn: (label, kind, on) => ({ label, kind, on, attrs: {}, setAttribute(k, v) { this.attrs[k] = v; }, disabled: false }) };
let GROUP = { id: "main", tiers: [{ id: "t1", exits: ["e1"] }], layout: { id: "v4-only" } };
const groupOf = () => GROUP;
let RENDERS = 0;
const renderAll = () => { RENDERS += 1; };
const TOASTS = [];
"""

    def leave_fn(self):
        """The ``leave()`` of the part (a method of its object literal) as a function of its own, the real body."""
        src = read(EG)
        i = src.index("    leave() { cardsBox = null;")
        b = src.index("{", i)
        return "function leave() " + src[b:jsparts.close_of(src, b) + 1] + "\n"

    def test_h131_the_undo_line_lives_while_the_levels_are_the_same(self):
        """Н-131 and REV-R16 C, E: «Вернуть как было» is in the line of the template (one line, not two) while the levels
        are what «Применить» made — a new exit, a renamed level, another method or weight drop it (the server keeps the
        template then, and the undo would silently put the former settings back); leaving the page drops it too, except
        an undo still going."""
        out = run_node(self.STUB + self.UNDO + "let cardsBox = 1, ruBox = 1, ruCardsBox = 1; const SQ = { timer: null, seq: 0, off: null };\n"
                       + eg(("c", "layShape"), ("c", "LAY_UNDO"), ("c", "LAY_STALE"), ("c", "LAY_KEYS"), ("c", "layNow"), ("c", "layRev"), ("f", "laySnap"), ("f", "layUndoOf"), ("f", "layNote"))
                       + self.leave_fn() + """
const line = () => { const p = layNote("main", "NOTE", false); return p.kids.length ? [p.kids[0].a.text, p.kids[1].label, p.kids[1].disabled, p.a["data-eg-lay-undo"]] : [p.a.text]; };
const before = { tiers: [], layout: null };
const T0 = { id: "main", tiers: [{ id: "t1", name: "IPv4 · AWG 2.0", method: "best_rtt", weights: {}, exits: ["e1"] }], layout: { id: "v4-only" } };
const arm = () => { GROUP = JSON.parse(JSON.stringify(T0)); LAY_UNDO.main = { before, name: "Только IPv4", after: null, busy: false }; };
arm();
const unread = line();                                                // not re-read yet: the toast has it
LAY_UNDO.main.after = layNow(GROUP);
const shown = line();
GROUP = JSON.parse(JSON.stringify(T0));                               // the same levels read again — the line stays
const same = line();
LAY_UNDO.main.busy = true;
const busy = line();
LAY_UNDO.main.busy = false;
const dis = layNote("main", "NOTE", true).kids[1].disabled;          // unsaved edits of the group: like the cards
const drops = {};
for (const [k, edit] of [["exit", (g) => g.tiers[0].exits.push("e2")], ["rename", (g) => { g.tiers[0].name = "Мой"; }],
  ["method", (g) => { g.tiers[0].method = "even"; }], ["weights", (g) => { g.tiers[0].weights = { e1: 3 }; }]]) {
  arm(); LAY_UNDO.main.after = layNow(GROUP); edit(GROUP);
  drops[k] = [line(), "main" in LAY_UNDO];
}
arm(); LAY_UNDO.main.after = layNow(GROUP);
LAY_UNDO.g2 = { before, name: "x", after: "s", busy: true };          // an undo still going
leave();
console.log(JSON.stringify({ unread, shown, same, busy, dis, drops, left: Object.keys(LAY_UNDO) }));
""")
        self.assertEqual(out["unread"], ["NOTE"])
        self.assertEqual(out["shown"], ["NOTE ", "ep.lay.undo", False, "main"])
        self.assertEqual(out["same"], out["shown"])
        self.assertEqual(out["busy"], ["NOTE ", "ep.lay.undoing", True, "main"])
        self.assertTrue(out["dis"])
        for k in ("exit", "rename", "method", "weights"):
            self.assertEqual(out["drops"][k], [["NOTE"], False], k)
        self.assertEqual(out["left"], ["g2"])

    def test_h132_undo_answers_at_once(self):
        out = run_node(self.STUB + self.UNDO + eg(("c", "layShape"), ("c", "LAY_UNDO"), ("c", "LAY_STALE"), ("c", "LAY_KEYS"), ("c", "layNow"), ("c", "layRev"), ("f", "laySnap"), ("f", "layoutUndo")) + """
K.toast = (title, desc, kind) => TOASTS.push([title, kind]);
K.API = { groups: { layout: () => new Promise(() => {}) } };        // the server answers in seconds — here never
const readRev = () => 1, reread = () => Promise.resolve(), unsavedWhy = () => "";
const before = { tiers: [], layout: { id: "v6-first" } };
LAY_UNDO.main = { before, name: "x", after: layNow(GROUP), busy: false };   // REV-R17 N3: the levels are those of «Применить»
layoutUndo("main", before);
const first = [TOASTS.slice(), LAY_UNDO.main.busy, RENDERS];
layoutUndo("main", before);                                          // a second click while the first goes — nothing
console.log(JSON.stringify({ first, again: TOASTS.length }));
""")
        self.assertEqual(out["first"], [[["ep.lay.undoing", "info"]], True, 1])
        self.assertEqual(out["again"], 1)

    def test_h133_h134_lines_of_the_layout_block(self):
        out = run_node(self.STUB + self.UNDO + eg(("c", "layShape"), ("c", "LAY_UNDO"), ("c", "LAY_STALE"), ("c", "LAY_KEYS"), ("c", "layNow"), ("c", "layRev"), ("f", "laySnap"), ("f", "layUndoOf"),
                                                   ("f", "layNote"), ("f", "layoutBlock")) + """
U.radio = () => ({ classList: { add() {} }, setAttribute() {}, children: [] });
U.chip = (x) => ({ chip: x });
const sub = () => ({ sub: 1 }), unsavedWhy = () => "", pol = () => ({ layouts_max: 12 }), MAX_TIERS = 10;
const layoutsAll = () => [{ id: "v4-only", name: "Только IPv4", rules: [] }, { id: "l-1", name: "Мой", rules: [], own: true }];
const laySchema = () => "", layName = (id) => (layoutsAll().find((x) => x.id === id) || {}).name;
const layNames = (ids) => ids.join(", ");
const forms = {};
const hints = (lay) => {
  forms.main = { base: { layout: lay }, draft: { layout: lay } };
  const texts = [];
  const walk = (n) => { if (!n || typeof n !== "object") return; if (Array.isArray(n)) { n.forEach(walk); return; } if (n.a && n.a.text) texts.push(n.a.text); (n.kids || []).forEach(walk); };
  walk(layoutBlock("main"));
  return texts.filter((x) => /ep\\.lay\\.(outNow|stale|ownOut)/.test(x));
};
const out4 = hints({ id: "v4-only", out: ["e6a", "e6b", "e6c"] });
const fb = hints({ id: "v4-only", out: ["e6a"], fallback: true });   // fallback: they stand on «Остальные» — its own line
const own = hints({ id: null, out: ["e6a"] });
LAY_STALE.add("main|l-1");
const stale = hints({ id: "l-1", out: [] });
console.log(JSON.stringify({ out4, fb, own, stale }));
""")
        self.assertEqual(out["out4"], ['ep.lay.outNow{"list":"e6a, e6b, e6c"}'])
        self.assertEqual(out["fb"], [])
        self.assertEqual(out["own"], ['ep.lay.ownOut{"n":1}'])
        self.assertEqual(out["stale"], ['ep.lay.stale{"name":"Мой"}'])
        # Н-134: the editor marks the groups of a template whose rules changed; «Применить» in the group clears it
        src = read(EG)
        self.assertIn("LAY_STALE.add(g + \"|\" + x.id)", jsparts.function(src, "layoutEditor"))
        self.assertIn("LAY_STALE.delete(gid + \"|\" + lid)", jsparts.function(src, "layoutPreview"))

    def test_h135_the_name_counter(self):
        out = run_node(self.STUB + eg(("f", "nameField")) + """
const hint = { textContent: "", attrs: {}, setAttribute(k, v) { this.attrs[k] = v; } };
const el = (tag, a) => ({ tag, a, textContent: "" });
const U = { field: (label, inp, o) => ({ label, o, _hint: hint, kids: [], append(x) { this.kids.push(x); } }) };
const ls = [];
const inp = { value: "Мой порядок", addEventListener: (ev, fn) => ls.push(fn) };
const f = nameField("ep.lay.name", inp, 40, { opt: "x" });
const say = f.kids[0];
const a = [hint.textContent, say.textContent];
inp.value = "О".repeat(35); ls.forEach((fn) => fn());
const near = say.textContent;
inp.value = "О".repeat(40); ls.forEach((fn) => fn());
console.log(JSON.stringify({ a, near, b: hint.textContent, said: say.textContent, live: say.a["aria-live"], hintLive: hint.attrs["aria-live"] || null, opt: f.o.opt }));
""")
        # the visible counter on every key; the reader hears it only near the limit (the last 5), not on every key
        self.assertEqual(out, {"a": ['kit.nameCount{"n":11,"max":40}', ""], "near": 'kit.nameCount{"n":35,"max":40}',
                               "b": 'kit.nameCount{"n":40,"max":40}', "said": 'kit.nameCount{"n":40,"max":40}', "live": "polite",
                               "hintLive": None, "opt": "x"})
        src = read(EG)
        ed = jsparts.function(src, "layoutEditor")
        self.assertIn('nameField(t("ep.lay.name"), nameIn, 40)', ed)
        self.assertIn('nameField(t("ep.lay.ruleName"), nm, 40', ed)

    def test_texts_ru_en(self):
        for lang in ("ru", "en"):
            d = i18n("pages/exits-groups-i18n-%s.js" % lang)
            for k in ("ep.lay.undoing", "ep.lay.outNow", "ep.lay.stale"):
                self.assertTrue(d.get(k), (lang, k))
            self.assertIn("{name}", d["ep.lay.stale"])
            self.assertIn("{list}", d["ep.lay.outNow"])


@unittest.skipUnless(HAS_NODE, "no node")
class NodeWindowTest(unittest.TestCase):

    def test_h128_the_head_keeps_the_plan(self):
        out = run_node(WIN_STUBS + win_parts() + """
H.tn = (k, n) => k + ":" + n;
const W = (exits) => ({ st: { step: "started", node: "n-1", facts: { v6: ["2001:db8::1"] } }, node: { id: "n-1", step: "exits", exits, products: [] },
  choice: { take: false, products: ["goamnezia", "govless"], families: null, addr6: "" }, at: Date.now(), d: { close() {}, box: { isConnected: true } }, err: "", seq: 1 });
const head = (w) => { const body = []; step3(w, body); return body[0].lab; };
const one = head(W([{ id: "e1", name: "a" }])), none = head(W([])), five = head(W([1, 2, 3, 4, 5].map((i) => ({ id: "e" + i, name: "x" }))));
console.log(JSON.stringify({ one, none, five }));
""")
        self.assertEqual(out, {"one": "nw.going:4", "none": "nw.going:4", "five": "nw.going:5"})


    def test_h128_the_window_from_the_chip_keeps_the_plan(self):
        """REV-R16 E: the window opened from the header mark (byNode) knows no choice — the plan of the node's task
        (``plan`` of GET /api/gw/nodes); a task of before (no plan) — by the exits, as before."""
        out = run_node(WIN_STUBS + win_parts() + """
H.tn = (k, n) => k + ":" + n;
const W = (exits, plan) => ({ byNode: true, st: { step: "started", node: "n-1", facts: {} }, node: { id: "n-1", step: "exits", exits, products: [], plan },
  choice: { take: false, products: ["goamnezia"], families: null, addr6: "" }, at: Date.now(), d: { close() {}, box: { isConnected: true } }, err: "", seq: 1 });
const head = (w) => { const body = []; step3(w, body); return body[0].lab; };
console.log(JSON.stringify([head(W([{ id: "e1", name: "a" }], 4)), head(W([{ id: "e1", name: "a" }], 0)), head(W([], 0))]));
""")
        self.assertEqual(out, ["nw.going:4", "nw.going:1", "nw.goingNode"])
        self.assertIn("plan: Math.max(0, Math.min(99, Math.floor(Number(n.plan) || 0)))", jsparts.function(read("pages/nodes.js"), "pollNode"))

    def test_h128_the_task_keeps_its_plan(self):
        from kaskad.gw.nodes import flow
        from kaskad.panel import nodes
        self.assertEqual([nodes._plan(x) for x in ({"plan": 4}, {"plan": 0}, {}, None, {"plan": True}, {"plan": -1}, {"plan": "4"})],
                         [4, 0, 0, 0, 0, 0, 0])
        import inspect
        # the task's plan itself: tests.test_nodes_flow.EndToEnd.test_lite_v4_v6 (a real add, v4 + v6 → 2)
        self.assertIn('"plan": sum(', inspect.getsource(flow.add))
        self.assertIn("plan=_plan(t)", inspect.getsource(nodes._row))


@unittest.skipUnless(HAS_NODE, "no node")
class PanelTest(unittest.TestCase):

    def test_h137_the_heading_reads_the_new_address(self):
        """setPage («Выходы» of the main menu while «?tab=groups» is open): the address is the section's before the head is
        drawn — the head of «Выходы» reads its part from it («Все выходы»), not from the address of «Группы»."""
        out = run_node(app_parts(("f", "setPage")) + """
const location = { hash: "#exits?tab=groups" };
const history = { replaceState: (a, b, h) => { location.hash = h; } };
const S = { page: "exits" };
const SEEN = [];
let navSeq = 0, hashShown = "#exits?tab=groups";
const KS = null, layerStack = [], PAGES = {}, document = { title: "" };
const secOf = (id) => ({ id }), pageDirty = () => false, pageSection = () => {}, $ = () => null, $$ = () => [];
const renderShell = () => SEEN.push(location.hash), pageTitle = (id) => id, t = (k) => k, buildPage = () => {};
setPage("exits");
console.log(JSON.stringify({ seen: SEEN, hash: location.hash }));
""")
        self.assertEqual(out, {"seen": ["#exits"], "hash": "#exits"})

    def test_h130_the_phone_chip_shows_the_stage_when_it_fits(self):
        out = run_node(app_parts(("f", "ndHdrFit")) + """
const window = { innerWidth: 390 };
let ROOM = 0;                                                         // px the line has to spare
const parts = [0, 1].map(() => ({ getBoundingClientRect: () => ({ width: b.style.display === "none" ? 100 : 100 - Math.max(0, NEED[b.dataset.fit] - ROOM) / 2 }) }));
const NEED = { stage: 40, ring: 0 };
const line = { querySelectorAll: () => parts };
const b = { isConnected: true, hidden: false, style: { display: "" }, dataset: { forms: "stage,ring" }, closest: (s) => (s === ".kk-srv" ? line : null) };
const fit = (room) => { ROOM = room; ndHdrFit(b); return b.dataset.fit; };
console.log(JSON.stringify([fit(60), fit(10)]));
""")
        self.assertEqual(out, ["stage", "ring"])
        src = read("app.js")
        paint = jsparts.function(src, "ndHdrPaint")
        self.assertIn('f === "stage" || f === "ring" || f === "count"', paint)

    PHONE = """
const window = { Kit: { mlist: (rows) => ({ mlist: rows }), mrow: (o) => ({ mrow: o }), msec: (title, list, o) => ({ msec: title, list }), mst: (text, tone) => ({ mst: text, tone }) } };
const blk = (sig, draw) => draw(sig());
const resState = () => "ready", resError = () => "", exRuN = () => 0;
let POOL = [];
const exAbroad = () => POOL;
const R = { exits: { loaded: true, data: { subs: [], error: "" } }, gw: { data: null }, nodes: { missing: false } };
const P = { exits: { f: "all" } };
const exQ = () => "", exitsAddCode = () => "", namesSig = () => "";
const exFilterLoad = () => {}, exFiltered = (rows) => rows, exSegs = () => [], exTagNow = () => "";
const el = (tag, a, ...kids) => ({ tag, a, kids });
const U = { skel: () => ({}), state: () => ({}), empty: (...a) => ({ empty: a[1] }), al: () => ({}), chip: (x) => ({ chip: x, classList: { add() {} } }), btns: (b) => ({ btns: b }), btn: (l) => ({ btn: l }) };
const findAt = (k, x) => x, routeIcon = () => "", routeText = () => "";
const exitWord = () => ({ text: "работает", tone: "success" }), exitKindText = () => "AWG 2.0", exAddrNode = () => null, exIpChip = () => null, exNameOf = (r) => r.name, exIpWord = () => "";
const exNodeSt = () => ({ dot: "on", w: "работает", full: "работает" });
const countryBadge = id => ({ countryFor: id });
const ndShown = (n) => n.name || n.host, ndTagsShown = () => [], ndTitle = (x) => x;
const exHeldShown = (rows) => exHeld(rows);
const ndOp = (n) => (ndGoing(n) ? "inst" : "");
const OPENED = [];
const ndHdrOpen = (it) => OPENED.push([it.id, it.st]);
const goNav = () => {};
"""

    def test_h130_the_phone_list_holds_a_node_installing(self):
        """Н-130 (REV-R16 D, M7): the phone list («Выходы · N») draws the node installing with no exits in the pool as a
        row «ставится… 3 из 5» (exHeld, the same as the desktop tree); a tap opens what the header chip opens; an empty
        pool with such a node is the list, not «Выходов нет»."""
        out = run_node(APP_STUBS + app_parts(("c", "ND_KNOWN"), ("c", "ndBad"), ("c", "ndWord"), ("c", "ND_DELETING"), ("c", "ndDeleting"),
                                             ("c", "ndGoing"), ("c", "exGoingSt"), ("c", "exPurgeSt"), ("c", "exHeldSt"), ("f", "exHeld"),
                                             ("f", "exitsMlist")) + self.PHONE + """
NODES = { nodes: [{ id: "n-2", host: "192.0.2.20", name: "", tags: [], state: "installing", step: "start", running: true, halted: false, ring: { stage: 3, fact: "" }, exits: [], products: [] }] };
const rows = (out) => { const sec = out.find((x) => x && x.msec); return sec ? sec.list.mlist.map((r) => r.mrow) : null; };
POOL = [{ id: "e1", name: "Вена", node: null, enabled: true }];
const both = rows(exitsMlist("list"));
const heldRow = both.find((r) => r.key === "node:n-2");
heldRow.onClick();
POOL = [];
const onlyHeld = exitsMlist("list");
console.log(JSON.stringify({ keys: both.map((r) => r.key), leads: both.map(r => r.lead.countryFor),
  held: [heldRow.title, heldRow.sub, heldRow.end.mst], opened: OPENED,
  only: rows(onlyHeld) ? rows(onlyHeld).map((r) => r.key) : onlyHeld.map((x) => x && x.empty) }));
""")
        self.assertEqual(out["keys"], ["exit:e1", "node:n-2"])
        self.assertEqual(out["leads"], ["e1", "n-2"])
        self.assertEqual(out["held"], ["192.0.2.20", 'nd.goingN{"n":"3"}', "nd.goingW"])
        self.assertEqual(out["opened"], [["n-2", "inst"]])
        self.assertEqual(out["only"], ["node:n-2"])
        # the signature of the list follows the stage and the purge marks (redrawn when they move)
        ml = jsparts.function(read("app.js"), "exitsMlist")
        self.assertIn("n.ring ? n.ring.stage : 0", ml)
        self.assertIn("[...ND_PURGE.keys()]", ml)

    def test_h138_a_refusal_in_the_window_lights_no_chip(self):
        """Н-138 and REV-R16 B: the refusal the add window shows (wrong password) puts out «нужна помощь» of THAT node only —
        state «refused», same address; another broken node of the address (leg_down) keeps its mark."""
        src = read("pages/nodes.js")
        out = run_node(app_parts(("c", "ND_KNOWN"), ("c", "ndBad"), ("c", "ndHostKey"), ("f", "ndWinSeen")) + "let cur = null;\n" + jsparts.const(src, "hostOf") + "\n"
                       + jsparts.const(src, "NOT_HERS") + "\n" + jsparts.const(src, "refusedHost") + """
const ACKED = [];
const ndHdrAck = (n) => ACKED.push(n.id);
let NODES = { nodes: [{ id: "n-1", host: "2001:db8::5", state: "refused" }, { id: "n-2", host: "192.0.2.9", state: "refused" },
  { id: "n-3", host: "2001:DB8::5", state: "ready" }, { id: "n-4", host: "2001:db8::5", state: "leg_down" }] };
const nodesData = () => NODES;
const window = {};
ndWinSeen();                                                         // no window part loaded — nothing
window.KaskadNodeAdd = { refusedHost: () => "" };
ndWinSeen();                                                         // the window shows no refusal — nothing
window.KaskadNodeAdd.refusedHost = refusedHost;                     // the real window part: what it shows decides
const W = (step, code) => ({ d: { box: { isConnected: true } }, host: "[2001:DB8::5]", st: { step, code } });
const seen = [];
[W("password"), W("started"), W("refused", "E_NODE_PRESENT"), W("refused", "E_PRODUCT_PRESENT"), W("refused", "E_SSH_AUTH")]
  .forEach((w) => { cur = w; ndWinSeen(); seen.push(ACKED.slice()); });
console.log(JSON.stringify(seen));
""")
        # only the sign-in refusal of the shown address puts out the mark, and only of the node that refused:
        # not n-4 (leg_down on the same address), not n-2 (another address), not n-3 (ready)
        self.assertEqual(out, [[], [], [], [], ["n-1"]])
        app = read("app.js")
        self.assertIn("ndWinSeen();", jsparts.function(app, "ndHdrSync"))
        self.assertIn("if (refusedHost() && H.onRefused) H.onRefused();", jsparts.function(read("pages/nodes.js"), "draw"))

    def test_h138_the_window_says_which_refusal_is_its_node(self):
        """REV-R16 B, D (M13): ``refusedHost`` — the address only while the window shows a refusal of the sign-in of
        this node: not at other steps, not for a closed window, not for «нода уже есть» / «продукт уже стоит» (those are
        about another node of the address)."""
        src = read("pages/nodes.js")
        out = run_node("let cur = null;\n" + jsparts.const(src, "hostOf") + "\n" + jsparts.const(src, "NOT_HERS") + "\n"
                       + jsparts.const(src, "refusedHost") + """
const W = (step, code, on) => ({ d: { box: { isConnected: on !== false } }, host: "192.0.2.9", st: { step, code, host: "192.0.2.9" } });
const at = (w) => { cur = w; return refusedHost(); };
console.log(JSON.stringify([at(null), at(W("refused", "E_SSH_AUTH")), at(W("password")), at(W("fp")), at(W("started")),
  at(W("refused", "E_SSH_AUTH", false)), at(W("refused", "E_NODE_PRESENT")), at(W("refused", "E_PRODUCT_PRESENT")), at(W("refused", "E_PROBE_RAM"))]));
""")
        self.assertEqual(out, ["", "192.0.2.9", "", "", "", "", "", "", "192.0.2.9"])


if __name__ == "__main__":
    unittest.main()
