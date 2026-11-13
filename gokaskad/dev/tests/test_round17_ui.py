"""Stand round 17 (k3/stand/logs/T-exit-node-key-2026-11-11.md, «Round 17»): «Вернуть как было» of «Расстановка выходов» —
the real pieces of pages/exits-groups.js (tests/jsparts) run in node against a small fake server.

Н-141 the undo line follows only what a person edits or what changes the arrangement (not the label or other server
      fields, not the order of the exits of an auto level), and its «after» view is taken from data that has the write
Н-142 after «Вернуть как было» the form shows the level names the server holds (names are outside rev), and the next
      «Сохранить» sends them, not the template's
REV-R17 (k3/handoff/REV-R17-UNDO-2026-11-13.md): N1 no undo from the toast while the group has unsaved edits; N2 an edit
      made while the undo goes stays; N3 the toast never undoes a later change (refusal by a toast); N5 tolerance_pct,
      the form is the fresh read after a good one. N4 — tests/test_group_layouts_panel.py (the apply keeps its rev)"""

import unittest

from tests.test_round16_ui import HAS_NODE, GroupsPageTest, eg
from tests.test_r14_nodes_ui import run_node

LINE_PARTS = (("c", "layShape"), ("c", "LAY_UNDO"), ("c", "LAY_STALE"), ("c", "LAY_KEYS"), ("c", "layNow"), ("c", "layRev"),
              ("f", "laySnap"), ("f", "layUndoOf"), ("f", "layNote"))


@unittest.skipUnless(HAS_NODE, "node is not installed")
class UndoLineTest(unittest.TestCase):

    def test_h141_server_fields_keep_the_line_edits_drop_it(self):
        out = run_node(GroupsPageTest.STUB + GroupsPageTest.UNDO + "let REV = 7; const readRev = () => REV;\n" + eg(*LINE_PARTS) + """
const line = () => layNote("main", "NOTE", false).kids.length > 0;
const T0 = { id: "main", layout: { id: "v4-only" }, tiers: [
  { id: "t1", name: "IPv4 · AWG 2.0", label: "IPv4 · AWG 2.0", method: "best_rtt", weights: {}, tolerance_ms: 30, tolerance_pct: 20, exits: ["a", "b"] },
  { id: "t2", name: "", label: "Уровень 2", method: "weights", weights: { c: 2, d: 1 }, tolerance_ms: 30, tolerance_pct: 20, exits: ["c", "d"], order: "manual" }] };
const arm = (rev) => { GROUP = JSON.parse(JSON.stringify(T0)); LAY_UNDO.main = { before: {}, name: "x", after: null, busy: false, rev }; };
const res = {};
for (const [k, ch] of [
  // what the server keeps by itself: the shown label, a field of its own, the order of the exits of an auto level
  ["label", (g) => { g.tiers[0].label = "Ур 1"; g.tiers[1].label = "Level 2"; }],
  ["server field", (g) => { g.tiers[0].x_rank = 3; g.layout.fallback = false; }],
  ["auto order", (g) => { g.tiers[0].exits.reverse(); }],
  ["weights key order", (g) => { g.tiers[1].weights = { d: 1, c: 2 }; }],
  // a person's edit or another arrangement
  ["rename", (g) => { g.tiers[0].name = "Мой"; }], ["method", (g) => { g.tiers[0].method = "even"; }],
  ["weights", (g) => { g.tiers[1].weights.c = 5; }], ["tolerance", (g) => { g.tiers[0].tolerance_ms = 60; }], ["tolerance pct", (g) => { g.tiers[1].tolerance_pct = 40; }],
  ["exit added", (g) => { g.tiers[0].exits.push("e"); }], ["exit moved", (g) => { g.tiers[1].exits.pop(); g.tiers[0].exits.push("d"); }],
  ["manual order", (g) => { g.tiers[1].exits.reverse(); }], ["manual off", (g) => { delete g.tiers[1].order; }],
  ["levels order", (g) => { g.tiers.reverse(); }], ["template", (g) => { g.layout.id = "v6-first"; }]]) {
  arm(7); laySnap("main", LAY_UNDO.main); ch(GROUP);
  res[k] = line();
}
// the re-read after «Применить» failed: the data is the one before the write (rev 6) — no «after» from it, no line
arm(7); REV = 6; GROUP.layout.id = "v6-first"; GROUP.tiers[0].name = "был";
laySnap("main", LAY_UNDO.main);
const stale = [LAY_UNDO.main.after, line()];
// the next read brings the write (rev 7): the line comes, and a server field changed later keeps it
REV = 7; GROUP = JSON.parse(JSON.stringify(T0));
const caught = line();
GROUP.tiers[0].label = "x"; GROUP.tiers[0].exits.reverse();
const kept = line();
// another write meanwhile (rev 8): no «after» from it — the toast had the undo
arm(7); REV = 8;
const other = [line(), LAY_UNDO.main.after];
console.log(JSON.stringify({ res, stale, caught, kept, other }));
""")
        r = out["res"]
        for k in ("label", "server field", "auto order", "weights key order"):
            self.assertTrue(r[k], k)
        for k in ("rename", "method", "weights", "tolerance", "tolerance pct", "exit added", "exit moved", "manual order", "manual off",
                  "levels order", "template"):
            self.assertFalse(r[k], k)
        self.assertEqual(out["stale"], [None, False])
        self.assertTrue(out["caught"])
        self.assertTrue(out["kept"])
        self.assertEqual(out["other"], [False, None])


