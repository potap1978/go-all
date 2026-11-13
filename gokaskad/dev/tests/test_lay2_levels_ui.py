"""LAYOUT-2LEVELS (owner 13.11: «шаблон разъехался… было более лаконично»): the levels of «Выходы › Группы»
(pages/exits-groups.js tiersBlock, real functions through tests/jsparts.py, elements — stubs). A level of one rank (all
its exits «equal») has no rank row and no «Р1» labels: the reason stands muted in the level header after the number of
exits («Поровну» — not repeated: the method says it); two ranks and more keep their rows, and no tree line hangs from a
rank row (its badge is in the «Выход» column now); the type and place of an exit is one line, the full text in its
title; a Russian group keeps the label column of all its steps alike (one grid). The pixels — tools/k3_layout_check.mjs
(egcols)."""

import shutil
import unittest

from tests import test_panel_order as PO
from tests.test_ru_groups_card import run

HAS_NODE = shutil.which("node") is not None

HELP = r"""
const ONE = { t1: { by: "rtt", queue: true, order: "auto", klass: "ok", nodata: false,
  rows: [[{ id: "k1", v: 11, share: 0.5 }, { id: "k3", v: 12, share: 0.5 }]], out: [] } };
const head = (box, tid) => find(box, (x) => x.a && x.a["data-ord-head"] === tid)[0];
const descH = (box, tid) => find(head(box, tid), (x) => cls(x, "gx-desc"))[0].a;
const lines = (box) => find(box, (x) => cls(x, "kk-eg-exit")).map((x) => x.a.class.split(" ").filter((c) => /^ko-(in|in0|end|lab)$/.test(c)).join(" "));
const shown = (box) => find(box, (x) => cls(x, "kk-eg-rk") && !cls(x, "gx-vh")).map((x) => x.a.text);
const tierCls = (box) => find(box, (x) => x.a && x.a["data-ord-sec"]).map((x) => x.a.class);
"""


