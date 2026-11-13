"""3.3.7.21 «Расстановка выходов» in the panel (BRIEF-GROUP-LAYOUTS п. 3–5, 8): the real functions of
pages/exits-groups.js in node (tests/jsparts.py), elements, dialogs and the API — stubs.

* the block: built-in cards first, then the person's, «Свой шаблон» last; the current one marked; every card off while
  the group has unsaved edits; the one-line note («по шаблону» / «своя расстановка» / «снимется после Сохранить»);
* a manual edit of the levels clears the template of the draft (moved back — it is there again); a method is no edit;
* the preview: the dry run of the server first, «Применить» only after it, with its ``rev``; the levels, «вне уровней»,
  the hints (no IPv6, merged), how many devices move;
* the editor: add / remove / reorder rules, classes as chips, «не ставить в уровни», the body sent to the server; the
  base of a new template — the template of the group (no magic: «своя расстановка» — one rule «все выходы»)."""

import json
import os
import shutil
import subprocess
import tempfile
import unittest

from tests import jsparts

STATIC = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "lib", "kaskad", "panel", "static")


def read(name):
    with open(os.path.join(STATIC, name), encoding="utf-8") as f:
        return f.read()


STUB = r"""
const LOG = [];
const t = (k, v) => k + (v ? JSON.stringify(v) : "");
const mk = (tag, a, kids) => ({ tag, a: a || {}, kids: kids.flat().filter((k) => k !== null && k !== undefined && k !== false), on: {},
  addEventListener(ev, fn) { this.on[ev] = fn; }, setAttribute(k, v) { this.a[k] = v; }, removeAttribute(k) { delete this.a[k]; },
  classList: { add() {}, toggle() {} }, dataset: {}, append(...k) { this.kids.push(...k.flat().filter((x) => x !== null && x !== undefined)); },
  replaceChildren(...k) { this.kids = k.flat().filter((x) => x !== null && x !== undefined); }, prepend(...k) { this.kids.unshift(...k); },
  querySelector: () => null, isConnected: true, focus() {} });
const el = (tag, a, ...kids) => mk(tag, a, kids);
const U = {
  radio: (items, o) => { const n = mk("radio", { o }, []); n.items = items; return n; },
  chip: (text, tone) => { const c = mk("chip", {}, []); c.chip = text; c.tone = tone; return c; },
  btn: (label, kind, fn, o) => ({ btn: label, kind, fn, o: o || {}, dataset: {}, disabled: false, a: {}, setAttribute(k, v) { this.a[k] = v; }, removeAttribute(k) { delete this.a[k]; } }),
  select: (items, v, on, o) => ({ select: items.map((x) => x.v), value: v, on, o }),
  input: (o) => ({ input: o, value: o.value, addEventListener() {} }),
  field: (label, input, o) => ({ field: label, input, o: o || {}, kids: [input] }),
  p: (text) => ({ p: text }),
  al: (tone, title, text, o) => ({ al: tone, title, text, o: o || {} }),
};
let DIALOGS = [];
const K = { tn: (k, n) => k + "#" + n, icon: (n) => ({ icon: n }), toast: (...a) => LOG.push(["toast"].concat(a)),
  openDialog: (o) => { const d = { o, foot: [], body: o.blocks, closed: false, setFoot(f) { this.foot = f; }, close() { this.closed = true; } }; DIALOGS.push(d); return d; },
  API: { groups: { layout: (gid, b) => { LOG.push(["layout", gid, b]); return K.ANSWER(b); } },
         layouts: { add: (b) => { LOG.push(["add", b]); return Promise.resolve({ id: "l-00000f" }); }, edit: (lid, b) => { LOG.push(["edit", lid, b]); return Promise.resolve({ id: lid }); },
                    del: (lid) => { LOG.push(["del", lid]); return Promise.resolve({}); } } },
  ANSWER: () => Promise.resolve({}) };
const MAX_TIERS = 10;
const copy = (v) => (v === undefined ? undefined : JSON.parse(JSON.stringify(v)));
const tk = (p, c) => t(p + c);
const ROWS = { e1: "Хельсинки", e2: "Вена", e3: "Токио" };
const exitName = (id) => ROWS[id] || id;
const rowOf = () => null;                       // round 16 (exitTag): no pool rows here — the names above
const groupLabel = (gid) => "«" + gid + "»";
let UNSAVED = "";
const unsavedWhy = () => UNSAVED;
let POL = null;
const pol = () => POL;
const readRev = () => (POL ? POL.rev : null);
const reread = () => Promise.resolve();
const syncForms = () => {}, renderAll = () => {};
const dirtyOf = () => false;                   // round 17 (layFormSync): the forms here have no unsaved edits
const armUndo = (b) => { LAY_UNDO.main = { before: b, name: "x", after: null, busy: false }; return b; };   // REV-R17 N3: the undo of this «Применить»
const groupOf = (gid) => (forms[gid] ? forms[gid].base : null);
const sub = (title, text) => ({ sub: title, text });
const forms = {};
const tier = (id, exits) => ({ id, name: "", exits, method: "best_rtt", weights: {} });
const walk = (n, fn) => { if (!n || typeof n !== "object") return; fn(n); (n.kids || []).forEach((k) => walk(k, fn)); };
const find = (n, pred) => { const out = []; walk(n, (x) => { if (pred(x)) out.push(x); }); return out; };
const flush = () => new Promise((ok) => setTimeout(ok, 0));
const text = (n) => { const out = []; walk(n, (x) => { if (x.a && x.a.text) out.push(x.a.text); else if (x.chip) out.push(x.chip); }); return out.join(" "); };
let TOAST = null;
K.toast = (...a) => { LOG.push(["toast"].concat(a.slice(0, 3))); TOAST = a; };
K.API.policy = { put: (b) => { LOG.push(["put", b]); return Promise.resolve({ rev: b.rev + 1 }); } };
const withConsent = (send, b) => send(b);
const stripLabels = (g) => { delete g.label; (g.tiers || []).forEach((tr) => delete tr.label); return g; };
"""