# a fake gateway: tier and group names are outside rev (gw/rev.py); every read is followed by a render (scheduleRefresh ->
# the page -> cardsOf -> syncForms), as in the panel
SERVER = """
const ROWS = { a: 1 };
const lab = (p) => { const c = JSON.parse(JSON.stringify(p)); c.groups.forEach((g) => { g.label = "Основная"; g.tiers.forEach((tr, i) => { tr.label = tr.name || "Уровень " + (i + 1); }); }); return c; };
const fp = (p) => JSON.stringify(p.groups.map((g) => Object.assign({}, g, { name: null, label: null, tiers: g.tiers.map((tr) => Object.assign({}, tr, { name: null, label: null })) })));
const SRV = { rev: 4, sig: null, policy: null, failNext: false };
const bump = () => { const s = fp(SRV.policy); if (s !== SRV.sig) { SRV.sig = s; SRV.rev += 1; } };
const tier = (id, name, exits) => ({ id, name, exits, method: "best_rtt", weights: {}, tolerance_ms: 30, tolerance_pct: 20 });
const TPL = { "v4-only": [["t1", "IPv4 · AWG 2.0", ["a", "b"]], ["t2", "IPv4 · VLESS", ["c"]]],
              "v6-first": [["t3", "IPv6 · AWG 2.0", ["a"]], ["t1", "IPv4 · AWG 2.0", ["b"]], ["t2", "IPv4 · VLESS", ["c"]]] };
const lay = (lid) => { const g = SRV.policy.groups[0]; g.tiers = TPL[lid].map((x) => tier(x[0], x[1], x[2].slice())); g.layout = { id: lid, custom: false, out: [] }; bump(); };
SRV.policy = { groups: [{ id: "main", name: "", preset: "standard", fail: "block", tiers: [], layout: null }] };
lay("v4-only");
SRV.policy.groups[0].tiers[0].name = "Ур v4 AWG";                     // renamed and saved: rev stays (names are outside it)
const no = (code) => Promise.reject(Object.assign(new Error(code), { status: 409, code }));
K.API = {
  groups: { layout: (gid, b) => (b.rev !== SRV.rev ? no("policy_changed") : (lay(b.layout), Promise.resolve({ ok: true, rev: SRV.rev }))) },
  policy: { put: (b) => { if (b.rev !== SRV.rev) return no("policy_changed"); SRV.policy = JSON.parse(JSON.stringify(b.policy)); bump(); return Promise.resolve({ ok: true, rev: SRV.rev }); } },
};
K.toast = () => {};
const reread = () => { if (SRV.failNext) { SRV.failNext = false; return Promise.resolve([null]); }
  K.R.policy = { data: { rev: SRV.rev, policy: lab(SRV.policy) } }; syncForms(); return Promise.resolve([K.R.policy.data]); };
const Kit = { dirtyKeys: (b, d, keys) => keys.filter((k) => JSON.stringify(b[k]) !== JSON.stringify(d[k])) };
const layName = (x) => x;
const flush = () => new Promise((r) => setTimeout(r, 0));
"""
FORM_PARTS = (("c", "KEYS"), ("c", "copy"), ("c", "pol"), ("c", "groupOf"), ("c", "groupLabel"), ("c", "readRev"), ("c", "forms"),
              ("c", "dirtyOf"), ("c", "unsavedWhy"), ("f", "formOf"), ("c", "NAME_KEYS"), ("f", "syncName"), ("f", "syncForms"), ("f", "rebase"),
              ("f", "policyBody"), ("f", "stripLabels"), ("c", "withConsent"), ("c", "layShape"), ("c", "LAY_UNDO"), ("c", "LAY_STALE"),
              ("c", "LAY_KEYS"), ("c", "layNow"), ("c", "layRev"), ("f", "laySnap"), ("f", "layoutUndo"), ("f", "layFormSync"))