@unittest.skipUnless(HAS_NODE, "нет node")
class Lay2LevelsTest(unittest.TestCase):
    def scope(self):
        return PO.TiersOrderTest.scope(self) + [HELP]

    def test_one_rank_no_rank_row_reason_in_the_header(self):
        out = run(self.scope(), r"""
form(grp("main", "abroad", [tier("t1", ["k1", "k3"], "best_rtt")])); LIVE = { main: { active_tier: "t1", ranks: ONE } };
const box = tiersBlock("main");
console.log(JSON.stringify({ whys: whys(box), desc: descH(box, "t1"), shown: shown(box), lines: lines(box) }));
""")
        self.assertEqual(out["whys"], [])
        self.assertEqual(out["desc"]["text"], 'ep.exitsN#2 · ep.ord.rw.rtt{"ms":"30"}')
        self.assertEqual(out["desc"]["data-ord-one"], "t1")
        self.assertEqual((out["shown"], out["lines"]), ([], ["", ""]))

    def test_one_exit_is_equal_to_nobody(self):
        out = run(self.scope(), r"""
const R = { t1: { by: "rtt", queue: true, order: "auto", klass: "ok", nodata: false, rows: [[{ id: "k1", v: 11, share: 1 }]], out: [] } };
form(grp("main", "abroad", [tier("t1", ["k1"], "best_rtt")])); LIVE = { main: { active_tier: "t1", ranks: R } };
const a = descH(tiersBlock("main"), "t1").text;
LIVE = { main: { active_tier: "t1", ranks: { t1: Object.assign({}, R.t1, { nodata: true, rows: [[{ id: "k1", v: null, share: 1 }]] }) } } };
const b = descH(tiersBlock("main"), "t1").text;
console.log(JSON.stringify({ a, b }));
""")
        self.assertEqual(out["a"], "ep.exitsN#1")                                  # «равны» с одним выходом — шум
        # «замеров ещё нет» — остаётся, со строчной и без «Поровну» у одного выхода (REV-LAYOUT-2LEVELS F6)
        self.assertEqual(out["b"], "ep.exitsN#1 · ep.ord.one.rtt1")

    def test_header_words_of_one_rank(self):
        """REV-LAYOUT-2LEVELS F4–F6: the header of one rank speaks of the exits in the rank — one taken out by the
        watchdog is not among the «equal» («3 выхода · 2 в работе · равны: …»); «Веса» — no «новые идут во все ряды»
        (no rank rows); no checks yet — lowercase after «·», «поровну» only for two exits and more."""
        out = run(self.scope(), r"""
const T = (by, rows, out, nodata, ex, meth) => { form(grp("main", "abroad", [tier("t1", ex, meth)]));
  LIVE = { main: { active_tier: "t1", ranks: { t1: { by, queue: by === "rtt", order: "auto", klass: "ok", nodata: !!nodata, rows, out } } } };
  const box = tiersBlock("main"); return { d: descH(box, "t1").text, whys: whys(box), shown: shown(box) }; };
const R2 = [[{ id: "k1", v: 11, share: 0.5 }, { id: "k3", v: 12, share: 0.5 }]];
console.log(JSON.stringify({
  out1: T("rtt", R2, [{ id: "k4", why: "degraded" }], false, ["k1", "k3", "k4"], "best_rtt"),
  all: T("rtt", R2, [], false, ["k1", "k3"], "best_rtt"),
  w: T("weights", [[{ id: "k1", v: null, share: 0.7 }, { id: "k3", v: null, share: 0.3 }]], [], false, ["k1", "k3"], "weights"),
  nd2: T("rtt", [[{ id: "k1", v: null, share: 0.5 }, { id: "k3", v: null, share: 0.5 }]], [], true, ["k1", "k3"], "best_rtt"),
  nd1out: T("rtt", [[{ id: "k1", v: null, share: 1 }]], [{ id: "k4", why: "degraded" }], true, ["k1", "k4"], "best_rtt"),
  conn1: T("per_connection", [[{ id: "k1", v: null, share: 1 }]], [], true, ["k1"], "per_conn"),
}));
""")
        self.assertEqual(out["out1"]["d"], 'ep.exitsN#3 · ep.ord.one.inUse{"n":"2"} · ep.ord.rw.rtt{"ms":"30"}')
        self.assertEqual(out["all"]["d"], 'ep.exitsN#2 · ep.ord.rw.rtt{"ms":"30"}')        # all in the rank — no «в работе»
        self.assertEqual(out["w"]["d"], "ep.exitsN#2 · ep.ord.one.shares")
        self.assertEqual(out["nd2"]["d"], "ep.exitsN#2 · ep.ord.one.rtt")
        self.assertEqual(out["nd1out"]["d"], 'ep.exitsN#2 · ep.ord.one.inUse{"n":"1"} · ep.ord.one.rtt1')
        self.assertEqual(out["conn1"]["d"], "ep.exitsN#1")
        for k in out:
            self.assertEqual((out[k]["whys"], out[k]["shown"]), ([], []), k)

    def test_even_one_row_says_nothing_more(self):
        out = run(self.scope(), r"""
const R = { t1: { by: "even", queue: false, order: "auto", klass: "ok", nodata: false, rows: [[{ id: "k1", share: 0.5 }, { id: "k3", share: 0.5 }]], out: [] } };
form(grp("main", "abroad", [tier("t1", ["k1", "k3"], "even")])); LIVE = { main: { active_tier: "t1", ranks: R } };
const box = tiersBlock("main");
console.log(JSON.stringify({ whys: whys(box), desc: descH(box, "t1") }));
""")
        self.assertEqual(out["whys"], [])
        self.assertEqual(out["desc"]["text"], "ep.exitsN#2")                       # «Поровну» — уже в выборе способа
        self.assertIsNone(out["desc"].get("data-ord-one"))

    def test_two_ranks_keep_their_rows_without_a_line_from_the_badge(self):
        out = run(self.scope(), r"""
form(home()); LIVE = { main: { active_tier: "t1", ranks: RANKS } };
const box = tiersBlock("main");
console.log(JSON.stringify({ whys: whys(box), desc: descH(box, "t1"), lines: lines(box).slice(0, 4),
  whyCls: find(box, (x) => cls(x, "ko-why")).map((x) => x.a.class) }));
""")
        self.assertEqual(out["whys"], ['ep.ord.rw.rtt{"ms":"30"}', 'ep.ord.rw.queue{"n":1}'])
        self.assertEqual(out["desc"]["text"], "ep.exitsN#5")
        self.assertEqual(out["lines"], ["", "", "", ""])                          # Р1 (3 выхода) и Р2 — у обоих строка ряда
        self.assertEqual(out["whyCls"], ["ko-why", "ko-why"])

    def test_desc_of_an_exit_has_its_full_text_in_the_title(self):
        out = run(self.scope(), r"""
ROWS.k1 = Object.assign({}, ROWS.k1, { nameShort: "AmneziaWG 2.0", node: { name: "", host: "2001:db8:aaaa:bbbb:cccc:dddd:eeee:ffff" }, addr: "[2001:db8:aaaa:bbbb:cccc:dddd:eeee:ffff]:51820" });
form(home()); LIVE = { main: { active_tier: "t1", ranks: RANKS } };
const box = tiersBlock("main");
const d = find(rowEl(box, "k1"), (x) => x.tag === "button" && x.a.class === "kk-eg-exit__n")[0].kids[1].a;
console.log(JSON.stringify(d));
""")
        self.assertIn("2001:db8:aaaa:bbbb:cccc:dddd:eeee:ffff", out["text"])
        self.assertEqual(out["title"], out["text"])

    def test_russian_group_one_label_column_for_all_steps(self):
        out = run(self.scope(), r"""
form(grp("g-0a0b0c", "ru", [tier("t1", ["k1", "k3"]), tier("t2", ["k4"])])); const a = tierCls(tiersBlock("g-0a0b0c"));
form(grp("g-0a0b0d", "ru", [tier("t1", ["k1"]), tier("t2", ["k4"])])); const b = tierCls(tiersBlock("g-0a0b0d"));
console.log(JSON.stringify({ a, b }));
""")
        self.assertFalse(any("ko-nolab" in c for c in out["a"]), out["a"])      # шаг из одного ключа — та же сетка
        self.assertTrue(all("ko-nolab" in c for c in out["b"]), out["b"])


if __name__ == "__main__":
    unittest.main()