CONSTS = ("LAY_CLASSES", "LAY_FAMS", "LAY_SCOPES", "LAY_MAX_RULES", "layShape", "LAY_SHORT", "layName", "KS", "SM", "ipWord",
          "exitWhere", "exitTag", "layChip", "layNames", "LAY_ED", "LAY_UNDO", "LAY_STALE", "LAY_KEYS", "layNow", "layRev")
FUNCS = ("layoutTouch", "layRuleText", "laySchema", "layoutsAll", "laySnap", "layUndoOf", "layNote", "layoutBlock", "layPreviewBody",
         "layoutPreview", "layoutUndo", "layFormSync", "layoutDelete", "nameField", "layoutEditor")

BUILTIN = [{"id": "v6-first", "name": "IPv6, затем IPv4", "desc": "d1", "recommended": True,
            "rules": [{"name": "", "family": "v6", "classes": ["awg31"], "scope": "all", "method": "best_rtt", "skip": False}]},
           {"id": "speed", "name": "Скорость", "desc": "d2", "rules": [{"name": "", "family": "any", "classes": [], "scope": "all", "method": "best_rtt", "skip": False}]}]


def scope():
    js = read("pages/exits-groups.js")
    return [jsparts.const(js, c) for c in CONSTS] + [jsparts.function(js, f) for f in FUNCS]


def run(script, pol=None):
    pre = "POL = %s;\n" % json.dumps(pol or {"rev": 7, "layouts_max": 12, "layouts_builtin": BUILTIN,
                                              "policy": {"groups": [], "layouts": [{"id": "l-0a1b2c", "name": "Мой",
                                                                                   "rules": [{"name": "", "family": "any", "classes": ["vless"], "scope": "each", "method": "even", "skip": False}]}]}})
    src = STUB + "\n" + "\n".join(scope()) + "\n(async () => {\n" + pre + script + "\n})().catch((e) => { console.log(JSON.stringify(" \
        "{crash: String(e && e.stack || e)})); });\n"
    with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False, encoding="utf-8") as f:
        f.write(src)
        path = f.name
    try:
        res = subprocess.run(["node", path], stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=60)
    finally:
        os.unlink(path)
    out = res.stdout.decode("utf-8").strip().splitlines()
    if res.returncode != 0 or not out:
        raise AssertionError("node: %s" % res.stderr.decode("utf-8", "replace")[-2000:])
    doc = json.loads(out[-1])
    if "crash" in doc:
        raise AssertionError(doc["crash"])
    return doc


FORM = """
const g = { id: "main", role: "abroad", tiers: [tier("t1", ["e1", "e2"]), tier("t2", ["e3"])], layout: { id: "v6-first", custom: false, out: [] } };
forms.main = { base: copy(g), draft: copy(g), list: [] };
"""