@unittest.skipUnless(HAS_NODE, "node is not installed")
class UndoNamesTest(unittest.TestCase):

    def run_case(self, fail_last_read):
        return run_node(GroupsPageTest.STUB + "const exDirty = () => false;\nlet RENDERS = 0; const renderAll = () => { RENDERS += 1; syncForms(); };\n"
                        + eg(*FORM_PARTS) + SERVER + """
(async () => {
  await reread();
  formOf(groupOf("main"), readRev());
  // «Применить» «IPv6, затем IPv4» (layoutPreview.run): the former levels kept by the tab
  const f0 = forms.main.base, before = { tiers: copy(f0.tiers), layout: copy(f0.layout) };
  const res = await K.API.groups.layout("main", { layout: "v6-first", rev: readRev() });
  LAY_UNDO.main = { before, name: "x", after: null, busy: false, rev: res.rev };
  await reread(); laySnap("main", LAY_UNDO.main);
  const applied = forms.main.draft.tiers.map((x) => x.name);
  // «Вернуть как было»
  const put = K.API.policy.put;
  K.API.policy.put = (b) => put(b).then((r) => { SRV.failNext = FAIL; return r; });
  await layoutUndo("main", before);
  for (let i = 0; i < 5; i += 1) await flush();
  const server = SRV.policy.groups[0].tiers.map((x) => x.name), page = forms.main.draft.tiers.map((x) => x.name);
  const FRESH = [forms.main.rev === SRV.rev, JSON.stringify(forms.main.base) === JSON.stringify(groupOf("main"))];
  // then a method change on level 2 and «Сохранить»: what goes to the server
  forms.main.draft.tiers[1].method = "even";
  const body = policyBody("main");
  const sentNames = body.policy.groups[0].tiers.map((x) => x.name);
  const saved = await K.API.policy.put(body).then(() => SRV.policy.groups[0].tiers.map((x) => x.name), (e) => e.code);
  console.log(JSON.stringify({ applied, server, page, sentNames, saved, line: "main" in LAY_UNDO, fresh: FRESH }));
})();
""".replace("FAIL", "true" if fail_last_read else "false"))

    def check(self, out):
        self.assertEqual(out["applied"], ["IPv6 · AWG 2.0", "IPv4 · AWG 2.0", "IPv4 · VLESS"])
        self.assertEqual(out["server"], ["Ур v4 AWG", "IPv4 · VLESS"])           # the server restored the name
        self.assertEqual(out["page"], out["server"])                             # the page shows what the server holds
        self.assertEqual(out["sentNames"], ["Ур v4 AWG", "IPv4 · VLESS"])        # the next «Сохранить» sends it
        self.assertEqual(out["saved"], ["Ур v4 AWG", "IPv4 · VLESS"])
        self.assertFalse(out["line"])

    def test_h142_undo_shows_and_saves_the_restored_names(self):
        out = self.run_case(False)
        self.check(out)
        # REV-R17 N5: the re-read shows the write — the form is that fresh data (its rev, the levels with their labels)
        self.assertEqual(out["fresh"], [True, True])

    def test_h142_the_read_after_undo_failed(self):
        self.check(self.run_case(True))

    PRE = """
const KIT_REBASE = (b, d, fresh) => ({ mode: "silent", draft: Object.assign(JSON.parse(JSON.stringify(fresh)), { preset: d.preset }) });
const CALLS = [];
(async () => {
  Kit.rebaseModel = KIT_REBASE;
  ["layout"].forEach((k) => { const f = K.API.groups[k]; K.API.groups[k] = (...a) => { CALLS.push(k); return f(...a); }; });
  const put0 = K.API.policy.put; K.API.policy.put = (b) => { CALLS.push("put"); return put0(b); };
  K.toast = (title, desc, kind) => { TOASTS.push([title, kind]); };
  await reread();
  formOf(groupOf("main"), readRev());
  const f0 = forms.main.base, before = { tiers: copy(f0.tiers), layout: copy(f0.layout) };
  const res = await K.API.groups.layout("main", { layout: "v6-first", rev: readRev() });
  LAY_UNDO.main = { before, name: "x", after: null, busy: false, rev: res.rev };
  await reread(); laySnap("main", LAY_UNDO.main);
  CALLS.length = 0;
  const names = () => [SRV.policy.groups[0].tiers.map((x) => x.name), forms.main.draft.tiers.map((x) => x.name)];
  const settle = async () => { for (let i = 0; i < 5; i += 1) await flush(); };
"""

    def run_guard(self, body):
        return run_node(GroupsPageTest.STUB + "const exDirty = () => false;\nconst TOASTS = [];\nconst renderAll = () => { syncForms(); };\n"
                        + eg(*FORM_PARTS) + SERVER + self.PRE + body + "\n})();\n")

    def test_n1_no_undo_from_the_toast_while_the_group_has_unsaved_edits(self):
        """REV-R17 N1 (the reviewer's dirty_case.py): an unsaved edit of the group, «Вернуть как было» of the toast — no
        write, a short word why (as the line button, disabled then); the undo stays for after the edit is saved or
        dropped, and then the page and the next save have the restored names."""
        out = self.run_guard("""
  forms.main.draft.preset = "strict";                                 // an unsaved edit while the toast still offers the undo
  await layoutUndo("main", before); await settle();
  const blocked = { calls: CALLS.slice(), toasts: TOASTS.slice(), names: names(), kept: "main" in LAY_UNDO && !LAY_UNDO.main.busy, preset: forms.main.draft.preset };
  forms.main.draft = copy(forms.main.base);                           // «Отменить» the edit — the undo goes now
  await layoutUndo("main", before); await settle();
  const body = policyBody("main");
  const saved = await K.API.policy.put(body).then(() => SRV.policy.groups[0].tiers.map((x) => x.name), (e) => e.code);
  console.log(JSON.stringify({ blocked, after: names(), saved }));""")
        b = out["blocked"]
        self.assertEqual(b["calls"], [])
        self.assertEqual(b["toasts"], [["kit.unsavedFirst", "warning"]])
        self.assertEqual(b["names"][0], b["names"][1])                    # nothing written: the page is what the server holds
        self.assertTrue(b["kept"])
        self.assertEqual(b["preset"], "strict")                           # the edit is still there
        self.assertEqual(out["after"], [["Ур v4 AWG", "IPv4 · VLESS"], ["Ур v4 AWG", "IPv4 · VLESS"]])
        self.assertEqual(out["saved"], ["Ур v4 AWG", "IPv4 · VLESS"])

    def test_n2_an_edit_made_while_the_undo_goes_stays(self):
        """REV-R17 N2: the person edits the group while the undo is being written and the re-read after it fails — the
        edit stays in the form (layFormSync leaves a form with edits alone)."""
        out = self.run_guard("""
  const put1 = K.API.policy.put;
  K.API.policy.put = (b) => put1(b).then((r) => { forms.main.draft.tiers[1].method = "even"; SRV.failNext = true; return r; });
  await layoutUndo("main", before); await settle();
  console.log(JSON.stringify({ method: forms.main.draft.tiers[1].method, server: SRV.policy.groups[0].tiers.map((x) => x.name) }));""")
        self.assertEqual(out["method"], "even")
        self.assertEqual(out["server"], ["Ур v4 AWG", "IPv4 · VLESS"])

    def test_n3_the_toast_never_undoes_a_later_change(self):
        """REV-R17 N3 (the reviewer's toast_case.py): after «Применить» level 1 is renamed «Мой» and saved (the rev stays:
        names are outside it); «Вернуть как было» of the toast refuses with a toast — the server keeps «Мой». The same for
        an undo whose line is gone (the page was left) and for the toast of an earlier «Применить»."""
        out = self.run_guard("""
  forms.main.draft.tiers[0].name = "Мой";
  await K.API.policy.put(policyBody("main")); forms.main.base = copy(forms.main.draft); await reread();
  CALLS.length = 0;
  await layoutUndo("main", before); await settle();
  const renamed = { calls: CALLS.slice(), toasts: TOASTS.splice(0), server: SRV.policy.groups[0].tiers.map((x) => x.name), line: "main" in LAY_UNDO };
  LAY_UNDO.main = { before, name: "x", after: null, busy: false, rev: null };
  const other = { tiers: copy(before.tiers), layout: copy(before.layout) };   // the toast of another «Применить»
  await layoutUndo("main", other); await settle();
  delete LAY_UNDO.main;                                               // the page was left: no line, the toast still up
  await layoutUndo("main", before); await settle();
  console.log(JSON.stringify({ renamed, rest: { calls: CALLS.slice(), toasts: TOASTS.slice() }, server: SRV.policy.groups[0].tiers.map((x) => x.name) }));""")
        r = out["renamed"]
        self.assertEqual(r["calls"], [])
        self.assertEqual(r["toasts"], [['ep.lay.undoStale{"g":"Основная"}', "warning"]])
        self.assertEqual(r["server"], ["Мой", "IPv4 · AWG 2.0", "IPv4 · VLESS"])
        self.assertFalse(r["line"])
        self.assertEqual(out["rest"]["calls"], [])
        self.assertEqual(out["rest"]["toasts"], [['ep.lay.undoStale{"g":"Основная"}', "warning"]] * 2)
        self.assertEqual(out["server"], ["Мой", "IPv4 · AWG 2.0", "IPv4 · VLESS"])

    def test_texts_ru_en(self):
        """The new word of the refusal in both languages, the catalogs of the page with the same keys and placeholders."""
        import re
        from tests.test_r14_nodes_ui import i18n
        ru, en = i18n("pages/exits-groups-i18n-ru.js"), i18n("pages/exits-groups-i18n-en.js")
        self.assertEqual(set(ru) ^ set(en), set())
        for k in ru:
            self.assertEqual(set(re.findall(r"\{\w+\}", ru[k])), set(re.findall(r"\{\w+\}", en[k])), k)
        self.assertIn("{g}", ru["ep.lay.undoStale"])
        self.assertNotEqual(ru["ep.lay.undoStale"], en["ep.lay.undoStale"])
        self.assertIn("kit.unsavedFirst", i18n("kit-i18n-ru.js"))
        self.assertIn("kit.unsavedFirst", i18n("kit-i18n-en.js"))


if __name__ == "__main__":
    unittest.main()