@unittest.skipUnless(shutil.which("node"), "нет node")
class LayoutPanelTest(unittest.TestCase):
    def test_block_cards_and_note(self):
        doc = run(FORM + """
const b = layoutBlock("main");
const r = find(b, (x) => x.tag === "radio")[0];
const items = r.items.map((x) => ({ title: x.title, on: !!x.on, dis: !!x.dis, note: x.note || "", sch: x.sch || "", chips: (x.chips || []).map((c) => c.chip) }));
const note = find(b, (x) => x.a && x.a["data-eg-lay-note"])[0].a.text;
UNSAVED = "kit.unsavedFirst";
const off = find(layoutBlock("main"), (x) => x.tag === "radio")[0].items.map((x) => !!x.dis);
UNSAVED = "";
forms.main.base.layout = null; forms.main.draft.layout = null;
const own = find(layoutBlock("main"), (x) => x.a && x.a["data-eg-lay-note"])[0].a.text;
// «Своя расстановка» with the exits a former template left out: no card marked, the count, never «снимется»
forms.main.base.layout = { id: null, custom: false, out: ["e3", "e4"] }; forms.main.draft.layout = null;
const kept = find(layoutBlock("main"), (x) => x.a && x.a["data-eg-lay-note"])[0].a.text;
const keptOn = find(layoutBlock("main"), (x) => x.tag === "radio")[0].items.filter((x) => x.on).length;
console.log(JSON.stringify({ items, note, off, own, kept, keptOn }));
""")
        self.assertEqual([x["title"] for x in doc["items"]], ["IPv6, затем IPv4", "Скорость", "Мой"])
        self.assertEqual([x["on"] for x in doc["items"]], [True, False, False])
        self.assertEqual(doc["items"][0]["chips"], ["ep.lay.now"])          # the current one, marked (not «Рекомендуем»)
        self.assertEqual(doc["items"][1]["chips"], [])
        self.assertEqual(doc["items"][2]["chips"], ["ep.lay.own"])
        # the card's line is the compact scheme (MERGE-21 5a: two lines at 114 px), its tooltip the full one
        self.assertEqual([x["note"] for x in doc["items"][:3]], ["ep.lay.fam.v6: AWG", "ep.lay.sch.one",
                                                                 "VLESS (ep.lay.scope.each) · ep.method.even"])
        self.assertEqual([x["sch"] for x in doc["items"][:3]], ["ep.lay.fam.v6: AWG 3.1", "ep.lay.sch.one",
                                                                "VLESS (ep.lay.scope.each) · ep.method.even"])
        self.assertTrue(doc["note"].startswith("ep.lay.cur"))
        self.assertEqual(doc["off"], [True, True, True])
        self.assertEqual(doc["own"], "ep.lay.ownArr")
        self.assertEqual((doc["kept"], doc["keptOn"]), ('ep.lay.ownOut{"n":2}', 0))

    def test_block_is_dense_and_own_template_is_a_button(self):
        """REV-GROUP-LAYOUTS N4 (b): a card is its name and the scheme of the levels only — the description goes to the
        card's tooltip (and the preview); the nit: «Свой шаблон» is an action, a button under the cards, not a radio
        card that selects nothing — a button in the head line (as «Разложить заново» of «Уровни»), what it does in its
        tooltip; off while the group has unsaved edits or at the limit of own templates (a line says why)."""
        doc = run(FORM + """
const b = layoutBlock("main");
const r = find(b, (x) => x.tag === "radio")[0];
const items = r.items.map((x) => ({ desc: x.desc || "", tip: x.tip || "" }));
const add = find(b, (x) => x.btn === "ep.lay.add");
const out = { items, add: add.map((x) => [x.a["data-eg-lay-add"], !!x.disabled, x.o.icon, x.o.tip]), inRadio: r.items.some((x) => /ep.lay.add/.test(x.title)) };
add[0].fn();
out.editor = DIALOGS.length;
UNSAVED = "kit.unsavedFirst";
out.offUnsaved = find(layoutBlock("main"), (x) => x.btn === "ep.lay.add")[0].disabled;
UNSAVED = "";
POL.layouts_max = 1;
const full = layoutBlock("main");
out.offFull = find(full, (x) => x.btn === "ep.lay.add")[0].disabled;
out.fullText = text(full).indexOf("ep.lay.addMax") >= 0;
console.log(JSON.stringify(out));
""")
        self.assertEqual([x["desc"] for x in doc["items"]], ["", "", ""])
        self.assertEqual(doc["items"][0]["tip"], "d1\nep.lay.fam.v6: AWG 3.1")
        self.assertTrue(doc["items"][2]["tip"].startswith("ep.lay.ownD#1\n"))
        self.assertEqual(doc["add"], [["main", False, "plus", "ep.lay.addD"]])
        self.assertFalse(doc["inRadio"])
        self.assertEqual(doc["editor"], 1)
        self.assertTrue(doc["offUnsaved"])
        self.assertTrue(doc["offFull"])
        self.assertTrue(doc["fullText"])

    def test_block_notes_of_the_server(self):
        """S1 and the cap nit: the group stands on «Остальные» of the left-out exits (``fallback``) or new exits went
        into the last level at the limit (``capped``) — a line on the group says so; none without a template."""
        doc = run(FORM + """
forms.main.base.layout = { id: "v6-first", custom: false, out: [], fallback: true, capped: true };
const warn = (b) => find(b, (x) => x.a && x.a["data-eg-lay-warn"]).map((x) => x.a.text);
const both = warn(layoutBlock("main"));
forms.main.base.layout = { id: "v6-first", custom: false, out: [] };
const none = warn(layoutBlock("main"));
forms.main.base.layout = { id: null, custom: false, out: ["e3"], fallback: true };
const own = warn(layoutBlock("main"));
console.log(JSON.stringify({ both, none, own }));
""")
        self.assertEqual(doc["both"], ["ep.lay.fallbackNow", 'ep.lay.cappedNow{"max":10}'])
        self.assertEqual((doc["none"], doc["own"]), ([], []))

    def test_preview_fallback_per_connection_named(self):
        """S1: the dry run says no level got an exit — a warning line names the exits put on «Остальные»; N1: «по
        соединениям» — no count of moves, a line that nobody is pinned; the nit: exits with a domain instead of an
        address are counted with IPv4 — a hint line."""
        doc = run(FORM + """
const lines = (res) => find({ kids: layPreviewBody(res, 2) }, (x) => x.a && /^gx-impact__i/.test(x.a.class || "")).map((li) => [/--warn/.test(li.a.class) ? "--warn" : "", text(li)]);
const moved = (res) => find({ kids: layPreviewBody(res, 2) }, (x) => x.a && x.a["data-lay-moved"] !== undefined)[0].a["data-lay-moved"];
const fb = { levels: [{ id: "t1", name: "Остальные", method: "best_rtt", exits: ["e1", "e2"] }], out: [], fallback: true, named: 1, devices: { moved: 1, per_conn: false } };
const pc = { levels: [{ id: "t1", name: "", method: "best_rtt", exits: ["e1", "e2"] }], out: [], devices: { moved: 0, per_conn: true } };
console.log(JSON.stringify({ fb: lines(fb), pc: lines(pc), pcMoved: moved(pc), fbMoved: moved(fb) }));
""")
        self.assertEqual(doc["fb"], [["", 'ep.lay.chgLevels{"a":2,"b":1}'],
                                     ["--warn", 'ep.lay.fallback{"list":"Хельсинки, Вена"}'],
                                     ["--warn", "ep.lay.moveN#1"], ["", 'ep.lay.named{"n":1}'], ["", "ep.lay.keep"]])
        self.assertEqual(doc["pc"], [["", 'ep.lay.chgLevels{"a":2,"b":1}'], ["", "ep.lay.perConn"], ["", "ep.lay.keep"]])
        self.assertEqual((doc["pcMoved"], doc["fbMoved"]), ("conn", "1"))

    def test_undo_of_left_out_exits(self):
        """N2: the group had no template but exits left out ({id: null, out}); a template placed them; «Вернуть как
        было» sends that layout back (the server takes them out of the levels again). The exits changed since — the
        server refuses (use_move): a line of its own, not the general «не удалось»."""
        doc = run(FORM + """
POL.policy.groups = [{ id: "main", label: "Основная", role: "abroad", tiers: [tier("t9", ["e1", "e2", "e3"])], layout: { id: "speed", custom: false, out: [] } }];
const before = { tiers: [tier("t1", ["e1", "e2"])], layout: { id: null, custom: false, out: ["e3"] } };
await layoutUndo("main", armUndo(before)); await flush();
const put = LOG.filter((x) => x[0] === "put").map((x) => [x[1].policy.groups[0].tiers.map((tr) => tr.exits), x[1].policy.groups[0].layout]);
const ok = TOAST.slice(0, 3);
K.API.policy.put = (b) => Promise.reject(Object.assign(new Error("use move"), { status: 400, code: "use_move", data: { exit: "e4" } }));
await layoutUndo("main", armUndo(before)); await flush(); await flush();
const moved = TOAST.slice(0, 3);
K.API.policy.put = (b) => Promise.reject(Object.assign(new Error("x"), { status: 400, code: "field", data: { field: "groups[0].layout.out" } }));
await layoutUndo("main", armUndo(before)); await flush(); await flush();
const field = TOAST.slice(0, 3);
K.API.policy.put = (b) => Promise.reject(Object.assign(new Error("boom"), { status: 500, code: "error" }));
await layoutUndo("main", armUndo(before)); await flush(); await flush();
const other = TOAST.slice(0, 3);
console.log(JSON.stringify({ put, ok, moved, field, other }));
""")
        self.assertEqual(doc["put"], [[[["e1", "e2"]], {"id": None, "custom": False, "out": ["e3"]}]])
        self.assertEqual(doc["ok"], ['ep.lay.undone{"g":"«main»"}', "", "success"])
        self.assertEqual(doc["moved"], ['ep.lay.undoMoved{"g":"«main»"}', "", "warning"])
        self.assertEqual(doc["field"], doc["moved"])
        self.assertEqual(doc["other"], ["ep.lay.undoFail", "boom", "danger"])

    def test_editor_rules_are_dense(self):
        """N4 (a): each rule is one summary line («1 · IPv6 · AWG 3.1 · Лучший отклик») with ↑ ↓ and «убрать»; a click
        (a button: Enter and Space too) opens its controls in place and keeps the focus there; a new rule opens at
        once; the summary follows the edits. Editing a template groups follow — a line says they change only after
        «Применить»."""
        doc = run(FORM + """
POL.policy.groups = [{ id: "main", label: "Основная", layout: { id: "l-0a1b2c", custom: true, out: [] }, tiers: [] }];
const e = layoutEditor("main", null);
const rows = () => find(e.d.o.blocks[3], (x) => x.a && x.a["data-lay-rule"] !== undefined);
const tog = (i) => find(rows()[i], (x) => x.a && x.a["data-lay-tog"] === String(i))[0];
const body = (i) => find(rows()[i], (x) => x.a && x.a.class === "kk-lay__rb")[0];
const hid = (n) => (n.hidden !== undefined ? n.hidden : !!n.a.hidden);
const sum = (i) => { const n = find(tog(i), (x) => x.a && x.a.class === "kk-lay__sum")[0]; return n.textContent !== undefined ? n.textContent : n.a.text; };
const out = { sum0: sum(0), exp0: tog(0).a["aria-expanded"], hid0: hid(body(0)), ctl: tog(0).a["aria-controls"] === body(0).a.id };
const t0 = tog(0); t0.on.click();
out.open = [t0.a["aria-expanded"], hid(body(0)), rows()[0] === rows()[0]];
t0.on.click();
out.closed = [t0.a["aria-expanded"], hid(body(0))];
const addBtn = find(e.d.o.blocks[4], (x) => x.btn === "ep.lay.addRule")[0];
addBtn.fn();
out.added = [tog(1).a["aria-expanded"], hid(body(1))];
find(rows()[1], (x) => x.select && x.select.indexOf("skip") >= 0)[0].on("even");
out.sum1 = sum(1);
out.used = find({ kids: e.d.o.blocks }, (x) => x.a && x.a["data-lay-used"] !== undefined).length;
const e2 = layoutEditor("main", { id: "l-0a1b2c", name: "Мой", rules: POL.policy.layouts[0].rules, own: true });
out.used2 = find({ kids: e2.d.o.blocks }, (x) => x.a && x.a["data-lay-used"] !== undefined).map((x) => x.a.text);
console.log(JSON.stringify(out));
""")
        self.assertEqual(doc["sum0"], "1 · ep.lay.fam.v6 · ep.lay.cls.awg31 · ep.method.best_rtt")
        self.assertEqual((doc["exp0"], doc["hid0"], doc["ctl"]), ("false", True, True))     # a base template: closed
        self.assertEqual(doc["open"], ["true", False, True])
        self.assertEqual(doc["closed"], ["false", True])
        self.assertEqual(doc["added"], ["true", False])                                     # a new rule: open
        self.assertEqual(doc["sum1"], "2 · ep.lay.allExits · ep.method.even")
        self.assertEqual(doc["used"], 0)
        self.assertEqual(doc["used2"], ['ep.lay.editUsed{"list":"Основная"}'])

    def test_manual_edit_clears_the_draft_template(self):
        doc = run(FORM + """
const out = {};
forms.main.draft.tiers[0].method = "even"; layoutTouch("main"); out.method = forms.main.draft.layout;
forms.main.draft.tiers[0].exits.reverse(); layoutTouch("main"); out.order = forms.main.draft.layout;
forms.main.draft.tiers[1].exits.push(forms.main.draft.tiers[0].exits.pop()); layoutTouch("main"); out.moved = forms.main.draft.layout;
const note = find(layoutBlock("main"), (x) => x.a && x.a["data-eg-lay-note"])[0].a.text;
forms.main.draft.tiers = copy(forms.main.base.tiers); layoutTouch("main"); out.back = forms.main.draft.layout;
forms.main.draft.tiers.push(tier("t3", [])); layoutTouch("main"); out.added = forms.main.draft.layout;
console.log(JSON.stringify(Object.assign(out, { note })));
""")
        self.assertEqual(doc["method"]["id"], "v6-first")
        self.assertEqual(doc["order"]["id"], "v6-first")
        self.assertIsNone(doc["moved"])
        self.assertTrue(doc["note"].startswith("ep.lay.willClear"))
        self.assertEqual(doc["back"]["id"], "v6-first")
        self.assertIsNone(doc["added"])

    def test_preview_dry_run_then_apply(self):
        doc = run(FORM + """
K.ANSWER = (b) => Promise.resolve(b.dry ? { rev: 9, levels: [{ id: "t1", name: "IPv4 · VLESS", method: "best_rtt", exits: ["e1"] }, { id: "t2", name: "Остальные", method: "even", exits: ["e3"] }],
  out: ["e2"], merged: 2, no_v6: true, devices: { moved: 3 } } : { rev: 10 });
const d = layoutPreview("main", "v6-first");
const go = d.foot[d.foot.length - 1];
const before = go.disabled;
await flush(); await flush();
const body = d.o.blocks[2];
const lv = find(body, (x) => x.a && x.a.class === "kk-lay__l").map((li) => ({ head: find(li, (x) => x.tag === "b")[0].a.text, chips: find(li, (x) => x.chip !== undefined).map((c) => text(c)) }));
const chg = find(body, (x) => x.a && x.a.class === "gx-impact__i").map((li) => li.a.class === "gx-impact__i" ? text(li) : "");
const warn = find(body, (x) => x.a && /gx-impact__i--warn/.test(x.a.class || "")).map((li) => text(li));
const dev = find(body, (x) => x.a && x.a["data-lay-moved"])[0].a["data-lay-moved"];
const after = go.disabled;
go.fn(); await flush(); await flush();
console.log(JSON.stringify({ before, after, lv, chg, warn, dev, calls: LOG.filter((x) => x[0] === "layout"), closed: d.closed, toast: LOG.filter((x) => x[0] === "toast").length, undo: !!(TOAST && TOAST[3] && TOAST[3].act) }));
""")
        self.assertTrue(doc["before"])                                  # «Применить» waits for the dry run
        self.assertFalse(doc["after"])
        self.assertEqual(doc["lv"], [{"head": 'ep.tierHead{"n":1,"name":"IPv4 · VLESS"}', "chips": ["Хельсинки"]},
                                     {"head": 'ep.tierHead{"n":2,"name":"Остальные"}', "chips": ["Токио"]}])
        # «Что изменится» in plain words: levels 2 → 2, who moves, what stays out, the hints, what does NOT change
        self.assertEqual(doc["chg"], ['ep.lay.chgLevels{"a":2,"b":2}', "ep.lay.noV6", "ep.lay.keep"])
        self.assertEqual(doc["warn"], ["ep.lay.moveN#3", 'ep.lay.outLine{"list":"Вена"}', 'ep.lay.merged{"n":2,"max":10}'])
        self.assertEqual(doc["dev"], "3")
        self.assertTrue(doc["undo"])                                    # the toast offers «Вернуть как было»
        self.assertEqual(doc["calls"], [["layout", "main", {"layout": "v6-first", "dry": True}], ["layout", "main", {"layout": "v6-first", "rev": 9}]])
        self.assertTrue(doc["closed"])
        self.assertEqual(doc["toast"], 1)

    def test_apply_keeps_the_rev_of_the_write_for_the_undo_line(self):
        """REV-R17 N4 (Н-141): «Применить» keeps the rev of its write; the re-read after it failed (the data is still rev
        7, the levels before) — no «after» view from it and no undo line; the next read with rev 8 brings the line."""
        doc = run(FORM + """
K.ANSWER = (b) => Promise.resolve(b.dry ? { rev: 7, levels: [{ id: "t1", name: "", method: "best_rtt", exits: ["e1", "e2", "e3"] }], out: [], devices: { moved: 0 } } : { rev: 8 });
const d = layoutPreview("main", "v6-first");
await flush(); await flush();
d.foot[d.foot.length - 1].fn(); await flush(); await flush();
const u = LAY_UNDO.main, line = () => !!layNote("main", "NOTE", false).a["data-eg-lay-undo"];
const stale = [u.rev, u.after, line()];
POL.rev = 8;                                                          // the next read: the write is in the data
const fresh = [line(), u.after !== null];
console.log(JSON.stringify({ stale, fresh }));
""")
        self.assertEqual(doc["stale"], [8, None, False])
        self.assertEqual(doc["fresh"], [True, True])

    def test_schematic_of_the_built_ins(self):
        """The tiny schematic of each card, from the rules of the server (gw/layouts.py BUILTIN)."""
        from kaskad.gw import layouts as L
        rules = dict((x["id"], x["rules"]) for x in L.builtins("ru"))
        doc = run("console.log(JSON.stringify(%s.map(laySchema)));" % json.dumps([rules[k] for k in L.BUILTIN_IDS]))
        self.assertEqual(dict(zip(L.BUILTIN_IDS, doc)), {
            "v6-first": "ep.lay.fam.v6 → ep.lay.fam.v4",              # owner 13.11: two levels
            "v6-proto": 'ep.lay.fam.v6: AWG 3.1 → 2.0 → VLESS · ep.lay.sch.then{"fam":"ep.lay.fam.v4"}',
            "v4-only": 'ep.lay.fam.v4 · ep.lay.sch.out{"what":"ep.lay.fam.v6"}',
            "stealth": "VLESS TLS → Reality → AWG 3.1 → 2.0",
            "speed": "ep.lay.sch.one",
            "by-node": "ep.lay.sch.each",
            "even": "ep.lay.fam.v6 → ep.lay.fam.v4 · ep.method.even"})
        # the compact line of a card (MERGE-21 5a: «Только IPv4» was cut at 768, 1280 and 1440): the AWG versions as one
        # «AWG», the same chain of two families as «IPv6 → IPv4: …», a family out of the levels as «без IPv6»
        doc = run("console.log(JSON.stringify(%s.map((r) => laySchema(r, true))));" % json.dumps([rules[k] for k in L.BUILTIN_IDS]))
        self.assertEqual(dict(zip(L.BUILTIN_IDS, doc)), {
            "v6-first": "ep.lay.fam.v6 → ep.lay.fam.v4",
            "v6-proto": "ep.lay.fam.v6 → ep.lay.fam.v4: AWG → VLESS",
            "v4-only": 'ep.lay.fam.v4 · ep.lay.sch.outS{"what":"ep.lay.fam.v6"}',
            "stealth": "VLESS TLS → Reality → AWG",
            "speed": "ep.lay.sch.one",
            "by-node": "ep.lay.sch.each",
            "even": "ep.lay.fam.v6 → ep.lay.fam.v4 · ep.method.even"})
        # an own template: one rule of two AWG lines is one «AWG»; a scope keeps its word; WireGuard and VLESS TLS stay
        own = [[{"family": "v6", "classes": ["awg31", "awg20"], "scope": "all"}, {"family": "v6", "classes": ["awg_old"], "scope": "each"},
                {"family": "any", "classes": ["wg", "vless_tls"], "scope": "all"}]]
        doc = run("console.log(JSON.stringify(%s.map((r) => [laySchema(r), laySchema(r, true)])));" % json.dumps(own))
        self.assertEqual(doc[0], ["ep.lay.fam.v6: AWG 3.1 + 2.0 → 1.x (ep.lay.scope.each) · WireGuard + VLESS TLS",
                                  "ep.lay.fam.v6: AWG → AWG (ep.lay.scope.each) · WireGuard + VLESS TLS"])

    def test_preview_empty_and_one_exit(self):
        doc = run(FORM + """
const lines = (res) => find({ kids: layPreviewBody(res, 0) }, (x) => x.a && /^gx-impact__i/.test(x.a.class || "")).map((li) => text(li));
console.log(JSON.stringify({
  empty: lines({ levels: [], out: [], no_v6: true, devices: { moved: 0 } }),
  one: lines({ levels: [{ id: "t1", name: "", method: "best_rtt", exits: ["e1"] }], out: [], devices: { moved: 0 } }) }));
""")
        self.assertEqual(doc["empty"], ["ep.lay.empty", "ep.lay.keep"])
        self.assertEqual(doc["one"], ['ep.lay.chgLevels{"a":0,"b":1}', "ep.lay.moveNone", "ep.lay.one", "ep.lay.keep"])

    def test_undo(self):
        """«Вернуть как было»: a template before — applied again, then the levels (names, methods) by the form when the
        exits are the same; the exits changed — the template only, the toast says so; own arrangement before — the
        levels by the form with ``layout`` null."""
        doc = run(FORM + """
const out = {};
POL.policy.groups = [{ id: "main", label: "Основная", role: "abroad", tiers: [Object.assign(tier("t9", ["e1", "e2", "e3"]), { label: "x" })], layout: { id: "speed", custom: false, out: [] } }];
const before = { tiers: [Object.assign(tier("t1", ["e1", "e2"]), { name: "Мои", method: "even" }), tier("t2", ["e3"])], layout: { id: "v6-first", custom: false, out: [] } };
K.ANSWER = (b) => { POL.policy.groups[0].tiers = [tier("t1", ["e2", "e1"]), tier("t2", ["e3"])]; POL.policy.groups[0].layout = { id: b.layout, custom: false, out: [] }; return Promise.resolve({ rev: 8 }); };
await layoutUndo("main", armUndo(before)); await flush();
out.a = LOG.filter((x) => x[0] === "layout" || x[0] === "put").map((x) => x[0] === "put" ? ["put", x[1].policy.groups[0].tiers.map((tr) => [tr.id, tr.name, tr.method, tr.label === undefined]), x[1].policy.groups[0].layout] : ["layout", x[2]]);
out.toastA = TOAST.slice(0, 3);
LOG.length = 0;
// the exits changed meanwhile: the template is back, no form write
K.ANSWER = (b) => { POL.policy.groups[0].tiers = [tier("t1", ["e1"]), tier("t2", ["e3"])]; return Promise.resolve({ rev: 9 }); };
await layoutUndo("main", armUndo(before)); await flush();
out.b = LOG.filter((x) => x[0] === "put").length;
out.toastB = TOAST.slice(0, 3);
LOG.length = 0;
// own arrangement before: one form write, layout null
await layoutUndo("main", armUndo({ tiers: [tier("t1", ["e3"]), tier("t2", ["e1", "e2"])], layout: null })); await flush();
out.c = LOG.filter((x) => x[0] === "layout").length;
out.cPut = LOG.filter((x) => x[0] === "put").map((x) => [x[1].policy.groups[0].tiers.map((tr) => tr.exits), x[1].policy.groups[0].layout, x[1].rev]);
console.log(JSON.stringify(out));
""")
        self.assertEqual(doc["a"], [["layout", {"layout": "v6-first", "rev": 7}],
                                    ["put", [["t1", "Мои", "even", True], ["t2", "", "best_rtt", True]], {"id": "v6-first", "custom": False, "out": []}]])
        self.assertEqual(doc["toastA"], ['ep.lay.undone{"g":"«main»"}', "", "success"])
        self.assertEqual(doc["b"], 0)
        self.assertEqual(doc["toastB"], ['ep.lay.undoRelaid{"name":"IPv6, затем IPv4"}', "", "warning"])
        self.assertEqual(doc["c"], 0)
        self.assertEqual(doc["cPut"], [[[["e3"], ["e1", "e2"]], None, 7]])

    def test_preview_off_while_unsaved_and_own_actions(self):
        doc = run(FORM + """
UNSAVED = "kit.unsavedFirst";
const none = layoutPreview("main", "speed");
UNSAVED = "";
const d = layoutPreview("main", "l-0a1b2c");
const labels = d.foot.map((b) => b.btn);
console.log(JSON.stringify({ none, labels }));
""")
        self.assertIsNone(doc["none"])
        self.assertEqual(doc["labels"], ["ep.lay.edit", "ep.lay.del", "c.cancel", "ep.lay.apply"])

    def test_editor_rules(self):
        doc = run(FORM + """
const e = layoutEditor("main", null);
const out = { name: e.ed.name, rules0: copy(e.ed.rules) };
const addBtn = find(e.d.o.blocks[4], (x) => x.btn === "ep.lay.addRule")[0];
addBtn.fn(); addBtn.fn();
out.n = e.ed.rules.length;
// the second rule: VLESS TLS + AWG 3.1 chips, «каждой ноде», «не ставить»
let row = find(e.d.o.blocks[3], (x) => x.a && x.a["data-lay-rule"] === "1")[0];
find(row, (x) => x.a && x.a["data-lay-c"] === "1:vless_tls")[0].on.click();
row = find(e.d.o.blocks[3], (x) => x.a && x.a["data-lay-rule"] === "1")[0];
find(row, (x) => x.a && x.a["data-lay-c"] === "1:awg31")[0].on.click();
row = find(e.d.o.blocks[3], (x) => x.a && x.a["data-lay-rule"] === "1")[0];
const sels = find(row, (x) => x.select);
sels.find((s) => s.select.indexOf("each") >= 0).on("each");
row = find(e.d.o.blocks[3], (x) => x.a && x.a["data-lay-rule"] === "1")[0];
find(row, (x) => x.select && x.select.indexOf("skip") >= 0)[0].on("skip");
// reorder: rule 2 up, then remove the last
row = find(e.d.o.blocks[3], (x) => x.a && x.a["data-lay-rule"] === "1")[0];
find(row, (x) => x.btn === "" && x.o.icon === "arrow-up-from-line")[0].fn();
row = find(e.d.o.blocks[3], (x) => x.a && x.a["data-lay-rule"] === "2")[0];
find(row, (x) => x.btn === "" && x.o.icon === "trash-bin")[0].fn();
out.rules = copy(e.ed.rules);
out.sch = e.d.o.blocks[2].textContent;
e.ed.name = "  Мой порядок ";
const save = e.d.foot[1];
e.d.foot[1].disabled = false;
await e.send(); await flush();
out.sent = LOG.filter((x) => x[0] === "add");
// «своя расстановка»: one rule «все выходы», no name
forms.main.base.layout = null;
const e2 = layoutEditor("main", null);
out.empty = { name: e2.ed.name, rules: e2.ed.rules };
// max 10 rules
const e3 = layoutEditor("main", null);
const add3 = find(e3.d.o.blocks[4], (x) => x.btn === "ep.lay.addRule")[0];
for (let i = 0; i < 12; i++) add3.fn();
out.max = e3.ed.rules.length;
console.log(JSON.stringify(out));
""")
        self.assertEqual(doc["name"], 'ep.lay.copyName{"name":"IPv6, затем IPv4"}')      # the base — the group's template
        self.assertEqual(doc["rules0"], BUILTIN[0]["rules"])
        self.assertEqual(doc["n"], 3)
        self.assertEqual(doc["rules"][0], {"name": "", "family": "any", "classes": ["vless_tls", "awg31"], "scope": "each",
                                           "method": "best_rtt", "skip": True})
        self.assertEqual(doc["rules"][1], BUILTIN[0]["rules"][0])
        self.assertEqual(len(doc["rules"]), 2)
        # the live schematic: the skipped rule as «… — вне уровней», the IPv6 level
        self.assertTrue(doc["sch"].startswith('ep.lay.schIs{"s":"ep.lay.fam.v6: AWG 3.1 · ep.lay.sch.out'), doc["sch"])
        self.assertEqual(doc["sent"], [["add", {"name": "Мой порядок", "rules": doc["rules"]}]])
        self.assertEqual(doc["empty"], {"name": "", "rules": [{"name": "", "family": "any", "classes": [], "scope": "all",
                                                               "method": "best_rtt", "skip": False}]})
        self.assertEqual(doc["max"], 10)

    def test_policy_read_keeps_the_templates(self):
        """app.js ``normPolicy`` (the reader of GET /api/gw/policy) keeps ``layouts_builtin`` and ``layouts_max`` — the
        block had only «Свой шаблон» when the reader dropped them (the mock showed it, jsparts with a hand-made doc not)."""
        app = read("app.js")
        src = "\n".join([jsparts.const(app, c) for c in ("known", "num", "arr", "isObj")] + [jsparts.function(app, "normPolicy")])
        src += """
const r = normPolicy({ rev: 3, policy: { groups: [{ id: "main", tiers: [], layout: { id: "speed", custom: false, out: [] } }], layouts: [{ id: "l-0a1b2c" }] },
  layouts_builtin: [{ id: "v6-first", name: "a" }, null, { name: "no id" }], layouts_max: 12 });
console.log(JSON.stringify({ b: r.layouts_builtin.map((x) => x.id), max: r.layouts_max, own: r.policy.layouts.length, lay: r.policy.groups[0].layout.id,
  none: normPolicy({ policy: {} }).layouts_builtin }));
"""
        with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False, encoding="utf-8") as f:
            f.write(src)
            path = f.name
        try:
            res = subprocess.run(["node", path], stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=60)
        finally:
            os.unlink(path)
        self.assertEqual(res.returncode, 0, res.stderr.decode("utf-8", "replace")[-1500:])
        doc = json.loads(res.stdout.decode("utf-8").strip().splitlines()[-1])
        self.assertEqual(doc, {"b": ["v6-first"], "max": 12, "own": 1, "lay": "speed", "none": []})

    def test_rule_words(self):
        doc = run("""
console.log(JSON.stringify([
  layRuleText({ family: "v6", classes: ["awg31", "awg20"], scope: "all" }),
  layRuleText({ family: "any", classes: [], scope: "each" }),
  layRuleText({ family: "v6", classes: [], scope: "all", skip: true }),
  layRuleText({ name: "Дом", family: "v4", classes: ["vless"], scope: "first" })]));
""")
        self.assertEqual(doc, ["ep.lay.fam.v6 · ep.lay.cls.awg31, ep.lay.cls.awg20", "ep.lay.allExits (ep.lay.scope.each)",
                               'ep.lay.skipped{"what":"ep.lay.fam.v6"}', "Дом (ep.lay.scope.first)"])


if __name__ == "__main__":
    unittest.main()
